// REITP / REITBR / REITUS pure helpers (reit-core.ts) and the BI redirect (reit-bi.ts). Invented numbers only.
import assert from "node:assert/strict";
import { test } from "node:test";
import { biReitCommand } from "../src/functions/reit-bi.ts";
import { ffoBars, formatGap, formatMetric, gapBars, hasLine, historyGroups, isApprox, isFiiSymbol, marketOf, MAX_ROUNDS, median, medians,
  methodTip, metricLabel, parseWhere, peerRows, percentileOf, percentiles, quarterLabel, readBlock, shouldContinue, sortRows,
  spreadSeries, toTails, type Row } from "../src/functions/reit-core.ts";
import { settings } from "../src/state.ts";

settings.lang = "pt";

const row = (symbol: string, x: Record<string, unknown> = {}): Row => ({ symbol, cls: "IND", ...x });

test("format: a missing value stays missing (never 0), units follow the metric and the market", () => {
  for (const x of [null, undefined, "", NaN, Infinity]) assert.equal(formatMetric("p_nav", x), null, String(x));
  assert.equal(formatMetric("p_nav", 0.945), "0,95x");
  assert.equal(formatMetric("dy_12m", 0.0921), "9,21%");
  assert.equal(formatMetric("dy_12m", 0), "0,00%", "a real zero is shown");
  assert.equal(formatMetric("price", 112), "R$ 112,00");
  assert.equal(formatMetric("price", 9.5), "R$ 9,5000");
  assert.equal(formatMetric("price", 120, "us"), "US$ 120,00");
  assert.match(formatMetric("mcap", 1_120_000_000)!, /^R\$ 1,1/);
  assert.equal(formatMetric("n_assets", 3), "3");
  assert.equal(formatMetric("idx_mix", "IPCA"), "IPCA");
});

test("labels: the US column says book value at cost, not NAV", () => {
  assert.equal(metricLabel("p_nav"), "P/VP");
  assert.equal(metricLabel("p_nav", "us"), "P/VPA (custo)");
  assert.equal(metricLabel("dy_12m", "us"), "DY 12m");
  assert.equal(metricLabel("unknown_key"), "unknown_key");
});

test("approximate values: flag and tooltip come from method[key]", () => {
  const method = { mcap: { source: "brapi × CVM", approx: true, note: "informe 2026-11" }, price: { source: "brapi", approx: false, note: null } };
  assert.equal(isApprox(method, "mcap"), true);
  assert.equal(isApprox(method, "price"), false);
  assert.equal(isApprox(method, "ltv"), false);
  assert.equal(isApprox(undefined, "mcap"), false);
  assert.match(methodTip(method, "mcap")!, /Calculado \/ aproximado · brapi × CVM · informe 2026-11/);
  assert.equal(methodTip(method, "price"), "brapi");
  assert.equal(methodTip(method, "ltv"), undefined);
  assert.match(methodTip(undefined, "p_nav")!, /valor justo/);
});

test("median and percentile ignore missing values", () => {
  assert.equal(median([3, null, 1, undefined, 2]), 2);
  assert.equal(median([4, 1]), 2.5);
  assert.equal(median([null, "x"]), null);
  assert.equal(percentileOf(2, [1, 2, 3, 4]), 50);
  assert.equal(percentileOf(4, [1, null, 4]), 100);
  assert.equal(percentileOf(null, [1, 2]), null);
  assert.equal(percentileOf(2, [2]), null, "one value is not a ranking");
});

test("percentiles count the security once, whether or not the class list already holds it", () => {
  const me = row("AAAA11", { p_nav: 1.0 });
  const rest = [row("BBBB11", { p_nav: 0.5 }), row("CCCC11", { p_nav: 2 }), row("DDDD11", { p_nav: null })];
  assert.deepEqual(percentiles(me, rest, ["p_nav"]), percentiles(me, [me, ...rest], ["p_nav"]));
  assert.equal(Math.round(percentiles(me, rest, ["p_nav"]).p_nav!), 67);
  assert.deepEqual(medians([me, ...rest], ["p_nav", "ltv"]), { p_nav: 1, ltv: null });
});

