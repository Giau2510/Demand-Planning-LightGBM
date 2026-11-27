import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { DICT, I18nProvider } from "./i18n";
import SpikeRunCard from "./components/SpikeRunCard";

// 1.4.16 (lot C): card "Đánh dấu đơn đột biến (SPIKE_LINES)": preview (read only) -> typed text + reason -> run.
// Backend mocked (unit, fake fetch, no network).
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider><MemoryRouter>{el}</MemoryRouter></I18nProvider>;
beforeEach(() => localStorage.clear());

const PHRASE = "CHAY-SPIKE-2026-11-25";
const REASON = "bu dem 25/11 bi dung";
const ok = (code: string) => ({ code, ok: true, detail: code.toLowerCase(), reason: null, message: null, params: {} });
const PREVIEW = {
  date: "2026-11-25", today: "2026-11-25", can_run: true, existing_runs: [],
  checks: ["DATE", "SEL2_ENABLED", "SOURCE", "CUSTOMER_COLUMN", "D1_DONE", "FULL_RUN_DONE", "NO_NEWER_FLAGS", "EXISTING_RUNS", "HEAVY_GUARD"].map(ok),
  child_timeout_seconds: 2700, job_timeout_seconds: 7320, timeout_seconds: 2820, estimate_seconds: 1500, estimate_runs: 4, estimate_max_runs: 6,
  bq_estimate: null, bq_estimate_called: false, confirm_phrase: PHRASE, reason_min_length: 10, spike_cleaning: true,
  effects: [{ code: "SPIKE_RUN_EFFECT_PUBLISHED_UNCHANGED", vi: "Số dự báo và file Excel ĐÃ công bố không đổi.", en: "Published numbers do not change." }],
  ops_lock_checked: true, ops_lock_source: "env", ops_locks: [], no_login_warning: true, initial_available: false,
};
const NO_FULL = {
  ...PREVIEW, can_run: false,
  checks: PREVIEW.checks.map((c) => c.code !== "FULL_RUN_DONE" ? c : {
    code: "FULL_RUN_DONE", ok: false, detail: "no full run", reason: "SPIKE_RUN_NO_FULL_RUN", params: {},
    message: { code: "SPIKE_RUN_NO_FULL_RUN", vi: "Phạm vi này chưa có lần đánh dấu đủ toàn lịch sử (lần đầu, --initial)", en: "No full run (--initial)" },
  }),
};
const STARTED = { job: { id: "JOB-1", status: "PENDING", idempotency_key: "SPIKE_LINES:MANUAL:ab" }, date: "2026-11-25", already_active: false,
  message: { code: "SPIKE_RUN_STARTED", vi: "Đã gửi việc đánh dấu đơn đột biến cho bộ chạy", en: "Handed to the runner" } };

interface Call { url: string; method: string; body: any }
function backend(o: { preview?: (b: any) => Response; run?: (b: any) => Response } = {}) {
  const calls: Call[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(init.body) : undefined;
    calls.push({ url: u, method, body });
    if (u === "/api/spike-lines/run/preview") return o.preview ? o.preview(body) : json(PREVIEW);
    if (u === "/api/spike-lines/run") return o.run ? o.run(body) : json(STARTED, 202);
    return json({ code: "TEST_UNAVAILABLE" }, 503);
  }) as any;
  return calls;
}
const click = async (id: string) => { await act(async () => { fireEvent.click(screen.getByTestId(id)); }); };
const type = (id: string, v: string) => fireEvent.change(screen.getByTestId(id), { target: { value: v } });

