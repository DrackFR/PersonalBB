// XSCR value parsing: shorthand, decimal comma / dot, exactness, ambiguity refusal, CSV formula neutralising.
// Run: node --experimental-strip-types --no-warnings tests/xscrvalue.test.ts
import assert from "node:assert/strict";

const { parseValue, parseValueEx, csvSafe } = await import("../src/xscrvalue.ts");

const ok: [string, number][] = [
  ["10B", 1e10], ["500M", 5e8], ["2k", 2000], ["1.5T", 1.5e12], ["20%", 0.2], ["57%", 0.57], ["4.1B", 4100000000],
  ["0,2", 0.2], ["1,5B", 1.5e9], ["0.2", 0.2], ["-3e9", -3e9], ["+7", 7], [".5", 0.5], [",5", 0.5], ["1.234,5", 1234.5],
  ["1,234.5", 1234.5], ["1,234,567", 1234567], ["1.234.567", 1234567], ["12,5%", 0.125], ["1e3k", 1e6], ["  3 m ", 3e6], ["1.234", 1.234],
];
for (const [text, want] of ok) assert.equal(parseValue(text), want, text); // strict equality: no 0.5700000000000001
const refused = ["", "abc", "1,234", "1,2345,6", "1.2.3", "1,23,456", "10X", "--1", "1e", "1,", "1..2", "1.234,56,7", "1e999", "1e5000"];
for (const text of refused) assert.equal(parseValue(text), null, text);
assert.ok(parseValueEx("1,234").error?.en.includes("ambiguous"));
assert.equal(csvSafe("=1+1"), "'=1+1");
assert.equal(csvSafe("@x"), "'@x");
assert.equal(csvSafe("-x"), "'-x");
assert.equal(csvSafe("ACME"), "ACME");
assert.equal(csvSafe(-5), -5);
console.log("xscrvalue ok");
