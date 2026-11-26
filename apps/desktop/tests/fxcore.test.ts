// FX core (src/functions/fxcore.ts, crpr-core.ts). Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/fxcore.test.ts
import assert from "node:assert/strict";
import {
  addBiz, blackCall, brokenDate, buildForwards, cdf, commonFamily, crossSet, forwardTouch, fromIso, garmanKohlhagen, growth, horizonRows, invCdf, iso, knotForward, nearestSmile, pairFromTails, pairOf, parityRate, parseAmount,
  probAbove, quantile, quotedAt, rateAt, scenarioProbability, spotDate, strikeOfDelta, tenorDate, termVol, toCurve, touch, typedDate, zonedIso, type CcyCurves, type Dist,
} from "../src/functions/fxcore.ts";
import { ratingNotch, scaleLabel } from "../src/functions/crpr-core.ts";

const near = (x: number, y: number, eps = 1e-6) => assert.ok(Math.abs(x - y) <= eps, `${x} != ${y}`);

// pairs
assert.deepEqual(pairOf("JPY", "USD"), ["USD", "JPY"]);
assert.deepEqual(pairFromTails(["EURUSD_X.YF"]), ["EUR", "USD"]);
assert.deepEqual(pairFromTails(["EURUSD=X"]), ["EUR", "USD"]);
assert.deepEqual(pairFromTails(["BRL"]), ["USD", "BRL"]);
assert.equal(pairFromTails(["CALC"]), null);

// dates: Thanksgiving 2026-11-26 moves a EURUSD spot traded on the 25th
const cal = new Set(["2026-11-26", "2026-12-25"]);
assert.equal(iso(spotDate("EUR", "USD", fromIso("2026-11-25"), cal)), "2026-11-30");
assert.equal(iso(spotDate("EUR", "USD", fromIso("2026-11-25"), new Set())), "2026-11-27");
assert.equal(iso(spotDate("USD", "CAD", fromIso("2026-11-25"), new Set())), "2026-11-26");
assert.equal(iso(tenorDate("1M", fromIso("2026-11-30"), fromIso("2026-11-25"), new Set())), "2026-12-31"); // end-of-month rule
assert.equal(iso(addBiz(fromIso("2026-12-24"), 1, cal)), "2026-12-28");
assert.equal(iso(typedDate("31/12/2026", "pt")!), "2026-12-31");
assert.equal(iso(typedDate("12/31/26", "en")!), "2026-12-31");
assert.equal(typedDate("31/02/2026", "pt"), null);
assert.equal(zonedIso("2026-11-25", "14:30", "America/New_York"), "2026-11-25T19:30:00.000Z");
assert.equal(zonedIso("2026-07-01", "09:00:00", "Europe/London"), "2026-07-01T08:00:00.000Z");
assert.equal(zonedIso("2026-07-01", "25:00", "UTC"), null);

// curves: rates reported to the DTCC repository on 2026-11-24 (zero rates, ACT/365)
const usd: CcyCurves = { ccy: "USD", date: "2026-11-25", policy: { value: 3.875, date: "2026-11-24", prev: 4.125, changed: "2026-09-17", series: "BIS:WS_CBPOL.D.US" },
  families: { OIS: { pts: [[0.08219, 4.12856, 4.072, 15, "2026-11-24"], [0.24932, 4.27207, 4.21355, 36, "2026-11-24"], [0.50137, 4.41989, 4.35934, 27, "2026-11-24"], [1, 4.61196, 4.54878, 113, "2026-11-24"], [10.00548, 4.57587, 4.50253, 140, "2026-11-24"]], source: "DTCC SDR", index: "USD-SOFR-COMPOUND", asof: "2026-11-24" } }, basis: [], three: null, ten: null };
