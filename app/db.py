"""SQLite storage layer with point-in-time snapshot auditing and deduplicated events."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.config import DB_PATH

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS snapshot_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_date TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    sources_total INTEGER DEFAULT 0,
    sources_ok INTEGER DEFAULT 0,
    completeness_ratio REAL DEFAULT 0.0,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS source_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES snapshot_runs(id) ON DELETE CASCADE,
    snapshot_date TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_group TEXT NOT NULL,
    status TEXT NOT NULL,
    http_status INTEGER,
    record_count INTEGER DEFAULT 0,
    raw_path TEXT,
    sha256 TEXT,
    fetched_at TEXT NOT NULL,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_source_snapshots_date ON source_snapshots(snapshot_date, source_id);

CREATE TABLE IF NOT EXISTS events (
    event_uid TEXT PRIMARY KEY,
    dedup_key TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_group TEXT NOT NULL,
    is_stable_panel INTEGER NOT NULL DEFAULT 0,
    event_date TEXT NOT NULL,           -- YYYY-MM-DD (actual incident start date)
    discovered_date TEXT,               -- YYYY-MM-DD (when discovered)
    published_date TEXT,                -- YYYY-MM-DD (when published/added to feed)
    resolved_date TEXT,                 -- YYYY-MM-DD (when resolved)
    duration_hours REAL,                -- measured or structured recovery duration in hours
    country TEXT NOT NULL DEFAULT 'GLOBAL',
    region TEXT NOT NULL DEFAULT 'OTHER',
    organization TEXT,
    sector TEXT NOT NULL,
    event_type TEXT NOT NULL,           -- outage | ransomware | vulnerability | cyber_incident | network_disruption
    severity_score REAL NOT NULL,       -- normalized 0.0 .. 10.0
    recovery_effort_hours REAL NOT NULL,-- estimated A_t contribution in equivalent recovery hours
    is_major_disruption INTEGER NOT NULL DEFAULT 0, -- meets Level 1 threshold
    affected_users INTEGER,
    confirmed_cause TEXT,
    ai_involvement TEXT NOT NULL DEFAULT 'unknown', -- unknown | suspected | confirmed | none
    confidence REAL NOT NULL DEFAULT 0.7,
    title TEXT NOT NULL,
    summary TEXT,
    source_url TEXT,
    first_seen_snapshot TEXT NOT NULL,
    last_seen_snapshot TEXT NOT NULL,
    raw_meta_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_date ON events(event_date);
CREATE INDEX IF NOT EXISTS idx_events_sector ON events(sector, event_date);
CREATE INDEX IF NOT EXISTS idx_events_country ON events(country, event_date);
CREATE INDEX IF NOT EXISTS idx_events_source ON events(source_id, event_date);
CREATE INDEX IF NOT EXISTS idx_events_dedup ON events(dedup_key);

CREATE TABLE IF NOT EXISTS event_sources (
    event_uid TEXT NOT NULL REFERENCES events(event_uid) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    source_url TEXT,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (event_uid, source_id)
);

CREATE TABLE IF NOT EXISTS model_cache (
    cache_key TEXT PRIMARY KEY,
    computed_at TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
"""


