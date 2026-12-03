// ECTR core (functions/ectr-core.ts): tails ⇄ state, the worker query of each tab, the N-column Sankey layout (one
// scale, conservation, centred columns, gaps, link order at each node, ribbons), label spreading, the filter behind a
// node, the industry tree, year stepping, ticks, HHI scale, USD scaling and period dates.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/ectr-core.test.ts
import assert from "node:assert/strict";

const C = await import("../src/functions/ectr-core.ts");

// ---- tails ⇄ state
{
  const d = C.parseTails([]);
  assert.equal(d.tab, "VA");
  assert.equal(d.a, "USA");
  assert.equal(d.b, "CHN");
  assert.equal(d.year, null);
  assert.deepEqual(d.cols, ["va", "exp", "ind", "imp"]);
  const s = C.parseTails(["va", "deu", "usa", "2022", "ind:c26", "top:9", "cols:va+vasec+exp+imp"]);
  assert.equal(s.tab, "VA");
  assert.equal(s.a, "DEU");
  assert.equal(s.b, "USA");
  assert.equal(s.year, 2022);
  assert.equal(s.ind, "C26");
  assert.equal(s.top, 9);
  assert.deepEqual(s.cols, ["va", "vasec", "exp", "imp"]);
  // round trip, defaults left out
  assert.deepEqual(C.toTails(s), ["VA", "DEU", "USA", "2022", "IND:C26", "TOP:9", "COLS:VA+VASEC+EXP+IMP"]);
  assert.deepEqual(C.parseTails(C.toTails(s)), s);
  assert.deepEqual(C.toTails(C.parseTails([])), ["VA", "USA", "CHN"]);
  // aliases and options of the other tabs
  const h = C.parseTails(["HISTORY", "BRA", "ALL", "FLOW:M", "FREQ:Q"]);
  assert.equal(h.tab, "HIST");
  assert.equal(h.flow, "M");
  assert.equal(h.freq, "Q");
  assert.equal(C.parseTails(["HHI", "BRA", "CFLOW:X", "BY:PRODUCT", "SRC:IMF"]).by, "product");
  assert.equal(C.parseTails(["CONC", "BRA", "SRC:IMF"]).src, "imf");
  // bad values fall back; top clamped; one column is not enough
  assert.equal(C.parseTails(["TOP:99"]).top, 15);
  assert.equal(C.parseTails(["FLOW:Z"]).flow, "X");
  assert.deepEqual(C.parseTails(["COLS:VA"]).cols, ["va", "exp", "ind", "imp"]);
  // tab switch keeps the year only between the TiVA tabs
  assert.equal(C.switchTab({ ...s }, "SECTORS").year, 2022);
  assert.equal(C.switchTab({ ...s }, "CONC").year, null);
}

// ---- queries
{
  const st = C.parseTails(["VA", "USA", "CHN"]);
  const q = C.queryOf(st);
  assert.equal(q.path, "/api/econ/trade/va");
  assert.equal(C.urlOf(q), "/api/econ/trade/va?importer=USA&va=CHN&exporter=ALL&industry=GOODS&va_sector=ALL&top=5&cols=va%2Cexp%2Cind%2Cimp");
  assert.equal(C.queryOf({ ...st, tab: "SECTORS", top: 15, b: "ALL" }).params.top, "10");
  assert.equal(C.queryOf({ ...st, tab: "SECTORS", b: "ALL" }).params.va, "CHN");
  // the customs tabs need a reporting country
  assert.equal(C.queryOf({ ...st, tab: "LATEST", a: "EU27_2020" }).params.country, "USA");
  assert.equal(C.queryOf({ ...st, tab: "HIST", b: "EU27_2020" }).params.partner, "EU");
  assert.equal(C.queryOf({ ...st, tab: "CONC", year: 2023 }).params.year, "2023");
  const r = C.requestText(q, "http://127.0.0.1:18147");
  assert.ok(r.url.startsWith("http://127.0.0.1:18147/api/econ/trade/va?importer=USA"));
  assert.ok(r.pql.includes(`pq.transport.get("/api/econ/trade/va", {
    "importer": "USA",
    "va": "CHN",`));
  assert.ok(r.pql.includes(`"cols": "va,exp,ind,imp",
})`));
  assert.ok(C.requestText({ path: "/api/econ/trade/meta", params: {} }).pql.includes(`get("/api/econ/trade/meta", {})`));
  assert.ok(!r.pql.includes(`"year"`), "an empty parameter is left out");
}

