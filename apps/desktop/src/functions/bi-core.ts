// BI without the DOM (tests/bi.test.ts): pages and command tails, the tree's keyboard, row times, figures, series commands, overlays,
// deal matching, pins, the audio player's memory, the AI brief's text and the status line.
import { fold } from "./bnef-core";

// ------------------------------------------------------------------ types of the worker's answers (sidecar bi.py)

export interface TaxNode { id: string; pt: string; en: string; parent: string | null; leaf: boolean; level: number; counts?: { items30: number; series: number; peers: number } }
export interface Opt { id: string; pt: string; en: string }
export interface Taxonomy { nodes: TaxNode[]; regions: Opt[]; coverages: Opt[]; views: Opt[]; kinds: Opt[]; themes: (Opt & { bnef: boolean })[]; sectors: string[] }
export interface Item {
  key: string; feed: string; publisher: string; code: string; kind: string; title: string; url: string; summary: string | null; authors: string[];
  published_at: string | null; collected_at: string; lang: string | null; nodes: string[]; regions: string[]; coverages: string[]; themes: string[]; tickers: string[];
  doc: string | null; media: string | null; saved: boolean; outlets: number; others?: { publisher: string; title: string; url: string }[]; saved_at?: string;
  why: { score: number; parts: Record<string, number> } | null;
}
export interface KD {
  id: string; node: string | null; name: string; name_en: string; unit: string; unit_en: string; freq: string; kind: string; good: string; value: number | null; date: string | null;
  prev: number | null; prev_date: string | null; chg: number | null; chg_kind: string | null; period: string; dir: string | null; headline_pt: string | null; headline_en: string | null;
  z: number | null; yoy: number | null; yoy_kind: string | null; seen_at: string | null; src: string | null; ingested_at: string | null; stale: boolean; error: string | null; partial: boolean; note: any;
}
export interface LibRow {
  id: string; pt: string; en: string; unit: string; unit_en: string; freq: string; kind: string; good: string; last: number | null; date: string | null; prev: number | null; prev_date: string | null;
  chg: number | null; chg_kind: string | null; yoy: number | null; yoy_kind: string | null; z: number | null; dir: string | null; spark: (number | null)[]; first: string | null; src: string | null;
  ingested_at: string | null; stale: boolean; error: string | null; partial: boolean; pending: boolean; note: any; hist?: [string, number][];
}
export interface Meta {
  sources?: { id: string; publisher: string; ok: boolean | null; last_ok: string | null; error: string | null }[]; as_of?: string | null; stale?: boolean;
  feeds?: { enabled: number; total: number; ok: number; failed: number; pending: number };
  status?: { state: string; done: number; total: number; pt: string; en: string };
  keydata?: { have: number; total: number; updating: number; failed: number };
}
export interface Pin { kind: "node" | "series" | "feed"; id: string; pt?: string; en?: string; row?: KD }
export interface Prefs { node?: string; region?: string; coverage?: string; lang?: string; view?: string; refresh_min?: number; translate?: boolean }
export interface MyBi { pins: Pin[]; saved: Item[]; prefs: Prefs }

// ------------------------------------------------------------------ pages and command tails

export type PageId = "home" | "data" | "companies" | "events" | "deals" | "themes" | "directory" | "news" | "keydata" | "research" | "reports" | "surveys" | "coverage" | "listen" | "settings" | "my"
  | "more" | "search" | "charts" | "view";
