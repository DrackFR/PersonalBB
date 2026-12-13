// Advanced chart customisation: the distribution profile maths (chartdist.ts), the expression / ratio engine
// (chartexpr.ts) and the chart apps / shortcut commands (chartpresets.ts). Pure logic only; the canvas and the dialogs
// need a browser.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/chart-advanced.test.ts
import assert from "node:assert/strict";
import { DEFAULT_CHART, defaultMas } from "../src/functions/chartdefaults.ts";
import { comparisonMode, historyBars, intervalBars } from "../src/functions/chartsettings-core.ts";
import { importGraphs } from "../src/functions/chart-core.ts";
import { computeDistribution, timeKey } from "../src/functions/chartdist.ts";
import { EXPR_OPS, evalExprSeries, exprLabel, formatExprTail, nextExprId, parseExprTails } from "../src/functions/chartexpr.ts";
import {
  CHART_APP_TEMPLATES, CHART_SHORTCUTS, applyTemplateTails, gpcTails, gpoTails, gptrTails, hsArgs, hsCommand, sanitizeTemplateTails,
} from "../src/functions/chartpresets.ts";

let count = 0;
const ok = (name: string, f: () => void) => { f(); count++; console.log("ok -", name); };
const close = (a: number, b: number, eps = 1e-9, what = "") => assert.ok(Math.abs(a - b) <= eps, `${what} ${a} != ${b}`);

// ------------------------------------------------------------------ distribution
ok("computeDistribution: mean, population sigma, extremes, count", () => {
  const d = computeDistribution([2, 4, 4, 4, 5, 5, 7, 9])!;
  assert.equal(d.count, 8);
  close(d.mean, 5); close(d.sigma, 2); assert.equal(d.min, 2); assert.equal(d.max, 9);
});
ok("computeDistribution: bins cover [min, max], counts sum to the sample, the max lands in the last bin", () => {
  const xs = Array.from({ length: 101 }, (_, i) => i);
  const d = computeDistribution(xs, 10)!;
  assert.equal(d.bins.length, 10);
  assert.equal(d.bins.reduce((s, b) => s + b.count, 0), d.count);
  assert.equal(d.bins[0].lo, 0); assert.equal(d.bins[9].hi, 100);
  assert.equal(d.bins[9].count, 11); // 90..100 inclusive
  close(d.bins[3].mid, (d.bins[3].lo + d.bins[3].hi) / 2);
  assert.equal(d.maxCount, Math.max(...d.bins.map((b) => b.count)));
});
ok("computeDistribution: z-score and percentile of the last value", () => {
  const d = computeDistribution([2, 4, 4, 4, 5, 5, 7, 9, 9])!; // current 9
  assert.equal(d.current, 9);
  close(d.zScore!, (9 - d.mean) / d.sigma);
  // below 9: 7 values, equal: 2 → (7 + 1) / 9
  close(d.percentile!, (8 / 9) * 100, 1e-9);
  const low = computeDistribution([5, 6, 7, 8, 1])!; // current 1 = the minimum
  assert.ok(low.zScore! < 0);
  close(low.percentile!, (0 + 0.5) / 5 * 100);
});
ok("computeDistribution: the normal curve peaks at the mean, is symmetric around it and sums to about the count", () => {
  const xs: number[] = [];
  for (let i = -50; i <= 50; i++) xs.push(100 + i * 0.1); // symmetric about 100
  const d = computeDistribution(xs, 20)!;
  close(d.mean, 100, 1e-9);
  const peak = d.gaussian.reduce((a, b) => (b.density > a.density ? b : a));
  assert.ok(Math.abs(peak.y - 100) < (d.max - d.min) / 63 + 1e-9, `peak at ${peak.y}`);
  const g = d.gaussian;
  for (let i = 0; i < g.length >> 1; i++) close(g[i].density, g[g.length - 1 - i].density, 1e-9, `symmetry ${i}`);
  assert.ok(g[0].y === d.min && g[g.length - 1].y === d.max);
  // Expected count per bin integrates (over the bins) to the sample size of the curve's mass inside [min, max].
  const binW = (d.max - d.min) / d.bins.length;
  const mass = g.reduce((s, p) => s + p.density, 0) * ((d.max - d.min) / (g.length - 1)) / binW;
  assert.ok(mass > 0.5 * d.count && mass <= d.count * 1.01, `mass ${mass}`);
});
ok("computeDistribution: bands are mean ± factor·sigma, positive then negative per factor", () => {
  const d = computeDistribution([2, 4, 4, 4, 5, 5, 7, 9], 8, [1, 2])!;
  assert.deepEqual(d.bands.map((b) => b.factor), [1, -1, 2, -2]);
  assert.deepEqual(d.bands.map((b) => b.value), [7, 3, 9, 1]);
  assert.deepEqual(computeDistribution([1, 2, 3], 4, [])!.bands, []);
  assert.deepEqual(computeDistribution([1, 2, 3], 4, [0, -1, NaN])!.bands, []);
});
ok("computeDistribution: non-finite values are ignored; too little data or no spread is null", () => {
  assert.equal(computeDistribution([]), null);
  assert.equal(computeDistribution([1]), null);
  assert.equal(computeDistribution([3, 3, 3]), null);
  assert.equal(computeDistribution([NaN, Infinity, 1]), null);
  const d = computeDistribution([1, NaN, 2, Infinity, 3])!;
  assert.equal(d.count, 3); close(d.mean, 2);
});
ok("timeKey orders numbers, ISO days and business-day objects alike", () => {
  assert.ok(timeKey("2024-01-02") < timeKey("2024-01-03"));
  assert.equal(timeKey({ year: 2024, month: 1, day: 2 }), timeKey("2024-01-02"));
  assert.equal(timeKey(1700000000 as never), 1700000000);
});

