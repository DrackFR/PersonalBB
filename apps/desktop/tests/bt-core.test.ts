// BT <GO>: the pure helpers (src/functions/bt-core.ts) — the rule catalogue against worker bt_engine.py, tails, request
// bodies on the worker's wire format, presets and optimiser points applied to the state, readers of the answer, trade
// filters / sorting / statistics, studies, scatter scales, the Pareto frontier and the Monte Carlo readers.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/bt-core.test.ts
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  DEFAULT_SETTINGS, RULE_TYPES, STAT_ROWS, SUB_PANELS, X_AXES, Y_AXES, alignSeries, applyPointParams, applyPreset, axisById, axisValue,
  buildOptimizeBody, buildRunBody, cloneState, defaultState, drawdownOf, extent, filterTrades, histogramOf, linScale, mcFan, mcHist, mcProb,
  mergeSettings, namedSeries, newRule, niceTicks, normalizeBars, normalizeRule, normalizeTrade, paramsText, paretoFrontier, parseBtTails,
  periodStart, rocOfMa, rollingVol, rsiOf, ruleProblem, ruleText, ruleWire, signalsOf, smaOf, sortTrades, statValue, strategyOf, toBtTails,
  topPoints, tradeStats, tradeWindow,
} from "../src/functions/bt-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const close = (a: number | null, b: number, eps = 1e-9) => assert.ok(a != null && Math.abs(a - b) < eps, `${a} ≉ ${b}`);

ok("the rule catalogue has the 15 kinds, each with unique parameter keys and defaults inside their bounds", () => {
  assert.equal(RULE_TYPES.length, 15);
  assert.equal(new Set(RULE_TYPES.map((r) => r.type)).size, 15);
  for (const r of RULE_TYPES) {
    assert.equal(r.type, r.type.toLowerCase());
    assert.equal(new Set(r.params.map((p) => p.key)).size, r.params.length, r.type);
    for (const p of r.params) {
      if (p.choices) assert.ok(p.choices.includes(String(p.def)), `${r.type}.${p.key}`);
      else if (p.text) assert.equal(typeof p.def, "string");
      else {
        assert.equal(typeof p.def, "number");
        if (p.min != null) assert.ok((p.def as number) >= p.min, `${r.type}.${p.key} min`);
        if (p.max != null) assert.ok((p.def as number) <= p.max, `${r.type}.${p.key} max`);
      }
    }
    assert.equal(ruleProblem([newRule(r.type)]), null, `${r.type} defaults must be valid`);
  }
});

// The catalogue must stay the worker's: same kinds, parameter names and defaults as bt_engine.RULE_DEFAULTS.
const engine = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../sidecar/src/personalbb_worker/bt_engine.py");
ok("the rule catalogue matches bt_engine.RULE_DEFAULTS (kinds, parameters, defaults)", () => {
  if (!existsSync(engine)) { console.log("  (bt_engine.py not in this checkout: skipped)"); return; }
  const src = readFileSync(engine, "utf8");
  const block = /RULE_DEFAULTS = \{([\s\S]*?)\n\}/.exec(src)?.[1];
  assert.ok(block, "RULE_DEFAULTS not found");
  const worker = new Map<string, Record<string, string>>();
  for (const m of block!.matchAll(/"(\w+)":\s*\{([^}]*)\}/g)) {
    const params: Record<string, string> = {};
    for (const kv of m[2].matchAll(/"(\w+)":\s*("[^"]*"|[-\d.]+)/g)) params[kv[1]] = kv[2].replace(/"/g, "");
    worker.set(m[1], params);
  }
  assert.deepEqual([...worker.keys()].sort(), RULE_TYPES.map((r) => r.type).sort());
  for (const r of RULE_TYPES) {
    const w = worker.get(r.type)!;
    assert.deepEqual(Object.keys(w).sort(), r.params.map((p) => p.key).sort(), r.type);
    for (const p of r.params) {
      if (typeof p.def === "number") assert.equal(Number(w[p.key]), p.def, `${r.type}.${p.key}`);
      else assert.equal(w[p.key].toUpperCase(), p.def.toUpperCase(), `${r.type}.${p.key}`);
    }
  }
});

