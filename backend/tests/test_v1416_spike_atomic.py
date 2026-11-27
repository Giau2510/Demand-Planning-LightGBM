"""1.4.16 lot S: the SPIKE_LINES flag write is ATOMIC and MEASURED (app/spike_lines.py, owner rule "bo co hien hanh"
27/11/2026): one swap transaction (flags + next-purchase updates + marker), the current-set rule (SPIKE_LINES_SUPERSEDED),
the scope lock (SPIKE_LINES_BUSY), the phases, the legacy partial-flag detection (SPIKE_FLAGS_PARTIAL) and the identity
with the 1.4.15 multi-transaction sequence. Isolated test DB (conftest), fake BigQuery client, synthetic lines and
customer ids: unit / integration with fakes (no BigQuery, no live data)."""
import json
import threading
from datetime import date, timedelta

import pandas as pd
import pytest

from app import db, spike_lines
from app import settings_service as ss
from app.messages import AppError
from app.ml.sel2 import spike

from test_v148_spike_lines import D, _configure, _count, _fake, _seed_db, _stored_flag
from test_v148_spike_gaps import _child_in_process, _df_logs

FLAG_KEY = "scope_key, logic, history_days, d, fc_code, sku_code, so_code, customer_id"


def _state(scope, volatile=False):
    """spike_flag_lines, demand_excess_daily, the marker row and MAX(computed_for); volatile=False drops computed_at /
    updated_at (the write time) for the identity comparisons."""
    with db.read() as c:
        fl = db.rows(c, f"SELECT * FROM spike_flag_lines ORDER BY {FLAG_KEY}")
        ex = db.rows(c, "SELECT * FROM demand_excess_daily ORDER BY scope_key, d, fc_code, sku_code, level, e4_n")
        mk = db.one(c, "SELECT name, value_json, updated_at FROM sync_state WHERE name=?",
                    (spike_lines.FULL_MARK + scope,))
        mx = c.execute("SELECT MAX(computed_for) FROM spike_flag_lines WHERE scope_key=?", (scope,)).fetchone()[0]
    if not volatile:
        fl = [{k: v for k, v in r.items() if k != "computed_at"} for r in fl]
        ex = [{k: v for k, v in r.items() if k != "computed_at"} for r in ex]
        mk = {"name": mk["name"], "value": json.loads(mk["value_json"])} if mk else None
    return {"flags": fl, "excess": ex, "marker": mk, "max": mx}


def _restore(full_state):
    """Put back a _state(..., volatile=True) snapshot (flags, excess, marker)."""
    with db.tx() as c:
        c.execute("DELETE FROM spike_flag_lines")
        c.execute("DELETE FROM demand_excess_daily")
        c.execute("DELETE FROM sync_state WHERE name LIKE ?", (spike_lines.FULL_MARK + "%",))
        for t, rows in (("spike_flag_lines", full_state["flags"]), ("demand_excess_daily", full_state["excess"])):
            for r in rows:
                c.execute(f"INSERT INTO {t}({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", tuple(r.values()))
        m = full_state["marker"]
        if m:
            c.execute("INSERT INTO sync_state(name, value_json, updated_at) VALUES (?, ?, ?)",
                      (m["name"], m["value_json"], m["updated_at"]))


def _read_flags(scope):
    with db.read() as c:
        return spike.read_flags(c, scope)


def _alerts(code=None):
    with db.read() as c:
        rows = db.rows(c, "SELECT level, code, params_json FROM alerts")
    return [r for r in rows if code is None or r["code"] == code]


