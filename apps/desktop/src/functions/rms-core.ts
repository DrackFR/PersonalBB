// RMS — pure logic (no DOM): search state <-> /api/rms/search query string, "Securities/Lists" chips, facet toggles,
// trend bucket scaling, column sorting, tails and the ASK prompt. Tested in tests/rms-core.test.ts.

export type Match = "any" | "all";
export type TabId = "notebook" | "missed";
export type SortKey = "relevance" | "date" | "matches" | "title" | "type" | "security" | "owner" | "team";

/** Multi-value filters, named as the worker's query parameters (types, teams, owners, tags, ...). */
export const LIST_FILTERS = ["types", "teams", "owners", "tags", "communities", "topics", "industries", "templates", "sources"] as const;
export type ListFilter = (typeof LIST_FILTERS)[number];
/** facet name in the search answer -> filter it toggles */
export const FACET_FILTER: Record<string, ListFilter> = {
  type: "types", team: "teams", owner: "owners", tag: "tags", community: "communities", topic: "topics", industry: "industries",
  template: "templates", source: "sources",
};

export type ChipKind = "ticker" | "holdings" | "list" | "stage";
export interface Chip { kind: ChipKind; value: string }

export interface RmsState {
  q: string;
  chips: Chip[];
  match: Match;
  lists: Record<ListFilter, string[]>;
  annotations: "" | "any" | "comments" | "attachments" | "none";
  status: string;          // "" = published + drafts, else published|draft|archived
  from: string;
  to: string;
  synonyms: boolean;
  tab: TabId;
  view: "documents" | "trends";
  details: boolean;
  sort: SortKey;
  dir: 1 | -1;
  cols: string[];          // optional columns shown: date, owner, team
}

export function emptyState(): RmsState {
  return {
    q: "", chips: [], match: "any", lists: Object.fromEntries(LIST_FILTERS.map((k) => [k, [] as string[]])) as Record<ListFilter, string[]>,
    annotations: "", status: "", from: "", to: "", synonyms: true, tab: "notebook", view: "documents", details: false, sort: "relevance", dir: -1, cols: [],
  };
}

export const toggle = (list: string[], x: string): string[] => (list.includes(x) ? list.filter((y) => y !== x) : [...list, x]);

/** Click on a facet row adds/removes that value from the matching filter. */
export function applyFacet(st: RmsState, facet: string, value: string): RmsState {
  if (facet === "ticker") {
    const has = st.chips.some((c) => c.kind === "ticker" && c.value === value);
    return { ...st, chips: has ? st.chips.filter((c) => !(c.kind === "ticker" && c.value === value)) : [...st.chips, { kind: "ticker", value }] };
  }
  const key = FACET_FILTER[facet];
  if (!key) return st;
  return { ...st, lists: { ...st.lists, [key]: toggle(st.lists[key], value) } };
}

/** Any filter beyond query and chips (the clear button's active state, the More Filters highlight). */
export function hasFilters(st: RmsState): boolean {
  return LIST_FILTERS.some((k) => st.lists[k].length) || !!(st.annotations || st.status || st.from || st.to) || !st.synonyms;
}
export const hasAnything = (st: RmsState) => !!st.q.trim() || st.chips.length > 0 || hasFilters(st);
export const hasMore = (st: RmsState) => !!(st.from || st.to || st.status || st.lists.types.length || st.lists.sources.length);

/** Chips ("Holdings", "@LIST", "Stage: WIP", tickers) the user typed in the Securities/Lists box. Empty on junk. */
export function parseChip(raw: string): Chip | null {
  const s = raw.trim();
  if (!s) return null;
  if (/^holdings$|^carteira$/i.test(s)) return { kind: "holdings", value: "" };
  const st = /^stage\s*:\s*([A-Za-z]+)$/i.exec(s);
  if (st) return { kind: "stage", value: st[1].toUpperCase() };
  if (s.startsWith("@")) return s.length > 1 ? { kind: "list", value: s.slice(1) } : null;
  const tk = s.toUpperCase().replace(/\s+(EQUITY|EQ)$/, "").replace(/\s+US$/, ".US");
  return /^[A-Z0-9][A-Z0-9.\-^=]{0,14}$/.test(tk) ? { kind: "ticker", value: tk } : null;
}
export function parseChips(text: string): Chip[] {
  const out: Chip[] = [];
  for (const part of text.split(/[,;\n]+/)) {
    const c = parseChip(part);
    if (c && !out.some((x) => x.kind === c.kind && x.value === c.value)) out.push(c);
  }
  return out;
}
export const chipKey = (c: Chip) => `${c.kind}:${c.value}`;
export function addChips(chips: Chip[], add: Chip[]): Chip[] {
  const have = new Set(chips.map(chipKey));
  return [...chips, ...add.filter((c) => !have.has(chipKey(c)) && have.add(chipKey(c)))].slice(0, 60);
}
export function chipLabel(c: Chip, holdings = "Holdings"): string {
  return c.kind === "holdings" ? holdings : c.kind === "list" ? `@${c.value}` : c.kind === "stage" ? `Stage: ${c.value}` : c.value.replace(/\.US$/, " US");
}

