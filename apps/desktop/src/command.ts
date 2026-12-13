// Command grammar:
//   command := [security [qualifier]] [function] [tail…] | function [security] [tail…] | ":" setting
// Qualifiers are original generic names (EQ FX FUT IDX FUND BOND MACRO), not Bloomberg yellow keys.
import { t } from "./format";
import { settings } from "./state";
import { biReitCommand } from "./functions/reit-bi";
import type { Ctx, FnDef } from "./types";

export const registry = new Map<string, FnDef>();
export const QUALIFIERS = new Set(["EQ", "EQUITY", "FX", "FUT", "IDX", "FUND", "BOND", "MACRO"]);  // EQUITY: the F8 yellow key
/** Function codes (names or aliases) that are also listed tickers. As on the Bloomberg terminal, the word alone runs the
 *  function ("OIL" -> NRGP); with a market or yellow key after it, it is the security ("OIL US", "OIL US EQUITY DES",
 *  "OIL.US"). The search list offers the security next to the function (shell/search.ts). */
export const TICKER_MNEMONICS: ReadonlySet<string> = new Set([
  "OIL", "COAL", "BTU", "LNG", "ICE", "VOLT", "BOIL", "RIG", "STRM", "NRG", "CPF", "FDM",  // energy
  "BOE", "BOC", "RBA",                                                    // central banks
  "OIS", "SW", "SS", "CG", "CRV", "CMX", "FPA", "MSM", "BBT", "PICK", "WS", "HG", "BYFC", "EMKT", "TECH", "NIM", "SND", "ESG",             // rates
]);
/** True when `next` names a market or a yellow key ("US", "BZ", "EQUITY", "CMDTY"…) after a ticker-like function code. */
export const yellowKeyed = (word: string, next?: string): boolean =>
  TICKER_MNEMONICS.has(word) && next !== undefined && (Object.prototype.hasOwnProperty.call(MARKETS, next) || QUALIFIERS.has(next));
/** Commands that act on the shell rather than rendering in a panel. */
export const SHELL = new Set(["LAYOUT", "GROUP", "PIN", "CLEAR", "BACK", "NEW", "CLOSE", "TEMPLATE", "TPL", "MODELO"]);  // TEMPLATE/TPL/MODELO: workspace templates (wstemplates.ts)
/** A shell word, except TPL followed by a market word ("TPL US DES": the security TPL, not the template command). */
const isShell = (tk: string[]) => SHELL.has(tk[0]) && !(tk[0] === "TPL" && tk[1] !== undefined && Object.prototype.hasOwnProperty.call(MARKETS, tk[1]));

export function register(def: FnDef) {
  registry.set(def.name, def);
}

// Full help texts. The boot registry gives the functions not loaded yet only the first sentence of their help (the
// build moves the rest to a lazy chunk, scripts/fn-meta.mjs); loadHelp() puts the full texts in. functions/index.ts
// installs the loader.
type HelpTexts = Record<string, [pt: string, en: string]>;
let helpLoader: (() => Promise<HelpTexts>) | undefined;
let helpDone: Promise<void> | undefined;
let helpFull = false;

export function setHelpLoader(load: () => Promise<HelpTexts>) {
  helpLoader = load;
}

/** True once every registered function carries its full help. */
export const hasFullHelp = () => helpFull;

/** Resolves once every registered function carries its full help (at once after the first time). A failed load can
 *  be retried by the next call; meanwhile the first sentences stay. */
export function loadHelp(): Promise<void> {
  helpDone ??= (helpLoader ? helpLoader() : Promise.resolve({} as HelpTexts)).then((texts) => {
    for (const def of registry.values()) {
      const full = texts[def.name];
      if (full) def.help = full;
    }
    helpFull = true;
  }, (e: unknown) => {
    helpDone = undefined;
    throw e;
  });
  return helpDone;
}

/** Screens that take no security but filter by one when they are given it (they read ctx.security): the security stays with the
 *  panel, shows in its title line and follows its link group. `typed`: also the first word after the name ("FIRS AAPL US"). */
