"""1.4.16 lot B: weekly / catch-up training from the UI (api/train_week_routes.py).

Integration with fakes: TestClient on the isolated temporary database (conftest, background.SYNC_MODE on); the job runner's
execute is replaced by a fake that records the call and leaves the job row PENDING (no training, no child process, no
BigQuery); the RAM readings and the lock files are fakes as in test_v1416_heavy_guard; time is frozen on Wednesday
2026-11-25 10:00 Vietnam (the latest weekly origin is Monday 2026-11-23).
Covers: the preview writes nothing; every blocking check (format, weekday, future, too old, SEL2 off, other source, nothing
to do, today's D-1, today's Excel, ops lock, heavy job, production window, low RAM / commit) and the unknown reading that
never blocks; the models of the origin and the estimate (median of the latest 6 measured runs, null without data); the
run refuses a missing / wrong confirmation and every blocked check (nothing written), starts exactly one job with the
origin, a second press is refused (HEAVY_JOB_RUNNING) or answered already_active, the audit row, the MANUAL_UI source.
"""
import json
from datetime import datetime, timedelta

import pytest

from app import db, timeutil
from app import settings_service as ss
from app.api import heavy_guard as hg
from app.api import held_lines_routes as hl
from app.jobs import runner
from app.messages import CATALOG
from app.timeutil import VN_TZ

SCOPE = "BIGQUERY:p.d.t"
MODELS = ["MOC", "V33_L112", "V36_two_stage"]
TODAY = "2026-11-25"                    # Wednesday
ORIGIN = "2026-11-23"                   # Monday: the latest weekly origin
PHRASE = f"HOC-BU-{TODAY}"
REASON = "bu moc 23/11 bi lo"
TABLES = ("job_runs", "audit_log", "candidate_train_runs", "settings_history", "sync_state", "forecast_refresh_runs")


def _at(h, m, day=25):
    timeutil.set_now_override(lambda: datetime(2026, 11, day, h, m, tzinfo=VN_TZ))


@pytest.fixture(autouse=True)
def _frozen():
    _at(10, 0)
    yield


@pytest.fixture
def calls(monkeypatch):
    """runner.execute replaced: records (job_type, key, trigger, params); the row stays PENDING (no training)."""
    seen = []

    def fake(job_type, key, trigger="MANUAL", scheduled_for=None, params=None):
        seen.append({"job_type": job_type, "key": key, "trigger": trigger, "params": params})
        return {}
    monkeypatch.setattr(runner, "execute", fake)
    return seen


@pytest.fixture
def env(client, monkeypatch, tmp_path, calls):
    """SEL2 on, BigQuery source with a scope, plenty of RAM / commit, an empty operations run folder."""
    run = tmp_path / "run"
    run.mkdir()
    for k in (*hl.LOCK_ENV, hl.RUN_DIR_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(hl.RUN_DIR_ENV, str(run))
    _res(monkeypatch, 8000.0, 20000.0)
    ss.update("sel2_pipeline", {"enabled": True}, note="test")
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")
    ss.update("bigquery", {"project_id": "p", "dataset_id": "d", "source_table": "t"}, note="test")
    return run


@pytest.fixture
def api(env, client):
    """The TestClient with the environment above."""
    return client


def _res(monkeypatch, ram, commit):
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": ram, "free_commit_mb": commit})


def _count(table) -> int:
    with db.read() as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _counts() -> dict:
    return {t: _count(t) for t in TABLES}


def _job(job_type, status, key, created=None, started=None):
    jid = db.new_id("JOB")
    with db.tx() as c:
        c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, created_at, started_at) "
                  "VALUES (?,?,?,?,?,?,?)", (jid, job_type, key, "SCHEDULE", status, created or timeutil.now_iso(), started))
    return jid


def _train(origin, model, status="SUCCEEDED", seconds=100.0, ram=900.0, created=None, job_id=None, error=None):
    tid = db.new_id("CTR")
    with db.tx() as c:
        c.execute("INSERT INTO candidate_train_runs(id, scope_key, model, origin_date, data_as_of, status, train_seconds, "
                  "peak_ram_mb, job_id, created_at, finished_at, detail_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  (tid, SCOPE, model, origin, origin, status, seconds, ram, job_id, created or timeutil.now_iso(),
                   None if status == "RUNNING" else timeutil.now_iso(), json.dumps({"error": error}) if error else None))
    return tid


def _preview(client, origin=ORIGIN) -> dict:
    r = client.post("/api/training/week/preview", json={"origin": origin})
    assert r.status_code == 200, r.text
    return r.json()


def _item(p, code) -> dict:
    return next(x for x in p["checks"] if x["code"] == code)