// ---- Sankey layout
const nodes = [
  { id: "va:CHN", col: "va", code: "CHN", label: "China", value: 100, rank: 1 },
  { id: "exp:CHN", col: "exp", code: "CHN", label: "China", value: 70, rank: 1 },
  { id: "exp:OTHER", col: "exp", code: "OTHER", label: "Other", value: 20, rank: 2, other: true },
  { id: "exp:MEX", col: "exp", code: "MEX", label: "Mexico", value: 10, rank: 3 },
  { id: "ind:ELEC", col: "ind", code: "ELEC", label: "Electrical", value: 60, rank: 1, leaves: ["C26", "C27"] },
  { id: "ind:TEXT", col: "ind", code: "TEXT", label: "Textiles", value: 40, rank: 2, leaves: ["C13T15"] },
  { id: "imp:USA", col: "imp", code: "USA", label: "US", value: 100, rank: 1 },
];
const links = [
  { source: "va:CHN", target: "exp:CHN", value: 70 }, { source: "va:CHN", target: "exp:OTHER", value: 20 },
  { source: "va:CHN", target: "exp:MEX", value: 10 },
  { source: "exp:CHN", target: "ind:ELEC", value: 40 }, { source: "exp:CHN", target: "ind:TEXT", value: 30 },
  { source: "exp:OTHER", target: "ind:ELEC", value: 15 }, { source: "exp:OTHER", target: "ind:TEXT", value: 5 },
  { source: "exp:MEX", target: "ind:ELEC", value: 5 }, { source: "exp:MEX", target: "ind:TEXT", value: 5 },
  { source: "ind:ELEC", target: "imp:USA", value: 60 }, { source: "ind:TEXT", target: "imp:USA", value: 40 },
  { source: "imp:USA", target: "va:CHN", value: 5 }, // backwards: dropped
  { source: "va:CHN", target: "nope", value: 5 },    // unknown node: dropped
];
{
  const L = C.layoutSankey(nodes, links, ["va", "vasec", "exp", "ind", "imp"], { width: 1000, height: 500, gap: 20, nodeW: 20, top: 40, minH: 2 });
  assert.deepEqual(L.cols.map((c) => c.key), ["va", "exp", "ind", "imp"], "columns without nodes are dropped");
  assert.deepEqual(L.cols.map((c) => c.x), [0, 980 / 3, (2 * 980) / 3, 980]);
  // one scale: the fullest column (3 nodes, 2 gaps) fills the height
  const avail = 500 - 40;
  assert.ok(Math.abs(L.k - (avail - 2 * 20) / 100) < 1e-9);
  const col = (k: string) => L.nodes.filter((n) => n.col === k);
  const extent = (k: string) => { const c = col(k); return [c[0].y, c[c.length - 1].y + c[c.length - 1].h]; };
  assert.ok(Math.abs(extent("exp")[0] - 40) < 1e-9 && Math.abs(extent("exp")[1] - 500) < 1e-9);
  // single-node columns are centred on the same middle
  const midOf = (k: string) => (extent(k)[0] + extent(k)[1]) / 2;
  assert.ok(Math.abs(midOf("va") - midOf("exp")) < 1e-9 && Math.abs(midOf("imp") - midOf("va")) < 1e-9);
  // order by rank, gaps between bars
  assert.deepEqual(col("exp").map((n) => n.code), ["CHN", "OTHER", "MEX"]);
  const e = col("exp");
  assert.ok(Math.abs(e[1].y - (e[0].y + e[0].h) - 20) < 1e-9);
  // dropped links; value conserved at every node
  assert.equal(L.links.length, 11);
  for (const n of L.nodes) {
    const out = L.links.filter((l) => l.source === n).reduce((a, l) => a + l.w, 0);
    const inn = L.links.filter((l) => l.target === n).reduce((a, l) => a + l.w, 0);
    if (n.col !== "imp") assert.ok(Math.abs(out - n.h) < 1e-6, `${n.id} out`);
    if (n.col !== "va") assert.ok(Math.abs(inn - n.h) < 1e-6, `${n.id} in`);
  }
  // links leave a node in the order of their targets (top target first) and enter in the order of their sources
  const fromCHN = L.links.filter((l) => l.source.id === "exp:CHN").sort((a, b) => a.y0 - b.y0).map((l) => l.target.id);
  assert.deepEqual(fromCHN, ["ind:ELEC", "ind:TEXT"]);
  const intoELEC = L.links.filter((l) => l.target.id === "ind:ELEC").sort((a, b) => a.y1 - b.y1).map((l) => l.source.id);
  assert.deepEqual(intoELEC, ["exp:CHN", "exp:OTHER", "exp:MEX"]);
  // bands start at the bar's right edge and end at the next bar's left edge; the path is a closed ribbon
  const l0 = L.links[0];
  assert.equal(l0.x0, l0.source.x + l0.source.w);
  assert.equal(l0.x1, l0.target.x);
  assert.match(l0.d, /^M[\d.]+,[\d.]+ C.* Z$/);
  // the last column's labels sit left of its bar
  assert.equal(col("imp")[0].side, "left");
  assert.equal(col("va")[0].side, "right");
}
{
  // a tiny node keeps a visible bar; the column still fits the height
  const tiny = [...nodes.filter((n) => n.col !== "exp"),
    { id: "exp:CHN", col: "exp", code: "CHN", label: "China", value: 99.9, rank: 1 },
    { id: "exp:X", col: "exp", code: "X", label: "X", value: 0.1, rank: 2 }];
  const L = C.layoutSankey(tiny, [], ["va", "exp", "ind", "imp"], { width: 600, height: 300, gap: 10, minH: 4 });
  const x = L.nodes.find((n) => n.id === "exp:X")!;
  assert.equal(x.h, 4);
  const col = L.nodes.filter((n) => n.col === "exp");
  assert.ok(col[col.length - 1].y + col[col.length - 1].h <= 300 + 1e-6);
  // empty input
  const E = C.layoutSankey([], [], ["va"], { width: 100, height: 100 });
  assert.equal(E.nodes.length, 0);
  assert.equal(E.k, 0);
}
// ---- labels, connections
{
  assert.deepEqual(C.spreadLabels([10, 12, 50], 10, 0, 100), [10, 20, 50]);
  assert.deepEqual(C.spreadLabels([95, 96, 97], 10, 0, 100), [80, 90, 100]);
  assert.deepEqual(C.spreadLabels([50, 10], 10, 0, 100), [50, 10], "input order kept");
  const L = C.layoutSankey(nodes, links, ["va", "exp", "ind", "imp"], { width: 1000, height: 500 });
  const s = C.connected("exp:MEX", L.links);
  assert.ok(s.has("va:CHN") && s.has("ind:ELEC") && s.has("ind:TEXT") && s.has("imp:USA"));
  assert.ok(!s.has("exp:CHN"), "a sibling in the same column is not part of the node's flows");
}

