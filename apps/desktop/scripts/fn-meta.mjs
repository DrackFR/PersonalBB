// Build-time function metadata (Vite plugin, query "?fnmeta").
//
// functions/index.ts imports every ./<module>.ts?fnmeta eagerly. For each module this plugin reads the top-level
// register({...}) calls, evaluates their arguments at build time in an isolated context (only the declarations the
// arguments need, across sibling modules), and emits:
//
//   import "./x.css";                                   // the module's side-effect imports stay at boot
//   export default { defs: [...], deps: [...], load: () => import("./x.ts") };
//
// defs is the metadata (every property but render) in call order; deps the sibling modules it imports (they register
// first, as with static imports); load brings in the implementation on first use. The help texts are most of that
// metadata, and the boot needs only their first sentence (autocomplete, gallery cards, ASK's catalogue): defs carry
// that summary, and <module>.ts?fnhelp serves the full texts ({ NAME: [pt, en] }, only those that differ), which the
// build puts in one lazy chunk that loadHelp() (command.ts) fetches for HELP <FN>, the picker and the gallery filter.
// Modules imported at boot keep only their names in defs (for the order): their own register() calls carry the rest.
// Two kinds of module are imported
// statically instead (eager): those the shell already imports at boot (functions/tools via panels.ts…, and the
// siblings they import), and those whose metadata cannot be read this way — it needs browser state, the current
// date, a register() outside a top-level call… (the build prints why). A module that does not import register is a
// helper: no defs.
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import vm from "node:vm";
import ts from "typescript";

export const QUERY = "?fnmeta";
export const HELP_QUERY = "?fnhelp";

/** Thrown for metadata the build cannot evaluate; the module then loads at boot. */
class Unreadable extends Error {}

// ------------------------------------------------------------------ parsing

/** Top-level declarations, imports and exports of one module. */
class Source {
  constructor(file, text) {
    this.file = file;
    this.sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
    /** local name -> declaration node (VariableDeclaration, FunctionDeclaration, ClassDeclaration, EnumDeclaration) */
    this.locals = new Map();
    /** local name -> { spec, imported } for value imports ("default", a name, or "*") */
    this.imports = new Map();
    /** exported name -> { local } | { spec, imported } */
    this.exports = new Map();
    this.starExports = [];
    /** import declarations, in source order */
    this.importDecls = [];
    for (const s of this.sf.statements) this.scan(s);
  }

  scan(s) {
    if (ts.isImportDeclaration(s)) return this.scanImport(s);
    if (ts.isExportDeclaration(s)) return this.scanExport(s);
    const exported = hasModifier(s, ts.SyntaxKind.ExportKeyword);
    const isDefault = hasModifier(s, ts.SyntaxKind.DefaultKeyword);
    if (ts.isVariableStatement(s)) {
      for (const d of s.declarationList.declarations) {
        for (const name of bindingNames(d.name)) {
          this.locals.set(name, d);
          if (exported) this.exports.set(name, { local: name });
        }
      }
    } else if ((ts.isFunctionDeclaration(s) || ts.isClassDeclaration(s) || ts.isEnumDeclaration(s)) && s.name) {
      this.locals.set(s.name.text, s);
      if (exported) this.exports.set(isDefault ? "default" : s.name.text, { local: s.name.text });
    }
  }

  scanImport(s) {
    const spec = s.moduleSpecifier.text;
    const clause = s.importClause;
    const values = [];
    if (clause && !clause.isTypeOnly) {
      if (clause.name) values.push([clause.name.text, "default"]);
      const nb = clause.namedBindings;
      if (nb && ts.isNamespaceImport(nb)) values.push([nb.name.text, "*"]);
      else if (nb) for (const e of nb.elements) if (!e.isTypeOnly) values.push([e.name.text, (e.propertyName ?? e.name).text]);
    }
    for (const [local, imported] of values) this.imports.set(local, { spec, imported });
    this.importDecls.push({ spec, sideEffect: !clause, values: values.length, node: s });
  }

  scanExport(s) {
    if (s.isTypeOnly) return;
    const spec = s.moduleSpecifier?.text;
    if (!s.exportClause) {
      if (spec) this.starExports.push(spec);
      return;
    }
    if (!ts.isNamedExports(s.exportClause)) return;
    for (const e of s.exportClause.elements) {
      if (e.isTypeOnly) continue;
      const orig = (e.propertyName ?? e.name).text;
      this.exports.set(e.name.text, spec ? { spec, imported: orig } : { local: orig });
    }
  }
}

