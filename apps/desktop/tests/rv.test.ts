import assert from "node:assert/strict";
import { mean, peerIds, premiums } from "../src/functions/rv-core.ts";

assert.deepEqual(peerIds("VOW.DE.YF, bmw.de, BMW.DE.YF; PETR4 f", "VOW.DE"), ["BMW.DE", "PETR4", "F.US"]);
assert.equal(mean([null, undefined, NaN, 0, 2]), 1);
assert.equal(mean([null]), null);
const point = (value: number | null, date = "2026-10-02") => ({date, value});
assert.deepEqual(premiums([point(15), point(12, "2026-10-03")],
  [[point(5)], [point(15)], [point(0)], [point(null)], [point(-4)]]),
  [{date:"2026-10-02", premium:0.5, count:2}]);
assert.deepEqual(premiums([point(-10)], [[point(5)]]), []);
console.log("RV peer and premium tests passed");
