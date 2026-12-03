// Pure logic of NTRD (news trends): the command tails, the labels of tabs / sub-tabs / periods, number formats of the
// cells (signed values, compact k/M percentages), the bar share and the amber filter row. No DOM: tests/ntrd.test.ts
// runs it in node.

export type Lang = "pt" | "en";
export type Measure = "read" | "nsent" | "ssent" | "nvol" | "svol" | "svel";
export type Side = "neg" | "pos";
export type Period = "1h" | "4h" | "8h" | "1d" | "1w";
export type Kind = "score" | "count" | "pct";
type Txt = [pt: string, en: string];

export interface MeasureSpec {
  id: Measure;
  tail: string;
  tab: Txt;
  head: Txt;
  kind: Kind;
  sides: Record<Side, Txt>;
  social: boolean;
}

export const MEASURES: MeasureSpec[] = [
  { id: "read", tail: "READ", tab: ["Atividade de leitores", "News Reader Activity"], head: ["Leit.", "Read."], kind: "pct", social: false,
    sides: { neg: ["Maior queda", "Biggest Drop"], pos: ["Maior alta", "Biggest Rise"] } },
  { id: "nsent", tail: "NSENT", tab: ["Sentimento das notícias", "News Sentiment"], head: ["Sent.", "Sent."], kind: "score", social: false,
    sides: { neg: ["Mais negativos", "Most Negative"], pos: ["Mais positivos", "Most Positive"] } },
  { id: "ssent", tail: "SSENT", tab: ["Sentimento social", "Social Sentiment"], head: ["Soc.", "Soc."], kind: "score", social: true,
    sides: { neg: ["Mais negativos", "Most Negative"], pos: ["Mais positivos", "Most Positive"] } },
  { id: "nvol", tail: "NVOL", tab: ["Volume de notícias", "News Volume"], head: ["Vol.", "Vol."], kind: "count", social: false,
    sides: { neg: ["Maior queda", "Biggest Drop"], pos: ["Mais ativos", "Most Active"] } },
  { id: "svol", tail: "SVOL", tab: ["Volume social", "Social Volume"], head: ["Msgs", "Msgs"], kind: "count", social: true,
    sides: { neg: ["Maior queda", "Biggest Drop"], pos: ["Mais ativos", "Most Active"] } },
  { id: "svel", tail: "SVEL", tab: ["Velocidade social", "Social Velocity"], head: ["Vel.", "Vel."], kind: "pct", social: true,
    sides: { neg: ["Maior desaceleração", "Biggest Slowdown"], pos: ["Maior aceleração", "Biggest Pickup"] } },
];

export const PERIODS: { id: Period; tail: string; label: Txt; hours: number }[] = [
  { id: "1h", tail: "1H", label: ["1 hora", "1 Hour"], hours: 1 },
  { id: "4h", tail: "4H", label: ["4 horas", "4 Hours"], hours: 4 },
  { id: "8h", tail: "8H", label: ["8 horas", "8 Hours"], hours: 8 },
  { id: "1d", tail: "1D", label: ["1 dia", "1 Day"], hours: 24 },
  { id: "1w", tail: "1W", label: ["1 semana", "1 Week"], hours: 168 },
];

export const DEFAULTS = { measure: "nsent" as Measure, side: "pos" as Side, period: "8h" as Period };
export const SIDE_TAILS: Record<string, Side> = { NEG: "neg", POS: "pos" };

export interface NtrdState {
  measure: Measure;
  side: Side;
  period: Period;
  /** "@W" / "@NAME" (a W list) or null */
  list: string | null;
  /** tickers typed as tails (an ad-hoc list) */
  tickers: string[];
}

const TICKER = /^[A-Z0-9^][A-Z0-9.\-^]{0,24}$/;

/** The screen's state from the command tails ("NTRD SSENT NEG 1D @W"); unknown words are ignored. */
export function parseTails(tails: string[]): NtrdState {
  const st: NtrdState = { ...DEFAULTS, list: null, tickers: [] };
  for (const raw of tails) {
    const x = raw.trim().toUpperCase();
    if (!x) continue;
    const m = MEASURES.find((s) => s.tail === x);
    const p = PERIODS.find((s) => s.tail === x);
    if (m) st.measure = m.id;
    else if (p) st.period = p.id;
    else if (SIDE_TAILS[x]) st.side = SIDE_TAILS[x];
    else if (x.startsWith("@")) st.list = x;
    else if (TICKER.test(x) && !st.tickers.includes(x)) st.tickers.push(x);
  }
  return st;
}

/** The tails of a state, defaults left out (so "NTRD" stays short and links read well). */
export function tailsOf(st: NtrdState): string[] {
  const out: string[] = [];
  if (st.list) out.push(st.list);
  out.push(...st.tickers);
  if (st.measure !== DEFAULTS.measure) out.push(MEASURES.find((m) => m.id === st.measure)!.tail);
  if (st.side !== DEFAULTS.side) out.push(st.side.toUpperCase());
  if (st.period !== DEFAULTS.period) out.push(PERIODS.find((p) => p.id === st.period)!.tail);
  return out;
}

export const measureSpec = (m: Measure) => MEASURES.find((s) => s.id === m)!;
export const periodSpec = (p: Period) => PERIODS.find((s) => s.id === p)!;

const loc = (lang: Lang) => (lang === "en" ? "en-US" : "pt-BR");
const fix = (x: number, d: number, lang: Lang) =>
  new Intl.NumberFormat(loc(lang), { minimumFractionDigits: d, maximumFractionDigits: d }).format(x);

