// Command grammar:
//   command := [security [qualifier]] [function] [tail…] | function [security] [tail…] | ":" setting
// Qualifiers are original generic names (EQ FX FUT IDX FUND BOND MACRO), not Bloomberg yellow keys.
import { settings } from "./state";
import type { Ctx, FnDef } from "./types";

export const registry = new Map<string, FnDef>();
export const QUALIFIERS = new Set(["EQ", "FX", "FUT", "IDX", "FUND", "BOND", "MACRO"]);
/** Commands that act on the shell rather than rendering in a panel. */
export const SHELL = new Set(["LAYOUT", "GROUP", "PIN", "CLEAR", "BACK"]);

export function register(def: FnDef) {
  registry.set(def.name, def);
}

export function lookup(token: string): FnDef | undefined {
  const up = token.toUpperCase();
  const direct = registry.get(up);
  if (direct) return direct;
  if (!settings.aliases) return undefined;
  for (const d of registry.values()) if (d.aliases?.includes(up)) return d;
  return undefined;
}

const looksLikeTicker = (s: string) => /^[A-Z0-9]{4,6}[0-9]{1,2}[A-Z]?$/.test(s) || /^[A-Z]{1,5}$/.test(s);

export type Parsed =
  | { kind: "setting"; key: string; value: string }
  | { kind: "shell"; name: string; args: string[] }
  | { kind: "fn"; ctx: Ctx; explicitSecurity: boolean }
  | { kind: "error"; message: string };

export function parse(input: string, current?: Ctx): Parsed {
  const raw = input.trim();
  if (!raw) return { kind: "error", message: "" };
  if (raw.startsWith(":")) {
    const [key, ...rest] = raw.slice(1).trim().split(/\s+/);
    return { kind: "setting", key: key.toLowerCase(), value: rest.join(" ") };
  }
  const tokens = raw.toUpperCase().split(/\s+/);
  if (SHELL.has(tokens[0])) return { kind: "shell", name: tokens[0], args: tokens.slice(1) };

  const first = lookup(tokens[0]);
  if (first) {
    let rest = tokens.slice(1);
    let security: string | undefined;
    if (first.needsSecurity && rest.length && !(first.tails ?? []).includes(rest[0]) && looksLikeTicker(rest[0])) {
      security = rest[0];
      rest = rest.slice(1);
      if (rest.length && QUALIFIERS.has(rest[0])) rest = rest.slice(1);
    }
    const explicit = security !== undefined;
    security ??= first.needsSecurity ? current?.security : undefined;
    return { kind: "fn", ctx: { fn: first.name, security, tails: rest }, explicitSecurity: explicit };
  }

  // security-first form
  const security = tokens[0];
  let rest = tokens.slice(1);
  if (rest.length && QUALIFIERS.has(rest[0])) rest = rest.slice(1);
  let fn: FnDef | undefined;
  if (rest.length) {
    fn = lookup(rest[0]);
    if (!fn) return { kind: "error", message: `Função desconhecida: ${rest[0]} — digite HELP` };
    rest = rest.slice(1);
  } else {
    // A bare ticker keeps the panel's security function (e.g. CHART), defaulting to DESC.
    const cur = current && registry.get(current.fn);
    fn = cur?.needsSecurity ? cur : registry.get("DESC");
    rest = cur?.needsSecurity ? current!.tails : [];
  }
  if (!fn) return { kind: "error", message: "DESC não registrado" };
  if (!fn.needsSecurity) return { kind: "fn", ctx: { fn: fn.name, tails: [security, ...rest] }, explicitSecurity: false };
  return { kind: "fn", ctx: { fn: fn.name, security, tails: rest }, explicitSecurity: true };
}

export function ctxToCommand(c: Ctx): string {
  return [c.security, c.fn, ...c.tails].filter(Boolean).join(" ");
}
