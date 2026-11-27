"""1.4.16 lot A: the weekly model table and the heavy-work card (both read only: nothing here writes).

GET /api/training/weekly-models?weeks=8   (weeks 1..26)  per weekly origin (the sel2_pipeline.retrain_weekday day, the
    `weeks` latest up to today, Vietnam time; an origin with no training row is listed as MISSING) and per candidate of
    ml.sel2.jobs.TRAIN_MODELS: status SUCCEEDED / FAILED / RUNNING / MISSING (SUCCEEDED wins over a newer attempt: the
    day's run reads the SUCCEEDED training), finished_at, train_seconds, peak_ram_mb, data_as_of, attempts and the source
    read from the job row that started it (candidate_train_runs.job_id -> job_runs.idempotency_key):
      CANDIDATE_TRAIN:<day>            SCHEDULE_WEEKLY
      CANDIDATE_TRAIN:<day>:CATCHUP    SCHEDULE_CATCHUP (also :CATCHUP2 / :CATCHUP3, 1.4.16 lot G)
      CANDIDATE_TRAIN:MANUAL:<id>      MANUAL_UI
      no job id                        CLI (`app.cli sel2-train` by hand)
      anything else / the row is gone  UNKNOWN
    Per origin: `state` COMPLETE (every model SUCCEEDED) / RUNNING / FAILED / MISSING, `complete`, and
    `days_using_prev_week`: the forecast days of the origin's own week (origin .. origin + 6, up to today) whose latest
    published SEL2 run carries the flag MODEL_PREV_WEEK, i.e. the days on which this origin's models were not ready yet
    so the previous week's models were used (a day re-run after the training without the flag is not counted).
    Without an active scope: `scope` null and no origins.
    `data_as_of` = the last demand day used by the newest SUCCEEDED training shown.
GET /api/heavy-work   the data of the card "Viec nang" (api/heavy_guard.heavy_state): heavy job rows under way, what
    today's CANDIDATE_TRAIN / FORECAST_REFRESH wait for (the scheduler's own conditions, read only), free RAM / commit with
    the thresholds, the production window, the operations lock files and the "no login" banner."""
from __future__ import annotations

import re
from datetime import date, timedelta

from fastapi import APIRouter, Query

from .. import db
from .. import settings_service as ss
from ..data.demand import resolve_scope
from ..messages import AppError
from ..ml.sel2.jobs import TRAIN_MODELS, run_flags
from ..timeutil import now_utc, parse_iso, today_vn
from . import heavy_guard

router = APIRouter(prefix="/api")

DEFAULT_WEEKS = 8
MAX_WEEKS = 26
FLAG_PREV_WEEK = "MODEL_PREV_WEEK"          # = ml/sel2/pipeline.FLAG_MODEL_PREV_WEEK (not imported: heavy modules)
STALE_MARGIN_S = 600                        # a RUNNING row older than train_timeout_seconds + this: possibly_stale
_WEEKLY_KEY = re.compile(r"^CANDIDATE_TRAIN:\d{4}-\d{2}-\d{2}$")
_CATCHUP_SUFFIXES = ("CATCHUP", "CATCHUP2", "CATCHUP3")    # = jobs/scheduler.catchup_keys (lot G)


def _source(job_id, job: dict | None) -> str:
    if not job_id:
        return "CLI"
    if job is None or job["job_type"] != "CANDIDATE_TRAIN":
        return "UNKNOWN"
    key = job["idempotency_key"] or ""
    if key.startswith("CANDIDATE_TRAIN:MANUAL:"):
        return "MANUAL_UI"
    base, _sep, suffix = key.rpartition(":")
    if suffix in _CATCHUP_SUFFIXES and _WEEKLY_KEY.match(base):    # 1.4.16 lot G: CATCHUP2 / CATCHUP3 as well
        return "SCHEDULE_CATCHUP"
    return "SCHEDULE_WEEKLY" if _WEEKLY_KEY.match(key) else "UNKNOWN"


def _jobs_by_id(c, ids: set) -> dict:
    out: dict = {}
    ids = sorted(ids)
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        for r in db.rows(c, f"SELECT id, job_type, idempotency_key FROM job_runs WHERE id IN ({','.join('?' * len(chunk))})",
                         chunk):
            out[r["id"]] = r
    return out


