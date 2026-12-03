// Run: node --experimental-strip-types --no-warnings tests/ecfc-core.test.ts
// ECFC's pure logic: tails, rounding (no "-0.0"), display digits, visible grid lines, the forecast boundary, tooltips,
// recession text, country search / resolve / regions, chart series, export and news helpers.
import assert from "node:assert/strict";

const C = await import("../src/functions/ecfc-core.ts");
type Row = import("../src/functions/ecfc-core.ts").Row;
type Country = import("../src/functions/ecfc-core.ts").Country;

const fmt = (v: number, d: number) => v.toFixed(d);

// ---- tails
assert.deepEqual(C.parseTails([]), { country: null, freq: "A", kind: "all", contributor: "composite" });
assert.deepEqual(C.parseTails(["JPN"]), { country: "JPN", freq: "A", kind: "all", contributor: "composite" });
assert.deepEqual(C.parseTails(["USA", "Q", "PRIVATE", "SPF"]), { country: "USA", freq: "Q", kind: "private", contributor: "spf" });
assert.deepEqual(C.parseTails(["UNITED", "KINGDOM", "OFFICIAL"]), { country: "UNITED KINGDOM", freq: "A", kind: "official", contributor: "composite" });
// EC first is Ecuador; after a country it is the European Commission
assert.equal(C.parseTails(["EC"]).country, "EC");
assert.equal(C.parseTails(["EC"]).contributor, "composite");
assert.equal(C.parseTails(["DEU", "EC"]).contributor, "ec");
// defaults: no tails takes the whole saved view; tails keep freq / kind of the default but not its contributor
const dflt = { country: "USA", freq: "Q" as const, kind: "private" as const, contributor: "spf" };
assert.deepEqual(C.parseTails([], dflt), dflt);
assert.deepEqual(C.parseTails(["JPN"], dflt), { country: "JPN", freq: "Q", kind: "private", contributor: "composite" });
assert.deepEqual(C.parseTails(["JPN", "A", "ALL"], dflt), { country: "JPN", freq: "A", kind: "all", contributor: "composite" });
// round trip
assert.deepEqual(C.toTails({ country: "jpn", freq: "A", kind: "all", contributor: "composite" }), ["JPN"]);
assert.deepEqual(C.toTails({ country: "USA", freq: "Q", kind: "private", contributor: "spf" }), ["USA", "Q", "PRIVATE", "SPF"]);
assert.deepEqual(C.toTails({ country: "JPN", freq: "A", kind: "all", contributor: "composite" }, dflt), ["JPN", "A", "ALL"]);
for (const s of [{ country: "BRA", freq: "Q", kind: "official", contributor: "focus" }, { country: "EMU", freq: "A", kind: "all", contributor: "ecb" }] as const) {
  assert.deepEqual(C.parseTails(C.toTails(s, dflt), dflt), s);
}
assert.equal(C.commandOf({ country: "BRA", freq: "Q", kind: "all", contributor: "composite" }), "ECFC BRA Q");

// ---- rounding and digits
assert.equal(C.roundTo(-0.0083, 1), 0);
assert.ok(!Object.is(C.roundTo(-0.0083, 1), -0));
assert.equal(C.roundTo(-0.2583, 1), -0.3);
assert.equal(C.roundTo(0.25, 1), 0.3);
assert.equal(C.roundTo(-0.25, 1), -0.3);
assert.equal(C.roundTo(null, 1), null);
assert.equal(C.roundTo(Number.NaN, 1), null);
assert.equal(C.cellText({ id: "cpi", digits: 1 }, -0.0083, fmt), "0.0");
assert.equal(C.cellText({ id: "cpi", digits: 1 }, null, fmt), "—");
assert.equal(C.displayDigits({ id: "fx", digits: 4 }, 153.8143), 2);
assert.equal(C.displayDigits({ id: "fx", digits: 4 }, 5.2481), 4);
assert.equal(C.displayDigits({ id: "housing", digits: 3 }, 0.79), 3);
assert.equal(C.cellText({ id: "fx", digits: 4 }, 153.8143, fmt), "153.81");

