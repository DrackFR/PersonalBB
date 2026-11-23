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

// ------------------------------------------------------------------ "Needs attention" reviewed marks (PBB-14)
const REVIEWED = "pbb.home.reviewed.v1";

await ok("an item is not reviewed until marked, then only for the reason_sig it had", async () => {
  local.m.clear();
  const m = await load();
  assert.equal(m.isReviewed("tk:PETR4", "aaaa"), false);
  const mark = m.markReviewed("tk:PETR4", "aaaa");
  assert.equal(mark.id, "tk:PETR4");
  assert.equal(mark.sig, "aaaa");
  assert.ok(Math.abs(Date.parse(mark.at) - Date.now()) < 2000);
  assert.equal(m.isReviewed("tk:PETR4", "aaaa"), true);
  assert.equal(m.isReviewed("tk:PETR4", "bbbb"), false, "a new reason changes the sig: the item resurfaces");
  assert.equal(m.isReviewed("tk:VALE3", "aaaa"), false, "marks are per item");
});

await ok("marks survive a reload (localStorage) and the legacy keys are untouched", async () => {
  const m = await load();
  assert.equal(m.isReviewed("tk:PETR4", "aaaa"), true);
  assert.ok(JSON.parse(local.getItem(REVIEWED)!)["tk:PETR4"].sig === "aaaa");
  assert.equal(local.getItem(SESSION), null);
  assert.equal(typeof m.sinceSeen, "function");
  assert.equal(typeof m.markSeen, "function");
});

await ok("with reason keys: a subset of what was seen stays reviewed, a new key resurfaces it", async () => {
  const m = await load();
  m.markReviewed("news:c2", "s1", ["news_cluster|news:c2:outlets=2", "news_cluster|news:c2:PETR4", "news_cluster|news:c2:PETR4"]);
  assert.deepEqual(m.listReviewed().find((x) => x.id === "news:c2")!.keys, ["news_cluster|news:c2:outlets=2", "news_cluster|news:c2:PETR4"]);
  assert.equal(m.isReviewed("news:c2", "s2", ["news_cluster|news:c2:PETR4"]), true, "a reason went away: still reviewed");
  assert.equal(m.isReviewed("news:c2", "s3", ["news_cluster|news:c2:outlets=3", "news_cluster|news:c2:PETR4"]), false, "a third outlet");
  assert.equal(m.isReviewed("news:c2", "s3"), false, "without keys only the sig counts");
  assert.equal(m.isReviewed("tk:PETR4", "zzzz", ["anything"]), false, "a mark without keys needs the same sig");
});

await ok("re-marking stores the new sig; clearReviewed removes one or all; listReviewed is newest first", async () => {
  const m = await load();
  m.markReviewed("tk:PETR4", "bbbb");
  assert.equal(m.isReviewed("tk:PETR4", "aaaa"), false);
  assert.equal(m.isReviewed("tk:PETR4", "bbbb"), true);
  const ids = m.listReviewed().map((x) => x.id);
  assert.deepEqual([...ids].sort(), ["news:c2", "tk:PETR4"]);
  for (let i = 1; i < m.listReviewed().length; i++) assert.ok(m.listReviewed()[i - 1].at >= m.listReviewed()[i].at);
  m.clearReviewed("tk:PETR4");
  assert.equal(m.isReviewed("tk:PETR4", "bbbb"), false);
  assert.equal(m.isReviewed("news:c2", "s1"), true);
  m.clearReviewed();
  assert.deepEqual(m.listReviewed(), []);
  assert.deepEqual(JSON.parse(local.getItem(REVIEWED)!), {});
});

await ok("bad stored marks are ignored and the store is capped", async () => {
  local.setItem(REVIEWED, JSON.stringify({ ok: { sig: "x", at: "2026-11-20T00:00:00.000Z" }, bad1: { sig: 3, at: "x" }, bad2: null, bad3: "y" }));
  let m = await load();
  assert.deepEqual(m.listReviewed().map((x) => x.id), ["ok"]);
  local.setItem(REVIEWED, "not json");
  m = await load();
  assert.deepEqual(m.listReviewed(), []);
  local.setItem(REVIEWED, JSON.stringify([1, 2]));
  m = await load();
  assert.deepEqual(m.listReviewed(), []);
  for (let i = 0; i < 305; i++) m.markReviewed(`id${i}`, "s");
  assert.equal(m.listReviewed().length, 300);
});

await ok("without storage the marks live in memory for this load", async () => {
  const keepLocal = g.localStorage;
  g.localStorage = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
  const m = await load();
  assert.deepEqual(m.listReviewed(), []);
  m.markReviewed("tk:X", "s");
  assert.equal(m.isReviewed("tk:X", "s"), true);
  g.localStorage = keepLocal;
});

console.log(`${n} homeseen tests passed`);
