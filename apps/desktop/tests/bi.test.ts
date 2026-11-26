// BI's pure part: pages and tails, the tree's keyboard, figures and dates, overlays, deals, pins, audio memory, the brief, the status.
// Run: node --experimental-strip-types --import ./tests/resolve-ts.mjs tests/bi.test.ts
import assert from "node:assert/strict";
import {
  argsOf, calcCmd, calcId, change, changeCorr, clock, collecting, dayLabel, dealMatch, digitsOf, feedStatus, figure, hasPin, moveClass, movePin, NODE_PAGES, obsDate, overlay, pageDef, PAGES, parseArgs,
  parseBrief, parseTails, pathOf, remember, seriesCmd, since, togglePin, toCommand, toTails, treeKey, treeRows, VIEW_TAILS, wordTest, type Deal, type Meta, type Pin, type TaxNode,
} from "../src/functions/bi-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

// ------------------------------------------------------------------ pages and tails
ok("a tail is an industry, a page and its arguments, in that order", () => {
  assert.deepEqual(parseTails([]), { query: "", page: "home", view: "", arg: [] });
  assert.deepEqual(parseTails(["energy"]), { query: "ENERGY", page: "home", view: "", arg: [] });
  assert.deepEqual(parseTails(["ENERGY", "DATA", "SGS:1"]), { query: "ENERGY", page: "data", view: "", arg: ["SGS:1"] });
  assert.deepEqual(parseTails(["JPM", "US", "COMP"]), { query: "JPM US", page: "companies", view: "", arg: [] });
  assert.deepEqual(parseTails(["DEEP"]), { query: "", page: "research", view: "deep", arg: [] });
  assert.deepEqual(parseTails(["THEMES", "AI"]), { query: "", page: "themes", view: "", arg: ["AI"] });
  assert.deepEqual(parseTails(["SEARCH", "data", "centers"]), { query: "", page: "search", view: "", arg: ["DATA", "CENTERS"] });
});
ok("every page and collection survives the round trip", () => {
  for (const p of PAGES) {
    const back = parseTails(toTails({ node: "fin", page: p.id }));
    assert.equal(back.query, "FIN");
    assert.equal(back.page, p.id);
  }
  for (const v of Object.values(VIEW_TAILS)) assert.equal(parseTails(toTails({ node: "", page: "research", view: v })).view, v);
  assert.equal(toCommand({}), "BI");
  assert.equal(toCommand({ node: "econ_br", page: "keydata" }), "BI ECON_BR KEYDATA");
  const words = PAGES.flatMap((p) => p.tails).concat(Object.keys(VIEW_TAILS));
  assert.equal(new Set(words).size, words.length);
  for (const p of NODE_PAGES) assert.notEqual(pageDef(p).scope, "home");
});
ok("research arguments go to a command line and back", () => {
  const a = { feed: "bcb_note", days: "180", q: "cobre aço" };
  assert.deepEqual(argsOf(a), ["FEED:BCB_NOTE", "DAYS:180", "COBRE", "AÇO"]);
  assert.deepEqual(parseArgs(argsOf(a)), a);
  assert.deepEqual(parseArgs(["AUTHOR:MARY_ANN_O'NEIL"]), { author: "MARY ANN O'NEIL" });
  assert.deepEqual(parseArgs(argsOf({ author: "José da Silva" })), { author: "JOSÉ DA SILVA" });
  assert.deepEqual(parseArgs(["TICKER:XOM.US", "REGION:NA", "COV:macro"]), { ticker: "XOM.US", region: "NA", coverage: "macro" });
  assert.deepEqual(parseArgs(["RATIO:X"]), { q: "ratio:x" });
  assert.deepEqual(parseArgs([]), {});
});

