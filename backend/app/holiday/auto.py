"""Holiday effect (1.4.18, owner request A2 21/12/2026): AUTOMATIC learning before a holiday, its safety gate, the run
history and the undo. Nothing here writes a forecast number; the job is holiday/job.py run_learn(trigger="AUTO").

Due rule (due(); the scheduler checks it once a day from CHECK_TIME, Vietnam, and again within a tick after a change of
the calendar: request()). With holiday_effect.auto_learn_enabled ON and the BIGQUERY source active, an UPCOMING period is a
calendar row whose type is not in disabled_types, that has not ended (date_to >= today) and starts within N =
auto_learn_days_before days (date_from - today <= N; a period already started counts as well: it still has days to
forecast). Its type is DUE when the type has at least one past period (job.plan) and, compared with the REFERENCE run (the
newest run of the scope with status DONE, HELD or UNDONE: a held or undone result is not learned again while nothing
changed, so an undo is never overridden by the next daily check):
  CHUA_HOC         no reference run, or the reference run did not learn the type (and did not skip it with the same
                   past periods);
  KY_QUA_KHU_DOI   the past periods of the type (days, anchor day) now differ from those the reference run learned from
                   (a period edited / added / deleted, or a new period became past since then);
  NEO_DOI          adjust.frame_mismatch: the anchor days of the calendar no longer match the learned frame;
  TRAN_CHUA_TINH   (B-3) holiday_effect.max_increase_mode is auto and the reference run has no computed ceiling (learned
                   by 1.4.17): learned once more so the holiday gets its automatic ceiling (the new run goes through the
                   gate like any other: applied by itself when every item passes, HELD only on a failed item);
  NGUON_DOI        an OK load of the history cache that overlaps the seasons of the type finished after the reference run
                   (the days were read again, e.g. force_reload): cheap, read from the loads table only. A change of the
                   BigQuery source itself cannot be known without reading it: then force_reload is the manual option (Q7).
Nothing due when the source / calendar / cache did not change: never two learning runs of the same state. A due state gives
ONE job key per Vietnam day (HOLIDAY_LEARN:AUTO:<day>:<signature>): a failed run is tried again the next day, never in a
loop. An upcoming period whose type has no past period (or no learned window) gets factor 1.0: status_info flags it
(no_learned_data, "x1.0").

Safety gate (run_gate, an AUTO run only, before it becomes active; the run is stored CHECKING meanwhile; fix round
B-2 K1-K5 of 21/12/2026):
  co_ket_qua            at least one learned type has a window;
  khung_khop_lich       adjust.frame_mismatch of the new run against the calendar is empty;
  he_so_hop_le          every stored factor / SKU multiplier is a finite number >= 0;
  he_so_ve_0            1419-4a (owner rule 22/12/2026): nothing that was above 0 drops to EXACTLY 0, at two levels
                        (_zero_factors, _zero_days). Factor level: a group factor (applied, key type x level x FC x ABC
                        x k) or a SKU multiplier (key type x FC x SKU x phase) 0 in the new run while the run in use has
                        it above 0, or has no such key (= x1.0); 0 -> 0 and > 0 -> > 0 pass. Day level: a (type, day) of
                        doi_lon_nhat_ngay whose total in use is above 0 and the new total 0 (a day beyond the file is
                        the estimate, method thay_the, still held). With no run in use (first learning) the comparison
                        is with x1.0 and a 0 passes only when the actual of that type at that k was <= ACTUAL_ZERO
                        (learn.LOG_FLOOR) of its base in every learned year with a number (summary_json
                        ["actual_by_year"], written by job.run_learn for an AUTO run; missing type / year -> held); a
                        SKU multiplier 0 with no run in use is always held. Switched-off types are skipped.
                        1419-4b (owner decision 23/12/2026; 0.01 and 2 are numbers chosen by the owner, not measured):
                        a GROUP factor counts as 0 at or below ZERO_FACTOR_MAX (0.01 = learn.LOG_FLOOR; > 0.01 -> <= 0.01
                        held, <= 0.01 -> <= 0.01 passes). Row level (_tally_rows, in the same streamed scan of the file
                        as the day totals): a model row SKU x FC x target day inside a window of a type whose number in
                        use (roundup(raw_value x factor in use), x1.0 when none, pe._roundup = forecast_used rule) is
                        >= ZERO_ROW_MIN (2) and the new one exactly 0 holds the run (cap "dong"); rows 1 -> 0 and
                        0 -> >= 1 are only counted (gate.zero_rows, per type). A target day beyond the file has no row:
                        not checked at the row level (only the day-total estimate); a first learning exempts the rows of
                        a day whose actual was ~ 0 (_actual_near_zero, rows_exempt), as at the other levels. A MANUAL
                        run has no Excel: no row level (manual_zero_warning is the factor level only). The owner MAY
                        approve it (APPROVABLE): a valid change would otherwise stay held for ever; the failed entries
                        are kept in gate.zero_items (UI; zero_items_total counts every held row);
  du_lieu_day_du        K3: no day of its seasons outside the OK loads of the history cache (a loaded day without any
                        row, e.g. every warehouse closed for Tet, is NOT missing) and the count recorded (absent -> not
                        passed, fail-closed) (an AUTO
                        learning reads only up to job.last_synced_day: yesterday once today's D-1 load SUCCEEDED, else the
                        day before);
  nen_on_dinh           K3 (1420-1, split from du_lieu_day_du): no base_check_warning of a learned year; failed it is
                        APPROVABLE (the owner reads the numbers of key "nen" = base_check_detail per type and year);
  file_excel            K2: the newest daily Excel of export_runs exists, is at most EXCEL_MAX_AGE_DAYS old and has a
                        DU_BAO_* sheet with rows;
  kiem_chung:<name>     the 9 rows of KIEM_CHUNG of the parallel workbook (parallel_export) built with the new factors on
                        that file (temporary file under the holiday folder, deleted afterwards; disk floor checked). On a
                        file that carries the factors in use (column he_so_le, 1.4.17+) lam_tron_trung_ban_chinh_thuc is
                        informative only and tat_ca is recomputed from the other rows;
  kiem_chung_thieu      A2 (reviewer): the workbook returned every one of the 9 KIEM_CHUNG rows (KIEM_CHUNG_ITEMS); a
                        missing row fails it (hard: never approvable);
  dong_ngoai_khung_0    0 rows changed outside a holiday window (KIEM_CHUNG dong_doi_chi_trong_khung);
  lam_tron_file         K2: every row of the model WITH a factor in the file: forecast_used = roundup(raw_value x he_so_le)
                        (rows with he_so_le empty / 1 are counted for information only);
  he_so_file_bang_lan_dang_dung  K2: the factors written in the file equal those of the run in use (mandatory when the
                        file pins that run, informative otherwise);
  tong_ngay_le          K1: the total of forecast_used over the target days of the file inside a holiday window of the new
                        run or of the run in use (+- GATE_MARGIN_DAYS), recomputed from raw_value with the factors AS USED
                        (adjust.Holiday) of both, differs by at most auto_learn_max_total_change_pct %. No such day = NOT
                        CHECKED: HELD unless a DONE run is in use and an upcoming period starts within the file's days;
  doi_lon_nhat_ngay     B-5 (advisor LE22-B-ADV-2): the same totals PER holiday type and PER target day (_day_plan: every
                        window day of the new run or the run in use, +- GATE_MARGIN_DAYS, from the forecast day of the
                        file to max(auto_learn_days_before, 31) + 2 days ahead and around every upcoming period): the
                        largest change may be at most auto_learn_max_day_change_pct % (default 15). A day of the file
                        uses its rows; a day beyond the file is ESTIMATED (_estimate: mean raw_value of each SKU x FC of
                        the file x the factor of that day, + the mean daily total of the other rows); a day neither in
                        the file nor estimable = NOT CHECKED (HELD, learned again later); B-6: total in use 0 and new
                        above 0 = unbounded change, counted ABOVE the threshold. Only a failure on the threshold may be
                        approved by the owner, and only while the run in use is still the one the gate compared with
                        (gate.prev_run_id, else HOLIDAY_APPROVE_STALE). Switched-off types (disabled_types) are never
                        compared nor held; in mode fixed no own ceiling is applied (every type carries the stored one);
  lan_dang_dung_doi     A2 round 3 (data-reviewer): checked in the very transaction that would write DONE: the run in use
                        is still gate.prev_run_id and no run of the scope became UNDONE since the gate started (an undo
                        or an approval by the owner while the workbook was built); else HELD with recheck (learned
                        again later), never approvable;
  cho_duyet             B-4: the first automatic learning AFTER THE OWNER UNDID a run (the newest DONE / UNDONE run other
                        than this one is UNDONE) is never applied by itself: HELD until the owner approves it
                        (POST /api/holiday-effect/approve).
A2 (owner decision 22/12/2026, in writing; the risk "applied without approval" accepted by the owner): NO approval gate
any more for the FIRST automatic learning (no run in use: applied when every other item passes; tong_ngay_le and
doi_lon_nhat_ngay are then informative against x1.0) nor for a change of the CEILING (the former item cho_duyet_tran): a
run that changes the ceiling in use of a type it applies (ceiling.applied_types; also the first automatic ceiling over a
run in use without one) is applied by itself when every item passes; doi_lon_nhat_ngay compares the days with that new
ceiling, so a ceiling change that moves a day by more than its threshold still HOLDS the run. The gate keeps the old ->
new ceiling per type (ceiling_change, ceiling_changed_types). The types compared day by day apply their own new ceiling
(summary_json["ceiling"]["applies_to"], written with the status); every other type keeps the ceiling in use
("carried"), so a learning due for one holiday never changes the ceiling of another (due() keeps TRAN_CHUA_TINH per
type). The hard ceiling max_increase_hard (setting, default 2.0) and the floor 1.5 (ceiling.py) still bound it.
Every item passed -> DONE (applied to the next Excel files), gate.auto_applied true (UI: "applied by itself at <gate.at>,
ceiling A -> B"; status_info auto_applied_run). Otherwise HELD: the DONE run before it stays applied, summary_json["gate"]
holds the items, one WARNING alert HOLIDAY_LEARN_HELD in the app's alert list and the status flags held_warning /
awaiting_approval (awaiting_approval = the held run has only failures the owner MAY approve - a threshold reached, or
cho_duyet after an undo - and is not learned again by itself; approving it is optional) (the app has no phone / Windows
notification of its own; the ops notify scripts are not called).
A HELD run whose failures are only of what time fixes (file_excel, tong_ngay_le not checked: gate.recheck) is not a
reference: it is learned again on a later day. 1420-1: nor is a HELD run with such items (gate.recheck_items) beside
approvable failures only (its hard failures, if any, are all items time fixes); beside another hard failure it stays the
reference, as in 1.4.19. K5: an AUTO run stops FAILED HOLIDAY_RAM_LOW between seasons when the free
RAM is below job.RAM_STOP_MB (2560); the learning in use stays. An error inside the gate -> HELD with the error (never DONE by default)."""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from . import adjust, ceiling, history, store
from . import job as hjob
from . import learn as hl
from . import parallel_export as pe
from .calendar import norm_type
from .. import db, paths
from .. import settings_service as ss
from ..messages import AppError
from ..timeutil import now_iso

log = logging.getLogger("df.holiday.auto")

