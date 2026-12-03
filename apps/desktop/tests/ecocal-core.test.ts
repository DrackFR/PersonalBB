// Run: node --experimental-strip-types --no-warnings tests/ecocal-core.test.ts
import assert from "node:assert/strict";
const C = await import("../src/functions/ecocal-core.ts");

// ---- figures in the calendar's own style (worker: globalcal.value_text)
assert.equal(C.fmtVal({ value: -137, unit: "$", scale: "B" }, 1), "-$137.0b");
assert.equal(C.fmtVal({ value: -7874, unit: null, scale: "M" }, 0), "-7874m");
assert.equal(C.fmtVal({ value: 0.3, unit: "%", scale: null }, 1), "0.3%");
assert.equal(C.fmtVal({ value: 7.739, unit: null, scale: "M" }, 3), "7.739m");
assert.equal(C.fmtVal({ value: 8.6, unit: "$", scale: "B" }, 2), "$8.6b", "never more decimals than the figure has");
assert.equal(C.fmtVal({ value: 55, unit: null, scale: null }, 1), "55.0", "one decimal kept when the row uses decimals");
assert.equal(C.fmtVal({ value: 12.6, unit: "BRL", scale: "B" }, 1), "12.6b BRL");
assert.equal(C.fmtVal({ value: 195, unit: null, scale: "K" }, 0), "195k");
assert.equal(C.fmtVal({ value: -0.0001, unit: "%", scale: null }, 1), "0.0%", "negative zero prints without the sign");
assert.equal(C.fmtVal({ value: 1.25, unit: "%" }, 2, ","), "1,25%", "decimal comma in Portuguese");
assert.equal(C.fmtVal({ value: 189500, unit: "pedidos" }, 2), "190k");
assert.equal(C.fmtVal({ value: 98.5, unit: "mil" }, 1), "98.5k");
assert.equal(C.fmtVal(null, 1), "--");
assert.equal(C.fmtVal({ value: null }, 1), "--", "missing never becomes zero");
assert.equal(C.decimals(9.32), 2);
assert.equal(C.decimals(7), 0);
assert.equal(C.plain({ value: 1.5, scale: "K" }), 1500);

// ---- survey, surprise, relevance
const ev = (o: Partial<import("../src/functions/ecocal-core.ts").CalEvent>) =>
  ({ id: "x", at: "2026-05-05T14:00:00Z", date: "2026-05-05", country: "US", title: ["Índice", "Index"], ...o }) as import("../src/functions/ecocal-core.ts").CalEvent;
assert.equal(C.surpriseOf(ev({ actual: { value: 51.6 }, survey: { value: 50.2 } })), 1.4);
assert.equal(C.surpriseOf(ev({ actual: { value: 51.6 }, consensus: { value: 50.2 } })), 1.4, "legacy consensus when no survey");
assert.equal(C.surpriseOf(ev({ actual: { value: 0.3, unit: "%" }, survey: { value: 0.2, unit: "$" } })), null, "units disagree");
assert.equal(C.surpriseOf(ev({ actual: { value: 1.5, scale: "M" }, survey: { value: 1400, scale: "K" } })), 0.1, "scales reconciled");
assert.equal(C.surpriseOf(ev({ actual: null, survey: { value: 1 } })), null);
assert.equal(C.relevanceOf({ relevance: 3 }), 3);
assert.equal(C.relevanceOf({ importance: 3 }), 4, "importance 1–3 + 1");
assert.equal(C.relevanceOf({}), 1);
assert.deepEqual(C.relBars(2), [true, true, false, false]);

