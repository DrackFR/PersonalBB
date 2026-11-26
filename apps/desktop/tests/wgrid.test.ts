// W's grid (functions/wgrid.ts) and the amber security box (shell/marks.ts): numbers, bar scale, column moves, sort,
// undo / redo, the two-day graph's symbols, what is marked in bold and the order of the matches. Run: node --run test.
import assert from "node:assert/strict";
import { allDay, barScale, barShare, colWidth, COLUMN_SETS, dropZero, nextWSort, placeKey, quoteTime, sortedBy, Undo, yahooOf } from "../src/functions/wgrid.ts";
import { marks, rankChoices, stillMatches } from "../src/shell/marks.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

ok("the leading zero goes, the number stays", () => {
  assert.equal(dropZero("+0.31%"), "+.31%");
  assert.equal(dropZero("-0,35%"), "-,35%");
  assert.equal(dropZero("0.768"), ".768");
  for (const s of ["10.5", "+0", "-10.10%", "0", "", "1,000.50"]) assert.equal(dropZero(s), s);
});

ok("bars: the largest move fills the half cell, unless it is far beyond the others", () => {
  assert.equal(barScale([], 0.5), 0.5);
  assert.equal(barScale([null, undefined, NaN], 0.5), 0.5);
  assert.equal(barScale([0.1, -0.2], 0.05), 0.2);
  assert.equal(barScale([0.01, 0.02, 0.03, -0.04, 0.05], 0.005), 0.05);
  const s = barScale([0.2, 0.3, -0.4, 0.5, 314], 0.05);
  assert.ok(s < 1 && s >= 0.5, String(s));
  assert.deepEqual(barShare(314, s), { pct: 50, cut: true });
  assert.equal(barShare(-s / 2, s).pct, 25);
  assert.equal(barShare(0.1, 0).pct, 0);
});

ok("columns keep to their width, whatever the panel's", () => {
  assert.equal(colWidth("r1d"), 60);
  assert.ok(colWidth("unknown") < 80);
  assert.ok(colWidth("x", "text") > colWidth("x"));
});

ok("a column moves or comes in where it was dropped", () => {
  assert.deepEqual(placeKey(["a", "b", "c"], "c", 0), ["c", "a", "b"]);
  assert.deepEqual(placeKey(["a", "b", "c"], "a", 2), ["b", "c", "a"]);
  assert.deepEqual(placeKey(["a", "b"], "x", 1), ["a", "x", "b"]);
  assert.deepEqual(placeKey(["a", "b"], "x", 99), ["a", "b", "x"]);
  assert.deepEqual(placeKey(["a"], "a", -3), ["a"]);
});

ok("a header sorts largest first, smallest first, then the list's order", () => {
  const a = nextWSort(null, "last");
  assert.deepEqual(a, { key: "last", dir: -1 });
  const b = nextWSort(a, "last");
  assert.deepEqual(b, { key: "last", dir: 1 });
  assert.equal(nextWSort(b, "last"), null);
  assert.deepEqual(nextWSort(b, "chg"), { key: "chg", dir: -1 });
  const rows = [{ t: "a", x: 2 }, { t: "b", x: null }, { t: "c", x: 5 }, { t: "d", x: 2 }];
  assert.equal(sortedBy(rows, (r) => r.x, -1).map((r) => r.t).join(""), "cadb");
  assert.equal(sortedBy(rows, (r) => r.x, 1).map((r) => r.t).join(""), "adcb");
  assert.equal(rows.map((r) => r.t).join(""), "abcd", "the list is not touched");
  assert.equal(sortedBy([{ t: "VALE3" }, { t: "ABEV3" }], (r) => r.t, 1)[0].t, "ABEV3");
});

ok("undo and redo step through a list's states", () => {
  const u = new Undo();
  u.track("1");
  assert.equal(u.canUndo, false);
  u.track("1");
  u.track("2");
  u.track("3");
  assert.equal(u.undo(), "2");
  u.track("2"); // the list drawn again with the state undo gave back is not a change
  assert.equal(u.canRedo, true);
  assert.equal(u.undo(), "1");
  assert.equal(u.undo(), null);
  assert.equal(u.redo(), "2");
  u.track("9");
  assert.equal(u.canRedo, false, "a new change ends the redo");
  assert.equal(u.undo(), "2");
});