describe("1.4.16 SPIKE_LINES run card", () => {
  it("own i18n prefix: the texts of the sync-rollback card (sr.*) are not overwritten", () => {
    expect(DICT["sr.title"][0]).toBe("Quay lại lần đồng bộ");
    expect(DICT["srun.title"][0]).toContain("SPIKE_LINES");
  });

  it("FIX3: the DATE label says today only (the backend refuses any other day), never '30 days'", () => {
    expect(DICT["srun.check.DATE"][0]).toContain("HÔM NAY");
    expect(DICT["srun.check.DATE"][1]).toContain("TODAY");
    expect(DICT["srun.check.DATE"].join(" ")).not.toMatch(/30/);
    expect(DICT["srun.check.BUSY_TODAY"][0]).toContain("hôm nay");
  });

  it("shows the fixed lines and sends nothing until Preview is pressed", () => {
    const calls = backend();
    render(wrap(<SpikeRunCard />));
    expect(screen.getByTestId("srun-no-login").textContent).toContain("ai có link đều bấm được");
    expect(screen.getByTestId("srun-no-initial").textContent).toContain("--initial");
    expect(screen.queryByTestId("srun-confirm")).toBeNull();
    expect(calls).toEqual([]);
  });

  it("preview with no day and no BigQuery estimate: body {with_bq_estimate:false}; conditions, estimate, timeout, effects", async () => {
    const calls = backend();
    render(wrap(<SpikeRunCard />));
    await click("srun-preview");
    expect(calls).toEqual([{ url: "/api/spike-lines/run/preview", method: "POST", body: { with_bq_estimate: false } }]);
    expect(screen.getByTestId("srun-check-HEAVY_GUARD").getAttribute("data-ok")).toBe("true");
    expect(screen.getByTestId("srun-estimate").textContent).toContain("4");
    expect(screen.getByTestId("srun-timeout").textContent).toContain("47 min");
    expect(screen.getByTestId("srun-effects").textContent).toContain("không đổi");
    expect(screen.getByTestId("srun-existing-none")).toBeTruthy();
    expect(screen.getByTestId("srun-text").textContent).toBe(PHRASE);
  });

  it("the day and the estimate box go to the preview", async () => {
    const calls = backend({ preview: () => json({ ...PREVIEW, date: "2026-11-24", estimate_seconds: null, estimate_runs: 0,
      bq_estimate: { status: "DRY_RUN", read_start: "2026-11-20", read_end: "2026-11-23", estimated_bytes: 1.5e9, cap_bytes: 1e10 } }) });
    render(wrap(<SpikeRunCard />));
    fireEvent.change(screen.getByPlaceholderText("DD/MM/YYYY"), { target: { value: "24/11/2026" } });
    fireEvent.click(screen.getByTestId("srun-with-bq"));
    await click("srun-preview");
    expect(calls[0].body).toEqual({ date: "2026-11-24", with_bq_estimate: true });
    expect(screen.getByTestId("srun-estimate").textContent).toContain("chưa có số đo");
    expect(screen.getByTestId("srun-bq").textContent).toContain("20/11/2026");
  });

  it("the run button stays locked until the typed text is right and the reason is long enough; then runs once", async () => {
    const calls = backend();
    render(wrap(<SpikeRunCard />));
    await click("srun-preview");
    const btn = screen.getByTestId("srun-run") as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    type("srun-input", "CHAY-SPIKE-2026-11-24");
    type("srun-reason", REASON);
    expect(btn.disabled).toBe(true);                                       // wrong text
    type("srun-input", PHRASE);
    type("srun-reason", "ngan");
    expect(btn.disabled).toBe(true);                                       // reason too short
    type("srun-reason", REASON);
    expect(btn.disabled).toBe(false);
    await click("srun-run");
    expect(calls.filter((c) => c.url === "/api/spike-lines/run")).toEqual([
      { url: "/api/spike-lines/run", method: "POST", body: { date: "2026-11-25", confirm: PHRASE, reason: REASON } }]);
    expect(screen.getByTestId("srun-done-message").textContent).toContain("Đã gửi việc");
    expect(screen.getByTestId("srun-done-job").textContent).toContain("JOB-1");
    expect(screen.getByTestId("srun-done-refresh").textContent).toContain("Làm mới");
    expect(screen.queryByTestId("srun-already")).toBeNull();
  });

  it("a job already under way is said so", async () => {
    backend({ run: () => json({ ...STARTED, already_active: true, message: { code: "SPIKE_RUN_ALREADY_ACTIVE", vi: "Đang có một việc đánh dấu", en: "Already" } }, 202) });
    render(wrap(<SpikeRunCard />));
    await click("srun-preview");
    type("srun-input", PHRASE);
    type("srun-reason", REASON);
    await click("srun-run");
    expect(screen.getByTestId("srun-already").textContent).toContain("Không tạo việc mới");
    expect(screen.getByTestId("srun-already").textContent).toContain("ngày trước");      // FIX3 G3: today's job is refused
  });

  it("no full run yet: the reason names --initial, the confirmation never opens", async () => {
    backend({ preview: () => json(NO_FULL) });
    render(wrap(<SpikeRunCard />));
    await click("srun-preview");
    expect(screen.getByTestId("srun-check-FULL_RUN_DONE").getAttribute("data-ok")).toBe("false");
    expect(screen.getByTestId("srun-reason-FULL_RUN_DONE").textContent).toContain("--initial");
    expect(screen.getByTestId("srun-cannot-run")).toBeTruthy();
    expect(screen.queryByTestId("srun-confirm")).toBeNull();
    expect(screen.queryByTestId("srun-run")).toBeNull();
  });

  it("lock files not checked on this machine: the fixed warning", async () => {
    backend({ preview: () => json({ ...PREVIEW, ops_lock_checked: false, ops_lock_source: null }) });
    render(wrap(<SpikeRunCard />));
    await click("srun-preview");
    expect(screen.getByTestId("srun-lock-unchecked").textContent).toContain("bạn tự kiểm");
  });

  it("a refusal of the server is shown with its own message; no result is kept", async () => {
    backend({ run: () => json({ code: "HEAVY_JOB_RUNNING", vi: "Đang có một việc nặng chạy", en: "Heavy job running", detail: "CANDIDATE_TRAIN J1 RUNNING", params: {} }, 409) });
    render(wrap(<SpikeRunCard />));
    await click("srun-preview");
    type("srun-input", PHRASE);
    type("srun-reason", REASON);
    await click("srun-run");
    expect(await screen.findByText("Đang có một việc nặng chạy")).toBeTruthy();
    expect(screen.queryByTestId("srun-done")).toBeNull();
  });
});

// FIX2: an unexpected (empty) answer must never throw and blank the page
describe("1.4.16 SPIKE_LINES run card tolerates an empty payload", () => {
  it("preview answered with {}: the card stays up, shows no checks table rows and cannot run", async () => {
    backend({ preview: () => json({}) });
    render(wrap(<SpikeRunCard />));
    await click("srun-preview");
    expect(await screen.findByTestId("srun-result")).toBeTruthy();
    expect(screen.getByTestId("srun-existing-none")).toBeTruthy();
    expect(screen.getByTestId("srun-cannot-run")).toBeTruthy();
    expect(screen.queryByTestId("srun-confirm")).toBeNull();
  });
});