// ---- period labels
assert.equal(C.periodLabel({ period_label: "Apr", preliminary: false, title: ["", "S&P Global Composite PMI Final"] }, "en"), "Apr F");
assert.equal(C.periodLabel({ period_label: "Nov", preliminary: true, title: ["", "HICP"] }, "en"), "Nov P");
assert.equal(C.periodLabel({ period_label: "Nov P", title: ["", "HICP Prel"] }, "en"), "Nov P", "no double suffix");
assert.equal(C.periodLabel({ period_label: "Oct", title: ["", "JOLTS"] }, "pt"), "Out");
assert.equal(C.periodLabel({ ref: "10/2026", title: ["", "IPCA"] }, "en"), "Oct");
assert.equal(C.periodLabel({ ref: "3T2026", title: ["", "GDP"] }, "en"), "Q3");
assert.equal(C.periodLabel({ ref: "3T2026", title: ["", "GDP"] }, "pt"), "3T");
assert.equal(C.periodLabel({ ref: "Nov 27, 2026", title: ["", "Claims"] }, "en"), "Nov 27");
assert.equal(C.periodLabel({ ref: "4 Dec 2026", title: ["", "Focus"] }, "en"), "Dec 4");
assert.equal(C.periodLabel({ ref: null, title: ["", "x"] }, "en"), "");

// ---- dates and time zones
assert.equal(C.mondayOf("2026-12-03"), "2026-11-30");
assert.equal(C.addDays("2026-12-30", 3), "2027-01-02");
assert.deepEqual(C.localParts("2026-05-05T14:00:00Z", "America/Los_Angeles"), { ymd: "2026-05-05", hm: "07:00", hms: "07:00:00" });
assert.equal(C.eventDay({ at: "2026-05-06T06:45:00Z", date: "2026-05-06" }, "America/Los_Angeles"), "2026-05-05", "the local day");
assert.equal(C.eventDay({ at: null, date: "2026-05-06" }, "Asia/Tokyo"), "2026-05-06");
assert.equal(C.shortDate("2026-05-12", "en"), "05/12/26");
assert.equal(C.shortDate("2026-05-12", "pt"), "12/05/26");
assert.equal(C.parseDateInput("05/12/26", "en"), "2026-05-12");
assert.equal(C.parseDateInput("12/05/26", "pt"), "2026-05-12");
assert.equal(C.parseDateInput("2026-02-30", "en"), null);
assert.equal(C.parseDateInput("13/40/26", "en"), null);
assert.equal(C.resolveTz("terminal", "America/Sao_Paulo"), "America/Sao_Paulo");
assert.equal(C.resolveTz("ET", "America/Sao_Paulo"), "America/New_York");

