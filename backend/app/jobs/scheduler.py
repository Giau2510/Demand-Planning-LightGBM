"""In-process scheduler (runs inside the backend on the Windows workstation; no cloud scheduler).

Every tick (default 30 s) it reads the saved schedule and decides, in Vietnam time, which jobs are due. Each flow has
its own switch (1.1.8, see jobs/flows.py) and is planned only when that switch is ON:
  D0_SYNC       schedule.d0_enabled    at each configured slot (default 08:00..18:00 every 2h); 1.4.13: while
                                       schedule.d0_paused_until is in the future a due slot is recorded SKIPPED
                                       PAUSED_FOR_MAINTENANCE (never run or caught up later; see app/d0_pause.py)
  D1_SYNC       schedule.d1_enabled    from `d1_signal_poll_start`, polling the completion signal; after
                                       `d1_fallback_time` it verifies the source has a plausible full day before syncing
  TRAIN_PUBLISH schedule.train_enabled at `train_time` (BIGQUERY: only once today's D-1 succeeded - the scheduled
                                       D1_SYNC or, 1.2.1, a manual regular D-1 run of today, see flows.d1_success_today)
  EOD_FORECAST_SNAPSHOT schedule.eod_enabled   at `eod_time` (1.2.6, default OFF, 23:55): backup of the next 7 forecast days
  ACTUAL_CLOSE          schedule.close_enabled at `close_time` (1.2.6, default OFF, 23:59): close of the day's actual
                        Both carry the business date of their slot (params.business_date, Vietnam date): a run after
                        midnight (grace, retry, catch-up) still works on that day. The slot of YESTERDAY is caught up
                        once when it was missed; older days are recorded as missed. Slots before the moment this version
                        first ran (sync_state 'flows_first_seen') are never run or caught up.
  FORECAST_REFRESH      schedule.refresh_enabled AND daily_forecast.enabled (1.3.1, default OFF): forecast refresh of
                        today with the model in use, once today's D-1 succeeded; one attempt every
                        refresh_retry_minutes until PUBLISHED, never
                        after refresh_deadline (train_catchup_policy does not apply). No PUBLISHED by the deadline: ONE
                        STALE_FORECAST record + ERROR alert for the day. Planned before TRAIN_PUBLISH (both heavy).
                        An attempt waiting for its retry (e.g. LOCKED) counts as under way until the deadline; one still
                        waiting after the deadline (or its day) is closed SKIPPED REFRESH_DEADLINE_PASSED.
  ACCURACY_REPORT       schedule.report_enabled AND daily_forecast.enabled (1.3.1, default OFF, light job): weekly, on
                        ISO weekday report_weekday at report_time; a missed slot runs once later the same day, earlier
                        weeks are never caught up.
1.4.0 SEL2 (sel2_pipeline.enabled True; False = the emergency switch: every plan above exactly as 1.3.1):
  TRAIN_PUBLISH         not run: its slot is recorded SKIPPED SEL2_PIPELINE_ACTIVE
  FORECAST_REFRESH      as above (D-1, retries, deadline, stale verdict) but runs the SEL2 pipeline (ml/sel2/jobs.py:
                        AVG_DEMAND read, then sel2-day in a child process; the export follows the publication); published
                        = a SEL2 run of today. On the retraining weekday it waits while today's CANDIDATE_TRAIN is
                        planned / PENDING / RUNNING / RETRY_WAIT until prev_week_deadline, then runs with the previous
                        week's models (flag MODEL_PREV_WEEK); once that training SUCCEEDED, ONE forced re-run of the day
                        (key FORECAST_REFRESH:<day>:RERUN, until refresh_deadline) publishes a new run + export version.
  CANDIDATE_TRAIN       schedule.train_enabled: on ISO weekday retrain_weekday once today's D-1 succeeded (heavy). On
                        another weekday, when a model of this week's origin (the latest retrain_weekday) has no
                        SUCCEEDED training: ONE catch-up CANDIDATE_TRAIN:<origin>:CATCHUP (same origin, same data
                        before it) once today's Excel exists or from export_deadline; once it SUCCEEDED, ONE forced
                        re-run of today (key FORECAST_REFRESH:<day>:RERUN, until refresh_deadline) as above.
                        1.4.16 (lot G): a catch-up that FAILED OPEN_HOURS_INVALID (data not ready, not a training error)
                        gets at most two more attempts, keys <origin key>:CATCHUP2 / :CATCHUP3, at most one attempt
                        of the chain per Vietnam day, under the same conditions plus: outside the production windows,
                        no operations lock file, free RAM / commit at the heavy-job thresholds (api/heavy_guard), and
                        a read-only check that the open hours now pass the training's rule (sel2_jobs.open_hours_ready,
                        at most every CATCHUP_RETRY_RECHECK; an error = not retried).
  FORECAST_EXPORT       schedule.refresh_enabled: at export_deadline, ONE stale Excel of today when no SEL2 run is
                        published and no export exists (key FORECAST_EXPORT:<day>:STALE); from avg_reexport_time (None =
                        off) ONE job per day re-exporting when the AVG_DEMAND table changed (key FORECAST_EXPORT:<day>:AVG)
  SPIKE_LINES           1.4.8 (SEL2 on, schedule.refresh_enabled, BIGQUERY, today's D-1 succeeded): ONE job per day (key
                        SPIKE_LINES:<day>, never retried; spike_lines.py, child process): SO lines into so_lines_cache,
                        spike flags, excess. sel2_pipeline.spike_cleaning False (default): planned only once today's
                        FORECAST_REFRESH has finished (a SEL2 run of today published, or refresh_deadline passed) and no
                        refresh / CANDIDATE_TRAIN is under way - every other plan exactly as 1.4.7. True: planned right
                        after today's D-1; today's FORECAST_REFRESH and CANDIDATE_TRAIN (weekly and catch-up) wait while
                        it is planned / PENDING / RUNNING, at most spike_lines.WAIT_MAX (45 min) after its row was created.
                        Child limit: 45 min; the first full flag run of the scope (no full-flags marker yet) 120 min in
                        both switch states. With the switch True such a run makes today's FORECAST_REFRESH and
                        CANDIDATE_TRAIN queue behind it after WAIT_MAX (one heavy job at a time): the rollout does the
                        first full run with the switch False right after the install.
  HOLIDAY_LEARN         1.4.18 (holiday_effect.auto_learn_enabled, BIGQUERY): from 04:00 (holiday/auto.CHECK_TIME) the
                        due rule of holiday/auto.py is checked once per day, and again at the next tick after a change of
                        the holiday calendar (auto.request marker); while it could not plan (another holiday learning under
                        way, blocked window, operations lock, low RAM / commit) it looks again every HOLIDAY_AUTO_RECHECK.
                        Due -> ONE job HOLIDAY_LEARN:AUTO:<day>:<signature> (trigger SCHEDULE, params trigger AUTO), only
                        with the checks of the heavy buttons (_catchup_retry_guards); never retried (runner treats :AUTO:
                        like a manual heavy key); the runner keeps one heavy job at a time. Its result is applied only
                        after the safety gate (DONE), else HELD.

Missed slots (machine off / app closed) are recorded as SKIPPED (MISSED_SLOT_NO_BACKFILL). For D0 the policy
`d0_catchup_policy` decides: LATEST_ONCE = at most ONE catch-up snapshot of TODAY (stamped with the real time, flagged
catch-up), SKIP = none. Nothing is back-dated; earlier days are never caught up.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from .. import db
from .. import settings_service as ss
from ..timeutil import VN_TZ, now_iso, now_utc, now_vn, parse_iso, vn_slot
from .. import d0_pause
from . import resources, runner

log = logging.getLogger("df.scheduler")
MAX_MISSED_LOOKBACK_DAYS = 14
# 1.3.1: a refresh row still PENDING this long after its deadline belongs to no live attempt (a starting job leaves
# PENDING at once); a younger one is left to the job that is starting
PENDING_CLOSE_AFTER = timedelta(minutes=5)
# 1.2.13: explanation caches (a run's whole panel, SHAP traces) are given back after this long without a request
IDLE_CACHE_SECONDS = 30 * 60
# 1.4.16 (lot G): extra catch-up attempts of a weekly origin after a catch-up that FAILED because its input was not ready
CATCHUP_RETRY_SUFFIXES = ("CATCHUP2", "CATCHUP3")     # at most two more attempts per origin
CATCHUP_RETRY_REASONS = ("OPEN_HOURS_INVALID",)        # = ml/sel2/errors.OPEN_HOURS_INVALID; never a training error
CATCHUP_RETRY_RECHECK = timedelta(minutes=30)          # the open-hours check (a scan of the window) at most this often
_catchup_ready: dict = {}                              # (key, Vietnam day) -> (time checked, result)
# 1.4.18 automatic holiday learning: state of the last check of this process (day, time, request marker, final)
HOLIDAY_AUTO_RECHECK = timedelta(minutes=30)
_holiday_checked: dict = {}
_PKG = __name__.rsplit(".", 2)[0]


def d0_key(d: date, hhmm: str) -> str:
    return f"D0_SYNC:{d.isoformat()}T{hhmm}"


def catchup_keys(weekly_key: str) -> tuple[str, ...]:
    """1.4.16: the catch-up keys of a weekly CANDIDATE_TRAIN key, in order (<key>:CATCHUP, :CATCHUP2, :CATCHUP3)."""
    return (f"{weekly_key}:CATCHUP", *(f"{weekly_key}:{s}" for s in CATCHUP_RETRY_SUFFIXES))


DAY_END_FLOWS = (("EOD_FORECAST_SNAPSHOT", "eod"), ("ACTUAL_CLOSE", "close"))     # 1.2.6 (job type, flow)


def plan(now: datetime, sched, active_source: str, last_heartbeat: datetime | None, conn,
         first_seen: dict | None = None, inflight=()) -> list[dict]:
    """Pure-ish planning step (reads job_runs only). Returns actions:
    {"action": "run"|"skip", job_type, key, trigger, scheduled_for, params, reason}
    inflight: keys submitted to the scheduler's workers and not finished yet (1.3.1: used by FORECAST_REFRESH only)."""
    actions: list[dict] = []
    today = now.date()
    existing = {r["idempotency_key"]: r for r in db.rows(
        conn, "SELECT idempotency_key, status, next_attempt_at, created_at, reason_code FROM job_runs "
              "WHERE created_at>=?",
        ((now_utc() - timedelta(days=MAX_MISSED_LOOKBACK_DAYS + 2)).isoformat(),))}
    grace = timedelta(minutes=sched.slot_grace_minutes)
    on = {"D0_SYNC": sched.d0_enabled, "D1_SYNC": sched.d1_enabled, "TRAIN_PUBLISH": sched.train_enabled,
          "EOD_FORECAST_SNAPSHOT": sched.eod_enabled, "ACTUAL_CLOSE": sched.close_enabled,
          "FORECAST_REFRESH": sched.refresh_enabled, "ACCURACY_REPORT": sched.report_enabled}
    since = {"D0_SYNC": parse_iso(sched.d0_enabled_at), "D1_SYNC": parse_iso(sched.d1_enabled_at),
             "TRAIN_PUBLISH": parse_iso(sched.train_enabled_at),
             **{jt: parse_iso(getattr(sched, f"{f}_enabled_at")) or parse_iso((first_seen or {}).get(f))
                for jt, f in DAY_END_FLOWS}}
    day_end_time = {"EOD_FORECAST_SNAPSHOT": sched.eod_time, "ACTUAL_CLOSE": sched.close_time}
    sel2 = ss.get("sel2_pipeline", conn)                # 1.4.0: enabled False = exact 1.3.1 planning
    if sel2.enabled:
        on.update({"CANDIDATE_TRAIN": sched.train_enabled, "FORECAST_EXPORT": sched.refresh_enabled})

    def live(jt: str, slot: datetime) -> bool:
        """The flow is ON and the slot is not earlier than the moment it was switched on. An end-of-day flow without
        that moment (no switch-on time and not yet seen by a scheduler tick) runs nothing."""
        if jt in day_end_time and since[jt] is None:
            return False
        return on[jt] and (since[jt] is None or slot >= since[jt])

    # ---- missed days since the last heartbeat (machine off for whole days) - only flows that are ON
    if last_heartbeat:
        start = max(last_heartbeat.date(), today - timedelta(days=MAX_MISSED_LOOKBACK_DAYS))
        d = start
        while d < today:
            for t in sched.d0_times:
                k = d0_key(d, t)
                if live("D0_SYNC", vn_slot(d, t)) and k not in existing and vn_slot(d, t) > last_heartbeat:
                    # 1.4.13: a slot that fell inside a maintenance pause is recorded as such, evaluated later or not
                    paused = d0_pause.slot_paused(sched, vn_slot(d, t))
                    actions.append({"action": "skip", "job_type": "D0_SYNC", "key": k, "trigger": "SCHEDULE",
                                    "scheduled_for": vn_slot(d, t).isoformat(),
                                    "reason": d0_pause.REASON_CODE if paused else "MISSED_SLOT_NO_BACKFILL"})
            late = [(jt, day_end_time[jt]) for jt, _f in DAY_END_FLOWS] if d < today - timedelta(days=1) else []
            for jt, t in (("D1_SYNC", sched.d1_fallback_time), ("TRAIN_PUBLISH", sched.train_time), *late):
                k = f"{jt}:{d.isoformat()}"
                if live(jt, vn_slot(d, t)) and k not in existing and vn_slot(d, t) > last_heartbeat:
                    actions.append({"action": "skip", "job_type": jt, "key": k, "trigger": "SCHEDULE",
                                    "scheduled_for": vn_slot(d, t).isoformat(), "reason": "MISSED_SLOT_NO_BACKFILL"})
            d += timedelta(days=1)

    # ---- D0 slots today
    due_slots = [t for t in sched.d0_times if vn_slot(today, t) <= now and live("D0_SYNC", vn_slot(today, t))]
    missed = []
    for t in due_slots:
        k = d0_key(today, t)
        if k in existing:
            continue
        slot = vn_slot(today, t)
        if d0_pause.slot_paused(sched, slot):           # 1.4.13: maintenance pause of the D0 slots only
            # recorded once, never run later: not "missed", so no catch-up after the pause either
            actions.append({"action": "skip", "job_type": "D0_SYNC", "key": k, "trigger": "SCHEDULE",
                            "scheduled_for": slot.isoformat(), "reason": d0_pause.REASON_CODE})
        elif now - slot <= grace:
            actions.append({"action": "run", "job_type": "D0_SYNC", "key": k, "trigger": "SCHEDULE",
                            "scheduled_for": slot.isoformat(), "params": {"scheduled_slot": slot.isoformat()}})
        else:
            missed.append(t)
            actions.append({"action": "skip", "job_type": "D0_SYNC", "key": k, "trigger": "SCHEDULE",
                            "scheduled_for": slot.isoformat(), "reason": "MISSED_SLOT_NO_BACKFILL"})
    # 1.4.13: no catch-up while the maintenance pause is active (the missed slots stay MISSED, they are not run later)
    if missed and sched.d0_catchup_policy == "LATEST_ONCE" and not d0_pause.is_paused(sched, now):
        latest = missed[-1]
        later_due = any(vn_slot(today, t) > vn_slot(today, latest) and now - vn_slot(today, t) <= grace
                        for t in due_slots)
        ck = f"D0_SYNC:{today.isoformat()}:CATCHUP"
        if not later_due and ck not in existing:
            actions.append({"action": "run", "job_type": "D0_SYNC", "key": ck, "trigger": "CATCH_UP",
                            "scheduled_for": vn_slot(today, latest).isoformat(),
                            "params": {"scheduled_slot": vn_slot(today, latest).isoformat(), "is_catch_up": True}})

    # ---- D-1 sync (BigQuery only)
    k1 = f"D1_SYNC:{today.isoformat()}"
    d1_slot = vn_slot(today, sched.d1_signal_poll_start)
    if live("D1_SYNC", d1_slot) and d1_slot <= now and k1 not in existing:
        if active_source != "BIGQUERY":
            actions.append({"action": "skip", "job_type": "D1_SYNC", "key": k1, "trigger": "SCHEDULE",
                            "scheduled_for": vn_slot(today, sched.d1_signal_poll_start).isoformat(),
                            "reason": "NOT_APPLICABLE_FOR_SOURCE"})
        else:
            actions.append({"action": "run", "job_type": "D1_SYNC", "key": k1, "trigger": "SCHEDULE",
                            "scheduled_for": vn_slot(today, sched.d1_signal_poll_start).isoformat(), "params": {}})

    # ---- 1.4.8 SO-line step, spike cleaning ON: right after today's D-1, the refresh and the trainings wait for it
    spikes = sel2.enabled and sched.refresh_enabled and active_source == "BIGQUERY"
    spike_wait = (_plan_spike_lines_first(now, conn, existing, k1, actions, inflight)
                  if spikes and sel2.spike_cleaning else False)

    # ---- 1.4.0 weekly training of the SEL2 candidates (before the refresh: on that day the refresh waits for it)
    train_wait = (_plan_candidate_train(now, sel2, active_source, conn, existing, k1, actions, inflight,
                                        spike_wait=spike_wait)
                  if sel2.enabled and sched.train_enabled else False)

    # ---- 1.3.1 forecast refresh: planned first; a training due in the same tick waits for the next tick
    refresh_now = (_plan_refresh(now, sched, active_source, conn, existing, k1, actions, inflight,
                                 sel2=sel2.enabled, train_wait=train_wait or spike_wait)
                   if sched.refresh_enabled else False)
    if sel2.enabled and sched.refresh_enabled and active_source == "BIGQUERY":
        _plan_sel2_followups(now, sched, sel2, conn, existing, actions, inflight)
    if sel2.enabled and sched.train_enabled and not spike_wait:
        _plan_candidate_catchup(now, sel2, active_source, conn, existing, actions, inflight)
    # ---- 1.4.8 SO-line step, spike cleaning OFF: only after today's forecast refresh (the Excel timing unchanged)
    if spikes and not sel2.spike_cleaning:
        _plan_spike_lines_after(now, sched, conn, existing, k1, actions, inflight, refresh_now)

    # ---- training + publish
    kt = f"TRAIN_PUBLISH:{today.isoformat()}"
    train_slot = vn_slot(today, sched.train_time)
    if sel2.enabled:
        if live("TRAIN_PUBLISH", train_slot) and train_slot <= now and kt not in existing:
            actions.append({"action": "skip", "job_type": "TRAIN_PUBLISH", "key": kt, "trigger": "SCHEDULE",
                            "scheduled_for": train_slot.isoformat(), "reason": "SEL2_PIPELINE_ACTIVE"})
    elif live("TRAIN_PUBLISH", train_slot) and train_slot <= now and kt not in existing:
        late = now - train_slot > grace
        d1_ok = existing.get(k1, {}).get("status") == "SUCCEEDED"
        if not d1_ok and active_source == "BIGQUERY":
            from .flows import d1_success_today
            d1_ok = d1_success_today(conn, now) is not None
        if active_source == "BIGQUERY" and not d1_ok:
            pass  # wait for D-1; re-evaluated every tick (visible as pending on the dashboard)
        elif refresh_now:
            pass  # 1.3.1: the forecast refresh starts first (one heavy job at a time); planned again on the next tick
        elif late and sched.train_catchup_policy == "SKIP":
            actions.append({"action": "skip", "job_type": "TRAIN_PUBLISH", "key": kt, "trigger": "SCHEDULE",
                            "scheduled_for": train_slot.isoformat(), "reason": "MISSED_SLOT_NO_BACKFILL"})
        else:
            actions.append({"action": "run", "job_type": "TRAIN_PUBLISH", "key": kt,
                            "trigger": "CATCH_UP" if late else "SCHEDULE", "scheduled_for": train_slot.isoformat(),
                            "params": {}})

    # ---- 1.2.6 end of day: forecast backup + actual close of the slot's business date (yesterday's missed slot once)
    for jt, _f in DAY_END_FLOWS:
        for d in (today - timedelta(days=1), today):
            slot = vn_slot(d, day_end_time[jt])
            k = f"{jt}:{d.isoformat()}"
            if live(jt, slot) and slot <= now and k not in existing:
                actions.append({"action": "run", "job_type": jt, "key": k,
                                "trigger": "SCHEDULE" if now - slot <= grace else "CATCH_UP",
                                "scheduled_for": slot.isoformat(), "params": {"business_date": d.isoformat()}})

    # ---- 1.3.1 weekly accuracy report (light job): its weekday slot; a missed slot runs once later the same day,
    # earlier weeks are never caught up
    if sched.report_enabled:
        _plan_report(now, sched, conn, existing, grace, actions)

    # ---- 1.4.18 automatic holiday learning (own switch holiday_effect.auto_learn_enabled)
    _plan_holiday_auto(now, conn, existing, actions, active_source, inflight, sched)

    # ---- 1.3.1: a refresh attempt still waiting (LOCKED / retry) after its day's deadline is closed, never left open
    for k, r in existing.items():
        if k.startswith("FORECAST_REFRESH:") and r["status"] in ("RETRY_WAIT", "PENDING") \
                and not _refresh_retry_allowed(k, r.get("created_at"), now, sched) \
                and (r["status"] == "RETRY_WAIT" or _older_than(r.get("created_at"), PENDING_CLOSE_AFTER)):
            actions.append({"action": "close", "job_type": "FORECAST_REFRESH", "key": k, "trigger": "SCHEDULE",
                            "scheduled_for": None, "reason": "REFRESH_DEADLINE_PASSED"})

    # ---- retries that are due (a flow switched OFF is not retried; 1.4.16: MANUAL jobs of CANDIDATE_TRAIN / SPIKE_LINES
    # are never retried; other manual jobs keep the old behaviour)
    refresh_first = sched.refresh_enabled and _refresh_under_way(now, sched, conn, existing, inflight, refresh_now)
    for k, r in existing.items():
        if r["status"] == "RETRY_WAIT" and runner.is_manual_heavy_key(k.split(":", 1)[0], k):
            # 1.4.16: the run buttons' checks (windows, memory, lock) are not repeated by a retry; a row left waiting
            # (app stopped before it started, or an older version) is closed SKIPPED at once, never left RETRY_WAIT
            # (it would count as busy for SPIKE_LINES planning and the run buttons)
            actions.append({"action": "close", "job_type": k.split(":", 1)[0], "key": k, "trigger": "MANUAL",
                            "scheduled_for": None, "reason": runner.MANUAL_NOT_RETRIED})
            continue
        if r["status"] == "RETRY_WAIT" and (not r["next_attempt_at"] or parse_iso(r["next_attempt_at"]) <= now_utc()):
            jt = k.split(":", 1)[0]
            if jt == "FORECAST_REFRESH" and not _refresh_retry_allowed(k, r.get("created_at"), now, sched):
                continue    # 1.3.1: only today's attempts, never after refresh_deadline (closed above)
            if jt == "TRAIN_PUBLISH" and refresh_first:
                continue    # 1.3.1: today's forecast refresh goes first (one heavy job at a time); a later tick
            if jt in runner.JOB_TYPES and on.get(jt, True):
                actions.append({"action": "run", "job_type": jt, "key": k, "trigger": "RETRY", "scheduled_for": None,
                                "params": {}})
    return actions


