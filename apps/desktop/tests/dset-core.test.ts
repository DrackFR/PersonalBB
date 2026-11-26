import assert from "node:assert/strict";
import { chartRows, colOrder, csvRows, filterText, parseFilter, parseTails, pctChange, periodLabel, stack, treeRows, viewTails, type PivotRow } from "../src/functions/dset-core.ts";

const row = (key: string, values: (number | null)[], o: Partial<PivotRow> = {}): PivotRow => ({ key, label: [key, key], depth: 1, values, ...o });
const rows = [row("g:EUR", [3, 9], { group: true }), row("NL", [1, 2], { parent: "g:EUR", depth: 2 }), row("FR", [2, 7], { parent: "g:EUR", depth: 2 }),
  row("g:ASI", [5, null], { group: true }), row("JP", [5, null], { parent: "g:ASI", depth: 2 })];
const total = row("total", [8, 9], { depth: 0 });
const text = (l: [string, string]) => l[1];
const keys = (o: any) => treeRows(rows, total, { col: 1, dir: -1, closed: new Set(), text, ...o }).map((r) => r.key);

assert.deepEqual(keys({}), ["total", "g:EUR", "FR", "NL", "g:ASI", "JP"]);       // missing sorts last in both directions
assert.deepEqual(keys({ dir: 1 }), ["total", "g:EUR", "NL", "FR", "g:ASI", "JP"]);
assert.deepEqual(keys({ closed: new Set(["g:EUR"]) }), ["total", "g:EUR", "g:ASI", "JP"]);
assert.deepEqual(keys({ closed: new Set(["total"]) }), ["total"]);
assert.deepEqual(keys({ query: "jp" }), ["total", "g:ASI", "JP"]);
assert.deepEqual(keys({ col: "label", dir: 1 }), ["total", "g:ASI", "JP", "g:EUR", "FR", "NL"]);

assert.deepEqual(colOrder(3, true), [2, 1, 0]);
assert.equal(periodLabel("2026-08"), "8/2026");
assert.equal(periodLabel("2026-Q3"), "Q3/2026");
assert.equal(periodLabel("2026-11-13"), "2026-11-13");

assert.equal(filterText({ country: ["NL", "FR"], mode: [] }), "country:NL|FR");
assert.deepEqual(parseFilter("country:NL|FR;mode:V"), { country: ["NL", "FR"], mode: ["V"] });
assert.deepEqual(parseFilter(""), {});

assert.deepEqual(csvRows([total, rows[1]], [1, 0], text), [["total", 9, 8], ["    NL", 2, 1]]);
assert.deepEqual(chartRows(rows, new Set(), 2).map((r) => r.key), ["FR", "JP"]);
assert.deepEqual(chartRows(rows, new Set(["g:ASI"])).map((r) => r.key), ["g:ASI"]);
assert.deepEqual(stack([rows[1], rows[2]], [0, 1]).tops, [[1, 2], [3, 9]]);
assert.equal(stack([row("x", [-1])], [0]).ok, false);
assert.equal(pctChange(110, 100)!.toFixed(2), "0.10");
assert.equal(pctChange(1, 0), null);
assert.equal(pctChange(1, -1), null);

const saved = { id: "LNGJ", tab: "export", measure: "t", rows: "country", cols: "period", freq: "Q", start: "2022-07-31", end: "", f: "country:g:EUR", args: { product: "ALL" }, chart: true };
const back = parseTails(viewTails(saved));
assert.equal(back.id, "LNGJ");
assert.equal(back.tab, "export");
assert.equal(back.freq, "Q");
assert.equal(back.start, "2022-07-31");
assert.equal(back.f, "country:g:EUR");
assert.deepEqual(back.args, { product: "ALL" });
assert.equal(back.chart, true);
assert.deepEqual(parseTails([]), { args: {} });
console.log("dset-core ok");
