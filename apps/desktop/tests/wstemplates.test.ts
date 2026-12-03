// Workspace templates by task (src/wstemplates.ts): the declarative templates, their tile geometry, the expansion into a
// ViewDef (dropped panels, renumbering, names), the ticker resolution and the TPL argument parser.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/wstemplates.test.ts
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { parse, register } from "../src/command.ts";
import { ids, rects, validTree, type Tile } from "../src/tiling.ts";
import { ALL_TEMPLATES, benchOf, checkTemplate, expand, findTemplate, parseTpl, resolveSecurity, TEMPLATES, templateFns, uniqueName, type Template } from "../src/wstemplates.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const tpl = (key: string): Template => TEMPLATES.find((x) => x.key === key)!;
const stub = (name: string, needsSecurity = false, aliases: string[] = []) =>
  register({ name, title: [name, name], needsSecurity, usage: name, help: ["", ""], aliases, render() {} });

// ---------------------------------------------------------------- the templates themselves
ok("the four templates the brief names exist, in order, and only the single-name ones need a ticker", () => {
  assert.deepEqual(TEMPLATES.map((x) => x.key), ["earnings", "macro", "portfolio", "deep"]);
  assert.deepEqual(TEMPLATES.map((x) => x.needsSecurity), [true, false, false, true]);
  assert.equal(new Set(TEMPLATES.flatMap((x) => [x.key, ...x.aliases])).size, TEMPLATES.reduce((s, x) => s + 1 + x.aliases.length, 0), "a key or alias is used twice");
});
ok("every template is sound: each panel once in the layout, shares inside (0, 1)", () => {
  for (const x of TEMPLATES) assert.deepEqual(checkTemplate(x), []);
});
ok("checkTemplate catches a missing panel, a repeated panel and a bad share", () => {
  const bad: Template = { ...tpl("macro"), layout: { dir: "row", r: 1.2, a: 0, b: { dir: "col", r: 0.5, a: 1, b: 1 } } };
  const msgs = checkTemplate(bad).join("\n");
  assert.match(msgs, /panel 1 .* 2 times/);
  assert.match(msgs, /panel 2 .* 0 times/);
  assert.match(msgs, /share 1.2/);
});
ok("every function code a template uses is registered in src/functions/*.ts (by code, not alias)", () => {
  const dir = new URL("../src/functions/", import.meta.url);
  const known = new Set<string>();
  for (const f of readdirSync(dir).filter((x) => x.endsWith(".ts"))) {
    for (const m of readFileSync(new URL(f, dir), "utf8").matchAll(/register\(\{\s*name:\s*"([^"]+)"/g)) known.add(m[1]!);
  }
  assert.ok(known.size > 100, `only ${known.size} registrations found: the pattern is stale`);
  const missing = ALL_TEMPLATES.flatMap((x) => templateFns(x).filter((fn) => !known.has(fn)).map((fn) => `${x.key}:${fn}`));
  assert.deepEqual(missing, []);
});
ok("a security template puts the typed security in every panel that takes one; the others carry none", () => {
  for (const x of TEMPLATES) assert.equal(x.panels.some((p) => p.sec), x.needsSecurity, x.key);
});
ok("the FX and commodities desks expand in panel order and open without a ticker prompt", () => {
  const expandDesk = (key: string) => {
    const parsed = parseTpl([key]);
    assert.equal(parsed.kind, "apply");
    return expand(parsed.tpl, { exists: () => true }).view.panels.map((p) => p.ctx);
  };
  assert.deepEqual(expandDesk("fxrates").map((ctx) => ctx.fn), ["FXIP", "FXFC", "FRD", "ALLQ", "FXFM", "SDRV"]);
  const commodities = expandDesk("commodities");
  assert.deepEqual(commodities.map((ctx) => ctx.fn), ["CCRV", "SEAS", "CFVL", "LINE", "COMM", "BI"]);
  assert.equal(commodities[1]?.security, "WTI.CMD");
});

// ---------------------------------------------------------------- geometry
interface R { x0: number; x1: number; y0: number; y1: number }
const area = (r: R) => (r.x1 - r.x0) * (r.y1 - r.y0);
const overlap = (a: R, b: R) =>
  Math.max(0, Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0)) * Math.max(0, Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0));
