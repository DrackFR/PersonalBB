import assert from "node:assert/strict";
import { back, byFirm, performance, position } from "../src/functions/anr-core.ts";

assert.equal(back("2024-02-29", 12), "2023-02-28");
assert.equal(back("2026-03-31", 1), "2026-02-28");
const call = (date: string, to: string, firm = "Demo") => ({ date, to, firm, target: null });
const calls = [call("2026-01-01", "Buy"), call("2026-03-01", "Sell", "DEMO"), call("2026-03-05", "Hold", "Other")];
assert.deepEqual(byFirm(calls, "2026-03-02"), [[calls[1], calls[0]]]);
assert.equal(byFirm(calls, "2026-03-06").length, 2);
assert.equal(position("Market Perform"), 0);
assert.equal(position("Underweight"), -1);
assert.equal(position("Suspended"), null);
const prices = Array.from({ length: 61 }, (_, i) => ({
  date: new Date(Date.UTC(2026, 0, i + 1)).toISOString().slice(0, 10),
  value: i === 0 ? 100 : i === 60 ? 99 : 110,
}));
const start = prices[0].date;
assert.equal(performance([calls[0]], prices.slice(1), start), null);
assert.equal(performance([calls[1]], prices, start), null);
assert.equal(performance([call(start, "Neutral")], prices, start), 0);
assert.ok(Math.abs(performance([calls[1], calls[0]], prices, start)! - 0.21) < 1e-8);
console.log("ANR tests passed");