def _refresh_day(key: str, created_at: str | None) -> str | None:
    """Business date of a refresh attempt: from its key FORECAST_REFRESH:<day>:<suffix>, else (a manual job of the
    flow API, FORECAST_REFRESH:MANUAL:<id>) the Vietnam day it was created on."""
    parts = key.split(":")
    if len(parts) >= 3 and len(parts[1]) == 10 and parts[1][4] == "-" and parts[1][7] == "-":
        return parts[1]
    at = parse_iso(created_at)
    return at.astimezone(VN_TZ).date().isoformat() if at else None


def _refresh_retry_allowed(key: str, created_at: str | None, now: datetime, sched) -> bool:
    """A waiting refresh attempt may still run: it belongs to today and today's refresh_deadline has not passed."""
    return _refresh_day(key, created_at) == now.date().isoformat() and now <= vn_slot(now.date(), sched.refresh_deadline)


def _older_than(created_at: str | None, age: timedelta) -> bool:
    at = parse_iso(created_at)
    return at is None or now_utc() - at > age


def _refresh_under_way(now: datetime, sched, conn, existing: dict, inflight, refresh_now: bool) -> bool:
    """1.3.1 (schedule.refresh_enabled is ON): a forecast refresh attempt of today is planned in this tick, or before
    today's refresh_deadline it is PENDING, RUNNING, RETRY_WAIT or in the scheduler's workers, with daily_forecast ON:
    a due TRAIN_PUBLISH retry then waits for a later tick."""
    if refresh_now:
        return True
    today = now.date()
    if now > vn_slot(today, sched.refresh_deadline) or not ss.get("daily_forecast", conn).enabled:
        return False
    prefix = runner.refresh_key(today.isoformat(), "")
    return any(k.startswith(prefix) for k in inflight) or any(
        k.startswith("FORECAST_REFRESH:") and r["status"] in ("PENDING", "RUNNING", "RETRY_WAIT")
        and _refresh_day(k, r.get("created_at")) == today.isoformat() for k, r in existing.items())


