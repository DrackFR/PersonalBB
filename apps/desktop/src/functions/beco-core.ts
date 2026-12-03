// Pure logic of BECO (PersonalBB Economics hub) and FEDS (Fed Sentiment Tracker): tails, periods, the score colour
// scale, the sentence highlight segmentation of the reader, the chart layout (bars per document, rolling line, axes),
// sparkline data and the hub's tile directory. DOM-free and import-free: the screens (beco.ts, feds.ts) pass language
// pairs and formatted text in. Tests: tests/beco-core.test.ts.

// ------------------------------------------------------------------ FEDS state (tails)

export type Kind = "statement" | "minutes" | "speech" | "testimony";
export const KINDS: Kind[] = ["statement", "minutes", "speech", "testimony"];
export type KindSel = "all" | Kind;
export type Range = "1Y" | "2Y" | "5Y" | "MAX";
export const RANGES: Range[] = ["1Y", "2Y", "5Y", "MAX"];
/** Days back from `to` for each range. MAX is the longest span the worker reads at once (6 × 366 days, fedsent.MAX_DAYS). */
export const RANGE_DAYS: Record<Range, number> = { "1Y": 365, "2Y": 730, "5Y": 1826, MAX: 2196 };
/** The speeches / testimony archive starts here (fedsent.OLDEST). */
export const OLDEST = "2006-01-01";
export type Tab = "DOCS" | "SPEAKERS" | "METHOD";
export const TABS: Tab[] = ["DOCS", "SPEAKERS", "METHOD"];
export const WINDOWS = [30, 60, 90, 180, 365];

export interface FedsState { kind: KindSel; range: Range; tab: Tab; window: number }
export const DEFAULT_STATE: FedsState = { kind: "all", range: "2Y", tab: "DOCS", window: 90 };

const KIND_WORDS: Record<string, Kind> = {
  STATEMENT: "statement", STATEMENTS: "statement", STMT: "statement", COMUNICADO: "statement", COMUNICADOS: "statement",
  MINUTES: "minutes", MINS: "minutes", ATA: "minutes", ATAS: "minutes",
  SPEECH: "speech", SPEECHES: "speech", DISCURSO: "speech", DISCURSOS: "speech",
  TESTIMONY: "testimony", TESTIMONIES: "testimony", DEPOIMENTO: "testimony", DEPOIMENTOS: "testimony",
};
const TAB_WORDS: Record<string, Tab> = {
  DOCS: "DOCS", DOCUMENTS: "DOCS", DOCUMENTOS: "DOCS", SPEAKERS: "SPEAKERS", DIRIGENTES: "SPEAKERS", METHOD: "METHOD", METODO: "METHOD", "MÉTODO": "METHOD",
};

/** FEDS [STATEMENTS|MINUTES|SPEECHES|TESTIMONY|ALL] [1Y|2Y|5Y|MAX] [DOCS|SPEAKERS|METHOD] [W<days>]; unknown words are ignored. */
export function parseTails(tails: string[]): FedsState {
  const st: FedsState = { ...DEFAULT_STATE };
  for (const raw of tails) {
    const w = String(raw).trim().toUpperCase();
    if (!w) continue;
    if (w === "ALL" || w === "TODOS") st.kind = "all";
    else if (KIND_WORDS[w]) st.kind = KIND_WORDS[w];
    else if ((RANGES as string[]).includes(w)) st.range = w as Range;
    else if (TAB_WORDS[w]) st.tab = TAB_WORDS[w];
    else if (/^W\d{1,3}$/.test(w)) {
      const n = Number(w.slice(1));
      if (n >= 7 && n <= 730) st.window = n;
    }
  }
  return st;
}