# ------------------------------------------------------------------ (v) identity with the 1.4.15 sequence
def _old_sequence(scope, d, full=None):
    """compute_flags of 1.4.15 from the same building blocks in the OLD order: write_flags in WRITE_DAYS transactions,
    _refresh_next_day (its own transactions), marker, excess."""
    s = ss.get("sel2_pipeline")
    end = d - timedelta(days=1)
    with db.read() as c:
        first = date.fromisoformat(c.execute("SELECT MIN(order_date) FROM so_lines_cache WHERE scope_key=? AND "
                                             "order_date <= ?", (scope, str(end))).fetchone()[0][:10])
        mark = spike_lines.full_done(c, scope)
        full = mark is None if full is None else full
        chunks = spike_lines._sku_chunks(c, scope)
        od = spike_lines._open_days(c, first, end)
    last = date.fromisoformat(mark.get("last_computed_for", mark["computed_for"])) if mark else d
    w0 = first if full else max(first, min(d - timedelta(days=spike_lines.RECENT_DAYS), last))
    groups = spike_lines._groups(scope, d, first)
    parts = []
    for lo, hi in chunks:
        with db.read() as c:
            rows = c.execute("SELECT order_date, so_code, customer_id, sku_code, fc_code, qty FROM so_lines_cache WHERE "
                             "scope_key=? AND sku_code BETWEEN ? AND ? AND order_date BETWEEN ? AND ?",
                             (scope, lo, hi, str(first), str(end))).fetchall()
        L = pd.DataFrame([tuple(r) for r in rows], columns=["d", "so_code", "customer_id", "sku_code", "fc_code", "qty"])
        L["d"] = pd.to_datetime(L["d"])
        L["qty"] = L["qty"].astype(float)
        fl = spike.flag_lines(L, od, groups, pd.Timestamp(w0), pd.Timestamp(end), spike.HISTORY_DAYS,
                              data_end=pd.Timestamp(end), day0=pd.Timestamp(first))
        parts.append(fl[fl["n_signals_raw"] >= 1])
    fl = pd.concat(parts, ignore_index=True)
    for a, b in spike_lines._day_chunks(w0, end):
        with db.tx() as c:
            spike.write_flags(c, scope, fl, d, a, b)
    if not full:
        val = {**mark, "last_computed_for": str(max(d, last))}
        spike_lines._refresh_next_day(scope, first, w0, d)
    else:
        val = {"computed_for": str(d), "first_day": str(first), "last_computed_for": str(d)}
    with db.tx() as c:
        c.execute("INSERT INTO sync_state(name, value_json, updated_at) VALUES (?, ?, 'r') ON CONFLICT(name) DO "
                  "UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                  (spike_lines.FULL_MARK + scope, json.dumps(val)))
    cells = spike.Excess(_read_flags(scope)).cells_frame(d, spike_lines.LEVEL, s.spike_e4_n)
    with db.tx() as c:
        spike.write_excess_daily(c, scope, cells, spike_lines.LEVEL, s.spike_e4_n, d)


@pytest.mark.parametrize("full", [None, True])
def test_identity_with_the_old_multi_transaction_sequence(sel2_on, monkeypatch, full):
    """Same synthetic data, same starting state (a first full run + stored rows whose next purchase is pending): the
    atomic compute_flags leaves exactly the spike_flag_lines, demand_excess_daily and marker of the 1.4.15 order (later
    night with the next-purchase refresh, and a full reflag)."""
    monkeypatch.setattr(spike_lines, "REFRESH_ROWS", 2)          # several apply batches inside the one swap
    scope = _configure()
    d2 = D + timedelta(days=2)
    _seed_db(scope, end=d2)
    _fake()
    spike_lines.run(D)
    old = d2 - timedelta(days=40)
    _stored_flag(scope, old, "S00", "C1")
    _stored_flag(scope, old, "S01", "C9")
    _stored_flag(scope, old, "S03", "C2")
    # a line before the cache: a full reflag (old and new alike) never rewrites nor refreshes it, so for full=True it is
    # stored as the nightly refresh leaves it (computed_for = the last run's day, T7 decidable); with computed_for =
    # its day + 1 the 1.4.15 sequence itself raises in Excess ("spike flags too old") before any comparison
    _stored_flag(scope, D - timedelta(days=300), "S02", "C1", computed_for=D if full else None)
    first, start, end = spike_lines.read_range(scope, d2)
    spike_lines.load_lines(scope, start, end, first)
    start_state = _state(scope, volatile=True)
    _old_sequence(scope, d2, full=full)
    want = _state(scope)
    _restore(start_state)
    assert _state(scope, volatile=True) == start_state
    r = spike_lines.compute_flags(scope, d2, full=full)
    got = _state(scope)
    assert got == want
    assert r["swap_seconds"] >= 0 and (r["next_day_refreshed"] > 0) is (full is None)
    assert want["max"] == str(d2) and want["marker"]["value"]["last_computed_for"] == str(d2)


# ------------------------------------------------------------------ (i) the same day twice: the later success wins
def test_second_success_of_the_same_day_replaces_the_first(sel2_on):
    """Independent of which lines the logic flags: after the first run, the stored rows of the rewritten window are
    tampered (a stray row, changed values) and a stray excess row added; the second run of the SAME day (same source
    data) gives back exactly the state of the first run (window replaced, excess replaced, no duplicate)."""
    scope = _configure()
    _seed_db(scope, end=D)
    _fake()
    r1 = spike_lines.run(D)
    s1 = _state(scope)
    w0 = str(D - timedelta(days=spike_lines.RECENT_DAYS))
    e4 = ss.get("sel2_pipeline").spike_e4_n
    assert _count("SELECT COUNT(*) FROM spike_flag_lines WHERE d >= ?", (w0,)) > 0
    with db.tx() as c:
        c.execute("UPDATE spike_flag_lines SET kept = kept + 1000, computed_at = 'old' WHERE d >= ?", (w0,))
        c.execute("INSERT INTO demand_excess_daily(scope_key, d, fc_code, sku_code, level, e4_n, excess, asof, "
                  "computed_at) VALUES (?, ?, 'FC2', 'S03', 1, ?, 9.5, ?, 'old')", (scope, str(D - timedelta(days=3)),
                                                                                   e4, str(D)))
    _stored_flag(scope, D - timedelta(days=3), "S02", "C7")      # a stray row inside the window
    r2 = spike_lines.run(D)
    s2 = _state(scope)
    assert r1["status"] == r2["status"] == "DONE" and not r2["flags"]["full"] and r2["flags"]["written_from"] == w0
    assert s2 == s1                                               # the second run's set, equal to the first's
    assert _count("SELECT COUNT(*) FROM spike_flag_lines WHERE computed_at = 'old'") == 0
    assert _count("SELECT COUNT(*) FROM demand_excess_daily WHERE computed_at = 'old'") == 0
    with db.read() as c:
        dup = c.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM spike_flag_lines GROUP BY {FLAG_KEY} HAVING COUNT(*) > 1)"
                        ).fetchone()[0]
    assert dup == 0


