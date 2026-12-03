import assert from "node:assert/strict";
import { applyFormat, changedValues, fillTitle, FIELD_RE, mailtoUrl, parseValue, quarterOf, snapshotMarkdown } from "../src/functions/note-core.ts";

assert.equal(quarterOf("2026-02-10"), "Q1 26");
assert.equal(quarterOf("2026-12-03"), "Q4 26");
assert.equal(fillTitle("{ticker} - {q} Recommendation Update", { ticker: "TKR", date: "2026-04-01" }), "TKR - Q2 26 Recommendation Update");
assert.equal(fillTitle("Company Model: {NAME}", { name: "Shopify Inc - A", ticker: "SHOP" }), "Company Model: SHOPIFY INC - A");
assert.equal(fillTitle("{name}: Thesis Note", { ticker: "RKLB" }), "RKLB: Thesis Note");

assert.ok(FIELD_RE.test("UD_BUYSIDE_EQ_IDEA_STAGE"));
assert.ok(FIELD_RE.test("UD_MY_FIELD"));
assert.ok(!FIELD_RE.test("UD_X"));
assert.ok(!FIELD_RE.test("ud_my_field"));

let e = applyFormat("hello world", 0, 5, "bold");
assert.equal(e.text, "**hello** world");
e = applyFormat("a\nb", 0, 3, "ol");
assert.equal(e.text, "1. a\n2. b");
e = applyFormat("x", 1, 1, "h2");
assert.equal(e.text, "## x");
e = applyFormat("see", 0, 3, "link");
assert.equal(e.text, "[see](https://)");

const md = snapshotMarkdown({ ticker: "AAA", name: "Aaa Inc", price: 10.5, price_date: "2026-12-01", chg_1d: 0.012, currency: "USD", fields: { UD_X_REC: { value: "Buy" } } });
assert.ok(md.includes("Data as of 2026-12-01"));
assert.ok(md.includes("| Price | 10.50 USD |"));
assert.ok(md.includes("| UD_X_REC | Buy |"));

const url = mailtoUrl("T & Co", "# H\n\n**b** text".repeat(400), 100);
assert.ok(url.startsWith("mailto:?subject=T%20%26%20Co&body="));
assert.ok(decodeURIComponent(url).length < 200);

assert.equal(parseValue("price", "12,5"), 12.5);
assert.deepEqual(parseValue("tickers", "aapl, msft"), ["AAPL", "MSFT"]);
assert.equal(parseValue("text", "  "), null);
assert.deepEqual(changedValues({ A: 1, B: "x" }, { A: 1, B: "y", C: null }), { B: "y" });
console.log("note-core ok");
