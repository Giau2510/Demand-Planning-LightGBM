"""LE2 Tet 2026 backtest scripts (scripts/le/bt_common.py, bt_replay_run.py, bt_score_ab.py, bt_sandbox_load.py):
time gate, checkpoint resume, A/B scoring on a fake selection. No BigQuery, no app.db, no HEAVY_LOCK file."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

LE = Path(__file__).resolve().parents[2] / "scripts" / "le"


def _load(name):
    if str(LE) not in sys.path:
        sys.path.insert(0, str(LE))
    spec = importlib.util.spec_from_file_location(name, LE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bc = _load("bt_common")
rr = _load("bt_replay_run")
sab = _load("bt_score_ab")
sl = _load("bt_sandbox_load")


def T(s):
    return datetime.fromisoformat(s)


# ------------------------------------------------------------------ time gate
@pytest.mark.parametrize("now,eta_min,excel,run", [
    ("2026-12-20 22:00", 30, False, True),
    ("2026-12-20 23:20", 30, False, False),      # would reach 23:40
    ("2026-12-20 23:39", 1, False, True),        # ends exactly at 23:40
    ("2026-12-21 00:10", 5, False, False),       # inside 23:40-00:20
    ("2026-12-21 00:30", 5, False, True),        # ends 00:35, before 00:40
    ("2026-12-21 00:30", 15, False, False),      # would reach 00:40
    ("2026-12-21 05:00", 30, False, False),      # Excel of the day not exported yet
    ("2026-12-21 05:00", 30, True, True),        # Excel exported: free
    ("2026-12-21 11:55", 10, False, False),
    ("2026-12-21 12:00", 30, False, True),       # 12:00 at the latest
    ("2026-12-21 23:00", 50, True, False),       # today's Excel does not open 23:40-00:20
])
def test_gate_decisions(now, eta_min, excel, run):
    ok, wake, why = bc.gate(T(now), eta_min * 60, excel)
    assert ok is run
    assert (wake is None) is run
    if not ok:
        assert wake > T(now)


def test_gate_wake_times():
    ok, wake, why = bc.gate(T("2026-12-20 23:20"), 1800, False)
    assert (ok, wake, why) == (False, T("2026-12-21 00:20"), "NIGHT_2340_0020")
    ok, wake, why = bc.gate(T("2026-12-21 05:00"), 600, False, poll_s=600)
    assert (ok, wake, why) == (False, T("2026-12-21 05:10"), "NIGHT_0040_TO_EXCEL")
    ok, wake, _ = bc.gate(T("2026-12-21 11:55"), 1800, False, poll_s=600)
    assert wake == T("2026-12-21 12:00")
    # a long unit started in the afternoon may not run into the next night
    ok, wake, why = bc.gate(T("2026-12-21 15:00"), 9 * 3600, True)
    assert (ok, why, wake) == (False, "NIGHT_2340_0020", T("2026-12-22 00:20"))


@pytest.mark.parametrize("hm,inside", [("23:44", False), ("23:45", True), ("00:14", True), ("00:15", False),
                                       ("00:44", False), ("00:45", True), ("03:44", True), ("03:45", False)])
def test_hard_window(hm, inside):
    assert bc.in_hard_window(T(f"2026-12-21 {hm}")) is inside


def test_excel_ready(tmp_path):
    d = date(2026, 12, 21)
    assert not bc.excel_ready(tmp_path, d)
    f = tmp_path / "20261221"
    f.mkdir()
    (f / "du_bao_20261221_TAM.xlsx").write_bytes(b"x")
    assert not bc.excel_ready(tmp_path, d)
    (f / "du_bao_20261221_v2.xlsx").write_bytes(b"x")
    assert bc.excel_ready(tmp_path, d)
    assert not bc.excel_ready(tmp_path, d + timedelta(days=1))


def test_refused_sandbox_and_resources():
    assert bc.refused_sbx(Path(r"C:\tmp\sbx"))
    assert bc.refused_sbx(Path(r"D:\Buymed\Lightgbm AI\data\runtime\x"))
    assert bc.refused_sbx(Path(r"D:\Buymed\Lightgbm AI\backups\x"))
    assert bc.refused_sbx(Path(r"D:\Buymed\tmp\le_bt_sbx")) is None
    ok = {"free_gib": 40.0, "ram_free": 4000, "ac": True}
    assert bc.resource_block(Path("D:/x"), readings=ok) is None
    assert bc.resource_block(Path("D:/x"), readings={**ok, "free_gib": 37.9}).startswith("DISK_LOW")
    assert bc.resource_block(Path("D:/x"), readings={**ok, "ram_free": 3000}).startswith("RAM_LOW")
    assert bc.resource_block(Path("D:/x"), readings={**ok, "ac": False}).startswith("ON_BATTERY")
    assert bc.resource_block(Path("D:/x"), readings={**ok, "ac": None}) is None


def test_no_new_unit_after_env(monkeypatch):
    ok = {"free_gib": 60.0, "ram_free": 4000, "ac": True}
    monkeypatch.delenv("BT_NO_NEW_UNIT_AFTER", raising=False)
    assert bc.no_new_unit_after() is None
    monkeypatch.setenv("BT_NO_NEW_UNIT_AFTER", "2000-01-01 00:00")          # already past
    assert bc.no_new_unit_after() == datetime(2000, 1, 1, 0, 0)
    assert bc.resource_block(Path("D:/x"), readings=ok).startswith("STOP_AT")
    monkeypatch.setenv("BT_NO_NEW_UNIT_AFTER", "2999-01-01 00:00")          # far future
    assert bc.resource_block(Path("D:/x"), readings=ok) is None


# ------------------------------------------------------------------ plan + checkpoint
def test_plan_units_tet_range():
    u = rr.plan_units(date(2026, 1, 11), date(2026, 2, 19))
    kinds = pd.Series([x.split(":")[0] for x in u]).value_counts().to_dict()
    assert kinds == {"train": 33, "cand": 74, "sel": 40}
    assert u[0] == "train:2025-12-08:MOC" and u[3] == "cand:2025-12-08"
    # every selection comes after its own candidates and after the candidates of the 34 days before
    pos = {x: i for i, x in enumerate(u)}
    for x in u:
        if x.startswith("sel:"):
            d = date.fromisoformat(x[4:])
            assert all(pos[f"cand:{d - timedelta(days=k)}"] < pos[x] for k in range(0, 35))
            o = rr.origin_of(d)
            assert all(pos[f"train:{o}:{m}"] < pos[x] for m in rr.TRAIN_ORDER)


class FakeClock:
    def __init__(self, start):
        self.t = start

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


class FakeLock:
    def __init__(self):
        self.log = []

    def acquire(self, step):
        self.log.append(("acquire", step))

    def release(self):
        self.log.append(("release",))


def test_checkpoint_resume(tmp_path):
    units = ["train:2025-12-08:MOC", "cand:2025-12-08", "sel:2026-01-11", "sel:2026-01-12"]
    ck = tmp_path / "checkpoint.json"
    clock = FakeClock(T("2026-12-21 13:00"))
    ran = []

    def boom(u):
        if u == "sel:2026-01-11":
            raise RuntimeError("process stopped")
        ran.append(u)

    with pytest.raises(RuntimeError):
        rr.run_units(units, ck, boom, clock=clock, sleep=clock.sleep)
    assert bc.read_json(ck)["done"] == units[:2]
    ran.clear()
    out = rr.run_units(units, ck, ran.append, clock=clock, sleep=clock.sleep)
    assert ran == units[2:]
    assert out["done"] == units
    ran.clear()
    rr.run_units(units, ck, ran.append, clock=clock, sleep=clock.sleep)
    assert ran == []                               # nothing done twice


def test_gate_sleeps_releases_lock_and_continues(tmp_path):
    clock = FakeClock(T("2026-12-21 00:39"))     # a 150 s unit would reach 00:40
    lock, freed, ran = FakeLock(), [], []
    excel = {"ready": False}

    def sleep(s):
        clock.sleep(s)
        if clock.t >= T("2026-12-21 06:40"):
            excel["ready"] = True              # the day's Excel appears at 06:40

    rr.run_units(["cand:2025-12-08"], tmp_path / "c.json", lambda u: ran.append((u, clock.t)), clock=clock,
                 sleep=sleep, excel_ready=lambda d: excel["ready"], lock=lock, on_sleep=lambda: freed.append(1))
    assert ran and ran[0][1] >= T("2026-12-21 06:40")
    assert lock.log[0] == ("release",) and ("acquire", "cand:2025-12-08") in lock.log
    assert freed


def test_resource_stop_and_retry(tmp_path):
    ck = tmp_path / "c.json"
    clock, lock = FakeClock(T("2026-12-21 13:00")), FakeLock()
    with pytest.raises(rr.Stop):
        rr.run_units(["cand:2025-12-08"], ck, lambda u: None, clock=clock, sleep=clock.sleep,
                     resources=lambda: "DISK_LOW: x", lock=lock)
    assert bc.read_json(ck)["stops"][0]["reason"] == "DISK_LOW: x" and lock.log[-1] == ("release",)
    calls = []

    def once(u):
        calls.append(u)
        if len(calls) == 1:
            raise rr.Retry("production window")

    out = rr.run_units(["train:2025-12-08:MOC"], ck, once, clock=clock, sleep=clock.sleep, lock=lock)
    assert calls == ["train:2025-12-08:MOC"] * 2 and out["done"] == ["train:2025-12-08:MOC"]


# ------------------------------------------------------------------ A / B scoring on a fake selection
def _sel(d, raws, sku="S1", fc="BD"):
    return pd.DataFrame({"sku_code": sku, "fc_code": fc, "horizon": range(1, 8), "target_date":
                         [str(d + timedelta(days=h)) for h in range(7)], "raw_value": raws,
                         "model_used": "MOC", "ok": True, "published": sab.roundup(np.array(raws)),
                         "forecast_date": str(d)})


def test_expand_cells_rows20():
    d = date(2026, 2, 1)
    c = sab.expand_cells(_sel(d, [0.1, 1.2, 2.0, 3.5, 0.0, 5.0, 6.01]), date(2026, 1, 1), date(2026, 3, 1))
    assert len(c) == 20 and list(c["horizon"]) == list(range(1, 21))
    by = c.set_index("horizon")
    assert by.loc[1, "A"] == 0 and by.loc[2, "A"] == 2 and by.loc[4, "A"] == 4 and by.loc[7, "A"] == 7
    assert by.loc[8, "raw"] == 0.1 and by.loc[9, "A"] == 2 and by.loc[20, "raw"] == 5.0     # (h-1) mod 7 + 1
    assert by.loc[20, "target_date"] == "2026-02-20"
    c2 = sab.expand_cells(_sel(d, [1.0] * 7), date(2026, 2, 5), date(2026, 2, 6))
    assert list(c2["horizon"]) == [5, 6] and list(c2["target_date"]) == ["2026-02-05", "2026-02-06"]


def test_score_a_b(tmp_path):
    d = date(2026, 2, 10)
    sel = _sel(d, [2.0] * 7).assign(raw_value=[2.0] * 7)
    sel["published"] = 2.0
    p = tmp_path / "sel"
    p.mkdir()
    sel.to_parquet(p / f"sel_{d}.parquet", index=False)
    pd.DataFrame({"sku_code": ["S1"], "fc_code": ["BD"], "group_code": ["C"]}).to_parquet(p / f"groups_{d}.parquet")
    t_from, t_to = date(2026, 2, 10), date(2026, 2, 11)       # cells h1 (2026-02-10), h2 (2026-02-11)
    act = pd.DataFrame({"sku_code": ["S1"], "fc_code": ["BD"], "target_date": ["2026-02-10"], "qty": [1.0]})
    opn = pd.DataFrame({"sku_code": ["S1"], "fc_code": ["BD"], "target_date": ["2026-02-10"]})
    fac = {"2026-02-10": 0.4, "2026-02-11": 3.0}

    def fn(cells, dd):
        f = cells["target_date"].map(fac).to_numpy(float)
        return f, np.ones(len(f), dtype=bool)

    res = sab.score(sab.sel_days(p, None), act, opn, {"30": fn}, sab.variants(0.25, 1.5), t_from, t_to)
    s = res["summary"].set_index(["view", "band", "variant"])
    a = s.loc[("all", "1-7", "A")]
    assert (a.n_cells, a.tong_du_bao, a.tong_thuc_te) == (2, 4.0, 1.0)
    # B nguyen: 2*0.4=0.8 -> 1 ; 2*3 = 6 -> 6. mac_dinh: 0.4**0.25 = 0.795 -> 1.59 -> 2 ; min(3, 1.5) -> 3
    assert s.loc[("all", "1-7", "B_nguyen_k30")].tong_du_bao == 7.0
    assert s.loc[("all", "1-7", "B_mac_dinh_k30")].tong_du_bao == 5.0
    # Dung (group C, tolerance 1): A day1 |2-1| = 1 -> DUNG; day2 actual 0, forecast 2 -> not
    assert a.dung == 0.5 and a.dung_s2 == 0.5
    nb = s.loc[("all", "1-7", "B_nguyen_k30")]
    assert nb.dung == 0.5 and nb.WAPE == pytest.approx((0 + 6) / 1.0)
    o = s.loc[("open", "1-7", "A")]
    assert (o.n_cells, o.tong_du_bao) == (1, 2.0)
    assert int(a.du_nang) == 1 and int(a.thieu_nang) == 0
    assert ("all", "8-20", "A") not in s.index                # no target day of h 8..20 in the range


def test_used_factor_matches_app():
    from app.holiday import adjust
    f = np.array([0.0, 0.3, 0.99, 1.0, 1.4, 2.5, np.nan, -1.0])
    got = sab.used_factor(f, 0.25, 1.5)
    want = [1.0 if (v := adjust.used_factor(x, 0.25, 1.5)) is None else v for x in f]
    assert np.allclose(got, want)


def test_sandbox_settings_overrides():
    src = {"bigquery": {"auth_method": "ADC", "oauth_enabled": True, "dataset_id": "ds", "source_table": "t",
                        "history_start_date": "2026-01-01", "maximum_bytes_billed": 20 * 1024 ** 3,
                        "production_enabled": True},
           "sql_sources": {"x": 1}, "general": {"active_source": "DEMO"},
           "daily_forecast": {"openhours_table": "p.d.t", "seller_code": "MEDX", "enabled": True}}
    out = sl.sandbox_settings(src)
    bq = out["bigquery"]
    assert bq["history_start_date"] == "" and bq["maximum_bytes_billed"] == 5 * 1024 ** 3
    assert bq["production_enabled"] is False and out["general"]["active_source"] == "BIGQUERY"
    assert out["_patch"]["data_policy"] == {"window_start_date": "2025-01-08"}
    assert out["_patch"]["sel2_pipeline"]["spike_cleaning"] is False
    assert out["_patch"]["daily_forecast"] == {"openhours_table": "p.d.t", "seller_code": "MEDX"}
    with pytest.raises(SystemExit):
        sl.sandbox_settings({**src, "bigquery": {**src["bigquery"], "auth_method": "SERVICE_ACCOUNT_FILE",
                                                  "oauth_enabled": False}})


def _history(path, bump_2026):
    import sqlite3
    rng = np.random.default_rng(7)
    days = pd.date_range("2024-12-01", "2026-03-01")
    rows = []
    for fc in ("BD", "HN"):
        for i in range(40):
            lam = 3 + i % 5
            for d in days:
                q = rng.poisson(lam * (0.3 if date(2025, 1, 27) <= d.date() <= date(2025, 2, 1) else 1.0))
                if d.year == 2026:
                    q = q * bump_2026
                rows.append((d.strftime("%Y-%m-%d"), fc, f"S{i}", float(q), 1))
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE daily (order_date TEXT, fc_code TEXT, sku_code TEXT, qty REAL, n_orders INTEGER)")
    c.executemany("INSERT INTO daily VALUES (?,?,?,?,?)", rows)
    c.commit()
    c.close()


def test_learn_2025_reads_nothing_after_cutoff(tmp_path):
    cal = tmp_path / "cal.csv"
    cal.write_text("year,holiday_type,date_from,date_to,note\n2025,T\u1ebft \u00c2m l\u1ecbch,2025-01-27,2025-02-01,x\n"
                   "2026,T\u1ebft \u00c2m l\u1ecbch,2026-02-14,2026-02-19,x\n", encoding="utf-8")
    h1, h2 = tmp_path / "h1.sqlite", tmp_path / "h2.sqlite"
    _history(h1, 1)
    _history(h2, 9)                                   # 2026 changed a lot: the factors must not move
    lt1, _, i1 = sab.learn_2025(h1, cal, "T\u1ebft \u00c2m l\u1ecbch", 30.0)
    lt2, rows, i2 = sab.learn_2025(h2, cal, "T\u1ebft \u00c2m l\u1ecbch", 30.0)
    assert i1["cutoff"] == "2025-02-15" and i1["max_day_read"] <= "2025-02-15" and i1["last_data_day"] <= "2025-02-15"
    pd.testing.assert_frame_equal(lt1.group_factors, lt2.group_factors)
    assert lt1.window == lt2.window
    # the factor function of the scoring goes through learn.apply_factors on the cells of a forecast day
    d = date(2026, 2, 5)
    cells = sab.expand_cells(_sel(d, [3.0] * 7, sku="S1", fc="BD"), date(2026, 1, 29), date(2026, 2, 28))
    f, inw = sab.learned_factor_fn(lt1, rows)(cells, d)
    assert len(f) == len(cells) == 20 and np.isfinite(f).all()
    assert (f[~inw] == 1.0).all()
    if lt1.window is not None:
        lo, hi = lt1.window
        k = (pd.to_datetime(cells["target_date"]) - pd.Timestamp("2026-02-14")).dt.days.to_numpy()
        assert (inw == ((k >= lo) & (k <= hi))).all()


# ================================================================== 1.4.19 (1419-3b): machine paths, no fixed D:\Buymed folder
# The defaults are fixed at import time from DF_OPS_* / scripts\ops\ops_config.json, so each case runs a child Python
# (-X utf8, NOT -I: it needs the environment) on a fake tree under tmp_path. No real data, no storage.json, no task.

_ROOT = Path(__file__).resolve().parents[2]


def _clean_env(tmp_path, **extra):
    """The machine's DF_OPS_* / DF_DATA_DIR removed; DF_OPS_CONFIG points to a file that does not exist; then `extra`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("DF_OPS_") and k not in ("DF_DATA_DIR", "DF_STORAGE_CONFIG")}
    env["DF_OPS_CONFIG"] = str(tmp_path / "no_such_ops_config.json")
    env["PYTHONUTF8"] = "1"
    env.update({k: str(v) for k, v in extra.items()})
    return env


