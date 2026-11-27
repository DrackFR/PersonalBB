// The running quote of the securities on screen: the panel headers (panels.ts) and the shared security header (sechead.ts)
// subscribe, one loop asks the worker for all of them — GET /api/quotes?ids=… (quotes.py: the same price path as CHART), every
// 15 s while the window is visible and only for the subscribers on screen. Every answer also refreshes the shared quote cache,
// so a screen opened later starts from it. Ids the route does not take (a Yahoo id with "_" until its pattern allows it) are
// asked again through the price endpoint, once a minute.
// The pure parts (rowTick, newer, applyTick) have tests (tests/shellfns.test.ts).
//
// Every window of the app (main, detached panels, Launchpad components; pop-ups and tabs in the browser) is its own script
// context with its own copy of this file, so the windows share the loop (quoteshare-core.ts has the rules and the tests): the
// one holding the Web Lock "pbb-quotes-leader" is the leader and asks the worker for the union of what all of them have on
// screen; the others tell it what they want over the BroadcastChannel "pbb-quotes" and get its ticks, which go through the
// same publish() as a local answer. Only a visible window leads: a leader that is hidden or minimised gives the lock up and
// the next visible window waiting for it takes over (a hidden window's timers are throttled, so it could not keep the pace;
// and when no window is visible nobody wants quotes). A window that closes or crashes loses the lock by itself. A follower
// that hears nothing from a leader for 20 s asks the worker itself until one is heard again. Without Web Locks or
// BroadcastChannel every window keeps its own loop, as before.
import { api, qs } from "../api";
import { macroId } from "../command";
import { invalidateQuote, patchQuote, quoteFor } from "./quotecache";
import { applyTick, rowTick, type QuoteRow, type Tick } from "./quotetick";
import { CHANNEL, LEAD_EVERY_MS, LOCK, QuoteShare, supersedes } from "./quoteshare-core";
import { liveQuotes } from "./quotelive";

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
  engage();
  start();
  wantsSoon();
  return () => {
    subs.delete(sub);
    wantsSoon();
    if (!subs.size && share?.role === "solo") stop(); // a window that shares keeps its loop: it may be asking for the others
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
if (typeof document !== "undefined") document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    share?.wake(Date.now());
    seek();
    if (subs.size) void poll();
  } else if (share) {
    share.setWants([], Date.now()); // a hidden window wants nothing
    yieldLead();
  }
});

// ---- sharing the loop between the windows (rules: quoteshare-core.ts) ----
let share: QuoteShare | null = null;
/** The pending or granted lock request; `release` ends a granted one. */
let seeking: AbortController | null = null;
let release: (() => void) | null = null;
let wantsTimer = 0;
let soonTimer = 0;
const soon = new Set<string>();
let wasFallen = false;
/** Push (PL-3, docs/push.md): the window that polls follows quote:<id> on the worker's stream for what it would ask; a
 *  pushed tick is published here and relayed to the other windows like a polled one, and poll() skips the securities the
 *  stream covers. When the stream is down covers() is false, so the next round asks for everything again. */
const live = liveQuotes((t) => { if (supersedes(t, last.get(t.sec))) { publish(t); share?.ticked([t], Date.now()); } }, (up) => { if (!up) void poll(); });

const shown = (): string[] => (document.visibilityState === "visible" ? [...new Set([...subs].filter((s) => s.visible()).map((s) => s.sec))] : []);

/** Join the other windows, once, with the first subscriber. */
function engage() {
  if (share) return;
  const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  let ch: BroadcastChannel | null = null;
  try {
    if (typeof BroadcastChannel !== "undefined" && typeof navigator.locks?.request === "function") ch = new BroadcastChannel(CHANNEL);
  } catch { ch = null; }
  const out = ch;
  share = new QuoteShare(id, (m) => { try { out?.postMessage(m); } catch { /* a closed channel: the deadline covers it */ } }, !!out, Date.now());
  if (!out) return;
  out.onmessage = (e) => received(e.data);
  window.setInterval(beat, LEAD_EVERY_MS);
  window.addEventListener("pagehide", () => { share!.setWants([], Date.now()); yieldLead(); });
  window.addEventListener("pageshow", (e) => { if (e.persisted) seek(); });
  seek();
}

/** Ask for the lock (visible windows only). Whoever holds it is the leader until it hides, closes or crashes. */
function seek() {
  if (!share || share.role === "solo" || seeking || document.visibilityState !== "visible") return;
  const ctl = new AbortController();
  seeking = ctl;
  const done = (failed: boolean) => {
    if (seeking !== ctl) return;
    seeking = null;
    release = null;
    if (failed) share!.alone(); // the lock is refused here: this window polls for itself
  };
  try {
    navigator.locks.request(LOCK, { signal: ctl.signal }, () => new Promise<void>((free) => {
      if (seeking !== ctl || document.visibilityState !== "visible") return free();
      release = free;
      share!.lead(Date.now());
      setTimeout(() => void poll(), 1000); // after the followers answered with their wants
    })).then(() => done(false), (e) => done(!(e instanceof DOMException && e.name === "AbortError")));
  } catch { done(true); }
}

