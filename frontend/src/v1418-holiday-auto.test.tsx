import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { I18nProvider } from "./i18n";
import HolidayCalendarCard, { checkDraft } from "./components/HolidayCalendarCard";

// 1.4.18: the new parts of the card "Lịch ngày lễ": anchor day, "no learned data -> x1.0" and "learn again" warnings, increase ceiling status,
// learning settings (saved through the guarded preview / apply of Advanced settings), learning runs with undo and approve of a HELD run.
// Backend mocked (unit, fake fetch, no network). Every write only AFTER its confirmation box (cancel = no request).
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider>{el}</I18nProvider>;

const mk = (id: number, year: number, type: string, from: string, to: string, anchor: string | null = null) =>
  ({ id, year, holiday_type: type, date_from: from, date_to: to, note: "", anchor_date: anchor, created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z" });
const LIST = {
  items: [mk(2, 2027, "Tết Âm lịch", "2027-02-04", "2027-02-12", "2027-02-06"), mk(1, 2027, "Giỗ Tổ", "2027-04-16", "2027-04-16"), mk(3, 2026, "Tết Âm lịch", "2026-02-14", "2026-02-22")],
  type_suggestions: ["Tết Dương lịch", "Tết Âm lịch", "Giỗ Tổ"],
};

const entry = (key: string, value: unknown, def: unknown) => ({ section: "holiday_effect", key, value, default: def });
function advanced(over: Record<string, unknown> = {}) {
  const v: Record<string, unknown> = { enabled: true, auto_learn_enabled: true, auto_learn_days_before: 31, max_increase_mode: "auto", max_increase: 1.5, max_increase_hard: 2.0, ...over };
  return { entries: [entry("enabled", v.enabled, true), entry("auto_learn_enabled", v.auto_learn_enabled, true), entry("auto_learn_days_before", v.auto_learn_days_before, 31),
    entry("max_increase_mode", v.max_increase_mode, "auto"), entry("max_increase", v.max_increase, 1.5), entry("max_increase_hard", v.max_increase_hard, 2.0),
    entry("auto_learn_max_total_change_pct", v.auto_learn_max_total_change_pct ?? 5, 5), entry("auto_learn_max_day_change_pct", v.auto_learn_max_day_change_pct ?? 15, 15)],
  reason_min_length: 10, confirm_texts: { PURCHASE: "X" } };
}
const AUTO = {
  enabled: true, days_before: 31, relearn_types: {}, relearn_warning: false, awaiting_approval: false, check_time: "04:00", max_total_change_pct: 5,
  upcoming: [
    { holiday_type: "Tết Âm lịch", date_from: "2027-02-04", date_to: "2027-02-12", days_to_start: 20, learned: true, no_learned_data: false, due_reasons: [], factor_note: null },
    { holiday_type: "Giỗ Tổ", date_from: "2027-04-16", date_to: "2027-04-16", days_to_start: 20, learned: false, no_learned_data: true, due_reasons: [], factor_note: "x1.0" },
  ],
  held_warning: false, held_run: null, ceiling_mode: "auto", ceiling_in_use: { default: 1.5, by_type: { "Tết Âm lịch": 1.62 } },
};
const STATUS = {
  last_run: { run_id: "HLR-2", status: "DONE", started_at: "2026-12-19T03:00:00Z", finished_at: "2026-12-19T03:04:00Z", summary: {} },
  types: [{ holiday_type: "Tết Âm lịch", window: [-7, 8], confidence_levels: { CAO: 10 }, n_sku_own: 10, n_sku_group: 20, years: [2025, 2026], last_data_day: "2026-03-05" }],
  history: null, running: false, applied_to_forecast: true, auto: AUTO,
};
const run = (id: string, status: string, over: Record<string, unknown> = {}) => ({
  run_id: id, started_at: "2026-12-19T03:00:00Z", finished_at: "2026-12-19T03:04:00Z", status, active: false, trigger: "MANUAL",
  types: [{ holiday_type: "Tết Âm lịch", window: [-7, 8], years: [2025, 2026], ceiling: 1.62 }],
  ceiling: { "Tết Âm lịch": { value: 1.62, q85: 1.7, n_years: 2, reason_vi: "mức 85 % của các hệ số, 2 năm", reason_en: "85th percentile, 2 years" } },
  gate: null, undo: null, error: null, ...over,
});
const RUNS = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [run("HLR-3", "UNDONE", { trigger: "AUTO", started_at: "2026-12-20T03:00:00Z", gate: { ok: true, failed: [], change_pct: 1.2, items: [] } }), run("HLR-2", "DONE", { active: true, trigger: "AUTO", gate: { ok: true, failed: [], change_pct: 0.4, items: [] } })] };

let status: any, runs: any, adv: any;
let calls: { url: string; method: string; body: any }[] = [];
const writes = () => calls.filter((c) => c.method !== "GET");
let answers: Record<string, { status: number; body: unknown }> = {};
function backend() {
  calls = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    const u = String(url), method = init?.method ?? "GET";
    calls.push({ url: u, method, body: init?.body ? JSON.parse(init.body) : undefined });
    if (method !== "GET") {
      const a = answers[`${method} ${u.split("?")[0]}`];
      if (a) return json(a.body, a.status);
      if (u === "/api/settings-advanced/preview") return json({ changes: [], changed: [], needs_confirm_text: false, needs_reason: false, needs_acknowledged: false, confirm_text: null, warnings: ["NO_CHANGE"], busy: null });
      return json({ ok: true, changed: true, item: {} });
    }
    if (u === "/api/holiday-calendar") return json(LIST);
    if (u === "/api/holiday-effect/status") return json(status);
    if (u.startsWith("/api/holiday-effect/runs")) return json(runs);
    if (u === "/api/settings-advanced") return json(adv);
    return json({ code: "TEST_UNAVAILABLE" }, 503);
  }) as any;
}
beforeEach(() => { localStorage.clear(); status = STATUS; runs = RUNS; adv = advanced(); answers = {}; });
afterEach(() => cleanup());

const mount = async () => { backend(); await act(async () => { render(wrap(<HolidayCalendarCard />)); }); await screen.findByTestId("hc-groups"); await screen.findByTestId("hs-days"); await screen.findByTestId("hr-table"); };
const type = (id: string, v: string) => fireEvent.change(screen.getByTestId(id), { target: { value: v } });
const click = async (id: string) => { await act(async () => { fireEvent.click(screen.getByTestId(id)); }); };
const modalBtn = async (label: string) => { await act(async () => { fireEvent.click(screen.getByText(label, { selector: ".modal button" })); }); };