def _plan_refresh(now: datetime, sched, active_source: str, conn, existing: dict, k1: str, actions: list,
                  inflight=(), sel2: bool = False, train_wait: bool = False) -> bool:
    """1.3.1 FORECAST_REFRESH of today (schedule.refresh_enabled is ON). Appends its action(s); True when an attempt
    is planned in this tick. Every attempt has its own key FORECAST_REFRESH:<day>:<HH:MM>. inflight: keys still in the
    scheduler's workers (an attempt submitted there has no job row until it starts).
    1.4.0 sel2: the SEL2 pipeline runs (daily_forecast.enabled not required), published = a SEL2 run of today;
    train_wait: today's CANDIDATE_TRAIN goes first (until prev_week_deadline)."""
    today = now.date()
    deadline = vn_slot(today, sched.refresh_deadline)
    since = parse_iso(sched.refresh_enabled_at)
    if since is not None and since > deadline:
        return False            # switched on after today's deadline: starts tomorrow, no stale alert for today
    if not sel2 and not ss.get("daily_forecast", conn).enabled:
        return False
    try:                        # published for the ACTIVE scope only (the refresh log is kept per scope)
        from ..data.demand import resolve_scope
        sk = resolve_scope(conn)["scope_key"]
    except Exception:  # noqa: BLE001 - no active scope
        sk = None
    if active_source == "BIGQUERY" and sk is None:
        return False            # nothing to refresh, no stale verdict
    if sel2:
        from ..ml.sel2 import jobs as sel2_jobs
        if sk is not None and sel2_jobs.published_run(conn, today):
            return False
    elif sk is not None and db.one(conn, "SELECT id FROM forecast_refresh_runs WHERE forecast_date=? AND "
                                         "status='PUBLISHED' AND scope_key=? LIMIT 1", (today.isoformat(), sk)):
        return False
    prefix = runner.refresh_key(today.isoformat(), "")
    if active_source != "BIGQUERY":
        k = prefix + "NA"
        if k not in existing:
            actions.append({"action": "skip", "job_type": "FORECAST_REFRESH", "key": k, "trigger": "SCHEDULE",
                            "scheduled_for": None, "reason": "NOT_APPLICABLE_FOR_SOURCE"})
        return False
    from .flows import _vn_day_start_utc
    rows = db.rows(conn, "SELECT idempotency_key, status, created_at FROM job_runs WHERE job_type='FORECAST_REFRESH' "
                         "AND created_at>=?", (_vn_day_start_utc(now),))
    # an attempt is under way, also one waiting for its retry (e.g. LOCKED by a heavy job) until the deadline: no
    # second attempt meanwhile; a stale verdict waits for its end (after the deadline a waiting one is closed)
    waiting = ("PENDING", "RUNNING") + (("RETRY_WAIT",) if now <= deadline else ())
    if any(r["status"] in waiting for r in rows) or any(k.startswith(prefix) for k in inflight):
        return False
    if now > deadline:
        k = prefix + "STALE"
        if k not in existing:
            actions.append({"action": "stale", "job_type": "FORECAST_REFRESH", "key": k, "trigger": "SCHEDULE",
                            "scheduled_for": deadline.isoformat(), "reason": "STALE_FORECAST",
                            "params": {"business_date": today.isoformat()}})
        return False
    d1_ok = existing.get(k1, {}).get("status") == "SUCCEEDED"
    if not d1_ok:
        from .flows import d1_success_today
        d1_ok = d1_success_today(conn, now) is not None
    if not d1_ok:
        return False            # waits for today's D-1
    if train_wait:
        return False            # 1.4.0: today's CANDIDATE_TRAIN first, until prev_week_deadline
    last = max((parse_iso(r["created_at"]) for r in rows), default=None)
    if last is not None and now - last < timedelta(minutes=sched.refresh_retry_minutes):
        return False
    slot = now.replace(second=0, microsecond=0)
    k = prefix + slot.strftime("%H:%M")
    if k in existing:
        return False
    actions.append({"action": "run", "job_type": "FORECAST_REFRESH", "key": k, "trigger": "SCHEDULE",
                    "scheduled_for": slot.isoformat(), "params": {"business_date": today.isoformat()}})
    return True


