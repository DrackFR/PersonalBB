// Pure logic of COMM / CT / CCRV / CFVL / SEAS units (src/functions/commcore.ts).
// Run: node --experimental-strip-types --no-warnings tests/commcore.test.ts
import assert from "node:assert/strict";
import { addDays, byMonth, counts, difference, emptyQuery, findProduct, fromTails, majorCurrency, monthEnds, monthGrid, parseQuestion, relatedQuestion, rootWord,
  search, slope, toTails, toggle, unitFactor, unitsOf, withChildren, type Facets, type Product, type Vertex } from "../src/functions/commcore.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const L = (pt: string, en: string, parent: string | null = null) => ({ pt, en, parent });
const facets: Facets = {
  cls: { ENERGY: L("Energia", "Energy"), CRUDE: L("Petróleo", "Oil", "ENERGY"), GAS: L("Gás natural", "Natural Gas", "ENERGY"), AGRI: L("Agricultura", "Agriculture"), GRAINS: L("Grãos", "Grains", "AGRI") },
  type: { OUTRIGHT: L("Simples", "Outright"), SPREAD: L("Spread", "Spread") },
  src: { EXCH: L("Bolsa", "Exchange"), NYMEX: L("NYMEX", "NYMEX", "EXCH"), B3: L("B3", "B3", "EXCH") },
  loc: { NA: L("América do Norte", "North America"), US: L("Estados Unidos", "United States of America", "NA"), BR: L("Brasil", "Brazil") },
  spread: { CALENDAR: L("Entre vencimentos", "Calendar"), PRODUCT: L("Diferencial de produto", "Product Differential") },
};
const P = (id: string, en: string, o: Partial<Product>): Product => ({ id, pt: en, en, cls: "CRUDE", type: "OUTRIGHT", spread: null, src: "NYMEX", exchange: "NYMEX", loc: "US", unit: null,
  size: null, curve: null, sec: null, cot: null, words: id, oi: 1, active: true, last: null, chg: null, pct: null, date: null, contract: null, source: null, ...o });
const items = [P("CL", "US Crude WTI Future", { words: "CL WTI CL1 OIL" }), P("CALCL", "US Crude WTI Calendar Spread", { type: "SPREAD", spread: "CALENDAR", words: "CL" }),
  P("CRACK321", "321 WTI:RBOB:HO Future Crack Spread", { type: "SPREAD", spread: "PRODUCT", words: "RB HO CL" }), P("NG", "US Natural Gas Henry Hub Future", { cls: "GAS" }),
  P("CCM", "B3 Corn Future", { cls: "GRAINS", src: "B3", loc: "BR" }), P("X", "Dead", { active: false })];
const none = new Set<string>();

