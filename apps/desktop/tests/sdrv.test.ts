// Pure logic of SDRV (src/functions/sdrv-core.ts).
// Run: node --experimental-strip-types --no-warnings tests/sdrv.test.ts
import assert from "node:assert/strict";
import { DEFAULT_SETTINGS, NO_FILTERS, dailySeries, fromTails, hours, megabytes, missingSessions, priorMean, query, slicePeriod, slotSeries, sortRows, ticks, zoomRange,
  type Obs, type Slot } from "../src/functions/sdrv-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const obs: Obs[] = [["2026-11-17", 100], ["2026-11-18", 200], ["2026-11-19", 300], ["2026-11-20", 400], ["2026-11-23", 500], ["2026-11-24", 600]]
  .map(([day, usd]) => ({ day: day as string, usd: usd as number, trades: 1 }));

ok("query leaves defaults out and passes the choices", () => {
  const q = query("fx", "forwards", "", NO_FILTERS, DEFAULT_SETTINGS);
  assert.deepEqual(Object.fromEntries(Object.entries(q).filter(([, v]) => v !== undefined)), { asset: "fx", sub: "forwards", n: 20 });
  const q2 = query("credit", "swaps", "2026-11-24", { ...NO_FILTERS, tenor: "5Y", venue: "sef", onrun: true }, { ...DEFAULT_SETTINGS, pb: "no", late: true });
  assert.equal(q2.tenor, "5Y"); assert.equal(q2.venue, "sef"); assert.equal(q2.onrun, "only"); assert.equal(q2.pb, "no"); assert.equal(q2.late, "1"); assert.equal(q2.day, "2026-11-24");
});
ok("tails", () => {
  assert.deepEqual(fromTails(["RATES", "OIS"]), { asset: "rates", sub: "ois", tape: false });
  assert.deepEqual(fromTails(["FX", "TAPE"]), { asset: "fx", sub: null, tape: true });
  assert.deepEqual(fromTails(["MORTGAGE"]), { asset: "credit", sub: "mortgage", tape: false });
  assert.deepEqual(fromTails(["FX", "OIS"]), { asset: "fx", sub: null, tape: false });
  assert.deepEqual(fromTails([]), { asset: null, sub: null, tape: false });
});
ok("periods", () => {
  assert.equal(slicePeriod(obs, "1W").length, 5);
  assert.equal(slicePeriod(obs, "1M").length, 6);
  assert.deepEqual(slicePeriod(obs, "CUSTOM", "2026-11-18", "2026-11-20").map((o) => o.usd), [200, 300, 400]);
});
ok("daily, cumulative and normalised", () => {
  const shown = slicePeriod(obs, "1W");
  assert.deepEqual(dailySeries(obs, shown, { norm: false, cumul: false }).map((p) => p.value), [200, 300, 400, 500, 600]);
  assert.deepEqual(dailySeries(obs, shown, { norm: false, cumul: true }).map((p) => p.value), [200, 500, 900, 1400, 2000]);
  // 200 against the mean of the sessions before it (100), 300 against 150, …
  assert.deepEqual(dailySeries(obs, shown, { norm: true, cumul: false }).map((p) => p.value), [200, 200, 200, 200, 200]);
  assert.equal(dailySeries(obs, obs, { norm: true, cumul: false })[0].value, null); // nothing before the first session
  assert.equal(dailySeries(obs, shown, { norm: true, cumul: true }).at(-1)!.value, 500);
  assert.equal(priorMean([1, 2, 3], 0, 20), null);
});
const slot = (i: number, v: number, avg: number | null): Slot => ({ slot: i, time: `${String(i >> 1).padStart(2, "0")}:${i % 2 ? "30" : "00"}`, sef: v, off: v ? 1 : 0, other: 0, trades: v ? 1 : 0, avg });
ok("intraday line stops at the last half hour of an open session", () => {
  const s = [slot(0, 0, 2), slot(1, 9, 2), slot(2, 0, 4), slot(3, 0, 4)];
  assert.equal(slotSeries(s, { norm: false, cumul: true, partial: true }).length, 2);
  assert.deepEqual(slotSeries(s, { norm: false, cumul: true, partial: false }).map((p) => p.value), [0, 10, 10, 10]);
  assert.equal(slotSeries(s, { norm: true, cumul: true, partial: true })[1].value, 250); // 10 against 4
});
ok("hours add two half hours", () => {
  const h = hours([slot(0, 1, 2), slot(1, 3, null), slot(2, 0, null), slot(3, 0, null)]);
  assert.equal(h.length, 2); assert.equal(h[0].sef, 4); assert.equal(h[0].avg, 2); assert.equal(h[1].avg, null);
});
ok("ticks are round and reach the top", () => {
  assert.deepEqual(ticks(100), [0, 25, 50, 75, 100]);
  assert.ok(ticks(44_743).at(-1)! >= 44_743); assert.deepEqual(ticks(0), [0, 1]);
});
ok("missing sessions skip weekends and what is stored", () => {
  assert.deepEqual(missingSessions(["2026-11-23"], "2026-11-24", 4), ["2026-11-24", "2026-11-20", "2026-11-19"]);
  assert.deepEqual(missingSessions([], "bad", 3), []);
});
ok("megabytes", () => { assert.equal(megabytes(1000), "0.1"); assert.equal(megabytes(217_283 * 5), "1.1"); assert.equal(megabytes(33e6), "33"); });
ok("sort keeps missing last", () => {
  assert.deepEqual(sortRows([{ a: null }, { a: 1 }, { a: 3 }], { key: "a", dir: -1 }).map((r) => r.a), [3, 1, null]);
  assert.deepEqual(sortRows([{ a: "b" }, { a: "a" }], { key: "a", dir: 1 }).map((r) => r.a), ["a", "b"]);
});
ok("zoom range", () => { assert.deepEqual(zoomRange(7.2, 2.6, 10), [3, 7]); assert.equal(zoomRange(3, 3.2, 10), null); assert.deepEqual(zoomRange(-4, 40, 10), [0, 9]); });
console.log(`${n} tests passed`);
