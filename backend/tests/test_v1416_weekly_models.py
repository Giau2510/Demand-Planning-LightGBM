"""1.4.16 lot A: GET /api/training/weekly-models (api/weekly_training_routes.py), read only.

Integration with fakes: TestClient on the isolated temporary database (conftest); trainings, job rows and published runs
are inserted by the tests, time is frozen through timeutil.set_now_override. No BigQuery, no training, no real data.
Covers: no scope / empty tables (every origin MISSING), weeks limits, a complete origin, missing / failed / running /
stale-running models, SUCCEEDED over a newer failed attempt, the source read from the job key (weekly, catch-up, manual,
CLI, unknown), the days that used the previous week's models (MODEL_PREV_WEEK of the published run, listed on the
origin of the day's own week, newest run of the day wins, model_version not needed), the other scope ignored, the route
writes nothing.
"""
from datetime import datetime, timedelta

import pytest

from app import db, timeutil
from app import settings_service as ss
from app.timeutil import VN_TZ

SCOPE = "BIGQUERY:proj-x.d.t"
MODELS = ["MOC", "V33_L112", "V36_two_stage"]
TODAY = "2026-11-25"                    # a Wednesday: the latest origin is Monday 2026-11-23


@pytest.fixture(autouse=True)
def _frozen():
    timeutil.set_now_override(lambda: datetime(2026, 11, 25, 10, 0, tzinfo=VN_TZ))
    yield


@pytest.fixture
def bq(client):
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")
    ss.update("bigquery", {"project_id": "proj-x", "dataset_id": "d", "source_table": "t"}, note="test")
    return client


def _iso(**delta) -> str:
    return (timeutil.now_utc() + timedelta(**delta)).isoformat(timespec="seconds")


def _job(key, job_type="CANDIDATE_TRAIN"):
    jid = db.new_id("JOB")
    with db.tx() as c:
        c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, created_at) VALUES (?,?,?,?,?,?)",
                  (jid, job_type, key, "SCHEDULE", "SUCCEEDED", timeutil.now_iso()))
    return jid


def _train(origin, model, status="SUCCEEDED", tid=None, job_id=None, scope=SCOPE, created=None, seconds=120.5, ram=850.0,
           as_of=None):
    tid = tid or db.new_id("CTR")
    created = created or _iso()
    with db.tx() as c:
        c.execute("INSERT INTO candidate_train_runs(id, scope_key, model, origin_date, data_as_of, status, train_seconds, "
                  "peak_ram_mb, job_id, created_at, finished_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (tid, scope, model, origin, as_of or "2026-11-22", status, seconds, ram, job_id, created,
                   None if status == "RUNNING" else created))
    return tid


def _full(origin, prefix, **kw) -> dict:
    return {m: _train(origin, m, tid=f"{prefix}-{m}", **kw) for m in MODELS}


def _run(day, model_version, flags=("MODEL_PREV_WEEK",), created=None, scope=SCOPE, cv="SEL2:abc"):
    import json
    rid = db.new_id("FRR")
    with db.tx() as c:
        c.execute("INSERT INTO forecast_refresh_runs(id, scope_key, forecast_date, data_as_of, status, trigger, "
                  "model_version, config_version, trial_mode, horizon, n_series, n_lightgbm, n_fallback, created_at, "
                  "detail_json) VALUES (?,?,?,?, 'PUBLISHED', 'SCHEDULE', ?,?,0,7,1,1,0,?,?)",
                  (rid, scope, day, day, model_version, cv, created or _iso(), json.dumps({"pipeline": "SEL2", "flags": list(flags)})))
    return rid


def _mv(a, b=None, c=None) -> str:
    """The model_version of a run: the training ids of the three candidates."""
    return f"SEL2 MOC={a} V33_L112={b or a} V36_two_stage={c or a}"


def _get(client, weeks=3):
    r = client.get(f"/api/training/weekly-models?weeks={weeks}")
    assert r.status_code == 200, r.text
    return r.json()


def _origin(j, day):
    return next(o for o in j["origins"] if o["origin"] == day)


def _model(o, name):
    return next(m for m in o["models"] if m["model"] == name)


