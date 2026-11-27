// Worker API client. Under the Vite dev server /api is proxied to the worker;
// inside a built Tauri window the page is not served by Vite, so we talk to the
// loopback worker directly.
//
// Every request has a deadline (30 s unless the caller asks otherwise) merged with the caller's AbortSignal, and
// concurrent GETs of the same URL share one fetch: each caller gets its own parsed copy, and one caller giving up
// does not cancel the others (the fetch is cancelled only when every caller has gone).
import type { ContractTag, ContractTypes } from "./contracts.gen";
import { bilingual, t } from "./format";

export const isTauri = "__TAURI_INTERNALS__" in window || location.protocol === "tauri:" || location.hostname === "tauri.localhost";
/** The installed app, whose shell restarts the worker by itself; dev windows (Vite) start it with scripts/dev.ps1. */
const installed = isTauri && !import.meta.env?.DEV;
// A Tauri dev window (scripts/dev.ps1 desktop) is served by the slot's Vite like a browser tab: /api goes through its
// proxy to the slot's worker, never to the installed app's fixed port.
/** Fixed port of the installed app's worker. Dev/test workers (18111-18112, 18140-18159) are reached through the Vite proxy, so the UI does not know their port. */
export const INSTALLED_WORKER_PORT = 18100;
export const API_BASE = installed ? `http://127.0.0.1:${INSTALLED_WORKER_PORT}` : "";
/** "127.0.0.1:<port>" of the worker in use, or "" when unknown (dev/test windows behind the proxy). */
export const workerAddr = (): string => (API_BASE ? new URL(API_BASE).host : "");

export type ApiErrorKind = "timeout" | "offline" | "http";

export class ApiError extends Error {
  status: number;
  source?: string;
  kind: ApiErrorKind;
  /** The parsed error body of an HTTP error (extra fields such as the pack of a 424 pack_missing). */
  body?: any;

  constructor(message: string, status: number, source?: string, kind: ApiErrorKind = status === 0 ? "offline" : "http") {
    super(bilingual(message)); // worker messages come as "pt / en": show the UI language's half
    this.name = "ApiError";
    this.status = status;
    this.source = source;
    this.kind = kind;
  }
}

export interface ApiInit extends RequestInit {
  /** Milliseconds before the request fails with kind "timeout"; 0 = no deadline. Default: DEFAULT_TIMEOUT_MS. */
  timeoutMs?: number;
}

