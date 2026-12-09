"""FastAPI application for Digital Collapse Observatory."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.collectors.pipeline import run_ingestion
from app.config import REGIONS, SECTOR_IDS
from app.db import get_conn, init_db
from app.models.cascade import simulate_cascade_shock
from app.models.engine import compute_observatory_state
from app.models.extrapolation import compute_global_extrapolation
from app.models.recovery import simulate_recovery_whatif

STATIC_DIR = Path(__file__).resolve().parent / "static"

@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(
    title="Digital Collapse Observatory API",
    version="0.2.0",
    description="Research observatory for systemic digital risk: recovery pressure ρ_t, cascade spectral radius ρ(K), Hawkes self-excitation, and Bayesian crisis forecasting.",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class RecoverySimRequest(BaseModel):
    daily_damage_hours: float = Field(180.0, ge=0.0, le=50000.0)
    daily_capacity_hours: float = Field(220.0, ge=1.0, le=50000.0)
    horizon_days: int = Field(30, ge=7, le=365)
    initial_backlog: float = Field(0.0, ge=0.0, le=500000.0)
    shock_multiplier: float = Field(1.0, ge=1.0, le=10.0)
    shock_days: int = Field(0, ge=0, le=90)


class CascadeSimRequest(BaseModel):
    origin_sector: str = Field("cloud_infra")
    initial_magnitude: float = Field(1.0, ge=0.1, le=5.0)
    steps: int = Field(5, ge=1, le=8)
    region: str = Field("global")
    stable_panel_only: bool = Field(False)


@app.get("/api/health")
def health() -> dict[str, Any]:
    with get_conn() as conn:
        events_cnt = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        last_run = conn.execute(
            "SELECT snapshot_date, status, completeness_ratio, finished_at FROM snapshot_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return {
        "status": "ok",
        "events_count": int(events_cnt),
        "last_snapshot": dict(last_run) if last_run else None,
    }


def build_full_snapshot_bundle(refresh_model: bool = False) -> dict[str, Any]:
    """Assemble the complete self-contained JSON bundle used by both /api/snapshot and static dist/."""
    scenarios = {
        sc: compute_global_extrapolation(scenario=sc)
        for sc in ("stagnant", "base", "adaptive")
    }
    observatory = compute_observatory_state(
        region="global",
        stable_panel_only=True,
        use_cache=not refresh_model,
    )
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT event_uid, source_id, source_group, event_date, duration_hours,
                   sector, event_type, severity_score, is_major_disruption,
                   confirmed_cause, ai_involvement, title, source_url
            FROM events
            WHERE is_stable_panel = 1
            ORDER BY event_date DESC, severity_score DESC
            LIMIT 250
            """
        ).fetchall()
    return {
        "schema_version": "1.0",
        "generated_at_utc": observatory.get("computed_at"),
        "snapshot_date": observatory.get("completeness", {}).get("snapshot_date"),
        "scenarios": scenarios,
        "observatory": observatory,
        "events": [dict(r) for r in rows],
    }


@app.get("/api/snapshot")
def get_full_snapshot(refresh_model: bool = Query(False)) -> dict[str, Any]:
    return build_full_snapshot_bundle(refresh_model=refresh_model)


@app.get("/api/extrapolation")
def get_extrapolation(
    scenario: str = Query("base", description="Defense scenario: stagnant | base | adaptive"),
    capacity_mult: float | None = Query(None, ge=1.8, le=5.0, description="Optional override for 2024 capacity multiple"),
    defense_growth_yr: float | None = Query(None, ge=0.0, le=0.30, description="Optional override for annual defense growth rate (0.0..0.30)"),
) -> dict[str, Any]:
    return compute_global_extrapolation(
        scenario=scenario,
        capacity_mult=capacity_mult,
        defense_growth_yr=defense_growth_yr,
    )


@app.get("/api/observatory")
def get_observatory(
    region: str = Query("global", description="Region code: global, RU, US, EU, CN"),
    stable_panel_only: bool = Query(False, description="Restrict to fixed stable panel without expanding feeds"),
    refresh_model: bool = Query(False, description="Bypass model cache and recompute"),
) -> dict[str, Any]:
    return compute_observatory_state(
        region=region if region in REGIONS else "global",
        stable_panel_only=stable_panel_only,
        use_cache=not refresh_model,
    )


@app.get("/api/events")
def list_events(
    region: str = Query("global"),
    sector: str | None = Query(None),
    source_group: str | None = Query(None),
    major_only: bool = Query(False),
    stable_panel_only: bool = Query(False),
    search: str | None = Query(None),
    limit: int = Query(60, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    clauses = ["1=1"]
    params: list[Any] = []

    reg_cfg = REGIONS.get(region, REGIONS["global"])
    if reg_cfg["countries"] is not None:
        ph = ",".join("?" for _ in reg_cfg["countries"])
        clauses.append(f"(country IN ({ph}) OR source_group IN ('infra_status_panel', 'vulnerability_pressure'))")
        params.extend(sorted(reg_cfg["countries"]))

    if sector and sector in SECTOR_IDS:
        clauses.append("sector = ?")
        params.append(sector)
    if source_group:
        clauses.append("source_group = ?")
        params.append(source_group)
    if major_only:
        clauses.append("is_major_disruption = 1")
    if stable_panel_only:
        clauses.append("is_stable_panel = 1")
    if search:
        clauses.append("(title LIKE ? OR organization LIKE ? OR summary LIKE ?)")
        like = f"%{search.strip()}%"
        params.extend([like, like, like])

    where_sql = " AND ".join(clauses)
    with get_conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM events WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT e.event_uid, e.source_id, e.source_group, e.is_stable_panel,
                   e.event_date, e.discovered_date, e.resolved_date, e.duration_hours,
                   e.country, e.region, e.organization, e.sector, e.event_type,
                   e.severity_score, e.recovery_effort_hours, e.is_major_disruption,
                   e.confirmed_cause, e.ai_involvement, e.confidence,
                   e.title, e.summary, e.source_url,
                   (SELECT COUNT(*) FROM event_sources es WHERE es.event_uid = e.event_uid) AS mentions_count
            FROM events e
            WHERE {where_sql}
            ORDER BY e.event_date DESC, e.severity_score DESC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()

    return {
        "total": int(total),
        "limit": limit,
        "offset": offset,
        "items": [dict(r) for r in rows],
    }


@app.post("/api/simulate/recovery")
def api_simulate_recovery(req: RecoverySimRequest) -> dict[str, Any]:
    return simulate_recovery_whatif(
        daily_damage_hours=req.daily_damage_hours,
        daily_capacity_hours=req.daily_capacity_hours,
        horizon_days=req.horizon_days,
        initial_backlog=req.initial_backlog,
        shock_multiplier=req.shock_multiplier,
        shock_days=req.shock_days,
    )


@app.post("/api/simulate/cascade")
def api_simulate_cascade(req: CascadeSimRequest) -> dict[str, Any]:
    state = compute_observatory_state(
        region=req.region if req.region in REGIONS else "global",
        stable_panel_only=req.stable_panel_only,
        use_cache=True,
    )
    matrix = state["cascade"]["matrix"]
    return simulate_cascade_shock(
        matrix=matrix,
        origin_sector=req.origin_sector,
        initial_magnitude=req.initial_magnitude,
        steps=req.steps,
    )


@app.post("/api/ingest")
def trigger_ingest() -> dict[str, Any]:
    return run_ingestion()


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
