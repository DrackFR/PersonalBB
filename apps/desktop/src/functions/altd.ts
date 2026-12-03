// ALTD (worker: altd.py; GET /api/altd/catalog, /api/altd/<sec>, …/kpi, …/qtd, …/trend, …/inflection; POST …/manual,
// …/mapping; docs/altd.md §7 and §9): a company's alternative data against what it reports, in five tabs. Overview:
// the datasets (status, first–last dates, latest y/y, sparkline), the reported KPIs, the next report, the quarter's
// nowcast against the consensus, the fiscal calendar and the entity mapping (editable as JSON), with notes and sources.
// Quarter-To-Date: the open quarter's progress, each metric's QTD y/y and its cumulative line against the consensus.
// KPI Correlation: a reported KPI against an alternative-data estimate (lines over a difference histogram), the fiscal
// table transposed (periods as columns grouped by fiscal year), the statistics and manual KPI / consensus values. Trend
// Analysis: the provider → metric check-box tree and a multi-line chart. Inflection: each metric's acceleration state
// and its smoothed y/y with the turning points. Every field is read defensively (the worker may leave any out).
// Pure logic in altd-core.ts (tests/altd.test.ts); styles in altd.css (design tokens only).
import "./altd.css";
import { createSeriesMarkers, HistogramSeries, LineSeries, type MouseEventParams, type SeriesMarker, type Time } from "lightweight-charts";
import { api, ApiError, post, qs } from "../api";
import { register, registry } from "../command";
import { cssVar, onThemeChange, seriesColors, tokens, withAlpha } from "../design/theme";
import { date, dateTime, t } from "../format";
import { pageTabs } from "../screen";
import { securityHeader } from "../shell/sechead";
import { load as loadPref, save as savePref, settings } from "../state";
import type { ExportData, StatusInfo, View } from "../types";
import { el, fill, loading, showError, sparkDir, sparkMarks, table, toast, type Col } from "../ui";
import { withBar } from "./actbar";
import { makeChart } from "./charts";
import { check, docDialog, field, input, select as ddSelect } from "./docdialog";
import {
  anySynthetic, daysBetween, defaultMetrics, diffTone, editableMapping, fetchYears, fiscalText, fmtBig, fmtNum, fmtPct, fmtPp, fmtValue,
  fmtX100, fqOf, fyOf, idOf, isoOf, isRate, KPI_RANGES, kpiStats, kpiTable, lagText, lagTitle, lastPoint, lbl, linePoints, mappingDraft,
  metricGaps, metricTree, notesOf, parseValue, periodLabel, periodText, quarterProgress, RANGE_QUARTERS, reportSource, rowFreq, ruleText,
  shortHistories, sparkScale, sparkValues, statCards, stateChip, statusChip, tabOf, TABS, toggleGroup, toggleMetric, TREND_RANGES,
  trendWindow, validateMapping, windowPeriods, withOpen,
  type CatProvider, type KpiRange, type KpiRow, type KpiTable, type Lang, type N, type StatCard, type Tone, type TreeGroup,
  type TreeItem, type TrendRange, type Unavail,
} from "./altd-core";

// ------------------------------------------------------------------ answers (docs/altd.md §7; every field optional)

interface Src { id?: string; label?: unknown; url?: string | null; fetched_at?: string | null; stale?: boolean }
interface Base { notes?: unknown; sources?: Src[] | null; fixture?: boolean; synthetic?: boolean; as_of?: string | null }
interface Dataset { metric: string; provider?: string; label?: unknown; status?: string; first?: string | null; last?: string | null; latest_yoy?: N; spark?: unknown; source?: string | null; note?: unknown }
interface KpiInfo { id: string; label?: unknown; kind?: string; unit?: string; latest?: { period?: unknown; value?: N; yoy?: N } | null }
interface FiscalP { label?: string | null; fy?: number | string | null; fq?: number | string | null; start?: string | null; end?: string | null; days?: number | null; report_date?: string | null; report_time?: string | null }
interface Overview extends Base {
  sec?: string; name?: string | null; country?: string | null; currency?: string | null; mapped?: boolean; custom_mapping?: boolean;
  fiscal?: { currency?: string | null; source?: string | null; rule?: unknown; periods?: FiscalP[] | null; open?: FiscalP | null; next?: FiscalP | null } | null;
  next_report?: { date?: string | null; confirmed?: boolean; source?: string | null; basis_days?: number | null } | null;
  kpis?: KpiInfo[] | null; datasets?: Dataset[] | null;
  headline?: { kpi?: unknown; metric?: unknown; period?: unknown; estimate_adj?: N; consensus?: N; reported_last?: N } | null;
  mapping?: Record<string, unknown> | null;
}
interface MetricOpt { id: string; label?: unknown; provider?: string; available?: boolean; reason?: unknown }
interface KpiAns extends Base {
  kpi?: unknown; metric?: unknown; adj?: boolean; periods?: KpiRow[] | null; open?: KpiRow | null;
  options?: { kpis?: KpiInfo[] | null; metrics?: MetricOpt[] | null } | null; consensus_source?: string | null;
}
interface QtdMetric { id: string; label?: unknown; provider?: string; qtd_yoy?: N; coverage?: N; through?: string | null; estimate_adj?: N; vs_consensus?: N; cumulative?: { dates?: string[] | null; yoy?: N[] | null } | null }
interface QtdAns extends Base {
  quarter?: { label?: string | null; fy?: number | string | null; fq?: number | string | null; start?: string | null; end?: string | null;
    elapsed_days?: number | null; total_days?: number | null; through?: string | null } | null;
  kpi?: unknown; consensus?: { value?: N; source?: string | null; as_of?: string | null } | null; metrics?: QtdMetric[] | null;
}
interface TrendSeries { metric: string; label?: unknown; provider?: string; brand?: unknown; unit?: string | null; kind?: string; dates?: string[] | null; values?: N[] | null; latest?: unknown }
interface TrendAns extends Base { period?: string; growth?: string; start?: string | null; end?: string | null; series?: TrendSeries[] | null; unavailable?: Unavail[] | null; breakouts?: unknown }
interface InflMetric {
  metric: string; label?: unknown; provider?: string; freq?: string | null; state?: string; yoy_now?: N; yoy_3?: N; yoy_6?: N;
  ref_3?: string | null; ref_6?: string | null; z?: N;
  last_inflection?: { date?: string | null; type?: string | null } | null; dates?: string[] | null; yoy?: N[] | null; smooth?: N[] | null;
  markers?: { date?: string | null; type?: string | null; value?: N }[] | null;
}
interface InflAns extends Base { period?: string; metrics?: InflMetric[] | null }
interface Catalog { providers?: CatProvider[] | null; kpis?: KpiInfo[] | null }

// ------------------------------------------------------------------ small helpers

const L = (): Lang => (settings.lang === "en" ? "en" : "pt");
const T = (x: unknown, fallback = "") => lbl(x, L(), fallback);
const enc = encodeURIComponent;
const base = (sec: string) => `/api/altd/${enc(sec)}`;
const today = () => new Date().toISOString().slice(0, 10);
const when = (x: string | null | undefined) => (!x ? "—" : x.length > 10 ? dateTime(x) : date(x));
/** The object rows of a list the worker sent (anything else dropped). */
const arr = <X>(x: X[] | null | undefined): X[] => (Array.isArray(x) ? x.filter((y) => y != null && typeof y === "object") : []);
const TAB_OV = 0, TAB_QTD = 1, TAB_KPI = 2, TAB_TREND = 3, TAB_INFL = 4;

const PROVIDERS: Record<string, [string, string]> = {
  sm: ["Vendas observadas (modelo)", "Observed sales (modeled)"], feeds: ["Painéis importados", "Imported panels"],
  store: ["Lojas", "Stores"], web: ["Web", "Web"], apps: ["Apps", "Apps"],
};
const provName = (id: string | null | undefined) => (id && PROVIDERS[id] ? t(...PROVIDERS[id]) : id || "—");
const METHODS: Record<string, [string, string]> = { none: ["sem ajuste", "none"], bias: ["viés", "bias"], ols: ["regressão (MQO)", "regression (OLS)"] };
const methodName = (m: string | null | undefined) => (m && METHODS[m] ? t(...METHODS[m]) : m || "—");
const HISTORY: Record<string, [string, string, string, string]> = {
  backfilled: ["histórico", "backfilled", "Histórico completo vindo da fonte.", "Full history from the source."],
  captured: ["capturado", "captured", "O histórico começa quando o PersonalBB passou a capturar esta série.", "History starts when PersonalBB began capturing this series."],
  on_demand: ["sob demanda", "on demand", "Buscado quando você abre a tela.", "Fetched when you open the screen."],
};

const ADJ_HELP: [string, string] = [
  "O ajuste corrige a estimativa bruta dos dados alternativos com o que ela errou antes, fora da amostra: o valor de cada trimestre usa só "
  + "trimestres já divulgados antes dele, nunca o próprio número reportado. Método automático: uma reta (reportado = a + b × bruta) sobre "
  + "todos os trimestres anteriores quando há pelo menos 8 pares, a inclinação é positiva e o R² ≥ 0,3; senão, o erro médio (viés) dos até "
  + "8 trimestres anteriores quando há pelo menos 4; senão, a estimativa bruta. O método de cada trimestre aparece na dica da tabela.",
  "The adjustment corrects the raw alternative-data estimate with what it got wrong before, out of sample: each quarter's value uses only "
  + "quarters reported before it, never its own reported number. Automatic method: a line (reported = a + b × raw) over every earlier "
  + "quarter when there are at least 8 pairs, the slope is positive and R² ≥ 0.3; otherwise the average miss (bias) of up to the last 8 "
  + "quarters when there are at least 4; otherwise the raw estimate. Each quarter's method shows in the table's tooltip.",
];

// One fetch per URL for a few minutes (eeg.ts): the page controls redraw from it. Not bound to v.signal: after each await
// the caller checks that its view and request are still current.
const memo = new Map<string, { at: number; ttl: number; p: Promise<unknown> }>();
function getJson<X>(path: string, ttl = 5 * 60_000): Promise<X> {
  const hit = memo.get(path);
  if (hit && Date.now() - hit.at < hit.ttl) return hit.p as Promise<X>;
  const p = api<X>(path, { timeoutMs: 120_000 });
  memo.set(path, { at: Date.now(), ttl, p });
  p.catch(() => { if (memo.get(path)?.p === p) memo.delete(path); });
  return p;
}
/** Drops every cached answer of one security (after a mapping or manual change, or ↻). */
function forget(sec: string) {
  const b = base(sec);
  for (const k of [...memo.keys()]) if (k === b || k.startsWith(`${b}/`) || k.startsWith(`${b}?`)) memo.delete(k);
}

// Preferences shared by every security, and the choices made per security.
type Growth = "yoy" | "level" | "index";
type TPeriod = "D" | "W" | "M";
type IPeriod = "W" | "M";
interface Prefs { range: KpiRange; cons: boolean; adj: boolean; trange: TrendRange; growth: Growth; period: TPeriod; breakout: "none" | "brand"; iperiod: IPeriod }
const PREFS = "pbb.altd.prefs", SEL = "pbb.altd.sel", CLOSED = "pbb.altd.closed";
const DEF: Prefs = { range: "5Y", cons: true, adj: true, trange: "3Y", growth: "yoy", period: "M", breakout: "none", iperiod: "M" };
const one = <X>(x: unknown, ok: readonly X[], d: X): X => (ok.includes(x as X) ? (x as X) : d);
function prefs(): Prefs {
  const p = loadPref<Partial<Prefs>>(PREFS, {});
  return {
    range: one(p.range, KPI_RANGES, DEF.range), cons: typeof p.cons === "boolean" ? p.cons : DEF.cons, adj: typeof p.adj === "boolean" ? p.adj : DEF.adj,
    trange: one(p.trange, TREND_RANGES, DEF.trange), growth: one(p.growth, ["yoy", "level", "index"] as const, DEF.growth),
    period: one(p.period, ["D", "W", "M"] as const, DEF.period), breakout: one(p.breakout, ["none", "brand"] as const, DEF.breakout),
    iperiod: one(p.iperiod, ["W", "M"] as const, DEF.iperiod),
  };
}
const setPref = (x: Partial<Prefs>) => savePref(PREFS, { ...prefs(), ...x });
interface Sel { kpi?: string; metric?: string; trend?: string[] }
const selOf = (sec: string): Sel => {
  const s = loadPref<Record<string, Sel>>(SEL, {})[sec];
  return s && typeof s === "object" ? s : {};
};
function setSel(sec: string, x: Partial<Sel>) {
  const all = loadPref<Record<string, Sel>>(SEL, {});
  all[sec] = { ...(all[sec] ?? {}), ...x };
  savePref(SEL, all);
}

/** A disposal scope inside the view: makeChart and onThemeChange registrations of one drawing, released when the page
 *  draws again (or the panel moves on), so redraws do not pile up charts. */
function scope(v: View): { v: View; dispose: () => void } {
  const fns: (() => void)[] = [];
  let done = false;
  const sv = Object.create(v) as View;
  sv.onDispose = (fn: () => void) => { if (done) fn(); else fns.push(fn); };
  const dispose = () => {
    if (done) return;
    done = true;
    for (const f of fns.splice(0).reverse()) { try { f(); } catch { /* already gone */ } }
  };
  v.onDispose(dispose);
  return { v: sv, dispose };
}
/** Each call releases the previous scope and opens a new one. */
function slot(v: View): () => View {
  let cur: { v: View; dispose: () => void } | null = null;
  return () => { cur?.dispose(); cur = scope(v); return cur.v; };
}

