"""1.4.8 nightly SO-line step (job SPIKE_LINES, key SPIKE_LINES:<day>), separate from D-1: D-1 (sync.run_d1_sync) is
never changed or delayed by it, and its failure only flags (job row FAILED + ONE WARNING alert SPIKE_LINES_FAILED);
D-1, the forecast refresh and the Excel export go on.

run(D) (child process `python -m app.cli spike-lines --date D --yes`, the server never holds its memory):
  a. SO lines of the BIGQUERY scope into so_lines_cache (read-only BigQuery, connector.fetch_so_lines: dry run first,
     each query < 5 GB): first run (empty cache, or --initial) the CACHE_DAYS days D-210 .. D-1, later from the last
     cached day - data_policy.late_data_lookback_days to D-1 (clipped to the read floor of the data window). The rows
     of the read days are replaced in short transactions of WRITE_DAYS days (staged in a TEMP table first, so no write
     lock is held while BigQuery streams), and the cache days before D-210 are pruned (a re-readable working copy of the source; owner
     08/11/2026). spike_flag_lines and demand_excess_daily are never pruned.
  b. spike flags (ml/sel2/spike.flag_lines, logic v3, H180), day0 = the first cached day, end = data_end = D-1. Until
     a full flag run of the scope has finished (sync_state marker spike_flags_full:<scope>; also with --reflag): every
     cached line, written for [first cached day, D-1] (a night whose cache load worked but whose flags failed is healed
     the next night). Later nights (orchestrator
     decision 08/11): only the lines of [D-30, D-1] recomputed and replaced (always the full 180-day history; after a
     gap of more than 30 nights without a flag run: from the day of the last flag run, marker last_computed_for); stored
     lines before D-30 keep every value, only their next purchase day (next_day NULL -> first later purchase of the
     same customer x SKU x FC in the cache) and computed_for are refreshed, so Excess decides T7 as of any later day.
     Series are processed in chunks of whole SKUs (exact: every statistic is per series or customer x series). Open
     days: open_hours_daily of the configured source (rows with hours > 0, one closed row per series without an open
     day, the source's last day). Groups (minimum quantity): ROLLING_B7 of data.Inputs.groups on every retraining weekday from the one on or
     before the first cached day to D-1 (a series without a group that week = B), as the research (bt17 weekly_groups).
  c. demand_excess_daily as of D, level 1, E4 N = sel2_pipeline.spike_e4_n.
job(...) (runner handler, jobs/runner.py): the free-commit gate, the child (timeout 45 min; 120 min while the scope has
no finished full flag run: that run flags every cached line, ~50 min) and the alert. Customer ids stay in
so_lines_cache / spike_flag_lines only (never in logs, results or alerts).

1.4.16 (owner 27/11/2026, "bo co hien hanh" = the CURRENT SET of flags):
* ATOMIC SWAP. b. computes everything first (the flags in memory, the next-purchase refresh STAGED in TEMP tables of one
  connection: both vanish with the process, nothing persistent to clean), then ONE write transaction replaces the
  flags of [w0, D-1], applies the next-purchase updates and upserts the marker, in that order. The current set of the
  scope (what pipeline._spike reads: MAX(computed_for) + the rows) is therefore always the one of the last run that
  COMMITTED: a run that fails, is killed (child timeout) or is refused leaves it byte-identical. 1.4.15 and older wrote
  7-day chunks + 50k-row batches, so a killed run left MAX(computed_for) = D over a mix of new and old rows.
  c. (demand_excess_daily, a derived table SEL2 never reads) is written AFTER the swap in its own transaction: a run
  killed between the two leaves it one run behind; the next success replaces it.
  The flag rows are built BEFORE the swap (spike.stage_flags, per WRITE_DAYS chunk into temp._fl_stage of the same
  connection: memory per chunk as before, same columns and values as write_flags); the swap only runs SQL (DELETE of
  [w0, D-1] + INSERT ... SELECT of the staged rows, UPDATE ... FROM of the next-day staging, marker). It is still ONE
  write transaction whose lock time is not known yet: measured as swap_seconds, a WARNING log above SWAP_WARN_S (20 s);
  another writer waits at most its busy_timeout of 30 s and then fails "database is locked".
* CURRENT-SET RULE (rule 4 of the owner): the stored day LATER than this run's day -> SPIKE_LINES_SUPERSEDED, nothing
  written (job: SKIPPED, no FAILED row, no alert); the same day -> the later success replaces the earlier. Checked
  three times: run() before reading BigQuery (no read for nothing) and compute_flags just before the swap, both with
  flags_state (marker last_computed_for and MAX(computed_for) of the scope's flags: a scan, the table has no index on
  computed_for, so it runs OUTSIDE the write lock, still under spike.lock); then INSIDE the swap, with the write lock
  held, ONLY the marker row (one sync_state row: no scan lengthens the lock) is read again -> rollback. Inside the lock
  the marker is the authority for the current day: only a committed swap moves it, and a later-day flag set can only
  appear with its marker (1.4.16 writes both in one transaction). Legacy partial flags (MAX(computed_for) > marker)
  never block a run of the same or a later day: their MAX(computed_for) is the killed run's day, never later than d.
* LOCK. run() (not dry_run) holds an exclusive OS lock (<models>/sel2/<scope hash>/spike.lock, msvcrt / fcntl, released
  by the OS when the process ends) around a. + b.; held elsewhere -> SPIKE_LINES_BUSY before anything is read or written.
* MEASURE. Every phase (read BigQuery, replace cache, prepare, groups, flag chunk i/N, stage flags, stage next-day, swap,
  excess) gives
  its seconds, the process CPU seconds, the process private MB now and its lifetime peak (Windows: peak pagefile usage;
  elsewhere None), the peak working set MB and the machine's free physical MB: result "phases" + one INFO log line
  "spike lines phase" each (<logs>/spike-lines.log of the child). HANG STACK: jobs.run_child drops the child's stderr
  when it kills it, so run() (not dry_run) arms faulthandler.dump_traceback_later(child_timeout() - HANG_MARGIN_S) into
  its own file <logs>/spike-lines-hang.log (next to spike-lines.log, one header line per armed run): a run still busy
  2 minutes before the kill leaves the stack of every thread there (code locations only, no row value / customer id);
  cancelled when run() ends. Arming / cancelling never fails the run (platform without faulthandler, no logs dir).
* LEGACY PARTIAL FLAGS (left by a killed 1.4.15 run): flags_state() -> partial when MAX(computed_for) > the marker's
  last_computed_for; run() and job() then write ONE WARNING alert SPIKE_FLAGS_PARTIAL per business day and put
  "partial_before" in the result. What the next successful run does with it (the marker still holds the day L of the
  last finished run; the killed run of day D wrote from w0 = max(first, min(D-30, L))):
  - a run of the SAME day D: the same w0, so every day the killed run could have rewritten is recomputed;
  - a run of a LATER day (D+1): w0' = D+1-30 > w0, so the day(s) before w0' that the killed run rewrote are NOT
    recomputed; those rows keep the values of the killed run and only get their next purchase day + computed_for
    refreshed. Harmless: each 7-day write chunk of 1.4.15 was its own transaction, so such a day holds whole, valid flags
    computed as of D (what a finished run of D would have left there), never a half-written day;
  - either way MAX(computed_for) and the marker agree again afterwards (flags_state OK).
  Limit: the values a killed run replaced cannot be restored, only recomputed (or kept as computed for D)."""
