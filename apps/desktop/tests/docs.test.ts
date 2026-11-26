// DS and DOCV logic without the DOM (functions/ds-core.ts, docv-core.ts): the search request, typed securities, headings,
// trend axis, saved searches and alerts, search inside a document, marked pieces, reading estimate, outline, exports.
import assert from "node:assert/strict";
import {
  alertWords, applyCheck, emptyState, hasFilters, headingOf, markRead, requestOf, segments, splitTails, titleCase, trendBars, trendTicks, unmark, windowOf,
  type DsItem, type SavedSearch, type TrendMonth,
} from "../src/functions/ds-core.ts";
import {
  addHighlight, annotationRows, annotationsText, ANN_HEADER, clock, findMatches, fold, inDocQuery, outline, pieces, speechChunks, speechSeconds, speechText, textHas,
  type Block,
} from "../src/functions/docv-core.ts";
import type { Annotation, StoredDoc } from "../src/functions/docstore.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

ok("the search request carries only what is set, with its window", () => {
  const s = emptyState();
  assert.deepEqual(requestOf(s, "2026-11-25"), { since: "2024-11-24" });
  assert.deepEqual(windowOf({ ...s, range: "all" }, "2026-11-25"), { since: "", until: "" });
  Object.assign(s, { q: ' "generative ai" ', secs: ["NVDA.US", "PETR4"], range: "custom", since: "2026-01-01", until: "2026-02-01", forms: ["10-K", "8-K"], sectors: ["Petróleo e Gás"], sources: ["SEC EDGAR", "CVM"], sort: "date" });
  assert.deepEqual(requestOf(s, "2026-11-25", { page: 2, personal: 0 }), { q: '"generative ai"', sec: "NVDA.US,PETR4", since: "2026-01-01", until: "2026-02-01", forms: "10-K,8-K", sector: "Petróleo e Gás",
    source: "SEC EDGAR|CVM", sort: "date", page: 2 });
  assert.equal(hasFilters(emptyState()), false);
  assert.equal(hasFilters({ ...emptyState(), remark: "answer" }), true);
});

ok("a typed line gives its securities and its words", () => {
  assert.deepEqual(splitTails(["NVDA.US", "GUIDANCE", "2027"]), { secs: ["NVDA.US"], words: ["GUIDANCE", "2027"] });
  assert.deepEqual(splitTails(["PETR4", "VALE3"]), { secs: ["PETR4", "VALE3"], words: [] });
  assert.deepEqual(splitTails(["AI", "REVENUE"]), { secs: [], words: ["AI", "REVENUE"] });
});

ok("marked text", () => {
  assert.deepEqual(segments("a \u0002b\u0003 c"), [{ t: "a ", on: false }, { t: "b", on: true }, { t: " c", on: false }]);
  assert.equal(unmark("a \u0002b\u0003"), "a b");
  assert.deepEqual(segments(""), []);
});

ok("headings as the terminal writes them", () => {
  const i: DsItem = { id: "1", provider: "sec", source: "SEC EDGAR", type: "presentation", form: "8-K", company: "NUTANIX INC", tickers: [], title: "EX-99.1", date: "2026-12-11", lang: "en", url: "u" };
  assert.equal(headingOf(i, "Company Presentation"), "Nutanix Inc: Company Presentation 2026/12/11");
  assert.equal(headingOf({ ...i, type: "filing", form: "N-CSR", title: "ANNUAL SHAREHOLDER REPORT" }, "Other"), "Nutanix Inc: N-CSR – Annual Shareholder Report 2026/12/11");
  assert.equal(headingOf({ ...i, provider: "news", title: "\u0002Lucro\u0003 sobe" }, "News"), "Lucro sobe");
  assert.equal(headingOf({ ...i, provider: "sec", date: null }, "Press Release"), "Nutanix Inc: Press Release");
  assert.equal(titleCase("iPhone maker"), "iPhone maker");
  assert.equal(titleCase("BRF S/A"), "BRF S/A");
});

ok("trend axis and bars", () => {
  const m = (month: string, sec: number | null, cvm = 0): TrendMonth => ({ month, since: `${month}-01`, until: `${month}-28`, sec, cvm, news: null });
  const months = [m("2025-11", 10), m("2025-12", null), m("2026-01", 40, 10), m("2026-02", 0), m("2026-03", 5), m("2026-04", 25)];
  assert.deepEqual(trendTicks(months), [{ i: 2, q: "Q1", year: "2026" }, { i: 5, q: "Q2", year: "" }]);
  const b = trendBars(months, 50);
  assert.deepEqual(b[2], { sec: 40, local: 10, total: 50 });
  assert.equal(b[1].sec, 0);   // no count is not a bar
  assert.equal(b[0].sec, 10);
});

