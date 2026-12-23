"""Holiday effect: the learning job HOLIDAY_LEARN (jobs/runner.py, heavy: the button of the card "Lich ngay
le", POST /api/holiday-effect/learn; 1.4.18 also the automatic learning of the scheduler, holiday/auto.py). Learns the holiday factors and writes them with store.write_learned; it never
writes a forecast number, never changes the official forecast, the Excel files or the data window (the factors are not
applied anywhere by this job). Everything it needs comes from the app itself (calendar table, configured BigQuery source,
history cache in the data folder): no file or script of one machine.

run_learn steps
1 calendar    holiday_calendar rows (never hard-coded days). A period is PAST when date_to + PAST_AFTER_DAYS <= today
              (Vietnam): its observed days (k_after = 14 days after the last day) are all known. A type with at least
              one past period is learned from ALL its past periods; a type without one is skipped (CHUA_CO_KY_QUA_KHU).
              No type to learn -> SKIPPED, HOLIDAY_NO_PAST_PERIOD (nothing read). A row with an anchor day (migration
              0015) is observed on its break days as any other and then re-anchored (learn.reanchor: k = day - anchor);
              without one nothing changes.
2 history     needed days = [earliest past period start - HISTORY_BEFORE_DAYS, yesterday]. Only what the OK loads of the
              history cache (history.sqlite, loads table) do not cover is read, in ONE history.load_range call (one dry run
              + at most ONE BigQuery query per run) from the first missing day to yesterday; nothing is read when the
              cache already covers every day the learning uses (up to the last observed day of the latest past period),
              so a second run of the same season reads nothing and a new holiday later reads only the new days. Source =
              the configured one (connector.fetch_daily_agg through load_range). An empty / sharply lower answer ->
              HOLIDAY_HISTORY_EMPTY (raised by load_range): run FAILED, daily of the cache unchanged, nothing learned.
3 learn       one matrix per SEASON (the past periods whose windows [S - HISTORY_BEFORE_DAYS, date_to + k_after] overlap,
              merged), clipped to the days the cache really holds (from coverage min_date: a day before it is never read
              as 0); observe_holiday for every past period of the type, learn_type, store.write_learned (run_id,
              scope_key, learned list, calendar rows, params) into holiday_learn_runs / holiday_factors /
              holiday_sku_multipliers. A season matrix holds the same base and observed days as one matrix over the whole
              range (series without a row in the season are inactive there either way), so the result is the same.
4 status      holiday_learn_runs row RUNNING at the start (a RUNNING row left by a killed process is closed FAILED
              INTERRUPTED first: the runner runs one heavy job at a time), FAILED (summary.job.error = code) on an error,
              SKIPPED without a past period; on success the RUNNING row is replaced by the DONE row of write_learned (one
              transaction: store.write_learned(replace_running=True)) and
              summary_json gets a "job" part: rows loaded, estimated bytes, memory (private MB start / peak / end of this
              process, jobs/resources.JobMeter; null where the platform cannot tell), seconds per step, types learned,
              window per type, SKU own / group, skipped types and warnings. No secret is written.

1.4.18
  trigger     MANUAL (button) or AUTO (scheduler, holiday/auto.py). Every run stores summary_json["ceiling"] (the automatic
              ceiling per type, holiday/ceiling.py) and "trigger" with its factors, in the same transaction. An AUTO run
              is written CHECKING (never applied), then goes through auto.run_gate: passed -> DONE (applied to the next
              Excel files), not passed -> HELD (the DONE run before it stays applied; summary_json["gate"] says why, one
              WARNING alert HOLIDAY_LEARN_HELD). A MANUAL run is DONE at once as in 1.4.17. A CHECKING row left by a
              killed process is closed FAILED (INTERRUPTED) at the next start, its summary kept.
  force_reload  (Q7) True / "all" = every day the learning needs, or a list of [start, end] days: those days are read
              again from the source even when the history cache records them "OK" (the source changed), BEFORE the usual
              missing-days load. Each range: dry run first, the sum of the estimated bytes of the ranges at most
              LEARN_BUDGET_BYTES (else HOLIDAY_LEARN_BUDGET, nothing read), then history.load_range (disk floor, growth
              cap, the days of the range replaced in ONE transaction only when the answer passes its row / quantity
              check: a broken answer deletes nothing). Without force_reload nothing changes.

Memory (estimate, not measured on the tech server): the frame of one season (read_frame of ~4 months: for 20 000 series
about 1.3 M rows x ~250 B = ~0.35 GB) + its matrix (float32 20 000 x 125 days = 10 MB, bincount buffer 20 MB) + the
observations (float64 20 000 x ~62 k x 3 arrays = ~30 MB per period). The frame is released before the next season:
peak ~0.5 GB above the app, about a third of one matrix over two whole years (~1.5 GB). The job is HEAVY in the runner
(never next to a SEL2 training / refresh / SPIKE_LINES of this process) and the button checks heavy_guard first
(OPS_LOCK / HEAVY_LOCK, production windows, free RAM / commit)."""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta

