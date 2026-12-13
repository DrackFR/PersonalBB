// ECST (World Economic Statistics) — the pure logic of wes.ts, DOM-free and tested by tests/wes-core.test.ts: the concept
// tree (flattening, the rows of the left pane with their expand state, the "Find concepts" filter, tree guide lines and
// keyboard moves), the table tree (which sections open by default, which rows show), periods (parse, labels, range
// pickers), value cells (locale numbers, the "*" magnitude mark, missing values with their reason), client-side
// transformations for the docked chart, the panel's tails, the saved Custom Views and the Economic Reports rows.
// No imports: the caller passes the language ("pt" | "en").

export type Lang = "pt" | "en";
export type L2 = [pt: string, en: string];

/** The text of a [pt, en] pair (or a plain string) in `lang`. */
export const pick = (l: L2 | string | null | undefined, lang: Lang): string =>
  Array.isArray(l) ? (lang === "en" ? l[1] : l[0]) ?? "" : l ?? "";

/** Lower case, accents removed, spaces folded: the form both sides of a search are compared in. */
export const norm = (s: string | null | undefined): string =>
  String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/\s+/g, " ").trim();

// ------------------------------------------------------------------ the concept tree (left pane)

export interface SeriesIn {
  source: string; id?: string; ticker?: string | null; unit?: string; unit_pt?: string; chg?: string; freq?: string; sa?: boolean;
  note?: L2 | null; memo?: boolean; components?: number;
}
export interface LeafIn { id: string; label: L2; series: SeriesIn }
export interface GroupIn {
  id: string; label: L2; children?: (GroupIn | LeafIn)[]; sources?: string[]; default_source?: string | null; count?: number;
  breakdowns?: { id: string; label: L2 }[]; unavailable?: L2 | null; note?: L2 | null;
}
const isLeaf = (n: GroupIn | LeafIn): n is LeafIn => !!(n as LeafIn).series;

export interface CNode {
  id: string; parent: string | null; label: L2; depth: number; leaf: boolean;
  /** A group with sub-groups: it has an expand box in the left tree (a group of series only is a terminal concept). */
  groupKids: boolean;
  /** Series below (groups: the worker's count). */
  count: number;
  ticker: string | null; source: string | null; sources: string[]; defaultSource: string | null;
  unavailable: L2 | null; note: L2 | null; breakdowns: boolean;
}

/** Every node of the worker's tree, parents before children (pre-order). */
export function flattenTree(tree: (GroupIn | LeafIn)[]): CNode[] {
  const out: CNode[] = [];
  const walk = (nodes: (GroupIn | LeafIn)[], parent: string | null, depth: number) => {
    for (const n of nodes ?? []) {
      if (isLeaf(n)) {
        out.push({ id: n.id, parent, label: n.label, depth, leaf: true, groupKids: false, count: 1, ticker: n.series.ticker ?? null,
                   source: n.series.source ?? null, sources: n.series.source ? [n.series.source] : [], defaultSource: n.series.source ?? null,
                   unavailable: null, note: n.series.note ?? null, breakdowns: false });
        continue;
      }
      const kids = n.children ?? [];
      out.push({ id: n.id, parent, label: n.label, depth, leaf: false, groupKids: kids.some((k) => !isLeaf(k)), count: n.count ?? 0, ticker: null,
                 source: null, sources: n.sources ?? [], defaultSource: n.default_source ?? null, unavailable: n.unavailable ?? null,
                 note: n.note ?? null, breakdowns: !!n.breakdowns?.length });
      walk(kids, n.id, depth + 1);
    }
  };
  walk(tree, null, 0);
  return out;
}

/** Labels of the ancestors of `id` (root first), without the node itself. */
export function pathOf(nodes: CNode[], id: string): CNode[] {
  const by = new Map(nodes.map((n) => [n.id, n]));
  const out: CNode[] = [];
  for (let n = by.get(by.get(id)?.parent ?? ""); n && out.length < 12; n = n.parent ? by.get(n.parent) : undefined) out.unshift(n);
  return out;
}

