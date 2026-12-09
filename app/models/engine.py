"""Unified Observatory Engine: builds regional/panel views, runs all 4 models + backtest."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.config import REGIONS, SECTOR_BY_ID, SECTOR_IDS
from app.db import get_conn
from app.models.backtest import run_walk_forward_backtest
from app.models.bayesian import (
    apply_nowcast_adjustment,
    compute_bayesian_forecast,
    estimate_reporting_delay_profile,
    label_crisis_days,
)
from app.models.cascade import compute_cascade_model
from app.models.hawkes import fit_hawkes_process
from app.models.recovery import calibrate_source_aware_capacities, compute_recovery_model


def _load_events_df(
    db_path: Path | None,
    region: str = "global",
    stable_panel_only: bool = False,
) -> pd.DataFrame:
    where_clauses = ["event_date >= '2020-01-01'"]
    params: list[Any] = []

    if stable_panel_only:
        where_clauses.append("is_stable_panel = 1")

    reg_cfg = REGIONS.get(region, REGIONS["global"])
    countries = reg_cfg["countries"]
    if countries is not None:
        # Include country-specific events PLUS global cloud/KEV infrastructure events that affect all regions
        placeholders = ",".join("?" for _ in countries)
        where_clauses.append(f"(country IN ({placeholders}) OR source_group IN ('infra_status_panel', 'vulnerability_pressure'))")
        params.extend(sorted(countries))

    sql = f"""
        SELECT event_uid, source_id, source_group, is_stable_panel,
               event_date, discovered_date, published_date, resolved_date,
               duration_hours, country, region, organization, sector, event_type,
               severity_score, recovery_effort_hours, is_major_disruption,
               confirmed_cause, ai_involvement, confidence, title, summary, source_url, raw_meta_json
        FROM events
        WHERE {' AND '.join(where_clauses)}
        ORDER BY event_date ASC
    """
    with get_conn(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()

    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame([dict(r) for r in rows])
    df["dt"] = pd.to_datetime(df["event_date"], errors="coerce")
    df = df[df["dt"].notna()].copy()
    # Clip future bogus dates beyond today + 1 day
    today_cap = pd.Timestamp(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    df = df[df["dt"] <= today_cap].copy()
    return df


def _load_completeness(db_path: Path | None) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        run = conn.execute(
            "SELECT * FROM snapshot_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not run:
            return {
                "snapshot_date": None,
                "status": "no_snapshots",
                "completeness_ratio": 0.0,
                "sources_ok": 0,
                "sources_total": 0,
                "sources": [],
                "snapshots_history": [],
            }
        sources = conn.execute(
            """
            SELECT source_id, source_group, status, http_status, record_count,
                   fetched_at, error_message, sha256
            FROM source_snapshots
            WHERE run_id = ?
            ORDER BY source_group, source_id
            """,
            (run["id"],),
        ).fetchall()
        hist = conn.execute(
            """
            SELECT snapshot_date, status, sources_ok, sources_total, completeness_ratio, finished_at
            FROM snapshot_runs
            ORDER BY id DESC LIMIT 14
            """
        ).fetchall()
        total_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        total_citations = conn.execute("SELECT COUNT(*) FROM event_sources").fetchone()[0]

    return {
        "snapshot_date": run["snapshot_date"],
        "finished_at": run["finished_at"],
        "status": run["status"],
        "completeness_ratio": round(float(run["completeness_ratio"] or 0.0), 4),
        "sources_ok": int(run["sources_ok"] or 0),
        "sources_total": int(run["sources_total"] or 0),
        "total_events_in_db": int(total_events),
        "total_source_mentions": int(total_citations),
        "sources": [dict(s) for s in sources],
        "snapshots_history": [dict(h) for h in hist],
    }


def _extract_lags(df: pd.DataFrame) -> list[float]:
    lags: list[float] = []
    if df.empty:
        return lags
    for raw in df["raw_meta_json"].dropna().tail(4000):
        try:
            meta = json.loads(raw)
            v = meta.get("reporting_lag_days")
            if v is not None and 0.0 <= float(v) <= 60.0:
                lags.append(float(v))
        except Exception:
            continue
    return lags


def compute_observatory_state(
    db_path: Path | None = None,
    region: str = "global",
    stable_panel_only: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Compute complete Observatory dashboard payload (cached per snapshot + region + panel mode)."""
    if region not in REGIONS:
        region = "global"
    completeness = _load_completeness(db_path)
    snap_date = completeness.get("snapshot_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cache_key = f"state:{region}:stable={int(stable_panel_only)}:{snap_date}"

    if use_cache:
        with get_conn(db_path) as conn:
            row = conn.execute(
                "SELECT payload_json FROM model_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if row:
                return json.loads(row["payload_json"])

    df = _load_events_df(db_path, region=region, stable_panel_only=stable_panel_only)
    if df.empty:
        return {
            "region": {"id": REGIONS[region]["id"], "label": REGIONS[region]["label"]},
            "stable_panel_only": stable_panel_only,
            "completeness": completeness,
            "empty": True,
        }

    # Build continuous daily index from 2022-01-01 (or earliest event) to today
    today = pd.Timestamp(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    min_dt = max(pd.Timestamp("2022-01-01"), df["dt"].min())
    full_idx = pd.date_range(min_dt, today, freq="D")

    # Separate clean three core series:
    # 1) Attack & Vulnerability pressure (KEV + ransomware + EuRepoC)
    # 2) Operational Disruption severity (Cloud/Infra Status + IODA + OONI + EuRepoC long disruptions)
    # 3) Recovery effort hours A_{s,t}
    daily_sector_effort = (
        df.pivot_table(index="dt", columns="sector", values="recovery_effort_hours", aggfunc="sum", fill_value=0.0)
        .reindex(index=full_idx, columns=SECTOR_IDS, fill_value=0.0)
    )
    daily_sector_counts = (
        df.pivot_table(index="dt", columns="sector", values="event_uid", aggfunc="count", fill_value=0)
        .reindex(index=full_idx, columns=SECTOR_IDS, fill_value=0)
    )
    major_df = df[df["is_major_disruption"] == 1]
    daily_sector_major = (
        major_df.pivot_table(index="dt", columns="sector", values="event_uid", aggfunc="count", fill_value=0)
        .reindex(index=full_idx, columns=SECTOR_IDS, fill_value=0)
    )
    rw_df = df[df["source_id"] == "ransomware_live"]
    daily_sector_rw = (
        rw_df.pivot_table(index="dt", columns="sector", values="event_uid", aggfunc="count", fill_value=0)
        .reindex(index=full_idx, columns=SECTOR_IDS, fill_value=0)
    )
    daily_total_counts = df.groupby("dt")["event_uid"].count().reindex(full_idx, fill_value=0)
    daily_major_counts = major_df.groupby("dt")["event_uid"].count().reindex(full_idx, fill_value=0)
    daily_kev_counts = (
        df[df["source_id"] == "cisa_kev"].groupby("dt")["event_uid"].count().reindex(full_idx, fill_value=0)
    )
    daily_infra_hours = (
        df[df["source_group"].isin(["infra_status_panel", "network_telemetry"])]
        .groupby("dt")["duration_hours"]
        .sum()
        .reindex(full_idx, fill_value=0.0)
    )

    # --- 1. Recovery Pressure Model (source-window-aware capacity calibration -> no Left-Truncation Bias) ---
    cap_df, _ = calibrate_source_aware_capacities(df, full_idx)
    recovery = compute_recovery_model(daily_sector_effort, window_days=30, capacity_df=cap_df)
    sector_rhos = {s["sector_id"]: s["rho"] for s in recovery["sectors"]}

    # Active KEV pressure: last 30d KEV rate vs 365d average
    kev_30 = float(daily_kev_counts.tail(30).mean())
    kev_365 = float(daily_kev_counts.tail(365).mean())
    active_kev_pressure = (kev_30 / max(kev_365, 0.05)) - 1.0 if kev_365 > 0 else 0.0

    # --- 2. Cascade Dependency Model ---
    cascade = compute_cascade_model(
        daily_sector_counts=daily_sector_counts,
        sector_rhos=sector_rhos,
        active_kev_pressure=active_kev_pressure,
    )

    # --- 3. Hawkes Self-Exciting Process on homogeneous-window streams (avoid mixing 15d & 365d feeds) ---
    def _offsets_window(sub: pd.DataFrame, win_days: float) -> np.ndarray:
        start_w = today - pd.Timedelta(days=int(win_days))
        sub_w = sub[sub["dt"] >= start_w]
        if sub_w.empty:
            return np.array([], dtype=float)
        return (sub_w["dt"] - start_w).dt.days.to_numpy(dtype=float)

    hawkes_kev = fit_hawkes_process(_offsets_window(df[df["source_id"] == "cisa_kev"], 365.0), 365.0, "CISA KEV (exploited CVEs, 365d)")
    hawkes_ioda = fit_hawkes_process(_offsets_window(df[df["source_id"] == "ioda_v2"], 365.0), 365.0, "IODA v2 (network outages, 365d)")
    if not stable_panel_only and len(rw_df) >= 30:
        hawkes_third = fit_hawkes_process(_offsets_window(rw_df, 365.0), 365.0, "Ransomware.live (org claims, 365d)")
    else:
        hawkes_third = fit_hawkes_process(
            _offsets_window(df[df["source_group"] == "infra_status_panel"], 45.0),
            45.0,
            "Cloud Status Panel (14 providers, 45d)",
        )

    # Primary velocity indicator: IODA if dense enough in region, else CISA KEV (both have full 365d history)
    primary_hawkes = hawkes_ioda if hawkes_ioda["n_events"] >= 35 else hawkes_kev

    # --- 4. Bayesian Forecast & Reporting-Delay Nowcast ---
    crisis_df = label_crisis_days(daily_major_counts, daily_sector_major, daily_sector_rw_counts=daily_sector_rw)
    delay_profile = estimate_reporting_delay_profile(_extract_lags(df))
    nowcast_series = apply_nowcast_adjustment(daily_total_counts, delay_profile)

    bayesian = compute_bayesian_forecast(
        crisis_df=crisis_df,
        daily_sector_effort=daily_sector_effort,
        capacities=recovery["capacities"],
        cascade_matrix=cascade["matrix"],
        hawkes_branching=primary_hawkes["branching_ratio"],
        hawkes_excitation_ratio=primary_hawkes["excitation_ratio"],
        horizons=(7, 30, 90, 365),
        n_sims=600,
    )

    # --- 5. Strict Walk-Forward Backtest (30d horizon, weekly rolling origin) ---
    # Use crisis_df["major_count"] and full-history pressure (KEV + IODA + ransomware) without short status-page skew
    long_history_mask = df["source_group"] != "infra_status_panel"
    daily_long_effort = df[long_history_mask].groupby("dt")["recovery_effort_hours"].sum().reindex(full_idx, fill_value=0.0)
    daily_pressure = (
        daily_kev_counts.rolling(14, min_periods=1).mean() * 2.0
        + crisis_df["major_count"].rolling(14, min_periods=1).mean() * 2.0
        + (daily_long_effort.rolling(14, min_periods=1).mean() / 100.0)
    )
    backtest_30d = run_walk_forward_backtest(
        crisis_df=crisis_df,
        daily_pressure=daily_pressure,
        horizon_days=30,
        step_days=7,
        min_train_days=180,
    )

    # --- Incident Velocity KPI (30d vs prior 90d baseline on homogeneous long-history major series) ---
    long_major_series = (
        df[long_history_mask & (df["is_major_disruption"] == 1)]
        .groupby("dt")["event_uid"]
        .count()
        .reindex(full_idx, fill_value=0)
    )
    vel_series = crisis_df["major_count"] if long_major_series.tail(120).sum() < 10 else long_major_series
    vel_30 = float(vel_series.tail(30).mean())
    vel_prev90 = float(vel_series.iloc[-120:-30].mean()) if len(vel_series) > 120 else float(vel_series.mean())
    velocity_pct_change = round(((vel_30 - vel_prev90) / max(vel_prev90, 0.05)) * 100.0, 1)

    # Three independent pillars weekly series (last 104 weeks = 2 years)
    weekly = pd.DataFrame(
        {
            "attack_events": daily_total_counts,
            "kev_added": daily_kev_counts,
            "major_disruptions": daily_major_counts,
            "infra_outage_hours": daily_infra_hours,
            "recovery_effort_hours": daily_sector_effort.sum(axis=1),
            "level2_days": crisis_df["level2_day"],
        }
    ).resample("W-MON").sum().tail(104)

    weekly_series = [
        {
            "week": dt.strftime("%Y-%m-%d"),
            "attack_events": int(row["attack_events"]),
            "kev_added": int(row["kev_added"]),
            "major_disruptions": int(row["major_disruptions"]),
            "infra_outage_hours": round(float(row["infra_outage_hours"]), 1),
            "recovery_effort_hours": round(float(row["recovery_effort_hours"]), 1),
            "level2_days": int(row["level2_days"]),
        }
        for dt, row in weekly.iterrows()
    ]

    # Regional comparison table (fast SQL aggregation across all 5 regions)
    region_comparison = _compute_region_comparison(db_path)

    # Country breakdown (last 180d, excluding GLOBAL)
    recent_geo = df[(df["dt"] >= today - pd.Timedelta(days=180)) & (df["country"] != "GLOBAL")]
    top_countries = [
        {
            "country": str(c),
            "events": int(cnt),
            "major": int(recent_geo[(recent_geo["country"] == c) & (recent_geo["is_major_disruption"] == 1)].shape[0]),
        }
        for c, cnt in recent_geo["country"].value_counts().head(15).items()
    ]

    # Source breakdown
    source_breakdown = [
        {
            "source_id": str(sid),
            "events": int(cnt),
            "major": int(df[(df["source_id"] == sid) & (df["is_major_disruption"] == 1)].shape[0]),
        }
        for sid, cnt in df["source_id"].value_counts().items()
    ]

    # Joint systemic regime matrix: (R_cascade, ρ_recovery)
    r_val = cascade["r_cascade"]
    rho_val = recovery["system_rho"]
    if r_val >= 1.0 and rho_val >= 1.0:
        joint_regime = {
            "code": "systemic_critical",
            "label": "Systemic Critical Regime",
            "detail": "Both R_cascade >= 1 and rho_repair >= 1: cascades amplify while unresolved backlog grows.",
        }
    elif r_val >= 1.0 or rho_val >= 1.0:
        joint_regime = {
            "code": "elevated_asymmetric",
            "label": "Elevated Risk (Single Threshold Breached)",
            "detail": "One of the two crisis mechanisms exceeded 1.0; monitor critical sector bottlenecks.",
        }
    elif r_val >= 0.80 or rho_val >= 0.85:
        joint_regime = {
            "code": "strained_buffer",
            "label": "Strained Resilience Buffer",
            "detail": "Infrastructure still absorbs load, but margin to the 1.0 critical threshold is narrowed.",
        }
    else:
        joint_regime = {
            "code": "subcritical_resilient",
            "label": "Subcritical Resilient Regime",
            "detail": "Failure cascades dampen on average (R < 1) and recovery capacity exceeds incoming load (rho < 1).",
        }

    payload = {
        "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "region": {"id": REGIONS[region]["id"], "label": REGIONS[region]["label"]},
        "available_regions": [{"id": k, "label": v["label"]} for k, v in REGIONS.items()],
        "stable_panel_only": stable_panel_only,
        "completeness": completeness,
        "joint_regime": joint_regime,
        "kpis": {
            "incident_velocity": {
                "major_per_day_30d": round(vel_30, 2),
                "change_vs_90d_pct": velocity_pct_change,
                "hawkes_branching": primary_hawkes["branching_ratio"],
                "hawkes_excitation_ratio": primary_hawkes["excitation_ratio"],
            },
            "recovery_pressure": {
                "system_rho": recovery["system_rho"],
                "max_critical_rho": recovery["max_critical_rho"],
                "backlog_hours": recovery["total_backlog_hours"],
                "regime": recovery["regime"],
            },
            "cascade_factor": {
                "r_cascade": cascade["r_cascade"],
                "prior_r_cascade": cascade["prior_r_cascade"],
                "empirical_delta": cascade["empirical_delta"],
                "regime": cascade["regime"],
            },
            "systemic_risk": {
                "level1_30d": bayesian["horizons"]["30"]["level1_major"],
                "level2_30d": bayesian["horizons"]["30"]["level2_cross_sector"],
                "level2_90d": bayesian["horizons"]["90"]["level2_cross_sector"],
                "level3_90d_scenario": bayesian["horizons"]["90"]["level3_systemic_scenario"],
            },
        },
        "recovery": recovery,
        "cascade": cascade,
        "hawkes": {
            "primary_stream": primary_hawkes["stream"],
            "streams": [hawkes_kev, hawkes_ioda, hawkes_third],
        },
        "bayesian": bayesian,
        "nowcast": {
            "delay_profile": delay_profile,
            "series": nowcast_series,
        },
        "backtest_30d": backtest_30d,
        "weekly_series": weekly_series,
        "region_comparison": region_comparison,
        "top_countries": top_countries,
        "source_breakdown": source_breakdown,
    }

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO model_cache (cache_key, computed_at, snapshot_date, payload_json)
            VALUES (?, ?, ?, ?)
            """,
            (cache_key, payload["computed_at"], snap_date, json.dumps(payload, ensure_ascii=False)),
        )
        conn.commit()

    return payload


def _compute_region_comparison(db_path: Path | None) -> list[dict[str, Any]]:
    cutoff_30 = (datetime.now(timezone.utc) - pd.Timedelta(days=30)).strftime("%Y-%m-%d")
    cutoff_180 = (datetime.now(timezone.utc) - pd.Timedelta(days=180)).strftime("%Y-%m-%d")
    out = []
    with get_conn(db_path) as conn:
        for reg_id, cfg in REGIONS.items():
            countries = cfg["countries"]
            if countries is None:
                where = "1=1"
                params: list[Any] = []
            else:
                ph = ",".join("?" for _ in countries)
                where = f"country IN ({ph})"
                params = sorted(countries)

            r30 = conn.execute(
                f"SELECT COUNT(*), SUM(is_major_disruption), COALESCE(SUM(recovery_effort_hours), 0) "
                f"FROM events WHERE {where} AND event_date >= ?",
                (*params, cutoff_30),
            ).fetchone()
            r180 = conn.execute(
                f"SELECT COUNT(*), SUM(is_major_disruption), COALESCE(SUM(recovery_effort_hours), 0) "
                f"FROM events WHERE {where} AND event_date >= ?",
                (*params, cutoff_180),
            ).fetchone()
            c30 = int(r30[0] or 0)
            m30 = int(r30[1] or 0)
            c180_avg30 = (int(r180[0] or 0)) / 6.0
            trend_pct = round(((c30 - c180_avg30) / max(c180_avg30, 1.0)) * 100.0, 1)
            out.append(
                {
                    "region_id": reg_id,
                    "label": cfg["label"],
                    "events_30d": c30,
                    "major_30d": m30,
                    "recovery_hours_30d": round(float(r30[2] or 0.0), 1),
                    "events_180d": int(r180[0] or 0),
                    "trend_vs_180d_pct": trend_pct,
                }
            )
    return out
