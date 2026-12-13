// The head of CHART and SERIES, in the terminal's GP layout — the crimson bar (94 Suggested Charts · 96 Actions · 97 Edit),
// the field line (dates, field, estimate tenor, currency, Mov Avgs, Key Events, the last study's parameters, undo / redo) and
// one row of keys — and everything those open: the menus, the field list, the dialogs (averages, study, series, deviation
// lines, save graph), the Edit Chart column. The plots are charts.ts.
import type { IChartApi, ISeriesApi, SeriesType, Time } from "lightweight-charts";
import { ctxToCommand, macroId, withMarket } from "../command";
import { cssVar } from "../design/theme";
import { t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, head, menuAct, redBar } from "../screen";
import { terminalChrome } from "../shell/bbterm";
import { secBox } from "../shell/secbox";
import { load, save } from "../state";
import type { View } from "../types";
import { el, toast } from "../ui";
import {
  CURRENCIES, FREQS, FREQ_RANK, UndoStack, addTail, adds, chartTitleOf, devFactors, eventStyleOf, formatMas, hasDist, isBandChart, isInverted, keepOnSuggest, masOf, serProps,
  studyTarget, suggested, swapMain, withChartTitle, withSer, withStudyParams,
  type Edit, type SerProps,
} from "./chart-core";
import { addDataField, bold, browseDialog, matchFields, relatedMenu, type AddHost } from "./chartadd";
import { LAST_PX, fieldList, isSeries, type FieldDef, type FieldList, type Loaded, type Tenor } from "./chartdata";
import { chartDefaults, defaultBands, defaultMas, saveChartDefaults } from "./chartdefaults";
import { attachDistributionProfile } from "./chartdist";
import { ALL_PERIODS, EVENT_TYPES, maRows, showChartDefaults } from "./chartdlg";
import { openExprDialog, parseExprTails } from "./chartexpr";
import { showChartShortcuts, showTemplatesDialog } from "./chartpresets";
import { chartTheme, showChartThemes, type ThemePreview } from "./chartthemes";
import { chartDialog, closePopover, fitRow, icon, panelPrefs, popover, toHex, toolBtn, type BarSlots, type IconName } from "./charttools";
import type { DrawingLayer } from "./drawings";
import { loadDraft, saveDraft, saveToG } from "./chartsave";
import { comparisonMode } from "./chartsettings-core";
import "./chartedit.css";
import { findGraph, updateChartGraph } from "./graphlib";
import { STUDY_DEFS, STUDY_TAILS, isOverlayTail, needsBars, overlayTail, paramsOf, rangeDeviation, studiesPopover, studyLabel } from "./studies";
import { studyById } from "./studyregistry";
import "./gpterm.css";

export const PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "2Y", "5Y", "MAX"];
/** CHART's ranges: 1D / 3D / 5D are intraday windows, the rest daily ranges. */
export const CHART_PERIODS = ALL_PERIODS;
/** Intraday bar sizes (brapi / Yahoo / exchanges): tail, label, API interval, default range. */
export const INTERVALS: [tail: string, label: string, api: string, defRange: string][] = [
  ["1MIN", "1m", "1m", "1D"], ["2MIN", "2m", "2m", "1D"], ["5MIN", "5m", "5m", "5D"], ["15MIN", "15m", "15m", "5D"],
  ["10MIN", "10m", "5m", "3D"], ["30MIN", "30m", "30m", "1M"], ["1H", "1h", "1h", "1M"], ["90MIN", "90m", "90m", "3M"],
];
export const IRANGES: Record<string, string> = { "1D": "1d", "3D": "5d", "5D": "5d", "1M": "1mo", "3M": "3mo" };
export const FREQ_TAILS = FREQS.map((f) => f[0] as string);
export const isChartPeriod = (x: string) => CHART_PERIODS.includes(x) || /^\d+[DMY]$/.test(x);
export const isChartBar = (x: string) => BAR_TAILS.includes(x) || /^\d+MIN$/.test(x);
export const BAR_TAILS = [...INTERVALS.map((i) => i[0]), ...FREQ_TAILS];
/** Custom date range tail from the chart's date pickers: "2023-09-06..2024-09-05". */
export const RANGE = /^(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})$/;

export type Kind = "LINE" | "MTN" | "CANDLE" | "BARS" | "HA" | "HIST";
/** Chart types: tail, label, and whether the style needs open, high and low. */
export const KINDS: [kind: Kind, pt: string, en: string, ohlc: boolean][] = [
  ["LINE", "Linha", "Line", false], ["MTN", "Montanha", "Mountain", false], ["CANDLE", "Candles", "Candles", true],
  ["BARS", "Barras OHLC", "OHLC bars", true], ["HA", "Heikin-Ashi", "Heikin-Ashi", true],
  // HIST: one column per bar from zero, green/red by sign (a change field) or by the move from the previous bar (a price).
  ["HIST", "Histograma", "Histogram", false],
];
export const STYLES: string[] = KINDS.map((k) => k[0]);
/** The chart type in the tails; one that needs OHLC falls back to the mountain when the data has none (or is rebased). */
export function kindOf(tails: string[], ohlcOk: boolean, style = chartDefaults().style): Kind {
  const k = KINDS.find(([key]) => tails.includes(key))?.[0] ?? KINDS.find(([key]) => key === style)?.[0] ?? "MTN";
  return !ohlcOk && KINDS.find((x) => x[0] === k)![3] ? "MTN" : k;
}

/** Prefixes of CHART's own tails that hold a colon: anything else with one is a macro series id. */
const OWN = /^(ADD|SER|HIDE|COLOR|P|DEV|DEVF|MAS|NORM|FIELD|HORIZON|CCY|THEME|GRAPH|OV|MTF|EXPR|TITLE):/;
export const seriesIdOf = (tails: string[]) => tails.find((x) => /^[A-Z]{2,6}:/.test(x) && !OWN.test(x) && !x.includes("@"));
export const subjectOf = (v: View): string => (v.ctx.fn === "SERIES" ? seriesIdOf(v.ctx.tails) ?? "" : v.ctx.security ?? "");

export const fieldCode = (tails: string[]) => tails.find((x) => x.startsWith("FIELD:"))?.slice(6) ?? "PR005";
export const tenorOf = (tails: string[]) => tails.find((x) => x.startsWith("HORIZON:"))?.slice(8);
export const currencyOf = (tails: string[]) => { const c = tails.find((x) => /^CCY:[A-Z]{3}$/.test(x))?.slice(4); return c && CURRENCIES.includes(c) ? c : undefined; };
export const comparisonOf = (tails: string[]) => (tails.indexOf("VS") < 0 ? undefined : tails[tails.indexOf("VS") + 1]);
export const removeComparison = (tails: string[]) => { const i = tails.indexOf("VS"); return i < 0 ? tails : [...tails.slice(0, i), ...tails.slice(i + 2)]; };
export const seriesColor = (tails: string[], key: string, fallback: string) => {
  const own = serProps(tails, key).c;
  const c = tails.find((x) => x.startsWith(`COLOR:${key}:`))?.split(":").at(-1);
  return own ?? (c && /^[0-9a-f]{6}$/i.test(c) ? `#${c}` : fallback);
};
/** Colours of the added series, the averages… in order. */
export const palette = () => [2, 3, 8, 6, 7, 4, 5].map((i) => cssVar(`--series-${i}`));
export const maPalette = () => [cssVar("--series-8"), cssVar("--series-7"), cssVar("--series-6"), cssVar("--series-4")];
/** Is this panel's chart showing volume / the ratio pane / averages: its tails, else the defaults. */
export const isIntra = (tails: string[]) => tails.some((x) => INTERVALS.some(([tail]) => tail === x) || /^\d+MIN$/.test(x) || ["1D", "3D", "5D"].includes(x));
export const showsVolume = (tails: string[], intra = isIntra(tails), fallback = intra ? chartDefaults().intraVolume : chartDefaults().volume) =>
  tails.includes("SHOWVOL") || (!tails.includes("NOVOL") && fallback);
export const showsMas = (tails: string[]) => tails.includes("MOVAVGS") || (!tails.includes("NOMAS") && chartDefaults().maOn);
export const showsRatio = (tails: string[]) => !!comparisonOf(tails) && !tails.includes("NORATIO") && (tails.includes("SHOWRATIO") || chartDefaults().ratio);

/** VS display: rebased to 100 (performance) or each price on the same axis. An explicit tail wins; otherwise the user's last
 *  choice, so picking "Preço" once makes it the default. */
export const vsDefault = () => chartDefaults().normalization;
export const saveVsMode = (m: "PX" | "B100") => saveChartDefaults({ normalization: m });

/** A display toggle written as its tail (`on` / `off`), so a saved graph keeps it. */
export const toggleTail = (v: View, on: string, off: string, now: boolean) => v.retail([...v.ctx.tails.filter((x) => x !== on && x !== off), now ? off : on]);
/** DIST on / off; switched on over a chart without average & deviation lines, the main series gets them (the profile sits
 *  beside them). */
export function toggleDist(v: View) {
  const tails = v.ctx.tails, now = hasDist(tails, chartDefaults().distProfile);
  const rest = tails.filter((x) => x !== "DIST" && x !== "NODIST");
  v.retail(now ? [...rest, "NODIST"] : [...rest, ...(rest.some((x) => x.startsWith("DEV:")) ? [] : ["DEV:MAIN"]), "DIST"]);
}
/** Edit → Chart Title…: the title over the chart (TITLE:), kept with the chart and on its slides. */
export function editChartTitle(v: View) {
  const input = el("input", { class: "gp-field gp-wide", value: chartTitleOf(v.ctx.tails), maxlength: 120, placeholder: t("Título do gráfico", "Chart title"), "aria-label": t("Título do gráfico", "Chart title") });
  const form = el("form", { class: "gp-form", onsubmit: (e: SubmitEvent) => { e.preventDefault(); close(); v.retail(withChartTitle(v.ctx.tails, input.value)); } },
    el("label", {}, t("Título", "Title"), input), el("button", { type: "submit" }, t("Aplicar", "Apply")),
    el("button", { type: "button", onclick: () => { close(); v.retail(withChartTitle(v.ctx.tails, "")); } }, t("Remover", "Remove")));
  const close = chartDialog(v, t("Título do gráfico", "Chart Title"), form);
  input.focus();
  input.select();
}
/** Add Formula / Ratio Pane…: the expression is added with its range average and distribution when asked. */
export function addFormula(v: View, id: string, list: FieldList | null | undefined) {
  openExprDialog(v, id, list?.fields ?? [], list?.benchmarks ?? [], (tail, withDist) => {
    const spec = parseExprTails([tail])[0];
    if (!spec) return;
    const rest = v.ctx.tails.filter((x) => parseExprTails([x])[0]?.id !== spec.id && x !== `DEV:EXPR:${spec.id}` && (!withDist || x !== "NODIST"));
    v.retail([...rest, spec.tail, ...(withDist ? [`DEV:EXPR:${spec.id}`, ...(rest.includes("DIST") ? [] : ["DIST"])] : [])]);
  });
}

/** What a slide of this chart carries (present.ts takes it as SlideCaptureInput; loaded only when exporting). */
export interface ChartSlide {
  root: HTMLElement; title: string; subtitle?: string; badge?: string; source?: string; annotations?: string[];
  table?: { headers: string[]; rows: string[][] };
}

export type ChartPoint = { time: Time; value: number };
export interface PlotTarget {
  key: string; label: string; sub?: string; series: ISeriesApi<SeriesType>; points: () => ChartPoint[]; color: string;
  /** Security or series id behind it (ADD, CMP): promoting it makes it the chart's subject. */
  id?: string; tail?: string; field?: string; note?: string;
}