// ---- grid lines
const cell = (value: number | null, kind: "actual" | "estimate" | "forecast" = "actual", extra = {}) => ({ value, kind, ...extra });
const row = (id: string, parent: string | null, cells = [cell(1)], extra: Partial<Row> = {}): Row =>
  ({ id, label: [id, id], unit: "%", digits: 1, parent, expandable: false, definition: ["média anual", "annual average"], basis: "avg", cells, ...extra });
const sections = [
  { id: "activity", label: ["Atividade", "Economic Activity"] as [string, string], rows: [row("gdp", null, undefined, { expandable: true }), row("gdp_cons", "gdp"), row("gdp_inv", "gdp"), row("ip", null)] },
  { id: "prices", label: ["Preços", "Price Indices"] as [string, string], rows: [row("cpi", null, undefined, { expandable: true }), row("core", "cpi")] },
  { id: "empty", label: ["Vazia", "Empty"] as [string, string], rows: [] },
];
const closed = C.gridLines(sections, new Set());
assert.deepEqual(closed.map((l) => (l.type === "sec" ? `#${l.id}` : l.row.id)), ["#activity", "gdp", "ip", "#prices", "cpi"]);
const opened = C.gridLines(sections, new Set(C.DEFAULT_OPEN));
assert.deepEqual(opened.map((l) => (l.type === "sec" ? `#${l.id}` : l.row.id)), ["#activity", "gdp", "ip", "#prices", "cpi", "core"]);
const both = C.gridLines(sections, new Set(["gdp", "cpi"]));
const kids = both.filter((l) => l.type === "row" && l.depth === 1) as { row: Row; last: boolean }[];
assert.deepEqual(kids.map((k) => [k.row.id, k.last]), [["gdp_cons", false], ["gdp_inv", true], ["core", true]]);
const gdpLine = both.find((l) => l.type === "row" && l.row.id === "gdp") as { open: boolean; kids: number };
assert.equal(gdpLine.open, true);
assert.equal(gdpLine.kids, 2);
assert.equal(C.stepRow(both, "gdp", 1), "gdp_cons");
assert.equal(C.stepRow(both, "core", 1), "core");
assert.equal(C.stepRow(both, null, -1), "core");
assert.equal(C.stepRow(both, "gdp", -1), "gdp");

// ---- boundary
const cols = [{ key: "2024", label: "2024", kind: "actual" }, { key: "2025", label: "2025", kind: "actual" }, { key: "2026", label: "2026", kind: "forecast" }] as const;
assert.equal(C.firstForecast([...cols]), 2);
assert.equal(C.firstForecast([cols[0]]), -1);
assert.equal(C.firstForecast([{ key: "2026Q3", label: "Q3 26", kind: "estimate" }]), 0);
{
  const qc = [{ key: "2026Q2", label: "Q2 26", kind: "actual" }, { key: "2026Q3", label: "Q3 26", kind: "estimate" }, { key: "2026Q4", label: "Q4 26", kind: "forecast" }, { key: "2027Q1", label: "Q1 27", kind: "forecast" }] as C.Column[];
  const mk = (vals: (number | null)[]): C.Section[] => [{ id: "a", label: ["A", "A"], rows: [{ id: "gdp", label: ["PIB", "GDP"], unit: "%", digits: 1, parent: null, expandable: false, definition: ["", ""], basis: null, series: null,
    cells: vals.map((v, i) => ({ value: v, kind: qc[i].kind as C.CellKind })) } as unknown as C.Row] }];
  assert.deepEqual(C.trimEmptyTail({ columns: qc, sections: mk([1, 2, 3, null]) }).columns.map((c) => c.key), ["2026Q2", "2026Q3", "2026Q4"]);
  const same = { columns: qc, sections: mk([1, 2, 3, 4]) };
  assert.equal(C.trimEmptyTail(same), same);
  // every forecast column empty (private composite with no private contributor): keep them, the note explains
  assert.equal(C.trimEmptyTail({ columns: qc, sections: mk([1, null, null, null]) }).columns.length, 4);
  // an empty actual column at the end is never dropped
  assert.equal(C.trimEmptyTail({ columns: [qc[0]], sections: mk([null]) }).columns.length, 1);
}

