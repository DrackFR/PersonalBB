import assert from "node:assert/strict";
import { test } from "node:test";
import { agriTails, cropOf, monthsOld, myLabel, parseAgri, parseBarg, parseFxfix, phaseOf, rateDigits, ratioKind, regionTail } from "../src/functions/agri-core.ts";

test("crop words in both languages map to one key", () => {
  assert.equal(cropOf("soja"), "SOJA");
  assert.equal(cropOf("Corn"), "MILHO");
  assert.equal(cropOf("café"), "CAFE");
  assert.equal(cropOf("PETR4"), null);
});

test("AGRI words in any order; BRAZIL is a balance region, BR the Brazil tab", () => {
  assert.deepEqual(parseAgri([]), { crop: null, tab: null, region: null });
  assert.deepEqual(parseAgri(["CAFE", "BR"]), { crop: "CAFE", tab: "BR", region: null });
  assert.deepEqual(parseAgri(["mkt", "soybeans"]), { crop: "SOJA", tab: "MKT", region: null });
  assert.deepEqual(parseAgri(["SOJA", "BRAZIL"]), { crop: "SOJA", tab: null, region: "BRAZIL" });
  assert.deepEqual(parseAgri(["MILHO", "UNITED", "STATES"]), { crop: "MILHO", tab: null, region: "UNITED_STATES" });
});

test("AGRI tails round-trip", () => {
  assert.equal(regionTail("United States"), "UNITED_STATES");
  for (const region of ["World", "Brazil", "United States"]) {
    const got = parseAgri(agriTails("SOJA", "BAL", regionTail(region)));
    assert.equal(got.region, region === "World" ? null : regionTail(region));
    assert.equal(got.crop, "SOJA");
  }
  assert.deepEqual(agriTails("CAFE", "MKT", "BRAZIL"), ["CAFE", "MKT"]);
});

test("BARG words", () => {
  assert.deepEqual(parseBarg([]), { tab: "RATES", years: null, commodity: "SOJA" });
  assert.deepEqual(parseBarg(["BASE", "CORN", "3Y"]), { tab: "BASIS", years: 3, commodity: "MILHO" });
  assert.deepEqual(parseBarg(["BRASIL", "50Y"]), { tab: "BR", years: 10, commodity: "SOJA" });
  assert.equal(parseBarg(["BASIS", "HRW"]).commodity, "HRW");
});

test("FXFIX words", () => {
  assert.equal(parseFxfix([]).tab, "MATRIX");
  assert.equal(parseFxfix(["BRL"]).quote, "BRL");
  assert.deepEqual([parseFxfix(["usd/brl", "180D"]).tab, parseFxfix(["usd/brl", "180D"]).pair, parseFxfix(["usd/brl", "180D"]).days], ["PAIR", "USDBRL", 180]);
  assert.deepEqual([parseFxfix(["INDEX"]).tab, parseFxfix(["INDEX"]).basket, parseFxfix(["INDEX"]).years], ["INDEX", "BROAD", 5]);
  assert.deepEqual([parseFxfix(["G6", "10Y"]).tab, parseFxfix(["G6", "10Y"]).basket, parseFxfix(["G6", "10Y"]).years], ["INDEX", "G6", 10]);
  assert.equal(parseFxfix(["NDF"]).tab, "NDF");
  assert.equal(parseFxfix(["MATRIX"]).pair, null);
});

test("small display rules", () => {
  assert.equal(rateDigits(155.2), 2);
  assert.equal(rateDigits(5.4321), 4);
  assert.equal(rateDigits(0.0356), 6);
  assert.equal(ratioKind("%"), "pct");
  assert.equal(myLabel("2026/27", "Proj."), "2026/27 (proj.)");
  assert.equal(myLabel("2024/25"), "2024/25");
  assert.equal(monthsOld("2026-02", "2026-12-12"), 10);
  assert.equal(phaseOf({ plant: [9, 10], harvest: [1, 2] }, 10), "plant");
  assert.equal(phaseOf({ plant: [1], harvest: [1] }, 1), "both");
  assert.equal(phaseOf({ plant: [1], harvest: [] }, 5), "");
});