// ------------------------------------------------------------------ undo / redo
const stacks = new Map<number, { key: string; stack: UndoStack }>();
const drawLayers = new Map<number, { scope: string; layer: DrawingLayer }>();
const stackOf = (v: View): UndoStack => {
  const key = `${v.ctx.fn}|${subjectOf(v)}`;
  let s = stacks.get(v.panelId);
  if (!s || s.key !== key) stacks.set(v.panelId, (s = { key, stack: new UndoStack() }));
  return s.stack;
};
/** The chart's drawings take part in undo: charts.ts hands the layer over once it is built. */
export function trackDrawings(v: View, scope: string, layer: DrawingLayer) {
  drawLayers.set(v.panelId, { scope, layer });
  v.onDispose(() => { if (drawLayers.get(v.panelId)?.layer === layer) drawLayers.delete(v.panelId); });
}
export const drawingEdited = (v: View, scope: string, before: string) => { stackOf(v).push({ kind: "draw", scope, items: before }); undoPaint.get(v)?.(); };
/** Greys the undo / redo keys as the stack changes (a drawing does not redraw the bar). */
const undoPaint = new WeakMap<View, () => void>();

const wrapped = new WeakSet<View>();
/** Every edit of the chart (a change of its tails) goes on the panel's undo stack. */
export function recordEdits(v: View) {
  if (wrapped.has(v)) return;
  wrapped.add(v);
  const go = v.retail.bind(v);
  const undoing = { on: false };
  v.retail = (tails) => {
    if (!undoing.on && tails.join(" ") !== v.ctx.tails.join(" ")) stackOf(v).push({ kind: "tails", tails: [...v.ctx.tails] });
    go(tails);
  };
  const now = (e: Edit): Edit | null => {
    if (e.kind === "tails") return { kind: "tails", tails: [...v.ctx.tails] };
    const d = drawLayers.get(v.panelId);
    return d && d.scope === e.scope ? { kind: "draw", scope: e.scope, items: d.layer.snapshot() } : null;
  };
  const apply = (e: Edit | null) => {
    if (!e) return;
    if (e.kind === "tails") { undoing.on = true; go(e.tails); return; }
    const d = drawLayers.get(v.panelId);
    if (d && d.scope === e.scope) d.layer.restore(e.items);
    undoPaint.get(v)?.();
  };
  undoOf.set(v, { undo: () => apply(stackOf(v).undo(now)), redo: () => apply(stackOf(v).redo(now)) });
  // Ctrl+Z / Ctrl+Y while this panel is the active one (before the desktop's own layout undo, which takes them otherwise).
  const onKey = (e: KeyboardEvent) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || !v.body.closest(".panel.active")) return;
    const f = e.target as HTMLElement | null;
    if (f && (f.isContentEditable || f.matches("input, textarea, select"))) return;
    const k = e.key.toLowerCase(), redo = k === "y" || (k === "z" && e.shiftKey);
    if (k !== "z" && k !== "y") return;
    const s = stackOf(v);
    if (!(redo ? s.future.length : s.past.length)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    (redo ? undoOf.get(v)!.redo : undoOf.get(v)!.undo)();
  };
  document.addEventListener("keydown", onKey, true);
  v.onDispose(() => document.removeEventListener("keydown", onKey, true));
}
const undoOf = new WeakMap<View, { undo: () => void; redo: () => void }>();

// ------------------------------------------------------------------ the bar
export interface BarOpts {
  id: string; period: string; iv?: string; bar: string; kind: Kind; ohlc: boolean; mtf?: string[];
  field?: FieldDef; tenors?: Tenor[]; tenor?: string; list?: FieldList | null;
  /** Finest bar size the data has (a weekly series has no daily bars); intraday / currency: whether they mean anything. */
  minFreq?: string; intraday?: boolean; ccyOff?: string;
  sub?: Loaded;
  norm?: boolean;
}
export interface BarUi {
  slots: BarSlots;
  replay: HTMLButtonElement; paper: HTMLButtonElement;
  foot: HTMLElement | null;
  sidebar: HTMLElement;
  field: HTMLInputElement;
  host: AddHost;
  o: BarOpts;
  /** Filled by the chart once it is drawn; the menu entries that need them are greyed until then. */
  volumeDefault?: boolean;
  table?: () => void;
  clear?: () => void;
  deviations?: () => void;
  exportData?: () => { name: string; header: string[]; rows: (string | number | null | undefined)[][] };
  snapshot?: () => void;
  picture?: () => HTMLElement;
  /** The chart as a slide (Export Presentation, Add Slide to Deck). */
  slideInput?: () => ChartSlide;
  exportPresentation?: () => void;
  lastPrice?: () => number | null;
  addAlert?: (price: number) => void;
  preview?: () => ThemePreview[];
  onEvents?: (on: boolean) => void;
  eventsRefresh?: () => void;
  showStudies: (anchor: HTMLElement) => void;
  openDefaults: (section?: number) => void;
  plotMenu: (price: number | null) => MenuItem[];
}
const KIND_ICON: Record<Kind, IconName> = { LINE: "line", MTN: "mountain", CANDLE: "candle", BARS: "bars", HA: "ha", HIST: "hist" };
/** Bar sizes a period makes sense for, and the period kept when the bar size changes. */
const fits = (period: string, freq: string) => {
  const months: Record<string, number> = { "1M": 1, "3M": 3, "6M": 6, YTD: 11, "1Y": 12, "2Y": 24, "5Y": 60, MAX: 1200 };
  return (months[period] ?? 0) >= [0, 1, 6, 12, 24, 60][FREQ_RANK[freq] ?? 0];
};

