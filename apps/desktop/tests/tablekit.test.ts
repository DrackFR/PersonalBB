// Table kit pure logic: sort comparator and 3-state cycle, filter, CSV escaping, column order with hidden columns,
// saved-view (de)serialisation over a prefs store. The DOM half (tablekit.ts, ui.ts table()) is not covered here.
// Run: node --experimental-strip-types --no-warnings tests/tablekit.test.ts
import assert from "node:assert/strict";
import type { PrefStore, TableState } from "../src/tablekit-core.ts";

const k = await import("../src/tablekit-core.ts");

// ---- comparator: numbers, numeric strings, dates, natural text, mixed kinds
assert.ok(k.compareValues(2, 10) < 0);
assert.ok(k.compareValues("2", "10") < 0, "numeric strings compare as numbers");
assert.ok(k.compareValues("a2", "a10") < 0, "natural text order");
assert.ok(k.compareValues("Ábaco", "abaco") === 0, "case and accents ignored");
assert.ok(k.compareValues("2024-01-31", "2024-02-01") < 0, "ISO dates chronological");
assert.ok(k.compareValues("2024-02-01T10:00:00Z", "2024-02-01T09:00:00Z") > 0);
assert.ok(k.compareValues(new Date("2024-03-01"), new Date("2023-03-01")) > 0);
assert.ok(k.compareValues("2024-01-01", "text") < 0 && k.compareValues(5, "2024-01-01") < 0, "numbers < dates < text");
assert.ok(k.compareValues("-3", "5") < 0 && k.compareValues("1e3", "999") > 0);

// ---- sortRows: stable, blanks last in both directions, input untouched
const rows = [
  { id: 1, v: 5 }, { id: 2, v: null }, { id: 3, v: 5 }, { id: 4, v: 1 }, { id: 5, v: "" }, { id: 6, v: 9 }, { id: 7, v: NaN }, { id: 8, v: "—" },
];
const ids = (rs: { id: number }[]) => rs.map((r) => r.id);
const asc = k.sortRows(rows, (r) => r.v, { key: "v", dir: "asc" });
assert.deepEqual(ids(asc), [4, 1, 3, 6, 2, 5, 7, 8], "ascending: ties 1,3 keep input order; blanks last in input order");
const desc = k.sortRows(rows, (r) => r.v, { key: "v", dir: "desc" });
assert.deepEqual(ids(desc), [6, 1, 3, 4, 2, 5, 7, 8], "descending: ties still stable, blanks still last");
assert.deepEqual(ids(k.sortRows(rows, (r) => r.v, null)), ids(rows), "no sort = original order");
assert.deepEqual(ids(rows), [1, 2, 3, 4, 5, 6, 7, 8], "input not mutated");
const same = Array.from({ length: 200 }, (_, i) => ({ id: i, v: i % 3 }));
const s2 = k.sortRows(same, (r) => r.v, { key: "v", dir: "asc" });
for (let i = 1; i < s2.length; i++) assert.ok(s2[i - 1].v < s2[i].v || (s2[i - 1].v === s2[i].v && s2[i - 1].id < s2[i].id), "stable over many ties");

// ---- 3-state cycle
const num = k.nextSort(null, "px", true);
assert.deepEqual(num, { key: "px", dir: "desc" }, "numeric columns start descending");
assert.deepEqual(k.nextSort(num, "px", true), { key: "px", dir: "asc" });
assert.equal(k.nextSort({ key: "px", dir: "asc" }, "px", true), null, "third click clears");
const txt = k.nextSort(null, "name", false);
assert.deepEqual(txt, { key: "name", dir: "asc" }, "text columns start ascending");
assert.deepEqual(k.nextSort(txt, "name", false), { key: "name", dir: "desc" });
assert.equal(k.nextSort({ key: "name", dir: "desc" }, "name", false), null);
assert.deepEqual(k.nextSort({ key: "px", dir: "asc" }, "name", false), { key: "name", dir: "asc" }, "another column restarts");

// ---- filter
assert.ok(k.matchesFilter(["PETR4", "Petrobras", "12,3"], ""));
assert.ok(k.matchesFilter(["PETR4", "Petrobras"], "petro"));
assert.ok(k.matchesFilter(["Açúcar", "x"], "acucar"), "accents folded");
assert.ok(k.matchesFilter(["PETR4", "Petrobras", "12,3"], "petr4 12,3"), "words may hit different cells");
assert.ok(!k.matchesFilter(["PETR4", "Petrobras"], "petr4 vale"), "every word must match");
assert.ok(k.matchesFilter(["a  b"], "a b"), "spaces folded");

