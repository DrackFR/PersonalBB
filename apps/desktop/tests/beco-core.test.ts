// Run: node --experimental-strip-types --no-warnings tests/beco-core.test.ts
import assert from "node:assert/strict";
const C = await import("../src/functions/beco-core.ts");

// ---- tails
assert.deepEqual(C.parseTails([]), { kind: "all", range: "2Y", tab: "DOCS", window: 90 });
assert.deepEqual(C.parseTails(["statements", "5y", "method", "W180"]), { kind: "statement", range: "5Y", tab: "METHOD", window: 180 });
assert.deepEqual(C.parseTails(["ATAS", "MAX", "SPEAKERS", "W5", "XYZ"]), { kind: "minutes", range: "MAX", tab: "SPEAKERS", window: 90 }, "W5 is below the worker's 7-day minimum");
for (const st of [C.DEFAULT_STATE, { kind: "speech", range: "1Y", tab: "SPEAKERS", window: 30 }, { kind: "testimony", range: "MAX", tab: "METHOD", window: 365 }] as const) {
  assert.deepEqual(C.parseTails(C.toTails(st as any)), st, "toTails round-trips");
}
assert.deepEqual(C.toTails(C.DEFAULT_STATE), []);

// ---- periods
assert.deepEqual(C.periodOf("1Y", "2026-12-03"), { from: "2025-12-03", to: "2026-12-03" });
assert.deepEqual(C.periodOf("2Y", "2026-12-03"), { from: "2024-12-03", to: "2026-12-03" });
{
  const p = C.periodOf("MAX", "2026-12-03");
  assert.equal(C.dayNum(p.to) - C.dayNum(p.from), 2196, "MAX = the worker's 6 × 366-day limit");
  assert.equal(C.periodOf("MAX", "2007-06-01").from, "2006-01-01", "never before the archive starts");
}
assert.equal(C.isoOf(C.dayNum("2024-02-29")), "2024-02-29");
assert.ok(Number.isNaN(C.dayNum("nope")));

// ---- colour scale
assert.deepEqual(C.tone(null), { side: "none", mix: 0 });
assert.deepEqual(C.tone(undefined), { side: "none", mix: 0 });
assert.equal(C.tone(0).side, "flat", "zero is a real score: flat, not missing");
assert.equal(C.tone(0.03).side, "flat");
assert.equal(C.tone(0.5).side, "hawk");
assert.equal(C.tone(-0.5).side, "dove");
assert.equal(C.tone(1).mix, 60, "capped so the primary text stays readable");
assert.equal(C.tone(-1).mix, 60);
assert.equal(C.tone(0.05).mix, 15);
assert.ok(C.tone(0.2).mix < C.tone(0.8).mix, "stronger scores get more colour");
assert.equal(C.tone(0.06).mix % 5, 0, "steps of 5 %");
assert.equal(C.tone(2).mix, 60, "clamped");

assert.equal(C.signed(0.5295), "+0.53");
assert.equal(C.signed(-0.48, 2, ","), "−0,48");
assert.equal(C.signed(0), "0.00");
assert.equal(C.signed(-0.001), "0.00", "a value that rounds to zero has no sign");
assert.equal(C.signed(null), "—");