const skel = () => el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }));
function errBox(e: unknown, retry: () => void): HTMLElement {
  if ((e as { name?: string } | null)?.name === "AbortError") return el("div");
  const src = e instanceof ApiError && e.source ? e.source : "";
  return el("div", { class: "err", role: "alert" },
    el("strong", {}, src ? t(`Falha ao consultar ${src}`, `Request to ${src} failed`) : t("Erro", "Error")),
    el("div", {}, e instanceof Error ? e.message : String(e)),
    el("div", { class: "altd-retry" }, el("button", { type: "button", class: "btn sm primary", onclick: retry }, t("Tentar de novo", "Retry"))));
}
const errStatus = (e: unknown): StatusInfo => ({ source: e instanceof ApiError && e.source ? e.source : "ALTD", badge: "error", badgeText: t("erro", "error") });
/** The status line of an answer: its sources, as-of time and a fixture / stale / fresh badge. */
function statusOf(d: Base | null | undefined): StatusInfo {
  const srcs = arr(d?.sources);
  const names = [...new Set(srcs.map((s) => T(s.label, s.id ?? "")).filter(Boolean))];
  const badge: Partial<StatusInfo> = d?.fixture ? { badge: "fixture", badgeText: "FIXTURE" }
    : srcs.some((s) => s.stale === true) ? { badge: "stale", badgeText: t("desatualizado", "stale") } : { badge: "fresh", badgeText: t("atual", "fresh") };
  return { source: names.slice(0, 3).join(" · ") + (names.length > 3 ? ` +${names.length - 3}` : "") || "ALTD", ingested: d?.as_of ?? null, ...badge };
}

const fixtureBadge = (d: Base | null | undefined) => (d?.fixture
  ? el("span", { class: "badge fixture", title: t("Resposta de exemplo (fixture): não são dados reais.", "Example answer (fixture): not real data.") }, t("dados fixture", "fixture data"))
  : null);
const syntheticNote = (d: unknown) => (anySynthetic(d)
  ? el("div", { class: "note warn altd-syn", role: "note" }, t("Inclui dados SINTÉTICOS (feed DEMO): servem para experimentar a tela, não para decidir.",
                                                              "Includes SYNTHETIC data (DEMO feed): for trying the screen out, not for decisions."))
  : null);
function notesBlock(list: unknown): HTMLElement | null {
  const ns = notesOf(list, L());
  return ns.length ? el("ul", { class: "altd-notes" }, ns.map((n) => el("li", {}, n))) : null;
}
function sourcesBlock(list: Src[] | null | undefined): HTMLElement | null {
  const ss = arr(list);
  if (!ss.length) return null;
  return el("div", { class: "altd-srcs" }, el("span", { class: "cap" }, t("Fontes", "Sources")), ss.map((s) => {
    const name = T(s.label, s.id ?? "—");
    const url = typeof s.url === "string" && /^https?:\/\//i.test(s.url) ? s.url : null;
    return el("span", { class: "altd-src", title: s.fetched_at ? `${t("buscado em", "fetched")} ${when(s.fetched_at)}` : undefined },
      url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, name) : name,
      s.stale ? el("span", { class: "badge stale" }, t("desatualizado", "stale")) : null);
  }));
}
function footer(d: Base & { consensus_source?: string | null }): HTMLElement {
  return el("div", { class: "altd-foot" },
    d.consensus_source ? el("div", { class: "muted" }, `${t("Consenso", "Consensus")}: ${d.consensus_source}`) : null,
    notesBlock(d.notes), sourcesBlock(d.sources),
    d.as_of ? el("div", { class: "muted altd-asof" }, `${t("Dados de", "As of")} ${when(d.as_of)}`) : null);
}
const card = (title: string, right: Node | null, ...kids: (Node | null | false)[]) =>
  el("section", { class: "card altd-card" }, el("div", { class: "card-h" }, el("span", {}, title), right), ...kids);

const NS = "http://www.w3.org/2000/svg";
/** A dataset's sparkline: the app's marks (neutral line, red / green end) and a zero rule when it crosses zero. */
function spark(values: N[], w = 96, h = 24): SVGSVGElement {
  const svg = document.createElementNS(NS, "svg");
  for (const [k, x] of [["width", w], ["height", h], ["viewBox", `0 0 ${w} ${h}`], ["class", "spark altd-spark"], ["aria-hidden", "true"]] as const) svg.setAttribute(k, String(x));
  const { pts, zero } = sparkScale(values, w, h);
  if (zero != null) {
    const z = document.createElementNS(NS, "line");
    for (const [k, x] of [["x1", 0], ["x2", w], ["y1", zero], ["y2", zero], ["class", "altd-zero"]] as const) z.setAttribute(k, String(x));
    svg.append(z);
  }
  if (pts.length >= 2) sparkMarks(svg, pts, sparkDir(values));
  return svg;
}

type Pt = { time: Time; value: number } | { time: Time };
const pointsOf = (dates: unknown, values: unknown): Pt[] =>
  linePoints(dates, values).map((p) => (p.value == null ? { time: p.time as Time } : { time: p.time as Time, value: p.value }));
const hasValue = (ps: Pt[]) => ps.some((p) => "value" in p);

// ------------------------------------------------------------------ the screen

interface PageCtx {
  v: View; sec: string; short: string; ov: Overview;
  /** A page's status line and export, shown while that page is open. */
  report(tab: number, s: StatusInfo, exp: (() => ExportData) | null): void;
  /** Forget the cached answers and render the panel again on the same tab. */
  restart(): void;
  goKpi(id: string): void;
  goTrend(id: string): void;
  editMapping(): void;
  hooks: { kpi?: (id: string) => void; trend?: (id: string) => void };
}

register({
  name: "ALTD",
  title: ["Dados alternativos da empresa", "Company Alternative Data"],
  needsSecurity: true,
  tails: ["OV", "QTD", "KPI", "TREND", "INFL"],
  usage: "<TICKER> ALTD [OV|QTD|KPI|TREND|INFL]",
  examples: ["WING.US ALTD", "SBUX.US ALTD TREND", "WMT.US ALTD KPI", "MGLU3 ALTD"],
  help: [
    "Dados alternativos de uma empresa comparados com os KPIs que ela reporta. Visão geral: os conjuntos de dados (status, período "
    + "coberto, último a/a e minigráfico), os KPIs reportados, a próxima divulgação, a estimativa do trimestre contra o consenso, o "
    + "calendário fiscal e o mapeamento da empresa (editável em JSON), com notas e fontes. Trimestre até agora: o progresso do trimestre "
    + "aberto e o a/a acumulado de cada métrica contra o consenso. Correlação de KPI: um KPI reportado (receita, vendas comparáveis…) "
    + "contra a estimativa de uma fonte alternativa, em linhas sobre um histograma da diferença, a tabela fiscal com os trimestres em "
    + "colunas, as estatísticas (correlação, R², erro médio, acerto de direção e contra o consenso) e valores manuais de KPI ou consenso. "
    + "O ajuste da estimativa corrige o viés fora da amostra: cada trimestre usa só os anteriores. Análise de tendência: a árvore fonte → "
    + "métrica (as indisponíveis ficam desativadas com o motivo), crescimento a/a, nível ou índice, diário, semanal ou mensal, por marca. "
    + "Inflexão: aceleração ou desaceleração de cada métrica e os picos e vales do a/a suavizado. Fontes: contagem de lojas (All the "
    + "Places), painéis de gasto por categoria, páginas vistas da Wikipedia, Google Trends, ranking Tranco, lojas de apps e painéis "
    + "importados; KPIs da SEC (8-K e XBRL) e da CVM; consenso guardado dia a dia (ponto no tempo). OV, QTD, KPI, TREND e INFL abrem a aba.",
    "A company's alternative data set against the KPIs it reports. Overview: the datasets (status, dates covered, latest y/y and a "
    + "sparkline), the reported KPIs, the next report, the quarter's nowcast against the consensus, the fiscal calendar and the company's "
    + "mapping (editable as JSON), with notes and sources. Quarter-To-Date: the open quarter's progress and each metric's cumulative y/y "
    + "against the consensus. KPI Correlation: a reported KPI (revenue, comparable sales…) against an alternative-data estimate, as lines "
    + "over a histogram of the difference, the fiscal table with quarters as columns, the statistics (correlation, R², mean error, "
    + "direction and beat-the-consensus hit rates) and manual KPI or consensus values. Estimate Adjustment removes the estimate's bias out "
    + "of sample: each quarter uses only the ones before it. Trend Analysis: the provider → metric tree (unavailable metrics disabled with "
    + "the reason), y/y growth, level or index, daily, weekly or monthly, by brand. Inflection: each metric's acceleration or deceleration "
    + "and the turning points of its smoothed y/y. Sources: store counts (All the Places), category spend panels, Wikipedia pageviews, "
    + "Google Trends, the Tranco rank, app stores and imported panel feeds; KPIs from the SEC (8-K and XBRL) and CVM; consensus kept day "
    + "by day (point in time). OV, QTD, KPI, TREND and INFL open a tab.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const short = sec.replace(/[.](US|YF)$/, "");
    const start = tabOf(v.ctx.tails);
    loading(v, "ALTD");
    let ov: Overview;
    try {
      ov = await getJson<Overview>(base(sec));
    } catch (e) { showError(v, e); return; }
    if (v.signal.aborted) return;
    if (!ov || typeof ov !== "object") ov = {};

    let pages: ReturnType<typeof pageTabs> | null = null;
    const stat: (StatusInfo | undefined)[] = [];
    const exps: ((() => ExportData) | null)[] = [];
    const c: PageCtx = {
      v, sec, short, ov, hooks: {},
      report: (tab, s, exp) => {
        stat[tab] = s;
        exps[tab] = exp;
        if (!pages || pages.current() === tab) v.status(s);  // no pages yet: the page being built is the one shown
      },
      restart: () => { forget(sec); v.retail([TABS[pages?.current() ?? TAB_OV]]); },
      goKpi: (id) => { setSel(sec, { kpi: id }); c.hooks.kpi?.(id); pages?.show(TAB_KPI); },
      goTrend: (id) => {
        const cur = selOf(sec).trend;
        const list = Array.isArray(cur) ? cur : defaultMetrics(arr(ov.datasets));
        setSel(sec, { trend: list.includes(id) ? list : [id, ...list] });
        c.hooks.trend?.(id);
        pages?.show(TAB_TREND);
      },
      editMapping: () => editMapping(c),
    };

    // ---- toolbar: the crimson bar (96 Actions, 97 Export, 98 Settings) over the company line
    const mapChip = ov.mapped === false ? el("span", { class: "badge warn" }, t("sem mapeamento", "unmapped"))
      : ov.custom_mapping ? el("span", { class: "badge manual", title: t("Você editou o mapeamento desta empresa.", "You edited this company's mapping.") }, t("mapeamento seu", "custom mapping"))
      : null;
    const refBtn = el("button", { type: "button", class: "btn sm ghost", title: t("Buscar tudo de novo", "Fetch everything again"), onclick: () => c.restart() }, "↻");
    const fns: [string, string][] = [["DESC", t("Descrição", "Description")], ["EE", t("Resultados e estimativas", "Earnings & estimates")],
      ["SKPI", t("KPIs da empresa", "Company KPIs")], ["ERN", t("Divulgações de resultado", "Earnings releases")], ["ATTN", t("Atenção na Wikipedia", "Wikipedia attention")]];
    const cmds: [string, string][] = registry.has("SMF") ? [["SMF", t("Painéis de dados importados", "Imported panel data")]] : [];
    fill(v.tool, withBar(v, { sec, title: t("Dados alternativos", "Alternative Data"), refresh: () => c.restart(), fns, cmds,
      settings: () => [{ label: t("Editar mapeamento…", "Edit mapping…"), run: () => c.editMapping() }] },
      el("div", { class: "toolbar altd-tool" },
        el("span", { class: "altd-co" }, ov.name || short),
        ov.country ? el("span", { class: "cap" }, ov.country) : null, ov.currency ? el("span", { class: "cap" }, ov.currency) : null,
        mapChip, fixtureBadge(ov), el("span", { class: "tb-spacer" }),
        el("button", { type: "button", class: "btn sm", onclick: () => c.editMapping() }, t("Editar mapeamento", "Edit mapping")), refBtn)));
    securityHeader(v, { sec });

    // ---- pages (each built the first time it opens; the open one is kept in pbb.tab.altd)
    const banner = ov.mapped === false
      ? el("div", { class: "note warn altd-banner" }, t("Esta empresa ainda não tem mapeamento de dados alternativos: só as fontes que não dependem dele aparecem. Use “Editar mapeamento” para ligar lojas, painéis, sites e apps.",
                                                       "This company has no alternative-data mapping yet: only the sources that do not need one show. Use “Edit mapping” to connect stores, panels, sites and apps."))
      : null;
    pages = pageTabs(v, [
      { label: t("Visão geral", "Overview"), build: () => overviewPage(c) },
      { label: t("Trimestre até agora", "Quarter-To-Date"), build: () => qtdPage(c) },
      { label: t("Correlação de KPI", "KPI Correlation"), build: () => kpiPage(c) },
      { label: t("Análise de tendência", "Trend Analysis"), build: () => trendPage(c) },
      { label: t("Inflexão", "Inflection"), build: () => inflPage(c) },
    ], { key: "altd", start: start ?? undefined, strip: banner });
    const pg = pages;
    // a page switch (tab click, number key, PgUp / PgDn) shows that page's status: pageTabs toggles the pages' `hidden`
    let shown = pg.current();
    const mo = new MutationObserver(() => {
      const i = pg.current();
      if (i === shown) return;
      shown = i;
      const s = stat[i];
      if (s) v.status(s);
    });
    mo.observe(pg.el.querySelector(".scr-pages-host") ?? pg.el, { subtree: true, attributes: true, attributeFilter: ["hidden"] });
    v.onDispose(() => mo.disconnect());
    fill(v.body, pg.el);

    v.subtitle(`${ov.name || short} · ${t("dados alternativos", "alternative data")}`);
    v.setExport(() => {
      const f = exps[pg.current()] ?? exps[TAB_OV];
      return f ? f() : { name: `altd_${short}`, header: [], rows: [] };
    });
  },
});

