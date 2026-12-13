import assert from "node:assert/strict";
import { test } from "node:test";
import { shareOf, shareRows, type ShareResult } from "../src/functions/commexp-core.ts";

const r: ShareResult = { ticker: "VALE3", source: "x", basis: "y", fiscal_year: 2025, currency: "BRL", url: null, covered: 0.9,
  by_commodity: { MINERIO: 0.65, SOJA: 0.25 }, shared: ["SOJA"],
  lines: [{ label: "b", value: 1, share: 0.25, commodities: ["SOJA"] }, { label: "n", value: 1, share: null, commodities: [] }, { label: "a", value: 2, share: 0.65, commodities: ["MINERIO"] }] };

test("revenue share of a commodity", () => {
  assert.deepEqual(shareOf(r, "MINERIO"), { share: 0.65, shared: false });
  assert.deepEqual(shareOf(r, "SOJA"), { share: 0.25, shared: true });
  assert.deepEqual(shareOf(r, "OURO"), { share: null, shared: false });
  assert.deepEqual(shareOf(undefined, "OURO"), { share: null, shared: false });
  assert.deepEqual(shareRows(r).map((l) => l.label), ["a", "b", "n"]);
});
