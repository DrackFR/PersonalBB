// CHART (price history), SERIES (macro time series) and MACRO (monitor tiles).
import {
  AreaSeries, BarSeries, CandlestickSeries, HistogramSeries, LineSeries, createChart,
  type IChartApi, type IPriceLine, type ISeriesApi, type SeriesType, type Time,
} from "lightweight-charts";
import { api, apiContract, qs } from "../api";
import { macroId, register, withMarket } from "../command";
import { date, num, signClass, srcText, t } from "../format";
import type { SecurityRefV1 } from "../contracts.gen";
import type { View } from "../types";
import { secLabel } from "../panels";
import { load, save, settings } from "../state";
import { el, emptyState, fill, loading, showError, sourceBadge, sparkline } from "../ui";
import { cssVar, onThemeChange } from "../design/theme";
import { MOUNTAIN, chartTools, closePopover, icon, popover, toolBtn, type BarSlots, type IconName } from "./charttools";
import { SIDEBAR_W, attachDrawings } from "./drawings";
import { STUDY_DEFS, STUDY_TAILS, addStudies, axisTags, isOverlayTail, overlayTail, studiesPopover, studyLabel, type AxisTags, type Bar, type Studies } from "./studies";
import type { MenuItem } from "../menus";
import { chartIndexAt, replayBar, type Replay } from "./chartreplay";
import { attachChartLink } from "./chartlink";
import { defaultMtfFrames, renderMtf } from "./chartmtf";
import { attachPaper, type PaperLayer } from "./paper";
import { anchorAt, asOfJoin } from "./indicators";
import { securityHeader } from "../shell/sechead";
import { quoteFromBars } from "../shell/sechead-logic";

// The indicator math lives in indicators.ts; re-exported for older callers.
export { ema, rsi, sma } from "./indicators";

export const PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "2Y", "5Y", "MAX"];
/** CHART's period chips: 1D / 5D are intraday windows, the rest daily ranges (NoFiting: one line "1D 5D 1M … MAX"). */
const CHART_PERIODS = ["1D", "5D", ...PERIODS];
// Bar size: intraday intervals (brapi Pro / crypto exchanges) and daily/weekly/monthly.
const INTERVALS: [tail: string, label: string, api: string, defRange: string][] = [
  ["1MIN", "1m", "1m", "1D"], ["2MIN", "2m", "2m", "1D"], ["5MIN", "5m", "5m", "5D"], ["15MIN", "15m", "15m", "5D"],
  ["30MIN", "30m", "30m", "1M"], ["1H", "1h", "1h", "1M"], ["90MIN", "90m", "90m", "3M"],
];
const FREQS: [tail: string, label: string][] = [["DAILY", "D"], ["WEEKLY", "W"], ["MONTHLY", "M"]];
const IRANGES: Record<string, string> = { "1D": "1d", "5D": "5d", "1M": "1mo", "3M": "3mo" };
const BAR_TAILS = [...INTERVALS.map((i) => i[0]), ...FREQS.map((f) => f[0])];

/** Seconds to add to a UTC timestamp so the chart's UTC axis reads in `tz`. */
function tzShift(tz: string, at = Date.now()): number {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(at)).map((x) => [x.type, x.value]));
  const local = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second);
  return Math.round((local - Math.floor(at / 1000) * 1000) / 1000);
}

/** Aggregate daily bars into weeks (starting Monday) or months. */
export function resample(bars: any[], freq: "WEEKLY" | "MONTHLY"): any[] {
  const key = (d: string) => {
    if (freq === "MONTHLY") return d.slice(0, 7);
    const dt = new Date(d + "T00:00:00Z");
    dt.setUTCDate(dt.getUTCDate() - ((dt.getUTCDay() + 6) % 7));
    return dt.toISOString().slice(0, 10);
  };
  const out: any[] = [];
  for (const b of bars) {
    const k = key(b.date);
    const cur = out[out.length - 1];
    if (cur && cur._k === k) {
      cur.high = Math.max(cur.high ?? b.close, b.high ?? b.close);
      cur.low = Math.min(cur.low ?? b.close, b.low ?? b.close);
      cur.close = b.close;
      cur.adj_close = b.adj_close;
      cur.volume = (cur.volume ?? 0) + (b.volume ?? 0);
    } else {
      out.push({ ...b, _k: k, date: freq === "MONTHLY" ? `${k}-01` : k });
    }
  }
  return out;
}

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
/** Legend label: "CDI Index", "BRENT Comdty", "USDBRL Curncy"; equities keep the panel's label. */
const chartLabel = (id: string, sec?: any) => (isMacro(sec) ? `${baseName(sec.ticker ?? id)} ${MACRO_KEY[sec.market]}` : secLabel(id));
/** One-click comparisons in Chart Content. */
const QUICK_VS: [id: string, pt: string, en: string, titlePt: string, titleEn: string][] = [
  ["CDI.IDX", "CDI", "CDI", "CDI acumulado (BCB SGS 12), base 100", "CDI accumulated (BCB SGS 12), base 100"],
  ["IBOV.IDX", "IBOV", "IBOV", "Ibovespa (brapi ^BVSP)", "Ibovespa (brapi ^BVSP)"],
  ["USDBRL.FX", "Dólar", "USD", "Dólar PTAX venda (BCB SGS 1)", "US dollar PTAX offer (BCB SGS 1)"],
  ["BRENT.CMD", "Brent", "Brent", "Petróleo Brent, US$/bbl (brapi BZ=F; sem token: EIA spot via FRED)", "Brent crude, US$/bbl (brapi BZ=F; no token: EIA spot via FRED)"],
];

/** "+12.34%" / "-5.00%" coloured by sign (chart legends). */
const signedPct = (r: number) => el("span", { class: signClass(r) }, `${r > 0 ? "+" : ""}${num(r * 100, 2)}%`);

/** Frame colours of every chart from the design tokens (plot on --chart-bg, fine solid --chart-grid, axis text
 *  --chart-axis, crosshair labels in the focus colour). Applied at creation and again on every theme change. */
function frameOptions() {
  const grid = cssVar("--chart-grid"), border = cssVar("--border"), focus = cssVar("--focus");
  return {
    layout: { background: { color: cssVar("--chart-bg") }, textColor: cssVar("--chart-axis"), fontFamily: cssVar("--stack-num") },
    grid: { vertLines: { color: grid, style: 0 }, horzLines: { color: grid, style: 0 } },
    rightPriceScale: { borderColor: border },
    leftPriceScale: { borderColor: border },
    timeScale: { borderColor: border },
    crosshair: { vertLine: { color: cssVar("--chart-axis"), labelBackgroundColor: focus }, horzLine: { color: cssVar("--chart-axis"), labelBackgroundColor: focus } },
  };
}

/** Keeps the volume bars above the TradingView attribution logo (bottom-left of the pane, required by the license):
 *  reserves a ~40 px band at the bottom whatever the panel's height, the volume sits on it and the price scale above. */
function logoBand(v: View, box: HTMLElement, chart: IChartApi, vol: ISeriesApi<"Histogram">) {
  const apply = () => {
    const h = box.clientHeight || 300;
    const band = Math.min(0.3, Math.max(0.06, 42 / h));
    vol.priceScale().applyOptions({ scaleMargins: { top: 1 - band - 0.14, bottom: band } });
    chart.priceScale("right").applyOptions({ scaleMargins: { top: 0.12, bottom: band + 0.16 } });
  };
  apply();
  const ro = new ResizeObserver(apply);
  ro.observe(box);
  v.onDispose(() => ro.disconnect());
}

