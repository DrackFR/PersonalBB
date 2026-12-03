// Pure logic of CAL, the economic calendars (ecocal.ts): tails, date windows, regions and groups, the agenda and weekly
// grouping, row states (past / live / next / upcoming), relevance bars, period labels, values as the calendar prints
// them ("-$137.0b", "-7874m", "0.3%"), saved calendars, release alerts and the ICS export text. DOM-free and free of
// format.ts / state.ts (they read localStorage): the language and the time zone come in as arguments.
// Test: apps/desktop/tests/ecocal-core.test.ts.

export type Lang = "pt" | "en";
export type Pair = [pt: string, en: string];

/** One figure of a row (worker: globalcal value dicts). `text` is the worker's own display text. */
export interface Val { value: number | null; unit?: string | null; scale?: string | null; source?: string | null; text?: string | null; period?: string | null }

/** The fields of a /api/calendar event this module reads (docs/econ-eco.md §2). */
export interface CalEvent {
  id: string;
  at: string | null;
  date: string;
  time_known?: boolean;
  country: string;
  title: Pair;
  kind?: string;
  importance?: number;
  relevance?: number | null;
  relevance_src?: string | null;
  category?: string | null;
  period_label?: string | null;
  ref?: string | null;
  preliminary?: boolean;
  tentative?: boolean;
  speech?: boolean;
  digits?: number | null;
  survey?: Val | null;
  consensus?: Val | null;
  actual?: Val | null;
  prior?: Val | null;
  revised?: Val | null;
  xprior?: Val | null;
  xcheck?: Val | null;
  source?: string | null;
  event_key?: string | null;
  key?: string | null;
  series?: string | null;
  cmd?: string | null;
  url?: string | null;
  detail?: string | null;
}

// ------------------------------------------------------------------ dates

export const isoToday = (now = Date.now()) => new Date(now).toISOString().slice(0, 10);
export const addDays = (iso: string, n: number) => new Date(Date.parse(iso + "T12:00:00Z") + n * 86400000).toISOString().slice(0, 10);
/** Monday of the ISO week of a date. */
export const mondayOf = (iso: string) => addDays(iso, -((new Date(iso + "T12:00:00Z").getUTCDay() + 6) % 7));
export const daysBetween = (a: string, b: string) => Math.round((Date.parse(b + "T12:00:00Z") - Date.parse(a + "T12:00:00Z")) / 86400000);
const ISO = /^\d{4}-\d{2}-\d{2}$/;
const validIso = (s: string) => ISO.test(s) && !Number.isNaN(Date.parse(s + "T12:00:00Z")) && new Date(s + "T12:00:00Z").toISOString().slice(0, 10) === s;

/** The worker's limit on one request (econcal.h_calendar). */
export const MAX_SPAN_DAYS = 200;

