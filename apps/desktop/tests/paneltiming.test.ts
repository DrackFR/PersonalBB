// Panel timing, pure logic: the bounded store, its stored form, the statistics per function, the network-wait union
// and the attribution of long tasks. Run: node --experimental-strip-types --no-warnings tests/paneltiming.test.ts
import assert from "node:assert/strict";

const { OTHER, SAMPLE_CAP, OPEN_SPAN_MAX_MS, emptyStore, applyEvent, capStore, encode, decode, quantile, summarize, summarizeAll,
        unionMs, attribute } = await import("../src/paneltiming-core.ts");

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const sample = (ms: number, o: Record<string, unknown> = {}) => ({ at: 1_000 + ms, ms, paint: ms + 20, net: ms / 2, open: 0, late: null, stale: false, ...o });

ok("quantile: empty, single, interpolated, clamped", () => {
  assert.equal(quantile([], 0.5), null);
  assert.equal(quantile([7], 0.9), 7);
  assert.equal(quantile([10, 20, 30, 40], 0.5), 25);
  assert.equal(quantile([10, 20, 30, 40, 50], 0.5), 30);
  assert.ok(Math.abs(quantile([0, 100], 0.9)! - 90) < 1e-9);
  assert.equal(quantile([1, 2, 3], 2), 3);
  assert.equal(quantile([1, 2, 3], -1), 1);
});

ok("samples: counters, ring bound, statistics", () => {
  const s = emptyStore(5);
  for (let i = 1; i <= SAMPLE_CAP + 8; i++) applyEvent(s, { k: "s", fn: "GP", s: sample(i * 10, { stale: i % 10 === 0 }) });
  const f = s.fns.GP;
  assert.equal(f.samples.length, SAMPLE_CAP, "the ring keeps the latest");
  assert.equal(f.samples[0].ms, 90, "the oldest were dropped");
  assert.equal(f.runs, SAMPLE_CAP + 8, "the run counter keeps counting");
  assert.equal(f.stale, 4);
  const r = summarize("GP", f);
  assert.equal(r.n, SAMPLE_CAP);
  assert.equal(r.last, 400);
  assert.equal(r.worst, 400);
  assert.equal(r.median, 245);
  assert.ok(Math.abs(r.p90! - 369) < 1e-9, String(r.p90));
  assert.equal(r.paint, 265);
  assert.equal(r.net, 122.5);
  assert.ok(Math.abs(r.netShare! - 0.5) < 1e-9);
  assert.equal(r.early, 0);
  assert.equal(r.complete, null);
  assert.equal(r.lastAt, 1_400);
});

ok("the median resists one outlier, the worst shows it", () => {
  const s = emptyStore(0);
  for (const ms of [100, 110, 90, 105, 9_000]) applyEvent(s, { k: "s", fn: "DES", s: sample(ms) });
  const r = summarize("DES", s.fns.DES);
  assert.equal(r.median, 105);
  assert.equal(r.worst, 9_000);
});

ok("failures and long tasks are counted apart from samples", () => {
  const s = emptyStore(0);
  applyEvent(s, { k: "f", fn: "W", at: 50 });
  applyEvent(s, { k: "l", fn: "W", ms: 80, at: 60 });
  applyEvent(s, { k: "l", fn: "W", ms: 300, at: 70 });
  applyEvent(s, { k: "l", fn: OTHER, ms: 55, at: 80 });
  const r = summarize("W", s.fns.W);
  assert.deepEqual([r.runs, r.n, r.fails, r.long, r.longMs, r.longMax, r.lastAt], [0, 0, 1, 2, 380, 300, 70]);
  assert.deepEqual([r.last, r.median, r.p90, r.worst, r.paint, r.net, r.netShare], [null, null, null, null, null, null, null]);
  assert.equal(s.fns[OTHER].long, 1);
});

ok("paint and data-complete figures use only the samples that have them", () => {
  const s = emptyStore(0);
  applyEvent(s, { k: "s", fn: "N", s: sample(100, { paint: null }) });
  applyEvent(s, { k: "s", fn: "N", s: sample(200, { paint: 230, open: 2, late: 900 }) });
  applyEvent(s, { k: "s", fn: "N", s: sample(300, { paint: 330, open: 1, late: null }) });
  applyEvent(s, { k: "s", fn: "N", s: sample(400, { paint: null, open: 1, late: 350 }) });
  const r = summarize("N", s.fns.N);
  assert.equal(r.paint, 280);
  assert.equal(r.early, 3);
  assert.equal(r.complete, 650, "median of 900 and max(400, 350)");
});

ok("summarizeAll: slowest median first, functions without samples last", () => {
  const s = emptyStore(0);
  applyEvent(s, { k: "s", fn: "FAST", s: sample(10) });
  applyEvent(s, { k: "s", fn: "SLOW", s: sample(999) });
  applyEvent(s, { k: "l", fn: OTHER, ms: 70, at: 1 });
  applyEvent(s, { k: "f", fn: "BAD", at: 1 });
  assert.deepEqual(summarizeAll(s).map((r: any) => r.fn), ["SLOW", "FAST", OTHER, "BAD"]);
});

ok("capStore keeps the most recently touched functions", () => {
  const s = emptyStore(0);
  for (let i = 0; i < 10; i++) applyEvent(s, { k: "f", fn: `F${i}`, at: i });
  capStore(s, 3);
  assert.deepEqual(Object.keys(s.fns).sort(), ["F7", "F8", "F9"]);
  assert.equal(capStore(s, 3), s);
});

