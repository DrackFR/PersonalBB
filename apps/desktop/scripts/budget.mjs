// Boot-JS budget: the JavaScript the window loads before the first panel can render — the entry chunk and
// everything it imports statically (lazy function chunks excluded). Run after `vite build` (pnpm run budget).
//
//   node scripts/budget.mjs [--dist <dir>] [--update]
//
// Fails when the raw or gzip size exceeds scripts/budget.json by more than its tolerance. --update records the
// current size as the new budget (after an intentional increase; say why in the commit).
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const here = path.dirname(fileURLToPath(import.meta.url));
const BUDGET_FILE = path.join(here, "budget.json");

/** Static import specifiers of a built chunk (`import{a}from"./x.js"`, `import"./x.js"`, `export*from"./x.js"`); not import(). */
export function staticImports(code) {
  const re = /(?:^|[;}\s])(?:import|export)\s*(?:[\w$*{}\s,]+?\s*from\s*)?["'](\.{1,2}\/[^"']+?\.js)["']/g;
  return [...code.matchAll(re)].map((m) => m[1]);
}

/** Entry scripts and modulepreload links of the built index.html, as paths inside dist. */
export function htmlRoots(html) {
  const tags = [...html.matchAll(/<script[^>]*\stype="module"[^>]*\ssrc="([^"]+)"/g), ...html.matchAll(/<link[^>]*\srel="modulepreload"[^>]*\shref="([^"]+)"/g)];
  return tags.map((m) => m[1].replace(/^\.?\//, ""));
}

/** Every JS file reachable from the HTML through static imports, with raw and gzip sizes. */
export function bootFiles(dist) {
  const seen = new Map();
  const queue = htmlRoots(readFileSync(path.join(dist, "index.html"), "utf8"));
  while (queue.length) {
    const rel = queue.shift();
    if (seen.has(rel)) continue;
    const buf = readFileSync(path.join(dist, rel));
    seen.set(rel, { bytes: buf.length, gzip: gzipSync(buf).length });
    for (const spec of staticImports(buf.toString("utf8"))) queue.push(path.posix.normalize(path.posix.join(path.posix.dirname(rel), spec)));
  }
  return seen;
}

const kb = (n) => `${(n / 1024).toFixed(1)} KB`;

function main(argv) {
  const dist = path.resolve(argv.includes("--dist") ? argv[argv.indexOf("--dist") + 1] : path.join(here, "..", "dist"));
  if (!existsSync(path.join(dist, "index.html"))) {
    console.error(`budget: ${dist}/index.html not found — run vite build first`);
    return 2;
  }
  const files = bootFiles(dist);
  const total = [...files.values()].reduce((a, f) => ({ bytes: a.bytes + f.bytes, gzip: a.gzip + f.gzip }), { bytes: 0, gzip: 0 });
  for (const [rel, f] of [...files].sort((a, b) => b[1].bytes - a[1].bytes)) console.log(`  ${kb(f.bytes).padStart(10)}  ${kb(f.gzip).padStart(9)} gz  ${rel}`);
  console.log(`  ${kb(total.bytes).padStart(10)}  ${kb(total.gzip).padStart(9)} gz  boot JS (${files.size} files)`);

  const budget = JSON.parse(readFileSync(BUDGET_FILE, "utf8"));
  if (argv.includes("--update")) {
    writeFileSync(BUDGET_FILE, `${JSON.stringify({ ...budget, bootJs: total, measured: new Date().toISOString().slice(0, 10) }, null, 2)}\n`);
    console.log(`budget: recorded ${kb(total.bytes)} (${kb(total.gzip)} gz) in ${path.relative(process.cwd(), BUDGET_FILE)}`);
    return 0;
  }
  const limit = (n) => Math.round(n * (1 + budget.tolerance));
  const over = ["bytes", "gzip"].filter((k) => total[k] > limit(budget.bootJs[k]));
  const line = `limit ${kb(limit(budget.bootJs.bytes))} (${kb(limit(budget.bootJs.gzip))} gz) = budget of ${budget.measured} + ${budget.tolerance * 100}%`;
  if (over.length) {
    console.error(`budget: boot JS over the limit — ${line}. Load the new code lazily, or run with --update if the growth is intended.`);
    return 1;
  }
  console.log(`budget: ok — ${line}`);
  return 0;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) process.exitCode = main(process.argv.slice(2));
