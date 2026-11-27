"""1.4.16 lot J: the maximum age of the LightGBM models a SEL2 day may use is a setting (sel2_pipeline.model_max_age_days,
default 7 = the 1.4.0 - 1.4.15 rule: this week's origin, else the week before with MODEL_PREV_WEEK, else SEL2_NO_MODEL),
and GET /api/model-age-status (api/model_age_routes.py, read only) tells the card which models today's run can use.

Unit + integration with fakes: isolated temporary database (conftest), trainings inserted by the tests, time frozen
through timeutil.set_now_override; candidates_for_day runs with a fake Inputs object and fake load_train / lgbm.forecast /
simple / write_day (no model file, no training, no BigQuery, no real data).
"""
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app import db, timeutil
from app import settings_registry as reg
from app import settings_service as ss
from app.api import model_age_routes as mar
from app.timeutil import VN_TZ

MODELS = ["MOC", "V33_L112", "V36_two_stage"]
TODAY = date(2026, 11, 25)                      # a Wednesday: today's origin is Monday 2026-11-23 (retrain_weekday 1)
ORIGIN = date(2026, 11, 23)
PREV = ORIGIN - timedelta(days=7)               # 2026-11-16
OLD2 = ORIGIN - timedelta(days=14)              # 2026-11-09: two weeks before
SCOPE = "BIGQUERY:proj-x.d.t"


@pytest.fixture(autouse=True)
def _frozen():
    timeutil.set_now_override(lambda: datetime(2026, 11, 25, 10, 0, tzinfo=VN_TZ))
    yield


@pytest.fixture
def bq(client, sel2_on):
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")
    ss.update("bigquery", {"project_id": "proj-x", "dataset_id": "d", "source_table": "t"}, note="test")
    from app.data.demand import resolve_scope
    return client, resolve_scope()["scope_key"]


def _train(origin: date, model: str, status="SUCCEEDED", scope=SCOPE, tid=None) -> str:
    tid = tid or db.new_id("CTR")
    now = timeutil.now_iso()
    with db.tx() as c:
        c.execute("INSERT INTO candidate_train_runs(id, scope_key, model, origin_date, data_as_of, status, created_at, "
                  "finished_at) VALUES (?,?,?,?,?,?,?,?)",
                  (tid, scope, model, origin.isoformat(), (origin - timedelta(days=1)).isoformat(), status, now, now))
    return tid


def _week(origin: date, prefix: str, scope=SCOPE, models=MODELS) -> dict:
    return {m: _train(origin, m, scope=scope, tid=f"{prefix}-{m}") for m in models}


def _max_age(days: int) -> None:
    ss.update("sel2_pipeline", {"model_max_age_days": days}, note="tests")


# ------------------------------------------------------------------ the setting
def test_default_is_the_old_rule():
    from app.ml.sel2 import pipeline
    assert pipeline.MODEL_MAX_AGE_DAYS == 7 == mar.MODEL_MAX_AGE_DAYS
    assert ss.Sel2PipelineSettings().model_max_age_days == 7 and ss.get("sel2_pipeline").model_max_age_days == 7
    assert pipeline.model_max_age_days() == 7
    assert pipeline.usable_origins(ORIGIN) == [ORIGIN, PREV]          # 1.4.15: origin, then origin - 7 only
    assert pipeline.FLAG_MODEL_PREV_WEEK == mar.FLAG_PREV_WEEK == "MODEL_PREV_WEEK"


@pytest.mark.parametrize("days", [7, 14, 21, 28])
def test_route_and_pipeline_give_the_same_origins(days):
    from app.ml.sel2 import pipeline
    assert mar._origins(ORIGIN, days) == pipeline.usable_origins(ORIGIN, days)
    assert pipeline.usable_origins(ORIGIN, days)[-1] == ORIGIN - timedelta(days=days)


