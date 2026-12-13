"""Collector for Georgia Tech IODA v2 internet connectivity outages (technical telemetry)."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.collectors.base import CollectionResult, file_sha256, make_http_client, write_snapshot_bytes
from app.config import CACHE_DIR, IODA_EVENTS_URL
from app.taxonomy import country_to_region, estimate_recovery_hours, make_dedup_key, normalize_country


def _load_cached_chunk(cache_file) -> list[dict[str, Any]] | None:
    if not cache_file.exists():
        return None
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(data, list) and len(data) > 0:
            return data
    except Exception:
        return None
    return None


def collect_ioda_outages(snapshot_date: str, months_back: int = 36) -> CollectionResult:
    """Fetch country-level macroscopic internet outages from IODA v2 in monthly chunks.

    Completed historical months are served from local cache; the current month (and previous month
    during the first 5 days of a new month) are fetched live with automatic cache fallback on errors.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    now_utc = datetime.now(timezone.utc)
    all_raw_rows: list[dict[str, Any]] = []
    errors: list[str] = []
    last_http = 200

    # Build monthly windows back from today
    windows: list[tuple[str, int, int, bool]] = []
    cursor = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    for m in range(months_back):
        if m == 0:
            w_start = cursor
            w_end = now_utc
            is_live = True
        else:
            w_end = cursor
            prev_month_last = cursor - timedelta(days=1)
            w_start = prev_month_last.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            cursor = w_start
            # Refresh the just-closed month only during the first 5 days of the new month
            is_live = (m == 1 and now_utc.day <= 5)
        label = w_start.strftime("%Y-%m")
        windows.append((label, int(w_start.timestamp()), int(w_end.timestamp()), is_live))

    with make_http_client(timeout=30.0) as client:
        for label, ts_from, ts_until, is_live in windows:
            cache_file = CACHE_DIR / f"ioda_country_{label}.json"
            cached_chunk = _load_cached_chunk(cache_file)
            if cached_chunk is not None and not is_live:
                all_raw_rows.extend(cached_chunk)
                continue

            fetched_rows: list[dict[str, Any]] | None = None
            last_err: str | None = None
            for attempt in range(2):
                try:
                    resp = client.get(
                        IODA_EVENTS_URL,
                        params={
                            "from": ts_from,
                            "until": ts_until,
                            "entityType": "country",
                            "limit": 400,
                        },
                    )
                    last_http = resp.status_code
                    if resp.status_code == 200:
                        rows = resp.json().get("data", [])
                        if isinstance(rows, list):
                            fetched_rows = rows
                            break
                    last_err = f"{label}: HTTP {resp.status_code}"
                except Exception as exc:
                    last_err = f"{label}: {exc}"
                if attempt == 0:
                    time.sleep(1.5)

            # Never overwrite a healthy cached month with a degraded/empty partial response
            if fetched_rows is not None and (
                len(fetched_rows) >= 20 or cached_chunk is None or len(cached_chunk) < 20
            ):
                if fetched_rows:
                    cache_file.write_text(json.dumps(fetched_rows), encoding="utf-8")
                all_raw_rows.extend(fetched_rows)
            elif cached_chunk is not None:
                if last_err:
                    errors.append(f"{last_err} (used cache)")
                all_raw_rows.extend(cached_chunk)
            elif last_err:
                errors.append(last_err)

    if not all_raw_rows and errors:
        return CollectionResult(
            source_id="ioda_v2",
            source_group="network_telemetry",
            status="error",
            error_message="; ".join(errors[:3]),
        )

    raw_bytes = json.dumps(all_raw_rows).encode("utf-8")
    raw_path, sha = write_snapshot_bytes(snapshot_date, "ioda_country_outages.json", raw_bytes)

    events: list[dict[str, Any]] = []
    seen_uids: set[str] = set()
    for row in all_raw_rows:
        loc = str(row.get("location") or "")
        start_ts = row.get("start")
        duration_sec = float(row.get("duration") or 0.0)
        score = float(row.get("score") or 0.0)
        if not start_ts or duration_sec < 1800:
            # Filter sub-30-minute transient BGP blips
            continue
        code = loc.split("/")[-1] if "/" in loc else loc
        country = normalize_country(code)
        region = country_to_region(country)
        start_dt = datetime.fromtimestamp(int(start_ts), tz=timezone.utc)
        end_dt = datetime.fromtimestamp(int(start_ts + duration_sec), tz=timezone.utc)
        duration_h = round(duration_sec / 3600.0, 2)
        datasource = str(row.get("datasource") or "ioda")
        uid = f"ioda:{country}:{int(start_ts)}:{datasource}"
        if uid in seen_uids:
            continue
        seen_uids.add(uid)

        # Normalize IODA anomaly score + duration into 0..10 severity
        sev_from_score = min(5.5, (score / 15000.0) * 3.0) if score > 0 else 2.5
        sev_from_dur = min(4.5, (duration_h / 24.0) * 2.5)
        severity = min(10.0, round(max(2.5, sev_from_score + sev_from_dur), 2))
        recovery_h = estimate_recovery_hours("cdn_dns_network", min(duration_h, 240.0), severity)
        # Strict Level 1 national connectivity outage: >= 24h with high anomaly score or >= 72h outage
        is_major = int((duration_h >= 24.0 and score >= 40000) or duration_h >= 72.0)
        loc_name = row.get("location_name") or country
        event_date = start_dt.strftime("%Y-%m-%d")

        events.append(
            {
                "event_uid": uid,
                "dedup_key": make_dedup_key(event_date, country, f"ioda_{country}_{datasource}", "network_disruption"),
                "source_id": "ioda_v2",
                "source_group": "network_telemetry",
                "is_stable_panel": True,
                "event_date": event_date,
                "discovered_date": event_date,
                "published_date": event_date,
                "resolved_date": end_dt.strftime("%Y-%m-%d"),
                "duration_hours": duration_h,
                "country": country,
                "region": region,
                "organization": f"National Internet Connectivity ({loc_name})",
                "sector": "cdn_dns_network",
                "event_type": "network_disruption",
                "severity_score": severity,
                "recovery_effort_hours": recovery_h,
                "is_major_disruption": is_major,
                "confirmed_cause": f"IODA {datasource} connectivity drop (score={int(score)})",
                "ai_involvement": "unknown",
                "confidence": 0.92,
                "title": f"IODA {loc_name} ({country}): {datasource.upper()} outage {duration_h:.1f}h",
                "summary": f"Macroscopic internet disruption detected by Georgia Tech IODA ({datasource}), duration {duration_h:.1f}h, anomaly score {score:.0f}.",
                "source_url": f"https://ioda.inetintel.cc.gatech.edu/country/{country}?from={int(start_ts - 3600)}&until={int(start_ts + duration_sec + 3600)}",
                "raw_meta": {
                    "datasource": datasource,
                    "score": score,
                    "method": row.get("method"),
                    "location_name": loc_name,
                },
            }
        )

    return CollectionResult(
        source_id="ioda_v2",
        source_group="network_telemetry",
        status="ok",
        events=events,
        http_status=last_http,
        raw_path=raw_path,
        sha256=sha,
        error_message="; ".join(errors[:2]) if errors else None,
    )
