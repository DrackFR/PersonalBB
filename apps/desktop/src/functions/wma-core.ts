// WMA (World Macroeconomic Analyzer) — the pure logic of the contributions screen, no DOM: range presets to dates,
// the heat-map colours of the data table, the stacked bar layout (positives up, negatives down), axis ticks and
// labels, de-overlapped last-value tags, the table rows of the component tree, the tails / copy-link string and the
// series palette. A helper module (no register()); tests: tests/wma-core.test.ts.

export type Freq = "M" | "Q" | "D";
export type Lang = "pt" | "en";
export type HeatKind = "inflation" | "growth";
export type Dim = "contribution" | "growth" | "level" | "weight";

export const RANGES = ["6M", "YTD", "1Y", "3Y", "5Y", "10Y", "MAX"] as const;
export type Range = (typeof RANGES)[number];
export const DIMS: readonly Dim[] = ["contribution", "growth", "level", "weight"];
/** Every transform the worker knows (docs/econ-wma.md §1), in the order the reference screens list them. */
export const TRANSFORMS = ["wow", "mom", "qoq", "yoy", "t28d", "t91d", "t3m", "saar", "chg"] as const;

/** Button labels of the transforms [pt, en]. */
export const TR_LABELS: Record<string, [string, string]> = {
  mom: ["MoM%", "MoM%"], yoy: ["YoY%", "YoY%"], qoq: ["QoQ%", "QoQ%"], saar: ["QoQ% anual.", "SAAR"], chg: ["Var.", "Chg"],
  t3m: ["T3M-YoY%", "T3M-YoY%"], wow: ["WoW%", "WoW%"], t28d: ["T28D-YoY%", "T28D-YoY%"], t91d: ["T91D-YoY%", "T91D-YoY%"],
};

/** The transform's button label; monthly consumer spend calls its 3-month change "3M/3M%" (as the worker's title). */
export function trLabel(tr: string, lang: Lang, ds = "", freq: Freq = "M"): string {
  if (tr === "qoq" && ds === "US.SPEND" && freq === "M") return "3M/3M%";
  const l = TR_LABELS[tr];
  return l ? l[lang === "en" ? 1 : 0] : tr.toUpperCase();
}

// ------------------------------------------------------------------ dates

const pad = (n: number) => String(n).padStart(2, "0");
const ymd = (iso: string): [number, number, number] => [Number(iso.slice(0, 4)), Number(iso.slice(5, 7)) || 1, Number(iso.slice(8, 10)) || 1];
const daysIn = (y: number, m: number) => new Date(Date.UTC(y, m, 0)).getUTCDate();

/** `iso` moved by n months, the day clamped to the month's length. */
export function addMonths(iso: string, n: number): string {
  const [y, m, d] = ymd(iso);
  const k = y * 12 + (m - 1) + n;
  const yy = Math.floor(k / 12), mm = (k % 12 + 12) % 12 + 1;
  return `${yy}-${pad(mm)}-${pad(Math.min(d, daysIn(yy, mm)))}`;
}

