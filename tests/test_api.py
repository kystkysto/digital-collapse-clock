"""Integration tests for FastAPI observatory endpoints on real ingested SQLite DB."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_health_and_root_html():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["events_count"] > 1000

    html = client.get("/")
    assert html.status_code == 200
    assert "Digital Collapse Clock" in html.text
    assert 'lang="en"' in html.text


def test_observatory_regions_and_stable_panel():
    for region in ("global", "RU", "US", "EU", "CN"):
        r = client.get("/api/observatory", params={"region": region})
        assert r.status_code == 200
        d = r.json()
        assert d["region"]["id"] == region
        assert d["completeness"]["completeness_ratio"] > 0.5
        assert d["kpis"]["recovery_pressure"]["system_rho"] >= 0
        assert d["kpis"]["cascade_factor"]["r_cascade"] > 0

    r_stable = client.get("/api/observatory", params={"region": "global", "stable_panel_only": "true"})
    assert r_stable.status_code == 200
    assert r_stable.json()["stable_panel_only"] is True


def test_events_and_simulators():
    r_ev = client.get("/api/events", params={"limit": 10, "major_only": "true"})
    assert r_ev.status_code == 200
    body = r_ev.json()
    assert body["total"] > 0
    assert len(body["items"]) > 0
    assert all(item["is_major_disruption"] == 1 for item in body["items"])

    r_rec = client.post(
        "/api/simulate/recovery",
        json={"daily_damage_hours": 250, "daily_capacity_hours": 200, "horizon_days": 30},
    )
    assert r_rec.status_code == 200
    assert r_rec.json()["status"] == "overload"

    r_cas = client.post(
        "/api/simulate/cascade",
        json={"origin_sector": "cdn_dns_network", "initial_magnitude": 1.5, "steps": 4},
    )
    assert r_cas.status_code == 200
    assert r_cas.json()["total_cascade_multiplier"] > 1.0


def test_simple_extrapolation_endpoint():
    for scenario in ("stagnant", "base", "adaptive"):
        r = client.get("/api/extrapolation", params={"scenario": scenario})
        assert r.status_code == 200
        d = r.json()
        assert d["scenario"] == scenario
        assert len(d["months"]) > 35
        assert len(d["defense_capacity"]) == len(d["months"])
        assert len(d["actual_smooth"]) == len(d["months"])
        ti = d["today_index"]
        assert d["exponential"][ti] == d["actual_smooth"][ti]
        assert d["current_load_pct"] > 0
        assert len(d["tte_quarters"]) >= 12
        assert "patch_window" in d["sensors"]
        assert "network_mttr" in d["sensors"]
        assert "spof_pressure" in d["sensors"]
        assert "sensor_metrics" in d
        assert d["sensitivity_range"]["earliest_ym"] is not None
        assert d["sensitivity_range"]["latest_ym"] is not None
        shock_ids = {s["id"] for s in d["structural_shocks"]}
        assert {
            "dec_2026_azure_cascade",
            "dec_2026_nspm19",
            "dec_2026_ecc",
            "dec_2026_apereo_tto",
            "dec_2026_quantum_ecdlp",
        }.issubset(shock_ids)


def test_full_snapshot_endpoint():
    import re

    r = client.get("/api/snapshot")
    assert r.status_code == 200
    assert not re.search(r"[\u0400-\u04ff\u0600-\u06ff\u0900-\u097f\u4e00-\u9fff]", r.text), (
        "Backend snapshot JSON must remain language-neutral (localization belongs in i18n.js)"
    )
    b = r.json()
    assert set(b["scenarios"].keys()) == {"stagnant", "base", "adaptive"}
    assert b["observatory"]["stable_panel_only"] is True
    assert len(b["events"]) > 20


