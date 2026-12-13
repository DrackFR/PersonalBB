// Chart studies (CHART tails MA, EMA, BB, VWAP, ICHI, VAP, GARCH, RSI, MACD, STOCH, ADX, ATR, OBV, plus every library
// study of studyregistry.ts — KC, DC, SUPERT, PSAR, KAMA, PIVOT, FIBPIV, CCI, WILLR, MFI, CMF, AD, CHO, AROON, AROONOSC,
// VTX, TRIX, KST, STOCHRSI, ROC, PPO — drawn generically by registryStudies() at the end): series on the price
// pane or one pane each (an oscillator with the tail OV:<study> is drawn over the price instead, on a scale of its own:
// the first one on the left axis), every line with its last value tagged on the price axis; VAP and the Ichimoku cloud are painted
// on a canvas over the price pane. The math lives in indicators.ts; this file only places it on a lightweight-charts
// chart. GARCH bands need the worker's fit (/api/garch, garch.py): charts.ts fetches it and hands it over with setGarch.
// Also the axis tag layer (axisTags, at the end): last-value tags stacked with a 1 px gap and the
// crosshair's time + price boxes on the right price axis.
import { HistogramSeries, LineSeries, type BarPrice, type IChartApi, type ISeriesApi, type MouseEventParams, type SeriesType, type Time } from "lightweight-charts";
import { cssVar } from "../design/theme";
import { num, t } from "../format";
import { el } from "../ui";
import { adx, atr, bollinger, ema, futureTimes, ichimoku, macd, obv, rsi, sma, stochastic, volumeProfile, vwap, type Series } from "./indicators";
import { chartDefaults } from "./chartdefaults";
import { matchKeys, serProps, studyGiven } from "./chart-core";
import { savedDefaults } from "./studydefaults";
import { REGISTRY_STUDY_DEFS, STUDIES, legSegments, pivotPeriods, studyById, studyParams, type PivotUnit, type StudyColor, type StudyEntry, type StudyOutput } from "./studyregistry";

export type StudyDef = {
  tail: string;
  /** Short name on the popover and the toolbar count (Portuguese; labelEn when English differs). */
  label: string;
  labelEn?: string;
  /** One-line description (popover). */
  pt: string;
  en: string;
  pane: "price" | "own";
  group: "overlay" | "osc";
  params: Record<string, number>;
};

/** Every study, in popover order; the key is the CHART tail token. */
export const STUDY_DEFS: Record<string, StudyDef> = {
  MA: { tail: "MA", label: "MA", pane: "price", group: "overlay", params: { n1: 20, n2: 50, n3: 200 },
        pt: "Médias móveis simples 20 / 50 / 200", en: "Simple moving averages 20 / 50 / 200" },
  EMA: { tail: "EMA", label: "EMA", pane: "price", group: "overlay", params: { n1: 9, n2: 21 },
         pt: "Médias móveis exponenciais 9 / 21", en: "Exponential moving averages 9 / 21" },
  BB: { tail: "BB", label: "BB", pane: "price", group: "overlay", params: { n: 20, k: 2 },
        pt: "Bandas de Bollinger (20, 2σ)", en: "Bollinger bands (20, 2σ)" },
  VWAP: { tail: "VWAP", label: "VWAP", pane: "price", group: "overlay", params: { n: 20 },
          pt: "Preço médio ponderado por volume (intraday: do dia; diário: 20 barras)",
          en: "Volume-weighted average price (intraday: session; daily: 20 bars)" },
  ICHI: { tail: "ICHI", label: "Ichimoku", pane: "price", group: "overlay", params: { tenkan: 9, kijun: 26, senkou: 52 },
          pt: "Ichimoku 9/26/52: tenkan, kijun, nuvem (26 à frente) e chikou",
          en: "Ichimoku 9/26/52: tenkan, kijun, cloud (26 ahead) and chikou" },
  VAP: { tail: "VAP", label: "VAP", pane: "price", group: "overlay", params: { bins: 24 },
         pt: "Volume por preço das barras visíveis (POC e área de valor 70%)",
         en: "Volume at price of the visible bars (POC and 70% value area)" },
  GARCH: { tail: "GARCH", label: "Bandas GARCH", labelEn: "GARCH bands", pane: "price", group: "overlay", params: { z1: 1, z2: 2 },
           pt: "Bandas de vol GARCH(1,1): fech. anterior × (1 ± z·σ/√252), z = 1 e 2 (só diário)",
           en: "GARCH(1,1) vol bands: previous close × (1 ± z·σ/√252), z = 1 and 2 (daily only)" },
  RSI: { tail: "RSI", label: "IFR", labelEn: "RSI", pane: "own", group: "osc", params: { n: 14 },
         pt: "IFR / RSI 14 (Wilder), níveis 70 / 30", en: "RSI 14 (Wilder), levels 70 / 30" },
  MACD: { tail: "MACD", label: "MACD", pane: "own", group: "osc", params: { fast: 12, slow: 26, signal: 9 },
          pt: "MACD 12/26/9: linha, sinal e histograma", en: "MACD 12/26/9: line, signal and histogram" },
  STOCH: { tail: "STOCH", label: "Estoc.", labelEn: "Stoch.", pane: "own", group: "osc", params: { k: 14, d: 3, smooth: 3 },
           pt: "Estocástico lento 14/3/3, níveis 80 / 20", en: "Slow stochastic 14/3/3, levels 80 / 20" },
  ADX: { tail: "ADX", label: "ADX", pane: "own", group: "osc", params: { n: 14 },
         pt: "ADX 14 com +DI / −DI (força da tendência)", en: "ADX 14 with +DI / −DI (trend strength)" },
  ATR: { tail: "ATR", label: "ATR", pane: "own", group: "osc", params: { n: 14 },
         pt: "Amplitude média verdadeira 14 (Wilder)", en: "Average true range 14 (Wilder)" },
  OBV: { tail: "OBV", label: "OBV", pane: "own", group: "osc", params: {},
         pt: "Saldo de volume (on-balance volume)", en: "On-balance volume" },
  // The study library (OB-3.1): one entry per study of studyregistry.ts, drawn by registryStudies() below.
  ...REGISTRY_STUDY_DEFS,
};
export const STUDY_TAILS = Object.keys(STUDY_DEFS);
/** "OV:MACD": that oscillator over the price instead of in a pane below it. */
export const overlayTail = (k: string) => `OV:${k}`;
export const isOverlayTail = (x: string) => x.startsWith("OV:") && STUDY_DEFS[x.slice(3)]?.group === "osc";
/** A study's short name in the UI language. */
export const studyLabel = (d: StudyDef) => t(d.label, d.labelEn ?? d.label);
/** A study's parameters on a chart: its P:<study>; tail over the defaults, each within its bounds. */
export function paramsOf(tails: string[], k: string): Record<string, number> {
  const entry = studyById(k), defs = STUDY_DEFS[k]?.params ?? {};
  if (!entry) return defs;
  const keys = entry.params.map((p) => p.key);
  return { ...defs, ...studyParams(entry, { ...matchKeys(defs, keys), ...matchKeys(savedDefaults(k), keys), ...matchKeys(studyGiven(tails, k), keys) }) };
}
/** True when a study reads open / high / low or volume: it cannot run on a close-only series (an added field). */
export const needsBars = (k: string) => { const n = studyById(k)?.needs; return k === "VAP" || k === "GARCH" || !!n && (n.hlc || n.volume); };

