// REGS without the DOM (src/functions/regs-core.ts): the tails grammar and its round trip, the route query strings,
// subscriptions, labels, dates and deadlines, the calendar weeks, facets and chips, the tracker's heat, the feed status,
// the search query and its highlight ranges.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/regs.test.ts
import assert from "node:assert/strict";
import {
  activeChips, byWeek, calendarPath, cellOf, cleanSubQuery, clearFilters, closesText, collectingText, dayOf, daysLeft, daysShort, daysText, dropChip, dueText,
  effectiveText, emptyTails, facetEntries, fallbackMeta, feedState, fold, fullDay, hasFilters, heatLevel, hitRanges, itemExport, itemsPath, itemStamp, itemWhen, labelOf,
  matches, matrixMax, matrixPath, newsPath, PAGE_SIZE, parseQuery, parseTails, pollText, qstr, rowChip, segments, shortDay, subName, subParts, subQueryOf,
  tailsOfSub, toCommand, toggleFacet, toTails, weekStart, ymdIn, type Tails,
} from "../src/functions/regs-core.ts";
import type { RegItem, RegsMeta } from "../src/functions/regs-types.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const toks = (s: string) => s.toUpperCase().split(/\s+/).filter(Boolean); // as the command line hands them over
const st = (o: Partial<Tails>): Tails => ({ ...emptyTails(), ...o });

const META: RegsMeta = {
  ...fallbackMeta(),
  jurisdictions: { US: { label: ["Estados Unidos", "United States"], region: "AMER" }, BR: { label: ["Brasil", "Brazil"], region: "BR" }, EU: { label: ["União Europeia", "European Union"], region: "EU" } },
  areas: { crypto: ["Cripto", "Crypto"], aml: ["Lavagem de dinheiro", "AML"], capital: ["Capital", "Capital"] },
  regulators: { SEC: { name: "Securities and Exchange Commission", jurisdiction: "US", region: "AMER", feeds: 3 }, CVM: { name: "Comissão de Valores Mobiliários", jurisdiction: "BR", region: "BR", feeds: 4 } },
};
const item = (o: Partial<RegItem> = {}): RegItem => ({
  key: "0123456789abcdef0123", title: "Proposed rule on crypto custody", summary: "The SEC proposes…", url: "https://www.sec.gov/rules/x", doc_url: null,
  regulator: "SEC", publisher: "Securities and Exchange Commission", feed: "fedreg_sec", feed_name: "Federal Register", jurisdiction: "US", region: "AMER",
  type: "proposal", stage: "open", areas: ["crypto"], ref: "S7-2026-40", comment_close: "2026-12-12", effective_on: null, published_at: "2026-12-01T14:05:00Z",
  first_seen: "2026-12-01T14:10:00Z", updated_at: null, significant: true, lang: "en", licence: "PD", text: "show", ...o,
});

// ------------------------------------------------------------------ tails
ok("no tails is the home; a region word is its page; page words", () => {
  assert.equal(parseTails([]).page, "home");
  assert.deepEqual([parseTails(["EU"]).page, parseTails(["EU"]).region], ["region", "EU"]);
  for (const [w, p] of [["NEWS", "news"], ["CAL", "cal"], ["MAP", "map"], ["MY", "my"], ["SRC", "src"]] as const) assert.equal(parseTails([w]).page, p);
  assert.equal(parseTails(["brasil"]).region, "BR");
  assert.equal(parseTails(["HOME", "EU"]).region, null);   // the home has no region
});

ok("SEARCH takes every following word (also region and page words); filters may come anywhere", () => {
  const s = parseTails(toks("SEARCH basel III EU taxonomy T:proposal,FINAL"));
  assert.equal(s.page, "search");
  assert.equal(s.q, "basel iii eu taxonomy");
  assert.equal(s.region, null);
  assert.deepEqual(s.type, ["proposal", "final"]);
  const r = parseTails(toks("EU SEARCH capital"));
  assert.deepEqual([r.page, r.region, r.q], ["search", "EU", "capital"]);
  assert.equal(parseTails(toks("basileia")).page, "search");       // a loose word searches the archive
  assert.equal(parseTails(toks("basileia")).q, "basileia");
  assert.equal(parseTails(toks("CAL basileia")).q, "");             // the calendar has no search words
});

