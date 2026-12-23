"""1.4.19 task 1419-4a-T: the gate item he_so_ve_0 of the automatic holiday learning (holiday/auto.py: _zero_factors,
_zero_days, _actual_near_zero, _zero_text, gate, hard_failures / awaiting_approval) and the warning of a MANUAL run
(auto.manual_zero_warning, job.run_learn). Owner rule 22/12/2026: a factor / day total that was above 0 and drops to
EXACTLY 0 is held (never applied by itself, may be approved by the owner); 0 -> 0 and > 0 -> > 0 pass; a first learning
passes a 0 only when the actual of every learned year was ~ 0.

Kinds: unit = pure functions (no DB) or functions on a temporary app.db; integration with fakes = the real gate over the
synthetic official workbook of test_holiday_parallel_export (conftest temporary DB, fake fetch_daily_agg); no live data.
Note for the reader: learn.py never produces an applied factor of exactly 0 (log mean floored at LOG_FLOOR 0.01, SKU
multiplier clamped to [0.2, 5]); the factor level is therefore tested with stored runs written by hand, the day level also
with the learner's own floor (0.01 -> roundup < 0.2 -> day total 0), which is the reachable case."""
import dataclasses
import json
from datetime import datetime, timedelta

import pytest

from app import db, timeutil
from app import settings_service as ss
from app.holiday import adjust, auto, history, job, store
from app.messages import AppError
from app.timeutil import VN_TZ
from test_holiday_job import Usage, _configure, _fetch, TODAY
import test_holiday_parallel_export as tpe
from test_holiday_parallel_export import CALENDAR, TODAY as PE_TODAY, _official, learned  # noqa: F401  (fixture)

T = "Tết Âm lịch"
TD = "Tết Dương lịch"
ZERO = auto.ZERO_ITEM


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)
    timeutil.set_now_override(lambda: datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ))
    _configure()
    yield
    timeutil.set_now_override(None)


# ------------------------------------------------------------------ helpers
def _calendar(rows=CALENDAR):
    with db.tx() as c:
        c.execute("DELETE FROM holiday_calendar")
        for r in rows:
            c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, "
                      "updated_at) VALUES (?,?,?,?,'','','')", (r["year"], r["holiday_type"], r["date_from"],
                                                                 r["date_to"]))


def _store(lts, run_id, status, *, extra=None, with_job=True):
    """A run written by hand: `extra` = more summary_json keys (e.g. actual_by_year); with_job=False leaves out the count
    of the days not loaded (du_lieu_day_du is then a hard, non-recheck failure)."""
    ex = {"ceiling": {"mode": "auto", "types": {}}, **(extra or {})}
    if with_job:
        ex["job"] = {"n_missing_days": 0}
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, job.check_source(), lts, CALENDAR, {}, status=status, extra_summary=ex)
    finally:
        conn.close()


def zero_group(lt, sel, value=0.0):
    gf = lt.group_factors.copy()
    gf.loc[sel(gf), "applied_factor"] = value
    return dataclasses.replace(lt, group_factors=gf)


def zero_sku(lt, sel, value=0.0):
    sm = lt.sku_multipliers.copy()
    sm.loc[sel(sm), "multiplier"] = value
    return dataclasses.replace(lt, sku_multipliers=sm)


def drop_group(lt, sel):
    gf = lt.group_factors
    return dataclasses.replace(lt, group_factors=gf[~sel(gf)].reset_index(drop=True))


def drop_sku(lt, sel):
    sm = lt.sku_multipliers
    return dataclasses.replace(lt, sku_multipliers=sm[~sel(sm)].reset_index(drop=True))


ALL_K3 = lambda gf: (gf.level == "ALL") & (gf.rel_day == 3)          # noqa: E731  an ALL-level factor no SKU uses
ALL_K_2 = lambda gf: gf.rel_day == -2                                # noqa: E731  every level at k=-2 (day 02/02/2027)
ALL_K_1 = lambda gf: gf.rel_day == -1                                # noqa: E731  (03/02/2027: beyond the file)
SKU0_PRE = lambda sm: (sm.sku_id == "S0000") & (sm.phase == "PRE")  # noqa: E731
ALL_PRE = lambda sm: sm.phase == "PRE"                               # noqa: E731


def _actual(by_year: dict, t=T):
    """summary_json["actual_by_year"] of an AUTO run: {type: {year: {k: actual / base}}} (+ "types" with the years)."""
    return {"actual_by_year": {t: {str(y): {str(k): v for k, v in row.items()} for y, row in by_year.items()}}}


def _gate(tmp_path, run_id="HLR-NEW", official=True):
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY} if official else None
    return auto.run_gate(run_id, job.check_source(), official=off, work_dir=tmp_path / "gate")


def _all_model_rows(monkeypatch):
    """The official workbook with model rows only (every SKU learned, raw 5.0): the day total then follows the factors
    alone (the mixed fixture keeps rows no factor touches, so a day total can never reach 0)."""
    def rows(fc):
        return [tpe._row(f"S{2 * j + (0 if fc == 'F0' else 1):04d}", fc, td, h, "M", 5.0)
                for j in range(tpe.N_SKU) for h, td in enumerate(tpe.DAYS, start=1)]
    monkeypatch.setattr(tpe, "_official_rows", rows)


def _item(g, name):
    return next(x for x in g["items"] if x["name"] == name)


def _summary(run_id):
    with db.read() as c:
        return store.run_summary(c, run_id)


