import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { I18nProvider } from "./i18n";
import { HolidayRunsBlock, type RunItem, type RunsResp } from "./components/HolidayAutoBlocks";

// 1.4.19 (1419-4b): the gate item "he_so_ve_0" (a factor / holiday-day total above 0 fell to exactly 0): its sentence, the list of
// entries ("and N more"), approval of a soft item, an old record without the list, and the yellow line of a manual run with a zero_warning.
// Unit test, fake fetch, no network; HolidayRunsBlock rendered alone with the runs as props.
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider>{el}</I18nProvider>;

const run = (id: string, status: string, over: Record<string, unknown> = {}): RunItem => ({
  run_id: id, started_at: "2026-12-22T03:00:00Z", finished_at: "2026-12-22T03:04:00Z", status, active: false, trigger: "AUTO",
  types: [{ holiday_type: "Tết Âm lịch", window: [-7, 8], years: [2025, 2026], ceiling: 1.62 }],
  ceiling: null, gate: null, error: null, ...over,
} as RunItem);

const GROUP = (k: number, before: number | null, extra: Record<string, unknown> = {}) =>
  ({ cap: "he_so_nhom", holiday_type: "Tết Âm lịch", k, level: "FC_ABC", fc_id: "FC1", abc: "A", truoc: before, moi: 0, ...extra });
const SKU = { cap: "he_so_sku", holiday_type: "Giỗ Tổ", fc_id: "FC2", sku_id: "SKU-9", phase: "truoc", truoc: 1.2, moi: 0 };
const DAYZ = { cap: "tong_ngay", holiday_type: "Tết Âm lịch", day: "2027-02-05", k: 1, truoc: 120, moi: 0, method: "thay_the" };
const zeroGate = (items: unknown[], total: number | undefined, failed: string[] = ["he_so_ve_0"]) => ({
  ok: false, failed, change_pct: null, items: [{ name: "he_so_ve_0", ok: false }], zero_items: items, zero_items_total: total,
});

const state: { runs: RunsResp } = { runs: { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [] } };
let calls: { url: string; method: string; body: any }[] = [];
function backend() {
  calls = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    calls.push({ url: String(url), method: init?.method ?? "GET", body: init?.body ? JSON.parse(init.body) : undefined });
    return json({ ok: true });
  }) as any;
}
const mount = async (items: RunItem[], active = "HLR-2") => {
  state.runs = { scope_key: "BIGQUERY", active_run_id: active, items };
  backend();
  const runs = { data: state.runs, error: null, loading: false, reload: async () => {} };
  await act(async () => { render(wrap(<HolidayRunsBlock runs={runs} onChanged={() => {}} />)); });
  await screen.findByTestId("hr-table");
};
const DONE = run("HLR-2", "DONE", { active: true, gate: { ok: true, failed: [], items: [] } });
beforeEach(() => { localStorage.clear(); });
afterEach(() => cleanup());

describe("1.4.19 he_so_ve_0: the gate item", () => {
  it("the held reason is a plain Vietnamese sentence starting 'Hệ số về 0' (no raw code)", async () => {
    await mount([run("HLR-8", "HELD", { gate: zeroGate([GROUP(1, 1.5)], 1) }), DONE]);
    const reason = screen.getByTestId("hr-held-reason").textContent!;
    expect(reason).toContain("Hệ số về 0: có hệ số (hoặc tổng ngày lễ) từ lớn hơn 0 xuống 0 (hệ số nhóm: từ 0,01 trở xuống)");
    expect(reason).toContain("lần học này được giữ lại, số đang dùng không đổi");
    expect(reason).not.toMatch(/he_so_ve_0|mã:|_/);
    expect(screen.getByTestId("hr-table").textContent).toContain("Hệ số về 0:");   // the table row names it too
  });

  it("is a soft check: the approve button is enabled, optional note shown, the box is the warn style (not danger)", async () => {
    await mount([run("HLR-8", "HELD", { gate: zeroGate([GROUP(1, 1.5)], 1) }), DONE]);
    expect(screen.getByTestId("hr-held-optional")).toBeTruthy();
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(false);
    await act(async () => { fireEvent.click(screen.getByTestId("hr-approve")); });
    expect(screen.getByTestId("hr-approve-failed").className).toContain("warn");
    expect(screen.getByTestId("hr-approve-failed").className).not.toContain("bad");
    expect(document.querySelector(".modal button.danger")).toBeNull();
    // the list is in the approval box too
    expect(within(screen.getByTestId("hr-approve-text")).getByTestId("hr-approve-detail-zero").textContent).toContain("1 mục");
    await act(async () => { fireEvent.click(screen.getByText("Duyệt và áp dụng", { selector: ".modal button" })); });
    await waitFor(() => expect(calls.some((c) => c.url === "/api/holiday-effect/approve" && c.body?.run_id === "HLR-8")).toBe(true));
  });

  it("a hard failure together with he_so_ve_0 is still the danger style", async () => {
    await mount([run("HLR-8", "HELD", { gate: zeroGate([GROUP(1, 1.5)], 1, ["he_so_ve_0", "lam_tron_file"]) }), DONE]);
    await act(async () => { fireEvent.click(screen.getByTestId("hr-approve")); });
    expect(screen.getByTestId("hr-approve-failed").className).toContain("bad");
  });
});

