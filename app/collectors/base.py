"""Shared snapshot archival, HTTP client factory, and result structures."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import certifi
import httpx

from app.config import HTTP_TIMEOUT_SEC, SNAPSHOTS_DIR, USER_AGENT


@dataclass
class CollectionResult:
    source_id: str
    source_group: str
    status: str  # ok | cached | error
    events: list[dict[str, Any]] = field(default_factory=list)
    http_status: int | None = None
    raw_path: str | None = None
    sha256: str | None = None
    error_message: str | None = None
    fetched_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )


def make_http_client(timeout: float = HTTP_TIMEOUT_SEC) -> httpx.Client:
    return httpx.Client(
        verify=certifi.where(),
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )


def write_snapshot_bytes(snapshot_date: str, filename: str, payload: bytes) -> tuple[str, str]:
    """Save immutable raw daily snapshot and return (relative_path, sha256)."""
    day_dir = SNAPSHOTS_DIR / snapshot_date
    day_dir.mkdir(parents=True, exist_ok=True)
    target = day_dir / filename
    target.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    return str(target), digest


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
