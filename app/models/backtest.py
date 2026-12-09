"""Rolling walk-forward backtest comparing Bayesian adaptive model vs naive seasonal baseline."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def _brier_score(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    return float(np.mean((y_prob - y_true) ** 2))


def _roc_auc(y_true: np.ndarray, y_prob: np.ndarray) -> float | None:
    pos = y_true == 1
    neg = y_true == 0
    n_pos = int(np.sum(pos))
    n_neg = int(np.sum(neg))
    if n_pos == 0 or n_neg == 0:
        return None
    # Mann-Whitney U equivalence
    order = np.argsort(y_prob)
    ranks = np.empty_like(order, dtype=float)
    ranks[order] = np.arange(1, len(y_prob) + 1)
    # Handle ties by averaging ranks
    unique_vals, inv, counts = np.unique(y_prob, return_inverse=True, return_counts=True)
    if np.any(counts > 1):
        for idx_u, cnt in enumerate(counts):
            if cnt > 1:
                mask = inv == idx_u
                ranks[mask] = np.mean(ranks[mask])
    sum_pos_ranks = float(np.sum(ranks[pos]))
    auc = (sum_pos_ranks - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)
    return round(float(auc), 3)


def _calibration_bins(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 5) -> list[dict[str, Any]]:
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    bins = []
    for i in range(n_bins):
        lo, hi = float(edges[i]), float(edges[i + 1])
        mask = (y_prob >= lo) & (y_prob <= hi if i == n_bins - 1 else y_prob < hi)
        cnt = int(np.sum(mask))
        bins.append(
            {
                "range": f"{int(lo*100)}–{int(hi*100)}%",
                "count": cnt,
                "pred_mean": round(float(np.mean(y_prob[mask])), 3) if cnt else None,
                "actual_rate": round(float(np.mean(y_true[mask])), 3) if cnt else None,
            }
        )
    return bins


def run_walk_forward_backtest(
    crisis_df: pd.DataFrame,
    daily_pressure: pd.Series,
    horizon_days: int = 30,
    step_days: int = 7,
    min_train_days: int = 180,
) -> dict[str, Any]:
    """Strict point-in-time rolling walk-forward validation (no future leakage).

    At each weekly origin t0:
      - Model uses ONLY data <= t0: Bayesian exponentially-weighted hazard + short-term
        momentum / pressure z-score (KEV + infra + incidents).
      - Naive seasonal baseline predicts the historical base rate in the same calendar quarter
        (or expanding historical average when < 1 year available).
    Evaluates Level 1 (Major Disruption) and Level 2 (Cross-Sector Crisis) over next H days.
    """
    if len(crisis_df) < min_train_days + horizon_days + 21:
        return {
            "status": "insufficient_history",
            "horizon_days": horizon_days,
            "origins_evaluated": 0,
            "level1": None,
            "level2": None,
            "points": [],
        }

    dates = crisis_df.index
    pressure = daily_pressure.reindex(dates, fill_value=0.0).to_numpy(dtype=float)
    l1 = crisis_df["level1_day"].to_numpy(dtype=int)
    l2_col = "level2_onset" if "level2_onset" in crisis_df.columns else "level2_day"
    l2_event = crisis_df["level2_day"].to_numpy(dtype=int)
    l2_onset = crisis_df[l2_col].to_numpy(dtype=int)
    months = dates.month.to_numpy()

    origins = list(range(min_train_days, len(crisis_df) - horizon_days, step_days))
    y1_true, p1_mod, p1_base = [], [], []
    y2_true, p2_mod, p2_base = [], [], []
    timeline_points = []

    for t0 in origins:
        # Realized outcome in strictly future window (t0, t0 + H]
        fut_l1 = int(np.any(l1[t0 + 1 : t0 + 1 + horizon_days] > 0))
        fut_l2 = int(np.any(l2_event[t0 + 1 : t0 + 1 + horizon_days] > 0))

        # Historical data strictly <= t0
        hist_l1 = l1[: t0 + 1]
        hist_l2 = l2_onset[: t0 + 1]
        hist_p = pressure[: t0 + 1]

        # Compute recent 60d vs long-run intensity + pressure momentum
        rec_w = min(60, len(hist_l1))
        short_p = float(np.mean(hist_p[-21:]))
        long_p = float(np.mean(hist_p[-180:])) if len(hist_p) >= 60 else float(np.mean(hist_p))
        std_p = float(np.std(hist_p[-180:])) if len(hist_p) >= 60 else max(1.0, long_p)
        z_pressure = np.clip((short_p - long_p) / max(std_p, 1e-3), -1.5, 2.5)
        momentum_mult = float(np.exp(0.16 * z_pressure))

        # Bayesian adaptive daily episode rate (weighted recent + full history)
        rate1_mod = (0.6 + 0.4 * hist_l1.sum() + 1.0 * hist_l1[-rec_w:].sum()) / (
            12.0 + 0.4 * len(hist_l1) + 1.0 * rec_w
        )
        rate2_mod = (0.3 + 0.4 * hist_l2.sum() + 1.0 * hist_l2[-rec_w:].sum()) / (
            35.0 + 0.4 * len(hist_l2) + 1.0 * rec_w
        )

        prob1_m = float(np.clip(1.0 - np.exp(-rate1_mod * horizon_days * momentum_mult * 0.85), 0.01, 0.99))
        prob2_m = float(np.clip(1.0 - np.exp(-rate2_mod * horizon_days * momentum_mult * 0.90), 0.01, 0.99))

        # Naive seasonal baseline evaluated strictly on completed past windows ending <= t0
        cur_quarter = (months[t0] - 1) // 3
        past_l1_hits, past_l2_hits = [], []
        season_l1_hits, season_l2_hits = [], []
        for s in range(0, t0 - horizon_days, 7):
            h1 = int(np.any(l1[s + 1 : s + 1 + horizon_days] > 0))
            h2 = int(np.any(l2_event[s + 1 : s + 1 + horizon_days] > 0))
            past_l1_hits.append(h1)
            past_l2_hits.append(h2)
            if ((months[s] - 1) // 3) == cur_quarter:
                season_l1_hits.append(h1)
                season_l2_hits.append(h2)

        if len(season_l1_hits) >= 4:
            prob1_b = float(np.clip((sum(season_l1_hits) + 0.5) / (len(season_l1_hits) + 1.0), 0.02, 0.98))
            prob2_b = float(np.clip((sum(season_l2_hits) + 0.5) / (len(season_l2_hits) + 1.0), 0.02, 0.98))
        else:
            prob1_b = float(np.clip((sum(past_l1_hits) + 0.5) / (len(past_l1_hits) + 1.0), 0.02, 0.98))
            prob2_b = float(np.clip((sum(past_l2_hits) + 0.5) / (len(past_l2_hits) + 1.0), 0.02, 0.98))

        y1_true.append(fut_l1)
        p1_mod.append(prob1_m)
        p1_base.append(prob1_b)
        y2_true.append(fut_l2)
        p2_mod.append(prob2_m)
        p2_base.append(prob2_b)

        timeline_points.append(
            {
                "origin_date": dates[t0].strftime("%Y-%m-%d"),
                "l1_pred": round(prob1_m, 3),
                "l1_baseline": round(prob1_b, 3),
                "l1_actual": fut_l1,
                "l2_pred": round(prob2_m, 3),
                "l2_baseline": round(prob2_b, 3),
                "l2_actual": fut_l2,
            }
        )

    def _summarize(y_t: list[int], p_m: list[float], p_b: list[float]) -> dict[str, Any]:
        yt = np.asarray(y_t, dtype=float)
        pm = np.asarray(p_m, dtype=float)
        pb = np.asarray(p_b, dtype=float)
        bs_m = _brier_score(yt, pm)
        bs_b = _brier_score(yt, pb)
        bss = 1.0 - (bs_m / bs_b) if bs_b > 1e-9 else 0.0
        # False alarm rate at 0.5 threshold
        alerts = pm >= 0.5
        tp = int(np.sum(alerts & (yt == 1)))
        fp = int(np.sum(alerts & (yt == 0)))
        fn = int(np.sum((~alerts) & (yt == 1)))
        precision = round(tp / max(1, tp + fp), 3) if (tp + fp) > 0 else None
        recall = round(tp / max(1, tp + fn), 3) if (tp + fn) > 0 else None
        return {
            "actual_positive_rate": round(float(np.mean(yt)), 3),
            "brier_model": round(bs_m, 4),
            "brier_baseline": round(bs_b, 4),
            "brier_skill_score": round(float(bss), 4),
            "beats_baseline": bool(bss > 0.0),
            "roc_auc_model": _roc_auc(yt, pm),
            "roc_auc_baseline": _roc_auc(yt, pb),
            "precision_at_50": precision,
            "recall_at_50": recall,
            "calibration_bins": _calibration_bins(yt, pm),
        }

    return {
        "status": "ok",
        "horizon_days": horizon_days,
        "origins_evaluated": len(origins),
        "start_origin": timeline_points[0]["origin_date"] if timeline_points else None,
        "end_origin": timeline_points[-1]["origin_date"] if timeline_points else None,
        "level1": _summarize(y1_true, p1_mod, p1_base),
        "level2": _summarize(y2_true, p2_mod, p2_base),
        "points": timeline_points,
    }