/** The shortest tails that give `st` back (defaults left out). */
export function toTails(st: FedsState): string[] {
  const out: string[] = [];
  if (st.kind !== "all") out.push({ statement: "STATEMENTS", minutes: "MINUTES", speech: "SPEECHES", testimony: "TESTIMONY" }[st.kind]);
  if (st.range !== DEFAULT_STATE.range) out.push(st.range);
  if (st.tab !== DEFAULT_STATE.tab) out.push(st.tab);
  if (st.window !== DEFAULT_STATE.window) out.push(`W${st.window}`);
  return out;
}

// ------------------------------------------------------------------ dates

const DAY = 86_400_000;
/** Days since the epoch of an ISO date (UTC). NaN when it is not one. */
export const dayNum = (iso: string) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) / DAY : NaN;
};
export const isoOf = (day: number) => new Date(day * DAY).toISOString().slice(0, 10);

/** The from / to of a range ending on `today` (never before the archive starts). */
export function periodOf(range: Range, today: string): { from: string; to: string } {
  const to = dayNum(today);
  const from = Math.max(to - RANGE_DAYS[range], dayNum(OLDEST));
  return { from: isoOf(from), to: isoOf(to) };
}

// ------------------------------------------------------------------ the score colour scale

export type Side = "hawk" | "dove" | "flat" | "none";
export interface Tone { side: Side; /** percent of the side's colour mixed into the panel colour, 15–60 */ mix: number }

/** Where a score (−1 dovish … +1 hawkish) sits on the diverging scale: the side and how much colour its cell gets.
 *  null → "none" (not scored or nothing matched: shown as "—", never as zero); |s| < 0.05 → "flat". The mix stops at
 *  60 % so the theme's primary text stays readable on it in both themes (about 7:1). */
export function tone(score: number | null | undefined): Tone {
  if (score == null || Number.isNaN(score)) return { side: "none", mix: 0 };
  const a = Math.min(1, Math.abs(score));
  if (a < 0.05) return { side: "flat", mix: 0 };
  const mix = Math.round((0.12 + 0.48 * a) * 20) * 5; // steps of 5 %: 15 … 60
  return { side: score > 0 ? "hawk" : "dove", mix };
}

/** "+0.53" / "−0.48" / "0.00" with a real minus sign; null → "—". `sep` is the decimal separator of the language. */
export function signed(x: number | null | undefined, digits = 2, sep = "."): string {
  if (x == null || Number.isNaN(x)) return "—";
  const r = Number(x.toFixed(digits));
  const body = Math.abs(r).toFixed(digits).replace(".", sep);
  return r > 0 ? `+${body}` : r < 0 ? `−${body}` : body;
}

// ------------------------------------------------------------------ reader: sentence highlight segmentation

export interface Match {
  start: number; end: number; text: string; polarity: "hawk" | "dove"; weight: number; base?: number; topic: string; rule: string;
  kind: "phrase" | "pair"; negated: boolean; intensity: number; modifier?: string | null; subject?: string; cue?: string;
}
export interface Sentence { i: number; text: string; h?: boolean; hawk: number; dove: number; score: number | null; matches: Match[] }
export interface Segment { text: string; m: Match | null }

/** Splits a sentence into plain and matched pieces for highlighting. Offsets are clamped to the text, matches are taken
 *  in order of start (the longer first at the same start) and one that overlaps an earlier one is dropped, so the
 *  pieces always join back into the sentence. */
export function segments(text: string, matches: Match[] | null | undefined): Segment[] {
  const n = text.length;
  const ms = (matches ?? [])
    .map((m) => ({ m, s: Math.max(0, Math.min(n, Math.trunc(m.start))), e: Math.max(0, Math.min(n, Math.trunc(m.end))) }))
    .filter((x) => Number.isFinite(x.s) && Number.isFinite(x.e) && x.e > x.s)
    .sort((a, b) => a.s - b.s || b.e - a.e);
  const out: Segment[] = [];
  let at = 0;
  for (const x of ms) {
    if (x.s < at) continue;
    if (x.s > at) out.push({ text: text.slice(at, x.s), m: null });
    out.push({ text: text.slice(x.s, x.e), m: x.m });
    at = x.e;
  }
  if (at < n || !out.length) out.push({ text: text.slice(at), m: null });
  return out;
}