export interface NavRow { id: string; node: CNode; depth: number; box: "open" | "closed" | null; hit: boolean }

/** Whether a node matches every word of the query (labels in both languages, ticker and id; accents ignored). */
export function nodeMatches(n: CNode, words: string[]): boolean {
  if (!words.length) return false;
  const hay = norm(`${n.label[0]} ${n.label[1]} ${n.ticker ?? ""} ${(n.id.split(".").pop() ?? "").replace(/_/g, " ")}`);
  return words.every((w) => hay.includes(w));
}

/** The rows of the left tree. Without a query: the top groups, and the children (groups and series) of the open ones;
 *  every group with children has an expand box. With a query: the groups and series that match, under their ancestors
 *  (opened for the occasion). `skip`: top nodes drawn elsewhere (Key Indicators is a link above the tree). */
export function navRows(nodes: CNode[], open: ReadonlySet<string>, query = "", skip: ReadonlySet<string> = new Set()): NavRow[] {
  const kids = new Map<string, CNode[]>();
  for (const n of nodes) {
    const k = n.parent ?? "";
    if (!kids.has(k)) kids.set(k, []);
    kids.get(k)!.push(n);
  }
  const words = norm(query).split(" ").filter(Boolean);
  const out: NavRow[] = [];
  if (!words.length) {
    const walk = (parent: string) => {
      for (const n of kids.get(parent) ?? []) {
        if (skip.has(n.id) || (n.leaf && !parent)) continue;
        const has = !n.leaf && (kids.get(n.id) ?? []).length > 0, on = has && open.has(n.id);
        out.push({ id: n.id, node: n, depth: n.depth, box: has ? (on ? "open" : "closed") : null, hit: false });
        if (on) walk(n.id);
      }
    };
    walk("");
    return out;
  }
  const by = new Map(nodes.map((n) => [n.id, n]));
  const hits = new Set(nodes.filter((n) => nodeMatches(n, words)).map((n) => n.id));
  const keep = new Set<string>();
  for (const id of hits) for (let n = by.get(id); n && !keep.has(n.id); n = n.parent ? by.get(n.parent) : undefined) keep.add(n.id);
  const walk = (parent: string) => {
    for (const n of kids.get(parent) ?? []) {
      if (!keep.has(n.id)) continue;
      const shown = (kids.get(n.id) ?? []).some((k) => keep.has(k.id));
      out.push({ id: n.id, node: n, depth: n.depth, box: shown ? "open" : !n.leaf && (kids.get(n.id) ?? []).length ? "closed" : null, hit: hits.has(n.id) });
      if (shown) walk(n.id);
    }
  };
  walk("");
  return out;
}

export interface Guide { lines: boolean[]; last: boolean }

/** Tree guide lines for rows in display order (depth only): `lines[k]` = a vertical line passes through slot k (k ≥ 1:
 *  the ancestor at depth k has a later sibling); `last` = the row is the last of its siblings (└ rather than ├).
 *  Top-level rows (depth 0) are never joined by lines. */
export function guides(rows: { depth: number }[]): Guide[] {
  const n = rows.length, last: boolean[] = new Array(n).fill(true);
  const seen: boolean[] = [];
  for (let i = n - 1; i >= 0; i--) {
    const d = rows[i].depth;
    last[i] = !seen[d];
    seen[d] = true;
    seen.length = d + 1; // a row at depth d ends the sibling runs deeper than it
  }
  const anc: boolean[] = [];
  return rows.map((r, i) => {
    anc[r.depth] = last[i];
    const lines: boolean[] = [];
    for (let k = 0; k < r.depth; k++) lines.push(k >= 1 && !anc[k]);
    return { lines, last: last[i] };
  });
}

export type TreeAct = { focus?: string; toggle?: string; open?: string };