def _run(client, origin=ORIGIN, confirm=PHRASE, reason=REASON):
    return client.post("/api/training/week/run", json={"origin": origin, "confirm": confirm, "reason": reason})


def _cand_jobs() -> list[dict]:
    with db.read() as c:
        return db.rows(c, "SELECT id, idempotency_key, trigger, status, result_json FROM job_runs WHERE "
                          "job_type='CANDIDATE_TRAIN' ORDER BY created_at DESC, rowid DESC")


# ------------------------------------------------------------------ preview
def test_preview_lists_the_checks_and_writes_nothing(api):
    before = _counts()
    p = _preview(api)
    assert _counts() == before
    assert p["can_run"] is True and p["origin"] == ORIGIN and p["today"] == TODAY and p["latest_origin"] == ORIGIN
    assert p["missing_models"] == MODELS and [m["state"] for m in p["models"]] == ["MISSING"] * 3
    assert p["confirm_phrase"] == PHRASE and p["reason_min_length"] == 10
    assert p["no_login_warning"] is True and p["ops_lock_checked"] is True
    assert p["allowed_origins"][0] == ORIGIN and len(p["allowed_origins"]) == 8 and p["allowed_origins"][-1] == "2026-10-05"
    limit = ss.get("sel2_pipeline").train_timeout_seconds
    assert p["timeout_seconds"] == limit + runner.train_margin() and p["child_timeout_seconds"] == limit
    for code in ("TRAIN_WEEK_ORIGIN_INVALID", "TRAIN_WEEK_ORIGIN_WRONG_WEEKDAY", "TRAIN_WEEK_ORIGIN_IN_FUTURE",
                 "TRAIN_WEEK_ORIGIN_TOO_OLD", "TRAIN_WEEK_SEL2_OFF", "TRAIN_WEEK_SOURCE_NOT_BIGQUERY",
                 "TRAIN_WEEK_NO_ACTIVE_SCOPE", "TRAIN_WEEK_NOTHING_TO_DO", "TRAIN_WEEK_WAITS_FOR_EXCEL",
                 "OPS_LOCK_PRESENT", "HEAVY_JOB_RUNNING", "FORBIDDEN_WINDOW", "LOW_FREE_RAM", "LOW_FREE_COMMIT"):
        it = _item(p, code)
        assert it["ok"] is True and it["blocks"] is True and it["vi"] and it["en"], code
    codes = [e["code"] for e in p["effects"]]
    for code in ("TRAIN_WEEK_EFFECT_NO_PUBLISHED_CHANGE", "TRAIN_WEEK_EFFECT_REFRESH_BY_HAND",
                 "TRAIN_WEEK_EFFECT_SKIPS_DONE_MODELS", "TRAIN_WEEK_EFFECT_NO_CANCEL", "TRAIN_WEEK_EFFECT_NO_UNDO",
                 "TRAIN_WEEK_EFFECT_COMING_DAYS"):
        assert code in codes
    assert p["models_used_for"] == {"days_from": ORIGIN, "days_to": "2026-11-29", "fallback_to": "2026-12-06"}


def test_preview_does_not_write_even_when_it_refuses(api):
    _job("FORECAST_REFRESH", "RUNNING", "FORECAST_REFRESH:x", started=timeutil.now_iso())
    before = _counts()
    for origin in (ORIGIN, "2026-11-24", "bad", "2026-12-07", "2026-09-28"):
        _preview(api, origin)
    assert _counts() == before


@pytest.mark.parametrize("origin,code,status", [
    ("23/11/2026", "TRAIN_WEEK_ORIGIN_INVALID", 422), ("2026-02-30", "TRAIN_WEEK_ORIGIN_INVALID", 422),
    ("2026-11-24", "TRAIN_WEEK_ORIGIN_WRONG_WEEKDAY", 422),
    ("2026-11-30", "TRAIN_WEEK_ORIGIN_IN_FUTURE", 422),
    ("2026-09-28", "TRAIN_WEEK_ORIGIN_TOO_OLD", 422)])
def test_origin_checks_block(api, calls, origin, code, status):
    p = _preview(api, origin)
    assert p["can_run"] is False and _item(p, code)["ok"] is False and _item(p, code)["status"] == status
    before = _counts()
    r = _run(api, origin)
    assert r.status_code == status and r.json()["code"] == code
    assert _counts() == before and calls == []


def test_the_oldest_allowed_origin_passes(api):
    p = _preview(api, "2026-10-05")
    assert _item(p, "TRAIN_WEEK_ORIGIN_TOO_OLD")["ok"] is True and p["can_run"] is True
    assert "TRAIN_WEEK_EFFECT_PAST_DAYS_ONLY" in [e["code"] for e in p["effects"]]


