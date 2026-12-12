// Lists by drag and drop (src/listdrag-core.ts): payload, encoding, reading back, plain text.
// Run: node --experimental-strip-types --no-warnings tests/listdrag.test.ts
import assert from "node:assert/strict";
import { PBB_LIST, PBB_TICKER, cleanId, decodeList, encodeList, listCaption, makeList, mayHoldList, parseIdText, pythonLiteral, readList }
  from "../src/listdrag-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const NOW = new Date("2026-12-12T10:00:00Z");

ok("makeList: trims, drops blanks, invalid ids and repeats (case-insensitive), keeps names", () => {
  const l = makeList("EQS", "EQS roe > 15%", [{ id: " PETR4 ", name: "Petrobras" }, "vale3", "VALE3", "", "not an id!", "AAPL.US", "SGS:432"], "equity", NOW);
  assert.deepEqual(l.items.map((x) => x.id), ["PETR4", "vale3", "AAPL.US", "SGS:432"]);
  assert.equal(l.items[0].name, "Petrobras");
  assert.equal(l.at, "2026-12-12T10:00:00.000Z");
  assert.equal(l.v, 1);
});

ok("cleanId: quotes and trailing separators go, spaces inside are refused", () => {
  assert.equal(cleanId('"PETR4",'), "PETR4");
  assert.equal(cleanId("^BVSP"), "^BVSP");
  assert.equal(cleanId("BRPETRDBS036"), "BRPETRDBS036");
  assert.equal(cleanId("PETR 4"), null);
  assert.equal(cleanId("x".repeat(65)), null);
});

ok("parseIdText: lines, commas, semicolons, spaces; Excel tables keep the first cell", () => {
  assert.deepEqual(parseIdText("PETR4\nVALE3, ITUB4; BBDC4  ABEV3").ids, ["PETR4", "VALE3", "ITUB4", "BBDC4", "ABEV3"]);
  const xl = parseIdText("PETR4\tPetrobras PN\t38,50\nVALE3\tVale ON\t61,20\n");
  assert.deepEqual(xl.ids, ["PETR4", "VALE3"]);
  const bad = parseIdText("PETR4 (ok) VALE3");
  assert.deepEqual(bad.ids, ["PETR4", "VALE3"]);
  assert.deepEqual(bad.rejected, ["(ok)"]);
});

ok("encodeList / decodeList round trip; a single item also travels as a ticker", () => {
  const l = makeList("W", "W @DIV", ["TAEE11", "BBAS3"], "equity", NOW);
  const enc = new Map(encodeList(l));
  assert.equal(enc.get("text/plain"), "TAEE11\nBBAS3");
  assert.equal(enc.has(PBB_TICKER), false);
  assert.deepEqual(decodeList(enc.get(PBB_LIST)!), l);
  const one = new Map(encodeList(makeList("W", "", ["PETR4"], "equity", NOW)));
  assert.equal(one.get(PBB_TICKER), "PETR4");
});

ok("decodeList: refuses other shapes, fixes unknown kinds, drops bad items", () => {
  assert.equal(decodeList("nope"), null);
  assert.equal(decodeList(JSON.stringify({ v: 2, items: ["A"] })), null);
  assert.equal(decodeList(JSON.stringify({ v: 1, items: [] })), null);
  const l = decodeList(JSON.stringify({ v: 1, kind: "weird", source: "PBQuant", title: "grid", items: ["PETR4", { id: "bad id" }, { id: "VALE3", name: 3 }], at: "x" }))!;
  assert.equal(l.kind, "mixed");
  assert.deepEqual(l.items, [{ id: "PETR4" }, { id: "VALE3" }]);
});

ok("readList: payload first, then a ticker, then plain text unless refused", () => {
  const l = makeList("EQS", "t", ["A1", "B2"], "equity", NOW);
  const data: Record<string, string> = Object.fromEntries(encodeList(l));
  assert.deepEqual(readList(Object.keys(data), (k) => data[k])?.items.map((x) => x.id), ["A1", "B2"]);
  assert.deepEqual(readList([PBB_TICKER], () => "PETR4")?.items, [{ id: "PETR4" }]);
  assert.deepEqual(readList(["text/plain"], () => "X1\nY2")?.items.map((x) => x.id), ["X1", "Y2"]);
  assert.equal(readList(["text/plain"], () => "X1\nY2", false), null);
  assert.equal(mayHoldList([PBB_LIST]), true);
  assert.equal(mayHoldList(["text/plain"]), false);
});

ok("listCaption and pythonLiteral", () => {
  const l = makeList("EQS", "EQS roe > 15%", ["A1", "B2"], "equity", NOW);
  assert.equal(listCaption(l, "pt"), "EQS roe > 15% · 2 ativos");
  assert.equal(listCaption(makeList("DEB", "", ["PETR16"], "bond", NOW), "en"), "DEB · 1 bond");
  assert.equal(pythonLiteral(l), 'lista = ["A1", "B2"]  # EQS · EQS roe > 15%');
  const long = pythonLiteral(makeList("W", "W", Array.from({ length: 10 }, (_, i) => `T${i}`), "equity", NOW), "ids");
  assert.match(long, /^ids = \[\n {4}"T0", .*"T7",\n {4}"T8", "T9",\n\]  # W$/);
});

console.log(`${n} tests passed`);