from __future__ import annotations

import gc
import json
import logging
import os
import time
from contextlib import contextmanager, nullcontext
from datetime import date, timedelta

import pandas as pd

from . import db
from . import settings_service as ss
from .messages import AppError
from .timeutil import now_iso, today_vn

log = logging.getLogger("df.spike_lines")
JOB_TYPE = "SPIKE_LINES"
CACHE_DAYS = 210                # 180 days of history + the 30 days of the E4 rule
TIMEOUT_S = 45 * 60             # the child is killed after 45 minutes (later nights)
TIMEOUT_FULL_S = 120 * 60       # first full flag run of the scope (no FULL_MARK yet): ~50 min on the owner's PC
WAIT_MAX = timedelta(minutes=45)    # switch ON: the refresh / training wait for today's step at most this long
MIN_COMMIT_MB = 3072            # free commit needed to start the child (= pipeline.MIN_COMMIT_MB, not imported)
RECENT_DAYS = 30                # later nights: flags of the lines of the last 30 days recomputed (full history)
CHUNK_LINES = 1_500_000         # SO lines per flag_lines call (whole SKUs)
ALERT = "SPIKE_LINES_FAILED"
WRITE_DAYS = 7                  # days per write transaction (cache replace, flag writes): no long write lock
REFRESH_ROWS = 50_000           # flag rows per write transaction of the next-purchase refresh
FULL_MARK = "spike_flags_full:"     # sync_state name prefix: the first full flag run of the scope finished (+ scope)
_on_chunk = None                # tests: called between two write transactions
_on_swap = None                 # tests: fn(step): "before_swap" (staged, no transaction yet), then INSIDE the swap
                                # transaction "flags" and "next_day"
LEVEL = 1
_child_runner = None            # tests: fn(args, timeout) -> dict (the child's JSON), never a real child
SUPERSEDED = "SPIKE_LINES_SUPERSEDED"   # 1.4.16: flags of a later day already stored -> this run writes nothing
BUSY = "SPIKE_LINES_BUSY"               # 1.4.16: another SPIKE_LINES process holds the scope's spike.lock
PARTIAL = "SPIKE_FLAGS_PARTIAL"         # 1.4.16: flags partly written by an interrupted (1.4.15 or older) run
LOCK_FILE = "spike.lock"
SWAP_WARN_S = 20                        # 1.4.16: a swap transaction longer than this logs a WARNING (busy_timeout 30 s)
HANG_FILE = "spike-lines-hang.log"      # 1.4.16: faulthandler stack of a run still busy shortly before the kill
HANG_MARGIN_S = 120                     # the stack is dumped this many seconds before the child timeout


# 1.4.16 (lot D): TIMEOUT_S, TIMEOUT_FULL_S, WAIT_MAX and MIN_COMMIT_MB are the defaults of sel2_pipeline settings,
# read through these functions (settings_service.tunable: the constant while the setting keeps its default)
def timeout_s(conn=None) -> int:
    return int(ss.tunable("sel2_pipeline", "spike_timeout_seconds", TIMEOUT_S, conn))


def timeout_full_s(conn=None) -> int:
    return int(ss.tunable("sel2_pipeline", "spike_first_run_timeout_seconds", TIMEOUT_FULL_S, conn))


def wait_max(conn=None) -> timedelta:
    m = ss.tunable("sel2_pipeline", "spike_wait_max_minutes", None, conn)
    return WAIT_MAX if m is None else timedelta(minutes=int(m))


def min_commit_mb(conn=None) -> int:
    return int(ss.tunable("sel2_pipeline", "min_commit_mb", MIN_COMMIT_MB, conn))


def job_key(d: date) -> str:
    return f"{JOB_TYPE}:{d.isoformat()}"


def set_child_runner(fn) -> None:
    global _child_runner
    _child_runner = fn


# ------------------------------------------------------------------ child side
def _scope_key() -> str:
    from .data.demand import resolve_scope
    with db.read() as c:
        sc = resolve_scope(c)
    if sc["data_source"] != "BIGQUERY":
        raise AppError("NOT_APPLICABLE_FOR_SOURCE", 409, detail=f"active source {sc['data_source']}: SO lines are read "
                                                                 "for the BIGQUERY scope only")
    return sc["scope_key"]


def read_range(scope_key: str, d: date, initial: bool = False) -> tuple[date, date, date]:
    """(first cache day D-CACHE_DAYS, read start, read end D-1): full cache window when the cache of the scope is empty
    or initial, else from the last cached day minus the late-data look-back (never before the first cache day)."""
    first, end = d - timedelta(days=CACHE_DAYS), d - timedelta(days=1)
    with db.read() as c:
        last = c.execute("SELECT MAX(order_date) FROM so_lines_cache WHERE scope_key=?", (scope_key,)).fetchone()[0]
    if initial or last is None:
        return first, first, end
    lb = ss.get("data_policy").late_data_lookback_days
    return first, max(first, date.fromisoformat(last[:10]) - timedelta(days=lb)), end