def test_staged_swap_writes_exactly_what_write_flags_writes(sel2_on):
    """stage_flags + swap_flags_from_stage (1.4.16) vs write_flags (unchanged) on the same flag frame and range."""
    scope = _configure()
    _seed_db(scope, end=D)
    _fake()
    spike_lines.run(D)
    fl = _read_flags(scope)
    fl["n_signals_raw"] = fl["n_signals_raw"].astype(int)
    a, b = D - timedelta(days=40), D - timedelta(days=1)
    with db.tx() as c:
        n_old = spike.write_flags(c, scope, fl, D + timedelta(days=1), a, b)
    want = _state(scope)["flags"]
    c = db.connect()
    try:
        n_staged = spike.stage_flags(c, scope, fl, D + timedelta(days=1), a, D - timedelta(days=20))
        n_staged += spike.stage_flags(c, scope, fl, D + timedelta(days=1), D - timedelta(days=19), b)
        with db.tx(c):
            c.execute("UPDATE spike_flag_lines SET kept = kept + 1 WHERE d BETWEEN ? AND ?", (str(a), str(b)))
            n_new = spike.swap_flags_from_stage(c, scope, a, b)
    finally:
        c.close()
    assert n_old == n_staged == n_new > 0 and _state(scope)["flags"] == want


