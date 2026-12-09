"""Collector for CISA Known Exploited Vulnerabilities (KEV) enriched with FIRST EPSS & CVE datePublished (Time-to-Exploit)."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import certifi
import httpx

from app.collectors.base import CollectionResult, make_http_client, write_snapshot_bytes
from app.config import CACHE_DIR, CISA_KEV_URL, FIRST_EPSS_URL
from app.taxonomy import detect_ai_involvement, estimate_recovery_hours, make_dedup_key, map_sector

# Critical global monoculture / edge / cloud / OS / network hub vendors (SPOF layer)
SPOF_VENDOR_KEYWORDS = (
    "microsoft", "cisco", "fortinet", "ivanti", "palo alto", "vmware", "citrix",
    "linux", "apple", "google", "oracle", "sap", "apache", "f5", "juniper",
    "sonicwall", "checkpoint", "check point", "broadcom", "atlassian", "gitlab",
    "jenkins", "openssl", "openssh", "nginx", "cloudflare", "aws", "amazon",
    "redhat", "red hat", "ubuntu", "canonical", "debian", "adobe", "progress",
    "solarwinds", "barracuda", "zyxel", "netgear", "d-link", "mikrotik", "sophos",
)


def _is_spof_vendor(vendor: str, product: str) -> bool:
    txt = f"{vendor} {product}".lower()
    return any(k in txt for k in SPOF_VENDOR_KEYWORDS)


def _fetch_epss_map(client, cves: list[str]) -> dict[str, tuple[float, float]]:
    """Fetch EPSS score and percentile for up to ~180 recent KEV CVEs in batches."""
    epss_map: dict[str, tuple[float, float]] = {}
    batch_size = 60
    for idx in range(0, len(cves), batch_size):
        batch = cves[idx : idx + batch_size]
        try:
            resp = client.get(FIRST_EPSS_URL, params={"cve": ",".join(batch)})
            if resp.status_code != 200:
                continue
            payload = resp.json()
            for row in payload.get("data", []):
                cve = row.get("cve")
                if cve:
                    epss_map[cve] = (float(row.get("epss", 0.0)), float(row.get("percentile", 0.0)))
        except Exception:
            continue
    return epss_map


async def _fetch_cve_published_async(cves: list[str]) -> dict[str, str]:
    """Fetch official CVE datePublished from CVEProject/cvelistV5 with MITRE AWG fallback."""
    out: dict[str, str] = {}
    sem = asyncio.Semaphore(28)
    limits = httpx.Limits(max_connections=32, max_keepalive_connections=28)
    async with httpx.AsyncClient(verify=certifi.where(), timeout=12.0, limits=limits) as cli:
        async def _one(cve: str) -> tuple[str, str | None]:
            parts = cve.split("-")
            if len(parts) != 3 or not parts[2].isdigit():
                return cve, None
            yr, num = parts[1], int(parts[2])
            bucket = f"{num // 1000}xxx"
            url = f"https://raw.githubusercontent.com/CVEProject/cvelistV5/main/cves/{yr}/{bucket}/{cve}.json"
            async with sem:
                try:
                    r = await cli.get(url)
                    if r.status_code == 200:
                        dp = r.json().get("cveMetadata", {}).get("datePublished")
                        if dp:
                            return cve, str(dp)[:10]
                except Exception:
                    pass
                try:
                    r2 = await cli.get(f"https://cveawg.mitre.org/api/cve/{cve}")
                    if r2.status_code == 200:
                        dp = r2.json().get("cveMetadata", {}).get("datePublished")
                        if dp:
                            return cve, str(dp)[:10]
                except Exception:
                    pass
                return cve, None

        results = await asyncio.gather(*(_one(c) for c in cves))
        for cve, dp in results:
            if dp:
                out[cve] = dp
    return out


def load_or_fetch_cve_published(cves: list[str]) -> dict[str, str]:
    """Load cached CVE publication dates and fetch only newly added missing CVEs."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / "cve_published.json"
    pub_map: dict[str, str] = {}
    if cache_file.exists():
        try:
            pub_map = json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pub_map = {}

    missing = [c for c in cves if c not in pub_map]
    if missing:
        try:
            fetched = asyncio.run(_fetch_cve_published_async(missing))
            pub_map.update(fetched)
            cache_file.write_text(json.dumps(pub_map, indent=2), encoding="utf-8")
        except Exception:
            pass
    return pub_map


