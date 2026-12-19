"""1.4.17 (Cach A): the forecast pages follow sel2_pipeline.horizon_days: 20 = as 1.4.6 (horizon 21 refused with 422),
31 = horizon 1..31 with exactly the numbers of the 31-day Excel, max_horizon reported by the API. Integration with fakes
(isolated temporary database and data folder, rows inserted directly, TestClient)."""
from app import settings_service as ss
from app.api import sel2_view
from app.ml.sel2 import export
from test_v144_ui_data import D, SCOPE, _same, scenario  # noqa: F401  (fixture)
from test_v146_ui20 import COLS, _daily_all, _excel20, _totals, _want

N = 6                                           # SKU x FC of the scenario


def _set(days: int) -> None:
    ss.update("sel2_pipeline", {"horizon_days": days}, note="tests: 1.4.17 horizon")


def test_20_days_configured_the_pages_are_unchanged(scenario, client):
    assert sel2_view.H_ALL == 20 and sel2_view.H_MAX == 31
    r = client.get("/api/daily-forecast/values?run_id=R1").json()
    assert r["horizons"] == list(range(1, 21)) and r["total"] == N * 20
    s = client.get("/api/daily-forecast/sel2-summary?run_id=R1&horizon=20").json()
    assert s["run"]["max_horizon"] == 20 and s["run"]["horizons"] == list(range(1, 21))
    for path in ("sel2-summary", "sel2-values"):
        assert client.get(f"/api/daily-forecast/{path}?horizon=21").status_code == 422
        assert client.get(f"/api/daily-forecast/{path}?run_id=R1&horizon=21").status_code == 422


def test_31_days_configured_the_pages_equal_the_31_day_excel(scenario, client):
    _set(31)
    xl = _excel20(D)                                                          # the Excel of day D (name: 20 kept)
    assert {k[2] for k in xl} == set(range(1, 32)) and len(xl) == N * 31
    r = client.get("/api/daily-forecast/values?run_id=R1").json()
    assert r["horizons"] == list(range(1, 32)) and r["estimate_from"] == 8 and r["total"] == N * 31
    got = _daily_all(client, "R1")
    assert set(got) == set(xl)
    for k, x in xl.items():
        for c in COLS:
            assert _same(got[k][c], _want(x, c)), (k, c, got[k][c], x[c])
        assert got[k]["final_qty"] == x["forecast_used"]
    s = client.get("/api/daily-forecast/sel2-summary?run_id=R1&horizon=31&limit=1000").json()
    assert s["run"]["max_horizon"] == 31 and s["run"]["horizons"] == list(range(1, 32)) and s["horizon"] == 31
    assert {d["target_date"]: d["total"] for d in s["daily"]} == {
        k: v for k, v in _totals(xl, 31).items()} and len(s["daily"]) == 31
    for one in s["series"]:
        assert one["total"] == sum(xl[(one["sku_id"], one["fc_id"], h)]["forecast_used"] for h in range(1, 32))
    v = client.get("/api/daily-forecast/sel2-values?run_id=R1&horizon=31&sku_id=S1&fc_id=F1&limit=100").json()
    assert v["total"] == 31 and [x["horizon_day"] for x in v["rows"]] == list(range(1, 32))
    assert client.get("/api/daily-forecast/sel2-summary?horizon=32").status_code == 422     # above the setting's maximum
    assert client.get("/api/daily-forecast/sel2-values?horizon=32").status_code == 422


def test_pages_fall_back_to_20_with_the_file_over_the_sheet_limit(scenario, client, monkeypatch):
    _set(31)
    monkeypatch.setattr(export, "ROW_LIMIT", 31 * 2 - 1)                      # every warehouse has 2+ SKU x FC: 62+ > 61
    sel2_view.clear_cache()
    s = client.get("/api/daily-forecast/sel2-summary?run_id=R1&horizon=31&limit=1000").json()
    assert s["run"]["max_horizon"] == 20 and s["horizon"] == 20 and len(s["daily"]) == 20
    r = client.get("/api/daily-forecast/values?run_id=R1").json()
    assert r["horizons"] == list(range(1, 21)) and r["total"] == N * 20


def _days(client, run_id: str = "R1", horizon: int = 31) -> tuple:
    s = client.get(f"/api/daily-forecast/sel2-summary?run_id={run_id}&horizon={horizon}&limit=1000").json()
    v = client.get(f"/api/daily-forecast/values?run_id={run_id}").json()
    return s["run"]["max_horizon"], s["horizon"], len(s["daily"]), v["horizons"][-1], v["total"]


def test_a_run_keeps_the_days_of_its_own_excel_after_the_setting_changes(scenario, client):
    export.write_daily_export(D, scope_key=SCOPE)                              # R1 published with a 20-day Excel
    _set(31)
    sel2_view.clear_cache()
    assert _days(client) == (20, 20, 20, 20, N * 20)                           # not 31: the file has 20 days
    assert client.get("/api/daily-forecast/sel2-values?run_id=R1&horizon=25&sku_id=S1&fc_id=F1").json()["total"] == 20
    export.write_daily_export(D, scope_key=SCOPE)                              # a new Excel of the run at 31 days
    sel2_view.clear_cache()
    assert _days(client) == (31, 31, 31, 31, N * 31)
    _set(20)                                                                   # back to 20: the run still has 31 days
    sel2_view.clear_cache()
    assert _days(client) == (31, 31, 31, 31, N * 31)
    assert client.get("/api/daily-forecast/sel2-summary?run_id=R1&horizon=31").status_code == 200
