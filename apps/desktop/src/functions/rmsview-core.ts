// Pure logic of RMSI (idea pipeline grid) and RMST (research tearsheet), docs/rms.md: the route shapes, filtering /
// grouping / sorting of pipeline rows, number formats of the grid, the scale and time-axis maths of the lifecycle and
// weight charts (rmschart.ts), step lines with gaps, the word diff of thesis versions and the thesis-tracking checks.
// No DOM, no imports: unit-tested in tests/rmsview-core.test.ts.

export type N = number | null | undefined;
export type Lang = "pt" | "en";

// ------------------------------------------------------------------ shapes (docs/rms.md "Routes", rmsviews.py)

export interface NoteRef { id: number; title: string; doc_date?: string | null }
export interface PipeRow {
  ticker: string; name?: string | null; flag?: string | null; currency?: string | null; last?: N; last_date?: string | null;
  stage?: string | null; stage_since?: string | null; days_in_stage?: N; px_at_stage?: N; px_chg_in_stage?: N;
  rec?: string | null; rec_since?: string | null; px_at_rec?: N; px_chg_since_rec?: N;
  base_pt?: N; bull_pt?: N; bear_pt?: N; exp_return?: N; bull_return?: N; bear_return?: N; risk_reward?: N;
  theme?: string | null; analyst?: string | null; conviction?: string | number | null; weight?: N;
  last_note?: NoteRef | null; n_notes?: number | null; error?: string | null;
}
export interface PipeStage { value: string; order: number; label?: string; color?: string; count?: number; rows: PipeRow[] }
export interface Pipeline {
  field?: string; asof?: string | null; stages: PipeStage[]; totals?: { ideas?: number; invested?: number };
  errors?: Record<string, string>; source?: string;
}

export type Pair = [string, number | null];
export interface Marker { date: string; kind: "note" | "stage" | "rec" | "target" | string; label?: string; doc_id?: number | null; value?: N }
export interface Lifecycle {
  ticker: string; from?: string; index?: { ticker?: string; name?: string | null } | null;
  price: Pair[]; index_series?: Pair[]; lines?: { base?: Pair[]; bull?: Pair[]; bear?: Pair[] };
  markers?: Marker[]; last?: { price?: N; index?: N; base?: N; bull?: N; bear?: N }; error?: string;
}
/** kind "target" = an ALOC model's target weight (allocation.target_weights), drawn as a dashed step line. */
export interface Weights { ticker: string; portfolios: { key: string; name: string; series: Pair[]; last?: N; kind?: string }[]; source?: string; note?: string; error?: string }

/** Pipeline stages in order (rms.STAGES): the menus work before the pipeline has loaded. */
export const STAGES: { value: string; order: number }[] = [
  { value: "IDEA", order: 1 }, { value: "WIP", order: 2 }, { value: "ACTIVE", order: 3 }, { value: "APPROVED", order: 4 },
  { value: "INVESTED", order: 5 }, { value: "EXITED", order: 6 }, { value: "PASSED", order: 7 },
];
export const RECS = ["Buy", "Add", "Hold", "Reduce", "Sell"];
export const F_STAGE = "UD_BUYSIDE_EQ_IDEA_STAGE";
export const F = {
  stage: F_STAGE, rec: "UD_BUYSIDE_EQ_REC", base: "UD_BUYSIDE_EQ_TARGET_PX", bull: "UD_BUYSIDE_EQ_BULL_TARGET",
  bear: "UD_BUYSIDE_EQ_BEAR_TARGET", thesis: "UD_BUYSIDE_EQ_THESIS", theme: "UD_BUYSIDE_EQ_THEME",
  analyst: "UD_BUYSIDE_EQ_ANALYST", peers: "UD_BUYSIDE_EQ_PEER_GROUP", universe: "UD_BUYSIDE_EQ_FACTOR_UNIVERSE",
  esgInternal: "UD_BUYSIDE_EQ_ESG_INTERNAL", esgMsci: "UD_BUYSIDE_EQ_ESG_MSCI", esgSust: "UD_BUYSIDE_EQ_ESG_SUSTAINALYTICS",
  esgScore: "UD_BUYSIDE_EQ_ESG_SCORE",
} as const;
export const ESG_FIELDS = [F.esgInternal, F.esgMsci, F.esgSust, F.esgScore];

