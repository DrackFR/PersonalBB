// SMF's pure part (src/functions/smf-core.ts): tails, labels, heatmap colour buckets, the product mix's 100 % stacks
// (unclassified and ambiguous included), column-map suggestions, period labels, chart-point hygiene and what an
// aggregates feed can show.
// Run: node --experimental-strip-types --no-warnings tests/smf.test.ts
import assert from "node:assert/strict";
import {
  CANON, MEMBER_CANON, NEEDS, cleanMap, cleanPoints, cohortCols, cohortGap, cohortLabel, defaultPanels, feedPeriodTypes, fromDate,
  guessKind, hasValues, heatBucket, heatRanges, heatScale, importParts, isAgg, labelOf, lastValue, latestOf, memberDateNote, memberMap,
  missingFields, missingRequired, mixStack, monthLabel, needOf, normHeader, notesOf, obsCols, obsGap, parseBandMap, parseTails, periodChoices,
  periodDate, periodLabel, pickBrand, pickFeed, previewGuess, reasonLabel, reasonRows, rebase100, sampleRows, scalePts, secId, stack100,
  suggestMap, suggestMemberMap, tickerText, toTails, yearsBefore, zipPoints,
} from "../src/functions/smf-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const near = (a: number | null | undefined, b: number, eps = 1e-9) => assert.ok(a != null && Math.abs(a - b) < eps, `${a} != ${b}`);

ok("tails: tab and region words (upper-cased by the command line), round trip", () => {
  assert.deepEqual(parseTails([]), { tab: null, region: null });
  assert.deepEqual(parseTails(["MIX"]), { tab: "MIX", region: null });
  assert.deepEqual(parseTails(["panels", "br"]), { tab: "PANELS", region: "BR" });
  assert.deepEqual(parseTails(["OBS"]), { tab: "OBSERVED", region: null });
  assert.deepEqual(parseTails(["COORTES"]), { tab: "COHORTS", region: null });
  assert.deepEqual(parseTails(["XYZ", "FEEDS", "MIX"]), { tab: "FEEDS", region: null });
  assert.deepEqual(toTails({ tab: "PANELS", region: "BR" }), ["PANELS", "BR"]);
  assert.deepEqual(toTails({ tab: "MIX", region: "BR" }), ["MIX"]);          // the region only matters on Panels
  assert.deepEqual(parseTails(toTails({ tab: "PANELS", region: "US" })), { tab: "PANELS", region: "US" });
});

ok("labels: [pt, en], {pt, en}, text; notes deduplicated", () => {
  assert.equal(labelOf(["Varejo", "Retail"], "pt"), "Varejo");
  assert.equal(labelOf(["Varejo", "Retail"], "en"), "Retail");
  assert.equal(labelOf({ pt: "Cartão", en: "Card" }, "en"), "Card");
  assert.equal(labelOf({ pt: "Só pt" }, "en"), "Só pt");
  assert.equal(labelOf("plain", "pt"), "plain");
  assert.equal(labelOf(null, "pt"), "");
  assert.deepEqual(notesOf([{ pt: "a", en: "A" }, "b", { pt: "a", en: "A" }, ""], "en"), ["A", "b"]);
  assert.deepEqual(notesOf({ pt: "uma", en: "one" }, "pt"), ["uma"]);
  assert.deepEqual(notesOf(undefined, "pt"), []);
});

ok("heatmap scale: 90th percentile of |y/y| rounded up to a readable step", () => {
  assert.equal(heatScale([]), 0.05);
  assert.equal(heatScale([null, undefined, "x"]), 0.05);
  assert.equal(heatScale([0.01, -0.02, 0.025, 0.04, -0.06]), 0.08);     // p90 of 5 values = the largest (0.06)
  const many = [...Array.from({ length: 19 }, (_, i) => (i - 9) / 1000), 0.9];  // one outlier among small values
  assert.equal(heatScale(many), 0.01);                                     // p90 = 0.009 -> 1 %, the outlier is ignored
  assert.equal(heatScale([0.3, 0.4]), 0.5);
  assert.equal(heatScale([0.2]), 0.2);
});

ok("heatmap buckets: neutral band, steps, sign, clamp, missing", () => {
  assert.equal(heatBucket(null, 0.08), null);
  assert.equal(heatBucket(Number.NaN, 0.08), null);
  assert.equal(heatBucket(0.009, 0.08), 0);       // inside ±1 % (scale / 8)
  assert.equal(heatBucket(-0.0099, 0.08), 0);
  assert.equal(heatBucket(0.012, 0.08), 1);
  assert.equal(heatBucket(0.02, 0.08), 1);        // the bucket's upper edge is inclusive
  assert.equal(heatBucket(0.021, 0.08), 2);
  assert.equal(heatBucket(-0.05, 0.08), -3);
  assert.equal(heatBucket(0.08, 0.08), 4);
  assert.equal(heatBucket(0.5, 0.08), 4);         // beyond the scale: the last bucket
  assert.equal(heatBucket(-0.5, 0.08), -4);
  assert.equal(heatBucket(0.03, 0), 3);           // a bad scale falls back to 5 %
});

ok("heatmap legend ranges are contiguous and symmetric", () => {
  const r = heatRanges(0.08);
  assert.equal(r.length, 9);
  assert.deepEqual(r.map((x) => x.b), [-4, -3, -2, -1, 0, 1, 2, 3, 4]);
  near(r[4].lo, -0.01); near(r[4].hi, 0.01);
  near(r[5].lo, 0.01); near(r[5].hi, 0.02);
  near(r[8].lo, 0.06); assert.equal(r[8].hi, Infinity);
  assert.equal(r[0].lo, -Infinity); near(r[0].hi, -0.06);
  for (let i = 1; i < r.length; i++) near(r[i].lo, r[i - 1].hi);
  for (const x of r) assert.equal(heatBucket((Number.isFinite(x.hi) ? x.hi : x.lo + 0.05) - 1e-6, 0.08), x.b);
});

