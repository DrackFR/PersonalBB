// Pure logic of the news screens (TOP, FIRS, NSE, the story reader): the story shape of /api/top and /api/firs, saved
// searches, filters, the sections of TOP, the First Word text, the NSE query and its relevance feedback.
// No DOM here: tests/news.test.ts runs it in node.

export interface Story {
  key: string;
  source: string;
  publisher: string;
  /** Short outlet code of the Src column ("CNBC", "VE", "BCB"). */
  code: string;
  group: "press" | "official" | "data" | "policy" | "trade" | "wire" | "release" | "sport" | "opinion" | "research" | "newsletter" | "speech";
  kind: string;
  category?: string | null;
  title: string;
  url?: string | null;
  summary?: string | null;
  published_at?: string | null;
  collected_at?: string | null;
  latest?: string | null;
  topics: string[];
  /** TOP sections, the strongest first. */
  cats: string[];
  tickers: string[];
  others: { publisher: string; title: string; url?: string | null }[];
  outlets: number;
  alert?: boolean;
  regions: string[];
  lang?: string | null;
  macro?: boolean;
  authors?: string[];
  rank?: { score: number; parts: Record<string, number> };
  /** The feed gave a picture for it: GET /api/newsimg?key=<key> serves it (TOP's Spotlight). */
  image?: boolean;
  raw?: any;
}

