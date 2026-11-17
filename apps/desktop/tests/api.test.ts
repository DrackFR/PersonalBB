// Worker API client: deadlines, cancellation, shared GETs, error kinds. Run: pnpm test.
import assert from "node:assert/strict";

type Call = { url: string; init: RequestInit; resolve: (r: Response) => void; reject: (e: unknown) => void };
const calls: Call[] = [];
/** A fetch the test answers by hand; like the real one it rejects with an AbortError when its signal aborts. */
globalThis.fetch = ((url: string, init: RequestInit = {}) => new Promise<Response>((resolve, reject) => {
  calls.push({ url, init, resolve, reject });
  init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")), { once: true });
})) as typeof fetch;
const g = globalThis as any;
g.window = globalThis;
g.location = new URL("http://127.0.0.1:1420/");

const dev = await import("../src/api.ts");
g.__TAURI_INTERNALS__ = {};
const tauri = await import("../src/api.ts?installed");
delete g.__TAURI_INTERNALS__;
const { api, post, ApiError, fromJson } = dev;
const { bilingual } = await import("../src/format.ts");

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const tick = () => new Promise((r) => setTimeout(r, 0));
const last = () => calls[calls.length - 1];

let n = 0;
const ok = async (name: string, f: () => Promise<void>) => { calls.length = 0; await f(); n++; console.log("ok -", name); };

await ok("a response is parsed and returned", async () => {
  const p = api("/api/x");
  last().resolve(json({ a: 1 }));
  assert.deepEqual(await p, { a: 1 });
  assert.equal(last().url, "/api/x");
});

await ok("a slow request fails with kind timeout and cancels the fetch", async () => {
  const p = api("/api/slow", { timeoutMs: 20 });
  const err = await p.catch((e) => e);
  assert.ok(err instanceof ApiError);
  assert.equal(err.kind, "timeout");
  assert.equal(err.status, 0);
  assert.notEqual(err.name, "AbortError"); // panels hide AbortErrors: a timeout must be shown
  assert.equal(calls[0].init.signal?.aborted, true);
});

await ok("timeoutMs 0 disables the deadline", async () => {
  const p = api("/api/long", { timeoutMs: 0 });
  await new Promise((r) => setTimeout(r, 30));
  last().resolve(json({ done: true }));
  assert.deepEqual(await p, { done: true });
});

await ok("the caller's signal cancels its request with an AbortError", async () => {
  const ctrl = new AbortController();
  const p = api("/api/y", { signal: ctrl.signal });
  ctrl.abort();
  const err = await p.catch((e) => e);
  assert.equal(err.name, "AbortError");
  assert.ok(!(err instanceof ApiError));
  assert.equal(calls[0].init.signal?.aborted, true);
});

await ok("an already aborted signal rejects at once", async () => {
  const err = await api("/api/y", { signal: AbortSignal.abort() }).catch((e) => e);
  assert.equal(err.name, "AbortError");
});

await ok("concurrent GETs of one URL share a fetch and each get their own copy", async () => {
  const a = api("/api/same"), b = api("/api/same");
  assert.equal(calls.length, 1);
  last().resolve(json({ rows: [1, 2] }));
  const [ra, rb] = await Promise.all([a, b]);
  assert.deepEqual(ra, rb);
  assert.notEqual(ra, rb);
  ra.rows.push(3);
  assert.deepEqual(rb.rows, [1, 2]);
});

await ok("one caller aborting does not cancel the others", async () => {
  const ctrl = new AbortController();
  const a = api("/api/shared", { signal: ctrl.signal }), b = api("/api/shared");
  ctrl.abort();
  assert.equal((await a.catch((e) => e)).name, "AbortError");
  assert.equal(calls[0].init.signal?.aborted, false);
  calls[0].resolve(json({ v: 1 }));
  assert.deepEqual(await b, { v: 1 });
});

await ok("when every caller has gone the fetch is cancelled and the next GET starts afresh", async () => {
  const c1 = new AbortController(), c2 = new AbortController();
  const a = api("/api/gone", { signal: c1.signal }), b = api("/api/gone", { signal: c2.signal });
  c1.abort();
  c2.abort();
  await Promise.allSettled([a, b]);
  assert.equal(calls[0].init.signal?.aborted, true);
  const c = api("/api/gone");
  assert.equal(calls.length, 2);
  calls[1].resolve(json({ fresh: true }));
  assert.deepEqual(await c, { fresh: true });
});

