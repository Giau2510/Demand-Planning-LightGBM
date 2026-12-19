import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { I18nProvider } from "./i18n";
import { estimateNoteKey } from "./components/forecastCells";
import App from "./App";

// 1.4.17 (Cach A, unit, fetch mocked): sel2_pipeline.horizon_days = 31 lifts the Dashboard cap of 20 days (the API reports the
// run's max_horizon) and the weekly-estimate note says 8-31; with 20 (or no such setting) the page is exactly as before.
const status = {
  version: "1.4.17", active_source: "BIGQUERY", scope: { label: "BQ test" }, alerts: [], latest_jobs: {}, scheduler: { running: true },
  freshness: { max_date: "2026-11-13", lag_days: 1 },
  latest_forecast_run: { id: "FCR-LEGACY", model_version: "MV-LEGACY", created_at: "2026-11-02T04:00:00Z", max_horizon: 30, horizons: [7, 15, 30], training_run_id: "TR-1" },
  forecast_state: {},
};
const sel2Run = { id: "RF-SEL2-1", forecast_date: "2026-11-14", data_as_of: "2026-11-13", model_version: "SEL2-V9", created_at: "2026-11-14T01:30:00Z", data_source: "BIGQUERY", estimate_from: 8 };
const summary = (h: number, maxH: number) => ({
  run: { ...sel2Run, max_horizon: maxH }, horizon: h, start_date: "2026-11-14", end_date: "2026-11-20", n_series: 1, grand_total: 10, actual: null,
  daily: [{ target_date: "2026-11-14", total: 10, cach_tinh: "SEL2", actual_today: null }],
  series: [{ sku_id: "SEL2-SKU-0", fc_id: "BD", product_name: null, total: 10, method: "LIGHTGBM" }],
});
function mockFetch(settings: any, maxH: number) {
  const calls: string[] = [];
  globalThis.fetch = vi.fn(async (url: any) => {
    const u = String(url);
    calls.push(u);
    const body: any = u.startsWith("/api/system/status") ? status
      : u.startsWith("/api/settings") ? settings
      : u.startsWith("/api/daily-forecast/sel2-runs") ? [sel2Run]
      : u.startsWith("/api/daily-forecast/sel2-summary") ? summary(Number(new URL(u, "http://x").searchParams.get("horizon")), maxH)
      : {};
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}
const open = async () => { await act(async () => { render(<I18nProvider><MemoryRouter><App /></MemoryRouter></I18nProvider>); }); };
const optionValues = () => Array.from((screen.getByTestId("horizon-picker") as HTMLSelectElement).options).map((o) => Number(o.value));
beforeEach(() => localStorage.clear());

describe("1.4.17 horizon_days", () => {
  it("20 days (default): the Dashboard offers 7 / 15 / 20 and never asks for more than 20", async () => {
    const calls = mockFetch({ horizons: { enabled: [7, 15, 30] }, sel2_pipeline: { horizon_days: 20 } }, 20);
    await open();
    await waitFor(() => expect(screen.getByTestId("horizon-picker")).toBeTruthy());
    expect(optionValues()).toEqual([7, 15, 20]);
    expect(calls.some((c) => /sel2-summary\?horizon=(2[1-9]|3\d)/.test(c))).toBe(false);
  });

  it("settings without the key (older backend) behave as 20 days", async () => {
    mockFetch({ horizons: { enabled: [7, 15, 30] } }, 20);
    await open();
    await waitFor(() => expect(screen.getByTestId("horizon-picker")).toBeTruthy());
    expect(optionValues()).toEqual([7, 15, 20]);
  });

  it("31 days: the cap is the setting and the picker offers the run's max_horizon reported by the API", async () => {
    const calls = mockFetch({ horizons: { enabled: [7, 15, 30] }, sel2_pipeline: { horizon_days: 31 } }, 31);
    await open();
    await waitFor(() => expect(optionValues()).toEqual([7, 15, 30, 31]));
    expect(calls.some((c) => c.startsWith("/api/daily-forecast/sel2-summary?horizon=7&limit=10"))).toBe(true);
  });

  it("31 configured but the run has 20 days (published at 20, or the file fell back): the picker never offers more than the run's max_horizon", async () => {
    mockFetch({ horizons: { enabled: [7, 15, 30] }, sel2_pipeline: { horizon_days: 31 } }, 20);
    await open();
    await waitFor(() => expect(optionValues()).toEqual([7, 15, 20]));          // not [7, 15, 20, 30]: 30 would show a 20-day total
  });

  it("the estimate note is the 20-day text up to 20 days and the generic 8-31 text above", () => {
    expect(estimateNoteKey(20)).toBe("fc.estimate_note");
    expect(estimateNoteKey(undefined)).toBe("fc.estimate_note");
    expect(estimateNoteKey(31)).toBe("fc.estimate_note31");
  });
});