def _child(code, env, timeout=300):
    return subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8",
                          timeout=timeout, env=env, cwd=str(_ROOT))


_BC = f"import sys; sys.path.insert(0, {str(LE)!r}); import bt_common as bc\n"


def _bc_value(expr, env):
    p = _child(_BC + f"print(repr({expr}))\n", env)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout.strip()


def _fake_worktree(tmp_path):
    """<tmp>/main (with .git directory) and <tmp>/wt/n1 whose .git is a file 'gitdir: <main>/.git/worktrees/n1'."""
    main = tmp_path / "Main Tree"
    (main / ".git" / "worktrees" / "n1").mkdir(parents=True)
    (main / "scripts" / "ops" / "runner").mkdir(parents=True)
    wt = tmp_path / "wt" / "n1"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: " + (main / ".git" / "worktrees" / "n1").as_posix() + "\n", encoding="utf-8")
    return main, wt


def test_default_sandbox_is_under_df_ops_tmp(tmp_path):
    t = tmp_path / "my tmp"
    got = _bc_value("str(bc.DEFAULT_SBX)", _clean_env(tmp_path, DF_OPS_TMP=t))
    assert got == repr(str(t / "le_bt_sbx"))


def test_default_sandbox_from_the_config_file_and_env_wins(tmp_path):
    cfg_tmp, env_tmp = tmp_path / "from_cfg", tmp_path / "from_env"
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"tmp": str(cfg_tmp)}), encoding="utf-8-sig")
    env = _clean_env(tmp_path, DF_OPS_CONFIG=cfg)
    assert _bc_value("str(bc.DEFAULT_SBX)", env) == repr(str(cfg_tmp / "le_bt_sbx"))
    env["DF_OPS_TMP"] = str(env_tmp)
    assert _bc_value("str(bc.DEFAULT_SBX)", env) == repr(str(env_tmp / "le_bt_sbx"))