export const DEFAULT_TIMEOUT_MS = 30_000;
/** Endpoints that legitimately take longer than the default: the AI routes wait on a model (ai.py allows 600 s). */
const SLOW_ROUTES: [RegExp, number][] = [[/^\/api\/ai\//, 600_000]];

interface Raw { ok: boolean; status: number; text: string }
/** One fetch and the callers waiting on it; key is its entry in inflight, for shared GETs. */
interface Flight { raw: Promise<Raw>; ctrl: AbortController; users: number; key?: string }

/** GETs in flight, by URL. */
const inflight = new Map<string, Flight>();

export async function api<T = any>(path: string, init: ApiInit = {}): Promise<T> {
  const { timeoutMs = defaultTimeout(path), signal, ...req } = init;
  const url = API_BASE + path;
  const get = shareable(req);
  if (!get) lastMutation = Date.now(); // a write may change any GET answer: no cache reuse across it
  const view = get && signal ? views.get(signal) : undefined;
  const raw = view ? await timedView(view, viewGet(url, req, signal!, timeoutMs, view))
    : await attempt(url, req, signal, timeoutMs, get);
  return answer<T>(raw);
}

function answer<T>(raw: Raw): T {
  const body = parse(raw);
  if (!raw.ok) throw Object.assign(new ApiError(body?.error ?? `HTTP ${raw.status}`, raw.status, body?.source), { body });
  return body as T;
}

/** One request (a shared flight for plain GETs), recorded in the connection health below. */
async function attempt(url: string, req: RequestInit, signal: AbortSignal | null | undefined, timeoutMs: number, get: boolean): Promise<Raw> {
  const t0 = Date.now();
  try {
    const raw = await join(get ? sharedFlight(url, req) : flight(url, req), signal, timeoutMs);
    const slow = timeoutMs > 0 && timeoutMs <= DEFAULT_TIMEOUT_MS && Date.now() - t0 > SLOW_MS;
    record(raw.status >= 500 || slow, false);
    return raw;
  } catch (e) {
    if (e instanceof ApiError) record(true, e.kind === "offline");
    throw e;
  }
}

// ---------------------------------------------------------------- panel resilience (retry, last good answer)
// A panel binds its View's AbortSignal (bindView); plain GETs made with that signal then
//  - are retried once after a timeout, an unreachable worker or a 5xx (never a 4xx or an abort);
//  - fall back to the last good answer of the same URL (kept below) when they still fail, and the panel is told
//    (hooks.stale) so it can show a stale badge instead of an error;
//  - during the first render, when the answer is slower than STALE_AFTER_MS and a last good answer exists, resolve
//    with it at once; when every such request has its fresh answer, hooks.reload() re-renders the panel, whose
//    requests then reuse those answers (reuseMs) instead of fetching again.
// Requests without a bound signal (status bar, ribbon, tests) behave exactly as before.

export interface ViewHooks {
  /** Some answer shown is the last good copy (savedAt: when it was fetched; error: why the fresh one failed), or
   *  null when every such answer has been refreshed. */
  stale(info: { savedAt: number; error?: string } | null): void;
  /** Fresh answers arrived for the last-good copies served while slow: re-render to show them. */
  reload(): void;
  /** A request of the view starts; the returned function is called when it has its answer or failed (paneltiming.ts). */
  request?(): (() => void) | undefined;
}
interface ViewState { hooks: ViewHooks; reuseMs: number; settled: boolean; waiting: number; stale: Map<string, { savedAt: number; error?: string }> }
const views = new WeakMap<AbortSignal, ViewState>();

/** Opt the requests made with `signal` into retry + last-good fallback (see above). */
export function bindView(signal: AbortSignal, hooks: ViewHooks, opts: { reuseMs?: number } = {}) {
  views.set(signal, { hooks, reuseMs: opts.reuseMs ?? 0, settled: false, waiting: 0, stale: new Map() });
}
/** The panel's first render finished: later requests (polls, clicks) no longer resolve early with the cached copy. */
export function viewSettled(signal: AbortSignal) {
  const v = views.get(signal);
  if (v) { v.settled = true; v.reuseMs = 0; }
}

async function timedView(v: ViewState, p: Promise<Raw>): Promise<Raw> {
  const done = v.hooks.request?.();
  try { return await p; } finally { done?.(); }
}

const STALE_AFTER_MS = 2_500;
const RETRY_DELAY_MS = 800;
const CACHE_MAX = 150;
const CACHE_ENTRY_MAX_CHARS = 2_000_000;
/** Last good (2xx) answer of a GET made by a panel, by URL; insertion order = least recently stored first. */
const lastGood = new Map<string, { text: string; status: number; at: number }>();
let lastMutation = 0;

function keep(url: string, raw: Raw) {
  if (!raw.ok || raw.text.length > CACHE_ENTRY_MAX_CHARS) return;
  lastGood.delete(url);
  lastGood.set(url, { text: raw.text, status: raw.status, at: Date.now() });
  if (lastGood.size > CACHE_MAX) lastGood.delete(lastGood.keys().next().value!);
}

const transient = (e: unknown) => e instanceof ApiError && (e.kind !== "http" || e.status >= 500);

async function viewGet(url: string, req: RequestInit, signal: AbortSignal, timeoutMs: number, v: ViewState): Promise<Raw> {
  const hit = lastGood.get(url);
  if (hit && v.reuseMs && hit.at > lastMutation && Date.now() - hit.at < v.reuseMs) return { ok: true, status: hit.status, text: hit.text };
  const once = async () => {
    const raw = await attempt(url, req, signal, timeoutMs, true);
    if (raw.status >= 500) throw Object.assign(new ApiError(parse(raw)?.error ?? `HTTP ${raw.status}`, raw.status), { raw });
    return raw;
  };
  const fresh = once().catch(async (e) => {
    if (!transient(e) || signal.aborted) throw e;
    await sleep(RETRY_DELAY_MS, signal);
    return once();
  });
  const fallback = (e: unknown): Raw => {
    if (!hit || !transient(e) || signal.aborted) {
      if ((e as any)?.raw) return (e as any).raw; // a 5xx keeps its own message and body
      throw e;
    }
    markStale(v, url, { savedAt: hit.at, error: (e as Error).message });
    return { ok: true, status: hit.status, text: hit.text };
  };
  const fetched = fresh.then((raw) => { keep(url, raw); clearStale(v, url); return raw; });
  if (!hit || v.settled) return fetched.catch(fallback);
  // First render with a last good copy: whichever comes first, the fresh answer or STALE_AFTER_MS.
  let timer: ReturnType<typeof setTimeout> | undefined;
  const early = new Promise<"early">((r) => { timer = setTimeout(() => r("early"), STALE_AFTER_MS); });
  const first = await Promise.race([fetched.then((raw) => raw, (e) => ({ e })), early]);
  clearTimeout(timer);
  if (first !== "early") {
    if ("e" in first) return fallback(first.e);
    return first;
  }
  markStale(v, url, { savedAt: hit.at });
  v.waiting++;
  fetched.then(() => {
    if (--v.waiting === 0 && !signal.aborted) v.hooks.reload();
  }, (e) => {
    v.waiting--;
    if (e?.name !== "AbortError" && !signal.aborted) markStale(v, url, { savedAt: hit.at, error: (e as Error)?.message });
  });
  return { ok: true, status: hit.status, text: hit.text };
}

function markStale(v: ViewState, url: string, info: { savedAt: number; error?: string }) {
  v.stale.set(url, info);
  const oldest = [...v.stale.values()].reduce((a, b) => (b.savedAt < a.savedAt ? b : a));
  v.hooks.stale({ savedAt: oldest.savedAt, error: info.error ?? oldest.error });
}

function clearStale(v: ViewState, url: string) {
  if (!v.stale.delete(url) || v.waiting) return;
  if (!v.stale.size) v.hooks.stale(null);
}

// ---------------------------------------------------------------- connection health (status bar dot)
// Every request's outcome over the last minute: "down" while the latest one could not reach the worker; "degraded"
// after 2+ failures (timeouts, 5xx, unreachable) or slow answers in the window, or a recent failure with fewer than
// 3 good answers since; "ok" otherwise. Aborts and 4xx are not failures (the worker answered).

export type LinkHealth = "ok" | "degraded" | "down";
const SLOW_MS = 10_000;
const HEALTH_WINDOW_MS = 60_000;
const outcomes: { at: number; bad: boolean; down: boolean }[] = [];
let healthNow: LinkHealth = "ok";
let healthTimer: ReturnType<typeof setTimeout> | undefined;
const healthListeners = new Set<(h: LinkHealth) => void>();

/** Current link health and the failures counted in the last minute. */
export function linkHealth(): { state: LinkHealth; failures: number } {
  return { state: healthNow, failures: outcomes.filter((o) => o.bad).length };
}
/** Called whenever the link health changes. */
export function onLinkHealth(fn: (h: LinkHealth) => void): () => void {
  healthListeners.add(fn);
  return () => healthListeners.delete(fn);
}

function record(bad: boolean, down: boolean) {
  outcomes.push({ at: Date.now(), bad, down });
  if (outcomes.length > 200) outcomes.splice(0, outcomes.length - 200);
  updateHealth();
}

function updateHealth() {
  const now = Date.now();
  while (outcomes.length && now - outcomes[0].at > HEALTH_WINDOW_MS) outcomes.shift();
  const last = outcomes[outcomes.length - 1];
  const bad = outcomes.filter((o) => o.bad).length;
  let lastBad = -1;
  for (let i = outcomes.length - 1; i >= 0; i--) if (outcomes[i].bad) { lastBad = i; break; }
  const goodSince = lastBad < 0 ? 0 : outcomes.length - 1 - lastBad;
  const next: LinkHealth = last?.down ? "down" : bad >= 2 || (lastBad >= 0 && goodSince < 3) ? "degraded" : "ok";
  clearTimeout(healthTimer);
  if (bad) (healthTimer = setTimeout(updateHealth, 10_000) as any).unref?.(); // failures age out of the window (unref: node tests)
  if (next === healthNow) return;
  healthNow = next;
  healthListeners.forEach((fn) => { try { fn(next); } catch { /* a listener's bug is not the link's */ } });
}

export const post = <T = any>(path: string, body: unknown, headers: Record<string, string> = {}, init: ApiInit = {}) =>
  api<T>(path, {
    ...init,
    method: "POST",
    body: body instanceof ArrayBuffer ? body : JSON.stringify(body),
    headers: { "Content-Type": body instanceof ArrayBuffer ? "application/octet-stream" : "application/json", ...headers },
  });

/** POST whose answer is a stream of NDJSON events (ASK, SEAR): yields each parsed line as it arrives. No deadline (a
 *  model answer may run for minutes): the caller's signal stops it, and the rejection is then an AbortError, as with
 *  fetch. An HTTP error throws ApiError with the worker's message; a worker that cannot be reached, kind "offline". */
export async function* apiStream<T = any>(path: string, body: unknown, init: { signal?: AbortSignal } = {}): AsyncGenerator<T> {
  let res: Response;
  try {
    res = await fetch(API_BASE + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: init.signal });
  } catch (e) {
    if (init.signal?.aborted || (e as Error)?.name === "AbortError") throw e;
    record(true, true);
    throw new ApiError(offlineMessage(), 0, undefined, "offline");
  }
  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => "");
    if (res.status >= 500 && !isJson(text)) { // the dev proxy's answer when the worker is down (see fetchRaw)
      record(true, true);
      throw new ApiError(offlineMessage(), 0, undefined, "offline");
    }
    record(res.status >= 500, false);
    const err = isJson(text) ? fromJson(text) ?? {} : {};
    throw Object.assign(new ApiError(err?.error ?? `HTTP ${res.status}`, res.status, err?.source), { body: err });
  }
  record(false, false);
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    buf += done ? dec.decode() : dec.decode(value, { stream: true });
    for (let i; (i = buf.indexOf("\n")) >= 0; ) {
      const line = buf.slice(0, i).trim();
      buf = buf.slice(i + 1);
      if (line) yield fromJson(line) as T;
    }
    if (done) break;
  }
  if (buf.trim()) yield fromJson(buf) as T;
}