test("sort: missing values last in both directions, ties by symbol", () => {
  const rows = [row("B", { dy_12m: 0.1 }), row("C", { dy_12m: null }), row("A", { dy_12m: 0.1 }), row("D", { dy_12m: 0.2 })];
  assert.deepEqual(sortRows(rows, "-dy_12m").map((r) => r.symbol), ["D", "A", "B", "C"]);
  assert.deepEqual(sortRows(rows, "dy_12m").map((r) => r.symbol), ["A", "B", "D", "C"]);
  assert.deepEqual(rows.map((r) => r.symbol), ["B", "C", "A", "D"], "the input is not reordered");
});

test("peers: the security first and marked, then by market value, without repeating it", () => {
  const me = row("AAAA11", { mcap: 1 });
  const out = peerRows(me, [row("BBBB11", { mcap: 5 }), me, row("CCCC11", { mcap: 9 }), row("DDDD11", { mcap: null })], 2);
  assert.deepEqual(out.map((r) => [r.symbol, r.role ?? ""]), [["AAAA11", "target"], ["CCCC11", ""], ["BBBB11", ""]]);
});

test("symbols: FIIs open the Brazilian profile, US tickers the US one, anything else none", () => {
  assert.equal(isFiiSymbol("HGLG11"), true);
  assert.equal(isFiiSymbol("PETR4"), false);
  assert.deepEqual(marketOf("hglg11"), { market: "br", symbol: "HGLG11" });
  assert.deepEqual(marketOf("PLD"), { market: "us", symbol: "PLD" });
  assert.deepEqual(marketOf("PLD.US"), { market: "us", symbol: "PLD" });
  for (const s of ["PETR4", "BTC-USD.CRYPTO", "CDI.IDX", "USDBRL.FX", "", undefined]) assert.equal(marketOf(s), null, String(s));
});

test("FFO history: quarter labels and blank quarters", () => {
  assert.equal(quarterLabel("2026Q3"), "3T26");
  assert.equal(quarterLabel("2026-Q1"), "1T26");
  assert.equal(quarterLabel(null), "—");
  const bars = ffoBars([{ quarter: "2026Q2", ffo_ps: 2.8, dist_ps: 2.58, payout: 0.92 }, { quarter: "2026Q3", ffo_ps: null }]);
  assert.deepEqual(bars.map((b) => [b.label, b.ffo, b.dist]), [["2T26", 2.8, 2.58], ["3T26", null, null]]);
  assert.deepEqual(ffoBars(null), []);
});

test("spread series: sorted by month, holes kept as null", () => {
  const s = spreadSeries([{ date: "2026-11-01", dy_12m: 0.091, ntnb: 0.082, spread: 0.009 }, { date: "2026-10-01", dy_12m: 0.092, ntnb: null, spread: null }]);
  assert.deepEqual(s.dates, ["2026-10-01", "2026-11-01"]);
  assert.deepEqual(s.lines.map((l) => l.values), [[0.092, 0.091], [null, 0.082], [null, 0.009]]);
  assert.equal(hasLine(s.lines), true);
  assert.equal(hasLine(spreadSeries([]).lines), false);
});

test("history groups: ALL first, then the class order; a single point is no history", () => {
  const two = [{}, {}];
  assert.deepEqual(historyGroups({ RET: two, IND: two, ALL: two, OFF: [{}] }, ["IND", "OFF", "RET"]), ["ALL", "IND", "RET"]);
  assert.deepEqual(historyGroups(null, []), []);
});

