import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { DICT, I18nProvider } from "./i18n";
import Jobs from "./pages/Jobs";

// 1.4.16 (lot F): every job type of the backend (runner.JOB_TYPES) has a Vietnamese and an English label (never the raw `job.<TYPE>` key),
// and the job-list filter of the Jobs page offers all of them. Backend mocked (unit, fake fetch).
const wrap = (el: React.ReactNode) => <I18nProvider><MemoryRouter>{el}</MemoryRouter></I18nProvider>;
beforeEach(() => { localStorage.clear(); window.confirm = vi.fn(() => true); document.getElementById("df-remote-banner")?.remove(); });

// the list of backend/app/jobs/runner.py JOB_TYPES, written out on purpose: a new type there must be added here and get its labels
const JOB_TYPES = ["D1_SYNC", "D0_SYNC", "TRAIN_PUBLISH", "FORECAST_EXTEND", "EOD_FORECAST_SNAPSHOT", "ACTUAL_CLOSE",
  "FORECAST_REFRESH", "ACCURACY_REPORT", "CANDIDATE_TRAIN", "FORECAST_EXPORT", "SPIKE_LINES"];
const NEW_IN_FILTER = ["CANDIDATE_TRAIN", "SPIKE_LINES", "FORECAST_REFRESH", "FORECAST_EXPORT", "ACCURACY_REPORT"];

describe("1.4.16 job type labels", () => {
  it("every job type has a non-raw label in Vietnamese and in English", () => {
    for (const jt of JOB_TYPES) {
      const e = DICT[`job.${jt}`];
      expect(e, `job.${jt}`).toBeTruthy();
      for (const text of e) {
        expect(text.trim().length).toBeGreaterThan(0);
        expect(text).not.toBe(`job.${jt}`);
        expect(text).not.toBe(jt);
      }
    }
    expect(DICT["job.CANDIDATE_TRAIN"]).toEqual(["Học mô hình theo tuần (học tuần / học bù)", "Weekly model training (weekly / catch-up)"]);
  });

  it("the job-list filter of the Jobs page lists every job type with its label", async () => {
    globalThis.fetch = vi.fn(async (url: any) => {
      const u = String(url);
      const body = u.startsWith("/api/scheduler/status")
        ? { running: true, heartbeat: null, config: { d1_enabled: false, d0_enabled: false, train_enabled: false, d1_signal_poll_start: "03:00", d0_times: ["08:00"], train_time: "09:00" },
          flow_states: {} }
        : u.startsWith("/api/jobs") ? [] : { code: "TEST_UNAVAILABLE" };
      return new Response(JSON.stringify(body), { status: body && (body as any).code ? 503 : 200, headers: { "content-type": "application/json" } });
    }) as any;
    await act(async () => { render(wrap(<Jobs />)); });
    const select = (await waitFor(() => screen.getByLabelText("Loại job"))) as HTMLSelectElement;
    const options = [...select.querySelectorAll("option")].map((o) => ({ value: o.getAttribute("value"), text: o.textContent ?? "" }));
    for (const jt of JOB_TYPES) {
      const o = options.find((x) => x.value === jt);
      expect(o, jt).toBeTruthy();
      expect(o!.text).toBe(DICT[`job.${jt}`][0]);
    }
    for (const jt of NEW_IN_FILTER) expect(options.some((x) => x.value === jt)).toBe(true);
  });
});