describe("1.4.18 anchor day of a holiday period", () => {
  it("shows the anchor day in the row (empty = first day of the period)", async () => {
    await mount();
    const rows = screen.getAllByTestId("hc-row");
    const anchors = rows.map((r) => within(r).getByTestId("hc-row-anchor").textContent);
    expect(anchors).toContain("06/02/2027");
    expect(anchors.filter((a) => a === "= ngày đầu kỳ")).toHaveLength(2);
    expect(screen.getByTestId("hc-form").textContent).toContain("Để trống = ngày đầu kỳ nghỉ");
  });

  it("checkDraft: the anchor day is optional, must be a real date inside the period", () => {
    const ok = { year: "", yearTouched: false, type: "Giỗ Tổ", from: "10/04/2027", to: "12/04/2027", note: "" };
    expect(checkDraft(ok).body?.anchor_date).toBeUndefined();
    expect(checkDraft({ ...ok, anchor: "11/04/2027" }).body?.anchor_date).toBe("2027-04-11");
    expect(checkDraft({ ...ok, anchor: "13/04/2027" }).errors.anchor).toBe("hc.err_anchor");
    expect(checkDraft({ ...ok, anchor: "09/04/2027" }).errors.anchor).toBe("hc.err_anchor");
    expect(checkDraft({ ...ok, anchor: "31/02/2027" }).errors.anchor).toBe("hc.err_anchor");
  });

  it("add: an empty anchor box sends anchor_date null; the box is never pre-filled", async () => {
    await mount();
    expect((screen.getByTestId("hc-f-anchor") as HTMLInputElement).value).toBe("");
    type("hc-f-type", "Quốc khánh"); type("hc-f-from", "01/09/2027"); type("hc-f-to", "02/09/2027");
    await click("hc-submit");
    await modalBtn("Thêm");
    expect(writes()).toHaveLength(1);
    expect(writes()[0].body).toMatchObject({ holiday_type: "Quốc khánh", anchor_date: null, confirm: true });
  });

  it("add with an anchor day: sent as ISO; an anchor outside the period is refused before any box", async () => {
    await mount();
    type("hc-f-type", "Quốc khánh"); type("hc-f-from", "01/09/2027"); type("hc-f-to", "02/09/2027"); type("hc-f-anchor", "05/09/2027");
    await click("hc-submit");
    expect(screen.getByTestId("hc-err-anchor").textContent).toContain("nằm trong kỳ nghỉ");
    expect(screen.queryByTestId("hc-confirm-text")).toBeNull();
    type("hc-f-anchor", "02/09/2027");
    await click("hc-submit");
    await modalBtn("Thêm");
    expect(writes()[0].body).toMatchObject({ anchor_date: "2027-09-02" });
  });

  it("edit: an untouched anchor box keeps the stored anchor (key not sent); clearing it sends null; the box shows the diff", async () => {
    await mount();
    await click("hc-edit-2");
    expect((screen.getByTestId("hc-f-anchor") as HTMLInputElement).value).toBe("06/02/2027");
    type("hc-f-note", "ghi chú");
    await click("hc-submit");
    expect(screen.getByTestId("hc-confirm-text").textContent).not.toContain("Ngày neo");
    await modalBtn("Lưu thay đổi");
    expect(writes()).toHaveLength(1);
    expect("anchor_date" in writes()[0].body).toBe(false);
    expect(writes()[0]).toMatchObject({ url: "/api/holiday-calendar/2", method: "PUT" });
    await screen.findByText("Đã sửa kỳ lễ.");

    await click("hc-edit-2");
    type("hc-f-anchor", "");
    await click("hc-submit");
    const box = screen.getByTestId("hc-confirm-text");
    expect(box.textContent).toContain("Ngày neo: 06/02/2027 → = ngày đầu kỳ");
    expect(screen.getByTestId("hc-confirm-note").textContent).toContain("Đổi ngày neo");
    await modalBtn("Lưu thay đổi");
    expect(writes()[1].body).toMatchObject({ anchor_date: null });
  });
});

describe("1.4.18 warnings and status of the learning", () => {
  it("a holiday without past data says it is not learned and runs at x1,0 (row + upcoming list); a learned one does not", async () => {
    await mount();
    const rows = screen.getAllByTestId("hc-row");
    const giỗ = rows.find((r) => r.textContent!.includes("Giỗ Tổ"))!;
    expect(within(giỗ).getByTestId("hc-row-nodata").textContent).toBe("chưa có dữ liệu học, đang x1,0");
    expect(rows.filter((r) => within(r).queryByTestId("hc-row-nodata"))).toHaveLength(1);
    const up = screen.getAllByTestId("hl-up-row");
    expect(up.map((u) => u.getAttribute("data-nodata"))).toEqual(["0", "1"]);
    expect(within(up[1]).getByTestId("hl-up-nodata").textContent).toContain("đang x1,0");
    expect(screen.getByTestId("hl-up-title").textContent).toContain("31 ngày");
  });

  it("shows the automatic ceiling of the latest applied learning with its reason, and the hard ceiling", async () => {
    await mount();
    const c = screen.getByTestId("hl-ceiling").textContent!;
    expect(c).toContain("Tết Âm lịch = x1,62 (mức 85 % của các hệ số, 2 năm)");
    expect(c).toContain("Trần cứng: x2");
    expect(screen.getByTestId("hs-hard").textContent).toBe("2");
  });

  it("fixed mode says so; auto mode without a computed ceiling says the fixed one is used", async () => {
    status = { ...STATUS, auto: { ...AUTO, ceiling_mode: "fixed", ceiling_in_use: { default: 1.5, by_type: {} } } };
    await mount();
    expect(screen.getByTestId("hl-ceiling").textContent).toContain("Cố định x1,5");
    cleanup();
    status = { ...STATUS, auto: { ...AUTO, ceiling_in_use: { default: 1.5, by_type: {} } } };
    await mount();
    expect(screen.getByTestId("hl-ceiling").textContent).toContain("chưa có trần tự tính");
  });

  it("warns which types need learning again when the calendar or an anchor day changed since the run in use", async () => {
    status = { ...STATUS, auto: { ...AUTO, relearn_types: { "Tết Âm lịch": "anchor_changed" }, relearn_warning: true } };
    await mount();
    const w = screen.getByTestId("hl-relearn");
    expect(w.textContent).toContain("Cần học lại: Tết Âm lịch");
    expect(w.textContent).toContain("x1,0");
  });

  it("no relearn warning, no 'auto' part (an old answer) and no crash", async () => {
    status = { ...STATUS, auto: null };
    await mount();
    expect(screen.queryByTestId("hl-relearn")).toBeNull();
    expect(screen.queryByTestId("hl-auto")).toBeNull();
    expect(screen.queryByTestId("hc-row-nodata")).toBeNull();
  });

  it("deleting a type that has a learned factor shows a note in the box; renaming it too", async () => {
    await mount();
    await click("hc-delete-3");
    expect(screen.getByTestId("hc-confirm-note").textContent).toContain("đã có hệ số học");
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    await click("hc-edit-3");
    type("hc-f-type", "Tết Nguyên Đán");
    await click("hc-submit");
    expect(screen.getByTestId("hc-confirm-note").textContent).toContain("Đổi tên loại lễ");
    expect(writes()).toHaveLength(0);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    await click("hc-delete-1");                                     // "Giỗ Tổ": nothing learned -> no note
    expect(screen.queryByTestId("hc-confirm-note")).toBeNull();
  });
});