// ---- rows: order, next, states, filters, weekly columns
const rows = [
  ev({ id: "a", at: "2026-05-05T12:30:00Z", relevance: 4, category: "trade", digits: 1, survey: { value: -137, unit: "$", scale: "B" } }),
  ev({ id: "b", at: "2026-05-05T10:00:00Z", relevance: 2, category: "labor", country: "FR" }),
  ev({ id: "h", at: null, date: "2026-05-05", relevance: 1, category: "holiday", kind: "holiday", country: "JP", title: ["Feriado", "Children's Day"] }),
  ev({ id: "c", at: "2026-05-06T07:55:00Z", relevance: 3, category: "activity", country: "DE" }),
];
assert.deepEqual(C.sortEvents(rows, "UTC").map((e) => e.id), ["b", "a", "h", "c"], "untimed rows after the timed ones of their day");
const now = Date.parse("2026-05-05T12:45:00Z");
assert.equal(C.nextEventId(rows, now), "c");
assert.equal(C.rowState(rows[0], now, "c", "2026-05-05"), "live", "released within the hour");
assert.equal(C.rowState(rows[1], now, "c", "2026-05-05"), "past");
assert.equal(C.rowState(rows[3], now, "c", "2026-05-05"), "next");
assert.equal(C.rowState(rows[2], now, "c", "2026-05-05"), "upcoming", "an untimed row is past only after its day");
assert.equal(C.rowState(rows[2], now, "c", "2026-05-06"), "past");
const F = { lang: "en" as const, tz: "UTC" };
assert.deepEqual(C.filterEvents(rows, { ...F, rel: 3 }).map((e) => e.id), ["a", "c"]);
assert.deepEqual(C.filterEvents(rows, { ...F, surveyOnly: true }).map((e) => e.id), ["a"]);
assert.deepEqual(C.filterEvents(rows, { ...F, cats: ["labor", "activity"] }).map((e) => e.id), ["b", "c"]);
assert.deepEqual(C.filterEvents(rows, { ...F, codes: ["FR", "DE"] }).map((e) => e.id), ["b", "c"]);
assert.deepEqual(C.filterEvents(rows, { ...F, day: "2026-05-06" }).map((e) => e.id), ["c"]);
assert.deepEqual(C.filterEvents(rows, { ...F, q: "children" }).map((e) => e.id), ["h"]);
const cols = C.weekColumns(rows, "2026-05-04", "2026-05-10", "UTC");
assert.equal(cols.length, 7);
assert.equal(cols[0].day, "2026-05-04", "weeks start on Monday");
assert.deepEqual(cols[1].events.map((e) => e.id), ["b", "a", "h"]);
assert.deepEqual(cols[2].events.map((e) => e.id), ["c"]);
assert.equal(C.weekColumns(rows, "2026-05-05", "2026-05-12", "UTC").length, 14, "a window into a second week adds a week");
// The worker cuts market rows by UTC day: ask one day more on each side, keep rows by local day.
assert.deepEqual(C.fetchRange("2026-11-30", "2026-12-06"), { from: "2026-11-29", to: "2026-12-07" });
assert.deepEqual(C.fetchRange("2026-01-01", C.addDays("2026-01-01", 199)), { from: "2026-01-01", to: C.addDays("2026-01-01", 200) }, "stays inside 200 days");
assert.deepEqual(C.fetchRange("2026-01-01", C.addDays("2026-01-01", 200)), { from: "2026-01-01", to: C.addDays("2026-01-01", 200) });
const sun = ev({ id: "nz", at: "2026-11-30T01:00:00Z", date: "2026-11-30" });  // Sunday 22:00 in Sao Paulo
assert.ok(C.inWindow(sun, "2026-11-23", "2026-11-29", "America/Sao_Paulo"), "belongs to the previous local week");
assert.ok(!C.inWindow(sun, "2026-11-30", "2026-12-06", "America/Sao_Paulo"));
assert.deepEqual(C.weekColumns([sun], "2026-11-23", "2026-11-29", "America/Sao_Paulo")[6].events.map((e) => e.id), ["nz"]);
assert.ok(C.inWindow(ev({ id: "u", at: null, date: "2026-11-30" }), "2026-11-30", "2026-12-06", "America/Sao_Paulo"), "untimed rows keep their date");

// ---- regions, groups, typeahead
const R = C.fallbackRegions();
assert.deepEqual(C.expandRegion([], R), ["BR", "US"], "the default pair");
assert.equal(C.expandRegion(["GLOBAL"], R), null, "the world is not narrowed");
assert.deepEqual(C.expandRegion(["EU"], R), ["EU", "DE", "FR", "IT", "ES", "NL"], "the legacy euro tail");
assert.deepEqual(C.expandRegion(["EZ"], R), ["EU"], "the aggregate alone");
assert.deepEqual(C.expandRegion(["UK", "JP"], R), ["GB", "JP"]);
assert.deepEqual(C.expandRegion(["G7"], R)!.sort(), ["CA", "DE", "FR", "GB", "IT", "JP", "US"]);
assert.equal(C.expandRegion(["AMER"], R)!.length, 7);
assert.deepEqual(C.requestIds(["EZ", "EU", "JP"]), ["EU", "JP"]);
const sg = C.suggestRegions("ger", R, "en");
assert.equal(sg[0].id, "DE");
assert.equal(C.suggestRegions("alem", R, "pt")[0].id, "DE", "Portuguese names, accents folded");
assert.equal(C.suggestRegions("g7", R, "en")[0].id, "G7");
assert.equal(C.suggestRegions("us", R, "en")[0].id, "US", "an exact code first");
assert.equal(C.suggestRegions("euro", R, "en")[0].kind !== undefined, true);
assert.ok(C.suggestRegions("euro", R, "en").some((s) => s.id === "EZ"), "the euro aggregate is EZ");
assert.equal(C.suggestRegions("", R, "en").length, 0);
assert.equal(C.regionLabel([], R, "en"), "Brazil + US");
assert.equal(C.regionLabel(["G7"], R, "en"), "G7");
assert.equal(C.regionLabel(["JP"], R, "pt"), "Japão");
assert.equal(C.regionLabel(["US", "FR", "DE", "JP"], R, "en"), "(Custom)");

