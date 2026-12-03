// ALTD's pure part: labels, tabs, KPI windows, the transposed fiscal table, difference colours, the statistics and their
// cards, the catalog tree and the trend's gaps, trend windows, period labels (the inflection look-back columns too),
// sparkline scaling, the next report's source, the mapping editor's template and check and the manual value parser.
// Run: node --experimental-strip-types --no-warnings tests/altd.test.ts
import assert from "node:assert/strict";
import {
  anySynthetic, defaultMetrics, diffOf, diffTone, editableMapping, estOf, fetchYears, fiscalText, fmtBig, fmtPct, fmtPp, fmtValue, fmtX100, fqOf,
  fyGroups, fyOf, idOf, isoOf, isRate, kpiStats, kpiTable, lagText, lagTitle, lastPoint, lbl, linePoints, mappingDraft, metricGaps, metricTree, notesOf,
  parseValue, pearson, periodLabel, periodText, pruneSelection, quarterProgress, reportSource, rowFreq, ruleText, shiftMonths, shortHistories,
  sparkScale, sparkValues, statCards, stateChip, statusChip, tabOf, toggleGroup, toggleMetric, trendWindow, validateMapping, windowPeriods, withOpen,
  type CatProvider, type KpiRow,
} from "../src/functions/altd-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const near = (a: number | null, b: number, e = 1e-9) => assert.ok(a != null && Math.abs(a - b) <= e, `${a} ≠ ${b}`);

ok("labels, notes and synthetic marks in either language", () => {
  assert.equal(lbl(["Vendas", "Sales"], "en"), "Sales");
  assert.equal(lbl(["Vendas", "Sales"], "pt"), "Vendas");
  assert.equal(lbl(["Vendas"], "en"), "Vendas");                      // a missing half falls back to the other
  assert.equal(lbl({ pt: "Lojas", en: "Stores" }, "pt"), "Lojas");
  assert.equal(lbl("Tranco", "pt"), "Tranco");
  assert.equal(lbl(null, "en", "x"), "x");
  assert.equal(lbl("  ", "en", "x"), "x");
  assert.deepEqual(notesOf([{ pt: "a", en: "A" }, "b", { pt: "a", en: "A" }, null, ""], "en"), ["A", "b"]);
  assert.deepEqual(notesOf(undefined, "pt"), []);
  assert.equal(anySynthetic({ series: [{ metric: "feed_sales", synthetic: true }] }), true);
  assert.equal(anySynthetic({ synthetic: false, rows: [{ x: 1 }] }), false);
});

ok("the tab a tail names; Time values as dates", () => {
  assert.equal(tabOf([]), null);
  assert.equal(tabOf(["KPI"]), 2);
  assert.equal(tabOf(["trend"]), 3);
  assert.equal(isoOf("2026-03-28"), "2026-03-28");
  assert.equal(isoOf({ year: 2026, month: 3, day: 8 }), "2026-03-08");
  assert.equal(isoOf(Date.UTC(2026, 0, 2) / 1000), "2026-01-02");
  assert.equal(isoOf(undefined), "");
});

ok("number formats: percentages, points, compact money, KPI units", () => {
  assert.equal(fmtPct(0.1523, 1, "en"), "15.2%");
  assert.equal(fmtPct(0.1523, 1, "pt", true), "+15,2%");
  assert.equal(fmtPct(0.00001, 1, "en", true), "0.0%");                // no "+0.0%"
  assert.equal(fmtPct(null, 1, "en"), "—");
  assert.equal(fmtPp(-0.0233, 2, "en"), "-2.33 pp");
  assert.equal(fmtPp(0.0123, 2, "pt"), "+1,23 p.p.");
  assert.equal(fmtBig(1_234_000_000, 2, "en"), "1.23B");
  assert.equal(fmtBig(-350_000, 1, "pt"), "-350,0 mil");
  assert.equal(fmtValue(182_400_000, "usd", "en"), "US$ 182.40M");
  assert.equal(fmtValue(0.054, "pct", "en"), "5.4%");
  assert.equal(fmtValue(2563, "count", "en"), "2,563");
  assert.equal(fmtValue(undefined, "usd", "en"), "—");
});

// WING-like quarters (y/y decimals); the last one is the open quarter.
const P = (end: string, fy: number, fq: number, rep: number | null, raw: number | null, adj: number | null, cons: number | null, extra: Partial<KpiRow> = {}): KpiRow =>
  ({ label: `${fy} Q${fq}`, fy, fq, end, reported: rep, estimate_raw: raw, estimate_adj: adj, consensus: cons, coverage: 1, ...extra });