const USES_SECURITY: Readonly<Record<string, { typed?: boolean }>> = { FIRS: { typed: true }, DS: {}, DOCV: {} };
export const usesSecurity = (def: Pick<FnDef, "name" | "needsSecurity">): boolean => !def.needsSecurity && Object.prototype.hasOwnProperty.call(USES_SECURITY, def.name);
export const takesSecurity = (def: Pick<FnDef, "name" | "needsSecurity">): boolean => !!def.needsSecurity || usesSecurity(def);
/** Unmistakably a security: a B3 code, a market word or suffix after it, a Yahoo symbol — not just a word of a search. */
const surelySecurity = (word: string, next?: string) => looksLikeTicker(word) && (/^[A-Z]{4}\d{1,2}[A-Z]?$/.test(word) || /[.=]/.test(word) || withMarket(word, next)[1] > 0 || macroId(word) !== undefined);

/** What a screen that reads its security among its words (FIRS: `typed`) is given: the panel's security also as a word, so the
 *  title line, a drop and the link group reach it. Other screens get the context as it is. */
export function viewCtx(c: Ctx): Ctx {
  const sec = c.security;
  if (!sec || !USES_SECURITY[c.fn]?.typed || c.tails.some((x) => x.toUpperCase() === sec.toUpperCase())) return c;
  return { ...c, tails: [sec, ...c.tails] };
}

/** The context after such a screen changed its own words (View.retail): the security word, when there is one, is its security
 *  again; none clears it. */
export function retailCtx(c: Ctx, tails: string[]): Ctx {
  if (!USES_SECURITY[c.fn]?.typed) return { ...c, tails };
  const i = tails.findIndex((x) => surelySecurity(x.toUpperCase()));
  const { security: _old, ...rest } = c;
  return i < 0 ? { ...rest, tails } : { ...rest, security: tails[i].toUpperCase(), tails: tails.filter((_, k) => k !== i) };
}

export function lookup(token: string): FnDef | undefined {
  const up = token.toUpperCase();
  const direct = registry.get(up);
  if (direct) return direct;
  if (!settings.aliases) return undefined;
  for (const d of registry.values()) if (d.aliases?.includes(up)) return d;
  return undefined;
}

/** The function an alias names, whatever the "aliases" setting says (DES -> DESC): used only for a token that is not a
 *  function, so a typed alias runs instead of failing. */
function aliasLookup(token: string): FnDef | undefined {
  const up = token.toUpperCase();
  for (const d of registry.values()) if (d.aliases?.includes(up)) return d;
  return undefined;
}

/** True when two words differ by one insertion, deletion, substitution or adjacent swap. */
function nearWord(a: string, b: string): boolean {
  if (a === b) return false;
  if (Math.abs(a.length - b.length) > 1) return false;
  if (a.length === b.length) {
    let i = 0;
    while (a[i] === b[i]) i++;
    return a.slice(i + 1) === b.slice(i + 1) || (a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2));
  }
  const [s, l] = a.length < b.length ? [a, b] : [b, a];
  let i = 0;
  while (i < s.length && s[i] === l[i]) i++;
  return s.slice(i) === l.slice(i + 1);
}

/** The one registered function (or alias) a token is a typo of ("DESCC" -> DESC), or undefined. */
function closeMatch(token: string): FnDef | undefined {
  if (token.length < 3) return undefined;
  const hits = new Set<FnDef>();
  for (const d of registry.values()) if ([d.name, ...(d.aliases ?? [])].some((n) => n.length >= 3 && nearWord(token, n))) hits.add(d);
  return hits.size === 1 ? [...hits][0] : undefined;
}

/** Non-equity series the worker serves as securities (macroseries.py): bare alias -> canonical id. Bare aliases stay
 *  as typed in commands (the worker resolves them; BTST/PERF treat a bare "CDI" specially); this map is for the
 *  parser and for labels. A registered function name always wins over an alias (none collide today). */
