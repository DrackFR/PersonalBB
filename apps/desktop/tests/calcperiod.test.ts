import assert from "node:assert/strict";
import { CALC_PERIODS, splitCalcTails } from "../src/functions/calcperiod.ts";

for (const p of CALC_PERIODS) {
  assert.deepEqual(splitCalcTails(["SGS:432", "-", "SGS:13522", p]), { expr: "SGS:432 - SGS:13522", period: p });
}
assert.deepEqual(splitCalcTails(["10Y"]), { expr: "", period: "10Y" });
assert.deepEqual(splitCalcTails(["SGS:432"]), { expr: "SGS:432", period: "10Y" });
assert.deepEqual(splitCalcTails(["YOY(SGS:1)", "10y"]), { expr: "YOY(SGS:1)", period: "10Y" });
console.log("calcperiod ok");