def _day_chunks(start: date, end: date, days: int = WRITE_DAYS):
    a = start
    while a <= end:
        b = min(a + timedelta(days=days - 1), end)
        yield a, b
        a = b + timedelta(days=1)


def _between_chunks() -> None:
    if _on_chunk is not None:
        _on_chunk()


def _in_swap(step: str) -> None:
    if _on_swap is not None:
        _on_swap(step)


def _no_meter(name: str, **counts) -> None:
    return None


def _peak_private() -> int | None:
    """Lifetime peak private bytes of this process (Windows: PeakPagefileUsage, as pipeline._memory_mb); None elsewhere
    or when the reading fails (never raises)."""
    from .jobs import resources
    pmc = getattr(resources, "_PMC", None)          # Windows only
    if pmc is None:
        return None
    try:
        import ctypes
        p = pmc()
        p.cb = ctypes.sizeof(p)
        if resources._psapi.GetProcessMemoryInfo(resources._k32.GetCurrentProcess(), ctypes.byref(p), p.cb):
            return int(p.PeakPagefileUsage)
    except Exception:  # noqa: BLE001 - a reading never fails a run
        pass
    return None


class _Phases:
    """1.4.16 measure (layer 1): each call closes ONE phase (seconds and process CPU seconds since the previous call or
    the start, private MB now + lifetime peak, peak working set MB, machine free physical MB, the given counts; no row
    value, no customer id), keeps it in .items and logs ONE INFO line "spike lines phase". The peaks are lifetime
    peaks of the process: the phase where they rise is the one that raised them. A reading never fails the run."""

    def __init__(self):
        self.items: list[dict] = []
        self._t, self._cpu = time.monotonic(), time.process_time()

    def __call__(self, name: str, **counts) -> None:
        try:
            from .jobs import resources
            now, cpu = time.monotonic(), time.process_time()
            s = resources.snapshot()
            mb = (lambda v: None if v is None else round(v / resources.MB))
            item = {"phase": name, "seconds": round(now - self._t, 1), "cpu_s": round(cpu - self._cpu, 1),
                    "private_mb": mb(s.get("private")), "peak_private_mb": mb(_peak_private()),
                    "ws_peak_mb": mb(s.get("ws_peak_lifetime")), "phys_avail_mb": mb(s.get("phys_avail")), **counts}
            self.items.append(item)
            self._t, self._cpu = now, cpu
            log.info("spike lines phase", extra={"ctx": item})
        except Exception:  # noqa: BLE001 - measuring never fails the run
            log.warning("spike lines phase not measured", exc_info=True)


@contextmanager
def spike_lock(scope_key: str):
    """1.4.16: exclusive OS lock (msvcrt / fcntl, released by the OS when the process ends: no stale lock) on
    <models>/sel2/<scope hash>/spike.lock (pattern of pipeline.train_lock, its own file) while a process loads the lines
    and writes the flags of the scope; held elsewhere -> SPIKE_LINES_BUSY (nothing read or written yet)."""
    from .ml.sel2 import store
    p = store.scope_dir(scope_key) / LOCK_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, "a+b")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise AppError(BUSY, 409, detail="another SPIKE_LINES run of this scope is in progress") from None
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
    finally:
        f.close()


@contextmanager
def _hang_dump(d: date):
    """1.4.16: faulthandler.dump_traceback_later(child_timeout() - HANG_MARGIN_S) into <logs>/HANG_FILE (append, one
    header line) for the body, then cancelled and the file closed. A traceback holds code locations only (no row value,
    no customer id). Any failure (no faulthandler, no logs dir, timeout too short) only skips it: never fails the run."""
    f = fh = None
    try:
        import faulthandler
        from . import paths
        t = child_timeout() - HANG_MARGIN_S
        if t > 0:
            f = open(paths.logs_dir() / HANG_FILE, "a", encoding="utf-8")
            f.write(f"{now_iso()} spike-lines {d} pid {os.getpid()}: stack dumped below if still running after {t} s\n")
            f.flush()
            faulthandler.dump_traceback_later(t, repeat=False, file=f, exit=False)
            fh = faulthandler
    except Exception:  # noqa: BLE001 - a diagnostic never fails the run
        log.warning("spike lines hang dump not armed", exc_info=True)
    try:
        yield
    finally:
        try:
            if fh is not None:
                fh.cancel_dump_traceback_later()
        except Exception:  # noqa: BLE001
            log.warning("spike lines hang dump not cancelled", exc_info=True)
        if f is not None:
            try:
                f.close()
            except Exception:  # noqa: BLE001
                pass


def load_lines(scope_key: str, start: date, end: date, first: date, meter=None) -> dict:
    """a. read [start, end] from BigQuery into a TEMP table and group it there (no lock on the database), then replace
    the cache days in short transactions of WRITE_DAYS days, oldest first (a failure leaves whole days, old or new),
    then prune the days before first in its own transaction. meter (1.4.16, _Phases): phases read_bigquery and
    replace_cache."""
    from .bq import connector
    meter = meter or _no_meter
    c = db.connect()
    try:
        c.execute("CREATE TEMP TABLE _slc_stage (order_date TEXT, fc_code TEXT, sku_code TEXT, so_code TEXT, "
                  "customer_id TEXT, qty REAL, n_rows INTEGER)")

        def sink(batch):
            c.execute("BEGIN")
            c.executemany("INSERT INTO temp._slc_stage VALUES (?,?,?,?,?,?,?)", batch)
            c.execute("COMMIT")
        res = connector.fetch_so_lines(start, end, sink)
        meter("read_bigquery", lines=res["rows"])
        ws, we = res["window"]["start"], res["window"]["end"]
        at = now_iso()
        # one cache row per line: a line the source returns twice (never expected: GROUP BY) is summed, not lost
        c.execute("CREATE TEMP TABLE _slc_lines AS SELECT order_date, fc_code, sku_code, so_code, customer_id, "
                  "SUM(qty) AS qty, SUM(n_rows) AS n_rows FROM temp._slc_stage GROUP BY order_date, fc_code, sku_code, "
                  "so_code, customer_id")
        c.execute("DROP TABLE temp._slc_stage")
        c.execute("CREATE INDEX temp._slc_lines_d ON _slc_lines(order_date)")
        deleted = inserted = 0
        for a, b in _day_chunks(date.fromisoformat(ws), date.fromisoformat(we)):
            with db.tx(c):
                deleted += c.execute("DELETE FROM so_lines_cache WHERE scope_key=? AND order_date BETWEEN ? AND ?",
                                     (scope_key, str(a), str(b))).rowcount
                inserted += c.execute(
                    "INSERT INTO so_lines_cache(scope_key, order_date, fc_code, sku_code, so_code, customer_id, qty, "
                    "n_rows, loaded_at) SELECT ?, order_date, fc_code, sku_code, so_code, customer_id, qty, n_rows, ? "
                    "FROM temp._slc_lines WHERE order_date BETWEEN ? AND ?", (scope_key, at, str(a), str(b))).rowcount
            _between_chunks()
        with db.tx(c):
            pruned = c.execute("DELETE FROM so_lines_cache WHERE scope_key=? AND order_date < ?",
                               (scope_key, str(first))).rowcount
        c.execute("DROP TABLE temp._slc_lines")
    finally:
        c.close()
    meter("replace_cache", written=inserted, pruned=pruned)
    return {"window": res["window"], "estimated_bytes": res["estimated_bytes"], "cap_bytes": res["cap_bytes"],
            "lines_read": res["rows"], "source_rows": res["source_rows"], "qty_read": res["qty"],
            "cache_rows_replaced": deleted, "cache_rows_written": inserted, "cache_rows_pruned": pruned}