def _plan_candidate_train(now: datetime, sel2, active_source: str, conn, existing: dict, k1: str, actions: list,
                          inflight=(), spike_wait: bool = False) -> bool:
    """1.4.0 CANDIDATE_TRAIN:<day> on ISO weekday sel2.retrain_weekday (origin = today) once today's D-1 succeeded
    (BIGQUERY only). True when today's FORECAST_REFRESH must wait for it: the training is planned in this tick or
    PENDING / RUNNING / RETRY_WAIT (or in the workers) and prev_week_deadline has not passed.
    1.4.8 spike_wait (spike cleaning ON, today's SPIKE_LINES under way): not planned yet (the refresh waits as well)."""
    today = now.date()
    if today.isoweekday() != sel2.retrain_weekday or active_source != "BIGQUERY":
        return False
    k = f"CANDIDATE_TRAIN:{today.isoformat()}"
    before = now < vn_slot(today, sel2.prev_week_deadline)
    if k in inflight:
        return before
    if k in existing:
        return before and existing[k]["status"] in ("PENDING", "RUNNING", "RETRY_WAIT")
    d1_ok = existing.get(k1, {}).get("status") == "SUCCEEDED"
    if not d1_ok:
        from .flows import d1_success_today
        d1_ok = d1_success_today(conn, now) is not None
    if not d1_ok:
        return False
    if spike_wait:
        return before
    actions.append({"action": "run", "job_type": "CANDIDATE_TRAIN", "key": k, "trigger": "SCHEDULE",
                    "scheduled_for": now.replace(second=0, microsecond=0).isoformat(),
                    "params": {"origin": today.isoformat()}})
    return before


