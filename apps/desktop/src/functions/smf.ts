// SMF — PersonalBB Second Measure: data feeds (docs/altd.md sections 5, 8 and 9). Worker: spend.py (/api/spend/...: public
// category panels — Census / FRED retail, Chicago Fed CARTS, Visa Spending Momentum, Stone IVS, IBGE PMC, BCB Pix — and
// the NY Fed income cohorts) and smfeeds.py (/api/smf/...: the licensed panel feeds the user imports, kept in their own
// SQLite file, or the synthetic DEMO feed). Tabs: Panels (y/y heatmap category x month, a chart of the panels picked in
// it, spending by income), Feeds (list, import with preview and column map, DEMO, delete), Observed (a brand's metrics by
// period, with breakouts), Product Mix (new sign-ups by plan as 100 % columns, the price table the classifier uses) and
// Cohorts (y/y and sales per 1,000 members by cohort). The pure parts (heat buckets, stacks, column map, period labels)
// are in smf-core.ts. A synthetic feed carries a DEMO banner on every tab that shows it.
import "./smf.css";
import { LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import { api, ApiError, post, qs } from "../api";
import { register } from "../command";
import { cssVar, onThemeChange } from "../design/theme";
import { big, bilingual, date, num, pct, t } from "../format";
import { numberKeys, tabsRow } from "../screen";
import { load, save, settings } from "../state";
import type { ExportData, StatusInfo, View } from "../types";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { withBar } from "./actbar";
import { makeChart } from "./charts";
import {
  CANON, MEMBER_CANON, NEEDS, REGIONS, TABS, cleanMap, cleanPoints, cohortCols, cohortGap, cohortLabel, defaultPanels, feedPeriodTypes,
  guessKind, heatBucket, heatRanges, heatScale, importParts, isAgg, isRegion, isTab, labelOf, lastValue, latestOf, memberDateNote, memberMap,
  missingFields, missingRequired, mixStack, monthLabel, needOf, notesOf, obsCols, obsGap, parseBandMap, parseTails, periodChoices, periodDate,
  periodLabel, pickBrand, pickFeed, previewGuess, reasonLabel, reasonRows, rebase100, sampleRows, secId, suggestMap, suggestMemberMap,
  tickerText, toTails, zipPoints, type DateGuess, type FeedKind, type Lang, type MemberFile, type MixPart, type Pt, type Region, type Tab,
} from "./smf-core";

type Json = Record<string, any>;
type Mode = "yoy" | "level";

const lang = (): Lang => (settings.lang === "en" ? "en" : "pt");
const arr = <T = Json>(x: unknown): T[] => (Array.isArray(x) ? (x as T[]) : []);
const obj = (x: unknown): Json => (x && typeof x === "object" && !Array.isArray(x) ? (x as Json) : {});
const str = (x: unknown): string => (x == null ? "" : String(x));
const isNum = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const num0 = (x: unknown): number | null => (isNum(x) ? x : null);
const isAbort = (e: unknown) => (e as { name?: string } | null)?.name === "AbortError";
const msgOf = (e: unknown) => bilingual(e instanceof Error ? e.message : String(e));
/** A growth decimal as "+4.2%". */
const sp = (x: number | null | undefined, d = 1) => (x == null || !Number.isFinite(x) ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
/** A level: compact when large. */
const lvl = (x: number) => (Math.abs(x) >= 10_000 ? big(x, 1) : num(x, Math.abs(x) >= 100 ? 0 : 2));
const signCls = (x: unknown) => (isNum(x) ? (x > 0 ? "up" : x < 0 ? "down" : "") : "");
const fileName = (s: string) => s.replace(/[^\w.-]+/g, "_");

const TAB_NAMES: Record<Tab, [string, string]> = {
  PANELS: ["Painéis", "Panels"], FEEDS: ["Feeds", "Feeds"], OBSERVED: ["Observado", "Observed"],
  MIX: ["Mix de produtos", "Product Mix"], COHORTS: ["Coortes", "Cohorts"],
};

/** Line colours (token names) in the order lines take them; cohorts keep a colour of their own. */
const SERIES = ["--series-2", "--series-4", "--series-3", "--series-8", "--series-7", "--series-6", "--series-5", "--series-1"] as const;
const MIX_COLORS = ["--series-4", "--series-3", "--series-2", "--series-8", "--series-7", "--series-6", "--series-5", "--series-1"] as const;
const COHORT_COLOR: Record<string, string> = {
  low: "--series-8", middle: "--series-2", mid: "--series-2", high: "--series-4", online: "--series-6", in_store: "--series-3",
  instore: "--series-3", new: "--series-3", returning: "--series-7", total: "--series-1", all: "--series-1",
};

/** Colours for cohort keys: their own when they have one (once), the free line colours for the rest. */
function colorsFor(keys: readonly string[]): string[] {
  const used = new Set<string>();
  const own = keys.map((k) => {
    const c = COHORT_COLOR[k.toLowerCase()];
    if (!c || used.has(c)) return "";
    used.add(c);
    return c;
  });
  return own.map((c, i) => {
    if (c) return c;
    const free: string = SERIES.find((x) => !used.has(x)) ?? SERIES[i % SERIES.length];
    used.add(free);
    return free;
  });
}

// ---------------------------------------------------------------- preferences (one object per user, not per panel)

interface Prefs {
  tab?: string; region?: string; months?: number; mode?: Mode; years?: number; panels?: Record<string, string[]>; sector?: string;
  real?: boolean; feed?: string; brand?: string; mixBrand?: string; period?: string; breakout?: string; metric?: string;
  obsMode?: Mode; country?: string; dim?: string; cperiod?: string; recent?: string[];
}
const PREFS = "pbb.smf";
const prefs = (): Prefs => obj(load<unknown>(PREFS, {})) as Prefs;
const setPref = (p: Partial<Prefs>) => save(PREFS, { ...prefs(), ...p });

// ---------------------------------------------------------------- answers kept for 5 minutes (re-renders reuse them)

const TTL = 5 * 60_000;
const memo = new Map<string, { at: number; data: unknown }>();

/** GET through api() with the view's signal (shared flight, retry, last good copy), the answer kept for TTL so a choice
 *  in the toolbar re-renders without asking the worker again. Writes drop what they change (forget). */
async function get<T = Json>(v: View, path: string, timeoutMs?: number): Promise<T> {
  const hit = memo.get(path);
  if (hit && Date.now() - hit.at < TTL) return hit.data as T;
  const data = await api<T>(path, { signal: v.signal, timeoutMs });
  memo.delete(path);
  memo.set(path, { at: Date.now(), data });
  if (memo.size > 80) memo.delete(memo.keys().next().value!);
  return data;
}
const forget = (prefix: string) => { for (const k of [...memo.keys()]) if (k.startsWith(prefix)) memo.delete(k); };
/** A request whose failure only hides a part of the page (an abort still ends the render). */
const soft = <T>(p: Promise<T>): Promise<T | null> => p.catch((e) => { if (isAbort(e)) throw e; return null; });

// ---------------------------------------------------------------- parts of a page painted again in place

interface Scope { v: View; dispose(): void }

/** A child of the view for one part of the page: its own abort signal and disposers (charts, theme listeners), both
 *  ended when the part is painted again or the panel moves on. */
function scope(v: View): Scope {
  const ctrl = new AbortController();
  const fns: (() => void)[] = [];
  const sv = Object.create(v) as View;
  Object.defineProperty(sv, "signal", { value: ctrl.signal });
  sv.onDispose = (fn) => { if (ctrl.signal.aborted) { try { fn(); } catch { /* already gone */ } } else fns.push(fn); };
  const dispose = () => {
    ctrl.abort();
    v.signal.removeEventListener("abort", dispose);
    for (const fn of fns.splice(0)) { try { fn(); } catch { /* a part's cleanup is not the panel's */ } }
  };
  if (v.signal.aborted) ctrl.abort();
  else { v.signal.addEventListener("abort", dispose, { once: true }); v.onDispose(dispose); }
  return { v: sv, dispose };
}

interface Slot { el: HTMLElement; paint(fn: (sv: View, host: HTMLElement) => void | Promise<void>): void }

/** A box of the page whose content is painted again (a chart after a toggle) without rebuilding the page. */
function slot(v: View, cls = ""): Slot {
  const host = el("div", { class: `smf-slot ${cls}`.trim() });
  let cur: Scope | null = null;
  return {
    el: host,
    paint(fn) {
      if (v.signal.aborted) return;
      cur?.dispose();
      const sc = (cur = scope(v));
      host.replaceChildren();
      const fail = (e: unknown) => { if (!sc.v.signal.aborted && !isAbort(e)) host.replaceChildren(errBox(e)); };
      try { Promise.resolve(fn(sc.v, host)).catch(fail); } catch (e) { fail(e); }
    },
  };
}

// ---------------------------------------------------------------- small pieces

const errBox = (e: unknown) => el("div", { class: "err", role: "alert" }, el("strong", {}, t("Erro", "Error")), el("div", {}, msgOf(e)));
/** An error with the worker's whole "pt / en" message under the UI language's half (an import error lists fields there). */
function fullErr(e: unknown): HTMLElement {
  const short = msgOf(e);
  const raw = str(obj(obj(e).body).error) || (e instanceof Error ? e.message : String(e));
  return el("div", { class: "err", role: "alert" }, el("strong", {}, t("Erro", "Error")), el("div", {}, short),
    raw && raw !== short ? el("div", { class: "smf-hint" }, raw) : null);
}
const wait = (text = t("Carregando…", "Loading…")) => el("div", { class: "smf-wait", "aria-busy": "true" }, text);
const cap = (text: string) => el("span", { class: "cap" }, text);
const hint = (text: string) => el("div", { class: "smf-hint" }, text);
const emptyBox = (text: string) => el("div", { class: "smf-empty" }, text);
/** Clipboard and editing keys stay in a text field (the panel would copy its table on Ctrl+C). */
const guardKeys = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && /^[acvxyz]$/i.test(e.key)) e.stopPropagation(); };

/** Segmented control: `items` [key, label, tooltip?]; the pressed one follows the click before `pick` runs. */
function seg<K extends string>(items: readonly (readonly [K, string, string?])[], on: string, pick: (k: K) => void, title: string): HTMLElement {
  const box = el("div", { class: "seg sm", role: "group", title, "aria-label": title });
  for (const [k, label, tip] of items) {
    box.append(el("button", {
      type: "button", class: k === on ? "on" : "", "data-k": k, title: tip, "aria-pressed": String(k === on),
      onclick: () => {
        box.querySelectorAll<HTMLButtonElement>(":scope > button").forEach((b) => {
          const yes = b.dataset.k === k;
          b.classList.toggle("on", yes);
          b.setAttribute("aria-pressed", String(yes));
        });
        pick(k);
      },
    }, label));
  }
  return box;
}

function choose(opts: readonly (readonly [string, string])[], value: string, change: (x: string) => void, title: string, cls = ""): HTMLSelectElement {
  return el("select", { class: `field sm ${cls}`.trim(), title, "aria-label": title, onchange: (e: Event) => change((e.target as HTMLSelectElement).value) },
    ...opts.map(([k, label]) => el("option", { value: k, selected: k === value }, label)));
}

/** A card: title (and marks) at the left of its header, tools at the right, then the body. */
function card(title: (Node | string | null | false)[], tools: (Node | string | null | false)[], ...body: (Node | null | false | undefined)[]) {
  return el("section", { class: "card smf-card" },
    el("div", { class: "card-h smf-h" }, el("span", { class: "smf-ht" }, ...title), tools.some(Boolean) ? el("span", { class: "smf-tools" }, ...tools) : null),
    ...body);
}

const demoBanner = () => el("div", { class: "note warn smf-demo", role: "status" },
  el("b", {}, "DEMO"), ` - ${t("dados sintéticos, não são transações reais", "synthetic data, not real transactions")}`);
const fixtureBadge = () => el("span", { class: "badge fixture", title: t("Resposta de teste do worker (modo fixtures), não dados reais", "A test answer of the worker (fixtures mode), not real data") },
  t("dados de fixture", "fixture data"));

function notesBox(notes: unknown, lg: Lang): HTMLElement | null {
  const ns = notesOf(notes, lg);
  return ns.length ? el("ul", { class: "smf-notes" }, ...ns.map((x) => el("li", {}, x))) : null;
}

const sourceNames = (sources: unknown, lg: Lang) =>
  [...new Set(arr<Json>(sources).filter((s) => s && typeof s === "object").map((s) => labelOf(s.label, lg) || str(s.id)).filter(Boolean))].join(" · ");

function sourcesLine(sources: unknown, lg: Lang): HTMLElement | null {
  const list = arr<Json>(sources).filter((s) => s && typeof s === "object" && (s.label != null || s.id != null));
  if (!list.length) return null;
  return el("div", { class: "smf-src" }, cap(t("Fontes", "Sources")), ...list.map((s) => {
    const name = labelOf(s.label, lg) || str(s.id);
    const tip = [s.fetched_at ? `${t("baixado", "fetched")} ${date(str(s.fetched_at))}` : "", s.stale ? t("cópia antiga (fonte fora do ar)", "stale copy (source down)") : ""].filter(Boolean).join(" · ");
    return el("span", { class: "smf-srci", title: tip || undefined },
      s.url ? el("a", { href: str(s.url), target: "_blank", rel: "noopener noreferrer" }, name) : name,
      s.stale ? el("span", { class: "badge stale" }, t("antiga", "stale")) : null);
  }));
}

function status(source: string, o: { fixture?: boolean; synthetic?: boolean; stale?: boolean; base?: string; event?: string | null } = {}): StatusInfo {
  const s: StatusInfo = { source, base: o.base, event: o.event ?? undefined };
  if (o.synthetic) return { ...s, badge: "fixture", badgeText: "DEMO" };
  if (o.fixture) return { ...s, badge: "fixture", badgeText: "FIXTURE" };
  if (o.stale) return { ...s, badge: "stale", badgeText: t("cópia antiga", "stale copy") };
  return s;
}