describe("1.4.19 he_so_ve_0: the list of entries", () => {
  it("shows the three kinds in plain words with before -> after", async () => {
    await mount([run("HLR-8", "HELD", { gate: zeroGate([GROUP(1, 1.5), SKU, DAYZ, GROUP(2, null), GROUP(3, 1, { truoc_vang: true })], 5) }), DONE]);
    const z = screen.getByTestId("hr-held-detail-zero");
    const rows = within(z).getAllByRole("listitem").map((x) => x.textContent!);
    expect(rows).toHaveLength(5);
    expect(rows[0]).toBe("Tết Âm lịch: hệ số nhóm, ngày thứ 1 so với mốc lễ, mức FC_ABC, kho FC1, nhóm hàng A: x1,5 → x0");
    expect(rows[1]).toBe("Giỗ Tổ: hệ số riêng của SKU SKU-9, kho FC2, giai đoạn truoc: x1,2 → x0");
    expect(rows[2]).toBe("Tết Âm lịch: tổng ngày 05/02/2027 (số lượng): 120 → 0");
    expect(rows[3]).toContain("x1,0 (chưa có lần đang dùng) → x0");
    expect(rows[4]).toContain("x1,0 (lần đang dùng chưa có hệ số này) → x0");       // truoc_vang wins over truoc = 1
    expect(rows[4]).not.toContain("x1 →");
    expect(z.textContent).toContain("5 mục về 0 (lần đang dùng → lần mới)");
    expect(screen.queryByTestId("hr-held-detail-zero-more")).toBeNull();             // 5 of 5: no "and N more"
    expect(z.textContent).not.toMatch(/he_so_nhom|he_so_sku|tong_ngay|truoc_vang|undefined|null|NaN/);
  });

  it("shows at most 5 rows and 'và N mục nữa' from zero_items_total (the record keeps 50)", async () => {
    const items = Array.from({ length: 50 }, (_, i) => GROUP(i - 20, 1 + i / 10));
    await mount([run("HLR-8", "HELD", { gate: zeroGate(items, 137) }), DONE]);
    const z = screen.getByTestId("hr-held-detail-zero");
    expect(within(z).getAllByRole("listitem")).toHaveLength(5);
    expect(z.textContent).toContain("137 mục về 0");
    expect(screen.getByTestId("hr-held-detail-zero-more").textContent).toBe("và 132 mục nữa");
  });

  it("English text when the language is English", async () => {
    localStorage.setItem("df.lang", "en");
    await mount([run("HLR-8", "HELD", { gate: zeroGate([GROUP(1, 1.5), SKU], 7) }), DONE]);
    const txt = screen.getByTestId("hr-held-detail-zero").textContent!;
    expect(txt).toContain("7 entries dropped to 0");
    expect(txt).toContain("group factor, day 1 from the holiday reference day, level FC_ABC, warehouse FC1, class A: x1.5 → x0");
    expect(screen.getByTestId("hr-held-detail-zero-more").textContent).toBe("and 5 more");
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("Factor dropped to 0");
  });
});

