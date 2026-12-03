import assert from "node:assert/strict";
import { test } from "node:test";
import {
  bodyParts, bulletText, bulletTip, chipText, dsFor, DW_PUBLISHER, isDataWire, kindShown, linkify, statusLines, tableModel, titleFor, type DS, type DwStory,
} from "../src/functions/datawire-core.ts";

const DS_EN: DS = {
  lead: "Argus cut the target on Citigroup Inc. to $60 from $67. Maintains Buy rating.",
  bullets: ["New PT implies a 31% increase from last price ($45.80).",
    { text: "Following Argus's rating calls on Citigroup returned -35% over the past year, about the same as the stock (-35%).", tip: "Method: …" }],
  table: { caption: "Recent rating actions on C US:", cols: ["Date", "Firm", "Action", "Rating", "PT", "Prior PT"], rows: [["Dec 2", "Argus", "Cuts PT", "Buy", "$60", null]], num: [4, 5] },
  links: [{ label: "View Argus rating history", cmd: "C.US ANR", head: true }, { label: "Argus", cmd: "C.US ANR" }, { label: "rating calls", cmd: "C.US ANR", tip: "Method: …" }],
};
const DS_PT: DS = { lead: "Argus cortou o preço-alvo de Citigroup Inc. para US$ 60, de US$ 67.", bullets: [], links: [] };
const story = (o: Partial<DwStory> = {}): DwStory => ({ key: "anr:C.US:2026-12-02:argus", source: "datawire", publisher: DW_PUBLISHER, code: "DW", group: "data", kind: "dados",
  title: "Argus corta preço-alvo de Citigroup para US$ 60, de US$ 67", title_pt: "Argus corta preço-alvo de Citigroup para US$ 60, de US$ 67",
  title_en: "Citigroup PT Cut to $60 from $67 at Argus", topics: [], cats: [], tickers: ["C.US"], others: [], outlets: 1, regions: ["NA"],
  ds: { pt: DS_PT, en: DS_EN }, dw_kind: "analyst", ...o });

test("the body and the headline follow the display language; an answer with one body still works", () => {
  assert.equal(dsFor(story(), "en"), DS_EN);
  assert.equal(dsFor(story(), "pt"), DS_PT);
  assert.equal(dsFor(story({ ds: { en: DS_EN } }), "pt"), DS_EN);
  assert.equal(dsFor(story({ ds: DS_PT }), "en"), DS_PT);
  assert.equal(dsFor(story({ ds: undefined }), "en"), null);
  assert.equal(titleFor(story(), "en"), "Citigroup PT Cut to $60 from $67 at Argus");
  assert.equal(titleFor(story({ title_en: undefined }), "en"), story().title);
  assert.ok(isDataWire(story()));
  assert.ok(!isDataWire(story({ source: "sec_8k" })));
});

test("inline links: first occurrence of each label, longest first, no overlap; head links stay out", () => {
  const segs = linkify(DS_EN.lead, DS_EN.links);
  assert.deepEqual(segs.map((s) => [s.text, s.link?.label ?? null]), [["Argus", "Argus"], [" cut the target on Citigroup Inc. to $60 from $67. Maintains Buy rating.", null]]);
  const b = linkify(bulletText(DS_EN.bullets[1]), DS_EN.links);
  assert.deepEqual(b.filter((s) => s.link).map((s) => s.text), ["Argus", "rating calls"]);
  assert.equal(b.map((s) => s.text).join(""), bulletText(DS_EN.bullets[1]));
  const overlap = linkify("JP Morgan Chase", [{ label: "JP Morgan", cmd: "x" }, { label: "JP Morgan Chase", cmd: "y" }]);
  assert.deepEqual(overlap.map((s) => [s.text, s.link?.cmd]), [["JP Morgan Chase", "y"]]);
  assert.deepEqual(linkify("", []), [{ text: "" }]);
  assert.deepEqual(linkify("plain", [{ label: "View", cmd: "x", head: true }]), [{ text: "plain" }]);
  assert.equal(bulletTip(DS_EN.bullets[1]), "Method: …");
  assert.equal(bulletTip(DS_EN.bullets[0]), "");
});

test("table: numeric columns right-aligned, a missing value is n/a (n/d in Portuguese)", () => {
  const m = tableModel(DS_EN.table, "en")!;
  assert.equal(m.caption, "Recent rating actions on C US:");
  assert.deepEqual(m.head.map((c) => c.num), [false, false, false, false, true, true]);
  assert.deepEqual(m.rows[0].map((c) => c.text), ["Dec 2", "Argus", "Cuts PT", "Buy", "$60", "n/a"]);
  assert.equal(tableModel(DS_EN.table, "pt")!.rows[0][5].text, "n/d");
  assert.equal(tableModel(null, "en"), null);
  assert.equal(tableModel({ cols: ["A"], rows: [] }, "en"), null);
});

test("body order: link lines, lead, bullets, then the table only on the open row", () => {
  assert.deepEqual(bodyParts(DS_EN, false), ["head", "lead", "bullets"]);
  assert.deepEqual(bodyParts(DS_EN, true), ["head", "lead", "bullets", "caption", "table"]);
  assert.deepEqual(bodyParts(DS_PT, true), ["lead"]);
  assert.deepEqual(bodyParts({ ...DS_EN, table: { ...DS_EN.table!, caption: undefined } }, true).slice(-1), ["table"]);
});

test("kinds turned off hide only Data Wire rows; the combined chip; status lines", () => {
  assert.ok(!kindShown(story(), ["analyst"]));
  assert.ok(kindShown(story(), ["macro"]));
  assert.ok(kindShown(story({ source: "cnbc", dw_kind: undefined }), ["analyst"]));
  assert.equal(chipText(["Markets Live", null, "Brazil", false, "C US"]), "Markets Live, Brazil, C US");
  const lines = statusLines({ gens: { macro: { last_ok: "2026-12-03T12:00:00Z", count: 2 }, analyst: { last_error: "Yahoo 429" } } }, () => "12:00");
  assert.deepEqual(lines, ["analyst: Yahoo 429", "macro: ok 12:00 (2)"]);
  assert.deepEqual(statusLines(null, () => ""), []);
});
