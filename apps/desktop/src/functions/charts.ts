// CHART (price history) and SERIES (macro time series), both on the terminal's GP screen, and MACRO (monitor tiles). The
// head, the menus and the Edit Chart column are chartbar.ts; the data chartdata.ts; the pure logic chart-core.ts.
import {
  AreaSeries, BarSeries, CandlestickSeries, ColorType, HistogramSeries, LineSeries, createChart, createSeriesMarkers, createTextWatermark,
  type IChartApi, type IPriceLine, type ISeriesApi, type SeriesType, type Time,
} from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, bilingual, date, num, signClass, srcText, t } from "../format";
import type { SecurityRefV1 } from "../contracts.gen";
import type { View } from "../types";
import { secLabel } from "../panels";
import { load, save, settings } from "../state";
import { el, emptyState, fill, loading, showError, sourceBadge, sparkline, toast } from "../ui";
import { cssVar, onThemeChange, withAlpha } from "../design/theme";
import { numberKeys } from "../screen";
import { securityHeader } from "../shell/sechead";
import { quoteFromBars } from "../shell/sechead-logic";
import { quoteFor } from "../shell/quotecache";
import {
  FREQS, FREQ_RANK, adds, chartTitleOf, eventStyleOf, isBandChart, isInverted, joinHist, masOf, maName, maValues, resampleBars, serProps, studyTarget, withChartTitle,
  withStudyParams,
  type CBar, type Freq, type MaSpec, type Norm, type SerProps,
} from "./chart-core";
import {
  BAR_TAILS, CHART_PERIODS, FREQ_TAILS, INTERVALS, IRANGES, isChartBar, isChartPeriod, PERIODS, RANGE, STYLES, chartBar, chartEditor, comparisonOf, currencyOf, drawingEdited, fieldCode, kindOf,
  maPalette, palette, seriesColor, seriesIdOf, showsMas, showsRatio, showsVolume, tenorOf, toggleDist, toggleTail, trackDrawings, vsDefault,
  type BarOpts, type BarUi, type ChartPoint, type Kind, type PlotTarget,
} from "./chartbar";
import { timeKey as timeNum } from "./chartdist";
import { evalExprSeries, exprLabel, parseExprTails, type ExprSpec } from "./chartexpr";
import { bindChartShortcuts, showChartShortcuts, showTemplatesDialog } from "./chartpresets";
import { LAST_PX, asTraded, chartFx, convertBars, fieldData, fieldList, isSeries, loadHist, loadSubject, type FieldData, type FieldDef, type FieldList, type Loaded } from "./chartdata";
import { comparisonMode, historyBars, intervalBars } from "./chartsettings-core";
import { chartDefaults, defaultMas, type ChartDefaults } from "./chartdefaults";
import { attachEvents, eventText } from "./chartevents";
import { attachChartLink } from "./chartlink";
import { defaultMtfFrames, renderMtf } from "./chartmtf";
import { chartIndexAt, replayBar, type Replay } from "./chartreplay";
import { chartTheme } from "./chartthemes";
import { MOUNTAIN, chartTools, panelPrefs } from "./charttools";
import { SIDEBAR_W, attachDrawings } from "./drawings";
import { anchorAt, asOfJoin, sma } from "./indicators";
import { attachPaper, type PaperLayer } from "./paper";
import { STUDY_TAILS, addStudies, axisTags, lcAlpha, type AxisTags, type Bar, type Studies } from "./studies";
import { studyById } from "./studyregistry";
import "./charts2.css";

// The indicator math lives in indicators.ts; re-exported for older callers (as is chartFx, for SEAS).
export { ema, rsi, sma } from "./indicators";
export { PERIODS, chartFx };

/** Seconds to add to a UTC timestamp so the chart's UTC axis reads in `tz`. */
function tzShift(tz: string, at = Date.now()): number {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(at)).map((x) => [x.type, x.value]));
  const local = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second);
  return Math.round((local - Math.floor(at / 1000) * 1000) / 1000);
}

/** Daily bars into weekly, monthly… ones (missing highs, lows and volumes stay missing). */
export const resample = (bars: any[], freq: Freq): any[] => resampleBars(bars, freq);

export function cutoff(p: string): string {
  const d = new Date();
  if (p === "YTD") return `${d.getFullYear()}-01-01`;
  if (/^\d+D$/.test(p)) { // "1D", "5D" (not "YTD", which also ends in D)
    d.setDate(d.getDate() - Number(p.slice(0, -1)));
    return d.toISOString().slice(0, 10);
  }
  if (p === "MAX") return "0000";
  const n = Number(p.slice(0, -1));
  if (p.endsWith("M")) d.setMonth(d.getMonth() - n);
  else d.setFullYear(d.getFullYear() - n);
  return d.toISOString().slice(0, 10);
}

/** Design token value ("--up"): re-exported from design/theme.ts for the function files that import it from here. */
export { cssVar };

/** Volume histogram points coloured by the bar's direction: --chart-volume-up when the close is at or above the
 *  previous close (the bar's open for the first one), --chart-volume-down below it. */
export function volumePoints<B extends { close?: number | null; open?: number | null; volume?: number | null }>(
  bars: B[], time: (b: B) => Time): { time: Time; value: number; color: string }[] {
  const up = cssVar("--chart-volume-up") || cssVar("--up"), dn = cssVar("--chart-volume-down") || cssVar("--down");
  return bars.map((b, i) => {
    const ref = i ? bars[i - 1].close : b.open;
    const c = b.close;
    return { time: time(b), value: b.volume ?? 0, color: c != null && ref != null && c < ref ? dn : up };
  });
}
/** The ink of a chart's main line in the current theme (--chart-line: near-white on dark, near-black on light), for
 *  series that used to be drawn white. The argument is ignored (kept for older callers). */
export const lightInk = (_dflt?: string) => cssVar("--chart-line");


/** INDEX / CMDTY / FX ids from the worker's macroseries (CDI.IDX, BRENT.CMD, USDBRL.FX…). */
const MACRO_KEY: Record<string, string> = { INDEX: "Index", CMDTY: "Comdty", FX: "Curncy" };
const isMacro = (sec: any) => !!sec && sec.market in MACRO_KEY;
const baseName = (id: string) => String(id).split(".")[0];
/** Legend label: "CDI Index", "BRENT Comdty", "USDBRL Curncy"; a series its id; equities keep the panel's label. */
const chartLabel = (id: string, sec?: any) => (isSeries(id) ? id : isMacro(sec) ? `${baseName(sec.ticker ?? id)} ${MACRO_KEY[sec.market]}` : secLabel(id));
const finite = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n);
const endOf = (b: CBar): string => b._end ?? b.date;

function legendHeading(d: ChartDefaults, id: string, full: string, name: string | null | undefined, period: string, session: string, initial: string) {
  const label = d.securityDisplay === "name" ? name || full : d.securityDisplay === "ticker" ? id : full;
  if (d.defaultHeadings) return d.securityDisplay ? label : initial;
  return [d.securityLabel ? label : "", d.periodLabel ? period : "", d.sessionLabel ? session : ""].filter(Boolean).join(" · ");
}

function scaleComparison(main: ISeriesApi<SeriesType>, cmp: ISeriesApi<SeriesType> | null, d: ChartDefaults) {
  if (!cmp || cmp.options().priceScaleId === main.options().priceScaleId) return;
  for (const series of [main, cmp]) {
    if (d.multiScale === "pct") series.priceScale().applyOptions({ mode: 2 });
    if (d.multiScale === "zero") series.applyOptions({ autoscaleInfoProvider: (original: () => import("lightweight-charts").AutoscaleInfo | null) => {
      const range = original();
      if (range?.priceRange) {
        range.priceRange.minValue = Math.min(range.priceRange.minValue, 0);
        range.priceRange.maxValue = Math.max(range.priceRange.maxValue, 0);
      }
      return range;
    } });
  }
}

/** Reposition exchange-day boundaries with the visible range, including pan and replay. */
function sessionMarkers(v: View, chart: IChartApi, box: HTMLElement) {
  const lines = el("div", { class: "gp-sessions" });
  box.append(lines);
  let times: Time[] = [];
  const draw = () => {
    const ts = chart.timeScale();
    const left = chart.priceScale("left").width();
    lines.style.height = chart.paneSize(0).height + "px";
    lines.replaceChildren(...times.flatMap((x) => {
      const at = ts.timeToCoordinate(x);
      return at === null || at < 0 || at >= ts.width() ? [] : [el("i", { style: { left: left + at + "px" } })];
    }));
  };
  const ro = new ResizeObserver(draw);
  ro.observe(box);
  chart.timeScale().subscribeVisibleLogicalRangeChange(draw);
  v.onDispose(() => { ro.disconnect(); chart.timeScale().unsubscribeVisibleLogicalRangeChange(draw); });
  return (next: Time[]) => { times = next; draw(); };
}

/** The frame a chart's own theme and defaults give it: plot colours, grid lines, axis side and margins, interactions. */
function plotSettings(v: View, chart: IChartApi, wrap: HTMLElement, name: string) {
  const theme = chartTheme(v.ctx.tails), d = chartDefaults();
  const grid = theme?.grid ?? cssVar("--chart-dots");
  const margins = { scaleMargins: { top: d.marginTop / 100, bottom: d.marginBottom / 100 } };
  const left = d.axisSide === "left";
  const density = d.moreLabels ? 1.5 : 3.5;
  const saved = v.ctx.tails.find((x) => x.startsWith("GRAPH:")) ?? (document.body.classList.contains("lpwin") ? v.ctx.security : undefined);
  if (saved && d.saveCompression) {
    const key = "pbb.chart.zoom." + saved;
    const spacing = load(key, 0);
    if (spacing > 0) requestAnimationFrame(() => {
      if (!v.signal.aborted) chart.timeScale().applyOptions({ barSpacing: spacing });
    });
    const remember = () => save(key, chart.timeScale().options().barSpacing);
    chart.timeScale().subscribeVisibleLogicalRangeChange(remember);
    v.onDispose(() => chart.timeScale().unsubscribeVisibleLogicalRangeChange(remember));
  }
  if (d.minorGrid) {
    const minor = el("div", { class: "gp-minor-grid" });
    wrap.append(minor);
    const sync = () => {
      const size = chart.paneSize(0);
      Object.assign(minor.style, { width: size.width + "px", height: size.height + "px", left: (chart.priceScale("left").width() + chart.chartElement().offsetLeft) + "px" });
    };
    const ro = new ResizeObserver(sync);
    ro.observe(wrap);
    v.onDispose(() => ro.disconnect());
  }
  chart.applyOptions({
    timeScale: { shiftVisibleRangeOnNewBar: d.autoPan },
    rightPriceScale: { tickMarkDensity: density, visible: !left, ...margins }, leftPriceScale: { tickMarkDensity: density, visible: left, ...(left ? margins : {}) },
    grid: { horzLines: { color: grid, visible: d.grid && d.gridH, ...(theme?.gridStyle != null ? { style: theme.gridStyle } : {}) },
      vertLines: { color: grid, visible: d.grid && d.gridV, ...(theme?.gridStyle != null ? { style: theme.gridStyle } : {}) } },
    layout: { fontSize: d.axisFont === "S" ? 9 : d.axisFont === "L" ? 13 : 10, ...(theme ? { background: theme.background2 ? { type: ColorType.VerticalGradient, topColor: theme.background, bottomColor: theme.background2 } : { color: theme.background }, textColor: theme.axis } : {}), panes: { separatorColor: theme?.separator ?? grid, separatorHoverColor: cssVar("--bb-blue") } },
    handleScroll: { mouseWheel: d.wheelZoom, pressedMouseMove: d.dragPan }, handleScale: { mouseWheel: d.wheelZoom },
  });
  if (theme) wrap.style.setProperty("--chart-bg", theme.background);
  if (d.watermark) createTextWatermark(chart.panes()[0], { horzAlign: "center", vertAlign: "center", lines: [{ text: name, color: lcAlpha(theme?.axis ?? cssVar("--chart-axis"), 0.16), fontSize: 34 }] });
}

/** Volume pane at the bottom: bars, their average and a label. */
function plotVolume(chart: IChartApi, wrap: HTMLElement, tails: string[], intra = false) {
  const pane = chart.panes().length, theme = chartTheme(tails);
  const vol = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" },
    color: theme?.volume ?? cssVar("--chart-volume"), priceLineVisible: false, lastValueVisible: false }, pane);
  const average = chart.addSeries(LineSeries, { color: theme?.ink ?? cssVar("--chart-line"), lineWidth: 1,
    priceFormat: { type: "volume" }, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, pane);
  chart.panes()[pane].setStretchFactor(0.24);
  chart.panes()[0].setStretchFactor(1);
  const text = el("span", {}, "Volume");
  const label = el("span", { class: "gp-pane-label" }, el("i"), text);
  wrap.append(label);
  const d = chartDefaults(), period = intra ? d.intraVolumePeriod : d.volumePeriod;
  // One price formatter serves every pane: figures far above the price range are volumes ("40M", not "40,000,000.00").
  let cut = Infinity;
  chart.applyOptions({ localization: { priceFormatter: (p: number) => (Math.abs(p) >= cut ? big(p, d.decimals ? Number(d.decimals) : 1) : num(p)) } });
  const locate = () => { label.style.top = `${chart.panes().slice(0, pane).reduce((y, p) => y + p.getHeight() + 1, 4)}px`; };
  const ro = new ResizeObserver(locate);
  ro.observe(wrap);
  return {
    dispose() { ro.disconnect(); },
    update(bars: Bar[]) {
      cut = Math.max(1000, ...bars.slice(-2000).map((b) => (b.high ?? b.close) * 3));
      const vals = bars.map((b) => b.volume ?? null);
      vol.setData(bars.map((b, i) => {
        const base = d.volumeMode === "close" ? bars[i - 1]?.close ?? b.open : b.open;
        return b.volume == null ? { time: b.time } : { time: b.time, value: b.volume, ...(d.volumeMode ? { color: b.close >= base ? d.moveUp : d.moveDown } : {}) };
      }));
      average.setData(sma(vals, period).flatMap((value, i) => (value == null ? [] : [{ time: bars[i].time, value }])));
      text.textContent = `Volume ${big(bars.at(-1)?.volume)}`;
      label.title = t(`Média de ${period} barras na linha`, `${period}-bar average on the line`);
      locate();
    },
  };
}

/** Extra panels use observations only. Missing open interest is never inferred from volume. */
function lowerPanels(chart: IChartApi, keys: string[], rows: CBar[], notes: string[]) {
  const panels = [...new Set(keys)].filter((k) => k && k !== "volume").flatMap((key) => {
    const name = key === "oi" ? "Open Interest" : key === "change" ? t("Variação %", "Change %") : t("Amplitude", "High / Low Range");
    const points = rows.flatMap((b, i) => {
      const value = key === "oi" ? b.open_interest ?? b.openInterest ?? b.oi :
        key === "range" ? finite(b.high) && finite(b.low) ? b.high - b.low : null :
        rows[i - 1]?.close ? 100 * (b.close / rows[i - 1].close - 1) : null;
      return finite(value) ? [{ time: b.date as Time, value, i }] : [];
    });
    if (!points.length) { notes.push(name + t(" indisponível nesta fonte", " unavailable from this source")); return []; }
    const pane = chart.panes().length;
    const line = chart.addSeries(LineSeries, { title: name, color: cssVar("--series-3"), lineWidth: 1, priceLineVisible: false }, pane);
    chart.panes()[pane].setStretchFactor(.25);
    return [(n: number) => line.setData(points.filter((x) => x.i < n))];
  });
  return (n: number) => panels.forEach((update) => update(n));
}

interface Averages { update(bars: Bar[]): void; columns(): { name: string; data: () => Map<string, number> }[]; legend(): { name: string; color: string; value: number | null }[] }
/** The chart's moving averages (Mov Avgs): each its type, period and colour. */
function plotAverages(chart: IChartApi, tails: string[], scale: string, tags: AxisTags | null, intra = false): Averages {
  const list: MaSpec[] = showsMas(tails) ? masOf(tails, defaultMas(chartDefaults(), intra)).filter((m) => m.on) : [];
  const colors = maPalette();
  const lines = list.map((m, i) => ({ m, color: m.color ?? colors[i % colors.length], last: null as number | null,
    s: chart.addSeries(LineSeries, { color: m.color ?? colors[i % colors.length], lineWidth: 1, priceScaleId: scale, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }) }));
  void tags;
  return {
    update(bars) {
      const closes = bars.map((b) => b.close);
      for (const l of lines) {
        const v = maValues(closes, l.m);
        l.s.setData(v.flatMap((value, i) => (value == null ? [] : [{ time: bars[i].time, value }])));
        l.last = v.at(-1) ?? null;
      }
    },
    columns: () => lines.map((l) => ({ name: maName(l.m), data: () => dataMap(l.s) })),
    legend: () => lines.map((l) => ({ name: maName(l.m), color: l.color, value: l.last })),
  };
}
const timeKey = (x: Time) => String(typeof x === "object" ? `${x.year}-${String(x.month).padStart(2, "0")}-${String(x.day).padStart(2, "0")}` : x);
const dataMap = (s: ISeriesApi<SeriesType>) => new Map((s.data() as any[]).flatMap((d) => { const x = d.value ?? d.close; return finite(x) ? [[timeKey(d.time), x] as [string, number]] : []; }));