import numpy as np

from . import ceiling
from . import history
from . import learn as hl
from . import store
from .calendar import norm_type
from .. import db
from .. import settings_service as ss
from ..messages import AppError
from ..timeutil import now_iso, today_vn

log = logging.getLogger("df.holiday")

JOB_TYPE = "HOLIDAY_LEARN"
PAST_AFTER_DAYS = 15            # a period is past when date_to + 15 <= today (k_after = 14 observed days after it)
HISTORY_BEFORE_DAYS = 60        # history read from the earliest past period start - 60 days (base S-42 .. S-15 + margins)
STATUS_RUNNING, STATUS_FAILED, STATUS_SKIPPED = "RUNNING", "FAILED", "SKIPPED"
SKIP_NO_PAST = "CHUA_CO_KY_QUA_KHU"
SKIP_NO_DATA = "THIEU_DU_LIEU"          # every past period of the type lies before the first day of the history
TRIGGER_MANUAL, TRIGGER_AUTO = "MANUAL", "AUTO"
# 1.4.18: estimated bytes of the ranges read again by force_reload (one run). The usual missing-days load of the same run
# is NOT counted here: it is one query whose own dry run and the app's per-query cap (connector maximum_bytes_billed,
# bigquery settings) bound it, as in 1.4.17; adding it would change the one-dry-run-one-query contract of that load
LEARN_BUDGET_BYTES = 4 * 1024 ** 3
RAM_STOP_MB = 2560                      # 1.4.18 (K5): an AUTO run stops between seasons below this free RAM
LEVELS = hl.LEVELS              # level filter of GET /api/holiday-effect/factors (the stored level of a factor row)


# ------------------------------------------------------------------ scope / calendar
def check_source(scope_key: str | None = None) -> str:
    """The scope key of the active BIGQUERY source; another source -> HOLIDAY_SOURCE_NOT_SUPPORTED (409). An explicit
    scope_key is used as given (still only with the BIGQUERY source active)."""
    from ..data.demand import resolve_scope
    src = ss.get("general").active_source
    if src != "BIGQUERY":
        raise AppError("HOLIDAY_SOURCE_NOT_SUPPORTED", 409, detail=f"active source {src}")
    return scope_key or resolve_scope(source="BIGQUERY")["scope_key"]


def read_calendar(conn=None) -> list[dict]:
    sql = "SELECT id, year, holiday_type, date_from, date_to, anchor_date FROM holiday_calendar ORDER BY date_from, id"
    if conn is not None:
        return db.rows(conn, sql)
    with db.read() as c:
        return db.rows(c, sql)


def anchors(calendar_rows: list[dict]) -> dict:
    """{(type, date_from, date_to): anchor day} of the rows with an anchor day (migration 0015; checked by
    store.calendar_tuples). A period without one is not in the map: its k is counted from date_from as before."""
    store.calendar_tuples(calendar_rows)                     # anchor outside its period -> ValueError
    return {(norm_type(r["holiday_type"]), date.fromisoformat(r["date_from"]), date.fromisoformat(r["date_to"])):
            date.fromisoformat(str(r["anchor_date"]).strip())
            for r in calendar_rows if r.get("anchor_date") is not None and str(r["anchor_date"]).strip()}


def plan(calendar_rows: list[dict], today: date, p: hl.Params | None = None) -> dict:
    """{"learn": {type: [(S, L, date_to)]}, "skipped": {type: reason}, "windows": [(lo, hi)] per past period}: the past
    periods of every type (type order = first appearance by date)."""
    p = p or hl.Params()
    learn, skipped = {}, {}
    for r in calendar_rows:
        t = norm_type(r["holiday_type"])
        s, e = date.fromisoformat(r["date_from"]), date.fromisoformat(r["date_to"])
        learn.setdefault(t, [])
        if e + timedelta(days=PAST_AFTER_DAYS) <= today:
            learn[t].append((s, (e - s).days + 1, e))
    for t in [t for t, v in learn.items() if not v]:
        learn.pop(t)
        skipped[t] = SKIP_NO_PAST
    return {"learn": learn, "skipped": skipped}


