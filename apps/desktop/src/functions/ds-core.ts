// DS logic without the DOM (tests/docs.test.ts): the search state and its request, the security at the start of a typed
// line, marked text, trend buckets, saved searches and what is new in them, export rows.

export interface DsState {
  q: string;
  secs: string[];
  range: "24m" | "12m" | "90d" | "30d" | "all" | "custom";
  since: string;
  until: string;
  doctype: string;
  forms: string[];
  cats: string[];
  sics: string[];
  sectors: string[];
  sources: string[];
  topic: string;
  lang: string;
  loc: string;
  cik: string;
  company: string;
  /** Client filters: read from the documents' text or from the annotations kept here. */
  ann: "" | "any" | "hl" | "note" | "clip" | "bookmark";
  pages: "" | "s" | "m" | "l";
  remark: "" | "prepared" | "answer" | "question";
  callType: string;
  sort: "rank" | "date" | "mentions";
}

export const emptyState = (): DsState => ({
  q: "", secs: [], range: "24m", since: "", until: "", doctype: "", forms: [], cats: [], sics: [], sectors: [], sources: [], topic: "", lang: "",
  loc: "", cik: "", company: "", ann: "", pages: "", remark: "", callType: "", sort: "rank",
});

const DAYS: Partial<Record<DsState["range"], number>> = { "24m": 731, "12m": 366, "90d": 90, "30d": 30 };