/** Local calendar day and time of an instant in a time zone ("2026-05-05", "06:45"). */
export function localParts(at: string, tz: string): { ymd: string; hm: string; hms: string } {
  const d = new Date(at);
  let p: Intl.DateTimeFormatPart[];
  try {
    p = new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" }).formatToParts(d);
  } catch {
    p = new Intl.DateTimeFormat("en-CA", { timeZone: "UTC", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" }).formatToParts(d);
  }
  const g = (k: string) => p.find((x) => x.type === k)?.value ?? "00";
  return { ymd: `${g("year")}-${g("month")}-${g("day")}`, hm: `${g("hour")}:${g("minute")}`, hms: `${g("hour")}:${g("minute")}:${g("second")}` };
}

/** Day of an event in the time zone (events without a published time keep their date). */
export const eventDay = (e: Pick<CalEvent, "at" | "date">, tz: string) => (e.at ? localParts(e.at, tz).ymd : e.date);

/** "05/05" (en: month/day) or "05/05" (pt: day/month) of an ISO date. */
export const monthDay = (iso: string, lang: Lang) => (lang === "en" ? `${iso.slice(5, 7)}/${iso.slice(8, 10)}` : `${iso.slice(8, 10)}/${iso.slice(5, 7)}`);
/** "05/05/26" (en: MM/DD/YY) or "05/05/26" (pt: DD/MM/YY): the date fields. */
export const shortDate = (iso: string, lang: Lang) => `${monthDay(iso, lang)}/${iso.slice(2, 4)}`;

/** A typed date back to ISO: "2026-05-05", "05/05/26", "5/5/2026" (en month first, pt day first); null when invalid. */
export function parseDateInput(text: string, lang: Lang): string | null {
  const s = text.trim();
  if (ISO.test(s)) return validIso(s) ? s : null;
  const m = /^(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2}|\d{4}))?$/.exec(s);
  if (!m) return null;
  const [a, b] = [Number(m[1]), Number(m[2])];
  const [mo, d] = lang === "en" ? [a, b] : [b, a];
  const y = m[3] ? (m[3].length === 2 ? 2000 + Number(m[3]) : Number(m[3])) : new Date().getUTCFullYear();
  const iso = `${y}-${String(mo).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
  return validIso(iso) ? iso : null;
}

// ------------------------------------------------------------------ figures

const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTHS_PT = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"];
const MONTH_ANY: Record<string, number> = Object.fromEntries([
  ...MONTHS_EN.map((m, i) => [m.toLowerCase(), i] as const), ...MONTHS_PT.map((m, i) => [m.toLowerCase(), i] as const),
  ["sept", 8], ["fév", 1]]);
/** Currency symbols printed before the number (worker: globalcal._SYMBOLS). */
const SYMBOLS = new Set(["$", "€", "£", "¥", "₹", "R$", "₩", "₺", "C$", "A$", "NZ$", "HK$", "S$", "CHF"]);

/** Decimals a number really has (8.6 → 1, 9.32 → 2, 7 → 0), up to 6. */
export function decimals(x: number): number {
  const r = String(Math.round(x * 1e6) / 1e6);
  if (r.includes("e") || !r.includes(".")) return 0;
  return r.split(".")[1].replace(/0+$/, "").length;
}

/** A figure as the calendar prints it (the worker's globalcal.value_text rules): a currency symbol in front ("-$137.0b"),
 *  a 3-letter code after ("12.6b BRL"), the scale in lower case ("7.739m"), "%" units with "%", never more decimals than
 *  the figure has but one kept when the row uses decimals; `dec` is the decimal mark. Missing → "--". */
export function fmtVal(v: Val | null | undefined, digits: number | null | undefined, dec: "." | "," = "."): string {
  if (!v || v.value == null || !Number.isFinite(Number(v.value))) return "--";
  let x = Number(v.value);
  let unit = String(v.unit ?? "").trim();
  let scale = String(v.scale ?? "").toLowerCase();
  let dg = digits == null ? Math.min(decimals(x), 3) : Math.max(0, Math.min(6, Math.round(digits)));
  if (unit === "mil" || unit === "Δ mil" || unit === "mil anualiz.") { unit = ""; scale = "k"; }
  else if (unit === "pedidos") { x /= 1000; unit = ""; scale = "k"; dg = 0; }
  dg = Math.min(dg, Math.max(decimals(x), dg ? 1 : 0));
  let n = Math.abs(x) < 1e15 ? Math.abs(x).toFixed(dg) : Math.abs(x).toPrecision(3);
  const sign = x < 0 && Number(n) !== 0 ? "-" : "";
  if (dec === ",") n = n.replace(".", ",");
  if (unit.startsWith("%")) return `${sign}${n}%`;
  if (unit.startsWith("Δ")) unit = unit.slice(1).trim();
  if (SYMBOLS.has(unit)) return `${sign}${unit}${n}${scale}`;
  if (/^[A-Z]{3}$/.test(unit)) return `${sign}${n}${scale} ${unit}`;
  return `${sign}${n}${scale}${unit ? ` ${unit}` : ""}`;
}

const SCALE_POW: Record<string, number> = { "": 0, k: 3, m: 6, b: 9, t: 12 };
/** A figure in plain units (scale applied); null when missing. */
export function plain(v: Val | null | undefined): number | null {
  if (!v || v.value == null || !Number.isFinite(Number(v.value))) return null;
  const p = SCALE_POW[String(v.scale ?? "").toLowerCase()] ?? 0;
  return Number(v.value) * 10 ** p;
}

/** The survey a row shows: the worker's `survey`, else the legacy `consensus`. */
export const surveyOf = (e: CalEvent): Val | null => (e.survey?.value != null ? e.survey : e.consensus?.value != null ? e.consensus : null);

/** actual − survey in the row's units (scales reconciled), only when both exist and their units agree; else null. */
export function surpriseOf(e: CalEvent): number | null {
  const a = e.actual, s = surveyOf(e);
  if (!a || !s || a.value == null || s.value == null) return null;
  const ua = String(a.unit ?? "").replace(/^Δ\s*/, ""), us = String(s.unit ?? "").replace(/^Δ\s*/, "");
  if (ua && us && ua !== us) return null;
  const sa = String(a.scale ?? "").toLowerCase(), ss = String(s.scale ?? "").toLowerCase();
  const d = sa === ss ? Number(a.value) - Number(s.value) : ((plain(a) ?? 0) - (plain(s) ?? 0)) / 10 ** (SCALE_POW[sa] ?? 0);
  return Math.round(d * 1e9) / 1e9;
}

/** 1–4 relevance bars: the worker's proxy, else the 3-level importance + 1. */
export function relevanceOf(e: Pick<CalEvent, "relevance" | "importance">): number {
  const r = e.relevance ?? (e.importance != null ? e.importance + 1 : 1);
  return Math.max(1, Math.min(4, Math.round(r)));
}
/** The four bars, lit up to the relevance (ascending heights drawn by the UI). */
export const relBars = (n: number) => [1, 2, 3, 4].map((i) => i <= n);

/** "Apr", "Apr F", "Nov P", "Q3", "Nov 27", "2026", in the UI language. From the worker's period_label, else from `ref`
 *  ("Oct 2026", "10/2026", "3T2026", "Nov 27, 2026"); a preliminary release without a suffix gets " P", a title saying
 *  Final / Flash / Prel… gets F / P. Empty when unknown. */
export function periodLabel(e: Pick<CalEvent, "period_label" | "ref" | "preliminary" | "title">, lang: Lang): string {
  let s = String(e.period_label ?? "").trim();
  if (!s) s = fromRef(String(e.ref ?? "").trim());
  if (!s) return "";
  const en = String(e.title?.[1] ?? e.title?.[0] ?? "");
  if (!/\s[PFAST]$/.test(s) && /^[A-Z][a-z]{2}$|^Q\d$/.test(s)) {
    if (e.preliminary || /\b(prel\w*|flash|advance|adv)\b/i.test(en)) s += /^Q/.test(s) && /\badv/i.test(en) ? " A" : " P";
    else if (/\bfinal\b/i.test(en)) s += " F";
  }
  if (lang === "pt") s = s.replace(/^([A-Z][a-z]{2})\b/, (m) => { const i = MONTH_ANY[m.toLowerCase()]; return i == null ? m : MONTHS_PT[i]; })
    .replace(/^Q(\d)/, "$1T");
  return s;
}

function fromRef(ref: string): string {
  if (!ref) return "";
  let m = /^([A-Za-zçé]{3})[a-zçé]*\.?\s+(\d{1,2}),?\s+\d{4}$/.exec(ref);          // "Nov 27, 2026"
  if (m && MONTH_ANY[m[1].toLowerCase()] != null) return `${MONTHS_EN[MONTH_ANY[m[1].toLowerCase()]]} ${Number(m[2])}`;
  m = /^(\d{1,2})\s+([A-Za-zçé]{3})[a-zçé]*\.?\s+\d{4}$/.exec(ref);               // "4 Dec 2026"
  if (m && MONTH_ANY[m[2].toLowerCase()] != null) return `${MONTHS_EN[MONTH_ANY[m[2].toLowerCase()]]} ${Number(m[1])}`;
  m = /^([A-Za-zçé]{3})[a-zçé]*\.?\s+\d{4}$/.exec(ref);                          // "Oct 2026"
  if (m && MONTH_ANY[m[1].toLowerCase()] != null) return MONTHS_EN[MONTH_ANY[m[1].toLowerCase()]];
  m = /^R?(\d{1,2})\/\d{4}$/.exec(ref);                                           // "10/2026", "R8/2026"
  if (m && Number(m[1]) >= 1 && Number(m[1]) <= 12) return MONTHS_EN[Number(m[1]) - 1];
  m = /^(\d)\s*[TQ]\s*\d{4}$|^[TQ](\d)\s*\d{4}$/.exec(ref);                       // "3T2026", "Q3 2026"
  if (m) return `Q${m[1] ?? m[2]}`;
  m = /^(H[12]|S[12])\s*\d{4}$/.exec(ref);
  if (m) return m[1].replace("S", "H");
  if (/^\d{4}$/.test(ref)) return ref;
  return ref.length <= 8 ? ref : "";
}

/** Short source names for the narrow Source column ("IBGE + TradingView + FXStreet" → "IBGE+TV+FXS"). */
export function abbrevSource(src: string | null | undefined): string {
  if (!src) return "";
  const map: Record<string, string> = { TradingView: "TV", FXStreet: "FXS", ForexFactory: "FF", "Copom (BCB)": "BCB", "Comunicados Copom": "BCB",
                                        "FOMC (Fed)": "Fed", "FRED (agenda EUA)": "FRED", "Focus (BCB)": "Focus" };
  return src.split(/\s*\+\s*/).map((s) => map[s] ?? s.replace(/\s*\(.*\)$/, "")).join("+");
}

// ------------------------------------------------------------------ rows

export type RowState = "past" | "live" | "next" | "upcoming";
export const LIVE_MS = 60 * 60 * 1000;

/** Sorting key: the local day, then the minute of the day (untimed rows after the timed ones of their day). */
export function sortEvents<T extends CalEvent>(events: T[], tz: string): T[] {
  const key = (e: T) => {
    const p = e.at && e.time_known !== false ? localParts(e.at, tz) : null;
    return `${p ? p.ymd : e.date} ${p ? p.hm : "99:99"} ${e.at ?? ""}`;
  };
  return events.map((e) => [key(e), e] as const).sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0)).map((x) => x[1]);
}

/** Id of the next release still to come (first timed row at or after now). */
export function nextEventId(events: CalEvent[], now: number): string | null {
  let best: CalEvent | null = null;
  for (const e of events) {
    if (!e.at) continue;
    const t = Date.parse(e.at);
    if (t >= now && (!best || t < Date.parse(best.at!))) best = e;
  }
  return best?.id ?? null;
}

/** Past (released), live (released within the last hour), next (the first one to come) or upcoming. Untimed rows are
 *  past once their day is over in the time zone (`todayLocal`). */
export function rowState(e: CalEvent, now: number, nextId: string | null, todayLocal: string): RowState {
  if (e.id === nextId) return "next";
  if (!e.at) return e.date < todayLocal ? "past" : "upcoming";
  const t = Date.parse(e.at);
  if (t > now) return "upcoming";
  return now - t < LIVE_MS && e.kind !== "holiday" ? "live" : "past";
}

export interface Filter { q?: string; rel?: number; surveyOnly?: boolean; day?: string | null; cats?: string[]; codes?: string[] | null; lang: Lang; tz: string }

/** Rows that pass the screen's filters: search words, minimum relevance, survey present, one day, categories and countries. */
export function filterEvents<T extends CalEvent>(events: T[], f: Filter): T[] {
  const words = (f.q ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  const cats = f.cats?.length ? new Set(f.cats) : null;
  const codes = f.codes?.length ? new Set(f.codes) : null;
  return events.filter((e) => {
    if (f.rel && relevanceOf(e) < f.rel) return false;
    if (f.surveyOnly && !surveyOf(e)) return false;
    if (cats && !cats.has(e.category ?? "other")) return false;
    if (codes && !codes.has(e.country)) return false;
    if (f.day && eventDay(e, f.tz) !== f.day) return false;
    if (!words.length) return true;
    const hay = `${e.title[0]} ${e.title[1]} ${e.country} ${e.source ?? ""} ${e.category ?? ""}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  });
}

