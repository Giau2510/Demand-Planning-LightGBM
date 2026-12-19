"""Load the holiday-effect history cache (history.sqlite) from BigQuery: one read-only aggregate query of [start, end].

Usage (run by the orchestrator, never by the installed app):
    set DF_DATA_DIR=<sandbox folder holding an app.db copy with app_settings only>
    python -X utf8 scripts/le/load_history.py --start 2024-12-01 --end 2026-03-31 [--path <file>] [--dry-run]

DF_DATA_DIR is required and must not be the installation's data folder: the BigQuery settings and the history SQL are
read from that sandbox app.db (read only); nothing is written to any app.db. Prints the dry-run bytes, the load result,
the coverage and the monthly totals as JSON (ids, counts and sums only, no secret)."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
os.environ.setdefault("DF_DISABLE_SCHEDULER", "1")


def _refuse_live_data_dir() -> str | None:
    from app import paths
    env = os.environ.get("DF_DATA_DIR")
    if not env:
        return "DF_DATA_DIR is not set (a sandbox data folder is required)"
    d = Path(env).resolve()
    live = {paths.default_data_dir(), (paths.default_data_dir() / "data").resolve()}
    try:
        cfg_dir = paths.read_storage_config().get("data_dir")
    except Exception:  # noqa: BLE001 - unreadable bootstrap: the default locations are still refused
        cfg_dir = None
    if cfg_dir:
        live.add(Path(cfg_dir).resolve())
    if d in live:
        return f"DF_DATA_DIR points to the installation's data folder: {d}"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", required=True, type=date.fromisoformat)
    ap.add_argument("--end", required=True, type=date.fromisoformat)
    ap.add_argument("--path", default=None, help="history file (default <DF_HOLIDAY_DIR or DF_DATA_DIR\\le-tet>\\history.sqlite)")
    ap.add_argument("--dry-run", action="store_true", help="dry run only: bytes estimate, nothing read or written")
    ap.add_argument("--min-free-gb", type=float, default=37.0)
    a = ap.parse_args(argv)
    why = _refuse_live_data_dir()
    if why:
        print(json.dumps({"ok": False, "error": "REFUSED", "detail": why}))
        return 2
    from app.holiday import history
    from app.messages import AppError
    try:
        res = history.load_range(a.start, a.end, path=a.path, min_free_gb=a.min_free_gb, dry_run_only=a.dry_run,
                                 echo=lambda s: print(s, flush=True))
    except AppError as e:
        print(json.dumps({"ok": False, "error": e.code, "detail": e.detail, "params": e.params}, default=str))
        return 1
    out = {"ok": True, "result": res}
    if not a.dry_run:
        out["coverage"] = history.coverage(a.path)
        out["monthly_totals"] = history.monthly_totals(a.path)
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
