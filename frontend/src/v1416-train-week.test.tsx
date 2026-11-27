import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { I18nProvider } from "./i18n";
import TrainWeekCard from "./components/TrainWeekCard";

// 1.4.16 (lot B): card "Học bù / học tuần mô hình". Backend mocked (unit, fake fetch, no network): the default origin is the newest
// incomplete one, the preview writes nothing and shows the checks, the confirm area opens only when can_run, the run button stays
// locked until the typed text and the reason are right, then the run body and the result (job id, the "Làm mới" hint).
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider><MemoryRouter>{el}</MemoryRouter></I18nProvider>;
beforeEach(() => localStorage.clear());

const PHRASE = "HOC-BU-2026-11-25";
const REASON = "bu moc 16/11 bi lo";
const WEEKLY = {
  scope: { label: "p.d.t" },
  origins: [
    { origin: "2026-11-23", complete: true, state: "COMPLETE" },
    { origin: "2026-11-16", complete: false, state: "MISSING" },
    { origin: "2026-11-09", complete: true, state: "COMPLETE" },
  ],
};
const check = (code: string, ok: boolean | null, blocks = true, detail: string | null = null) =>
  ({ code, ok, blocks, detail, vi: `vi ${code}`, en: `en ${code}` });
const PREVIEW = {
  origin: "2026-11-16", can_run: true, missing_models: ["V33_L112", "V36_two_stage"],
  checks: [check("TRAIN_WEEK_ORIGIN_INVALID", true), check("TRAIN_WEEK_NOTHING_TO_DO", true), check("HEAVY_JOB_RUNNING", true),
    check("LOW_FREE_RAM", null, true, "free_ram_mb unknown / 3072 MB"), check("TRAIN_WEEK_INFO_TRAIN_FLOW_OFF", null, false)],
  models: [{ model: "MOC", state: "DONE", attempts: 1, last_error: null }, { model: "V33_L112", state: "FAILED_LAST", attempts: 1, last_error: "TrainError: boom" },
    { model: "V36_two_stage", state: "MISSING", attempts: 0, last_error: null }],
  estimate: { runs_max: 6, total_train_seconds: null, peak_ram_mb: null,
    per_model: [{ model: "V33_L112", runs: 6, train_seconds: 35, peak_ram_mb: 350 }, { model: "V36_two_stage", runs: 0, train_seconds: null, peak_ram_mb: null }] },
  timeout_seconds: 10920, child_timeout_seconds: 10800, confirm_phrase: PHRASE, reason_min_length: 10, ops_lock_checked: true,
  no_login_warning: true, windows: ["23:45-00:15", "00:45-03:45"], window: null,
  resources: { free_ram_mb: null, free_commit_mb: 20000 }, thresholds: { min_free_ram_mb: 3072, min_free_commit_mb: 5120 },
  effects: [{ code: "TRAIN_WEEK_EFFECT_NO_PUBLISHED_CHANGE", vi: "Không đổi số dự báo đã công bố", en: "Published forecasts do not change" }],
};
const RUN = { job_id: "JOB-77", origin: "2026-11-16", already_active: false, active_origin: "2026-11-16", audit_logged: true,
  message: { code: "TRAIN_WEEK_STARTED", vi: "Đã bắt đầu học (chạy nền).", en: "The training has started." } };

interface Call { url: string; method: string; body: any }
let calls: Call[] = [];
function backend(o: { preview?: any; run?: any } = {}) {
  calls = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    const u = String(url);
    const method = init?.method ?? "GET";
    calls.push({ url: u, method, body: init?.body ? JSON.parse(init.body) : undefined });
    if (u.startsWith("/api/training/weekly-models")) return json(WEEKLY);
    if (u === "/api/training/week/preview") return json(o.preview ?? PREVIEW);
    if (u === "/api/training/week/run") return json(o.run ?? RUN);
    return json({ code: "TEST_UNAVAILABLE" }, 503);
  }) as any;
}
const posts = () => calls.filter((c) => c.method === "POST");
const mount = async () => { await act(async () => { render(wrap(<TrainWeekCard />)); }); await screen.findByTestId("tw-origin"); };
const preview = async () => { await act(async () => { fireEvent.click(screen.getByTestId("tw-preview")); }); await screen.findByTestId("tw-preview-area"); };