const hasModifier = (node, kind) => !!ts.canHaveModifiers(node) && !!ts.getModifiers(node)?.some((m) => m.kind === kind);

function bindingNames(name) {
  if (ts.isIdentifier(name)) return [name.text];
  return name.elements.flatMap((e) => (ts.isOmittedExpression(e) ? [] : bindingNames(e.name)));
}

/** True when the identifier reads a binding (not a property name, declaration name, label…). */
function isReference(id) {
  const p = id.parent;
  if (!p) return false;
  if (ts.isPropertyAccessExpression(p)) return p.expression === id;
  if (ts.isQualifiedName(p) || ts.isMetaProperty(p) || ts.isLabeledStatement(p) || ts.isBreakOrContinueStatement(p)) return false;
  if (ts.isImportSpecifier(p) || ts.isExportSpecifier(p) || ts.isImportClause(p) || ts.isNamespaceImport(p)) return false;
  if (ts.isBindingElement(p)) return p.initializer === id;
  const named = ts.isPropertyAssignment(p) || ts.isPropertyDeclaration(p) || ts.isMethodDeclaration(p)
    || ts.isGetAccessorDeclaration(p) || ts.isSetAccessorDeclaration(p) || ts.isEnumMember(p) || ts.isVariableDeclaration(p)
    || ts.isParameter(p) || ts.isFunctionDeclaration(p) || ts.isFunctionExpression(p) || ts.isClassDeclaration(p)
    || ts.isClassExpression(p) || ts.isEnumDeclaration(p);
  return !(named && p.name === id);
}

const isFunctionValue = (n) => !!n && (ts.isArrowFunction(n) || ts.isFunctionExpression(n));

/** A function whose body does not run when the surrounding code is evaluated: everything except callbacks passed
 *  to a call (`TYPES.map((x) => …)`) and immediately invoked functions. */
function isDeferred(n) {
  if (isFunctionValue(n)) {
    let child = n, p = n.parent;
    while (p && ts.isParenthesizedExpression(p)) { child = p; p = p.parent; }
    return !((ts.isCallExpression(p) || ts.isNewExpression(p)) && (p.expression === child || p.arguments?.includes(child)));
  }
  return ts.isFunctionLike(n);
}

/** Names read when `node` is evaluated (bodies of deferred functions excluded, types ignored). */
function references(node, out = new Set()) {
  const visit = (n) => {
    if (ts.isTypeNode(n) || ts.isTypeAliasDeclaration(n) || ts.isInterfaceDeclaration(n) || ts.isTypeParameterDeclaration(n)) return;
    if (ts.isIdentifier(n)) {
      if (isReference(n)) out.add(n.text);
      return;
    }
    if (isDeferred(n)) return;
    ts.forEachChild(n, visit);
  };
  visit(node);
  return out;
}

/** References of a declaration when it is used: a function's body counts, since it is likely called. */
function declarationReferences(decl) {
  const fn = ts.isFunctionDeclaration(decl) ? decl : ts.isVariableDeclaration(decl) && isFunctionValue(decl.initializer) ? decl.initializer : null;
  if (!fn) return references(decl);
  const out = new Set();
  for (const p of fn.parameters) references(p, out);
  if (fn.body) references(fn.body, out);
  return out;
}

// ------------------------------------------------------------------ closure of the metadata expressions

class Closure {
  constructor(load, srcRoot) {
    this.load = load;
    this.srcRoot = srcRoot;
    /** file -> Set<declaration node> */
    this.decls = new Map();
    /** file -> Map<local name, { file, local }> (value imported from a module in the closure) */
    this.links = new Map();
    /** file -> Map<local name, spec> (value imported from a package or a module outside src) */
    this.external = new Map();
    /** file -> Set<local name> read by other files */
    this.exported = new Map();
  }

  /** Absolute .ts path of a relative import inside src, or null (package, CSS, outside src). */
  resolve(from, spec) {
    if (!spec.startsWith(".")) return null;
    const base = path.resolve(path.dirname(from), spec);
    const file = base.endsWith(".ts") ? base : `${base}.ts`;
    if (!file.startsWith(this.srcRoot + path.sep)) return null;
    try {
      return statSync(file).isFile() ? file : null;
    } catch {
      return null;
    }
  }

  use(file, name) {
    const src = this.load(file);
    const decl = src.locals.get(name);
    if (decl) return this.include(src, decl);
    const imp = src.imports.get(name);
    if (!imp) return; // a global, or a local of a callback
    const target = imp.imported === "*" ? null : this.resolve(file, imp.spec);
    const found = target && this.exportOf(target, imp.imported, new Set());
    if (!found) return void bucket(this.external, file, Map).set(name, imp.spec);
    bucket(this.links, file, Map).set(name, found);
    bucket(this.exported, found.file, Set).add(found.local);
    this.use(found.file, found.local);
  }