const partition = (tree: Tile, count: number) => {
  const r = [...rects(tree).values()];
  assert.equal(r.length, count);
  assert.ok(Math.abs(r.reduce((s, x) => s + area(x), 0) - 1) < 1e-9, "tiles do not cover the desk exactly");
  for (let i = 0; i < r.length; i++) for (let j = i + 1; j < r.length; j++) assert.ok(overlap(r[i]!, r[j]!) < 1e-12, "tiles overlap");
  return r;
};
ok("each template's tiles cover the desk exactly, never overlap, and none is a sliver (≥ 18 % wide, ≥ 28 % high)", () => {
  for (const x of TEMPLATES) {
    const e = expand(x, { security: "PETR4", exists: () => true });
    const r = partition(e.view.tree!, x.panels.length);
    for (const t of r) {
      assert.ok(t.x1 - t.x0 >= 0.18, `${x.key}: a tile is ${(t.x1 - t.x0).toFixed(3)} wide`);
      assert.ok(t.y1 - t.y0 >= 0.28, `${x.key}: a tile is ${(t.y1 - t.y0).toFixed(3)} high`);
    }
  }
});
ok("the tree is one panels.ts accepts as saved (validTree keeps it unchanged) and names panels 1…n", () => {
  for (const x of TEMPLATES) {
    const e = expand(x, { security: "PETR4", exists: () => true });
    assert.deepEqual(validTree(JSON.parse(JSON.stringify(e.view.tree))), e.view.tree);
    assert.deepEqual(ids(e.view.tree!).sort((a, b) => a - b), x.panels.map((_, i) => i + 1));
  }
});
ok("earnings day: EE takes the whole left column, the chart sits top right", () => {
  const e = expand(tpl("earnings"), { security: "PETR4", exists: () => true });
  const r = rects(e.view.tree!);
  const ee = r.get(1)!, chart = r.get(2)!;
  assert.deepEqual([ee.x0, ee.y0, ee.y1], [0, 0, 1]);
  assert.ok(Math.abs(ee.x1 - 0.38) < 1e-9);
  assert.ok(chart.y0 === 0 && chart.x0 === ee.x1);
});