const eur: CcyCurves = { ...usd, ccy: "EUR", families: { OIS: { pts: [[0.08219, 2.48012, 2.44615, 1, "2026-11-24"], [0.24932, 2.66551, 2.629, 4, "2026-11-24"], [0.50137, 2.78287, 2.74475, 3, "2026-11-24"], [1, 2.94334, 2.90302, 3, "2026-11-24"], [10.00548, 3.15779, 3.10325, 10, "2026-11-24"]], source: "DTCC SDR", index: "EUR-EuroSTR-COMPOUND", asof: "2026-11-24" } }, basis: [[0.249, -2.375, 3, "2026-11-24"], [1, -2.5, 2, "2026-11-24"], [10, -3.75, 21, "2026-11-24"]] };
assert.equal(commonFamily(usd, eur), "OIS");
assert.equal(commonFamily(usd, { ...eur, families: { MM: { pts: [[0.0027, 2.5, 2.5, null, "x"]], source: "BIS", index: null, asof: "x" } } }), null); // never two kinds
const cq = toCurve(usd, "OIS")!, cb = toCurve(eur, "OIS")!;
near(rateAt(cq, 1)!, 4.61196);
near(quotedAt(cq, 1)!, 4.54878);
assert.equal(quotedAt(cq, 0)!, 3.875);
assert.equal(quotedAt(cq, 30), null);                                             // nothing invented beyond the last point
near(parityRate(cb, 1)!, 2.94334 - 0.025, 1e-9);                                  // the traded basis enters parity
near(growth(5, 365), 1.05);
const today = fromIso("2026-11-25");
const f = buildForwards({ base: "EUR", quote: "USD", mid: 1.0988, bid: 1.09878, ask: 1.09882, cb, cq, today, cal });
const r1 = f.rows.find((x) => x.tenor === "1Y")!;
assert.ok(r1.pts > 170 && r1.pts < 190, `1Y points ${r1.pts}`);
assert.equal(r1.ptsBid, null);                                                    // no invented bid/ask of points
near(r1.ask! - r1.bid!, 0.00004, 1e-9);                                           // the outright keeps the spot's own spread
assert.ok(Math.abs(r1.iy! - parityRate(cb, r1.days / 365)!) < 0.01);              // implied yield = curve + basis
const bk = brokenDate(f, fromIso("2027-05-27"))!;
assert.ok(bk.pts > f.rows.find((x) => x.tenor === "5M")!.pts && bk.pts < f.rows.find((x) => x.tenor === "9M")!.pts);
assert.equal(brokenDate(f, fromIso("2050-01-03")), null);

// a market source: points between its dates, nothing beyond without `extend`
const market = { rows: [{ date: "2026-12-16", points: 0.0011 }, { date: "2027-03-17", points: 0.0051 }], date: "2026-11-25", source: "CME" };
const m1 = buildForwards({ base: "EUR", quote: "USD", mid: 1.0988, cb, cq, today, cal, market, marketName: "CME" });
assert.ok(!m1.rows.some((x) => x.tenor === "1Y"));
assert.equal(m1.rows.find((x) => x.tenor === "1M")!.src, "CME");
const m2 = buildForwards({ base: "EUR", quote: "USD", mid: 1.0988, cb, cq, today, cal, market, marketName: "CME", extend: true });
assert.equal(m2.rows.find((x) => x.tenor === "1Y")!.src, "CIP");
assert.ok(m2.rows.find((x) => x.tenor === "6M")!.pts > 51);
assert.equal(m1.rows.find((x) => x.tenor === "SP")!.ask, null);                   // no composite, no bid/ask

// cross through a third currency
const c = crossSet(f, buildForwards({ base: "USD", quote: "JPY", mid: 159, bid: 158.99, ask: 159.01, cb: cq, cq: cb, today, cal }));
near(c.spotMid, 1.0988 * 159, 1e-9);
assert.equal(c.rows.find((x) => x.tenor === "SP")!.bid!.toFixed(4), (1.09878 * 158.99).toFixed(4));

// distribution
near(cdf(0), 0.5, 1e-6);
near(cdf(1.96), 0.975, 1e-4);
near(invCdf(0.975), 1.95996, 1e-4);
near(touch(0, 0, 0.1, 1), 1);
near(touch(0.1, 0, 0.1, 1), 2 * (1 - cdf(1)), 1e-4);                              // reflection principle, no drift
const d0: Dist = { f: 1.1, vol: 0.07, t: 0.25, smile: null };
near(probAbove(d0, quantile(d0, 0.3)), 0.7, 1e-6);
const sdv = 0.07 * 0.5;
near(probAbove(d0, 1.1 * Math.exp(-sdv)) - probAbove(d0, 1.1 * Math.exp(sdv)), 0.6827, 2e-3);
const flat: Dist = { ...d0, smile: [0.07, 0, 0] };
near(probAbove(flat, 1.12), probAbove(d0, 1.12), 1e-3);                           // a flat smile is the lognormal
const skew: Dist = { ...d0, smile: [0.07, -0.006, 0.003] };
assert.ok(1 - probAbove(skew, 1.0) > 1 - probAbove(d0, 1.0));                     // a put skew fattens the left tail
near(blackCall(1.1, 1.1, 0.07, 0.25), 1.1 * (2 * cdf(0.0175) - 1), 1e-6);
near(forwardTouch(1.1, 1.15, 1.1, 1.1, 0.07, 0, 0.25), touch(Math.log(1.15 / 1.1), -(0.07 ** 2) / 2, 0.07, 0.25), 1e-9);
assert.ok(forwardTouch(1.1, 1.15, 1.1, 1.1, 0.07, 0.1, 0.25) < forwardTouch(1.1, 1.15, 1.1, 1.1, 0.07, 0, 0.25) + 5e-3);

