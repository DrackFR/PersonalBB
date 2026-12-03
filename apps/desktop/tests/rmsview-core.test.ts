// RMSI / RMST pure logic (src/functions/rmsview-core.ts): filtering, grouping and sorting of the idea pipeline, grid
// number formats, chart maths (ticks, step lines, crosshair lookups, tag spreading), the thesis word diff, the
// thesis-tracking checks and KPI surprise.
// Run: node --experimental-strip-types --no-warnings tests/rmsview-core.test.ts
import assert from "node:assert/strict";
import type { Pipeline, PipeRow } from "../src/functions/rmsview-core.ts";

const k = await import("../src/functions/rmsview-core.ts");
let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

const row = (ticker: string, o: Partial<PipeRow> = {}): PipeRow => ({ ticker, ...o });
const pipe: Pipeline = {
  asof: "2026-12-03",
  stages: [
    { value: "WIP", order: 2, count: 3, rows: [
      row("KRKNF.US", { name: "Kraken Robotics", stage: "WIP", days_in_stage: 7, px_chg_in_stage: 0.012, analyst: "Ana", theme: "Robotics" }),
      row("WMT.US", { name: "Walmart Inc", stage: "WIP", days_in_stage: 185, px_chg_in_stage: -0.039, analyst: "Bruno", theme: "Retail" }),
      row("COST.LN", { name: "Costain Group", stage: "WIP", days_in_stage: null, analyst: "ana", theme: "Infra" }),
    ] },
    { value: "IDEA", order: 1, count: 1, rows: [row("PETR4", { name: "Petróleo Brasileiro", stage: "IDEA", days_in_stage: 62, analyst: "Bruno" })] },
    { value: "APPROVED", order: 4, count: 0, rows: [] },
    { value: "INVESTED", order: 5, count: 1, rows: [row("RKLB.US", { name: "Rocket Lab", stage: "INVESTED", days_in_stage: 8, rec: "Buy" })] },
  ],
};

ok("grouping: stage order, empty stages hidden, filter by stage / analyst / search", () => {
  const g = k.groupPipeline(pipe, k.emptyFilter(), null);
  assert.deepEqual(g.map((x) => x.stage.value), ["IDEA", "WIP", "INVESTED"]);
  assert.deepEqual(k.groupPipeline(pipe, { ...k.emptyFilter(), stages: ["WIP"] }, null).map((x) => x.rows.length), [3]);
  const ana = k.groupPipeline(pipe, { ...k.emptyFilter(), analyst: "ANA" }, null);
  assert.deepEqual(ana.flatMap((x) => x.rows.map((r) => r.ticker)), ["KRKNF.US", "COST.LN"], "analyst match ignores case");
  assert.deepEqual(k.groupPipeline(pipe, { ...k.emptyFilter(), q: "petroleo" }, null).flatMap((x) => x.rows.map((r) => r.ticker)), ["PETR4"], "accents folded");
  assert.deepEqual(k.groupPipeline(pipe, { ...k.emptyFilter(), q: "wal ret" }, null).flatMap((x) => x.rows.map((r) => r.ticker)), ["WMT.US"], "all words must match");
  assert.deepEqual(k.groupPipeline(null, k.emptyFilter(), null), []);
});

ok("sorting within groups: numbers, blanks last both ways, stable, text", () => {
  const wip = pipe.stages[0].rows;
  assert.deepEqual(k.sortPipe(wip, { key: "days", dir: "asc" }).map((r) => r.ticker), ["KRKNF.US", "WMT.US", "COST.LN"]);
  assert.deepEqual(k.sortPipe(wip, { key: "days", dir: "desc" }).map((r) => r.ticker), ["WMT.US", "KRKNF.US", "COST.LN"]);
  assert.deepEqual(k.sortPipe(wip, { key: "name", dir: "asc" }).map((r) => r.ticker), ["COST.LN", "KRKNF.US", "WMT.US"]);
  assert.deepEqual(k.sortPipe(wip, null).map((r) => r.ticker), wip.map((r) => r.ticker), "no sort keeps order");
  assert.equal(k.sortValue(row("X", { stage: "INVESTED" }), "stage"), 5);
  assert.equal(k.sortValue(row("X", { rec: "Hold" }), "rec"), 3);
  assert.deepEqual(k.nextSort(null, "days", true), { key: "days", dir: "desc" });
  assert.deepEqual(k.nextSort({ key: "days", dir: "desc" }, "days", true), { key: "days", dir: "asc" });
  assert.deepEqual(k.nextSort({ key: "days", dir: "desc" }, "name", false), { key: "name", dir: "asc" });
  assert.deepEqual(k.distinct(k.allRows(pipe), "analyst"), ["Ana", "Bruno"], "distinct ignores case, keeps first spelling");
});

