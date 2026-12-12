// The browser half of pql.ui (sidecar/.../pbq/theme/labextension/static/pbqwidgets.js): its pure helpers read lists the
// same way as src/listdrag-core.ts. Run: node --experimental-strip-types --no-warnings tests/pbqwidgets.test.ts
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { encodeList, makeList, parseIdText } from "../src/listdrag-core.ts";

const src = readFileSync(new URL("../../../sidecar/src/personalbb_worker/pbq/theme/labextension/static/pbqwidgets.js", import.meta.url), "utf8");
const mod: { exports: any } = { exports: {} };
vm.runInNewContext(src, { module: mod, console });
// values made in the other realm: compared as plain JSON (their prototypes are the context's own)
const plain = (x: unknown) => JSON.parse(JSON.stringify(x));
const raw = mod.exports;
const w = Object.fromEntries(Object.entries(raw).map(([k, f]) => [k, (...a: unknown[]) => plain((f as (...b: unknown[]) => unknown)(...a))])) as any;

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

ok("parseIds matches the terminal's parseIdText", () => {
  for (const text of ["PETR4\nVALE3, ITUB4; BBDC4  ABEV3", "PETR4\tPetrobras\t1\nVALE3\tVale\t2", "a (b) c", "", "X1\nx1\nX2"]) {
    assert.deepEqual(w.parseIds(text), parseIdText(text).ids, text);
  }
});

ok("readDrop: the terminal's payload, a ticker, plain text only when allowed", () => {
  const data: Record<string, string> = Object.fromEntries(encodeList(makeList("EQS", "EQS roe > 15%", ["PETR4", "VALE3"], "equity")));
  const got = w.readDrop(Object.keys(data), (k: string) => data[k], false);
  assert.deepEqual(got.ids, ["PETR4", "VALE3"]);
  assert.deepEqual(got.meta, { source: "EQS", title: "EQS roe > 15%", kind: "equity", count: 2 });
  assert.deepEqual(w.readDrop(["text/pbb-ticker"], () => "PETR4", false).ids, ["PETR4"]);
  assert.equal(w.readDrop(["text/plain"], () => "A1 B2", false), null);
  assert.deepEqual(w.readDrop(["text/plain"], () => "A1 B2", true).ids, ["A1", "B2"]);
  assert.equal(w.readDrop(["text/pbb-list"], () => "{bad", false), null);
});

ok("mergeText: replace, or append the new ids only", () => {
  assert.equal(w.mergeText("OLD1", ["A", "B"], false, true), "A\nB");
  assert.equal(w.mergeText("A\nC", ["a", "B"], true, true), "A\nC\nB");
  assert.equal(w.mergeText("A, C", ["D"], true, false), "A, C, D");
});

ok("pyLiteral: one line up to 8 ids, then rows of 8, with where the list came from", () => {
  assert.equal(w.pyLiteral(["A1", "B2"], { source: "EQS", title: "EQS roe" }), 'lista = ["A1", "B2"]  # EQS · EQS roe');
  assert.match(w.pyLiteral(Array.from({ length: 9 }, (_: unknown, i: number) => `T${i}`), { source: "W", title: "W" }), /^lista = \[\n {4}"T0".*"T7",\n {4}"T8",\n\]  # W$/);
});

console.log(`${n} tests passed`);
