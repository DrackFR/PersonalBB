// CHART's pure logic (no DOM, no chart library): the tails of a chart (added series, per-series looks, study parameters,
// moving averages, band factors), bar resampling with missing values kept missing, the fields computed from the bars,
// joining a field's history onto the bars, the undo stack, what a saved graph is (type, period, number of securities), the
// suggested charts per kind of security, and the geometry of the drawing tools. tests/chart-core.test.ts.
import { asOfJoin, ema, kama, rsi, sma, wma, type Series } from "./indicators";

export type Num = number | null | undefined;
export const finite = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n);

// ------------------------------------------------------------------ bars
export interface CBar {
  date: string; close: number; open?: number | null; high?: number | null; low?: number | null; adj_close?: number | null; volume?: number | null;
  [k: string]: any;
}
export type Freq = "DAILY" | "WEEKLY" | "MONTHLY" | "QUARTERLY" | "SEMI" | "YEARLY";
/** Bar sizes over a day: tail, one-letter key on the toolbar [pt, en], full name. */
export const FREQS: [tail: Freq, short: [string, string], name: [string, string]][] = [
  ["DAILY", ["D", "D"], ["Diário", "Daily"]], ["WEEKLY", ["S", "W"], ["Semanal", "Weekly"]], ["MONTHLY", ["M", "M"], ["Mensal", "Monthly"]],
  ["QUARTERLY", ["T", "Q"], ["Trimestral", "Quarterly"]], ["SEMI", ["SE", "S"], ["Semestral", "Semi-annual"]], ["YEARLY", ["A", "Y"], ["Anual", "Yearly"]],
];
export const FREQ_RANK: Record<string, number> = { DAILY: 0, WEEKLY: 1, MONTHLY: 2, QUARTERLY: 3, SEMI: 4, YEARLY: 5 };