def _open_days(conn, start: date, end: date) -> pd.DataFrame:
    """open_days_df of flag_lines for [start, end], equivalent to the full calendar rows (bt820b.compact_open_days):
    the rows with hours > 0, one hours-0 row per series whose rows are all closed / NULL (covered, never open) and one
    row of no series on the source's last day (flag_lines takes the calendar end from it)."""
    from .bq.aux_sources import open_hours_source
    tbl, seller = open_hours_source()
    w = "source_table=? AND seller_code=? AND open_date BETWEEN ? AND ?"
    p = (tbl, seller, str(start), str(end))
    pos = conn.execute(f"SELECT fc_code, sku_code, open_date, total_open_hours FROM open_hours_daily WHERE {w} AND "
                       "total_open_hours > 0", p).fetchall()
    zero = conn.execute(f"SELECT fc_code, sku_code, MIN(open_date), 0.0 FROM open_hours_daily WHERE {w} GROUP BY 1, 2 "
                        "HAVING MAX(COALESCE(total_open_hours, 0) > 0) = 0", p).fetchall()
    last = conn.execute(f"SELECT MAX(open_date) FROM open_hours_daily WHERE {w}", p).fetchone()[0]
    rows = [tuple(r) for r in pos] + [tuple(r) for r in zero] + ([("\x00", "\x00", last, 0.0)] if last else [])
    df = pd.DataFrame(rows, columns=["fc_code", "sku_code", "open_date", "hours"])
    df["open_date"] = pd.to_datetime(df["open_date"].str[:10] if len(df) else df["open_date"])
    df["hours"] = df["hours"].astype(float)
    return df


def _groups(scope_key: str, d: date, first: date) -> pd.DataFrame:
    """fc_code, sku_code, group_code, computed_for: ROLLING_B7 groups (data.Inputs.groups) on every retraining weekday
    from the one on or before first to d-1; a series of the inputs without a group that week = B."""
    from .ml.sel2 import data, pipeline
    s = ss.get("sel2_pipeline")
    with db.read() as c:
        inputs = data.load_inputs(c, scope_key, d, s.open_hours_lag_days)
    keys = inputs.keys
    mi = pd.MultiIndex.from_arrays([keys["sku_code"].to_numpy(), keys["fc_code"].to_numpy()])
    parts = []
    m = pipeline.origin_of(first, s.retrain_weekday)
    while m < d:
        g = inputs.groups(m, "ROLLING_B7").reindex(mi).to_numpy(dtype=object)
        parts.append(pd.DataFrame({"fc_code": keys["fc_code"].to_numpy(), "sku_code": keys["sku_code"].to_numpy(),
                                   "group_code": [x if x in ("A", "B", "C") else "B" for x in g],
                                   "computed_for": pd.Timestamp(m)}))
        m += timedelta(days=7)
    del inputs
    gc.collect()
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=["fc_code", "sku_code", "group_code", "computed_for"])


def _sku_chunks(conn, scope_key: str) -> list[tuple[str, str]]:
    """Contiguous sku_code ranges [lo, hi] of about CHUNK_LINES cached lines each (a SKU never split)."""
    per = conn.execute("SELECT sku_code, COUNT(*) FROM so_lines_cache WHERE scope_key=? GROUP BY sku_code ORDER BY "
                       "sku_code", (scope_key,)).fetchall()
    out, lo, n = [], None, 0
    for sku, k in per:
        lo = sku if lo is None else lo
        n += k
        if n >= CHUNK_LINES:
            out.append((lo, sku))
            lo, n = None, 0
    if lo is not None:
        out.append((lo, per[-1][0]))
    return out


def _refresh_next_day(scope_key: str, first: date, before: date, d: date) -> int:
    """Stored flagged lines of days first (first cached day) .. before-1 whose next purchase was not seen yet (next_day
    NULL, known customer): the first later purchase day (qty > 0, < d) of the same customer x SKU x FC in the cache,
    and computed_for = d (the data end of next_day: Excess decides T7 as of a day from it). Every other column stays as
    stored. Lines of days before the cache never get a next_day from it; one still without a next purchase only gets
    computed_for = d when the cache holds no later purchase of its customer x SKU x FC either (its next purchase would
    have been found while its day was cached, so none happened before d): its T7 stays decidable after it left the
    cache. Returns the next_day updates (the rows of days first .. before-1 written).
    Set-based (C-148P: the correlated form scanned the scope's cache once per row, > 3 h on 5.5 M lines): only the rows
    that can still change (next_day NULL, known customer, computed_for < d) into a TEMP table, the purchase days of
    their customer x SKU x FC from ONE pass over the scope's cache into an indexed TEMP table, the first later day per
    row by an index seek, then UPDATE ... FROM in transactions of REFRESH_ROWS rows.
    1.4.16: = _stage_next_day + _apply_next_day (own transactions); compute_flags runs the same two parts, the apply
    inside its swap transaction."""
    c = db.connect()
    at = now_iso()
    try:
        top = _stage_next_day(c, scope_key, before, d)
        return _apply_next_day(c, scope_key, first, d, top, at, own_tx=True) if top else 0
    finally:
        c.close()       # the TEMP tables go with the connection