# ------------------------------------------------------------------ (ii) a failed run never touches the current set
@pytest.mark.parametrize("where", ["before_swap", "flags", "next_day", "groups", "flag_lines"])
def test_a_run_failing_inside_the_swap_or_between_phases_keeps_the_current_set(sel2_on, monkeypatch, where):
    scope = _configure()
    d2 = D + timedelta(days=1)
    _seed_db(scope, end=d2)
    _fake()
    spike_lines.run(D)
    _stored_flag(scope, d2 - timedelta(days=40), "S00", "C1")    # a pending next purchase: the apply has work
    before, read_before = _state(scope, volatile=True), _read_flags(scope)

    def boom(*a, **k):
        raise RuntimeError(f"killed at {where}")
    if where in ("before_swap", "flags", "next_day"):
        monkeypatch.setattr(spike_lines, "_on_swap", lambda step: boom() if step == where else None)
    elif where == "groups":
        monkeypatch.setattr(spike_lines, "_groups", boom)
    else:
        monkeypatch.setattr(spike, "flag_lines", boom)
    with pytest.raises(RuntimeError, match=where):
        spike_lines.run(d2)
    assert _state(scope, volatile=True) == before                 # byte-identical, computed_at included
    pd.testing.assert_frame_equal(_read_flags(scope), read_before)
    assert before["max"] == str(D)
    with db.read() as c:
        assert spike_lines.flags_state(c, scope)["partial"] is False


def test_a_run_killed_after_the_swap_leaves_only_the_excess_one_run_behind(sel2_on, monkeypatch):
    scope = _configure()
    d2 = D + timedelta(days=1)
    _seed_db(scope, end=d2)
    _fake()
    spike_lines.run(D)
    ex_before = _state(scope)["excess"]
    monkeypatch.setattr(spike, "write_excess_daily", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("excess")))
    with pytest.raises(RuntimeError):
        spike_lines.run(d2)
    after = _state(scope)
    assert after["max"] == str(d2) and after["marker"]["value"]["last_computed_for"] == str(d2)    # swap committed
    assert after["excess"] == ex_before and {x["asof"] for x in ex_before} == {str(D)}             # derived: lags


# ------------------------------------------------------------------ (iii) an older day after a newer one: SUPERSEDED
def test_older_day_after_a_newer_one_is_superseded_and_skipped(sel2_on, monkeypatch):
    from app.jobs import resources, runner
    scope = _configure()
    d2 = D + timedelta(days=1)
    _seed_db(scope, end=d2)
    _fake()
    spike_lines.run(d2)
    before = _state(scope, volatile=True)
    with pytest.raises(AppError) as e:                            # run(): checked before BigQuery
        spike_lines.run(D)
    assert e.value.code == spike_lines.SUPERSEDED and e.value.status == 409
    with pytest.raises(AppError) as e:                            # the check inside the swap transaction
        spike_lines.compute_flags(scope, D)
    assert e.value.code == spike_lines.SUPERSEDED
    assert _state(scope, volatile=True) == before
    real = resources.snapshot
    monkeypatch.setattr(resources, "snapshot", lambda: {**real(), "commit_avail": 1 << 50})
    spike_lines.set_child_runner(_child_in_process)
    try:
        row = runner.execute("SPIKE_LINES", spike_lines.job_key(D), "MANUAL", None, {"business_date": str(D)})
    finally:
        spike_lines.set_child_runner(None)
    assert row["status"] == "SKIPPED" and row["reason_code"] == spike_lines.SUPERSEDED
    assert _alerts() == []                                        # no SPIKE_LINES_FAILED, no other alert
    assert _state(scope, volatile=True) == before


def test_job_maps_a_superseded_child_to_skipped_without_alert(sel2_on, monkeypatch):
    from app.jobs import resources
    real = resources.snapshot
    monkeypatch.setattr(resources, "snapshot", lambda: {**real(), "commit_avail": 1 << 50})
    spike_lines.set_child_runner(lambda a, t: {"ok": False, "code": spike_lines.SUPERSEDED, "detail": "x",
                                               "exit_code": 1})
    try:
        out = spike_lines.job(None, {"business_date": str(D)})
    finally:
        spike_lines.set_child_runner(None)
    assert out["status"] == "SKIPPED" and out["reason_code"] == spike_lines.SUPERSEDED and _alerts() == []


