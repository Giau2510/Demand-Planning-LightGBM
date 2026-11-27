"""1.4.16 lot G: the catch-up training of a weekly origin is tried again (keys <weekly>:CATCHUP2 / :CATCHUP3, at most
two more) when the earlier catch-up FAILED OPEN_HOURS_INVALID and the open hours now pass the training's rule
(jobs/scheduler._plan_catchup_retry, ml/sel2/jobs.open_hours_ready); the forced re-run sees a SUCCEEDED retry.

The technician's case: weekly 23/11 and catch-up 24/11 FAILED OPEN_HOURS_INVALID, the open-hours table fixed later.
Isolated databases (conftest), fixed Vietnam times, rows inserted directly, the heavy-job readings (RAM, lock files)
replaced by fakes: unit tests and integration with fakes (no BigQuery, no live data)."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from app import db
from app import settings_service as ss
from app import timeutil
from app.api import heavy_guard
from app.bq.aux_sources import open_hours_source
from app.jobs import scheduler
from app.ml.sel2 import data, errors
from app.ml.sel2 import jobs as sel2_jobs
from app.timeutil import VN_TZ

from test_v131_refresh import BQ_SCOPE, _freeze, _no_real_bigquery  # noqa: F401 (autouse fixture)
from test_v131_refresh_jobs import _bq_scope, _of, _plan, _sched

MON = date(2026, 11, 23)                     # ISO weekday 1 = retrain_weekday (default)
TUE, WED, THU, FRI = (MON + timedelta(days=i) for i in range(1, 5))
WEEKLY = f"CANDIDATE_TRAIN:{MON}"
C1, C2, C3 = scheduler.catchup_keys(WEEKLY)
OHI = errors.OPEN_HOURS_INVALID
KEYS = [("S1", "FC1"), ("S2", "FC1"), ("S3", "FC2")]


def _at(d, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=VN_TZ)


def _plan_at(d, hhmm):
    t = _at(d, hhmm)
    _freeze(t)
    return _plan(t, _sched(refresh_enabled=True))


def _train_keys(acts):
    return [a["key"] for a in _of(acts, "CANDIDATE_TRAIN")]


def _row(key, status, at, reason=None):
    with db.tx() as c:
        c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, attempt, max_attempts, "
                  "created_at, finished_at, reason_code) VALUES (?, 'CANDIDATE_TRAIN', ?, 'SCHEDULE', ?, 1, 4, ?, ?, "
                  "?)", (db.new_id("JOB"), key, status, at.astimezone(timezone.utc).isoformat(),
                         at.astimezone(timezone.utc).isoformat(), reason))


def _seed_open_hours(cal_end=MON - timedelta(days=1), first=MON - timedelta(days=20)):
    """Demand rows with open hours (status OK) of the active scope, first .. 22/11, and the source calendar up to
    cal_end (a calendar ending too early = the technician's late BI open-hours table)."""
    tbl, seller = open_hours_source()
    dem, cal = [], []
    d = first
    while d < MON:
        for sku, fc in KEYS:
            dem.append((BQ_SCOPE, "BIGQUERY", str(d), sku, fc, 2.0, 1, "x", 10.0, "OK"))
            if d <= cal_end:
                cal.append((tbl, seller, fc, sku, str(d), 10.0, 1, "x"))
        d += timedelta(days=1)
    with db.tx() as c:
        c.executemany("INSERT INTO demand_daily(scope_key, data_source, order_date, sku_id, fc_id, qty, n_orders, "
                      "loaded_at, open_hours, open_hours_status) VALUES (?,?,?,?,?,?,?,?,?,?)", dem)
        c.executemany("INSERT INTO open_hours_daily(source_table, seller_code, fc_code, sku_code, open_date, "
                      "total_open_hours, n_items, loaded_at) VALUES (?,?,?,?,?,?,?,?)", cal)


def _fix_calendar():
    """The BI open-hours table is fixed: the calendar reaches 22/11."""
    tbl, seller = open_hours_source()
    with db.tx() as c:
        c.execute("DELETE FROM open_hours_daily")
    _seed_cal_only(tbl, seller)


def _seed_cal_only(tbl, seller):
    with db.tx() as c:
        d = MON - timedelta(days=20)
        while d < MON:
            for sku, fc in KEYS:
                c.execute("INSERT INTO open_hours_daily(source_table, seller_code, fc_code, sku_code, open_date, "
                          "total_open_hours, n_items, loaded_at) VALUES (?,?,?,?,?,?,?,?)",
                          (tbl, seller, fc, sku, str(d), 10.0, 1, "x"))
            d += timedelta(days=1)


def _technician(reason=OHI):
    """Weekly 23/11 and catch-up 24/11 FAILED (OPEN_HOURS_INVALID in ~37 s)."""
    _row(WEEKLY, "FAILED", _at(MON, "05:30"), OHI)
    _row(C1, "FAILED", _at(TUE, "06:40"), reason)


def _late_calendar():
    lag = ss.get("sel2_pipeline").open_hours_lag_days
    return MON - timedelta(days=lag + 3)          # more than lag days before 22/11


@pytest.fixture
def bq(sel2_on, monkeypatch):
    _bq_scope()
    scheduler._catchup_ready.clear()
    # the heavy-job readings of the machine running the tests never decide: no lock file, readings unknown
    monkeypatch.setattr(heavy_guard.hl, "ops_locks", lambda: [])
    monkeypatch.setattr(heavy_guard, "read_resources", lambda: {"free_ram_mb": None, "free_commit_mb": None})
    yield
    scheduler._catchup_ready.clear()


def _trained(origin, models=sel2_jobs.TRAIN_MODELS):
    with db.tx() as c:
        for m in models:
            c.execute("INSERT INTO candidate_train_runs(id, scope_key, model, origin_date, status, created_at) "
                      "VALUES (?, ?, ?, ?, 'SUCCEEDED', ?)", (db.new_id("CTR"), BQ_SCOPE, m, str(origin),
                                                             timeutil.now_iso()))


# ================================================================== the technician's case
def test_catchup2_next_day_then_catchup3_then_nothing(bq):
    _seed_open_hours()                                  # open hours already fixed
    _technician()
    assert _train_keys(_plan_at(TUE, "09:00")) == []    # the catch-up of today already ran: not twice the same day
    [t] = _of(_plan_at(WED, "07:00"), "CANDIDATE_TRAIN")
    assert t["action"] == "run" and t["key"] == C2 and t["trigger"] == "SCHEDULE"
    assert t["params"] == {"origin": str(MON), "retry_of": C1, "retry_n": 2, "reason_was": OHI}
    _row(C2, "FAILED", _at(WED, "07:00"), OHI)
    assert _train_keys(_plan_at(WED, "09:00")) == []    # one attempt per day
    [t] = _of(_plan_at(THU, "07:00"), "CANDIDATE_TRAIN")
    assert t["key"] == C3 and t["params"] == {"origin": str(MON), "retry_of": C2, "retry_n": 3, "reason_was": OHI}
    _row(C3, "FAILED", _at(THU, "07:00"), OHI)
    assert _train_keys(_plan_at(FRI, "07:00")) == []    # two extra attempts used up
    assert _train_keys(_plan_at(FRI + timedelta(days=1), "07:00")) == []


def test_waits_for_todays_excel_or_export_deadline_like_the_first_catchup(bq):
    _seed_open_hours()
    _technician()
    assert _train_keys(_plan_at(WED, "06:00")) == []    # before export_deadline, no Excel of today
    assert _train_keys(_plan_at(WED, "06:30")) == [C2]


def test_a_retry_under_way_or_in_the_workers_blocks_the_next(bq):
    _seed_open_hours()
    _technician()
    _row(C2, "RUNNING", _at(WED, "07:00"))
    assert _train_keys(_plan_at(THU, "07:00")) == []
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='FAILED', reason_code=? WHERE idempotency_key=?", (OHI, C2))
    t = _at(THU, "07:00")
    _freeze(t)
    with db.read() as c:
        acts = scheduler.plan(t, _sched(refresh_enabled=True), "BIGQUERY", None, c, inflight={C3: None})
    assert _train_keys(acts) == []


@pytest.mark.parametrize("reason", ["SEL2_TRAIN_FAILED", "INSUFFICIENT_MEMORY", "SEL2_CHILD_TIMEOUT",
                                    "SEL2_CHILD_CANCELLED", "SEL2_LOW_MEMORY", "INTERRUPTED", None])
def test_another_failure_reason_is_never_retried(bq, reason):
    _seed_open_hours()
    _technician(reason=reason)
    assert _train_keys(_plan_at(WED, "07:00")) == []


def test_a_skipped_catchup_is_not_retried(bq):
    _seed_open_hours()
    _row(C1, "SKIPPED", _at(TUE, "06:40"), OHI)
    assert _train_keys(_plan_at(WED, "07:00")) == []


def test_precondition_not_met_then_rechecked_at_most_every_recheck(bq):
    _seed_open_hours(cal_end=_late_calendar())          # the BI table still late
    _technician()
    assert _train_keys(_plan_at(WED, "07:00")) == []
    _fix_calendar()
    assert _train_keys(_plan_at(WED, "07:10")) == []    # the result of 07:00 is reused until the recheck time
    assert scheduler.CATCHUP_RETRY_RECHECK == timedelta(minutes=30)
    assert _train_keys(_plan_at(WED, "07:31")) == [C2]


def test_precondition_error_is_not_retried(bq, monkeypatch):
    _seed_open_hours()
    _technician()

    def boom(conn, origin):
        raise RuntimeError("read failed")
    monkeypatch.setattr(sel2_jobs, "open_hours_ready", boom)
    assert _train_keys(_plan_at(WED, "07:00")) == []


def test_no_retry_on_the_retraining_weekday_nor_for_an_earlier_week(bq):
    _seed_open_hours()
    _technician()
    nxt = MON + timedelta(days=7)
    assert not any(k.startswith(WEEKLY) for k in _train_keys(_plan_at(nxt, "07:00")))
    assert not any(k.startswith(WEEKLY) for k in _train_keys(_plan_at(nxt + timedelta(days=1), "07:00")))


def test_no_retry_when_the_models_exist(bq):
    _seed_open_hours()
    _technician()
    _trained(MON)
    assert _train_keys(_plan_at(WED, "07:00")) == []


def test_heavy_job_guards_hold_the_retry_back(bq, monkeypatch):
    _seed_open_hours()
    _technician()
    assert _train_keys(_plan_at(WED, "23:50")) == []    # production window 23:45-00:15
    monkeypatch.setattr(heavy_guard.hl, "ops_locks", lambda: [{"env": "DF_HEAVY_LOCK", "path": "x/HEAVY_LOCK"}])
    assert _train_keys(_plan_at(WED, "07:00")) == []
    monkeypatch.setattr(heavy_guard.hl, "ops_locks", lambda: [])
    monkeypatch.setattr(heavy_guard, "read_resources", lambda: {"free_ram_mb": 100.0, "free_commit_mb": 99999.0})
    assert _train_keys(_plan_at(WED, "07:01")) == []
    monkeypatch.setattr(heavy_guard, "read_resources", lambda: {"free_ram_mb": 99999.0, "free_commit_mb": 99999.0})
    assert _train_keys(_plan_at(WED, "07:02")) == [C2]


def test_the_first_catchup_is_unchanged(bq):
    _seed_open_hours(cal_end=_late_calendar())          # its planning does not look at the open hours
    _row(WEEKLY, "FAILED", _at(MON, "05:30"), OHI)
    [t] = _of(_plan_at(TUE, "06:40"), "CANDIDATE_TRAIN")
    assert t["key"] == C1 and t["params"] == {"origin": str(MON)}


def test_a_succeeded_retry_counts_as_trained_for_the_forced_rerun(bq):
    from test_v140_t4b_planning import _sel2_run
    _seed_open_hours()
    _technician()
    _row(C2, "SUCCEEDED", _at(WED, "07:00"))
    _sel2_run(WED, flags=["MODEL_PREV_WEEK"])
    acts = _plan_at(WED, "08:00")
    assert _train_keys(acts) == []
    assert [a["key"] for a in _of(acts)] == [f"FORECAST_REFRESH:{WED}:RERUN"]


# ================================================================== open_hours_ready = the rule of data.load_inputs
SCOPE = "BIGQUERY:test.sel2"
D = date(2026, 11, 1)


def _seed(start=date(2026, 8, 1), end=date(2026, 10, 31), n_keys=6):
    tbl, seller = open_hours_source()
    rng = np.random.default_rng(1)
    dem, oh = [], []
    d = start
    while d <= end:
        for i in range(n_keys):
            sku, fc = f"S{i:02d}", ("FC1" if i % 2 else "FC2")
            oh.append((tbl, seller, fc, sku, str(d), 10.0, 1, "x"))
            q = int(rng.poisson(1.0 + i % 3))
            if q > 0 or sku == "S01":
                dem.append((SCOPE, "BIGQUERY", str(d), sku, fc, float(max(q, 1)), 1, "x", 10.0, "OK"))
        d += timedelta(days=1)
    with db.tx() as c:
        c.executemany("INSERT INTO demand_daily(scope_key, data_source, order_date, sku_id, fc_id, qty, n_orders, "
                      "loaded_at, open_hours, open_hours_status) VALUES (?,?,?,?,?,?,?,?,?,?)", dem)
        c.executemany("INSERT INTO open_hours_daily(source_table, seller_code, fc_code, sku_code, open_date, "
                      "total_open_hours, n_items, loaded_at) VALUES (?,?,?,?,?,?,?,?)", oh)


def _change(cal_missing=(), dem_missing=(), status="MISSING", key_sql="", hours=None):
    with db.tx() as c:
        for d, h in (hours or {}).items():
            c.execute("UPDATE open_hours_daily SET total_open_hours=? WHERE open_date=?", (h, d))
            c.execute("UPDATE demand_daily SET open_hours=? WHERE order_date=?", (h, d))
        for d in cal_missing:
            c.execute(f"DELETE FROM open_hours_daily WHERE open_date=?{key_sql.replace('sku_id', 'sku_code')}", (d,))
        for d in dem_missing:
            c.execute(f"UPDATE demand_daily SET open_hours=NULL, open_hours_status=? WHERE order_date=?{key_sql}",
                      (status, d))


def _drop_demand(days, key_sql):
    with db.tx() as c:
        for d in days:
            c.execute(f"DELETE FROM demand_daily WHERE order_date=?{key_sql}", (d,))


S01 = " AND sku_id='S01'"
CASES = {
    "clean": (2, lambda: None),
    "d1_missing_filled_from_d2": (2, lambda: _change(["2026-10-31"], ["2026-10-31"], hours={"2026-10-30": 7.0})),
    "d1_d2_missing_filled_from_d3": (2, lambda: _change(["2026-10-30", "2026-10-31"], ["2026-10-30", "2026-10-31"])),
    "source_more_than_lag_late": (2, lambda: _change(["2026-10-29", "2026-10-30", "2026-10-31"], ["2026-10-31"])),
    "missing_before_the_lag_days": (2, lambda: _change(["2026-10-31"], ["2026-10-29"])),
    "lag_zero_keeps_the_131_block": (0, lambda: _change(["2026-10-31"], ["2026-10-31"])),
    "lag_zero_clean": (0, lambda: None),
    "status_not_missing": (2, lambda: _change(dem_missing=["2026-10-31"], status="MULTI_ITEM", key_sql=S01)),
    "no_value_within_the_lag_days": (2, lambda: (_drop_demand(["2026-10-29", "2026-10-30"], S01),
                                                 _change(["2026-10-29", "2026-10-30", "2026-10-31"], ["2026-10-31"],
                                                         key_sql=S01))),
    "value_from_the_calendar_two_days_before": (2, lambda: (_drop_demand(["2026-10-29", "2026-10-30"], S01),
                                                            _change(["2026-10-30", "2026-10-31"], ["2026-10-31"],
                                                                    key_sql=S01))),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_open_hours_ready_agrees_with_load_inputs(case):
    lag, change = CASES[case]
    _seed()
    change()
    with db.read() as c:
        try:
            data.load_inputs(c, SCOPE, D, lag)
            loads = True
        except errors.Sel2Error as e:
            assert e.code == OHI
            loads = False
        ready = sel2_jobs.open_hours_ready(c, D, lag_days=lag, scope_key=SCOPE)
    assert ready is loads
    expected = {"clean", "d1_missing_filled_from_d2", "d1_d2_missing_filled_from_d3", "lag_zero_clean",
                "value_from_the_calendar_two_days_before"}
    assert loads is (case in expected)                  # the fixture really covers both outcomes


def _override_s01_on_30_10(monkeypatch, with_row: bool):
    """An approved open-hours override (data/open_hours_override, faked for SCOPE) of S01 x FC1 on 30/10, the only possible
    value of S01's MISSING row of 31/10: no demand row on 29/10, no source calendar of S01 on 29..31/10. with_row: the
    stored 30/10 row the approval was made for (MULTI_ITEM, no value); else no demand row at all on 30/10."""
    from app.data import open_hours_override as oo
    monkeypatch.setattr(oo, "APPROVED_KEYS", (("2026-10-30", "S01", "FC1", 5.0, 2, {"S01.1": 20.0, "S01.2": 24.0}),))
    monkeypatch.setattr(oo, "current_scope_key", lambda conn=None: SCOPE)
    _seed()
    _drop_demand(["2026-10-29"] + ([] if with_row else ["2026-10-30"]), S01)
    _change(["2026-10-29", "2026-10-30", "2026-10-31"], ["2026-10-31"], key_sql=S01)
    if with_row:
        with db.tx() as c:
            c.execute("UPDATE demand_daily SET open_hours=NULL, open_hours_status=?, qty=5.0, n_orders=2, loaded_at=? "
                      "WHERE order_date='2026-10-30'" + S01, (oo.STATUS, oo.APPROVED_LOADED_AT))


@pytest.mark.parametrize("with_row", [True, False])
def test_open_hours_ready_counts_an_override_exactly_as_load_inputs(monkeypatch, with_row):
    """Review (lot G): the override is a value of a day only through its stored demand row. With the row, both checks
    pass (the 31/10 row takes the 30/10 override value); an approved key WITHOUT a demand row on its day is never applied
    (resolve: ROW_NOT_FOUND), so load_inputs has no value for 31/10 and open_hours_ready must say False too (True would
    start a retry that fails again)."""
    from app.data import open_hours_override as oo
    _override_s01_on_30_10(monkeypatch, with_row)
    with db.read() as c:
        res = oo.resolve(c, SCOPE, "2026-01-01", "2026-10-31")
        assert [a["business_date"] for a in res["applied"]] == (["2026-10-30"] if with_row else [])
        if not with_row:
            assert [x["not_applied_reason"] for x in res["not_applied"]] == ["ROW_NOT_FOUND"]
        try:
            inputs = data.load_inputs(c, SCOPE, D, 2)
            loads = True
        except errors.Sel2Error as e:
            assert e.code == OHI
            loads = False
        ready = sel2_jobs.open_hours_ready(c, D, lag_days=2, scope_key=SCOPE)
    assert loads is with_row and ready is loads
    if with_row:
        f = inputs.frame
        row = f[(f["sku_id"] == "S01") & (f["order_date"].astype(str).str[:10] == "2026-10-31")]
        assert row["open_hours"].tolist() == [24.0]                     # the override's maximum, carried to 31/10


def _many_missing(scope, n_keys, prefix):
    """n_keys series of `scope`: demand rows 28..31/10 (31/10 without open hours, status MISSING), the source calendar
    up to 30/10 - every row of 31/10 is filled from 30/10 within the lag."""
    tbl, seller = open_hours_source()
    dem, cal = [], []
    for i in range(n_keys):
        sku = f"{prefix}{i:05d}"
        for d in ("2026-10-28", "2026-10-29", "2026-10-30", "2026-10-31"):
            last = d == "2026-10-31"
            dem.append((scope, "BIGQUERY", d, sku, "FC1", 1.0, 1, "x", None if last else 8.0,
                        "MISSING" if last else "OK"))
            if not last:
                cal.append((tbl, seller, "FC1", sku, d, 8.0, 1, "x"))
    with db.tx() as c:
        c.executemany("INSERT INTO demand_daily(scope_key, data_source, order_date, sku_id, fc_id, qty, n_orders, "
                      "loaded_at, open_hours, open_hours_status) VALUES (?,?,?,?,?,?,?,?,?,?)", dem)
        c.executemany("INSERT INTO open_hours_daily(source_table, seller_code, fc_code, sku_code, open_date, "
                      "total_open_hours, n_items, loaded_at) VALUES (?,?,?,?,?,?,?,?)", cal)


def test_open_hours_ready_query_count_does_not_grow_with_the_missing_rows():
    """Reviewer (lot G): the check runs on the scheduler's thread - a fixed number of statements, never one per row."""
    small, large = "BIGQUERY:test.small", "BIGQUERY:test.large"
    _many_missing(small, 20, "A")
    _many_missing(large, 20000, "B")
    counts = {}
    with db.read() as c:
        assert sel2_jobs.open_hours_ready(c, D, lag_days=2, scope_key=small) is True       # warm-up (settings reads)
        for scope in (small, large):
            seen = []
            c.set_trace_callback(seen.append)
            try:
                assert sel2_jobs.open_hours_ready(c, D, lag_days=2, scope_key=scope) is True
            finally:
                c.set_trace_callback(None)
            counts[scope] = len(seen)
        assert data.load_inputs(c, large, D, 2).detail["open_hours_lag"]["rows_filled"] == 20000   # same verdict
    assert counts[small] == counts[large] and counts[large] < 50


def test_open_hours_ready_without_scope_or_rows_is_false():
    with db.read() as c:
        assert sel2_jobs.open_hours_ready(c, D, lag_days=2, scope_key=SCOPE) is False   # no demand row
        assert sel2_jobs.open_hours_ready(c, D, lag_days=2) is False                    # no active scope (DEMO, none)