def _plan_sel2_followups(now: datetime, sched, sel2, conn, existing: dict, actions: list, inflight=()) -> None:
    """1.4.0 (SEL2 on, refresh flow ON, BIGQUERY): the forced re-run of today after the weekly training, the stale
    export at export_deadline and the AVG_DEMAND re-export (avg_reexport_time). Each one key, at most once per day."""
    from ..ml.sel2 import jobs as sel2_jobs
    today = now.date()
    day = today.isoformat()
    run = sel2_jobs.published_run(conn, today)
    # forced re-run: today's run used the previous week's models and this week's training (or its catch-up) has
    # SUCCEEDED since
    kr = runner.refresh_key(day, "RERUN")
    origin = today - timedelta(days=(today.isoweekday() - sel2.retrain_weekday) % 7)
    kt = f"CANDIDATE_TRAIN:{origin.isoformat()}"
    busy = any(k.startswith(runner.refresh_key(day, "")) for k in inflight) or any(
        k.startswith("FORECAST_REFRESH:") and r["status"] in ("PENDING", "RUNNING", "RETRY_WAIT")
        and _refresh_day(k, r.get("created_at")) == day for k, r in existing.items())
    trained = any(existing.get(k, {}).get("status") == "SUCCEEDED" for k in (kt, *catchup_keys(kt)))
    if run is not None and kr not in existing and not busy and trained \
            and "MODEL_PREV_WEEK" in sel2_jobs.run_flags(run) and now <= vn_slot(today, sched.refresh_deadline):
        actions.append({"action": "run", "job_type": "FORECAST_REFRESH", "key": kr, "trigger": "SCHEDULE",
                        "scheduled_for": now.replace(second=0, microsecond=0).isoformat(),
                        "params": {"business_date": day, "force": True}})
    # stale export: no SEL2 run of today and no export of today at export_deadline
    ks = f"FORECAST_EXPORT:{day}:STALE"
    slot = vn_slot(today, sel2.export_deadline)
    if now >= slot and ks not in existing and ks not in inflight and run is None \
            and sel2_jobs.latest_export(conn, today) is None:
        actions.append({"action": "run", "job_type": "FORECAST_EXPORT", "key": ks, "trigger": "SCHEDULE",
                        "scheduled_for": slot.isoformat(), "params": {"business_date": day, "mode": "STALE"}})
    # AVG_DEMAND re-export (off while avg_reexport_time is None): one job per day once an export of today exists; the
    # job itself re-checks the table every refresh_retry_minutes until it changed (or the day ends)
    ka = f"FORECAST_EXPORT:{day}:AVG"
    if sel2.avg_reexport_time and now >= vn_slot(today, sel2.avg_reexport_time) and ka not in existing \
            and ka not in inflight and sel2_jobs.latest_export(conn, today) is not None:
        actions.append({"action": "run", "job_type": "FORECAST_EXPORT", "key": ka, "trigger": "SCHEDULE",
                        "scheduled_for": vn_slot(today, sel2.avg_reexport_time).isoformat(),
                        "params": {"business_date": day, "mode": "AVG"}})


def _plan_candidate_catchup(now: datetime, sel2, active_source: str, conn, existing: dict, actions: list,
                            inflight=()) -> None:
    """1.4.0 ONE catch-up CANDIDATE_TRAIN:<origin>:CATCHUP on a weekday other than retrain_weekday, origin = this week's
    retraining weekday, when a model of that origin has no SUCCEEDED training in the active scope (app closed on that
    day, training failed, SEL2 switched on later in the week). Planned once today's Excel exists or from
    export_deadline (the day's forecast goes first); the child trains on the data before the origin exactly as the
    weekly training, finished models are skipped. BIGQUERY only; not while the weekly training is still under way."""
    today = now.date()
    if today.isoweekday() == sel2.retrain_weekday or active_source != "BIGQUERY":
        return
    origin = today - timedelta(days=(today.isoweekday() - sel2.retrain_weekday) % 7)
    kw = f"CANDIDATE_TRAIN:{origin.isoformat()}"
    kc = f"{kw}:CATCHUP"
    if kc in inflight or kw in inflight or existing.get(kw, {}).get("status") in ("PENDING", "RUNNING", "RETRY_WAIT"):
        return              # the weekly training (or its retry) is still under way
    if kc in existing:
        # once per origin; 1.4.16 (lot G): except the retries of a catch-up that FAILED because its input was not ready
        _plan_catchup_retry(now, sel2, conn, existing, actions, inflight, origin, kw)
        return
    from ..ml.sel2 import jobs as sel2_jobs
    if now < vn_slot(today, sel2.export_deadline) and sel2_jobs.latest_export(conn, today) is None:
        return
    if not sel2_jobs.models_missing(conn, origin):
        return
    actions.append({"action": "run", "job_type": "CANDIDATE_TRAIN", "key": kc, "trigger": "SCHEDULE",
                    "scheduled_for": now.replace(second=0, microsecond=0).isoformat(),
                    "params": {"origin": origin.isoformat()}})