def _before(p: hl.Params) -> int:
    return max(HISTORY_BEFORE_DAYS, p.base_from + p.anchor_shift, p.k_before)


def seasons(periods, p: hl.Params) -> list[tuple[date, date]]:
    """Merged [S - before, date_to + k_after] day ranges of the past periods (overlapping or touching ones joined)."""
    out = []
    for s, e in sorted((s - timedelta(days=_before(p)), e + timedelta(days=p.k_after)) for s, _n, e in periods):
        if out and s <= out[-1][1] + timedelta(days=1):
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


# ------------------------------------------------------------------ history cache
def ok_ranges(path=None) -> list[tuple[date, date]]:
    """Merged day ranges of the OK loads of the history cache; [] when the file does not exist."""
    p = history._path(path)
    if not p.exists():
        return []
    with closing(sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True)) as c:
        rs = c.execute("SELECT range_start, range_end FROM loads WHERE status='OK' AND range_start IS NOT NULL "
                       "AND range_end IS NOT NULL").fetchall()
    return [(date.fromisoformat(a), date.fromisoformat(b)) for a, b in history._merged((a, b) for a, b in rs)]


def first_missing(start: date, end: date, ranges) -> date | None:
    """The first day of [start, end] no range covers, None when all are covered."""
    d = start
    for a, b in sorted(ranges):
        if a > d:
            break
        if b >= d:
            d = b + timedelta(days=1)
        if d > end:
            return None
    return d if d <= end else None


def _meter():
    try:
        from ..jobs import resources
        return resources.JobMeter().start()
    except Exception:  # noqa: BLE001 - figures are optional
        return None


def _memory(meter) -> dict | None:
    if meter is None:
        return None
    try:
        r = meter.stop().result()
        return {"private_mb": r.get("private_mb"), "ws_mb": r.get("ws_mb"),
                "commit_avail_min_mb": (r.get("machine_mb") or {}).get("commit_avail_min")}
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------ run rows
def _start_row(run_id: str, started: str, scope: str, cal: list[dict], params: dict) -> int:
    """Close RUNNING rows left by a killed process (FAILED INTERRUPTED), insert this run's RUNNING row. 1.4.18 (K4): a
    RUNNING / CHECKING row whose job (params job_id) is still alive in this process is left as it is (another learning
    under way is never turned FAILED); a row without a job id or whose job is gone is closed as before."""
    live = _live_job_ids()
    with db.tx() as c:
        n = 0
        for rid, st, prm in c.execute("SELECT run_id, status, params_json FROM holiday_learn_runs WHERE status IN (?, ?)",
                                      (STATUS_RUNNING, store.STATUS_CHECKING)).fetchall():
            try:
                jid = (json.loads(prm or "{}") or {}).get("job_id")
            except ValueError:
                jid = None
            if jid and jid in live:
                continue
            if st == STATUS_RUNNING:
                n += c.execute("UPDATE holiday_learn_runs SET status=?, finished_at=?, summary_json=? WHERE run_id=? "
                               "AND status=?", (STATUS_FAILED, now_iso(), json.dumps({"job": {"error": "INTERRUPTED"}}),
                                                rid, STATUS_RUNNING)).rowcount
            else:   # an automatic run stored but not through its safety gate is never applied (summary kept)
                n += c.execute("UPDATE holiday_learn_runs SET status=?, finished_at=COALESCE(finished_at, ?) WHERE "
                               "run_id=? AND status=?", (STATUS_FAILED, now_iso(), rid, store.STATUS_CHECKING)).rowcount
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key, params_json, summary_json, "
                  "calendar_json) VALUES (?,?,?,?,?,?,?)",
                  (run_id, started, STATUS_RUNNING, scope, json.dumps(params, ensure_ascii=False),
                   json.dumps({"job": {}}), json.dumps(store.calendar_dicts(cal), ensure_ascii=False)))
    return n


def _live_job_ids() -> set:
    try:
        from ..jobs import runner
        return {j["job_id"] for j in runner.live_jobs()}
    except Exception:  # noqa: BLE001 - unknown: nothing counts as alive (the 1.4.17 behaviour)
        return set()


