"""Holiday effect: connector.fetch_daily_agg (read-only day x FC x SKU aggregate, may read before the data window) and
the history cache holiday/history.py (history.sqlite). Unit / integration with fakes: fake BigQuery client, temporary
files, no network, no live data."""
import re
import sqlite3
from collections import namedtuple
from datetime import date, timedelta

import pandas as pd
import pytest

from app import paths
from app import settings_service as ss
from app.bq import connector
from app.holiday import history
from app.messages import AppError
from fake_bq import FakeBQ

MAPPING = {"order_id": {"column": "order_id", "usage": "OPTIONAL"},
           "created_at": {"column": "created_at", "usage": "REQUIRED"},
           "sku_id": {"column": "sku", "usage": "REQUIRED"}, "fc_id": {"column": "warehouse", "usage": "REQUIRED"},
           "order_qty": {"column": "qty", "usage": "REQUIRED"}}
KEYS = [("S1", "FC1"), ("S2", "FC1"), ("S3", "FC2")]
Usage = namedtuple("Usage", "total used free")


def _configure(**extra):
    ss.update("bigquery", {"dataset_id": "sales", "source_table": "orders", "location": "asia-southeast1",
                           "field_mapping": MAPPING, "customer_id_column": "customer", **extra})
    ss.update("general", {"active_source": "BIGQUERY"})
    ss.update("data_policy", {"window_start_date": "2026-01-01"})


def _rows(start: date, end: date, base: float = 1.0, skip=()) -> list[dict]:
    out, d = [], start
    while d <= end:
        if d not in skip:
            for i, (sku, fc) in enumerate(KEYS):
                out.append({"order_date": d, "fc_code": fc, "sku_code": sku, "qty": base + i, "n_orders": i + 1})
        d += timedelta(days=1)
    return out


def _fake(base: float = 1.0, **kw):
    def resp(cfg):
        p = {n: v for n, _t, v in cfg["params"]}
        return _rows(p["start"], p["end"], base)
    f = FakeBQ(responses={"holiday_daily_agg": resp}, **kw)
    connector.set_client_factory(f)
    return f


@pytest.fixture(autouse=True)
def plenty_of_disk(monkeypatch):
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))


@pytest.fixture
def hp(tmp_path):
    return tmp_path / "le" / "history.sqlite"


def _fetch(base: float = 1.0, skip=(), fail_after_batches=None, calls=None, scale: float = 1.0, floors=None):
    """A fake fetch_daily_agg with the same contract (dry run, sink of 5-tuples in batches of 2 rows); qty x scale;
    floors collects the ignore_read_floor of every call."""
    def f(start, end, sink=None, dry_run_only=False, ignore_read_floor=False):
        if calls is not None:
            calls.append(dry_run_only)
        if floors is not None:
            floors.append(ignore_read_floor)
        if dry_run_only:
            return {"estimated_bytes": 3_710_000_000, "cap_bytes": 5_000_000_000}
        rows = [(str(r["order_date"]), r["fc_code"], r["sku_code"], r["qty"] * scale, r["n_orders"])
                for r in _rows(start, end, base, skip)]
        for n, i in enumerate(range(0, len(rows), 2)):
            if fail_after_batches is not None and n >= fail_after_batches:
                raise RuntimeError("network lost")
            sink(rows[i:i + 2])
        return {"rows": len(rows), "qty": sum(r[3] for r in rows)}
    return f


def _daily(p):
    c = sqlite3.connect(str(p))
    try:
        return c.execute("SELECT order_date, fc_code, sku_code, qty, n_orders FROM daily ORDER BY 1, 2, 3").fetchall()
    finally:
        c.close()


def _loads(p):
    c = sqlite3.connect(str(p))
    try:
        return c.execute("SELECT status, rows, range_start, range_end, note FROM loads ORDER BY load_id").fetchall()
    finally:
        c.close()


# ------------------------------------------------------------------ connector.fetch_daily_agg
def test_daily_agg_sql_groups_the_so_lines_read_only_with_date_parameters():
    _configure()
    sql = connector._daily_agg_sql(ss.get("bigquery"))
    assert "COUNT(DISTINCT NULLIF(so_code, ''))" in sql and "GROUP BY 1, 2, 3" in sql and "SUM(qty) AS qty" in sql
    assert "@start" in sql and "@end" in sql
    assert connector._lines_sql(ss.get("bigquery")) in sql            # same filters / exclusions as the D-1 demand
    assert "orders" in sql and "demand_planing_lightgbm" not in sql   # the configured relation, no table name in code
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE)\s", sql.upper())


