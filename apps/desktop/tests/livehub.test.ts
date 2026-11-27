// The push channel's client rules (src/shell/livehub-core.ts): NDJSON splitting, snapshot then delta, gap → no apply + one
// resync, conflated seq jumps, deletions, back-off, the visibility grace, the leader's merge of other windows' wants.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/livehub.test.ts
import assert from "node:assert/strict";
import {
  backoff, diff, Followers, GRACE_MS, LeaderWatch, LEADER_SILENT_MS, LineSplitter, MAX_TOPICS, parseMsg, silentDeadline, streamTopics,
  TopicStore, validTopic, wantedTopics, WANT_TTL_MS, type ServerMsg,
} from "../src/shell/livehub-core.ts";
import { quoteTopic } from "../src/shell/quotelive-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

ok("lines split across chunks, blank lines skipped, junk is not a message", () => {
  const s = new LineSplitter();
  assert.deepEqual(s.push('{"t":"hb","ts":1}\n{"t":"sn'), ['{"t":"hb","ts":1}']);
  assert.deepEqual(s.push('ap"}\n\n'), ['{"t":"snap"}']);
  assert.deepEqual(s.push("partial"), []);
  assert.equal(parseMsg("not json"), null);
  assert.equal(parseMsg("[1,2]"), null);
  assert.deepEqual(parseMsg('{"t":"bye","reason":"shutdown"}'), { t: "bye", reason: "shutdown" });
});

ok("snapshot then deltas; changed fields; deletions", () => {
  const st = new TopicStore();
  const a = st.apply({ t: "snap", topic: "quote:PETR4", seq: 3, data: { last: 10, chg: 1, err: "x" } });
  assert.equal(a?.kind, "update");
  assert.deepEqual(a.kind === "update" && a.update.changed, ["last", "chg", "err"]);
  const b = st.apply({ t: "delta", topic: "quote:PETR4", seq: 9, prev: 3, data: { last: 11 }, del: ["err"] }); // conflated: 3 → 9
  assert.ok(b && b.kind === "update");
  assert.deepEqual(b.update.data, { last: 11, chg: 1 });
  assert.deepEqual(b.update.changed, ["last", "err"]);
  assert.equal(b.update.snapshot, false);
  assert.equal(st.get("quote:PETR4")?.seq, 9);
  assert.ok(st.synced("quote:PETR4"));
});

ok("a gap is never applied, reported once, and a snapshot repairs it", () => {
  const st = new TopicStore();
  st.apply({ t: "snap", topic: "x:a", seq: 1, data: { v: 1 } });
  const g1 = st.apply({ t: "delta", topic: "x:a", seq: 5, prev: 4, data: { v: 5 } });
  assert.deepEqual(g1, { kind: "gap", topic: "x:a", first: true });
  assert.equal(st.get("x:a"), undefined); // not synced, nothing past the gap
  const g2 = st.apply({ t: "delta", topic: "x:a", seq: 6, prev: 5, data: { v: 6 } });
  assert.deepEqual(g2, { kind: "gap", topic: "x:a", first: false }); // still waiting: no second resync request
  st.apply({ t: "snap", topic: "x:a", seq: 6, data: { v: 6 } });
  const c = st.apply({ t: "delta", topic: "x:a", seq: 7, prev: 6, data: { v: 7 } });
  assert.ok(c && c.kind === "update" && c.update.data.v === 7);
  // a delta before any snapshot (a follower that joined late) is a gap as well
  assert.equal(st.apply({ t: "delta", topic: "x:new", seq: 2, prev: 1, data: {} })?.kind, "gap");
});

ok("gone and reset forget the topic; heartbeats change nothing", () => {
  const st = new TopicStore();
  st.apply({ t: "snap", topic: "job:1", seq: 1, data: {} });
  assert.equal(st.apply({ t: "hb", ts: 1 } as ServerMsg), null);
  assert.equal(st.apply({ t: "gone", topic: "job:1", reason: "ended" })?.kind, "gone");
  assert.equal(st.synced("job:1"), false);
  st.apply({ t: "snap", topic: "job:2", seq: 1, data: {} });
  st.reset();
  assert.deepEqual(st.topics(), []);
});