// ---- CSV
assert.equal(k.csvCell("plain"), "plain");
assert.equal(k.csvCell(null), "");
assert.equal(k.csvCell(undefined), "");
assert.equal(k.csvCell(12.5), "12.5");
assert.equal(k.csvCell("a,b"), '"a,b"');
assert.equal(k.csvCell("a;b"), '"a;b"');
assert.equal(k.csvCell('say "hi"'), '"say ""hi"""');
assert.equal(k.csvCell("two\nlines"), '"two\nlines"');
assert.equal(k.csvCell("cr\rhere"), '"cr\rhere"');
assert.equal(k.csvText(["A", "B,C"], [[1, "x\ny"], [null, '"q"']]), 'A,"B,C"\r\n1,"x\ny"\r\n,"""q"""');
assert.equal(k.csvSafeCell("=1+1"), "'=1+1");
assert.equal(k.csvSafeCell("+cmd"), "'+cmd");
assert.equal(k.csvSafeCell("@SUM(A1)"), "'@SUM(A1)");
assert.equal(k.csvSafeCell("-x"), "'-x");
assert.equal(k.csvSafeCell("-3,5%"), "-3,5%", "a signed percentage typed as text is not a formula");
assert.equal(k.csvSafeCell("-12.5"), "-12.5");
assert.equal(k.csvSafeCell(-5), -5, "numbers untouched");
assert.equal(k.csvSafeCell("ACME"), "ACME");
assert.equal(k.exportName("PETR4 FIN: a/b", "tabela"), "PETR4 FIN_ a_b");
assert.ok(!/[\\/:*?"<>|]/.test(k.exportName('W: a/b*"c"|d', "tabela")), "no characters Windows refuses");
assert.equal(k.exportName("  ", "tabela"), "tabela");
assert.equal(k.exportName(null, "table"), "table");
assert.ok(k.exportName("x".repeat(300), "t").length <= 80);

// ---- columns: order, visibility, drag with hidden columns
assert.deepEqual(k.applyOrder(["a", "b", "c"], null), ["a", "b", "c"]);
assert.deepEqual(k.applyOrder(["a", "b", "c"], ["c", "a"]), ["c", "a", "b"], "unknown keys keep their place at the end");
assert.deepEqual(k.applyOrder(["a", "b"], ["z", "b", "b"]), ["b", "a"], "stale and duplicate keys dropped");
assert.deepEqual(k.applyOrder(["a", "b"], ["z"]), ["a", "b"], "nothing left of the saved order = table's own");
assert.deepEqual(k.visibleKeys(["a", "b", "c"], ["b"]), ["a", "c"]);
assert.deepEqual(k.visibleKeys(["a", "b"], ["a", "b"]), ["a", "b"], "never hides every column");
// drag among visible columns [a, c, d] with b hidden between a and c
assert.deepEqual(k.reorderFull(["a", "b", "c", "d"], ["a", "c", "d"], 2, 0), ["d", "a", "b", "c"], "to the front");
assert.deepEqual(k.reorderFull(["a", "b", "c", "d"], ["a", "c", "d"], 0, 2), ["b", "c", "d", "a"], "to the end");
assert.deepEqual(k.reorderFull(["a", "b", "c", "d"], ["a", "c", "d"], 1, 0), ["c", "a", "b", "d"], "swap: the hidden column stays after a");
assert.deepEqual(k.reorderFull(["a", "b", "c"], ["a", "b", "c"], 0, 2), ["b", "c", "a"], "no hidden columns: plain move");
assert.deepEqual(k.reorderFull(["a", "b"], ["a", "b"], 5, 0), ["a", "b"], "bad index changes nothing");

// ---- state sanitising
const known = ["a", "b", "c"];
const clean = k.sanitizeState({ hidden: ["b", "zzz", "b", 7], order: ["c", "q", "a"], widths: { a: 90, b: -40, zzz: 5, "#": 30, c: 0, d: "x" }, sort: { key: "c", dir: "desc" }, filter: "ab", frozen: true }, known);
assert.deepEqual(clean, { hidden: ["b"], order: ["c", "a"], widths: { a: 90, b: -40, "#": 30 }, sort: { key: "c", dir: "desc" }, filter: "ab", frozen: true });
assert.deepEqual(k.sanitizeState(null, known), k.defaultState());
assert.deepEqual(k.sanitizeState("garbage", known), k.defaultState());
assert.deepEqual(k.sanitizeState({ hidden: ["a", "b", "c"] }, known).hidden, [], "all hidden = none hidden");
assert.equal(k.sanitizeState({ sort: { key: "zzz", dir: "asc" } }, known).sort, null, "sort on an unknown column dropped");
assert.equal(k.sanitizeState({ sort: { key: "a", dir: "sideways" } }, known).sort, null);
assert.equal(k.sanitizeState({ filter: "x".repeat(500) }, known).filter.length, 200);

// ---- prefs and views over an in-memory store
function memStore(): PrefStore & { data: Record<string, unknown> } {
  const data: Record<string, unknown> = {};
  return { data, get: <T>(key: string, fb: T) => (key in data ? (JSON.parse(JSON.stringify(data[key])) as T) : fb), set: (key, v) => { data[key] = JSON.parse(JSON.stringify(v)); } };
}
const sig = "a|b|c";
const st = memStore();
assert.deepEqual(k.readPrefs(st, sig, known), { hidden: [], order: null, widths: null, frozen: false }, "fresh store = defaults");
k.writePrefs(st, sig, { hidden: ["b"], order: ["c", "a", "b"], widths: { a: 100 }, frozen: true });
assert.deepEqual(k.readPrefs(st, sig, known), { hidden: ["b"], order: ["c", "a", "b"], widths: { a: 100 }, frozen: true });
assert.deepEqual(st.data[k.K_ORDER], { [sig]: ["c", "a", "b"] }, "order and widths use the keys table() always had");
assert.deepEqual(st.data[k.K_WIDTHS], { [sig]: { a: 100 } });
k.writePrefs(st, "other|sig", { hidden: ["x"] });
k.writePrefs(st, sig, { hidden: [], order: null, widths: null, frozen: false });
assert.deepEqual(k.readPrefs(st, sig, known), { hidden: [], order: null, widths: null, frozen: false }, "defaults remove the keys");
assert.ok(!(sig in (st.data[k.K_HIDDEN] as object)) && "other|sig" in (st.data[k.K_HIDDEN] as object), "other tables untouched");

// saving a view = prefs + the session's sort and filter
k.writePrefs(st, sig, { hidden: ["c"], order: ["b", "a", "c"], widths: { a: 80, b: -30 }, frozen: true });
const snap: TableState = k.snapshot(st, sig, known, { sort: { key: "a", dir: "asc" }, filter: "petr" });
assert.deepEqual(snap, { hidden: ["c"], order: ["b", "a", "c"], widths: { a: 80, b: -30 }, sort: { key: "a", dir: "asc" }, filter: "petr", frozen: true });
let views = k.upsertView([], "  My  view ", snap, 100);
assert.equal(views.length, 1);
assert.equal(views[0].name, "My view", "name trimmed and spaces folded");
snap.hidden.push("a"); // the saved view is a copy, not a reference
assert.deepEqual(views[0].state.hidden, ["c"]);
assert.deepEqual(k.upsertView(views, "   ", snap), views, "empty name saves nothing");
views = k.upsertView(views, "MY VIEW", { ...snap, hidden: ["c"], filter: "vale" }, 200);
assert.equal(views.length, 1, "same name (any case) replaces");
assert.equal(views[0].state.filter, "vale");
views = k.upsertView(views, "Other", k.defaultState(), 300);
k.writeViews(st, sig, views);
const back = k.readViews(st, sig, known);
assert.deepEqual(back.map((v) => v.name), ["MY VIEW", "Other"]);
assert.deepEqual(back, views, "round trip through the store");
assert.deepEqual(k.readViews(st, "nope", known), []);

// applying a view writes the prefs back and hands the session part to the caller
k.writePrefs(st, sig, { hidden: [], order: null, widths: null, frozen: false });
const sess = k.restoreView(st, sig, known, back[0]);
assert.deepEqual(sess, { sort: { key: "a", dir: "asc" }, filter: "vale" });
assert.deepEqual(k.readPrefs(st, sig, known), { hidden: ["c"], order: ["b", "a", "c"], widths: { a: 80, b: -30 }, frozen: true });
k.restoreView(st, sig, known, back[1]); // a default view clears everything
assert.deepEqual(k.readPrefs(st, sig, known), { hidden: [], order: null, widths: null, frozen: false });

// delete, damaged data, cap
assert.deepEqual(k.removeView(back, "my view").map((v) => v.name), ["Other"], "delete by name, any case");
assert.deepEqual(k.parseViews("nope", known), []);
assert.deepEqual(k.parseViews([null, 5, { name: 3 }, { name: "" }, { name: "ok", state: { hidden: ["zzz"], frozen: "yes" } }, { name: "OK" }], known).map((v) => [v.name, v.state.hidden, v.state.frozen]), [["ok", [], false]], "bad entries dropped, duplicates ignored");
let many: ReturnType<typeof k.upsertView> = [];
for (let i = 0; i < k.MAX_VIEWS + 5; i++) many = k.upsertView(many, `v${i}`, k.defaultState(), i);
assert.equal(many.length, k.MAX_VIEWS, "capped");
assert.ok(!many.some((v) => v.name === "v0") && many.some((v) => v.name === `v${k.MAX_VIEWS + 4}`), "the oldest make room");
assert.equal(k.upsertView([], "x".repeat(100), k.defaultState())[0].name.length, k.MAX_NAME);

console.log("tablekit ok");
