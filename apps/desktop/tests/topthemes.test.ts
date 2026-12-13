import assert from "node:assert/strict";
import { test } from "node:test";
import { themeOfTails } from "../src/functions/topthemes-core.ts";

test("TOP tails pick the themed page", () => {
  assert.equal(themeOfTails(["ECO"]), "eco");
  assert.equal(themeOfTails(["bon"]), "bon");
  assert.equal(themeOfTails(["CM", "168H"]), "cm");
  assert.equal(themeOfTails(["ENERGY"]), "nrg");
  assert.equal(themeOfTails(["BR"]), null);
  assert.equal(themeOfTails([]), null);
});
