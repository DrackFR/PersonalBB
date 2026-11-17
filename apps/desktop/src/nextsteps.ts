// "Próximos passos": related functions offered as small links in each panel's footer (panels.ts paints them).
// Pure data and logic (no DOM, no registry import) so it can be unit-tested; the caller says which functions exist
// and whether each one takes a security.
import type { Ctx } from "./types";

/** Function -> the functions a user typically opens next from it, most useful first. Targets that are not registered
 *  in this build are skipped at render time, so the map may name functions that ship later. */
export const NEXT_STEPS: Readonly<Record<string, readonly string[]>> = {
  // company research
  DESC: ["FIN", "DOCS", "HDS"],
  FIN: ["DCF", "COMP", "EST"],
  COMP: ["FIN", "DCF", "WACC"],
  DCF: ["WACC", "COMP", "EST"],
  WACC: ["DCF", "COMP"],
  EST: ["ERN", "FIN", "DCF"],
  DOCS: ["CN", "ALRT"],
  CN: ["DOCS", "NEWS"],
  DIV: ["DVDCAL", "GD"],
  HDS: ["INS", "MEMB"],
  INS: ["HDS", "DOCS"],
  GD: ["CHART", "DIV", "CN"],
  // charts and volatility
  CHART: ["GARCH", "REGM", "SEAS"],
  SEAS: ["CHART", "EVTS"],
  HRH: ["STAT", "SDIAG", "CHART"],
  STAT: ["HRH", "BETA", "CHART"],
  DOM: ["TAS", "PERP", "CHART"],
  TAS: ["DOM", "PERP", "CHART"],
  GARCH: ["VOLS", "VCON", "REGM"],
  REGM: ["RMAP", "GARCH"],
  OPT: ["IVS", "HIVG", "OBT"],
  IVS: ["OPT", "HIVG"],
  HIVG: ["IVS", "OBT", "GARCH"],
  OBT: ["OPT", "BTST"],
  // monitors and alerts
  W: ["CGRID", "DVDCAL"],
  NEWS: ["CN", "ALRT"],
  ALRT: ["SALT", "DOCS"],
  SALT: ["ALRT", "W"],
  // portfolio and risk
  PORT: ["PERF", "RISK", "ATTR"],
  PERF: ["ATTR", "RISK"],
  RISK: ["SCEN", "EXPO"],
  ATTR: ["EXPO", "PERF"],
  EXPO: ["FACT", "RISK"],
  SCEN: ["RISK", "EXPO"],
  // quant
  FACT: ["FCTR", "BTST"],
  FCTR: ["FACT", "RBT"],
  RBT: ["BTST", "VTGT"],
  BTST: ["RBT", "EVTS"],
  // rates, macro and flows
  MACRO: ["SERIES", "CAL", "FOCUS"],
  GMM: ["MMAP", "CAL"],
  CAL: ["ECON", "FOCUS"],
  FOCUS: ["WIRP", "CURVE"],
  CURVE: ["WIRP", "BOND", "SWAP"],
  FLOW: ["LIQ", "USD"],
  LIQ: ["FLOW"],
  DEB: ["CRED", "CURVE"],
  CRED: ["DEB", "CURVE"],
};

/** Targets that accept the W list as their first tail ("CGRID @DIVIDENDOS"). */
const LIST_AWARE = new Set(["CGRID"]);
/** At most this many links per panel (the footer is one 16 px line). */
export const MAX_STEPS = 3;

export interface FnInfo { needsSecurity?: boolean }

export interface NextStep {
  fn: string;
  /** Command line that opens it in the same panel: the panel's security for security functions, the W list for
   *  list-aware ones. */
  cmd: string;
  /** The GET the target makes first, to warm on hover (prefetch.ts); null when it is not cheaply derivable. */
  warm: string | null;
}

/** The first request each target function makes for a bare "<security> <FN>" (the same URL string as its render(), so a
 *  click while the warm-up still runs shares that fetch). Only public, read-only data: nothing personal (own
 *  estimates, ledger, theses, alerts), nothing from ASK or the AI, no job or side-effect route. A target missing here
 *  is simply not warmed (FIN, whose request depends on the saved tab and period, EST, which is the user's own data...). */
const WARM: Readonly<Record<string, (sec: string) => string>> = {
  CHART: (s) => `/api/prices/${s}`,   // charts.ts
  GD: (s) => `/api/prices/${s}`,      // launchpad.ts
  DESC: (s) => `/api/security/${s}`,  // des.ts
  DIV: (s) => `/api/div/${s}`,        // company.ts
  DOCS: (s) => `/api/docs/${s}?`,     // company.ts (the trailing "?" is its empty query string)
  CN: (s) => `/api/docs/${s}`,        // launchpad.ts
  HDS: (s) => `/api/holders/${s}?`,   // ownership.ts
};
/** Routes that must never be warmed (a guard on top of the table above; also covered by the unit test). */
export const NEVER_WARM = /^\/api\/(ask|ai|jobs?|ledger|portfolio|thes[ei]s|decisions?|drawings|alerts|watch|estimates|dcf|account|vault|settings|diagnostics|connectors|import)(?=[/?]|$)/;
const SECURITY_ID = /^[A-Za-z0-9][A-Za-z0-9._=^-]{0,31}$/;

/** The URL to warm when the pointer rests on the NEXT chip of `fn` for `security`, or null. */
export function warmUrl(fn: string, security: string | undefined | null): string | null {
  const make = WARM[fn];
  if (!make || !security || !SECURITY_ID.test(security)) return null;
  const url = make(security);
  return NEVER_WARM.test(url) ? null : url;
}

/** The next steps for what a panel shows, limited to registered functions other than the current one. */
export function nextSteps(ctx: Ctx | null, lookup: (fn: string) => FnInfo | undefined): NextStep[] {
  if (!ctx) return [];
  const list = ctx.fn === "W" && ctx.tails[0]?.startsWith("@") ? ctx.tails[0] : null;
  const out: NextStep[] = [];
  for (const fn of NEXT_STEPS[ctx.fn] ?? []) {
    const def = fn === ctx.fn ? undefined : lookup(fn);
    if (!def) continue;
    const parts = def.needsSecurity && ctx.security ? [ctx.security, fn] : [fn];
    if (list && LIST_AWARE.has(fn)) parts.push(list);
    out.push({ fn, cmd: parts.join(" "), warm: def.needsSecurity ? warmUrl(fn, ctx.security) : null });
    if (out.length === MAX_STEPS) break;
  }
  return out;
}