// ------------------------------------------------------------------ expressions
ok("parseExprTails reads the documented tail and ignores other tails", () => {
  const s = parseExprTails(["5Y", "LINE", "EXPR:REL1;DIV;.|PE_RATIO;SPY.US|PE_RATIO", "DIST"]);
  assert.equal(s.length, 1);
  assert.deepEqual({ ...s[0] }, { id: "REL1", op: "DIV", lhsId: ".", lhsField: "PE_RATIO", rhsId: "SPY.US", rhsField: "PE_RATIO", tail: "EXPR:REL1;DIV;.|PE_RATIO;SPY.US|PE_RATIO" });
});
ok("parseExprTails is case-tolerant (command.ts upper-cases tails) and normalises", () => {
  const a = parseExprTails(["expr:rel1;div;.|pe_ratio;spy.us|pe_ratio"])[0];
  assert.equal(a.tail, "EXPR:REL1;DIV;.|PE_RATIO;SPY.US|PE_RATIO");
  assert.equal(a.op, "DIV");
});
ok("parseExprTails: missing field = last price; malformed, unknown op and repeated id are skipped", () => {
  const s = parseExprTails(["EXPR:A;SUB;.;VALE3", "EXPR:B;POW;.|X;Y|X", "EXPR:C;DIV;.|X", "EXPR:;DIV;.|X;Y|X", "EXPR:A;ADD;.|X;Y|X", "EXPR:D;MUL;|X;Y|X"]);
  assert.equal(s.length, 1);
  assert.equal(s[0].lhsField, "PR005"); assert.equal(s[0].rhsId, "VALE3"); assert.equal(s[0].rhsField, "PR005");
});
ok("formatExprTail round-trips every operator through parseExprTails", () => {
  for (const op of EXPR_OPS) {
    const tail = formatExprTail({ id: "X1", op, lhsId: ".", lhsField: "PR005", rhsId: "IBOV.IDX", rhsField: "PR005" });
    assert.equal(tail, `EXPR:X1;${op};.|PR005;IBOV.IDX|PR005`);
    assert.equal(parseExprTails([tail])[0].op, op);
  }
});
ok("nextExprId skips the ids in use", () => {
  assert.equal(nextExprId([]), "REL1");
  assert.equal(nextExprId(["EXPR:REL1;DIV;.|A;B|A", "EXPR:REL2;SUB;.|A;B|A"]), "REL3");
});
ok("exprLabel names both legs, '.' is the chart's security", () => {
  const base = { lhsId: ".", lhsField: "PE_RATIO", rhsId: "SPY.US", rhsField: "PE_RATIO" } as const;
  assert.equal(exprLabel({ ...base, op: "DIV" }, "PETR4"), "PETR4 PE_RATIO / SPY.US PE_RATIO");
  assert.equal(exprLabel({ ...base, op: "SUB" }, "PETR4"), "PETR4 PE_RATIO − SPY.US PE_RATIO");
  assert.equal(exprLabel({ lhsId: ".", lhsField: "PR005", rhsId: "VALE3", rhsField: "PR005", op: "ADD" }, "PETR4"), "PETR4 + VALE3");
  assert.equal(exprLabel({ lhsId: ".", lhsField: "PR005", rhsId: "VALE3", rhsField: "PR005", op: "MUL" }, "PETR4"), "PETR4 × VALE3");
  assert.match(exprLabel({ ...base, op: "SUBBP" }, "X"), /× 100 \(bp\)/);
  assert.match(exprLabel({ ...base, op: "PCTDIFF" }, "X"), /− 1 \(%\)/);
});
ok("evalExprSeries: the six operators", () => {
  const a = [10, 20, 30], b = [4, 5, 6];
  assert.deepEqual(evalExprSeries("DIV", a, b), [2.5, 4, 5]);
  assert.deepEqual(evalExprSeries("SUB", a, b), [6, 15, 24]);
  assert.deepEqual(evalExprSeries("SUBBP", [5.5, 6], [5, 5.25]), [50, 75]);
  assert.deepEqual(evalExprSeries("ADD", a, b), [14, 25, 36]);
  assert.deepEqual(evalExprSeries("MUL", a, b), [40, 100, 180]);
  assert.deepEqual(evalExprSeries("PCTDIFF", [110, 90], [100, 100]).map((x) => Math.round(x! * 1e9) / 1e9), [10, -10]);
});
ok("evalExprSeries: zero divisors, nulls and non-finite values give null; lengths are padded", () => {
  assert.deepEqual(evalExprSeries("DIV", [1, 2, null, 4, NaN], [0, 2, 3, null, 1]), [null, 1, null, null, null]);
  assert.deepEqual(evalExprSeries("PCTDIFF", [1, 1], [0, 2]), [null, -50]);
  assert.deepEqual(evalExprSeries("SUB", [1, 2, 3], [1]), [0, null, null]);
  assert.deepEqual(evalExprSeries("MUL", [Infinity, 2], [1, 3]), [null, 6]);
  assert.deepEqual(evalExprSeries("ADD", [], []), []);
});