def _count(table) -> int:
    with db.read() as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ------------------------------------------------------------------ no scope, empty, limits
def test_no_active_scope_gives_an_empty_list(client):
    j = _get(client)                                    # DEMO source without a batch: no scope
    assert j["scope"] is None and j["origins"] == [] and j["latest"] is None and j["data_as_of"] is None
    assert "NO_ACTIVE_SCOPE" in j["notes"] and j["today"] == TODAY and j["models"] == MODELS


def test_empty_tables_list_every_origin_as_missing_newest_first(bq):
    j = _get(bq, weeks=3)
    assert j["scope"]["scope_key"] == SCOPE and j["retrain_weekday"] == 1
    assert [o["origin"] for o in j["origins"]] == ["2026-11-23", "2026-11-16", "2026-11-09"]
    for o in j["origins"]:
        assert o["state"] == "MISSING" and o["complete"] is False and o["sources"] == []
        assert [m["model"] for m in o["models"]] == MODELS and all(m["status"] == "MISSING" for m in o["models"])
        assert o["days_using_prev_week"] == []
    assert j["latest"] == {"origin": "2026-11-23", "state": "MISSING", "complete": False} and j["data_as_of"] is None


def test_the_default_is_eight_weeks_and_the_limits_are_enforced(bq):
    assert len(bq.get("/api/training/weekly-models").json()["origins"]) == 8
    assert len(_get(bq, weeks=26)["origins"]) == 26 and len(_get(bq, weeks=1)["origins"]) == 1
    for w in (0, 27, -1):
        assert bq.get(f"/api/training/weekly-models?weeks={w}").status_code == 422


def test_the_origin_weekday_follows_the_setting(bq):
    ss.update("sel2_pipeline", {"retrain_weekday": 3}, note="test")        # Wednesday: today is an origin
    j = _get(bq, weeks=2)
    assert [o["origin"] for o in j["origins"]] == ["2026-11-25", "2026-11-18"] and j["retrain_weekday"] == 3


# ------------------------------------------------------------------ states
def test_a_complete_origin_gives_the_figures_of_each_model(bq):
    for m, (sec, ram) in zip(MODELS, ((100.0, 800.0), (200.0, 900.0), (300.0, 1000.0))):
        _train("2026-11-16", m, seconds=sec, ram=ram, as_of="2026-11-15")
    _train("2026-11-23", "MOC", as_of="2026-11-22")
    j = _get(bq)
    o = _origin(j, "2026-11-16")
    assert o["state"] == "COMPLETE" and o["complete"] is True
    assert [(m["status"], m["train_seconds"], m["peak_ram_mb"], m["data_as_of"]) for m in o["models"]] == [
        ("SUCCEEDED", 100.0, 800.0, "2026-11-15"), ("SUCCEEDED", 200.0, 900.0, "2026-11-15"),
        ("SUCCEEDED", 300.0, 1000.0, "2026-11-15")]
    assert all(m["finished_at"] and m["attempts"] == 1 for m in o["models"])
    assert j["data_as_of"] == "2026-11-22"                          # the newest training shown
    assert j["latest"]["state"] == "MISSING"                        # the newest origin has one model only


def test_missing_failed_and_running_models(bq):
    _train("2026-11-23", "MOC")
    _train("2026-11-23", "V33_L112")                                # V36 has no row: MISSING
    _train("2026-11-16", "MOC")
    _train("2026-11-16", "V33_L112", status="FAILED")
    _train("2026-11-16", "V36_two_stage", status="RUNNING")
    _full("2026-11-09", "C09")
    _train("2026-11-09", "MOC", status="FAILED", created=_iso(hours=1))   # a failed attempt AFTER the good one
    j = _get(bq)
    a, b, c = (_origin(j, d) for d in ("2026-11-23", "2026-11-16", "2026-11-09"))
    assert a["state"] == "MISSING" and _model(a, "V36_two_stage")["status"] == "MISSING" and _model(a, "V36_two_stage")["source"] is None
    assert b["state"] == "RUNNING" and [m["status"] for m in b["models"]] == ["SUCCEEDED", "FAILED", "RUNNING"]
    assert c["state"] == "COMPLETE" and _model(c, "MOC")["status"] == "SUCCEEDED" and _model(c, "MOC")["attempts"] == 2