/** "+0,71" / "-0.35" (the sign always shown; zero without one). */
export function signed(x: number | null | undefined, d: number, lang: Lang): string {
  if (x == null || !Number.isFinite(x)) return "";
  const s = fix(Math.abs(x), d, lang);
  if (Number(s.replace(/[^\d]/g, "")) === 0) return fix(0, d, lang);
  return `${x > 0 ? "+" : "-"}${s}`;
}

/** A ratio change as a percentage, compact over 1000 %: 0.8913 → "+89,13%", 18.5 → "+1,85k%", 1711111 → "+171,11M%". */
export function compactPct(x: number | null | undefined, lang: Lang, d = 2): string {
  if (x == null || !Number.isFinite(x)) return "";
  const p = x * 100;
  const a = Math.abs(p);
  if (a >= 1e9) return `${signed(p / 1e9, d, lang)}B%`;
  if (a >= 1e6) return `${signed(p / 1e6, d, lang)}M%`;
  if (a >= 1e3) return `${signed(p / 1e3, d, lang)}k%`;
  return `${signed(p, d, lang)}%`;
}

/** The measure cell's text: ±0.00 for a score, an integer for a count, a signed percentage for a change. */
export function fmtValue(kind: Kind, x: number | null | undefined, lang: Lang): string {
  if (x == null || !Number.isFinite(x)) return "";
  if (kind === "score") return signed(x, 2, lang);
  if (kind === "count") return new Intl.NumberFormat(loc(lang), { maximumFractionDigits: 0 }).format(x);
  return compactPct(x, lang, Math.abs(x) < 10 ? 1 : 2); // "+85.3%", and "+5.18k%" once compact (like Δ AVAT)
}

/** The bar cells' full scale: a score (−1…+1) is drawn against 1, so +0.71 fills 71 % of the cell; counts and changes
 *  against the largest |value| on screen (the server's scale). */
export function barScale(kind: Kind, serverScale: number | null | undefined): number | null {
  if (kind === "score") return 1;
  return serverScale != null && Number.isFinite(serverScale) && serverScale > 0 ? serverScale : null;
}

/** Width (0–100 %) of a left-anchored bar for a value against the largest |value| on screen. */
export function barShare(x: number | null | undefined, scale: number | null | undefined): number {
  if (x == null || !Number.isFinite(x) || !scale || scale <= 0) return 0;
  return Math.max(0, Math.min(100, (Math.abs(x) / scale) * 100));
}

export interface Filters { sec: string; summary: string; minN: number }
export const NO_FILTERS: Filters = { sec: "", summary: "", minN: 0 };

const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

/** The amber filter row: words of the Security cell (ticker or name), words of the News Summary, and a minimum n. */
export function filterRows<T extends { ticker: string; name?: string | null; n?: number | null; headline?: { title?: string } | null }>(rows: T[], f: Filters): T[] {
  const sec = fold(f.sec.trim());
  const sum = fold(f.summary.trim());
  return rows.filter((r) => {
    if (sec && !fold(`${r.ticker} ${r.name ?? ""}`).includes(sec)) return false;
    if (sum && !fold(r.headline?.title ?? "").includes(sum)) return false;
    if (f.minN > 0 && (r.n ?? 0) < f.minN) return false;
    return true;
  });
}

/** The basis of a Δ Price cell, for its tooltip. */
export function basisText(basis: string | null | undefined, lang: Lang): string {
  const pt: Record<string, string> = { "60m": "variação da última barra de 60 min", "240m": "variação da última barra de 240 min",
    "8h": "último fechamento contra o fechamento de 8 h atrás (barras de 1 h)", day: "variação do dia", week: "desempenho da semana" };
  const en: Record<string, string> = { "60m": "change of the last 60-min bar", "240m": "change of the last 240-min bar",
    "8h": "last close against the close 8 h ago (1-hour bars)", day: "the day's change", week: "the week's performance" };
  return (lang === "en" ? en : pt)[basis ?? ""] ?? "";
}

/** "PETR4" → "PETR4"; "NVDA.US" → "NVDA" (the market is in the tooltip). */
export const symOf = (id: string) => id.replace(/\.(US|IDX|CMD|FX|CRYPTO|YF|PERP|CIX)$/, "");

/** Local sort of the table by a column (the measure column sorts by the server's side instead). */
export function sortRows<T extends Record<string, any>>(rows: T[], get: (r: T) => number | string | null | undefined, dir: 1 | -1): T[] {
  return rows.slice().sort((a, b) => {
    const x = get(a), y = get(b);
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (x < y ? -1 : x > y ? 1 : 0) * dir;
  });
}

/** The social basis of a measure cell, for its tooltip: forum mentions (ApeWisdom) standing in for StockTwits, ApeWisdom's
 *  24 h change, or a StockTwits window counted up to the archive's end (gap_min minutes before now). Empty lines dropped. */
export function socialBasisLines(extra: { basis?: string | null; gap_min?: number | null } | null | undefined, period: Period, lang: Lang): string[] {
  const en = lang === "en";
  const out: string[] = [];
  const b = extra?.basis;
  if (b === "apewisdom_mentions") {
    out.push(en ? `basis: forum mentions (ApeWisdom), ${period === "1w" ? "7 days" : "24 h"} — StockTwits has no coverage here`
                : `base: menções em fóruns (ApeWisdom), ${period === "1w" ? "7 dias" : "24 h"} — o StockTwits não cobre este ativo`);
  } else if (b === "apewisdom_24h") {
    out.push(en ? "basis: ApeWisdom mentions against 24 h earlier" : "base: menções do ApeWisdom contra 24 h antes");
  }
  const g = extra?.gap_min;
  if (g != null && g > 0 && b !== "apewisdom_mentions") {
    out.push(en ? `counted up to the archive's end, ${g} min ago (the earlier windows cut the same way)`
                : `contado até o fim do arquivo, há ${g} min (as janelas anteriores cortadas igual)`);
  }
  return out;
}
