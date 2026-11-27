"""1.4.16 lot I: GET /api/spike-coverage (api/spike_coverage_routes.py), read only.

Integration with fakes: TestClient on the isolated temporary database (conftest); so_lines_cache rows, spike_flag_lines rows
and the marker are inserted by the tests, time is frozen through timeutil.set_now_override (2026-11-27 10:00 Vietnam, so the
data window is 2026-01-01 .. 2026-11-26). No BigQuery, no real data, no customer ids (placeholders only).
Covers: fresh full coverage (no warning and the figures), every warning (NO_MARKER, NO_FLAGS, PARTIAL, STALE, SHORT_HISTORY by
flags start and by cache span, LOW_SKU_COVERAGE) with its boundary, a damaged marker, flags of another scope ignored, a scope that
is not BigQuery / not configured, no text mentioning the full-history mode, and that the route writes nothing (row counts
unchanged and an SQLite authorizer that records every write action of every connection the request opens).
"""
import sqlite3
from datetime import date, datetime, timedelta

import pytest

from app import db, spike_lines, timeutil
from app import settings_service as ss
from app.api import spike_coverage_routes as sc
from app.timeutil import VN_TZ

SCOPE = "BIGQUERY:proj-x.ds_x.tbl_x"
OTHER = "BIGQUERY:proj-x.ds_x.other"
TODAY = date(2026, 11, 27)
CACHE_FIRST = TODAY - timedelta(days=spike_lines.CACHE_DAYS)         # 2026-04-30: the first day of a fresh cache
CACHE_LAST = TODAY - timedelta(days=1)
FULL_RUN = date(2026, 11, 1)                                         # the day of the first full run in these tests
FIRST_DAY = FULL_RUN - timedelta(days=spike_lines.CACHE_DAYS)        # the design's first flag day for that run
TABLES = ("job_runs", "audit_log", "sync_state", "settings_history", "spike_flag_lines", "so_lines_cache",
          "demand_excess_daily", "alerts")


@pytest.fixture(autouse=True)
def _frozen():
    timeutil.set_now_override(lambda: datetime(2026, 11, 27, 10, 0, tzinfo=VN_TZ))
    yield


@pytest.fixture
def bq(client):
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")
    ss.update("bigquery", {"project_id": "proj-x", "dataset_id": "ds_x", "source_table": "tbl_x"}, note="test")
    return client