def _plan_catchup_retry(now: datetime, sel2, conn, existing: dict, actions: list, inflight, origin: date,
                        kw: str) -> None:
    """1.4.16 (lot G): the next key of catchup_keys(kw) (CATCHUP2, then CATCHUP3; none after) when the latest attempt
    of the chain FAILED with a reason of CATCHUP_RETRY_REASONS (a training error, memory, timeout or cancellation is
    never retried), no attempt of the chain is under way, none was created today (Vietnam day), the models of the origin
    are still missing, today's Excel exists or export_deadline passed (as the first catch-up), the heavy-job guards
    allow a start now and the open hours now pass the training's rule. The params carry why and which attempt."""
    chain = catchup_keys(kw)
    done = [k for k in chain if k in existing]
    prev = done[-1]
    i = chain.index(prev)
    if i + 1 >= len(chain) or any(k in inflight for k in chain):
        return              # the extra attempts are used up / one is in the workers
    if any(existing[k]["status"] in ("PENDING", "RUNNING", "RETRY_WAIT") for k in done):
        return
    r = existing[prev]
    if r["status"] != "FAILED" or r.get("reason_code") not in CATCHUP_RETRY_REASONS:
        return
    today = now.date()
    for k in done:
        at = parse_iso(existing[k].get("created_at"))
        if at is None or at.astimezone(VN_TZ).date() >= today:
            return          # at most one attempt of the chain per day (an unreadable time: not retried)
    from ..ml.sel2 import jobs as sel2_jobs
    if now < vn_slot(today, sel2.export_deadline) and sel2_jobs.latest_export(conn, today) is None:
        return
    if not sel2_jobs.models_missing(conn, origin):
        return
    if not _catchup_retry_guards(now, conn) or not _catchup_open_hours_ready(now, conn, origin, chain[i + 1]):
        return
    params = {"origin": origin.isoformat(), "retry_of": prev, "retry_n": i + 2, "reason_was": r["reason_code"]}
    log.info("catch-up training retry planned", extra={"ctx": {"key": chain[i + 1], **params}})
    actions.append({"action": "run", "job_type": "CANDIDATE_TRAIN", "key": chain[i + 1], "trigger": "SCHEDULE",
                    "scheduled_for": now.replace(second=0, microsecond=0).isoformat(), "params": params})


def _catchup_retry_guards(now: datetime, conn) -> bool:
    """1.4.16 (lot G): the checks of the heavy-job buttons (api/heavy_guard) a catch-up retry must pass before it is
    planned: not inside a production window, no operations lock file (OPS_LOCK / HEAVY_LOCK), free RAM / commit at least
    the thresholds (a reading the platform cannot take never blocks, as for the buttons). An error = not planned."""
    try:
        from ..api import heavy_guard
        if heavy_guard.forbidden_window(now, conn) or heavy_guard.lock_names(heavy_guard.hl.ops_locks()):
            return False
        th, res = heavy_guard.thresholds(conn), heavy_guard.read_resources()
        return all(res[k] is None or res[k] >= th[n] for k, n in (("free_ram_mb", "min_free_ram_mb"),
                                                                  ("free_commit_mb", "min_free_commit_mb")))
    except Exception:  # noqa: BLE001 - fail closed
        log.warning("catch-up retry guards could not be read: not planned", exc_info=True)
        return False


def _catchup_open_hours_ready(now: datetime, conn, origin: date, key: str) -> bool:
    """1.4.16 (lot G): sel2_jobs.open_hours_ready(origin), evaluated at most every CATCHUP_RETRY_RECHECK per key and
    Vietnam day (the result in between is reused). An error = not ready (fail closed)."""
    day = now.date().isoformat()
    for k in [k for k in _catchup_ready if k[1] != day]:
        _catchup_ready.pop(k, None)
    hit = _catchup_ready.get((key, day))
    if hit is not None and now - hit[0] < CATCHUP_RETRY_RECHECK:
        return hit[1]
    try:
        from ..ml.sel2 import jobs as sel2_jobs
        ok = bool(sel2_jobs.open_hours_ready(conn, origin))
    except Exception:  # noqa: BLE001 - fail closed
        log.warning("catch-up retry: open-hours check failed, not retried", exc_info=True,
                    extra={"ctx": {"key": key, "origin": origin.isoformat()}})
        ok = False
    _catchup_ready[(key, day)] = (now, ok)
    return ok


def _d1_ok(conn, existing: dict, k1: str, now: datetime) -> bool:
    if existing.get(k1, {}).get("status") == "SUCCEEDED":
        return True
    from .flows import d1_success_today
    return d1_success_today(conn, now) is not None


def _plan_spike_lines_first(now: datetime, conn, existing: dict, k1: str, actions: list, inflight=()) -> bool:
    """1.4.8, spike cleaning ON: SPIKE_LINES:<day> once today's D-1 succeeded. True while today's FORECAST_REFRESH and
    CANDIDATE_TRAIN must wait: the step is planned in this tick, in the workers before its row exists, or PENDING /
    RUNNING less than spike_lines.WAIT_MAX after its row was created or, still queued, after it was planned (inflight
    given as a dict key -> submission time); then they go on: its failure never blocks."""
    from .. import spike_lines
    k = spike_lines.job_key(now.date())
    r = existing.get(k)
    if r is not None:
        at = parse_iso(r.get("created_at"))
        return r["status"] in ("PENDING", "RUNNING") and at is not None and now_utc() - at < spike_lines.wait_max(conn)
    if k in inflight:
        at = inflight.get(k) if isinstance(inflight, dict) else None
        return at is None or now_utc() - at < spike_lines.wait_max(conn)
    if not _d1_ok(conn, existing, k1, now):
        return False
    actions.append({"action": "run", "job_type": spike_lines.JOB_TYPE, "key": k, "trigger": "SCHEDULE",
                    "scheduled_for": now.replace(second=0, microsecond=0).isoformat(),
                    "params": {"business_date": now.date().isoformat()}})
    return True