# B-4: the gate items whose failure the owner may override with POST /approve (judgement, not data safety); every other
# failed item (co_ket_qua, khung_khop_lich, he_so_hop_le, du_lieu_day_du, file_excel errors of content, kiem_chung:*,
# dong_ngoai_khung_0, lam_tron_file, loi) refuses the approval
# A2 (owner 22/12/2026): cho_duyet_tran is gone (a ceiling change is applied by itself); cho_duyet is left only after an
# undo by the owner. Approving a run held on a threshold stays POSSIBLE (optional): the run is otherwise learned again
# 1419-4a: he_so_ve_0 (a factor / day total above 0 dropped to 0) is a judgement of the owner too: approvable after
# reading gate.zero_items (a hard item would keep a valid change held for ever, the HELD run becoming the reference)
# 1420-1: nen_on_dinh (the base check warned; split from du_lieu_day_du, which keeps only the days not loaded and stays
# hard) is a judgement of the owner too: the 0.10 threshold was set, not measured, and also warns on plain days
APPROVABLE = ("cho_duyet", "tong_ngay_le", "he_so_file_bang_lan_dang_dung", "he_so_ve_0", "nen_on_dinh")
# B-5: doi_lon_nhat_ngay may be approved ONLY when it failed on its threshold (kind DAY_THRESHOLD); not checked (days
# beyond the file without a base) or not computable is refused
APPROVABLE_IF_THRESHOLD = ("doi_lon_nhat_ngay",)
DAY_THRESHOLD, DAY_NOT_CHECKED, DAY_ERROR = "nguong", "khong_kiem_duoc", "loi"
# B-6: why a (type, day) has no change % (gate "unchecked_days"): beyond the file without a base forecast (not checked:
# learned again later) / total in use 0 and the new one above 0 (unbounded change: counted ABOVE the threshold)
UNCHECKED_NO_BASE, UNBOUNDED_FROM_ZERO = "ngoai_file_khong_uoc_tinh_duoc", "tong_dang_dung_0"
UNCHECKED_MAX = 60              # B-6: entries kept in the gate record
DAY_SEARCH_DAYS = 60            # B-5: window days searched around an upcoming period (learned windows are shorter)
DAY_TOP = 5                     # B-5: largest day changes kept in the gate record
CHECK_TIME = "04:00"            # daily check (Vietnam), after the blocked window 00:45-03:45
REQUEST_STATE = "holiday_auto_learn_request"       # sync_state row written by request() (calendar change)
GATE_DAYS = 20                  # totals() only (1.4.18 first round); the gate compares the holiday days (K1)
GATE_MARGIN_DAYS = 2            # K1: target days within this many days of a holiday window day are compared
EXCEL_MAX_AGE_DAYS = 3          # K2: an official file older than this (Vietnam days) is not used by the gate
GATE_MIN_FREE_GB = 37.0         # = history.load_range floor: the temporary workbook is never written below it
# A2 (reviewer): the 9 required rows of the KIEM_CHUNG sheet (parallel_export._checks: 7 checks + thong_tin + tat_ca);
# a gate whose workbook lacks one of them fails the hard item kiem_chung_thieu (never approvable). Extra rows are allowed
KIEM_CHUNG_ITEMS = ("tong_dong_khop_ban_chinh_thuc", "dong_doi_chi_trong_khung",
                    "ngoai_khung_forecast_used_le_bang_forecast_used", "ma_ngoai_pham_vi_van_0",
                    "dong_khong_ap_giu_nguyen", "lam_tron_trung_ban_chinh_thuc", "he_so_hop_le", "thong_tin", "tat_ca")
CONSIDERED = (store.STATUS_DONE, store.STATUS_HELD, store.STATUS_UNDONE)
CHUA_HOC, KY_QUA_KHU_DOI, NEO_DOI, NGUON_DOI = "CHUA_HOC", "KY_QUA_KHU_DOI", "NEO_DOI", "NGUON_DOI"
TRAN_CHUA_TINH = "TRAN_CHUA_TINH"      # B-3: the reference run has no automatic ceiling (1.4.17) and the mode is auto
ZERO_ITEM = "he_so_ve_0"        # 1419-4a: a factor / day total above 0 dropped to exactly 0 (module docstring)
ZERO_MAX = 50                   # 1419-4a: zero entries kept in the gate record (gate.zero_items, + zero_items_total)
ZERO_EXAMPLES = 10              # 1419-4a: examples kept in summary_json["zero_warning"] of a manual run
ACTUAL_ZERO = hl.LOG_FLOOR      # 1419-4a: actual / base at or below this in every learned year = "the actual was ~ 0"
ZERO_WARNING_CODE = "HOLIDAY_LEARN_ZERO_FACTOR"     # 1419-4a: WARNING alert of a manual run (it stays DONE)
# 1419-4b (owner 23/12/2026; numbers chosen by the owner, not measured): a group factor at or below this counts as "to
# zero" (= learn.LOG_FLOOR, the learner's floor; ZERO_FACTOR_EPS absorbs exp(log(0.01)) = 0.010000000000000004)
ZERO_FACTOR_MAX = hl.LOG_FLOOR
ZERO_FACTOR_EPS = 1e-9
ZERO_ROW_MIN = 2                # 1419-4b: a row of the file at or above this in use and exactly 0 new holds the run
ZERO_ROW_KEYS = ("rows_total_model", "rows_hold", "rows_1_to_0", "rows_0_to_up", "rows_exempt")
BASE_ITEM = "nen_on_dinh"       # 1420-1: the base check of a learned year warned (approvable, never learned again alone)
BASE_MAX = 8                    # 1420-1: (type, year) entries of the base check kept in the item (key "nen")
# 1420-1: written in every gate record from 1.4.20; a record without it was judged with du_lieu_day_du = days not loaded
# OR a base warning (reference_run skips such a HELD run failed on du_lieu_day_du beside a warning: legacy_base_held)
GATE_VERSION = "1.4.20"


def hard_failures(g: dict) -> list[str]:
    """The failed items of a gate record the owner may NOT approve (outside APPROVABLE, or doi_lon_nhat_ngay not on its
    threshold); a record without any failed list counts as khong_co_ket_qua_cong (refused)."""
    kinds = {i.get("name"): i.get("kind") for i in g.get("items") or [] if isinstance(i, dict)}
    soft = set(APPROVABLE) | {n for n in APPROVABLE_IF_THRESHOLD if kinds.get(n) == DAY_THRESHOLD}
    return sorted(set(g.get("failed") or ["khong_co_ket_qua_cong"]) - soft)


def awaiting_approval(g: dict) -> bool:
    """A2: a held gate record the owner MAY approve: not passed, not learned again by itself (recheck) and only soft
    failures. Computed from the items, never read from the stored flag (a record of the former cho_duyet_tran item,
    stored before A2, is no longer awaiting approval). 1420-1: nor is a run with failed items that time fixes
    (recheck_items): approve() refuses it, so the status and the alert must not say the owner may approve it."""
    return (not g.get("ok") and not g.get("recheck") and not g.get("recheck_items") and not hard_failures(g))


def settings(conn=None):
    try:
        return ss.get(adjust.SECTION, conn)
    except Exception:  # noqa: BLE001 - unreadable settings: nothing automatic
        return None


# ------------------------------------------------------------------ calendar change -> check soon
def request(reason: str) -> None:
    """Asks the scheduler to check the due rule at its next tick (a calendar row was added / edited / deleted). Only a
    marker: the check itself decides; never raises (the calendar save is done already)."""
    try:
        with db.tx() as c:
            c.execute("INSERT INTO sync_state(name, value_json, updated_at) VALUES (?, ?, ?) ON CONFLICT(name) DO UPDATE "
                      "SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                      (REQUEST_STATE, json.dumps({"at": now_iso(), "reason": reason}), now_iso()))
    except Exception:  # noqa: BLE001
        log.warning("holiday auto-learn request not recorded", exc_info=True)


def request_marker(conn) -> str | None:
    r = conn.execute("SELECT updated_at FROM sync_state WHERE name=?", (REQUEST_STATE,)).fetchone()
    return r[0] if r else None


# ------------------------------------------------------------------ due rule
def upcoming(cal: list[dict], today: date, n_days: int, disabled=()) -> list[dict]:
    """The upcoming periods (module docstring) sorted by date_from."""
    off = adjust.parse_disabled(disabled)
    out = []
    for r in cal:
        s, e = date.fromisoformat(r["date_from"]), date.fromisoformat(r["date_to"])
        t = norm_type(r["holiday_type"])
        if e >= today and (s - today).days <= int(n_days) and adjust._norm(t) not in off:
            out.append({"holiday_type": t, "date_from": str(s), "date_to": str(e), "days_to_start": (s - today).days})
    return sorted(out, key=lambda x: (x["date_from"], x["holiday_type"]))


def _past(cal: list[dict], today: date, t: str) -> list:
    """[[date_from, date_to, anchor | None]] of the past periods of type t (job.plan rule), sorted."""
    out = []
    for r in cal:
        if norm_type(r["holiday_type"]) != t:
            continue
        e = date.fromisoformat(r["date_to"])
        if e + timedelta(days=hjob.PAST_AFTER_DAYS) <= today:
            a = r.get("anchor_date")
            out.append([r["date_from"], r["date_to"], a if a and a != r["date_from"] else None])
    return sorted(out)


def _version(v) -> tuple:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return ()


def legacy_base_held(summary: dict) -> bool:
    """1420-1: a gate record from before GATE_VERSION (no gate_version, or an older one) whose du_lieu_day_du failed
    while a base check warned: that gate mixed the days not loaded with the warning (days missing + a warning was not
    even learned again), so the record is judged again under the gate of 1.4.20 (du_lieu_day_du / nen_on_dinh split),
    whatever else failed beside it. The count of the days not loaded must be recorded (an int; None stays fail-closed);
    a record without any base warning (genuine missing days, the rule before 1.4.20) is not covered. Read from the
    structured fields only (never the detail text). reference_run skips it (only when HELD: learned again with the new
    gate); approve() still refuses it (du_lieu_day_du is hard)."""
    s = summary if isinstance(summary, dict) else {}
    g = s.get("gate") if isinstance(s.get("gate"), dict) else {}
    if _version(g.get("gate_version")) >= _version(GATE_VERSION):
        return False
    miss = (s.get("job") if isinstance(s.get("job"), dict) else {}).get("n_missing_days")
    return ("du_lieu_day_du" in (g.get("failed") or []) and isinstance(miss, int) and not isinstance(miss, bool)
            and any((m.get("diagnostics") or {}).get("base_check_warning") for m in s.get("types") or []
                    if isinstance(m, dict)))


def reference_run(conn, scope: str) -> dict | None:
    """The newest DONE / HELD / UNDONE run of the scope; a HELD run whose gate failed only on what time fixes
    (gate.recheck: no usable Excel yet, no holiday day in the file yet) is skipped, so it is learned again later. 1420-1:
    so is a HELD run with a failed item time fixes beside another failure (gate.recheck_items, never approvable: it
    would stay the reference for ever) when every hard failure of it is one of those items (e.g. tong_ngay_le not
    compared + doi_lon_nhat_ngay on its threshold, or days missing); a run that also failed a hard item time does not
    fix stays the reference, as in 1.4.19 (never learned again each day). And a HELD run whose former du_lieu_day_du
    failed beside a base warning (legacy_base_held)."""
    for r in db.rows(conn, "SELECT run_id, status, started_at, finished_at, params_json, summary_json, calendar_json "
                           f"FROM holiday_learn_runs WHERE scope_key=? AND status IN ({','.join('?' * len(CONSIDERED))}) "
                           "ORDER BY started_at DESC, rowid DESC LIMIT 50", (scope, *CONSIDERED)):
        for k in ("params_json", "summary_json", "calendar_json"):
            try:
                r[k[:-5]] = json.loads(r.pop(k) or ("[]" if k == "calendar_json" else "{}"))
            except ValueError:
                r[k[:-5]] = [] if k == "calendar_json" else {}
        g = (r["summary"] or {}).get("gate") or {}
        later = set(g.get("recheck_items") or [])
        if r["status"] == store.STATUS_HELD and (g.get("recheck") or (later and set(hard_failures(g)) <= later)
                                                 or legacy_base_held(r["summary"])):
            continue
        return r
    return None


def _loaded_after(history_path, ranges, after: str | None) -> bool:
    """An OK load of the history cache overlapping one of the day ranges finished after `after` (UTC ISO)."""
    if not after or not ranges:
        return False
    try:
        p = history._path(history_path)
        if not p.exists():
            return False
        with closing(sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True)) as c:
            for a, b in ranges:
                if c.execute("SELECT 1 FROM loads WHERE status='OK' AND finished_at > ? AND range_start <= ? AND "
                             "range_end >= ? LIMIT 1", (after, str(b), str(a))).fetchone():
                    return True
    except (sqlite3.Error, OSError, AppError):
        log.warning("holiday auto-learn: history loads unreadable", exc_info=True)
    return False