await ok("finished GETs are not cached", async () => {
  const a = api("/api/z");
  last().resolve(json(1));
  await a;
  const b = api("/api/z");
  assert.equal(calls.length, 2);
  last().resolve(json(2));
  assert.equal(await b, 2);
});

await ok("POSTs and GETs with their own headers are never shared", async () => {
  const p1 = post("/api/p", { a: 1 }), p2 = post("/api/p", { a: 1 });
  const h1 = api("/api/h", { headers: { "X-A": "1" } }), h2 = api("/api/h", { headers: { "X-A": "2" } });
  assert.equal(calls.length, 4);
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.body, JSON.stringify({ a: 1 }));
  calls.forEach((c, i) => c.resolve(json(i)));
  assert.deepEqual(await Promise.all([p1, p2, h1, h2]), [0, 1, 2, 3]);
});

await ok("post accepts a deadline", async () => {
  const err = await post("/api/p", {}, {}, { timeoutMs: 10 }).catch((e) => e);
  assert.equal(err.kind, "timeout");
});

await ok("HTTP errors carry kind http, the status, the worker's message and source", async () => {
  const p = api("/api/bad");
  last().resolve(json({ error: "sem dados", source: "B3" }, 502));
  const err = await p.catch((e) => e);
  assert.equal(err.kind, "http");
  assert.equal(err.status, 502);
  assert.equal(err.message, "sem dados");
  assert.equal(err.source, "B3");
});

await ok("a body that is not JSON reports the HTTP status", async () => {
  const p = api("/api/html");
  last().resolve(new Response("<html>", { status: 404 }));
  const err = await p.catch((e) => e);
  assert.equal(err.message, "HTTP 404");
});

await ok("a 5xx that is not JSON (the dev proxy with the worker down) is an unreachable worker, not 'HTTP 500'", async () => {
  const p = api("/api/proxy-down");
  last().resolve(new Response("", { status: 500 }));
  const err = await p.catch((e) => e);
  assert.equal(err.kind, "offline");
  assert.equal(err.status, 0);
  assert.ok(!/HTTP 500/.test(err.message));
});

await ok("worker messages in the 'pt / en' convention show the UI language's half, keeping a source prefix", async () => {
  assert.equal(bilingual("escreva uma pergunta / type a question", "pt"), "escreva uma pergunta");
  assert.equal(bilingual("escreva uma pergunta / type a question", "en"), "type a question");
  assert.equal(bilingual("SEC EDGAR: defina seu contato / set your contact", "en"), "SEC EDGAR: set your contact");
  assert.equal(bilingual("BRL / USD", "en"), "BRL / USD");
  assert.equal(bilingual("sem dados", "en"), "sem dados");
  assert.deepEqual(fromJson('{"rows":[{"error":"sem preços / no prices"}]}'), { rows: [{ error: "sem preços" }] });
});

await ok("an unreachable worker is kind offline; dev windows point at dev.ps1", async () => {
  const p = api("/api/off");
  last().reject(new TypeError("Failed to fetch"));
  const err = await p.catch((e) => e);
  assert.equal(err.kind, "offline");
  assert.equal(err.status, 0);
  assert.match(err.message, /dev\.ps1/);
});

await ok("the installed app says the data service is restarting, without dev.ps1", async () => {
  assert.equal(tauri.API_BASE, "http://127.0.0.1:18100");
  const p = tauri.api("/api/off");
  last().reject(new TypeError("Failed to fetch"));
  const err = await p.catch((e) => e);
  assert.equal(err.kind, "offline");
  assert.match(err.message, /reiniciando/);
  assert.doesNotMatch(err.message, /dev\.ps1/);
});

// C13 (docs/admission.md): a saturated worker answers 503 {busy, retry_after}; a job quota answers 429.
const busy = (retry_after: number, status = 503) =>
  json({ error: "servidor ocupado — tente de novo em 2 s / server busy — try again in 2 s", busy: true, lane: "general", retry_after }, status);
const until = async (cond: () => boolean) => { for (let i = 0; i < 200 && !cond(); i++) await new Promise((r) => setTimeout(r, 5)); };