export function chartBar(v: View, o: BarOpts): BarUi {
  recordEdits(v);
  const tails = v.ctx.tails;
  const defs = chartDefaults(), prefs = panelPrefs(v);
  const sec = v.ctx.security;
  const setPeriod = (p: string) => {
    let next = tails.filter((x) => !isChartPeriod(x) && !RANGE.test(x));
    if (["1D", "3D", "5D"].includes(p)) next = [...next.filter((x) => !isChartBar(x) && !x.startsWith("FIELD:")), o.iv ?? (p === "1D" ? defs.period1D : defs.period3D)];
    else if (o.iv && p in IRANGES) next = [...next.filter((x) => !isChartBar(x)), o.iv];
    else if (o.iv) next = next.filter((x) => !isChartBar(x) && x !== "GIPS" && x !== "GIPW");
    v.retail([...next, p]);
  };
  const setKind = (k: Kind) => v.retail([...tails.filter((x) => !STYLES.includes(x)), k]);
  const setBar = (tail: string) => {
    const intra = INTERVALS.some((i) => i[0] === tail);
    let next = tails.filter((x) => !isChartBar(x));
    // The range stays when it still means something at the new bar size; from / to intraday it goes back to the default.
    if (intra !== !!o.iv || (!intra && o.period && !fits(o.period, tail))) next = next.filter((x) => !isChartPeriod(x) && (!intra || !RANGE.test(x)));
    if (intra) next = next.filter((x) => !x.startsWith("FIELD:"));
    else next = next.filter((x) => x !== "GIPS" && x !== "GIPW");
    v.retail([...next, tail]);
  };
  const slots: BarSlots = { events: el("span", { class: "ct-slot" }), cmp: el("span", { class: "ct-cmp" }), right: el("span", { class: "ct-right" }), foot: null,
    params: el("div", { class: "gp-row gp-params" }), table: el("span", { class: "gp-table-slot" }), dates: el("span", { class: "gp-date" }) };
  const replay = toolBtn({ icon: "replay", label: "Replay", title: t("Replay: toca as barras históricas em sequência a partir de um ponto escolhido", "Replay: plays the historical bars in sequence from a chosen point") });
  const paper = toolBtn({ icon: "paper", label: "Paper", title: t("Paper trading: ordens simuladas sobre o preço (atrasado), sem corretora", "Paper trading: simulated orders on the (delayed) price, no broker") });
  replay.disabled = paper.disabled = true;  // enabled by chartModes once the bars are in
  const sidebar = el("aside", { class: "gp-editor", hidden: true, "aria-label": t("Editar gráfico", "Edit chart") });

  // ---- what the menus act on
  const studyTails = tails.filter((x) => STUDY_TAILS.includes(x) || isOverlayTail(x));
  const on = studyTails.filter((x) => STUDY_TAILS.includes(x));
  const applyStudies = (next: string[]) => {
    closePopover();
    const keep = v.ctx.tails.filter((x) => !STUDY_TAILS.includes(x) && !isOverlayTail(x));
    const ks = STUDY_TAILS.filter((k) => next.includes(k));
    v.retail([...keep, ...ks, ...ks.filter((k) => next.includes(overlayTail(k)) && STUDY_DEFS[k].group === "osc").map(overlayTail)]);
  };
  let targets: () => PlotTarget[] = () => [];
  const studiesBody = studiesPopover(studyTails, applyStudies, (k) => { closePopover(); studyDialog(v, k, targets()); });
  const setEvents = (x: boolean) => {
    prefs.events = x;
    check.checked = x;
    if (graph && x !== tails.includes("EVENTS")) return v.retail(x ? [...tails, "EVENTS"] : tails.filter((y) => y !== "EVENTS"));
    if (!x && tails.includes("EVENTS")) return v.retail(tails.filter((y) => y !== "EVENTS"));
    ui.onEvents?.(x);
  };
  const host: AddHost = {
    v, id: o.id,
    add: (id, field) => {
      const key = id === o.id ? "." : id;
      const tail = addTail(key, field);
      if (v.ctx.tails.includes(tail)) return toast(t("Já está no gráfico", "Already on the chart"));
      v.retail([...v.ctx.tails, tail]);
    },
    study: (k) => studyDialog(v, k, targets()),
    studiesOn: () => on,
    setEvents, eventsOn: () => prefs.events,
    eventTypes: () => chartDefaults().evTypes as unknown as Record<string, boolean>,
    setEventType: (k, x) => { saveChartDefaults({ evTypes: { ...chartDefaults().evTypes, [k]: x } }); ui.eventsRefresh?.(); },
    has: (id, field) => adds(v.ctx.tails).some((a) => a.id === id && a.field === field) || (field === "PR005" && comparisonOf(v.ctx.tails) === id),
  };

  // ---- crimson bar
  const gId = Number(tails.find((p) => /^GRAPH:\d+$/.test(p))?.slice(6));
  const graph = gId ? findGraph(gId) : undefined;
  /** The tails that redraw exactly this chart: the defaults it took are written down. */
  const fullTails = () => [...tails,
    ...(!tails.some((x) => x === "NOVOL" || x === "SHOWVOL") ? [showsVolume(tails, !!o.iv, ui.volumeDefault) ? "SHOWVOL" : "NOVOL"] : []),
    ...(!tails.some((x) => x === "NOMAS" || x === "MOVAVGS") ? [showsMas(tails) ? "MOVAVGS" : "NOMAS"] : []),
    ...(showsMas(tails) && !tails.some((x) => x.startsWith("MAS:")) ? ["MAS:" + defaultMas(defs, !!o.iv)] : []), ...(tails.some((x) => STYLES.includes(x)) ? [] : [o.kind]), ...(tails.some((x) => isChartPeriod(x) || RANGE.test(x)) || !o.period ? [] : [o.period]),
    ...(o.iv && !tails.some(isChartBar) ? [o.iv] : []), ...(prefs.events && !tails.includes("EVENTS") ? ["EVENTS"] : [])];
  const clean = (l: string[]) => l.filter((x) => !x.startsWith("GRAPH:") && x !== o.id);
  const changed = !!graph && clean(graph.tails).join(" ") !== clean(tails).join(" ");
  const draft = () => ({ security: o.id, tails: clean(fullTails()), title: graph?.title || chartTitleOf(tails) || ({
    LINE: t("Gráfico de linha", "Line Chart"), MTN: t("Gráfico de área", "Area Chart"), BARS: t("Gráfico de barras", "Bar Chart"),
    CANDLE: t("Gráfico de candles", "Candle Chart"), HA: "Heikin-Ashi", HIST: t("Histograma", "Histogram"),
  })[o.kind] });
  const saveAs = (share = false) => saveToG(v, draft(), graph?.tags ?? [], share);
  const saveGraph = () => {
    if (!graph) return saveAs();
    updateChartGraph(graph.id, { security: o.id, tails: clean(fullTails()) });
    toast(t(`G ${graph.id} salvo`, `G ${graph.id} saved`));
    v.retail(v.ctx.tails);
  };
  const image = (save: boolean) => {
    const root = ui.picture?.();
    if (root) void import("../panelimage").then((m) => (save ? m.savePanelPng(root, v.ctx) : m.copyPanelImage(root, v.ctx)));
  };
  const copy = (text: string, done: string) => void navigator.clipboard?.writeText(text).then(() => toast(done, 1800), () => toast(t("Não foi possível copiar", "Could not copy")));
  const bench = o.list?.benchmarks[0];
  const sugg = suggested(o.list?.kind ?? (isSeries(o.id) ? "SERIES" : ""), o.id, bench);
  const keepGraph = tails.filter((x) => x.startsWith("GRAPH:") || x === seriesIdOf(tails));
  const suggestItems = (): MenuItem[] => [
    { label: t("Gráficos prontos e templates…", "Chart Apps & Templates…"), run: later(() => showTemplatesDialog(v, o.id, v.ctx.tails)) },
    { label: t("Adicionar painel de fórmula / razão…", "Add Formula / Ratio Pane…"), disabled: !!o.iv, run: later(() => addFormula(v, o.id, o.list)) },
    ...sugg.map((s, i): MenuItem => ({ label: t(s.pt, s.en), ...(i ? {} : { sep: true, head: t("Sugeridos para este ativo", "Suggested for this security") }), run: () => {
      if (s.run) return v.run(s.run);
      if (s.tails?.includes("EVENTS")) prefs.events = true;
      v.retail([...new Set([...keepGraph, ...keepOnSuggest(tails), ...(s.tails ?? []).filter((x) => x !== "EVENTS")])]);
    } }))];
  /** The chart's slide, sent to the presentation module (loaded on first use only). */
  const present = (add: boolean) => {
    const slide = ui.slideInput?.();
    if (!slide) return;
    void import("./present").then((m) => (add ? m.addSlideToDeck(slide).then((n) => toast(t(`Slide adicionado ao deck (${n})`, `Slide added to the deck (${n})`), 1800))
      : m.openPresentationExport(v, slide))).catch((e) => toast(`${t("Falha na apresentação", "Presentation failed")}: ${e?.message ?? e}`));
  };
  const mtfRun = () => v.retail(o.mtf ? tails.filter((x) => x !== "MTF" && !x.startsWith("MTF:")) : [...tails, "MTF"]);
  const editAct = () => bar.querySelector<HTMLElement>('[data-n="97"]') ?? bar;
  const later = (f: () => void) => () => { setTimeout(f, 0); };
  const preview = () => ui.preview?.() ?? [];
  const menu = (n: number, label: string, items: () => MenuItem[]) =>
    actBtn(n, label, (a) => openMenu(a, items(), { cls: "gp-menu", plain: true, gap: 0 }), { arrow: true });
  const group = (label: string, submenu: MenuItem[], sep = true): MenuItem => ({ label, submenu, sep, run: () => {} });
  const dates = () => {
    const pickers = slots.dates!.querySelectorAll("input");
    const a = el("input", { type: "date", class: "gp-field", value: pickers[0]?.value, required: true });
    const b = el("input", { type: "date", class: "gp-field", value: pickers[1]?.value, required: true });
    const form = el("form", { class: "gp-form", onsubmit: (e: Event) => {
      e.preventDefault();
      if (b.value < a.value) return toast(t("Intervalo inválido", "Invalid date range"));
      close();
      v.retail([...tails.filter((x) => !isChartPeriod(x) && !RANGE.test(x) && (!o.iv || !isChartBar(x))),
        ...(o.iv ? ["DAILY"] : []), a.value + ".." + b.value]);
    } }, el("label", {}, t("De", "From"), a), el("label", {}, t("Até", "To"), b), el("button", {}, t("Aplicar", "Apply")),
      el("div", {}, ...CHART_PERIODS.map((p) => el("button", { type: "button", disabled: o.intraday === false && p.endsWith("D") && p !== "YTD", onclick: () => { close(); setPeriod(p); } }, p))));
    const close = chartDialog(v, t("Período", "Date Range"), form);
  };
  const normalization = () => {
    const form = el("div", { class: "gp-form" }, ...([["PX", t("Mesmo eixo", "Same Axis")], ["LAX", t("Eixos separados", "Separate Axes")],
      ["B100", "Base 100"], ["NORM:PCT", "%"], ["NORM:VIS", t("Base 100 na 1ª barra visível", "100 at the first visible bar")]]).map(([key, label]) =>
      el("button", { type: "button", onclick: () => { close(); v.retail([...tails.filter((x) => !["LAX", "B100", "PX"].includes(x) && !x.startsWith("NORM:")), key]); } }, label)));
    const close = chartDialog(v, t("Normalização", "Normalization"), form);
  };
  const bar: HTMLElement = redBar({
    ...(sec ? { sec } : { box: secBox({ label: o.id, placeholder: t("série, ex.: SGS:432", "series, e.g. SGS:432"),
      choices: (typed) => (/^[A-Z]{2,6}:\S+$/i.test(typed.trim()) ? [{ id: typed.trim().toUpperCase(), label: typed.trim().toUpperCase(), name: t("abrir a série", "open the series") }] : []),
      pick: (id) => v.run(`SERIES ${id.toUpperCase()}`) }) }),
    acts: [
      menuAct(94, t("Gráficos sugeridos", "Suggested Charts"), suggestItems),
      menu(96, t("Ações", "Actions"), () => [
        ...(graph ? [{ label: t(`Salvar G ${graph.id}`, `Save G ${graph.id}`), run: saveGraph, disabled: !changed }] : []),
        { label: t("Salvar como...", "Save As..."), run: later(() => saveAs()) },
        { label: t("Salvar e compartilhar...", "Save and Share..."), run: later(() => saveAs(true)) },
        { label: t("G - Meus gráficos", "G - My Graphs"), sep: true, run: () => v.run("G") },
        { label: t("Carregar rascunho salvo...", "Load a Saved Draft..."), run: later(() => loadDraft(v)) },
        group(t("Exportar", "Export"), [
          { label: t("Copiar imagem", "Copy image"), disabled: !ui.picture, sep: true, run: () => image(false) },
          { label: t("Salvar PNG", "Save PNG"), disabled: !ui.picture, run: () => image(true) },
          { label: t("Exportar apresentação (.pptx / PDF / SVG)…", "Export Presentation (.pptx / PDF / SVG)…"), disabled: !ui.slideInput, run: () => (ui.exportPresentation ? ui.exportPresentation() : present(false)) },
          { label: t("Adicionar slide ao deck", "Add Slide to Deck"), disabled: !ui.slideInput, run: () => present(true) },
          { label: t("Exportar dados (Excel / CSV)", "Export data (Excel / CSV)"), disabled: !ui.exportData, run: () => v.exportCsv?.() },
        ]),
        { label: t("Imprimir", "Print"), run: () => window.print() },
        { label: t("Tabela", "Table"), sep: true, disabled: !ui.table, run: () => ui.table?.() },
        group("PersonalBB", [
          { label: t("Salvar rascunho", "Save Draft"), run: () => saveDraft(draft()) },
          { label: t("Copiar comando (para enviar)", "Copy command (to send)"), run: () => copy(ctxToCommand(v.ctx), t("Comando copiado", "Command copied")) },
          { label: t("Snapshot reproduzível (SNAP)", "Reproducible snapshot (SNAP)"), disabled: !ui.snapshot, run: () => ui.snapshot?.() },
          { label: t("Criar alerta (SALT)…", "Set alert (SALT)…"), disabled: !sec, sep: true, run: () => (ui.addAlert && ui.lastPrice?.() != null ? alertDialog() : v.run(`${sec} SALT`)) },
          { label: t("Abrir em janela (Launchpad)", "Open in a window (Launchpad)"), run: () => v.run(`LP ${ctxToCommand(v.ctx)}`) },
          { label: t("Backtest de estratégia (BT)", "Backtest Strategy (BT)"), disabled: !sec, run: () => v.run(`${sec} BT`) },
          { label: t("Mapa global (MAPS)", "Global Map (MAPS)"), run: () => v.run(sec ? `MAPS ${sec}` : "MAPS") },
          { label: t("Temas…", "Themes…"), run: later(() => showChartThemes(v, preview)) },
          { label: "Replay", checked: replay.classList.contains("on"), disabled: replay.disabled, sep: true, head: t("Modos", "Modes"), run: () => replay.click() },
          { label: t("Múltiplos tempos gráficos", "Multiple timeframes"), checked: !!o.mtf, disabled: !sec, run: mtfRun },
          { label: "Paper trading", checked: paper.classList.contains("on"), disabled: paper.disabled, run: () => paper.click() }])]),
      menu(97, t("Editar", "Edit"), () => [
        { label: t("Ativos e dados...", "Securities & Data..."), run: later(() => void browseDialog(host)) },
        { label: t("Normalização...", "Normalization..."), run: later(normalization) },
        { label: t("Cores/Estilos do gráfico...", "Chart Colors/Styles..."), run: later(() => ui.openDefaults(5)) },
        { label: t("Período...", "Date Range..."), run: later(dates) },
        { label: t("Opções da legenda...", "Legend Options..."), run: later(() => ui.openDefaults(12)) },
        { label: t("Copiar dados para a área de transferência", "Copy Data to Clipboard"), sep: true, disabled: !ui.exportData, run: () => {
          const data = ui.exportData?.();
          if (data) copy([data.header, ...data.rows].map((r) => r.join("\t")).join("\n"), t("Dados copiados", "Data copied"));
        } },
        { label: t("Copiar imagem para a área de transferência", "Copy Image to Clipboard"), disabled: !ui.picture, run: () => image(false) },
        { label: t("Configurações das funções de gráfico...", "Chart Functions Settings..."), sep: true, run: later(() => ui.openDefaults()) },
        group(t("Configurações de dados", "Data Settings"), moreItems(v, o), false),
        group("PersonalBB", [
          { label: t("Desfazer", "Undo"), disabled: !stackOf(v).past.length, run: () => undoOf.get(v)?.undo() },
          { label: t("Refazer", "Redo"), disabled: !stackOf(v).future.length, run: () => undoOf.get(v)?.redo() },
          { label: `${t("Indicadores", "Indicators")}${on.length ? ` (${on.length})` : ""}…`, sep: true, run: later(() => ui.showStudies(editAct())) },
          { label: t("Linhas de média e desvio…", "Average & deviation lines…"), disabled: !ui.deviations, run: () => ui.deviations?.() },
          { label: t("Médias móveis…", "Moving averages…"), run: later(() => masDialog(v)) },
          { label: t("Editar gráfico", "Edit chart"), run: () => edit.click() },
          { label: t("Título do gráfico…", "Chart Title…"), run: later(() => editChartTitle(v)) },
          { label: t("Adicionar fórmula / razão…", "Add Formula / Ratio…"), disabled: !!o.iv, run: later(() => addFormula(v, o.id, o.list)) },
          { label: t("Perfil de distribuição (DIST)", "Distribution Profile (DIST)"), checked: hasDist(tails, defs.distProfile), sep: true, head: t("Exibição", "Display"), run: () => toggleDist(v) },
          { label: t("Sombrear faixa máx.–mín. (BAND)", "Band Chart Shading (BAND)"), checked: isBandChart(tails, defs.bandChart), disabled: !o.ohlc, run: () => toggleTail(v, "BAND", "NOBAND", isBandChart(tails, defs.bandChart)) },
          { label: t("Inverter escala de preço (INV)", "Invert Price Scale (INV)"), checked: isInverted(tails, defs.invertScale), run: () => toggleTail(v, "INV", "NOINV", isInverted(tails, defs.invertScale)) },
          { label: t("Marcadores de evento flutuantes", "Floating Event Markers"), checked: eventStyleOf(tails, defs.eventStyle) === "floating",
            run: () => toggleTail(v, "EVFLOAT", "EVAXIS", eventStyleOf(tails, defs.eventStyle) === "floating") },
          { label: t("Padrões do gráfico…", "Chart defaults…"), sep: true, run: () => ui.openDefaults() },
          { label: t("Atalhos de teclado (?)", "Keyboard Shortcuts (?)"), run: later(() => showChartShortcuts(v)) },
          { label: t("Apagar desenhos", "Clear drawings"), disabled: !ui.clear, run: () => ui.clear?.() },
          { label: t("Importar preços", "Import prices"), sep: true, run: () => v.run("IMPORT") }])]),
    ],
    right: [el("span", { class: "gp-title" }, graph ? `${changed ? "* " : ""}G ${graph.id}: ${graph.title}` : { MTN: t("Gráfico de área", "Area Chart"), LINE: t("Gráfico de linha", "Line Chart"),
      CANDLE: t("Gráfico de candles", "Candle Chart"), BARS: t("Gráfico de barras", "Bar Chart"), HA: "Heikin-Ashi", HIST: t("Histograma", "Histogram") }[o.kind])],
  });

  // ---- field line
  const fieldInput = fieldBox(v, o);
  const select = (label: string, options: [string, string][], value: string, prefix: string, off = "") => {
    const s = el("select", { class: "gp-field", "aria-label": label, title: off || label, disabled: !!off, onchange: () => {
      if (s.value === "browse") { s.value = value; return v.run(`${sec} EEG`); }
      v.retail([...tails.filter((x) => !x.startsWith(prefix)), ...(s.value === "local" ? [] : [`${prefix}${s.value}`])]);
    } }, ...options.map(([key, text]) => el("option", { value: key }, text)));
    s.value = value;
    return s;
  };
  const tenors = o.tenors ?? [];
  const check = el("input", { type: "checkbox", checked: prefs.events, onchange: () => setEvents(check.checked) });
  slots.events.append(el("label", {}, check, t("Eventos", "Key Events")),
    el("button", { type: "button", class: "gp-pen", title: t("Tipos de evento", "Event types"), "aria-label": t("Tipos de evento", "Event types"), onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement,
      EVENT_TYPES.map(([k, letter, pt, en]) => ({ label: `${letter}  ${t(pt, en)}`, checked: chartDefaults().evTypes[k], run: () => host.setEventType(k, !chartDefaults().evTypes[k]) })), { plain: true, cls: "fa-menu" }) }, icon("pencil")));
  const lastStudy = on.filter((k) => studyById(k)?.params.length).at(-1);
  const dev = tails.some((x) => x.startsWith("DEV:"));
  const undoBtn = (redo: boolean) => el("button", { type: "button", class: "gp-undo", disabled: !(redo ? stackOf(v).future.length : stackOf(v).past.length), title: redo ? t("Refazer (Ctrl+Y)", "Redo (Ctrl+Y)") : t("Desfazer (Ctrl+Z)", "Undo (Ctrl+Z)"),
    "aria-label": redo ? t("Refazer", "Redo") : t("Desfazer", "Undo"), onclick: () => (redo ? undoOf.get(v)?.redo() : undoOf.get(v)?.undo()) }, icon(redo ? "redo" : "undo"));
  const undoKey = undoBtn(false), redoKey = undoBtn(true);
  slots.params!.append(slots.dates!, fieldInput,
    ...(tenors.length ? [select(t("Prazo da estimativa", "Estimate horizon"), [...tenors.map((x): [string, string] => [x.key, `${/^\d{4}/.test(x.key) ? t(x.label[0], x.label[1]) : `${x.key} · ${t(x.label[0], x.label[1])}`}`]),
      ...(sec ? [["browse", t("Procurar…", "Browse...")] as [string, string]] : [])], o.tenor ?? tenors[0].key, "HORIZON:")] : []),
    select(t("Moeda", "Currency"), [["local", t("Moeda local", "Local CCY")], ...CURRENCIES.map((c): [string, string] => [c, c])], o.ccyOff ? "local" : currencyOf(tails) ?? "local", "CCY:", o.ccyOff),
    el("label", { class: "gp-mas" }, el("input", { type: "checkbox", checked: showsMas(tails), onchange: (e: Event) => {
      v.retail([...tails.filter((x) => x !== "MOVAVGS" && x !== "NOMAS"), (e.target as HTMLInputElement).checked ? "MOVAVGS" : "NOMAS"]);
    } }), t("Médias móveis", "Mov Avgs")),
    el("button", { type: "button", class: "gp-pen gp-mas", title: t("Médias móveis: tipo, período e cor", "Moving averages: type, period and colour"), "aria-label": t("Editar médias móveis", "Edit moving averages"), onclick: () => masDialog(v) }, icon("pencil")),
    slots.events,
    ...(lastStudy ? studyFields(v, lastStudy, targets) : dev ? bandFields(v) : []),
    el("span", { class: "ct-spacer" }), el("span", { class: "gp-undos" }, undoKey, redoKey));
  undoPaint.set(v, () => { undoKey.disabled = !stackOf(v).past.length; redoKey.disabled = !stackOf(v).future.length; });

  // ---- keys
  const periods = defs.tbPeriods.split(",").filter((p) => CHART_PERIODS.includes(p));
  const noIntra = o.intraday === false;
  const ranges = el("div", { class: "gp-ranges" }, ...CHART_PERIODS.filter((p) => periods.includes(p) || p === o.period).map((p) => {
    const off = noIntra && ["1D", "3D", "5D"].includes(p);
    return el("button", { class: `ct-per ${p === o.period && !o.mtf ? "on" : ""}`, "data-p": p, disabled: off, title: off ? t("Esta série não tem barras intradiárias", "This series has no intraday bars") : p, onclick: () => setPeriod(p) }, p === "MAX" ? t("Máx", "Max") : p);
  }));
  const kindName = (k: Kind) => { const x = KINDS.find((y) => y[0] === k)!; return t(x[1], x[2]); };
  const lineKind: Kind = o.kind === "LINE" ? "LINE" : "MTN", barKind: Kind = o.kind === "CANDLE" || o.kind === "HA" ? o.kind : "BARS";
  /** The line / area key and the bars / candles key (the chosen one blue: pressed again, it takes the other of its pair). */
  const typeKey = (k: Kind) => {
    const is = o.kind === k;
    const other: Kind = k === "MTN" ? "LINE" : k === "LINE" ? "MTN" : k === "BARS" ? "CANDLE" : "BARS";
    const title = is ? t(`${kindName(k)} — clique: ${kindName(other)}`, `${kindName(k)} — click: ${kindName(other)}`) : kindName(k);
    return el("button", { type: "button", class: `ct-icon ct-type${is ? " on" : ""}`, title, "aria-label": title, "aria-pressed": String(is), onclick: () => setKind(is ? other : k) }, icon(KIND_ICON[k === "MTN" ? "LINE" : k]));
  };
  const typeMore: HTMLElement = el("button", { type: "button", class: "ct-icon gp-typemore", title: t("Tipo de gráfico", "Chart type"), "aria-label": t("Tipo de gráfico", "Chart type"), "aria-haspopup": "menu",
    onclick: () => openMenu(typeMore, KINDS.map(([k, pt, en, needs]): MenuItem => ({ label: t(pt, en), checked: k === o.kind, disabled: needs && !o.ohlc, run: () => setKind(k) })), { plain: true, cls: "fa-menu" }) },
    el("i", { class: "gp-tri", "aria-hidden": "true" }));
  const type = el("span", { class: "gp-types" }, typeKey(lineKind));
  const quick = (k: Kind) => el("button", { class: "ct-icon ct-type" + (o.kind === k ? " on" : ""), type: "button", title: kindName(k), "aria-label": kindName(k), onclick: () => setKind(k) }, icon(KIND_ICON[k]));
  if (o.ohlc) {
    if (!defs.barButton && !defs.candleButton && !defs.haButton) type.append(typeKey(barKind));
    if (defs.barButton) type.append(quick("BARS"));
    if (defs.candleButton) type.append(quick("CANDLE"));
    if (defs.haButton) type.append(quick("HA"));
    if (defs.bandButton) type.append(el("button", { type: "button", class: "ct-btn" + (isBandChart(tails, defs.bandChart) ? " on" : ""),
      onclick: () => toggleTail(v, "BAND", "NOBAND", isBandChart(tails, defs.bandChart)) }, "Band"));
  }
  type.append(typeMore);
  const names = (tail: string) => FREQS.find((f) => f[0] === tail);
  const barNow = INTERVALS.find((i) => i[0] === o.bar) ?? (o.iv ? [o.iv, parseInt(o.iv) + "m"] : undefined);
  const barName = barNow ? barNow[1].replace(/m$/, " min").replace(/h$/, " h") : t(...(names(o.bar) ?? FREQS[0])[2]);
  const barKey: HTMLElement = el("button", { type: "button", class: "ct-icon ct-bs", title: `${t("Tamanho da barra", "Bar size")}: ${barName}`, "aria-label": `${t("Tamanho da barra", "Bar size")}: ${barName}`, "aria-haspopup": "menu",
    onclick: () => openMenu(barKey, [
      ...INTERVALS.map(([tail, label], i): MenuItem => ({ label: label.replace(/m$/, " min").replace(/h$/, " h"), checked: tail === o.bar, disabled: noIntra, ...(i ? {} : { head: t("Intradiário", "Intraday") }), run: () => setBar(tail) })),
      ...FREQS.map(([tail, , name], i): MenuItem => ({ label: t(name[0], name[1]), checked: tail === o.bar, disabled: (FREQ_RANK[tail] ?? 0) < (FREQ_RANK[o.minFreq ?? "DAILY"] ?? 0), ...(i ? {} : { head: t("Histórico", "History"), sep: true }), run: () => setBar(tail) })),
    ], { plain: true, cls: "fa-menu" }) }, barName, el("i", { class: "gp-tri", "aria-hidden": "true" }));
  let sideOpen = tails.includes("EDIT") || load("pbb.chart.editor", false);
  sidebar.hidden = !sideOpen;
  const edit = el("button", { type: "button", class: "ct-btn gp-edit", title: t("Editar gráfico", "Edit Chart"), "aria-pressed": String(sideOpen), onclick: () => {
    sideOpen = !sideOpen;
    save("pbb.chart.editor", sideOpen);
    sidebar.hidden = !sideOpen;
    edit.setAttribute("aria-pressed", String(sideOpen));
  } }, icon("pencil"), el("span", {}, t("Editar gráfico", "Edit Chart")));
  const related = el("button", { class: "ct-btn gp-related", type: "button", title: t("Dados relacionados", "Related data"), "aria-haspopup": "menu", onclick: () => void relatedMenu(related, host) },
    el("b", {}, "+"), el("span", {}, t("Dados relacionados", "Related Data")), el("i", { class: "gp-tri", "aria-hidden": "true" }));
  const more: HTMLElement = el("button", { class: "ct-content ct-cc", type: "button", title: t("Ajuste (splits, proventos) e comparação", "Adjustment (splits, dividends) and comparison"), "aria-haspopup": "menu",
    onclick: () => openMenu(more, moreItems(v, o), { plain: true, alignRight: true, cls: "fa-menu" }) }, icon("content"));
  slots.cmp.append(...(defs.tbRelated ? [related] : []), ...(defs.tbAdd ? [addDataField(host)] : []), more);
  if (!defs.tbTable) slots.table!.hidden = true;
  else slots.table!.append(el("button", { class: "ct-fbtn", disabled: true }, el("span", {}, t("Tabela", "Table"))));
  slots.right.append(el("button", { class: "ct-icon gp-cog", type: "button", title: t("Padrões do gráfico", "Chart defaults"), "aria-label": t("Padrões do gráfico", "Chart defaults"), onclick: () => ui.openDefaults() }, icon("cog")));
  const foot = el("div", { class: "ct-foot" });
  slots.foot = foot;
  const keys = el("div", { class: "gp-row gp-toolbar" }, ranges, barKey, ...(defs.tbTypes ? [type] : []), slots.table!, el("span", { class: "ct-spacer" }), ...(o.mtf ? mtfFrames(v, o.mtf) : []), slots.cmp, ...(defs.tbEdit ? [edit] : []), slots.right);
  const frame = head(bar, slots.params!, keys);
  frame.classList.add("gp-chrome");
  fitRow(v, slots.params!, ["p1", "p2", "p6", "p3", "p4", "p5"]);
  fitRow(v, keys, ["k1", "k2", "k3", "k4", "k5", "k6"]);
  v.tool.replaceChildren(frame);
  terminalChrome(v, { cls: "gp-term" });

  const alertDialog = () => {
    const last = ui.lastPrice?.() ?? 0;
    const input = el("input", { class: "gp-field", type: "number", step: "any", min: 0, value: String(last), "aria-label": t("Nível", "Level") });
    const form = el("form", { class: "gp-form", onsubmit: (e: SubmitEvent) => { e.preventDefault(); if (input.valueAsNumber > 0) { close(); ui.addAlert?.(input.valueAsNumber); } } },
      el("label", {}, t("Avisar quando o preço cruzar", "Alert when the price crosses"), input), el("button", { type: "submit" }, t("Criar alerta", "Create alert")),
      el("button", { type: "button", onclick: () => { close(); v.run(`${sec} SALT`); } }, t("Outras regras (SALT)", "Other rules (SALT)")));
    const close = chartDialog(v, t(`Alerta de preço · ${o.id}`, `Price alert · ${o.id}`), form);
  };
  const ui: BarUi = {
    slots, replay, paper, foot, sidebar, field: fieldInput, host, o,
    showStudies: (anchor) => popover(anchor, studiesBody),
    openDefaults: (section) => showChartDefaults(v, () => ({
      ...(o.iv ? { intraStyle: o.kind, intraMinutes: o.iv === "1H" ? 60 : parseInt(o.iv), ...(/^\d+D$/.test(o.period) ? { intraDays: parseInt(o.period) } : {}) } : { style: o.kind }),
      ...(isChartPeriod(o.period) && !o.iv ? (o.bar === "WEEKLY" ? { periodW: o.period } : o.bar === "DAILY" ? { period: o.period } : { periodM: o.period }) : {}),
      ...(o.iv && o.period === "1D" ? { period1D: o.iv } : {}), ...(o.iv && o.period === "3D" ? { period3D: o.iv } : {}),
      [o.iv ? "intraMas" : "mas"]: formatMas(masOf(tails, defaultMas(defs, !!o.iv))), maOn: showsMas(tails), [o.iv ? "intraVolume" : "volume"]: showsVolume(tails, !!o.iv),
      bandChart: isBandChart(tails, defs.bandChart), distProfile: hasDist(tails, defs.distProfile), invertScale: isInverted(tails, defs.invertScale),
      eventStyle: eventStyleOf(tails, defs.eventStyle), normalization: tails.find((x) => ["B100", "LAX", "PX"].includes(x) || x.startsWith("NORM:"))?.replace("NORM:", "").replace(/^100$/, "B100") ?? defs.normalization,
      ratio: !tails.includes("NORATIO") && (tails.includes("SHOWRATIO") || chartDefaults().ratio),
      events: prefs.events, news: prefs.news, track: prefs.track, drawings: prefs.side, foldLegend: prefs.fold, scale: prefs.scale, vap: tails.includes("VAP") || chartDefaults().vap,
      bands: devFactors(tails, defaultBands()).join(","), lineWidth: serProps(tails, "MAIN").w ?? chartDefaults().lineWidth,
      ...(seriesColor(tails, "MAIN", "") ? { lineColor: seriesColor(tails, "MAIN", "") } : {}),
    }), { palette: maPalette().map(toHex), section }),
    plotMenu: (price) => [
      ...(price !== null && ui.addAlert && sec ? [{ label: t(`Alerta em ${price.toFixed(2)}`, `Alert at ${price.toFixed(2)}`), run: () => ui.addAlert?.(price) }] : []),
      ...(price !== null && drawLayers.has(v.panelId) ? [{ label: t(`Linha horizontal em ${price.toFixed(2)}`, `Horizontal line at ${price.toFixed(2)}`), run: () => drawLayers.get(v.panelId)?.layer.addLine(price) }] : []),
      { label: t("Indicadores…", "Indicators…"), sep: price !== null, run: later(() => ui.showStudies(editAct())) },
      { label: t("Adicionar dados…", "Add data…"), run: later(() => void browseDialog(host)) },
      { label: t("Eventos", "Key events"), checked: prefs.events, run: () => setEvents(!prefs.events) },
      { label: t("Desfazer", "Undo"), disabled: !stackOf(v).past.length, sep: true, run: () => undoOf.get(v)?.undo() },
      { label: t("Copiar imagem", "Copy image"), disabled: !ui.picture, run: () => image(false) },
      { label: t("Propriedades (padrões)…", "Properties (defaults)…"), run: () => ui.openDefaults() },
    ],
  };
  setTargetsOf.set(ui, (f) => { targets = f; });
  // Right-click on the tab or the header: periods, chart type, every study (oscillators: also "over the price") and the modes.
  v.tabMenu?.(() => [
    ...CHART_PERIODS.filter((p) => !(noIntra && ["1D", "3D", "5D"].includes(p))).map((p, i) => ({ label: p, checked: p === o.period, ...(i ? {} : { head: t("PERÍODO", "PERIOD") }), run: () => setPeriod(p) })),
    ...KINDS.map(([k, pt, en, needs], i) => ({ label: t(pt, en), checked: o.kind === k, disabled: needs && !o.ohlc, ...(i ? {} : { head: t("TIPO", "TYPE"), sep: true }), run: () => setKind(k) })),
    ...Object.values(STUDY_DEFS).flatMap((d, i): MenuItem[] => {
      const isOn = studyTails.includes(d.tail), isOv = studyTails.includes(overlayTail(d.tail));
      return [
        { label: `${studyLabel(d)} — ${t(d.pt, d.en)}`, checked: isOn, ...(i ? {} : { head: t("INDICADORES", "STUDIES"), sep: true }),
          run: () => applyStudies(isOn ? studyTails.filter((x) => x !== d.tail && x !== overlayTail(d.tail)) : [...studyTails, d.tail]) },
        ...(d.group === "osc" && isOn ? [{ label: t(`   ${studyLabel(d)} sobre o preço`, `   ${studyLabel(d)} over the price`), checked: isOv,
          run: () => applyStudies(isOv ? studyTails.filter((x) => x !== overlayTail(d.tail)) : [...studyTails, overlayTail(d.tail)]) }] : []),
      ];
    }),
    { label: "Replay", disabled: replay.disabled, head: t("MODOS", "MODES"), sep: true, run: () => replay.click() },
    { label: "MTF", checked: !!o.mtf, disabled: !sec, run: mtfRun },
    { label: "Paper", disabled: paper.disabled, run: () => paper.click() },
  ]);
  return ui;
}
const setTargetsOf = new WeakMap<BarUi, (f: () => PlotTarget[]) => void>();
/** The series a study can be put on, for the dialogs (known once the chart is drawn). */
export const setTargets = (ui: BarUi, f: () => PlotTarget[]) => setTargetsOf.get(ui)?.(f);

