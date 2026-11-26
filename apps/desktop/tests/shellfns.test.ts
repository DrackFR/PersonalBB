// The shell's pure parts: function categories (every registered function has one), suggested functions, the keyboard of a
// drop-down menu, settings shared between windows, the running quote's ticks, the Launcher's user changes and view files.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/shellfns.test.ts
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { FN_CATS, FN_FAMILY, catOf, relatedCodes } from "../src/shell/fncats.ts";
import { NEXT_STEPS, nextSteps } from "../src/nextsteps.ts";
import { menuKey, nextRow } from "../src/menus-core.ts";
import { adoptInto, changedKeys, mergeSettings } from "../src/settings-core.ts";
import { applyTick, newer, rowTick } from "../src/shell/quotetick.ts";
import { readViewFile, userChanged, viewFile } from "../src/lpwin-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

// The registry as the sources declare it: register({ name: "X", … usage: "…" }) blocks are top-level literals (fn-meta.mjs).
const dir = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "src", "functions");
const registered = new Map<string, { internal: boolean; needsSecurity: boolean }>();
for (const f of readdirSync(dir).filter((x) => x.endsWith(".ts"))) {
  const text = readFileSync(path.join(dir, f), "utf8");
  // register({ name: "X", … }), register({ ...def, name: "X", … }) and a definition object registered by name (FUND)
  const starts = [...text.matchAll(/register\(\{\s*(?:\.\.\.\w+,\s*)?name:\s*"([A-Z0-9.]+)"|const \w+(?::\s*\w+)?\s*=\s*\{\s*name:\s*"([A-Z0-9.]+)"/g)];
  const blocks = starts.map((m, i) => [m[0], m[1] ?? m[2], text.slice(m.index!, starts[i + 1]?.index ?? text.length)]);
  for (const m of blocks) {
    const body = m[2];
    registered.set(m[1], { internal: m[1].includes(".") || m[1] === "FUNDO" || /usage:\s*"\(intern/.test(body), needsSecurity: /needsSecurity:\s*true/.test(body) });
  }
}

ok("the registry was read", () => assert.ok(registered.size > 150, String(registered.size)));
ok("every user-facing function has a Function Menu category (none falls into Tools by default)", () => {
  const missing = [...registered].filter(([name, d]) => !d.internal && !FN_CATS[name]).map(([name]) => name);
  assert.deepEqual(missing, []);
});
ok("every name in the categories, families and next steps is registered", () => {
  const unknown = [...Object.keys(FN_CATS), ...FN_FAMILY.flat(), ...Object.keys(NEXT_STEPS), ...Object.values(NEXT_STEPS).flat()]
    .filter((x) => !registered.has(x));
  assert.deepEqual([...new Set(unknown)], []);
});
ok("the new mnemonics sit in their families", () => {
  assert.equal(catOf("FXCA"), "macro");
  assert.equal(catOf("CT"), "market");
  assert.equal(catOf("BNEF"), "macro");
  assert.ok(relatedCodes("CT").slice(0, 6).includes("CCRV"));
  assert.ok(relatedCodes("SDRV").includes("SWAP"));
  assert.equal(catOf("NOPE"), "tools");
});

const info = (fn: string) => { const d = registered.get(fn); return d && !d.internal ? { needsSecurity: d.needsSecurity } : undefined; };
ok("every screen gets suggested functions: its own, else the closest of its category", () => {
  const none = [...registered].filter(([name, d]) => !d.internal && FN_CATS[name] && !nextSteps({ fn: name, tails: [] }, info).length).map(([name]) => name);
  assert.deepEqual(none, []);
  const fx = nextSteps({ fn: "FXIP", tails: [] }, info).map((s) => s.fn);
  assert.deepEqual(fx, ["FXFC", "FRD", "ALLQ"]);
  // without a security, a fallback never offers a function that needs one
  for (const s of nextSteps({ fn: "WCR", tails: [] }, info)) assert.equal(info(s.fn)?.needsSecurity, false, s.fn);
  // the command words the security / pair when the caller says how
  const withPair = nextSteps({ fn: "FRD", tails: ["EURUSD"] }, info, (fn) => `${fn} EURUSD`);
  assert.equal(withPair[0].cmd, "ALLQ EURUSD");
});

ok("menu arrows skip disabled rows and wrap; Home / End reach the ends", () => {
  const dis = [false, true, false, false, true];
  assert.equal(nextRow(dis, -1, 1), 0);
  assert.equal(nextRow(dis, 0, 1), 2);
  assert.equal(nextRow(dis, 3, 1), 0);
  assert.equal(nextRow(dis, 0, -1), 3);
  assert.equal(nextRow(dis, -1, -1), 3);
  assert.equal(nextRow(dis, 2, Infinity), 3);
  assert.equal(nextRow(dis, 2, -Infinity), 0);
  assert.equal(nextRow([true, true], -1, 1), -1);
});
ok("menu keys: arrows and Enter belong to the menu, a number typed in the command line stays '<n> GO'", () => {
  const s = { labels: ["A", "Lists ▸", "◂ Back"], sel: 1, field: null };
  const k = (key: string, extra = {}) => ({ key, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, ...extra });
  assert.deepEqual(menuKey(k("ArrowDown"), s), { kind: "move", delta: 1 });
  assert.deepEqual(menuKey(k("Enter"), s), { kind: "enter" });
  assert.deepEqual(menuKey(k("ArrowRight"), s), { kind: "enter" });
  assert.deepEqual(menuKey(k("ArrowLeft"), s), { kind: "pick", index: 2 });
  assert.equal(menuKey(k("Enter"), { ...s, field: { value: "2", expanded: false, inMenu: false } }), null);
  assert.equal(menuKey(k("ArrowDown"), { ...s, field: { value: "", expanded: true, inMenu: false } }), null, "the search's own list");
  assert.equal(menuKey(k("ArrowDown", { ctrlKey: true }), s), null);
  assert.equal(menuKey(k("Home"), { ...s, field: { value: "abc", expanded: false, inMenu: false } }), null, "the caret's Home");
});

ok("settings: a window stores only what it changed; another window's change is taken, its own pending one kept", () => {
  const base = { lang: "pt", tz: "America/Sao_Paulo", layout: "2x2" };
  const mine = { ...base, tz: "UTC" };
  assert.deepEqual(changedKeys(mine, base), ["tz"]);
  // the stored settings have a new language from another window: it survives this window's save
  assert.deepEqual(mergeSettings({ ...base, lang: "en" }, mine, base), { lang: "en", tz: "UTC", layout: "2x2" });
  // a pop-out never writes the main window's layout
  assert.deepEqual(mergeSettings(base, { ...base, layout: "1" }, base, ["layout"]), base);
  const cur = { ...mine };
  assert.deepEqual(adoptInto(cur, { ...base, lang: "en", tz: "Asia/Tokyo" }, base), ["lang"]);
  assert.equal(cur.lang, "en");
  assert.equal(cur.tz, "UTC", "this window's unsaved change stays");
});

ok("a quote row becomes a tick (percent ×100); an older tick changes nothing", () => {
  const t = rowTick("PETR4", { id: "PETR4", last: 38.5, chg: 0.4, pct: 0.0105, volume: 1000, date: "2026-11-25" }, 1)!;
  assert.equal(t.pct, 1.05);
  assert.equal(t.vol, 1000);
  assert.equal(rowTick("X", { id: "X", last: null }, 1), null);
  assert.equal(rowTick("X", { id: "X", last: 1, error: "no" }, 1), null);
  const q = { last: 38, chg: 0, pct: 0, vol: 5, open: 37, high: 39, low: 36, date: "2026-11-25", spark: [36, 37, 38], currency: "BRL", source: "brapi", ingested: null, stale: false };
  const same = applyTick(q, t);
  assert.equal(same.last, 38.5);
  assert.deepEqual(same.spark, [36, 37, 38.5]);
  const next = applyTick(q, { ...t, date: "2026-11-26" });
  assert.deepEqual(next.spark, [37, 38, 38.5]);
  assert.equal(applyTick(q, { ...t, date: "2026-11-24" }), q);
  assert.ok(newer(null, "2026-11-25") && newer("2026-11-25T10:00", "2026-11-25") && !newer("2026-11-24", "2026-11-25"));
});

ok("Launcher: a move the user made (not one asked for) or a new function marks the view; the first report does not", () => {
  const r = { x: 10, y: 10, w: 800, h: 500 };
  assert.equal(userChanged({ rect: r, asked: r, cmd: "W" }, { ...r, x: 300 }, "W", false), true);
  assert.equal(userChanged({ rect: { ...r, x: 0 }, asked: r, cmd: "W" }, r, "W", false), false, "moved where the Launcher asked");
  assert.equal(userChanged({ rect: r, asked: r, cmd: "W" }, r, "PETR4 DESC", false), true);
  assert.equal(userChanged({ rect: r, asked: r, cmd: "W" }, { ...r, x: 300 }, "W", true), false);
});
ok("Launcher views go to a file and come back under free names; other files are refused", () => {
  const win = { token: "lp-a-1", rect: { x: 0, y: 0, w: 800, h: 500 }, panel: { id: 1, group: null, pinned: false, ctx: { fn: "W", tails: [] }, back: [] } };
  const file = viewFile({ Morning: { cur: 0, pages: [{ name: "Page 1", windows: [win] }] } });
  const got = readViewFile(file, ["morning"]);
  assert.ok("views" in got);
  if ("views" in got) {
    assert.deepEqual(Object.keys(got.views), ["Morning (2)"]);
    assert.equal(got.views["Morning (2)"].pages[0].windows[0].panel.ctx?.fn, "W");
  }
  assert.deepEqual(readViewFile("{", []), { error: "json" });
  assert.deepEqual(readViewFile(JSON.stringify({ views: {} }), []), { error: "format" });
  assert.deepEqual(readViewFile(viewFile({ Empty: { cur: 0, pages: [{ name: "P", windows: [] }] } }), []), { error: "empty" });
});

console.log(`${n} passed`);