// ---- tails (old CAL tails keep working) and windows
const known = C.regionIds(R);
let p = C.parseTails([], known);
assert.deepEqual(p.ids, [], "no tails: BR + US");
p = C.parseTails(["GLOBAL", "ALTA"], known);
assert.deepEqual([p.ids, p.rel], [["GLOBAL"], 4]);
p = C.parseTails(["EU", "SEMANA", "@2026-05-07"], known);
assert.deepEqual([p.ids, p.range, p.anchor], [["EU"], "SEMANA", "2026-05-07"]);
assert.deepEqual(C.windowOf(p, "2026-12-03"), { from: "2026-05-04", to: "2026-05-10", step: 7 });
p = C.parseTails(["US", "OFICIAL"], known);
assert.equal(p.official, true);
p = C.parseTails(["JP", "OFICIAL"], known);
assert.equal(p.official, false, "OFICIAL is for BR / US only");
p = C.parseTails(["BR", "US"], known);
assert.deepEqual(p.ids, [], "BR US is the default pair");
p = C.parseTails(["US", "FR", "DE", "JP", "2026-05-05..2026-05-12", "CB", "R3", "WEEKLY"], known);
assert.deepEqual([p.ids, p.cats, p.rel, p.from, p.to, p.view], [["US", "FR", "DE", "JP"], ["cb"], 3, "2026-05-05", "2026-05-12", "weekly"]);
assert.deepEqual(C.windowOf(p, "2026-12-03"), { from: "2026-05-05", to: "2026-05-12", step: 8 });
assert.deepEqual(C.windowOf(C.parseTails(["MES"], known), "2026-12-03"), { from: "2026-11-30", to: "2027-01-03", step: 35 });
assert.deepEqual(C.windowOf(C.parseTails(["PASSADO"], known), "2026-12-03"), { from: "2026-11-02", to: "2026-12-06", step: 35 });
assert.equal(C.windowOf(C.parseTails(["2026-01-01..2026-12-31"], known), "2026-12-03").to, "2026-07-20", "capped at 200 days");
assert.deepEqual(C.parseTails(["G20", "MOVERS"], known).rel, 3);
assert.deepEqual(C.parseTails(["NOTHING"], known).ids, []);

// ---- calendars: presets, matching, save / rename / delete, tails of a definition
const presets = C.presetsFrom(null);
assert.equal(presets[0].id, "default");
assert.ok(presets.find((x) => x.id === "market_moving")!.rel === 3);
assert.deepEqual(C.matchCalendar({ ids: ["GLOBAL"], cats: ["cb"], rel: 1 }, [], presets)?.preset?.id, "cb");
let saved = C.addCalendar([], "Example Calendar", { ids: ["US", "FR", "DE", "JP"], cats: [], rel: 1 }, 1);
assert.equal(saved.length, 1);
assert.equal(C.matchCalendar({ ids: ["JP", "DE", "FR", "US"], cats: [], rel: 1 }, saved, presets)?.saved?.name, "Example Calendar", "order does not matter");
saved = C.addCalendar(saved, "example calendar", { ids: ["US"], cats: [], rel: 2 }, 2);
assert.equal(saved.length, 1, "same name replaces");
assert.deepEqual(saved[0].ids, ["US"]);
saved = C.renameCalendar(saved, saved[0].id, "Mine");
assert.equal(saved[0].name, "Mine");
assert.equal(C.renameCalendar(saved, saved[0].id, "  ")[0].name, "Mine", "an empty name is refused");
assert.equal(C.removeCalendar(saved, saved[0].id).length, 0);
assert.equal(C.addCalendar([], "  ", { ids: [], cats: [], rel: 1 }).length, 0);
assert.deepEqual(C.defTails({ ids: ["G7"], cats: ["inflation"], rel: 3 }, ["US", "CB", "R2", "@2026-05-05", "WEEKLY"], known),
                 ["G7", "INFLATION", "R3", "@2026-05-05", "WEEKLY"], "places, categories and relevance replaced; window and view kept");

