// Worker API client. Under the Vite dev server /api is proxied to the worker;
// inside a built Tauri window the page is not served by Vite, so we talk to the
// loopback worker directly.
//
// Every request has a deadline (30 s unless the caller asks otherwise) merged with the caller's AbortSignal, and
// concurrent GETs of the same URL share one fetch: each caller gets its own parsed copy, and one caller giving up
// does not cancel the others (the fetch is cancelled only when every caller has gone).
import type { ContractTag, ContractTypes } from "./contracts.gen";
import { t } from "./format";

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
    super(message);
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
  const raw = await join(shareable(req) ? sharedFlight(url, req) : flight(url, req), signal, timeoutMs);
  const body = parse(raw);
  if (!raw.ok) throw Object.assign(new ApiError(body?.error ?? `HTTP ${raw.status}`, raw.status, body?.source), { body });
  return body as T;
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
    throw new ApiError(offlineMessage(), 0, undefined, "offline");
  }
  if (!res.ok || !res.body) {
    const err = await res.json().catch(() => ({}));
    throw Object.assign(new ApiError(err?.error ?? `HTTP ${res.status}`, res.status, err?.source), { body: err });
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    buf += done ? dec.decode() : dec.decode(value, { stream: true });
    for (let i; (i = buf.indexOf("\n")) >= 0; ) {
      const line = buf.slice(0, i).trim();
      buf = buf.slice(i + 1);
      if (line) yield JSON.parse(line) as T;
    }
    if (done) break;
  }
  if (buf.trim()) yield JSON.parse(buf) as T;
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

function parse(raw: Raw): any {
  try {
    return JSON.parse(raw.text);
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
