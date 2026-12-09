"""Configuration, taxonomy constants, and provider panel for Digital Collapse Observatory."""
from __future__ import annotations

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
CACHE_DIR = DATA_DIR / "raw_cache"
DB_PATH = DATA_DIR / "observatory.db"

# 10 standardized critical digital & physical-digital sectors
SECTORS: list[dict] = [
    {"id": "cloud_infra", "label": "Cloud & Data Centers", "short": "Cloud", "weight": 1.5, "critical": True, "default_recovery_hours": 18.0},
    {"id": "cdn_dns_network", "label": "CDN, DNS, BGP & Telecom", "short": "Net/DNS", "weight": 1.6, "critical": True, "default_recovery_hours": 16.0},
    {"id": "software_supply_chain", "label": "Software Supply Chain & KEV", "short": "Supply Chain", "weight": 1.4, "critical": True, "default_recovery_hours": 24.0},
    {"id": "finance", "label": "Finance & Payments", "short": "Finance", "weight": 1.35, "critical": True, "default_recovery_hours": 48.0},
    {"id": "energy_utilities", "label": "Energy & Utilities", "short": "Energy", "weight": 1.45, "critical": True, "default_recovery_hours": 60.0},
    {"id": "healthcare", "label": "Healthcare", "short": "Health", "weight": 1.25, "critical": True, "default_recovery_hours": 56.0},
    {"id": "transport_logistics", "label": "Transport & Logistics", "short": "Logistics", "weight": 1.2, "critical": True, "default_recovery_hours": 40.0},
    {"id": "government", "label": "Government & Registries", "short": "Gov", "weight": 1.15, "critical": True, "default_recovery_hours": 48.0},
    {"id": "manufacturing_industrial", "label": "Manufacturing & OT/ICS", "short": "Industry", "weight": 1.0, "critical": False, "default_recovery_hours": 36.0},
    {"id": "comms_media_ai", "label": "Comms, AI Platforms & Media", "short": "Comms/AI", "weight": 0.95, "critical": False, "default_recovery_hours": 14.0},
]

SECTOR_IDS = [s["id"] for s in SECTORS]
SECTOR_BY_ID = {s["id"]: s for s in SECTORS}
CRITICAL_SECTOR_IDS = {s["id"] for s in SECTORS if s["critical"]}

# Regions supported on the observatory dashboard
EU_COUNTRIES = {
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR",
    "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU", "MT", "NL",
    "PL", "PT", "RO", "SK", "SI", "ES", "SE", "GB", "UK", "NO",
    "CH", "IS", "UA", "RS", "MD",
}

REGIONS: dict[str, dict] = {
    "global": {"id": "global", "label": "Global", "countries": None},
    "RU": {"id": "RU", "label": "Russia", "countries": {"RU"}},
    "US": {"id": "US", "label": "United States", "countries": {"US"}},
    "EU": {"id": "EU", "label": "Europe", "countries": EU_COUNTRIES},
    "CN": {"id": "CN", "label": "China", "countries": {"CN", "HK"}},
}

# Fixed stable panel of critical cloud, network, code, and comms infrastructure providers
STATUSPAGE_PROVIDERS: list[dict] = [
    {
        "id": "cloudflare",
        "name": "Cloudflare",
        "url": "https://www.cloudflarestatus.com/api/v2/incidents.json",
        "sector": "cdn_dns_network",
        "country": "GLOBAL",
        "weight": 1.8,
    },
    {
        "id": "github",
        "name": "GitHub",
        "url": "https://www.githubstatus.com/api/v2/incidents.json",
        "sector": "software_supply_chain",
        "country": "GLOBAL",
        "weight": 1.5,
    },
    {
        "id": "npm",
        "name": "npm Registry",
        "url": "https://status.npmjs.org/api/v2/incidents.json",
        "sector": "software_supply_chain",
        "country": "GLOBAL",
        "weight": 1.4,
    },
    {
        "id": "pypi",
        "name": "PyPI / Python Infra",
        "url": "https://status.python.org/api/v2/incidents.json",
        "sector": "software_supply_chain",
        "country": "GLOBAL",
        "weight": 1.3,
    },
    {
        "id": "digitalocean",
        "name": "DigitalOcean",
        "url": "https://status.digitalocean.com/api/v2/incidents.json",
        "sector": "cloud_infra",
        "country": "GLOBAL",
        "weight": 1.3,
    },
    {
        "id": "vercel",
        "name": "Vercel",
        "url": "https://www.vercel-status.com/api/v2/incidents.json",
        "sector": "cloud_infra",
        "country": "GLOBAL",
        "weight": 1.1,
    },
    {
        "id": "atlassian",
        "name": "Atlassian",
        "url": "https://status.atlassian.com/api/v2/incidents.json",
        "sector": "software_supply_chain",
        "country": "GLOBAL",
        "weight": 1.2,
    },
    {
        "id": "twilio",
        "name": "Twilio",
        "url": "https://status.twilio.com/api/v2/incidents.json",
        "sector": "cdn_dns_network",
        "country": "GLOBAL",
        "weight": 1.2,
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "url": "https://status.openai.com/api/v2/incidents.json",
        "sector": "comms_media_ai",
        "country": "GLOBAL",
        "weight": 1.15,
    },
    {
        "id": "zoom",
        "name": "Zoom",
        "url": "https://status.zoom.us/api/v2/incidents.json",
        "sector": "comms_media_ai",
        "country": "GLOBAL",
        "weight": 1.0,
    },
    {
        "id": "discord",
        "name": "Discord",
        "url": "https://discordstatus.com/api/v2/incidents.json",
        "sector": "comms_media_ai",
        "country": "GLOBAL",
        "weight": 0.9,
    },
    {
        "id": "reddit",
        "name": "Reddit",
        "url": "https://www.redditstatus.com/api/v2/incidents.json",
        "sector": "comms_media_ai",
        "country": "GLOBAL",
        "weight": 0.8,
    },
]

# Official Zenodo URL for EuRepoC Global Dataset v1.3.2
EUREPOC_ZENODO_URL = (
    "https://zenodo.org/api/records/14965395/files/eurepoc_global_dataset_1_3.csv/content"
)
CISA_KEV_URL = (
    "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
)
FIRST_EPSS_URL = "https://api.first.org/data/v1/epss"
GCP_STATUS_URL = "https://status.cloud.google.com/incidents.json"
AWS_STATUS_URL = "https://status.aws.amazon.com/data.json"
IODA_EVENTS_URL = "https://api.ioda.inetintel.cc.gatech.edu/v2/outages/events"
OONI_INCIDENTS_URL = "https://api.ooni.io/api/v1/incidents/search"
RANSOMWARE_LIVE_BASE = "https://api.ransomware.live/v2"

HTTP_TIMEOUT_SEC = 18.0
USER_AGENT = "DigitalCollapseObservatory/0.2 (+research-observatory)"
