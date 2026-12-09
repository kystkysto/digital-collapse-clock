"""Model 3: Exponential Hawkes Process MLE (Ogata O(N) & fast discrete-day C-lfilter) for self-exciting clusters."""
from __future__ import annotations

from typing import Any

import numpy as np
from scipy.optimize import minimize
from scipy.signal import lfilter
from scipy.stats import chi2


def _hawkes_neg_loglik_point(params: np.ndarray, times: np.ndarray, horizon_t: float) -> float:
    """Continuous-time Ogata O(N) negative log-likelihood for <= 1200 events."""
    mu = float(np.exp(params[0]))
    branching = float(1.0 / (1.0 + np.exp(-params[1]))) * 0.985
    tau = float(np.exp(params[2]))
    alpha = branching / tau

    n_events = len(times)
    if n_events == 0 or horizon_t <= 0:
        return 1e12

    dt = np.diff(times)
    decay = np.exp(-dt / tau)

    log_sum = np.log(max(mu, 1e-12))
    a_prev = 0.0
    for i in range(1, n_events):
        a_curr = decay[i - 1] * (1.0 + a_prev)
        lam = mu + alpha * a_curr
        if lam <= 1e-12 or not np.isfinite(lam):
            return 1e12
        log_sum += np.log(lam)
        a_prev = a_curr

    integral = mu * horizon_t + branching * float(np.sum(1.0 - np.exp(-(horizon_t - times) / tau)))
    nll = integral - log_sum
    return float(nll) if np.isfinite(nll) else 1e12


def _hawkes_neg_loglik_daily(params: np.ndarray, daily_counts: np.ndarray) -> float:
    """Fast vectorized discrete-time Poisson-Hawkes NLL via scipy.signal.lfilter (C speed)."""
    mu = float(np.exp(params[0]))
    branching = float(1.0 / (1.0 + np.exp(-params[1]))) * 0.985
    tau = float(np.exp(params[2]))
    r = float(np.exp(-1.0 / tau))
    # Kernel normalized so Σ_{k>=1} w_k = branching -> w_k = branching * (1 - r) * r^{k-1}
    shifted = np.concatenate(([0.0], daily_counts[:-1]))
    kernel_resp = lfilter([1.0], [1.0, -r], shifted)
    lam = mu + branching * (1.0 - r) * kernel_resp
    if np.any(lam <= 1e-12) or not np.all(np.isfinite(lam)):
        return 1e12
    # Poisson log-likelihood up to constant Σ log(k!): Σ (k_t log λ_t - λ_t)
    ll = float(np.sum(daily_counts * np.log(lam) - lam))
    return -ll if np.isfinite(ll) else 1e12