/** Every match of a document, strongest first (weight, then order in the text), with the sentence it is in. */
export function allMatches(sentences: Sentence[]): { s: number; m: Match }[] {
  const out: { s: number; m: Match; k: number }[] = [];
  let k = 0;
  for (const s of sentences) for (const m of s.matches ?? []) out.push({ s: s.i, m, k: k++ });
  out.sort((a, b) => b.m.weight - a.m.weight || a.k - b.k);
  return out.map(({ s, m }) => ({ s, m }));
}

// ------------------------------------------------------------------ the index chart

export interface IndexPoint { date: string; score: number; kind: string; rolling: number | null; n_window?: number; speaker?: string | null; url: string }
export interface ChartBox { w: number; h: number; padL: number; padR: number; padT: number; padB: number }
export interface Bar { x: number; y: number; w: number; h: number; side: "hawk" | "dove" | "flat"; i: number }
export interface Layout {
  bars: Bar[]; line: string; zeroY: number; plot: { x0: number; x1: number; y0: number; y1: number };
  yTicks: { v: number; y: number }[]; xs: number[];
  x(iso: string): number; y(v: number): number;
}

/** Positions of the per-document bars (from zero to the score), the rolling-mean path and the y ticks, for the
 *  period from–to in a w × h box. The y scale is fixed at −1 … +1 (the score's own bounds), so ranges compare.
 *  `tail`: the rolling value as of a later day (the headline's "today"), which extends the line without a bar. */
export function layoutChart(points: IndexPoint[], from: string, to: string, box: ChartBox, tail?: { date: string; rolling: number | null } | null): Layout {
  const d0 = dayNum(from), d1 = Math.max(dayNum(to), d0 + 1);
  const x0 = box.padL, x1 = Math.max(box.padL + 10, box.w - box.padR);
  const y0 = box.padT, y1 = Math.max(box.padT + 10, box.h - box.padB);
  const x = (iso: string) => x0 + ((dayNum(iso) - d0) / (d1 - d0)) * (x1 - x0);
  const y = (v: number) => y0 + ((1 - Math.max(-1, Math.min(1, v))) / 2) * (y1 - y0);
  const zeroY = y(0);
  const bw = Math.max(1.5, Math.min(7, ((x1 - x0) / (d1 - d0)) * 0.9));
  const pts = points.filter((p) => dayNum(p.date) >= d0 && dayNum(p.date) <= d1);
  const bars: Bar[] = [];
  const xs: number[] = [];
  pts.forEach((p) => {
    const cx = x(p.date);
    xs.push(cx);
    const yv = y(p.score);
    const side = Math.abs(p.score) < 0.05 ? "flat" : p.score > 0 ? "hawk" : "dove";
    const top = Math.min(yv, zeroY), hh = Math.max(1, Math.abs(yv - zeroY));
    bars.push({ x: cx - bw / 2, y: side === "flat" ? zeroY - 0.5 : top, w: bw, h: side === "flat" ? 1 : hh, side, i: points.indexOf(p) });
  });
  let line = "";
  let pen = false;
  const lastDay = pts.length ? dayNum(pts[pts.length - 1].date) : -Infinity;
  const linePts: { date: string; rolling: number | null }[] = tail && tail.rolling != null && dayNum(tail.date) > lastDay && dayNum(tail.date) <= d1 ? [...pts, tail] : pts;
  for (const p of linePts) {
    if (p.rolling == null) { pen = false; continue; }
    line += `${pen ? "L" : "M"}${x(p.date).toFixed(1)},${y(p.rolling).toFixed(1)}`;
    pen = true;
  }
  const yTicks = [1, 0.5, 0, -0.5, -1].map((v) => ({ v, y: y(v) }));
  return { bars, line, zeroY, plot: { x0, x1, y0, y1 }, yTicks, xs, x, y };
}