/** The study tails present in `tails`, in popover order (for the "Indicadores (n)" button). */
export const activeStudies = (tails: string[]) => STUDY_TAILS.filter((k) => tails.includes(k));

/** rawOpen: the source's open (null when it had none); `open` is filled with the close for drawing, so VAP reads this
 *  one to fall back to the previous-close rule for its up/down split. rawHigh / rawLow: the same for high and low (null
 *  when the source had none): the library studies read them, so a bar without a range is missing, not a zero range. */
export type Bar = { time: Time; open: number; high: number; low: number; close: number; volume?: number | null; rawOpen?: number | null;
                    rawHigh?: number | null; rawLow?: number | null };
export type StudiesOpts = {
  intraday: boolean;
  /** Main price series and the element that holds the chart: needed by VAP and the Ichimoku cloud (canvas overlay). */
  series?: ISeriesApi<SeriesType>;
  host?: HTMLElement;
  /** Intraday: the bar's trading day in the exchange's own zone (VWAP resets when it changes). Without it the
   *  session is the UTC day of the (display-shifted) bar time. */
  session?: (b: Bar) => string | number;
  /** The axis tag layer the study lines' last values go to (instead of lightweight-charts' own tags). */
  tags?: AxisTags | null;
  /** Pivots (PIVOT / FIBPIV) on a chart without warm-up bars: the high / low / close of the period before the first
   *  bar (`key` = the first bar's period: a trading day "YYYY-MM-DD" or the Monday of a week, per `unit`), e.g. the
   *  previous daily bar; null when unknown. */
  pivotRef?: (key: string | number, unit: PivotUnit) => { high: number; low: number; close: number } | null;
  /** Intraday: the data starts at a session open, so the first session is a full reference for the second. */
  firstSessionComplete?: boolean;
  /** The studied series lives in another pane or on another price scale (an added series): its overlays follow it. */
  base?: { pane: number; priceScaleId?: string };
  /** Put before every tag name ("VALE3 "), when the studied series is not the main one. */
  prefix?: string;
};
/** The worker's GARCH fit for the bands: next-session conditional vol (annualised %) at each close's ISO date, plus a
 *  short summary for the note; or the reason there are no bands. */
export type GarchBands = { vol: Map<string, number>; note: string } | { error: string };
export type Studies = { update(bars: Bar[], warm?: Bar[]): void; setGarch(g: GarchBands): void; dispose(): void;
  /** Every line drawn, with its name (the table's columns). */
  columns(): { name: string; series: ISeriesApi<SeriesType> }[] };

/** Draw the mean and ± each band factor of the population standard deviation, over the visible, already-painted values. */
export function rangeDeviation(
  chart: IChartApi, series: ISeriesApi<SeriesType>, points: () => { time: Time; value: number }[],
  options: { color: string; factors: number[] },
) {
  const bands = [0, ...options.factors.flatMap((f) => [f, -f])];
  const lines = new Map<number, ReturnType<typeof series.createPriceLine>>();
  function update() {
    const range = chart.timeScale().getVisibleRange();
    let count = 0, mean = 0, sumSquares = 0;
    for (const p of points()) {
      if (!Number.isFinite(p.value) || (range && (cmpTime(p.time, range.from) < 0 || cmpTime(p.time, range.to) > 0))) continue;
      count++;
      const delta = p.value - mean;
      mean += delta / count;
      sumSquares += delta * (p.value - mean);
    }
    const sigma = count ? Math.sqrt(Math.max(0, sumSquares / count)) : 0;
    for (const band of bands) {
      const current = lines.get(band);
      if (!count || (band !== 0 && !sigma)) {
        if (current) { series.removePriceLine(current); lines.delete(band); }
        continue;
      }
      const config = { price: mean + band * sigma, color: options.color, lineWidth: 1 as const, lineStyle: band ? 2 : 0,
        axisLabelVisible: false, title: band === 0 ? t("Média do período", "Range Average") : `${band > 0 ? "+" : "−"}${Math.abs(band)}σ` };
      if (current) current.applyOptions(config);
      else lines.set(band, series.createPriceLine(config));
    }
  }
  chart.timeScale().subscribeVisibleTimeRangeChange(update);
  return { update, dispose() {
    chart.timeScale().unsubscribeVisibleTimeRangeChange(update);
    for (const line of lines.values()) series.removePriceLine(line);
  } };
}

/** A design token's value (hex / rgb: a colour lightweight-charts can parse). Study colours are read when the chart is
 *  built; CHART rebuilds on a theme change (charts.ts), so they follow it. */
const tok = (name: string) => cssVar(`--${name}`);
/** The study palette, all from design tokens (design/tokens.css: --series-1…8 and --chart-*), so each theme has its own
 *  shades. The keys are the historic role names that studyregistry.ts entries use (StudyColor); the hue now comes from
 *  the token: "accent" is the first average / signal line (--series-2), "orange" the second one (--series-1). */
const C = {
  accent: () => tok("series-2"),
  blue: () => tok("chart-ma50"),
  up: () => tok("up"),
  down: () => tok("down"),
  grey: () => tok("chart-axis"),
  violet: () => tok("series-4"),
  magenta: () => tok("series-8"),
  teal: () => tok("series-6"),
  orange: () => tok("series-1"),
  yellow: () => tok("series-7"),
  pink: () => tok("series-8"),
  cyan: () => tok("series-3"),
  white: () => tok("chart-line"),
};

/** Adds the studies named in `tails` to `chart`; update(bars, warm) recomputes them all (first paint, live refresh,
 *  replay slices) and dispose() removes every series, pane and overlay it made. `warm` are the bars before the shown
 *  window (same scale): the indicators run over warm + bars, so MA200, Ichimoku or a Wilder RSI start already warmed up
 *  and read the same on every period, and only the outputs at the shown bars are drawn. */
