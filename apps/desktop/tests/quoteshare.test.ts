// The running quote shared between the windows (src/shell/quoteshare-core.ts): wants with a TTL, the union the leader asks
// for, leader / follower / solo, the fallback deadline, the hand-over. A fake clock, a fake channel and a fake lock.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/quoteshare.test.ts
import assert from "node:assert/strict";
import { LEADER_DEAD_MS, LEAD_EVERY_MS, QuoteShare, WAKE_GRACE_MS, WANT_EVERY_MS, WANT_TTL_MS, cleanTick, supersedes, type Received, type ShareMsg } from "../src/shell/quoteshare-core.ts";
import type { Tick } from "../src/shell/quotetick.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

const tick = (sec: string, over: Partial<Tick> = {}): Tick => ({ sec, last: 10, chg: 0.1, pct: 1, open: 9, high: 11, low: 9, vol: 100, date: "2026-11-26",
  time: "2026-11-26T15:00:00Z", ingested: "2026-11-26T15:00:05Z", source: "x", currency: "BRL", at: 0, ...over });

/** Windows on one channel and one lock, with one clock. A message reaches every other window that is not cut off, at once. */
class World {
  now = 1_000_000;
  wins = new Map<string, { share: QuoteShare; got: Received[]; cut: boolean }>();
  sent: ShareMsg[] = [];
  /** The lock: the holder first, then the waiters in order. */
  queue: string[] = [];

  open(id: string, shared = true): QuoteShare {
    const w = { share: null as unknown as QuoteShare, got: [] as Received[], cut: false };
    w.share = new QuoteShare(id, (m) => {
      if (w.cut) return;
      this.sent.push(m);
      for (const [other, o] of this.wins) if (other !== id && !o.cut) o.got.push(o.share.receive(structuredClone(m), this.now));
    }, shared, this.now);
    this.wins.set(id, w);
    if (shared) this.seek(id);
    return w.share;
  }
  seek(id: string) {
    this.queue.push(id);
    if (this.queue.length === 1) this.wins.get(id)!.share.lead(this.now);
  }
  /** The window leaves the lock (closed: `gone`; hidden: it resigns and stays). */
  leave(id: string, gone: boolean) {
    const led = this.queue[0] === id;
    this.queue = this.queue.filter((x) => x !== id);
    if (gone) this.wins.delete(id);
    else this.wins.get(id)!.share.resign(this.now);
    if (led && this.queue.length) this.wins.get(this.queue[0])!.share.lead(this.now);
  }
  /** Time passes; every live window beats every LEAD_EVERY_MS, as quotestream.ts does. */
  pass(ms: number) {
    for (let t = 0; t < ms; t += LEAD_EVERY_MS) {
      this.now += Math.min(LEAD_EVERY_MS, ms - t);
      for (const w of this.wins.values()) if (!w.cut) w.share.beat(this.now);
    }
  }
  ticksOf(id: string): string[] { return this.wins.get(id)!.got.flatMap((r) => r.ticks.map((t) => t.sec)); }
  count(k: ShareMsg["k"], from?: string): number { return this.sent.filter((m) => m.k === k && (!from || m.from === from)).length; }
}

ok("without sharing a window is solo: it polls for its own wants and sends nothing", () => {
  const w = new World();
  const a = w.open("a", false);
  a.setWants(["PETR4", "VALE3", "PETR4"], w.now);
  a.lead(w.now);
  a.beat(w.now + 60_000);
  assert.equal(a.role, "solo");
  assert.ok(a.polls(w.now) && !a.fallen(w.now + 10 * LEADER_DEAD_MS));
  assert.deepEqual(a.toPoll(w.now), ["PETR4", "VALE3"]);
  assert.deepEqual(a.receive({ k: "tick", from: "z", ticks: [tick("PETR4")] }, w.now), { ticks: [], fresh: [] });
  assert.equal(w.sent.length, 0);
});