# ------------------------------------------------------------------ (iv) two runs at once: SPIKE_LINES_BUSY
def test_a_second_run_while_the_lock_is_held_is_busy_and_writes_nothing(sel2_on, monkeypatch):
    from app.jobs import resources
    scope = _configure()
    _seed_db(scope, end=D)
    f = _fake()
    held, release = threading.Event(), threading.Event()

    def holder():
        with spike_lines.spike_lock(scope):
            held.set()
            release.wait(30)
    t = threading.Thread(target=holder)
    t.start()
    try:
        assert held.wait(10)
        with pytest.raises(AppError) as e:
            spike_lines.run(D)
        assert e.value.code == spike_lines.BUSY
        assert f.queries == [] and _count("SELECT COUNT(*) FROM so_lines_cache") == 0
        assert _count("SELECT COUNT(*) FROM spike_flag_lines") == 0
        real = resources.snapshot
        monkeypatch.setattr(resources, "snapshot", lambda: {**real(), "commit_avail": 1 << 50})
        spike_lines.set_child_runner(_child_in_process)
        try:
            out = spike_lines.job("J1", {"business_date": str(D)})
        finally:
            spike_lines.set_child_runner(None)
        assert out["status"] == "FAILED" and out["cause"] == spike_lines.BUSY        # the code stays visible
    finally:
        release.set()
        t.join(10)
    assert spike_lines.run(D)["status"] == "DONE"                 # released: the next run goes through


# ------------------------------------------------------------------ (vi) legacy partial flags
def test_flags_state_partial_alert_once_per_day_and_repair(sel2_on, monkeypatch):
    from app.jobs import resources
    scope = _configure()
    d2 = D + timedelta(days=1)
    _seed_db(scope, end=d2)
    _fake()
    with db.read() as c:
        assert spike_lines.flags_state(c, scope) == {"state": "NO_MARKER", "marker_last": None,
                                                     "max_computed_for": None, "partial": False}
    spike_lines.run(D)
    with db.read() as c:
        assert spike_lines.flags_state(c, scope)["state"] == "OK"
    # what a 1.4.15 run of d2 killed after its first 7-day write chunk leaves: rows computed for d2, marker still D
    with db.tx() as c:
        c.execute("UPDATE spike_flag_lines SET computed_for=? WHERE scope_key=? AND d >= ?",
                  (str(d2), scope, str(D - timedelta(days=30))))
    with db.read() as c:
        st = spike_lines.flags_state(c, scope)
    assert st == {"state": "PARTIAL", "marker_last": str(D), "max_computed_for": str(d2), "partial": True}
    real = resources.snapshot
    monkeypatch.setattr(resources, "snapshot", lambda: {**real(), "commit_avail": 1 << 50})
    spike_lines.set_child_runner(lambda a, t: {"ok": True, "exit_code": 0, "result": {"status": "DONE"}})
    try:
        out = spike_lines.job(None, {"business_date": str(d2)})
        out2 = spike_lines.job(None, {"business_date": str(d2)})
    finally:
        spike_lines.set_child_runner(None)
    assert out["partial_before"] == {"marker_last": str(D), "max_computed_for": str(d2)} and out2["partial_before"]
    r = spike_lines.run(d2)                                       # the child sees it too: still ONE alert of the day
    assert r["status"] == "DONE" and r["partial_before"]["max_computed_for"] == str(d2)
    al = _alerts(spike_lines.PARTIAL)
    assert len(al) == 1 and al[0]["level"] == "WARNING" and json.loads(al[0]["params_json"])["business_date"] == str(d2)
    with db.read() as c:                                          # repaired by the successful run
        assert spike_lines.flags_state(c, scope) == {"state": "OK", "marker_last": str(d2), "max_computed_for": str(d2),
                                                     "partial": False}


# ------------------------------------------------------------------ (vii) phases measured
def test_phases_in_the_result_and_one_log_line_each_without_customer_id(sel2_on):
    scope = _configure()
    _seed_db(scope, end=D)
    _fake()
    with _df_logs() as lines:
        r = spike_lines.run(D)
    names = [p["phase"] for p in r["phases"]]
    assert names == ["read_bigquery", "replace_cache", "prepare", "groups", "flags 1/1", "stage flags", "stage next-day",
                     "swap", "excess"]
    for p in r["phases"]:
        assert {"seconds", "cpu_s", "private_mb", "peak_private_mb", "ws_peak_mb", "phys_avail_mb"} <= set(p)
        assert p["seconds"] >= 0 and p["cpu_s"] >= 0
    assert r["flags"]["swap_seconds"] >= 0
    allowed = {"phase", "seconds", "cpu_s", "private_mb", "peak_private_mb", "ws_peak_mb", "phys_avail_mb", "lines",
               "written", "pruned", "sku_chunks", "weeks", "flagged", "staged", "next_day", "rows"}
    assert all(set(p) <= allowed for p in r["phases"])            # counts only: no row value, no customer id
    assert len([x for x in lines if "spike lines phase" in x]) == len(names)