def _status(run_id):
    with db.read() as c:
        return c.execute("SELECT status FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()[0]


def _count_alerts(code):
    with db.read() as c:
        return c.execute("SELECT COUNT(*) FROM alerts WHERE code=?", (code,)).fetchone()[0]


def _active():
    with db.read() as c:
        r = store.latest_run(c, job.check_source())
    return r["run_id"] if r else None


def _zf(run_id="HLR-NEW", prev="HLR-USE", off=frozenset(), summ=None):
    conn = db.connect()
    try:
        return auto._zero_factors(conn, run_id, prev, off, summ)
    finally:
        conn.close()


# ================================================================== unit: _actual_near_zero
def _summ(by_year, years=(2025, 2026), t=T):
    return {"types": [{"holiday_type": t, "years": list(years)}],
            "actual_by_year": {t: {str(y): {str(k): v for k, v in row.items()} for y, row in by_year.items()}}}


@pytest.mark.parametrize("name, summ, k, expected", [
    ("every year at 0", _summ({2025: {-2: 0.0}, 2026: {-2: 0.0}}), -2, True),
    ("exactly the floor counts as ~0 (<=)", _summ({2025: {-2: 0.01}, 2026: {-2: 0.0}}), -2, True),
    ("just above the floor", _summ({2025: {-2: 0.0100001}, 2026: {-2: 0.0}}), -2, False),
    ("one year clearly above", _summ({2025: {-2: 0.0}, 2026: {-2: 0.5}}), -2, False),
    ("a year without a base (None) is skipped", _summ({2025: {-2: None}, 2026: {-2: 0.0}}), -2, True),
    ("no year with a number -> held", _summ({2025: {-2: None}, 2026: {-2: None}}), -2, False),
    ("a learned year missing in the record -> held", _summ({2025: {-2: 0.0}}), -2, False),
    ("k not recorded in any year -> held", _summ({2025: {-2: 0.0}, 2026: {-2: 0.0}}), 3, False),
    ("k unknown (None) -> held", _summ({2025: {-2: 0.0}, 2026: {-2: 0.0}}), None, False),
    ("not a number -> held", _summ({2025: {-2: "x"}, 2026: {-2: 0.0}}), -2, False),
    ("another type is not this type", _summ({2025: {-2: 0.0}, 2026: {-2: 0.0}}, t=TD), -2, False),
    ("no record at all (manual / old run)", {"types": [{"holiday_type": T, "years": [2025, 2026]}]}, -2, False),
    ("empty summary", {}, -2, False),
    ("record is not a dict", {"types": [{"holiday_type": T, "years": [2025]}], "actual_by_year": {T: None}}, -2, False),
    ("year row is not a dict", {"types": [{"holiday_type": T, "years": [2025]}], "actual_by_year": {T: {"2025": 0}}},
     -2, False),
    ("type without years", {"types": [{"holiday_type": T, "years": []}], "actual_by_year": {T: {"2025": {"-2": 0.0}}}},
     -2, False),
])
def test_actual_near_zero(name, summ, k, expected):
    """Unit: the actual of the type at k was <= ACTUAL_ZERO (= learn.LOG_FLOOR) in every learned year with a number."""
    assert auto._actual_near_zero(summ, T, k) is expected, name


def test_actual_zero_is_the_learner_floor_and_keys_are_text_after_json():
    from app.holiday import learn as hl
    assert auto.ACTUAL_ZERO == hl.LOG_FLOOR == 0.01
    stored = json.loads(json.dumps(_summ({2025: {-2: 0.0}, 2026: {-2: 0.0}})))
    assert auto._actual_near_zero(stored, T, -2) is True
    assert auto._actual_near_zero(stored, T, "-2") is True                  # int(k): a k read from SQL text too


# ================================================================== unit on a temporary DB: _zero_factors
def test_group_factor_above_zero_to_zero_is_listed_and_same_key_untouched_is_not(learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "HELD")
    z = _zf()
    assert len(z) == 1
    e = z[0]
    assert e["cap"] == "he_so_nhom" and e["holiday_type"] == T and e["k"] == 3 and e["level"] == "ALL"
    assert e["fc_id"] == "" and e["abc"] == "" and e["moi"] == 0.0 and e["truoc"] == pytest.approx(0.0995956, rel=1e-4)
    assert "truoc_vang" not in e


def test_zero_to_zero_and_positive_to_positive_pass(learned):
    _calendar()
    _store([zero_group(learned, ALL_K3)], "HLR-USE", "DONE")                  # in use: the factor is 0 already
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "HELD")                  # 0 -> 0
    assert _zf() == []
    _store([learned], "HLR-UP", "HELD")                                       # 0 -> > 0 (and every other key > 0 -> > 0)
    assert _zf("HLR-UP") == []


def test_key_absent_in_the_run_in_use_counts_as_x1_and_is_listed(learned):
    _calendar()
    _store([drop_group(learned, ALL_K3)], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "HELD")
    z = _zf()
    assert [(x["cap"], x["k"], x["truoc"], x.get("truoc_vang")) for x in z] == [("he_so_nhom", 3, 1.0, True)]


def test_a_type_absent_in_the_run_in_use_is_x1_for_every_key(learned):
    _calendar()
    _store([dataclasses.replace(learned, holiday_type=TD)], "HLR-USE", "DONE")        # the run in use knows Tet Duong only
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "HELD")
    z = _zf()
    assert len(z) == 1 and z[0]["truoc"] == 1.0 and z[0]["truoc_vang"] is True and z[0]["holiday_type"] == T


def test_sku_multiplier_cases(learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(learned, SKU0_PRE)], "HLR-NEW", "HELD")
    z = _zf()
    assert len(z) == 1
    e = z[0]
    assert (e["cap"], e["holiday_type"], e["fc_id"], e["sku_id"], e["phase"], e["moi"]) == \
        ("he_so_sku", T, "F0", "S0000", "PRE", 0.0)
    assert e["truoc"] == pytest.approx(0.985849, rel=1e-4)
    _store([zero_sku(learned, SKU0_PRE)], "HLR-USE2", "DONE")                     # 0 -> 0
    assert _zf("HLR-NEW", "HLR-USE2") == []
    _store([drop_sku(learned, SKU0_PRE)], "HLR-USE3", "DONE")                     # absent -> x1.0
    e = _zf("HLR-NEW", "HLR-USE3")[0]
    assert e["truoc"] == 1.0 and e["truoc_vang"] is True and e["sku_id"] == "S0000"


def test_switched_off_type_is_skipped_at_both_levels(learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(zero_group(learned, ALL_K3), SKU0_PRE)], "HLR-NEW", "HELD")
    assert len(_zf()) == 2
    assert _zf(off=adjust.parse_disabled(" TẾT âm LỊCH ")) == []                  # case / spaces: adjust._norm
    assert len(_zf(off=adjust.parse_disabled(TD))) == 2                           # another type off: nothing changes


def test_first_learning_group_zero_needs_the_actual_and_sku_zero_never_passes(learned):
    _calendar()
    _store([zero_sku(zero_group(learned, ALL_K_2), SKU0_PRE)], "HLR-NEW", "HELD")
    nothing = _zf(prev=None)                                                      # no actual_by_year: every 0 is held
    assert len(nothing) == 12 + 1 and all(x["truoc"] is None for x in nothing)
    assert not any("truoc_vang" in x for x in nothing)
    ok_years = _summ({2025: {-2: 0.0}, 2026: {-2: 0.0}})
    z = _zf(prev=None, summ=ok_years)                                             # the group zeros pass, the SKU one not
    assert [x["cap"] for x in z] == ["he_so_sku"] and z[0]["truoc"] is None
    bad = _summ({2025: {-2: 0.0}, 2026: {-2: 0.4}})
    assert len(_zf(prev=None, summ=bad)) == 13