const ROWS: KpiRow[] = [
  P("2024-03-30", 2024, 1, 0.3675, 0.30, 0.3883, 0.33),
  P("2024-06-29", 2024, 2, 0.4522, 0.40, 0.4514, 0.42),
  P("2024-09-28", 2024, 3, 0.3932, 0.35, 0.3627, 0.37),
  P("2024-12-28", 2024, 4, 0.2754, 0.25, 0.2631, 0.29),
  P("2025-03-29", 2025, 1, 0.1572, 0.12, 0.1365, 0.17, { manual: true }),
  P("2025-06-28", 2025, 2, 0.1394, 0.10, 0.0952, 0.12),
  P("2025-09-27", 2025, 3, null, 0.08, 0.0573, 0.0937, { open: true, coverage: 0.4, flags: ["low_coverage"] }),
];

ok("open quarter merged once and windows keep the last n closed quarters", () => {
  const closed = ROWS.slice(0, 6), open = ROWS[6];
  assert.equal(withOpen(closed, open).length, 7);
  assert.equal(withOpen(ROWS, open).length, 7);                         // already among the periods: not twice
  assert.equal(withOpen(closed, { ...open, open: false }).at(-1)?.open, true);
  assert.deepEqual(withOpen([ROWS[2], ROWS[0]], null).map((r) => r.end), ["2024-03-30", "2024-09-28"]);
  assert.deepEqual(withOpen(undefined, null), []);
  const many = Array.from({ length: 30 }, (_, i) => ({ end: `20${String(10 + Math.floor(i / 4)).padStart(2, "0")}-0${(i % 4) * 3 + 1}-01`, open: i === 29 }));
  assert.equal(windowPeriods(many, "2Y").length, 9);                    // 8 closed + the open one
  assert.equal(windowPeriods(many, "5Y").length, 21);
  assert.equal(windowPeriods(many, "MAX").length, 30);
  assert.equal(windowPeriods(many.slice(0, 5), "2Y").length, 5);
  assert.equal(fetchYears("2Y"), fetchYears("5Y"));                     // one answer for 2Y / 3Y / 5Y
  assert.ok(fetchYears("MAX") > fetchYears("5Y"));
});

ok("estimate, difference and fiscal labels", () => {
  assert.equal(estOf(ROWS[0], true), 0.3883);
  assert.equal(estOf(ROWS[0], false), 0.30);
  assert.equal(estOf({ estimate_raw: 0.1, estimate_adj: null }, true), 0.1);   // adjust() falls back to raw
  assert.equal(estOf({ estimate_raw: null, estimate_adj: 0.2 }, false), null);
  near(diffOf(ROWS[0], true), 0.3883 - 0.3675);
  assert.equal(diffOf({ difference: -0.01, reported: 0.2, estimate_adj: 0.5 }, true), -0.01);  // the worker's own
  assert.equal(diffOf(ROWS[6], true), null);
  assert.equal(fyOf({ label: "2026 Q3" }), "2026");
  assert.equal(fqOf({ label: "FY2026 Q2" }), 2);
  assert.equal(fyOf({ end: "2025-12-27" }), "2025");
  assert.equal(fiscalText(ROWS[2], "en"), "2024 Q3");
  assert.equal(fiscalText(ROWS[2], "pt"), "3T24");
  assert.equal(fiscalText({ label: "H1", end: "2026-06-30" }, "en"), "H1");
});

ok("the fiscal table is transposed and grouped by fiscal year", () => {
  assert.deepEqual(fyGroups(ROWS), [{ fy: "2024", span: 4 }, { fy: "2025", span: 3 }]);
  const tb = kpiTable(ROWS, true, "en");
  assert.equal(tb.cols.length, 7);
  assert.deepEqual(tb.cols.map((c) => c.q), ["Q1", "Q2", "Q3", "Q4", "Q1", "Q2", "Q3"]);
  assert.equal(tb.cols[6].open, true);
  assert.equal(tb.cols[4].manual, true);
  assert.deepEqual(tb.cols[6].flags, ["low_coverage"]);
  assert.deepEqual(tb.estimate.slice(0, 2), [0.3883, 0.4514]);
  assert.equal(tb.reported[6], null);
  assert.equal(tb.coverage[6], 0.4);
  assert.deepEqual(kpiTable(ROWS, false, "pt").estimate.slice(0, 2), [0.30, 0.40]);
  assert.equal(kpiTable(ROWS, false, "pt").cols[0].q, "T1");
});

ok("differences are coloured by sign", () => {
  assert.equal(diffTone(0.02), "up");
  assert.equal(diffTone(-0.0001), "down");
  assert.equal(diffTone(0), "");
  assert.equal(diffTone(null), "");
  assert.equal(diffTone(Number.NaN), "");
});

