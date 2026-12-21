import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { I18nProvider } from "./i18n";
import HolidayCalendarCard, { checkDraft } from "./components/HolidayCalendarCard";

// 1.4.17: card "Lịch ngày lễ" (GET/POST/PUT/DELETE /api/holiday-calendar, GET /api/holiday-calendar/history). Backend mocked (unit, fake
// fetch, no network): table grouped by year (newest first, DD/MM/YYYY), validation next to the fields, every write only AFTER the
// confirmation box (cancel = no request), API errors shown, history with who and Vietnam time.
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider>{el}</I18nProvider>;
beforeEach(() => { localStorage.clear(); learnStatus = NEVER; });
afterEach(() => cleanup());

const mk = (id: number, year: number, type: string, from: string, to: string, note = "") =>
  ({ id, year, holiday_type: type, date_from: from, date_to: to, note, created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z" });
const LIST = {
  items: [mk(2, 2026, "Tết Âm lịch", "2026-02-14", "2026-02-22", "Tết 2026"), mk(1, 2026, "Tết Dương lịch", "2026-01-01", "2026-01-01"), mk(3, 2025, "Tết Âm lịch", "2025-01-25", "2025-02-02")],
  type_suggestions: ["Tết Dương lịch", "Tết Âm lịch", "Giỗ Tổ"],
};
const HIST = { items: [
  { id: 2, calendar_id: 2, action: "UPDATE", old: mk(2, 2026, "Tết Âm lịch", "2026-02-14", "2026-02-21"), new: mk(2, 2026, "Tết Âm lịch", "2026-02-14", "2026-02-22"), actor: "Giau", at: "2026-12-18T17:30:00Z" },
  { id: 1, calendar_id: 1, action: "CREATE", old: null, new: mk(1, 2026, "Tết Dương lịch", "2026-01-01", "2026-01-01"), actor: "Giau", at: "2026-12-18T10:00:00Z" },
] };

// GET /api/holiday-effect/status of the block "Học hệ số lễ" (never learned yet by default)
const NEVER = { last_run: null, types: [], history: null, running: false, applied_to_forecast: false };
let learnStatus: unknown = NEVER;
let calls: { url: string; method: string; body: any }[] = [];
const writes = () => calls.filter((c) => c.method !== "GET");
function backend(list: unknown = LIST, writeAnswer: { status: number; body: unknown } = { status: 200, body: { item: {}, changed: true } }, listStatus = 200) {
  calls = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    calls.push({ url: u, method, body: init?.body ? JSON.parse(init.body) : undefined });
    if (method !== "GET") return json(writeAnswer.body, writeAnswer.status);
    if (u.startsWith("/api/holiday-calendar/history")) return json(HIST);
    if (u === "/api/holiday-effect/status") return json(learnStatus);
    if (u.startsWith("/api/holiday-effect/runs")) return json({ scope_key: null, active_run_id: null, items: [] });          // 1.4.18 blocks
    if (u === "/api/settings-advanced") return json({ entries: [], reason_min_length: 10 });
    if (u === "/api/holiday-calendar") return json(list, listStatus);
    return json({ code: "TEST_UNAVAILABLE" }, 503);
  }) as any;
}
const mount = async () => { await act(async () => { render(wrap(<HolidayCalendarCard />)); }); await screen.findByTestId("hc-groups"); };
const type = (id: string, v: string) => fireEvent.change(screen.getByTestId(id), { target: { value: v } });
const click = async (id: string) => { await act(async () => { fireEvent.click(screen.getByTestId(id)); }); };
const fillForm = (t: string, from: string, to: string, note = "") => { type("hc-f-type", t); type("hc-f-from", from); type("hc-f-to", to); type("hc-f-note", note); };