ok("saved searches count what is new, and only after a baseline", () => {
  const s: SavedSearch = { id: "a", name: "x", state: emptyState(), at: "2026-11-01", watch: true, seen: [], fresh: [] };
  const one = applyCheck(s, ["1", "2"], "t1");
  assert.deepEqual([one.fresh, one.seen], [[], ["1", "2"]]);
  const two = applyCheck(one, ["2", "3"], "t2");
  assert.deepEqual(two.fresh, ["3"]);
  assert.deepEqual(applyCheck(two, ["3", "4"], "t3").fresh, ["3", "4"]);
  const read = markRead(two);
  assert.deepEqual([read.fresh, read.seen], [[], ["1", "2", "3"]]);
});

ok("words of an alert", () => {
  assert.equal(alertWords('"generative ai" nvidia OR -risk data'), "generative ai, nvidia data");
  assert.equal(alertWords('-"not this" x'), "");
  assert.equal(alertWords(""), "");
});

const B = (text: string, more: Partial<Block> = {}): Block => ({ id: "b", text, ...more });

ok("search inside the document ignores case and accents and keeps offsets", () => {
  const b = [B("A Projeção de receita."), B("projecao  DE\nRECEITA e mais projeção")];
  assert.deepEqual(findMatches(b, "projecao de receita"), [{ b: 0, s: 2, e: 21 }, { b: 1, s: 0, e: 20 }]);
  assert.equal(findMatches(b, "(").length, 0);
  assert.equal(findMatches(b, "  ").length, 0);
  for (const s of ["ação", "№ ﬁ İ ß", "a😀b"]) assert.equal(fold(s).length, s.length, s);
  assert.ok(textHas("Guidance de EBITDA", "ebitda"));
  assert.ok(textHas("x", ""));
});

ok("the query carried from DS becomes what the document has", () => {
  const b = [B("Generative AI revenue grew"), B("margin")];
  assert.equal(inDocQuery('"generative ai" margin', b), "generative ai");
  assert.equal(inDocQuery("margin guidance", b), "margin");
  assert.equal(inDocQuery("nothing here", b), "nothing here");
});

ok("a paragraph cut at every mark", () => {
  const p = pieces("0123456789", [{ s: 2, e: 6, cls: "hl", id: "a" }, { s: 4, e: 8, cls: "m" }]);
  assert.deepEqual(p.map((x) => [x.t, x.cls.join("+")]), [["01", ""], ["23", "hl"], ["45", "hl+m"], ["67", "m"], ["89", ""]]);
  assert.equal(p.map((x) => x.t).join(""), "0123456789");
  assert.deepEqual(pieces("abc", []), [{ t: "abc", cls: [] }]);
  assert.equal(pieces("abc", [{ s: 1, e: 99, cls: "x" }]).map((x) => x.t).join(""), "abc");
});

ok("reading: estimate, chunks at sentence ends, tables are skipped", () => {
  assert.equal(clock(3454), "57:34");
  assert.equal(clock(3661), "1:01:01");
  const b = [B("x".repeat(145)), B("t", { rows: [["1", "2"]] })];
  assert.equal(speechText(b[1]), "");
  assert.equal(Math.round(speechSeconds(b, 1)), 10);
  assert.equal(Math.round(speechSeconds(b, 2)), 5);
  const text = `${"First sentence that is long enough to matter here. ".repeat(12)}End`;
  const c = speechChunks(text, 200);
  assert.ok(c.every((x) => x.t.length <= 201));
  assert.equal(c.map((x) => x.t).join(""), text);
  assert.deepEqual(c.map((x) => text.slice(x.at, x.at + x.t.length)), c.map((x) => x.t));
  assert.equal(speechChunks("short").length, 1);
});

ok("outline: headings, or the turns of a call", () => {
  const b = [B("Presentation", { h: true }), B("a", { speaker: "Ann", role: "CEO" }), B("b", { speaker: "Ann" }), B("c", { speaker: "Bob" })];
  assert.deepEqual(outline(b, true).map((r) => [r.i, r.label, r.level]), [[0, "Presentation", 0], [1, "Ann", 1], [3, "Bob", 1]]);
  assert.deepEqual(outline(b, false).map((r) => r.i), [0]);
});

ok("annotations: the same passage once, text and sheet", () => {
  const a = (o: Partial<Annotation>): Annotation => ({ id: "1", kind: "hl", sha: "s", block: "b1", start: 0, end: 5, quote: "quote", at: "2026-11-25T10:00:00.000Z", ...o });
  const list = addHighlight([a({}), a({ id: "2", block: "b2" })], a({ id: "3", start: 0, end: 9 }));
  assert.deepEqual(list.map((x) => x.id), ["2", "3"]);
  const doc: StoredDoc = { key: "K", at: "", url: "https://x", title: "Doc", source: "SEC EDGAR", date: "2026-11-12" };
  const text = annotationsText(doc, [a({ kind: "note", text: "check", page: 3 })], true);
  assert.match(text, /^Doc — SEC EDGAR, 2026-11-12\nhttps:\/\/x/);
  assert.match(text, /\[Comment · page 3 · 2026-11-25 10:00 UTC\]\n“quote”\n→ check$/);
  assert.equal(annotationRows(doc, [a({})])[0].length, ANN_HEADER.length);
});

console.log(`${n} tests passed`);