describe("1.4.18 learning settings (saved through the guarded preview / apply)", () => {
  const PREVIEW = { changes: [{ section: "holiday_effect", key: "auto_learn_enabled", risk: "PURCHASE", from: true, to: false, changed: true },
    { section: "holiday_effect", key: "auto_learn_days_before", risk: "PURCHASE", from: 31, to: 45, changed: true }],
  changed: ["holiday_effect.auto_learn_enabled", "holiday_effect.auto_learn_days_before"], max_risk: "PURCHASE", needs_confirm_text: true, needs_reason: true,
  needs_acknowledged: false, confirm_text: "DOI-CAI-DAT-ANH-HUONG-MUA-HANG-2026-12-21", warnings: ["PURCHASE_NUMBERS_CHANGE"], notes: [], busy: null };

  it("shows each setting with a plain description and its default; nothing is sent until saved", async () => {
    await mount();
    expect((screen.getByTestId("hs-auto") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByTestId("hs-enabled") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByTestId("hs-days") as HTMLInputElement).value).toBe("31");
    expect((screen.getByTestId("hs-mode-auto") as HTMLInputElement).checked).toBe(true);
    expect(screen.queryByTestId("hs-fixed")).toBeNull();
    const txt = screen.getByTestId("hs-block").textContent!;
    expect(txt).toContain("Học tự động");
    expect(txt).toContain("mặc định: Bật");
    expect(txt).toContain("Mặc định 31, từ 1 đến 120");
    expect((screen.getByTestId("hs-save") as HTMLButtonElement).disabled).toBe(true);
    expect(writes()).toHaveLength(0);
  });

  it("toggle + number: preview first, then the box asks the typed line and a reason; cancel = no apply; apply sends expected values", async () => {
    answers["POST /api/settings-advanced/preview"] = { status: 200, body: PREVIEW };
    answers["POST /api/settings-advanced/apply"] = { status: 200, body: { applied: [], versions: {}, audit_id: 9 } };
    await mount();
    await act(async () => { fireEvent.click(screen.getByTestId("hs-auto")); });
    type("hs-days", "45");
    await click("hs-save");
    expect(writes().map((w) => w.url)).toEqual(["/api/settings-advanced/preview"]);
    expect(writes()[0].body).toEqual({ changes: [{ section: "holiday_effect", key: "auto_learn_enabled", value: false }, { section: "holiday_effect", key: "auto_learn_days_before", value: 45 }] });
    const box = screen.getByTestId("hs-confirm-text");
    expect(box.textContent).toContain("Học tự động: Bật → Tắt");
    expect(box.textContent).toContain("Số ngày học trước kỳ lễ: 31 → 45");
    expect(screen.getByTestId("hs-confirm-line").textContent).toBe(PREVIEW.confirm_text);
    const confirmBtn = screen.getByText("Lưu thay đổi", { selector: ".modal button" }) as HTMLButtonElement;
    expect(confirmBtn.disabled).toBe(true);
    fireEvent.change(screen.getByTestId("hs-typed"), { target: { value: PREVIEW.confirm_text } });
    expect(confirmBtn.disabled).toBe(true);                                         // the reason is still missing
    fireEvent.change(screen.getByTestId("hs-reason"), { target: { value: "học thủ công trước Tết" } });
    expect(confirmBtn.disabled).toBe(false);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(writes()).toHaveLength(1);                                                // cancel: no apply
    await click("hs-save");
    fireEvent.change(screen.getByTestId("hs-typed"), { target: { value: PREVIEW.confirm_text } });
    fireEvent.change(screen.getByTestId("hs-reason"), { target: { value: "học thủ công trước Tết" } });
    await modalBtn("Lưu thay đổi");
    const apply = writes().find((w) => w.url === "/api/settings-advanced/apply")!;
    expect(apply.body).toMatchObject({
      changes: [{ section: "holiday_effect", key: "auto_learn_enabled", value: false }, { section: "holiday_effect", key: "auto_learn_days_before", value: 45 }],
      expected: { holiday_effect: { auto_learn_enabled: true, auto_learn_days_before: 31 } }, confirm_text: PREVIEW.confirm_text, reason: "học thủ công trước Tết", acknowledged: false });
    expect(await screen.findByText(/Đã lưu cài đặt hệ số lễ/)).toBeTruthy();
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/settings-advanced" && c.method === "GET")).toHaveLength(2));
  });

  it("the ceiling mode is a choice Tự động / Cố định; Cố định shows the number box and checks it", async () => {
    await mount();
    await act(async () => { fireEvent.click(screen.getByTestId("hs-mode-fixed")); });
    const box = screen.getByTestId("hs-fixed") as HTMLInputElement;
    expect(box.value).toBe("1.5");
    type("hs-fixed", "7");
    expect(screen.getByTestId("hs-err-fixed").textContent).toContain("từ 1 đến 5");
    expect((screen.getByTestId("hs-save") as HTMLButtonElement).disabled).toBe(true);
    type("hs-fixed", "1.8");
    expect((screen.getByTestId("hs-save") as HTMLButtonElement).disabled).toBe(false);
    answers["POST /api/settings-advanced/preview"] = { status: 200, body: { ...PREVIEW, changes: [], changed: [] , warnings: ["NO_CHANGE"] } };
    await click("hs-save");
    expect(writes()[0].body.changes).toEqual([{ section: "holiday_effect", key: "max_increase_mode", value: "fixed" }, { section: "holiday_effect", key: "max_increase", value: 1.8 }]);
    expect(await screen.findByText("Chưa đổi gì.")).toBeTruthy();                   // nothing to confirm: no box, no apply
    expect(writes()).toHaveLength(1);
  });

  it("days outside 1..120 are refused before any request", async () => {
    await mount();
    type("hs-days", "0");
    expect(screen.getByTestId("hs-err-days").textContent).toContain("từ 1 đến 120");
    expect((screen.getByTestId("hs-save") as HTMLButtonElement).disabled).toBe(true);
    type("hs-days", "12.5");
    expect((screen.getByTestId("hs-save") as HTMLButtonElement).disabled).toBe(true);
    expect(writes()).toHaveLength(0);
  });

  it("a refused apply is shown with its code and the form is kept", async () => {
    answers["POST /api/settings-advanced/preview"] = { status: 200, body: PREVIEW };
    answers["POST /api/settings-advanced/apply"] = { status: 409, body: { code: "SETTINGS_CHANGED_ELSEWHERE", vi: "Cài đặt đã được đổi ở nơi khác.", en: "Changed elsewhere.", category: "CONFLICT" } };
    await mount();
    await act(async () => { fireEvent.click(screen.getByTestId("hs-auto")); });
    await click("hs-save");
    fireEvent.change(screen.getByTestId("hs-typed"), { target: { value: PREVIEW.confirm_text } });
    fireEvent.change(screen.getByTestId("hs-reason"), { target: { value: "đổi thử nghiệm" } });
    await modalBtn("Lưu thay đổi");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Cài đặt đã được đổi ở nơi khác");
    expect((screen.getByTestId("hs-auto") as HTMLInputElement).checked).toBe(false);
  });
});

