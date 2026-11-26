import assert from "node:assert/strict";
import { band, dateKind, exitPoint, flowText, graphBoxes, hubRows, lanes, pairBoxes, seasonal, segment, strokeOf } from "../src/functions/line-core.ts";

const edge = (id: string, from: string, to: string, value: number | null) =>
  ({ id, from, to, value, prev: null, chg: null, avg: null, changed: false, partial: false, missing: [], legs: [], note: null, spark: [], sec: null }) as any;
const node = (id: string, x: number, y: number, side?: any) => ({ id, label: [id, id] as [string, string], x, y, side });

// graph layout keeps the grid and reports a size that contains every box
const g = graphBoxes([node("A", 0, 0), node("B", 2, 1)]);
assert.equal(g.boxes.get("B")!.x - g.boxes.get("A")!.x, 336);
assert.ok(g.width >= g.boxes.get("B")!.x + g.boxes.get("B")!.w);

// a segment runs border to border and follows the sign
const a = { id: "A", x: 0, y: 0, w: 50, h: 50 }, b = { id: "B", x: 200, y: 0, w: 50, h: 50 };
assert.deepEqual(exitPoint(a, 225, 25), [50, 25]);
assert.deepEqual(segment(a, b, 5), { x1: 50, y1: 25, x2: 200, y2: 25, reversed: false });
const back = segment(a, b, -5);
assert.equal(back.reversed, true);
assert.equal(back.x1, 200);
assert.equal(segment(a, b, 5, 7).y1, 32);

// opposite edges of one pair get lanes, single ones do not
const ln = lanes([edge("1", "A", "B", 1), edge("2", "B", "A", 1), edge("3", "A", "C", 1)]);
assert.equal(ln.get("1"), 7);
assert.equal(ln.get("3"), 0);

// hub balance: signs, and a missing flow leaves the net unknown
const es = [edge("1", "NO", "NWE", 370), edge("2", "NWE", "CEE", 30), edge("3", "CEE", "NWE", -4)];
const h = hubRows("NWE", es);
assert.equal(h.inflow, 370);
assert.equal(h.outflow, 34);
assert.equal(h.net, 336);
assert.equal(hubRows("NWE", [...es, edge("4", "RU", "NWE", null)]).net, null);
assert.equal(hubRows("NONE", es).net, null);

const f = (v: number, d: number) => v.toFixed(d);
assert.equal(flowText(0, "MCM/d", f), "0 MCM/d");
assert.equal(flowText(null, "MCM/d", f), "n/a");
assert.equal(flowText(-4.1, "MCM/d", f), "4.10 MCM/d");
assert.equal(flowText(273.4, "", f, true), "273.4*");
assert.equal(strokeOf(null, 10), 1);
assert.equal(strokeOf(10, 10), 8);

// pairs: both columns use the whole height
const p = pairBoxes([node("L0", 0, 0, "L"), node("L1", 0, 1, "L"), node("R0", 1, 0, "R")]);
assert.ok(Math.abs(p.boxes.get("R0")!.y + 9 - p.height / 2) < 1e-9);

// seasonal alignment: leap day joins 28 Feb (no duplicate x), years in order, band excludes the running year
const s = seasonal(["2024-02-28", "2024-02-29", "2025-02-28", "2026-02-28"], [1, 2, 3, 9], 3);
assert.deepEqual(s.map((l) => l.year), [2024, 2025, 2026]);
assert.equal(s[0].points.length, 1);
assert.deepEqual(band(s), [{ x: 59, hi: 3, lo: 1, avg: 2 }]);
assert.equal(dateKind("M"), "month");
assert.equal(dateKind("A"), "number");
assert.equal(dateKind("D"), "date");
console.log("line-core ok");
