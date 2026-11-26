import assert from "node:assert/strict";
import { test } from "node:test";
import {
  applyFeedback, byRank, clock, diversify, inRange, keep, leadParts, mailto, nseQuery, nseSections, nseTails, parseNse, putSearch, queryTokens, sameSearch,
  sections, setFeedback, tickerMatch, toggleFlag, wireOf, type NewsSearch, type Story,
} from "../src/functions/news-core.ts";

const TZ = "America/Sao_Paulo";
const NOW = new Date("2026-11-26T15:00:00Z");
const s = (key: string, o: Partial<Story> = {}): Story => ({ key, source: "x", publisher: "CNBC", code: "CNBC", group: "press", kind: "imprensa", title: `Story ${key}`,
  topics: [], cats: ["markets"], tickers: [], others: [], outlets: 1, regions: ["NA"], latest: "2026-11-26T12:00:00Z", ...o });

test("Top Stories by rank (AI score first), at most two of one outlet; Featured next; each story in one section", () => {
  const all = [s("a", { rank: { score: 9, parts: {} } }), s("b", { rank: { score: 8, parts: {} } }), s("c", { rank: { score: 7, parts: {} } }),
    s("d", { rank: { score: 6, parts: {} }, publisher: "FT" }), s("e", { rank: { score: 1, parts: {} }, cats: ["deals", "markets"] }), s("f", { group: "sport", cats: ["sports"] })];
  const sec = sections(all, ["deals", "markets", "sports"], { top: 3, featured: 1 });
  assert.deepEqual(sec.top.map((x) => x.key), ["a", "b", "d"]);
  assert.deepEqual(sec.featured.map((x) => x.key), ["c"]);
  assert.deepEqual(sec.by.deals.map((x) => x.key), ["e"]);
  assert.deepEqual(sec.by.markets.map((x) => x.key), []);
  assert.deepEqual(sec.by.sports.map((x) => x.key), ["f"]);
  assert.deepEqual(byRank(all, (x) => (x.key === "e" ? 5 : 0)).map((x) => x.key)[0], "e");
  assert.deepEqual(diversify([{ publisher: "A" }, { publisher: "A" }, { publisher: "B" }], 1).map((x) => x.publisher), ["A", "B", "A"]);
});

test("the First Word column skips what the page shows and opinion", () => {
  const all = [s("a"), s("b", { group: "opinion" }), s("c", { group: "official" }), s("d", { alert: true, group: "trade" })];
  assert.deepEqual(wireOf(all, new Set(["a"]), 5).map((x) => x.key).sort(), ["c", "d"]);
});

test("date windows: today is the calendar day in the display zone", () => {
  assert.ok(inRange("2026-11-26T03:30:00Z", "today", TZ, NOW));       // 00:30 in São Paulo
  assert.ok(!inRange("2026-11-26T02:30:00Z", "today", TZ, NOW));      // 23:30 the day before
  assert.ok(inRange("2026-11-25T16:00:00Z", "24h", TZ, NOW));
  assert.ok(!inRange("2026-11-18T16:00:00Z", "7d", TZ, NOW));
  assert.ok(inRange("", "all", TZ, NOW));
  assert.equal(clock("2026-11-26T14:05:00Z", TZ, NOW), "11:05");
  assert.equal(clock("2026-11-20", TZ, NOW), "20/11");
});

test("filters: terms (either / without), exact tickers, outlets, language", () => {
  const x = s("a", { title: "Petrobras raises dividends", tickers: ["PETR4"], publisher: "Valor", lang: "pt" });
  const f = { terms: [] as string[], hidden: [] as string[], dates: "all" as const };
  assert.ok(keep(x, { ...f, terms: ["petrobras", "dividend|jcp"] }, TZ));
  assert.ok(!keep(x, { ...f, terms: ["-dividends"] }, TZ));
  assert.ok(keep(x, { ...f, ticker: "PETR4" }, TZ));
  assert.ok(!keep(x, { ...f, ticker: "PETR3" }, TZ));
  assert.ok(!keep(x, { ...f, hidden: ["Valor"] }, TZ));
  assert.ok(!keep(x, { ...f, only: ["InfoMoney"] }, TZ));
  assert.ok(!keep(x, { ...f, langs: "en" }, TZ));
  assert.ok(tickerMatch(["AAPL.US"], "AAPL") && tickerMatch(["BTC-USD.CRYPTO"], "BTC") && !tickerMatch(["A.US"], "AAPL"));
});

test("saved searches get unique names and are compared without case", () => {
  const a: NewsSearch = { id: "1", name: "Oil", terms: ["oil"], sources: [], dates: "all", at: "" };
  const list = putSearch(putSearch([], a), { ...a, id: "2" });
  assert.deepEqual(list.map((x) => x.name), ["Oil", "Oil (2)"]);
  assert.equal(putSearch(list, { ...a, name: "Crude" }).length, 2);
  assert.ok(sameSearch(a, { terms: ["OIL"], sources: [], dates: "all" }));
});

test("First Word text: only the feed's own lead, cut sentences stay out of the bullets", () => {
  assert.deepEqual(leadParts(null), { bullets: [], body: "", cut: false });
  const p = leadParts("Oil rose 2%. Brent hit $80. OPEC met on Monday. Analysts expect more…");
  assert.deepEqual(p.bullets, ["Oil rose 2%.", "Brent hit $80.", "OPEC met on Monday."]);
  assert.equal(p.body, "Analysts expect more…");
  assert.equal(leadParts("One sentence only.").bullets.length, 0);
  const flags = toggleFlag([], s("a"), "2026-11-26T15:00:00Z");
  assert.equal(flags.length, 1);
  assert.equal(toggleFlag(flags, s("a"), "x").length, 0);
  assert.ok(mailto({ title: "A & B", publisher: "FT", url: "https://x" }).startsWith("mailto:?subject=A%20%26%20B"));
});

test("NSE query, tails and sections", () => {
  assert.equal(nseQuery({ all: "petrobras dividend", phrase: "fato relevante", exclude: "debentures" }), 'petrobras dividend "fato relevante" -debentures');
  assert.deepEqual(queryTokens('corn "heat wave" -soy'), ["corn", '"heat wave"', "-soy"]);
  const p = parseNse(["CORN", "F:NEWS,BI", "TK:PETR4", "D:2026-11-01", "O:FINANCIAL_TIMES", "ORD:DATA"]);
  assert.equal(p.terms, "CORN");
  assert.deepEqual(p.opts, { sources: ["news", "bi"], ticker: "PETR4", since: "2026-11-01", until: "", outlets: ["FINANCIAL TIMES"], time: true });
  assert.deepEqual(parseNse(nseTails(p.terms, p.opts)).opts, p.opts);
  const ranked = [{ key: "a" }, { key: "b" }, { key: "c" }, { key: "d" }], timed = [{ key: "d" }, { key: "c" }, { key: "e" }];
  const sec = nseSections(ranked, timed, 2, { b: -1, d: 1 });
  assert.deepEqual(sec.top.map((x) => x.key), ["d", "a"]);
  assert.deepEqual(sec.rest.map((x) => x.key), ["c", "e"]);
  assert.deepEqual(applyFeedback(ranked, { a: -1 }).map((x) => x.key), ["b", "c", "d"]);
  const fb = setFeedback({}, "Corn ", "a", 1);
  assert.deepEqual(fb, { corn: { a: 1 } });
  assert.deepEqual(setFeedback(fb, "corn", "a", 0), {});
});