def test_sel2_off_blocks(api, calls):
    ss.update("sel2_pipeline", {"enabled": False}, note="test")
    p = _preview(api)
    assert p["can_run"] is False and _item(p, "TRAIN_WEEK_SEL2_OFF")["ok"] is False
    r = _run(api)
    assert r.status_code == 409 and r.json()["code"] == "TRAIN_WEEK_SEL2_OFF" and calls == []


def test_another_source_blocks(api, calls):
    ss.update("general", {"active_source": "DEMO"}, note="test")
    p = _preview(api)
    assert p["can_run"] is False and _item(p, "TRAIN_WEEK_SOURCE_NOT_BIGQUERY")["ok"] is False
    r = _run(api)
    assert r.status_code == 409 and r.json()["code"] == "TRAIN_WEEK_SOURCE_NOT_BIGQUERY" and calls == []


def test_nothing_to_do_when_every_model_is_trained(api, calls):
    for m in MODELS:
        _train(ORIGIN, m)
    p = _preview(api)
    assert p["can_run"] is False and p["missing_models"] == [] and _item(p, "TRAIN_WEEK_NOTHING_TO_DO")["ok"] is False
    r = _run(api)
    assert r.status_code == 409 and r.json()["code"] == "TRAIN_WEEK_NOTHING_TO_DO" and calls == []


def test_the_models_of_the_origin(api):
    _train(ORIGIN, "MOC")
    _train(ORIGIN, "V33_L112", status="FAILED", error="TrainError: out of memory")
    _train("2026-11-16", "V36_two_stage")                        # another origin: not this one
    p = _preview(api)
    assert [(m["model"], m["state"]) for m in p["models"]] == [("MOC", "DONE"), ("V33_L112", "FAILED_LAST"),
                                                               ("V36_two_stage", "MISSING")]
    assert p["models"][1]["last_error"] == "TrainError: out of memory" and p["models"][1]["attempts"] == 1
    assert p["missing_models"] == ["V33_L112", "V36_two_stage"] and p["can_run"] is True


def test_the_estimate_is_the_median_of_the_latest_six_measured_runs(api):
    base = timeutil.now_utc() - timedelta(days=60)
    _train("2026-09-07", "V33_L112", seconds=5000.0, ram=9000.0, created=(base).isoformat(timespec="seconds"))   # 7th newest: left out
    for i, (sec, ram) in enumerate(((10, 100), (20, 200), (30, 300), (40, 400), (50, 500), (60, 600))):
        _train("2026-09-14", "V33_L112", seconds=float(sec), ram=float(ram),
               created=(base + timedelta(days=i + 1)).isoformat(timespec="seconds"))
    _train(ORIGIN, "MOC")
    p = _preview(api)
    est = p["estimate"]
    v33 = next(x for x in est["per_model"] if x["model"] == "V33_L112")
    v36 = next(x for x in est["per_model"] if x["model"] == "V36_two_stage")
    assert [x["model"] for x in est["per_model"]] == ["V33_L112", "V36_two_stage"]           # the missing models only
    assert v33 == {"model": "V33_L112", "runs": 6, "runs_with_seconds": 6, "runs_with_ram": 6, "train_seconds": 35.0,
                   "peak_ram_mb": 350.0}
    assert v36["runs"] == 0 and v36["train_seconds"] is None and v36["peak_ram_mb"] is None
    assert est["total_train_seconds"] is None and est["peak_ram_mb"] is None                  # never guessed
    assert est["excludes_data_load"] is True and est["runs_max"] == 6


def test_the_estimate_totals_when_every_missing_model_was_measured(api):
    for m, sec in zip(MODELS, (100.0, 200.0, 300.0)):
        _train("2026-11-16", m, seconds=sec, ram=sec * 10)
    est = _preview(api)["estimate"]
    assert est["total_train_seconds"] == 600.0 and est["peak_ram_mb"] == 3000.0


def test_origin_today_waits_for_todays_d1(api, calls):
    ss.update("sel2_pipeline", {"retrain_weekday": 3}, note="test")          # Wednesday: today is the origin
    p = _preview(api, TODAY)
    assert p["can_run"] is False and _item(p, "TRAIN_WEEK_WAITS_FOR_D1")["ok"] is False
    assert all(x["code"] != "TRAIN_WEEK_WAITS_FOR_EXCEL" for x in p["checks"])
    r = _run(api, TODAY)
    assert r.status_code == 409 and r.json()["code"] == "TRAIN_WEEK_WAITS_FOR_D1" and calls == []
    _job("D1_SYNC", "SUCCEEDED", f"D1_SYNC:{TODAY}")
    assert _preview(api, TODAY)["can_run"] is True