ok("latest y/y of a heatmap row: its own latest, else the last value", () => {
  assert.equal(latestOf({ latest: 0.031, yoy: [0.01, 0.02] }), 0.031);
  assert.equal(latestOf({ latest: { value: -0.02, date: "2026-10-31" } }), -0.02);
  assert.equal(latestOf({ latest: null, yoy: [0.01, 0.02, null] }), 0.02);
  assert.equal(latestOf({ yoy: [] }), null);
});

ok("stack100: shares of the positive total; negatives count as 0; missing stays null; empty column null", () => {
  assert.deepEqual(stack100([[1, 0, null], [3, -2, null]], 3), [[25, null, null], [75, null, null]]);   // columns 2 and 3 hold nothing
  assert.deepEqual(stack100([[1, 2], [-1, 2]], 2), [[100, 50], [0, 50]]);
  assert.deepEqual(stack100([[2, 1], [2, null], [4, 3]], 2), [[25, 25], [25, null], [50, 75]]);
  assert.deepEqual(stack100([], 2), []);
});

ok("mix: plan shares of all sign-ups plus unclassified and ambiguous shares make 100 %", () => {
  const parts = mixStack({
    plans: [{ plan: "Standard", shares: [0.5, 0.4], n: [50, 40] }, { plan: "Premium", shares: [0.3, 0.3], n: [30, 30] }],
    ambiguous: [0.05, 0.1], unclassified: [0.15, 0.2], n_new: [100, 100],
  }, 2);
  assert.deepEqual(parts.map((p) => [p.key, p.kind]), [["Standard", "plan"], ["Premium", "plan"], ["ambiguous", "ambiguous"], ["unclassified", "unclassified"]]);
  near(parts[0].pct[0], 50); near(parts[1].pct[1], 30); near(parts[2].pct[1], 10); near(parts[3].pct[0], 15);
  for (let i = 0; i < 2; i++) near(parts.reduce((s, p) => s + (p.pct[i] ?? 0), 0), 100);
  assert.deepEqual(parts[0].n, [50, 40]);           // counts given
  assert.deepEqual(parts[3].n, [15, 20]);           // from the share of n_new
});

ok("mix: shares of the classified sign-ups only are scaled to what unclassified / ambiguous leave", () => {
  const parts = mixStack({ plans: [{ plan: "A", shares: [0.6] }, { plan: "B", shares: [0.4] }], unclassified: [0.2], n_new: [200] }, 1);
  near(parts[0].pct[0], 48); near(parts[1].pct[0], 32); near(parts[2].pct[0], 20);
  assert.deepEqual(parts.map((p) => p.n[0]), [96, 64, 40]);
});

ok("mix: unclassified counts beside plan shares become shares of n_new; plan counts alone work too", () => {
  const a = mixStack({ plans: [{ plan: "A", shares: [0.7] }], unclassified: [30], n_new: [100] }, 1);
  near(a[0].pct[0], 70); near(a[1].pct[0], 30); assert.equal(a[1].n[0], 30);
  const b = mixStack({ plans: [{ plan: "A", n: [30] }, { plan: "B", n: [10] }], unclassified: [10] }, 1);
  near(b[0].pct[0], 60); near(b[1].pct[0], 20); near(b[2].pct[0], 20);
});

ok("mix: empty side parts are left out, unnamed plans get a name, a quarter with nothing is null", () => {
  const p = mixStack({ plans: [{ shares: [0.5, null] }, { plan: ["Básico", "Basic"], shares: [0.5, null] }], unclassified: [0, null], ambiguous: null }, 2);
  assert.deepEqual(p.map((x) => x.key), ["Plan 1", "Basic"]);
  assert.deepEqual(mixStack({ plans: [{ shares: [1] }, { plan: ["Básico", "Basic"], shares: [0] }] }, 1, "pt").map((x) => x.key), ["Plano 1", "Básico"]);
  assert.deepEqual(p[0].pct, [50, null]);
  assert.deepEqual(mixStack({}, 3), []);
});

ok("headers normalise (camelCase, accents, punctuation)", () => {
  assert.equal(normHeader("Transaction Date"), "transaction_date");
  assert.equal(normHeader("txnDate"), "txn_date");
  assert.equal(normHeader("  Member-ID "), "member_id");
  assert.equal(normHeader("Preço (R$)"), "preco_r");
});

