"""Collector for OONI confirmed network interference / shutdown incidents."""
from __future__ import annotations

from typing import Any

from app.collectors.base import CollectionResult, make_http_client, write_snapshot_bytes
from app.config import OONI_INCIDENTS_URL
from app.taxonomy import (
    country_to_region,
    estimate_recovery_hours,
    make_dedup_key,
    normalize_country,
    parse_iso_dt,
)


def collect_ooni_incidents(snapshot_date: str) -> CollectionResult:
    try:
        with make_http_client(timeout=15.0) as client:
            resp = client.get(OONI_INCIDENTS_URL, params={"limit": 150})
            resp.raise_for_status()
            raw_path, sha = write_snapshot_bytes(snapshot_date, "ooni_incidents.json", resp.content)
            incidents = resp.json().get("incidents", [])
            events: list[dict[str, Any]] = []

            for inc in incidents:
                inc_id = inc.get("id")
                start_dt = parse_iso_dt(inc.get("start_time"))
                if not inc_id or not start_dt:
                    continue
                end_dt = parse_iso_dt(inc.get("end_time"))
                if end_dt and end_dt >= start_dt:
                    duration_h = round((end_dt - start_dt).total_seconds() / 3600.0, 2)
                else:
                    duration_h = 72.0  # ongoing network restriction

                ccs = inc.get("CCs") or []
                country = normalize_country(ccs[0] if ccs else "GLOBAL")
                region = country_to_region(country)
                title = inc.get("title") or f"OONI network incident {inc_id}"
                short_desc = inc.get("short_description") or ""
                event_date = start_dt.strftime("%Y-%m-%d")
                is_shutdown = any(
                    k in f"{title} {short_desc}".lower()
                    for k in ("shutdown", "blackout", "disruption", "outage", "throttl", "block")
                )
                severity = 6.8 if is_shutdown and duration_h >= 24 else 4.8
                recovery_h = estimate_recovery_hours("cdn_dns_network", min(duration_h, 168.0), severity)

                events.append(
                    {
                        "event_uid": f"ooni:{inc_id}",
                        "dedup_key": make_dedup_key(event_date, country, f"ooni_{inc_id}", "network_disruption"),
                        "source_id": "ooni",
                        "source_group": "network_telemetry",
                        "is_stable_panel": True,
                        "event_date": event_date,
                        "discovered_date": event_date,
                        "published_date": (inc.get("create_time") or event_date)[:10],
                        "resolved_date": end_dt.strftime("%Y-%m-%d") if end_dt else None,
                        "duration_hours": duration_h,
                        "country": country,
                        "region": region,
                        "organization": f"OONI Measured Network ({country})",
                        "sector": "cdn_dns_network",
                        "event_type": "network_disruption",
                        "severity_score": severity,
                        "recovery_effort_hours": recovery_h,
                        "is_major_disruption": int(is_shutdown and duration_h >= 24.0),
                        "confirmed_cause": f"OONI verified network event ({inc.get('event_type', 'incident')})",
                        "ai_involvement": "unknown",
                        "confidence": 0.9,
                        "title": f"OONI [{country}]: {title}",
                        "summary": short_desc[:600],
                        "source_url": f"https://explorer.ooni.org/findings/{inc_id}",
                        "raw_meta": {"ccs": ccs, "event_type": inc.get("event_type"), "asns": inc.get("ASNs", [])},
                    }
                )

            return CollectionResult(
                source_id="ooni",
                source_group="network_telemetry",
                status="ok",
                events=events,
                http_status=resp.status_code,
                raw_path=raw_path,
                sha256=sha,
            )
    except Exception as exc:
        return CollectionResult(
            source_id="ooni",
            source_group="network_telemetry",
            status="error",
            error_message=str(exc),
        )