const kpi = (label: string, value: string, cls = "", title?: string) =>
  el("div", { class: "kpi", title }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}`.trim() }, value));

// ---------------------------------------------------------------- line chart

interface Line { name: string; color: string; pts: Pt[]; dashed?: boolean; title?: string }

/** Runs `build` once `box` is in the page (a chart needs its size); gives up when the view or part is gone. */
function mount(v: View, box: HTMLElement, build: () => void, tries = 600) {
  if (v.signal.aborted) return;
  if (box.isConnected) { build(); return; }
  if (tries > 0) requestAnimationFrame(() => mount(v, box, build, tries - 1));
}

/** Lines on one axis (makeChart: theme frame, auto size, disposed with the view). The legend shows each line's value
 *  under the crosshair, else its last one. `color` is a token name, read again on a theme change. */
function lineChart(v: View, lines: Line[], o: { fmt: (x: number) => string; height?: number; zero?: boolean }): HTMLElement {
  const box = el("div", { class: "chart-box" });
  const vals = lines.map(() => el("b", { class: "smf-lv" }));
  const legend = el("div", { class: "chart-legend smf-legend" }, ...lines.map((l, i) =>
    el("span", { class: "smf-li", title: l.title ?? l.name },
      el("i", { class: `smf-sw${l.dashed ? " dash" : ""}`, style: { background: `var(${l.color})` } }), el("span", {}, l.name), vals[i])));
  const wrap = el("div", { class: "smf-chart", style: { height: `${o.height ?? 260}px` } }, el("div", { class: "chart-wrap" }, legend, box));
  mount(v, box, () => {
    const chart = makeChart(v, box);
    chart.applyOptions({ localization: { priceFormatter: o.fmt } });  // the axis uses the chart's formatter, not the series'
    const priceFormat = { type: "custom" as const, formatter: o.fmt, minMove: 0.0001 };
    const made: ISeriesApi<"Line">[] = lines.map((l) => {
      const s = chart.addSeries(LineSeries, { color: cssVar(l.color), lineWidth: 2, lineStyle: l.dashed ? 2 : 0, priceFormat, priceLineVisible: false });
      s.setData(l.pts.map(([d, x]) => (x == null ? { time: d as Time } : { time: d as Time, value: x })));
      return s;
    });
    const zero = o.zero && made[0]
      ? made[0].createPriceLine({ price: 0, color: cssVar("--border-strong"), lineWidth: 1, lineStyle: 0, axisLabelVisible: false, title: "" })
      : null;
    const last = lines.map((l) => lastValue(l.pts)?.value ?? null);
    const show = (xs: (number | null)[]) => xs.forEach((x, i) => { vals[i].textContent = x == null ? "" : o.fmt(x); });
    show(last);
    chart.subscribeCrosshairMove((p) => {
      if (!p.time) return show(last);
      show(made.map((s) => {
        const d: unknown = p.seriesData.get(s);
        const x = d && typeof d === "object" ? (d as { value?: unknown }).value : null;
        return isNum(x) ? x : null;
      }));
    });
    chart.timeScale().fitContent();
    v.onDispose(onThemeChange(() => {
      made.forEach((s, i) => s.applyOptions({ color: cssVar(lines[i].color) }));
      zero?.applyOptions({ color: cssVar("--border-strong") });
    }));
  });
  return wrap;
}

// ---------------------------------------------------------------- the page frame

interface Page {
  v: View; lang: Lang; tab: Tab; region: Region;
  /** The toolbar row under the tabs (the page fills it). */
  row: HTMLElement;
  /** The page; render puts it in the panel when the page function returns. */
  root: HTMLElement;
  /** Render again (after a toolbar choice was saved in the preferences). */
  rerender(): void;
  go(tab: Tab, region?: Region): void;
}
interface Out { status: StatusInfo; export?: () => ExportData }

/** Scroll position per panel and tab, so a re-render after a toolbar choice keeps the place. */
const scrolls = new Map<string, number>();
function keepScroll(v: View, tab: Tab, root: HTMLElement) {
  const key = `${v.panelId}:${tab}`;
  const top = scrolls.get(key) ?? 0;
  if (top > 0) {
    root.scrollTop = top;
    requestAnimationFrame(() => { if (root.isConnected && root.scrollTop < top) root.scrollTop = top; });
  }
  root.addEventListener("scroll", () => scrolls.set(key, root.scrollTop), { passive: true });
}

const tickerBtn = (p: Page, sec: string) => el("button", {
  type: "button", class: "smf-tk", title: t(`Abrir ${sec} ALTD (dados alternativos da empresa)`, `Open ${sec} ALTD (company alternative data)`),
  onclick: (e: Event) => { e.stopPropagation(); p.v.run(`${sec} ALTD`); },
}, tickerText(sec));

// ---------------------------------------------------------------- Panels: category spend

const BASIS: Record<string, [string, string, string, string]> = {
  survey: ["pesquisa", "survey", "Pesquisa com o varejo (Census, IBGE): vendas declaradas pelas empresas, não dados de cartão", "Survey of retailers (Census, IBGE): sales reported by firms, not card data"],
  card: ["cartão", "card", "Índice feito com transações de cartão agregadas (Visa, Stone)", "Index built from aggregate card transactions (Visa, Stone)"],
  card_nowcast: ["nowcast de cartão", "card nowcast", "Estimativa antecipada que usa dados de cartão (Chicago Fed CARTS), não uma medição", "Early estimate that uses card data (Chicago Fed CARTS), not a measurement"],
  payments: ["pagamentos", "payments", "Pagamentos Pix recebidos por empresas (BCB)", "Pix payments received by businesses (BCB)"],
  receipts: ["recibos", "receipts", "Painel de recibos de compra dos consumidores (Numerator), não cartão", "Consumer purchase-receipt panel (Numerator), not cards"],
};
function basisChip(b: unknown): HTMLElement | null {
  const k = str(b);
  if (!k) return null;
  const x = BASIS[k];
  return el("span", { class: `pill smf-basis b-${k.replace(/[^a-z_]/gi, "")}`, title: x ? t(x[2], x[3]) : k }, x ? t(x[0], x[1]) : k);
}

const SECTORS: Record<string, [string, string]> = { retail: ["Varejo", "Retail"], food: ["Alimentação", "Food"], gas: ["Combustível", "Gasoline"] };
const sectorLabel = (s: string) => (SECTORS[s] ? t(...SECTORS[s]) : s);
const bucketClass = (b: number | null) => (b == null ? "na" : b === 0 ? "z" : b > 0 ? `p${b}` : `n${-b}`);
const cellPct = (x: number) => `${x > 0 ? "+" : ""}${num(x * 100, 1)}`;

function heatLegend(scale: number): HTMLElement {
  const f = (x: number) => `${num(x * 100, 1)}%`;
  const range = (lo: number, hi: number) => (!Number.isFinite(hi) ? `> ${f(lo)}` : !Number.isFinite(lo) ? `< ${f(hi)}` : `${f(lo)} … ${f(hi)}`);
  return el("span", { class: "smf-hl", title: t("Escala de cores da variação anual", "Colour scale of the year-on-year change") },
    el("span", {}, `−${num(scale * 100, 0)}%`),
    ...heatRanges(scale).map((r) => el("i", { class: `smf-hc ${bucketClass(r.b)}`, title: range(r.lo, r.hi) })),
    el("span", {}, `+${num(scale * 100, 0)}%`));
}

/** The income band definition as the worker sends it: text, [pt, en], {pt, en} or {band: [min, max] | text}. */
function bandDef(x: unknown, lg: Lang): HTMLElement | null {
  if (x == null) return null;
  let text = labelOf(x, lg);
  if (!text && typeof x === "object" && !Array.isArray(x)) {
    text = Object.entries(x as Json).map(([k, val]) => {
      const txt = Array.isArray(val) && val.every((y) => y == null || typeof y === "number")
        ? val.map((y) => (y == null ? "…" : num(y as number, 0))).join("–") : labelOf(val, lg);
      return `${cohortLabel(k, lg)}: ${txt}`;
    }).join(" · ");
  }
  return text ? el("div", { class: "smf-hint" }, el("b", {}, t("Faixas de renda", "Income bands")), `: ${text}`) : null;
}

async function panelsPage(p: Page): Promise<Out> {
  const { v, lang: lg, region } = p;
  const P = prefs();
  const months = P.months === 25 ? 25 : 13;
  p.row.append(
    cap(t("Região", "Region")),
    seg(REGIONS.map((r) => [r, r, r === "US" ? t("Estados Unidos", "United States") : t("Brasil", "Brazil")] as const), region,
      (r) => { setPref({ region: r }); p.go("PANELS", r); }, t("Região", "Region")),
    cap(t("Mapa", "Heatmap")),
    seg([["13", t("13 meses", "13 months")], ["25", t("25 meses", "25 months")]] as const, String(months),
      (m) => { setPref({ months: Number(m) }); p.rerender(); }, t("Meses no mapa de calor", "Months in the heatmap")),
  );
  const [hm, cat] = await Promise.all([
    get(v, `/api/spend/heatmap?${qs({ region, months })}`, 120_000),
    soft(get(v, "/api/spend/catalog", 60_000)),
  ]);
  const mlist = arr<unknown>(hm.months).map(str);
  const rows = arr<Json>(hm.rows).filter((r) => r && typeof r === "object" && r.id != null);
  const scale = heatScale(rows.flatMap((r) => [...arr<unknown>(r.yoy), latestOf(r)]));
  const ids = rows.map((r) => str(r.id));
  const catPanels = arr<Json>(cat?.panels).filter((x) => x && x.id != null && (str(x.region).toUpperCase() === region || str(x.id).startsWith(`${region}.`)));
  const names = new Map<string, string>();
  for (const x of catPanels) names.set(str(x.id), labelOf(x.label, lg) || str(x.id));
  for (const r of rows) names.set(str(r.id), labelOf(r.label, lg) || str(r.id));
  const nameOf = (id: string) => names.get(id) ?? id;
  let sel = arr<unknown>(P.panels?.[region]).filter((x): x is string => typeof x === "string" && names.has(x)).slice(0, SERIES.length);
  if (!sel.length) sel = defaultPanels(ids);
  let mode: Mode = P.mode === "level" ? "level" : "yoy";
  let years = [2, 5, 10].includes(Number(P.years)) ? Number(P.years) : 5;
  const colorOf = (id: string) => SERIES[Math.max(0, sel.indexOf(id)) % SERIES.length];

  // heatmap: panel x month, the latest y/y emphasised, click a row to chart it
  const trs = new Map<string, HTMLTableRowElement>();
  const markRows = () => trs.forEach((tr, id) => {
    const on = sel.includes(id);
    tr.classList.toggle("smf-on", on);
    tr.setAttribute("aria-selected", String(on));
    const dot = tr.querySelector<HTMLElement>(".smf-dot");
    if (dot) dot.style.background = on ? `var(${colorOf(id)})` : "";
  });
  const toggle = (id: string) => {
    if (sel.includes(id)) sel = sel.filter((x) => x !== id);
    else if (sel.length >= SERIES.length) { toast(t(`No máximo ${SERIES.length} painéis no gráfico`, `At most ${SERIES.length} panels on the chart`)); return; }
    else sel = [...sel, id];
    setPref({ panels: { ...(prefs().panels ?? {}), [region]: sel } });
    markRows();
    paintChart();
  };
  // categories in the worker's order (rows come grouped by category), labelled from the answer or the catalogue
  const cats = new Map<string, string>();
  for (const c of [...arr<Json>(hm.categories), ...arr<Json>(cat?.categories)]) {
    if (c && c.id != null && !cats.has(str(c.id))) cats.set(str(c.id), labelOf(c.label, lg) || str(c.id));
  }
  const BREADTH = t("Amplitude, não crescimento: (índice − 100) / 100, a parcela de consumidores gastando mais que há um ano acima do neutro",
    "Breadth, not growth: (index − 100) / 100, the share of consumers spending more than a year ago above neutral");
  const heatRow = (r: Json): HTMLTableRowElement => {
    const id = str(r.id), name = nameOf(id);
    const ys = arr<unknown>(r.yoy);
    const latest = latestOf(r);
    const breadth = r.measure === "breadth";
    const prov = str(r.provisional_from), now = str(r.nowcast_from);
    const secs = [...new Set(arr<unknown>(r.tickers).map((x) => secId(x, region)).filter(Boolean))];
    const err = r.error != null ? msgOf(labelOf(r.error, lg) || str(r.error)) : "";
    const cell = (x: unknown, ym: string, when: string, cls = "") => {
      const mark = now && ym && ym >= now ? "nowcast" : prov && ym && ym >= prov ? "prov" : "";
      const tip = [name, when, `${breadth ? t("amplitude", "breadth") : t("a/a", "y/y")} ${isNum(x) ? sp(x) : "—"}`,
        mark === "nowcast" ? t("estimativa (nowcast)", "estimate (nowcast)") : mark === "prov" ? t("provisório", "provisional") : ""].filter(Boolean).join(" · ");
      return el("td", { class: `n smf-hc ${bucketClass(heatBucket(x, scale))} ${mark} ${cls}`.replace(/\s+/g, " ").trim(), title: tip }, isNum(x) ? cellPct(x) : "—");
    };
    const latestYm = str(r.latest_month);
    const tr = el("tr", { "data-id": id, onclick: () => toggle(id), title: t("Clique para pôr ou tirar do gráfico", "Click to add to or remove from the chart") },
      el("td", { class: `smf-lab${err ? " smf-err" : ""}`, title: err ? `${id} · ${err}` : id }, el("i", { class: "smf-dot" }), name,
        breadth ? el("span", { class: "smf-tag", title: BREADTH }, t("amplitude", "breadth")) : null,
        r.stale ? el("span", { class: "badge stale", title: t("Cópia antiga: a fonte não respondeu", "Stale copy: the source did not answer") }, t("antiga", "stale")) : null),
      el("td", {}, basisChip(r.basis)),
      ...mlist.map((m, i) => cell(ys[i], m, monthLabel(m, lg))),
      cell(latest, latestYm, `${t("último", "latest")}${latestYm ? ` (${monthLabel(latestYm, lg)})` : ""}`, "last"),
      el("td", { class: "smf-tks" }, ...secs.slice(0, 4).map((s) => tickerBtn(p, s)),
        secs.length > 4 ? el("span", { class: "smf-more", title: secs.slice(4).map(tickerText).join(", ") }, `+${secs.length - 4}`) : null));
    trs.set(id, tr);
    return tr;
  };
  const body: HTMLTableRowElement[] = [];
  let lastCat: string | null = null;
  for (const r of rows) {
    const c = str(r.category);
    if (c && c !== lastCat) body.push(el("tr", { class: "smf-grp" }, el("th", { colspan: String(mlist.length + 4), scope: "colgroup" }, el("span", {}, cats.get(c) ?? c))));
    lastCat = c;
    body.push(heatRow(r));
  }
  const tbl = el("table", { class: "grid smf-heat" },
    el("thead", {}, el("tr", {},
      el("th", {}, t("Painel", "Panel")), el("th", {}, t("Base", "Basis")),
      ...mlist.map((m) => el("th", { class: "n", title: m }, monthLabel(m, lg))),
      el("th", { class: "n last", title: t("Último dado de cada painel", "Each panel's latest reading") }, t("Último", "Latest")),
      el("th", {}, "Tickers"))),
    el("tbody", {}, ...body));
  markRows();
  const down = arr<Json>(hm.errors).filter((x) => x && x.id != null);
  const heatCard = card(
    [t("Gasto por categoria — variação anual (%)", "Category spend — year-on-year (%)"), hm.fixture ? fixtureBadge() : null],
    [rows.length ? heatLegend(scale) : null],
    rows.length ? el("div", { class: "smf-scrollx" }, tbl) : emptyBox(t("Sem painéis para esta região.", "No panels for this region.")),
    down.length ? el("div", { class: "note warn", title: down.map((x) => `${str(x.id)}: ${msgOf(labelOf(x.error, lg) || "—")}`).join("\n") },
      `${t("Sem resposta agora", "Not answering now")}: ${down.map((x) => nameOf(str(x.id))).join(", ")}`) : null,
    rows.length ? hint(t("Cada célula: % sobre o mesmo mês do ano anterior (amplitude nas linhas Visa); em itálico, meses provisórios ou estimados. A coluna Último é o dado mais recente de cada painel. Clique numa linha para traçá-la abaixo; um ticker abre ALTD.",
      "Each cell: % over the same month a year earlier (breadth on the Visa rows); in italics, provisional or estimated months. The Latest column is each panel's most recent reading. Click a row to chart it below; a ticker opens ALTD.")) : null,
  );

  // chart of the chosen panels (y/y or level)
  const chartSlot = slot(v);
  const selRow = el("div", { class: "smf-selrow" });
  const paintSel = () => {
    const free = [...names.keys()].filter((id) => !sel.includes(id));
    fill(selRow,
      ...sel.map((id) => el("button", { type: "button", class: "chip smf-selchip", title: t("Tirar do gráfico", "Remove from the chart"), onclick: () => toggle(id) },
        el("i", { class: "smf-sw", style: { background: `var(${colorOf(id)})` } }), nameOf(id), el("span", { class: "smf-x", "aria-hidden": "true" }, "×"))),
      free.length && sel.length < SERIES.length
        ? choose([["", t("Adicionar painel…", "Add panel…")] as const, ...free.map((id) => [id, nameOf(id)] as const)], "", (x) => { if (x) toggle(x); },
          t("Adicionar um painel ao gráfico", "Add a panel to the chart"), "smf-add")
        : null);
  };
  const paintChart = () => {
    paintSel();
    chartSlot.paint(async (sv, host) => {
      if (!sel.length) {
        host.append(emptyBox(t("Clique nas linhas do mapa (ou use “Adicionar painel”) para traçar os painéis.", "Click rows of the heatmap (or use “Add panel”) to chart panels.")));
        return;
      }
      host.append(wait());
      const d = await get(sv, `/api/spend/series?${qs({ ids: sel.join(","), growth: mode, years })}`, 90_000);
      if (sv.signal.aborted) return;
      const list = arr<Json>(d.series).filter((s) => s && s.id != null);
      const rebase = mode === "level" && list.length > 1;
      const lines: Line[] = list.map((s) => {
        const id = str(s.id);
        const pts = cleanPoints(s.values ?? s.points);
        const breadth = s.values_measure === "breadth";
        return { name: `${labelOf(s.label, lg) || nameOf(id)}${breadth ? ` (${t("amplitude", "breadth")})` : ""}`, color: colorOf(id), pts: rebase ? rebase100(pts) : pts,
                 title: [id, breadth ? BREADTH : "", labelOf(s.unit, lg), labelOf(s.source, lg)].filter(Boolean).join(" · ") };
      }).filter((l) => l.pts.some(([, x]) => x != null));
      const errs = arr<Json>(d.errors).filter((x) => x && typeof x === "object");
      host.replaceChildren(...[
        list.some((s) => s.fixture) ? el("div", {}, fixtureBadge()) : null,
        lines.length
          ? lineChart(sv, lines, { fmt: mode === "yoy" ? (x) => sp(x, 1) : rebase ? (x) => num(x, 1) : lvl, zero: mode === "yoy", height: 280 })
          : emptyBox(t("Os painéis escolhidos não têm pontos nesta janela.", "The chosen panels have no points in this window.")),
        rebase ? hint(t("Nível: cada painel em base 100 no primeiro ponto da janela (as unidades diferem).", "Level: each panel rebased to 100 at the first point of the window (units differ).")) : null,
        errs.length ? el("div", { class: "note warn" }, `${t("Sem dados", "No data")}: ${errs.map((x) => `${nameOf(str(x.id))} (${msgOf(labelOf(x.error, lg) || "—")})`).join("; ")}`) : null,
        notesBox(list.flatMap((s) => notesOf(s.notes, lg)), lg),
      ].filter((x): x is HTMLElement => !!x));
    });
  };
  const chartCard = card([t("Painéis escolhidos", "Chosen panels")], [
    seg([["yoy", t("A/A", "Y/Y"), t("Variação anual", "Year-on-year change")], ["level", t("Nível", "Level"), t("Nível da série", "Series level")]] as const, mode,
      (x) => { mode = x; setPref({ mode: x }); paintChart(); }, t("Variação anual ou nível", "Year-on-year or level")),
    seg([["2", t("2A", "2Y")], ["5", t("5A", "5Y")], ["10", t("10A", "10Y")]] as const, String(years),
      (x) => { years = Number(x); setPref({ years }); paintChart(); }, t("Anos no gráfico", "Years on the chart")),
  ], selRow, chartSlot.el);

  // spending by income (NY Fed EHI, US only)
  const coh = obj(arr(cat?.cohorts)[0]);
  const secNames = obj(coh.sector_labels);
  const secOpts = arr<unknown>(coh.sectors).map((s): [string, string] => (typeof s === "string" ? [s, labelOf(secNames[s], lg) || sectorLabel(s)]
    : [str(obj(s).id), labelOf(obj(s).label, lg) || sectorLabel(str(obj(s).id))])).filter(([k]) => !!k);
  const sectors: [string, string][] = secOpts.length ? secOpts : ["retail", "food", "gas"].map((s): [string, string] => [s, sectorLabel(s)]);
  let sector = sectors.some(([k]) => k === P.sector) ? str(P.sector) : sectors[0][0];
  let real = P.real === true;
  const ehiSlot = slot(v);
  const paintEhi = () => ehiSlot.paint(async (sv, host) => {
    host.append(wait());
    const d = await get(sv, `/api/spend/cohorts?${qs({ sector, real: real ? 1 : 0 })}`, 90_000);
    if (sv.signal.aborted) return;
    const ser = arr<Json>(d.series).filter((s) => s && typeof s === "object");
    const colors = colorsFor(ser.map((s) => str(s.band)));
    const lines: Line[] = ser.map((s, k) => ({ name: labelOf(s.label, lg) || cohortLabel(s.band, lg), color: colors[k], pts: cleanPoints(s.points) }))
      .filter((l) => l.pts.some(([, x]) => x != null));
    host.replaceChildren(...[
      d.fixture ? el("div", {}, fixtureBadge()) : null,
      lines.length ? lineChart(sv, lines, { fmt: (x) => sp(x, 1), zero: true, height: 240 }) : emptyBox(t("Sem dados para este setor.", "No data for this sector.")),
      bandDef(d.band_def ?? coh.band_def, lg),
      hint(`${t("Fonte", "Source")}: ${labelOf(d.source, lg) || "NY Fed EHI"}${d.through ? ` · ${t("até", "through")} ${date(str(d.through))}` : ""} · ${t("variação anual", "year-on-year change")} · ${real ? t("real (descontada a inflação)", "real (inflation-adjusted)") : t("nominal", "nominal")}`),
      // the band definition is shown above; the notes repeat it
      notesBox(notesOf(d.notes, lg).filter((n) => !(typeof d.band_def === "string" && d.band_def && n.includes(d.band_def))), lg),
    ].filter((x): x is HTMLElement => !!x));
  });
  const ehiCard = region === "US"
    ? card([t("Gasto por faixa de renda (NY Fed EHI)", "Spending by income band (NY Fed EHI)")], [
        choose(sectors, sector, (x) => { sector = x; setPref({ sector: x }); paintEhi(); }, t("Setor", "Sector")),
        seg([["0", t("Nominal", "Nominal")], ["1", t("Real", "Real"), t("Descontada a inflação", "Inflation-adjusted")]] as const, real ? "1" : "0",
          (x) => { real = x === "1"; setPref({ real }); paintEhi(); }, t("Nominal ou real", "Nominal or real")),
      ], ehiSlot.el)
    : el("div", { class: "note info smf-line" }, t("Gasto por faixa de renda: só EUA (NY Fed EHI).", "Spending by income band: US only (NY Fed EHI)."),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => { setPref({ region: "US" }); p.go("PANELS", "US"); } }, t("Ver EUA", "Show US")));

  fill(p.root, heatCard, chartCard, ehiCard, notesBox(hm.notes, lg), sourcesLine(hm.sources, lg));
  paintChart();
  if (region === "US") paintEhi();
  return {
    status: status(sourceNames(hm.sources, lg) || "spend", { fixture: !!hm.fixture, stale: arr<Json>(hm.sources).some((s) => s?.stale),
      base: `${region} · ${months} ${t("meses", "months")}`, event: mlist[mlist.length - 1] ?? null }),
    export: () => ({
      name: `smf_heatmap_${region}`,
      header: ["id", t("painel", "panel"), t("base", "basis"), ...mlist, t("último", "latest"), "tickers"],
      rows: rows.map((r) => [str(r.id), nameOf(str(r.id)), str(r.basis), ...mlist.map((_, i) => num0(arr<unknown>(r.yoy)[i])), latestOf(r),
        arr<unknown>(r.tickers).map(str).join(" ")]),
    }),
  };
}

// ---------------------------------------------------------------- feeds: the feed and brand a page shows

interface FeedCtx { feeds: Json[]; feed: Json; id: string; brands: Json[]; brand: string | null; brandRow: Json | null; ticker: string; synthetic: boolean }

/** Feed and brand selects in the toolbar (saved choices first) over the feeds that are ready; null when there is no
 *  feed at all, "busy" when the only ones are still being imported. */
async function feedCtx(p: Page, brandKey: "brand" | "mixBrand", prefer?: RegExp): Promise<FeedCtx | "busy" | null> {
  const d = await get(p.v, "/api/smf/feeds", 60_000);
  const all = arr<Json>(d.feeds).filter((f) => f && typeof f === "object" && f.id != null);
  const feeds = all.filter((f) => f.state == null || f.state === "ready");
  if (!feeds.length) return all.length ? "busy" : null;
  const P = prefs();
  const feed = pickFeed(feeds, P.feed) ?? feeds[0];
  const id = str(feed.id);
  const b = await get(p.v, `/api/smf/brands?${qs({ feed: id })}`, 60_000);
  const brands = arr<Json>(b.brands).filter((x) => x && typeof x.brand === "string" && x.brand);
  const brand = pickBrand(brands, brandKey === "brand" ? P.brand : P.mixBrand, prefer);
  const saveBrand = (x: string) => setPref(brandKey === "brand" ? { brand: x } : { mixBrand: x });
  const tick = (x: Json) => (x.ticker ? tickerText(secId(x.ticker, "US")) : "");
  p.row.append(
    cap("Feed"),
    choose(feeds.map((f) => {
      const nm = str(f.name) || str(f.id);
      return [str(f.id), `${nm}${f.synthetic && !/^DEMO\b/i.test(nm) ? " · DEMO" : ""}`] as const;
    }), id,
      (x) => { setPref({ feed: x }); p.rerender(); }, t("Feed de painel", "Panel feed"), "smf-fsel"),
    cap(t("Marca", "Brand")),
    brands.length
      ? choose(brands.map((x) => [str(x.brand), tick(x) ? `${x.brand} (${tick(x)})` : str(x.brand)] as const), brand ?? "",
        (x) => { saveBrand(x); p.rerender(); }, t("Marca", "Brand"), "smf-bsel")
      : el("span", { class: "smf-hint" }, t("sem marcas", "no brands")),
  );
  const row = brands.find((x) => x.brand === brand) ?? null;
  return { feeds, feed, id, brands, brand, brandRow: row, ticker: row?.ticker ? secId(row.ticker, "US") : "",
           synthetic: !!feed.synthetic || /^DEMO\b/i.test(str(feed.name)) };
}

const feedStatus = (fc: FeedCtx, o: { fixture?: boolean; event?: string | null; base?: string } = {}) =>
  status([str(fc.feed.name) || fc.id, str(fc.feed.vendor)].filter(Boolean).join(" · "), { synthetic: fc.synthetic, ...o });

/** POST /api/smf/demo: the synthetic DEMO feed (the worker makes it), then `then` while the view is still there. */
async function makeDemo(v: View, btn: HTMLButtonElement | null, then: () => void) {
  if (btn) btn.disabled = true;
  try {
    const d = await post<Json>("/api/smf/demo", {}, {}, { timeoutMs: 300_000 });
    forget("/api/smf/");
    const id = obj(d?.feed).id ?? (typeof d?.feed === "string" || typeof d?.feed === "number" ? d.feed : d?.id);
    if (id != null) setPref({ feed: str(id) });
    toast(t("Feed DEMO criado: dados sintéticos, não são transações reais", "DEMO feed created: synthetic data, not real transactions"), 5000);
    if (!v.signal.aborted) then();
  } catch (e) {
    toast(`${t("Falha ao criar o feed DEMO", "Could not create the DEMO feed")}: ${msgOf(e)}`, 6000);
  } finally {
    if (btn?.isConnected) btn.disabled = false;
  }
}

function noFeeds(p: Page, what: string, busy = false): Out {
  if (busy) {
    fill(p.root, el("div", { class: "empty smf-nofeed" },
      el("div", {}, t(`${what}: um feed ainda está sendo importado.`, `${what}: a feed is still being imported.`)),
      hint(t("Abra esta aba de novo quando a importação terminar (a aba Feeds mostra o andamento).", "Open this tab again when the import finishes (the Feeds tab shows its state).")),
      el("div", { class: "ex" }, el("button", { type: "button", class: "btn sm", onclick: () => { forget("/api/smf/"); p.rerender(); } }, t("Tentar de novo", "Try again")),
        el("button", { type: "button", class: "btn sm", onclick: () => p.go("FEEDS") }, t("Ver feeds", "Show feeds")))));
    return { status: status(t("importação em andamento", "import running")) };
  }
  const demo: HTMLButtonElement = el("button", { type: "button", class: "btn sm primary", onclick: () => void makeDemo(p.v, demo, () => p.rerender()) },
    t("Criar feed DEMO", "Create DEMO feed"));
  fill(p.root, el("div", { class: "empty smf-nofeed" },
    el("div", {}, t(`${what}: nenhum feed de painel ainda.`, `${what}: no panel feed yet.`)),
    hint(t("Dados de cartão por empresa não são gratuitos. Importe um feed licenciado (aba Feeds) ou crie o feed DEMO, com dados sintéticos, para conhecer as telas.",
      "Company-level card data is not free. Import a licensed feed (Feeds tab) or create the DEMO feed, with synthetic data, to try the screens.")),
    el("div", { class: "ex" }, demo, el("button", { type: "button", class: "btn sm", onclick: () => p.go("FEEDS") }, t("Importar um feed", "Import a feed")))));
  return { status: status(t("sem feed", "no feed")) };
}

function noBrand(p: Page, fc: FeedCtx): Out {
  fill(p.root, fc.synthetic ? demoBanner() : null, el("div", { class: "empty" }, t("Este feed não tem marcas com dados.", "This feed has no brand with data.")));
  return { status: feedStatus(fc) };
}

/** Product Mix on a vendor-aggregates feed: the mix classifies each new sign-up's first charge, which only a transaction
 *  feed has (the worker refuses the others), so the page says that instead of asking for plan prices that cannot help. */
function aggMix(p: Page, fc: FeedCtx): Out {
  fill(p.root, fc.synthetic ? demoBanner() : null, el("div", { class: "empty smf-nofeed" },
    el("div", {}, t("O mix de produtos precisa de um feed de transações.", "Product mix needs a transaction-level feed.")),
    hint(t("Este feed traz agregados do fornecedor (panel_agg): não tem a primeira cobrança de cada nova assinatura para classificar por plano. Escolha um feed de transações acima ou importe um (panel_txn).",
      "This feed holds vendor aggregates (panel_agg): it has no first charge of each new sign-up to classify by plan. Pick a transaction feed above or import one (panel_txn).")),
    el("div", { class: "ex" }, el("button", { type: "button", class: "btn sm", onclick: () => p.go("FEEDS") }, t("Ver feeds", "Show feeds")))));
  return { status: feedStatus(fc, { base: t("agregados", "aggregates") }) };
}

/** The worker's refusal of a page's request (400 / 404: a period or breakout the feed cannot give, a brand it lacks):
 *  its message, which the page shows in place of its charts so the toolbar's other choices stay at hand; null for
 *  anything else (offline, timeout, 5xx, a busy worker), which the panel's error with Retry handles. */
const refusal = (e: unknown): string | null =>
  (e instanceof ApiError && e.kind === "http" && (e.status === 400 || e.status === 404) ? msgOf(e) : null);

function refusedPage(p: Page, fc: FeedCtx, why: string, base: string, tip?: string): Out {
  fill(p.root, fc.synthetic ? demoBanner() : null,
    el("div", { class: "note warn", role: "alert" }, why),
    hint(tip ?? t("Escolha outro período ou outra opção na barra acima.", "Pick another period or option in the bar above.")));
  return { status: feedStatus(fc, { base }) };
}

/** The period control's tooltip: an aggregates feed names the periods the selected brand's (or feed's) rows come in. */
function periodTip(feed: unknown, brand?: unknown): string {
  const types = isAgg(feed) ? feedPeriodTypes(feed, brand) : [];
  if (!types.length) return t("Período", "Period");
  const own = brand != null && feedPeriodTypes({ brands: (feed as Json | null)?.brands }, brand).length > 0;
  return own
    ? t(`Período (as linhas desta marca vêm em ${types.join(", ")})`, `Period (this brand's rows come in ${types.join(", ")})`)
    : t(`Período (o feed de agregados vem em ${types.join(", ")})`, `Period (the aggregates feed comes in ${types.join(", ")})`);
}

