"""1.4.16 (lot D): time limits / thresholds that were constants of their modules are settings (sel2_pipeline,
schedule), read through settings_service.tunable(): the module constant while the setting keeps its default.

Unit + integration with fakes (isolated temporary database, fake resource probe, fake child runner; no real data, no
network). Covers: every default = the old constant; a changed setting -> the reader returns it; settings stored by
1.4.15 (keys missing) still read with the defaults; out of range -> refused (model and /api/settings-advanced);
runner.job_timeout and the scheduler's SPIKE_LINES wait use the new value; the registry has every key at HIGH.
"""
import json
from datetime import datetime, timedelta

import pytest

from app import db
from app import settings_registry as reg
from app import settings_service as ss
from app import spike_lines, timeutil
from app.api import held_lines_routes as hl
from app.api import open_hours_routes as oh
from app.api import sync_rollback_routes as sr
from app.jobs import resources, runner, scheduler
from app.timeutil import VN_TZ, now_utc

TODAY = "2026-11-22"
HIGH = f"DOI-CAI-DAT-AN-{TODAY}"
REASON = "chu du an duyet doi cai dat"

# (section, key) -> (old constant, a valid other value, a value out of range)
SEL2_KEYS = {
    "spike_timeout_seconds": (2700, 3600, 299),
    "spike_first_run_timeout_seconds": (7200, 9000, 599),
    "spike_wait_max_minutes": (45, 60, 4),
    "min_commit_mb": (3072, 4096, 511),
    "day_min_commit_mb": (1500, 2000, 255),
    "job_margin_seconds": (120, 300, 29),
    "model_max_age_days": (7, 14, 6),                  # 1.4.16 lot J
}
SCHED_KEYS = {
    "ops_min_free_ram_mb": (3072, 4096, 511),
    "ops_min_free_commit_mb": (5120, 6144, 511),
    "ops_held_max_lines": (450, 900, 0),
    "ops_held_max_units": (6000.0, 12000.0, 0),
    "ops_held_daily_max_releases": (3, 5, 0),
    "ops_held_daily_max_lines": (1350, 2700, 0),
    "ops_open_hours_max_days": (60, 90, 366),
    "ops_rollback_max_entries": (20000, 50000, 99),
}
ALL = [("sel2_pipeline", k, *v) for k, v in SEL2_KEYS.items()] + [("schedule", k, *v) for k, v in SCHED_KEYS.items()]


@pytest.fixture(autouse=True)
def _frozen_day():
    timeutil.set_now_override(lambda: datetime(2026, 11, 22, 12, 0, tzinfo=VN_TZ))
    yield


def _store_as_1415(section: str, keys) -> None:
    """The section as 1.4.15 stored it: the 1.4.16 keys are not in the JSON."""
    d = ss.get(section).model_dump(mode="json")
    for k in keys:
        d.pop(k)
    with db.tx() as c:
        c.execute("INSERT INTO app_settings(section, value_json, updated_at) VALUES (?,?,?) ON CONFLICT(section) DO "
                  "UPDATE SET value_json=excluded.value_json", (section, json.dumps(d), timeutil.now_iso()))


def _readers() -> dict:
    """(section, key) -> the value the code uses now (the reader of each old constant)."""
    from app.ml.sel2 import pipeline
    return {
        ("sel2_pipeline", "spike_timeout_seconds"): spike_lines.timeout_s(),
        ("sel2_pipeline", "spike_first_run_timeout_seconds"): spike_lines.timeout_full_s(),
        ("sel2_pipeline", "spike_wait_max_minutes"): spike_lines.wait_max() / timedelta(minutes=1),
        ("sel2_pipeline", "min_commit_mb"): pipeline.min_commit_mb(),
        ("sel2_pipeline", "day_min_commit_mb"): pipeline.day_min_commit_mb(),
        ("sel2_pipeline", "job_margin_seconds"): runner.train_margin(),
        ("sel2_pipeline", "model_max_age_days"): pipeline.model_max_age_days(),
        ("schedule", "ops_held_max_lines"): hl._limits()["max_lines"],
        ("schedule", "ops_held_max_units"): hl._limits()["max_units"],
        ("schedule", "ops_held_daily_max_releases"): hl._daily_max()[0],
        ("schedule", "ops_held_daily_max_lines"): hl._daily_max()[1],
        ("schedule", "ops_open_hours_max_days"): oh._max_days(),
        ("schedule", "ops_rollback_max_entries"): sr._max_entries(),
    }