def test_dry_run_first_then_one_query_capped_and_not_clipped_to_the_window():
    _configure()
    f = _fake(bytes_=3_710_000_000)
    got = []
    r = connector.fetch_daily_agg(date(2024, 12, 1), date(2024, 12, 3), got.extend, ignore_read_floor=True)
    assert len(f.queries) == 2 and f.queries[0][1]["dry_run"] and not f.queries[1][1]["dry_run"]
    assert all(q[0].startswith("-- df:holiday_daily_agg") for q in f.queries)
    p = {n: v for n, _t, v in f.queries[1][1]["params"]}
    assert p == {"start": date(2024, 12, 1), "end": date(2024, 12, 3)}   # before window_start_date 2026-01-01
    assert f.queries[1][1]["maximum_bytes_billed"] == r["cap_bytes"] == connector.LINES_MAX_BYTES
    assert r["window"] == {"start": "2024-12-01", "end": "2024-12-03"} and r["estimated_bytes"] == 3_710_000_000
    assert r["rows"] == len(got) == 9 and r["qty"] == pytest.approx(3 * (1 + 2 + 3))
    assert got[0] == ("2024-12-01", "FC1", "S1", 1.0, 1) and all(len(t) == 5 for t in got)


def test_read_floor_kept_by_default_and_reversed_range_reads_nothing():
    _configure()
    f = _fake()
    r = connector.fetch_daily_agg(date(2025, 12, 30), date(2026, 1, 2), lambda b: None)          # default: clipped
    assert r["window"]["start"] == "2026-01-01" and r["rows"] == 2 * 3
    f = _fake()
    r = connector.fetch_daily_agg(date(2025, 12, 30), date(2026, 1, 2), lambda b: None, ignore_read_floor=True)
    assert r["window"]["start"] == "2025-12-30" and r["rows"] == 4 * 3                     # only when asked
    f = _fake()
    r = connector.fetch_daily_agg(date(2026, 1, 3), date(2026, 1, 2), lambda b: None, ignore_read_floor=True)
    assert r["rows"] == 0 and len(f.queries) == 1 and f.queries[0][1]["dry_run"]


def test_refused_above_the_cap_after_the_dry_run_only():
    _configure()
    f = _fake(bytes_=connector.LINES_MAX_BYTES + 1)
    with pytest.raises(AppError) as e:
        connector.fetch_daily_agg(date(2025, 1, 1), date(2025, 1, 31), lambda b: None, ignore_read_floor=True)
    assert e.value.code == "BQ_QUERY_TOO_EXPENSIVE" and len(f.queries) == 1 and f.queries[0][1]["dry_run"]
    ss.update("bigquery", {"maximum_bytes_billed": 1_000_000_000})          # the smaller limit wins
    f = _fake(bytes_=2_000_000_000)
    with pytest.raises(AppError):
        connector.fetch_daily_agg(date(2025, 1, 1), date(2025, 1, 31), lambda b: None, ignore_read_floor=True)
    f = _fake(bytes_=10)
    r = connector.fetch_daily_agg(date(2025, 1, 1), date(2025, 1, 1), dry_run_only=True, ignore_read_floor=True)
    assert r["cap_bytes"] == 1_000_000_000 and r["rows"] == 0 and len(f.queries) == 1


def test_rows_streamed_page_by_page(monkeypatch):
    _configure()
    monkeypatch.setattr(connector, "LINES_PAGE_ROWS", 4)
    _fake()
    batches = []
    r = connector.fetch_daily_agg(date(2025, 1, 1), date(2025, 1, 3), batches.append, ignore_read_floor=True)
    assert [len(b) for b in batches] == [4, 4, 1] and r["rows"] == 9


# ------------------------------------------------------------------ paths.holiday_dir
def test_holiday_dir_under_the_data_folder_or_the_trial_override(monkeypatch, data_dir, tmp_path):
    monkeypatch.delenv("DF_HOLIDAY_DIR", raising=False)
    assert paths.holiday_dir() == data_dir.resolve() / "le-tet" and paths.holiday_dir().is_dir()
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "trial" / "le"))
    assert paths.holiday_dir() == tmp_path / "trial" / "le" and (tmp_path / "trial" / "le").is_dir()
    assert history.history_path() == tmp_path / "trial" / "le" / "history.sqlite"


def test_never_the_application_database(data_dir):
    for p in (data_dir / "x" / "app.db", paths.db_path()):
        with pytest.raises(AppError) as e:
            history.open_history(p)
        assert e.value.code == "HOLIDAY_HISTORY_PATH_INVALID"
    with pytest.raises(AppError):
        history.load_range(date(2025, 1, 1), date(2025, 1, 2), path=paths.db_path(), fetch=_fetch())