/** The period a date belongs to, as the date its bar carries: the Monday of the week, the first day of the month… */
export function periodKey(d: string, freq: Freq): string {
  if (freq === "DAILY") return d.slice(0, 10);
  const y = d.slice(0, 4), m = Number(d.slice(5, 7));
  if (freq === "MONTHLY") return `${d.slice(0, 7)}-01`;
  if (freq === "QUARTERLY") return `${y}-${String(Math.floor((m - 1) / 3) * 3 + 1).padStart(2, "0")}-01`;
  if (freq === "SEMI") return `${y}-${m <= 6 ? "01" : "07"}-01`;
  if (freq === "YEARLY") return `${y}-01-01`;
  const dt = new Date(`${d.slice(0, 10)}T00:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() - ((dt.getUTCDay() + 6) % 7));
  return dt.toISOString().slice(0, 10);
}

const ext = (a: Num, b: Num, f: (x: number, y: number) => number): number | null => (a == null ? b ?? null : b == null ? a : f(a, b));

/** Daily bars into longer ones: first open, highest high, lowest low, last close, summed volume. What no bar of the group
 *  has stays missing (null), never a fake zero. `flow`: the closes are amounts (volume, news counts): they add up. */
export function resampleBars<B extends CBar>(bars: B[], freq: Freq, flow = false): B[] {
  if (freq === "DAILY") return bars;
  const out: (B & { _k?: string })[] = [];
  for (const b of bars) {
    const k = periodKey(b.date, freq);
    const cur = out[out.length - 1];
    if (cur && cur._k === k) {
      cur.open = cur.open ?? b.open ?? null;
      cur.high = ext(cur.high, b.high, Math.max);
      cur.low = ext(cur.low, b.low, Math.min);
      cur.close = flow ? cur.close + b.close : b.close;
      cur.adj_close = b.adj_close;
      cur.volume = ext(cur.volume, b.volume, (x, y) => x + y);
      (cur as CBar)._end = b.date;
    } else out.push({ ...b, _k: k, _end: b.date, date: k });
  }
  return out;
}

// ------------------------------------------------------------------ fields computed from the bars
/** Annualised realised volatility (%) over n daily log returns (sample deviation, 252 sessions); null until n returns. */
export function realisedVol(close: Series, n: number, perYear = 252): Series {
  const r: Series = close.map((c, i) => (i && finite(c) && finite(close[i - 1]) && c > 0 && (close[i - 1] as number) > 0 ? Math.log(c / (close[i - 1] as number)) : null));
  return r.map((_, i) => {
    const w = r.slice(i - n + 1, i + 1);
    if (i < n || w.some((x) => x == null)) return null;
    const m = (w as number[]).reduce((a, b) => a + b, 0) / n;
    const v = (w as number[]).reduce((a, b) => a + (b - m) ** 2, 0) / (n - 1);
    return Math.sqrt(v * perYear) * 100;
  });
}

/** The value of a bar field (catalogue fields with client = true), one per bar; null where the bar has none. `from` is the
 *  first day of the window (the base of the total return). */
export function clientField(code: string, bars: CBar[], from = "", perYear = 252): Series {
  const close: Series = bars.map((b) => (finite(b.close) ? b.close : null));
  switch (code) {
    case "PR006": return bars.map((b) => b.open ?? null);
    case "PR007": return bars.map((b) => b.high ?? null);
    case "PR008": return bars.map((b) => b.low ?? null);
    case "PX_VOLUME": return bars.map((b) => b.volume ?? null);
    case "TURNOVER": return bars.map((b) => (finite(b.volume) && finite(b.close) ? b.volume * b.close : null));
    case "CHG_PCT_1D": return close.map((c, i) => (i && c != null && close[i - 1] ? (c / (close[i - 1] as number) - 1) * 100 : null));
    case "RSI_14D": return rsi(close, 14);
    case "DRAWDOWN": {
      let top = -Infinity;
      return close.map((c) => { if (c == null) return null; top = Math.max(top, c); return top > 0 ? (c / top - 1) * 100 : null; });
    }
    case "RT114": {
      const base = bars.find((b) => b.date >= from && finite(b.adj_close))?.adj_close;
      return bars.map((b) => (finite(base) && base !== 0 && finite(b.adj_close) ? (b.adj_close / base - 1) * 100 : null));
    }
    case "VOLATILITY_10D": return realisedVol(close, 10, perYear);
    case "VOLATILITY_30D": return realisedVol(close, 30, perYear);
    case "VOLATILITY_90D": return realisedVol(close, 90, perYear);
    case "VOLATILITY_260D": return realisedVol(close, 260, perYear);
    default: return close;
  }
}

export type HistPoint = { date: string; value: number };
export type Shape = "daily" | "step" | "flow";
/** A field's points on a list of dates (ascending): the last value at or before each date, or — for amounts — the sum of
 *  the points since the previous date (a Sunday's news count lands on Monday). Null before the first point. */
export function joinHist(dates: string[], pts: HistPoint[], shape: Shape): Series {
  const p = [...pts].sort((a, b) => a.date.localeCompare(b.date));
  if (shape !== "flow") return asOfJoin(dates, p.map((x) => ({ time: x.date, value: x.value })));
  let j = 0;
  return dates.map((d, i) => {
    let sum = 0, n = 0;
    while (j < p.length && p[j].date <= d) {
      if (i || p[j].date === d) { sum += p[j].value; n++; }
      j++;
    }
    return n ? sum : null;
  });
}

// ------------------------------------------------------------------ tails
/** An added series: "ADD:<id>|<field>|<tenor>" (id "." = the chart's own security). */
export interface AddTail { id: string; field: string; tenor?: string; key: string; tail: string }
export function adds(tails: string[]): AddTail[] {
  const out: AddTail[] = [];
  for (const x of tails) {
    if (!x.startsWith("ADD:")) continue;
    const [id, field, tenor] = x.slice(4).split("|");
    if (!id || out.some((a) => a.tail === x)) continue;
    out.push({ id, field: field || "PR005", ...(tenor ? { tenor } : {}), key: `${id}|${field || "PR005"}${tenor ? `|${tenor}` : ""}`, tail: x });
  }
  return out;
}
export const addTail = (id: string, field = "PR005", tenor?: string) => `ADD:${id}|${field}${tenor ? `|${tenor}` : ""}`;

/** Look of one thing on the chart: "SER:<key>;w=2;d=1;ax=L;st=AREA". */
export interface SerProps { w?: number; d?: number; ax?: "R" | "L" | "P"; st?: "LINE" | "AREA" | "BARS" | "STEP"; c?: string }
export function serProps(tails: string[], key: string): SerProps {
  const x = tails.find((y) => y.startsWith(`SER:${key};`));
  if (!x) return {};
  const o: SerProps = {};
  for (const part of x.slice(4 + key.length + 1).split(";")) {
    const [k, v] = part.split("=");
    if (k === "W") o.w = Math.min(4, Math.max(1, Number(v) || 1));
    else if (k === "D") o.d = Math.min(4, Math.max(0, Number(v) || 0));
    else if (k === "AX" && ["R", "L", "P"].includes(v)) o.ax = v as SerProps["ax"];
    else if (k === "ST" && ["LINE", "AREA", "BARS", "STEP"].includes(v)) o.st = v as SerProps["st"];
    else if (k === "C" && /^[0-9A-F]{6}$/i.test(v ?? "")) o.c = `#${v}`;
  }
  return o;
}
export function withSer(tails: string[], key: string, p: SerProps): string[] {
  const rest = tails.filter((y) => !y.startsWith(`SER:${key};`));
  const parts = [p.w && p.w !== 1 ? `W=${p.w}` : "", p.d ? `D=${p.d}` : "", p.ax ? `AX=${p.ax}` : "", p.st ? `ST=${p.st}` : "", p.c ? `C=${p.c.replace("#", "").toUpperCase()}` : ""].filter(Boolean);
  return parts.length ? [...rest, `SER:${key};${parts.join(";")}`] : rest;
}

