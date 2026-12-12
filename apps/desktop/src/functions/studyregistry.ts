// Study registry (OB-3.2): one definition per chart study — id (the CHART tail token, also the id persisted in saved
// layouts and command lines), pt/en name and description, parameters with bounds and defaults, outputs (where they are
// drawn and how), warm-up length, the original definition it follows and how ALGO's (LEAN) version differs — plus the
// pure computation. CHART's study popover and drawing read it (studies.ts: the 13 original studies keep their own
// drawing code and are marked builtin; every other entry is drawn generically from its outputs). It holds no DOM and
// no chart code, so W columns, TSCR, SALT, ASK and FLDS can read it too (studyCatalogue() is the plain-JSON form; the
// worker's twin is techind.STUDIES, checked against it through the golden fixture).
//
// Ids are persisted (panel layouts store the tails): never rename one; add new ids instead.
import {
  accDist, adx, aroon, atr, bollinger, chaikinOsc, cci, cmf, donchian, ema, envelope, ichimoku, kama, keltner, kst, macd, mfi, obv,
  pivots, ppo, psar, roc, rsi, sma, stochRsi, stochastic, supertrend, trix, vortex, vwap, williamsR, type PivotStart, type Series,
} from "./indicators";

/** Colour roles; studies.ts maps them to the chart palette of the active theme. */
export type StudyColor = "accent" | "blue" | "up" | "down" | "grey" | "violet" | "magenta" | "teal" | "orange" | "yellow" | "pink" | "cyan" | "white";

export type StudyParam = {
  key: string;
  pt: string;
  en: string;
  def: number;
  min: number;
  max: number;
  /** Whole numbers only (periods). */
  int: boolean;
};

export type StudyOutput = {
  key: string;
  pt: string;
  en: string;
  /** line / dots (PSAR) / histogram (coloured by sign) / step (levels that hold for a period); none = data only. */
  style: "line" | "dots" | "histogram" | "step" | "none";
  color: StudyColor;
  width?: 1 | 2;
  dashed?: boolean;
  /** Colour each point by the sign of another output (up colour above 0, down colour below), with no connector where
   *  the sign flips (Supertrend's legs). lightweight-charts bridges whitespace points, so nulls cannot break a line. */
  colorBy?: string;
  /** Null on some bars by design even after the warm-up (Supertrend legs): left out of the warm-up check. */
  sparse?: boolean;
  /** Short name for the axis tag ([pt, en]); none: the tag shows only the value. */
  tag?: [string, string];
};

export type StudyInputs = {
  high: Series;
  low: Series;
  close: Series;
  /** Undefined when the series has no volume: the volume studies then give nulls, never zeros. */
  volume?: Series;
  /** Period of each bar for the pivots (pivotKeys); null: every bar its own period. */
  keys?: (string | number)[] | null;
  /** How the data starts for the pivots (indicators.ts PivotStart): the previous period's high/low/close and/or "the
   *  first bar opens its period". Without it the first period counts as cut by the start of the data. */
  pivotStart?: PivotStart;
};

export type StudyEntry = {
  /** CHART tail token and persisted id. */
  id: string;
  label: string;
  labelEn?: string;
  /** One-line description with the default parameters (popover, ASK). */
  pt: string;
  en: string;
  /** Short name on the first output's axis tag. */
  tag: string;
  group: "overlay" | "osc";
  pane: "price" | "own";
  needs: { hlc: boolean; volume: boolean };
  params: StudyParam[];
  outputs: StudyOutput[];
  /** Horizontal reference levels of an oscillator pane. */
  levels?: number[];
  /** Values in volume units (A/D, Chaikin osc., OBV): compact number format. */
  volumeScale?: boolean;
  /** Index of the first value of every non-sparse output on a series without gaps (= bars of history consumed); null
   *  when it depends on the calendar (pivots: the second full period) or on another source (GARCH). */
  warmup: (p: Record<string, number>) => number | null;
  /** The definition followed (author, year) and the conventions chosen where the literature differs (English: a
   *  reference note for ASK / FLDS, not UI text). */
  ref: string;
  /** How ALGO's LEAN indicator of the same name differs (or null when ALGO has none). */
  algo: string | null;
  /** techind.py function computing it in the worker (decision D3), or null. */
  py: string | null;
  /** Drawn by studies.ts's own code (the original 13). */
  builtin?: boolean;
  compute?: (x: StudyInputs, p: Record<string, number>) => Record<string, Series>;
};

const P = (key: string, pt: string, en: string, def: number, min: number, max: number, int = true): StudyParam =>
  ({ key, pt, en, def, min, max, int });
const N = (def: number, min = 1, max = 500): StudyParam => P("n", "Períodos", "Periods", def, min, max);
const O = (key: string, pt: string, en: string, style: StudyOutput["style"], color: StudyColor, extra: Partial<StudyOutput> = {}): StudyOutput =>
  ({ key, pt, en, style, color, ...extra });