// ------------------------------------------------------------------ tree
const N = (id: string, parent: string | null, leaf = false): TaxNode => ({ id, pt: id, en: id, parent, leaf, level: 1 });
const TREE = [N("eq", null), N("energy", "eq"), N("ogc", "energy"), N("ref", "ogc", true), N("fin", "eq", true), N("credit", null, true)];
ok("the tree lists the open branches, parents first", () => {
  assert.deepEqual(treeRows(TREE, new Set()).map((r) => r.id), ["eq", "credit"]);
  assert.deepEqual(treeRows(TREE, new Set(["eq", "ogc"])).map((r) => `${r.depth}${r.id}`), ["0eq", "1energy", "1fin", "0credit"]);
  assert.deepEqual(treeRows(TREE, new Set(["eq", "energy", "ogc"])).map((r) => r.id), ["eq", "energy", "ogc", "ref", "fin", "credit"]);
  assert.deepEqual(pathOf(TREE, "ref").map((x) => x.id), ["eq", "energy", "ogc", "ref"]);
  assert.deepEqual(pathOf(TREE, "nope"), []);
});
ok("arrow keys walk the tree, open and close it", () => {
  const rows = treeRows(TREE, new Set(["eq"]));
  assert.deepEqual(treeKey("ArrowDown", rows, "eq"), { focus: "energy" });
  assert.deepEqual(treeKey("ArrowUp", rows, "eq"), { focus: "eq" });
  assert.deepEqual(treeKey("End", rows, "eq"), { focus: "credit" });
  assert.deepEqual(treeKey("ArrowRight", rows, "eq"), { focus: "energy" });
  assert.deepEqual(treeKey("ArrowRight", rows, "energy"), { toggle: "energy" });
  assert.deepEqual(treeKey("ArrowLeft", rows, "eq"), { toggle: "eq" });
  assert.deepEqual(treeKey("ArrowLeft", rows, "energy"), { focus: "eq" });
  assert.deepEqual(treeKey("Enter", rows, "fin"), { open: "fin" });
  assert.deepEqual(treeKey(" ", rows, "energy"), { toggle: "energy" });
  assert.equal(treeKey("x", rows, "eq"), null);
});

// ------------------------------------------------------------------ dates and figures
ok("an observation's date prints as its frequency", () => {
  const now = new Date("2026-11-25T12:00:00Z");
  assert.equal(obsDate("2026-11-24", "D", "pt", now), "24/11");
  assert.equal(obsDate("2026-11-24", "D", "en", now), "11/24");
  assert.equal(obsDate("2025-12-31", "W", "pt", now), "31/12/25");
  assert.equal(obsDate("2026-10-01", "M", "pt", now), "out/26");
  assert.equal(obsDate("2026-10", "M", "en", now), "Oct 26");
  assert.equal(obsDate("2026-07-01", "Q", "pt", now), "3T26");
  assert.equal(obsDate("2025-01-01", "A", "en", now), "2025");
  assert.equal(obsDate(null, "D", "pt", now), "—");
  assert.equal(obsDate("x", "D", "pt", now), "—");
});
ok("figures keep their size, changes their kind", () => {
  assert.equal(figure(1234.567, "pt"), "1.234,6");
  assert.equal(figure(1234.567, "en"), "1,234.6");
  assert.equal(figure(null, "pt"), "—");
  assert.equal(figure(-0.01, "pt", 1), "0,0");
  assert.equal(digitsOf(0.123), 3);
  assert.equal(change(0.4, "pct", "pt"), "+0,40%");
  assert.equal(change(-12.34, "pct", "en"), "−12.3%");
  assert.equal(change(-0.12, "pp", "pt"), "−0,12 p.p.");
  assert.equal(change(0.001, "pct", "en"), "0.00%");
  assert.equal(change(1500, "abs", "en"), "+1,500.0");
  assert.equal(change(null, "pct", "en"), "—");
  assert.equal(moveClass(1, "up"), "up");
  assert.equal(moveClass(1, "down"), "down");
  assert.equal(moveClass(-1, "down"), "up");
  assert.equal(moveClass(1, "none"), "");
  assert.equal(moveClass(0, "up"), "");
});
ok("a day of the events list is named", () => {
  assert.equal(dayLabel("2026-11-25", "2026-11-25", "pt"), "Hoje 25/11");
  assert.equal(dayLabel("2026-11-26", "2026-11-25", "en"), "Tomorrow 11/26");
  assert.match(dayLabel("2026-11-27", "2026-11-25", "pt"), /^sex 27\/11$/);
});

