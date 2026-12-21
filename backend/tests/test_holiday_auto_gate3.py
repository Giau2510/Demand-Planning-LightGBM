"""1.4.18 tester round (LE22-B-TEST-2): gaps left by test_holiday_auto_gate.py / _gate2.py around the safety gate of the
automatic holiday learning (holiday/auto.py, holiday/job.py, holiday/store.py).

* K2 the newest daily Excel is read from export_runs (no `official` given): older than 3 Vietnam days (the day boundary is
  Vietnam's, not UTC's) -> HELD file_excel; no DU_BAO_* sheet / 0 data rows -> HELD file_excel; the newest file is the base
  even when an older one is fine.
* K2 lam_tron_file is mandatory on a row WITH a factor: forecast_used != roundup(raw_value x he_so_le) fails the gate
  (one wrong row is enough; a factor written but not applied too); a row without a factor is informative only.
* K5 an AUTO run stops FAILED HOLIDAY_RAM_LOW between seasons (free RAM < 2560 MB, exactly 2560 or unknown = go on), writes
  no factor, keeps the DONE run in use.
* K3 an AUTO learning reads only up to job.last_synced_day (yesterday when today's regular D-1 SUCCEEDED, else the day
  before); a MANUAL one reads up to yesterday.
* K5 approve() refuses anything but a HELD run (every other status, unknown / foreign run, no learned window, a run older
  than the DONE run in use, another source) and changes nothing.
Unit / integration with fakes: temporary app.db (conftest), temporary history.sqlite, fake fetch (no BigQuery), small
synthetic official workbooks; no live data."""
import dataclasses
import json
from datetime import date, datetime

import pytest

from app import db, timeutil
from app.holiday import adjust, auto, history, job, store
from app.messages import AppError
from app.ml.sel2 import export as ex
from app.ml.sel2.xlsx_stream import Sheet, write_xlsx
from app.timeutil import VN_TZ
from test_holiday_auto import _calendar_pe, _status, _store
from test_holiday_job import TODAY, Usage, _configure, _fetch  # noqa: F401
from test_holiday_parallel_export import DAYS, N_SKU, TODAY as PE_TODAY, _official, _official_rows, learned  # noqa: F401

NOW_PE = datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ)             # the day of the synthetic official workbook
NOW_JOB = datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ)           # the day of the history fake of test_holiday_job (TODAY)


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)
    timeutil.set_now_override(lambda: NOW_PE)
    _configure()
    yield
    timeutil.set_now_override(None)


def _scope():
    return job.check_source()


def _item(g, name):
    return next(x for x in g["items"] if x["name"] == name)


def _active():
    with db.read() as c:
        r = store.latest_run(c, _scope())
    return r["run_id"] if r else None


