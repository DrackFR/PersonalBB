// Run: node --experimental-strip-types --no-warnings tests/wes-core.test.ts
import assert from "node:assert/strict";
const C = await import("../src/functions/wes-core.ts");

// ---- labels and search normalisation
assert.equal(C.pick(["Preços", "Prices"], "en"), "Prices");
assert.equal(C.pick(["Preços", "Prices"], "pt"), "Preços");
assert.equal(C.pick("plain", "pt"), "plain");
assert.equal(C.norm("  Confiança   do CONSUMIDOR "), "confianca do consumidor");

// ---- the concept tree
const leaf = (id: string, en: string, ticker: string, source = "fred") => ({ id, label: [en, en] as [string, string], series: { source, ticker } });
const tree = [
  { id: "key", label: ["Indicadores-chave", "Key Indicators"] as [string, string], count: 2, children: [leaf("key.gdp", "Real GDP", "FRED:GDPC1"), leaf("key.payems", "Nonfarm payrolls", "FRED:PAYEMS")] },
  { id: "labor", label: ["Mercado de trabalho", "Labor Market"] as [string, string], count: 1, children: [leaf("labor.unrate", "Unemployment rate", "FRED:UNRATE")] },
  { id: "surveys", label: ["Pesquisas", "Surveys/Cyclical Indicators"] as [string, string], count: 4, children: [
    { id: "surveys.sentiment", label: ["Sentimento", "Economic Sentiment Indicators"] as [string, string], count: 1, children: [leaf("surveys.sentiment.epu", "Economic policy uncertainty", "FRED:USEPUINDXM")] },
    { id: "surveys.consumer", label: ["Confiança do consumidor", "Consumer Confidence"] as [string, string], count: 2, breakdowns: [{ id: "all", label: ["Todos", "All"] as [string, string] }], children: [
      { id: "surveys.consumer.headline", label: ["Destaques", "Survey of Consumers Headline"] as [string, string], count: 2, children: [leaf("surveys.consumer.headline.ics", "Consumer Sentiment", "UMICH:ICS", "umich"), leaf("surveys.consumer.headline.ice", "Consumer Expectations", "UMICH:ICE", "umich")] },
    ] },
    { id: "surveys.icsc", label: ["ICSC", "ICSC Chain Store Sales"] as [string, string], count: 0, unavailable: ["sem fonte", "no free source"] as [string, string], children: [] },
  ] },
];
const nodes = C.flattenTree(tree);
assert.equal(nodes.length, 13);
assert.deepEqual(nodes.slice(0, 4).map((n) => n.id), ["key", "key.gdp", "key.payems", "labor"]);
const by = new Map(nodes.map((n) => [n.id, n]));
assert.equal(by.get("surveys")!.groupKids, true);                 // has sub-groups: an expand box
assert.equal(by.get("surveys.sentiment")!.groupKids, false);      // series only: a terminal concept
assert.equal(by.get("surveys.consumer")!.breakdowns, true);
assert.deepEqual(by.get("surveys.icsc")!.unavailable, ["sem fonte", "no free source"]);
assert.equal(by.get("surveys.consumer.headline.ics")!.ticker, "UMICH:ICS");
assert.equal(by.get("surveys.consumer.headline.ics")!.depth, 3);
assert.deepEqual(C.pathOf(nodes, "surveys.consumer.headline").map((n) => n.id), ["surveys", "surveys.consumer"]);

