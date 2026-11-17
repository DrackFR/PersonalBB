// Shared security header: market-state derivation, price / change formatting, direction, freshness dot state, quote from bars.
// Run: node --experimental-strip-types --no-warnings tests/sechead.test.ts
import assert from "node:assert/strict";

const { marketPhase, exchangeLabel, fmtNum, priceDigits, changeOf, formatChange, freshnessState, quoteFromBars } =
  await import("../src/shell/sechead-logic.ts");

// ---- market state
const open = { open: true }, before = { open: false, reason: "before" }, after = { open: false, reason: "after" };
assert.equal(marketPhase("B3", open), "open");
assert.equal(marketPhase("NYSE", before), "pre");
assert.equal(marketPhase("NYSE", after), "after");
assert.equal(marketPhase("B3", { open: false, reason: "holiday" }), "closed");
assert.equal(marketPhase("B3", { open: false, reason: "weekend" }), "closed");
assert.equal(marketPhase("B3", { open: false }), "closed", "closed with no reason is closed, not pre/after");
assert.equal(marketPhase("B3", { open: false, reason: null }), "closed");
assert.equal(marketPhase("B3", { open: true, reason: "before" }), "open", "open wins over a stale reason");
assert.equal(marketPhase("B3", undefined), "unknown", "hours not loaded yet");
assert.equal(marketPhase("B3", null), "unknown");
assert.equal(marketPhase(null, open), "unknown", "macro series have no market");
assert.equal(marketPhase("CRYPTO", undefined), "live", "24/7 markets need no hours");
assert.equal(marketPhase("PERP", after), "live");

assert.equal(exchangeLabel("B3"), "B3");
assert.equal(exchangeLabel("NYSE"), "US");
assert.equal(exchangeLabel("CRYPTO"), "Crypto");
assert.equal(exchangeLabel("PERP"), "Perp");
assert.equal(exchangeLabel(null), "");

// ---- numbers
assert.equal(fmtNum(1234.5, 2, "en-US"), "1,234.50");
assert.equal(fmtNum(1234.5, 2, "pt-BR"), "1.234,50");
assert.equal(fmtNum(null, 2, "en-US"), "—");
assert.equal(fmtNum(undefined, 2, "en-US"), "—");
assert.equal(fmtNum(Number.NaN, 2, "en-US"), "—");
assert.equal(fmtNum(Infinity, 2, "en-US"), "—");
assert.equal(priceDigits(38.52), 2);
assert.equal(priceDigits(0.1234), 4);
assert.equal(priceDigits(-0.5), 4);
assert.equal(priceDigits(null), 2);

// ---- change between two closes
let c = changeOf(110, 100);
assert.equal(c.chg, 10);
assert.equal(c.pct, 10);
c = changeOf(90, 100);
assert.equal(c.chg, -10);
assert.equal(c.pct, -10);
assert.deepEqual(changeOf(5, 0), { chg: 5, pct: null }, "no percentage over a zero close");
assert.deepEqual(changeOf(5, null), { chg: null, pct: null });
assert.deepEqual(changeOf(null, 5), { chg: null, pct: null });
assert.deepEqual(changeOf(5, undefined), { chg: null, pct: null });

