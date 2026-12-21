"""Holiday effect: the PARALLEL workbook "ban co he so le" built from an official daily Excel (never the official file).

Reads the official file read-only and streamed (openpyxl read_only, one DU_BAO_<fc> sheet at a time, blocks of
BLOCK_ROWS rows: the file is never loaded whole) and writes a NEW file with xlsx_stream:
  DU_BAO_<fc>       every column and value of the official sheet unchanged (forecast_used included) + EXTRA_COLUMNS:
                    he_so_le, forecast_used_le, chenh_le (= forecast_used_le - forecast_used), k (day relative to the
                    holiday), trong_khung (0 / 1), loai_le, ly_do_le (ap / ngoai_khung / khong_ap / he_so_loi:
                    a factor that is not a finite number >= 0 keeps the official forecast_used, counted factor_bad).
                    A factor is applied (learn.apply_factors) only to a row of the model: forecast_source LIGHTGBM,
                    fallback_reason empty or DUNG_SO_LAN_CHAY_TRUOC, raw_value a number; forecast_used_le = raw_value x
                    he_so_le rounded like forecast_used (below 0.2 -> 0, else rounded up, 6 decimals first). Every other
                    row (NGOAI_PHAM_VI_GAN_0, AVG_DEMAND, STALE, KHONG_CO_SO*, ...) and every row outside a holiday
                    window: he_so_le 1, forecast_used_le = the official forecast_used AS WRITTEN.
                    A day inside the windows of two holiday types takes the nearer holiday (distance to its days, then
                    |k|; the rule apply_factors uses for two rows of one type); such rows are counted (KIEM_CHUNG).
  TONG_HOP_NGAY     per target_date x kho: rows, sum of forecast_used / forecast_used_le, difference, rows changed.
  GIAI_THICH_HE_SO  the factors per holiday type x level (ALL / FC / ABC / FC_ABC) x k, the SKU x FC using their own
                    multiplier / the group level, and a short Vietnamese note (base, window, limits).
  KIEM_CHUNG        automatic checks (DAT / KHONG_DAT): row counts, changes only inside a window, outside-scope rows
                    still 0, rows not applied unchanged, official rounding reproduced.
  then the other official sheets (GIAI_THICH, TOM_TAT, CONFIG, ...) copied unchanged.
Nothing here touches the official export folder, the database or a forecast number of the app."""
from __future__ import annotations

import math
import os
import time
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import learn as hl
from . import store
from ..ml.sel2.xlsx_stream import Sheet, write_xlsx

# = sel2.export (copied, not imported: export pulls the DB layer and settings into a script; a test asserts equality)
OFFICIAL_COLUMNS20 = ("sku_code", "ten_san_pham", "seller_code", "product_code", "fc_code", "nhom", "forecast_date",
                      "target_date", "horizon", "lightgbm_forecast", "avg_demand", "forecast_source", "forecast_used",
                      "fallback_reason", "model_used", "raw_value", "model_version", "data_cutoff_date", "is_stale",
                      "flags", "cach_tinh")
SHEET_PREFIX, SHEET_SUMMARY = "DU_BAO_", "TOM_TAT"
LIGHTGBM = "LIGHTGBM"
REASON_PREVIOUS, REASON_OUT_ZERO = "DUNG_SO_LAN_CHAY_TRUOC", "NGOAI_PHAM_VI_GAN_0"
USED_THRESHOLD = 0.2

REQUIRED = ("sku_code", "fc_code", "target_date", "forecast_source", "forecast_used", "fallback_reason", "raw_value")
EXTRA_COLUMNS = ("he_so_le", "forecast_used_le", "chenh_le", "k", "trong_khung", "loai_le", "ly_do_le")
AP, NGOAI_KHUNG, KHONG_AP = "ap", "ngoai_khung", "khong_ap"
HE_SO_LOI = "he_so_loi"       # the factor (or raw_value x factor) is not a finite number >= 0: official forecast_used kept
SHEET_DAY, SHEET_EXPLAIN, SHEET_CHECK = "TONG_HOP_NGAY", "GIAI_THICH_HE_SO", "KIEM_CHUNG"
DAY_COLUMNS = ("target_date", "fc_code", "so_dong", "tong_forecast_used", "tong_forecast_used_le", "chenh_le",
               "so_dong_doi", "trong_khung")
