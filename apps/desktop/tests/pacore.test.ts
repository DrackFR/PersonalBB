// PORT analytics pure helpers: ticks, regrouping keeps the totals, top/bottom lists, commentary, task checks.
// Run: node --experimental-strip-types --no-warnings tests/pacore.test.ts
import assert from "node:assert/strict";

const { niceTicks, regroup, topBottom, attrNarrative, cellNum, tickerList, taskProblems } = await import("../src/pacore.ts");

// ticks cover the range with round steps
assert.deepEqual(niceTicks(0, 1, 5), [0, 0.2, 0.4, 0.6, 0.8, 1]);
const tk = niceTicks(-0.031, 0.047, 4);
assert.ok(tk[0] <= -0.031 && tk[tk.length - 1] >= 0.047, String(tk));
assert.ok(tk.includes(0));
assert.equal(niceTicks(5, 5).length > 1, true);

const sec = (ticker: string, sector: string, wp: number, wb: number, al: number, se: number, cu = 0) => ({
  ticker, sector, ccy: cu ? "USD" : "BRL", asset_class: "br_eq", wp, wb, active: wp - wb, ret: 0.1,
  allocation: al, selection: se, currency: cu, total: al + se + cu, contrib_p: wp * 0.1, contrib_b: wb * 0.08,
});
const secs = [sec("AAAA3", "Fin", 0.3, 0.2, 0.001, 0.004), sec("BBBB3", "Fin", 0.2, 0.1, 0.0005, -0.002),
  sec("CCCC3", "Util", 0.0, 0.4, -0.003, 0.001), sec("DDDD.US", "Exterior", 0.5, 0.0, 0.002, 0.003, 0.004)];
const g = regroup(secs, (s) => s.sector);
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
assert.ok(Math.abs(sum(g.map((x) => x.total ?? 0)) - sum(secs.map((s) => s.total))) < 1e-15);
assert.equal(g.find((x) => x.id === "Fin")?.n, 2);
assert.ok(Math.abs((g.find((x) => x.id === "Fin")?.allocation ?? 0) - 0.0015) < 1e-15);
const byCcy = regroup(secs, (s) => s.ccy ?? "BRL");
assert.deepEqual(byCcy.map((x) => x.id).sort(), ["BRL", "USD"]);
assert.equal(regroup([{ ...secs[0], allocation: null, selection: null, total: null }], (s) => s.sector)[0].total, null);

const tb = topBottom(secs, (s) => s.selection, 2);
assert.deepEqual(tb.top.map((s) => s.ticker), ["AAAA3", "DDDD.US"]);
assert.deepEqual(tb.bottom.map((s) => s.ticker), ["BBBB3"]);

const n = attrNarrative({ port_ret: 0.12, bench_ret: 0.08, active: 0.04, bench_name: "Ibovespa",
  totals: { allocation: 0.01, selection: 0.025, interaction: 0.005, currency: 0 },
  rows: [{ sector: "Fin", allocation: 0.01, selection: 0.02, interaction: 0, total: 0.03 }, { sector: "Util", allocation: -0.002, selection: 0, interaction: 0, total: -0.002 }],
  securities: secs });
assert.ok(n.en.startsWith("The portfolio outperformed the Ibovespa by 4.00 pp"), n.en);
assert.ok(n.en.includes("security selection"), n.en);
assert.ok(n.pt.includes("Fin"));
assert.ok(n.en.includes("Not owning CCCC3"), n.en);
assert.ok(attrNarrative({ port_ret: 0.1, bench_ret: null, active: null }).pt.includes("sem retorno"));

assert.equal(cellNum(""), null);
assert.equal(cellNum("2,5"), 2.5);
assert.ok(Number.isNaN(cellNum("abc") as number));
assert.deepEqual(tickerList("petr4, vale3;PETR4  itub4"), ["PETR4", "VALE3", "ITUB4"]);

const task = { name: "x", description: "", bench: "IBOV", start: "ledger", cash: 0, long_only: true, cost_bps: 10,
  goals: [], universes: [{ source: "list", rule: "trade", tickers: [] }],
  constraints: [{ field: "turnover", group: "*", relative: "portfolio", min: 5, max: 1, tradeoff: 0 }],
  properties: [{ security: "*", relative: "none", min: NaN, max: null, min_hold: null, min_trade: null, max_trade: null, lot: 1 }] };
const probs = taskProblems(task).map((p) => p.en);
assert.ok(probs.includes("Add at least one goal"));
assert.ok(probs.includes("Constraint 1: min > max"));
assert.ok(probs.includes("Property 1: invalid number"));
assert.ok(probs.includes("Universe 1: empty list"));
console.log("pacore ok");