/** Study parameters: "P:RSI;N=10". Keys are matched without case (the command line upper-cases everything). */
export function studyGiven(tails: string[], study: string): Record<string, number> {
  const x = tails.find((y) => y.startsWith(`P:${study};`));
  if (!x) return {};
  return Object.fromEntries(x.slice(study.length + 3).split(";").flatMap((p) => {
    const [k, v] = p.split("=");
    const n = Number(v);
    return k && Number.isFinite(n) ? [[k.toLowerCase(), n]] : [];
  }));
}
/** The tail of a study's parameters; nothing when they are all the defaults. */
export function withStudyParams(tails: string[], study: string, given: Record<string, number>, defs: Record<string, number>): string[] {
  const rest = tails.filter((y) => !y.startsWith(`P:${study};`));
  const parts = Object.entries(given).filter(([k, v]) => Number.isFinite(v) && v !== defs[k]).map(([k, v]) => `${k.toUpperCase()}=${v}`);
  return parts.length ? [...rest, `P:${study};${parts.join(";")}`] : rest;
}
/** Parameter keys as given (any case) put back on the study's own keys. */
export const matchKeys = (given: Record<string, number>, keys: string[]): Record<string, number> =>
  Object.fromEntries(keys.flatMap((k) => (k.toLowerCase() in given ? [[k, given[k.toLowerCase()]]] : [])));

/** "RSI@CMP": a study on another series than the main one. */
export const studyTarget = (x: string): { study: string; key: string } | null => {
  const at = x.indexOf("@");
  return at > 0 && !x.startsWith("@") ? { study: x.slice(0, at), key: x.slice(at + 1) } : null;
};

export interface MaSpec { n: number; type: "S" | "E" | "W" | "K"; color?: string; on: boolean }
export const MA_TYPES: [type: MaSpec["type"], pt: string, en: string][] = [["S", "Simples", "Simple"], ["E", "Exponencial", "Exponential"],
  ["W", "Ponderada", "Weighted"], ["K", "Variável (KAMA)", "Variable (KAMA)"]];