ok("grid formats: price digits, signed percent, stage tokens, labels", () => {
  assert.equal(k.fmtPx(2280, "en"), "2,280");
  assert.equal(k.fmtPx(218000, "en"), "218,000");
  assert.equal(k.fmtPx(41.27, "en"), "41.3");
  assert.equal(k.fmtPx(4.371, "en"), "4.37");
  assert.equal(k.fmtPx(4.371, "en", "0"), "4");
  assert.equal(k.fmtPx(null, "en"), "");
  assert.equal(k.signedPct(0.012, "en"), "+1.2%");
  assert.equal(k.signedPct(-0.225, "en"), "-22.5%");
  assert.equal(k.signedPct(4.398, "en"), "+439.8%");
  assert.equal(k.signedPct(0.00001, "en"), "0.0%");
  assert.equal(k.signedPct(null, "en"), "");
  assert.equal(k.signedPct(0.5, "pt"), "+50,0%");
  assert.equal(k.signOf(-0.1), "down");
  assert.equal(k.signOf(0), "");
  assert.equal(k.stageToken("wip"), "--stage-wip");
  assert.equal(k.stageToken("???"), "--stage-idea");
  assert.equal(k.shortLabel("KRKNF US Equity"), "KRKNF US");
  assert.equal(k.shortLabel("PETR4 BZ Equity"), "PETR4 BZ");
});

ok("axis ticks: nice steps cover the range; time ticks pick half months / months / years", () => {
  const a = k.niceTicks(6150, 7530, 6);
  assert.ok(a.lo <= 6150 && a.hi >= 7530);
  assert.equal(a.step, 250);
  assert.equal(k.stepDigits(0.25), 2);
  assert.equal(k.stepDigits(50), 0);
  const flat = k.niceTicks(5, 5, 4);
  assert.ok(flat.lo < 5 && flat.hi > 5, "a flat series still gets a range");
  const t0 = k.dayMs("2025-07-01"), t1 = k.dayMs("2026-07-01");
  const wide = k.timeTicks(t0, t1, 1600, "en");
  assert.equal(wide[0].label, "Jul 15");
  assert.equal(wide[1].label, "Jul 31");
  assert.equal(wide[0].year, "2025", "first tick carries the year");
  const jan = wide.find((x) => x.year === "2026");
  assert.ok(jan && jan.label === "Jan 15");
  const narrow = k.timeTicks(t0, t1, 500, "en");
  assert.ok(narrow.length <= 9 && narrow.every((x) => !/\d/.test(x.label) || /^\d{4}$/.test(x.label)), "months or quarters when narrow");
  const years = k.timeTicks(k.dayMs("2010-01-01"), k.dayMs("2026-01-01"), 300, "en");
  assert.ok(years.every((x) => /^\d{4}$/.test(x.label)));
  assert.deepEqual(k.timeTicks(t1, t0, 800, "en"), []);
});