ok("column map: worker suggestions first, then exact names, then aliases; never a column twice", () => {
  const cols = ["Member ID", "Date", "Posted Date", "Amount USD", "Currency", "Merchant Name", "Brand", "Zip3", "source", "income"];
  const m = suggestMap(cols, "txn");
  assert.equal(m.panel_member_id, "Member ID");
  assert.equal(m.txn_date, "Date");
  assert.equal(m.posted_date, "Posted Date");
  assert.equal(m.amount, "Amount USD");
  assert.equal(m.currency, "Currency");
  assert.equal(m.merchant_raw, "Merchant Name");
  assert.equal(m.merchant_brand, "Brand");
  assert.equal(m.member_zip3, "Zip3");
  assert.equal(m.source, "source");
  assert.equal(m.income_band, "income");
  assert.equal(new Set(Object.values(m)).size, Object.values(m).length);
  // the worker's choice wins; a suggestion naming a missing column or another kind's field is ignored
  const w = suggestMap(cols, "txn", { txn_date: "Posted Date", metric: "Brand", amount: "nope" });
  assert.equal(w.txn_date, "Posted Date");
  assert.equal(w.posted_date, undefined);           // its column is taken
  assert.equal(w.amount, "Amount USD");
  assert.equal(w.metric, undefined);
  assert.deepEqual(missingRequired(m, "txn"), []);
  // what smfeeds.import_feed requires: member, date, amount and a merchant column (raw or brand); source and currency
  // are optional there (the currency comes from the manifest, USD by default)
  assert.deepEqual(missingRequired({ amount: "x" }, "txn"), ["panel_member_id", "txn_date", "merchant_raw | merchant_brand"]);
  assert.deepEqual(missingRequired({ panel_member_id: "a", txn_date: "b", amount: "c", merchant_brand: "d" }, "txn"), []);
  assert.deepEqual(missingFields({ amount: "x" }, "txn"), ["panel_member_id", "txn_date", "merchant_raw", "merchant_brand"]);
});

ok("import needs: alone, as alternatives, or met by a manifest option", () => {
  assert.equal(needOf("amount", "txn"), "req");
  assert.equal(needOf("merchant_brand", "txn"), "alt");
  assert.equal(needOf("currency", "txn"), "");
  assert.equal(needOf("period_type", "agg"), "alt");       // a column or manifest.period_type
  assert.equal(needOf("sales", "agg"), "alt");
  assert.equal(needOf("entity_name", "agg"), "req");
  assert.equal(needOf("period_end", "agg"), "alt");        // a "week ending" file: the worker derives the start
  assert.deepEqual(missingRequired({ period_end: "w", entity_name: "e", sales: "s" }, "agg", { period_type: "W" }), []);
  assert.deepEqual(missingRequired({ entity_name: "e", sales: "s" }, "agg", { period_type: "W" }), ["period_start | period_end"]);
  for (const k of ["txn", "agg"] as const) {
    for (const x of CANON[k]) assert.equal(x.required, needOf(x.field, k) === "req", `${k}.${x.field}: required flag and NEEDS disagree`);
    for (const n of NEEDS[k]) for (const fs of n.any) for (const x of fs) assert.ok(CANON[k].some((c) => c.field === x), `${k}: need ${n.label} names ${x}`);
  }
  // wide aggregates: one column per metric instead of metric + value; the period type may come from the manifest
  const wide = { period_start: "week", entity_name: "brand", sales: "spend", transactions: "txns" };
  assert.deepEqual(missingRequired(wide, "agg"), ["period_type"]);
  assert.deepEqual(missingRequired(wide, "agg", { period_type: "W" }), []);
  assert.deepEqual(missingRequired({ period_start: "p", entity_name: "e", metric: "m", period_type: "t" }, "agg"), ["metric + value | <metric column>"]);
  assert.deepEqual(guessKind(["Brand", "Period Start", "Period Type", "Sales", "Transactions", "Customers"]), "agg");
  assert.deepEqual(suggestMap(["Brand", "Week Ending", "Spend", "Trans Count", "Shoppers"], "agg"),
    { entity_name: "Brand", period_end: "Week Ending", sales: "Spend", transactions: "Trans Count", customers: "Shoppers" });
});

ok("column map sent to the worker: known fields with a column only", () => {
  assert.deepEqual(cleanMap({ amount: "Amt", bogus: "X", txn_date: "", ticker: null }, "txn"), { amount: "Amt" });
  assert.deepEqual(cleanMap({ amount: "Amt", weight: "W" }, "txn", ["amount"]), { amount: "Amt" });   // the preview's list wins
  assert.deepEqual(cleanMap({ sales: "S" }, "agg", []), { sales: "S" });                               // an empty list: CANON
});

ok("income band map typed as text", () => {
  assert.deepEqual(parseBandMap("low: 0-50000; middle: 50000-125000; high: 125000+"),
    { low: [0, 50000], middle: [50000, 125000], high: [125000, null] });
  assert.deepEqual(parseBandMap("<50k = <50k\n50-125k: 50k–125k\nrich = >125k"), { "<50k": [null, 50000], "50-125k": [50000, 125000], rich: [125000, null] });
  assert.deepEqual(parseBandMap("a: $40,000 to $80,000"), { a: [40000, 80000] });
  assert.deepEqual(parseBandMap("x: >=125k; y: <= 40k; z: 1.5m+"), { x: [125000, null], y: [null, 40000], z: [1500000, null] });
  assert.deepEqual(parseBandMap("  "), {});
  assert.equal(parseBandMap("low 0-50000"), null);            // no label separator
  assert.equal(parseBandMap("low: lots"), null);
  assert.equal(parseBandMap("low: 9-1"), null);               // max below min
});

ok("column map for vendor aggregates and the kind guess", () => {
  const cols = ["source", "freq", "period_start", "period_end", "entity_type", "entity_name", "ticker", "metric", "value", "income_band"];
  const m = suggestMap(cols, "agg");
  assert.equal(m.period_type, "freq");
  assert.equal(m.value, "value");
  assert.deepEqual(missingRequired(m, "agg"), []);
  assert.equal(guessKind(cols), "agg");
  assert.equal(guessKind(["member_id", "date", "amount", "merchant", "currency"]), "txn");
  assert.equal(guessKind([]), "txn");
  for (const k of ["txn", "agg"] as const) {
    const fields = CANON[k].map((x) => x.field);
    assert.equal(new Set(fields).size, fields.length, `${k}: duplicate field`);
    for (const x of CANON[k]) for (const a of x.alias) assert.equal(normHeader(a), a, `${k}.${x.field}: alias ${a} is not normalised`);
  }
});