// ---------------------------------------------------------------- Feeds: list, DEMO, import

function feedsTable(p: Page, feeds: Json[], refresh: () => void): HTMLTableElement {
  const lg = p.lang;
  const del = async (r: Json, btn: HTMLButtonElement) => {
    const name = str(r.name) || str(r.id);
    if (!confirm(t(`Apagar o feed “${name}” e todas as suas linhas? Não dá para desfazer.`, `Delete the feed “${name}” and all its rows? This cannot be undone.`))) return;
    btn.disabled = true;
    try {
      await post(`/api/smf/feeds/${encodeURIComponent(str(r.id))}/delete`, {});
      forget("/api/smf/");
      if (prefs().feed === str(r.id)) setPref({ feed: undefined });
      toast(t(`Feed “${name}” apagado`, `Feed “${name}” deleted`));
      refresh();
    } catch (e) {
      if (btn.isConnected) btn.disabled = false;
      toast(`${t("Falha ao apagar", "Delete failed")}: ${msgOf(e)}`, 6000);
    }
  };
  const open = (r: Json) => { setPref({ feed: str(r.id) }); p.go("OBSERVED"); };
  const brandsOf = (r: Json) => arr<Json>(r.brands).map((b) => str(obj(b).brand)).filter(Boolean);
  return table(feeds, [
    ...FEED_COLS(lg),
    { key: "brands", label: t("Marcas", "Brands"), fmt: (_x, r) => { const bs = brandsOf(r); return bs.length ? el("span", { title: bs.join(", ") }, `${bs.length}: ${bs.slice(0, 3).join(", ")}${bs.length > 3 ? "…" : ""}`) : ""; },
      raw: (r) => brandsOf(r).join(" ") },
    { key: "_act", label: "", raw: () => "", fmt: (_x, r) => {
      const delBtn: HTMLButtonElement = el("button", { type: "button", class: "btn sm ghost danger", title: t("Apagar o feed e suas linhas", "Delete the feed and its rows"),
        onclick: (e: Event) => { e.stopPropagation(); void del(r, delBtn); } }, t("Apagar", "Delete"));
      return el("span", { class: "smf-acts" },
        el("button", { type: "button", class: "btn sm", title: t("Abrir na aba Observado", "Open in the Observed tab"), disabled: r.state != null && r.state !== "ready",
          onclick: (e: Event) => { e.stopPropagation(); open(r); } }, t("Abrir", "Open")), delBtn);
    } },
  ], { kit: false });
}