/** The design token of a stage's pill ("--stage-wip"); unknown stages take the IDEA colour. */
export function stageToken(stage: string | null | undefined): string {
  const s = String(stage ?? "").toLowerCase();
  return STAGES.some((x) => x.value.toLowerCase() === s) ? `--stage-${s}` : "--stage-idea";
}
export const stageOrder = (stage: string | null | undefined): number => STAGES.find((x) => x.value === String(stage ?? "").toUpperCase())?.order ?? 99;

// ------------------------------------------------------------------ filters, grouping, sorting

export interface PipeFilter { stages: string[]; analyst: string; theme: string; q: string }
export const emptyFilter = (): PipeFilter => ({ stages: [], analyst: "", theme: "", q: "" });

const fold = (s: unknown) => String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

export function rowMatches(r: PipeRow, f: PipeFilter): boolean {
  if (f.stages.length && !f.stages.includes(String(r.stage ?? "").toUpperCase())) return false;
  if (f.analyst && fold(r.analyst) !== fold(f.analyst)) return false;
  if (f.theme && fold(r.theme) !== fold(f.theme)) return false;
  const q = fold(f.q).trim();
  if (!q) return true;
  const hay = fold([r.ticker, r.name, r.theme, r.analyst, r.rec, r.stage, r.last_note?.title].filter(Boolean).join(" "));
  return q.split(/\s+/).every((w) => hay.includes(w));
}

export type SortDir = "asc" | "desc";
export interface Sort { key: string; dir: SortDir }

/** Sort value of a pipeline row for a column key (null = blank, always last). */
export function sortValue(r: PipeRow, key: string): number | string | null {
  switch (key) {
    case "ticker": return r.ticker;
    case "flag": return r.flag || null;
    case "name": return r.name ?? null;
    case "last": return num(r.last);
    case "stage": return r.stage ? stageOrder(r.stage) : null;
    case "days": return num(r.days_in_stage);
    case "pxs": return num(r.px_chg_in_stage);
    case "rec": return r.rec ? (RECS.indexOf(r.rec) + 1 || 99) : null;
    case "pxr": return num(r.px_chg_since_rec);
    case "base": return num(r.base_pt);
    case "exp": return num(r.exp_return);
    case "bull": return num(r.bull_pt);
    case "bear": return num(r.bear_pt);
    case "rr": return num(r.risk_reward);
    case "theme": return r.theme || null;
    case "analyst": return r.analyst || null;
    case "conviction": return r.conviction == null || r.conviction === "" ? null : Number.isFinite(Number(r.conviction)) ? Number(r.conviction) : String(r.conviction);
    case "weight": return num(r.weight);
    case "note": return r.last_note?.doc_date ?? null;
    default: return null;
  }
}
const num = (v: N): number | null => (v == null || !Number.isFinite(v) ? null : v);

/** Stable sort, blanks last in both directions; numbers before text. */
export function sortPipe(rows: readonly PipeRow[], sort: Sort | null): PipeRow[] {
  const idx = rows.map((r, i) => ({ r, i, v: sort ? sortValue(r, sort.key) : null }));
  if (!sort) return rows.slice();
  const sign = sort.dir === "desc" ? -1 : 1;
  idx.sort((a, b) => {
    const an = a.v === null, bn = b.v === null;
    if (an || bn) return an && bn ? a.i - b.i : an ? 1 : -1;
    let c: number;
    if (typeof a.v === "number" && typeof b.v === "number") c = a.v - b.v;
    else if (typeof a.v === "number") c = -1;
    else if (typeof b.v === "number") c = 1;
    else c = fold(a.v).localeCompare(fold(b.v), undefined, { numeric: true });
    return c ? c * sign : a.i - b.i;
  });
  return idx.map((x) => x.r);
}