// term structure: variance linear in time, flat beyond
near(termVol([{ days: 30, atm: 6 }, { days: 90, atm: 8 }], 30)!, 6);
near(termVol([{ days: 30, atm: 6 }, { days: 90, atm: 8 }], 60)!, Math.sqrt((36 * 30 + (64 * 90 - 36 * 30) / 2) / 60));
near(termVol([{ days: 30, atm: 6 }], 400)!, 6);
assert.equal(termVol([], 30), null);
assert.equal(nearestSmile([{ days: 30, smile: [0.06, 0, 0], tenor: "1M" }, { days: 365, smile: null }], 365), null);
assert.equal(nearestSmile([{ days: 91, smile: [0.06, 0, 0], tenor: "3M" }], 120)!.tenor, "3M");

// options: put-call parity and delta strikes
const g = { spot: 1.1, strike: 1.12, vol: 0.07, t: 0.5, dfBase: 1 / 1.014, dfQuote: 1 / 1.022, pip: 1e4 };
const call = garmanKohlhagen({ ...g, call: true }), put = garmanKohlhagen({ ...g, call: false });
near(call.price - put.price, g.spot * g.dfBase - g.strike * g.dfQuote, 1e-7);
near(call.delta - put.delta, g.dfBase, 1e-6);
const k25 = strikeOfDelta({ call: true, delta: 0.25, spot: 1.1, vol: 0.07, t: 0.5, dfBase: g.dfBase, dfQuote: g.dfQuote });
near(garmanKohlhagen({ ...g, strike: k25, call: true }).delta, 0.25, 1e-4);

// calculator
const base = { spot: 1.1, level1: null, level2: null, pct: null, f1: 1.1, f2: 1.11, vol: 0.08, t1: 0, t2: 0.5 };
near(scenarioProbability({ ...base, scenario: "above", level1: 1.11 })! + scenarioProbability({ ...base, scenario: "below", level1: 1.11 })!, 1, 1e-9);
assert.ok(scenarioProbability({ ...base, scenario: "between", level1: 1.05, level2: 1.15 })! > 0.5);
near(scenarioProbability({ ...base, scenario: "between", level1: 1.15, level2: 1.05 })!, scenarioProbability({ ...base, scenario: "between", level1: 1.05, level2: 1.15 })!, 1e-12);
assert.equal(scenarioProbability({ ...base, scenario: "touch", level1: 1.1 }), 1);
near(scenarioProbability({ ...base, scenario: "gain", pct: 2 })!, scenarioProbability({ ...base, scenario: "touch", level1: 1.1 * 1.02 })!, 1e-12);
assert.equal(scenarioProbability({ ...base, scenario: "loss", pct: 100 }), null);
assert.equal(scenarioProbability({ ...base, scenario: "touch", level1: 1.2, past: { hi: 1.21, lo: 1.05 } }), 1);   // already reached
assert.equal(scenarioProbability({ ...base, scenario: "touch", level1: null }), null);
assert.equal(scenarioProbability({ ...base, scenario: "touch", level1: 1.2, t1: 0.6 }), null);                       // starts after it ends

// FXFM's dates
const hr = horizonRows(today, cal);
assert.deepEqual(hr.filter((x) => x.kind === "period").map((x) => x.label), ["Q4 26", "Q1 27", "Q2 27", "Q3 27", "2027", "2028", "2029"]);
assert.ok(hr.every((x, i) => !i || x.date >= hr[i - 1].date));
assert.equal(knotForward([[30, 1.1, "CIP"], [365, 1.2, "CIP"]], 1, 15)!.f, 1.05);
assert.equal(knotForward([[30, 1.1, "CIP"]], 1, 400), null);

// amounts and ratings
for (const [x, y] of [["1,000,000", 1e6], ["1.000.000,50", 1000000.5], ["2500.75", 2500.75], ["10m", 1e7], ["1,5", 1.5], ["250k", 250000], ["abc", null], ["", null]] as [string, number | null][]) assert.equal(parseAmount(x), y, x);
assert.equal(ratingNotch("Baa3"), ratingNotch("BBB-"));
assert.equal(ratingNotch("Aaa"), 21);
assert.equal(ratingNotch("RD"), 0);
assert.equal(ratingNotch(null), null);
assert.equal(scaleLabel(12)[1], "Investment grade");
console.log("fxcore ok");
