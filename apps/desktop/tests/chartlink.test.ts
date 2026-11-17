// Linked charts, pure logic: timestamps, nearest-bar lookup, range clamping, the pub/sub hub (groups, echo suppression,
// ungrouped / disabled members), mount decisions and the per-panel preference.
// Run: node --experimental-strip-types --no-warnings tests/chartlink.test.ts
import assert from "node:assert/strict";
import type { LinkMember, SecRange } from "../src/functions/chartlink-logic.ts";

const k = await import("../src/functions/chartlink-logic.ts");
const DAY = 86400;
const d = (iso: string) => Date.parse(`${iso}T00:00:00Z`) / 1000;

// ---- toSec / fromSec
assert.equal(k.toSec("2024-03-05"), d("2024-03-05") + k.DAY_MID, "a date is midday UTC");
assert.equal(k.toSec(1_700_000_000), 1_700_000_000);
assert.equal(k.toSec({ year: 2024, month: 3, day: 5 }), d("2024-03-05") + k.DAY_MID);
assert.equal(k.toSec(undefined), null);
assert.equal(k.toSec("not a date"), null);
assert.equal(k.toSec(NaN), null);
assert.equal(k.fromSec(d("2024-03-05"), "date"), "2024-03-05");
assert.equal(k.fromSec(d("2024-03-05") + k.DAY_MID, "date"), "2024-03-05");
assert.equal(k.fromSec(d("2024-03-05") + 86399, "date"), "2024-03-05", "any time of the day maps to its date");
assert.equal(k.fromSec(1_700_000_000, "ts"), 1_700_000_000);
assert.equal(k.toSec(k.fromSec(d("2021-12-31") + k.DAY_MID, "date")), d("2021-12-31") + k.DAY_MID, "date round trip");

// ---- nearestIndex: weekday bars (gaps over the weekend), ties go to the earlier bar
const days = ["2024-03-01", "2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"].map(d); // Fri, Mon..Fri
assert.equal(k.nearestIndex(days, d("2024-03-05")), 2, "exact");
assert.equal(k.nearestIndex(days, d("2024-03-02")), 0, "Saturday is 1 day from Fri, 2 from Mon");
assert.equal(k.nearestIndex(days, d("2024-03-03")), 1, "Sunday is nearer Monday");
assert.equal(k.nearestIndex([0, 10], 5), 0, "tie -> earlier bar");
assert.equal(k.nearestIndex(days, d("2000-01-01")), 0, "before the data -> first");
assert.equal(k.nearestIndex(days, d("2030-01-01")), 5, "after the data -> last");
assert.equal(k.nearestIndex([], 1), -1);
assert.equal(k.nearestIndex([7], 1000), 0);
assert.equal(k.nearestIndex(days, NaN), -1);

// ---- nearestWithin: beyond the data by more than half the edge spacing -> -1
assert.equal(k.nearestWithin(days, d("2024-03-05")), 2);
assert.equal(k.nearestWithin(days, d("2024-03-08") + 6 * 3600), 5, "within half the last bar's spacing");
assert.equal(k.nearestWithin(days, d("2024-03-09")), -1, "a full day past the last bar (spacing 1 day)");
assert.equal(k.nearestWithin(days, d("2024-03-12")), -1, "a week after the data");
assert.equal(k.nearestWithin(days, d("2024-02-01")), -1, "a month before the data");
assert.equal(k.nearestWithin([], 5), -1);
assert.equal(k.nearestWithin([100], 100), 0);
assert.equal(k.nearestWithin([100], 101), -1, "single bar: only its own timestamp");

// ---- daily vs intraday on the same day: the intraday bar's day is nearest to the daily bar of that day
const intra = [d("2024-03-05") + 13 * 3600, d("2024-03-05") + 14 * 3600, d("2024-03-06") + 13 * 3600];
assert.equal(k.nearestWithin(intra, d("2024-03-05") + 14 * 3600 - 10), 1);
assert.equal(k.dayMid(d("2024-03-05")), d("2024-03-05") + k.DAY_MID);
assert.equal(k.dayMid(d("2024-03-05") + 86399), d("2024-03-05") + k.DAY_MID);
assert.equal(k.dayMid(d("2024-03-06") - 1), d("2024-03-05") + k.DAY_MID);
const dailyMid = days.map((x) => x + k.DAY_MID);
for (const x of [d("2024-03-05"), d("2024-03-05") + 13 * 3600, d("2024-03-05") + 86399]) {
  assert.equal(k.nearestIndex(dailyMid, k.dayMid(x)), 2, "any intraday timestamp finds its own day on a daily chart (even 00:00)");
}
assert.equal(k.nearestIndex(intra, dailyMid[2]), 0, "a daily bar (midday) lands on the nearest intraday bar of that day");