def test_default_sandbox_without_configuration_is_next_to_the_main_tree_never_inside_the_checkout(tmp_path):
    main, wt = _fake_worktree(tmp_path)
    got = _bc_value("str(bc.DEFAULT_SBX)", _clean_env(tmp_path, DF_OPS_PROJECT_ROOT=wt))
    assert got == repr(str(tmp_path / "tmp" / "le_bt_sbx"))              # <parent of the MAIN tree>\tmp\le_bt_sbx
    assert str(wt) not in got


def test_default_exports_dir_is_under_df_ops_data_dir(tmp_path):
    d = tmp_path / "app data"
    got = _bc_value("str(bc.DEFAULT_EXPORTS_DIR)", _clean_env(tmp_path, DF_OPS_DATA_DIR=d))
    assert got == repr(str(d / "exports" / "du_bao"))


def test_default_exports_dir_falls_back_to_storage_json_data_dir(tmp_path):
    d = tmp_path / "storage data"
    sj = tmp_path / "storage.json"
    sj.write_text(json.dumps({"data_dir": str(d)}), encoding="utf-8")
    got = _bc_value("str(bc.DEFAULT_EXPORTS_DIR)", _clean_env(tmp_path, DF_OPS_STORAGE_JSON=sj))
    assert got == repr(str(d / "exports" / "du_bao"))