def _stage_next_day(c, scope_key: str, before: date, d: date) -> int:
    """STAGE part of _refresh_next_day on connection c (no write to a persistent table, no write lock): the TEMP
    tables _nd_t / _nd_k / _nd_p / _nd_r (+ index) of c. Returns the staged rows (MAX rowid of _nd_r), 0 = none can
    change. Only rows of days < before are staged, so the flag writes of [before, d-1] do not change what it stages."""
    from .ml.sel2 import spike
    c.execute("CREATE TEMP TABLE _nd_t AS SELECT d, fc_code, sku_code, so_code, customer_id FROM spike_flag_lines "
              "WHERE scope_key = ? AND logic = ? AND history_days = ? AND d < ? AND next_day IS NULL AND "
              "customer_id <> '' AND computed_for < ? ORDER BY d",
              (scope_key, spike.LOGIC, spike.HISTORY_DAYS, str(before), str(d)))
    lo = c.execute("SELECT MIN(d) FROM temp._nd_t").fetchone()[0]
    if lo is None:
        return 0
    c.execute("CREATE TEMP TABLE _nd_k (fc_code TEXT, sku_code TEXT, customer_id TEXT, "
              "PRIMARY KEY (fc_code, sku_code, customer_id)) WITHOUT ROWID")
    c.execute("INSERT OR IGNORE INTO temp._nd_k SELECT fc_code, sku_code, customer_id FROM temp._nd_t")
    c.execute("CREATE TEMP TABLE _nd_p (fc_code TEXT, sku_code TEXT, customer_id TEXT, order_date TEXT, "
              "PRIMARY KEY (fc_code, sku_code, customer_id, order_date)) WITHOUT ROWID")
    # CROSS JOIN: the cache is the outer loop (one range scan of the scope), each line probes the key table
    c.execute("INSERT OR IGNORE INTO temp._nd_p SELECT l.fc_code, l.sku_code, l.customer_id, l.order_date FROM "
              "so_lines_cache l CROSS JOIN temp._nd_k k WHERE l.scope_key = ? AND l.order_date > ? AND "
              "l.order_date < ? AND l.qty > 0 AND k.fc_code = l.fc_code AND k.sku_code = l.sku_code AND "
              "k.customer_id = l.customer_id", (scope_key, lo, str(d)))
    c.execute("CREATE TEMP TABLE _nd_r AS SELECT t.d, t.fc_code, t.sku_code, t.so_code, t.customer_id, (SELECT "
              "MIN(p.order_date) FROM temp._nd_p p WHERE p.fc_code = t.fc_code AND p.sku_code = t.sku_code AND "
              "p.customer_id = t.customer_id AND p.order_date > t.d) AS next_day FROM temp._nd_t t "
              "ORDER BY t.rowid")
    # the UPDATE walks the flag rows of the batch's days (primary key range) and probes this key: without it each
    # flag row scanned the REFRESH_ROWS rows of the batch
    c.execute("CREATE INDEX temp._nd_r_k ON _nd_r(d, fc_code, sku_code, so_code, customer_id)")
    return c.execute("SELECT MAX(rowid) FROM temp._nd_r").fetchone()[0] or 0


def _apply_next_day(c, scope_key: str, first: date, d: date, top: int, at: str, own_tx: bool) -> int:
    """APPLY part of _refresh_next_day: UPDATE ... FROM the staged temp._nd_r of c in batches of REFRESH_ROWS rows.
    own_tx: each batch its own transaction (+ _between_chunks, 1.4.15 behaviour); else no transaction is opened (the
    caller's swap transaction holds them all). The guards (next_day IS NULL, computed_for < d) make it exact on the
    rows as they are when it runs. Returns the next_day updates of days first .. before-1."""
    from .ml.sel2 import spike
    upd = ("UPDATE spike_flag_lines SET next_day = r.next_day, computed_for = ?, computed_at = ? FROM temp._nd_r r "
           "WHERE r.rowid BETWEEN ? AND ? AND {} AND spike_flag_lines.scope_key = ? AND spike_flag_lines.logic = ? "
           "AND spike_flag_lines.history_days = ? AND spike_flag_lines.d BETWEEN ? AND ? AND "
           "spike_flag_lines.d = r.d AND spike_flag_lines.fc_code = "
           "r.fc_code AND spike_flag_lines.sku_code = r.sku_code AND spike_flag_lines.so_code = r.so_code AND "
           "spike_flag_lines.customer_id = r.customer_id AND spike_flag_lines.next_day IS NULL AND "
           "spike_flag_lines.computed_for < ?")
    n = 0
    for a in range(1, top + 1, REFRESH_ROWS):
        # the rows come ordered by d: a batch covers a short day range (no scan of every flag row of the scope)
        d_lo, d_hi = c.execute("SELECT MIN(d), MAX(d) FROM temp._nd_r WHERE rowid BETWEEN ? AND ?",
                               (a, a + REFRESH_ROWS - 1)).fetchone()
        p = (str(d), at, a, a + REFRESH_ROWS - 1, str(first), scope_key, spike.LOGIC, spike.HISTORY_DAYS, d_lo,
             d_hi, str(d))
        with db.tx(c) if own_tx else nullcontext():
            # days first .. before-1: next_day (NULL when none yet) + computed_for
            n += c.execute(upd.format("r.d >= ?"), p).rowcount
            # days before the cache: only the rows without a later purchase (next_day stays NULL), computed_for
            c.execute(upd.format("r.d < ? AND r.next_day IS NULL"), p)
        if own_tx:
            _between_chunks()
    return n


def full_done(conn, scope_key: str) -> dict | None:
    """The marker of the first full flag run of the scope (sync_state), None before it."""
    r = conn.execute("SELECT value_json FROM sync_state WHERE name=?", (FULL_MARK + scope_key,)).fetchone()
    return json.loads(r[0]) if r else None