const HLC = { hlc: true, volume: false }, CLOSE = { hlc: false, volume: false }, VOL = { hlc: true, volume: true };
const PIVOT_OUTS = (sup: StudyColor, res: StudyColor): StudyOutput[] => [
  O("p", "Pivô", "Pivot", "step", "accent", { tag: ["P", "P"] }),
  O("r1", "R1", "R1", "step", res, { tag: ["R1", "R1"], dashed: true }), O("r2", "R2", "R2", "step", res, { tag: ["R2", "R2"], dashed: true }),
  O("r3", "R3", "R3", "step", res, { tag: ["R3", "R3"], dashed: true }),
  O("s1", "S1", "S1", "step", sup, { tag: ["S1", "S1"], dashed: true }), O("s2", "S2", "S2", "step", sup, { tag: ["S2", "S2"], dashed: true }),
  O("s3", "S3", "S3", "step", sup, { tag: ["S3", "S3"], dashed: true }),
];
const LEVELS_PIVOT = "Levels from the previous period (StockCharts' convention): intraday bars under 30 minutes = previous trading day; "
  + "30-minute and longer intraday bars = previous week; daily = previous month; weekly and monthly = previous year (a week belongs to "
  + "the year of its Thursday). The first period in the data is a reference only when the chart says it is complete (intraday data "
  + "from a session open) or gives the period before it (the previous daily bar)";