ok("statistics follow kpi_stats over the quarters with both values", () => {
  near(pearson([1, 2, 3, 4], [2, 4, 6, 8]), 1);
  near(pearson([1, 2, 3, 4], [8, 6, 4, 2]), -1);
  assert.equal(pearson([1, 2], [1, 2]), null);                          // below 3 pairs
  assert.equal(pearson([1, 1, 1], [1, 2, 3]), null);                    // no variance
  const rep = ROWS.map((r) => r.reported ?? null), est = ROWS.map((r) => estOf(r, true)), cons = ROWS.map((r) => r.consensus ?? null);
  const s = kpiStats(rep, est, cons);
  assert.equal(s.n, 6);                                                 // the open quarter has no reported value
  near(s.r2, (s.corr as number) ** 2);
  assert.ok((s.corr as number) > 0.9);
  const errs = [0.3883 - 0.3675, 0.4514 - 0.4522, 0.3627 - 0.3932, 0.2631 - 0.2754, 0.1365 - 0.1572, 0.0952 - 0.1394];
  near(s.mae, errs.reduce((a, e) => a + Math.abs(e), 0) / 6, 1e-12);
  near(s.bias, errs.reduce((a, e) => a + e, 0) / 6, 1e-12);
  near(s.rmse, Math.sqrt(errs.reduce((a, e) => a + e * e, 0) / 6), 1e-12);
  assert.equal(s.n_direction, 5);
  assert.equal(s.direction_hits, 5);                                    // both rose, then fell four times
  near(s.direction_hit, 1);
  assert.equal(s.consensus_n, 6);
  // est vs cons and rep vs cons: Q1 (+,+) Q2 (+,+) Q3 (-,+) Q4 (-,-) Q1 (-,-) Q2 (-,+)
  assert.equal(s.consensus_pairs, 6);
  assert.equal(s.consensus_hits, 4);
  near(s.consensus_hit, 4 / 6);
  near(s.consensus_mae, [0.0375, 0.0322, 0.0232, 0.0146, 0.0128, 0.0194].reduce((a, x) => a + x, 0) / 6, 1e-12);
  const none = kpiStats([null, null], [0.1, 0.2]);
  assert.deepEqual([none.n, none.corr, none.mae, none.direction_hit, none.consensus_hit, none.consensus_mae], [0, null, null, null, null, null]);
  const ties = kpiStats([0.1, 0.1, 0.2], [0.2, 0.3, 0.3], [0.1, 0.2, 0.3]);
  assert.equal(ties.n_direction, 0);                                    // a flat step on either side is a tie
  // quarter 1: reported = consensus (tie); quarter 3: estimate = consensus (tie); quarter 2: est above, reported below
  assert.equal(ties.consensus_n, 3);
  assert.equal(ties.consensus_pairs, 1);
  assert.equal(ties.consensus_hit, 0);                                  // a real 0 %, not a missing value
  assert.equal(kpiStats([0.1, 0.2], [0.2, 0.3], [0.1, 0.3]).consensus_hit, null);   // only ties: null
});

ok("statistics cards are formatted in the UI language", () => {
  const rep = ROWS.map((r) => r.reported ?? null), est = ROWS.map((r) => estOf(r, true)), cons = ROWS.map((r) => r.consensus ?? null);
  const en = statCards(kpiStats(rep, est, cons), "en");
  assert.deepEqual(en.map((c) => c.key), ["n", "corr", "r2", "mae", "dir", "beat"]);
  assert.equal(en[0].value, "6");
  assert.equal(en[1].sub, "strong");
  assert.equal(en[1].tone, "up");
  assert.match(en[3].value, /^\d\.\d\d pp$/);
  assert.match(en[3].sub, /^bias -\d\.\d\d pp$/);
  assert.equal(en[4].value, "100%");
  assert.equal(en[4].sub, "5/5");
  assert.equal(en[5].value, "67%");
  assert.match(en[5].sub, /^consensus MAE 2\.33 pp · estimate \d\.\d\d pp \(6\)$/);
  const pt = statCards(kpiStats([], []), "pt");
  assert.equal(pt[1].value, "—");
  assert.equal(pt[0].sub, "sem pares reportado × estimativa");
  assert.equal(pt[5].sub, "sem consenso nesses trimestres");
});