def last_synced_day(today: date, now=None) -> date:
    """1.4.18 (K3): the last day an AUTOMATIC learning may use: yesterday when today's regular D-1 load SUCCEEDED
    (jobs/flows.d1_success_today: window_end = yesterday), else the day before yesterday."""
    from ..jobs import flows
    from ..timeutil import VN_TZ, now_vn
    now = now or now_vn()
    if now.date() != today:                      # a run for another day (tests, catch-up): noon of that day
        now = datetime(today.year, today.month, today.day, 12, 0, tzinfo=VN_TZ)
    with db.read() as c:
        ok = flows.d1_success_today(c, now) is not None
    return today - timedelta(days=1 if ok else 2)


def free_ram_mb() -> float | None:
    """Free physical RAM (MB) as the heavy buttons read it; None when the platform cannot tell."""
    from ..api import heavy_guard
    return heavy_guard.read_resources().get("free_ram_mb")


def _end_row(run_id: str, status: str, job: dict) -> None:
    """Close a run row (SKIPPED / FAILED). B-4: the "job" key is MERGED into the stored summary_json (types, ceiling,
    gate... already written by write_learned stay), never a replacement of the document."""
    with db.tx() as c:
        r = c.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()
        try:
            s = json.loads(r[0] or "{}") if r else {}
        except ValueError:
            s = {}
        s["job"] = store._jsafe(job)
        c.execute("UPDATE holiday_learn_runs SET status=?, finished_at=?, summary_json=? WHERE run_id=?",
                  (status, now_iso(), json.dumps(s, ensure_ascii=False, allow_nan=False), run_id))


def _type_info(lt: hl.LearnedType) -> dict:
    d = lt.diagnostics
    return {"holiday_type": lt.holiday_type, "window": list(lt.window) if lt.window is not None else None,
            "years": [int(y) for y in lt.years], "last_data_day": str(np.datetime64(lt.last_data_day, "D")),
            "n_sku_own": int(d.get("n_sku_own", 0)), "n_sku_group": int(d.get("n_sku_group", 0)),
            "base_check_warning": list(d.get("base_check_warning") or [])}


# ------------------------------------------------------------------ the job
def _force_ranges(force_reload, need_start: date, end: date) -> list[tuple[date, date]]:
    """The day ranges of force_reload (module docstring), clipped to [need_start, end]; [] for None / False."""
    if not force_reload or end < need_start:
        return []
    if force_reload is True or (isinstance(force_reload, str) and force_reload.lower() == "all"):
        return [(need_start, end)]
    out = []
    for r in force_reload:
        a, b = (date.fromisoformat(str(x)[:10]) for x in r)
        if b < a:
            raise AppError("HOLIDAY_DATE_INVALID", 422, detail=f"force_reload {a}..{b}")
        a, b = max(a, need_start), min(b, end)
        if a <= b:
            out.append((a, b))
    return [(date.fromisoformat(a), date.fromisoformat(b)) for a, b in history._merged((str(a), str(b)) for a, b in out)]


def uncovered_days(a: date, b: date, ranges) -> int:
    """Days of [a, b] that no range (the OK loads of the history cache) covers."""
    n, d = 0, a
    while d <= b:
        if not any(x <= d <= y for x, y in ranges):
            n += 1
        d += timedelta(days=1)
    return n


def _reload(ranges, history_path, fetch, min_free_gb) -> list[dict]:
    """Q7: read the ranges again (dry runs first, budget checked before any real read)."""
    kw = {} if min_free_gb is None else {"min_free_gb": min_free_gb}
    est = [history.load_range(a, b, path=history_path, fetch=fetch, dry_run_only=True, **kw)["estimated_bytes"]
           for a, b in ranges]
    if sum(est) > LEARN_BUDGET_BYTES:
        raise AppError("HOLIDAY_LEARN_BUDGET", 409, detail=f"estimated {sum(est)} bytes > {LEARN_BUDGET_BYTES}",
                       estimated_bytes=sum(est), budget_bytes=LEARN_BUDGET_BYTES)
    out = []
    for a, b in ranges:
        res = history.load_range(a, b, path=history_path, fetch=fetch, **kw)
        out.append({k: res.get(k) for k in ("range", "load_id", "rows", "qty", "estimated_bytes", "grown_bytes")})
    return out


def _settings():
    try:
        return ss.get("holiday_effect")
    except Exception:  # noqa: BLE001 - the ceiling is a record: the defaults when unreadable
        return ss.HolidayEffectSettings()