EXPLAIN_COLUMNS = ("loai_le", "muc", "kho", "abc", "k", "ngay", "trong_khung", "he_so_do", "he_so_ap", "do_tin_cay",
                   "so_series", "so_sku_dung_rieng", "so_sku_dung_nhom")
CHECK_COLUMNS = ("kiem_tra", "ket_qua", "chi_tiet")
DAT, KHONG_DAT, THONG_TIN = "DAT", "KHONG_DAT", "THONG_TIN"
BLOCK_ROWS = 50_000                       # rows per factor block (the RAM ceiling asked: <= ~300k rows at a time)


def file_name(d) -> str:
    return f"du_bao_le_{_as_date(d):%Y%m%d}_co_he_so_le.xlsx"


def _roundup(x) -> int:
    """= sel2.export._roundup (the forecast_used rule; a test asserts both give the same result)."""
    x = round(float(x), 6)
    return 0 if x < USED_THRESHOLD else math.ceil(x)


def _num(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _as_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, np.datetime64):
        return pd.Timestamp(v).date()
    if isinstance(v, str) and v.strip():
        try:
            return date.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return None


def _cell(v):
    """A value read back for writing: a datetime at midnight -> date (the official cells are days, date style)."""
    if isinstance(v, datetime) and v.tzinfo is None and (v.hour, v.minute, v.second, v.microsecond) == (0, 0, 0, 0):
        return v.date()
    return v


def _n_rows(ws) -> int:
    """Data rows of a read-only sheet: the dimension when written, else counted."""
    if ws.max_row is not None:
        return max(int(ws.max_row) - 1, 0)
    return sum(1 for _ in ws.iter_rows(min_row=2, values_only=True))


def _header(ws, strip: bool = True) -> list:
    """First row; strip: without its trailing empty cells, else padded to the sheet width (the header of a copied
    sheet can be a single note over a wider table, as GIAI_THICH)."""
    for row in ws.iter_rows(min_row=1, max_row=1, values_only=True):
        h = list(row)
        if strip:
            while h and h[-1] is None:
                h.pop()
        elif ws.max_column is not None and len(h) < ws.max_column:
            h += [None] * (ws.max_column - len(h))
        return h
    return []


def _row(values, width: int, where: str) -> list:
    r = [_cell(v) for v in values[:width]]
    if len(r) < width:
        r += [None] * (width - len(r))
    if any(v is not None for v in values[width:]):
        raise ValueError(f"{where}: a value beyond the header columns")
    return r


def _copied_sheet(nm: str, ws) -> Sheet:
    """A copied non-model sheet (CONFIG, GIAI_THICH...): small; its width is the widest row (a read-only sheet's
    max_column is not reliable and a header can be a single note over a wider table)."""
    rows_all = []
    ws.reset_dimensions()          # read-only sheets cut rows at the dimension tag, which can be wrong
    for v in ws.iter_rows(values_only=True):
        v = list(v)
        while v and v[-1] is None:
            v.pop()
        rows_all.append(v)
        if len(rows_all) > 100_000:
            raise ValueError(f"{nm}: not a small sheet (> 100000 rows), cannot be copied")
    width = max((len(v) for v in rows_all), default=0)
    first = rows_all[0] if rows_all else []
    hdr = first + [None] * (width - len(first))
    body = rows_all[1:]
    return Sheet(nm, hdr, (_row(v, width, nm) for v in body), len(body), freeze_header=True,
                 autofilter=any(x is not None for x in hdr))