const CATALOG: CatProvider[] = [
  { id: "sm", label: ["PersonalBB Second Measure", "PersonalBB Second Measure"], metrics: [
    { id: "sm_modeled", label: ["Vendas observadas (modeladas)", "Observed Sales (modeled)"] }, { id: "sm_category", label: ["Gasto da categoria", "Category spend"] }] },
  { id: "feeds", label: ["Feed licenciado", "Licensed feed"], metrics: [{ id: "feed_sales", label: ["Vendas", "Observed Sales"] }] },
  { id: "store", label: ["Lojas", "Store footprint"], metrics: [{ id: "store_count", label: ["Número de lojas", "Store count"], history: "backfilled" }] },
  { id: "empty", label: "Nothing", metrics: [] },
];

ok("the provider → metric tree marks unavailable metrics and group states", () => {
  const tree = metricTree(CATALOG, ["sm_modeled", "feed_sales"], [{ metric: "feed_sales", reason: ["sem feed importado", "no imported feed"] }],
    [{ metric: "store_count", status: "no_mapping" }], "en");
  assert.deepEqual(tree.map((g) => g.id), ["sm", "feeds", "store"]);   // a provider without metrics is left out
  assert.equal(tree[0].state, "some");
  assert.equal(tree[0].items[0].checked, true);
  assert.equal(tree[1].items[0].disabled, true);
  assert.equal(tree[1].items[0].checked, false);                      // selected but unavailable: unchecked
  assert.equal(tree[1].items[0].reason, "no imported feed");
  assert.equal(tree[1].state, "none");
  assert.equal(tree[2].items[0].reason, "no mapping for this company");
  assert.equal(tree[2].items[0].history, "backfilled");
  const all = metricTree(CATALOG, ["sm_modeled", "sm_category"], [], [], "pt");
  assert.equal(all[0].state, "all");
  assert.equal(all[0].label, "PersonalBB Second Measure");
  assert.deepEqual(toggleGroup(all[0], ["sm_modeled", "sm_category", "store_count"]), ["store_count"]);
  assert.deepEqual(toggleGroup(tree[0], ["sm_modeled"]), ["sm_modeled", "sm_category"]);
  assert.deepEqual(toggleMetric(["a", "b"], "a"), ["b"]);
  assert.deepEqual(toggleMetric(["a"], "b"), ["a", "b"]);
  assert.deepEqual(pruneSelection(["feed_sales", "sm_modeled", "gone", "sm_modeled"], tree), ["sm_modeled"]);
  assert.deepEqual(defaultMetrics([{ metric: "a", status: "capturing" }, { metric: "b", status: "no_mapping" }, { metric: "c", status: "ok" },
    { metric: "d", status: "stale" }, { metric: "e", status: "ok" }], 3), ["c", "e", "d"]);
});

ok("trend windows, period labels and short histories", () => {
  assert.equal(shiftMonths("2026-08-31", -6), "2026-02-28");
  assert.equal(shiftMonths("2024-02-29", -12), "2023-02-28");
  assert.equal(shiftMonths("2026-01-15", -36), "2023-01-15");
  assert.deepEqual(trendWindow("3Y", "2026-08-31"), { start: "2023-08-31", end: "2026-08-31" });
  assert.deepEqual(trendWindow("MAX", "2026-08-31"), { start: null, end: "2026-08-31" });
  assert.equal(periodLabel("2026-03-31", "M", "en"), "Mar 2026");
  assert.equal(periodLabel("2026-03-31", "M", "pt"), "mar/2026");
  assert.equal(periodLabel("2026-03-08", "W", "en"), "w/e 2026-03-08");
  assert.equal(periodLabel("2026-03-08", "D", "pt"), "08/03/2026");
  assert.equal(periodLabel("2026-09-30", "Q", "pt"), "3T26");
  assert.equal(periodLabel(null, "M", "en"), "—");
  const series = [
    { metric: "web_rank", dates: ["2026-01-31", "2026-02-28"], values: [null, 0.1] },
    { metric: "ios_rank", dates: ["2026-11-30"], values: [null] },
    { metric: "sm_modeled", dates: ["2023-09-30", "2023-10-31"], values: [0.05, 0.06] },
  ];
  assert.deepEqual(shortHistories(["web_rank", "ios_rank", "sm_modeled", "store_count"], [{ metric: "store_count", status: "capturing", first: "2026-11-02" }], series, "2023-08-31"), [
    { metric: "web_rank", kind: "short", since: "2026-02-28" },
    { metric: "ios_rank", kind: "empty", since: null },
    { metric: "store_count", kind: "capturing", since: "2026-11-02" },
  ]);
  assert.deepEqual(lastPoint(["a", "b", "c"], [1, 2, null]), { date: "b", value: 2 });
  assert.equal(lastPoint([], []), null);
});