// ------------------------------------------------------------------ templates and shortcuts
ok("CHART_APP_TEMPLATES: 15+ recipes, unique ids, bilingual, whitespace-free tails, the named ones are there", () => {
  assert.ok(CHART_APP_TEMPLATES.length >= 15, String(CHART_APP_TEMPLATES.length));
  assert.equal(new Set(CHART_APP_TEMPLATES.map((x) => x.id)).size, CHART_APP_TEMPLATES.length);
  for (const x of CHART_APP_TEMPLATES) {
    assert.ok(x.name[0] && x.name[1] && x.description[0] && x.description[1], x.id);
    assert.ok(x.commandFn || x.tails.length, `${x.id} has neither tails nor a command`);
    for (const tail of x.tails) assert.ok(tail && !/\s/.test(tail), `${x.id}: ${tail}`);
    for (const e of x.tails.filter((y) => y.startsWith("EXPR:"))) assert.equal(parseExprTails([e]).length, 1, `${x.id}: ${e}`);
  }
  const pe = CHART_APP_TEMPLATES.find((x) => x.id === "pe-relative")!;
  for (const need of ["FIELD:PE_RATIO", "EXPR:REL1;DIV;.|PE_RATIO;SPY.US|PE_RATIO", "DEV:MAIN", "DEV:EXPR:REL1", "DIST", "LINE"]) assert.ok(pe.tails.includes(need), need);
  assert.equal(CHART_APP_TEMPLATES.find((x) => x.commandFn === "BT")?.id, "backtest");
  assert.ok(CHART_APP_TEMPLATES.some((x) => x.commandFn === "MAPS"));
  const hs = CHART_APP_TEMPLATES.find((x) => x.id === "hs-spread")!;
  for (const need of ["LINE", "PX", "SHOWRATIO", "SPREAD", "DEV:RATIO", "DIST"]) assert.ok(hs.tails.includes(need), need);
});
ok("sanitizeTemplateTails drops saved-graph marks and rewrites the chart's own security to '.'", () => {
  const out = sanitizeTemplateTails(["GRAPH:12", "1Y", "security", "ADD:PETR4|BE008", "ADD:VALE3|PR005", "EXPR:REL1;DIV;PETR4|PE_RATIO;SPY.US|PE_RATIO", "VS", "PETR4", "PETR4", "DIST"], "petr4");
  assert.deepEqual(out, ["1Y", "ADD:.|BE008", "ADD:VALE3|PR005", "EXPR:REL1;DIV;.|PE_RATIO;SPY.US|PE_RATIO", "DIST"]);
  assert.deepEqual(sanitizeTemplateTails(["1Y", "VS", "VALE3", "B100"], "PETR4"), ["1Y", "VS", "VALE3", "B100"]);
  assert.deepEqual(sanitizeTemplateTails(["1Y", "", "  "], ""), ["1Y"]);
});
ok("applyTemplateTails trims, de-duplicates and keeps the order", () => {
  assert.deepEqual(applyTemplateTails(["1Y", " LINE ", "1Y", "", "DIST", "LINE"]), ["1Y", "LINE", "DIST"]);
  const t = CHART_APP_TEMPLATES[0].tails;
  assert.deepEqual(applyTemplateTails(t), t);
});
ok("GPC / GPO / GPTR add their defaults; a style of the user's replaces the default style", () => {
  assert.deepEqual(gpcTails([]), ["CANDLE", "MOVAVGS", "SHOWVOL", "EVENTS"]);
  assert.deepEqual(gpcTails(["5Y", "BB"]), ["CANDLE", "MOVAVGS", "SHOWVOL", "EVENTS", "5Y", "BB"]);
  assert.deepEqual(gpcTails(["LINE", "EVENTS"]), ["MOVAVGS", "SHOWVOL", "LINE", "EVENTS"]);
  assert.deepEqual(gpoTails(["1Y"]), ["BARS", "SHOWVOL", "1Y"]);
  assert.deepEqual(gptrTails(["5Y"]), ["MTN", "ADJ", "5Y"]);
  assert.deepEqual(gptrTails(["5Y", "VS", "IBOV"]), ["MTN", "ADJ", "5Y", "VS", "IBOV", "B100"]);
});
ok("HS: two tickers from the tails, defaults PETR4 / VALE3, RATIO or SPREAD picks one view", () => {
  assert.equal(hsCommand([]), "PETR4 CHART LINE VS VALE3 PX SHOWRATIO SPREAD DEV:RATIO DIST");
  assert.equal(hsCommand(["AAPL.US", "MSFT.US", "5Y"]), "AAPL.US CHART LINE 5Y VS MSFT.US PX SHOWRATIO SPREAD DEV:RATIO DIST");
  assert.equal(hsCommand(["ITUB4", "BBDC4", "RATIO"]), "ITUB4 CHART LINE VS BBDC4 PX SHOWRATIO DEV:RATIO DIST");
  assert.equal(hsCommand(["SPREAD"], "PETR4"), "PETR4 CHART LINE VS VALE3 PX SPREAD DEV:RATIO DIST");
  assert.deepEqual(hsArgs(["VALE3", "RSI", "1Y"]).rest, ["RSI", "1Y"]);
  assert.equal(hsArgs(["PETR4"], "PETR4").second, "VALE3");
});