export function addStudies(chart: IChartApi, tails: string[], opts: StudiesOpts): Studies {
  // The study whose series are being made (each block below starts by asking on(<study>)): its own look applies.
  let study = "";
  const on = (k: string) => { const yes = tails.includes(k); if (yes) study = k; return yes; };
  const hidden = (k: string) => tails.includes(`HIDE:${k}`);
  const made: ISeriesApi<SeriesType>[] = [];
  const owner = new Map<ISeriesApi<SeriesType>, string>();
  const first = new Set<string>();
  const names = new Map<ISeriesApi<SeriesType>, string>();
  const tags = opts.tags ?? null;
  const basePane = opts.base?.pane ?? 0;
  const line = (color: string, pane: number, title = "", extra: object = {}) => {
    const p = serProps(tails, study), own = p.c && !first.has(study) ? { color: p.c } : {};
    first.add(study);
    const onBase = pane === 0 && !("priceScaleId" in extra) && opts.base?.priceScaleId ? { priceScaleId: opts.base.priceScaleId } : {};
    const name = title && opts.prefix ? `${opts.prefix}${title}` : title;
    // With the tag layer the value and the title go to its DOM tags (stacked with a gap), not to the chart's own.
    const s = chart.addSeries(LineSeries, { color, lineWidth: 1, priceLineVisible: false, lastValueVisible: !tags,
                                            crosshairMarkerVisible: false, title: tags ? "" : name, ...extra, ...onBase, ...own,
                                            ...(p.w ? { lineWidth: p.w as 1 | 2 | 3 | 4 } : {}), ...(p.d ? { lineStyle: p.d } : {}) }, pane === 0 ? basePane : pane);
    tags?.add({ series: s, title: name });
    made.push(s);
    owner.set(s, study);
    names.set(s, name || study);
    return s;
  };
  const ownPanes: number[] = [];
  const newPane = () => { const i = chart.panes().length; ownPanes.push(i); return i; };
  // Oscillators over the price: pane 0, each on a scale of its own spanning the pane (the first on the visible left
  // axis, the others on hidden overlay scales: their values show in the tags).
  let overlays = 0;
  const place = (k: string): { pane: number; extra: object } => {
    if (!tails.includes(overlayTail(k))) return { pane: newPane(), extra: {} };
    const id = overlays++ ? `ov-${k}` : "left";
    queueMicrotask(() => {
      try { chart.priceScale(id, 0).applyOptions({ visible: id === "left", borderVisible: false, scaleMargins: { top: 0.12, bottom: 0.08 } }); } catch { /* chart gone */ }
    });
    return { pane: 0, extra: { priceScaleId: id } };
  };
  const levels = (s: ISeriesApi<SeriesType>, ...ps: number[]) =>
    ps.forEach((price) => s.createPriceLine({ price, color: tok("border-strong"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false }));
  const given = new Map<string, Record<string, number>>();
  const P = (k: string) => { let p = given.get(k); if (!p) given.set(k, (p = paramsOf(tails, k))); return p; };

  // ---- price pane
  const ma = on("MA") ? ([[P("MA").n1, C.accent()], [P("MA").n2, C.blue()], [P("MA").n3, C.magenta()]] as [number, string][])
    .map(([n, c]) => ({ n, s: line(c, 0, `MA${n}`) })) : [];
  const em = on("EMA") ? ([[P("EMA").n1, C.teal()], [P("EMA").n2, C.orange()]] as [number, string][])
    .map(([n, c]) => ({ n, s: line(c, 0, `EMA${n}`) })) : [];
  const bb = on("BB") ? { mid: line(C.grey(), 0, `BB ${P("BB").n}`, { lineStyle: 2 }), up: line(C.grey(), 0), lo: line(C.grey(), 0) } : null;
  const vw = on("VWAP") ? line(C.yellow(), 0, "VWAP", { lineWidth: 2 }) : null;
  // GARCH bands: dotted violet ±1σ / ±2σ, each tagged on the axis; drawn once setGarch brings the fit (daily only).
  const gz = [P("GARCH").z1, P("GARCH").z2];
  const gb = on("GARCH") && !opts.intraday
    ? gz.flatMap((z) => [1, -1].map((sgn) => ({ z: sgn * z, s: line(withAlpha(C.violet(), z === gz[0] ? 0.95 : 0.7), 0, `${sgn > 0 ? "+" : "−"}${z}σ`, { lineStyle: 1 }) })))
    : null;
  let garch: Map<string, number> | null = null;
  // The note's look (bottom-left of the plot, in the bands' --series-4) is .study-note in charts2.css.
  const gNote = on("GARCH") && opts.host ? el("div", { class: "study-note" },
    opts.intraday ? t("Bandas GARCH: só no gráfico diário", "GARCH bands: daily chart only") : t("Bandas GARCH: carregando…", "GARCH bands: loading…")) : null;
  if (gNote && opts.host) {
    if (getComputedStyle(opts.host).position === "static") opts.host.style.position = "relative";
    opts.host.append(gNote);
  }
  const ichi = on("ICHI") ? {
    tenkan: line(C.blue(), 0, "Tenkan"), kijun: line(C.pink(), 0, "Kijun"),
    a: line(C.up(), 0, "Senkou A", { lineWidth: 1 }), b: line(C.down(), 0, "Senkou B", { lineWidth: 1 }),
    chikou: line(C.grey(), 0, "Chikou", { lineStyle: 1 }),
  } : null;

  // ---- own panes (one each)
  let rsiS: ISeriesApi<SeriesType> | null = null;
  if (on("RSI")) { const at = place("RSI"); rsiS = line(C.violet(), at.pane, `RSI ${P("RSI").n}`, at.extra); levels(rsiS, 70, 30); }
  let macdS: { hist: ISeriesApi<"Histogram">; macd: ISeriesApi<SeriesType>; sig: ISeriesApi<SeriesType>; ov: boolean } | null = null;
  if (on("MACD")) {
    const at = place("MACD");
    const hist = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, ...at.extra }, at.pane);
    made.push(hist);
    owner.set(hist, "MACD");
    macdS = { hist, macd: line(C.blue(), at.pane, "MACD", at.extra), sig: line(C.accent(), at.pane, t("Sinal", "Signal"), at.extra), ov: at.pane === 0 };
  }
  let stoch: { k: ISeriesApi<SeriesType>; d: ISeriesApi<SeriesType> } | null = null;
  if (on("STOCH")) {
    const at = place("STOCH");
    stoch = { k: line(C.blue(), at.pane, "%K", at.extra), d: line(C.accent(), at.pane, "%D", at.extra) };
    levels(stoch.k, 80, 20);
  }
  let adxS: { adx: ISeriesApi<SeriesType>; plus: ISeriesApi<SeriesType>; minus: ISeriesApi<SeriesType> } | null = null;
  if (on("ADX")) {
    const at = place("ADX");
    adxS = { adx: line(C.white(), at.pane, `ADX ${P("ADX").n}`, { lineWidth: 2, ...at.extra }), plus: line(C.up(), at.pane, "+DI", at.extra),
             minus: line(C.down(), at.pane, "−DI", at.extra) };
  }
  const atrAt = on("ATR") ? place("ATR") : null;
  const atrS = atrAt ? line(C.orange(), atrAt.pane, `ATR ${P("ATR").n}`, atrAt.extra) : null;
  const obvAt = on("OBV") ? place("OBV") : null;
  const obvS = obvAt ? line(C.cyan(), obvAt.pane, "OBV", { priceFormat: { type: "volume" }, ...obvAt.extra }) : null;
  const reg = registryStudies(chart, tails, { line, place, levels, made, opts, enter: (k) => { study = k; }, own: (s) => owner.set(s, study) });
  // Unticked in the Edit Chart column: the study stays on the chart, not drawn.
  for (const [s, k] of owner) if (hidden(k)) s.applyOptions({ visible: false });
  // The price pane keeps most of the height (3:1 against each study pane).
  if (ownPanes.length) {
    const panes = chart.panes();
    panes[0]?.setStretchFactor(3);
    for (const i of ownPanes) panes[i]?.setStretchFactor(1);
  }

  // ---- overlay canvas (VAP, Ichimoku cloud) over the price pane
  const vap = tails.includes("VAP") && !hidden("VAP");
  const cloudOn = !hidden("ICHI");
  const overlay = (vap || ichi) && opts.series && opts.host ? makeOverlay(chart, opts.host) : null;

  let bars: Bar[] = [];   // the shown window (VAP reads these)
  let all: Bar[] = [];    // warm-up + shown: what the indicators run on
  let W = 0;              // warm-up length: outputs before index W are not drawn
  let cloud: { a: { time: Time; value: number }[]; b: { time: Time; value: number }[] } = { a: [], b: [] };
  const shownAt = (i: number) => (i >= W ? all[i]?.time : undefined);
  const data = (vals: Series, at: (i: number) => Time | undefined = shownAt) =>
    vals.flatMap((x, i) => { const time = at(i); return x == null || time === undefined ? [] : [{ time, value: x }]; });

  const draw = (ctx: CanvasRenderingContext2D, g: Geometry) => {
    if (ichi && cloudOn && opts.series) {
      // Cloud between senkou A and B, green where A ≥ B, red below; only where both lines exist.
      const pa = cloud.a;
      const pb = new Map(cloud.b.map((p) => [String(p.time), p.value]));
      const ts = chart.timeScale();
      let prev: { x: number; ya: number; yb: number; up: boolean } | null = null;
      for (const p of pa) {
        const b = pb.get(String(p.time));
        const x = ts.timeToCoordinate(p.time), ya = ichi.a.priceToCoordinate(p.value), yb = b == null ? null : ichi.a.priceToCoordinate(b);
        if (b == null || x == null || ya == null || yb == null) { prev = null; continue; }
        const cur = { x: g.left + x, ya, yb, up: p.value >= b };
        if (prev) {
          ctx.fillStyle = withAlpha(prev.up ? C.up() : C.down(), 0.13);
          ctx.beginPath();
          ctx.moveTo(prev.x, prev.ya); ctx.lineTo(cur.x, cur.ya); ctx.lineTo(cur.x, cur.yb); ctx.lineTo(prev.x, prev.yb);
          ctx.closePath(); ctx.fill();
        }
        prev = cur;
      }
    }
    if (vap && opts.series && bars.length) {
      const r = chart.timeScale().getVisibleRange();
      const vis = r ? bars.filter((b) => cmpTime(b.time, r.from) >= 0 && cmpTime(b.time, r.to) <= 0) : bars;
      const prof = volumeProfile(vis.map((b) => ({ ...b, open: b.rawOpen === undefined ? b.open : b.rawOpen })), P("VAP").bins);
      if (!prof) return;
      const max = Math.max(...prof.bins.map((x) => x.vol));
      const maxW = Math.min(g.width * 0.25, 220);
      const right = g.left + g.width;
      prof.bins.forEach((bin, i) => {
        const y1 = opts.series!.priceToCoordinate(bin.hi), y2 = opts.series!.priceToCoordinate(bin.lo);
        if (y1 == null || y2 == null || bin.vol <= 0) return;
        const top = Math.min(y1, y2) + 0.5, h = Math.max(1, Math.abs(y2 - y1) - 1);
        const w = (bin.vol / max) * maxW, wUp = (bin.upVol / max) * maxW;
        const inVa = i >= prof.vaLo && i <= prof.vaHi;
        if (i === prof.poc) {
          ctx.fillStyle = withAlpha(C.accent(), 0.75);
          ctx.fillRect(right - w, top, w, h);
          ctx.strokeStyle = withAlpha(C.accent(), 0.6);
          ctx.setLineDash([3, 3]);
          ctx.beginPath(); ctx.moveTo(g.left, top + h / 2); ctx.lineTo(right - w, top + h / 2); ctx.stroke();
          ctx.setLineDash([]);
          return;
        }
        const a = inVa ? 0.42 : 0.2;
        ctx.fillStyle = withAlpha(C.down(), a);
        ctx.fillRect(right - w, top, w - wUp, h);
        ctx.fillStyle = withAlpha(C.up(), a);
        ctx.fillRect(right - wUp, top, wUp, h);
      });
      ctx.fillStyle = withAlpha(C.violet(), 0.9);
      ctx.font = `10px ${cssVar("--stack-num") || "monospace"}`;
      ctx.textAlign = "right";
      ctx.fillText(chartDefaults().vapScale ? `VAP 0 – ${num(max, 0)}` : `VAP ${P("VAP").bins}`, right - 4, g.height - 6);  // bottom corner: the paper ticket sits at the top
    }
  };
  overlay?.setDraw(draw);

  // Band at bar i from the close and the next-session σ known at bar i − 1, plus one projected session after the last
  // bar (the forecast for tomorrow). Warm-up bars feed the first shown band.
  const paintGarch = () => {
    if (!gb) return;
    const pts: { time: Time; value: number }[][] = gb.map(() => []);
    if (garch && all.length) {
      const k = (b: Bar) => garch!.get(typeof b.time === "string" ? b.time : String(b.time));
      const ts = all.map((b) => b.time);
      const next = ts.every((x) => typeof x === "string") ? (futureTimes(ts as string[], 1)[0] as Time | undefined) : undefined;
      for (let i = Math.max(1, W); i <= all.length; i++) {
        const prev = all[i - 1], sig = k(prev), time = i < all.length ? all[i].time : next;
        if (sig == null || time === undefined) continue;
        const d = sig / 100 / Math.sqrt(252);
        gb.forEach((g, j) => pts[j].push({ time, value: prev.close * (1 + g.z * d) }));
      }
    }
    gb.forEach((g, j) => g.s.setData(pts[j]));
  };

  return {
    update(next: Bar[], warm: Bar[] = []) {
      bars = next;
      all = warm.length ? [...warm, ...next] : next;
      W = all.length - next.length;
      const close: Series = all.map((b) => b.close);
      const high: Series = all.map((b) => b.high), low: Series = all.map((b) => b.low);
      const vol: Series | undefined = all.some((b) => b.volume != null && b.volume > 0) ? all.map((b) => b.volume ?? null) : undefined;
      for (const m of ma) m.s.setData(data(sma(close, m.n)));
      for (const m of em) m.s.setData(data(ema(close, m.n)));
      if (bb) {
        const b = bollinger(close, P("BB").n, P("BB").k);
        bb.mid.setData(data(b.mid)); bb.up.setData(data(b.upper)); bb.lo.setData(data(b.lower));
      }
      // Intraday: reset on each trading day of the exchange (opts.session); fallback: UTC day of the shifted time.
      const session = opts.session ?? ((b: Bar) => Math.floor(Number(b.time) / 86400));
      if (vw) vw.setData(data(vwap(high, low, close, vol, opts.intraday ? all.map(session) : null, P("VWAP").n)));
      if (ichi) {
        const p = P("ICHI");
        const r = ichimoku(high, low, close, p.tenkan, p.kijun, p.senkou);
        const ts = all.map((b) => b.time);
        const future = (ts.every((x) => typeof x !== "object") ? futureTimes(ts as (string | number)[], r.shift) : []) as Time[];
        // Senkou i is drawn at bar i + 26 (or a projected time past the last bar), chikou at bar i − 26: shown bars only.
        const ahead = (i: number) => (i + r.shift < all.length ? shownAt(i + r.shift) : future[i + r.shift - all.length]);
        ichi.tenkan.setData(data(r.tenkan)); ichi.kijun.setData(data(r.kijun));
        cloud = { a: data(r.senkouA, ahead), b: data(r.senkouB, ahead) };
        ichi.a.setData(cloud.a); ichi.b.setData(cloud.b);
        ichi.chikou.setData(data(r.chikou, (i) => shownAt(i - r.shift)));
      }
      if (rsiS) rsiS.setData(data(rsi(close, P("RSI").n)));
      if (macdS) {
        const m = macd(close, P("MACD").fast, P("MACD").slow, P("MACD").signal);
        macdS.macd.setData(data(m.macd)); macdS.sig.setData(data(m.signal));
        const up = withAlpha(C.up(), 0.7), dn = withAlpha(C.down(), 0.7);
        const [hu, hd] = macdS.ov ? [withAlpha(up, 0.45), withAlpha(dn, 0.45)] : [up, dn]; // over the price: see-through
        macdS.hist.setData(m.hist.flatMap((x, i) => (x == null || i < W ? [] : [{ time: all[i].time, value: x, color: x >= 0 ? hu : hd }])));
      }
      if (stoch) {
        const s = stochastic(high, low, close, P("STOCH").k, P("STOCH").d, P("STOCH").smooth);
        stoch.k.setData(data(s.k)); stoch.d.setData(data(s.d));
      }
      if (adxS) {
        const a = adx(high, low, close, P("ADX").n);
        adxS.adx.setData(data(a.adx)); adxS.plus.setData(data(a.plus)); adxS.minus.setData(data(a.minus));
      }
      if (atrS) atrS.setData(data(atr(high, low, close, P("ATR").n)));
      if (obvS) obvS.setData(data(obv(close, vol)));
      reg.update(all, W, { high, low, close, vol, session: opts.intraday ? all.map(session) : null });
      paintGarch();
      overlay?.redraw();
      tags?.redraw();
    },
    setGarch(g: GarchBands) {
      garch = "vol" in g ? g.vol : null;
      if (gNote) gNote.textContent = "vol" in g ? g.note : g.error;
      paintGarch();
      tags?.redraw();
    },
    columns: () => [...names].filter(([s]) => s.options().visible !== false).map(([series, name]) => ({ name, series })),
    dispose() {
      overlay?.dispose();
      gNote?.remove();
      // Removing a pane's last series removes the pane too.
      for (const s of made) {
        tags?.remove(s);
        try { chart.removeSeries(s); } catch { /* chart already gone */ }
      }
      made.length = 0;
    },
  };
}