/** "50S,200E-F29100,20Wx" (x = off) → the averages. */
export function parseMas(text: string): MaSpec[] {
  return text.split(",").flatMap((p): MaSpec[] => {
    const m = /^(\d{1,3})([SEWK])?(?:-([0-9A-F]{6}))?(X)?$/i.exec(p.trim());
    const n = m ? Number(m[1]) : 0;
    return m && n >= 2 && n <= 500 ? [{ n, type: (m[2]?.toUpperCase() ?? "S") as MaSpec["type"], ...(m[3] ? { color: `#${m[3].toUpperCase()}` } : {}), on: !m[4] }] : [];
  });
}
export const formatMas = (l: MaSpec[]) => l.map((m) => `${m.n}${m.type}${m.color ? `-${m.color.replace("#", "").toUpperCase()}` : ""}${m.on ? "" : "X"}`).join(",");
/** The averages of a chart: its MAS: tail (old form "MAS:50:200" included), else the defaults. */
export function masOf(tails: string[], defaults: string): MaSpec[] {
  const x = tails.find((y) => y.startsWith("MAS:"));
  const own = x ? parseMas(x.slice(4).replace(/:/g, ",")) : [];
  return own.length ? own : parseMas(defaults);
}
export function maValues(v: Series, m: MaSpec): Series {
  return m.type === "E" ? ema(v, m.n) : m.type === "W" ? wma(v, m.n) : m.type === "K" ? kama(v, m.n) : sma(v, m.n);
}
export const maName = (m: MaSpec) => `${m.type === "S" ? "SMAVG" : m.type === "E" ? "EMAVG" : m.type === "W" ? "WMAVG" : "VMAVG"} (${m.n})`;

/** Band factors of the average & deviation lines: "DEVF:1,2". */
export function devFactors(tails: string[], defaults: number[]): number[] {
  const x = tails.find((y) => y.startsWith("DEVF:"));
  const f = x ? x.slice(5).split(",").map(Number).filter((n) => Number.isFinite(n) && n > 0 && n <= 6) : [];
  return f.length ? f.slice(0, 4) : defaults;
}

/** Normalisation of a chart: null = prices; 100 = base 100 at the first bar of the window; PCT = % change; VIS = base 100 at
 *  the first bar on screen. */
export type Norm = "100" | "PCT" | "VIS" | null;
export function normOf(tails: string[], hasCmp: boolean, dflt: "PX" | "B100"): Norm {
  const x = tails.find((y) => y.startsWith("NORM:"))?.slice(5);
  if (tails.includes("PX") || tails.includes("LAX")) return null;  // LAX: real prices, the comparison on its own axis
  if (x === "PCT" || x === "VIS" || x === "100") return x;
  if (tails.includes("B100")) return "100";
  return hasCmp && dflt === "B100" ? "100" : null;
}

/** A display toggle of the tails: `on` / `off` (the last one written wins), else the chart default. */
function toggleOf(tails: string[], on: string, off: string, dflt: boolean): boolean {
  let x = dflt;
  for (const y of tails) { if (y === on) x = true; else if (y === off) x = false; }
  return x;
}
/** DIST / NODIST: the distribution profile beside every pane that has its range average & deviation lines. */
export const hasDist = (tails: string[], dflt: boolean): boolean => toggleOf(tails, "DIST", "NODIST", dflt);
/** INV / NOINV: the main price scale upside down. */
export const isInverted = (tails: string[], dflt: boolean): boolean => toggleOf(tails, "INV", "NOINV", dflt);
/** BAND / NOBAND: the high-low envelope of the bars shaded under the price. */
export const isBandChart = (tails: string[], dflt: boolean): boolean => toggleOf(tails, "BAND", "NOBAND", dflt);
/** EVFLOAT / EVAXIS: event badges floating over the bars' highs, or in a strip on the time axis. */
export function eventStyleOf(tails: string[], dflt: "floating" | "axis"): "floating" | "axis" {
  let x = dflt;
  for (const y of tails) { if (y === "EVFLOAT") x = "floating"; else if (y === "EVAXIS") x = "axis"; }
  return x;
}
/** The chart's own title: "TITLE:<uri-encoded text>" (the command line upper-cases it; a malformed escape reads as typed). */
export function chartTitleOf(tails: string[]): string {
  const x = tails.find((y) => /^TITLE:/i.test(y));
  if (!x) return "";
  const raw = x.slice(6);
  try { return decodeURIComponent(raw).trim(); } catch { return raw.trim(); }
}
/** The tails with `title` as the chart's title (an empty one removes it). No whitespace stays in the tail. */
export function withChartTitle(tails: string[], title: string): string[] {
  const rest = tails.filter((y) => !/^TITLE:/i.test(y));
  const s = title.replace(/\s+/g, " ").trim().slice(0, 120);
  return s ? [...rest, `TITLE:${encodeURIComponent(s)}`] : rest;
}