// ---- alerts
const row = ev({ id: "r1", at: "2026-05-05T14:00:00Z", event_key: "fxs:abc", survey: { value: 50.2 }, prior: { value: 50.8 }, digits: 1 });
const a = C.alertFor(row, { before: 5, onActual: true, threshold: 1 }, Date.parse("2026-05-05T10:00:00Z"));
assert.equal(C.reminderDue(a, Date.parse("2026-05-05T13:54:00Z")), false);
assert.equal(C.reminderDue(a, Date.parse("2026-05-05T13:55:00Z")), true);
assert.equal(C.reminderMissed(a, Date.parse("2026-05-05T14:06:00Z")), true);
assert.equal(C.reminderDue({ ...a, firedBefore: "x" }, Date.parse("2026-05-05T13:56:00Z")), false);
assert.equal(C.actualPending(a, Date.parse("2026-05-05T13:59:00Z")), false);
assert.equal(C.actualPending(a, Date.parse("2026-05-05T14:01:00Z")), true);
assert.equal(C.actualExpired(a, Date.parse("2026-05-05T20:01:00Z")), true);
assert.deepEqual(C.judgeActual(a, row), { action: "wait", surprise: null });
assert.equal(C.judgeActual(a, { ...row, actual: { value: 51.6 } }).action, "fire", "|51.6 − 50.2| ≥ 1");
assert.equal(C.judgeActual(a, { ...row, actual: { value: 50.6 } }).action, "below");
assert.equal(C.judgeActual({ ...a, threshold: null }, { ...row, actual: { value: 50.2 } }).action, "fire", "any actual");
assert.equal(C.findAlertRow(a, [ev({ id: "other", at: a.at, event_key: "fxs:abc" })])?.id, "other", "found by indicator key and time");
assert.equal(C.findAlertRow(a, [ev({ id: "other", at: "2026-05-06T14:00:00Z", event_key: "fxs:abc" })]), null);

// ---- ICS
const ics = C.icsText([rows[0], rows[2], ev({ id: "long", title: ["x", "A very long title, with commas; and semicolons " + "é".repeat(60)] })], { lang: "en", now: Date.parse("2026-05-01T00:00:00Z") });
assert.ok(ics.startsWith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"));
assert.ok(ics.endsWith("END:VCALENDAR\r\n"));
assert.ok(ics.includes("DTSTART:20260505T123000Z\r\nDTEND:20260505T124500Z"));
assert.ok(ics.includes("DTSTART;VALUE=DATE:20260505\r\nDTEND;VALUE=DATE:20260506"), "untimed rows are all-day events");
assert.ok(ics.includes("UID:a@personalbb"));
const unfolded = ics.replace(/\r\n /g, "");
assert.ok(unfolded.includes("Survey: -$137.0b"));
assert.ok(unfolded.includes("A very long title\\, with commas\\; and semicolons"), "escaped");
for (const line of ics.split("\r\n")) assert.ok(new TextEncoder().encode(line).length <= 75, `folded: ${line}`);
assert.equal(C.foldLine("a".repeat(80)), `${"a".repeat(75)}\r\n ${"a".repeat(5)}`);

// ---- sources
assert.equal(C.abbrevSource("IBGE + TradingView + FXStreet"), "IBGE+TV+FXS");
assert.equal(C.abbrevSource("FOMC (Fed)"), "Fed");
assert.equal(C.abbrevSource(null), "");

console.log("ecocal-core ok");
