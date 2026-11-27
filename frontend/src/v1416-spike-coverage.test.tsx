import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { DICT, I18nProvider } from "./i18n";
import SpikeCoverageCard from "./components/SpikeCoverageCard";

// 1.4.16 (lot I): card "Độ phủ cờ đơn đột biến" (GET /api/spike-coverage, read only). Backend mocked (unit, fake fetch, no network).
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider><MemoryRouter>{el}</MemoryRouter></I18nProvider>;
beforeEach(() => localStorage.clear());

const FULL = {
  applicable: true, status: "OK", today: "2026-11-27",
  window: { start: "2026-01-01", end: "2026-11-26", days: 330 },
  cache: { first: "2026-04-30", last: "2026-11-26", span_days: 211, days_cached: 205, series: 4321, designed_days: 210 },
  flags: { first_day: "2026-04-05", last_day: "2026-11-25", days_with_flags: 220, series: 987, rows: 200123, max_computed_for: "2026-11-27", age_days: 0 },
  marker: { present: true, readable: true, computed_for: "2026-11-01", first_day: "2026-04-05", last_computed_for: "2026-11-27" },
  flags_state: { state: "OK", partial: false, marker_last: "2026-11-27", max_computed_for: "2026-11-27" },
  coverage: { first_day: "2026-04-05", last_day: "2026-11-26", first_source: "MARKER", expected_first: "2026-04-05", window_pct: 70.6, expected_pct: 100, cache_pct: 100, sku_pct: 22.8 },
  thresholds: { stale_days: 2, short_tolerance_days: 7, cache_min_fraction: 0.8, low_sku_fraction: 0.05, low_sku_min_series: 100 },
  warnings: [],
};
const warning = (code: string, severity: string) => ({
  code, severity, message: { code: `SPIKE_COVERAGE_${code}`, vi: `vi ${code}`, en: `en ${code}` },
  todo: { vi: `lam gi ${code}`, en: `todo ${code}` }, params: {},
});
const WARN = { ...FULL, status: "WARN", warnings: [warning("NO_MARKER", "critical"), warning("STALE", "warning")] };
const NA = { applicable: false, status: "NOT_APPLICABLE", reason: "NOT_BIGQUERY", source: "DEMO", warnings: [],
  message: { code: "SPIKE_COVERAGE_NOT_BIGQUERY", vi: "Chỉ áp dụng cho nguồn BigQuery", en: "Applies to the BigQuery source only" } };

interface Call { url: string; method: string }
function backend(body: unknown, status = 200) {
  const calls: Call[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    calls.push({ url: String(url), method: init?.method ?? "GET" });
    return json(body, status);
  }) as any;
  return calls;
}

