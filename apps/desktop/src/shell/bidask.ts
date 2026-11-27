// Best bid / ask of a security for the header (sechead.ts), where a free source gives one: GET /api/bidask/<id> (bidask.py) —
// crypto from Coinbase, perpetuals from the Hyperliquid book, currency pairs from AwesomeAPI's contributors, US stocks from Alpaca's
// free IEX feed (needs the user's free Alpaca key; without it the answer has no prices and a note the tooltip shows). Asked every
// 20 s while the header is on screen. B3 symbols (PETR4, WIN, WINZ26…) are asked only while the user's MetaTrader 5 is open
// and logged in (mt5status.ts; the worker reads the terminal, source "MT5 (<broker>)"), then every MT5_EVERY_MS; without it
// they keep "—", like the other markets with no free source.
import { api } from "../api";
import { isB3Symbol, mt5Status } from "./mt5status";
import { assetClass } from "./relfns";

export interface BidAsk { bid: number | null; ask: number | null; bid_size?: number | null; ask_size?: number | null; time?: string | null; source?: string | null; note?: string | null; age_s?: number | null }

const EVERY_MS = 20_000;
const MT5_EVERY_MS = 3_000;
const MT5_RECHECK_MS = 30_000;
/** The worker has no such route (an older one): stop asking for this session. */
let missing = false;

export function hasBidAsk(sec: string): boolean {
  const c = assetClass(sec);
  return !missing && (c === "crypto" || c === "perp" || c === "equityUs" || (c === "curncy" && /^(?:[A-Z]{6}(?:_X\.YF|\.FX)?|DOLAR|EURO|PTAX)$/.test(sec)));
}

/** Call `fn` with the bid / ask of `sec` as it changes, until the returned function is called. Nothing happens for a security
 *  without a source. */
export function watchBidAsk(sec: string, fn: (b: BidAsk) => void, visible: () => boolean): () => void {
  if (!hasBidAsk(sec)) return isB3Symbol(sec) ? watchMt5(sec, fn, visible) : () => {};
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

/** B3 through the user's MetaTrader 5: asked only while the terminal is connected (re-checked every MT5_RECHECK_MS). */
function watchMt5(sec: string, fn: (b: BidAsk) => void, visible: () => boolean): () => void {
  const ctl = new AbortController();
  let stopped = false, timer = 0;
  const look = async () => {
    if (stopped) return;
    let next = MT5_RECHECK_MS;
    if (document.visibilityState === "visible" && visible()) {
      const st = await mt5Status();
      if (st?.available && !stopped) {
        try {
          const b = await api<BidAsk>(`/api/bidask/${encodeURIComponent(sec)}`, { signal: ctl.signal, timeoutMs: 12_000 });
          if (!stopped) fn(b);
          next = MT5_EVERY_MS;
        } catch { /* MT5 closed or the symbol unknown there: look again later */ }
      }
    }
    if (!stopped) timer = window.setTimeout(() => void look(), next);
  };
  timer = window.setTimeout(() => void look(), 400);
  return () => { stopped = true; clearTimeout(timer); ctl.abort(); };
}