def fit_hawkes_process(
    event_day_offsets: np.ndarray,
    horizon_days: float,
    stream_name: str,
    eval_points: int = 120,
) -> dict[str, Any]:
    """Fit exponential Hawkes process by MLE and test against homogeneous Poisson null."""
    t_arr = np.sort(np.asarray(event_day_offsets, dtype=float))
    t_arr = t_arr[(t_arr >= 0.0) & (t_arr <= horizon_days)]
    n_events = len(t_arr)

    if n_events < 12 or horizon_days < 14:
        base_rate = n_events / max(horizon_days, 1.0)
        return {
            "stream": stream_name,
            "n_events": n_events,
            "horizon_days": round(float(horizon_days), 1),
            "mu": round(base_rate, 4),
            "alpha": 0.0,
            "tau_days": 0.0,
            "branching_ratio": 0.0,
            "current_intensity": round(base_rate, 4),
            "excitation_ratio": 1.0,
            "lrt_stat": 0.0,
            "lrt_pvalue": 1.0,
            "self_exciting_confirmed": False,
            "intensity_series": [],
        }

    T_int = max(14, int(np.ceil(horizon_days)))
    rate_pois = n_events / float(T_int)
    use_daily = n_events > 100

    inits = [
        np.array([np.log(max(rate_pois * 0.6, 1e-4)), -0.5, np.log(5.0)]),
        np.array([np.log(max(rate_pois * 0.4, 1e-4)), 0.5, np.log(14.0)]),
        np.array([np.log(max(rate_pois * 0.8, 1e-4)), -1.5, np.log(2.0)]),
    ]
    bounds = [
        (np.log(1e-5), np.log(max(rate_pois * 3.0, 40.0))),
        (-6.0, 4.0),
        (np.log(0.5), np.log(60.0)),
    ]

    if use_daily:
        day_bins = np.clip(np.floor(t_arr).astype(int), 0, T_int - 1)
        daily_counts = np.bincount(day_bins, minlength=T_int).astype(float)
        ll_pois = float(np.sum(daily_counts * np.log(max(rate_pois, 1e-12)) - rate_pois))
        best_res = None
        for x0 in inits:
            res = minimize(_hawkes_neg_loglik_daily, x0, args=(daily_counts,), method="L-BFGS-B", bounds=bounds)
            if best_res is None or res.fun < best_res.fun:
                best_res = res

        mu = float(np.exp(best_res.x[0]))
        branching = float(1.0 / (1.0 + np.exp(-best_res.x[1]))) * 0.985
        tau = float(np.exp(best_res.x[2]))
        alpha = branching / tau
        ll_hawkes = -float(best_res.fun)
        T = float(T_int)

        r = float(np.exp(-1.0 / tau))
        shifted = np.concatenate(([0.0], daily_counts[:-1]))
        lam_daily = mu + branching * (1.0 - r) * lfilter([1.0], [1.0, -r], shifted)
        start_i = max(0, T_int - eval_points)
        intensities = [
            {"day_offset": round(float(i - (T_int - 1)), 1), "lambda": round(float(lam_daily[i]), 4)}
            for i in range(start_i, T_int)
        ]
    else:
        unique_days, counts = np.unique(np.floor(t_arr), return_counts=True)
        spread_times: list[float] = []
        for day, cnt in zip(unique_days, counts):
            if cnt == 1:
                spread_times.append(float(day) + 0.5)
            else:
                offsets = np.linspace(0.05, 0.95, int(cnt))
                spread_times.extend((float(day) + offsets).tolist())
        times = np.asarray(spread_times, dtype=float)
        T = max(float(horizon_days), float(times[-1]) + 0.5)
        rate_c = n_events / T
        ll_pois = n_events * np.log(max(rate_c, 1e-12)) - n_events

        best_res = None
        for x0 in inits:
            res = minimize(_hawkes_neg_loglik_point, x0, args=(times, T), method="L-BFGS-B", bounds=bounds)
            if best_res is None or res.fun < best_res.fun:
                best_res = res

        mu = float(np.exp(best_res.x[0]))
        branching = float(1.0 / (1.0 + np.exp(-best_res.x[1]))) * 0.985
        tau = float(np.exp(best_res.x[2]))
        alpha = branching / tau
        ll_hawkes = -float(best_res.fun)

        grid_start = max(0.0, T - eval_points)
        grid = np.linspace(grid_start, T, min(eval_points, max(20, int(T - grid_start) + 1)))
        intensities = []
        for g_t in grid:
            past = times[times < g_t]
            val = mu + alpha * float(np.sum(np.exp(-(g_t - past) / tau))) if len(past) else mu
            intensities.append({"day_offset": round(float(g_t - T), 1), "lambda": round(val, 4)})

    lrt_stat = max(0.0, 2.0 * (ll_hawkes - ll_pois))
    lrt_pvalue = float(chi2.sf(lrt_stat, df=2))
    curr_lam = intensities[-1]["lambda"] if intensities else mu
    excitation_ratio = curr_lam / max(mu, 1e-6)

    return {
        "stream": stream_name,
        "n_events": n_events,
        "horizon_days": round(T, 1),
        "mu": round(mu, 4),
        "alpha": round(alpha, 4),
        "tau_days": round(tau, 2),
        "branching_ratio": round(branching, 3),
        "current_intensity": round(curr_lam, 4),
        "excitation_ratio": round(excitation_ratio, 2),
        "lrt_stat": round(lrt_stat, 2),
        "lrt_pvalue": round(lrt_pvalue, 6),
        "self_exciting_confirmed": bool(lrt_pvalue < 0.01 and branching >= 0.12),
        "intensity_series": intensities,
    }