describe("1.4.18 learning runs, undo and approve", () => {
  it("lists the runs: time (Vietnam), automatic / manual, window, automatic ceiling, check result, status", async () => {
    await mount();
    const rows = screen.getAllByTestId("hr-row");
    expect(rows).toHaveLength(2);
    expect(rows[0].getAttribute("data-status")).toBe("UNDONE");
    expect(rows[0].textContent).toContain("20/12/2026 10:00");
    expect(rows[0].textContent).toContain("Tự động");
    expect(rows[0].textContent).toContain("Tết Âm lịch: -7 … +8");
    expect(rows[0].textContent).toContain("Tết Âm lịch: x1,62");
    expect(rows[0].textContent).toContain("Đạt");
    expect(rows[0].textContent).toContain("Đã hoàn tác");
    expect(rows[1].getAttribute("data-active")).toBe("1");
    expect(rows[1].textContent).toContain("Đã áp dụng");
    expect(rows[1].textContent).toContain("đang dùng");
    expect(screen.queryByTestId("hr-held")).toBeNull();
  });

  it("undo: a confirmation box first (cancel = no request); confirm = POST /undo confirm=true, then reload", async () => {
    answers["POST /api/holiday-effect/undo"] = { status: 200, body: { undone_run_id: "HLR-2", active_run_id: null, message: "ok" } };
    await mount();
    await click("hr-undo");
    expect(screen.getByTestId("hr-undo-text").textContent).toContain("UNDONE");
    expect(writes()).toHaveLength(0);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(writes()).toHaveLength(0);
    await click("hr-undo");
    await modalBtn("Hoàn tác");
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({ url: "/api/holiday-effect/undo", method: "POST", body: { confirm: true } });
    expect(await screen.findByText(/Đã quay về lần học trước/)).toBeTruthy();
    await waitFor(() => expect(calls.filter((c) => c.url.startsWith("/api/holiday-effect/runs"))).toHaveLength(2));
  });

  it("undo is disabled while no learning run is in use; its refusal is shown", async () => {
    runs = { ...RUNS, active_run_id: null, items: [run("HLR-1", "UNDONE")] };
    await mount();
    expect((screen.getByTestId("hr-undo") as HTMLButtonElement).disabled).toBe(true);
    cleanup();
    runs = RUNS;
    answers["POST /api/holiday-effect/undo"] = { status: 409, body: { code: "HOLIDAY_UNDO_NOTHING", vi: "Không có lần học trước đó để quay về — chưa đổi gì.", en: "Nothing to go back to.", category: "STATE" } };
    await mount();
    await click("hr-undo");
    await modalBtn("Hoàn tác");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("HOLIDAY_UNDO_NOTHING");
  });

  const HELD = run("HLR-4", "HELD", { trigger: "AUTO", started_at: "2026-12-21T03:00:00Z", types: [{ holiday_type: "Giỗ Tổ", window: [-3, 2], years: [2026], ceiling: null }], ceiling: null,
    gate: { ok: false, failed: ["tong_ngay_le", "cho_duyet"], change_pct: 7.25, items: [] } });

  // A2 (22/12/2026): "cho_duyet" is now only the first learning AFTER the owner's undo (not the first learning of the tool); the note says so
  it("a HELD run: a clear warning with the reason, 'first learning after your undo' note, and Duyệt và áp dụng behind a confirmation box", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [HELD] };
    status = { ...STATUS, auto: { ...AUTO, awaiting_approval: true, held_warning: true, held_run: { run_id: "HLR-4", failed: ["cho_duyet"], change_pct: null } } };
    answers["POST /api/holiday-effect/approve"] = { status: 200, body: { approved_run_id: "HLR-4", active_run_id: "HLR-4" } };
    await mount();
    const w = screen.getByTestId("hr-held");
    expect(w.textContent).toContain("đang bị giữ lại, chưa áp vào số dự báo");
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("tổng các ngày quanh lễ đổi quá mức cho phép");
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("7,25 %");
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("lần học đầu tiên sau khi bạn hoàn tác, chờ bạn duyệt");
    expect(screen.getByTestId("hr-held-after-undo").textContent).toContain("sau khi bạn hoàn tác");
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("Chưa áp lần học này");       // no run in use: the days stay x1,0
    expect(screen.getByTestId("hr-row").textContent).toContain("Đang giữ (chưa áp dụng)");
    expect(screen.getByTestId("hr-row").textContent).toContain("Không đạt");
    await click("hr-approve");
    expect(screen.getByTestId("hr-approve-text").textContent).toContain("DONE");
    expect(writes()).toHaveLength(0);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(writes()).toHaveLength(0);
    await click("hr-approve");
    await modalBtn("Duyệt và áp dụng");
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({ url: "/api/holiday-effect/approve", method: "POST", body: { confirm: true, run_id: "HLR-4" } });
    expect(await screen.findByText(/Đã duyệt lần học/)).toBeTruthy();
  });

  it("a HELD run older than the run in use cannot be approved (no warning, no button); an approve refusal is shown", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-5", items: [run("HLR-5", "DONE", { active: true }), { ...HELD, started_at: "2026-12-01T03:00:00Z" }] };
    await mount();
    expect(screen.queryByTestId("hr-held")).toBeNull();
    expect(screen.queryByTestId("hr-approve")).toBeNull();
    cleanup();
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [{ ...HELD, gate: { ok: false, failed: ["tong_ngay_le"], change_pct: 9.5, items: [] } }, run("HLR-2", "DONE", { active: true })] };
    answers["POST /api/holiday-effect/approve"] = { status: 409, body: { code: "HOLIDAY_APPROVE_NOTHING", vi: "Không có lần học đang giữ lại nào duyệt được — chưa đổi gì.", en: "Nothing to approve.", category: "STATE" } };
    await mount();
    expect(screen.queryByTestId("hr-held-after-undo")).toBeNull();                     // no "cho_duyet": not the first learning after an undo
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("Giữ hệ số lần trước");
    await click("hr-approve");
    await modalBtn("Duyệt và áp dụng");
    const alert = await screen.findAllByRole("alert");
    expect(alert.some((a) => a.textContent!.includes("HOLIDAY_APPROVE_NOTHING"))).toBe(true);
  });

  it("empty list and a load error of the runs are shown", async () => {
    runs = { scope_key: null, active_run_id: null, items: [] };
    backend();
    await act(async () => { render(wrap(<HolidayCalendarCard />)); });
    expect(await screen.findByTestId("hr-empty")).toBeTruthy();
    cleanup();
    globalThis.fetch = vi.fn(async (url: any) => {
      const u = String(url);
      if (u.startsWith("/api/holiday-effect/runs")) return json({ code: "INTERNAL_ERROR", vi: "Lỗi nội bộ", en: "Internal error", category: "INTERNAL" }, 500);
      if (u === "/api/holiday-calendar") return json(LIST);
      if (u === "/api/holiday-effect/status") return json(STATUS);
      if (u === "/api/settings-advanced") return json(advanced());
      return json({ code: "TEST_UNAVAILABLE" }, 503);
    }) as any;
    await act(async () => { render(wrap(<HolidayCalendarCard />)); });
    expect((await screen.findByTestId("hr-load-error")).textContent).toContain("Không tải được lịch sử các lần học");
  });
});

