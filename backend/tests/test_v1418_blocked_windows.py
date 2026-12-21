"""1.4.18: the production windows of the heavy-work buttons are the setting schedule.ops_blocked_windows (Advanced settings),
not a constant of api/data_policy_routes.py.

Integration with fakes: TestClient on the isolated temporary database (conftest), time frozen through
timeutil.set_now_override, RAM / commit / lock files faked. No BigQuery, no real data.
Covers: the default is exactly the two windows fixed in the code before (every minute of the day compared with the old
rule; settings stored by 1.4.17 without the key), a custom value, a window that passes midnight, empty = no window, bad
input (AppError BLOCKED_WINDOWS_INVALID, nothing saved, bilingual text), the one source for every reader (heavy gate,
data-policy busy state, held-lines "window soon", the card of GET /api/heavy-work), unreadable / bad stored value = the
default windows, and the registry entry shown in the Advanced settings with its description (apply + history + undo).
"""
import json
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app import db, timeutil
from app import settings_registry as reg
from app import settings_service as ss
from app.api import data_policy_routes as dp
from app.api import heavy_guard as hg
from app.api import held_lines_routes as hl
from app.messages import CATALOG, AppError
from app.timeutil import VN_TZ

KEY = "ops_blocked_windows"
OLD_WINDOWS = (("23:45", "00:15"), ("00:45", "03:45"))      # what the code had before 1.4.18
HIGH = "DOI-CAI-DAT-AN-2026-11-25"
REASON = "chu du an duyet doi khung gio"


def _at(h, m, day=25):
    timeutil.set_now_override(lambda: datetime(2026, 11, day, h, m, tzinfo=VN_TZ))


@pytest.fixture(autouse=True)
def _frozen():
    _at(10, 0)
    yield