// ---- codes behind nodes, industry tree
const inds = [
  { code: "_T", label: "Goods and Services", label_pt: "Bens e serviços", is_leaf: false, parent: null, leaves: ["A01", "C26", "C27", "G"] },
  { code: "A", label: "Agricultural Goods", label_pt: "Bens agropecuários", is_leaf: false, parent: "_T", leaves: ["A01"] },
  { code: "A01", label: "Crops", label_pt: "Lavouras", is_leaf: true, parent: "A", broad: "AGR", leaves: null },
  { code: "C", label: "Manufactures", label_pt: "Manufaturados", is_leaf: false, parent: "_T", leaves: ["C26", "C27"] },
  { code: "C26_27", label: "Electronics", label_pt: "Eletrônicos", is_leaf: false, parent: "C", leaves: ["C26", "C27"] },
  { code: "C26", label: "Computers", label_pt: "Informática", is_leaf: true, parent: "C26_27", broad: "MAN", leaves: null },
  { code: "C27", label: "Electrical", label_pt: "Elétricos", is_leaf: true, parent: "C26_27", broad: "MAN", leaves: null },
  { code: "BTE", label: "Industry", label_pt: "Indústria", is_leaf: false, parent: "_T", leaves: ["C26", "C27"] },
  { code: "G", label: "Trade", label_pt: "Comércio", is_leaf: true, parent: "_T", broad: "SRV", leaves: null },
];
{
  assert.equal(C.isicFor(["C26"], inds), "C26");
  assert.equal(C.isicFor(["ELEC"], inds), null, "a display group is not a TiVA code");
  assert.equal(C.isicFor(["C13T15"], []), "C13T15", "unchecked before the codelist loads");
  assert.equal(C.isicFor(["C27", "C26"], inds), "C", "the first matching aggregate in codelist order");
  assert.equal(C.isicFor(["A01", "G"], inds), null);
  assert.equal(C.isicFor(["A01", "C26", "C27", "G"], inds), "ALL");
  assert.equal(C.isicFor(["A01", "C26", "C27"], inds), "GOODS");
  assert.equal(C.isicFor([], inds), null);
  assert.deepEqual(C.filterOf({ id: "exp:MEX", col: "exp", code: "MEX", label: "Mexico", value: 1 }, inds), { field: "exp", value: "MEX" });
  assert.deepEqual(C.filterOf({ id: "va:CHN", col: "va", code: "CHN", label: "China", value: 1 }, inds), { field: "b", value: "CHN" });
  assert.deepEqual(C.filterOf({ id: "imp:W", col: "imp", code: "W", label: "World", value: 1 }, inds), { field: "a", value: "ALL" });
  assert.equal(C.filterOf({ id: "exp:OTHER", col: "exp", code: "OTHER", label: "Other", value: 1, other: true }, inds), null);
  assert.equal(C.filterOf({ id: "exp:EU27_2020", col: "exp", code: "EU27_2020", label: "EU27 (other members)", value: 1, rest: true }, inds), null,
    "EU27 without the kept member has no area code: EU27_2020 would bring that member back");
  assert.deepEqual(C.filterOf({ id: "exp:EU27_2020", col: "exp", code: "EU27_2020", label: "EU27", value: 1 }, inds), { field: "exp", value: "EU27_2020" });
  assert.deepEqual(C.filterOf({ id: "ind:ELEC", col: "ind", code: "ELEC", label: "Electrical", value: 1, leaves: ["C26", "C27"] }, inds), { field: "ind", value: "C" });
  assert.deepEqual(C.filterOf({ id: "vaind:ELEC", col: "vaind", code: "ELEC", label: "Electrical", value: 1, leaves: ["C26", "C27"] }, inds), { field: "vas", value: "C" });
  assert.equal(C.filterOf({ id: "vaind:ELEC", col: "vaind", code: "ELEC", label: "Electrical", value: 1 }, inds), null, "a group node without leaves is not a filter");
  assert.deepEqual(C.filterOf({ id: "vasec:AGR", col: "vasec", code: "AGR", label: "Agriculture", value: 1 }, inds), { field: "vas", value: "A01" });
  assert.deepEqual(C.filterOf({ id: "expsec:MAN", col: "expsec", code: "MAN", label: "Manufacturing", value: 1 }, inds), { field: "ind", value: "C" });
  // clicks: a second click resets, except the exporter while the value-added country is "All"
  const va = { ...C.DEFAULTS, cols: [...C.DEFAULTS.cols] };
  assert.deepEqual(C.clickPatch({ ...va, exp: "MEX" }, { field: "exp", value: "MEX" }), { exp: "ALL" });
  assert.equal(C.clickPatch({ ...va, b: "ALL", exp: "MEX" }, { field: "exp", value: "MEX" }), null);
  assert.deepEqual(C.clickPatch({ ...va, b: "ALL", exp: "MEX" }, { field: "b", value: "DEU" }), { b: "DEU", exp: "ALL" });
  assert.deepEqual(C.clickPatch(va, { field: "exp", value: "MEX" }), { exp: "MEX" });
  assert.deepEqual(C.clickPatch({ ...va, ind: "C" }, { field: "ind", value: "C" }), { ind: "GOODS" });
  assert.equal(C.clickPatch(va, { field: "a", value: "USA" }), null);
  assert.deepEqual(C.vaCountryPatch(va, "ALL"), { b: "ALL", exp: "CHN" }, "the current VA country becomes the exporter");
  assert.deepEqual(C.vaCountryPatch({ ...va, exp: "MEX" }, "ALL"), { b: "ALL" });
  assert.deepEqual(C.vaCountryPatch(va, "DEU"), { b: "DEU" });
  assert.deepEqual(C.exporterPatch({ ...va, b: "ALL", exp: "MEX" }, "ALL"), { exp: "ALL", b: "MEX" }, "the current exporter becomes the VA country");
  assert.deepEqual(C.exporterPatch({ ...va, b: "ALL", exp: "ALL" }, "ALL"), { exp: "ALL", b: "CHN" });
  assert.deepEqual(C.exporterPatch(va, "ALL"), { exp: "ALL" });
  assert.deepEqual(C.exporterPatch({ ...va, b: "ALL", exp: "MEX" }, "DEU"), { exp: "DEU" });
  const tree = C.industryTree(inds);
  assert.deepEqual(tree.map((x) => x.code), ["A", "A01", "C", "C26_27", "C26", "C27", "G"]);
  assert.deepEqual(tree.map((x) => x.depth), [0, 1, 0, 1, 2, 2, 0]);
  assert.equal(C.shortLabel("short"), "short");
  assert.ok(C.shortLabel("Manufacture of wood and of products of wood and cork, except furniture", 30).endsWith("…"));
  assert.ok(C.shortLabel("Manufacture of wood and of products of wood and cork, except furniture", 30).length <= 30);
}