// ---------------------------------------------------------------- expansion
ok("earnings day for PETR4: six linked panels in template order, the security in each, a new-workspace name", () => {
  const e = expand(tpl("earnings"), { security: "PETR4", exists: () => true });
  assert.equal(e.name, "Dia de resultados · PETR4");
  assert.deepEqual(e.dropped, []);
  assert.equal(e.view.layout, "auto");
  assert.deepEqual(e.view.panels.map((p) => [p.id, p.group, p.ctx?.fn, p.ctx?.security]),
    [[1, "A", "EE", "PETR4"], [2, "A", "CHART", "PETR4"], [3, "A", "EEG", "PETR4"], [4, "A", "ERNM", "PETR4"], [5, "A", "CN", "PETR4"], [6, "A", "ANR", "PETR4"]]);
  assert.ok(e.view.panels.every((p) => !p.pinned && p.back.length === 0 && !p.detached));
});
ok("macro morning needs no ticker: no panel carries a security, args become tails, one link group", () => {
  const e = expand(tpl("macro"), { exists: () => true });
  assert.equal(e.name, "Manhã macro");
  assert.ok(e.view.panels.every((p) => p.ctx?.security === undefined && p.group === "A"));
  assert.deepEqual(e.view.panels.find((p) => p.ctx?.fn === "CURVE")!.ctx!.tails, ["BR"]);
  assert.deepEqual(e.view.panels.find((p) => p.ctx?.fn === "WIRP")!.ctx!.tails, ["BR"]);
});
ok("portfolio review is the ledger's own screens, no ticker", () => {
  const e = expand(tpl("portfolio"), { exists: () => true });
  assert.deepEqual(e.view.panels.map((p) => p.ctx!.fn), ["PORT", "PERF", "ATTR", "RISK", "EXPO", "ALRT"]);
});
ok("expanding does not share state: tails of two expansions are separate arrays, the template is untouched", () => {
  const a = expand(tpl("macro"), { exists: () => true }), b = expand(tpl("macro"), { exists: () => true });
  a.view.panels[4]!.ctx!.tails.push("X");
  assert.deepEqual(b.view.panels[4]!.ctx!.tails, ["BR"]);
  assert.deepEqual(tpl("macro").panels[4]!.args, ["BR"]);
});
ok("a template that needs a security refuses to expand without one", () => {
  assert.throws(() => expand(tpl("deep")), /needs a security/);
});
ok("a panel whose function does not exist is dropped, the rest renumber 1…n and the neighbour fills the tile", () => {
  const e = expand(tpl("earnings"), { security: "PETR4", exists: (fn) => fn !== "CN" });
  assert.deepEqual(e.dropped, ["CN"]);
  assert.deepEqual(e.view.panels.map((p) => [p.id, p.ctx!.fn]), [[1, "EE"], [2, "CHART"], [3, "EEG"], [4, "ERNM"], [5, "ANR"]]);
  const r = partition(e.view.tree!, 5);
  assert.deepEqual(ids(e.view.tree!).sort(), [1, 2, 3, 4, 5]);
  assert.ok(r.every((x) => area(x) > 0.05));
});
ok("dropping the first and the last panel still tiles the whole desk", () => {
  const x = tpl("deep");
  const e = expand(x, { security: "PETR4", exists: (fn) => fn !== "CHART" && fn !== "HDS" });
  assert.deepEqual(e.dropped, ["CHART", "HDS"]);
  assert.deepEqual(e.view.panels.map((p) => p.ctx!.fn), ["DESC", "FIN", "COMP", "CN"]);
  partition(e.view.tree!, 4);
});
ok("every function missing: no panels, no tree (the caller refuses to create the workspace)", () => {
  const e = expand(tpl("macro"), { exists: () => false });
  assert.equal(e.view.panels.length, 0);
  assert.equal(e.view.tree, null);
  assert.equal(e.dropped.length, 6);
});
ok("the default existence check is the command registry", () => {
  stub("GMM");
  const e = expand(tpl("macro"));
  assert.deepEqual(e.view.panels.map((p) => p.ctx!.fn), ["GMM"]);
  assert.equal(e.dropped.length, 5);
});
ok("workspace names: a taken name gets 2, 3… and the name stays within 40 characters", () => {
  assert.equal(uniqueName("A"), "A");
  assert.equal(uniqueName("A", new Set(["A"])), "A 2");
  assert.equal(uniqueName("A", new Set(["A", "A 2", "A 3"])), "A 4");
  const e = expand(tpl("earnings"), { security: "PETR4", exists: () => true, taken: new Set(["Dia de resultados · PETR4"]) });
  assert.equal(e.name, "Dia de resultados · PETR4 2");
  const long = expand(tpl("deep"), { security: "VERYLONGSECURITYNAMETHATGOESON.CRYPTO", exists: () => true });
  assert.ok(long.name.length <= 40 + 2);
});

// ---------------------------------------------------------------- ticker resolution (the command line's rules)
const sec = (raw: string) => { const r = resolveSecurity(raw); return r.ok ? r.security : `! ${r.message}`; };
ok("typed securities resolve as the command line resolves them", () => {
  assert.equal(sec("petr4"), "PETR4");
  assert.equal(sec("  PETR4  "), "PETR4");
  assert.equal(sec("aapl us"), "AAPL.US");
  assert.equal(sec("AAPL.US"), "AAPL.US");
  assert.equal(sec("btc crypto"), "BTC-USD.CRYPTO");
  assert.equal(sec("sap.de"), "SAP.DE.YF");
  assert.equal(sec("petr4.sa"), "PETR4");
  assert.equal(sec("PETR4 EQ"), "PETR4");
  assert.equal(sec("cdi"), "CDI");
});
ok("resolved securities carry a display label", () => {
  const r = resolveSecurity("aapl us");
  assert.ok(r.ok && r.label === "AAPL US Equity");
  const b = resolveSecurity("petr4");
  assert.ok(b.ok && b.label === "PETR4 BZ Equity");
});
ok("nothing, extra words and non-securities are refused with a message", () => {
  assert.match(sec(""), /^! Digite o ativo/);
  assert.match(sec("   "), /^! Digite o ativo/);
  assert.match(sec("PETR4 XYZ"), /^! Ativo não reconhecido/);
  assert.match(sec("foo bar baz"), /^! Ativo não reconhecido/);
  assert.match(sec("???"), /^! Ativo não reconhecido/);
});
ok("a function code alone is refused (add the market for a security of that name), with the market it is the security", () => {
  stub("CHART", true);
  stub("COMP", true);
  assert.match(sec("chart"), /^! CHART é uma função/);
  assert.equal(sec("comp us"), "COMP.US");
  assert.equal(sec("PETR4"), "PETR4");
});