/** Resolved tickers of the chips: `resolve(chip)` gives holdings / list / stage members (async work done by the caller). */
export function chipTickers(chips: Chip[], resolved: Record<string, string[]>): string[] {
  const out: string[] = [];
  for (const c of chips) for (const t of c.kind === "ticker" ? [c.value] : resolved[chipKey(c)] ?? []) if (!out.includes(t)) out.push(t);
  return out;
}

/** Tails of "RMS supply chain or ai" / "RMS @NVDA" / "RMS NVDA.US": @x or ticker-shaped single token at the start -> chips, rest -> query. */
export function splitTails(tails: string[], security?: string): { chips: Chip[]; q: string } {
  const chips: Chip[] = security ? [{ kind: "ticker", value: security.toUpperCase() }] : [];
  const words: string[] = [];
  for (const w of tails) {
    if (w.startsWith("@") && w.length > 1 && !words.length) {
      const c = parseChip(w);
      if (c) { chips.push(/\./.test(w) || /^@[A-Z]{1,5}\d{0,2}$/.test(w) ? { kind: "ticker", value: w.slice(1).toUpperCase() } : c); continue; }
    }
    words.push(w);
  }
  return { chips: addChips([], chips), q: words.join(" ").trim() };
}

/** State -> query params of GET /api/rms/search (and /trends). `tickers` = resolved chip tickers. */
export function toParams(st: RmsState, tickers: string[], extra: Record<string, string | number | undefined> = {}): Record<string, string> {
  const o: Record<string, string> = {};
  const put = (k: string, v: string | number | undefined | null) => { if (v !== undefined && v !== null && v !== "") o[k] = String(v); };
  put("q", st.q.trim());
  put("tickers", tickers.join(","));
  if (tickers.length) put("match", st.match);
  for (const k of LIST_FILTERS) put(k, st.lists[k].join(","));
  put("annotations", st.annotations);
  put("status", st.status);
  put("from", st.from);
  put("to", st.to);
  put("synonyms", st.synonyms ? "1" : "0");
  const server = st.sort === "date" || st.sort === "matches" ? st.sort : st.sort === "relevance" ? "relevance" : "";
  put("sort", server);
  for (const [k, v] of Object.entries(extra)) put(k, v);
  return o;
}

/** Compact, shareable form of the state: only non-defaults. */
export function stateToQuery(st: RmsState): string {
  const d = emptyState();
  const p = new URLSearchParams();
  if (st.q) p.set("q", st.q);
  if (st.chips.length) p.set("chips", st.chips.map((c) => `${c.kind}~${c.value}`).join("|"));
  if (st.match !== d.match) p.set("match", st.match);
  for (const k of LIST_FILTERS) if (st.lists[k].length) p.set(k, st.lists[k].join("|"));
  for (const k of ["annotations", "status", "from", "to", "tab", "view", "sort"] as const) if (st[k] !== d[k]) p.set(k, String(st[k]));
  if (!st.synonyms) p.set("syn", "0");
  if (st.details) p.set("details", "1");
  if (st.dir !== d.dir) p.set("dir", String(st.dir));
  if (st.cols.length) p.set("cols", st.cols.join("|"));
  return p.toString();
}