@pytest.mark.parametrize("bad", [0, 6, 10, 29, 35])
def test_out_of_range_or_not_whole_weeks_is_refused(bad):
    with pytest.raises(ValueError):
        _max_age(bad)
    assert ss.get("sel2_pipeline").model_max_age_days == 7


def test_registry_entry_is_high_with_texts():
    e = reg.entry("sel2_pipeline", "model_max_age_days")
    assert e is not None and e.risk == "HIGH" and reg.editable(e) and reg.exportable(e)
    assert "MODEL_PREV_WEEK" in e.desc_vi and "MODEL_PREV_WEEK" in e.desc_en
    assert "SEL2_NO_MODEL" in e.desc_vi and "SEL2_NO_MODEL" in e.desc_en
    assert reg.constraints("sel2_pipeline", "model_max_age_days") == {"type": "int", "ge": 7, "le": 28, "multiple_of": 7}
    assert reg.classification()["sel2_pipeline"]["model_max_age_days"] == "REGISTRY"


def test_spike_timeout_texts_say_a_stopped_run_changes_nothing():
    e = reg.entry("sel2_pipeline", "spike_timeout_seconds")
    assert "KHÔNG đổi bộ cờ đang lưu" in e.desc_vi and "does NOT change the stored flag set" in e.desc_en
    assert "SPIKE_FLAGS_STALE" in e.desc_en and "SPIKE_FLAGS_PARTIAL" in e.desc_en and "SPIKE_FLAGS_PARTIAL" in e.desc_vi
    assert "hệ thống hiện không báo" not in e.desc_vi and "does not report this" not in e.desc_en


# ------------------------------------------------------------------ selection (pipeline.find_train)
def _find(model="MOC", max_age=None):
    from app.ml.sel2 import pipeline
    with db.read() as c:
        return pipeline.find_train(c, SCOPE, model, ORIGIN, max_age)


def test_default_this_week_present_is_used_without_flag():
    _week(PREV, "P")
    ids = _week(ORIGIN, "T")
    run, fl = _find()
    assert run["id"] == ids["MOC"] and fl == []


def test_default_only_last_week_is_used_with_model_prev_week():
    ids = _week(PREV, "P")
    _train(ORIGIN, "MOC", status="FAILED")                 # a failed training of this week is never used
    _train(ORIGIN, "MOC", status="RUNNING")
    run, fl = _find()
    assert run["id"] == ids["MOC"] and fl == ["MODEL_PREV_WEEK"]


def test_default_none_gives_the_origins_tried():
    _week(ORIGIN, "OTHER", scope="BIGQUERY:other.d.t")     # another scope is never used
    run, tried = _find()
    assert run is None and tried == [ORIGIN, PREV]


def test_default_refuses_a_model_two_weeks_old():
    _week(OLD2, "O")
    run, tried = _find()
    assert run is None and tried == [ORIGIN, PREV]


def test_raised_setting_uses_a_two_week_old_model_with_model_prev_week():
    ids = _week(OLD2, "O")
    _max_age(14)
    run, fl = _find()
    assert run["id"] == ids["MOC"] and fl == ["MODEL_PREV_WEEK"]
    prev = _week(PREV, "P")                                 # a newer usable one wins
    run, fl = _find()
    assert run["id"] == prev["MOC"] and fl == ["MODEL_PREV_WEEK"]


# ------------------------------------------------------------------ candidates_for_day with fakes
class _Inputs:
    """The attributes candidates_for_day reads (one series, 10 days)."""
    frame = pd.DataFrame()
    daily = np.zeros((1, 10))
    oh = np.ones((1, 10))

    def scope_keys(self, d):
        return pd.DataFrame({"sku_code": ["S1"], "fc_code": ["F1"]})

    def scope_mask(self, d):
        return np.array([True])

    def g(self, d):
        return 10