// left rows: Key Indicators skipped (a link above the tree); every group with children has a box; open groups show
// their sub-groups and their series (amber leaves); an unavailable concept (no children) has none
let rows = C.navRows(nodes, new Set(), "", new Set(["key"]));
assert.deepEqual(rows.map((r) => r.id), ["labor", "surveys"]);
assert.equal(rows[0].box, "closed");
assert.equal(rows[1].box, "closed");
rows = C.navRows(nodes, new Set(["surveys"]), "", new Set(["key"]));
assert.deepEqual(rows.map((r) => `${r.id}:${r.box}`), ["labor:closed", "surveys:open", "surveys.sentiment:closed", "surveys.consumer:closed", "surveys.icsc:null"]);
rows = C.navRows(nodes, new Set(["surveys", "surveys.consumer", "labor"]), "", new Set(["key"]));
assert.ok(rows.some((r) => r.id === "surveys.consumer.headline"));
assert.deepEqual(rows.filter((r) => r.node.leaf).map((r) => `${r.id}:${r.box}`), ["labor.unrate:null"]);
// the filter: matching groups and series under their (opened) ancestors; accents and case ignored; ticker search
rows = C.navRows(nodes, new Set(), "sentiment");
assert.deepEqual(rows.map((r) => r.id), ["surveys", "surveys.sentiment", "surveys.consumer", "surveys.consumer.headline", "surveys.consumer.headline.ics"]);
assert.equal(rows[0].box, "open");
assert.equal(rows.find((r) => r.id === "surveys.sentiment")!.hit, true);
assert.equal(rows.find((r) => r.id === "surveys")!.hit, false);
assert.deepEqual(C.navRows(nodes, new Set(), "CONFIANÇA").map((r) => r.id), ["surveys", "surveys.consumer"]);
assert.deepEqual(C.navRows(nodes, new Set(), "fred:unrate").map((r) => r.id), ["labor", "labor.unrate"]);
assert.deepEqual(C.navRows(nodes, new Set(), "zzz"), []);

// guide lines: └ on the last sibling, │ through slots of ancestors that have later siblings, none at the top level
const g = C.guides([{ depth: 0 }, { depth: 1 }, { depth: 2 }, { depth: 2 }, { depth: 1 }, { depth: 2 }, { depth: 0 }]);
assert.deepEqual(g.map((x) => x.last), [false, false, false, true, true, true, true]);
assert.deepEqual(g[2].lines, [false, true]);   // its parent (depth 1) has a later sibling
assert.deepEqual(g[5].lines, [false, false]);  // its parent is the last at depth 1
assert.deepEqual(g[0].lines, []);

// keyboard on the tree
const kr = [{ id: "a", depth: 0, box: "closed" as const }, { id: "b", depth: 0, box: "open" as const }, { id: "b1", depth: 1, box: null }];
assert.deepEqual(C.treeKey("ArrowDown", kr, "a"), { focus: "b" });
assert.deepEqual(C.treeKey("ArrowDown", kr, "b1"), { focus: "b1" });
assert.deepEqual(C.treeKey("ArrowUp", kr, "a"), { focus: "a" });
assert.deepEqual(C.treeKey("ArrowRight", kr, "a"), { toggle: "a" });
assert.deepEqual(C.treeKey("ArrowRight", kr, "b"), { focus: "b1" });
assert.deepEqual(C.treeKey("ArrowLeft", kr, "b1"), { focus: "b" });
assert.deepEqual(C.treeKey("ArrowLeft", kr, "b"), { toggle: "b" });
assert.deepEqual(C.treeKey("Enter", kr, "b1"), { open: "b1" });
assert.deepEqual(C.treeKey(" ", kr, "a"), { toggle: "a" });
assert.deepEqual(C.treeKey("End", kr, "a"), { focus: "b1" });
assert.equal(C.treeKey("x", kr, "a"), null);