export const MACRO_IDS: Record<string, string> = {
  CDI: "CDI.IDX", SELIC: "SELIC.IDX", IPCA: "IPCA.IDX", IBOV: "IBOV.IDX", IBOVESPA: "IBOV.IDX",
  BRENT: "BRENT.CMD", OIL: "BRENT.CMD", CO1: "BRENT.CMD", WTI: "WTI.CMD", CL1: "WTI.CMD", GOLD: "GOLD.CMD", OURO: "GOLD.CMD",
  USDBRL: "USDBRL.FX", DOLAR: "USDBRL.FX", PTAX: "USDBRL.FX", EURBRL: "EURBRL.FX", EURO: "EURBRL.FX",
};
const MACRO_SUFFIX = /^[A-Z0-9]{2,10}\.(IDX|CMD|FX)$/;
/** Canonical macro id (CDI -> CDI.IDX, OIL.CMD -> BRENT.CMD) or undefined for anything else. */
export function macroId(s: string): string | undefined {
  if (Object.prototype.hasOwnProperty.call(MACRO_IDS, s)) return MACRO_IDS[s];
  if (!MACRO_SUFFIX.test(s)) return undefined;
  const [base, sfx] = s.split(".");
  const hit = Object.prototype.hasOwnProperty.call(MACRO_IDS, base) ? MACRO_IDS[base] : undefined;
  return hit?.endsWith(`.${sfx}`) ? hit : s;
}

/** Yahoo Finance exchange suffixes: a symbol ending in one ("SAP.DE", "7203.T", "HSBA.L") opens from Yahoo with no
 *  ".YF" typed, as do Yahoo FX/futures ("EURUSD=X", "ES=F"); indices need "YF" ("^N225 YF"). Same list as SUFFIXES in the
 *  worker's sources/yahoo.py (test_market_sources checks they match). ".SA" is B3: "PETR4.SA" opens the native PETR4. */
export const YAHOO_SUFFIXES = new Set([
  "TO", "V", "NE", "CN", "MX", "BA", "SN", "SA",
  "L", "IL", "DE", "F", "BE", "DU", "HM", "HA", "MU", "SG", "PA", "AS", "BR", "LS", "IR", "MI", "MC", "SW", "VI", "ST", "OL",
  "CO", "HE", "IC", "TL", "RG", "VS", "AT", "WA", "PR", "BD", "RO", "IS",
  "T", "HK", "SS", "SZ", "KS", "KQ", "TW", "TWO", "SI", "AX", "NZ", "NS", "BO", "JK", "KL", "BK",
  "TA", "JO", "SR", "QA", "KW", "CA",
]);
const B3_SHAPE = /^[A-Z]{4}\d{1,2}[A-Z]?$/;

/** A Yahoo symbol as a worker id: "^N225" → "IDX_N225.YF", "EURUSD=X" → "EURUSD_X.YF", "SAP.DE" → "SAP.DE.YF". */
export const yahooEsc = (x: string) => `${x.replace(/^\^/, "IDX_").replace(/=/g, "_")}.YF`;

/** What a typed Yahoo-style symbol becomes: "PETR4.SA" → "PETR4" (native B3), "SAP.DE" → "SAP.DE.YF",
 *  "EURUSD=X" → "EURUSD_X.YF"; undefined = not unmistakably Yahoo. Bare "^…" indices are NOT taken: "^BVSP", "^GSPC"
 *  and the B3 sector indices already open through brapi; "^N225 YF" picks Yahoo explicitly. */
export function yahooId(s: string): string | undefined {
  if (/\s/.test(s)) return undefined;
  const dot = s.lastIndexOf(".");
  const base = dot > 0 ? s.slice(0, dot) : "", sfx = dot > 0 ? s.slice(dot + 1) : "";
  if (sfx === "SA" && B3_SHAPE.test(base)) return base;
  if (/^[A-Z0-9.-]+=[XF]$/.test(s)) return yahooEsc(s);
  if (base && YAHOO_SUFFIXES.has(sfx) && /^[A-Z0-9][A-Z0-9&-]*$/.test(base)) return yahooEsc(s);
  return undefined;
}

export const looksLikeTicker = (s: string) =>
  /^[A-Z0-9]{4,6}[0-9]{1,2}[A-Z]?$/.test(s) || /^[A-Z]{1,5}$/.test(s) || /^[A-Z0-9-]+\.(US|CRYPTO|CR|PERP)$/.test(s) || /^[A-Z0-9^=_.-]+\.YF$/.test(s) || /^[A-Z0-9_-]+\.CIX$/.test(s) || /^[A-Z0-9]{2,6}-[A-Z]{3,4}$/.test(s)
  || macroId(s) !== undefined || yahooId(s) !== undefined;

