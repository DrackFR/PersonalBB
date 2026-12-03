// CHART's pure logic (chart-core.ts): tails, resampling, bar fields, joins, undo, saved graphs, suggested charts, geometry.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/chart-core.test.ts
import assert from "node:assert/strict";
import {
  UndoStack, addTail, adds, chartTitleOf, clientField, devFactors, dropStarters, eventStyleOf, formatMas, graphPeriod, graphSecCount, graphType,
  hasDist, importGraphs, isBandChart, isInverted, joinHist, keepOnSuggest, maValues, masOf, matchKeys, measure, minorUnit, nextGraphId, normOf, parseAdd,
  parseMas, periodKey, pitchfork, realisedVol, regression, resampleBars, returnBins, serProps, studyGiven, studyTarget, suggested, toEdge,
  withChartTitle, withSer, withStudyParams, type GraphRec,
} from "../src/functions/chart-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const near = (a: number, b: number, what = "") => assert.ok(Math.abs(a - b) < 1e-9 * Math.max(1, Math.abs(b)), `${what} ${a} != ${b}`);

ok("resample keeps missing values missing", () => {
  const w = resampleBars([{ date: "2026-11-02", close: 10, open: null, high: null, low: null, volume: null }, { date: "2026-11-03", close: 12, open: null, high: null, low: null, volume: null },
    { date: "2026-11-09", close: 11, open: 10, high: 13, low: 9, volume: 5 }, { date: "2026-11-10", close: 12, open: 11, high: 12, low: 8, volume: 7 }], "WEEKLY");
  assert.equal(w.length, 2);
  assert.deepEqual([w[0].date, w[0].close, w[0].high, w[0].low, w[0].volume], ["2026-11-02", 12, null, null, null]);
  assert.deepEqual([w[1].open, w[1].high, w[1].low, w[1].close, w[1].volume], [10, 13, 8, 12, 12]);
});
ok("resample: quarters, halves, years, and flows add up", () => {
  assert.equal(periodKey("2026-08-31", "QUARTERLY"), "2026-07-01");
  assert.equal(periodKey("2026-08-31", "SEMI"), "2026-07-01");
  assert.equal(periodKey("2026-08-31", "YEARLY"), "2026-01-01");
  assert.equal(periodKey("2026-11-25", "WEEKLY"), "2026-11-23");
  const f = resampleBars([{ date: "2026-01-05", close: 3 }, { date: "2026-01-06", close: 4 }], "MONTHLY", true);
  assert.equal(f[0].close, 7);
});

ok("bar fields", () => {
  const bars = [{ date: "2026-01-01", close: 100, adj_close: 90, volume: 10, open: 99 }, { date: "2026-01-02", close: 110, adj_close: 100, volume: null, open: null }, { date: "2026-01-03", close: 99, adj_close: 90 }];
  assert.deepEqual(clientField("PR006", bars), [99, null, null]);
  assert.deepEqual(clientField("TURNOVER", bars), [1000, null, null]);
  const tr = clientField("RT114", bars, "2026-01-02");
  near(tr[0]!, -10); near(tr[1]!, 0); near(tr[2]!, -10);
  near(clientField("DRAWDOWN", bars)[2]!, -10);
  near(clientField("CHG_PCT_1D", bars)[1]!, 10);
  assert.equal(clientField("CHG_PCT_1D", bars)[0], null);
  assert.deepEqual(clientField("PR005", bars), [100, 110, 99]);
});
ok("realised volatility: sample deviation of log returns, annualised", () => {
  const c = [100, 101, 99, 102];
  const r = [Math.log(1.01), Math.log(99 / 101), Math.log(102 / 99)], m = (r[0] + r[1] + r[2]) / 3;
  const want = Math.sqrt((r.reduce((a, x) => a + (x - m) ** 2, 0) / 2) * 252) * 100;
  const got = realisedVol(c, 3);
  assert.deepEqual(got.slice(0, 3), [null, null, null]);
  near(got[3]!, want);
});

