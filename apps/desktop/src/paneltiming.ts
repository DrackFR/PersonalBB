// Panel timing recorder (logic and definitions: paneltiming-core.ts; screen: functions/ptim.ts).
// panels.ts calls ptArm / ptBegin when a panel starts to show a function, ptSettle when its render() resolved and
// ptFail when it threw; api.ts reports the view's requests through ViewHooks.request (ptRequest). A long-task
// observer credits each blocked stretch of the main thread to the function that was rendering then.
// Storage: a capped ring in localStorage under KEY, written a few seconds after the events (read, apply, write, so
// windows of the same profile add to one store). Not in sync.ts SYNC_KEYS, never sent to the worker.
// Every entry point is safe without a DOM (node tests import panels' neighbours) and never throws into the caller.
import { OPEN_SPAN_MAX_MS, applyEvent, attribute, capStore, decode, emptyStore, encode, unionMs,
         type Sample, type Span, type Store, type TimingEvent } from "./paneltiming-core";

export const KEY = "pbb.paneltiming";
const FLUSH_MS = 3_000;
/** How long a settled render waits for its paint and its open requests before the sample is stored without them. */
const SAMPLE_WAIT_MS = 30_000;
/** Finished renders kept for attribution: observer entries arrive after the task, sometimes after the render ended. */
const SPANS_KEPT = 40;

interface Run {
  fn: string;
  t0: number;
  /** A re-render that only swaps last-good copies for fresh answers (api.ts reload): no sample. */
  refresh: boolean;
  span: Span;
  /** Answered requests of the first render, as [start, end]; and the ones still awaited. */
  reqs: [number, number][];
  open: Set<{ t0: number }>;
  stale: boolean;
  /** Set at the settled point. */
  sample: Sample | null;
  painted: boolean;
  stored: boolean;
}

const now = () => performance.now();
const runs = new WeakMap<AbortSignal, Run>();
let spans: Span[] = [];
let pending: TimingEvent[] = [];
let memory: Store | null = null; // used when localStorage cannot be read or written
let timer: ReturnType<typeof setTimeout> | undefined;

// ---------------------------------------------------------------- hooks (panels.ts, api.ts)

/** The start of a show: taken before the panel binds its view. */
export function ptArm(refresh: boolean): { t0: number; refresh: boolean } {
  return { t0: now(), refresh };
}

/** The function is about to render in the view of `signal`. An abort before the settled point drops the render. */
export function ptBegin(fn: string, signal: AbortSignal, arm: { t0: number; refresh: boolean }) {
  try {
    const span: Span = { fn, t0: arm.t0, t1: null };
    const run: Run = { fn, t0: arm.t0, refresh: arm.refresh, span, reqs: [], open: new Set(), stale: false, sample: null, painted: false, stored: false };
    runs.set(signal, run);
    spans.push(span);
    prune();
    signal.addEventListener("abort", () => {
      span.t1 ??= now();
      store(run); // a settled render waiting for its paint or late answers is stored as it is; an unsettled one is not a sample
    }, { once: true });
  } catch { /* diagnostics never break a panel */ }
}

/** A request of the view starts; the returned function marks its answer (or failure). Only requests started before
 *  the settled point count (later ones are polls and clicks). */
export function ptRequest(signal: AbortSignal): (() => void) | undefined {
  const run = runs.get(signal);
  if (!run || run.refresh || run.sample || run.stored) return undefined;
  const req = { t0: now() };
  run.open.add(req);
  return () => {
    const t1 = now();
    run.open.delete(req);
    run.reqs.push([req.t0, t1]);
    const s = run.sample;
    if (!s || run.stored) return;
    s.late = Math.max(s.late ?? 0, t1 - run.t0); // it was open at the settled point
    maybeStore(run);
  };
}

/** Some answer of the view is the last good copy. */
export function ptStale(signal: AbortSignal) {
  const run = runs.get(signal);
  if (run && !run.sample) run.stale = true;
}

/** render() resolved: the sample's main figure. `errored`: what it left on screen is the error card (ui.ts showError),
 *  so the render counts as a failure, not as a sample. */