export interface XTick { iso: string; x: number; label: string; year: string | null }

/** Date ticks for the period: monthly up to ~13 months, quarterly up to ~3 years, then half-yearly (yearly past 8
 *  years); the year is printed under January and under the first tick. `months`: 12 short month names. */
export function xTicks(from: string, to: string, x: (iso: string) => number, months: string[]): XTick[] {
  const d0 = dayNum(from), d1 = dayNum(to);
  const span = d1 - d0;
  const step = span <= 400 ? 1 : span <= 1100 ? 3 : span <= 2950 ? 6 : 12;
  const a = new Date(d0 * DAY);
  let y = a.getUTCFullYear(), m = a.getUTCMonth() + 1; // first whole month after `from`
  if (m > 11) { m = 0; y++; }
  while (m % step !== 0) { m++; if (m > 11) { m = 0; y++; } }
  const out: XTick[] = [];
  for (let guard = 0; guard < 400; guard++) {
    const iso = `${y}-${String(m + 1).padStart(2, "0")}-01`;
    if (dayNum(iso) > d1) break;
    if (dayNum(iso) >= d0) out.push({ iso, x: x(iso), label: months[m] ?? String(m + 1), year: m === 0 || !out.length ? String(y) : null });
    m += step;
    while (m > 11) { m -= 12; y++; }
  }
  return out;
}

/** Index of the point whose x is nearest to `px` (xs sorted ascending); -1 when there is none. */
export function nearest(xs: number[], px: number): number {
  if (!xs.length) return -1;
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (xs[mid] < px) lo = mid; else hi = mid;
  }
  return Math.abs(xs[lo] - px) <= Math.abs(xs[hi] - px) ? lo : hi;
}

/** FOMC statement dates inside the period, oldest first, with their scores (null while pending): the chart's markers. */
export function statementMarks(docs: { kind: string; date: string; score: number | null; url: string }[], from: string, to: string) {
  const d0 = dayNum(from), d1 = dayNum(to);
  return docs.filter((d) => d.kind === "statement" && dayNum(d.date) >= d0 && dayNum(d.date) <= d1)
    .map((d) => ({ date: d.date, score: d.score, url: d.url }))
    .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
}

/** The rolling values of the index for a sparkline: oldest first, gaps dropped, at most `max` points (evenly thinned,
 *  the last one always kept). */
export function sparkData(points: { rolling: number | null }[], max = 80): number[] {
  const vs = points.map((p) => p.rolling).filter((v): v is number => v != null && !Number.isNaN(v));
  if (vs.length <= max) return vs;
  const out: number[] = [];
  const step = (vs.length - 1) / (max - 1);
  for (let i = 0; i < max; i++) out.push(vs[Math.round(i * step)]);
  out[out.length - 1] = vs[vs.length - 1];
  return out;
}

// ------------------------------------------------------------------ BECO polling

interface HubFed { status?: string; building?: boolean }

/** BECO keeps polling while a block is loading or the FEDS download is still reading documents: the FEDS headline can
 *  be ready on the first few documents while the rest of its window is still being read. */
export function hubWaiting(d: { loading?: string[] | null; fedsent?: HubFed | null } | null | undefined): boolean {
  return (d?.loading?.length ?? 0) > 0 || d?.fedsent?.status === "loading" || !!d?.fedsent?.building;
}

/** Polls BECO makes at most: more while the FEDS download is reading (it can take a few minutes on a first open). */
export const pollCap = (fed: HubFed | null | undefined) => (fed?.building ? 120 : 30);

/** Whether BECO reads the 12-month index again: once the block is ok, on every poll while the download is still
 *  building, and once more after it finished (`finalRead`: the last read saw a finished download). */
export const fedReload = (fed: HubFed | null | undefined, finalRead: boolean) => !finalRead && fed?.status === "ok";