ok("the first window leads; the others follow, do not poll, and the leader asks for the union", () => {
  const w = new World();
  const a = w.open("a"), b = w.open("b"), c = w.open("c");
  assert.deepEqual([a.role, b.role, c.role], ["leader", "follower", "follower"]);
  a.setWants(["PETR4"], w.now);
  b.setWants(["VALE3", "PETR4"], w.now);
  c.setWants(["USDBRL"], w.now);
  assert.ok(a.polls(w.now) && !b.polls(w.now) && !c.polls(w.now));
  assert.deepEqual(a.toPoll(w.now).sort(), ["PETR4", "USDBRL", "VALE3"]);
  assert.deepEqual(b.toPoll(w.now), ["PETR4", "VALE3"], "a follower knows only its own");
  assert.equal(w.count("want", "a"), 0, "the leader does not announce wants");
});

ok("wants go out when the set changes, are repeated every WANT_EVERY_MS, and the leader reports what is new", () => {
  const w = new World();
  const a = w.open("a"), b = w.open("b");
  b.setWants(["PETR4"], w.now);
  b.setWants(["PETR4"], w.now);
  assert.equal(w.count("want", "b"), 1, "the same set is not sent twice");
  assert.deepEqual(w.wins.get("a")!.got.at(-1)!.fresh, ["PETR4"]);
  b.setWants(["VALE3", "PETR4"], w.now);
  assert.equal(w.count("want", "b"), 2);
  assert.deepEqual(w.wins.get("a")!.got.at(-1)!.fresh, ["VALE3"], "only the added one is new");
  w.pass(WANT_EVERY_MS);
  assert.equal(w.count("want", "b"), 3, "repeated");
  assert.deepEqual(w.wins.get("a")!.got.at(-1)!.fresh, [], "a repeat brings nothing new");
  b.setWants([], w.now);
  assert.deepEqual(a.toPoll(w.now), [], "an empty list withdraws at once");
  const before = w.count("want", "b");
  w.pass(3 * WANT_EVERY_MS);
  assert.equal(w.count("want", "b"), before, "nothing wanted: nothing repeated");
});

ok("a follower that stops talking (closed, frozen) is forgotten after WANT_TTL_MS", () => {
  const w = new World();
  const a = w.open("a"), b = w.open("b"), c = w.open("c");
  b.setWants(["VALE3"], w.now);
  c.setWants(["USDBRL"], w.now);
  w.wins.get("b")!.cut = true;
  w.pass(WANT_TTL_MS - LEAD_EVERY_MS);
  assert.deepEqual(a.toPoll(w.now).sort(), ["USDBRL", "VALE3"], "still inside the TTL");
  w.pass(LEAD_EVERY_MS);
  assert.deepEqual(a.toPoll(w.now), ["USDBRL"], "b expired, c kept repeating");
  // b comes back: its repeat counts as new again
  w.wins.get("b")!.cut = false;
  w.pass(WANT_EVERY_MS);
  assert.deepEqual(a.toPoll(w.now).sort(), ["USDBRL", "VALE3"]);
});

ok("the leader's ticks reach every follower, checked and stamped with the receiving time; a leader ignores foreign ticks", () => {
  const w = new World();
  const a = w.open("a");
  w.open("b"); w.open("c");
  w.now += 500;
  a.ticked([tick("PETR4"), tick("VALE3")], w.now);
  a.ticked([], w.now);
  assert.equal(w.count("tick"), 1, "an empty answer sends nothing");
  assert.deepEqual(w.ticksOf("b"), ["PETR4", "VALE3"]);
  assert.deepEqual(w.ticksOf("c"), ["PETR4", "VALE3"]);
  assert.equal(w.wins.get("b")!.got.flatMap((r) => r.ticks)[0].at, w.now);
  assert.deepEqual(a.receive({ k: "tick", from: "b", ticks: [tick("X")] }, w.now), { ticks: [], fresh: [] });
  const b = w.wins.get("b")!.share;
  b.ticked([tick("X")], w.now);
  assert.equal(w.count("tick", "b"), 0, "a follower does not broadcast");
});

