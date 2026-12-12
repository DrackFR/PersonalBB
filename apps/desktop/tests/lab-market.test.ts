import assert from "node:assert/strict";
import {appendCapture, marketSteps, type Capture} from "../src/functions/lab-market-core.ts";

const received_at = "2026-12-01T11:00:00Z";
const trade = {type: "trade", trade_id: "a", price: 100, qty: 2, received_at};
const a: Capture = {
  symbol: "DEMO3", venue: "demo", fixture: true, as_of: received_at,
  events: [{type: "book", bid: 99, ask: 101, received_at}, trade],
};
const b = {...a, events: [trade, {...trade, trade_id: "b", inferred_id: true},
  {type: "disconnect", received_at: "2026-12-01T11:00:01Z"}]};
const combo = appendCapture(a, b);
assert.equal(a.events.length, 2);
assert.equal(combo.as_of, undefined);
assert.equal(combo.events.length, 4);
const steps = marketSteps(combo);
assert.equal(steps.length, 2);
assert.equal(steps[0].inferred, 1);
assert.equal(steps[0].book, "99 / 101");
assert.equal(steps[1].gaps, 1);
assert.equal(steps[1].book, "—");
assert.throws(() => appendCapture(a, {...b, fixture: false}));
assert.throws(() => appendCapture(a, {...b, instrument: "other"}));
assert.throws(() => marketSteps({...a, events: [{...trade, received_at: "bad"}]}));
assert.equal(marketSteps({...a, events: [trade, {...trade, received_at: "2026-12-01T11:00:30Z"}]})[1].gaps, 1);

// Phase labels follow the worker: resume -> open, disconnect -> unknown and the book is dropped.
const phases = marketSteps({...a, gap_seconds: 100, events: [
  {type: "halt", received_at: "2026-12-01T11:00:00Z"},
  {type: "resume", received_at: "2026-12-01T11:00:01Z"},
  {type: "book", bid: 9, ask: 10, received_at: "2026-12-01T11:00:02Z"},
  {type: "disconnect", received_at: "2026-12-01T11:00:03Z"}]});
assert.deepEqual(phases.map(p => p.phase), ["halt", "open", "open", "unknown"]);
assert.equal(phases[2].book, "9 / 10");
assert.equal(phases[3].book, "—");