def run_learn(scope_key=None, progress=None, fetch=None, *, history_path=None, min_free_gb: float | None = None,
              today: date | None = None, job_id: str | None = None, trigger: str = TRIGGER_MANUAL,
              force_reload=None) -> dict:
    """See the module docstring. Returns {"status": "DONE" | "HELD" | "SKIPPED", "run_id", ...}; an error is raised
    (AppError / other) after the run row is closed FAILED, so the runner records the job FAILED with that code."""
    say = progress or (lambda stage, message=None: None)
    trigger = TRIGGER_AUTO if str(trigger).upper() == TRIGGER_AUTO else TRIGGER_MANUAL
    t_all = time.monotonic()
    sk = check_source(scope_key)
    today = today or today_vn()
    p = hl.Params()
    cal = read_calendar()
    pl = plan(cal, today, p)
    run_id = db.new_id("HLR")
    started = now_iso()
    params = {"params": store._params_json(p), "past_after_days": PAST_AFTER_DAYS,
              "history_before_days": HISTORY_BEFORE_DAYS, "today": str(today), "job_id": job_id, "trigger": trigger,
              "force_reload": force_reload if force_reload in (None, False, True, "all") else [list(map(str, r)) for r
                                                                                             in force_reload]}
    interrupted = _start_row(run_id, started, sk, cal, params)
    meter = _meter()
    job = {"run_id": run_id, "job_id": job_id, "scope_key": sk, "today": str(today), "steps_s": {},
           "skipped_types": dict(pl["skipped"]), "warnings": [], "load": None, "types": [],
           "interrupted_runs_closed": interrupted, "trigger": trigger}
    steps = job["steps_s"]
    try:
        if not pl["learn"]:
            job["memory"] = _memory(meter)
            _end_row(run_id, STATUS_SKIPPED, {**job, "reason": "HOLIDAY_NO_PAST_PERIOD"})
            log.info("holiday learn skipped: no past period", extra={"ctx": {"run_id": run_id}})
            return {"status": "SKIPPED", "reason_code": "HOLIDAY_NO_PAST_PERIOD", "run_id": run_id,
                    "skipped_types": job["skipped_types"]}
        # 2 history: only the missing days, one load_range call at most
        t0 = time.monotonic()
        say("SYNCING", "history")
        all_periods = [x for v in pl["learn"].values() for x in v]
        ss_all = seasons(all_periods, p)
        need_start, learn_end = ss_all[0][0], ss_all[-1][1]
        yesterday = today - timedelta(days=1)
        if trigger == TRIGGER_AUTO:             # K3: only days the D-1 load really synced
            yesterday = min(yesterday, last_synced_day(today))
            job["data_end"] = str(yesterday)
        forced = _force_ranges(force_reload, need_start, min(learn_end, yesterday))
        if forced:
            say("SYNCING", "force_reload")
            job["force_reload"] = _reload(forced, history_path, fetch, min_free_gb)
        missing = first_missing(need_start, min(learn_end, yesterday), ok_ranges(history_path))
        job["need"] = {"start": str(need_start), "learn_end": str(learn_end), "end": str(yesterday)}
        if missing is not None:
            kw = {} if min_free_gb is None else {"min_free_gb": min_free_gb}
            res = history.load_range(missing, yesterday, path=history_path, fetch=fetch, **kw)
            job["load"] = {k: res.get(k) for k in ("range", "load_id", "rows", "qty", "estimated_bytes", "grown_bytes",
                                                   "file_bytes", "rows_outside_range")}
        steps["history"] = round(time.monotonic() - t0, 1)
        cov = history.coverage(history_path)
        job["history"] = {k: cov.get(k) for k in ("min_date", "max_date", "n_rows", "n_days")}
        if not cov.get("n_rows"):
            raise AppError("HOLIDAY_HISTORY_EMPTY", 409, detail="the history cache holds no row", rows=0)
        lo_have, hi_have = date.fromisoformat(cov["min_date"]), date.fromisoformat(cov["max_date"])
        # 3 learn: one matrix per season, the frame released before the next one
        t0 = time.monotonic()
        say("PREPARING_DATA", "matrix")
        ex = hl.excluded_days(store.calendar_tuples(cal), p)       # the break days (an anchor day changes nothing here)
        anc = anchors(cal)
        obs = {t: [] for t in pl["learn"]}
        no_data = {t: 0 for t in pl["learn"]}
        n_missing_days = 0              # K3 (B-3): days of the seasons NOT covered by an OK load of the cache
        n_days_no_rows = 0              # days covered but without any row (e.g. every warehouse closed): information only
        covered = ok_ranges(history_path)
        for s0, s1 in ss_all:
            if trigger == TRIGGER_AUTO:         # K5: stop between seasons when the machine runs short of RAM
                ram = free_ram_mb()
                if ram is not None and ram < RAM_STOP_MB:
                    raise AppError("HOLIDAY_RAM_LOW", 507, detail=f"free RAM {ram:.0f} MB < {RAM_STOP_MB} MB",
                                   free_ram_mb=round(ram), stop_mb=RAM_STOP_MB)
            a, b = max(s0, lo_have), min(s1, hi_have)
            members = [(t, S, n, e) for t, v in pl["learn"].items() for S, n, e in v
                       if s0 <= S <= s1]
            usable = [m for m in members if a <= b and m[1] - timedelta(days=p.base_to + p.anchor_shift) >= a
                      and m[1] <= b]
            for t, S, _n, _e in members:
                if (t, S, _n, _e) not in usable:
                    no_data[t] += 1
            if not usable:
                continue
            df = history.read_frame(history_path, start=a, end=b)
            days_with_rows = int(df["order_date"].nunique()) if len(df) else 0
            n_unc = uncovered_days(a, b, covered)
            # B-4: counted up to the END of the season (s1), not cut at the last day the cache holds: a period that just
            # became past whose last observed day (k = +14) is not loaded yet (today's D-1 not done) is missing data
            n_missing_days += uncovered_days(a, s1, covered)
            n_days_no_rows += max(0, (b - a).days + 1 - days_with_rows - n_unc)
            M = hl.build_matrix(df, a, b)
            del df
            for t, S, n, _e in usable:
                obs[t].append(hl.observe_holiday(M, t, S, n, ex, p, anchor=anc.get((t, S, _e))))
            del M
        steps["matrix"] = round(time.monotonic() - t0, 1)
        job["n_missing_days"] = n_missing_days            # K3: the gate of an AUTO run holds on missing days
        job["n_days_no_rows"] = n_days_no_rows
        if n_missing_days:
            job["warnings"].append(f"{n_missing_days} day(s) inside the seasons were never loaded into the history "
                                   "(read as 0)")
        if n_days_no_rows:
            job["warnings"].append(f"{n_days_no_rows} loaded day(s) inside the seasons have no row (no order, e.g. "
                                   "holiday closing; read as 0)")
        t0 = time.monotonic()
        say("TRAINING", "learn")
        learned = []
        for t, ob in obs.items():
            if no_data[t]:
                job["warnings"].append(f"{t}: {no_data[t]} past period(s) before the first day of the history, not used")
            if not ob:
                job["skipped_types"][t] = SKIP_NO_DATA
                continue
            lt = hl.learn_type(ob, p)
            learned.append(lt)
            job["types"].append(_type_info(lt))
        steps["learn"] = round(time.monotonic() - t0, 1)
        if not learned:
            raise AppError("HOLIDAY_HISTORY_EMPTY", 409, detail="no past period inside the history days",
                           history=job["history"])
        t0 = time.monotonic()
        say("PUBLISHING", "store")
        st = _settings()
        lengths = {t: max(v)[1] for t, v in pl["learn"].items()}          # the latest learned period of each type
        ceil = ceiling.for_run(learned, lengths, st.max_increase_hard, st.max_increase_mode)
        job["ceiling"] = {t: d["value"] for t, d in ceil["types"].items()}
        if trigger == TRIGGER_AUTO:
            # B-5: no computed ceiling of an AUTO run is applied before its gate sets the types it compared day by day
            ceil["applies_to"] = []
        status = store.STATUS_CHECKING if trigger == TRIGGER_AUTO else store.STATUS_DONE
        extra = {"ceiling": ceil, "trigger": trigger}
        if trigger == TRIGGER_AUTO:
            # 1419-4a: the actual / base of the ALL level per learned year and k (learn.py f_all_by_year, NaN stored as
            # None) for the gate item he_so_ve_0 of a first learning (auto._actual_near_zero); an AUTO run only
            extra["actual_by_year"] = {lt.holiday_type: lt.diagnostics.get("f_all_by_year") or {} for lt in learned}
        written = _write(run_id, sk, learned, cal, params, started, status=status, extra_summary=extra)
        steps["store"] = round(time.monotonic() - t0, 1)
        steps["total"] = round(time.monotonic() - t_all, 1)
        job["written"] = {k: written[k] for k in ("n_factors", "n_sku_multipliers")}
        job["memory"] = _memory(meter)
        meter = None
        _add_job_summary(run_id, job)
        gate = None
        if trigger == TRIGGER_AUTO:
            from . import auto
            say("PUBLISHING", "gate")
            gate = auto.run_gate(run_id, sk, cal, history_path=history_path)
            status = gate["status"]
        else:
            # 1419-4a: a manual run passes no gate (DONE as before); a factor above 0 in the run in use before it and
            # exactly 0 now only adds summary_json["zero_warning"] + one WARNING alert (never raises)
            from . import auto
            auto.manual_zero_warning(run_id, sk)
        log.info("holiday learn done", extra={"ctx": {"run_id": run_id, "status": status, "trigger": trigger,
                                                      "types": [x["holiday_type"] for x in job["types"]]}})
        return {"status": status, "run_id": run_id, "scope_key": sk, "trigger": trigger,
                "reason_code": "HOLIDAY_LEARN_HELD" if status == store.STATUS_HELD else None,
                "gate": None if gate is None else {k: gate.get(k) for k in ("ok", "failed", "change_pct")},
                "ceiling": job["ceiling"],
                "types": [{k: x[k] for k in ("holiday_type", "window", "n_sku_own", "n_sku_group")}
                          for x in job["types"]], "skipped_types": job["skipped_types"],
                "rows_loaded": (job["load"] or {}).get("rows"), "warnings": job["warnings"]}
    except BaseException as e:
        job["error"] = getattr(e, "code", type(e).__name__)
        job["error_detail"] = (getattr(e, "detail", None) or "")[:500] if isinstance(e, AppError) else None
        job["memory"] = _memory(meter) if meter is not None else job.get("memory")
        steps["total"] = round(time.monotonic() - t_all, 1)
        try:
            _fail_row(run_id, started, sk, cal, params, job)
        except Exception:  # noqa: BLE001 - the original error is the one reported
            log.warning("holiday learn: run row not closed", exc_info=True, extra={"ctx": {"run_id": run_id}})
        raise


