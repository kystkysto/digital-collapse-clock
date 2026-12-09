"""Model 4: Bayesian Negative-Binomial / Hawkes-Cascade-Queue Monte Carlo Forecaster & Nowcaster."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.config import CRITICAL_SECTOR_IDS, SECTOR_IDS


def estimate_reporting_delay_profile(lag_days_series: list[float]) -> dict[str, Any]:
    """Empirically estimate reporting delay CDF F(d) for days d = 0..14 from observed lags."""
    lags = [float(x) for x in lag_days_series if x is not None and 0.0 <= float(x) <= 90.0]
    if len(lags) < 20:
        cdf = {d: round(min(1.0, 0.45 + 0.045 * d), 3) for d in range(15)}
        return {"sample_size": len(lags), "median_lag_days": 2.0, "p90_lag_days": 9.0, "cdf_by_day": cdf}

    arr = np.asarray(lags, dtype=float)
    cdf = {d: round(float(np.mean(arr <= d)), 3) for d in range(15)}
    return {
        "sample_size": len(lags),
        "median_lag_days": round(float(np.median(arr)), 2),
        "p90_lag_days": round(float(np.percentile(arr, 90)), 2),
        "cdf_by_day": cdf,
    }


def apply_nowcast_adjustment(
    daily_counts: pd.Series,
    delay_profile: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return observed vs reporting-delay-adjusted counts for the last 90 days."""
    if daily_counts.empty:
        return []
    tail = daily_counts.tail(90)
    cdf = delay_profile.get("cdf_by_day", {})
    n = len(tail)
    out = []
    for idx, (dt, obs) in enumerate(tail.items()):
        age_days = (n - 1) - idx
        obs_val = float(obs)
        if age_days <= 14:
            completeness = max(0.35, float(cdf.get(age_days, 1.0)))
            nowcast = round(obs_val / completeness, 1)
            in_delay_window = completeness < 0.92
        else:
            completeness = 1.0
            nowcast = round(obs_val, 1)
            in_delay_window = False
        out.append(
            {
                "date": dt.strftime("%Y-%m-%d"),
                "observed": round(obs_val, 1),
                "nowcast": nowcast,
                "reporting_completeness": round(completeness, 3),
                "in_delay_window": in_delay_window,
            }
        )
    return out