def test_zero_factors_ignore_other_runs_and_other_scopes(learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-OTHER", "DONE")                    # a third run is neither side
    _store([learned], "HLR-NEW", "HELD")
    assert _zf() == []


# ================================================================== unit: _zero_days, _zero_text, approval predicates
class _H:
    """Stub of adjust.Holiday for _day_k: _calc(day, keys) -> ([k], ...)."""
    def __init__(self, k):
        self.k = k

    def _calc(self, td, keys):
        return ([self.k], None)


def _ch(day="2027-02-02", new=0.0, old=942.0, method="file", t=T):
    return {"holiday_type": t, "day": day, "method": method, "total_new": new, "total_in_use": old}


@pytest.mark.parametrize("name, ch, listed", [
    ("in use > 0, new exactly 0", _ch(), True),
    ("new above 0", _ch(new=0.001), False),
    ("in use 0, new 0", _ch(old=0.0), False),
    ("in use missing", {**_ch(), "total_in_use": None}, False),
    ("day not checkable (total_new None)", {**_ch(), "total_new": None, "method": "khong_kiem_duoc"}, False),
    ("a day beyond the file (estimate) is held too", _ch(method="thay_the"), True),
])
def test_zero_days_with_a_run_in_use(name, ch, listed):
    z = auto._zero_days([ch], "HLR-USE", _H(-2), {})
    assert bool(z) is listed, name
    if listed:
        assert z[0] == {"cap": "tong_ngay", "holiday_type": T, "day": ch["day"], "k": -2, "truoc": ch["total_in_use"],
                        "moi": 0.0, "method": ch["method"]}


def test_zero_days_first_learning_passes_only_when_the_actual_was_zero():
    ok = _summ({2025: {-2: 0.0}, 2026: {-2: 0.0}})
    bad = _summ({2025: {-2: 0.0}, 2026: {-2: 0.5}})
    assert auto._zero_days([_ch()], None, _H(-2), ok) == []
    assert len(auto._zero_days([_ch()], None, _H(-2), bad)) == 1
    assert len(auto._zero_days([_ch()], None, _H(-2), {})) == 1                    # no record -> held
    assert len(auto._zero_days([_ch()], None, _H(float("nan")), ok)) == 1          # k outside the windows (NaN) -> held
    assert auto._zero_days([_ch()], None, _H(float("nan")), ok)[0]["k"] is None
    assert len(auto._zero_days([_ch()], None, None, ok)) == 1                      # no holiday object: k None -> held
    assert auto._zero_days([_ch()], "HLR-USE", _H(-2), ok) != []                   # a run in use: the actual is not asked


def test_zero_text_lines():
    day = {"cap": "tong_ngay", "holiday_type": T, "day": "2027-02-02", "k": -2, "truoc": 942.0, "moi": 0.0,
           "method": "thay_the"}
    grp = {"cap": "he_so_nhom", "holiday_type": T, "k": 3, "level": "FC_ABC", "fc_id": "F0", "abc": "A",
           "truoc": 1.49192, "moi": 0.0}
    sku = {"cap": "he_so_sku", "holiday_type": T, "fc_id": "F0", "sku_id": "S0000", "phase": "PRE", "truoc": None,
           "moi": 0.0}
    assert auto._zero_text(day) == f"tong_ngay {T} ngay 2027-02-02 (k=-2, thay_the): 942 -> 0"
    assert auto._zero_text(grp) == f"he_so_nhom {T} k=3 FC_ABC fc=F0 abc=A: 1.49192 -> 0"
    assert auto._zero_text(sku) == f"he_so_sku {T} fc=F0 sku=S0000 PRE: x1.0 (chua co lan dang dung) -> 0"
    assert auto._zero_text({**grp, "fc_id": "", "abc": None, "level": "ALL"}) == f"he_so_nhom {T} k=3 ALL fc=- abc=-: 1.49192 -> 0"


def test_constants_and_the_item_is_approvable_like_the_other_soft_items():
    assert auto.ZERO_ITEM == "he_so_ve_0" and "he_so_ve_0" in auto.APPROVABLE
    assert auto.ZERO_MAX == 50 and auto.ZERO_EXAMPLES == 10 and auto.ZERO_WARNING_CODE == "HOLIDAY_LEARN_ZERO_FACTOR"
    assert auto.hard_failures({"failed": ["he_so_ve_0"]}) == []
    assert auto.hard_failures({"failed": ["he_so_ve_0", "file_excel"]}) == ["file_excel"]
    assert auto.awaiting_approval({"ok": False, "failed": ["he_so_ve_0"], "recheck": False}) is True
    assert auto.awaiting_approval({"ok": False, "failed": ["he_so_ve_0", "tong_ngay_le", "cho_duyet"],
                                   "recheck": False}) is True
    assert auto.awaiting_approval({"ok": False, "failed": ["he_so_ve_0"], "recheck": True}) is False
    assert auto.awaiting_approval({"ok": False, "failed": ["he_so_ve_0", "du_lieu_day_du"], "recheck": False}) is False


# ================================================================== integration with fakes: the gate
def test_no_zero_change_leaves_the_gate_as_before(tmp_path, learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([learned], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and g["failed"] == [] and g["auto_applied"] is True
    it = _item(g, ZERO)
    assert it["ok"] is True and "khong co he so" in it["detail"] and "chua co lan hoc" not in it["detail"]
    assert g["zero_items"] == [] and g["zero_items_total"] == 0
    assert _active() == "HLR-NEW" and _count_alerts("HOLIDAY_LEARN_HELD") == 0


def test_zero_to_zero_and_positive_to_positive_pass_the_gate(tmp_path, learned):
    _calendar()
    _store([zero_group(learned, ALL_K3)], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and _item(g, ZERO)["ok"] is True and g["zero_items_total"] == 0


def test_loophole_b_a_factor_to_zero_is_held_although_the_day_totals_do_not_move(tmp_path, learned):
    """The factor ALL k=3 (0.0996 -> 0) is not used by any SKU (finer levels exist): total and largest day change are 0 %
    and pass their thresholds, yet the run is held by he_so_ve_0 alone; the owner may approve it."""
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert _item(g, "doi_lon_nhat_ngay")["ok"] is True and _item(g, "tong_ngay_le")["ok"] is True
    assert g["change_pct"] == 0.0 and g["max_day_change"]["pct"] == 0.0
    assert g["failed"] == [ZERO] and g["status"] == "HELD" and g["auto_applied"] is False
    assert g["recheck"] is False and g["awaiting_approval"] is True
    it = _item(g, ZERO)
    assert it["ok"] is False and "GIU LAI: 1 he so" in it["detail"] and "k=3 ALL" in it["detail"]
    assert "chua co lan hoc dang dung" not in it["detail"] and "cap tong ngay chua kiem" not in it["detail"]
    assert g["zero_items_total"] == 1 and g["zero_items"][0]["cap"] == "he_so_nhom"
    assert _status("HLR-NEW") == "HELD" and _active() == "HLR-USE"                 # the DONE run in use stays in use
    assert _count_alerts("HOLIDAY_LEARN_HELD") == 1
    stored = _summary("HLR-NEW")["gate"]
    assert stored["zero_items_total"] == 1 and stored["failed"] == [ZERO]
    r = auto.approve("HLR-NEW", actor="owner")                                     # approvable (APPROVABLE)
    assert r["approved_run_id"] == "HLR-NEW" and _status("HLR-NEW") == "DONE" and _active() == "HLR-NEW"
    assert _summary("HLR-NEW")["approve"]["by"] == "owner"


def test_sku_multiplier_to_zero_is_held_and_listed(tmp_path, learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(learned, SKU0_PRE)], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert g["failed"] == [ZERO] and g["awaiting_approval"] is True and g["recheck"] is False
    assert [(z["cap"], z["sku_id"], z["phase"], z["fc_id"]) for z in g["zero_items"]] == [("he_so_sku", "S0000", "PRE", "F0")]
    assert "he_so_sku" in _item(g, ZERO)["detail"]


def test_key_missing_in_the_run_in_use_is_x1_and_held_at_the_gate(tmp_path, learned):
    _calendar()
    _store([drop_group(learned, ALL_K3)], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert g["failed"] == [ZERO]
    assert (g["zero_items"][0]["truoc"], g["zero_items"][0]["truoc_vang"]) == (1.0, True)


def test_switched_off_type_zero_is_skipped_by_the_gate(tmp_path, learned):
    _calendar()
    ss.update("holiday_effect", {"disabled_types": T}, note="tests: 1.4.19 zero gate")
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert _item(g, ZERO)["ok"] is True and g["zero_items_total"] == 0


def test_day_totals_falling_to_zero_are_counted_at_the_day_level_too(tmp_path, learned, monkeypatch):
    """Every factor of k=-2 / -1 and every PRE multiplier exactly 0, all-model workbook: the totals of 02/02 (a day of the
    file) and 03/02 (beyond it, estimated) fall from > 0 to 0. zero_items_total = the factor entries + those 2 day entries
    + (1419-4b) the 120 rows of 02/02 (60 SKU x 2 FC, raw 5 x factor in use >= 2 -> 0); 03/02 has no row (beyond the
    file: not checked at the row level, only its day total)."""
    _all_model_rows(monkeypatch)
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(zero_group(learned, lambda gf: gf.rel_day.isin([-2, -1])), ALL_PRE)], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    n_factors = len(_zf())
    zero_days = {x["day"]: x["method"] for x in g["day_changes_top"] if x["total_new"] == 0 and x["total_in_use"] > 0}
    assert zero_days == {"2027-02-02": "file", "2027-02-03": "thay_the"}
    assert g["zero_rows"]["rows_hold"] == tpe.N_SKU * 2 == 120 and g["zero_rows"]["days_beyond_file"] >= 1
    assert g["zero_items_total"] == n_factors + 2 + 120 and len(g["zero_items"]) == auto.ZERO_MAX
    caps = [z["cap"] for z in g["zero_items"]]
    assert caps[:2] == ["tong_ngay", "tong_ngay"] and caps[2:2 + auto.ZERO_EXAMPLES] == ["dong"] * auto.ZERO_EXAMPLES
    assert caps[2 + auto.ZERO_EXAMPLES] != "dong"                           # the factors come before the other rows
    assert "khong kiem duoc dong cho ngay ngoai file" in _item(g, ZERO)["detail"]
    assert ZERO in g["failed"] and g["status"] == "HELD"


def test_first_learning_zero_passes_only_with_the_actual_zero_in_every_year(tmp_path, learned, monkeypatch):
    """No run in use: compared with x1.0. Day 02/02 (k=-2) falls to 0 and every group factor of k=-2 is exactly 0."""
    _all_model_rows(monkeypatch)
    _calendar()
    ok = _actual({2025: {-2: 0.0}, 2026: {-2: 0.0}})
    _store([zero_group(learned, ALL_K_2)], "HLR-NEW", "CHECKING", extra=ok)
    g = _gate(tmp_path)
    assert _item(g, ZERO)["ok"] is True and g["zero_items_total"] == 0
    assert g["failed"] == [] and g["status"] == "DONE" and g["auto_applied"] is True and _active() == "HLR-NEW"
    assert "chua co lan hoc dang dung" in _item(g, ZERO)["detail"]
    assert _item(g, "doi_lon_nhat_ngay")["ok"] is True                      # informative without a run in use
    # 1419-4b: the 120 rows of 02/02 (5 -> 0) are exempt like the factors: the actual of k=-2 was ~ 0 every year
    assert g["zero_rows"]["rows_exempt"] == 120 and g["zero_rows"]["rows_hold"] == 0


def test_first_learning_exempt_rows_are_shown_in_the_item_text(tmp_path, learned, monkeypatch):
    """The rows waved through because the actual of the past years was ~ 0 are not hidden: the item text names their number."""
    _all_model_rows(monkeypatch)
    _calendar()
    ok = _actual({2025: {-2: 0.0}, 2026: {-2: 0.0}})
    _store([zero_group(learned, ALL_K_2)], "HLR-NEW", "CHECKING", extra=ok)
    g = _gate(tmp_path)
    assert g["zero_rows"]["rows_exempt"] == 120
    assert "dong mien (thuc te cac nam ~0): 120" in _item(g, ZERO)["detail"]


@pytest.mark.parametrize("extra", [
    _actual({2025: {-2: 0.0}, 2026: {-2: 0.5}}),                            # one year with a real demand
    _actual({2025: {-2: 0.0}}),                                             # a learned year missing
    _actual({2025: {-2: None}, 2026: {-2: None}}),                          # no year with a number
    {},                                                                     # no actual_by_year at all (a manual / old run)
], ids=["one_year_real", "year_missing", "all_none", "no_record"])
def test_first_learning_zero_without_proof_of_a_zero_actual_is_held(tmp_path, learned, monkeypatch, extra):
    _all_model_rows(monkeypatch)
    _calendar()
    _store([zero_group(learned, ALL_K_2)], "HLR-NEW", "CHECKING", extra=extra)
    g = _gate(tmp_path)
    assert g["failed"] == [ZERO] and g["status"] == "HELD" and g["awaiting_approval"] is True and g["recheck"] is False
    # 12 group factors of k=-2 + the day 02/02 + (1419-4b) its 120 rows (raw 5 x1.0 = 5 -> 0)
    assert g["zero_items_total"] == 12 + 1 + 120 and g["zero_rows"]["rows_hold"] == 120
    assert {z["cap"] for z in g["zero_items"]} == {"he_so_nhom", "tong_ngay", "dong"}
    assert all(z["truoc"] is None for z in g["zero_items"] if z["cap"] == "he_so_nhom")
    assert "chua co lan hoc dang dung" in _item(g, ZERO)["detail"]
    assert _active() is None                                                # nothing applied by itself
    assert _count_alerts("HOLIDAY_LEARN_HELD") == 1


def test_first_learning_sku_multiplier_zero_is_always_held(tmp_path, learned, monkeypatch):
    _all_model_rows(monkeypatch)
    _calendar()
    _store([zero_sku(zero_group(learned, ALL_K_2), SKU0_PRE)], "HLR-NEW", "CHECKING",
           extra=_actual({2025: {-2: 0.0}, 2026: {-2: 0.0}}))
    g = _gate(tmp_path)
    assert g["failed"] == [ZERO] and [z["cap"] for z in g["zero_items"]] == ["he_so_sku"]


def test_zero_items_are_cut_at_50_but_counted(tmp_path, learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(zero_group(learned, lambda gf: gf.level != "none"), lambda sm: sm.sku_id != "none")], "HLR-NEW",
           "CHECKING")
    g = _gate(tmp_path)
    assert len(g["zero_items"]) == auto.ZERO_MAX == 50
    # + (1419-4b) the 54 model rows of 02/02 of the mixed fixture whose number in use is >= 2 (measured on the fixture)
    n_rows = g["zero_rows"]["rows_hold"]
    assert n_rows == 54 and g["zero_items_total"] == len(learned.group_factors) + len(learned.sku_multipliers) + n_rows
    assert len(learned.group_factors) + len(learned.sku_multipliers) == 732 + 600
    assert g["failed"].count(ZERO) == 1 and "GIU LAI: 1332 he so" in _item(g, ZERO)["detail"]
    assert "54 dong dang dung >= 2 ve 0" in _item(g, ZERO)["detail"]
    assert len(_summary("HLR-NEW")["gate"]["zero_items"]) == 50


def test_without_an_excel_the_run_is_learned_again_and_not_approvable(tmp_path, learned):
    """he_so_ve_0 + file_excel (recheck): recheck True, no approval; the factor level is judged already, the day level not."""
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path, official=False)
    assert set(g["failed"]) == {ZERO, "file_excel"} and g["recheck"] is True
    assert g["awaiting_approval"] is False and g["status"] == "HELD"
    it = _item(g, ZERO)
    assert "cap tong ngay chua kiem" in it["detail"] and g["zero_items_total"] == 1
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.status == 409
    assert "file_excel" in e.value.detail and ZERO not in e.value.detail
    assert _status("HLR-NEW") == "HELD" and _active() == "HLR-USE"


def test_zero_with_a_non_recheck_hard_item_is_neither_learned_again_nor_approvable(tmp_path, learned):
    """The count of days not loaded is missing (a run not written by job.run_learn): du_lieu_day_du fails and no later
    day fixes it; he_so_ve_0 alone must not turn that into a recheck or an approval."""
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "CHECKING", with_job=False)
    g = _gate(tmp_path)
    assert set(g["failed"]) == {ZERO, "du_lieu_day_du"}
    assert g["recheck"] is False and g["awaiting_approval"] is False
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.detail.endswith("['du_lieu_day_du']")


def test_zero_and_a_threshold_hold_together_are_approvable(tmp_path, learned, monkeypatch):
    _all_model_rows(monkeypatch)
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(zero_group(learned, ALL_K_2), ALL_PRE)], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert {ZERO, "doi_lon_nhat_ngay", "tong_ngay_le"} <= set(g["failed"])
    assert _item(g, "doi_lon_nhat_ngay")["kind"] == auto.DAY_THRESHOLD
    assert g["awaiting_approval"] is True and g["recheck"] is False
    assert auto.approve("HLR-NEW")["approved_run_id"] == "HLR-NEW"