export interface PageDef { id: PageId; tails: string[]; pt: string; en: string; /** node: only under an industry; home: only without one */ scope: "both" | "node" | "home" }
export const PAGES: PageDef[] = [
  { id: "home", tails: ["HOME"], pt: "Início", en: "Home", scope: "both" },
  { id: "data", tails: ["DATA", "LIBRARY"], pt: "Biblioteca de dados", en: "Data Library", scope: "both" },
  { id: "companies", tails: ["COMP", "COMPANIES", "PEERS"], pt: "Empresas", en: "Companies", scope: "node" },
  { id: "events", tails: ["EVENTS", "EVENTOS"], pt: "Eventos", en: "Events", scope: "both" },
  { id: "deals", tails: ["DEALS"], pt: "Negócios", en: "Deals", scope: "node" },
  { id: "themes", tails: ["THEMES", "THEME", "TEMAS"], pt: "Temas", en: "Themes", scope: "both" },
  { id: "directory", tails: ["DIRECTORY", "DIR", "ANALYSTS"], pt: "Fontes e autores", en: "Sources & Authors", scope: "both" },
  { id: "news", tails: ["NEWS"], pt: "Notícias", en: "News", scope: "node" },
  { id: "keydata", tails: ["KEYDATA"], pt: "Key Data", en: "Key Data", scope: "both" },
  { id: "research", tails: ["RESEARCH"], pt: "Pesquisa", en: "Research", scope: "both" },
  { id: "charts", tails: ["CHARTS", "SPOTLIGHT"], pt: "Galeria de gráficos", en: "Chart gallery", scope: "both" },
  { id: "reports", tails: ["AIRPT"], pt: "Relatórios de IA", en: "AI Reports", scope: "both" },
  { id: "surveys", tails: ["SURVEYS"], pt: "BI Surveys", en: "BI Surveys", scope: "home" },
  { id: "coverage", tails: ["COVERAGE"], pt: "Cobertura", en: "Coverage", scope: "home" },
  { id: "listen", tails: ["LISTEN", "PODCASTS", "WATCH"], pt: "Ouvir", en: "Watch/Listen", scope: "both" },
  { id: "settings", tails: ["SETTINGS"], pt: "Ajustes", en: "Settings", scope: "home" },
  { id: "my", tails: ["MY", "MYBI"], pt: "My BI", en: "My BI", scope: "home" },
  { id: "more", tails: ["MORE"], pt: "Coleções", en: "Collections", scope: "home" },
  { id: "search", tails: ["SEARCH"], pt: "Busca", en: "Search", scope: "home" },
  { id: "view", tails: ["VIEW", "VISAO"], pt: "Visão IA", en: "AI View", scope: "node" }, // sectorai.py, bisectorai.ts
];
/** Tails that open the research list on one collection. */
export const VIEW_TAILS: Record<string, string> = { FEATURED: "featured", BEST: "best", DEEP: "deep", MARQUE: "marque", LATEST: "all", SAVED: "saved" };
const VIEW_OF = Object.fromEntries(Object.entries(VIEW_TAILS).map(([k, v]) => [v, k]));
/** Tabs of an industry dashboard, in order. */
export const NODE_PAGES: PageId[] = ["home", "data", "companies", "events", "deals", "themes", "directory", "news", "view"];

export interface Where { /** taxonomy id, "" = all of BI */ node: string; page: PageId; view: string; arg: string[] }
export const HOME: Where = { node: "", page: "home", view: "", arg: [] };
export const pageDef = (id: PageId) => PAGES.find((p) => p.id === id)!;

/** "BI ENERGY DATA SGS:1" → {query: "ENERGY", page: "data", arg: ["SGS:1"]}: the words before the page are the industry (an id, a name
 *  or a ticker), the ones after it the page's own arguments. */
export function parseTails(tails: string[]): { query: string; page: PageId; view: string; arg: string[] } {
  const up = tails.map((x) => x.toUpperCase());
  const at = up.findIndex((x) => x in VIEW_TAILS || PAGES.some((p) => p.tails.includes(x)));
  if (at < 0) return { query: up.join(" "), page: "home", view: "", arg: [] };
  const view = VIEW_TAILS[up[at]] ?? "";
  return { query: up.slice(0, at).join(" "), page: view ? "research" : PAGES.find((p) => p.tails.includes(up[at]))!.id, view, arg: up.slice(at + 1) };
}

