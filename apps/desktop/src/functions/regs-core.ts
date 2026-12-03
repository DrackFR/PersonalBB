// REGS without the DOM (tests/regs.test.ts): the command tails of docs/regs.md §6 (parseTails / toTails), the query
// strings of the list, news, calendar and matrix routes, subscriptions (saved searches) and their names, labels with
// fallbacks, dates and deadlines ("até 12/12" / "closes Dec 12", days to go, the weeks of the calendar), the facet column
// and the filter chips, the matrix heat scale, the feed status of SRC and the ranges of search words in a title.
// Pure: the language, the time zone and "today" are parameters; the shapes come from regs-types.ts.
import type { Collecting, DocType, Facets, FeedRow, MatrixAnswer, Pair, RegItem, RegsMeta, Region, Stage, SubQuery } from "./regs-types";

export type Lang = "pt" | "en";
export type Page = "home" | "region" | "news" | "search" | "cal" | "map" | "my" | "src";
export type Sort = "new" | "rank" | "close" | "effective";

export const REGIONS: readonly Region[] = ["BR", "AMER", "EU", "UK", "APAC", "GLOBAL"];
/** The order of the regional blocks of the home and of the tabs (the reference: Brazil, EU, UK, Americas, APAC, Global). */
export const HOME_REGIONS: readonly Region[] = ["BR", "EU", "UK", "AMER", "APAC", "GLOBAL"];
export const SORTS: readonly Sort[] = ["new", "rank", "close", "effective"];
/** Rows per page of a list: "<n> <GO>" opens row n; 90–92 open the panel's Actions/Output/Settings menus and 96–98
 *  the action bar, so a page stops at 89. */
export const PAGE_SIZE = 89;

/** Short region names (tabs and section headers). */
export const REGION_SHORT: Record<Region, Pair> = {
  BR: ["Brasil", "Brazil"], EU: ["UE", "EU"], UK: ["Reino Unido", "UK"], AMER: ["Américas", "Americas"], APAC: ["APAC", "APAC"], GLOBAL: ["Global", "Global"],
};
const REGION_FALLBACK: Record<Region, Pair> = {
  BR: ["Brasil", "Brazil"], AMER: ["Américas", "Americas"], EU: ["UE e Europa", "EU & Europe"], UK: ["Reino Unido", "UK"],
  APAC: ["Ásia-Pacífico", "APAC"], GLOBAL: ["Global (padrões internacionais)", "Global (standard setters)"],
};
const TYPE_FALLBACK: Record<DocType, Pair> = {
  proposal: ["Proposta", "Proposal"], consultation: ["Consulta pública", "Consultation"], final: ["Norma final", "Final rule"],
  guidance: ["Orientação", "Guidance"], enforcement: ["Sanção", "Enforcement"], speech: ["Discurso", "Speech"], report: ["Relatório", "Report"],
  legislation: ["Legislação", "Legislation"], decision: ["Decisão", "Decision"], notice: ["Aviso", "Notice"], press: ["Comunicado", "Press release"],
};
const STAGE_FALLBACK: Record<Stage, Pair> = {
  open: ["Aberta a comentários", "Open for comment"], closed: ["Consulta encerrada", "Comment closed"], proposed: ["Proposta", "Proposed"],
  adopted: ["Adotada", "Adopted"], in_force: ["Em vigor", "In force"],
};

/** The vocabularies when /api/regs/meta could not be read: labels still read well, lists are empty. */
export const fallbackMeta = (): RegsMeta => ({
  regions: { ...REGION_FALLBACK }, jurisdictions: {}, types: { ...TYPE_FALLBACK }, areas: {}, stages: { ...STAGE_FALLBACK }, regulators: {},
});

// ------------------------------------------------------------------ tails grammar (docs/regs.md §6)

export interface Tails {
  page: Page;
  /** A region page, or the region filter of the archive and the calendar. */
  region: Region | null;
  /** Search words of the archive (SEARCH) and of the press page (NEWS), lower case. */
  q: string;
  /** ID:<key>: open the reader on one item. */
  id: string | null;
  /** R: regulator codes, J: jurisdiction codes (upper case). */
  reg: string[];
  jur: string[];
  /** T: document types, A: policy areas, S: stages (lower-case ids). */
  type: string[];
  area: string[];
  stage: string[];
  /** Y: one year (the archive's year facet). */
  year: number | null;
  /** D: the window in days. */
  days: number | null;
  sort: Sort | null;
  /** SUB:<id>: the items of one subscription. */
  sub: string | null;
}