def due(conn, today: date, st=None, scope: str | None = None, history_path=None, cal: list[dict] | None = None) -> dict:
    """{"due": [{holiday_type, date_from, date_to, reasons}], "upcoming": [...], "no_data": [types], "signature",
    "reference_run_id"} (module docstring). Reads app.db and the loads table of the history cache only."""
    st = st or settings(conn)
    scope = scope or store.DEFAULT_SCOPE
    cal = cal if cal is not None else hjob.read_calendar(conn)
    up = upcoming(cal, today, st.auto_learn_days_before, st.disabled_types) if st is not None else []
    out = {"due": [], "upcoming": up, "no_data": [], "signature": None, "reference_run_id": None}
    if not up:
        return out
    ref = reference_run(conn, scope)
    out["reference_run_id"] = ref["run_id"] if ref else None
    p = hl.Params()
    learned_types = {m["holiday_type"]: m for m in ((ref or {}).get("summary") or {}).get("types", [])}
    skipped = (((ref or {}).get("summary") or {}).get("job") or {}).get("skipped_types") or {}
    ref_today = None
    if ref:
        try:
            ref_today = date.fromisoformat(str((ref.get("params") or {}).get("today"))[:10])
        except ValueError:
            ref_today = None
    # B-3 (A1): a reference learned before 1.4.18 has no computed ceiling: in mode auto its upcoming types are learned
    # once more (through the gate like any automatic run) so that the holiday gets its automatic ceiling; the new run
    # has one, so this never repeats
    # B-5: PER TYPE - a type whose own ceiling the reference run did not apply (an AUTO run applies only the types its
    # gate compared day by day: a run learned for Tet Duong never uses up the reason of Tet Am)
    # (a reference without "applies_to": manual run or stored before B-5 - its ceiling counts for every type, as in B-3)
    ceil_mode_auto = st is not None and st.max_increase_mode == ceiling.MODE_AUTO and ref is not None
    ref_ceil = ((ref or {}).get("summary") or {}).get("ceiling")

    def ceiling_missing(t: str) -> bool:
        return ceil_mode_auto and (not ref_ceil or ("applies_to" in ref_ceil
                                                    and t not in ceiling.applied_types(ref_ceil)))
    frame = adjust.frame_mismatch([SimpleNamespace(holiday_type=t, diagnostics=m.get("diagnostics") or {})
                                   for t, m in learned_types.items()], adjust.read_calendar(conn)) if ref else {}
    for t in dict.fromkeys(u["holiday_type"] for u in up):
        now_past = _past(cal, today, t)
        if not now_past:
            out["no_data"].append(t)
            continue
        reasons = []
        then_past = _past(ref["calendar"], ref_today, t) if ref and ref_today else None
        if ref is None or (t not in learned_types and not (t in skipped and then_past == now_past)):
            reasons.append(CHUA_HOC)
        if ref is not None and then_past is not None and then_past != now_past:
            reasons.append(KY_QUA_KHU_DOI)
        if t in frame:
            reasons.append(NEO_DOI)
        if t in learned_types and learned_types[t].get("window") is not None and ceiling_missing(t):
            reasons.append(TRAN_CHUA_TINH)
        if ref is not None:
            per = [(date.fromisoformat(a), (date.fromisoformat(b) - date.fromisoformat(a)).days + 1,
                    date.fromisoformat(b)) for a, b, _x in now_past]
            if _loaded_after(history_path, hjob.seasons(per, p), ref.get("finished_at")):
                reasons.append(NGUON_DOI)
        if t in learned_types and learned_types[t].get("window") is None and not reasons:
            out["no_data"].append(t)
        for u in up:
            if u["holiday_type"] == t and reasons:
                out["due"].append({**u, "reasons": reasons})
    if out["due"]:
        sig = json.dumps([out["reference_run_id"], [[d["holiday_type"], d["reasons"], _past(cal, today, d["holiday_type"])]
                                                    for d in out["due"]]], ensure_ascii=False, sort_keys=True)
        out["signature"] = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:12]
    return out


def excel_done(conn, today: date) -> bool:
    """K4: today's daily Excel exists (an export_runs row of forecast_date today)."""
    return conn.execute("SELECT 1 FROM export_runs WHERE forecast_date=? LIMIT 1", (today.isoformat(),)).fetchone() \
        is not None


def job_key(today: date, signature: str) -> str:
    return f"{hjob.JOB_TYPE}:AUTO:{today.isoformat()}:{signature}"


# ------------------------------------------------------------------ safety gate
def _newest_excel(conn) -> dict | None:
    """The newest export_runs row whose file still exists (forecast_date, path, summary_json), its path ABSOLUTE.

    1419-6: sel2/export.py stores the path RELATIVE to the data folder (exports/du_bao/<day>/du_bao_<day>_vN.xlsx): it is
    resolved against paths.data_dir() as data_checks (export_files_exist) does, never against the working directory; a
    relative path with ".." or outside the data folder is skipped. An absolute stored path (older versions, tests) is
    used as it is. The returned row carries the absolute path: every later use in gate() reads official["path"]."""
    base = None
    for r in db.rows(conn, "SELECT id, forecast_date, path, summary_json FROM export_runs "
                           "ORDER BY created_at DESC, rowid DESC LIMIT 5"):
        rel = str(r["path"] or "")
        if not rel:
            continue
        if Path(rel).is_absolute():
            p = Path(rel)
        else:
            parts = [x for x in rel.replace("\\", "/").split("/") if x]
            if not parts or ".." in parts:
                continue
            if base is None:
                base = paths.data_dir().resolve()
            p = base.joinpath(*parts).resolve()
            if not p.is_relative_to(base):
                continue
        if p.is_file():
            return {**r, "path": str(p)}
    return None


def _excel_problem(official: dict, today: date) -> str | None:
    """K2: why the official file cannot be the base of the gate: older than EXCEL_MAX_AGE_DAYS (Vietnam days), no
    DU_BAO_* sheet, or no data row in them; None when usable."""
    try:
        fd = date.fromisoformat(str(official["forecast_date"])[:10])
    except ValueError:
        return f"ngay du bao khong doc duoc: {official.get('forecast_date')!r}"
    if (today - fd).days > EXCEL_MAX_AGE_DAYS:
        return f"file Excel moi nhat ngay {fd} cu hon {EXCEL_MAX_AGE_DAYS} ngay"
    from openpyxl import load_workbook
    wb = load_workbook(official["path"], read_only=True, data_only=True)
    try:
        du = [nm for nm in wb.sheetnames if nm.startswith(pe.SHEET_PREFIX)]
        if not du:
            return "file Excel khong co sheet DU_BAO_*"
        if not any(next(wb[nm].iter_rows(min_row=2, max_row=2, values_only=True), None) for nm in du):
            return "file Excel co 0 dong du bao"
    finally:
        wb.close()
    return None