ok("a facet value holds its children", () => assert.deepEqual([...withChildren(facets.cls, "ENERGY")].sort(), ["CRUDE", "ENERGY", "GAS"]));
ok("search: parent facet, inactive hidden, words, stars", () => {
  assert.equal(search(items, emptyQuery(), facets, none).length, 5);
  assert.equal(search(items, { ...emptyQuery(), inactive: true }, facets, none).length, 6);
  assert.deepEqual(search(items, { ...emptyQuery(), pick: { cls: ["ENERGY"], type: ["SPREAD"] } }, facets, none).map((p) => p.id), ["CALCL", "CRACK321"]);
  assert.deepEqual(search(items, { ...emptyQuery(), text: "henry hub" }, facets, none).map((p) => p.id), ["NG"]);
  assert.deepEqual(search(items, { ...emptyQuery(), fav: true }, facets, new Set(["CCM"])).map((p) => p.id), ["CCM"]);
});
ok("counts: a facet ignores its own picks and parents add their children", () => {
  const c = counts(items, { ...emptyQuery(), pick: { cls: ["GAS"] } }, facets, none, "cls");
  assert.deepEqual([c.get("ENERGY"), c.get("CRUDE"), c.get("GAS"), c.get("AGRI")], [4, 3, 1, 1]);
  assert.equal(counts(items, { ...emptyQuery(), pick: { cls: ["GAS"] } }, facets, none, "type").get("SPREAD"), undefined);
});
ok("toggle: a parent replaces its children, a second click takes it away", () => {
  let q = toggle(emptyQuery(), facets, "cls", "CRUDE");
  q = toggle(q, facets, "cls", "ENERGY");
  assert.deepEqual(q.pick.cls, ["ENERGY"]);
  assert.deepEqual(toggle(q, facets, "cls", "ENERGY").pick.cls, []);
});
ok("the terminal's own question becomes its three chips", () => {
  const q = parseQuestion("which oil spreads contracts are located in the US?", facets);
  assert.deepEqual([q.pick.cls, q.pick.type, q.pick.loc, q.text], [["CRUDE"], ["SPREAD"], ["US"], ""]);
  const pt = parseQuestion("quais spreads de petróleo nos Estados Unidos midland?", facets);
  assert.deepEqual([pt.pick.cls, pt.pick.type, pt.pick.loc, pt.text], [["CRUDE"], ["SPREAD"], ["US"], "MIDLAND"]);
  assert.equal(parseQuestion("crack", facets).pick.spread?.[0], "PRODUCT");
});
ok("a search travels as command tails", () => {
  const q = { ...emptyQuery(), pick: { cls: ["CRUDE"], loc: ["US"] }, text: "west texas", fav: true };
  const tails = toTails(q);
  assert.deepEqual(tails, ["CLS:CRUDE", "LOC:US", "Q:WEST", "Q:TEXAS", "FAV"]);
  const back = fromTails([...tails, "WTI", "CLS:NOPE"], facets);
  assert.deepEqual(back.query.pick, { cls: ["CRUDE"], loc: ["US"] });
  assert.equal(back.query.text, "WEST TEXAS");
  assert.deepEqual(back.rest, ["WTI", "CLS:NOPE"]);
});
ok("securities name their product", () => {
  assert.deepEqual(["CL_F.YF", "CL=F", "CLF27.NYM.YF", "BRENT.CMD", "HGH27.CMX"].map(rootWord), ["CL", "CL", "CL", "BRENT", "HG"]);
  assert.equal(findProduct(items, "WTI")?.id, "CL");
  assert.equal(findProduct(items, "CLZ28.NYM.YF")?.id, "CL");
  assert.equal(findProduct(items, "ZZZ"), undefined);
});
ok("related search adds the missing facet", () => {
  assert.equal(relatedQuestion(items, { ...emptyQuery(), pick: { cls: ["CRUDE"], loc: ["US"] } }, facets, none, "en"), "which oil spreads contracts are located in United States of America?");
  assert.equal(relatedQuestion(items.slice(0, 2), emptyQuery(), facets, none, "en"), null);
});

const V = (month: string, value: number): Vertex => ({ symbol: month, sec: null, month, expiry: `${month}-20`, value, prev: null, kind: "settle", date: "2026-11-25" });
ok("difference only at shared months; grid keeps the skipped ones", () => {
  assert.deepEqual(difference([V("2027-02", 80), V("2027-01", 82)], [V("2027-01", 79), V("2027-03", 70)]), [{ month: "2027-01", value: 3 }]);
  assert.deepEqual(byMonth([V("2027-02", 1), V("2027-01", 2)]).map((p) => p.month), ["2027-01", "2027-02"]);
  assert.deepEqual(monthGrid("2026-11", "2027-02"), ["2026-11", "2026-12", "2027-01", "2027-02"]);
  const s = slope([V("2027-01", 80), V("2027-06", 78), V("2028-01", 72)])!;
  assert.deepEqual([s.months, s.value], [12, -8]);
});
ok("spot history: the last close of each month before the curve", () => {
  assert.deepEqual(monthEnds([{ date: "2026-10-30", close: 1 }, { date: "2026-10-31", close: 2 }, { date: "2026-11-03", close: 3 }, { date: "2026-12-01", close: 9 }], "2026-12"),
    [{ month: "2026-10", value: 2 }, { month: "2026-11", value: 3 }]);
  assert.equal(addDays("2026-03-01", -1), "2026-02-28");
});
ok("units: gallons to barrels, bushels to tonnes, cents to dollars", () => {
  assert.equal(unitFactor("RB_F.YF", "barrel"), 42);
  assert.equal(unitFactor("RB_F.YF", undefined), 1);
  assert.equal(unitsOf("PETR4"), undefined);
  assert.equal(unitsOf("ZCH27.CBT.YF")?.quote, "bushel");
  assert.deepEqual(majorCurrency("USX"), ["USD", 0.01]);
  assert.deepEqual(majorCurrency("EUR"), ["EUR", 1]);
});
console.log(`${n} passed`);