# ------------------------------------------------------------------ defaults = the 1.4.15 constants
def test_defaults_are_the_old_constants():
    from app.ml.sel2 import jobs as sel2_jobs
    from app.ml.sel2 import pipeline
    assert spike_lines.TIMEOUT_S == 2700 and spike_lines.TIMEOUT_FULL_S == 7200
    assert spike_lines.WAIT_MAX == timedelta(minutes=45) and spike_lines.MIN_COMMIT_MB == 3072
    assert pipeline.MIN_COMMIT_MB == 3072 and pipeline.DAY_MIN_COMMIT_MB == 1500
    assert pipeline.MODEL_MAX_AGE_DAYS == 7
    assert sel2_jobs.OVERLAP_MIN_COMMIT_MB == 3072 and runner.SEL2_TRAIN_MARGIN == 120
    assert hl.MAX_LINES == 450 and hl.MAX_UNITS == 6000.0
    assert hl.DAILY_MAX_RELEASES == 3 and hl.DAILY_MAX_LINES == 1350
    assert oh.MAX_DAYS == 60 and sr.MAX_ENTRIES == 20000
    for section, key, old, _, _ in ALL:
        assert ss.SECTIONS[section]().model_dump()[key] == old, (section, key)
        assert getattr(ss.get(section), key) == old, (section, key)
    for (section, key), v in _readers().items():
        assert v == dict(((s, k), o) for s, k, o, _, _ in ALL)[(section, key)], (section, key)


def test_settings_stored_by_1415_read_with_the_defaults():
    _store_as_1415("sel2_pipeline", SEL2_KEYS)
    _store_as_1415("schedule", SCHED_KEYS)
    with db.read() as c:
        raw = {s: json.loads(c.execute("SELECT value_json FROM app_settings WHERE section=?", (s,)).fetchone()[0])
               for s in ("sel2_pipeline", "schedule")}
    assert not set(SEL2_KEYS) & set(raw["sel2_pipeline"]) and not set(SCHED_KEYS) & set(raw["schedule"])
    for section, key, old, _, _ in ALL:
        assert getattr(ss.get(section), key) == old, (section, key)
    want = {(s, k): o for s, k, o, _, _ in ALL}
    for sk, v in _readers().items():
        assert v == want[sk], sk


# ------------------------------------------------------------------ a changed setting is used
def test_changed_settings_are_returned_by_the_readers():
    ss.update("sel2_pipeline", {k: v[1] for k, v in SEL2_KEYS.items()}, note="tests")
    ss.update("schedule", {k: v[1] for k, v in SCHED_KEYS.items()}, note="tests")
    want = {(s, k): new for s, k, _, new, _ in ALL}
    for sk, v in _readers().items():
        assert v == want[sk], sk
    assert spike_lines.wait_max() == timedelta(minutes=60)


def test_default_value_keeps_the_module_constant(monkeypatch):
    """The setting at its default -> the module's own constant (a test patch of the constant still applies)."""
    from app.ml.sel2 import pipeline
    monkeypatch.setattr(spike_lines, "TIMEOUT_S", 99)
    monkeypatch.setattr(pipeline, "MIN_COMMIT_MB", 0)
    monkeypatch.setattr(runner, "SEL2_TRAIN_MARGIN", 0)
    monkeypatch.setattr(sr, "MAX_ENTRIES", 0)
    assert spike_lines.timeout_s() == 99 and pipeline.min_commit_mb() == 0
    assert runner.train_margin() == 0 and sr._max_entries() == 0
    ss.update("sel2_pipeline", {"spike_timeout_seconds": 3000, "min_commit_mb": 1024}, note="tests")
    assert spike_lines.timeout_s() == 3000 and pipeline.min_commit_mb() == 1024