# ================================================================== old records and views
def test_old_gate_record_without_the_new_fields_is_read_without_error(learned):
    v = auto._gate_view({"ok": False, "failed": ["tong_ngay_le"], "change_pct": 9.0})
    assert v["zero_items"] is None and v["zero_items_total"] is None and v["failed"] == ["tong_ngay_le"]
    assert auto._gate_view({})["zero_items"] is None
    v2 = auto._gate_view({"zero_items": [{"cap": "tong_ngay"}], "zero_items_total": 7})
    assert v2["zero_items"] == [{"cap": "tong_ngay"}] and v2["zero_items_total"] == 7
    item = auto._run_item({"run_id": "R", "started_at": "a", "finished_at": "b", "status": "HELD", "params": {},
                           "summary": {"gate": {"ok": False, "failed": ["x"], "items": []}}}, None)
    assert item["zero_warning"] is None and item["gate"]["zero_items"] is None and item["gate"]["zero_items_total"] is None
    assert auto._run_item({"run_id": "R", "started_at": "a", "finished_at": "b", "status": "DONE", "params": None,
                           "summary": None}, "R")["zero_warning"] is None


def test_old_held_run_in_the_history_and_status_views_has_no_zero_fields(learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([learned], "HLR-OLD", "CHECKING")
    conn = db.connect()
    try:
        store.set_status(conn, "HLR-OLD", "HELD", gate={"ok": False, "failed": ["tong_ngay_le"], "recheck": False,
                                                        "items": [{"name": "tong_ngay_le", "ok": False}]})
        info = auto.status_info(conn, PE_TODAY, job.check_source())
    finally:
        conn.close()
    assert info["held_run"]["run_id"] == "HLR-OLD" and info["held_run"]["zero_items"] is None
    assert info["held_run"]["zero_items_total"] is None and info["awaiting_approval"] is True
    it = next(x for x in auto.runs_view()["items"] if x["run_id"] == "HLR-OLD")
    assert it["gate"]["zero_items"] is None and it["zero_warning"] is None


def test_status_view_of_a_new_held_run_carries_the_zero_items(tmp_path, learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "CHECKING")
    _gate(tmp_path)
    with db.read() as c:
        info = auto.status_info(c, PE_TODAY, job.check_source())
    assert info["held_run"]["zero_items_total"] == 1 and info["held_run"]["zero_items"][0]["k"] == 3
    assert info["awaiting_approval"] is True
    it = next(x for x in auto.runs_view()["items"] if x["run_id"] == "HLR-NEW")
    assert it["gate"]["zero_items_total"] == 1


# ================================================================== manual run: warning only
def test_manual_warning_lists_the_zero_and_keeps_the_run_done(learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(zero_group(learned, ALL_K3), SKU0_PRE)], "HLR-NEW", "DONE")
    w = auto.manual_zero_warning("HLR-NEW", job.check_source())
    assert w["prev_run_id"] == "HLR-USE" and w["n"] == 2 and len(w["items"]) == 2 and len(w["text"]) == 2
    assert w["text"][0].startswith("he_so_nhom") and "k=3 ALL" in w["text"][0]
    assert _status("HLR-NEW") == "DONE" and _active() == "HLR-NEW"
    assert _summary("HLR-NEW")["zero_warning"]["n"] == 2
    with db.read() as c:
        rows = c.execute("SELECT level, entity_type, entity_id, params_json FROM alerts WHERE code=?",
                         (auto.ZERO_WARNING_CODE,)).fetchall()
    assert len(rows) == 1 and (rows[0][0], rows[0][1], rows[0][2]) == ("WARNING", "holiday_learn_run", "HLR-NEW")
    assert json.loads(rows[0][3]) == {"run_id": "HLR-NEW", "prev_run_id": "HLR-USE", "n": 2}
    assert next(x for x in auto.runs_view()["items"] if x["run_id"] == "HLR-NEW")["zero_warning"]["n"] == 2