class _Run:
    """State of one workbook build: factors per block, counters for TONG_HOP_NGAY / KIEM_CHUNG."""

    def __init__(self, learned: list, cal: list, today: date, block_rows: int, progress):
        self.learned, self.cal, self.today, self.block_rows, self.progress = learned, cal, today, block_rows, progress
        self.length = {(t, str(s)): n for t, s, n in cal}
        self.day: dict = {}                       # (target_date, fc) -> [rows, used, used_le, changed, in_window]
        self.rows_by_sheet: dict = {}
        self.c = {k: 0 for k in ("rows", "in_window", "applied", "changed", "changed_outside", "outside_not_equal",
                                 "out_scope_not_zero", "out_scope_rows", "not_applied_changed", "round_mismatch",
                                 "eligible", "factor_bad", "used_not_number", "overlap", "no_target_date")}
        self.sum_used = 0.0
        self.sum_le = 0.0

    # --- factors of a block
    def _factors(self, td: list, fc: list, sku: list, raw: list):
        """(k, in_window, he, type index) arrays of the block (he only meaningful for eligible rows)."""
        n = len(td)
        k = np.full(n, np.nan)
        he = np.ones(n)
        typ = np.full(n, -1)
        best = np.full(n, np.inf)
        hits = np.zeros(n, dtype=np.int64)
        has = np.array([d is not None for d in td])
        if not self.learned or not has.any():
            return k, np.zeros(n, dtype=bool), he, typ, hits
        idx = np.nonzero(has)[0]
        targets = pd.DataFrame({"target_date": pd.to_datetime([td[i] for i in idx]),
                                "fc_code": np.array([fc[i] for i in idx], dtype=object),
                                "sku_code": np.array([sku[i] for i in idx], dtype=object),
                                "raw_value": np.array([np.nan if raw[i] is None else raw[i] for i in idx],
                                                      dtype=np.float64)})
        tdd = targets["target_date"].to_numpy(dtype="datetime64[D]")
        for j, lt in enumerate(self.learned):
            res = hl.apply_factors(lt, targets, self.cal, self.today)
            inw = res["in_window"].to_numpy(dtype=bool)
            if not inw.any():
                continue
            kj = res["k"].to_numpy(dtype=np.float64, na_value=np.nan)
            hj = res["he_so_le"].to_numpy(dtype=np.float64)
            sel = np.nonzero(inw)[0]
            starts = tdd[sel] - kj[sel].astype(np.int64).astype("timedelta64[D]")
            ln = np.array([self.length[(lt.holiday_type, str(s))] for s in starts], dtype=np.float64)
            kk = kj[sel]
            score = np.maximum(0, np.maximum(-kk, kk - (ln - 1))) + np.abs(kk) * 1e-6
            rows = idx[sel]
            hits[rows] += 1
            take = score < best[rows]
            r = rows[take]
            k[r], he[r], typ[r], best[r] = kk[take], hj[sel][take], j, score[take]
        return k, typ >= 0, he, typ, hits

    def block(self, buf: list, col: dict, sheet: str):
        i_td, i_fc, i_sku, i_raw = col["target_date"], col["fc_code"], col["sku_code"], col["raw_value"]
        i_src, i_used, i_reason = col["forecast_source"], col["forecast_used"], col["fallback_reason"]
        td = [_as_date(r[i_td]) for r in buf]
        raw = [_num(r[i_raw]) for r in buf]
        k, inw, he, typ, hits = self._factors(td, [r[i_fc] for r in buf], [r[i_sku] for r in buf], raw)
        c = self.c
        c["overlap"] += int((hits >= 2).sum())
        c["no_target_date"] += sum(1 for d in td if d is None)
        for n, r in enumerate(buf):
            used = r[i_used]
            used_n = _num(used)
            reason = r[i_reason]
            eligible = r[i_src] == LIGHTGBM and reason in (None, "", REASON_PREVIOUS) and raw[n] is not None
            in_w = bool(inw[n])
            if used_n is None:
                c["used_not_number"] += 1
            if eligible:
                c["eligible"] += 1
                if used_n is None or _roundup(raw[n]) != used_n:
                    c["round_mismatch"] += 1
            f = float(he[n]) if in_w and eligible else 1.0
            prod = raw[n] * f if in_w and eligible and math.isfinite(f) and f >= 0 else None
            if in_w and eligible and (prod is None or not math.isfinite(prod)):
                # never math.ceil on NaN / inf (the whole workbook would stop): this row keeps the official number
                c["factor_bad"] += 1
                f, le, why = 1.0, used, HE_SO_LOI
            elif in_w and eligible:
                le = _roundup(prod)
                why = AP
                c["applied"] += 1
            else:
                f, le, why = 1.0, used, (KHONG_AP if not eligible else NGOAI_KHUNG)
            le_n = _num(le)
            changed = le_n != used_n
            chenh = le_n - used_n if le_n is not None and used_n is not None else None
            if chenh is not None and float(chenh).is_integer():
                chenh = int(chenh)
            c["rows"] += 1
            c["in_window"] += in_w
            c["changed"] += changed
            if not in_w:
                c["changed_outside"] += changed
                c["outside_not_equal"] += le != used
            if reason == REASON_OUT_ZERO:
                c["out_scope_rows"] += 1
                c["out_scope_not_zero"] += le_n != 0
            if why != AP:
                c["not_applied_changed"] += le != used     # he_so_loi rows included: kept as written
            self.sum_used += used_n or 0.0
            self.sum_le += le_n or 0.0
            key = (td[n], r[i_fc])
            d = self.day.get(key)
            if d is None:
                d = self.day[key] = [0, 0.0, 0.0, 0, 0]
            d[0] += 1
            d[1] += used_n or 0.0
            d[2] += le_n or 0.0
            d[3] += changed
            d[4] = max(d[4], int(in_w))
            kv = int(k[n]) if in_w else None
            loai = self.learned[int(typ[n])].holiday_type if in_w else None
            yield r + [f, le, chenh, kv, int(in_w), loai, why]

    def sheet_rows(self, ws, header: list, sheet: str):
        col = {h: i for i, h in enumerate(header)}
        width = len(header)
        buf, done = [], 0
        for values in ws.iter_rows(min_row=2, values_only=True):
            buf.append(_row(values, width, sheet))
            if len(buf) >= self.block_rows:
                yield from self.block(buf, col, sheet)
                done += len(buf)
                buf = []
                if self.progress:
                    self.progress(f"{sheet}: {done} dong")
        if buf:
            yield from self.block(buf, col, sheet)
            done += len(buf)
        self.rows_by_sheet[sheet] = done
        if self.progress:
            self.progress(f"{sheet}: xong {done} dong")

    # --- summary sheets (built when written, after every DU_BAO_* sheet)
    def day_rows(self):
        for (d, fc), (n, u, le, ch, w) in sorted(self.day.items(), key=lambda x: (x[0][0] or date.min,
                                                                                 str(x[0][1]))):
            yield [d, fc, n, _int(u), _int(le), _int(le - u), ch, w]

    def per_day(self) -> list[dict]:
        agg: dict = {}
        for (d, _fc), (n, u, le, ch, w) in self.day.items():
            a = agg.setdefault(d, [0, 0.0, 0.0, 0, 0])
            a[0] += n
            a[1] += u
            a[2] += le
            a[3] += ch
            a[4] = max(a[4], w)
        return [{"target_date": d.isoformat() if d else None, "n_rows": a[0], "sum_forecast_used": _int(a[1]),
                 "sum_forecast_used_le": _int(a[2]), "chenh_le": _int(a[2] - a[1]), "n_changed": a[3],
                 "trong_khung": a[4]} for d, a in sorted(agg.items(), key=lambda x: x[0] or date.min)]