/** A diverging bar inside a cell: left offset and width in percent of the cell for a value on −1 … +1, from the middle. */
export function divBar(v: number | null | undefined): { left: number; width: number; side: "hawk" | "dove" | "flat" } | null {
  if (v == null || Number.isNaN(v)) return null;
  const a = Math.min(1, Math.abs(v));
  const w = Math.max(0.5, a * 50);
  return v >= 0 ? { left: 50, width: w, side: a < 0.05 ? "flat" : "hawk" } : { left: 50 - w, width: w, side: a < 0.05 ? "flat" : "dove" };
}

// ------------------------------------------------------------------ documents

export interface DocRow {
  date: string; kind: Kind; title: string | null; speaker: string | null; role?: string | null; url: string; scored: boolean;
  score: number | null; hawk: number | null; dove: number | null; hits: number | null; words: number | null; in_index: boolean;
  meeting?: string | null; date_estimated?: boolean; net_per_1000?: number | null;
  top_phrases?: { text: string; polarity: "hawk" | "dove"; weight: number }[];
}

/** Why a document has no score: "pending" (not read yet), "nosignal" (read, fewer cues than min_hits or none), or null
 *  when it is scored and in the index. */
export function docState(d: Pick<DocRow, "scored" | "score" | "in_index">): "pending" | "nosignal" | null {
  if (!d.scored) return "pending";
  return d.in_index ? null : "nosignal";
}

/** Counts per kind of the listed documents (for the kind selector's labels). */
export function kindCounts(docs: { kind: string }[]): Record<KindSel, number> {
  const c: Record<KindSel, number> = { all: docs.length, statement: 0, minutes: 0, speech: 0, testimony: 0 };
  for (const d of docs) if ((KINDS as string[]).includes(d.kind)) c[d.kind as Kind]++;
  return c;
}

/** The documents a table shows: one speaker's (null = all), newest first; `indexOnly` drops pending / no-signal ones. */
export function filterDocs<T extends DocRow>(docs: T[], o: { speaker?: string | null; indexOnly?: boolean } = {}): T[] {
  return docs.filter((d) => (!o.speaker || d.speaker === o.speaker) && (!o.indexOnly || d.in_index))
    .sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0));
}

// ------------------------------------------------------------------ BECO: the tile directory

export interface DirEntry { fn: string; title: [string, string]; what: [string, string] }
export interface Tile { n: number; fn: string; /** mnemonic printed on the tile (ECO for the calendar) */ code: string; title: [string, string]; what: [string, string] }

/** The hub's numbered tiles, in the screen's order (the reference's: analyzer, forecasts, trade, calendars, statistics,
 *  Fed sentiment, surprises, rate probabilities, nowcasts, then the rest). Titles are the hub's own; the one-line
 *  description comes from the worker's directory when it has the function, else from here. Functions of the worker's
 *  directory not in this list are appended. */