/** Every study, in popover order inside each group. */
export const STUDIES: StudyEntry[] = [
  // ---- the original 13 (drawn by studies.ts's own code; params = its STUDY_DEFS)
  { id: "MA", label: "MA", pt: "Médias móveis simples 20 / 50 / 200", en: "Simple moving averages 20 / 50 / 200", tag: "MA",
    group: "overlay", pane: "price", needs: CLOSE, builtin: true,
    params: [P("n1", "Média 1", "Average 1", 20, 1, 1000), P("n2", "Média 2", "Average 2", 50, 1, 1000), P("n3", "Média 3", "Average 3", 200, 1, 1000)],
    outputs: [O("n1", "MA 1", "MA 1", "line", "accent"), O("n2", "MA 2", "MA 2", "line", "blue"), O("n3", "MA 3", "MA 3", "line", "magenta")],
    warmup: (p) => Math.max(p.n1, p.n2, p.n3) - 1, ref: "Arithmetic mean of n closes", algo: "SMA: same", py: "sma",
    compute: (x, p) => ({ n1: sma(x.close, p.n1), n2: sma(x.close, p.n2), n3: sma(x.close, p.n3) }) },
  { id: "EMA", label: "EMA", pt: "Médias móveis exponenciais 9 / 21", en: "Exponential moving averages 9 / 21", tag: "EMA",
    group: "overlay", pane: "price", needs: CLOSE, builtin: true,
    params: [P("n1", "Média 1", "Average 1", 9, 1, 1000), P("n2", "Média 2", "Average 2", 21, 1, 1000)],
    outputs: [O("n1", "EMA 1", "EMA 1", "line", "teal"), O("n2", "EMA 2", "EMA 2", "line", "orange")],
    warmup: (p) => Math.max(p.n1, p.n2) - 1, ref: "k = 2/(n+1), seeded with the SMA of the first n",
    algo: "LEAN seeds with the first value (not the SMA): differs over the first ~3n bars", py: "ema",
    compute: (x, p) => ({ n1: ema(x.close, p.n1), n2: ema(x.close, p.n2) }) },
  { id: "BB", label: "BB", pt: "Bandas de Bollinger (20, 2σ)", en: "Bollinger bands (20, 2σ)", tag: "BB",
    group: "overlay", pane: "price", needs: CLOSE, builtin: true,
    params: [N(20, 2), P("k", "Desvios", "Std devs", 2, 0.1, 10, false)],
    outputs: [O("mid", "Média", "Middle", "line", "grey", { dashed: true }), O("upper", "Superior", "Upper", "line", "grey"), O("lower", "Inferior", "Lower", "line", "grey")],
    warmup: (p) => p.n - 1, ref: "Bollinger: SMA(n) ± k·population σ", algo: "BB: same (population σ)", py: "bollinger",
    compute: (x, p) => bollinger(x.close, p.n, p.k) },
  { id: "VWAP", label: "VWAP", pt: "Preço médio ponderado por volume (intraday: do dia; diário: 20 barras)",
    en: "Volume-weighted average price (intraday: session; daily: 20 bars)", tag: "VWAP",
    group: "overlay", pane: "price", needs: VOL, builtin: true, params: [N(20)],
    outputs: [O("vwap", "VWAP", "VWAP", "line", "yellow", { width: 2 })],
    warmup: (p) => p.n - 1, ref: "Volume-weighted typical price; intraday restarts every session",
    algo: "LEAN VWAP: rolling window; without volume it returns the typical price (here: null)", py: null,
    compute: (x, p) => ({ vwap: vwap(x.high, x.low, x.close, x.volume, null, p.n) }) },
  { id: "ICHI", label: "Ichimoku", pt: "Ichimoku 9/26/52: tenkan, kijun, nuvem (26 à frente) e chikou",
    en: "Ichimoku 9/26/52: tenkan, kijun, cloud (26 ahead) and chikou", tag: "Ichimoku",
    group: "overlay", pane: "price", needs: HLC, builtin: true,
    params: [P("tenkan", "Tenkan", "Tenkan", 9, 1, 500), P("kijun", "Kijun", "Kijun", 26, 1, 500), P("senkou", "Senkou B", "Senkou B", 52, 1, 500)],
    outputs: [O("tenkan", "Tenkan", "Tenkan", "line", "blue"), O("kijun", "Kijun", "Kijun", "line", "pink"),
              O("senkouA", "Senkou A", "Senkou A", "line", "up"), O("senkouB", "Senkou B", "Senkou B", "line", "down"),
              O("chikou", "Chikou", "Chikou", "line", "grey")],
    warmup: (p) => Math.max(p.tenkan, p.kijun, p.senkou) - 1, ref: "Hosoda: midpoints of the 9/26/52-bar ranges, cloud 26 bars ahead",
    algo: null, py: null,
    compute: (x, p) => { const r = ichimoku(x.high, x.low, x.close, p.tenkan, p.kijun, p.senkou);
      return { tenkan: r.tenkan, kijun: r.kijun, senkouA: r.senkouA, senkouB: r.senkouB, chikou: r.chikou }; } },
  { id: "VAP", label: "VAP", pt: "Volume por preço das barras visíveis (POC e área de valor 70%)",
    en: "Volume at price of the visible bars (POC and 70% value area)", tag: "VAP",
    group: "overlay", pane: "price", needs: VOL, builtin: true, params: [P("bins", "Faixas", "Rows", 24, 4, 200)],
    outputs: [], warmup: () => 0, ref: "Volume profile: each bar's volume spread over its range", algo: null, py: null },
  { id: "GARCH", label: "Bandas GARCH", labelEn: "GARCH bands", pt: "Bandas de vol GARCH(1,1): fech. anterior × (1 ± z·σ/√252), z = 1 e 2 (só diário)",
    en: "GARCH(1,1) vol bands: previous close × (1 ± z·σ/√252), z = 1 and 2 (daily only)", tag: "GARCH",
    group: "overlay", pane: "price", needs: CLOSE, builtin: true,
    params: [P("z1", "z 1", "z 1", 1, 0.1, 5, false), P("z2", "z 2", "z 2", 2, 0.1, 5, false)],
    outputs: [], warmup: () => null, ref: "The worker's GARCH(1,1) fit (/api/garch, garch.py)", algo: null, py: null },
  { id: "RSI", label: "IFR", labelEn: "RSI", pt: "IFR / RSI 14 (Wilder), níveis 70 / 30", en: "RSI 14 (Wilder), levels 70 / 30", tag: "RSI",
    group: "osc", pane: "own", needs: CLOSE, builtin: true, params: [N(14, 2)], levels: [70, 30],
    outputs: [O("rsi", "IFR", "RSI", "line", "violet")], warmup: (p) => p.n, ref: "Wilder 1978, Wilder averages",
    algo: "RSI: same; a window with no gain and no loss is 50 here (LEAN: 100)", py: "rsi",
    compute: (x, p) => ({ rsi: rsi(x.close, p.n) }) },
  { id: "MACD", label: "MACD", pt: "MACD 12/26/9: linha, sinal e histograma", en: "MACD 12/26/9: line, signal and histogram", tag: "MACD",
    group: "osc", pane: "own", needs: CLOSE, builtin: true,
    params: [P("fast", "Rápida", "Fast", 12, 1, 500), P("slow", "Lenta", "Slow", 26, 2, 500), P("signal", "Sinal", "Signal", 9, 1, 500)],
    outputs: [O("hist", "Histograma", "Histogram", "histogram", "grey"), O("macd", "MACD", "MACD", "line", "blue"), O("signal", "Sinal", "Signal", "line", "accent")],
    warmup: (p) => Math.max(p.fast, p.slow) + p.signal - 2, ref: "Appel: EMA(12) − EMA(26), signal EMA(9)",
    algo: "LEAN MACD seeds its EMAs with the first value", py: "macd",
    compute: (x, p) => macd(x.close, p.fast, p.slow, p.signal) },
  { id: "STOCH", label: "Estoc.", labelEn: "Stoch.", pt: "Estocástico lento 14/3/3, níveis 80 / 20", en: "Slow stochastic 14/3/3, levels 80 / 20", tag: "Stoch",
    group: "osc", pane: "own", needs: HLC, builtin: true,
    params: [P("k", "%K", "%K", 14, 1, 500), P("d", "%D", "%D", 3, 1, 100), P("smooth", "Suavização", "Smoothing", 3, 1, 100)], levels: [80, 20],
    outputs: [O("k", "%K", "%K", "line", "blue"), O("d", "%D", "%D", "line", "accent")],
    warmup: (p) => p.k + p.smooth + p.d - 3, ref: "Lane: slow stochastic",
    algo: "LEAN STO: a window without range gives 0 (here: null)", py: null,
    compute: (x, p) => stochastic(x.high, x.low, x.close, p.k, p.d, p.smooth) },
  { id: "ADX", label: "ADX", pt: "ADX 14 com +DI / −DI (força da tendência)", en: "ADX 14 with +DI / −DI (trend strength)", tag: "ADX",
    group: "osc", pane: "own", needs: HLC, builtin: true, params: [N(14, 2)],
    outputs: [O("adx", "ADX", "ADX", "line", "white", { width: 2 }), O("plus", "+DI", "+DI", "line", "up"), O("minus", "−DI", "−DI", "line", "down")],
    warmup: (p) => 2 * p.n - 1, ref: "Wilder 1978: DMI/ADX with Wilder sums",
    algo: "LEAN ADX returns partial DX averages during the warm-up (here: null until 2n−1)", py: null,
    compute: (x, p) => adx(x.high, x.low, x.close, p.n) },
  { id: "ATR", label: "ATR", pt: "Amplitude média verdadeira 14 (Wilder)", en: "Average true range 14 (Wilder)", tag: "ATR",
    group: "osc", pane: "own", needs: HLC, builtin: true, params: [N(14)],
    outputs: [O("atr", "ATR", "ATR", "line", "orange")], warmup: (p) => p.n - 1, ref: "Wilder 1978", algo: "ATR: same (Wilder)", py: "atr",
    compute: (x, p) => ({ atr: atr(x.high, x.low, x.close, p.n) }) },
  { id: "OBV", label: "OBV", pt: "Saldo de volume (on-balance volume)", en: "On-balance volume", tag: "OBV",
    group: "osc", pane: "own", needs: VOL, builtin: true, params: [], volumeScale: true,
    outputs: [O("obv", "OBV", "OBV", "line", "cyan")], warmup: () => 0, ref: "Granville 1963",
    algo: "LEAN OBV starts at the first bar's volume (here: 0): same shape, shifted level", py: null,
    compute: (x) => ({ obv: obv(x.close, x.volume) }) },

  // ---- library (OB-3.1), drawn generically by studies.ts
  { id: "KC", label: "Keltner", pt: "Canais de Keltner: EMA 20 ± 2 × ATR 10", en: "Keltner channels: EMA 20 ± 2 × ATR 10", tag: "KC",
    group: "overlay", pane: "price", needs: HLC,
    params: [N(20), P("atrN", "Períodos ATR", "ATR periods", 10, 1, 500), P("k", "Múltiplo do ATR", "ATR multiple", 2, 0.1, 10, false)],
    outputs: [O("upper", "Superior", "Upper", "line", "teal"), O("mid", "Média", "Middle", "line", "teal", { dashed: true }), O("lower", "Inferior", "Lower", "line", "teal")],
    warmup: (p) => Math.max(p.n, p.atrN) - 1,
    ref: "StockCharts / Linda Raschke: EMA(20) ± 2·Wilder ATR(10) (not Chester Keltner's 1960 original: 10-day SMA of the typical price ± the 10-day average of H − L)",
    algo: "LEAN KeltnerChannels: SIMPLE average(20) ± 1.5 × ATR(20) smoothed with a simple average", py: "keltner",
    compute: (x, p) => keltner(x.high, x.low, x.close, p.n, p.atrN, p.k) },
  { id: "DC", label: "Donchian", pt: "Canal de Donchian: máxima e mínima de 20 barras e o meio", en: "Donchian channel: 20-bar high and low and the middle", tag: "DC",
    group: "overlay", pane: "price", needs: HLC, params: [N(20)],
    outputs: [O("upper", "Superior", "Upper", "line", "blue"), O("mid", "Meio", "Middle", "line", "blue", { dashed: true }), O("lower", "Inferior", "Lower", "line", "blue")],
    warmup: (p) => p.n - 1, ref: "Donchian: n-bar high/low including the current bar",
    algo: "LEAN DonchianChannel: same (current value = middle)", py: "donchian",
    compute: (x, p) => donchian(x.high, x.low, p.n) },
  { id: "MAE", label: "Envelope", pt: "Envelope de média móvel: MM 20 ± 2,5 %", en: "Moving-average envelope: MA 20 ± 2.5 %", tag: "MAE",
    group: "overlay", pane: "price", needs: CLOSE,
    params: [N(20), P("pct", "Distância (%)", "Distance (%)", 2.5, 0.1, 50, false)],
    outputs: [O("upper", "Superior", "Upper", "line", "violet"), O("mid", "Média", "Middle", "line", "violet", { dashed: true }), O("lower", "Inferior", "Lower", "line", "violet")],
    warmup: (p) => p.n - 1, ref: "Moving-average envelope (Bloomberg MAE): SMA(n) × (1 ± pct/100)",
    algo: "LEAN has no envelope indicator: SMA(n) scaled by 1 ± pct/100", py: "envelope",
    compute: (x, p) => envelope(x.close, p.n, p.pct) },
  { id: "SUPERT", label: "Supertrend", pt: "Supertrend 10, 3 × ATR: verde em alta, vermelho em baixa", en: "Supertrend 10, 3 × ATR: green up, red down", tag: "ST",
    group: "overlay", pane: "price", needs: HLC,
    params: [N(10), P("mult", "Múltiplo do ATR", "ATR multiple", 3, 0.1, 20, false)],
    outputs: [O("line", "Supertrend", "Supertrend", "line", "up", { width: 2, colorBy: "trend" }),
              O("up", "Alta", "Up", "none", "up", { sparse: true }), O("down", "Baixa", "Down", "none", "down", { sparse: true }),
              O("trend", "Tendência (+1/−1)", "Trend (+1/−1)", "none", "grey")],
    warmup: (p) => p.n - 1, ref: "Olivier Seban; the usual (TradingView) form: bands (H+L)/2 ± m·Wilder ATR(n), first bar counted as a down trend",
    algo: null, py: "supertrend",
    compute: (x, p) => supertrend(x.high, x.low, x.close, p.n, p.mult) },
  { id: "PSAR", label: "SAR parabólico", labelEn: "Parabolic SAR", pt: "SAR parabólico de Wilder, passo 0,02 até 0,20", en: "Wilder's parabolic SAR, step 0.02 up to 0.20", tag: "SAR",
    group: "overlay", pane: "price", needs: HLC,
    params: [P("step", "Passo", "Step", 0.02, 0.001, 0.5, false), P("max", "Máximo", "Maximum", 0.2, 0.01, 1, false)],
    outputs: [O("sar", "SAR", "SAR", "dots", "orange"), O("trend", "Tendência (+1/−1)", "Trend (+1/−1)", "none", "grey")],
    warmup: () => 1, ref: "Wilder 1978 with TA-Lib's start (direction from the first bar's −DM; the SAR kept outside the two previous bars); a step above the maximum is cut to the maximum, as TA-Lib does",
    algo: null, py: "psar",
    compute: (x, p) => psar(x.high, x.low, p.step, p.max) },
  { id: "KAMA", label: "KAMA", pt: "Média adaptativa de Kaufman 10 (2 / 30)", en: "Kaufman adaptive moving average 10 (2 / 30)", tag: "KAMA",
    group: "overlay", pane: "price", needs: CLOSE,
    params: [N(10), P("fast", "Rápida", "Fast", 2, 1, 100), P("slow", "Lenta", "Slow", 30, 2, 500)],
    outputs: [O("kama", "KAMA", "KAMA", "line", "yellow", { width: 2 })],
    warmup: (p) => p.n, ref: "Kaufman 1995: n-bar efficiency ratio, SC = (ER·(2/3 − 2/31) + 2/31)², seeded with the previous close (TA-Lib). A window with no move at all (0/0, undefined in Kaufman) takes ER 0, the slowest constant; TA-Lib takes ER 1 there, so the two differ after a flat window",
    algo: null, py: "kama",
    compute: (x, p) => ({ kama: kama(x.close, p.n, p.fast, p.slow) }) },
  { id: "PIVOT", label: "Pivôs", labelEn: "Pivots", pt: "Pivôs clássicos P, R1–R3, S1–S3 do período anterior", en: "Classic pivots P, R1–R3, S1–S3 from the previous period", tag: "P",
    group: "overlay", pane: "price", needs: HLC, params: [], outputs: PIVOT_OUTS("up", "down"), warmup: () => null,
    ref: `Floor pivots: P = (H+L+C)/3, R1 = 2P − L, S1 = 2P − H, R2/S2 = P ± (H − L), R3 = H + 2(P − L), S3 = L − 2(H − P). ${LEVELS_PIVOT}`,
    algo: null, py: "pivots",
    compute: (x) => pivots(x.high, x.low, x.close, x.keys ?? null, false, x.pivotStart ?? {}) },
  { id: "FIBPIV", label: "Pivôs Fib.", labelEn: "Fib. pivots", pt: "Pivôs de Fibonacci: P ± 0,382 / 0,618 / 1 × amplitude anterior",
    en: "Fibonacci pivots: P ± 0.382 / 0.618 / 1 × previous range", tag: "P",
    group: "overlay", pane: "price", needs: HLC, params: [], outputs: PIVOT_OUTS("teal", "magenta"), warmup: () => null,
    ref: `P = (H+L+C)/3; R/S = P ± 0.382, 0.618 and 1.000 × (H − L). ${LEVELS_PIVOT}`, algo: null, py: "pivots",
    compute: (x) => pivots(x.high, x.low, x.close, x.keys ?? null, true, x.pivotStart ?? {}) },
  { id: "CCI", label: "CCI", pt: "Commodity Channel Index 20, níveis ±100", en: "Commodity Channel Index 20, levels ±100", tag: "CCI",
    group: "osc", pane: "own", needs: HLC, params: [N(20, 2), P("c", "Constante", "Constant", 0.015, 0.001, 1, false)], levels: [100, -100],
    outputs: [O("cci", "CCI", "CCI", "line", "teal")], warmup: (p) => p.n - 1,
    ref: "Lambert 1980: (TP − SMA(TP)) / (0.015 × mean absolute deviation around that SMA)",
    algo: "LEAN CommodityChannelIndex: same; a window without deviation gives 0 (here: null) and it has partial values before n bars", py: "cci",
    compute: (x, p) => ({ cci: cci(x.high, x.low, x.close, p.n, p.c) }) },
  { id: "WILLR", label: "Williams %R", pt: "Williams %R 14, níveis −20 / −80", en: "Williams %R 14, levels −20 / −80", tag: "%R",
    group: "osc", pane: "own", needs: HLC, params: [N(14)], levels: [-20, -80],
    outputs: [O("wr", "%R", "%R", "line", "violet")], warmup: (p) => p.n - 1, ref: "Larry Williams: −100 × (HH − C)/(HH − LL)",
    algo: "LEAN WilliamsPercentR: same; a window without range gives 0 (here: null)", py: "williams_r",
    compute: (x, p) => ({ wr: williamsR(x.high, x.low, x.close, p.n) }) },
  { id: "MFI", label: "MFI", pt: "Índice de fluxo de dinheiro 14, níveis 80 / 20", en: "Money Flow Index 14, levels 80 / 20", tag: "MFI",
    group: "osc", pane: "own", needs: VOL, params: [N(14)], levels: [80, 20],
    outputs: [O("mfi", "MFI", "MFI", "line", "yellow")], warmup: (p) => p.n,
    ref: "Quong & Soudack 1989: flow = TP × volume, positive/negative by the change of TP; 100 × pos/(pos + neg)",
    algo: null, py: "mfi",
    compute: (x, p) => ({ mfi: mfi(x.high, x.low, x.close, x.volume, p.n) }) },
  { id: "CMF", label: "CMF", pt: "Chaikin Money Flow 20", en: "Chaikin Money Flow 20", tag: "CMF",
    group: "osc", pane: "own", needs: VOL, params: [N(20)], levels: [0],
    outputs: [O("cmf", "CMF", "CMF", "histogram", "grey")], warmup: (p) => p.n - 1,
    ref: "Chaikin: Σ(multiplier × volume)/Σ volume, multiplier = ((C − L) − (H − C))/(H − L); a bar without range has multiplier 0",
    algo: null, py: "cmf",
    compute: (x, p) => ({ cmf: cmf(x.high, x.low, x.close, x.volume, p.n) }) },
  { id: "AD", label: "Acum./Distr.", labelEn: "Accum./Dist.", pt: "Linha de acumulação/distribuição (Chaikin)", en: "Accumulation/distribution line (Chaikin)", tag: "A/D",
    group: "osc", pane: "own", needs: VOL, params: [], volumeScale: true,
    outputs: [O("ad", "A/D", "A/D", "line", "cyan")], warmup: () => 0, ref: "Chaikin: running sum of multiplier × volume",
    algo: "LEAN AccumulationDistribution: same", py: "acc_dist",
    compute: (x) => ({ ad: accDist(x.high, x.low, x.close, x.volume) }) },
  { id: "CHO", label: "Chaikin osc.", pt: "Oscilador de Chaikin: EMA 3 − EMA 10 da linha A/D", en: "Chaikin oscillator: EMA 3 − EMA 10 of the A/D line", tag: "CHO",
    group: "osc", pane: "own", needs: VOL, volumeScale: true,
    params: [P("fast", "Rápida", "Fast", 3, 1, 100), P("slow", "Lenta", "Slow", 10, 2, 200)], levels: [0],
    outputs: [O("cho", "Chaikin", "Chaikin", "line", "orange")], warmup: (p) => Math.max(p.fast, p.slow) - 1,
    ref: "Chaikin: EMA(3) − EMA(10) of the A/D line", algo: null, py: "chaikin_osc",
    compute: (x, p) => ({ cho: chaikinOsc(x.high, x.low, x.close, x.volume, p.fast, p.slow) }) },
  { id: "AROON", label: "Aroon", pt: "Aroon 25: alta e baixa (barras desde a máxima / mínima)", en: "Aroon 25: up and down (bars since the high / low)", tag: "Aroon",
    group: "osc", pane: "own", needs: HLC, params: [N(25)], levels: [70, 30],
    outputs: [O("up", "Aroon alta", "Aroon up", "line", "up", { tag: ["↑", "↑"] }), O("down", "Aroon baixa", "Aroon down", "line", "down", { tag: ["↓", "↓"] })],
    warmup: (p) => p.n, ref: "Chande 1995: 100 × (n − bars since the n-period high)/n; a window of n + 1 bars; ties go to the most recent bar",
    algo: "LEAN AroonOscillator: same n + 1 bar window and tie rule", py: "aroon",
    compute: (x, p) => { const a = aroon(x.high, x.low, p.n); return { up: a.up, down: a.down }; } },
  { id: "AROONOSC", label: "Aroon osc.", pt: "Oscilador Aroon 25 (alta − baixa)", en: "Aroon oscillator 25 (up − down)", tag: "AroonOsc",
    group: "osc", pane: "own", needs: HLC, params: [N(25)], levels: [0],
    outputs: [O("osc", "Aroon osc.", "Aroon osc.", "line", "violet")], warmup: (p) => p.n,
    ref: "Chande 1995: Aroon up − Aroon down", algo: "LEAN AroonOscillator: same", py: "aroon",
    compute: (x, p) => ({ osc: aroon(x.high, x.low, p.n).osc }) },
  { id: "VTX", label: "Vortex", pt: "Indicador Vortex 14: VI+ e VI−", en: "Vortex indicator 14: VI+ and VI−", tag: "VI",
    group: "osc", pane: "own", needs: HLC, params: [N(14)], levels: [1],
    outputs: [O("plus", "VI+", "VI+", "line", "up", { tag: ["VI+", "VI+"] }), O("minus", "VI−", "VI−", "line", "down", { tag: ["VI−", "VI−"] })],
    warmup: (p) => p.n, ref: "Botes & Siepman 2010: Σ|H − previous L| / ΣTR and Σ|L − previous H| / ΣTR", algo: null, py: "vortex",
    compute: (x, p) => vortex(x.high, x.low, x.close, p.n) },
  { id: "TRIX", label: "TRIX", pt: "TRIX 15 (variação % da EMA tripla) e sinal 9", en: "TRIX 15 (% change of the triple EMA) and signal 9", tag: "TRIX",
    group: "osc", pane: "own", needs: CLOSE, params: [N(15), P("sig", "Sinal", "Signal", 9, 1, 100)], levels: [0],
    outputs: [O("trix", "TRIX", "TRIX", "line", "blue"), O("signal", "Sinal", "Signal", "line", "accent", { tag: ["Sinal", "Signal"] })],
    warmup: (p) => 3 * p.n + p.sig - 3, ref: "Jack Hutson 1983: 1-bar % change of EMA(EMA(EMA(C)))", algo: null, py: "trix",
    compute: (x, p) => trix(x.close, p.n, p.sig) },
  { id: "KST", label: "KST", pt: "Know Sure Thing (Pring) 10/15/20/30, sinal 9", en: "Know Sure Thing (Pring) 10/15/20/30, signal 9", tag: "KST",
    group: "osc", pane: "own", needs: CLOSE, levels: [0],
    params: [P("r1", "ROC 1", "ROC 1", 10, 1, 500), P("r2", "ROC 2", "ROC 2", 15, 1, 500), P("r3", "ROC 3", "ROC 3", 20, 1, 500), P("r4", "ROC 4", "ROC 4", 30, 1, 500),
             P("s1", "Média 1", "Average 1", 10, 1, 500), P("s2", "Média 2", "Average 2", 10, 1, 500), P("s3", "Média 3", "Average 3", 10, 1, 500),
             P("s4", "Média 4", "Average 4", 15, 1, 500), P("sig", "Sinal", "Signal", 9, 1, 100)],
    outputs: [O("kst", "KST", "KST", "line", "blue"), O("signal", "Sinal", "Signal", "line", "accent", { tag: ["Sinal", "Signal"] })],
    warmup: (p) => Math.max(p.r1 + p.s1, p.r2 + p.s2, p.r3 + p.s3, p.r4 + p.s4) + p.sig - 2,
    ref: "Martin Pring (StockCharts daily form): Σ weight × SMA(ROC), weights 1–4", algo: null, py: "kst",
    compute: (x, p) => kst(x.close, p.r1, p.r2, p.r3, p.r4, p.s1, p.s2, p.s3, p.s4, p.sig) },
  { id: "STOCHRSI", label: "StochRSI", pt: "Estocástico do IFR 14/14, %K 3, %D 3 (0–100)", en: "Stochastic RSI 14/14, %K 3, %D 3 (0–100)", tag: "StochRSI",
    group: "osc", pane: "own", needs: CLOSE, levels: [80, 20],
    params: [P("rsiN", "Períodos IFR", "RSI periods", 14, 2, 500), N(14), P("k", "%K", "%K", 3, 1, 100), P("d", "%D", "%D", 3, 1, 100)],
    outputs: [O("k", "%K", "%K", "line", "blue", { tag: ["%K", "%K"] }), O("d", "%D", "%D", "line", "accent", { tag: ["%D", "%D"] })],
    warmup: (p) => p.rsiN + p.n + p.k + p.d - 3,
    ref: "Chande & Kroll 1994: (RSI − lowest RSI)/(highest − lowest) over n bars, here × 100 with smoothed %K/%D (k = 1: the original)",
    algo: null, py: "stoch_rsi",
    compute: (x, p) => stochRsi(x.close, p.rsiN, p.n, p.k, p.d) },
  { id: "ROC", label: "ROC", pt: "Taxa de variação 12 barras (%)", en: "Rate of change, 12 bars (%)", tag: "ROC",
    group: "osc", pane: "own", needs: CLOSE, params: [N(12)], levels: [0],
    outputs: [O("roc", "ROC", "ROC", "line", "cyan")], warmup: (p) => p.n, ref: "100 × (C − C[n]) / C[n]",
    algo: "LEAN RateOfChange is a fraction (ROCP is %); a zero base gives 0 in LEAN (here: null)", py: "roc",
    compute: (x, p) => ({ roc: roc(x.close, p.n) }) },
  { id: "PPO", label: "PPO", pt: "Oscilador percentual de preço 12/26/9", en: "Percentage price oscillator 12/26/9", tag: "PPO",
    group: "osc", pane: "own", needs: CLOSE, levels: [0],
    params: [P("fast", "Rápida", "Fast", 12, 1, 500), P("slow", "Lenta", "Slow", 26, 2, 500), P("sig", "Sinal", "Signal", 9, 1, 100)],
    outputs: [O("hist", "Histograma", "Histogram", "histogram", "grey"), O("ppo", "PPO", "PPO", "line", "blue"),
              O("signal", "Sinal", "Signal", "line", "accent", { tag: ["Sinal", "Signal"] })],
    warmup: (p) => Math.max(p.fast, p.slow) + p.sig - 2, ref: "Appel: 100 × (EMA 12 − EMA 26)/EMA 26, signal EMA 9",
    algo: "LEAN PercentagePriceOscillator uses SIMPLE averages by default and has no signal line", py: "ppo",
    compute: (x, p) => ppo(x.close, p.fast, p.slow, p.sig) },
];

