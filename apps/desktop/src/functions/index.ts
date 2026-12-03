// Registers every terminal function: each ./<module>.ts here is picked up automatically.
//
// The build reads each module's register({...}) calls (scripts/fn-meta.mjs, query ?fnmeta) and ships only their
// metadata — name, aliases, title, usage, tails, examples and the first sentence of the help — in the boot bundle, so
// HELP, autocomplete, the gallery and the function picker see every function; the implementation loads the first time
// a panel shows one, the full help texts (query ?fnhelp, one lazy chunk) when loadHelp() asks for them.
// Modules whose metadata cannot be read at build time load at boot (the build prints why); modules that do not
// import register are helpers and register nothing.
import { register, registry, setHelpLoader } from "../command";
import { t } from "../format";
import type { FnDef, View } from "../types";
import { el } from "../ui";

type FnMeta = Omit<FnDef, "render">;

interface FnModule {
  /** register({...}) metadata in call order, help cut to its first sentence; only the names for modules loaded at
   *  boot (their register() calls carry the rest); null when the build could not read it (it then loads at boot). */
  defs: FnMeta[] | null;
  /** Sibling modules it imports ("./charts.ts"): they register first, as with static imports. */
  deps: string[];
  /** Loads the implementation (absent for helpers and for modules loaded at boot). */
  load?: () => Promise<unknown>;
}

const modules = import.meta.glob<FnModule>(["./*.ts", "!./index.ts"], { query: "?fnmeta", import: "default", eager: true });
/** Full help texts the summaries in defs cut ({ NAME: [pt, en] }); the build puts them all in one chunk. */
const helpTexts = import.meta.glob<Record<string, [string, string]>>(["./*.ts", "!./index.ts"], { query: "?fnhelp", import: "default" });
setHelpLoader(async () => Object.assign({}, ...(await Promise.all(Object.values(helpTexts).map((load) => load())))));

/** HELP lists functions in registration order: these modules keep the order they had as static imports. Any other
 *  module follows alphabetically. */
const ORDER = [
  "des", "company", "fin", "charts", "analytics", "portfolio", "system", "comps", "estimates", "notebook", "launchpad", "sources",
  "options", "opta", "ostrat", "ernmove", "futures", "fii", "insiders", "stats", "tesouro", "funds", "perf", "tra", "flds", "macro", "markets", "risk",
  "alerts", "ownership", "tools", "macro2", "tracking", "quant", "derivs", "ai", "vintages", "excel", "users", "events",
  "valuation", "gmm", "clock", "chartgrid", "seasonal", "marketmap", "vol", "regimes", "volmulti", "quotes", "cycles",
  "ratesplus", "liquidity", "portfolio2", "signals", "mgmt", "journal", "routines", "hypo", "rulebt", "bt", "maps", "volsurface", "fctr", "chartpresets",
];

/** Module paths in registration order: ORDER, then the rest, each after the siblings it imports. */
function ordered(): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  const visit = (p: string) => {
    if (seen.has(p) || !modules[p]) return;
    seen.add(p);
    modules[p].deps.forEach(visit);
    out.push(p);
  };
  [...ORDER.map((n) => `./${n}.ts`), ...Object.keys(modules)].forEach(visit);
  return out;
}

/** Stand-in for a function until its module loads; the module's own register() then replaces it in the registry. */
function lazy(meta: FnMeta, load: () => Promise<unknown>): FnDef {
  const stub: FnDef = {
    ...meta,
    async render(v: View) {
      v.body.replaceChildren(el("div", { class: "skeleton", "aria-busy": "true" },
        el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })));
      try {
        await load();
      } catch (e) {
        console.error(e);
        throw new Error(t(`Não foi possível carregar ${meta.name} — recarregue a janela (Ctrl+R).`,
                          `Could not load ${meta.name} — reload the window (Ctrl+R).`));
      }
      if (v.signal.aborted) return; // the panel moved on while the module loaded
      const real = registry.get(meta.name);
      if (!real || real === stub) throw new Error(t(`${meta.name}: o módulo não registrou a função.`, `${meta.name}: the module did not register it.`));
      return real.render(v);
    },
  };
  return stub;
}

// Modules that load at boot registered themselves while the glob above was evaluated: re-insert everything in order.
const early = new Map(registry);
registry.clear();
for (const path of ordered()) {
  const mod = modules[path];
  for (const meta of mod.defs ?? []) {
    const def = early.get(meta.name) ?? (mod.load && lazy(meta, mod.load));
    early.delete(meta.name);
    if (def) register(def);
  }
}
for (const def of early.values()) register(def); // boot modules whose metadata could not be read