/** The feed list columns that are plain values (the export uses these). */
const FEED_COLS = (lg: Lang): Col<Json>[] => [
  { key: "name", label: "Feed", raw: (r) => str(r.name) || str(r.id), fmt: (x, r) => el("span", { class: "smf-fname", title: r.file ? `${t("arquivo", "file")}: ${str(r.file)}` : undefined }, str(x) || str(r.id),
      r.synthetic ? el("span", { class: "badge fixture", title: t("Dados sintéticos, não são transações reais", "Synthetic data, not real transactions") }, "DEMO") : null,
      r.state != null && r.state !== "ready" ? el("span", { class: "badge stale", title: t("Importação em andamento (ou interrompida): apagar o feed interrompe a importação e descarta o que ela gravou", "Import running (or interrupted): deleting the feed stops the import and drops what it wrote") },
        t("importando", "importing")) : null) },
  { key: "vendor", label: t("Fornecedor", "Vendor") },
  { key: "kind", label: t("Tipo", "Kind"), fmt: (x) => (x === "agg" ? t("agregados", "aggregates") : x === "txn" ? t("transações", "transactions") : str(x)) },
  { key: "currency", label: t("Moeda", "Currency") },
  { key: "rows", label: t("Linhas", "Rows"), num: true, fmt: (x) => (isNum(x) ? num(x, 0) : "") },
  { key: "members", label: t("Membros", "Members"), num: true, fmt: (x) => (isNum(x) ? num(x, 0) : "") },
  { key: "first", label: t("De", "From"), fmt: (x) => (x ? date(str(x)) : "") },
  { key: "last", label: t("Até", "To"), fmt: (x) => (x ? date(str(x)) : "") },
  { key: "imported_at", label: t("Importado", "Imported"), fmt: (x) => (x ? date(str(x)) : "") },
  { key: "license_note", label: t("Licença", "Licence"), raw: (r) => labelOf(r.license_note, lg), fmt: (x) => labelOf(x, lg),
    title: (r) => labelOf(r.license_note, lg) || undefined },
];

/** A column delimiter in words. */
const sepName = (x: string) => (x === "\t" ? t("tabulação", "tab") : x === "," ? t("vírgula", "comma") : x === ";" ? t("ponto e vírgula", "semicolon") : x);

interface MemberPart { el: HTMLElement; state(): MemberFile | null; problem(): string | null; syncDates(): void }

/** The optional member file of a transaction feed (panel_member: each member's panel join and leave dates and
 *  demographics, so tenure comes from the vendor instead of from purchases): a path like the main file's, its own
 *  preview (POST /api/smf/import/preview) and a column map over the preview's fields.member list (panel_member_id
 *  required). The worker reads it with the main file's encoding, dates and decimal options; the preview's own
 *  date_format_guess is shown (pre-selecting nothing while Dates is automatic and the main guess is null, warning
 *  when it contradicts Dates or the main guess). state(): what the import sends (null: no member file); problem():
 *  why the import has to wait (reading, a path not previewed, no id column). */
function memberPart(v: View, encoding: string, getDates: () => string, mainGuess: DateGuess, changed: () => void): MemberPart {
  let cur: (MemberFile & { columns: string[]; dateGuess: DateGuess }) | null = null;
  let reading = false, seq = 0;
  const box = slot(v, "smf-mmap");
  const dateLine = el("div", { class: "smf-mdate", hidden: true });
  const syncDates = () => {
    const n = cur ? memberDateNote(cur.dateGuess, getDates(), mainGuess) : { kind: "none" as const, guess: "" as const, expected: "" };
    dateLine.hidden = n.kind === "none";
    if (n.kind === "none") {
      dateLine.className = "smf-mdate";
      dateLine.removeAttribute("role");
      dateLine.textContent = "";
    } else if (n.kind === "conflict") {
      dateLine.className = "note warn smf-mdate";
      dateLine.setAttribute("role", "alert");
      const slash = n.expected === "DD/MM/YYYY" || n.expected === "MM/DD/YYYY";
      dateLine.textContent = slash
        ? t(`Datas do arquivo de membros: ${n.guess} (lido das primeiras linhas) — lê ao contrário de ${n.expected}; os dois arquivos usam a mesma opção Datas.`,
            `Member file dates: ${n.guess} (read from its first rows) — reads the other way from ${n.expected}; both files use the same Dates option.`)
        : t(`Datas do arquivo de membros: ${n.guess} (lido das primeiras linhas) — difere de ${n.expected}; os dois arquivos usam a mesma opção Datas.`,
            `Member file dates: ${n.guess} (read from its first rows) — differs from ${n.expected}; both files use the same Dates option.`);
    } else {
      dateLine.className = "smf-hint smf-mdate";
      dateLine.removeAttribute("role");
      dateLine.textContent = t(
        `datas do arquivo de membros: ${n.guess} (lido das primeiras linhas)`,
        `member file dates: ${n.guess} (read from its first rows)`,
      );
    }
  };
  const typed = () => path.value.trim().replace(/^"(.*)"$/, "$1");   // Explorer's "Copy as path" adds quotes
  const clear = () => { seq++; reading = false; cur = null; drop.hidden = true; syncDates(); box.paint(() => {}); };
  const path: HTMLInputElement = el("input", {
    class: "field sm smf-path", type: "text", spellcheck: "false", autocomplete: "off", "aria-label": t("Caminho do arquivo de membros", "Member file path"),
    placeholder: t("Opcional: CSV ou CSV.GZ com uma linha por membro (panel_member)", "Optional: CSV or CSV.GZ with one row per member (panel_member)"),
    oninput: () => { if (!typed() && (cur || reading)) clear(); changed(); },
    onkeydown: (e: KeyboardEvent) => { guardKeys(e); if (e.key === "Enter") { e.preventDefault(); load(); } },
  });
  const drop: HTMLButtonElement = el("button", { type: "button", class: "btn sm ghost", hidden: true, title: t("Importar sem arquivo de membros", "Import without a member file"),
    onclick: () => { path.value = ""; clear(); changed(); } }, t("Remover", "Remove"));
  const grid = (m: MemberFile & { columns: string[] }): HTMLElement => {
    const g = el("div", { class: "smf-map" });
    const mark = () => {
      const miss = memberMap(m.map, m.fields).missing;
      g.querySelectorAll<HTMLElement>("label[data-f]").forEach((l) => l.classList.toggle("miss", miss.includes(l.dataset.f ?? "")));
    };
    const fields = m.fields?.length ? m.fields.map(str) : MEMBER_CANON.map((x) => x.field);
    g.append(...fields.map((fd) => el("label", { class: `smf-mf${fd === "panel_member_id" ? " req" : ""}`, "data-f": fd },
      el("span", { title: fd === "panel_member_id" ? t("obrigatório", "required") : t("opcional", "optional") }, fd),
      el("select", { class: "field sm", "aria-label": `${t("Arquivo de membros", "Member file")}: ${fd}`, onchange: (e: Event) => {
        const x = (e.target as HTMLSelectElement).value;
        if (x) m.map[fd] = x; else delete m.map[fd];
        mark();
        changed();
      } }, el("option", { value: "" }, "—"), ...m.columns.map((c) => el("option", { value: c, selected: m.map[fd] === c }, c))))));
    mark();
    return g;
  };
  function load() {
    const file = typed();
    if (!file) { path.focus(); return; }
    const my = ++seq;
    cur = null;
    drop.hidden = true;
    syncDates();
    box.paint(async (sv, host) => {
      reading = true;
      changed();
      host.append(wait(t("Lendo o arquivo de membros…", "Reading the member file…")));
      try {
        const d = await post<Json>("/api/smf/import/preview", { path: file, ...(encoding ? { encoding } : {}) }, {}, { signal: sv.signal, timeoutMs: 120_000 });
        if (sv.signal.aborted || my !== seq) return;
        const columns = arr<unknown>(d.columns).map(str).filter(Boolean);
        if (!columns.length) throw new Error(t("O arquivo de membros não tem um cabeçalho legível.", "The member file has no readable header."));
        const fields = arr<unknown>(obj(d.fields).member).map(str).filter(Boolean);
        const m = { path: file, columns, fields: fields.length ? fields : null, map: suggestMemberMap(columns, obj(d.suggested_members)),
          delimiter: typeof d.delimiter === "string" && d.delimiter.length === 1 ? d.delimiter : "",
          dateGuess: previewGuess(d).date };
        cur = m;
        drop.hidden = false;
        syncDates();
        host.replaceChildren(hint([`${columns.length} ${t("colunas", "columns")}`,
          m.delimiter ? `${t("separador", "delimiter")}: ${sepName(m.delimiter)} (${t("detectado", "detected")})` : ""].filter(Boolean).join(" · ")), dateLine, grid(m));
      } finally {
        if (my === seq) { reading = false; changed(); }
      }
    });
  }
  return {
    el: el("div", { class: "smf-mpart", "data-kind": "txn" },
      el("div", { class: "smf-sub" }, t("Arquivo de membros (opcional, panel_member)", "Member file (optional, panel_member)")),
      hint(t("Uma linha por membro do painel: datas de entrada e saída (first_seen, last_seen) e dados demográficos. Com ele, a permanência no painel vem do fornecedor, não das compras. É lido com a codificação, as datas e o decimal do arquivo principal.",
        "One row per panel member: join and leave dates (first_seen, last_seen) and demographics. With it, panel tenure comes from the vendor instead of from purchases. It is read with the main file's encoding, dates and decimal.")),
      el("div", { class: "smf-line" }, path, el("button", { type: "button", class: "btn sm", onclick: () => load() }, t("Pré-visualizar", "Preview")), drop),
      box.el),
    state: () => (cur && typed() === cur.path ? { path: cur.path, map: { ...cur.map }, fields: cur.fields, delimiter: cur.delimiter } : null),
    problem: () => {
      if (reading) return t("arquivo de membros: lendo…", "member file: reading…");
      const file = typed();
      if (!file) return null;
      if (!cur || cur.path !== file) return t("arquivo de membros: pré-visualize-o ou apague o caminho", "member file: preview it or clear the path");
      const miss = memberMap(cur.map, cur.fields).missing;
      return miss.length ? `${t("arquivo de membros: falta coluna para", "member file: no column for")} ${miss.join(", ")}` : null;
    },
    syncDates,
  };
}