/** Order of two chart times of the same kind (ISO date strings or epoch seconds). */
function cmpTime(a: Time, b: Time): number {
  if (typeof a === "number" && typeof b === "number") return a - b;
  const s = (x: Time) => (typeof x === "object" ? `${x.year}-${String(x.month).padStart(2, "0")}-${String(x.day).padStart(2, "0")}` : String(x));
  return s(a) < s(b) ? -1 : s(a) > s(b) ? 1 : 0;
}

/** "#rrggbb" / "rgb(…)" → rgba with alpha (canvas fills and lightweight-charts colours, whose parser does not read
 *  color-mix(): design/theme.ts withAlpha is for CSS). Exported as lcAlpha for charts.ts / charttools.ts. */
export { withAlpha as lcAlpha };
function withAlpha(c: string, a: number): string {
  const h = /^#([0-9a-f]{6})$/i.exec(c.trim());
  if (h) { const n = parseInt(h[1], 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; }
  const m = /^rgba?\(([^)]+)\)$/.exec(c.trim());
  if (m) { const [r, g, b] = m[1].split(",").map((x) => x.trim()); return `rgba(${r},${g},${b},${a})`; }
  return c;
}

type Geometry = { left: number; width: number; height: number };

/** A canvas over the chart's price pane (pane 0), redrawn on scroll/zoom, resize and pointer moves (price-scale drags
 *  have no event of their own); `draw` gets pane coordinates, y as given by series.priceToCoordinate. */
