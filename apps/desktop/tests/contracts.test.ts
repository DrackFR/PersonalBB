// C08 contracts on the UI side: the generated types are type-only, and apiContract/checkContract warn (once) about a
// response of another contract or a degraded one without breaking the panel. Run: pnpm test.
import assert from "node:assert/strict";

const g = globalThis as any;
g.window = globalThis;
g.location = new URL("http://127.0.0.1:1420/");
const warnings: string[] = [];
console.warn = (...a: unknown[]) => { warnings.push(a.join(" ")); };
globalThis.fetch = (async (url: string) => new Response(JSON.stringify(
  url.includes("old") ? { bars: [] } : { contract: "prices.v1", bars: [], metadata: { stale: false } }))) as typeof fetch;

const { apiContract, checkContract } = await import("../src/api.ts");
const gen = await import("../src/contracts.gen.ts");

let n = 0;
const ok = async (name: string, f: () => Promise<void> | void) => { warnings.length = 0; await f(); n++; console.log("ok -", name); };

await ok("contracts.gen.ts has no runtime exports (nothing reaches the bundle)", () => {
  assert.deepEqual(Object.keys(gen), []);
});

await ok("a conforming response is returned as is, without warnings", async () => {
  const d = await apiContract("prices.v1", "/api/prices/PETR4");
  assert.equal(d.contract, "prices.v1");
  assert.equal(d.metadata.stale, false);
  assert.deepEqual(warnings, []);
});

await ok("an answer without the contract (older worker) warns once per tag", async () => {
  const a = await apiContract("prices.v1", "/api/prices/old1");
  await apiContract("prices.v1", "/api/prices/old2");
  assert.deepEqual(a.bars, []);
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /prices\.v1 answered without a contract/);
});

await ok("a degraded response is flagged with its first messages, once", () => {
  const body = { contract: "series.v1", obs: [], contract_violation: { contract: "series.v1", count: 1, errors: ["obs[0].value: NaN"], note: "" } };
  assert.equal(checkContract("series.v1", body), body);
  checkContract("series.v1", body);
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /series\.v1 degraded: obs\[0\]\.value: NaN/);
});

await ok("another version is reported", () => {
  checkContract("calc.v1", { contract: "calc.v2" });
  assert.match(warnings[0], /calc\.v1 answered calc\.v2/);
});

console.log(`${n} passed`);