/** The import: a path on this computer (the shell has no file dialog), preview, kind, column map, report. */
function importCard(p: Page, done: (feedId: string | null) => void): HTMLElement {
  const lg = p.lang;
  const recent = arr<unknown>(prefs().recent).filter((x): x is string => typeof x === "string" && !!x).slice(0, 5);
  const path = el("input", {
    class: "field sm smf-path", type: "text", spellcheck: "false", autocomplete: "off", "aria-label": t("Caminho do arquivo", "File path"),
    placeholder: t("Caminho de um CSV ou CSV.GZ neste computador, ex.: C:\\dados\\painel.csv.gz", "Path of a CSV or CSV.GZ file on this computer, e.g. C:\\data\\panel.csv.gz"),
    onkeydown: (e: KeyboardEvent) => { guardKeys(e); if (e.key === "Enter") { e.preventDefault(); preview(); } },
  });
  const delim = choose([["", t("separador: automático", "delimiter: auto")], [",", t(", (vírgula)", ", (comma)")], [";", t("; (ponto e vírgula)", "; (semicolon)")],
    ["\t", t("tabulação", "tab")], ["|", "|"]], "", () => {}, t("Separador de colunas", "Column delimiter"));
  const enc = choose([["", t("texto: UTF-8", "text: UTF-8")], ["cp1252", t("texto: Windows-1252", "text: Windows-1252")], ["latin-1", t("texto: Latin-1", "text: Latin-1")]],
    "", () => {}, t("Codificação do texto (acentos estranhos na prévia: tente Windows-1252)", "Text encoding (odd accents in the preview: try Windows-1252)"));
  const out = slot(p.v, "smf-pv");
  const remember = (file: string) => setPref({ recent: [file, ...arr<unknown>(prefs().recent).filter((x): x is string => typeof x === "string" && x !== file)].slice(0, 5) });

  function preview() {
    const file = path.value.trim().replace(/^"(.*)"$/, "$1");   // Explorer's "Copy as path" adds quotes
    if (!file) { path.focus(); return; }
    const delimiter = delim.value, encoding = enc.value;
    out.paint(async (sv, host) => {
      host.append(wait(t("Lendo o arquivo…", "Reading the file…")));
      const d = await post<Json>("/api/smf/import/preview", { path: file, ...(delimiter ? { delimiter } : {}), ...(encoding ? { encoding } : {}) }, {},
        { signal: sv.signal, timeoutMs: 120_000 });
      if (sv.signal.aborted) return;
      remember(file);
      host.replaceChildren(previewForm(sv, file, delimiter, encoding, d));
    });
  }

  function previewForm(sv: View, file: string, delimiter: string, encoding: string, d: Json): HTMLElement {
    const columns = arr<unknown>(d.columns).map(str).filter(Boolean);
    if (!columns.length) return errBox(new Error(t("O arquivo não tem um cabeçalho legível.", "The file has no readable header.")));
    const given = obj(d.suggested);
    /** The fields the worker accepts for a kind (its preview's list), else the canonical schema. */
    const fieldsOf = (k: FeedKind): string[] => {
      const w = arr<unknown>(obj(d.fields)[k]).map(str).filter(Boolean);
      return w.length ? w : CANON[k].map((x) => x.field);
    };
    const detected = typeof d.delimiter === "string" && d.delimiter.length === 1 ? d.delimiter : "";
    const sep = delimiter || detected;
    let kind: FeedKind = d.kind_guess === "agg" || d.kind_guess === "txn" ? d.kind_guess : guessKind(columns);
    let map: Record<string, string> = suggestMap(columns, kind, given);
    let busy = false;
    const sample = sampleRows(columns, d.sample).slice(0, 8);
    const base = (file.split(/[\\/]/).pop() ?? "").replace(/\.csv(\.gz)?$/i, "").replace(/\.gz$/i, "");
    const name = el("input", { class: "field sm", value: /^demo/i.test(base) ? `feed ${base}` : base, "aria-label": t("Nome do feed", "Feed name"), oninput: () => check(), onkeydown: guardKeys });
    const vendor = el("input", { class: "field sm", placeholder: t("ex.: nome do fornecedor", "e.g. the vendor's name"), "aria-label": t("Fornecedor", "Vendor"), onkeydown: guardKeys });
    const lic = el("input", { class: "field sm smf-lic", placeholder: t("O que o contrato permite (uso pessoal, prazo…)", "What the contract allows (personal use, term…)"),
      "aria-label": t("Nota de licença", "Licence note"), onkeydown: guardKeys });
    // manifest options (smfeeds._check_manifest). Dates and Decimal start from what the preview read in the first rows
    // (date_format_guess, decimal_guess), shown so they can be corrected: a pt-BR "1.234" left on automatic would be read
    // as 1.234; the worker decides what stays on automatic
    const sign = choose([["purchase_positive", t("compras positivas, estornos negativos", "purchases positive, refunds negative")],
      ["purchase_negative", t("compras negativas (como num extrato)", "purchases negative (as on a statement)")]], "purchase_positive", () => {}, t("Sinal do valor", "Amount sign"));
    const guess = previewGuess(d);
    const dfmt = choose([["", t("automático", "automatic")], ["YYYY-MM-DD", "YYYY-MM-DD"], ["MM/DD/YYYY", "MM/DD/YYYY"], ["DD/MM/YYYY", "DD/MM/YYYY"], ["YYYYMMDD", "YYYYMMDD"]],
      guess.date, () => mem.syncDates(), guess.date ? t(`Formato das datas (lido das primeiras linhas: ${guess.date})`, `Date format (read from the first rows: ${guess.date})`) : t("Formato das datas", "Date format"));
    const dec = choose([["", t("automático", "automatic")], [".", t("ponto (1234.56)", "point (1234.56)")], [",", t("vírgula (1234,56)", "comma (1234,56)")]],
      guess.decimal, () => {}, guess.decimal
        ? t(`Separador decimal (lido das primeiras linhas: ${guess.decimal === "," ? "vírgula" : "ponto"})`, `Decimal separator (read from the first rows: ${guess.decimal === "," ? "comma" : "point"})`)
        : t("Separador decimal", "Decimal separator"));
    const ccy = el("input", { class: "field sm smf-cur", maxlength: "3", placeholder: "USD", spellcheck: "false", "aria-label": t("Moeda padrão", "Default currency"),
      title: t("Moeda das linhas sem coluna de moeda (padrão USD)", "Currency of the rows without a currency column (USD by default)"), oninput: () => check(), onkeydown: guardKeys });
    const ptype = choose([["", t("da coluna period_type", "from the period_type column")], ["D", t("diário", "daily")], ["W", t("semanal", "weekly")],
      ["M", t("mensal", "monthly")], ["Q", t("trimestral", "quarterly")]], "", () => check(), t("Período dos agregados", "Period of the aggregates"));
    const bands = el("input", { class: "field sm smf-bands", spellcheck: "false", placeholder: "low: 0-50000; middle: 50000-125000; high: 125000+",
      "aria-label": t("Faixas de renda", "Income bands"), title: t("Definição das faixas de renda do fornecedor (renda anual); aparece nas coortes", "The vendor's income band definition (annual income); shown with the cohorts"),
      oninput: () => check(), onkeydown: guardKeys });
    const opt = (label: string, ctl: HTMLElement, only?: FeedKind, cls = "") => el("label", { class: cls || undefined, "data-kind": only }, el("span", {}, label), ctl);
    const opts = el("div", { class: "smf-form" },
      opt(t("Sinal do valor", "Amount sign"), sign, "txn"),
      opt(t("Período", "Period"), ptype, "agg"),
      opt(t("Datas", "Dates"), dfmt),
      opt(t("Decimal", "Decimal"), dec),
      opt(t("Moeda padrão", "Default currency"), ccy),
      opt(t("Faixas de renda", "Income bands"), bands, undefined, "wide"));
    const grid = el("div", { class: "smf-map" });
    const missing = el("div", { class: "smf-miss" });
    const needsLine = el("div", { class: "smf-hint" });
    const report = slot(sv, "smf-report");
    const imp: HTMLButtonElement = el("button", { type: "button", class: "btn sm primary", onclick: () => doImport() }, t("Importar", "Import"));
    // the optional member file of a transaction feed: its own preview and column map (sent as members_path)
    const mem = memberPart(sv, encoding, () => dfmt.value, guess.date, () => check());
    const manifestNow = (): Json => ({ period_type: kind === "agg" ? ptype.value || null : null });
    const check = () => {
      const man = manifestNow();
      const memWhy = kind === "txn" ? mem.problem() : null;
      const miss = missingRequired(map, kind, man), missF = missingFields(map, kind, man);
      grid.querySelectorAll<HTMLElement>("label[data-f]").forEach((l) => l.classList.toggle("miss", missF.includes(l.dataset.f ?? "")));
      const used = Object.values(map);
      const dup = [...new Set(used.filter((c, i) => used.indexOf(c) !== i))];
      const cur = ccy.value.trim();
      const badCcy = !!cur && !/^[A-Za-z]{3}$/.test(cur);
      const bandMap = bands.value.trim() ? parseBandMap(bands.value) : {};
      const nm = name.value.trim();
      const demoName = /^demo/i.test(nm);
      ccy.setAttribute("aria-invalid", String(badCcy));
      bands.setAttribute("aria-invalid", String(bandMap == null));
      name.setAttribute("aria-invalid", String(!nm || demoName));
      fill(missing,
        miss.length ? el("span", { class: "smf-warn" }, `${t("Falta coluna para", "No column for")}: ${miss.join(", ")}`)
          : el("span", { class: "smf-ok" }, t("Os campos obrigatórios têm coluna.", "The required fields have a column.")),
        dup.length ? el("span", { class: "smf-warn" }, ` · ${t("coluna usada duas vezes", "column used twice")}: ${dup.join(", ")}`) : null,
        demoName ? el("span", { class: "smf-warn" }, ` · ${t("o nome “DEMO” é reservado ao feed sintético", "the name “DEMO” is reserved for the synthetic feed")}`) : null,
        badCcy ? el("span", { class: "smf-warn" }, ` · ${t("moeda: 3 letras (USD, BRL…)", "currency: 3 letters (USD, BRL…)")}`) : null,
        bandMap == null ? el("span", { class: "smf-warn" }, ` · ${t("faixas de renda ilegíveis (ex.: low: 0-50000; high: 50000+)", "income bands unreadable (e.g. low: 0-50000; high: 50000+)")}`) : null,
        memWhy ? el("span", { class: "smf-warn" }, ` · ${memWhy}`) : null);
      imp.disabled = busy || miss.length > 0 || !nm || demoName || badCcy || bandMap == null || !!memWhy;
    };
    const paintMap = () => {
      const canon = new Map(CANON[kind].map((x) => [x.field, x] as const));
      grid.replaceChildren(...fieldsOf(kind).map((fd) => {
        const need = needOf(fd, kind);
        const group = need === "alt" ? NEEDS[kind].find((n) => n.any.some((fs) => fs.includes(fd)))?.label ?? "" : "";
        return el("label", { class: `smf-mf${need ? ` ${need}` : ""}`, "data-f": fd },
          el("span", { title: need === "req" ? t("obrigatório", "required") : need === "alt" ? `${t("obrigatório em grupo", "required as a group")}: ${group}` : canon.has(fd) ? t("opcional", "optional") : t("campo do worker", "worker field") }, fd),
          el("select", { class: "field sm", "aria-label": fd, onchange: (e: Event) => {
            const x = (e.target as HTMLSelectElement).value;
            if (x) map[fd] = x; else delete map[fd];
            check();
          } }, el("option", { value: "" }, "—"), ...columns.map((c) => el("option", { value: c, selected: map[fd] === c }, c))));
      }));
      opts.querySelectorAll<HTMLElement>("label[data-kind]").forEach((l) => { l.hidden = l.dataset.kind !== kind; });
      mem.el.hidden = kind !== "txn";
      const req = arr<unknown>(obj(d.required)[kind]).map(str).filter(Boolean);
      needsLine.textContent = `${t("Obrigatórios", "Required")}: ${(req.length ? req : NEEDS[kind].map((n) => n.label)).join(" · ")}${kind === "agg" ? ` ${t("(period_type: coluna ou a opção Período)", "(period_type: a column or the Period option)")}` : ""}`;
      check();
    };

    function doImport() {
      const column_map = cleanMap(map, kind, fieldsOf(kind));
      const vend = vendor.value.trim() || null, note = lic.value.trim() || null, feedName = name.value.trim();
      const bandMap = bands.value.trim() ? parseBandMap(bands.value) : null;
      const cur = ccy.value.trim().toUpperCase();
      const manifest: Json = {
        vendor: vend, license_note: note, column_map,
        ...(sep ? { delimiter: sep } : {}),
        ...(encoding ? { encoding } : {}),
        ...(kind === "txn" ? { amount_sign: sign.value } : {}),
        ...(dfmt.value ? { date_format: dfmt.value } : {}),
        ...(dec.value ? { decimal: dec.value } : {}),
        ...(cur ? { currency: cur } : {}),
        ...(kind === "agg" && ptype.value ? { period_type: ptype.value } : {}),
        ...(bandMap && Object.keys(bandMap).length ? { income_band_map: bandMap } : {}),
      };
      // the top-level delimiter, and the member file when there is one (the worker reads it with that delimiter)
      const parts = importParts(kind, sep, kind === "txn" ? mem.state() : null);
      busy = true;
      imp.disabled = true;
      report.paint(async (rv, host) => {
        host.append(wait(t("Importando… (um arquivo grande leva minutos; pode trocar de aba)", "Importing… (a large file takes minutes; you may switch tabs)")));
        let r: Json;
        try {
          // no abort signal and no deadline: the worker cancels an import whose request is closed (admission token), so
          // the request outlives the panel; the answer is reported if the page is still here
          r = await post<Json>("/api/smf/import", { path: file, name: feedName, vendor: vend, kind, column_map, manifest, ...parts },
            {}, { timeoutMs: 0 });
        } catch (e) {
          busy = false;
          toast(`${t("A importação falhou", "The import failed")}: ${msgOf(e)}`, 6000);
          if (rv.signal.aborted) return;
          check();
          host.replaceChildren(fullErr(e));
          return;
        }
        busy = false;
        const rep = obj(r.report);
        const fid = obj(r.feed).id ?? null;
        toast(t(`Feed “${feedName}” importado`, `Feed “${feedName}” imported`), 5000);
        done(fid == null ? null : str(fid));
        if (rv.signal.aborted) return;
        imp.textContent = t("Importado", "Imported");
        imp.disabled = true;
        const n0 = (x: unknown) => (isNum(x) ? num(x, 0) : "—");
        const cover = rep.first || rep.last ? `${rep.first ? date(str(rep.first)) : "…"} – ${rep.last ? date(str(rep.last)) : "…"}` : "";
        const reasons = reasonRows(rep.reasons, rep.examples);
        fill(host,
          el("div", { class: "note info smf-line" }, t(`Importação concluída: feed “${feedName}”.`, `Import finished: feed “${feedName}”.`),
            fid == null ? null : el("button", { type: "button", class: "btn sm", onclick: () => { setPref({ feed: str(fid) }); p.go("OBSERVED"); } }, t("Abrir em Observado", "Open in Observed"))),
          el("div", { class: "kpis smf-kpis" },
            kpi(t("Lidas", "Read"), n0(rep.read)),
            kpi(t("Inseridas", "Inserted"), n0(rep.inserted), isNum(rep.inserted) && rep.inserted > 0 ? "up" : ""),
            kpi(t("Rejeitadas", "Rejected"), n0(rep.rejected), isNum(rep.rejected) && rep.rejected > 0 ? "down" : ""),
            isNum(rep.members) ? kpi(t("Membros", "Members"), n0(rep.members)) : null,
            isNum(rep.brands) ? kpi(t("Marcas", "Brands"), n0(rep.brands)) : null,
            cover ? kpi(t("Cobertura", "Coverage"), cover) : null,
            isNum(rep.seconds) ? kpi(t("Tempo", "Time"), `${num(rep.seconds, 1)} s`) : null),
          reasons.length ? table(reasons, [
            { key: "reason", label: t("Motivo da rejeição", "Rejection reason"), fmt: (x) => reasonLabel(str(x), lg), title: (x) => str(x.reason) },
            { key: "count", label: t("Linhas", "Rows"), num: true, fmt: (x) => (isNum(x) ? num(x, 0) : "") },
            { key: "detail", label: t("Exemplos (linha do arquivo)", "Examples (file line)") },
          ], { kit: false }) : null,
          // the report's notes are the worker's short technical lines ("currency: USD (...)"): shown as written
          notesOf(rep.notes, lg).length ? el("ul", { class: "smf-notes" }, ...notesOf(rep.notes, lg).map((x) => el("li", {}, x))) : null);
      });
    }

    const kindSeg = seg([["txn", t("Transações (panel_txn)", "Transactions (panel_txn)")], ["agg", t("Agregados (panel_agg)", "Aggregates (panel_agg)")]] as const, kind,
      (k) => { kind = k; map = suggestMap(columns, kind, given); paintMap(); }, t("Tipo de feed", "Feed kind"));
    const box = el("div", { class: "smf-pvbox" },
      hint([`${columns.length} ${t("colunas", "columns")}`, `${t("amostra de", "sample of")} ${sample.length} ${t("linhas", "rows")}`,
        sep ? `${t("separador", "delimiter")}: ${sepName(sep)}${delimiter ? "" : ` (${t("detectado", "detected")})`}` : "",
        d.kind_guess ? `${t("tipo provável", "likely kind")}: ${str(d.kind_guess)}` : ""].filter(Boolean).join(" · ")),
      el("div", { class: "smf-scrollx smf-sample" }, el("table", { class: "grid" },
        el("thead", {}, el("tr", {}, ...columns.map((c) => el("th", {}, c)))),
        el("tbody", {}, ...sample.map((r) => el("tr", {}, ...r.map((x) => el("td", { title: x }, x))))))),
      el("div", { class: "smf-form" },
        el("label", {}, el("span", {}, t("Tipo", "Kind")), kindSeg),
        el("label", {}, el("span", {}, t("Nome", "Name")), name),
        el("label", {}, el("span", {}, t("Fornecedor", "Vendor")), vendor),
        el("label", { class: "wide" }, el("span", {}, t("Nota de licença", "Licence note")), lic)),
      el("div", { class: "smf-sub" }, t("Colunas do arquivo para o esquema canônico (* obrigatório; ° obrigatório em grupo; sugestões já preenchidas)",
        "File columns for the canonical schema (* required; ° required as a group; suggestions filled in)")),
      needsLine, grid, missing,
      el("div", { class: "smf-sub" }, t("Opções do arquivo", "File options")), opts,
      mem.el,
      el("div", { class: "smf-line" }, imp, hint(t("O arquivo é lido pelo worker local; nada sai deste computador.", "The local worker reads the file; nothing leaves this computer."))),
      report.el);
    paintMap();
    return box;
  }

  return card([t("Importar um feed", "Import a feed")], [],
    hint(t("CSV ou CSV.GZ com uma linha por transação (panel_txn) ou agregados do fornecedor (panel_agg: formato longo com metric + value, ou uma coluna por métrica); veja docs/altd.md, seção 8. Parquet ainda não.",
      "CSV or CSV.GZ with one row per transaction (panel_txn) or vendor aggregates (panel_agg: long format with metric + value, or one column per metric); see docs/altd.md, section 8. Parquet not yet.")),
    el("div", { class: "smf-line" }, path, delim, enc, el("button", { type: "button", class: "btn sm", onclick: () => preview() }, t("Pré-visualizar", "Preview"))),
    recent.length ? el("div", { class: "smf-line smf-recent" }, cap(t("Recentes", "Recent")), ...recent.map((x) =>
      el("button", { type: "button", class: "chip smf-rpath", title: x, onclick: () => { path.value = x; preview(); } }, x.split(/[\\/]/).pop() ?? x))) : null,
    out.el);
}

