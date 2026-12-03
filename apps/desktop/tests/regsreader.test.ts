// REGS story reader logic without the DOM (functions/regsreader-core.ts): band stamp, deadline and effective text,
// zoom steps, find and quote marks, selection → quote, subscription query and seeds, citation, briefing text, back stack.
import assert from "node:assert/strict";
import {
  autoName, basisText, briefText, citation, clampZoom, cleanQuery, cleanQuote, dayText, daysBetween, deadlineText, effectiveText, markRanges,
  navBack, navMove, navOpen, navStart, parseCodes, policyReason, queryEmpty, quoteParts, referenceText, stamp, subSeeds, titleWords, zoomStep, ZOOMS,
} from "../src/functions/regsreader-core.ts";
import { pieces } from "../src/functions/docv-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

ok("the band stamp is dd/mm/yyyy HH:MM:SS in the display time zone; a bare date is the day", () => {
  assert.equal(stamp("2026-12-03T17:05:09Z", "America/Sao_Paulo"), "03/12/2026 14:05:09");
  assert.equal(stamp("2026-12-03T17:05:09Z", "UTC"), "03/12/2026 17:05:09");
  assert.equal(stamp("2026-01-02", "UTC"), "02/01/2026");
  assert.equal(stamp(null, "UTC"), "");
  assert.equal(stamp("not a date", "UTC"), "");
  assert.equal(stamp("2026-12-03T00:00:00Z", "No/Such_Zone"), "03/12/2026 00:00:00"); // a bad zone falls back to UTC
});

ok("days between two days and the deadline / effective text in both languages", () => {
  assert.equal(daysBetween("2026-12-03", "2026-12-12"), 9);
  assert.equal(daysBetween("2026-12-03", "2026-11-30"), -3);
  assert.equal(daysBetween("2026-12-31", "2027-01-01"), 1);
  assert.equal(daysBetween("2026-12-03", null), null);
  assert.equal(dayText("2026-12-12", "pt"), "12/12/2026");
  assert.equal(dayText("2026-12-12", "en"), "2026-12-12");
  assert.equal(deadlineText("2026-12-12", "2026-12-03", "pt"), "até 12/12/2026 (em 9 dias)");
  assert.equal(deadlineText("2026-12-12", "2026-12-03", "en"), "until 2026-12-12 (in 9 days)");
  assert.equal(deadlineText("2026-12-03", "2026-12-03", "en"), "closes today (2026-12-03)");
  assert.equal(deadlineText("2026-12-04", "2026-12-03", "pt"), "até amanhã (04/12/2026)");
  assert.equal(deadlineText("2026-11-30", "2026-12-03", "en"), "closed 2026-11-30 (3 days ago)");
  assert.equal(deadlineText("2026-12-02", "2026-12-03", "pt"), "encerrado ontem (02/12/2026)");
  assert.equal(effectiveText("2027-01-01", "2026-12-03", "en"), "from 2027-01-01 (in 29 days)");
  assert.equal(effectiveText("2026-12-04", "2026-12-03", "pt"), "a partir de 04/12/2026 (em 1 dia)");
  assert.equal(effectiveText("2026-06-01", "2026-12-03", "pt"), "em vigor desde 01/06/2026");
  assert.equal(effectiveText("2026-12-03", "2026-12-03", "en"), "in force today (2026-12-03)");
});

ok("zoom moves along the listed steps and stays within 75–200 %", () => {
  assert.equal(zoomStep(100, 1), 110);
  assert.equal(zoomStep(100, -1), 90);
  assert.equal(zoomStep(190, 1), 200);
  assert.equal(zoomStep(200, 1), 200);
  assert.equal(zoomStep(75, -1), 75);
  assert.equal(zoomStep(105, 1), 110); // a value between steps goes to the next listed one
  assert.equal(zoomStep(105, -1), 100);
  assert.equal(clampZoom(500), 200);
  assert.equal(clampZoom(10), 75);
  assert.equal(clampZoom(Number.NaN), 100);
  assert.ok(ZOOMS.includes(190) && ZOOMS[0] === 75 && ZOOMS[ZOOMS.length - 1] === 200);
});

ok("find marks every hit, accent- and case-free, with the current one; the index wraps", () => {
  const texts = ["Proposta de Resolução CVM", "Consulta pública sobre a resolução", "nothing"];
  const m = markRanges(texts, "resolucao", 0);
  assert.equal(m.hits, 2);
  assert.equal(m.cur, 0);
  assert.deepEqual(m.ranges[0], [{ s: 12, e: 21, cls: "regsr-hit cur" }]);
  assert.deepEqual(m.ranges[1], [{ s: 25, e: 34, cls: "regsr-hit" }]);
  assert.deepEqual(m.ranges[2], []);
  assert.equal(markRanges(texts, "resolução", 2).cur, 0);
  assert.equal(markRanges(texts, "resolucao", -1).cur, 1);
  assert.equal(markRanges(texts, "  ", 0).hits, 0);
  assert.equal(markRanges(texts, "absent", 0).cur, -1);
  // the pieces of a marked block, as the reader draws them
  assert.deepEqual(pieces(texts[0], m.ranges[0]).map((p) => [p.t, p.cls.join(" ")]), [["Proposta de ", ""], ["Resolução", "regsr-hit cur"], [" CVM", ""]]);
});