// ------------------------------------------------------------------ Overview

function overviewPage(c: PageCtx): HTMLElement {
  const { ov } = c;
  const lang = L();
  const ds = arr(ov.datasets).filter((d) => typeof d.metric === "string" && d.metric);
  const kpis = arr(ov.kpis).filter((k) => typeof k.id === "string" && k.id);

  const tiles = el("div", { class: "kpis altd-tiles" }, nextReportTile(ov), quarterTile(ov), headlineTile(ov, kpis, ds), mappingTile(c, ds));
  const dsBox = ds.length
    ? el("div", { class: "altd-dsgrid" }, ds.map((d) => dsCard(d, d.status === "no_mapping" ? null : () => c.goTrend(d.metric))))
    : el("div", { class: "empty" }, t("Nenhum conjunto de dados para esta empresa. Use “Editar mapeamento” para ligar fontes.",
                                      "No dataset for this company yet. Use “Edit mapping” to connect sources."));

  interface KRow { altdKpi: string; altdPer: string; altdVal: N; altdYoy: N; id: string; unit: string }
  const krows: KRow[] = kpis.map((k) => ({
    altdKpi: T(k.label, k.id), altdPer: periodText(k.latest?.period, lang, date), altdVal: k.latest?.value ?? null, altdYoy: k.latest?.yoy ?? null, id: k.id, unit: k.unit ?? "",
  }));
  const kcols: Col<KRow>[] = [
    { key: "altdKpi", label: "KPI" },
    { key: "altdPer", label: t("Último período", "Latest period") },
    { key: "altdVal", label: t("Valor", "Value"), num: true, fmt: (x, r) => fmtValue(x, r.unit, lang) },
    { key: "altdYoy", label: t("a/a", "y/y"), num: true, fmt: (x) => fmtPct(x, 1, lang, true), cls: (x) => diffTone(x) },
  ];
  const kBox = krows.length
    ? table(krows, kcols, { kit: false, onRow: (r) => c.goKpi(r.id) })
    : el("div", { class: "empty" }, t("Nenhum KPI reportado encontrado.", "No reported KPI found."));

  c.report(TAB_OV, statusOf(ov), () => ({
    name: `altd_${c.short}_datasets`,
    header: [t("Métrica", "Metric"), t("Fonte", "Provider"), t("Nome", "Name"), "Status", t("Primeiro", "First"), t("Último", "Last"), t("a/a", "y/y"), t("Origem", "Source")],
    rows: ds.map((d) => [d.metric, d.provider ?? "", T(d.label, d.metric), d.status ?? "", d.first ?? "", d.last ?? "", d.latest_yoy ?? null, d.source ?? ""]),
  }));

  return el("div", { class: "altd-page" },
    syntheticNote(ov),
    tiles,
    card(t("Conjuntos de dados", "Datasets"), el("span", {}, t("clique para ver a tendência", "click for the trend")), dsBox),
    el("div", { class: "altd-two" },
      card(t("KPIs reportados", "Reported KPIs"), el("span", {}, t("clique para a correlação", "click for the correlation")), kBox),
      card(t("Calendário fiscal", "Fiscal calendar"), null, fiscalBlock(ov, lang))),
    card(t("Mapeamento da entidade", "Entity mapping"),
      el("span", { class: "altd-maph" },
        el("span", { class: `badge ${ov.custom_mapping ? "manual" : ""}`.trim() }, ov.mapped === false ? t("sem mapeamento", "unmapped") : ov.custom_mapping ? t("seu", "custom") : t("padrão", "curated")),
        el("button", { type: "button", class: "btn sm", onclick: () => c.editMapping() }, t("Editar mapeamento", "Edit mapping"))),
      mappingBlock(ov.mapping, lang)),
    footer(ov));
}

function tile(label: string, value: string, foot: (Node | string | null)[], title?: string, cls = ""): HTMLElement {
  return el("div", { class: `kpi altd-tile ${cls}`.trim(), title },
    el("div", { class: "kpi-l" }, label), el("div", { class: "kpi-v" }, value), el("div", { class: "kpi-f" }, ...foot));
}

function nextReportTile(ov: Overview): HTMLElement {
  const nr = ov.next_report && typeof ov.next_report === "object" ? ov.next_report : null;
  const d = nr?.date ?? null;
  const days = d ? daysBetween(today(), d) : null;
  const src = reportSource(nr?.source, nr?.basis_days, L());
  return tile(t("Próxima divulgação", "Next report"), d ? date(d) : "—", [
    nr && d ? el("span", { class: `badge ${nr.confirmed ? "ok" : "warn"}` }, nr.confirmed ? t("confirmada", "confirmed") : t("estimada", "estimated")) : null,
    days == null ? (nr ? null : t("sem data", "no date")) : ` ${days >= 0 ? t(`em ${days} dias`, `in ${days} days`) : t(`há ${-days} dias`, `${-days} days ago`)}`,
    src.text ? ` · ${src.text}` : null,
  ], src.title || undefined);
}

function quarterTile(ov: Overview): HTMLElement {
  const o = ov.fiscal?.open ?? null;
  if (!o) return tile(t("Trimestre aberto", "Open quarter"), "—", [t("calendário fiscal indisponível", "fiscal calendar unavailable")]);
  const qp = quarterProgress(o, today());
  return tile(t("Trimestre aberto", "Open quarter"), fiscalText(o, L()), [
    `${date(o.start)} – ${date(o.end)}`,
    qp.elapsed != null && qp.total != null ? ` · ${t(`dia ${qp.elapsed} de ${qp.total}`, `day ${qp.elapsed} of ${qp.total}`)}` : null,
  ]);
}

function headlineTile(ov: Overview, kpis: KpiInfo[], ds: Dataset[]): HTMLElement {
  const lang = L();
  const h = ov.headline && typeof ov.headline === "object" ? ov.headline : null;
  if (!h) return tile(t("Estimativa do trimestre", "Quarter nowcast"), "—", [t("sem estimativa para o trimestre", "no nowcast for the quarter")]);
  const kId = idOf(h.kpi), mId = idOf(h.metric);
  const kName = labelOf(h.kpi) || T(kpis.find((k) => k.id === kId)?.label, kId || "KPI");
  const mName = labelOf(h.metric) || T(ds.find((d) => d.metric === mId)?.label, mId);
  const est = h.estimate_adj ?? null, cons = h.consensus ?? null;
  const consText = cons == null ? "—" : isRate(cons) ? fmtPct(cons, 1, lang, true) : fmtBig(cons, 2, lang);
  const vs = est != null && cons != null && isRate(cons) ? est - cons : null;
  return tile(`${t("Estimativa", "Nowcast")} · ${kName}${h.period ? ` ${periodText(h.period, lang, date)}` : ""}`, fmtPct(est, 1, lang, true), [
    `${t("consenso", "consensus")} ${consText}`,
    vs != null ? el("span", { class: diffTone(vs) }, ` (${fmtPp(vs, 1, lang)})`) : null,
    ` · ${t("último reportado", "last reported")} ${fmtPct(h.reported_last, 1, lang, true)}`,
  ], `${t("Estimativa ajustada de", "Adjusted estimate from")} ${mName || "—"}`);
}
const labelOf = (x: unknown) => (x && typeof x === "object" && "label" in x ? T((x as { label?: unknown }).label) : "");

function mappingTile(c: PageCtx, ds: Dataset[]): HTMLElement {
  const n = ds.filter((d) => d.status === "ok" || d.status === "stale" || d.status === "capturing").length;
  const state = c.ov.mapped === false ? t("sem mapeamento", "unmapped") : c.ov.custom_mapping ? t("mapeamento seu", "custom mapping") : t("mapeamento padrão", "curated mapping");
  return tile(t("Cobertura", "Coverage"), `${n}/${ds.length}`, [
    `${t("conjuntos com dados", "datasets with data")} · ${state} `,
    el("button", { type: "button", class: "altd-link", onclick: () => c.editMapping() }, t("editar", "edit")),
  ]);
}

function dsCard(d: Dataset, open: (() => void) | null): HTMLElement {
  const lang = L();
  const chip = statusChip(d.status);
  const y = d.latest_yoy ?? null;
  const note = T(d.note);
  return el("div", {
    class: `tile altd-ds${open ? "" : " off"}`, role: open ? "button" : undefined, tabindex: open ? "0" : undefined,
    title: open ? t("Abrir na Análise de tendência", "Open in Trend Analysis") : note || undefined,
    onclick: open ?? undefined,
    onkeydown: open ? (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } } : undefined,
  },
    el("div", { class: "t" }, el("span", { class: "altd-ds-n" }, T(d.label, d.metric)), el("span", { class: `badge ${chip.cls}`.trim() }, t(...chip.label))),
    el("div", { class: "altd-ds-p" }, provName(d.provider), d.source ? ` · ${d.source}` : ""),
    el("div", { class: "altd-ds-v" }, el("span", { class: `v ${diffTone(y)}`.trim() }, fmtPct(y, 1, lang, true)), el("span", { class: "cap" }, t("a/a", "y/y")),
      spark(sparkValues(d.spark))),
    el("div", { class: "m" }, d.first || d.last ? `${date(d.first)} – ${date(d.last)}` : t("sem dados ainda", "no data yet")),
    note ? el("div", { class: "altd-ds-note" }, note) : null);
}

function fiscalBlock(ov: Overview, lang: Lang): HTMLElement {
  const f = ov.fiscal && typeof ov.fiscal === "object" ? ov.fiscal : null;
  if (!f) return el("div", { class: "empty" }, t("Calendário fiscal indisponível.", "Fiscal calendar unavailable."));
  const per = (p: FiscalP | null | undefined) => (p ? `${fiscalText(p, lang)} · ${date(p.start)} – ${date(p.end)}` : "—");
  // reported: the period's own flag (fiscal_periods), else a report date already past
  const done = arr(f.periods).filter((p) => (p as { reported?: unknown }).reported === true || (!!p.report_date && p.report_date <= today()))
    .sort((a, b) => String(a.end ?? "").localeCompare(String(b.end ?? "")));
  const last = done[done.length - 1] ?? null;
  const kv: [string, string][] = [
    [t("Regra", "Rule"), ruleText(f.rule, lang)],
    [t("Trimestre aberto", "Open quarter"), per(f.open)],
    [t("Próximo", "Next"), per(f.next)],
    [t("Último divulgado", "Last reported"), last ? `${fiscalText(last, lang)}${last.report_date ? ` · ${t("em", "on")} ${date(last.report_date)}` : ""}` : "—"],
    [t("Moeda", "Currency"), f.currency || ov.currency || "—"],
    [t("Fonte", "Source"), f.source || "—"],
  ];
  return el("dl", { class: "kv altd-kv" }, kv.flatMap(([k, x]) => [el("dt", {}, k), el("dd", {}, x)]));
}

