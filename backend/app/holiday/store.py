"""Holiday effect: store / read the learned factors (learn.LearnedType) in app.db (migration 0014) or in a CSV folder.

DB (write_learned, one transaction): one holiday_learn_runs row (params_json = the run parameters given by the caller,
calendar_json = the calendar rows used, summary_json = per holiday type: window, last_data_day, years, Params, short
diagnostics, the measured factor + n_years of every group-factor row and the SKU x FC of sku_abc without a multiplier
row), holiday_factors (one row per group-factor row; factor = the APPLIED factor, fc_id / abc '' for a level without
them) and holiday_sku_multipliers (one row per FC x SKU x phase with the SKU x FC's ABC class). read_learned rebuilds
the LearnedType list so that learn.apply_factors gives exactly the same result. Nothing here writes a forecast number.

CSV folder (to_csv_dir / from_csv_dir, for the scripts outside the app): group_factors.csv, sku_multipliers.csv (the
columns of scripts/le/validate.py final), sku_abc.csv and learned_meta.json (window, last_data_day, years, Params,
diagnostics). A folder written by validate.py final has no sku_abc.csv / learned_meta.json: from_csv_dir then needs the
calendar (last_data_day = start of the latest learned holiday + its largest observed k) and gives an EMPTY sku_abc
(apply_factors then falls back to the FC level); the LearnedType is flagged diagnostics["csv_fallback"] = True."""
from __future__ import annotations

import dataclasses
import json
import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import learn as hl
from .calendar import norm_type
from .. import db
from ..timeutil import now_iso

STATUS_DONE = "DONE"
# 1.4.18: an AUTOMATIC run is stored CHECKING (never read as active), then DONE (passed the safety gate, holiday/auto.py)
# or HELD (not applied: the previous DONE run stays the active one); UNDONE = a DONE run the owner undid (the previous DONE
# run is active again). Only DONE is ever applied (latest_run).
STATUS_CHECKING, STATUS_HELD, STATUS_UNDONE = "CHECKING", "HELD", "UNDONE"
DEFAULT_SCOPE = "BIGQUERY"
META_FILE = "learned_meta.json"
GROUP_FILE, SKU_FILE, ABC_FILE = "group_factors.csv", "sku_multipliers.csv", "sku_abc.csv"
VALIDATE_DIAG_FILE = "diagnostics_final.json"     # written by scripts/le/validate.py final
DIAG_KEYS = ("n_sku_participating", "n_sku_own", "n_sku_group", "base_check", "base_check_warning",
             "n_series_valid_by_year", "sku_log_corr", "base_check_detail",    # 1420-1: shown with nen_on_dinh
             "frame")         # 1.4.18: [[date_from, date_to, anchor_date | None]] per learned year, only with an anchor


# ------------------------------------------------------------------ calendar rows
def _anchor(r: dict, s: date, e: date) -> date | None:
    """The anchor day of a calendar dict (key anchor_date, migration 0015); None when absent / empty. Outside s .. e ->
    ValueError."""
    v = r.get("anchor_date")
    if v is None or not str(v).strip():
        return None
    a = date.fromisoformat(str(v).strip())
    if not s <= a <= e:
        raise ValueError(f"anchor_date outside the holiday: {r.get('holiday_type')} {s} {e} anchor {a}")
    return a


def calendar_tuples(rows, anchored: bool = False) -> list[tuple]:
    """[(holiday_type, S datetime64[D], L days)] from tuples (type, S, L), dicts of holiday_calendar / the seed CSV
    (holiday_type, date_from, date_to[, anchor_date]) or dicts of validate.read_calendar (type, S, L). Types normalised
    (norm_type). S, L = the break date_from .. date_to (base period, excluded days); anchored=True: for a dict with an
    anchor day S = anchor, L = date_to - anchor + 1 (the frame of k used to learn and apply the factors). A row without
    an anchor gives the same tuple either way."""
    out = []
    for r in rows or []:
        if isinstance(r, dict):
            if "date_from" in r:
                s, e = date.fromisoformat(str(r["date_from"]).strip()), date.fromisoformat(str(r["date_to"]).strip())
                if e < s:
                    raise ValueError(f"date_to before date_from: {r.get('holiday_type')} {s} {e}")
                a = _anchor(r, s, e)
                if anchored and a is not None:
                    s = a
                out.append((norm_type(r["holiday_type"]), np.datetime64(s, "D"), (e - s).days + 1))
            else:
                out.append((norm_type(r["type"]), hl._day(r["S"]), int(r["L"])))
        else:
            t, s, n = r
            out.append((norm_type(t), hl._day(s), int(n)))
    return out