export function ptSettle(signal: AbortSignal, errored = false) {
  try {
    const run = runs.get(signal);
    if (!run || run.sample || run.stored || signal.aborted) return;
    const t1 = now();
    run.span.t1 = t1;
    if (run.refresh) { run.stored = true; return; }
    if (errored) { run.stored = true; emit({ k: "f", fn: run.fn, at: Date.now() }); return; }
    const waits = [...run.reqs, ...[...run.open].map((r) => [r.t0, t1] as [number, number])];
    run.sample = { at: Date.now(), ms: t1 - run.t0, paint: null, net: unionMs(waits, run.t0, t1), open: run.open.size, late: null, stale: run.stale };
    if (typeof requestAnimationFrame === "function" && typeof document !== "undefined" && document.visibilityState === "visible") {
      requestAnimationFrame(() => requestAnimationFrame(() => {
        if (run.stored) return;
        const t2 = now();
        run.sample!.paint = t2 - run.t0;
        run.span.t1 = t2;
        run.painted = true;
        maybeStore(run);
      }));
      const giveUp = setTimeout(() => store(run), SAMPLE_WAIT_MS); // hidden meanwhile, or an answer that never comes
      (giveUp as any).unref?.();
    } else {
      run.painted = true; // no frame to wait for (hidden window): paint stays null
      if (run.open.size) ((setTimeout(() => store(run), SAMPLE_WAIT_MS)) as any).unref?.();
      maybeStore(run);
    }
  } catch { /* diagnostics never break a panel */ }
}

/** render() threw (not an abort, not a missing pack). */
export function ptFail(signal: AbortSignal) {
  const run = runs.get(signal);
  if (!run || run.sample || run.stored) return;
  run.span.t1 = now();
  run.stored = true;
  if (!run.refresh) emit({ k: "f", fn: run.fn, at: Date.now() });
}

/** Stores the sample once its paint is known (or will not be) and the requests open at the settled point answered. */
function maybeStore(run: Run) {
  if (run.painted && !run.open.size) store(run);
}

function store(run: Run) {
  if (run.stored) return;
  run.stored = true;
  if (run.sample) emit({ k: "s", fn: run.fn, s: run.sample });
}

function prune() {
  const t = now();
  const open = spans.filter((s) => s.t1 == null && t - s.t0 <= OPEN_SPAN_MAX_MS);
  const done = spans.filter((s) => s.t1 != null).slice(-SPANS_KEPT);
  spans = [...done, ...open];
}

// ---------------------------------------------------------------- long tasks

/** The entry type observed in this window: long animation frames where the WebView has them (they include the
 *  rendering work of the frame), else long tasks, else null (nothing is recorded). */
export let longSource: "long-animation-frame" | "longtask" | null = null;

function observe() {
  try {
    if (typeof PerformanceObserver !== "function") return;
    const types = PerformanceObserver.supportedEntryTypes ?? [];
    const type = types.includes("long-animation-frame") ? "long-animation-frame" : types.includes("longtask") ? "longtask" : null;
    if (!type) return;
    new PerformanceObserver((list) => {
      const t = now();
      for (const e of list.getEntries()) {
        if (!(e.duration > 0)) continue;
        emit({ k: "l", fn: attribute(spans, e.startTime, e.startTime + e.duration, t), ms: e.duration, at: Date.now() });
      }
    }).observe({ type, buffered: true });
    longSource = type;
  } catch { /* unsupported here: no long-task figures */ }
}

// ---------------------------------------------------------------- storage

function emit(ev: TimingEvent) {
  pending.push(ev);
  if (timer !== undefined) return;
  timer = setTimeout(flush, FLUSH_MS);
  (timer as any).unref?.();
}

function read(): Store {
  if (memory) return memory;
  try {
    const raw = localStorage.getItem(KEY);
    return decode(raw ? JSON.parse(raw) : null, Date.now());
  } catch {
    return (memory = emptyStore(Date.now()));
  }
}

/** Adds the events not yet stored to what the storage holds now (other windows may have written meanwhile). */
export function flush() {
  clearTimeout(timer);
  timer = undefined;
  if (!pending.length) return;
  const s = read();
  for (const ev of pending) applyEvent(s, ev);
  pending = [];
  capStore(s);
  if (memory) return;
  try {
    localStorage.setItem(KEY, JSON.stringify(encode(s)));
  } catch {
    memory = s; // full or unavailable: this window keeps counting in memory
  }
}

/** Everything recorded so far: the stored ring plus this window's events of the last seconds. */
export function ptSnapshot(): Store {
  flush();
  return read();
}

/** Forgets everything recorded (all windows of this profile; one that has unsaved events adds them back). */
export function ptClear() {
  clearTimeout(timer);
  timer = undefined;
  pending = [];
  if (memory) { memory = emptyStore(Date.now()); return; }
  try {
    localStorage.setItem(KEY, JSON.stringify(encode(emptyStore(Date.now()))));
  } catch {
    memory = emptyStore(Date.now());
  }
}

observe();
if (typeof addEventListener === "function") {
  try {
    addEventListener("pagehide", flush);
  } catch { /* no window events here */ }
}