export const TILE_ORDER: { fn: string; code: string; title: [string, string]; what: [string, string] }[] = [
  { fn: "WMA", code: "WMA", title: ["Analisador de contribuições", "Contributions Analyzer"], what: ["Quanto cada componente contribui para a variação do agregado.", "How much each component adds to the headline change."] },
  { fn: "ECFC", code: "ECFC", title: ["Projeções econômicas", "Economic Forecasts"], what: ["Projeções por país e ano, oficiais e de mercado.", "Forecasts by country and year, official and private."] },
  { fn: "ECTR", code: "ECTR", title: ["Comércio exterior", "Trade"], what: ["Fluxos bilaterais, concentração e valor adicionado.", "Bilateral flows, concentration and value added."] },
  { fn: "CAL", code: "ECO", title: ["Calendários econômicos", "Economic Calendars"], what: ["Divulgações e decisões por país, com consenso, anterior e atual.", "Releases and decisions by country with consensus, prior and actual."] },
  { fn: "ECST", code: "ECST", title: ["Estatísticas econômicas mundiais", "World Economic Statistics"], what: ["Indicadores por país numa árvore de conceitos.", "Indicators by country in a concept tree."] },
  { fn: "FEDS", code: "FEDS", title: ["Sentimento do Fed", "Fed Sentiment"], what: ["Índice hawkish/dovish dos textos do Fed.", "Hawkish/dovish index of Fed texts."] },
  { fn: "SURP", code: "SURP", title: ["Surpresas", "Surprises"], what: ["Atual contra o consenso antes da divulgação.", "Actual against the pre-release consensus."] },
  { fn: "WIRP", code: "WIRP", title: ["Probabilidades de juros", "Rate Probabilities"], what: ["Juros implícitos por reunião do Copom e do FOMC.", "Implied rates per Copom and FOMC meeting."] },
  { fn: "NOWC", code: "NOWC", title: ["Nowcasts", "Nowcasts"], what: ["Modelo de um fator para o IBC-Br do mês e o PIB do trimestre.", "One-factor model for this month's IBC-Br and the quarter's GDP."] },
  { fn: "FOCUS", code: "FOCUS", title: ["Expectativas de mercado", "Market Expectations"], what: ["Medianas da pesquisa Focus do BCB.", "BCB Focus survey medians."] },
  { fn: "INFL", code: "INFL", title: ["Inflação", "Inflation"], what: ["IPCA por grupo, núcleos, difusão e CPI dos EUA.", "IPCA by group, cores, diffusion and US CPI."] },
  { fn: "CENB", code: "CENB", title: ["Bancos centrais", "Central Banks"], what: ["Calendário, comunicados e atas do Copom e do FOMC.", "Copom and FOMC calendar, statements and minutes."] },
  { fn: "CALC", code: "CALC", title: ["Bancada macro", "Macro Workbench"], what: ["Fórmulas sobre séries econômicas.", "Formulas over economic series."] },
  { fn: "VINT", code: "VINT", title: ["Safras e revisões", "Vintages and Revisions"], what: ["Primeira divulgação contra o valor atual.", "First print against the current value."] },
];

export function tiles(directory: DirEntry[] | null | undefined): Tile[] {
  const dir = new Map((directory ?? []).map((d) => [d.fn, d]));
  const out: Tile[] = TILE_ORDER.map((x, i) => ({ n: i + 1, fn: x.fn, code: x.code, title: x.title, what: dir.get(x.fn)?.what ?? x.what }));
  for (const d of directory ?? []) {
    if (!out.some((x) => x.fn === d.fn)) out.push({ n: out.length + 1, fn: d.fn, code: d.fn, title: d.title, what: d.what });
  }
  return out;
}

// ------------------------------------------------------------------ BECO: lists

export interface CalEvent { id?: string; at: string | null; date: string; time_known?: boolean; country: string; title: [string, string]; importance: number; ref?: string | null;
  consensus?: { text?: string | null; value?: number | null } | null; prior?: { text?: string | null; value?: number | null } | null; source?: string; cmd?: string | null; url?: string | null }

/** Events not past yet (an event without a time counts until the end of its day), soonest first. */
export function upcoming(events: CalEvent[] | null | undefined, nowMs: number, limit = 25): CalEvent[] {
  const key = (e: CalEvent) => (e.at ? Date.parse(e.at) : dayNum(e.date) * DAY + DAY - 1);
  return (events ?? []).filter((e) => key(e) >= nowMs - 60_000).sort((a, b) => key(a) - key(b)).slice(0, limit);
}

/** A consensus / prior figure as text: the source's own text, else the value, else "—". */
export const figText = (f: { text?: string | null; value?: number | null } | null | undefined) =>
  f?.text ?? (f?.value != null ? String(f.value) : "—");

/** Release counts per day of the next days, for the calendar tile's mini bars (index 0 = today). */
export function perDay(events: CalEvent[], today: string, days = 7): number[] {
  const d0 = dayNum(today);
  const out = Array.from({ length: days }, () => 0);
  for (const e of events) {
    const k = dayNum(e.date) - d0;
    if (k >= 0 && k < days) out[k]++;
  }
  return out;
}