@pytest.mark.parametrize("storage", ["missing", "no_data_dir", "corrupt"])
def test_default_exports_dir_without_a_data_folder_is_a_clear_error_only_when_read(tmp_path, storage):
    sj = tmp_path / "storage.json"
    if storage == "no_data_dir":
        sj.write_text("{}", encoding="utf-8")
    elif storage == "corrupt":
        sj.write_text("{ nope", encoding="utf-8")
    env = _clean_env(tmp_path, DF_OPS_STORAGE_JSON=sj)
    # importing the module and using the other defaults needs no data folder
    assert _bc_value("(bc.DEFAULT_SBX.name, bc.DEFAULT_RUNNER_DIR.name)", env) == "('le_bt_sbx', 'runner')"
    p = _child(_BC + "try:\n    bc.DEFAULT_EXPORTS_DIR\nexcept RuntimeError as e:\n    print('RT:' + str(e))\n"
               "else:\n    print('NO ERROR')\n", env)
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.startswith("RT:DEFAULT_EXPORTS_DIR: the data folder is unknown"), p.stdout
    assert "DF_OPS_DATA_DIR" in p.stdout and "--exports-dir" in p.stdout


def test_unknown_module_attribute_is_still_an_attribute_error(tmp_path):
    out = _bc_value("(hasattr(bc, 'NO_SUCH_THING'), hasattr(bc, 'DEFAULT_SBX'))", _clean_env(tmp_path))
    assert out == "(False, True)"