def _model_item(model: str, rows: list[dict], jobs: dict, stale_after_s: int) -> dict:
    """rows: the attempts of one model at one origin, newest first."""
    if not rows:
        return {"model": model, "status": "MISSING", "finished_at": None, "train_seconds": None, "peak_ram_mb": None,
                "data_as_of": None, "source": None, "job_id": None, "attempts": 0, "possibly_stale": False,
                "created_at": None}
    r = next((x for x in rows if x["status"] == "SUCCEEDED"), rows[0])
    stale = False
    if r["status"] == "RUNNING":
        try:
            stale = (now_utc() - parse_iso(r["created_at"])).total_seconds() > stale_after_s
        except (TypeError, ValueError):
            stale = False
    return {"model": model, "status": r["status"], "finished_at": r["finished_at"], "train_seconds": r["train_seconds"],
            "peak_ram_mb": r["peak_ram_mb"], "data_as_of": r["data_as_of"],
            "source": _source(r["job_id"], jobs.get(r["job_id"])), "job_id": r["job_id"], "attempts": len(rows),
            "possibly_stale": stale, "created_at": r["created_at"]}


def _state(models: list[dict]) -> str:
    st = [m["status"] for m in models]
    if all(s == "SUCCEEDED" for s in st):
        return "COMPLETE"
    return "RUNNING" if "RUNNING" in st else "FAILED" if "FAILED" in st else "MISSING"


def _prev_week_days(c, scope_key: str, first_day: date, last_day: date) -> set[str]:
    """The days first_day .. last_day whose latest published SEL2 run carries MODEL_PREV_WEEK (see the module doc)."""
    runs = db.rows(c, "SELECT forecast_date, CASE WHEN detail_json LIKE '%MODEL_PREV_WEEK%' THEN detail_json END AS dj "
                      "FROM forecast_refresh_runs WHERE scope_key=? AND config_version LIKE 'SEL2:%' AND forecast_date>=? "
                      "AND forecast_date<=? ORDER BY forecast_date, created_at DESC, rowid DESC",
                   (scope_key, first_day.isoformat(), last_day.isoformat()))
    out: set = set()
    seen: set = set()
    for r in runs:
        if r["forecast_date"] in seen:
            continue
        seen.add(r["forecast_date"])                  # the newest run of the day is the published one
        if FLAG_PREV_WEEK in run_flags({"detail_json": r["dj"]}):
            out.add(r["forecast_date"])
    return out


@router.get("/training/weekly-models")
def weekly_models(weeks: int = Query(DEFAULT_WEEKS, ge=1, le=MAX_WEEKS)):
    today = today_vn()
    with db.read() as c:
        s = ss.get("sel2_pipeline", c)
        base = {"today": today.isoformat(), "weeks": weeks, "retrain_weekday": s.retrain_weekday,
                "models": list(TRAIN_MODELS), "sel2_enabled": bool(s.enabled)}
        notes = [] if s.enabled else ["SEL2_PIPELINE_OFF"]
        try:
            scope = resolve_scope(c)
        except AppError:
            return {**base, "scope": None, "data_as_of": None, "latest": None, "origins": [],
                    "notes": [*notes, "NO_ACTIVE_SCOPE"]}
        sk = scope["scope_key"]
        latest = today - timedelta(days=(today.isoweekday() - s.retrain_weekday) % 7)
        origins = [latest - timedelta(days=7 * i) for i in range(weeks)]          # newest first
        oldest = origins[-1]
        trains = db.rows(c, "SELECT id, model, origin_date, data_as_of, status, train_seconds, peak_ram_mb, job_id, "
                            "created_at, finished_at FROM candidate_train_runs WHERE scope_key=? AND origin_date>=? AND "
                            "origin_date<=? ORDER BY created_at DESC, rowid DESC",
                         (sk, oldest.isoformat(), latest.isoformat()))
        by_key: dict = {}
        for r in trains:
            by_key.setdefault((r["origin_date"], r["model"]), []).append(r)
        shown = {o.isoformat() for o in origins}
        jobs = _jobs_by_id(c, {r["job_id"] for r in trains if r["job_id"] and r["origin_date"] in shown})
        stale_after = int(s.train_timeout_seconds) + STALE_MARGIN_S
        used = _prev_week_days(c, sk, oldest, today)
    out = []
    for o in origins:
        models = [_model_item(m, by_key.get((o.isoformat(), m), []), jobs, stale_after) for m in TRAIN_MODELS]
        out.append({"origin": o.isoformat(), "state": _state(models), "complete": all(m["status"] == "SUCCEEDED" for m in models),
                    "models": models, "sources": sorted({m["source"] for m in models if m["source"]}),
                    "days_using_prev_week": sorted(d for d in used if o <= date.fromisoformat(d) <= o + timedelta(days=6))})
    done = [m["data_as_of"] for x in out for m in x["models"] if m["status"] == "SUCCEEDED" and m["data_as_of"]]
    return {**base, "scope": {"scope_key": sk, "data_source": scope["data_source"], "label": scope["label"]},
            "data_as_of": max(done) if done else None,
            "latest": {"origin": out[0]["origin"], "state": out[0]["state"], "complete": out[0]["complete"]},
            "origins": out, "notes": notes}


@router.get("/heavy-work")
def heavy_work():
    with db.read() as c:
        return heavy_guard.heavy_state(c)