/** The mapping in words: one line per key the entity shape knows, the rest as short JSON. */
function mappingBlock(m: unknown, lang: Lang): HTMLElement {
  const map = editableMapping(m);
  const keys = Object.keys(map);
  if (!keys.length) return el("div", { class: "empty" }, t("Sem mapeamento.", "No mapping."));
  const strs = (x: unknown) => (Array.isArray(x) ? x.filter((y) => typeof y === "string" || typeof y === "number").map(String) : []);
  const objs = (x: unknown) => (Array.isArray(x) ? x.filter((y): y is Record<string, unknown> => !!y && typeof y === "object" && !Array.isArray(y)) : []);
  const text = (x: unknown) => (typeof x === "string" || typeof x === "number" ? String(x) : "");
  const LABELS: Record<string, [string, string]> = {
    name: ["Nome", "Name"], country: ["País", "Country"], currency: ["Moeda", "Currency"], sector: ["Setor", "Sector"], cik: ["CIK", "CIK"],
    fiscal: ["Calendário fiscal", "Fiscal calendar"], kpis: ["KPIs", "KPIs"], spend: ["Painéis de gasto", "Spend panels"],
    atp: ["Redes de lojas", "Store chains"], domains: ["Domínios", "Domains"], wiki: ["Wikipedia", "Wikipedia"], trends: ["Termos de busca", "Search terms"],
    apps: ["Apps", "Apps"], brands: ["Marcas", "Brands"], notes: ["Notas", "Notes"],
  };
  const show = (k: string, x: unknown): string => {
    switch (k) {
      case "fiscal": return ruleText(x, lang);
      case "kpis": case "spend": case "domains": return strs(x).join(", ");
      case "atp": return objs(x).map((a) => `${text(a.spider)}${a.country ? ` (${text(a.country)})` : ""}`).join(", ");
      case "wiki": return x && typeof x === "object" ? Object.entries(x as Record<string, unknown>).map(([l, a]) => `${l}: ${text(a)}`).join(" · ") : "";
      case "trends": return objs(x).map((a) => `${text(a.term)}${a.geo ? ` (${text(a.geo)})` : ""}`).join(", ");
      case "apps": {
        const a = x && typeof x === "object" ? (x as Record<string, unknown>) : {};
        return [strs(a.ios).length ? `iOS ${strs(a.ios).join(", ")}` : "", strs(a.android).length ? `Android ${strs(a.android).join(", ")}` : "",
                strs(a.cc).length ? `${t("países", "countries")} ${strs(a.cc).join(", ")}` : ""].filter(Boolean).join(" · ");
      }
      case "brands": return objs(x).map((b) => lbl(b.label, lang, text(b.id))).join(", ");
      case "notes": return notesOf(x, lang).join(" · ");
      default: {
        if (typeof x === "string" || typeof x === "number" || typeof x === "boolean") return String(x);
        const s = JSON.stringify(x) ?? "";
        return s.length > 140 ? `${s.slice(0, 139)}…` : s;
      }
    }
  };
  const order = [...Object.keys(LABELS).filter((k) => keys.includes(k)), ...keys.filter((k) => !(k in LABELS))];
  return el("dl", { class: "kv altd-kv" }, order.flatMap((k) => [el("dt", {}, LABELS[k] ? t(...LABELS[k]) : k), el("dd", {}, show(k, map[k]) || "—")]));
}

function editMapping(c: PageCtx) {
  const lang = L();
  const ta = el("textarea", { class: "field altd-json", spellcheck: "false", rows: "18", "aria-label": t("Mapeamento em JSON", "Mapping as JSON") });
  // an unmapped company (the overview's stub has only country and currency) starts from the entity template
  const draft = mappingDraft(c.ov);
  ta.value = JSON.stringify(draft.mapping, null, 2);
  const first = ta.value;
  const untouched = () => draft.template && ta.value === first;  // the template is not a mapping to save
  const msg = el("div", { class: "altd-jmsg", role: "status" });
  let saveBtn: HTMLButtonElement | null = null;
  const validate = () => {
    const r = validateMapping(ta.value, lang);
    fill(msg,
      ...(r.ok ? [el("div", { class: untouched() ? "muted" : "up" }, untouched() ? t("Modelo: preencha as listas das fontes que se aplicam.", "Template: fill in the lists of the sources that apply.")
        : r.mapping == null ? t("Vazio: volta ao mapeamento padrão.", "Empty: back to the curated mapping.") : t("JSON válido.", "Valid JSON."))]
        : r.errors.map((x) => el("div", { class: "down" }, x))),
      ...r.warnings.map((x) => el("div", { class: "muted" }, x)));
    if (saveBtn) saveBtn.disabled = !r.ok || untouched();
    return r;
  };
  ta.addEventListener("input", validate);
  const send = async (mapping: Record<string, unknown> | null, done: string) => {
    await post(`${base(c.sec)}/mapping`, { mapping });
    toast(done);
    c.restart();
  };
  const dlg = docDialog(c.v, `${t("Editar mapeamento", "Edit mapping")} · ${c.short}`, [
    el("div", { class: "dd-note" }, t(
      "O mapeamento liga a empresa às fontes: painéis de gasto (spend), redes de lojas (atp), domínios, artigos da Wikipedia (wiki), termos "
      + "de busca (trends), apps e marcas (brands, com as mesmas chaves). Salvar grava a sua versão por cima da padrão; vazio ou null volta à padrão.",
      "The mapping ties the company to the sources: spend panels (spend), store chains (atp), domains, Wikipedia articles (wiki), search "
      + "terms (trends), apps and brands (brands, with the same keys). Save stores your version over the curated one; empty or null goes back to it.")),
    // altd._build_category: any "spend" list is the user's choice ([] = none), no key = spend.for_ticker
    el("div", { class: "dd-note" }, t(
      "Painéis de categoria: sem a chave \"spend\" eles seguem automáticos (os da categoria do ticker); uma lista em \"spend\" os substitui e [] os desliga.",
      "Category panels: without a \"spend\" key they stay automatic (the ticker's category panels); a \"spend\" list replaces them and [] turns them off.")),
    ta, msg,
  ], [
    { label: t("Cancelar", "Cancel"), run: () => {} },
    ...(c.ov.custom_mapping ? [{ label: t("Voltar ao padrão", "Reset to curated"), run: () => send(null, t("Mapeamento padrão restaurado", "Curated mapping restored")) }] : []),
    { label: t("Salvar", "Save"), primary: true, run: async () => {
      const r = validate();
      if (!r.ok) { dlg.error(r.errors[0] ?? ""); return false; }
      if (untouched()) return false;
      await send(r.mapping, t("Mapeamento salvo", "Mapping saved"));
    } },
  ]);
  dlg.body.closest(".bb-modal")?.classList.add("altd-modal");
  saveBtn = dlg.body.parentElement?.querySelector<HTMLButtonElement>(".bb-modal-btn.primary") ?? null;
  validate();
}

// ------------------------------------------------------------------ Quarter-To-Date

function qtdPage(c: PageCtx): HTMLElement {
  const { v, sec } = c;
  const root = el("div", { class: "altd-page" }, skel());
  const next = slot(v);
  let seq = 0;
  const load = async () => {
    const my = ++seq;
    next();
    fill(root, skel());
    let d: QtdAns;
    try {
      d = await getJson<QtdAns>(`${base(sec)}/qtd?${qs({ metric: selOf(sec).metric || undefined })}`);
    } catch (e) {
      if (my === seq && !v.signal.aborted) { fill(root, errBox(e, () => void load())); c.report(TAB_QTD, errStatus(e), null); }
      return;
    }
    if (my !== seq || v.signal.aborted) return;
    draw(d && typeof d === "object" ? d : {});
  };
  const draw = (d: QtdAns) => {
    const sv = next();
    const lang = L();
    const q = d.quarter && typeof d.quarter === "object" ? d.quarter : null;
    const qp = quarterProgress(q, today());
    const ms = arr(d.metrics).filter((m) => typeof m.id === "string");
    const cons = d.consensus && typeof d.consensus === "object" ? d.consensus : null;
    const consV = cons?.value ?? null;
    const kName = labelOf(d.kpi) || T(arr(c.ov.kpis).find((k) => k.id === idOf(d.kpi))?.label, idOf(d.kpi) || "KPI");
    const consText = consV == null ? "—" : isRate(consV) ? fmtPct(consV, 1, lang, true) : fmtBig(consV, 2, lang);

    const elapsed = el("div", { class: "altd-prog-el" });
    const thru = el("div", { class: "altd-prog-th", title: q?.through ? `${t("dados até", "data through")} ${date(q.through)}` : undefined });
    if (qp.share != null) elapsed.style.width = `${(qp.share * 100).toFixed(1)}%`;
    if (qp.through != null) thru.style.left = `calc(${(qp.through * 100).toFixed(1)}% - 1px)`; else thru.hidden = true;
    const head = el("div", { class: "kpis altd-tiles" },
      tile(t("Trimestre", "Quarter"), q ? fiscalText(q, lang) : "—", [q ? `${date(q.start)} – ${date(q.end)}` : t("sem trimestre aberto", "no open quarter")]),
      el("div", { class: "kpi altd-tile altd-qprog" },
        el("div", { class: "kpi-l" }, t("Progresso", "Progress")),
        el("div", { class: "kpi-v" }, qp.share == null ? "—" : fmtPct(qp.share, 0, lang)),
        el("div", { class: "altd-progress", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(qp.total ?? 0), "aria-valuenow": String(qp.elapsed ?? 0) }, elapsed, thru),
        el("div", { class: "kpi-f" }, qp.elapsed != null && qp.total != null ? t(`dia ${qp.elapsed} de ${qp.total}`, `day ${qp.elapsed} of ${qp.total}`) : "—",
          q?.through ? ` · ${t("dados até", "data through")} ${date(q.through)}` : "")),
      tile(`${t("Consenso", "Consensus")} · ${kName}`, consText, [cons?.source ? `${cons.source}` : t("sem consenso", "no consensus"), cons?.as_of ? ` · ${when(cons.as_of)}` : null]));

    interface QRow { altdQm: string; altdQp: string; altdQy: N; altdQc: N; altdQt: string | null; altdQe: N; altdQv: N }
    const rows: QRow[] = ms.map((m) => ({ altdQm: T(m.label, m.id), altdQp: provName(m.provider), altdQy: m.qtd_yoy ?? null, altdQc: m.coverage ?? null,
      altdQt: m.through ?? null, altdQe: m.estimate_adj ?? null, altdQv: m.vs_consensus ?? null }));
    const cols: Col<QRow>[] = [
      { key: "altdQm", label: t("Métrica", "Metric") },
      { key: "altdQp", label: t("Fonte", "Provider") },
      { key: "altdQy", label: t("a/a no trimestre", "QTD y/y"), num: true, fmt: (x) => fmtPct(x, 1, lang, true), cls: (x) => diffTone(x) },
      { key: "altdQc", label: t("Cobertura", "Coverage"), num: true, fmt: (x) => fmtPct(x, 0, lang), headTitle: t("Parte dos dias do trimestre com dados", "Share of the quarter's days with data") },
      { key: "altdQt", label: t("Dados até", "Through"), fmt: (x) => (x ? date(x) : "—") },
      { key: "altdQe", label: t("Estimativa ajustada", "Bias-adj. estimate"), num: true, fmt: (x) => fmtPct(x, 1, lang, true),
        headTitle: t("O a/a do trimestre corrigido pelo viés dos trimestres anteriores (fora da amostra)", "The quarter's y/y corrected by the bias of earlier quarters (out of sample)") },
      { key: "altdQv", label: t("vs consenso", "vs consensus"), num: true, fmt: (x) => fmtPp(x, 1, lang), cls: (x) => diffTone(x) },
    ];
    const lines = ms.filter((m) => hasValue(pointsOf(m.cumulative?.dates, m.cumulative?.yoy)));
    const plot = el("div", { class: "altd-plot" }), legend = el("div", { class: "altd-legend" });
    const box = lines.length ? el("div", { class: "altd-chart altd-chart-sm" }, plot, legend) : null;
    fill(root,
      el("div", { class: "altd-sub" }, el("b", {}, t("Trimestre até agora", "Quarter-To-Date")), fixtureBadge(d)),
      syntheticNote(d), head,
      rows.length ? card(t("Métricas no trimestre", "Metrics this quarter"), null, table(rows, cols, { kit: false }))
        : el("div", { class: "empty" }, t("Nenhuma métrica com dados neste trimestre.", "No metric with data in this quarter.")),
      box ? card(t("a/a acumulado desde o início do trimestre", "Cumulative y/y since the quarter began"), null, box) : null,
      footer(d));
    if (box) requestAnimationFrame(() => { if (box.isConnected) drawQtd(sv, plot, legend, lines, consV); });
    c.report(TAB_QTD, statusOf(d), () => ({
      name: `altd_${c.short}_qtd`,
      header: cols.map((x) => x.label),
      rows: rows.map((r) => [r.altdQm, r.altdQp, r.altdQy, r.altdQc, r.altdQt, r.altdQe, r.altdQv]),
    }));
  };
  void load();
  return root;
}

