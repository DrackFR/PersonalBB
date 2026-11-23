import assert from "node:assert/strict";
import { measureRender, newRunId, traceEvent } from "../src/aitrace.ts";

const run = newRunId();
assert.match(run, /^[0-9a-f]{16}$/);
assert.notEqual(run, newRunId());
const calls: { url: string; body: any }[] = [];
globalThis.fetch = ((url: string, init: RequestInit) => {
  calls.push({ url, body: JSON.parse(String(init.body)) });
  return Promise.reject(new Error("offline"));
}) as typeof fetch;
traceEvent({ run_id: run, phase: "tools_selected", tools: ["https://host/api/prices/PETR4?key=secret", "PETR4", "ask"],
  meta: { prompt: "secret", tickers: ["PETR4"], panel_count: 4, goal: "PETR4" } });
assert.equal(calls[0].url, "/api/ai/telemetry/event");
assert.deepEqual(calls[0].body.tools, ["/api/prices", "ask"]);
assert.deepEqual(calls[0].body.meta, { panel_count: 4 });
assert.equal(measureRender(run, "workspace_restore", () => 42), 42);
assert.equal(calls[1].body.phase, "workspace_restore");
assert.ok(calls[1].body.render_ms >= 0);
assert.equal(measureRender(run, "ask", () => "ok"), "ok");
assert.equal(calls[2].body.phase, "first_useful");
const before = calls.length;
measureRender(null, "ask", () => 1);
assert.equal(calls.length, before);
globalThis.fetch = undefined as unknown as typeof fetch;
assert.doesNotThrow(() => traceEvent({ phase: "task_start" }));
await Promise.resolve();
console.log("aitrace tests passed");