/** The days to ask the worker for a window of local days. The worker keeps market rows by their UTC day, so a release
 *  near midnight UTC belongs to the neighbour day locally: ask one day more on each side (inside MAX_SPAN_DAYS) and
 *  keep only the rows whose local day is in the window (`inWindow`). */
export function fetchRange(from: string, to: string): { from: string; to: string } {
  const a = addDays(from, -1), b = addDays(to, 1);
  if (daysBetween(a, b) <= MAX_SPAN_DAYS) return { from: a, to: b };
  return daysBetween(from, b) <= MAX_SPAN_DAYS ? { from, to: b } : { from, to };
}

/** True when the row's local day (untimed rows: their date) lies in [from, to]. */
export const inWindow = (e: Pick<CalEvent, "at" | "date">, from: string, to: string, tz: string) => {
  const d = eventDay(e, tz);
  return d >= from && d <= to;
};

/** The weekly view: one column per day of the window (Mon–Sun weeks), each with its rows in time order. */
export function weekColumns<T extends CalEvent>(events: T[], from: string, to: string, tz: string): { day: string; events: T[] }[] {
  const start = mondayOf(from);
  const n = Math.max(7, Math.ceil((daysBetween(start, to) + 1) / 7) * 7);
  const cols = Array.from({ length: n }, (_, i) => ({ day: addDays(start, i), events: [] as T[] }));
  const at = new Map(cols.map((c, i) => [c.day, i]));
  for (const e of sortEvents(events, tz)) {
    const i = at.get(eventDay(e, tz));
    if (i != null) cols[i].events.push(e);
  }
  return cols;
}

// ------------------------------------------------------------------ regions and groups

export interface RegionCountry { code: string; name: Pair; region?: string; currency?: string; feeds?: string[]; official?: string[] }
export interface RegionNode { id: string; name: Pair; kind: string; codes: string[]; children?: RegionNode[]; countries?: RegionCountry[]; note?: string | null }
export interface Regions { tree: RegionNode[]; groups: RegionNode[]; countries: Record<string, RegionCountry>; aliases: Record<string, string[]>; source?: string; note?: string }