// ---- highlight segmentation
{
  const text = "While uncertainty remains elevated owing, in part, to geopolitical developments, domestic spending has been resilient.";
  const m = { start: 90, end: 117, text: "spending has been resilient", polarity: "hawk", weight: 1, topic: "growth", rule: "growth:up", kind: "pair", negated: false, intensity: 1 } as const;
  const seg = C.segments(text, [m as any]);
  assert.equal(seg.map((s) => s.text).join(""), text, "pieces join back into the sentence");
  assert.equal(seg.length, 3);
  assert.equal(seg[1].text, "spending has been resilient");
  assert.equal(seg[1].m, m);
  assert.equal(seg[0].m, null);
}
{
  const text = "Inflation remains elevated.";
  const a = { start: 0, end: 26, polarity: "hawk" } as any, b = { start: 10, end: 20, polarity: "dove" } as any;
  const seg = C.segments(text, [b, a]);
  assert.deepEqual(seg.map((s) => s.text), ["Inflation remains elevated", "."], "overlaps dropped, earlier/longer kept");
  assert.equal(seg[0].m, a);
}
{
  const seg = C.segments("abc", [{ start: -5, end: 99 } as any]);
  assert.deepEqual(seg.map((s) => [s.text, !!s.m]), [["abc", true]], "offsets clamped to the text");
  assert.deepEqual(C.segments("abc", [{ start: 2, end: 2 } as any]).map((s) => s.text), ["abc"], "empty match ignored");
  assert.deepEqual(C.segments("", []).map((s) => s.text), [""]);
  assert.deepEqual(C.segments("plain", null).map((s) => [s.text, s.m]), [["plain", null]]);
}
{
  const sents = [
    { i: 0, text: "a", hawk: 1, dove: 0, score: 1, matches: [{ start: 0, end: 1, weight: 1 } as any] },
    { i: 1, text: "b", hawk: 2, dove: 0, score: 1, matches: [{ start: 0, end: 1, weight: 2 } as any, { start: 0, end: 1, weight: 1 } as any] },
  ];
  const all = C.allMatches(sents as any);
  assert.deepEqual(all.map((x) => [x.s, x.m.weight]), [[1, 2], [0, 1], [1, 1]], "strongest first, then text order");
}

// ---- chart layout
{
  const pts = [
    { date: "2026-01-01", score: 1, kind: "statement", rolling: 1, url: "a" },
    { date: "2026-07-02", score: -0.5, kind: "speech", rolling: 0.25, url: "b" },
    { date: "2026-12-31", score: 0, kind: "minutes", rolling: null, url: "c" },
    { date: "2027-06-01", score: 1, kind: "speech", rolling: 1, url: "out of range" },
  ];
  const L = C.layoutChart(pts, "2026-01-01", "2026-12-31", { w: 400, h: 220, padL: 0, padR: 40, padT: 10, padB: 10 });
  assert.equal(L.bars.length, 3, "points outside the period are left out");
  assert.equal(L.x("2026-01-01"), 0);
  assert.equal(L.x("2026-12-31"), 360);
  assert.equal(L.y(1), 10);
  assert.equal(L.y(-1), 210);
  assert.equal(L.zeroY, 110);
  assert.equal(L.y(5), 10, "clamped to the scale");
  const [b0, b1, b2] = L.bars;
  assert.equal(b0.side, "hawk");
  assert.equal(b0.y, 10);
  assert.equal(b0.h, 100, "a hawkish bar rises from zero to the score");
  assert.equal(b1.side, "dove");
  assert.equal(b1.y, 110, "a dovish bar hangs from zero");
  assert.equal(b1.h, 50);
  assert.equal(b2.side, "flat");
  assert.equal(b2.h, 1);
  assert.equal(b1.i, 1, "a bar knows its point");
  assert.ok(b0.w >= 1.5 && b0.w <= 7);
  assert.match(L.line, /^M0\.0,10\.0L/);
  assert.equal((L.line.match(/[ML]/g) ?? []).length, 2, "a null rolling value ends the line");
  assert.deepEqual(L.yTicks.map((t) => t.v), [1, 0.5, 0, -0.5, -1]);
  assert.deepEqual(L.xs, [L.x("2026-01-01"), L.x("2026-07-02"), L.x("2026-12-31")]);
  const two = pts.slice(0, 2);
  const T = C.layoutChart(two, "2026-01-01", "2026-12-31", { w: 400, h: 220, padL: 0, padR: 40, padT: 10, padB: 10 }, { date: "2026-12-31", rolling: 0.5 });
  assert.equal(T.bars.length, 2, "the tail adds no bar");
  assert.match(T.line, /L360\.0,60\.0$/, "the tail extends the line to its day");
  assert.equal(C.layoutChart(two, "2026-01-01", "2026-12-31", { w: 400, h: 220, padL: 0, padR: 40, padT: 10, padB: 10 }, { date: "2026-03-01", rolling: 0.5 }).line,
    C.layoutChart(two, "2026-01-01", "2026-12-31", { w: 400, h: 220, padL: 0, padR: 40, padT: 10, padB: 10 }).line, "a tail before the last point is ignored");
}
{
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const x = (iso: string) => C.dayNum(iso);
  const m1 = C.xTicks("2025-12-03", "2026-12-03", x, MON);
  assert.equal(m1.length, 12, "monthly ticks for a year");
  assert.equal(m1[0].iso, "2026-01-01");
  assert.equal(m1[0].year, "2026");
  assert.equal(m1[1].year, null);
  const q = C.xTicks("2024-12-03", "2026-12-03", x, MON);
  assert.deepEqual(q.map((t) => t.label), ["Jan", "Apr", "Jul", "Oct", "Jan", "Apr", "Jul", "Oct"], "quarterly for two years");
  assert.deepEqual(q.filter((t) => t.year).map((t) => t.year), ["2025", "2026"]);
  const h = C.xTicks("2020-12-03", "2026-12-03", x, MON);
  assert.ok(h.every((t) => t.label === "Jan" || t.label === "Jul"), "half-yearly for six years");
  assert.ok(h.every((t, i) => !i || t.x > h[i - 1].x));
}
assert.equal(C.nearest([], 3), -1);
assert.equal(C.nearest([0, 10, 20], 14), 1);
assert.equal(C.nearest([0, 10, 20], 16), 2);
assert.equal(C.nearest([0, 10, 20], -50), 0);
assert.equal(C.nearest([0, 10, 20], 99), 2);
assert.deepEqual(C.statementMarks([
  { kind: "speech", date: "2026-02-01", score: 1, url: "s" },
  { kind: "statement", date: "2026-03-18", score: null, url: "b" },
  { kind: "statement", date: "2026-01-28", score: -0.33, url: "a" },
  { kind: "statement", date: "2020-01-01", score: 1, url: "old" },
], "2025-12-03", "2026-12-03"), [{ date: "2026-01-28", score: -0.33, url: "a" }, { date: "2026-03-18", score: null, url: "b" }]);

