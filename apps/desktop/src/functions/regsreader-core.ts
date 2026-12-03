// Pure logic of the REGS story reader (regsreader.ts): the band's date stamp, deadline and effective-date text, zoom
// steps, find-in-page and saved-quote marks over the reader's text blocks, a selection as a quote, the subscription
// query (codes, clean-up, auto name, seeds from an item), the citation and reference text, the briefing as text, and
// the back stack of related items. No DOM, no registry, no settings: language and time zone are parameters
// (tests/regsreader.test.ts runs it in node).
import { findMatches, type Match, type Range } from "./docv-core";
import { dayOf } from "./regs-core";
import type { Brief, BriefAnswer, Pair, RegItem, RegsMeta, SubQuery, TextPolicy } from "./regs-types";

export type Lang = "pt" | "en";
const pick = (lang: Lang, pt: string, en: string) => (lang === "en" ? en : pt);
const label = (lang: Lang, p: Pair | undefined, fallback: string) => (p ? pick(lang, p[0], p[1]) : fallback);
const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

// ------------------------------------------------------------------ dates

/** "03/12/2026 14:05:09" in time zone `tz` (the band of the reader); a bare date reads "03/12/2026"; "" when unknown. */
export function stamp(iso: string | null | undefined, tz: string): string {
  if (!iso) return "";
  const bare = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (bare) return `${bare[3]}/${bare[2]}/${bare[1]}`;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const opts: Intl.DateTimeFormatOptions = { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" };
  let fmt: Intl.DateTimeFormat;
  try {
    fmt = new Intl.DateTimeFormat("en-GB", { ...opts, timeZone: tz });
  } catch {
    fmt = new Intl.DateTimeFormat("en-GB", { ...opts, timeZone: "UTC" });
  }
  const p: Record<string, string> = {};
  for (const x of fmt.formatToParts(d)) p[x.type] = x.value;
  return `${p.day}/${p.month}/${p.year} ${p.hour}:${p.minute}:${p.second}`;
}

/** A YYYY-MM-DD day as the app writes dates: dd/mm/yyyy in Portuguese, ISO in English (format.ts date()). */
export const dayText = (day: string, lang: Lang): string =>
  /^\d{4}-\d{2}-\d{2}/.test(day) ? (lang === "en" ? day.slice(0, 10) : `${day.slice(8, 10)}/${day.slice(5, 7)}/${day.slice(0, 4)}`) : day;

/** Whole days from `today` to `day` (both YYYY-MM-DD): positive ahead, negative past; null when either is not a day. */
export function daysBetween(today: string, day: string | null | undefined): number | null {
  const a = /^(\d{4})-(\d{2})-(\d{2})/.exec(today), b = /^(\d{4})-(\d{2})-(\d{2})/.exec(day ?? "");
  if (!a || !b) return null;
  return Math.round((Date.UTC(+b[1], +b[2] - 1, +b[3]) - Date.UTC(+a[1], +a[2] - 1, +a[3])) / 86_400_000);
}

/** The comment deadline: "até 12/12/2026 (em 9 dias)" / "until 2026-12-12 (in 9 days)", today, tomorrow, closed… */
export function deadlineText(close: string, today: string, lang: Lang): string {
  const n = daysBetween(today, close), d = dayText(close, lang);
  if (n === null) return d;
  if (n === 0) return pick(lang, `até hoje (${d})`, `closes today (${d})`);
  if (n === 1) return pick(lang, `até amanhã (${d})`, `closes tomorrow (${d})`);
  if (n > 1) return pick(lang, `até ${d} (em ${n} dias)`, `until ${d} (in ${n} days)`);
  if (n === -1) return pick(lang, `encerrado ontem (${d})`, `closed yesterday (${d})`);
  return pick(lang, `encerrado em ${d} (há ${-n} dias)`, `closed ${d} (${-n} days ago)`);
}

/** The effective date: "a partir de 01/01/2027 (em 29 dias)" / "from 2027-01-01 (in 29 days)", or in force since. */
export function effectiveText(on: string, today: string, lang: Lang): string {
  const n = daysBetween(today, on), d = dayText(on, lang);
  if (n === null) return d;
  if (n === 0) return pick(lang, `em vigor hoje (${d})`, `in force today (${d})`);
  if (n > 0) return pick(lang, `a partir de ${d} (em ${n} ${n === 1 ? "dia" : "dias"})`, `from ${d} (in ${n} ${n === 1 ? "day" : "days"})`);
  return pick(lang, `em vigor desde ${d}`, `in force since ${d}`);
}

// ------------------------------------------------------------------ text size and zoom

export type TextSize = "s" | "m" | "l";
/** A˅ A A˄: the factor of the reader's text size. */
export const SIZES: Record<TextSize, number> = { s: 0.88, m: 1, l: 1.15 };
/** The % picker of the toolbar (−/+ move along it). */
export const ZOOMS = [75, 90, 100, 110, 125, 150, 175, 190, 200];
export const clampZoom = (z: number): number => Math.min(200, Math.max(75, Math.round(Number.isFinite(z) ? z : 100)));
/** The next listed zoom above (dir 1) or below (dir −1) `z`, at the ends the end. */
export function zoomStep(z: number, dir: 1 | -1): number {
  const c = clampZoom(z);
  return dir > 0 ? ZOOMS.find((x) => x > c) ?? 200 : [...ZOOMS].reverse().find((x) => x < c) ?? 75;
}

// ------------------------------------------------------------------ find in page and saved quotes

/** A saved quote to mark in the text (a highlight or a comment on a passage); `cls` is the mark's class. `at` (the
 *  start of the text block it was made in) and `o` (its offset there) tell which occurrence was meant. */
export interface QuoteMark { id: string; quote: string; cls: string; at?: string; o?: number }
export interface Marks {
  /** Per text block, the ranges to mark (find hits and quotes), for docv-core pieces(). */
  ranges: Range[][];
  /** Number of find hits and the current one (−1: none). */
  hits: number;
  cur: number;
}

/** What to look for of a saved quote: a selection across paragraphs comes with line breaks between them, so each line
 *  is found on its own; a one-line quote is one phrase. */
export function quoteParts(quote: string): string[] {
  const q = quote.trim();
  if (!q) return [];
  const lines = q.split(/\n+/).map((x) => x.trim()).filter((x) => x.length >= 3);
  return lines.length > 1 ? lines : [q.replace(/\s+/g, " ")];
}

/** The occurrence a quote's first line means: in the block it was made in (the one nearest its offset), else the first. */
function anchored(ms: Match[], q: QuoteMark, texts: string[]): Match | undefined {
  const at = q.at;
  if (at) {
    const own = ms.filter((x) => texts[x.b].startsWith(at));
    if (own.length) return q.o == null ? own[0] : own.reduce((a, b) => (Math.abs(b.s - q.o!) < Math.abs(a.s - q.o!) ? b : a));
  }
  return ms[0];
}

/** The find hits of `find` over the reader's text blocks (case- and accent-free, as DOCV) with the current one marked,
 *  plus each quote where it was made (else its first occurrence; the lines of a multi-line quote in order). `cur`
 *  wraps around. */
export function markRanges(texts: string[], find: string, cur: number, quotes: QuoteMark[] = [], maxHits = 2000): Marks {
  const blocks = texts.map((text, i) => ({ id: `t${i}`, text }));
  const ranges: Range[][] = texts.map(() => []);
  for (const q of quotes) {
    let fb = 0, fs = 0, k = 0;
    for (const part of quoteParts(q.quote)) {
      const ms = findMatches(blocks, part);
      const m = k++ === 0 ? anchored(ms, q, texts) : ms.find((x) => x.b > fb || (x.b === fb && x.s >= fs));
      if (!m) continue;
      ranges[m.b].push({ s: m.s, e: m.e, cls: q.cls, id: q.id });
      fb = m.b;
      fs = m.e;
    }
  }
  const hits = find.trim() ? findMatches(blocks, find, maxHits) : [];
  const n = hits.length, c = n ? ((cur % n) + n) % n : -1;
  hits.forEach((h, k) => ranges[h.b].push({ s: h.s, e: h.e, cls: k === c ? "regsr-hit cur" : "regsr-hit" }));
  return { ranges, hits: n, cur: c };
}

/** A selection's text as a quote: spaces collapsed, one line break between paragraphs, at most `max` characters (cut at a
 *  word when one is near). */
export function cleanQuote(s: string, max = 600): string {
  const x = s.replace(/\r/g, "").replace(/[\t  ]+/g, " ").replace(/ *\n\s*/g, "\n").trim();
  if (x.length <= max) return x;
  const cut = x.lastIndexOf(" ", max);
  return x.slice(0, cut > max * 0.6 ? cut : max).trim();
}

// ------------------------------------------------------------------ subscriptions

/** "sec, cftc;fed" → ["SEC", "CFTC", "FED"]: codes, upper case, once each. */
export const parseCodes = (s: string): string[] =>
  [...new Set(s.split(/[\s,;]+/).map((x) => x.trim().toUpperCase()).filter((x) => /^[A-Z0-9_]{1,16}$/.test(x)))];

/** The query as saved: words trimmed (≤ 200), code lists upper case, type and area ids lower case, no empty list. */
export function cleanQuery(q: SubQuery): SubQuery {
  const out: SubQuery = {};
  const words = (q.q ?? "").replace(/\s+/g, " ").trim();
  if (words) out.q = words.slice(0, 200);
  const keys: [keyof Omit<SubQuery, "q">, boolean][] = [["region", true], ["jur", true], ["reg", true], ["type", false], ["area", false]];
  for (const [k, up] of keys) {
    const v = [...new Set((q[k] ?? []).map((x) => String(x).trim()).filter(Boolean).map((x) => (up ? x.toUpperCase() : x.toLowerCase())))];
    if (v.length) out[k] = v;
  }
  return out;
}

export const queryEmpty = (q: SubQuery): boolean =>
  !q.q?.trim() && !q.region?.length && !q.jur?.length && !q.reg?.length && !q.type?.length && !q.area?.length;

/** A name for a subscription from its query: "SEC · Cripto · basileia" (≤ 60 characters). */
export function autoName(q: SubQuery, lang: Lang, meta: Partial<Pick<RegsMeta, "regions" | "types" | "areas">> = {}): string {
  const parts = [
    ...(q.reg ?? []), ...(q.jur ?? []),
    ...(q.region ?? []).map((x) => label(lang, (meta.regions as Record<string, Pair> | undefined)?.[x], x)),
    ...(q.type ?? []).map((x) => label(lang, (meta.types as Record<string, Pair> | undefined)?.[x], x)),
    ...(q.area ?? []).map((x) => label(lang, meta.areas?.[x], x)),
    q.q?.trim() ?? "",
  ].filter(Boolean);
  const name = parts.join(" · ");
  if (!name) return pick(lang, "Assinatura", "Subscription");
  return name.length <= 60 ? name : `${name.slice(0, 59).trimEnd()}…`;
}

const STOP = new Set(["about", "after", "before", "under", "their", "these", "those", "which", "where", "there", "other", "between", "through",
  "within", "without", "regarding", "concerning", "notice", "release", "statement", "update", "proposed", "commission", "announces", "publishes",
  "sobre", "entre", "partir", "acerca", "conforme", "dispoe", "altera", "publica", "divulga", "comissao", "quanto", "pelos", "pelas"]);

/** The telling words of a title for a search or a subscription: longer words, acronyms and numbers, in order. */
export function titleWords(title: string, n = 4): string[] {
  const out: string[] = [], seen = new Set<string>();
  for (const w of title.replace(/[“”"'’‘(),.:;!?¿¡[\]{}«»–—]/g, " ").split(/\s+/)) {
    const f = fold(w);
    if (!w || seen.has(f) || STOP.has(f)) continue;
    // longer words, acronyms (SEC, MiCA, iXBRL) and numbers (230, 15c3-3)
    if (!(w.length >= 5 || /^[A-Z]{2,}\d*$/.test(w) || (/[A-Z].*[A-Z]/.test(w) && w.length >= 3) || (/\d/.test(w) && w.length >= 3))) continue;
    seen.add(f);
    out.push(w);
    if (out.length >= n) break;
  }
  return out;
}

export interface SubSeed { label: string; name: string; query: SubQuery }

/** The ready-made subscriptions the reader offers for an item: its regulator, the regulator in its first policy area,
 *  that area everywhere, its reference, the words of its title. */
export function subSeeds(it: Pick<RegItem, "regulator" | "areas" | "ref" | "title">, lang: Lang, areaLabel: (id: string) => Pair | undefined = () => undefined): SubSeed[] {
  const reg = it.regulator, out: SubSeed[] = [];
  if (reg) out.push({ label: pick(lang, `Regulador: ${reg}`, `Regulator: ${reg}`), name: reg, query: { reg: [reg] } });
  const a = it.areas?.[0];
  if (a) {
    const an = label(lang, areaLabel(a), a);
    if (reg) out.push({ label: `${reg} · ${an}`, name: `${reg} · ${an}`, query: { reg: [reg], area: [a] } });
    out.push({ label: pick(lang, `Área: ${an} (todos os reguladores)`, `Area: ${an} (every regulator)`), name: an, query: { area: [a] } });
  }
  if (it.ref?.trim()) {
    const ref = it.ref.trim().replace(/"/g, "");
    out.push({ label: pick(lang, `Referência: ${ref}`, `Reference: ${ref}`), name: ref.slice(0, 60), query: { q: `"${ref}"` } });
  }
  const words = titleWords(it.title, 3);
  if (words.length) out.push({ label: pick(lang, `Palavras do título: ${words.join(" ")}`, `Title words: ${words.join(" ")}`), name: words.join(" ").slice(0, 60), query: { q: words.join(" ") } });
  return out;
}

// ------------------------------------------------------------------ citation, reference, briefing text

type Cited = Pick<RegItem, "publisher" | "regulator" | "title" | "ref" | "published_at" | "first_seen" | "url">;

/** "U.S. Securities and Exchange Commission (SEC). Title. File No. S7-2026-40. 03/12/2026. Disponível em: <url>" */
export function citation(it: Cited, lang: Lang, tz = "UTC"): string {
  const day = dayOf(it.published_at ?? it.first_seen, tz);  // the day shown in the reader's band (display zone)
  const who = it.publisher && it.publisher !== it.regulator ? `${it.publisher} (${it.regulator})` : it.regulator;
  return [
    who ? `${who.replace(/\.$/, "")}.` : "",
    `${it.title.trim().replace(/[.\s]+$/, "")}.`,
    it.ref ? `${it.ref.trim().replace(/\.$/, "")}.` : "",
    day ? `${dayText(day, lang)}.` : "",
    it.url ? `${pick(lang, "Disponível em", "Available at")}: ${it.url}` : "",
  ].filter(Boolean).join(" ");
}

/** The reference of an item, for the clipboard: "S7-2026-40\nSEC: Title\n<url>". */
export const referenceText = (it: Pick<RegItem, "ref" | "regulator" | "title" | "url">): string =>
  [it.ref?.trim() ?? "", `${it.regulator}: ${it.title}`, it.url].filter(Boolean).join("\n");

/** Why the reader shows no official text, by the source's text policy. */
export function policyReason(text: TextPolicy, lang: Lang): string {
  if (text === "brief") return pick(lang, "A licença desta fonte não permite exibir o texto oficial no app: ele só é lido para o briefing de IA, quando você pede.",
    "This source's licence does not allow showing the official text in the app: it is only read for the AI briefing, when you ask for it.");
  if (text === "none") return pick(lang, "Desta fonte só título, lead e link: o texto oficial está no site do regulador.",
    "Only the title, lead and link of this source: the official text is on the regulator's site.");
  return pick(lang, "O texto oficial não pôde ser extraído.", "The official text could not be extracted.");
}

/** "Base: texto oficial (45.210 caracteres, truncado)" — what the briefing was written from. "" when unknown. */
export function basisText(a: Pick<BriefAnswer, "basis" | "source">, lang: Lang): string {
  const what = a.basis === "document" ? pick(lang, "texto oficial", "official text") : a.basis === "abstract" ? pick(lang, "resumo oficial", "official abstract")
    : a.basis === "lead" ? pick(lang, "título e lead", "title and lead") : "";
  if (!what) return "";
  const n = a.source?.chars;
  const size = n ? ` (${new Intl.NumberFormat(lang === "en" ? "en-US" : "pt-BR").format(n)} ${pick(lang, "caracteres", "characters")}${a.source?.truncated ? pick(lang, ", truncado", ", truncated") : ""})` : "";
  return `${pick(lang, "Base", "Basis")}: ${what}${size}`;
}

/** The briefing as plain text (Copy the briefing). */
export function briefText(b: Brief, lang: Lang, title = ""): string {
  const list = (head: string, xs: string[]) => (xs.length ? [head, ...xs.map((x) => `- ${x}`)] : []);
  return [
    title, b.headline ?? "",
    `${pick(lang, "Resumo", "Summary")}: ${b.summary}`,
    `${pick(lang, "Contexto", "Context")}: ${b.context}`,
    ...list(`${pick(lang, "O que muda", "What changes")}:`, b.changes ?? []),
    ...list(`${pick(lang, "Quem é afetado", "Who is affected")}:`, b.affected ?? []),
    ...list(`${pick(lang, "Datas-chave", "Key dates")}:`, (b.dates ?? []).map((d) => `${d.label}: ${d.date ?? pick(lang, "não informada na fonte", "not stated in the source")}`)),
    b.next_steps ? `${pick(lang, "Próximos passos", "Next steps")}: ${b.next_steps}` : "",
  ].filter(Boolean).join("\n");
}

// ------------------------------------------------------------------ list position and related items

/** Where the reader is: item `i` of the list, or a related item opened from it (`extra`), with the way back. */
export interface Nav<T> { i: number; extra: T | null; back: { i: number; extra: T | null }[] }
export const navStart = <T>(i: number): Nav<T> => ({ i, extra: null, back: [] });
/** Previous / Next in the list (from a related item too): null past either end. The way back is dropped. */
export function navMove<T>(s: Nav<T>, d: number, len: number): Nav<T> | null {
  const i = s.i + d;
  return i < 0 || i >= len ? null : { i, extra: null, back: [] };
}
/** Open a related item; Back returns to where the reader was. */
export const navOpen = <T>(s: Nav<T>, item: T): Nav<T> => ({ i: s.i, extra: item, back: [...s.back, { i: s.i, extra: s.extra }].slice(-50) });
/** One step back; null when there is none (Back then closes the reader). */
export function navBack<T>(s: Nav<T>): Nav<T> | null {
  const b = s.back[s.back.length - 1];
  return b ? { i: b.i, extra: b.extra, back: s.back.slice(0, -1) } : null;
}