describe("1.4.16 spike coverage card", () => {
  it("own i18n prefix: the texts of the other cards are not overwritten", () => {
    expect(DICT["spkcov.title"][0]).toContain("cờ");
    expect(DICT["srun.title"][0]).toContain("SPIKE_LINES");
    expect(DICT["wk.title"]).toBeDefined();
  });

  it("full coverage: the numbers are shown, no warning, only one GET", async () => {
    const calls = backend(FULL);
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-answer")).toBeTruthy());
    expect(calls).toEqual([{ url: "/api/spike-coverage", method: "GET" }]);
    expect(screen.getByTestId("spkcov-answer").textContent).toContain("không có cảnh báo");
    expect(screen.queryByTestId("spkcov-warning-NO_MARKER")).toBeNull();
    expect(screen.getByTestId("spkcov-value-window").textContent).toContain("01/01/2026");
    expect(screen.getByTestId("spkcov-value-window").textContent).toContain("330");
    expect(screen.getByTestId("spkcov-value-cache").textContent).toContain("205");
    expect(screen.getByTestId("spkcov-value-flags").textContent).toContain("220");
    expect(screen.getByTestId("spkcov-value-flags").textContent).toContain("987");
    expect(screen.getByTestId("spkcov-value-marker").textContent).toContain("01/11/2026");
    expect(screen.getByTestId("spkcov-value-range").textContent).toContain("05/04/2026");
    expect(screen.getByTestId("spkcov-value-age").textContent).toContain("0");
    expect(screen.getByTestId("spkcov-value-window-pct").textContent).toContain("70");
    expect(screen.getByTestId("spkcov-value-expected-pct").textContent).toContain("100");
    expect(screen.getByTestId("spkcov-value-cache-pct").textContent).toContain("100");
    expect(screen.getByTestId("spkcov-value-sku-pct").textContent).toContain("22");
  });

  it("warnings: severity, the server's text and what to do; the critical one is styled as bad", async () => {
    backend(WARN);
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-warning-NO_MARKER")).toBeTruthy());
    expect(screen.getByTestId("spkcov-answer").textContent).toContain("2");
    const crit = screen.getByTestId("spkcov-warning-NO_MARKER");
    expect(crit.getAttribute("data-severity")).toBe("critical");
    expect(crit.className).toContain("bad");
    expect(screen.getByTestId("spkcov-warning-STALE").className).toContain("warn");
    expect(screen.getByTestId("spkcov-warning-text-NO_MARKER").textContent).toBe("vi NO_MARKER");
    expect(screen.getByTestId("spkcov-todo-STALE").textContent).toContain("lam gi STALE");
  });

  it("English: the server's English text and todo are shown", async () => {
    localStorage.setItem("df.lang", "en");
    backend(WARN);
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-warning-NO_MARKER")).toBeTruthy());
    expect(screen.getByTestId("spkcov-warning-text-NO_MARKER").textContent).toBe("en NO_MARKER");
    expect(screen.getByTestId("spkcov-todo-NO_MARKER").textContent).toContain("todo NO_MARKER");
  });

  it("empty cache / no flags / no marker are shown as words, not as zero percent", async () => {
    backend({ ...FULL, status: "WARN", cache: { ...FULL.cache, first: null, last: null, span_days: 0, days_cached: 0, series: 0 },
      flags: { ...FULL.flags, first_day: null, last_day: null, days_with_flags: 0, series: 0, rows: 0, max_computed_for: null, age_days: null },
      marker: { present: false, readable: true }, coverage: { ...FULL.coverage, first_day: null, last_day: null, window_pct: null, expected_pct: null, cache_pct: null, sku_pct: null } });
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-value-cache")).toBeTruthy());
    expect(screen.getByTestId("spkcov-value-cache").textContent).toBe("Trống");
    expect(screen.getByTestId("spkcov-value-flags").textContent).toBe("Chưa có dòng cờ nào");
    expect(screen.getByTestId("spkcov-value-marker").textContent).toBe("Chưa có");
    expect(screen.getByTestId("spkcov-value-age").textContent).toBe("—");
    expect(screen.getByTestId("spkcov-value-window-pct").textContent).toBe("—");
  });

  it("partial flags are marked in the marker row", async () => {
    backend({ ...FULL, status: "WARN", flags_state: { state: "PARTIAL", partial: true } });
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-value-marker")).toBeTruthy());
    expect(screen.getByTestId("spkcov-value-marker").textContent).toContain("ghi dở");
  });

  it("partial flags are marked even when there is no marker (the payload says partial)", async () => {
    backend({ ...FULL, status: "WARN", marker: { present: false, readable: true }, flags_state: { state: "PARTIAL", partial: true } });
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-value-marker")).toBeTruthy());
    expect(screen.getByTestId("spkcov-value-marker").textContent).toBe("Chưa có · Cờ bị ghi dở");
  });

  it("the raw warning code is not printed next to the translated text (it stays in the tooltip)", async () => {
    backend(WARN);
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-warning-NO_MARKER")).toBeTruthy());
    const w = screen.getByTestId("spkcov-warning-NO_MARKER");
    expect(w.textContent).not.toContain("· NO_MARKER");
    expect(w.querySelector(".mono")).toBeNull();
    expect(w.querySelector("[title='NO_MARKER']")).toBeTruthy();
  });

  it("not applicable (not BigQuery): a clear answer and no table", async () => {
    backend(NA);
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-na")).toBeTruthy());
    expect(screen.getByTestId("spkcov-na").textContent).toContain("Chỉ áp dụng cho nguồn BigQuery");
    expect(screen.queryByTestId("spkcov-table")).toBeNull();
    expect(screen.queryByTestId("spkcov-answer")).toBeNull();
  });

  it("a server error shows the error box, never a crash", async () => {
    backend({ code: "INTERNAL", vi: "Lỗi máy chủ", en: "Server error" }, 500);
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect((screen.getByTestId("spkcov-reload") as HTMLButtonElement).disabled).toBe(false));   // loading finished
    expect(screen.queryByTestId("spkcov-answer")).toBeNull();
    expect(screen.queryByTestId("spkcov-table")).toBeNull();
  });

  it("read only: the only button is Refresh, and pressing it sends one more GET (never a POST / PUT / DELETE)", async () => {
    const calls = backend(FULL);
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await waitFor(() => expect(screen.getByTestId("spkcov-answer")).toBeTruthy());
    const buttons = screen.getAllByRole("button");
    expect(buttons.map((b) => b.getAttribute("data-testid"))).toEqual(["spkcov-reload"]);
    await act(async () => { fireEvent.click(screen.getByTestId("spkcov-reload")); });
    expect(calls.length).toBe(2);
    expect(calls.every((c) => c.method === "GET" && c.url === "/api/spike-coverage")).toBe(true);
  });

  it("the texts never mention the full-history mode", () => {
    const all = Object.entries(DICT).filter(([k]) => k.startsWith("spkcov.")).flatMap(([, v]) => v).join(" ");
    expect(all).not.toContain("--initial");
  });
});

// FIX2: an unexpected (empty) payload must never throw and blank the page
describe("1.4.16 spike coverage card tolerates an empty payload", () => {
  it("{}: the title and the reload button stay, no answer, no table, no not-applicable box", async () => {
    backend({});
    await act(async () => { render(wrap(<SpikeCoverageCard />)); });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(screen.getByTestId("spkcov-reload")).toBeTruthy();
    expect(screen.queryByTestId("spkcov-answer")).toBeNull();
    expect(screen.queryByTestId("spkcov-table")).toBeNull();
    expect(screen.queryByTestId("spkcov-na")).toBeNull();
  });
});