def collect_cisa_kev(snapshot_date: str) -> CollectionResult:
    try:
        with make_http_client(timeout=20.0) as client:
            resp = client.get(CISA_KEV_URL)
            resp.raise_for_status()
            raw_bytes = resp.content
            raw_path, sha = write_snapshot_bytes(snapshot_date, "cisa_kev.json", raw_bytes)
            data = json.loads(raw_bytes)
            vulns = data.get("vulnerabilities", [])

            # Enrich recent 180 days of KEVs with FIRST EPSS exploitation probability
            cutoff = (datetime.now(timezone.utc) - timedelta(days=180)).strftime("%Y-%m-%d")
            recent_cves = [
                v["cveID"] for v in vulns if v.get("cveID") and (v.get("dateAdded") or "") >= cutoff
            ][:180]
            epss_map = _fetch_epss_map(client, recent_cves)
            if epss_map:
                write_snapshot_bytes(
                    snapshot_date,
                    "first_epss_recent_kev.json",
                    json.dumps(epss_map, indent=2).encode("utf-8"),
                )

            # Enrich all 2023..2026 KEVs (+ fresh 2022) with official CVE datePublished for Time-to-Exploit
            tte_targets = [
                v["cveID"]
                for v in vulns
                if v.get("cveID")
                and (
                    (v.get("dateAdded") or "") >= "2023-01-01"
                    or ((v.get("dateAdded") or "") >= "2022-01-01" and str(v["cveID"]).startswith("CVE-2022-"))
                )
            ]
            pub_map = load_or_fetch_cve_published(tte_targets)

            events: list[dict[str, Any]] = []
            for v in vulns:
                cve = v.get("cveID")
                added = v.get("dateAdded")
                if not cve or not added:
                    continue
                vendor = v.get("vendorProject") or "Unknown"
                product = v.get("product") or ""
                name = v.get("vulnerabilityName") or cve
                desc = v.get("shortDescription") or ""
                due_date = v.get("dueDate")
                ransom_use = str(v.get("knownRansomwareCampaignUse") or "Unknown")

                sector = map_sector(f"{vendor} {product} {name}", fallback="software_supply_chain")
                epss_score, epss_pct = epss_map.get(cve, (None, None))
                spof = _is_spof_vendor(vendor, product)

                cve_pub = pub_map.get(cve)
                tte_days: int | None = None
                if cve_pub:
                    try:
                        d_add = datetime.strptime(added[:10], "%Y-%m-%d")
                        d_pub = datetime.strptime(cve_pub[:10], "%Y-%m-%d")
                        tte_days = (d_add - d_pub).days
                    except ValueError:
                        tte_days = None

                severity = 5.0
                if ransom_use.lower() == "known":
                    severity += 1.8
                if spof or sector in {"cdn_dns_network", "cloud_infra"}:
                    severity += 1.2
                if tte_days is not None and tte_days <= 7:
                    severity += 1.2
                elif tte_days is not None and tte_days <= 14:
                    severity += 0.7
                if epss_score is not None and epss_score >= 0.7:
                    severity += 0.8
                severity = min(10.0, round(severity, 2))

                remediation_hours = estimate_recovery_hours(sector, None, severity)
                # Fast-exploited (<=14d) SPOF/critical-infra KEV or ransomware-used edge KEV
                is_major = int(
                    (tte_days is not None and tte_days <= 14 and (spof or sector in {"cdn_dns_network", "cloud_infra"}))
                    or (ransom_use.lower() == "known" and sector in {"cdn_dns_network", "cloud_infra"})
                )

                notes = v.get("notes") or ""
                first_url = ""
                for token in notes.split(";"):
                    token = token.strip()
                    if token.startswith("http"):
                        first_url = token
                        break
                if not first_url:
                    first_url = f"https://nvd.nist.gov/vuln/detail/{cve}"

                tte_tag = f", TTE={tte_days}d" if tte_days is not None else ""
                events.append(
                    {
                        "event_uid": f"cisa_kev:{cve}",
                        "dedup_key": make_dedup_key(added, "GLOBAL", cve, "vulnerability"),
                        "source_id": "cisa_kev",
                        "source_group": "vulnerability_pressure",
                        "is_stable_panel": True,
                        "event_date": added[:10],
                        "discovered_date": cve_pub or added[:10],
                        "published_date": added[:10],
                        "resolved_date": due_date[:10] if due_date else None,
                        "duration_hours": 24.0 if (tte_days is not None and tte_days <= 14) else 12.0,
                        "country": "GLOBAL",
                        "region": "GLOBAL",
                        "organization": f"{vendor} — {product}".strip(" —"),
                        "sector": sector,
                        "event_type": "vulnerability",
                        "severity_score": severity,
                        "recovery_effort_hours": remediation_hours,
                        "is_major_disruption": is_major,
                        "confirmed_cause": f"KEV active exploitation (ransomware={ransom_use}{tte_tag})",
                        "ai_involvement": detect_ai_involvement(f"{name} {desc}"),
                        "confidence": 0.96,
                        "title": f"{cve}: {vendor} {product} — {name}",
                        "summary": desc,
                        "source_url": first_url,
                        "raw_meta": {
                            "cve": cve,
                            "vendor": vendor,
                            "product": product,
                            "due_date": due_date,
                            "cve_published": cve_pub,
                            "tte_days": tte_days,
                            "is_spof_vendor": spof,
                            "known_ransomware": ransom_use,
                            "epss_score": epss_score,
                            "epss_percentile": epss_pct,
                            "cwes": v.get("cwes", []),
                        },
                    }
                )

            return CollectionResult(
                source_id="cisa_kev",
                source_group="vulnerability_pressure",
                status="ok",
                events=events,
                http_status=resp.status_code,
                raw_path=raw_path,
                sha256=sha,
            )
    except Exception as exc:
        return CollectionResult(
            source_id="cisa_kev",
            source_group="vulnerability_pressure",
            status="error",
            error_message=str(exc),
        )
