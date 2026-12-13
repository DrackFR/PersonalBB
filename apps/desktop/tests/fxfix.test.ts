// Tail parsing of the FX fixing screens. Run: node --import ./tests/resolve-ts.mjs --experimental-strip-types tests/fxfix.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import { parseFix, pipOf, rateDigits } from "../src/functions/fxfix-core.ts";

test("FXFIX opens the matrix, a pair or the NDF redirect", () => {
  assert.deepEqual([parseFix([]).tab, parseFix([]).quote], ["MATRIX", "USD"]);
  assert.equal(parseFix(["brl"]).quote, "BRL");
  assert.equal(parseFix(["EM"]).quote, "EM");
  assert.deepEqual([parseFix(["usd/brl", "180d"]).tab, parseFix(["USDBRL", "180D"]).pair, parseFix(["USDBRL", "180D"]).days], ["PAIR", "USDBRL", 180]);
  assert.equal(parseFix(["NDF"]).tab, "NDF");
  assert.equal(parseFix(["MATRIX"]).tab, "MATRIX");
});

test("index tails pick the basket and the years", () => {
  const p = parseFix(["INDEX", "G6", "10Y"]);
  assert.deepEqual([p.tab, p.basket, p.years], ["INDEX", "G6", 10]);
  assert.deepEqual([parseFix(["BBG"]).tab, parseFix([], "INDEX").basket], ["INDEX", null]);
});

test("BFIX and FIXI keep a pair, a date and a time", () => {
  const p = parseFix(["EURUSD", "2026-12-11", "16:00"], "BFIX");
  assert.deepEqual([p.tab, p.pair, p.date, p.at], ["BFIX", "EURUSD", "2026-12-11", "1600"]);
  assert.equal(parseFix(["USDBRL"], "FIXI").tab, "FIXI");
  assert.equal(parseFix(["2560"], "BFIX").at, null);
});

test("decimals and pips follow the size of the rate", () => {
  assert.deepEqual([rateDigits(158.4), rateDigits(17.5), rateDigits(1.08), rateDigits(0.035)], [2, 3, 4, 6]);
  assert.deepEqual([pipOf(158.4), pipOf(1.08)], [0.01, 0.0001]);
});