export function addDays(iso: string, n: number): string {
  const [y, m, d] = ymd(iso);
  const t = new Date(Date.UTC(y, m - 1, d + n));
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`;
}

/** The range a dataset opens with: 5 years of months, 10 of quarters, 6 months of days. */
/** Default range: 6M daily, 10Y quarterly, 5Y monthly — 3Y for the monthly consumer-spend proxy, whose 2021 base effects
 *  would otherwise squash the scale (the daily reference view spans months). */
export const defaultRange = (freq: Freq, ds?: string | null): Range =>
  (freq === "D" ? "6M" : freq === "Q" ? "10Y" : ds === "US.SPEND" ? "3Y" : "5Y");

const RANGE_MONTHS: Record<string, number> = { "6M": 6, "1Y": 12, "3Y": 36, "5Y": 60, "10Y": 120 };

/** First period of a range preset ending at `last` (the dataset's latest period): 5Y of months ending May-2025 starts
 *  Jun-2020 (60 bars). Not clamped to the history (see rangeFits). */
export function rangeStart(range: Range, last: string, first: string, freq: Freq): string {
  if (range === "MAX") return first;
  if (range === "YTD") return `${last.slice(0, 4)}-01-01`;
  const back = addMonths(last, -RANGE_MONTHS[range]);
  return freq === "D" ? addDays(back, 1) : addMonths(back, freq === "Q" ? 3 : 1);
}

/** False when the history is shorter than the preset (the button is greyed out: it would show what MAX shows). */
export const rangeFits = (range: Range, last: string, first: string, freq: Freq): boolean =>
  range === "MAX" || range === "YTD" || rangeStart(range, last, first, freq) >= first;

/** [i0, i1) of the periods inside from..to (ISO dates, either may be empty). */
export function sliceIdx(periods: string[], from: string | null, to: string | null): [number, number] {
  let i0 = 0, i1 = periods.length;
  if (from) while (i0 < i1 && periods[i0] < from) i0++;
  if (to) while (i1 > i0 && periods[i1 - 1] > to) i1--;
  return [i0, i1];
}

const MON: Record<Lang, string[]> = {
  en: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
  pt: ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"],
};

/** Column header of a period: "Oct-24" / "out-24", "3Q24" / "3T24", "04/18/2025" / "18/04/2025". */
export function periodLabel(iso: string, freq: Freq, lang: Lang): string {
  const [y, m, d] = ymd(iso);
  if (freq === "Q") return `${Math.floor((m - 1) / 3) + 1}${lang === "en" ? "Q" : "T"}${String(y).slice(2)}`;
  if (freq === "D") return lang === "en" ? `${pad(m)}/${pad(d)}/${y}` : `${pad(d)}/${pad(m)}/${y}`;
  return `${MON[lang][m - 1]}-${String(y).slice(2)}`;
}

/** A period in words for the crosshair readout: "Mar 2025", "Q1 2025" / "1T 2025", "Apr 18, 2025" / "18 abr 2025". */
export function longLabel(iso: string, freq: Freq, lang: Lang): string {
  const [y, m, d] = ymd(iso);
  if (freq === "Q") return lang === "en" ? `Q${Math.floor((m - 1) / 3) + 1} ${y}` : `${Math.floor((m - 1) / 3) + 1}T ${y}`;
  if (freq === "D") return lang === "en" ? `${MON.en[m - 1]} ${d}, ${y}` : `${d} ${MON.pt[m - 1]} ${y}`;
  return `${MON[lang][m - 1]} ${y}`;
}

/** The amber from / to fields: "06/2020" for months and quarters; days as the language writes them. */
export function fieldDate(iso: string, freq: Freq, lang: Lang): string {
  const [y, m, d] = ymd(iso);
  if (freq !== "D") return `${pad(m)}/${y}`;
  return lang === "en" ? `${pad(m)}/${pad(d)}/${y}` : `${pad(d)}/${pad(m)}/${y}`;
}

/** What was typed in a date field, as an ISO date (the first day of a month for months and quarters); null when it is
 *  not a date. ISO input ("2020-06", "2020-06-15") is accepted in every language. */
export function parseFieldDate(text: string, freq: Freq, lang: Lang): string | null {
  const s = text.trim();
  let y: number, m: number, d = 1;
  let r: RegExpExecArray | null;
  if ((r = /^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?$/.exec(s))) { y = +r[1]; m = +r[2]; d = r[3] ? +r[3] : 1; }
  else if ((r = /^(\d{1,2})[/.-](\d{4})$/.exec(s))) { m = +r[1]; y = +r[2]; }
  else if ((r = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$/.exec(s))) {
    y = +r[3];
    [m, d] = lang === "en" ? [+r[1], +r[2]] : [+r[2], +r[1]];
  } else if ((r = /^(\d{4})$/.exec(s))) { y = +r[1]; m = 1; }
  else return null;
  if (y < 1900 || y > 2200 || m < 1 || m > 12 || d < 1 || d > daysIn(y, m)) return null;
  if (freq !== "D") d = 1;
  return `${y}-${pad(m)}-${pad(d)}`;
}

// ------------------------------------------------------------------ x axis

export interface XTicks {
  /** Labelled periods (index into the visible periods) and their text. */
  ticks: { i: number; text: string }[];
  /** Year spans (first / last index) with the year centred under them; `text` is "" for a year left unlabelled. */
  years: { a: number; b: number; text: string }[];
  /** Indexes where a new year starts (a long tick at the left edge of that slot). */
  bounds: number[];
}

/** Monday of the week? (UTC) */
const weekday = (iso: string) => { const [y, m, d] = ymd(iso); return new Date(Date.UTC(y, m - 1, d)).getUTCDay(); };

/** Axis labels for `periods` drawn `slot` px apart: months every 1/3/6 months (Mar Jun Sep Dec on 5 years, as the
 *  reference), quarters, or for days the Mondays / 1st of months; years centred under their span. */
export function xTicks(periods: string[], freq: Freq, slot: number, lang: Lang): XTicks {
  const ticks: XTicks["ticks"] = [], years: XTicks["years"] = [], bounds: number[] = [];
  const n = periods.length;
  for (let k = 0; k < n; k++) {
    const y = periods[k].slice(0, 4);
    if (k === 0 || periods[k - 1].slice(0, 4) !== y) {
      if (k > 0) bounds.push(k);
      years.push({ a: k, b: k, text: y });
    } else years[years.length - 1].b = k;
  }
  const MIN = 36;
  if (freq === "M") {
    const step = [1, 3, 6].find((s) => s * slot >= MIN);
    if (step) for (let k = 0; k < n; k++) { const m = ymd(periods[k])[1]; if (m % step === 0) ticks.push({ i: k, text: MON[lang][m - 1] }); }
  } else if (freq === "Q") {
    const step = [1, 2].find((s) => s * slot >= MIN);
    if (step) for (let k = 0; k < n; k++) {
      const q = Math.floor((ymd(periods[k])[1] - 1) / 3) + 1;
      if (q % step === 0) ticks.push({ i: k, text: lang === "en" ? `Q${q}` : `${q}T` });
    }
  } else {
    const week = [1, 2].find((s) => s * 7 * slot >= 44);
    if (week) {
      let wk = 0;
      for (let k = 0; k < n; k++) {
        if (weekday(periods[k]) !== 1) continue;
        if (wk++ % week === 0) { const [, m, d] = ymd(periods[k]); ticks.push({ i: k, text: lang === "en" ? `${MON.en[m - 1]} ${d}` : `${d} ${MON.pt[m - 1]}` }); }
      }
    } else {
      const step = [1, 3, 6].find((s) => s * 30 * slot >= MIN);
      if (step) for (let k = 0; k < n; k++) {
        const m = ymd(periods[k])[1];
        if ((k === 0 || periods[k - 1].slice(5, 7) !== periods[k].slice(5, 7)) && (m - 1) % step === 0 && k > 0) ticks.push({ i: k, text: MON[lang][m - 1] });
      }
    }
  }
  // years too narrow for their label: keep every 2nd / 5th / 10th
  const perYear = freq === "M" ? 12 : freq === "Q" ? 4 : 365;
  const every = [1, 2, 5, 10, 20].find((s) => s * perYear * slot >= 34) ?? 50;
  if (every > 1) for (const y of years) if (Number(y.text) % every !== 0) y.text = "";
  return { ticks, years, bounds };
}

// ------------------------------------------------------------------ y axis, stacking, tags

/** Round ticks covering min..max (about `target` of them), steps 1/2/2.5/5 × 10^k. */
export function niceTicks(min: number, max: number, target = 6): { lo: number; hi: number; step: number; ticks: number[] } {
  if (!Number.isFinite(min) || !Number.isFinite(max)) { min = 0; max = 1; }
  if (max < min) [min, max] = [max, min];
  if (max === min) { const d = Math.abs(max) * 0.1 || 1; min -= d; max += d; }
  const raw = (max - min) / Math.max(1, target);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / mag;
  const step = (norm < 1.5 ? 1 : norm < 2.25 ? 2 : norm < 3.5 ? 2.5 : norm < 7.5 ? 5 : 10) * mag;
  const lo = Math.floor(min / step + 1e-9) * step, hi = Math.ceil(max / step - 1e-9) * step;
  const ticks: number[] = [];
  for (let v = lo, i = 0; v <= hi + step / 2 && i < 200; v = lo + ++i * step) ticks.push(Math.abs(v) < step / 1e6 ? 0 : +v.toPrecision(12));
  return { lo, hi, step, ticks };
}

export interface Stack {
  /** Per series, per visible period: bottom and top of its bar segment (NaN = no bar: missing, hidden or zero). */
  y0: Float64Array[];
  y1: Float64Array[];
  /** Lowest / highest stacked value (0 included). */
  min: number;
  max: number;
}

/** Stacked bars of periods i0..i1-1: in series order, positive values pile up from 0 and negative ones down from 0.
 *  A missing value draws nothing and never counts as zero. */
export function stackLayout(series: (number | null)[][], visible: boolean[], i0: number, i1: number): Stack {
  const n = Math.max(0, i1 - i0);
  const y0 = series.map(() => new Float64Array(n).fill(NaN)), y1 = series.map(() => new Float64Array(n).fill(NaN));
  let min = 0, max = 0;
  for (let k = 0; k < n; k++) {
    let up = 0, dn = 0;
    for (let s = 0; s < series.length; s++) {
      if (!visible[s]) continue;
      const v = series[s][i0 + k];
      if (v == null || !Number.isFinite(v) || v === 0) continue;
      if (v > 0) { y0[s][k] = up; up += v; y1[s][k] = up; }
      else { y0[s][k] = dn; dn += v; y1[s][k] = dn; }
    }
    if (up > max) max = up;
    if (dn < min) min = dn;
  }
  return { y0, y1, min, max };
}

/** Min / max of the values of periods i0..i1-1 (nulls skipped); null when there is none. */
export function extent(rows: (number | null)[][], i0: number, i1: number): [number, number] | null {
  let lo = Infinity, hi = -Infinity;
  for (const r of rows) for (let i = i0; i < i1; i++) { const v = r[i]; if (v != null && Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } }
  return lo <= hi ? [lo, hi] : null;
}

/** Centres of the last-value tags, each at least `h` from the next, kept inside top..bottom where they fit; the input
 *  order is kept (the result is aligned with `ys`). */
export function tagLayout(ys: number[], h: number, top: number, bottom: number): number[] {
  const order = ys.map((y, i) => [y, i] as const).sort((a, b) => a[0] - b[0]).map((x) => x[1]);
  const out = ys.slice();
  const lo = top + h / 2, hi = bottom - h / 2;
  let prev = -Infinity;
  for (const i of order) { out[i] = Math.max(ys[i], lo, prev + h); prev = out[i]; }
  let next = Infinity;
  for (let k = order.length - 1; k >= 0; k--) { const i = order[k]; out[i] = Math.min(out[i], hi, next - h); next = out[i]; }
  // more tags than room: spread them evenly from the top
  if (order.length && out[order[0]] < lo - 0.5) order.forEach((i, k) => { out[i] = lo + (order.length > 1 ? (k * (hi - lo)) / (order.length - 1) : 0); });
  return out;
}

/** Index (in 0..len) of the latest period inside [i0, i1) where any of the rows has a value; null when none. */
export function lastIndex(rows: (number | null)[][], i0: number, i1: number): number | null {
  for (let i = i1 - 1; i >= i0; i--) if (rows.some((r) => r[i] != null)) return i;
  return null;
}

/** Decimals of the figures of a unit: 3 for rates and contributions (as the reference), 2 for an index, 0 for counts. */
export function digitsFor(unit: string | null | undefined): number {
  const u = (unit ?? "").toLowerCase();
  if (u === "pp" || u === "%") return 3;
  if (u === "index") return 2;
  if (/thous|mn|bn|mil|usd|r\$|eur/.test(u)) return 0;
  return 2;
}

/** The right axis caption [pt, en]. */
export function unitCaption(unit: string | null | undefined, dim: string): [string, string] {
  const u = (unit ?? "").toLowerCase();
  if (u === "pp") return ["Percentual/Ponto percentual", "Percent/Percentage Point"];
  if (u === "%") return dim === "weight" ? ["Peso (%)", "Weight (%)"] : ["Percentual", "Percent"];
  if (u === "index") return ["Índice", "Index"];
  if (u === "thous.") return ["Milhares", "Thousands"];
  if (u === "usd mn") return ["US$ milhões", "USD Millions"];
  return [unit ?? "", unit ?? ""];
}

// ------------------------------------------------------------------ heat map of the data table

export interface HeatStats { lo: number; hi: number; neg: number }

/** Range of a row over the chart window: lo / hi of its non-negative values, `neg` its most negative value (0 if none). */
export function heatStats(vals: (number | null)[]): HeatStats {
  let lo = Infinity, hi = -Infinity, neg = 0;
  for (const v of vals) {
    if (v == null || !Number.isFinite(v)) continue;
    if (v >= 0) { if (v < lo) lo = v; if (v > hi) hi = v; } else if (v < neg) neg = v;
  }
  return lo <= hi ? { lo, hi, neg } : { lo: 0, hi: 0, neg };
}

/** Fill of a heat-map cell, graduated within its row's range over the chart window. Inflation: pale peach for the row's
 *  lowest positive values up to deep red-orange for its highest, lavender for negatives. Growth: pale to deep green
 *  above zero, pale to deep red below. `bg` is CSS over tokens (the --wma-* mixes of wma.css), `dark` = black text. */
export function heatCell(x: number | null | undefined, s: HeatStats, kind: HeatKind): { bg: string; dark: boolean } | null {
  if (x == null || !Number.isFinite(x)) return null;
  const mix = (a: string, p: number, b: string) => `color-mix(in srgb, var(${a}) ${Math.round(Math.max(0, Math.min(100, p)))}%, var(${b}))`;
  if (x >= 0) {
    const t = s.hi > s.lo ? (x - s.lo) / (s.hi - s.lo) : 0.5;
    if (kind === "inflation") { const p = 6 + t * 94; return { bg: mix("--wma-hot", p, "--wma-warm"), dark: p < 58 }; }
    const p = 12 + t * 88;
    return { bg: mix("--heat-up", p, "--wma-pale-up"), dark: p < 55 };
  }
  const u = s.neg < 0 ? Math.min(1, x / s.neg) : 1;
  if (kind === "inflation") { const p = 30 + u * 60; return { bg: mix("--wma-cold", p, "--wma-cool"), dark: p < 72 }; }
  const p = 12 + u * 88;
  return { bg: mix("--heat-down", p, "--wma-pale-down"), dark: p < 55 };
}

// ------------------------------------------------------------------ the component tree

export interface TNode { id: string; parent: string | null; weight: number | null; children_count: number; is_residual: boolean }
export interface TRow<N> { node: N; depth: number; hasKids: boolean; open: boolean }
export type SortDir = "desc" | "asc";

function kidsMap<N extends TNode>(nodes: N[]): Map<string, N[]> {
  const m = new Map<string, N[]>();
  for (const n of nodes) { const p = n.parent ?? ""; if (!m.has(p)) m.set(p, []); m.get(p)!.push(n); }
  return m;
}

/** Siblings by weight (largest first for "desc"), nodes without a weight after them in the worker's order, the residual
 *  row always last. */
export function sortSiblings<N extends TNode>(kids: N[], dir: SortDir): N[] {
  const idx = new Map(kids.map((n, i) => [n, i]));
  return kids.slice().sort((a, b) => {
    if (a.is_residual !== b.is_residual) return a.is_residual ? 1 : -1;
    const wa = a.weight, wb = b.weight;
    if (wa == null || wb == null) return wa == null && wb == null ? idx.get(a)! - idx.get(b)! : wa == null ? 1 : -1;
    return wa === wb ? idx.get(a)! - idx.get(b)! : dir === "desc" ? wb - wa : wa - wb;
  });
}

/** Visible rows under `root` (the root itself not included): its children sorted by weight, and the children of every
 *  expanded node right after it, one level deeper. */
export function treeRows<N extends TNode>(nodes: N[], root: string, expanded: ReadonlySet<string>, dir: SortDir): TRow<N>[] {
  const kids = kidsMap(nodes);
  const out: TRow<N>[] = [];
  const walk = (id: string, depth: number) => {
    for (const n of sortSiblings(kids.get(id) ?? [], dir)) {
      const hasKids = (kids.get(n.id)?.length ?? 0) > 0;
      const open = hasKids && expanded.has(n.id);
      out.push({ node: n, depth, hasKids, open });
      if (open && depth < 12) walk(n.id, depth + 1);
    }
  };
  walk(root, 1);
  return out;
}

/** The series of the chart: the root's direct children (colours stay put when the table is re-sorted), the residual
 *  last. In the worker's order (NAICS sectors, GDP components), or alphabetical when `alpha` gives the label to sort
 *  by (price indices, as the reference lists their groups). */
export function legendNodes<N extends TNode>(nodes: N[], root: string, alpha?: (n: N) => string): N[] {
  const kids = nodes.filter((n) => (n.parent ?? "") === root);
  const main = kids.filter((n) => !n.is_residual);
  if (alpha) main.sort((a, b) => alpha(a).localeCompare(alpha(b), "en"));
  return [...main, ...kids.filter((n) => n.is_residual)];
}

// ------------------------------------------------------------------ tails and the link

export interface WmaState {
  ds: string | null; tr: string | null; range: Range | null; from: string | null; to: string | null;
  dim: Dim | null; group: string | null; method: string | null;
}

const DIM_WORDS: Record<string, Dim> = { CONTRIBUTION: "contribution", CONTRIB: "contribution", CTR: "contribution", GROWTH: "growth", LEVEL: "level", LEVELS: "level", WEIGHT: "weight", WEIGHTS: "weight" };

/** Reads "WMA IN.CPI YOY 5Y" style tails (any order; the command line upper-cases them): dataset id, transform, range
 *  preset or "2020-06-01..2025-05-31", dimension, SECTOR / CHANNEL, SIMPLE / EXACT. Unknown words are ignored; a word
 *  that is no keyword and no id is kept as `ds` only when nothing else claimed it (resolved later by the catalogue). */
export function parseTails(tails: string[]): WmaState {
  const st: WmaState = { ds: null, tr: null, range: null, from: null, to: null, dim: null, group: null, method: null };
  let loose: string | null = null;
  for (const raw of tails) {
    const w = String(raw).trim().toUpperCase();
    if (!w) continue;
    const r = /^(\d{4}-\d{2}(?:-\d{2})?)\.\.(\d{4}-\d{2}(?:-\d{2})?)$/.exec(w);
    if (r) { st.from = r[1].length === 7 ? `${r[1]}-01` : r[1]; st.to = r[2].length === 7 ? `${r[2]}-01` : r[2]; st.range = null; continue; }
    if ((RANGES as readonly string[]).includes(w)) { st.range = w as Range; continue; }
    const trw = w.replace(/%$/, "").replace(/-YOY$/, "").toLowerCase();
    if ((TRANSFORMS as readonly string[]).includes(trw)) { st.tr = trw; continue; }
    if (w === "3M/3M" || w === "3M/3M%") { st.tr = "qoq"; continue; }
    if (DIM_WORDS[w]) { st.dim = DIM_WORDS[w]; continue; }
    if (w === "SECTOR" || w === "CHANNEL") { st.group = w.toLowerCase(); continue; }
    if (w === "SIMPLE" || w === "EXACT") { st.method = w.toLowerCase(); continue; }
    if (/^[A-Z]{2}\.[A-Z0-9_]+$/.test(w)) { st.ds = w; continue; }
    if (/^[A-Z0-9.]{2,12}$/.test(w) && !loose) loose = w;
  }
  if (!st.ds && loose) st.ds = loose;
  return st;
}

/** A typed dataset word to a catalogue id: the id itself, its name part ("IPCA" → BR.IPCA, the first in catalogue
 *  order), or a country code ("IN" → the first dataset of India); null when nothing matches. */
export function resolveDs(word: string, ids: string[]): string | null {
  const w = word.trim().toUpperCase();
  if (!w) return null;
  if (ids.includes(w)) return w;
  return ids.find((id) => id.split(".")[1] === w) ?? ids.find((id) => id.startsWith(`${w}.`)) ?? null;
}

/** Tails of a state, defaults left out ("IN.CPI YOY 5Y", plus GROWTH / CHANNEL / EXACT when chosen). */
export function stateTails(s: WmaState, defaults: { method?: string | null; group?: string | null } = {}): string[] {
  const out: string[] = [];
  if (s.ds) out.push(s.ds);
  if (s.tr) out.push(s.tr.toUpperCase());
  if (s.from && s.to) out.push(`${s.from}..${s.to}`);
  else if (s.range) out.push(s.range);
  if (s.dim && s.dim !== "contribution") out.push(s.dim.toUpperCase());
  if (s.group && s.group !== (defaults.group ?? "sector")) out.push(s.group.toUpperCase());
  if (s.method && s.method !== (defaults.method ?? "simple")) out.push(s.method.toUpperCase());
  return out.filter(Boolean);
}

/** The command the Copy Link button puts on the clipboard: "WMA IN.CPI YOY 5Y". */
export const linkString = (s: WmaState, defaults: { method?: string | null; group?: string | null } = {}) => ["WMA", ...stateTails(s, defaults)].join(" ");

// ------------------------------------------------------------------ colours

/** The categorical palette of the bars, built only from the theme's series tokens: [token, token to mix with, share of
 *  the first]. Its order follows the reference screens (blue, sienna, lavender, yellow, teal, amber, pink, green …);
 *  colour 1 of the theme (white / navy) is left to the total line. */
export const PALETTE: [string, string | null, number][] = [
  ["--series-4", null, 1],             // blue
  ["--series-8", "--heat-down", 0.4],  // sienna
  ["--series-7", null, 1],             // lavender
  ["--series-2", null, 1],             // yellow
  ["--series-6", "--series-3", 0.7],   // teal
  ["--series-8", null, 1],             // amber
  ["--series-5", "--series-7", 0.5],   // pink
  ["--series-3", null, 1],             // green
  ["--series-7", "--series-4", 0.45],  // violet
  ["--series-2", "--series-3", 0.6],   // olive
  ["--series-6", null, 1],             // cyan
  ["--heat-down", null, 1],            // maroon
  ["--series-8", "--series-2", 0.5],   // gold
  ["--series-4", "--series-6", 0.5],   // sky
  ["--series-3", "--series-6", 0.5],   // sea green
  ["--series-5", null, 1],             // red
  // muted shades (mixed toward the panel background: deeper in dark, softer in light) for consumer spend
  ["--series-7", "--bg-panel", 0.55],  // 16 deep purple
  ["--heat-up", null, 1],              // 17 forest green
  ["--series-6", "--bg-panel", 0.55],  // 18 dark teal
  ["--series-4", "--bg-panel", 0.72],  // 19 dark blue
  ["--series-2", "--bg-panel", 0.72],  // 20 dark gold
];

/** US consumer spend: each NAICS sector keeps the colour it has on the reference screen (general merchandise violet,
 *  food services green, gasoline and motor vehicles blue …), whatever the legend order; channels too. Indexes PALETTE. */
export const SPEND_COLOR: Record<string, number> = {
  "441": 19, "447": 0, "452": 16, "722": 17, "454": 18, "445": 4, "444": 9, "451": 14, "442": 1, "446": 3, "453": 20,
  "443": 2, "448": 6, ONLINE: 18, INSTORE: 16, online: 18, "in-store": 16, in_store: 16,
};

/** Colour indexes for the legend's nodes: fixed ones first (`fixed` by id or NAICS code), the rest take the palette's
 *  unused colours in legend order; the residual is "resid". */
export function legendColors(nodes: { id: string; is_residual: boolean; naics?: string | null; channel?: string | null }[],
                             fixed?: Record<string, number>): Map<string, number | "resid"> {
  const out = new Map<string, number | "resid">();
  const used = new Set<number>();
  if (fixed) for (const n of nodes) {
    const f = fixed[n.id] ?? (n.naics ? fixed[n.naics] : undefined) ?? (n.channel && !n.naics ? fixed[n.channel] : undefined);
    if (!n.is_residual && f != null && !used.has(f)) { out.set(n.id, f); used.add(f); }
  }
  let ci = 0;
  for (const n of nodes) {
    if (out.has(n.id)) continue;
    if (n.is_residual) { out.set(n.id, "resid"); continue; }
    while (used.has(ci)) ci++;
    out.set(n.id, ci);
    used.add(ci);
  }
  return out;
}

/** Colour i as CSS (follows the theme by itself: for HTML swatches). Past the palette, its colours fade toward the
 *  muted text colour. */
export function paletteCss(i: number): string {
  const [a, b, p] = PALETTE[i % PALETTE.length];
  const base = b ? `color-mix(in srgb, var(${a}) ${Math.round(p * 100)}%, var(${b}))` : `var(${a})`;
  return i < PALETTE.length ? base : `color-mix(in srgb, ${base} ${i < 2 * PALETTE.length ? 62 : 40}%, var(--text-muted))`;
}

/** "#rgb" / "#rrggbb" / "rgb()" / "rgba()" → [r, g, b, a]; null otherwise. */
export function parseColor(s: string): [number, number, number, number] | null {
  const x = s.trim().toLowerCase();
  const h = /^#([0-9a-f]{3}|[0-9a-f]{6})$/.exec(x);
  if (h) {
    const n = parseInt(h[1].length === 3 ? [...h[1]].map((d) => d + d).join("") : h[1], 16);
    return [n >> 16, (n >> 8) & 255, n & 255, 1];
  }
  const m = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:\s*[,/]\s*([\d.]+)(%?))?\s*\)$/.exec(x);
  if (m) return [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : +m[4] / (m[5] ? 100 : 1)];
  return null;
}

const hex2 = (v: number) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, "0");
/** color-mix(in srgb, a p, b) computed: for the canvas, which gets plain colours. */
export function mixColor(a: string, b: string, p: number): string {
  const A = parseColor(a), B = parseColor(b);
  if (!A || !B) return A ? a : b;
  return `#${hex2(A[0] * p + B[0] * (1 - p))}${hex2(A[1] * p + B[1] * (1 - p))}${hex2(A[2] * p + B[2] * (1 - p))}`;
}