# ------------------------------------------------------------------ history.load_range
def test_open_history_creates_the_schema_in_wal(hp):
    c = history.open_history(hp)
    try:
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"daily", "loads", "meta", "stage_daily"} <= names
        assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "1"
    finally:
        c.close()


def test_load_is_idempotent_and_replaces_only_its_range(hp):
    r = history.load_range(date(2025, 1, 1), date(2025, 1, 10), path=hp, fetch=_fetch())
    assert r["rows"] == 30 and r["estimated_bytes"] == 3_710_000_000 and not r["rows_outside_range"]
    first = _daily(hp)
    history.load_range(date(2025, 1, 1), date(2025, 1, 10), path=hp, fetch=_fetch())
    assert _daily(hp) == first                                         # loaded twice: not doubled
    history.load_range(date(2025, 1, 4), date(2025, 1, 5), path=hp, fetch=_fetch(base=100.0, skip={date(2025, 1, 5)}))
    after = _daily(hp)
    assert len(after) == 27                                            # 05/01 empty at the source -> removed
    assert {r for r in after if r[0] not in ("2025-01-04",)} == {r for r in first if r[0] not in ("2025-01-04", "2025-01-05")}
    assert [r[3] for r in after if r[0] == "2025-01-04"] == [100.0, 101.0, 102.0]
    assert [s[0] for s in _loads(hp)] == ["OK", "OK", "OK"] and _loads(hp)[2][1] == 3


def test_failure_mid_stream_rolls_back_and_records_failed(hp):
    history.load_range(date(2025, 1, 1), date(2025, 1, 5), path=hp, fetch=_fetch())
    before = _daily(hp)
    with pytest.raises(RuntimeError):
        history.load_range(date(2025, 1, 1), date(2025, 1, 5), path=hp, fetch=_fetch(base=9.0, fail_after_batches=3))
    assert _daily(hp) == before
    c = sqlite3.connect(str(hp))
    try:
        assert c.execute("SELECT COUNT(*) FROM stage_daily").fetchone()[0] == 0
    finally:
        c.close()
    assert _loads(hp)[-1][0] == "FAILED" and _loads(hp)[-1][4] == "RuntimeError"


def test_growth_above_the_limit_stops_and_rolls_back(hp):
    history.load_range(date(2025, 1, 1), date(2025, 1, 2), path=hp, fetch=_fetch())
    before = _daily(hp)
    with pytest.raises(AppError) as e:
        history.load_range(date(2025, 1, 1), date(2025, 3, 31), path=hp, max_new_bytes=1, fetch=_fetch(base=5.0))
    assert e.value.code == "HOLIDAY_HISTORY_GROWTH_LIMIT"
    assert _daily(hp) == before and _loads(hp)[-1][0] == "FAILED" and _loads(hp)[-1][4] == "HOLIDAY_HISTORY_GROWTH_LIMIT"


def test_refused_below_the_free_space_threshold_before_any_read(hp, monkeypatch):
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 36 * 1024 ** 3))
    calls = []
    with pytest.raises(AppError) as e:
        history.load_range(date(2025, 1, 1), date(2025, 1, 2), path=hp, fetch=_fetch(calls=calls))
    assert e.value.code == "HOLIDAY_HISTORY_DISK_SPACE" and e.value.params["need_gb"] == 37.0
    assert calls == [] and not hp.exists()


def test_dry_run_only_writes_nothing(hp):
    calls = []
    r = history.load_range(date(2025, 1, 1), date(2025, 1, 2), path=hp, dry_run_only=True, fetch=_fetch(calls=calls))
    assert calls == [True] and r["estimated_bytes"] == 3_710_000_000 and r["dry_run"] and not hp.exists()


def test_load_through_the_connector_with_a_fake_client(hp):
    _configure()
    f = _fake(bytes_=3_710_000_000)
    r = history.load_range(date(2024, 12, 30), date(2025, 1, 2), path=hp)
    assert r["rows"] == 12 and r["rows_read"] == 12
    assert [q[1]["dry_run"] for q in f.queries] == [True, True, False]     # load_range dry run, fetch dry run, query
    assert _daily(hp)[0] == ("2024-12-30", "FC1", "S1", 1.0, 1)


def test_load_range_asks_the_connector_to_read_before_the_window(hp):
    floors = []
    history.load_range(date(2025, 1, 1), date(2025, 1, 2), path=hp, fetch=_fetch(floors=floors))
    assert floors == [True, True]                                      # dry run and read: explicit, never the default