ok("new rules take the catalogue defaults and unique ids; rule text names the parameters", () => {
  const a = newRule("sma_cross"), b = newRule("SMA_CROSS", { fast: 20 });
  assert.equal(a.type, "sma_cross");
  assert.deepEqual(a.params, { fast: 50, slow: 200 });
  assert.equal(b.params.fast, 20);
  assert.notEqual(a.id, b.id);
  assert.equal(ruleText(b, "en"), "SMA cross (20, 200)");
  assert.equal(ruleText(b, "pt"), "Cruzamento de médias simples (20, 200)");
  assert.equal(ruleText({ id: "x", type: "custom", params: {} }), "custom");
});

ok("worker rules are read flat ({ kind, ... }) or nested; choices upper-cased; unknown kinds keep their parameters", () => {
  const flat = normalizeRule({ kind: "bollinger", period: 10, k: 2.5, mode: "reversion" }, 3)!;
  assert.equal(flat.id, "r3");
  assert.equal(flat.type, "bollinger");
  assert.deepEqual(flat.params, { period: 10, k: 2.5, mode: "REVERSION" });
  assert.deepEqual(normalizeRule({ type: "RSI", params: { period: 10 } })?.params, { period: 10, low: 30, high: 70 });
  assert.deepEqual(normalizeRule({ kind: "my_rule", alpha: 1 })?.params, { alpha: 1 });
  assert.equal(normalizeRule({}), null);
  assert.equal(normalizeRule(null), null);
  assert.equal(normalizeRule("MACD")?.type, "macd");
});

ok("rules go on the wire flat, with numbers, upper-case choices and tickers", () => {
  assert.deepEqual(ruleWire({ id: "a", type: "bollinger", params: { period: "20", k: 2, mode: "breakout" } }), { kind: "bollinger", period: 20, k: 2, mode: "BREAKOUT" });
  assert.deepEqual(ruleWire({ id: "b", type: "bench_rel", params: { benchmark: " ibov.idx ", period: 63 } }), { kind: "bench_rel", benchmark: "IBOV.IDX", period: 63 });
});

ok("rule problems: the worker's bounds and orderings, in both languages", () => {
  assert.equal(ruleProblem([newRule("sma_cross")]), null);
  assert.ok(ruleProblem([]));
  assert.match(ruleProblem([newRule("sma_cross", { fast: 200, slow: 50 })])![1], /fast < slow/);
  assert.match(ruleProblem([newRule("rsi", { low: 80, high: 20 })])![1], /low < high/);
  assert.match(ruleProblem([newRule("zscore", { entry_z: 1, exit_z: 0 })])![1], /entry z < exit z/);
  assert.match(ruleProblem([newRule("regime_hmm", { k: 9 })])![1], /outside 2–6/);
  assert.match(ruleProblem([newRule("sma_cross", { fast: 2.5 })])![1], /outside/);
  assert.match(ruleProblem([newRule("bollinger", { mode: "sideways" })])![1], /invalid/);
  assert.match(ruleProblem([newRule("bench_rel", { benchmark: " " })])![1], /set/);
  assert.match(ruleProblem([{ id: "x", type: "nope", params: {} }])![1], /unknown kind/);
});

ok("tails parse and serialize back (round trip), unknown tokens ignored", () => {
  const s = parseBtTails(["10Y", "W", "LS", "OPT", "PRESET=Golden-Cross", "FROM=2015-01-02", "TO=2020-12-31", "MC=5000", "TRIALS=250", "OBJ=Calmar", "junk", "FROM=bad"], "PETR4");
  assert.equal(s.ticker, "PETR4");
  assert.equal(s.period, "10Y");
  assert.equal(s.freq, "W");
  assert.equal(s.settings.side, "LS");
  assert.equal(s.autoOptimize, true);
  assert.equal(s.presetTail, "golden-cross");
  assert.equal(s.start, "2015-01-02");
  assert.equal(s.end, "2020-12-31");
  assert.equal(s.today, false);
  assert.equal(s.mcScenarios, 5000);
  assert.equal(s.maxTrials, 250);
  assert.equal(s.objective, "calmar");
  const tails = toBtTails(s);
  assert.deepEqual(tails, ["10Y", "W", "LS", "PRESET=golden-cross", "FROM=2015-01-02", "TO=2020-12-31", "MC=5000", "TRIALS=250", "OBJ=calmar", "OPT"]);
  const again = parseBtTails(tails, "PETR4");
  assert.deepEqual(toBtTails(again), tails);
  assert.deepEqual(toBtTails(defaultState("X")), []);
});