export const emptyTails = (): Tails => ({ page: "home", region: null, q: "", id: null, reg: [], jur: [], type: [], area: [], stage: [], year: null, days: null, sort: null, sub: null });

const REGION_WORDS: Record<string, Region> = {
  BR: "BR", BRASIL: "BR", BRAZIL: "BR", AMER: "AMER", AMERICAS: "AMER", EU: "EU", EUROPA: "EU", EUROPE: "EU", UK: "UK", APAC: "APAC", ASIA: "APAC", GLOBAL: "GLOBAL",
};
const PAGE_WORDS: Record<string, Page> = { HOME: "home", NEWS: "news", CAL: "cal", MAP: "map", MY: "my", SRC: "src" };
const PAGE_TAIL: Partial<Record<Page, string>> = { news: "NEWS", cal: "CAL", map: "MAP", my: "MY", src: "SRC" };
const FILTER = /^(R|J|T|A|S|Y|D|SORT|SUB|ID):(.*)$/i;
/** Pages that read the search words. */
const WITH_Q: readonly Page[] = ["search", "news"];

const listOf = (v: string, upper: boolean) => v.split(",").map((x) => x.trim()).filter(Boolean).map((x) => (upper ? x.toUpperCase() : x.toLowerCase()));
const union = (a: string[], b: string[]) => [...new Set([...a, ...b])];

function applyFilter(s: Tails, k: string, v: string) {
  const n = Number(v.trim());
  switch (k) {
    case "R": s.reg = union(s.reg, listOf(v, true)); break;
    case "J": s.jur = union(s.jur, listOf(v, true)); break;
    case "T": s.type = union(s.type, listOf(v, false)); break;
    case "A": s.area = union(s.area, listOf(v, false)); break;
    case "S": s.stage = union(s.stage, listOf(v, false)); break;
    case "Y": s.year = Number.isInteger(n) && n >= 1900 && n <= 2200 ? n : null; break;
    case "D": s.days = Number.isInteger(n) && n > 0 && n <= 36500 ? n : null; break;
    case "SORT": { const x = v.trim().toLowerCase(); s.sort = (SORTS as readonly string[]).includes(x) ? x as Sort : null; break; }
    case "SUB": s.sub = v.trim().toLowerCase() || null; break;
    case "ID": s.id = v.trim().toLowerCase() || null; break;
  }
}

/** The tails of "REGS …" (the command line upper-cases them). No page word = the home; a region word = its page;
 *  SEARCH <words> = the archive (NEWS SEARCH <words> searches the press); a loose word searches the archive too. Filters
 *  (R: J: T: A: S: Y: D: SORT: SUB: ID:) may come anywhere, also after the search words. */
export function parseTails(tokens: readonly string[]): Tails {
  const s = emptyTails();
  const words: string[] = [];
  let page: Page | null = null, searching = false;
  for (const raw of tokens) {
    const tok = String(raw ?? "").trim();
    if (!tok) continue;
    const f = FILTER.exec(tok);
    if (f) { applyFilter(s, f[1].toUpperCase(), f[2]); continue; }
    if (searching) { words.push(tok); continue; }
    const up = tok.toUpperCase();
    if (up === "SEARCH") { searching = true; if (!page || page === "home") page = "search"; continue; }
    if (REGION_WORDS[up]) { s.region = REGION_WORDS[up]; continue; }
    if (PAGE_WORDS[up]) { page = PAGE_WORDS[up]; continue; }
    words.push(tok);
  }
  s.page = page ?? (words.length ? "search" : s.region ? "region" : "home");
  if (s.page === "home") s.region = null;
  s.q = WITH_Q.includes(s.page) ? words.join(" ").replace(/\s+/g, " ").trim().toLowerCase() : "";
  return s;
}