export function makeChart(v: View, box: HTMLElement): IChartApi {
  const f = frameOptions();
  const chart = createChart(box, {
    autoSize: true,
    layout: { ...f.layout, attributionLogo: true },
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
    if (w > 0 && Math.abs(w - lastW) > 4) chart.timeScale().fitContent();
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

/** Custom date range tail from the chart's date pickers: "2023-09-06..2024-09-05". */
const RANGE = /^(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})$/;

/** Period chips for SERIES (CHART builds its own toolbar line in chartBar). */
function periodChips(v: View, current: string, extra: HTMLElement[] = []) {
  v.tool.replaceChildren(
    ...PERIODS.map((p) => el("button", { class: `chip ${p === current ? "on" : ""}`,
      onclick: () => v.retail([...v.ctx.tails.filter((x) => !PERIODS.includes(x) && !RANGE.test(x)), p]) }, p)),
    ...extra);
}

// ------------------------------------------------------------------ chart types
type Kind = "LINE" | "MTN" | "CANDLE" | "BARS" | "HA";
/** Chart type dropdown: tail, label, needs open/high/low. LINE is the default and has no tail. */
const KINDS: [kind: Kind, pt: string, en: string, ohlc: boolean][] = [
  ["LINE", "Linha", "Line", false], ["MTN", "Montanha", "Mountain", false], ["CANDLE", "Candles", "Candles", true],
  ["BARS", "Barras OHLC", "OHLC bars", true], ["HA", "Heikin-Ashi", "Heikin-Ashi", true],
];
const STYLES: string[] = KINDS.map((k) => k[0]);
/** The chart type in the tails; one that needs OHLC falls back to the line when the data has none (or is rebased). */
function kindOf(tails: string[], ohlcOk: boolean): Kind {
  const k = (["HA", "BARS", "CANDLE", "MTN"] as Kind[]).find((x) => tails.includes(x)) ?? "LINE";
  return !ohlcOk && KINDS.find((x) => x[0] === k)![3] ? "LINE" : k;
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
function addMain(chart: IChartApi, kind: Kind, extra: { title?: string } = {}, tags: AxisTags | null = null): ISeriesApi<SeriesType> {
  const up = cssVar("--chart-candle-up"), dn = cssVar("--chart-candle-down");
  const ha = kind === "HA" ? { lastValueVisible: false, priceLineVisible: false } : {};
  const tag = { lastValueVisible: true, priceLineVisible: true, priceLineStyle: 2, priceLineWidth: 1, ...extra, ...ha } as const;
  const s = kind === "CANDLE" || kind === "HA"
    ? chart.addSeries(CandlestickSeries, { upColor: up, downColor: dn, borderVisible: false, wickUpColor: up, wickDownColor: dn, ...tag })
    : kind === "BARS" ? chart.addSeries(BarSeries, { upColor: up, downColor: dn, thinBars: true, ...tag })
    : kind === "MTN" ? chart.addSeries(AreaSeries, { lineColor: cssVar("--chart-line"), lineWidth: 1, ...MOUNTAIN, ...tag })
    : chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 1, ...tag });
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

/** Bars of history before the shown window that the studies are warmed up on (MA200; Ichimoku 52 + 26). */
const WARM_BARS = 300;

/** Points for the main series of `kind`. */
function mainData(kind: Kind, bs: Bar[]): any[] {
  const ohlc = ({ time, open, high, low, close }: Bar) => ({ time, open, high, low, close });
  if (kind === "HA") return heikinAshi(bs).map(ohlc);
  if (kind === "CANDLE" || kind === "BARS") return bs.map(ohlc);
  return bs.map((b) => ({ time: b.time, value: b.close }));
}

// ------------------------------------------------------------------ toolbar (one line, NoFiting 14)
interface BarUi {
  /** Where chartTools puts Events, the compare field + Chart Content, the right-hand icons and the bottom-row extras. */
  slots: BarSlots;
  replay: HTMLButtonElement; paper: HTMLButtonElement;
  /** The bottom row (periods, then chartTools' table / clock / scale); null in MTF mode. */
  foot: HTMLElement | null;
}

const KIND_ICON: Record<Kind, IconName> = { LINE: "line", MTN: "mountain", CANDLE: "candle", BARS: "bars", HA: "ha" };

/** Layout of the user's chart reference (images 17 / 18). Top toolbar: bar size ▾ | type icon ▾ | Indicadores (n) |
 *  Eventos | compare field + Conteúdo | … | Replay MTF Paper | calendar, Track, Zoom, drawing bar, cog (the last two
 *  groups filled by chartTools). Bottom row: 1D 5D 1M 3M 6M YTD 1Y 2Y 5Y Tudo, then table, clock, %, log, auto.
 *  `iv` is the intraday interval tail (also when 1D/5D implied it), `bar` the dropdown value. */
function chartBar(v: View, o: { period: string; iv?: string; bar: string; kind?: Kind; ohlc?: boolean; mtf?: boolean }): BarUi {
  const tails = v.ctx.tails;
  const sep = () => el("span", { class: "ct-sep" });
  const setPeriod = (p: string) => {
    let next = tails.filter((x) => !CHART_PERIODS.includes(x) && !RANGE.test(x));
    if (o.iv && p in IRANGES) next = [...next.filter((x) => !BAR_TAILS.includes(x)), o.iv];   // stay intraday, same interval
    else if (o.iv || p === "1D" || p === "5D") next = next.filter((x) => !BAR_TAILS.includes(x)); // daily range / implied intraday
    v.retail([...next, p]);
  };
  const setKind = (k: Kind) => v.retail([...tails.filter((x) => !STYLES.includes(x)), ...(k === "LINE" ? [] : [k])]);
  const slots: BarSlots = { events: el("span", { class: "ct-slot" }), cmp: el("span", { class: "ct-cmp" }), right: el("span", { class: "ct-right" }), foot: null };
  const replay = toolBtn({ icon: "replay", label: "Replay", title: t("Replay: toca as barras históricas em sequência a partir de um ponto escolhido",
                                                                     "Replay: plays the historical bars in sequence from a chosen point") });
  const paper = toolBtn({ icon: "paper", label: "Paper", title: t("Paper trading: ordens simuladas sobre o preço (atrasado), sem corretora",
                                                                 "Paper trading: simulated orders on the (delayed) price, no broker") });
  replay.disabled = paper.disabled = true;  // enabled by chartModes once the bars are in
  const mtf = toolBtn({ icon: "mtf", label: "MTF", on: !!o.mtf, title: o.iv ? t("Múltiplos tempos gráficos: 5 min | 1 h | diário", "Multiple timeframes: 5 min | 1 h | daily")
                                                                          : t("Múltiplos tempos gráficos: diário | semanal | mensal", "Multiple timeframes: daily | weekly | monthly") });
  mtf.addEventListener("click", () => v.retail(o.mtf ? tails.filter((x) => x !== "MTF") : [...tails, "MTF"]));
  // Keys of the toolbar's overflow (charttools fitToolbar) and their names in the ⋯ menu.
  for (const [b, k] of [[replay, "replay"], [mtf, "mtf"], [paper, "paper"]] as const) Object.assign(b.dataset, { k, label: b.textContent?.trim() ?? k });
  if (o.mtf) {
    v.tool.replaceChildren(...barChips(v, o.bar), sep(), mtf);
    return { slots, replay, paper, foot: null };
  }
  // Chart type: the current type's icon; the popover lists the five (OHLC types greyed when the series has no range).
  const kindNow = o.kind ?? "LINE";
  const typeTitle = o.ohlc === false ? t("Tipo de gráfico (série sem abertura/máxima/mínima, ou rebaseada: só linha e montanha)",
                                         "Chart type (no open/high/low, or rebased: line and mountain only)")
    : t("Tipo de gráfico", "Chart type");
  const type = el("button", { class: "ct-icon ct-type", title: typeTitle, "aria-label": typeTitle }, icon(KIND_ICON[kindNow]), icon("chev"));
  const typeBody = el("div", { class: "ct-pop-body ct-menu" },
    ...KINDS.map(([k, pt, en, needs]) => el("button", { class: `ct-mi ${k === kindNow ? "on" : ""}`, disabled: needs && o.ohlc === false,
                                                        onclick: () => { closePopover(); setKind(k); } },
      icon(KIND_ICON[k]), el("span", {}, t(pt, en)))));
  type.addEventListener("click", () => popover(type, typeBody));
  const on = tails.filter((x) => STUDY_TAILS.includes(x));
  const studyTails = tails.filter((x) => STUDY_TAILS.includes(x) || isOverlayTail(x));
  const ind = toolBtn({ icon: "studies", label: on.length ? `${t("Indicadores", "Indicators")} (${on.length})` : t("Indicadores", "Indicators"), on: on.length > 0,
                        title: t("Indicadores: médias, Bollinger, VWAP, Ichimoku, perfil de volume, IFR, MACD…", "Indicators: moving averages, Bollinger, VWAP, Ichimoku, volume profile, RSI, MACD…") });
  if (on.length) ind.dataset.n = String(on.length);   // the count stays visible when a narrow toolbar drops the label (charts2.css)
  // The popover keeps its own checkbox state; whatever list it hands back, only study tails are taken from it.
  const applyStudies = (next: string[]) => {
    closePopover();
    const keep = v.ctx.tails.filter((x) => !STUDY_TAILS.includes(x) && !isOverlayTail(x));
    const ks = STUDY_TAILS.filter((k) => next.includes(k));
    v.retail([...keep, ...ks, ...ks.filter((k) => next.includes(overlayTail(k)) && STUDY_DEFS[k].group === "osc").map(overlayTail)]);
  };
  const studiesBody = studiesPopover(studyTails, applyStudies);
  ind.addEventListener("click", () => popover(ind, studiesBody));
  // Right group, icon only: Replay, MTF, Paper here; calendar, Track, Zoom, drawing bar and cog from chartTools.
  slots.right.append(replay, mtf, paper);
  v.tool.replaceChildren(...barChips(v, o.bar), type, ind, slots.events, sep(), slots.cmp, el("span", { class: "ct-spacer" }), slots.right);
  // Bottom row: the periods (MAX reads "Tudo" / "All", as in the reference); chartTools appends the rest.
  const foot = el("div", { class: "ct-foot" },
    ...CHART_PERIODS.map((p) => el("button", { class: `ct-per ${p === o.period ? "on" : ""}`, "data-p": p, title: p, onclick: () => setPeriod(p) },
      p === "MAX" ? t("Tudo", "All") : p)));
  slots.foot = foot;
  // Right-click on the tab or the header: periods, chart type, every study (oscillators: also "over the price") and the
  // modes, without opening the toolbar's popovers.
  v.tabMenu?.(() => [
    ...CHART_PERIODS.map((p, i) => ({ label: p, checked: p === o.period, ...(i ? {} : { head: t("PERÍODO", "PERIOD") }), run: () => setPeriod(p) })),
    ...KINDS.map(([k, pt, en, needs], i) => ({ label: t(pt, en), checked: kindNow === k, disabled: needs && o.ohlc === false,
      ...(i ? {} : { head: t("TIPO", "TYPE"), sep: true }),
      run: () => setKind(k) })),
    ...Object.values(STUDY_DEFS).flatMap((d, i): MenuItem[] => {
      const isOn = studyTails.includes(d.tail), isOv = studyTails.includes(overlayTail(d.tail));
      return [
        { label: `${studyLabel(d)} — ${t(d.pt, d.en)}`, checked: isOn, ...(i ? {} : { head: t("INDICADORES", "STUDIES"), sep: true }),
          run: () => applyStudies(isOn ? studyTails.filter((x) => x !== d.tail && x !== overlayTail(d.tail)) : [...studyTails, d.tail]) },
        ...(d.group === "osc" && isOn ? [{ label: t(`   ${studyLabel(d)} sobre o preço`, `   ${studyLabel(d)} over the price`), checked: isOv,
          run: () => applyStudies(isOv ? studyTails.filter((x) => x !== overlayTail(d.tail)) : [...studyTails, overlayTail(d.tail)]) }] : []),
      ];
    }),
    ...[replay, mtf, paper].map((b, i) => ({ label: (b.textContent ?? "").trim(), disabled: (b as HTMLButtonElement).disabled,
      ...(i ? {} : { head: t("MODOS", "MODES"), sep: true }), run: () => b.click() })),
  ]);
  return { slots, replay, paper, foot };
}

/** Bar size as a short label button (the reference's "D": D / W / M, 1m … 90m) with the full names in its menu:
 *  intraday intervals, then daily / weekly / monthly. */
function barChips(v: View, current: string): HTMLElement[] {
  const set = (tail: string) => v.retail([...v.ctx.tails.filter((x) => !BAR_TAILS.includes(x) && !CHART_PERIODS.includes(x) && !RANGE.test(x)), tail]);
  const names: Record<string, [string, string]> = { DAILY: ["Diário", "Daily"], WEEKLY: ["Semanal", "Weekly"], MONTHLY: ["Mensal", "Monthly"] };
  const opts: [tail: string, short: string, full: string][] = [
    ...INTERVALS.map(([tail, label]) => [tail, label, label.replace(/m$/, " min").replace(/h$/, " h")] as [string, string, string]),
    ...FREQS.map(([tail]) => [tail, t(...names[tail]).charAt(0), t(...names[tail])] as [string, string, string]),  // D / S|W / M
  ];
  const cur = opts.find((x) => x[0] === current) ?? opts[opts.length - 3];
  const title = `${t("Tamanho da barra", "Bar size")}: ${cur[2]}`;
  const b = el("button", { class: "ct-icon ct-bs", title, "aria-label": title }, cur[1]);
  const body = el("div", { class: "ct-pop-body ct-menu" },
    ...opts.map(([tail, short, full]) => el("button", { class: `ct-mi ${tail === cur[0] ? "on" : ""}`, onclick: () => { closePopover(); set(tail); } },
      el("span", { class: "ct-mi-k" }, short), el("span", {}, full))));
  b.addEventListener("click", () => popover(b, body));
  return [b];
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
    chart.timeScale().fitContent();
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

/** CHART's body: the plot host (legend box, chart, drawing bar, replay bar) above the bottom period row. */
function mountChart(v: View, wrap: HTMLElement, ui: BarUi) {
  wrap.classList.add("ct-main");
  v.body.replaceChildren(el("div", { class: "ct-shell" }, wrap, ui.foot));
}

/** Series colours are read from the tokens when a chart is built: a theme (or palette) switch rebuilds the view. */
export function rebuildOnTheme(v: View) {
  v.onDispose(onThemeChange(() => v.retail(v.ctx.tails)));
}

// ------------------------------------------------------------------ CHART
register({
  name: "CHART",
  title: ["Gráfico de preços", "Price chart"],
  needsSecurity: true,
  tails: [...CHART_PERIODS, "ADJ", "RAW", ...STYLES, "VS", "PX", "B100", ...STUDY_TAILS, "MTF", ...BAR_TAILS],
  aliases: ["GP", "G", "GIP"],
  usage: "<TICKER> CHART [1MIN|2MIN|5MIN|15MIN|30MIN|1H|90MIN|DAILY|WEEKLY|MONTHLY] [período] [LINE|MTN|CANDLE|BARS|HA] [ADJ|RAW] [MA|EMA|BB|VWAP|ICHI|VAP|GARCH|KC|DC|SUPERT|PSAR|KAMA|PIVOT|FIBPIV|RSI|MACD|STOCH|ADX|ATR|OBV|CCI|WILLR|MFI|CMF|AD|CHO|AROON|AROONOSC|VTX|TRIX|KST|STOCHRSI|ROC|PPO] [MTF] [VS <TICKER>|CDI|IBOV|USDBRL|BRENT [PX|B100]]",
  help: [
    "Gráfico de preço + volume numa linha de ferramentas: períodos (1D e 5D são intradiários), intervalo da barra, calendário (datas de/até), tipo (linha, montanha, candles, barras OHLC, Heikin-Ashi), Indicadores (médias, EMA, Bollinger, VWAP, Ichimoku, perfil de volume, IFR, MACD, estocástico, ADX, ATR, OBV; Keltner, Donchian, Supertrend, SAR parabólico, KAMA, pivôs clássicos e de Fibonacci, CCI, Williams %R, MFI, CMF, A/D, Chaikin, Aroon, Vortex, TRIX, KST, StochRSI, ROC, PPO; os osciladores ficam num painel abaixo ou, com 'sobre o preço', sobrepostos ao gráfico numa escala própria — cauda OV:MACD etc.), Replay (toca as barras em sequência a partir de um ponto clicado), MTF (o mesmo ativo em 3 tempos gráficos) e Paper (ordens simuladas sobre o preço atrasado, sem corretora). À esquerda, a barra de desenho (linhas, Fibonacci, texto, alerta de preço que vira regra no SALT). O último preço e cada indicador aparecem como etiqueta no eixo. À direita: Conteúdo (ADJ e comparação), Track (cruz e leitura), News (fatos relevantes no preço; clique abre o documento) e Zoom (arraste um período; duplo clique volta). VS <TICKER> sobrepõe outro ativo em linha pontilhada: 'Base 100' (B100) rebaseia ambos a 100; 'Preço' (PX) mostra o preço real dos dois no mesmo eixo. A última escolha vira o padrão. Fontes: COTAHIST importado manualmente (IMPORT) tem prioridade; brapi completa os últimos ~3 meses. ADJ sobrepõe a série ajustada por proventos calculada internamente (fator 1 − D/P na data-com). A base é impressa no gráfico. Também gráfico de índices, commodities e câmbio (CDI, IPCA, IBOV, BRENT, WTI, USDBRL; ex.: BRENT CMDTY CHART). VS CDI/SELIC/IPCA fica sempre em base 100, com a ação em retorno total (proventos reinvestidos; RAW = só preço) e o excesso em p.p. na legenda.",
    "Price + volume chart with one toolbar line: periods (1D and 5D are intraday), bar interval, calendar (from/to dates), type (line, mountain, candles, OHLC bars, Heikin-Ashi), Indicators (moving averages, EMA, Bollinger, VWAP, Ichimoku, volume profile, RSI, MACD, stochastic, ADX, ATR, OBV; Keltner, Donchian, Supertrend, parabolic SAR, KAMA, classic and Fibonacci pivots, CCI, Williams %R, MFI, CMF, A/D, Chaikin, Aroon, Vortex, TRIX, KST, StochRSI, ROC, PPO; oscillators sit in a pane below or, with 'over price', over the chart on a scale of their own — tail OV:MACD etc.), Replay (plays the bars in sequence from a clicked point), MTF (the same security on 3 timeframes) and Paper (simulated orders on the delayed price, no broker). On the left, the drawing bar (lines, Fibonacci, text, a price alert that becomes a SALT rule). The last price and every study show as a tag on the axis. On the right: Chart Content (ADJ and comparison), Track (crosshair and readout), News (material facts on the price; click opens the document) and Zoom (drag a period; double-click resets). VS <TICKER> overlays another security as a dotted line: 'Base 100' (B100) rebases both to 100; 'Price' (PX) shows both real prices on the same axis. Your last choice becomes the default. Manually imported COTAHIST (IMPORT) takes priority; brapi fills the last ~3 months. ADJ overlays the in-house dividend-adjusted series (factor 1 − D/P on the cum date). The base is printed on the chart. Also charts indexes, commodities and FX (CDI, IPCA, IBOV, BRENT, WTI, USDBRL; e.g. BRENT CMDTY CHART). VS CDI/SELIC/IPCA is always base 100, with the stock as total return (dividends reinvested; RAW = price only) and the excess in pp in the legend.",
  ],
  async render(v) {
    rebuildOnTheme(v);
    const tails = v.ctx.tails;
    const freqTail = tails.find((x) => FREQS.some((f) => f[0] === x));
    // An interval tail, or 1D / 5D without a daily/weekly/monthly tail (the period chips): intraday.
    const iv = INTERVALS.find((i) => tails.includes(i[0]))
      ?? (!freqTail && tails.includes("1D") ? INTERVALS[0] : !freqTail && tails.includes("5D") ? INTERVALS[2] : undefined);
    // The shared security header above the toolbar. The daily chart feeds it from the bars it loads (no second request);
    // MTF and intraday load other series, so there the header asks the shared quote cache.
    const hd = securityHeader(v, { sec: v.ctx.security ?? "", own: !!(tails.includes("MTF") || iv) });
    if (tails.includes("MTF")) {
      chartBar(v, { period: "", iv: iv?.[0], bar: iv?.[0] ?? freqTail ?? "DAILY", mtf: true });
      return renderMtf(v, defaultMtfFrames(iv ? [iv[0]] : []));
    }
    if (iv) return renderIntraday(v, iv);
    const freq = (freqTail === "WEEKLY" || freqTail === "MONTHLY" ? freqTail : "DAILY") as "DAILY" | "WEEKLY" | "MONTHLY";
    const range = tails.map((x) => RANGE.exec(x)).find(Boolean);
    const period = range ? "" : tails.find((x) => CHART_PERIODS.includes(x)) ?? (freq === "MONTHLY" ? "MAX" : freq === "WEEKLY" ? "5Y" : "1Y");
    const adj = tails.includes("ADJ");
    const vsAt = tails.indexOf("VS");
    const vs = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    // The bar is drawn once more below, when OHLC availability and the rebasing are known (type dropdown limits).
    let ui = chartBar(v, { period, bar: freq, kind: kindOf(tails, true) });
    loading(v, macroId(v.ctx.security ?? "") ? "BCB SGS / brapi / FRED" : "brapi / COTAHIST");
    try {
      const [d, dv] = await Promise.all([
        apiContract("prices.v1", `/api/prices/${v.ctx.security}`, { signal: v.signal }),
        vs ? apiContract("prices.v1", `/api/prices/${vs}`, { signal: v.signal }).catch(() => null) : Promise.resolve(null),
      ]);
      const sec: Partial<SecurityRefV1> = d.security ?? {}, cmpSec: Partial<SecurityRefV1> = dv?.security ?? {};
      const hq = quoteFromBars(d.bars);
      hd.update(hq ? { ...hq, currency: sec.currency ?? null, source: srcText(d.sources.join(" + ")), ingested: d.ingested_at ?? null,
                       stale: !!(d.metadata?.stale ?? (d.errors ?? []).length > 0) } : null);
      const macro = isMacro(sec);
      const from = range ? range[1] : cutoff(period);
      const to = range ? range[2] : "9999";
      const daily = d.bars.filter((b: any) => b.date >= from && b.date <= to && b.close != null);
      const bars = freq === "DAILY" ? daily : resample(daily, freq);
      // History before the window, same bar size, for the studies' warm-up (never drawn).
      const before = d.bars.filter((b: any) => b.date < from && b.close != null);
      const warmRaw = (freq === "DAILY" ? before : resample(before, freq)).slice(-WARM_BARS);
      // The latest close of the whole series (not of a past custom range): alerts are "above"/"below" today's price.
      const latest = [...d.bars].reverse().find((b: any) => b.close != null);
      if (!bars.length) {
        if (macro) return emptyState(v, `Sem dados para ${v.ctx.security} no período`, `No data for ${v.ctx.security} in this period`);
        return emptyState(v, `Sem preços para ${v.ctx.security} — importe um COTAHIST (B3, download manual)`,
          `No prices for ${v.ctx.security} — import a COTAHIST file (B3, manual download)`, ["IMPORT"]);
      }
      const last = bars[bars.length - 1], first = bars[0];
      // Comparison: points from the main series' first date; its base is the last point on/before that date (IPCA is
      // monthly, dated at month end, so its anchor is the previous month end).
      const inCmp = dv ? dv.bars.filter((b: any) => b.close != null && (range ? b.date <= to : true)) : [];
      const cmp = inCmp.filter((b: any) => b.date >= first.date);
      const anchor = [...inCmp].reverse().find((b: any) => b.date <= first.date) ?? cmp[0];
      const hasCmp = cmp.length > 0;
      // An accumulated rate (CDI, Selic, IPCA) is an index with an arbitrary base: only the rebased view means anything.
      const rate = hasCmp ? (cmpSec.base100 ? cmpSec : sec.base100 ? sec : null) : null;
      const norm = hasCmp && (!!rate || vsMode(tails) === "B100");
      // Total return in a Base 100 comparison: ADJ, or by default against CDI/Selic/IPCA (RAW = price only). adj_close is
      // the close back-adjusted by (1 − D/P) at each cum date (dividends + gross JCP reinvested), so its ratio is a total return.
      const tr = norm && (adj || (!!rate && !tails.includes("RAW")));
      const val = (b: any) => (tr ? b.adj_close ?? b.close : b.close);
      const hasDivs = (bs: any[]) => bs.some((b) => b.adj_close != null && Math.abs(b.adj_close / b.close - 1) > 1e-9);
      const trMain = tr && hasDivs(bars), trCmp = tr && hasDivs(cmp);
      const ohlc = bars.some((b: any) => b.high != null && b.low != null && b.high !== b.low);
      const kind = kindOf(tails, ohlc && !norm);
      ui = chartBar(v, { period, bar: freq, kind, ohlc: ohlc && !norm });
      const base = norm ? t("base: rebaseado a 100", "base: rebased to 100") + (tr ? t(" · retorno total (proventos reinvestidos na data-com, JCP bruto)",
                                                                                          " · total return (dividends reinvested on the cum date, gross JCP)") : "")
        : hasCmp ? t("base: preço (os dois no mesmo eixo)", "base: price (both on the same axis)")
        : macro ? (sec.base100 ? t("base: índice acumulado = 100 no início da série", "base: accumulated index = 100 at the series start") : t("base: nível publicado", "base: level as published"))
        : adj ? t("base: ajustado por proventos (JCP bruto)", "base: dividend-adjusted (gross JCP)")
        // Contract prices.v1: B3 closes come in today's shares (COTAHIST restated in the worker), US/crypto as traded.
        : d.metadata?.adjustment?.close === "split_adjusted" ? t("base: ajustado por desdobramentos", "base: split-adjusted")
        : t("base: não ajustado", "base: unadjusted");
      const trTag = (on: boolean) => (on ? el("span", { class: "muted", title: t("Retorno total: proventos reinvestidos na data-com (bruto)", "Total return: dividends reinvested on the cum date (gross)") }, " TR") : null);
      // Legend of the first n bars (all of them, or up to the replay bar: no peeking at what comes next).
      const legend = el("div", { class: "chart-legend" });
      const paintLegend = (n: number) => {
        const lb = bars[n - 1];
        const cs = cmp.filter((b: any) => b.date <= lb.date);
        const lc = cs[cs.length - 1];
        const chg = val(lb) / val(first) - 1;
        const cmpChg = lc ? val(lc) / val(anchor) - 1 : 0;
        const excess = (chg - cmpChg) * 100;
        fill(legend,
          el("i", { class: "ct-sw" }),
          chartLabel(v.ctx.security!, sec), trTag(trMain), `  ${num(lb.close)} `, signedPct(chg),
          lc ? el("span", {}, "   ", el("i", { class: "ct-sw cmp" }),
            chartLabel(vs!, cmpSec), trTag(trCmp), `  ${num(lc.close)} `, signedPct(cmpChg),
            "   ", el("span", { title: t(`${chartLabel(v.ctx.security!, sec)} − ${chartLabel(vs!, cmpSec)} no período`, `${chartLabel(v.ctx.security!, sec)} − ${chartLabel(vs!, cmpSec)} over the period`) },
              `${t("Excesso", "Excess")} `, el("span", { class: signClass(excess) }, `${excess > 0 ? "+" : ""}${num(excess, 2)} p.p.`))) : null,
          null);
        // Source · base · currency · bar size: the legend's tooltip (the panel footer shows source and base too).
        legend.title = `${srcText(d.sources.join(" + "))} · ${base} · ${macro ? sec.unit ?? sec.currency : sec.currency ?? "BRL"} · ${FREQS.find((f) => f[0] === freq)![1]}`;
      };
      const sub = [
        macro ? ((n: string) => (sec.unit && !n.includes(sec.unit) ? `${n} (${sec.unit})` : n))(t(sec.name ?? v.ctx.security ?? "", sec.name_en ?? sec.name ?? v.ctx.security ?? "")) : "",
        rate ? t(`${baseName(rate.ticker ?? "")} acumulado, base 100 (comparação sempre rebaseada)`, `${baseName(rate.ticker ?? "")} accumulated, base 100 (comparison always rebased)`) : "",
        tr && rate ? t("ação em retorno total (RAW = só preço)", "stock as total return (RAW = price only)") : "",
        vs && !hasCmp ? t(`sem dados para ${vs}`, `no data for ${vs}`) : "",
        d.errors?.length ? t("aviso: ", "warning: ") + d.errors[0] : "",
        // Contract prices.v1 metadata: proceeds missing behind ADJ / total return, or a history of mixed bases.
        (adj || tr) && d.metadata?.partial ? t("aviso: ", "warning: ") + d.metadata.partial_reason : "",
        d.metadata?.adjustment?.close === "mixed" ? t("histórico misto: COTAHIST bruto + brapi em ações atuais (desdobramentos não aplicados)",
                                                      "mixed history: raw COTAHIST + brapi in current shares (splits not applied)") : "",
      ].filter(Boolean);
      if (sub.length) v.subtitle(sub.join(" · "));
      const box = el("div", { class: "chart-box" });
      const wrap = el("div", { class: "chart-wrap" }, legend, box);
      reserveSidebar(wrap);
      mountChart(v, wrap, ui);
      const chart = makeChart(v, box);
      // Last-value tags stacked with a gap + crosshair time/price boxes.
      const tags = axisTags(chart, wrap, { fmtTime: (x) => date(String(x)) });
      v.onDispose(() => tags?.dispose());
      const scale = (x: number, b0: number) => (norm ? (x / b0) * 100 : x);
      // Bars on the chart's scale: rebased (and total return) scale open/high/low by the same factor as the close.
      // The warm-up bars use the same (linear) scale, so the studies run on one consistent series.
      const toBar = (b: any): Bar => {
        const c = scale(val(b), val(first)), k = c / b.close;
        return { time: b.date as Time, open: (b.open ?? b.close) * k, high: (b.high ?? b.close) * k, low: (b.low ?? b.close) * k, close: c,
                 volume: b.volume ?? undefined, rawOpen: b.open == null ? null : b.open * k };
      };
      const all: Bar[] = bars.map(toBar);
      const warm: Bar[] = warmRaw.map(toBar);
      // In price mode each axis carries its ticker, so the two scales can't be confused.
      const main = addMain(chart, kind, hasCmp && !norm ? { title: v.ctx.security } : {}, tags);
      // Drawings are anchored to (date, price); in VS mode prices are rebased to 100, so they are paused there.
      const barTimes = bars.map((b: any) => Date.parse(`${b.date}T00:00:00Z`) / 1000);
      let shownN = all.length;
      const layer = attachDrawings({ v, chart, series: main, host: wrap, box, times: () => barTimes.slice(0, shownN), scope: "D", enabled: !norm,
                                     disabledNote: t("Desenhos ficam ocultos no modo comparação (VS)", "Drawings are hidden in comparison (VS) mode"),
                                     lastPrice: () => (norm ? null : latest?.close ?? last.close), alerts: !macro, tags });
      const lastTag = realLastLine(main, kind, tags);
      // Price mode: both at their real price on the one right axis, each tagged with its ticker.
      const cmpLine = hasCmp ? chart.addSeries(LineSeries, { color: cssVar("--chart-axis"), lineWidth: 1, lineStyle: 1, priceLineVisible: false, ...(norm ? {} : { title: vs }) }) : null;
      if (cmpLine) tagged(tags, cmpLine, norm ? undefined : vs);
      // As-of join onto the main bars: dates the comparison has and the main series lacks (another exchange's
      // holidays, IPCA's month ends) would add slots to the shared time scale and shift every logical index that
      // drawings, the magnet and replay read as a main-bar index.
      const cmpVals = asOfJoin(bars.map((b: any) => b.date as string), inCmp.map((b: any) => ({ time: b.date as string, value: scale(val(b), val(anchor)) })));
      const cmpPts = cmpVals.flatMap((x, i) => (x == null ? [] : [{ time: bars[i].date as Time, value: x }]));
      const studies = addStudies(chart, tails, { intraday: false, series: main, host: wrap, tags });
      v.onDispose(() => studies.dispose());
      const adjLine = adj && !norm ? chart.addSeries(LineSeries, { color: cssVar("--chart-accent"), lineWidth: 1, title: "ADJ", priceLineVisible: false }) : null;
      if (adjLine) tagged(tags, adjLine, "ADJ");
      let vol: ISeriesApi<"Histogram"> | null = null;
      if (bars.some((b: any) => b.volume)) {  // CDI, Brent, PTAX… have no volume
        vol = chart.addSeries(HistogramSeries, { priceScaleId: "", priceFormat: { type: "volume" }, color: cssVar("--chart-volume"), lastValueVisible: false, priceLineVisible: false });
        // Volume sits above a bottom margin: the TradingView attribution logo (bottom-left of the pane, required by the
    // license) then lands in empty space instead of on the bars; the price scale leaves the same band free.
    logoBand(v, box, chart, vol);
      }
      let closes = all.map((b) => ({ time: b.time, value: b.close }));
      // Linked charts: shared crosshair marker and time range with the other charts of this panel's link group.
      const link = attachChartLink({ v, chart, box, kind: "date", times: () => barTimes.slice(0, shownN),
                                     fmt: (s) => date(new Date(s * 1000).toISOString().slice(0, 10)), key: `${range?.[0] ?? period}|${freq}` });
      const tools = chartTools({ v, chart, series: main, wrap, box, legend, points: () => closes, bar: ui.slots, link,
                                 table: () => ({ header: [t("data", "date"), t("abertura", "open"), t("máxima", "high"), t("mínima", "low"), t("fechamento", "close"), "adj_close", "volume"],
                                                 rows: bars.slice(0, shownN).map((b: any) => [b.date, b.open, b.high, b.low, b.close, b.adj_close, b.volume]) }),
                                 content: contentPanel(v, false, { rate: !!rate, tr, norm }),
                                 fmtTime: (x) => date(String(x)), valueLabel: norm ? t("Índice (100)", "Index (100)") : undefined,
                                 range: { from: first.date, to: last.date,
                                          apply: (a, b) => v.retail([...tails.filter((x) => !CHART_PERIODS.includes(x) && !RANGE.test(x)), `${a}..${b}`]) },
                                 news: macro ? undefined : async () => (await api(`/api/docs/${v.ctx.security}`)).items });
      // Paint the first n bars (all of them, or up to the replay bar).
      const show = (n: number) => {
        shownN = n;
        const sh = all.slice(0, n);
        const lastDate = bars[n - 1].date;
        main.setData(mainData(kind, sh));
        cmpLine?.setData(cmpPts.filter((p: any) => p.time <= lastDate));
        adjLine?.setData(bars.slice(0, n).map((b: any) => ({ time: b.date as Time, value: b.adj_close })));
        vol?.setData(volumePoints(bars.slice(0, n), (b: any) => b.date as Time));
        studies.update(sh, warm);
        lastTag(sh[sh.length - 1]);
        paintLegend(n);
        closes = sh.map((b) => ({ time: b.time, value: b.close }));
        layer.refresh();
        tools.refresh();
        link.refresh();
        tags?.redraw();
      };
      show(all.length);
      if (tails.includes("GARCH")) loadGarchBands(v, studies, freq, [...warmRaw, ...bars][0]?.date ?? first.date);
      chartModes({ v, chart, series: main, wrap, box, ui, total: () => all.length, show, bar: (i) => all[i],
                   fmt: (i) => date(bars[Math.max(0, Math.min(bars.length - 1, i))].date), paperOk: !norm, tags });
      chart.timeScale().fitContent();
      link.ready();
      if (d.metadata?.usage.export !== false) {
        v.setExport(() => ({ name: `${v.ctx.security}_${period || from}`, header: ["date", "open", "high", "low", "close", "adj_close", "volume", "source"],
          rows: bars.map((b: any) => [b.date, b.open, b.high, b.low, b.close, b.adj_close, b.volume, b.source]) }),
          { manifests: [d.manifest] });  // C12: the main series' answer only, not the comparison
      }
      const src = srcText(d.sources.join(" + "));
      v.status({ source: src, event: last.date, ingested: d.ingested_at, base,
                 ...sourceBadge(src, d.ingested_at, 60 * 24, d.metadata?.stale ?? (d.errors ?? []).length > 0) });
    } catch (e) {
      hd.update(null);
      showError(v, e);
    }
  },
});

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

/** "Chart Content" popover: dividend adjustment / total return and the comparison, each as plain buttons; `active`
 *  summarises what is on for the toolbar button. Chart type and studies have their own toolbar controls. */
function contentPanel(v: View, intraday: boolean, o: { rate?: boolean; tr?: boolean; norm?: boolean } = {}): { body: HTMLElement; active?: string; field: HTMLElement } {
  const tails = v.ctx.tails;
  const go = (next: string[]) => { closePopover(); v.retail(next); };
  const vsAt = tails.indexOf("VS");
  const vs = vsAt >= 0 ? tails[vsAt + 1] : undefined;
  const noVs = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
  // The compare field: one in the toolbar ("Add data" of the reference), the same one in the popover.
  const vsField = (placeholder: string, cls: string) => {
    const inp = el("input", { placeholder, value: vs ?? "", class: cls,
                              title: t("Comparar com outro ativo (ticker e Enter; vazio e Enter remove)", "Compare with another security (ticker and Enter; empty and Enter removes it)") }) as HTMLInputElement;
    inp.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key !== "Enter") return;
      const parts = inp.value.trim().toUpperCase().split(/\s+/);  // "BRENT CMDTY", "AAPL US"
      go(parts[0] ? [...noVs, "VS", withMarket(parts[0], parts[1])[0]] : noVs);
    });
    return inp;
  };
  const vsInput = vsField(t("ticker (Enter)", "ticker (Enter)"), "ct-vs");
  const field = vsField(t("Comparar…", "Add data…"), "ct-vs ct-vs-bar");
  const chip = (label: string, title: string, on: boolean, click: () => void, disabled = false) => {
    const b = el("button", { class: `chip ${on ? "on" : ""}`, title, onclick: disabled ? undefined : click }, label) as HTMLButtonElement;
    if (disabled) b.disabled = true;
    return b;
  };
  const adjOn = !intraday && tails.includes("ADJ");
  const adjChip = o.norm
    // In a Base 100 comparison ADJ = total return of both lines (default against CDI/Selic/IPCA; RAW turns it off).
    ? chip("TR", t("Retorno total na comparação: proventos reinvestidos na data-com (JCP bruto)", "Total return in the comparison: dividends reinvested on the cum date (gross JCP)"),
           !!o.tr, () => go(o.tr ? [...tails.filter((x) => x !== "ADJ" && x !== "RAW"), ...(o.rate ? ["RAW"] : [])] : [...tails.filter((x) => x !== "RAW"), "ADJ"]))
    : chip("ADJ", intraday ? t("Ajuste por proventos: só no gráfico diário", "Dividend adjustment: daily bars only") : t("Série ajustada por proventos", "Dividend-adjusted series"),
           adjOn, () => go(tails.includes("ADJ") ? tails.filter((x) => x !== "ADJ") : [...tails, "ADJ"]), intraday);
  const mode = vsMode(tails);
  const body = el("div", { class: "ct-pop-body" },
    el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Ajuste", "Adjust")), adjChip),
    el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Comparar", "Compare")), vsInput,
      ...QUICK_VS.map(([id, pt, en, tp, te]) => chip(t(pt, en), t(tp, te), !!vs && (macroId(vs) ?? vs) === id,
                                                     () => go([...noVs, "VS", id]))),
      ...(vs ? [chip(t("Base 100", "Base 100"), o.rate ? t("Taxa acumulada (CDI/Selic/IPCA): sempre em base 100", "Accumulated rate (CDI/Selic/IPCA): always base 100")
                       : t("Ambos rebaseados a 100 no início: compara o desempenho", "Both rebased to 100 at the start: compares performance"),
                     mode === "B100" || !!o.rate, () => { saveVsMode("B100"); go([...tails.filter((x) => x !== "PX" && x !== "B100"), "B100"]); }),
                chip(t("Preço", "Price"), o.rate ? t("Índice acumulado de taxa não tem preço: só base 100", "An accumulated rate index has no price: base 100 only")
                       : t("Preço real dos dois ativos no mesmo eixo", "Both securities' real prices on the same axis"),
                     mode === "PX" && !o.rate, () => { saveVsMode("PX"); go([...tails.filter((x) => x !== "PX" && x !== "B100"), "PX"]); }, !!o.rate),
                chip("×", t("Remover comparação", "Remove comparison"), false, () => go(noVs))] : [])));
  const on = [o.norm ? (o.tr ? "TR" : null) : adjOn ? "ADJ" : null, vs ? `VS ${vs}` : null].filter(Boolean);
  return { body, active: on.join(" · ") || undefined, field };
}