/** The legacy euro tail: "CAL EU" always meant the euro area and its big members (worker: globalcal.countries_for). */
export const LEGACY_EU = ["EU", "DE", "FR", "IT", "ES", "NL"];
/** The euro-area aggregate alone (the EU row of the feeds); requested as EU and narrowed on screen. */
export const EZ = "EZ";

const FB: [code: string, pt: string, en: string, region: string, ccy: string][] = [
  ["US", "Estados Unidos", "United States", "AMER", "USD"], ["CA", "Canadá", "Canada", "AMER", "CAD"], ["MX", "México", "Mexico", "AMER", "MXN"],
  ["BR", "Brasil", "Brazil", "AMER", "BRL"], ["AR", "Argentina", "Argentina", "AMER", "ARS"], ["CL", "Chile", "Chile", "AMER", "CLP"],
  ["CO", "Colômbia", "Colombia", "AMER", "COP"],
  ["EU", "Zona do euro", "Euro Area", "EUROPE", "EUR"], ["DE", "Alemanha", "Germany", "EUROPE", "EUR"], ["FR", "França", "France", "EUROPE", "EUR"],
  ["IT", "Itália", "Italy", "EUROPE", "EUR"], ["ES", "Espanha", "Spain", "EUROPE", "EUR"], ["NL", "Países Baixos", "Netherlands", "EUROPE", "EUR"],
  ["GB", "Reino Unido", "United Kingdom", "EUROPE", "GBP"], ["CH", "Suíça", "Switzerland", "EUROPE", "CHF"], ["SE", "Suécia", "Sweden", "EUROPE", "SEK"],
  ["NO", "Noruega", "Norway", "EUROPE", "NOK"], ["AT", "Áustria", "Austria", "EUROPE", "EUR"], ["BE", "Bélgica", "Belgium", "EUROPE", "EUR"],
  ["CZ", "Tchéquia", "Czechia", "EUROPE", "CZK"], ["DK", "Dinamarca", "Denmark", "EUROPE", "DKK"], ["FI", "Finlândia", "Finland", "EUROPE", "EUR"],
  ["GR", "Grécia", "Greece", "EUROPE", "EUR"], ["HU", "Hungria", "Hungary", "EUROPE", "HUF"], ["IE", "Irlanda", "Ireland", "EUROPE", "EUR"],
  ["IS", "Islândia", "Iceland", "EUROPE", "ISK"], ["PL", "Polônia", "Poland", "EUROPE", "PLN"], ["PT", "Portugal", "Portugal", "EUROPE", "EUR"],
  ["RO", "Romênia", "Romania", "EUROPE", "RON"], ["RU", "Rússia", "Russia", "EUROPE", "RUB"], ["SK", "Eslováquia", "Slovakia", "EUROPE", "EUR"],
  ["TR", "Turquia", "Türkiye", "EUROPE", "TRY"],
  ["JP", "Japão", "Japan", "APAC", "JPY"], ["CN", "China", "China", "APAC", "CNY"], ["HK", "Hong Kong", "Hong Kong", "APAC", "HKD"],
  ["IN", "Índia", "India", "APAC", "INR"], ["KR", "Coreia do Sul", "South Korea", "APAC", "KRW"], ["SG", "Singapura", "Singapore", "APAC", "SGD"],
  ["AU", "Austrália", "Australia", "APAC", "AUD"], ["NZ", "Nova Zelândia", "New Zealand", "APAC", "NZD"], ["ID", "Indonésia", "Indonesia", "APAC", "IDR"],
  ["TH", "Tailândia", "Thailand", "APAC", "THB"], ["VN", "Vietnã", "Vietnam", "APAC", "VND"],
  ["ZA", "África do Sul", "South Africa", "MEA", "ZAR"], ["IL", "Israel", "Israel", "MEA", "ILS"], ["KW", "Kuwait", "Kuwait", "MEA", "KWD"],
  ["SA", "Arábia Saudita", "Saudi Arabia", "MEA", "SAR"], ["AE", "Emirados Árabes", "United Arab Emirates", "MEA", "AED"], ["EG", "Egito", "Egypt", "MEA", "EGP"],
];
const FB_REGIONS: [id: string, pt: string, en: string][] = [["AMER", "Américas", "Americas"], ["EUROPE", "Europa", "Europe"],
  ["APAC", "Ásia-Pacífico", "Asia-Pacific"], ["MEA", "Oriente Médio e África", "Middle East & Africa"]];
const FB_GROUPS: [id: string, pt: string, en: string, codes: string][] = [
  ["G7", "G7", "G7", "US JP DE GB FR IT CA"],
  ["G20", "G20", "G20", "AR AU BR CA CN FR DE IN ID IT JP KR MX RU SA ZA TR GB US EU"],
  ["EU27", "União Europeia", "European Union", "EU AT BE CZ DK FI FR DE GR HU IE IT NL PL PT RO SK ES SE"],
  ["EA", "Zona do euro", "Euro Area", "EU AT BE FI FR DE GR IE IT NL PT SK ES"],
  ["EM", "Emergentes", "Emerging Markets", "BR MX CL CO AR CN IN ID KR TH VN ZA TR PL HU CZ RO RU SA AE KW EG"],
  ["BRICS", "BRICS", "BRICS", "BR RU IN CN ZA EG AE ID"],
];

/** The region tree when /api/calendar/regions is not available (an older worker): the same countries and groups. */
export function fallbackRegions(): Regions {
  const countries: Record<string, RegionCountry> = Object.fromEntries(FB.map(([code, pt, en, region, currency]) => [code, { code, name: [pt, en] as Pair, region, currency }]));
  const children = FB_REGIONS.map(([id, pt, en]) => {
    const cs = FB.filter((c) => c[3] === id).map((c) => countries[c[0]]);
    return { id, name: [pt, en] as Pair, kind: "region", codes: cs.map((c) => c.code), countries: cs };
  });
  return {
    tree: [{ id: "WORLD", name: ["Mundo", "World"], kind: "world", codes: FB.map((c) => c[0]), children }],
    groups: FB_GROUPS.map(([id, pt, en, codes]) => ({ id, name: [pt, en] as Pair, kind: "group", codes: codes.split(" ") })),
    countries, aliases: { EU: LEGACY_EU, UK: ["GB"], GLOBAL: ["WORLD"] },
  };
}

