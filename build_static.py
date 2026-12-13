"""Build a 100% self-contained, zero-backend, zero-metadata static site into dist/.

Usage:
  PYTHONPATH=. .venv/bin/python build_static.py            # build from existing SQLite DB
  PYTHONPATH=. .venv/bin/python build_static.py --ingest   # refresh all public feeds, then build dist/
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

from app.collectors.pipeline import run_ingestion
from app.main import build_full_snapshot_bundle

ROOT = Path(__file__).resolve().parent
STATIC_SRC = ROOT / "app" / "static"
DIST_DIR = ROOT / "dist"


def _scrub_local_paths(obj: Any) -> Any:
    """Recursively strip any local filesystem paths (e.g. raw_path) before public static export."""
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            if k == "raw_path":
                continue
            cleaned[k] = _scrub_local_paths(v)
        return cleaned
    if isinstance(obj, list):
        return [_scrub_local_paths(x) for x in obj]
    return obj


def _validate_bundle(bundle: dict[str, Any]) -> None:
    """Fail fast before publishing if upstream telemetry corruption produced a degenerate snapshot."""
    comp = bundle.get("observatory", {}).get("completeness", {})
    sources_ok = int(comp.get("sources_ok", 0))
    total_events = int(comp.get("total_events_in_db", 0))
    base = bundle.get("scenarios", {}).get("base", {})
    sm = base.get("sensor_metrics", {})
    mttr_now = float(sm.get("mttr_now_h", 0.0))
    if sources_ok < 12 or total_events < 1000:
        raise RuntimeError(f"Refusing to publish degraded snapshot: sources_ok={sources_ok}, events={total_events}")
    if mttr_now > 48.0:
        raise RuntimeError(f"Refusing to publish anomalous IODA MTTR telemetry artifact: mttr_now_h={mttr_now}")


def build_static_site(do_ingest: bool = False, dist_dir: Path = DIST_DIR) -> Path:
    if do_ingest:
        summary = run_ingestion()
        print(
            f"[ingest] snapshot={summary['snapshot_date']} status={summary['status']} "
            f"sources={summary['sources_ok']}/{summary['sources_total']} upserted={summary['total_upserted']}"
        )

    bundle = build_full_snapshot_bundle(refresh_model=do_ingest)
    bundle = _scrub_local_paths(bundle)
    _validate_bundle(bundle)

    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    (dist_dir / "static" / "vendor").mkdir(parents=True, exist_ok=True)
    (dist_dir / "data").mkdir(parents=True, exist_ok=True)

    # Copy root HTML and public config
    shutil.copy2(STATIC_SRC / "index.html", dist_dir / "index.html")
    shutil.copy2(STATIC_SRC / "site_config.json", dist_dir / "site_config.json")
    # Prevent GitHub Pages Jekyll processing
    (dist_dir / ".nojekyll").write_text("", encoding="utf-8")

    # Copy static assets (no external CDN dependencies, zero cookies, Tor-friendly)
    for fname in ("styles.css", "app.js", "i18n.js"):
        shutil.copy2(STATIC_SRC / fname, dist_dir / "static" / fname)
    shutil.copy2(STATIC_SRC / "vendor" / "echarts.min.js", dist_dir / "static" / "vendor" / "echarts.min.js")

    # Write self-contained snapshot JSON
    snap_path = dist_dir / "data" / "snapshot.json"
    snap_path.write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    size_kb = snap_path.stat().st_size / 1024.0
    print(f"[build_static] built {dist_dir} (snapshot.json = {size_kb:.1f} KB, date = {bundle.get('snapshot_date')})")
    return dist_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Build static Digital Collapse Clock bundle.")
    parser.add_argument("--ingest", action="store_true", help="Refresh all public telemetry feeds before building.")
    args = parser.parse_args()
    build_static_site(do_ingest=args.ingest)


if __name__ == "__main__":
    main()