const BY_ID = new Map(STUDIES.map((s) => [s.id, s]));
export const studyById = (id: string): StudyEntry | undefined => BY_ID.get(id);

/** Defaults overridden by `given`, each clamped to its bounds (rounded when whole); unknown keys are dropped. */
export function studyParams(s: StudyEntry, given: Record<string, number> = {}): Record<string, number> {
  return Object.fromEntries(s.params.map((p) => {
    const g = given[p.key];
    let v = typeof g === "number" && Number.isFinite(g) ? g : p.def;
    if (p.int) v = Math.round(v);
    return [p.key, Math.min(p.max, Math.max(p.min, v))];
  }));
}

/** Runs a study on bars; null when it has no computation here (VAP, GARCH). */
export function runStudy(s: StudyEntry, x: StudyInputs, given: Record<string, number> = {}): Record<string, Series> | null {
  return s.compute ? s.compute(x, studyParams(s, given)) : null;
}

/** The chart-side shape of a registry entry (studies.ts StudyDef): only the entries drawn generically. */
function chartDef(s: StudyEntry) {
  return { tail: s.id, label: s.label, ...(s.labelEn ? { labelEn: s.labelEn } : {}), pt: s.pt, en: s.en, pane: s.pane, group: s.group,
           params: studyParams(s) };
}
/** Popover / CHART-tail entries of the library studies, in registry order (appended to studies.ts STUDY_DEFS). */
export const REGISTRY_STUDY_DEFS = Object.fromEntries(STUDIES.filter((s) => !s.builtin).map((s) => [s.id, chartDef(s)]));

