// BRIEF's pure part (src/functions/brief-core.ts): AI overlay, text read aloud, voice choice, hero path, the dual-axis chart
// geometry, archive grouping, section moves, tails and the build decision.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/brief-core.test.ts
import assert from "node:assert/strict";
import {
  archiveGroups, axisLabel, chartGeom, dayShort, xBands, heroPath, jobProgress, minutesText, monthName, moveSection, needsBuild, paragraphText, parseTails, partText,
  pick, pinAfterEdit, showsBuilt, railIds, shouldAnnounce, shownHero, shownSections, speechPlan, speechSeconds, stepChunks, voiceFor,
  type AiRewrite, type Body, type Chart, type EditionRow, type Paragraph, type Section,
} from "../src/functions/brief-core.ts";

const par = (lead: string, ...texts: string[]): Paragraph => ({ lead, kind: "story", parts: texts.map((text, i) => ({ text, ref: i + 1 })) });
const sec = (id: string, pt: string, en: string, ps: Paragraph[]): Section => ({ id, title: [pt, en], paragraphs: ps });
const body: Body = {
  v: 1, lang: "pt", day: "2026-12-03", since: "2026-12-02T10:00:00Z", built_at: "2026-12-03T10:00:00Z", window_h: 24, regions: ["BR"],
  hero: { word: "CAUTELA", word_src: "tone", theme: null, tone: -0.1, lines: [{ text: "Bolsas sem direção", ref: 1 }], spark: [1, 2, 3], spark_symbol: "^BVSP", spark_label: "Ibovespa", image_ref: null },
  items: [], errors: {}, fixture: true, sources: ["stories"],
  sections: [
    sec("need", "Precisa saber", "Need to Know", [par("Juros.", "O Copom manteve a Selic.")]),
    sec("today", "Hoje na agenda", "Coming Today", []),
    sec("macro", "Visão macro", "Macro View", [par("Inflação.", "O IPCA subiu "), { lead: "Câmbio.", kind: "numbers", parts: [{ text: "R$ 5,40", kind: "num", dir: "up" }] }]),
  ],
};
const ai: AiRewrite = {
  hero_word: "ALÍVIO", lines: ["Linha de IA"], sections: { macro: [par("IA.", "Texto reescrito.")] }, dropped: 0, fallback: [], model: "m", cost: 0.01, at: "x", note: "",
};

// ---- pick / AI overlay
assert.equal(pick(["um", "one"], "pt"), "um");
assert.equal(pick(["um", "one"], "en"), "one");
assert.equal(pick(undefined, "en"), "");
assert.equal(shownSections(body, ai, false), body.sections);
assert.equal(shownSections(body, null, true), body.sections);
const withAi = shownSections(body, ai, true);
assert.equal(withAi[0], body.sections[0]);                    // untouched section: same object
assert.equal(withAi[2].paragraphs[0].lead, "IA.");             // rewritten section replaced
assert.equal(body.sections[2].paragraphs[0].lead, "Inflação."); // the edition itself is not mutated
assert.deepEqual(shownHero(body, ai, true), { word: "ALÍVIO", lines: [{ text: "Linha de IA" }] });
assert.deepEqual(shownHero(body, ai, false).word, "CAUTELA");
assert.deepEqual(shownHero(body, { ...ai, hero_word: "", lines: [] }, true), { word: "CAUTELA", lines: body.hero.lines });

// ---- text
assert.equal(paragraphText(body.sections[0].paragraphs[0], "UTC", "pt"), "Juros. O Copom manteve a Selic.");
assert.equal(partText({ text: "10:00", kind: "time", at: "2026-12-03T13:00:00Z" }, "America/Sao_Paulo", "pt"), "10:00");
assert.equal(partText({ text: "13:00", kind: "time", at: "2026-12-03T13:00:00Z" }, "UTC", "en"), "13:00");
assert.equal(partText({ text: "dia todo", kind: "time", at: "2026-12-03" }, "UTC", "pt"), "dia todo"); // date only: kept
assert.equal(partText({ text: "x", kind: "time", at: "garbage" }, "UTC", "pt"), "x");
assert.equal(partText({ text: "h", kind: "time", at: "2026-12-03T13:00:00Z" }, "Not/AZone", "pt").length, 5); // bad zone: local time