@pytest.fixture
def env(client, monkeypatch, tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    for k in (*hl.LOCK_ENV, hl.RUN_DIR_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(hl.RUN_DIR_ENV, str(run))
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": 8000.0, "free_commit_mb": 20000.0})
    return run


def _set(text):
    return ss.update("schedule", {KEY: text}, note="test")


def _old_rule(h, m):
    """The rule as it was coded before 1.4.18 (copy of the old loop)."""
    t = f"{h:02d}:{m:02d}"
    for a, b in OLD_WINDOWS:
        if (a <= t < b) if a < b else (t >= a or t < b):
            return f"{a}-{b}"
    return None


def _hist() -> int:
    with db.read() as c:
        return c.execute("SELECT COUNT(*) FROM settings_history WHERE section='schedule'").fetchone()[0]


# ------------------------------------------------------------------ default = the old behaviour
def test_default_is_exactly_the_two_old_windows():
    assert ss.get("schedule").ops_blocked_windows == "23:45-00:15,00:45-03:45" == ss.BLOCKED_WINDOWS_DEFAULT
    assert dp.BLOCKED_WINDOWS_VN == OLD_WINDOWS
    assert dp.blocked_windows() == OLD_WINDOWS
    assert ss.SECTIONS["schedule"]().model_dump()[KEY] == ss.BLOCKED_WINDOWS_DEFAULT


def test_every_minute_of_the_day_gives_the_old_answer_with_the_default():
    for h in range(24):
        for m in range(60):
            got = hg.forbidden_window(datetime(2026, 11, 25, h, m, tzinfo=VN_TZ))
            assert got == _old_rule(h, m), (h, m)
    for h, m in ((23, 44), (23, 45), (0, 14), (0, 15), (0, 44), (0, 45), (3, 44), (3, 45)):
        _at(h, m)
        assert dp._blocked_window() == _old_rule(h, m), (h, m)


def test_settings_stored_by_1417_without_the_key_keep_the_default():
    d = ss.get("schedule").model_dump(mode="json")
    d.pop(KEY)
    with db.tx() as c:
        c.execute("INSERT INTO app_settings(section, value_json, updated_at) VALUES (?,?,?) ON CONFLICT(section) DO "
                  "UPDATE SET value_json=excluded.value_json", ("schedule", json.dumps(d), timeutil.now_iso()))
    assert ss.get("schedule").ops_blocked_windows == ss.BLOCKED_WINDOWS_DEFAULT
    assert dp.blocked_windows() == OLD_WINDOWS
    _at(2, 0)
    assert hg.forbidden_window() == "00:45-03:45"


# ------------------------------------------------------------------ custom values
def test_a_custom_value_replaces_the_windows_everywhere(env):
    _set("11:30-12:30")
    assert dp.blocked_windows() == (("11:30", "12:30"),)
    _at(12, 0)
    assert hg.forbidden_window() == "11:30-12:30" and dp._blocked_window() == "11:30-12:30"
    e = pytest.raises(AppError, hg.check_can_start, ("CANDIDATE_TRAIN",)).value
    assert e.code == "FORBIDDEN_WINDOW" and e.params["window"] == "11:30-12:30"
    _at(12, 30)                                       # the end is excluded
    assert hg.forbidden_window() is None
    hg.check_can_start(("CANDIDATE_TRAIN",))
    _at(2, 0)                                         # the old night window is no longer blocked
    assert hg.forbidden_window() is None and dp._blocked_window() is None
    hg.check_can_start(("CANDIDATE_TRAIN",))


def test_the_value_is_stored_normalised_and_keeps_history():
    n = _hist()
    m = _set(" 23:45-00:15 , 01:00 - 02:00 ")
    assert m.ops_blocked_windows == "23:45-00:15,01:00-02:00"
    assert ss.get("schedule").ops_blocked_windows == "23:45-00:15,01:00-02:00"
    assert _hist() == n + 1
    assert ss.history("schedule", 1)[0]["value"][KEY] == "23:45-00:15,01:00-02:00"


@pytest.mark.parametrize("h,m,expected", [(21, 59, None), (22, 0, "22:00-02:00"), (23, 59, "22:00-02:00"),
                                          (0, 0, "22:00-02:00"), (1, 59, "22:00-02:00"), (2, 0, None), (12, 0, None)])
def test_a_window_that_passes_midnight(h, m, expected):
    _set("22:00-02:00")
    assert hg.forbidden_window(datetime(2026, 11, 25, h, m, tzinfo=VN_TZ)) == expected


def test_several_windows_and_the_first_match_is_named():
    _set("01:00-02:00,01:30-04:00,12:00-13:00")
    assert hg.forbidden_window(datetime(2026, 11, 25, 1, 45, tzinfo=VN_TZ)) == "01:00-02:00"
    assert hg.forbidden_window(datetime(2026, 11, 25, 3, 0, tzinfo=VN_TZ)) == "01:30-04:00"
    assert hg.forbidden_window(datetime(2026, 11, 25, 12, 59, tzinfo=VN_TZ)) == "12:00-13:00"
    assert hg.forbidden_window(datetime(2026, 11, 25, 13, 0, tzinfo=VN_TZ)) is None


def test_the_utc_input_is_still_read_in_vietnam_time():
    _set("00:00-01:00")
    assert hg.forbidden_window(datetime(2026, 11, 25, 17, 30, tzinfo=timezone.utc)) == "00:00-01:00"


# ------------------------------------------------------------------ empty = no window
def test_empty_means_no_window_at_any_hour(env):
    m = _set("")
    assert m.ops_blocked_windows == "" and dp.blocked_windows() == ()
    for h, mi in ((23, 50), (0, 5), (2, 0), (10, 0)):
        _at(h, mi)
        assert hg.forbidden_window() is None and dp._blocked_window() is None
        hg.check_can_start(("CANDIDATE_TRAIN",))
    with db.read() as c:
        assert hg.heavy_state(c)["window"] == {"active": False, "name": None, "windows": [], "now_vn": "10:00"}
        assert dp._busy_state(c)["window"] is None
        assert hl._soon(c)["window_soon"] is None


def test_whitespace_only_is_empty():
    assert _set("   ").ops_blocked_windows == "" and dp.blocked_windows() == ()


# ------------------------------------------------------------------ bad input
@pytest.mark.parametrize("bad", ["25:00-01:00", "23:45", "23:45-", "-00:15", "23:60-01:00", "9:00-10:00", "23:45-00:15,",
                                 ",23:45-00:15", "23:45-00:15,,00:45-03:45", "23:45–00:15", "23:45 00:15", "a-b",
                                 "10:00-10:00", "23:45-00:15,23:45-00:15", "00:00-01:00-02:00",
                                 "01:00-02:00,02:00-03:00,03:00-04:00,04:00-05:00,05:00-06:00,06:00-07:00,07:00-08:00"])
def test_bad_text_is_refused_and_nothing_is_saved(bad):
    n = _hist()
    with pytest.raises(AppError) as e:
        ss.parse_blocked_windows(bad)
    assert e.value.code == "BLOCKED_WINDOWS_INVALID" and e.value.status == 422
    with pytest.raises(ValidationError) as ve:
        _set(bad)
    assert "BLOCKED_WINDOWS_INVALID" in str(ve.value)
    assert _hist() == n and ss.get("schedule").ops_blocked_windows == ss.BLOCKED_WINDOWS_DEFAULT


@pytest.mark.parametrize("bad", [5, None, ["23:45-00:15"], True])
def test_a_non_text_is_refused(bad):
    with pytest.raises(AppError):
        ss.parse_blocked_windows(bad)
    with pytest.raises(ValidationError):
        _set(bad)


def test_text_over_200_characters_is_refused():
    with pytest.raises(ValidationError):
        _set("00:00-00:01," * 20)


def test_six_windows_are_the_most():
    six = ",".join(f"{h:02d}:00-{h:02d}:30" for h in range(1, 7))
    assert len(ss.parse_blocked_windows(six)) == 6 and _set(six).ops_blocked_windows == six


def test_the_error_text_is_in_both_languages():
    vi, en = CATALOG["BLOCKED_WINDOWS_INVALID"]
    assert vi and en and vi != en and "HH:MM-HH:MM" in vi and "HH:MM-HH:MM" in en
    from app.messages import category
    assert category("BLOCKED_WINDOWS_INVALID") == "INPUT"
    with pytest.raises(ValidationError) as ve:
        _set("nonsense")
    assert vi in str(ve.value) and en in str(ve.value)


def test_the_window_texts_of_the_messages_no_longer_claim_a_fixed_pair():
    for code in ("FORBIDDEN_WINDOW", "DATA_POLICY_BUSY", "SETTINGS_ADVANCED_BUSY", "PRESET_BUSY", "HELD_RELEASE_BUSY",
                 "OPEN_HOURS_REREAD_BUSY", "SYNC_ROLLBACK_BUSY"):
        vi, en = CATALOG[code]
        assert "Cài đặt nâng cao" in vi and "Advanced settings" in en and "mặc định" in vi and "default" in en, code


# ------------------------------------------------------------------ unreadable / bad stored value: the default windows
def test_unreadable_settings_keep_the_default_windows(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("settings unreadable")
    monkeypatch.setattr(ss, "get", boom)
    ss._TUNABLE_WARNED.discard(("schedule", KEY))
    assert dp.blocked_windows() == OLD_WINDOWS
    _at(2, 0)
    assert hg.forbidden_window() == "00:45-03:45"


@pytest.mark.parametrize("stored", ["not a window", "25:00-26:00", 7])
def test_a_bad_stored_value_keeps_the_default_windows(stored):
    d = ss.get("schedule").model_dump(mode="json")
    d[KEY] = stored
    with db.tx() as c:
        c.execute("INSERT INTO app_settings(section, value_json, updated_at) VALUES (?,?,?) ON CONFLICT(section) DO "
                  "UPDATE SET value_json=excluded.value_json", ("schedule", json.dumps(d), timeutil.now_iso()))
    ss._TUNABLE_WARNED.discard(("schedule", KEY))
    assert dp.blocked_windows() == OLD_WINDOWS
    _at(23, 50)
    assert hg.forbidden_window() == "23:45-00:15"


# ------------------------------------------------------------------ one source for every reader
def test_the_other_readers_follow_the_setting(env):
    _set("14:00-15:00")
    _at(13, 30)
    with db.read() as c:
        assert hl._soon(c)["window_soon"] == "14:00"           # 30 min before the start (margin 60)
        assert dp._busy_state(c)["window"] is None
        assert hg.heavy_state(c)["window"]["windows"] == ["14:00-15:00"]
    _at(14, 10)
    with db.read() as c:
        assert dp._busy_state(c)["window"] == "14:00-15:00" and dp._busy_state(c)["busy"] is True
        assert hg.heavy_state(c)["window"]["name"] == "14:00-15:00"
    _at(2, 0)                                                  # the old night slot is free now
    with db.read() as c:
        assert dp._busy_state(c)["window"] is None
        assert hl._soon(c)["window_soon"] is None


def test_the_card_and_the_gate_route_list_the_custom_windows(env, client):
    _set("14:00-15:00")
    _at(14, 30)
    j = client.get("/api/heavy-work").json()
    assert j["window"]["windows"] == ["14:00-15:00"] and j["window"]["active"] is True


# ------------------------------------------------------------------ the Advanced settings
def test_the_registry_entry_has_a_one_line_description_in_both_languages():
    e = reg.entry("schedule", KEY)
    assert e is not None and e.risk == "HIGH" and reg.editable(e) and reg.exportable(e)
    assert e.label_vi and e.label_en and e.desc_vi and e.desc_en
    assert "\n" not in e.desc_vi and "23:45-00:15,00:45-03:45" in e.desc_vi and "23:45-00:15,00:45-03:45" in e.desc_en
    assert reg.constraints("schedule", KEY)["max_length"] == 200
    assert reg.classification()["schedule"][KEY] == "REGISTRY"


def test_get_shows_the_key_with_value_default_and_description(client):
    j = client.get("/api/settings-advanced").json()
    e = next(x for x in j["entries"] if (x["section"], x["key"]) == ("schedule", KEY))
    assert e["risk"] == "HIGH" and e["editable"] is True
    assert e["value"] == "23:45-00:15,00:45-03:45" and e["default"] == "23:45-00:15,00:45-03:45"
    assert e["desc_vi"] and e["desc_en"] and e["label_vi"]


def _apply(client, value, **kw):
    cur = ss.get("schedule").ops_blocked_windows
    body = {"changes": [{"section": "schedule", "key": KEY, "value": value}],
            "expected": {"schedule": {KEY: cur}}, **kw}
    return client.post("/api/settings-advanced/apply", json=body)


def test_apply_through_the_advanced_settings_keeps_history_and_can_be_undone(client):
    r = _apply(client, "")
    assert r.status_code == 409 and r.json()["code"] == "SETTINGS_ADVANCED_CONFIRM_REQUIRED"
    assert ss.get("schedule").ops_blocked_windows == ss.BLOCKED_WINDOWS_DEFAULT
    n = _hist()
    r = _apply(client, "14:00-15:00", confirm_text=HIGH, reason=REASON)
    assert r.status_code == 200, r.text
    assert ss.get("schedule").ops_blocked_windows == "14:00-15:00" and _hist() == n + 1
    assert dp.blocked_windows() == (("14:00", "15:00"),)
    audit_id = r.json().get("audit_id")
    assert audit_id
    r = client.post("/api/settings-advanced/undo", json={"audit_id": audit_id, "confirm_text": HIGH, "reason": REASON})
    assert r.status_code == 200, r.text
    assert ss.get("schedule").ops_blocked_windows == ss.BLOCKED_WINDOWS_DEFAULT
    assert dp.blocked_windows() == OLD_WINDOWS


def test_apply_with_a_bad_value_is_refused_422_and_saves_nothing(client):
    n = _hist()
    r = _apply(client, "23:45", confirm_text=HIGH, reason=REASON)
    assert r.status_code == 422 and r.json()["code"] == "SETTINGS_ADVANCED_INVALID_VALUE"
    assert "BLOCKED_WINDOWS_INVALID" in r.json()["detail"]
    assert _hist() == n and ss.get("schedule").ops_blocked_windows == ss.BLOCKED_WINDOWS_DEFAULT


def test_the_generic_editor_refuses_the_changed_key(client):
    cur = ss.get("schedule").model_dump(mode="json")
    cur[KEY] = ""
    r = client.put("/api/settings/schedule", json=cur)
    assert r.status_code == 409 and r.json()["code"] == "SETTINGS_FIELD_GUARDED"
    assert ss.get("schedule").ops_blocked_windows == ss.BLOCKED_WINDOWS_DEFAULT