def _plan_spike_lines_after(now: datetime, sched, conn, existing: dict, k1: str, actions: list, inflight=(),
                            refresh_now: bool = False) -> None:
    """1.4.8, spike cleaning OFF: SPIKE_LINES:<day> once today's FORECAST_REFRESH has finished - a SEL2 run of today is
    published or refresh_deadline has passed - with no refresh attempt nor CANDIDATE_TRAIN planned, waiting, running or
    in the workers, and today's D-1 succeeded. It changes no other decision."""
    from .. import spike_lines
    from ..ml.sel2 import jobs as sel2_jobs
    day = now.date().isoformat()
    k = spike_lines.job_key(now.date())
    if k in existing or k in inflight or refresh_now or any(
            a["action"] == "run" and a["job_type"] in ("FORECAST_REFRESH", "CANDIDATE_TRAIN") for a in actions):
        return                  # a refresh (re-run) or a training planned in this tick goes first
    busy = ("PENDING", "RUNNING", "RETRY_WAIT")
    if any(x.startswith(runner.refresh_key(day, "")) or x.startswith("CANDIDATE_TRAIN:") for x in inflight) or any(
            ((x.startswith("FORECAST_REFRESH:") and _refresh_day(x, v.get("created_at")) == day)
             or x.startswith("CANDIDATE_TRAIN:")) and v["status"] in busy for x, v in existing.items()):
        return
    if not (sel2_jobs.published_run(conn, now.date()) or now > vn_slot(now.date(), sched.refresh_deadline)):
        return
    if not _d1_ok(conn, existing, k1, now):
        return
    actions.append({"action": "run", "job_type": spike_lines.JOB_TYPE, "key": k, "trigger": "SCHEDULE",
                    "scheduled_for": now.replace(second=0, microsecond=0).isoformat(),
                    "params": {"business_date": day}})


def _plan_report(now: datetime, sched, conn, existing: dict, grace: timedelta, actions: list) -> None:
    """1.3.1 ACCURACY_REPORT (schedule.report_enabled is ON): on ISO weekday report_weekday at report_time (Vietnam),
    key ACCURACY_REPORT:<day>, only while daily_forecast.enabled and not before the moment the flow was switched on."""
    today = now.date()
    if today.isoweekday() != sched.report_weekday:
        return
    slot = vn_slot(today, sched.report_time)
    since = parse_iso(sched.report_enabled_at)
    k = f"ACCURACY_REPORT:{today.isoformat()}"
    if slot > now or (since is not None and slot < since) or k in existing:
        return
    if not ss.get("daily_forecast", conn).enabled:
        return
    actions.append({"action": "run", "job_type": "ACCURACY_REPORT", "key": k,
                    "trigger": "SCHEDULE" if now - slot <= grace else "CATCH_UP", "scheduled_for": slot.isoformat(),
                    "params": {"business_date": today.isoformat()}})


HOLIDAY_AUTO_BEFORE_NIGHT = timedelta(hours=4)     # K4: no automatic learning starts closer than this to the night slot
HOLIDAY_AUTO_YIELD_TO = ("D1_SYNC", "FORECAST_REFRESH", "CANDIDATE_TRAIN", "FORECAST_EXPORT", "SPIKE_LINES",
                         "TRAIN_PUBLISH", "FORECAST_EXTEND")


def night_slot_gap(now: datetime, sched, conn) -> timedelta:
    """1.4.18 (K4): time from now to the next night slot = the earliest of the next D-1 poll start
    (schedule.d1_signal_poll_start) and the next start of a blocked window (schedule.ops_blocked_windows), Vietnam time.
    Read from the saved settings, nothing hard-coded."""
    starts = [sched.d1_signal_poll_start]
    try:
        from ..api import heavy_guard
        starts += [a for a, _b in heavy_guard.blocked_windows(conn)]
    except Exception:  # noqa: BLE001 - the D-1 slot alone
        log.warning("blocked windows unreadable for the holiday auto-learn", exc_info=True)
    gaps = []
    for hhmm in starts:
        for d in (now.date(), now.date() + timedelta(days=1)):
            slot = vn_slot(d, hhmm)
            if slot > now:
                gaps.append(slot - now)
                break
    return min(gaps) if gaps else timedelta(days=1)


def _plan_holiday_auto(now: datetime, conn, existing: dict, actions: list, active_source: str, inflight=(),
                       sched=None) -> None:
    """1.4.18: HOLIDAY_LEARN:AUTO:<day>:<signature> when the due rule of holiday/auto.py says so (module docstring).
    K4: only once today's daily Excel exists (export_runs of today), never while D-1 / SEL2 / Excel / another heavy job is
    planned or under way, never closer than HOLIDAY_AUTO_BEFORE_NIGHT to the next night slot (each: looked at again
    after HOLIDAY_AUTO_RECHECK). Never raises: an error is logged and the check is made again after
    HOLIDAY_AUTO_RECHECK."""
    st_ = _holiday_checked
    try:
        from ..holiday import auto
        hs = ss.get("holiday_effect", conn)
        today = now.date()
        if not hs.auto_learn_enabled or active_source != "BIGQUERY" or now < vn_slot(today, auto.CHECK_TIME):
            return
        req = auto.request_marker(conn)
        if st_.get("day") == today and st_.get("req") == req and (
                st_.get("final") or now - st_["at"] < HOLIDAY_AUTO_RECHECK):
            return
        st_.update({"day": today, "at": now, "req": req, "final": False})
        busy = ("PENDING", "RUNNING", "RETRY_WAIT")
        mine = ("HOLIDAY_LEARN:", *(f"{t}:" for t in HOLIDAY_AUTO_YIELD_TO))
        if any(k.startswith(mine) for k in inflight) or any(
                k.startswith(mine) and r["status"] in busy for k, r in existing.items()) or any(
                a["action"] == "run" and a["job_type"] in HOLIDAY_AUTO_YIELD_TO for a in actions):
            return                              # a learning / D-1 / SEL2 / Excel job is under way: look again later
        if night_slot_gap(now, sched or ss.get("schedule", conn), conn) < HOLIDAY_AUTO_BEFORE_NIGHT:
            # too close to the next night slot: looked at again after HOLIDAY_AUTO_RECHECK (B-3: never the whole day,
            # a late D-1 poll start such as 05:00 is behind us a few hours later)
            return
        if d0_pause.is_paused(sched or ss.get("schedule", conn), now):
            return                              # 22/12/2026: not inside a maintenance pause (an install chain): later
        if not auto.excel_done(conn, today):
            return                              # today's Excel first: look again later
        d = auto.due(conn, today, hs)
        if not d["due"]:
            st_["final"] = True
            return
        key = auto.job_key(today, d["signature"])
        if key in existing:
            st_["final"] = True                 # tried today for this state (one attempt per day, never a loop)
            return
        if not _catchup_retry_guards(now, conn):
            return                              # blocked window / lock / RAM: look again later
        actions.append({"action": "run", "job_type": "HOLIDAY_LEARN", "key": key, "trigger": "SCHEDULE",
                        "scheduled_for": now.replace(second=0, microsecond=0).isoformat(),
                        "params": {"trigger": "AUTO", "due": [[x["holiday_type"], x["date_from"], x["reasons"]]
                                                              for x in d["due"]]}})
        st_["final"] = True
    except Exception:  # noqa: BLE001 - never a failed tick because of the holiday learning
        log.warning("holiday auto-learn check failed", exc_info=True)