/** What a chart edit leaves when the security changes hands: the tails that belong to one security (its own added fields
 *  stay: "." is the chart's security). */
export const swapMain = (tails: string[], next: AddTail): string[] => tails.filter((x) => x !== next.tail && !x.startsWith("SER:MAIN;") && !x.startsWith("COLOR:MAIN:") && x !== "HIDE:MAIN");

// ------------------------------------------------------------------ undo / redo
export type Edit = { kind: "tails"; tails: string[] } | { kind: "draw"; scope: string; items: string };
/** Undo stack of one chart: edits made since it was opened on this security. */
export class UndoStack {
  past: Edit[] = [];
  future: Edit[] = [];
  push(e: Edit) {
    const last = this.past[this.past.length - 1];
    if (last && JSON.stringify(last) === JSON.stringify(e)) return;
    this.past.push(e);
    if (this.past.length > 60) this.past.shift();
    this.future = [];
  }
  /** The edit to go back to; `now` is the state it replaces. */
  undo(now: (kind: Edit) => Edit | null): Edit | null {
    const e = this.past.pop();
    if (!e) return null;
    const cur = now(e);
    if (cur) this.future.push(cur);
    return e;
  }
  redo(now: (kind: Edit) => Edit | null): Edit | null {
    const e = this.future.pop();
    if (!e) return null;
    const cur = now(e);
    if (cur) this.past.push(cur);
    return e;
  }
}

// ------------------------------------------------------------------ saved graphs (G)
const INTRA: Record<string, [pt: string, en: string, mins: number]> = {
  "1MIN": ["1 min", "1 Min", 1], "2MIN": ["2 min", "2 Min", 2], "5MIN": ["5 min", "5 Min", 5], "15MIN": ["15 min", "15 Min", 15], "30MIN": ["30 min", "30 Min", 30],
  "1H": ["1 h", "1 Hour", 60], "90MIN": ["90 min", "90 Min", 90],
};
/** Bar size of a saved graph: name and minutes (to sort by duration). */
export function graphPeriod(tails: string[]): { pt: string; en: string; mins: number } {
  const iv = Object.keys(INTRA).find((k) => tails.includes(k)) ?? (tails.some((x) => FREQS.some((f) => f[0] === x)) ? undefined
    : tails.includes("1D") ? "1MIN" : tails.includes("3D") || tails.includes("5D") ? "5MIN" : undefined);
  if (iv) return { pt: INTRA[iv][0], en: INTRA[iv][1], mins: INTRA[iv][2] };
  const f = FREQS.find((x) => tails.includes(x[0])) ?? FREQS[0];
  return { pt: f[2][0], en: f[2][1], mins: 1440 * [1, 7, 30, 91, 182, 365][FREQ_RANK[f[0]]] };
}
export type GraphType = "Standard" | "Spread" | "Ratio" | "Normalized" | "Intraday" | "Candles" | "Multi";
export function graphType(tails: string[]): GraphType {
  if (graphPeriod(tails).mins < 1440) return "Intraday";
  const vs = tails.includes("VS");
  if (tails.includes("SPREAD")) return "Spread";
  if (vs && tails.includes("SHOWRATIO")) return "Ratio";
  if (tails.includes("B100") || tails.some((x) => x.startsWith("NORM:"))) return "Normalized";
  if (tails.includes("CANDLE") || tails.includes("HA")) return "Candles";
  return adds(tails).some((a) => a.id !== ".") ? "Multi" : "Standard";
}
/** Securities and series on a saved graph (the chart's own fields are not another security). */
export function graphSecCount(tails: string[]): number {
  const ids = new Set(adds(tails).map((a) => a.id).filter((x) => x !== "."));
  const i = tails.indexOf("VS");
  if (i >= 0 && tails[i + 1]) ids.add(tails[i + 1]);
  return 1 + ids.size;
}