/** Market qualifiers typed after a ticker: "AAPL US" -> AAPL.US, "BTC CRYPTO" -> BTC-USD.CRYPTO,
 *  "BRENT CMDTY" -> BRENT.CMD, "CDI INDEX" -> CDI.IDX, "USDBRL CURNCY" -> USDBRL.FX. */
export const MARKETS: Record<string, string> = { US: "US", CRYPTO: "CRYPTO", CR: "CRYPTO", BZ: "BR", BR: "BR", PERP: "PERP", PERPS: "PERP", YF: "YF",
  INDEX: "IDX", IDX: "IDX", CMDTY: "CMD", COMDTY: "CMD", CMD: "CMD", CURNCY: "FX", FX: "FX" };

/** Fold an optional market token into the security id; returns [id, tokensConsumed]. */
export function withMarket(ticker: string, next?: string): [string, number] {
  const m = next ? MARKETS[next] : undefined;
  if (/\.(US|CRYPTO|CR|IDX|CMD|FX|PERP|YF|CIX)$/.test(ticker)) return [ticker, 0];
  if (m === "YF") return [yahooId(ticker) ?? yahooEsc(ticker), 1];  // "^N225 YF"; "SAP.DE YF" also works (YF optional)
  const yf = macroId(ticker) === undefined ? yahooId(ticker) : undefined;
  if (yf) return [yf, 0];  // "SAP.DE", "7203.T", "EURUSD=X" → Yahoo; "PETR4.SA" → PETR4 (B3)
  if (m === "PERP") return [`${ticker}.PERP`, 1];  // "ANT PERP" → ANT.PERP (Polymarket / Hyperliquid perpetual)
  if (m === "IDX" || m === "CMD" || m === "FX") return [`${ticker}.${m}`, 1];
  if (/^[A-Z0-9]{2,6}-[A-Z]{3,4}$/.test(ticker) && m !== "BR") return [`${ticker}.CRYPTO`, m ? 1 : 0];
  if (m === "US") return [`${ticker}.US`, 1];
  if (m === "CRYPTO") return [`${ticker.includes("-") ? ticker : ticker + "-USD"}.CRYPTO`, 1];
  if (m === "BR") return [ticker, 1];
  return [ticker, 0];
}

export type Parsed =
  | { kind: "setting"; key: string; value: string }
  | { kind: "shell"; name: string; args: string[] }
  | { kind: "fn"; ctx: Ctx; explicitSecurity: boolean }
  | { kind: "error"; message: string; suggest?: string };  // suggest: the command that probably was meant

/** The input names a function or shell word first, or a security followed by a function ("PETR4 ASK …"). A plain
 *  word ("qual", "what") is not taken for a ticker: the first word must be clearly a security — digits (PETR4,
 *  XPML11), a market id or word (AAPL US, BTC-USD), a macro id (CDI, IBOV) or typed in capitals. */
function startsWithCommand(raw: string): boolean {
  const words = raw.trim().split(/\s+/);
  const tk = words.map((w) => w.toUpperCase());
  if (isShell(tk) || lookup(tk[0])) return true;
  if (!looksLikeTicker(tk[0])) return false;
  const [, used] = withMarket(tk[0], tk[1]);
  const strong = /\d/.test(tk[0]) || used > 0 || /[.-]/.test(tk[0]) || macroId(tk[0]) !== undefined
    || (words[0].length >= 2 && words[0] === tk[0]);
  if (!strong) return false;
  let i = 1 + used;
  if (tk[i] && QUALIFIERS.has(tk[i])) i++;
  return !!(tk[i] && lookup(tk[i]));
}