/** The field box and its list of suggested fields (the fields this kind of security has). */
function fieldBox(v: View, o: BarOpts): HTMLInputElement {
  const cur = o.field ?? LAST_PX;
  const short = t(cur.short[0], cur.short[1]);
  const field = el("input", { class: "gp-field", value: short, size: 12, "aria-label": t("Campo do gráfico", "Chart field"), autocomplete: "off", spellcheck: "false", role: "combobox", title: t(cur.name[0], cur.name[1]) }) as HTMLInputElement;
  const list = el("div", { class: "gp-fields ct-pop-body", "aria-label": t("Campos sugeridos", "Suggested fields") });
  let fields: FieldDef[] = o.list?.fields ?? [], failed = "";
  const choose = (f: FieldDef) => {
    closePopover();
    const tails = v.ctx.tails;
    const intraday = isIntra(tails);
    const daily = f.code !== "PR005" && intraday;
    v.retail([...tails.filter((x) => !x.startsWith("FIELD:") && !x.startsWith("HORIZON:") && (!daily || (!isChartBar(x) && !isChartPeriod(x)))),
      ...(daily ? ["DAILY", "1Y"] : []), ...(f.code === "PR005" ? [] : [`FIELD:${f.code}`])]);
  };
  let query = "", sel = -1;
  const render = () => {
    const hits = matchFields(fields.length ? fields : [LAST_PX], query);
    sel = Math.min(sel, hits.length - 1);
    list.replaceChildren(el("strong", {}, query ? t("Campos", "Fields") : t("Campos sugeridos", "Suggested fields")), ...hits.map((f, i) => el("button", { type: "button", class: i === sel ? "sel" : "", title: t(f.source[0], f.source[1]), onclick: () => choose(f) },
      el("code", {}, f.code), el("span", {}, ...bold(t(f.name[0], f.name[1]), query)))), ...(!hits.length ? [el("p", {}, t("Nenhum campo com esse nome para este ativo.", "No field by that name for this security."))] : []),
      ...(failed ? [el("p", {}, `${t("Catálogo de campos indisponível", "Field catalogue unavailable")}: ${failed}`)] : fields.length ? [] : [el("p", {}, t("Carregando os campos…", "Loading the fields…"))]));
    if (!list.isConnected) popover(field, list);
  };
  const open = () => {
    if (!fields.length && !failed) fieldList(o.id).then((x) => { fields = x.fields; if (list.isConnected) render(); }, (e) => { failed = String(e?.message ?? e); if (list.isConnected) render(); });
    render();
  };
  field.addEventListener("focus", () => { field.select(); query = ""; sel = -1; open(); });
  field.addEventListener("click", () => { if (!list.isConnected) open(); });
  field.addEventListener("input", () => { query = field.value; sel = -1; render(); });
  field.addEventListener("keydown", (e) => {
    e.stopPropagation();
    const hits = matchFields(fields.length ? fields : [LAST_PX], query);
    if (e.key === "Escape") { closePopover(); field.value = short; field.blur(); }
    if (e.key === "Enter") { e.preventDefault(); const hit = hits[Math.max(0, sel)]; if (hit) choose(hit); }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (hits.length) sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + hits.length) % hits.length;
      render();
      list.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
    }
  });
  v.onDispose(closePopover);
  return field;
}