export interface GraphRec {
  id: number; title: string; security: string; tails: string[]; viewed?: string; tags: string[]; template?: boolean; favorite?: boolean; trashed?: boolean; pack?: string;
}
/** The graphs older builds put in the library by themselves; the ones the user never opened or edited are dropped. */
const OLD_STARTERS: Record<number, [title: string, tails: string]> = {
  2: ["Daily with TA", "1Y MA"], 3: ["Historical Spread", "1Y VS PETR4 PX SPREAD"], 19: ["Graph 19", "1Y BARS"],
  25: ["Terminal Essentials", "1Y VS MSFT.US B100 DEV:MAIN"], 26: ["Energy Benchmarks", "1Y VS BRENT.CMD PX"], 27: ["Market and Rates", "2Y VS CDI.IDX B100"],
};
export const dropStarters = (list: GraphRec[]): GraphRec[] => list.filter((g) => {
  const s = OLD_STARTERS[g.id];
  return !(s && !g.viewed && !g.favorite && g.title === s[0] && g.tails.join(" ") === s[1]);
});
export const nextGraphId = (list: GraphRec[]) => Math.max(0, ...list.map((g) => g.id)) + 1;
/** Graphs read from an exported file, as records of `pack`, with new numbers; what is not a graph is left out. */
export function importGraphs(raw: unknown, list: GraphRec[], pack: string): GraphRec[] {
  const rows = Array.isArray(raw) ? raw : Array.isArray((raw as any)?.graphs) ? (raw as any).graphs : [];
  let id = nextGraphId(list);
  return rows.flatMap((g: any): GraphRec[] => (typeof g?.title === "string" && typeof g?.security === "string" && Array.isArray(g?.tails)
    ? [{ id: id++, title: g.title.slice(0, 100), security: g.security.toUpperCase().slice(0, 40), tails: g.tails.filter((x: unknown) => typeof x === "string" && !/\s/.test(x as string)).slice(0, 60),
         ...(g.template === true ? { template: true } : {}), tags: Array.isArray(g.tags) ? g.tags.filter((x: unknown) => typeof x === "string").slice(0, 20) : [], pack }] : []));
}

