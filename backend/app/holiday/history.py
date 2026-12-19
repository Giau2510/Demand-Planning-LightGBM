"""Holiday effect: the day x FC x SKU history cache <data>\\le-tet\\history.sqlite (paths.holiday_dir()).

A separate SQLite file, NEVER app.db: it holds the BigQuery aggregate of connector.fetch_daily_agg (the same filters
and exclusions as the D-1 demand) for learning the holiday factors only, including days before
data_policy.window_start_date (owner approval 19/12/2026). It is a cache the job can rebuild from the source; nothing
here feeds SEL2 training, the data window or the official numbers.

Tables: daily (one row = order day x FC x SKU), loads (one row per load, OK / FAILED / RUNNING / ABANDONED), meta
(key / value), stage_daily (staging of the load being read, empty between loads). A load reads the whole range into
stage_daily, then in ONE transaction deletes the daily rows of [start, end] and inserts the staged rows: loading the
same range again never doubles a row, rows outside the range are never touched, and a failure leaves daily unchanged.
A source answer that looks broken never replaces stored days: no row at all, or (when earlier OK loads cover some of
the days) a total quantity below MIN_QTY_SHARE of the stored total of those days -> FAILED, HOLIDAY_HISTORY_EMPTY,
daily untouched. A RUNNING load older than ABANDONED_AFTER (its process was killed) is marked ABANDONED at the next
open."""
from __future__ import annotations

import logging
import shutil
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from .. import paths
from ..messages import AppError
from ..timeutil import now_iso, now_utc, parse_iso

log = logging.getLogger("df.holiday")

