import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DEFAULTS, MEASURES, PERIODS, barScale, barShare, basisText, compactPct, filterRows, fmtValue, parseTails, signed, sortRows, symOf, tailsOf,
} from "../src/functions/ntrd-core.ts";

test("tails: defaults, every token, lists and typed tickers; round trip without defaults", () => {
  assert.deepEqual(parseTails([]), { ...DEFAULTS, list: null, tickers: [] });
  const st = parseTails(["ssent", "NEG", "1D", "@W", "PETR4", "AAPL.US", "PETR4"]);
  assert.deepEqual(st, { measure: "ssent", side: "neg", period: "1d", list: "@W", tickers: ["PETR4", "AAPL.US"] });
  assert.deepEqual(tailsOf(st), ["@W", "PETR4", "AAPL.US", "SSENT", "NEG", "1D"]);
  assert.deepEqual(tailsOf(parseTails(["NSENT", "POS", "8H"])), []);
  for (const m of MEASURES) assert.equal(parseTails([m.tail]).measure, m.id);
  for (const p of PERIODS) assert.equal(parseTails([p.tail]).period, p.id);
  assert.equal(parseTails(["NONSENSE!"]).tickers.length, 0);
});

test("signed values per language, zero without a sign", () => {
  assert.equal(signed(0.71, 2, "en"), "+0.71");
  assert.equal(signed(-0.354, 2, "pt"), "-0,35");
  assert.equal(signed(0.001, 2, "en"), "0.00");
  assert.equal(signed(-0.001, 2, "en"), "0.00");
  assert.equal(signed(null, 2, "en"), "");
  assert.equal(signed(Number.NaN, 2, "en"), "");
});

test("AVAT and other percentages: compact k / M over 1000 %", () => {
  assert.equal(compactPct(0.8913, "en"), "+89.13%");
  assert.equal(compactPct(0.8913, "pt"), "+89,13%");
  assert.equal(compactPct(18.5, "en"), "+1.85k%");
  assert.equal(compactPct(24.2, "en"), "+2.42k%");
  assert.equal(compactPct(1711111, "en"), "+171.11M%");
  assert.equal(compactPct(-0.9999, "en"), "-99.99%");
  assert.equal(compactPct(0, "en"), "0.00%");
  assert.equal(compactPct(null, "en"), "");
});

test("the measure cell by kind", () => {
  assert.equal(fmtValue("score", 0.67, "en"), "+0.67");
  assert.equal(fmtValue("count", 1234, "pt"), "1.234");
  assert.equal(fmtValue("count", 7, "en"), "7");
  assert.equal(fmtValue("pct", 0.853, "en"), "+85.3%");
  assert.equal(fmtValue("pct", 12.4, "en"), "+1.24k%");
  assert.equal(fmtValue("pct", 51.828, "en"), "+5.18k%");
  assert.equal(fmtValue("pct", 0, "en"), "0.0%");
  assert.equal(fmtValue("pct", null, "en"), "");
});

test("bar share: left-anchored, scaled to the largest |value|, capped", () => {
  assert.equal(barShare(0.71, 0.71), 100);
  assert.ok(Math.abs(barShare(0.35, 0.71) - 49.3) < 0.1);
  assert.equal(barShare(-0.5, 1), 50);
  assert.equal(barShare(2, 1), 100);
  assert.equal(barShare(null, 1), 0);
  assert.equal(barShare(1, null), 0);
  assert.equal(barShare(1, 0), 0);
});

test("amber filter row: security words, headline words (accents ignored), minimum n", () => {
  const rows = [
    { ticker: "PETR4", name: "Petrobras PN", n: 5, headline: { title: "Petrobras aprova recompra de ações" } },
    { ticker: "NVDA.US", name: "NVIDIA Corp", n: 1, headline: { title: "Nvidia climbs" } },
    { ticker: "ABEV3", name: null, n: null, headline: null },
  ];
  assert.deepEqual(filterRows(rows, { sec: "petro", summary: "", minN: 0 }).map((r) => r.ticker), ["PETR4"]);
  assert.deepEqual(filterRows(rows, { sec: "", summary: "acoes", minN: 0 }).map((r) => r.ticker), ["PETR4"]);
  assert.deepEqual(filterRows(rows, { sec: "", summary: "", minN: 2 }).map((r) => r.ticker), ["PETR4"]);
  assert.equal(filterRows(rows, { sec: "", summary: "", minN: 0 }).length, 3);
  assert.deepEqual(filterRows(rows, { sec: "nvda", summary: "", minN: 0 }).map((r) => r.ticker), ["NVDA.US"]);
});

test("basis texts, symbols and local sort (missing values last)", () => {
  assert.match(basisText("8h", "en"), /8 h ago/);
  assert.match(basisText("60m", "pt"), /60 min/);
  assert.equal(basisText("nope", "en"), "");
  assert.equal(symOf("NVDA.US"), "NVDA");
  assert.equal(symOf("PETR4"), "PETR4");
  const rows = [{ k: 2 }, { k: null }, { k: 5 }, { k: 1 }];
  assert.deepEqual(sortRows(rows, (r) => r.k, -1).map((r) => r.k), [5, 2, 1, null]);
  assert.deepEqual(sortRows(rows, (r) => r.k, 1).map((r) => r.k), [1, 2, 5, null]);
});

test("bar scale: a score against 1 (fixed), counts and changes against the server's largest |value|", () => {
  assert.equal(barScale("score", 0.3), 1);
  assert.equal(barShare(0.71, barScale("score", 0.71)), 71);
  assert.equal(barScale("count", 12), 12);
  assert.equal(barScale("pct", null), null);
  assert.equal(barScale("count", 0), null);
});

test("social basis lines: forum fallback, ApeWisdom change and the archive gap", async () => {
  const { socialBasisLines } = await import("../src/functions/ntrd-core.ts");
  assert.deepEqual(socialBasisLines(null, "1d", "en"), []);
  assert.match(socialBasisLines({ basis: "apewisdom_mentions" }, "1d", "en")[0], /forum mentions \(ApeWisdom\), 24 h/);
  assert.match(socialBasisLines({ basis: "apewisdom_mentions" }, "1w", "pt")[0], /menções em fóruns \(ApeWisdom\), 7 dias/);
  assert.match(socialBasisLines({ basis: "apewisdom_24h" }, "1d", "en")[0], /24 h earlier/);
  const g = socialBasisLines({ basis: "stocktwits", gap_min: 30 }, "1h", "en");
  assert.equal(g.length, 1);
  assert.match(g[0], /30 min ago/);
  assert.deepEqual(socialBasisLines({ gap_min: 0 }, "1h", "en"), []);
});