describe("1.4.18 plain texts of the runs block (C-2)", () => {
  const BAD = run("HLR-6", "HELD", { trigger: "AUTO", started_at: "2026-12-21T03:00:00Z", types: [{ holiday_type: "Giỗ Tổ", window: [-3, 2], years: [2026], ceiling: null }], ceiling: null,
    error: "Traceback: KeyError 'x'",
    gate: { ok: false, failed: ["kiem_chung:lam_tron_trung_ban_chinh_thuc", "kiem_chung:muc_la_moi", "lam_tron_file", "ma_la_xyz", "cho_duyet"], change_pct: null, items: [] } });
  const RAW = /kiem_chung|lam_tron|muc_la|ma_la|cho_duyet|_/;

  it("never shows a raw gate code: known codes, kiem_chung:<x> and unknown codes are sentences; status labels carry no code in brackets", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [BAD, run("HLR-1", "UNDONE")] };
    await mount();
    const reason = screen.getByTestId("hr-held-reason").textContent!;
    expect(reason).toContain("làm tròn không khớp bản chính thức");           // kiem_chung:lam_tron_trung_ban_chinh_thuc
    expect(reason).toContain("kiểm chứng file Excel song song không đạt (mã: muc la moi)");
    expect(reason).toContain("làm tròn trong file không khớp");
    expect(reason).toContain("kiểm tra an toàn không đạt (mã: ma la xyz)");
    expect(reason).toContain("lần học đầu tiên sau khi bạn hoàn tác, chờ bạn duyệt");
    expect(reason).not.toMatch(RAW);
    const table = screen.getByTestId("hr-table").textContent!;
    expect(table).not.toMatch(/kiem_chung|lam_tron_|muc_la|ma_la|cho_duyet/);
    expect(table).not.toMatch(/\((DONE|HELD|UNDONE|FAILED)\)/);
  });

  it("an empty ceiling is 'chưa có' (never 'x—'); a raw error is behind a plain sentence", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [BAD] };
    status = { ...STATUS, auto: { ...AUTO, ceiling_mode: "fixed", ceiling_in_use: {} } };
    adv = advanced({ max_increase_hard: undefined });
    await mount();
    expect(screen.getByTestId("hl-ceiling").textContent).not.toContain("x—");
    expect(screen.getByTestId("hl-ceiling").textContent).toContain("chưa có");
    const row = screen.getByTestId("hr-row");
    expect(row.textContent).toContain("chưa có");
    expect(row.textContent).not.toContain("x—");
    const d = screen.getByTestId("hr-error");
    expect(within(d).getByText(/Lần học này bị lỗi/)).toBeTruthy();
    expect(d.querySelector("summary")!.textContent).not.toContain("Traceback");
  });

  it("the approve box names the run, the types and the failed checks; danger when a check other than cho_duyet failed", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [BAD] };
    await mount();
    await click("hr-approve");
    const box = screen.getByTestId("hr-approve-text");
    expect(screen.getByTestId("hr-approve-run").textContent).toContain("21/12/2026");
    expect(screen.getByTestId("hr-approve-run").textContent).toContain("Tự động");
    expect(screen.getByTestId("hr-approve-types").textContent).toContain("Giỗ Tổ");
    expect(screen.getByTestId("hr-approve-failed").textContent).toContain("làm tròn không khớp bản chính thức");
    expect(box.textContent).not.toMatch(RAW);
    expect(screen.getByTestId("hr-approve-failed").className).toContain("bad");
    expect(document.querySelector(".modal button.danger")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    // only cho_duyet failed (the first learning): a normal box, not the danger one
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [{ ...BAD, gate: { ok: false, failed: ["cho_duyet"], change_pct: null, items: [] } }] };
    await click("hl-reload");
    await waitFor(() => expect(calls.filter((c) => c.url.startsWith("/api/holiday-effect/runs")).length).toBeGreaterThan(1));
    await click("hr-approve");
    expect(screen.getByTestId("hr-approve-failed").className).toContain("warn");
    expect(document.querySelector(".modal button.danger")).toBeNull();
  });

  it("race: the run approved is the one shown when the box opened, even if the list reloads to another HELD run meanwhile", async () => {
    answers["POST /api/holiday-effect/approve"] = { status: 200, body: { approved_run_id: "HLR-6", active_run_id: "HLR-6" } };
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [BAD] };
    await mount();
    await click("hr-approve");
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [{ ...BAD, run_id: "HLR-7" }, BAD] };
    await click("hl-reload");
    await waitFor(() => expect(calls.filter((c) => c.url.startsWith("/api/holiday-effect/runs")).length).toBeGreaterThan(1));
    expect(screen.getByTestId("hr-approve-text")).toBeTruthy();                       // the box stays open
    await modalBtn("Duyệt và áp dụng");
    expect(writes()).toHaveLength(1);
    expect(writes()[0].body).toEqual({ confirm: true, run_id: "HLR-6" });
  });
});

