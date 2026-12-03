import assert from "node:assert/strict";
import { test } from "node:test";
import {
  acceptSuggestions, arcPath, baseTicker, donutAngles, draftPayload, draftProblems, driftClass, exampleSleeves, fmtPP, historyReason, membersText,
  parseMembers, parseMembersChecked, parseNum, rebalanceQuery, targetsSum, tradesCsv, type SleeveDraft, type TradeRow,
} from "../src/functions/aloc-core.ts";

test("numbers typed the Brazilian or the English way", () => {
  assert.equal(parseNum("1.234,56"), 1234.56);
  assert.equal(parseNum("1,234.56"), 1234.56);
  assert.equal(parseNum("R$ 10.000"), 10000);
  assert.equal(parseNum("10.000", "en"), 10);
  assert.equal(parseNum("12,5%"), 12.5);
  assert.equal(parseNum("1.5"), 1.5);
  assert.equal(parseNum("-3"), -3);
  assert.equal(parseNum(""), null);
  assert.equal(parseNum("abc"), null);
  assert.equal(parseNum(42), 42);
  assert.equal(parseNum(NaN), null);
});

test("members text: tickers with optional weights", () => {
  assert.deepEqual(parseMembers("petr4 50, VALE3 12,5; ITUB4:20%"), [
    { ticker: "PETR4", weight_pct: 50 }, { ticker: "VALE3", weight_pct: 12.5 }, { ticker: "ITUB4", weight_pct: 20 }]);
  assert.deepEqual(parseMembers("NVDA.US, BTC-BRL.CRYPTO"), [{ ticker: "NVDA.US", weight_pct: null }, { ticker: "BTC-BRL.CRYPTO", weight_pct: null }]);
  assert.deepEqual(parseMembers("PETR4 50\nPETR4.SA 10"), [{ ticker: "PETR4", weight_pct: 50 }]);   // same ticker once
  const c = parseMembersChecked("PETR4 50, ??? 3, VALE3");
  assert.deepEqual(c.members.map((m) => m.ticker), ["PETR4", "VALE3"]);
  assert.deepEqual(c.bad, ["??? 3"]);
  assert.equal(membersText([{ ticker: "PETR4", weight_pct: 12.5 }, { ticker: "VALE3", weight_pct: null }], true), "PETR4 12,5, VALE3");
  assert.equal(membersText([{ ticker: "PETR4", weight_pct: 12.5 }], true, "en"), "PETR4 12.5");
  assert.equal(membersText([{ ticker: "PETR4", weight_pct: 50 }], false), "PETR4");
  assert.deepEqual(parseMembers(membersText(parseMembers("A1B2 33,33, CDE3 66,67"), true)), parseMembers("A1B2 33,33, CDE3 66,67"));
});

test("base ticker matches ledger spellings", () => {
  assert.equal(baseTicker("nvda.us"), "NVDA");
  assert.equal(baseTicker("PETR4.SA"), "PETR4");
  assert.equal(baseTicker("BTC-BRL.CRYPTO"), "BTC-BRL.CRYPTO");
});

const sl = (name: string, target: number | null, members: SleeveDraft["members"] = [], method: SleeveDraft["method"] = "FIXED"): SleeveDraft =>
  ({ name, asset_class: null, target_pct: target, band_pct: 5, method, members });

test("draft checks mirror the worker", () => {
  assert.deepEqual(draftProblems([sl("A", 60), sl("B", 40)], "pt"), []);
  assert.equal(targetsSum([sl("A", 60), sl("B", 30.5)]), 90.5);
  assert.match(draftProblems([sl("A", 60), sl("B", 30)], "pt")[0], /faltam 10 p\.p\./);
  assert.match(draftProblems([sl("A", 60), sl("B", 50)], "en")[0], /10 p\.p\. too many/);
  const p = draftProblems([
    sl("A", 50, [{ ticker: "PETR4", weight_pct: 70 }, { ticker: "VALE3", weight_pct: 40 }]),
    sl("a", 50, [{ ticker: "PETR4.SA", weight_pct: null }]),
  ], "pt");
  assert.ok(p.some((x) => /repetida/.test(x)));
  assert.ok(p.some((x) => /duas classes/.test(x)));
  assert.ok(p.some((x) => /somam 110%/.test(x)));
  assert.ok(p.some((x) => /informe o peso/.test(x)));
  assert.ok(draftProblems([sl("", 100)], "pt").some((x) => /sem nome/.test(x)));
  assert.ok(draftProblems([sl("A", 100, [{ ticker: "PETR4", weight_pct: null }], "MINVAR")], "en").some((x) => /at least 2/.test(x)));
  assert.deepEqual(draftProblems([], "pt"), []);
  assert.deepEqual(draftProblems(exampleSleeves("pt"), "pt"), []);
  assert.equal(targetsSum(exampleSleeves("en")), 100);
});