function makeOverlay(chart: IChartApi, host: HTMLElement) {
  const canvas = el("canvas", { class: "study-overlay", style: { position: "absolute", pointerEvents: "none", zIndex: "2", left: "0", top: "0" } });
  if (getComputedStyle(host).position === "static") host.style.position = "relative";
  host.append(canvas);
  let draw: ((ctx: CanvasRenderingContext2D, g: Geometry) => void) | null = null;
  let frame = 0;
  const paint = () => {
    frame = 0;
    const ce = chart.chartElement();
    const hr = host.getBoundingClientRect(), cr = ce.getBoundingClientRect();
    const pane = chart.panes()[0];
    const height = pane ? pane.getHeight() : 0;
    let left = 0;
    try { left = chart.priceScale("left").width(); } catch { /* no left scale */ }
    const width = chart.timeScale().width();
    const dpr = window.devicePixelRatio || 1;
    canvas.style.left = `${cr.left - hr.left + host.scrollLeft}px`;
    canvas.style.top = `${cr.top - hr.top + host.scrollTop}px`;
    canvas.style.width = `${left + width}px`;
    canvas.style.height = `${height}px`;
    canvas.width = Math.max(1, Math.round((left + width) * dpr));
    canvas.height = Math.max(1, Math.round(height * dpr));
    const ctx = canvas.getContext("2d");
    if (!ctx || !draw || !height || !width) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, left + width, height);
    ctx.save();
    ctx.beginPath(); ctx.rect(left, 0, width, height); ctx.clip();
    draw(ctx, { left, width, height });
    ctx.restore();
  };
  // Two frames: the chart repaints (and re-scales the price axis) on its own next frame.
  const redraw = () => { if (!frame) frame = requestAnimationFrame(() => { frame = requestAnimationFrame(paint); }); };
  const ts = chart.timeScale();
  ts.subscribeVisibleLogicalRangeChange(redraw);
  ts.subscribeSizeChange(redraw);
  chart.subscribeCrosshairMove(redraw);
  // The chart element, not the host: the replay bar takes height inside the host without resizing it.
  const ro = new ResizeObserver(redraw);
  ro.observe(chart.chartElement());
  return {
    setDraw(f: typeof draw) { draw = f; redraw(); },
    redraw,
    dispose() {
      cancelAnimationFrame(frame);
      ro.disconnect();
      try {
        ts.unsubscribeVisibleLogicalRangeChange(redraw);
        ts.unsubscribeSizeChange(redraw);
        chart.unsubscribeCrosshairMove(redraw);
      } catch { /* chart already removed */ }
      canvas.remove();
    },
  };
}

/** "Indicadores" popover body: one checkbox per study, grouped Sobreposição / Osciladores, each with its one-line
 *  description. Every change calls apply(tails) at once with the study tokens added/removed (other tails kept). */
