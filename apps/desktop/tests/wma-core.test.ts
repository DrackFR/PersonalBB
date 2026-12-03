// Run: node --experimental-strip-types --no-warnings tests/wma-core.test.ts
import assert from "node:assert/strict";
const C = await import("../src/functions/wma-core.ts");

// ---- dates and range presets
assert.equal(C.addMonths("2025-05-01", -60), "2020-05-01");
assert.equal(C.addMonths("2024-03-31", -1), "2024-02-29");
assert.equal(C.addMonths("2024-12-15", 1), "2025-01-15");
assert.equal(C.addDays("2025-03-01", -1), "2025-02-28");
// 5Y of months ending May-2025 starts Jun-2020 (60 bars, as on the reference screen)
assert.equal(C.rangeStart("5Y", "2025-05-01", "2013-01-01", "M"), "2020-06-01");
assert.equal(C.rangeStart("10Y", "2026-07-01", "1990-01-01", "Q"), "2016-10-01");
assert.equal(C.rangeStart("6M", "2026-12-01", "2022-01-01", "D"), "2026-06-02");
assert.equal(C.rangeStart("YTD", "2025-04-24", "2022-01-01", "D"), "2025-01-01");
assert.equal(C.rangeStart("MAX", "2025-04-24", "2022-01-01", "D"), "2022-01-01");
assert.equal(C.defaultRange("M"), "5Y");
assert.equal(C.defaultRange("Q"), "10Y");
assert.equal(C.defaultRange("D"), "6M");
// a history shorter than the preset greys it out; MAX and YTD always fit
assert.equal(C.rangeFits("3Y", "2026-10-01", "2025-01-01", "M"), false);
assert.equal(C.rangeFits("1Y", "2026-10-01", "2025-01-01", "M"), true);
assert.equal(C.rangeFits("MAX", "2026-10-01", "2026-09-01", "M"), true);
const months = Array.from({ length: 24 }, (_, i) => C.addMonths("2023-01-01", i));
const [a, b] = C.sliceIdx(months, "2023-06-01", "2024-03-01");
assert.equal(months[a], "2023-06-01");
assert.equal(months[b - 1], "2024-03-01");
assert.deepEqual(C.sliceIdx(months, null, null), [0, 24]);
assert.deepEqual(C.sliceIdx(months, "2030-01-01", null), [24, 24]);

// ---- labels and date fields
assert.equal(C.periodLabel("2024-10-01", "M", "en"), "Oct-24");
assert.equal(C.periodLabel("2024-10-01", "M", "pt"), "out-24");
assert.equal(C.periodLabel("2026-07-01", "Q", "en"), "3Q26");
assert.equal(C.periodLabel("2026-07-01", "Q", "pt"), "3T26");
assert.equal(C.periodLabel("2025-04-18", "D", "en"), "04/18/2025");
assert.equal(C.periodLabel("2025-04-18", "D", "pt"), "18/04/2025");
assert.equal(C.longLabel("2025-03-01", "M", "en"), "Mar 2025");
assert.equal(C.fieldDate("2020-06-01", "M", "en"), "06/2020");
assert.equal(C.fieldDate("2025-01-02", "D", "pt"), "02/01/2025");
assert.equal(C.parseFieldDate("06/2020", "M", "en"), "2020-06-01");
assert.equal(C.parseFieldDate("2020-6", "M", "pt"), "2020-06-01");
assert.equal(C.parseFieldDate("05/01/2025", "D", "en"), "2025-05-01");
assert.equal(C.parseFieldDate("05/01/2025", "D", "pt"), "2025-01-05");
assert.equal(C.parseFieldDate("15/04/2025", "M", "pt"), "2025-04-01");   // a day typed for months: the month
assert.equal(C.parseFieldDate("13/2020", "M", "en"), null);
assert.equal(C.parseFieldDate("31/02/2025", "D", "pt"), null);
assert.equal(C.parseFieldDate("abc", "M", "en"), null);
assert.equal(C.trLabel("t91d", "en"), "T91D-YoY%");
assert.equal(C.trLabel("qoq", "en", "US.SPEND", "M"), "3M/3M%");
assert.equal(C.trLabel("qoq", "en", "EA.GDP", "Q"), "QoQ%");

