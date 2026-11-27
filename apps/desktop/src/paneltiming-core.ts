// Panel timing, pure logic (no DOM): how long each function takes from the command to its first settled render, and
// which functions were rendering when the main thread was blocked. The recorder is paneltiming.ts, the screen
// functions/ptim.ts. Local diagnostics only: nothing here goes to the worker or to the account.
//
// One render = one Sample (times in ms, counted from the moment the panel started to show the function):
//   ms     until the function's render() resolved (the panel's "settled" point);
//   paint  until two animation frames after that, i.e. about when the settled content was on screen; null when the
//          window was hidden or the panel moved on first;
//   net    time inside [0, ms] during which at least one of the view's requests was awaited (overlaps count once);
//   open   requests still awaited at the settled point (a render() that returns before its data);
//   late   until the last of those requests answered; null when none was open or it was not seen (panel closed first).
// A function keeps its last SAMPLE_CAP samples plus running counters; the store keeps at most FN_CAP functions.

export const OTHER = "(other)";
export const SAMPLE_CAP = 32;
export const FN_CAP = 400;
/** A render still open after this long no longer takes long tasks (an install card or a render that never resolves). */
export const OPEN_SPAN_MAX_MS = 120_000;

export interface Sample {
  /** Wall clock (ms since epoch) of the settled point. */
  at: number;
  ms: number;
  paint: number | null;
  net: number;
  open: number;
  late: number | null;
  /** Some answer on screen was the last good copy (api.ts), because the fresh one was slow or failed. */
  stale: boolean;
}

export interface FnTiming {
  samples: Sample[];
  /** Settled renders ever recorded (samples holds only the latest). */
  runs: number;
  /** Renders that ended in an error. */
  fails: number;
  /** Settled renders that showed a last good copy. */
  stale: number;
  /** Long tasks attributed to the function: count, total and longest duration (ms). */
  long: number;
  longMs: number;
  longMax: number;
  /** Wall clock of the latest event of any kind. */
  lastAt: number;
}

export interface Store { v: 1; since: number; fns: Record<string, FnTiming> }

export type TimingEvent =
  | { k: "s"; fn: string; s: Sample }
  | { k: "f"; fn: string; at: number }
  | { k: "l"; fn: string; ms: number; at: number };

export const emptyStore = (now: number): Store => ({ v: 1, since: now, fns: {} });

const blank = (): FnTiming => ({ samples: [], runs: 0, fails: 0, stale: 0, long: 0, longMs: 0, longMax: 0, lastAt: 0 });

/** Applies one event in place (and returns the store). */
export function applyEvent(store: Store, ev: TimingEvent): Store {
  const f = (store.fns[ev.fn] ??= blank());
  if (ev.k === "s") {
    f.samples.push(ev.s);
    if (f.samples.length > SAMPLE_CAP) f.samples.splice(0, f.samples.length - SAMPLE_CAP);
    f.runs++;
    if (ev.s.stale) f.stale++;
    f.lastAt = Math.max(f.lastAt, ev.s.at);
  } else if (ev.k === "f") {
    f.fails++;
    f.lastAt = Math.max(f.lastAt, ev.at);
  } else {
    f.long++;
    f.longMs += ev.ms;
    f.longMax = Math.max(f.longMax, ev.ms);
    f.lastAt = Math.max(f.lastAt, ev.at);
  }
  return store;
}

/** Keeps the FN_CAP most recently touched functions (in place). */
export function capStore(store: Store, cap = FN_CAP): Store {
  const names = Object.keys(store.fns);
  if (names.length <= cap) return store;
  names.sort((a, b) => store.fns[b].lastAt - store.fns[a].lastAt);
  for (const n of names.slice(cap)) delete store.fns[n];
  return store;
}

// ---------------------------------------------------------------- stored form (compact, tolerant of anything)

const int = (x: number) => Math.round(x);
const nn = (x: unknown): number => (typeof x === "number" && Number.isFinite(x) && x >= 0 ? x : 0);
const nullable = (x: unknown): number | null => (typeof x === "number" && Number.isFinite(x) && x >= 0 ? x : null);

/** The JSON form: a sample is [at, ms, paint, net, open, late, stale 0/1]; a function {s, c: [runs, fails, stale, long, longMs, longMax, lastAt]}. */
export function encode(store: Store): unknown {
  const fns: Record<string, unknown> = {};
  for (const [name, f] of Object.entries(store.fns)) {
    fns[name] = {
      s: f.samples.map((s) => [int(s.at), int(s.ms), s.paint == null ? null : int(s.paint), int(s.net), s.open, s.late == null ? null : int(s.late), s.stale ? 1 : 0]),
      c: [f.runs, f.fails, f.stale, f.long, int(f.longMs), int(f.longMax), int(f.lastAt)],
    };
  }
  return { v: 1, since: int(store.since), fns };
}