/** Ratio / spread of the main series and the comparison, in a pane of its own. */
function comparisonPane(chart: IChartApi, tails: string[], names: [string, string], bars?: Bar[], values?: (number | null)[]) {
  if (!showsRatio(tails) || (values && !values.some((x) => x !== null))) return null;
  const bp = tails.includes("SPREADBP"), spread = bp || tails.includes("SPREAD"), inverse = !spread && tails.includes("RATIOINV");
  const color = seriesColor(tails, "RATIO", cssVar("--series-3")), p = serProps(tails, "RATIO");
  const pane = chart.panes().length;
  const [a, b] = inverse ? [names[1], names[0]] : names;
  const label = spread ? `${a} − ${b}${bp ? ` (${t("p.b.", "bp")})` : ""}` : `${a} / ${b}`;
  const series = chart.addSeries(LineSeries, { color, title: spread ? "Spread" : t("Razão", "Ratio"), lineWidth: (p.w ?? 1) as 1 | 2 | 3 | 4, lineStyle: p.d ?? 0, priceLineVisible: false,
    visible: !tails.includes("HIDE:RATIO"), priceFormat: { type: "price", precision: 3, minMove: 0.001 } }, pane);
  chart.panes()[pane].setStretchFactor(0.34);
  chart.panes()[0].setStretchFactor(1);
  let points: ChartPoint[] = [];
  return {
    target: { key: "RATIO", label, sub: spread ? t("Spread · principal − comparação", "Spread · main − comparison") : inverse ? t("Razão · comparação ÷ principal", "Ratio · comparison ÷ main") : t("Razão · principal ÷ comparação", "Ratio · main ÷ comparison"),
      color, series, points: () => points } satisfies PlotTarget,
    update(n: number, data = bars, comparison = values) {
      points = data?.slice(0, n).flatMap((x, i) => {
        const rhs = comparison?.[i];
        if (rhs == null || !Number.isFinite(rhs)) return [];
        const [l, r] = inverse ? [rhs, x.close] : [x.close, rhs];
        const value = spread ? (l - r) * (bp ? 100 : 1) : r === 0 ? NaN : l / r;
        return Number.isFinite(value) ? [{ time: x.time, value }] : [];
      }) ?? [];
      series.setData(points);
    },
  };
}

/** A series added to the chart (ADD:): its values on the main bars, its place (axis or pane) and look. */
interface Extra { target: PlotTarget; update(n: number): void; columns: { name: string; data: () => Map<string, number> }; legend: () => { name: string; color: string; value: number | null } }
interface ExtraIn { key: string; tail: string; id: string; field: string; label: string; sub: string; note: string; vals: (number | null)[]; unit: string; shape: string; price: boolean }
function plotExtras(chart: IChartApi, tails: string[], list: ExtraIn[], o: { times: Time[]; mainUnit: string; main: string; norm: Norm; base: (vals: (number | null)[]) => number | null; tags: AxisTags | null }): Extra[] {
  const colors = palette();
  let leftUnit: string | null = null;
  const other = o.main === "left" ? "right" : "left";
  return list.map((x, i): Extra => {
    const p: SerProps = serProps(tails, x.key), color = seriesColor(tails, x.key, colors[i % colors.length]);
    const rebase = o.norm && x.price && x.unit !== "pct" ? o.base(x.vals) : null;
    const vals = rebase ? x.vals.map((y) => (y == null ? null : o.norm === "PCT" ? (y / rebase - 1) * 100 : o.norm === "100" ? (y / rebase) * 100 : y)) : x.vals;
    const st = p.st ?? (x.shape === "flow" ? "BARS" : x.shape === "step" ? "STEP" : "LINE");
    // Same unit (or rebased): the main axis. The first other unit: the second axis. Any further one, and columns: a pane.
    let ax = p.ax ?? (st === "BARS" ? "P" : rebase || x.unit === o.mainUnit ? "R" : leftUnit === null || leftUnit === x.unit ? "L" : "P");
    if (ax === "L" && !p.ax) leftUnit = x.unit;
    const pane = ax === "P" ? chart.panes().length : 0;
    const scale = ax === "R" ? o.main : ax === "L" ? other : "right";
    const common = { priceScaleId: scale, visible: !tails.includes(`HIDE:${x.key}`), priceLineVisible: false, lastValueVisible: !o.tags || ax === "L", title: "" };
    const lw = (p.w ?? 1) as 1 | 2 | 3 | 4, lineStyle = p.d ?? 0;
    const fmt = ["money", "qty", "n"].includes(x.unit.split("|")[0]) ? { priceFormat: { type: "custom" as const, formatter: (y: number) => big(y), minMove: 0.01 } } : {};
    const s: ISeriesApi<SeriesType> = st === "BARS" ? chart.addSeries(HistogramSeries, { color, ...common, ...fmt }, pane)
      : st === "AREA" ? chart.addSeries(AreaSeries, { lineColor: color, topColor: lcAlpha(color, 0.35), bottomColor: lcAlpha(color, 0.05), lineWidth: lw, lineStyle, ...common, ...fmt }, pane)
      : chart.addSeries(LineSeries, { color, lineWidth: lw, lineStyle, lineType: st === "STEP" ? 1 : 0, ...common, ...fmt }, pane);
    if (ax === "L") chart.applyOptions(other === "left" ? { leftPriceScale: { visible: true, borderVisible: true } } : { rightPriceScale: { visible: true } });
    if (ax === "P") {
      chart.panes()[pane].setStretchFactor(0.3);
      chart.panes()[0].setStretchFactor(1);
    }
    if (ax !== "L") o.tags?.add({ series: s });
    let pts: ChartPoint[] = [];
    const update = (n: number) => {
      pts = vals.slice(0, n).flatMap((value, k) => (value == null ? [] : [{ time: o.times[k], value }]));
      s.setData(pts as any);
    };
    return { target: { key: x.key, label: x.label, sub: x.sub, series: s, points: () => pts, color, id: x.id, tail: x.tail, field: x.field, note: x.note }, update,
      columns: { name: `${x.label} ${x.sub}`.trim(), data: () => dataMap(s) }, legend: () => ({ name: `${x.label} ${x.sub}`.trim(), color, value: pts.at(-1)?.value ?? null }) };
  });
}

/** Studies on the main series and on the others ("RSI@CMP"): one set per target. */
function plotStudies(chart: IChartApi, tails: string[], o: { intraday: boolean; main: ISeriesApi<SeriesType>; wrap: HTMLElement; tags: AxisTags | null; session?: (b: Bar) => string | number; targets: () => PlotTarget[] }) {
  const d = chartDefaults();
  // The volume-at-price of the defaults, unless the chart says otherwise.
  let base = tails;
  if (d.vap && !tails.includes("VAP") && !tails.includes("NOVAP")) base = withStudyParams([...base, "VAP"], "VAP", { bins: d.vapBins }, { bins: 24 });
  // Study parameters saved as default (Edit study) apply where the chart has none of its own.
  const own = load<Record<string, Record<string, number>>>("pbb.chart.studies", {});
  for (const [k, g] of Object.entries(own)) {
    const entry = studyById(k);
    if (entry && !base.some((x) => x.startsWith(`P:${k};`))) base = withStudyParams(base, k, g, Object.fromEntries(entry.params.map((p) => [p.key, p.def])));
  }
  const main = addStudies(chart, base, { intraday: o.intraday, series: o.main, host: o.wrap, tags: o.tags, session: o.session });
  const sets: { target: PlotTarget; studies: Studies }[] = [];
  return {
    main,
    /** Called once the targets exist (the comparison, added series, the ratio). */
    attach() {
      const by = new Map<string, string[]>();
      for (const x of tails) { const s = studyTarget(x); if (s && STUDY_TAILS.includes(s.study)) by.set(s.key, [...(by.get(s.key) ?? []), s.study]); }
      for (const target of o.targets()) {
        const ks = by.get(target.key);
        if (!ks) continue;
        const looks = base.filter((x) => /^(P:|SER:|HIDE:)/.test(x));
        const pane = target.series.getPane().paneIndex();
        sets.push({ target, studies: addStudies(chart, [...ks, ...looks], { intraday: o.intraday, series: target.series, host: o.wrap, tags: pane === 0 && target.series.options().priceScaleId === "left" ? null : o.tags,
          base: { pane, priceScaleId: target.series.options().priceScaleId }, prefix: `${target.label.split(" ")[0]} ` }) });
      }
    },
    update(bars: Bar[]) {
      main.update(bars);
      for (const s of sets) s.studies.update(s.target.points().map((p) => ({ time: p.time, open: p.value, high: p.value, low: p.value, close: p.value, rawHigh: null, rawLow: null, rawOpen: null })));
    },
    columns: () => [...main.columns(), ...sets.flatMap((s) => s.studies.columns())].map((c) => ({ name: c.name, data: () => dataMap(c.series) })),
    dispose() { main.dispose(); for (const s of sets) s.studies.dispose(); },
  };
}

/** Everything on the chart as a table: date (or time), the main series, then one column per other series. */
function tableOf(head: string[], rows: (string | number | null | undefined)[][], times: Time[], cols: { name: string; data: () => Map<string, number> }[]) {
  const maps = cols.map((c) => c.data());
  return { header: [...head, ...cols.map((c) => c.name)], rows: rows.map((r, i) => [...r, ...maps.map((m) => m.get(timeKey(times[i])) ?? null)]) };
}

/** The chart area with a message instead of a plot (a field without data, an error): what failed, and the ways out. */
function plotMessage(v: View, ui: BarUi, text: string, actions: [label: string, run: () => void][]) {
  const wrap = el("div", { class: "chart-wrap ct-main gp-empty" }, el("div", { class: "gp-empty-box", role: "status" }, el("p", {}, text),
    el("div", {}, ...actions.map(([label, run]) => el("button", { type: "button", class: "btn sm", onclick: run }, label)))));
  mountChart(v, wrap, ui);
}

/** Header of a macro series, in the terminal's two lines: id, last value, "As Of" date and unit; the name under it. */
function seriesHeader(v: View, d: Loaded) {
  if (!v.header) return;
  const last = d.bars[d.bars.length - 1], prev = d.bars[d.bars.length - 2];
  const chg = last && prev ? last.close - prev.close : null;
  v.header.hidden = false;
  v.header.replaceChildren(el("div", { class: "gp-serhead" },
    el("div", {}, el("i", { class: "gp-serhead-tag", "aria-hidden": "true" }), el("b", {}, d.id), el("span", { class: "n" }, last ? num(last.close, Math.abs(last.close) >= 1000 ? 0 : 2) : "—"),
      chg === null ? null : el("span", { class: `n ${signClass(chg)}` }, `${chg > 0 ? "+" : ""}${num(chg, Math.abs(chg) >= 1000 ? 0 : 2)}`),
      el("span", { class: "k" }, t("Em", "As Of")), el("span", {}, last ? date(last.date) : "—"), el("span", {}, d.sec.unit ?? "")),
    el("div", { class: "nm" }, t(d.sec.name ?? d.id, d.sec.name_en ?? d.sec.name ?? d.id))));
}

/** "+12.34%" / "-5.00%" coloured by sign (chart legends). */
const signedPct = (r: number) => el("span", { class: signClass(r) }, `${r > 0 ? "+" : ""}${num(r * 100, 2)}%`);

/** Frame colours of every chart from the design tokens (plot on --chart-bg, a dotted --chart-dots grid, axis text
 *  --chart-axis, crosshair labels in the focus colour). Applied at creation and again on every theme change. */
function frameOptions() {
  const grid = cssVar("--chart-dots", "#565d68"), border = cssVar("--border", "#303844"), focus = cssVar("--focus", "#478cff");
  return {
    layout: { background: { color: cssVar("--chart-bg", "#000000") }, textColor: cssVar("--chart-axis", "#c4c4c4"), fontFamily: cssVar("--stack-num", "monospace") },
    grid: { vertLines: { color: grid, style: 4 }, horzLines: { color: grid, style: 4 } },  // sparse dots
    rightPriceScale: { borderColor: border },
    leftPriceScale: { borderColor: border },
    timeScale: { borderColor: border },
    crosshair: { vertLine: { color: cssVar("--chart-axis"), labelBackgroundColor: focus }, horzLine: { color: cssVar("--chart-axis"), labelBackgroundColor: focus } },
  };
}

/** `fit`: what a change of the chart's own width goes back to (default: every bar; CHART: its window). */
export function makeChart(v: View, box: HTMLElement, o: { fit?: () => void } = {}): IChartApi {
  const f = frameOptions();
  const chart = createChart(box, {
    autoSize: true,
    // Attribution is given in the status bar ("Charts by TradingView", linked) and HELP → Credits, as the licence allows,
    // so the logo no longer covers the bottom-left of the data.
    layout: { ...f.layout, attributionLogo: false },
    // Fine grid in both directions (reference 17). Grid lines sit on the axis labels, so the price ticks are spaced
    // out (tickMarkDensity) to about the time-label spacing: near-square cells.
    grid: f.grid,
    rightPriceScale: { ...f.rightPriceScale, tickMarkDensity: 7.5 },
    leftPriceScale: f.leftPriceScale,
    // Low minimum spacing so "fit" can show decades of daily bars (MAX) in a narrow panel.
    timeScale: { ...f.timeScale, minBarSpacing: 0.02 },
    crosshair: { mode: 0, ...f.crosshair },
    localization: { locale: settings.lang === "en" ? "en-US" : "pt-BR", priceFormatter: (p: number) => num(p) },
  });
  // The frame follows the theme; series colours are the caller's (CHART, SERIES and SEAS rebuild on a theme change).
  const off = onThemeChange(() => { try { chart.applyOptions(frameOptions()); } catch { /* chart already removed */ } });
  // Re-fit when the chart's own width changes (maximise, layout switch, window resize); otherwise it
  // keeps its bar spacing and leaves the new width empty. The time scale reports the size the chart
  // actually applied, so this runs after the resize, not before it. The first real width counts too: data
  // set while the box was still 0 px wide would otherwise keep a spacing that shows only the latest years.
  let lastW = 0;
  const onSize = (w: number) => {
    if (w > 0 && Math.abs(w - lastW) > 4) (o.fit ?? (() => chart.timeScale().fitContent()))();
    lastW = w;
  };
  chart.timeScale().subscribeSizeChange(onSize);
  v.onDispose(() => { off(); chart.timeScale().unsubscribeSizeChange(onSize); chart.remove(); });
  return chart;
}

/** With the tag layer: a series' last value (and title) on the axis tag layer instead of the chart's own axis label. */
function tagged(tags: AxisTags | null, series: ISeriesApi<SeriesType>, title?: string) {
  if (!tags) return;
  series.applyOptions({ lastValueVisible: false, title: "" });
  tags.add({ series, title });
}

/** Heikin-Ashi: close = OHLC average, open = midpoint of the previous HA body; high/low include both. */
export function heikinAshi(bs: Bar[]): Bar[] {
  const out: Bar[] = [];
  for (const b of bs) {
    const prev = out[out.length - 1];
    const close = (b.open + b.high + b.low + b.close) / 4;
    const open = prev ? (prev.open + prev.close) / 2 : (b.open + b.close) / 2;
    out.push({ time: b.time, open, close, high: Math.max(b.high, open, close), low: Math.min(b.low, open, close), volume: b.volume });
  }
  return out;
}

/** Main price series of a chart type. Its last value is a tag on the price axis with a dashed price line (Heikin-Ashi:
 *  see realLastLine, its own last value is a synthetic average). With the modern tag layer the tag is a DOM one. */
function addMain(chart: IChartApi, kind: Kind, extra: { title?: string; priceScaleId?: string } = {}, tags: AxisTags | null = null, tails: string[] = []): ISeriesApi<SeriesType> {
  const theme = chartTheme(tails), d: ChartDefaults = chartDefaults(), look = serProps(tails, "MAIN");
  const up = theme?.up ?? (d.upColor || cssVar("--chart-candle-up")), dn = theme?.down ?? (d.downColor || cssVar("--chart-candle-down"));
  const line = seriesColor(tails, "MAIN", theme?.ink ?? (d.lineColor || cssVar("--chart-line")));
  const mountain = theme ? { topColor: theme.areaTop, bottomColor: theme.areaBottom } : d.areaColor ? { topColor: lcAlpha(d.areaColor, 0.5), bottomColor: lcAlpha(d.areaColor, 0.12) }
    : { topColor: MOUNTAIN.topColor, bottomColor: MOUNTAIN.bottomColor };
  const lineWidth = (look.w ?? d.lineWidth) as 1 | 2 | 3 | 4, lineStyle = look.d ?? 0;
  const ha = kind === "HA" ? { lastValueVisible: false, priceLineVisible: false } : {};
  const tag = { lastValueVisible: d.lastTags, priceLineVisible: d.priceLine, priceLineStyle: 2, priceLineWidth: 1, ...extra, ...ha } as const;
  const wide = d.barWidth === "wide" && d.thickZoom;
  const points = { pointMarkersVisible: d.points === "dots", pointMarkersRadius: 2 };
  const s = kind === "CANDLE" || kind === "HA"
    ? chart.addSeries(CandlestickSeries, { upColor: d.customCandles ? d.moveUp : up, downColor: d.customCandles ? d.moveDown : dn,
      borderVisible: !!d.candleBorder || !wide, borderColor: d.candleBorder || theme?.background || cssVar("--chart-bg"),
      wickUpColor: d.customCandles ? d.moveUp : up, wickDownColor: d.customCandles ? d.moveDown : dn, ...tag })
    : kind === "BARS" ? chart.addSeries(BarSeries, { upColor: d.customBars ? d.moveUp : line, downColor: d.customBars ? d.moveDown : line, thinBars: !wide, ...tag })
    : kind === "MTN" ? chart.addSeries(AreaSeries, { lineColor: line, lineWidth, lineStyle, ...points, ...mountain, ...tag })
    : kind === "HIST" ? chart.addSeries(HistogramSeries, { color: line, base: 0, ...tag })
    : chart.addSeries(LineSeries, { color: line, lineWidth, lineStyle, ...points, ...tag });
  if (kind !== "HA") tagged(tags, s, extra.title);  // Heikin-Ashi: realLastLine registers the real close
  return s;
}

/** Heikin-Ashi closes at the OHLC average, a price that never traded: the axis tag and the dashed last-price line
 *  show the real close of the last bar shown instead (call it on every paint). Other kinds: a no-op. */
function realLastLine(series: ISeriesApi<SeriesType>, kind: Kind, tags: AxisTags | null = null): (b: Bar | undefined) => void {
  if (kind !== "HA") return () => {};
  let line: IPriceLine | null = null;
  let tag: { price: number; color: string } | null = null;
  tags?.add({ series, value: () => tag });
  return (b) => {
    if (!b) return;
    const o = { price: b.close, color: b.close >= b.open ? cssVar("--chart-candle-up") : cssVar("--chart-candle-down"), lineWidth: 1 as const,
                lineStyle: 2, axisLabelVisible: !tags, title: "" };
    tag = { price: o.price, color: o.color };
    if (line) line.applyOptions(o); else line = series.createPriceLine(o);
  };
}