// ---- sparkline / bars
assert.deepEqual(C.sparkData([{ rolling: 1 }, { rolling: null }, { rolling: 2 }]), [1, 2]);
{
  const many = Array.from({ length: 500 }, (_, i) => ({ rolling: i }));
  const s = C.sparkData(many, 50);
  assert.equal(s.length, 50);
  assert.equal(s[0], 0);
  assert.equal(s[49], 499, "the last value is kept");
}
assert.equal(C.divBar(null), null);
assert.deepEqual(C.divBar(1), { left: 50, width: 50, side: "hawk" });
assert.deepEqual(C.divBar(-0.5), { left: 25, width: 25, side: "dove" });
assert.equal(C.divBar(0)!.side, "flat");

// ---- documents
assert.equal(C.docState({ scored: false, score: null, in_index: false }), "pending");
assert.equal(C.docState({ scored: true, score: null, in_index: false }), "nosignal");
assert.equal(C.docState({ scored: true, score: 0.2, in_index: false }), "nosignal", "too few cues");
assert.equal(C.docState({ scored: true, score: 0, in_index: true }), null, "a zero score in the index is a score");
{
  const docs = [
    { kind: "speech", date: "2026-01-02", speaker: "A", in_index: true },
    { kind: "statement", date: "2026-03-01", speaker: "FOMC", in_index: true },
    { kind: "speech", date: "2026-02-01", speaker: "B", in_index: false },
    { kind: "other", date: "2026-02-03", speaker: "B", in_index: true },
  ] as any[];
  assert.deepEqual(C.kindCounts(docs), { all: 4, statement: 1, minutes: 0, speech: 2, testimony: 0 });
  assert.deepEqual(C.filterDocs(docs).map((d) => d.date), ["2026-03-01", "2026-02-03", "2026-02-01", "2026-01-02"], "newest first");
  assert.deepEqual(C.filterDocs(docs, { speaker: "B", indexOnly: true }).map((d) => d.date), ["2026-02-03"]);
}