def _write(run_id, sk, learned, cal, params, started, **kw) -> dict:
    conn = db.connect()
    try:
        # the RUNNING row is replaced by the DONE (CHECKING) row in ONE transaction (replace_running)
        return store.write_learned(conn, run_id, sk, learned, cal, params, started_at=started, replace_running=True,
                                   **kw)
    finally:
        conn.close()


def _add_job_summary(run_id: str, job: dict) -> None:
    with db.tx() as c:
        r = c.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()
        summary = json.loads(r[0] or "{}") if r else {}
        summary["job"] = store._jsafe(job)
        c.execute("UPDATE holiday_learn_runs SET summary_json=? WHERE run_id=?",
                  (json.dumps(summary, ensure_ascii=False, allow_nan=False), run_id))


def _fail_row(run_id, started, sk, cal, params, job) -> None:
    """FAILED: the RUNNING row updated (inserted again if it is missing)."""
    with db.tx() as c:
        if c.execute("SELECT 1 FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone() is None:
            c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key, params_json, summary_json, "
                      "calendar_json) VALUES (?,?,?,?,?,?,?)",
                      (run_id, started, STATUS_RUNNING, sk, json.dumps(params, ensure_ascii=False), "{}",
                       json.dumps(store.calendar_dicts(cal), ensure_ascii=False)))
    with db.read() as c:
        row = db.one(c, "SELECT status FROM holiday_learn_runs WHERE run_id=?", (run_id,))
    if row and row["status"] in (store.STATUS_DONE, store.STATUS_HELD):
        return                      # stored already (the error came after): keep the DONE / HELD row
    _end_row(run_id, STATUS_FAILED, job)


