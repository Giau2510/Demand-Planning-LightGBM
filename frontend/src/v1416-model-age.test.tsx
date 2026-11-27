import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { I18nProvider } from "./i18n";
import WeeklyModelsCard from "./components/WeeklyModelsCard";

// 1.4.16 (lot J): the model-age line inside the card "Mô hình học theo tuần" (GET /api/model-age-status). Backend mocked (unit, fake
// fetch, no network): warning when a model has no usable training, info line when only this week's is missing, nothing otherwise,
// only GET requests, the card's refresh button re-reads it.
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider>{el}</I18nProvider>;
beforeEach(() => localStorage.clear());

const WEEKLY = { today: "2026-11-25", scope: { scope_key: "BIGQUERY:proj-x.d.t", data_source: "BIGQUERY", label: "proj-x.d.t" }, data_as_of: "2026-11-22",
  latest: { origin: "2026-11-23", state: "MISSING", complete: false }, notes: [], origins: [] };
const item = (model: string, used: string | null, origin = "2026-11-23") => ({
  model, this_week: used === origin, used_origin: used, age_days: used ? 0 : null, flag: used && used !== origin ? "MODEL_PREV_WEEK" : null,
});
const base = { applicable: true, today: "2026-11-25", origin: "2026-11-23", max_age_days: 7, oldest_allowed: "2026-11-16",
  usable_origins: ["2026-11-23", "2026-11-16"], scope: { scope_key: "BIGQUERY:proj-x.d.t", label: "proj-x.d.t" }, retrain_weekday: 1 };
const OK = { ...base, status: "OK", models: ["MOC", "V33_L112", "V36_two_stage"].map((m) => item(m, "2026-11-23")), missing_models: [], oldest_used_origin: "2026-11-23" };
const PREV = { ...base, status: "PREV_WEEK", models: [item("MOC", "2026-11-23"), item("V33_L112", "2026-11-16"), item("V36_two_stage", "2026-11-16")],
  missing_models: [], oldest_used_origin: "2026-11-16" };
const NONE = { ...base, status: "NO_MODEL", models: ["MOC", "V33_L112", "V36_two_stage"].map((m) => item(m, null)),
  missing_models: ["MOC", "V33_L112", "V36_two_stage"], oldest_used_origin: null };
const NA = { applicable: false, status: "NOT_APPLICABLE", reason: "SEL2_OFF", today: "2026-11-25", models: [] };

let calls: { url: string; method: string }[] = [];
let ageAnswered = 0;      // number of /api/model-age-status answers handed back by the fake
function backend(age: unknown, ageStatus = 200) {
  calls = [];
  ageAnswered = 0;
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    const u = String(url);
    calls.push({ url: u, method: init?.method ?? "GET" });
    if (u.startsWith("/api/training/weekly-models")) return json(WEEKLY);
    if (u === "/api/model-age-status") { ageAnswered += 1; return json(age, ageStatus); }
    return json({ code: "TEST_UNAVAILABLE" }, 503);
  }) as any;
}
const mount = async () => { await act(async () => { render(wrap(<WeeklyModelsCard />)); }); };

describe("1.4.16 model age line", () => {
  it("warns when this week's and last week's models are missing (SEL2_NO_MODEL)", async () => {
    backend(NONE);
    await mount();
    const w = await screen.findByTestId("modage-warning");
    expect(w.textContent).toContain("SEL2_NO_MODEL");
    expect(w.textContent).toContain("MOC, V33_L112, V36_two_stage");
    expect(w.textContent).toContain("23/11/2026");
    expect(w.textContent).toContain("16/11/2026");
    expect(w.textContent).toContain("7 ngày");
    expect(w.className).toContain("warn");
    expect(screen.queryByTestId("modage-info")).toBeNull();
    expect(calls.every((c) => c.method === "GET")).toBe(true);
  });

  it("shows an info line when only this week's models are missing (MODEL_PREV_WEEK)", async () => {
    backend(PREV);
    await mount();
    const i = await screen.findByTestId("modage-info");
    expect(i.textContent).toContain("MODEL_PREV_WEEK");
    expect(i.textContent).toContain("V33_L112, V36_two_stage");
    expect(i.textContent).not.toContain("MOC,");
    expect(i.textContent).toContain("16/11/2026");
    expect(screen.queryByTestId("modage-warning")).toBeNull();
  });

  it("shows nothing when every model is of this week, when not applicable or when the request fails", async () => {
    for (const [body, st] of [[OK, 200], [NA, 200], [{ code: "INTERNAL_ERROR", vi: "Lỗi", en: "Error", category: "INTERNAL" }, 500]] as const) {
      cleanup();
      backend(body, st);
      await mount();
      await screen.findByTestId("wk-answer");
      // the age line must have been requested AND answered before "nothing shown" means anything
      await waitFor(() => expect(ageAnswered).toBe(1));
      await act(async () => { await new Promise((r) => setTimeout(r, 25)); });   // let the response be read and the state settle
      expect(calls.filter((c) => c.url === "/api/model-age-status")).toHaveLength(1);
      expect(screen.queryByTestId("modage-warning")).toBeNull();
      expect(screen.queryByTestId("modage-info")).toBeNull();
    }
  });

  it("re-reads the line with the card's refresh button", async () => {
    backend(NONE);
    await mount();
    await screen.findByTestId("modage-warning");
    await act(async () => { fireEvent.click(screen.getByTestId("wk-reload")); });
    expect(calls.filter((c) => c.url === "/api/model-age-status")).toHaveLength(2);
  });
});

// FIX2: an unexpected (empty) payload must never throw and blank the page
describe("1.4.16 model age line tolerates an empty payload", () => {
  it("{} and a PREV_WEEK answer without its models list: the card stays up, nothing (or no crash) from the age line", async () => {
    backend({});
    await mount();
    await waitFor(() => expect(ageAnswered).toBe(1));
    expect(screen.getByTestId("wk-reload")).toBeTruthy();
    expect(screen.queryByTestId("modage-warning")).toBeNull();
    expect(screen.queryByTestId("modage-info")).toBeNull();
    cleanup();
    backend({ applicable: true, status: "PREV_WEEK" });
    await mount();
    await waitFor(() => expect(ageAnswered).toBe(1));
    expect(screen.getByTestId("wk-reload")).toBeTruthy();
  });
});
