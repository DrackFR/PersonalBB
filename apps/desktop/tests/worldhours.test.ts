// Trading hours of the exchanges outside the worker's list (src/shell/worldhours.ts).
// Run: node --experimental-strip-types --no-warnings tests/worldhours.test.ts
import assert from "node:assert/strict";
import { easter, instant, localTime, worldMarketOf, worldState } from "../src/shell/worldhours.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const at = (iso: string) => new Date(iso);

ok("the exchange of a Yahoo id", () => {
  assert.equal(worldMarketOf("SAP.DE.YF"), "XETRA");
  assert.equal(worldMarketOf("7203.T.YF"), "TSE");
  assert.equal(worldMarketOf("HSBA.L.YF"), "LSE");
  assert.equal(worldMarketOf("0700.HK.YF"), "HKEX");
  assert.equal(worldMarketOf("IDX_N225.YF"), "TSE");
  assert.equal(worldMarketOf("IDX_GSPC.YF"), "NYSE");
  assert.equal(worldMarketOf("PETR4.SA.YF"), "B3");
  assert.equal(worldMarketOf("EURUSD_X.YF"), "FX");
  assert.equal(worldMarketOf("CL_F.YF"), "CME");
  assert.equal(worldMarketOf("KC_F.YF"), null, "ICE coffee does not trade on Globex");
  assert.equal(worldMarketOf("SPY.YF"), null);
  assert.equal(worldMarketOf("PETR4"), null);
});

ok("Easter and local clocks", () => {
  assert.equal(easter(2026).toISOString().slice(0, 10), "2026-04-05");
  assert.equal(easter(2027).toISOString().slice(0, 10), "2027-03-28");
  assert.equal(localTime("Asia/Tokyo", at("2026-11-25T00:30:00Z")).min, 9 * 60 + 30);
  assert.equal(instant("Europe/London", 2026, 7, 1, 8 * 60).toISOString(), "2026-07-01T07:00:00.000Z");
  assert.equal(instant("Europe/London", 2026, 12, 1, 8 * 60).toISOString(), "2026-12-01T08:00:00.000Z");
});

ok("open, lunch break, closed, next open", () => {
  const de = worldState("XETRA", at("2026-11-25T10:00:00Z"));
  assert.equal(de.open, true);
  assert.equal(de.closes_at, "2026-11-25T16:30:00.000Z");
  const tse = worldState("TSE", at("2026-11-25T03:00:00Z")); // 12:00 in Tokyo
  assert.deepEqual([tse.open, tse.reason, tse.opens_at], [false, "break", "2026-11-25T03:30:00.000Z"]);
  const hk = worldState("HKEX", at("2026-11-25T09:00:00Z"));
  assert.deepEqual([hk.open, hk.reason, hk.opens_at, hk.holidays], [false, "after", "2026-11-26T01:30:00.000Z", false]);
  const sat = worldState("LSE", at("2026-11-28T10:00:00Z"));
  assert.deepEqual([sat.open, sat.reason, sat.opens_at], [false, "weekend", "2026-11-30T08:00:00.000Z"]);
});

ok("holidays: London, Frankfurt, Tokyo, Toronto, Sydney", () => {
  assert.equal(worldState("LSE", at("2026-08-31T10:00:00Z")).reason, "holiday");       // summer bank holiday
  assert.equal(worldState("LSE", at("2026-12-28T10:00:00Z")).reason, "holiday");       // 26 Dec is a Saturday
  assert.equal(worldState("XETRA", at("2026-12-24T10:00:00Z")).reason, "holiday");
  assert.equal(worldState("EURONEXT", at("2026-12-24T10:00:00Z")).open, true);         // half day, not modelled
  assert.equal(worldState("XETRA", at("2026-05-25T10:00:00Z")).open, true);            // Whit Monday trades
  assert.equal(worldState("SIX", at("2026-05-25T10:00:00Z")).reason, "holiday");
  assert.equal(worldState("STO", at("2026-06-19T10:00:00Z")).reason, "holiday");       // Midsummer Eve
  assert.equal(worldState("TSE", at("2026-05-06T01:00:00Z")).reason, "holiday");       // 3 May 2026 is a Sunday
  assert.equal(worldState("TSE", at("2026-09-22T01:00:00Z")).reason, "holiday");       // between two holidays
  assert.equal(worldState("TSE", at("2026-11-24T01:00:00Z")).open, true);
  assert.equal(worldState("TSX", at("2026-10-12T15:00:00Z")).reason, "holiday");       // Thanksgiving
  assert.equal(worldState("ASX", at("2026-01-26T01:00:00Z")).reason, "holiday");
});

ok("currencies and Globex run through the week", () => {
  assert.equal(worldState("FX", at("2026-11-25T03:00:00Z")).open, true);
  assert.equal(worldState("FX", at("2026-11-25T03:00:00Z")).closes_at, "2026-11-27T22:00:00.000Z");
  const sat = worldState("FX", at("2026-11-28T12:00:00Z"));
  assert.deepEqual([sat.open, sat.opens_at], [false, "2026-11-29T22:00:00.000Z"]);
  assert.equal(worldState("FX", at("2026-11-29T22:30:00Z")).open, true);
  const rest = worldState("CME", at("2026-11-25T22:30:00Z")); // 17:30 in New York
  assert.deepEqual([rest.open, rest.opens_at], [false, "2026-11-25T23:00:00.000Z"]);
  assert.equal(worldState("CME", at("2026-11-25T23:30:00Z")).open, true);
  assert.equal(worldState("CME", at("2026-11-29T22:30:00Z")).open, false);
});

console.log(`${n} world-hours tests passed`);
