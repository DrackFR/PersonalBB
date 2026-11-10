// Packs UI logic (src/packs-logic.ts): which packs a function still needs, the 424 pack_missing check and the install
// source. Run: node --experimental-strip-types --no-warnings tests/packs.test.ts
import assert from "node:assert/strict";
import { chooseSource, isPackMissing, isReady, missingPacks, packOf, type PackInfo } from "../src/packs-logic.ts";

const pk = (id: string, status: string, requires: string[] = [], sources: PackInfo["sources"] = ["wheelhouse", "pypi"]): PackInfo => ({
  id, title: [id, id], enables: ["", ""], requires, status, dists: [], size_mb: { download: 1, disk: 2 }, disk_mb: null, sources, job: null });
let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

ok("ready statuses", () => {
  assert.ok(isReady(pk("a", "installed")) && isReady(pk("a", "system")));
  for (const s of ["missing", "outdated", "installing", "error", "broken"]) assert.ok(!isReady(pk("a", s)));
  assert.ok(!isReady(undefined));
});

ok("missingPacks: nothing missing, unknown ids skipped", () => {
  const ps = [pk("analysis", "installed"), pk("plots", "system", ["analysis"])];
  assert.deepEqual(missingPacks(["analysis", "plots", "nope"], ps), []);
  assert.deepEqual(missingPacks([], ps), []);
});

ok("missingPacks: a missing requirement comes first, no repeats", () => {
  const ps = [pk("analysis", "missing"), pk("plots", "missing", ["analysis"]), pk("schema", "missing")];
  assert.deepEqual(missingPacks(["plots"], ps), ["analysis", "plots"]);
  assert.deepEqual(missingPacks(["plots", "analysis", "schema"], ps), ["analysis", "plots", "schema"]);
});

ok("missingPacks: an installed requirement is not listed; a missing one behind a ready pack still is", () => {
  const ps = [pk("analysis", "installed"), pk("plots", "missing", ["analysis"])];
  assert.deepEqual(missingPacks(["plots"], ps), ["plots"]);
  const cyc = [pk("a", "missing", ["b"]), pk("b", "missing", ["a"])];
  assert.deepEqual(missingPacks(["a"], cyc).sort(), ["a", "b"]);
});

ok("isPackMissing / packOf", () => {
  const e = Object.assign(new Error("pack_missing"), { status: 424, body: { error: "pack_missing", pack: "analysis" } });
  assert.ok(isPackMissing(e));
  assert.equal(packOf(e), "analysis");
  assert.ok(isPackMissing(Object.assign(new Error("pack_missing"), { status: 424 })));
  assert.ok(!isPackMissing(Object.assign(new Error("pack_missing"), { status: 400 })));
  assert.ok(!isPackMissing(Object.assign(new Error("other"), { status: 424, body: { error: "other" } })));
  assert.ok(!isPackMissing(null) && !isPackMissing(new Error("x")));
  assert.equal(packOf(new Error("x")), undefined);
});

ok("chooseSource", () => {
  const wh = (complete: boolean) => ({ present: true, path: "w", complete });
  const base = { install_supported: true, reason: null };
  assert.deepEqual(chooseSource({ ...base, wheelhouse: wh(true) }, pk("a", "missing")), { kind: "wheelhouse" });
  assert.deepEqual(chooseSource({ ...base, wheelhouse: wh(false) }, pk("a", "missing")), { kind: "pypi" });
  assert.deepEqual(chooseSource({ ...base, wheelhouse: wh(true) }, pk("a", "missing", [], ["pypi"])), { kind: "pypi" });
  assert.deepEqual(chooseSource({ ...base, wheelhouse: wh(false) }, pk("a", "missing", [], [])), { kind: "none", reason: "" });
  assert.deepEqual(chooseSource({ install_supported: false, reason: "Python 3.12", wheelhouse: wh(true) }, pk("a", "missing")),
    { kind: "none", reason: "Python 3.12" });
});

console.log(`${n} passed`);