export interface Group { stage: PipeStage; rows: PipeRow[] }

/** Stages in order with their filtered, sorted rows; empty stages are left out (image 1 hides stage 4). */
export function groupPipeline(p: Pipeline | null | undefined, f: PipeFilter, sort: Sort | null): Group[] {
  const stages = (p?.stages ?? []).slice().sort((a, b) => (a.order ?? 99) - (b.order ?? 99));
  return stages.map((s) => ({ stage: s, rows: sortPipe((s.rows ?? []).filter((r) => rowMatches(r, f)), sort) })).filter((g) => g.rows.length > 0);
}

export const allRows = (p: Pipeline | null | undefined): PipeRow[] => (p?.stages ?? []).flatMap((s) => s.rows ?? []);

/** Distinct non-empty values of a text column, sorted (case and accents ignored, first spelling kept). */
export function distinct(rows: readonly PipeRow[], key: "analyst" | "theme"): string[] {
  const m = new Map<string, string>();
  for (const r of rows) { const v = String(r[key] ?? "").trim(); if (v && !m.has(fold(v))) m.set(fold(v), v); }
  return [...m.values()].sort((a, b) => fold(a).localeCompare(fold(b)));
}

/** Next sort for a click on a column: new column → its natural direction; same column → flip. */
export function nextSort(cur: Sort | null, key: string, numeric: boolean): Sort {
  if (cur?.key === key) return { key, dir: cur.dir === "asc" ? "desc" : "asc" };
  return { key, dir: numeric ? "desc" : "asc" };
}

// ------------------------------------------------------------------ number formats of the grid

const locale = (lang: Lang) => (lang === "en" ? "en-US" : "pt-BR");

export function fmtNum(v: N, digits: number, lang: Lang): string {
  if (v == null || !Number.isFinite(v)) return "";
  return new Intl.NumberFormat(locale(lang), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v);
}

/** Price digits in the grid: "auto" = whole numbers from 100 (image 1: 130, 2,280, 218,000), one decimal from 10,
 *  two below; "0" / "2" fixed. */
export type PxMode = "auto" | "0" | "2";
export function pxDigits(v: N, mode: PxMode = "auto"): number {
  if (mode === "0") return 0;
  if (mode === "2") return 2;
  const a = Math.abs(v ?? 0);
  return a >= 100 ? 0 : a >= 10 ? 1 : 2;
}
export const fmtPx = (v: N, lang: Lang, mode: PxMode = "auto") => fmtNum(v, pxDigits(v, mode), lang);

/** "+1.2%" / "-22.5%" from a ratio (0.012); blank when missing. */
export function signedPct(v: N, lang: Lang, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return "";
  const x = v * 100;
  const r = Number(x.toFixed(digits));
  return `${r > 0 ? "+" : r < 0 ? "-" : ""}${fmtNum(Math.abs(x), digits, lang)}%`;
}
export const signOf = (v: N): "up" | "down" | "" => (v == null || !Number.isFinite(v) || Math.abs(v) < 5e-5 ? "" : v > 0 ? "up" : "down");

/** "KRKNF US" / "PETR4 BZ" from the terminal's own label ("KRKNF US Equity"). */
export const shortLabel = (label: string) => label.replace(/\s+(Equity|Comdty|Curncy|Index)$/i, "");

// ------------------------------------------------------------------ chart maths (rmschart.ts)

const DAY = 864e5;
/** ISO date → UTC ms (NaN when unreadable). */
export const dayMs = (iso: string): number => Date.parse(`${String(iso).slice(0, 10)}T00:00:00Z`);
export const isoDay = (ms: number): string => new Date(ms).toISOString().slice(0, 10);

