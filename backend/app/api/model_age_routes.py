"""1.4.16 lot J: which LightGBM models today's SEL2 forecast can use (READ ONLY: nothing here writes, starts a job or
calls BigQuery).

GET /api/model-age-status
  Why: the day's SEL2 run (ml/sel2/pipeline.candidates_for_day) uses, per LightGBM candidate, the SUCCEEDED training of
  the day's own origin (the latest retraining weekday on or before the day), else of an older origin at most
  sel2_pipeline.model_max_age_days before it (default 7 = last week's, flag MODEL_PREV_WEEK); with none the run fails
  with SEL2_NO_MODEL. The card "Mo hinh hoc theo tuan" shows a warning BEFORE that happens.

  Not applicable ({"applicable": false, "status": "NOT_APPLICABLE", "reason": ...}): SEL2_OFF (sel2_pipeline.enabled
  false), NO_SCOPE (no active data scope), NOT_BIGQUERY (the day's SEL2 run is NOT_APPLICABLE_FOR_SOURCE outside a
  BIGQUERY scope, ml/sel2/jobs.py).
  Otherwise, for TODAY (Vietnam day), one item per model of TRAIN_MODELS: this_week (a SUCCEEDED training of today's
  origin), used_origin (the origin the run would take, None = none usable), age_days (origin - used_origin), flag
  (MODEL_PREV_WEEK when used_origin is older than the origin). status:
    OK         every model has this week's training
    PREV_WEEK  info: a model lacks this week's training, an older usable one exists (forecast flagged MODEL_PREV_WEEK)
    NO_MODEL   warning: a model has no usable training (this week's and the older ones allowed are all missing): the
               day's run fails / will fail with SEL2_NO_MODEL until a training finishes

The origin rule is the one of pipeline.usable_origins / find_train, repeated here so this route does not load the heavy
modules (numpy, pandas, LightGBM); tests/test_v1416_model_age.py checks that both give the same origins."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter

from .. import db
from .. import settings_service as ss
from ..data.demand import resolve_scope
from ..messages import AppError
from ..ml.sel2.jobs import TRAIN_MODELS
from ..timeutil import today_vn

router = APIRouter(prefix="/api")

MODEL_MAX_AGE_DAYS = 7          # = ml/sel2/pipeline.MODEL_MAX_AGE_DAYS (not imported: heavy modules)
FLAG_PREV_WEEK = "MODEL_PREV_WEEK"


def _origins(origin: date, max_age_days: int) -> list[date]:
    """= pipeline.usable_origins: origin, origin - 7, ... down to max_age_days before origin (whole weeks)."""
    return [origin - timedelta(days=7 * k) for k in range(int(max_age_days) // 7 + 1)]


def _not_applicable(today: date, reason: str, **extra) -> dict:
    return {"applicable": False, "status": "NOT_APPLICABLE", "reason": reason, "today": str(today), "models": [],
            **extra}


@router.get("/model-age-status")
def model_age_status():
    """Read only: the training each LightGBM candidate of today's SEL2 run would use (see the module docstring)."""
    today = today_vn()
    with db.read() as c:
        c.execute("PRAGMA query_only=ON")
        s = ss.get("sel2_pipeline", c)
        if not s.enabled:
            return _not_applicable(today, "SEL2_OFF")
        try:
            scope = resolve_scope(c)
        except AppError as e:
            return _not_applicable(today, "NO_SCOPE", detail=e.code)
        if scope["data_source"] != "BIGQUERY":
            return _not_applicable(today, "NOT_BIGQUERY", source=scope["data_source"])
        sk = scope["scope_key"]
        max_age = int(ss.tunable("sel2_pipeline", "model_max_age_days", MODEL_MAX_AGE_DAYS, c))
        origin = today - timedelta(days=(today.isoweekday() - s.retrain_weekday) % 7)
        origins = _origins(origin, max_age)
        done = {(r["model"], r["origin_date"]) for r in db.rows(
            c, "SELECT DISTINCT model, origin_date FROM candidate_train_runs WHERE scope_key=? AND status='SUCCEEDED' "
               "AND origin_date>=? AND origin_date<=?", (sk, origins[-1].isoformat(), origin.isoformat()))}
    models = []
    for m in TRAIN_MODELS:
        used = next((o for o in origins if (m, o.isoformat()) in done), None)
        models.append({"model": m, "this_week": used == origin, "used_origin": used.isoformat() if used else None,
                       "age_days": (origin - used).days if used else None,
                       "flag": FLAG_PREV_WEEK if used is not None and used != origin else None})
    missing = [x["model"] for x in models if x["used_origin"] is None]
    status = "NO_MODEL" if missing else ("OK" if all(x["this_week"] for x in models) else "PREV_WEEK")
    used_all = [x["used_origin"] for x in models if x["used_origin"]]
    return {"applicable": True, "status": status, "today": str(today),
            "scope": {"scope_key": sk, "label": scope["label"]}, "retrain_weekday": s.retrain_weekday,
            "origin": origin.isoformat(), "max_age_days": max_age, "oldest_allowed": origins[-1].isoformat(),
            "usable_origins": [o.isoformat() for o in origins], "models": models, "missing_models": missing,
            "oldest_used_origin": min(used_all) if used_all else None}
