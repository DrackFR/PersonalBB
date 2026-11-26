// The last price of a security from the worker's price endpoint, cached for 60 s per security. Shared by the panel's
// quote strip (panels.ts) and the shared security header (sechead.ts), so both read one request.
import { api } from "../api";
import type { PriceBarV1, PricesV1 } from "../contracts.gen";
import { changeOf } from "./sechead-logic";

export interface Quote {
  last: number | null; chg: number | null; pct: number | null; vol: number | null; open: number | null; high: number | null; low: number | null; date: string | null;
  /** last closes for the sparkline (oldest first), the quote currency and source */
  spark: number[]; currency: string | null; source: string | null;
  /** When the worker ingested the bars, and whether it served its cache because a refresh failed. */
  ingested: string | null; stale: boolean;
}
const quoteCache = new Map<string, { at: number; q: Promise<Quote> }>();

/** Last bar + previous close from the worker's price endpoint, cached for 60 s per security. */
export function quoteFor(sec: string): Promise<Quote> {
  const hit = quoteCache.get(sec);
  if (hit && Date.now() - hit.at < 60_000) return hit.q;
  const q = api<PricesV1>(`/api/prices/${sec}`).then((d) => {
    const bars = d.bars.filter((b): b is PriceBarV1 & { close: number } => b.close != null);
    const last = bars[bars.length - 1], prev = bars[bars.length - 2];
    if (!last) throw new Error("no bars");
    const { chg, pct } = changeOf(last.close, prev?.close);
    return { last: last.close, chg, pct, vol: last.volume ?? null,
             open: last.open ?? null, high: last.high ?? null, low: last.low ?? null, date: last.date,
             spark: bars.slice(-30).map((b: any) => b.close), currency: d.security?.currency ?? null, source: last.source ?? null,
             ingested: d.ingested_at ?? null, stale: !!(d.metadata?.stale ?? (d.stale_reason || (d.errors ?? []).length > 0)) };
  });
  q.catch(() => quoteCache.delete(sec));
  quoteCache.set(sec, { at: Date.now(), q });
  return q;
}

/** Change the remembered quote of a security in place (the running quote, quotestream.ts); nothing when none is remembered.
 *  It counts as fresh from now. */
export function patchQuote(sec: string, change: (q: Quote) => Quote) {
  const hit = quoteCache.get(sec);
  if (!hit) return;
  const q = hit.q.then(change);
  q.catch(() => {});
  quoteCache.set(sec, { at: Date.now(), q });
}

/** Forget the remembered quote of a security (the header's "Refresh now": the next quoteFor asks the worker again). */
export function invalidateQuote(sec: string) { quoteCache.delete(sec); }