async function feedsPage(p: Page): Promise<Out> {
  const { v, lang: lg } = p;
  const d0 = await get(v, "/api/smf/feeds", 60_000);
  let feeds = arr<Json>(d0.feeds).filter((f) => f && typeof f === "object" && f.id != null);
  const list = slot(v, "smf-list");
  const paintList = (fresh: boolean) => list.paint(async (sv, host) => {
    if (fresh) {
      host.append(wait());
      const d = await get(sv, "/api/smf/feeds", 60_000);
      if (sv.signal.aborted) return;
      feeds = arr<Json>(d.feeds).filter((f) => f && typeof f === "object" && f.id != null);
      host.replaceChildren();
    }
    host.append(feeds.length ? feedsTable(p, feeds, () => paintList(true))
      : emptyBox(t("Nenhum feed ainda. Importe um feed licenciado abaixo ou crie o feed DEMO (dados sintéticos).", "No feed yet. Import a licensed feed below or create the DEMO feed (synthetic data).")));
  });
  const imp = importCard(p, (fid) => { forget("/api/smf/"); if (fid) setPref({ feed: fid }); paintList(true); });
  const demo: HTMLButtonElement = el("button", { type: "button", class: "btn sm", title: t("Cria um feed com transações sintéticas para conhecer as telas", "Creates a feed of synthetic transactions to try the screens"),
    onclick: () => void makeDemo(v, demo, () => paintList(true)) }, t("Criar feed DEMO", "Create DEMO feed"));
  p.row.append(demo, el("button", { type: "button", class: "btn sm", onclick: () => {
    imp.scrollIntoView({ block: "start", behavior: "smooth" });
    imp.querySelector<HTMLInputElement>("input.smf-path")?.focus();
  } }, t("Importar feed", "Import feed")));
  fill(p.root,
    card([t("Feeds de painel", "Panel feeds")], [], list.el,
      hint(t("Os feeds ficam num banco próprio do PersonalBB neste computador (dados pessoais). Apagar um feed apaga as suas linhas.",
        "Feeds live in PersonalBB's own database on this computer (personal data). Deleting a feed deletes its rows."))),
    imp);
  paintList(false);
  return {
    status: status(t("feeds importados", "imported feeds"), { base: `${feeds.length} feed${feeds.length === 1 ? "" : "s"}`, synthetic: feeds.length > 0 && feeds.every((f) => f.synthetic) }),
    export: () => tableExport("smf_feeds", feeds, FEED_COLS(lg)),
  };
}

// ---------------------------------------------------------------- Observed

interface Metric { key: string; pt: string; en: string; tipPt: string; tipEn: string; fmt: (x: number) => string }
const METRICS: readonly Metric[] = [
  { key: "sales", pt: "Vendas", en: "Sales", tipPt: "Soma das compras (menos estornos) no período", tipEn: "Sum of purchases (less refunds) in the period", fmt: (x) => big(x, 1) },
  { key: "transactions", pt: "Transações", en: "Transactions", tipPt: "Número de transações", tipEn: "Number of transactions", fmt: (x) => big(x, 1) },
  { key: "customers", pt: "Clientes", en: "Customers", tipPt: "Membros do painel com alguma compra na marca", tipEn: "Panel members with any purchase at the brand", fmt: (x) => big(x, 1) },
  { key: "atv", pt: "Tíquete médio", en: "ATV", tipPt: "Vendas / transações", tipEn: "Average transaction value: sales / transactions", fmt: (x) => num(x, 2) },
  { key: "tpc", pt: "Transações por cliente", en: "Txn per customer", tipPt: "Transações / clientes", tipEn: "Transactions / customers", fmt: (x) => num(x, 2) },
  { key: "spc", pt: "Vendas por cliente", en: "Sales per customer", tipPt: "Vendas / clientes", tipEn: "Sales / customers", fmt: (x) => num(x, 2) },
  { key: "sales_norm", pt: "Vendas por mil membros", en: "Sales per 1k members", tipPt: "Vendas por 1.000 membros ativos do painel (corrige o tamanho do painel)",
    tipEn: "Sales per 1,000 active panel members (corrects for the panel's size)", fmt: (x) => lvl(x) },
];
const MEMBERS: Metric = { key: "members", pt: "Membros ativos", en: "Active members", tipPt: "Membros do painel com alguma transação no período",
  tipEn: "Panel members with any transaction in the period", fmt: (x) => big(x, 1) };
const BREAKOUTS: readonly [string, string, string][] = [["none", "Sem quebra", "No breakout"], ["income_band", "Faixa de renda", "Income band"],
  ["channel", "Canal", "Channel"], ["new_returning", "Novos × recorrentes", "New vs returning"]];
const PERIODS = (): readonly (readonly [string, string, string])[] =>
  [["W", t("S", "W"), t("Semanal", "Weekly")], ["M", "M", t("Mensal", "Monthly")], ["Q", t("T", "Q"), t("Trimestral", "Quarterly")]];

async function observedPage(p: Page): Promise<Out> {
  const { v, lang: lg } = p;
  const fc = await feedCtx(p, "brand");
  if (!fc || fc === "busy") return noFeeds(p, t("Observado", "Observed"), fc === "busy");
  const P = prefs();
  // an aggregates feed offers the selected brand's own W / M / Q periods (plus all three when it has daily rows),
  // falling back to the feed-level list; a transaction feed offers W / M / Q
  const pc = periodChoices(fc.feed, "observed", P.period, fc.brandRow);
  const period = pc.period;
  // new vs returning needs each member's history: an aggregates feed has none (the worker refuses it there)
  const bos = isAgg(fc.feed) ? BREAKOUTS.filter(([k]) => k !== "new_returning") : BREAKOUTS;
  const breakout = bos.some(([k]) => k === P.breakout) ? str(P.breakout) : "none";
  let mode: Mode = P.obsMode === "level" ? "level" : "yoy";
  let repaint = () => {};   // the page's paint once it exists (the toolbar stays when the brand or the answer is missing)
  p.row.append(
    cap(t("Período", "Period")), seg(PERIODS().filter(([k]) => (pc.periods as readonly string[]).includes(k)), period,
      (x) => { setPref({ period: x }); p.rerender(); }, periodTip(fc.feed, fc.brandRow)),
    cap(t("Quebra", "Breakout")), choose(bos.map(([k, a, b]) => [k, t(a, b)] as const), breakout, (x) => { setPref({ breakout: x }); p.rerender(); }, t("Quebrar por", "Break out by")),
    seg([["yoy", t("A/A", "Y/Y"), t("Variação anual", "Year-on-year change")], ["level", t("Nível", "Level"), t("Valores do período", "The period's values")]] as const, mode,
      (x) => { mode = x; setPref({ obsMode: x }); repaint(); }, t("Variação anual ou nível", "Year-on-year or level")),
  );
  if (!fc.brand) return noBrand(p, fc);
  const brand = fc.brand;
  let d: Json;
  try {
    d = await get(v, `/api/smf/observed?${qs({ feed: fc.id, brand, period, breakout })}`, 120_000);
  } catch (e) {
    const why = refusal(e);   // a period or breakout this feed cannot give: the worker's words, the toolbar stays
    if (why == null) throw e;
    return refusedPage(p, fc, why, `${brand} · ${period}`);
  }
  const synthetic = fc.synthetic || !!d.synthetic;
  const periods = arr<unknown>(d.periods);
  const groups = arr<Json>(obj(d.breakout).groups).filter((g) => g && typeof g === "object");
  // an aggregates feed has no panel members, and sales per 1,000 members only when the vendor delivered them: the
  // Active members tile and column and the Sales per 1k members chip, tile and column only when the answer has values
  const oc = obsCols(fc.feed, d);
  const shown = METRICS.filter((m) => m.key !== "sales_norm" || oc.norm);
  const tiles = oc.members ? [...shown, MEMBERS] : shown;
  let metric = shown.some((m) => m.key === P.metric) ? str(P.metric) : "sales";
  const metricOf = (k: string) => METRICS.find((m) => m.key === k) ?? (k === "members" ? MEMBERS : METRICS[0]);
  const pick = (src: Json, k: string, md: Mode) => arr<unknown>(obj(md === "yoy" ? src.yoy : src.metrics)[k]);
  const fmtOf = (k: string, md: Mode) => (md === "yoy" ? (x: number) => sp(x, 1) : metricOf(k).fmt);
  const colors = colorsFor([...groups.map((g) => str(g.key)), "total"]);
  /** A period outside the panel's coverage (its first or last, cut): shown with "*", no y/y. */
  const partial = (i: number) => obj(periods[i]).partial === true;
  const label = (i: number) => `${periodLabel(periods[i], period, lg)}${partial(i) ? " *" : ""}`;
  const ccy = str(d.currency || fc.feed.currency);

  const chips = el("div", { class: "smf-chips", role: "group", "aria-label": t("Métrica", "Metric") });
  const kpis = el("div", { class: "kpis smf-kpis" });
  const main = slot(v);
  const below = slot(v);
  let exp: () => ExportData = () => ({ name: "smf_observed", header: [], rows: [] });

  const paintChips = () => fill(chips, ...shown.map((m) => el("button", {
    type: "button", class: `chip${m.key === metric ? " on" : ""}`, "aria-pressed": String(m.key === metric), title: t(m.tipPt, m.tipEn),
    onclick: () => { metric = m.key; setPref({ metric }); paint(); },
  }, t(m.pt, m.en))));

  // the latest whole period's value of every metric in the current mode (a cut period only when there is no other)
  const paintKpis = () => {
    let li = -1;
    for (const whole of [true, false]) {
      for (let i = periods.length - 1; i >= 0 && li < 0; i--) if ((!whole || !partial(i)) && isNum(pick(d, "sales", mode)[i])) li = i;
    }
    fill(kpis, ...(li < 0 ? [] : tiles.map((m) => {
      const x = pick(d, m.key, mode)[li];
      return kpi(`${t(m.pt, m.en)}${mode === "yoy" ? ` ${t("a/a", "y/y")}` : ""}`, isNum(x) ? fmtOf(m.key, mode)(x) : "—", mode === "yoy" ? signCls(x) : "", `${t(m.tipPt, m.tipEn)} · ${label(li)}`);
    })));
  };

  const obsTable = (): HTMLTableElement => {
    const idx = periods.map((_, i) => i).reverse();
    const head: Col<Json>[] = [{ key: "period", label: t("Período", "Period") }, { key: "end", label: t("Fim", "End"), fmt: (x) => (x ? date(str(x)) : "") }];
    const val = (k: string): Partial<Col<Json>> => ({ num: true, fmt: (x) => (isNum(x) ? fmtOf(k, mode)(x) : ""), cls: (x) => (mode === "yoy" ? signCls(x) : "") });
    const yy = mode === "yoy" ? ` ${t("a/a", "y/y")}` : "";
    let rows: Json[], cols: Col<Json>[];
    if (!groups.length) {
      const ms = tiles;
      rows = idx.map((i) => Object.fromEntries([["period", label(i)], ["end", periodDate(periods[i])], ...ms.map((m) => [m.key, num0(pick(d, m.key, mode)[i])])]));
      cols = [...head, ...ms.map((m): Col<Json> => ({ key: m.key, label: `${t(m.pt, m.en)}${yy}`, headTitle: t(m.tipPt, m.tipEn), ...val(m.key) }))];
    } else {
      rows = idx.map((i) => Object.fromEntries([["period", label(i)], ["end", periodDate(periods[i])], ...groups.map((g, k) => [`g${k}`, num0(pick(g, metric, mode)[i])]),
        ["total", num0(pick(d, metric, mode)[i])]]));
      cols = [...head, ...groups.map((g, k): Col<Json> => ({ key: `g${k}`, label: `${cohortLabel(g.key, lg)}${yy}`, ...val(metric) })),
        { key: "total", label: `${t("Total", "Total")}${yy}`, ...val(metric) }];
    }
    exp = () => tableExport(fileName(`smf_observed_${brand}_${period}_${groups.length ? `${breakout}_${metric}` : "all"}_${mode}`), rows, cols);
    return table(rows, cols);
  };

  function paint() {
    paintChips();
    paintKpis();
    const m = metricOf(metric);
    main.paint((sv, host) => {
      const lines: Line[] = groups.length
        ? [...groups.slice(0, 7).map((g, k): Line => ({ name: cohortLabel(g.key, lg), color: colors[k], pts: zipPoints(periods, pick(g, metric, mode)) })),
           { name: t("Total", "Total"), color: colors[groups.length] ?? "--series-1", pts: zipPoints(periods, pick(d, metric, mode)), dashed: true }]
        : [{ name: t(m.pt, m.en), color: "--series-2", pts: zipPoints(periods, pick(d, metric, mode)) }];
      const has = lines.filter((l) => l.pts.some(([, x]) => x != null));
      const name = t(m.pt, m.en);
      // no y/y: less than a year of the brand's data, or no value of the metric at all (a feed that does not deliver it)
      host.append(has.length
        ? lineChart(sv, has, { fmt: fmtOf(metric, mode), zero: mode === "yoy", height: 280 })
        : emptyBox(mode !== "yoy" ? t("Sem dados neste período.", "No data in this period.")
          : obsGap(d, metric) === "short" ? t("Sem variação anual: o feed precisa de mais de um ano de dados desta marca.", "No year-on-year change: the feed needs more than a year of this brand's data.")
          : t(`Sem variação anual: este feed não traz “${name}” desta marca.`, `No year-on-year change: this feed has no “${name}” for this brand.`)));
    });
    below.paint((_sv, host) => { host.append(obsTable()); });
  }

  const bo = BREAKOUTS.find(([k]) => k === breakout);
  const what = groups.length && bo ? ` · ${t("por", "by")} ${t(bo[1], bo[2]).toLowerCase()}` : "";
  // customers left out of new / returning (less than 6 months in the panel), in the latest period that has any
  const exc = arr<unknown>(obj(obj(d.breakout).excluded).customers);
  let ei = -1;
  for (let i = exc.length - 1; i >= 0 && ei < 0; i--) { const x = exc[i]; if (isNum(x) && x > 0) ei = i; }
  const srcP = str(d.source_period);
  fill(p.root,
    synthetic ? demoBanner() : null,
    card([`${brand} — ${t("métricas observadas", "observed metrics")}${ccy ? ` (${ccy})` : ""}${what}`, d.fixture ? fixtureBadge() : null],
      [fc.ticker ? tickerBtn(p, fc.ticker) : null], kpis, chips, main.el,
      breakout === "income_band" ? bandDef(obj(d.breakout).band_def ?? fc.feed.band_def, lg) : null,
      ei >= 0 ? hint(t(`Fora de novos × recorrentes (menos de 6 meses de painel): ${num(exc[ei] as number, 0)} clientes em ${label(ei)}.`,
        `Left out of new vs returning (under 6 months in the panel): ${num(exc[ei] as number, 0)} customers in ${label(ei)}.`)) : null,
      srcP && srcP !== period ? hint(t(`Agregados do fornecedor em períodos ${srcP}, somados (vendas e transações) para ${period}.`,
        `The vendor's aggregates come in ${srcP} periods, summed (sales and transactions) to ${period}.`)) : null),
    card([t("Tabela", "Table")], [], below.el,
      periods.some((_, i) => partial(i)) ? hint(t("* período parcial (fora da cobertura do painel): sem variação anual", "* partial period (outside the panel's coverage): no year-on-year change")) : null),
    notesBox(d.notes, lg));
  repaint = paint;
  paint();
  return {
    status: feedStatus(fc, { fixture: !!d.fixture, event: periods.length ? periodDate(periods[periods.length - 1]) : null, base: `${brand} · ${period}` }),
    export: () => exp(),
  };
}

// ---------------------------------------------------------------- Product Mix

const partName = (q: MixPart) => (q.kind === "ambiguous" ? t("Ambíguo", "Ambiguous") : q.kind === "unclassified" ? t("Não classificado", "Unclassified") : q.key);

/** 100 % columns per quarter (CSS, no canvas): plans from the bottom in their order, then ambiguous and unclassified in
 *  neutral tones at the top; n (new sign-ups) over each column, the quarter under it, the legend at the right. */