def _int(x):
    return int(x) if float(x).is_integer() else float(x)


# ------------------------------------------------------------------ GIAI_THICH_HE_SO
def _targets_of(lt: hl.LearnedType, cal: list, today: date) -> list:
    """Calendar starts of lt's type that apply_factors would use (after the data learned, window not over)."""
    if lt.window is None:
        return []
    td = np.datetime64(today, "D")
    return [(s, n) for t, s, n in sorted(cal, key=lambda x: x[1]) if t == lt.holiday_type
            and s > lt.last_data_day and s + hl._td(lt.window[1]) >= td]


def _sku_counts(lt: hl.LearnedType) -> dict:
    """{(level, fc, abc): (own, group)} SKU x FC counts of every group key."""
    sa = lt.sku_abc
    sm = lt.sku_multipliers
    own = set() if not len(sm) else {(str(f), str(s)) for f, s, o in zip(sm["fc_id"], sm["sku_id"], sm["own_level"])
                                     if bool(o)}
    keys = [(str(f), str(s), str(a)) for f, s, a in zip(sa["fc_id"], sa["sku_id"], sa["abc"])]
    out: dict = {}
    for f, s, a in keys:
        o = (f, s) in own
        for key in (("ALL", None, None), ("FC", f, None), ("ABC", None, a), ("FC_ABC", f, a)):
            x = out.setdefault(key, [0, 0])
            x[0 if o else 1] += 1
    return out