// ---- x axis: Mar/Jun/Sep/Dec on five years of months, years centred, a boundary per new year
const five = Array.from({ length: 60 }, (_, i) => C.addMonths("2020-06-01", i));
const xt = C.xTicks(five, "M", 20, "en");
assert.deepEqual(xt.ticks.slice(0, 4).map((x) => x.text), ["Jun", "Sep", "Dec", "Mar"]);
assert.deepEqual(xt.years.map((y) => y.text), ["2020", "2021", "2022", "2023", "2024", "2025"]);
assert.deepEqual(xt.years[0], { a: 0, b: 6, text: "2020" });
assert.equal(xt.bounds[0], 7);
assert.equal(C.xTicks(five, "M", 40, "en").ticks.length, 60);           // wide slots: every month
assert.equal(C.xTicks(five, "M", 2, "en").ticks.length, 0);             // narrow: years only
const days = Array.from({ length: 120 }, (_, i) => C.addDays("2025-01-01", i));
const dx = C.xTicks(days, "D", 8, "en");
assert.equal(dx.ticks[0].text, "Jan 6");                                // Mondays, as the reference
assert.equal(dx.ticks[1].text, "Jan 13");
const longDays = Array.from({ length: 1300 }, (_, i) => C.addDays("2022-06-01", i));
const ld = C.xTicks(longDays, "D", 1, "en");
assert.ok(ld.ticks.length > 0 && ld.ticks.every((x) => /^[A-Z][a-z]{2}$/.test(x.text)));  // months only
assert.ok(ld.years.filter((y) => y.text).length >= 3);

// ---- y axis
const nt = C.niceTicks(-0.42, 7.8, 8);
assert.equal(nt.step, 1);
assert.equal(nt.lo, -1);
assert.equal(nt.hi, 8);
assert.equal(nt.ticks.length, 10);
assert.ok(nt.ticks.includes(0));
const flat = C.niceTicks(2, 2);
assert.ok(flat.lo < 2 && flat.hi > 2);
assert.equal(C.niceTicks(0, 0.3, 6).step, 0.05);

// ---- stacking: positives up, negatives down, missing never zero, hidden left out
const st = C.stackLayout([[1, 2, null], [-0.5, 1, 3], [0.5, -1, 1]], [true, true, true], 0, 3);
assert.deepEqual([st.y0[0][0], st.y1[0][0]], [0, 1]);
assert.deepEqual([st.y0[1][0], st.y1[1][0]], [0, -0.5]);
assert.deepEqual([st.y0[2][0], st.y1[2][0]], [1, 1.5]);
assert.deepEqual([st.y0[2][1], st.y1[2][1]], [0, -1]);
assert.ok(Number.isNaN(st.y0[0][2]));
assert.deepEqual([st.y0[1][2], st.y1[1][2]], [0, 3]);
assert.equal(st.max, 4);
assert.equal(st.min, -1);
const hid = C.stackLayout([[1, 2], [3, 4]], [false, true], 0, 2);
assert.ok(Number.isNaN(hid.y0[0][0]));
assert.deepEqual([hid.y0[1][1], hid.y1[1][1]], [0, 4]);
const win = C.stackLayout([[1, 2, 3, 4]], [true], 2, 4);
assert.equal(win.y1[0].length, 2);
assert.equal(win.y1[0][1], 4);
assert.deepEqual(C.extent([[1, null, -2], [5]], 0, 3), [-2, 5]);
assert.equal(C.extent([[null]], 0, 1), null);

// ---- tags: pushed apart, order kept, inside the plot
const tg = C.tagLayout([100, 102, 101, 300], 14, 0, 400);
const sorted = [tg[0], tg[2], tg[1]].sort((x, y) => x - y);
assert.ok(sorted[1] - sorted[0] >= 14 - 1e-9 && sorted[2] - sorted[1] >= 14 - 1e-9);
assert.equal(tg[3], 300);
const low = C.tagLayout([398, 399, 400], 14, 0, 400);
assert.ok(Math.max(...low) <= 393 + 1e-9);
assert.ok(Math.min(...low) >= 7);
const crowd = C.tagLayout(Array(40).fill(50), 14, 0, 100);
assert.ok(crowd.every((y) => y >= 7 - 1e-9 && y <= 93 + 1e-9));

// ---- legend period, digits, captions
assert.equal(C.lastIndex([[1, 2, null], [null, null, null]], 0, 3), 1);
assert.equal(C.lastIndex([[1, 2, 3]], 0, 2), 1);
assert.equal(C.lastIndex([[null]], 0, 1), null);
assert.equal(C.digitsFor("pp"), 3);
assert.equal(C.digitsFor("thous."), 0);
assert.equal(C.digitsFor("index"), 2);
assert.deepEqual(C.unitCaption("pp", "contribution"), ["Percentual/Ponto percentual", "Percent/Percentage Point"]);