describe("1.4.19 he_so_ve_0: records stored before 1.4.19", () => {
  it("no zero_items / zero_items_total (old record): nothing about zero, no error", async () => {
    const old = { ok: false, failed: ["tong_ngay_le"], change_pct: 6.5, threshold_pct: 5, items: [{ name: "tong_ngay_le", ok: false }] };
    await mount([run("HLR-8", "HELD", { gate: old }), DONE]);
    expect(screen.queryByTestId("hr-held-detail-zero")).toBeNull();
    expect(screen.getByTestId("hr-held-detail-total")).toBeTruthy();
    expect(screen.queryByTestId("hr-zero-warning")).toBeNull();
  });

  it("zero_items_total null (or 0) hides the list even when items are there; null items with a total do not crash", async () => {
    await mount([run("HLR-8", "HELD", { gate: { ...zeroGate([GROUP(1, 1.5)], undefined), zero_items_total: null, change_pct: 6, threshold_pct: 5 } }), DONE]);
    expect(screen.queryByTestId("hr-held-detail-zero")).toBeNull();
    cleanup();
    await mount([run("HLR-8", "HELD", { gate: { ...zeroGate([], 0), change_pct: 6, threshold_pct: 5 } }), DONE]);
    expect(screen.queryByTestId("hr-held-detail-zero")).toBeNull();
    cleanup();
    await mount([run("HLR-8", "HELD", { gate: { ...zeroGate([], 3), zero_items: null, change_pct: 6, threshold_pct: 5 } }), DONE]);
    expect(screen.queryByTestId("hr-held-detail-zero")).toBeNull();
    expect(screen.getByTestId("hr-held")).toBeTruthy();
  });

  it("a gate that passed (zero_items empty, total 0) shows no zero line anywhere", async () => {
    await mount([run("HLR-3", "DONE", { active: true, gate: { ok: true, failed: [], items: [], zero_items: [], zero_items_total: 0 } })], "HLR-3");
    expect(screen.queryByTestId("hr-zero-warning")).toBeNull();
    expect(screen.getByTestId("hr-table").textContent).not.toContain("Hệ số về 0");
  });
});

describe("1.4.19 manual run with zero_warning", () => {
  it("one yellow line with the number; the run is still applied (status pill 'Đã áp dụng')", async () => {
    const manual = run("HLR-5", "DONE", { active: true, trigger: "MANUAL", gate: null, zero_warning: { prev_run_id: "HLR-1", n: 12, items: [GROUP(1, 1.5)], text: ["x"] } });
    await mount([manual], "HLR-5");
    const w = screen.getByTestId("hr-zero-warning");
    expect(w.textContent).toBe("Lần học tay này có hệ số về 0 so với lần trước (12 mục). Đã áp dụng vì học tay không qua bước kiểm an toàn.");
    expect(w.className).toContain("warn-t");
    expect(screen.getByTestId("hr-row").textContent).toContain("Đã áp dụng");
    expect(screen.queryByTestId("hr-held")).toBeNull();
  });

  it("no zero_warning (or n = 0) on a manual run: no line", async () => {
    await mount([run("HLR-5", "DONE", { active: true, trigger: "MANUAL", gate: null, zero_warning: null }), run("HLR-4", "DONE", { trigger: "MANUAL", zero_warning: { n: 0 } })], "HLR-5");
    expect(screen.queryByTestId("hr-zero-warning")).toBeNull();
  });
});

describe("1.4.19 he_so_ve_0: a day-total entry first in the list", () => {
  it("the backend puts the day totals before the factors: the first row is the day entry, plain words, and only 5 rows + 'và N mục nữa'", async () => {
    const items = [DAYZ, { ...DAYZ, day: "2027-02-06", truoc: 80.5 }, GROUP(1, 1.5), GROUP(2, 1.5), GROUP(3, 1.5), GROUP(4, 1.5), GROUP(5, 1.5)];
    await mount([run("HLR-8", "HELD", { gate: zeroGate(items, 9) }), DONE]);
    const z = screen.getByTestId("hr-held-detail-zero");
    const rows = within(z).getAllByRole("listitem").map((x) => x.textContent!);
    expect(rows).toHaveLength(5);
    expect(rows[0]).toBe("Tết Âm lịch: tổng ngày 05/02/2027 (số lượng): 120 → 0");
    expect(rows[1]).toBe("Tết Âm lịch: tổng ngày 06/02/2027 (số lượng): 80,5 → 0");
    expect(rows[2]).toContain("hệ số nhóm, ngày thứ 1");
    expect(screen.getByTestId("hr-held-detail-zero-more").textContent).toBe("và 4 mục nữa");
    expect(z.textContent).not.toMatch(/tong_ngay|thay_the|undefined|null|NaN/);
  });
});