// ---- change text and direction (green / red only for up / down)
let f = formatChange(0.31, 0.82, { locale: "pt-BR" });
assert.deepEqual(f, { abs: "+0,31", pct: "+0,82%", dir: "up" });
f = formatChange(-1.2, -1.05, { locale: "en-US" });
assert.deepEqual(f, { abs: "-1.20", pct: "-1.05%", dir: "down" });
f = formatChange(0, 0, { locale: "en-US" });
assert.deepEqual(f, { abs: "0.00", pct: "0.00%", dir: "flat" });
f = formatChange(-0.001, -0.004, { locale: "en-US" });
assert.deepEqual(f, { abs: "0.00", pct: "0.00%", dir: "flat" }, "rounds to zero: no sign, not coloured");
f = formatChange(0.00004, 0.5, { locale: "en-US", digits: 4 });
assert.deepEqual(f, { abs: "0.0000", pct: "+0.50%", dir: "up" }, "0.00004 rounds to zero at 4 decimals; the percentage still shows the direction");
f = formatChange(null, null, { locale: "pt-BR" });
assert.deepEqual(f, { abs: "—", pct: "—", dir: null });
f = formatChange(undefined, 1.5, { locale: "en-US" });
assert.deepEqual(f, { abs: "—", pct: "+1.50%", dir: "up" }, "the percentage decides the direction when the absolute change is missing");
f = formatChange(2, null, { locale: "en-US" });
assert.deepEqual(f, { abs: "+2.00", pct: "—", dir: "up" });
f = formatChange(Number.NaN, Number.NaN, { locale: "en-US" });
assert.deepEqual(f, { abs: "—", pct: "—", dir: null });
f = formatChange(1234.5, 3.2, { locale: "pt-BR" });
assert.equal(f.abs, "+1.234,50");
f = formatChange(-0.00123, -1.2, { locale: "en-US", digits: 4 });
assert.deepEqual(f, { abs: "-0.0012", pct: "-1.20%", dir: "down" });

// ---- freshness dot
const NOW = Date.parse("2026-11-17T12:00:00Z");
const ago = (min: number) => new Date(NOW - min * 60_000).toISOString();
assert.equal(freshnessState({ nowMs: NOW }), "unknown");
assert.equal(freshnessState({ nowMs: NOW, ingested: "not a date" }), "unknown");
assert.equal(freshnessState({ nowMs: NOW, ingested: ago(10) }), "fresh");
assert.equal(freshnessState({ nowMs: NOW, ingested: ago(60 * 25) }), "stale", "older than the default 24 h");
assert.equal(freshnessState({ nowMs: NOW, ingested: ago(60 * 25), maxAgeMin: 60 * 48 }), "fresh");
assert.equal(freshnessState({ nowMs: NOW, ingested: ago(10), stale: true }), "stale");
assert.equal(freshnessState({ nowMs: NOW, badge: "fresh" }), "fresh");
assert.equal(freshnessState({ nowMs: NOW, badge: "fresh", ingested: ago(60 * 99) }), "fresh", "the function's own badge wins over the age");
assert.equal(freshnessState({ nowMs: NOW, badge: "fresh", stale: true }), "stale", "a stale answer beats a fresh badge");
assert.equal(freshnessState({ nowMs: NOW, badge: "fresh", cached: true }), "stale", "the cached last-good copy is stale");
assert.equal(freshnessState({ nowMs: NOW, badge: "stale" }), "stale");
assert.equal(freshnessState({ nowMs: NOW, badge: "fixture", cached: true }), "fixture");
assert.equal(freshnessState({ nowMs: NOW, badge: "manual" }), "manual");
assert.equal(freshnessState({ nowMs: NOW, badge: "error", ingested: ago(1) }), "error");

// ---- quote from daily bars (oldest first)
assert.equal(quoteFromBars([]), null);
assert.equal(quoteFromBars([{ date: "2026-11-14", close: null }]), null);
let q = quoteFromBars([{ date: "2026-11-13", close: 100 }, { date: "2026-11-14", close: 102, volume: 5000, source: "brapi" }]);
assert.deepEqual(q, { last: 102, chg: 2, pct: 2, date: "2026-11-14", volume: 5000, source: "brapi" });
q = quoteFromBars([{ date: "2026-11-14", close: 102 }]);
assert.deepEqual(q, { last: 102, chg: null, pct: null, date: "2026-11-14", volume: null, source: null }, "a single bar has no change");
q = quoteFromBars([{ date: "2026-11-12", close: 100 }, { date: "2026-11-13", close: 101 }, { date: "2026-11-14", close: null }]);
assert.equal(q?.last, 101, "a trailing bar without a close is skipped");
assert.equal(q?.date, "2026-11-13");

console.log("sechead ok");