export function toTails(w: Partial<Where>): string[] {
  const page = w.page ?? "home", view = w.view ?? "";
  const head = w.node ? [w.node.toUpperCase()] : [];
  const tail = page === "research" ? (view && VIEW_OF[view] ? [VIEW_OF[view]] : ["RESEARCH"]) : page === "home" ? [] : [pageDef(page).tails[0]];
  return [...head, ...tail, ...(w.arg ?? []).map((x) => x.toUpperCase())];
}
export const toCommand = (w: Partial<Where>) => ["BI", ...toTails(w)].join(" ");

/** Research arguments: "FEED:BCB_NOTE", "AUTHOR:JANE_DOE", "THEME:AI"… and free words. */
export interface ResearchArgs { feed?: string; author?: string; theme?: string; kind?: string; ticker?: string; region?: string; coverage?: string; days?: string; q?: string }
const ARG_KEYS: Record<string, keyof ResearchArgs> = { FEED: "feed", AUTHOR: "author", THEME: "theme", KIND: "kind", TICKER: "ticker", REGION: "region", COV: "coverage", DAYS: "days" };
export function parseArgs(arg: string[]): ResearchArgs {
  const out: ResearchArgs = {}, words: string[] = [];
  for (const x of arg) {
    const m = /^([A-Z]+):(.+)$/i.exec(x);
    const k = m ? ARG_KEYS[m[1].toUpperCase()] : undefined;
    if (!m || !k) { words.push(x.toLowerCase()); continue; }
    const raw = m[2].replace(/_/g, k === "author" ? " " : "_");
    out[k] = k === "author" || k === "ticker" || k === "region" ? raw : raw.toLowerCase();
  }
  if (words.length) out.q = words.join(" ");
  return out;
}
export function argsOf(a: ResearchArgs): string[] {
  const out: string[] = [];
  for (const [K, k] of Object.entries(ARG_KEYS)) if (a[k]) out.push(`${K}:${a[k]!.trim().replace(/\s+/g, "_").toUpperCase()}`);
  if (a.q) out.push(...a.q.trim().split(/\s+/).map((x) => x.toUpperCase()));
  return out;
}

// ------------------------------------------------------------------ the tree

export interface TreeRow { id: string; node: TaxNode; depth: number; kids: boolean; open: boolean }
export const childMap = (nodes: TaxNode[]): Map<string, TaxNode[]> => {
  const m = new Map<string, TaxNode[]>();
  for (const n of nodes) m.set(n.parent ?? "", [...(m.get(n.parent ?? "") ?? []), n]);
  return m;
};
/** The rows on screen, parents before children. */
export function treeRows(nodes: TaxNode[], open: ReadonlySet<string>): TreeRow[] {
  const kids = childMap(nodes), out: TreeRow[] = [];
  const walk = (parent: string, depth: number) => {
    for (const n of kids.get(parent) ?? []) {
      const has = kids.has(n.id), on = has && open.has(n.id);
      out.push({ id: n.id, node: n, depth, kids: has, open: on });
      if (on) walk(n.id, depth + 1);
    }
  };
  walk("", 0);
  return out;
}
/** Ids from the root to the node itself (empty for an unknown one). */
export function pathOf(nodes: TaxNode[], id: string): TaxNode[] {
  const by = new Map(nodes.map((n) => [n.id, n]));
  const out: TaxNode[] = [];
  for (let n = by.get(id); n && out.length < 12; n = n.parent ? by.get(n.parent) : undefined) out.unshift(n);
  return out;
}
export type TreeAct = { focus?: string; toggle?: string; open?: string };
/** What an arrow / Enter / Space does on the tree (the WAI tree pattern); null = not the tree's key. */
export function treeKey(key: string, rows: TreeRow[], cur: string): TreeAct | null {
  const i = rows.findIndex((r) => r.id === cur);
  const r = rows[i];
  const to = (j: number): TreeAct => ({ focus: rows[Math.max(0, Math.min(rows.length - 1, j))]?.id ?? cur });
  if (key === "Home") return to(0);
  if (key === "End") return to(rows.length - 1);
  if (key === "ArrowDown") return to(i + 1);
  if (key === "ArrowUp") return to(i - 1);
  if (!r) return null;
  if (key === "Enter") return { open: r.id };
  if (key === " ") return r.kids ? { toggle: r.id } : { open: r.id };
  if (key === "ArrowRight") return r.kids ? (r.open ? to(i + 1) : { toggle: r.id }) : {};
  if (key === "ArrowLeft") return r.open ? { toggle: r.id } : r.node.parent ? { focus: r.node.parent } : {};
  return null;
}

