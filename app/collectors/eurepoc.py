"""Collector for EuRepoC Global Dataset v1.3.2 (Zenodo academic benchmark, 2000–2024)."""
from __future__ import annotations

import csv
from typing import Any

from app.collectors.base import CollectionResult, file_sha256, make_http_client
from app.config import CACHE_DIR, EUREPOC_ZENODO_URL
from app.taxonomy import (
    country_to_region,
    detect_ai_involvement,
    estimate_recovery_hours,
    make_dedup_key,
    map_sector,
    normalize_country,
    parse_iso_dt,
)

FUNCTIONAL_IMPACT_HOURS = {
    "Day (< 24h)": 14.0,
    "Days (< 7 days)": 84.0,
    "Weeks (< 4 weeks)": 280.0,
    "Months": 720.0,
}


def collect_eurepoc(snapshot_date: str, min_year: int = 2020) -> CollectionResult:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = CACHE_DIR / "eurepoc_1_3.csv"
    http_status = 200
    try:
        if not csv_path.exists() or csv_path.stat().st_size < 100_000:
            with make_http_client(timeout=45.0) as client:
                resp = client.get(EUREPOC_ZENODO_URL)
                resp.raise_for_status()
                http_status = resp.status_code
                csv_path.write_bytes(resp.content)

        sha = file_sha256(csv_path)
        events: list[dict[str, Any]] = []

        with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                inc_id = row.get("incident_id")
                start_dt = parse_iso_dt(row.get("start_date"))
                if not inc_id or not start_dt or start_dt.year < min_year:
                    continue

                end_dt = parse_iso_dt(row.get("end_date"))
                added_dt = parse_iso_dt(row.get("added_to_db"))
                event_date = start_dt.strftime("%Y-%m-%d")

                country = normalize_country(row.get("receiver_country_alpha_2_code") or row.get("receiver_country"))
                region = country_to_region(country)
                cat = row.get("receiver_category") or ""
                subcat = row.get("receiver_subcategory") or ""
                org = (row.get("receiver_name") or "").split(";")[0].strip() or "Unspecified target"
                title = (row.get("name") or f"EuRepoC incident #{inc_id}").strip()
                desc = (row.get("description") or "").strip()
                sector = map_sector(f"{subcat} {cat} {org}", fallback="government")

                func_impact = (row.get("functional_impact") or "").strip()
                disruption = (row.get("disruption") or "").strip()
                duration_h: float | None = FUNCTIONAL_IMPACT_HOURS.get(func_impact)
                if duration_h is None and end_dt and end_dt > start_dt:
                    duration_h = round(min(720.0, (end_dt - start_dt).total_seconds() / 3600.0), 1)
                if duration_h is None:
                    if "Long-term disruption" in disruption:
                        duration_h = 48.0
                    elif "Short-term disruption" in disruption:
                        duration_h = 12.0

                try:
                    w_int = float(row.get("weighted_intensity") or 2.0)
                except ValueError:
                    w_int = 2.0
                severity = min(10.0, round(max(1.5, w_int * 1.15), 2))
                is_long_disruption = (
                    "Long-term disruption" in disruption
                    or func_impact in {"Days (< 7 days)", "Weeks (< 4 weeks)", "Months"}
                    or (duration_h is not None and duration_h >= 24.0)
                )
                recovery_h = estimate_recovery_hours(sector, duration_h, severity)

                src_url = (row.get("source_url") or "").split(";")[0].strip()
                if not src_url.startswith("http"):
                    src_url = "https://eurepoc.eu/database/"

                lag_days = None
                if added_dt and added_dt >= start_dt:
                    lag_days = round((added_dt - start_dt).total_seconds() / 86400.0, 1)

                events.append(
                    {
                        "event_uid": f"eurepoc:{inc_id}",
                        "dedup_key": make_dedup_key(event_date, country, org, "cyber_incident"),
                        "source_id": "eurepoc_v1_3",
                        "source_group": "academic_benchmark",
                        "is_stable_panel": True,
                        "event_date": event_date,
                        "discovered_date": event_date,
                        "published_date": added_dt.strftime("%Y-%m-%d") if added_dt else event_date,
                        "resolved_date": end_dt.strftime("%Y-%m-%d") if end_dt else None,
                        "duration_hours": duration_h,
                        "country": country,
                        "region": region,
                        "organization": org[:180],
                        "sector": sector,
                        "event_type": "cyber_incident",
                        "severity_score": severity,
                        "recovery_effort_hours": recovery_h,
                        "is_major_disruption": int(is_long_disruption and w_int >= 4.0),
                        "confirmed_cause": row.get("incident_type") or "EuRepoC verified incident",
                        "ai_involvement": detect_ai_involvement(f"{title} {desc}"),
                        "confidence": 0.94,
                        "title": title,
                        "summary": desc[:600],
                        "source_url": src_url,
                        "raw_meta": {
                            "weighted_intensity": w_int,
                            "disruption": disruption,
                            "functional_impact": func_impact,
                            "zero_days": row.get("zero_days"),
                            "initiator": row.get("settled_initiator"),
                            "reporting_lag_days": lag_days,
                        },
                    }
                )

        return CollectionResult(
            source_id="eurepoc_v1_3",
            source_group="academic_benchmark",
            status="ok",
            events=events,
            http_status=http_status,
            raw_path=str(csv_path),
            sha256=sha,
        )
    except Exception as exc:
        return CollectionResult(
            source_id="eurepoc_v1_3",
            source_group="academic_benchmark",
            status="error",
            error_message=str(exc),
        )