def test_empty_answer_is_refused_and_leaves_daily_unchanged(hp):
    with pytest.raises(AppError) as e:                                 # fresh file: nothing stored yet
        history.load_range(date(2025, 1, 1), date(2025, 1, 2), path=hp, fetch=_fetch(skip={date(2025, 1, 1),
                                                                                          date(2025, 1, 2)}))
    assert e.value.code == "HOLIDAY_HISTORY_EMPTY" and _daily(hp) == []
    history.load_range(date(2025, 1, 1), date(2025, 1, 5), path=hp, fetch=_fetch())
    before = _daily(hp)
    with pytest.raises(AppError) as e:
        history.load_range(date(2025, 1, 1), date(2025, 1, 5), path=hp, fetch=_fetch(skip=set(
            date(2025, 1, d) for d in range(1, 6))))
    assert e.value.code == "HOLIDAY_HISTORY_EMPTY" and _daily(hp) == before
    st = _loads(hp)
    assert [x[0] for x in st] == ["FAILED", "OK", "FAILED"]
    assert st[-1][4].startswith("HOLIDAY_HISTORY_EMPTY: rows=0") and st[-1][1] is None
    c = sqlite3.connect(str(hp))
    try:
        assert c.execute("SELECT COUNT(*) FROM stage_daily").fetchone()[0] == 0
    finally:
        c.close()


def test_answer_below_half_of_the_stored_days_is_refused(hp):
    history.load_range(date(2025, 1, 1), date(2025, 1, 10), path=hp, fetch=_fetch())
    before = _daily(hp)
    # 08..20: only 08..10 were loaded; their new total is 40 % of the stored one -> refused, nothing written
    with pytest.raises(AppError) as e:
        history.load_range(date(2025, 1, 8), date(2025, 1, 20), path=hp, fetch=_fetch(scale=0.4))
    assert e.value.code == "HOLIDAY_HISTORY_EMPTY" and e.value.params["stored_qty"] == pytest.approx(18.0)
    assert _daily(hp) == before and _loads(hp)[-1][0] == "FAILED" and "stored 18" in _loads(hp)[-1][4]
    # 60 % of the stored days: a source correction, accepted
    r = history.load_range(date(2025, 1, 8), date(2025, 1, 20), path=hp, fetch=_fetch(scale=0.6))
    assert r["rows"] == 13 * 3 and _loads(hp)[-1][0] == "OK"
    # days never loaded before are not compared: any non-empty answer is accepted
    history.load_range(date(2025, 2, 1), date(2025, 2, 3), path=hp, fetch=_fetch(scale=0.01))
    assert _loads(hp)[-1][0] == "OK"


def test_running_loads_older_than_six_hours_marked_abandoned(hp):
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    c = history.open_history(hp)
    try:
        for h in (7, 1):
            c.execute("INSERT INTO loads(started_at, range_start, range_end, status) VALUES (?, '2025-01-01', "
                      "'2025-01-02', 'RUNNING')", ((now - timedelta(hours=h)).isoformat(timespec="seconds"),))
    finally:
        c.close()
    history.open_history(hp).close()
    st = _loads(hp)
    assert [x[0] for x in st] == ["ABANDONED", "RUNNING"] and st[0][4] == "no end recorded"


# ------------------------------------------------------------------ readers
def test_coverage_monthly_totals_and_frame(hp):
    history.load_range(date(2025, 1, 30), date(2025, 2, 2), path=hp, fetch=_fetch(skip={date(2025, 1, 31)}))
    cov = history.coverage(hp)
    assert cov == {"min_date": "2025-01-30", "max_date": "2025-02-02", "n_days": 3, "n_rows": 9,
                   "missing_days": ["2025-01-31"]}
    assert history.monthly_totals(hp) == [("2025-01", 3, 6.0, 6), ("2025-02", 6, 12.0, 12)]
    df = history.read_frame(hp, date(2025, 2, 1), "2025-02-01")
    assert len(df) == 3 and pd.api.types.is_datetime64_any_dtype(df["date"])
    assert list(df.columns) == ["order_date", "fc_code", "sku_code", "qty", "n_orders", "date"]
    assert df["date"].iloc[0] == pd.Timestamp("2025-02-01") and df["qty"].tolist() == [1.0, 2.0, 3.0]
    assert len(history.read_frame(hp)) == 9


def test_readers_never_create_the_file(hp):
    with pytest.raises(FileNotFoundError):
        history.coverage(hp)
    assert not hp.exists()