def explain_rows(learned: list, cal: list, today: date) -> list:
    rows = []
    for lt in learned:
        gf = lt.group_factors
        counts = _sku_counts(lt)
        starts = _targets_of(lt, cal, today)
        for r in gf.itertuples(index=False):
            fc = None if r.fc_id is None or (isinstance(r.fc_id, float) and math.isnan(r.fc_id)) else r.fc_id
            ab = None if r.abc is None or (isinstance(r.abc, float) and math.isnan(r.abc)) else r.abc
            own, grp = counts.get((r.level, fc, ab), (0, 0))
            days = ", ".join(str(s + hl._td(int(r.rel_day))) for s, _n in starts) or None
            rows.append([lt.holiday_type, r.level, fc, ab, int(r.rel_day), days, int(bool(r.in_window)),
                         float(r.factor), float(r.applied_factor), r.confidence, int(r.n_series), own, grp])
    rows += [[None] * len(EXPLAIN_COLUMNS)]
    for text in explain_notes(learned, cal, today):
        rows.append([text] + [None] * (len(EXPLAIN_COLUMNS) - 1))
    return rows


def explain_notes(learned: list, cal: list, today: date) -> list[str]:
    p = learned[0].params if learned else hl.Params()
    out = ["GHI CHÚ",
           "Bản song song để tham khảo, KHÔNG phải số chính thức: cột forecast_used giữ nguyên số chính thức; số có hệ "
           "số lễ ở cột forecast_used_le.",
           f"Nền (mức bình thường) = trung vị cùng thứ trong tuần của các ngày từ {p.base_from} đến {p.base_to} ngày "
           f"trước ngày đầu kỳ lễ, bỏ mọi ngày lễ trong lịch kèm {p.margin_pre} ngày trước / {p.margin_post} ngày sau. "
           "Hệ số = bán thực tế / nền.",
           f"Khung lễ (các ngày được nhân hệ số) do dữ liệu quyết định: các ngày liền nhau quanh lễ mà hệ số toàn hệ "
           f"thống lệch quá {p.window_thr:.0%} cùng chiều ở MỌI năm đã học; ngoài khung hệ số = 1. Ngày KHONG_LAP_LAI "
           "(hai năm lệch nhau quá nhiều) cũng giữ 1.",
           "Hệ số áp cho một SKU×kho = hệ số kho×ABC (cột he_so_ap, mức FC_ABC) × hệ số riêng của SKU theo pha "
           "(trước / trong / sau lễ). SKU×kho ít dữ liệu dùng mức nhóm (hệ số riêng = 1).",
           "Chỉ nhân dòng LIGHTGBM có số mô hình (fallback_reason trống hoặc DUNG_SO_LAN_CHAY_TRUOC); mã ngoài phạm vi "
           "(NGOAI_PHAM_VI_GAN_0) vẫn 0, dòng AVG_DEMAND / STALE / KHONG_CO_SO giữ nguyên.",
           "Giới hạn: hệ số học trên số CHƯA làm sạch đơn đột biến; chưa tách ảnh hưởng tồn kho / hết hàng; hệ số nhân "
           "thẳng lên số mô hình nên có thể đếm trùng phần mô hình đã thấy qua đặc trưng trễ (lag)."]
    for lt in learned:
        d = lt.diagnostics or {}
        if lt.window is None:
            out.append(f"{lt.holiday_type}: không có khung lễ lặp lại -> hệ số 1 (không áp).")
            continue
        starts = _targets_of(lt, cal, today)
        span = "; ".join(f"{s + hl._td(lt.window[0])} .. {s + hl._td(lt.window[1])}" for s, _n in starts) \
            or "không có kỳ lễ nào trong lịch cần áp"
        line = (f"{lt.holiday_type}: khung k={lt.window[0]}..{lt.window[1]} ({span}); học từ năm "
                f"{', '.join(str(y) for y in lt.years)}")
        if "n_sku_participating" in d:
            line += (f"; SKU×kho tham gia {d['n_sku_participating']}: {d.get('n_sku_own')} dùng hệ số riêng, "
                     f"{d.get('n_sku_group')} dùng mức nhóm")
        out.append(line + ".")
        if d.get("csv_fallback"):
            out.append(f"{lt.holiday_type}: đọc từ thư mục validate.py (không có lớp ABC của SKU): mọi SKU dùng hệ số "
                       "mức kho (FC), không dùng mức kho×ABC.")
    return out


