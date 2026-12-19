"""Holiday effect (1.4.17): the learned factors applied to the OFFICIAL forecast numbers, by TARGET day.

Loaded ONCE per export / page view (load / from_pin): the newest DONE learning run of the scope (store.read_learned), the
holiday calendar and the settings of section holiday_effect (enabled, reduction_strength, max_increase, disabled_types). Nothing
here rounds a number or knows the Excel layout: ml/sel2/export.py multiplies raw_value by the factor of Holiday.lookup and
rounds with its own rule (_roundup).

The factor of a (SKU, FC, target day) is the learned one of learn.apply_factors, found with the SAME code as the parallel
workbook (parallel_export._Run._factors: the nearer holiday when two windows of different types overlap, the length of the
holiday from the calendar). The learned factor f is then USED as
    f < 1   ->  f ** reduction_strength        (1 = as learned, 0 = no reduction)
    f >= 1  ->  min(f, max_increase)           (1 = no increase)
A factor that is not a finite number >= 0 is not used (reason he_so_loi, factor 1). Outside the window of a learned holiday
the factor is exactly 1, and so it is inside the window of a type listed in disabled_types (reason loai_tat; the learned
factor, type and k are still reported). Only the target days inside a window cost anything: a table per such day over every SKU x FC of
the file (vectorised, one call of apply_factors per day and holiday type), then dictionary look-ups.

Pinning: Holiday.pin (export_runs.summary_json["holiday"]) holds the learning run, the calendar rows, the forecast day and
the settings; from_pin rebuilds the same Holiday later, so a forecast page shows the numbers of the Excel it belongs to."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import unicodedata
from datetime import date

import numpy as np

from . import parallel_export as pe
from . import store
from .. import settings_service as ss

log = logging.getLogger("df.holiday.adjust")

SECTION = "holiday_effect"
FLAG = "HE_SO_LE"                                   # row flag of a row whose number the factor changed
FLAG_LOAD_FAILED = "HOLIDAY_LOAD_FAILED"            # file flag: the factors could not be loaded (file written without them)
# columns added at the end of every DU_BAO_* sheet while the factors are on (he_so_le = the factor USED, he_so_hoc = the
# learned one before the settings; so_goc_truoc_he_so = lightgbm_forecast before the factor)
EXTRA_COLUMNS = ("he_so_le", "he_so_hoc", "loai_le", "k", "ly_do_le", "so_goc_truoc_he_so")
AP, NGOAI_KHUNG, KHONG_AP, HE_SO_LOI = pe.AP, pe.NGOAI_KHUNG, pe.KHONG_AP, pe.HE_SO_LOI
LOAI_TAT = "loai_tat"                               # the holiday type is listed in holiday_effect.disabled_types: factor 1
NEUTRAL = (1.0, 1.0, None, None, NGOAI_KHUNG)       # (used, learned, type, k, reason) outside every window
_MISSING = object()


def used_factor(f, strength: float, max_increase: float) -> float | None:
    """The factor used for a learned factor f (module docstring); None when f is not a finite number >= 0."""
    if f is None or isinstance(f, bool):
        return None
    f = float(f)
    if not math.isfinite(f) or f < 0:
        return None
    return f ** strength if f < 1 else min(f, max_increase)


def _norm(name) -> str:
    return unicodedata.normalize("NFC", " ".join(str(name).split())).casefold()


def parse_disabled(text) -> frozenset:
    """The set of holiday types of holiday_effect.disabled_types (comma separated), compared without regard to case or
    unicode form; a list of names (the pin) is accepted as well."""
    parts = text if isinstance(text, (list, tuple, set, frozenset)) else str(text or "").split(",")
    return frozenset(n for n in (_norm(p) for p in parts) if n)


def settings(conn=None):
    """The section holiday_effect; unreadable -> the factors OFF (the numbers of the model), logged."""
    try:
        return ss.get(SECTION, conn)
    except Exception as e:  # noqa: BLE001 - never a failed export because of a setting
        log.warning("holiday_effect settings unreadable: factors off", extra={"ctx": {"error": type(e).__name__}})
        return ss.HolidayEffectSettings(enabled=False)


def read_calendar(conn) -> list[dict]:
    return [{"holiday_type": r[0], "date_from": r[1], "date_to": r[2]} for r in conn.execute(
        "SELECT holiday_type, date_from, date_to FROM holiday_calendar ORDER BY date_from, id")]


def calendar_pin(cal_rows) -> list[list]:
    """[[holiday_type, date_from, date_to]] sorted, the form kept in the pin (small: a few dozen rows)."""
    return sorted([d["holiday_type"], d["date_from"], d["date_to"]] for d in store.calendar_dicts(cal_rows))


def calendar_hash(cal_rows) -> str:
    return hashlib.sha256(json.dumps(calendar_pin(cal_rows), ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


class _Table:
    """The factors of every SKU x FC of the file on one target day inside a window (Python lists: look-ups are hot)."""
    __slots__ = ("k", "learned", "used", "typ", "idx", "extra")

    def __init__(self, idx: dict, k, learned, used, typ):
        self.idx, self.k, self.learned, self.used, self.typ, self.extra = idx, k, learned, used, typ, {}


class Holiday:
    """The factors of one export / page view. lookup() is the only thing the callers need."""

    def __init__(self, learned: list, cal_rows, today, strength: float, max_increase: float, run_id: str | None = None,
                 disabled=()):
        self.learned = list(learned)
        self.disabled_names = sorted({" ".join(str(n).split()) for n in disabled if str(n).strip()})
        self.disabled = parse_disabled(self.disabled_names)
        self.cal = store.calendar_tuples(cal_rows)
        self.today = pe._as_date(today)
        self.strength, self.max_increase, self.run_id = float(strength), float(max_increase), run_id
        self._run = pe._Run(self.learned, self.cal, self.today, 1, None)   # its _factors = the logic of the parallel workbook
        self._types = [lt.holiday_type for lt in self.learned]
        self._keys: list = []
        self._idx: dict = {}
        self._tables: dict = {}
        # pinned in export_runs.summary_json["holiday"]; n_rows_changed is counted by the export while it writes
        self.pin = {"on": True, "learn_run_id": run_id, "calendar_hash": calendar_hash(cal_rows),
                    "calendar": calendar_pin(cal_rows), "today": self.today.isoformat(), "strength": self.strength,
                    "max_increase": self.max_increase, "n_rows_changed": 0}
        if self.disabled_names:                                         # only when used: a pin without it = nothing disabled
            self.pin["disabled_types"] = self.disabled_names

    # --- the SKU x FC of the file (before the first look-up; a key not given is computed alone, slower)
    def prepare(self, keys) -> None:
        self._keys = list(keys)
        self._idx = {k: i for i, k in enumerate(self._keys)}
        self._tables.clear()

    def warm(self, days) -> None:
        """Builds the table of every target day of the file / page NOW (a failure raises here, where the caller can drop the
        factors and flag the file) instead of at the first look-up of a row while the workbook is being written."""
        for td in days:
            self._table(td)

    def _calc(self, td: date, keys: list):
        n = len(keys)
        k, inw, he, typ, _hits = self._run._factors([td] * n, [kk[1] for kk in keys], [kk[0] for kk in keys], [None] * n)
        return k, inw, he, typ

    def _table(self, td: date):
        t = self._tables.get(td, _MISSING)
        if t is not _MISSING:
            return t
        _k, inw, _he, _typ = self._calc(td, [("", "")])         # the window depends on the day only
        if not bool(inw[0]):
            self._tables[td] = None
            return None
        k, _inw, he, typ = self._calc(td, self._keys) if self._keys else (np.zeros(0), None, np.zeros(0), np.zeros(0, int))
        used = [used_factor(x, self.strength, self.max_increase) for x in he.tolist()]
        t = _Table(self._idx, [None if x != x else int(x) for x in k.tolist()], he.tolist(), used, typ.tolist())
        self._tables[td] = t
        return t

    def lookup(self, fc, sku, td) -> tuple:
        """(factor used, factor learned, holiday type, k, reason) of a SKU x FC and target day; NEUTRAL (1, 1, None, None,
        ngoai_khung) outside the windows. reason ap (factor usable) or he_so_loi (learned factor not a number >= 0:
        used 1)."""
        t = self._tables.get(td, _MISSING)
        if t is _MISSING:
            td = pe._as_date(td)
            t = self._table(td) if td is not None else None
        if t is None:
            return NEUTRAL
        key = (sku, fc)
        i = t.idx.get(key)
        if i is not None:
            k, f, u, ty = t.k[i], t.learned[i], t.used[i], self._types[t.typ[i]]
        else:
            e = t.extra.get(key)
            if e is None:
                kk, _inw, he, typ = self._calc(td, [key])
                f = float(he[0])
                e = t.extra[key] = (None if kk[0] != kk[0] else int(kk[0]), f,
                                    used_factor(f, self.strength, self.max_increase), self._types[int(typ[0])])
            k, f, u, ty = e
        if self.disabled and _norm(ty) in self.disabled:
            return (1.0, f, ty, k, LOAI_TAT)
        if u is None:
            return (1.0, f, ty, k, HE_SO_LOI)
        return (u, f, ty, k, AP)


def load(conn, scope_key, today, st=None) -> Holiday | None:
    """The factors of an export of forecast day `today`: None when the setting is OFF, there is no scope / no stored DONE
    learning run of it, or no learned type has a window (then nothing is applied and the file is the 1.4.16 file)."""
    st = st or settings(conn)
    if not st.enabled or scope_key is None:
        return None
    run = store.latest_run(conn, scope_key)
    if run is None:
        return None
    return _build(conn, run["run_id"], read_calendar(conn), today, st.reduction_strength, st.max_increase,
                  [n for n in st.disabled_types.split(",") if n.strip()])


def _build(conn, run_id, cal_rows, today, strength, max_increase, disabled=()) -> Holiday | None:
    learned = store.read_learned(conn, run_id)
    if not any(lt.window is not None for lt in learned):
        return None
    return Holiday(learned, cal_rows, today, strength, max_increase, run_id, disabled)


def from_pin(conn, pin) -> Holiday | None:
    """The Holiday an export pinned (summary_json["holiday"]); None when it was not on or its learning run is gone
    (logged: the page then shows the numbers of the model)."""
    if not isinstance(pin, dict) or not pin.get("on") or not pin.get("learn_run_id"):
        return None
    try:
        cal = [{"holiday_type": t, "date_from": a, "date_to": b} for t, a, b in pin.get("calendar") or []]
        h = _build(conn, pin["learn_run_id"], cal, pin["today"], pin["strength"], pin["max_increase"],
                   pin.get("disabled_types") or ())
    except Exception as e:  # noqa: BLE001 - a page never fails because of this
        log.warning("holiday pin not rebuilt", extra={"ctx": {"error": f"{type(e).__name__}: {e}"[:300]}})
        return None
    if h is None:
        log.warning("holiday pin: learning run not found", extra={"ctx": {"run_id": pin.get("learn_run_id")}})
    return h


def for_run(conn, run: dict) -> Holiday | None:
    """The Holiday of the pages of a SEL2 refresh run: the one its newest daily Excel pinned (none pinned = that file had
    no factors); a run without an Excel follows the current settings (the file it will get)."""
    day = str(run["forecast_date"])[:10]
    # the file of the run's OWN forecast day (as sel2_view.export_avg): the STALE file of day D+1 also carries this run's
    # refresh_run_id and must not give its pin to the pages of day D
    r = conn.execute("SELECT summary_json FROM export_runs WHERE refresh_run_id=? AND forecast_date=? "
                     "ORDER BY created_at DESC, rowid DESC LIMIT 1", (run["id"], day)).fetchone()
    if r is None:
        try:
            return load(conn, run["scope_key"], day)
        except Exception as e:  # noqa: BLE001
            log.warning("holiday factors not loaded for a page", extra={"ctx": {"error": f"{type(e).__name__}: {e}"[:300]}})
            return None
    try:
        pin = (json.loads(r[0]) if r[0] else {}).get("holiday")
    except ValueError:
        pin = None
    return from_pin(conn, pin)