def calendar_dicts(rows) -> list[dict]:
    """JSON form of the calendar rows (holiday_type, date_from, date_to, length; year when given; anchor_date ONLY when
    set, so a calendar without anchors gives the JSON of 1.4.17)."""
    out = []
    for r, (t, s, n) in zip(rows or [], calendar_tuples(rows)):
        d = {"holiday_type": t, "date_from": str(s), "date_to": str(s + hl._td(n - 1)), "length": int(n)}
        if isinstance(r, dict) and r.get("year") not in (None, ""):
            d["year"] = int(r["year"])
        if isinstance(r, dict) and "date_from" in r:
            a = _anchor(r, date.fromisoformat(d["date_from"]), date.fromisoformat(d["date_to"]))
            if a is not None:
                d["anchor_date"] = a.isoformat()
        out.append(d)
    return out


def read_calendar_csv(path) -> list[dict]:
    """The seed calendar CSV (year, holiday_type, date_from, date_to, note[, anchor_date]; UTF-8 with or without BOM).
    A file without the anchor_date column (before 1.4.18) gives the rows of 1.4.17 (no anchor_date key); with it, an
    empty cell = None."""
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    has_anchor = "anchor_date" in df.columns
    rows = []
    for r in df.to_dict("records"):
        row = {"year": int(r["year"]), "holiday_type": norm_type(r["holiday_type"]),
               "date_from": r["date_from"].strip(), "date_to": r["date_to"].strip(), "note": r.get("note", "")}
        if has_anchor:
            row["anchor_date"] = (r["anchor_date"] or "").strip() or None
        rows.append(row)
    calendar_tuples(rows)                                   # validates the days (and the anchor days)
    return rows


# ------------------------------------------------------------------ JSON helpers
def _jnum(x):
    """float for JSON: NaN -> None, +-inf -> 'inf' / '-inf' (strict JSON, decoded by _unum)."""
    if x is None:
        return None
    f = float(x)
    if math.isnan(f):
        return None
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return f


def _unum(x) -> float:
    return float("nan") if x is None else float(x)          # 'inf' / '-inf' parse as float


def _params_json(p: hl.Params) -> dict:
    return {k: (_jnum(v) if isinstance(v, float) else v) for k, v in dataclasses.asdict(p).items()}


def _params_from(d: dict | None) -> hl.Params:
    if not d:
        return hl.Params()
    default = hl.Params()
    names = {f.name for f in dataclasses.fields(hl.Params)}
    return hl.Params(**{k: (_unum(v) if isinstance(getattr(default, k), float) else v)
                        for k, v in d.items() if k in names})


def _jsafe(x):
    """Diagnostics made strict-JSON safe (numpy scalars, NaN / inf as in _jnum, tuples as lists)."""
    if isinstance(x, dict):
        return {str(k): _jsafe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsafe(v) for v in x]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return _jnum(x)
    return x


