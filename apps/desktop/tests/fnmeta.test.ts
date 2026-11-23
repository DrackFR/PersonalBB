// Build-time function metadata (scripts/fn-meta.mjs): what ships eagerly, what loads lazily, what falls back to boot.
// Run: pnpm test.
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
// @ts-expect-error plain JS module without types
import { analyze, bootModules, helpCode, helpSummary, moduleCode } from "../scripts/fn-meta.mjs";

const root = mkdtempSync(path.join(tmpdir(), "fnmeta-"));
const src = path.join(root, "src"), fn = path.join(src, "functions");
mkdirSync(fn, { recursive: true });
const write = (rel: string, text: string) => { writeFileSync(path.join(src, rel), text); return path.join(src, rel); };
write("command.ts", "export function register(d: any) {}\n");
write("format.ts", "export const t = (pt: string, en: string) => pt;\n");
write("shell.ts", 'import { boot } from "./functions/booted";\nboot();\n');

let n = 0;
/** Metadata is built in a vm context (other realm): compare it as JSON. */
const json = (x: unknown) => JSON.parse(JSON.stringify(x));
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

try {
  ok("metadata is evaluated across helpers and imports, render is dropped, the module loads lazily", () => {
    write("functions/helper.ts", 'export const TAILS = ["1Y", "5Y"];\nexport function draw() { document.body; }\n');
    const file = write("functions/alpha.ts", `
      import "./alpha.css";
      import { register } from "../command";
      import { TAILS, draw } from "./helper";
      const NAME = "ALPHA";
      register({ name: NAME, title: ["Alfa", "Alpha"], tails: [...TAILS, "MAX"], usage: NAME, help: ["a", "b"], render() { draw(); } });
      register({ name: "BETA", title: ["B", "B"], usage: "BETA", help: ["b", "b"], render: () => draw() });
    `);
    const m = analyze(file, { srcRoot: src });
    assert.equal(m.reason, null);
    assert.equal(m.eager, false);
    assert.deepEqual(json(m.defs.map((d: any) => d.name)), ["ALPHA", "BETA"]);
    assert.deepEqual(json(m.defs[0].tails), ["1Y", "5Y", "MAX"]);
    assert.ok(!("render" in m.defs[0]));
    assert.deepEqual(m.deps, ["./helper.ts"]);
    const code = moduleCode(file, m);
    assert.match(code, /^import "\.\/alpha\.css";/);
    assert.match(code, /load: \(\) => import\("\.\/alpha\.ts"\)/);
  });

  ok("boot metadata carries the first sentence of the help; ?fnhelp the full texts that differ", () => {
    const file = write("functions/helped.ts", `
      import { register } from "../command";
      register({ name: "LONG", title: ["L", "L"], usage: "LONG", help: ["Primeira frase. Segunda frase longa.", "First sentence. Second, long one."], render() {} });
      register({ name: "SHORT", title: ["S", "S"], usage: "SHORT", help: ["Só uma.", "Just one."], render() {} });
    `);
    const m = analyze(file, { srcRoot: src });
    const defs = JSON.parse(/defs: (\[.*\]), deps:/.exec(moduleCode(file, m))![1]);
    assert.deepEqual(defs.map((d: any) => d.help), [["Primeira frase.", "First sentence."], ["Só uma.", "Just one."]]);
    assert.deepEqual(defs[0].title, ["L", "L"]);
    const full = JSON.parse(/^export default (.*);$/.exec(helpCode(m))![1]);
    assert.deepEqual(full, { LONG: ["Primeira frase. Segunda frase longa.", "First sentence. Second, long one."] });
  });

  ok("the help summary gives every shell cut of the full text (gallery, search, ASK and SEAR catalogues)", () => {
    const gallery = (s: string) => (s.match(/^.*?[.!?](\s|$)/)?.[0] ?? s).trim().slice(0, 240);
    const search = (s: string) => (s.match(/^.*?[.!?](\s|$)/)?.[0] ?? s).trim();
    const ask = (s: string) => { const m = /[.;:](\s|$)/.exec(s); const y = m ? s.slice(0, m.index) : s; return y.length > 110 ? `${y.slice(0, 109)}…` : y; };
    const sear = (s: string) => s.split(/[.;:](\s|$)/)[0].slice(0, 120);
    const texts = [
      "Curva de juros: DI1 e NTN-B. Mais texto depois; e mais.",
      "Who holds it? Owners above 5%; then the rest. More.",
      "Sem ponto final nenhum",
      "Primeira linha sem fim\nsegunda linha. Fim.",
      "Abre o painel (ex.: PETR4 DES) com o resumo. Depois: detalhes.",
      "Valor 1.5 e 2.0 sem quebra. Fim do texto.",
    ];
    for (const s of texts) {
      const sum = helpSummary(s);
      assert.ok(s.startsWith(sum), s);
      for (const cut of [gallery, search, ask, sear]) assert.equal(cut(sum), cut(s), `${cut.name}: ${s}`);
    }
    assert.equal(helpSummary("Curva de juros: DI1 e NTN-B. Mais texto depois; e mais."), "Curva de juros: DI1 e NTN-B.");
    assert.equal(helpSummary("Sem ponto final nenhum"), "Sem ponto final nenhum");
  });

  ok("a module loaded at boot keeps only its names in ?fnmeta (its register() carries the rest), no ?fnhelp texts", () => {
    const file = path.join(fn, "helped.ts");
    const m = analyze(file, { srcRoot: src, boot: true });
    assert.equal(m.eager, true);
    const code = moduleCode(file, m);
    assert.match(code, /import "\.\/helped\.ts";/);
    assert.match(code, /defs: \[\{"name":"LONG"\},\{"name":"SHORT"\}\]/);
    assert.equal(helpCode(m), "export default {};");
  });

  ok("a module without register is a helper: no defs, no loader", () => {
    const m = analyze(path.join(fn, "helper.ts"), { srcRoot: src });
    assert.deepEqual(json(m.defs), []);
    assert.doesNotMatch(moduleCode(path.join(fn, "helper.ts"), m), /load:/);
  });

  ok("metadata that depends on the date loads at boot, with the reason", () => {
    const file = write("functions/dated.ts", `
      import { register } from "../command";
      const Y = String(new Date().getFullYear());
      register({ name: "DATED", title: ["D", "D"], tails: [Y], usage: "DATED", help: ["", ""], render() {} });
    `);
    const m = analyze(file, { srcRoot: src });
    assert.equal(m.eager, true);
    assert.match(m.reason, /current date/);
    assert.match(moduleCode(file, m), /import "\.\/dated\.ts";/);
  });

  ok("metadata reading browser state or a package loads at boot", () => {
    const file = write("functions/browser.ts", `
      import { register } from "../command";
      import { thing } from "some-package";
      register({ name: "BR", title: [thing, "x"], usage: "BR", help: ["", ""], render() {} });
    `);
    const m = analyze(file, { srcRoot: src });
    assert.equal(m.defs, null);
    assert.match(m.reason, /some-package/);
  });

  ok("register used outside a top-level call loads at boot", () => {
    const file = write("functions/loop.ts", `
      import { register } from "../command";
      for (const name of ["A", "B"]) register({ name, title: ["", ""], usage: name, help: ["", ""], render() {} });
    `);
    assert.equal(analyze(file, { srcRoot: src }).eager, true);
  });

  ok("function modules the shell imports statically, and their siblings, are boot modules", () => {
    write("functions/booted.ts", 'import "./helper";\nexport function boot() {}\n');
    const boot = bootModules(fn, src);
    assert.ok(boot.has(path.join(fn, "booted.ts")));
    assert.ok(boot.has(path.join(fn, "helper.ts")));
    assert.ok(!boot.has(path.join(fn, "alpha.ts")));
  });
  ok("the README's function count is the number of distinct registered names", () => {
    // register() keys a Map by name, so aliases are not extra functions and a repeated name would silently replace
    // another one: count distinct names across the real functions folder (what the Functions badge and heading claim).
    const realSrc = path.resolve(import.meta.dirname, "..", "src"), realFn = path.join(realSrc, "functions");
    const boots = bootModules(realFn, realSrc);
    const names: string[] = [];
    for (const f of readdirSync(realFn).filter((x) => x.endsWith(".ts") && x !== "index.ts").sort()) {
      const file = path.join(realFn, f);
      const m = analyze(file, { srcRoot: realSrc, boot: boots.has(file) });
      if (m.defs) names.push(...m.defs.map((d: any) => d.name));
      else names.push(...[...readFileSync(file, "utf8").matchAll(/register\(\{\s*name:\s*"([^"]+)"/g)].map((x) => x[1]));
    }
    const unique = new Set(names);
    assert.equal(unique.size, names.length, `a function name is registered twice: ${names.filter((x, i) => names.indexOf(x) !== i)}`);
    const readme = readFileSync(path.resolve(import.meta.dirname, "..", "..", "..", "README.md"), "utf8");
    const badge = /badge\/functions-(\d+)-/.exec(readme)?.[1], heading = /^(\d+) functions, each opened by a mnemonic/m.exec(readme)?.[1];
    assert.equal(badge, heading, "README: the Functions badge and the line under '## Functions' disagree");
    assert.equal(Number(badge), unique.size,
      `README says ${badge} functions but apps/desktop/src/functions registers ${unique.size}: update the badge and the line under '## Functions'`);
  });
} finally {
  rmSync(root, { recursive: true, force: true });
}
console.log(`${n} passed`);