ok("preview rows: arrays or objects, in column order, as text", () => {
  assert.deepEqual(sampleRows(["a", "b"], [[1, null], { b: "x", a: 2 }, "junk"]), [["1", ""], ["2", "x"]]);
  assert.deepEqual(sampleRows(["a"], null), []);
});

ok("import report reasons: counts, examples or a list, most frequent first", () => {
  assert.deepEqual(reasonRows({ bad_date: 3, missing_amount: 10 }).map((r) => [r.reason, r.count]), [["missing_amount", 10], ["bad_date", 3]]);
  const ex = reasonRows({ bad_currency: ["row 4: XYZ", "row 9: ABC"] });
  assert.equal(ex[0].count, 2);
  assert.match(ex[0].detail, /row 4/);
  assert.deepEqual(reasonRows([{ reason: "dup", count: 2 }, "other"]).map((r) => r.reason), ["dup", "other"]);
  assert.deepEqual(reasonRows(null), []);
  // smfeeds: {code: count} plus {code: [file line numbers]}
  const sm = reasonRows({ bad_date: 2, zero_amount: 7 }, { bad_date: [3, 18], zero_amount: [4, 5, 6, 9, 11, 12] });
  assert.deepEqual(sm.map((r) => [r.reason, r.count, r.detail]), [["zero_amount", 7, "4, 5, 6, 9, 11"], ["bad_date", 2, "3, 18"]]);
  assert.equal(reasonLabel("bad_date", "en"), "unreadable date");
  assert.equal(reasonLabel("zero_amount", "pt"), "valor zero");
  assert.equal(reasonLabel("something_new", "en"), "something_new");
});

ok("months and periods read by frequency in both languages", () => {
  assert.equal(monthLabel("2026-09", "en"), "Sep 26");
  assert.equal(monthLabel("2026-09", "pt"), "set/26");
  assert.equal(monthLabel("garbage", "en"), "garbage");
  assert.equal(periodLabel({ start: "2025-07-01", end: "2025-09-30", label: "2025-Q3" }, "Q", "en"), "3Q25");
  assert.equal(periodLabel({ end: "2025-09-30" }, "Q", "pt"), "3T25");
  assert.equal(periodLabel({ end: "2025-09-30" }, "M", "pt"), "set/25");
  assert.equal(periodLabel({ end: "2025-09-07" }, "W", "en"), "2025-09-07");
  assert.equal(periodLabel({ end: "2025-09-07" }, "W", "pt"), "07/09/25");
  assert.equal(periodLabel({ label: "FY25 wk 3" }, "W", "en"), "FY25 wk 3");
  assert.equal(periodLabel("2025Q1", "Q", "en"), "1Q25");
  assert.equal(periodLabel(null, "Q", "en"), "—");
});

ok("period dates: end first, months and quarters to their last day", () => {
  assert.equal(periodDate({ start: "2025-07-01", end: "2025-09-30" }), "2025-09-30");
  assert.equal(periodDate({ start: "2025-07-01" }), "2025-07-01");
  assert.equal(periodDate({ label: "2024 Q4" }), "2024-12-31");
  assert.equal(periodDate("2024-02"), "2024-02-29");
  assert.equal(periodDate("2025-Q1"), "2025-03-31");
  assert.equal(periodDate("Q2 2025"), "2025-06-30");
  assert.equal(periodDate("3Q25"), "2025-09-30");
  assert.equal(periodDate("2025-13"), null);
  assert.equal(periodDate("2025-09-30T12:00:00Z"), "2025-09-30");
  assert.equal(periodDate(42), null);
});

ok("chart points: ISO dates ascending and unique, gaps as null, junk dropped", () => {
  assert.deepEqual(cleanPoints([["2025-03-31", 2], ["2025-01-31", 1], ["2025-03-31", 3], ["bad", 9], ["2025-02-28", "x"], null]),
    [["2025-01-31", 1], ["2025-02-28", null], ["2025-03-31", 3]]);
  assert.deepEqual(cleanPoints("nope"), []);
  assert.deepEqual(zipPoints([{ end: "2025-06-30" }, { end: "2025-03-31" }, "2025Q3"], [0.1, null, 0.2]),
    [["2025-03-31", null], ["2025-06-30", 0.1], ["2025-09-30", 0.2]]);
  assert.deepEqual(scalePts([["2025-01-31", 0.05], ["2025-02-28", null]], 100), [["2025-01-31", 5], ["2025-02-28", null]]);
});

ok("rebase, last value, windows", () => {
  assert.deepEqual(rebase100([["a", null], ["b", 50], ["c", 75]]), [["a", null], ["b", 100], ["c", 150]]);
  assert.deepEqual(rebase100([["a", -1], ["b", 0]]), [["a", null], ["b", null]]);
  assert.deepEqual(lastValue([["a", 1], ["b", null]]), { date: "a", value: 1 });
  assert.equal(lastValue([]), null);
  assert.equal(yearsBefore("2026-06-30", 5), "2021-06-30");
  assert.equal(yearsBefore("bad", 5), "0000-01-01");
  assert.deepEqual(fromDate([["2020-01-31", 1], ["2024-01-31", 2]], "2021-01-01"), [["2024-01-31", 2]]);
});