ok("filter values: codes upper, ids lower, lists merge, bad numbers and sorts dropped", () => {
  const s = parseTails(["R:sec,esma", "R:CVM", "J:us", "A:CRYPTO", "S:OPEN", "D:30", "Y:2025", "SORT:RANK", "SUB:AB12", "ID:0123ABCD"]);
  assert.deepEqual(s.reg, ["SEC", "ESMA", "CVM"]);
  assert.deepEqual([s.jur, s.area, s.stage], [["US"], ["crypto"], ["open"]]);
  assert.deepEqual([s.days, s.year, s.sort, s.sub, s.id], [30, 2025, "rank", "ab12", "0123abcd"]);
  const bad = parseTails(["D:abc", "D:-3", "Y:12", "SORT:FOO", "R:,,"]);
  assert.deepEqual([bad.days, bad.year, bad.sort, bad.reg], [null, null, null, []]);
});

ok("round trip: parseTails(toTails(s)) gives s back for every page", () => {
  const cases: Tails[] = [
    st({}), st({ page: "region", region: "EU" }), st({ page: "region", region: "BR", type: ["consultation"], stage: ["open"], days: 30 }),
    st({ page: "search", q: "basel iii eu", reg: ["SEC", "CFTC"], jur: ["US"], area: ["crypto", "aml"], sort: "rank", year: 2025 }),
    st({ page: "search" }), st({ page: "search", region: "UK", sub: "s1a2" }), st({ page: "news", q: "sec fine" }), st({ page: "news" }),
    st({ page: "cal", region: "APAC", area: ["capital"] }), st({ page: "map", days: 365, type: ["final"] }), st({ page: "my" }), st({ page: "src" }),
    st({ page: "home", id: "0123456789abcdef0123" }), st({ page: "region", region: "GLOBAL", id: "ffff" }),
  ];
  for (const s of cases) assert.deepEqual(parseTails(toTails(s)), s, JSON.stringify(s));
  // and the other way round, for what a user types
  for (const line of ["", "EU", "BR CAL", "SEARCH basileia -cripto", "UK T:PROPOSAL SEARCH \"capital requirements\"", "NEWS SEARCH sec", "MAP D:30", "SEARCH SUB:ab ID:cd"]) {
    const once = toTails(parseTails(toks(line)));
    assert.deepEqual(toTails(parseTails(once)), once, line);
  }
});

ok("toTails writes upper case, the region first and SEARCH last; a region page without a region is the home", () => {
  assert.deepEqual(toTails(st({ page: "search", region: "EU", q: "basel", type: ["final"], days: 30 })), ["EU", "T:FINAL", "D:30", "SEARCH", "BASEL"]);
  assert.deepEqual(toTails(st({ page: "region" })), []);
  assert.deepEqual(toTails(st({ page: "home", region: "EU" })), []);
  assert.equal(toCommand(st({ page: "cal", region: "BR" })), "REGS BR CAL");
});

// ------------------------------------------------------------------ routes
ok("query strings: empty values left out, lists comma-joined, the year as from/to", () => {
  assert.equal(qstr({ a: 1, b: "", c: null, d: undefined, e: false, f: true, g: "x y" }), "a=1&f=1&g=x%20y");
  const s = st({ page: "search", region: "EU", q: "basel iii", reg: ["SEC", "ESMA"], type: ["final"], year: 2025, sort: "rank" });
  assert.equal(itemsPath(s, { facets: true }),
    `/api/regs/items?region=EU&reg=SEC%2CESMA&type=final&q=basel%20iii&from=2025-01-01&to=2025-12-31&sort=rank&limit=${PAGE_SIZE}&facets=1`);
  assert.equal(itemsPath(st({ page: "search", sub: "ab" }), { offset: 90, limit: 5, refresh: true }), "/api/regs/items?sub=ab&limit=5&offset=90&refresh=1");
  // The screen's own day: the worker counts stages from it, not from the UTC date.
  assert.equal(itemsPath(st({ page: "search" }), { limit: 5, today: "2026-12-03" }), "/api/regs/items?limit=5&today=2026-12-03");
  assert.equal(newsPath(48, " sec "), `/api/regs/news?hours=48&q=sec&limit=${PAGE_SIZE}`);
  assert.equal(calendarPath(st({ region: "BR", area: ["aml"] }), 14, 120), "/api/regs/calendar?back=14&ahead=120&region=BR&area=aml");
  assert.equal(calendarPath(st({}), 14, 120, "2026-12-03"), "/api/regs/calendar?back=14&ahead=120&today=2026-12-03");
  assert.equal(matrixPath(90, "jurisdiction", null), "/api/regs/matrix?days=90&by=jurisdiction");
  assert.equal(matrixPath(30, "region", "final"), "/api/regs/matrix?days=30&by=region&type=final");
});