@pytest.fixture
def day(sel2_on, monkeypatch):
    """candidates_for_day(TODAY) with fakes; returns the (train_ids, flags) given to store.write_day."""
    from app.ml.sel2 import lgbm, pipeline, simple, store
    H = simple.HORIZONS
    seen = {}
    monkeypatch.setattr(store, "load_train", lambda run: ({}, {}))
    monkeypatch.setattr(lgbm, "forecast", lambda frame, d, keys, models, spec, trained:
                        {"keys": keys, "value": np.zeros((len(keys), H))})
    monkeypatch.setattr(simple, "open_mask", lambda oh: oh > 0)
    monkeypatch.setattr(simple, "tsb", lambda daily, *a, **k: np.zeros(len(daily)))
    monkeypatch.setattr(simple, "dow4", lambda daily, *a, **k: np.zeros((len(daily), H)))
    monkeypatch.setattr(simple, "avg7", lambda daily, *a, **k: np.zeros(len(daily)))

    def write_day(scope_key, d, data_as_of, cands, train_ids, flags, job_id=None, detail=None):
        seen.update(train_ids=dict(train_ids), flags={k: list(v) for k, v in flags.items()}, detail=detail)
        return 1
    monkeypatch.setattr(store, "write_day", write_day)

    def run():
        out = pipeline.candidates_for_day(TODAY, inputs=_Inputs(), scope_key=SCOPE, force=True)
        return out, seen
    return run


LGBM_NAMES = {"MOC": "MOC", "V33_L112": "V33_L112", "V36_two_stage": "V36_two_stage@0.6"}


def test_day_this_week_models_no_flag(day):
    _week(PREV, "P")
    ids = _week(ORIGIN, "T")
    out, seen = day()
    assert out["status"] == "STORED" and "MODEL_PREV_WEEK" not in out["flags"]
    assert {LGBM_NAMES[m]: ids[m] for m in MODELS} == {k: seen["train_ids"][k] for k in LGBM_NAMES.values()}


def test_day_only_last_week_flags_model_prev_week(day):
    ids = _week(PREV, "P")
    out, seen = day()
    assert out["flags"] == ["MODEL_PREV_WEEK"]
    for m in MODELS:
        assert seen["train_ids"][LGBM_NAMES[m]] == ids[m]
        assert seen["flags"][LGBM_NAMES[m]] == ["MODEL_PREV_WEEK"]
        assert seen["detail"][LGBM_NAMES[m]]["origin"] == PREV.isoformat()
    assert all(seen["flags"][k] == [] for k in ("TSB", "DOW4", "AVG7"))


def test_day_mixed_weeks_flags_only_the_older_models(day):
    _week(PREV, "P")
    _train(ORIGIN, "MOC", tid="T-MOC")
    out, seen = day()
    assert seen["flags"]["MOC"] == [] and seen["train_ids"]["MOC"] == "T-MOC"
    assert seen["flags"]["V33_L112"] == ["MODEL_PREV_WEEK"] and seen["train_ids"]["V33_L112"] == "P-V33_L112"


def test_day_none_raises_sel2_no_model_with_the_old_detail(day):
    from app.ml.sel2.errors import Sel2Error
    with pytest.raises(Sel2Error) as e:
        day()
    assert e.value.code == "SEL2_NO_MODEL"
    assert str(e.value.detail) == "MOC: no training of origin 2026-11-23 nor 2026-11-16"      # = the 1.4.15 text


def test_day_two_weeks_old_refused_by_default_used_when_raised(day):
    from app.ml.sel2.errors import Sel2Error
    ids = _week(OLD2, "O")
    with pytest.raises(Sel2Error) as e:
        day()
    assert e.value.code == "SEL2_NO_MODEL"
    _max_age(14)
    out, seen = day()
    assert out["flags"] == ["MODEL_PREV_WEEK"]
    assert all(seen["train_ids"][LGBM_NAMES[m]] == ids[m] for m in MODELS)
    assert all(seen["flags"][LGBM_NAMES[m]] == ["MODEL_PREV_WEEK"] for m in MODELS)