  exportOf(file, name, seen) {
    if (seen.has(file)) return null;
    seen.add(file);
    const src = this.load(file);
    const e = src.exports.get(name);
    if (e?.local) return { file, local: e.local };
    if (e?.spec) {
      const target = this.resolve(file, e.spec);
      return target ? this.exportOf(target, e.imported, seen) : null;
    }
    for (const spec of src.starExports) {
      const target = this.resolve(file, spec);
      const hit = target && this.exportOf(target, name, seen);
      if (hit) return hit;
    }
    return null;
  }

  include(src, decl) {
    const set = bucket(this.decls, src.file, Set);
    if (set.has(decl)) return;
    set.add(decl);
    for (const name of declarationReferences(decl)) this.use(src.file, name);
  }

  /** Files in evaluation order (dependencies first). */
  order(root) {
    const out = [], state = new Map();
    const visit = (file) => {
      if (state.get(file) === "done") return;
      if (state.get(file) === "open") throw new Unreadable(`import cycle through ${path.basename(file)}`);
      state.set(file, "open");
      for (const { file: dep } of this.links.get(file)?.values() ?? []) visit(dep);
      state.set(file, "done");
      out.push(file);
    };
    visit(root);
    return out;
  }
}

function bucket(map, key, Kind) {
  let v = map.get(key);
  if (!v) map.set(key, (v = new Kind()));
  return v;
}

function declarationText(src, decl) {
  if (ts.isVariableDeclaration(decl)) {
    const flags = decl.parent.flags;
    const kw = flags & ts.NodeFlags.Const ? "const" : flags & ts.NodeFlags.Let ? "let" : "var";
    return `${kw} ${decl.getText(src.sf)};`;
  }
  return decl.getText(src.sf).replace(/^(export\s+)?(default\s+)?(declare\s+)?/, "");
}

/** One function expression evaluating to the register() arguments, as TypeScript source. */
function program(closure, root, args) {
  const files = closure.order(root);
  const id = new Map(files.map((f, i) => [f, `__m${i}`]));
  const scopes = files.map((file) => {
    const src = closure.load(file);
    const lines = [];
    for (const [local, { file: f, local: l }] of closure.links.get(file) ?? []) lines.push(`const ${local} = ${id.get(f)}.${l};`);
    for (const [local, spec] of closure.external.get(file) ?? []) lines.push(`const ${local} = __external(${JSON.stringify(local)}, ${JSON.stringify(spec)});`);
    const decls = [...(closure.decls.get(file) ?? [])].sort((a, b) => a.pos - b.pos);
    for (const d of decls) lines.push(declarationText(src, d));
    const result = file === root
      ? `[${args.map((a) => a.getText(src.sf)).join(", ")}]`
      : `{ ${[...(closure.exported.get(file) ?? [])].join(", ")} }`;
    return `const ${id.get(file)} = (() => {\n${lines.join("\n")}\nreturn ${result};\n})();`;
  });
  return `(function (__external) {\n"use strict";\n${scopes.join("\n")}\nreturn ${id.get(root)};\n})`;
}

// ------------------------------------------------------------------ evaluation

/** Two clocks and random sources far apart: metadata that differs between them depends on when it runs. */
const RUNS = [
  { now: Date.UTC(2001, 0, 15, 12), random: 0.25 },
  { now: Date.UTC(2099, 6, 15, 12), random: 0.75 },
];

function external(name, spec) {
  const fail = () => { throw new Unreadable(`uses ${name} from "${spec}"`); };
  return new Proxy(function () {}, { get: fail, apply: fail, construct: fail, has: fail, ownKeys: fail });
}

function evaluate(js, run) {
  const ctx = vm.createContext({ __external: external });
  vm.runInContext(`{
    const D = Date, now = ${run.now};
    globalThis.Date = class extends D { constructor(...a) { super(...(a.length ? a : [now])); } static now() { return now; } };
    Math.random = () => ${run.random};
  }`, ctx);
  try {
    return vm.runInContext(`(${js.trim().replace(/;$/, "")})(__external)`, ctx, { timeout: 2000 });
  } catch (e) {
    if (e instanceof Unreadable) throw e;
    throw new Unreadable(`evaluation failed: ${e?.message ?? e}`);
  }
}