export function studiesPopover(tails: string[], apply: (tails: string[]) => void, edit?: (k: string) => void): HTMLElement {
  // Turning a study off also drops its "over the price" choice.
  const toggle = (k: string, onNow: boolean) => apply(onNow ? [...tails.filter((x) => x !== k), k] : tails.filter((x) => x !== k && x !== overlayTail(k)));
  const row = (d: StudyDef) => {
    const box = el("input", { type: "checkbox", checked: tails.includes(d.tail) }) as HTMLInputElement;
    box.addEventListener("change", () => toggle(d.tail, box.checked));
    // Oscillators: drawn in a pane below (default) or over the price, on a scale of their own.
    const ov = d.group === "osc" ? el("input", { type: "checkbox", checked: tails.includes(overlayTail(d.tail)), disabled: !tails.includes(d.tail),
      title: t("Sobrepor ao gráfico de preço (escala própria) em vez de um painel abaixo", "Draw over the price chart (own scale) instead of a pane below") }) as HTMLInputElement : null;
    ov?.addEventListener("change", () => apply(ov.checked ? [...tails, overlayTail(d.tail)] : tails.filter((x) => x !== overlayTail(d.tail))));
    // Look: .st-pop rules in charts2.css.
    return el("div", { class: "st-item" },
      el("label", { title: t(d.pt, d.en) },
        box,
        el("span", { class: "st-name" }, studyLabel(d)),
        el("span", { class: "st-desc" }, t(d.pt, d.en))),
      ov ? el("label", { class: `st-ov ${ov.disabled ? "dis" : ""}`, title: ov.title },
        ov, t("sobre o preço", "over price")) : null,
      edit ? el("button", { type: "button", class: "st-pen tg-pen", title: t("Parâmetros e série de destino", "Parameters and target series"), "aria-label": `${t("Editar", "Edit")} ${studyLabel(d)}`, onclick: () => edit(d.tail) }, "✎") : null);
  };
  const group = (g: StudyDef["group"], pt: string, en: string) =>
    el("div", { class: "st-group" },
      el("div", { class: "ct-lbl" }, t(pt, en)),
      ...Object.values(STUDY_DEFS).filter((d) => d.group === g).map(row));
  const n = activeStudies(tails).length;
  return el("div", { class: "ct-pop-body st-pop" },
    group("overlay", "Sobreposição", "Overlays"),
    group("osc", "Osciladores", "Oscillators"),
    n ? el("div", { class: "ct-row" },
      el("button", { class: "btn sm", onclick: () => apply(tails.filter((x) => !STUDY_TAILS.includes(x) && !isOverlayTail(x))) }, t(`Remover todos (${n})`, `Remove all (${n})`))) : null);
}

// ---------------------------------------------------------------- axis tags (Etapa 1b)

/** One tag: a series (its pane, price scale and price format) and what to show. */
export type TagSource = {
  series: ISeriesApi<SeriesType>;
  /** Identity of the tag (default: the series). Price-line tags of one series (drawing levels, alerts, the paper
   *  position) each pass their own key, so several tags can share a series and be removed one by one. */
  key?: unknown;
  /** Name shown in a box just left of the price (e.g. "MA20", "+2σ", the VS ticker). */
  title?: string;
  /** Price and colour of the tag (and optionally a title that overrides `title`). Default: the series' last value and
   *  colour, exactly what the chart's own tag reads (lastValueData(false)); null hides it. */
  value?: () => { price: number; color: string; title?: string } | null;
};
export type AxisTags = {
  add(src: TagSource): void;
  /** By the key the source was added with (the series, unless it passed its own `key`). */
  remove(key: unknown): void;
  /** After data changes: repaint on the frame after the chart's own repaint (autoscale may move every tag). */
  redraw(): void;
  dispose(): void;
};

const TAG_H = 16;   // tag height (px)
const TAG_GAP = 1;  // gap between stacked tags

/** "#rgb" / "#rrggbb" / "rgb(a)(…)" → [r, g, b] (null for anything else). */
function rgbOf(c: string): [number, number, number] | null {
  const h = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(c.trim());
  const m = /^rgba?\(([^)]+)\)$/.exec(c.trim());
  if (h) {
    const x = h[1].length === 3 ? h[1].replace(/./g, (d) => d + d) : h[1];
    const n = parseInt(x, 16);
    return [n >> 16, (n >> 8) & 255, n & 255];
  }
  if (m) {
    const [r, g, b] = m[1].split(",").map((x) => parseFloat(x));
    return [r, g, b];
  }
  return null;
}
/** Luma by the rule lightweight-charts uses for its own tags (0–255). */
const luma = ([r, g, b]: [number, number, number]) => 0.199 * r + 0.687 * g + 0.114 * b;

/** Text colour for a tag filled with `c`: of the two theme inks (--text-primary and --bg-panel, one dark and one light
 *  in either theme), the dark one on a light fill, the light one on a dark fill (luma rule of lightweight-charts). */
export function contrastText(c: string): string {
  const a = cssVar("--text-primary"), b = cssVar("--bg-panel");
  const ra = rgbOf(a), rb = rgbOf(b), rc = rgbOf(c);
  const [dark, light] = ra && rb && luma(ra) < luma(rb) ? [a, b] : [b, a];
  if (!rc) return light;
  return luma(rc) >= 160 ? dark : light;
}

/** DOM layer over the chart's right price axis, in both themes (the return type keeps null for older callers that
 *  test it). It draws (1) every registered series' last-value tag, de-overlapped per pane: tags that would collide are
 *  stacked with a 1 px gap, pushed back up from the pane's bottom edge when the stack runs out of room; and (2) while
 *  the crosshair is on (Normal mode; Track off hides it), the crosshair's price box in the accent colour with its time
 *  box stacked right above (below when the pane has no room above). The chart's own horizontal crosshair label is
 *  turned off; the time label at the bottom of the chart stays. Colours come from the theme tokens (--focus,
 *  --bg-panel, --text-primary), so dark and light both read right. Pointer events pass through. */