// ---- clampRange
const r1 = k.clampRange(days, { from: d("2024-03-04"), to: d("2024-03-07") })!;
assert.deepEqual([r1.i0, r1.i1], [1, 4]);
assert.deepEqual(r1.range, { from: d("2024-03-04"), to: d("2024-03-07") });
const r2 = k.clampRange(days, { from: d("2023-01-01"), to: d("2025-01-01") })!;
assert.deepEqual([r2.i0, r2.i1], [0, 5], "wider than the data: clamped to all of it");
const r3 = k.clampRange(days, { from: d("2024-03-06") - 3600, to: d("2025-01-01") })!;
assert.deepEqual([r3.i0, r3.i1], [3, 5], "snapped to bars; open end clamped");
assert.equal(k.clampRange(days, { from: d("2025-01-01"), to: d("2025-02-01") }), null, "after the data");
assert.equal(k.clampRange(days, { from: d("2020-01-01"), to: d("2020-02-01") }), null, "before the data");
assert.equal(k.clampRange(days, { from: d("2024-03-05"), to: d("2024-03-05") + 100 }), null, "less than two bars");
assert.equal(k.clampRange([d("2024-03-05")], { from: 0, to: 1e12 }), null, "one-bar chart cannot take a range");
assert.deepEqual(k.clampRange(days, { from: d("2024-03-07"), to: d("2024-03-04") })!.range, { from: d("2024-03-04"), to: d("2024-03-07") }, "reversed range");
assert.equal(k.clampRange(days, { from: NaN, to: 1 }), null);
// a 5Y chart's window onto a 1Y chart's data: by timestamp, not by index
const long = Array.from({ length: 1700 }, (_, i) => d("2020-01-01") + i * DAY);
const short = Array.from({ length: 250 }, (_, i) => d("2024-01-01") + i * DAY);
const win = { from: d("2024-02-01"), to: d("2024-03-01") };
const onLong = k.clampRange(long, win)!, onShort = k.clampRange(short, win)!;
assert.deepEqual(onLong.range, win);
assert.deepEqual(onShort.range, win);
assert.notEqual(onLong.i0, onShort.i0, "same timestamps, different indexes");
assert.equal(k.clampRange(short, { from: d("2021-01-01"), to: d("2022-01-01") }), null, "a window the short chart has no data for");

// ---- extent / sameRange / tolerance
assert.deepEqual(k.extent(days), { from: days[0], to: days[5] });
assert.equal(k.extent([5]), null);
assert.ok(k.sameRange({ from: 0, to: 100 }, { from: 5, to: 95 }, 10));
assert.ok(!k.sameRange({ from: 0, to: 100 }, { from: 5, to: 120 }, 10));
assert.ok(k.sameRange(null, null, 1) && !k.sameRange(null, { from: 0, to: 1 }, 1));
assert.equal(k.barTolerance(long), DAY);
assert.equal(k.barTolerance([1]), 60);
assert.equal(k.barTolerance([0, 1, 2]), 60, "never below a minute");

// ---- mountAction
const R: SecRange = { from: 1, to: 2 };
assert.equal(k.mountAction(undefined, "1Y|DAILY", null), "none", "first mount, nobody has a view yet");
assert.equal(k.mountAction(undefined, "1Y|DAILY", R), "apply", "first mount joins the group's view");
assert.equal(k.mountAction("1Y|DAILY", "1Y|DAILY", R), "apply", "same period (ticker change, indicator toggle): keep the group's view");
assert.equal(k.mountAction("1Y|DAILY", "1Y|DAILY", null), "none");
assert.equal(k.mountAction("1Y|DAILY", "5Y|DAILY", R), "publish", "the user picked another period");
assert.equal(k.mountAction("1Y|DAILY", "5Y|DAILY", null), "publish");

// ---- hub
type Log = { cross: (number | null)[]; range: SecRange[] };
function mk(group: string | null, over: Partial<LinkMember> = {}): LinkMember & { log: Log; setGroup(g: string | null): void; setOn(b: boolean): void } {
  const log: Log = { cross: [], range: [] };
  let g = group, on = true;
  const m = { log, group: () => g, enabled: () => on, setGroup: (x: string | null) => { g = x; }, setOn: (b: boolean) => { on = b; },
              onCrosshair: (s: number | null) => { log.cross.push(s); }, onRange: (r: SecRange) => { log.range.push(r); }, ...over };
  return m;
}