// ---- speech plan
const plan = speechPlan(body.sections, "UTC", "en", "CAUTELA", ["Bolsas sem direção"]);
assert.deepEqual(plan[0], { sec: -1, par: -1, text: "Cautela. Bolsas sem direção." });
assert.deepEqual(plan.map((s) => [s.sec, s.par]), [[-1, -1], [0, -1], [0, 0], [2, -1], [2, 0], [2, 1]]); // empty "today" skipped
assert.equal(plan[1].text, "Need to Know.");
assert.equal(plan[5].text, "Câmbio. R$ 5,40");
assert.equal(speechPlan(body.sections, "UTC", "pt").length, 5);  // no hero
assert.ok(stepChunks(plan[2]).length >= 1);
assert.deepEqual(stepChunks({ sec: 0, par: 0, text: "" }), []);
const long = "Frase longa sobre os mercados. ".repeat(80);
assert.ok(stepChunks({ sec: 0, par: 0, text: long }).length > 1, "long paragraphs are split for the speech engine");
const s1 = speechSeconds(plan, 1), s2 = speechSeconds(plan, 2);
assert.ok(s1 > 0 && Math.abs(s1 / s2 - 2) < 1e-9);
assert.ok(speechSeconds(plan, 1, 3) < s1);
assert.equal(speechSeconds(plan, 1, 99), 0);
assert.equal(minutesText(10), "1 min");
assert.equal(minutesText(185), "3 min");

// ---- voice choice
const v = (name: string, lang: string, localService = true) => ({ name, lang, localService });
const voices = [v("Online EN", "en-US", false), v("David", "en-US"), v("Hazel", "en-GB"), v("Maria", "pt-BR"), v("Online PT", "pt-BR", false), v("Joana", "pt_PT")];
assert.equal(voiceFor(voices, "pt")?.name, "Maria");
assert.equal(voiceFor(voices, "en")?.name, "David");
assert.equal(voiceFor(voices, "en", "Hazel")?.name, "Hazel");
assert.equal(voiceFor(voices, "pt", "Joana")?.name, "Joana");   // pt_PT spelled with "_"
assert.equal(voiceFor(voices, "pt", "David")?.name, "Maria");   // a saved voice of another language is ignored
assert.equal(voiceFor([v("David", "en-US"), v("Zira", "en-US")], "pt"), undefined, "Portuguese is never read with an English voice");
assert.equal(voiceFor([], "en"), undefined);
assert.equal(voiceFor([v("Online PT", "pt-BR", false)], "pt")?.name, "Online PT");

// ---- rail and section moves
assert.deepEqual(railIds(body.sections), ["need", "today", "macro"]);
assert.deepEqual(railIds([...body.sections, body.sections[0]]), ["need", "today", "macro"]);
const order = [{ id: "a", on: true }, { id: "b", on: false }, { id: "c", on: true }];
assert.deepEqual(moveSection(order, "b", -1).map((x) => x.id), ["b", "a", "c"]);
assert.deepEqual(moveSection(order, "b", 1).map((x) => x.id), ["a", "c", "b"]);
assert.equal(moveSection(order, "a", -1), order);  // already first: unchanged
assert.equal(moveSection(order, "c", 1), order);
assert.equal(moveSection(order, "zz", 1), order);
assert.deepEqual(order.map((x) => x.id), ["a", "b", "c"], "the input is not mutated");

// ---- hero path
assert.equal(heroPath([], 100, 50), null);
assert.equal(heroPath([1, null, null], 100, 50), null);
const hp = heroPath([10, 11, null, 12], 300, 100)!;
assert.equal(hp.dir, "up");
assert.ok(hp.line.startsWith("M0,96") && hp.line.includes("L300,40"), hp.line);
assert.ok(hp.area.endsWith("L300,100L0,100Z"));
assert.equal(heroPath([12, 11], 100, 100)!.dir, "down");
assert.equal(heroPath([5, 5, 5], 100, 100)!.dir, "flat");