ok("a saved quote marks its first occurrence; a multi-line quote marks each line in order", () => {
  const texts = ["The Commission proposes a rule.", "Comments are due in 60 days.", "The rule applies to brokers.", "The rule applies to brokers."];
  const m = markRanges(texts, "", 0, [{ id: "n1", quote: "proposes a rule", cls: "regsr-hl y" }]);
  assert.deepEqual(m.ranges[0], [{ s: 15, e: 30, cls: "regsr-hl y", id: "n1" }]);
  const multi = markRanges(texts, "", 0, [{ id: "n2", quote: "due in 60 days.\nThe rule applies", cls: "regsr-cm" }]);
  assert.deepEqual(multi.ranges[1], [{ s: 13, e: 28, cls: "regsr-cm", id: "n2" }]);
  assert.deepEqual(multi.ranges[2], [{ s: 0, e: 16, cls: "regsr-cm", id: "n2" }]);
  assert.deepEqual(multi.ranges[3], []);
  // a quote not in the text marks nothing; find and quotes mark together
  const both = markRanges(texts, "rule", 1, [{ id: "n3", quote: "not there", cls: "regsr-hl g" }, { id: "n4", quote: "brokers", cls: "regsr-hl b" }]);
  assert.equal(both.hits, 3);
  assert.deepEqual(both.ranges[2].map((r) => r.cls).sort(), ["regsr-hit cur", "regsr-hl b"]); // hit 2 of 3 is the current one
  assert.deepEqual(both.ranges[3].map((r) => r.cls), ["regsr-hit"]);
  assert.deepEqual(quoteParts("  one line  of text "), ["one line of text"]);
  assert.deepEqual(quoteParts("first line\n\nab\nsecond line"), ["first line", "second line"]);
  assert.deepEqual(quoteParts(""), []);
});

ok("a quote made in a given block (and offset) is marked there, not at its first occurrence", () => {
  const texts = ["Summary: keep possession or control.", "Abstract: possession or control of assets; possession or control again.", "Other"];
  const quote = "possession or control";
  // made in the abstract, at the second occurrence of that block
  const m = markRanges(texts, "", 0, [{ id: "a", quote, cls: "regsr-hl y", at: "Abstract: possessio", o: 44 }]);
  assert.deepEqual(m.ranges[0], []);
  assert.deepEqual(m.ranges[1], [{ s: 43, e: 64, cls: "regsr-hl y", id: "a" }]);
  // the block without an offset: its first occurrence; a block that is gone: the first occurrence anywhere
  assert.deepEqual(markRanges(texts, "", 0, [{ id: "b", quote, cls: "c", at: "Abstract:" }]).ranges[1], [{ s: 10, e: 31, cls: "c", id: "b" }]);
  assert.deepEqual(markRanges(texts, "", 0, [{ id: "c", quote, cls: "c", at: "Gone paragraph" }]).ranges[0], [{ s: 14, e: 35, cls: "c", id: "c" }]);
});

ok("a selection becomes a clean quote", () => {
  assert.equal(cleanQuote("  The rule\t applies \r\n\n  to brokers  "), "The rule applies\nto brokers");
  const long = "word ".repeat(200);
  const q = cleanQuote(long, 600);
  assert.ok(q.length <= 600 && q.endsWith("word"));
  assert.equal(cleanQuote("x".repeat(700), 600).length, 600);
});

ok("subscription codes and queries are cleaned; an empty query is refused", () => {
  assert.deepEqual(parseCodes("sec, cftc;FED  sec, bad-code, "), ["SEC", "CFTC", "FED"]);
  assert.deepEqual(cleanQuery({ q: "  basel   iii ", reg: ["sec", "SEC", " "], area: ["Crypto"], type: [], jur: ["us"] }),
    { q: "basel iii", jur: ["US"], reg: ["SEC"], area: ["crypto"] });
  assert.ok(queryEmpty(cleanQuery({ q: "  ", reg: [] })));
  assert.ok(!queryEmpty({ area: ["aml"] }));
});

ok("a subscription is named from its query", () => {
  const meta = { areas: { crypto: ["Cripto", "Crypto"] as [string, string] }, types: { final: ["Regra final", "Final rule"] as [string, string] } };
  assert.equal(autoName({ reg: ["SEC"], area: ["crypto"], q: "staking" }, "pt", meta), "SEC · Cripto · staking");
  assert.equal(autoName({ type: ["final"] }, "en", meta), "Final rule");
  assert.equal(autoName({}, "en"), "Subscription");
  assert.ok(autoName({ q: "x".repeat(80) }, "pt").length <= 60);
});