await ok("a busy worker (503) is retried once for a plain GET, after the wait it asked for", async () => {
  const p = api("/api/busy-once");
  calls[0].resolve(busy(0.02));
  await until(() => calls.length === 2);
  assert.equal(calls.length, 2);
  assert.equal(calls[1].url, "/api/busy-once");
  calls[1].resolve(json({ rows: 3 }));
  assert.deepEqual(await p, { rows: 3 });
});

await ok("still busy after the retry: the worker's message, status 503, no third try", async () => {
  const p = api("/api/busy-twice");
  calls[0].resolve(busy(0.02));
  await until(() => calls.length === 2);
  calls[1].resolve(busy(0.02));
  const err = await p.catch((e) => e);
  assert.ok(err instanceof ApiError);
  assert.equal(err.status, 503);
  assert.equal(err.kind, "http");
  assert.match(err.message, /servidor ocupado/); // "pt / en": the UI language's half (pt in tests)
  assert.equal(err.body.retry_after, 0.02);
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(calls.length, 2);
});

await ok("no retry for a POST, a 429 quota, a long wait or a 503 that is not the busy answer", async () => {
  const a = post("/api/algo/run", { id: "u:x" });
  calls[0].resolve(busy(0.02));
  assert.equal((await a.catch((e) => e)).status, 503);
  const b = api("/api/quota");
  calls[1].resolve(busy(0.02, 429));
  const quota = await b.catch((e) => e);
  assert.equal(quota.status, 429);
  assert.equal(quota.body.busy, true);
  const c = api("/api/long-wait");
  calls[2].resolve(busy(60));
  assert.equal((await c.catch((e) => e)).status, 503);
  const d = api("/api/down");
  calls[3].resolve(json({ error: "upstream" }, 503));
  assert.equal((await d.catch((e) => e)).message, "upstream");
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(calls.length, 4);
});

await ok("the deadline and the caller's signal still end a request that is waiting to retry", async () => {
  const p = api("/api/busy-slow", { timeoutMs: 30 });
  calls[0].resolve(busy(4));
  const err = await p.catch((e) => e);
  assert.equal(err.kind, "timeout");
  const ctrl = new AbortController();
  const q = api("/api/busy-cancel", { signal: ctrl.signal });
  calls[1].resolve(busy(4));
  await tick();
  ctrl.abort();
  assert.equal((await q.catch((e) => e)).name, "AbortError");
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(calls.length, 2); // neither waited out its 4 s to fetch again
});

await ok("ApiError keeps its two-argument form (status 0 = offline)", async () => {
  assert.equal(new ApiError("x", 0).kind, "offline");
  assert.equal(new ApiError("x", 404).kind, "http");
});

await ok("apiStream yields each NDJSON event, across chunk boundaries and without a final newline", async () => {
  const enc = new TextEncoder();
  const chunks = ['{"type":"text","delta":"a"}\n{"type":"te', 'xt","delta":"é"}\n\n', '{"type":"done"}'];
  const body = new ReadableStream<Uint8Array>({ start(c) { for (const x of chunks) c.enqueue(enc.encode(x)); c.close(); } });
  const it = dev.apiStream("/api/ai/ask", { text: "q" });
  const first = it.next();
  await tick();
  assert.equal(last().url, "/api/ai/ask");
  assert.equal(last().init.method, "POST");
  assert.equal(last().init.body, JSON.stringify({ text: "q" }));
  last().resolve(new Response(body, { status: 200 }));
  const got = [(await first).value];
  for await (const ev of it) got.push(ev);
  assert.deepEqual(got, [{ type: "text", delta: "a" }, { type: "text", delta: "é" }, { type: "done" }]);
});

await ok("apiStream: an HTTP error carries the worker's message; an abort stays an AbortError; no worker is offline", async () => {
  const p = dev.apiStream("/api/ai/ask", {}).next();
  await tick();
  last().resolve(json({ error: "teto diário atingido" }, 402));
  const err = await p.catch((e) => e);
  assert.ok(err instanceof ApiError);
  assert.equal(err.message, "teto diário atingido");
  assert.equal(err.status, 402);

  const ctrl = new AbortController();
  const q = dev.apiStream("/api/ai/ask", {}, { signal: ctrl.signal }).next();
  await tick();
  ctrl.abort();
  assert.equal((await q.catch((e) => e)).name, "AbortError");

  const r = dev.apiStream("/api/ai/ask", {}).next();
  await tick();
  last().reject(new TypeError("Failed to fetch"));
  assert.equal((await r.catch((e) => e)).kind, "offline");
});