ok("tickers of a panel as security ids", () => {
  assert.equal(secId("WMT", "US"), "WMT.US");
  assert.equal(secId("wmt.us", "US"), "WMT.US");
  assert.equal(secId("WMT US", "BR"), "WMT.US");
  assert.equal(secId("MGLU3", "US"), "MGLU3");
  assert.equal(secId("MGLU3", "BR"), "MGLU3");
  assert.equal(secId("BRK-B", "US"), "BRK-B.US");
  assert.equal(secId("", "US"), "");
  assert.equal(tickerText("WMT.US"), "WMT");
  assert.equal(tickerText("MGLU3"), "MGLU3");
});

ok("default chart panels: the card nowcasts first", () => {
  assert.deepEqual(defaultPanels(["US.FRED.RSXFS", "US.CARTS.W", "US.FRED.RSFSDP", "US.VISA.SMI"]), ["US.CARTS.W", "US.VISA.SMI", "US.FRED.RSXFS"]);
  assert.deepEqual(defaultPanels(["BR.STONE.TOTAL", "BR.PMC.1"], 3), ["BR.STONE.TOTAL", "BR.PMC.1"]);
  assert.deepEqual(defaultPanels([]), []);
});

ok("feed and brand choice: saved, preferred (Netflix on the mix), biggest", () => {
  const feeds = [{ id: "demo", synthetic: true, rows: 900 }, { id: "f2", synthetic: false, rows: 0 }, { id: "f3", synthetic: false, rows: 10 }];
  assert.equal(pickFeed(feeds, "f2")?.id, "f2");
  assert.equal(pickFeed(feeds, "gone")?.id, "f3");
  assert.equal(pickFeed([feeds[0]], null)?.id, "demo");
  assert.equal(pickFeed([], null), null);
  const brands = [{ brand: "Walmart", sales: 900 }, { brand: "Netflix", sales: 100 }, { brand: "Target", sales: 50 }];
  assert.equal(pickBrand(brands, "Target"), "Target");
  assert.equal(pickBrand(brands, "Gone", /netflix/i), "Netflix");
  assert.equal(pickBrand(brands, null), "Walmart");
  assert.equal(pickBrand([{ brand: "A", rows: 1 }, { brand: "B", rows: 5 }], null), "B");
  assert.equal(pickBrand([], null), null);
});

ok("cohort keys as labels", () => {
  assert.equal(cohortLabel("high", "en"), "High income");
  assert.equal(cohortLabel("LOW", "pt"), "Renda baixa");
  assert.equal(cohortLabel("in_store", "en"), "In-store");
  assert.equal(cohortLabel("returning", "pt"), "Recorrentes");
  assert.equal(cohortLabel("<50k", "en"), "<50k");
  assert.equal(cohortLabel(null, "en"), "—");
});

ok("an aggregates feed: no product mix, cohorts without members or the per-member normalisation", () => {
  // review ui#5: on a panel_agg feed the Mix tab asked for plan prices (the worker refuses the mix there) and the
  // Cohorts tab promised sales per 1,000 active members over empty member columns
  assert.equal(isAgg({ id: "f1", kind: "agg" }), true);
  assert.equal(isAgg({ id: "demo", kind: "txn", synthetic: true }), false);
  assert.equal(isAgg({ id: "old" }), false);                                   // feeds made before kinds: transactions
  assert.equal(isAgg(null), false);
  assert.equal(isAgg("agg"), false);
  // what smfeeds.cohorts answers for an aggregates feed: the vendor's sales y/y, members null, sales_norm only when
  // the vendor delivered every row panel-normalised
  const aggSer = [{ cohort: "high", yoy: [null, 4.1], sales_norm: null, members: null },
    { cohort: "low", yoy: [null, -2], sales_norm: null, members: null }];
  assert.deepEqual(cohortCols({ kind: "agg" }, aggSer), { agg: true, norm: false, members: false });
  const vendorNorm = [{ cohort: "high", yoy: [null, 4.1], sales_norm: [10.5, 11], members: null }];
  assert.deepEqual(cohortCols({ kind: "agg" }, vendorNorm), { agg: true, norm: true, members: false });
  // a transaction feed keeps its three columns per cohort
  const txnSer = [{ cohort: "high", yoy: [null, 3], sales_norm: [120, 124], members: [800, 810] },
    { cohort: "low", yoy: [null, 1], sales_norm: [null, null], members: [null, 0] }];
  assert.deepEqual(cohortCols({ kind: "txn" }, txnSer), { agg: false, norm: true, members: true });
  // all-null or junk columns count as empty
  assert.deepEqual(cohortCols({ kind: "txn" }, [{ sales_norm: [null, "x"], members: [] }]), { agg: false, norm: false, members: false });
  assert.deepEqual(cohortCols(undefined, []), { agg: false, norm: false, members: false });
});

ok("the import form starts Dates and Decimal from what the preview read (re-review F10)", () => {
  // a pt-BR file ("56.789,50", "1.234", "1.150"): Decimal started on automatic whatever the preview said, and the
  // worker read "1.234" as 1.234 (transactions and customers 1000x too small); the preview's decimal_guess is now
  // pre-selected, as date_format_guess already was
  assert.deepEqual(previewGuess({ date_format_guess: "DD/MM/YYYY", decimal_guess: "," }), { date: "DD/MM/YYYY", decimal: "," });
  assert.deepEqual(previewGuess({ date_format_guess: "MM/DD/YYYY", decimal_guess: "." }), { date: "MM/DD/YYYY", decimal: "." });
  assert.deepEqual(previewGuess({ date_format_guess: null, decimal_guess: null }), { date: "", decimal: "" });          // automatic
  assert.deepEqual(previewGuess({ date_format_guess: "YYYY-MM-DD", decimal_guess: ";" }), { date: "", decimal: "" });  // not a guess the options take
  assert.deepEqual(previewGuess({ columns: ["a"] }), { date: "", decimal: "" });                                       // a worker without the guesses
  assert.deepEqual(previewGuess(null), { date: "", decimal: "" });
  assert.deepEqual(previewGuess([","]), { date: "", decimal: "" });
});