/** First and last day of the search window ("" = no limit). */
export function windowOf(s: DsState, today: string): { since: string; until: string } {
  if (s.range === "custom") return { since: s.since, until: s.until };
  const n = DAYS[s.range];
  if (!n) return { since: "", until: "" };
  const d = new Date(`${today}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() - n);
  return { since: d.toISOString().slice(0, 10), until: "" };
}

/** Query string fields of a search, without the empty ones. */
export function requestOf(s: DsState, today: string, extra: Record<string, string | number | undefined> = {}): Record<string, string | number> {
  const w = windowOf(s, today);
  const out: Record<string, string | number> = {};
  const put = (k: string, v: string | number | undefined) => { if (v !== undefined && v !== "" && v !== 0) out[k] = v; };
  put("q", s.q.trim());
  put("sec", s.secs.join(","));
  put("since", w.since);
  put("until", w.until);
  put("doctype", s.doctype);
  put("forms", s.forms.join(","));
  put("cats", s.cats.join(","));
  put("sics", s.sics.join(","));
  put("sector", s.sectors.join("|"));
  put("source", s.sources.join("|"));
  put("topic", s.topic);
  put("lang", s.lang);
  put("loc", s.loc);
  put("ciks", s.cik);
  put("company", s.company);
  if (s.sort === "date") put("sort", "date");
  for (const [k, v] of Object.entries(extra)) put(k, v);
  return out;
}

export const hasFilters = (s: DsState): boolean =>
  !!(s.doctype || s.forms.length || s.cats.length || s.sics.length || s.sectors.length || s.sources.length || s.topic || s.lang || s.loc || s.cik
    || s.company || s.ann || s.pages || s.remark || s.callType || s.secs.length || s.range !== "24m");

/** A typed line is [security…] words: "NVDA US DS guidance" reaches DS as tails NVDA.US guidance (command.ts folds the
 *  market). Only an unmistakable security is taken (a market suffix or a B3 code); a word stays a word. */
export function splitTails(tails: string[]): { secs: string[]; words: string[] } {
  const secs: string[] = [];
  let i = 0;
  while (i < tails.length && (/^[A-Z][A-Z.-]{0,6}\.US$/i.test(tails[i]) || /^[A-Z]{4}\d{1,2}[A-Z]?$/i.test(tails[i]))) secs.push(tails[i++].toUpperCase());
  return { secs, words: tails.slice(i) };
}

export interface Seg { t: string; on: boolean }
/** "a \x02b\x03 c" → segments. */
export function segments(marked: string): Seg[] {
  const out: Seg[] = [];
  let on = false;
  for (const part of (marked ?? "").split(/([\u0002\u0003])/)) {
    if (part === "\u0002") on = true;
    else if (part === "\u0003") on = false;
    else if (part) out.push({ t: part, on });
  }
  return out;
}
export const unmark = (s: string | null | undefined): string => (s ?? "").replace(/[\u0002\u0003]/g, "");

export interface DsItem {
  id: string;
  provider: string;
  source: string;
  type: string;
  form: string;
  file_type?: string;
  company: string;
  tickers: string[];
  title: string;
  date: string | null;
  lang: string;
  url: string | null;
  snippet?: string;
  personal?: boolean;
  alert?: boolean;
  check?: string;
  mentions?: number | null;
}

/** Heading of a result as the terminal writes it: "Nutanix Inc: Company Presentation 2023/12/11". */
export function headingOf(i: DsItem, typeName: string): string {
  const title = unmark(i.title).trim();
  if (i.provider === "sec") {
    const named = title && !/^(?:ex(?:hibit)?[- ]?\d|form\b)/i.test(title) ? titleCase(title) : "";
    const kind = i.type === "filing" || i.type === "current" ? i.form : typeName;
    return `${titleCase(i.company)}: ${kind}${named && named.toLowerCase() !== kind.toLowerCase() ? ` – ${named}` : ""}${i.date ? ` ${i.date.replace(/-/g, "/")}` : ""}`;
  }
  if (i.provider === "cvm") return `${titleCase(i.company)}: ${title || i.form}${i.date ? ` ${i.date.replace(/-/g, "/")}` : ""}`;
  return title || typeName;
}

/** Names the sources write in capitals ("NVIDIA CORP") read as names; mixed case is left alone. */
export function titleCase(s: string): string {
  const x = (s ?? "").trim();
  if (!x || x !== x.toUpperCase()) return x;
  const keep = new Set(["US", "USA", "SA", "S.A.", "S/A", "LLC", "LP", "PLC", "ETF", "AI", "IBM", "AG", "NV", "N.V.", "ASG", "ESG", "CPFL", "BRF", "JBS", "CSN", "WEG", "BB"]);
  return x.split(/\s+/).map((w) => (keep.has(w) || /\d/.test(w) ? w : w.toLowerCase().replace(/(^|[-/(.'’])(\p{L})/gu, (_, a: string, b: string) => a + b.toUpperCase()))).join(" ");
}

export interface TrendMonth { month: string; since: string; until: string; sec: number | null; cvm: number | null; news: number | null; capped?: boolean }

/** Axis labels of the trend: the quarter at its first month shown, the year under the first quarter of each year. */
export function trendTicks(months: TrendMonth[]): { i: number; q: string; year: string }[] {
  const out: { i: number; q: string; year: string }[] = [];
  let last = "";
  months.forEach((m, i) => {
    const [y, mo] = m.month.split("-").map(Number);
    if ((mo - 1) % 3) return;
    out.push({ i, q: `Q${(mo - 1) / 3 + 1}`, year: String(y) !== last ? String(y) : "" });
    last = String(y);
  });
  return out;
}

/** Stacked bar heights: EDGAR below, local (CVM + news) on top, both against the tallest month. */
export function trendBars(months: TrendMonth[], h: number): { sec: number; local: number; total: number }[] {
  const max = Math.max(1, ...months.map((m) => (m.sec ?? 0) + (m.cvm ?? 0) + (m.news ?? 0)));
  return months.map((m) => {
    const sec = m.sec ?? 0, local = (m.cvm ?? 0) + (m.news ?? 0);
    const px = (n: number) => (n ? Math.max(1, (n / max) * h) : 0);
    return { sec: px(sec), local: px(local), total: sec + local };
  });
}

export interface SavedSearch {
  id: string;
  name: string;
  state: DsState;
  at: string;
  /** Watched: DS counts what is new (ids not in `seen`). */
  watch: boolean;
  seen: string[];
  checked?: string;
  fresh: string[];
  salt?: number;
}

/** A check of a saved search: `first` = the baseline (nothing is "new" the first time). */
export function applyCheck(s: SavedSearch, ids: string[], now: string): SavedSearch {
  const known = new Set([...s.seen, ...s.fresh]);
  const fresh = s.checked ? [...new Set([...s.fresh, ...ids.filter((i) => !known.has(i))])] : [];
  const seen = s.checked ? s.seen : [...new Set([...s.seen, ...ids])];
  return { ...s, checked: now, fresh: fresh.slice(0, 500), seen: seen.slice(-2000) };
}
export const markRead = (s: SavedSearch): SavedSearch => ({ ...s, seen: [...new Set([...s.seen, ...s.fresh])].slice(-2000), fresh: [] });

/** The words of an alert rule: quoted phrases and the other words together, comma separated (SALT matches any). */
export function alertWords(q: string): string {
  const out: string[] = [];
  const rest = q.replace(/(-?)"([^"]*)"/g, (_, minus: string, p: string) => { if (!minus && p.trim()) out.push(p.trim()); return " "; });
  const words = rest.split(/\s+/).filter((w) => w && !w.startsWith("-") && !/^(AND|OR|NOT)$/i.test(w));
  if (words.length) out.push(words.join(" "));
  return out.filter((x) => x.length >= 2 && x.length <= 60).slice(0, 10).join(", ");
}

export const countLabel = (n: number, capped?: boolean): string => `${n.toLocaleString("en-US")}${capped ? "+" : ""}`;
