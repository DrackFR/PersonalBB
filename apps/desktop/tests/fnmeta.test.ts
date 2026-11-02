// Build-time function metadata (scripts/fn-meta.mjs): what ships eagerly, what loads lazily, what falls back to boot.
// Run: pnpm test.
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
// @ts-expect-error plain JS module without types
import { analyze, bootModules, moduleCode } from "../scripts/fn-meta.mjs";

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
} finally {
  rmSync(root, { recursive: true, force: true });
}
console.log(`${n} passed`);