# ------------------------------------------------------------------ read views (API)
def _scope_or_none() -> str | None:
    try:
        return check_source()
    except AppError:
        return None


def _latest(c, scope: str | None, done_only: bool) -> dict | None:
    where, args = [], []
    if scope is not None:
        where.append("scope_key=?")
        args.append(scope)
    if done_only:
        where.append("status=?")
        args.append(store.STATUS_DONE)
    sql = ("SELECT run_id, status, scope_key, started_at, finished_at, summary_json FROM holiday_learn_runs"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY started_at DESC, rowid DESC LIMIT 1")
    return db.one(c, sql, args)


def factors_applied() -> bool:
    """True while holiday_effect.enabled is ON: a finished learning run is then applied to the next Excel files
    (adjust.load); unreadable settings count as OFF, as adjust.settings does."""
    from . import adjust
    return bool(adjust.settings().enabled)


def status_view(history_path=None) -> dict:
    """GET /api/holiday-effect/status (read only)."""
    scope = _scope_or_none()
    with db.read() as c:
        last = _latest(c, scope, False)
        done = _latest(c, scope, True)
        running = db.one(c, "SELECT id, status FROM job_runs WHERE job_type=? AND status IN ('PENDING', 'RUNNING') "
                            "ORDER BY created_at DESC, rowid DESC LIMIT 1", (JOB_TYPE,))
        types = []
        if done is not None:
            summary = json.loads(done["summary_json"] or "{}")
            conf = {}
            for r in db.rows(c, "SELECT holiday_type, confidence, COUNT(*) AS n FROM holiday_factors WHERE run_id=? "
                                "AND scope_key=? AND level='ALL' AND in_window=1 GROUP BY holiday_type, confidence "
                                "ORDER BY holiday_type, confidence", (done["run_id"], done["scope_key"])):
                conf.setdefault(r["holiday_type"], {})[r["confidence"]] = r["n"]
            for m in summary.get("types", []):
                d = m.get("diagnostics") or {}
                types.append({"holiday_type": m["holiday_type"], "window": m.get("window"),
                              "confidence_levels": conf.get(m["holiday_type"], {}),
                              "n_sku_own": d.get("n_sku_own"), "n_sku_group": d.get("n_sku_group"),
                              "years": m.get("years", []), "last_data_day": m.get("last_data_day")})
    hist = None
    try:
        cov = history.coverage(history_path)
        hist = {k: cov[k] for k in ("min_date", "max_date", "n_rows", "n_days")}
    except FileNotFoundError:
        pass
    out_last = None
    if last is not None:
        s = json.loads(last["summary_json"] or "{}")
        out_last = {k: last[k] for k in ("run_id", "status", "started_at", "finished_at")}
        out_last["summary"] = s.get("job") or {}
    auto_info = None
    try:                                    # 1.4.18: automatic learning, upcoming periods (x1.0 flag), held run
        from . import auto
        with db.read() as c:
            auto_info = auto.status_info(c, today_vn(), scope)
    except Exception:  # noqa: BLE001 - the status page never fails because of this part
        log.warning("holiday auto status not read", exc_info=True)
    return {"scope_key": scope, "last_run": out_last, "learned_run_id": done["run_id"] if done else None,
            "types": types, "history": hist, "running": running is not None,
            "running_job_id": running["id"] if running else None, "applied_to_forecast": factors_applied(),
            "auto": auto_info}


def factors_view(holiday_type: str | None = None, level: str = "ALL", limit: int = 500) -> dict:
    """GET /api/holiday-effect/factors: holiday_factors of the newest DONE run (of the active BIGQUERY scope, else of any
    scope), filtered by type and level (the stored level: ALL / FC / ABC / FC_ABC)."""
    scope = _scope_or_none()
    with db.read() as c:
        done = _latest(c, scope, True)
        if done is None:
            return {"run_id": None, "items": [], "total": 0, "limit": limit}
        where, args = ["run_id=?", "scope_key=?"], [done["run_id"], done["scope_key"]]
        if holiday_type:
            where.append("holiday_type=?")
            args.append(norm_type(holiday_type))
        where.append("level=?")
        args.append(level)
        w = " AND ".join(where)
        total = c.execute(f"SELECT COUNT(*) FROM holiday_factors WHERE {w}", args).fetchone()[0]
        items = db.rows(c, f"SELECT holiday_type, level, fc_id, abc, rel_day, factor, base_units, n_series, confidence, "
                           f"in_window FROM holiday_factors WHERE {w} ORDER BY holiday_type, level, fc_id, abc, rel_day "
                           "LIMIT ?", (*args, int(limit)))
    for r in items:
        r["in_window"] = bool(r["in_window"])
    return {"run_id": done["run_id"], "scope_key": done["scope_key"], "items": items, "total": total, "limit": limit}


__all__ = ["JOB_TYPE", "run_learn", "status_view", "factors_view", "check_source", "plan", "seasons", "first_missing",
           "ok_ranges"]