/** What an arrow / Home / End / Enter / Space does on a tree of rows (the WAI tree pattern); null = not a tree key. */
export function treeKey(key: string, rows: { id: string; depth: number; box: "open" | "closed" | null; parent?: string | null }[], cur: string): TreeAct | null {
  const i = rows.findIndex((r) => r.id === cur);
  const r = rows[i];
  const to = (j: number): TreeAct => ({ focus: rows[Math.max(0, Math.min(rows.length - 1, j))]?.id ?? cur });
  if (key === "Home") return to(0);
  if (key === "End") return to(rows.length - 1);
  if (key === "ArrowDown") return to(i < 0 ? 0 : i + 1);
  if (key === "ArrowUp") return to(i < 0 ? 0 : i - 1);
  if (!r) return null;
  if (key === "Enter") return { open: r.id };
  if (key === " ") return r.box ? { toggle: r.id } : { open: r.id };
  if (key === "ArrowRight") return r.box === "closed" ? { toggle: r.id } : r.box === "open" ? to(i + 1) : {};
  if (key === "ArrowLeft") {
    if (r.box === "open") return { toggle: r.id };
    for (let j = i - 1; j >= 0; j--) if (rows[j].depth < r.depth) return { focus: rows[j].id };
    return {};
  }
  return null;
}

// ------------------------------------------------------------------ the table tree (right pane)

export interface TRow {
  id: string; parent: string | null; depth: number; kind: "section" | "series"; label: L2;
  has_children?: boolean; expanded?: boolean; component?: boolean; count?: number;
  ticker?: string | null; series_id?: string | null; source?: string | null;
  unit?: L2 | null; unit_native?: L2 | null; magnitude_flag?: boolean; freq?: string; freq_native?: string; sa?: boolean; chg?: string;
  values: (number | null)[]; flags?: (string | null)[]; decimals?: number | null; last?: string | null;
  error?: string | null; note?: L2 | null; unavailable?: L2 | null; group?: string | null;
}

/** Rows by parent id ("" = top). A parent missing from the answer counts as the top. */
export function childIndex(rows: TRow[]): Map<string, TRow[]> {
  const ids = new Set(rows.map((r) => r.id)), m = new Map<string, TRow[]>();
  for (const r of rows) {
    const p = r.parent && ids.has(r.parent) ? r.parent : "";
    if (!m.has(p)) m.set(p, []);
    m.get(p)!.push(r);
  }
  return m;
}

/** The rows on screen: every ancestor open. Rows come parents first (the worker's order). */
export function visibleRows(rows: TRow[], open: ReadonlySet<string>): TRow[] {
  const ids = new Set(rows.map((r) => r.id)), showOpen = new Set<string>(), out: TRow[] = [];
  for (const r of rows) {
    const top = !r.parent || !ids.has(r.parent);
    if (!top && !showOpen.has(r.parent!)) continue;
    out.push(r);
    if (open.has(r.id)) showOpen.add(r.id);
  }
  return out;
}

/** The sections opened when a table first shows: in reading order, each section whose rows still fit in `budget` lines,
 *  stopping at the first that does not (the reference opens "Survey of Consumers Headline › Q1 1966=100" and "Survey
 *  Indicators › Personal Finances", the rest closed). Series with answer shares stay closed (series over breakdown bands
 *  open like sections); the first section always opens. */
export function autoOpen(rows: TRow[], budget: number): Set<string> {
  const kids = childIndex(rows), open = new Set<string>();
  let shown = (kids.get("") ?? []).length;
  const visible = (r: TRow, byId: Map<string, TRow>) => {
    for (let p = r.parent ? byId.get(r.parent) : undefined; p; p = p.parent ? byId.get(p.parent) : undefined) if (!open.has(p.id)) return false;
    return true;
  };
  const byId = new Map(rows.map((r) => [r.id, r]));
  for (const r of rows) {
    const ks = kids.get(r.id) ?? [];
    // a series opens only over breakdown bands (By Age, By Region…), never over its answer shares
    if (r.kind !== "section" && ks.some((k) => k.component)) continue;
    const n = ks.length;
    if (!n || !visible(r, byId)) continue;
    if (shown + n > budget && open.size) break;
    open.add(r.id);
    shown += n;
    if (shown > budget) break;
  }
  return open;
}