// ------------------------------------------------------------------ dates and figures

type Lang = "pt" | "en";
const MON: Record<Lang, string[]> = { pt: ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"], en: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"] };

/** An observation's date as its frequency prints it: "24/11", "out/26", "3T26", "2025" (en: "11/24", "Oct 26", "3Q26"). */
export function obsDate(d: string | null | undefined, freq: string, lang: Lang, now = new Date()): string {
  const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?/.exec(d ?? "");
  if (!m) return "—";
  const [, y, mm, dd = "01"] = m;
  if (freq === "A") return y;
  if (freq === "Q") return `${Math.ceil(Number(mm) / 3)}${lang === "en" ? "Q" : "T"}${y.slice(2)}`;
  if (freq === "M") return lang === "en" ? `${MON.en[Number(mm) - 1]} ${y.slice(2)}` : `${MON.pt[Number(mm) - 1]}/${y.slice(2)}`;
  const day = lang === "en" ? `${mm}/${dd}` : `${dd}/${mm}`;
  return y === String(now.getFullYear()) ? day : `${day}/${y.slice(2)}`;
}

/** Decimals that keep about four figures of a value. */
export function digitsOf(v: number | null | undefined): number {
  const a = Math.abs(v ?? 0);
  return a >= 10_000 ? 0 : a >= 1000 ? 1 : a >= 10 ? 2 : a >= 1 ? 2 : a === 0 ? 2 : 3;
}
const loc = (l: Lang) => (l === "en" ? "en-US" : "pt-BR");
export function figure(v: number | null | undefined, lang: Lang, digits = digitsOf(v)): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const x = Math.abs(v) < 0.5 * 10 ** -digits ? 0 : v; // no "-0,0"
  return new Intl.NumberFormat(loc(lang), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(x);
}
/** "+0,4%", "−0,12 p.p." or "+1.234": a change in the kind its series publishes. */
export function change(v: number | null | undefined, kind: string | null | undefined, lang: Lang): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const d = kind === "pct" ? (Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 10 ? 1 : 2) : kind === "pp" ? 2 : digitsOf(v);
  const s = figure(Math.abs(v), lang, d);
  const zero = !/[1-9]/.test(s);
  return `${zero ? "" : v > 0 ? "+" : "−"}${s}${kind === "pct" ? "%" : kind === "pp" ? (lang === "en" ? " pp" : " p.p.") : ""}`;
}
/** Colour of a move: green when it is the good direction of the series, red when it is the bad one, none when neither. */
export function moveClass(chg: number | null | undefined, good: string | null | undefined): "up" | "down" | "" {
  if (!chg || (good !== "up" && good !== "down")) return "";
  return (chg > 0) === (good === "up") ? "up" : "down";
}

// ------------------------------------------------------------------ series: commands and overlays