// ------------------------------------------------------------------ subscriptions
ok("a list's saved search keeps words, region, jurisdictions, regulators, types and areas", () => {
  const s = st({ page: "search", region: "EU", q: " basel  iii ", reg: ["ESMA"], stage: ["open"], days: 30, area: ["capital"] });
  assert.deepEqual(subQueryOf(s), { q: "basel iii", region: ["EU"], reg: ["ESMA"], area: ["capital"] });
  assert.deepEqual(cleanSubQuery({ q: "", reg: ["sec, cftc", "SEC"], region: ["eu", "XX"], type: ["Final"] }), { region: ["EU"], reg: ["SEC", "CFTC"], type: ["final"] });
  const back = tailsOfSub({ q: "Stablecoin", region: ["UK", "EU"], area: ["crypto"] });
  assert.deepEqual([back.page, back.q, back.region, back.area], ["search", "stablecoin", "UK", ["crypto"]]);
});

ok("subscription names and descriptions read the labels; long names are cut", () => {
  assert.equal(subName({ reg: ["SEC"], area: ["crypto"], q: "custody" }, META, "pt"), "SEC · Cripto · \"custody\"");
  assert.equal(subName({ jur: ["US"], type: ["final"] }, META, "en"), "United States · Final rule");
  assert.equal(subName({}, META, "en"), "All publications");
  const long = subName({ q: "a very long search phrase that goes on and on and on for ever" }, META, "en", 30);
  assert.equal(long.length, 30);
  assert.ok(long.endsWith("…"));
  assert.deepEqual(subParts({ q: "x", region: ["EU"] }, META, "en"), ["\"x\"", "EU & Europe"]);
});

// ------------------------------------------------------------------ labels
ok("labels come from the meta, then built-in fallbacks, then the id", () => {
  assert.equal(labelOf(META, "area", "crypto", "pt"), "Cripto");
  assert.equal(labelOf(META, "jurisdiction", "US", "en"), "United States");
  assert.equal(labelOf(null, "type", "consultation", "en"), "Consultation");
  assert.equal(labelOf(null, "stage", "in_force", "pt"), "Em vigor");
  assert.equal(labelOf(null, "region", "GLOBAL", "en"), "Global (standard setters)");
  assert.equal(labelOf(META, "area", "esg", "en"), "ESG");
  assert.equal(labelOf(META, "area", "competition", "en"), "Competition");
  assert.equal(labelOf(META, "jurisdiction", "ZZ", "en"), "ZZ");
  assert.equal(labelOf(META, "regulator", "SEC", "pt"), "SEC");
});

// ------------------------------------------------------------------ dates and deadlines
ok("days left, short and full days, and the words for them", () => {
  const today = "2026-12-03";
  assert.equal(daysLeft("2026-12-12", today), 9);
  assert.equal(daysLeft("2026-12-03T23:00:00Z", today), 0);
  assert.equal(daysLeft("2026-11-30", today), -3);
  assert.equal(daysLeft(null, today), null);
  assert.equal(daysLeft("soon", today), null);
  assert.equal(daysLeft("2027-01-02", "2026-12-31"), 2);   // across the year
  assert.deepEqual([shortDay("2026-12-12", "pt"), shortDay("2026-12-12", "en"), shortDay("2027-01-05", "en")], ["12/12", "Dec 12", "Jan 5"]);
  assert.deepEqual([fullDay("2026-12-12", "pt"), fullDay("2026-12-12", "en"), fullDay(null, "en")], ["12/12/2026", "Dec 12, 2026", ""]);
  assert.deepEqual([0, 1, -1, 5, -3].map((x) => daysText(x, "pt")), ["hoje", "amanhã", "ontem", "em 5 dias", "há 3 dias"]);
  assert.deepEqual([0, 1, 5, -3].map((x) => daysText(x, "en")), ["today", "tomorrow", "in 5 days", "3 days ago"]);
  assert.deepEqual([0, 1, 12, -2].map((x) => daysShort(x, "pt")), ["hoje", "1 dia", "12 dias", "−2 d"]);
  assert.equal(daysShort(1, "en"), "1 day");
});