/** Time zone of the exchange a security trades on, for the intraday VWAP session; crypto trades 24 h on the UTC day. */
function exchangeTz(sec: string): string {
  const s = sec.toUpperCase();
  if (s.endsWith(".CRYPTO") || s.endsWith(".CR") || s.endsWith(".PERP")) return "UTC";
  if (s.endsWith(".US")) return "America/New_York";
  return "America/Sao_Paulo";
}

/** Points for the main series of `kind`. */
/** LAX tail: the VS security in real prices on the other price axis (its own scale), instead of sharing the main one.
 *  Returns the scale id the comparison uses. */
function cmpAxis(chart: IChartApi, side: string, own: boolean): string {
  if (!own) return side;
  const other = side === "left" ? "right" : "left";
  chart.applyOptions(other === "left" ? { leftPriceScale: { visible: true, borderVisible: true } } : { rightPriceScale: { visible: true } });
  return other;
}

/** HILO tail: "Hi:" over the highest bar of the window shown and "Lo:" under the lowest, repainted with the bars. */
function hiLoMarkers(series: ISeriesApi<SeriesType>, on: boolean): (bs: Bar[]) => void {
  const stars = chartDefaults().points === "stars";
  if (!on && !stars) return () => {};
  const m = createSeriesMarkers(series, []);
  return (bs) => {
    if (!bs.length) return m.setMarkers([]);
    const hiOf = (b: Bar) => b.high ?? b.close, loOf = (b: Bar) => b.low ?? b.close;
    let hi = 0, lo = 0;
    bs.forEach((b, i) => { if (hiOf(b) > hiOf(bs[hi])) hi = i; if (loOf(b) < loOf(bs[lo])) lo = i; });
    const color = cssVar("--text-secondary");
    const marks = [
      { i: hi, m: { time: bs[hi].time, position: "aboveBar" as const, shape: "arrowDown" as const, color, text: `Hi: ${num(hiOf(bs[hi]))}` } },
      { i: lo, m: { time: bs[lo].time, position: "belowBar" as const, shape: "arrowUp" as const, color, text: `Lo: ${num(loOf(bs[lo]))}` } },
    ].sort((a, b) => a.i - b.i).map((x) => x.m);
    const dots = stars ? bs.map((b) => ({ time: b.time, position: "inBar" as const, shape: "circle" as const, size: 0, text: "★", color })) : [];
    m.setMarkers([...dots, ...(on ? marks : [])].sort((a, b) => timeNum(a.time) - timeNum(b.time)));
  };
}

function mainData(kind: Kind, bs: Bar[], tails: string[] = []): any[] {
  const ohlc = ({ time, open, high, low, close }: Bar) => ({ time, open, high, low, close });
  if (kind === "HA") return heikinAshi(bs).map(ohlc);
  if (kind === "HIST") {
    // A field that crosses zero (a % change, a spread) is coloured by its sign; a price by its move from the previous bar.
    const theme = chartTheme(tails), d = chartDefaults();
    const up = theme?.up ?? (d.upColor || cssVar("--chart-candle-up")), dn = theme?.down ?? (d.downColor || cssVar("--chart-candle-down"));
    const signed = bs.some((b) => b.close < 0);
    return bs.map((b, i) => ({ time: b.time, value: b.close, color: (signed ? b.close >= 0 : i === 0 || b.close >= bs[i - 1].close) ? up : dn }));
  }
  if (kind === "CANDLE" || kind === "BARS") return bs.map(ohlc);
  return bs.map((b) => ({ time: b.time, value: b.close }));
}

// ------------------------------------------------------------------ replay, paper, drawings sidebar
/** Replay and Paper wiring shared by the daily and intraday renderers. `show(n)` paints the first n bars (series,
 *  volume, studies, drawings); exiting the replay shows them all again. Drawings and the paper ticket stay on. */
function chartModes(o: {
  v: View; chart: IChartApi; series: ISeriesApi<SeriesType>; wrap: HTMLElement; box: HTMLElement; ui: BarUi;
  total: () => number; show: (n: number) => void; bar: (i: number) => Bar | undefined; fmt: (i: number) => string;
  /** Rebased (VS Base 100) charts have no tradable price: Paper is off there. */
  paperOk: boolean;
  /** The modern tag layer (null elsewhere), for the paper position's price label. */
  tags?: AxisTags | null;
  /** The chart's window again (leaving the replay). */
  fit: () => void;
}): { replaying(): boolean; refresh(): void } {
  const { v, chart, wrap, ui } = o;
  let rb: Replay | null = null;
  let fresh = false;   // the next onShow is the replay's first frame
  let paper: PaperLayer | null = null;

  // Keep the replay bar in view: open on the ~120 bars before the start, then scroll when it reaches the right edge.
  const onShow = (n: number) => {
    o.show(n);
    const ts = chart.timeScale();
    if (fresh) {
      fresh = false;
      ui.replay.classList.add("on");
      ts.setVisibleLogicalRange({ from: Math.max(-2, n - 121), to: n - 1 + 25 });
    } else {
      const r = ts.getVisibleLogicalRange();
      if (r && (n - 1 > r.to - 2 || n - 1 < r.from)) {
        const w = r.to - r.from;
        ts.setVisibleLogicalRange({ from: n - 1 - w * 0.85, to: n - 1 + w * 0.15 });
      }
    }
    paper?.refresh();
  };
  const onExit = () => {
    ui.replay.classList.remove("on");
    o.show(o.total());
    o.fit();
    paper?.refresh();
  };
  ui.replay.disabled = o.total() < 2;
  ui.replay.addEventListener("click", () => {
    if (rb?.isOn()) {
      rb.stop();
      return onExit();
    }
    // A fresh bar each time: the intraday history grows with the live refresh. pick() shows the "click the chart"
    // hint (with a 70% default) and starts on the clicked bar.
    rb?.stop();
    const total = o.total();
    fresh = true;
    rb = replayBar({ host: wrap, total, onShow, onExit, fmt: o.fmt, indexAt: chartIndexAt(chart, o.box, total), pickArea: o.box });
    rb.pick();
  });

  // Paper: the ticket and the position line (paper.ts); in replay its orders fill at the replay bar's close.
  const setPaper = (on: boolean) => {
    if (on && !paper) {
      paper = attachPaper({ v, chart, series: o.series, host: wrap, tags: o.tags,
        replay: () => {
          if (!rb?.isOn()) return null;
          const b = o.bar(rb.current() - 1);
          return b ? { price: b.close, time: b.time } : null;
        } });
    } else if (!on && paper) {
      paper.dispose();
      paper = null;
    }
    ui.paper.classList.toggle("on", on);
  };
  ui.paper.disabled = !o.paperOk;
  if (!o.paperOk) ui.paper.title = t("Paper trading fica desligado no modo comparação rebaseado (Base 100)", "Paper trading is off in the rebased comparison (Base 100)");
  ui.paper.addEventListener("click", () => {
    const on = !paper;
    save("pbb.chart.paper", on);
    setPaper(on);
  });
  if (o.paperOk && load<boolean>("pbb.chart.paper", false)) setPaper(true);

  v.onDispose(() => {
    rb?.stop();
    paper?.dispose();
  });
  return {
    replaying: () => !!rb?.isOn(),
    refresh() { paper?.refresh(); },
  };
}

/** The drawings sidebar sits on the chart host's left edge: the plot and the legend start after it. */
function reserveSidebar(wrap: HTMLElement) {
  wrap.classList.add("has-side");
  wrap.style.setProperty("--ct-side", `${SIDEBAR_W}px`);
}

/** CHART's body: the plot host (legend box, chart, drawing bar, replay bar) and the Edit Chart column. */
function mountChart(v: View, wrap: HTMLElement, ui: BarUi) {
  wrap.classList.add("ct-main");
  v.body.replaceChildren(el("div", { class: "ct-shell gp-shell" }, el("div", { class: "gp-body" }, el("div", { class: "gp-plots" }, wrap), ui.sidebar)));
}

/** Series colours are read from the tokens when a chart is built: a theme (or palette) switch rebuilds the view. */
export function rebuildOnTheme(v: View) {
  v.onDispose(onThemeChange(() => v.retail(v.ctx.tails)));
}

// ------------------------------------------------------------------ formula panes, band, title, slide, keys
/** A name tag at the top left of a stacked pane (as the volume pane has). */
function paneLabel(chart: IChartApi, wrap: HTMLElement, pane: number, text: string, color: string) {
  const label = el("span", { class: "gp-pane-label", title: text }, el("i", { style: { background: color } }), el("span", {}, text));
  wrap.append(label);
  const locate = () => { try { label.style.top = `${chart.panes().slice(0, pane).reduce((y, p) => y + p.getHeight() + 1, 4)}px`; } catch { /* chart gone */ } };
  const ro = new ResizeObserver(locate);
  ro.observe(wrap);
  return { locate, dispose: () => ro.disconnect() };
}

/** An expression of the chart (EXPR:), computed on the main bars: what plotExprs draws. */
interface ExprIn { spec: ExprSpec; tail: string; label: string; vals: (number | null)[]; note: string }
/** Each expression in a stacked pane of its own (under the volume and the comparison), with its name on the pane. */
function plotExprs(chart: IChartApi, wrap: HTMLElement, tails: string[], list: ExprIn[], times: Time[]) {
  const colors = palette();
  const fmt = (y: number) => num(y, Math.abs(y) >= 100 ? 1 : Math.abs(y) >= 1 ? 2 : 3);
  return list.map((x, i) => {
    const key = `EXPR:${x.spec.id}`, p = serProps(tails, key), color = seriesColor(tails, key, colors[(i + 1) % colors.length]);
    const pane = chart.panes().length;
    const common = { priceLineVisible: false, lastValueVisible: true, title: "", visible: !tails.includes(`HIDE:${key}`), priceFormat: { type: "custom" as const, formatter: fmt, minMove: 0.001 } };
    const lw = (p.w ?? 2) as 1 | 2 | 3 | 4, lineStyle = p.d ?? 0;
    const s: ISeriesApi<SeriesType> = p.st === "AREA" ? chart.addSeries(AreaSeries, { lineColor: color, topColor: lcAlpha(color, 0.3), bottomColor: lcAlpha(color, 0.04), lineWidth: lw, lineStyle, ...common }, pane)
      : p.st === "BARS" ? chart.addSeries(HistogramSeries, { color, ...common }, pane)
      : chart.addSeries(LineSeries, { color, lineWidth: lw, lineStyle, lineType: p.st === "STEP" ? 1 : 0, ...common }, pane);
    chart.panes()[pane].setStretchFactor(0.34);
    chart.panes()[0].setStretchFactor(1);
    const tag = paneLabel(chart, wrap, pane, x.label, color);
    let pts: ChartPoint[] = [];
    return {
      target: { key, label: x.label, sub: t("Fórmula", "Formula"), series: s, points: () => pts, color, tail: x.tail, note: x.note } satisfies PlotTarget,
      update(n: number) {
        pts = x.vals.slice(0, n).flatMap((value, k) => (value == null ? [] : [{ time: times[k], value }]));
        s.setData(pts);
        tag.locate();
      },
      column: { name: x.label, data: () => dataMap(s) },
      legend: () => ({ name: x.label, color, value: pts.at(-1)?.value ?? null }),
      dispose: tag.dispose,
    };
  });
}

/** BAND: the high-low envelope of the bars shaded on a canvas over the price pane (only where a bar has both). */
function bandEnvelope(chart: IChartApi, series: ISeriesApi<SeriesType>, wrap: HTMLElement, bars: () => Bar[], color: () => string) {
  const canvas = el("canvas", { class: "ch-band", "aria-hidden": "true" }) as HTMLCanvasElement;
  wrap.append(canvas);
  let frame = 0;
  const draw = () => {
    frame = 0;
    try {
      const origin = wrap.getBoundingClientRect(), ce = chart.chartElement().getBoundingClientRect();
      const leftAxis = chart.priceScale("left").options().visible ? chart.priceScale("left").width() : 0;
      const { width: w, height: h } = chart.paneSize(0);
      if (w < 10 || h < 10) { canvas.style.display = "none"; return; }
      const dpr = window.devicePixelRatio || 1;
      Object.assign(canvas.style, { display: "block", left: `${ce.left - origin.left + leftAxis}px`, top: `${ce.top - origin.top}px`, width: `${w}px`, height: `${h}px` });
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
      const g = canvas.getContext("2d");
      if (!g) return;
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, w, h);
      const ts = chart.timeScale(), list = bars(), vr = ts.getVisibleLogicalRange();
      const from = vr ? Math.max(0, Math.floor(vr.from) - 2) : 0, to = vr ? Math.min(list.length - 1, Math.ceil(vr.to) + 2) : list.length - 1;
      // Runs of bars that have a high and a low; a bar without them breaks the band.
      const runs: { x: number; hi: number; lo: number }[][] = [];
      let run: { x: number; hi: number; lo: number }[] = [];
      for (let i = from; i <= to; i++) {
        const b = list[i];
        const x = b && b.rawHigh != null && b.rawLow != null ? ts.timeToCoordinate(b.time) : null;
        const hi = x === null ? null : series.priceToCoordinate(b.high), lo = x === null ? null : series.priceToCoordinate(b.low);
        if (x === null || hi === null || lo === null) { if (run.length) runs.push(run); run = []; continue; }
        run.push({ x, hi, lo });
      }
      if (run.length) runs.push(run);
      const c = color();
      for (const r of runs) {
        if (r.length < 2) continue;
        g.beginPath();
        r.forEach((p, k) => (k ? g.lineTo(p.x, p.hi) : g.moveTo(p.x, p.hi)));
        for (let k = r.length - 1; k >= 0; k--) g.lineTo(r[k].x, r[k].lo);
        g.closePath();
        g.fillStyle = withAlpha(c, 0.16);
        g.fill();
        g.lineWidth = 1;
        g.strokeStyle = withAlpha(c, 0.55);
        for (const edge of ["hi", "lo"] as const) {
          g.beginPath();
          r.forEach((p, k) => (k ? g.lineTo(p.x, p[edge]) : g.moveTo(p.x, p[edge])));
          g.stroke();
        }
      }
    } catch { /* chart already removed */ }
  };
  const redraw = () => { if (!frame) frame = requestAnimationFrame(draw); };
  const ts = chart.timeScale();
  ts.subscribeVisibleLogicalRangeChange(redraw);
  ts.subscribeSizeChange(redraw);
  const ro = new ResizeObserver(redraw);
  ro.observe(wrap);
  const off = onThemeChange(redraw);
  return {
    redraw,
    dispose() {
      cancelAnimationFrame(frame);
      ro.disconnect();
      off();
      try { ts.unsubscribeVisibleLogicalRangeChange(redraw); ts.unsubscribeSizeChange(redraw); } catch { /* chart gone */ }
      canvas.remove();
    },
  };
}

/** TITLE: the chart's own title in a strip over the plot; a click edits it in place (Enter keeps, Esc leaves it). */
function titleBanner(v: View, wrap: HTMLElement, sub: string) {
  const title = chartTitleOf(v.ctx.tails) || (chartDefaults().titleTrack ? v.ctx.security ?? v.ctx.tails[0] : ""), plots = wrap.parentElement;
  if (!title || !plots) return;
  const text = el("span", { class: "gp-banner-t" }, title);
  const banner = el("div", { class: "gp-banner", title: t("Clique para editar o título (97) Editar → Título do gráfico)", "Click to edit the title (97) Edit → Chart Title)") },
    text, el("span", { class: "gp-banner-s" }, sub));
  banner.addEventListener("click", () => {
    if (banner.querySelector("input")) return;
    const input = el("input", { value: title, maxlength: 120, "aria-label": t("Título do gráfico", "Chart title") }) as HTMLInputElement;
    let done = false;
    const finish = (commit: boolean) => {
      if (done) return;
      done = true;
      if (commit && input.value.trim() !== title) v.retail(withChartTitle(v.ctx.tails, input.value));
      else input.replaceWith(text);
    };
    input.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") finish(true); else if (e.key === "Escape") finish(false); });
    input.addEventListener("blur", () => finish(true));
    text.replaceWith(input);
    input.focus();
    input.select();
  });
  plots.classList.add("has-banner");
  plots.prepend(banner);
}

/** The slide's table: each series on the chart over the window — last, change, high and low. */
function summaryTable(targets: PlotTarget[], from: Time, to?: Time): { headers: string[]; rows: string[][] } {
  const start = timeNum(from);
  const end = to !== undefined ? timeNum(to) : null;
  const rows = targets.flatMap((q): string[][] => {
    const pts = q.points().filter((p) => {
      const k = timeNum(p.time);
      return k >= start && (end === null || k <= end) && Number.isFinite(p.value);
    });
    if (!pts.length) return [];
    const vals = pts.map((p) => p.value), first = vals[0], last = vals[vals.length - 1];
    const chg = first ? (last / first - 1) * 100 : null;
    const f = (x: number) => (Math.abs(x) >= 1e6 ? big(x) : num(x));
    return [[`${q.label}${q.sub ? ` · ${q.sub}` : ""}`, f(last), chg === null || !Number.isFinite(chg) ? "—" : `${chg > 0 ? "+" : ""}${num(chg, 2)}%`, f(Math.max(...vals)), f(Math.min(...vals))]];
  }).slice(0, 8);
  return { headers: [t("Série", "Series"), t("Último", "Last"), t("Var. %", "Chg %"), t("Máxima", "High"), t("Mínima", "Low")], rows };
}