ok("title words skip short and generic words, keep acronyms and numbers", () => {
  assert.deepEqual(titleWords("SEC Proposes Amendments to Rule 15c3-3 on Customer Protection"), ["SEC", "Proposes", "Amendments", "15c3-3"]);
  assert.deepEqual(titleWords("Resolução CVM 230 dispõe sobre fundos de investimento", 3), ["Resolução", "CVM", "230"]);
  assert.deepEqual(titleWords("Notice: Statement about the update", 3), []);
});

ok("subscription seeds of an item: regulator, regulator + area, area, reference, title words", () => {
  const it = { regulator: "ESMA", areas: ["crypto", "market"], ref: "ESMA75-453128700-1", title: "Consultation on MiCA stablecoin guidelines" };
  const s = subSeeds(it, "en", (id) => (id === "crypto" ? ["Cripto", "Crypto"] : undefined));
  assert.deepEqual(s.map((x) => x.query), [{ reg: ["ESMA"] }, { reg: ["ESMA"], area: ["crypto"] }, { area: ["crypto"] }, { q: "\"ESMA75-453128700-1\"" }, { q: "Consultation MiCA stablecoin" }]);
  assert.equal(s[1].name, "ESMA · Crypto");
  assert.equal(s[2].label, "Area: Crypto (every regulator)");
  assert.equal(subSeeds({ regulator: "BCB", areas: [], ref: null, title: "a b" }, "pt").length, 1);
});

ok("citation and reference text", () => {
  const it = { publisher: "Securities and Exchange Commission", regulator: "SEC", title: "Rule on X.", ref: "File No. S7-2026-40", published_at: "2026-12-03T15:00:00Z", first_seen: "2026-12-03T15:05:00Z", url: "https://www.sec.gov/x" };
  assert.equal(citation(it, "pt"), "Securities and Exchange Commission (SEC). Rule on X. File No. S7-2026-40. 03/12/2026. Disponível em: https://www.sec.gov/x");
  assert.equal(citation({ ...it, publisher: "SEC", ref: null, published_at: null }, "en"), "SEC. Rule on X. 2026-12-03. Available at: https://www.sec.gov/x");
  // The day of the band (display zone): 01:30Z on Dec 4 is still Dec 3 in Brasília; a bare day stays the source's.
  assert.equal(citation({ ...it, ref: null, published_at: "2026-12-04T01:30:00Z" }, "en", "America/Sao_Paulo"), "Securities and Exchange Commission (SEC). Rule on X. 2026-12-03. Available at: https://www.sec.gov/x");
  assert.equal(citation({ ...it, ref: null, published_at: "2026-12-04" }, "en", "America/Sao_Paulo"), "Securities and Exchange Commission (SEC). Rule on X. 2026-12-04. Available at: https://www.sec.gov/x");
  assert.equal(referenceText(it), "File No. S7-2026-40\nSEC: Rule on X.\nhttps://www.sec.gov/x");
  assert.equal(referenceText({ ...it, ref: null }), "SEC: Rule on X.\nhttps://www.sec.gov/x");
  assert.match(policyReason("brief", "en"), /AI briefing/);
  assert.match(policyReason("none", "pt"), /site do regulador/);
});

ok("the briefing basis and the briefing as text", () => {
  assert.equal(basisText({ basis: "document", source: { url: null, chars: 45210, truncated: true } }, "pt"), "Base: texto oficial (45.210 caracteres, truncado)");
  assert.equal(basisText({ basis: "lead" }, "en"), "Basis: title and lead");
  assert.equal(basisText({}, "en"), "");
  const txt = briefText({ summary: "S.", context: "C.", changes: ["a"], affected: [], dates: [{ label: "Comments", date: "2027-01-15" }, { label: "Compliance", date: null }], next_steps: "N." }, "en", "Title");
  assert.equal(txt, "Title\nSummary: S.\nContext: C.\nWhat changes:\n- a\nKey dates:\n- Comments: 2027-01-15\n- Compliance: not stated in the source\nNext steps: N.");
});

ok("previous / next and the back stack of related items", () => {
  let s = navStart<string>(1);
  assert.equal(navMove(s, -2, 5), null);
  assert.equal(navMove(s, 4, 5), null);
  s = navOpen(s, "rel-a");
  s = navOpen(s, "rel-b");
  assert.deepEqual([s.i, s.extra, s.back.length], [1, "rel-b", 2]);
  const b1 = navBack(s)!;
  assert.deepEqual([b1.i, b1.extra], [1, "rel-a"]);
  const b2 = navBack(b1)!;
  assert.deepEqual([b2.i, b2.extra, b2.back.length], [1, null, 0]);
  assert.equal(navBack(b2), null);
  const next = navMove(s, 1, 5)!;
  assert.deepEqual([next.i, next.extra, next.back.length], [2, null, 0]);
});

console.log(`regsreader: ${n} tests passed`);