test("BR x US gaps: the worker's gap, else BR − US; none when a side is missing", () => {
  const rows = [
    { cls: "ALL", br: { p_nav: 0.9, dy_12m: 0.095 }, us: { p_nav: 2, dy_12m: 0.035 }, gap: { p_nav: -1.1, dy_12m: 0.06 } },
    { cls: "IND", br: { p_nav: 0.9 }, us: { p_nav: 1.4 } },
    { cls: "RET", br: { p_nav: 0.8 }, us: null },
  ];
  assert.deepEqual(gapBars(rows, "p_nav").map((b) => [b.label, b.gap === null ? null : Number(b.gap.toFixed(2))]), [["Todos", -1.1], ["IND", -0.5], ["RET", null]]);
  assert.equal(formatGap("dy_12m", 0.06), "+6,00 pp");
  assert.equal(formatGap("p_nav", -1.1), "-1,10x");
  assert.equal(formatGap("p_nav", null), null);
});

test("pending loop: asks again only while the pending count falls, within the round limit", () => {
  const run = (answers: number[]) => {
    let previous: number | null = null, i = 0;
    for (let round = 0; shouldContinue(answers[i], previous, round); round++) {
      previous = answers[i];
      i = Math.min(i + 1, answers.length - 1);
    }
    return i + 1;
  };
  assert.equal(run([0]), 1, "nothing pending: one request");
  assert.equal(run([20, 12, 4, 0]), 4);
  assert.equal(run([20, 12, 12]), 3, "no progress stops the loop");
  assert.equal(shouldContinue(5, null, MAX_ROUNDS), false);
});

test("tails: a class or a filter opens the universe; the US has no spread tab; round trip", () => {
  assert.deepEqual(parseWhere([], "br"), { tab: "CLASSES", cls: [], expr: "" });
  assert.deepEqual(parseWhere(["RET"], "br"), { tab: "UNIVERSO", cls: ["RET"], expr: "" });
  assert.deepEqual(parseWhere(["UNIVERSO", "RET", "P_NAV", "<", "0.9"], "br"), { tab: "UNIVERSO", cls: ["RET"], expr: "p_nav < 0.9" });
  assert.deepEqual(parseWhere(["SPREAD"], "br").tab, "SPREAD");
  assert.deepEqual(parseWhere(["SPREAD"], "us").tab, "CLASSES");
  const w = { tab: "UNIVERSO" as const, cls: ["IND"], expr: "dy_12m > 10%" };
  assert.deepEqual(parseWhere(toTails(w), "br"), w);
});

test("reading button: the reason it is off, as the AI screens say it", () => {
  const ready = { ai: { state: "missing" }, documents: [{}] };
  assert.equal(readBlock(ready, false), "");
  assert.equal(readBlock(null, false), "sem dados");
  assert.equal(readBlock({ ...ready, fixture: true }, false), "modo fixtures");
  assert.equal(readBlock({ ai: { state: "disabled", reason: "sem chave" }, documents: [{}] }, false), "sem chave");
  assert.equal(readBlock(ready, true), "há uma leitura em andamento");
  assert.equal(readBlock({ ai: { state: "running" }, documents: [{}] }, false), "há uma leitura em andamento");
  assert.equal(readBlock({ ai: { state: "missing" }, documents: [] }, false), "nenhum relatório para ler");
  assert.equal(readBlock(ready, false, "teto diário"), "teto diário");
});

test("BI codes of real estate open the REIT panels; other BI queries are left alone", () => {
  assert.equal(biReitCommand("REITN"), "REITUS");
  assert.equal(biReitCommand("RETRN INDD"), "REITUS UNIVERSO RET");
  assert.equal(biReitCommand("OFCRN"), "REITUS UNIVERSO OFF");
  assert.equal(biReitCommand("APTRN"), "REITUS UNIVERSO RES");
  assert.equal(biReitCommand("HLCRN"), "REITUS UNIVERSO HLT");
  for (const q of ["REALA", "SEMI", "REITN extra words", "", "banks"]) assert.equal(biReitCommand(q), undefined, q);
});