test("payload: weights only for FIXED, window only for the optimiser", () => {
  const out = draftPayload([
    { ...sl("A", 50, [{ ticker: "PETR4", weight_pct: 100 }]), id: 7 },
    sl("B", 30, [{ ticker: "VALE3", weight_pct: 50 }, { ticker: "ITUB4", weight_pct: 50 }], "MINVAR"),
    { ...sl("C", 20, [{ ticker: "WEGE3", weight_pct: 1 }], "EW"), band_pct: null },
  ]);
  assert.deepEqual(out[0], { id: 7, name: "A", asset_class: null, target_pct: 50, band_pct: 5, method: "FIXED", opt_window: null, members: [{ ticker: "PETR4", weight_pct: 100 }] });
  assert.deepEqual(out[1].members, [{ ticker: "VALE3" }, { ticker: "ITUB4" }]);
  assert.equal(out[1].opt_window, "3Y");
  assert.equal(out[2].band_pct, 5);
  assert.equal(out[2].id, undefined);
});

test("drift classes and p.p. text", () => {
  assert.deepEqual(driftClass(-6, 5), { cls: "down", flag: true });
  assert.deepEqual(driftClass(4.9, 5), { cls: "up", flag: false });
  assert.deepEqual(driftClass(0, 5), { cls: "", flag: false });
  assert.deepEqual(driftClass(null, 5), { cls: "", flag: false });
  assert.equal(fmtPP(1.256, "pt"), "+1,26 p.p.");
  assert.equal(fmtPP(-3.4, "en"), "−3.40 p.p.");
  assert.equal(fmtPP(0, "en"), "0.00 p.p.");
  assert.equal(fmtPP(null, "pt"), "—");
});

test("donut geometry", () => {
  const a = donutAngles([1, 1, 2]);
  assert.equal(a.length, 3);
  assert.equal(a[0][0], 0);
  assert.ok(Math.abs(a[1][1] - Math.PI) < 1e-12);
  assert.ok(Math.abs(a[2][1] - 2 * Math.PI) < 1e-12);
  assert.deepEqual(donutAngles([0, 0]), [[0, 0], [0, 0]]);
  assert.deepEqual(donutAngles([-5, 5]).map(([x, y]) => y - x), [0, 2 * Math.PI]);
  const half = arcPath(50, 50, 20, 40, 0, Math.PI);
  assert.ok(half.startsWith("M50.00 10.00A40 40 0 0 1 50.00 90.00"));
  assert.match(arcPath(50, 50, 20, 40, 0, 2 * Math.PI), /A40 40 0 1 1/);   // a full ring still draws
});

test("suggestions, query and CSV", () => {
  assert.deepEqual(acceptSuggestions([{ ticker: "ITUB4", suggest: { sleeve_id: 3, name: "Ações" } }, { ticker: "XPML11", suggest: null }]),
    [{ ticker: "ITUB4", sleeve_id: 3 }]);
  assert.equal(rebalanceQuery(1234.567, "contrib", false), "cash=1234.57&mode=contrib");
  assert.equal(rebalanceQuery(0, "full", true), "cash=0&mode=full&frac=1");
  const rows: TradeRow[] = [
    { action: "SELL", sleeve: "Ações", ticker: "PETR4", qty: 37, lot: 1, price: 40, currency: "BRL", price_brl: 40, value: -1480, target_pct: 50, after_pct: 50.4, gain_est: 370, ir_flag: true },
    { action: "CLASS_BUY", sleeve: "Renda fixa", ticker: null, qty: null, lot: null, price: null, currency: "BRL", price_brl: null, value: 4000, target_pct: 40, after_pct: 40, gain_est: null, ir_flag: false },
  ];
  const pt = tradesCsv(rows, "pt", "Aposentadoria 2040!");
  assert.equal(pt.name, "aloc_rebalance_Aposentadoria_2040_");
  assert.equal(pt.header[0], "Ação");
  assert.deepEqual(pt.rows[0], ["Venda", "Ações", "PETR4", 37, 1, 40, "BRL", 40, -1480, 50, 50.4, 370, "sim"]);
  assert.equal(tradesCsv(rows, "en", "x").rows[1][0], "Add to sleeve");
  assert.equal(tradesCsv(rows, "en", "x").rows[1][2], "");
});

test("history reasons in the user's language", () => {
  assert.equal(historyReason("create", "pt"), "criação");
  assert.equal(historyReason("update", "en"), "edited");
  assert.equal(historyReason("recalc MINVAR 3Y", "pt"), "recálculo MINVAR 3Y");
  assert.equal(historyReason(null, "en"), "");
});