ok("malformed messages and ticks are dropped", () => {
  const w = new World();
  const a = w.open("a"), b = w.open("b");
  for (const bad of [null, 7, "x", {}, { k: "tick" }, { k: "tick", from: "" }, { k: "tick", from: "b", ticks: [tick("X")] }, { k: "nope", from: "a" }]) {
    assert.deepEqual(b.receive(bad, w.now).ticks, []);
  }
  const got = b.receive({ k: "tick", from: "a", ticks: [tick("OK"), { sec: "NOLAST", last: null }, { last: 1 }, "x", { sec: "S", last: 2, chg: "1", date: 5 }] }, w.now);
  assert.deepEqual(got.ticks.map((t) => t.sec), ["OK", "S"]);
  assert.deepEqual([got.ticks[1].chg, got.ticks[1].date], [null, null]);
  assert.equal(cleanTick({ sec: "A", last: NaN }, 1), null);
  assert.deepEqual(a.receive({ k: "want", from: "b", secs: ["A", 5, "", "A", "x".repeat(65)] }, w.now).fresh, ["A"]);
  assert.deepEqual(a.receive({ k: "want", from: "b", secs: "A" }, w.now).fresh, []);
  assert.deepEqual(a.toPoll(w.now), [], "a want that is not a list withdraws");
});

ok("a silent leader: the follower polls for itself after LEADER_DEAD_MS and stops when the leader is heard again", () => {
  const w = new World();
  const a = w.open("a"), b = w.open("b");
  b.setWants(["VALE3"], w.now);
  w.pass(60_000);
  assert.ok(!b.polls(w.now), "the heartbeats keep it a follower");
  assert.ok(w.count("lead", "a") >= 12);
  w.wins.get("a")!.cut = true; // stuck: holds the lock, says nothing
  w.pass(LEADER_DEAD_MS);
  assert.ok(!b.fallen(w.now), "exactly at the deadline: not yet");
  w.pass(LEAD_EVERY_MS);
  assert.ok(b.fallen(w.now) && b.polls(w.now));
  assert.equal(b.role, "follower");
  assert.deepEqual(b.toPoll(w.now), ["VALE3"]);
  const wants = w.count("want", "b");
  w.pass(WANT_EVERY_MS);
  assert.ok(w.count("want", "b") > wants, "it keeps saying what it wants, for when the leader is back");
  w.wins.get("a")!.cut = false;
  w.pass(LEAD_EVERY_MS);
  assert.ok(!b.polls(w.now), "heard again");
  assert.deepEqual(a.toPoll(w.now), ["VALE3"]);
  // a tick is a sign of life too
  w.wins.get("a")!.cut = true;
  w.pass(LEADER_DEAD_MS + LEAD_EVERY_MS);
  assert.ok(b.fallen(w.now));
  b.receive({ k: "tick", from: "a", ticks: [tick("VALE3")] }, w.now);
  assert.ok(!b.fallen(w.now));
});

ok("the leader closes: the next window takes the lock, the others send it their wants at once", () => {
  const w = new World();
  w.open("a");
  const b = w.open("b"), c = w.open("c");
  b.setWants(["VALE3"], w.now);
  c.setWants(["USDBRL"], w.now);
  w.now += 2000;
  const wants = w.count("want", "c");
  w.leave("a", true);
  assert.deepEqual([b.role, c.role], ["leader", "follower"]);
  assert.equal(w.count("lead", "b"), 1);
  assert.equal(w.count("want", "c"), wants + 1, "c answered the new leader");
  assert.deepEqual(w.wins.get("b")!.got.at(-1)!.fresh, ["USDBRL"]);
  assert.deepEqual(b.toPoll(w.now).sort(), ["USDBRL", "VALE3"]);
  assert.ok(b.polls(w.now) && !c.polls(w.now));
  w.pass(LEADER_DEAD_MS + LEAD_EVERY_MS);
  assert.ok(!c.fallen(w.now), "the new leader's heartbeats count");
});

