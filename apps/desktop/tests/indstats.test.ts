import assert from "node:assert/strict";
import { test } from "node:test";
import { changeText, decimals, industryOfTails } from "../src/functions/indstats-core.ts";

test("IFS words that are statistics pages; anything else is a ticker", () => {
  assert.equal(industryOfTails(["AIR"]), "air");
  assert.equal(industryOfTails(["retail"]), "retail");
  assert.equal(industryOfTails(["SMFT3"]), null);
  assert.equal(industryOfTails([]), null);
});

test("changes and decimals", () => {
  assert.equal(changeText(0.0321, false, false), "+3.2%");
  assert.equal(changeText(-0.014, true, false), "-1.4 p.p.");
  assert.equal(changeText(0.014, true, true), "+1,4 p.p.");
  assert.equal(changeText(null, false, false), "—");
  assert.equal(decimals(9774), 0);
  assert.equal(decimals(83.5), 2);
});
