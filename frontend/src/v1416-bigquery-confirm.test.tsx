import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { I18nProvider } from "./i18n";
import BigQuery from "./pages/BigQuery";

// 1.4.16 (lot E): the Save of the BigQuery connection card shows what changes, warns when it turns production mode off and needs the typed
// text LUU-KET-NOI-<YYYY-MM-DD> before it sends the (unchanged) PUT; nothing changed -> nothing is sent. Backend mocked (unit, fake fetch).
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider><MemoryRouter>{el}</MemoryRouter></I18nProvider>;
beforeEach(() => localStorage.clear());

const SETTINGS = { dataset_id: "d", source_table: "t_old", project_id: "p", location: "asia-southeast1", partition_column: "", created_at_is_utc: true, auth_method: "ADC",
  maximum_bytes_billed: 1000, initial_history_days: 730, history_start_date: "2026-01-01", exact_duplicate_policy: "BLOCK", completion_table: "old_completion",
  completion_date_column: "", completion_status_column: "", completion_status_value: "", field_mapping: {}, reference_mapping: {}, schema_snapshot: [],
  production_enabled: false };
const IDENT = { runtime: { windows_user: "u", computer: "PC", appdata: "C:\\x", adc_path_checked: "C:\\x\\adc.json", adc_exists: true, google_application_credentials_set: false,
  google_application_credentials_exists: false, gcloud_on_path: false, effective_method: "ADC", note: { vi: "x", en: "x" } },
  oauth: { configured: false, client_id: "", client_secret_set: false, status: "NOT_SIGNED_IN", email: null, error: null } };
const TABLES = { d1: { table_id: "p.d.t_old", production_enabled: false, optional: false, last_check: null }, d0: { table_id: "p.d.d0", mode: "SNAPSHOT", optional: false, last_check: null } };

interface Call { url: string; method: string; body: any }
function backend(settings: any = SETTINGS) {
  const calls: Call[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    calls.push({ url: u, method, body: init?.body ? JSON.parse(init.body) : undefined });
    if (u === "/api/bigquery/status") return json({ settings, checks: {}, activation: { requirements: {}, ready: false } });
    if (u === "/api/bigquery/identity") return json(IDENT);
    if (u === "/api/bigquery/source-tables" && method === "GET") return json(TABLES);
    if (u === "/api/settings/bigquery" && method === "PUT") return json(JSON.parse(init.body));
    return json({ code: "TEST_UNAVAILABLE" }, 503);
  }) as any;
  return calls;
}
const puts = (calls: Call[]) => calls.filter((c) => c.url === "/api/settings/bigquery" && c.method === "PUT");
const mount = async () => { await act(async () => { render(wrap(<BigQuery />)); }); await screen.findByTestId("bq-save"); };
const field = (value: string) => screen.getByDisplayValue(value) as HTMLInputElement;
const clickSave = async () => { await act(async () => { fireEvent.click(screen.getByTestId("bq-save")); }); };
const confirmBtn = () => screen.getByText("Xác nhận lưu") as HTMLButtonElement;
const typeText = (v: string) => fireEvent.change(screen.getByTestId("bqc-input"), { target: { value: v } });

describe("1.4.16 BigQuery page: typed confirmation of the Save", () => {
  it("nothing changed: Save says so and sends nothing (no box)", async () => {
    const calls = backend();
    await mount();
    await clickSave();
    expect(screen.getByTestId("bqc-nochange").textContent).toContain("Không có thay đổi");
    expect(screen.queryByTestId("bqc-changes")).toBeNull();
    expect(puts(calls)).toEqual([]);
  });

  it("a change opens the box with a field / current / new table of the CHANGED fields only, the no-login warning and no red warning", async () => {
    const calls = backend();
    await mount();
    fireEvent.change(field("asia-southeast1"), { target: { value: "US" } });
    await clickSave();
    const tbl = within(screen.getByTestId("bqc-changes"));
    expect(screen.getByTestId("bqc-row-location")).toBeTruthy();
    expect(tbl.getByText("asia-southeast1")).toBeTruthy();                             // the current value
    expect(tbl.getByText("US")).toBeTruthy();                                          // the value that will be saved
    expect(screen.getByTestId("bqc-changes").querySelectorAll("tbody tr")).toHaveLength(1);
    expect(screen.getByTestId("bqc-no-login").textContent).toContain("không có đăng nhập");
    expect(screen.queryByTestId("bqc-prod-off")).toBeNull();                           // production mode is off: nothing to switch off
    expect(screen.getByTestId("bqc-text").textContent).toMatch(/^LUU-KET-NOI-\d{4}-\d{2}-\d{2}$/);
    expect(puts(calls)).toEqual([]);                                                   // nothing is sent before the confirmation
  });

  it("a wrong text keeps the confirm button locked; Cancel sends nothing", async () => {
    const calls = backend();
    await mount();
    fireEvent.change(field("asia-southeast1"), { target: { value: "US" } });
    await clickSave();
    expect(confirmBtn().disabled).toBe(true);
    typeText("LUU-KET-NOI-2020-01-01");
    expect(confirmBtn().disabled).toBe(true);
    await act(async () => { fireEvent.click(confirmBtn()); });
    expect(puts(calls)).toEqual([]);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(puts(calls)).toEqual([]);
    expect(screen.queryByTestId("bqc-changes")).toBeNull();
  });

  it("the right text unlocks the button: exactly one PUT with the same payload as before (the whole settings object with the edit)", async () => {
    const calls = backend();
    await mount();
    fireEvent.change(field("asia-southeast1"), { target: { value: "US" } });
    await clickSave();
    typeText(screen.getByTestId("bqc-text").textContent ?? "");
    expect(confirmBtn().disabled).toBe(false);
    await act(async () => { fireEvent.click(confirmBtn()); });
    expect(puts(calls)).toHaveLength(1);
    expect(puts(calls)[0].body).toEqual({ ...SETTINGS, location: "US" });
    expect(await screen.findByText("Đã lưu (backend xác nhận).")).toBeTruthy();
    expect(screen.queryByTestId("bqc-changes")).toBeNull();
  });

  it("production mode ON and a connection field changed: red warning that production mode is switched off, with the consequences read from the code", async () => {
    backend({ ...SETTINGS, production_enabled: true });
    await mount();
    fireEvent.change(field("asia-southeast1"), { target: { value: "US" } });
    await clickSave();
    const warn = screen.getByTestId("bqc-prod-off");
    expect(warn.className).toContain("bad");
    expect(warn.textContent).toContain("Thao tác này TẮT chế độ sản xuất BigQuery");
    expect(warn.textContent).toContain("SOURCE_NOT_READY");
    expect(warn.textContent).toContain("đồng bộ D-1");
    expect(warn.textContent).toContain("làm mới dự báo hằng ngày");
    expect(warn.textContent).toContain("Kích hoạt chế độ sản xuất");
  });

  it("production mode ON but only a non-connection field (maximum bytes) changed: no red warning (the server keeps production on)", async () => {
    backend({ ...SETTINGS, production_enabled: true });
    await mount();
    fireEvent.change(field("1000"), { target: { value: "2000" } });
    await clickSave();
    expect(screen.getByTestId("bqc-row-maximum_bytes_billed")).toBeTruthy();
    expect(screen.queryByTestId("bqc-prod-off")).toBeNull();
  });
});