// ---- the table tree: the reference's Consumer Confidence layout
const S = (id: string, parent: string | null, depth: number): any => ({ id, parent, depth, kind: "section", label: [id, id], values: [null, null] });
const R = (id: string, parent: string | null, depth: number, values: (number | null)[] = [1, 2], extra: any = {}): any => ({ id, parent, depth, kind: "series", label: [id, id], values, ...extra });
const trows = [
  S("head", null, 0), S("head.q", "head", 1), R("ics", "head.q", 2, [52.2, 57.0]), R("icc", "head.q", 2), R("ice", "head.q", 2),
  S("ind", null, 0),
  S("fin", "ind", 1), ...Array.from({ length: 11 }, (_, i) => R(`fin.${i}`, "fin", 2, [1, 2], { magnitude_flag: true })), R("fin.0.better", "fin.0", 3, [19, 20], { component: true }),
  S("sav", "ind", 1), ...Array.from({ length: 5 }, (_, i) => R(`sav.${i}`, "sav", 2)),
  S("eco", "ind", 1), ...Array.from({ length: 6 }, (_, i) => R(`eco.${i}`, "eco", 2)),
  S("memo", null, 0), ...Array.from({ length: 10 }, (_, i) => R(`memo.${i}`, "memo", 1)),
  { ...S("party", null, 0), unavailable: ["sem dado", "no data"] },
];
const open = C.autoOpen(trows, 26);
assert.deepEqual([...open], ["head", "head.q", "ind", "fin"]);   // the rest stays closed, as on the reference
const vis = C.visibleRows(trows, open);
assert.equal(vis.length, 22);
assert.ok(!vis.some((r: any) => r.id === "fin.0.better"));        // answer shares stay folded under their variable
assert.ok(vis.some((r: any) => r.id === "sav") && !vis.some((r: any) => r.id === "sav.0"));
assert.deepEqual([...C.autoOpen(trows, 2)], ["head"]);           // the first section always opens
assert.ok(C.autoOpen(trows, 1000).has("memo"));
assert.ok(!C.autoOpen(trows, 1000).has("fin.0"));                // series with shares never auto-open
// By Age: a series over its bands opens like a section
const bands = [S("h", null, 0), R("ics", "h", 1, [48, 48.1], { has_children: true }), R("ics.a1834", "ics", 2, [40.7, 44], { group: "a1834" }), R("ics.a3554", "ics", 2, [47.8, 46.4], { group: "a3554" })];
assert.deepEqual([...C.autoOpen(bands, 30)], ["h", "ics"]);
assert.deepEqual([...C.countedSections(trows)], ["ind"]);        // "Survey Indicators (n)"
assert.ok(C.expandable(trows).includes("fin.0"));
assert.equal(C.visibleRows(trows, new Set(C.expandable(trows))).length, trows.length);
// a row whose parent is not in the answer counts as a top row
assert.equal(C.visibleRows([R("x", "elsewhere", 1)], new Set()).length, 1);

// ---- periods
assert.deepEqual(C.parsePeriod("2025-03"), { y: 2025, m: 3, q: null });
assert.deepEqual(C.parsePeriod("2025-q2"), { y: 2025, m: null, q: 2 });
assert.deepEqual(C.parsePeriod("2025"), { y: 2025, m: null, q: null });
assert.equal(C.parsePeriod("2025-13"), null);
assert.equal(C.freqOfPeriod("2025-Q4"), "Q");
assert.equal(C.periodOf("M", 2025, 3), "2025-03");
assert.equal(C.periodOf("Q", 2025, 1), "2025-Q1");
assert.equal(C.periodOf("A", 2025, 7), "2025");
assert.deepEqual(C.partsAt("2025-05", "Q"), { y: 2025, s: 2 });
assert.deepEqual(C.partsAt("2025-Q2", "M"), { y: 2025, s: 6 });
assert.deepEqual(C.partsAt("2025-Q2", "M", false), { y: 2025, s: 4 });
assert.deepEqual(C.partsAt("2025", "M"), { y: 2025, s: 12 });
assert.equal(C.periodLabel("2025-04", "en"), "Apr 2025");
assert.equal(C.periodLabel("2025-04", "pt"), "abr 2025");
assert.equal(C.periodLabel("2025-Q1", "en"), "Q1 2025");
assert.equal(C.periodLabel("2025-Q1", "pt"), "1T 2025");
assert.equal(C.subOptions("M", "en").length, 12);
assert.deepEqual(C.subOptions("Q", "en")[0], [1, "Q1"]);
assert.deepEqual(C.subOptions("A", "en"), []);
assert.ok(C.periodIndex("2025-Q1")! === C.periodIndex("2025-03")!);
assert.deepEqual(C.orderRange("2025-04", "2025-03"), ["2025-03", "2025-04"]);
assert.deepEqual(C.orderRange("2024", "2025-Q1"), ["2024", "2025-Q1"]);

