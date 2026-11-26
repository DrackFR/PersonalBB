// Best bid / ask of a security for the header (sechead.ts), where a free source gives one: GET /api/bidask/<id> (bidask.py) —
// crypto from Coinbase, perpetuals from the Hyperliquid book, currency pairs from AwesomeAPI's contributors, US stocks from Alpaca's
// free IEX feed (needs the user's free Alpaca key; without it the answer has no prices and a note the tooltip shows). Asked every
// 20 s while the header is on screen; B3 and the other markets are never asked (no free source the worker can read) and keep "—".
import { api } from "../api";
import { assetClass } from "./relfns";

export interface BidAsk { bid: number | null; ask: number | null; bid_size?: number | null; ask_size?: number | null; time?: string | null; source?: string | null; note?: string | null }

const EVERY_MS = 20_000;
/** The worker has no such route (an older one): stop asking for this session. */
let missing = false;

export function hasBidAsk(sec: string): boolean {
  const c = assetClass(sec);
  return !missing && (c === "crypto" || c === "perp" || c === "equityUs" || (c === "curncy" && /^(?:[A-Z]{6}(?:_X\.YF|\.FX)?|DOLAR|EURO|PTAX)$/.test(sec)));
}

/** Call `fn` with the bid / ask of `sec` as it changes, until the returned function is called. Nothing happens for a security
 *  without a source. */
export function watchBidAsk(sec: string, fn: (b: BidAsk) => void, visible: () => boolean): () => void {
  if (!hasBidAsk(sec)) return () => {};
  const ctl = new AbortController(); // its own: a panel's signal would mark the whole screen as cached when one answer fails
  let stopped = false, timer = 0;
  const look = async () => {
    if (stopped || missing) return;
    if (document.visibilityState === "visible" && visible()) {
      try {
        const b = await api<BidAsk>(`/api/bidask/${encodeURIComponent(sec)}`, { signal: ctl.signal, timeoutMs: 12_000 });
        if (!stopped) fn(b);
      } catch (e) {
        if ((e as { status?: number })?.status === 404) missing = true;
        /* otherwise: the source did not answer; the last one stays until the next round */
      }
    }
    if (!stopped && !missing) timer = window.setTimeout(() => void look(), EVERY_MS);
  };
  timer = window.setTimeout(() => void look(), 400);
  return () => { stopped = true; clearTimeout(timer); ctl.abort(); };
}