/** Every node of the tree and the groups, by id (WORLD, AMER…, G7…). */
export function regionNodes(r: Regions): Map<string, RegionNode> {
  const out = new Map<string, RegionNode>();
  const walk = (n: RegionNode) => { out.set(n.id, n); n.children?.forEach(walk); };
  r.tree.forEach(walk);
  r.groups.forEach((g) => out.set(g.id, g));
  return out;
}

/** Ids a tail may carry: countries, regions, groups and the aliases. */
export function regionIds(r: Regions): Set<string> {
  return new Set([...Object.keys(r.countries), ...regionNodes(r).keys(), "EU", "UK", "GLOBAL", "WORLD", EZ]);
}

/** Country codes covered by a list of ids (null: the whole world, no narrowing). EU keeps its legacy meaning, EZ is the
 *  euro aggregate alone, UK is GB. */
export function expandRegion(ids: string[], r: Regions): string[] | null {
  if (!ids.length) return ["BR", "US"];
  const nodes = regionNodes(r);
  const out = new Set<string>();
  for (const raw of ids) {
    const id = raw.toUpperCase();
    if (id === "GLOBAL" || id === "WORLD") return null;
    if (id === EZ) out.add("EU");
    else if (id === "EU") LEGACY_EU.forEach((c) => out.add(c));
    else if (id === "UK") out.add("GB");
    else if (nodes.has(id)) nodes.get(id)!.codes.forEach((c) => out.add(c));
    else out.add(id);
  }
  return [...out];
}

/** The countries= parameter of /api/calendar for the ids (EZ asks for EU and is narrowed on screen). */
export function requestIds(ids: string[]): string[] {
  return [...new Set(ids.map((x) => (x === EZ ? "EU" : x)))];
}

export interface Suggestion { id: string; label: string; kind: "country" | "region" | "group"; codes: string[] }

/** Typeahead of the "Enter a region" field: countries by code or name (pt and en), regions and groups by id or name;
 *  exact code first, then name prefixes, then other matches. */
export function suggestRegions(q: string, r: Regions, lang: Lang, limit = 12): Suggestion[] {
  const s = q.trim().toLowerCase().replace(/^\+/, "");
  if (!s) return [];
  const fold = (x: string) => x.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const fs = fold(s);
  const cand: (Suggestion & { score: number })[] = [];
  const nm = (p: Pair) => (lang === "en" ? p[1] : p[0]);
  const score = (code: string, names: string[]) => {
    if (code.toLowerCase() === s) return 0;
    if (names.some((n) => fold(n).startsWith(fs))) return 1;
    if (names.some((n) => fold(n).split(/[\s-]+/).some((w) => w.startsWith(fs)))) return 2;
    if (code.toLowerCase().startsWith(s)) return 3;
    if (names.some((n) => fold(n).includes(fs))) return 4;
    return -1;
  };
  for (const n of regionNodes(r).values()) {
    const sc = score(n.id, [n.name[0], n.name[1]]);
    if (sc >= 0) cand.push({ id: n.id, label: nm(n.name), kind: n.kind === "group" ? "group" : "region", codes: n.codes, score: sc + 0.5 });
  }
  for (const c of Object.values(r.countries)) {
    const sc = score(c.code, [c.name[0], c.name[1]]);
    if (sc >= 0) cand.push({ id: c.code === "EU" ? EZ : c.code, label: `${nm(c.name)}`, kind: "country", codes: [c.code], score: sc });
  }
  if (s === "uk" && r.countries.GB) cand.push({ id: "GB", label: nm(r.countries.GB.name), kind: "country", codes: ["GB"], score: 0 });
  cand.sort((a, b) => a.score - b.score || a.label.localeCompare(b.label));
  const seen = new Set<string>();
  return cand.filter((c) => (seen.has(c.id) ? false : (seen.add(c.id), true))).slice(0, limit).map(({ score: _s, ...c }) => c);
}

/** What the region picker shows for the ids: a region, group or country name, "Brazil + US" for the default, else
 *  "(Custom)". */
export function regionLabel(ids: string[], r: Regions, lang: Lang): string {
  const nm = (p: Pair) => (lang === "en" ? p[1] : p[0]);
  if (!ids.length) return lang === "en" ? "Brazil + US" : "Brasil + EUA";
  if (ids.length === 1) {
    const id = ids[0];
    if (id === "GLOBAL" || id === "WORLD") return lang === "en" ? "World" : "Mundo";
    if (id === EZ) return lang === "en" ? "Euro Area (aggregate)" : "Zona do euro (agregado)";
    if (id === "EU") return lang === "en" ? "Euro Area (main)" : "Zona do euro (principais)";
    if (id === "UK") return nm(r.countries.GB?.name ?? ["Reino Unido", "United Kingdom"]);
    const n = regionNodes(r).get(id);
    if (n) return nm(n.name);
    if (r.countries[id]) return nm(r.countries[id].name);
  }
  return "(Custom)";
}

// ------------------------------------------------------------------ tails and calendars

export const CATEGORIES = ["cb", "auctions", "inflation", "labor", "activity", "consumption", "housing", "trade", "energy", "fiscal", "money", "holiday", "other"];
export const CATEGORY_NAMES: Record<string, Pair> = {
  cb: ["Bancos centrais", "Central banks"], auctions: ["Leilões de títulos públicos", "Government bond auctions"], inflation: ["Inflação", "Inflation"],
  labor: ["Mercado de trabalho", "Labor market"], activity: ["Atividade econômica", "Economic activity"], consumption: ["Consumo", "Consumption"],
  housing: ["Imobiliário", "Housing"], trade: ["Comércio exterior e fluxos", "Trade and capital flows"], energy: ["Energia", "Energy"],
  fiscal: ["Fiscal e política", "Fiscal and politics"], money: ["Moeda e crédito", "Money and credit"], holiday: ["Feriados", "Holidays"], other: ["Outros", "Other"],
};
/** Range tails of the old toolbar: tail, pt, en, days back from the Monday, length in days. */
export const RANGES: [tail: string, pt: string, en: string][] = [["SEMANA", "Semana", "Week"], ["2SEM", "2 semanas", "2 weeks"], ["MES", "Mês", "Month"],
  ["PASSADO", "Últimos 30 dias", "Last 30 days"]];
