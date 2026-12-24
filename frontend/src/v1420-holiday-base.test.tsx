import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { I18nProvider } from "./i18n";
import { HolidayRunsBlock, SOFT_GATE, type RunItem, type RunsResp } from "./components/HolidayAutoBlocks";

// 1.4.20 (1420-1): the gate item "nen_on_dinh" (the base check warned; approvable) shown as a block "Chốt nền" with the numbers of each
// holiday type and year and one plain explanation; "du_lieu_day_du" is only "days / rows missing" and stays hard (no approval).
// Unit test, fake fetch, no network; HolidayRunsBlock rendered alone with the runs as props.
const wrap = (el: React.ReactNode) => <I18nProvider>{el}</I18nProvider>;

const run = (id: string, status: string, over: Record<string, unknown> = {}): RunItem => ({
  run_id: id, started_at: "2026-12-24T03:00:00Z", finished_at: "2026-12-24T03:04:00Z", status, active: false, trigger: "AUTO",
  types: [{ holiday_type: "Tết Âm lịch", window: [-7, 8], years: [2025, 2026], ceiling: 1.62 }],
  ceiling: null, gate: null, error: null, ...over,
} as RunItem);

const NEN = (over: Record<string, unknown> = {}) => ({
  holiday_type: "Tết Âm lịch", year: "2026", warned: true, base_check: 0.213, max_abs_ln: 0.213, max_day: "2026-01-01", max_k: -40,
  level_f: 1.14, drift_pct: -8.54, detrended_max: 0.176, n_days: 27, thr: 0.1, ...over,
});
const BASE_ITEM = (nen: unknown) => ({ name: "nen_on_dinh", ok: false, detail: "x", ...(nen === undefined ? {} : { nen }) });
const gateOf = (failed: string[], items: unknown[], over: Record<string, unknown> = {}) =>
  ({ ok: false, failed, change_pct: null, prev_run_id: "HLR-2", items, ...over });
const baseGate = (nen: unknown, over: Record<string, unknown> = {}) => gateOf(["nen_on_dinh"], [BASE_ITEM(nen)], over);

const state: { runs: RunsResp } = { runs: { scope_key: "BIGQUERY", active_run_id: "HLR-2", items: [] } };
let calls: { url: string; method: string }[] = [];
const mount = async (items: RunItem[], active: string | null = "HLR-2") => {
  state.runs = { scope_key: "BIGQUERY", active_run_id: active, items };
  calls = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    calls.push({ url: String(url), method: init?.method ?? "GET" });
    return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "content-type": "application/json" } });
  }) as any;
  const runs = { data: state.runs, error: null, loading: false, reload: async () => {} };
  await act(async () => { render(wrap(<HolidayRunsBlock runs={runs} onChanged={() => {}} />)); });
  await screen.findByTestId("hr-table");
};
const DONE = run("HLR-2", "DONE", { active: true, gate: { ok: true, failed: [], items: [] } });
const RAW = /nen_on_dinh|du_lieu_day_du|base_check|max_abs_ln|detrended|level_f|drift_pct|_/;
beforeEach(() => { localStorage.clear(); });
afterEach(() => cleanup());