ok("Observed and Cohorts offer an aggregates feed's own periods, W included (re-review F13)", () => {
  // a weekly vendor feed: Cohorts offered only M and Q, from Q, and both came back empty ("needs more than a year")
  const weekly = { id: 3, kind: "agg", period_types: ["W"] };
  assert.deepEqual(periodChoices(weekly, "cohorts", null), { periods: ["W"], period: "W" });
  assert.deepEqual(periodChoices(weekly, "observed", "M"), { periods: ["W"], period: "W" });
  // a monthly feed opened on Q: empty until the user found M
  assert.deepEqual(periodChoices({ kind: "agg", period_types: ["M"] }, "cohorts", undefined), { periods: ["M"], period: "M" });
  // several types: the saved choice when offered, else the first of Q / M / W; the list is cleaned
  const two = { kind: "agg", period_types: ["w", "M", "M", "x", null] };
  assert.deepEqual(feedPeriodTypes(two), ["W", "M"]);
  assert.deepEqual(periodChoices(two, "cohorts", "W"), { periods: ["W", "M"], period: "W" });
  assert.deepEqual(periodChoices(two, "cohorts", "Q"), { periods: ["W", "M"], period: "M" });
  assert.equal(periodChoices({ kind: "agg", period_types: ["W", "M", "Q"] }, "observed", null).period, "Q");
  // daily rows: both Observed and Cohorts sum them into weeks, months and quarters (C2 / C3)
  assert.deepEqual(periodChoices({ kind: "agg", period_types: ["D"] }, "observed", null), { periods: ["W", "M", "Q"], period: "Q" });
  assert.deepEqual(periodChoices({ kind: "agg", period_types: ["D"] }, "cohorts", null), { periods: ["W", "M", "Q"], period: "Q" });
  assert.deepEqual(periodChoices({ kind: "agg", period_types: ["D"] }, "cohorts", "W"), { periods: ["W", "M", "Q"], period: "W" });
  assert.deepEqual(periodChoices({ kind: "agg", period_types: ["D", "M"] }, "cohorts", null), { periods: ["W", "M", "Q"], period: "Q" });
  assert.deepEqual(periodChoices({ kind: "agg", period_types: ["D", "M"] }, "observed", "M"), { periods: ["W", "M", "Q"], period: "M" });
  // transaction feeds, and a feed row without the list (an older worker), keep today's choices
  for (const fd of [{ kind: "txn", period_types: ["W"] }, { kind: "agg" }, { kind: "agg", period_types: [] }, { kind: "agg", period_types: "W" }, null]) {
    assert.deepEqual(periodChoices(fd, "observed", null), { periods: ["W", "M", "Q"], period: "M" });
    assert.deepEqual(periodChoices(fd, "observed", "w"), { periods: ["W", "M", "Q"], period: "W" });
    assert.deepEqual(periodChoices(fd, "cohorts", "W"), { periods: ["M", "Q"], period: "Q" });
    assert.deepEqual(periodChoices(fd, "cohorts", "M"), { periods: ["M", "Q"], period: "M" });
  }
  assert.deepEqual(feedPeriodTypes({ kind: "txn" }), []);
  // an empty Cohorts chart says why: no cohort rows for the period, not "more than a year"
  assert.equal(cohortGap([]), "none");
  assert.equal(cohortGap([{ sales: [null, null], sales_norm: [null, null] }]), "none");
  assert.equal(cohortGap([{ sales: [10, 11], sales_norm: null }]), "short");
  assert.equal(cohortGap([{ sales_norm: [1.5] }]), "short");
});

ok("Observed on an aggregates feed: members and sales per 1k members only when the answer has them (re-review F26)", () => {
  // smfeeds.observed for a quarterly aggregates feed: 12 periods, sales and 8 y/y, members and sales_norm all null
  const nulls = Array.from({ length: 12 }, () => null);
  const agg = { metrics: { sales: nulls.map((_, i) => 100 + i), members: nulls, sales_norm: nulls },
    yoy: { sales: nulls.map((_, i) => (i >= 4 ? 0.1 : null)), members: nulls, sales_norm: nulls }, breakout: null };
  assert.deepEqual(obsCols({ kind: "agg" }, agg), { agg: true, norm: false, members: false });
  // a vendor that delivers panel-normalised sales keeps that chip; a breakout group's values count too
  assert.deepEqual(obsCols({ kind: "agg" }, { metrics: { sales_norm: [null, 12.5] } }), { agg: true, norm: true, members: false });
  assert.deepEqual(obsCols({ kind: "agg" }, { metrics: {}, breakout: { groups: [{ key: "high", metrics: {}, yoy: { members: [0.02] } }] } }),
    { agg: true, norm: false, members: true });
  // a transaction feed keeps everything, values or not
  assert.deepEqual(obsCols({ kind: "txn" }, agg), { agg: false, norm: true, members: true });
  assert.deepEqual(obsCols(undefined, {}), { agg: false, norm: true, members: true });
  // an empty y/y chart: values but no y/y = less than a year; no value at all = the feed does not deliver the metric
  assert.equal(obsGap(agg, "sales"), "short");
  assert.equal(obsGap(agg, "transactions"), "none");
  assert.equal(obsGap({ metrics: {}, breakout: { groups: [{ metrics: { transactions: [3] } }] } }, "transactions"), "short");
  assert.equal(hasValues(agg, "sales", "yoy"), true);
  assert.equal(hasValues(agg, "sales_norm"), false);
  assert.equal(hasValues({ metrics: { sales: [Number.NaN, "1"] } }, "sales"), false);
  assert.equal(hasValues(null, "sales"), false);
});

