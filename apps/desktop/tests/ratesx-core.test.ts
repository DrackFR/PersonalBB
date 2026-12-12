import assert from "node:assert/strict";
import { test } from "node:test";
import { dcLabel, heatLevel, pick, range, tenorLabel } from "../src/functions/ratesx-core.ts";

test("heatLevel maps into 0..1 and clamps", () => {
  assert.equal(heatLevel(5, 0, 10), 0.5);
  assert.equal(heatLevel(0, 0, 10), 0);
  assert.equal(heatLevel(12, 0, 10), 1);
  assert.equal(heatLevel(-3, 0, 10), 0);
  assert.equal(heatLevel(4, 4, 4), 0.5);  // empty range
});

test("range skips blanks and non-finite values", () => {
  assert.deepEqual(range([[1, null, 3], [undefined, -2, NaN], [Infinity]]), [-2, 3]);
  assert.equal(range([[null], []]), null);
});

test("tenorLabel", () => {
  assert.equal(tenorLabel(0.25), "3M");
  assert.equal(tenorLabel(0.5), "6M");
  assert.equal(tenorLabel(1), "1Y");
  assert.equal(tenorLabel(30), "30Y");
  assert.equal(tenorLabel(2.5), "2.5Y");
});

test("dcLabel (B3 swap calendar days)", () => {
  assert.equal(dcLabel(30), "1M");
  assert.equal(dcLabel(180), "6M");
  assert.equal(dcLabel(360), "1Y");
  assert.equal(dcLabel(3600), "10Y");
});

test("pick takes the first allowed tail, case-insensitive", () => {
  assert.equal(pick(["foo", "br", "US"], ["US", "BR"] as const, "US"), "BR");
  assert.equal(pick([], ["US", "BR"] as const, "US"), "US");
  assert.equal(pick(["x"], ["W", "M"] as const, "W"), "W");
});