// ------------------------------------------------------------------ suggested charts
export interface Suggested { pt: string; en: string; tails?: string[]; run?: string }
/** 94) Suggested Charts, per kind of security; `keep` (theme, currency, colours) is added by the caller. Empty = greyed. */
export function suggested(kind: string, sec: string, bench: string | undefined): Suggested[] {
  const eq: Suggested[] = [
    { pt: "Preço e volume", en: "Price and volume", tails: ["1Y", "MTN", "SHOWVOL"] },
    { pt: "Preço e médias móveis", en: "Price and moving averages", tails: ["1Y", "MTN", "MOVAVGS"] },
    { pt: "OHLC semanal", en: "Weekly OHLC", tails: ["WEEKLY", "5Y", "BARS"] },
    { pt: "P/L e faixa de desvios", en: "P/E and deviation band", tails: ["5Y", "LINE", "FIELD:PE_RATIO", "DEV:MAIN"] },
    { pt: "Preço e LPA 12 meses", en: "Price vs trailing EPS", tails: ["5Y", "MTN", addTail(".", "TRAIL_12M_EPS")] },
    { pt: "Preço e LPA de consenso", en: "Price vs EPS estimate", tails: ["1Y", "MTN", addTail(".", "BE008")] },
    { pt: "Preço e preço-alvo", en: "Price vs target price", tails: ["1Y", "MTN", addTail(".", "BE090")] },
    ...(bench ? [{ pt: `Retorno total × ${bench}`, en: `Total return vs ${bench}`, tails: ["1Y", "LINE", "VS", bench, "B100", "ADJ"] }] : []),
    { pt: "Posição vendida", en: "Short interest", tails: ["1Y", "MTN", addTail(".", "SHORT_INT")] },
    { pt: "Vol realizada × implícita", en: "Realised vs implied volatility", tails: ["1Y", "LINE", "FIELD:VOLATILITY_30D", addTail(".", "IMPVOL_30D")] },
    { pt: "Proventos e eventos", en: "Dividends and events", tails: ["5Y", "MTN", "EVENTS", addTail(".", "EQY_DVD_YLD_12M")] },
    { pt: "Sazonalidade (SEAS)", en: "Seasonality (SEAS)", run: `${sec} SEAS` },
  ];
  if (kind === "B3" || kind === "US" || kind === "YF") return eq;
  if (kind === "B3X") return eq.filter((x) => !x.tails?.some((y) => /PE_RATIO|TRAIL_|BE0|IMPVOL/.test(y)));
  if (kind === "SERIES" || kind === "RATE") return [];
  return [
    { pt: "Preço", en: "Price", tails: ["1Y", "MTN"] },
    { pt: "Preço e médias móveis", en: "Price and moving averages", tails: ["1Y", "MTN", "MOVAVGS"] },
    { pt: "Vol realizada 30D", en: "30-day realised volatility", tails: ["1Y", "LINE", "FIELD:VOLATILITY_30D"] },
    ...(bench && bench !== sec ? [{ pt: `Base 100 × ${bench}`, en: `Base 100 vs ${bench}`, tails: ["1Y", "LINE", "VS", bench, "B100"] }] : []),
    { pt: "Queda desde o topo", en: "Drawdown", tails: ["5Y", "LINE", "FIELD:DRAWDOWN"] },
    { pt: "Sazonalidade (SEAS)", en: "Seasonality (SEAS)", run: `${sec} SEAS` },
  ];
}
/** Tails kept when a suggested chart replaces the others. */
export const keepOnSuggest = (tails: string[]) => tails.filter((x) => /^(THEME:|CCY:|COLOR:MAIN:|SER:MAIN;)/.test(x));

// ------------------------------------------------------------------ currencies
export const CURRENCIES = ["USD", "BRL", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "CNY", "MXN"];
/** Quotes in hundredths of a currency on Yahoo (GBp, ZAc, ILA): the currency and the factor. */
export function minorUnit(ccy: string | null | undefined): { ccy: string; k: number } | null {
  if (!ccy) return null;
  if (ccy === "GBp" || ccy === "GBX" || ccy === "GBPp") return { ccy: "GBP", k: 0.01 };
  if (ccy === "ZAc" || ccy === "ZAC") return { ccy: "ZAR", k: 0.01 };
  if (ccy === "ILA") return { ccy: "ILS", k: 0.01 };
  return { ccy, k: 1 };
}