export type StudyCatalogueEntry = {
  id: string; label: string; label_en: string; pt: string; en: string; group: "overlay" | "osc"; pane: "price" | "own";
  needs_volume: boolean; builtin: boolean; params: { key: string; pt: string; en: string; default: number; min: number; max: number; int: boolean }[];
  outputs: { key: string; pt: string; en: string; style: StudyOutput["style"] }[]; levels: number[]; warmup: number | null;
  ref: string; algo: string | null; py: string | null;
};

/** The registry as plain JSON (no functions; warm-up at the defaults): what the worker mirrors (techind.STUDIES) and
 *  what W, TSCR, ASK and FLDS can list. */
export function studyCatalogue(): StudyCatalogueEntry[] {
  return STUDIES.map((s) => ({
    id: s.id, label: s.label, label_en: s.labelEn ?? s.label, pt: s.pt, en: s.en, group: s.group, pane: s.pane,
    needs_volume: s.needs.volume, builtin: !!s.builtin,
    params: s.params.map((p) => ({ key: p.key, pt: p.pt, en: p.en, default: p.def, min: p.min, max: p.max, int: p.int })),
    outputs: s.outputs.map((o) => ({ key: o.key, pt: o.pt, en: o.en, style: o.style })),
    levels: s.levels ?? [], warmup: s.warmup(studyParams(s)), ref: s.ref, algo: s.algo, py: s.py,
  }));
}