/** Stop leading or waiting to lead (the window is hidden). */
function yieldLead() {
  const ctl = seeking;
  seeking = null;
  if (release) {
    const free = release;
    release = null;
    share!.resign(Date.now());
    live.want([]);
    free();
  } else ctl?.abort();
}

function wantsSoon() {
  if (!share || share.role === "solo" || wantsTimer) return;
  wantsTimer = window.setTimeout(() => { wantsTimer = 0; share!.setWants(shown(), Date.now()); }, 300);
}

function beat() {
  const now = Date.now();
  share!.setWants(shown(), now);
  share!.beat(now);
  const fallen = share!.fallen(now);
  if (fallen && !wasFallen) void poll(); // the leader went silent: do not wait for the next round
  wasFallen = fallen;
}

function received(data: unknown) {
  const now = Date.now();
  const got = share!.receive(data, now);
  for (const t of got.ticks) {
    // only what this window shows, and never an older tick over a newer one (its own answer while the leader was silent)
    if ([...subs].some((s) => s.sec === t.sec) && supersedes(t, last.get(t.sec))) publish(t);
  }
  if (!got.fresh.length) return;
  // A follower wants something new: the tick this window already has goes out at once (the follower drops it if it has a
  // newer one), and what is missing or not from the last rounds is asked for shortly.
  const have: Tick[] = [];
  for (const sec of got.fresh) {
    const t = last.get(sec);
    if (t) have.push(t);
    if (!t || now - t.at >= 2 * EVERY_MS) soon.add(sec);
  }
  share!.ticked(have, now);
  if (soon.size && !soonTimer) soonTimer = window.setTimeout(askSoon, 1500);
}

function askSoon() {
  soonTimer = 0;
  if (!soon.size) return;
  if (busy) { soonTimer = window.setTimeout(askSoon, 1500); return; }
  const only = [...soon];
  soon.clear();
  void poll(only);
}

function publish(t: Tick) {
  const prev = last.get(t.sec) ?? null;
  last.set(t.sec, t);
  if (last.size > 200) last.delete(last.keys().next().value!);
  patchQuote(t.sec, (q) => applyTick(q, t));
  for (const s of [...subs]) if (s.sec === t.sec) { try { s.fn(t, prev); } catch (e) { console.error(e); } }
}

/** One round. `only`: just these securities (what a follower newly wants), when they are still wanted. */
async function poll(only?: string[]) {
  if (busy || !share || document.visibilityState !== "visible") return;
  const now = Date.now();
  share.setWants(shown(), now);
  if (!share.polls(now)) { live.want([]); return; } // a follower: the leader asks (and follows the stream) for this window
  const all = share.toPoll(now);
  if (!only) live.want(all);
  const secs = (only ? all.filter((s) => only.includes(s)) : all).filter((s) => !live.covers(s));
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
  // several spellings of one id (windows may differ) all get the tick
  const ids = new Map<string, string[]>();
  for (const s of secs) {
    const id = (macroId(s) ?? s).toUpperCase();
    ids.set(id, [...(ids.get(id) ?? []), s]);
  }
  try {
    const res = await api<{ rows?: QuoteRow[] }>(`/api/quotes?${qs({ ids: [...ids.keys()].join(",") })}`, { timeoutMs: 14_000 });
    const got: Tick[] = [];
    for (const r of res.rows ?? []) {
      for (const sec of ids.get(String(r.id).toUpperCase()) ?? []) {
        const t = rowTick(sec, r, Date.now());
        if (t) { publish(t); got.push(t); }
      }
    }
    share?.ticked(got, Date.now());
    return got.length;
  } catch { return 0; /* the worker is busy or offline: the figures stay and the next round asks again */ }
}

async function askPrices(sec: string) {
  const now = Date.now();
  if (now - (asked.get(sec) ?? 0) < SLOW_MS) return;
  asked.set(sec, now);
  invalidateQuote(sec);
  try {
    const q = await quoteFor(sec);
    const t: Tick = { sec, last: q.last, chg: q.chg, pct: q.pct, open: q.open, high: q.high, low: q.low, vol: q.vol, date: q.date, time: q.date && q.date.length > 10 ? q.date : null,
                      ingested: q.ingested, source: q.source, currency: q.currency, at: now };
    publish(t);
    // The followers get the tick, not this window's cached quote: each patches the quote it has itself (publish → patchQuote).
    share?.ticked([t], Date.now());
  } catch { /* no price: the header keeps what it has */ }
}