def test_a_catchup_waits_for_todays_excel_before_the_export_deadline(api, calls):
    _at(5, 0)                                                                 # before export_deadline (06:30)
    p = _preview(api)
    assert p["can_run"] is False and _item(p, "TRAIN_WEEK_WAITS_FOR_EXCEL")["ok"] is False
    r = _run(api)
    assert r.status_code == 409 and r.json()["code"] == "TRAIN_WEEK_WAITS_FOR_EXCEL" and calls == []
    with db.tx() as c:
        c.execute("INSERT INTO export_runs(id, forecast_date, version, path, created_at) VALUES ('EXP-1', ?, 1, 'x.xlsx', ?)",
                  (TODAY, timeutil.now_iso()))
    assert _preview(api)["can_run"] is True


def test_a_heavy_job_under_way_blocks(api, calls):
    jid = _job("FORECAST_REFRESH", "RUNNING", "FORECAST_REFRESH:x", started=timeutil.now_iso())
    p = _preview(api)
    it = _item(p, "HEAVY_JOB_RUNNING")
    assert p["can_run"] is False and it["ok"] is False and jid in it["detail"]
    r = _run(api)
    assert r.status_code == 409 and r.json()["code"] == "HEAVY_JOB_RUNNING" and calls == []
    assert r.json()["params"]["jobs"][0]["id"] == jid                      # heavy_guard's own error


@pytest.mark.parametrize("h,m", [(23, 50), (2, 0)])
def test_the_production_window_blocks(api, calls, h, m):
    day = 25 if h >= 23 else 26
    _at(h, m, day=day)
    with db.tx() as c:                                                        # today's Excel exists: only the window blocks
        c.execute("INSERT INTO export_runs(id, forecast_date, version, path, created_at) VALUES ('EXP-W', ?, 1, 'x.xlsx', ?)",
                  (f"2026-11-{day}", timeutil.now_iso()))
    p = _preview(api)
    assert p["can_run"] is False and _item(p, "FORBIDDEN_WINDOW")["ok"] is False
    r = _run(api, confirm=f"HOC-BU-2026-11-{day}")
    assert r.status_code == 409 and r.json()["code"] == "FORBIDDEN_WINDOW" and calls == []


def test_low_free_ram_and_commit_block(api, calls, monkeypatch):
    _res(monkeypatch, 1000.0, 20000.0)
    p = _preview(api)
    assert p["can_run"] is False and _item(p, "LOW_FREE_RAM")["ok"] is False and _item(p, "LOW_FREE_COMMIT")["ok"] is True
    r = _run(api)
    assert r.status_code == 409 and r.json()["code"] == "LOW_FREE_RAM" and calls == []
    _res(monkeypatch, 8000.0, 100.0)
    assert _run(api).json()["code"] == "LOW_FREE_COMMIT" and calls == []


def test_unreadable_figures_never_block_but_are_flagged(api, monkeypatch):
    _res(monkeypatch, None, None)
    p = _preview(api)
    assert p["can_run"] is True and _item(p, "LOW_FREE_RAM")["ok"] is None and _item(p, "LOW_FREE_COMMIT")["ok"] is None
    assert p["resources"] == {"free_ram_mb": None, "free_commit_mb": None}


def test_an_operations_lock_file_blocks(api, env, calls):
    (env / "OPS_LOCK").write_text("{}", encoding="ascii")
    p = _preview(api)
    assert p["can_run"] is False and _item(p, "OPS_LOCK_PRESENT")["ok"] is False and p["ops_locks"]
    r = _run(api)
    assert r.status_code == 409 and r.json()["code"] == "OPS_LOCK_PRESENT" and calls == []


def test_locks_not_checked_on_this_machine_is_said(api, monkeypatch):
    monkeypatch.setattr(hl, "_lock_files", lambda: [])
    p = _preview(api)
    assert p["ops_lock_checked"] is False and p["can_run"] is True
    it = _item(p, "TRAIN_WEEK_INFO_OPS_LOCK_NOT_CHECKED")
    assert it["blocks"] is False and it["ok"] is None


def test_information_lines_never_block(api):
    ss.update("schedule", {"train_enabled": False}, note="test")
    p = _preview(api)
    assert p["can_run"] is True and _item(p, "TRAIN_WEEK_INFO_TRAIN_FLOW_OFF")["blocks"] is False