ok("joining a field's points onto the bars", () => {
  const d = ["2026-01-02", "2026-01-05", "2026-01-06"];
  assert.deepEqual(joinHist(d, [{ date: "2026-01-03", value: 5 }], "step"), [null, 5, 5]);
  assert.deepEqual(joinHist(d, [{ date: "2026-01-01", value: 9 }, { date: "2026-01-02", value: 1 }, { date: "2026-01-03", value: 2 }, { date: "2026-01-04", value: 3 }], "flow"), [1, 5, null]);
});

ok("added series", () => {
  const a = adds(["1Y", "ADD:AAPL.US|PE_RATIO", "ADD:SGS:432|PR005", "ADD:.|BE051|1BF", "ADD:AAPL.US|PE_RATIO", "ADD:"]);
  assert.deepEqual(a.map((x) => [x.id, x.field, x.tenor, x.key]), [["AAPL.US", "PE_RATIO", undefined, "AAPL.US|PE_RATIO"], ["SGS:432", "PR005", undefined, "SGS:432|PR005"], [".", "BE051", "1BF", ".|BE051|1BF"]]);
  assert.equal(addTail("X", "PE", "1FY"), "ADD:X|PE|1FY");
});
ok("looks of a series survive the command line's upper case", () => {
  const tails = withSer(["1Y"], "SGS:432|PR005", { w: 2, d: 1, ax: "L", st: "STEP", c: "#aabbcc" });
  assert.deepEqual(tails, ["1Y", "SER:SGS:432|PR005;W=2;D=1;AX=L;ST=STEP;C=AABBCC"]);
  assert.deepEqual(serProps(tails.map((x) => x.toUpperCase()), "SGS:432|PR005"), { w: 2, d: 1, ax: "L", st: "STEP", c: "#AABBCC" });
  assert.deepEqual(serProps(tails, "MAIN"), {});
  assert.deepEqual(withSer(tails, "SGS:432|PR005", {}), ["1Y"]);
});
ok("study parameters", () => {
  const tails = withStudyParams(["RSI"], "RSI", { n: 10 }, { n: 14 });
  assert.deepEqual(tails, ["RSI", "P:RSI;N=10"]);
  assert.deepEqual(matchKeys(studyGiven(tails, "RSI"), ["n"]), { n: 10 });
  assert.deepEqual(withStudyParams(tails, "RSI", { n: 14 }, { n: 14 }), ["RSI"]);
  assert.deepEqual(studyTarget("RSI@AAPL.US|PE_RATIO"), { study: "RSI", key: "AAPL.US|PE_RATIO" });
  assert.equal(studyTarget("@LIST"), null);
});
ok("moving averages", () => {
  const l = parseMas("50S,200E-F29100,20WX,9,1S,xx");
  assert.deepEqual(l, [{ n: 50, type: "S", on: true }, { n: 200, type: "E", color: "#F29100", on: true }, { n: 20, type: "W", on: false }, { n: 9, type: "S", on: true }]);
  assert.equal(formatMas(l), "50S,200E-F29100,20WX,9S");
  assert.deepEqual(masOf(["MAS:20:100"], "50S").map((m) => m.n), [20, 100]);  // the old form
  assert.deepEqual(masOf([], "50S,200S").map((m) => m.n), [50, 200]);
  assert.deepEqual(maValues([1, 2, 3], { n: 2, type: "S", on: true }), [null, 1.5, 2.5]);
  near(maValues([1, 2, 3], { n: 2, type: "W", on: true })[2]!, (2 + 2 * 3) / 3);
});
ok("band factors and normalisation", () => {
  assert.deepEqual(devFactors(["DEVF:1,1.5,2"], [1, 2]), [1, 1.5, 2]);
  assert.deepEqual(devFactors(["DEVF:0,x"], [1, 2]), [1, 2]);
  assert.equal(normOf([], true, "B100"), "100");
  assert.equal(normOf([], false, "B100"), null);
  assert.equal(normOf(["B100"], false, "PX"), "100");
  assert.equal(normOf(["NORM:PCT"], false, "PX"), "PCT");
  assert.equal(normOf(["LAX"], true, "B100"), null);  // LAX: real prices, the comparison on its own axis
  assert.equal(normOf(["PX", "NORM:PCT"], true, "B100"), null);
});