const IMP_TAILS: Record<string, number> = { ALTA: 4, MEDIA: 3, TODOS: 1, R1: 1, R2: 2, R3: 3, R4: 4 };
const RANGE_TAIL = /^(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})$/;
const ANCHOR_TAIL = /^@\d{4}-\d{2}-\d{2}$/;
/** Old country tails of CAL, still accepted when the region list is not known yet. */
const OLD_COUNTRIES = ["BR", "US", "EU", "UK", "JP", "CN", "CA", "AU", "MX", "DE", "FR", "IT", "ES", "NL", "GB", "CH", "SE", "NO", "IN", "KR", "HK",
                       "SG", "NZ", "ZA", "TR", "AR", "CL", "CO"];

export interface Parsed {
  /** Country / region / group ids ([] = the BR + US default; ["GLOBAL"] = the world). */
  ids: string[];
  official: boolean;
  rel: number | null;
  cats: string[];
  range: string | null;
  anchor: string | null;
  from: string | null;
  to: string | null;
  view: "agenda" | "weekly" | null;
}

/** Reads CAL's tails: places (country codes, regions, groups, GLOBAL), OFICIAL, the old importance (ALTA, MEDIA, TODOS)
 *  and R1–R4, category ids, the old ranges (SEMANA, 2SEM, MES, PASSADO), @YYYY-MM-DD, YYYY-MM-DD..YYYY-MM-DD and the
 *  view (AGENDA, WEEKLY / SEMANAL). Unknown words are ignored. */
export function parseTails(tails: string[], known: Set<string>): Parsed {
  const up = tails.map((x) => x.toUpperCase());
  const out: Parsed = { ids: [], official: false, rel: null, cats: [], range: null, anchor: null, from: null, to: null, view: null };
  for (const x of up) {
    const m = RANGE_TAIL.exec(x);
    if (m && validIso(m[1]) && validIso(m[2])) { [out.from, out.to] = m[1] <= m[2] ? [m[1], m[2]] : [m[2], m[1]]; continue; }
    if (ANCHOR_TAIL.test(x) && validIso(x.slice(1))) { out.anchor = x.slice(1); continue; }
    if (x === "OFICIAL" || x === "OFFICIAL") { out.official = true; continue; }
    if (IMP_TAILS[x] != null) { out.rel = IMP_TAILS[x]; continue; }
    if (RANGES.some((r) => r[0] === x)) { out.range = x; continue; }
    if (x === "AGENDA") { out.view = "agenda"; continue; }
    if (x === "WEEKLY" || x === "SEMANAL") { out.view = "weekly"; continue; }
    if (x === "MOVERS") { out.rel = 3; continue; }
    if (CATEGORIES.includes(x.toLowerCase()) && !known.has(x)) { if (!out.cats.includes(x.toLowerCase())) out.cats.push(x.toLowerCase()); continue; }
    if (x === "ALL" || x === "WORLD" || x === "GLOBAL") { if (!out.ids.includes("GLOBAL")) out.ids.push("GLOBAL"); continue; }
    if (known.has(x) || OLD_COUNTRIES.includes(x)) { if (!out.ids.includes(x)) out.ids.push(x); }
  }
  if (out.ids.includes("GLOBAL")) out.ids = ["GLOBAL"];
  // "CAL BR US" is the default pair; OFICIAL only applies to BR / US (the world view is the market calendars).
  if (out.ids.length === 2 && out.ids.includes("BR") && out.ids.includes("US")) out.ids = [];
  if (out.official && out.ids.some((x) => x !== "BR" && x !== "US")) out.official = false;
  return out;
}

/** The date window of the parsed tails: an explicit range, else the anchor's (or this) week or an old range. `step` is
 *  the pager's jump in days. */
export function windowOf(p: Parsed, today: string): { from: string; to: string; step: number } {
  if (p.from && p.to) {
    const to = daysBetween(p.from, p.to) > MAX_SPAN_DAYS ? addDays(p.from, MAX_SPAN_DAYS) : p.to;
    return { from: p.from, to, step: Math.max(1, daysBetween(p.from, to) + 1) };
  }
  const base = mondayOf(p.anchor ?? today);
  if (p.range === "2SEM") return { from: base, to: addDays(base, 13), step: 14 };
  if (p.range === "MES") return { from: base, to: addDays(base, 34), step: 35 };
  if (p.range === "PASSADO") return { from: addDays(base, -28), to: addDays(base, 6), step: 35 };
  return { from: base, to: addDays(base, 6), step: 7 };
}

/** A calendar definition: places, categories and minimum relevance (what a saved calendar keeps). */
export interface CalDef { ids: string[]; cats: string[]; rel: number }
export interface SavedCal extends CalDef { id: string; name: string }
export interface Preset extends CalDef { id: string; name: Pair; note?: string | null }

/** Canonical form of a definition, to compare calendars. */
export const defKey = (d: CalDef) => `${[...d.ids].map((x) => x.toUpperCase()).sort().join(",")}|${[...d.cats].sort().join(",")}|${Math.max(1, d.rel || 1)}`;

/** Tails of a definition, keeping the other tails (window, view, OFICIAL) of the current ones. */
export function defTails(d: CalDef, current: string[], known: Set<string>): string[] {
  const keep = current.filter((x) => {
    const u = x.toUpperCase();
    if (IMP_TAILS[u] != null || u === "MOVERS" || u === "ALL" || u === "WORLD" || u === "GLOBAL") return false;
    if (CATEGORIES.includes(u.toLowerCase()) && !known.has(u)) return false;
    if (known.has(u) || OLD_COUNTRIES.includes(u)) return false;
    return true;
  });
  return [...d.ids.map((x) => x.toUpperCase()), ...d.cats.map((c) => c.toUpperCase()), ...(d.rel > 1 ? [`R${d.rel}`] : []), ...keep];
}