ok("the two-day graph knows each market's symbol", () => {
  assert.equal(yahooOf("PETR4"), "PETR4.SA");
  assert.equal(yahooOf("B3SA3"), "B3SA3.SA", "a digit inside the root");
  assert.equal(yahooOf("NVDA.US"), "NVDA");
  assert.equal(yahooOf("NVDA"), "NVDA", "letters alone are a US ticker");
  assert.equal(yahooOf("IBOV"), "^BVSP");
  assert.equal(yahooOf("BRK.B.US"), "BRK-B");
  assert.equal(yahooOf("BTC-USD.CRYPTO"), "BTC-USD");
  assert.equal(yahooOf("IBOV.IDX"), "^BVSP");
  assert.equal(yahooOf("CDI.IDX"), null);
  assert.equal(yahooOf("USDBRL.FX"), "USDBRL=X");
  assert.equal(yahooOf("WTI.CMD"), "CL=F");
  assert.equal(yahooOf("IDX_N225.YF"), "^N225");
  assert.equal(yahooOf("SAP.DE.YF"), "SAP.DE");
  assert.equal(yahooOf("ANT.PERP"), null);
  assert.ok(allDay("BTC-USD.CRYPTO") && allDay("EURUSD.FX") && !allDay("PETR4"));
});

ok("a quote shows its time today, its day otherwise", () => {
  const now = new Date("2026-11-25T18:00:00Z"), tz = "America/Sao_Paulo";
  assert.equal(quoteTime("2026-11-25T17:05:00Z", "2026-11-25", tz, true, now), "14:05");
  assert.equal(quoteTime("2026-11-24T21:31:30.000Z", "2026-11-24", tz, true, now), "11/24");
  assert.equal(quoteTime("2026-11-24T21:31:30.000Z", "2026-11-24", tz, false, now), "24/11");
  assert.equal(quoteTime(null, "2026-11-24", tz, true, now), "11/24");
  assert.equal(quoteTime("nonsense", "2026-01-02", tz, true, now), "01/02");
  assert.equal(quoteTime(null, null, tz, true, now), "");
});

ok("column sets are short lists without repeats", () => {
  for (const [id, , , keys] of COLUMN_SETS) {
    assert.ok(keys.length <= 14 && new Set(keys).size === keys.length, id);
    assert.ok(keys.includes("last"), id);
  }
});

ok("what is typed is marked at the start of words", () => {
  const on = (s: string, words: string[], inner?: number) => marks(s, words, inner).filter((p) => p.on).map((p) => p.text);
  assert.deepEqual(on("Honeywell International Inc", ["HO"], Infinity), ["Ho"]);
  assert.deepEqual(on("Robinhood Markets Inc", ["HO"], Infinity), []);
  assert.deepEqual(on("Robinhood Markets Inc", ["HOOD"]), ["hood"], "the palette marks longer words anywhere");
  assert.deepEqual(on("Petróleo Brasileiro", ["PETRO"], Infinity), ["Petró"]);
  assert.equal(marks("HON US Equity", ["HO"], Infinity).map((p) => p.text).join(""), "HON US Equity");
});

ok("the exact symbol comes first, then the ones that start with it", () => {
  const list = [{ label: "AAPL34 BZ Equity" }, { label: "AAPL US Equity" }, { label: "ZZZ US Equity" }];
  assert.deepEqual(rankChoices("aapl", list).map((c) => c.label), ["AAPL US Equity", "AAPL34 BZ Equity", "ZZZ US Equity"]);
  assert.equal(rankChoices("zzz us equity", list)[0].label, "ZZZ US Equity");
  assert.ok(stillMatches("hon u", { label: "HON US Equity", name: "Honeywell" }));
  assert.ok(stillMatches("inter", { label: "HON US Equity", name: "Honeywell International" }));
  assert.ok(!stillMatches("hox", { label: "HON US Equity", name: "Honeywell" }));
});

console.log(`${n} tests`);