def test_a_long_swap_logs_a_warning(sel2_on, monkeypatch):
    scope = _configure()
    _seed_db(scope, end=D)
    _fake()
    monkeypatch.setattr(spike_lines, "SWAP_WARN_S", -1)
    with _df_logs() as lines:
        r = spike_lines.run(D)
    assert r["status"] == "DONE"
    assert len([x for x in lines if "spike lines swap held the write lock long" in x]) == 1


def test_a_run_for_a_future_day_is_refused_before_anything_is_read(monkeypatch):
    """Review C2 (data-reviewer): flags of a day after today would make every later night SUPERSEDED; the command line
    had no such check (the button already refuses it). The dry run stays allowed (it writes nothing)."""
    monkeypatch.setattr(spike_lines, "today_vn", lambda: date(2026, 10, 5))
    with pytest.raises(AppError) as e:
        spike_lines.run(date(2026, 10, 6))
    assert e.value.code == "SPIKE_LINES_DATE_IN_FUTURE"


# ------------------------------------------------------------------ (viii) the swap re-reads only the marker (co-van-opus c)
def _later_night(scope):
    """A first run of D, then the cache of d2 = D+1 loaded: compute_flags(scope, d2) is the next night's step b."""
    d2 = D + timedelta(days=1)
    _seed_db(scope, end=d2)
    _fake()
    spike_lines.run(D)
    first, start, end = spike_lines.read_range(scope, d2)
    spike_lines.load_lines(scope, start, end, first)
    return d2


def test_a_marker_moved_to_a_later_day_after_the_pre_check_is_superseded_inside_the_swap(sel2_on, monkeypatch):
    """Another run commits a later day between the pre-check (flags_state) and the swap: the marker row read inside
    the write transaction refuses it, nothing of this run written."""
    scope = _configure()
    d2 = _later_night(scope)
    flags_before = _state(scope, volatile=True)["flags"]
    later = str(d2 + timedelta(days=1))

    def concurrent(step):
        if step == "before_swap":
            with db.tx() as c:
                c.execute("UPDATE sync_state SET value_json = json_set(value_json, '$.last_computed_for', ?) WHERE name=?",
                          (later, spike_lines.FULL_MARK + scope))
        elif step == "flags":
            raise AssertionError("the swap went on past the marker check")
    monkeypatch.setattr(spike_lines, "_on_swap", concurrent)
    with pytest.raises(AppError) as e:
        spike_lines.compute_flags(scope, d2)
    assert e.value.code == spike_lines.SUPERSEDED
    after = _state(scope, volatile=True)
    assert after["flags"] == flags_before and after["max"] == str(D)


def test_inside_the_swap_legacy_flags_of_a_later_day_do_not_block_the_marker_is_the_authority(sel2_on, monkeypatch):
    """A flag row with a later computed_for but no later marker (legacy partial) appearing after the pre-check: the
    swap reads only the marker (no scan of spike_flag_lines under the write lock), so the run of d2 commits."""
    scope = _configure()
    d2 = _later_night(scope)
    monkeypatch.setattr(spike_lines, "_on_swap", lambda step: _stored_flag(
        scope, D - timedelta(days=300), "S02", "C1", computed_for=d2 + timedelta(days=3)) if step == "before_swap" else None)
    r = spike_lines.compute_flags(scope, d2)
    st = _state(scope)
    assert r["swap_seconds"] >= 0 and st["marker"]["value"]["last_computed_for"] == str(d2)
    assert st["max"] == str(d2 + timedelta(days=3))           # the legacy row stays (flags_state: partial)


