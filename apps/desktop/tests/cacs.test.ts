import assert from "node:assert/strict";
import { test } from "node:test";
import { mergeEvents, splitAt } from "../src/functions/cacs-core.ts";

const t = (_pt: string, en: string) => en;
// shapes captured from /api/ern/WEGE3, /api/div/WEGE3 and /api/events/WEGE3 on 2026-11-25
const ern = { market: "BR", kind_names: { DFP: "DFP (annual)", AGO: "AGO" }, upcoming: [
  { kind: "DFP", period: "4T26", date: "2027-02-24", status: "estimado", basis: "DFP 4T25 entregue em 2026-02-25 + 52 semanas" },
  { kind: "AGO", period: null, date: "2027-04-27", status: "oficial" }],
  history: [{ kind: "ITR", period: "3T26", release: "2026-10-21", doc_title: "Release de Resultados 3T26", r1: -0.0548, link: "x" }] };
const div = { source: "brapi", items: [{ ex_date: "2026-09-18", pay_date: "2027-03-10", rate: 0.107212121, label: "JCP" }] };
const ev = { source: "brapi", items: [{ date: "2021-04-27", label: "DESDOBRAMENTO", factor: 2, text: "2 para 1" }] };

test("events of the three sources are merged and split at today", () => {
  const all = mergeEvents(ern, div, ev, t);
  assert.equal(all.length, 6);
  const { ahead, past } = splitAt(all, "2026-11-25");
  assert.deepEqual(ahead.map((e) => [e.date, e.kind, e.status]), [["2027-02-24", "earn", "estimated"], ["2027-03-10", "div", "official"], ["2027-04-27", "meet", "official"]]);
  assert.deepEqual(past.map((e) => e.date), ["2026-10-21", "2026-09-18", "2021-04-27"]);
  assert.match(past[0].detail, /D\+1 -5\.5%/);
  assert.equal(past[1].detail, "JCP 0.107212 · payment 2027-03-10");
  assert.equal(past[2].detail, "2 para 1 × 2");
});

test("a source that failed leaves the others; an estimate that passed is dropped", () => {
  assert.equal(mergeEvents(null, div, null, t).length, 2);
  assert.equal(splitAt(mergeEvents(ern, null, null, t), "2027-03-01").past.some((e) => e.status === "estimated" || e.date === "2027-02-24"), false);
  assert.deepEqual(mergeEvents(null, null, null, t), []);
});