ok("CHART_SHORTCUTS use Alt+ chords (never bare A-Z keys) with unique actions", () => {
  const actions = CHART_SHORTCUTS.map((s) => s.action);
  assert.equal(new Set(actions).size, actions.length);
  for (const s of CHART_SHORTCUTS) {
    if (s.key !== "?") assert.ok(s.key.startsWith("Alt+"), `shortcut ${s.key} must not collide with command typing`);
  }
});

ok("GP defaults distinguish intraday averages and explicit comparison axes", () => {
  assert.equal(defaultMas(DEFAULT_CHART), "50S,100S,200S");
  assert.equal(defaultMas(DEFAULT_CHART, true), "5S,10S,15S");
  assert.deepEqual(comparisonMode([], true, DEFAULT_CHART.normalization), { norm: null, separate: true });
  assert.deepEqual(comparisonMode(["PX"], true, "LAX"), { norm: null, separate: false });
  assert.deepEqual(comparisonMode([], true, "PCT"), { norm: "PCT", separate: false });
  assert.deepEqual(comparisonMode(["B100"], true, "LAX"), { norm: "100", separate: false });
});
ok("intraday intervals keep OHLC, null volume and exchange sessions distinct", () => {
  const bar = (time: string, price: number, volume: number | null) => ({
    time: Date.parse(time + "Z") / 1000, open: price, high: price + 1, low: price - 1, close: price, volume,
  });
  const input = [bar("2026-12-10T14:30", 4, null), bar("2026-12-10T14:35", 7, null),
    bar("2026-12-10T21:00", 10, 9), bar("2026-12-11T14:30", 6, 3), bar("2026-12-11T14:35", 5, 4)];
  assert.deepEqual(intervalBars(input, 10, "America/New_York", true), [
    { ...input[0], high: 8, close: 7 }, { ...input[3], low: 4, close: 5, volume: 7 },
  ]);
  assert.equal(intervalBars(input, 10, "America/New_York", false).length, 3);
  assert.equal(input[0].close, 4);
});
ok("synthetic weekly bars end on the last included observation", () => {
  const input = [2, 3, 4, 7, 9, 10].map((day) => ({ date: "2026-12-" + String(day).padStart(2, "0"), close: day, volume: 1 }));
  const bars = historyBars(input, "WEEKLY", false, { ...DEFAULT_CHART, roll: true, includeToday: false }, "2026-12-10", false);
  assert.deepEqual(bars.map((b) => [b.date, b._end, b.close, b.volume]), [
    ["2026-12-02", "2026-12-02", 2, 1], ["2026-12-03", "2026-12-09", 9, 4],
  ]);
});
ok("G imports preserve templates and allocate the next number after existing charts", () => {
  const graph = { security: "DEMO3", title: "Line Chart", tags: ["Watch"], tails: ["LINE", "1Y"] };
  const imported = importGraphs({ graphs: [{ ...graph, template: true }, graph] }, [{ ...graph, id: 24 }], "local");
  assert.deepEqual(imported, [{ ...graph, template: true, pack: "local", id: 25 }, { ...graph, pack: "local", id: 26 }]);
});

console.log(`${count} tests passed`);