describe("1.4.16 train week card", () => {
  it("chooses the newest incomplete origin, previews (one POST, nothing else) and shows the checks, models, estimate and effects", async () => {
    backend();
    await mount();
    expect(calls[0].url).toBe("/api/training/weekly-models?weeks=8");
    const sel = screen.getByTestId("tw-origin") as HTMLSelectElement;
    expect(sel.value).toBe("2026-11-16");
    expect(sel.options[0].textContent).toContain("Đủ");
    expect(sel.options[1].textContent).toContain("Thiếu");
    expect(screen.getByTestId("tw-no-login").textContent).toContain("ai có link đều bấm được");
    // FIX3 G4: the card states when the button opens for today's origin and what to do with a switch OFF
    const rule = screen.getByTestId("tw-today-rule").textContent ?? "";
    for (const s of ["HÔM NAY", "FAILED", "SPIKE_LINES", "Excel hôm nay", "train_enabled", "spike_cleaning", "thứ Hai trước đó"]) expect(rule).toContain(s);
    // FIX1 Q3: shown up front, before any preview
    expect(screen.getByTestId("tw-no-number-change").textContent).toContain("Học xong KHÔNG tự đổi số đã phát hành");
    expect(screen.getByTestId("tw-no-number-change").textContent).toContain("cần bạn tự quyết");
    expect(posts()).toEqual([]);
    await preview();
    expect(posts()).toEqual([{ url: "/api/training/week/preview", method: "POST", body: { origin: "2026-11-16" } }]);
    expect(screen.getByTestId("tw-res-HEAVY_JOB_RUNNING").textContent).toBe("Đạt");
    expect(screen.getByTestId("tw-res-LOW_FREE_RAM").textContent).toContain("Không đo được");
    expect(screen.getByTestId("tw-res-TRAIN_WEEK_INFO_TRAIN_FLOW_OFF").textContent).toBe("Thông tin");
    expect(screen.getByTestId("tw-model-V33_L112").textContent).toContain("TrainError: boom");
    expect(screen.getByTestId("tw-est-total").textContent).toContain("Chưa có số đo");
    expect(screen.getByTestId("tw-estimate").textContent).toContain("ước tính từ 6 lần gần nhất");
    expect(screen.getByTestId("tw-effects").textContent).toContain("Không đổi số dự báo đã công bố");
    expect(screen.getByTestId("tw-resources").textContent).toContain("chưa đo được");
    expect(screen.queryByTestId("tw-lock-unchecked")).toBeNull();
  });

  it("locks the run button until the typed text and the reason are right, then runs with the body and shows the job and the hint", async () => {
    backend();
    await mount();
    await preview();
    expect(screen.getByTestId("tw-text").textContent).toBe(PHRASE);
    const go = screen.getByTestId("tw-run") as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByTestId("tw-input"), { target: { value: PHRASE.toLowerCase() } });
    fireEvent.change(screen.getByTestId("tw-reason"), { target: { value: REASON } });
    expect(go.disabled).toBe(true);                                                          // wrong text
    fireEvent.change(screen.getByTestId("tw-input"), { target: { value: "HOC-BU-2026-11-24" } });
    expect(go.disabled).toBe(true);                                                          // yesterday's text
    fireEvent.change(screen.getByTestId("tw-input"), { target: { value: PHRASE } });
    fireEvent.change(screen.getByTestId("tw-reason"), { target: { value: "ngan" } });
    expect(go.disabled).toBe(true);                                                          // reason too short
    fireEvent.change(screen.getByTestId("tw-reason"), { target: { value: `  ${REASON}  ` } });
    expect(go.disabled).toBe(false);
    await act(async () => { fireEvent.click(go); });
    expect(posts()[1]).toEqual({ url: "/api/training/week/run", method: "POST", body: { origin: "2026-11-16", confirm: PHRASE, reason: REASON } });
    expect(posts()).toHaveLength(2);
    const done = await screen.findByTestId("tw-done");
    expect(screen.getByTestId("tw-done-job").textContent).toContain("JOB-77");
    expect(done.textContent).toContain("Việc nặng");
    expect(screen.getByTestId("tw-after").textContent).toContain("Làm mới");
    expect(screen.getByTestId("tw-after").querySelector("a")!.getAttribute("href")).toBe("/daily-forecast");
    expect(screen.queryByTestId("tw-confirm-area")).toBeNull();                             // no second press from the same preview
  });

  it("a blocked preview shows the blocking line and no confirm area; the lock warning when the lock is not checked", async () => {
    backend({ preview: { ...PREVIEW, can_run: false, ops_lock_checked: false,
      checks: [check("HEAVY_JOB_RUNNING", false, true, "FORECAST_REFRESH JOB-1 RUNNING"), check("TRAIN_WEEK_NOTHING_TO_DO", true)] } });
    await mount();
    await preview();
    expect(screen.getByTestId("tw-res-HEAVY_JOB_RUNNING").textContent).toBe("Chặn");
    expect(screen.getByTestId("tw-check-HEAVY_JOB_RUNNING").textContent).toContain("FORECAST_REFRESH JOB-1 RUNNING");
    expect(screen.getByTestId("tw-verdict").textContent).toContain("Chưa chạy được");
    expect(screen.queryByTestId("tw-confirm-area")).toBeNull();
    expect(screen.queryByTestId("tw-run")).toBeNull();
    expect(screen.getByTestId("tw-lock-unchecked").textContent).toContain("Khóa vận hành không được kiểm trên máy này");
  });

  it("an already active training is said as such, with its job and origin", async () => {
    backend({ run: { ...RUN, job_id: "JOB-1", already_active: true, active_origin: "2026-11-23",
      message: { code: "TRAIN_WEEK_ALREADY_ACTIVE", vi: "Đã có một lần học đang chờ hoặc đang chạy", en: "Already queued" } } });
    await mount();
    await preview();
    fireEvent.change(screen.getByTestId("tw-input"), { target: { value: PHRASE } });
    fireEvent.change(screen.getByTestId("tw-reason"), { target: { value: REASON } });
    await act(async () => { fireEvent.click(screen.getByTestId("tw-run")); });
    const done = await screen.findByTestId("tw-done");
    expect(done.textContent).toContain("Đã có một lần học đang chờ hoặc đang chạy");
    expect(screen.getByTestId("tw-done-job").textContent).toContain("JOB-1");
    expect(screen.getByTestId("tw-done-job").textContent).toContain("không tạo việc thứ hai");
  });

  it("changing the origin drops the preview", async () => {
    backend();
    await mount();
    await preview();
    fireEvent.change(screen.getByTestId("tw-origin"), { target: { value: "2026-11-09" } });
    expect(screen.queryByTestId("tw-preview-area")).toBeNull();
  });
});

// FIX2: an unexpected (empty) answer must never throw and blank the page
describe("1.4.16 train week card tolerates an empty payload", () => {
  it("origins list answered with {}: no origins, no throw", async () => {
    calls = [];
    globalThis.fetch = vi.fn(async () => json({})) as any;
    await act(async () => { render(wrap(<TrainWeekCard />)); });
    expect(await screen.findByTestId("tw-no-origins")).toBeTruthy();
    expect(screen.getByTestId("tw-reload")).toBeTruthy();
  });

  it("preview answered with {}: the card stays up and cannot run", async () => {
    backend({ preview: {} });
    await mount();
    await act(async () => { fireEvent.click(screen.getByTestId("tw-preview")); });
    expect(await screen.findByTestId("tw-preview-area")).toBeTruthy();
    expect(screen.getByTestId("tw-verdict").textContent).toBeTruthy();
    expect(screen.queryByTestId("tw-confirm-area")).toBeNull();
  });
});