describe("1.4.19 (1419-4b) he_so_ve_0: forecast rows and the information line", () => {
  const ROW = { cap: "dong", holiday_type: "Tết Âm lịch", fc_id: "FC1", sku_id: "SKU-7", day: "2027-02-04", k: 0, truoc: 3, moi: 0 };
  it("a held forecast row in plain words (quantities, no 'x'), and the line 'N dòng 1→0, M dòng 0→tăng (chỉ để biết)'", async () => {
    const g = { ...zeroGate([DAYZ, ROW, GROUP(1, 0.05, { moi: 0.01 })], 3), zero_rows: { rows_hold: 1, rows_1_to_0: 12, rows_0_to_up: 4, rows_total_model: 900 } };
    await mount([run("HLR-8", "HELD", { gate: g }), DONE]);
    const z = screen.getByTestId("hr-held-detail-zero");
    const rows = within(z).getAllByRole("listitem").map((x) => x.textContent!);
    expect(rows[1]).toBe("Tết Âm lịch: dòng dự báo của SKU SKU-7 × kho FC1 × ngày 04/02/2027: 3 → 0");
    expect(rows[2]).toContain("x0,05 → x0,01");                                         // a group factor at the 0.01 floor
    expect(z.textContent).not.toMatch(/dong|undefined|null|NaN/);
    expect(screen.getByTestId("hr-held-detail-zero-rows").textContent).toBe("12 dòng 1→0, 4 dòng 0→tăng (chỉ để biết)");
  });

  it("the information line also shows when he_so_ve_0 passed (held on another item), and in English", async () => {
    localStorage.setItem("df.lang", "en");
    const g = { ok: false, failed: ["tong_ngay_le"], change_pct: 6.5, threshold_pct: 5, items: [{ name: "tong_ngay_le", ok: false }, { name: "he_so_ve_0", ok: true }],
      zero_items: [], zero_items_total: 0, zero_rows: { rows_hold: 0, rows_1_to_0: 2, rows_0_to_up: 0 } };
    await mount([run("HLR-8", "HELD", { gate: g }), DONE]);
    expect(screen.getByTestId("hr-held-detail-zero-rows").textContent).toBe("2 rows 1→0, 0 rows 0→up (for information only)");
    expect(screen.queryByTestId("hr-held-detail-zero")).toBeNull();                    // nothing held at the zero item
    expect(screen.getByTestId("hr-held-reason").textContent).not.toContain("Factor dropped to 0");
  });

  it("exempt rows (first learning, actual of the past years ~ 0) are added to the information line, alone too, in both languages", async () => {
    const g = { ok: true, failed: [], items: [{ name: "he_so_ve_0", ok: true }], zero_items: [], zero_items_total: 0,
      zero_rows: { rows_hold: 0, rows_1_to_0: 3, rows_0_to_up: 1, rows_exempt: 120 } };
    await mount([run("HLR-8", "HELD", { gate: g }), DONE]);
    expect(screen.getByTestId("hr-held-detail-zero-rows").textContent)
      .toBe("3 dòng 1→0, 1 dòng 0→tăng (chỉ để biết); 120 dòng được miễn vì thực tế các năm trước gần 0");
    cleanup();
    await mount([run("HLR-8", "HELD", { gate: { ...g, zero_rows: { rows_exempt: 7 } } }), DONE]);
    expect(screen.getByTestId("hr-held-detail-zero-rows").textContent).toBe("7 dòng được miễn vì thực tế các năm trước gần 0");
    cleanup();
    localStorage.setItem("df.lang", "en");
    await mount([run("HLR-8", "HELD", { gate: { ...g, zero_rows: { rows_exempt: 7 } } }), DONE]);
    expect(screen.getByTestId("hr-held-detail-zero-rows").textContent).toBe("7 rows exempt because the actual of the past years was close to 0");
  });

  it("zero counters, a missing / null zero_rows or bad numbers: no information line, no crash", async () => {
    for (const zr of [{ rows_1_to_0: 0, rows_0_to_up: 0 }, null, undefined, { rows_1_to_0: "7", rows_0_to_up: Number.NaN }]) {
      const g = { ...zeroGate([GROUP(1, 1.5)], 1), zero_rows: zr };
      await mount([run("HLR-8", "HELD", { gate: g }), DONE]);
      expect(screen.queryByTestId("hr-held-detail-zero-rows")).toBeNull();
      expect(screen.getByTestId("hr-held-detail-zero")).toBeTruthy();
      cleanup();
    }
  });
});