ok("chips, sparklines, quarter progress and rates", () => {
  assert.deepEqual(statusChip("capturing"), { cls: "info", label: ["capturando", "capturing"] });
  assert.equal(statusChip("no_mapping").cls, "");
  assert.equal(stateChip("decelerating").tone, "down");
  assert.deepEqual(sparkValues([["2026-01-31", 0.1], ["2026-02-28", null], 0.3]), [0.1, null, 0.3]);
  assert.deepEqual(sparkValues("x"), []);
  const sc = sparkScale([-1, null, 1], 64, 18);
  assert.deepEqual(sc.pts, [[2, 16], [62, 2]]);                       // the gap keeps its x
  assert.equal(sc.zero, 9);
  assert.equal(sparkScale([1, 2], 10, 10).zero, null);
  assert.deepEqual(sparkScale([5], 10, 10).pts, []);
  assert.deepEqual(quarterProgress({ start: "2026-09-28", end: "2026-12-27", elapsed_days: 66, total_days: 91, through: "2026-11-29" }, "2026-12-02"),
    { elapsed: 66, total: 91, share: 66 / 91, through: 63 / 91 });
  assert.deepEqual(quarterProgress({ start: "2026-10-01", end: "2026-12-31" }, "2026-10-10"), { elapsed: 10, total: 92, share: 10 / 92, through: null });
  assert.equal(quarterProgress(null, "2026-10-10").share, null);
  assert.equal(isRate(0.094), true);
  assert.equal(isRate(182_000_000), false);
  assert.equal(isRate(null), false);
});

ok("the mapping editor accepts the entity shape and names what is wrong", () => {
  const good = { name: "Wingstop", country: "US", kpis: ["revenue", "sws_growth"], spend: ["US.CARTS.W"], atp: [{ spider: "wingstop" }],
    domains: ["wingstop.com"], wiki: { en: "Wingstop" }, trends: [{ term: "wingstop", geo: "US" }], apps: { ios: [454719433], android: ["com.wingstop.app"], cc: ["us"] },
    fiscal: { type: "last_weekday", weekday: 5, months: [3, 6, 9, 12] }, brands: [{ id: "wingstop", label: "Wingstop", domains: ["wingstop.com"] }], notes: [{ pt: "a", en: "b" }] };
  const r = validateMapping(JSON.stringify(good), "en");
  assert.equal(r.ok, true);
  assert.deepEqual(r.ok && r.warnings, []);
  assert.deepEqual(validateMapping("", "en"), { ok: true, mapping: null, warnings: [] });
  assert.deepEqual(validateMapping(" null ", "en"), { ok: true, mapping: null, warnings: [] });
  const bad = validateMapping("{ nope", "en");
  assert.equal(bad.ok, false);
  assert.match(!bad.ok ? bad.errors[0] : "", /^Invalid JSON: /);
  assert.equal(validateMapping("[1, 2]", "en").ok, false);
  const typed = validateMapping(JSON.stringify({ kpis: "revenue", atp: [{ country: "US" }], fiscal: { type: "lunar" }, cik: "12a", brands: [{ label: "X", brands: [] }], extra: 1 }), "en");
  assert.equal(typed.ok, false);
  if (!typed.ok) {
    assert.ok(typed.errors.some((e) => e.includes('"kpis"')));
    assert.ok(typed.errors.some((e) => e.includes('"atp"')));
    assert.ok(typed.errors.some((e) => e.includes('"fiscal.type"')));
    assert.ok(typed.errors.some((e) => e.includes('"cik"')));
    assert.ok(typed.errors.some((e) => e.includes('"brands[0].id"')));
    assert.ok(typed.errors.some((e) => e.includes('"brands[0].brands"')));
    assert.deepEqual(typed.warnings, ['unknown key "extra" (kept)']);
  }
  assert.match(!validateMapping('{"domains": [1]}', "pt").ok ? (validateMapping('{"domains": [1]}', "pt") as { errors: string[] }).errors[0] : "", /lista de textos/);
  assert.deepEqual(editableMapping({ name: "W", custom: true, sec: "WING.US" }), { name: "W" });
  assert.deepEqual(editableMapping(null), {});
});

ok("manual values: separators, suffixes, percentages", () => {
  assert.equal(parseValue("5,2", "pct"), 0.052);
  assert.equal(parseValue("-1.5%", "pct"), -0.015);
  assert.equal(parseValue("5.2"), 5.2);
  assert.equal(parseValue("1.2B", "usd"), 1.2e9);
  assert.equal(parseValue("350 mi", "brl"), 350e6);
  assert.equal(parseValue("US$ 182.4M"), 182.4e6);
  assert.equal(parseValue("1.234.567,89"), 1234567.89);
  assert.equal(parseValue("1,234,567.89"), 1234567.89);
  assert.equal(parseValue("1,234,567"), 1234567);
  assert.equal(parseValue("−0,4"), -0.4);
  assert.equal(parseValue("abc"), null);
  assert.equal(parseValue(""), null);
  assert.equal(parseValue("1.2.3,4.5"), null);
});