/** Display label in the terminal convention: "PETR4 BZ Equity", "AAPL US Equity", "BTC-USD Crypto", "CDI Index". */
const MACRO_KEY: Record<string, string> = { IDX: "Index", CMD: "Comdty", FX: "Curncy" };
export const secLabel = (sec: string) => {
  const m = /^(.+)\.(IDX|CMD|FX)$/.exec(macroId(sec) ?? "");  // CDI -> "CDI Index", BRENT.CMD -> "BRENT Comdty"
  if (m) return `${m[1]} ${MACRO_KEY[m[2]]}`;
  // Yahoo ids carry ^ and = escaped (IDX_N225.YF = ^N225, EURUSD_X.YF = EURUSD=X): show them as Yahoo writes them.
  // No "YF" in the label: the symbol already names the exchange ("SAP.DE Equity", "^N225 Index", "EURUSD=X Curncy").
  if (sec.endsWith(".CIX")) return `${sec.slice(0, -4)} Index`;  // custom index (CIX)
  if (sec.endsWith(".YF")) {
    const sym = sec.slice(0, -3).replace(/^IDX_/, "^").replace(/_/g, "=");
    return `${sym} ${sym.startsWith("^") ? "Index" : sym.endsWith("=X") ? "Curncy" : sym.endsWith("=F") ? "Comdty" : "Equity"}`;
  }
  return sec.endsWith(".US") ? `${sec.slice(0, -3)} US Equity` : sec.endsWith(".CRYPTO") ? `${sec.slice(0, -7)} Crypto` : sec.endsWith(".PERP") ? `${sec.slice(0, -5)} Perp` : `${sec} BZ Equity`;
};

