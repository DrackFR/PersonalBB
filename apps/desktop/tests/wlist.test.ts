import assert from "node:assert/strict";
import { test } from "node:test";
import { freeName, noteVersion, plainText, readShared, SAME_EDIT_MS, shareText, shortDate, versionDiff, withNumbers, type Version } from "../src/functions/wlist-core.ts";
import { TEMPLATES, typedTickers } from "../src/functions/wsltemplates.ts";

const sheet = { name: "BANKS", tickers: ["ITUB4", "BBDC4", "JPM.US"], cols: ["last", "r1d", "f_0123456789abcdef"],
  groups: { groups: [{ id: "g1", name: "Brasil" }, { id: "g2", name: "EUA" }], of: { ITUB4: "g1", BBDC4: "g1", "JPM.US": "g2" } }, group: { on: true, n: 10, by: "custom" } };

test("a shared file reads back the same sheet, without the sender's formula columns", () => {
  const back = readShared(shareText([sheet], "2026-11-25T12:00:00Z"));
  assert.equal(back.length, 1);
  assert.deepEqual(back[0].tickers, sheet.tickers);
  assert.deepEqual(back[0].cols, ["last", "r1d"]);
  assert.deepEqual(back[0].groups?.of, sheet.groups.of);
  assert.equal(back[0].group?.by, "custom");
});

test("the message text and a bare list are worksheets too", () => {
  const msg = plainText({ ...sheet, cols: ["last", "r1d"] });
  assert.equal(msg, "W @BANKS ITUB4 BBDC4 JPM.US\n# last r1d");
  const back = readShared(msg);
  assert.equal(back[0].name, "BANKS");
  assert.deepEqual(back[0].cols, ["last", "r1d"]);
  const loose = readShared("ticker\npetr4, vale3; PETR4\n", "MINHA");
  assert.deepEqual(loose, [{ name: "MINHA", tickers: ["PETR4", "VALE3"], cols: null }]);
  assert.deepEqual(readShared("{not json"), []);
  assert.deepEqual(readShared(""), []);
});

test("groups pointing nowhere and bad tickers are dropped", () => {
  const back = readShared(JSON.stringify({ name: "X", tickers: ["OK1", "<script>", "ok2"], groups: { groups: [{ id: "a", name: "A" }], of: { OK1: "a", OK2: "zz" } }, group: { on: true, n: 7, by: "weird" } }));
  assert.deepEqual(back[0].tickers, ["OK1", "OK2"]);
  assert.deepEqual(back[0].groups?.of, { OK1: "a" });
  assert.deepEqual(back[0].group, { on: true, n: 10, by: "rank", avg: false });
});

test("a taken name gets a number, within 20 characters", () => {
  const taken = new Set(["W", "W_2", "ABCDEFGHIJKLMNOPQRST"]);
  assert.equal(freeName("NEW", (n) => taken.has(n)), "NEW");
  assert.equal(freeName("W", (n) => taken.has(n)), "W_3");
  const long = freeName("ABCDEFGHIJKLMNOPQRST", (n) => taken.has(n));
  assert.equal(long, "ABCDEFGHIJKLMNOPQR_2");
  assert.ok(long.length <= 20);
});

test("versions: no duplicate, quick edits merge, at most twenty", () => {
  type S = { list: string[]; cols: string[] | null };
  const at = (ms: number) => new Date(Date.UTC(2026, 10, 25) + ms).toISOString();
  let log: Version<S>[] = [];
  log = noteVersion(log, { list: ["A"], cols: null }, at(0));
  log = noteVersion(log, { list: ["A", "B"], cols: null }, at(10 * 60_000));
  assert.equal(log.length, 2);
  assert.equal(noteVersion(log, { list: ["A", "B"], cols: null }, at(11 * 60_000)), log);
  log = noteVersion(log, { list: ["A", "B", "C"], cols: null }, at(10 * 60_000 + SAME_EDIT_MS / 2));
  assert.equal(log.length, 2);
  assert.deepEqual(log[1].s.list, ["A", "B", "C"]);
  for (let i = 0; i < 30; i++) log = noteVersion(log, { list: [`X${i}`], cols: null }, at(3_600_000 * (i + 1)));
  assert.equal(log.length, 20);
  assert.deepEqual(versionDiff({ list: ["A", "B"], cols: ["last"] }, { list: ["B", "C"], cols: ["r1d"] }), { added: ["C"], removed: ["A"], cols: true });
  assert.deepEqual(versionDiff(null, { list: ["A"], cols: null }), { added: ["A"], removed: [], cols: false });
});

test("lists are numbered once, in order, and keep their number", () => {
  const m = withNumbers({ OLD: { no: 4, created: "2026-01-01" } }, ["PRINCIPAL", "OLD", "NEW"]);
  assert.deepEqual([m.PRINCIPAL.no, m.OLD.no, m.NEW.no], [5, 4, 6]);
  assert.equal(m.OLD.created, "2026-01-01");
  assert.deepEqual(withNumbers(m, ["NEW", "LATER"]).LATER.no, 7);
  assert.equal(shortDate("2026-11-25T10:00:00Z", true), "11/25/26");
  assert.equal(shortDate("2026-11-25", false), "25/11/26");
  assert.equal(shortDate(undefined, false), "—");
});

test("sample worksheets are sound: unique numbers and list names, a source of securities each", () => {
  const ns = new Set(TEMPLATES.map((x) => x.n)), lists = new Set(TEMPLATES.map((x) => x.list));
  assert.equal(ns.size, TEMPLATES.length);
  assert.equal(lists.size, TEMPLATES.length);
  for (const x of TEMPLATES) {
    assert.match(x.list, /^[A-Z0-9_-]{1,20}$/, x.id);
    assert.ok(x.members || typedTickers(x).length, `${x.id} holds nothing`);
    assert.ok(!(x.members && x.groups), `${x.id}: members and groups`);
    assert.ok(x.cols.length > 0 && x.cols.length <= 14, x.id);
    assert.ok(x.cats.length > 0, x.id);
  }
});