/** VS display: rebased to 100 (performance) or each price on its own axis. An explicit tail wins; otherwise the
 *  user's last choice, so picking "Preço" once makes it the default. */
function vsMode(tails: string[]): "PX" | "B100" {
  if (tails.includes("PX")) return "PX";
  if (tails.includes("B100")) return "B100";
  return load<string>("pbb.vsmode", "B100") === "PX" ? "PX" : "B100";
}
const saveVsMode = (m: "PX" | "B100") => save("pbb.vsmode", m);

/** Intraday chart: brapi (Brazil, paid token), Tiingo IEX (US; Yahoo when Tiingo fails), Yahoo (other exchanges:
 *  .AX, .DE, .T…) or exchange candles (crypto); refreshes every 60 s
 *  (the worker caches US bars longer to fit Tiingo's free hourly budget). During a replay the refresh keeps the new
 *  bars but does not repaint; leaving the replay shows them. */
async function renderIntraday(v: View, iv: (typeof INTERVALS)[number]) {
  const [tail, label, apiIv, defRange] = iv;
  const rangeTail = v.ctx.tails.find((x) => x in IRANGES) ?? defRange;
  const vsAt = v.ctx.tails.indexOf("VS");
  const vs = vsAt >= 0 ? v.ctx.tails[vsAt + 1] : undefined;
  const norm = !!vs && vsMode(v.ctx.tails) === "B100";
  const kind = kindOf(v.ctx.tails, !norm);
  const ui = chartBar(v, { period: rangeTail, iv: tail, bar: tail, kind, ohlc: !norm });
  loading(v, "brapi / exchange");
  const q = qs({ interval: apiIv, range: IRANGES[rangeTail] });
  const url = `/api/bars/${v.ctx.security}?${q}`;
  const vsUrl = vs ? `/api/bars/${vs}?${q}` : null;
  try {
    const [d, dv] = await Promise.all([
      api(url, { signal: v.signal }),
      vsUrl ? api(vsUrl, { signal: v.signal }).catch((e) => ({ bars: [], error: String(e?.message ?? e) })) : Promise.resolve(null),
    ]);
    if (!d.bars.length) return emptyState(v, "Sem barras intradiárias no período (mercado fechado?)", "No intraday bars in this window (market closed?)");
    const shift = tzShift(settings.tz);
    const box = el("div", { class: "chart-box" });
    const legend = el("div", { class: "chart-legend" });
    const wrap = el("div", { class: "chart-wrap" }, legend, box);
    reserveSidebar(wrap);
    mountChart(v, wrap, ui);
    const chart = makeChart(v, box);
    chart.applyOptions({ timeScale: { timeVisible: true, secondsVisible: false } });
    // Bar times are UTC shifted into settings.tz, so the crosshair's time box formats them as UTC.
    const hmTag = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    const tags = axisTags(chart, wrap, { fmtTime: (x) => hmTag.format(new Date(Number(x) * 1000)) });
    v.onDispose(() => tags?.dispose());
    const main = addMain(chart, kind, vs && !norm ? { title: v.ctx.security } : {}, tags);
    const cmpLine = vs ? chart.addSeries(LineSeries, { color: cssVar("--chart-axis"), lineWidth: 1, lineStyle: 1, priceLineVisible: false, ...(norm ? {} : { title: vs }) }) : null;
    if (cmpLine) tagged(tags, cmpLine, norm ? undefined : vs);
    // VWAP resets on the exchange's trading day (per bar, so DST is right), not on midnight of the display zone.
    const dayFmt = new Intl.DateTimeFormat("en-CA", { timeZone: exchangeTz(v.ctx.security!) });
    const studies = addStudies(chart, v.ctx.tails, { intraday: true, series: main, host: wrap, tags,
                                                     session: (b) => dayFmt.format(new Date((Number(b.time) - shift) * 1000)) });
    const lastTag = realLastLine(main, kind, tags);
    v.onDispose(() => studies.dispose());
    let data: any = d, cmpData: any = dv;
    let all: Bar[] = [], shownN = 0;
    const layer = attachDrawings({ v, chart, series: main, host: wrap, box, times: () => data.bars.slice(0, shownN).map((b: any) => b.time), scope: "I", enabled: !norm,
                                   disabledNote: t("Desenhos ficam ocultos no modo comparação (VS)", "Drawings are hidden in comparison (VS) mode"),
                                   lastPrice: () => (norm ? null : data.bars[data.bars.length - 1]?.close ?? null), tags });
    const vol = chart.addSeries(HistogramSeries, { priceScaleId: "", priceFormat: { type: "volume" }, color: cssVar("--chart-volume"), lastValueVisible: false, priceLineVisible: false });
    // Volume sits above a bottom margin: the TradingView attribution logo (bottom-left of the pane, required by the
    // license) then lands in empty space instead of on the bars; the price scale leaves the same band free.
    logoBand(v, box, chart, vol);
    let pts: { time: Time; value: number }[] = [];
    // Times are UTC shifted into settings.tz, so format them as UTC.
    const hm = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    // Linked charts: shared crosshair marker and time range with the other charts of this panel's link group.
    const link = attachChartLink({ v, chart, box, kind: "ts", times: () => data.bars.slice(0, shownN).map((b: any) => b.time + shift),
                                   fmt: (s) => hm.format(new Date(s * 1000)), key: `${tail}|${rangeTail}` });
    const tools = chartTools({ v, chart, series: main, wrap, box, legend, points: () => pts, content: contentPanel(v, true), bar: ui.slots, link,
                               table: () => ({ header: [t("hora", "time"), t("abertura", "open"), t("máxima", "high"), t("mínima", "low"), t("fechamento", "close"), "volume"],
                                               rows: data.bars.slice(0, shownN).map((b: any) => [at(b), b.open, b.high, b.low, b.close, b.volume]) }),
                               fmtTime: (x) => hm.format(new Date(Number(x) * 1000)),
                               valueLabel: norm ? t("Índice (100)", "Index (100)") : undefined });
    const tm = (b: any) => (b.time + shift) as Time;
    const at = (b: any) => new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: settings.tz, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }).format(new Date(b.time * 1000));
    // Paint the first n bars (all of them, or up to the replay bar); the legend reads the last bar shown.
    const show = (n: number) => {
      shownN = n;
      const raw = data.bars.slice(0, n);
      const sh = all.slice(0, n);
      main.setData(mainData(kind, sh));
      vol.setData(volumePoints(raw, tm));
      // Comparison as of each main bar (one time scale = the main bars), rebased at its last bar at or before the
      // main series' first bar: a 24 h market's earlier bars neither start the line nor widen the legend's %.
      const cbAll = (cmpData?.bars ?? []).filter((b: any) => b.close != null);
      const cAnchor = anchorAt<number, any>(cbAll, raw[0].time);
      const cv = asOfJoin(raw.map((b: any) => b.time as number), cbAll.map((b: any) => ({ time: b.time as number, value: b.close as number })));
      const cmpPts = cv.flatMap((x, i) => (x == null ? [] : [{ time: tm(raw[i]), value: norm ? (x / cAnchor.close) * 100 : x }]));
      cmpLine?.setData(cmpPts);
      const cmpLast = [...cv].reverse().find((x) => x != null) ?? null;
      studies.update(sh);
      lastTag(sh[sh.length - 1]);
      pts = sh.map((b) => ({ time: b.time, value: b.close }));
      layer.refresh();
      tools.refresh();
      link.refresh();
      tags?.redraw();
      const last = raw[raw.length - 1], first = raw[0];
      const chg = last.close / first.open - 1;
      const cmpPart = !vs ? null : cmpLast != null
        ? el("span", {}, "   ", el("i", { class: "ct-sw cmp" }),
            `${secLabel(vs!)}  ${num(cmpLast)} `, signedPct(cmpLast / cAnchor.close - 1))
        : el("span", { class: "down" }, `   ${vs}: ${cmpData?.error ?? t("sem barras", "no bars")}`);
      fill(legend,
        el("i", { class: "ct-sw" }),
        `${secLabel(v.ctx.security!)} · ${label} · ${num(last.close)} `, el("span", { class: signClass(chg) }, `${chg > 0 ? "+" : ""}${num(chg * 100, 2)}%`),
        cmpPart,
        null);
      legend.title = `${srcText(data.source)}${data.note ? ` (${data.note})` : ""}${norm ? ` · ${t("base: rebaseado a 100", "base: rebased to 100")}` : vs ? ` · ${t("preço (mesmo eixo)", "price (same axis)")}` : ""} · ${t("última barra", "last bar")} ${at(last)} · ${n} ${t("barras", "bars")}`;
    };
    let modes: { replaying(): boolean; refresh(): void } | null = null;
    const paint = (nd: any, ncmp: any) => {
      data = nd;
      cmpData = ncmp;
      const b0 = data.bars[0].close;
      const k = norm ? 100 / b0 : 1;
      all = data.bars.map((b: any) => ({ time: tm(b), open: (b.open ?? b.close) * k, high: (b.high ?? b.close) * k, low: (b.low ?? b.close) * k, close: b.close * k,
                                          volume: b.volume ?? undefined, rawOpen: b.open == null ? null : b.open * k }));
      if (!modes?.replaying()) show(all.length);
      modes?.refresh();
      v.status({ source: srcText(data.source), ingested: new Date(data.fetched_at * 1000).toISOString(), base: `${label} · ${rangeTail}`, badge: "fresh", badgeText: t("ao vivo 60 s", "live 60 s") });
    };
    paint(d, dv);
    modes = chartModes({ v, chart, series: main, wrap, box, ui, total: () => all.length, show, bar: (i) => all[i],
                         fmt: (i) => at(data.bars[Math.max(0, Math.min(data.bars.length - 1, i))]), paperOk: !norm, tags });
    chart.timeScale().fitContent();
    link.ready();
    v.setExport(() => ({ name: `${v.ctx.security}_${label}`, header: ["time_utc", "open", "high", "low", "close", "volume"],
      rows: data.bars.map((b: any) => [new Date(b.time * 1000).toISOString(), b.open, b.high, b.low, b.close, b.volume]) }));
    // The view's signal aborts a fetch still in flight when the panel moves on, so a late answer never paints here
    // or writes this chart's status over the next function's.
    const timer = setInterval(async () => {
      try {
        const nd = await api(url, { signal: v.signal });
        const nc = vsUrl ? await api(vsUrl, { signal: v.signal }).catch(() => cmpData) : null;
        if (!v.signal.aborted && nd.bars?.length) paint(nd, nc);
      } catch { /* keep last data */ }
    }, 60_000);

    v.onDispose(() => clearInterval(timer));
  } catch (e) {
    showError(v, e);
  }
}

