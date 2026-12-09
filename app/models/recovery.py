"""Model 1: Sectoral Recovery Pressure ρ_t = E[A_t] / E[C_t] and Backlog Queue B_t.

Includes source-window-aware capacity calibration to prevent Left-Truncation Bias
(when status pages only expose the last 30–60 days while historical archives span years).
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.config import CRITICAL_SECTOR_IDS, SECTOR_BY_ID, SECTOR_IDS


def calibrate_source_aware_capacities(
    events_df: pd.DataFrame,
    full_idx: pd.DatetimeIndex,
) -> tuple[pd.DataFrame, dict[str, float]]:
    """Compute time-varying active sector capacity C_{s,t} and current capacity C_s.

    Each source contributes to sector capacity ONLY on dates >= source_first_date,
    calibrated from that source's own active window so short-window feeds (Statuspage last 50
    incidents) never artificially depress historical capacity and trigger false ρ >> 1 spikes.
    """
    n_days = len(full_idx)
    cap_df = pd.DataFrame(0.0, index=full_idx, columns=SECTOR_IDS)
    current_caps: dict[str, float] = {}

    if events_df.empty:
        for sid in SECTOR_IDS:
            floor = float(SECTOR_BY_ID[sid]["default_recovery_hours"]) * 0.6
            cap_df[sid] = floor
            current_caps[sid] = round(floor, 2)
        return cap_df, current_caps

    today = full_idx[-1]
    for (source_id, sector), grp in events_df.groupby(["source_id", "sector"]):
        if sector not in SECTOR_BY_ID:
            continue
        src_start = grp["dt"].min()
        src_end = grp["dt"].max()
        # Source is considered active from its first record through its last record
        # (for archived benchmarks like EuRepoC ending in 2024, it stops contributing to active C after src_end + 14d)
        is_ongoing = (today - src_end).days <= 90
        eff_end = today if is_ongoing else min(today, src_end + pd.Timedelta(days=14))
        active_mask = (full_idx >= src_start) & (full_idx <= eff_end)
        active_dates = full_idx[active_mask]
        if len(active_dates) == 0:
            continue

        daily_s = grp.groupby("dt")["recovery_effort_hours"].sum().reindex(active_dates, fill_value=0.0)
        # For sources with >= 90d history, exclude last 21d from calibration so a real recent surge
        # does not immediately self-normalize; for short-window status pages (< 90d), use full active window.
        if len(daily_s) >= 90:
            calib = daily_s.iloc[:-21]
        else:
            calib = daily_s

        roll14 = calib.rolling(min(14, max(3, len(calib) // 3)), min_periods=1).mean()
        p80 = float(np.percentile(roll14, 80)) if len(roll14) else 0.0
        mean_val = float(calib.mean()) if len(calib) else 0.0
        # Sustainable capacity provides a ~25-35% reserve buffer above typical baseline demand
        src_cap = max(p80 * 1.18, mean_val * 1.35)
        cap_df.loc[active_mask, sector] += src_cap

    # Apply realistic minimum sector response floor
    for sid in SECTOR_IDS:
        floor = float(SECTOR_BY_ID[sid]["default_recovery_hours"]) * 0.6
        cap_df[sid] = np.maximum(cap_df[sid].to_numpy(dtype=float), floor)
        current_caps[sid] = round(float(cap_df[sid].iloc[-1]), 2)

    return cap_df, current_caps


def compute_recovery_model(
    daily_sector_effort: pd.DataFrame,
    window_days: int = 30,
    capacity_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Compute per-sector and system recovery load ρ_t and backlog debt B_t."""
    if daily_sector_effort.empty:
        return {
            "system_rho": 0.0,
            "max_critical_rho": 0.0,
            "regime": "no_data",
            "total_backlog_hours": 0.0,
            "sectors": [],
            "capacities": {},
            "series": [],
        }

    df = daily_sector_effort.reindex(columns=SECTOR_IDS, fill_value=0.0).sort_index()
    dates = [d.strftime("%Y-%m-%d") for d in df.index]
    n_days = len(df)

    # Fallback constant calibration when caller (e.g. unit test) does not pass source-aware capacity_df
    if capacity_df is None:
        hist_slice = df.iloc[:-min(30, max(1, n_days // 4))] if n_days > 90 else df
        cap_df = pd.DataFrame(index=df.index, columns=SECTOR_IDS, dtype=float)
        for sid in SECTOR_IDS:
            hist_arr = hist_slice[sid].to_numpy(dtype=float)
            roll14 = pd.Series(hist_arr).rolling(14, min_periods=1).mean().to_numpy()
            p85 = float(np.percentile(roll14, 85)) if len(roll14) else 0.0
            mean_h = float(np.mean(hist_arr)) if len(hist_arr) else 0.0
            floor = float(SECTOR_BY_ID[sid]["default_recovery_hours"]) * 0.4
            cap_df[sid] = max(floor, p85 * 1.12, mean_h * 1.32)
    else:
        cap_df = capacity_df.reindex(index=df.index, columns=SECTOR_IDS).ffill().bfill()

    capacities: dict[str, float] = {}
    sector_backlogs: dict[str, np.ndarray] = {}
    sector_rhos: dict[str, np.ndarray] = {}
    sector_summaries: list[dict[str, Any]] = []

    for sid in SECTOR_IDS:
        arr = df[sid].to_numpy(dtype=float)
        cap_arr = np.maximum(1.0, cap_df[sid].to_numpy(dtype=float))
        curr_cap = float(cap_arr[-1])
        capacities[sid] = round(curr_cap, 2)

        # Backlog recurrence: B_{t+1} = max(0, B_t + A_t - C_{s,t})
        backlog = np.zeros(n_days, dtype=float)
        for t in range(n_days):
            prev = backlog[t - 1] if t > 0 else 0.0
            backlog[t] = max(0.0, prev + arr[t] - cap_arr[t])

        # Rolling E[A_t] / E[C_t]
        roll_a = pd.Series(arr).rolling(window_days, min_periods=1).mean().to_numpy()
        roll_c = pd.Series(cap_arr).rolling(window_days, min_periods=1).mean().to_numpy()
        rho_series = roll_a / np.maximum(1.0, roll_c)

        sector_backlogs[sid] = backlog
        sector_rhos[sid] = rho_series

        curr_a = float(roll_a[-1])
        curr_rho = float(rho_series[-1])
        curr_b = float(backlog[-1])
        trend_rho = float(rho_series[-1] - rho_series[max(0, n_days - 31)])

        if curr_rho >= 1.0:
            status = "overload"
        elif curr_rho >= 0.85:
            status = "strained"
        else:
            status = "stable"

        sector_summaries.append(
            {
                "sector_id": sid,
                "label": SECTOR_BY_ID[sid]["label"],
                "short": SECTOR_BY_ID[sid]["short"],
                "critical": SECTOR_BY_ID[sid]["critical"],
                "weight": SECTOR_BY_ID[sid]["weight"],
                "daily_arrival_hours": round(curr_a, 1),
                "daily_capacity_hours": round(curr_cap, 1),
                "rho": round(curr_rho, 3),
                "rho_30d_delta": round(trend_rho, 3),
                "backlog_hours": round(curr_b, 1),
                "backlog_days": round(curr_b / max(curr_cap, 1.0), 2),
                "status": status,
            }
        )

    weights = np.array([SECTOR_BY_ID[sid]["weight"] for sid in SECTOR_IDS], dtype=float)
    weights /= weights.sum()

    rho_matrix = np.vstack([sector_rhos[sid] for sid in SECTOR_IDS])
    backlog_matrix = np.vstack([sector_backlogs[sid] for sid in SECTOR_IDS])
    arrival_matrix = np.vstack([df[sid].to_numpy(dtype=float) for sid in SECTOR_IDS])
    cap_matrix = np.vstack([cap_df[sid].to_numpy(dtype=float) for sid in SECTOR_IDS])

    sys_rho_series = weights @ rho_matrix
    crit_indices = [i for i, sid in enumerate(SECTOR_IDS) if sid in CRITICAL_SECTOR_IDS]
    max_crit_rho_series = np.max(rho_matrix[crit_indices, :], axis=0)
    total_backlog_series = np.sum(backlog_matrix, axis=0)
    total_arrival_series = np.sum(arrival_matrix, axis=0)
    total_cap_series = np.sum(cap_matrix, axis=0)

    curr_sys_rho = float(sys_rho_series[-1])
    curr_max_crit = float(max_crit_rho_series[-1])
    curr_backlog = float(total_backlog_series[-1])

    if curr_sys_rho >= 1.0 or sum(1 for s in sector_summaries if s["critical"] and s["rho"] >= 1.0) >= 3:
        regime = "overload"
    elif curr_sys_rho >= 0.85 or curr_max_crit >= 1.0:
        regime = "strained"
    else:
        regime = "resilient"

    start_idx = max(0, n_days - 365)
    series = [
        {
            "date": dates[i],
            "arrival_hours": round(float(total_arrival_series[i]), 1),
            "capacity_hours": round(float(total_cap_series[i]), 1),
            "backlog_hours": round(float(total_backlog_series[i]), 1),
            "system_rho": round(float(sys_rho_series[i]), 3),
            "max_critical_rho": round(float(max_crit_rho_series[i]), 3),
        }
        for i in range(start_idx, n_days)
    ]

    sector_summaries.sort(key=lambda x: x["rho"], reverse=True)
    return {
        "system_rho": round(curr_sys_rho, 3),
        "max_critical_rho": round(curr_max_crit, 3),
        "regime": regime,
        "total_daily_arrival_hours": round(float(pd.Series(total_arrival_series).tail(window_days).mean()), 1),
        "total_daily_capacity_hours": round(float(total_cap_series[-1]), 1),
        "total_backlog_hours": round(curr_backlog, 1),
        "overloaded_critical_sectors": sum(
            1 for s in sector_summaries if s["critical"] and s["rho"] >= 1.0
        ),
        "sectors": sector_summaries,
        "capacities": capacities,
        "series": series,
    }


def simulate_recovery_whatif(
    daily_damage_hours: float,
    daily_capacity_hours: float,
    horizon_days: int = 30,
    initial_backlog: float = 0.0,
    shock_multiplier: float = 1.0,
    shock_days: int = 0,
) -> dict[str, Any]:
    """Interactive queue simulator for B_{t+1} = max(0, B_t + A_t - C_t)."""
    cap = max(1.0, float(daily_capacity_hours))
    dmg = max(0.0, float(daily_damage_hours))
    horizon = max(7, min(365, int(horizon_days)))
    backlog = max(0.0, float(initial_backlog))
    trajectory = []

    for day in range(1, horizon + 1):
        a_t = dmg * (shock_multiplier if day <= shock_days else 1.0)
        backlog = max(0.0, backlog + a_t - cap)
        trajectory.append(
            {
                "day": day,
                "arrival_hours": round(a_t, 1),
                "capacity_hours": round(cap, 1),
                "backlog_hours": round(backlog, 1),
            }
        )

    rho = dmg / cap
    if rho >= 1.0:
        status = "overload"
        message = "Unresolved recovery backlog grows unbounded: damage arrives faster than capacity."
    elif rho >= 0.85:
        status = "strained"
        message = "Resilience buffer nearly exhausted: minor surges create queues."
    else:
        status = "resilient"
        message = "System absorbs incoming damage with positive recovery headroom."

    return {
        "rho": round(rho, 3),
        "final_backlog_hours": round(backlog, 1),
        "backlog_days_equivalent": round(backlog / cap, 2),
        "status": status,
        "message": message,
        "trajectory": trajectory,
    }