export function parse(input: string, current?: Ctx): Parsed {
  const raw = input.trim();
  if (!raw) return { kind: "error", message: "" };
  if (raw.startsWith(":")) {
    const [key, ...rest] = raw.slice(1).trim().split(/\s+/);
    return { kind: "setting", key: key.toLowerCase(), value: rest.join(" ") };
  }
  // A question — "SEAR <pergunta>", or several words ending in "?" that do not start with a command (ASK …?, HELP …?,
  // PETR4 NSE …? keep their function) — opens the AI search page with the words as typed.
  const question = /^SEAR\s+(.+)$/is.exec(raw)?.[1] ?? (/\S\s+\S/.test(raw) && raw.endsWith("?") && !startsWithCommand(raw) ? raw : undefined);
  if (question && lookup("SEAR")) return { kind: "fn", ctx: { fn: "SEAR", tails: [question.trim()] }, explicitSecurity: false };
  // A document link keeps its case (SEC and CVM paths are case-sensitive).
  const docLink = /^(?:DOCV|VIEWER)\s+((?:URL:)?https?:\/\/\S+)$/i.exec(raw)?.[1];
  if (docLink && lookup("DOCV")) return { kind: "fn", ctx: { fn: "DOCV", tails: [docLink] }, explicitSecurity: false };
  const tokens = raw.toUpperCase().split(/\s+/);
  if (isShell(tokens)) return { kind: "shell", name: tokens[0], args: tokens.slice(1) };
  // Bloomberg Intelligence REIT codes open the REIT panels (functions/reit-bi.ts)
  // "<TICKER> DDIS HIST": the debt-history screen; a bare STAT with no security open is the statistics directory (SDIR)
  if (tokens.includes("DDIS") && tokens[tokens.length - 1] === "HIST" && lookup("DDISH"))
    return parse(tokens.slice(0, -1).map((w) => (w === "DDIS" ? "DDISH" : w)).join(" "), current);
  if (tokens.length === 1 && tokens[0] === "STAT" && !current?.security && lookup("SDIR")) return parse("SDIR", current);
  // "GPO AUTOR": the auction results screen on the terminal (GPO alone is the OHLC chart)
  if (tokens[0] === "GPO" && tokens[1] === "AUTOR" && lookup("AUCT")) return parse(["AUCT", ...tokens.slice(2)].join(" "), current);
  if (tokens[0] === "BI") {
    const reit = biReitCommand(tokens.slice(1).join(" "));
    if (reit && lookup(reit.split(" ")[0])) return parse(reit, current);
  }

  // An alias typed while aliases are off still runs its function ("DES PETR4" -> "DESC PETR4").
  const first = yellowKeyed(tokens[0], tokens[1]) ? undefined
    : lookup(tokens[0]) ?? (aliasLookup(tokens[0]) && (tokens.length === 1 || looksLikeTicker(tokens[1])) ? aliasLookup(tokens[0]) : undefined);
  if (first) {
    let rest = tokens.slice(1);
    let security: string | undefined;
    if (rest.length && !(first.tails ?? []).includes(rest[0])
        && (first.needsSecurity ? looksLikeTicker(rest[0]) : usesSecurity(first) && USES_SECURITY[first.name].typed && surelySecurity(rest[0], rest[1]))) {
      const [id, used] = withMarket(rest[0], rest[1]);
      security = id;
      rest = rest.slice(1 + used);
      if (rest.length && QUALIFIERS.has(rest[0])) rest = rest.slice(1);
    }
    const explicit = security !== undefined;
    security ??= first.needsSecurity ? current?.security : undefined;
    return { kind: "fn", ctx: { fn: first.name, security, tails: foldVs(rest) }, explicitSecurity: explicit };
  }

  // security-first form
  let [security, used] = withMarket(tokens[0], tokens[1]);
  // "OIL EQUITY": a function code typed with only the yellow key is the US listing (the composite, as on the terminal)
  if (!used && TICKER_MNEMONICS.has(tokens[0]) && QUALIFIERS.has(tokens[1] ?? "")) security = `${tokens[0]}.US`;
  let rest = tokens.slice(1 + used);
  if (rest.length && QUALIFIERS.has(rest[0])) rest = rest.slice(1);
  let fn: FnDef | undefined;
  if (rest.length) {
    // PETR4 DES -> PETR4 DESC (an alias runs even with aliases off); PETR4 GE -> GFLD only after a security (GE is a ticker)
    fn = lookup(rest[0]) ?? aliasLookup(rest[0]) ?? (rest[0] === "GE" ? lookup("GFLD") : undefined);
    if (!fn) {
      const near = closeMatch(rest[0]);
      if (near) {
        const at = tokens.indexOf(rest[0], 1);
        return { kind: "error", suggest: tokens.map((w, i) => (i === at ? near.name : w)).join(" "),
                 message: t(`Função desconhecida: ${rest[0]}. Quis dizer ${near.name}?`, `Unknown function: ${rest[0]}. Did you mean ${near.name}?`) };
      }
      return { kind: "error", message: t(`Função desconhecida: ${rest[0]} — digite HELP`, `Unknown function: ${rest[0]} — type HELP`) };
    }
    rest = rest.slice(1);
  } else {
    // A bare ticker keeps the panel's security function (e.g. CHART), defaulting to DESC.
    const cur = current && registry.get(current.fn);
    fn = cur?.needsSecurity ? cur : registry.get("DESC");
    rest = cur?.needsSecurity ? current!.tails : [];
  }
  if (!fn) return { kind: "error", message: t("DESC não registrado", "DESC is not registered") };
  rest = foldVs(rest);
  // Functions without a security take the token as a plain tail: "IBOV IDX MEMB" stays MEMB IBOV.
  const plain = used && /\.(IDX|CMD|FX)$/.test(security) ? tokens[0] : security;
  if (usesSecurity(fn)) return { kind: "fn", ctx: { fn: fn.name, security, tails: rest }, explicitSecurity: true };
  if (!fn.needsSecurity) return { kind: "fn", ctx: { fn: fn.name, tails: [plain, ...rest] }, explicitSecurity: false };
  return { kind: "fn", ctx: { fn: fn.name, security, tails: rest }, explicitSecurity: true };
}

/** "VS BRENT CMDTY" / "VS AAPL US" -> one id after VS ("VS BRENT.CMD", "VS AAPL.US"). */
function foldVs(tails: string[]): string[] {
  const i = tails.indexOf("VS");
  if (i < 0 || i + 1 >= tails.length) return tails;
  const [id, used] = withMarket(tails[i + 1], tails[i + 2]);
  return used || id !== tails[i + 1] ? [...tails.slice(0, i + 1), id, ...tails.slice(i + 2 + used)] : tails;
}

export function ctxToCommand(c: Ctx): string {
  return [c.security, c.fn, ...c.tails].filter(Boolean).join(" ");
}