/** Built-in calendars from /api/calendar/presets ({query: {countries, category, relevance}}), plus the BR + US default. */
export function presetsFrom(api: { presets?: { id: string; name: Pair; query?: Record<string, string>; note?: string | null }[] } | null): Preset[] {
  const out: Preset[] = [{ id: "default", name: ["Brasil + EUA (padrão)", "Brazil + US (default)"], ids: [], cats: [], rel: 1 }];
  const list = api?.presets?.length ? api.presets : [
    { id: "all", name: ["Todas as divulgações econômicas", "All Economic Releases"] as Pair, query: {} },
    { id: "cb", name: ["Bancos centrais", "Central Banks"] as Pair, query: { category: "cb" } },
    { id: "auctions", name: ["Leilões de títulos públicos", "Government Bond Auctions"] as Pair, query: { category: "auctions" } },
    { id: "market_moving", name: ["Market Moving (relevância ≥ 3)", "Market Moving (relevance ≥ 3)"] as Pair, query: { relevance: "3" } },
    { id: "BR", name: ["Brasil", "Brazil"] as Pair, query: { countries: "BR" } }, { id: "US", name: ["Estados Unidos", "United States"] as Pair, query: { countries: "US" } },
    { id: "EA", name: ["Zona do euro", "Euro Area"] as Pair, query: { countries: "EA" } }, { id: "G7", name: ["G7", "G7"] as Pair, query: { countries: "G7" } },
  ];
  for (const p of list) {
    const q = p.query ?? {};
    const ids = q.countries ? q.countries.split(",").map((x) => x.trim().toUpperCase()).filter(Boolean) : ["GLOBAL"];
    out.push({ id: p.id, name: p.name, note: p.note ?? null, ids, cats: q.category ? q.category.split(",").map((x) => x.trim()) : [], rel: Number(q.relevance) || 1 });
  }
  return out;
}

/** The calendar whose definition is the current one: a saved one first, then a built-in; null when none. */
export function matchCalendar(d: CalDef, saved: SavedCal[], presets: Preset[]): { saved?: SavedCal; preset?: Preset } | null {
  const k = defKey(d);
  const s = saved.find((x) => defKey(x) === k);
  if (s) return { saved: s };
  const p = presets.find((x) => defKey(x) === k);
  return p ? { preset: p } : null;
}

/** Saved calendars: add (a new id), rename and remove, as new arrays. */
export function addCalendar(list: SavedCal[], name: string, d: CalDef, now = Date.now()): SavedCal[] {
  const clean = name.trim().slice(0, 60);
  if (!clean) return list;
  const same = list.find((x) => x.name.toLowerCase() === clean.toLowerCase());
  const item: SavedCal = { id: same?.id ?? `c${now.toString(36)}`, name: clean, ids: [...d.ids], cats: [...d.cats], rel: d.rel || 1 };
  return same ? list.map((x) => (x.id === same.id ? item : x)) : [...list, item];
}
export const renameCalendar = (list: SavedCal[], id: string, name: string) =>
  (name.trim() ? list.map((x) => (x.id === id ? { ...x, name: name.trim().slice(0, 60) } : x)) : list);
export const removeCalendar = (list: SavedCal[], id: string) => list.filter((x) => x.id !== id);

// ------------------------------------------------------------------ alerts

/** An alert on one release (kept in localStorage by ecocal.ts). Times are UTC ISO; `before` in minutes. */
export interface EcoAlert {
  id: string;
  key?: string | null;
  country: string;
  title: Pair;
  period?: string;
  at: string | null;
  date: string;
  before: number | null;
  onActual: boolean;
  /** Notify on the actual only when |actual − survey| reaches this (the row's units); null = any actual. */
  threshold: number | null;
  digits?: number | null;
  survey?: Val | null;
  prior?: Val | null;
  created: string;
  firedBefore?: string | null;
  firedActual?: string | null;
  done?: "fired" | "below" | "expired" | null;
}

/** How long after the release time the actual is still awaited. */
export const ACTUAL_WAIT_MS = 6 * 3600 * 1000;

/** The pre-release reminder is due: inside [at − before, at + 5 min) and not shown yet. */
export function reminderDue(a: EcoAlert, now: number): boolean {
  if (a.before == null || !a.at || a.firedBefore) return false;
  const t = Date.parse(a.at);
  return now >= t - a.before * 60000 && now < t + 5 * 60000;
}
/** The reminder can no longer be shown (the app was closed through the release). */
export const reminderMissed = (a: EcoAlert, now: number) => a.before != null && !!a.at && !a.firedBefore && now >= Date.parse(a.at) + 5 * 60000;

/** The actual is awaited now: released, within the wait, not settled. */
export function actualPending(a: EcoAlert, now: number): boolean {
  if (!a.onActual || !a.at || a.firedActual || a.done) return false;
  const t = Date.parse(a.at);
  return now >= t && now - t <= ACTUAL_WAIT_MS;
}
export const actualExpired = (a: EcoAlert, now: number) => a.onActual && !!a.at && !a.firedActual && !a.done && now - Date.parse(a.at) > ACTUAL_WAIT_MS;

/** What to do with an awaited alert given the row as the calendar has it now: wait (no actual yet), fire, or settle
 *  silently (the surprise stayed under the threshold). */
export function judgeActual(a: EcoAlert, e: CalEvent | null | undefined): { action: "wait" | "fire" | "below"; surprise: number | null } {
  if (!e || e.actual?.value == null) return { action: "wait", surprise: null };
  const s = surpriseOf(e);
  if (a.threshold == null) return { action: "fire", surprise: s };
  if (s == null) return { action: "fire", surprise: null };  // no survey to compare: the actual is still news
  return { action: Math.abs(s) + 1e-12 >= a.threshold ? "fire" : "below", surprise: s };
}

