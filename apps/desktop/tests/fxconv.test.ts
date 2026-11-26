import assert from "node:assert/strict";
import { test } from "node:test";
import { estimatePeriod, factor, meanRate, periodStart, rateOn, type Obs } from "../src/functions/fxconv-core.ts";

// PTAX closing offer of real sessions around a weekend (2026-11-20 was a holiday in São Paulo, the series skips it)
const usd: Obs[] = [{ date: "2026-11-18", value: 5.8 }, { date: "2026-11-19", value: 5.9 }, { date: "2026-11-23", value: null }, { date: "2026-11-24", value: 6.0 }];
const eur: Obs[] = [{ date: "2026-11-19", value: 6.49 }];

test("a date without a rate takes the last one, up to ten days", () => {
  assert.equal(rateOn(usd, "2026-11-22")?.rate, 5.9);
  assert.equal(rateOn(usd, "2026-11-23")?.from, "2026-11-19");
  assert.equal(rateOn(usd, "2026-12-03")?.rate, 6.0);
  assert.equal(rateOn(usd, "2026-12-10"), null);
  assert.equal(rateOn(usd, "2026-11-17"), null);
});

test("the mean needs the whole period covered", () => {
  const m = meanRate(usd, "2026-11-16", "2026-11-25")!;
  assert.ok(Math.abs(m.rate - 5.9) < 1e-12);
  assert.equal(m.n, 3);
  assert.equal(meanRate(usd, "2026-01-01", "2026-11-25"), null);
  assert.equal(meanRate(usd, "2026-11-16", "2026-12-31"), null);
});

test("pairs go through BRL", () => {
  assert.ok(Math.abs(factor({ USD: usd }, "BRL", "USD", null, "2026-11-19")!.rate - 1 / 5.9) < 1e-12);
  assert.equal(factor({ USD: usd }, "USD", "BRL", null, "2026-11-19")!.rate, 5.9);
  assert.ok(Math.abs(factor({ USD: usd, EUR: eur }, "USD", "EUR", null, "2026-11-19")!.rate - 5.9 / 6.49) < 1e-12);
  assert.equal(factor({}, "USD", "USD", null, "2026-11-19")!.rate, 1);
  assert.equal(factor({}, "BRL", "USD", null, "2026-11-19"), null);
});

test("period starts", () => {
  assert.equal(periodStart("2025-12-31", 12), "2025-01-01");
  assert.equal(periodStart("2026-09-30", 3), "2026-07-01");
  assert.equal(periodStart("2026-02-28", 3), "2025-12-01");
  assert.equal(periodStart("2025-09-27", 12), "2024-09-28");
  assert.deepEqual(estimatePeriod("2026T1"), ["2026-01-01", "2026-03-31"]);
  assert.deepEqual(estimatePeriod("2027"), ["2027-01-01", "2027-12-31"]);
  assert.equal(estimatePeriod("x"), null);
});