ok("the import's optional member file: column map, required id, request parts (re-review F1 suggestion)", () => {
  // the worker's MEMBER_FIELDS, in its order; only the id is required
  assert.deepEqual(MEMBER_CANON.map((x) => x.field), ["panel_member_id", "first_seen", "last_seen", "income_band", "income_min", "income_max",
    "age_band", "member_state", "member_zip3", "weight"]);
  assert.deepEqual(MEMBER_CANON.filter((x) => x.required).map((x) => x.field), ["panel_member_id"]);
  for (const x of MEMBER_CANON) for (const a of x.alias) assert.equal(normHeader(a), a, `member.${x.field}: alias ${a} is not normalised`);
  const cols = ["Panelist ID", "Join Date", "Last Date", "Income", "State", "Zip"];
  assert.deepEqual(suggestMemberMap(cols), { panel_member_id: "Panelist ID", first_seen: "Join Date", last_seen: "Last Date", income_band: "Income",
    member_state: "State", member_zip3: "Zip" });
  assert.equal(suggestMemberMap(cols, { first_seen: "Last Date", amount: "Zip" }).first_seen, "Last Date");   // the worker's suggested_members win
  assert.equal(suggestMemberMap(cols, { amount: "Zip" }).amount, undefined);                                   // not a member field
  assert.deepEqual(memberMap({ panel_member_id: "Panelist ID", bogus: "Zip", weight: "" }), { column_map: { panel_member_id: "Panelist ID" }, missing: [] });
  assert.deepEqual(memberMap({ first_seen: "Join Date" }).missing, ["panel_member_id"]);   // smfeeds._members_file refuses it
  assert.deepEqual(memberMap({ panel_member_id: "a", weight: "w" }, ["panel_member_id"]).column_map, { panel_member_id: "a" });   // the preview's fields.member
  // the request: members_path + members_column_map on a transaction feed; the top-level delimiter (the one the worker
  // reads the member file with) only when both files share it; the main file then reads manifest.delimiter
  const m = { path: " C:\\data\\members.csv ", map: { panel_member_id: "Panelist ID", first_seen: "Join Date", nope: "x" }, delimiter: ";" };
  const sent = { members_path: "C:\\data\\members.csv", members_column_map: { panel_member_id: "Panelist ID", first_seen: "Join Date" } };
  assert.deepEqual(importParts("txn", ";", m), { delimiter: ";", ...sent });
  assert.deepEqual(importParts("txn", ",", m), sent);
  assert.deepEqual(importParts("txn", ",", null), { delimiter: "," });       // no member file: as before
  assert.deepEqual(importParts("agg", ";", m), { delimiter: ";" });          // aggregates: no member file
  assert.deepEqual(importParts("txn", "", null), {});
  assert.deepEqual(importParts("txn", ",", { ...m, path: "  " }), { delimiter: "," });
});

ok("periodChoices per brand on mixed aggregates feeds, preference fallback, and daily-only on Cohorts (round-3 ui-1, C3)", () => {
  const mixed = {
    id: 7, kind: "agg", period_types: ["W", "M"],
    brands: [
      { brand: "Alpha", ticker: "A.US", rows: 36, period_types: ["M"] },
      { brand: "Beta", ticker: "B.US", rows: 156, period_types: ["W"] },
    ],
  };
  // brand row from /api/smf/brands (with period_types) wins over feed-level ["W", "M"] on both Observed and Cohorts
  const alphaRow = { brand: "Alpha", period_types: ["M"] };
  const betaRow = { brand: "Beta", period_types: ["W"] };
  assert.deepEqual(feedPeriodTypes(mixed, betaRow), ["W"]);
  assert.deepEqual(periodChoices(mixed, "observed", null, betaRow), { periods: ["W"], period: "W" });
  assert.deepEqual(periodChoices(mixed, "cohorts", null, betaRow), { periods: ["W"], period: "W" });
  assert.deepEqual(periodChoices(mixed, "observed", null, alphaRow), { periods: ["M"], period: "M" });
  assert.deepEqual(periodChoices(mixed, "cohorts", null, alphaRow), { periods: ["M"], period: "M" });
  // brand matched in feed.brands[] (by name or when the /api/smf/brands row lacks period_types)
  assert.deepEqual(feedPeriodTypes(mixed, "Beta"), ["W"]);
  assert.deepEqual(periodChoices(mixed, "observed", null, "Beta"), { periods: ["W"], period: "W" });
  assert.deepEqual(periodChoices(mixed, "cohorts", null, { brand: "Beta" }), { periods: ["W"], period: "W" });
  // saved period preference the selected brand lacks falls back to that brand's default without mutating the preference
  const savedPref = "W";
  assert.deepEqual(periodChoices(mixed, "observed", savedPref, alphaRow), { periods: ["M"], period: "M" });
  assert.deepEqual(periodChoices(mixed, "cohorts", savedPref, alphaRow), { periods: ["M"], period: "M" });
  assert.deepEqual(periodChoices(mixed, "observed", savedPref, betaRow), { periods: ["W"], period: "W" });
  assert.deepEqual(periodChoices(mixed, "cohorts", "M", betaRow), { periods: ["W"], period: "W" });
  // daily-only brand in a mixed feed: gets W / M / Q from Q on both Observed and Cohorts (no dailyOnly refusal)
  const mixedDaily = {
    id: 8, kind: "agg", period_types: ["D", "Q"],
    brands: [{ brand: "Quarterly", period_types: ["Q"] }, { brand: "DailyOnly", period_types: ["D"] }],
  };
  assert.deepEqual(periodChoices(mixedDaily, "cohorts", null, { brand: "DailyOnly", period_types: ["D"] }),
    { periods: ["W", "M", "Q"], period: "Q" });
  assert.deepEqual(periodChoices(mixedDaily, "cohorts", "W", { brand: "DailyOnly", period_types: ["D"] }),
    { periods: ["W", "M", "Q"], period: "W" });
  assert.deepEqual(periodChoices(mixedDaily, "observed", "M", { brand: "DailyOnly", period_types: ["D"] }),
    { periods: ["W", "M", "Q"], period: "M" });
  assert.deepEqual(periodChoices(mixedDaily, "cohorts", "W", { brand: "Quarterly", period_types: ["Q"] }),
    { periods: ["Q"], period: "Q" });
  // fallback to feed-level period_types when brand row has null / empty / absent period_types (older worker)
  const olderFeed = { id: 9, kind: "agg", period_types: ["W", "M"], brands: [{ brand: "Alpha" }] };
  assert.deepEqual(feedPeriodTypes(olderFeed, { brand: "Alpha", period_types: null }), ["W", "M"]);
  assert.deepEqual(periodChoices(olderFeed, "observed", null, { brand: "Alpha", period_types: [] }), { periods: ["W", "M"], period: "M" });
  assert.deepEqual(periodChoices(olderFeed, "cohorts", "W", { brand: "Alpha" }), { periods: ["W", "M"], period: "W" });
  // transaction feed ignores brand period_types
  assert.deepEqual(periodChoices({ kind: "txn", period_types: null }, "cohorts", "W", { brand: "X", period_types: ["W"] }),
    { periods: ["M", "Q"], period: "Q" });
});