ok("period start counts back years from today; 29 Feb lands on 28 Feb; MAX is all history", () => {
  assert.equal(periodStart("5Y", "2026-12-03"), "2021-12-03");
  assert.equal(periodStart("1Y", "2024-02-29"), "2023-02-28");
  assert.equal(periodStart("4Y", "2024-02-29"), "2020-02-29");
  assert.equal(periodStart("MAX", "2026-12-03"), null);
  assert.equal(periodStart("5Y", "bad"), null);
});

ok("run and optimize bodies follow bt_engine: flat rules, DAILY/WEEKLY, its settings keys, sub-panel ids", () => {
  const s = defaultState("AAPL.US");
  s.title = "Golden";
  s.rules = [{ id: "a", type: "sma_cross", params: { fast: 50, slow: 200 } }];
  const run = buildRunBody(s, "2026-12-03");
  assert.equal(run.start, "2021-12-03");
  assert.ok(!("end" in run));
  assert.equal(run.title, "Golden");
  assert.equal(run.freq, "DAILY");
  assert.equal(run.logic, "AND");
  assert.deepEqual(run.rules, [{ kind: "sma_cross", fast: 50, slow: 200 }]);
  assert.deepEqual(Object.keys(run.settings).sort(), Object.keys(DEFAULT_SETTINGS).sort());
  assert.deepEqual(run.benchmarks, ["BH"]);
  assert.deepEqual(run.sub_panels, ["ROC_MA", "DRAWDOWN"]);
  for (const id of SUB_PANELS.map((x) => x.id)) assert.ok(["ROC_MA", "VOL_3M", "RSI_14", "DRAWDOWN", "EXPOSURE"].includes(id));
  s.start = "2010-01-01"; s.end = "2020-01-01"; s.today = false; s.freq = "W";
  const opt = buildOptimizeBody(s, "2026-12-03", 11);
  assert.equal(opt.start, "2010-01-01");
  assert.equal(opt.end, "2020-01-01");
  assert.equal(opt.freq, "WEEKLY");
  assert.equal(opt.objective, "sharpe");
  assert.equal(opt.max_trials, 600);
  assert.equal(opt.mc_scenarios, 1000);
  assert.equal(opt.seed, 11);
  assert.ok(!("title" in opt) && !("sub_panels" in opt));
  // the body is a copy: editing it never edits the state
  run.rules[0].fast = 1;
  assert.equal(s.rules[0].params.fast, 50);
});

ok("presets (as bt_engine serves them) replace rules, logic, settings and studies but keep security and dates", () => {
  const s = defaultState("VALE3");
  s.start = "2018-01-01";
  const p = applyPreset(s, { id: "rsi_reversion", name: "RSI Reversal", name_pt: "Reversão por IFR", logic: "or",
    rules: [{ kind: "rsi", period: 2, low: 10, high: 90 }], settings: { ...DEFAULT_SETTINGS, side: "short", cost_bps: "7", stop_loss_pct: 0 },
    sub_panels: ["rsi_14", "drawdown"] }, "pt");
  assert.equal(p.ticker, "VALE3");
  assert.equal(p.start, "2018-01-01");
  assert.equal(p.logic, "OR");
  assert.deepEqual(p.rules[0].params, { period: 2, low: 10, high: 90 });
  assert.equal(p.settings.side, "SHORT");
  assert.equal(p.settings.cost_bps, 7);
  assert.equal(p.settings.stop_loss_pct, null);
  assert.deepEqual(p.subPanels, ["RSI_14", "DRAWDOWN"]);
  assert.equal(p.title, "Reversão por IFR");
  assert.equal(p.presetId, "rsi_reversion");
  assert.equal(s.rules[0].type, "sma_cross"); // the original is untouched
});

