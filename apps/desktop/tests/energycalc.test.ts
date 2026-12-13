// Energy screen arithmetic (functions/energycalc.ts). Run: node --experimental-strip-types tests/energycalc.test.ts
import assert from "node:assert/strict";
import { arbMargin, composite, COSTS, crack321, isMonth, lngNetback, nextMonth, stripOver } from "../src/functions/energycalc.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const close = (a: number | null | undefined, b: number, tol = 1e-9) => assert.ok(a != null && Math.abs(a - b) < tol, `${a} != ${b}`);

ok("LNG netback: delivered cost, margin and the freight that breaks even", () => {
  const got = lngNetback(3, 11, COSTS.freightEurope, COSTS)!;
  close(got.delivered, 3 * 1.15 + 2.5 + 0.8 + 0.4);
  close(got.margin, 11 - got.delivered);
  close(lngNetback(3, 11, got.breakevenFreight, COSTS)!.margin, 0);
});

ok("a missing price gives no netback and no margin, never zero", () => {
  assert.equal(lngNetback(null, 11, 1, COSTS), null);
  assert.equal(lngNetback(3, null, 1, COSTS), null);
  assert.equal(arbMargin(null, 2), null);
  close(arbMargin(4, 2.5), 1.5);
});

ok("months roll over the year", () => {
  assert.equal(nextMonth("2026-12"), "2027-01");
  assert.equal(nextMonth("2027-09"), "2027-10");
  assert.ok(isMonth("2027-01") && !isMonth("2027-13") && !isMonth("CL"));
});

ok("strip averages listed months and names the missing ones", () => {
  const points = [{ month: "2027-01", value: 70, prev: 69 }, { month: "2027-02", value: 72, prev: 71 }, { month: "2027-04", value: 74, prev: null }];
  const two = stripOver(points, "2027-01", "2027-02")!;
  close(two.average, 71);
  close(two.change, 1);
  const wide = stripOver(points, "2027-01", "2027-04")!;
  close(wide.average, 72);
  assert.deepEqual(wide.missing, ["2027-03"]);
  assert.equal(wide.prev, null);
  assert.equal(stripOver(points, "2028-01", "2028-12"), null);
});

ok("crack swap and composite", () => {
  close(crack321(2, 2.5, 70), ((2 * 2 + 2.5) * 42 - 210) / 3);
  assert.equal(crack321(null, 2.5, 70), null);
  const got = composite([70, null, 72])!;
  close(got.mid, 71);
  assert.equal(got.n, 2);
  assert.equal(composite([null]), null);
});

console.log(`${n} tests passed`);