ok("a hidden leader resigns and follows; back in view it queues behind the new leader", () => {
  const w = new World();
  const a = w.open("a"), b = w.open("b");
  a.setWants(["PETR4"], w.now);
  b.setWants(["VALE3"], w.now);
  a.setWants([], w.now); // hidden: wants nothing
  w.leave("a", false);
  assert.deepEqual([a.role, b.role], ["follower", "leader"]);
  assert.deepEqual(b.toPoll(w.now), ["VALE3"]);
  assert.ok(!a.polls(w.now));
  w.pass(30_000);
  w.seek("a"); // visible again
  a.setWants(["PETR4"], w.now);
  assert.equal(a.role, "follower");
  assert.deepEqual(b.toPoll(w.now).sort(), ["PETR4", "VALE3"]);
  b.resign(w.now);
  b.resign(w.now);
  assert.equal(b.role, "follower", "resigning twice is harmless");
});

ok("a follower learns of a leader it missed the announcement of from its first tick", () => {
  const w = new World();
  const a = w.open("a"), b = w.open("b");
  w.wins.get("b")!.cut = true;
  b.setWants(["VALE3"], w.now); // lost
  w.leave("a", true);
  const c = w.open("c"); // b is second in the queue, but say c got the lock
  w.queue = ["c", "b"];
  c.lead(w.now);
  b.resign(w.now);
  w.wins.get("b")!.cut = false;
  c.ticked([tick("Z")], w.now);
  assert.deepEqual(c.toPoll(w.now), ["VALE3"], "b sent its wants on hearing the unknown leader");
  void a;
});

ok("back in view after a long silence the leader gets WAKE_GRACE_MS; a failed lock request makes the window solo", () => {
  const w = new World();
  w.open("a");
  const b = w.open("b");
  b.setWants(["VALE3"], w.now);
  w.wins.get("a")!.cut = true;
  w.now += 10 * 60_000;
  assert.ok(b.fallen(w.now));
  b.wake(w.now);
  assert.ok(!b.fallen(w.now + WAKE_GRACE_MS));
  assert.ok(b.fallen(w.now + WAKE_GRACE_MS + 1));
  b.alone();
  assert.equal(b.role, "solo");
  assert.ok(b.polls(w.now));
  const sent = w.sent.length;
  b.setWants(["X"], w.now);
  b.beat(w.now + 60_000);
  assert.equal(w.sent.length, sent);
});

ok("an older tick never replaces a newer one: day first, then the source's time, then the ingestion", () => {
  const t = tick("P");
  assert.ok(supersedes(t, null) && supersedes(t, undefined));
  assert.ok(supersedes(t, t), "the same tick again is fine");
  assert.ok(!supersedes(tick("P", { date: "2026-11-25" }), t));
  assert.ok(supersedes(tick("P", { date: "2026-11-27", time: null, ingested: null }), t));
  assert.ok(!supersedes(tick("P", { time: "2026-11-26T14:59:00Z" }), t));
  assert.ok(supersedes(tick("P", { time: "2026-11-26T15:01:00Z", ingested: "2026-11-26T14:00:00Z" }), t), "the source's time decides before the ingestion");
  assert.ok(!supersedes(tick("P", { ingested: "2026-11-26T15:00:04Z" }), t));
  assert.ok(!supersedes(tick("P", { time: null, ingested: "2026-11-26T15:00:04Z" }), t), "no source time: the ingestion decides");
  assert.ok(supersedes(tick("P", { time: null, ingested: null }), t), "nothing to compare: accepted");
  assert.ok(supersedes(tick("P", { date: null, time: "garbage", ingested: null }), t));
});

console.log(`${n} passed`);