# ------------------------------------------------------------------ KIEM_CHUNG
def _checks(run: _Run, sheets: dict, official_counts: dict) -> list[dict]:
    c = run.c
    out = []

    def add(name, ok, detail):
        out.append({"kiem_tra": name, "ket_qua": DAT if ok else KHONG_DAT, "chi_tiet": detail})

    mism = {nm: (n, official_counts.get(nm, sheets.get(nm))) for nm, n in run.rows_by_sheet.items()
            if official_counts.get(nm, sheets.get(nm)) != n}
    add("tong_dong_khop_ban_chinh_thuc", not mism and sum(run.rows_by_sheet.values()) == c["rows"],
        f"so dong ghi {c['rows']}; theo sheet {run.rows_by_sheet}; "
        + ("doi chieu TOM_TAT rows:<sheet>" if official_counts else "doi chieu kich thuoc sheet (khong co TOM_TAT)")
        + (f"; lech {mism}" if mism else ""))
    add("dong_doi_chi_trong_khung", c["changed_outside"] == 0,
        f"so dong doi {c['changed']}, trong do ngoai khung {c['changed_outside']}")
    add("ngoai_khung_forecast_used_le_bang_forecast_used", c["outside_not_equal"] == 0,
        f"so dong ngoai khung khac nhau: {c['outside_not_equal']}")
    add("ma_ngoai_pham_vi_van_0", c["out_scope_not_zero"] == 0,
        f"dong NGOAI_PHAM_VI_GAN_0: {c['out_scope_rows']}, forecast_used_le khac 0: {c['out_scope_not_zero']}")
    add("dong_khong_ap_giu_nguyen", c["not_applied_changed"] == 0,
        f"dong khong ap / ngoai khung bi doi: {c['not_applied_changed']}")
    add("lam_tron_trung_ban_chinh_thuc", c["round_mismatch"] == 0,
        f"dong mo hinh {c['eligible']}: forecast_used chinh thuc khac lam_tron(raw_value): {c['round_mismatch']}")
    add("he_so_hop_le", c["factor_bad"] == 0, f"he so khong phai so >= 0: {c['factor_bad']}")
    out.append({"kiem_tra": "thong_tin", "ket_qua": THONG_TIN,
                "chi_tiet": f"dong trong khung {c['in_window']}, dong ap he so {c['applied']}, dong doi {c['changed']}, "
                            f"dong nam trong khung cua 2 loai le (lay le gan hon) {c['overlap']}, "
                            f"forecast_used khong phai so {c['used_not_number']}, thieu target_date {c['no_target_date']}"})
    all_ok = all(x["ket_qua"] != KHONG_DAT for x in out)
    out.append({"kiem_tra": "tat_ca", "ket_qua": DAT if all_ok else KHONG_DAT, "chi_tiet": ""})
    return out


# ------------------------------------------------------------------ build
def _official_counts(wb) -> dict:
    """rows:<sheet> of the official TOM_TAT ({} without it)."""
    if SHEET_SUMMARY not in wb.sheetnames:
        return {}
    out = {}
    for row in wb[SHEET_SUMMARY].iter_rows(min_row=2, values_only=True):
        if row and isinstance(row[0], str) and row[0].startswith("rows:") and len(row) > 1:
            n = _num(row[1])
            if n is not None:
                out[row[0][5:]] = int(n)
    return out


