"""1.4.16 lot I: how well the stored spike flags cover the model's data window (READ ONLY: nothing here writes, starts a job
or calls BigQuery).

GET /api/spike-coverage
  Why: a SPIKE_LINES step that took 2 min 42 s on the technician's server was a sign that the historical flags were
  missing (the step then only recomputed the last days). This card shows the numbers and warns before the model trains on
  an incomplete flag history. Counts and dates only: no row value, no customer id, no order code.

  Not a BIGQUERY scope (DEMO, MANUAL_IMPORT) or no scope configured: {"applicable": false, "status": "NOT_APPLICABLE", ...}.
  Otherwise status OK / WARN with `warnings` (code, severity, message vi / en, todo vi / en, params) and the facts:
    window    data_policy.window_start_date .. yesterday (Vietnam), the model-input window (data.demand.data_window; the
              CONFIGURED start: the OPEN_HOURS_COVERAGE start rule is not applied here because it needs a full scan of
              demand_daily, the rule is only reported)
    cache     so_lines_cache: first / last order_date, span in days, number of days cached, days cached inside the flagged
              range, number of SKU x kho (fc_code, sku_code) with cached lines and `truncated` (true: more than MAX_FC
              fc_code, the number covers the first MAX_FC only: sku_pct is then null and LOW_SKU_COVERAGE not judged)
    flags     spike_flag_lines of the logic / history the model reads (spike.LOGIC, spike.HISTORY_DAYS, as
              spike.read_flags): first / last d, number of distinct days with flags, SKU x kho with flags, rows,
              MAX(computed_for), age of the newest flags in days (today - newest computed_for)
    marker    sync_state spike_flags_full:<scope> (computed_for, first_day, last_computed_for) and flags_state (lot S)
    coverage  first_day .. last_day of the flagged range, window_pct, expected_pct, cache_pct, sku_pct

Reasoning (the base of every percentage): flags exist ONLY for flagged lines (n_signals_raw >= 1), so a day without any flag
row is normal and the number of days with rows says nothing about coverage. What the full run guarantees is a RANGE: the
run of day D reads the cache [D-210, D-1] and writes the flags of every cached line of [first_day, D-1], then the marker
{computed_for: D, first_day, last_computed_for: D}; each later night recomputes the last 30 days and moves
last_computed_for. So the flagged range is [marker.first_day, marker.last_computed_for - 1]; without a marker the only
evidence left is [MIN(d), MAX(d)] of the stored flags (reported as first_source FLAGS_MIN_D). Hence:
  window_pct    share of the window days inside the flagged range. By design below 100 % while the window (from
                2026-01-01) is longer than the 210-day cache: informational, never a warning on its own.
  expected_pct  the same share against [expected_first, window end], expected_first = max(window start,
                marker.computed_for - 210): the range the design can reach. 100 % after a full run and a normal night.
  cache_pct     share of the DAYS that have cached lines which lie inside the flagged range.
  sku_pct       SKU x kho with at least one flag / SKU x kho with cached lines (only some SKU x kho ever have a flag).

Warnings (STARTING POINTS, the constants below are not tuned on data; change them here, with a test):
  NO_MARKER        critical  no marker: the first full flag run of the scope has not finished (the next run would be a full
                             run; the manual button refuses until then, see spike_run_routes FULL_RUN_DONE)
  NO_FLAGS         critical  no stored flag row for the scope
  PARTIAL          critical  flags_state partial: MAX(computed_for) after the marker's last day (flags left by an interrupted
                             1.4.15 or older run; the next successful run recomputes those days)
  STALE            warning   newest flags older than STALE_DAYS days (the pipeline itself still cleans up to 7 days back)
  SHORT_HISTORY    warning   marker first_day later than expected_first by more than SHORT_TOLERANCE_DAYS, OR the cache span
                             shorter than CACHE_MIN_FRACTION of the designed span (min(210, window days)), or an empty cache
  LOW_SKU_COVERAGE warning   fewer SKU x kho with flags than LOW_SKU_FRACTION of the SKU x kho with cached lines (only
                             judged with at least LOW_SKU_MIN_SERIES cached SKU x kho, at least one flag row and a count
                             that is not truncated)
Every warning carries what to do in plain Vietnamese / English. None mentions the full-history mode.

Cost (one request): the flags of ONE scope are read twice (one aggregate pass + one GROUP BY of ~200k rows through the
primary key range, tens of ms); the cache (~5M rows) is NEVER scanned: MIN / MAX of order_date use the primary key, the
days list and the SKU x kho count are "loose index scans" (one index seek per distinct day / per SKU x kho through
idx_slc_series), about 210 + number of SKU x kho seeks. Everything runs in ONE read snapshot on a query_only connection."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from fastapi import APIRouter

from .. import db, spike_lines
from .. import settings_service as ss
from ..data.demand import data_window, resolve_scope
from ..messages import AppError
from ..timeutil import today_vn

log = logging.getLogger("df.api")
router = APIRouter(prefix="/api")

# starting points (not tuned on data)
STALE_DAYS = 2                  # newest flags older than this many days (today - newest computed_for) -> STALE
SHORT_TOLERANCE_DAYS = 7        # marker first_day later than the design's first day by more than this -> SHORT_HISTORY
CACHE_MIN_FRACTION = 0.8        # cache span shorter than this share of min(CACHE_DAYS, window days) -> SHORT_HISTORY
LOW_SKU_FRACTION = 0.05         # SKU x kho with flags / SKU x kho with cached lines below this -> LOW_SKU_COVERAGE
LOW_SKU_MIN_SERIES = 100        # ... judged only with at least this many cached SKU x kho (small scopes are noise)
MAX_FC = 1000                   # safety cap of the loose scan over fc_code

_DAYS_SQL = ("WITH RECURSIVE t(d) AS (SELECT MIN(order_date) FROM so_lines_cache WHERE scope_key=:k UNION ALL "
             "SELECT (SELECT MIN(order_date) FROM so_lines_cache WHERE scope_key=:k AND order_date > t.d) FROM t "
             "WHERE t.d IS NOT NULL) SELECT d FROM t WHERE d IS NOT NULL")
_SKU_SQL = ("WITH RECURSIVE t(s) AS (SELECT MIN(sku_code) FROM so_lines_cache WHERE scope_key=:k AND fc_code=:f UNION ALL "
            "SELECT (SELECT MIN(sku_code) FROM so_lines_cache WHERE scope_key=:k AND fc_code=:f AND sku_code > t.s) "
            "FROM t WHERE t.s IS NOT NULL) SELECT COUNT(s) FROM t")


def _d(v) -> date | None:
    """A YYYY-MM-DD... text as a date; None when empty or not a date (a damaged marker never gives a 500)."""
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _ov(a0: date | None, a1: date | None, b0: date | None, b1: date | None) -> int:
    """Number of calendar days in both [a0, a1] and [b0, b1] (0 when a bound is missing or the ranges do not meet)."""
    if None in (a0, a1, b0, b1):
        return 0
    lo, hi = max(a0, b0), min(a1, b1)
    return max(0, (hi - lo).days + 1)


def _pct(num: float, den: float) -> float | None:
    return round(100.0 * num / den, 1) if den else None


def _text(code: str, vi: str, en: str) -> dict:
    return {"code": code, "vi": vi, "en": en}


def _warn(code: str, severity: str, vi: str, en: str, todo_vi: str, todo_en: str, **params) -> dict:
    return {"code": code, "severity": severity, "message": _text(f"SPIKE_COVERAGE_{code}", vi, en),
            "todo": {"vi": todo_vi, "en": todo_en}, "params": params}


def _cache_series(c, sk: str) -> tuple[int, bool]:
    """(number of SKU x kho (fc_code, sku_code) with cached lines, truncated): a loose index scan per fc_code, never a
    table scan. truncated = more than MAX_FC fc_code: the number counts the first MAX_FC only (a lower bound)."""
    total, fc, n = 0, c.execute("SELECT MIN(fc_code) FROM so_lines_cache WHERE scope_key=?", (sk,)).fetchone()[0], 0
    while fc is not None and n < MAX_FC:
        total += c.execute(_SKU_SQL, {"k": sk, "f": fc}).fetchone()[0]
        fc = c.execute("SELECT MIN(fc_code) FROM so_lines_cache WHERE scope_key=? AND fc_code>?", (sk, fc)).fetchone()[0]
        n += 1
    return total, fc is not None


def _facts(c, sk: str, today: date) -> dict:
    """Every number of the answer, read in one snapshot. No decision here (see _warnings). The flag counts are those of
    the flags the model reads (spike.read_flags: logic spike.LOGIC, spike.HISTORY_DAYS); the partial state keeps every
    logic / history, as spike_lines.flags_state."""
    from ..ml.sel2 import spike
    c.execute("PRAGMA query_only=ON")
    c.execute("BEGIN")
    try:
        win = data_window(c, today=today)
        try:
            mark = spike_lines.full_done(c, sk)
            mark_ok = mark is None or isinstance(mark, dict)
            st = spike_lines.flags_state(c, sk) if mark_ok else None    # inside our transaction: no BEGIN of its own
        except (ValueError, TypeError):
            mark, mark_ok, st = None, False, None
        if not mark_ok:         # damaged marker: reported as no marker (with its reason), never a 500
            mark = None
            st = {"state": "NO_MARKER", "marker_last": None, "partial": False, "max_computed_for": c.execute(
                "SELECT MAX(computed_for) FROM spike_flag_lines WHERE scope_key=?", (sk,)).fetchone()[0]}
        lh = (sk, spike.LOGIC, spike.HISTORY_DAYS)
        fr = c.execute("SELECT MIN(d), MAX(d), COUNT(DISTINCT d), COUNT(*), MAX(computed_for) FROM spike_flag_lines "
                       "WHERE scope_key=? AND logic=? AND history_days=?", lh).fetchone()
        f_series = c.execute("SELECT COUNT(*) FROM (SELECT 1 FROM spike_flag_lines WHERE scope_key=? AND logic=? AND "
                             "history_days=? GROUP BY fc_code, sku_code)", lh).fetchone()[0]
        cache_days = [r[0][:10] for r in c.execute(_DAYS_SQL, {"k": sk}).fetchall()]
        c_series, c_trunc = _cache_series(c, sk) if cache_days else (0, False)
    finally:
        c.execute("COMMIT")
    return {"win": win, "mark": mark, "mark_ok": mark_ok, "state": st, "flags": fr, "f_series": f_series,
            "cache_days": cache_days, "c_series": c_series, "c_truncated": c_trunc}


def _build(sk: str, label: str, today: date, f: dict) -> dict:
    win, mark, st, fr = f["win"], f["mark"], f["state"], f["flags"]
    ws, we = _d(win["start"]), _d(win["end"])
    w_days = ((we - ws).days + 1) if ws and we and we >= ws else 0
    first_d, last_d, days_flags, rows, max_cf = _d(fr[0]), _d(fr[1]), int(fr[2] or 0), int(fr[3] or 0), _d(fr[4])
    cdays = [date.fromisoformat(x) for x in f["cache_days"]]
    c_first, c_last = (cdays[0], cdays[-1]) if cdays else (None, None)
    c_span = ((c_last - c_first).days + 1) if cdays else 0

    # the flagged range (see the module docstring)
    m_first, m_cf = _d((mark or {}).get("first_day")), _d((mark or {}).get("computed_for"))
    m_last = _d((mark or {}).get("last_computed_for")) or m_cf
    if mark is not None and m_first:
        cov_first, first_source = m_first, "MARKER"
    elif first_d:
        cov_first, first_source = first_d, "FLAGS_MIN_D"
    else:
        cov_first, first_source = None, None
    cov_last = (m_last - timedelta(days=1)) if m_last else last_d
    expected_first = max(ws, m_cf - timedelta(days=spike_lines.CACHE_DAYS)) if ws and m_cf else ws
    newest = max([x for x in (m_last, max_cf) if x], default=None)
    age = (today - newest).days if newest else None
    in_range = sum(1 for x in cdays if cov_first and cov_last and cov_first <= x <= cov_last)
    trunc = bool(f.get("c_truncated"))              # cached SKU x kho counted over the first MAX_FC fc_code only
    sku_pct = None if trunc else _pct(f["f_series"], f["c_series"])
    has_range = bool(cov_first and cov_last)       # no flagged range known: no percentage (never a made-up 0 %)
    cov = {"first_day": str(cov_first) if cov_first else None, "last_day": str(cov_last) if cov_last else None,
           "first_source": first_source, "expected_first": str(expected_first) if expected_first else None,
           "window_pct": _pct(_ov(cov_first, cov_last, ws, we), w_days) if has_range else None,
           "expected_pct": _pct(_ov(cov_first, cov_last, expected_first, we),
                                ((we - expected_first).days + 1) if expected_first and we and we >= expected_first else 0)
           if has_range else None,
           "cache_pct": _pct(in_range, len(cdays)) if has_range else None, "sku_pct": sku_pct}

    warnings: list[dict] = []
    if mark is None:
        warnings.append(_warn(
            "NO_MARKER", "critical",
            "Chưa có lần đánh dấu đơn đột biến đủ toàn lịch sử cho nguồn dữ liệu này" + ("" if f["mark_ok"] else " (bản ghi dấu bị hỏng, không đọc được)") + ".",
            "No full-history spike flag run is recorded for this data source" + ("" if f["mark_ok"] else " (the marker record is damaged and cannot be read)") + ".",
            "Báo kỹ thuật chạy lần đánh dấu đầu tiên. Nút \"Đánh dấu đơn đột biến (SPIKE_LINES)\" ở trang này chưa dùng được khi chưa có lần đầu, và chỉ tính lại vài ngày gần nhất.",
            "Ask the technician to run the first flag run. The \"Spike-order flags (SPIKE_LINES)\" button on this page is not usable before that first run, and it only recomputes the latest days.",
            marker_readable=f["mark_ok"]))
    if rows == 0:
        warnings.append(_warn(
            "NO_FLAGS", "critical",
            "Chưa có dòng cờ đột biến nào được lưu cho nguồn dữ liệu này: mô hình không loại được đơn đột biến.",
            "No spike flag row is stored for this data source: the model cannot remove spike orders.",
            "Báo kỹ thuật kiểm tra bước SPIKE_LINES và chạy lần đánh dấu đầu tiên.",
            "Ask the technician to check the SPIKE_LINES step and run the first flag run."))
    if st.get("partial"):
        warnings.append(_warn(
            "PARTIAL", "critical",
            f"Cờ đột biến bị ghi dở (ngày cờ mới nhất {st.get('max_computed_for')} muộn hơn ngày cuối của lần đánh dấu {st.get('marker_last')}): "
            "có thể do một lần chạy cũ bị dừng giữa chừng.",
            f"Spike flags were written partly (newest flag day {st.get('max_computed_for')} is later than the last marked day {st.get('marker_last')}): "
            "an older run was probably interrupted.",
            "Chạy SPIKE_LINES bằng nút \"Đánh dấu đơn đột biến (SPIKE_LINES)\" ở trang này hoặc chờ đêm nay; lần chạy thành công sẽ tính lại các ngày bị ghi dở.",
            "Run SPIKE_LINES with the \"Spike-order flags (SPIKE_LINES)\" button on this page or wait for tonight; a successful run recomputes the partly written days.",
            marker_last=st.get("marker_last"), max_computed_for=st.get("max_computed_for")))
    if age is not None and age > STALE_DAYS:
        warnings.append(_warn(
            "STALE", "warning",
            f"Cờ đột biến mới nhất đã cũ {age} ngày (ngưỡng {STALE_DAYS} ngày): các đêm gần đây bước SPIKE_LINES không chạy hoặc không xong.",
            f"The newest spike flags are {age} days old (limit {STALE_DAYS} days): the SPIKE_LINES step did not run or finish in the latest nights.",
            "Chạy SPIKE_LINES bằng nút \"Đánh dấu đơn đột biến (SPIKE_LINES)\" ở trang này (chỉ chạy cho hôm nay), hoặc báo kỹ thuật xem vì sao các đêm trước không chạy (thẻ \"Việc nặng\" và danh sách việc).",
            "Run SPIKE_LINES with the \"Spike-order flags (SPIKE_LINES)\" button on this page (today only), or ask the technician why the previous nights did not run (card \"Heavy work\" and the job list).",
            age_days=age, limit_days=STALE_DAYS))
    short = []
    if m_first and expected_first and (m_first - expected_first).days > SHORT_TOLERANCE_DAYS:
        short.append({"what": "FLAGS_START", "first_day": str(m_first), "expected_first": str(expected_first),
                      "late_days": (m_first - expected_first).days})
    designed = min(spike_lines.CACHE_DAYS, w_days) if w_days else spike_lines.CACHE_DAYS
    if c_span < CACHE_MIN_FRACTION * designed:
        short.append({"what": "CACHE_SPAN", "span_days": c_span, "designed_days": designed})
    if short:
        parts_vi = [f"cờ chỉ bắt đầu từ {s['first_day']} (thiết kế: từ {s['expected_first']})" if s["what"] == "FLAGS_START"
                    else (f"bộ nhớ đệm dòng đơn chỉ dài {s['span_days']} ngày (thiết kế: {s['designed_days']} ngày)" if s["span_days"]
                          else "bộ nhớ đệm dòng đơn đang trống") for s in short]
        parts_en = [f"flags start only on {s['first_day']} (design: {s['expected_first']})" if s["what"] == "FLAGS_START"
                    else (f"the SO-line cache spans only {s['span_days']} days (design: {s['designed_days']} days)" if s["span_days"]
                          else "the SO-line cache is empty") for s in short]
        warnings.append(_warn(
            "SHORT_HISTORY", "warning",
            "Lịch sử đánh dấu ngắn hơn thiết kế: " + "; ".join(parts_vi) + ".",
            "The flag history is shorter than designed: " + "; ".join(parts_en) + ".",
            "Báo kỹ thuật kiểm tra. Nút chạy tay chỉ tính lại khoảng 30 ngày gần nhất nên không bù được phần lịch sử còn thiếu.",
            "Ask the technician to check. The manual button only recomputes the latest ~30 days, so it cannot make up the missing history.",
            short=short))
    if (not trunc and rows > 0 and f["c_series"] >= LOW_SKU_MIN_SERIES
            and f["f_series"] < LOW_SKU_FRACTION * f["c_series"]):
        warnings.append(_warn(
            "LOW_SKU_COVERAGE", "warning",
            f"Quá ít SKU x kho có cờ đột biến: {f['f_series']} trên {f['c_series']} SKU x kho có dòng đơn ({sku_pct}%, ngưỡng {LOW_SKU_FRACTION * 100:g}%).",
            f"Very few SKU x warehouse have spike flags: {f['f_series']} of {f['c_series']} with cached order lines ({sku_pct}%, limit {LOW_SKU_FRACTION * 100:g}%).",
            "Báo kỹ thuật kiểm tra xem lần đánh dấu đầu tiên có chạy đủ không.",
            "Ask the technician to check that the first flag run was complete.",
            flagged=f["f_series"], cached=f["c_series"], limit_pct=LOW_SKU_FRACTION * 100))

    return {"applicable": True, "status": "WARN" if warnings else "OK", "today": str(today),
            "scope": {"scope_key": sk, "label": label},
            "window": {"start": win["start"], "end": win["end"], "days": w_days,
                       "training_start_rule": win.get("start_rule")},
            "cache": {"first": str(c_first) if c_first else None, "last": str(c_last) if c_last else None, "span_days": c_span,
                      "days_cached": len(cdays), "days_in_flag_range": in_range, "series": f["c_series"],
                      "truncated": trunc, "designed_days": spike_lines.CACHE_DAYS},
            "flags": {"first_day": str(first_d) if first_d else None, "last_day": str(last_d) if last_d else None,
                      "days_with_flags": days_flags, "series": f["f_series"], "rows": rows,
                      "max_computed_for": str(max_cf) if max_cf else None, "age_days": age},
            "marker": {"present": mark is not None, "readable": f["mark_ok"], "computed_for": (mark or {}).get("computed_for"),
                       "first_day": (mark or {}).get("first_day"), "last_computed_for": (mark or {}).get("last_computed_for")},
            "flags_state": {"state": st.get("state"), "partial": bool(st.get("partial")), "marker_last": st.get("marker_last"),
                            "max_computed_for": st.get("max_computed_for")},
            "coverage": cov,
            "thresholds": {"stale_days": STALE_DAYS, "short_tolerance_days": SHORT_TOLERANCE_DAYS,
                           "cache_min_fraction": CACHE_MIN_FRACTION, "low_sku_fraction": LOW_SKU_FRACTION,
                           "low_sku_min_series": LOW_SKU_MIN_SERIES},
            "warnings": warnings}


def _not_applicable(today: date, reason: str, source: str | None, vi: str, en: str) -> dict:
    return {"applicable": False, "status": "NOT_APPLICABLE", "today": str(today), "reason": reason, "source": source,
            "message": _text(f"SPIKE_COVERAGE_{reason}", vi, en), "warnings": []}


@router.get("/spike-coverage")
def spike_coverage():
    """Read only: coverage of the stored spike flags against the model's data window (see the module docstring)."""
    today = today_vn()
    with db.read() as c:
        source = ss.get("general", c).active_source
        if source != "BIGQUERY":
            return _not_applicable(today, "NOT_BIGQUERY", source,
                                   "Chỉ áp dụng cho nguồn BigQuery: nguồn đang dùng không có bước đánh dấu đơn đột biến.",
                                   "Applies to the BigQuery source only: the active source has no spike flag step.")
        try:
            scope = resolve_scope(c)
        except AppError as e:
            return _not_applicable(today, "NO_SCOPE", source,
                                   "Chưa cấu hình bảng nguồn BigQuery nên chưa có gì để kiểm.",
                                   "The BigQuery source table is not configured, so there is nothing to check.") | {"detail": e.code}
        return _build(scope["scope_key"], scope["label"], today, _facts(c, scope["scope_key"], today))
