import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { I18nProvider } from "./i18n";
import WeeklyModelsCard from "./components/WeeklyModelsCard";
import HeavyWorkCard from "./components/HeavyWorkCard";

// 1.4.16 (lot A): cards "Mô hình học theo tuần" and "Việc nặng". Backend mocked (unit, fake fetch, no network): the cards show what
// the API says, only GET requests are sent, and the button reloads.
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode) => <I18nProvider>{el}</I18nProvider>;
beforeEach(() => localStorage.clear());

const model = (name: string, status: string, extra: Record<string, unknown> = {}) => ({
  model: name, status, finished_at: status === "SUCCEEDED" ? "2026-11-23T02:10:00+00:00" : null, created_at: "2026-11-23T01:00:00+00:00",
  train_seconds: status === "SUCCEEDED" ? 125 : null, peak_ram_mb: status === "SUCCEEDED" ? 2048 : null, data_as_of: "2026-11-22",
  source: status === "MISSING" ? null : "SCHEDULE_WEEKLY", attempts: status === "MISSING" ? 0 : 1, possibly_stale: false, ...extra,
});
const NAMES = ["MOC", "V33_L112", "V36_two_stage"];
const WEEKLY = {
  today: "2026-11-25", scope: { scope_key: "BIGQUERY:p.d.t", data_source: "BIGQUERY", label: "p.d.t" }, data_as_of: "2026-11-22",
  latest: { origin: "2026-11-23", state: "MISSING", complete: false }, notes: [],
  origins: [
    { origin: "2026-11-23", state: "MISSING", complete: false, sources: ["SCHEDULE_WEEKLY"], days_using_prev_week: ["2026-11-23", "2026-11-24"],
      models: [model("MOC", "SUCCEEDED"), model("V33_L112", "SUCCEEDED"), model("V36_two_stage", "MISSING")] },
    { origin: "2026-11-16", state: "COMPLETE", complete: true, sources: ["MANUAL_UI", "SCHEDULE_CATCHUP"], days_using_prev_week: [],
      models: NAMES.map((n, i) => model(n, "SUCCEEDED", { source: i === 0 ? "MANUAL_UI" : "SCHEDULE_CATCHUP" })) },
    { origin: "2026-11-09", state: "FAILED", complete: false, sources: ["CLI"], days_using_prev_week: ["2026-11-10"],
      models: [model("MOC", "FAILED", { source: "CLI" }), model("V33_L112", "SUCCEEDED", { source: "CLI" }), model("V36_two_stage", "RUNNING", { source: "CLI", possibly_stale: true })] },
  ],
};
const HEAVY = {
  today: "2026-11-25", jobs_total: 1, stale_ignored_total: 0,
  jobs: [{ id: "JOB-1", job_type: "CANDIDATE_TRAIN", status: "RUNNING", elapsed_seconds: 754, stage: "TRAINING", reason: null, next_attempt: null }],
  waiting: [
    { job_type: "CANDIDATE_TRAIN", state: "WAIT", wait_for: "SPIKE_LINES", detail: "SPIKE_LINES_RUNNING", until: "2026-11-25T00:00:00+00:00", job: null },
    { job_type: "FORECAST_REFRESH", state: "WAIT", wait_for: "D1", detail: "WAITS_FOR_TODAYS_D1", until: null, job: null },
  ],
  resources: { free_ram_mb: 2000, free_commit_mb: 20000, ram_ok: false, commit_ok: true },
  window: { active: true, name: "00:45-03:45", windows: ["23:45-00:15", "00:45-03:45"], now_vn: "01:30" },
  locks: { ops_lock_checked: false, ops_lock_source: null, present: [] },
  thresholds: { min_free_ram_mb: 3072, min_free_commit_mb: 5120 },
  banner: { no_login_warning: true },
};

let calls: { url: string; method: string }[] = [];
function backend(o: { weekly?: any; heavy?: any; fail?: boolean } = {}) {
  calls = [];
  globalThis.fetch = vi.fn(async (url: any, init?: any) => {
    const u = String(url);
    calls.push({ url: u, method: init?.method ?? "GET" });
    if (o.fail) return json({ code: "INTERNAL_ERROR", vi: "Lỗi", en: "Error", category: "INTERNAL" }, 500);
    if (u.startsWith("/api/training/weekly-models")) return json(o.weekly ?? WEEKLY);
    if (u === "/api/heavy-work") return json(o.heavy ?? HEAVY);
    return json({ code: "TEST_UNAVAILABLE" }, 503);
  }) as any;
}
const mount = async (el: React.ReactNode) => { await act(async () => { render(wrap(el)); }); };