ok("undo and redo", () => {
  const u = new UndoStack();
  let tails = ["1Y"];
  const now = () => ({ kind: "tails" as const, tails });
  const go = (next: string[]) => { u.push(now()); tails = next; };
  go(["5Y"]); go(["MAX"]);
  const a = u.undo(now)!; assert.ok(a.kind === "tails"); tails = a.tails;
  assert.deepEqual(tails, ["5Y"]);
  const b = u.redo(now)!; assert.ok(b.kind === "tails"); tails = b.tails;
  assert.deepEqual(tails, ["MAX"]);
  tails = (u.undo(now) as any).tails; go(["6M"]);
  assert.equal(u.redo(now), null);   // a new edit drops the redo
});

ok("saved graphs: type, period, number of securities", () => {
  assert.equal(graphType(["1Y", "VS", "X", "SPREAD"]), "Spread");
  assert.equal(graphType(["1Y", "VS", "X", "B100"]), "Normalized");
  assert.equal(graphType(["5MIN", "1D"]), "Intraday");
  assert.equal(graphType(["1Y", "ADD:X|PR005"]), "Multi");
  assert.equal(graphType(["1Y"]), "Standard");
  assert.equal(graphPeriod(["1D"]).en, "1 Min");
  assert.equal(graphPeriod(["WEEKLY", "5Y"]).en, "Weekly");
  assert.ok(graphPeriod(["5MIN"]).mins < graphPeriod(["DAILY"]).mins);
  assert.equal(graphSecCount(["VS", "A", "ADD:B|PR005", "ADD:.|PE_RATIO", "ADD:B|PE_RATIO"]), 3);
});
ok("untouched starter graphs go, the user's stay; import renumbers", () => {
  const list: GraphRec[] = [{ id: 19, title: "Graph 19", security: "AAPL.US", tails: ["1Y", "BARS"], tags: [] }, { id: 2, title: "Daily with TA", security: "PETR4", tails: ["1Y", "MA"], tags: [], viewed: "x" },
    { id: 3, title: "Mine", security: "VALE3", tails: ["1Y"], tags: [] }];
  assert.deepEqual(dropStarters(list).map((g) => g.id), [2, 3]);
  assert.equal(nextGraphId([]), 1);
  const got = importGraphs({ graphs: [{ title: "A", security: "petr4", tails: ["1Y", "bad tail", 3] }, { x: 1 }] }, list, "Desk");
  assert.deepEqual(got, [{ id: 20, title: "A", security: "PETR4", tails: ["1Y"], tags: [], pack: "Desk" }]);
  assert.deepEqual(importGraphs("nonsense", list, "p"), []);
});

ok("suggested charts follow the kind of security", () => {
  assert.deepEqual(suggested("SERIES", "SGS:432", undefined), []);
  assert.ok(suggested("US", "AAPL.US", "IDX_GSPC.YF").some((x) => x.tails?.includes("IDX_GSPC.YF")));
  assert.ok(!suggested("B3X", "BOVA11", "IBOV.IDX").some((x) => x.tails?.some((y) => y.includes("PE_RATIO"))));
  assert.ok(suggested("INDEX", "IBOV.IDX", "IDX_GSPC.YF").every((x) => !x.tails?.some((y) => y.includes("SHORT_INT"))));
  assert.deepEqual(keepOnSuggest(["1Y", "THEME:BLUE", "CCY:USD", "VS", "X"]), ["THEME:BLUE", "CCY:USD"]);
});

ok("minor units", () => {
  assert.deepEqual(minorUnit("GBp"), { ccy: "GBP", k: 0.01 });
  assert.deepEqual(minorUnit("BRL"), { ccy: "BRL", k: 1 });
  assert.equal(minorUnit(null), null);
});