/** The tails of a state, upper case as the command line writes them (parseTails(toTails(s)) gives s back). */
export function toTails(x: Partial<Tails>): string[] {
  const s: Tails = { ...emptyTails(), ...x };
  const out: string[] = [];
  const page: Page = s.page === "region" && !s.region ? "home" : s.page;
  if (s.region && page !== "home") out.push(s.region);
  if (PAGE_TAIL[page]) out.push(PAGE_TAIL[page]!);
  const list = (k: string, v: string[]) => { if (v.length) out.push(`${k}:${v.join(",")}`.toUpperCase()); };
  list("R", s.reg);
  list("J", s.jur);
  list("T", s.type);
  list("A", s.area);
  list("S", s.stage);
  if (s.year) out.push(`Y:${s.year}`);
  if (s.days) out.push(`D:${s.days}`);
  if (s.sort) out.push(`SORT:${s.sort.toUpperCase()}`);
  if (s.sub) out.push(`SUB:${s.sub.toUpperCase()}`);
  if (s.id) out.push(`ID:${s.id.toUpperCase()}`);
  const words = WITH_Q.includes(page) ? s.q.trim().split(/\s+/).filter(Boolean).map((w) => w.toUpperCase()) : [];
  if (page === "search" || words.length) out.push("SEARCH", ...words);
  return out;
}

/** The command line of a state ("REGS EU T:CONSULTATION SEARCH BASEL"). */
export const toCommand = (x: Partial<Tails>) => ["REGS", ...toTails(x)].join(" ");

// ------------------------------------------------------------------ routes