const CRACK = "( 2 * FRED:DGASNYH * 42 + FRED:DHOILNYH * 42 ) / 3 - FRED:DCOILWTICO";
/** The id as CALC accepts it inside a formula (Yahoo's "^" and "=" escaped), or null when it cannot be written in one. */
export function calcId(id: string): string | null {
  if (id === "CRACK:321") return CRACK;
  const x = id.startsWith("YF:") ? `YF:${id.slice(3).replace(/^\^/, "IDX_").replace(/=/g, "_")}` : id;
  return /^[A-Z0-9]+:[A-Z0-9_.]+$/i.test(x) ? x : null;
}
/** The command that opens a series on its own screen (SERIES; CALC for the derived one). */
export function seriesCmd(id: string, freq = ""): string {
  if (id === "CRACK:321") return `CALC ${CRACK} 5Y`;
  return `SERIES ${id}${freq === "A" || freq === "Q" ? " MAX" : ""}`;
}
/** "CALC a - b" (or a / b) of two series; null when one of them cannot go in a formula. */
export function calcCmd(a: string, b: string, op: "-" | "/" = "-"): string | null {
  const x = calcId(a), y = calcId(b);
  const par = (s: string) => (/\s/.test(s) ? `( ${s} )` : s);
  return x && y ? `CALC ${par(x)} ${op} ${par(y)}` : null;
}

export type OverlayMode = "level" | "100" | "z";
export type Pt = [date: string, value: number];
/** Points from `from` on, as levels, base 100 at the first one, or z-scores of the window. */
export function overlay(points: Pt[], mode: OverlayMode, from = ""): Pt[] {
  const p = points.filter(([d, v]) => d >= from && Number.isFinite(v));
  if (mode === "level" || !p.length) return p;
  if (mode === "100") {
    const base = p.find((x) => x[1] !== 0)?.[1];
    return base === undefined || base < 0 ? [] : p.map(([d, v]) => [d, (v / base) * 100]);
  }
  const m = p.reduce((s, x) => s + x[1], 0) / p.length;
  const sd = Math.sqrt(p.reduce((s, x) => s + (x[1] - m) ** 2, 0) / Math.max(1, p.length - 1));
  return sd > 0 ? p.map(([d, v]) => [d, (v - m) / sd]) : [];
}
/** Correlation of the period-over-period changes of two series on their common dates (months when they differ in frequency). */
export function changeCorr(a: Pt[], b: Pt[]): { r: number; n: number } | null {
  const month = (p: Pt[]) => new Map(p.map(([d, v]) => [d.slice(0, 7), v]));
  const same = a.filter(([d]) => b.some((x) => x[0] === d)).length;
  const A = same >= Math.min(a.length, b.length) * 0.6 ? new Map(a) : month(a), B = same >= Math.min(a.length, b.length) * 0.6 ? new Map(b) : month(b);
  const days = [...A.keys()].filter((d) => B.has(d)).sort();
  const xs: number[] = [], ys: number[] = [];
  for (let i = 1; i < days.length; i++) { xs.push(A.get(days[i])! - A.get(days[i - 1])!); ys.push(B.get(days[i])! - B.get(days[i - 1])!); }
  const n = xs.length;
  if (n < 12) return null;
  const mx = xs.reduce((s, x) => s + x, 0) / n, my = ys.reduce((s, x) => s + x, 0) / n;
  let sxy = 0, sxx = 0, syy = 0;
  for (let i = 0; i < n; i++) { sxy += (xs[i] - mx) * (ys[i] - my); sxx += (xs[i] - mx) ** 2; syy += (ys[i] - my) ** 2; }
  return sxx > 0 && syy > 0 ? { r: sxy / Math.sqrt(sxx * syy), n } : null;
}
/** Start date of a window ("1Y", "MAX"…) counted back from `today`. */
export function since(period: string, today = new Date()): string {
  if (period === "MAX") return "";
  const d = new Date(Date.UTC(today.getUTCFullYear() - (Number(period.slice(0, -1)) || 5), today.getUTCMonth(), today.getUTCDate()));
  return d.toISOString().slice(0, 10);
}

// ------------------------------------------------------------------ deals of an industry