ok("settings merge checks enums and numbers, reads older spellings; zero risk limits mean off", () => {
  const m = mergeSettings(defaultState().settings, { side: "nope", sizing: "vol_target", execution: "close", capital: "1e6", slippage_bps: "x",
    borrow_pct: 2, trailing_stop_pct: 8, max_hold_bars: 2.4, take_profit_pct: -1 });
  assert.equal(m.side, "LONG");
  assert.equal(m.sizing, "VOL_TARGET");
  assert.equal(m.exec, "CLOSE");
  assert.equal(m.initial_capital, 1e6);
  assert.equal(m.slip_bps, 5);
  assert.equal(m.borrow_pa, 2);
  assert.equal(m.trailing_stop_pct, 8);
  assert.equal(m.max_hold_bars, 2);
  assert.equal(m.take_profit_pct, null);
  assert.equal(mergeSettings(m, { max_hold_bars: null }).max_hold_bars, null);
});

ok("an optimiser point applies its rules (bt_engine sends them), or its params by number / id / kind / bare key", () => {
  const s = defaultState("X");
  s.rules = [{ id: "r1", type: "sma_cross", params: { fast: 50, slow: 200 } }, { id: "r2", type: "rsi", params: { period: 14, low: 30, high: 70 } }];
  const a = applyPointParams(s, { params: { "r1.fast": 20, "2.low": 25, "rsi.high": 80, slow: 150, stop_loss_pct: 5 }, settings: { side: "LS" } });
  assert.deepEqual(a.rules[0].params, { fast: 20, slow: 150 });
  assert.deepEqual(a.rules[1].params, { period: 14, low: 25, high: 80 });
  assert.equal(a.settings.stop_loss_pct, 5);
  assert.equal(a.settings.side, "LS");
  assert.equal(s.rules[0].params.fast, 50);
  const b = applyPointParams(s, { id: "trial_7", params: { "1.fast": 9 }, rules: [{ kind: "macd", fast: 8, slow: 21, signal: 5 }] });
  assert.equal(b.rules.length, 1);
  assert.deepEqual(b.rules[0].params, { fast: 8, slow: 21, signal: 5 });
  assert.equal(paramsText({ params: { fast: 20, slow: 100 } }), "fast 20 · slow 100");
  assert.equal(paramsText({ rules: [{ kind: "macd", fast: 8, slow: 21, signal: 5 }] }), "MACD (8, 21, 5)");
});

ok("strategies and clones are deep copies; a strategy carries the wire rules", () => {
  const s = defaultState("X");
  const c = cloneState(s);
  c.rules[0].params.fast = 1;
  assert.equal(s.rules[0].params.fast, 50);
  const st = strategyOf(s, "Mine", "id1");
  assert.equal(st.id, "id1");
  assert.equal(st.name, "Mine");
  assert.deepEqual(st.rules, [{ kind: "sma_cross", fast: 50, slow: 200 }]);
  assert.ok(!("id" in strategyOf(s, "New")));
});

const raw = [
  { side: 1, entry_date: "2020-01-02", entry_px: 10, exit_date: "2020-02-03", exit_px: 12, bars: 21, gross_pnl: 210, costs: 10, net_pnl: 200, pct_pnl: 20, mae_pct: -3, mfe_pct: 25, reason: "signal" },
  { side: "SHORT", entry: "2020-03-02", entry_price: 12, exit: "2020-03-20", exit_price: 13, sessions: 14, pnl: -100, costs: 5, ret: -0.0833 },
  { direction: "long", entry_date: "2020-05-01", entry_px: 11, bars: 5, net_pnl: 50, pct_pnl: 4.5 },
];
// bt_engine's own trade record
const engineTrade = normalizeTrade({ id: 7, side: "LONG", entry_date: "2021-01-04", entry_price: 10, exit_date: null, exit_price: null, bars: 3, qty: 1,
  gross_pnl: 5, costs: 1, net_pnl: 4, pct_pnl: 0.4, mae_pct: -1, mfe_pct: 2, reason: "open", open: true }, 0);