function stackChart(periods: readonly unknown[], parts: readonly MixPart[], nNew: readonly (number | null)[], lg: Lang): HTMLElement {
  let plan = -1;
  const look = parts.map((q) => (q.kind === "plan" ? { cls: "", bg: `var(${MIX_COLORS[++plan % MIX_COLORS.length]})` } : { cls: q.kind === "ambiguous" ? "amb" : "unc", bg: "" }));
  const sw = (k: number) => el("i", { class: `smf-sw ${look[k].cls}`.trim(), style: look[k].bg ? { background: look[k].bg } : {} });
  const labels = periods.map((per) => `${periodLabel(per, "Q", lg)}${obj(per).partial === true ? " *" : ""}`);
  const cols = periods.map((_, i) => {
    const tip = [labels[i], ...parts.map((q) => (q.pct[i] == null ? "" : `${partName(q)}: ${num(q.pct[i], 1)}%${q.n[i] != null ? ` (n ${num(q.n[i], 0)})` : ""}`)).filter(Boolean),
      nNew[i] != null ? `${t("novas assinaturas", "new sign-ups")}: ${num(nNew[i], 0)}` : ""].filter(Boolean).join("\n");
    const segs = parts.map((q, k) => {
      const x = q.pct[i];
      if (x == null || x <= 0) return null;
      return el("div", { class: `smf-seg ${look[k].cls}`.trim(), style: { height: `${x}%`, ...(look[k].bg ? { background: look[k].bg } : {}) },
        title: `${labels[i]} · ${partName(q)}: ${num(x, 1)}%${q.n[i] != null ? ` (n ${num(q.n[i], 0)})` : ""}` }, x >= 8 ? `${num(x, 0)}%` : "");
    });
    return el("div", { class: `smf-col${segs.some(Boolean) ? "" : " none"}`, title: tip }, ...segs);
  });
  return el("div", { class: "smf-stack", role: "img", "aria-label": t("Participação de cada plano nas novas assinaturas, por trimestre", "Share of each plan in new sign-ups, by quarter") },
    el("div", { class: "smf-sn" }, ...nNew.map((n) => el("span", { title: t("novas assinaturas no trimestre", "new sign-ups in the quarter") }, n == null ? "" : `n ${big(n, 1)}`))),
    el("div", { class: "smf-sy" }, ...[0, 20, 40, 60, 80, 100].map((y) => el("span", { style: { bottom: `${y}%` } }, `${y}%`))),
    el("div", { class: "smf-plot" }, ...[20, 40, 60, 80].map((y) => el("i", { class: "smf-gl", style: { bottom: `${y}%` } })), ...cols),
    el("div", { class: "smf-sx" }, ...labels.map((q) => el("span", { title: q }, q))),
    el("div", { class: "smf-keys" }, ...parts.map((q, k) => el("span", {}, sw(k), partName(q)))));
}

function priceForm(add: (row: Json) => Promise<void>, merchant: string, country: Region): HTMLElement {
  const plan = el("input", { class: "field sm", placeholder: t("Plano (ex.: Standard)", "Plan (e.g. Standard)"), "aria-label": t("Plano", "Plan"), onkeydown: guardKeys });
  const kind = choose([["plan", t("plano", "plan")], ["addon", t("membro extra", "extra member")]], "plan", () => {}, t("Tipo", "Kind"));
  const price = el("input", { class: "field sm num smf-num", type: "number", step: "0.01", min: "0", placeholder: t("Preço", "Price"), "aria-label": t("Preço", "Price"), onkeydown: guardKeys });
  const cur = el("input", { class: "field sm smf-cur", value: country === "BR" ? "BRL" : "USD", maxlength: "3", "aria-label": t("Moeda", "Currency"), onkeydown: guardKeys });
  const from = el("input", { class: "field sm", type: "date", "aria-label": t("Em vigor desde", "In force from"), onkeydown: guardKeys });
  const to = el("input", { class: "field sm", type: "date", "aria-label": t("Em vigor até (vazio = hoje)", "In force until (empty = still)"), onkeydown: guardKeys });
  const aud = choose([["new", t("novos assinantes", "new members")], ["existing", t("assinantes atuais", "existing members")]], "new", () => {}, t("Público", "Audience"));
  const tax = el("input", { type: "checkbox", checked: country === "BR", "aria-label": t("Preço com imposto", "Price includes tax") });
  const addons = el("input", { class: "field sm num smf-num", type: "number", step: "1", min: "0", max: "5", value: "0", "aria-label": t("Máximo de membros extras", "Most extra members"),
    title: t("Quantos membros extras (0 a 5) podem somar-se a este plano", "How many extra members (0 to 5) may be added to this plan"), onkeydown: guardKeys });
  const note = el("input", { class: "field sm smf-pnote", placeholder: t("Nota ou fonte (URL)", "Note or source (URL)"), "aria-label": t("Nota", "Note"), onkeydown: guardKeys });
  const btn: HTMLButtonElement = el("button", { type: "button", class: "btn sm primary", onclick: async () => {
    const pv = Number(price.value), ccy = cur.value.trim().toUpperCase(), nt = note.value.trim();
    if (!plan.value.trim() || !(pv > 0) || !/^\d{4}-\d{2}-\d{2}$/.test(from.value)) {
      toast(t("Preencha plano, preço e a data de início", "Fill in the plan, the price and the start date"));
      return;
    }
    if (!/^[A-Z]{3}$/.test(ccy)) { toast(t("Moeda: 3 letras (USD, BRL…)", "Currency: 3 letters (USD, BRL…)")); return; }
    if (to.value && to.value < from.value) { toast(t("A data final vem antes da inicial", "The end date is before the start date")); return; }
    btn.disabled = true;
    try {
      await add({ merchant, country, plan: plan.value.trim(), kind: kind.value, price: pv, currency: ccy,
        effective_from: from.value, effective_to: to.value || null, audience: aud.value, includes_tax: tax.checked,
        max_addons: Math.min(5, Math.max(0, Math.floor(Number(addons.value) || 0))),
        ...(/^https?:\/\/\S+$/i.test(nt) ? { source_url: nt } : { note: nt || null }) });
    } finally {
      if (btn.isConnected) btn.disabled = false;
    }
  } }, t("Adicionar", "Add"));
  return el("div", { class: "smf-pform" },
    el("div", { class: "smf-sub" }, t("Adicionar um preço (o classificador passa a usá-lo)", "Add a price point (the classifier uses it from then on)")),
    el("div", { class: "smf-line" }, plan, kind, price, cur, from, el("span", { class: "smf-hint" }, "→"), to, aud,
      el("label", { class: "smf-chk" }, tax, t("com imposto", "tax incl.")), el("label", { class: "smf-chk" }, t("extras", "add-ons"), addons), note, btn));
}

async function mixPage(p: Page): Promise<Out> {
  const { v, lang: lg } = p;
  const fc = await feedCtx(p, "mixBrand", /netflix/i);
  if (!fc || fc === "busy") return noFeeds(p, t("Mix de produtos", "Product Mix"), fc === "busy");
  if (isAgg(fc.feed)) return aggMix(p, fc);
  const P = prefs();
  const country: Region = isRegion(P.country) ? P.country : "US";
  p.row.append(cap(t("País", "Country")),
    seg(REGIONS.map((r) => [r, r] as const), country, (x) => { setPref({ country: x }); p.rerender(); }, t("País dos assinantes", "Subscribers' country")));
  if (!fc.brand) return noBrand(p, fc);
  const brand = fc.brand;
  // without a price table for the brand and country the mix fails: the price table and its form still show, so the
  // prices can be added (an aggregates feed was answered above)
  let mixErr: unknown = null;
  const d = await get(v, `/api/smf/mix?${qs({ feed: fc.id, brand, period: "Q", country })}`, 120_000)
    .catch((e: unknown): Json => { if (isAbort(e)) throw e; mixErr = e; return {}; });
  const merchant = str(d.brand) || brand;
  const pr = await soft(get(v, `/api/smf/prices?${qs({ merchant, country })}`, 60_000));
  const synthetic = fc.synthetic || !!d.synthetic;
  const periods = arr<unknown>(d.periods);
  const parts = mixStack(d, periods.length, lg);
  const nNew = periods.map((_, i) => num0(arr<unknown>(d.n_new)[i]) ?? parts.reduce<number | null>((s, q) => (q.n[i] == null ? s : (s ?? 0) + q.n[i]!), null));
  const qLabel = (per: unknown) => `${periodLabel(per, "Q", lg)}${obj(per).partial === true ? " *" : ""}`;

  const rows: Json[] = periods.map((per, i) => {
    const r: Json = { period: qLabel(per), end: periodDate(per), n: nNew[i], nc: num0(arr<unknown>(d.n_classified)[i]) };
    parts.forEach((q, k) => { r[`p${k}`] = q.pct[i]; });
    return r;
  }).reverse();
  const cols: Col<Json>[] = [
    { key: "period", label: t("Trimestre", "Quarter") },
    { key: "end", label: t("Fim", "End"), fmt: (x) => (x ? date(str(x)) : "") },
    ...parts.map((q, k): Col<Json> => ({ key: `p${k}`, label: `${partName(q)} %`, num: true, fmt: (x) => (isNum(x) ? num(x, 1) : "") })),
    { key: "n", label: t("Novas (n)", "New (n)"), num: true, fmt: (x) => (isNum(x) ? num(x, 0) : ""), headTitle: t("Novas assinaturas no trimestre", "New sign-ups in the quarter") },
    { key: "nc", label: t("Classificadas (n)", "Classified (n)"), num: true, fmt: (x) => (isNum(x) ? num(x, 0) : ""), headTitle: t("Novas assinaturas com um único plano possível", "New sign-ups that fit exactly one plan") },
  ];

  // the price table: the route's rows (add, delete your own), or else the classifier's copy from the mix answer, read-only
  const listed = Array.isArray(pr) ? pr : pr && typeof pr === "object" ? pr.rows ?? pr.prices ?? pr.price_table : null;
  const fromMix = !Array.isArray(listed);
  const prices = (fromMix ? arr<Json>(d.price_table) : arr<Json>(listed)).filter((r) => r && typeof r === "object");
  const changed = (msg: string) => { forget("/api/smf/prices"); forget("/api/smf/mix"); toast(msg); p.rerender(); };
  const addPrice = async (row: Json) => {
    try { await post("/api/smf/prices", { action: "add", ...row }); changed(t("Preço adicionado: as novas assinaturas são classificadas de novo", "Price added: new sign-ups are classified again")); }
    catch (e) { toast(`${t("Falha ao adicionar", "Could not add")}: ${msgOf(e)}`, 6000); }
  };
  const delPrice = async (r: Json, btn: HTMLButtonElement) => {
    const what = `${str(r.plan)} ${isNum(r.price) ? num(r.price, 2) : str(r.price)} ${str(r.currency)} (${date(str(r.effective_from))})`;
    if (!confirm(t(`Apagar o preço ${what}?`, `Delete the price ${what}?`))) return;
    btn.disabled = true;
    try {
      await post("/api/smf/prices", { action: "delete", id: r.id });
      changed(t("Preço apagado", "Price deleted"));
    } catch (e) {
      if (btn.isConnected) btn.disabled = false;
      toast(`${t("Falha ao apagar", "Delete failed")}: ${msgOf(e)}`, 6000);
    }
  };
  const priceCols: Col<Json>[] = [
    { key: "plan", label: t("Plano", "Plan") },
    { key: "kind", label: t("Tipo", "Kind"), fmt: (x) => (x === "addon" ? t("membro extra", "extra member") : x === "plan" ? t("plano", "plan") : str(x)) },
    { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => (isNum(x) ? num(x, 2) : str(x)) },
    { key: "currency", label: t("Moeda", "Currency") },
    { key: "effective_from", label: t("Desde", "From"), fmt: (x) => (x ? date(str(x)) : "") },
    { key: "effective_to", label: t("Até", "To"), fmt: (x) => (x ? date(str(x)) : t("em vigor", "current")) },
    { key: "audience", label: t("Público", "Audience"), fmt: (x) => (x === "new" ? t("novos", "new") : x === "existing" ? t("atuais", "existing") : str(x)) },
    { key: "includes_tax", label: t("Com imposto", "Tax incl."), fmt: (x) => (x === true ? t("sim", "yes") : x === false ? t("não", "no") : "") },
    { key: "max_addons", label: t("Extras", "Add-ons"), num: true, fmt: (x) => (isNum(x) ? num(x, 0) : ""), headTitle: t("Máximo de membros extras sobre o plano", "Most extra members on top of the plan") },
    { key: "origin", label: t("Origem", "Origin"), fmt: (x) => (x === "seed" ? t("semente", "seed") : x === "user" ? t("você", "you") : str(x)) },
    { key: "note", label: t("Nota / fonte", "Note / source"), raw: (r) => [str(r.note), str(r.verified_by), str(r.source_url)].filter(Boolean).join(" · "), fmt: (_x, r) => {
      const n = labelOf(r.note, lg) || labelOf(r.verified_by, lg);
      const tip = [str(r.note), str(r.verified_by), str(r.source_url)].filter(Boolean).join("\n") || undefined;
      return r.source_url ? el("a", { href: str(r.source_url), target: "_blank", rel: "noopener noreferrer", title: tip }, n || t("fonte", "source")) : el("span", { title: tip }, n);
    } },
    ...(fromMix ? [] : [{ key: "_del", label: "", raw: () => "", fmt: (_x: unknown, r: Json) => {
      if (r.origin !== "user" || r.id == null) return el("span", { class: "smf-hint", title: t("Preço semente: não se apaga (adicione uma linha sua para corrigi-lo)", "Seed price: it cannot be deleted (add a row of your own to correct it)") }, "");
      const b: HTMLButtonElement = el("button", { type: "button", class: "btn sm ghost danger", onclick: (e: Event) => { e.stopPropagation(); void delPrice(r, b); } }, t("Apagar", "Delete"));
      return b;
    } } as Col<Json>]),
  ];

  // the approximate state sales tax the classifier applies (US)
  const tax = obj(pr && typeof pr === "object" && !Array.isArray(pr) ? pr.sales_tax : null);
  const rates = Object.entries(obj(tax.states)).map(([st, xs]) => {
    const list = arr<Json>(xs).filter((x) => x && typeof x === "object");
    const now = list.find((x) => x.to == null) ?? list[list.length - 1];
    return isNum(now?.rate) ? `${st} ${pct(now.rate, 2)}` : st;
  });
  const taxLine = country === "US" && rates.length
    ? el("div", { class: "smf-hint", title: [labelOf(tax.basis, lg), rates.join(" · ")].filter(Boolean).join("\n\n") },
      t(`Imposto sobre vendas: alíquotas estaduais aproximadas de ${rates.length} estados${tax.as_of ? ` (tabela de ${date(str(tax.as_of))})` : ""}, sem impostos locais; passe o mouse para ver.`,
        `Sales tax: approximate state rates for ${rates.length} states${tax.as_of ? ` (table of ${date(str(tax.as_of))})` : ""}, local taxes excluded; hover to see them.`))
    : null;

  const mixBody: (HTMLElement | null)[] = mixErr
    ? [el("div", { class: "note warn" }, msgOf(mixErr)),
       hint(t("Sem tabela de preços para esta marca e país, o mix não sai: adicione os preços dos planos abaixo (ou troque o país).",
         "Without a price table for this brand and country there is no mix: add the plans' prices below (or switch the country)."))]
    : [parts.some((q) => q.pct.some((x) => x != null && x > 0)) ? stackChart(periods, parts, nNew, lg)
        : emptyBox(t("Sem novas assinaturas para classificar neste feed e país.", "No new sign-ups to classify in this feed and country.")),
       hint(t("Classificadas pelo valor da primeira cobrança: o preço do plano em vigor na data, mais membros extras e o imposto do estado quando conhecido (senão 0,5 % de tolerância). Ambíguo = mais de um plano possível; não classificado = nenhum.",
         "Classified by the amount of the first charge: the plan price in force on that date, plus extra members and the state's sales tax when known (else a 0.5 % tolerance). Ambiguous = more than one plan fits; unclassified = none.")),
       d.weighted ? hint(t("Participações ponderadas pelos pesos do painel; n é a contagem sem peso.", "Shares weighted by the panel weights; n is the unweighted count.")) : null,
       periods.some((per) => obj(per).partial === true) ? hint(t("* trimestre parcial (fora da cobertura do painel)", "* partial quarter (outside the panel's coverage)")) : null];

  fill(p.root,
    synthetic ? demoBanner() : null,
    card([`${brand} — ${t("novas assinaturas por plano, % do trimestre", "new sign-ups by plan, % of the quarter")} · ${country}${d.currency ? ` (${str(d.currency)})` : ""}`, d.fixture ? fixtureBadge() : null],
      [fc.ticker ? tickerBtn(p, fc.ticker) : null], ...mixBody),
    mixErr ? null : card([t("Participação por trimestre", "Share by quarter")], [], rows.length ? el("div", { class: "smf-scrollx" }, table(rows, cols)) : emptyBox(t("Sem trimestres.", "No quarters."))),
    card([`${t("Tabela de preços", "Price points")} — ${merchant} · ${country}`], [],
      fromMix ? el("div", { class: "note warn" }, pr == null && mixErr ? t("A rota de preços não respondeu.", "The price route did not answer.")
        : t("A rota de preços não respondeu: esta é a cópia usada pelo classificador, só leitura.", "The price route did not answer: this is the classifier's copy, read-only.")) : null,
      prices.length ? el("div", { class: "smf-scrollx" }, table(prices, priceCols)) : emptyBox(t("Nenhum preço para este comerciante e país.", "No price for this merchant and country.")),
      taxLine,
      fromMix ? null : priceForm(addPrice, merchant, country)),
    notesBox([...notesOf(d.notes, lg), ...notesOf(pr && typeof pr === "object" && !Array.isArray(pr) ? pr.notes : null, lg)], lg));
  return {
    status: feedStatus(fc, { fixture: !!d.fixture, event: periods.length ? periodDate(periods[periods.length - 1]) : null, base: `${brand} · ${country} · Q` }),
    export: () => (mixErr ? tableExport(fileName(`smf_prices_${merchant}_${country}`), prices, priceCols.filter((c) => c.key !== "_del"))
      : tableExport(fileName(`smf_mix_${brand}_${country}`), rows, cols)),
  };
}