describe("1.4.18 what a run changes: day check, ceiling, top days (C-3)", () => {
  const DAY = (type: string, day: string, pct: number | null, method = "file") => ({ holiday_type: type, day, pct, method, total_new: 1, total_in_use: 1 });
  const GATE = {
    ok: false, failed: ["doi_lon_nhat_ngay"], change_pct: 3.4, threshold_pct: 5, day_threshold_pct: 15, forecast_date: "2027-01-30",
    max_day_change: DAY("Tết Âm lịch", "2027-02-05", 22.5),
    day_changes_top: [DAY("Tết Âm lịch", "2027-02-05", 22.5), DAY("Tết Âm lịch", "2027-02-04", -9.1, "thay_the"), DAY("Giỗ Tổ", "2027-04-16", null, "khong_kiem_duoc"),
      DAY("Tết Âm lịch", "2027-02-06", 4), DAY("Tết Âm lịch", "2027-02-07", 3), DAY("Tết Âm lịch", "2027-02-08", 2)],
    ceiling_change: { "Tết Âm lịch": { old: 1.5, new: 1.9, learned: 1.9, applied: true }, "Giỗ Tổ": { old: 1.5, new: 1.5, learned: 1.5, applied: true }, "Quốc khánh": { old: 1.5, new: 1.8, applied: false } },
    items: [{ name: "doi_lon_nhat_ngay", ok: false, kind: "nguong" }],
  };
  const HELD2 = run("HLR-8", "HELD", { trigger: "AUTO", started_at: "2026-12-21T03:00:00Z", gate: GATE });

  it("new check names are plain sentences (no raw code, no 'mã:' fallback)", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [HELD2, run("HLR-2", "DONE", { active: true })] };
    await mount();
    const reason = screen.getByTestId("hr-held-reason").textContent!;
    expect(reason).toContain("có một ngày lễ đổi nhiều hơn mức cho phép");
    // A2: the ceiling change is no longer an approval item; the held reason names the threshold reached with both numbers
    expect(reason).toContain("Giữ hệ số lần trước");
    expect(reason).toContain("một ngày lễ vượt ngưỡng (22,5 % so với ngưỡng 15 %)");
    expect(reason).not.toContain("chờ chủ dự án duyệt");
    expect(reason).not.toContain("mã:");
    expect(reason).not.toMatch(/doi_lon|cho_duyet|_/);
  });

  it("the held warning shows total change, the largest day, ceiling old -> new, the Excel date and the top 5 days", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [HELD2, run("HLR-2", "DONE", { active: true })] };
    await mount();
    expect(screen.getByTestId("hr-held-detail-total").textContent).toContain("+3,4 %");
    expect(screen.getByTestId("hr-held-detail-total").textContent).toContain("mức cho phép 5 %");
    const mx = screen.getByTestId("hr-held-detail-maxday").textContent!;
    expect(mx).toContain("Tết Âm lịch, ngày 05/02/2027: +22,5 %");
    expect(mx).toContain("15 %");
    const ceil = screen.getByTestId("hr-held-detail-ceil").textContent!;
    expect(ceil).toContain("Tết Âm lịch: trần 1,5 → 1,9");
    expect(ceil).not.toContain("Giỗ Tổ");                                           // unchanged
    expect(ceil).not.toContain("Quốc khánh");                                       // not applied by this run
    expect(screen.getByTestId("hr-held-detail-file").textContent).toContain("30/01/2027");
    const top = screen.getByTestId("hr-held-detail-top");
    expect(within(top).getAllByRole("listitem")).toHaveLength(5);                   // capped at five
    expect(top.textContent).toContain("Tết Âm lịch, ngày 04/02/2027: -9,1 % (ước tính)");
    expect(top.textContent).toContain("Giỗ Tổ, ngày 16/04/2027: không tính được (chưa kiểm được)");
    expect(screen.getByTestId("hr-held").textContent).not.toMatch(/doi_lon|cho_duyet|thay_the|khong_kiem|day_changes/);
  });

  it("the approve box shows the same details; a soft check only (day threshold) is not the danger style", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [HELD2, run("HLR-2", "DONE", { active: true })] };
    await mount();
    await click("hr-approve");
    const box = screen.getByTestId("hr-approve-text");
    expect(within(box).getByTestId("hr-approve-detail-maxday").textContent).toContain("+22,5 %");
    expect(within(box).getByTestId("hr-approve-detail-ceil").textContent).toContain("trần 1,5 → 1,9");
    expect(within(box).getByTestId("hr-approve-detail-file").textContent).toContain("30/01/2027");
    expect(screen.getByTestId("hr-approve-failed").className).toContain("warn");
    expect(screen.getByTestId("hr-approve-failed").className).not.toContain("bad");
    expect(document.querySelector(".modal button.danger")).toBeNull();
    expect(box.textContent).not.toMatch(/doi_lon|cho_duyet/);
  });

  it("danger style when a check outside the soft ones failed; soft ones (coefficients of the file, total days) stay warn", async () => {
    const hard = run("HLR-9", "HELD", { trigger: "AUTO", gate: { ...GATE, failed: ["tong_ngay_le", "lam_tron_file"] } });
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [hard, run("HLR-2", "DONE", { active: true })] };
    await mount();
    await click("hr-approve");
    expect(screen.getByTestId("hr-approve-failed").className).toContain("bad");
    expect(document.querySelector(".modal button.danger")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    cleanup();
    const soft = run("HLR-11", "HELD", { trigger: "AUTO", gate: { ...GATE, failed: ["he_so_file_bang_lan_dang_dung", "tong_ngay_le", "cho_duyet"] } });
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [soft, run("HLR-2", "DONE", { active: true })] };
    await mount();
    await click("hr-approve");
    expect(screen.getByTestId("hr-approve-failed").className).toContain("warn");
  });

  it("only a day over its threshold (kind nguong) is approvable and not danger; not checked (khong_kiem_duoc) or error (loi) is refused: danger, button off, clear note", async () => {
    const onlyDay = run("HLR-12", "HELD", { trigger: "AUTO", gate: { ...GATE, failed: ["doi_lon_nhat_ngay"], items: [{ name: "doi_lon_nhat_ngay", ok: false, kind: "nguong" }] } });
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [onlyDay, run("HLR-2", "DONE", { active: true })] };
    await mount();
    expect(screen.queryByTestId("hr-held-refused")).toBeNull();
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(false);
    await click("hr-approve");
    expect(screen.getByTestId("hr-approve-failed").className).toContain("warn");
    expect(screen.getByTestId("hr-approve-failed").className).not.toContain("bad");
    expect(document.querySelector(".modal button.danger")).toBeNull();
    expect((screen.getByText("Duyệt và áp dụng", { selector: ".modal button" }) as HTMLButtonElement).disabled).toBe(false);
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    cleanup();
    for (const kind of ["khong_kiem_duoc", "loi"]) {
      const bad = run("HLR-13", "HELD", { trigger: "AUTO", gate: { ...GATE, failed: ["doi_lon_nhat_ngay"], items: [{ name: "doi_lon_nhat_ngay", ok: false, kind }] } });
      runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [bad, run("HLR-2", "DONE", { active: true })] };
      await mount();
      expect(screen.getByTestId("hr-held-refused").textContent).toContain("chưa thể duyệt");
      expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(true);
      cleanup();
    }
    // a failed day check without any kind (an old record) is refused too, as the backend does
    const old = run("HLR-14", "HELD", { trigger: "AUTO", gate: { ...GATE, failed: ["doi_lon_nhat_ngay"], items: [] } });
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [old, run("HLR-2", "DONE", { active: true })] };
    await mount();
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(true);
  });

  it("lists the days that could not be checked in plain words when the backend sends them; absent = no list, no error", async () => {
    const withU = run("HLR-15", "HELD", { trigger: "AUTO", gate: { ...GATE, failed: ["doi_lon_nhat_ngay"], items: [{ name: "doi_lon_nhat_ngay", ok: false, kind: "khong_kiem_duoc" }],
      unchecked_days: [{ holiday_type: "Giỗ Tổ", day: "2027-04-16", reason: "khong_co_trong_file" }, { holiday_type: "Tết Âm lịch", day: "2027-02-10", reason_vi: "ngoài file Excel", reason_en: "beyond the Excel" },
        "2027-05-01", "2027-05-02", "2027-05-03", "2027-05-04", "2027-05-05"] } });
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [withU, run("HLR-2", "DONE", { active: true })] };
    await mount();
    const u = screen.getByTestId("hr-held-detail-unchecked");
    expect(u.textContent).toContain("7 ngày lễ chưa kiểm được");
    expect(u.textContent).toContain("Giỗ Tổ, ngày 16/04/2027: không có trong file Excel và chưa ước tính được");
    expect(u.textContent).toContain("Tết Âm lịch, ngày 10/02/2027: ngoài file Excel");
    expect(u.textContent).not.toContain("khong_co_trong_file");
    expect(u.textContent).toContain("và 2 ngày khác");
    cleanup();
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [HELD2, run("HLR-2", "DONE", { active: true })] };
    await mount();
    expect(screen.queryByTestId("hr-held-detail-unchecked")).toBeNull();
  });

  it("the table shows the largest day change and the ceiling change compactly; a run without them shows neither", async () => {
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [HELD2, run("HLR-2", "DONE", { active: true, gate: { ok: true, failed: [], change_pct: 0.4, items: [] } })] };
    await mount();
    const rows = screen.getAllByTestId("hr-row");
    expect(within(rows[0]).getByTestId("hr-brief-day").textContent).toContain("Tết Âm lịch 05/02/2027 +22,5 %");
    expect(within(rows[0]).getByTestId("hr-brief-ceil").textContent).toContain("Tết Âm lịch 1,5 → 1,9");
    expect(within(rows[1]).queryByTestId("hr-brief")).toBeNull();
  });

  it("the settings block shows the two thresholds with their description and default; saving goes through the same preview", async () => {
    answers["POST /api/settings-advanced/preview"] = { status: 200, body: { changes: [{ section: "holiday_effect", key: "auto_learn_max_day_change_pct", risk: "PURCHASE", from: 15, to: 20, changed: true }],
      changed: ["holiday_effect.auto_learn_max_day_change_pct"], needs_confirm_text: false, needs_reason: false, needs_acknowledged: false, confirm_text: null, warnings: [], busy: null } };
    await mount();
    expect((screen.getByTestId("hs-total") as HTMLInputElement).value).toBe("5");
    expect((screen.getByTestId("hs-dayc") as HTMLInputElement).value).toBe("15");
    expect(screen.getByTestId("hs-dayc-default").textContent).toContain("mặc định: 15");
    expect(screen.getByTestId("hs-block").textContent).toContain("Mặc định 15 %");
    type("hs-dayc", "0");
    expect(screen.getByTestId("hs-err-dayc").textContent).toContain("lớn hơn 0");
    expect((screen.getByTestId("hs-save") as HTMLButtonElement).disabled).toBe(true);
    type("hs-dayc", "20");
    await click("hs-save");
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({ url: "/api/settings-advanced/preview", body: { changes: [{ section: "holiday_effect", key: "auto_learn_max_day_change_pct", value: 20 }] } });
    expect(screen.getByTestId("hs-confirm-text").textContent).toContain("Mức đổi tối đa của một ngày lễ (%): 15 → 20");
  });
});

