// Last price beside the securities of the command-line dropdown. Lazy and quiet: only the rows on screen, after a pause,
// in one /api/quotes call (the same price path as CHART and COT), remembered for a short while; any failure leaves the
// "—" mark. Nothing here is a feed of its own.
import { api, qs } from "../api";
import { macroId, withMarket } from "../command";
import { num } from "../format";

export interface Px { last: number | null; pct: number | null; at: number }

const TTL_MS = 45_000;
const BAD_TTL_MS = 30_000;
const cache = new Map<string, Px>();
let timer = 0;
let ctl: AbortController | null = null;

/** The id /api/quotes takes for a ticker as the search shows it (CDI -> CDI.IDX, SAP.DE -> SAP.DE.YF). */
export const quoteId = (ticker: string) => macroId(ticker) ?? withMarket(ticker)[0];

/** The remembered price of a ticker, if one is fresh. */
export function peek(ticker: string): Px | undefined {
  const p = cache.get(quoteId(ticker));
  return p && Date.now() - p.at < (p.last === null ? BAD_TTL_MS : TTL_MS) ? p : undefined;
}

/** "38,52" and the signed change ("+1,2%"); "—" when there is no price. */
export function priceText(p: Px | undefined): { price: string; change: string; dir: "up" | "down" | "" } {
  if (!p || p.last === null) return { price: "—", change: "", dir: "" };
  const c = p.pct === null ? "" : `${p.pct > 0 ? "+" : ""}${num(p.pct * 100, 2)}%`;
  return { price: num(p.last, p.last >= 1000 ? 0 : 2), change: c, dir: p.pct === null || p.pct === 0 ? "" : p.pct > 0 ? "up" : "down" };
}

/** Fetch the prices of `tickers` that are not remembered, after `delay` ms with no newer call; `done` runs once they are
 *  in (also when the call failed: the rows then keep "—"). A newer call cancels the previous one. */
export function wantPrices(tickers: readonly string[], done: () => void, delay = 350): void {
  clearTimeout(timer);
  ctl?.abort();
  ctl = null;
  const need = [...new Set(tickers.filter((t) => !peek(t)).map(quoteId))].slice(0, 8);
  if (!need.length) return;
  timer = window.setTimeout(async () => {
    const mine = (ctl = new AbortController());
    try {
      const res = await api<{ rows: { id: string; last?: number | null; pct?: number | null; error?: string }[] }>(
        `/api/quotes?${qs({ ids: need.join(",") })}`, { signal: mine.signal, timeoutMs: 8000 });
      const at = Date.now();
      for (const id of need) {
        const r = res.rows?.find((x) => x.id === id);
        cache.set(id, { last: r && !r.error && typeof r.last === "number" ? r.last : null, pct: r && typeof r.pct === "number" ? r.pct : null, at });
      }
    } catch (e) {
      if ((e as Error)?.name === "AbortError" || mine.signal.aborted) return;
      const at = Date.now();
      for (const id of need) cache.set(id, { last: null, pct: null, at });
    }
    if (cache.size > 200) cache.delete(cache.keys().next().value!);
    if (ctl === mine) ctl = null;
    done();
  }, delay);
}

/** Stop a pending or running fetch (the dropdown closed). */
export function cancelPrices(): void {
  clearTimeout(timer);
  ctl?.abort();
  ctl = null;
}
