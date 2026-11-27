import { get } from "../api";
import { useI18n } from "../i18n";
import { Card, ErrorBox, Loading, fmtDate, fmtNum, useAsync } from "./ui";
import { Icon } from "./icons";

// 1.4.16 (lot I): card "Độ phủ cờ đơn đột biến" of the page "Job & Scheduler", next to the SPIKE_LINES run card: how well the stored
// spike flags cover the model's data window (GET /api/spike-coverage, READ ONLY: no button here writes or starts anything). The
// warnings (and what to do) are the server's own texts in both languages.

type Msg = { code?: string; vi?: string; en?: string };
interface Warning { code: string; severity: "critical" | "warning"; message: Msg; todo: { vi: string; en: string } }
interface Applicable {
  applicable: true; status: "OK" | "WARN"; today: string;
  window: { start: string; end: string; days: number };
  cache: { first: string | null; last: string | null; span_days: number; days_cached: number; series: number };
  flags: { first_day: string | null; last_day: string | null; days_with_flags: number; series: number; rows: number; age_days: number | null };
  marker: { present: boolean; computed_for?: string | null; first_day?: string | null; last_computed_for?: string | null };
  flags_state: { partial: boolean };
  coverage: { first_day: string | null; last_day: string | null; window_pct: number | null; expected_pct: number | null; cache_pct: number | null; sku_pct: number | null };
  thresholds: { stale_days: number; low_sku_fraction: number };
  warnings: Warning[];
}
interface NotApplicable { applicable: false; status: "NOT_APPLICABLE"; message: Msg; warnings: [] }
type Coverage = Applicable | NotApplicable;

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${fmtNum(v, 1)}%`);

export default function SpikeCoverageCard() {
  const { t, lang } = useI18n();
  const data = useAsync(() => get<Coverage>("/api/spike-coverage"), []);
  // an unexpected payload (no boolean `applicable`, or missing blocks / arrays) renders nothing instead of throwing
  const raw = data.data;
  const d = raw && raw.applicable === false ? raw
    : raw && raw.applicable === true && Array.isArray(raw.warnings) && raw.window && raw.cache && raw.flags && raw.marker && raw.flags_state && raw.coverage && raw.thresholds ? raw : null;
  const say = (m: Msg | null | undefined) => (m ? (lang === "vi" ? m.vi : m.en) ?? m.code : "");

  const rows = (a: Applicable): [string, string, string][] => [
    ["window", t("spkcov.row.window"), t("spkcov.window").replace("{a}", fmtDate(a.window.start)).replace("{b}", fmtDate(a.window.end)).replace("{n}", fmtNum(a.window.days))],
    ["cache", t("spkcov.row.cache"), a.cache.days_cached === 0 ? t("spkcov.cache_empty")
      : t("spkcov.cache").replace("{a}", fmtDate(a.cache.first)).replace("{b}", fmtDate(a.cache.last)).replace("{d}", fmtNum(a.cache.days_cached)).replace("{s}", fmtNum(a.cache.series))],
    ["flags", t("spkcov.row.flags"), a.flags.rows === 0 ? t("spkcov.flags_none")
      : t("spkcov.flags").replace("{a}", fmtDate(a.flags.first_day)).replace("{b}", fmtDate(a.flags.last_day)).replace("{d}", fmtNum(a.flags.days_with_flags)).replace("{s}", fmtNum(a.flags.series)).replace("{r}", fmtNum(a.flags.rows))],
    ["marker", t("spkcov.row.marker"), (!a.marker.present ? t("spkcov.marker_none")
      : t("spkcov.marker").replace("{c}", fmtDate(a.marker.computed_for)).replace("{f}", fmtDate(a.marker.first_day)).replace("{l}", fmtDate(a.marker.last_computed_for))) + (a.flags_state.partial ? ` · ${t("spkcov.partial_yes")}` : "")],
    ["range", t("spkcov.row.range"), t("spkcov.range").replace("{a}", fmtDate(a.coverage.first_day)).replace("{b}", fmtDate(a.coverage.last_day))],
    ["age", t("spkcov.row.age"), a.flags.age_days === null ? "—" : t("spkcov.age").replace("{n}", fmtNum(a.flags.age_days))],
    ["window-pct", t("spkcov.row.window_pct"), pct(a.coverage.window_pct)],
    ["expected-pct", t("spkcov.row.expected_pct"), pct(a.coverage.expected_pct)],
    ["cache-pct", t("spkcov.row.cache_pct"), pct(a.coverage.cache_pct)],
    ["sku-pct", t("spkcov.row.sku_pct"), pct(a.coverage.sku_pct)],
  ];

  return (
    <Card icon="chart" title={t("spkcov.title")} actions={<button onClick={() => void data.reload()} disabled={data.loading} data-testid="spkcov-reload"><Icon name="refresh" />{t("spkcov.refresh")}</button>}>
      <div className="stack">
        <p className="small muted" data-testid="spkcov-intro">{t("spkcov.intro")}</p>
        {data.error ? <ErrorBox error={data.error} /> : !d ? (data.loading ? <Loading /> : null) : !d.applicable ? (
          <div className="alert info small" data-testid="spkcov-na"><b>{t("spkcov.na_title")}</b> {say(d.message)}</div>
        ) : (
          <>
            {d.warnings.length === 0
              ? <div className="alert ok small" data-testid="spkcov-answer"><b>{t("spkcov.ok")}</b></div>
              : <div className="alert warn small" data-testid="spkcov-answer"><b>{t("spkcov.warn").replace("{n}", String(d.warnings.length))}</b></div>}
            {d.warnings.map((w) => (
              <div key={w.code} className={`alert ${w.severity === "critical" ? "bad" : "warn"} small`} data-testid={`spkcov-warning-${w.code}`} data-severity={w.severity}>
                <div title={w.code}><b>{t(`spkcov.sev.${w.severity}`)}</b></div>
                <div data-testid={`spkcov-warning-text-${w.code}`}>{say(w.message)}</div>
                <div data-testid={`spkcov-todo-${w.code}`}><b>{t("spkcov.todo")}</b>{lang === "vi" ? w.todo.vi : w.todo.en}</div>
              </div>
            ))}
            <h4>{t("spkcov.facts")}</h4>
            <div className="scroll">
              <table className="tbl small" data-testid="spkcov-table">
                <thead><tr><th>{t("spkcov.col.item")}</th><th>{t("spkcov.col.value")}</th></tr></thead>
                <tbody>
                  {rows(d).map(([k, label, value]) => (
                    <tr key={k} data-testid={`spkcov-row-${k}`}><td>{label}</td><td data-testid={`spkcov-value-${k}`}>{value}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="small muted" data-testid="spkcov-context">{t("spkcov.context").replace("{t}", fmtDate(d.today)).replace("{s}", String(d.thresholds.stale_days)).replace("{p}", fmtNum(d.thresholds.low_sku_fraction * 100, 1))}</p>
          </>
        )}
      </div>
    </Card>
  );
}