ok("deadline and effective texts, the row chip and the Closes / Effective column", () => {
  const today = "2026-12-03";
  assert.equal(closesText("2026-12-12", today, "pt"), "até 12/12");
  assert.equal(closesText("2026-12-12", today, "en"), "closes Dec 12");
  assert.equal(closesText("2026-12-01", today, "en"), "closed Dec 1");
  assert.equal(effectiveText("2027-01-01", today, "pt"), "vigora 01/01");
  assert.equal(effectiveText("2026-01-01", today, "en"), "in force since Jan 1");
  assert.deepEqual(rowChip(item({ comment_close: "2026-12-30" }), today, "pt"), { text: "até 30/12", cls: "open" });
  assert.deepEqual(rowChip(item({ comment_close: "2026-12-08" }), today, "en"), { text: "closes Dec 8", cls: "soon" });
  assert.deepEqual(rowChip(item({ comment_close: "2026-11-01", effective_on: "2027-02-01" }), today, "en"), { text: "effective Feb 1", cls: "effective" });
  assert.equal(rowChip(item({ comment_close: null, effective_on: "2028-01-01" }), today, "en"), null);   // too far to flag
  assert.equal(rowChip(item({ comment_close: null, effective_on: null }), today, "en"), null);
  assert.equal(dueText(item({ comment_close: null, effective_on: "2027-02-01" }), today, "pt"), "vigora 01/02");
  assert.equal(dueText(item({ comment_close: null, effective_on: null }), today, "pt"), "");
  assert.equal(itemWhen({ published_at: null, first_seen: "2026-12-01T00:00:00Z" }), "2026-12-01T00:00:00Z");
  assert.equal(ymdIn(new Date("2026-12-03T02:00:00Z"), "America/Sao_Paulo"), "2026-12-02");
  // The time column, its hover and the reader band: a source's bare day as is; an undated item only the day it was
  // first seen, in the display zone (collected at 01:30Z on Dec 3 = the evening of Dec 2 in Brasília).
  assert.equal(itemStamp({ published_at: "2026-12-02", first_seen: "2026-12-03T01:30:00Z" }, "America/Sao_Paulo"), "2026-12-02");
  assert.equal(itemStamp({ published_at: "2026-12-02T15:00:00Z", first_seen: "x" }, "UTC"), "2026-12-02T15:00:00Z");
  assert.equal(itemStamp({ published_at: null, first_seen: "2026-12-03T01:30:00Z" }, "America/Sao_Paulo"), "2026-12-02");
  assert.equal(itemStamp({ published_at: null, first_seen: "2026-12-03T01:30:00Z" }, "UTC"), "2026-12-03");
  assert.equal(itemStamp({ published_at: null, first_seen: null }, "UTC"), "");
  assert.equal(dayOf("2026-12-02", "Asia/Tokyo"), "2026-12-02");
  assert.equal(dayOf("2026-12-02T20:00:00Z", "Asia/Tokyo"), "2026-12-03");
  assert.equal(dayOf("2026-12-02T20:00:00Z", "Not/AZone"), "2026-12-02");
});

ok("the calendar's weeks: Monday first, in date order, relative names", () => {
  assert.equal(weekStart("2026-12-03"), "2026-11-30");   // a Thursday
  assert.equal(weekStart("2026-11-30"), "2026-11-30");   // a Monday
  assert.equal(weekStart("2026-12-06"), "2026-11-30");   // a Sunday
  const rows = [{ d: "2026-12-20" }, { d: "2026-12-04" }, { d: "2026-12-01" }, { d: "2026-12-09" }, { d: null }, { d: "2026-11-25" }, { d: "2027-01-12" }];
  const weeks = byWeek(rows, (x) => x.d, "2026-12-03");
  assert.deepEqual(weeks.map((w) => w.start), ["2026-11-23", "2026-11-30", "2026-12-07", "2026-12-14", "2027-01-11"]);
  assert.deepEqual(weeks.map((w) => w.label[1]), ["Last week", "This week", "Next week", "Week of Dec 14", "Week of Jan 11"]);
  assert.deepEqual(weeks[1].items.map((x) => x.d), ["2026-12-01", "2026-12-04"]);
  assert.equal(weeks[3].label[0], "Semana de 14/12");
  assert.equal(weeks.reduce((a, w) => a + w.items.length, 0), 6);   // the undated row is left out
});