/** Sections whose label carries their series count: those holding two or more sub-sections ("Survey Indicators (36)"). */
export function countedSections(rows: TRow[]): Set<string> {
  const kids = childIndex(rows), out = new Set<string>();
  for (const r of rows) if (r.kind === "section" && (kids.get(r.id) ?? []).filter((k) => k.kind === "section").length >= 2) out.add(r.id);
  return out;
}

/** Ids of every expandable row (sections and series with answer shares). */
export const expandable = (rows: TRow[]): string[] => {
  const kids = childIndex(rows);
  return rows.filter((r) => (kids.get(r.id) ?? []).length > 0).map((r) => r.id);
};

// ------------------------------------------------------------------ periods

export type Freq = "M" | "Q" | "A";
const MON: Record<Lang, string[]> = {
  pt: ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"],
  en: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
};

export interface PerParts { y: number; m: number | null; q: number | null }

/** "2025-03" → month, "2025-Q1" / "2025Q1" → quarter, "2025" → year; null for anything else. */
export function parsePeriod(p: string | null | undefined): PerParts | null {
  const s = String(p ?? "").trim().toUpperCase();
  let m = /^(\d{4})-(\d{2})(?:-\d{2})?$/.exec(s);
  if (m && +m[2] >= 1 && +m[2] <= 12) return { y: +m[1], m: +m[2], q: null };
  m = /^(\d{4})-?Q([1-4])$/.exec(s);
  if (m) return { y: +m[1], m: null, q: +m[2] };
  m = /^(\d{4})$/.exec(s);
  return m ? { y: +m[1], m: null, q: null } : null;
}

/** The frequency a period string is written in. */
export const freqOfPeriod = (p: string): Freq | null => {
  const x = parsePeriod(p);
  return !x ? null : x.m ? "M" : x.q ? "Q" : "A";
};

/** A period at `freq` from its year and sub-period (month 1-12 or quarter 1-4; ignored for annual). */
export function periodOf(freq: Freq, y: number, s: number): string {
  if (freq === "A") return String(y);
  if (freq === "Q") return `${y}-Q${Math.min(4, Math.max(1, s))}`;
  return `${y}-${String(Math.min(12, Math.max(1, s))).padStart(2, "0")}`;
}

/** Year and sub-period of a period seen at `freq` (a month in a quarterly picker is its quarter; an annual period at
 *  M/Q is its last month or quarter when `end`, else its first). */
export function partsAt(p: string, freq: Freq, end = true): { y: number; s: number } | null {
  const x = parsePeriod(p);
  if (!x) return null;
  const month = x.m ?? (x.q ? x.q * 3 - (end ? 0 : 2) : end ? 12 : 1);
  if (freq === "A") return { y: x.y, s: 0 };
  if (freq === "Q") return { y: x.y, s: Math.ceil(month / 3) };
  return { y: x.y, s: month };
}

/** "Apr 2025" / "abr 2025", "Q1 2025" / "1T 2025", "2025". */
export function periodLabel(p: string, lang: Lang): string {
  const x = parsePeriod(p);
  if (!x) return p;
  if (x.m) return `${MON[lang][x.m - 1]} ${x.y}`;
  if (x.q) return lang === "en" ? `Q${x.q} ${x.y}` : `${x.q}T ${x.y}`;
  return String(x.y);
}

/** The choices of the sub-period picker of the range: months, quarters, none for annual. */
export const subOptions = (freq: Freq, lang: Lang): [number, string][] =>
  freq === "M" ? MON[lang].map((m, i) => [i + 1, m] as [number, string])
    : freq === "Q" ? [1, 2, 3, 4].map((q) => [q, lang === "en" ? `Q${q}` : `${q}T`] as [number, string]) : [];

/** A comparable month index of a period (its last month): months, quarters and years compare across formats. */
export function periodIndex(p: string): number | null {
  const x = parsePeriod(p);
  if (!x) return null;
  return x.y * 12 + (x.m ?? (x.q ? x.q * 3 : 12)) - 1;
}