ok("series: points, step and line paths with gaps, lookups, tags", () => {
  const pts = k.toPoints([["2026-01-03", 10], ["2026-01-01", null], ["2026-01-05", 12], ["bad", 3]]);
  assert.deepEqual(pts.map((p) => p.v), [null, 10, 12]);
  const X = (t: number) => (t - k.dayMs("2026-01-01")) / 864e5 * 10, Y = (v: number) => 100 - v;
  assert.equal(k.linePath(pts, X, Y), "M20.0,90.0L40.0,88.0");
  const step = k.toPoints([["2026-01-01", null], ["2026-01-02", 5], ["2026-01-04", 7]]);
  assert.equal(k.stepPath(step, X, Y, k.dayMs("2026-01-06")), "M10.0,95.0H30.0V93.0H50.0");
  assert.equal(k.valueAt(step, k.dayMs("2026-01-03")), 5);
  assert.equal(k.valueAt(step, k.dayMs("2025-12-31")), null);
  assert.equal(k.nearestTime(pts, k.dayMs("2026-01-04") + 1), k.dayMs("2026-01-05"));
  assert.equal(k.lastValue(step), 7);
  const spread = k.spreadTags([50, 52, 200], 14, 0, 210);
  assert.ok(spread[1] - spread[0] >= 14 && spread[2] === 200);
  const clamp = k.spreadTags([-5, 300], 14, 0, 210);
  assert.deepEqual(clamp, [7, 203]);
});

ok("thesis word diff", () => {
  const d = k.wordDiff("NVIDIA remains the clear leader in AI", "NVIDIA remains a clear leader in AI infrastructure");
  assert.deepEqual(d.filter((o) => o.op !== "=").map((o) => `${o.op}${o.text.trim()}`), ["-the", "+a", "+infrastructure"]);
  assert.equal(d.filter((o) => o.op !== "+").map((o) => o.text).join(""), "NVIDIA remains the clear leader in AI", "old text rebuilt");
  assert.equal(d.filter((o) => o.op !== "-").map((o) => o.text).join(""), "NVIDIA remains a clear leader in AI infrastructure", "new text rebuilt");
  assert.deepEqual(k.diffStats(d), { added: 2, removed: 1 });
  assert.deepEqual(k.wordDiff("", ""), []);
  assert.deepEqual(k.wordDiff("a b", "a b", 1), [{ op: "-", text: "a b" }, { op: "+", text: "a b" }], "fallback past the cell cap");
});

ok("thesis checks and KPI surprise", () => {
  const c = k.thesisChecks({
    company: { last: 240 }, research: { rec: "Buy", last_model_date: "2026-02-17" },
    targets: [{ key: "base", price: 400, exp_return: 0.6667 }, { key: "bear", price: 250 }, { key: "bull", price: 500 }],
    thesis: { text: "x", as_of: "2026-11-20" }, kpis: [{ surprise: 0.1 }, { surprise: -0.05 }, { surprise: -0.2 }],
  }, "2026-12-03");
  const by = Object.fromEntries(c.map((x) => [x.key, x.status]));
  assert.equal(by.bear, "bad", "price under the bear target");
  assert.equal(by.base, "ok");
  assert.equal(by.rec, "ok");
  assert.equal(by.thesis, "ok");
  assert.equal(by.model, "bad", "model older than 240 days");
  assert.equal(by.kpi, "warn");
  const opp = k.thesisChecks({ company: { last: 100 }, research: { rec: "Sell" }, targets: [{ key: "base", price: 150 }] }, "2026-12-03");
  assert.equal(opp.find((x) => x.key === "rec")?.status, "warn");
  assert.equal(opp.find((x) => x.key === "thesis")?.status, "na");
  assert.equal(k.thesisChecks({}, "2026-12-03")[0].status, "na");
  assert.equal(k.kpiSurprise({ expected: 100, actual: 110 })?.toFixed(2), "0.10");
  assert.equal(k.kpiSurprise({ expected: 0, actual: 5 }), null);
  assert.equal(k.kpiSurprise({ surprise: -0.3, expected: 1, actual: 2 }), -0.3);
  assert.equal(k.parseNumber("1,234.5"), 1234.5);
  assert.equal(k.parseNumber("1.234,5"), 1234.5);
  assert.equal(k.parseNumber("12,5"), 12.5);
  assert.equal(k.parseNumber("12%"), 12);
  assert.equal(k.parseNumber(""), null);
  assert.equal(k.parseNumber("abc"), null);
  assert.equal(k.thesisText({ text: "hi" }), "hi");
});

console.log(`rmsview-core: ${n} ok`);