ok("collecting text", () => {
  assert.equal(collectingText(null, "pt"), "");
  assert.equal(collectingText({ done: 3, total: 40 }, "pt"), "Primeira coleta em andamento: 3 de 40 fontes");
  assert.equal(collectingText({ done: 3, total: 40 }, "en"), "First collection in progress: 3 of 40 feeds");
});

// ------------------------------------------------------------------ facets and chips
ok("facet entries: most frequent first, years newest first, stages in order, active ones kept", () => {
  const f = { regulator: { SEC: 10, CVM: 30, ESMA: 30, FCA: 0 }, year: { "2024": 5, "2026": 9, "2025": 1 }, stage: { in_force: 4, open: 2, closed: 9 }, area: { crypto: 3 } };
  const s = st({ page: "search", reg: ["FINRA"], area: ["crypto"] });
  const regs = facetEntries(f, "regulator", s, META, "en", 2);
  assert.deepEqual(regs.map((e) => [e.id, e.n, e.on]), [["CVM", 30, false], ["ESMA", 30, false], ["FINRA", 0, true]]);
  assert.equal(facetEntries(f, "regulator", s, META, "en")[2].title, "Securities and Exchange Commission");
  assert.deepEqual(facetEntries(f, "year", s, META, "en").map((e) => e.id), ["2026", "2025", "2024"]);
  assert.deepEqual(facetEntries(f, "stage", s, META, "en").map((e) => e.id), ["open", "closed", "in_force"]);
  assert.deepEqual(facetEntries(f, "area", s, META, "pt").map((e) => [e.label, e.on]), [["Cripto", true]]);
  assert.deepEqual(facetEntries(undefined, "type", st({}), META, "en"), []);
});

ok("toggling a facet: lists toggle, region and year are one value, leaving a region page goes to the archive", () => {
  const s = st({ page: "search", reg: ["SEC"], id: "ab" });
  assert.deepEqual(toggleFacet(s, "regulator", "SEC").reg, []);
  assert.deepEqual(toggleFacet(s, "regulator", "CFTC").reg, ["SEC", "CFTC"]);
  assert.equal(toggleFacet(s, "regulator", "CFTC").id, null);
  assert.deepEqual(s.reg, ["SEC"]);                               // the state itself is not changed
  assert.equal(toggleFacet(s, "year", "2025").year, 2025);
  assert.equal(toggleFacet(st({ year: 2025 }), "year", "2025").year, null);
  assert.equal(toggleFacet(s, "region", "EU").region, "EU");
  const left = toggleFacet(st({ page: "region", region: "EU", type: ["final"] }), "region", "EU");
  assert.deepEqual([left.page, left.region, left.type], ["search", null, ["final"]]);
});

ok("filter chips: listed in order, dropped one by one, cleared together", () => {
  const s = st({ page: "search", q: "basel", region: "EU", jur: ["US"], reg: ["SEC"], type: ["final"], area: ["crypto"], stage: ["open"], year: 2025, days: 30, sub: "x1", sort: "rank" });
  const chips = activeChips(s, META, "en");
  assert.deepEqual(chips.map((c) => c.key), ["q", "region", "jurisdiction", "regulator", "type", "area", "stage", "year", "days", "sub"]);
  assert.deepEqual(chips.map((c) => c.label).slice(0, 3), ["\"basel\"", "EU & Europe", "United States"]);
  assert.equal(dropChip(s, { key: "q", id: "basel" }).q, "");
  assert.equal(dropChip(s, { key: "days", id: "30" }).days, null);
  assert.equal(dropChip(s, { key: "sub", id: "x1" }).sub, null);
  assert.deepEqual(dropChip(s, { key: "area", id: "crypto" }).area, []);
  assert.equal(dropChip(s, { key: "region", id: "EU" }).region, null);
  const clear = clearFilters(s);
  assert.equal(hasFilters(clear), false);
  assert.deepEqual([clear.page, clear.sort], ["search", "rank"]);
  assert.deepEqual(clearFilters(st({ page: "region", region: "UK", reg: ["FCA"] })), st({ page: "region", region: "UK" }));
  assert.equal(activeChips(st({ page: "region", region: "UK" }), META, "en").length, 0);   // the page's own region is no chip
});

