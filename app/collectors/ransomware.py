"""Collector for Ransomware.live v2 (2023–2026 continuous organizational attack series)."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any

from app.collectors.base import CollectionResult, make_http_client, write_snapshot_bytes
from app.config import CACHE_DIR, CRITICAL_SECTOR_IDS, RANSOMWARE_LIVE_BASE
from app.taxonomy import (
    country_to_region,
    detect_ai_involvement,
    estimate_recovery_hours,
    make_dedup_key,
    map_sector,
    normalize_country,
    parse_iso_dt,
)


def _iter_year_months(start_year: int, start_month: int, end_dt: datetime) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    y, m = start_year, start_month
    while (y, m) <= (end_dt.year, end_dt.month):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def _fetch_month(year: int, month: int, is_live: bool) -> tuple[str, list[dict], str | None]:
    label = f"{year}-{month:02d}"
    cache_path = CACHE_DIR / f"rw_{year}_{month:02d}.json"
    if cache_path.exists() and not is_live:
        try:
            return label, json.loads(cache_path.read_text(encoding="utf-8")), None
        except Exception:
            pass
    url = f"{RANSOMWARE_LIVE_BASE}/victims/{year}/{month:02d}"
    try:
        with make_http_client(timeout=18.0) as client:
            resp = client.get(url)
            if resp.status_code != 200:
                return label, [], f"{label}: HTTP {resp.status_code}"
            rows = resp.json()
            if isinstance(rows, list):
                cache_path.write_text(json.dumps(rows), encoding="utf-8")
                return label, rows, None
            return label, [], f"{label}: non-list response"
    except Exception as exc:
        return label, [], f"{label}: {exc}"


def collect_ransomware_live(snapshot_date: str, start_year: int = 2024, start_month: int = 1) -> CollectionResult:
    """Pull monthly victim feeds from Ransomware.live v2 (2024-01 through today)."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    now_utc = datetime.now(timezone.utc)
    months = _iter_year_months(start_year, start_month, now_utc)
    live_cutoff = set(months[-2:])  # Always refresh current + previous month

    all_rows: list[dict[str, Any]] = []
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {
            pool.submit(_fetch_month, y, m, (y, m) in live_cutoff): (y, m)
            for y, m in months
        }
        for fut in as_completed(futures):
            _, rows, err = fut.result()
            if err:
                errors.append(err)
            else:
                all_rows.extend(rows)

    if not all_rows and errors:
        return CollectionResult(
            source_id="ransomware_live",
            source_group="organizational_attacks",
            status="error",
            error_message="; ".join(errors[:3]),
        )

    # Archive current month raw snapshot for point-in-time reproducibility
    recent_prefix = now_utc.strftime("%Y-%m")
    recent_rows = [r for r in all_rows if str(r.get("attackdate") or r.get("discovered") or "").startswith(recent_prefix)]
    raw_path, sha = write_snapshot_bytes(
        snapshot_date,
        "ransomware_live_current_month.json",
        json.dumps(recent_rows).encode("utf-8"),
    )

    events: list[dict[str, Any]] = []
    seen_uids: set[str] = set()
    for row in all_rows:
        victim = (row.get("victim") or row.get("post_title") or "").strip()
        group = (row.get("group") or row.get("group_name") or "unknown").strip()
        if not victim:
            continue
        atk_dt = parse_iso_dt(row.get("attackdate"))
        disc_dt = parse_iso_dt(row.get("discovered"))
        event_dt = atk_dt or disc_dt
        if not event_dt:
            continue
        event_date = event_dt.strftime("%Y-%m-%d")
        disc_date = disc_dt.strftime("%Y-%m-%d") if disc_dt else event_date

        country = normalize_country(row.get("country"))
        region = country_to_region(country)
        activity = row.get("activity") or ""
        desc = row.get("description") or ""
        sector = map_sector(f"{activity} {victim} {desc[:120]}", fallback="manufacturing_industrial")

        # Critical infrastructure ransomware receives higher severity & recovery burden
        is_crit_sector = sector in CRITICAL_SECTOR_IDS
        severity = 6.5 if is_crit_sector else 4.2
        if sector in {"healthcare", "energy_utilities", "finance", "transport_logistics"}:
            severity = 7.4
        elif sector in {"cloud_infra", "cdn_dns_network"}:
            severity = 7.8

        recovery_h = estimate_recovery_hours(sector, None, severity)
        # Single organizational ransomware post is organizational impact, NOT a global Level 1 systemic outage;
        # Level 1 from ransomware triggers on multi-victim critical-sector bursts inside bayesian.py.
        is_major = 0

        dedup_key = make_dedup_key(event_date, country, victim, "ransomware")
        uid = f"rwlive:{dedup_key}"
        if uid in seen_uids:
            continue
        seen_uids.add(uid)

        lag_days = None
        if atk_dt and disc_dt and disc_dt >= atk_dt:
            lag_days = round((disc_dt - atk_dt).total_seconds() / 86400.0, 2)

        events.append(
            {
                "event_uid": uid,
                "dedup_key": dedup_key,
                "source_id": "ransomware_live",
                "source_group": "organizational_attacks",
                "is_stable_panel": False,
                "event_date": event_date,
                "discovered_date": disc_date,
                "published_date": disc_date,
                "resolved_date": None,
                "duration_hours": 48.0 if is_crit_sector else 24.0,
                "country": country,
                "region": region,
                "organization": victim[:180],
                "sector": sector,
                "event_type": "ransomware",
                "severity_score": severity,
                "recovery_effort_hours": recovery_h,
                "is_major_disruption": is_major,
                "confirmed_cause": f"Ransomware claim ({group})",
                "ai_involvement": detect_ai_involvement(desc),
                "confidence": 0.78,
                "title": f"Ransomware ({group}) → {victim} [{activity or sector}]",
                "summary": desc[:500],
                "source_url": row.get("url") or "https://www.ransomware.live/",
                "raw_meta": {
                    "group": group,
                    "activity": activity,
                    "reporting_lag_days": lag_days,
                },
            }
        )

    return CollectionResult(
        source_id="ransomware_live",
        source_group="organizational_attacks",
        status="ok",
        events=events,
        http_status=200,
        raw_path=raw_path,
        sha256=sha,
        error_message="; ".join(errors[:2]) if errors else None,
    )