{
  const hub = k.createHub();
  const a = mk("A"), b = mk("A"), c = mk("B"), u = mk(null), u2 = mk(null);
  [a, b, c, u, u2].forEach((m) => hub.join(m));
  hub.crosshair(a, 10);
  assert.deepEqual(b.log.cross, [10], "same group receives");
  assert.deepEqual(a.log.cross, [], "never echoed to the sender");
  assert.deepEqual(c.log.cross, [], "another group does not");
  assert.deepEqual(u.log.cross, [], "ungrouped does not receive");
  hub.crosshair(u, 11);
  assert.deepEqual(u2.log.cross, [], "ungrouped panels are not linked to each other (null !== null link)");
  assert.deepEqual([a, b, c].map((m) => m.log.cross.length), [0, 1, 0], "an ungrouped sender reaches nobody");
  hub.crosshair(a, null);
  assert.deepEqual(b.log.cross, [10, null], "leaving clears the marker");

  hub.range(a, { from: 1, to: 2 });
  assert.deepEqual(b.log.range, [{ from: 1, to: 2 }]);
  assert.deepEqual(a.log.range, []);
  assert.deepEqual(hub.lastRange("A"), { from: 1, to: 2 });
  assert.equal(hub.lastRange("B"), null);
  assert.equal(hub.size("A"), 2);
  assert.equal(hub.size("B"), 1);

  // changing a panel's group takes effect at once (read lazily)
  b.setGroup("B");
  hub.crosshair(a, 5);
  assert.deepEqual(b.log.cross, [10, null], "b left A");
  hub.crosshair(c, 6);
  assert.deepEqual(b.log.cross, [10, null, 6], "b joined B");
  b.setGroup("A");

  // per-panel toggle: a disabled member neither sends nor receives
  b.setOn(false);
  hub.crosshair(a, 7);
  assert.deepEqual(b.log.cross.slice(-1), [6], "disabled receives nothing");
  hub.crosshair(b, 8);
  assert.deepEqual(a.log.cross, [], "disabled sends nothing");
  hub.range(b, { from: 100, to: 200 });
  assert.deepEqual(hub.lastRange("A"), { from: 1, to: 2 }, "a disabled chart does not move the group's view");
  b.setOn(true);

  // leaving unsubscribes
  const leaveB = hub.join(b);
  leaveB();
  leaveB();
  hub.crosshair(a, 9);
  assert.ok(!b.log.cross.includes(9), "a member that left receives nothing");
}

{
  // echo suppression: a receiver that reacts by publishing (what a chart's range handler would do) starts no loop
  const hub = k.createHub();
  let sent = 0;
  const a: LinkMember = mk("A");
  const b: LinkMember = mk("A", { onRange: (r) => { sent++; hub.range(b, r); }, onCrosshair: (s) => { sent++; hub.crosshair(b, s); } });
  const c = mk("A");
  [a, b, c].forEach((m) => hub.join(m));
  hub.range(a, { from: 1, to: 2 });
  hub.crosshair(a, 3);
  assert.equal(sent, 2, "each message delivered once to b; b's reaction dropped");
  assert.deepEqual(c.log.range, [{ from: 1, to: 2 }], "c got a's message once, not b's echo");
  assert.deepEqual(c.log.cross, [3]);
  // after delivery the hub works again
  hub.crosshair(a, 4);
  assert.deepEqual(c.log.cross, [3, 4]);
}

{
  // a handler that throws does not leave the hub stuck in "delivering"
  const hub = k.createHub();
  const a = mk("A");
  const bad = mk("A", { onCrosshair: () => { throw new Error("boom"); } });
  [a, bad].forEach((m) => hub.join(m));
  assert.throws(() => hub.crosshair(a, 1));
  assert.throws(() => hub.crosshair(a, 2), /boom/, "not silently dropped: the guard was released");
  const hub2 = k.createHub();
  const s = mk("A"), r = mk("A");
  hub2.join(s); hub2.join(r);
  hub2.crosshair(s, 1);
  assert.deepEqual(r.log.cross, [1], "a fresh hub is unaffected");
}

// ---- per-panel preference: default on, stored only when off
assert.equal(k.linkOn({}, 7), true, "default on");
const off = k.withLink({}, 7, false);
assert.deepEqual(off, { "7": false });
assert.equal(k.linkOn(off, 7), false);
assert.equal(k.linkOn(off, 8), true, "per panel");
assert.deepEqual(k.withLink(off, 7, true), {}, "turning it on again drops the entry");
assert.deepEqual(off, { "7": false }, "input not mutated");

console.log("chartlink.test.ts OK");