def test_default_runner_dir_is_the_main_trees_not_the_worktrees(tmp_path):
    main, wt = _fake_worktree(tmp_path)
    got = _bc_value("str(bc.DEFAULT_RUNNER_DIR)", _clean_env(tmp_path, DF_OPS_PROJECT_ROOT=wt))
    assert got == repr(str(main / "scripts" / "ops" / "runner"))
    # a plain folder (its .git is a directory, or there is none) is its own main tree
    for plain in (main, tmp_path / "plain"):
        plain.mkdir(exist_ok=True)
        got = _bc_value("str(bc.DEFAULT_RUNNER_DIR)", _clean_env(tmp_path, DF_OPS_PROJECT_ROOT=plain))
        assert got == repr(str(plain / "scripts" / "ops" / "runner"))


def test_main_root_reads_only_a_well_formed_worktree_pointer(tmp_path):
    f = bc.ops_config._main_root
    main, wt = _fake_worktree(tmp_path)
    assert f(wt) == main and f(main) == main
    for i, text in enumerate(["", "no pointer here", "gitdir:", "gitdir: " + (tmp_path / "x" / "modules" / "n").as_posix(),
                              "gitdir: " + (main / ".git" / "other" / "n1").as_posix()]):
        d = tmp_path / f"bad{i}"
        d.mkdir()
        (d / ".git").write_text(text, encoding="utf-8")
        assert f(d) == d, text                                           # anything else: the folder itself (fail closed)