const SORTS: SortKey[] = ["relevance", "date", "matches", "title", "type", "security", "owner", "team"];
export function stateFromQuery(text: string): RmsState {
  const st = emptyState();
  const p = new URLSearchParams(text.replace(/^\?/, ""));
  st.q = p.get("q") ?? "";
  st.chips = (p.get("chips") ?? "").split("|").filter(Boolean).flatMap((s): Chip[] => {
    const i = s.indexOf("~");
    const kind = s.slice(0, i) as ChipKind;
    return i > 0 && ["ticker", "holdings", "list", "stage"].includes(kind) ? [{ kind, value: s.slice(i + 1) }] : [];
  });
  if (p.get("match") === "all") st.match = "all";
  for (const k of LIST_FILTERS) st.lists[k] = (p.get(k) ?? "").split("|").filter(Boolean);
  const a = p.get("annotations") ?? "";
  st.annotations = (["any", "comments", "attachments", "none"].includes(a) ? a : "") as RmsState["annotations"];
  st.status = p.get("status") ?? "";
  st.from = /^\d{4}-\d{2}-\d{2}$/.test(p.get("from") ?? "") ? p.get("from")! : "";
  st.to = /^\d{4}-\d{2}-\d{2}$/.test(p.get("to") ?? "") ? p.get("to")! : "";
  st.synonyms = p.get("syn") !== "0";
  st.tab = p.get("tab") === "missed" ? "missed" : "notebook";
  st.view = p.get("view") === "trends" ? "trends" : "documents";
  st.details = p.get("details") === "1";
  const s = p.get("sort") as SortKey;
  st.sort = SORTS.includes(s) ? s : "relevance";
  st.dir = p.get("dir") === "1" ? 1 : -1;
  st.cols = (p.get("cols") ?? "").split("|").filter((c) => ["date", "owner", "team"].includes(c));
  return st;
}

// ------------------------------------------------------------------ trends
export interface Bucket { period: string; n: number }
/** Bar heights (px, 0..h) scaled to the biggest bucket; a non-zero bucket is at least 1 px tall. */
export function trendHeights(buckets: Bucket[], h: number): number[] {
  const max = Math.max(0, ...buckets.map((b) => b.n));
  return buckets.map((b) => (b.n <= 0 || !max ? 0 : Math.max(1, Math.round((b.n / max) * h))));
}
/** Axis labels: the year (or "Jan") at each January / first bucket. */
export function trendTicks(buckets: Bucket[]): { i: number; label: string; year: boolean }[] {
  const out: { i: number; label: string; year: boolean }[] = [];
  buckets.forEach((b, i) => {
    const m = /^(\d{4})-(\d{2})/.exec(b.period);
    if (!m) return;
    if (i === 0 || m[2] === "01") out.push({ i, label: m[1], year: true });
    else if (["04", "07", "10"].includes(m[2])) out.push({ i, label: MONTHS[Number(m[2]) - 1], year: false });
  });
  return out;
}
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** Date range [from, to] covered by a bucket label (month "2026-03", quarter "2026-Q1", day/week "2026-03-02"). */
export function bucketRange(period: string): { from: string; to: string } | null {
  let m = /^(\d{4})-(\d{2})$/.exec(period);
  if (m) {
    const last = new Date(Date.UTC(+m[1], +m[2], 0)).getUTCDate();
    return { from: `${m[1]}-${m[2]}-01`, to: `${m[1]}-${m[2]}-${String(last).padStart(2, "0")}` };
  }
  m = /^(\d{4})-Q([1-4])$/.exec(period);
  if (m) {
    const a = (+m[2] - 1) * 3 + 1, b = a + 2;
    const last = new Date(Date.UTC(+m[1], b, 0)).getUTCDate();
    return { from: `${m[1]}-${String(a).padStart(2, "0")}-01`, to: `${m[1]}-${String(b).padStart(2, "0")}-${last}` };
  }
  m = /^(\d{4}-\d{2}-\d{2})$/.exec(period);
  if (m) return { from: m[1], to: new Date(Date.parse(m[1]) + 6 * 86_400_000).toISOString().slice(0, 10) };
  return null;
}

// ------------------------------------------------------------------ sorting
export interface DocRow {
  id: number; title: string; doc_type: string; tickers: string[]; owner?: string | null; team?: string | null; doc_date?: string | null;
  updated_at?: string; status?: string; pinned?: boolean | number; matches?: number; score?: number;
}
const keyOf = (d: DocRow, k: SortKey): string | number => {
  switch (k) {
    case "title": return (d.title ?? "").toLowerCase();
    case "type": return (d.doc_type ?? "").toLowerCase();
    case "security": return (d.tickers?.[0] ?? "").toLowerCase();
    case "owner": return (d.owner ?? "").toLowerCase();
    case "team": return (d.team ?? "").toLowerCase();
    case "date": return d.doc_date ?? d.updated_at ?? "";
    case "matches": return d.matches ?? 0;
    default: return d.score ?? 0;
  }
};
/** Client-side sort of the loaded page: pinned documents stay on top, ties keep the server (relevance) order. */
export function sortDocs<T extends DocRow>(docs: T[], key: SortKey, dir: 1 | -1): T[] {
  return docs.map((d, i) => ({ d, i })).sort((a, b) => {
    const pa = a.d.pinned ? 1 : 0, pb = b.d.pinned ? 1 : 0;
    if (pa !== pb) return pb - pa;
    if (key === "relevance" && dir === -1) return a.i - b.i;
    const x = keyOf(a.d, key), y = keyOf(b.d, key);
    const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
    return c ? c * dir : a.i - b.i;
  }).map((x) => x.d);
}
/** Header click: same key flips direction, a new key starts descending for numbers/dates, ascending for text. */
export function nextSort(st: Pick<RmsState, "sort" | "dir">, key: SortKey): { sort: SortKey; dir: 1 | -1 } {
  if (st.sort === key) return { sort: key, dir: st.dir === 1 ? -1 : 1 };
  return { sort: key, dir: ["date", "matches", "relevance"].includes(key) ? -1 : 1 };
}

