// One tick of the running quote (quotestream.ts): a row of GET /api/quotes as the headers read it. Pure.

/** A row of /api/quotes (quotes.py row_from_bars; `volume` only when the worker sends it). */
export interface QuoteRow {
  id: string; last?: number | null; chg?: number | null; pct?: number | null; open?: number | null; high?: number | null; low?: number | null; volume?: number | null;
  date?: string | null; time?: string | null; ingested_at?: string | null; source?: string | null; currency?: string | null; error?: string;
}

export interface Tick {
  sec: string;
  last: number | null; chg: number | null;
  /** Percent (1.23 = 1.23 %). */
  pct: number | null;
  open: number | null; high: number | null; low: number | null;
  /** null: not given by the source (the header keeps the one it has). */
  vol: number | null;
  /** Day of the bar, the source's own time when it gives one, when the worker ingested it. */
  date: string | null; time: string | null; ingested: string | null;
  source: string | null; currency: string | null;
  /** When this window received it (ms). */
  at: number;
}

const fig = (x: unknown): number | null => (typeof x === "number" && Number.isFinite(x) ? x : null);

/** A row as a tick; null for a row without a price. */
export function rowTick(sec: string, r: QuoteRow, at: number): Tick | null {
  const last = fig(r.last);
  if (r.error || last === null) return null;
  const pct = fig(r.pct);
  return { sec, last, chg: fig(r.chg), pct: pct === null ? null : pct * 100, open: fig(r.open), high: fig(r.high), low: fig(r.low), vol: fig(r.volume),
           date: r.date ?? null, time: r.time ?? null, ingested: r.ingested_at ?? null, source: r.source ?? null, currency: r.currency ?? null, at };
}

interface Cached { last: number | null; chg: number | null; pct: number | null; vol: number | null; open: number | null; high: number | null; low: number | null; date: string | null;
  spark: number[]; currency: string | null; source: string | null; ingested: string | null; stale: boolean }

/** The cached quote after a tick: its figures, the last point of the sparkline (a new one on a new day). An older tick changes
 *  nothing. */
export function applyTick<Q extends Cached>(q: Q, t: Tick): Q {
  if (!newer(t.date, q.date)) return q;
  const sameDay = !!t.date && !!q.date && t.date.slice(0, 10) === q.date.slice(0, 10);
  const spark = t.last === null || !q.spark.length ? q.spark : sameDay || !t.date ? [...q.spark.slice(0, -1), t.last] : [...q.spark.slice(1), t.last];
  return { ...q, last: t.last, chg: t.chg ?? q.chg, pct: t.pct ?? q.pct, vol: t.vol ?? (sameDay ? q.vol : null), open: t.open ?? (sameDay ? q.open : null),
           high: t.high ?? (sameDay ? q.high : null), low: t.low ?? (sameDay ? q.low : null), date: t.time ?? t.date ?? q.date, spark,
           currency: t.currency ?? q.currency, source: t.source ?? q.source, ingested: t.ingested ?? q.ingested };
}

/** Whether a price of day `a` may replace one of day `b` (unknown days: yes). */
export const newer = (a: string | null | undefined, b: string | null | undefined): boolean => !a || !b || a.slice(0, 10) >= b.slice(0, 10);