const trades = raw.map((r, i) => normalizeTrade(r, i));

ok("trades are read from either spelling; gross = net + costs when missing; open trades flagged", () => {
  assert.equal(trades[0].side, "LONG");
  assert.equal(trades[1].side, "SHORT");
  assert.equal(trades[1].entryPx, 12);
  assert.equal(trades[1].bars, 14);
  assert.equal(trades[1].gross, -95);
  close(trades[1].pct, -8.33);
  assert.equal(trades[2].open, true);
  assert.equal(trades[0].open, false);
  assert.equal(trades[2].n, 3);
  assert.equal(engineTrade.n, 7);
  assert.equal(engineTrade.entryPx, 10);
  assert.equal(engineTrade.exitDate, null);
  assert.equal(engineTrade.open, true);
  assert.equal(engineTrade.net, 4);
});

ok("trade filters and sort (missing values last, ties by number)", () => {
  assert.deepEqual(filterTrades(trades, "LONG").map((x) => x.n), [1, 3]);
  assert.deepEqual(filterTrades(trades, "SHORT").map((x) => x.n), [2]);
  assert.deepEqual(filterTrades(trades, "WIN").map((x) => x.n), [1, 3]);
  assert.deepEqual(filterTrades(trades, "LOSS").map((x) => x.n), [2]);
  assert.deepEqual(filterTrades(trades, "ALL").length, 3);
  assert.deepEqual(sortTrades(trades, "net", -1).map((x) => x.n), [1, 3, 2]);
  assert.deepEqual(sortTrades(trades, "net", 1).map((x) => x.n), [2, 3, 1]);
  assert.deepEqual(sortTrades(trades, "exitPx", -1).map((x) => x.n), [2, 1, 3]);
  assert.deepEqual(sortTrades(trades, "entryDate", -1).map((x) => x.n), [3, 2, 1]);
});

ok("client-side trade statistics per side", () => {
  const st = tradeStats(trades);
  assert.equal(st.total.trades, 3);
  assert.equal(st.total.wins, 2);
  assert.equal(st.total.losses, 1);
  assert.equal(st.total.pnl, 150);
  assert.equal(st.total.profit_factor, 2.5);
  assert.equal(st.total.max_win, 200);
  assert.equal(st.total.max_loss, -100);
  assert.equal(st.total.num_bars, 40);
  close(st.total.avg_duration, 40 / 3);
  close(st.total.pct_winning, 200 / 3);
  assert.equal(st.long.trades, 2);
  assert.equal(st.short.pnl, -100);
  assert.equal(st.short.profit_factor, 0);
  assert.equal(tradeStats([]).total.avg_pnl, null);
});

ok("stat cells read side-major, metric-major, aliases, then the fallback", () => {
  const row = (k: string) => STAT_ROWS.find((r) => r.key === k)!;
  const stats = { summary: { long: { trades: 7 }, total: { num_trades: 9 } }, additional: { sharpe: { total: 1.2, long: 0.9 } } };
  assert.equal(statValue(stats, "long", row("trades")), 7);
  assert.equal(statValue(stats, "total", row("trades")), 9);
  assert.equal(statValue(stats, "total", row("sharpe")), 1.2);
  assert.equal(statValue(stats, "short", row("sharpe")), null);
  assert.equal(statValue(stats, "short", row("trades"), tradeStats(trades)), 1);
  assert.equal(statValue({ summary: { TOTAL: { max_dd_pct: -12 } } }, "total", row("max_dd")), -12);
  // bt_engine: summary and additional are metric-major, with its own key names
  const engineStats = { summary: { trades: { long: 3, short: 1, total: 4 }, pct_pnl: { total: 12.5 } },
    additional: { win_ratio_pct: { total: 75 }, max_dd_pct: { total: 8.2 }, cagr_pct: { long: 4 }, recover_from_max_dd: { total: "2021-03-01" } } };
  assert.equal(statValue(engineStats, "short", row("trades")), 1);
  assert.equal(statValue(engineStats, "total", row("pct_winning")), 75);
  assert.equal(statValue(engineStats, "total", row("max_dd")), 8.2);
  assert.equal(statValue(engineStats, "long", row("cagr")), 4);
  assert.equal(statValue(engineStats, "total", row("recover_from_max_dd")), "2021-03-01");
  assert.equal(new Set(STAT_ROWS.map((r) => r.key)).size, STAT_ROWS.length);
});