// ------------------------------------------------------------------ drawing geometry
export interface P2 { x: number; y: number }
/** Least-squares line of values by position, its residual deviation and R². */
export function regression(v: number[]): { a: number; b: number; sd: number; r2: number } | null {
  const n = v.length;
  if (n < 3) return null;
  const mx = (n - 1) / 2, my = v.reduce((s, x) => s + x, 0) / n;
  let sxy = 0, sxx = 0, syy = 0;
  v.forEach((y, i) => { sxy += (i - mx) * (y - my); sxx += (i - mx) ** 2; syy += (y - my) ** 2; });
  const b = sxy / sxx, a = my - b * mx;
  const sse = v.reduce((s, y, i) => s + (y - (a + b * i)) ** 2, 0);
  return { a, b, sd: Math.sqrt(sse / n), r2: syy ? 1 - sse / syy : 1 };
}
/** Change between two points: absolute, %, calendar days and the annualised % (null under 30 days or through zero). */
export function measure(t0: number, v0: number, t1: number, v1: number): { abs: number; pct: number | null; days: number; annual: number | null } {
  const days = (t1 - t0) / 86400;
  const pct = v0 ? (v1 / v0 - 1) * 100 : null;
  const annual = v0 > 0 && v1 > 0 && Math.abs(days) >= 30 ? ((v1 / v0) ** (365.25 / Math.abs(days)) - 1) * 100 * 1 : null;
  return { abs: v1 - v0, pct, days: Math.abs(days), annual };
}
/** Andrews' pitchfork: from the handle through the middle of the other two, and the parallels through them. */
export function pitchfork(a: P2, b: P2, c: P2): { mid: P2; dx: number; dy: number } {
  const mid = { x: (b.x + c.x) / 2, y: (b.y + c.y) / 2 };
  return { mid, dx: mid.x - a.x, dy: mid.y - a.y };
}
/** How far to stretch (dx, dy) from a point so that it leaves the box w × h. */
export function toEdge(p: P2, dx: number, dy: number, w: number, h: number): number {
  const tx = dx > 0 ? (w - p.x) / dx : dx < 0 ? -p.x / dx : Infinity;
  const ty = dy > 0 ? (h - p.y) / dy : dy < 0 ? -p.y / dy : Infinity;
  const k = Math.min(tx, ty);
  return Number.isFinite(k) ? Math.max(0, k) : 0;
}
export const FIB_TIME = [0, 1, 2, 3, 5, 8, 13, 21];

/** Histogram of returns (%): bins of equal width between the 1st and 99th percentile, plus mean and deviation. */
export function returnBins(close: number[], n: number): { bins: { lo: number; hi: number; n: number }[]; mean: number; sd: number; count: number } | null {
  const r = close.flatMap((c, i) => (i && close[i - 1] > 0 && c > 0 ? [(c / close[i - 1] - 1) * 100] : []));
  if (r.length < 5) return null;
  const s = [...r].sort((a, b) => a - b);
  const lo = s[Math.floor(0.01 * (s.length - 1))], hi = s[Math.ceil(0.99 * (s.length - 1))];
  const w = (hi - lo || 1) / n;
  const bins = Array.from({ length: n }, (_, i) => ({ lo: lo + i * w, hi: lo + (i + 1) * w, n: 0 }));
  for (const x of r) bins[Math.min(n - 1, Math.max(0, Math.floor((x - lo) / w)))].n++;
  const mean = r.reduce((a, b) => a + b, 0) / r.length;
  return { bins, mean, sd: Math.sqrt(r.reduce((a, b) => a + (b - mean) ** 2, 0) / (r.length - 1)), count: r.length };
}

/** What a typed "Add data" text means: a field of the chart's security, a security (and field), a macro series, a study. */
export function parseAdd(text: string, fields: { code: string; short: string[]; name: string[] }[], studies: string[], ticker: (tokens: string[]) => { id: string; used: number } | null):
  { kind: "field"; code: string } | { kind: "study"; id: string } | { kind: "series"; id: string } | { kind: "sec"; id: string; field: string } | null {
  const raw = text.trim().toUpperCase();
  if (!raw) return null;
  if (/^[A-Z]{2,6}:[A-Z0-9_.%=\-:^]+$/.test(raw)) return { kind: "series", id: raw };
  const field = (s: string) => fields.find((f) => f.code === s || [...f.short, ...f.name].some((x) => x.toUpperCase() === s))?.code;
  const own = field(raw);
  if (own) return { kind: "field", code: own };
  if (studies.includes(raw)) return { kind: "study", id: raw };
  const tokens = raw.split(/\s+/);
  const sec = ticker(tokens);
  if (!sec) return null;
  const rest = tokens.slice(sec.used).filter((x) => !["EQUITY", "INDEX", "COMDTY", "CURNCY", "EQ"].includes(x)).join(" ");
  return { kind: "sec", id: sec.id, field: rest ? field(rest) ?? "PR005" : "PR005" };
}
