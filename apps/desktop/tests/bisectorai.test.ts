// BI VIEW's pure part (bisectorai-core.ts) and its page in the BI registry (bi-core.ts).
// Run: node --experimental-strip-types --import ./tests/resolve-ts.mjs tests/bisectorai.test.ts
import assert from "node:assert/strict";
import { NODE_PAGES, pageDef, parseTails, toCommand } from "../src/functions/bi-core.ts";
import { age, dropsText, evidence, sentimentBand, viewRows, type Input, type SectorView } from "../src/functions/bisectorai-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

ok("BI <industry> VIEW opens the AI view under an industry only", () => {
  assert.deepEqual(parseTails(["SEMIS", "VIEW"]), { query: "SEMIS", page: "view", view: "", arg: [] });
  assert.equal(parseTails(["bancos", "visao"]).page, "view");
  assert.equal(toCommand({ node: "semis", page: "view" }), "BI SEMIS VIEW");
  assert.equal(pageDef("view").scope, "node");
  assert.equal(NODE_PAGES[NODE_PAGES.length - 1], "view");
});
ok("age of a view", () => {
  const now = new Date("2026-12-12T12:00:00Z");
  assert.equal(age("2026-12-12T11:57:00Z", now), "3 min");
  assert.equal(age("2026-12-12T07:00:00Z", now), "5 h");
  assert.equal(age("2026-12-09T12:00:00Z", now), "3 d");
  assert.equal(age("2026-12-12T12:05:00Z", now), "0 min");
  assert.equal(age(null, now), "—");
});
ok("drop reasons, largest first", () => {
  assert.equal(dropsText({ number: 2, no_id: 1, date: 0 }, false), "2 número fora das fontes · 1 sem citação");
  assert.equal(dropsText({ unknown_id: 1, number: 1 }, true), "1 number not in the sources · 1 unknown citation");
  assert.equal(dropsText({ odd: 1 }, true), "1 odd");
});
ok("evidence keeps the cited order and skips unknown ids", () => {
  const inputs: Input[] = [{ id: "K1", kind: "K", text: "a", dates: [] }, { id: "H1", kind: "H", text: "b", dates: [] }];
  assert.deepEqual(evidence(["H1", "X9", "K1"], inputs).map((x) => x.id), ["H1", "K1"]);
});
ok("sentiment bands and the export rows", () => {
  assert.equal(sentimentBand(62).cls, "up");
  assert.equal(sentimentBand(40).cls, "down");
  assert.equal(sentimentBand(50).en, "neutral");
  const v: SectorView = { thesis: [{ text: "T", ids: ["K1"] }], drivers: [{ text: "D", direction: "down", ids: ["K1"] }], risks: [], catalysts: [{ text: "C", date: "2026-12-20", ids: ["E1"] }],
    watch: [{ text: "W", why: "y", ids: ["K1"] }], valuation: { stance: "cheap", text: "V", ids: ["M1"] }, sentiment: { score: 62, ids: ["K1", "H1"] } };
  assert.deepEqual(viewRows(v, true), [["Thesis", "T", null, "K1"], ["Drivers", "D", "↓", "K1"], ["Catalysts", "C", "2026-12-20", "E1"], ["Watch", "W — y", null, "K1"],
    ["Valuation", "V", "cheap vs. its own history", "M1"], ["Sentiment", "62", null, "K1 H1"]]);
});
console.log(`${n} passed`);