export interface DealParty { name?: string; ticker?: string }
export interface Deal { id: string; market: string; target?: DealParty | null; acquirer?: DealParty | null; party?: DealParty | null; counterpart?: string | null; filings?: { title?: string; entities?: string[]; link?: string; form?: string; date?: string; version?: string }[] }
/** A word of the node's dictionary as a whole-word test on folded text ("petrol*" = prefix, ".?" = optional separator). */
export function wordTest(words: string[]): (text: string) => boolean {
  const parts = words.map((w) => fold(w).trim()).filter((w) => w.replace(/[^a-z0-9]/g, "").length >= 4)
    .map((w) => w.split(".?").map((x) => x.replace(/[.+^${}()|[\]\\?]/g, "\\$&").replace(/\*/g, "[a-z0-9]*")).join("[ -]?"));
  if (!parts.length) return () => false;
  const rx = new RegExp(`(?:^|[^a-z0-9])(?:${parts.join("|")})(?:$|[^a-z0-9])`);
  return (text) => rx.test(fold(text));
}
/** Why a deal belongs to an industry: one of its companies is a party, or a filing's title uses the industry's words; null = neither. */
export function dealMatch(d: Deal, peers: { br: string[]; us: string[] }, hasWord: (text: string) => boolean): "company" | "words" | null {
  const us = new Set(peers.us.map((x) => x.replace(/\.US$/, ""))), br = new Set(peers.br.map((x) => x.slice(0, 4)));
  for (const p of [d.target, d.acquirer, d.party]) {
    const tk = p?.ticker?.toUpperCase();
    if (tk && (d.market === "US" ? us.has(tk) : br.has(tk.slice(0, 4)))) return "company";
  }
  const text = [d.target?.name, d.acquirer?.name, d.party?.name, d.counterpart, ...(d.filings ?? []).map((f) => f.title)].filter(Boolean).join(" . ");
  return hasWord(text) ? "words" : null;
}

// ------------------------------------------------------------------ pins

export const samePin = (a: Pin, b: Pin) => a.kind === b.kind && a.id === b.id;
export const hasPin = (pins: Pin[], p: Pin) => pins.some((x) => samePin(x, p));
export const togglePin = (pins: Pin[], p: Pin): Pin[] => (hasPin(pins, p) ? pins.filter((x) => !samePin(x, p)) : [...pins, p]);
export function movePin(pins: Pin[], from: number, to: number): Pin[] {
  if (from === to || !pins[from] || to < 0 || to >= pins.length) return pins;
  const out = pins.slice();
  out.splice(to, 0, out.splice(from, 1)[0]);
  return out;
}

// ------------------------------------------------------------------ audio

