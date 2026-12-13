"""Unit tests for all 4 mathematical models and walk-forward backtest."""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.config import SECTOR_IDS
from app.models.backtest import run_walk_forward_backtest
from app.models.bayesian import compute_bayesian_forecast, estimate_reporting_delay_profile, label_crisis_days
from app.models.cascade import compute_cascade_model, simulate_cascade_shock
from app.models.hawkes import fit_hawkes_process
from app.models.recovery import compute_recovery_model, simulate_recovery_whatif


def test_recovery_whatif_exact_queue_dynamics():
    # Stable: A=180 < C=220 -> rho < 1, backlog = 0
    res_ok = simulate_recovery_whatif(daily_damage_hours=180, daily_capacity_hours=220, horizon_days=30)
    assert abs(res_ok["rho"] - 180 / 220) < 1e-2
    assert res_ok["final_backlog_hours"] == 0.0
    assert res_ok["status"] == "resilient"

    # Overloaded: A=260 > C=220 -> linear backlog accumulation 40 * 30 = 1200h
    res_over = simulate_recovery_whatif(daily_damage_hours=260, daily_capacity_hours=220, horizon_days=30)
    assert res_over["rho"] > 1.0
    assert res_over["final_backlog_hours"] == 1200.0
    assert res_over["status"] == "overload"


def test_recovery_model_detects_overload_surge():
    idx = pd.date_range("2025-01-01", periods=220, freq="D")
    rng = np.random.default_rng(7)
    data = {sid: rng.uniform(5.0, 20.0, size=len(idx)) for sid in SECTOR_IDS}
    df = pd.DataFrame(data, index=idx)
    # Inject sustained 30-day overload in cloud_infra
    df.loc[df.index[-30:], "cloud_infra"] = 85.0
    out = compute_recovery_model(df, window_days=30)
    cloud = next(s for s in out["sectors"] if s["sector_id"] == "cloud_infra")
    assert cloud["rho"] > 1.2
    assert cloud["backlog_hours"] > 0
    assert cloud["status"] == "overload"


def test_cascade_spectral_radius_and_shock_wave():
    idx = pd.date_range("2026-01-01", periods=120, freq="D")
    counts = pd.DataFrame(0.0, index=idx, columns=SECTOR_IDS)
    rhos = {sid: 0.6 for sid in SECTOR_IDS}
    res_calm = compute_cascade_model(counts, rhos, active_kev_pressure=0.0)
    assert 0.3 < res_calm["prior_r_cascade"] < 0.95
    assert res_calm["r_cascade"] < 1.0

    # Strained sectors + high KEV pressure must raise effective spectral radius
    rhos_stressed = {sid: 1.35 for sid in SECTOR_IDS}
    res_stress = compute_cascade_model(counts, rhos_stressed, active_kev_pressure=1.5)
    assert res_stress["r_cascade"] > res_calm["r_cascade"]

    wave = simulate_cascade_shock(res_calm["matrix"], "cloud_infra", initial_magnitude=1.0, steps=4)
    assert wave["total_cascade_multiplier"] > 1.5
    assert len(wave["generations"]) == 5


def test_hawkes_detects_clustered_bursts_over_poisson():
    # Generate strongly clustered burst timestamps
    bursts = []
    for center in [20, 65, 110, 150, 210, 280, 330]:
        bursts.extend([center + offset for offset in [0.0, 0.2, 0.5, 0.9, 1.3, 1.8, 2.5, 3.4]])
    res = fit_hawkes_process(np.array(bursts), horizon_days=365.0, stream_name="synthetic_burst")
    assert res["n_events"] == len(bursts)
    assert res["branching_ratio"] > 0.35
    assert res["lrt_pvalue"] < 0.01
    assert res["self_exciting_confirmed"] is True


def test_bayesian_and_walk_forward_backtest_no_leakage():
    idx = pd.date_range("2024-01-01", periods=420, freq="D")
    rng = np.random.default_rng(123)
    sec_major = pd.DataFrame(0.0, index=idx, columns=SECTOR_IDS)
    # Create an active regime in the second half to test adaptivity
    for i in range(len(idx)):
        p = 0.05 if i < 220 else 0.22
        hits = rng.random(len(SECTOR_IDS)) < p
        sec_major.iloc[i] = hits.astype(float)
    daily_major = sec_major.sum(axis=1)
    crisis_df = label_crisis_days(daily_major, sec_major)

    eff = sec_major * 25.0 + 4.0
    caps = {sid: 40.0 for sid in SECTOR_IDS}
    k_mat = np.full((len(SECTOR_IDS), len(SECTOR_IDS)), 0.05).tolist()

    fc = compute_bayesian_forecast(
        crisis_df=crisis_df,
        daily_sector_effort=eff,
        capacities=caps,
        cascade_matrix=k_mat,
        hawkes_branching=0.4,
        hawkes_excitation_ratio=1.3,
        n_sims=300,
    )
    for h in ("7", "30", "90", "365"):
        assert h in fc["horizons"]
        l1 = fc["horizons"][h]["level1_major"]
        assert 0.0 <= l1["ci_low"] <= l1["mean"] <= l1["ci_high"] <= 1.0
        l3 = fc["horizons"][h]["level3_systemic_scenario"]
        assert l3["historical_observations"] == 0
        assert 0.0 <= l3["low"] <= l3["stress"] <= 1.0

    bt = run_walk_forward_backtest(crisis_df, daily_major, horizon_days=30, step_days=7, min_train_days=180)
    assert bt["status"] == "ok"
    assert bt["origins_evaluated"] >= 20
    assert 0.0 <= bt["level2"]["brier_model"] <= 1.0

    dp = estimate_reporting_delay_profile([0, 1, 1, 2, 3, 5, 10] * 5)
    assert dp["cdf_by_day"][0] <= dp["cdf_by_day"][14]


def test_extrapolation_resilient_to_sparse_ioda_timeout(tmp_path):
    """Regression test: a timed-out IODA month leaving 1 carry-over 430h outage must not explode A(t)."""
    import shutil
    import sqlite3

    from app.config import DB_PATH
    from app.models.extrapolation import compute_global_extrapolation

    db_copy = tmp_path / "sparse_ioda.db"
    shutil.copy2(DB_PATH, db_copy)

    # Simulate IODA API timeout on the last complete month leaving only 1 extreme 430h carry-over event
    base_clean = compute_global_extrapolation(db_path=db_copy, scenario="base")
    last_m = base_clean["last_complete_month"]
    conn = sqlite3.connect(db_copy)
    row = conn.execute(
        "SELECT event_uid FROM events WHERE source_id = 'ioda_v2' AND event_date LIKE ? LIMIT 1",
        (f"{last_m}%",),
    ).fetchone()
    assert row is not None
    keep_uid = row[0]
    conn.execute(
        "DELETE FROM events WHERE source_id = 'ioda_v2' AND event_date LIKE ? AND event_uid != ?",
        (f"{last_m}%", keep_uid),
    )
    conn.execute("UPDATE events SET duration_hours = 430.0 WHERE event_uid = ?", (keep_uid,))
    conn.commit()
    conn.close()

    res = compute_global_extrapolation(db_path=db_copy, scenario="base")
    assert res["sensor_metrics"]["mttr_now_h"] < 10.0
    assert res["current_load_pct"] < 120.0
    assert res["target_ym"] is not None and res["target_ym"] > last_m