function plain(v, where) {
  if (v === null || v === undefined || ["string", "number", "boolean"].includes(typeof v)) return v;
  if (Array.isArray(v)) return v.map((x, i) => plain(x, `${where}[${i}]`));
  const proto = Object.getPrototypeOf(v);
  if (Object.prototype.toString.call(v) === "[object Object]" && (proto === null || Object.getPrototypeOf(proto) === null)) {
    return Object.fromEntries(Object.keys(v).map((k) => [k, plain(v[k], `${where}.${k}`)]));
  }
  throw new Unreadable(`"${where}" is not plain data`);
}

function metadata(def, i) {
  if (!def || typeof def !== "object") throw new Unreadable(`register() call #${i + 1} does not pass an object`);
  if (typeof def.render !== "function") throw new Unreadable(`register() call #${i + 1} has no render function`);
  const out = {};
  for (const key of Object.keys(def)) {
    const v = def[key];
    if (typeof v === "function") {
      if (key !== "render") throw new Unreadable(`"${key}" is a function (only render may be)`);
      continue;
    }
    out[key] = plain(v, key);
  }
  if (typeof out.name !== "string" || !out.name) throw new Unreadable(`register() call #${i + 1} has no name`);
  return out;
}

// ------------------------------------------------------------------ module analysis

/**
 * Analyse one function module.
 * @returns {{ defs: object[] | null, deps: string[], sideEffects: string[], eager: boolean, reason: string | null, files: string[] }}
 */
export function analyze(file, { srcRoot, boot = false, load = cachedSource } = {}) {
  const src = load(file);
  const closure = new Closure(load, srcRoot);
  const dir = path.dirname(file);
  const deps = [], sideEffects = [];
  for (const imp of src.importDecls) {
    const target = closure.resolve(file, imp.spec);
    const sibling = target && path.dirname(target) === dir;
    if (sibling && (imp.sideEffect || imp.values)) deps.push(`./${path.basename(target)}`);
    else if (imp.sideEffect) sideEffects.push(imp.spec);
  }
  const base = { deps: [...new Set(deps)], sideEffects, files: [file] };

  const command = path.join(srcRoot, "command.ts");
  const registerName = [...src.imports].find(([, i]) => i.imported === "register" && closure.resolve(file, i.spec) === command)?.[0];
  if (!registerName) return { ...base, defs: [], eager: false, reason: null };

  const calls = src.sf.statements
    .filter((s) => ts.isExpressionStatement(s) && ts.isCallExpression(s.expression)
      && ts.isIdentifier(s.expression.expression) && s.expression.expression.text === registerName)
    .map((s) => s.expression);
  try {
    if (!calls.length) throw new Unreadable("imports register but has no top-level register(...) call");
    if (calls.some((c) => c.arguments.length !== 1)) throw new Unreadable("register() takes exactly one argument");
    if (countUses(src.sf, registerName) !== calls.length) throw new Unreadable("register is used outside top-level register(...) calls");
    const args = calls.map((c) => c.arguments[0]);
    for (const a of args) for (const name of references(a)) closure.use(file, name);
    const files = [...new Set([file, ...closure.decls.keys(), ...closure.links.keys()])];
    const out = ts.transpileModule(program(closure, file, args), {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext }, reportDiagnostics: true,
    });
    if (out.diagnostics?.length) throw new Unreadable(ts.flattenDiagnosticMessageText(out.diagnostics[0].messageText, " "));
    const [first, second] = RUNS.map((run) => evaluate(out.outputText, run).map(metadata));
    const defs = first;
    if (JSON.stringify(first) !== JSON.stringify(second)) return { ...base, files, defs, eager: true, reason: "metadata depends on the current date or on Math.random" };
    return { ...base, files, defs, eager: boot, reason: null };
  } catch (e) {
    if (!(e instanceof Unreadable)) throw e;
    return { ...base, defs: null, eager: true, reason: e.message };
  }
}