ok("back-off doubles to 30 s with jitter and honours Retry-After", () => {
  assert.equal(backoff(1, () => 1), 1000);
  assert.equal(backoff(1, () => 0), 500);
  assert.equal(backoff(4, () => 1), 8000);
  assert.equal(backoff(20, () => 1), 30_000);
  assert.equal(backoff(1, () => 0, 10_000), 10_000);
  assert.equal(silentDeadline(15_000), 42_500);
});

ok("visibility grace: shown topics stay wanted GRACE_MS after they were last shown", () => {
  const seen = new Map<string, number>();
  assert.deepEqual(wantedTopics(["q:b", "q:a"], seen, 0), ["q:a", "q:b"]);
  assert.deepEqual(wantedTopics(["q:a"], seen, GRACE_MS), ["q:a", "q:b"]); // b hidden, still inside the grace
  assert.deepEqual(wantedTopics(["q:a"], seen, GRACE_MS + 1), ["q:a"]);
  assert.equal(seen.has("q:b"), false);
  assert.deepEqual(diff(["q:a", "q:b"], ["q:a", "q:c"]), { add: ["q:c"], remove: ["q:b"] });
});

ok("leader merges followers' wants, forgets silent windows, reports what is new per window", () => {
  const f = new Followers();
  assert.deepEqual(f.set("w1", ["q:a", "q:b", "BAD topic"], 0), ["q:a", "q:b"]);
  assert.deepEqual(f.set("w1", ["q:b", "q:c"], 1000), ["q:c"]);
  f.set("w2", ["q:a"], 1000);
  assert.deepEqual([...f.union(2000)].sort(), ["q:a", "q:b", "q:c"]);
  assert.deepEqual([...f.union(1000 + WANT_TTL_MS + 1)], []); // both silent past the TTL
  f.set("w3", ["q:z"], 0);
  f.set("w3", [], 1);                                          // an empty list withdraws at once
  assert.equal(f.windows(2), 0);
  const many = Array.from({ length: MAX_TOPICS + 50 }, (_, i) => `q:t${String(i).padStart(4, "0")}`);
  assert.equal(streamTopics(many.slice(0, 300), many.slice(250)).length, MAX_TOPICS);
  assert.deepEqual(streamTopics(["q:b", "bad topic"], ["q:a", "q:b"]), ["q:a", "q:b"]);
});

ok("a follower trusts its leader only while it is live and heard", () => {
  const w = new LeaderWatch();
  assert.equal(w.trusted(0), false);
  assert.equal(w.hear({ k: "lead", from: "L1", live: true, conn: "c" }, 0), true); // new leader: re-send wants
  assert.equal(w.hear({ k: "lead", from: "L1", live: true, conn: "c" }, 1000), false);
  assert.equal(w.trusted(1000 + LEADER_SILENT_MS), true);
  assert.equal(w.trusted(1001 + LEADER_SILENT_MS), false);
  assert.equal(w.hear({ k: "lead", from: "L2", live: false, conn: null }, 2000), true);
  assert.equal(w.trusted(2000), false);
});

ok("topics: the worker's syntax; quote topics as /api/quotes ids", () => {
  for (const t of ["quote:PETR4", "quote:^BVSP", "quote:EURUSD_X.YF", "sys:clock", "news", "book:BTC-USD.CRYPTO"]) assert.ok(validTopic(t), t);
  for (const t of ["Quote:PETR4", "quote:", "quote:a b", "", "x".repeat(30)]) assert.ok(!validTopic(t), t);
  assert.equal(quoteTopic("petr4"), "quote:PETR4");
  assert.equal(quoteTopic("dolar", (s) => (s === "dolar" ? "USDBRL.FX" : undefined)), "quote:USDBRL.FX");
});

console.log(`livehub: ${n} passed`);