// ---- heat map: graduated within the row, signs apart, missing stays blank
const hs = C.heatStats([6.206, 5.475, 3.337, null, -0.1]);
assert.deepEqual(hs, { lo: 3.337, hi: 6.206, neg: -0.1 });
const hot = C.heatCell(6.206, hs, "inflation")!, pale = C.heatCell(3.337, hs, "inflation")!;
assert.match(hot.bg, /--wma-hot\) 100%/);
assert.equal(hot.dark, false);
assert.match(pale.bg, /--wma-hot\) 6%/);
assert.equal(pale.dark, true);
assert.match(C.heatCell(-0.1, hs, "inflation")!.bg, /--wma-cold/);
assert.match(C.heatCell(-0.1, hs, "growth")!.bg, /--heat-down/);
assert.match(C.heatCell(5, hs, "growth")!.bg, /--heat-up/);
assert.equal(C.heatCell(null, hs, "growth"), null);
assert.match(C.heatCell(1, C.heatStats([1, 1]), "inflation")!.bg, /53%/);  // a flat row sits mid-scale

// ---- the tree: weight order, residual last, expanded children follow their parent
const nodes = [
  { id: "1", parent: "0", weight: 45.86, children_count: 2, is_residual: false },
  { id: "1.01", parent: "1", weight: 9.67, children_count: 0, is_residual: false },
  { id: "1.02", parent: "1", weight: 3.61, children_count: 0, is_residual: false },
  { id: "2", parent: "0", weight: 2.38, children_count: 0, is_residual: false },
  { id: "_resid", parent: "0", weight: null, children_count: 0, is_residual: true },
  { id: "6", parent: "0", weight: 28.32, children_count: 0, is_residual: false },
  { id: "7", parent: "0", weight: null, children_count: 0, is_residual: false },
];
assert.deepEqual(C.treeRows(nodes, "0", new Set(), "desc").map((r) => r.node.id), ["1", "6", "2", "7", "_resid"]);
const names: Record<string, string> = { "1": "Food", "2": "Pan", "6": "Miscellaneous", "7": "Clothing", _resid: "Residual" };
assert.deepEqual(C.legendNodes(nodes, "0", (n) => names[n.id]).map((n) => n.id), ["7", "1", "6", "2", "_resid"]);
assert.deepEqual(C.treeRows(nodes, "0", new Set(), "asc").map((r) => r.node.id), ["2", "6", "1", "7", "_resid"]);
const open = C.treeRows(nodes, "0", new Set(["1"]), "desc");
assert.deepEqual(open.map((r) => [r.node.id, r.depth]), [["1", 1], ["1.01", 2], ["1.02", 2], ["6", 1], ["2", 1], ["7", 1], ["_resid", 1]]);
assert.equal(open[0].hasKids && open[0].open, true);
assert.deepEqual(C.legendNodes(nodes, "0").map((n) => n.id), ["1", "2", "6", "7", "_resid"]);
assert.deepEqual(C.treeRows(nodes, "1", new Set(), "desc").map((r) => r.node.id), ["1.01", "1.02"]);

// ---- tails and the link
const s = C.parseTails(["IN.CPI", "YOY", "5Y"]);
assert.deepEqual([s.ds, s.tr, s.range, s.dim], ["IN.CPI", "yoy", "5Y", null]);
const s2 = C.parseTails(["us.spend", "T91D-YOY%", "channel", "growth", "2025-01-01..2025-05-01"]);
assert.deepEqual([s2.ds, s2.tr, s2.group, s2.dim, s2.from, s2.to, s2.range], ["US.SPEND", "t91d", "channel", "growth", "2025-01-01", "2025-05-01", null]);
assert.equal(C.parseTails(["IPCA", "MOM"]).ds, "IPCA");
assert.equal(C.parseTails(["EXACT"]).method, "exact");
assert.equal(C.parseTails(["2020-06..2025-05"]).from, "2020-06-01");
const ids = ["BR.IPCA", "BR.IPCA15", "IN.CPI", "IN.CPI24", "US.CPI"];
assert.equal(C.resolveDs("IPCA", ids), "BR.IPCA");
assert.equal(C.resolveDs("in.cpi", ids), "IN.CPI");
assert.equal(C.resolveDs("IN", ids), "IN.CPI");
assert.equal(C.resolveDs("ZZ", ids), null);
assert.equal(C.linkString({ ds: "IN.CPI", tr: "yoy", range: "5Y", from: null, to: null, dim: null, group: null, method: null }), "WMA IN.CPI YOY 5Y");
assert.equal(C.linkString({ ds: "US.SPEND", tr: "t3m", range: "1Y", from: null, to: null, dim: "growth", group: "channel", method: null }), "WMA US.SPEND T3M 1Y GROWTH CHANNEL");
assert.equal(C.linkString({ ds: "IN.CPI", tr: "yoy", range: null, from: "2020-06-01", to: "2025-05-01", dim: "contribution", group: "sector", method: "simple" }),
  "WMA IN.CPI YOY 2020-06-01..2025-05-01");