/** Reads what encode wrote; anything else (older version, damaged text) gives an empty store, a damaged entry is skipped. */
export function decode(raw: unknown, now: number): Store {
  const out = emptyStore(now);
  if (!raw || typeof raw !== "object" || (raw as any).v !== 1 || typeof (raw as any).fns !== "object" || !(raw as any).fns) return out;
  out.since = nn((raw as any).since) || now;
  for (const [name, e] of Object.entries((raw as any).fns as Record<string, any>)) {
    if (!name || name === "__proto__" || !e || !Array.isArray(e.s) || !Array.isArray(e.c)) continue;
    const f = blank();
    for (const a of e.s.slice(-SAMPLE_CAP)) {
      if (!Array.isArray(a) || typeof a[1] !== "number" || !Number.isFinite(a[1]) || a[1] < 0) continue;
      f.samples.push({ at: nn(a[0]), ms: a[1], paint: nullable(a[2]), net: nn(a[3]), open: nn(a[4]), late: nullable(a[5]), stale: a[6] === 1 });
    }
    [f.runs, f.fails, f.stale, f.long, f.longMs, f.longMax, f.lastAt] = [0, 1, 2, 3, 4, 5, 6].map((i) => nn(e.c[i]));
    f.runs = Math.max(f.runs, f.samples.length);
    out.fns[name] = f;
  }
  return out;
}

// ---------------------------------------------------------------- aggregation

/** Quantile q (0…1) of ascending values, linear between neighbours; null without values. */
export function quantile(sorted: number[], q: number): number | null {
  if (!sorted.length) return null;
  const pos = Math.min(1, Math.max(0, q)) * (sorted.length - 1);
  const lo = Math.floor(pos), hi = Math.ceil(pos);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
}

const asc = (xs: number[]) => xs.slice().sort((a, b) => a - b);

export interface Summary {
  fn: string;
  runs: number;
  /** Samples behind the quantiles (≤ SAMPLE_CAP). */
  n: number;
  last: number | null;
  median: number | null;
  p90: number | null;
  worst: number | null;
  /** Median of the samples that have a paint time. */
  paint: number | null;
  /** Median time waiting on the view's requests, and its share of the summed render time of the samples (0…1). */
  net: number | null;
  netShare: number | null;
  /** Samples whose render() resolved with requests still open, and the median time until the data was complete
   *  (max(ms, late)) over those where it was seen. */
  early: number;
  complete: number | null;
  stale: number;
  fails: number;
  long: number;
  longMs: number;
  longMax: number;
  lastAt: number;
}

export function summarize(fn: string, f: FnTiming): Summary {
  const s = f.samples;
  const ms = asc(s.map((x) => x.ms));
  const total = ms.reduce((a, x) => a + x, 0);
  const early = s.filter((x) => x.open > 0);
  return {
    fn, runs: f.runs, n: s.length,
    last: s.length ? s[s.length - 1].ms : null,
    median: quantile(ms, 0.5), p90: quantile(ms, 0.9), worst: ms.length ? ms[ms.length - 1] : null,
    paint: quantile(asc(s.filter((x) => x.paint != null).map((x) => x.paint!)), 0.5),
    net: quantile(asc(s.map((x) => x.net)), 0.5),
    netShare: total > 0 ? Math.min(1, s.reduce((a, x) => a + x.net, 0) / total) : null,
    early: early.length,
    complete: quantile(asc(early.filter((x) => x.late != null).map((x) => Math.max(x.ms, x.late!))), 0.5),
    stale: f.stale, fails: f.fails, long: f.long, longMs: f.longMs, longMax: f.longMax, lastAt: f.lastAt,
  };
}

/** One row per function, slowest median first (functions without samples last, by long-task time). */
export function summarizeAll(store: Store): Summary[] {
  return Object.entries(store.fns).map(([fn, f]) => summarize(fn, f))
    .sort((a, b) => (b.median ?? -1) - (a.median ?? -1) || b.longMs - a.longMs || a.fn.localeCompare(b.fn));
}

/** Total length of the union of [start, end] intervals, clipped to [lo, hi]. */
export function unionMs(intervals: readonly (readonly [number, number])[], lo: number, hi: number): number {
  const xs = intervals.map(([a, b]) => [Math.max(a, lo), Math.min(b, hi)] as [number, number]).filter(([a, b]) => b > a)
    .sort((p, q) => p[0] - q[0]);
  let sum = 0, end = -Infinity;
  for (const [a, b] of xs) {
    if (b <= end) continue;
    sum += b - Math.max(a, end);
    end = b;
  }
  return sum;
}

export interface Span { fn: string; t0: number; /** null = still rendering */ t1: number | null }

/** The function whose render overlaps [start, end] the most (ties: the one that started last), else OTHER. `now` closes
 *  the spans still open; an open span older than OPEN_SPAN_MAX_MS is ignored. */
export function attribute(spans: readonly Span[], start: number, end: number, now: number): string {
  let best = OTHER, bestMs = 0, bestT0 = -Infinity;
  for (const s of spans) {
    if (s.t1 == null && now - s.t0 > OPEN_SPAN_MAX_MS) continue;
    const over = Math.min(end, s.t1 ?? Math.max(now, end)) - Math.max(start, s.t0);
    if (over > bestMs || (over > 0 && over === bestMs && s.t0 > bestT0)) { best = s.fn; bestMs = over; bestT0 = s.t0; }
  }
  return best;
}