// ---------------------------------------------------------------- Cohorts

/** The cohort dimensions of /api/smf/cohorts (members carry them); channel and new vs returning are breakouts of
 *  Observed, where they belong to the transaction rather than to the member. */
const DIMS: readonly [string, string, string][] = [["income_band", "Faixa de renda", "Income band"], ["age_band", "Faixa etária", "Age band"]];

async function cohortsPage(p: Page): Promise<Out> {
  const { v, lang: lg } = p;
  const fc = await feedCtx(p, "brand");
  if (!fc || fc === "busy") return noFeeds(p, t("Coortes", "Cohorts"), fc === "busy");
  const P = prefs();
  const dim = DIMS.find(([k]) => k === P.dim) ?? DIMS[0];
  // an aggregates feed offers the selected brand's own W / M / Q periods (plus all three when it has daily rows,
  // which the worker sums), falling back to the feed-level list; a transaction feed offers M / Q
  const pc = periodChoices(fc.feed, "cohorts", P.cperiod, fc.brandRow);
  const period = pc.period;
  p.row.append(
    cap(t("Dimensão", "Dimension")), choose(DIMS.map(([k, a, b]) => [k, t(a, b)] as const), dim[0], (x) => { setPref({ dim: x }); p.rerender(); }, t("Dimensão das coortes", "Cohort dimension")),
    cap(t("Período", "Period")), seg(PERIODS().filter(([k]) => (pc.periods as readonly string[]).includes(k)), period,
      (x) => { setPref({ cperiod: x }); p.rerender(); }, periodTip(fc.feed, fc.brandRow)),
  );
  if (!fc.brand) return noBrand(p, fc);
  const brand = fc.brand;
  let d: Json;
  try {
    d = await get(v, `/api/smf/cohorts?${qs({ feed: fc.id, brand, dim: dim[0], period })}`, 120_000);
  } catch (e) {
    const why = refusal(e);   // e.g. "this brand's rows come in [...]: choose one of them": the worker's words, not an empty chart
    if (why == null) throw e;
    return refusedPage(p, fc, why, `${brand} · ${dim[0]} · ${period}`);
  }
  const synthetic = fc.synthetic || !!d.synthetic;
  const periods = arr<unknown>(d.periods);
  const ser = arr<Json>(d.series).filter((s) => s && typeof s === "object" && s.cohort != null);
  const cc = cohortCols(fc.feed, ser);  // an aggregates feed: the vendor's sales y/y, no members
  const colors = colorsFor(ser.map((s) => str(s.cohort)));
  const lines: Line[] = ser.map((s, k) => ({ name: cohortLabel(s.cohort, lg), color: colors[k], pts: zipPoints(periods, arr(s.yoy)) }))
    .filter((l) => l.pts.some(([, x]) => x != null));
  const rows: Json[] = periods.map((per, i) => {
    const r: Json = { period: `${periodLabel(per, period, lg)}${obj(per).partial === true ? " *" : ""}`, end: periodDate(per) };
    ser.forEach((s, k) => { r[`y${k}`] = num0(arr(s.yoy)[i]); r[`s${k}`] = num0(arr(s.sales_norm)[i]); r[`m${k}`] = num0(arr(s.members)[i]); });
    return r;
  }).reverse();
  const cols: Col<Json>[] = [
    { key: "period", label: t("Período", "Period") },
    { key: "end", label: t("Fim", "End"), fmt: (x) => (x ? date(str(x)) : "") },
    ...ser.flatMap((s, k): Col<Json>[] => {
      const nm = cohortLabel(s.cohort, lg);
      const out: Col<Json>[] = [{ key: `y${k}`, label: `${nm} ${t("a/a", "y/y")}`, num: true, fmt: (x) => (isNum(x) ? sp(x, 1) : ""), cls: signCls }];
      // a column no cohort has a value in is left out (an aggregates feed has no members)
      if (cc.norm) out.push(cc.agg
        ? { key: `s${k}`, label: `${nm} · ${t("vendas normalizadas", "normalised sales")}`, num: true, fmt: (x) => (isNum(x) ? lvl(x) : ""),
            headTitle: t("Vendas que o fornecedor entregou já normalizadas pelo painel dele (panel_normalized)", "Sales the vendor delivered already normalised by its own panel (panel_normalized)") }
        : { key: `s${k}`, label: `${nm} · ${t("vendas/mil membros", "sales/1k members")}`, num: true, fmt: (x) => (isNum(x) ? lvl(x) : ""),
            headTitle: t("Vendas por 1.000 membros ativos da coorte", "Sales per 1,000 active members of the cohort") });
      if (cc.members) out.push({ key: `m${k}`, label: `${nm} · ${t("membros", "members")}`, num: true, fmt: (x) => (isNum(x) ? num(x, 0) : "") });
      return out;
    }),
  ];
  const srcP = str(d.source_period);
  fill(p.root,
    synthetic ? demoBanner() : null,
    card([`${brand} — ${t("vendas observadas a/a por", "observed sales y/y by")} ${t(dim[1], dim[2]).toLowerCase()}`, d.fixture ? fixtureBadge() : null],
      [fc.ticker ? tickerBtn(p, fc.ticker) : null],
      lines.length ? lineChart(v, lines, { fmt: (x) => sp(x, 1), zero: true, height: 300 })
        // no y/y: less than a year of data, or no cohort rows at all for this period (then "a year" would be false)
        : emptyBox(cohortGap(ser) === "short"
          ? t("Sem variação anual por coorte: o feed precisa de mais de um ano de dados desta marca.", "No year-on-year change by cohort: the feed needs more than a year of this brand's data.")
          : t(`Sem coortes por ${t(dim[1], dim[2]).toLowerCase()} desta marca neste período.`, `No ${t(dim[1], dim[2]).toLowerCase()} cohorts for this brand in this period.`)),
      dim[0] === "income_band" ? bandDef(d.band_def ?? fc.feed.band_def, lg) : null,
      srcP && srcP !== period ? hint(t(`Agregados do fornecedor em períodos ${srcP}, somados para ${period}.`,
        `The vendor's aggregates come in ${srcP} periods, summed to ${period}.`)) : null,
      el("div", { class: "smf-line" }, cc.agg
        ? hint(t("A/A das vendas do fornecedor por coorte, como entregues: um feed de agregados não tem membros do painel, então não há a normalização por mil membros ativos (as vendas só vêm normalizadas quando o próprio fornecedor as entrega assim). O canal fica em Observado → Quebra.",
          "Y/Y of the vendor's sales by cohort, as delivered: an aggregates feed has no panel members, so there is no per-1,000-active-members normalisation (the sales are normalised only when the vendor delivers them so). Channel is in Observed → Breakout."))
        : hint(t("A/A das vendas por mil membros ativos de cada coorte (corrige mudanças no tamanho do painel). Canal e novos × recorrentes ficam em Observado → Quebra.",
          "Y/Y of sales per 1,000 active members of each cohort (corrects for changes in the panel's size). Channel and new vs returning are in Observed → Breakout.")),
        // new vs returning needs each member's history: the worker refuses it on an aggregates feed
        cc.agg ? null : el("button", { type: "button", class: "btn sm ghost", onclick: () => { setPref({ breakout: "new_returning" }); p.go("OBSERVED"); } }, t("Novos × recorrentes", "New vs returning")))),
    card([cc.agg ? t("Por coorte (agregados do fornecedor)", "By cohort (vendor aggregates)") : t("Vendas por mil membros e membros, por coorte", "Sales per 1k members and members, by cohort")], [],
      rows.length && ser.length ? el("div", { class: "smf-scrollx" }, table(rows, cols)) : emptyBox(t("Sem coortes.", "No cohorts.")),
      periods.some((per) => obj(per).partial === true) ? hint(t("* período parcial (fora da cobertura do painel): sem variação anual", "* partial period (outside the panel's coverage): no year-on-year change")) : null),
    notesBox(d.notes, lg));
  return {
    status: feedStatus(fc, { fixture: !!d.fixture, event: periods.length ? periodDate(periods[periods.length - 1]) : null, base: `${brand} · ${dim[0]} · ${period}` }),
    export: () => tableExport(fileName(`smf_cohorts_${brand}_${dim[0]}_${period}`), rows, cols),
  };
}

// ---------------------------------------------------------------- the function

const PAGES: Record<Tab, (p: Page) => Promise<Out>> = { PANELS: panelsPage, FEEDS: feedsPage, OBSERVED: observedPage, MIX: mixPage, COHORTS: cohortsPage };
const LOADING: Record<Tab, string> = {
  PANELS: "Census / FRED / CARTS / Visa / Stone / IBGE / BCB", FEEDS: "smfeeds", OBSERVED: "smfeeds", MIX: "smfeeds", COHORTS: "smfeeds",
};

register({
  name: "SMF",
  aliases: ["SMDF", "PBSM"],
  title: ["PersonalBB Second Measure — feeds de dados", "PersonalBB Second Measure — data feeds"],
  tails: ["PANELS", "FEEDS", "OBSERVED", "MIX", "COHORTS", "US", "BR"],
  usage: "SMF [PANELS|FEEDS|OBSERVED|MIX|COHORTS] [US|BR]",
  examples: ["SMF", "SMF PANELS BR", "SMF FEEDS", "SMF MIX"],
  help: [
    "PersonalBB Second Measure: gasto por categoria em painéis públicos e análise dos feeds de painel de cartão que você importa. Painéis (US ou BR): mapa de calor da variação anual por categoria e mês (Census/FRED, Chicago Fed CARTS, Visa Spending Momentum; Stone IVS, IBGE PMC, Pix do BCB) com a base de cada série e os tickers ligados (abrem ALTD), gráfico dos painéis escolhidos (variação anual ou nível) e gasto por faixa de renda do NY Fed (EHI, nominal ou real). Feeds: lista, importação de CSV ou CSV.GZ deste computador com prévia, mapeamento de colunas para o esquema canônico (transações ou agregados), um arquivo de membros opcional para um feed de transações e opções do arquivo (sinal do valor, datas e decimal lidos das primeiras linhas, moeda, codificação, faixas de renda), relatório das linhas rejeitadas com os motivos, feed DEMO sintético e exclusão. Observado: vendas, transações, clientes, tíquete médio, transações e vendas por cliente e vendas por mil membros de uma marca por semana, mês ou trimestre (num feed de agregados, os que as linhas dele permitem), com quebra por faixa de renda, canal ou novos e recorrentes. Mix de produtos: participação de cada plano nas novas assinaturas por trimestre (barras de 100 %, ambíguas e não classificadas à parte, n por trimestre) e a tabela de preços do classificador, onde você acrescenta ou apaga os seus preços. Coortes: variação anual das vendas por mil membros ativos, por faixa de renda ou etária. Dados de cartão por empresa não são gratuitos: sem um feed licenciado só há o DEMO, marcado como dados sintéticos em toda tela.",
    "PersonalBB Second Measure: category spend from public panels and analysis of the card panel feeds you import. Panels (US or BR): heatmap of the year-on-year change by category and month (Census/FRED, Chicago Fed CARTS, Visa Spending Momentum; Stone IVS, IBGE PMC, BCB Pix) with each series' basis and its linked tickers (they open ALTD), a chart of the chosen panels (year-on-year or level) and the NY Fed's spending by income band (EHI, nominal or real). Feeds: list, import of a CSV or CSV.GZ file on this computer with a preview, a column map to the canonical schema (transactions or aggregates), an optional member file for a transaction feed and file options (amount sign, dates and decimal read from the first rows, currency, encoding, income bands), a report of the rejected rows with the reasons, the synthetic DEMO feed and deletion. Observed: a brand's sales, transactions, customers, average transaction value, transactions and sales per customer and sales per 1,000 members by week, month or quarter (on an aggregates feed, those its rows allow), broken out by income band, channel or new and returning customers. Product Mix: each plan's share of new sign-ups by quarter (100 % bars, ambiguous and unclassified apart, n per quarter) and the classifier's price table, where you add or delete your own prices. Cohorts: year-on-year change of sales per 1,000 active members, by income or age band. Company-level card data is not free: without a licensed feed there is only the DEMO feed, marked as synthetic data on every screen.",
  ],
  async render(v: View) {
    const lg = lang();
    const o = parseTails(v.ctx.tails);
    const P = prefs();
    const tab: Tab = o.tab ?? (isTab(P.tab) ? P.tab : "PANELS");
    const region: Region = o.region ?? (isRegion(P.region) ? P.region : "US");
    setPref(tab === "PANELS" ? { tab, region } : { tab });
    const go = (x: Tab, r: Region = region) => { if (!v.signal.aborted) v.retail(toTails({ tab: x, region: r })); };
    const rerender = () => go(tab, region);
    const row = el("div", { class: "toolbar smf-bar" });
    const tabs = TABS.map((x, i) => ({ label: t(...TAB_NAMES[x]), n: i + 1, on: x === tab, run: () => go(x) }));
    numberKeys(v, (n) => (n >= 1 && n <= TABS.length ? (go(TABS[n - 1]), true) : false));
    v.tool.replaceChildren(withBar(v, {
      title: "PersonalBB Second Measure",
      cmds: [["ALTD", t("Dados alternativos por empresa", "Alternative data by company")], ["ALT", t("Dados alternativos BR", "Brazil alternative data")],
        ["NOWC", t("Nowcast da atividade", "Activity nowcast")]],
      refresh: () => { forget("/api/spend/"); forget("/api/smf/"); rerender(); },
    }, el("div", { class: "fa-stack" }, tabsRow(tabs), row)));
    v.subtitle(`${t(...TAB_NAMES[tab])}${tab === "PANELS" ? ` · ${region}` : ""}`);
    loading(v, LOADING[tab]);
    const root = el("div", { class: "smf-root" });
    let out: Out;
    try {
      out = await PAGES[tab]({ v, lang: lg, tab, region, row, root, rerender, go });
    } catch (e) {
      return showError(v, e);
    }
    if (v.signal.aborted) return;
    fill(v.body, root);
    keepScroll(v, tab, root);
    if (out.export) v.setExport(out.export);
    v.status(out.status);
  },
});