function countUses(sf, name) {
  let n = 0;
  const visit = (node) => {
    if (ts.isIdentifier(node) && node.text === name && isReference(node)) n++;
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return n;
}

/** The part of a help text the boot needs: through the end of its first sentence, as the shell cuts it
 *  (gallery/search: /^.*?[.!?](\s|$)/; ASK and SEAR catalogues: up to /[.;:](\s|$)/), whichever ends later, so every
 *  one of those cuts gives the same result on the summary as on the full text. A text either cut cannot find (no
 *  sentence end on the first line) stays whole. */
export function helpSummary(s) {
  const sentence = /^.*?[.!?](\s|$)/.exec(s);
  const clause = /[.;:](\s|$)/.exec(s);
  if (!sentence || !clause) return s;
  return s.slice(0, Math.max(sentence.index + sentence[0].length, clause.index + clause[0].length)).trimEnd();
}

const summarised = (d) => (Array.isArray(d.help) ? { ...d, help: d.help.map((h) => (typeof h === "string" ? helpSummary(h) : h)) } : d);

/** The ?fnmeta module for an analysed file. */
export function moduleCode(file, m) {
  const self = JSON.stringify(`./${path.basename(file)}`);
  const lines = m.sideEffects.map((s) => `import ${JSON.stringify(s)};`);
  if (m.eager) lines.push(`import ${self};`);
  const lazy = m.defs?.length && !m.eager;
  const load = lazy ? `, load: () => import(${self})` : "";
  // Loaded at boot: the module's register() calls carry the metadata, index.ts needs only the names (order).
  const defs = m.defs && (m.eager ? m.defs.map((d) => ({ name: d.name })) : m.defs.map(summarised));
  lines.push(`export default { defs: ${JSON.stringify(defs)}, deps: ${JSON.stringify(m.deps)}${load} };`);
  return lines.join("\n");
}

/** The ?fnhelp module: the full help texts the ?fnmeta summaries cut ({ NAME: [pt, en] }; empty for boot modules,
 *  which register their full texts themselves). */
export function helpCode(m) {
  const out = {};
  if (m.defs?.length && !m.eager) {
    for (const d of m.defs) if (JSON.stringify(summarised(d).help) !== JSON.stringify(d.help)) out[d.name] = d.help;
  }
  return `export default ${JSON.stringify(out)};`;
}

/** Function modules the rest of src imports statically, plus the siblings those import: they load at boot anyway,
 *  and a dynamic loader for them would only split the boot bundle into more chunks. */
export function bootModules(fnDir, srcRoot, load = cachedSource) {
  const closure = new Closure(load, srcRoot);
  const queue = [];
  const outside = readdirSync(srcRoot, { recursive: true }).map((f) => path.join(srcRoot, f))
    .filter((f) => f.endsWith(".ts") && path.dirname(f) !== fnDir);
  const imported = (file) => load(file).importDecls.filter((i) => i.sideEffect || i.values)
    .map((i) => closure.resolve(file, i.spec)).filter((t) => t && path.dirname(t) === fnDir);
  for (const file of outside) queue.push(...imported(file));
  const out = new Set();
  while (queue.length) {
    const file = queue.pop();
    if (out.has(file)) continue;
    out.add(file);
    queue.push(...imported(file));
  }
  return out;
}

const sources = new Map();
function cachedSource(file) {
  const st = statSync(file);
  const key = `${st.mtimeMs}:${st.size}`;
  const hit = sources.get(file);
  if (hit?.key === key) return hit.src;
  const src = new Source(file, readFileSync(file, "utf8"));
  sources.set(file, { key, src });
  return src;
}

/** Vite plugin serving <functions dir>/<module>.ts?fnmeta and ?fnhelp. */
export function fnMeta({ dir }) {
  const fnDir = path.resolve(dir);
  const srcRoot = path.dirname(fnDir);
  /** file -> { m, boot, stamps } — ?fnmeta and ?fnhelp share one analysis while none of the files it read changed. */
  const memo = new Map();
  const stamp = (f) => { try { const st = statSync(f); return `${st.mtimeMs}:${st.size}`; } catch { return ""; } };
  const analysed = (file) => {
    const boot = bootModules(fnDir, srcRoot).has(file);
    const hit = memo.get(file);
    if (hit && hit.boot === boot && hit.stamps.every(([f, s]) => stamp(f) === s)) return hit.m;
    const m = analyze(file, { srcRoot, boot });
    memo.set(file, { m, boot, stamps: m.files.map((f) => [f, stamp(f)]) });
    return m;
  };
  return {
    name: "pbb-fn-meta",
    enforce: "pre",
    load(id) {
      const query = id.endsWith(QUERY) ? QUERY : id.endsWith(HELP_QUERY) ? HELP_QUERY : null;
      if (!query) return null;
      // Vite ids use forward slashes on Windows too (D:/…); path.resolve gives the native form fnDir uses.
      const file = path.resolve(id.slice(0, -query.length));
      if (path.dirname(file) !== fnDir) return null;
      const m = analysed(file);
      for (const f of m.files) this.addWatchFile(f);
      if (m.reason && query === QUERY) this.warn(`${path.basename(file)} loads at boot: ${m.reason}`);
      return query === QUERY ? moduleCode(file, m) : helpCode(m);
    },
  };
}