describe("1.4.16 weekly models card", () => {
  it("answers CHƯA đủ for the newest origin and lists the table with figures, sources and previous-week days", async () => {
    backend();
    await mount(<WeeklyModelsCard />);
    const answer = await screen.findByTestId("wk-answer");
    expect(answer.textContent).toContain("CHƯA đủ");
    expect(answer.textContent).toContain("23/11/2026");
    const rows = screen.getAllByTestId("wk-row");
    expect(rows.map((r) => r.getAttribute("data-origin"))).toEqual(["2026-11-23", "2026-11-16", "2026-11-09"]);      // newest first
    expect(within(rows[0]).getByTestId("wk-state").textContent).toBe("Thiếu");
    expect(within(rows[0]).getByTestId("wk-model-V36_two_stage").textContent).toContain("Thiếu");
    const moc = within(rows[0]).getByTestId("wk-model-MOC").textContent!;
    expect(moc).toContain("Xong");
    expect(moc).toContain("2 min 5 s");
    expect(moc).toMatch(/2[.,]048/);                                  // peak RAM (number format of the language)
    expect(within(rows[1]).getByTestId("wk-state").textContent).toBe("Đủ");
    expect(within(rows[1]).getByTestId("wk-source").textContent).toBe("Tay trên giao diện · Lịch học bù");
    expect(within(rows[0]).getByTestId("wk-source").textContent).toBe("Lịch tuần");
    // FIX1 #4: the days are listed on the row of the origin whose models were not ready (its own week)
    expect(within(rows[0]).getByTestId("wk-prev").textContent).toBe("23/11/2026, 24/11/2026");
    expect(within(rows[1]).getByTestId("wk-prev").textContent).toBe("—");
    expect(within(rows[2]).getByTestId("wk-state").textContent).toBe("Lỗi");
    expect(within(rows[2]).getByTestId("wk-source").textContent).toBe("Dòng lệnh");
    expect(within(rows[2]).getByTestId("wk-prev").textContent).toBe("10/11/2026");
    expect(within(rows[2]).getByTestId("wk-model-V36_two_stage").textContent).toContain("có thể đã dừng giữa chừng");
    expect(screen.getByTestId("wk-prev-help").textContent).toContain("MODEL_PREV_WEEK");
    expect(screen.getByTestId("wk-prev-help").textContent).toContain("mô hình của mốc này CHƯA có");
    expect(screen.getByTestId("wk-table").textContent).toContain("Ngày trong tuần của mốc phải dùng mô hình tuần trước");
    expect(calls.every((c) => c.method === "GET")).toBe(true);
  });

  it("says the origin is fully trained when it is", async () => {
    const o = { ...WEEKLY.origins[1] };
    backend({ weekly: { ...WEEKLY, latest: { origin: o.origin, state: "COMPLETE", complete: true }, origins: [o] } });
    await mount(<WeeklyModelsCard />);
    expect((await screen.findByTestId("wk-answer")).textContent).toContain("đã học đủ");
    expect(screen.getByTestId("wk-answer").className).toContain("ok");
  });

  it("without a scope shows the sentence and no table; a note is shown with its number", async () => {
    backend({ weekly: { today: "2026-11-25", scope: null, data_as_of: null, latest: null, origins: [], notes: ["NO_ACTIVE_SCOPE"] } });
    await mount(<WeeklyModelsCard />);
    expect((await screen.findByTestId("wk-answer")).textContent).toContain("Chưa có nguồn dữ liệu đang dùng");
    expect(screen.queryByTestId("wk-table")).toBeNull();
  });

  it("shows a note and reloads with the button", async () => {
    backend({ weekly: { ...WEEKLY, notes: ["SEL2_PIPELINE_OFF"] } });
    await mount(<WeeklyModelsCard />);
    expect((await screen.findByTestId("wk-note")).textContent).toContain("Quy trình chọn mô hình SEL2 đang tắt");
    await act(async () => { fireEvent.click(screen.getByTestId("wk-reload")); });
    expect(calls.filter((c) => c.url.startsWith("/api/training/weekly-models"))).toHaveLength(2);
  });

  it("shows the error box when the API fails", async () => {
    backend({ fail: true });
    await mount(<WeeklyModelsCard />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});

describe("1.4.16 heavy work card", () => {
  it("shows the running job, what is waited for, the low RAM against its threshold, the window, the lock line and the no-login banner", async () => {
    backend();
    await mount(<HeavyWorkCard />);
    expect((await screen.findByTestId("hv-banner")).textContent).toContain("Ứng dụng không có đăng nhập: ai có link đều bấm được nút ghi");
    const job = screen.getByTestId("hv-job").textContent!;
    expect(job).toContain("JOB-1");
    expect(job).toContain("Đang chạy");
    expect(job).toContain("12 min 34 s");
    expect(screen.getByTestId("hv-wait-CANDIDATE_TRAIN").textContent).toContain("Đang chờ bước đọc dòng đơn SO");
    expect(screen.getByTestId("hv-wait-FORECAST_REFRESH").textContent).toContain("Đang chờ D-1 hôm nay chạy xong");
    const ram = screen.getByTestId("hv-ram").textContent!;
    expect(ram).toMatch(/2[.,]000 MB/);
    expect(ram).toMatch(/3[.,]072 MB/);
    expect(ram).toContain("Thiếu");
    expect(screen.getByTestId("hv-commit").textContent).toContain("Đủ");
    expect(screen.getByTestId("hv-window").textContent).toContain("00:45-03:45");
    expect(screen.getByTestId("hv-window").textContent).toContain("không bắt đầu việc nặng");
    expect(screen.getByTestId("hv-lock-unchecked").textContent).toContain("Khóa vận hành không được kiểm trên máy này");
    expect(calls.every((c) => c.method === "GET")).toBe(true);
  });

  it("outside the window, with enough memory, no job and a lock file present", async () => {
    backend({ heavy: { ...HEAVY, jobs: [], jobs_total: 0, window: { active: false, name: null, windows: ["23:45-00:15", "00:45-03:45"], now_vn: "10:00" },
      resources: { free_ram_mb: 8000, free_commit_mb: 20000, ram_ok: true, commit_ok: true },
      waiting: [{ job_type: "CANDIDATE_TRAIN", state: "NOT_APPLICABLE", wait_for: null, detail: "SEL2_PIPELINE_OFF", until: null, job: null }],
      locks: { ops_lock_checked: true, ops_lock_source: "env", present: [{ env: "DF_RUN_DIR", name: "OPS_LOCK" }] } } });
    await mount(<HeavyWorkCard />);
    expect((await screen.findByTestId("hv-no-jobs")).textContent).toContain("Không có việc nặng");
    expect(screen.getByTestId("hv-window").textContent).toContain("Giờ Việt Nam hiện tại: 10:00");
    expect(screen.getByTestId("hv-wait-CANDIDATE_TRAIN").textContent).toContain("quy trình SEL2 đang tắt");
    expect(screen.getByTestId("hv-locks").textContent).toContain("DF_RUN_DIR");
    expect(screen.getByTestId("hv-locks").textContent).toContain("OPS_LOCK");     // FIX3: the file name, never a path
    expect(screen.queryByTestId("hv-lock-unchecked")).toBeNull();
    expect(screen.queryByTestId("hv-mem-unknown")).toBeNull();
  });

  it("warns when a reading cannot be taken and reloads with the button", async () => {
    backend({ heavy: { ...HEAVY, resources: { free_ram_mb: null, free_commit_mb: null, ram_ok: null, commit_ok: null } } });
    await mount(<HeavyWorkCard />);
    expect((await screen.findByTestId("hv-mem-unknown")).textContent).toContain("không đọc được");
    expect(screen.getByTestId("hv-ram").textContent).toContain("Không đọc được");
    await act(async () => { fireEvent.click(screen.getByTestId("hv-reload")); });
    expect(calls.filter((c) => c.url === "/api/heavy-work")).toHaveLength(2);
  });
});

// FIX2: an unexpected payload (the older page tests answer every unknown GET with {}) must never throw and blank the page
describe("1.4.16 cards tolerate an empty payload", () => {
  const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 20)); }); };

  it("weekly models card: {} renders the title and the reload button, no table, no throw", async () => {
    backend({ weekly: {} });
    await mount(<WeeklyModelsCard />);
    await settle();
    expect(screen.getByTestId("wk-reload")).toBeTruthy();
    expect(screen.queryByTestId("wk-table")).toBeNull();
    expect(screen.queryByTestId("wk-answer")).toBeNull();
  });

  it("weekly models card: origins without their arrays do not throw either", async () => {
    backend({ weekly: { ...WEEKLY, origins: [{ origin: "2026-11-23", state: "MISSING", complete: false }] } });
    await mount(<WeeklyModelsCard />);
    await settle();
    expect(screen.getByTestId("wk-reload")).toBeTruthy();
    expect(screen.queryByTestId("wk-table")).toBeNull();
  });

  it("heavy work card: {} renders the title and the reload button, no jobs / waiting / memory blocks, no throw", async () => {
    backend({ heavy: {} });
    await mount(<HeavyWorkCard />);
    await settle();
    expect(screen.getByTestId("hv-reload")).toBeTruthy();
    expect(screen.queryByTestId("hv-no-jobs")).toBeNull();
    expect(screen.queryByTestId("hv-waiting")).toBeNull();
    expect(screen.queryByTestId("hv-ram")).toBeNull();
  });
});