def label_crisis_days(
    daily_major_counts: pd.Series,
    daily_sector_major: pd.DataFrame,
    daily_sector_rw_counts: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Apply formal measurable definitions of Level 1 and Level 2 crisis episodes."""
    idx = daily_major_counts.index
    sec = daily_sector_major.reindex(index=idx, columns=SECTOR_IDS, fill_value=0.0).copy()
    crit_cols = [c for c in SECTOR_IDS if c in CRITICAL_SECTOR_IDS]

    # Strictly causal rolling 180d quantile for critical-sector ransomware cluster anomalies
    if daily_sector_rw_counts is not None and not daily_sector_rw_counts.empty:
        rw = daily_sector_rw_counts.reindex(index=idx, columns=SECTOR_IDS, fill_value=0.0)
        for sid in crit_cols:
            s = rw[sid]
            q97 = s.shift(1).rolling(180, min_periods=30).quantile(0.97).fillna(999.0)
            surge = ((s >= 4.0) & (s > q97)).astype(float)
            sec[sid] = sec[sid] + surge

    eff_major = sec.sum(axis=1)
    roll3_crit = sec[crit_cols].rolling(3, min_periods=1).sum()
    distinct_crit_72h = (roll3_crit >= 1.0).sum(axis=1)

    l1_day = (eff_major.values >= 1.0).astype(int)
    l2_day = (distinct_crit_72h.values >= 3).astype(int)
    # Count distinct episode onsets (avoid counting a single 3-day L2 window three times)
    l2_onset = np.zeros_like(l2_day)
    if len(l2_day):
        l2_onset[0] = l2_day[0]
        l2_onset[1:] = ((l2_day[1:] == 1) & (l2_day[:-1] == 0)).astype(int)

    out = pd.DataFrame(index=idx)
    out["major_count"] = eff_major.values
    out["distinct_crit_sectors_72h"] = distinct_crit_72h.values
    out["level1_day"] = l1_day
    out["level2_day"] = l2_day
    out["level2_onset"] = l2_onset
    return out


def compute_bayesian_forecast(
    crisis_df: pd.DataFrame,
    daily_sector_effort: pd.DataFrame,
    capacities: dict[str, float],
    cascade_matrix: list[list[float]],
    hawkes_branching: float,
    hawkes_excitation_ratio: float,
    horizons: tuple[int, ...] = (7, 30, 90, 365),
    n_sims: int = 600,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute posterior predictive probabilities P(C_H | D_t) for Levels 1, 2, and scenario Level 3."""
    rng = np.random.default_rng(seed)

    if crisis_df.empty:
        return {"horizons": {}, "level3_disclaimer": "Insufficient data."}

    recent_180 = crisis_df.tail(180)
    hist_730 = crisis_df.tail(730)

    n_hist = len(hist_730)
    n_rec = len(recent_180)

    # Use distinct onsets for L2 so 3-day rolling windows are not triple-counted in Poisson hazard
    l2_col = "level2_onset" if "level2_onset" in crisis_df.columns else "level2_day"
    l1_events_eff = 0.5 * float(hist_730["level1_day"].sum()) + 1.0 * float(recent_180["level1_day"].sum())
    l1_days_eff = 0.5 * n_hist + 1.0 * n_rec
    l2_events_eff = 0.5 * float(hist_730[l2_col].sum()) + 1.0 * float(recent_180[l2_col].sum())
    l2_days_eff = 0.5 * n_hist + 1.0 * n_rec

    a1, b1 = 0.6 + l1_events_eff, 14.0 + l1_days_eff
    a2, b2 = 0.35 + l2_events_eff, 45.0 + l2_days_eff

    exc_excess = max(0.0, min(1.5, float(hawkes_excitation_ratio) - 1.0))
    tau_exc = 12.0

    # Coupled Monte Carlo for Level 3 (Systemic Collapse: 0 historical obs)
    # Includes emergency surge recovery capacity (+45% nonlinear mobilization when queues grow)
    sec_df = daily_sector_effort.reindex(columns=SECTOR_IDS, fill_value=0.0).tail(90)
    n_sec = len(SECTOR_IDS)
    cap_vec = np.array([max(1.0, float(capacities.get(sid, 24.0))) for sid in SECTOR_IDS], dtype=float)
    mean_sec = sec_df.mean(axis=0).to_numpy(dtype=float)
    var_sec = sec_df.var(axis=0).to_numpy(dtype=float)
    # Normalized demand relative to sector sustainable capacity
    rho_sec = np.clip(mean_sec / cap_vec, 0.05, 1.15)
    cv2 = np.clip(var_sec / np.maximum(mean_sec ** 2, 1.0), 0.25, 1.4)
    gamma_shape = 1.0 / cv2  # >= 0.71 -> fast Marsaglia-Tsang sampling
    gamma_scale = rho_sec * cv2  # in units of sector capacity C_s

    k_mat = np.asarray(cascade_matrix, dtype=float)
    crit_mask = np.array([sid in CRITICAL_SECTOR_IDS for sid in SECTOR_IDS], dtype=bool)
    br = max(0.0, min(0.85, float(hawkes_branching)))

    # Initial active queue in capacity-day units (B_s / C_s) strictly over last 14d
    init_b_units = np.zeros(n_sec, dtype=float)
    for row in sec_df.tail(14).to_numpy(dtype=float):
        init_b_units = np.maximum(0.0, init_b_units + (row / cap_vec) - 1.0)
    init_b_units = np.minimum(init_b_units, 2.0)

    max_h = max(horizons)
    l3_first_hit: dict[str, np.ndarray] = {}

    # Pre-draw normalized daily variability once and reuse across scenario scalings (fast!)
    base_draws = rng.gamma(shape=gamma_shape, scale=gamma_scale, size=(max_h, n_sims, n_sec))

    for scen_name, k_scale, shock_scale, tail_rate in [
        ("low", 0.80, 0.88, 0.0008),
        ("base", 1.00, 1.00, 0.0020),
        ("stress", 1.25, 1.15, 0.0045),
    ]:
        first_hit = np.full(n_sims, max_h + 1, dtype=int)
        k_scen = k_mat * k_scale
        backlog = np.tile(init_b_units, (n_sims, 1))  # in C_s day units
        streak = np.zeros(n_sims, dtype=int)
        theta_scale = rng.gamma(shape=18.0, scale=1.0 / 18.0, size=(n_sims, 1)) * shock_scale
        exc_state = np.full((n_sims, 1), 1.0 + exc_excess * 0.2)
        tail_probs = rng.random((max_h, n_sims))

        for day in range(1, max_h + 1):
            exc_state = 1.0 + (exc_state - 1.0) * 0.8825  # exp(-1/8)
            arrivals = base_draws[day - 1] * theta_scale * exc_state

            # Rare exogenous systemic cyber-shock hitting core hubs (Cloud / CDN / Supply Chain)
            tail_hit = tail_probs[day - 1] < tail_rate
            if np.any(tail_hit):
                n_hits = int(np.sum(tail_hit))
                hub_idx = rng.integers(0, 3, size=n_hits)
                arrivals[tail_hit, hub_idx] += rng.uniform(3.0, 6.5, size=n_hits)
                exc_state[tail_hit, 0] = np.minimum(2.2, exc_state[tail_hit, 0] + 0.45 * br)

            # Cascade spillovers trigger when sector demand exceeds buffer (1.10 C_s)
            excess = np.maximum(0.0, arrivals - 1.10)
            cascaded = arrivals + (excess @ k_scen.T)

            # Emergency surge capacity mobilization: up to +45% effective recovery throughput under stress
            eff_cap = 1.0 + 0.45 * (backlog / (backlog + 2.0))
            backlog = np.maximum(0.0, backlog + cascaded - eff_cap)

            # Level 3 formal scenario criterion:
            # >= 4 critical sectors simultaneously holding unresolved debt > 5 days of capacity
            # continuously for >= 7 days
            overloaded_crit = np.sum(backlog[:, crit_mask] > 5.0, axis=1)
            streak = np.where(overloaded_crit >= 4, streak + 1, 0)
            newly_hit = (streak >= 7) & (first_hit > max_h)
            first_hit[newly_hit] = day

        l3_first_hit[scen_name] = first_hit

    lam1_draws = rng.gamma(shape=a1, scale=1.0 / b1, size=n_sims)
    lam2_draws = rng.gamma(shape=a2, scale=1.0 / b2, size=n_sims)
    overdisp_factor = 1.0 / (1.0 + 0.25 * br)

    horizon_results: dict[str, Any] = {}
    for h in horizons:
        avg_boost = 1.0 + exc_excess * (tau_exc / h) * (1.0 - np.exp(-h / tau_exc)) * 0.35
        p1_samples = 1.0 - np.exp(-lam1_draws * h * avg_boost * overdisp_factor)
        p2_samples = 1.0 - np.exp(-lam2_draws * h * avg_boost * overdisp_factor)

        horizon_results[str(h)] = {
            "horizon_days": h,
            "level1_major": {
                "mean": round(float(np.mean(p1_samples)), 4),
                "ci_low": round(float(np.percentile(p1_samples, 5)), 4),
                "ci_high": round(float(np.percentile(p1_samples, 95)), 4),
            },
            "level2_cross_sector": {
                "mean": round(float(np.mean(p2_samples)), 4),
                "ci_low": round(float(np.percentile(p2_samples, 5)), 4),
                "ci_high": round(float(np.percentile(p2_samples, 95)), 4),
            },
            "level3_systemic_scenario": {
                "low": round(float(np.mean(l3_first_hit["low"] <= h)), 4),
                "base": round(float(np.mean(l3_first_hit["base"] <= h)), 4),
                "stress": round(float(np.mean(l3_first_hit["stress"] <= h)), 4),
                "historical_observations": 0,
            },
        }

    return {
        "horizons": horizon_results,
        "observed_rates": {
            "level1_days_last_180d": int(recent_180["level1_day"].sum()),
            "level2_episodes_last_180d": int(recent_180[l2_col].sum()),
            "level3_historical_observations": 0,
            "window_days_evaluated": len(recent_180),
        },
        "level3_disclaimer": (
            "Level 3 (systemic collapse: >=4 critical sectors holding >5 days of capacity backlog continuously "
            "for >=7 days, including +45% emergency reserve mobilization) has 0 historical observations. "
            "Shown as a 600-trajectory coupled Monte Carlo scenario band, not a calibrated objective probability."
        ),
    }