def _alerts():
    with db.read() as c:
        return c.execute("SELECT COUNT(*) FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchone()[0]


def _export_row(eid, forecast_date, path, created_at, version=1):
    with db.tx() as c:
        c.execute("INSERT INTO export_runs(id, forecast_date, version, path, created_at) VALUES (?,?,?,?,?)",
                  (eid, str(forecast_date), version, str(path), created_at))


def _workbook(path, *, sheets="ok"):
    """sheets: "ok" (the synthetic official file), "no_du_bao" (only TOM_TAT), "empty" (DU_BAO_* sheets with a header only)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if sheets == "no_du_bao":
        write_xlsx(path, [Sheet(ex.SHEET_SUMMARY, ex.SUMMARY_COLUMNS, [["forecast_date", PE_TODAY]])])
    else:
        write_xlsx(path, [Sheet(ex.sheet_name(fc), list(ex.COLUMNS20), [], 0) for fc in ("F0", "F1")])
    return path


def _file_with_factor(tmp_path, *, factor=1.3, wrong_rows=0, not_applied=False, blank_wrong_rows=0):
    """The synthetic official workbook with the column he_so_le (1.4.17+ layout). On the rows of the model of the third
    target day (inside the Tet 2027 window) he_so_le = factor and forecast_used = roundup(raw_value x factor), except
    wrong_rows rows (+1 on forecast_used) / not_applied (forecast_used = roundup(raw_value): the factor was written but
    not applied). blank_wrong_rows: that many rows WITHOUT a factor get forecast_used + 1 (informative only)."""
    path = tmp_path / "factor" / f"du_bao_{PE_TODAY:%Y%m%d}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    n_extra = len(adjust.EXTRA_COLUMNS)
    cols = list(ex.COLUMNS20) + list(adjust.EXTRA_COLUMNS)
    i = {c: cols.index(c) for c in ("target_date", "forecast_used", "forecast_source", "raw_value", "fallback_reason")}
    sheets, wrong, blank = [], wrong_rows, blank_wrong_rows
    for fc in ("F0", "F1"):
        rows = []
        for r in _official_rows(fc):
            r = list(r) + [None] * n_extra
            model = (r[i["forecast_source"]] == "LIGHTGBM" and r[i["fallback_reason"]] in (None, "", ex.REASON_PREVIOUS)
                     and r[i["raw_value"]] is not None)
            if model and r[i["target_date"]] == DAYS[2]:
                raw = r[i["raw_value"]]
                if blank > 0 and not wrong:
                    blank -= 1                                          # no factor in the file, rounding one off
                    r[i["forecast_used"]] = ex._roundup(raw) + 1
                else:
                    r[len(ex.COLUMNS20)] = factor
                    r[i["forecast_used"]] = ex._roundup(raw if not_applied else raw * factor)
                    if wrong > 0:
                        wrong -= 1
                        r[i["forecast_used"]] += 1
            rows.append(r)
        sheets.append(Sheet(ex.sheet_name(fc), cols, rows, len(rows), freeze_header=True, autofilter=True))
    summ = [["forecast_date", PE_TODAY]] + [[f"rows:{ex.sheet_name(fc)}", N_SKU * len(DAYS)] for fc in ("F0", "F1")]
    sheets += [Sheet(ex.SHEET_SUMMARY, ex.SUMMARY_COLUMNS, summ, freeze_header=True, autofilter=True)]
    write_xlsx(path, sheets)
    return path


# ------------------------------------------------------------------ K2: the newest Excel (export_runs) is too old
def test_excel_older_than_3_vietnam_days_is_held_the_boundary_is_the_vietnam_day(tmp_path, learned):
    _calendar_pe()
    path = _official(tmp_path)                                             # forecast_date 2027-01-31
    _export_row("E1", PE_TODAY, path, "2027-01-31T03:00:00+00:00")
    # 2027-02-03 00:30 Vietnam = 2027-02-02 17:30 UTC: 3 Vietnam days (2 by the UTC date) -> still usable
    now = datetime(2027, 2, 3, 0, 30, tzinfo=VN_TZ)
    assert auto._excel_problem({"path": str(path), "forecast_date": "2027-01-31"}, now.date()) is None
    timeutil.set_now_override(lambda: now)
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-A", "CHECKING", _scope())
    g = auto.run_gate("HLR-A", _scope(), work_dir=tmp_path / "gate")          # official=None: _newest_excel (export_runs)
    assert _item(g, "file_excel")["ok"] is True and g["file"] == path.name
    # 2027-02-04 00:10 Vietnam = 2027-02-03 17:10 UTC: 4 Vietnam days (3 by the UTC date) -> HELD
    timeutil.set_now_override(lambda: datetime(2027, 2, 4, 0, 10, tzinfo=VN_TZ))
    _store(learned, "HLR-B", "CHECKING", _scope())
    g = auto.run_gate("HLR-B", _scope(), work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and g["failed"] == ["file_excel"] and g["recheck"] is True
    assert "cu hon 3" in _item(g, "file_excel")["detail"]
    assert not any(x["name"].startswith("kiem_chung:") for x in g["items"])         # no workbook was built
    assert _status("HLR-B") == "HELD" and _active() == "HLR-A" and _alerts() == 1   # A passed (DONE), B only held


def test_excel_older_than_3_days_with_the_gate_called_for_a_stale_file_keeps_the_run_in_use(tmp_path, learned):
    _calendar_pe()
    path = _official(tmp_path)
    _export_row("E1", date(2027, 1, 27), path, "2027-01-27T03:00:00+00:00")        # 4 days before 2027-01-31
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    g = auto.run_gate("HLR-NEW", _scope(), work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and g["failed"] == ["file_excel"] and g["recheck"] is True
    assert _active() == "HLR-OLD" and _alerts() == 1
    with db.read() as c:                                    # time can fix it: not a reference, learned again later
        assert auto.reference_run(c, _scope())["run_id"] == "HLR-OLD"


# ------------------------------------------------------------------ K2: no DU_BAO sheet / 0 rows
@pytest.mark.parametrize("kind, expected_detail", [("no_du_bao", "DU_BAO"), ("empty", "0 dong")])
def test_excel_without_a_du_bao_sheet_or_without_rows_is_held(tmp_path, learned, kind, expected_detail):
    _calendar_pe()
    path = _workbook(tmp_path / kind / "du_bao.xlsx", sheets=kind)
    _export_row("E1", PE_TODAY, path, "2027-01-31T03:00:00+00:00")
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    g = auto.run_gate("HLR-NEW", _scope(), work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and g["failed"] == ["file_excel"] and g["recheck"] is True
    assert expected_detail in _item(g, "file_excel")["detail"]
    assert not any(x["name"].startswith("kiem_chung:") for x in g["items"])
    assert _active() == "HLR-OLD" and _alerts() == 1


def test_the_newest_excel_is_the_base_even_when_an_older_one_is_fine(tmp_path, learned):
    _calendar_pe()
    _export_row("E1", PE_TODAY, _official(tmp_path), "2027-01-30T03:00:00+00:00")                   # older, usable
    _export_row("E2", PE_TODAY, _workbook(tmp_path / "e2" / "du_bao.xlsx", sheets="empty"), "2027-01-31T03:00:00+00:00", version=2)
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    g = auto.run_gate("HLR-NEW", _scope(), work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and g["failed"] == ["file_excel"]              # never quietly falls back to the older file
    assert "0 dong" in _item(g, "file_excel")["detail"]


# ------------------------------------------------------------------ K2: lam_tron_file is mandatory on rows with a factor
def test_lam_tron_file_fails_on_one_row_with_a_factor_whose_forecast_used_is_not_the_rounded_product(tmp_path, learned):
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE", _scope())
    ok = _file_with_factor(tmp_path / "ok", wrong_rows=0)
    _store(learned, "HLR-OK", "CHECKING", _scope())
    g = auto.run_gate("HLR-OK", _scope(), official={"path": str(ok), "forecast_date": PE_TODAY}, work_dir=tmp_path / "gate")
    it = _item(g, "lam_tron_file")
    assert it["ok"] is True and "co he so" in it["detail"] and "khac lam_tron(raw_value x he_so_le cua file) 0" in it["detail"]
    n_factor_rows = int(it["detail"].split("co he so ")[1].split(":")[0])
    assert n_factor_rows > 0                                                    # the control really has rows with a factor
    bad = _file_with_factor(tmp_path / "bad", wrong_rows=1)
    _store(learned, "HLR-BAD", "CHECKING", _scope())
    g = auto.run_gate("HLR-BAD", _scope(), official={"path": str(bad), "forecast_date": PE_TODAY},
                      work_dir=tmp_path / "gate")
    it = _item(g, "lam_tron_file")
    assert it["ok"] is False and "khac lam_tron(raw_value x he_so_le cua file) 1;" in it["detail"]    # exactly the one row
    assert g["status"] == "HELD" and "lam_tron_file" in g["failed"] and g["recheck"] is False        # time does not fix it
    assert _status("HLR-BAD") == "HELD" and _active() == "HLR-OK"


def test_lam_tron_file_fails_when_the_factor_is_written_but_not_applied(tmp_path, learned):
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    path = _file_with_factor(tmp_path, factor=1.3, not_applied=True)
    g = auto.run_gate("HLR-NEW", _scope(), official={"path": str(path), "forecast_date": PE_TODAY},
                      work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and "lam_tron_file" in g["failed"]
    assert _active() == "HLR-OLD" and _alerts() == 1


def test_lam_tron_file_is_informative_only_for_rows_without_a_factor(tmp_path, learned):
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    path = _file_with_factor(tmp_path, factor=1.3, blank_wrong_rows=2)
    g = auto.run_gate("HLR-NEW", _scope(), official={"path": str(path), "forecast_date": PE_TODAY},
                      work_dir=tmp_path / "gate")
    it = _item(g, "lam_tron_file")
    assert it["ok"] is True and "dong khong he so khac lam_tron(raw_value) 2" in it["detail"]     # counted, not fatal
    assert "lam_tron_file" not in g["failed"]


# ------------------------------------------------------------------ K5: RAM between seasons
def _failed_runs():
    with db.read() as c:
        return [(r[0], r[1]) for r in c.execute("SELECT run_id, status FROM holiday_learn_runs WHERE status='FAILED'")]


def test_auto_run_stops_failed_ram_low_between_seasons_and_keeps_the_old_done_run(monkeypatch):
    timeutil.set_now_override(lambda: NOW_JOB)
    m = job.run_learn(fetch=_fetch(), today=TODAY)                               # a MANUAL DONE run in use
    seen = []

    def ram():
        seen.append(len(seen))
        return 8000.0 if len(seen) == 1 else 2000.0                              # enough for the first season only

    monkeypatch.setattr(job, "free_ram_mb", ram)
    with pytest.raises(AppError) as e:
        job.run_learn(fetch=_fetch(), today=TODAY, trigger="AUTO")
    assert e.value.code == "HOLIDAY_RAM_LOW" and e.value.status == 507
    assert len(seen) == 2                                                        # probed again before the SECOND season
    failed = _failed_runs()
    assert len(failed) == 1 and failed[0][0] != m["run_id"]
    with db.read() as c:
        s = store.run_summary(c, failed[0][0])
        assert s["job"]["error"] == "HOLIDAY_RAM_LOW" and "2560" in s["job"]["error_detail"]
        assert c.execute("SELECT COUNT(*) FROM holiday_factors WHERE run_id=?", (failed[0][0],)).fetchone()[0] == 0
        assert store.latest_run(c, m["scope_key"])["run_id"] == m["run_id"]       # the learning in use stays
        assert c.execute("SELECT COUNT(*) FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchone()[0] == 0   # failed, not held


@pytest.mark.parametrize("free_mb, stops", [(2559.9, True), (2560.0, False), (None, False), (3072.0, False)])
def test_ram_threshold_is_exclusive_and_unknown_ram_does_not_stop_the_run(monkeypatch, free_mb, stops):
    timeutil.set_now_override(lambda: NOW_JOB)
    m = job.run_learn(fetch=_fetch(), today=TODAY)
    monkeypatch.setattr(job, "free_ram_mb", lambda: free_mb)
    assert job.RAM_STOP_MB == 2560
    if stops:
        with pytest.raises(AppError) as e:
            job.run_learn(fetch=_fetch(), today=TODAY, trigger="AUTO")
        assert e.value.code == "HOLIDAY_RAM_LOW"
        with db.read() as c:
            assert store.latest_run(c, m["scope_key"])["run_id"] == m["run_id"]
    else:
        out = job.run_learn(fetch=_fetch(), today=TODAY, trigger="AUTO")
        assert out["status"] in ("HELD", "DONE") and out["trigger"] == "AUTO"      # not stopped (HELD: no Excel yet)


# ------------------------------------------------------------------ K3: AUTO reads only up to the last synced day
def _d1(status="SUCCEEDED", window_end="2026-12-18", extra=None):
    res = {"window_end": window_end, **(extra or {})}
    with db.tx() as c:
        c.execute("DELETE FROM job_runs")
        c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, attempt, max_attempts, "
                  "created_at, finished_at, result_json) VALUES ('J1', 'D1_SYNC', 'D1_SYNC:2026-12-19', 'SCHEDULE', ?, 1, "
                  "3, ?, ?, ?)", (status, timeutil.now_iso(), timeutil.now_iso(), json.dumps({"result": res})))


def _last_end(calls):
    return max(c[1] for c in calls if not c[2])                                  # the real (not dry-run) reads


@pytest.mark.parametrize("d1, data_end", [
    (None, "2026-12-17"),                                                        # no D-1 today: the day before yesterday
    (dict(), "2026-12-18"),                                                      # today's D-1 SUCCEEDED for yesterday
    (dict(window_end="2026-12-17"), "2026-12-17"),                               # it ended on an older day
    (dict(status="FAILED"), "2026-12-17"),
    (dict(extra={"backfill": True}), "2026-12-17"),                              # a backfill proves nothing
])
def test_auto_learning_reads_only_up_to_the_last_synced_day(d1, data_end):
    timeutil.set_now_override(lambda: NOW_JOB)
    with db.tx() as c:
        c.execute("DELETE FROM job_runs")
    if d1 is not None:
        _d1(**d1)
    assert job.last_synced_day(TODAY) == date.fromisoformat(data_end)
    calls = []
    out = job.run_learn(fetch=_fetch(calls), today=TODAY, trigger="AUTO")
    assert out["trigger"] == "AUTO" and _last_end(calls) == data_end
    with db.read() as c:
        s = store.run_summary(c, out["run_id"])
        assert s["job"]["data_end"] == data_end and s["job"]["need"]["end"] == data_end
    cov = history.coverage()
    assert cov["max_date"] == data_end                                           # nothing after that day is in the cache


def test_manual_learning_reads_up_to_yesterday_whatever_the_d1_state():
    timeutil.set_now_override(lambda: NOW_JOB)
    calls = []
    out = job.run_learn(fetch=_fetch(calls), today=TODAY)
    assert out["trigger"] == "MANUAL" and _last_end(calls) == "2026-12-18"      # not limited by the last synced day
    assert history.coverage()["max_date"] == "2026-12-18"


# ------------------------------------------------------------------ K5: approve() only for a HELD run
def _held(learned, run_id="HLR-H", started="2026-12-10T01:00:00+00:00"):
    _store(learned, run_id, "HELD", _scope())
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET started_at=? WHERE run_id=?", (started, run_id))
        # B-4: approve() is fail-closed, so a HELD run needs a gate record; the wait after an undo by the owner is the
        # normal reason (A2, 22/12/2026: the first learning is no longer held)
        row = c.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()
        import json as _json
        summ = _json.loads(row[0] or "{}")
        summ["gate"] = {"ok": False, "failed": ["cho_duyet"], "items": []}
        c.execute("UPDATE holiday_learn_runs SET summary_json=? WHERE run_id=?", (_json.dumps(summ), run_id))


@pytest.mark.parametrize("status", ["DONE", "UNDONE", "FAILED", "CHECKING", "RUNNING"])
def test_approve_refuses_a_run_that_is_not_held_and_changes_nothing(learned, status):
    _calendar_pe()
    _store(learned, "HLR-X", "DONE", _scope())
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status=? WHERE run_id='HLR-X'", (status,))
    before = _active()
    for rid in ("HLR-X", None):                                                  # by id and "the newest HELD run"
        with pytest.raises(AppError) as e:
            auto.approve(rid)
        assert e.value.code == "HOLIDAY_APPROVE_NOTHING" and e.value.status == 409
    assert _status("HLR-X") == status and _active() == before
    with db.read() as c:
        assert "approve" not in store.run_summary(c, "HLR-X")


def test_approve_refuses_unknown_foreign_windowless_and_older_runs_and_another_source(learned):
    _calendar_pe()
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NOPE")
    assert e.value.code == "HOLIDAY_APPROVE_NOTHING" and e.value.status == 409
    _store(learned, "HLR-FOREIGN", "HELD", "OTHER")                              # a HELD run of another scope
    with pytest.raises(AppError) as e:
        auto.approve("HLR-FOREIGN")
    assert e.value.code == "HOLIDAY_APPROVE_NOTHING" and _status("HLR-FOREIGN") == "HELD"
    with pytest.raises(AppError) as e:
        auto.approve()                                                           # no HELD run in this scope
    assert e.value.code == "HOLIDAY_APPROVE_NOTHING"
    _store(dataclasses.replace(learned, window=None), "HLR-NOWIN", "HELD", _scope())
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NOWIN")
    assert e.value.code == "HOLIDAY_APPROVE_NOTHING" and "no learned window" in e.value.detail
    assert _status("HLR-NOWIN") == "HELD" and _active() is None
    _held(learned, "HLR-OLDER", started="2026-12-01T01:00:00+00:00")
    _store(learned, "HLR-DONE", "DONE", _scope())
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET started_at='2026-12-15T01:00:00+00:00' WHERE run_id='HLR-DONE'")
    with pytest.raises(AppError) as e:
        auto.approve("HLR-OLDER")                                                # older than the DONE run in use
    assert e.value.code == "HOLIDAY_APPROVE_NOTHING" and "newer DONE" in e.value.detail
    assert _status("HLR-OLDER") == "HELD" and _active() == "HLR-DONE"
    _configure("DEMO")
    with pytest.raises(AppError) as e:
        auto.approve("HLR-OLDER")
    assert e.value.code == "HOLIDAY_SOURCE_NOT_SUPPORTED"
    _configure("BIGQUERY")


def test_approve_a_held_run_twice_second_time_is_refused(learned):
    _calendar_pe()
    _held(learned)
    assert auto.approve("HLR-H", actor="owner") == {"approved_run_id": "HLR-H", "active_run_id": "HLR-H"}
    with db.read() as c:
        assert store.run_summary(c, "HLR-H")["approve"]["by"] == "owner"
    with pytest.raises(AppError) as e:
        auto.approve("HLR-H")
    assert e.value.code == "HOLIDAY_APPROVE_NOTHING" and "DONE" in e.value.detail
    assert _status("HLR-H") == "DONE" and _active() == "HLR-H"