ok("fiscal rules in words, chart points and ids", () => {
  assert.equal(ruleText({ type: "calendar" }, "en"), "calendar quarters");
  assert.equal(ruleText({ type: "month_end", months: [4, 7, 10, 1] }, "en"), "month end (Apr/Jul/Oct/Jan)");
  // weekday rules describe the fiscal YEAR end (WING's quarters are 13 weeks, not the last Saturday of each quarter month)
  assert.equal(ruleText({ type: "last_weekday", weekday: 5, months: [3, 6, 9, 12] }, "en"), "year ends on the last Saturday of Dec, 13-week quarters");
  assert.equal(ruleText({ type: "last_weekday", weekday: 5, months: [3, 6, 9, 12] }, "pt"), "ano fiscal até o último sábado de dez, trimestres de 13 semanas");
  assert.equal(ruleText({ type: "last_weekday", weekday: 4, months: [3] }, "pt"), "ano fiscal até a última sexta-feira de mar, trimestres de 13 semanas");
  assert.equal(ruleText({ type: "nearest_weekday", weekday: 6, months: [12, 3, 6, 9], anchor_day: 30 }, "en"),
               "year ends on the Sunday nearest Sep 30, 13-week quarters");
  assert.equal(ruleText({ type: "nearest_weekday", weekday: 6, months: [12, 3, 6, 9], anchor_day: 30 }, "pt"),
               "ano fiscal até o domingo mais próximo de 30/set, trimestres de 13 semanas");
  assert.equal(ruleText({ type: "nearest_weekday", weekday: 9, months: [] }, "en"), "year ends on the ? nearest ? ?, 13-week quarters");
  assert.equal(ruleText(null, "en"), "—");
  assert.equal(ruleText({ type: "lunar" }, "en"), "lunar");
  assert.deepEqual(linePoints(["2026-03-01", "2026-01-01", "bad", "2026-02-01", "2026-01-01"], [3, 1, 9, null, 2]),
                   [{ time: "2026-01-01", value: 2 }, { time: "2026-02-01" }, { time: "2026-03-01", value: 3 }]);
  assert.deepEqual(linePoints(null, [1]), []);
  assert.deepEqual(linePoints(["2026-01-01T00:00:00Z"], [Number.NaN]), [{ time: "2026-01-01" }]);
  assert.equal(idOf("revenue"), "revenue");
  assert.equal(idOf({ id: "sss_dom", label: ["a", "b"] }), "sss_dom");
  assert.equal(idOf({ label: "x" }), "");
  assert.equal(idOf(null), "");
});

ok("inflection look-back columns: ~3 and ~6 months in both modes, each row read on its own frequency (review ui#0)", () => {
  // /inflection's yoy_3 / yoy_6 are about 3 and 6 MONTHS back on the row's own frequency (13 / 26 weekly points, 3 / 6
  // monthly, 1 / 2 quarterly): the weekly page called them "há 3 semanas" / "3 weeks ago"
  assert.equal(lagText(3, "pt"), "há ~3 meses");
  assert.equal(lagText(6, "pt"), "há ~6 meses");
  assert.equal(lagText(3, "en"), "~3 months ago");
  assert.equal(lagText(6, "en"), "~6 months ago");
  assert.equal(rowFreq("M", "W"), "M");                              // a monthly signal on the weekly page stays monthly
  assert.equal(rowFreq("W", "M"), "W");
  assert.equal(rowFreq("Q", "M"), "Q");
  assert.equal(rowFreq(undefined, "W"), "W");                        // an answer without freq: the page's period
  assert.equal(rowFreq("Y", "M"), "M");
  assert.equal(periodLabel("2026-08-31", rowFreq("M", "W"), "en"), "Aug 2026");   // not "w/e 2026-08-31"
  // the tooltip names the point read (ref_3 / ref_6) in the row's frequency
  assert.equal(lagTitle("2026-05-31", rowFreq("M", "W"), "en"), "y/y of May 2026");
  assert.equal(lagTitle("2026-06-07", "W", "pt"), "a/a de sem. até 07/06/2026");
  assert.equal(lagTitle("2026-06-30", "Q", "pt"), "a/a de 2T26");
  assert.equal(lagTitle(null, "W", "en"), undefined);                // no point that far back: no tooltip
  assert.equal(lagTitle(undefined, "M", "pt"), undefined);
  assert.equal(lagTitle("13", "W", "en"), undefined);
});