// ---- hub
{
  const t = C.tiles([{ fn: "FEDS", title: ["x", "x"], what: ["pt", "en"] }, { fn: "NEWFN", title: ["Nova", "New"], what: ["a", "b"] }]);
  assert.deepEqual(t.slice(0, 9).map((x) => x.code), ["WMA", "ECFC", "ECTR", "ECO", "ECST", "FEDS", "SURP", "WIRP", "NOWC"], "the reference's order");
  assert.deepEqual(t.map((x) => x.n), t.map((_, i) => i + 1), "numbered from 1");
  assert.deepEqual(t[5].what, ["pt", "en"], "the worker's description wins");
  assert.deepEqual(t[5].title, ["Sentimento do Fed", "Fed Sentiment"], "the hub's own title");
  assert.equal(t[t.length - 1].fn, "NEWFN", "unknown directory entries are appended");
  assert.equal(C.tiles(null).length, C.TILE_ORDER.length);
}
{
  const now = Date.parse("2026-12-03T12:00:00Z");
  const ev = (at: string | null, date: string, id: string) => ({ id, at, date, country: "US", title: [id, id] as [string, string], importance: 3 });
  const up = C.upcoming([ev("2026-12-04T13:30:00Z", "2026-12-04", "nfp"), ev("2026-12-03T10:00:00Z", "2026-12-03", "past"),
    ev(null, "2026-12-03", "today-no-time"), ev("2026-12-03T15:00:00Z", "2026-12-03", "ism")], now);
  assert.deepEqual(up.map((e) => e.id), ["ism", "today-no-time", "nfp"], "past dropped, soonest first, an untimed event counts until its day ends");
  assert.equal(C.upcoming(null, now).length, 0);
  assert.equal(C.upcoming(Array.from({ length: 40 }, (_, i) => ev(null, "2026-12-05", String(i))), now, 25).length, 25);
  assert.deepEqual(C.perDay([ev(null, "2026-12-03", "a"), ev(null, "2026-12-03", "b"), ev(null, "2026-12-09", "c"), ev(null, "2026-12-10", "late")], "2026-12-03"), [2, 0, 0, 0, 0, 0, 1]);
}
assert.equal(C.figText({ text: "90k", value: 90 }), "90k");
assert.equal(C.figText({ text: null, value: 4.1 }), "4.1");
assert.equal(C.figText(null), "—");
assert.equal(C.figText({ value: null }), "—", "missing is never zero");

// ---- BECO polling: a ready headline does not stop the polls while the FEDS download is still reading
assert.equal(C.hubWaiting({ loading: [], fedsent: { status: "ok", building: true } }), true, "partial index: keep polling");
assert.equal(C.hubWaiting({ loading: [], fedsent: { status: "ok", building: false } }), false);
assert.equal(C.hubWaiting({ loading: ["calendar"], fedsent: { status: "ok" } }), true);
assert.equal(C.hubWaiting({ loading: [], fedsent: { status: "loading" } }), true);
assert.equal(C.hubWaiting(null), false);
assert.equal(C.pollCap({ status: "ok", building: true }), 120);
assert.equal(C.pollCap({ status: "ok" }), 30);
assert.equal(C.fedReload({ status: "ok", building: true }, false), true);
assert.equal(C.fedReload({ status: "ok", building: false }, false), true, "one more read after the download ends");
assert.equal(C.fedReload({ status: "ok", building: false }, true), false, "then the index is final");
assert.equal(C.fedReload({ status: "loading" }, false), false);

console.log("beco-core ok");
