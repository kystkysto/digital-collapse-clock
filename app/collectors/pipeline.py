"""Ingestion pipeline orchestrator: runs collectors, records snapshot completeness, updates SQLite."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.collectors.base import CollectionResult
from app.collectors.cisa_kev import collect_cisa_kev
from app.collectors.eurepoc import collect_eurepoc
from app.collectors.ioda import collect_ioda_outages
from app.collectors.ooni import collect_ooni_incidents
from app.collectors.ransomware import collect_ransomware_live
from app.collectors.statuspages import collect_infra_status_panel
from app.db import clear_model_cache, get_conn, init_db, upsert_events


def run_ingestion(
    db_path: Path | None = None,
    snapshot_date: str | None = None,
    include_eurepoc: bool = True,
    ransomware_start_year: int = 2024,
    ioda_months_back: int = 36,
) -> dict[str, Any]:
    """Execute full daily snapshot ingestion across all configured sources."""
    init_db(db_path)
    now_utc = datetime.now(timezone.utc)
    snap_date = snapshot_date or now_utc.strftime("%Y-%m-%d")
    started_at = now_utc.isoformat(timespec="seconds")

    results: list[CollectionResult] = []
    results.append(collect_cisa_kev(snap_date))
    results.extend(collect_infra_status_panel(snap_date))
    results.append(collect_ioda_outages(snap_date, months_back=ioda_months_back))
    results.append(collect_ooni_incidents(snap_date))
    results.append(collect_ransomware_live(snap_date, start_year=ransomware_start_year, start_month=1))
    if include_eurepoc:
        results.append(collect_eurepoc(snap_date, min_year=2020))

    sources_total = len(results)
    sources_ok = sum(1 for r in results if r.status in {"ok", "cached"})
    completeness = round(sources_ok / max(1, sources_total), 4)

    total_upserted = 0
    total_merged = 0
    source_summary: list[dict[str, Any]] = []

    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO snapshot_runs (snapshot_date, started_at, status, sources_total, sources_ok, completeness_ratio)
            VALUES (?, ?, 'running', ?, ?, ?)
            """,
            (snap_date, started_at, sources_total, sources_ok, completeness),
        )
        run_id = cur.lastrowid

        for res in results:
            upserted, merged = (0, 0)
            if res.events:
                upserted, merged = upsert_events(conn, res.events, snap_date)
                total_upserted += upserted
                total_merged += merged
            conn.execute(
                """
                INSERT INTO source_snapshots (
                    run_id, snapshot_date, source_id, source_group, status,
                    http_status, record_count, raw_path, sha256, fetched_at, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    snap_date,
                    res.source_id,
                    res.source_group,
                    res.status,
                    res.http_status,
                    len(res.events),
                    res.raw_path,
                    res.sha256,
                    res.fetched_at,
                    res.error_message,
                ),
            )
            source_summary.append(
                {
                    "source_id": res.source_id,
                    "source_group": res.source_group,
                    "status": res.status,
                    "records": len(res.events),
                    "upserted": upserted,
                    "merged_duplicates": merged,
                    "error": res.error_message,
                }
            )

        finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        final_status = "complete" if sources_ok == sources_total else ("partial" if sources_ok > 0 else "failed")
        conn.execute(
            """
            UPDATE snapshot_runs
            SET finished_at = ?, status = ?, sources_ok = ?, completeness_ratio = ?
            WHERE id = ?
            """,
            (finished_at, final_status, sources_ok, completeness, run_id),
        )
        clear_model_cache(conn)
        conn.commit()

    return {
        "run_id": run_id,
        "snapshot_date": snap_date,
        "status": final_status,
        "sources_total": sources_total,
        "sources_ok": sources_ok,
        "completeness_ratio": completeness,
        "total_upserted": total_upserted,
        "total_merged_duplicates": total_merged,
        "sources": source_summary,
    }


if __name__ == "__main__":
    import json
    summary = run_ingestion()
    print(json.dumps(summary, indent=2, ensure_ascii=False))