/** The pivots' period unit: "bar" (no times), "day", "week", "month" or "year". */
export type PivotUnit = "bar" | "day" | "week" | "month" | "year";

/** Median of the positive gaps between the last 60 times (seconds for numbers, days for ISO dates); 0 when none. */
function medianGap(times: (string | number)[]): number {
  const recent = times.slice(-60).map((x) => (typeof x === "number" ? x : Date.parse(`${String(x).slice(0, 10)}T00:00:00Z`) / 86_400_000));
  const gaps = recent.slice(1).map((x, i) => x - recent[i]).filter((g) => g > 0).sort((a, b) => a - b);
  return gaps.length ? gaps[Math.floor(gaps.length / 2)] : 0;
}
/** Monday of the week of a session key: an ISO date ("YYYY-MM-DD") or a day number since 1970-01-01 (a Thursday);
 *  any other key is returned unchanged (its week cannot be told). */
function weekOf(k: string | number): string | number {
  if (typeof k === "number") return k - ((((k + 3) % 7) + 7) % 7);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(k)) return k;
  const d = new Date(Date.parse(`${k}T00:00:00Z`));
  if (Number.isNaN(d.getTime())) return k;
  d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7));
  return d.toISOString().slice(0, 10);
}
/** Year a dated bar's week belongs to: the year of its Thursday (ISO 8601), so the week of 29 Dec 2025 is 2026's. */
function weekYear(x: string | number): string {
  const d = new Date(Date.parse(`${String(x).slice(0, 10)}T00:00:00Z`));
  if (Number.isNaN(d.getTime())) return String(x).slice(0, 4);
  d.setUTCDate(d.getUTCDate() + 3 - ((d.getUTCDay() + 6) % 7));
  return String(d.getUTCFullYear());
}