// ---- years, ticks, HHI, USD, periods
{
  const ys = [1995, 2000, 2020, 2021, 2024];
  assert.equal(C.stepYear(ys, null, -1), 2021);
  assert.equal(C.stepYear(ys, null, 1), 2024);
  assert.equal(C.stepYear(ys, 2020, -1), 2000);
  assert.equal(C.stepYear(ys, 1995, -1), 1995);
  assert.equal(C.stepYear(ys, 2024, 1), 2024);
  assert.equal(C.stepYear([], 2024, 1), 2024);
  assert.deepEqual(C.niceTicks(0, 100, 5), [0, 20, 40, 60, 80, 100]);
  assert.deepEqual(C.niceTicks(-130, 90, 4), [-150, -100, -50, 0, 50, 100]);
  assert.ok(C.niceTicks(5, 5).length >= 2);
  assert.equal(C.hhiBand(750), "unconcentrated");
  assert.equal(C.hhiBand(1000), "moderate");
  assert.equal(C.hhiBand(1800), "moderate");
  assert.equal(C.hhiBand(2908), "high");
  assert.equal(C.hhiBand(null), null);
  assert.equal(C.hhiPos(1500), 0.5);
  assert.equal(C.hhiPos(9000), 1);
  assert.deepEqual(C.usdScale(437044.8), [437.0448, "bn"]);
  assert.deepEqual(C.usdScale(2795110.9), [2.7951109, "tn"]);
  assert.deepEqual(C.usdScale(-500), [-500, "mn"]);
  assert.equal(C.usdScale(null), null);
  assert.equal(C.periodDate("2024"), "2024-01-01");
  assert.equal(C.periodDate("2024-Q3"), "2024-07-01");
  assert.equal(C.periodDate("2026-07"), "2026-07-01");
  assert.equal(C.periodDate("2026-M07"), "2026-07-01");
  assert.equal(C.periodDate("x"), null);
  assert.equal(C.reporterOf("ALL"), "USA");
  assert.equal(C.reporterOf("BRA"), "BRA");
  assert.equal(C.partnerOf("ALL"), "ALL");
}

// ---- worker texts "pt / en"
{
  assert.equal(C.pickLang("Modelo: indicadores TiVA / model: TiVA indicators", "en"), "Model: TiVA indicators");
  assert.equal(C.pickLang("Modelo: indicadores TiVA / model: TiVA indicators", "pt"), "Modelo: indicadores TiVA");
  const f = "Setor de origem: VA = A × B / C / source sector: VA = A × B / C";
  assert.equal(C.pickLang(f, "en"), "Source sector: VA = A × B / C", "the middle separator splits a formula");
  assert.equal(C.pickLang(f, "pt"), "Setor de origem: VA = A × B / C");
  assert.equal(C.pickLang("OECD: limite atingido / OECD query limit reached", "en"), "OECD query limit reached");
  assert.equal(C.pickLang("no separator", "en"), "no separator");
  assert.equal(C.pickLang(null, "en"), "");
}

console.log("ectr-core ok");