/** From and to in order (swapped when given the wrong way round). */
export function orderRange(from: string, to: string): [string, string] {
  const a = periodIndex(from), b = periodIndex(to);
  return a != null && b != null && a > b ? [to, from] : [from, to];
}

// ------------------------------------------------------------------ values

const LOCALE: Record<Lang, string> = { pt: "pt-BR", en: "en-US" };
const fmtCache = new Map<string, Intl.NumberFormat>();

/** Decimals of a figure: the row's own, fewer for big numbers (a weekly average of 197,666.667 claims reads 197,667). */
export function decimalsFor(v: number, decimals: number | null | undefined): number {
  let d = Math.min(4, Math.max(0, decimals ?? 2));
  const a = Math.abs(v);
  if (a >= 100000) d = 0;
  else if (a >= 1000) d = Math.min(d, 1);
  return d;
}

/** A number in the language's format; "—" for a missing one. */
export function fmtNum(v: number | null | undefined, decimals: number | null | undefined, lang: Lang): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const d = decimalsFor(v, decimals), key = `${lang}:${d}`;
  let f = fmtCache.get(key);
  if (!f) fmtCache.set(key, (f = new Intl.NumberFormat(LOCALE[lang], { minimumFractionDigits: d, maximumFractionDigits: d })));
  const s = f.format(v);
  return /^-0([.,]0+)?$/.test(s) ? s.slice(1) : s;
}

export interface Cell { text: string; cls: string; title: string | null }

const FLAG_TEXT: Record<string, L2> = {
  proj: ["Projeção (FMI WEO)", "Projection (IMF WEO)"],
  prelim: ["Leitura preliminar (UMich): substituída pela final duas semanas depois", "Preliminary reading (UMich): replaced by the final two weeks later"],
  partial: ["Período em curso: média parcial", "Running period: partial average"],
  gap: ["Média sem um subperíodo que a fonte não publicou", "Average with one sub-period the source never published"],
};

/** The cell of row `r` at column `i`: the figure, its marks (proj / prelim / partial / gap as classes) and the reason of a
 *  missing value. A missing value is "—", never 0. */
export function cell(r: TRow, i: number, lang: Lang): Cell {
  const v = r.values?.[i];
  const flag = r.flags?.[i] ?? null;
  if (v == null || !Number.isFinite(v)) {
    const why = r.error ? r.error : r.note ? pick(r.note, lang) : r.unavailable ? pick(r.unavailable, lang)
      : lang === "en" ? "No data for this period" : "Sem dado neste período";
    return { text: "—", cls: "na", title: why };
  }
  return { text: fmtNum(v, r.decimals, lang), cls: flag ?? "", title: flag && FLAG_TEXT[flag] ? pick(FLAG_TEXT[flag], lang) : null };
}

/** The "*" of a row whose unit differs from the table's first series (different magnitude or currency). */
export const magnitudeMark = (r: TRow): string => (r.kind === "series" && r.magnitude_flag ? "*" : "");

// ------------------------------------------------------------------ transformations (docked chart)

export type Tr = "value" | "mom" | "yoy" | "diff" | "ann";
export interface Obs { date: string; value: number | null }

const PER_YEAR: Record<string, number> = { D: 252, W: 52, M: 12, Q: 4, A: 1 };
const MAX_GAP_DAYS: Record<string, number> = { D: 7, W: 10, M: 20, Q: 50, A: 200 };
const dayNum = (d: string) => Math.floor(Date.parse(`${d.slice(0, 10)}T00:00:00Z`) / 86400000);

/** A series as the table shows it: value, % (or difference) over the previous observation, over a year earlier,
 *  difference, annualised % change. `chg = "pp"` (rates, balances, diffusion indexes) gives differences for mom / yoy
 *  and nothing for ann. A % change from a base ≤ 0 is null. */