// ---- values: locale numbers, capped decimals for big numbers, missing = "—" with its reason, never 0
assert.equal(C.fmtNum(52.2, 1, "en"), "52.2");
assert.equal(C.fmtNum(52.2, 1, "pt"), "52,2");
assert.equal(C.fmtNum(197666.666667, 3, "en"), "197,667");
assert.equal(C.fmtNum(1234.5678, 3, "en"), "1,234.6");
assert.equal(C.fmtNum(-0.0001, 1, "en"), "0.0");
assert.equal(C.fmtNum(null, 1, "en"), "—");
const row = R("pago", null, 0, [71, null], { decimals: 0, flags: [null, null], error: null, note: ["sem base", "no base"] });
assert.deepEqual(C.cell(row, 0, "en"), { text: "71", cls: "", title: null });
assert.deepEqual(C.cell(row, 1, "en"), { text: "—", cls: "na", title: "no base" });
assert.equal(C.cell({ ...row, error: "OECD: query limit" }, 1, "en").title, "OECD: query limit");
assert.equal(C.cell(R("x", null, 0, [3.1], { decimals: 1, flags: ["proj"] }), 0, "en").cls, "proj");
assert.equal(C.cell(R("x", null, 0, [51.5], { decimals: 1, flags: ["prelim"] }), 0, "pt").title?.startsWith("Leitura preliminar"), true);
assert.deepEqual(C.cell(R("x", null, 0, [4.25], { decimals: 2, flags: ["gap"] }), 0, "en"), { text: "4.25", cls: "gap", title: "Average with one sub-period the source never published" });
assert.equal(C.cell(R("x", null, 0, [Number.NaN]), 0, "en").text, "—");
assert.equal(C.magnitudeMark(R("x", null, 0, [1], { magnitude_flag: true })), "*");
assert.equal(C.magnitudeMark(S("s", null, 0)), "");

// ---- transformations of the docked chart
const obs = [["2024-03-01", 74], ["2024-04-01", 71], ["2025-03-01", 57], ["2025-04-01", 52.2]].map(([date, value]) => ({ date: date as string, value: value as number }));
const yoy = C.transform(obs, "yoy", "pct", "M");
assert.equal(yoy[0].value, null);
assert.ok(Math.abs(yoy[2].value! - (57 / 74 - 1) * 100) < 1e-9);
const yoyPp = C.transform(obs, "yoy", "pp", "M");
assert.equal(yoyPp[3].value, 52.2 - 71);                           // balances: a difference, not a % change
assert.equal(C.transform(obs, "mom", "pp", "M")[1].value, -3);    // PAGO 74 → 71 is −3 pp
assert.ok(Math.abs(C.transform(obs, "mom", "pct", "M")[1].value! - (71 / 74 - 1) * 100) < 1e-9);
assert.equal(C.transform(obs, "diff", "pct", "M")[1].value, -3);
assert.equal(C.transform(obs, "ann", "pp", "M")[1].value, null);
assert.ok(Math.abs(C.transform([{ date: "2025-01-01", value: 100 }, { date: "2025-04-01", value: 101 }], "ann", "pct", "Q")[1].value! - (Math.pow(1.01, 4) - 1) * 100) < 1e-9);
assert.equal(C.transform([{ date: "2025-01-01", value: -1 }, { date: "2025-02-01", value: 1 }], "mom", "pct", "M")[1].value, null); // base ≤ 0
assert.deepEqual(C.transform([{ date: "2025-02-01", value: 2 }, { date: "2025-01-01", value: null }, { date: "2025-01-01", value: 1 }], "value", "pct", "M").map((o) => o.value), [1, 2]);

// ---- tails
const country = (t: string) => (["US", "BR", "DE"].includes(t) ? t : t === "USA" ? "US" : null);
let st = C.parseTails(["US", "SURVEYS.CONSUMER", "BD=AGE", "TR=YOY", "F=Q", "FROM=2025-03", "TO=2025-04", "SRC=UMICH"], country);
assert.deepEqual(st, { country: "US", node: "surveys.consumer", src: "umich", tr: "yoy", bd: "age", freq: "Q", from: "2025-03", to: "2025-04", tab: "std", view: null });
assert.deepEqual(C.parseTails(C.buildTails(st), country), st);
st = C.parseTails(["LABOR", "USA", "MOM", "2025-04..2025-01", "QUARTERLY"], country);
assert.equal(st.country, "US");
assert.equal(st.node, "labor");
assert.equal(st.tr, "mom");
assert.equal(st.freq, "Q");
assert.deepEqual([st.from, st.to], ["2025-01", "2025-04"]);
assert.equal(C.parseTails(["BR", "REPORTS"], country).tab, "reports");
assert.deepEqual(C.parseTails(["VIEW=MY-VIEW"], country), { ...C.parseTails([], country), view: "my-view", tab: "custom" });
assert.deepEqual(C.buildTails({ ...C.parseTails([], country), country: "BR", tab: "custom", view: "x" }), ["BR", "VIEW=X"]);
assert.deepEqual(C.buildTails({ ...C.parseTails([], country), country: "US", tr: "value", bd: "all" }), ["US"]);

