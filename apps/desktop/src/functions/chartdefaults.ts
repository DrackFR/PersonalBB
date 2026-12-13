// Chart defaults (⚙ → Chart defaults…, chartdlg.ts): one object in pbb.chart.defaults, read by CHART, SERIES, MTF, CGRID and
// the drawing tools. An older saved object reads with the new keys at their defaults (fast / slow / bands included).
import { load, save } from "../state";

export interface EventPrefs { earnings: boolean; dividends: boolean; splits: boolean; ratings: boolean; filings: boolean; insiders: boolean; macro: boolean }

export const DEFAULT_CHART = {
  // Chart content
  volume: true, ratio: true, vap: false, intraVolume: true, hidePost: true,
  commodityVolume: "oi", equityExtra: "", optionExtra: "", indexExtra: "", commodityExtra: "",
  // Data range: initial period per bar size
  includeToday: true, roll: false, skipHolidays: true, intraDays: 3, intraMinutes: 10, scrolling: false, dataPoints: 120,
  period: "1Y", periodW: "5Y", periodM: "MAX", period1D: "1MIN", period3D: "5MIN",
  // Moving averages
  fast: 50, slow: 200, mas: "", maOn: false, volumePeriod: 15, intraMas: "5S,10S,15S", intraVolumePeriod: 5,
  // Display
  titleTrack: false, minorGrid: false, persistTable: true, candleBorder: "", barWidth: "wide", grid: true, gridV: true, gridH: true, crosshair: "normal", watermark: false, bandChart: false,
  // Intraday display
  multiSession: true, intraStyle: "BARS", sessionLines: true, minPriceRange: 5, scrunch: 30, sliding: 30,
  movement: true, prevLine: true, marketLine: false, ext: false, tz: "settings",
  // Styles & colours
  taStyle: "BARS", points: "", thickZoom: true, customCandles: false, customBars: false, volumeMode: "",
  moveUp: "#000080", moveDown: "#0000ff", style: "MTN", lineColor: "", areaColor: "", upColor: "", downColor: "", lineWidth: 1,
  // Toolbar controls
  showZoom: true, showTrack: true, showNews: true, toolbarFont: "M", newsLP: true, autoToolbar: false, autoToolbarLP: false,
  barButton: false, candleButton: false, bandButton: false, haButton: false, pageTable: false,
  tbPeriods: "1D,3D,1M,6M,YTD,1Y,5Y,MAX", tbTypes: true, tbTable: true, tbRelated: true, tbAdd: true, tbEdit: true, plotTools: true,
  // Annotations
  drawings: false, drawMagnet: true, persistTool: false, trendColor: "#ffffff", drawWidth: 1, drawDash: 0, axisLine: true, extHline: false, regN: 2,
  drawTips: true, likePeriods: false, rotateTrend: true, drawPan: true, ghost: false, fibAll: false, arcBase: true,
  annualized: true, timeSpan: false, fibShade: true, fibValues: true, fibFont: "M", bandColor: "#9aabbd", deviations: 2, bands: "",
  // Events
  eventSize: "L", collision: "#000000", events: false, news: false, evTypes: { earnings: true, dividends: true, splits: true, ratings: true, filings: true, insiders: false, macro: true } as EventPrefs,
  eventStyle: "floating" as "floating" | "axis",
  // Distribution
  distLayout: "overlay", distTable: true, vapScale: false, vapBins: 24, retHist: false, retBins: 20, distProfile: false, distBins: 24,
  // Chart interactions
  autoPan: true, tooltips: true, magnet: false, track: false, wheelZoom: true, dragPan: true,
  // Axes
  axisFont: "M", moreLabels: false, annotationTag: false, decimals: "", axisSecurity: "", normalization: "LAX",
  multiScale: "range", saveCompression: false, priceLine: true, scale: "N" as "N" | "LOG" | "PCT", axisSide: "right", marginTop: 8, marginBottom: 8, lastTags: true, invertScale: false,
  // Legend
  hideLegend: false, autoLegend: true, alignDecimals: true, legendFont: "M", intraPos: "", multiPos: "",
  securityDisplay: "", annotationValues: true, trackEvents: true, defaultHeadings: true, securityLabel: false, periodLabel: false, sessionLabel: false,
  foldLegend: false, legendPos: "", showStats: true, showChange: false, showDate: true,
};
export type ChartDefaults = typeof DEFAULT_CHART;

export const chartDefaults = (): ChartDefaults => {
  const own = load<Partial<ChartDefaults>>("pbb.chart.defaults", {});
  return { ...DEFAULT_CHART, normalization: load("pbb.vsmode", DEFAULT_CHART.normalization), ...own, evTypes: { ...DEFAULT_CHART.evTypes, ...(own.evTypes ?? {}) } };
};
export const saveChartDefaults = (d: Partial<ChartDefaults>) => save("pbb.chart.defaults", { ...chartDefaults(), ...d });

/** The averages of a chart without a MAS: tail, as that tail writes them. */
export const defaultMas = (d: ChartDefaults = chartDefaults(), intraday = false) => intraday ? d.intraMas : d.mas || `${d.fast}S,100S,${d.slow}S`;
/** Band factors of the average & deviation lines. */
export const defaultBands = (d: ChartDefaults = chartDefaults()): number[] => {
  const own = d.bands.split(",").map(Number).filter((n) => Number.isFinite(n) && n > 0 && n <= 6);
  return own.length ? own.slice(0, 4) : d.deviations >= 2 ? [1, 2] : [1];
};