ok("drawing geometry", () => {
  const r = regression([1, 3, 5, 7])!;
  near(r.a, 1); near(r.b, 2); near(r.sd, 0); near(r.r2, 1);
  assert.equal(regression([1, 2]), null);
  const m = measure(0, 100, 365.25 * 86400 * 2, 121);
  near(m.abs, 21); near(m.pct!, 21); near(m.annual!, 10); near(m.days, 730.5);
  assert.equal(measure(0, 100, 86400, 110).annual, null);
  assert.deepEqual(pitchfork({ x: 0, y: 0 }, { x: 10, y: 10 }, { x: 10, y: -10 }), { mid: { x: 10, y: 0 }, dx: 10, dy: 0 });
  near(toEdge({ x: 10, y: 10 }, 1, 0, 100, 50), 90);
  near(toEdge({ x: 10, y: 10 }, 0, -2, 100, 50), 5);
});
ok("distribution of returns", () => {
  const d = returnBins([100, 101, 102, 101, 103, 104, 102], 4)!;
  assert.equal(d.count, 6);
  assert.equal(d.bins.reduce((a, b) => a + b.n, 0), 6);
  assert.equal(returnBins([1, 2], 4), null);
});

ok("add data: fields, studies, series, securities", () => {
  const fields = [{ code: "PE_RATIO", short: ["P/L", "P/E"], name: ["P/L (12 meses)", "Trailing 12M P/E"] }];
  const ticker = (tk: string[]) => (/^[A-Z0-9.]+$/.test(tk[0]) ? (tk[1] === "US" ? { id: `${tk[0]}.US`, used: 2 } : { id: tk[0], used: 1 }) : null);
  assert.deepEqual(parseAdd("p/e", fields, ["RSI"], ticker), { kind: "field", code: "PE_RATIO" });
  assert.deepEqual(parseAdd("rsi", fields, ["RSI"], ticker), { kind: "study", id: "RSI" });
  assert.deepEqual(parseAdd("sgs:432", fields, [], ticker), { kind: "series", id: "SGS:432" });
  assert.deepEqual(parseAdd("aapl us equity p/e", fields, [], ticker), { kind: "sec", id: "AAPL.US", field: "PE_RATIO" });
  assert.deepEqual(parseAdd("VALE3", fields, [], ticker), { kind: "sec", id: "VALE3", field: "PR005" });
  assert.equal(parseAdd("", fields, [], ticker), null);
});

ok("toggle tails resolve defaults and last-tail-wins conflicts", () => {
  assert.equal(hasDist([], true), true);
  assert.equal(hasDist(["DIST"], false), true);
  assert.equal(hasDist(["DIST", "NODIST"], true), false);
  assert.equal(hasDist(["NODIST", "DIST"], false), true);
  assert.equal(isInverted([], false), false);
  assert.equal(isInverted(["INV", "NOINV"], true), false);
  assert.equal(isBandChart(["BAND"], false), true);
  assert.equal(isBandChart(["BAND", "NOBAND"], true), false);
  assert.equal(eventStyleOf([], "axis"), "axis");
  assert.equal(eventStyleOf(["EVFLOAT", "EVAXIS"], "floating"), "axis");
  assert.equal(eventStyleOf(["EVAXIS", "EVFLOAT"], "axis"), "floating");
});

ok("chart title tail encodes, collapses spaces, truncates to 120 chars and clears", () => {
  const longTitle = "  P/E   Relative    " + "X".repeat(140);
  const tails = withChartTitle(["1Y", "TITLE:Old"], longTitle);
  assert.equal(tails.filter((x) => x.startsWith("TITLE:")).length, 1);
  assert.equal(chartTitleOf(tails), longTitle.replace(/\s+/g, " ").trim().slice(0, 120));
  assert.deepEqual(withChartTitle(tails, "   "), ["1Y"]);
  assert.equal(chartTitleOf(["1Y", "TITLE:%ZZ"]), "%ZZ");
});

console.log(`${n} chart-core checks passed`);