def _txt(v) -> str:
    """'' for a missing level key (None / NaN), else the text."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    return str(v)


def _opt(v):
    return None if v in ("", None) else v


def _type_meta(lt: hl.LearnedType) -> dict:
    return {"holiday_type": lt.holiday_type, "window": list(lt.window) if lt.window is not None else None,
            "last_data_day": str(np.datetime64(lt.last_data_day, "D")), "years": [int(y) for y in lt.years],
            "params": _params_json(lt.params),
            "diagnostics": _jsafe({k: lt.diagnostics[k] for k in DIAG_KEYS if k in lt.diagnostics})}


def _group_frame(gf: pd.DataFrame) -> pd.DataFrame:
    """group_factors in the dtypes of learn_type (missing fc_id / abc = None)."""
    gf = gf.copy()
    for c in ("fc_id", "abc"):
        gf[c] = np.array([_opt(_txt(v)) for v in gf[c]], dtype=object)
    gf["holiday_type"] = gf["holiday_type"].astype(object)
    gf["level"] = gf["level"].astype(object)
    gf["confidence"] = gf["confidence"].astype(object)
    gf["rel_day"] = gf["rel_day"].astype(np.int64)
    for c in ("factor", "applied_factor", "base_units"):
        gf[c] = gf[c].astype(np.float64)
    gf["n_series"] = gf["n_series"].astype(np.int64)
    gf["n_years"] = gf["n_years"].astype(np.int64)
    gf["in_window"] = gf["in_window"].astype(bool)
    return gf[hl.GROUP_COLS].reset_index(drop=True)


def _sku_frame(sm: pd.DataFrame) -> pd.DataFrame:
    if not len(sm):
        return pd.DataFrame(columns=hl.SKU_COLS)
    sm = sm.copy()
    for c in ("holiday_type", "fc_id", "sku_id", "phase"):
        sm[c] = sm[c].astype(object)
    sm["multiplier"] = sm["multiplier"].astype(np.float64)
    sm["base_units"] = sm["base_units"].astype(np.float64)
    sm["own_level"] = sm["own_level"].astype(bool)
    return sm[hl.SKU_COLS].reset_index(drop=True)


def _abc_frame(rows) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["fc_id", "sku_id", "abc"])
    for c in df.columns:
        df[c] = df[c].astype(object)
    return df.sort_values(["fc_id", "sku_id"], kind="stable").reset_index(drop=True)


# ------------------------------------------------------------------ DB
def write_learned(conn, run_id: str, scope_key: str, learned: list, calendar_rows, params: dict, *,
                  started_at: str | None = None, replace_running: bool = False, status: str = STATUS_DONE,
                  extra_summary: dict | None = None) -> dict:
    """Store one learning run (see the module docstring) in ONE transaction; returns the counts written. A run_id
    that exists already -> sqlite3.IntegrityError, nothing written. A group factor or a SKU multiplier that is not a
    finite number is refused (ValueError) - never stored as 0. replace_running: the RUNNING row of the same run_id
    (holiday/job.py) is deleted in the SAME transaction as the inserts (a process killed in between leaves either the
    RUNNING row or the whole DONE run, never no row). 1.4.18: status (DONE, or CHECKING for an automatic run before its
    safety gate); extra_summary: more keys of summary_json written in the same transaction (e.g. "ceiling")."""
    scope = scope_key or DEFAULT_SCOPE
    types = [lt.holiday_type for lt in learned]
    if len(set(types)) != len(types):
        raise ValueError(f"two learned results of the same holiday type: {types}")
    summary, f_rows, m_rows = {"types": []}, [], []
    for lt in learned:
        meta = _type_meta(lt)
        gf = lt.group_factors
        applied = gf["applied_factor"].to_numpy(dtype=np.float64)
        if not np.isfinite(applied).all():
            raise ValueError(f"{lt.holiday_type}: applied factor not a finite number")
        meta["measured"] = [[_txt(lv), _txt(fc), _txt(a), int(k), _jnum(f), int(ny)]
                            for lv, fc, a, k, f, ny in zip(gf["level"], gf["fc_id"], gf["abc"], gf["rel_day"],
                                                           gf["factor"], gf["n_years"])]
        for lv, fc, a, k, f, bu, ns, conf, inw in zip(gf["level"], gf["fc_id"], gf["abc"], gf["rel_day"], applied,
                                                      gf["base_units"], gf["n_series"], gf["confidence"],
                                                      gf["in_window"]):
            f_rows.append((run_id, scope, lt.holiday_type, _txt(lv), _txt(fc), _txt(a), int(k), float(f),
                           float(bu), int(ns), _txt(conf), 1 if bool(inw) else 0))
        abc = {(str(f), str(s)): str(a) for f, s, a in zip(lt.sku_abc["fc_id"], lt.sku_abc["sku_id"],
                                                           lt.sku_abc["abc"])}
        sm = lt.sku_multipliers
        if len(sm) and not np.isfinite(sm["multiplier"].to_numpy(dtype=np.float64)).all():
            raise ValueError(f"{lt.holiday_type}: SKU multiplier not a finite number")
        with_mult = set()
        for fc, sku, ph, m, bu, own in zip(sm["fc_id"], sm["sku_id"], sm["phase"], sm["multiplier"],
                                           sm["base_units"], sm["own_level"]):
            key = (str(fc), str(sku))
            with_mult.add(key)
            m_rows.append((run_id, scope, lt.holiday_type, key[0], key[1], str(ph), float(m), float(bu),
                           1 if bool(own) else 0, abc.get(key, "")))
        meta["sku_abc_extra"] = [[f, s, a] for (f, s), a in sorted(abc.items()) if (f, s) not in with_mult]
        summary["types"].append(meta)
    for k, v in (extra_summary or {}).items():
        if k != "types":
            summary[k] = _jsafe(v)
    at = started_at or now_iso()
    with db.tx(conn) as c:
        if replace_running:
            c.execute("DELETE FROM holiday_learn_runs WHERE run_id=? AND status='RUNNING'", (run_id,))
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, finished_at, status, scope_key, params_json, "
                  "summary_json, calendar_json) VALUES (?,?,?,?,?,?,?,?)",
                  (run_id, at, now_iso(), status, scope, json.dumps(_jsafe(params or {}), ensure_ascii=False),
                   json.dumps(summary, ensure_ascii=False, allow_nan=False),
                   json.dumps(calendar_dicts(calendar_rows), ensure_ascii=False)))
        c.executemany("INSERT INTO holiday_factors(run_id, scope_key, holiday_type, level, fc_id, abc, rel_day, "
                      "factor, base_units, n_series, confidence, in_window) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", f_rows)
        c.executemany("INSERT INTO holiday_sku_multipliers(run_id, scope_key, holiday_type, fc_id, sku_id, phase, "
                      "multiplier, base_units, own_level, abc) VALUES (?,?,?,?,?,?,?,?,?,?)", m_rows)
    return {"run_id": run_id, "scope_key": scope, "types": types, "n_factors": len(f_rows),
            "n_sku_multipliers": len(m_rows)}


def read_learned(conn, run_id: str) -> list:
    """The LearnedType list of a stored run (types in the stored order); [] for an unknown run_id."""
    run = db.one(conn, "SELECT scope_key, summary_json FROM holiday_learn_runs WHERE run_id=?", (run_id,))
    if run is None:
        return []
    scope = run["scope_key"]
    out = []
    for meta in json.loads(run["summary_json"]).get("types", []):
        t = meta["holiday_type"]
        fr = pd.DataFrame(db.rows(conn, "SELECT level, fc_id, abc, rel_day, factor AS applied_factor, base_units, "
                                        "n_series, confidence, in_window FROM holiday_factors "
                                        "WHERE run_id=? AND scope_key=? AND holiday_type=?", (run_id, scope, t)),
                          columns=["level", "fc_id", "abc", "rel_day", "applied_factor", "base_units", "n_series",
                                   "confidence", "in_window"])
        ms = pd.DataFrame(meta.get("measured", []), columns=["level", "fc_id", "abc", "rel_day", "factor", "n_years"])
        ms["factor"] = [_unum(v) for v in ms["factor"]]
        gf = fr.merge(ms, how="left", on=["level", "fc_id", "abc", "rel_day"])
        gf["n_years"] = gf["n_years"].fillna(0)
        gf["holiday_type"] = t
        lv = {x: i for i, x in enumerate(hl.LEVELS)}
        gf = gf.assign(_lv=gf["level"].map(lv)).sort_values(["_lv", "fc_id", "abc", "rel_day"], kind="stable")
        gf = _group_frame(gf)
        mr = db.rows(conn, "SELECT fc_id, sku_id, phase, multiplier, base_units, own_level, abc FROM "
                           "holiday_sku_multipliers WHERE run_id=? AND scope_key=? AND holiday_type=? "
                           "ORDER BY fc_id, sku_id, phase", (run_id, scope, t))
        sm = _sku_frame(pd.DataFrame([{**r, "holiday_type": t} for r in mr], columns=hl.SKU_COLS + ["abc"])
                        if mr else pd.DataFrame(columns=hl.SKU_COLS))
        abc_rows = {(r["fc_id"], r["sku_id"]): r["abc"] for r in mr if r["abc"]}
        abc_rows.update({(f, s): a for f, s, a in meta.get("sku_abc_extra", [])})
        out.append(_learned(meta, gf, sm, _abc_frame([[f, s, a] for (f, s), a in abc_rows.items()])))
    return out


def latest_run(conn, scope_key: str = DEFAULT_SCOPE) -> dict | None:
    """The newest DONE run of the scope (run_id, started_at, finished_at, status, scope_key), None without one."""
    return db.one(conn, "SELECT run_id, started_at, finished_at, status, scope_key FROM holiday_learn_runs "
                        "WHERE scope_key=? AND status=? ORDER BY started_at DESC, rowid DESC LIMIT 1",
                  (scope_key, STATUS_DONE))


def run_summary(conn, run_id: str) -> dict:
    """summary_json of a run ({} for an unknown run_id or an unreadable document)."""
    r = conn.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()
    try:
        return json.loads(r[0] or "{}") if r else {}
    except ValueError:
        return {}


# 1.4.18 (K4): the only status changes set_status makes; anything else (e.g. a FAILED row closed meanwhile) is left as
# it is and set_status returns False
TRANSITIONS = {STATUS_CHECKING: (STATUS_DONE, STATUS_HELD), STATUS_HELD: (STATUS_DONE,)}


def set_status(conn, run_id: str, status: str, guard=None, **summary_parts) -> bool:
    """1.4.18: the status of a stored run (CHECKING -> DONE / HELD after the gate, HELD -> DONE when the owner approves)
    and more keys of its summary_json (e.g. "gate", "approve"), in ONE transaction, only for a transition of TRANSITIONS
    (a row closed FAILED by another start is never turned DONE). True when changed. Unknown run -> KeyError.
    guard (A2 round 3): called as guard(c) inside the same transaction once the transition is allowed; it may return
    another status to write instead (it may also change the summary parts passed, e.g. the gate record)."""
    with db.tx(conn) as c:
        r = c.execute("SELECT summary_json, status FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()
        if r is None:
            raise KeyError(run_id)
        if status not in TRANSITIONS.get(r[1], ()):
            return False
        if guard is not None:
            status = guard(c) or status
            if status not in TRANSITIONS.get(r[1], ()):
                return False
        s = json.loads(r[0] or "{}")
        s.update({k: _jsafe(v) for k, v in summary_parts.items()})
        return c.execute("UPDATE holiday_learn_runs SET status=?, summary_json=? WHERE run_id=? AND status=?",
                         (status, json.dumps(s, ensure_ascii=False, allow_nan=False), run_id, r[1])).rowcount == 1


def list_runs(conn, scope_key: str | None = None, limit: int = 50) -> list[dict]:
    """The learning runs, newest first (run_id, started_at, finished_at, status, scope_key, params, summary)."""
    where, args = ("WHERE scope_key=? ", [scope_key]) if scope_key else ("", [])
    rows = db.rows(conn, "SELECT run_id, started_at, finished_at, status, scope_key, params_json, summary_json FROM "
                         f"holiday_learn_runs {where}ORDER BY started_at DESC, rowid DESC LIMIT ?", (*args, int(limit)))
    for r in rows:
        for k in ("params_json", "summary_json"):
            try:
                r[k[:-5]] = json.loads(r.pop(k) or "{}")
            except ValueError:
                r[k[:-5]] = {}
    return rows


def undo_latest(conn, scope_key: str, actor: str = "UI") -> dict:
    """1.4.18: the newest DONE run of the scope becomes UNDONE so that the DONE run before it is applied again (the next
    Excel files). K5: the ONLY DONE run can be undone too: then no learning run is in use and every factor is 1.0
    (active_run_id None). No DONE run -> LookupError (nothing changed). Factors are never deleted."""
    with db.tx(conn) as c:
        done = db.rows(c, "SELECT run_id FROM holiday_learn_runs WHERE scope_key=? AND status=? "
                          "ORDER BY started_at DESC, rowid DESC LIMIT 2", (scope_key, STATUS_DONE))
        if not done:
            raise LookupError("no DONE run")
        cur, prev = done[0]["run_id"], (done[1]["run_id"] if len(done) > 1 else None)
        r = c.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id=?", (cur,)).fetchone()
        s = json.loads(r[0] or "{}")
        s["undo"] = {"at": now_iso(), "by": actor, "active_again": prev}
        c.execute("UPDATE holiday_learn_runs SET status=?, summary_json=? WHERE run_id=? AND status=?",
                  (STATUS_UNDONE, json.dumps(s, ensure_ascii=False, allow_nan=False), cur, STATUS_DONE))
    return {"undone_run_id": cur, "active_run_id": prev}


def _learned(meta: dict, gf, sm, abc) -> hl.LearnedType:
    win = meta.get("window")
    diag = dict(meta.get("diagnostics") or {})
    diag["window"] = list(win) if win is not None else None
    return hl.LearnedType(meta["holiday_type"], _params_from(meta.get("params")),
                          tuple(int(x) for x in win) if win is not None else None, gf, sm, abc,
                          np.datetime64(meta["last_data_day"], "D"), [int(y) for y in meta.get("years", [])], diag)


# ------------------------------------------------------------------ CSV folder
def to_csv_dir(learned: list, folder) -> list[Path]:
    """Write the CSV folder (UTF-8 with BOM, like scripts/le/validate.py); returns the files written."""
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    gfs = [lt.group_factors[hl.GROUP_COLS] for lt in learned]
    sms = [lt.sku_multipliers[hl.SKU_COLS] for lt in learned if len(lt.sku_multipliers)]
    abcs = [lt.sku_abc[["fc_id", "sku_id", "abc"]].assign(holiday_type=lt.holiday_type) for lt in learned]
    files = [out / GROUP_FILE, out / SKU_FILE, out / ABC_FILE, out / META_FILE]
    (pd.concat(gfs, ignore_index=True) if gfs else pd.DataFrame(columns=hl.GROUP_COLS)) \
        .to_csv(files[0], index=False, encoding="utf-8-sig")
    (pd.concat(sms, ignore_index=True) if sms else pd.DataFrame(columns=hl.SKU_COLS)) \
        .to_csv(files[1], index=False, encoding="utf-8-sig")
    (pd.concat(abcs, ignore_index=True)[["holiday_type", "fc_id", "sku_id", "abc"]] if abcs
     else pd.DataFrame(columns=["holiday_type", "fc_id", "sku_id", "abc"])).to_csv(files[2], index=False,
                                                                                   encoding="utf-8-sig")
    files[3].write_text(json.dumps({"types": [_type_meta(lt) for lt in learned]}, ensure_ascii=False, indent=2,
                                   allow_nan=False), encoding="utf-8", newline="\n")
    return files


def _read_csv(path: Path) -> pd.DataFrame:
    # every column as text, no "NA" / "NULL" guessing (an SKU code may be "NA"); numbers converted by the caller
    return pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)


def _gf_from_csv(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["holiday_type"] = [norm_type(x) for x in df["holiday_type"]]
    for c in ("factor", "applied_factor", "base_units"):
        df[c] = pd.to_numeric(df[c].replace("", np.nan), errors="raise").astype(np.float64)
    for c in ("rel_day", "n_series", "n_years"):
        df[c] = pd.to_numeric(df[c], errors="raise").astype(np.int64)
    df["in_window"] = df["in_window"].map(lambda v: str(v).strip().lower() in ("true", "1"))
    return df


def from_csv_dir(folder, calendar_rows=None) -> list:
    """The LearnedType list of a CSV folder (to_csv_dir, or scripts/le/validate.py final: see the module docstring;
    that form needs calendar_rows)."""
    src = Path(folder)
    gfa = _gf_from_csv(_read_csv(src / GROUP_FILE))
    sma = _read_csv(src / SKU_FILE) if (src / SKU_FILE).exists() else pd.DataFrame(columns=hl.SKU_COLS)
    if len(sma):
        sma["holiday_type"] = [norm_type(x) for x in sma["holiday_type"]]
        for c in ("multiplier", "base_units"):
            sma[c] = pd.to_numeric(sma[c], errors="raise").astype(np.float64)
        if not np.isfinite(sma["multiplier"].to_numpy()).all():
            raise ValueError(f"{src / SKU_FILE}: SKU multiplier not a finite number")
        sma["own_level"] = sma["own_level"].map(lambda v: str(v).strip().lower() in ("true", "1"))
    if (src / META_FILE).exists():
        metas = json.loads((src / META_FILE).read_text(encoding="utf-8"))["types"]
        abca = _read_csv(src / ABC_FILE)
        abca["holiday_type"] = [norm_type(x) for x in abca["holiday_type"]]
        fallback = False
    else:
        metas, abca, fallback = _validate_metas(src, gfa, calendar_rows), None, True
    out = []
    for meta in metas:
        t = norm_type(meta["holiday_type"])
        meta = {**meta, "holiday_type": t}
        gf = _group_frame(gfa[gfa["holiday_type"] == t])
        sm = _sku_frame(sma[sma["holiday_type"] == t]) if len(sma) else _sku_frame(sma)
        if abca is not None:
            ab = abca[abca["holiday_type"] == t]
            abc = _abc_frame(ab[["fc_id", "sku_id", "abc"]].values.tolist())
        else:
            abc = _abc_frame([])
        lt = _learned(meta, gf, sm, abc)
        if fallback:
            lt.diagnostics["csv_fallback"] = True
        out.append(lt)
    return out


def _validate_metas(src: Path, gfa: pd.DataFrame, calendar_rows) -> list[dict]:
    """Metadata of a validate.py final folder: window from diagnostics_final.json (else the in-window ALL rows),
    years from it, last_data_day = start of the latest learned holiday + the largest observed k (needs the calendar)."""
    if calendar_rows is None:
        raise ValueError(f"{src}: no {META_FILE}; the calendar is needed to read a validate.py folder")
    cal = calendar_tuples(calendar_rows)
    diag_path = src / VALIDATE_DIAG_FILE
    diag = json.loads(diag_path.read_text(encoding="utf-8")) if diag_path.exists() else {}
    diag = {norm_type(k): v for k, v in diag.items()}
    metas = []
    for t in dict.fromkeys(gfa["holiday_type"]):
        g = gfa[gfa["holiday_type"] == t]
        d = diag.get(t, {})
        if "window" in d:
            win = d["window"]
        else:
            al = g[(g["level"] == "ALL") & g["in_window"]]
            win = [int(al["rel_day"].min()), int(al["rel_day"].max())] if len(al) else None
        years = [int(y) for y in d.get("years", [])]
        if not years:            # without them the holiday to forecast could be taken for a learned one
            raise ValueError(f"{t}: learned years unknown ({VALIDATE_DIAG_FILE} missing or without 'years')")
        starts = sorted(s for tt, s, _n in cal if tt == t and int(str(s)[:4]) in years)
        if not starts:
            raise ValueError(f"{t}: no calendar row of a learned year")
        last = starts[-1] + hl._td(int(g["rel_day"].max()))
        metas.append({"holiday_type": t, "window": win, "last_data_day": str(last), "years": years,
                      "params": None, "diagnostics": {k: d[k] for k in DIAG_KEYS if k in d}})
    return metas
