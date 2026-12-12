// docs/functions.csv lists every registered function (scripts/fn-list.mjs). Run: pnpm test.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
// @ts-expect-error plain JS module without types
import { OUT, render, rows } from "../scripts/fn-list.mjs";

const names = rows().map((r: string[]) => r[0]);
assert.equal(new Set(names).size, names.length, "a function name is listed twice");
assert.ok(names.includes("LAB") && names.includes("W"));
console.log("ok - one row per registered function");

let have = "";
try { have = readFileSync(OUT, "utf8").replaceAll("\r\n", "\n"); } catch { /* missing */ }
assert.equal(have, render(), "docs/functions.csv is out of date: run `node apps/desktop/scripts/fn-list.mjs`");
console.log("ok - docs/functions.csv is what the generator writes");
console.log("2 passed");