// ---- tooltips
const contributors = [{ id: "imf", name: "IMF World Economic Outlook", kind: "official", edition: "October 2026" }, { id: "oecd", name: "OECD Economic Outlook 119", kind: "official" },
  { id: "fed", name: "Federal Reserve SEP (median)", kind: "official" }, { id: "spf", name: "Philadelphia Fed SPF (median)", kind: "private" }];
const fc = cell(0.8, "forecast", { n: 2, min: 0.61, max: 0.9238, contributors: { imf: 0.7, oecd: 0.61, spf: 0.9238 }, excluded: { fed: { value: 1.8, why: "basis:q4q4" } }, notes: [["nota", "a note"]] });
const tipEn = C.cellTip(row("gdp", null), { key: "2026", label: "2026", kind: "forecast" }, fc, { contributors, contributor: "composite" }, "en", fmt);
assert.match(tipEn, /^gdp · 2026\nForecast\n/);
assert.match(tipEn, /Composite \(median\): 0\.8 · n = 2 · range 0\.6 – 0\.9/);
assert.match(tipEn, /  IMF: 0\.7/);
assert.match(tipEn, /Out of the composite:\n  Fed \(SEP\): 1\.8 \(another definition: Q4 over Q4\)/);
assert.match(tipEn, /• a note/);
assert.match(tipEn, /Definition: annual average/);
const tipPt = C.cellTip(row("gdp", null), { key: "2026", label: "2026", kind: "forecast" }, fc, { contributors, contributor: "composite" }, "pt", fmt);
assert.match(tipPt, /Composto \(mediana\)/);
assert.match(tipPt, /outra definição: 4º tri sobre 4º tri/);
const actualTip = C.cellTip(row("cpi", null), { key: "2021", label: "2021", kind: "actual" }, cell(-0.2583, "actual", { source: "oecd" }), { contributors, contributor: "composite" }, "en", fmt);
assert.match(actualTip, /Actual\nValue: -0\.3\nSource: OECD/);
const nullTip = C.cellTip(row("ip", null), { key: "2026", label: "2026", kind: "forecast" }, cell(null, "forecast", { why: ["nenhum", "no contributor covers this cell"] }), { contributors, contributor: "composite" }, "en", fmt);
assert.match(nullTip, /No value: no contributor covers this cell/);
const oneTip = C.cellTip(row("gdp", null), { key: "2026", label: "2026", kind: "forecast" }, cell(0.7, "forecast", { contributors: { imf: 0.7 } }), { contributors, contributor: "imf" }, "en", fmt);
assert.match(oneTip, /\nIMF: 0\.7\n/);
assert.equal(C.whyText("technical", "en"), "technical assumption (rate held constant)");
assert.equal(C.whyText("weird", "en"), "weird");
const pop = C.popLines(fc, contributors, "en");
assert.deepEqual(pop.map((p) => [p.id, p.used]), [["imf", true], ["oecd", true], ["spf", true], ["fed", false]]);
assert.equal(pop[3].why, "another definition: Q4 over Q4");

// ---- recession
const rec = C.recessionView({ value: 12.42, kind: "model", horizon: "2027-10", source: "NY Fed yield-curve model", as_of: "2026-10", definition: ["probit", "probit on the spread"],
  alternatives: [{ value: 21.8, source: "Philadelphia Fed SPF (RECESS5, mean)", horizon: "2027Q4" }] }, "en", fmt);