def test_failed_without_running_is_failed_and_a_newer_running_attempt_wins_over_a_failed_one(bq):
    _train("2026-11-23", "MOC", status="FAILED")
    _train("2026-11-23", "V33_L112")
    _train("2026-11-16", "MOC", status="FAILED", created=_iso(hours=-2))
    _train("2026-11-16", "MOC", status="RUNNING", created=_iso(minutes=-5))
    j = _get(bq)
    assert _origin(j, "2026-11-23")["state"] == "FAILED"            # no model running, one failed (the third has no row)
    m = _model(_origin(j, "2026-11-16"), "MOC")
    assert m["status"] == "RUNNING" and m["possibly_stale"] is False and m["attempts"] == 2


def test_a_running_row_older_than_the_training_timeout_is_flagged_possibly_stale(bq):
    limit = ss.get("sel2_pipeline").train_timeout_seconds
    _train("2026-11-23", "MOC", status="RUNNING", created=_iso(seconds=-(limit + 3600)))
    assert _model(_origin(_get(bq), "2026-11-23"), "MOC")["possibly_stale"] is True


def test_another_scope_and_the_origins_outside_the_weeks_are_ignored(bq):
    _full("2026-11-23", "OTHER", scope="BIGQUERY:other.ds.tbl")
    _full("2026-10-05", "OLD")                                      # older than 3 weeks
    j = _get(bq, weeks=3)
    assert all(o["state"] == "MISSING" for o in j["origins"]) and j["data_as_of"] is None


# ------------------------------------------------------------------ source
def test_the_source_is_read_from_the_job_key(bq):
    weekly = _job("CANDIDATE_TRAIN:2026-11-23")
    catchup = _job("CANDIDATE_TRAIN:2026-11-16:CATCHUP")
    manual = _job("CANDIDATE_TRAIN:MANUAL:a1b2c3d4")
    odd = _job("SOMETHING:ELSE")
    other_type = _job("CANDIDATE_TRAIN:2026-11-09", job_type="FORECAST_EXPORT")
    _train("2026-11-23", "MOC", job_id=weekly)
    _train("2026-11-23", "V33_L112", job_id=manual)
    _train("2026-11-23", "V36_two_stage", job_id=None)                          # by hand on the command line
    _train("2026-11-16", "MOC", job_id=catchup)
    _train("2026-11-16", "V33_L112", job_id="JOB-GONE")                         # the job row is gone
    _train("2026-11-16", "V36_two_stage", job_id=odd)
    _train("2026-11-09", "MOC", job_id=other_type)
    j = _get(bq)
    a, b, c = (_origin(j, d) for d in ("2026-11-23", "2026-11-16", "2026-11-09"))
    assert [m["source"] for m in a["models"]] == ["SCHEDULE_WEEKLY", "MANUAL_UI", "CLI"]
    assert a["sources"] == ["CLI", "MANUAL_UI", "SCHEDULE_WEEKLY"]
    assert [m["source"] for m in b["models"]] == ["SCHEDULE_CATCHUP", "UNKNOWN", "UNKNOWN"]
    assert _model(c, "MOC")["source"] == "UNKNOWN" and _model(c, "V33_L112")["source"] is None


def test_the_catchup_retries_of_lot_g_are_catchup_sources(bq):
    retry2 = _job("CANDIDATE_TRAIN:2026-11-16:CATCHUP2")
    retry3 = _job("CANDIDATE_TRAIN:2026-11-16:CATCHUP3")
    odd = _job("CANDIDATE_TRAIN:2026-11-16:CATCHUP4")                          # not a key of the scheduler
    _train("2026-11-16", "MOC", job_id=retry2)
    _train("2026-11-16", "V33_L112", job_id=retry3)
    _train("2026-11-16", "V36_two_stage", job_id=odd)
    b = _origin(_get(bq), "2026-11-16")
    assert [m["source"] for m in b["models"]] == ["SCHEDULE_CATCHUP", "SCHEDULE_CATCHUP", "UNKNOWN"]