export const qs = (o: Record<string, string | number | undefined | null>) =>
  Object.entries(o)
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
    .join("&");

function defaultTimeout(path: string): number {
  return SLOW_ROUTES.find(([re]) => re.test(path))?.[1] ?? DEFAULT_TIMEOUT_MS;
}

/** Plain GETs only: a request with a body or its own headers may not mean the same thing as another one. */
function shareable(req: RequestInit): boolean {
  return (req.method ?? "GET").toUpperCase() === "GET" && req.body == null && req.headers == null;
}

function flight(url: string, req: RequestInit, busyRetries = 0): Flight {
  const ctrl = new AbortController();
  return { ctrl, users: 0, raw: fetchRaw(url, { ...req, signal: ctrl.signal }, busyRetries) };
}

function sharedFlight(url: string, req: RequestInit): Flight {
  const hit = inflight.get(url);
  if (hit) return hit;
  const f = { ...flight(url, req, 1), key: url }; // a plain GET is safe to repeat once when the worker is busy
  inflight.set(url, f);
  f.raw.then(() => forget(f), () => forget(f));
  return f;
}

function forget(f: Flight) {
  if (f.key && inflight.get(f.key) === f) inflight.delete(f.key);
}

/** Waits for a flight on behalf of one caller; the last caller to leave cancels it (a no-op once it has finished). */
async function join(f: Flight, signal: AbortSignal | null | undefined, timeoutMs: number): Promise<Raw> {
  f.users++;
  try {
    return await within(f.raw, signal, timeoutMs);
  } finally {
    if (--f.users === 0) {
      forget(f); // before the abort settles, so a new caller starts a fresh fetch
      f.ctrl.abort();
    }
  }
}