def _has_factor_columns(path) -> bool:
    """The official daily Excel carries the columns of adjust.EXTRA_COLUMNS (its numbers include the factors in use)."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        for nm in wb.sheetnames:
            if nm.startswith(pe.SHEET_PREFIX):
                return adjust.EXTRA_COLUMNS[0] in pe._header(wb[nm])
        return False
    finally:
        wb.close()


def _pinned_run(official: dict) -> str | None:
    """learn_run_id of the holiday pin of the official file (export_runs.summary_json["holiday"]), None without one."""
    try:
        pin = (json.loads(official.get("summary_json") or "{}") or {}).get("holiday") or {}
    except ValueError:
        return None
    return pin.get("learn_run_id") if pin.get("on") else None


_STORED = object()


def _holiday(conn, run_id: str | None, cal_rows, today: date, st, stored=_STORED):
    """adjust.Holiday of a run with the current settings (its automatic ceiling in mode auto; `stored` = another
    summary_json["ceiling"] than the stored one, B-5); None = no factor."""
    if run_id is None:
        return None
    base, per = ceiling.effective(store.run_summary(conn, run_id).get("ceiling") if stored is _STORED else stored, st)
    return adjust._build(conn, run_id, cal_rows, today, st.reduction_strength, base,
                         [n for n in st.disabled_types.split(",") if n.strip()], per)


def _in_window(h, td: date) -> bool:
    return h is not None and bool(h._calc(td, [("", "")])[1][0])


def _day_type(h, td: date, off=frozenset()) -> str | None:
    """The learned type whose window holds the target day (the window depends on the day only), None outside or when
    the type is switched off (disabled_types, B-6: never compared, never held)."""
    if h is None:
        return None
    _k, inw, _he, typ = h._calc(td, [("", "")])
    t = h._types[int(typ[0])] if bool(inw[0]) and int(typ[0]) >= 0 else None
    return None if t is None or adjust._norm(t) in off else t


def _day_plan(new_h, old_h, cal_rows, fd: date, today: date, st) -> dict:
    """B-5: {type: set of target days} compared day by day: the days from the forecast day of the file to
    max(auto_learn_days_before, 31) + GATE_MARGIN_DAYS days ahead, and every day around an upcoming period (module
    docstring), that lie in a window of the type in the new run or in the run in use, +- GATE_MARGIN_DAYS."""
    horizon = max(int(st.auto_learn_days_before), 31) + GATE_MARGIN_DAYS
    days = {fd + timedelta(days=i) for i in range(horizon + 1)}
    for u in upcoming(cal_rows, today, st.auto_learn_days_before, st.disabled_types):
        a, b = date.fromisoformat(u["date_from"]), date.fromisoformat(u["date_to"])
        days |= {a + timedelta(days=i) for i in range(-DAY_SEARCH_DAYS, (b - a).days + DAY_SEARCH_DAYS + 1)}
    out: dict = {}
    off = adjust.parse_disabled(st.disabled_types)
    for d in sorted(x for x in days if x >= fd):
        for h in (new_h, old_h):
            t = _day_type(h, d, off)
            if t is not None:
                out.setdefault(t, set()).update(d + timedelta(days=m) for m in range(-GATE_MARGIN_DAYS,
                                                                                     GATE_MARGIN_DAYS + 1))
    return {t: {d for d in v if d >= fd} for t, v in out.items()}


def _estimate(h, acc: dict, td: date) -> float:
    """B-5 substitute for a target day beyond the file: sum over the SKU x FC of the model rows of
    roundup(mean raw_value of the key in the file x factor used on that day) + the mean daily total of the other rows."""
    keys = list(acc["base"])
    tot = acc["other"] / max(1, len(acc["days"]))
    if h is None:
        return tot + sum(pe._roundup(s / n) for s, n in acc["base"].values())
    h.prepare(keys)
    try:
        for key, (s, n) in acc["base"].items():
            tot += pe._roundup(s / n * h.lookup(key[1], key[0], td)[0])
    finally:
        h._tables.pop(td, None)          # one day at a time: never every table of the period in memory
    return tot


def _day_changes(plan: dict, acc: dict, new_h, old_h) -> list[dict]:
    """B-5: one entry per (type, day) of the plan: totals with the new factors / the factors in use, change %, method
    (file = the rows of that day in the file; thay_the = _estimate; khong_kiem_duoc = beyond the file without a base)."""
    out, est = [], {}
    for t in sorted(plan):
        for d in sorted(plan[t]):
            if d in acc["days"]:
                new, old = acc["days"][d][0], acc["days"][d][1]
                how = "file"
            elif acc["base"]:
                if d not in est:
                    est[d] = (_estimate(new_h, acc, d), _estimate(old_h, acc, d))
                new, old = est[d]
                how = "thay_the"
            else:
                out.append({"holiday_type": t, "day": str(d), "method": "khong_kiem_duoc", "pct": None,
                            "total_new": None, "total_in_use": None, "reason": UNCHECKED_NO_BASE})
                continue
            pct = 0.0 if new == old else (None if old == 0 else (new - old) / old * 100)
            x = {"holiday_type": t, "day": str(d), "method": how, "total_new": round(new, 3),
                 "total_in_use": round(old, 3), "pct": None if pct is None else round(pct, 3)}
            if pct is None:                 # B-6: in use 0, new > 0: an unbounded change (above any threshold)
                x["reason"] = UNBOUNDED_FROM_ZERO
            out.append(x)
    return out


def _actual_near_zero(summ: dict, t: str, k) -> bool:
    """1419-4a, first learning: the actual of type t at day k (summary_json["actual_by_year"][t][year][k], actual / base
    at the ALL level) was <= ACTUAL_ZERO in every learned year, at least one with a number. A value None (NaN when
    stored: no base that year) is skipped; no such record, a learned year missing in it, the day k missing in a year,
    or k unknown -> False (held: nothing justifies the 0)."""
    if k is None:
        return False
    by_year = (summ.get("actual_by_year") or {}).get(t)
    years = next((m.get("years") for m in summ.get("types", []) if m.get("holiday_type") == t), None)
    if not isinstance(by_year, dict) or not years:
        return False
    vals = []
    for y in years:
        row = by_year.get(str(y))
        if not isinstance(row, dict):
            return False
        if str(int(k)) not in row:          # the day was not measured that year: held
            return False
        v = row[str(int(k))]
        if v is None:                       # NaN when stored (no base that year): skipped
            continue
        try:
            vals.append(float(v))
        except (TypeError, ValueError):
            return False
    return bool(vals) and all(v <= ACTUAL_ZERO for v in vals)


def _zero_factors(conn, run_id: str, prev_id: str | None, off=frozenset(), summ: dict | None = None) -> list[dict]:
    """1419-4a, factor level of he_so_ve_0: the group factors (applied, holiday_factors.factor) and SKU multipliers of the
    run that are "0" while the same key of prev_id is above it or absent (absent = x1.0, no adjustment); 0 -> 0 passes.
    1419-4b: a group factor counts as 0 at or below ZERO_FACTOR_MAX (0.01 -> 0.01 passes, 0.05 -> 0.011 passes); a SKU
    multiplier only at exactly 0. prev_id None (first learning): a group factor 0 passes only when the actual was ~ 0
    (_actual_near_zero on `summ`), a SKU multiplier 0 never. Switched-off types (`off`, parsed disabled_types) are
    skipped."""
    out = []
    lim = ZERO_FACTOR_MAX + ZERO_FACTOR_EPS
    for t, lv, fc, abc, k, new, old in conn.execute(
            "SELECT n.holiday_type, n.level, n.fc_id, n.abc, n.rel_day, n.factor, o.factor FROM holiday_factors n "
            "LEFT JOIN holiday_factors o ON o.run_id=? AND o.scope_key=n.scope_key AND o.holiday_type=n.holiday_type "
            "AND o.level=n.level AND o.fc_id=n.fc_id AND o.abc=n.abc AND o.rel_day=n.rel_day "
            "WHERE n.run_id=? AND n.factor<=? ORDER BY n.holiday_type, n.level, n.fc_id, n.abc, n.rel_day",
            (prev_id, run_id, lim)):
        if adjust._norm(t) in off or (old is not None and old <= lim):
            continue
        if prev_id is None and _actual_near_zero(summ or {}, t, k):
            continue
        out.append({"cap": "he_so_nhom", "holiday_type": t, "k": int(k), "level": lv, "fc_id": fc, "abc": abc,
                    "truoc": None if prev_id is None else (1.0 if old is None else float(old)), "moi": float(new),
                    **({"truoc_vang": True} if prev_id is not None and old is None else {})})
    for t, fc, sku, ph, old in conn.execute(
            "SELECT n.holiday_type, n.fc_id, n.sku_id, n.phase, o.multiplier FROM holiday_sku_multipliers n "
            "LEFT JOIN holiday_sku_multipliers o ON o.run_id=? AND o.scope_key=n.scope_key "
            "AND o.holiday_type=n.holiday_type AND o.fc_id=n.fc_id AND o.sku_id=n.sku_id AND o.phase=n.phase "
            "WHERE n.run_id=? AND n.multiplier=0 ORDER BY n.holiday_type, n.fc_id, n.sku_id, n.phase", (prev_id, run_id)):
        if adjust._norm(t) in off or (old is not None and old == 0):
            continue
        out.append({"cap": "he_so_sku", "holiday_type": t, "fc_id": fc, "sku_id": sku, "phase": ph,
                    "truoc": None if prev_id is None else (1.0 if old is None else float(old)), "moi": 0.0,
                    **({"truoc_vang": True} if prev_id is not None and old is None else {})})
    return out


def _day_k(h, td: date):
    """k (day relative to the holiday, anchor frame) of a target day in the windows of a Holiday, None outside."""
    if h is None:
        return None
    k = h._calc(td, [("", "")])[0][0]
    return None if k != k else int(k)


def _zero_days(ch: list, prev_id: str | None, new_h, summ: dict) -> list[dict]:
    """1419-4a, day level of he_so_ve_0: the (type, day) entries of _day_changes whose total in use (x1.0 when nothing is
    in use) is above 0 and the new total exactly 0. With no run in use one passes only when the actual of the type at
    that k was ~ 0 (_actual_near_zero). A day beyond the file (method thay_the) is held as well, its method recorded."""
    out = []
    for x in ch:
        if x.get("total_new") is None or x["total_new"] != 0 or not (x.get("total_in_use") or 0) > 0:
            continue
        k = _day_k(new_h, date.fromisoformat(x["day"]))
        if prev_id is None and _actual_near_zero(summ, x["holiday_type"], k):
            continue
        out.append({"cap": "tong_ngay", "holiday_type": x["holiday_type"], "day": x["day"], "k": k,
                    "truoc": x["total_in_use"], "moi": 0.0, "method": x["method"]})
    return out


def _zero_text(z: dict) -> str:
    """One readable line of a he_so_ve_0 entry (type, k / day, level, before -> after)."""
    where = (f"ngay {z['day']} (k={z.get('k')}, {z.get('method')})" if z["cap"] == "tong_ngay" else
             f"fc={z['fc_id']} sku={z['sku_id']} ngay {z['day']} (k={z.get('k')})" if z["cap"] == "dong" else
             f"k={z['k']} {z['level']} fc={z['fc_id'] or '-'} abc={z['abc'] or '-'}" if z["cap"] == "he_so_nhom" else
             f"fc={z['fc_id']} sku={z['sku_id']} {z['phase']}")
    before = "x1.0 (chua co lan dang dung)" if z["truoc"] is None else f"{z['truoc']:g}"
    return f"{z['cap']} {z['holiday_type']} {where}: {before} -> {float(z.get('moi') or 0.0):g}"


def zero_rows_acc(off=frozenset(), exempt=None) -> dict:
    """1419-4b: the accumulator of the row level of he_so_ve_0, given to scan(zrows=...) with holidays [new, in use].
    `off` = switched-off types (skipped); `exempt(type, k)` -> True = a held row of that day is not held (first
    learning, the actual was ~ 0: _actual_near_zero), counted in rows_exempt. Filled by _tally_rows: "types" {type:
    counters ZERO_ROW_KEYS}, "held" the first ZERO_MAX held rows (cap "dong"); "_day" caches (type, k, exempt) per day."""
    return {"off": off, "exempt": exempt, "types": {}, "held": [], "_day": {}}


def _tally_rows(z: dict, rows: list, vals: list, new_h, old_h) -> None:
    """1419-4b, row level of he_so_ve_0 (owner 23/12/2026), one block of model rows: per holiday type of the target day
    (_day_type of the new run, else of the run in use; a row outside every window is the same in both and skipped) the
    rows whose number in use (roundup(raw_value x factor in use), x1.0 when none) is >= ZERO_ROW_MIN and the new one
    exactly 0 (rows_hold: holds the run), 1 -> 0 (rows_1_to_0) and 0 -> >= 1 (rows_0_to_up), information only. `vals`
    = the rounded numbers per Holiday of _block (vals[0] new, vals[1] in use); only the counters and ZERO_MAX examples
    are kept, never the rows."""
    for i, (sku, fc, td, _raw, _u0, elig, _u, _f) in enumerate(rows):
        if not elig:
            continue
        d = z["_day"].get(td)
        if d is None:
            t = _day_type(new_h, td, z["off"]) or _day_type(old_h, td, z["off"])
            k = _day_k(new_h, td)
            k = _day_k(old_h, td) if k is None else k
            d = z["_day"][td] = (t, k, t is not None and z["exempt"] is not None and bool(z["exempt"](t, k)))
        t, k, ex = d
        if t is None:
            continue
        c = z["types"].get(t)
        if c is None:
            c = z["types"][t] = dict.fromkeys(ZERO_ROW_KEYS, 0)
        new, old = vals[0][i], vals[1][i]
        c["rows_total_model"] += 1
        if new == 0 and old >= ZERO_ROW_MIN:
            if ex:
                c["rows_exempt"] += 1
                continue
            c["rows_hold"] += 1
            if len(z["held"]) < ZERO_MAX:
                z["held"].append({"cap": "dong", "holiday_type": t, "fc_id": fc, "sku_id": sku, "day": str(td), "k": k,
                                  "truoc": float(old), "moi": float(new)})
        elif new == 0 and old > 0:
            c["rows_1_to_0"] += 1
        elif old == 0 and new >= 1:
            c["rows_0_to_up"] += 1


def _zero_rows_view(z: dict | None, ch: list) -> dict | None:
    """1419-4b: the row counters of the gate record (gate.zero_rows): totals, per type, the days of the plan beyond the
    file (no row to check: not held at the row level, only the day-total estimate of doi_lon_nhat_ngay); None = not
    checked (no usable Excel)."""
    if z is None:
        return None
    tot = {key: sum(c[key] for c in z["types"].values()) for key in ZERO_ROW_KEYS}
    beyond = sorted({x["day"] for x in ch if x.get("method") != "file"})
    return {**tot, "types": {t: dict(c) for t, c in sorted(z["types"].items())}, "min_in_use": ZERO_ROW_MIN,
            "days_beyond_file": len(beyond)}


def _gated_ceiling(stored: dict | None, applies: set, per_prev: dict) -> dict | None:
    """B-5: summary_json["ceiling"] of an AUTO run after its gate: applies_to = the computed types the gate compared day
    by day; carried = the ceiling in use (per type) of every other type, which keeps it."""
    if not isinstance(stored, dict):
        return None
    types = list((stored.get("types") or {}))
    out = {k: v for k, v in stored.items() if k not in ("applies_to", "carried")}
    out["applies_to"] = sorted(t for t in types if t in applies)
    out["carried"] = {t: per_prev[t] for t in types if t not in applies and t in per_prev}
    return out


def _block(buf, col, holidays: list, acc: dict, check=None) -> None:
    rows = []
    i_he = col.get(adjust.EXTRA_COLUMNS[0])
    for v in buf:
        td = pe._as_date(v[col["target_date"]])
        if td is None:
            continue
        raw = pe._num(v[col["raw_value"]])
        elig = (v[col["forecast_source"]] == pe.LIGHTGBM and v[col["fallback_reason"]] in (None, "", pe.REASON_PREVIOUS)
                and raw is not None)
        used = pe._num(v[col["forecast_used"]])
        f_file = pe._num(v[i_he]) if i_he is not None and i_he < len(v) else None
        rows.append((v[col["sku_code"]], v[col["fc_code"]], td, raw, used or 0.0, elig, used, f_file))
    keys = list(dict.fromkeys((r[0], r[1]) for r in rows if r[5]))
    if "base" in acc:                   # B-5: the base forecast of the file for the days beyond it (_estimate)
        for sku, fc, _td, raw, used0, elig, _u, _f in rows:
            if elig:
                b = acc["base"].setdefault((sku, fc), [0.0, 0])
                b[0] += raw
                b[1] += 1
            else:
                acc["other"] += used0
    z = acc.get("zrows") if len(holidays) >= 2 else None
    vals = [] if z is not None else None    # 1419-4b: the rounded number of each row per Holiday, this block only
    for j, h in enumerate(holidays):
        if h is not None:
            h.prepare(keys)
        col_j = [] if vals is not None else None
        for sku, fc, td, raw, used0, elig, _u, _f in rows:
            day = acc["days"].setdefault(td, [0.0] * len(holidays))
            x = pe._roundup(raw * (h.lookup(fc, sku, td)[0] if h is not None else 1.0)) if elig else used0
            day[j] += x
            if col_j is not None:
                col_j.append(x)
        if vals is not None:
            vals.append(col_j)
    if z is not None:
        _tally_rows(z, rows, vals, holidays[0], holidays[1])
    if check is None:
        return
    # K2: the file's own rounding. A row of the model WITH a factor in the file (he_so_le != 1): forecast_used must be
    # roundup(raw_value x he_so_le) - MANDATORY (round_bad), and that factor is compared with the run in use
    # (check["prev"]; mandatory only when the file pins that very run, informative otherwise: the settings may have
    # changed since). A row with he_so_le empty or 1: compared with roundup(raw_value) for information only
    # (round_info): such a row was not changed by a factor, and its rounding is already checked by KIEM_CHUNG on a file
    # without the factor columns
    prev = check.get("prev")
    if prev is not None:
        prev.prepare(keys)
    for sku, fc, td, raw, _u0, elig, used, f_file in rows:
        if not elig:
            continue
        f = 1.0 if f_file is None else f_file
        check["round_rows"] += 1
        if f == 1.0:
            if used is None or pe._roundup(raw) != used:
                check["round_info"] += 1
        else:
            if used is None or pe._roundup(raw * f) != used:
                check["round_bad"] += 1
            check["factor_rows"] += 1
            pf = prev.lookup(fc, sku, td)[0] if prev is not None else 1.0
            if abs(pf - f) > 1e-6:
                check["factor_diff"] += 1


def scan(path, holidays: list, check: dict | None = None, base: bool = False, zrows: dict | None = None) -> dict:
    """One streamed pass over an official daily Excel: {"days": {target_date: [total per Holiday]}} where a row of the
    model (parallel_export rule) counts roundup(raw_value x factor used of that Holiday; None = no factor) and any
    other row its forecast_used as written; with `check` also the counters of the file's own rounding / factors; with
    `base` (B-5) also {"base": {(sku, fc): [sum raw_value, rows]} of the model rows, "other": sum forecast_used of the
    other rows}; with `zrows` (1419-4b, zero_rows_acc; holidays = [new, in use]) also the row level of he_so_ve_0,
    filled in place (acc["zrows"])."""
    from openpyxl import load_workbook
    acc = {"days": {}, **({"base": {}, "other": 0.0} if base else {}), **({"zrows": zrows} if zrows is not None else {})}
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        for nm in wb.sheetnames:
            if not nm.startswith(pe.SHEET_PREFIX):
                continue
            ws = wb[nm]
            col = {h: i for i, h in enumerate(pe._header(ws))}
            miss = [c for c in pe.REQUIRED if c not in col]
            if miss:
                raise ValueError(f"{nm}: missing columns {miss}")
            buf = []
            for values in ws.iter_rows(min_row=2, values_only=True):
                buf.append(values)
                if len(buf) >= pe.BLOCK_ROWS:
                    _block(buf, col, holidays, acc, check)
                    buf = []
            if buf:
                _block(buf, col, holidays, acc, check)
    finally:
        wb.close()
    return acc


def totals(path, forecast_date: date, holidays: list, days: int = GATE_DAYS) -> list[float]:
    """Totals of the target days [forecast_date, forecast_date + days - 1] (scan), one per Holiday."""
    end = forecast_date + timedelta(days=days - 1)
    out = [0.0] * len(holidays)
    for td, v in scan(path, holidays)["days"].items():
        if forecast_date <= td <= end:
            out = [a + b for a, b in zip(out, v)]
    return out


BASE_DETAIL_KEYS = ("max_abs_ln", "max_day", "max_k", "level_f", "drift_pct", "detrended_max", "n_days", "thr")


def _base_entries(summ: dict, warn: dict) -> list[dict]:
    """1420-1 key "nen" of nen_on_dinh: one entry per (type, learned year) with a stored base_check_detail
    (learn._base_detail; a year below its minimum of days has every number None), the warned years first, at most
    BASE_MAX. Empty for a run learned before 1.4.20 (no detail stored): the item is then judged on the warning alone."""
    out = []
    for m in summ.get("types", []):
        d = m.get("diagnostics") or {}
        det = d.get("base_check_detail")
        if not isinstance(det, dict):
            continue
        warned = {str(y) for y in warn.get(m.get("holiday_type")) or []}
        for y, v in det.items():
            v = v if isinstance(v, dict) else {}
            out.append({"holiday_type": m.get("holiday_type"), "year": str(y), "warned": str(y) in warned,
                        "base_check": (d.get("base_check") or {}).get(str(y)),
                        **{k: v.get(k) for k in BASE_DETAIL_KEYS}})
    out.sort(key=lambda e: (not e["warned"], str(e["holiday_type"]), e["year"]))
    return out[:BASE_MAX]


def gate(conn, run_id: str, scope: str, st, official: dict | None = None, work_dir=None, today: date | None = None) -> dict:
    """The items of the safety gate (module docstring) of a stored run; nothing is written here."""
    from ..timeutil import today_vn
    today = today or today_vn()
    items = []

    def add(name, ok, detail="", **extra):
        items.append({"name": name, "ok": bool(ok), "detail": str(detail)[:500], **extra})

    def add_day_item(ch: list, prev_id):
        """B-5 doi_lon_nhat_ngay: kind DAY_THRESHOLD (above the threshold: the owner may approve), DAY_NOT_CHECKED
        (a day neither in the file nor estimable: learned again later). B-6: a day whose total in use is 0 and the new
        one above 0 is an UNBOUNDED change = above the threshold (DAY_THRESHOLD, approvable, never a stuck reference);
        the days without a change % are listed in "unchecked_days" with their reason (UI: "chua kiem duoc")."""
        lim = out["day_threshold_pct"]
        top = sorted((x for x in ch if x["pct"] is not None), key=lambda x: -abs(x["pct"]))
        unb = [x for x in ch if x.get("reason") == UNBOUNDED_FROM_ZERO]
        nob = [x for x in ch if x.get("reason") == UNCHECKED_NO_BASE]
        out["max_day_change"] = unb[0] if unb else (top[0] if top else None)
        out["day_changes_top"] = top[:DAY_TOP]
        out["unchecked_days"] = (unb + nob)[:UNCHECKED_MAX]
        out["day_methods"] = {m: sum(x["method"] == m for x in ch) for m in ("file", "thay_the", "khong_kiem_duoc")}
        head = (f"lon nhat {top[0]['holiday_type']} {top[0]['day']}: {top[0]['pct']:.2f} % ({top[0]['method']}), "
                if top else "") + f"nguong {lim:g} %; so ngay {out['day_methods']}"
        if unb:
            head = (f"{len(unb)} ngay tong dang dung 0, tong moi > 0 (doi vo han, vd {unb[0]['holiday_type']} "
                    f"{unb[0]['day']}); " + head)
        if not ch:
            add("doi_lon_nhat_ngay", True, "khong co ngay le nao trong cac ngay toi")
        elif prev_id is None:
            add("doi_lon_nhat_ngay", True, "chua co lan hoc dang dung: so voi x1.0 chi de tham khao; " + head)
        elif nob:
            add("doi_lon_nhat_ngay", False, "KHONG KIEM DUOC: co ngay le ngoai file Excel va file khong co dong mo hinh "
                "de uoc tinh; giu lai, hoc lai sau; " + head, kind=DAY_NOT_CHECKED)
            recheck.add("doi_lon_nhat_ngay")
        else:
            ok = not unb and abs(top[0]["pct"]) <= lim
            add("doi_lon_nhat_ngay", ok, head, **({} if ok else {"kind": DAY_THRESHOLD}))

    recheck = set()                     # failed items that time can fix: the run is learned again on a later day
    learned = store.read_learned(conn, run_id)
    cal_rows = adjust.read_calendar(conn)
    summ = store.run_summary(conn, run_id)
    add("co_ket_qua", any(lt.window is not None for lt in learned),
        f"{sum(lt.window is not None for lt in learned)} loai le co khung")
    mism = adjust.frame_mismatch(learned, cal_rows)
    add("khung_khop_lich", not mism, json.dumps(mism, ensure_ascii=False) if mism else "")
    bad = conn.execute("SELECT (SELECT COUNT(*) FROM holiday_factors WHERE run_id=? AND NOT (factor >= 0)) + "
                       "(SELECT COUNT(*) FROM holiday_sku_multipliers WHERE run_id=? AND NOT (multiplier >= 0))",
                       (run_id, run_id)).fetchone()[0]
    add("he_so_hop_le", bad == 0, f"{bad} he so khong hop le")
    # K3: the learning saw every day of its seasons (du_lieu_day_du, hard) and its base check raised no warning
    # (1420-1: nen_on_dinh, approvable)
    jb = summ.get("job") or {}
    miss_days = jb.get("n_missing_days")
    warn = {m["holiday_type"]: (m.get("diagnostics") or {}).get("base_check_warning")
            for m in summ.get("types", []) if (m.get("diagnostics") or {}).get("base_check_warning")}
    # fail-closed (B-3): a run without the count (not learned by job.run_learn of 1.4.18) never passes
    add("du_lieu_day_du", miss_days == 0,
        f"ngay thieu dong {miss_days if miss_days is not None else 'khong ghi nhan'}")
    nen = _base_entries(summ, warn)
    add(BASE_ITEM, not warn,
        (f"canh bao nen {warn}: chu du an doc so va duyet tay" if warn else "khong canh bao nen")
        + ("" if nen or not warn else " (lan hoc khong ghi chi tiet nen)"), nen=nen)
    prev = store.latest_run(conn, scope)
    prev_id = prev["run_id"] if prev else None
    # 1419-4a he_so_ve_0, factor level (against the run in use, or x1.0 + the actual of the years when none); the day
    # level is added below with the totals of the file, the item after them
    zero = _zero_factors(conn, run_id, prev_id, adjust.parse_disabled(st.disabled_types), summ)
    zero_days_checked = False
    zrows = None                        # 1419-4b: the row level, filled by the scan of the file below
    # B-5: the ceiling in use per type (the run in use with the current settings) and the one of the new run
    base_prev, per_prev = ceiling.effective(store.run_summary(conn, prev_id).get("ceiling") if prev_id else None, st)
    stored_ceil = summ.get("ceiling")
    applies: set = set()
    out = {"prev_run_id": prev_id, "threshold_pct": float(st.auto_learn_max_total_change_pct), "change_pct": None,
           "file": None, "forecast_date": None, "compared_days": None,
           "day_threshold_pct": float(st.auto_learn_max_day_change_pct), "max_day_change": None,
           "gate_version": GATE_VERSION}
    official = official if official is not None else _newest_excel(conn)
    problem = "chua co file Excel hang ngay nao" if official is None else _excel_problem(official, today)
    add("file_excel", problem is None, problem or "")
    if problem:
        recheck.add("file_excel")          # B-5: doi_lon_nhat_ngay is not listed then (file_excel holds the run)
    else:
        fd = date.fromisoformat(str(official["forecast_date"])[:10])
        out.update({"file": Path(official["path"]).name, "forecast_date": str(fd)})
        wd = Path(work_dir) if work_dir else paths.holiday_dir() / "gate"
        wd.mkdir(parents=True, exist_ok=True)
        history._check_disk(wd / "x", GATE_MIN_FREE_GB)
        tmp = wd / f"{run_id}.xlsx"
        try:
            res = pe.build_parallel_workbook(official["path"], learned, cal_rows, tmp, fd, overwrite=True)
        finally:
            if tmp.exists():
                tmp.unlink()
        adjusted = _has_factor_columns(official["path"])
        for x in res["checks"]:
            ok, detail = x["ket_qua"] != pe.KHONG_DAT, x["chi_tiet"]
            if adjusted and x["kiem_tra"] == "lam_tron_trung_ban_chinh_thuc":
                # the official file of 1.4.17+ carries the factors in use: its forecast_used is roundup(raw_value x
                # he_so_le), not roundup(raw_value), inside their windows. This row is informative only; the mandatory
                # check of the rounding is lam_tron_file below (every row against the factor written in the file)
                ok, detail = True, (f"file chinh thuc da co he so le (cot {adjust.EXTRA_COLUMNS[0]}): chi de tham khao, "
                                    f"kiem bat buoc la lam_tron_file; {detail}")
            if x["kiem_tra"] == "tat_ca":
                ok = all(i["ok"] for i in items if i["name"].startswith("kiem_chung:"))
            add(f"kiem_chung:{x['kiem_tra']}", ok, detail)
        # A2 (reviewer): the 9 KIEM_CHUNG rows must all be there (a missing row is never read as passed); a row added
        # by a later parallel_export is checked by the loop above like the others
        names = {x["kiem_tra"] for x in res["checks"]}
        lack = [n for n in KIEM_CHUNG_ITEMS if n not in names]
        add("kiem_chung_thieu", not lack,
            f"{len(KIEM_CHUNG_ITEMS) - len(lack)}/{len(KIEM_CHUNG_ITEMS)} muc KIEM_CHUNG bat buoc (file co "
            f"{len(res['checks'])} dong)" + (f"; thieu {lack}" if lack else ""))
        outside = next((x for x in res["checks"] if x["kiem_tra"] == "dong_doi_chi_trong_khung"), None)
        add("dong_ngoai_khung_0", outside is not None and outside["ket_qua"] == pe.DAT,
            outside["chi_tiet"] if outside else "khong co dong kiem")
        old_h = _holiday(conn, prev_id, cal_rows, fd, st)
        # B-5: the types compared day by day (windows only: they do not depend on the ceiling) apply their own new
        # ceiling; every other type keeps the ceiling in use. An upcoming type without any window day has no factor
        # to cap: listed too (it would otherwise be due again every day)
        plan = _day_plan(_holiday(conn, run_id, cal_rows, fd, st), old_h, cal_rows, fd, today, st)
        applies = set(plan) | {u["holiday_type"] for u in upcoming(cal_rows, today, st.auto_learn_days_before,
                                                                    st.disabled_types)}
        # B-6: a switched-off type (disabled_types) is neither compared nor applied (plan / upcoming skip it). In mode
        # fixed the comparison used max_increase for every type: no own ceiling is validated (applies empty), and
        # every type carries the ceiling STORED by the run in use whatever the mode, so a later switch to auto never
        # drops a type to max_increase (nor applies an unchecked ceiling) without a gate
        if st.max_increase_mode != ceiling.MODE_AUTO:
            applies = set()
        gated = _gated_ceiling(stored_ceil, applies, ceiling.per_type(
            store.run_summary(conn, prev_id).get("ceiling") if prev_id else None))
        if gated is not None:
            out["ceiling_stored"] = gated
        new_h = _holiday(conn, run_id, cal_rows, fd, st, stored=gated if gated is not None else stored_ceil)
        chk = {"prev": old_h, "round_rows": 0, "round_bad": 0, "round_info": 0, "factor_rows": 0, "factor_diff": 0}
        # 1419-4b: the row level of he_so_ve_0 in the same pass (first learning: a day whose actual was ~ 0 is exempt,
        # as at the factor / day levels)
        zrows = zero_rows_acc(adjust.parse_disabled(st.disabled_types),
                              (lambda t, k: _actual_near_zero(summ, t, k)) if prev_id is None else None)
        acc = scan(official["path"], [new_h, old_h], chk, base=True, zrows=zrows)
        add("lam_tron_file", chk["round_bad"] == 0,
            f"dong mo hinh {chk['round_rows']}, co he so {chk['factor_rows']}: forecast_used khac "
            f"lam_tron(raw_value x he_so_le cua file) {chk['round_bad']}; dong khong he so khac lam_tron(raw_value) "
            f"{chk['round_info']} (chi de tham khao)")
        pinned = _pinned_run(official)
        must = adjusted and prev_id is not None and pinned == prev_id
        add("he_so_file_bang_lan_dang_dung", chk["factor_diff"] == 0 or not must,
            f"dong co he so {chk['factor_rows']}, khac lan dang dung {chk['factor_diff']}; file ghim lan hoc {pinned}"
            + ("" if must else " (chi de tham khao)"))
        # K1: the totals of the target days inside a holiday window of the new or the run in use (+- margin)
        days = sorted(acc["days"])
        win = {d for d in days if _in_window(new_h, d) or _in_window(old_h, d)}
        comp = [d for d in days if any(abs((d - w).days) <= GATE_MARGIN_DAYS for w in win)]
        out["compared_days"] = [str(comp[0]), str(comp[-1]), len(comp)] if comp else None
        if not comp:
            up = upcoming(cal_rows, today, st.auto_learn_days_before, st.disabled_types)
            starts_in = any(days and days[0] <= date.fromisoformat(u["date_from"]) <= days[-1] for u in up)
            add("tong_ngay_le", prev_id is not None and starts_in,
                f"KHONG KIEM DUOC: file ({days[0] if days else '-'}..{days[-1] if days else '-'}) khong co ngay nao "
                "trong khung le; giu lai, hoc lai khi file phu khung le")
            if not (prev_id is not None and starts_in):
                recheck.add("tong_ngay_le")
        elif prev_id is None:
            add("tong_ngay_le", True, "chua co lan hoc dang dung: khong so sanh (chi de tham khao)")
        else:
            t_new = sum(acc["days"][d][0] for d in comp)
            t_old = sum(acc["days"][d][1] for d in comp)
            pct = 0.0 if t_new == t_old else (None if t_old == 0 else (t_new - t_old) / t_old * 100)
            out.update({"total_new": t_new, "total_in_use": t_old,
                        "change_pct": None if pct is None else round(pct, 3)})
            add("tong_ngay_le", pct is not None and abs(pct) <= out["threshold_pct"],
                f"{len(comp)} ngay {comp[0]}..{comp[-1]}: tong moi {t_new:g}, dang dung {t_old:g}, doi "
                f"{'khong tinh duoc' if pct is None else f'{pct:.2f} %'}, nguong {out['threshold_pct']:g} %")
        # B-5 (advisor LE22-B-ADV-2): per holiday type and per day, the change of the day total (a peak day may move far
        # more than the total of the period)
        ch = _day_changes(plan, acc, new_h, old_h)
        add_day_item(ch, prev_id)
        # 1419-4a he_so_ve_0, day level: a (type, day) total above 0 in use (x1.0 when none) and 0 with the new run
        zero += _zero_days(ch, prev_id, new_h, summ)
        zero_days_checked = True
        out["zero_rows"] = _zero_rows_view(zrows, ch)
    zr = out.get("zero_rows")
    held_rows = zrows["held"] if zr else []
    n_rows = zr["rows_hold"] if zr else 0
    # the day totals first (what moves the forecast), then ZERO_EXAMPLES held rows (1419-4b), then the factors, then
    # the other held rows; stable within each level
    zero.sort(key=lambda z: z["cap"] != "tong_ngay")
    n_days = sum(z["cap"] == "tong_ngay" for z in zero)
    listed = zero[:n_days] + held_rows[:ZERO_EXAMPLES] + zero[n_days:] + held_rows[ZERO_EXAMPLES:]
    out["zero_items"] = listed[:ZERO_MAX]
    out["zero_items_total"] = len(zero) + n_rows
    first = listed[0] if listed else None
    add(ZERO_ITEM, not zero and not n_rows,
        (f"GIU LAI: {len(zero)} he so / tong ngay le tu > 0 ve 0 (he so nhom: <= {ZERO_FACTOR_MAX:g}), {n_rows} dong "
         f"dang dung >= {ZERO_ROW_MIN} ve 0; chu du an co the duyet tay sau khi xem" if first else
         f"khong co he so / tong ngay le nao tu > 0 ve 0 (he so nhom: <= {ZERO_FACTOR_MAX:g}), khong co dong nao dang "
         f"dung >= {ZERO_ROW_MIN} ve 0")
        + (f"; dong 1->0: {zr['rows_1_to_0']}, dong 0->tang: {zr['rows_0_to_up']} (chi de biet)" if zr else "")
        + (f"; dong mien (thuc te cac nam ~0): {zr['rows_exempt']}" if zr and zr["rows_exempt"] > 0 else "")
        + (f"; {zr['days_beyond_file']} ngay le ngoai file: khong kiem duoc dong cho ngay ngoai file (chi uoc tinh "
           "tong ngay)" if zr and zr["days_beyond_file"] else "")
        + ("" if zero_days_checked else "; cap tong ngay chua kiem, cap dong chua kiem (khong co file Excel dung duoc)")
        + ("; chua co lan hoc dang dung: so voi x1.0, ve 0 chi qua khi thuc te cac nam <= "
           f"{ACTUAL_ZERO:g} muc nen" if prev_id is None else "")
        + (f"; vd {_zero_text(first)}" if first else ""))
    # B-5: the ceiling in use -> the new one per type (ceiling_change). A2 (owner 22/12/2026): a change of the ceiling
    # is NOT held for approval any more: it is applied with the run when every item passes (doi_lon_nhat_ngay already
    # compares the days with the new ceiling); the record stays so the UI shows "ceiling changed by itself A -> B"
    base_new, per_new = ceiling.effective(out.get("ceiling_stored") or stored_ceil, st)
    cc = {}
    for t, d in sorted(((stored_ceil or {}).get("types") or {}).items()):
        cc[t] = {"old": per_prev.get(t, base_prev), "new": per_new.get(t, base_new), "learned": d.get("value"),
                 "applied": t in ceiling.applied_types(out.get("ceiling_stored"))}
    out["ceiling_change"] = cc
    out["ceiling_changed_types"] = sorted(t for t, v in cc.items()
                                          if v["applied"] and abs(float(v["new"]) - float(v["old"])) > 1e-4)
    # B-4: the first automatic learning after the owner undid a run (the newest DONE / UNDONE run other than this one
    # is UNDONE) is never applied by itself: the owner rejected a learning, so the next one waits for the owner. A2
    # (owner 22/12/2026): the FIRST automatic learning (no run ever in use) is no longer held: applied when every
    # other item passes
    last = conn.execute("SELECT status FROM holiday_learn_runs WHERE scope_key=? AND run_id<>? AND status IN (?, ?) "
                        "ORDER BY started_at DESC, rowid DESC LIMIT 1",
                        (scope, run_id, store.STATUS_DONE, store.STATUS_UNDONE)).fetchone()
    after_undo = last is not None and last[0] == store.STATUS_UNDONE
    add("cho_duyet", not after_undo,
        "" if not after_undo else "lan tu hoc dau tien sau khi chu du an hoan tac: cho chu du an duyet "
        "(POST /api/holiday-effect/approve)")
    if miss_days:
        # B-4: days not loaded yet (today's D-1): learned again on a later day (1420-1: with or without a base warning,
        # which is judged again on the full days)
        recheck.add("du_lieu_day_du")
    out["items"] = items
    out["failed"] = [x["name"] for x in items if not x["ok"]]
    out["ok"] = not out["failed"]
    # learned again later when every failure other than the approval is one that time fixes (1419-4a: he_so_ve_0 as
    # well, so a run also missing its Excel is learned again and judged on the day totals before the owner sees it;
    # 1420-1: nen_on_dinh as well; alone, or with approvable items only, it waits for the owner)
    rest = set(out["failed"]) - {"cho_duyet", ZERO_ITEM, BASE_ITEM}
    out["recheck"] = bool(rest) and rest <= recheck
    # 1420-1 (data review DR2): the failed items time fixes, also beside another approvable failure (recheck False
    # then, e.g. tong_ngay_le KHONG KIEM DUOC + doi_lon_nhat_ngay on its threshold): approve() refuses them all the same
    out["recheck_items"] = sorted(set(out["failed"]) & recheck)
    # A2: HELD and the owner may approve it (only soft failures: a threshold reached, or after an undo); never the
    # default of a first learning or of a ceiling change any more
    out["awaiting_approval"] = awaiting_approval(out)
    # A2: DONE by the gate itself, without an approval (UI: "applied by itself at <at>, ceiling A -> B")
    out["auto_applied"] = out["ok"]
    return out


STALE_ITEM = "lan_dang_dung_doi"     # A2 round 3: the run in use changed during the gate (hard item, recheck)


def _undone_ids(conn, scope: str) -> set:
    return {r[0] for r in conn.execute("SELECT run_id FROM holiday_learn_runs WHERE scope_key=? AND status=?",
                                       (scope, store.STATUS_UNDONE))}


def run_gate(run_id: str, scope: str, cal=None, *, history_path=None, official: dict | None = None,
             work_dir=None) -> dict:
    """Gate of an AUTO run stored CHECKING, then its status DONE / HELD (+ alert when HELD). Never raises: an error is a
    HELD run with the error recorded."""
    conn = db.connect()
    try:
        st = settings(conn) or ss.HolidayEffectSettings()
        undone_before = _undone_ids(conn, scope)           # A2 round 3: an undo during the gate is seen at the end
        try:
            g = gate(conn, run_id, scope, st, official=official, work_dir=work_dir)
        except Exception as e:  # noqa: BLE001 - never DONE by default
            log.warning("holiday gate failed", exc_info=True, extra={"ctx": {"run_id": run_id}})
            # B-3: an error of the gate (disk below the floor, unreadable workbook...) is HELD but learned again later
            g = {"ok": False, "failed": ["loi"], "items": [{"name": "loi", "ok": False,
                                                            "detail": f"{getattr(e, 'code', type(e).__name__)}"}],
                 "change_pct": None, "recheck": True, "gate_version": GATE_VERSION}
        g["at"] = now_iso()
        g["status"] = store.STATUS_DONE if g["ok"] else store.STATUS_HELD
        # B-5: the ceiling of the run is written with its status: only the types the gate compared apply their own
        # (applies_to); the others keep the ceiling in use (carried). Without it (gate error) applies_to stays []
        ceil = g.pop("ceiling_stored", None)

        def in_use_unchanged(c):
            """A2 round 3 (data-reviewer): the gate compared the run with the run in use read at its start, and the
            owner may undo / approve while the workbook is built. In the transaction that writes DONE: the run in use
            must still be gate.prev_run_id and no run of the scope became UNDONE since the gate started; else HELD
            lan_dang_dung_doi (learned again later, never approvable, like HOLIDAY_APPROVE_STALE). A run HELD by its
            items is marked the same way (recheck): its comparison no longer holds either, and a HELD cho_duyet record
            compared with an undone run would otherwise stay the reference (never learned again, approve STALE)."""
            if "prev_run_id" not in g:          # gate error: HELD already, learned again later
                return None
            cur = store.latest_run(c, scope)
            cur_id = cur["run_id"] if cur else None
            new_undone = sorted(_undone_ids(c, scope) - undone_before)
            if cur_id == g.get("prev_run_id") and not new_undone:
                return None
            g["items"].append({"name": STALE_ITEM, "ok": False,
                               "detail": f"lan dang dung doi trong luc kiem: luc dau {g.get('prev_run_id')}, nay "
                                         f"{cur_id}; hoan tac moi {new_undone or 'khong'}; giu lai, hoc lai sau"})
            g.update({"ok": False, "failed": g["failed"] + [STALE_ITEM], "status": store.STATUS_HELD, "recheck": True,
                      "awaiting_approval": False, "auto_applied": False, "in_use_now": cur_id})
            return store.STATUS_HELD

        if not store.set_status(conn, run_id, g["status"], guard=in_use_unchanged, gate=g,
                                **({"ceiling": ceil} if ceil is not None else {})):
            # K4: the row is no longer CHECKING (closed meanwhile): never turned DONE afterwards
            g["status"] = conn.execute("SELECT status FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()[0]
            g["auto_applied"] = False
            log.warning("holiday gate: run no longer CHECKING", extra={"ctx": {"run_id": run_id, "status": g["status"]}})
            return g
        if not g["ok"]:
            with db.tx(conn) as c:
                db.alert(c, "WARNING", "HOLIDAY_LEARN_HELD", {"run_id": run_id, "failed": g["failed"],
                                                              "change_pct": g.get("change_pct"),
                                                              "max_day_change": g.get("max_day_change"),
                                                              "awaiting_approval": g.get("awaiting_approval")},
                         "holiday_learn_run", run_id)
        return g
    finally:
        conn.close()


def manual_zero_warning(run_id: str, scope: str) -> dict | None:
    """1419-4a: a MANUAL run is DONE at once, without the gate (unchanged). Its factors are compared with the DONE run
    in use before it (the newest DONE run of the scope other than this one) at the factor level of he_so_ve_0
    (_zero_factors): a factor above 0 there and exactly 0 here -> summary_json["zero_warning"] (count, a few examples)
    and one WARNING alert ZERO_WARNING_CODE; the run stays DONE. Nothing without a previous DONE run. Never raises
    (the run is stored already)."""
    try:
        conn = db.connect()
        try:
            prev = conn.execute("SELECT run_id FROM holiday_learn_runs WHERE scope_key=? AND status=? AND run_id<>? "
                                "ORDER BY started_at DESC, rowid DESC LIMIT 1",
                                (scope, store.STATUS_DONE, run_id)).fetchone()
            if prev is None:
                return None
            st = settings(conn)
            zero = _zero_factors(conn, run_id, prev[0], adjust.parse_disabled(st.disabled_types) if st else frozenset())
            if not zero:
                return None
            w = {"prev_run_id": prev[0], "n": len(zero), "items": zero[:ZERO_EXAMPLES],
                 "text": [_zero_text(z) for z in zero[:ZERO_EXAMPLES]]}
            with db.tx(conn) as c:
                r = c.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()
                s = json.loads(r[0] or "{}") if r else {}
                s["zero_warning"] = store._jsafe(w)
                c.execute("UPDATE holiday_learn_runs SET summary_json=? WHERE run_id=?",
                          (json.dumps(s, ensure_ascii=False, allow_nan=False), run_id))
                db.alert(c, "WARNING", ZERO_WARNING_CODE, {"run_id": run_id, "prev_run_id": prev[0], "n": len(zero)},
                         "holiday_learn_run", run_id)
            return w
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - a warning only: the DONE run is never changed by it
        log.warning("holiday learn: zero factor check not done", exc_info=True, extra={"ctx": {"run_id": run_id}})
        return None


# ------------------------------------------------------------------ views (API)
def _gate_view(g: dict) -> dict:
    """B-5 (item 4): what the history page / status show of a gate: total change, largest (type, day) change, ceiling
    in use -> new per type, the forecast day of the Excel compared."""
    return {"ok": g.get("ok"), "failed": g.get("failed"), "change_pct": g.get("change_pct"),
            "threshold_pct": g.get("threshold_pct"), "max_day_change": g.get("max_day_change"),
            "day_threshold_pct": g.get("day_threshold_pct"), "day_changes_top": g.get("day_changes_top"),
            # B-6: how each day was compared, and the days without a change % with their reason ("chua kiem duoc")
            "day_methods": g.get("day_methods"), "unchecked_days": g.get("unchecked_days"),
            "prev_run_id": g.get("prev_run_id"),
            "ceiling_change": g.get("ceiling_change"), "file": g.get("file"), "forecast_date": g.get("forecast_date"),
            "awaiting_approval": g.get("awaiting_approval"),
            # A2: applied by the gate itself (no approval), when, and the types whose ceiling in use changed with it
            "auto_applied": bool(g.get("auto_applied")), "at": g.get("at"),
            "ceiling_changed_types": g.get("ceiling_changed_types"),
            # 1419-4a: what dropped from > 0 to exactly 0 (None in a record stored before 1.4.19)
            "zero_items": g.get("zero_items"), "zero_items_total": g.get("zero_items_total"),
            # 1419-4b: the row counters (rows_hold holds; rows_1_to_0 / rows_0_to_up information only), None = not checked
            "zero_rows": g.get("zero_rows"),
            # 1420-1: the gate that judged the record (None = before 1.4.20: du_lieu_day_du then also held a base warning)
            "gate_version": g.get("gate_version"),
            # 1420-1 (data review DR2): approve() refuses a run learned again by itself (recheck) or with a failed item
            # time fixes beside another one (recheck_items; [] in a record stored before: then only recheck counts)
            "recheck": bool(g.get("recheck")), "recheck_items": list(g.get("recheck_items") or [])}


def _run_item(r: dict, active_id: str | None) -> dict:
    s, prm = r.get("summary") or {}, r.get("params") or {}
    ceil = (s.get("ceiling") or {}).get("types") or {}
    g = s.get("gate")
    return {"run_id": r["run_id"], "started_at": r["started_at"], "finished_at": r["finished_at"],
            "status": r["status"], "active": r["run_id"] == active_id,
            "trigger": s.get("trigger") or prm.get("trigger") or hjob.TRIGGER_MANUAL,
            "types": [{"holiday_type": m.get("holiday_type"), "window": m.get("window"), "years": m.get("years"),
                       "ceiling": (ceil.get(m.get("holiday_type")) or {}).get("value")} for m in s.get("types", [])],
            "factors_written": ((s.get("job") or {}).get("written")),
            "ceiling": {t: {k: d.get(k) for k in ("value", "q85", "n_years", "reason_vi", "reason_en")}
                        for t, d in ceil.items()} or None,
            "ceiling_applies_to": None if "applies_to" not in (s.get("ceiling") or {}) else
            sorted(ceiling.applied_types(s.get("ceiling"))),
            "gate": None if not g else {**_gate_view(g), "items": g.get("items")},
            "undo": s.get("undo"), "error": (s.get("job") or {}).get("error"),
            "zero_warning": s.get("zero_warning")}         # 1419-4a: manual run, a factor > 0 -> 0 (stays DONE)


def runs_view(limit: int = 50) -> dict:
    """GET /api/holiday-effect/runs: the learning runs, newest first, of the active BIGQUERY scope (else every scope)."""
    scope = hjob._scope_or_none()
    with db.read() as c:
        active = store.latest_run(c, scope or store.DEFAULT_SCOPE)
        rows = store.list_runs(c, scope, limit)
    aid = active["run_id"] if active else None
    return {"scope_key": scope, "active_run_id": aid, "items": [_run_item(r, aid) for r in rows]}


def undo(actor: str = "UI") -> dict:
    """POST /api/holiday-effect/undo: the newest DONE run -> UNDONE (store.undo_latest). The only DONE run can be undone
    too: then no learning run is in use and every factor is 1.0 (active_run_id None). No DONE run ->
    HOLIDAY_UNDO_NOTHING (409, nothing changed)."""
    scope = hjob.check_source()
    conn = db.connect()
    try:
        try:
            return store.undo_latest(conn, scope, actor)
        except LookupError as e:
            raise AppError("HOLIDAY_UNDO_NOTHING", 409, detail=str(e)) from None
    finally:
        conn.close()


def approve(run_id: str | None = None, actor: str = "UI") -> dict:
    """POST /api/holiday-effect/approve (K5): a HELD run becomes DONE (applied from the next Excel file): the given one,
    else the newest HELD run of the scope. Refused (HOLIDAY_APPROVE_NOTHING 409, nothing changed) without a HELD run,
    for a run without any learned window, or for a run older than the DONE run in use (it would not be applied);
    HOLIDAY_APPROVE_REFUSED 409 when its gate failed on an item outside APPROVABLE (B-4) or is learned again later by
    itself (gate.recheck, 1420-1) or has a failed item time fixes (gate.recheck_items, 1420-1 DR2)."""
    scope = hjob.check_source()
    conn = db.connect()
    try:
        r = (db.one(conn, "SELECT run_id, status, started_at, rowid FROM holiday_learn_runs WHERE run_id=? AND scope_key=?",
                    (run_id, scope)) if run_id else
             db.one(conn, "SELECT run_id, status, started_at, rowid FROM holiday_learn_runs WHERE scope_key=? AND status=? "
                          "ORDER BY started_at DESC, rowid DESC LIMIT 1", (scope, store.STATUS_HELD)))
        if r is None or r["status"] != store.STATUS_HELD:
            raise AppError("HOLIDAY_APPROVE_NOTHING", 409, detail="no HELD run" if r is None else f"status {r['status']}")
        if not any(lt.window is not None for lt in store.read_learned(conn, r["run_id"])):
            raise AppError("HOLIDAY_APPROVE_NOTHING", 409, detail="the run has no learned window")
        cur = db.one(conn, "SELECT started_at, rowid FROM holiday_learn_runs WHERE scope_key=? AND status=? "
                           "ORDER BY started_at DESC, rowid DESC LIMIT 1", (scope, store.STATUS_DONE))
        if cur is not None and (cur["started_at"], cur["rowid"]) > (r["started_at"], r["rowid"]):
            raise AppError("HOLIDAY_APPROVE_NOTHING", 409, detail="a newer DONE run is in use")
        # B-4: only a run held for approval and / or a SOFT item (APPROVABLE) may be approved; a hard failure
        # (factors, data, frame, KIEM_CHUNG, rounding, gate error) or a run without a gate record is refused. B-5:
        # doi_lon_nhat_ngay only when it failed on its threshold (not when not checked / not computable)
        summ = store.run_summary(conn, r["run_id"])
        g = summ.get("gate") or {}
        kinds = {i.get("name"): i.get("kind") for i in g.get("items") or [] if isinstance(i, dict)}
        hard = hard_failures(g)
        if hard:
            raise AppError("HOLIDAY_APPROVE_REFUSED", 409, detail=f"failed gate items {hard}", failed=hard,
                           kinds={n: kinds.get(n) for n in hard if kinds.get(n)})
        # 1420-1 (data review): a run learned again later by itself (gate.recheck, e.g. tong_ngay_le KHONG KIEM DUOC
        # beside nen_on_dinh) is refused too: its total was never compared, so approving it would apply unchecked factors
        if g.get("recheck"):
            failed = sorted(set(g.get("failed") or []))
            raise AppError("HOLIDAY_APPROVE_REFUSED", 409, detail=f"failed gate items {failed}: learned again later "
                           "(recheck)", failed=failed, kinds={n: kinds.get(n) for n in failed if kinds.get(n)})
        # 1420-1 (data review DR2): a failed item time fixes beside another approvable failure (recheck False, e.g.
        # tong_ngay_le KHONG KIEM DUOC + doi_lon_nhat_ngay on its threshold): never compared, so refused as well (a
        # record stored before has no recheck_items: only gate.recheck counts, as before)
        later = sorted(set(g.get("recheck_items") or []))
        if later:
            raise AppError("HOLIDAY_APPROVE_REFUSED", 409, detail=f"failed gate items {later}: not compared yet, judged "
                           "again at a later learning (recheck_items)", failed=later,
                           kinds={n: kinds.get(n) for n in later if kinds.get(n)})
        # B-6: the gate compared this run with the run in use AT THAT TIME (gate.prev_run_id); the run in use changed
        # since (e.g. the owner undid it): the comparison no longer holds -> refused, learned again
        if "prev_run_id" in g:
            now_in_use = store.latest_run(conn, scope)
            now_id = now_in_use["run_id"] if now_in_use else None
            if g.get("prev_run_id") != now_id:
                raise AppError("HOLIDAY_APPROVE_STALE", 409,
                               detail=f"gate compared with {g.get('prev_run_id')}, run in use now {now_id}",
                               compared_with=g.get("prev_run_id"), in_use=now_id)
        # B-5: which types' own ceiling the approval applies (summary_json["approve"]["ceiling_types"])
        own = sorted(ceiling.applied_types(summ.get("ceiling")))
        # 1420-1: what the owner approved: the soft items failed at that time and the base check numbers read
        nen = next((i.get("nen") for i in g.get("items") or [] if isinstance(i, dict) and i.get("name") == BASE_ITEM),
                   None)
        if not store.set_status(conn, r["run_id"], store.STATUS_DONE,
                                approve={"at": now_iso(), "by": actor, "ceiling_types": own,
                                         "items": sorted(set(g.get("failed") or [])), "nen": nen or []}):
            raise AppError("HOLIDAY_APPROVE_NOTHING", 409, detail="status changed meanwhile")
        return {"approved_run_id": r["run_id"], "active_run_id": r["run_id"]}
    finally:
        conn.close()


def status_info(conn, today: date, scope: str | None) -> dict:
    """The auto part of GET /api/holiday-effect/status: switch, upcoming periods (learned or x1.0), held run warning,
    ceiling in use."""
    st = settings(conn)
    if st is None:
        return {"enabled": False}
    sc = scope or store.DEFAULT_SCOPE
    d = due(conn, today, st, sc)
    active = store.latest_run(conn, sc)
    act_types = {}
    if active:
        act_types = {m["holiday_type"]: m.get("window") for m in store.run_summary(conn, active["run_id"]).get("types", [])}
    base, per = ceiling.effective(store.run_summary(conn, active["run_id"]).get("ceiling") if active else None, st)
    due_types = {x["holiday_type"]: x["reasons"] for x in d["due"]}
    up = []
    for u in d["upcoming"]:
        t = u["holiday_type"]
        learned = act_types.get(t) is not None
        up.append({**u, "learned": learned, "due_reasons": due_types.get(t, []),
                   "no_learned_data": not learned, "factor_note": None if learned else "x1.0"})
    newest = db.one(conn, "SELECT run_id, status, summary_json FROM holiday_learn_runs WHERE scope_key=? AND status IN "
                          "(?, ?) ORDER BY started_at DESC, rowid DESC LIMIT 1", (sc, store.STATUS_DONE,
                                                                                    store.STATUS_HELD))
    held = None
    if newest and newest["status"] == store.STATUS_HELD:
        g = (json.loads(newest["summary_json"] or "{}").get("gate") or {})
        held = {"run_id": newest["run_id"], **{k: v for k, v in _gate_view(g).items() if k != "ok"},
                "awaiting_approval": awaiting_approval(g)}      # A2: recomputed, not the stored flag
    # A2: the run in use was applied by its gate itself (no approval): when, and the ceiling in use old -> new
    applied = None
    if active:
        ag = store.run_summary(conn, active["run_id"]).get("gate") or {}
        if ag.get("auto_applied"):
            applied = {"run_id": active["run_id"], "at": ag.get("at"), "ceiling_change": ag.get("ceiling_change"),
                       "ceiling_changed_types": ag.get("ceiling_changed_types")}
    relearn = {}
    if active:                          # (a) a type of the run in use whose anchor days changed: applied as x1.0
        relearn = adjust.frame_mismatch([SimpleNamespace(holiday_type=m["holiday_type"],
                                                         diagnostics=m.get("diagnostics") or {})
                                         for m in store.run_summary(conn, active["run_id"]).get("types", [])],
                                        adjust.read_calendar(conn))
    return {"enabled": bool(st.auto_learn_enabled), "days_before": st.auto_learn_days_before,
            "relearn_types": dict(sorted(relearn.items())), "relearn_warning": bool(relearn),
            # A2: only a held run the owner may approve (threshold reached / after an undo); no longer every held run
            # while nothing is in use (the first learning is applied by itself)
            "awaiting_approval": bool(held and held["awaiting_approval"]), "auto_applied_run": applied,
            "check_time": CHECK_TIME, "max_total_change_pct": st.auto_learn_max_total_change_pct,
            "max_day_change_pct": st.auto_learn_max_day_change_pct,
            "upcoming": up, "held_warning": held is not None, "held_run": held,
            "ceiling_mode": st.max_increase_mode, "ceiling_in_use": {"default": base, "by_type": per}}