assert.equal(C.linkString({ ds: "IN.CPI", tr: null, range: "5Y", from: null, to: null, dim: null, group: null, method: "exact" }), "WMA IN.CPI 5Y EXACT");
// tails survive a round trip
const rt = C.parseTails(C.stateTails(s2));
assert.deepEqual([rt.ds, rt.tr, rt.group, rt.dim, rt.from, rt.to], ["US.SPEND", "t91d", "channel", "growth", "2025-01-01", "2025-05-01"]);

// ---- colours: tokens only, mixed for the canvas
assert.equal(C.paletteCss(0), "var(--series-4)");
assert.match(C.paletteCss(1), /^color-mix\(in srgb, var\(--series-8\) 40%, var\(--heat-down\)\)$/);
assert.match(C.paletteCss(C.PALETTE.length + 1), /--text-muted/);
const toks: Record<string, string> = { "--series-4": "#3b82f6", "--series-8": "#f29100", "--heat-down": "#b8222a", "--text-muted": "#8f8f8f" };
assert.equal(C.paletteColor(0, (n) => toks[n]), "#3b82f6");
assert.equal(C.paletteColor(1, (n) => toks[n]), "#cf4e19");
assert.equal(C.mixColor("#000000", "#ffffff", 0.5), "#808080");
assert.equal(C.mixColor("rgb(255, 0, 0)", "#0000ff", 1), "#ff0000");
assert.deepEqual(C.parseColor("rgba(1, 2, 3, 0.5)"), [1, 2, 3, 0.5]);
assert.equal(C.darkTextOn("#e6c229"), true);
assert.equal(C.darkTextOn("#0b57b5"), false);

// ---- export: indented labels, chosen columns, missing stays empty
const ex = C.exportRows([{ label: "All Items", depth: 0, ticker: "T", values: [1.23456, null, 3], weight: null },
                         { label: "Food", depth: 1, ticker: null, values: [0.5, 0.25, null], weight: 45.86 }], [1, 2], 3);
assert.deepEqual(ex, [["All Items", "T", null, 3, null], ["  Food", "", 0.25, null, 45.86]]);

// ---- consumer spend: fixed sector colours (as on the reference screen), the rest fill the unused ones; default range
const lc = C.legendColors([{ id: "441", is_residual: false, naics: "441" }, { id: "999", is_residual: false }, { id: "452", is_residual: false, naics: "452" },
                           { id: "R", is_residual: true }], C.SPEND_COLOR);
assert.equal(lc.get("441"), C.SPEND_COLOR["441"]);
assert.equal(lc.get("452"), C.SPEND_COLOR["452"]);
assert.equal(lc.get("999"), 0);   // the first colour no fixed one took
assert.equal(lc.get("R"), "resid");
assert.deepEqual([...C.legendColors([{ id: "a", is_residual: false }, { id: "b", is_residual: false }]).values()], [0, 1]);
assert.equal(C.defaultRange("M", "US.SPEND"), "3Y");
assert.equal(C.defaultRange("M", "IN.CPI"), "5Y");

// ---- export name: a synthetic (DEMO) feed is marked, so DEMO numbers never leave as real data
assert.equal(C.exportName("US.SPEND", "t91d", "contribution"), "WMA_US.SPEND_t91d_contribution");
assert.equal(C.exportName("US.SPEND", "t91d", "contribution", true), "DEMO_WMA_US.SPEND_t91d_contribution");
assert.equal(C.exportName("US CPI/x", "yoy", "weight"), "WMA_US_CPI_x_yoy_weight");

// ---- polling: the first request keeps the plain query; each repeat poll gets its own URL
const q0 = { ds: "BR.IPCA", dim: "contribution", tr: undefined };
assert.equal(C.pollQuery(q0, 0), q0);
assert.deepEqual(C.pollQuery(q0, 1), { ...q0, poll: 1 });
assert.notDeepEqual(C.pollQuery(q0, 2), C.pollQuery(q0, 3));

console.log("wma-core ok");