/** Points with a time and a finite value, in time order (nulls kept as gaps: v = null). */
export function toPoints(series: readonly Pair[] | null | undefined): { t: number; v: number | null }[] {
  const out = (series ?? []).map(([d, v]) => ({ t: dayMs(d), v: v == null || !Number.isFinite(v) ? null : v })).filter((p) => Number.isFinite(p.t));
  return out.sort((a, b) => a.t - b.t);
}

export function extent(...lists: (readonly { v: number | null }[])[]): [number, number] | null {
  let lo = Infinity, hi = -Infinity;
  for (const l of lists) for (const p of l) if (p.v != null) { if (p.v < lo) lo = p.v; if (p.v > hi) hi = p.v; }
  return lo <= hi ? [lo, hi] : null;
}

/** Round axis ticks covering [lo, hi] with about `count` steps of 1, 2, 2.5 or 5 × 10^k. */
export function niceTicks(lo: number, hi: number, count = 5): { lo: number; hi: number; step: number; ticks: number[] } {
  if (!(hi > lo)) { const pad = Math.abs(lo) * 0.05 || 1; lo -= pad; hi += pad; }
  const raw = (hi - lo) / Math.max(1, count);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag;
  const a = Math.floor(lo / step) * step, b = Math.ceil(hi / step) * step;
  const ticks: number[] = [];
  for (let x = a; x <= b + step / 2; x += step) ticks.push(Number(x.toFixed(10)));
  return { lo: a, hi: b, step, ticks };
}

/** Digits for axis labels of a given step. */
export function stepDigits(step: number): number {
  const s = String(Number(step.toFixed(10)));
  const i = s.indexOf(".");
  return i < 0 || /e/i.test(s) ? 0 : Math.min(6, s.length - i - 1);
}

export interface TimeTick { t: number; label: string; year?: string }

/** Date-axis ticks between t0 and t1 for a plot `width` px wide: half months (15th and month end, image 4), months,
 *  quarters or years — the densest that leaves ~50 px a label. The first tick of each year carries the year. */
export function timeTicks(t0: number, t1: number, width: number, lang: Lang): TimeTick[] {
  if (!(t1 > t0) || width <= 0) return [];
  const maxN = Math.max(2, Math.floor(width / 50));
  const spanDays = (t1 - t0) / DAY;
  const fmtMd = new Intl.DateTimeFormat(lang === "en" ? "en-US" : "pt-BR", { month: "short", day: "numeric", timeZone: "UTC" });
  const fmtM = new Intl.DateTimeFormat(lang === "en" ? "en-US" : "pt-BR", { month: "short", timeZone: "UTC" });
  const clean = (s: string) => s.replace(/\.$/, "").replace(/ de /, " ");
  const cands: { n: number; gen: () => { t: number; label: string }[] }[] = [];
  const start = new Date(t0);
  const y0 = start.getUTCFullYear(), m0 = start.getUTCMonth();
  const months = (every: number) => {
    const out: { t: number; label: string }[] = [];
    for (let i = 0; ; i++) {
      const d = Date.UTC(y0, m0 + i, 1);
      if (d > t1) break;
      const mm = new Date(d).getUTCMonth();
      if (d >= t0 && mm % every === 0) out.push({ t: d, label: clean(fmtM.format(d)) });
    }
    return out;
  };
  // half months: the 15th and the last day of each month
  cands.push({ n: Math.ceil(spanDays / 15.2), gen: () => {
    const out: { t: number; label: string }[] = [];
    for (let i = 0; ; i++) {
      const mid = Date.UTC(y0, m0 + i, 15), end = Date.UTC(y0, m0 + i + 1, 0);
      if (mid > t1) break;
      for (const d of [mid, end]) if (d >= t0 && d <= t1) out.push({ t: d, label: clean(fmtMd.format(d)) });
    }
    return out;
  } });
  cands.push({ n: Math.ceil(spanDays / 30.4), gen: () => months(1) });
  cands.push({ n: Math.ceil(spanDays / 91), gen: () => months(3) });
  cands.push({ n: Math.ceil(spanDays / 182), gen: () => months(6) });
  const pick = cands.find((c) => c.n <= maxN);
  let ticks: { t: number; label: string }[];
  if (pick) ticks = pick.gen();
  else {
    const ys = new Date(t1).getUTCFullYear() - y0 + 1;
    const every = Math.max(1, Math.ceil(ys / maxN));
    ticks = [];
    for (let y = y0; y <= new Date(t1).getUTCFullYear(); y++) {
      const d = Date.UTC(y, 0, 1);
      if (d >= t0 && (y - y0) % every === 0) ticks.push({ t: d, label: String(y) });
    }
  }
  let lastYear = "";
  return ticks.map((x) => {
    const y = String(new Date(x.t).getUTCFullYear());
    const out: TimeTick = { ...x };
    if (y !== lastYear) { if (x.label !== y) out.year = y; lastYear = y; }
    return out;
  });
}