describe("1.4.17 holiday calendar table", () => {
  it("groups by year (newest first) with DD/MM/YYYY and offers the type suggestions", async () => {
    backend();
    await mount();
    const groups = screen.getAllByTestId("hc-year-group");
    expect(groups.map((g) => g.getAttribute("data-year"))).toEqual(["2026", "2025"]);
    expect(screen.getAllByTestId("hc-year-title").map((x) => x.textContent)).toEqual(["Năm 2026", "Năm 2025"]);
    const rows2026 = within(groups[0]).getAllByTestId("hc-row");
    expect(rows2026).toHaveLength(2);
    expect(rows2026[0].textContent).toContain("Tết Dương lịch");          // date_from ascending inside a year
    expect(rows2026[0].textContent).toContain("01/01/2026");
    expect(rows2026[1].textContent).toContain("14/02/2026");
    expect(rows2026[1].textContent).toContain("22/02/2026");
    expect(rows2026[1].textContent).toContain("Tết 2026");
    expect(within(groups[1]).getByTestId("hc-row").textContent).toContain("25/01/2025");
    expect(screen.getByTestId("hc-intro").textContent).toContain("từng loại ngày nghỉ");
    expect(document.querySelectorAll("#hc-type-list option")).toHaveLength(3);
    expect(calls.every((c) => c.method === "GET")).toBe(true);
  });

  it("shows the empty state, and a load error with a reload button", async () => {
    backend({ items: [], type_suggestions: [] });
    await act(async () => { render(wrap(<HolidayCalendarCard />)); });
    expect(await screen.findByTestId("hc-empty")).toBeTruthy();
    cleanup();
    backend({ code: "INTERNAL_ERROR", vi: "Lỗi nội bộ", en: "Internal error", category: "INTERNAL" }, undefined, 500);
    await act(async () => { render(wrap(<HolidayCalendarCard />)); });
    const e = await screen.findByTestId("hc-load-error");
    expect(e.textContent).toContain("Lỗi nội bộ");
    expect(screen.queryByTestId("hc-groups")).toBeNull();
  });
});

describe("1.4.17 holiday calendar validation", () => {
  it("checkDraft: real dates, to >= from, type 1..60, note <= 300, year of the first or last day", () => {
    const ok = { year: "", yearTouched: false, type: "Giỗ Tổ", from: "10/04/2027", to: "10/04/2027", note: "" };
    expect(checkDraft(ok).body).toEqual({ year: 2027, holiday_type: "Giỗ Tổ", date_from: "2027-04-10", date_to: "2027-04-10", note: "" });
    expect(checkDraft({ ...ok, from: "31/02/2027" }).errors.from).toBe("hc.err_from");
    expect(checkDraft({ ...ok, to: "2027-04-10" }).errors.to).toBe("hc.err_to");
    expect(checkDraft({ ...ok, from: "11/04/2027" }).errors.to).toBe("hc.err_range");
    expect(checkDraft({ ...ok, type: "  " }).errors.type).toBe("hc.err_type_empty");
    expect(checkDraft({ ...ok, type: "x".repeat(61) }).errors.type).toBe("hc.err_type_long");
    expect(checkDraft({ ...ok, type: "x".repeat(60) }).errors.type).toBeUndefined();
    expect(checkDraft({ ...ok, note: "n".repeat(301) }).errors.note).toBe("hc.err_note");
    expect(checkDraft({ ...ok, year: "2026", yearTouched: true }).errors.year).toBe("hc.err_year");
    expect(checkDraft({ ...ok, year: "2026", yearTouched: true, from: "30/12/2026", to: "02/01/2027" }).body?.year).toBe(2026);
    expect(checkDraft({ ...ok, year: "1999", yearTouched: true, from: "01/01/1999", to: "01/01/1999" }).errors.year).toBe("hc.err_year");
  });

  it("shows the errors next to the fields and sends nothing (no box, no request)", async () => {
    backend();
    await mount();
    fillForm("", "31/02/2027", "xx");
    await click("hc-submit");
    expect(screen.getByTestId("hc-err-type").textContent).toContain("không được để trống");
    expect(screen.getByTestId("hc-err-from").textContent).toContain("ngày có thật");
    expect(screen.getByTestId("hc-err-to").textContent).toContain("ngày có thật");
    expect(screen.queryByTestId("hc-confirm-text")).toBeNull();
    fillForm("Giỗ Tổ", "12/04/2027", "11/04/2027");
    await click("hc-submit");
    expect(screen.getByTestId("hc-err-to").textContent).toContain("bằng hoặc sau");
    expect(screen.queryByTestId("hc-confirm-text")).toBeNull();
    expect(writes()).toHaveLength(0);
  });
});