FILE_NAME = "history.sqlite"
SCHEMA_VERSION = "1"
MIN_QTY_SHARE = 0.5                     # new total of already loaded days below this share of the stored one -> refused
ABANDONED_AFTER = timedelta(hours=6)    # a RUNNING load older than this is ABANDONED (its process is gone)
_COLS = "order_date TEXT NOT NULL, fc_code TEXT NOT NULL, sku_code TEXT NOT NULL, qty REAL, n_orders INTEGER"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS daily ({_COLS}, PRIMARY KEY (order_date, fc_code, sku_code)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS stage_daily ({_COLS}, PRIMARY KEY (order_date, fc_code, sku_code)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS loads (
  load_id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT, range_start TEXT, range_end TEXT,
  rows INTEGER, qty REAL, estimated_bytes INTEGER, status TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def history_path() -> Path:
    return paths.holiday_dir() / FILE_NAME


def _path(path) -> Path:
    p = Path(path) if path else history_path()
    if p.name.lower().startswith("app.db"):
        raise AppError("HOLIDAY_HISTORY_PATH_INVALID", 400, detail=str(p))
    try:
        live = paths.db_path()
    except Exception:  # noqa: BLE001 - no resolvable data folder: nothing to compare with
        live = None
    if live is not None and p.resolve() == live.resolve():
        raise AppError("HOLIDAY_HISTORY_PATH_INVALID", 400, detail=str(p))
    return p


def open_history(path=None) -> sqlite3.Connection:
    """Open (create when missing) the history file: WAL, schema created, autocommit (explicit BEGIN for writes);
    RUNNING loads started more than ABANDONED_AFTER ago are marked ABANDONED."""
    p = _path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=30000")
    c.executescript(SCHEMA)
    c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
    _mark_abandoned(c)
    return c


def _mark_abandoned(c) -> int:
    """RUNNING loads older than ABANDONED_AFTER (or with an unreadable start time) -> ABANDONED (note kept)."""
    limit = now_utc() - ABANDONED_AFTER
    old = []
    for load_id, started in c.execute("SELECT load_id, started_at FROM loads WHERE status='RUNNING'").fetchall():
        try:
            t = parse_iso(started)
        except (TypeError, ValueError):
            t = None
        if t is None or t < limit:
            old.append(load_id)
    for load_id in old:
        c.execute("UPDATE loads SET status='ABANDONED', finished_at=?, note=COALESCE(note, 'no end recorded') "
                  "WHERE load_id=? AND status='RUNNING'", (now_iso(), load_id))
    return len(old)


def _merged(ranges) -> list[tuple[str, str]]:
    """Sorted (start, end) ISO-day intervals merged where they overlap or touch."""
    out = []
    for s, e in sorted(ranges):
        if out and date.fromisoformat(s) <= date.fromisoformat(out[-1][1]) + timedelta(days=1):
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def _check_answer(c, start: date, end: date) -> None:
    """Refuse a staged answer that looks broken (see the module docstring); raises HOLIDAY_HISTORY_EMPTY."""
    s, e = str(start), str(end)
    n_new, = c.execute("SELECT COUNT(*) FROM stage_daily WHERE order_date BETWEEN ? AND ?", (s, e)).fetchone()
    if not n_new:
        raise AppError("HOLIDAY_HISTORY_EMPTY", 409, detail=f"rows=0 for {s}..{e}", rows=0)
    seen = _merged((max(a, s), min(b, e)) for a, b in c.execute(
        "SELECT range_start, range_end FROM loads WHERE status='OK' AND range_start <= ? AND range_end >= ?", (e, s)))
    if not seen:
        return
    where = " OR ".join("order_date BETWEEN ? AND ?" for _ in seen)
    args = [x for r in seen for x in r]
    old, = c.execute(f"SELECT COALESCE(SUM(qty), 0) FROM daily WHERE {where}", args).fetchone()
    new, = c.execute(f"SELECT COALESCE(SUM(qty), 0) FROM stage_daily WHERE {where}", args).fetchone()
    if old > 0 and new < MIN_QTY_SHARE * old:
        raise AppError("HOLIDAY_HISTORY_EMPTY", 409, detail=f"qty {new:g} < {MIN_QTY_SHARE:g} x stored {old:g} over "
                       f"{len(seen)} loaded range(s) of {s}..{e}", qty=new, stored_qty=old)


def _open_ro(path) -> sqlite3.Connection:
    p = _path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    return sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True)


def _size(p: Path) -> int:
    return sum(f.stat().st_size for f in (p, Path(str(p) + "-wal")) if f.exists())


def _check_disk(p: Path, min_free_gb: float) -> float:
    free_gb = shutil.disk_usage(p.parent).free / 1024 ** 3
    if free_gb < min_free_gb:
        raise AppError("HOLIDAY_HISTORY_DISK_SPACE", 507, detail=f"{free_gb:.1f} GB free < {min_free_gb} GB",
                       free_gb=round(free_gb, 1), need_gb=min_free_gb)
    return free_gb


def load_range(start: date, end: date, path=None, min_free_gb: float = 37.0, max_new_bytes: int = 2 * 1024 ** 3,
               dry_run_only: bool = False, fetch=None, echo=None) -> dict:
    """Read [start, end] from BigQuery (fetch = connector.fetch_daily_agg unless given) and replace exactly that range
    of daily. Refused before any read when the disk holding the file has less than min_free_gb free; the dry run goes
    first (estimated bytes logged / echoed); stopped and rolled back when the file (+ WAL) grows by more than
    max_new_bytes. Every real load writes one loads row (OK / FAILED). A broken-looking answer (no row, or below
    MIN_QTY_SHARE of the stored total of already loaded days) is FAILED with HOLIDAY_HISTORY_EMPTY and daily is not
    touched. dry_run_only writes nothing."""
    if fetch is None:
        from ..bq import connector
        fetch = connector.fetch_daily_agg
    say = echo or (lambda s: None)
    p = _path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    free_gb = _check_disk(p, min_free_gb)
    # ignore_read_floor=True: owner approval 19/12/2026, only for learning the holiday factors (reads before the window)
    dry = fetch(start, end, dry_run_only=True, ignore_read_floor=True)
    est = int(dry.get("estimated_bytes") or 0)
    log.info("holiday history dry run", extra={"ctx": {"start": str(start), "end": str(end), "estimated_bytes": est}})
    say(f"dry run: estimated_bytes={est} cap_bytes={dry.get('cap_bytes')} free_gb={free_gb:.1f}")
    out = {"range": {"start": str(start), "end": str(end)}, "estimated_bytes": est, "cap_bytes": dry.get("cap_bytes"),
           "free_gb": round(free_gb, 1), "dry_run": dry_run_only}
    if dry_run_only:
        return out
    c = open_history(p)
    size0 = _size(p)

    def grown():
        g = _size(p) - size0
        if g > max_new_bytes:
            raise AppError("HOLIDAY_HISTORY_GROWTH_LIMIT", 507, detail=f"{g} bytes > {max_new_bytes}",
                           grown_bytes=g, max_new_bytes=max_new_bytes)
        return g

    load_id = c.execute("INSERT INTO loads(started_at, range_start, range_end, estimated_bytes, status) "
                        "VALUES (?,?,?,?, 'RUNNING')", (now_iso(), str(start), str(end), est)).lastrowid
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM stage_daily")

        def sink(batch):
            c.executemany("INSERT INTO stage_daily(order_date, fc_code, sku_code, qty, n_orders) VALUES (?,?,?,?,?)",
                          batch)
            grown()

        res = fetch(start, end, sink=sink, ignore_read_floor=True)
        c.execute("COMMIT")
        c.execute("BEGIN IMMEDIATE")
        _check_answer(c, start, end)                    # before any delete: a broken answer leaves daily unchanged
        c.execute("DELETE FROM daily WHERE order_date BETWEEN ? AND ?", (str(start), str(end)))
        cur = c.execute("INSERT INTO daily(order_date, fc_code, sku_code, qty, n_orders) "
                        "SELECT order_date, fc_code, sku_code, qty, n_orders FROM stage_daily "
                        "WHERE order_date BETWEEN ? AND ?", (str(start), str(end)))
        rows = cur.rowcount
        outside, = c.execute("SELECT COUNT(*) FROM stage_daily WHERE order_date NOT BETWEEN ? AND ?",
                             (str(start), str(end))).fetchone()
        qty, = c.execute("SELECT COALESCE(SUM(qty), 0) FROM daily WHERE order_date BETWEEN ? AND ?",
                         (str(start), str(end))).fetchone()
        c.execute("DELETE FROM stage_daily")
        g = grown()
        c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('last_ok_load_id', ?)", (str(load_id),))
        c.execute("UPDATE loads SET finished_at=?, rows=?, qty=?, status='OK', note=? WHERE load_id=?",
                  (now_iso(), rows, qty, f"rows_outside_range={outside}" if outside else None, load_id))
        c.execute("COMMIT")
    except BaseException as e:
        if c.in_transaction:
            c.execute("ROLLBACK")
        try:
            c.execute("DELETE FROM stage_daily")
            code = getattr(e, "code", type(e).__name__)
            note = f"{code}: {e.detail}" if code == "HOLIDAY_HISTORY_EMPTY" else code
            c.execute("UPDATE loads SET finished_at=?, status='FAILED', note=? WHERE load_id=?",
                      (now_iso(), note, load_id))
        finally:
            c.close()
        raise
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    out.update({"load_id": load_id, "rows": rows, "qty": qty, "rows_read": res.get("rows"),
                "rows_outside_range": outside, "grown_bytes": g, "file_bytes": _size(p)})
    log.info("holiday history loaded", extra={"ctx": {k: out[k] for k in ("load_id", "rows", "grown_bytes")}})
    return out


def coverage(path=None) -> dict:
    """Days held: first / last day, number of days with rows, rows, and the days between first and last with no row."""
    with closing(_open_ro(path)) as c:
        lo, hi, n_rows = c.execute("SELECT MIN(order_date), MAX(order_date), COUNT(*) FROM daily").fetchone()
        days = {r[0] for r in c.execute("SELECT DISTINCT order_date FROM daily")}
    missing = []
    if lo:
        d, last = date.fromisoformat(lo), date.fromisoformat(hi)
        while d <= last:
            if str(d) not in days:
                missing.append(str(d))
            d += timedelta(days=1)
    return {"min_date": lo, "max_date": hi, "n_days": len(days), "n_rows": n_rows, "missing_days": missing}


def monthly_totals(path=None) -> list[tuple]:
    """[(yyyy-mm, rows, qty, n_orders)] oldest month first."""
    with closing(_open_ro(path)) as c:
        return [tuple(r) for r in c.execute(
            "SELECT substr(order_date, 1, 7), COUNT(*), SUM(qty), SUM(n_orders) FROM daily GROUP BY 1 ORDER BY 1")]


def read_frame(path=None, start: date | str | None = None, end: date | str | None = None):
    """daily rows of [start, end] (both optional, inclusive) as a DataFrame + column date (datetime64)."""
    import pandas as pd
    where, args = [], []
    if start is not None:
        where.append("order_date >= ?")
        args.append(str(start))
    if end is not None:
        where.append("order_date <= ?")
        args.append(str(end))
    sql = ("SELECT order_date, fc_code, sku_code, qty, n_orders FROM daily"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY order_date, fc_code, sku_code")
    c = _open_ro(path)
    try:
        df = pd.read_sql_query(sql, c, params=args)
    finally:
        c.close()
    df["date"] = pd.to_datetime(df["order_date"])
    return df