assert.equal(rec.text, "12.4%");
assert.equal(rec.missing, false);
assert.match(rec.tip, /Source: NY Fed yield-curve model\n/); // the kind is not repeated when the name says it
assert.match(C.recessionView({ value: 11.5, kind: "market", source: "Polymarket", horizon: "2026" }, "en", fmt).tip, /Source: Polymarket \(prediction market\)/);
assert.match(rec.tip, /Horizon: 2027-10/);
assert.match(rec.tip, /Also: Philadelphia Fed SPF \(RECESS5, mean\) 21\.8% \(2027Q4\)/);
const none = C.recessionView({ value: null, why: ["sem mercado", "no open market"] }, "en", fmt);
assert.equal(none.text, "—");
assert.equal(none.missing, true);
assert.match(none.tip, /no open market/);
assert.equal(C.recessionView(null, "pt", fmt).text, "—");

// ---- countries
const ctry = (iso3: string, iso2: string | null, pt: string, en: string, cs: string[] = ["imf"], group = false): Country =>
  ({ iso3, iso2, name: [pt, en], contributors: cs, official: cs.length, private: 0, quarterly: false, has_flag: !!iso2, group });
const list = [ctry("EMU", "EU", "Zona do euro", "Euro area", ["imf", "oecd", "ec", "ecb", "ecbspf"], true), ctry("WLD", null, "Mundo", "World", ["imf"], true),
  ctry("JPN", "JP", "Japão", "Japan", ["imf", "oecd", "ec"]), ctry("BRA", "BR", "Brasil", "Brazil", ["imf", "oecd", "focus", "top5"]), ctry("ECU", "EC", "Equador", "Ecuador"),
  ctry("GBR", "GB", "Reino Unido", "United Kingdom", ["imf", "oecd", "ec"]), ctry("USA", "US", "Estados Unidos", "United States", ["imf", "oecd", "ec", "fed", "spf", "liv"]),
  ctry("ARE", "AE", "Emirados Árabes Unidos", "United Arab Emirates"), ctry("ZZZ", null, "Ilha", "Island")];
assert.equal(C.searchCountries(list, "jp")[0].iso3, "JPN");
assert.equal(C.searchCountries(list, "japao")[0].iso3, "JPN");
assert.equal(C.searchCountries(list, "Japão")[0].iso3, "JPN");
assert.equal(C.searchCountries(list, "euro")[0].iso3, "EMU");
assert.equal(C.searchCountries(list, "united")[0].iso3, "USA"); // more contributors first among equal matches
assert.equal(C.searchCountries(list, "kingdom")[0].iso3, "GBR");
assert.equal(C.searchCountries(list, "xyzzy").length, 0);
assert.equal(C.resolveCountry(list, "EC")?.iso3, "ECU");
assert.equal(C.resolveCountry(list, "ea")?.iso3, "EMU");
assert.equal(C.resolveCountry(list, "world")?.iso3, "WLD");
assert.equal(C.resolveCountry(list, "bra")?.iso3, "BRA");
assert.equal(C.resolveCountry(list, "united kingdom")?.iso3, "GBR");
assert.equal(C.resolveCountry(list, "u"), null);
assert.equal(C.regionOf("JPN"), "ASP");
assert.equal(C.regionOf("BRA"), "AME");
assert.equal(C.regionOf("ZZZ"), "OTH");
const tree = C.browseTree(list, "en");
assert.deepEqual(tree.map((g) => g.id), ["AGG", "AME", "EUR", "ASP", "MCA", "OTH"]);
assert.deepEqual(tree[0].countries.map((c) => c.iso3), ["EMU", "WLD"]);
assert.deepEqual(tree[1].countries.map((c) => c.iso3), ["BRA", "ECU", "USA"]);

