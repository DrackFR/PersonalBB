// Pure logic of CBRT, FOMS, FCI/CLI, COUN, SURV and CPFC (functions/macrosurv-core.ts).
import assert from "node:assert/strict";
import { byGroup, diffSides, linePaths, moveText, PHASES, signed, spread, surveyColumns, worstSource, type SurveyLine } from "../src/functions/macrosurv-core.ts";

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed++;
  console.log(`ok - ${name}`);
}

test("a policy move is written with its direction and size", () => {
  assert.equal(moveText({ date: "2030-01-01", from: 4, to: 4.25, bp: 25 }, "pt"), "▲ 25 pb");
  assert.equal(moveText({ date: "2030-01-01", from: 14, to: 13.5, bp: -50 }, "en"), "▼ 50 bp");
  assert.equal(moveText(null, "pt"), null);
});

test("signed figures keep missing values missing and never write -0.0", () => {
  assert.equal(signed(1.25, 1), "+1.3");
  assert.equal(signed(-0.4, 1), "-0.4");
  assert.equal(signed(-0.01, 1), "0.0");
  assert.equal(signed(0, 0), "0");
  assert.equal(signed(null), null);
  assert.equal(signed(undefined), null);
});

test("word operations split into the earlier and the new sentence", () => {
  const sides = diffSides([["=", "the Committee decided to"], ["-", "maintain"], ["+", "raise"], ["=", "the range"]]);
  assert.deepEqual(sides.old, [[false, "the Committee decided to"], [true, "maintain"], [false, "the range"]]);
  assert.deepEqual(sides.new, [[false, "the Committee decided to"], [true, "raise"], [false, "the range"]]);
});

test("every cycle phase has both languages", () => {
  for (const key of ["expansion", "downturn", "slowdown", "recovery"]) assert.equal(PHASES[key].length, 2);
});

const line = (source: string, values: Record<string, number>): SurveyLine => ({ source, def_pt: "d", def_en: "d", round: null, values, computed: [] });

test("survey columns are the years some source fills, longer run last", () => {
  const lines = [line("a", { "2031": 2, LT: 2.1 }), line("b", { "2030": 1, "2035": 9 })];
  assert.deepEqual(surveyColumns(lines, ["2030", "2031", "2032"]), ["2030", "2031", "LT"]);
});

test("the spread needs two sources", () => {
  const lines = [line("a", { "2030": 2.5 }), line("b", { "2030": 1.9 }), line("c", {})];
  assert.equal(spread(lines, "2030"), 0.6);
  assert.equal(spread(lines.slice(0, 1), "2030"), null);
});

test("line paths split at gaps and centre a flat series", () => {
  assert.equal(linePaths([1, 2, null, 3, 4], 100, 20).length, 2);
  assert.deepEqual(linePaths([5, 5], 100, 20, 0), ["0.0,10.0 100.0,10.0"]);
  assert.deepEqual(linePaths([1], 100, 20), []);
  assert.deepEqual(linePaths([null, null], 100, 20), []);
});

test("commodities keep the order of their groups", () => {
  const groups = byGroup([{ group: "Energy", n: 1 }, { group: "Grains", n: 2 }, { group: "Energy", n: 3 }, { group: null, n: 4 }]);
  assert.deepEqual(groups.map(([g, rows]) => [g, rows.map((r) => r.n)]), [["Energy", [1, 3]], ["Grains", [2]], ["—", [4]]]);
});

test("the status line takes the oldest reading and names the failed sources", () => {
  const w = worstSource({ a: { ingested_at: "2030-01-02T00:00:00Z" }, b: { ingested_at: "2030-01-01T00:00:00Z", stale: true },
    c: { error: "down" }, d: null });
  assert.equal(w.ingested, "2030-01-01T00:00:00Z");
  assert.equal(w.stale, true);
  assert.deepEqual(w.failed, ["c"]);
});

console.log(`${passed} passed`);
