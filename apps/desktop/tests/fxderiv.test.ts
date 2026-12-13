// Covered-interest arithmetic and tails of XCCY / FXFA / EFP / XNDF.
// Run: node --import ./tests/resolve-ts.mjs --experimental-strip-types tests/fxderiv.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import { arbitrage, impliedBaseRate, marketPairOf, parityForward, parseDeriv } from "../src/functions/fxderiv-core.ts";

const near = (a: number, b: number, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);

test("parity forward and implied rate are inverses", () => {
  const legs = { spot: 1.08, rBase: 2, rQuote: 4, days: 90 };
  const forward = parityForward(legs);
  near(forward, 1.08 * (1 + 0.04 * 0.25) / (1 + 0.02 * 0.25));
  near(impliedBaseRate({ ...legs, forward }), 2, 1e-9);
});

test("a rich forward pays for lending the base currency", () => {
  const legs = { spot: 5.0, rBase: 4, rQuote: 12, days: 360 };
  const parity = parityForward(legs);
  const rich = arbitrage({ ...legs, forward: parity * 1.01 }, 1_000_000);
  assert.equal(rich.trade, "lend-base");
  near(rich.profit, parity * 0.01 * 1_000_000 * 1.04, 1e-3);
  assert.ok(rich.bp > 0 && rich.impliedBase < 4);
  assert.equal(arbitrage({ ...legs, forward: parity * 0.99 }, 1).trade, "lend-quote");
  assert.equal(arbitrage({ ...legs, forward: parity }, 1).trade, "none");
});

test("tails give the pair, the currency, the source and the family", () => {
  assert.deepEqual(parseDeriv(["usd/brl", "b3", "gov"]), { pair: "USDBRL", ccy: "BRL", source: "B3", family: "GOV", date: null });
  assert.deepEqual(parseDeriv(["EURUSD", "2026-12-10"]), { pair: "EURUSD", ccy: "EUR", source: "AUTO", family: "AUTO", date: "2026-12-10" });
  assert.equal(parseDeriv(["CHF"]).ccy, "CHF");
  assert.equal(parseDeriv(["OIS"]).ccy, null);
  assert.deepEqual([marketPairOf("EUR"), marketPairOf("JPY")], ["EURUSD", "USDJPY"]);
});