def test_manual_warning_examples_are_capped_but_the_count_is_full(learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, lambda gf: gf.level != "none")], "HLR-NEW", "DONE")
    w = auto.manual_zero_warning("HLR-NEW", job.check_source())
    assert w["n"] == len(learned.group_factors) and len(w["items"]) == len(w["text"]) == auto.ZERO_EXAMPLES == 10
    assert _count_alerts(auto.ZERO_WARNING_CODE) == 1                       # one alert, not one per factor


@pytest.mark.parametrize("case", ["no_previous", "only_held_previous", "zero_already", "no_zero"])
def test_manual_warning_is_silent_when_there_is_nothing_to_warn_about(learned, case):
    _calendar()
    new = zero_group(learned, ALL_K3)
    if case == "no_previous":
        pass                                                                    # first learning of the machine
    elif case == "only_held_previous":
        _store([learned], "HLR-H", "HELD")                                      # a HELD run is not the run in use
    elif case == "zero_already":
        _store([zero_group(learned, ALL_K3)], "HLR-USE", "DONE")                # 0 -> 0
    else:
        _store([learned], "HLR-USE", "DONE")
        new = learned                                                           # > 0 -> > 0
    _store([new], "HLR-NEW", "DONE")
    assert auto.manual_zero_warning("HLR-NEW", job.check_source()) is None
    assert "zero_warning" not in _summary("HLR-NEW") and _count_alerts(auto.ZERO_WARNING_CODE) == 0
    assert _status("HLR-NEW") == "DONE"