/** »: adjustment of the price history, comparison and how it is shown, one-click comparisons by market. */
function moreItems(v: View, o: BarOpts): MenuItem[] {
  const tails = v.ctx.tails, vs = comparisonOf(tails), go = (next: string[]) => v.retail(next);
  const adj = tails.includes("ADJ"), tr = tails.includes("RAW"), raw = tails.includes("SEMAJ");
  const noVs = removeComparison(tails);
  const { separate } = comparisonMode(tails, !!vs, vsDefault());
  const drop = (l: string[]) => l.filter((x) => x !== "ADJ" && x !== "RAW" && x !== "SEMAJ");
  const b3 = /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(o.id);
  const bench = o.list?.benchmarks ?? [];
  const daily = !o.iv && !isSeries(o.id);
  return [
    { label: t("Desdobramentos (padrão da fonte)", "Splits (the source's basis)"), head: t("Ajuste", "Adjust"), checked: !adj && !tr && !raw, disabled: !daily, run: () => go(drop(tails)) },
    { label: t("Desdobramentos + proventos (retorno total)", "Splits + dividends (total return)"), checked: adj, disabled: !daily, run: () => go([...drop(tails), "ADJ"]) },
    { label: t("Sem ajuste (como negociado, brapi)", "Unadjusted (as traded, brapi)"), checked: raw, disabled: !daily || !b3, run: () => go([...drop(tails), "SEMAJ"]) },
    { label: t("Só preço nas comparações com CDI / IPCA", "Price only against CDI / IPCA"), checked: tr, disabled: !daily, run: () => go([...drop(tails), ...(tr ? [] : ["RAW"])]) },
    ...bench.map((b, i): MenuItem => ({ label: b, checked: vs === b, ...(i ? {} : { head: t("Comparar com", "Compare with"), sep: true }), run: () => go(vs === b ? noVs : [...noVs, "VS", b]) })),
    { label: t("Outro ativo…", "Another security…"), ...(bench.length ? {} : { head: t("Comparar com", "Compare with"), sep: true }), run: () => setTimeout(() => {
      const inp = el("input", { class: "gp-field gp-wide", value: vs ?? "", placeholder: t("ticker, ex.: VALE3, AAPL US", "ticker, e.g. VALE3, AAPL US"), "aria-label": "Ticker" });
      const form = el("form", { class: "gp-form", onsubmit: (e: SubmitEvent) => {
        e.preventDefault();
        const p = inp.value.trim().toUpperCase().split(/\s+/);
        close();
        go(p[0] ? [...noVs, "VS", p[0].includes(":") ? p[0] : macroId(p[0]) ?? withMarket(p[0], p[1])[0]] : noVs);
      } }, el("label", {}, t("Comparar com", "Compare with"), inp), el("button", { type: "submit" }, "OK"));
      const close = chartDialog(v, t("Comparar", "Compare"), form);
      inp.focus();
    }) },
    ...(vs ? [
      { label: t("Base 100", "Base 100"), head: `VS ${vs}`, sep: true, checked: !!o.norm, run: () => { saveVsMode("B100"); go([...tails.filter((x) => x !== "PX" && x !== "B100" && x !== "LAX" && !x.startsWith("NORM:")), "B100"]); } },
      { label: t("Preço (mesmo eixo)", "Price (same axis)"), checked: !o.norm && !separate, run: () => { saveVsMode("PX"); go([...tails.filter((x) => x !== "PX" && x !== "B100" && x !== "LAX" && !x.startsWith("NORM:")), "PX"]); } },
      { label: t("Preço (eixo próprio, à esquerda)", "Price (own axis, left)"), checked: !o.norm && separate, run: () => go([...tails.filter((x) => x !== "PX" && x !== "B100" && x !== "LAX" && !x.startsWith("NORM:")), "LAX"]) },
      { label: t("Remover comparação", "Remove comparison"), run: () => go(noVs) }] : []),
  ];
}