# ------------------------------------------------------------------ run
@pytest.mark.parametrize("confirm,reason", [
    (None, REASON), ("", REASON), ("HOC-BU-2026-11-24", REASON), (PHRASE.lower(), REASON), (PHRASE, None), (PHRASE, "ngan"),
    (PHRASE, "   ngan      ")])
def test_run_refuses_a_missing_or_wrong_confirmation(api, calls, confirm, reason):
    before = _counts()
    r = api.post("/api/training/week/run", json={"origin": ORIGIN, "confirm": confirm, "reason": reason})
    assert r.status_code == 422 and r.json()["code"] == "CONFIRM_REQUIRED_1416"
    assert r.json()["params"]["confirm_text"] == PHRASE
    assert _counts() == before and calls == []


def test_run_refuses_unknown_fields(api, calls):
    r = api.post("/api/training/week/run", json={"origin": ORIGIN, "confirm": PHRASE, "reason": REASON, "force": True})
    assert r.status_code == 422 and calls == []


def test_run_starts_exactly_one_job_with_the_origin_and_writes_the_audit_row(api, calls):
    _train(ORIGIN, "MOC")
    audit = _count("audit_log")
    r = _run(api, reason="  bu   moc 23/11 bi lo  ")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["origin"] == ORIGIN and j["already_active"] is False and j["audit_logged"] is True
    assert j["message"]["code"] == "TRAIN_WEEK_STARTED" and j["missing_models"] == ["V33_L112", "V36_two_stage"]
    jobs = _cand_jobs()
    assert len(jobs) == 1 and jobs[0]["id"] == j["job_id"] == j["job"]["id"]
    assert jobs[0]["trigger"] == "MANUAL" and jobs[0]["idempotency_key"].startswith("CANDIDATE_TRAIN:MANUAL:")
    assert json.loads(jobs[0]["result_json"])["params"] == {"origin": ORIGIN}
    assert calls == [{"job_type": "CANDIDATE_TRAIN", "key": jobs[0]["idempotency_key"], "trigger": "MANUAL",
                      "params": {"origin": ORIGIN}}]
    assert _count("audit_log") == audit + 1
    with db.read() as c:
        row = db.one(c, "SELECT action, entity_type, details_json FROM audit_log ORDER BY rowid DESC LIMIT 1")
    d = json.loads(row["details_json"])
    assert row["action"] == "TRAIN_WEEK_RUN" and row["entity_type"] == "heavy_work"
    assert d["origin"] == ORIGIN and d["reason"] == "bu moc 23/11 bi lo" and d["job_id"] == j["job_id"]
    assert d["who"] == "UI" and d["already_active"] is False


def test_a_second_press_is_refused_while_the_first_job_is_pending(api, calls):
    assert _run(api).status_code == 200
    r = _run(api)
    assert r.status_code == 409 and r.json()["code"] == "HEAVY_JOB_RUNNING"
    assert len(_cand_jobs()) == 1 and len(calls) == 1


def test_a_second_press_racing_the_checks_gets_already_active(api, calls, monkeypatch):
    first = _run(api).json()
    # the race: the second request passed its checks before the first job row existed
    monkeypatch.setattr(hg, "check_can_start", lambda *a, **k: {"unknown": []})
    monkeypatch.setattr(hg, "active_jobs", lambda c, job_types=(): ([], []))
    audit = _count("audit_log")
    r = _run(api, origin="2026-11-16")
    assert r.status_code == 200
    j = r.json()
    assert j["already_active"] is True and j["job_id"] == first["job_id"] and j["active_origin"] == ORIGIN
    assert j["message"]["code"] == "TRAIN_WEEK_ALREADY_ACTIVE"
    assert len(_cand_jobs()) == 1 and len(calls) == 1                      # no second job, the runner not called again
    with db.read() as c:
        d = json.loads(db.one(c, "SELECT details_json FROM audit_log ORDER BY rowid DESC LIMIT 1")["details_json"])
    assert _count("audit_log") == audit + 1 and d["already_active"] is True and d["origin"] == "2026-11-16"


def test_the_weekly_table_lists_the_manual_run_as_manual_ui(api):
    j = _run(api).json()
    _train(ORIGIN, "MOC", job_id=j["job_id"])
    r = api.get("/api/training/weekly-models?weeks=2")
    o = next(x for x in r.json()["origins"] if x["origin"] == ORIGIN)
    assert next(m for m in o["models"] if m["model"] == "MOC")["source"] == "MANUAL_UI"


def test_the_new_codes_have_both_languages():
    codes = [k for k in CATALOG if k.startswith("TRAIN_WEEK_")]
    assert len(codes) >= 20
    for code in codes:
        vi, en = CATALOG[code]
        assert vi.strip() and en.strip() and vi != en, code
