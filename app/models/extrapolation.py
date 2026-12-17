"""Global Systemic Fragility & Defense Race model (A_t vs adapting C_t) + Time-to-Exploit collapse.

Strictly global (no noisy country splits), stripped of commercial small-business ransomware noise,
100% English/language-neutral JSON output (localization handled client-side in i18n.js).

Primary Systemic Pressure Index A(t) (2024 monthly mean = 100):
- 45%: Unpatchable fast-exploited CVEs (CISA KEV with upper-bound TTE <= 14 days)
- 25%: Monoculture / SPOF infrastructure CVEs (cloud, VPN/edge, OS, core networking)
- 20%: Global macroscopic internet outage frequency (Georgia Tech IODA v2)
- 10%: Global physical network recovery duration (IODA v2 median MTTR)
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.db import get_conn

MONTH_EN_SHORT = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
    7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec",
}

MONTH_EN_FULL = {
    1: "January", 2: "February", 3: "March", 4: "April", 5: "May", 6: "June",
    7: "July", 8: "August", 9: "September", 10: "October", 11: "November", 12: "December",
}

SCENARIO_PRESETS: dict[str, dict[str, Any]] = {
    "stagnant": {
        "id": "stagnant",
        "label": "Stagnant defense (+0%/yr, 3.0x 2024 baseline)",
        "short": "Stagnant (+0%/yr)",
        "capacity_mult": 3.0,
        "defense_growth_yr": 0.00,
    },
    "base": {
        "id": "base",
        "label": "Baseline defense adaptation (+8%/yr, 3.0x 2024 baseline)",
        "short": "Baseline (+8%/yr)",
        "capacity_mult": 3.0,
        "defense_growth_yr": 0.08,
    },
    "adaptive": {
        "id": "adaptive",
        "label": "AI-accelerated defense (+16%/yr, 3.5x 2024 baseline)",
        "short": "AI-Defense (+16%/yr)",
        "capacity_mult": 3.5,
        "defense_growth_yr": 0.16,
    },
}

# Verified real-world non-trend structural discontinuities (audited against primary advisories & preprints)
STRUCTURAL_SHOCKS: list[dict[str, Any]] = [
    {
        "id": "dec_2026_azure_cascade",
        "date": "2026-12-14",
        "category": "Hyperscaler SPOF Cascade",
        "severity": "warn",
        "title": "Microsoft Azure Storage (RDAgent) & M365 multi-region outage grounds ~300 IndiGo flights; simultaneous Meta disruption",
        "detail": (
            "Starting ~17:20 UTC on Dec 13 into Dec 14 (~11h window), memory corruption in Azure's Host Agent "
            "(RDAgent) triggered multi-region storage and M365 failures, halting check-in/reservation systems at "
            "India's largest airline IndiGo (~287-300 flights canceled, >51,000 passengers affected). A separate "
            "internal fault simultaneously disrupted Meta (WhatsApp, Instagram, Facebook). Confirmed "
            "software/infrastructure faults, not a cyberattack."
        ),
        "model_relevance": (
            "Empirical cloud-to-physical cascade (cloud_infra -> transport_logistics): internal hyperscaler agent "
            "bugs propagate across physical aviation without a single malicious packet."
        ),
        "sources": [
            {"label": "Microsoft Azure Status History", "url": "https://azure.status.microsoft/en-us/status/history/"},
        ],
    },
    {
        "id": "dec_2026_nspm19",
        "date": "2026-12-11",
        "category": "AI Defense Mandate & 0-Day Wave",
        "severity": "critical",
        "title": "White House issues NSPM-19 ('Cybersecurity in the Era of Super Intelligence') amid active enterprise 0-day wave",
        "detail": (
            "Signed Dec 11, 2026, National Security Presidential Memorandum 19 puts federal civilian agencies on "
            "30/60/90-day deadlines to inventory all internet-facing IT/OT assets and deploy AI-assisted defense "
            "tools, responding to machine-speed exploitation across December zero-days in Microsoft ASP.NET/IIS "
            "(NemesIIS), Exchange, OnlyOffice, and Cisco ASA/FTD."
        ),
        "model_relevance": (
            "Direct policy signal for defense adaptation C(t): tests whether mandated AI-assisted defense can move "
            "real-world infrastructure toward the +16%/yr adaptive trajectory."
        ),
        "sources": [
            {"label": "CISA KEV Catalog", "url": "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"},
            {"label": "White House Briefings", "url": "https://www.whitehouse.gov/"},
        ],
    },
    {
        "id": "dec_2026_quantum_ecdlp",
        "date": "2026-12-08",
        "category": "Quantum Horizon (Theoretical)",
        "severity": "warn",
        "title": "Google Quantum AI models ~21s parallel ECDLP key recovery across networked quantum fleet",
        "detail": (
            "Preprint arXiv:2612.13694 (Khattar, Zalcman, Babbush, Gidney & Ekera) splits Shor's algorithm into "
            "reusable pre-computation and a ~21s post-key phase across 13 quantum-networked (or 37 classically-networked) "
            "fault-tolerant machines, raising theoretical Bitcoin mempool race probability to 96.6% (exp(-21/600)). "
            "Strictly theoretical forecast: required fault-tolerant quantum hardware does not exist today."
        ),
        "model_relevance": (
            "Distinct from classical AI breakthroughs, yet both compress the long-term margin around the same "
            "multi-year post-quantum migration bottleneck (TLS, IoT, digital identity, crypto)."
        ),
        "sources": [
            {"label": "arXiv:2612.13694 (Google Quantum AI / KTH)", "url": "https://arxiv.org/abs/2612.13694"},
        ],
    },
    {
        "id": "dec_2026_apereo_tto",
        "date": "2026-12-07",
        "category": "AI Attack Velocity (TTO)",
        "severity": "critical",
        "title": "CrowdStrike: lone operator + LLM agent hits 3 enterprises via non-CVE Apereo CAS flaw (<6m crypto RE)",
        "detail": (
            "Between Oct 4–9, 2026 (disclosed Dec 7), one human-guided LLM agent compromised a US logistics firm and "
            "two insurers through an unauthenticated SpEL injection in Apereo CAS (patched in 7.3.8.3; no CVE assigned "
            "at exploitation). The agent reverse-engineered a proprietary encryption class in under 6 minutes and stole "
            "~9,000 TOTP MFA seeds, Kerberos keytabs, SAML signing keys, and TLS secrets in 69–74 minutes."
        ),
        "model_relevance": (
            "Empirical proof of Time-to-Objective (TTO) collapse and the non-CVE blind spot: non-CVE flaws never "
            "enter CISA KEV, and stolen MFA/SAML keys remain dangerous after the vulnerability is patched."
        ),
        "sources": [
            {"label": "CrowdStrike Technical Report", "url": "https://www.crowdstrike.com/en-us/blog/crowdstrike-observed-llm-assisted-campaign-against-apereo-cas/"},
        ],
    },
    {
        "id": "dec_2026_ecc",
        "date": "2026-12-02",
        "category": "Cryptographic Margin",
        "severity": "critical",
        "title": "Frontier AI models uncover classical ECC (P-256) weakness; NSA/CISA accelerate PQC migration",
        "detail": (
            "Unreleased frontier models at Anthropic (Oct 2026) and OpenAI (Nov 2026) independently identified "
            "classical mathematical weaknesses affecting 256-bit elliptic-curve margins (notably P-256). "
            "On Dec 2, NSA/CISA issued an urgent post-quantum migration advisory; on Dec 5, Anthropic, OpenAI, "
            "Google, Microsoft, and Amazon clarified RSA-2048 and NIST PQC standards remain intact, while pulling "
            "internal PQC migration deadlines forward to H1 2027."
        ),
        "model_relevance": (
            "Demonstrates an offense/migration asymmetry: AI compressed cryptanalytic discovery to ~1 month "
            "across independent labs, while global infrastructure migration takes years."
        ),
        "sources": [
            {"label": "NSA / CISA PQC Advisory", "url": "https://www.nsa.gov/Cybersecurity/Post-Quantum-Cybersecurity-Resources/"},
            {"label": "Anthropic", "url": "https://www.anthropic.com/"},
        ],
    },
    {
        "id": "2024_2026_prepositioning",
        "date": "2024–2026",
        "category": "Covert Pre-Positioning",
        "severity": "high",
        "title": "Persistent state-actor pre-positioning in telecoms, energy & water (Volt / Salt Typhoon)",
        "detail": (
            "Joint CISA/NSA/FBI advisories documented long-term living-off-the-land intrusions inside critical "
            "communications, power, and water networks held dormant for geopolitical leverage."
        ),
        "model_relevance": (
            "Documents the core intelligence blind spot: covertly pre-positioned capabilities register as zero "
            "in public outage telemetry until activation."
        ),
        "sources": [
            {"label": "CISA Advisories", "url": "https://www.cisa.gov/news-events/cybersecurity-advisories"},
        ],
    },
    {
        "id": "jul_2024_crowdstrike",
        "date": "2024-07-19",
        "category": "Monoculture SPOF",
        "severity": "high",
        "title": "CrowdStrike Falcon kernel update takes ~8.5M Windows endpoints offline globally",
        "detail": (
            "A single defective content configuration update cascaded simultaneously across airlines, hospitals, "
            "banks, and emergency services worldwide — requiring manual host-level recovery."
        ),
        "model_relevance": (
            "Empirical benchmark of discontinuous monoculture tail risk: zero prior signal on smooth attack "
            "curves before instantaneous global impact."
        ),
        "sources": [
            {"label": "Microsoft Post-Incident Analysis", "url": "https://blogs.microsoft.com/blog/2024/07/20/helping-our-customers-through-the-crowdstrike-outage/"},
        ],
    },
]


def _fmt_month_en(ym: str, full: bool = False) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    names = MONTH_EN_FULL if full else MONTH_EN_SHORT
    return f"{names[m]} {y}"


def compute_global_extrapolation(
    db_path: Path | None = None,
    scenario: str = "base",
    capacity_mult: float | None = None,
    defense_growth_yr: float | None = None,
) -> dict[str, Any]:
    """Compute global A(t) vs adapting C(t) trajectory + quarterly Time-to-Exploit collapse metrics."""
    preset = SCENARIO_PRESETS.get(scenario, SCENARIO_PRESETS["base"])
    mult = float(np.clip(capacity_mult if capacity_mult is not None else preset["capacity_mult"], 1.8, 5.0))
    def_yr = float(np.clip(defense_growth_yr if defense_growth_yr is not None else preset["defense_growth_yr"], 0.0, 0.30))

    now_utc = datetime.now(timezone.utc)
    first_of_cur_month = now_utc.strftime("%Y-%m-01")
    last_complete = pd.Period(now_utc.strftime("%Y-%m"), freq="M") - 1
    months = pd.period_range("2024-01", last_complete, freq="M").astype(str).tolist()
    n_obs = len(months)
    last_t = n_obs - 1

    with get_conn(db_path) as conn:
        kev_rows = conn.execute(
            """
            SELECT event_date, raw_meta_json
            FROM events
            WHERE source_id = 'cisa_kev' AND event_date >= '2023-01-01'
            """
        ).fetchall()
        ioda_rows = conn.execute(
            """
            SELECT event_date, duration_hours, is_major_disruption
            FROM events
            WHERE source_id = 'ioda_v2' AND event_date >= '2024-01-01' AND event_date < ?
            """,
            (first_of_cur_month,),
        ).fetchall()
        cloud_rows = conn.execute(
            """
            SELECT duration_hours, is_major_disruption
            FROM events
            WHERE source_group = 'infra_status_panel'
              AND event_date >= date('now', '-45 day')
            """
        ).fetchall()

    kev_items = []
    for r in kev_rows:
        meta = json.loads(r["raw_meta_json"] or "{}")
        ev_date = str(r["event_date"])
        tte = meta.get("tte_days")
        kev_items.append(
            {
                "date": ev_date,
                "ym": ev_date[:7],
                "year": int(ev_date[:4]),
                "month": int(ev_date[5:7]),
                "tte": int(tte) if tte is not None else None,
                "spof": bool(meta.get("is_spof_vendor")),
            }
        )
    kdf = pd.DataFrame(kev_items) if kev_items else pd.DataFrame(columns=["date", "ym", "year", "month", "tte", "spof"])
    kdf_complete = kdf[kdf["date"] < first_of_cur_month]

    idf = pd.DataFrame([dict(r) for r in ioda_rows]) if ioda_rows else pd.DataFrame(columns=["event_date", "duration_hours", "is_major_disruption"])
    if not idf.empty:
        idf["ym"] = idf["event_date"].str[:7]
        idf["duration_hours"] = idf["duration_hours"].astype(float)

    fast_m = (
        kdf_complete[kdf_complete["tte"].notna() & (kdf_complete["tte"] <= 14)]
        .groupby("ym").size().reindex(months, fill_value=0).astype(float)
    )
    spof_m = (
        kdf_complete[kdf_complete["spof"]]
        .groupby("ym").size().reindex(months, fill_value=0).astype(float)
    )
    ioda_n = (
        idf.groupby("ym").size().reindex(months, fill_value=0).astype(float)
        if not idf.empty else pd.Series(0.0, index=months)
    )
    ioda_mttr = (
        idf.groupby("ym")["duration_hours"].median().reindex(months, fill_value=np.nan).astype(float)
        if not idf.empty else pd.Series(1.5, index=months)
    )

    # Guard against partial/timed-out monthly IODA API chunks: if a month has < 20 country events
    # (when other months have normal coverage >= 20), carry forward the last valid month rather than
    # letting 1-2 multi-day carry-over events distort monthly frequency or median MTTR.
    if (ioda_n >= 20).any():
        sparse_mask = ioda_n < 20
        ioda_n = ioda_n.mask(sparse_mask).ffill().bfill().fillna(1.0)
        ioda_mttr = ioda_mttr.mask(sparse_mask).ffill().bfill().fillna(1.5)
    else:
        ioda_mttr = ioda_mttr.ffill().bfill().fillna(1.5)

    base_fast = max(float(fast_m.iloc[:12].mean()), 1.0)
    base_spof = max(float(spof_m.iloc[:12].mean()), 1.0)
    base_ioda = max(float(ioda_n.iloc[:12].mean()), 1.0)
    base_mttr = max(float(ioda_mttr.iloc[:12].mean()), 0.5)

    n_fast = fast_m / base_fast
    n_spof = spof_m / base_spof
    n_ioda = ioda_n / base_ioda
    # Winsorize single-month MTTR ratio at 6.0x baseline to prevent telemetry artifacts from dominating A(t)
    n_mttr = (ioda_mttr / base_mttr).clip(upper=6.0)

    a_actual = (0.45 * n_fast + 0.25 * n_spof + 0.20 * n_ioda + 0.10 * n_mttr).to_numpy(dtype=float) * 100.0
    t = np.arange(n_obs, dtype=float)

    slope_lin, intercept_lin = np.polyfit(t, a_actual, 1)
    y_hat_lin = intercept_lin + slope_lin * t
    s_err = float(np.sqrt(np.sum((a_actual - y_hat_lin) ** 2) / max(1, n_obs - 2)))
    t_mean = float(np.mean(t))
    s_xx = float(np.sum((t - t_mean) ** 2))

    slope_exp, _ = np.polyfit(t, np.log(np.maximum(a_actual, 1.0)), 1)
    exp_growth_yr = float((np.exp(slope_exp * 12.0) - 1.0) * 100.0)

    g_mo = (1.0 + def_yr) ** (1.0 / 12.0) - 1.0

    def _cap_at(i: int, m_val: float = mult, g_val: float = g_mo) -> float:
        return (m_val * 100.0) * ((1.0 + g_val) ** max(0.0, float(i) - 6.0))

    a_smooth = pd.Series(a_actual).rolling(3, min_periods=1).mean().to_numpy(dtype=float)
    a_anchor = float(a_smooth[-1])
    c_now = _cap_at(last_t)
    current_load_pct = (a_anchor / c_now) * 100.0
    yoy_a_pct = float(((a_anchor / max(float(np.mean(a_actual[-15:-12])), 1.0)) - 1.0) * 100.0) if n_obs >= 15 else 0.0

    def _find_hits(m_val: float, def_rate: float) -> tuple[int | None, int | None]:
        gm = (1.0 + def_rate) ** (1.0 / 12.0) - 1.0
        he: int | None = None
        hl: int | None = None
        for i in range(last_t, last_t + 121):
            c_i = _cap_at(i, m_val, gm)
            dt = float(i - last_t)
            if he is None and (a_anchor * np.exp(slope_exp * dt)) >= c_i:
                he = i
            if hl is None and (a_anchor + slope_lin * dt) >= c_i:
                hl = i
        return he, hl

    hit_exp_i, hit_lin_i = _find_hits(mult, def_yr)
    # Cross-scenario sensitivity bounds (stagnant vs adaptive)
    hit_fast_bound, _ = _find_hits(SCENARIO_PRESETS["stagnant"]["capacity_mult"], SCENARIO_PRESETS["stagnant"]["defense_growth_yr"])
    hit_slow_bound, _ = _find_hits(SCENARIO_PRESETS["adaptive"]["capacity_mult"], SCENARIO_PRESETS["adaptive"]["defense_growth_yr"])

    def _fmt_hit(hit_i: int | None) -> dict[str, Any]:
        if hit_i is None:
            return {
                "reaches": False,
                "already_crossed": False,
                "ym": None,
                "label": "Defense holds",
                "short": "Not breached",
                "months_from_now": None,
                "value_at_cross": None,
            }
        ahead = hit_i - last_t
        ym_str = str(pd.Period("2024-01", freq="M") + hit_i)
        val = round(_cap_at(hit_i), 1)
        return {
            "reaches": True,
            "already_crossed": ahead <= 0,
            "ym": ym_str,
            "label": _fmt_month_en(ym_str, full=True),
            "short": _fmt_month_en(ym_str, full=False),
            "months_from_now": max(0, ahead),
            "value_at_cross": val,
        }

    cross_exp = _fmt_hit(hit_exp_i)
    cross_lin = _fmt_hit(hit_lin_i)
    sensitivity_range = {
        "earliest_ym": str(pd.Period("2024-01", freq="M") + hit_fast_bound) if hit_fast_bound is not None else None,
        "latest_ym": str(pd.Period("2024-01", freq="M") + hit_slow_bound) if hit_slow_bound is not None else None,
    }

    relevant_ahead = [x for x in (cross_exp["months_from_now"], cross_lin["months_from_now"]) if x is not None and x <= 60]
    horizon = max(28, min(60, (max(relevant_ahead) + 8) if relevant_ahead else 42))

    future_months = [str(last_complete + k) for k in range(1, horizon + 1)]
    all_months = months + future_months
    all_labels = [_fmt_month_en(m, full=False) for m in all_months]

    actual_arr: list[float | None] = [round(float(v), 1) for v in a_actual] + [None] * horizon
    actual_smooth_arr: list[float | None] = [round(float(v), 1) for v in a_smooth] + [None] * horizon
    defense_arr: list[float] = [round(_cap_at(i), 1) for i in range(len(all_months))]
    exp_arr: list[float | None] = []
    lin_arr: list[float | None] = []
    band_low: list[float | None] = []
    band_high: list[float | None] = []

    y_cap_ceil = max(defense_arr) * 1.45
    for i in range(len(all_months)):
        dt = float(i - last_t)
        if i < last_t:
            exp_arr.append(None)
            lin_arr.append(None)
            band_low.append(None)
            band_high.append(None)
        elif i == last_t:
            exp_arr.append(round(a_anchor, 1))
            lin_arr.append(round(a_anchor, 1))
            band_low.append(round(a_anchor, 1))
            band_high.append(round(a_anchor, 1))
        else:
            y_l = float(a_anchor + slope_lin * dt)
            y_e = float(a_anchor * np.exp(slope_exp * dt))
            se_pred = s_err * float(np.sqrt(dt / 6.0 + ((i - t_mean) ** 2) / max(s_xx, 1.0))) * 0.75
            exp_arr.append(round(min(y_cap_ceil, max(0.0, y_e)), 1))
            lin_arr.append(round(min(y_cap_ceil, max(0.0, y_l)), 1))
            band_low.append(round(max(0.0, y_l - 1.28 * se_pred), 1))
            band_high.append(round(min(y_cap_ceil, y_l + 1.28 * se_pred), 1))

    target_ym = cross_exp["ym"] if cross_exp["reaches"] else (cross_lin["ym"] if cross_lin["reaches"] else None)
    target_iso_utc = f"{target_ym}-01T00:00:00Z" if target_ym else None

    if cross_exp["reaches"] and cross_lin["reaches"]:
        headline_date = f"{cross_exp['label']} — {cross_lin['label']}"
        headline_sub = (
            f"At +{exp_growth_yr:.0f}%/yr acceleration, pressure overtakes defense (+{int(def_yr*100)}%/yr) "
            f"in {cross_exp['months_from_now']} months (linear: {cross_lin['months_from_now']} months)."
        )
        severity = "danger" if cross_exp["months_from_now"] <= 24 else "warn"
    elif cross_exp["reaches"]:
        headline_date = f"~{cross_exp['label']}"
        headline_sub = (
            f"Defense (+{int(def_yr*100)}%/yr) contains linear growth, while exponential acceleration "
            f"(+{exp_growth_yr:.0f}%/yr) crosses capacity in ~{cross_exp['months_from_now']} months."
        )
        severity = "warn" if cross_exp["months_from_now"] <= 48 else "ok"
    else:
        headline_date = "Defense holds on smooth trend"
        headline_sub = f"At +{int(def_yr*100)}%/yr adaptation, smooth growth is contained."
        severity = "ok"

    tte_quarters = []
    if not kdf.empty:
        kdf["q"] = kdf["year"].astype(str) + "-Q" + (((kdf["month"] - 1) // 3) + 1).astype(str)
        for q, g in kdf.groupby("q"):
            valid = g[g["tte"].notna()]
            if len(valid) == 0:
                continue
            fast14 = int((valid["tte"] <= 14).sum())
            fast7 = int((valid["tte"] <= 7).sum())
            zday = int((valid["tte"] <= 1).sum())
            is_partial = q == f"{now_utc.year}-Q{((now_utc.month - 1) // 3) + 1}"
            if is_partial:
                q_start_m = ((now_utc.month - 1) // 3) * 3 + 1
                days_elapsed = max(15, (now_utc - datetime(now_utc.year, q_start_m, 1, tzinfo=timezone.utc)).days)
                pace_mult = 91.25 / days_elapsed
            else:
                pace_mult = 1.0
            tte_quarters.append(
                {
                    "quarter": q,
                    "partial": is_partial,
                    "total_kev": int(len(valid)),
                    "fast14_count": fast14,
                    "fast14_monthly_pace": round((fast14 * pace_mult) / 3.0, 1),
                    "fast7_count": fast7,
                    "zero_day_count": zday,
                    "share_fast14_pct": round((fast14 / len(valid)) * 100.0, 1),
                    "median_tte_days": round(float(valid["tte"].median()), 1),
                }
            )

    latest_q = tte_quarters[-1] if tte_quarters else {}
    q_2024_fast = round(float(fast_m.iloc[:12].mean()), 1)
    q_now_fast = round(float(fast_m.iloc[-3:].mean()), 1)

    mttr_2024 = round(float(ioda_mttr.iloc[:12].mean()), 2)
    mttr_now = round(float(ioda_mttr.iloc[-3:].mean()), 2)
    ioda_freq_change_pct = round(((float(ioda_n.iloc[-3:].mean()) / base_ioda) - 1.0) * 100.0, 1)
    cloud_durs = [float(r["duration_hours"]) for r in cloud_rows if r["duration_hours"] is not None]
    cloud_mttr_45d = round(float(np.median(cloud_durs)), 2) if cloud_durs else 0.0

    sensors = {
        "patch_window": {
            "title": "Patch Window (Upper-Bound TTE)",
            "value": f"{latest_q.get('median_tte_days', 'N/A')} d",
            "status": "danger" if (latest_q.get("median_tte_days") or 99) < 14 else "warn",
            "status_label": "Breached (< 14d patch window)" if (latest_q.get("median_tte_days") or 99) < 14 else "Near threshold",
            "detail": (
                f"{latest_q.get('share_fast14_pct', 0)}% of active KEVs exploited within 14 days "
                f"({q_now_fast:.0f}/mo vs {q_2024_fast:.0f}/mo in 2024). Note: KEV.dateAdded - CVE.datePublished is an upper bound."
            ),
        },
        "network_mttr": {
            "title": "Internet Recovery Speed (IODA MTTR)",
            "value": f"{mttr_now:.1f} h",
            "status": "danger" if mttr_now > mttr_2024 * 1.4 else ("warn" if ioda_freq_change_pct > 25 else "ok"),
            "status_label": "Physical layer holding" if mttr_now <= mttr_2024 * 1.3 else "Recovery slowing",
            "detail": (
                f"2024 baseline: {mttr_2024:.1f}h · Cloud panel (45d): {cloud_mttr_45d:.1f}h · "
                f"IODA country outage frequency: {'+' if ioda_freq_change_pct >= 0 else ''}{ioda_freq_change_pct}% vs 2024."
            ),
        },
        "spof_pressure": {
            "title": "Monoculture Hub Pressure (SPOF)",
            "value": f"{round(float(spof_m.iloc[-3:].mean()), 1)} / mo",
            "status": "danger" if float(spof_m.iloc[-3:].mean()) > base_spof * 2.0 else "warn",
            "status_label": f"{float(spof_m.iloc[-3:].mean()) / base_spof:.1f}x vs 2024",
            "detail": (
                f"Active KEVs in cloud, VPN/edge, OS & network core (Cisco, Fortinet, Microsoft, Ivanti, Linux). "
                f"2024 avg: {base_spof:.1f}/mo."
            ),
        },
    }

    return {
        "scope": "Global (no country splits, commercial ransomware excluded)",
        "scenario": scenario if scenario in SCENARIO_PRESETS else "custom",
        "presets": list(SCENARIO_PRESETS.values()),
        "capacity_mult": round(mult, 2),
        "defense_growth_yr_pct": round(def_yr * 100.0, 1),
        "exp_attack_growth_yr_pct": round(exp_growth_yr, 1),
        "last_complete_month": months[-1],
        "last_complete_month_label": _fmt_month_en(months[-1], full=False),
        "today_index": last_t,
        "current_pressure_index": round(a_anchor, 1),
        "current_defense_index": round(c_now, 1),
        "current_load_pct": round(current_load_pct, 1),
        "yoy_growth_pct": round(yoy_a_pct, 1),
        "headline_date": headline_date,
        "headline_sub": headline_sub,
        "severity": severity,
        "target_ym": target_ym,
        "target_iso_utc": target_iso_utc,
        "sensitivity_range": sensitivity_range,
        "crossing_exp": cross_exp,
        "crossing_linear": cross_lin,
        "months": all_months,
        "labels": all_labels,
        "actual": actual_arr,
        "actual_smooth": actual_smooth_arr,
        "defense_capacity": defense_arr,
        "exponential": exp_arr,
        "linear": lin_arr,
        "band_low": band_low,
        "band_high": band_high,
        "sensors": sensors,
        "sensor_metrics": {
            "median_tte_days": latest_q.get("median_tte_days"),
            "share_fast14_pct": latest_q.get("share_fast14_pct"),
            "fast14_now_per_mo": q_now_fast,
            "fast14_2024_per_mo": q_2024_fast,
            "mttr_now_h": mttr_now,
            "mttr_2024_h": mttr_2024,
            "cloud_mttr_45d_h": cloud_mttr_45d,
            "ioda_freq_change_pct": ioda_freq_change_pct,
            "spof_now_per_mo": round(float(spof_m.iloc[-3:].mean()), 1),
            "spof_2024_per_mo": round(base_spof, 1),
            "spof_ratio": round(float(spof_m.iloc[-3:].mean()) / base_spof, 2),
        },
        "tte_quarters": tte_quarters,
        "structural_shocks": STRUCTURAL_SHOCKS,
        "blind_spot_warning": (
            "A smooth trend measures observed degradation of defense margins. It cannot predict the exact date of "
            "discontinuous tail shocks — monoculture software failures (CrowdStrike-class), abrupt cryptographic "
            "breaks, or covert state pre-positioning (Volt Typhoon-class) that register as zero until activation."
        ),
    }