// ---- chart series
assert.equal(C.periodTime("2024"), "2024-07-01");
assert.equal(C.periodTime("2024Q1"), "2024-02-15");
assert.equal(C.periodTime("2024Q4"), "2024-11-15");
assert.equal(C.periodTime("2024-05-15"), "2024-05-15");
assert.equal(C.periodTime("2026-10"), "2026-10-15");
assert.equal(C.periodTime("junk"), null);
const gcols = [{ key: "2024", label: "2024", kind: "actual" }, { key: "2025", label: "2025", kind: "actual" }, { key: "2026", label: "2026", kind: "forecast" }, { key: "2027", label: "2027", kind: "forecast" }] as const;
const grow = row("gdp", null, [cell(0.1, "actual"), cell(1.1, "actual"), cell(0.7, "forecast", { contributors: { oecd: 0.61, imf: 0.7 } }), cell(0.71, "forecast", { contributors: { imf: 0.7 } })]);
const cs = C.chartSeries(grow, [...gcols], [{ date: "2023", value: 0.7 }, { date: "2024", value: 0.2 }, { date: "2022", value: null }]);
assert.deepEqual(cs.actual, [{ time: "2023-07-01", value: 0.7 }, { time: "2024-07-01", value: 0.1 }, { time: "2025-07-01", value: 1.1 }]); // grid wins over history
assert.deepEqual(cs.composite.map((p) => p.time), ["2025-07-01", "2026-07-01", "2027-07-01"]); // joined to the last actual
assert.deepEqual(cs.contributors.map((c) => [c.id, c.points.length]), [["imf", 2], ["oecd", 1]]);
const hist = [{ id: "spf", name: "SPF", kind: "private", target: "2027", points: [{ date: "2026-05-15", value: 2.0 }, { date: "2026-02-15", value: 1.9 }] },
  { id: "imf", name: "IMF", kind: "official", target: "2026", points: [{ date: "2026-10-01", value: 2.3 }] }, { id: "liv", name: "Liv", kind: "private", target: "2027", points: [] }];
assert.deepEqual(C.targetsOf(hist), ["2026", "2027"]);
const ev = C.evolution(hist, "2027");
assert.deepEqual(ev.map((e) => e.id), ["spf"]);
assert.deepEqual(ev[0].points.map((p) => p.time), ["2026-02-15", "2026-05-15"]);

// ---- export
const ex = C.exportTable({ columns: [...gcols], sections: [{ id: "activity", label: ["Atividade", "Economic Activity"], rows: [grow, row("gdp_cons", "gdp", [cell(null), cell(2)])] }] }, "en");
assert.deepEqual(ex.header, ["Indicator", "2024 (A)", "2025 (A)", "2026 (F)", "2027 (F)"]);
assert.deepEqual(ex.rows[0], ["Economic Activity"]);
assert.deepEqual(ex.rows[1], ["gdp", 0.1, 1.1, 0.7, 0.71]);
assert.deepEqual(ex.rows[2], ["  gdp_cons", null, 2, null, null]);

// ---- news
assert.equal(C.newsQuery("Japan"), "Japan economy forecast");
assert.equal(C.newsQuery("United States", "USA"), "US economy forecast");
assert.equal(C.shortSource("Reuters on MSN"), "Reuters");
const merged = C.mergeNews([[{ key: "a", title: "Japan's economy shrinks", url: "u1", publisher: "X", published_at: "2026-11-15T10:00:00Z" }],
  [{ key: "b", title: "JAPAN’S economy shrinks", url: "u2", publisher: "Y", published_at: "2026-11-15T09:00:00Z" }, { key: "c", title: "BOJ survey", url: "u3", publisher: "Z", published_at: "2026-11-29T21:00:00Z" }]]);
assert.deepEqual(merged.map((h) => h.key), ["c", "a"]);
assert.equal(C.shortDate("2026-04-23", "en"), "04/23");
assert.equal(C.shortDate("2026-04-23", "pt"), "23/04");
assert.equal(C.shortDate("2026-11-29T21:19:25Z", "en", "UTC"), "11/29");
assert.equal(C.shortDate("2026-11-29T21:19:25Z", "pt", "America/Sao_Paulo"), "29/11");
assert.equal(C.shortDate("bad", "en"), "");

console.log("ecfc-core ok");