/** Three frame pickers of the multi-timeframe view: bar size and window of each. */
function mtfFrames(v: View, frames: string[]): HTMLElement[] {
  const opts = [...INTERVALS.map((i) => [i[0], i[1]] as const), ["D", t("Diário", "Daily")] as const, ["W", t("Semanal", "Weekly")] as const, ["M", t("Mensal", "Monthly")] as const];
  const cur = [0, 1, 2].map((i) => frames[i]?.split("-") ?? ["", ""]);
  const commit = () => {
    const next = cur.filter((f) => f[0]).map((f) => (f[1] ? `${f[0]}-${f[1]}` : f[0]));
    v.retail([...v.ctx.tails.filter((x) => x !== "MTF" && !x.startsWith("MTF:")), "MTF", ...(next.length ? [`MTF:${next.join(",")}`] : [])]);
  };
  return [el("span", { class: "gp-frames" }, ...cur.map((f, i) => {
    const bars = el("select", { class: "gp-field", "aria-label": t(`Quadro ${i + 1}: barra`, `Frame ${i + 1}: bar`), onchange: () => { f[0] = bars.value; f[1] = ""; commit(); } },
      el("option", { value: "" }, "—"), ...opts.map(([k, name]) => el("option", { value: k }, name)));
    bars.value = f[0];
    const spans = INTERVALS.some((x) => x[0] === f[0]) ? ["1D", "5D", "1M", "3M"] : ["6M", "1Y", "2Y", "5Y", "MAX"];
    const span = el("select", { class: "gp-field", "aria-label": t(`Quadro ${i + 1}: período`, `Frame ${i + 1}: range`), disabled: !f[0], onchange: () => { f[1] = span.value; commit(); } }, el("option", { value: "" }, t("auto", "auto")), ...spans.map((p) => el("option", { value: p }, p)));
    span.value = f[1] ?? "";
    return el("span", {}, bars, span);
  }))];
}

// ------------------------------------------------------------------ dialogs
/** Moving averages of this chart (pencil of Mov Avgs). */
export function masDialog(v: View) {
  const tails = v.ctx.tails;
  const m = maRows(masOf(tails, defaultMas(chartDefaults(), isIntra(tails))), maPalette());
  const write = (dflt: boolean) => {
    const list = m.read();
    close();
    if (dflt) saveChartDefaults({ [isIntra(tails) ? "intraMas" : "mas"]: formatMas(list) });
    v.retail([...tails.filter((x) => !x.startsWith("MAS:") && x !== "MOVAVGS" && x !== "NOMAS"), "MOVAVGS", `MAS:${formatMas(list)}`]);
  };
  const close = chartDialog(v, t("Médias móveis", "Moving averages"), el("div", { class: "gp-targets" }, m.body), [
    el("button", { type: "button", onclick: () => write(true) }, t("Definir como padrão", "Set As Default")),
    el("button", { type: "button", "data-n": 1, onclick: () => write(false) }, "1) ", t("Atualizar", "Update"))]);
}

/** Parameters, look and target series of a study ("Add study to" / Edit Study). */
export function studyDialog(v: View, k: string, targets: PlotTarget[]) {
  const d = STUDY_DEFS[k], entry = studyById(k);
  if (!d) return;
  const tails = v.ctx.tails;
  const now = paramsOf(tails, k), look = serProps(tails, k);
  const inputs = (entry?.params ?? []).map((p) => ({ p, i: el("input", { class: "gp-field", type: "number", min: p.min, max: p.max, step: p.int ? 1 : 0.1, value: now[p.key] ?? p.def, "aria-label": t(p.pt, p.en) }) }));
  const color = el("input", { type: "color", value: toHex(look.c ?? cssVar("--series-2")), "aria-label": t("Cor", "Colour") });
  let ownColor = !!look.c;
  color.addEventListener("input", () => { ownColor = true; });
  const width = el("select", { class: "gp-field", "aria-label": t("Espessura", "Width") }, ...[1, 2, 3, 4].map((w) => el("option", { value: w }, `${w} px`)));
  width.value = String(look.w ?? 1);
  const dash = dashSelect(look.d ?? 0);
  const ov = d.group === "osc" ? el("input", { type: "checkbox", checked: tails.includes(overlayTail(k)) }) : null;
  const on = tails.some((x) => x === k || studyTarget(x)?.study === k);
  const list = targets.length ? targets.filter((x) => x.key !== "RATIO" || !needsBars(k)) : [];
  const boxes = list.map((x, i) => {
    const can = x.key === "MAIN" || !needsBars(k);
    return { x, box: el("input", { type: "checkbox", disabled: !can, checked: on ? tails.includes(x.key === "MAIN" ? k : `${k}@${x.key}`) : i === 0 }) };
  });
  const all = el("input", { type: "checkbox", "aria-label": t("Todas as séries", "All series"), onchange: () => boxes.forEach((b) => { if (!b.box.disabled) b.box.checked = all.checked; }) });
  const write = (dflt: boolean) => {
    const given = Object.fromEntries(inputs.map(({ p, i }) => [p.key, Number.isFinite(i.valueAsNumber) ? i.valueAsNumber : p.def]));
    close();
    if (dflt) save("pbb.chart.studies", { ...load<Record<string, Record<string, number>>>("pbb.chart.studies", {}), [k]: given });
    const chosen = boxes.length ? boxes.filter((b) => b.box.checked).map((b) => (b.x.key === "MAIN" ? k : `${k}@${b.x.key}`)) : [k];
    let next = [...tails.filter((x) => x !== k && x !== overlayTail(k) && studyTarget(x)?.study !== k && x !== `HIDE:${k}`), ...chosen, ...(ov?.checked && chosen.includes(k) ? [overlayTail(k)] : [])];
    next = withStudyParams(next, k, given, Object.fromEntries((entry?.params ?? []).map((p) => [p.key, p.def])));
    next = withSer(next, k, { w: Number(width.value), d: Number(dash.value), ...(ownColor ? { c: color.value } : {}) });
    v.retail(next);
  };
  const row = (label: string, c: HTMLElement) => el("div", { class: "gp-property" }, el("span", {}, label), c);
  const close = chartDialog(v, on ? t(`Editar estudo · ${studyLabel(d)}`, `Edit Study · ${studyLabel(d)}`) : t(`Adicionar estudo · ${studyLabel(d)}`, `Add study · ${studyLabel(d)}`), el("div", { class: "gp-properties gp-study" },
    el("p", { class: "gp-note" }, t(d.pt, d.en)),
    ...(inputs.length ? [el("div", { class: "gp-prop-head" }, el("span", {}, t("Parâmetros", "Parameters")), el("span", {}, t("Valor", "Value"))), ...inputs.map(({ p, i }) => row(t(p.pt, p.en), i))] : []),
    el("div", { class: "gp-prop-head" }, el("span", {}, t("Aparência", "Look"))), row(t("Cor da primeira linha", "Colour of the first line"), color), row(t("Espessura", "Width"), width), row(t("Traço", "Dash"), dash),
    ...(ov ? [row(t("Sobre o preço", "Over the price"), ov)] : []),
    ...(boxes.length ? [el("div", { class: "gp-prop-head" }, el("label", {}, all, t("Série de destino", "Target")), el("span")), ...boxes.map(({ x, box }) => el("label", { class: "gp-property", title: box.disabled ? t("Este estudo usa abertura, máxima, mínima ou volume", "This study uses open, high, low or volume") : "" }, el("span", {}, x.label), box))] : [])), [
    ...(on ? [el("button", { type: "button", onclick: () => { close(); v.retail(tails.filter((x) => x !== k && x !== overlayTail(k) && studyTarget(x)?.study !== k && !x.startsWith(`P:${k};`) && !x.startsWith(`SER:${k};`) && x !== `HIDE:${k}`)); } }, t("Remover", "Remove"))] : []),
    el("button", { type: "button", onclick: () => write(true) }, t("Salvar como padrão", "Save as default")),
    el("button", { type: "button", "data-n": 1, onclick: () => write(false) }, "1) ", t("Atualizar", "Update"))]);
}
function dashSelect(value: number) {
  const s = el("select", { class: "gp-field", "aria-label": t("Traço", "Dash") }, ...[t("Contínuo", "Solid"), t("Pontilhado", "Dotted"), t("Tracejado", "Dashed"), t("Traços longos", "Long dashes"), t("Pontos esparsos", "Sparse dots")].map((x, i) => el("option", { value: i }, x)));
  s.value = String(value);
  return s;
}

