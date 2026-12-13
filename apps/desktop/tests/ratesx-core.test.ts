import assert from "node:assert/strict";
import { test } from "node:test";
import { dcLabel, heatLevel, pick, range, tailValue, tenorLabel, tradeQuery } from "../src/functions/ratesx-core.ts";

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

test("tailValue reads the token after a key", () => {
  assert.equal(tailValue(["HIST", "n", "60"], "N"), "60");
  assert.equal(tailValue(["HIST"], "N"), undefined);
  assert.equal(tailValue(["N"], "N"), undefined);
});

test("tradeQuery parses a typed swap", () => {
  const P = ["USD-SOFR-OIS", "EUR-ESTR-OIS"];
  assert.deepEqual(tradeQuery(["eur-estr-ois", "10y", "rec", "K", "2.5", "N", "5000000"], P),
    { product: "EUR-ESTR-OIS", tenor: "10Y", side: "receive", rate: "2.5", notional: "5000000" });
  assert.deepEqual(tradeQuery(["PRICE", "START", "2027-01-04", "END", "2030-01-04", "dc", "30/360", "FREQ", "6", "PAY"], P),
    { start: "2027-01-04", end: "2030-01-04", fixed_dc: "30/360", fixed_months: "6", side: "pay" });
  assert.deepEqual(tradeQuery(["LAG", "2", "BDC", "mf"], P), { lag: "2", bdc: "MF" });
  assert.deepEqual(tradeQuery([], P), {});
});