def test_manual_warning_never_raises_and_leaves_the_run_alone(learned, monkeypatch):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "DONE")

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(auto, "_zero_factors", boom)
    assert auto.manual_zero_warning("HLR-NEW", job.check_source()) is None
    assert "zero_warning" not in _summary("HLR-NEW") and _status("HLR-NEW") == "DONE"
    assert _count_alerts(auto.ZERO_WARNING_CODE) == 0


def test_manual_warning_skips_a_switched_off_type(learned):
    _calendar()
    ss.update("holiday_effect", {"disabled_types": T}, note="tests: 1.4.19 zero gate")
    _store([learned], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3)], "HLR-NEW", "DONE")
    assert auto.manual_zero_warning("HLR-NEW", job.check_source()) is None


# ================================================================== job.run_learn: actual_by_year + the manual warning
def _zero_after_write(monkeypatch, level="ALL"):
    """Run job.run_learn for real (fake fetch) but make every `level` factor of the new run exactly 0 right after it is
    stored (the learner itself never writes an exact 0)."""
    orig = job._write

    def w(run_id, *a, **k):
        r = orig(run_id, *a, **k)
        with db.tx() as c:
            c.execute("UPDATE holiday_factors SET factor=0 WHERE run_id=? AND level=?", (run_id, level))
        return r
    monkeypatch.setattr(job, "_write", w)


@pytest.fixture
def job_day():
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))      # the day of the fake fetch
    yield


def test_auto_run_records_actual_by_year_and_a_manual_run_does_not(job_day):
    a = job.run_learn(fetch=_fetch(), today=TODAY, trigger="AUTO")
    s = _summary(a["run_id"])
    aby = s["actual_by_year"]
    assert set(aby) == {m["holiday_type"] for m in s["types"]} and aby
    for t, years in aby.items():
        assert set(years) == {str(y) for y in next(m["years"] for m in s["types"] if m["holiday_type"] == t)}
        for row in years.values():
            assert row and all(isinstance(k, str) and (v is None or isinstance(v, float)) for k, v in row.items())
    json.dumps(aby, allow_nan=False)                                                # strict JSON: no NaN stored
    assert any(v is not None for years in aby.values() for row in years.values() for v in row.values())
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status='UNDONE'")                  # next run: a clean MANUAL one
    m = job.run_learn(fetch=_fetch(), today=TODAY)
    assert m["trigger"] == "MANUAL" and "actual_by_year" not in _summary(m["run_id"])


def test_manual_run_calls_the_warning_and_an_auto_run_does_not(job_day, monkeypatch):
    calls = []
    monkeypatch.setattr(auto, "manual_zero_warning", lambda run_id, scope: calls.append((run_id, scope)))
    m = job.run_learn(fetch=_fetch(), today=TODAY)
    assert calls == [(m["run_id"], m["scope_key"])] and m["status"] == "DONE"
    a = job.run_learn(fetch=_fetch(), today=TODAY, trigger="AUTO")
    assert len(calls) == 1 and a["trigger"] == "AUTO"


def test_manual_run_with_a_factor_gone_to_zero_gets_the_warning_and_stays_done(job_day, monkeypatch):
    first = job.run_learn(fetch=_fetch(), today=TODAY)
    assert "zero_warning" not in _summary(first["run_id"])                          # nothing before it: no warning
    assert _count_alerts(auto.ZERO_WARNING_CODE) == 0
    _zero_after_write(monkeypatch)
    second = job.run_learn(fetch=_fetch(), today=TODAY)
    assert second["status"] == "DONE" and _active() == second["run_id"]
    zw = _summary(second["run_id"])["zero_warning"]
    assert zw["prev_run_id"] == first["run_id"] and zw["n"] > 0 and zw["text"]
    assert _count_alerts(auto.ZERO_WARNING_CODE) == 1
    assert next(x for x in auto.runs_view()["items"] if x["run_id"] == second["run_id"])["zero_warning"]["n"] == zw["n"]


def test_manual_first_run_of_the_machine_with_zero_factors_has_no_warning(job_day, monkeypatch):
    _zero_after_write(monkeypatch)
    m = job.run_learn(fetch=_fetch(), today=TODAY)
    assert m["status"] == "DONE" and "zero_warning" not in _summary(m["run_id"])
    assert _count_alerts(auto.ZERO_WARNING_CODE) == 0


def test_auto_run_with_zero_factors_is_judged_by_the_gate_not_by_the_manual_warning(job_day, monkeypatch):
    """First automatic learning, no Excel yet: the gate holds it (file_excel) AND records he_so_ve_0 (the
    real actuals of the fake history are not ~0); no manual warning is written."""
    _zero_after_write(monkeypatch)
    a = job.run_learn(fetch=_fetch(), today=TODAY, trigger="AUTO")
    assert a["status"] == "HELD" and {"file_excel", ZERO} <= set(a["gate"]["failed"])
    sg = _summary(a["run_id"])["gate"]
    assert sg["zero_items_total"] > 0 and sg["awaiting_approval"] is False      # (also du_lieu_day_du: the fake base check)
    assert "zero_warning" not in _summary(a["run_id"]) and _count_alerts(auto.ZERO_WARNING_CODE) == 0
    assert _count_alerts("HOLIDAY_LEARN_HELD") == 1


# ================================================================== 1419-4b: group factor <= 0.01 and the row level
@pytest.mark.parametrize("use, new, listed", [
    (0.05, 0.01, True),                         # > 0.01 -> 0.01: "to zero"
    (0.05, 0.010000000000000004, True),         # the learner's floor exp(log(0.01)) is 0.01 too
    (0.05, 0.011, False),                       # just above the limit
    (0.01, 0.01, False),                        # in use at the floor already
    (0.0, 0.01, False),                         # 0 -> 0.01
    (0.01, 0.0, False),                         # 0.01 -> 0: both "zero"
    (0.0101, 0.005, True),
])
def test_group_factor_at_or_below_001_counts_as_zero(learned, use, new, listed):
    """Unit on a temporary DB: a GROUP factor > ZERO_FACTOR_MAX (0.01) in use and <= 0.01 new is listed with its value."""
    _calendar()
    _store([zero_group(learned, ALL_K3, use)], "HLR-USE", "DONE")
    _store([zero_group(learned, ALL_K3, new)], "HLR-NEW", "HELD")
    z = _zf()
    assert bool(z) is listed
    if listed:
        assert len(z) == 1 and z[0]["moi"] == pytest.approx(new) and z[0]["truoc"] == pytest.approx(use)
        assert auto._zero_text(z[0]).endswith(f"-> {new:g}")


def test_constants_of_1419_4b():
    from app.holiday import learn as hl
    assert auto.ZERO_FACTOR_MAX == hl.LOG_FLOOR == 0.01 and auto.ZERO_ROW_MIN == 2
    assert auto.ZERO_FACTOR_EPS < 1e-6