/** The parameters of the last study on the field line, with its pencil ("1st Band Factor 1.0 …"). */
function studyFields(v: View, k: string, targets: () => PlotTarget[]): HTMLElement[] {
  const entry = studyById(k)!, now = paramsOf(v.ctx.tails, k);
  return [el("span", { class: "gp-study-line" }, el("b", {}, studyLabel(STUDY_DEFS[k])), ...entry.params.slice(0, 3).map((p) => {
    const i = el("input", { class: "gp-field", type: "number", min: p.min, max: p.max, step: p.int ? 1 : 0.1, value: now[p.key], title: t(p.pt, p.en), "aria-label": `${studyLabel(STUDY_DEFS[k])} ${t(p.pt, p.en)}`, onkeydown: (e: KeyboardEvent) => { e.stopPropagation(); if (e.key === "Enter") i.blur(); }, onchange: () => {
      if (!i.checkValidity() || !Number.isFinite(i.valueAsNumber)) { i.value = String(now[p.key]); return; }
      v.retail(withStudyParams(v.ctx.tails, k, { ...now, [p.key]: i.valueAsNumber }, Object.fromEntries(entry.params.map((x) => [x.key, x.def]))));
    } });
    return el("label", {}, t(p.pt, p.en), i);
  }), el("button", { type: "button", class: "gp-pen", title: t("Editar estudo", "Edit study"), "aria-label": t("Editar estudo", "Edit study"), onclick: () => studyDialog(v, k, targets()) }, icon("pencil")))];
}
/** "1st Band Factor 1.0  2nd Band Factor 2.0 ✎" of the average & deviation lines. */
function bandFields(v: View): HTMLElement[] {
  const f = devFactors(v.ctx.tails, defaultBands());
  const set = (l: number[]) => v.retail([...v.ctx.tails.filter((x) => !x.startsWith("DEVF:")), ...(l.length ? [`DEVF:${l.join(",")}`] : [])]);
  return [el("span", { class: "gp-study-line" }, ...[0, 1].map((j) => {
    const i = el("input", { class: "gp-field", type: "number", min: 0, max: 6, step: 0.1, value: f[j] ?? "", "aria-label": t(`Fator da ${j + 1}ª banda`, `Band ${j + 1} factor`), onkeydown: (e: KeyboardEvent) => { e.stopPropagation(); if (e.key === "Enter") i.blur(); }, onchange: () => {
      const l = [...f];
      if (i.valueAsNumber > 0 && i.valueAsNumber <= 6) l[j] = i.valueAsNumber; else l.splice(j, 1);
      set(l.filter((x) => x > 0));
    } });
    return el("label", {}, j ? t("2ª banda", "2nd Band Factor") : t("1ª banda", "1st Band Factor"), i);
  }), el("label", { title: t("Histograma e curva normal à direita de cada painel com média e desvios (DIST)", "Histogram and normal curve at the right of every pane with average & deviation lines (DIST)") },
    el("input", { type: "checkbox", checked: hasDist(v.ctx.tails, chartDefaults().distProfile), onchange: () => toggleDist(v) }), t("Mostrar perfil", "Display Profile")),
  el("button", { type: "button", class: "gp-pen", title: t("Fatores das bandas", "Band factors"), "aria-label": t("Fatores das bandas", "Band factors"), onclick: () => {
    const input = el("input", { class: "gp-field gp-wide", value: f.join(", "), "aria-label": t("Fatores", "Factors") });
    const form = el("form", { class: "gp-form", onsubmit: (e: SubmitEvent) => { e.preventDefault(); close(); set(input.value.split(/[,;\s]+/).map(Number).filter((x) => x > 0 && x <= 6).slice(0, 4)); } },
      el("label", {}, t("Fatores (até 4, em σ)", "Factors (up to 4, in σ)"), input), el("button", { type: "submit" }, t("Atualizar", "Update")));
    const close = chartDialog(v, t("Bandas de desvio", "Deviation bands"), form);
  } }, icon("pencil")))];
}

/** Properties of one series (pencil of the Edit Chart column). */
function seriesDialog(v: View, ui: BarUi, target: PlotTarget) {
  const tails = v.ctx.tails, key = target.key, p = serProps(tails, key);
  const row = (label: string, c: HTMLElement) => el("div", { class: "gp-property" }, el("span", {}, label), c);
  const opt = (value: string, list: [string, string][], label: string) => { const s = el("select", { class: "gp-field", "aria-label": label }, ...list.map(([k, n]) => el("option", { value: k }, n))); s.value = value; return s; };
  if (key === "RATIO") {
    const now = tails.includes("SPREADBP") ? "SPREADBP" : tails.includes("SPREAD") ? "SPREAD" : tails.includes("RATIOINV") ? "RATIOINV" : "RATIO";
    const mode = opt(now, [["RATIO", t("Razão (principal ÷ comparação)", "Ratio (main ÷ comparison)")], ["RATIOINV", t("Razão inversa (comparação ÷ principal)", "Inverse ratio (comparison ÷ main)")], ["SPREAD", t("Spread (principal − comparação)", "Spread (main − comparison)")], ["SPREADBP", t("Spread em p.b.", "Spread in bp")]], t("Cálculo", "Calculation"));
    const close = chartDialog(v, t("Painel da comparação", "Comparison pane"), el("div", { class: "gp-properties gp-study" }, row(t("Cálculo", "Calculation"), mode)), [el("button", { type: "button", "data-n": 1, onclick: () => {
      close();
      v.retail([...tails.filter((x) => !["SPREAD", "SPREADBP", "RATIOINV"].includes(x)), ...(mode.value === "RATIO" ? [] : [mode.value])]);
    } }, "1) ", t("Atualizar", "Update"))]);
    return;
  }
  const a = adds(tails).find((x) => x.key === key);
  const color = el("input", { type: "color", value: toHex(target.color), "aria-label": t("Cor", "Colour") });
  let own = !!p.c;
  color.addEventListener("input", () => { own = true; });
  const width = opt(String(p.w ?? 1), [1, 2, 3, 4].map((w) => [String(w), `${w} px`]), t("Espessura", "Width"));
  const dash = dashSelect(p.d ?? 0);
  const axis = opt(p.ax ?? "", [["", t("Automático", "Automatic")], ["R", t("Eixo direito", "Right axis")], ["L", t("Eixo esquerdo", "Left axis")], ["P", t("Painel próprio", "Own pane")]], t("Eixo", "Axis"));
  const style = key === "MAIN" ? opt(ui.o.kind, KINDS.filter((x) => ui.o.ohlc || !x[3]).map((x) => [x[0], t(x[1], x[2])]), t("Estilo", "Style"))
    : opt(p.st ?? "", [["", t("Automático", "Automatic")], ["LINE", t("Linha", "Line")], ["AREA", t("Área", "Area")], ["STEP", t("Degraus", "Steps")], ["BARS", t("Colunas", "Columns")]], t("Estilo", "Style"));
  const list = key === "MAIN" ? ui.o.list?.fields ?? [] : [];
  const field = key === "MAIN" && list.length ? opt(ui.o.field?.code ?? "PR005", list.map((f) => [f.code, t(f.name[0], f.name[1])]), t("Campo", "Field")) : null;
  const addField = a ? opt(a.field, [[a.field, a.field]], t("Campo", "Field")) : null;
  if (a && addField) fieldList(a.id === "." ? ui.o.id : a.id).then((x) => { addField.replaceChildren(...x.fields.map((f) => el("option", { value: f.code }, t(f.name[0], f.name[1])))); addField.value = a.field; }, () => undefined);
  const ccy = key === "MAIN" && !ui.o.ccyOff ? opt(currencyOf(tails) ?? "local", [["local", t("Moeda local", "Local CCY")], ...CURRENCIES.map((c): [string, string] => [c, c])], t("Moeda", "Currency")) : null;
  const write = () => {
    close();
    const props: SerProps = { w: Number(width.value), d: Number(dash.value), ...(axis.value ? { ax: axis.value as SerProps["ax"] } : {}), ...(key !== "MAIN" && style.value ? { st: style.value as SerProps["st"] } : {}), ...(own ? { c: color.value } : {}) };
    let next = tails.filter((x) => !x.startsWith(`COLOR:${key}:`));
    let k = key;
    if (a && addField && addField.value !== a.field) {
      const tail = addTail(a.id, addField.value);
      next = next.map((x) => (x === a.tail ? tail : x));
      k = `${a.id}|${addField.value}`;
    }
    next = withSer(next.filter((x) => !x.startsWith(`SER:${key};`)), k, props);
    if (key === "MAIN") {
      next = [...next.filter((x) => !STYLES.includes(x)), style.value];
      if (field) next = [...next.filter((x) => !x.startsWith("FIELD:") && (field.value === (ui.o.field?.code ?? "PR005") || !x.startsWith("HORIZON:"))), ...(field.value === "PR005" ? [] : [`FIELD:${field.value}`])];
      if (ccy) next = [...next.filter((x) => !x.startsWith("CCY:")), ...(ccy.value === "local" ? [] : [`CCY:${ccy.value}`])];
    }
    v.retail(next);
  };
  const close = chartDialog(v, t(`Editar série · ${target.label}`, `Edit series · ${target.label}`), el("div", { class: "gp-properties gp-study" }, ...(target.note ? [el("p", { class: "gp-note" }, target.note)] : []),
    ...(field ? [row(t("Campo", "Field"), field)] : addField ? [row(t("Campo", "Field"), addField)] : []), row(t("Estilo", "Style"), style), row(t("Cor", "Colour"), color), row(t("Espessura", "Width"), width), row(t("Traço", "Dash"), dash),
    ...(key === "MAIN" || key === "CMP" || key.startsWith("EXPR:") ? [] : [row(t("Eixo", "Axis"), axis)]), ...(ccy ? [row(t("Moeda", "Currency"), ccy)] : [])), [
    ...(target.id && key !== "MAIN" ? [el("button", { type: "button", onclick: () => { close(); promote(v, target); } }, t("Tornar principal", "Make it the main series"))] : []),
    el("button", { type: "button", "data-n": 1, onclick: write }, "1) ", t("Atualizar", "Update"))]);
}

/** Makes an added series (or the comparison) the chart's subject, keeping the rest of the chart. */
function promote(v: View, target: PlotTarget) {
  if (!target.id) return;
  const a = adds(v.ctx.tails).find((x) => x.key === target.key);
  let tails = a ? swapMain(v.ctx.tails, a) : removeComparison(v.ctx.tails);
  tails = tails.filter((x) => !x.startsWith("GRAPH:") && x !== seriesIdOf(v.ctx.tails) && !x.startsWith("FIELD:") && !x.startsWith(`SER:${target.key};`) && !x.startsWith(`HIDE:${target.key}`));
  if (a && a.field !== "PR005") tails = [...tails, `FIELD:${a.field}`];
  const id = target.id === "." ? subjectOf(v) : target.id;
  v.run(isSeries(id) ? `SERIES ${id} ${tails.join(" ")}` : `${id} CHART ${tails.join(" ")}`);
}