ok("stored form: round trip through JSON, rounded to whole ms", () => {
  const s = emptyStore(123);
  applyEvent(s, { k: "s", fn: "GP", s: { at: 2_000.4, ms: 150.6, paint: null, net: 80.2, open: 1, late: 410.5, stale: true } });
  applyEvent(s, { k: "s", fn: "GP", s: sample(90) });
  applyEvent(s, { k: "f", fn: "GP", at: 3_000 });
  applyEvent(s, { k: "l", fn: OTHER, ms: 61.7, at: 4_000 });
  const back = decode(JSON.parse(JSON.stringify(encode(s))), 999);
  assert.equal(back.since, 123);
  assert.deepEqual(back.fns.GP.samples[0], { at: 2_000, ms: 151, paint: null, net: 80, open: 1, late: 411, stale: true });
  assert.deepEqual(back.fns.GP.samples[1], { at: 1_090, ms: 90, paint: 110, net: 45, open: 0, late: null, stale: false });
  assert.deepEqual([back.fns.GP.runs, back.fns.GP.fails, back.fns.GP.stale, back.fns.GP.lastAt], [2, 1, 1, 3_000]);
  assert.deepEqual([back.fns[OTHER].long, back.fns[OTHER].longMs, back.fns[OTHER].longMax], [1, 62, 62]);
  assert.deepEqual(encode(back), encode(decode(JSON.parse(JSON.stringify(encode(back))), 1)), "stable after the first rounding");
});

ok("stored form: damaged or foreign content never throws", () => {
  for (const bad of [null, undefined, 7, "x", [], {}, { v: 2, fns: {} }, { v: 1 }, { v: 1, fns: null }, { v: 1, fns: 3 }]) {
    assert.deepEqual(decode(bad, 42), { v: 1, since: 42, fns: {} });
  }
  const mixed = decode({ v: 1, since: "x", fns: {
    A: { s: [[1, 10, null, 0, 0, null, 0], "junk", [1, -5], [1, "9"], [2, 20, "x", "y", null, -1, 1]], c: [1] },
    B: { s: "nope", c: [] }, C: null, D: { s: [], c: [5, 2, 1, 3, 100, 60, 77] },
  } }, 42);
  assert.equal(mixed.since, 42);
  assert.deepEqual(Object.keys(mixed.fns).sort(), ["A", "D"]);
  assert.deepEqual(mixed.fns.A.samples, [
    { at: 1, ms: 10, paint: null, net: 0, open: 0, late: null, stale: false },
    { at: 2, ms: 20, paint: null, net: 0, open: 0, late: null, stale: true },
  ]);
  assert.equal(mixed.fns.A.runs, 2, "never fewer runs than samples");
  assert.deepEqual(mixed.fns.D, { samples: [], runs: 5, fails: 2, stale: 1, long: 3, longMs: 100, longMax: 60, lastAt: 77 });
  const many = { v: 1, since: 1, fns: { X: { s: Array.from({ length: SAMPLE_CAP + 5 }, (_, i) => [i, i, null, 0, 0, null, 0]), c: [] } } };
  assert.equal(decode(many, 1).fns.X.samples.length, SAMPLE_CAP);
  assert.equal(decode(many, 1).fns.X.samples[0].ms, 5);
});

ok("unionMs: overlapping requests count once, clipped to the render", () => {
  assert.equal(unionMs([], 0, 100), 0);
  assert.equal(unionMs([[10, 30]], 0, 100), 20);
  assert.equal(unionMs([[10, 30], [20, 50]], 0, 100), 40, "overlap");
  assert.equal(unionMs([[20, 50], [10, 30], [25, 28]], 0, 100), 40, "any order, one inside another");
  assert.equal(unionMs([[10, 30], [60, 70]], 0, 100), 30, "a gap is not counted");
  assert.equal(unionMs([[-50, 30], [90, 400]], 0, 100), 40, "clipped at both ends");
  assert.equal(unionMs([[200, 300]], 0, 100), 0, "outside");
  assert.equal(unionMs([[0, 100], [0, 100]], 0, 100), 100);
});

ok("attribute: greatest overlap wins, else (other)", () => {
  const spans = [{ fn: "GP", t0: 100, t1: 300 }, { fn: "DES", t0: 250, t1: 600 }];
  assert.equal(attribute(spans, 120, 200, 1_000), "GP");
  assert.equal(attribute(spans, 240, 400, 1_000), "DES", "60 ms in GP, 150 ms in DES");
  assert.equal(attribute(spans, 700, 800, 1_000), OTHER, "after both renders");
  assert.equal(attribute(spans, 0, 100, 1_000), OTHER, "touching is not overlapping");
  assert.equal(attribute([], 0, 100, 1_000), OTHER);
  assert.equal(attribute([{ fn: "A", t0: 0, t1: 100 }, { fn: "B", t0: 0, t1: 100 }, { fn: "C", t0: 50, t1: 100 }], 60, 90, 1_000), "C", "a tie goes to the render that started last");
});

ok("attribute: a render still open runs until now, unless it has been open for too long", () => {
  assert.equal(attribute([{ fn: "W", t0: 100, t1: null }], 150, 260, 300), "W");
  assert.equal(attribute([{ fn: "W", t0: 100, t1: null }], 150, 260, 200), "W", "the entry may end after the clock was read");
  assert.equal(attribute([{ fn: "W", t0: 100, t1: null }], 0, 90, 300), OTHER);
  const t = 100 + OPEN_SPAN_MAX_MS + 1;
  assert.equal(attribute([{ fn: "W", t0: 100, t1: null }], t - 80, t - 10, t), OTHER);
  assert.equal(attribute([{ fn: "W", t0: 100, t1: null }, { fn: "GP", t0: t - 100, t1: null }], t - 80, t - 10, t), "GP");
});

console.log(`paneltiming: ${n} checks passed`);