def init_db(db_path: Path | None = None) -> None:
    target = db_path or DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.commit()


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    target = db_path or DB_PATH
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def upsert_events(
    conn: sqlite3.Connection,
    records: list[dict[str, Any]],
    snapshot_date: str,
) -> tuple[int, int]:
    """Upsert normalized events with deduplication across mentions.

    Returns (inserted_or_updated_count, merged_duplicate_count).
    """
    upserted = 0
    merged = 0
    for rec in records:
        dedup_key = rec["dedup_key"]
        existing = conn.execute(
            "SELECT event_uid, severity_score, duration_hours, recovery_effort_hours, confidence "
            "FROM events WHERE dedup_key = ? LIMIT 1",
            (dedup_key,),
        ).fetchone()

        meta_str = json.dumps(rec.get("raw_meta") or {}, ensure_ascii=False)
        if existing and existing["event_uid"] != rec["event_uid"]:
            # Same real-world incident reported by another source -> link citation, do not double-count
            uid = existing["event_uid"]
            conn.execute(
                """
                INSERT OR IGNORE INTO event_sources (event_uid, source_id, source_url, observed_at)
                VALUES (?, ?, ?, ?)
                """,
                (uid, rec["source_id"], rec.get("source_url"), snapshot_date),
            )
            conn.execute(
                """
                UPDATE events
                SET last_seen_snapshot = ?,
                    severity_score = MAX(severity_score, ?),
                    recovery_effort_hours = MAX(recovery_effort_hours, ?),
                    confidence = MIN(1.0, MAX(confidence, ?) + 0.05)
                WHERE event_uid = ?
                """,
                (
                    snapshot_date,
                    rec["severity_score"],
                    rec["recovery_effort_hours"],
                    rec.get("confidence", 0.7),
                    uid,
                ),
            )
            merged += 1
            continue

        conn.execute(
            """
            INSERT INTO events (
                event_uid, dedup_key, source_id, source_group, is_stable_panel,
                event_date, discovered_date, published_date, resolved_date,
                duration_hours, country, region, organization, sector, event_type,
                severity_score, recovery_effort_hours, is_major_disruption,
                affected_users, confirmed_cause, ai_involvement, confidence,
                title, summary, source_url, first_seen_snapshot, last_seen_snapshot,
                raw_meta_json
            ) VALUES (
                :event_uid, :dedup_key, :source_id, :source_group, :is_stable_panel,
                :event_date, :discovered_date, :published_date, :resolved_date,
                :duration_hours, :country, :region, :organization, :sector, :event_type,
                :severity_score, :recovery_effort_hours, :is_major_disruption,
                :affected_users, :confirmed_cause, :ai_involvement, :confidence,
                :title, :summary, :source_url, :first_seen_snapshot, :last_seen_snapshot,
                :raw_meta_json
            )
            ON CONFLICT(event_uid) DO UPDATE SET
                resolved_date = COALESCE(excluded.resolved_date, events.resolved_date),
                duration_hours = COALESCE(excluded.duration_hours, events.duration_hours),
                severity_score = MAX(events.severity_score, excluded.severity_score),
                recovery_effort_hours = MAX(events.recovery_effort_hours, excluded.recovery_effort_hours),
                is_major_disruption = MAX(events.is_major_disruption, excluded.is_major_disruption),
                summary = COALESCE(excluded.summary, events.summary),
                last_seen_snapshot = excluded.last_seen_snapshot,
                raw_meta_json = excluded.raw_meta_json
            """,
            {
                "event_uid": rec["event_uid"],
                "dedup_key": dedup_key,
                "source_id": rec["source_id"],
                "source_group": rec["source_group"],
                "is_stable_panel": int(bool(rec.get("is_stable_panel", False))),
                "event_date": rec["event_date"],
                "discovered_date": rec.get("discovered_date"),
                "published_date": rec.get("published_date"),
                "resolved_date": rec.get("resolved_date"),
                "duration_hours": rec.get("duration_hours"),
                "country": rec.get("country") or "GLOBAL",
                "region": rec.get("region") or "OTHER",
                "organization": rec.get("organization"),
                "sector": rec["sector"],
                "event_type": rec["event_type"],
                "severity_score": float(rec["severity_score"]),
                "recovery_effort_hours": float(rec["recovery_effort_hours"]),
                "is_major_disruption": int(bool(rec.get("is_major_disruption", False))),
                "affected_users": rec.get("affected_users"),
                "confirmed_cause": rec.get("confirmed_cause"),
                "ai_involvement": rec.get("ai_involvement") or "unknown",
                "confidence": float(rec.get("confidence", 0.7)),
                "title": rec["title"][:300],
                "summary": (rec.get("summary") or "")[:1000],
                "source_url": rec.get("source_url"),
                "first_seen_snapshot": snapshot_date,
                "last_seen_snapshot": snapshot_date,
                "raw_meta_json": meta_str,
            },
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO event_sources (event_uid, source_id, source_url, observed_at)
            VALUES (?, ?, ?, ?)
            """,
            (rec["event_uid"], rec["source_id"], rec.get("source_url"), snapshot_date),
        )
        upserted += 1
    return upserted, merged


def clear_model_cache(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM model_cache")
