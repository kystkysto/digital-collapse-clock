"""Normalization of countries, regions, sectors, deduplication keys, and AI involvement."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from app.config import EU_COUNTRIES, SECTOR_BY_ID


def normalize_country(raw: str | None) -> str:
    if not raw:
        return "GLOBAL"
    text = str(raw).strip().upper()
    if not text or text in {"NOT AVAILABLE", "UNKNOWN", "NONE", "N/A", "NULL"}:
        return "GLOBAL"
    # EuRepoC sometimes contains semicolon-separated duplicates like "US;US" or "DE;FR"
    parts = [p.strip() for p in re.split(r"[;,/|]", text) if p.strip()]
    if not parts:
        return "GLOBAL"
    first = parts[0]
    if first == "UK":
        return "GB"
    if len(first) == 2 and first.isalpha():
        return first
    mapping = {
        "UNITED STATES": "US",
        "USA": "US",
        "RUSSIA": "RU",
        "RUSSIAN FEDERATION": "RU",
        "CHINA": "CN",
        "GERMANY": "DE",
        "FRANCE": "FR",
        "UNITED KINGDOM": "GB",
        "UKRAINE": "UA",
        "CANADA": "CA",
        "JAPAN": "JP",
        "INDIA": "IN",
        "AUSTRALIA": "AU",
        "BRAZIL": "BR",
        "GLOBAL": "GLOBAL",
    }
    return mapping.get(first, "GLOBAL")


def country_to_region(country: str) -> str:
    c = (country or "GLOBAL").upper()
    if c == "GLOBAL":
        return "GLOBAL"
    if c == "US":
        return "US"
    if c == "RU":
        return "RU"
    if c in {"CN", "HK"}:
        return "CN"
    if c in EU_COUNTRIES:
        return "EU"
    return "OTHER"


def map_sector(raw_text: str | None, fallback: str = "software_supply_chain") -> str:
    """Map heterogeneous source labels (EuRepoC, Ransomware.live, KEV vendors) to 10 sectors."""
    if not raw_text:
        return fallback
    t = str(raw_text).lower()
    if any(k in t for k in ("cloud", "hosting", "data center", "datacenter", "aws", "azure", "gcp", "digitalocean", "vercel", "vmware", "citrix")):
        return "cloud_infra"
    if any(k in t for k in ("telecom", "isp", "cdn", "dns", "bgp", "network", "cisco", "juniper", "fortinet", "palo alto", "ivanti", "f5", "cloudflare", "twilio", "router", "vpn")):
        return "cdn_dns_network"
    if any(k in t for k in ("energy", "utilit", "oil", "gas", "power", "electric", "water", "nuclear", "grid")):
        return "energy_utilities"
    if any(k in t for k in ("financ", "bank", "insur", "payment", "fintech", "credit", "accounting", "crypto")):
        return "finance"
    if any(k in t for k in ("health", "hospital", "medic", "pharma", "clinic", "biotech")):
        return "healthcare"
    if any(k in t for k in ("transport", "logist", "aviation", "airline", "port", "maritime", "rail", "postal", "shipping", "freight", "automotive")):
        return "transport_logistics"
    if any(k in t for k in ("govern", "ministry", "ministries", "civil service", "admin", "municip", "defense", "defence", "military", "police", "legislative", "political", "state institution", "public sector", "embassy")):
        return "government"
    if any(k in t for k in ("manufactur", "industrial", "chemical", "mining", "metal", "construct", "agricult", "food", "aerospace", "machinery", "scada", "ics")):
        return "manufacturing_industrial"
    if any(k in t for k in ("media", "news", "broadcast", "educat", "university", "school", "social", "entertain", "gaming", "openai", "discord", "reddit", "zoom", "telecom media", "hospitality")):
        return "comms_media_ai"
    if any(k in t for k in ("tech", "software", "saas", "it ", "cyber", "microsoft", "apple", "google", "oracle", "sap", "adobe", "linux", "apache", "npm", "pypi", "github", "atlassian")):
        return "software_supply_chain"
    return fallback


def make_dedup_key(event_date: str, country: str, org_or_entity: str, event_type: str) -> str:
    """Create canonical dedup key so multiple reports of the same incident collapse to 1 event."""
    norm_org = re.sub(r"[^a-z0-9]+", "", (org_or_entity or "").lower())[:48]
    # Bucket by 3-day window or exact date + entity so near-simultaneous reports merge
    base = f"{event_date[:10]}|{country.upper()}|{event_type}|{norm_org}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:24]


def detect_ai_involvement(text: str | None) -> str:
    """Strict rule: default to 'unknown' unless explicit textual evidence exists."""
    if not text:
        return "unknown"
    low = text.lower()
    explicit = (
        "ai-generated", "ai-powered attack", "llm-assisted", "deepfake",
        "autonomous ai agent", "artificial intelligence exploit", "prompt injection",
    )
    if any(k in low for k in explicit):
        return "suspected"
    return "unknown"


def parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    s = str(value).strip()
    if not s or s.lower() in {"not available", "none", "null"}:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def estimate_recovery_hours(sector: str, duration_hours: float | None, severity: float) -> float:
    """Convert observed duration & severity into equivalent sector recovery effort hours (A_t)."""
    base = SECTOR_BY_ID.get(sector, {}).get("default_recovery_hours", 24.0)
    sev_mult = 0.4 + 0.18 * max(0.5, min(10.0, severity))
    if duration_hours is not None and duration_hours > 0:
        # Cap extreme stale open tickets at 30 days (720h) to prevent corrupted timestamps dominating
        clamped = min(float(duration_hours), 720.0)
        return round(max(1.0, clamped * sev_mult), 2)
    return round(base * (sev_mult * 0.65), 2)