export function transform(obs: Obs[], tr: Tr, chg: string | null | undefined, freq: string | null | undefined): Obs[] {
  const xs = obs.filter((o) => o.value != null && Number.isFinite(o.value)).sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
  if (tr === "value") return xs;
  const pp = chg === "pp", f = freq && PER_YEAR[freq] ? freq : "M";
  const days = xs.map((o) => dayNum(o.date));
  const pctOf = (v: number, b: number) => (b > 0 ? (v / b - 1) * 100 : null);
  const yearBack = (i: number): number | null => {
    const d = new Date(`${xs[i].date.slice(0, 10)}T00:00:00Z`);
    d.setUTCFullYear(d.getUTCFullYear() - 1);
    const target = Math.floor(d.getTime() / 86400000);
    let lo = 0, hi = i - 1, at = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (days[mid] <= target) { at = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return at >= 0 && target - days[at] <= MAX_GAP_DAYS[f] ? at : null;
  };
  return xs.map((o, i) => {
    const v = o.value as number;
    if (tr === "yoy") {
      const j = yearBack(i);
      const b = j == null ? null : (xs[j].value as number);
      return { date: o.date, value: b == null ? null : pp ? v - b : pctOf(v, b) };
    }
    const b = i > 0 ? (xs[i - 1].value as number) : null;
    if (b == null) return { date: o.date, value: null };
    if (tr === "diff" || (tr === "mom" && pp)) return { date: o.date, value: v - b };
    if (tr === "mom") return { date: o.date, value: pctOf(v, b) };
    // ann
    return { date: o.date, value: pp || !(b > 0) || !(v > 0) ? null : (Math.pow(v / b, PER_YEAR[f]) - 1) * 100 };
  });
}

// ------------------------------------------------------------------ tails: ECST <country> [<node>] [options]

export type Tab = "std" | "custom" | "reports";
export interface WState {
  country: string | null; node: string | null; src: string | null; tr: Tr | null; bd: string | null; freq: Freq | null;
  from: string | null; to: string | null; tab: Tab; view: string | null;
}
const TR_WORDS: Record<string, Tr> = { VALUE: "value", MOM: "mom", YOY: "yoy", DIFF: "diff", ANN: "ann" };
const FREQ_WORDS: Record<string, Freq> = { MONTHLY: "M", MENSAL: "M", QUARTERLY: "Q", TRIMESTRAL: "Q", ANNUAL: "A", ANUAL: "A" };
const TAB_WORDS: Record<string, Tab> = { CUSTOM: "custom", REPORTS: "reports", STANDARD: "std" };

/** The panel's state from its tails. `country(tok)` answers the canonical code of a country token, or null. */
export function parseTails(tails: string[], country: (tok: string) => string | null): WState {
  const s: WState = { country: null, node: null, src: null, tr: null, bd: null, freq: null, from: null, to: null, tab: "std", view: null };
  for (const raw of tails) {
    const tok = String(raw ?? "").trim();
    if (!tok) continue;
    const up = tok.toUpperCase();
    const kv = /^([A-Z]+)=(.+)$/i.exec(tok);
    if (kv) {
      const k = kv[1].toUpperCase(), val = kv[2];
      if (k === "SRC") s.src = val.toLowerCase();
      else if (k === "TR" && TR_WORDS[val.toUpperCase()]) s.tr = TR_WORDS[val.toUpperCase()];
      else if (k === "BD") s.bd = val.toLowerCase();
      else if (k === "F" && /^[MQA]$/i.test(val)) s.freq = val.toUpperCase() as Freq;
      else if (k === "FROM" && parsePeriod(val)) s.from = val.toUpperCase();
      else if (k === "TO" && parsePeriod(val)) s.to = val.toUpperCase();
      else if (k === "VIEW") { s.view = val.toLowerCase(); s.tab = "custom"; }
      else if (k === "NODE") s.node = val.toLowerCase();
      continue;
    }
    const range = /^([0-9Q-]+)\.\.([0-9Q-]+)$/i.exec(tok);
    if (range && parsePeriod(range[1]) && parsePeriod(range[2])) {
      [s.from, s.to] = orderRange(range[1].toUpperCase(), range[2].toUpperCase());
      continue;
    }
    if (TR_WORDS[up]) { s.tr = TR_WORDS[up]; continue; }
    if (FREQ_WORDS[up]) { s.freq = FREQ_WORDS[up]; continue; }
    if (TAB_WORDS[up]) { s.tab = TAB_WORDS[up]; continue; }
    if (up === "S") { s.node ??= "surveys"; continue; }  // ECST S: the surveys node
    if (up === "C") continue;                              // ECST C: by country (the default view)
    if (!s.country) {
      const c = country(up);
      if (c) { s.country = c; continue; }
    }
    if (!s.node) s.node = tok.toLowerCase();
  }
  return s;
}

/** Tails that give back the state (country first, defaults left out). */
export function buildTails(s: WState): string[] {
  const out: string[] = [];
  if (s.country) out.push(s.country.toUpperCase());
  if (s.tab === "reports") out.push("REPORTS");
  if (s.tab === "custom") out.push(s.view ? `VIEW=${s.view.toUpperCase()}` : "CUSTOM");
  if (s.node) out.push(s.node.toUpperCase());
  if (s.src) out.push(`SRC=${s.src.toUpperCase()}`);
  if (s.bd && s.bd !== "all") out.push(`BD=${s.bd.toUpperCase()}`);
  if (s.tr && s.tr !== "value") out.push(`TR=${s.tr.toUpperCase()}`);
  if (s.freq) out.push(`F=${s.freq}`);
  if (s.from) out.push(`FROM=${s.from}`);
  if (s.to) out.push(`TO=${s.to}`);
  return out;
}

// ------------------------------------------------------------------ Custom Views (saved selections of rows)

export interface CItem { node: string; bd: string; src: string; row: string; label: L2; ticker: string | null }
export interface CView { id: string; name: string; country: string; created: string; items: CItem[] }

export const itemKey = (x: CItem) => `${x.node}|${x.bd}|${x.src}|${x.row}`;

/** A view with `items` added after its own (no duplicates). */
export function addItems(view: CView, items: CItem[]): CView {
  const seen = new Set(view.items.map(itemKey));
  return { ...view, items: [...view.items, ...items.filter((x) => !seen.has(itemKey(x)) && (seen.add(itemKey(x)), true))] };
}

/** The view the Custom Views tab shows: the one named by VIEW=, else the first saved one (of any country). */
export const shownView = (all: CView[], id: string | null | undefined): CView | undefined => all.find((x) => x.id === id) ?? all[0];

/** `all` with the items whose keys are in `keys` taken out of view `id` only. Item keys carry no country, so the
 *  same row of the generic tree has the same key in every country's view: the view must be named exactly. */
export function removeItems(all: CView[], id: string, keys: ReadonlySet<string>): CView[] {
  return all.map((x) => (x.id === id ? { ...x, items: x.items.filter((i) => !keys.has(itemKey(i))) } : x));
}

/** A short id for a new view name ("My labor view" → "my-labor-view"), unique among `taken`. */
export function viewId(name: string, taken: ReadonlySet<string>): string {
  const base = norm(name).replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 24) || "view";
  let id = base;
  for (let i = 2; taken.has(id); i++) id = `${base}-${i}`;
  return id;
}