/** The chart's single-key shortcuts (chartpresets.ts): the plot tools are pressed as if clicked, the rest act directly. */
function chartKeys(v: View, ui: BarUi, chart: IChartApi, side: string) {
  const find = (sel: string) => v.body.querySelector<HTMLButtonElement>(sel) ?? v.tool.querySelector<HTMLButtonElement>(sel);
  const press = (sel: string) => { const b = find(sel); if (b && !b.disabled) b.click(); };
  const scale = (k: "LOG" | "PCT") => {
    const label = k === "LOG" ? "log" : "%";
    const b = [...v.body.querySelectorAll<HTMLButtonElement>(".ct-fbtn"), ...v.tool.querySelectorAll<HTMLButtonElement>(".ct-fbtn")].find((x) => x.textContent === label);
    if (b) return b.click();
    const prefs = panelPrefs(v);
    prefs.scale = prefs.scale === k ? "N" : k;
    try { chart.priceScale(side).applyOptions({ mode: prefs.scale === "PCT" ? 2 : prefs.scale === "LOG" ? 1 : 0 }); } catch { /* chart gone */ }
  };
  bindChartShortcuts(v, {
    track: () => press('[data-k="track"]'),
    annotate: () => press('[data-k="pencil"]'),
    news: () => press('[data-k="news"]'),
    events: () => ui.host.setEvents(!ui.host.eventsOn()),
    dist: () => toggleDist(v),
    log: () => scale("LOG"),
    pct: () => scale("PCT"),
    invert: () => toggleTail(v, "INV", "NOINV", isInverted(v.ctx.tails, chartDefaults().invertScale)),
    present: () => ui.exportPresentation?.(),
    templates: () => showTemplatesDialog(v, ui.o.id, v.ctx.tails),
    shortcuts: () => showChartShortcuts(v),
  });
}
/** Export Presentation with this chart's slide (present.ts loads on first use). */
function presentWith(v: View, ui: BarUi) {
  ui.exportPresentation = () => {
    const slide = ui.slideInput?.();
    if (slide) void import("./present").then((m) => m.openPresentationExport(v, slide)).catch((e) => toast(`${t("Falha na apresentação", "Presentation failed")}: ${e?.message ?? e}`));
  };
}

/** GIP applies the configurable day/minute pair. Explicit periods and bars win. */
function intradayChart(v: View) {
  const d = chartDefaults(), tails = v.ctx.tails;
  const frame = tails.some(isChartBar) ? [] : [d.intraMinutes + "MIN"];
  const range = tails.some(isChartPeriod) ? [] : [d.intraDays + "D"];
  v.run([v.ctx.security, "CHART", ...tails, ...frame, ...range, ...(v.ctx.fn === "GIP" ? [] : [v.ctx.fn])].join(" "));
}
register({ name: "GIP", title: ["Gráfico intradiário", "Intraday Chart"], needsSecurity: true, usage: "GIP <TICKER>", examples: ["GIP PETR4"],
  help: ["Gráfico com o intervalo e o período intradiários configurados.", "Chart with the configured intraday interval and range."], render: intradayChart });
register({ name: "GIPS", title: ["Gráfico intradiário compacto", "Scrunch Intraday Chart"], needsSecurity: true, usage: "GIPS <TICKER>", examples: ["GIPS PETR4"],
  help: ["Compacta as barras da sessão na largura configurada.", "Fit the session bars to the configured minimum width."], render: intradayChart });
register({ name: "GIPW", title: ["Gráfico intradiário deslizante", "Sliding Intraday Chart"], needsSecurity: true, usage: "GIPW <TICKER>", examples: ["GIPW PETR4"],
  help: ["Exibe uma janela de intervalos recentes.", "Show a sliding window of recent intervals."], render: intradayChart });

// ------------------------------------------------------------------ CHART
register({
  name: "CHART",
  title: ["Gráfico de preços", "Price chart"],
  needsSecurity: true,
  tails: [...CHART_PERIODS, "ADJ", "RAW", "SEMAJ", ...STYLES, "VS", "PX", "B100", "LAX", "HILO", ...STUDY_TAILS, "MTF", ...BAR_TAILS, "EVENTS", "DIST", "NODIST", "INV", "BAND", "EVFLOAT", "EVAXIS"],
  aliases: ["GP"],
  usage: "<TICKER> CHART [1MIN|2MIN|5MIN|15MIN|30MIN|1H|90MIN|DAILY|WEEKLY|MONTHLY|QUARTERLY|SEMI|YEARLY] [período] [LINE|MTN|CANDLE|BARS|HA|HIST] [HILO] [ADJ|RAW|SEMAJ] [MA|EMA|BB|VWAP|ICHI|VAP|GARCH|KC|DC|SUPERT|PSAR|KAMA|PIVOT|FIBPIV|RSI|MACD|STOCH|ADX|ATR|OBV|CCI|WILLR|MFI|CMF|AD|CHO|AROON|AROONOSC|VTX|TRIX|KST|STOCHRSI|ROC|PPO] [MTF] [VS <TICKER>|CDI|IBOV|USDBRL|BRENT [PX|LAX|B100]] [FIELD:<campo>] [EVENTS]",
  help: [
    "Gráfico de preço + volume no leiaute do terminal: a linha de campos (datas, campo, moeda, médias móveis, eventos) e uma linha de teclas — períodos (1D e 3D são intradiários), tamanho da barra, tipo (linha, montanha, candles, barras OHLC, Heikin-Ashi), Tabela, Dados relacionados (índices, pares e campos do ativo), Adicionar dados (ativo, campo, série SGS:432… ou estudo; cada um vira uma série própria), Editar gráfico e ⚙ (padrões, escala, barra de desenho, vínculo). O campo (Últ preço) oferece o que existe para o ativo: preço e volatilidade calculados das barras, P/L, P/VP, EV/EBITDA e margens de 12 meses ponto no tempo (CVM / SEC; Yahoo na falta), estimativas e preço-alvo do consenso, posição vendida, vol implícita, insiders e notícias; um campo sem dados diz por quê. 97) Editar tem Indicadores (médias, EMA, Bollinger, VWAP, Ichimoku, perfil de volume, IFR, MACD, estocástico, ADX, ATR, OBV; Keltner, Donchian, Supertrend, SAR parabólico, KAMA, pivôs clássicos e de Fibonacci, CCI, Williams %R, MFI, CMF, A/D, Chaikin, Aroon, Vortex, TRIX, KST, StochRSI, ROC, PPO; os osciladores ficam num painel abaixo ou, com 'sobre o preço', sobrepostos ao gráfico numa escala própria — cauda OV:MACD etc.), 96) Ações tem Replay (toca as barras em sequência a partir de um ponto clicado), MTF (o mesmo ativo em 3 tempos gráficos) e Paper (ordens simuladas sobre o preço atrasado, sem corretora). Annotate abre a barra de desenho à esquerda (linhas, Fibonacci, texto, alerta de preço que vira regra no SALT). O último preço e cada indicador aparecem como etiqueta no eixo. Ctrl+Z / Ctrl+Y desfazem e refazem edições. » guarda o ajuste e a comparação; sobre o gráfico: Track (cruz e leitura), Annotate, News (manchetes por dia; clique abre) e, em Eventos, resultados, proventos, desdobramentos, recomendações, arquivamentos e insiders no eixo do tempo e Zoom (arraste um período; duplo clique volta). VS <TICKER> sobrepõe outro ativo em linha pontilhada: 'Base 100' (B100) rebaseia ambos a 100; 'Preço' (PX) mostra o preço real dos dois no mesmo eixo. 'Eixo próprio' (LAX) põe o ativo comparado em preço real num eixo à esquerda. HIST desenha o campo como histograma (verde/vermelho pelo sinal; ex.: FIELD:CHG_PCT_1D HIST = variação diária em colunas) e HILO marca a máxima e a mínima no gráfico (⚙). A última escolha vira o padrão. Fontes: COTAHIST importado manualmente (IMPORT) tem prioridade; brapi completa os últimos ~3 meses. ADJ sobrepõe a série ajustada por proventos calculada internamente (fator 1 − D/P na data-com). SEMAJ (» Ajuste → Sem ajuste) mostra uma ação da B3 como negociada, sem desdobramentos nem proventos, pelas barras cruas que a brapi v2 enviou (includeRaw, plano Pro). A base é impressa no gráfico. Também gráfico de índices, commodities e câmbio (CDI, IPCA, IBOV, BRENT, WTI, USDBRL; ex.: BRENT CMDTY CHART). VS CDI/SELIC/IPCA fica sempre em base 100, com a ação em retorno total (proventos reinvestidos; RAW = só preço) e o excesso em p.p. na legenda.",
    "Price + volume chart in the terminal's layout: the field line (dates, field, currency, moving averages, key events) and one row of keys — ranges (1D and 3D are intraday), bar size, chart type (line, mountain, candles, OHLC bars, Heikin-Ashi), Table, Related Data (indices, peers and the security's fields), Add Data (a security, a field, a series such as SGS:432 or a study; each becomes a series of its own), Edit Chart and ⚙ (defaults, price scale, drawing bar, link). The field (Last Px) lists what the security has: price and volatility from the bars, 12-month P/E, P/B, EV/EBITDA and margins point in time (CVM / SEC; Yahoo otherwise), consensus estimates and target price, short interest, implied vol, insiders and news; a field without data says why. 97) Edit has Indicators (moving averages, EMA, Bollinger, VWAP, Ichimoku, volume profile, RSI, MACD, stochastic, ADX, ATR, OBV; Keltner, Donchian, Supertrend, parabolic SAR, KAMA, classic and Fibonacci pivots, CCI, Williams %R, MFI, CMF, A/D, Chaikin, Aroon, Vortex, TRIX, KST, StochRSI, ROC, PPO; oscillators sit in a pane below or, with 'over price', over the chart on a scale of their own — tail OV:MACD etc.), 96) Actions has Replay (plays the bars in sequence from a clicked point), MTF (the same security on 3 timeframes) and Paper (simulated orders on the delayed price, no broker). Annotate opens the drawing bar at the left (lines, Fibonacci, text, a price alert that becomes a SALT rule). The last price and every study show as a tag on the axis. Ctrl+Z / Ctrl+Y undo and redo chart edits. » holds the adjustment and the comparison; over the plot: Track (crosshair and readout), Annotate, News (headlines by day; click opens) and, under Key Events, earnings, dividends, splits, rating changes, filings and insiders on the time axis and Zoom (drag a period; double-click resets). VS <TICKER> overlays another security as a dotted line: 'Base 100' (B100) rebases both to 100; 'Price' (PX) shows both real prices on the same axis. 'Own axis' (LAX) puts the compared security in real prices on a left axis. HIST draws the field as a histogram (green/red by sign; e.g. FIELD:CHG_PCT_1D HIST = the daily change as columns) and HILO marks the high and low on the plot (⚙). Your last choice becomes the default. Manually imported COTAHIST (IMPORT) takes priority; brapi fills the last ~3 months. ADJ overlays the in-house dividend-adjusted series (factor 1 − D/P on the cum date). SEMAJ (» Adjust → Unadjusted) shows a B3 equity as traded, without splits or dividends, from the raw bars brapi v2 sent (includeRaw, Pro plan). The base is printed on the chart. Also charts indexes, commodities and FX (CDI, IPCA, IBOV, BRENT, WTI, USDBRL; e.g. BRENT CMDTY CHART). VS CDI/SELIC/IPCA is always base 100, with the stock as total return (dividends reinvested; RAW = price only) and the excess in pp in the legend.",
  ],
  async render(v) {
    const tails = v.ctx.tails, id = v.ctx.security ?? "";
    const freqTail = tails.find((x) => FREQ_TAILS.includes(x));
    // An interval tail, or 1D / 3D / 5D without a daily or longer bar size (the period keys): intraday.
    const d = chartDefaults();
    const minutes = parseInt(tails.find((x) => /^\d+MIN$/.test(x)) ?? "0");
    const custom: typeof INTERVALS[number] | undefined = minutes > 0 && minutes <= 90 ?
      [minutes + "MIN", minutes + "m", minutes % 5 === 0 ? "5m" : "1m", "3D"] : undefined;
    const iv = INTERVALS.find((i) => tails.includes(i[0])) ?? custom
      ?? (freqTail ? undefined : tails.includes("1D") ? INTERVALS.find((i) => i[0] === d.period1D) ?? INTERVALS[0] : tails.includes("3D") || tails.includes("5D") ? INTERVALS.find((i) => i[0] === d.period3D) ?? INTERVALS[2] : undefined);
    barKeys(v);
    if (tails.includes("MTF")) {
      rebuildOnTheme(v);
      securityHeader(v, { sec: id, own: true, terminal: true });
      const own = tails.find((x) => x.startsWith("MTF:"))?.slice(4).split(",").filter(Boolean);
      const frames = own?.length ? own : defaultMtfFrames(iv ? [iv[0]] : []);
      chartBar(v, { id, period: "", iv: iv?.[0], bar: iv?.[0] ?? freqTail ?? "DAILY", mtf: frames, kind: kindOf(tails, true), ohlc: true });
      return renderMtf(v, frames);
    }
    if (iv) return renderIntraday(v, iv);
    return renderDaily(v, id);
  },
});