/** Colour i as a plain colour for the canvas; `tok` reads a token's current value. */
export function paletteColor(i: number, tok: (name: string) => string): string {
  const [a, b, p] = PALETTE[i % PALETTE.length];
  const base = b ? mixColor(tok(a), tok(b), p) : tok(a);
  return i < PALETTE.length ? base : mixColor(base, tok("--text-muted"), i < 2 * PALETTE.length ? 0.62 : 0.4);
}

/** True when black text reads better than white on `color` (relative luminance above ~0.4). */
export function darkTextOn(color: string): boolean {
  const c = parseColor(color);
  if (!c) return false;
  const lin = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]) > 0.4;
}

// ------------------------------------------------------------------ export

/** Rows of the exported table: label (indented by depth), ticker, the shown period columns, weight. */
export function exportRows(rows: { label: string; depth: number; ticker: string | null; values: (number | null)[]; weight: number | null }[],
                           cols: number[], digits: number): (string | number | null)[][] {
  const r = (v: number | null) => (v == null ? null : +v.toFixed(digits));
  return rows.map((x) => [`${"  ".repeat(Math.max(0, x.depth))}${x.label}`, x.ticker ?? "", ...cols.map((i) => r(x.values[i] ?? null)), x.weight == null ? null : +x.weight.toFixed(3)]);
}

/** File name of the export; a synthetic (DEMO) feed is marked in it, so DEMO numbers never leave as real data. */
export function exportName(ds: string, tr: string, dim: string, synthetic = false): string {
  return `${synthetic ? "DEMO_" : ""}WMA_${ds}_${tr}_${dim}`.replace(/[^\w.-]+/g, "_");
}

// ------------------------------------------------------------------ polling

/** Query of poll number `tries` while the worker builds a panel: each repeat poll gets its own URL (`poll=N`, ignored
 * by the worker), so the view cache never answers it with the earlier "loading" copy marked as a stale copy. */
export function pollQuery<Q extends Record<string, string | number | undefined | null>>(query: Q, tries: number): Q & { poll?: number } {
  return tries > 0 ? { ...query, poll: tries } : query;
}