/** The tables to fetch for a view: one per node, breakdown and source, with the rows wanted from it. */
export function groupItems(items: CItem[]): { node: string; bd: string; src: string; rows: string[] }[] {
  const m = new Map<string, { node: string; bd: string; src: string; rows: string[] }>();
  for (const x of items) {
    const k = `${x.node}|${x.bd}|${x.src}`;
    if (!m.has(k)) m.set(k, { node: x.node, bd: x.bd, src: x.src, rows: [] });
    m.get(k)!.rows.push(x.row);
  }
  return [...m.values()];
}

export interface TablePart { node: string; bd: string; src: string; periods: string[]; period_labels?: L2[]; rows: TRow[]; error?: string | null }

/** The rows of a view from the tables fetched for it: periods are the union of theirs (newest first); each item's row
 *  keeps its values in the union's columns; a row no longer in its table (or a failed table) stays, empty, with why. */
export function mergeTables(parts: TablePart[], items: CItem[], lang: Lang): { periods: string[]; labels: Map<string, L2>; rows: TRow[] } {
  const labels = new Map<string, L2>();
  for (const p of parts) p.periods.forEach((x, i) => { if (!labels.has(x)) labels.set(x, p.period_labels?.[i] ?? [periodLabel(x, "pt"), periodLabel(x, "en")]); });
  const periods = [...labels.keys()].sort((a, b) => (periodIndex(b) ?? 0) - (periodIndex(a) ?? 0) || (a < b ? 1 : -1));
  const at = new Map(periods.map((p, i) => [p, i]));
  const rows = items.map((x): TRow => {
    const part = parts.find((p) => p.node === x.node && p.bd === x.bd && p.src === x.src);
    const r = part?.rows.find((y) => y.id === x.row);
    const base: TRow = { id: itemKey(x), parent: null, depth: 0, kind: "series", label: x.label, ticker: x.ticker, values: periods.map(() => null), flags: periods.map(() => null) };
    if (!r) {
      const why = part?.error ?? (lang === "en" ? "This row is no longer in its table" : "Esta linha não está mais na tabela");
      return { ...base, error: why };
    }
    const values: (number | null)[] = periods.map(() => null), flags: (string | null)[] = periods.map(() => null);
    part!.periods.forEach((p, i) => { const j = at.get(p)!; values[j] = r.values[i] ?? null; flags[j] = r.flags?.[i] ?? null; });
    return { ...r, id: itemKey(x), parent: null, depth: 0, has_children: false, values, flags, magnitude_flag: false };
  });
  // the "*" of a view: a unit other than its first row's
  const first = rows.find((r) => r.unit)?.unit;
  for (const r of rows) r.magnitude_flag = !!(first && r.unit && (r.unit[1] !== first[1]));
  return { periods, labels, rows };
}