ok("drawdown: series, depth, peak, trough and recovery", () => {
  const d = drawdownOf([100, 110, 99, 88, 105, 111, null, 90]);
  close(d.max, -20);
  assert.equal(d.start, 1);
  assert.equal(d.trough, 3);
  assert.equal(d.recover, 5);
  assert.equal(d.dd[6], null);
  close(d.dd[7]!, (90 / 111 - 1) * 100);
  assert.equal(drawdownOf([1, 2, 3]).max, 0);
  assert.equal(drawdownOf([10, 5]).recover, null);
});

ok("studies: SMA, ROC of MA, rolling vol, RSI", () => {
  assert.deepEqual(smaOf([1, 2, 3, 4], 2), [null, 1.5, 2.5, 3.5]);
  assert.deepEqual(smaOf([1, null, 3, 4], 2), [null, null, null, 3.5]);
  const roc = rocOfMa([1, 2, 3, 4, 5], 2, 1);
  assert.equal(roc[1], null);
  close(roc[2], (2.5 / 1.5 - 1) * 100);
  const flat = rollingVol(Array.from({ length: 70 }, () => 10), 63);
  assert.equal(flat[62], null);
  assert.equal(flat[63], 0);
  const up = rsiOf(Array.from({ length: 20 }, (_, i) => i + 1), 14);
  assert.equal(up[13], null);
  assert.equal(up[14], 100);
  const mixed = rsiOf([10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11], 14);
  assert.ok(mixed[14]! > 40 && mixed[14]! < 60);
});

ok("series align to the bar dates from every worker shape; named series from maps or lists", () => {
  const dates = ["2020-01-01", "2020-01-02", "2020-01-03"];
  assert.deepEqual(alignSeries(dates, { dates: ["2020-01-02", "2020-01-03", "2021-01-01"], values: [1, 2, 3] }), [null, 1, 2]);
  assert.deepEqual(alignSeries(dates, [{ time: "2020-01-01", value: 5 }, { date: "2020-01-03T00:00:00", value: 6 }]), [5, null, 6]);
  assert.deepEqual(alignSeries(dates, [1, null, 3]), [1, null, 3]);
  assert.deepEqual(alignSeries(dates, { pct: [1, 2, 3] }), [1, 2, 3]);
  assert.deepEqual(alignSeries(dates, null), [null, null, null]);
  assert.deepEqual(namedSeries({ BH: [1], "SPY.US": [2] }).map((x) => x.name), ["BH", "SPY.US"]);
  assert.deepEqual(namedSeries([{ ticker: "IBOV.IDX", values: [] }, {}]).map((x) => x.name), ["IBOV.IDX", "#2"]);
  // bt_engine benchmarks / overlays: { id, label, ... }
  assert.deepEqual(namedSeries([{ id: "BH", label: "Buy & Hold", pct: [] }, { id: "sma_cross_0_0", label: "SMAVG (50)", values: [] }]).map((x) => [x.id, x.name]),
    [["BH", "Buy & Hold"], ["sma_cross_0_0", "SMAVG (50)"]]);
  assert.deepEqual(alignSeries(dates, { id: "x", label: "y", values: [7, 8, 9] }), [7, 8, 9]);
  assert.deepEqual(namedSeries(5), []);
});