// ---- custom views
const item = (row: string, node = "labor"): any => ({ node, bd: "all", src: "", row, label: [row, row], ticker: `FRED:${row.toUpperCase()}` });
let view: any = { id: "v", name: "V", country: "US", created: "2026-12-03", items: [item("labor.unrate")] };
view = C.addItems(view, [item("labor.unrate"), item("labor.payems"), item("key.gdp", "key"), item("labor.payems")]);
assert.deepEqual(view.items.map((x: any) => x.row), ["labor.unrate", "labor.payems", "key.gdp"]);
assert.deepEqual(C.groupItems(view.items).map((g) => [g.node, g.rows.length]), [["labor", 2], ["key", 1]]);
assert.equal(C.viewId("My Labor view!", new Set()), "my-labor-view");
assert.equal(C.viewId("My Labor view", new Set(["my-labor-view"])), "my-labor-view-2");
assert.equal(C.viewId("???", new Set()), "view");
// Remove from view acts on the view on screen only: item keys carry no country, so a DE and a FR view of the generic
// tree share keys. With no VIEW= the tab shows the first saved view (DE here) even in a FR panel.
const cpi = item("key.cpi", "key");
const views: any[] = [{ id: "de", name: "DE", country: "DE", created: "2026-12-01", items: [cpi, item("key.gdp", "key")] },
                      { id: "fr", name: "FR", country: "FR", created: "2026-12-02", items: [cpi] }];
assert.equal(C.shownView(views, null)?.id, "de");
assert.equal(C.shownView(views, "fr")?.id, "fr");
assert.equal(C.shownView(views, "gone")?.id, "de");
assert.equal(C.shownView([], null), undefined);
const after = C.removeItems(views, C.shownView(views, null)!.id, new Set([C.itemKey(cpi)]));
assert.deepEqual(after.map((w: any) => w.items.map((x: any) => x.row)), [["key.gdp"], ["key.cpi"]]);
assert.equal(views[0].items.length, 2);                                                  // not mutated
const parts: any[] = [
  { node: "labor", bd: "all", src: "", periods: ["2026-10", "2026-09"], rows: [R("labor.unrate", null, 0, [4.4, 4.3], { unit: ["%", "%"] }), R("labor.payems", null, 0, [159293, 159128], { unit: ["Mil", "Thous."] })] },
  { node: "key", bd: "all", src: "", periods: ["2026-11", "2026-10"], rows: [] },
];
const merged = C.mergeTables(parts, view.items, "en");
assert.deepEqual(merged.periods, ["2026-11", "2026-10", "2026-09"]);
assert.deepEqual(merged.rows[0].values, [null, 4.4, 4.3]);
assert.equal(merged.rows[0].magnitude_flag, false);
assert.equal(merged.rows[1].magnitude_flag, true);                // thousands of persons vs %
assert.equal(merged.rows[2].error, "This row is no longer in its table");
assert.deepEqual(merged.rows[2].values, [null, null, null]);
assert.equal(merged.labels.get("2026-11")![1], "Nov 2026");

// ---- Economic Reports
assert.equal(C.calVal({ value: 3.2, unit: "%" }, "en"), "3.2%");
assert.equal(C.calVal({ value: -137, unit: "$", scale: "B" }, "en"), "-$137.0B");
assert.equal(C.calVal({ value: 52.2 }, "pt"), "52,2");
assert.equal(C.calVal(null, "en"), "");
assert.equal(C.calVal({ value: 1142, scale: "K" }, "en"), "1,142K");
assert.equal(C.calVal({ value: 155 }, "en"), "155.0");
assert.equal(C.calVal({ value: 0.25, unit: "%" }, "pt"), "0,25%");
const now = Date.parse("2026-12-03T12:00:00Z");
const cr = C.calRows([
  { date: "2026-12-05", at: "2026-12-05T13:30:00Z", title: "NFP" },
  { date: "2026-12-01", at: "2026-12-01T15:00:00Z", title: "ISM" },
  { date: "2026-12-04", title: ["IPCA", "IPCA"] },
  { date: "bad", title: "x" },
], now);
assert.deepEqual(cr.map((r) => [r.e.date, r.past, r.next]), [["2026-12-01", true, false], ["2026-12-04", false, true], ["2026-12-05", false, false]]);

console.log("wes-core ok");