/** p, unless the caller's signal aborts first (rejects with its reason, as fetch does) or the deadline passes. */
function within<T>(p: Promise<T>, signal: AbortSignal | null | undefined, timeoutMs: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const done = () => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
    };
    const onAbort = () => {
      done();
      reject(signal!.reason ?? new DOMException("The operation was aborted.", "AbortError"));
    };
    if (signal?.aborted) return onAbort();
    signal?.addEventListener("abort", onAbort, { once: true });
    if (timeoutMs > 0) timer = setTimeout(() => { done(); reject(timeoutError(timeoutMs)); }, timeoutMs);
    p.then((v) => { done(); resolve(v); }, (e) => { done(); reject(e); });
  });
}

/** Longest wait the client accepts before repeating a GET the worker refused as busy. */
const BUSY_RETRY_MAX_MS = 5_000;

/** Milliseconds to wait before one more try, when the body is the worker's "busy" answer (503 with
 *  {busy: true, retry_after: seconds}: a full request lane or download cap, docs/admission.md) and the wait is short;
 *  null otherwise. The body carries the hint because a cross-origin page cannot read the Retry-After header. */
function busyWaitMs(status: number, text: string): number | null {
  if (status !== 503) return null; // a 429 is a quota (queued jobs): repeating at once would not help
  try {
    const b = JSON.parse(text);
    const ms = b?.busy === true ? Number(b.retry_after) * 1000 : NaN;
    return Number.isFinite(ms) && ms >= 0 && ms <= BUSY_RETRY_MAX_MS ? ms : null;
  } catch {
    return null;
  }
}