/** SVG path of a line through the points, broken at nulls. */
export function linePath(pts: readonly { t: number; v: number | null }[], X: (t: number) => number, Y: (v: number) => number): string {
  let d = "", pen = false;
  for (const p of pts) {
    if (p.v == null) { pen = false; continue; }
    d += `${pen ? "L" : "M"}${X(p.t).toFixed(1)},${Y(p.v).toFixed(1)}`;
    pen = true;
  }
  return d;
}

/** SVG path of a step line (each value holds until the next point, the last until `tEnd`), broken at nulls. */
export function stepPath(pts: readonly { t: number; v: number | null }[], X: (t: number) => number, Y: (v: number) => number, tEnd: number): string {
  let d = "";
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i];
    if (p.v == null) continue;
    const next = pts[i + 1];
    const tTo = next ? next.t : Math.max(tEnd, p.t);
    const prev = i > 0 ? pts[i - 1] : null;
    const y = Y(p.v).toFixed(1);
    d += prev && prev.v != null ? `V${y}` : `M${X(p.t).toFixed(1)},${y}`;
    d += `H${X(tTo).toFixed(1)}`;
  }
  return d;
}

/** Index of the last point at or before t (-1 when t is before the first). */
export function bisectLeft(pts: readonly { t: number }[], t: number): number {
  let lo = 0, hi = pts.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (pts[mid].t <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}

/** Value of a series at t: the last point at or before t (a step series holds; a price shows its last close). */
export function valueAt(pts: readonly { t: number; v: number | null }[], t: number): number | null {
  const i = bisectLeft(pts, t);
  return i < 0 ? null : pts[i].v;
}

/** The time nearest to t among the points (for the crosshair to snap to a trading day). */
export function nearestTime(pts: readonly { t: number }[], t: number): number | null {
  if (!pts.length) return null;
  const i = bisectLeft(pts, t);
  if (i < 0) return pts[0].t;
  if (i >= pts.length - 1) return pts[pts.length - 1].t;
  return t - pts[i].t <= pts[i + 1].t - t ? pts[i].t : pts[i + 1].t;
}

/** Last finite value of a series. */
export function lastValue(pts: readonly { v: number | null }[]): number | null {
  for (let i = pts.length - 1; i >= 0; i--) if (pts[i].v != null) return pts[i].v;
  return null;
}

/** Spread right-axis value tags so they do not overlap: ys in px (any order), each tag `h` px tall, inside [top, bottom].
 *  Returns the adjusted ys in the same order. */
export function spreadTags(ys: readonly number[], h: number, top: number, bottom: number): number[] {
  const order = ys.map((y, i) => ({ y, i })).sort((a, b) => a.y - b.y);
  const out = order.map((o) => o.y);
  for (let k = 0; k < out.length; k++) {
    out[k] = Math.max(out[k], top + h / 2);
    if (k > 0 && out[k] - out[k - 1] < h) out[k] = out[k - 1] + h;
  }
  for (let k = out.length - 1; k >= 0; k--) {
    out[k] = Math.min(out[k], bottom - h / 2);
    if (k < out.length - 1 && out[k + 1] - out[k] < h) out[k] = out[k + 1] - h;
  }
  const res = new Array<number>(ys.length);
  order.forEach((o, k) => { res[o.i] = out[k]; });
  return res;
}

// ------------------------------------------------------------------ thesis evolution: word diff

export interface DiffOp { op: "=" | "+" | "-"; text: string }

/** Word-level diff of two texts (LCS over words and the spaces between them). Very long pairs fall back to
 *  "all removed, all added" to stay fast. */
export function wordDiff(a: string, b: string, maxCells = 2_000_000): DiffOp[] {
  const A = tokens(a), B = tokens(b);
  if (!A.length && !B.length) return [];
  if (A.length * B.length > maxCells) return merge([...(a ? [{ op: "-" as const, text: a }] : []), ...(b ? [{ op: "+" as const, text: b }] : [])]);
  const n = A.length, m = B.length;
  const L = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const ops: DiffOp[] = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) { ops.push({ op: "=", text: A[i] }); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) ops.push({ op: "-", text: A[i++] });
    else ops.push({ op: "+", text: B[j++] });
  }
  while (i < n) ops.push({ op: "-", text: A[i++] });
  while (j < m) ops.push({ op: "+", text: B[j++] });
  return merge(ops);
}
const tokens = (s: string) => String(s ?? "").match(/\s+|[^\s]+/g) ?? [];
function merge(ops: DiffOp[]): DiffOp[] {
  const out: DiffOp[] = [];
  for (const o of ops) {
    const last = out[out.length - 1];
    if (last && last.op === o.op) last.text += o.text;
    else out.push({ ...o });
  }
  return out;
}
export const diffStats = (ops: readonly DiffOp[]) => ({
  added: ops.filter((o) => o.op === "+").reduce((s, o) => s + (o.text.match(/\S+/g)?.length ?? 0), 0),
  removed: ops.filter((o) => o.op === "-").reduce((s, o) => s + (o.text.match(/\S+/g)?.length ?? 0), 0),
});