// ------------------------------------------------------------------ text helpers
/** `<mark>…</mark>`-free split of an excerpt using the worker's hl ranges [[s,e]]. */
export function highlight(text: string, hl: [number, number][] | undefined): { t: string; on: boolean }[] {
  const out: { t: string; on: boolean }[] = [];
  let at = 0;
  for (const [s, e] of [...(hl ?? [])].sort((a, b) => a[0] - b[0])) {
    if (s < at || e <= s || s > text.length) continue;
    if (s > at) out.push({ t: text.slice(at, s), on: false });
    out.push({ t: text.slice(s, Math.min(e, text.length)), on: true });
    at = Math.min(e, text.length);
  }
  if (at < text.length) out.push({ t: text.slice(at), on: false });
  return out;
}

/** Default name of a saved search / alert. */
export function searchName(st: RmsState, tickers: string[]): string {
  return [st.q.trim(), tickers.slice(0, 3).join(" ")].filter(Boolean).join(" · ").slice(0, 60) || "RMS";
}

/** Prompt handed to ASK for the current search. */
export function askPrompt(st: RmsState, tickers: string[], en: boolean): string {
  const q = st.q.trim(), tk = tickers.slice(0, 12).join(", ");
  if (en) return `Using my RMS research notes${q ? ` matching "${q}"` : ""}${tk ? ` for ${tk}` : ""}, summarise the key insights, risks and opportunities.`;
  return `Usando minhas notas de pesquisa do RMS${q ? ` sobre "${q}"` : ""}${tk ? ` para ${tk}` : ""}, resuma os principais insights, riscos e oportunidades.`;
}

/** Pasted/dropped file names worth importing (the worker lists the formats; the UI only skips folders and empties). */
export const IMPORT_EXT = /\.(docx|eml|mht|mhtml|html?|pdf|pptx|xlsx|md|txt|csv)$/i;
export const importable = (name: string) => IMPORT_EXT.test(name);

/** Signs and colour class of a "missed opportunities" move (fraction). */
export const moveClass = (v: number | null | undefined) => (v == null ? "" : v > 0 ? "up" : v < 0 ? "down" : "");

/** "{n} new" badge text; empty when nothing is new. */
export const newBadge = (n: number, en: boolean) => (n > 0 ? `${n} ${en ? "new" : "novos"}` : "");

/** Where each tab of the hub opens (existing functions, with tails). Notebook and Missed render inside RMS. */
export const TAB_FUNCTIONS: { id: string; pt: string; en: string; fn?: string; tails?: string[] }[] = [
  { id: "notebook", pt: "Caderno", en: "Notebook" },
  { id: "watchlist", pt: "Lista de ativos", en: "Watchlist", fn: "W" },
  { id: "holdings", pt: "Carteira", en: "Holdings", fn: "PORT" },
  { id: "factor", pt: "Modelo de fatores", en: "Factor Model", fn: "FCTR" },
  { id: "estimates", pt: "Estimativas", en: "Estimates", fn: "EST" },
  { id: "scores", pt: "Scores de fatores", en: "Factor Scores", fn: "FSCR" },
  { id: "missed", pt: "Oportunidades perdidas", en: "Missed Opportunities" },
  { id: "order", pt: "Modelagem de ordens e rebalanceamento", en: "Order Modeling & Rebalance", fn: "ALOC", tails: ["REBAL"] },
  { id: "analytics", pt: "Análise de carteira", en: "Portfolio Analytics", fn: "PERF" },
  { id: "models", pt: "Carteiras-modelo", en: "Model Portfolios", fn: "ALOC" },
];
