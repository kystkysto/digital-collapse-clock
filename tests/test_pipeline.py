"""Tests for deduplication, taxonomy normalization, AI involvement default, and SQLite snapshots."""
from __future__ import annotations

from pathlib import Path

from app.db import get_conn, init_db, upsert_events
from app.taxonomy import country_to_region, detect_ai_involvement, make_dedup_key, map_sector, normalize_country


def test_taxonomy_and_ai_default_unknown():
    assert normalize_country("US;US") == "US"
    assert normalize_country("Russian Federation") == "RU"
    assert country_to_region("DE") == "EU"
    assert country_to_region("RU") == "RU"
    assert map_sector("Fortinet FortiGate VPN") == "cdn_dns_network"
    assert map_sector("Healthcare Hospital System") == "healthcare"
    assert detect_ai_involvement("Regular SQL injection in web portal") == "unknown"
    assert detect_ai_involvement("Incident used autonomous ai agent for recon") == "suspected"


def test_event_deduplication_merges_multiple_mentions(tmp_path: Path):
    db_file = tmp_path / "test_obs.db"
    init_db(db_file)
    dkey = make_dedup_key("2026-11-15", "AU", "Australia Post", "cyber_incident")
    rec1 = {
        "event_uid": "src_a:1",
        "dedup_key": dkey,
        "source_id": "src_a",
        "source_group": "academic_benchmark",
        "is_stable_panel": True,
        "event_date": "2026-11-15",
        "country": "AU",
        "region": "OTHER",
        "organization": "Australia Post",
        "sector": "transport_logistics",
        "event_type": "cyber_incident",
        "severity_score": 6.0,
        "recovery_effort_hours": 45.0,
        "is_major_disruption": 1,
        "title": "Australia Post disruption (Report A)",
        "source_url": "https://example.org/a",
    }
    rec2 = dict(rec1, event_uid="src_b:99", source_id="src_b", severity_score=7.5, source_url="https://example.org/b")

    with get_conn(db_file) as conn:
        up1, m1 = upsert_events(conn, [rec1], "2026-12-08")
        up2, m2 = upsert_events(conn, [rec2], "2026-12-08")
        conn.commit()
        assert (up1, m1) == (1, 0)
        assert (up2, m2) == (0, 1)
        events_cnt = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        mentions_cnt = conn.execute("SELECT COUNT(*) FROM event_sources").fetchone()[0]
        sev = conn.execute("SELECT severity_score FROM events").fetchone()[0]
        assert events_cnt == 1
        assert mentions_cnt == 2
        assert sev == 7.5