// ------------------------------------------------------------------ thesis tracking checks

export interface Check { key: string; status: "ok" | "warn" | "bad" | "na"; pt: string; en: string }
interface TsLike {
  company?: { last?: N } | null;
  research?: { rec?: string | null; stage?: string | null; last_update?: string | null; last_model_date?: string | null } | null;
  targets?: { key: string; price?: N; exp_return?: N }[] | null;
  thesis?: { text?: string | null; as_of?: string | null } | null;
  kpis?: { surprise?: N }[] | null;
}

const daysBetween = (a: string, b: string) => Math.round((dayMs(b) - dayMs(a)) / DAY);

/** Rule checks of a thesis against its targets and dates (no AI): bear target breached, base target reached, the
 *  recommendation's sign against the expected return, stale thesis / model, KPI surprises. */
export function thesisChecks(ts: TsLike, today: string): Check[] {
  const out: Check[] = [];
  const last = ts.company?.last ?? null;
  const tg = (k: string) => ts.targets?.find((x) => x.key === k) ?? null;
  const base = tg("base"), bear = tg("bear"), bull = tg("bull");
  const f2 = (x: number) => x.toFixed(2);
  if (last == null || !Number.isFinite(last)) out.push({ key: "price", status: "na", pt: "Sem preço: alvos não conferidos", en: "No price: targets not checked" });
  else {
    if (bear?.price != null) out.push(last <= bear.price
      ? { key: "bear", status: "bad", pt: `Preço ${f2(last)} abaixo do alvo pessimista ${f2(bear.price)}`, en: `Price ${f2(last)} below the bear target ${f2(bear.price)}` }
      : { key: "bear", status: last <= bear.price * 1.05 ? "warn" : "ok", pt: `Acima do alvo pessimista (${f2(bear.price)})`, en: `Above the bear target (${f2(bear.price)})` });
    if (base?.price != null) out.push(last >= base.price
      ? { key: "base", status: "warn", pt: `Alvo base ${f2(base.price)} atingido: rever alvo ou recomendação`, en: `Base target ${f2(base.price)} reached: review the target or the call` }
      : { key: "base", status: "ok", pt: `Abaixo do alvo base (${f2(base.price)})`, en: `Below the base target (${f2(base.price)})` });
    if (bull?.price != null && last >= bull.price) out.push({ key: "bull", status: "warn", pt: `Acima do alvo otimista ${f2(bull.price)}`, en: `Above the bull target ${f2(bull.price)}` });
  }
  const rec = ts.research?.rec ?? null;
  const er = base?.exp_return ?? (base?.price != null && last ? base.price / last - 1 : null);
  if (rec && er != null && Number.isFinite(er)) {
    const sign = ({ Buy: 1, Add: 1, Hold: 0, Reduce: -1, Sell: -1 } as Record<string, number>)[rec] ?? 0;
    const bad = (sign > 0 && er < 0) || (sign < 0 && er > 0);
    out.push(bad
      ? { key: "rec", status: "warn", pt: `${rec} com retorno esperado ${(er * 100).toFixed(1)}%: sinais opostos`, en: `${rec} with an expected return of ${(er * 100).toFixed(1)}%: opposite signs` }
      : { key: "rec", status: "ok", pt: `${rec} coerente com o retorno esperado (${(er * 100).toFixed(1)}%)`, en: `${rec} consistent with the expected return (${(er * 100).toFixed(1)}%)` });
  }
  const age = (iso: string | null | undefined, key: string, pt: string, en: string, warnDays: number) => {
    if (!iso) { out.push({ key, status: "na", pt: `${pt}: sem data`, en: `${en}: no date` }); return; }
    const d = daysBetween(iso, today);
    out.push({ key, status: d > warnDays * 2 ? "bad" : d > warnDays ? "warn" : "ok", pt: `${pt} há ${d} dias`, en: `${en} ${d} days ago` });
  };
  age(ts.thesis?.as_of ?? null, "thesis", "Tese revista", "Thesis reviewed", 120);
  age(ts.research?.last_model_date ?? null, "model", "Modelo atualizado", "Model updated", 120);
  const s = (ts.kpis ?? []).map((k) => k.surprise).filter((x): x is number => x != null && Number.isFinite(x));
  if (s.length) {
    const misses = s.filter((x) => x < 0).length;
    out.push({ key: "kpi", status: misses > s.length / 2 ? "warn" : "ok", pt: `KPIs: ${s.length - misses} acima, ${misses} abaixo do esperado`, en: `KPIs: ${s.length - misses} beat, ${misses} missed` });
  }
  return out;
}