def flags_state(conn, scope_key: str) -> dict:
    """1.4.16: the flag state of the scope, read in ONE read snapshot (a BEGIN of its own unless conn is already in a
    transaction): marker_last = the marker's last_computed_for (computed_for of an older marker), max_computed_for =
    MAX(computed_for) of the scope's spike_flag_lines (every logic / history, as api/spike_run_routes: never lower than
    the day pipeline._spike reads). partial = MAX(computed_for) > marker_last: flags written by a run that never
    reached its marker (a 1.4.15 or older run killed between its write chunks). No marker: never partial (state
    NO_MARKER: the next run is a full run anyway). state OK / PARTIAL / NO_MARKER."""
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN")
    try:
        mark = full_done(conn, scope_key)
        mx = conn.execute("SELECT MAX(computed_for) FROM spike_flag_lines WHERE scope_key=?", (scope_key,)).fetchone()[0]
    finally:
        if own:
            conn.execute("COMMIT")
    if mark is None:
        return {"state": "NO_MARKER", "marker_last": None, "max_computed_for": mx, "partial": False}
    ml = mark.get("last_computed_for") or mark.get("computed_for")
    partial = bool(mx and ml and str(mx)[:10] > str(ml)[:10])
    return {"state": "PARTIAL" if partial else "OK", "marker_last": ml, "max_computed_for": mx, "partial": partial}


def _newer_than(st: dict, d: date) -> str | None:
    """The stored day (marker last_computed_for / MAX(computed_for)) when it is LATER than d, else None."""
    days = [str(x)[:10] for x in (st.get("marker_last"), st.get("max_computed_for")) if x]
    top = max(days) if days else None
    return top if top is not None and top > str(d) else None


def _superseded(stored: str, d: date) -> AppError:
    return AppError(SUPERSEDED, 409, detail=f"the scope's spike flags are already computed for {stored}, later than "
                                            f"{d}: the current set is kept, nothing written", stored_day=stored)


def _note_partial(st: dict | None, d: date, where: str) -> dict | None:
    """ONE WARNING alert SPIKE_FLAGS_PARTIAL per business day when st is partial (run() and job() both call it: the
    second finds the first); returns the "partial_before" of the result (None when not partial). Never raises."""
    if not st or not st.get("partial"):
        return None
    info = {"marker_last": st.get("marker_last"), "max_computed_for": st.get("max_computed_for")}
    log.warning("spike flags partly written by an interrupted run", extra={"ctx": {"business_date": str(d),
                                                                                    "where": where, **info}})
    try:
        with db.tx() as c:
            done = c.execute("SELECT 1 FROM alerts WHERE code=? AND params_json LIKE ? LIMIT 1",
                             (PARTIAL, f'%"business_date": "{d}"%')).fetchone()
            if not done:
                db.alert(c, "WARNING", PARTIAL, {"business_date": str(d), **info}, "spike_flags", None)
    except Exception:  # noqa: BLE001 - the result still says it
        log.warning("spike flags partial alert not written", exc_info=True)
    return info