export function axisTags(chart: IChartApi, host: HTMLElement, o: { fmtTime: (x: Time) => string }): AxisTags | null {
  chart.applyOptions({ crosshair: { horzLine: { labelVisible: false } } });
  if (getComputedStyle(host).position === "static") host.style.position = "relative";
  const layer = el("div", { class: "ax-tags", style: { position: "absolute", left: "0", top: "0", zIndex: "4", pointerEvents: "none", overflow: "hidden" } });
  host.append(layer);
  const box = (extra: Record<string, string> = {}) => el("div", { style: {
    position: "absolute", height: `${TAG_H}px`, display: "flex", gap: `${TAG_GAP}px`, alignItems: "stretch", justifyContent: "flex-end",
    font: "11px/16px var(--stack-num)", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap", ...extra } });
  // Rows carry an inline display (flex), so [hidden] would not hide them: display none / flex instead.
  const shown = (row: HTMLElement, on: boolean) => { row.style.display = on ? "flex" : "none"; };
  const part = (extra: Record<string, string> = {}) => el("span", { style: { padding: "0 5px", borderRadius: "calc(3px * var(--r-on, 1))", boxSizing: "border-box", ...extra } });

  type Tag = { src: TagSource; row: HTMLElement; name: HTMLElement; price: HTMLElement };
  const srcs = new Map<unknown, Tag>();
  // Crosshair: time box above, price box below (accent fill); above the series tags.
  const xTime = part({ background: "color-mix(in srgb, var(--focus) 24%, var(--bg-panel))", border: "1px solid var(--focus)",
                       color: "var(--text-primary)", lineHeight: "14px", textAlign: "center" });
  const xPrice = part({ background: "var(--focus)", color: "var(--on-accent)", textAlign: "center" });
  const xTimeRow = box({ zIndex: "2" });
  const xPriceRow = box({ zIndex: "2" });
  xTimeRow.append(xTime);
  xPriceRow.append(xPrice);
  shown(xTimeRow, false);
  shown(xPriceRow, false);
  layer.append(xTimeRow, xPriceRow);
  let cross: { pane: number; y: number; time?: Time } | null = null;

  type Geo = { rw: number; right: number; panes: { top: number; height: number }[] };
  /** Chart geometry in the layer's coordinates (the layer covers the chart element). */
  const geometry = (): Geo => {
    const ce = chart.chartElement();
    const hr = host.getBoundingClientRect(), cr = ce.getBoundingClientRect();
    layer.style.left = `${cr.left - hr.left + host.scrollLeft}px`;
    layer.style.top = `${cr.top - hr.top + host.scrollTop}px`;
    layer.style.width = `${cr.width}px`;
    layer.style.height = `${cr.height}px`;
    let lw = 0, rw = 0;
    try { lw = chart.priceScale("left").width(); } catch { /* no left scale */ }
    try { rw = chart.priceScale("right").width(); } catch { /* no right scale */ }
    let acc = 0;
    const panes = chart.panes().map((p) => {
      const pe = p.getHTMLElement();
      const top = pe ? pe.getBoundingClientRect().top - cr.top : acc;
      const height = p.getHeight();
      acc = top + height + 1;
      return { top, height };
    });
    return { rw, right: cr.width - (lw + chart.timeScale().width() + rw), panes };
  };
  /** Row right-aligned on the axis' right edge, the price box at least as wide as the axis (a longer text grows left). */
  const place = (row: HTMLElement, g: Geo, y: number) => {
    row.style.right = `${g.right}px`;
    row.style.top = `${Math.round(y - TAG_H / 2)}px`;
    (row.lastElementChild as HTMLElement).style.minWidth = `${Math.max(0, g.rw)}px`;
  };
  const paneOf = (s: ISeriesApi<SeriesType>) => { try { return s.getPane().paneIndex(); } catch { return -1; } };
  // As the chart's own labels: the chart's localization formatter when it has one, else the series' price format.
  const fmt = (s: ISeriesApi<SeriesType>, price: number) => {
    const lf = chart.options().localization.priceFormatter;
    return lf ? lf(price as BarPrice) : s.priceFormatter().format(price);
  };

  const paintTags = (g: Geo) => {
    const byPane = new Map<number, { row: HTMLElement; y: number }[]>();
    for (const tag of srcs.values()) {
      const series = tag.src.series;
      let v: { price: number; color: string; title?: string } | null = null;
      try {
        if (series.options().visible !== false) {
          if (tag.src.value) v = tag.src.value();
          else {
            const d = series.lastValueData(false);
            v = d.noData ? null : { price: d.price, color: d.color };
          }
        }
      } catch { v = null; /* series already removed */ }
      const y = v ? series.priceToCoordinate(v.price) : null;
      const pane = paneOf(series);
      const pg = g.panes[pane];
      if (!v || y == null || !pg || !g.rw || y < -TAG_H / 2 || y > pg.height + TAG_H / 2) { shown(tag.row, false); continue; }
      const fg = contrastText(v.color);
      tag.price.textContent = fmt(series, v.price);
      Object.assign(tag.price.style, { background: v.color, color: fg });
      const title = v.title ?? tag.src.title;
      if (tag.name.textContent !== (title ?? "")) tag.name.textContent = title ?? "";
      Object.assign(tag.name.style, { background: v.color, color: fg, display: title ? "" : "none" });
      shown(tag.row, true);
      const list = byPane.get(pane) ?? [];
      list.push({ row: tag.row, y });
      byPane.set(pane, list);
    }
    // De-overlap per pane: sweep down (each tag at least one step below the previous), then back up from the bottom.
    const step = TAG_H + TAG_GAP, half = TAG_H / 2;
    for (const [pane, list] of byPane) {
      const H = g.panes[pane].height;
      list.sort((a, b) => a.y - b.y);
      list.forEach((it, i) => {
        it.y = Math.min(Math.max(it.y, half), H - half);
        if (i && it.y < list[i - 1].y + step) it.y = list[i - 1].y + step;
      });
      for (let i = list.length - 1; i >= 0; i--) {
        const lim = i === list.length - 1 ? H - half : list[i + 1].y - step;
        if (list[i].y > lim) list[i].y = lim;
      }
      for (const it of list) place(it.row, g, g.panes[pane].top + it.y);
    }
  };

  const paintCross = (g: Geo) => {
    const c = cross;
    const pg = c ? g.panes[c.pane] : undefined;
    // The price at the crosshair, from a tagged series of that pane (its scale and price format).
    const ser = c ? [...srcs.values()].map((x) => x.src.series).find((s) => paneOf(s) === c.pane) : undefined;
    const price = c && ser ? ser.coordinateToPrice(c.y) : null;
    if (!c || !pg || !ser || !g.rw || chart.options().crosshair.mode === 2 || price == null) {
      shown(xTimeRow, false);
      shown(xPriceRow, false);
      return;
    }
    const y = pg.top + c.y;
    xPrice.textContent = fmt(ser, price);
    place(xPriceRow, g, y);
    shown(xPriceRow, true);
    const tm = c.time !== undefined ? o.fmtTime(c.time) : "";
    shown(xTimeRow, !!tm);
    if (tm) {
      xTime.textContent = tm;
      const above = y - TAG_H - TAG_GAP;
      place(xTimeRow, g, above - TAG_H / 2 >= pg.top ? above : y + TAG_H + TAG_GAP);
    }
  };

  let frame = 0, dead = false;
  const paint = () => {
    frame = 0;
    if (dead) return;
    try {
      const g = geometry();
      paintTags(g);
      paintCross(g);
    } catch { /* chart removed between the frames */ }
  };
  // Two frames: the chart repaints (and re-scales the price axis) on its own next frame.
  const redraw = () => { if (!frame && !dead) frame = requestAnimationFrame(() => { frame = requestAnimationFrame(paint); }); };
  const onCross = (p: MouseEventParams<Time>) => {
    cross = p.point && p.paneIndex !== undefined ? { pane: p.paneIndex, y: p.point.y, time: p.time } : null;
    if (!dead) paintCross(geometry());
  };
  // Price-scale drags and wheel zoom move the tags without a chart event of their own.
  const onPointer = (e: PointerEvent) => { if (e.buttons) redraw(); };
  const ce = chart.chartElement();
  const ts = chart.timeScale();
  ts.subscribeVisibleLogicalRangeChange(redraw);
  ts.subscribeSizeChange(redraw);
  chart.subscribeCrosshairMove(onCross);
  ce.addEventListener("pointermove", onPointer, { passive: true });
  ce.addEventListener("pointerup", redraw);
  ce.addEventListener("wheel", redraw, { passive: true });
  ce.addEventListener("dblclick", redraw);
  const ro = new ResizeObserver(redraw);
  ro.observe(ce);

  return {
    add(src) {
      const name = part();
      const price = part({ textAlign: "right" });
      name.textContent = src.title ?? "";
      const row = box();
      row.append(name, price);
      shown(row, false);
      layer.insertBefore(row, xTimeRow);
      srcs.get(src.key ?? src.series)?.row.remove();
      srcs.set(src.key ?? src.series, { src, row, name, price });
      redraw();
    },
    remove(key) {
      srcs.get(key)?.row.remove();
      srcs.delete(key);
      redraw();
    },
    redraw,
    dispose() {
      dead = true;
      cancelAnimationFrame(frame);
      ro.disconnect();
      ce.removeEventListener("pointermove", onPointer);
      ce.removeEventListener("pointerup", redraw);
      ce.removeEventListener("wheel", redraw);
      ce.removeEventListener("dblclick", redraw);
      try {
        ts.unsubscribeVisibleLogicalRangeChange(redraw);
        ts.unsubscribeSizeChange(redraw);
        chart.unsubscribeCrosshairMove(onCross);
      } catch { /* chart already removed */ }
      srcs.clear();
      layer.remove();
    },
  };
}

// ---------------------------------------------------------------- library studies (studyregistry.ts, OB-3.1)

type RegKit = {
  line: (color: string, pane: number, title?: string, extra?: object) => ISeriesApi<SeriesType>;
  place: (k: string) => { pane: number; extra: object };
  levels: (s: ISeriesApi<SeriesType>, ...ps: number[]) => void;
  made: ISeriesApi<SeriesType>[];
  opts: StudiesOpts;
  /** Says whose series come next, and whose a series made directly is (study looks, hidden studies). */
  enter: (k: string) => void;
  own: (s: ISeriesApi<SeriesType>) => void;
};
type RegInputs = { high: Series; low: Series; close: Series; vol: Series | undefined; session: (string | number)[] | null };

const STUDY_COLOR: Record<StudyColor, () => string> = {
  accent: C.accent, blue: C.blue, up: C.up, down: C.down, grey: C.grey, violet: C.violet, magenta: C.magenta,
  teal: C.teal, orange: C.orange, yellow: C.yellow, pink: C.pink, cyan: C.cyan, white: C.white,
};

/** The registry studies named in `tails` that have no drawing code of their own (every non-builtin entry): one series per
 *  drawn output — line, dots (lineless point markers), step line, or a histogram coloured by sign — on the price pane
 *  or in the pane / over-price scale that `place` gives an oscillator, with the entry's reference levels on the first
 *  line. update() runs each study on warm-up + shown bars and draws the shown ones only. Bars without a real high/low
 *  (charts.ts fills both with the close) give the high-low studies nulls instead of a fake zero range. */
function registryStudies(chart: IChartApi, tails: string[], kit: RegKit) {
  const drawn = STUDIES.filter((s) => !s.builtin && s.compute && tails.includes(s.id)).map((s) => {
    kit.enter(s.id);
    const at = s.pane === "price" ? { pane: 0, extra: {} } : kit.place(s.id);
    const fmt = s.volumeScale ? { priceFormat: { type: "volume" } } : {};
    const outs = s.outputs.filter((o) => o.style !== "none");
    const series = outs.map((o, j) => ({
      o, api: addOutput(chart, kit, s, o, j, at, fmt),
      // A line coloured by side: its one-bar legs (and a bar that has just flipped) have no segment, so markers show them.
      dots: o.colorBy ? addDots(chart, kit, o, at, fmt) : null,
    }));
    // Reference levels on the first line, or on the histogram when the study has only one (CMF).
    const first = series.find((x) => x.o.style !== "histogram") ?? series[0];
    if (first && s.levels?.length) kit.levels(first.api, ...s.levels);
    return { s, p: paramsOf(tails, s.id), series, over: at.pane === 0 && s.pane !== "price" };
  });
  return {
    update(all: Bar[], W: number, x: RegInputs) {
      if (!drawn.length) return;
      const real = all.some((b) => b.high !== b.low);
      const none: Series = all.map(() => null);
      // The source's own high / low where the chart gives them (rawHigh / rawLow); else the drawn ones when the series
      // has any range at all (a close-only series has none: nulls, not a zero range).
      const raw = (r: number | null | undefined, v: number | null) => (r !== undefined ? r : real ? v : null);
      const high: Series = all.map((b, i) => raw(b.rawHigh, x.high[i]));
      const low: Series = all.map((b, i) => raw(b.rawLow, x.low[i]));
      const per = pivotPeriods(all.map((b) => (typeof b.time === "object" ? cmpKey(b.time) : b.time)), x.session);
      const o = kit.opts;
      const prev = W === 0 && per.keys.length && o.pivotRef && (per.unit === "day" || per.unit === "week") ? o.pivotRef(per.keys[0], per.unit) : null;
      const inputs = { high, low, close: x.close, volume: x.vol, keys: per.keys,
                       pivotStart: { prev, firstComplete: W === 0 && !!o.firstSessionComplete && x.session != null } };
      for (const d of drawn) {
        const out = d.s.compute!(inputs, d.p);
        for (const { o, api, dots } of d.series) {
          const vals = out[o.key] ?? none;
          if (o.style === "histogram") {
            const a = d.over ? 0.45 : 0.7;  // over the price: see-through
            const up = withAlpha(C.up(), a), dn = withAlpha(C.down(), a);
            api.setData(vals.flatMap((v, i) => (v == null || i < W ? [] : [{ time: all[i].time, value: v, color: v >= 0 ? up : dn }])));
          } else if (o.colorBy) {
            // Each point in the colour of its side; the segment k → k+1 is drawn in point k's colour (lightweight-
            // charts), so the point before a flip goes transparent: no connector between two legs. Points left with
            // no segment at all (one-bar legs, the bar that just flipped) go to the marker series.
            const by = out[o.colorBy] ?? none, up = C.up(), dn = C.down();
            const pts = vals.flatMap((v, i) => (v == null || i < W ? [] : [{ i, v, s: by[i] == null ? 0 : Math.sign(by[i] as number) }]));
            const { hide, dot } = legSegments(pts.map((q) => q.s));
            const col = (s: number) => (s >= 0 ? up : dn);
            api.setData(pts.map((q, k) => ({ time: all[q.i].time, value: q.v, color: hide[k] ? "transparent" : col(q.s) })));
            dots?.setData(pts.flatMap((q, k) => (dot[k] ? [{ time: all[q.i].time, value: q.v, color: col(q.s) }] : [])));
          } else api.setData(vals.flatMap((v, i) => (v == null || i < W ? [] : [{ time: all[i].time, value: v }])));
        }
      }
    },
  };
}

/** One output's series. The first drawn output carries the study's tag name; the others their own short tag, if any. */
function addOutput(chart: IChartApi, kit: RegKit, s: StudyEntry, o: StudyOutput, j: number,
                   at: { pane: number; extra: object }, fmt: object): ISeriesApi<SeriesType> {
  if (o.style === "histogram") {
    const h = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, ...fmt, ...at.extra }, at.pane);
    kit.made.push(h);
    kit.own(h);
    return h;
  }
  const title = o.tag ? t(...o.tag) : j === 0 ? s.tag : "";
  const style = o.style === "dots" ? { lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 1.5 }
    : o.style === "step" ? { lineType: 1 } : {};
  return kit.line(STUDY_COLOR[o.color](), at.pane, title,
    { ...(o.width ? { lineWidth: o.width } : {}), ...(o.dashed ? { lineStyle: 2 } : {}), ...style, ...fmt, ...at.extra });
}

/** Lineless point markers for the points of a side-coloured line that have no segment (no axis tag: the line has it). */
function addDots(chart: IChartApi, kit: RegKit, o: StudyOutput, at: { pane: number; extra: object }, fmt: object): ISeriesApi<SeriesType> {
  const d = chart.addSeries(LineSeries, { color: STUDY_COLOR[o.color](), lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2,
                                          priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, ...fmt, ...at.extra }, at.pane);
  kit.made.push(d);
  kit.own(d);
  return d;
}

/** A business-day time object as an ISO date (the pivot periods read dates as text). */
const cmpKey = (x: { year: number; month: number; day: number }) =>
  `${x.year}-${String(x.month).padStart(2, "0")}-${String(x.day).padStart(2, "0")}`;
