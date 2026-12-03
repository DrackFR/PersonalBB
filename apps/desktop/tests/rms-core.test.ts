import assert from "node:assert/strict";
import { test } from "node:test";
import {
  addChips, applyFacet, askPrompt, bucketRange, chipTickers, emptyState, hasAnything, nextSort, parseChip, parseChips, sortDocs, splitTails, stateFromQuery,
  stateToQuery, toParams, trendHeights, trendTicks, highlight, importable,
} from "../src/functions/rms-core.ts";

test("chips: tickers, Holdings, @lists and stages", () => {
  assert.deepEqual(parseChip("nvda us"), { kind: "ticker", value: "NVDA.US" });
  assert.deepEqual(parseChip("Holdings"), { kind: "holdings", value: "" });
  assert.deepEqual(parseChip("@Tech"), { kind: "list", value: "Tech" });
  assert.deepEqual(parseChip("Stage: wip"), { kind: "stage", value: "WIP" });
  assert.equal(parseChip("not a ticker!"), null);
  assert.equal(parseChips("petr4, PETR4; vale3").length, 2);
});

test("chip tickers resolve lists and dedupe", () => {
  const chips = addChips([{ kind: "ticker", value: "PETR4" }], parseChips("@A, Holdings"));
  const tk = chipTickers(chips, { "list:A": ["VALE3", "PETR4"], "holdings:": ["ITUB4"] });
  assert.deepEqual(tk, ["PETR4", "VALE3", "ITUB4"]);
});

test("state round-trips through the query string", () => {
  let st = emptyState();
  st = { ...st, q: "supply chain or ai", match: "all", synonyms: false, details: true, tab: "notebook", view: "trends", sort: "date", dir: 1, from: "2026-01-01", cols: ["owner"],
    chips: parseChips("NVDA.US, Holdings, Stage: WIP") };
  st = applyFacet(st, "tag", "ai");
  st = applyFacet(st, "owner", "ana");
  const back = stateFromQuery(stateToQuery(st));
  assert.deepEqual(back, st);
  assert.deepEqual(stateFromQuery(""), emptyState());
});

test("facet click toggles filter and ticker chips", () => {
  let st = applyFacet(emptyState(), "team", "Tech");
  assert.deepEqual(st.lists.teams, ["Tech"]);
  st = applyFacet(st, "team", "Tech");
  assert.deepEqual(st.lists.teams, []);
  st = applyFacet(st, "ticker", "AAPL.US");
  assert.equal(st.chips.length, 1);
  assert.equal(applyFacet(st, "ticker", "AAPL.US").chips.length, 0);
  assert.equal(hasAnything(st), true);
});

test("request params omit defaults and carry resolved tickers", () => {
  const st = { ...emptyState(), q: " ai ", match: "all" as const, sort: "date" as const };
  const p = toParams(st, ["A", "B"], { limit: 100, details: 0 });
  assert.equal(p.q, "ai");
  assert.equal(p.tickers, "A,B");
  assert.equal(p.match, "all");
  assert.equal(p.synonyms, "1");
  assert.equal(p.sort, "date");
  assert.equal(p.limit, "100");
  assert.equal("teams" in p, false);
  assert.equal("match" in toParams(st, []), false);
});

test("tails: @ticker and words", () => {
  const r = splitTails(["@NVDA.US", "SUPPLY", "CHAIN"]);
  assert.deepEqual(r.chips, [{ kind: "ticker", value: "NVDA.US" }]);
  assert.equal(r.q, "SUPPLY CHAIN");
  assert.equal(splitTails(["AI"], "AAPL.US").chips[0].value, "AAPL.US");
});

test("trend heights scale to the biggest bucket", () => {
  const b = [{ period: "2026-01", n: 0 }, { period: "2026-02", n: 1 }, { period: "2026-03", n: 100 }];
  assert.deepEqual(trendHeights(b, 50), [0, 1, 50]);
  assert.deepEqual(trendHeights([], 50), []);
  assert.deepEqual(trendTicks(b).map((x) => x.label), ["2026"]);
  assert.deepEqual(bucketRange("2026-02"), { from: "2026-02-01", to: "2026-02-28" });
  assert.deepEqual(bucketRange("2026-Q2"), { from: "2026-04-01", to: "2026-06-30" });
  assert.equal(bucketRange("x"), null);
});

test("sorting keeps pinned on top and ties stable", () => {
  const d = [
    { id: 1, title: "b", doc_type: "note", tickers: ["Z"], doc_date: "2026-01-01", matches: 1 },
    { id: 2, title: "a", doc_type: "note", tickers: ["A"], doc_date: "2026-03-01", matches: 5 },
    { id: 3, title: "c", doc_type: "note", tickers: [], doc_date: "2026-02-01", matches: 5, pinned: true },
  ];
  assert.deepEqual(sortDocs(d, "title", 1).map((x) => x.id), [3, 2, 1]);
  assert.deepEqual(sortDocs(d, "date", -1).map((x) => x.id), [3, 2, 1]);
  assert.deepEqual(sortDocs(d, "matches", -1).map((x) => x.id), [3, 2, 1]);
  assert.deepEqual(sortDocs(d, "relevance", -1).map((x) => x.id), [3, 1, 2]);
  assert.deepEqual(nextSort({ sort: "title", dir: 1 }, "title"), { sort: "title", dir: -1 });
  assert.deepEqual(nextSort({ sort: "title", dir: 1 }, "date"), { sort: "date", dir: -1 });
});

test("highlight ranges, prompt and import filter", () => {
  assert.deepEqual(highlight("hello world", [[6, 11]]), [{ t: "hello ", on: false }, { t: "world", on: true }]);
  assert.match(askPrompt({ ...emptyState(), q: "ai" }, ["NVDA.US"], true), /matching "ai" for NVDA\.US/);
  assert.equal(importable("a.DOCX"), true);
  assert.equal(importable("a.exe"), false);
});