def test_snapshot_script_root_is_the_main_tree_from_a_worktree(tmp_path):
    main, wt = _fake_worktree(tmp_path)
    code = (f"import sys; sys.path.insert(0, {str(LE)!r}); import daily_ab_snapshot as d\n"
            "print(repr((str(d.ROOT), str(d.NOTIFY_SCRIPT))))\n")
    p = _child(code, _clean_env(tmp_path, DF_OPS_PROJECT_ROOT=wt), timeout=500)
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip().splitlines()[-1] == repr((str(main), str(main / "scripts" / "ops" / "runner" / "notify.py")))


@pytest.mark.parametrize("script", ["bt_replay_run.py", "bt_sandbox_load.py"])
def test_help_works_without_any_data_folder(tmp_path, script):
    env = _clean_env(tmp_path, DF_OPS_STORAGE_JSON=tmp_path / "absent_storage.json", DF_OPS_TMP=tmp_path / "t")
    p = subprocess.run([sys.executable, "-X", "utf8", str(LE / script), "--help"], capture_output=True, text=True,
                       encoding="utf-8", timeout=300, env=env, cwd=str(tmp_path))
    assert p.returncode == 0, p.stdout + p.stderr
    assert "usage:" in p.stdout and "--exports-dir" in p.stdout
    assert "RuntimeError" not in p.stderr and "Traceback" not in p.stderr