/** "a=1&b=2": empty, null and false values are left out; true is 1. */
export function qstr(o: Record<string, string | number | boolean | null | undefined>): string {
  return Object.entries(o)
    .filter(([, v]) => v !== undefined && v !== null && v !== "" && v !== false)
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v === true ? "1" : String(v))}`)
    .join("&");
}

/** GET /api/regs/items for a list page: the filters of the tails, a page of rows, facets and an optional poll kick.
 *  `today` is the screen's day in its time zone (stages count from it, not from the UTC date). */
export function itemsPath(s: Tails, o: { limit?: number; offset?: number; facets?: boolean; refresh?: boolean; today?: string } = {}): string {
  const y = s.year;
  return `/api/regs/items?${qstr({
    region: s.region, jur: s.jur.join(","), reg: s.reg.join(","), type: s.type.join(","), area: s.area.join(","), stage: s.stage.join(","),
    q: s.q.trim(), from: y ? `${y}-01-01` : null, to: y ? `${y}-12-31` : null, days: s.days, sort: s.sort, sub: s.sub,
    limit: o.limit ?? PAGE_SIZE, offset: o.offset || null, facets: !!o.facets, refresh: !!o.refresh, today: o.today,
  })}`;
}

export const newsPath = (hours: number, q: string, limit = PAGE_SIZE) => `/api/regs/news?${qstr({ hours, q: q.trim(), limit })}`;

export const calendarPath = (s: Tails, back: number, ahead: number, today?: string) =>
  `/api/regs/calendar?${qstr({ back, ahead, region: s.region, area: s.area.join(","), reg: s.reg.join(","), today })}`;

export const matrixPath = (days: number, by: "jurisdiction" | "region", type: string | null) => `/api/regs/matrix?${qstr({ days, by, type })}`;

// ------------------------------------------------------------------ labels

export const pick = (p: Pair | null | undefined, lang: Lang, fallback = ""): string => (p ? (lang === "en" ? p[1] || p[0] : p[0]) : fallback);

export type FacetKey = "region" | "jurisdiction" | "regulator" | "type" | "area" | "stage" | "year";
export const FACET_KEYS: readonly FacetKey[] = ["region", "jurisdiction", "regulator", "type", "area", "stage", "year"];
export const FACET_TITLES: Record<FacetKey, Pair> = {
  region: ["Região", "Region"], jurisdiction: ["Jurisdição", "Jurisdiction"], regulator: ["Regulador", "Regulator"], type: ["Tipo de documento", "Document type"],
  area: ["Área", "Policy area"], stage: ["Estágio", "Stage"], year: ["Ano", "Year"],
};

const capital = (id: string) => (id.length <= 4 ? id.toUpperCase() : id.charAt(0).toUpperCase() + id.slice(1).replace(/_/g, " "));

/** The label of a vocabulary id in the language; unknown ids read as themselves. */
export function labelOf(meta: RegsMeta | null | undefined, kind: FacetKey, id: string, lang: Lang): string {
  switch (kind) {
    case "region": return pick(meta?.regions?.[id as Region] ?? REGION_FALLBACK[id as Region], lang, id);
    case "jurisdiction": return pick(meta?.jurisdictions?.[id]?.label, lang, id);
    case "type": return pick(meta?.types?.[id as DocType] ?? TYPE_FALLBACK[id as DocType], lang, capital(id));
    case "area": return pick(meta?.areas?.[id], lang, capital(id));
    case "stage": return pick(meta?.stages?.[id as Stage] ?? STAGE_FALLBACK[id as Stage], lang, capital(id));
    default: return id;
  }
}

// ------------------------------------------------------------------ subscriptions

/** The saved search of a list: words, region, jurisdictions, regulators, types and areas (stage and dates are not part
 *  of a subscription). */
export function subQueryOf(s: Tails): SubQuery {
  return cleanSubQuery({ q: s.q, region: s.region ? [s.region] : [], jur: s.jur, reg: s.reg, type: s.type, area: s.area });
}

/** Trimmed, deduplicated, codes upper case and ids lower case; empty fields left out. */
export function cleanSubQuery(q: SubQuery): SubQuery {
  const out: SubQuery = {};
  const words = (q.q ?? "").replace(/\s+/g, " ").trim();
  if (words) out.q = words;
  const put = (k: "region" | "jur" | "reg" | "type" | "area", upper: boolean) => {
    const v = [...new Set((q[k] ?? []).flatMap((x) => listOf(String(x), upper)))]
      .filter((x) => k !== "region" || (REGIONS as readonly string[]).includes(x));
    if (v.length) out[k] = v;
  };
  put("region", true);
  put("jur", true);
  put("reg", true);
  put("type", false);
  put("area", false);
  return out;
}

/** The archive state of a saved search (its first region only: a page has one). */
export function tailsOfSub(q: SubQuery): Tails {
  const c = cleanSubQuery(q);
  return { ...emptyTails(), page: "search", q: (c.q ?? "").toLowerCase(), region: (c.region?.[0] as Region | undefined) ?? null,
    jur: c.jur ?? [], reg: c.reg ?? [], type: c.type ?? [], area: c.area ?? [] };
}

/** What a saved search covers, part by part. */
export function subParts(q: SubQuery, meta: RegsMeta | null | undefined, lang: Lang): string[] {
  const c = cleanSubQuery(q);
  const lab = (k: FacetKey) => (id: string) => labelOf(meta, k, id, lang);
  return [c.q ? `"${c.q}"` : "", (c.reg ?? []).join(", "), (c.jur ?? []).map(lab("jurisdiction")).join(", "), (c.region ?? []).map(lab("region")).join(", "),
    (c.type ?? []).map(lab("type")).join(", "), (c.area ?? []).map(lab("area")).join(", ")].filter(Boolean);
}

/** A default name for a subscription ("SEC · Cripto · "stablecoin""), at most `max` characters. */
export function subName(q: SubQuery, meta: RegsMeta | null | undefined, lang: Lang, max = 60): string {
  const c = cleanSubQuery(q);
  const lab = (k: FacetKey) => (id: string) => labelOf(meta, k, id, lang);
  const parts = [(c.reg ?? []).join(", "), (c.jur ?? []).map(lab("jurisdiction")).join(", "), (c.region ?? []).map(lab("region")).join(", "),
    (c.area ?? []).map(lab("area")).join(", "), (c.type ?? []).map(lab("type")).join(", "), c.q ? `"${c.q}"` : ""].filter(Boolean);
  const name = parts.join(" · ") || (lang === "en" ? "All publications" : "Todas as publicações");
  return name.length > max ? `${name.slice(0, max - 1).trimEnd()}…` : name;
}

// ------------------------------------------------------------------ dates

/** The calendar day of an instant in a time zone (YYYY-MM-DD). */
export const ymdIn = (d: Date, tz: string): string => new Intl.DateTimeFormat("en-CA", { timeZone: tz }).format(d);
const DAY = /^(\d{4})-(\d{2})-(\d{2})/;
const dayNum = (x: string): number | null => {
  const m = DAY.exec(x);
  return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) / 864e5 : null;
};
const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** When an item came out: its publication time, else when REGS first saw it. */
export const itemWhen = (it: { published_at?: string | null; first_seen?: string | null }): string => it.published_at || it.first_seen || "";
/** The calendar day of a time in the display zone `tz`; a bare YYYY-MM-DD (a source's own day) stays as it is. */
export function dayOf(iso: string | null | undefined, tz: string): string {
  if (!iso) return "";
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  try {
    return ymdIn(d, tz);
  } catch {
    return ymdIn(d, "UTC");
  }
}
/** What the time column, its hover and the reader band show: the publication time, or only the day (in the display
 *  zone) an undated item was first seen (EUR-Lex, IFRS feeds give no time; their collection hour must not read as a
 *  publication time). itemWhen stays the sort key and the export value. */
export const itemStamp = (it: { published_at?: string | null; first_seen?: string | null }, tz: string): string =>
  it.published_at || dayOf(it.first_seen, tz);

/** Whole days from `today` to `date` (negative: past); null without a date. */
export function daysLeft(date: string | null | undefined, today: string): number | null {
  const a = date ? dayNum(date) : null, b = dayNum(today);
  return a === null || b === null ? null : Math.round(a - b);
}

/** "12/12" (pt) / "Dec 12" (en). */
export function shortDay(date: string | null | undefined, lang: Lang): string {
  const m = date ? DAY.exec(date) : null;
  if (!m) return "";
  return lang === "en" ? `${MONTHS_EN[+m[2] - 1]} ${+m[3]}` : `${m[3]}/${m[2]}`;
}

/** "12/12/2026" (pt) / "Dec 12, 2026" (en). */
export function fullDay(date: string | null | undefined, lang: Lang): string {
  const m = date ? DAY.exec(date) : null;
  if (!m) return "";
  return lang === "en" ? `${MONTHS_EN[+m[2] - 1]} ${+m[3]}, ${m[1]}` : `${m[3]}/${m[2]}/${m[1]}`;
}

/** "hoje", "amanhã", "em 5 dias", "ontem", "há 3 dias" (and English). */
export function daysText(n: number | null, lang: Lang): string {
  if (n === null) return "";
  const en = lang === "en";
  if (n === 0) return en ? "today" : "hoje";
  if (n === 1) return en ? "tomorrow" : "amanhã";
  if (n === -1) return en ? "yesterday" : "ontem";
  return n > 0 ? (en ? `in ${n} days` : `em ${n} dias`) : (en ? `${-n} days ago` : `há ${-n} dias`);
}

/** Days to go in a narrow column: "hoje", "1 dia", "12 dias" (past: "−3 d"). */
export function daysShort(n: number | null, lang: Lang): string {
  if (n === null) return "";
  if (n === 0) return lang === "en" ? "today" : "hoje";
  if (n < 0) return `−${-n} d`;
  return lang === "en" ? `${n} day${n === 1 ? "" : "s"}` : `${n} dia${n === 1 ? "" : "s"}`;
}

/** The comment deadline: "até 12/12" / "closes Dec 12"; past: "encerrada 12/12" / "closed Dec 12". */
export function closesText(date: string | null | undefined, today: string, lang: Lang): string {
  const n = daysLeft(date, today);
  if (n === null) return "";
  const d = shortDay(date, lang);
  return n >= 0 ? (lang === "en" ? `closes ${d}` : `até ${d}`) : (lang === "en" ? `closed ${d}` : `encerrada ${d}`);
}

/** The effective date: "vigora 01/01" / "effective Jan 1"; past: "em vigor desde 01/01" / "in force since Jan 1". */
export function effectiveText(date: string | null | undefined, today: string, lang: Lang): string {
  const n = daysLeft(date, today);
  if (n === null) return "";
  const d = shortDay(date, lang);
  return n >= 0 ? (lang === "en" ? `effective ${d}` : `vigora ${d}`) : (lang === "en" ? `in force since ${d}` : `em vigor desde ${d}`);
}

export interface DateChip { text: string; cls: "open" | "soon" | "effective" }

/** The chip of a list row: an open consultation ("até 12/12", "soon" within 7 days), else an effective date within
 *  120 days; null otherwise. */
export function rowChip(it: Pick<RegItem, "comment_close" | "effective_on">, today: string, lang: Lang): DateChip | null {
  const c = daysLeft(it.comment_close, today);
  if (c !== null && c >= 0) return { text: closesText(it.comment_close, today, lang), cls: c <= 7 ? "soon" : "open" };
  const e = daysLeft(it.effective_on, today);
  if (e !== null && e >= 0 && e <= 120) return { text: effectiveText(it.effective_on, today, lang), cls: "effective" };
  return null;
}

/** The "Closes / Effective" column: the comment deadline when there is one, else the effective date. */
export function dueText(it: Pick<RegItem, "comment_close" | "effective_on">, today: string, lang: Lang): string {
  return it.comment_close ? closesText(it.comment_close, today, lang) : it.effective_on ? effectiveText(it.effective_on, today, lang) : "";
}

/** The Monday of a date's week (YYYY-MM-DD). */
export function weekStart(date: string): string {
  const n = dayNum(date);
  if (n === null) return "";
  const d = new Date(n * 864e5);
  const back = (d.getUTCDay() + 6) % 7;
  return new Date((n - back) * 864e5).toISOString().slice(0, 10);
}

export interface Week<T> { start: string; label: Pair; items: T[] }

/** Items by calendar week (Monday first), the weeks in date order, the items by date: "Esta semana", "Próxima semana",
 *  "Semana passada", else "Semana de 15/12" / "Week of Dec 15". Items without a date are left out. */
export function byWeek<T>(items: readonly T[], dateOf: (x: T) => string | null | undefined, today: string): Week<T>[] {
  const now = dayNum(weekStart(today));
  const weeks = new Map<string, { d: string; x: T }[]>();
  for (const x of items) {
    const d = dateOf(x);
    if (!d || dayNum(d) === null) continue;
    const w = weekStart(d);
    if (!weeks.has(w)) weeks.set(w, []);
    weeks.get(w)!.push({ d: d.slice(0, 10), x });
  }
  return [...weeks.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([start, rows]) => {
    const k = now === null ? NaN : Math.round((dayNum(start)! - now) / 7);
    const label: Pair = k === 0 ? ["Esta semana", "This week"] : k === 1 ? ["Próxima semana", "Next week"] : k === -1 ? ["Semana passada", "Last week"]
      : [`Semana de ${shortDay(start, "pt")}`, `Week of ${shortDay(start, "en")}`];
    return { start, label, items: rows.sort((a, b) => a.d.localeCompare(b.d)).map((r) => r.x) };
  });
}

/** "Primeira coleta em andamento: 12 de 40 fontes" while the store fills for the first time; "" otherwise. */
export function collectingText(c: Collecting | null | undefined, lang: Lang): string {
  if (!c) return "";
  return lang === "en" ? `First collection in progress: ${c.done} of ${c.total} feeds` : `Primeira coleta em andamento: ${c.done} de ${c.total} fontes`;
}

// ------------------------------------------------------------------ facets and filter chips

export interface FacetEntry { id: string; n: number; label: string; title?: string; on: boolean }

/** Whether a facet value is one of the list's filters. */
export function isOn(s: Tails, key: FacetKey, id: string): boolean {
  switch (key) {
    case "region": return s.region === id;
    case "jurisdiction": return s.jur.includes(id);
    case "regulator": return s.reg.includes(id);
    case "type": return s.type.includes(id);
    case "area": return s.area.includes(id);
    case "stage": return s.stage.includes(id);
    case "year": return s.year !== null && String(s.year) === id;
  }
}

const flip = (list: string[], id: string) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);

/** The state after a click on a facet value: lists toggle the value, region and year are one value or none. Leaving
 *  the region of a region page goes to the archive with the other filters. */
export function toggleFacet(s: Tails, key: FacetKey, id: string): Tails {
  const n: Tails = { ...s, id: null, reg: [...s.reg], jur: [...s.jur], type: [...s.type], area: [...s.area], stage: [...s.stage] };
  switch (key) {
    case "region": n.region = s.region === id ? null : id as Region; break;
    case "jurisdiction": n.jur = flip(n.jur, id); break;
    case "regulator": n.reg = flip(n.reg, id); break;
    case "type": n.type = flip(n.type, id); break;
    case "area": n.area = flip(n.area, id); break;
    case "stage": n.stage = flip(n.stage, id); break;
    case "year": n.year = isOn(s, "year", id) ? null : Number(id) || null; break;
  }
  if (n.page === "region" && !n.region) n.page = "search";
  return n;
}

/** One facet's values with counts and labels: most frequent first (years newest first, stages in their order), at most
 *  `limit`, plus the active ones that the counts left out. */
export function facetEntries(f: Facets | null | undefined, key: FacetKey, s: Tails, meta: RegsMeta | null | undefined, lang: Lang, limit = 12): FacetEntry[] {
  const counts = f?.[key] ?? {};
  const order = key === "stage" ? Object.keys(STAGE_FALLBACK) : null;
  const entries = Object.entries(counts).filter(([id, n]) => id && n > 0).map(([id, n]): FacetEntry => ({
    id, n, label: key === "regulator" || key === "year" ? id : labelOf(meta, key, id, lang), on: isOn(s, key, id),
    title: key === "regulator" ? meta?.regulators?.[id]?.name : key === "jurisdiction" ? id : undefined,
  }));
  entries.sort((a, b) => key === "year" ? b.id.localeCompare(a.id)
    : order ? (order.indexOf(a.id) + 1 || 99) - (order.indexOf(b.id) + 1 || 99)
      : b.n - a.n || a.label.localeCompare(b.label));
  const out = entries.slice(0, limit);
  for (const e of entries.slice(limit)) if (e.on) out.push(e);
  const active: string[] = key === "region" ? (s.region ? [s.region] : []) : key === "year" ? (s.year ? [String(s.year)] : [])
    : key === "jurisdiction" ? s.jur : key === "regulator" ? s.reg : s[key];
  for (const id of active) if (!out.some((e) => e.id === id)) out.push({ id, n: 0, label: key === "regulator" || key === "year" ? id : labelOf(meta, key, id, lang), on: true });
  return out;
}

export interface Chip { key: FacetKey | "q" | "days" | "sub" | "sort"; id: string; label: string }

/** The active filters as removable chips, in the order of the facet column. */
export function activeChips(s: Tails, meta: RegsMeta | null | undefined, lang: Lang): Chip[] {
  const out: Chip[] = [];
  if (s.q.trim()) out.push({ key: "q", id: s.q, label: `"${s.q.trim()}"` });
  if (s.region && s.page !== "region") out.push({ key: "region", id: s.region, label: labelOf(meta, "region", s.region, lang) });
  for (const id of s.jur) out.push({ key: "jurisdiction", id, label: labelOf(meta, "jurisdiction", id, lang) });
  for (const id of s.reg) out.push({ key: "regulator", id, label: id });
  for (const id of s.type) out.push({ key: "type", id, label: labelOf(meta, "type", id, lang) });
  for (const id of s.area) out.push({ key: "area", id, label: labelOf(meta, "area", id, lang) });
  for (const id of s.stage) out.push({ key: "stage", id, label: labelOf(meta, "stage", id, lang) });
  if (s.year) out.push({ key: "year", id: String(s.year), label: String(s.year) });
  if (s.days) out.push({ key: "days", id: String(s.days), label: lang === "en" ? `last ${s.days} days` : `últimos ${s.days} dias` });
  if (s.sub) out.push({ key: "sub", id: s.sub, label: lang === "en" ? "Subscription" : "Assinatura" });
  return out;
}

/** The state without one chip's filter. */
export function dropChip(s: Tails, c: Pick<Chip, "key" | "id">): Tails {
  if (c.key === "q") return { ...s, id: null, q: "" };
  if (c.key === "days") return { ...s, id: null, days: null };
  if (c.key === "sub") return { ...s, id: null, sub: null };
  if (c.key === "sort") return { ...s, id: null, sort: null };
  return isOn(s, c.key, c.id) ? toggleFacet(s, c.key, c.id) : { ...s, id: null };
}

/** Every filter off: a region page keeps its region, the order (SORT) is kept. */
export function clearFilters(s: Tails): Tails {
  return { ...emptyTails(), page: s.page, region: s.page === "region" ? s.region : null, sort: s.sort };
}

export const hasFilters = (s: Tails) => activeChips(s, null, "en").length > 0;

// ------------------------------------------------------------------ the tracker's heat

/** Heat level 0–`steps` of a count against the largest cell, on a square-root scale (a few big cells do not wash the
 *  rest out); any count above zero is at least 1. */
export function heatLevel(n: number, max: number, steps = 5): number {
  if (!(n > 0) || !(max > 0)) return 0;
  return Math.max(1, Math.min(steps, Math.ceil(Math.sqrt(n / max) * steps)));
}

export const cellOf = (m: Pick<MatrixAnswer, "cells">, row: string, col: string): number => m.cells[`${row}|${col}`] ?? 0;

/** The largest cell of the matrix (0 when empty). */
export const matrixMax = (m: Pick<MatrixAnswer, "cells">): number => Object.values(m.cells).reduce((a, b) => (b > a ? b : a), 0);

// ------------------------------------------------------------------ feeds (SRC)

export type FeedState = "off" | "error" | "ok" | "pending";
export const FEED_STATES: Record<FeedState, Pair> = { off: ["desligada", "off"], error: ["erro", "error"], ok: ["ok", "ok"], pending: ["aguardando", "pending"] };

/** A feed's status: switched off, failing (an error since the last good read), fine, or never read yet. */
export function feedState(f: Pick<FeedRow, "enabled" | "last_ok" | "last_error" | "fails">): FeedState {
  if (!f.enabled) return "off";
  if (f.last_error && f.fails > 0) return "error";
  return f.last_ok ? "ok" : "pending";
}

/** The polling interval: "45 min", "3 h", "1 h 30". */
export function pollText(min: number): string {
  if (!(min > 0)) return "";
  if (min < 60) return `${min} min`;
  const h = Math.floor(min / 60), m = min % 60;
  return m ? `${h} h ${String(m).padStart(2, "0")}` : `${h} h`;
}

// ------------------------------------------------------------------ search words: query and highlight

/** Accent- and case-folded text. */
export const fold = (s: string | null | undefined): string => (s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

export interface ParsedQuery { all: string[]; phrases: string[]; none: string[] }

/** The worker's query grammar (regs_classify.parse_query): words must all match, "quoted phrases" match as written,
 *  -word and -"phrase" exclude. Folded and deduplicated. */
export function parseQuery(q: string): ParsedQuery {
  const out: ParsedQuery = { all: [], phrases: [], none: [] };
  const re = /(-?)"([^"]*)"?|(\S+)/g;
  for (const m of fold(q).matchAll(re)) {
    if (m[3] !== undefined) {
      const w = m[3].replace(/^"+|"+$/g, "");
      if (w.startsWith("-") && w.length > 1) out.none.push(w.slice(1));
      else if (w && w !== "-") out.all.push(w);
    } else {
      const p = (m[2] ?? "").replace(/\s+/g, " ").trim();
      if (p) (m[1] ? out.none : out.phrases).push(p);
    }
  }
  return { all: [...new Set(out.all)], phrases: [...new Set(out.phrases)], none: [...new Set(out.none)] };
}

/** Whether a text passes a parsed query (folded substrings, as the worker's LIKE). */
export function matches(text: string, p: ParsedQuery): boolean {
  const h = fold(text);
  return p.all.every((w) => h.includes(w)) && p.phrases.every((w) => h.includes(w)) && !p.none.some((w) => h.includes(w));
}

/** Where the search words and phrases occur in `text` ([start, end) of the original string, sorted, merged); accents
 *  and case are ignored. Needles shorter than 2 characters are not marked. */
export function hitRanges(text: string, q: string | ParsedQuery): [number, number][] {
  const p = typeof q === "string" ? parseQuery(q) : q;
  const needles = [...p.all, ...p.phrases].filter((w) => w.length >= 2);
  if (!text || !needles.length) return [];
  // the folded text and, for each folded unit, where its character starts and ends in the original
  let folded = "";
  const starts: number[] = [], ends: number[] = [];
  let i = 0;
  for (const ch of text) {
    const f = fold(ch);
    for (let k = 0; k < f.length; k++) { starts.push(i); ends.push(i + ch.length); }
    folded += f;
    i += ch.length;
  }
  const raw: [number, number][] = [];
  for (const w of needles) {
    for (let at = folded.indexOf(w); at >= 0; at = folded.indexOf(w, at + 1)) raw.push([starts[at], ends[at + w.length - 1]]);
  }
  raw.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const out: [number, number][] = [];
  for (const r of raw) {
    const last = out[out.length - 1];
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else out.push([r[0], r[1]]);
  }
  return out;
}

/** The text cut at the ranges: plain and marked pieces in order (the pieces join back to the text). */
export function segments(text: string, ranges: readonly [number, number][]): { text: string; hit: boolean }[] {
  const out: { text: string; hit: boolean }[] = [];
  let at = 0;
  for (const [s, e] of ranges) {
    if (s > at) out.push({ text: text.slice(at, s), hit: false });
    if (e > s) out.push({ text: text.slice(s, e), hit: true });
    at = Math.max(at, e);
  }
  if (at < text.length) out.push({ text: text.slice(at), hit: false });
  return out;
}

// ------------------------------------------------------------------ export

/** The rows of a list as the CSV / clipboard export writes them. */
export function itemExport(items: readonly RegItem[], meta: RegsMeta | null | undefined, lang: Lang): { header: string[]; rows: (string | number | null)[][] } {
  return {
    header: ["data", "regulador", "jurisdicao", "tipo", "estagio", "titulo", "referencia", "prazo_comentarios", "vigencia", "areas", "url"],
    rows: items.map((it) => [itemWhen(it), it.regulator, it.jurisdiction, labelOf(meta, "type", it.type, lang), it.stage ? labelOf(meta, "stage", it.stage, lang) : "",
      it.title, it.ref ?? "", it.comment_close ?? "", it.effective_on ?? "", it.areas.map((a) => labelOf(meta, "area", a, lang)).join("; "), it.url]),
  };
}