def _days(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def _cache(scope=SCOPE, first=CACHE_FIRST, last=CACHE_LAST, skus=("S0",), fcs=("F0",)):
    """One cached line per day x FC x SKU."""
    rows = [(scope, str(d), fc, sku, "SO", "C", 1.0, 1, "x") for d in _days(first, last) for fc in fcs for sku in skus]
    with db.tx() as c:
        c.executemany("INSERT INTO so_lines_cache(scope_key, order_date, fc_code, sku_code, so_code, customer_id, qty, n_rows, "
                      "loaded_at) VALUES (?,?,?,?,?,?,?,?,?)", rows)


def _flags(scope=SCOPE, days=("2026-11-20",), computed_for="2026-11-27", skus=("S0",), fc="F0"):
    rows = [(scope, "v3", 180, d, fc, sku, "SO", "C", 10.0, None, 5.0, 3, 2.0, 7.0, 2, None, 2.0, 1, 0, 0, 0, 1, 0, 0, 0, 0,
             computed_for, "x") for d in days for sku in skus]
    with db.tx() as c:
        c.executemany("INSERT INTO spike_flag_lines(scope_key, logic, history_days, d, fc_code, sku_code, so_code, customer_id, "
                      "qty, group_code, min_qty, n_prev, cust_med, gap_med, n_gaps, next_day, kept, T1, T2, T4, T7, "
                      "n_signals_raw, exc_wholesale, exc_periodic, exc_demand, is_regular, computed_for, computed_at) VALUES "
                      "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def _mark(value, scope=SCOPE, raw=None):
    import json
    with db.tx() as c:
        c.execute("INSERT INTO sync_state(name, value_json, updated_at) VALUES (?, ?, 'x') ON CONFLICT(name) DO UPDATE "
                  "SET value_json=excluded.value_json", (spike_lines.FULL_MARK + scope, raw if raw is not None else json.dumps(value)))


def _fresh(last="2026-11-27", first_day=None, flag_days=("2026-11-20", "2026-06-10", "2026-04-20"), cache=True):
    """A healthy scope: a full run on 2026-11-01, flags up to last, a full cache."""
    _mark({"computed_for": str(FULL_RUN), "first_day": str(first_day or FIRST_DAY), "last_computed_for": last})
    _flags(days=flag_days, computed_for=last)
    if cache:
        _cache()


def _get(client) -> dict:
    r = client.get("/api/spike-coverage")
    assert r.status_code == 200, r.text
    return r.json()


def _codes(body) -> list[str]:
    return [w["code"] for w in body["warnings"]]


def _w(body, code) -> dict:
    return next(w for w in body["warnings"] if w["code"] == code)


def _count(table) -> int:
    with db.read() as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ------------------------------------------------------------------ the healthy case
def test_fresh_full_coverage_has_no_warning_and_the_figures(bq):
    _fresh()
    b = _get(bq)
    assert b["applicable"] is True and b["status"] == "OK" and b["warnings"] == []
    assert b["today"] == "2026-11-27" and b["scope"]["scope_key"] == SCOPE
    assert b["window"]["start"] == "2026-01-01" and b["window"]["end"] == "2026-11-26" and b["window"]["days"] == 330
    assert b["cache"]["first"] == str(CACHE_FIRST) and b["cache"]["last"] == str(CACHE_LAST)
    assert b["cache"]["span_days"] == 210 and b["cache"]["days_cached"] == 210 and b["cache"]["series"] == 1
    assert b["cache"]["days_in_flag_range"] == 210 and b["cache"]["designed_days"] == 210
    assert b["flags"] == {"first_day": "2026-04-20", "last_day": "2026-11-20", "days_with_flags": 3, "series": 1, "rows": 3,
                          "max_computed_for": "2026-11-27", "age_days": 0}
    assert b["marker"] == {"present": True, "readable": True, "computed_for": str(FULL_RUN), "first_day": str(FIRST_DAY),
                           "last_computed_for": "2026-11-27"}
    assert b["flags_state"]["state"] == "OK" and b["flags_state"]["partial"] is False
    cov = b["coverage"]
    assert cov["first_source"] == "MARKER" and cov["first_day"] == str(FIRST_DAY) and cov["last_day"] == "2026-11-26"
    assert cov["expected_first"] == str(FIRST_DAY) and cov["expected_pct"] == 100.0 and cov["cache_pct"] == 100.0
    inside = (date(2026, 11, 26) - FIRST_DAY).days + 1
    assert cov["window_pct"] == round(100.0 * inside / 330, 1)           # below 100 by design: informational only
    assert cov["sku_pct"] == 100.0
    assert b["thresholds"]["stale_days"] == sc.STALE_DAYS == 2


def test_days_without_flag_rows_are_not_a_gap(bq):
    """Flags exist only for flagged lines: three flag days over a 210-day range are as healthy as 200."""
    _fresh(flag_days=("2026-11-20",))
    b = _get(bq)
    assert b["warnings"] == [] and b["flags"]["days_with_flags"] == 1 and b["coverage"]["expected_pct"] == 100.0


# ------------------------------------------------------------------ each warning
def test_no_marker_and_no_flags_the_case_of_the_technicians_server(bq):
    _cache()
    b = _get(bq)
    assert b["status"] == "WARN" and _codes(b) == ["NO_MARKER", "NO_FLAGS"]
    assert {w["severity"] for w in b["warnings"]} == {"critical"}
    assert b["marker"]["present"] is False and b["flags"]["rows"] == 0 and b["flags"]["age_days"] is None
    assert b["flags_state"]["state"] == "NO_MARKER" and b["coverage"]["window_pct"] is None
    assert b["coverage"]["sku_pct"] == 0.0 and b["cache"]["days_cached"] == 210
    for w in b["warnings"]:
        assert w["message"]["vi"] and w["message"]["en"] and w["todo"]["vi"] and w["todo"]["en"]


def test_no_marker_but_flags_present_uses_the_flags_range(bq):
    _flags(days=("2026-06-01", "2026-11-20"))
    _cache()
    b = _get(bq)
    assert _codes(b) == ["NO_MARKER"]
    assert b["coverage"]["first_source"] == "FLAGS_MIN_D" and b["coverage"]["first_day"] == "2026-06-01"
    assert b["coverage"]["last_day"] == "2026-11-20"


def test_damaged_marker_is_reported_not_a_500(bq):
    _mark(None, raw="this is not json")
    _flags()
    _cache()
    b = _get(bq)
    assert _codes(b) == ["NO_MARKER"] and b["marker"]["readable"] is False
    assert _w(b, "NO_MARKER")["params"]["marker_readable"] is False
    _mark(None, raw="[1, 2]")                       # valid JSON but not an object
    b = _get(bq)
    assert _codes(b) == ["NO_MARKER"] and b["marker"]["readable"] is False


def test_partial_flags(bq):
    _fresh(last="2026-11-25")
    with db.tx() as c:
        c.execute("UPDATE spike_flag_lines SET computed_for='2026-11-27' WHERE d='2026-11-20'")    # written after the marker
    b = _get(bq)
    assert _codes(b) == ["PARTIAL"] and _w(b, "PARTIAL")["severity"] == "critical"
    assert b["flags_state"]["state"] == "PARTIAL" and b["flags_state"]["partial"] is True
    assert b["flags_state"]["marker_last"] == "2026-11-25" and b["flags_state"]["max_computed_for"] == "2026-11-27"


@pytest.mark.parametrize("last,warns", [("2026-11-27", False), ("2026-11-26", False), ("2026-11-25", False),
                                        ("2026-11-24", True), ("2026-11-10", True)])
def test_stale_boundary(bq, last, warns):
    _fresh(last=last, flag_days=("2026-06-10", "2026-04-20"))        # every flag day is before the run day
    b = _get(bq)
    age = (TODAY - date.fromisoformat(last)).days
    assert b["flags"]["age_days"] == age
    assert ("STALE" in _codes(b)) is warns and _codes(b) in ([], ["STALE"])
    if warns:
        w = _w(b, "STALE")
        assert w["severity"] == "warning" and w["params"] == {"age_days": age, "limit_days": 2}
        assert str(age) in w["message"]["vi"] and str(age) in w["message"]["en"]


@pytest.mark.parametrize("late,warns", [(0, False), (7, False), (8, True), (90, True)])
def test_short_history_flags_start_boundary(bq, late, warns):
    _fresh(first_day=FIRST_DAY + timedelta(days=late))
    b = _get(bq)
    assert ("SHORT_HISTORY" in _codes(b)) is warns and _codes(b) in ([], ["SHORT_HISTORY"])
    if warns:
        s = _w(b, "SHORT_HISTORY")["params"]["short"]
        assert s == [{"what": "FLAGS_START", "first_day": str(FIRST_DAY + timedelta(days=late)), "expected_first": str(FIRST_DAY),
                      "late_days": late}]
        assert b["coverage"]["expected_pct"] < 100.0


def test_short_history_is_judged_against_the_design_not_the_window_start(bq):
    """The window starts on 2026-01-01 but a cache of 210 days cannot give flags before the first full run's first day."""
    _fresh()
    b = _get(bq)
    assert b["coverage"]["window_pct"] < 100.0 and "SHORT_HISTORY" not in _codes(b)


def test_short_history_cache_span(bq):
    _fresh(cache=False)
    _cache(first=CACHE_LAST - timedelta(days=99))                    # 100 days of a 210-day design
    b = _get(bq)
    assert _codes(b) == ["SHORT_HISTORY"]
    assert _w(b, "SHORT_HISTORY")["params"]["short"] == [{"what": "CACHE_SPAN", "span_days": 100, "designed_days": 210}]
    assert b["cache"]["span_days"] == 100


def test_short_history_cache_span_boundary(bq):
    _fresh(cache=False)
    _cache(first=CACHE_LAST - timedelta(days=167))                   # 168 days = 80 % of 210: not shorter (168.0 < 168.0 is false)
    assert _codes(_get(bq)) == []


def test_empty_cache_is_short_history(bq):
    _fresh(cache=False)
    b = _get(bq)
    assert _codes(b) == ["SHORT_HISTORY"] and b["cache"]["span_days"] == 0 and b["cache"]["first"] is None
    assert b["cache"]["series"] == 0 and b["coverage"]["cache_pct"] is None and b["coverage"]["sku_pct"] is None


def test_low_sku_coverage_and_its_boundary(bq):
    _fresh(cache=False, flag_days=("2026-11-20",))
    _cache(skus=tuple(f"S{i:03d}" for i in range(120)))
    b = _get(bq)                                                     # 1 flagged SKU x kho of 120 cached (< 5 %)
    assert _codes(b) == ["LOW_SKU_COVERAGE"] and b["cache"]["series"] == 120 and b["flags"]["series"] == 1
    assert _w(b, "LOW_SKU_COVERAGE")["params"]["flagged"] == 1 and _w(b, "LOW_SKU_COVERAGE")["params"]["cached"] == 120
    _flags(days=("2026-11-21",), skus=tuple(f"S{i:03d}" for i in range(1, 7)))     # now 7 of 120 = 5.8 % (> 5 %)
    b = _get(bq)
    assert b["flags"]["series"] == 7 and b["coverage"]["sku_pct"] == 5.8 and "LOW_SKU_COVERAGE" not in _codes(b)


def test_low_sku_not_judged_on_a_small_scope(bq):
    _fresh(cache=False, flag_days=("2026-11-20",))
    _cache(skus=tuple(f"S{i:02d}" for i in range(50)))               # 50 < 100 cached SKU x kho, 1 flagged
    assert _codes(_get(bq)) == []


def test_several_fc_are_counted_as_separate_series(bq):
    _fresh(cache=False)
    _cache(skus=("A", "B"), fcs=("F1", "F2", "F3"))
    assert _get(bq)["cache"]["series"] == 6


def test_series_count_capped_by_max_fc_is_flagged_truncated_and_not_judged(bq, monkeypatch):
    """Review (lot I): more fc_code than MAX_FC -> the cached SKU x kho number is a lower bound: truncated, no sku_pct and
    no LOW_SKU_COVERAGE judged on it (it would compare the flags of every FC with the cache of some)."""
    _fresh(cache=False, flag_days=("2026-11-20",))
    _cache(skus=tuple(f"S{i:03d}" for i in range(120)), fcs=("F0", "F1", "F2"))     # 360 cached, 1 flagged (< 5 %)
    b = _get(bq)
    assert b["cache"]["truncated"] is False and b["cache"]["series"] == 360 and "LOW_SKU_COVERAGE" in _codes(b)
    monkeypatch.setattr(sc, "MAX_FC", 2)
    b = _get(bq)
    assert b["cache"]["truncated"] is True and b["cache"]["series"] == 240
    assert b["coverage"]["sku_pct"] is None and "LOW_SKU_COVERAGE" not in _codes(b)
    monkeypatch.setattr(sc, "MAX_FC", 3)                                            # exactly MAX_FC fc_code: complete
    b = _get(bq)
    assert b["cache"]["truncated"] is False and b["cache"]["series"] == 360 and "LOW_SKU_COVERAGE" in _codes(b)


def test_flag_counts_keep_only_the_logic_and_history_the_model_reads(bq):
    """Review (lot I): rows of another history_days (not read by spike.read_flags) are not counted. Another logic cannot
    be stored (0013: CHECK logic IN ('v3')), so only the history_days half is built; the route's logic filter stays."""
    from app.ml.sel2 import spike
    assert (spike.LOGIC, spike.HISTORY_DAYS) == ("v3", 180)                         # what _flags writes
    _fresh(flag_days=("2026-11-20",))
    cols = ("fc_code, so_code, customer_id, qty, group_code, min_qty, n_prev, cust_med, gap_med, n_gaps, next_day, kept, T1, "
            "T2, T4, T7, n_signals_raw, exc_wholesale, exc_periodic, exc_demand, is_regular, computed_at")
    with db.tx() as c:
        for logic, hist in (("v3", 90), ("v3", 365)):
            c.execute(f"INSERT INTO spike_flag_lines(scope_key, logic, history_days, d, sku_code, computed_for, {cols}) "
                      f"SELECT scope_key, ?, ?, '2026-03-01', 'OLD', '2026-03-02', {cols} FROM spike_flag_lines "
                      "WHERE scope_key=? AND logic='v3' AND history_days=180", (logic, hist, SCOPE))
    b = _get(bq)
    assert b["flags"] == {"first_day": "2026-11-20", "last_day": "2026-11-20", "days_with_flags": 1, "series": 1, "rows": 1,
                          "max_computed_for": "2026-11-27", "age_days": 0}
    assert b["warnings"] == []


def test_flags_and_cache_of_another_scope_are_ignored(bq):
    _fresh()
    _flags(scope=OTHER, days=("2026-01-05",), computed_for="2026-05-01", skus=("X1", "X2"))
    _cache(scope=OTHER, first=date(2026, 1, 1), last=date(2026, 1, 3), skus=("X1", "X2"))
    _mark({"computed_for": "2026-05-01", "first_day": "2026-01-01", "last_computed_for": "2026-05-01"}, scope=OTHER)
    b = _get(bq)
    assert b["warnings"] == [] and b["flags"]["rows"] == 3 and b["cache"]["days_cached"] == 210 and b["cache"]["series"] == 1


# ------------------------------------------------------------------ scope not applicable
def test_not_bigquery_is_a_clean_not_applicable_answer(client):
    for src in ("DEMO", "MANUAL_IMPORT"):
        ss.update("general", {"active_source": src}, note="test")
        b = _get(client)
        assert b["applicable"] is False and b["status"] == "NOT_APPLICABLE" and b["reason"] == "NOT_BIGQUERY"
        assert b["source"] == src and b["warnings"] == [] and b["message"]["vi"] and b["message"]["en"]


def test_bigquery_without_a_table_is_not_applicable_too(client):
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")           # dataset_id / source_table are empty by default
    b = _get(client)
    assert b["applicable"] is False and b["reason"] == "NO_SCOPE" and b["detail"] == "BQ_NOT_CONFIGURED" and b["warnings"] == []


# ------------------------------------------------------------------ texts
def test_every_warning_has_both_languages_and_never_mentions_the_full_history_mode(bq):
    _mark({"computed_for": str(FULL_RUN), "first_day": "2026-09-01", "last_computed_for": "2026-11-10"})
    _flags(days=("2026-11-05",), computed_for="2026-11-27")                                    # partial + short
    _cache(first=CACHE_LAST - timedelta(days=50))
    seen = {}
    first = _get(bq)
    seen.update({w["code"]: w for w in first["warnings"]})
    with db.tx() as c:
        c.execute("UPDATE spike_flag_lines SET computed_for='2026-11-10'")                    # no longer partial, now stale
    seen.update({w["code"]: w for w in _get(bq)["warnings"]})
    assert set(seen) == {"PARTIAL", "STALE", "SHORT_HISTORY"}
    blob = " ".join(w["message"]["vi"] + w["message"]["en"] + w["todo"]["vi"] + w["todo"]["en"] for w in seen.values())
    assert "--initial" not in blob and "initial" not in blob.lower()
    for w in seen.values():
        assert w["severity"] in ("critical", "warning")
        assert w["message"]["code"] == f"SPIKE_COVERAGE_{w['code']}"
        assert all(w["message"][k].strip() and w["todo"][k].strip() for k in ("vi", "en"))


# ------------------------------------------------------------------ read only
def test_route_writes_nothing(bq, monkeypatch):
    _fresh()
    _flags(days=("2026-11-21",), computed_for="2026-11-29")           # partial: the busiest branch
    writes: list[int] = []
    banned = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE, sqlite3.SQLITE_CREATE_TABLE,
              sqlite3.SQLITE_CREATE_INDEX, sqlite3.SQLITE_CREATE_VIEW, sqlite3.SQLITE_CREATE_TRIGGER, sqlite3.SQLITE_DROP_TABLE,
              sqlite3.SQLITE_DROP_INDEX, sqlite3.SQLITE_DROP_VIEW, sqlite3.SQLITE_DROP_TRIGGER, sqlite3.SQLITE_ALTER_TABLE,
              sqlite3.SQLITE_CREATE_TEMP_TABLE, sqlite3.SQLITE_CREATE_TEMP_INDEX, sqlite3.SQLITE_CREATE_TEMP_VIEW,
              sqlite3.SQLITE_CREATE_TEMP_TRIGGER}
    orig = db.connect

    def spying(*a, **k):
        c = orig(*a, **k)
        c.set_authorizer(lambda action, *_: (writes.append(action) if action in banned else None) or sqlite3.SQLITE_OK)
        return c

    before = {t: _count(t) for t in TABLES}
    monkeypatch.setattr(db, "connect", spying)
    b = _get(bq)
    monkeypatch.setattr(db, "connect", orig)
    assert "PARTIAL" in _codes(b)
    assert writes == []
    assert {t: _count(t) for t in TABLES} == before


def test_route_runs_on_a_query_only_connection(bq, monkeypatch):
    """The facts are read after PRAGMA query_only=ON: a write attempt on that connection would fail."""
    _fresh()
    seen = []
    orig = sc._facts

    def spying(c, sk, today):
        out = orig(c, sk, today)
        seen.append(c.execute("PRAGMA query_only").fetchone()[0])
        return out

    monkeypatch.setattr(sc, "_facts", spying)
    _get(bq)
    assert seen == [1]
