// Shared security header — the pure parts (no DOM, no settings, no network) so node tests can import them:
// market-state derivation, price / change formatting, direction, the freshness dot's state, exchange label.
// The strip itself is shell/sechead.ts.

/** Which market a security trades on (shell/markets.ts marketOf); null = no market (macro series, unknown exchange). */
export type MarketKind = string | null;

/** What the strip shows as the market state: open, closed (holiday / weekend / unknown reason), pre (before the open),
 *  after (after the close), live (24/7 markets), unknown (no market or its state is not known yet: shows "—"). */
export type MarketPhase = "open" | "closed" | "pre" | "after" | "live" | "unknown";

/** The worker's /api/markets/hours entry (shell/markets.ts MarketState), reduced to what the derivation reads. */
export interface MarketHours { open: boolean; reason?: string | null }

export function marketPhase(kind: MarketKind, m: MarketHours | null | undefined): MarketPhase {
  if (!kind) return "unknown";
  if (kind === "CRYPTO" || kind === "PERP") return "live";
  if (!m) return "unknown";
  if (m.open) return "open";
  if (m.reason === "before") return "pre";
  if (m.reason === "after") return "after";
  return "closed";
}

/** Short exchange text next to the ticker: "B3", "US" (NYSE / Nasdaq: the worker's market is "US"), "Crypto", "Perp", the other
 *  exchanges as they are ("LSE", "TSE"); "" for a macro series. */
export function exchangeLabel(kind: MarketKind): string {
  return kind === "B3" ? "B3" : kind === "NYSE" ? "US" : kind === "CRYPTO" ? "Crypto" : kind === "PERP" ? "Perp" : kind ?? "";
}

/** Number text with a fixed number of decimals in the given locale; "—" for null / undefined / NaN / infinite. */
export function fmtNum(v: number | null | undefined, digits: number, locale: string): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return new Intl.NumberFormat(locale, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v);
}

/** Decimals of a price: four under 1 (cents of a cent matter on crypto and penny stocks), two otherwise. */
export const priceDigits = (last: number | null | undefined): number => (last != null && Math.abs(last) < 1 ? 4 : 2);

/** Absolute and percentage change between the last and the previous close; null when either is missing (or the
 *  previous close is 0, which has no percentage). */
export function changeOf(last: number | null | undefined, prev: number | null | undefined): { chg: number | null; pct: number | null } {
  if (last == null || prev == null || !Number.isFinite(last) || !Number.isFinite(prev)) return { chg: null, pct: null };
  const chg = last - prev;
  return { chg, pct: prev === 0 ? null : (chg / prev) * 100 };
}

export type Direction = "up" | "down" | "flat";

export interface ChangeText {
  /** "+0,31", "-1,20", "0,00" or "—". */
  abs: string;
  /** "+0,82%", "-1,05%", "0,00%" or "—". */
  pct: string;
  /** up / down only when the change shows as non-zero; "flat" when it rounds to zero; null when there is no change. */
  dir: Direction | null;
}

/** The change as shown: a sign on every non-zero figure, "—" for a missing one. The direction follows what is
 *  displayed: the absolute change decides, the percentage when the absolute one is missing or rounds to zero; a change
 *  that shows as zero everywhere is flat and never coloured. */
export function formatChange(chg: number | null | undefined, pct: number | null | undefined,
                             o: { locale: string; digits?: number; pctDigits?: number }): ChangeText {
  const digits = o.digits ?? 2, pd = o.pctDigits ?? 2;
  const part = (v: number | null | undefined, d: number, suffix: string) => {
    if (v === null || v === undefined || !Number.isFinite(v)) return { text: "—", sign: 0 };
    const shown = Number(v.toFixed(d));
    const sign = shown > 0 ? 1 : shown < 0 ? -1 : 0;
    const body = fmtNum(Math.abs(shown), d, o.locale);
    return { text: `${sign > 0 ? "+" : sign < 0 ? "-" : ""}${body}${suffix}`, sign };
  };
  const a = part(chg, digits, ""), p = part(pct, pd, "%");
  const has = (x: number | null | undefined) => x != null && Number.isFinite(x);
  const sign = a.sign !== 0 ? a.sign : p.sign;   // the figure that shows as non-zero decides
  return { abs: a.text, pct: p.text, dir: !has(chg) && !has(pct) ? null : sign > 0 ? "up" : sign < 0 ? "down" : "flat" };
}

/** The freshness dot's state. error / fixture / manual come from the function's own badge; stale when the data is the
 *  cached last-good copy, the badge says so, or (no badge) the ingestion is older than `maxAgeMin`; unknown when
 *  nothing is known. */
export type DotState = "fresh" | "stale" | "fixture" | "manual" | "error" | "unknown";

export function freshnessState(i: { badge?: string | null; cached?: boolean; stale?: boolean; ingested?: string | null; nowMs: number; maxAgeMin?: number }): DotState {
  if (i.badge === "error") return "error";
  if (i.badge === "fixture") return "fixture";
  if (i.badge === "manual") return "manual";
  if (i.cached || i.stale || i.badge === "stale") return "stale";
  if (i.badge === "fresh") return "fresh";
  const at = i.ingested ? Date.parse(i.ingested) : NaN;
  if (!Number.isFinite(at)) return "unknown";
  return (i.nowMs - at) / 60_000 > (i.maxAgeMin ?? 1440) ? "stale" : "fresh";
}

/** The header's quote: the last close and its change, the time/source it carries. All fields may be missing. */
export interface HeadQuote {
  last: number | null;
  chg: number | null;
  /** Percent (1.23 = 1.23 %). */
  pct: number | null;
  currency?: string | null;
  /** Date or timestamp of the last price (the event time). */
  date?: string | null;
  source?: string | null;
  ingested?: string | null;
  stale?: boolean;
  volume?: number | null;
}

/** Quote from daily bars (oldest first): the last close with a value and its change against the one before. */
export function quoteFromBars(bars: readonly { date?: string | null; close?: number | null; volume?: number | null; source?: string | null }[]): HeadQuote | null {
  const b = bars.filter((x) => x.close != null && Number.isFinite(x.close));
  const last = b[b.length - 1];
  if (!last) return null;
  const { chg, pct } = changeOf(last.close, b[b.length - 2]?.close);
  return { last: last.close!, chg, pct, date: last.date ?? null, volume: last.volume ?? null, source: last.source ?? null };
}
