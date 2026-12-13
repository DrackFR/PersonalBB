import assert from "node:assert/strict";
import { test } from "node:test";
import { COMMODITY_NODES, periodOf, ranked } from "../src/functions/commresearch-core.ts";

test("periods from command words", () => {
  assert.equal(periodOf([]), "ytd");
  assert.equal(periodOf(["1m"]), "r1m");
  assert.equal(periodOf(["1W"]), "r1w");
  assert.equal(periodOf(["SOJA"], "r1d"), "r1d");
});

test("ranking puts missing returns last", () => {
  const rows = [{ id: "a", ytd: null }, { id: "b", ytd: -0.1 }, { id: "c", ytd: 0.2 }];
  assert.deepEqual(ranked(rows, "ytd").map((r) => r.id), ["c", "b", "a"]);
  assert.equal(COMMODITY_NODES.OURO, "gold");
});