/** Period of each bar for the pivots (StockCharts' convention). Intraday bars (epoch seconds) take their trading day
 *  (`session`, one key per bar; without it the UTC day), or the Monday of that day's week when the bars are 30 minutes
 *  or longer (median gap); dated bars the calendar month (daily), the year of the week's Thursday (weekly: median gap
 *  of 6+ days) or the year (monthly: 25+ days). */
export function pivotPeriods(times: (string | number)[], session: (string | number)[] | null = null):
  { unit: PivotUnit; keys: (string | number)[] } {
  if (!times.length) return { unit: "bar", keys: [] };
  if (typeof times[0] === "number") {
    const days = session ?? times.map((x) => Math.floor(Number(x) / 86400));
    return medianGap(times) >= 1800 ? { unit: "week", keys: days.map(weekOf) } : { unit: "day", keys: days };
  }
  if (session) return { unit: "day", keys: session };
  const g = medianGap(times);
  if (g >= 25) return { unit: "year", keys: times.map((x) => String(x).slice(0, 4)) };
  if (g >= 6) return { unit: "year", keys: times.map(weekYear) };
  return { unit: "month", keys: times.map((x) => String(x).slice(0, 7)) };
}
/** The keys of pivotPeriods(). */
export const pivotKeys = (times: (string | number)[], session: (string | number)[] | null = null) => pivotPeriods(times, session).keys;

/** How a line coloured by trend side (Supertrend) is drawn from its points in order (sides +1 / −1, the points the
 *  chart receives): `hide[k]` = point k goes transparent, because the chart draws the segment k → k+1 in point k's
 *  colour and that segment joins two legs; `dot[k]` = point k has no visible segment on either side (a one-bar leg, or
 *  the bar that has just flipped), so it is drawn as a marker. */
export function legSegments(sides: number[]): { hide: boolean[]; dot: boolean[] } {
  const hide = sides.map((s, k) => k + 1 < sides.length && sides[k + 1] !== s);
  const dot = sides.map((_, k) => (k === 0 || hide[k - 1]) && (k + 1 >= sides.length || hide[k]));
  return { hide, dot };
}