// ------------------------------------------------------------------ Edit Chart column
export function chartEditor(v: View, ui: BarUi, chart: IChartApi, targets: PlotTarget[], o: { norm: string | null; hasVolume: boolean; scope: string; canNorm: boolean; clear: () => void; wrap?: HTMLElement }) {
  const tails = v.ctx.tails;
  const distOn = hasDist(tails, chartDefaults().distProfile);
  setTargets(ui, () => targets);
  const closed = load<Record<string, boolean>>("pbb.chart.editor.closed", {});
  const volume = showsVolume(tails, !!ui.o.iv, ui.volumeDefault);
  const tri = (k: string, group: () => HTMLElement) => {
    const b = el("button", { type: "button", class: "gp-fold", title: t("Recolher / expandir", "Collapse / expand"), "aria-label": t("Recolher / expandir", "Collapse / expand"), "aria-expanded": String(!closed[k]), onclick: () => {
      closed[k] = !closed[k];
      save("pbb.chart.editor.closed", closed);
      group().classList.toggle("closed", !!closed[k]);
      b.setAttribute("aria-expanded", String(!closed[k]));
    } }, el("i", { class: "gp-tri", "aria-hidden": "true" }));
    return b;
  };
  const x = (text: string, run: () => void, off = "") => el("button", { class: "gp-remove", type: "button", disabled: !!off, title: off || `${t("Remover", "Remove")} ${text}`, "aria-label": `${t("Remover", "Remove")} ${text}`, onclick: run }, "⊗");
  const check = (hide: string, text: string) => el("label", {}, el("input", { type: "checkbox", checked: !tails.includes(hide), onchange: (e: Event) => v.retail([...tails.filter((k) => k !== hide), ...((e.target as HTMLInputElement).checked ? [] : [hide])]) }), el("span", { title: text }, text));
  const others = targets.filter((q) => q.id && q.key !== "MAIN");
  const sources = targets.map((target) => {
    const key = target.key;
    const color = el("input", { type: "color", value: toHex(target.color), "aria-label": `${t("Cor de", "Color for")} ${target.label}`, onchange: () =>
      v.retail(withSer(tails.filter((k) => !k.startsWith(`COLOR:${key}:`)), key, { ...serProps(tails, key), c: color.value })) });
    const remove = () => {
      if (key === "CMP") v.retail(removeComparison(tails).filter((y) => y !== "EDIT"));
      else if (key === "RATIO") v.retail([...tails.filter((y) => y !== "NORATIO" && y !== "SHOWRATIO"), "NORATIO"]);
      else if (key === "MAIN") { if (others[0]) promote(v, others[0]); }
      else if (key.startsWith("EXPR:")) {
        // The expression (its tail, as typed), its look and its average & deviation lines.
        const xid = key.slice(5);
        v.retail(tails.filter((y) => parseExprTails([y])[0]?.id !== xid && !y.startsWith(`SER:${key};`) && !y.startsWith(`COLOR:${key}:`) && y !== `HIDE:${key}` && y !== `DEV:${key}` && studyTarget(y)?.key !== key));
      } else v.retail(tails.filter((y) => y !== target.tail && !y.startsWith(`SER:${key};`) && !y.startsWith(`COLOR:${key}:`) && y !== `HIDE:${key}` && y !== `DEV:${key}` && studyTarget(y)?.key !== key));
    };
    const pen = el("button", { type: "button", class: "gp-pen", title: `${t("Editar", "Edit")} ${target.label}`, "aria-label": `${t("Editar", "Edit")} ${target.label}`, onclick: () => seriesDialog(v, ui, target) }, icon("pencil"));
    const group: HTMLElement = el("div", { class: `gp-group${closed[key] ? " closed" : ""}` },
      el("div", { class: "gp-series gp-g" }, tri(key, () => group), check(`HIDE:${key}`, target.label), x(target.label, remove, key === "MAIN" && !others.length ? t("É a única série do gráfico: desmarque para ocultar", "It is the chart's only series: untick it to hide it") : "")),
      el("div", { class: "gp-series gp-c" }, key === "RATIO" ? el("span", {}, target.sub ?? "") : check(`HIDE:${key}`, target.sub ?? ""), color, pen),
      ...(key === "MAIN" ? [el("div", { class: "gp-series gp-c" }, el("label", {}, el("input", { type: "checkbox", checked: volume && o.hasVolume, disabled: !o.hasVolume, onchange: () =>
        v.retail([...tails.filter((y) => !["SHOWVOL", "NOVOL"].includes(y)), volume ? "NOVOL" : "SHOWVOL"]) }), el("span", {}, "Volume")))] : []),
      // A formula pane: its range average & deviation lines with the distribution profile, in one tick.
      ...(key.startsWith("EXPR:") ? [el("div", { class: "gp-series gp-c" }, el("label", { title: t("Média do período, ±σ e perfil de distribuição neste painel", "Range average, ±σ and the distribution profile on this pane") },
        el("input", { type: "checkbox", checked: tails.includes(`DEV:${key}`) && distOn, onchange: (e: Event) => {
          const on = (e.target as HTMLInputElement).checked;
          const rest = tails.filter((y) => y !== `DEV:${key}` && (!on || y !== "NODIST"));
          v.retail(on ? [...rest, `DEV:${key}`, ...(distOn ? [] : ["DIST"])] : rest);
        } }), el("span", {}, t("Média + distribuição", "Range Average + Distribution"))))] : []),
      ...(tails.includes(`DEV:${key}`) ? [el("div", { class: "gp-series gp-c" }, el("span", {}, t("Média e desvios do período", "Range Average(Close)")), el("button", { type: "button", class: "gp-pen", title: t("Editar", "Edit"), "aria-label": t("Editar bandas", "Edit bands"), onclick: () => ui.deviations?.() }, icon("pencil")), x(t("linhas de média e desvio", "average & deviation lines"), () => v.retail(tails.filter((y) => y !== `DEV:${key}`))))] : []),
      ...(target.note ? [el("div", { class: "gp-series gp-c gp-note", title: target.note }, target.note)] : []));
    return group;
  });
  const studyRows = [...new Set(tails.flatMap((y) => (STUDY_TAILS.includes(y) ? [y] : studyTarget(y) && STUDY_TAILS.includes(studyTarget(y)!.study) ? [studyTarget(y)!.study] : [])))].map((k) => {
    const on = targets.filter((q) => tails.includes(q.key === "MAIN" ? k : `${k}@${q.key}`));
    const p = serProps(tails, k);
    const color = el("input", { type: "color", value: toHex(p.c ?? cssVar("--series-2")), "aria-label": `${t("Cor de", "Color for")} ${k}`, onchange: () => v.retail(withSer(tails, k, { ...p, c: color.value })) });
    const params = Object.entries(paramsOf(tails, k)).map(([, n]) => n).join(", ");
    const group: HTMLElement = el("div", { class: `gp-group${closed[`st:${k}`] ? " closed" : ""}` },
      el("div", { class: "gp-series gp-g" }, tri(`st:${k}`, () => group), check(`HIDE:${k}`, studyLabel(STUDY_DEFS[k])),
        x(studyLabel(STUDY_DEFS[k]), () => v.retail(tails.filter((y) => y !== k && y !== overlayTail(k) && studyTarget(y)?.study !== k && y !== `HIDE:${k}` && !y.startsWith(`P:${k};`) && !y.startsWith(`SER:${k};`))))),
      el("div", { class: "gp-series gp-c" }, el("span", { title: on.map((q) => q.label).join(", ") }, `${params ? `(${params}) ` : ""}${on.length > 1 || on[0]?.key !== "MAIN" ? on.map((q) => q.label).join(", ") : ""}`), color,
        el("button", { type: "button", class: "gp-pen", title: t("Editar estudo", "Edit study"), "aria-label": `${t("Editar", "Edit")} ${k}`, onclick: () => studyDialog(v, k, targets) }, icon("pencil"))));
    return group;
  });
  const normSel = el("select", { class: "gp-field", "aria-label": t("Método", "Method"), disabled: !o.norm, onchange: () => v.retail([...tails.filter((y) => y !== "LAX" && y !== "PX" && y !== "B100" && !y.startsWith("NORM:")), `NORM:${normSel.value}`]) },
    el("option", { value: "100" }, t("Base 100 no início", "100 at the start")), el("option", { value: "PCT" }, t("% desde o início", "% from the start")), el("option", { value: "VIS" }, t("Base 100 na 1ª barra visível", "100 at the first visible bar")));
  normSel.value = o.norm ?? "100";
  ui.sidebar.replaceChildren(el("header", {}, el("button", { type: "button", class: "gp-browse", onclick: () => void browseDialog(ui.host) }, t("Buscar dados, estudos, eventos etc.", "Browse Data, Studies, Events, etc"))),
    el("div", { class: "gp-editor-controls" },
      el("label", {}, el("input", { type: "checkbox", checked: !!o.norm, disabled: !o.canNorm, onchange: (e: Event) =>
        v.retail([...tails.filter((y) => y !== "LAX" && y !== "PX" && y !== "B100" && !y.startsWith("NORM:")), (e.target as HTMLInputElement).checked ? "B100" : "PX"]) }), el("span", {}, t("Normalizar", "Normalize"))),
      ...(o.norm ? [normSel] : []),
      el("label", { title: t("Histograma e curva normal ao lado de cada painel com média e desvios (DIST)", "Histogram and normal curve beside every pane with average & deviation lines (DIST)") },
        el("input", { type: "checkbox", checked: distOn, onchange: () => toggleDist(v) }), el("span", {}, t("Perfil de distribuição", "Distribution Profile"))),
      ...(comparisonOf(tails) ? [el("label", {}, el("input", { type: "checkbox", checked: showsRatio(tails), onchange: (e: Event) =>
        v.retail([...tails.filter((y) => y !== "NORATIO" && y !== "SHOWRATIO"), (e.target as HTMLInputElement).checked ? "SHOWRATIO" : "NORATIO"]) }), el("span", {}, t("Painel da comparação", "Comparison pane")))] : [])),
    el("div", { class: "gp-series-list" }, ...sources, ...studyRows));

  ui.deviations = () => {
    const chosen = targets.map((target) => el("input", { type: "checkbox", checked: tails.includes(`DEV:${target.key}`) || (target.key === "MAIN" && !tails.some((y) => y.startsWith("DEV:"))) }));
    const all = el("input", { type: "checkbox", "aria-label": t("Todas", "All"), onchange: () => chosen.forEach((c) => { c.checked = all.checked; }) });
    const factors = el("input", { class: "gp-field", value: devFactors(tails, defaultBands()).join(", "), "aria-label": t("Fatores das bandas", "Band factors") });
    const close = chartDialog(v, t("Adicionar estudo a", "Add study to"), el("div", { class: "gp-targets" }, el("strong", {}, t("Linhas de média e desvio", "Average & deviation lines")),
      el("label", {}, all, t("Série de destino", "Target")), ...targets.map((q, i) => el("label", {}, chosen[i], `${q.label}${q.sub ? ` · ${q.sub}` : ""}`)), el("label", {}, t("Fatores das bandas (σ)", "Band factors (σ)"), factors)), [
      el("button", { type: "button", "data-n": 1, onclick: () => {
        const f = factors.value.split(/[,;\s]+/).map(Number).filter((n) => n > 0 && n <= 6).slice(0, 4);
        close();
        v.retail([...tails.filter((y) => !y.startsWith("DEV:") && !y.startsWith("DEVF:")), ...targets.flatMap((q, i) => (chosen[i].checked ? [`DEV:${q.key}`] : [])),
          ...(f.length && f.join(",") !== defaultBands().join(",") ? [`DEVF:${f.join(",")}`] : [])]);
      } }, "1) ", t("Atualizar", "Update"))]);
  };
  ui.clear = () => {
    const btn = el("button", { type: "button", "data-n": 1, onclick: () => { close(); o.clear(); } }, "1) ", t("Apagar desenhos", "Clear drawings"));
    const close = chartDialog(v, t("Apagar desenhos", "Clear drawings"), el("div", { class: "gp-targets" }, el("p", {}, t("Apagar as anotações salvas deste ativo neste campo e tamanho de barra? (Desfazer traz de volta; os alertas do SALT ficam.)",
      "Clear the saved annotations of this security for this field and bar size? (Undo brings them back; SALT alerts stay.)"))), [btn]);
  };
  const withDev = targets.filter((q) => tails.includes(`DEV:${q.key}`));
  const devs = withDev.map((q) => rangeDeviation(chart, q.series, q.points, { color: bandColor(tails), factors: devFactors(tails, defaultBands()) }));
  // DIST: the distribution of what is on screen at the right edge of each of those panes (main, ratio, every formula).
  const wrap = o.wrap;
  const profiles = wrap && distOn ? (withDev.length ? withDev : targets.slice(0, 1)).map((q) => attachDistributionProfile(chart, q.series, wrap, q.points,
    { color: bandColor(tails), factors: devFactors(tails, defaultBands()), bins: chartDefaults().distBins, showStats: chartDefaults().distTable, separate: chartDefaults().distLayout === "side" })) : [];
  v.onDispose(() => { devs.forEach((s) => s.dispose()); profiles.forEach((p) => p.dispose()); });
  return () => { devs.forEach((s) => s.update()); profiles.forEach((p) => p.redraw()); };
}
const bandColor = (tails: string[]) => chartTheme(tails)?.band ?? chartDefaults().bandColor;