def test_a_retried_weekly_job_keeps_its_weekly_source(bq):
    jid = _job("CANDIDATE_TRAIN:2026-11-23")
    _train("2026-11-23", "MOC", status="FAILED", job_id=jid, created=_iso(hours=-3))
    _train("2026-11-23", "MOC", job_id=jid)
    m = _model(_origin(_get(bq), "2026-11-23"), "MOC")
    assert m["status"] == "SUCCEEDED" and m["source"] == "SCHEDULE_WEEKLY" and m["attempts"] == 2


# ------------------------------------------------------------------ MODEL_PREV_WEEK (FIX1 #4: the days of the origin's own week)
def test_days_that_used_the_previous_weeks_models(bq):
    """days_using_prev_week of origin O = the days O .. O + 6 whose published run carries MODEL_PREV_WEEK: the days on
    which O's models were not ready, so the week before was used (the row of the origin that is missing / late)."""
    _full("2026-11-16", "W16")
    _train("2026-11-23", "MOC")                                                  # 11-23 is not complete
    _run("2026-11-23", _mv("W16-MOC", "W23-V33_L112", "W23-V36_two_stage"))      # mixed: still the flag
    _run("2026-11-24", _mv("W16-MOC", "W16-V33_L112", "W16-V36_two_stage"))      # all previous week
    _run("2026-11-25", _mv("W16-MOC"), created=_iso(hours=-3))                   # the first run of the day used last week ...
    _run("2026-11-25", _mv("W23-MOC"), flags=(), created=_iso(hours=-1))         # ... the re-run after training did not: it is published
    _run("2026-11-17", _mv("W09-MOC"))                                           # 11-16's own week: its models were late
    _run("2026-11-22", _mv("W16-MOC"), flags=())                                 # a day without the flag
    _run("2026-11-21", _mv("W16-MOC"), cv="abc")                                 # not a SEL2 run
    _run("2026-11-20", _mv("W16-MOC"), scope="BIGQUERY:other.ds.tbl")            # another scope
    j = _get(bq)
    assert _origin(j, "2026-11-23")["days_using_prev_week"] == ["2026-11-23", "2026-11-24"]
    assert _origin(j, "2026-11-16")["days_using_prev_week"] == ["2026-11-17"]
    assert _origin(j, "2026-11-09")["days_using_prev_week"] == []
    assert "unattributed_prev_week_days" not in j and not any(n.startswith("PREV_WEEK") for n in j["notes"])


def test_the_days_do_not_depend_on_the_model_version_and_stay_in_the_origin_week(bq):
    _run("2026-11-24", None)                                                     # no model_version: the flag is enough
    _run("2026-11-22", _mv("GONE-1"))                                            # last day of 11-16's week (11-16 + 6)
    _run("2026-11-09", _mv("GONE-2"))                                            # first day of 11-09's week (the origin itself)
    j = _get(bq, weeks=3)
    assert _origin(j, "2026-11-23")["days_using_prev_week"] == ["2026-11-24"]
    assert _origin(j, "2026-11-16")["days_using_prev_week"] == ["2026-11-22"]
    assert _origin(j, "2026-11-09")["days_using_prev_week"] == ["2026-11-09"]


def test_a_day_before_the_oldest_origin_shown_is_not_listed(bq):
    _run("2026-11-08", _mv("W02-MOC"))                                           # week of 11-02, not shown with weeks=3
    j = _get(bq, weeks=3)
    assert all(o["days_using_prev_week"] == [] for o in j["origins"])
    assert _origin(_get(bq, weeks=4), "2026-11-02")["days_using_prev_week"] == ["2026-11-08"]


# ------------------------------------------------------------------ read only
def test_the_route_writes_nothing(bq):
    _full("2026-11-16", "W16")
    _run("2026-11-24", _mv("W16-MOC"))
    tables = ("candidate_train_runs", "job_runs", "forecast_refresh_runs", "audit_log", "settings_history", "sync_state")
    before = {t: _count(t) for t in tables}
    _get(bq)
    _get(bq, weeks=26)
    assert {t: _count(t) for t in tables} == before
    assert bq.post("/api/training/weekly-models").status_code in (404, 405)