// ---- chart geometry
const x = Array.from({ length: 30 }, (_, i) => `${2024 + Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}-01`);
const ch: Chart = {
  node: "econ_us", title: "Inflação e juros", unit: "%", x, source: "FRED", asof: "2026-06-01",
  series: [
    { id: "a", name: "CPI", values: x.map((_, i) => -1 + i * 0.2) },
    { id: "b", name: "Fed funds", values: x.map((_, i) => (i === 5 ? null : 4 + i * 0.01)) },
  ],
};
const g = chartGeom(ch, 300, 280, "pt", 50, 20);
assert.deepEqual(g.plot, { l: 30, r: 270, t: 50, b: 244 });
assert.equal(g.lines.length, 2);
assert.ok(g.lines[0].startsWith("M30.0,"), g.lines[0]);
assert.equal((g.lines[1].match(/M/g) ?? []).length, 2, "a gap restarts the line");
assert.ok(g.left.length >= 2 && g.right.length >= 2);
assert.ok(g.left.every((tk) => tk.y >= g.plot.t - 1e-9 && tk.y <= g.plot.b + 1e-9));
assert.ok(g.right.some((tk) => tk.label.includes(",")), `pt decimals use a comma: ${g.right.map((tk) => tk.label)}`);
assert.deepEqual(g.years.map((y) => y.label), ["2024", "2025", "2026"]);
assert.equal(g.years[0].x, 30);
assert.ok(g.zero !== null && g.zero > g.plot.t && g.zero < g.plot.b, "left axis crosses zero");
const gOne = chartGeom({ ...ch, series: [ch.series[1]], x: x.slice(2, 8) }, 300, 280, "en");
assert.deepEqual(gOne.right, []);
assert.equal(gOne.zero, null);
assert.deepEqual(gOne.years.map((y) => y.label), [x[2], x[7]]);  // under a year: first and last dates
const gEmpty = chartGeom({ ...ch, series: [{ id: "z", name: "z", values: x.map(() => null) }] }, 300, 280, "en");
assert.deepEqual(gEmpty.left, []);
assert.equal(gEmpty.lines[0], "");
const many = Array.from({ length: 12 * 12 }, (_, i) => `${2010 + Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}-01`);
assert.ok(chartGeom({ ...ch, x: many, series: [{ id: "m", name: "m", values: many.map((_, i) => i) }] }, 300, 280, "en").years.length <= 5);
// x bands: a hairline at each new year, the year centred in its span; under ~14 months, months
const xb = xBands(ch, g, "en");
assert.equal(xb.bounds.length, 2, "2025-01 and 2026-01 start new years");
assert.deepEqual(xb.labels.map((y) => y.label), ["2024", "2025", "2026"]);
assert.ok(xb.labels[0].x > g.plot.l && xb.labels[0].x < xb.bounds[0], "the label sits inside its span");
const short = Array.from({ length: 60 }, (_, i) => new Date(Date.UTC(2026, 8, 1) + i * 86_400_000).toISOString().slice(0, 10));
const xs = xBands({ ...ch, x: short, series: [{ id: "s", name: "s", values: short.map((_, i) => i) }] }, g, "en");
assert.deepEqual(xs.labels.map((y) => y.label), ["Sep", "Oct"]);
assert.equal(xs.bounds.length, 1);
assert.deepEqual(xBands({ ...ch, x: [] }, g, "en"), { bounds: [], labels: [] });
assert.equal(dayShort("2026-12-03", "pt"), "03/12");
assert.equal(dayShort("2026-12-03", "en"), "Dec 3");
assert.equal(axisLabel(1200, "pt", 100), "1.200");
assert.equal(axisLabel(2.5, "pt", 0.5), "2,5");
assert.equal(axisLabel(2.5, "en", 0.5), "2.5");
assert.equal(axisLabel(0, "en", 0.05), "0");