ok("member preview date_format_guess: hint when automatic, warning on contradiction (round-3 ui-0)", () => {
  // no guess in member preview -> nothing shown
  assert.deepEqual(memberDateNote({ date_format_guess: null }, "", ""), { kind: "none", guess: "", expected: "" });
  assert.deepEqual(memberDateNote({ date_format_guess: "YYYY-MM-DD" }, "MM/DD/YYYY", ""), { kind: "none", guess: "", expected: "" });
  assert.deepEqual(memberDateNote(null, "DD/MM/YYYY", "DD/MM/YYYY"), { kind: "none", guess: "", expected: "" });
  // Dates automatic and main preview guess null -> hint only (pre-selects nothing)
  assert.deepEqual(memberDateNote({ date_format_guess: "DD/MM/YYYY" }, "", ""), { kind: "hint", guess: "DD/MM/YYYY", expected: "" });
  assert.deepEqual(memberDateNote({ date_format_guess: "MM/DD/YYYY" }, "", ""), { kind: "hint", guess: "MM/DD/YYYY", expected: "" });
  // Dates or main guess agrees with member guess -> hint (no conflict)
  assert.deepEqual(memberDateNote({ date_format_guess: "DD/MM/YYYY" }, "DD/MM/YYYY", ""), { kind: "hint", guess: "DD/MM/YYYY", expected: "DD/MM/YYYY" });
  assert.deepEqual(memberDateNote({ date_format_guess: "DD/MM/YYYY" }, "", "DD/MM/YYYY"), { kind: "hint", guess: "DD/MM/YYYY", expected: "DD/MM/YYYY" });
  // Dates set to the opposite order -> conflict warning
  assert.deepEqual(memberDateNote({ date_format_guess: "DD/MM/YYYY" }, "MM/DD/YYYY", ""), { kind: "conflict", guess: "DD/MM/YYYY", expected: "MM/DD/YYYY" });
  assert.deepEqual(memberDateNote({ date_format_guess: "MM/DD/YYYY" }, "DD/MM/YYYY", ""), { kind: "conflict", guess: "MM/DD/YYYY", expected: "DD/MM/YYYY" });
  // Dates automatic, but main preview's guess contradicts member guess -> conflict warning
  assert.deepEqual(memberDateNote({ date_format_guess: "DD/MM/YYYY" }, "", "MM/DD/YYYY"), { kind: "conflict", guess: "DD/MM/YYYY", expected: "MM/DD/YYYY" });
  assert.deepEqual(memberDateNote({ date_format_guess: "MM/DD/YYYY" }, "", "DD/MM/YYYY"), { kind: "conflict", guess: "MM/DD/YYYY", expected: "DD/MM/YYYY" });
  // Dates explicitly set to ISO while member file reads as slash dates -> conflict warning
  assert.deepEqual(memberDateNote({ date_format_guess: "DD/MM/YYYY" }, "YYYY-MM-DD", ""), { kind: "conflict", guess: "DD/MM/YYYY", expected: "YYYY-MM-DD" });
  // User overrides Dates to match member guess even if main guess differed -> hint (user's explicit Dates wins)
  assert.deepEqual(memberDateNote({ date_format_guess: "DD/MM/YYYY" }, "DD/MM/YYYY", "MM/DD/YYYY"), { kind: "hint", guess: "DD/MM/YYYY", expected: "DD/MM/YYYY" });
  // Also accepts a DateGuess string directly
  assert.deepEqual(memberDateNote("DD/MM/YYYY", "MM/DD/YYYY", ""), { kind: "conflict", guess: "DD/MM/YYYY", expected: "MM/DD/YYYY" });
  assert.deepEqual(memberDateNote("", "MM/DD/YYYY", ""), { kind: "none", guess: "", expected: "" });
});

console.log(`${n} passed`);