// Panel resilience (bindView): retry once, last good answer, link health.
const hooks = () => {
  const log: { stale: any[]; reloads: number } = { stale: [], reloads: 0 };
  return { log, h: { stale: (i: any) => log.stale.push(i), reload: () => { log.reloads++; } } };
};

await ok("a bound GET is retried once after a 5xx, never after a 4xx", async () => {
  const ctrl = new AbortController();
  const { h } = hooks();
  dev.bindView(ctrl.signal, h);
  const p = api("/api/r5", { signal: ctrl.signal });
  calls[0].resolve(json({ error: "boom" }, 500));
  await until(() => calls.length === 2);
  calls[1].resolve(json({ ok: 1 }));
  assert.deepEqual(await p, { ok: 1 });
  const q = api("/api/r4", { signal: ctrl.signal });
  calls[2].resolve(json({ error: "nope" }, 404));
  assert.equal((await q.catch((e) => e)).status, 404);
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(calls.length, 3);
});

await ok("a bound GET that still fails serves the last good answer and marks the panel stale", async () => {
  const c1 = new AbortController();
  dev.bindView(c1.signal, hooks().h);
  const a = api("/api/lg", { signal: c1.signal });
  calls[0].resolve(json({ v: 1 }));
  assert.deepEqual(await a, { v: 1 });
  const c2 = new AbortController();
  const { log, h } = hooks();
  dev.bindView(c2.signal, h);
  dev.viewSettled(c2.signal);
  const b = api("/api/lg", { signal: c2.signal });
  calls[1].reject(new TypeError("Failed to fetch"));
  await until(() => calls.length === 3);
  calls[2].resolve(json({ error: "x" }, 502));
  assert.deepEqual(await b, { v: 1 });
  assert.equal(log.stale.length, 1);
  assert.equal(log.stale[0].error, "x");
  // without a last good copy the error is thrown, with its message
  const c = api("/api/lg-none", { signal: c2.signal });
  calls[3].resolve(json({ error: "y" }, 500));
  await until(() => calls.length === 5);
  calls[4].resolve(json({ error: "y" }, 500));
  assert.equal((await c.catch((e) => e)).message, "y");
});

await ok("first render: a slow GET with a last good copy resolves with it, then reload() once the fresh one is in", async () => {
  const c1 = new AbortController();
  dev.bindView(c1.signal, hooks().h);
  const a = api("/api/slowlg", { signal: c1.signal });
  calls[0].resolve(json({ v: "old" }));
  await a;
  const c2 = new AbortController();
  const { log, h } = hooks();
  dev.bindView(c2.signal, h);
  const b = api("/api/slowlg", { signal: c2.signal });
  assert.deepEqual(await b, { v: "old" }); // after STALE_AFTER_MS
  assert.equal(log.stale.length, 1);
  assert.equal(log.reloads, 0);
  calls[1].resolve(json({ v: "new" }));
  await until(() => log.reloads === 1);
  assert.equal(log.reloads, 1);
  // the re-render reuses the fresh answer without fetching
  const c3 = new AbortController();
  dev.bindView(c3.signal, hooks().h, { reuseMs: 15_000 });
  assert.deepEqual(await api("/api/slowlg", { signal: c3.signal }), { v: "new" });
  assert.equal(calls.length, 2);
});

await ok("an unbound GET is not retried and does not use the last good answer", async () => {
  const p = api("/api/lg");
  calls[0].resolve(json({ error: "z" }, 500));
  assert.equal((await p.catch((e) => e)).message, "z");
  assert.equal(calls.length, 1);
});

await ok("link health: unreachable is down, failures degrade, good answers recover", async () => {
  const off = api("/api/h1");
  calls[0].reject(new TypeError("Failed to fetch"));
  await off.catch(() => {});
  assert.equal(dev.linkHealth().state, "down");
  for (let i = 0; i < 4; i++) { const p = api(`/api/h-ok${i}`); last().resolve(json({})); await p; }
  assert.equal(dev.linkHealth().state, "degraded"); // still failures in the last minute
  assert.ok(dev.linkHealth().failures >= 1);
});

await tick();
console.log(`${n} passed`);