/** Resolves after ms; rejects like fetch does when the signal aborts first. */
function sleep(ms: number, signal?: AbortSignal | null): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(signal!.reason ?? new DOMException("The operation was aborted.", "AbortError")); };
    const timer = setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, ms);
    if (signal?.aborted) abort();
    else signal?.addEventListener("abort", abort, { once: true });
  });
}

async function fetchRaw(url: string, req: RequestInit, busyRetries = 0): Promise<Raw> {
  let res: Response;
  try {
    res = await fetch(url, req);
  } catch (e) {
    // A cancelled request is not a worker outage.
    if (req.signal?.aborted || (e as Error)?.name === "AbortError") throw e;
    throw new ApiError(offlineMessage(), 0, undefined, "offline");
  }
  let text = "";
  try {
    text = await res.text();
  } catch (e) {
    if (req.signal?.aborted) throw e; // body cut short by a cancelled request: not a response to show
  }
  // The worker always answers JSON. A 5xx without a JSON body comes from something in front of it (the dev server's
  // proxy, a gateway) when the worker is down: report it as unreachable, not as a bare "HTTP 500".
  if (res.status >= 500 && !isJson(text)) throw new ApiError(offlineMessage(), 0, undefined, "offline");
  const wait = busyRetries > 0 ? busyWaitMs(res.status, text) : null;
  if (wait !== null) {
    await sleep(wait, req.signal); // the caller's deadline keeps running; the last caller leaving aborts the wait
    return fetchRaw(url, req, busyRetries - 1);
  }
  return { ok: res.ok, status: res.status, text };
}

/** GET of a contracted route (docs/contracts.md), typed by its contract tag (types generated from the worker's
 *  declarations into contracts.gen.ts). */
export async function apiContract<K extends ContractTag>(tag: K, path: string, init: ApiInit = {}): Promise<ContractTypes[K]> {
  return checkContract(tag, await api(path, init));
}

/** C12 (docs/manifests.md): the execution manifests a panel declared with View.setExport(fn, { manifests }) — the
 *  answer(s) its exported table comes from; SNAP sends exactly these (none: the snapshot says complete=false). */
export const exportManifests = (o?: { manifests?: unknown[] }): unknown[] =>
  (o?.manifests ?? []).filter((m: any) => m?.schema === "personalbb.manifest/1");

const contractWarned = new Set<string>();

/** The body as its contract type. Warns once per tag and issue when the worker answered another contract (an older
 *  worker, a version bump) or flagged a degraded response (contract_violation): the panel still renders, so callers
 *  read `metadata` with `?.`. */
export function checkContract<K extends ContractTag>(tag: K, body: any): ContractTypes[K] {
  const got = body?.contract;
  const issue = got !== tag ? `answered ${got ?? "without a contract"}`
    : body.contract_violation ? `degraded: ${(body.contract_violation.errors ?? []).slice(0, 3).join("; ")}` : "";
  if (issue && !contractWarned.has(`${tag} ${issue}`)) {
    contractWarned.add(`${tag} ${issue}`);
    console.warn(`[contract] ${tag} ${issue}`);
  }
  return body;
}

function isJson(text: string): boolean {
  try {
    JSON.parse(text);
    return true;
  } catch {
    return false;
  }
}

/** JSON.parse that puts every "error" string of the answer (an error body, a row's or an item's error) in the UI
 *  language: the worker writes them as "pt / en" (format.ts bilingual). The reviver runs only when there is one. */
export function fromJson(text: string): any {
  return text.includes('"error"')
    ? JSON.parse(text, (k, v) => (k === "error" && typeof v === "string" ? bilingual(v) : v))
    : JSON.parse(text);
}

function parse(raw: Raw): any {
  try {
    return fromJson(raw.text);
  } catch {
    return { error: `HTTP ${raw.status}` };
  }
}

function offlineMessage(): string {
  return installed
    ? t("O serviço de dados está reiniciando… tente de novo em instantes.", "The data service is restarting… try again in a moment.")
    : t("Worker indisponível — inicie com scripts/dev.ps1 worker", "Worker unavailable — start it with scripts/dev.ps1 worker");
}

function timeoutError(ms: number): ApiError {
  const s = Math.round(ms / 1000);
  return new ApiError(t(`O serviço de dados não respondeu em ${s} s — tente de novo.`, `The data service did not answer within ${s} s — try again.`),
    0, undefined, "timeout");
}