def test_sku_multiplier_small_but_above_zero_is_not_listed(learned):
    """The <= 0.01 rule is for GROUP factors only (owner decision); a SKU multiplier is listed at exactly 0 (the
    learner clamps it to [0.2; 5])."""
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(learned, SKU0_PRE, 0.005)], "HLR-NEW", "HELD")
    assert _zf() == []


class _FH:
    """Stub of adjust.Holiday for scan(zrows=...): the factor used per (sku, day) (1.0 elsewhere), the window of ONE
    type on the days of `win` ({day: k})."""
    def __init__(self, f=None, win=None, t=T):
        self.f, self.win, self._types = f or {}, win or {}, [t]

    def prepare(self, keys):
        pass

    def lookup(self, fc, sku, td):
        return (self.f.get((sku, td), 1.0),)

    def _calc(self, td, keys):
        k = self.win.get(td)
        return ([float("nan") if k is None else k], [k is not None], None, [0 if k is not None else -1])


D1, D2, D3 = (tpe.TODAY + timedelta(days=i) for i in range(3))
HDR = ("sku_code", "fc_code", "target_date", "forecast_source", "forecast_used", "fallback_reason", "raw_value")


def _xlsx(tmp_path, rows, name="f.xlsx"):
    """A fake official workbook (one DU_BAO_ sheet, the columns scan needs) written with openpyxl; a row = (sku, day,
    raw) of the model, or (sku, day, raw, source, reason)."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "DU_BAO_F0"
    ws.append(HDR)
    for r in rows:
        sku, td, raw = r[:3]
        src, reason = (r[3], r[4]) if len(r) > 3 else ("LIGHTGBM", None)
        ws.append((sku, "F0", td, src, 0, reason, raw))
    p = tmp_path / name
    wb.save(p)
    return p


def _rows(tmp_path, rows, new_f, old_f=None, win=None, off=frozenset(), exempt=None):
    """scan() of the fake workbook with [new, in use] stubs (old_f None = no run in use: x1.0); returns the zrows acc."""
    win = {D2: -2, D3: -1} if win is None else win
    z = auto.zero_rows_acc(off, exempt)
    acc = auto.scan(_xlsx(tmp_path, rows), [_FH(new_f, win), None if old_f is None else _FH(old_f, win)], zrows=z)
    assert acc["zrows"] is z
    return z


def _c(z, t=T):
    return z["types"].get(t, dict.fromkeys(auto.ZERO_ROW_KEYS, 0))


@pytest.mark.parametrize("name, raw, f_old, f_new, key", [
    ("3 -> 0 held", 3.0, 1.0, 0.0, "rows_hold"),
    ("in use exactly 2 (raw 1.5) -> 0 held", 1.5, 1.0, 0.0, "rows_hold"),
    ("raw 1.99 rounds UP to 2 in use: held (the threshold is on the rounded number)", 1.99, 1.0, 0.0, "rows_hold"),
    ("in use 1 (1.99 x 0.5 = 0.995 -> 1) -> 0: counted, not held", 1.99, 0.5, 0.0, "rows_1_to_0"),
    ("a small factor that rounds the row to 0 (< 0.2) holds too", 3.0, 1.0, 0.06, "rows_hold"),
    ("0 -> up counted (0.15 -> 0; x2 = 0.3 -> 1)", 0.15, 1.0, 2.0, "rows_0_to_up"),
    ("no change", 3.0, 1.0, 1.0, None),
    ("0 -> 0", 0.1, 1.0, 1.0, None),
])
def test_row_level_rule(tmp_path, name, raw, f_old, f_new, key):
    """Unit (fake workbook, stub factors): one model row of 02/02 inside the window; the rounding is pe._roundup."""
    z = _rows(tmp_path, [("S1", D2, raw)], {("S1", D2): f_new}, {("S1", D2): f_old})
    c = _c(z)
    assert c["rows_total_model"] == 1, name
    for k in ("rows_hold", "rows_1_to_0", "rows_0_to_up", "rows_exempt"):
        assert c[k] == (1 if k == key else 0), (name, k)
    assert len(z["held"]) == (1 if key == "rows_hold" else 0)


def test_held_row_example_and_what_is_not_counted(tmp_path):
    rows = [("S1", D2, 3.0),                                        # held
            ("S2", D1, 3.0),                                        # outside every window: not counted
            ("S3", D2, 3.0, "AVG_DEMAND", None),                    # not a model row
            ("S4", D2, 3.0, "LIGHTGBM", "NGOAI_PHAM_VI_GAN_0"),     # not a model row
            ("S5", D3, 4.0, "LIGHTGBM", "DUNG_SO_LAN_CHAY_TRUOC")]  # a model row (previous run): held
    z = _rows(tmp_path, rows, {("S1", D2): 0.0, ("S2", D1): 0.0, ("S3", D2): 0.0, ("S4", D2): 0.0, ("S5", D3): 0.0}, {})
    c = _c(z)
    assert c["rows_total_model"] == 2 and c["rows_hold"] == 2
    assert z["held"][0] == {"cap": "dong", "holiday_type": T, "fc_id": "F0", "sku_id": "S1", "day": str(D2), "k": -2,
                            "truoc": 3.0, "moi": 0.0}
    assert z["held"][1]["k"] == -1 and z["held"][1]["sku_id"] == "S5"
    assert auto._zero_text(z["held"][0]) == f"dong {T} fc=F0 sku=S1 ngay {D2} (k=-2): 3 -> 0"


def test_no_run_in_use_is_x1_and_the_rule_is_the_same(tmp_path):
    """First learning: in use = roundup(raw) (x1.0); 3 -> 0 held, 1 -> 0 counted."""
    z = _rows(tmp_path, [("S1", D2, 3.0), ("S2", D2, 0.9)], {("S1", D2): 0.0, ("S2", D2): 0.0}, None)
    c = _c(z)
    assert (c["rows_hold"], c["rows_1_to_0"], c["rows_total_model"]) == (1, 1, 2)
    assert z["held"][0]["truoc"] == 3.0


def test_first_learning_exempts_the_days_whose_actual_was_zero(tmp_path):
    seen = []

    def exempt(t, k):
        seen.append((t, k))
        return k == -2
    z = _rows(tmp_path, [("S1", D2, 3.0), ("S2", D2, 5.0), ("S1", D3, 3.0)],
              {("S1", D2): 0.0, ("S2", D2): 0.0, ("S1", D3): 0.0}, None, exempt=exempt)
    c = _c(z)
    assert (c["rows_exempt"], c["rows_hold"]) == (2, 1) and z["held"][0]["day"] == str(D3)
    assert sorted(seen) == [(T, -2), (T, -1)]                         # asked once per day (cached), not per row


def test_switched_off_type_rows_are_skipped(tmp_path):
    z = _rows(tmp_path, [("S1", D2, 3.0)], {("S1", D2): 0.0}, {}, off=adjust.parse_disabled(T))
    assert z["types"] == {} and z["held"] == []


def test_held_examples_are_capped_but_counted(tmp_path):
    rows = [(f"S{i}", D2, 3.0) for i in range(auto.ZERO_MAX + 25)]
    z = _rows(tmp_path, rows, {(f"S{i}", D2): 0.0 for i in range(auto.ZERO_MAX + 25)}, {})
    assert _c(z)["rows_hold"] == auto.ZERO_MAX + 25 and len(z["held"]) == auto.ZERO_MAX


def test_scan_without_zrows_and_totals_are_unchanged(tmp_path):
    """The row tally changes no total: the same file and stubs give the same days with and without zrows."""
    p = _xlsx(tmp_path, [("S1", D2, 3.0), ("S2", D3, 1.5), ("S3", D1, 2.0, "AVG_DEMAND", None)])
    hs = [_FH({("S1", D2): 0.0}, {D2: -2, D3: -1}), _FH({}, {D2: -2, D3: -1})]
    a = auto.scan(p, hs)
    b = auto.scan(p, hs, zrows=auto.zero_rows_acc())
    assert a["days"] == b["days"] and "zrows" not in a
    assert auto.scan(p, hs[:1], zrows=auto.zero_rows_acc())["zrows"]["types"] == {}   # one Holiday: nothing to compare


def test_zero_rows_view_totals_types_and_days_beyond_the_file():
    z = auto.zero_rows_acc()
    z["types"] = {T: {**dict.fromkeys(auto.ZERO_ROW_KEYS, 0), "rows_total_model": 9, "rows_hold": 1, "rows_1_to_0": 3},
                  TD: {**dict.fromkeys(auto.ZERO_ROW_KEYS, 0), "rows_total_model": 4, "rows_0_to_up": 2}}
    ch = [_ch(method="file"), _ch(day="2027-02-03", method="thay_the"), _ch(day="2027-02-03", method="thay_the", t=TD),
          _ch(day="2027-02-09", method="khong_kiem_duoc")]
    v = auto._zero_rows_view(z, ch)
    assert (v["rows_total_model"], v["rows_hold"], v["rows_1_to_0"], v["rows_0_to_up"], v["rows_exempt"]) == (13, 1, 3, 2, 0)
    assert v["types"][T]["rows_1_to_0"] == 3 and v["types"][TD]["rows_0_to_up"] == 2
    assert v["days_beyond_file"] == 2 and v["min_in_use"] == 2
    assert auto._zero_rows_view(None, ch) is None
    json.dumps(v, allow_nan=False)


def test_gate_view_carries_the_row_counters():
    assert auto._gate_view({})["zero_rows"] is None                                   # a record before 1419-4b
    zr = {"rows_hold": 0, "rows_1_to_0": 5, "rows_0_to_up": 1, "types": {}}
    assert auto._gate_view({"zero_rows": zr})["zero_rows"] == zr


def _one_row_case(learned, monkeypatch, raw_of):
    """The run in use = learned; the new run = every group factor of k=-2 at 0.02 (> 0.01: NOT the factor level) and the
    PRE multiplier of S0000 at 0.2 (the learner's lower clamp, not 0): with reduction_strength 0.25 its factor used is
    (0.02 x 0.2) ** 0.25 ~ 0.25. The workbook: model rows only, raw 1000 (never 0) except S0000 x F0 of 02/02 whose raw
    is raw_of(f_in_use, f_new)."""
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([zero_sku(zero_group(learned, ALL_K_2, 0.02), SKU0_PRE, 0.2)], "HLR-NEW", "CHECKING")
    conn = db.connect()
    try:
        st, cal = auto.settings(conn), adjust.read_calendar(conn)
        f_old = auto._holiday(conn, "HLR-USE", cal, PE_TODAY, st).lookup("F0", "S0000", tpe.DAYS[2])[0]
        f_new = auto._holiday(conn, "HLR-NEW", cal, PE_TODAY, st).lookup("F0", "S0000", tpe.DAYS[2])[0]
    finally:
        conn.close()
    raw = raw_of(f_old, f_new)

    def rows(fc):
        return [tpe._row(f"S{2 * j + (0 if fc == 'F0' else 1):04d}", fc, td, h, "M",
                         raw if (fc, j, td) == ("F0", 0, tpe.DAYS[2]) else 1000.0)
                for j in range(tpe.N_SKU) for h, td in enumerate(tpe.DAYS, start=1)]
    monkeypatch.setattr(tpe, "_official_rows", rows)
    return f_old, f_new


def test_gate_holds_on_one_row_3_to_0_and_never_applies_it_by_itself(tmp_path, learned, monkeypatch):
    """Integration with fakes: ONE row of the file at 2 in use and 0 new (group factor 0.02 above 0.01, multiplier 0.2
    above 0, the day total stays above 0): he_so_ve_0 fails on the row alone, the run is HELD (not applied by itself), the entry is listed."""
    f_old, f_new = _one_row_case(learned, monkeypatch, lambda fo, fn: 1.05 / fo)
    assert 1.05 * f_new / f_old < 0.2                                  # precondition: the new number rounds to 0
    g = _gate(tmp_path)
    zr = g["zero_rows"]
    assert zr["rows_hold"] == 1 and zr["types"][T]["rows_hold"] == 1
    assert _zf() == []                                                 # nothing at the factor level
    assert not any(z["cap"] == "tong_ngay" for z in g["zero_items"])   # nor at the day level
    assert [(z["cap"], z["sku_id"], z["fc_id"], z["day"], z["truoc"], z["moi"]) for z in g["zero_items"]] == \
        [("dong", "S0000", "F0", str(tpe.DAYS[2]), 2.0, 0.0)]
    assert g["zero_items_total"] == 1 and ZERO in g["failed"]
    assert g["status"] == "HELD" and g["auto_applied"] is False and _active() == "HLR-USE"
    it = _item(g, ZERO)
    assert "GIU LAI: 0 he so" in it["detail"] and "1 dong dang dung >= 2 ve 0" in it["detail"]
    assert "dong 1->0:" in it["detail"] and "(chi de biet)" in it["detail"]
    assert _summary("HLR-NEW")["gate"]["zero_rows"]["rows_hold"] == 1
    v = next(x for x in auto.runs_view()["items"] if x["run_id"] == "HLR-NEW")["gate"]
    assert v["zero_rows"]["rows_hold"] == 1 and v["zero_items_total"] == 1


def test_gate_a_row_1_to_0_is_only_counted(tmp_path, learned, monkeypatch):
    """The same case with that row at 1 in use (raw 0.9 / factor in use): counted in rows_1_to_0, he_so_ve_0 passes."""
    _one_row_case(learned, monkeypatch, lambda fo, fn: 0.9 / fo)
    g = _gate(tmp_path)
    assert g["zero_rows"]["rows_hold"] == 0 and g["zero_rows"]["rows_1_to_0"] == 1
    assert _item(g, ZERO)["ok"] is True and g["zero_items_total"] == 0
    assert "dong 1->0: 1" in _item(g, ZERO)["detail"]


def test_gate_without_an_excel_has_no_row_counters(tmp_path, learned):
    _calendar()
    _store([learned], "HLR-USE", "DONE")
    _store([learned], "HLR-NEW", "CHECKING")
    g = _gate(tmp_path, official=False)
    assert g.get("zero_rows") is None and "cap dong chua kiem" in _item(g, ZERO)["detail"]