ok("axes read fractions or percents, nested metrics, absolute drawdowns", () => {
  const dd = axisById("max_dd")!, tr = axisById("total_return")!, sh = axisById("sharpe")!;
  assert.equal(axisValue({ max_dd: -0.25 }, dd), 25);
  assert.equal(axisValue({ metrics: { max_dd_pct: -12 } }, dd), 12);
  assert.equal(axisValue({ stats: { total_return: 0.5 } }, tr), 50);
  assert.equal(axisValue({ total_return_pct: 42 }, tr), 42);
  assert.equal(axisValue({ sharpe: "1.5" }, sh), 1.5);
  assert.equal(axisValue({}, sh), null);
  assert.ok(X_AXES.every((a) => a.better === "low") && Y_AXES.every((a) => a.better === "high"));
});

ok("Pareto frontier: the efficient points along X, dominated and invalid ones out", () => {
  const pts = [{ x: 10, y: 5 }, { x: 5, y: 3 }, { x: 8, y: 6 }, { x: 5, y: 4 }, { x: 12, y: 6 }, { x: 20, y: 9 }, { x: NaN, y: 99 }, { x: 3, y: 1 }];
  assert.deepEqual(paretoFrontier(pts), [7, 3, 2, 5]);
  // maximising X too: only the top-right chain
  assert.deepEqual(paretoFrontier(pts, "high", "high"), [5]);
  assert.deepEqual(paretoFrontier([]), []);
  // every frontier point is undominated
  const f = paretoFrontier(pts);
  for (const i of f) for (const j of pts.keys()) if (i !== j && Number.isFinite(pts[j].x))
    assert.ok(!(pts[j].x <= pts[i].x && pts[j].y >= pts[i].y && (pts[j].x < pts[i].x || pts[j].y > pts[i].y)), `${i} dominated by ${j}`);
});

ok("scales, extents and nice ticks", () => {
  const s = linScale(0, 10, 100, 200);
  assert.equal(s(5), 150);
  assert.equal(linScale(3, 3, 0, 10)(3), 5);
  assert.deepEqual(extent([1, 3, null, undefined, NaN], 0), [1, 3]);
  assert.deepEqual(extent([2], 0), [1.8, 2.2]);
  assert.deepEqual(extent([]), [0, 1]);
  assert.deepEqual(niceTicks(0, 10, 5), [0, 2, 4, 6, 8, 10]);
  assert.deepEqual(niceTicks(-3.3, 7.1, 5), [-2.5, 0, 2.5, 5]);
  assert.deepEqual(niceTicks(0.1, 0.35, 5), [0.1, 0.15, 0.2, 0.25, 0.3, 0.35]);
  assert.deepEqual(niceTicks(5, 5), [5]);
  assert.deepEqual(niceTicks(10, 0, 5), [0, 2, 4, 6, 8, 10]);
});

ok("top points rank by the Y axis", () => {
  const pts = [{ id: "a", sharpe: 1 }, { id: "b", sharpe: 2 }, { id: "c" }, { id: "d", sharpe: 1.5 }];
  assert.deepEqual(topPoints(pts, axisById("sharpe")!, 2).map((x) => x.p.id), ["b", "d"]);
});