ok("a brand's own gap leaves a metric other brands draw selectable (review ui#1)", () => {
  const APPS: CatProvider[] = [{ id: "apps", label: "Apps", metrics: [{ id: "ios_ratings", label: ["Avaliações iOS", "iOS ratings"] },
    { id: "android_installs", label: ["Instalações Android", "Android installs"] }] }];
  // breakout by brand: KFC has neither app mapped, Taco Bell and Pizza Hut have an iOS line (Pizza Hut's empty in the window)
  const unav = [
    { metric: "ios_ratings", status: "no_mapping", reason: ["sem app iOS mapeado", "no iOS app mapped"], brand: { id: "kfc", label: "KFC" } },
    { metric: "android_installs", status: "no_mapping", reason: ["sem pacote Android", "no Android package"], brand: { id: "kfc", label: "KFC" } },
  ];
  const series = [{ metric: "ios_ratings", brand: { id: "tacobell" }, values: [4.1] }, { metric: "ios_ratings", brand: { id: "pizzahut" }, values: [] }];
  const sel = ["ios_ratings", "android_installs"];
  assert.equal(metricTree(APPS, sel, unav, [], "en")[0].items[0].disabled, true);   // every gap taken as the whole metric
  const gaps = metricGaps(unav, series);
  assert.deepEqual(gaps.map((u) => u.metric), ["android_installs"]);              // no brand draws Android: still a gap
  const tree = metricTree(APPS, sel, gaps, [], "en");
  assert.deepEqual(tree[0].items.map((x) => [x.id, x.disabled, x.checked, x.reason]),
    [["ios_ratings", false, true, ""], ["android_installs", true, false, "no Android package"]]);
  assert.equal(tree[0].state, "all");
  assert.deepEqual(toggleMetric(pruneSelection(sel, tree), "ios_ratings"), []);   // the iOS lines can be unticked
  // company-wide gaps (no brand) disable as before; nothing in, nothing out
  assert.deepEqual(metricGaps([{ metric: "feed_sales", reason: "x" }], series).map((u) => u.metric), ["feed_sales"]);
  assert.deepEqual(metricGaps([{ metric: "ios_ratings", brand: "kfc" }], []).map((u) => u.metric), ["ios_ratings"]);
  assert.deepEqual(metricGaps(null, null), []);
});

ok("the KPI chart's axis carries no unit: its panes plot % and p.p. (review ui#2)", () => {
  assert.equal(fmtX100(0.152, 1, "en"), "15.2");
  assert.equal(fmtX100(-0.0372, 1, "pt"), "-3,7");
  assert.equal(fmtX100(0, 1, "en"), "0.0");
  assert.equal(fmtX100(0.0123, 2, "en"), "1.23");
  assert.equal(fmtX100(null, 1, "en"), "—");
  assert.equal(fmtX100(Number.NaN, 1, "pt"), "—");
  assert.equal(fmtX100("0.1", 1, "en"), "—");
});

ok("an unmapped company's mapping editor starts from the entity template (review ui#3)", () => {
  // the overview of an unmapped company: mapped false, the stub mapping {sec, country, currency, custom: false}
  const us = mappingDraft({ name: null, country: "US", currency: "USD", mapped: false, custom_mapping: false,
    mapping: { sec: "ACME.US", country: "US", currency: "USD", custom: false } });
  assert.equal(us.template, true);                                   // Save stays off until the text changes
  assert.deepEqual(us.mapping, { country: "US", currency: "USD", kpis: [], atp: [], domains: [], wiki: {}, trends: [],
    apps: { ios: [], android: [], cc: ["us"] } });
  assert.deepEqual(Object.keys(us.mapping), ["country", "currency", "kpis", "atp", "domains", "wiki", "trends", "apps"]);
  const br = mappingDraft({ country: "BR", currency: "BRL", mapped: false, mapping: { sec: "ACME3.BR", country: "BR", currency: "BRL", custom: false } });
  assert.deepEqual(br.mapping.apps, { ios: [], android: [], cc: ["br"] });
  const v = validateMapping(JSON.stringify(br.mapping), "en");      // the template is itself a valid mapping
  assert.equal(v.ok, true);
  assert.deepEqual(v.warnings, []);
  assert.deepEqual(mappingDraft({}), { mapping: { kpis: [], atp: [], domains: [], wiki: {}, trends: [], apps: { ios: [], android: [], cc: ["us"] } }, template: true });
  assert.equal(mappingDraft({ name: " Acme ", country: "br" }).mapping.name, "Acme");
  assert.deepEqual(mappingDraft({ country: "br" }).mapping.apps, { ios: [], android: [], cc: ["br"] });
  // a mapped company (curated, or the user's own) starts from its mapping, without the worker's marks
  assert.deepEqual(mappingDraft({ mapped: true, custom_mapping: true, mapping: { sec: "WING.US", name: "Wingstop", kpis: ["revenue"], custom: true } }),
    { mapping: { name: "Wingstop", kpis: ["revenue"] }, template: false });
  assert.deepEqual(mappingDraft({ mapping: { sec: "WING.US", name: "Wingstop", custom: false } }), { mapping: { name: "Wingstop" }, template: false });
});