/** Alert from a row. */
export function alertFor(e: CalEvent, o: { before: number | null; onActual: boolean; threshold: number | null; period?: string }, now = Date.now()): EcoAlert {
  return { id: e.id, key: e.event_key ?? null, country: e.country, title: [e.title[0], e.title[1]], period: o.period, at: e.at, date: e.date,
           before: o.before, onActual: o.onActual, threshold: o.threshold, digits: e.digits ?? null, survey: surveyOf(e), prior: e.prior ?? null,
           created: new Date(now).toISOString(), firedBefore: null, firedActual: null, done: null };
}

/** The row an alert watches in a fresh calendar answer: same id, else same indicator key at the same time. */
export function findAlertRow<T extends CalEvent>(a: EcoAlert, events: T[]): T | null {
  return events.find((e) => e.id === a.id)
    ?? events.find((e) => !!a.key && e.event_key === a.key && e.at === a.at)
    ?? events.find((e) => e.country === a.country && e.at === a.at && e.title[1] === a.title[1]) ?? null;
}

// ------------------------------------------------------------------ ICS

const icsEsc = (s: string) => s.replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,").replace(/\r?\n/g, "\\n");
const icsStamp = (iso: string) => iso.replace(/[-:]/g, "").replace(/\.\d+/, "").replace(/Z?$/, "Z");

/** Fold a content line at 75 octets (RFC 5545 §3.1), never inside a UTF-8 sequence. */
export function foldLine(line: string): string {
  const enc = new TextEncoder();
  const parts: string[] = [];
  let cur = "", bytes = 0;
  for (const ch of line) {
    const n = enc.encode(ch).length;
    if (bytes + n > (parts.length ? 74 : 75)) { parts.push(cur); cur = ""; bytes = 0; }
    cur += ch;
    bytes += n;
  }
  parts.push(cur);
  return parts.join("\r\n ");
}

/** An iCalendar file of the rows: one VEVENT each (15 minutes from the release time, or an all-day event when the
 *  time is not published), the period, survey, prior and source in the description. */
export function icsText(events: CalEvent[], o: { lang: Lang; now?: number; name?: string }): string {
  const stamp = icsStamp(new Date(o.now ?? Date.now()).toISOString());
  const L = o.lang === "en" ? 1 : 0;
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//PersonalBB//Economic Calendars//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
                 `X-WR-CALNAME:${icsEsc(o.name ?? (L ? "PersonalBB Economic Calendar" : "Calendário econômico PersonalBB"))}`];
  for (const e of events) {
    const per = periodLabel(e, o.lang);
    const summary = `${e.country} ${e.title[L]}${per ? ` (${per})` : ""}`;
    const s = surveyOf(e);
    const desc = [
      s ? `${L ? "Survey" : "Consenso"}: ${fmtVal(s, e.digits)}${s.source ? ` (${s.source})` : ""}` : null,
      e.actual?.value != null ? `${L ? "Actual" : "Atual"}: ${fmtVal(e.actual, e.digits)}` : null,
      e.prior?.value != null ? `${L ? "Prior" : "Anterior"}: ${fmtVal(e.prior, e.digits)}` : null,
      e.revised?.value != null ? `${L ? "Revised" : "Revisado"}: ${fmtVal(e.revised, e.digits)}` : null,
      `${L ? "Relevance" : "Relevância"}: ${relevanceOf(e)}/4`,
      `${L ? "Source" : "Fonte"}: ${e.source ?? "—"}`,
      L ? "Computed by PersonalBB" : "Calculado pelo PersonalBB",
    ].filter(Boolean).join("\n");
    lines.push("BEGIN:VEVENT", `UID:${icsEsc(e.id)}@personalbb`, `DTSTAMP:${stamp}`);
    if (e.at && e.time_known !== false) {
      const t = Date.parse(e.at);
      lines.push(`DTSTART:${icsStamp(new Date(t).toISOString())}`, `DTEND:${icsStamp(new Date(t + 15 * 60000).toISOString())}`);
    } else {
      lines.push(`DTSTART;VALUE=DATE:${e.date.replace(/-/g, "")}`, `DTEND;VALUE=DATE:${addDays(e.date, 1).replace(/-/g, "")}`);
    }
    lines.push(`SUMMARY:${icsEsc(summary)}`, `DESCRIPTION:${icsEsc(desc)}`, `CATEGORIES:${icsEsc((e.category ?? "other").toUpperCase())}`);
    if (e.url && /^https?:\/\//.test(e.url)) lines.push(`URL:${e.url}`);
    lines.push("TRANSP:TRANSPARENT", "END:VEVENT");
  }
  lines.push("END:VCALENDAR");
  return lines.map(foldLine).join("\r\n") + "\r\n";
}

// ------------------------------------------------------------------ time zones

/** The time-zone choices of Settings: id, pt, en, IANA zone (null: the terminal's own, settings.tz; "local": the
 *  computer's). */
export const TZ_CHOICES: [id: string, pt: string, en: string, zone: string | null][] = [
  ["terminal", "Fuso do terminal", "Terminal time zone", null], ["local", "Fuso do computador", "Computer time zone", "local"],
  ["ET", "Nova York (ET)", "New York (ET)", "America/New_York"], ["LON", "Londres", "London", "Europe/London"],
  ["TYO", "Tóquio", "Tokyo", "Asia/Tokyo"], ["BRT", "São Paulo (BRT)", "São Paulo (BRT)", "America/Sao_Paulo"]];

export function resolveTz(id: string | null | undefined, terminal: string): string {
  const c = TZ_CHOICES.find((x) => x[0] === id);
  if (!c || c[3] === null) return terminal;
  if (c[3] === "local") { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || terminal; } catch { return terminal; } }
  return c[3];
}

/** Short name of a zone now ("GMT-3", "EST"). */
export function tzShort(tz: string, at = new Date()): string {
  try {
    return new Intl.DateTimeFormat("en-US", { timeZone: tz, timeZoneName: "short" }).formatToParts(at).find((p) => p.type === "timeZoneName")?.value ?? tz;
  } catch { return tz; }
}