// ------------------------------------------------------------------ Economic Reports (the country's calendar)

export interface CalVal { value?: number | null; unit?: string | null; scale?: string | null }
export interface CalEvent {
  id?: string; at?: string | null; date: string; time_known?: boolean; country?: string; title: L2 | string; ref?: string | null; period?: string | null;
  importance?: number; relevance?: number; actual?: CalVal | null; consensus?: CalVal | null; prior?: CalVal | null; source?: string; series?: string | null;
}

/** A calendar figure: "3.2%", "-$137.0B", "52.2"; "" when missing. */
export function calVal(x: CalVal | null | undefined, lang: Lang): string {
  if (!x || x.value == null || !Number.isFinite(x.value)) return "";
  const unit = x.unit ?? "", scale = (x.scale ?? "").toUpperCase();
  const money = /^[$€£¥]|^(BRL|CNY|R\$)$/.test(unit);
  const a = Math.abs(x.value), frac = Math.abs(a - Math.round(a)) > 1e-9;
  const n = fmtNum(a, a >= 1000 ? (frac ? 1 : 0) : a >= 100 ? 1 : frac ? 2 : 1, lang).replace(/([.,]\d)0$/, "$1");
  const sign = x.value < 0 ? "-" : "";
  return money ? `${sign}${unit}${n}${scale}` : `${sign}${n}${scale}${unit === "%" ? "%" : unit && !money ? ` ${unit}` : ""}`;
}

export interface CalRow { e: CalEvent; when: number; past: boolean; next: boolean }

/** Events in time order with the past ones marked and the first upcoming one flagged `next`. */
export function calRows(events: CalEvent[], now: number): CalRow[] {
  const when = (e: CalEvent) => (e.at ? Date.parse(e.at) : Date.parse(`${e.date}T23:59:00Z`));
  const rows = events.map((e) => ({ e, when: when(e), past: false, next: false })).filter((r) => Number.isFinite(r.when)).sort((a, b) => a.when - b.when);
  let flagged = false;
  for (const r of rows) {
    r.past = r.when < now;
    if (!r.past && !flagged) { r.next = true; flagged = true; }
  }
  return rows;
}