/** Accent- and case-folded text. */
export const fold = (s: string | null | undefined): string => (s ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

// ------------------------------------------------------------------ dates

export type DateRange = "all" | "today" | "24h" | "7d" | "30d";
export const DATE_RANGES: [DateRange, string, string, number][] = [
  ["all", "Todas as datas", "All Dates", 1440], ["today", "Hoje", "Today", 48], ["24h", "Últimas 24 horas", "Last 24 hours", 24],
  ["7d", "Últimos 7 dias", "Last 7 days", 168], ["30d", "Últimos 30 dias", "Last 30 days", 720]];
/** Hours to ask the worker for ("all" is what the store keeps; a plain TOP opens with 72 h, see TOP). */
export const hoursOf = (r: DateRange): number => DATE_RANGES.find(([k]) => k === r)![3];

export const dayIn = (d: Date, tz: string): string => new Intl.DateTimeFormat("en-CA", { timeZone: tz }).format(d);
export const whenOf = (s: { published_at?: string | null; latest?: string | null; collected_at?: string | null }): string => s.published_at ?? s.latest ?? s.collected_at ?? "";

export type ClockLang = "pt" | "en";
let clockLangOf: () => ClockLang = () => "pt";
/** Where clock() reads the screen language when it is not passed (newskit.ts points it at the settings). */
export function useClockLang(f: () => ClockLang): void { clockLangOf = f; }

/** "16:05" today, otherwise the day: "27/10" in Portuguese, "10/27" in English; a bare date (CVM filings) is the day too.
 *  Empty when unknown. The hour is 24 h in both languages. */
export function clock(iso: string | null | undefined, tz: string, now = new Date(), lang: ClockLang = clockLangOf()): string {
  if (!iso) return "";
  const bare = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (bare) return lang === "en" ? `${bare[2]}/${bare[3]}` : `${bare[3]}/${bare[2]}`;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  if (dayIn(d, tz) === dayIn(now, tz)) return new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(d);
  return new Intl.DateTimeFormat(lang === "en" ? "en-US" : "pt-BR", { timeZone: tz, day: "2-digit", month: "2-digit" }).format(d);
}

/** Within the chosen dates ("today" = the same calendar day in the display time zone). An undated story is kept only by "all". */
export function inRange(iso: string, r: DateRange, tz: string, now = new Date()): boolean {
  if (r === "all") return true;
  const bare = /^\d{4}-\d{2}-\d{2}$/.test(iso);
  if (r === "today") return bare ? iso === dayIn(now, tz) : !!iso && dayIn(new Date(iso), tz) === dayIn(now, tz);
  const ts = Date.parse(iso);
  return !Number.isNaN(ts) && now.getTime() - ts <= hoursOf(r) * 3600e3;
}

// ------------------------------------------------------------------ filters

export interface Filter {
  /** Pills and the text being typed: each must match ("a|b" = either, "-x" = without). */
  terms: string[];
  /** Publishers hidden on this screen. */
  hidden: readonly string[];
  /** Only these publishers (a saved search); empty = all. */
  only?: readonly string[];
  dates: DateRange;
  langs?: "all" | "en" | "pt" | "other";
  ticker?: string;
  region?: string;
}
export const NO_FILTER: Filter = { terms: [], hidden: [], dates: "all" };

export function termMatch(hay: string, term: string): boolean {
  const t = fold(term).trim();
  if (!t) return true;
  if (t.startsWith("-") && t.length > 1) return !hay.includes(t.slice(1).trim());
  return t.split("|").map((x) => x.trim()).filter(Boolean).some((x) => hay.includes(x));
}

/** PETR4 matches only PETR4; AAPL and AAPL.US are the same; BTC matches BTC-USD.CRYPTO. */
export function tickerMatch(tickers: readonly string[], want: string): boolean {
  const norm = (x: string) => x.toUpperCase().replace(/-USD\.CRYPTO$|\.CRYPTO$|\.US$|\.IDX$/, "");
  const w = norm(want);
  return tickers.some((x) => norm(x) === w);
}

export function storyLang(s: Pick<Story, "lang">, verdictLang?: string | null): "en" | "pt" | "other" {
  const l = (verdictLang || s.lang || "").slice(0, 2);
  return l === "en" ? "en" : l === "pt" ? "pt" : "other";
}

export function keep(s: Story, f: Filter, tz: string, o: { tr?: string; lang?: string | null; now?: Date } = {}): boolean {
  if (f.hidden.includes(s.publisher)) return false;
  if (f.only?.length && !f.only.includes(s.publisher)) return false;
  if (!inRange(whenOf(s), f.dates, tz, o.now)) return false;
  if (f.langs && f.langs !== "all" && storyLang(s, o.lang) !== f.langs) return false;
  if (f.ticker && !tickerMatch(s.tickers, f.ticker)) return false;
  if (f.region && f.region !== "ALL" && !s.regions.includes(f.region)) return false;
  if (!f.terms.length) return true;
  const hay = fold(`${s.title} ${s.summary ?? ""} ${o.tr ?? ""} ${s.publisher} ${s.tickers.join(" ")} ${(s.authors ?? []).join(" ")}`);
  return f.terms.every((x) => termMatch(hay, x));
}

// ------------------------------------------------------------------ saved searches (shared by TOP, FIRS and NSE)

export const SEARCHES_KEY = "pbb.news.searches";
export interface NewsSearch {
  id: string;
  name: string;
  terms: string[];
  /** Only these publishers; empty = all. */
  sources: string[];
  dates: DateRange;
  ticker?: string;
  at: string;
}

export function searchName(s: Pick<NewsSearch, "terms" | "sources" | "ticker" | "dates">): string {
  return [...s.terms, s.ticker ?? "", ...s.sources.slice(0, 2)].filter(Boolean).join(" + ").slice(0, 60);
}
export const sameSearch = (a: NewsSearch, b: Pick<NewsSearch, "terms" | "sources" | "ticker" | "dates">) =>
  JSON.stringify([a.terms.map(fold).sort(), [...a.sources].sort(), a.ticker ?? "", a.dates]) === JSON.stringify([b.terms.map(fold).sort(), [...b.sources].sort(), b.ticker ?? "", b.dates]);
/** Add or replace (same id) a search; the name is made unique. */
export function putSearch(list: NewsSearch[], s: NewsSearch): NewsSearch[] {
  const rest = list.filter((x) => x.id !== s.id);
  const base = s.name.trim() || searchName(s) || "…";
  let name = base;
  for (let i = 2; rest.some((x) => fold(x.name) === fold(name)); i++) name = `${base} (${i})`;
  const at = list.findIndex((x) => x.id === s.id);
  const rec = { ...s, name };
  return at < 0 ? [...rest, rec].slice(0, 100) : [...list.slice(0, at), rec, ...list.slice(at + 1)];
}
export const dropSearch = (list: NewsSearch[], id: string): NewsSearch[] => list.filter((x) => x.id !== id);
/** The tails that run a saved search in TOP / FIRS / NSE by name are not used: searches are applied in place. */
export function newSearchId(now = Date.now()): string {
  return `s${now.toString(36)}${Math.floor(Math.random() * 1296).toString(36)}`;
}

// ------------------------------------------------------------------ TOP

export interface TopOpts {
  /** AI relevance of a story when rating is on and it was rated, else 0. */
  score?: (s: Story) => number;
  top?: number;
  featured?: number;
  per?: number;
}
const when = (s: Story) => Date.parse(s.latest ?? whenOf(s)) || 0;

/** Order of the ranked list: the AI's score (when rated), then the worker's coverage rank, then the newest. */
export function byRank(list: Story[], score: (s: Story) => number = () => 0): Story[] {
  return [...list].sort((a, b) => score(b) - score(a) || (b.rank?.score ?? 0) - (a.rank?.score ?? 0) || when(b) - when(a));
}
export const byTime = (list: Story[]): Story[] => [...list].sort((a, b) => when(b) - when(a));

/** At most `max` of one publisher, in order; what is left out is appended in order. */
export function diversify<T extends { publisher: string }>(list: T[], max: number): T[] {
  const seen = new Map<string, number>(), out: T[] = [], rest: T[] = [];
  for (const x of list) {
    const n = seen.get(x.publisher) ?? 0;
    if (n < max) { seen.set(x.publisher, n + 1); out.push(x); } else rest.push(x);
  }
  return [...out, ...rest];
}

/** The page of TOP: Top Stories (highest ranked, at most 2 of one outlet), Featured (the next ones by rank, newest first) and
 *  one list per section with the stories left, each in its strongest section only. A sports item never leaves Sports. */
export function sections(all: Story[], cats: readonly string[], o: TopOpts = {}) {
  const news = all.filter((s) => s.group !== "sport" && s.group !== "release");
  const ranked = byRank(news, o.score);
  const nTop = o.top ?? 4, nFeat = o.featured ?? 30;
  const top = diversify(ranked, 2).slice(0, nTop);
  const used = new Set(top.map((s) => s.key));
  const featured = byTime(diversify(ranked.filter((s) => !used.has(s.key)), 4).slice(0, nFeat));
  for (const s of featured) used.add(s.key);
  const by: Record<string, Story[]> = {};
  for (const c of cats) by[c] = byTime(all.filter((s) => s.cats[0] === c && !used.has(s.key)));
  return { top, featured, by, used };
}

/** Every story of a section (its first two categories), newest first: the "More »" list. */
export const sectionList = (all: Story[], cat: string): Story[] => byTime(all.filter((s) => s.cats.slice(0, 2).includes(cat)));

/** The First Word column: alerts, official releases and data, wires and press, newest first, without what the page already shows. */
export const wireOf = (all: Story[], shown: ReadonlySet<string>, n: number): Story[] =>
  byTime(all.filter((s) => !shown.has(s.key) && (s.alert || ["official", "data", "wire", "press"].includes(s.group)))).slice(0, n);

export const pageCount = (n: number, size: number, max = 3): number => Math.max(1, Math.min(max, Math.ceil(n / size)));

/** The tail of a headline after its last ": " when it is one to three short words ("Markets Wrap", "Live updates"); null otherwise. */
export function tailOf(title: string): string | null {
  const i = title.lastIndexOf(": ");
  if (i < 8) return null;
  const tail = title.slice(i + 2).trim().replace(/[.…]+$/, "");
  const words = tail.split(/\s+/).filter(Boolean);
  if (!words.length || words.length > 3 || tail.length > 32 || /\d{3,}|[?!"“”]/.test(tail)) return null;
  return tail;
}

/** Series of the window: headline tails (tailOf) that two or more distinct headlines share, folded. A tail a single
 *  outlet's one story carries ("…: Intelligence" once) is not a series. */
export function seriesTails(list: readonly { title: string }[], min = 2): Set<string> {
  const n = new Map<string, Set<string>>();
  for (const s of list) {
    const tail = tailOf(s.title);
    if (!tail) continue;
    const k = fold(tail);
    if (!n.has(k)) n.set(k, new Set());
    n.get(k)!.add(fold(s.title));
  }
  return new Set([...n].filter(([, titles]) => titles.size >= min).map(([k]) => k));
}

/** [head, tail] of a headline whose tail is a series of the window (the head keeps its ": "); null when it has none. */
export function splitTail(title: string, tails: ReadonlySet<string>): [string, string] | null {
  const tail = tailOf(title);
  if (!tail || !tails.has(fold(tail))) return null;
  const i = title.lastIndexOf(": ");
  return [title.slice(0, i + 2), title.slice(i + 2)];
}

/** The row cursor of a list of n rows: where `key` moves the selection from i (-1 = none yet). `page` rows per page.
 *  null for a key the cursor does not use or an empty list. */
export function moveSel(n: number, i: number, key: string, page = 10): number | null {
  if (n <= 0) return null;
  const at = (x: number) => Math.max(0, Math.min(n - 1, x));
  switch (key) {
    case "ArrowDown": return i < 0 ? 0 : at(i + 1);
    case "ArrowUp": return i < 0 ? 0 : at(i - 1);
    case "PageDown": return at((i < 0 ? 0 : i) + Math.max(1, page));
    case "PageUp": return at((i < 0 ? 0 : i) - Math.max(1, page));
    case "Home": return 0;
    case "End": return n - 1;
    default: return null;
  }
}

/** Stories in `next` that the page on screen did not have. */
export function freshKeys(prev: readonly { key: string }[], next: readonly { key: string }[]): number {
  const have = new Set(prev.map((x) => x.key));
  return next.filter((x) => !have.has(x.key)).length;
}

/** "why is it here": the parts of the coverage rank, for the tooltip. */
export function rankText(s: Story, en: boolean): string {
  const p = s.rank?.parts;
  if (!p) return "";
  const L: Record<string, [string, string]> = { outlets: ["veículos", "outlets"], alert: ["alerta oficial", "official alert"], source: ["fonte", "source"], topics: ["temas", "topics"],
    lead: ["lead", "lead"], tickers: ["tickers", "tickers"], scope: ["fora de mercado", "off-market"], recency: ["recência", "recency"] };
  const parts = Object.entries(p).filter(([, v]) => v).map(([k, v]) => `${L[k]?.[en ? 1 : 0] ?? k} ${v > 0 ? "+" : ""}${v.toFixed(1)}`);
  return `${en ? "Ranked by coverage" : "Ordenado pela cobertura"} (${s.rank!.score.toFixed(1)}): ${parts.join(" · ")}`;
}

// ------------------------------------------------------------------ First Word

/** The lead as First Word bullets: full sentences, at most three; what is left is the body. A lead the feed cut ("…") keeps its
 *  broken last sentence in the body, never as a bullet. Nothing is invented: no lead, no text. */
/** Titles and short forms that end with a period but do not end a sentence ("Sen. Richard…", "U.S. stocks", "(D-Conn.)"). */
const ABBREV = new Set(["mr", "mrs", "ms", "dr", "sr", "sra", "jr", "st", "sen", "rep", "gov", "gen", "col", "lt", "sgt", "pres", "prof", "rev",
  "inc", "corp", "co", "ltd", "plc", "cia", "no", "nº", "vs", "jan", "feb", "fev", "apr", "abr", "aug", "sep", "sept", "oct",
  "nov", "dec", "dez", "fig", "approx", "est", "dept", "univ", "av", "dra", "eng", "exmo"]);
/** True when a piece ends with an abbreviation, an initial or a dotted acronym rather than a sentence. */
export function endsWithAbbrev(piece: string): boolean {
  const m = /([A-Za-zÀ-ÿº.\-]+)\.\)?$/.exec(piece);
  if (!m) return false;
  const w = m[1].replace(/^.*-/, "");  // "(D-Conn." → "Conn"
  if (/^[A-Za-z]$/.test(w)) return true;  // an initial: "John F. Kennedy"
  if (/^(?:[A-Za-z]\.){1,3}[A-Za-z]$/.test(w)) return true;  // "U.S", "U.K", "S.A"
  if (/^[A-Z][a-z]{1,3}$/.test(w) && piece.trimEnd().endsWith(".)")) return true;  // "(D-Conn.)"
  return ABBREV.has(w.toLowerCase());
}
/** Glue back the pieces a sentence split cut after an abbreviation. */
export function joinAbbrev(pieces: string[]): string[] {
  const out: string[] = [];
  for (const p of pieces) {
    if (out.length && endsWithAbbrev(out[out.length - 1])) out[out.length - 1] += ` ${p}`;
    else out.push(p);
  }
  return out;
}

export function leadParts(summary: string | null | undefined): { bullets: string[]; body: string; cut: boolean } {
  const clean = (summary ?? "").replace(/\s+/g, " ").trim();
  if (!clean) return { bullets: [], body: "", cut: false };
  const cut = /(…|\.\.\.)$/.test(clean);
  const sents = joinAbbrev(clean.split(/(?<=[.!?])\s+(?=[A-ZÀ-Ý0-9“"'(])/).filter(Boolean));
  if (sents.length < 2) return { bullets: [], body: clean, cut };
  const whole = cut ? sents.slice(0, -1) : sents;
  const tail = cut ? [sents[sents.length - 1]] : [];
  if (whole.length < 2) return { bullets: [], body: clean, cut };
  return { bullets: whole.slice(0, 3), body: [...whole.slice(3), ...tail].join(" "), cut };
}

export interface Flag { key: string; title: string; url?: string | null; publisher: string; at: string; flagged: string; story?: Story }
export const toggleFlag = (list: Flag[], s: Story, now: string): Flag[] =>
  list.some((f) => f.key === s.key) ? list.filter((f) => f.key !== s.key)
    : [{ key: s.key, title: s.title, url: s.url, publisher: s.publisher, at: whenOf(s), flagged: now, story: { ...s, raw: undefined } }, ...list].slice(0, 300);

/** Terms of /api/... for a mail draft. */
export function mailto(s: { title: string; url?: string | null; summary?: string | null; publisher: string }): string {
  const body = [s.title, s.summary ?? "", s.url ?? "", s.publisher].filter(Boolean).join("\n\n");
  return `mailto:?subject=${encodeURIComponent(s.title.slice(0, 150))}&body=${encodeURIComponent(body.slice(0, 1800))}`;
}

// ------------------------------------------------------------------ NSE

/** The search syntax the worker understands (nse.parse_query): words, "exact phrase", -excluded. */
export function nseQuery(a: { all?: string; phrase?: string; exclude?: string }): string {
  const words = (a.all ?? "").replace(/["“”]/g, " ").split(/\s+/).filter(Boolean);
  const phrase = (a.phrase ?? "").replace(/["“”]/g, " ").trim();
  const minus = (a.exclude ?? "").replace(/["“”]/g, " ").split(/[\s,]+/).filter(Boolean).map((x) => `-${x.replace(/^-+/, "")}`);
  return [...words, ...(phrase ? [`"${phrase}"`] : []), ...minus].join(" ");
}

/** The pills of a query: each word, quoted phrase or exclusion. */
export function queryTokens(q: string): string[] {
  return [...q.matchAll(/-?"[^"]*"|\S+/g)].map((m) => m[0]);
}

export interface NseOpts { sources: string[]; ticker: string; since: string; until: string; outlets: string[]; time: boolean }
/** Tails of NSE: F:NEWS,CVM · TK:PETR4 · D:2026-11-01 · U:2026-11-25 · O:FINANCIAL_TIMES · ORD:DATA; the rest are the terms. */
export function parseNse(tails: readonly string[]): { terms: string; opts: NseOpts } {
  const o: NseOpts = { sources: [], ticker: "", since: "", until: "", outlets: [], time: false };
  const words: string[] = [];
  for (const x of tails) {
    if (x.startsWith("F:")) o.sources = x.slice(2).toLowerCase().split(",").filter((s) => NSE_IDS.includes(s));
    else if (x.startsWith("TK:")) o.ticker = x.slice(3);
    else if (/^D:\d{4}-\d{2}-\d{2}$/.test(x)) o.since = x.slice(2);
    else if (/^U:\d{4}-\d{2}-\d{2}$/.test(x)) o.until = x.slice(2);
    else if (x.startsWith("O:") && x.length > 2) o.outlets.push(x.slice(2).replace(/_/g, " "));
    else if (x === "ORD:DATA") o.time = true;
    else words.push(x);
  }
  return { terms: words.join(" "), opts: o };
}
export const NSE_IDS = ["news", "bi", "cvm", "sec", "doc"];
export function nseTails(terms: string, o: NseOpts): string[] {
  return [...queryTokens(terms).flatMap((x) => x.split(/\s+/)), ...(o.sources.length ? [`F:${o.sources.join(",").toUpperCase()}`] : []), ...(o.ticker ? [`TK:${o.ticker.toUpperCase()}`] : []),
    ...(o.since ? [`D:${o.since}`] : []), ...(o.until ? [`U:${o.until}`] : []), ...o.outlets.map((x) => `O:${x.replace(/\s+/g, "_").toUpperCase()}`), ...(o.time ? ["ORD:DATA"] : [])];
}

/** Relevance marks of the user for one query: key → 1 (like) / −1 (dislike). */
export type Feedback = Record<string, Record<string, 1 | -1>>;
export const fbKey = (q: string) => fold(q).replace(/\s+/g, " ").trim();
export function setFeedback(fb: Feedback, q: string, key: string, v: 1 | -1 | 0, max = 60): Feedback {
  const k = fbKey(q);
  const cur = { ...(fb[k] ?? {}) };
  if (v) cur[key] = v;
  else delete cur[key];
  const rest = Object.entries(fb).filter(([x]) => x !== k);
  return Object.fromEntries([...(Object.keys(cur).length ? [[k, cur] as [string, Record<string, 1 | -1>]] : []), ...rest].slice(0, max));
}
/** Liked hits first, disliked ones out of the ranked section. */
export function applyFeedback<T extends { key: string }>(ranked: T[], marks: Record<string, 1 | -1> | undefined): T[] {
  if (!marks) return ranked;
  const on = ranked.filter((r) => marks[r.key] !== -1);
  return [...on.filter((r) => marks[r.key] === 1), ...on.filter((r) => marks[r.key] !== 1)];
}

/** Top Ranked (n by rank) and Time Ordered (the rest by date), without repeating a hit. */
export function nseSections<T extends { key: string }>(ranked: T[], timed: T[], n: number, marks?: Record<string, 1 | -1>): { top: T[]; rest: T[] } {
  const top = applyFeedback(ranked, marks).slice(0, n);
  const used = new Set(top.map((r) => r.key));
  const seen = new Set<string>();
  const rest = timed.filter((r) => !used.has(r.key) && !seen.has(r.key) && (seen.add(r.key), true));
  return { top, rest };
}

/** "YYYY-MM-DD" `days` before today in the display time zone. */
export function daysAgo(days: number, tz: string, now = new Date()): string {
  return dayIn(new Date(now.getTime() - days * 864e5), tz);
}