def loaded_flows(sched) -> dict:
    """Flows ON in a schedule as the running scheduler reports them. 1.3.1: refresh / report are listed only while ON
    (switched OFF the report is exactly the one of 1.2.14)."""
    out = {"d1": sched.d1_enabled, "d0": sched.d0_enabled, "train": sched.train_enabled, "eod": sched.eod_enabled,
           "close": sched.close_enabled}
    out.update({f: True for f, on in (("refresh", sched.refresh_enabled), ("report", sched.report_enabled)) if on})
    return out


class Scheduler:
    def __init__(self, tick_seconds: int = 30):
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="df-job")
        # 1.4.8: SPIKE_LINES runs in its own worker: D0 / FORECAST_EXPORT / ... never queue behind it in the pool
        self._spike_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="df-spike")
        self._inflight: set[str] = set()
        self._inflight_at: dict[str, object] = {}       # key -> UTC time it was submitted (planned)
        self._lock = threading.Lock()
        self.last_tick: str | None = None
        self.started_at: str | None = None
        self.loaded: dict | None = None     # flows ON in the configuration this scheduler last read

    def reload(self) -> dict:
        """Read the saved schedule NOW (no job is run): lets the UI confirm right after a save that the running
        scheduler has the new state. Ticks do the same before planning."""
        sched = ss.get("schedule")
        self.loaded = {"at": now_iso(), "flows": loaded_flows(sched)}
        return self.loaded

    def start(self) -> None:
        n = runner.recover_interrupted()
        if n:
            log.warning("interrupted jobs recovered", extra={"ctx": {"count": n}})
        self.started_at = now_iso()
        self._thread = threading.Thread(target=self._loop, name="df-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._spike_pool.shutdown(wait=False, cancel_futures=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.safe_tick()
            self.release_idle_caches()
            self._stop.wait(self.tick_seconds)

    @staticmethod
    def release_idle_caches(max_idle_s: float = IDLE_CACHE_SECONDS) -> int:
        """1.2.13: the server keeps no explanation panel / SHAP trace while nobody uses them: after max_idle_s without
        a request they are dropped and the heap given back. Only modules already loaded are checked (nothing heavy is
        imported for it). Never raises; returns the number of cache entries dropped."""
        try:
            n = 0
            for name in ("ml.explain", "ml.shap_audit"):
                mod = sys.modules.get(f"{_PKG}.{name}")
                if mod is not None:
                    n += mod.release_idle(max_idle_s)
            if n:
                log.info("idle explanation caches released", extra={"ctx": {"entries": n, **resources.release_memory()}})
            return n
        except Exception:  # noqa: BLE001 - housekeeping only
            log.warning("idle cache release failed", exc_info=True)
            return 0

    def safe_tick(self) -> str:
        """One loop iteration. A long write transaction (e.g. a D-1 full reload) can hold the database lock longer than
        the busy timeout: that tick is deferred with a WARNING (SCHEDULER_TICK_DEFERRED) and the next tick plans the
        same slots again (idempotency keys prevent double runs). Any other error stays an ERROR."""
        try:
            self.tick()
            return "OK"
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() or "busy" in str(e).lower():
                self.deferred_ticks = getattr(self, "deferred_ticks", 0) + 1
                log.warning("scheduler tick deferred: database busy",
                            extra={"ctx": {"code": "SCHEDULER_TICK_DEFERRED", "error": str(e)[:200],
                                           "deferred_ticks": self.deferred_ticks}})
                return "DEFERRED"
            log.exception("scheduler tick failed")
            return "ERROR"
        except Exception:  # pragma: no cover - logged, loop continues
            log.exception("scheduler tick failed")
            return "ERROR"

    def tick(self, now: datetime | None = None, wait: bool = False) -> list[dict]:
        sched = ss.get("schedule")
        self.loaded = {"at": now_iso(), "flows": loaded_flows(sched)}
        now = now or now_vn()
        first_seen = self._first_seen(now)
        with db.read() as c:
            hb = db.one(c, "SELECT value_json FROM sync_state WHERE name='scheduler_heartbeat'")
            last_hb = parse_iso(json.loads(hb["value_json"])["at"]) if hb else None
            general = ss.get("general", c)
            with self._lock:
                inflight = {k: self._inflight_at.get(k) for k in self._inflight}   # read only, with planned time
            actions = plan(now, sched, general.active_source, last_hb, c, first_seen, inflight)
        with db.tx() as c:
            c.execute("INSERT INTO sync_state(name, value_json, updated_at) VALUES ('scheduler_heartbeat', ?, ?) "
                      "ON CONFLICT(name) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                      (json.dumps({"at": now.isoformat(), "flows": self.loaded["flows"]}), now_iso()))
        self.last_tick = now_iso()
        runs = 0
        futures = []
        for a in actions:
            if a["action"] == "skip":
                runner.record_skipped(a["job_type"], a["key"], a["trigger"], a["scheduled_for"], a["reason"])
                continue
            if a["action"] == "stale":
                runner.record_stale(a["key"], a["params"]["business_date"], a["scheduled_for"])
                continue
            if a["action"] == "close":
                runner.close_waiting(a["key"], a["reason"])
                continue
            if a["trigger"] == "CATCH_UP":
                if runs >= sched.max_catchup_jobs_per_tick:
                    continue  # controlled catch-up: the rest will be picked up on later ticks
                runs += 1
            with self._lock:
                if a["key"] in self._inflight:
                    continue
                self._inflight.add(a["key"])
                self._inflight_at[a["key"]] = now_utc()
            fut = (self._spike_pool if a["job_type"] == "SPIKE_LINES" else self._pool).submit(self._run, a)
            futures.append(fut)
        if wait:
            for f in futures:
                f.result()
        return actions

    @staticmethod
    def _first_seen(now: datetime) -> dict:
        """1.2.6: moment a scheduler first saw each end-of-day flow (stored once, kept across restarts). Its slots before
        that moment are neither run nor caught up: installing the version never back-dates a snapshot or a close. Read
        only, except the first time (no write lock taken on every tick)."""
        def read(c) -> dict:
            r = db.one(c, "SELECT value_json FROM sync_state WHERE name='flows_first_seen'")
            return json.loads(r["value_json"]) if r else {}
        with db.read() as c:
            seen = read(c)
        if all(f in seen for _jt, f in DAY_END_FLOWS):
            return seen
        with db.tx() as c:
            seen = read(c)
            seen.update({f: now.isoformat(timespec="seconds") for _jt, f in DAY_END_FLOWS if f not in seen})
            c.execute("INSERT INTO sync_state(name, value_json, updated_at) VALUES ('flows_first_seen', ?, ?) "
                      "ON CONFLICT(name) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                      (json.dumps(seen), now_iso()))
        return seen

    def _run(self, a: dict) -> None:
        try:
            runner.execute(a["job_type"], a["key"], a["trigger"], a.get("scheduled_for"), a.get("params") or {})
        finally:
            with self._lock:
                self._inflight.discard(a["key"])
                self._inflight_at.pop(a["key"], None)

    def status(self) -> dict:
        return {"running": bool(self._thread and self._thread.is_alive()), "started_at": self.started_at,
                "last_tick": self.last_tick, "inflight": sorted(self._inflight), "loaded": self.loaded}


SCHEDULER: Scheduler | None = None
