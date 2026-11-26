// Analyst recommendations as the screens print them (format.ts reco). Run: node --run test.
import assert from "node:assert/strict";

(globalThis as any).localStorage ??= { getItem: () => null, setItem: () => undefined, removeItem: () => undefined };
(globalThis as any).window ??= globalThis;
(globalThis as any).document ??= { documentElement: { dataset: {}, lang: "", style: { setProperty: () => undefined } } };
const { reco, recoText } = await import("../src/format.ts");
const { settings } = await import("../src/state.ts");

settings.lang = "en";
assert.deepEqual(reco("strong_buy"), { label: "Strong Buy", rank: 1, cls: "reco-sb" });
assert.deepEqual(reco("Strong Buy"), reco("strongBuy".replace("B", "_b")));
assert.equal(reco("buy")!.cls, "reco-b");
assert.equal(reco("outperform")!.label, "Outperform");
assert.equal(reco("hold")!.cls, "reco-h");
assert.equal(reco("equal-weight")!.label, "Neutral");
assert.equal(reco("underperform")!.cls, "reco-s");
assert.deepEqual([reco("strong_sell")!.cls, reco("strong_sell")!.rank], ["reco-ss", 5]);
for (const x of ["none", "", null, undefined, "Petrobras", 3]) assert.equal(reco(x), null);
assert.equal(recoText("strong_buy"), "Strong Buy");
assert.equal(recoText("none"), "");
assert.equal(recoText("Energy"), "Energy");
settings.lang = "pt";
assert.equal(reco("strong_buy")!.label, "Compra forte");
console.log("ok - recommendations");