def test_sandbox_load_plan_only_needs_no_data_folder_and_creates_nothing(tmp_path):
    t = tmp_path / "t"
    env = _clean_env(tmp_path, DF_OPS_STORAGE_JSON=tmp_path / "absent_storage.json", DF_OPS_TMP=t)
    p = subprocess.run([sys.executable, "-X", "utf8", str(LE / "bt_sandbox_load.py"), "--plan-only"], capture_output=True,
                       text=True, encoding="utf-8", timeout=300, env=env, cwd=str(tmp_path))
    assert p.returncode == 0, p.stdout + p.stderr
    assert "Traceback" not in p.stderr and not t.exists()


# -- register-song-song-task.ps1: only the refusal and -Plan paths are run, never a registration

_REG = LE / "register-song-song-task.ps1"
_PS = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"]
_win_ps = pytest.mark.skipif(sys.platform != "win32" or not shutil.which("powershell"), reason="Windows PowerShell only")


def _ps(script, *args, cwd=None):
    p = subprocess.run([*_PS, str(script), *args], capture_output=True, timeout=180, cwd=str(cwd or _ROOT))
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", errors="replace")


@_win_ps
def test_register_script_is_ascii_and_has_no_fixed_python_default():
    src = _REG.read_bytes().decode("ascii")                              # raises on any non-ASCII byte
    assert '[string]$Python = ""' in src


@_win_ps
def test_register_with_a_python_that_does_not_exist_exits_1_and_registers_nothing(tmp_path):
    code, out = _ps(_REG, "-Plan", "-Python", str(tmp_path / "no" / "python.exe"))
    assert code == 1, out
    assert "python.exe not found" in out and "Nothing registered" in out
    assert "Plan (nothing registered)" not in out                       # stopped before the plan / registration part


def _fake_le_tree(tmp_path, worktree):
    """A copy of the register script + a stub snapshot script in a fake repo: <root>/scripts/le."""
    if worktree:
        main, root = _fake_worktree(tmp_path)
    else:
        main = root = tmp_path / "plain_repo"
        (root / ".git").mkdir(parents=True)
    le = root / "scripts" / "le"
    le.mkdir(parents=True)
    shutil.copy2(_REG, le / _REG.name)
    (le / "daily_ab_snapshot.py").write_text("# stub\n", encoding="ascii")
    return main, root, le


@_win_ps
@pytest.mark.parametrize("worktree", [True, False])
def test_register_default_python_is_the_main_trees_venv_from_a_worktree(tmp_path, worktree):
    main, root, le = _fake_le_tree(tmp_path, worktree)
    py = main / ".venv" / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")                                                  # only its existence is looked at
    code, out = _ps(le / _REG.name, "-Plan")
    assert code == 0, out
    assert "Plan (nothing registered)" in out
    assert str(py).lower() in out.lower()
    if worktree:
        assert str(root / ".venv").lower() not in out.lower()


@_win_ps
@pytest.mark.parametrize("worktree", [True, False])
def test_register_without_the_default_python_exits_1_and_says_how_to_pass_it(tmp_path, worktree):
    main, root, le = _fake_le_tree(tmp_path, worktree)                   # no .venv anywhere
    code, out = _ps(le / _REG.name, "-Plan")
    assert code == 1, out
    assert "pass -Python" in out and "Nothing registered" in out
    assert "Plan (nothing registered)" not in out