describe("1.4.20 SOFT_GATE follows the backend APPROVABLE", () => {
  it("contains nen_on_dinh, not du_lieu_day_du, and equals APPROVABLE + APPROVABLE_IF_THRESHOLD of backend holiday/auto.py", () => {
    const src = readFileSync(join(__dirname, "..", "..", "backend", "app", "holiday", "auto.py"), "utf8");
    const names = (key: string) => {
      const m = new RegExp(`^${key}\\s*=\\s*\\(([^)]*)\\)`, "m").exec(src);
      expect(m, `${key} not found in auto.py`).toBeTruthy();
      return (m![1].match(/"([a-z0-9_]+)"/g) ?? []).map((s) => s.replace(/"/g, ""));
    };
    const backend = new Set([...names("APPROVABLE"), ...names("APPROVABLE_IF_THRESHOLD")]);
    expect(backend.has("nen_on_dinh")).toBe(true);
    expect(SOFT_GATE.has("nen_on_dinh")).toBe(true);
    expect(SOFT_GATE.has("du_lieu_day_du")).toBe(false);
    expect(backend.has("du_lieu_day_du")).toBe(false);
    expect([...SOFT_GATE].sort()).toEqual([...backend].sort());
  });
});

describe("1.4.20 the block 'Chốt nền'", () => {
  it("one sentence per year with the numbers, plain Vietnamese, no internal code", async () => {
    const nen = [NEN(), NEN({ year: "2025", warned: false, max_abs_ln: 0.05, base_check: 0.05, max_day: "2025-01-29", level_f: 1.02, drift_pct: 3.2, detrended_max: 0.04 })];
    await mount([run("HLR-8", "HELD", { gate: baseGate(nen) }), DONE]);
    const rows = within(screen.getByTestId("hr-held-detail-nen-years")).getAllByRole("listitem").map((x) => x.textContent!);
    expect(rows).toHaveLength(2);
    // the gaps are |ln f| shown as an approximate range (ln 0.213 -> 19-24 %), the level is actual / base (1.14 -> actual 14 % above the base)
    expect(rows[0]).toBe("Tết Âm lịch 2026: ngày lệch nhất so với nền là 01/01/2026 (lệch khoảng 19–24 %); thực tế cao hơn nền khoảng 14 %; "
      + "trong 4 tuần nền nhu cầu giảm 8,5 %; sau khi bỏ mức nền và xu hướng còn lệch tối đa khoảng 16–19 % (ngưỡng cảnh báo khoảng 10 %) Năm này có cảnh báo.");
    expect(rows[1]).toContain("ngày lệch nhất so với nền là 29/01/2025 (lệch khoảng 5 %); thực tế cao hơn nền khoảng 2 %; trong 4 tuần nền nhu cầu tăng 3,2 %;");
    expect(rows[1]).toContain("còn lệch tối đa khoảng 4 % (ngưỡng cảnh báo khoảng 10 %) Năm này không có cảnh báo.");
    expect(screen.getByTestId("hr-held-detail-nen-approx").textContent).toContain("gần đúng");
    const block = screen.getByTestId("hr-held-detail-nen").textContent!;
    expect(block).toContain("Chốt nền");
    expect(block).not.toMatch(RAW);
    expect(block).not.toMatch(/undefined|null|NaN/);
    // the held reason and the table name it in a sentence too
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("4 tuần dùng làm nền");
    expect(screen.getByTestId("hr-held-reason").textContent).not.toMatch(RAW);
  });

  it("the plain explanation says: what it measures, the 10 % threshold is not measured, the 24/12 measurement, another holiday, what approving means", async () => {
    await mount([run("HLR-8", "HELD", { gate: baseGate([NEN()]) }), DONE]);
    const why = screen.getByTestId("hr-held-detail-nen-why").textContent!;
    expect(why).toContain("4 tuần dùng làm nền có bình thường không");
    expect(why).toContain("Ngưỡng 10 % là con số do Claude Code đặt ngày 19/12/2026, không đo từ dữ liệu");
    expect(why).toContain("24/12/2026");
    expect(why).toContain("giá trị trung vị 0,42 (khoảng 34–52 %)");
    expect(why).toContain("không cửa sổ nào từ 10 % trở xuống");
    expect(why).toContain("một ngày lễ khác nằm trong 4 tuần nền");
    expect(why).toContain("Duyệt nghĩa là áp dụng hệ số của lần học này từ file Excel kế tiếp");
    // U4: the evidence that a high base makes the factors worse is thin (2 comparisons), so no automatic rule is implied
    expect(why).toContain("mới dựa trên 2 phép so sánh");
    expect(why).toContain("không có quy tắc tự động nào được ngụ ý");
    expect(why).not.toMatch(RAW);
  });

  it("English text when the language is English", async () => {
    localStorage.setItem("df.lang", "en");
    await mount([run("HLR-8", "HELD", { gate: baseGate([NEN({ drift_pct: 4.26, level_f: 0.9 })]) }), DONE]);
    const row = within(screen.getByTestId("hr-held-detail-nen-years")).getByRole("listitem").textContent!;
    expect(row).toContain("Tết Âm lịch 2026: the day furthest from the base is 01/01/2026 (off by about 19–24 %); the actual level is about 10 % below the base;");
    expect(row).toContain("over the 4 base weeks demand rises by 4.3 %;");
    expect(row).toContain("the largest remaining gap is about 16–19 % (warning threshold about 10 %) This year has a warning.");
    const why = screen.getByTestId("hr-held-detail-nen-why").textContent!;
    expect(why).toContain("not measured from data");
    expect(why).toContain("rests on only 2 comparisons");
    expect(why).toContain("median value 0.42 (about 34–52 %)");
    expect(screen.getByTestId("hr-held-detail-nen").textContent).not.toMatch(RAW);
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("the 4 weeks used as the base");
  });

  it("a year with no numbers (too few days) says so; a missing number is a dash, never 'null'", async () => {
    const nen = [NEN({ year: "2025", warned: false, base_check: null, max_abs_ln: null, max_day: null, level_f: null, drift_pct: null, detrended_max: null }),
      NEN({ drift_pct: null, level_f: null, detrended_max: null })];
    await mount([run("HLR-8", "HELD", { gate: baseGate(nen) }), DONE]);
    const rows = within(screen.getByTestId("hr-held-detail-nen-years")).getAllByRole("listitem").map((x) => x.textContent!);
    expect(rows[0]).toBe("Tết Âm lịch 2025: chưa đo chi tiết được (không đủ ngày trong 4 tuần nền, hoặc số đo không hợp lệ).");
    expect(rows[1]).toContain("(lệch khoảng 19–24 %)");
    // a missing level / trend / remaining gap is a neutral sentence, never "- %"
    expect(rows[1]).toContain("chưa đo được mức nền so với thực tế; chưa đo được xu hướng trong 4 tuần nền; chưa đo được độ lệch còn lại sau khi bỏ mức nền và xu hướng (ngưỡng cảnh báo khoảng 10 %)");
    expect(screen.getByTestId("hr-held-detail-nen").textContent).not.toMatch(/undefined|null|NaN|— %/);
  });

  it("a number that is not finite (the string 'inf' of a JSON record) is a neutral sentence, never NaN / Infinity / 'inf'", async () => {
    const nen = [NEN({ drift_pct: "inf", level_f: "inf", detrended_max: "inf" }), NEN({ year: "2025", max_abs_ln: "inf", base_check: "inf" })];
    await mount([run("HLR-8", "HELD", { gate: baseGate(nen) }), DONE]);
    const rows = within(screen.getByTestId("hr-held-detail-nen-years")).getAllByRole("listitem").map((x) => x.textContent!);
    expect(rows[0]).toContain("(lệch khoảng 19–24 %); chưa đo được mức nền so với thực tế; chưa đo được xu hướng trong 4 tuần nền; chưa đo được độ lệch còn lại");
    expect(rows[1]).toContain("Tết Âm lịch 2025: chưa đo chi tiết được");
    expect(screen.getByTestId("hr-held-detail-nen").textContent).not.toMatch(/undefined|null|NaN|Infinity|inf\b|— %/);
  });
});

describe("1.4.20 records without the details", () => {
  it("nen empty or absent (an older record): one sentence 'cảnh báo nền (lần học này không ghi chi tiết)', no crash", async () => {
    for (const nen of [[], undefined, null]) {
      await mount([run("HLR-8", "HELD", { gate: baseGate(nen as any) }), DONE]);
      expect(screen.getByTestId("hr-held-detail-nen-none").textContent).toBe("Có cảnh báo nền (lần học này không ghi chi tiết).");
      expect(screen.getByTestId("hr-held-detail-nen-why")).toBeTruthy();
      cleanup();
    }
  });

  it("a record 1.4.19 (no items, no prev_run_id, no nen) and a gate without items still render", async () => {
    const old = { ok: false, failed: ["tong_ngay_le"], change_pct: 6.5, threshold_pct: 5, items: [{ name: "tong_ngay_le", ok: false }] };
    await mount([run("HLR-8", "HELD", { gate: old }), DONE]);
    expect(screen.queryByTestId("hr-held-detail-nen")).toBeNull();
    expect(screen.getByTestId("hr-held-detail-total")).toBeTruthy();
    cleanup();
    await mount([run("HLR-8", "HELD", { gate: { ok: false, failed: ["du_lieu_day_du"] } }), DONE]);
    expect(screen.getByTestId("hr-held")).toBeTruthy();
    expect(screen.queryByTestId("hr-held-detail-nen")).toBeNull();
  });

  it("an item nen_on_dinh that passed shows no block", async () => {
    const g = gateOf(["tong_ngay_le"], [{ name: "nen_on_dinh", ok: true, nen: [NEN({ warned: false })] }, { name: "tong_ngay_le", ok: false }], { change_pct: 6.5, threshold_pct: 5 });
    await mount([run("HLR-8", "HELD", { gate: g }), DONE]);
    expect(screen.queryByTestId("hr-held-detail-nen")).toBeNull();
  });
});

describe("1.4.20 the first learning: day changes against x1.0 next to the base check", () => {
  const DAY = (day: string, pct: number | null) => ({ holiday_type: "Tết Âm lịch", day, pct, method: "thay_the" });
  const first = (prev: string | null) => baseGate([NEN()], {
    prev_run_id: prev, day_threshold_pct: 15, max_day_change: DAY("2027-02-05", 22.5), day_changes_top: [DAY("2027-02-05", 22.5), DAY("2027-02-04", -9.1)],
  });

  it("prev_run_id null: the sentence 'so với x1,0, chỉ để tham khảo' and the days sit in the block", async () => {
    await mount([run("HLR-8", "HELD", { gate: first(null) })], null);
    const f = screen.getByTestId("hr-held-detail-nen-first");
    expect(f.textContent).toContain("so với x1,0, chỉ để tham khảo");
    const rows = within(f).getAllByRole("listitem").map((x) => x.textContent!);
    expect(rows[0]).toBe("Tết Âm lịch, ngày 05/02/2027: +22,5 % (ước tính)");
    expect(rows[1]).toContain("04/02/2027");
    expect(screen.queryByTestId("hr-held-detail-top")).toBeNull();        // not listed twice
    expect(screen.queryByTestId("hr-held-detail-maxday")).toBeNull();
    expect(f.textContent).not.toMatch(RAW);
  });

  it("prev_run_id set: no first-learning list, the usual lists stay", async () => {
    await mount([run("HLR-8", "HELD", { gate: first("HLR-2") }), DONE]);
    expect(screen.queryByTestId("hr-held-detail-nen-first")).toBeNull();
    expect(screen.getByTestId("hr-held-detail-top")).toBeTruthy();
    expect(screen.getByTestId("hr-held-detail-maxday")).toBeTruthy();
  });

  it("English wording of the first-learning sentence", async () => {
    localStorage.setItem("df.lang", "en");
    await mount([run("HLR-8", "HELD", { gate: first(null) })], null);
    expect(screen.getByTestId("hr-held-detail-nen-first").textContent).toContain("against x1.0, for reference only");
  });
});

describe("1.4.20 approving", () => {
  it("only nen_on_dinh failed: the button is enabled, the box is the warn style, and the base block is in the box too", async () => {
    await mount([run("HLR-8", "HELD", { gate: baseGate([NEN()]) }), DONE]);
    expect(screen.getByTestId("hr-held-optional")).toBeTruthy();
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(false);
    await act(async () => { fireEvent.click(screen.getByTestId("hr-approve")); });
    expect(screen.getByTestId("hr-approve-failed").className).toContain("warn");
    expect(screen.getByTestId("hr-approve-failed").className).not.toContain("bad");
    expect(document.querySelector(".modal button.danger")).toBeNull();
    expect(within(screen.getByTestId("hr-approve-text")).getByTestId("hr-approve-detail-nen-years").textContent).toContain("Tết Âm lịch 2026");
    expect(screen.getByTestId("hr-approve-failed").textContent).not.toMatch(RAW);
    await act(async () => { fireEvent.click(screen.getByText("Duyệt và áp dụng", { selector: ".modal button" })); });
    expect(calls.some((c) => c.url === "/api/holiday-effect/approve" && c.method === "POST")).toBe(true);
  });

  it("nen_on_dinh together with du_lieu_day_du: no approval (button disabled, a sentence says why, nothing is posted)", async () => {
    const g = gateOf(["du_lieu_day_du", "nen_on_dinh"], [{ name: "du_lieu_day_du", ok: false }, BASE_ITEM([NEN()])]);
    await mount([run("HLR-8", "HELD", { gate: g }), DONE]);
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByTestId("hr-held-optional")).toBeNull();
    expect(screen.getByTestId("hr-held-refused-data").textContent).toContain("chưa thấy đủ các ngày");
    expect(screen.getByTestId("hr-held-refused-data").textContent).not.toContain("học lại sau khi dữ liệu được nạp");
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("thiếu ngày hoặc thiếu dòng");
    expect(screen.getByTestId("hr-held-reason").textContent).not.toMatch(RAW);
    fireEvent.click(screen.getByTestId("hr-approve"));
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("an old record failed on du_lieu_day_du alone (1.4.19: a warning counted as missing data) cannot be approved either", async () => {
    await mount([run("HLR-8", "HELD", { gate: { ok: false, failed: ["du_lieu_day_du"], items: [{ name: "du_lieu_day_du", ok: false }] } }), DONE]);
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("1.4.20 records stored before 1.4.20 (no gate_version) and runs the tool learns again (gate.recheck)", () => {
  const LEG = { ok: false, failed: ["du_lieu_day_du"], items: [{ name: "du_lieu_day_du", ok: false }] };

  it("du_lieu_day_du without gate_version and without the base numbers: the neutral legacy label, not 'thiếu ngày hoặc thiếu dòng'", async () => {
    await mount([run("HLR-8", "HELD", { gate: LEG }), DONE]);
    const reason = screen.getByTestId("hr-held-reason").textContent!;
    expect(reason).toContain("lần học lưu trước 1.4.20");
    expect(reason).toContain("hai mục này là một");
    expect(reason).not.toContain("thiếu ngày hoặc thiếu dòng");
    expect(reason).not.toMatch(RAW);
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(true);
  });

  it("the same gate with gate_version 1.4.20 keeps the new wording (days or rows missing)", async () => {
    await mount([run("HLR-8", "HELD", { gate: { ...LEG, gate_version: "1.4.20" } }), DONE]);
    const reason = screen.getByTestId("hr-held-reason").textContent!;
    expect(reason).toContain("thiếu ngày hoặc thiếu dòng");
    expect(reason).not.toContain("lưu trước 1.4.20");
  });

  it("English legacy label", async () => {
    localStorage.setItem("df.lang", "en");
    await mount([run("HLR-8", "HELD", { gate: LEG }), DONE]);
    expect(screen.getByTestId("hr-held-reason").textContent).toContain("run stored before 1.4.20");
    expect(screen.getByTestId("hr-held-refused-data").textContent).toContain("did not see every day");
  });

  it("gate.recheck: the approve button is disabled with a sentence, nothing is posted, the 'may approve' hint is hidden", async () => {
    await mount([run("HLR-8", "HELD", { gate: baseGate([NEN()], { recheck: true, gate_version: "1.4.20" }) }), DONE]);
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("hr-held-refused-recheck").textContent).toContain("mục đó được kiểm lại ở lần học sau");
    expect(screen.queryByTestId("hr-held-optional")).toBeNull();
    fireEvent.click(screen.getByTestId("hr-approve"));
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("gate.recheck false (or absent): the approve button stays enabled for nen_on_dinh", async () => {
    await mount([run("HLR-8", "HELD", { gate: baseGate([NEN()], { recheck: false, gate_version: "1.4.20" }) }), DONE]);
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByTestId("hr-held-refused-recheck")).toBeNull();
    expect(screen.getByTestId("hr-held-optional")).toBeTruthy();
  });

  it("English text of the recheck sentence", async () => {
    localStorage.setItem("df.lang", "en");
    await mount([run("HLR-8", "HELD", { gate: baseGate([NEN()], { recheck: true }) }), DONE]);
    expect(screen.getByTestId("hr-held-refused-recheck").textContent).toContain("it is made again at a later learning");
  });
});

// 1420-1 (data review DR2): the backend refuses a run with a failed item time fixes beside another approvable one (gate.recheck false,
// gate.recheck_items ["tong_ngay_le"]: the total was never compared); the page reads recheck_items too
describe("1.4.20 gate.recheck_items (a failed item time fixes, recheck false)", () => {
  const MIXED = (later: string[]) => gateOf(["doi_lon_nhat_ngay", "tong_ngay_le"], [
    { name: "doi_lon_nhat_ngay", ok: false, detail: "x", kind: "nguong" }, { name: "tong_ngay_le", ok: false, detail: "KHONG KIEM DUOC" }],
  { recheck: false, recheck_items: later, gate_version: "1.4.20" });

  it("recheck_items only: Approve disabled, the confirm never opens, nothing is posted, the recheck sentence is shown", async () => {
    await mount([run("HLR-8", "HELD", { gate: MIXED(["tong_ngay_le"]) }), DONE]);
    expect((screen.getByTestId("hr-approve") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("hr-held-refused-recheck").textContent).toBe(
      "Lần học này chưa thể duyệt: còn mục kiểm chưa kiểm được (đang chờ dữ liệu hoặc file Excel); mục đó được kiểm lại ở lần học sau. Chưa áp vào số dự báo.");
    expect(screen.queryByTestId("hr-held-optional")).toBeNull();
    fireEvent.click(screen.getByTestId("hr-approve"));
    expect(screen.queryByTestId("hr-approve-text")).toBeNull();
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("recheck_items empty and recheck false: Approve and Confirm enabled when nothing else blocks", async () => {
    await mount([run("HLR-8", "HELD", { gate: MIXED([]) }), DONE]);
    expect(screen.queryByTestId("hr-held-refused-recheck")).toBeNull();
    const btn = screen.getByTestId("hr-approve") as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    fireEvent.click(btn);
    expect(screen.getByTestId("hr-approve-text")).toBeTruthy();
    expect(screen.queryByTestId("hr-approve-refused-recheck")).toBeNull();
    const ok = within(screen.getByRole("dialog")).getByRole("button", { name: /Duyệt và áp dụng/ }) as HTMLButtonElement;
    expect(ok.disabled).toBe(false);
  });
});