// A2 (owner 22/12/2026): no approval gate for the first learning or a ceiling change; applied by itself when the safety check passes;
// a threshold reached keeps the previous factors with a warning; only the first learning after the owner's undo waits.
describe("1.4.18 A2: applied by itself, warning when a threshold is reached, wait only after an undo", () => {
  const APPLIED = { run_id: "HLR-2", at: "2026-12-22T03:00:00Z", ceiling_change: { "Tết Âm lịch": { old: 1.5, new: 1.62, learned: 1.62, applied: true }, "Giỗ Tổ": { old: 1.5, new: 1.5 } },
    ceiling_changed_types: ["Tết Âm lịch"] };

  it("the latest learning applied by itself: the time, the ceiling that changed (old -> new) and how to undo; nothing is waiting", async () => {
    status = { ...STATUS, auto: { ...AUTO, auto_applied_run: APPLIED } };
    await mount();
    const b = screen.getByTestId("hl-autoapplied");
    expect(b.textContent).toContain("Đã tự áp dụng lúc 22/12/2026 10:00");
    expect(screen.getByTestId("hl-autoapplied-ceil").textContent).toContain("Trần tăng đã đổi: Tết Âm lịch x1,5 → x1,62");
    expect(screen.getByTestId("hl-autoapplied-ceil").textContent).not.toContain("Giỗ Tổ");
    expect(b.textContent).toContain("Hoàn tác về lần học trước");
    expect(b.textContent).toContain("chờ bạn duyệt");                                  // after an undo the next learning waits
    expect(screen.queryByTestId("hr-held")).toBeNull();
    expect((screen.getByTestId("hr-undo") as HTMLButtonElement).disabled).toBe(false);   // the undo button of the history
  });

  it("applied by itself without a ceiling change: only the time line; no auto_applied_run (null / old answer): no line", async () => {
    status = { ...STATUS, auto: { ...AUTO, auto_applied_run: { ...APPLIED, ceiling_changed_types: [], ceiling_change: {} } } };
    await mount();
    expect(screen.getByTestId("hl-autoapplied")).toBeTruthy();
    expect(screen.queryByTestId("hl-autoapplied-ceil")).toBeNull();
    cleanup();
    status = { ...STATUS, auto: { ...AUTO, auto_applied_run: null } };
    await mount();
    expect(screen.queryByTestId("hl-autoapplied")).toBeNull();
    cleanup();
    status = STATUS;                                                                  // key absent
    await mount();
    expect(screen.queryByTestId("hl-autoapplied")).toBeNull();
  });

  it("a threshold reached: keeps the previous factors and says which item is over its threshold (x % against y %); approving by hand is optional", async () => {
    const over = run("HLR-20", "HELD", { trigger: "AUTO", started_at: "2026-12-22T03:00:00Z",
      gate: { ok: false, failed: ["tong_ngay_le"], change_pct: 7.25, threshold_pct: 5, items: [{ name: "tong_ngay_le", ok: false }] } });
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [over, run("HLR-2", "DONE", { active: true })] };
    status = { ...STATUS, auto: { ...AUTO, awaiting_approval: true, held_warning: true, held_run: { run_id: "HLR-20", failed: ["tong_ngay_le"], change_pct: 7.25 } } };
    await mount();
    const r = screen.getByTestId("hr-held-reason").textContent!;
    expect(r).toContain("Giữ hệ số lần trước");
    expect(r).toContain("tổng ngày lễ vượt ngưỡng (7,25 % so với ngưỡng 5 %)");
    expect(screen.queryByTestId("hr-held-after-undo")).toBeNull();
    expect(screen.getByTestId("hr-held-optional").textContent).toContain("không bắt buộc");
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(false);
  });

  it("after the owner's undo the first learning waits: a note says so; with a hard failure the optional line is not shown", async () => {
    const wait = run("HLR-21", "HELD", { trigger: "AUTO", started_at: "2026-12-22T03:00:00Z", gate: { ok: false, failed: ["cho_duyet"], change_pct: null, items: [] } });
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [wait, run("HLR-2", "UNDONE")] };
    await mount();
    expect(screen.getByTestId("hr-held-after-undo").textContent).toContain("sau khi bạn hoàn tác");
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("lần học đầu tiên sau khi bạn hoàn tác, chờ bạn duyệt");
    cleanup();
    const hard = run("HLR-22", "HELD", { trigger: "AUTO", gate: { ok: false, failed: ["lam_tron_file"], change_pct: null, items: [] } });
    runs = { scope_key: "BIGQUERY", active_run_id: null, items: [hard] };
    await mount();
    expect(screen.queryByTestId("hr-held-optional")).toBeNull();
    expect(screen.queryByTestId("hr-held-after-undo")).toBeNull();
  });

  it("the ceiling approval is gone: 'cho_duyet_tran' is not a soft check (a raw legacy code is a plain danger sentence, never approvable as soft); the texts say 'tự áp dụng'", async () => {
    const legacy = run("HLR-23", "HELD", { trigger: "AUTO", gate: { ok: false, failed: ["cho_duyet_tran"], change_pct: null, items: [] } });
    runs = { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [legacy, run("HLR-2", "DONE", { active: true })] };
    await mount();
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("kiểm tra an toàn không đạt");
    await click("hr-approve");
    expect(screen.getByTestId("hr-approve-failed").className).toContain("bad");
    await act(async () => { fireEvent.click(screen.getByText("Hủy")); });
    expect(screen.getByTestId("hr-intro").textContent).toContain("tự áp dụng nếu kiểm an toàn đạt");
    expect(screen.getByTestId("hr-intro").textContent).toContain("giữ hệ số cũ và cảnh báo");
    expect(screen.getByTestId("hs-block").textContent).toContain("tự áp dụng nếu kiểm an toàn đạt; chạm ngưỡng thì giữ hệ số cũ và cảnh báo");
  });
});