function drawQtd(v: View, plot: HTMLElement, legend: HTMLElement, ms: QtdMetric[], cons: N) {
  const lang = L();
  const chart = makeChart(v, plot);
  chart.applyOptions({ rightPriceScale: { minimumWidth: 64 }, localization: { priceFormatter: (x: number) => fmtPct(x, 1, lang) } });
  const withCons = cons != null && isRate(cons);
  const lines = ms.map((m, i) => {
    const s = chart.addSeries(LineSeries, {
      lineWidth: 2, priceLineVisible: false, lastValueVisible: true,
      // the consensus line counts in the scale of the first series (price lines alone do not)
      autoscaleInfoProvider: i === 0 && withCons ? (orig: () => { priceRange: { minValue: number; maxValue: number } | null } | null) => {
        const r = orig();
        if (!r?.priceRange) return r;
        return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, cons!), maxValue: Math.max(r.priceRange.maxValue, cons!) } };
      } : undefined,
    }, 0);
    s.setData(pointsOf(m.cumulative?.dates, m.cumulative?.yoy));
    return { m, s };
  });
  const host = lines[0]?.s;
  const zero = host?.createPriceLine({ price: 0, color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" }) ?? null;
  const consLine = host && withCons ? host.createPriceLine({ price: cons!, color: cssVar("--warn"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: t("consenso", "consensus") }) : null;
  const paint = () => {
    const cs = seriesColors(), fb = cssVar("--chart-line");
    lines.forEach((l, i) => l.s.applyOptions({ color: cs[i % Math.max(1, cs.length)] || fb }));
    zero?.applyOptions({ color: withAlpha(cssVar("--text-muted"), 0.7) });
    consLine?.applyOptions({ color: cssVar("--warn") });
  };
  paint();
  v.onDispose(onThemeChange(paint));
  fill(legend, ...lines.map((l, i) => {
    const lp = lastPoint(l.m.cumulative?.dates ?? [], l.m.cumulative?.yoy ?? []);
    return el("span", { class: "altd-li" }, el("i", { class: "altd-sw", style: { background: `var(--series-${(i % 8) + 1})` } }), el("span", {}, T(l.m.label, l.m.id)),
      el("b", { class: diffTone(lp?.value) }, fmtPct(lp?.value ?? null, 1, lang, true)));
  }), withCons ? el("span", { class: "altd-li" }, el("i", { class: "altd-sw dash", style: { background: "var(--warn)" } }), el("span", {}, t("Consenso", "Consensus")),
    el("b", {}, fmtPct(cons, 1, lang, true))) : null);
  chart.timeScale().fitContent();
}

// ------------------------------------------------------------------ KPI Correlation

function kpiOptions(c: PageCtx, ans: KpiAns | null): KpiInfo[] {
  const a = arr(ans?.options?.kpis).filter((k) => typeof k.id === "string");
  return a.length ? a : arr(c.ov.kpis).filter((k) => typeof k.id === "string");
}
function metricOptions(c: PageCtx, ans: KpiAns | null): MetricOpt[] {
  const a = arr(ans?.options?.metrics).filter((m) => typeof m.id === "string");
  if (a.length) return a;
  return arr(c.ov.datasets).filter((d) => typeof d.metric === "string")
    .map((d) => ({ id: d.metric, label: d.label, provider: d.provider, available: d.status !== "no_mapping", reason: d.note }));
}

function kpiPage(c: PageCtx): HTMLElement {
  const { v, sec } = c;
  const lang = L();
  const p = prefs();
  const s0 = selOf(sec);
  const st = { kpi: s0.kpi || idOf(c.ov.headline?.kpi), metric: s0.metric || idOf(c.ov.headline?.metric), adj: p.adj, cons: p.cons, range: p.range };
  let ans: KpiAns | null = null;
  let seq = 0;
  const next = slot(v);

  const kpiSel = el("select", { class: "field sm altd-sel", title: t("KPI reportado", "Reported KPI"),
    onchange: () => { st.kpi = kpiSel.value; setSel(sec, { kpi: st.kpi }); void load(); } });
  const metSel = el("select", { class: "field sm altd-sel", title: t("Fonte de dados comparada", "Data source compared"),
    onchange: () => { st.metric = metSel.value; setSel(sec, { metric: st.metric }); void load(); } });
  const consBox = el("input", { type: "checkbox", checked: st.cons, onchange: () => { st.cons = consBox.checked; setPref({ cons: st.cons }); draw(); } });
  const adjBox = el("input", { type: "checkbox", checked: st.adj, onchange: () => { st.adj = adjBox.checked; setPref({ adj: st.adj }); void load(); } });
  const help = el("button", { type: "button", class: "altd-q", title: t(...ADJ_HELP), "aria-label": t("Como o ajuste funciona", "How the adjustment works"),
    onclick: () => { docDialog(v, t("Ajuste da estimativa", "Estimate Adjustment"), [el("p", { class: "altd-help" }, t(...ADJ_HELP))], [{ label: "OK", primary: true, run: () => {} }]); } }, "?");
  const growth = el("select", { class: "field sm", title: t("Crescimento", "Growth") }, el("option", { value: "yoy" }, t("Ano contra ano", "Year-over-Year")));
  const seg = el("div", { class: "seg sm", role: "group", "aria-label": t("Janela", "Range") });
  const paintSeg = () => fill(seg, ...KPI_RANGES.map((r) => el("button", {
    type: "button", class: st.range === r ? "on" : "", "aria-pressed": String(st.range === r),
    title: RANGE_QUARTERS[r] == null ? t("todos os trimestres", "every quarter") : t(`${RANGE_QUARTERS[r]} trimestres`, `${RANGE_QUARTERS[r]} quarters`),
    onclick: () => {
      if (st.range === r) return;
      const refetch = fetchYears(r) !== fetchYears(st.range);
      st.range = r;
      setPref({ range: r });
      paintSeg();
      if (refetch) void load(); else draw();
    },
  }, r === "MAX" ? "Max" : r)));
  paintSeg();
  const addBtn = el("button", { type: "button", class: "btn sm", title: t("Registrar um KPI reportado ou um consenso à mão", "Record a reported KPI or a consensus by hand"),
    onclick: () => manualDialog(c, ans, st.kpi || idOf(ans?.kpi)) }, t("+ KPI / consenso", "+ KPI / consensus"));
  const bar = el("div", { class: "toolbar altd-bar" },
    el("span", { class: "cap" }, t("KPI reportado", "Reported KPI")), kpiSel,
    el("span", { class: "cap" }, "vs"), metSel,
    el("span", { class: "tb-sep" }),
    el("label", { class: "bb-opt" }, consBox, t("Consenso", "Consensus")),
    el("label", { class: "bb-opt" }, adjBox, t("Ajuste da estimativa", "Estimate Adjustment")), help,
    el("span", { class: "tb-sep" }),
    el("span", { class: "cap" }, t("Crescimento", "Growth")), growth, seg,
    el("span", { class: "tb-spacer" }), addBtn);
  const res = el("div", { class: "altd-pbody" }, skel());

  const fillSelects = () => {
    const ks = kpiOptions(c, ans);
    const kCur = idOf(ans?.kpi) || st.kpi;
    fill(kpiSel, ...(ks.some((k) => k.id === kCur) || !kCur ? [] : [el("option", { value: kCur }, kCur)]),
      ...(ks.length ? ks.map((k) => el("option", { value: k.id }, T(k.label, k.id))) : [el("option", { value: "" }, t("(automático)", "(auto)"))]));
    kpiSel.value = kCur || (ks[0]?.id ?? "");
    const ms = metricOptions(c, ans);
    const mCur = idOf(ans?.metric) || st.metric;
    const groups = new Map<string, MetricOpt[]>();
    for (const m of ms) groups.set(m.provider ?? "", [...(groups.get(m.provider ?? "") ?? []), m]);
    fill(metSel, el("option", { value: "" }, t("(melhor disponível)", "(best available)")),
      ...[...groups].map(([g, list]) => el("optgroup", { label: provName(g) }, list.map((m) => {
        const why = m.available === false ? T(m.reason, t("indisponível", "unavailable")) : "";
        return el("option", { value: m.id, disabled: !!why, title: why || undefined }, why ? `${T(m.label, m.id)} — ${why}` : T(m.label, m.id));
      }))));
    metSel.value = ms.some((m) => m.id === mCur) ? mCur : "";
  };

  const load = async () => {
    const my = ++seq;
    next();
    ans = null;  // a Consensus click while this loads must not bring back the previous answer
    fill(res, skel());
    const path = `${base(sec)}/kpi?${qs({ kpi: st.kpi || undefined, metric: st.metric || undefined, adj: st.adj ? 1 : 0, method: "auto", years: fetchYears(st.range) })}`;
    try {
      const a = await getJson<KpiAns>(path);
      if (my !== seq || v.signal.aborted) return;
      ans = a && typeof a === "object" ? a : {};
    } catch (e) {
      if (my !== seq || v.signal.aborted) return;
      fill(res, errBox(e, () => void load()));
      c.report(TAB_KPI, errStatus(e), null);
      return;
    }
    fillSelects();
    draw();
  };

  const draw = () => {
    const sv = next();
    if (!ans) return;
    const a = ans;
    const all = withOpen(arr(a.periods), a.open && typeof a.open === "object" ? a.open : null);
    const rows = windowPeriods(all, st.range);
    const kName = labelOf(a.kpi) || T(kpiOptions(c, a).find((k) => k.id === idOf(a.kpi))?.label, idOf(a.kpi) || "KPI");
    const mName = labelOf(a.metric) || T(metricOptions(c, a).find((m) => m.id === idOf(a.metric))?.label, idOf(a.metric) || "—");
    const sub = el("div", { class: "altd-sub" }, el("b", {}, kName), el("span", { class: "muted" }, " vs "), el("b", {}, mName),
      el("span", { class: "muted" }, ` · ${t("crescimento a/a (%)", "y/y growth (%)")}`), fixtureBadge(a));
    if (!rows.length) {
      fill(res, sub, syntheticNote(a), el("div", { class: "empty" }, t("Sem trimestres para este KPI e esta fonte.", "No quarters for this KPI and source.")), footer(a));
      c.report(TAB_KPI, statusOf(a), null);
      return;
    }
    const tb = kpiTable(rows, st.adj, lang);
    const plot = el("div", { class: "altd-plot" }), legend = el("div", { class: "altd-legend" });
    const paneLbl = el("div", { class: "altd-panelbl" }, t("Diferença (estimativa − reportado), p.p.", "Difference (estimate − reported), pp"));
    const box = el("div", { class: "altd-chart altd-chart-kpi" }, plot, legend, paneLbl);
    const ft = fiscalTable(rows, tb, st.cons, st.adj, lang);
    const stats = kpiStats(tb.reported, tb.estimate, st.cons ? tb.consensus : null);
    fill(res, sub, syntheticNote(a), box, ft.el, statsEl(statCards(stats, lang)), footer(a));
    requestAnimationFrame(() => {
      if (!box.isConnected) return;
      const ch = drawKpiChart(sv, plot, legend, paneLbl, rows, tb, st.cons, st.adj, (i) => ft.highlight(i));
      ft.onHover = (i) => ch.focus(i);
      // the latest quarters in view; an answer that arrives while another tab is open waits until the page shows
      const toEnd = () => { ft.wrap.scrollLeft = ft.wrap.scrollWidth; };
      if (ft.wrap.clientWidth > 0) toEnd();
      else {
        const ro = new ResizeObserver(() => { if (ft.wrap.clientWidth > 0) { ro.disconnect(); toEnd(); } });
        ro.observe(ft.wrap);
        sv.onDispose(() => ro.disconnect());
      }
    });
    c.report(TAB_KPI, statusOf(a), () => ({
      name: `altd_${c.short}_${idOf(a.kpi) || "kpi"}_${idOf(a.metric) || "metric"}`,
      header: [t("Período fiscal", "Fiscal period"), "FY", "FQ", t("Início", "Start"), t("Fim", "End"), t("Divulgação", "Report date"),
        st.adj ? t("Estimativa (ajustada)", "Estimate (adj.)") : t("Estimativa", "Estimate"), t("Estimativa bruta", "Raw estimate"),
        t("Reportado", "Reported"), t("Diferença", "Difference"), t("Consenso", "Consensus"), t("Cobertura", "Coverage"), t("Método", "Method"),
        t("Aberto", "Open"), "Manual"],
      rows: rows.map((r, i) => [tb.cols[i].label, fyOf(r), fqOf(r), r.start ?? "", r.end ?? "", r.report_date ?? "", tb.estimate[i], r.estimate_raw ?? null,
        tb.reported[i], tb.difference[i], tb.consensus[i], tb.coverage[i], r.method ?? "", r.open ? 1 : 0, r.manual ? 1 : 0]),
    }));
  };

  c.hooks.kpi = (id) => { st.kpi = id; void load(); };
  fillSelects();
  void load();
  return el("div", { class: "altd-page altd-wb" }, bar, res);
}

/** The transposed fiscal table: fiscal years over quarters as columns; rows period end, estimate, reported, difference
 *  and consensus. The open quarter is highlighted; a column with a value you entered carries ✎. Hovering a column lights
 *  it and moves the chart's crosshair there. */
function fiscalTable(rows: KpiRow[], tb: KpiTable, cons: boolean, adj: boolean, lang: Lang) {
  const colCells: HTMLElement[][] = rows.map(() => []);
  const cell = (tag: "td" | "th", i: number, cls: string, text: string, title?: string) => {
    const x = el(tag, { class: `n ${cls}${tb.cols[i].open ? " altd-open" : ""}`.trim(), "data-i": String(i), title }, text);
    colCells[i].push(x);
    return x;
  };
  const colTitle = (i: number) => {
    const col = tb.cols[i];
    return [col.label, col.end ? `${t("fim", "end")} ${date(col.end)}` : "", col.report ? `${t("divulgado em", "reported on")} ${date(col.report)}` : "",
      col.open ? t("trimestre aberto: valores até agora", "open quarter: values so far") : "",
      col.manual ? t("inclui um valor digitado por você", "includes a value you entered") : "", col.flags.join(", ")].filter(Boolean).join(" · ");
  };
  const estTitle = (i: number) => {
    const r = rows[i];
    return [`${t("método", "method")}: ${methodName(tb.cols[i].method)}`, `${t("bruta", "raw")} ${fmtPct(r.estimate_raw, 1, lang, true)}`,
      adj ? `${t("ajustada", "adjusted")} ${fmtPct(r.estimate_adj, 1, lang, true)}` : "",
      tb.coverage[i] != null ? `${t("cobertura", "coverage")} ${fmtPct(tb.coverage[i], 0, lang)}` : ""].filter(Boolean).join(" · ");
  };
  const row = (label: string, vals: string[], cls: (i: number) => string = () => "", title: (i: number) => string | undefined = () => undefined) =>
    el("tr", {}, el("td", { class: "altd-rl" }, label), ...vals.map((x, i) => cell("td", i, cls(i), x, title(i))));
  const tbl = el("table", { class: "grid altd-ft" },
    el("thead", {},
      el("tr", {}, el("th", { class: "altd-rl" }, t("Ano fiscal", "Fiscal year")), ...tb.groups.map((g) => el("th", { class: "altd-fy", colspan: String(g.span) }, g.fy))),
      el("tr", {}, el("th", { class: "altd-rl" }, t("Trimestre", "Quarter")),
        ...tb.cols.map((col, i) => cell("th", i, "altd-qh", `${col.q}${col.open ? " •" : ""}${col.manual ? " ✎" : ""}`, colTitle(i))))),
    el("tbody", {},
      row(t("Fim do período", "Period end"), tb.cols.map((col) => (col.end ? date(col.end) : "—")), () => "muted"),
      row(adj ? t("Estimativa (ajustada)", "Estimate (adj.)") : t("Estimativa", "Estimate"), tb.estimate.map((x) => fmtPct(x, 1, lang, true)), () => "", estTitle),
      row(t("Reportado", "Reported"), tb.reported.map((x) => fmtPct(x, 1, lang, true)), (i) => (tb.cols[i].manual ? "altd-man" : "")),
      row(t("Diferença", "Difference"), tb.difference.map((x) => fmtPp(x, 1, lang)), (i) => diffTone(tb.difference[i])),
      cons ? row(t("Consenso", "Consensus"), tb.consensus.map((x) => fmtPct(x, 1, lang, true))) : null));
  const wrap = el("div", { class: "altd-tblwrap" }, tbl);
  let lit: number | null = null;
  const highlight = (i: number | null) => {
    if (i === lit) return;
    if (lit != null) colCells[lit]?.forEach((x) => x.classList.remove("altd-hl"));
    lit = i;
    if (i != null) colCells[i]?.forEach((x) => x.classList.add("altd-hl"));
  };
  const out = { el: wrap, wrap, highlight, onHover: null as ((i: number | null) => void) | null };
  tbl.addEventListener("mouseover", (e) => {
    const x = (e.target as HTMLElement).closest<HTMLElement>("[data-i]");
    const i = x ? Number(x.dataset.i) : null;
    highlight(i);
    out.onHover?.(i);
  });
  tbl.addEventListener("mouseleave", () => { highlight(null); out.onHover?.(null); });
  return out;
}

function statsEl(cards: StatCard[]): HTMLElement {
  return el("div", { class: "kpis sm altd-stats" }, cards.map((x) => el("div", { class: "kpi altd-stat", title: x.title },
    el("div", { class: "kpi-l" }, x.label), el("div", { class: `kpi-v ${x.tone}`.trim() }, x.value), el("div", { class: "kpi-f" }, x.sub || " "))));
}

/** Reported, estimate and consensus lines (point markers) over the difference histogram; the legend shows the latest
 *  values, or those under the crosshair. Returns focus(i) for the table's hover. */
function drawKpiChart(v: View, plot: HTMLElement, legend: HTMLElement, paneLbl: HTMLElement, rows: KpiRow[], tb: KpiTable,
                      cons: boolean, adj: boolean, hover: (i: number | null) => void): { focus: (i: number | null) => void } {
  const lang = L();
  const chart = makeChart(v, plot);
  const ends = rows.map((r) => (r.end ?? "").slice(0, 10));
  const idx = new Map<string, number>();
  ends.forEach((e, i) => { if (/^\d{4}-\d{2}-\d{2}$/.test(e)) idx.set(e, i); });
  chart.applyOptions({
    rightPriceScale: { minimumWidth: 64 },
    localization: {
      // both panes' axes and crosshair labels go through this one formatter (it wins over each series' own format, and
      // makeChart always sets one): ×100 with no unit, read as % on the y/y pane and p.p. on the difference pane
      priceFormatter: (x: number) => fmtX100(x, 1, lang),
      timeFormatter: (tm: Time) => { const iso = isoOf(tm), i = idx.get(iso); return i == null ? iso : `${tb.cols[i].label} · ${date(iso)}`; },
    },
    timeScale: { tickMarkFormatter: (tm: Time) => { const i = idx.get(isoOf(tm)); return i == null ? null : tb.cols[i].label; } },
  });
  const opts = { priceLineVisible: false, lastValueVisible: false, pointMarkersVisible: true } as const;
  const rep = chart.addSeries(LineSeries, { ...opts, lineWidth: 2 }, 0);
  const est = chart.addSeries(LineSeries, { ...opts, lineWidth: 2 }, 0);
  const con = cons ? chart.addSeries(LineSeries, { ...opts, lineWidth: 1, lineStyle: 2 }, 0) : null;
  const dif = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false }, 1);
  rep.setData(pointsOf(ends, tb.reported));
  est.setData(pointsOf(ends, tb.estimate));
  con?.setData(pointsOf(ends, tb.consensus));
  const zero = rep.createPriceLine({ price: 0, color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" });
  const estMarks = createSeriesMarkers(est, []);
  const repMarks = createSeriesMarkers(rep, []);
  const openI = rows.findIndex((r) => r.open);
  const paint = () => {
    const k = tokens("series-1", "series-2", "series-4", "up", "down", "text-muted", "accent");
    rep.applyOptions({ color: k["series-1"] });
    est.applyOptions({ color: k["series-2"] });
    con?.applyOptions({ color: k["series-4"] });
    zero.applyOptions({ color: withAlpha(k["text-muted"], 0.7) });
    dif.setData(linePoints(ends, tb.difference).map((p) => (p.value == null ? { time: p.time as Time }
      : { time: p.time as Time, value: p.value, color: withAlpha(p.value >= 0 ? k.up : k.down, 0.7) })));
    const em: SeriesMarker<Time>[] = openI >= 0 && tb.estimate[openI] != null && idx.get(ends[openI]) === openI
      ? [{ time: ends[openI] as Time, position: "aboveBar", shape: "circle", color: k.accent, text: t("aberto", "open") }] : [];
    estMarks.setMarkers(em);
    const rm: SeriesMarker<Time>[] = rows.flatMap((r, i): SeriesMarker<Time>[] => (r.manual && tb.reported[i] != null && idx.get(ends[i]) === i
      ? [{ time: ends[i] as Time, position: "belowBar", shape: "square", color: k["text-muted"], text: "✎" }] : []));
    repMarks.setMarkers(rm);
  };
  paint();
  v.onDispose(onThemeChange(paint));

  const items: { name: string; sw: string; vals: N[]; pp?: boolean }[] = [
    { name: t("Reportado", "Reported"), sw: "var(--series-1)", vals: tb.reported },
    { name: adj ? t("Estimativa (aj.)", "Estimate (adj.)") : t("Estimativa", "Estimate"), sw: "var(--series-2)", vals: tb.estimate },
    ...(cons ? [{ name: t("Consenso", "Consensus"), sw: "var(--series-4)", vals: tb.consensus }] : []),
    { name: t("Diferença", "Difference"), sw: "", vals: tb.difference, pp: true },
  ];
  const lastIdx = (vals: N[]) => { for (let i = vals.length - 1; i >= 0; i--) if (vals[i] != null) return i; return null; };
  const paintLegend = (i: number | null) => fill(legend,
    i != null ? el("span", { class: "altd-li altd-lper" }, tb.cols[i].label, tb.cols[i].open ? ` (${t("aberto", "open")})` : "") : null,
    ...items.map((it) => {
      const j = i ?? lastIdx(it.vals);
      const x = j == null ? null : it.vals[j];
      return el("span", { class: "altd-li" }, el("i", { class: `altd-sw${it.sw ? "" : " hist"}`, style: it.sw ? { background: it.sw } : undefined }),
        el("span", {}, it.name), el("b", { class: it.pp ? diffTone(x) : "" }, it.pp ? fmtPp(x, 1, lang) : fmtPct(x, 1, lang, true)),
        i == null && j != null ? el("span", { class: "altd-lp" }, tb.cols[j].label) : null);
    }));
  paintLegend(null);
  chart.subscribeCrosshairMove((pm: MouseEventParams<Time>) => {
    const i = pm.time != null ? idx.get(isoOf(pm.time)) ?? null : null;
    hover(i);
    paintLegend(i);
  });

  chart.panes()[0]?.setStretchFactor(3);
  chart.panes()[1]?.setStretchFactor(1);
  const place = () => {
    const h = chart.panes()[0]?.getHeight();
    if (h) paneLbl.style.top = `${h + 4}px`;
  };
  const ro = new ResizeObserver(() => requestAnimationFrame(place));
  ro.observe(plot);
  v.onDispose(() => ro.disconnect());
  requestAnimationFrame(place);
  chart.timeScale().fitContent();

  return {
    focus: (i) => {
      if (i == null) { chart.clearCrosshairPosition(); return; }
      if (idx.get(ends[i]) !== i) return;
      const s = tb.reported[i] != null ? rep : tb.estimate[i] != null ? est : con && tb.consensus[i] != null ? con : null;
      const y = tb.reported[i] ?? tb.estimate[i] ?? tb.consensus[i];
      if (s && y != null) chart.setCrosshairPosition(y, ends[i] as Time, s);
    },
  };
}

const UNITS: [string, [string, string]][] = [["pct", ["% (taxa)", "% (rate)"]], ["usd", ["US$", "US$"]], ["brl", ["R$", "R$"]], ["count", ["contagem", "count"]]];

/** "+ KPI / consensus": a reported KPI or a consensus typed by hand for one fiscal period (POST …/manual); a manual value
 *  wins over an extracted one. "Delete" removes the manual value of that period. */
function manualDialog(c: PageCtx, ans: KpiAns | null, kpiId: string) {
  const lang = L();
  const ks = kpiOptions(c, ans);
  const periods = ans ? withOpen(arr(ans.periods), ans.open && typeof ans.open === "object" ? ans.open : null) : [];
  const ends = periods.filter((p) => p.end);
  const lastClosed = [...ends].reverse().find((p) => !p.open)?.end ?? ends[ends.length - 1]?.end ?? "";
  const unitOf = (id: string) => ks.find((k) => k.id === id)?.unit || "pct";
  const kindSel = ddSelect("kpi", [["kpi", t("KPI reportado", "Reported KPI")], ["consensus", t("Consenso", "Consensus")]]);
  const kpiSel = ddSelect(kpiId || ks[0]?.id || "", ks.length ? ks.map((k): [string, string] => [k.id, T(k.label, k.id)]) : [[kpiId || "revenue", kpiId || "revenue"]]);
  const perSel = ddSelect(lastClosed ?? "", [["", t("outra data…", "other date…")],
    ...[...ends].reverse().map((p): [string, string] => [p.end ?? "", `${fiscalText(p, lang)} · ${date(p.end)}${p.open ? ` (${t("aberto", "open")})` : ""}`])]);
  const endIn = input(lastClosed ?? "", { type: "date", "aria-label": t("Fim do período", "Period end") });
  const unitSel = ddSelect(unitOf(kpiSel.value), UNITS.map(([u, l]): [string, string] => [u, t(...l)]));
  const valIn = input("", { placeholder: "5,2% · 1,2B", "aria-label": t("Valor", "Value") });
  const preview = el("span", { class: "dd-hint" }, " ");
  const noteIn = input("", { placeholder: t("opcional", "optional"), maxlength: "200" });
  const del = check(t("Apagar o valor manual deste período", "Delete the manual value of this period"), false);
  const show = () => {
    const x = parseValue(valIn.value, unitSel.value);
    preview.textContent = del.box.checked ? t("o valor manual será apagado", "the manual value will be deleted")
      : !valIn.value.trim() ? " " : x == null ? t("não é um número", "not a number") : `= ${fmtValue(x, unitSel.value, lang)} (${x})`;
  };
  perSel.addEventListener("change", () => { if (perSel.value) endIn.value = perSel.value; });
  endIn.addEventListener("change", () => { perSel.value = ends.some((p) => p.end === endIn.value) ? endIn.value : ""; });
  kpiSel.addEventListener("change", () => { unitSel.value = kindSel.value === "kpi" ? unitOf(kpiSel.value) : unitSel.value; show(); });
  for (const x of [valIn, unitSel, del.box]) x.addEventListener("input", show);
  del.box.addEventListener("change", () => { valIn.disabled = del.box.checked; show(); });
  const dlg = docDialog(c.v, t("Adicionar KPI / consenso", "Add KPI / consensus"), [
    el("div", { class: "dd-note" }, t("Um valor digitado aqui vale mais que o extraído dos documentos e fica marcado como manual (✎) na tabela. Taxas de crescimento em %: 5,2 ou 5,2% vira 0,052.",
                                      "A value typed here wins over the one extracted from filings and is marked manual (✎) in the table. Growth rates in %: 5.2 or 5.2% becomes 0.052.")),
    field(t("Tipo", "Kind"), kindSel),
    field("KPI", kpiSel),
    field(t("Período", "Period"), perSel),
    field(t("Fim do período", "Period end"), endIn),
    field(t("Valor", "Value"), valIn, t("ex. 5,2% · 1,2B · 350 mi", "e.g. 5.2% · 1.2B · 350M")),
    field(" ", preview),
    field(t("Unidade", "Unit"), unitSel),
    field(t("Nota", "Note"), noteIn),
    del.row,
  ], [
    { label: t("Cancelar", "Cancel"), run: () => {} },
    { label: t("Salvar", "Save"), primary: true, run: async () => {
      const end = endIn.value;
      if (!/^\d{4}-\d{2}-\d{2}$/.test(end)) { dlg.error(t("Informe o fim do período (AAAA-MM-DD).", "Enter the period end (YYYY-MM-DD).")); return false; }
      const value = parseValue(valIn.value, unitSel.value);
      if (!del.box.checked && value == null) { dlg.error(t("O valor não é um número.", "The value is not a number.")); return false; }
      await post(`${base(c.sec)}/manual`, {
        kind: kindSel.value === "consensus" ? "consensus" : "kpi", kpi: kpiSel.value, period_end: end, value: del.box.checked ? null : value,
        unit: unitSel.value, note: noteIn.value.trim() || undefined, delete: del.box.checked || undefined,
      });
      toast(del.box.checked ? t("Valor manual apagado", "Manual value deleted") : t("Valor salvo", "Value saved"));
      c.restart();
    } },
  ]);
  show();
}

// ------------------------------------------------------------------ Trend Analysis

const GROWTHS: [Growth, string, string][] = [["yoy", "Ano contra ano", "Year-over-Year"], ["level", "Nível", "Level"], ["index", "Índice (início = 100)", "Index (start = 100)"]];
const TPERIODS: [TPeriod, string, string][] = [["D", "Diário", "Daily"], ["W", "Semanal", "Weekly"], ["M", "Mensal", "Monthly"]];
const hasBrands = (m: unknown) => !!m && typeof m === "object" && Array.isArray((m as { brands?: unknown }).brands) && ((m as { brands: unknown[] }).brands.length > 0);
const offersBrand = (x: unknown) => (Array.isArray(x) ? x.some((y) => y === "brand" || idOf(y) === "brand") : !!x && typeof x === "object" && "brand" in x);
const brandName = (x: unknown) => (x && typeof x === "object" && "label" in x ? T((x as { label?: unknown }).label, idOf(x)) : T(x));
const seriesName = (s: TrendSeries) => `${T(s.label, s.metric)}${s.brand ? ` · ${brandName(s.brand)}` : ""}`;

function trendPage(c: PageCtx): HTMLElement {
  const { v, sec } = c;
  const lang = L();
  const p = prefs();
  const ds = arr(c.ov.datasets).filter((d) => typeof d.metric === "string");
  const saved = selOf(sec).trend;
  const st = {
    sel: Array.isArray(saved) ? saved.filter((x): x is string => typeof x === "string") : defaultMetrics(ds),
    growth: p.growth, period: p.period, breakout: p.breakout, range: p.trange as TrendRange | null, from: "", to: "",
  };
  let cat: Catalog | null = null;
  let ans: TrendAns | null = null;
  let unav: Unavail[] = [];  // every gap of the answer (the note lists them, a brand's own with its name)
  let gaps: Unavail[] = [];  // the ones that make a whole metric unavailable (the tree disables those)
  let seq = 0, timer = 0;
  const closed = new Set(loadPref<string[]>(CLOSED, []));
  const next = slot(v);
  const tree = el("div", { class: "altd-tree", role: "tree", "aria-label": t("Fontes e métricas", "Providers and metrics") }, skel());
  const res = el("div", { class: "altd-res" });
  const saveSel = () => setSel(sec, { trend: st.sel });
  const soon = () => { clearTimeout(timer); timer = window.setTimeout(() => void load(), 250); };
  v.onDispose(() => clearTimeout(timer));

  const brandsOk = () => hasBrands(c.ov.mapping) || offersBrand(ans?.breakouts);
  const boSel = el("select", { class: "field sm", title: t("Separar por", "Break out by"),
    onchange: () => { st.breakout = boSel.value === "brand" ? "brand" : "none"; setPref({ breakout: st.breakout }); soon(); } });
  const paintBo = () => {
    if (st.breakout === "brand" && !brandsOk()) st.breakout = "none";
    fill(boSel, el("option", { value: "none" }, t("Nenhum", "None")),
      el("option", { value: "brand", disabled: !brandsOk(), title: brandsOk() ? undefined : t("sem marcas no mapeamento", "no brands in the mapping") }, t("Marcas da empresa", "Brands within the company")));
    boSel.value = st.breakout;
  };
  const grSel = el("select", { class: "field sm", title: t("Crescimento", "Growth"),
    onchange: () => { st.growth = one(grSel.value, ["yoy", "level", "index"] as const, "yoy"); setPref({ growth: st.growth }); soon(); } },
    GROWTHS.map(([k, pt, en]) => el("option", { value: k, selected: st.growth === k }, t(pt, en))));
  const peSel = el("select", { class: "field sm", title: t("Período", "Period"),
    onchange: () => { st.period = one(peSel.value, ["D", "W", "M"] as const, "M"); setPref({ period: st.period }); soon(); } },
    TPERIODS.map(([k, pt, en]) => el("option", { value: k, selected: st.period === k }, t(pt, en))));
  const win = (): { start: string | null; end: string } => (st.range == null ? { start: st.from || null, end: st.to || today() } : trendWindow(st.range, today()));
  const seg = el("div", { class: "seg sm", role: "group", "aria-label": t("Janela", "Range") });
  const dateIn = (label: string) => el("input", { type: "date", class: "field sm altd-date", "aria-label": label,
    onkeydown: (e: KeyboardEvent) => e.stopPropagation(), onchange: () => dates() });
  const fromIn = dateIn(t("Início", "Start")), toIn = dateIn(t("Fim", "End"));
  const paintSeg = () => {
    fill(seg, ...TREND_RANGES.map((r) => el("button", { type: "button", class: st.range === r ? "on" : "", "aria-pressed": String(st.range === r),
      onclick: () => { st.range = r; st.from = ""; st.to = ""; setPref({ trange: r }); paintSeg(); soon(); } }, r === "MAX" ? "Max" : r)));
    const w = win();
    fromIn.value = w.start ?? "";
    toIn.value = w.end;
  };
  const dates = () => {
    const f = fromIn.value, to = toIn.value;
    if (f && to && f > to) return;
    st.from = f;
    st.to = to;
    st.range = null;
    paintSeg();
    soon();
  };
  paintBo();
  paintSeg();
  const bar = el("div", { class: "toolbar altd-bar" },
    el("span", { class: "cap" }, t("Separar por", "Break out by")), boSel,
    el("span", { class: "cap" }, t("Crescimento", "Growth")), grSel,
    el("span", { class: "cap" }, t("Período", "Period")), peSel,
    el("span", { class: "tb-sep" }), seg, fromIn, el("span", { class: "muted" }, "–"), toIn);

  const nameOf = (id: string) => {
    for (const g of arr(cat?.providers)) { const m = arr(g.metrics).find((x) => x.id === id); if (m) return T(m.label, id); }
    return T(ds.find((d) => d.metric === id)?.label, id);
  };
  const paintTree = () => {
    if (!cat) return;
    const groups = metricTree(cat.providers, st.sel, gaps, ds, lang);
    if (!groups.length) { fill(tree, el("div", { class: "empty" }, t("Catálogo vazio.", "Empty catalog."))); return; }
    fill(tree, ...groups.map(groupEl));
  };
  const groupEl = (g: TreeGroup) => {
    const isOpen = !closed.has(g.id);
    const box = el("input", { type: "checkbox", checked: g.state === "all", disabled: !g.items.some((x) => !x.disabled), "aria-label": g.label,
      onchange: () => { st.sel = toggleGroup(g, st.sel); saveSel(); paintTree(); soon(); } });
    box.indeterminate = g.state === "some";
    return el("div", { class: "altd-tgrp", role: "group" },
      el("div", { class: `altd-tg${g.state === "all" ? " on" : ""}`, role: "treeitem", "aria-expanded": String(isOpen), title: g.note || undefined },
        box,
        el("button", { type: "button", class: "altd-tw", "aria-label": t("Abrir / fechar", "Expand / collapse"),
          onclick: () => { if (isOpen) closed.add(g.id); else closed.delete(g.id); savePref(CLOSED, [...closed]); paintTree(); } }, isOpen ? "▾" : "▸"),
        el("button", { type: "button", class: "altd-tl", onclick: () => box.click() }, g.label)),
      ...(isOpen ? g.items.map(itemEl) : []));
  };
  const itemEl = (it: TreeItem) => {
    const box = el("input", { type: "checkbox", checked: it.checked, disabled: it.disabled, "aria-label": it.label,
      onchange: () => { st.sel = toggleMetric(st.sel, it.id); saveSel(); paintTree(); soon(); } });
    const h = HISTORY[it.history];
    return el("div", { class: `altd-ti${it.checked ? " on" : ""}${it.disabled ? " dis" : ""}`, role: "treeitem", "aria-disabled": it.disabled ? "true" : undefined,
      title: it.disabled ? it.reason : h ? t(h[2], h[3]) : undefined },
      box,
      el("button", { type: "button", class: "altd-tl", disabled: it.disabled, onclick: () => box.click() }, it.label),
      h ? el("span", { class: "altd-th" }, t(h[0], h[1])) : el("span"),
      it.disabled ? el("div", { class: "altd-why" }, it.reason) : null);
  };
  const loadCat = async () => {
    try {
      const x = await getJson<Catalog>("/api/altd/catalog", 30 * 60_000);
      if (v.signal.aborted) return;
      cat = x && typeof x === "object" ? x : {};
    } catch (e) {
      if (!v.signal.aborted) fill(tree, errBox(e, () => void loadCat()));
      return;
    }
    const known = new Set(arr(cat.providers).flatMap((g) => arr(g.metrics).map((m) => m.id)));
    const kept = known.size ? st.sel.filter((id) => known.has(id)) : st.sel;  // ids the catalog no longer has
    if (kept.length !== st.sel.length) { st.sel = kept; saveSel(); soon(); }
    paintTree();
  };

  const load = async () => {
    clearTimeout(timer);
    const my = ++seq;
    next();
    const ids = st.sel.filter((x, i) => st.sel.indexOf(x) === i);
    if (!ids.length) {
      ans = null;
      unav = [];
      gaps = [];
      paintTree();
      fill(res, el("div", { class: "empty" }, t("Marque uma ou mais métricas na árvore.", "Tick one or more metrics in the tree.")));
      c.report(TAB_TREND, statusOf(null), null);
      return;
    }
    fill(res, skel());
    const w = win();
    const path = `${base(sec)}/trend?${qs({ metrics: ids.join(","), growth: st.growth, period: st.period, start: w.start, end: w.end, breakout: st.breakout })}`;
    let a: TrendAns;
    try {
      a = await getJson<TrendAns>(path);
    } catch (e) {
      if (my === seq && !v.signal.aborted) { fill(res, errBox(e, () => void load())); c.report(TAB_TREND, errStatus(e), null); }
      return;
    }
    if (my !== seq || v.signal.aborted) return;
    ans = a && typeof a === "object" ? a : {};
    unav = arr(ans.unavailable).filter((u) => typeof u.metric === "string");
    gaps = metricGaps(unav, arr(ans.series));
    paintTree();
    paintBo();
    draw(ans, w, ids);
  };

  const draw = (a: TrendAns, w: { start: string | null; end: string }, ids: string[]) => {
    const sv = next();
    const series = arr(a.series).filter((s) => typeof s.metric === "string" && hasValue(pointsOf(s.dates, s.values)));
    const notes: HTMLElement[] = [];
    for (const h of shortHistories(ids, ds, arr(a.series), w.start)) {
      const name = nameOf(h.metric);
      notes.push(el("div", { class: "note info" }, h.kind === "capturing"
        ? `${name}: ${t("capturando desde", "capturing since")} ${date(h.since)} — ${t("o histórico começa na primeira captura.", "history starts at the first capture.")}`
        : h.kind === "short" ? `${name}: ${t("dados a partir de", "data from")} ${date(h.since)}.` : `${name}: ${t("sem dados nesta janela.", "no data in this window.")}`));
    }
    const off = unav.filter((u) => ids.includes(u.metric));
    if (off.length) notes.push(el("div", { class: "note" }, `${t("Indisponíveis", "Unavailable")}: `,
      off.map((u, i) => {
        const brand = u.brand != null ? brandName(u.brand) : "";  // a brand's own gap (breakout by brand)
        return el("span", {}, i ? " · " : "", el("b", {}, brand ? `${nameOf(u.metric)} · ${brand}` : nameOf(u.metric)),
          ` — ${T(u.reason, t("indisponível", "unavailable"))}`);
      })));
    const plot = el("div", { class: "altd-plot" }), legend = el("div", { class: "altd-legend" });
    const box = series.length ? el("div", { class: "altd-chart" }, plot, legend) : null;
    const gr = GROWTHS.find(([k]) => k === (a.growth ?? st.growth));
    fill(res, el("div", { class: "altd-sub" }, el("b", {}, t("Análise de tendência", "Trend Analysis")),
        gr ? el("span", { class: "muted" }, ` · ${t(gr[1], gr[2])}`) : null, fixtureBadge(a)),
      syntheticNote(a),
      box ?? el("div", { class: "empty" }, t("Sem dados para as métricas marcadas nesta janela.", "No data for the ticked metrics in this window.")),
      ...notes, footer(a));
    if (box) requestAnimationFrame(() => { if (box.isConnected) drawTrend(sv, plot, legend, series, a.growth ?? st.growth, a.period ?? st.period); });
    c.report(TAB_TREND, statusOf(a), () => {
      const dts = [...new Set(series.flatMap((s) => linePoints(s.dates, s.values).map((x) => x.time)))].sort();
      const maps = series.map((s) => new Map(linePoints(s.dates, s.values).map((x) => [x.time, x.value ?? null] as const)));
      return { name: `altd_${c.short}_trend`, header: [t("Data", "Date"), ...series.map(seriesName)], rows: dts.map((d) => [d, ...maps.map((m) => m.get(d) ?? null)]) };
    });
  };

  c.hooks.trend = (id) => {
    if (!st.sel.includes(id)) st.sel = [id, ...st.sel];
    saveSel();
    paintTree();
    void load();
  };
  void loadCat();
  void load();
  return el("div", { class: "altd-page altd-wb" }, bar, el("div", { class: "altd-pbody altd-split" }, tree, res));
}

function drawTrend(v: View, plot: HTMLElement, legend: HTMLElement, series: TrendSeries[], growth: string, period: string) {
  const lang = L();
  const chart = makeChart(v, plot);
  const fmt = growth === "yoy" ? (x: number) => fmtPct(x, 1, lang) : growth === "index" ? (x: number) => fmtNum(x, 1, lang) : (x: number) => fmtBig(x, 2, lang);
  chart.applyOptions({ rightPriceScale: { minimumWidth: 64 }, localization: { priceFormatter: fmt, timeFormatter: (tm: Time) => periodLabel(isoOf(tm), period, lang) } });
  const level = growth === "level";  // levels of different units: the first two on the right and left axes, the rest on their own hidden scales
  const lines = series.map((s, i) => {
    const api2 = chart.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false, lastValueVisible: true,
      priceScaleId: level ? (i === 0 ? "right" : i === 1 ? "left" : `altd${i}`) : "right" }, 0);
    api2.setData(pointsOf(s.dates, s.values));
    return { s, api: api2, on: true, name: seriesName(s) };
  });
  if (level && lines.length > 1) chart.applyOptions({ leftPriceScale: { visible: true } });
  const ref = level ? null : lines[0]?.api.createPriceLine({ price: growth === "index" ? 100 : 0, color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" }) ?? null;
  const paint = () => {
    const cs = seriesColors(), fb = cssVar("--chart-line");
    lines.forEach((l, i) => l.api.applyOptions({ color: cs[i % Math.max(1, cs.length)] || fb }));
    ref?.applyOptions({ color: withAlpha(cssVar("--text-muted"), 0.7) });
  };
  paint();
  v.onDispose(onThemeChange(paint));
  const show = (pm: MouseEventParams<Time> | null) => fill(legend,
    pm?.time != null ? el("span", { class: "altd-li altd-lper" }, periodLabel(isoOf(pm.time), period, lang)) : null,
    ...lines.map((l, i) => {
      let x: number | null = null, at = "";
      if (pm?.time != null) {
        const d = pm.seriesData.get(l.api) as { value?: number } | undefined;
        x = typeof d?.value === "number" ? d.value : null;
      } else {
        const lp = lastPoint(l.s.dates ?? [], l.s.values ?? []);
        x = lp?.value ?? null;
        at = lp ? periodLabel(lp.date, period, lang) : "";
      }
      return el("button", { type: "button", class: `altd-li${l.on ? "" : " off"}`, "aria-pressed": String(l.on), title: t("Mostrar / esconder", "Show / hide"),
        onclick: () => { l.on = !l.on; l.api.applyOptions({ visible: l.on }); show(null); } },
        el("i", { class: "altd-sw", style: { background: `var(--series-${(i % 8) + 1})` } }), el("span", {}, l.name),
        el("b", { class: growth === "yoy" ? diffTone(x) : "" }, x == null ? "—" : fmt(x)), at ? el("span", { class: "altd-lp" }, at) : null);
    }));
  show(null);
  chart.subscribeCrosshairMove((pm: MouseEventParams<Time>) => show(pm.time != null ? pm : null));
  chart.timeScale().fitContent();
}

// ------------------------------------------------------------------ Inflection

const IPERIODS: [IPeriod, string, string][] = [["W", "Semanal", "Weekly"], ["M", "Mensal", "Monthly"]];

function inflPage(c: PageCtx): HTMLElement {
  const { v, sec } = c;
  const lang = L();
  const st = { period: prefs().iperiod, pick: "" };
  let seq = 0;
  const next = slot(v);
  const seg = el("div", { class: "seg sm", role: "group", "aria-label": t("Período", "Period") });
  const paintSeg = () => fill(seg, ...IPERIODS.map(([k, pt, en]) => el("button", { type: "button", class: st.period === k ? "on" : "", "aria-pressed": String(st.period === k),
    onclick: () => { if (st.period === k) return; st.period = k; setPref({ iperiod: k }); paintSeg(); void load(); } }, t(pt, en))));
  paintSeg();
  const bar = el("div", { class: "toolbar altd-bar" }, el("span", { class: "cap" }, t("Período", "Period")), seg);
  const res = el("div", { class: "altd-pbody" }, skel());
  let ans: InflAns | null = null;

  const load = async () => {
    const my = ++seq;
    next();
    fill(res, skel());
    try {
      const a = await getJson<InflAns>(`${base(sec)}/inflection?${qs({ period: st.period })}`);
      if (my !== seq || v.signal.aborted) return;
      ans = a && typeof a === "object" ? a : {};
    } catch (e) {
      if (my === seq && !v.signal.aborted) { fill(res, errBox(e, () => void load())); c.report(TAB_INFL, errStatus(e), null); }
      return;
    }
    draw();
  };

  const draw = () => {
    const sv = next();
    if (!ans) return;
    const a = ans;
    const period = a.period || st.period;
    const ms = arr(a.metrics).filter((m) => typeof m.metric === "string");
    const withData = ms.filter((m) => hasValue(pointsOf(m.dates, m.yoy)) || hasValue(pointsOf(m.dates, m.smooth)));
    if (!withData.some((m) => m.metric === st.pick)) st.pick = withData[0]?.metric ?? "";
    interface IRow { altdIm: string; altdIp: string; altdIs: string; altdIn: N; altdI3: N; altdI6: N; altdIz: N; altdIl: string; id: string; tone: Tone; t3?: string; t6?: string }
    const rows: IRow[] = ms.map((m) => {
      const ch = stateChip(m.state);
      const li = m.last_inflection && typeof m.last_inflection === "object" ? m.last_inflection : null;
      const f = rowFreq(m.freq, period);  // the row's own dates: a monthly signal stays monthly on the weekly page
      return { altdIm: T(m.label, m.metric), altdIp: provName(m.provider), altdIs: t(...ch.label), tone: ch.tone, altdIn: m.yoy_now ?? null, altdI3: m.yoy_3 ?? null,
        altdI6: m.yoy_6 ?? null, altdIz: m.z ?? null, id: m.metric, t3: lagTitle(m.ref_3, f, lang), t6: lagTitle(m.ref_6, f, lang),
        altdIl: li?.date ? `${li.type === "peak" ? t("pico", "peak") : li.type === "trough" ? t("vale", "trough") : li.type ?? ""} · ${periodLabel(li.date, f, lang)}` : "—" };
    });
    const lagHead = (n: number) => t(`O a/a de cerca de ${n} meses antes do último ponto, na frequência da própria série (semanas, meses ou trimestres), no modo semanal como no mensal`,
      `The y/y of about ${n} months before the last point, on the series' own frequency (weeks, months or quarters), in weekly as in monthly mode`);
    const cols: Col<IRow>[] = [
      { key: "altdIm", label: t("Métrica", "Metric") },
      { key: "altdIp", label: t("Fonte", "Provider") },
      { key: "altdIs", label: t("Estado", "State"), fmt: (x, r) => el("span", { class: `pill ${r.tone}`.trim() }, x),
        headTitle: t("Inclinação da linha suavizada do a/a", "Slope of the smoothed y/y line") },
      { key: "altdIn", label: t("a/a agora", "y/y now"), num: true, fmt: (x) => fmtPct(x, 1, lang, true), cls: (x) => diffTone(x) },
      { key: "altdI3", label: lagText(3, lang), num: true, fmt: (x) => fmtPct(x, 1, lang, true), cls: (x) => diffTone(x), title: (r) => r.t3, headTitle: lagHead(3) },
      { key: "altdI6", label: lagText(6, lang), num: true, fmt: (x) => fmtPct(x, 1, lang, true), cls: (x) => diffTone(x), title: (r) => r.t6, headTitle: lagHead(6) },
      { key: "altdIz", label: "z", num: true, fmt: (x) => fmtNum(x, 2, lang),
        headTitle: t("(último − média dos 12 anteriores) / desvio-padrão dos 12 anteriores", "(last − mean of the previous 12) / stdev of the previous 12") },
      { key: "altdIl", label: t("Última inflexão", "Last inflection") },
    ];
    const m = withData.find((x) => x.metric === st.pick) ?? null;
    const plot = el("div", { class: "altd-plot" }), legend = el("div", { class: "altd-legend" });
    const box = m ? el("div", { class: "altd-chart altd-chart-sm" }, plot, legend) : null;
    fill(res,
      el("div", { class: "altd-sub" }, el("b", {}, t("Inflexão", "Inflection")), el("span", { class: "muted" }, ` · ${t("clique numa linha para o gráfico", "click a row for its chart")}`), fixtureBadge(a)),
      syntheticNote(a),
      rows.length ? table(rows, cols, { kit: false, rowClass: (r) => (r.id === st.pick ? "sel" : ""), onRow: (r) => { if (r.id !== st.pick) { st.pick = r.id; draw(); } } })
        : el("div", { class: "empty" }, t("Sem métricas com dados para medir inflexões.", "No metric with data to measure inflections.")),
      box ? card(`${T(m?.label, m?.metric)} · ${t("a/a e linha suavizada", "y/y and its smoothed line")}`, null, box) : null,
      footer(a));
    if (box && m) requestAnimationFrame(() => { if (box.isConnected) drawInfl(sv, plot, legend, m, rowFreq(m.freq, period)); });
    c.report(TAB_INFL, statusOf(a), () => ({
      name: `altd_${c.short}_inflection`,
      header: cols.map((x) => x.label),
      rows: rows.map((r) => [r.altdIm, r.altdIp, r.altdIs, r.altdIn, r.altdI3, r.altdI6, r.altdIz, r.altdIl]),
    }));
  };
  void load();
  return el("div", { class: "altd-page altd-wb" }, bar, res);
}

/** One row's y/y and smoothed line; `freq` is the row's own (rowFreq), which its crosshair dates are read in. */
function drawInfl(v: View, plot: HTMLElement, legend: HTMLElement, m: InflMetric, freq: string) {
  const lang = L();
  const chart = makeChart(v, plot);
  chart.applyOptions({ rightPriceScale: { minimumWidth: 64 },
    localization: { priceFormatter: (x: number) => fmtPct(x, 1, lang), timeFormatter: (tm: Time) => periodLabel(isoOf(tm), freq, lang) } });
  const raw = chart.addSeries(LineSeries, { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, 0);
  const sm = chart.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false, lastValueVisible: true }, 0);
  const rawPts = pointsOf(m.dates, m.yoy), smPts = pointsOf(m.dates, m.smooth);
  raw.setData(rawPts);
  sm.setData(smPts);
  const have = new Set(smPts.filter((x) => "value" in x).map((x) => String(x.time)));
  const marks = createSeriesMarkers(sm, []);
  const zero = sm.createPriceLine({ price: 0, color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" });
  const turns = arr(m.markers).flatMap((x) => (typeof x.date === "string" && have.has(x.date.slice(0, 10)) && (x.type === "peak" || x.type === "trough")
    ? [{ date: x.date.slice(0, 10), peak: x.type === "peak" }] : [])).sort((a, b) => a.date.localeCompare(b.date));
  const paint = () => {
    const k = tokens("series-2", "chart-line", "up", "down", "text-muted");
    raw.applyOptions({ color: withAlpha(k["series-2"], 0.65) });
    sm.applyOptions({ color: k["chart-line"] });
    zero.applyOptions({ color: withAlpha(k["text-muted"], 0.7) });
    marks.setMarkers(turns.map((x): SeriesMarker<Time> => (x.peak
      ? { time: x.date as Time, position: "aboveBar", shape: "arrowDown", color: k.down, text: t("pico", "peak") }
      : { time: x.date as Time, position: "belowBar", shape: "arrowUp", color: k.up, text: t("vale", "trough") })));
  };
  paint();
  v.onDispose(onThemeChange(paint));
  const ch = stateChip(m.state);
  const lr = lastPoint(m.dates ?? [], m.yoy ?? []), ls = lastPoint(m.dates ?? [], m.smooth ?? []);
  fill(legend,
    el("span", { class: "altd-li" }, el("i", { class: "altd-sw thin", style: { background: "var(--series-2)" } }), el("span", {}, t("a/a", "y/y")), el("b", { class: diffTone(lr?.value) }, fmtPct(lr?.value ?? null, 1, lang, true))),
    el("span", { class: "altd-li" }, el("i", { class: "altd-sw", style: { background: "var(--chart-line)" } }), el("span", {}, t("suavizado", "smoothed")), el("b", {}, fmtPct(ls?.value ?? null, 1, lang, true))),
    el("span", { class: `altd-li pill ${ch.tone}`.trim() }, t(...ch.label)));
  chart.timeScale().fitContent();
}
