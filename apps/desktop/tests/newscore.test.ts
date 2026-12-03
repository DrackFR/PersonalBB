// TOP's pure helpers added with the reference layout: the clock per language, series tails and the row cursor.
import assert from "node:assert/strict";
import { test } from "node:test";
import { clock, endsWithAbbrev, leadParts, moveSel, seriesTails, splitTail, tailOf, useClockLang } from "../src/functions/news-core.ts";

const TZ = "America/Sao_Paulo";
const NOW = new Date("2026-12-03T15:00:00Z");

test("clock: HH:MM today in both languages; the day as DD/MM in Portuguese and MM/DD in English", () => {
  assert.equal(clock("2026-12-03T13:05:00Z", TZ, NOW, "pt"), "10:05");
  assert.equal(clock("2026-12-03T13:05:00Z", TZ, NOW, "en"), "10:05");
  assert.equal(clock("2026-07-16T12:00:00Z", TZ, NOW, "pt"), "16/07");
  assert.equal(clock("2026-07-16T12:00:00Z", TZ, NOW, "en"), "07/16");
  assert.equal(clock("2026-12-02", TZ, NOW, "pt"), "02/12");
  assert.equal(clock("2026-12-02", TZ, NOW, "en"), "12/02");
  assert.equal(clock("", TZ, NOW, "en"), "");
  assert.equal(clock("not a date", TZ, NOW, "en"), "");
  // the day boundary is the display time zone's: 01:00 UTC on the 3rd is still the 2nd in São Paulo
  assert.equal(clock("2026-12-03T01:00:00Z", TZ, NOW, "en"), "12/02");
});

test("clock reads the screen language from the hook when it is not passed", () => {
  useClockLang(() => "en");
  assert.equal(clock("2026-07-16T12:00:00Z", TZ, NOW), "07/16");
  useClockLang(() => "pt");
  assert.equal(clock("2026-07-16T12:00:00Z", TZ, NOW), "16/07");
});

test("series tails: short tails two headlines share", () => {
  assert.equal(tailOf("Europe Stocks Fall on China Slowdown; Bonds Rally: Markets Wrap"), "Markets Wrap");
  assert.equal(tailOf("UK: Rates on hold"), null, "a short prefix is not a tail");
  assert.equal(tailOf("Fed's RRP Could Tick Up Amid Money-Fund Reform: This is a long sentence after the colon"), null);
  assert.equal(tailOf("Ghana Sells Forex: 11.3737/$ Forward-Rate"), null);
  assert.equal(tailOf("No colon here"), null);
  const list = [
    { title: "Europe Stocks Fall on China Slowdown; Bonds Rally: Markets Wrap" },
    { title: "Asian Shares Climb as Traders Weigh Fed Path: Markets Wrap" },
    { title: "Fidelity Managers Top Peers in Beating Benchmarks: Intelligence" },
    { title: "Fed's RRP Could Tick Up Amid Money-Fund Reform: Intelligence" },
    { title: "Ocado's Margins at Risk as Costs Climb: Preview" },
    { title: "Ocado's Margins at Risk as Costs Climb: Preview" },
  ];
  const tails = seriesTails(list);
  assert.deepEqual([...tails].sort(), ["intelligence", "markets wrap"], "the same headline twice is not a series");
  assert.deepEqual(splitTail(list[0].title, tails), ["Europe Stocks Fall on China Slowdown; Bonds Rally: ", "Markets Wrap"]);
  assert.equal(splitTail(list[4].title, tails), null);
  assert.equal(seriesTails([]).size, 0);
});

test("row cursor: arrows, pages, ends and bounds", () => {
  assert.equal(moveSel(0, -1, "ArrowDown"), null);
  assert.equal(moveSel(5, -1, "ArrowDown"), 0);
  assert.equal(moveSel(5, -1, "ArrowUp"), 0);
  assert.equal(moveSel(5, 0, "ArrowUp"), 0);
  assert.equal(moveSel(5, 4, "ArrowDown"), 4);
  assert.equal(moveSel(5, 2, "ArrowDown"), 3);
  assert.equal(moveSel(30, 2, "PageDown", 10), 12);
  assert.equal(moveSel(30, 25, "PageDown", 10), 29);
  assert.equal(moveSel(30, 5, "PageUp", 10), 0);
  assert.equal(moveSel(30, 7, "Home"), 0);
  assert.equal(moveSel(30, 7, "End"), 29);
  assert.equal(moveSel(30, 7, "Enter"), null);
  assert.equal(moveSel(30, 7, "PageDown", 0), 8, "a page is at least one row");
});

test("leadParts keeps abbreviations, initials and acronyms inside a sentence", () => {
  const p = leadParts("Sen. Richard Blumenthal (D-Conn.) said the U.S. agency erred. Shares of SoftBank Group surged 12.4% in Tokyo. Mr. Son spoke on Monday.");
  assert.deepEqual(p.bullets, ["Sen. Richard Blumenthal (D-Conn.) said the U.S. agency erred.", "Shares of SoftBank Group surged 12.4% in Tokyo.", "Mr. Son spoke on Monday."]);
  assert.equal(endsWithAbbrev("ended."), false);
  assert.equal(endsWithAbbrev("John F."), true);
});