// ---- archive
const row = (id: number, day: string): EditionRow => ({
  id, day, lang: "pt", rev: 1, ts: `${day}T10:00:00Z`, trigger: "schedule", since: null, content: "numbers", hero: "X", lines: [], cost: null, model: null, inbox_id: null, ai_done: false,
});
const groups = archiveGroups([row(5, "2026-12-03"), row(4, "2026-12-01"), row(3, "2026-11-30"), row(2, "2026-11-02"), row(1, "2026-10-31")]);
assert.deepEqual(groups.map((gr) => [gr.month, gr.rows.map((r) => r.id)]), [["2026-12", [5, 4]], ["2026-11", [3, 2]], ["2026-10", [1]]]);
assert.deepEqual(archiveGroups([]), []);
assert.equal(monthName("2026-12", "pt"), "Dezembro de 2026");
assert.equal(monthName("2026-12", "en"), "December 2026");
assert.equal(monthName("bad", "en"), "bad");

// ---- job progress, tails, build decision
assert.deepEqual(jobProgress(null), { done: 0, total: 11, pct: 0 });
assert.deepEqual(jobProgress({ state: "running", done: ["stories", "themes", "quotes"], total: 12 }), { done: 3, total: 12, pct: 25 });
assert.deepEqual(jobProgress({ state: "done", done: Array(20).fill("x"), total: 4 }), { done: 4, total: 4, pct: 100 });
assert.deepEqual(parseTails([]), {});
assert.deepEqual(parseTails(["en"]), { lang: "en" });
assert.deepEqual(parseTails(["PT", "2026-12-02"]), { lang: "pt", day: "2026-12-02" });
assert.deepEqual(parseTails(["2026-12-2", "XX"]), {});
const st = (state: "idle" | "running", busy = false) => ({ today_id: null, status: { state: null, next_at: null, busy, job: { state }, ai: null, background: null, auto_off: null, fixture: false } });
assert.equal(needsBuild(st("idle"), false, false), true);
assert.equal(needsBuild(st("idle"), true, false), false, "asked once per view");
assert.equal(needsBuild(st("idle"), false, true), false, "an explicit day or id never builds");
assert.equal(needsBuild(st("running"), false, false), false);
assert.equal(needsBuild(st("idle", true), false, false), false);
assert.equal(needsBuild({ ...st("idle"), today_id: 7 }, false, false), false);

// ---- "brief ready" notice
const L = { id: 9, trigger: "schedule", notify: true };
assert.equal(shouldAnnounce(L, 8), true);
assert.equal(shouldAnnounce(L, null), false, "first run records only");
assert.equal(shouldAnnounce(L, 9), false);
assert.equal(shouldAnnounce({ ...L, trigger: "open" }, 8), false, "an edition built on opening is not announced");
assert.equal(shouldAnnounce({ ...L, trigger: "manual" }, 8), false);
assert.equal(shouldAnnounce({ ...L, notify: false }, 8), false);
assert.equal(shouldAnnounce({ id: null }, 8), false);

// ---- after an AI rewrite / translation, and when a build ends
assert.deepEqual(pinAfterEdit({ id: null, day: null }, 7), { id: null, day: null });     // the latest stays unpinned
assert.deepEqual(pinAfterEdit({ id: 5, day: null }, 7), { id: 7, day: null });          // an archive edition stays pinned
assert.deepEqual(pinAfterEdit({ id: null, day: "2026-12-02" }, 7), { id: 7, day: null });
assert.equal(showsBuilt(false, false, { state: "done" }), true);
assert.equal(showsBuilt(true, false, { state: "done" }), false);                        // an archive edition on screen, auto build
assert.equal(showsBuilt(true, true, { state: "done" }), true);                          // Build now: show the new edition
assert.equal(showsBuilt(true, true, { state: "failed" }), false);

console.log("brief-core: ok");