// ------------------------------------------------------------------ KPI

/** Surprise of a KPI row: the worker's value, else actual / expected − 1 (expected ≠ 0). */
export function kpiSurprise(r: { expected?: N; actual?: N; surprise?: N }): number | null {
  if (r.surprise != null && Number.isFinite(r.surprise)) return r.surprise;
  if (r.actual == null || r.expected == null || !Number.isFinite(r.actual) || !Number.isFinite(r.expected) || r.expected === 0) return null;
  return r.actual / r.expected - 1;
}

/** A number typed in a form ("1,234.5", "1.234,5", "12%"): null when blank or unreadable. */
export function parseNumber(s: string): number | null {
  let x = String(s ?? "").trim().replace(/\s/g, "").replace(/%$/, "");
  if (!x) return null;
  if (/^-?\d{1,3}(\.\d{3})+(,\d+)?$/.test(x)) x = x.replace(/\./g, "").replace(",", ".");
  else if (/^-?\d+,\d+$/.test(x)) x = x.replace(",", ".");
  else x = x.replace(/,/g, "");
  const v = Number(x);
  return Number.isFinite(v) ? v : null;
}

/** Thesis text of a version (field values may come as strings or as {text}). */
export const thesisText = (v: unknown): string => (v == null ? "" : typeof v === "string" ? v : typeof v === "object" && v && "text" in v ? String((v as any).text ?? "") : String(v));
