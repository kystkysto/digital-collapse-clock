"""Stable panel collector for critical cloud, CDN, code registry, and comms status APIs."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.collectors.base import CollectionResult, make_http_client, write_snapshot_bytes
from app.config import AWS_STATUS_URL, GCP_STATUS_URL, STATUSPAGE_PROVIDERS
from app.taxonomy import (
    detect_ai_involvement,
    estimate_recovery_hours,
    make_dedup_key,
    parse_iso_dt,
)

IMPACT_SEVERITY = {
    "none": 1.8,
    "maintenance": 1.2,
    "minor": 4.0,
    "major": 7.5,
    "critical": 9.5,
    "low": 3.0,
    "medium": 5.5,
    "high": 8.0,
}


def _collect_statuspage_provider(client, provider: dict, snapshot_date: str) -> CollectionResult:
    source_id = f"status_{provider['id']}"
    try:
        resp = client.get(provider["url"])
        resp.raise_for_status()
        raw_path, sha = write_snapshot_bytes(snapshot_date, f"{source_id}.json", resp.content)
        payload = resp.json()
        incidents = payload.get("incidents", [])
        now_utc = datetime.now(timezone.utc)
        events: list[dict[str, Any]] = []

        for inc in incidents:
            inc_id = inc.get("id")
            created_dt = parse_iso_dt(inc.get("created_at"))
            if not inc_id or not created_dt:
                continue
            resolved_dt = parse_iso_dt(inc.get("resolved_at"))
            status_val = (inc.get("status") or "").lower()
            if resolved_dt and resolved_dt >= created_dt:
                duration_h = round((resolved_dt - created_dt).total_seconds() / 3600.0, 2)
            elif status_val not in {"resolved", "completed", "postmortem"}:
                duration_h = round(max(0.25, (now_utc - created_dt).total_seconds() / 3600.0), 2)
            else:
                duration_h = 1.0

            impact = (inc.get("impact") or "minor").lower()
            base_sev = IMPACT_SEVERITY.get(impact, 3.5)
            dur_boost = min(2.0, duration_h / 6.0)
            severity = min(10.0, round(base_sev * (0.75 + 0.15 * provider["weight"]) + dur_boost, 2))
            recovery_h = round(
                estimate_recovery_hours(provider["sector"], max(duration_h, 0.5), severity)
                * provider["weight"],
                2,
            )
            # Strict Level 1 major disruption on critical hub: major/critical >= 2h or any non-trivial outage >= 18h
            is_major = int(
                (impact in {"major", "critical"} and duration_h >= 2.0)
                or (duration_h >= 18.0 and impact not in {"none", "maintenance"})
            )

            updates = inc.get("incident_updates") or []
            latest_body = updates[0].get("body", "") if updates else ""
            title = f"{provider['name']}: {inc.get('name') or 'Service incident'}"
            event_date = created_dt.strftime("%Y-%m-%d")

            events.append(
                {
                    "event_uid": f"{source_id}:{inc_id}",
                    "dedup_key": make_dedup_key(event_date, "GLOBAL", f"{provider['id']}_{inc_id}", "outage"),
                    "source_id": source_id,
                    "source_group": "infra_status_panel",
                    "is_stable_panel": True,
                    "event_date": event_date,
                    "discovered_date": event_date,
                    "published_date": event_date,
                    "resolved_date": resolved_dt.strftime("%Y-%m-%d") if resolved_dt else None,
                    "duration_hours": duration_h,
                    "country": "GLOBAL",
                    "region": "GLOBAL",
                    "organization": provider["name"],
                    "sector": provider["sector"],
                    "event_type": "outage",
                    "severity_score": severity,
                    "recovery_effort_hours": recovery_h,
                    "is_major_disruption": is_major,
                    "confirmed_cause": f"Operational outage ({impact}, status={status_val})",
                    "ai_involvement": detect_ai_involvement(f"{title} {latest_body}"),
                    "confidence": 0.98,
                    "title": title,
                    "summary": latest_body[:500],
                    "source_url": inc.get("shortlink") or provider["url"],
                    "raw_meta": {
                        "provider_id": provider["id"],
                        "impact": impact,
                        "status": status_val,
                        "provider_weight": provider["weight"],
                    },
                }
            )

        return CollectionResult(
            source_id=source_id,
            source_group="infra_status_panel",
            status="ok",
            events=events,
            http_status=resp.status_code,
            raw_path=raw_path,
            sha256=sha,
        )
    except Exception as exc:
        return CollectionResult(
            source_id=source_id,
            source_group="infra_status_panel",
            status="error",
            error_message=str(exc),
        )


def _collect_gcp_status(client, snapshot_date: str) -> CollectionResult:
    source_id = "status_gcp"
    try:
        resp = client.get(GCP_STATUS_URL)
        resp.raise_for_status()
        raw_path, sha = write_snapshot_bytes(snapshot_date, "status_gcp.json", resp.content)
        incidents = resp.json()
        events: list[dict[str, Any]] = []
        now_utc = datetime.now(timezone.utc)

        for inc in incidents:
            inc_id = inc.get("id")
            begin_dt = parse_iso_dt(inc.get("begin") or inc.get("created"))
            if not inc_id or not begin_dt:
                continue
            end_dt = parse_iso_dt(inc.get("end"))
            if end_dt and end_dt >= begin_dt:
                duration_h = round((end_dt - begin_dt).total_seconds() / 3600.0, 2)
            else:
                duration_h = round(max(1.0, (now_utc - begin_dt).total_seconds() / 3600.0), 2)

            sev_label = (inc.get("severity") or "medium").lower()
            status_impact = (inc.get("status_impact") or "").upper()
            base_sev = IMPACT_SEVERITY.get(sev_label, 5.5)
            if "OUTAGE" in status_impact:
                base_sev = max(base_sev, 8.2)
            severity = min(10.0, round(base_sev + min(1.5, duration_h / 8.0), 2))
            recovery_h = round(estimate_recovery_hours("cloud_infra", duration_h, severity) * 1.9, 2)
            is_major = int((sev_label == "high" and duration_h >= 2.0) or ("OUTAGE" in status_impact and duration_h >= 3.0) or duration_h >= 12.0)
            svc = inc.get("service_name") or "Google Cloud"
            uri = inc.get("uri") or ""
            url = f"https://status.cloud.google.com/{uri.lstrip('/')}" if uri else "https://status.cloud.google.com/"
            event_date = begin_dt.strftime("%Y-%m-%d")

            events.append(
                {
                    "event_uid": f"status_gcp:{inc_id}",
                    "dedup_key": make_dedup_key(event_date, "GLOBAL", f"gcp_{inc_id}", "outage"),
                    "source_id": source_id,
                    "source_group": "infra_status_panel",
                    "is_stable_panel": True,
                    "event_date": event_date,
                    "discovered_date": event_date,
                    "published_date": event_date,
                    "resolved_date": end_dt.strftime("%Y-%m-%d") if end_dt else None,
                    "duration_hours": duration_h,
                    "country": "GLOBAL",
                    "region": "GLOBAL",
                    "organization": f"Google Cloud ({svc})",
                    "sector": "cloud_infra",
                    "event_type": "outage",
                    "severity_score": severity,
                    "recovery_effort_hours": recovery_h,
                    "is_major_disruption": is_major,
                    "confirmed_cause": f"GCP {status_impact or sev_label}",
                    "ai_involvement": detect_ai_involvement(inc.get("external_desc")),
                    "confidence": 0.99,
                    "title": f"Google Cloud ({svc}): {(inc.get('external_desc') or 'Cloud incident')[:160]}",
                    "summary": (inc.get("external_desc") or "")[:600],
                    "source_url": url,
                    "raw_meta": {
                        "service": svc,
                        "severity_label": sev_label,
                        "status_impact": status_impact,
                        "affected_locations": inc.get("previously_affected_locations", []),
                    },
                }
            )

        return CollectionResult(
            source_id=source_id,
            source_group="infra_status_panel",
            status="ok",
            events=events,
            http_status=resp.status_code,
            raw_path=raw_path,
            sha256=sha,
        )
    except Exception as exc:
        return CollectionResult(
            source_id=source_id,
            source_group="infra_status_panel",
            status="error",
            error_message=str(exc),
        )


def _collect_aws_status(client, snapshot_date: str) -> CollectionResult:
    source_id = "status_aws"
    try:
        resp = client.get(AWS_STATUS_URL)
        resp.raise_for_status()
        raw_path, sha = write_snapshot_bytes(snapshot_date, "status_aws.json", resp.content)
        # AWS Health feed is frequently UTF-16 encoded
        raw_bytes = resp.content
        if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw_bytes.decode("utf-16")
        else:
            text = raw_bytes.decode("utf-8", errors="replace")
        items = json.loads(text)
        if not isinstance(items, list):
            items = []

        # Group AWS event updates by arn
        grouped: dict[str, list[dict]] = {}
        for row in items:
            arn = row.get("arn") or row.get("event_log") or str(row.get("date"))
            grouped.setdefault(arn, []).append(row)

        events: list[dict[str, Any]] = []
        for arn, rows in grouped.items():
            ts_list = [int(r["date"]) for r in rows if str(r.get("date", "")).isdigit()]
            if not ts_list:
                continue
            start_dt = datetime.fromtimestamp(min(ts_list), tz=timezone.utc)
            end_dt = datetime.fromtimestamp(max(ts_list), tz=timezone.utc)
            duration_h = round(max(0.5, (end_dt - start_dt).total_seconds() / 3600.0), 2)
            latest = rows[-1]
            svc = latest.get("service_name") or latest.get("service") or "AWS"
            summary = latest.get("summary") or latest.get("description") or "AWS service event"
            status_code = str(latest.get("status", "1"))
            severity = 7.8 if status_code in {"2", "3"} or duration_h >= 3.0 else 5.2
            recovery_h = round(estimate_recovery_hours("cloud_infra", duration_h, severity) * 2.0, 2)
            event_date = start_dt.strftime("%Y-%m-%d")

            events.append(
                {
                    "event_uid": f"status_aws:{arn[-48:]}",
                    "dedup_key": make_dedup_key(event_date, "GLOBAL", f"aws_{svc}_{arn[-16:]}", "outage"),
                    "source_id": source_id,
                    "source_group": "infra_status_panel",
                    "is_stable_panel": True,
                    "event_date": event_date,
                    "discovered_date": event_date,
                    "published_date": event_date,
                    "resolved_date": end_dt.strftime("%Y-%m-%d"),
                    "duration_hours": duration_h,
                    "country": "GLOBAL",
                    "region": "GLOBAL",
                    "organization": f"AWS ({svc})",
                    "sector": "cloud_infra",
                    "event_type": "outage",
                    "severity_score": severity,
                    "recovery_effort_hours": recovery_h,
                    "is_major_disruption": int(severity >= 7.5 or duration_h >= 4.0),
                    "confirmed_cause": "AWS Health operational event",
                    "ai_involvement": detect_ai_involvement(summary),
                    "confidence": 0.99,
                    "title": f"AWS ({svc}): {summary[:160]}",
                    "summary": str(latest.get("description") or summary)[:600],
                    "source_url": "https://health.aws.amazon.com/health/status",
                    "raw_meta": {"arn": arn, "service": svc, "updates_count": len(rows)},
                }
            )

        return CollectionResult(
            source_id=source_id,
            source_group="infra_status_panel",
            status="ok",
            events=events,
            http_status=resp.status_code,
            raw_path=raw_path,
            sha256=sha,
        )
    except Exception as exc:
        return CollectionResult(
            source_id=source_id,
            source_group="infra_status_panel",
            status="error",
            error_message=str(exc),
        )


def collect_infra_status_panel(snapshot_date: str) -> list[CollectionResult]:
    results: list[CollectionResult] = []
    with make_http_client(timeout=15.0) as client:
        results.append(_collect_gcp_status(client, snapshot_date))
        results.append(_collect_aws_status(client, snapshot_date))
        for provider in STATUSPAGE_PROVIDERS:
            results.append(_collect_statuspage_provider(client, provider, snapshot_date))
    return results