// ------------------------------------------------------------------ SERIES
register({
  name: "SERIES",
  title: ["Série temporal", "Time series"],
  tails: PERIODS,
  usage: "SERIES SGS:<código> | FRED:<id> | IPEA:<código> | IMF:<indicador>.<país> | PTAX:<moeda> | ECB:<moeda> | WB: DBN: ESTAT: OECD: BIS: BLS: BEA: EIA: FISCAL: CFTC: YF: [período]",
  help: [
    "Gráfico de uma série macro: SGS do Banco Central (ex.: SGS:432 Selic meta, SGS:13522 IPCA 12m), FRED (exige FRED_API_KEY), Ipeadata (IPEA:PRECOS12_IPCA12), WEO do FMI (IMF:NGDP_RPCH.BRA, com projeções), fechamentos PTAX (PTAX:EUR) e referências do BCE (ECB:BRL). Também: Banco Mundial (WB:NY.GDP.MKTP.KD.ZG.BRA), DBnomics — FMI, OCDE, Eurostat, BCE e ~90 provedores (DBN:IMF.WEO_X3A_LATEST.BRA.NGDP_RPCH.PCENT_CHANGE), Eurostat (ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.EA), OCDE (OECD:CLI.USA.M.LI.IX._Z.AA.IX._Z.H), BIS — juros básicos, imóveis, hiato de crédito (BIS:WS_CBPOL.D.BR), BLS (BLS:CUUR0000SA0), BEA (BEA:NIPA.T10101.A191RL.Q, chave), EIA (EIA:WTI, chave), Tesouro dos EUA (FISCAL:DEBT, FISCAL:TGA), posições da CFTC (CFTC:102741.NET_NONCOMM = real, especuladores) e fechamentos do Yahoo Finance (YF:IDX_N225 = ^N225, YF:EURUSD_X = EURUSD=X; não oficial). Use ECON para buscar séries; SOURCES lista as fontes e chaves.",
    "Chart of a macro series: BCB SGS (e.g. SGS:432 Selic target, SGS:13522 IPCA 12m), FRED (needs FRED_API_KEY), Ipeadata (IPEA:PRECOS12_IPCA12), IMF WEO (IMF:NGDP_RPCH.BRA, with projections), PTAX closings (PTAX:EUR) and ECB reference rates (ECB:BRL). Also: World Bank (WB:NY.GDP.MKTP.KD.ZG.BRA), DBnomics — IMF, OECD, Eurostat, ECB and ~90 providers (DBN:IMF.WEO_X3A_LATEST.BRA.NGDP_RPCH.PCENT_CHANGE), Eurostat (ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.EA), OECD (OECD:CLI.USA.M.LI.IX._Z.AA.IX._Z.H), BIS — policy rates, property prices, credit gap (BIS:WS_CBPOL.D.BR), BLS (BLS:CUUR0000SA0), BEA (BEA:NIPA.T10101.A191RL.Q, key), EIA (EIA:WTI, key), US Treasury (FISCAL:DEBT, FISCAL:TGA), CFTC positioning (CFTC:102741.NET_NONCOMM = BRL, speculators) and Yahoo Finance closes (YF:IDX_N225 = ^N225, YF:EURUSD_X = EURUSD=X; unofficial). Use ECON to search for series; SOURCES lists sources and keys.",
  ],
  async render(v) {
    const id = v.ctx.tails.find((x) => x.includes(":"));
    if (!id) return emptyState(v, "Informe a série, ex.: SERIES SGS:432", "Give a series id, e.g. SERIES SGS:432", ["SERIES SGS:432", "SERIES SGS:1"]);
    const period = v.ctx.tails.find((x) => PERIODS.includes(x)) ?? "5Y";
    periodChips(v, period);
    rebuildOnTheme(v);
    loading(v, id.split(":")[0]);
    try {
      const years = period === "MAX" ? 25 : Math.max(1, Math.ceil(Number(period.slice(0, -1)) / (period.endsWith("M") ? 12 : 1)) || 1);
      const s = await apiContract("series.v1", `/api/series/${encodeURIComponent(id)}?${qs({ years })}`, { signal: v.signal });
      const from = cutoff(period);
      const obs = s.obs.filter((o: any) => o.date >= from && o.value !== null);
      if (!obs.length) return emptyState(v, "Série sem observações no período", "No observations in this period");
      v.subtitle(`${s.label} (${s.unit})`);
      const box = el("div", { class: "chart-box" });
      const last = obs[obs.length - 1];
      v.body.replaceChildren(el("div", { class: "chart-wrap" },
        el("div", { class: "chart-legend" }, `${s.label} · ${num(last.value, 4)} ${s.unit ?? ""} · ${date(last.date)} · ${s.source ?? ""}`
          + ` · ${t("freq.", "freq.")} ${s.metadata?.frequency ?? s.freq ?? "?"}`), box));
      const chart = makeChart(v, box);
      const line = chart.addSeries(LineSeries, { color: cssVar("--chart-accent"), lineWidth: 2, priceFormat: { type: "price", precision: 4, minMove: 0.0001 } });
      line.setData(obs.map((o: any) => ({ time: o.date as Time, value: o.value })));
      chart.timeScale().fitContent();
      if (s.metadata?.usage.export !== false) {
        v.setExport(() => ({ name: id.replace(":", "_"), header: ["date", "value"], rows: obs.map((o: any) => [o.date, o.value]) }),
          { manifests: [s.manifest] });
      }
      const src = s.source ?? undefined;
      v.status({ source: src, event: last.date, ingested: s.ingested_at, base: s.unit ?? undefined,
                 ...sourceBadge(src, s.ingested_at, 60 * 12, s.metadata?.stale ?? s.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ MACRO
register({
  name: "MACRO",
  title: ["Monitor macro", "Macro monitor"],
  tails: ["BR", "US"],
  aliases: ["ECO"],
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
            el("span", { class: `badge ${fresh.badge}` }, fresh.badgeText ?? "")));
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