def test_the_pre_check_before_the_swap_sees_legacy_flags_of_a_later_day(sel2_on):
    """compute_flags called alone (no run() pre-check): flags_state just before the swap still scans MAX(computed_for),
    so a legacy partial set of a day later than d refuses the run before the write lock is taken."""
    scope = _configure()
    d2 = _later_night(scope)
    _stored_flag(scope, D - timedelta(days=300), "S02", "C1", computed_for=d2 + timedelta(days=3))
    before = _state(scope, volatile=True)
    with pytest.raises(AppError) as e:
        spike_lines.compute_flags(scope, d2)
    assert e.value.code == spike_lines.SUPERSEDED and _state(scope, volatile=True) == before


# ------------------------------------------------------------------ (ix) faulthandler stack before the child kill (co-van-opus d)
def _hang_path():
    from app import paths
    return paths.logs_dir() / spike_lines.HANG_FILE


def test_hang_dump_armed_with_the_child_timeout_into_the_logs_dir_and_cancelled(sel2_on, monkeypatch):
    import faulthandler
    scope = _configure()
    _seed_db(scope, end=D)
    _fake()
    calls = []
    monkeypatch.setattr(faulthandler, "dump_traceback_later",
                        lambda t, repeat=False, file=None, exit=False: calls.append(("arm", t, file.name, repeat, exit)))
    monkeypatch.setattr(faulthandler, "cancel_dump_traceback_later", lambda: calls.append(("cancel",)))
    want = spike_lines.child_timeout() - spike_lines.HANG_MARGIN_S          # first full run: the longer timeout
    assert want == spike_lines.timeout_full_s() - 120
    assert spike_lines.run(D)["status"] == "DONE"
    assert calls == [("arm", want, str(_hang_path()), False, False), ("cancel",)]
    text = _hang_path().read_text(encoding="utf-8")
    assert text.count("\n") == 1 and f"spike-lines {D}" in text and "C1" not in text
    calls.clear()
    with pytest.raises(AppError) as e:                             # an older day: SUPERSEDED before any work
        spike_lines.run(D - timedelta(days=1))
    assert e.value.code == spike_lines.SUPERSEDED and calls == []   # refused before the work: never armed
    monkeypatch.setattr(spike_lines, "compute_flags", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        spike_lines.run(D)
    assert [c[0] for c in calls] == ["arm", "cancel"]               # a failing run cancels too


def test_hang_dump_failures_never_fail_the_run(sel2_on, monkeypatch):
    import faulthandler
    scope = _configure()
    _seed_db(scope, end=D)
    _fake()
    cancels = []
    monkeypatch.setattr(faulthandler, "dump_traceback_later", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no")))
    monkeypatch.setattr(faulthandler, "cancel_dump_traceback_later", lambda: cancels.append(1))
    with _df_logs() as lines:
        assert spike_lines.run(D)["status"] == "DONE"
    assert cancels == [] and len([x for x in lines if "spike lines hang dump not armed" in x]) == 1
    monkeypatch.setattr(spike_lines, "child_timeout", lambda: spike_lines.HANG_MARGIN_S)      # nothing left to wait
    monkeypatch.setattr(faulthandler, "dump_traceback_later", lambda *a, **k: cancels.append("armed"))
    assert spike_lines.run(D)["status"] == "DONE" and cancels == []


def test_a_run_still_busy_at_the_hang_time_leaves_its_stack_in_the_file(sel2_on, monkeypatch):
    """Real faulthandler (small timeout hook): a run that is still inside compute_flags when the timer fires leaves the
    stack (code locations) in <logs>/spike-lines-hang.log; the run itself goes on (exit=False)."""
    import time as _time
    scope = _configure()
    _seed_db(scope, end=D)
    _fake()
    # the timer must fire while the run sits in the (pure Python) hook below, not inside a native pandas call (the stack of
    # which can be cut at an <invalid frame>): a margin far above the compute time of the tiny data, a hook sleeping longer
    monkeypatch.setattr(spike_lines, "child_timeout", lambda: spike_lines.HANG_MARGIN_S + 4.0)
    monkeypatch.setattr(spike_lines, "_on_swap", lambda step: _time.sleep(7.0) if step == "before_swap" else None)
    assert spike_lines.run(D)["status"] == "DONE"
    text = _hang_path().read_text(encoding="utf-8")
    assert "Timeout" in text and "spike_lines.py" in text and "in run" in text
