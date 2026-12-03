// Chart defaults (⚙ → Chart defaults…, chartdlg.ts): one object in pbb.chart.defaults, read by CHART, SERIES, MTF, CGRID and
// the drawing tools. An older saved object reads with the new keys at their defaults (fast / slow / bands included).
import { load, save } from "../state";

export interface EventPrefs { earnings: boolean; dividends: boolean; splits: boolean; ratings: boolean; filings: boolean; insiders: boolean; macro: boolean }

export const DEFAULT_CHART = {
  // Chart content
  volume: true, ratio: true, vap: false,
  // Data range: initial period per bar size
  period: "1Y", periodW: "5Y", periodM: "MAX", period1D: "1MIN", period3D: "5MIN",
  // Moving averages
  fast: 50, slow: 200, mas: "", maOn: false, volumePeriod: 20,
  // Display
  grid: true, gridV: true, gridH: true, crosshair: "normal", watermark: false, bandChart: false,
  // Intraday display
  ext: false, tz: "settings",
  // Styles & colours
  style: "MTN", lineColor: "", areaColor: "", upColor: "", downColor: "", lineWidth: 1,
  // Toolbar controls
  tbPeriods: "1D,3D,1M,6M,YTD,1Y,5Y,MAX", tbTypes: true, tbTable: true, tbRelated: true, tbAdd: true, tbEdit: true, plotTools: true,
  // Annotations
  drawings: false, drawMagnet: false, persistTool: false, trendColor: "", drawWidth: 1, drawDash: 0, axisLine: false, extHline: true, regN: 2,
  annualized: true, timeSpan: true, fibShade: true, fibValues: true, fibFont: "M", bandColor: "#9aabbd", deviations: 2, bands: "",
  // Events
  events: false, news: false, evTypes: { earnings: true, dividends: true, splits: true, ratings: true, filings: true, insiders: false, macro: true } as EventPrefs,
  eventStyle: "floating" as "floating" | "axis",
  // Distribution
  vapBins: 24, retHist: false, retBins: 20, distProfile: false, distBins: 24,
  // Chart interactions
  tooltips: true, magnet: false, track: false, wheelZoom: true, dragPan: true,
  // Axes
  priceLine: true, scale: "N", axisSide: "right", marginTop: 8, marginBottom: 8, lastTags: true, invertScale: false,
  // Legend
  foldLegend: false, legendPos: "TL", showStats: true, showChange: false, showDate: true,
};
export type ChartDefaults = typeof DEFAULT_CHART;

export const chartDefaults = (): ChartDefaults => {
  const own = load<Partial<ChartDefaults>>("pbb.chart.defaults", {});
  return { ...DEFAULT_CHART, ...own, evTypes: { ...DEFAULT_CHART.evTypes, ...(own.evTypes ?? {}) } };
};
export const saveChartDefaults = (d: Partial<ChartDefaults>) => save("pbb.chart.defaults", { ...chartDefaults(), ...d });

/** The averages of a chart without a MAS: tail, as that tail writes them. */
export const defaultMas = (d: ChartDefaults = chartDefaults()) => d.mas || `${d.fast}S,${d.slow}S`;
/** Band factors of the average & deviation lines. */
export const defaultBands = (d: ChartDefaults = chartDefaults()): number[] => {
  const own = d.bands.split(",").map(Number).filter((n) => Number.isFinite(n) && n > 0 && n <= 6);
  return own.length ? own.slice(0, 4) : d.deviations >= 2 ? [1, 2] : [1];
};