ok("the template leaves the category panels automatic: no \"spend\" key (re-review F2)", () => {
  // altd._build_category reads ANY "spend" list as the user's choice (spend: [] = no panel), else spend.for_ticker: the
  // template's spend: [] saved with one domain added took HD.US's sm_category and sm_modeled to no_mapping
  const hd = mappingDraft({ country: "US", currency: "USD", mapped: false, custom_mapping: false,
    mapping: { sec: "HD.US", country: "US", currency: "USD", custom: false } });
  assert.equal(hd.template, true);
  assert.equal("spend" in hd.mapping, false);
  assert.equal("spend" in mappingDraft({ country: "BR", mapped: false, mapping: { sec: "BHIA3", country: "BR", custom: false } }).mapping, false);
  assert.equal("spend" in mappingDraft({}).mapping, false);
  // what the editor saves after the user adds a domain: still no "spend", so the worker keeps the automatic panels
  const v = validateMapping(JSON.stringify({ ...hd.mapping, domains: ["example.com"] }, null, 2), "en");
  assert.equal(v.ok, true);
  assert.equal(v.ok && v.mapping != null && "spend" in v.mapping, false);
  // the other template lists stay (empty = not mapped in the worker), and a stub that names its panels keeps them
  for (const k of ["kpis", "atp", "domains", "trends"]) assert.deepEqual(hd.mapping[k], [], k);
  assert.deepEqual(mappingDraft({ mapped: false, mapping: { sec: "HD.US", country: "US", spend: ["US.CENSUS.444"], custom: false } }).mapping.spend,
    ["US.CENSUS.444"]);
  // a mapped company's own spend list (curated or the user's) is shown as it is, an explicit [] included
  assert.deepEqual(mappingDraft({ mapped: true, custom_mapping: true, mapping: { sec: "HD.US", spend: [], custom: true } }).mapping, { spend: [] });
});

ok("fiscal quarters as the UI writes them and the next report's source in words (review ui#4)", () => {
  // the worker labels quarters "2026 Q4": the pt UI writes "4T26" (fiscalText), dates go through the page's formatter
  const day = (iso: string) => `d:${iso}`;
  assert.equal(periodText("2026 Q4", "pt", day), "4T26");
  assert.equal(periodText("2026 Q4", "en", day), "2026 Q4");
  assert.equal(periodText("FY2025 Q1", "pt", day), "1T25");
  assert.equal(periodText("2026-11-30", "pt", day), "d:2026-11-30");
  assert.equal(periodText({ label: "2026 Q3", fy: 2026, fq: 3 }, "pt", day), "3T26");
  assert.equal(periodText("H1", "pt", day), "H1");                    // not a quarter: as it came
  assert.equal(periodText(null, "pt", day), "—");
  // the QTD tile reads /qtd's quarter {label, fy, fq, start, end}
  assert.equal(fiscalText({ label: "2026 Q4", fy: 2026, fq: 4, start: "2026-09-28", end: "2026-12-27" }, "pt"), "4T26");
  // the next report: the worker's "estimate" token is never shown raw
  assert.deepEqual(reportSource("estimate", 34, "pt"), { text: "pela defasagem mediana (34 dias)",
    title: "Data estimada: fim do trimestre + a defasagem mediana de 34 dias entre o fim do trimestre e a divulgação nos últimos trimestres divulgados." });
  assert.deepEqual(reportSource("estimate", 33.6, "en"), { text: "from the median lag (34 days)",
    title: "Estimated date: the quarter's end + the median lag of 34 days between quarter end and report over the last reported quarters." });
  assert.deepEqual(reportSource("estimate", null, "en"), { text: "from the median lag",
    title: "Estimated date: the quarter's end + the median lag between quarter end and report over the last reported quarters." });
  assert.equal(reportSource("estimate", -3, "pt").text, "pela defasagem mediana");
  assert.deepEqual(reportSource("nasdaq", null, "en"), { text: "nasdaq", title: "Source: nasdaq" });
  assert.deepEqual(reportSource(undefined, 10, "pt"), { text: "", title: "" });
  assert.deepEqual(reportSource("  ", 10, "en"), { text: "", title: "" });
});

console.log(`${n} passed`);