describe("1.4.17 holiday calendar writes need the confirmation box", () => {
  it("add: the box names the type and the range; cancel = no request; confirm = POST with confirm=true, then reload", async () => {
    backend();
    await mount();
    fillForm("Giỗ Tổ", "07/04/2027", "07/04/2027", "Mùng 10/3");
    await click("hc-submit");
    const box = screen.getByTestId("hc-confirm-text");
    expect(box.textContent).toContain("Giỗ Tổ");
    expect(box.textContent).toContain("07/04/2027");
    expect(screen.getByText("Xác nhận thêm kỳ lễ")).toBeTruthy();
    expect(writes()).toHaveLength(0);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(screen.queryByTestId("hc-confirm-text")).toBeNull();
    expect(writes()).toHaveLength(0);
    await click("hc-submit");
    await act(async () => { fireEvent.click(screen.getByText("Thêm", { selector: ".modal button" })); });
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({ url: "/api/holiday-calendar", method: "POST",
      body: { year: 2027, holiday_type: "Giỗ Tổ", date_from: "2027-04-07", date_to: "2027-04-07", note: "Mùng 10/3", confirm: true } });
    expect(await screen.findByText("Đã thêm kỳ lễ.")).toBeTruthy();
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/holiday-calendar" && c.method === "GET")).toHaveLength(2));
    expect((screen.getByTestId("hc-f-type") as HTMLInputElement).value).toBe("");
  });

  it("edit: the form is filled from the row, the box shows old -> new, PUT only after confirm", async () => {
    backend();
    await mount();
    await click("hc-edit-2");
    expect((screen.getByTestId("hc-f-from") as HTMLInputElement).value).toBe("14/02/2026");
    expect((screen.getByTestId("hc-f-year") as HTMLInputElement).value).toBe("2026");
    type("hc-f-to", "23/02/2026");
    await click("hc-submit");
    const box = screen.getByTestId("hc-confirm-text");
    expect(box.textContent).toContain("Tết Âm lịch");
    expect(box.textContent).toContain("22/02/2026 → 23/02/2026");
    expect(writes()).toHaveLength(0);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(writes()).toHaveLength(0);
    await click("hc-submit");
    await act(async () => { fireEvent.click(screen.getByText("Lưu thay đổi", { selector: ".modal button" })); });
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({ url: "/api/holiday-calendar/2", method: "PUT",
      body: { year: 2026, holiday_type: "Tết Âm lịch", date_from: "2026-02-14", date_to: "2026-02-23", note: "Tết 2026", confirm: true } });
    expect(await screen.findByText("Đã sửa kỳ lễ.")).toBeTruthy();
  });

  it("delete: the box names the type and the range; cancel = no request; confirm = DELETE ?confirm=true", async () => {
    backend();
    await mount();
    await click("hc-delete-3");
    const box = screen.getByTestId("hc-confirm-text");
    expect(box.textContent).toContain("Tết Âm lịch");
    expect(box.textContent).toContain("25/01/2025");
    expect(box.textContent).toContain("02/02/2025");
    expect(screen.getByText("Xác nhận xóa kỳ lễ")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(writes()).toHaveLength(0);
    await click("hc-delete-3");
    await act(async () => { fireEvent.click(screen.getByText("Xóa", { selector: ".modal button" })); });
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({ url: "/api/holiday-calendar/3?confirm=true", method: "DELETE" });
    expect(await screen.findByText("Đã xóa kỳ lễ.")).toBeTruthy();
  });

  it("shows the API error (bilingual message + code) and keeps the form", async () => {
    backend(LIST, { status: 409, body: { code: "HOLIDAY_DUPLICATE", vi: "Đã có kỳ lễ cùng loại, cùng ngày — chưa lưu gì.", en: "Duplicate period.", category: "VALIDATION" } });
    await mount();
    fillForm("Giỗ Tổ", "07/04/2027", "07/04/2027");
    await click("hc-submit");
    await act(async () => { fireEvent.click(screen.getByText("Thêm", { selector: ".modal button" })); });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Đã có kỳ lễ cùng loại");
    expect(alert.textContent).toContain("HOLIDAY_DUPLICATE");
    expect((screen.getByTestId("hc-f-type") as HTMLInputElement).value).toBe("Giỗ Tổ");
    expect(screen.queryByText("Đã thêm kỳ lễ.")).toBeNull();
  });
});

describe("1.4.17 holiday calendar history", () => {
  it("is read only when opened; shows who, Vietnam time, action and old -> new", async () => {
    backend();
    await mount();
    expect(calls.some((c) => c.url.startsWith("/api/holiday-calendar/history"))).toBe(false);
    await click("hc-hist-toggle");
    const rows = await screen.findAllByTestId("hc-hist-row");
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain("Giau");
    expect(rows[0].textContent).toContain("19/12/2026 00:30");          // 2026-12-18T17:30Z = 00:30 on 19/12 in Vietnam
    expect(rows[0].textContent).toContain("Sửa");
    expect(rows[0].textContent).toContain("21/02/2026 → 22/02/2026");
    expect(rows[1].textContent).toContain("Thêm");
    expect(rows[1].textContent).toContain("Tết Dương lịch");
    expect(rows[1].textContent).toContain("18/12/2026 17:00");          // 10:00Z = 17:00 in Vietnam
    expect(calls.every((c) => c.method === "GET")).toBe(true);
  });
});

describe("1.4.17 block Học hệ số lễ (POST /api/holiday-effect/learn, GET /api/holiday-effect/status)", () => {
  const DONE = {
    last_run: { run_id: "HLR-1", status: "DONE", started_at: "2026-12-19T03:00:00Z", finished_at: "2026-12-19T03:04:00Z", summary: {} },
    types: [{ holiday_type: "Tết Âm lịch", window: [-7, 8], confidence_levels: { CAO: 10, TRUNG_BINH: 6 }, n_sku_own: 1200, n_sku_group: 5400, years: [2025, 2026], last_data_day: "2026-03-05" }],
    history: { min_date: "2024-11-02", max_date: "2026-12-18", n_rows: 100, n_days: 777 }, running: false, applied_to_forecast: false,
  };

  it("shows the never-run state and says the result is applied only while the holiday factor switch is ON", async () => {
    backend();
    await mount();
    expect((await screen.findByTestId("hl-last")).textContent).toContain("Chưa học lần nào");
    expect(screen.getByTestId("hl-intro").textContent).toContain("công tắc hệ số lễ BẬT");
    expect(screen.getByTestId("hl-intro").textContent).toContain("tắt công tắc để không áp");
    expect(screen.queryByTestId("hl-types")).toBeNull();
  });

  it("shows the last run (Vietnam time), the window, the confidence and the SKU own / group counts", async () => {
    learnStatus = DONE;
    backend();
    await mount();
    const last = await screen.findByTestId("hl-last");
    expect(last.textContent).toContain("Xong");
    expect(last.textContent).toContain("19/12/2026 10:00");              // 03:00Z = 10:00 in Vietnam
    expect(screen.getByTestId("hl-history").textContent).toContain("02/11/2024");
    const row = screen.getByTestId("hl-type-row");
    expect(row.textContent).toContain("Tết Âm lịch");
    expect(row.textContent).toContain("từ -7 đến +8 ngày");
    expect(row.textContent).toContain("Cao (10)");
    expect(row.textContent).toContain("1200");
    expect(row.textContent).toContain("5400");
    expect(row.textContent).toContain("2025, 2026");
  });

  it("the button opens a confirmation box first; cancel = no request; confirm = POST confirm=true", async () => {
    backend(LIST, { status: 202, body: { job_id: "JOB-1", already_active: false } });
    await mount();
    await screen.findByTestId("hl-last");
    await click("hl-learn");
    const box = screen.getByTestId("hl-confirm-text");
    expect(box.textContent).toContain("3,7 GB");
    expect(box.textContent).toContain("áp vào số dự báo của các file Excel kế tiếp");
    expect(writes()).toHaveLength(0);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(screen.queryByTestId("hl-confirm-text")).toBeNull();
    expect(writes()).toHaveLength(0);
    await click("hl-learn");
    await act(async () => { fireEvent.click(screen.getByText("Học ngay", { selector: ".modal button" })); });
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({ url: "/api/holiday-effect/learn", method: "POST", body: { confirm: true } });
    expect(await screen.findByText("Đã bắt đầu học hệ số lễ (áp vào Excel kế tiếp nếu công tắc hệ số lễ BẬT).")).toBeTruthy();
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/holiday-effect/status")).toHaveLength(2));
  });

  it("shows a refusal of the heavy-job gate (bilingual message + code)", async () => {
    backend(LIST, { status: 409, body: { code: "LOW_FREE_RAM", vi: "RAM trống thấp hơn ngưỡng.", en: "Free RAM below the threshold.", category: "CONFIG" } });
    await mount();
    await screen.findByTestId("hl-last");
    await click("hl-learn");
    await act(async () => { fireEvent.click(screen.getByText("Học ngay", { selector: ".modal button" })); });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("RAM trống thấp hơn ngưỡng");
    expect(alert.textContent).toContain("LOW_FREE_RAM");
  });

  it("disables the button while a run is under way", async () => {
    learnStatus = { ...DONE, running: true };
    backend();
    await mount();
    expect((await screen.findByTestId("hl-last")).textContent).toContain("Đang học");
    expect((screen.getByTestId("hl-learn") as HTMLButtonElement).disabled).toBe(true);
  });
});
