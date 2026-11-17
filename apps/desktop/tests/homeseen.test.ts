// "Since you were last here" (homeseen.ts): the mark HOME's alerts card passes to the worker. Run: pnpm test.
import assert from "node:assert/strict";

class Store {
  m = new Map<string, string>();
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null; }
  setItem(k: string, v: string) { this.m.set(k, String(v)); }
  removeItem(k: string) { this.m.delete(k); }
}
const g = globalThis as any;
const local = new Store();
g.localStorage = local;
let session = new Store();
Object.defineProperty(g, "sessionStorage", { get: () => session, configurable: true });
g.window = globalThis;
const beats: { fn: () => void; ms: number }[] = [];
const events: string[] = [];
g.setInterval = (fn: () => void, ms: number) => { beats.push({ fn, ms }); return 0; };
g.addEventListener = (name: string) => { events.push(name); };
g.document = { addEventListener: (name: string) => { events.push(`doc:${name}`); }, visibilityState: "visible" };

let n = 0;
const ok = async (name: string, f: () => Promise<void>) => { await f(); n++; console.log("ok -", name); };
let fresh = 0;
/** A fresh evaluation of the module = a window load (the module computes its mark once, at import). */
const load = () => import(`../src/homeseen.ts?load${++fresh}`) as Promise<typeof import("../src/homeseen.ts")>;
const LAST = "pbb.home.lastSeen";
const SESSION = "pbb.home.since";

await ok("the first launch has no mark: the worker's default (24 h) applies", async () => {
  const m = await load();
  assert.equal(m.sinceSeen(), null);
  assert.equal(session.getItem(SESSION), "");
});

await ok("a new launch takes the time the app was last open", async () => {
  session = new Store();
  local.setItem(LAST, JSON.stringify("2026-11-16T21:00:00.000Z"));
  const m = await load();
  assert.equal(m.sinceSeen(), "2026-11-16T21:00:00.000Z");
});

await ok("a window reload in the same session keeps the mark although the heartbeat has moved on", async () => {
  local.setItem(LAST, JSON.stringify("2026-11-17T09:30:00.000Z"));
  const m = await load();
  assert.equal(m.sinceSeen(), "2026-11-16T21:00:00.000Z");
});

await ok("markSeen moves the mark to now and survives a reload", async () => {
  const m = await load();
  const before = Date.now();
  const at = m.markSeen();
  assert.ok(Date.parse(at) >= before && Date.parse(at) <= Date.now());
  assert.equal(m.sinceSeen(), at);
  assert.equal((await load()).sinceSeen(), at);
});

await ok("a stored mark that is not a date is ignored", async () => {
  session = new Store();
  local.setItem(LAST, JSON.stringify("yesterday"));
  assert.equal((await load()).sinceSeen(), null);
  session = new Store();
  local.setItem(LAST, "not json");
  assert.equal((await load()).sinceSeen(), null);
});

await ok("without storage the card still works (no mark)", async () => {
  const keepLocal = g.localStorage;
  const bad = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
  g.localStorage = bad;
  Object.defineProperty(g, "sessionStorage", { get: () => { throw new Error("blocked"); }, configurable: true });
  const m = await load();
  assert.equal(m.sinceSeen(), null);
  assert.ok(typeof m.markSeen() === "string");   // in memory, for this load
  g.localStorage = keepLocal;
  Object.defineProperty(g, "sessionStorage", { get: () => session, configurable: true });
});

await ok("startSeen beats now, every 30 s, on pagehide and when hidden — once", async () => {
  session = new Store();
  local.m.clear();
  const m = await load();
  m.startSeen();
  m.startSeen();
  assert.equal(beats.length, 1);
  assert.equal(beats[0].ms, 30_000);
  assert.deepEqual(events.filter((e) => e === "pagehide" || e === "doc:visibilitychange"), ["pagehide", "doc:visibilitychange"]);
  const first = JSON.parse(local.getItem(LAST)!);
  assert.ok(Math.abs(Date.parse(first) - Date.now()) < 2000);
  local.setItem(LAST, JSON.stringify("old"));
  beats[0].fn();
  assert.ok(Math.abs(Date.parse(JSON.parse(local.getItem(LAST)!)) - Date.now()) < 2000);
  assert.equal(m.sinceSeen(), null, "the heartbeat does not move this session's mark");
});

console.log(`${n} homeseen tests passed`);