def build_parallel_workbook(official_xlsx, learned: list, calendar_rows, out_path, today, progress=None, *,
                            overwrite: bool = False, block_rows: int = BLOCK_ROWS) -> dict:
    """Write the parallel workbook (module docstring) to out_path (temporary file, then renamed); returns the
    statistics. ValueError when a DU_BAO_* sheet lacks a REQUIRED column, when there is none, or when a sheet name
    clashes; FileExistsError when out_path exists (unless overwrite)."""
    from openpyxl import load_workbook
    t0 = time.perf_counter()
    src, out = Path(official_xlsx), Path(out_path)
    if out.resolve() == src.resolve():
        raise ValueError("the output must not be the official file")
    if out.exists() and not overwrite:
        raise FileExistsError(str(out))
    today = _as_date(today)
    if today is None:
        raise ValueError("today: a day is needed")
    cal = store.calendar_tuples(calendar_rows, anchored=True)    # 1.4.18: k from the anchor day when set
    types = [lt.holiday_type for lt in learned]
    if len(set(types)) != len(types):
        raise ValueError(f"two learned results of the same holiday type: {types}")
    run = _Run(list(learned), cal, today, max(1, int(block_rows)), progress)
    wb = load_workbook(src, read_only=True, data_only=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    try:
        names = list(wb.sheetnames)
        mine = {SHEET_DAY.casefold(), SHEET_EXPLAIN.casefold(), SHEET_CHECK.casefold()}
        clash = [nm for nm in names if nm.casefold() in mine]
        if clash:
            raise ValueError(f"sheet name clash with the official file: {clash}")
        official_counts = _official_counts(wb)
        du, other, dims, headers = [], [], {}, {}
        for nm in names:
            ws = wb[nm]
            header = _header(ws, strip=nm.startswith(SHEET_PREFIX))
            if nm.startswith(SHEET_PREFIX):
                miss = [c for c in REQUIRED if c not in header]
                if miss:
                    raise ValueError(f"{nm}: missing columns {miss}")
                dims[nm] = _n_rows(ws)
                headers[nm] = header
                du.append(Sheet(nm, list(header) + list(EXTRA_COLUMNS), run.sheet_rows(ws, header, nm), dims[nm],
                                freeze_header=True, autofilter=True))
            else:
                other.append(_copied_sheet(nm, ws))
        if not du:
            raise ValueError(f"no {SHEET_PREFIX}* sheet in {src.name}")
        result: dict = {}

        def check_rows():
            result["checks"] = _checks(run, dims, official_counts)
            for x in result["checks"]:
                yield [x["kiem_tra"], x["ket_qua"], x["chi_tiet"]]

        sheets = du + [Sheet(SHEET_DAY, DAY_COLUMNS, run.day_rows(), freeze_header=True, autofilter=True),
                       Sheet(SHEET_EXPLAIN, EXPLAIN_COLUMNS, explain_rows(run.learned, cal, today), freeze_header=True),
                       Sheet(SHEET_CHECK, CHECK_COLUMNS, check_rows(), freeze_header=True)] + other
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            write_xlsx(tmp, sheets)
            os.replace(tmp, out)
        except BaseException:
            if tmp.exists():
                tmp.unlink()
            raise
    finally:
        wb.close()
    c = run.c
    checks = result["checks"]
    return {"out_path": str(out), "file_name": out.name, "official": src.name, "today": today.isoformat(),
            "types": types, "bytes": out.stat().st_size, "seconds": round(time.perf_counter() - t0, 2),
            "n_rows": c["rows"], "n_in_window": c["in_window"], "n_applied": c["applied"], "n_changed": c["changed"],
            "n_overlap": c["overlap"], "sum_forecast_used": _int(run.sum_used),
            "sum_forecast_used_le": _int(run.sum_le), "sheets": dict(run.rows_by_sheet),
            "official_rows": official_counts, "per_day": run.per_day(), "checks": checks,
            "all_ok": checks[-1]["ket_qua"] == DAT, "official_columns_match": all(
                tuple(h) == OFFICIAL_COLUMNS20 for h in headers.values())}