/** "1:02:03", "47:05". */
export function clock(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec) || sec < 0) return "—";
  const s = Math.floor(sec), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), p = (x: number) => String(x).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(s % 60)}` : `${m}:${p(s % 60)}`;
}
export interface Heard { [url: string]: { t: number; d: number; at: number } }
/** Where an episode stopped; forgotten at its start and in its last 15 seconds. The newest `max` are kept. */
export function remember(h: Heard, url: string, t: number, d: number, at: number, max = 80): Heard {
  const out = { ...h };
  delete out[url];
  if (t > 5 && !(d > 0 && t > d - 15)) out[url] = { t: Math.floor(t), d: Math.floor(d) || 0, at };
  const keys = Object.keys(out).sort((a, b) => out[b].at - out[a].at);
  for (const k of keys.slice(max)) delete out[k];
  return out;
}
export const RATES = [0.75, 1, 1.25, 1.5, 1.75, 2];

// ------------------------------------------------------------------ the AI brief's markdown

export type Run = { text: string; bold?: boolean } | { cite: string };
export interface Block { kind: "h" | "p" | "li"; runs: Run[] }
/** The brief as blocks of text, bold text and citations ("[3]", "[1, D2]"); everything else stays plain text. */
export function parseBrief(md: string): Block[] {
  const out: Block[] = [];
  for (const raw of md.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || /^([-*_])\1{2,}$/.test(line)) continue;
    const h = /^#{1,6}\s+(.*)$/.exec(line), li = /^(?:[-*•]|\d+[.)])\s+(.*)$/.exec(line);
    const text = h?.[1] ?? li?.[1] ?? line;
    const runs: Run[] = [];
    for (const part of text.split(/(\*\*[^*]+\*\*|\[(?:D?\d+)(?:\s*,\s*D?\d+)*\])/)) {
      if (!part) continue;
      const cite = /^\[([D\d\s,]+)\]$/.exec(part);
      if (cite) for (const c of cite[1].split(",")) runs.push({ cite: c.trim() });
      else if (part.startsWith("**") && part.endsWith("**") && part.length > 4) runs.push({ text: part.slice(2, -2), bold: true });
      else runs.push({ text: part });
    }
    out.push({ kind: h ? "h" : li ? "li" : "p", runs });
  }
  return out;
}

// ------------------------------------------------------------------ status line

/** What the status line says about the research feeds: names of the sources, last poll, and how fresh they are. */
export function feedStatus(meta: Meta | null | undefined, lang: Lang, used: string[] = []): { source: string; ingested: string | null; badge: "fresh" | "stale" | "error"; badgeText: string } {
  const L = (pt: string, en: string) => (lang === "en" ? en : pt);
  const src = meta?.sources ?? [];
  const names = [...new Set(used.length ? used : src.filter((x) => x.ok !== false).map((x) => x.publisher))];
  const on = meta?.feeds?.enabled ?? src.length, bad = meta?.feeds?.failed ?? 0;
  const st = meta?.status;
  const list = names.slice(0, 5).join(", ");
  const source = on ? `${on} feeds${list ? ` · ${list}${names.length > 5 ? ` +${names.length - 5}` : ""}` : ""}` : L("feeds públicos", "public feeds");
  if (!st) return { source, ingested: meta?.as_of ?? null, badge: "stale", badgeText: L("sem estado", "no status") };
  if (st.state === "off") return { source, ingested: meta?.as_of ?? null, badge: "error", badgeText: L(st.pt, st.en) };
  if (st.state === "collecting" || st.state === "empty") return { source, ingested: meta?.as_of ?? null, badge: "stale", badgeText: L(st.pt, st.en) };
  if (on && bad >= on) return { source, ingested: meta?.as_of ?? null, badge: "error", badgeText: L("todos os feeds com erro", "all feeds failing") };
  return { source, ingested: meta?.as_of ?? null, badge: meta?.stale ? "stale" : "fresh", badgeText: bad ? L(`${bad} com erro`, `${bad} failing`) : meta?.stale ? L("desatualizado", "stale") : L("atual", "fresh") };
}
/** True while the worker is still filling what the page shows (ask again in a few seconds). */
export const collecting = (m: Meta | null | undefined) => !!m && (m.status?.state === "collecting" || m.status?.state === "empty" || (m.keydata?.updating ?? 0) > 0);

/** The weekday-aware label of a day in a list of events. */
export function dayLabel(iso: string, today: string, lang: Lang): string {
  const diff = Math.round((Date.parse(`${iso}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86_400_000);
  const d = new Date(`${iso}T12:00:00Z`);
  const wd = new Intl.DateTimeFormat(loc(lang), { weekday: "short", timeZone: "UTC" }).format(d).replace(".", "");
  const dm = lang === "en" ? `${iso.slice(5, 7)}/${iso.slice(8, 10)}` : `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
  return diff === 0 ? (lang === "en" ? `Today ${dm}` : `Hoje ${dm}`) : diff === 1 ? (lang === "en" ? `Tomorrow ${dm}` : `Amanhã ${dm}`) : `${wd} ${dm}`;
}