// ------------------------------------------------------------------ series
ok("series commands and formulas", () => {
  assert.equal(seriesCmd("SGS:432"), "SERIES SGS:432");
  assert.equal(seriesCmd("WB:X.BRA", "A"), "SERIES WB:X.BRA MAX");
  assert.match(seriesCmd("CRACK:321"), /^CALC \( 2 \* FRED:DGASNYH/);
  assert.equal(calcId("YF:^GSPC"), "YF:IDX_GSPC");
  assert.equal(calcId("YF:CL=F"), "YF:CL_F");
  assert.equal(calcId("DBN:ECB.BLS.Q.U2"), "DBN:ECB.BLS.Q.U2");
  assert.equal(calcId("YF:BTC-USD"), null);
  assert.equal(calcCmd("FRED:DGS10", "FRED:DGS2"), "CALC FRED:DGS10 - FRED:DGS2");
  assert.equal(calcCmd("YF:BTC-USD", "FRED:DGS2"), null);
  assert.match(calcCmd("CRACK:321", "FRED:DGS2", "/")!, /^CALC \( \( 2 .* \) \/ FRED:DGS2$/);
});
ok("overlays: levels, base 100 and z-scores of the window", () => {
  const p: [string, number][] = [["2024-01-01", 50], ["2025-01-01", 100], ["2026-01-01", 150]];
  assert.deepEqual(overlay(p, "level", "2025-01-01").map((x) => x[1]), [100, 150]);
  assert.deepEqual(overlay(p, "100", "2025-01-01").map((x) => x[1]), [100, 150]);
  assert.deepEqual(overlay(p, "100").map((x) => x[1]), [100, 200, 300]);
  assert.deepEqual(overlay(p, "z").map((x) => Math.round(x[1] * 100) / 100), [-1, 0, 1]);
  assert.deepEqual(overlay([["a", 5], ["b", 5]], "z"), []);          // no dispersion
  assert.deepEqual(overlay([["a", -2], ["b", 3]], "100"), []);       // a negative base means nothing
  assert.deepEqual(overlay([["a", NaN], ["b", 3]], "level"), [["b", 3]]);
  assert.equal(since("1Y", new Date("2026-11-25T00:00:00Z")), "2025-11-25");
  assert.equal(since("MAX"), "");
});
ok("correlation of changes, on common dates or common months", () => {
  const d = (i: number) => `20${20 + Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}-01`;
  const a = Array.from({ length: 30 }, (_, i): [string, number] => [d(i), Math.sin(i) * 3]);
  assert.ok(Math.abs(changeCorr(a, a.map(([x, v]) => [x, -2 * v]))!.r + 1) < 1e-9);
  assert.equal(changeCorr(a, a)!.n, 29);
  assert.equal(Math.round(changeCorr(a, a.map(([x, v]) => [`${x.slice(0, 8)}20`, v]))!.r), 1);
  assert.equal(changeCorr(a.slice(0, 8), a), null);                  // too short to say
});

// ------------------------------------------------------------------ deals
ok("a deal belongs to an industry by its companies, else by the dictionary's words", () => {
  const has = wordTest(["petrol*", "crude oil", "renewable.?energy", "eia"]);
  assert.ok(has("Compra de ativos petrolíferos"));
  assert.ok(has("a Crude Oil pipeline"));
  assert.ok(has("Renewable-Energy Holdings"));
  assert.ok(!has("the eiamont group"));                              // three letters are not evidence
  assert.ok(!has("crude oilseed"));
  assert.ok(!wordTest([])("anything"));
  const peers = { br: ["PETR4", "PRIO3"], us: ["XOM.US"] };
  const D = (x: Partial<Deal>): Deal => ({ id: "1", market: "US", ...x });
  assert.equal(dealMatch(D({ target: { name: "Exxon", ticker: "XOM" } }), peers, has), "company");
  assert.equal(dealMatch(D({ market: "BR", party: { name: "Petrobras", ticker: "PETR3" } }), peers, has), "company"); // another share class
  assert.equal(dealMatch(D({ market: "BR", party: { name: "X", ticker: "XOM" } }), peers, has), null);
  assert.equal(dealMatch(D({ filings: [{ title: "Merger of Gulf Petroleum LP" }] }), peers, has), "words");
  assert.equal(dealMatch(D({ target: null, acquirer: null, filings: [] }), peers, has), null);
});

// ------------------------------------------------------------------ pins
ok("pins toggle and move", () => {
  const a: Pin = { kind: "node", id: "fin" }, b: Pin = { kind: "series", id: "SGS:1" }, c: Pin = { kind: "feed", id: "x" };
  assert.deepEqual(togglePin([a], b), [a, b]);
  assert.deepEqual(togglePin([a, b], { ...a }), [b]);
  assert.ok(!hasPin([a], { kind: "feed", id: "fin" }));
  assert.deepEqual(movePin([a, b, c], 0, 2), [b, c, a]);
  assert.deepEqual(movePin([a, b, c], 2, 0), [c, a, b]);
  assert.deepEqual(movePin([a, b], 0, 5), [a, b]);
});

// ------------------------------------------------------------------ audio
ok("an episode's place is kept until its end", () => {
  assert.equal(clock(3723), "1:02:03");
  assert.equal(clock(65), "1:05");
  assert.equal(clock(null), "—");
  let h = remember({}, "a", 100.7, 600, 1);
  assert.deepEqual(h, { a: { t: 100, d: 600, at: 1 } });
  h = remember(h, "a", 590, 600, 2);                                 // the last 15 s: heard
  assert.deepEqual(h, {});
  assert.deepEqual(remember({}, "a", 2, 600, 1), {});
  let many = {};
  for (let i = 0; i < 10; i++) many = remember(many, `u${i}`, 60, 600, i, 4);
  assert.deepEqual(Object.keys(many).sort(), ["u6", "u7", "u8", "u9"]);
  assert.equal(remember({}, "a", 60, NaN, 1).a.d, 0);
});

// ------------------------------------------------------------------ AI brief, status
ok("the brief's markdown becomes blocks with citations", () => {
  const b = parseBrief("## Petróleo\n\nAlta de **preços** [1, D2].\n- Estoques [3]\n1. Outro\n---\n<b>x</b>");
  assert.deepEqual(b.map((x) => x.kind), ["h", "p", "li", "li", "p"]);
  assert.deepEqual(b[1].runs, [{ text: "Alta de " }, { text: "preços", bold: true }, { text: " " }, { cite: "1" }, { cite: "D2" }, { text: "." }]);
  assert.deepEqual(b[4].runs, [{ text: "<b>x</b>" }]);               // never markup
  assert.deepEqual(parseBrief(""), []);
});
ok("the status line names the real sources and their state", () => {
  const meta = (state: string, failed = 0, stale = false): Meta => ({ as_of: "2026-11-25T10:00:00Z", stale, sources: ["BCB", "IMF", "BCB"].map((publisher, i) => ({ id: String(i), publisher, ok: true, last_ok: null, error: null })),
    feeds: { enabled: 158, total: 158, ok: 158 - failed, failed, pending: 0 }, status: { state, done: 1, total: 2, pt: "coletando 1/2 feeds", en: "collecting 1/2 feeds" } });
  assert.deepEqual(feedStatus(meta("ready"), "pt"), { source: "158 feeds · BCB, IMF", ingested: "2026-11-25T10:00:00Z", badge: "fresh", badgeText: "atual" });
  assert.equal(feedStatus(meta("ready", 3), "en").badgeText, "3 failing");
  assert.equal(feedStatus(meta("ready", 0, true), "en").badge, "stale");
  assert.equal(feedStatus(meta("ready", 158), "en").badge, "error");
  assert.equal(feedStatus(meta("collecting"), "pt").badgeText, "coletando 1/2 feeds");
  assert.equal(feedStatus(meta("off"), "pt").badge, "error");
  assert.equal(feedStatus(null, "en").badge, "stale");
  assert.equal(feedStatus(meta("ready"), "pt", ["A", "B", "C", "D", "E", "F"]).source, "158 feeds · A, B, C, D, E +1");
  assert.ok(collecting(meta("collecting")) && !collecting(meta("ready")) && !collecting(null));
  assert.ok(collecting({ ...meta("ready"), keydata: { have: 1, total: 5, updating: 4, failed: 0 } }));
});

console.log(`${n} tests`);
