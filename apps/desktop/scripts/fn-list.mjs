// The list of every function the app registers, as docs/functions.csv (one row per mnemonic, sorted).
//
//   node apps/desktop/scripts/fn-list.mjs            writes docs/functions.csv
//   node apps/desktop/scripts/fn-list.mjs --check    exit 1 when the file is out of date (tests/fnlist.test.ts)
//
// Read from the same build-time metadata as the Functions badge (fn-meta.mjs): the top-level register({...}) calls of
// src/functions/*.ts. Columns: mnemonic; aliases; title (pt); title (en); usage; categories (shell/fncats.ts);
// module; what it does (first sentence of the pt help). Separator ";", UTF-8 with BOM so a spreadsheet opens it.
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { analyze, helpSummary } from "./fn-meta.mjs";

const here = import.meta.dirname;
const srcRoot = path.resolve(here, "..", "src"), fnDir = path.join(srcRoot, "functions");
export const OUT = path.resolve(here, "..", "..", "..", "docs", "functions.csv");

const pair = (x) => (Array.isArray(x) ? [String(x[0] ?? ""), String(x[1] ?? x[0] ?? "")] : [String(x ?? ""), String(x ?? "")]);
const cell = (s) => { const t = String(s).replace(/\s+/g, " ").trim(); return /[;"]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t; };

function categories() {
  const text = readFileSync(path.join(srcRoot, "shell", "fncats.ts"), "utf8");
  const out = new Map();
  for (const m of text.matchAll(/^\s*([A-Z][A-Z0-9]{0,9}):\s*\[([^\]]*)\]/gm)) {
    out.set(m[1], [...m[2].matchAll(/"([^"]+)"/g)].map((x) => x[1]).join(" "));
  }
  return out;
}

export function rows() {
  const cats = categories(), out = [];
  for (const f of readdirSync(fnDir).filter((x) => x.endsWith(".ts") && x !== "index.ts").sort()) {
    const file = path.join(fnDir, f);
    const m = analyze(file, { srcRoot });
    if (m.defs) {
      for (const d of m.defs) {
        const [pt, en] = pair(d.title), help = pair(d.help)[0];
        out.push([d.name, (d.aliases ?? []).join(" "), pt, en, d.usage ?? "", cats.get(d.name) ?? "", f, helpSummary(help)]);
      }
    } else {  // metadata the build cannot evaluate (it loads at boot): the names only
      for (const x of readFileSync(file, "utf8").matchAll(/register\(\{\s*name:\s*"([^"]+)"/g)) {
        out.push([x[1], "", "", "", "", cats.get(x[1]) ?? "", f, ""]);
      }
    }
  }
  return out.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
}

export function render() {
  const head = ["mnemonic", "aliases", "title_pt", "title_en", "usage", "categories", "module", "what_it_does_pt"];
  return "﻿" + [head, ...rows()].map((r) => r.map(cell).join(";")).join("\n") + "\n";
}

if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(here, "fn-list.mjs")) {
  const text = render();
  if (process.argv.includes("--check")) {
    let have = "";
    try { have = readFileSync(OUT, "utf8").replaceAll("\r\n", "\n"); } catch { /* missing */ }
    if (have !== text) { console.error("docs/functions.csv is out of date: node apps/desktop/scripts/fn-list.mjs"); process.exit(1); }
  } else {
    writeFileSync(OUT, text);
    console.log(`${text.split("\n").length - 2} functions -> ${OUT}`);
  }
}