// ------------------------------------------------------------------ tracker
ok("heat levels on a square-root scale, cells and the largest one", () => {
  assert.deepEqual([0, 1, 4, 25, 50, 100].map((x) => heatLevel(x, 100)), [0, 1, 1, 3, 4, 5]);
  assert.equal(heatLevel(3, 0), 0);
  assert.equal(heatLevel(-1, 10), 0);
  assert.equal(heatLevel(1, 10_000), 1);   // any count shows
  const m = { cells: { "US|crypto": 12, "BR|aml": 40, "EU|capital": 3 } };
  assert.equal(matrixMax(m), 40);
  assert.equal(matrixMax({ cells: {} }), 0);
  assert.equal(cellOf(m, "US", "crypto"), 12);
  assert.equal(cellOf(m, "US", "aml"), 0);
});

// ------------------------------------------------------------------ feeds
ok("feed status and polling interval", () => {
  const f = { enabled: true, last_ok: "2026-12-03T10:00:00Z", last_error: null, fails: 0 };
  assert.equal(feedState(f), "ok");
  assert.equal(feedState({ ...f, enabled: false, last_error: "boom", fails: 3 }), "off");
  assert.equal(feedState({ ...f, last_error: "HTTP 503", fails: 2 }), "error");
  assert.equal(feedState({ ...f, last_error: "old", fails: 0 }), "ok");
  assert.equal(feedState({ ...f, last_ok: null }), "pending");
  assert.deepEqual([45, 60, 180, 90, 0].map(pollText), ["45 min", "1 h", "3 h", "1 h 30", ""]);
});

// ------------------------------------------------------------------ search words
ok("the query grammar: words, \"phrases\", -exclusions, folded", () => {
  assert.deepEqual(parseQuery("Basiléia \"capital requirements\" -cripto -\"stable coin\" basileia"),
    { all: ["basileia"], phrases: ["capital requirements"], none: ["cripto", "stable coin"] });
  assert.deepEqual(parseQuery("  "), { all: [], phrases: [], none: [] });
  assert.deepEqual(parseQuery("\"unclosed phrase"), { all: [], phrases: ["unclosed phrase"], none: [] });
  assert.deepEqual(parseQuery("- x"), { all: ["x"], phrases: [], none: [] });
  const p = parseQuery("resolução \"consulta pública\" -cripto");
  assert.equal(matches("Edital de Consulta Pública: Resolucao CVM 230", p), true);
  assert.equal(matches("Consulta pública sobre criptoativos: resolução", p), false);
  assert.equal(fold("Ação É"), "acao e");
});

ok("highlight ranges: accents and case ignored, overlaps merged, offsets of the original text", () => {
  const text = "Resolução CVM nº 230: consulta pública sobre Resolução";
  const r = hitRanges(text, "resolucao \"consulta publica\"");
  assert.deepEqual(r.map(([s, e]) => text.slice(s, e)), ["Resolução", "consulta pública", "Resolução"]);
  assert.deepEqual(hitRanges("capital capitalization", "capital capitalization").map(([s, e]) => [s, e]), [[0, 7], [8, 22]]);
  assert.deepEqual(hitRanges("abcabc", "abca cabc"), [[0, 6]]);          // overlapping needles merge
  assert.deepEqual(hitRanges("a b c", "a"), []);                       // one-letter words are not marked
  assert.deepEqual(hitRanges("", "x y"), []);
  assert.deepEqual(hitRanges("Text", ""), []);
  const segs = segments(text, r);
  assert.equal(segs.map((x) => x.text).join(""), text);
  assert.deepEqual(segs.filter((x) => x.hit).map((x) => x.text), ["Resolução", "consulta pública", "Resolução"]);
  assert.deepEqual(segments("abc", []), [{ text: "abc", hit: false }]);
  // a character that folds to nothing (a lone combining mark) keeps the offsets right
  const odd = "étude étude";
  assert.deepEqual(hitRanges(odd, "etude").map(([s, e]) => odd.slice(s, e)), ["étude", "étude"]);
});

// ------------------------------------------------------------------ export
ok("export rows carry the labels in the language", () => {
  const x = itemExport([item()], META, "pt");
  assert.equal(x.header.length, x.rows[0].length);
  assert.deepEqual(x.rows[0].slice(0, 6), ["2026-12-01T14:05:00Z", "SEC", "US", "Proposta", "Aberta a comentários", "Proposed rule on crypto custody"]);
  assert.equal(x.rows[0][9], "Cripto");
});

console.log(`${n} passed`);
