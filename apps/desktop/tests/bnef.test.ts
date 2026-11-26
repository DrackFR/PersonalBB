// BNEF's pure part: pages and tails, chart scales, calculators. Run: node --experimental-strip-types tests/bnef.test.ts
import assert from "node:assert/strict";
import {
  arbitrage, arbitrageDay, breakEven, burn, carbonCost, crf, fromTails, lcoe, matches, PAGES, parseNum, rowTime, stack, tco, ticks, toTails, unionDates,
} from "../src/functions/bnef-core.ts";

const near = (a: number, b: number, e = 1e-6) => assert.ok(Math.abs(a - b) <= e, `${a} ≠ ${b}`);

// ---- pages
assert.deepEqual(fromTails([]), { page: "home", sub: "" });
assert.deepEqual(fromTails(["GRID"]), { page: "grid", sub: "overview" });
assert.deepEqual(fromTails(["grid", "pld"]), { page: "grid", sub: "pld" });
assert.deepEqual(fromTails(["GRID", "XX"]), { page: "grid", sub: "overview" });
assert.deepEqual(fromTails(["THEMES"]), { page: "themes", sub: "" });
assert.deepEqual(fromTails(["USER"]), { page: "other", sub: "" });
assert.deepEqual(fromTails(["NOPE"]), { page: "home", sub: "" });
for (const p of PAGES) for (const s of p.subs.length ? p.subs : [{ id: "" }]) assert.deepEqual(fromTails(toTails({ page: p.id, sub: s.id })), { page: p.id, sub: s.id });
assert.equal(new Set(PAGES.map((p) => p.tail)).size, PAGES.length);

// ---- rows
const now = new Date("2026-11-25T18:00:00Z");
assert.equal(rowTime("2026-11-25T16:05:00+00:00", now, "America/Sao_Paulo"), "13:05");
assert.equal(rowTime("2026-11-25T01:00:00+00:00", now, "America/Sao_Paulo"), "24/11");
assert.equal(rowTime("2026-11-25", now, "America/Sao_Paulo"), "25/11");
assert.equal(rowTime("2025-12-31", now, "America/Sao_Paulo"), "31/12/25");
assert.equal(rowTime(null, now, "UTC"), "—");
assert.equal(rowTime("x", now, "UTC"), "—");
assert.ok(matches("Geração eólica no Ceará", "eolica ceara"));
assert.ok(!matches("Governo corta gastos", "gás x"));
assert.ok(!matches("develop", "ev"));

// ---- scales
assert.deepEqual(ticks(0, 100, 5), [0, 20, 40, 60, 80, 100]);
assert.deepEqual(ticks(57, 89, 4), [50, 60, 70, 80, 90]);
assert.deepEqual(ticks(NaN, 1), []);
assert.ok(ticks(5, 5).length >= 2);
const L = [{ points: [["2024", 1], ["2025", 2]] as [string, number][] }, { points: [["2025", -3]] as [string, number][] }];
assert.deepEqual(unionDates(L), ["2024", "2025"]);
assert.deepEqual(stack(L, ["2024", "2025"]), [[{ lo: 0, hi: 1 }, { lo: 0, hi: 2 }], [{ lo: 1, hi: 1 }, { lo: -3, hi: 0 }]]);

// ---- numbers
for (const [s, x] of [["1.234,5", 1234.5], ["1,234.5", 1234.5], ["12,5", 12.5], [" 3 ", 3], ["-4.5", -4.5], ["", null], ["abc", null], ["1e9", null], ["1.2.3", null]] as const) assert.equal(parseNum(s), x, s);
near(crf(0.08, 20)!, 0.1018522);
assert.equal(crf(0, 20), 0.05);
assert.equal(crf(0.08, 0), null);

// ---- LCOE: without output loss it is the textbook (capex·CRF + fixed) / MWh + variable + fuel
const base = { capex: 1000, fixed: 20, variable: 1, fuel: null, eff: null, cf: 30, wacc: 8, life: 20, degr: null, co2: null, co2f: null };
const r = lcoe(base)!;
near(r.lcoe, (1000 * crf(0.08, 20)! + 20) / (8.76 * 0.3) + 1);
near(r.mwhYear, 2.628);
assert.ok(lcoe({ ...base, degr: 0.5 })!.lcoe > r.lcoe);
const ccgt = lcoe({ capex: 1000, fixed: 0, variable: 0, fuel: 4, eff: 50, cf: 60, wacc: 8, life: 30, degr: 0, co2: 50, co2f: 56.1 })!;
near(ccgt.fuel, 4 * 3.412142 / 0.5);
near(ccgt.carbon, 7.2 * 0.0561 * 50);
assert.equal(lcoe({ ...base, cf: null }), null);
assert.equal(lcoe({ ...base, fuel: 4 }), null); // a fuel without an efficiency
assert.equal(lcoe({ ...base, cf: 130 }), null);

// ---- storage: charge before discharge, skip losing days
const flat = new Array(24).fill(100);
assert.deepEqual(arbitrageDay(flat, 4, 0.85, 0), { profit: 0, buy: null, sell: null, cycled: false });
const duck = flat.map((_, h) => (h >= 10 && h < 14 ? 10 : h >= 18 && h < 22 ? 300 : 100));
const a = arbitrageDay(duck, 4, 0.9, 0)!;
near(a.profit, 0.9 * 1200 - 40);
assert.deepEqual([a.buy, a.sell, a.cycled], [10, 300, true]);
const reversed = duck.slice().reverse(); // dear first, cheap later: the cheap hours cannot feed the dear ones
assert.ok(arbitrageDay(reversed, 4, 0.9, 0)!.profit < a.profit);
assert.equal(arbitrageDay([...duck.slice(0, 23), null], 4, 0.9, 0), null);
const all = arbitrage({ "2026-01-01": { SE: duck }, "2026-01-02": { SE: flat }, "2026-01-03": { S: flat } }, "SE", 4, 0.9, 0)!;
assert.deepEqual([all.days.length, all.skipped, all.cycled], [2, 1, 1]);
near(all.perDay, all.total / 2);
assert.equal(arbitrage({}, "SE", 4, 0.9, 0), null);

// ---- TCO
const car = { km: 15000, years: 5, rate: 0, ev: { price: 150, use: 15, energy: 0.001, upkeep: 1, resale: 50 }, ice: { price: 100, use: 10, energy: 0.01, upkeep: 2, resale: 50 } };
const ev = tco(car, "ev")!, ice = tco(car, "ice")!;
near(ev.energy, 150 * 15 * 0.001 * 5);
near(ev.total, 150 + ev.energy + 5 - 75);
near(ice.energy, 150 * 10 * 0.01 * 5);
near(ev.perKm, ev.total / 75000);
assert.equal(breakEven(car), 4); // 50 more to buy, 2.25 + 1 a year against 15 + 2: 50 / 13.75 = 3.6 years
assert.equal(tco({ ...car, km: null }, "ev"), null);

// ---- emissions
near(burn("diesel", 1, "t")!.t, 43 * 74.1 / 1000);
near(burn("gas", 10, "MWh")!.t, 36 * 56.1 / 1000);
assert.equal(burn("gas", null, "MWh"), null);
assert.equal(burn("x", 1, "t"), null);
const cc = carbonCost("gas", 50, 100)!;
near(cc.t, 7.2 * 0.0561);
near(cc.cost, cc.t * 100);
assert.equal(carbonCost("gas", 0, 100), null);
console.log("ok - bnef");