def test_unreadable_settings_fall_back_to_the_constant(monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("settings unreadable")
    monkeypatch.setattr(ss, "get", boom)
    monkeypatch.setattr(ss, "_TUNABLE_WARNED", set())
    caplog.set_level("WARNING", logger="df.settings")
    assert ss.tunable("sel2_pipeline", "spike_timeout_seconds", 2700) == 2700
    assert ss.tunable("sel2_pipeline", "spike_timeout_seconds", 2700) == 2700
    assert spike_lines.wait_max() == spike_lines.WAIT_MAX
    msgs = [r.getMessage() for r in caplog.records if r.name == "df.settings"]
    # FIX1 #2: one warning per (section, key) and process, naming the key and the error type, never a value
    assert sum("sel2_pipeline.spike_timeout_seconds" in m for m in msgs) == 1
    assert any("RuntimeError" in m for m in msgs) and not any("settings unreadable" in m for m in msgs)


# ------------------------------------------------------------------ FIX1 #3: first full run limit >= later-night limit
def test_first_run_limit_shorter_than_later_nights_is_refused_at_save(client):
    with pytest.raises(ValueError, match="spike_first_run_timeout_seconds"):
        ss.update("sel2_pipeline", {"spike_timeout_seconds": 8000}, note="tests")             # 7200 < 8000
    assert ss.get("sel2_pipeline").spike_timeout_seconds == 2700
    ss.update("sel2_pipeline", {"spike_timeout_seconds": 7200}, note="tests")                 # equal: accepted
    exp = {"sel2_pipeline": {"spike_first_run_timeout_seconds": 7200}}
    body = {"changes": [{"section": "sel2_pipeline", "key": "spike_first_run_timeout_seconds", "value": 3600}],
            "expected": exp, "confirm_text": HIGH, "reason": REASON}
    r = client.post("/api/settings-advanced/apply", json=body)
    assert r.status_code == 422 and r.json()["code"] == "SETTINGS_ADVANCED_INVALID_VALUE"
    assert ss.get("sel2_pipeline").spike_first_run_timeout_seconds == 7200


def test_stored_document_breaking_the_cross_check_is_still_readable():
    d = ss.get("sel2_pipeline").model_dump(mode="json")
    d.update(spike_timeout_seconds=9000, spike_first_run_timeout_seconds=7200)
    with db.tx() as c:
        c.execute("INSERT INTO app_settings(section, value_json, updated_at) VALUES (?,?,?) ON CONFLICT(section) DO "
                  "UPDATE SET value_json=excluded.value_json", ("sel2_pipeline", json.dumps(d), timeutil.now_iso()))
    s = ss.get("sel2_pipeline")
    assert s.spike_timeout_seconds == 9000 and s.spike_first_run_timeout_seconds == 7200
    assert spike_lines.timeout_s() == 9000


# ------------------------------------------------------------------ out of range -> refused
@pytest.mark.parametrize("section,key,old,new,bad", ALL)
def test_out_of_range_is_refused(section, key, old, new, bad):
    with pytest.raises(ValueError):
        ss.update(section, {key: bad}, note="tests")
    assert getattr(ss.get(section), key) == old


def test_advanced_settings_apply_high_and_refuse_out_of_range(client):
    exp = {"sel2_pipeline": {"spike_wait_max_minutes": 45}}
    body = {"changes": [{"section": "sel2_pipeline", "key": "spike_wait_max_minutes", "value": 4}], "expected": exp,
            "confirm_text": HIGH, "reason": REASON}
    r = client.post("/api/settings-advanced/apply", json=body)
    assert r.status_code == 422 and r.json()["code"] == "SETTINGS_ADVANCED_INVALID_VALUE"
    body["changes"][0]["value"] = 60
    r = client.post("/api/settings-advanced/apply", json={**body, "confirm_text": None})
    assert r.status_code == 409                                  # HIGH needs the typed text
    r = client.post("/api/settings-advanced/apply", json=body)
    assert r.status_code == 200, r.text
    assert spike_lines.wait_max() == timedelta(minutes=60)
    got = {(e["section"], e["key"]): e for e in client.get("/api/settings-advanced").json()["entries"]}
    for section, key, old, _, _ in ALL:
        e = got[(section, key)]
        assert e["risk"] == "HIGH" and e["editable"] and e["default"] == old, (section, key)


# ------------------------------------------------------------------ users of the readers
def test_runner_job_timeout_uses_the_settings():
    sched = ss.get("schedule")
    train = int(ss.get("sel2_pipeline").train_timeout_seconds)
    assert runner.job_timeout("CANDIDATE_TRAIN", sched) == train + 120
    assert runner.job_timeout("SPIKE_LINES", sched) == 7200 + 120
    ss.update("sel2_pipeline", {"job_margin_seconds": 300, "spike_first_run_timeout_seconds": 9000}, note="tests")
    assert runner.job_timeout("CANDIDATE_TRAIN", sched) == train + 300
    assert runner.job_timeout("SPIKE_LINES", sched) == 9000 + 300
    # a document stored before the cross-check (FIX1 #3: first run >= later nights, checked at save only): the runner
    # still takes the longer of the two. save() with a model instance writes it as it is (no validation)
    cur = ss.get("sel2_pipeline")
    ss.save("sel2_pipeline", cur.model_copy(update={"spike_timeout_seconds": 10000}), note="tests")
    assert runner.job_timeout("SPIKE_LINES", sched) == 10000 + 300
    assert runner.job_timeout("D0_SYNC", sched) == sched.timeout_seconds


def test_scheduler_spike_wait_uses_the_setting():
    now = timeutil.now_vn()
    k = spike_lines.job_key(now.date())
    existing = {k: {"status": "RUNNING", "created_at": (now_utc() - timedelta(minutes=50)).isoformat()}}
    with db.read() as c:
        assert scheduler._plan_spike_lines_first(now, c, existing, "k1", []) is False      # 50 min > 45
        assert scheduler._plan_spike_lines_first(now, c, {}, "k1", [], {k: now_utc() - timedelta(minutes=50)}) is False
    ss.update("sel2_pipeline", {"spike_wait_max_minutes": 60}, note="tests")
    with db.read() as c:
        assert scheduler._plan_spike_lines_first(now, c, existing, "k1", []) is True       # 50 min < 60
        assert scheduler._plan_spike_lines_first(now, c, {}, "k1", [], {k: now_utc() - timedelta(minutes=50)}) is True


def test_child_timeout_uses_the_settings():
    ss.update("sel2_pipeline", {"spike_timeout_seconds": 3600}, note="tests")
    assert spike_lines.child_timeout() == 3600                  # not a BIGQUERY scope: the later-night limit


def test_memory_gates_use_the_setting(monkeypatch, sel2_on):
    from app.ml.sel2 import jobs as sel2_jobs
    from app.ml.sel2 import pipeline
    from app.ml.sel2.errors import Sel2Error
    monkeypatch.setattr(resources, "snapshot", lambda: {"commit_avail": 3500 * resources.MB})
    pipeline._memory_gate()                                     # 3500 >= 3072
    assert sel2_jobs.may_overlap_training() is True
    ss.update("sel2_pipeline", {"min_commit_mb": 4096, "day_min_commit_mb": 4000}, note="tests")
    with pytest.raises(Sel2Error):
        pipeline._memory_gate()
    with pytest.raises(Sel2Error):
        pipeline._memory_gate(pipeline.day_min_commit_mb())
    assert sel2_jobs.may_overlap_training() is False
    seen = []
    spike_lines.set_child_runner(lambda a, t: (seen.append(t), {"ok": True, "exit_code": 0,
                                                               "result": {"status": "DONE"}})[1])
    try:
        out = spike_lines.job(None, {"business_date": "2026-11-21"})
    finally:
        spike_lines.set_child_runner(None)
    assert seen == [] and out["status"] == "FAILED" and out["cause"] == "SEL2_LOW_MEMORY"   # 3500 MB < 4096 MB


def test_held_open_hours_rollback_limits_use_the_settings():
    ss.update("schedule", {"ops_held_max_lines": 10, "ops_held_daily_max_releases": 1, "ops_open_hours_max_days": 7,
                           "ops_rollback_max_entries": 100}, note="tests")
    assert hl._limits()["max_lines"] == 10 and hl._limits()["max_units"] == 6000.0
    with db.read() as c:
        d = hl._daily(c, "SCOPE")
    assert d["max_releases"] == 1 and d["releases_left"] == 1 and d["max_lines"] == 1350
    assert oh._max_days() == 7 and sr._max_entries() == 100


# ------------------------------------------------------------------ registry
def test_registry_has_every_key_at_high():
    for section, key, old, _, bad in ALL:
        e = reg.entry(section, key)
        assert e is not None and e.risk == "HIGH" and reg.editable(e) and reg.exportable(e), (section, key)
        assert e.label_vi and e.label_en and e.desc_vi and e.desc_en
        c = reg.constraints(section, key)
        assert c["ge"] <= old <= c["le"] and not (c["ge"] <= bad <= c["le"]), (section, key)
    cl = reg.classification()
    assert all(cl[s][k] == "REGISTRY" for s, k, *_ in ALL)
    # the rules that must never move through this lot
    assert reg.entry("daily_forecast", "rounding_threshold").risk == "READONLY"