def compute_flags(scope_key: str, d: date, full: bool | None = None, meter=None) -> dict:
    """b. flags of the cached lines (data up to d-1), day0 = the first cached day. full (None = decided from the FLAG
    state: no finished full run of the scope yet, full_done; True = --reflag): every cached line, written for [first
    cached day, d-1] (the early days with a shorter history, as the research's fixed start), then the marker. Otherwise
    only the lines of [d-RECENT_DAYS, d-1] are recomputed and replaced (they have the full 180-day history in the 210-day
    cache); the stored lines of the cache days before only get their next purchase day (_refresh_next_day). c. excess
    as of d.
    1.4.16 ATOMIC SWAP (module docstring): everything is computed / staged first (flag rows in temp._fl_stage, next-day
    rows in temp._nd_r, both on the staging connection), the current-set pre-check (flags_state, outside the write
    lock), then ONE transaction on it: the current-set check on the marker row only (SPIKE_LINES_SUPERSEDED when the
    stored day is later than d), the flag rows of [w0, d-1] replaced by the staged ones,
    the next-purchase updates, the marker. The final rows, computed_for
    values and marker JSON are those of the 1.4.15 sequence (chunk writes, refresh, marker, excess); computed_at of the
    flag rows is the time they were STAGED (just before the swap), not of the commit (nothing reads it). c. comes after the commit in its own transaction (derived table, never read by SEL2:
    a run killed between the two leaves it one run behind until the next success). meter: _Phases (None = not
    measured)."""
    from .ml.sel2 import spike
    meter = meter or _no_meter
    s = ss.get("sel2_pipeline")
    end = d - timedelta(days=1)
    with db.read() as c:
        first = c.execute("SELECT MIN(order_date) FROM so_lines_cache WHERE scope_key=? AND order_date <= ?",
                          (scope_key, str(end))).fetchone()[0]
        if first is None:
            return {"flagged_lines": 0, "note": "no cached SO line"}
        first = date.fromisoformat(first[:10])
        mark = full_done(c, scope_key)
        if full is None:
            full = mark is None
        chunks = _sku_chunks(c, scope_key)
        od = _open_days(c, first, end)
    meter("prepare", sku_chunks=len(chunks))
    # a night after a gap (no flag run for > RECENT_DAYS days): from the day of the last flag run, so no cached line is
    # left without flags (review R-148b). 1.4.16, legacy partial flags (flags_state): a run of the killed run's day
    # recomputes all it rewrote; a later day's run does not recompute the days before its own w0 (they keep whole flags
    # computed for the killed run's day, refreshed below): module docstring.
    last = date.fromisoformat(mark.get("last_computed_for", mark["computed_for"])) if mark else d
    w0 = first if full else max(first, min(d - timedelta(days=RECENT_DAYS), last))
    groups = _groups(scope_key, d, first)
    meter("groups", weeks=int(groups["computed_for"].nunique()) if len(groups) else 0)
    parts, n_lines = [], 0
    for i, (lo, hi) in enumerate(chunks, 1):
        with db.read() as c:
            rows = c.execute("SELECT order_date, so_code, customer_id, sku_code, fc_code, qty FROM so_lines_cache WHERE "
                             "scope_key=? AND sku_code BETWEEN ? AND ? AND order_date BETWEEN ? AND ?",
                             (scope_key, lo, hi, str(first), str(end))).fetchall()
        L = pd.DataFrame([tuple(r) for r in rows], columns=["d", "so_code", "customer_id", "sku_code", "fc_code", "qty"])
        del rows
        L["d"] = pd.to_datetime(L["d"])
        L["qty"] = L["qty"].astype(float)
        n_lines += len(L)
        fl = spike.flag_lines(L, od, groups, pd.Timestamp(w0), pd.Timestamp(end), spike.HISTORY_DAYS,
                              data_end=pd.Timestamp(end), day0=pd.Timestamp(first))
        parts.append(fl[fl["n_signals_raw"] >= 1])
        n_chunk = len(L)
        del L, fl
        gc.collect()
        meter(f"flags {i}/{len(chunks)}", lines=n_chunk, flagged=len(parts[-1]))
    fl = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=list(spike.OUT_COLS))
    del parts
    if not full:
        val = {**mark, "last_computed_for": str(max(d, last))}
    else:
        val = {"computed_for": str(d), "first_day": str(first), "last_computed_for": str(d)}
    c = db.connect()
    try:
        # STAGE (TEMP tables of c, no write lock): the flag rows exactly as write_flags builds them (computed_for = d,
        # computed_at = now), per WRITE_DAYS chunk (memory as before), so the swap only copies rows; then the next-day
        # staging, which reads only rows of days < w0 (the swap's flag writes never touch them)
        staged = 0
        for a, b in _day_chunks(w0, end):
            staged += spike.stage_flags(c, scope_key, fl, d, a, b)
        del fl
        gc.collect()
        meter("stage flags", staged=staged)
        top = 0 if full else _stage_next_day(c, scope_key, w0, d)
        meter("stage next-day", staged=top)
        # pre-check of the current-set rule OUTSIDE the write lock: flags_state scans the scope's computed_for (no
        # index), so a legacy partial set of a later day is caught here; the swap below re-reads only the marker
        stored = _newer_than(flags_state(c, scope_key), d)
        if stored:
            raise _superseded(stored, d)
        _in_swap("before_swap")         # tests: a kill between the staging and the swap (nothing persistent written)
        # SWAP: ONE write transaction (DELETE + INSERT ... SELECT of the staged rows, UPDATE ... FROM, marker). Its lock
        # time was never measured before 1.4.16 (swap_seconds now, WARNING above SWAP_WARN_S); another writer waits at
        # most its busy_timeout (30 s, db.connect) and then fails "database is locked". Any exception inside (also a
        # kill: the open transaction is never committed) leaves the current set as it was.
        t0 = time.monotonic()
        written = next_days = 0
        with db.tx(c):
            # write lock held: no run can commit in between. ONLY the marker row (the authority for the current day
            # inside the lock: a 1.4.16 swap moves it with the flags), no scan of spike_flag_lines under the lock
            mk = full_done(c, scope_key)
            stored = _newer_than({"marker_last": (mk.get("last_computed_for") or mk.get("computed_for")) if mk else None},
                                 d)
            if stored:
                raise _superseded(stored, d)
            at = now_iso()
            written = spike.swap_flags_from_stage(c, scope_key, w0, end)
            _in_swap("flags")
            if top:
                next_days = _apply_next_day(c, scope_key, first, d, top, at, own_tx=False)
            _in_swap("next_day")
            c.execute("INSERT INTO sync_state(name, value_json, updated_at) VALUES (?, ?, ?) ON CONFLICT(name) DO "
                      "UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                      (FULL_MARK + scope_key, json.dumps(val), now_iso()))
        swap_s = round(time.monotonic() - t0, 3)
    finally:
        c.close()       # the TEMP tables go with the connection
    meter("swap", written=written, next_day=next_days)
    if swap_s > SWAP_WARN_S:
        log.warning("spike lines swap held the write lock long", extra={"ctx": {
            "business_date": str(d), "swap_seconds": swap_s, "warn_above_s": SWAP_WARN_S, "written": written,
            "next_day": next_days}})
    _between_chunks()
    gc.collect()
    with db.read() as c:
        stored = spike.read_flags(c, scope_key)
    ex = spike.Excess(stored)
    cells = ex.cells_frame(d, LEVEL, s.spike_e4_n)
    with db.tx() as c:
        n_ex = spike.write_excess_daily(c, scope_key, cells, LEVEL, s.spike_e4_n, d)
    meter("excess", rows=n_ex)
    return {"first_day": str(first), "written_from": str(w0), "full": full, "next_day_refreshed": next_days,
            "end": str(end), "chunks": len(chunks), "lines": n_lines, "flagged_lines": written,
            "stored_flag_rows": len(stored), "excess_rows": n_ex, "excess_total": round(float(cells["excess"].sum()), 3),
            "level": LEVEL, "e4_n": s.spike_e4_n, "groups_weeks": int(groups["computed_for"].nunique()) if len(groups) else 0,
            "swap_seconds": swap_s}


def run(d: date | None = None, initial: bool = False, dry_run: bool = False, reflag: bool = False) -> dict:
    """The step of day d (default today, Vietnam): a + b + c; dry_run = the BigQuery dry run of a only (no write).
    initial = read the whole cache window again: refused (SPIKE_LINES_REFLAG_REQUIRED) when the scope already has
    flags, unless reflag. reflag = derive the flags of every cached line again (training data of the cleaning: the
    stored flags of the cache days are replaced)."""
    from .bq import connector
    d = d or today_vn()
    if d > today_vn() and not dry_run:
        # 1.4.16: flags of a day after today would make every later night SUPERSEDED until that day (the button already
        # refuses it: SPIKE_RUN_DATE_IN_FUTURE); the command line did not
        raise AppError("SPIKE_LINES_DATE_IN_FUTURE", 409, detail=f"{d} is after today {today_vn()}")
    if not ss.get("sel2_pipeline").enabled:
        return {"status": "SKIPPED", "reason_code": "SEL2_DISABLED", "business_date": str(d)}
    bq = ss.get("bigquery")
    if not bq.customer_id_column:
        raise AppError("SPIKE_LINES_NO_CUSTOMER", 409, detail="bigquery.customer_id_column is not set")
    scope_key = _scope_key()
    if initial and not reflag and not dry_run:
        with db.read() as c:
            if c.execute("SELECT 1 FROM spike_flag_lines WHERE scope_key=? LIMIT 1", (scope_key,)).fetchone():
                raise AppError("SPIKE_LINES_REFLAG_REQUIRED", 409, detail="the scope already has spike flags: "
                               "--initial re-derives them only with --reflag")
    first, start, end = read_range(scope_key, d, initial)
    out = {"business_date": str(d), "scope_key": scope_key, "cache_first_day": str(first), "read_start": str(start),
           "read_end": str(end), "initial": initial, "reflag": reflag}
    if dry_run:
        r = connector.fetch_so_lines(start, end, None, dry_run_only=True)
        return {**out, "status": "DRY_RUN", "estimated_bytes": r["estimated_bytes"], "cap_bytes": r["cap_bytes"],
                "estimated_gb": round(r["estimated_bytes"] / 1e9, 3)}
    # 1.4.16: one SPIKE_LINES process per scope (BUSY before anything is read or written); the flag state is read
    # under the lock: legacy partial flags -> alert + partial_before; a later stored day -> SUPERSEDED before BigQuery
    # (compute_flags checks again before and inside the swap); the hang stack is armed for the work only
    meter = _Phases()
    with spike_lock(scope_key):
        with db.read() as c:
            st = flags_state(c, scope_key)
        partial = _note_partial(st, d, "child")
        if partial:
            out["partial_before"] = partial
        stored = _newer_than(st, d)
        if stored:
            raise _superseded(stored, d)
        try:
            with _hang_dump(d):
                out["lines"] = load_lines(scope_key, start, end, first, meter=meter)
                out["flags"] = compute_flags(scope_key, d, full=True if reflag else None, meter=meter)
        finally:
            out["phases"] = meter.items
    out["status"] = "DONE"
    return out


# ------------------------------------------------------------------ server side (scheduler)
def _call_child(args: list[str], timeout: int) -> dict:
    from .ml.sel2 import jobs
    if _child_runner is not None:
        return _child_runner(args, timeout)
    return jobs.run_child(args, timeout, cmd=jobs.child_command(args))


def child_timeout() -> int:
    """Seconds the child may run: TIMEOUT_FULL_S while the active scope has no finished full flag run (full_done None:
    the child flags every cached line, ~50 min on the owner's PC), else TIMEOUT_S. Not a BIGQUERY scope: TIMEOUT_S (the
    child refuses at once). 1.4.16: both through timeout_s() / timeout_full_s() (settings)."""
    try:
        sk = _scope_key()
    except AppError:
        return timeout_s()
    with db.read() as c:
        return timeout_s(c) if full_done(c, sk) else timeout_full_s(c)


def job(job_id, params: dict) -> dict:
    """runner handler of SPIKE_LINES (jobs/runner.py; key SPIKE_LINES:<day>): free commit below MIN_COMMIT_MB -> not
    started; else the child `spike-lines --date D --yes` (killed after child_timeout(): TIMEOUT_S, the first full run
    TIMEOUT_FULL_S). Never raises: anything but a DONE / SKIPPED result is {"status": "FAILED"} (the runner records the
    row FAILED, no retry, no ERROR alert) + ONE WARNING alert SPIKE_LINES_FAILED written here (no customer id in it).
    D-1, the refresh and the export go on.
    1.4.16: the child refused with SPIKE_LINES_SUPERSEDED (flags of a later day already stored, nothing written) ->
    {"status": "SKIPPED", "reason_code": SPIKE_LINES_SUPERSEDED}: INFO log, no FAILED row, no alert. SPIKE_LINES_BUSY
    (another run holds the scope's lock, nothing written) stays a failure whose cause shows the code. Legacy partial
    flags (flags_state) seen before the child: ONE WARNING alert SPIKE_FLAGS_PARTIAL per day + "partial_before"."""
    from .jobs import resources
    d = date.fromisoformat(str((params or {}).get("business_date") or today_vn())[:10])
    res, code, err = None, None, None
    partial = None
    try:
        sk = _scope_key()
        with db.read() as c:
            partial = _note_partial(flags_state(c, sk), d, "server")
    except Exception:  # noqa: BLE001 - not a BIGQUERY scope / unreadable: the child decides
        partial = None
    extra = {"partial_before": partial} if partial else {}
    try:
        avail = resources.snapshot().get("commit_avail")
        need = min_commit_mb()
        if avail is not None and avail / resources.MB < need:
            code, err = "SEL2_LOW_MEMORY", f"free commit {avail / resources.MB:.0f} MB < {need} MB"
        else:
            child = _call_child(["spike-lines", "--date", str(d), "--yes"], child_timeout())
            res = child.get("result")
            if not (child.get("ok") and child.get("exit_code", 0) == 0 and (res or {}).get("status") in ("DONE",
                                                                                                         "SKIPPED")):
                code = child.get("code") or "SEL2_CHILD_FAILED"
                err = str(child.get("detail") or child.get("refused") or code)[:1000]
    except Exception as e:  # noqa: BLE001 - only a flag: D-1, the refresh and the export go on
        code = getattr(e, "code", None) or type(e).__name__
        err = f"{type(e).__name__}: {e}"[:1000]
    if code == SUPERSEDED:
        log.info("spike lines step superseded", extra={"ctx": {"business_date": str(d), "code": code}})
        return {"status": "SKIPPED", "reason_code": SUPERSEDED, "detail": err, "business_date": str(d), **extra}
    if code is None:
        return {**extra, **res, "business_date": str(d)}
    with db.tx() as c:
        db.alert(c, "WARNING", ALERT, {"business_date": str(d), "cause": code, "job_id": job_id}, "job", job_id)
    log.warning("spike lines step failed", extra={"ctx": {"business_date": str(d), "code": code}})
    return {"status": "FAILED", "reason_code": ALERT, "cause": code, "error": err, "business_date": str(d), **extra}


def today_row(conn, d: date) -> dict | None:
    return db.one(conn, "SELECT id, status, created_at, started_at FROM job_runs WHERE idempotency_key=?", (job_key(d),))
