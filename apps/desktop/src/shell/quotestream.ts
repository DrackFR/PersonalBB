// The running quote of the securities on screen: the panel headers (panels.ts) and the shared security header (sechead.ts)
// subscribe, one loop asks the worker for all of them — GET /api/quotes?ids=… (quotes.py: the same price path as CHART), every
// 15 s while the window is visible and only for the subscribers on screen. Every answer also refreshes the shared quote cache,
// so a screen opened later starts from it. Ids the route does not take (a Yahoo id with "_" until its pattern allows it) are
// asked again through the price endpoint, once a minute.
// The pure parts (rowTick, newer, applyTick) have tests (tests/shellfns.test.ts).
import { api, qs } from "../api";
import { macroId } from "../command";
import { invalidateQuote, patchQuote, quoteFor } from "./quotecache";
import { applyTick, rowTick, type QuoteRow, type Tick } from "./quotetick";

export type { Tick } from "./quotetick";

const EVERY_MS = 15_000;
const SLOW_MS = 60_000;
const MAX_IDS = 40;
const TAKEN = /^[A-Za-z0-9.\-=^]{1,32}$/;

interface Sub { sec: string; fn: (t: Tick, prev: Tick | null) => void; visible: () => boolean }
const subs = new Set<Sub>();
const last = new Map<string, Tick>();
const asked = new Map<string, number>();
let timer = 0;
let busy = false;
/** /api/quotes answered with an error for the underscore ids before: they go through the price endpoint. */
let takesUnderscore: boolean | null = null;

/** The newest tick of a security in this window. */
export const tickOf = (sec: string): Tick | null => last.get(sec) ?? null;
/** Milliseconds since the source gave the newest tick (its time, else when the worker ingested it); null: no tick yet. */
export function tickAge(sec: string, now = Date.now()): number | null {
  const t = last.get(sec);
  const at = t ? Date.parse(t.time ?? t.ingested ?? "") : NaN;
  return Number.isFinite(at) ? Math.max(0, now - at) : null;
}

/** Call `fn` with every new tick of `sec`; `visible` says whether its element is on screen (default: always). Returns the
 *  unsubscribe function. The last tick, when there is one, comes at once. */
export function subscribeQuote(sec: string, fn: (t: Tick, prev: Tick | null) => void, visible: () => boolean = () => true): () => void {
  const sub: Sub = { sec, fn, visible };
  subs.add(sub);
  const t = last.get(sec);
  if (t) queueMicrotask(() => { if (subs.has(sub)) fn(t, null); });
  start();
  return () => {
    subs.delete(sub);
    if (!subs.size) stop();
  };
}

function start() {
  if (timer) return;
  timer = window.setInterval(() => void poll(), EVERY_MS);
  setTimeout(() => void poll(), 1500); // the panels that just opened, after their own first request
}
function stop() {
  clearInterval(timer);
  timer = 0;
}
if (typeof document !== "undefined") document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && subs.size) void poll(); });

function publish(t: Tick) {
  const prev = last.get(t.sec) ?? null;
  last.set(t.sec, t);
  if (last.size > 200) last.delete(last.keys().next().value!);
  patchQuote(t.sec, (q) => applyTick(q, t));
  for (const s of [...subs]) if (s.sec === t.sec) { try { s.fn(t, prev); } catch (e) { console.error(e); } }
}

async function poll() {
  if (busy || document.visibilityState !== "visible") return;
  const secs = [...new Set([...subs].filter((s) => s.visible()).map((s) => s.sec))];
  if (!secs.length) return;
  busy = true;
  try {
    const direct = secs.filter((s) => TAKEN.test(s) || takesUnderscore);
    const rest = secs.filter((s) => !direct.includes(s));
    for (let i = 0; i < direct.length; i += MAX_IDS) await askQuotes(direct.slice(i, i + MAX_IDS));
    if (rest.length && takesUnderscore === null) {
      // one try: does this worker's route take them?
      const got = await askQuotes(rest.slice(0, 1));
      takesUnderscore = got > 0;
    }
    if (!takesUnderscore) await Promise.all(rest.slice(0, 8).map(askPrices));
  } finally {
    busy = false;
  }
}

async function askQuotes(secs: string[]): Promise<number> {
  const ids = new Map(secs.map((s) => [(macroId(s) ?? s).toUpperCase(), s]));
  try {
    const res = await api<{ rows?: QuoteRow[] }>(`/api/quotes?${qs({ ids: [...ids.keys()].join(",") })}`, { timeoutMs: 14_000 });
    let n = 0;
    for (const r of res.rows ?? []) {
      const sec = ids.get(String(r.id).toUpperCase());
      const t = sec ? rowTick(sec, r, Date.now()) : null;
      if (t) { publish(t); n++; }
    }
    return n;
  } catch { return 0; /* the worker is busy or offline: the figures stay and the next round asks again */ }
}

async function askPrices(sec: string) {
  const now = Date.now();
  if (now - (asked.get(sec) ?? 0) < SLOW_MS) return;
  asked.set(sec, now);
  invalidateQuote(sec);
  try {
    const q = await quoteFor(sec);
    publish({ sec, last: q.last, chg: q.chg, pct: q.pct, open: q.open, high: q.high, low: q.low, vol: q.vol, date: q.date, time: q.date && q.date.length > 10 ? q.date : null,
              ingested: q.ingested, source: q.source, currency: q.currency, at: now });
  } catch { /* no price: the header keeps what it has */ }
}