# ------------------------------------------------------------------ GET /api/model-age-status
def _status(client) -> dict:
    r = client.get("/api/model-age-status")
    assert r.status_code == 200, r.text
    return r.json()


def test_status_both_present_is_ok(bq):
    client, sk = bq
    _week(PREV, "P", scope=sk)
    _week(ORIGIN, "T", scope=sk)
    j = _status(client)
    assert j["applicable"] and j["status"] == "OK" and j["origin"] == "2026-11-23" and j["today"] == "2026-11-25"
    assert j["max_age_days"] == 7 and j["usable_origins"] == ["2026-11-23", "2026-11-16"]
    assert [m["model"] for m in j["models"]] == MODELS
    assert all(m["this_week"] and m["flag"] is None and m["age_days"] == 0 for m in j["models"])
    assert j["missing_models"] == []


def test_status_only_this_week_missing_is_prev_week(bq):
    client, sk = bq
    _week(PREV, "P", scope=sk)
    _train(ORIGIN, "MOC", scope=sk)
    _train(ORIGIN, "V33_L112", status="FAILED", scope=sk)
    j = _status(client)
    assert j["status"] == "PREV_WEEK" and j["missing_models"] == []
    by = {m["model"]: m for m in j["models"]}
    assert by["MOC"]["this_week"] and by["MOC"]["flag"] is None
    assert by["V33_L112"]["used_origin"] == "2026-11-16" and by["V33_L112"]["flag"] == "MODEL_PREV_WEEK"
    assert by["V33_L112"]["age_days"] == 7 and j["oldest_used_origin"] == "2026-11-16"


def test_status_both_missing_is_no_model(bq):
    client, sk = bq
    _week(OLD2, "O", scope=sk)                              # too old with the default
    _week(ORIGIN, "X", scope="BIGQUERY:other.d.t")          # another scope
    j = _status(client)
    assert j["status"] == "NO_MODEL" and j["missing_models"] == MODELS
    assert all(m["used_origin"] is None and m["flag"] is None for m in j["models"])
    _max_age(14)                                            # raised: the two-week-old models are usable
    j = _status(client)
    assert j["status"] == "PREV_WEEK" and j["max_age_days"] == 14 and j["oldest_allowed"] == "2026-11-09"
    assert all(m["used_origin"] == "2026-11-09" and m["age_days"] == 14 and m["flag"] == "MODEL_PREV_WEEK"
               for m in j["models"])


def test_status_one_model_missing_everywhere_is_no_model(bq):
    client, sk = bq
    _week(ORIGIN, "T", scope=sk, models=["MOC", "V33_L112"])
    j = _status(client)
    assert j["status"] == "NO_MODEL" and j["missing_models"] == ["V36_two_stage"]


def test_status_without_sel2_is_not_applicable(client):
    j = _status(client)                                     # conftest: sel2_pipeline.enabled = False
    assert j == {"applicable": False, "status": "NOT_APPLICABLE", "reason": "SEL2_OFF", "today": "2026-11-25",
                 "models": []}


def test_status_without_scope_is_not_applicable(client, sel2_on):
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")       # no table configured
    j = _status(client)
    assert j["status"] == "NOT_APPLICABLE" and j["reason"] == "NO_SCOPE" and j["detail"] == "BQ_NOT_CONFIGURED"


def test_status_non_bigquery_scope_is_not_applicable(client, sel2_on, monkeypatch):
    monkeypatch.setattr(mar, "resolve_scope", lambda c: {"scope_key": "DEMO-1", "data_source": "DEMO", "label": "demo"})
    j = _status(client)
    assert j["status"] == "NOT_APPLICABLE" and j["reason"] == "NOT_BIGQUERY" and j["source"] == "DEMO"


def test_status_writes_nothing(bq):
    client, sk = bq
    _week(PREV, "P", scope=sk)

    def dump():
        with db.read() as c:
            return "\n".join(c.iterdump())
    before = dump()
    for _ in range(2):
        _status(client)
    assert dump() == before