// ---------------------------------------------------------------- TPL command
ok("template words: key, alias, label, accents ignored, unique prefix of two letters or more", () => {
  assert.equal(findTemplate("EARNINGS")?.key, "earnings");
  assert.equal(findTemplate("earn")?.key, "earnings");
  assert.equal(findTemplate("RESULTADOS")?.key, "earnings");
  assert.equal(findTemplate("manhã")?.key, "macro");
  assert.equal(findTemplate("CARTEIRA")?.key, "portfolio");
  assert.equal(findTemplate("dive")?.key, "deep");
  assert.equal(findTemplate("earni")?.key, "earnings");
  assert.equal(findTemplate("m"), undefined, "one letter is not a prefix");
  assert.equal(findTemplate("re"), undefined, "RESULTADOS and REVIEW: ambiguous");
  assert.equal(findTemplate("zzz"), undefined);
  assert.equal(findTemplate(""), undefined);
});
ok("TPL arguments: picker, apply, ask for a ticker, bad ticker, no-ticker templates, unknown name", () => {
  assert.deepEqual(parseTpl([]), { kind: "menu" });
  assert.deepEqual(parseTpl(["MACRO"]), { kind: "apply", tpl: tpl("macro"), security: "" });
  assert.deepEqual(parseTpl(["PORTFOLIO", "IGNORED"]), { kind: "apply", tpl: tpl("portfolio"), security: "" });
  assert.deepEqual(parseTpl(["EARNINGS"]), { kind: "ask", tpl: tpl("earnings") });
  assert.deepEqual(parseTpl(["EARNINGS", "PETR4"]), { kind: "apply", tpl: tpl("earnings"), security: "PETR4" });
  assert.deepEqual(parseTpl(["DEEP", "AAPL", "US"]), { kind: "apply", tpl: tpl("deep"), security: "AAPL.US" });
  const bad = parseTpl(["EARNINGS", "PETR4", "XYZ"]);
  assert.equal(bad.kind, "ask");
  assert.match((bad as { message?: string }).message ?? "", /Ativo não reconhecido/);
  assert.deepEqual(parseTpl(["NOPE", "PETR4"]), { kind: "unknown", word: "NOPE" });
});
ok("the command line: TEMPLATE / TPL / MODELO are shell commands; the security TPL with a market still parses as a security", () => {
  stub("DESC", true, ["DES"]);
  for (const w of ["TEMPLATE", "TPL", "MODELO"]) {
    const p = parse(`${w} earnings petr4`);
    assert.equal(p.kind, "shell", w);
    if (p.kind === "shell") assert.deepEqual([p.name, p.args], [w, ["EARNINGS", "PETR4"]]);
  }
  assert.equal(parse("tpl").kind, "shell");
  const us = parse("TPL US DES");
  assert.equal(us.kind, "fn");
  if (us.kind === "fn") assert.equal(us.ctx.security, "TPL.US");
});

// ---------------------------------------------------------------- Equity Launchpad desk (the reference screen)
ok("Equity Launchpad: W, three charts and GD; {BENCH} becomes the security's index; the tiles come as a TILES: tail", () => {
  const x = ALL_TEMPLATES.find((y) => y.key === "equitylp")!;
  assert.deepEqual(checkTemplate(x), []);
  assert.deepEqual(templateFns(x), ["W", "CHART", "CHART", "CHART", "GD"]);
  const us = expand(x, { security: "AAPL.US", exists: () => true }).view.panels.map((p) => p.ctx);
  assert.deepEqual(us[1].tails, ["3D", "VS", "IDX_GSPC.YF", "LAX"]);
  assert.deepEqual(us[3].tails, ["3M", "FIELD:CHG_PCT_1D", "HIST"]);
  assert.ok(us[4].tails[0].startsWith("TILES:"));
  assert.equal(us[0].security, undefined);
  const br = expand(x, { security: "PETR4", exists: () => true }).view.panels.map((p) => p.ctx);
  assert.deepEqual(br[1].tails, ["3D", "VS", "IBOV.IDX", "LAX"]);
  assert.equal(benchOf("ITUB4"), "IBOV.IDX");
  assert.equal(benchOf("TAEE11"), "IBOV.IDX");
  assert.equal(benchOf("MSFT.US"), "IDX_GSPC.YF");
});

console.log(`${n} tests passed`);