/** "94 <GO>" … "97 <GO>" press the crimson bar's buttons; "1 <GO>" opens Edit Chart. */
function barKeys(v: View) {
  numberKeys(v, (n) => {
    const b = n >= 94 && n <= 97 ? v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`) : null;
    if (b && !b.disabled) setTimeout(() => b.click());  // the menu opens after numberKeys has closed the one of the number just typed
    return !!b;
  });
}

/** Fields quoted like the price (the same axis); an EPS or a book value per share is in the same currency but not a price. */
const PRICE_LIKE = ["PR005", "PR006", "PR007", "PR008", "BE090"];

/** The field list if it is at hand soon; the chart never waits long for it (a slow worker, an older one). */
const listSoon = (id: string, ms: number): Promise<FieldList | null> => Promise.race([fieldList(id).catch(() => null), new Promise<null>((r) => setTimeout(() => r(null), ms))]);
async function defOf(id: string, code: string, list: FieldList | null): Promise<FieldDef> {
  if (code === "PR005") return LAST_PX;
  const hit = list?.fields.find((f) => f.code === code) ?? (await fieldList(id)).fields.find((f) => f.code === code);
  if (!hit) throw new Error(t(`${chartLabel(id)} não tem o campo ${code}`, `${chartLabel(id)} has no field ${code}`));
  return hit;
}
/** Currency on the toolbar: why it means nothing for this chart ("" = it does). */
function ccyOff(sub: Loaded | null, data: FieldData | null): string {
  if (!sub) return "";
  if (sub.series || isMacro(sub.sec) && (sub.sec as any).base100) return t("Índice ou taxa: sem moeda para converter", "Index or rate: no currency to convert");
  if (sub.sec.market === "FX" || /=X|_X\.YF$/.test(sub.id)) return t("Uma taxa de câmbio não se converte", "An exchange rate is not converted");
  if (data && data.unit !== "px" && data.unit !== "money") return t(`${t(data.def.name[0], data.def.name[1])}: sem moeda`, `${t(data.def.name[0], data.def.name[1])}: no currency`);
  return sub.sec.currency ? "" : t("Moeda desconhecida", "Unknown currency");
}

/** CHART on daily and longer bars, and SERIES: the whole history is on the chart, the window is what it opens on (scrolling
 *  back shows the rest; "Fit all" and a double click go back to the window). */
async function renderDaily(v: View, id: string) {
  rebuildOnTheme(v);
  const tails = v.ctx.tails, defs = chartDefaults(), prefs = panelPrefs(v);
  const series = isSeries(id);
  const freqTail = tails.find((x) => FREQ_TAILS.includes(x)) as Freq | undefined;
  const range = tails.map((x) => RANGE.exec(x)).find(Boolean);
  const periodFor = (f: Freq) => (range ? "" : tails.find(isChartPeriod) ?? (f === "DAILY" ? defs.period : f === "WEEKLY" ? defs.periodW : defs.periodM));
  let freq: Freq = freqTail ?? "DAILY";
  let period = periodFor(freq);
  const adj = tails.includes("ADJ"), vs = comparisonOf(tails), code = fieldCode(tails), tenor = tenorOf(tails);
  const hd = series ? null : securityHeader(v, { sec: id, own: false, terminal: true });
  // The bar is drawn at once (its menus work while the data loads) and again below with what the data allows.
  const opts: BarOpts = { id, period, bar: freq, kind: kindOf(tails, !series), ohlc: !series, list: null, tenor, intraday: !series };
  let ui = chartBar(v, opts);
  loading(v, series ? id.split(":")[0] : /\.(IDX|CMD|FX)$/.test(id) ? "BCB SGS / brapi / FRED" : "brapi / COTAHIST");
  try {
    const failed = (what: string) => (e: unknown) => { if ((e as Error)?.name === "AbortError") throw e; return { error: `${what}: ${(e as Error)?.message ?? e}` }; };
    const listP = listSoon(id, code === "PR005" ? 1200 : 8000);
    // A series is asked for the years its window needs (and some before it, to scroll back to); a whole daily one takes the
    // Central Bank half a minute, so only MAX asks for it.
    const asked = period, needed = range ? Math.ceil((Date.now() - Date.parse(range[1])) / (365.25 * 86_400_000)) + 1 : asked === "MAX" ? 100 : asked?.endsWith("Y") ? Number(asked.slice(0, -1)) + 2 : asked.endsWith("M") ? Math.ceil(parseInt(asked) / 12) + 2 : 3;
    const [first$, vsSub, addSubs, list] = await Promise.all([
      loadSubject(id, v.signal, Math.max(10, needed)),
      vs ? loadSubject(vs, v.signal, Math.max(10, needed)).catch(failed(vs)) : null,
      Promise.all(adds(tails).map((a) => (a.id === "." ? null : loadSubject(a.id, v.signal, Math.max(10, needed)).catch(failed(a.id))))),
      listP,
    ]);
    if (v.signal.aborted) return;
    let main: Loaded = first$;
    // SEMAJ: the B3 bars as traded (stored brapi raw bars), in place of the source's split-adjusted closes.
    const semaj = tails.includes("SEMAJ") && !series ? await asTraded(main, v.signal) : null;
    if (semaj?.ok) main = semaj.sub;
    if (series) {
      // A monthly, quarterly… series opens on its whole history unless a range was chosen.
      if (!asked && !range && FREQ_RANK[main.bar ?? "DAILY"] >= 2) main = await loadSubject(id, v.signal, 100).catch(() => first$);
      seriesHeader(v, main);
      const own = (main.bar ?? "DAILY") as Freq;
      if (FREQ_RANK[own] > FREQ_RANK[freq]) freq = own;
      period = periodFor(freq);
      if (!tails.some((x) => PERIODS.includes(x)) && !range && FREQ_RANK[own] >= 2) period = "MAX";
    } else {
      const hq = quoteFromBars(main.bars);
      hd?.update(hq ? { ...hq, currency: main.sec.currency ?? null, source: srcText(main.sources.join(" + ")), ingested: main.ingested, stale: main.stale } : null);
    }
    const from = range ? range[1] : cutoff(period), to = range ? range[2] : "9999";
    const notes: string[] = [main.note, semaj?.note ?? ""];
    let field: FieldDef = LAST_PX;
    let value: FieldData;
    try {
      field = await defOf(id, code, list);
      value = await fieldData(main, field, { tenor, from, signal: v.signal });
    } catch (e) {
      if ((e as Error)?.name === "AbortError") throw e;
      field = { ...LAST_PX, code, name: [code, code], short: [code, code] };
      value = { def: field, bars: [], unit: "", currency: null, source: "", note: "", tenors: [], shape: "daily", error: (e as Error).message };
    }
    const off = ccyOff(main, value), ccy = off ? undefined : currencyOf(tails);
    const isPrice = field.code === "PR005";
    Object.assign(opts, { period, bar: freq, field, list: list ?? (await listSoon(id, 0)), tenors: value.tenors, tenor: value.tenor ?? tenor, ccyOff: off, minFreq: series ? main.bar : "DAILY", sub: main,
      intraday: !series && !(isMacro(main.sec) && (main.sec as any).base100) && main.sec.market !== "CIX" });
    const ohlcData = isPrice && main.bars.some((b) => b.high != null && b.low != null && b.high !== b.low);
    if (value.error || (!value.bars.length && value.loading)) {
      // No data for the field: said, never another field under its name.
      ui = chartBar(v, { ...opts, ohlc: false, kind: kindOf(tails, false) });
      if (value.loading) reloadWhenReady(v, id, field, value, from);
      plotMessage(v, ui, value.loading ? t(`${field.name[0]}: lendo as demonstrações (${value.loading.done}/${value.loading.total})…`, `${field.name[1]}: reading the statements (${value.loading.done}/${value.loading.total})…`)
        : `${t("Sem dados para", "No data for")} ${t(field.name[0], field.name[1])} — ${value.error}`,
        [[t("Tentar de novo", "Retry"), () => v.retail(tails)], [t("Último preço", "Last Price"), () => v.retail(tails.filter((x) => !x.startsWith("FIELD:") && !x.startsWith("HORIZON:")))]]);
      v.status({ source: value.source || srcText(main.sources.join(" + ")), ingested: main.ingested, base: t(field.name[0], field.name[1]) });
      return;
    }
    if (value.loading) reloadWhenReady(v, id, field, value, from);
    const cmpOk = vsSub && !("error" in vsSub) ? vsSub : null;
    if (vsSub && "error" in vsSub) notes.push(vsSub.error);
    const cmpValue = cmpOk ? await defOf(cmpOk.id, field.code, null).then((d) => fieldData(cmpOk, d, { tenor: value.tenor ?? tenor, from, signal: v.signal }))
      .catch((e): FieldData => { if (e?.name === "AbortError") throw e; return { def: field, bars: [], unit: "", currency: null, source: "", note: "", tenors: [], shape: "daily", error: e.message }; }) : null;
    if (cmpOk && cmpValue?.error) notes.push(t(`${t(field.name[0], field.name[1])} indisponível para ${chartLabel(cmpOk.id, cmpOk.sec)}: ${cmpValue.error}`, `${t(field.name[0], field.name[1])} not available for ${chartLabel(cmpOk.id, cmpOk.sec)}: ${cmpValue.error}`));
    const [display, cmpDisplay] = await Promise.all([
      convertBars(v, value.bars, value.currency, ccy),
      cmpValue && !cmpValue.error ? convertBars(v, cmpValue.bars, cmpValue.currency, ccy) : null,
    ]);
    if (v.signal.aborted) return;
    notes.push(value.note, display.note, cmpDisplay?.note ?? "");
    const valid = display.bars.filter((b) => b.date <= to && finite(b.close));
    const fixedIncome = /BOND|FIXED|DEBT|GOVT/.test(opts.list?.kind ?? "") || /^(CDI|SELIC)\./.test(id);
    const bars = historyBars(valid, freq, value.shape === "flow", defs, new Intl.DateTimeFormat("en-CA", { timeZone: exchangeTz(id) }).format(), fixedIncome);
    const start = bars.findIndex((b) => endOf(b) >= from);
    const W0 = start < 0 || !defs.scrolling ? start : Math.max(start, bars.length - defs.dataPoints);
    if (!bars.length || W0 < 0) {
      ui = chartBar(v, { ...opts, ohlc: ohlcData, kind: kindOf(tails, ohlcData) });
      if (bars.length) plotMessage(v, ui, t(`Sem dados neste período: a série vai até ${date(endOf(bars[bars.length - 1]))}`, `No data in this period: the series ends on ${date(endOf(bars[bars.length - 1]))}`), [[t("Todo o histórico", "Whole history"), () => v.retail([...tails.filter((x) => !CHART_PERIODS.includes(x) && !RANGE.test(x)), "MAX"])]]);
      else if (series || isMacro(main.sec)) emptyState(v, `Sem dados para ${id}`, `No data for ${id}`);
      else emptyState(v, `Sem preços para ${id} — importe um COTAHIST (B3, download manual)`, `No prices for ${id} — import a COTAHIST file (B3, manual download)`, ["IMPORT"]);
      return;
    }
    const first = bars[W0], last = bars[bars.length - 1];
    const latest = [...main.bars].reverse().find((b) => b.close != null);
    const ends = bars.map(endOf), times = bars.map((b) => b.date as Time);
    // Comparison: as of each bar's last day; its base is the last point at or before the first bar of the window (IPCA is
    // monthly, dated at month end, so its anchor is the previous month end).
    const inCmp = cmpDisplay ? cmpDisplay.bars.filter((b) => finite(b.close) && b.date <= to) : [];
    const anchor = [...inCmp].reverse().find((b) => b.date <= endOf(first)) ?? inCmp.find((b) => b.date >= endOf(first));
    const hasCmp = !!anchor;
    const sec: Partial<SecurityRefV1> = main.sec, cmpSec: Partial<SecurityRefV1> = cmpOk?.sec ?? {};
    // An accumulated rate (CDI, Selic, IPCA) is an index with an arbitrary base: only the rebased view means anything.
    const rate = hasCmp ? (cmpSec.base100 ? cmpSec : sec.base100 ? sec : null) : null;
    const { norm: normAsk, separate } = comparisonMode(tails, hasCmp, vsDefault());
    const norm: Norm = first.close === 0 || (hasCmp && anchor!.close === 0) ? null : rate ? (normAsk === "PCT" ? "PCT" : "100") : normAsk;
    // Total return in a Base 100 comparison: ADJ, or by default against CDI/Selic/IPCA (RAW = price only). adj_close is the
    // close back-adjusted by (1 − D/P) at each cum date (dividends + gross JCP reinvested), so its ratio is a total return.
    const tr = isPrice && !!norm && norm !== "VIS" && (adj || (!!rate && !tails.includes("RAW")));
    const val = (b: CBar): number => (tr ? b.adj_close ?? b.close : b.close);
    const hasDivs = (bs: CBar[]) => bs.some((b) => b.adj_close != null && Math.abs(b.adj_close / b.close - 1) > 1e-9);
    const trMain = tr && hasDivs(bars), trCmp = tr && hasDivs(inCmp);
    const rebased = norm === "100" || norm === "PCT";
    const ohlc = ohlcData && norm !== "PCT";
    const kind = kindOf(tails, ohlc && !rebased, tails.some((x) => STUDY_TAILS.includes(x)) ? defs.taStyle : defs.style);
    ui = chartBar(v, { ...opts, kind, ohlc: ohlc && !rebased, norm: !!norm });
    const pxBase = series ? `${sec.unit ?? ""}`.trim() || t("nível publicado", "level as published")
      : isMacro(sec) ? (sec.base100 ? t("índice acumulado = 100 no início da série", "accumulated index = 100 at the series start") : t("nível publicado", "level as published"))
      : semaj?.ok ? t("como negociado (sem ajuste por desdobramentos ou proventos; brapi)", "as traded (no split or dividend adjustment; brapi)")
      : adj && !norm ? t("preço com a série ajustada por proventos sobreposta (JCP bruto)", "price with the dividend-adjusted series over it (gross JCP)")
      // Contract prices.v1: B3 closes come in today's shares (COTAHIST restated in the worker), US/crypto as traded.
      : main.raw?.metadata?.adjustment?.close === "split_adjusted" ? t("ajustado por desdobramentos", "split-adjusted") : t("não ajustado", "unadjusted");
    const base = rebased ? `${norm === "PCT" ? t("% desde o início da janela", "% from the start of the window") : t("rebaseado a 100", "rebased to 100")}${tr ? t(" · retorno total (proventos reinvestidos na data-com, JCP bruto)", " · total return (dividends reinvested on the cum date, gross JCP)") : ""}`
      : norm === "VIS" ? t("base 100 na 1ª barra visível", "100 at the first visible bar") : !isPrice ? t(field.name[0], field.name[1]) : hasCmp ? t("preço (os dois no mesmo eixo)", "price (both on the same axis)") : pxBase;
    notes.push(
      isMacro(sec) ? ((n: string) => ((sec as any).unit && !n.includes((sec as any).unit) ? `${n} (${(sec as any).unit})` : n))(t(sec.name ?? id, (sec as any).name_en ?? sec.name ?? id)) : "",
      rate ? t(`${baseName(rate.ticker ?? "")} acumulado, base 100 (comparação sempre rebaseada)`, `${baseName(rate.ticker ?? "")} accumulated, base 100 (comparison always rebased)`) : "",
      tr && rate ? t("ação em retorno total (RAW = só preço)", "stock as total return (RAW = price only)") : "",
      main.errors.length ? t("aviso: ", "warning: ") + main.errors[0] : "",
      // Contract prices.v1 metadata: proceeds missing behind ADJ / total return, or a history of mixed bases.
      (adj || tr) && main.raw?.metadata?.partial ? t("aviso: ", "warning: ") + main.raw.metadata.partial_reason : "",
      main.raw?.metadata?.adjustment?.close === "mixed" ? t("histórico misto: COTAHIST bruto + brapi em ações atuais (desdobramentos não aplicados)", "mixed history: raw COTAHIST + brapi in current shares (splits not applied)") : "");

    // ---- added series
    const asks = adds(tails);
    // The target price is read against the price: the price stays on the chart with it.
    const withPrice = field.code === "BE090" && !asks.some((a) => a.key === ".|PR005");
    if (withPrice) asks.push({ id: ".", field: "PR005", key: ".|PR005", tail: "" });
    const mainUnit = `${value.unit}|${isPrice && series ? sec.unit ?? "" : display.currency ?? ""}`;
    const extraIn = (await Promise.all(asks.map(async (a, i): Promise<ExtraIn | null> => {
      const sub = a.id === "." ? main : addSubs[i] ?? null;
      if (!sub || "error" in sub) { notes.push(sub && "error" in sub ? sub.error : `${a.id}: ?`); return null; }
      try {
        const def = await defOf(sub.id, a.field, a.id === "." ? list : null);
        const data = await fieldData(sub, def, { tenor: a.tenor, from, signal: v.signal });
        if (data.error) { notes.push(`${chartLabel(sub.id, sub.sec)} ${t(def.short[0], def.short[1])}: ${data.error}`); return null; }
        const money = data.unit === "px" || data.unit === "money";
        const conv = money && ccy ? await convertBars(v, data.bars, data.currency, ccy) : { bars: data.bars, currency: data.currency, note: "" };
        const pts = conv.bars.filter((b) => finite(b.close) && b.date <= to).map((b) => ({ date: b.date, value: b.close }));
        const vals = joinHist(ends, pts, data.shape === "flow" ? "flow" : "step");
        // What a source stopped publishing long ago does not run on as a flat line.
        const lastAt = pts[pts.length - 1]?.date ?? "";
        const gap = data.shape === "daily" ? 20 : 400;
        const stop = lastAt ? new Date(Date.parse(lastAt) + gap * 86_400_000).toISOString().slice(0, 10) : "";
        notes.push(conv.note);
        return { key: a.key, tail: a.tail, id: a.id, field: a.field, label: chartLabel(sub.id, sub.sec), sub: a.field === "PR005" && sub.series ? "" : t(def.short[0], def.short[1]), note: [data.source, data.note].filter(Boolean).join(" · "),
          vals: vals.map((x, k) => (ends[k] > stop ? null : x)), unit: `${data.unit === "px" && !PRICE_LIKE.includes(a.field) ? `px:${a.field}` : data.unit}|${a.field === "PR005" && sub.series ? sub.sec.unit ?? "" : conv.currency ?? ""}`, shape: data.shape, price: a.field === "PR005" };
      } catch (e) {
        if ((e as Error)?.name === "AbortError") throw e;
        notes.push(`${a.id}: ${(e as Error).message}`);
        return null;
      }
    }))).filter((x): x is ExtraIn => !!x);
    if (v.signal.aborted) return;

    // ---- expressions (EXPR:): both legs on the main bars, each field read once; other securities load together
    const exprIn: ExprIn[] = [];
    const exprSpecs = parseExprTails(tails);
    if (exprSpecs.length) {
      const own = (x: string) => x === "." || x === id.toUpperCase();
      const others = [...new Set(exprSpecs.flatMap((s) => [s.lhsId, s.rhsId]).filter((x) => !own(x)))];
      const subs = new Map<string, Loaded | null>(await Promise.all(others.map(async (x): Promise<[string, Loaded | null]> => {
        try { return [x, await loadSubject(x, v.signal, Math.max(10, needed))]; } catch (e) {
          if ((e as Error)?.name === "AbortError") throw e;
          notes.push(`${x}: ${(e as Error)?.message ?? e}`);
          return [x, null];
        }
      })));
      const legs = new Map<string, Promise<(number | null)[] | null>>();
      const leg = (sid: string, fld: string): Promise<(number | null)[] | null> => {
        const k = `${own(sid) ? "." : sid}|${fld}`;
        let p = legs.get(k);
        if (!p) {
          p = (async () => {
            const s = own(sid) ? main : subs.get(sid) ?? null;
            if (!s) return null;
            try {
              if (fld === "PR005") return joinHist(ends, s.bars.filter((b) => finite(b.close) && b.date <= to).map((b) => ({ date: b.date, value: b.close })), "step");
              const def = await defOf(s.id, fld, s === main ? list : null);
              const data = await fieldData(s, def, { from, signal: v.signal });
              if (data.error) { notes.push(`${chartLabel(s.id, s.sec)} ${t(def.short[0], def.short[1])}: ${data.error}`); return null; }
              return joinHist(ends, data.bars.filter((b) => finite(b.close) && b.date <= to).map((b) => ({ date: b.date, value: b.close })), data.shape === "flow" ? "flow" : "step");
            } catch (e) {
              if ((e as Error)?.name === "AbortError") throw e;
              notes.push(`${chartLabel(s.id, s.sec)} ${fld}: ${(e as Error)?.message ?? e}`);
              return null;
            }
          })();
          legs.set(k, p);
        }
        return p;
      };
      for (const s of exprSpecs) {
        const [l, r] = await Promise.all([leg(s.lhsId, s.lhsField), leg(s.rhsId, s.rhsField)]);
        const vals = l && r ? evalExprSeries(s.op, l, r) : [];
        if (!vals.some((x) => x != null)) { notes.push(t(`Fórmula ${s.id}: sem dados em comum`, `Formula ${s.id}: no data in common`)); continue; }
        exprIn.push({ spec: s, tail: tails.find((x) => parseExprTails([x])[0]?.id === s.id) ?? s.tail, label: exprLabel(s, chartLabel(id, sec)), vals, note: s.tail });
      }
      if (v.signal.aborted) return;
    }

    // ---- plot
    const legend = el("div", { class: "chart-legend" });
    const sub = [...new Set(notes.filter(Boolean))];
    if (sub.length) v.subtitle(sub.join(" · "));
    const box = el("div", { class: "chart-box" });
    const wrap = el("div", { class: "chart-wrap" }, legend, box);
    reserveSidebar(wrap);
    mountChart(v, wrap, ui);
    titleBanner(v, wrap, `${chartLabel(id, sec)} · ${t(field.short[0], field.short[1])}`);
    let shownN = bars.length;
    const fit = () => { try { chart.timeScale().setVisibleLogicalRange({ from: W0 - 0.5, to: Math.max(shownN, W0 + 1) - 1 + Math.max(0.6, (shownN - W0) * 0.004) }); } catch { /* chart gone */ } };
    const chart = makeChart(v, box, { fit });
    plotSettings(v, chart, wrap, chartLabel(id, sec));
    chart.applyOptions({ localization: { priceFormatter: (p: number) => (Math.abs(p) >= 1e6 ? big(p, defs.decimals ? Number(defs.decimals) : 1) : num(p)) } });
    const side = defs.axisSide === "left" ? "left" : "right";
    // Last-value tags stacked with a gap + crosshair time/price boxes (right axis only).
    const tags = side === "right" && defs.lastTags ? axisTags(chart, wrap, { fmtTime: (x) => date(String(x)) }) : null;
    v.onDispose(() => tags?.dispose());
    // Bars on the chart's scale: rebased (and total return) scale open/high/low by the same factor as the close.
    const b0 = val(first), c0 = anchor ? val(anchor) : 1;
    const sc = (x: number, at: number) => (norm === "100" ? (x / at) * 100 : norm === "PCT" ? (x / at - 1) * 100 : x);
    const toBar = (b: CBar): Bar => {
      const c = val(b), k = b.close ? c / b.close : 1, y = (x: number | null | undefined) => (x == null ? null : sc(x * k, b0));
      const close = sc(c, b0);
      return { time: b.date as Time, open: y(b.open) ?? close, high: y(b.high) ?? close, low: y(b.low) ?? close, close, volume: b.volume ?? undefined, rawOpen: y(b.open), rawHigh: y(b.high), rawLow: y(b.low) };
    };
    const all: Bar[] = bars.map(toBar);
    const plain = !norm && isPrice && display.currency === (sec.currency ?? null);
    const main$ = addMain(chart, kind, { priceScaleId: side, title: defs.axisSecurity === "ticker" ? id : defs.axisSecurity ? chartLabel(id, sec) : "" }, tags, tails);
    main$.applyOptions({ visible: !tails.includes("HIDE:MAIN") });
    if (!isPrice && value.unit === "money") main$.applyOptions({ priceFormat: { type: "custom", formatter: (x: number) => big(x), minMove: 0.01 } });
    const lastTag = realLastLine(main$, kind, tags);
    const hiLo = hiLoMarkers(main$, tails.includes("HILO"));
    const barTimes = bars.map((b) => Date.parse(`${b.date}T00:00:00Z`) / 1000);
    // Drawings are anchored to (date, value): a rebased chart pauses them; a field or a converted currency has its own set.
    const baseScope = ["D", ...(isPrice ? (display.currency === (sec.currency ?? null) ? [] : ["PR005", display.currency ?? ""]) : [field.code, ...(ccy ? [ccy] : [])])].join(":");
    const scope = defs.likePeriods || freq === "DAILY" ? baseScope : baseScope.replace(/^D(:[^:]*)?/, (_, fld) => "D:" + (fld?.slice(1) ?? "PX") + "." + freq);
    const layer = attachDrawings({ v, chart, series: main$, host: wrap, box, times: () => barTimes.slice(0, shownN), scope, id, enabled: !norm,
      disabledNote: t("Desenhos pausados: o gráfico está normalizado (os preços mudam com a base)", "Drawings paused: the chart is normalised (prices move with the base)"),
      lastPrice: () => (norm ? null : latest?.close ?? last.close), alerts: plain && !series && !isMacro(sec), tags, onEdit: (before) => drawingEdited(v, scope, before) });
    trackDrawings(v, scope, layer);
    const cmpColor = seriesColor(tails, "CMP", cssVar("--series-2")), cmpLook = serProps(tails, "CMP");
    const cmpSide = cmpAxis(chart, side, hasCmp && !norm && separate);
    const cmpLine = hasCmp ? chart.addSeries(LineSeries, { color: cmpColor, lineWidth: (cmpLook.w ?? 1) as 1 | 2, lineStyle: cmpLook.d ?? 0, priceScaleId: cmpSide, priceLineVisible: false,
      visible: !tails.includes("HIDE:CMP"), ...(norm ? {} : { title: chartLabel(vs!, cmpSec) }), ...(cmpSide !== side ? { lastValueVisible: true } : {}) }) : null;
    if (cmpLine && cmpSide === side) tagged(tags, cmpLine, norm ? undefined : chartLabel(vs!, cmpSec));
    // As-of join onto the main bars: dates the comparison has and the main series lacks would add slots to the shared time
    // scale and shift every logical index that drawings, the magnet and replay read as a main-bar index.
    const cmpVals = asOfJoin(ends, inCmp.map((b) => ({ time: b.date, value: sc(val(b), c0) })));
    const cmpPts = cmpVals.flatMap((x, i) => (x == null ? [] : [{ time: times[i], value: x }]));
    const extras = plotExtras(chart, tails, extraIn, { times, mainUnit, main: side, norm, base: (vals) => [...vals.slice(0, W0 + 1)].reverse().find((x) => x != null) ?? vals.find((x) => x != null) ?? null, tags });
    const adjLine = adj && !norm && isPrice ? chart.addSeries(LineSeries, { color: cssVar("--chart-accent"), lineWidth: 1, title: "ADJ", priceScaleId: side, priceLineVisible: false }) : null;
    if (adjLine) tagged(tags, adjLine, "ADJ");
    let closes = all.map((b) => ({ time: b.time, value: b.close }));
    const targets: PlotTarget[] = [];
    const studies = plotStudies(chart, tails, { intraday: false, main: main$, wrap, tags, targets: () => targets });
    v.onDispose(() => studies.dispose());
    const hasVolume = bars.some((b) => finite(b.volume) && b.volume > 0);
    const asset = opts.list?.kind ?? main.sec.market ?? "";
    const commodity = /CMDTY|COMMOD|INDEX|FUT/.test(asset) || /\.(CMD|IDX)$/.test(id);
    const extra = /OPT/.test(asset) ? defs.optionExtra : /INDEX|IDX/.test(asset) || id.endsWith(".IDX") ? defs.indexExtra : commodity ? defs.commodityExtra : defs.equityExtra;
    const content = [commodity ? defs.commodityVolume : defs.volume ? "volume" : "", extra];
    ui.volumeDefault = content.includes("volume");
    const lower = lowerPanels(chart, content, bars, notes);
    if (notes.some(Boolean)) v.subtitle([...new Set(notes.filter(Boolean))].join(" · "));
    const volume = hasVolume && showsVolume(tails, false, ui.volumeDefault) ? plotVolume(chart, wrap, tails) : null;
    v.onDispose(() => volume?.dispose());
    const averages = plotAverages(chart, tails, side, tags, !!ui.o.iv);
    const ratio = hasCmp ? comparisonPane(chart, tails, [chartLabel(id, sec), chartLabel(vs!, cmpSec)], all, cmpVals) : null;
    const exprs = plotExprs(chart, wrap, tails, exprIn, times);
    v.onDispose(() => exprs.forEach((x) => x.dispose()));
    targets.push(
      { key: "MAIN", label: chartLabel(id, sec), sub: t(field.short[0], field.short[1]), series: main$, points: () => closes, id, field: field.code, note: value.note,
        color: seriesColor(tails, "MAIN", chartTheme(tails)?.ink ?? (defs.lineColor || cssVar("--chart-line"))) },
      ...(cmpLine ? [{ key: "CMP", label: chartLabel(vs!, cmpSec), sub: t(field.short[0], field.short[1]), series: cmpLine, points: () => cmpPts.filter((p) => String(p.time) <= bars[shownN - 1].date), color: cmpColor, id: vs!, note: cmpValue?.note }] : []),
      ...extras.map((x) => x.target), ...(ratio ? [ratio.target] : []), ...exprs.map((x) => x.target));
    studies.attach();
    // Linked charts: shared crosshair marker and time range with the other charts of this panel's link group.
    const link = attachChartLink({ v, chart, box, kind: "date", times: () => barTimes.slice(0, shownN), fmt: (s) => date(new Date(s * 1000).toISOString().slice(0, 10)), key: `${range?.[0] ?? period}|${freq}`,
      window: () => ({ from: barTimes[W0], to: barTimes[shownN - 1] }) });

    // ---- legend
    const trTag = (on: boolean) => (on ? el("span", { class: "muted", title: t("Retorno total: proventos reinvestidos na data-com (bruto)", "Total return: dividends reinvested on the cum date (gross)") }, " TR") : null);
    const src = value.source || srcText(main.sources.join(" + "));
    const paintLegend = (n: number) => {
      const lb = bars[n - 1];
      const lcVal = [...cmpVals.slice(0, n)].reverse().find((x) => x != null);
      const lc = [...inCmp].reverse().find((b) => b.date <= endOf(lb));
      const chg = val(lb) / b0 - 1, cmpChg = lc && c0 ? val(lc) / c0 - 1 : 0, excess = (chg - cmpChg) * 100;
      const more = [...extras.map((x) => x.legend()), ...exprs.map((x) => x.legend()), ...averages.legend()];
      fill(legend,
        el("i", { class: "ct-sw" }), legendHeading(defs, id, chartLabel(id, sec), sec.name, [freq, range?.[0] ?? period].join(" · "), exchangeTz(id),
          hasCmp || extras.length ? `${chartLabel(id, sec)}${isPrice ? "" : ` ${t(field.short[0], field.short[1])}`}` : t(field.name[0], field.name[1])), trTag(trMain),
        el("span", { class: hasCmp || extras.length ? "" : "lg-v" }, `  ${value.unit === "money" ? big(lb.close) : num(lb.close)}${hasCmp || extras.length ? " " : ""}`), hasCmp && Number.isFinite(chg) ? signedPct(chg) : null,
        lc && lcVal != null ? el("span", {}, "   ", el("i", { class: "ct-sw cmp" }), chartLabel(vs!, cmpSec), trTag(trCmp), `  ${num(lc.close)} `, signedPct(cmpChg),
          "   ", el("span", { title: t(`${chartLabel(id, sec)} − ${chartLabel(vs!, cmpSec)} no período`, `${chartLabel(id, sec)} − ${chartLabel(vs!, cmpSec)} over the period`) },
            `${t("Excesso", "Excess")} `, el("span", { class: signClass(excess) }, `${excess > 0 ? "+" : ""}${num(excess, 2)} p.p.`))) : null,
        ...more.map((m) => el("div", {}, el("i", { class: "ct-sw", style: { background: m.color } }), `${m.name}  ${m.value == null ? "—" : Math.abs(m.value) >= 1e6 ? big(m.value) : num(m.value)}`)));
      legend.title = [Number.isFinite(chg) ? `${num(chg * 100, 2)}% ${t("no período", "over the range")}` : "", src, base, isPrice ? display.currency ?? (sec as any).unit : t(field.name[0], field.name[1]), t(...FREQS.find((f) => f[0] === freq)![2]), ...sub].filter(Boolean).join(" · ");
    };

    // ---- table, export, tools
    const columns = () => [...(ratio ? [{ name: ratio.target.label, data: () => dataMap(ratio.target.series) }] : []), ...extras.map((x) => x.columns), ...exprs.map((x) => x.column), ...averages.columns(), ...studies.columns()];
    const table = () => {
      const idx = Array.from({ length: shownN - W0 }, (_, k) => W0 + k);
      const head = isPrice && !series ? [t("data", "date"), t("abertura", "open"), t("máxima", "high"), t("mínima", "low"), t("fechamento", "close"), t("ajustado", "adj close"), "volume"] : [t("data", "date"), t(field.name[0], field.name[1])];
      const rows = idx.map((i) => (isPrice && !series ? [bars[i].date, bars[i].open, bars[i].high, bars[i].low, bars[i].close, bars[i].adj_close, bars[i].volume] : [bars[i].date, bars[i].close]));
      const cmpCol = hasCmp ? [{ name: chartLabel(vs!, cmpSec), data: () => new Map(cmpPts.map((p) => [timeKey(p.time), p.value] as [string, number])) }] : [];
      return tableOf(head, rows, idx.map((i) => times[i]), [...cmpCol, ...columns()]);
    };
    const macro = series || isMacro(sec) || ["INDEX", "FX", "CMDTY"].includes(opts.list?.kind ?? "");
    const ev = attachEvents({ v, chart, wrap, box, id, macro, bars: () => bars.slice(0, shownN).map((b, i) => ({ time: b.date as Time, day: endOf(b), high: all[i]?.high ?? null })),
      range: { from: bars[W0].date, to: endOf(last) }, dividends: main.dividends, splits: main.splits, types: () => chartDefaults().evTypes,
      series: main$, eventStyle: eventStyleOf(tails, defs.eventStyle) });
    ui.onEvents = (on) => ev.setEvents(on);
    ui.eventsRefresh = () => ev.setEvents(prefs.events);
    const tools = chartTools({ v, chart, annotationsAt: (x) => layer.valuesAt(timeNum(x)), series: main$, wrap, box, legend, points: () => closes, bar: ui.slots, link, defaults: defs, onDefaults: () => ui.openDefaults(), table, fit,
      fmtTime: (x) => date(String(x)), valueLabel: norm === "100" ? t("Índice (100)", "Index (100)") : norm === "PCT" ? "%" : undefined, eventsAt: ev.at, eventText,
      range: { from: first.date, to: endOf(last), apply: (a, b) => v.retail([...tails.filter((x) => !CHART_PERIODS.includes(x) && !RANGE.test(x)), `${a}..${b}`]) },
      onNews: series ? undefined : (on) => ev.setNews(on), plotMenu: ui.plotMenu, addLine: norm ? undefined : (price) => layer.addLine(price) });
    ui.table = tools.toggleTable;
    ui.lastPrice = () => (plain ? latest?.close ?? null : null);
    ui.addAlert = plain && !series && !isMacro(sec) ? (p) => layer.addAlert(p) : undefined;
    ui.picture = () => wrap.parentElement ?? wrap;
    ui.preview = () => [{ label: `${chartLabel(id, sec)} ${t(field.short[0], field.short[1])}`, points: closes.slice(W0).map((p) => p.value) },
      ...(cmpLine ? [{ label: chartLabel(vs!, cmpSec), points: cmpPts.slice(-(shownN - W0)).map((p) => p.value), color: cmpColor }] : []),
      ...(ratio ? [{ label: ratio.target.label, points: ratio.target.points().slice(-(shownN - W0)).map((p) => p.value), color: ratio.target.color, pane: 1 }] : [])];
    const editor = chartEditor(v, ui, chart, targets, { norm, hasVolume, scope, canNorm: first.close !== 0, clear: () => layer.clear(), wrap });
    // The price scale of a chart rebased to what is on screen.
    if (!norm) scaleComparison(main$, cmpLine, defs);
    if (norm === "VIS") chart.priceScale(side).applyOptions({ mode: 3 });
    if (isInverted(tails, defs.invertScale)) chart.priceScale(side).applyOptions({ invertScale: true });
    const band = ohlc && isBandChart(tails, defs.bandChart) ? bandEnvelope(chart, main$, wrap, () => all.slice(0, shownN), () => chartTheme(tails)?.band ?? defs.bandColor) : null;
    if (band) v.onDispose(band.dispose);
    // The chart as a slide: its picture, title, window, the user's annotations and a summary of every series.
    ui.slideInput = () => {
      const vr = chart.timeScale().getVisibleRange();
      const from = typeof vr?.from === "string" ? vr.from : bars[W0].date;
      const to = typeof vr?.to === "string" ? vr.to : endOf(bars[shownN - 1]);
      return {
        root: ui.picture?.() ?? wrap, title: chartTitleOf(v.ctx.tails) || `${chartLabel(id, sec)} — ${t(field.name[0], field.name[1])}`,
        subtitle: [`${date(from)} – ${date(to)}`, t(...FREQS.find((f) => f[0] === freq)![2]), base].filter(Boolean).join(" · "),
        badge: `${id} · GP`, source: src, annotations: layer.annotationsText(), table: summaryTable(targets, vr?.from ?? (bars[W0].date as Time), vr?.to),
      };
    };
    presentWith(v, ui);
    chartKeys(v, ui, chart, side);
    // Paint the first n bars (all of them, or up to the replay bar).
    const show = (n: number) => {
      shownN = n;
      const sh = all.slice(0, n), lastDate = bars[n - 1].date;
      lower(n);
      main$.setData(mainData(kind, sh, tails));
      hiLo(sh.slice(W0));
      cmpLine?.setData(cmpPts.filter((p) => String(p.time) <= lastDate));
      adjLine?.setData(bars.slice(0, n).flatMap((b) => (finite(b.adj_close) ? [{ time: b.date as Time, value: b.adj_close }] : [])));
      volume?.update(sh);
      averages.update(sh);
      ratio?.update(n);
      for (const x of extras) x.update(n);
      for (const x of exprs) x.update(n);
      closes = sh.map((b) => ({ time: b.time, value: b.close }));
      studies.update(sh);
      lastTag(sh[sh.length - 1]);
      band?.redraw();
      paintLegend(n);
      editor();
      layer.refresh();
      ev.refresh();
      tools.refresh();
      link.refresh();
      tags?.redraw();
    };
    show(all.length);
    if (prefs.events) ev.setEvents(true);
    if (prefs.news && !series) ev.setNews(true);
    if (tails.includes("GARCH")) loadGarchBands(v, studies.main, series ? "" : freq, bars[Math.max(0, W0 - 300)].date);
    chartModes({ v, chart, series: main$, wrap, box, ui, total: () => all.length, show, bar: (i) => all[i], fit,
      fmt: (i) => date(bars[Math.max(0, Math.min(bars.length - 1, i))].date), paperOk: plain && !series, tags });
    fit();
    link.ready();
    const status = { source: src, event: endOf(last), ingested: value.ingested ?? main.ingested, base, ...sourceBadge(src, value.ingested ?? main.ingested, 60 * 24, main.stale) };
    if (main.canExport) {
      ui.exportData = () => { const x = table(); return { name: `${id.replace(/[^\w.-]/g, "_")}_${period || from}${isPrice ? "" : `_${field.code}`}`, header: [...x.header, t("fonte", "source")], rows: x.rows.map((r, i) => [...r, value.source || bars[W0 + i].source || src]) }; };
      v.setExport(ui.exportData, { manifests: main.raw?.manifest ? [main.raw.manifest] : [] });  // C12: the main series' answer only, not the comparison
      ui.snapshot = () => void import("./tools").then((m) => m.saveSnapshot(v, { data: ui.exportData!(), status, manifests: main.raw?.manifest ? [main.raw.manifest] : [] }));
    }
    v.status(status);
  } catch (e) {
    hd?.update(null);
    if ((e as Error)?.name !== "AbortError") showError(v, e);
  }
}

/** A field whose statements the worker is still reading: asks again every few seconds and redraws when they are in. */
function reloadWhenReady(v: View, id: string, field: FieldDef, value: FieldData, from: string) {
  let left = 60;
  const stop = v.every(5000, async () => {
    try {
      const h = await loadHist(id, field.code, value.tenor, from <= "0001" ? "2010-01-01" : from, v.signal);
      if (!h.loading && !v.signal.aborted) { stop(); v.retail(v.ctx.tails); }
    } catch { /* asked again on the next turn */ }
    if (--left === 0) stop();
  });
}

/** GARCH bands (study tail GARCH): the worker's GARCH(1,1) fit over at least the 10 years the GARCH function uses (more
 *  when the chart starts earlier, so the bands cover it), fetched after the chart is drawn. Daily bars only: σ is a
 *  per-session vol. */
function loadGarchBands(v: View, studies: Studies, freq: string, firstDate: string) {
  if (freq !== "DAILY") {
    studies.setGarch({ error: t("Bandas GARCH: só no gráfico diário", "GARCH bands: daily chart only") });
    return;
  }
  const span = Math.ceil((Date.now() - Date.parse(`${firstDate}T00:00:00Z`)) / (365.25 * 86_400_000));
  const years = Math.min(30, Math.max(10, span));
  api(`/api/garch/${encodeURIComponent(v.ctx.security!)}?${qs({ years })}`, { signal: v.signal })
    .then((g: any) => {
      const p = g.params;
      studies.setGarch({ vol: new Map<string, number>(g.dates.map((d: string, i: number) => [d, g.vol[i]])),
        note: t(`GARCH ±1σ/±2σ · σ ${num(g.now, 1)}% (p${num(g.percentile, 0)}) · σ∞ ${num(p.sigma_inf, 1)}% · α+β ${num(p.persistence, 3)}`,
                `GARCH ±1σ/±2σ · σ ${num(g.now, 1)}% (p${num(g.percentile, 0)}) · σ∞ ${num(p.sigma_inf, 1)}% · α+β ${num(p.persistence, 3)}`) });
    })
    .catch((e) => {
      if (e?.name === "AbortError") return;
      studies.setGarch({ error: t(`Bandas GARCH indisponíveis: ${e?.message ?? e}`, `GARCH bands unavailable: ${e?.message ?? e}`) });
    });
}


/** Intraday chart: brapi (Brazil, paid token; Yahoo delayed without it), Tiingo IEX (US; Yahoo when Tiingo fails or with
 *  extended hours), Yahoo (other exchanges, indices, currencies, commodities) or exchange candles (crypto); refreshes every
 *  60 s. Sessions before the window are loaded too when the source allows: the averages start warmed up, 1D compares with
 *  the previous close, and scrolling back shows them. During a replay the refresh keeps the new bars but does not repaint. */
async function renderIntraday(v: View, iv: (typeof INTERVALS)[number]) {
  rebuildOnTheme(v);
  const [tail, label, apiIv, defRange] = iv;
  const tails = v.ctx.tails, id = v.ctx.security!, defs = chartDefaults(), prefs = panelPrefs(v);
  const rangeTail = tails.find((x) => x in IRANGES || /^\d+D$/.test(x)) ?? defRange;
  const days = rangeTail.endsWith("D") ? parseInt(rangeTail) : 0;
  const apiRange = IRANGES[rangeTail] ?? (days <= 5 ? "5d" : days <= 20 ? "1mo" : "3mo");
  const vs = comparisonOf(tails);
  const { norm, separate } = comparisonMode(tails, !!vs, vsDefault());
  const kind = kindOf(tails, norm !== "100" && norm !== "PCT", defs.intraStyle);
  securityHeader(v, { sec: id, own: true, terminal: true });
  const opts: BarOpts = { id, period: rangeTail, iv: tail, bar: tail, kind, ohlc: norm !== "100" && norm !== "PCT", list: null, norm: !!norm, intraday: true };
  let ui = chartBar(v, opts);
  loading(v, "brapi / Yahoo / exchange");
  listSoon(id, 3000).then((l) => { opts.list = l; });
  const crypto = /\.(CRYPTO|CR|PERP)$/i.test(id), us = /\.US$/i.test(id);
  const mas = showsMas(tails) || tails.some((x) => STUDY_TAILS.includes(x));
  // The range asked: the window, plus the sessions before it (a crypto day is 1 440 one-minute bars: only when averages need them).
  const wide: Record<string, string> = { "1d": "5d", "5d": mas && apiIv !== "1m" ? "1mo" : "5d", "1mo": mas && !["2m", "5m"].includes(apiIv) ? "3mo" : "1mo", "3mo": "3mo" };
  const asks = [...new Set([crypto && !mas ? apiRange : wide[apiRange], apiRange])];
  const ext = defs.ext && us ? "x" : "";
  const barsOf = async (sec: string): Promise<any> => {
    let err: unknown;
    for (const r of asks) {
      try { const result = await api(`/api/bars/${encodeURIComponent(sec)}?${qs({ interval: apiIv, range: r + ext })}`, { signal: v.signal, timeoutMs: 60_000 });
        const post = defs.hidePost && sec.endsWith(".US");
        if (post || label !== apiIv) return { ...result, bars: intervalBars(result.bars, label === "1h" ? 60 : parseInt(label), exchangeTz(sec), post) };
        return result;
      } catch (e) { if ((e as Error)?.name === "AbortError") throw e; err = e; }
    }
    throw err;
  };
  const dayOf = (b: any) => dayFmt.format(new Date(b.time * 1000));
  const dayFmt = new Intl.DateTimeFormat("en-CA", { timeZone: exchangeTz(id) });
  /** First bar of the window: the last 1, 3 or 5 sessions, or the last month / three months. */
  const windowStart = (bars: any[]): number => {
    if (!bars.length) return 0;
    if (tails.includes("GIPW")) return Math.max(0, bars.length - defs.sliding);
    if (defs.scrolling) return Math.max(0, bars.length - defs.dataPoints);
    const n = defs.multiSession ? days : 1;
    if (n && crypto) return Math.max(0, bars.findIndex((b: any) => b.time > bars[bars.length - 1].time - n * 86400));  // no sessions: the last n days
    if (n) {
      const sessions = [...new Set<string>(bars.map(dayOf))].slice(-n);
      return Math.max(0, bars.findIndex((b: any) => dayOf(b) === sessions[0]));
    }
    const cut = bars[bars.length - 1].time - (rangeTail === "3M" ? 92 : 31) * 86400;
    return Math.max(0, bars.findIndex((b: any) => b.time >= cut));
  };
  const ccy = currencyOf(tails);
  type Fx = Awaited<ReturnType<typeof chartFx>>;
  const notes: string[] = [];
  async function conversion(security?: string): Promise<Fx> {
    if (!ccy || !security) return;
    try {
      return await chartFx(v, (await quoteFor(security)).currency, ccy);
    } catch {
      notes.push(t(`Sem histórico de câmbio para ${security}: na moeda local.`, `No FX history for ${security}: in local currency.`));
    }
  }
  const converted = (raw: any, fx: Fx) => {
    if (!fx || !raw?.bars?.length) return raw;
    const bars = raw.bars.flatMap((b: any) => {
      const factor = fx(new Date(b.time * 1000).toISOString().slice(0, 10));
      if (!factor) return [];
      const cv = (x: number | null | undefined) => (x == null ? null : x * factor);
      return [{ ...b, close: cv(b.close), open: cv(b.open), high: cv(b.high), low: cv(b.low) }];
    });
    return { ...raw, bars };
  };
  // Added series: prices of securities; a daily field or a macro series has no intraday bars.
  const added = adds(tails), extraAsk = added.filter((a) => a.field === "PR005" && a.id !== "." && !isSeries(a.id));
  for (const a of added) if (!extraAsk.includes(a)) notes.push(t(`${a.id === "." ? "" : `${a.id} `}${a.field}: só em barras diárias`, `${a.id === "." ? "" : `${a.id} `}${a.field}: daily bars only`));
  if (parseExprTails(tails).length) notes.push(t("Fórmulas (EXPR): só em barras diárias", "Formulas (EXPR): daily bars only"));
  try {
    const soft = (e: unknown) => { if ((e as Error)?.name === "AbortError") throw e; return { bars: [], error: String((e as Error)?.message ?? e) }; };
    const [raw, rawCmp, mainFx, comparisonFx, quote, ...rawExtra] = await Promise.all([
      barsOf(id), vs ? barsOf(vs).catch(soft) : Promise.resolve(null), conversion(id), conversion(vs), quoteFor(id).catch(() => null), ...extraAsk.map((a) => barsOf(a.id).catch(soft)),
    ]);
    if (v.signal.aborted) return;
    const d = converted(raw, mainFx), dv = converted(rawCmp, comparisonFx);
    const off = /\.FX$|_X\.YF$/.test(id) ? t("Uma taxa de câmbio não se converte", "An exchange rate is not converted") : "";
    ui = chartBar(v, { ...opts, list: opts.list ?? (await listSoon(id, 0)), ccyOff: off });
    if (!d.bars.length) return plotMessage(v, ui, t("Sem barras intradiárias no período (mercado fechado?)", "No intraday bars in this window (market closed?)"), [[t("Tentar de novo", "Retry"), () => v.retail(tails)], [t("Diário", "Daily"), () => v.retail([...tails.filter((x) => !isChartBar(x) && !isChartPeriod(x)), "1Y"])]]);
    if (d.note) notes.push(bilingual(d.note));
    const zone = defs.tz === "exchange" ? exchangeTz(id) : settings.tz;
    const shift = tzShift(zone);
    const box = el("div", { class: "chart-box" });
    const legend = el("div", { class: "chart-legend" });
    const wrap = el("div", { class: "chart-wrap" }, legend, box);
    reserveSidebar(wrap);
    mountChart(v, wrap, ui);
    titleBanner(v, wrap, `${secLabel(id)} · ${label}`);
    let data: any = d, cmpData: any = dv, extraData: any[] = rawExtra;
    let W0 = windowStart(d.bars), shownN = 0;
    const fit = () => { try { chart.timeScale().setVisibleLogicalRange({ from: (tails.includes("GIPS") ? Math.min(W0, shownN - defs.scrunch) : W0) - 0.5, to: Math.max(shownN, W0 + 1) - 1 + Math.max(0.6, (shownN - W0) * 0.004) }); } catch { /* chart gone */ } };
    const chart = makeChart(v, box, { fit });
    const markers = defs.sessionLines ? sessionMarkers(v, chart, box) : null;
    plotSettings(v, chart, wrap, secLabel(id));
    chart.applyOptions({ timeScale: { timeVisible: true, secondsVisible: false } });
    const side = defs.axisSide === "left" ? "left" : "right";
    // Bar times are UTC shifted into the axis zone, so they are formatted as UTC.
    const hm = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    const tags = side === "right" && defs.lastTags ? axisTags(chart, wrap, { fmtTime: (x) => hm.format(new Date(Number(x) * 1000)) }) : null;
    v.onDispose(() => tags?.dispose());
    const main = addMain(chart, kind, { priceScaleId: side, title: defs.axisSecurity === "ticker" ? id : defs.axisSecurity ? secLabel(id) : "" }, tags, tails);
    if ((tails.includes("GIPS") || tails.includes("GIPW")) && defs.minPriceRange > 0) {
      main.applyOptions({ autoscaleInfoProvider: (original: () => import("lightweight-charts").AutoscaleInfo | null) => {
        const value = original();
        if (value?.priceRange) {
          const { minValue, maxValue } = value.priceRange;
          const extra = Math.max(0, defs.minPriceRange - (maxValue - minValue)) / 2;
          value.priceRange = { minValue: minValue - extra, maxValue: maxValue + extra };
        }
        return value;
      } });
    }
    const hiLo = hiLoMarkers(main, tails.includes("HILO"));
    main.applyOptions({ visible: !tails.includes("HIDE:MAIN") });
    const cmpColor = seriesColor(tails, "CMP", cssVar("--series-2"));
    const cmpSide = cmpAxis(chart, side, !!vs && !norm && separate);
    const cmpLine = vs ? chart.addSeries(LineSeries, { color: cmpColor, lineWidth: (serProps(tails, "CMP").w ?? 1) as 1 | 2, lineStyle: serProps(tails, "CMP").d ?? 0, priceScaleId: cmpSide, visible: !tails.includes("HIDE:CMP"),
      priceLineVisible: false, ...(norm ? {} : { title: secLabel(vs) }), ...(cmpSide !== side ? { lastValueVisible: true } : {}) }) : null;
    if (cmpLine && cmpSide === side) tagged(tags, cmpLine, norm ? undefined : secLabel(vs!));
    const colors = palette();
    const extras = extraAsk.map((a, i) => {
      const color = seriesColor(tails, a.key, colors[i % colors.length]), ax = serProps(tails, a.key).ax ?? (norm ? "R" : "L");
      const s = chart.addSeries(LineSeries, { color, lineWidth: (serProps(tails, a.key).w ?? 1) as 1 | 2, lineStyle: serProps(tails, a.key).d ?? 0, priceScaleId: ax === "L" ? (side === "left" ? "right" : "left") : side, priceLineVisible: false, visible: !tails.includes(`HIDE:${a.key}`) },
        ax === "P" ? chart.panes().length : 0);
      if (ax === "L") chart.applyOptions(side === "left" ? { rightPriceScale: { visible: true } } : { leftPriceScale: { visible: true, borderVisible: true } });
      return { a, s, color, pts: [] as ChartPoint[], error: rawExtra[i]?.error as string | undefined };
    });
    for (const x of extras) if (x.error) notes.push(`${x.a.id}: ${bilingual(x.error)}`);
    const targets: PlotTarget[] = [];
    // VWAP resets on the exchange's trading day (per bar, so DST is right), not on midnight of the display zone.
    const studies = plotStudies(chart, tails, { intraday: true, main, wrap, tags, session: (b) => dayFmt.format(new Date((Number(b.time) - shift) * 1000)), targets: () => targets });
    const lastTag = realLastLine(main, kind, tags);
    v.onDispose(() => studies.dispose());
    let all: Bar[] = [];
    const plain = !norm && !mainFx;
    const scope = defs.likePeriods ? (mainFx ? `I:PR005:${ccy}` : "I") : `I:${tail}${mainFx ? ":" + ccy : ""}`;
    const layer = attachDrawings({ v, chart, series: main, host: wrap, box, times: () => data.bars.slice(0, shownN).map((b: any) => b.time), scope, enabled: !norm,
      disabledNote: t("Desenhos pausados: o gráfico está normalizado (os preços mudam com a base)", "Drawings paused: the chart is normalised (prices move with the base)"),
      lastPrice: () => (norm ? null : data.bars[data.bars.length - 1]?.close ?? null), tags, alerts: plain, onEdit: (before) => drawingEdited(v, scope, before) });
    trackDrawings(v, scope, layer);
    const hasVolume = d.bars.some((b: any) => finite(b.volume) && b.volume > 0);
    const volume = hasVolume && showsVolume(tails, true) ? plotVolume(chart, wrap, tails, true) : null;
    if (volume) v.onDispose(volume.dispose);
    const averages = plotAverages(chart, tails, side, tags, !!ui.o.iv);
    let pts: ChartPoint[] = [], peer: ChartPoint[] = [];
    // Linked charts: shared crosshair marker and time range with the other charts of this panel's link group.
    const link = attachChartLink({ v, chart, box, kind: "ts", times: () => data.bars.slice(0, shownN).map((b: any) => b.time + shift), fmt: (s) => hm.format(new Date(s * 1000)), key: `${tail}|${rangeTail}`,
      window: () => ({ from: data.bars[W0].time + shift, to: data.bars[Math.max(0, shownN - 1)].time + shift }) });
    const isoDay = (b: any) => new Date(b.time * 1000).toISOString().slice(0, 10);
    const at = (b: any) => new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: zone, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }).format(new Date(b.time * 1000));
    const tm = (b: any) => (b.time + shift) as Time;
    const comparison = dv?.bars?.length ? comparisonPane(chart, tails, [secLabel(id), secLabel(vs!)]) : null;
    targets.push({ key: "MAIN", label: secLabel(id), sub: t("Últ preço", "Last Px"), series: main, points: () => pts, id, color: seriesColor(tails, "MAIN", chartTheme(tails)?.ink ?? (defs.lineColor || cssVar("--chart-line"))) },
      ...(cmpLine ? [{ key: "CMP", label: secLabel(vs!), sub: t("Últ preço", "Last Px"), series: cmpLine, points: () => peer, color: cmpColor, id: vs! }] : []),
      ...extras.map((x) => ({ key: x.a.key, label: secLabel(x.a.id), sub: t("Últ preço", "Last Px"), series: x.s, points: () => x.pts, color: x.color, id: x.a.id, tail: x.a.tail })),
      ...(comparison ? [comparison.target] : []));
    studies.attach();
    const table = () => {
      const idx = Array.from({ length: Math.max(0, shownN - W0) }, (_, k) => W0 + k);
      const cols = [...(vs ? [{ name: secLabel(vs), data: () => new Map(peer.map((p) => [timeKey(p.time), p.value] as [string, number])) }] : []), ...(comparison ? [{ name: comparison.target.label, data: () => dataMap(comparison.target.series) }] : []),
        ...extras.map((x) => ({ name: secLabel(x.a.id), data: () => dataMap(x.s) })), ...averages.columns(), ...studies.columns()];
      return tableOf([t("hora", "time"), t("abertura", "open"), t("máxima", "high"), t("mínima", "low"), t("fechamento", "close"), "volume"],
        idx.map((i) => { const b = data.bars[i]; return [at(b), b.open, b.high, b.low, b.close, b.volume]; }), idx.map((i) => tm(data.bars[i])), cols);
    };
    const ev = attachEvents({ v, chart, wrap, box, id, macro: /\.(IDX|CMD|FX)$|\.YF$/.test(id) && !/^[A-Z0-9-]+\.[A-Z]{1,3}\.YF$/.test(id),
      // Each session's first bar stands for its day: daily events land there.
      bars: () => data.bars.slice(0, shownN).map((b: any, i: number) => ({ time: tm(b), day: dayOf(b), high: all[i]?.high ?? null })),
      range: { from: isoDay(d.bars[0]), to: isoDay(d.bars.at(-1)) }, dividends: [], splits: [], types: () => chartDefaults().evTypes,
      series: main, eventStyle: eventStyleOf(tails, defs.eventStyle) });
    ui.onEvents = (on) => ev.setEvents(on);
    ui.eventsRefresh = () => ev.setEvents(prefs.events);
    const tools = chartTools({ v, chart, intraday: rangeTail === "1D" || !defs.multiSession ? "single" : "multi",
      annotationsAt: (x) => layer.valuesAt(Number(x) - shift), series: main, wrap, box, legend, points: () => pts, bar: ui.slots, link, defaults: defs, onDefaults: () => ui.openDefaults(), table, fit,
      range: { from: isoDay(d.bars[W0]), to: isoDay(d.bars.at(-1)), apply: (a, b) => v.retail([...tails.filter((x) => !isChartBar(x) && !isChartPeriod(x) && !RANGE.test(x)), "DAILY", `${a}..${b}`]) },
      fmtTime: (x) => hm.format(new Date(Number(x) * 1000)), valueLabel: norm === "100" ? t("Índice (100)", "Index (100)") : norm === "PCT" ? "%" : undefined, eventsAt: ev.at, eventText,
      onNews: (on) => ev.setNews(on), plotMenu: ui.plotMenu, addLine: norm ? undefined : (price) => layer.addLine(price) });
    ui.table = tools.toggleTable;
    ui.lastPrice = () => (plain ? data.bars[data.bars.length - 1]?.close ?? null : null);
    ui.addAlert = plain ? (p) => layer.addAlert(p) : undefined;
    ui.picture = () => wrap.parentElement ?? wrap;
    ui.preview = () => [{ label: secLabel(id), points: pts.slice(W0).map((p) => p.value) }, ...(cmpLine ? [{ label: secLabel(vs!), points: peer.map((p) => p.value), color: cmpColor }] : [])];
    const editor = chartEditor(v, ui, chart, targets, { norm, hasVolume, scope, canNorm: true, clear: () => layer.clear(), wrap });
    if (!norm) scaleComparison(main, cmpLine, defs);
    if (norm === "VIS") chart.priceScale(side).applyOptions({ mode: 3 });
    if (isInverted(tails, defs.invertScale)) chart.priceScale(side).applyOptions({ invertScale: true });
    const band = norm !== "PCT" && isBandChart(tails, defs.bandChart) ? bandEnvelope(chart, main, wrap, () => all.slice(0, shownN), () => chartTheme(tails)?.band ?? defs.bandColor) : null;
    if (band) v.onDispose(band.dispose);
    ui.slideInput = () => {
      const vr = chart.timeScale().getVisibleRange();
      return {
        root: ui.picture?.() ?? wrap, title: chartTitleOf(v.ctx.tails) || `${secLabel(id)} · ${label}`,
        subtitle: [`${rangeTail} · ${label}`, norm ? t("normalizado", "normalised") : vs ? t(`× ${secLabel(vs)}`, `vs ${secLabel(vs)}`) : ""].filter(Boolean).join(" · "),
        badge: `${id} · GP`, source: srcText(data.source), annotations: layer.annotationsText(), table: summaryTable(targets, vr?.from ?? tm(data.bars[W0]), vr?.to),
      };
    };
    presentWith(v, ui);
    chartKeys(v, ui, chart, side);
    const sc = (x: number, b0: number) => (norm === "100" ? (x / b0) * 100 : norm === "PCT" ? (x / b0 - 1) * 100 : x);
    /** Close before the window: the base of 1D's change. */
    const prevClose = (): number | null => {
      let start = W0;
      while (start > 0 && dayOf(data.bars[start - 1]) === dayOf(data.bars[W0])) start--;
      if (start > 0) return data.bars[start - 1].close;
      if (rangeTail !== "1D" || !plain || quote?.last == null) return null;
      return quote.date === dayOf(data.bars[W0]) ? (quote.chg == null ? null : quote.last - quote.chg) : quote.last;
    };
    let previous: IPriceLine | undefined;
    const market = !defs.movement && defs.marketLine ? chart.addSeries(LineSeries, {
      lineWidth: 1, color: cssVar("--series-3"), lineStyle: 2, priceLineVisible: false, lastValueVisible: false, priceScaleId: side,
    }) : null;
    // Paint the first n bars (all of them, or up to the replay bar); the legend reads the last bar shown.
    const show = (n: number) => {
      shownN = n;
      const raw = data.bars.slice(0, n), sh = all.slice(0, n);
      main.setData(mainData(kind, sh, tails));
      hiLo(sh.slice(W0));
      volume?.update(sh);
      averages.update(sh);
      // Comparison as of each main bar (one time scale = the main bars), rebased at its last bar at or before the first bar of
      // the window: a 24 h market's earlier bars neither start the line nor widen the legend's %.
      const t0 = data.bars[W0].time;
      const onMain = (other: any) => {
        const list = (other?.bars ?? []).filter((b: any) => b.close != null);
        const base = anchorAt<number, any>(list, t0)?.close ?? null;
        const joined = asOfJoin(raw.map((b: any) => b.time as number), list.map((b: any) => ({ time: b.time as number, value: b.close as number })));
        return { base, joined, vals: joined.map((x) => (x == null ? null : norm && norm !== "VIS" && base ? sc(x, base) : x)) };
      };
      const c = onMain(cmpData);
      peer = c.vals.flatMap((value, i) => (value == null ? [] : [{ time: tm(raw[i]), value }]));
      cmpLine?.setData(peer);
      comparison?.update(n, sh, c.vals);
      extras.forEach((x, i) => { x.pts = onMain(extraData[i]).vals.flatMap((value, k) => (value == null ? [] : [{ time: tm(raw[k]), value }])); x.s.setData(x.pts); });
      pts = sh.map((b) => ({ time: b.time, value: b.close }));
      studies.update(sh);
      lastTag(sh[sh.length - 1]);
      band?.redraw();
      editor();
      layer.refresh();
      ev.refresh();
      tools.refresh();
      link.refresh();
      tags?.redraw();
      const last = raw[raw.length - 1], first = data.bars[W0], prev = prevClose();
      if (markers) {
        const boundaries: Time[] = [];
        let day = "";
        for (const bar of raw) {
          const date = dayOf(bar);
          if (day && date !== day) boundaries.push(tm(bar));
          day = date;
        }
        markers(boundaries);
      }
      if (!defs.movement && defs.prevLine && prev != null && n > W0) {
        const price = sc(prev, first.close);
        if (previous) previous.applyOptions({ price });
        else previous = main.createPriceLine({ price, title: t("Fech. anterior", "Prev Close"), color: cssVar("--chart-axis"), lineStyle: 2, lineWidth: 1 });
      }
      if (market) market.setData(sh.map((b) => ({ time: b.time, value: b.close })));
      const base = rangeTail === "1D" ? prev ?? first.open ?? first.close : first.open ?? first.close;
      const chg = base ? last.close / base - 1 : NaN;
      const cmpLast = [...c.joined].reverse().find((x) => x != null) ?? null;
      const cmpPart = !vs ? null : cmpLast != null && c.base
        ? el("span", {}, "   ", el("i", { class: "ct-sw cmp" }), `${secLabel(vs)}  ${num(cmpLast)} `, signedPct(cmpLast / c.base - 1))
        : el("span", { class: "down" }, `   ${vs}: ${cmpData?.error ? bilingual(cmpData.error) : t("sem barras", "no bars")}`);
      fill(legend, el("i", { class: "ct-sw" }), `${legendHeading(defs, id, secLabel(id), data.security?.name, label + " · " + rangeTail, exchangeTz(id), secLabel(id) + " · " + label)}  ${num(last.close)} `, defs.movement && Number.isFinite(chg) ? el("span", { class: signClass(chg) }, `${chg > 0 ? "+" : ""}${num(last.close - base)}  ${chg > 0 ? "+" : ""}${num(chg * 100, 2)}%`) : null, cmpPart,
        ...[...extras.map((x) => ({ name: secLabel(x.a.id), color: x.color, value: x.pts.at(-1)?.value ?? null })), ...averages.legend()].map((m) => el("div", {}, el("i", { class: "ct-sw", style: { background: m.color } }), `${m.name}  ${m.value == null ? "—" : num(m.value)}`)));
      legend.title = [`${srcText(data.source)}`, ...new Set(notes.filter(Boolean)), norm ? t("normalizado", "normalised") : vs ? t("preço (mesmo eixo)", "price (same axis)") : "", `${t("última barra", "last bar")} ${at(last)}`,
        rangeTail === "1D" && prev ? `${t("variação sobre o fechamento anterior", "change from the previous close")} ${num(prev)}` : t("variação desde a abertura da janela", "change from the window's open")].filter(Boolean).join(" · ");
    };
    let modes: { replaying(): boolean; refresh(): void } | null = null;
    const paint = (nd: any, ncmp: any, nextra: any[]) => {
      const oldStart = data.bars[W0]?.time, rolled = windowStart(nd.bars);
      data = nd; cmpData = ncmp; extraData = nextra;
      W0 = rolled;
      const b0 = data.bars[W0].close;
      all = data.bars.map((b: any) => {
        const y = (x: number | null | undefined) => (x == null ? null : sc(x, b0));
        const close = sc(b.close, b0);
        return { time: tm(b), open: y(b.open) ?? close, high: y(b.high) ?? close, low: y(b.low) ?? close, close, volume: b.volume ?? undefined, rawOpen: y(b.open), rawHigh: y(b.high), rawLow: y(b.low) };
      });
      if (!modes?.replaying()) {
        show(all.length);
        if (defs.autoPan && oldStart !== undefined && data.bars[W0].time !== oldStart) fit();  // a new session began
      }
      modes?.refresh();
      v.status({ source: srcText(data.source), ingested: new Date(data.fetched_at * 1000).toISOString(), event: new Date(data.bars[data.bars.length - 1].time * 1000).toISOString(),
        base: [`${label} · ${rangeTail}`, ...new Set(notes.filter(Boolean))].join(" · "), badge: "fresh", badgeText: t("ao vivo 60 s", "live 60 s") });
    };
    if (notes.length) v.subtitle([...new Set(notes.filter(Boolean))].join(" · "));
    paint(d, dv, rawExtra);
    if (prefs.events) ev.setEvents(true);
    if (prefs.news) ev.setNews(true);
    modes = chartModes({ v, chart, series: main, wrap, box, ui, total: () => all.length, show, bar: (i) => all[i], fit,
      fmt: (i) => at(data.bars[Math.max(0, Math.min(data.bars.length - 1, i))]), paperOk: plain, tags });
    fit();
    link.ready();
    ui.exportData = () => ({ name: `${id}_${label}`, header: ["time_utc", "open", "high", "low", "close", "volume"],
      rows: data.bars.slice(W0).map((b: any) => [new Date(b.time * 1000).toISOString(), b.open, b.high, b.low, b.close, b.volume]) });
    v.setExport(ui.exportData);
    ui.snapshot = () => void import("./tools").then((m) => m.saveSnapshot(v, { data: ui.exportData!(), status: { source: srcText(data.source) }, manifests: [] }));
    // The view's signal aborts a fetch still in flight when the panel moves on, so a late answer never paints here or writes
    // this chart's status over the next function's.
    v.every(60_000, async () => {
      try {
        const [nd, nc, ...ne] = await Promise.all([barsOf(id), vs ? barsOf(vs).catch(() => null) : null, ...extraAsk.map((a) => barsOf(a.id).catch(() => null))]);
        const cd = converted(nd, mainFx);
        if (!v.signal.aborted && cd.bars?.length) paint(cd, nc ? converted(nc, comparisonFx) : cmpData, ne.map((x, i) => x ?? extraData[i]));
      } catch { /* keep last data */ }
    });
  } catch (e) {
    if ((e as Error)?.name !== "AbortError") {
      ui = chartBar(v, { ...opts });
      plotMessage(v, ui, bilingual(String((e as Error)?.message ?? e)), [[t("Tentar de novo", "Retry"), () => v.retail(tails)], [t("Gráfico diário", "Daily chart"), () => v.retail([...tails.filter((x) => !isChartBar(x) && !isChartPeriod(x)), "1Y"])]]);
      v.status({ badge: "error", badgeText: t("erro", "error") });
    }
  }
}
// ------------------------------------------------------------------ SERIES
register({
  name: "SERIES",
  title: ["Série temporal", "Time series"],
  tails: [...PERIODS, ...FREQ_TAILS, "LINE", "MTN"],
  usage: "SERIES SGS:<código> | FRED:<id> | IPEA:<código> | IMF:<indicador>.<país> | PTAX:<moeda> | ECB:<moeda> | WB: DBN: ESTAT: OECD: BIS: BLS: BEA: EIA: FISCAL: CFTC: YF: [período]",
  help: [
    "Gráfico de uma série macro, na tela do GP (campos, médias, dados relacionados, Adicionar dados, desenhos, tabela; o tamanho da barra é o da série): SGS do Banco Central (ex.: SGS:432 Selic meta, SGS:13522 IPCA 12m), FRED (exige FRED_API_KEY), Ipeadata (IPEA:PRECOS12_IPCA12), WEO do FMI (IMF:NGDP_RPCH.BRA, com projeções), fechamentos PTAX (PTAX:EUR) e referências do BCE (ECB:BRL). Também: Banco Mundial (WB:NY.GDP.MKTP.KD.ZG.BRA), DBnomics — FMI, OCDE, Eurostat, BCE e ~90 provedores (DBN:IMF.WEO_X3A_LATEST.BRA.NGDP_RPCH.PCENT_CHANGE), Eurostat (ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.EA), OCDE (OECD:CLI.USA.M.LI.IX._Z.AA.IX._Z.H), BIS — juros básicos, imóveis, hiato de crédito (BIS:WS_CBPOL.D.BR), BLS (BLS:CUUR0000SA0), BEA (BEA:NIPA.T10101.A191RL.Q, chave), EIA (EIA:WTI, EIA:NGSTORAGE; sem chave, a página pública), Tesouro dos EUA (FISCAL:DEBT, FISCAL:TGA), posições da CFTC (CFTC:102741.NET_NONCOMM = real, especuladores) e fechamentos do Yahoo Finance (YF:IDX_N225 = ^N225, YF:EURUSD_X = EURUSD=X; não oficial). Use ECON para buscar séries; SOURCES lista as fontes e chaves.",
    "Chart of a macro series, on the GP screen (fields, averages, related data, Add Data, drawings, table; the bar size is the series' own): BCB SGS (e.g. SGS:432 Selic target, SGS:13522 IPCA 12m), FRED (needs FRED_API_KEY), Ipeadata (IPEA:PRECOS12_IPCA12), IMF WEO (IMF:NGDP_RPCH.BRA, with projections), PTAX closings (PTAX:EUR) and ECB reference rates (ECB:BRL). Also: World Bank (WB:NY.GDP.MKTP.KD.ZG.BRA), DBnomics — IMF, OECD, Eurostat, ECB and ~90 providers (DBN:IMF.WEO_X3A_LATEST.BRA.NGDP_RPCH.PCENT_CHANGE), Eurostat (ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.EA), OECD (OECD:CLI.USA.M.LI.IX._Z.AA.IX._Z.H), BIS — policy rates, property prices, credit gap (BIS:WS_CBPOL.D.BR), BLS (BLS:CUUR0000SA0), BEA (BEA:NIPA.T10101.A191RL.Q, key), EIA (EIA:WTI, EIA:NGSTORAGE; without a key, its public page), US Treasury (FISCAL:DEBT, FISCAL:TGA), CFTC positioning (CFTC:102741.NET_NONCOMM = BRL, speculators) and Yahoo Finance closes (YF:IDX_N225 = ^N225, YF:EURUSD_X = EURUSD=X; unofficial). Use ECON to search for series; SOURCES lists sources and keys.",
  ],
  async render(v) {
    const id = seriesIdOf(v.ctx.tails);
    if (!id) return emptyState(v, "Informe a série, ex.: SERIES SGS:432", "Give a series id, e.g. SERIES SGS:432", ["SERIES SGS:432", "SERIES SGS:1", "SERIES EIA:NGSTORAGE"]);
    barKeys(v);
    return renderDaily(v, id);
  },
});

// ------------------------------------------------------------------ MACRO
register({
  name: "MACRO",
  title: ["Monitor macro", "Macro monitor"],
  tails: ["BR", "US"],
  usage: "MACRO BR | MACRO US",
  help: [
    "Painel de indicadores: BR via SGS/BCB (Selic, CDI, IPCA, IGP-M, PTAX, reservas, IBC-Br); US via FRED (requer chave gratuita em FRED_API_KEY). Cada bloco mostra data do evento, horário de ingestão e selo de atualização. Clique para abrir o gráfico.",
    "Indicator board: BR via BCB SGS (Selic, CDI, IPCA, IGP-M, PTAX, reserves, IBC-Br); US via FRED (free key in FRED_API_KEY). Each tile shows event date, ingestion time and a freshness badge. Click to chart.",
  ],
  async render(v) {
    const region = v.ctx.tails[0] === "US" ? "US" : "BR";
    v.tool.replaceChildren(...["BR", "US"].map((r) =>
      el("button", { class: `chip ${r === region ? "on" : ""}`, onclick: () => v.retail([r]) }, r)));
    loading(v, region === "BR" ? "BCB SGS" : "FRED");
    try {
      const d = await api(`/api/macro/${region}`, { signal: v.signal });
      const tiles = d.tiles.map((x: any) => {
        if (x.error) {
          return el("div", { class: "tile", style: { borderColor: "var(--down)" } },
            el("div", { class: "t" }, x.id), el("div", { class: "m", style: { whiteSpace: "normal" } }, x.error));
        }
        const delta = x.last && x.prev ? x.last.value - x.prev.value : null;
        const fresh = sourceBadge(x.source, x.ingested_at, 60 * 12, x.stale);
        return el("div", { class: "tile", tabindex: "0", title: `${x.id} · ${t("ingerido", "ingested")} ${x.ingested_at ?? "—"}`,
                           onclick: () => v.run(`SERIES ${x.id}`), onkeydown: (e: KeyboardEvent) => e.key === "Enter" && v.run(`SERIES ${x.id}`) },
          el("div", { class: "t" }, `${x.label} · ${x.unit}`),
          el("div", { class: "m" },
            el("span", { class: "v" }, x.last ? num(x.last.value, x.unit.includes("mi") || x.unit === "índice" ? 1 : x.unit.includes("R$") ? 4 : 2) : "—"),
            sparkline(x.spark, 70, 22)),
          el("div", { class: "m" },
            el("span", { class: signClass(delta) }, delta !== null ? `${delta >= 0 ? "+" : ""}${num(delta, 2)}` : ""),
            el("span", {}, x.last ? date(x.last.date) : ""),
            el("span", { class: `badge ${fresh.badge}`, title: x.brapi_error ?? "" },
              [x.source, fresh.badgeText].filter(Boolean).join(" ? "))));
      });
      fill(v.body, el("div", { class: "tiles" }, tiles),
        region === "BR" ? el("div", { class: "note" }, t("Expectativas: FOCUS · câmbio cruzado e PTAX: CROSS · mais séries e outros países: ECON · agenda de divulgações: CAL.",
                                                         "Expectations: FOCUS · cross rates and PTAX: CROSS · more series and other countries: ECON · release calendar: CAL.")) : null);
      v.setExport(() => ({ name: `macro_${region}`, header: ["id", "label", "unit", "date", "value", "source", "ingested_at"],
        rows: d.tiles.filter((x: any) => x.last).map((x: any) => [x.id, x.label, x.unit, x.last.date, x.last.value, x.source, x.ingested_at]) }));
      const ing = d.tiles.map((x: any) => x.ingested_at).filter(Boolean).sort()[0];
      const src = d.tiles[0]?.source ?? "";
      v.status({ source: src, ingested: ing, ...sourceBadge(src, ing, 60 * 12) });
    } catch (e) {
      showError(v, e);
    }
  },
});