ok("Monte Carlo readers: fan bands, histograms (given or from samples), probabilities", () => {
  const fan = mcFan({ bands: { p5: [0, -1, -2], p25: [0, 0, 0], p50: [0, 1, 2], p75: [0, 2, 3], p95: [0, 3, 5] } })!;
  assert.deepEqual(fan.x, [0, 1, 2]);
  assert.deepEqual(fan.p95, [0, 3, 5]);
  assert.equal(mcFan({ fan: { p5: [1], p50: [1], p95: [1] } }), null);
  assert.equal(mcFan({}), null);
  // bt_engine: fan with step_labels and *_pct probabilities
  const engineFan = mcFan({ fan: { step_labels: [0, 5, 10], p5: [0, -2, -4], p25: [0, -1, -1], p50: [0, 1, 2], p75: [0, 2, 4], p95: [0, 4, 8] } })!;
  assert.deepEqual(engineFan.x, [0, 5, 10]);
  assert.equal(mcProb({ prob_loss_pct: 23.5 }, "prob_loss", "p_loss", "prob_loss_pct"), 0.235);
  const viaPct = mcFan({ percentiles: { P5: [1, 2], P50: [2, 3], P95: [3, 4], steps: [10, 20] } })!;
  assert.deepEqual(viaPct.x, [10, 20]);
  assert.deepEqual(viaPct.p25, [1, 2]);
  const h = histogramOf([0, 1, 2, 3, 4, 5, 6, 7, 8, 9], 5);
  assert.deepEqual(h.counts, [2, 2, 2, 2, 2]);
  assert.equal(h.edges.length, 6);
  assert.deepEqual(histogramOf([3, 3]).counts.reduce((a, b) => a + b, 0), 2);
  assert.deepEqual(mcHist({ hist_return: { edges: [0, 1, 2], counts: [3, 4] } }, "hist_return")?.counts, [3, 4]);
  assert.equal(mcHist({ returns: [1, 2, 3] }, "hist_return", "returns")?.counts.reduce((a, b) => a + b, 0), 3);
  assert.equal(mcHist({}, "x"), null);
  assert.equal(mcProb({ prob_loss: 0.12 }, "prob_loss"), 0.12);
  assert.equal(mcProb({ p_beat_bh_pct: 64 }, "prob_beat_bh", "p_beat_bh_pct"), 0.64);
  assert.equal(mcProb({}, "x"), null);
});

ok("bars normalise (sorted, de-duplicated, OHLC filled from the close); signals from markers or trades", () => {
  const bars = normalizeBars([{ date: "2020-01-03", close: 3 }, { time: "2020-01-02", open: 1, high: 2, low: 0.5, close: 1.5 }, { date: "2020-01-03", close: 9 }, { date: "x", close: 1 }]);
  assert.deepEqual(bars.map((b) => b.time), ["2020-01-02", "2020-01-03"]);
  assert.deepEqual(bars[1], { time: "2020-01-03", open: 3, high: 3, low: 3, close: 3 });
  assert.deepEqual(normalizeBars(null), []);
  const sig = signalsOf([{ date: "2020-01-05", kind: "exit", side: -1, price: 2 }, { time: "2020-01-02", type: "entry", side: "long" }], []);
  // bt_engine markers: action ENTRY / EXIT, side LONG / SHORT
  const eng = signalsOf([{ trade_id: 1, date: "2021-01-04", price: 10, side: "SHORT", action: "ENTRY" }, { trade_id: 1, date: "2021-01-08", price: 9, side: "SHORT", action: "EXIT" }], []);
  assert.deepEqual(eng.map((x) => [x.kind, x.side, x.price]), [["entry", "SHORT", 10], ["exit", "SHORT", 9]]);
  assert.deepEqual(sig.map((x) => [x.time, x.kind, x.side]), [["2020-01-02", "entry", "LONG"], ["2020-01-05", "exit", "SHORT"]]);
  const fromTrades = signalsOf(undefined, trades);
  assert.equal(fromTrades.length, 5); // the open trade has no exit
  assert.equal(fromTrades[0].text, "#1");
});

ok("trade window frames a trade with padding, clamped to the bars", () => {
  const dates = Array.from({ length: 100 }, (_, i) => new Date(Date.UTC(2020, 0, 1 + i)).toISOString().slice(0, 10));
  assert.deepEqual(tradeWindow(dates, dates[50], dates[60], 10), { from: 40, to: 70 });
  assert.deepEqual(tradeWindow(dates, dates[2], null, 10), { from: 0, to: 99 });
  assert.equal(tradeWindow([], "2020-01-01", null), null);
});

ok("parseBtTails records explicit side and SAVED strategy tail", () => {
  const s1 = parseBtTails(["SHORT", "PRESET=ma_cross", "SAVED=Strat-42"], "PETR4");
  assert.equal(s1.settings.side, "SHORT");
  assert.equal(s1.explicitSide, "SHORT");
  assert.equal(s1.presetTail, "ma_cross");
  assert.equal(s1.savedTail, "Strat-42");
  const s2 = parseBtTails(["1Y", "PRESET=rsi_reversion"], "VALE3");
  assert.equal(s2.explicitSide, null);
  assert.equal(s2.savedTail, null);
});

console.log(`${n} passed`);
