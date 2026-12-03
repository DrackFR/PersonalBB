// Functions related to a security, by asset class, and to a function: one table for the "Related Functions Menu"
// (relatedmenu.ts), the security drop-downs (panels.ts, main.ts) and the right-click menu (secactions.ts). Data and pure
// logic; a code that is not registered in this build is skipped when the lists are read.
import { macroId, registry, secLabel } from "../command";
import { t } from "../format";
import { NEXT_STEPS } from "../nextsteps";
import type { Ctx } from "../types";
import { relatedCodes, type Cat } from "./fncats";
import { isInternal } from "./internalfn";

export type AssetClass = "equity" | "equityUs" | "equityIntl" | "fii" | "index" | "rate" | "curncy" | "comdty" | "crypto" | "perp" | "basket";

/** Macro series that are rates or price indices, not tradable indices (no members, no seasonality of a price). */
const RATES = new Set(["CDI.IDX", "SELIC.IDX", "IPCA.IDX"]);

export function assetClass(sec: string): AssetClass {
  if (sec.endsWith(".CRYPTO") || sec.endsWith(".CR")) return "crypto";
  if (sec.endsWith(".PERP")) return "perp";
  if (sec.endsWith(".CIX")) return "basket";
  if (sec.endsWith(".US")) return "equityUs";
  const macro = macroId(sec);
  if (macro) return RATES.has(macro) ? "rate" : macro.endsWith(".FX") ? "curncy" : macro.endsWith(".CMD") ? "comdty" : "index";
  if (sec.endsWith(".YF")) {
    const key = secLabel(sec).split(" ").pop();
    return key === "Index" ? "index" : key === "Curncy" ? "curncy" : key === "Comdty" ? "comdty" : "equityIntl";
  }
  return /^[A-Z]{4}11$/.test(sec) ? "fii" : "equity";
}

/** The name of the class in the menu's second line ("Main Menu of Functions > Equities"). */
export const CLASS_NAME: Record<AssetClass, [pt: string, en: string]> = {
  equity: ["Ações", "Equities"], equityUs: ["Ações", "Equities"], equityIntl: ["Ações", "Equities"], fii: ["Fundos imobiliários", "Real-Estate Funds"],
  index: ["Índices", "Indices"], rate: ["Índices econômicos", "Economic Indices"], curncy: ["Moedas", "Currencies"], comdty: ["Commodities", "Commodities"],
  crypto: ["Cripto", "Crypto"], perp: ["Perpétuos", "Perpetuals"], basket: ["Cestas", "Baskets"],
};

/** A function, or a heading: its text and the Function Menu category it opens. `star`: also opens in a new panel. */
export type RelItem = { fn: string; star?: boolean } | { head: [pt: string, en: string]; cat: Cat | "all" };
const h = (pt: string, en: string, cat: Cat): RelItem => ({ head: [pt, en], cat });
const f = (...codes: string[]): RelItem[] => codes.map((c) => (c.endsWith("*") ? { fn: c.slice(0, -1), star: true } : { fn: c }));

const COLUMNS: Record<AssetClass, RelItem[][]> = {
  equity: [
    [h("Visão geral da empresa", "Company Overview", "company"), ...f("DESC*", "TEAR", "AIOD", "CN", "BI"),
     h("Análise da empresa", "Company Analysis", "company"), ...f("FIN*", "HDS", "FHLD", "RELS", "SCORE"),
     h("Pesquisa e estimativas", "Research & Estimates", "company"), ...f("MODL*", "DOCS*", "ANR", "EE*", "EEG", "EST", "ERN"),
     h("Análise comparativa", "Comparative Analytics", "company"), ...f("COMP*", "SETOR", "DCF"),
     h("Proventos", "Dividends", "company"), ...f("DIV")],
    [h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "GD*", "SEAS", "HP"),
     h("Vigilância do ativo", "Security Surveillance", "news"), ...f("EVTS", "INS", "MNA", "SALT"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("TRA*", "BETA*", "STAT", "HRH", "GARCH"),
     h("Derivativos", "Derivatives", "quant"), ...f("OPT*", "OPTA", "OSTR", "IVS", "HIVG*", "SI")],
  ],
  equityUs: [
    [h("Visão geral da empresa", "Company Overview", "company"), ...f("DESC*", "TEAR", "AIOD", "CN", "BI"),
     h("Análise da empresa", "Company Analysis", "company"), ...f("FIN*", "HDS", "HDSI", "SCORE", "FH"),
     h("Pesquisa e estimativas", "Research & Estimates", "company"), ...f("MODL*", "DOCS*", "ANR", "EE*", "EEG", "EM", "ERN"),
     h("Análise comparativa", "Comparative Analytics", "company"), ...f("COMP*", "DCF", "XSCR"),
     h("Proventos", "Dividends", "company"), ...f("DIV")],
    [h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "GD*", "SEAS", "HP"),
     h("Vigilância do ativo", "Security Surveillance", "news"), ...f("EVTS", "INS", "MNA", "SALT"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("TRA*", "BETA*", "STAT", "HRH", "GARCH"),
     h("Derivativos", "Derivatives", "market"), ...f("OPTUS*", "OSTR", "ERNM", "SI")],
  ],
  equityIntl: [
    [h("Visão geral da empresa", "Company Overview", "company"), ...f("DESC*", "CN", "BI"),
     h("Análise da empresa", "Company Analysis", "company"), ...f("FIN*", "ANR", "EE", "EEG"),
     h("Análise comparativa", "Comparative Analytics", "company"), ...f("COMP", "GEQS")],
    [h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "GD*", "SEAS", "HP"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("TRA*", "BETA*", "STAT", "HRH", "GARCH", "REGM")],
  ],
  fii: [
    [h("Visão geral do fundo", "Fund Overview", "market"), ...f("FII*", "DESC", "FIIM*", "FIIS"),
     h("Proventos", "Dividends", "company"), ...f("DIV*", "DVDCAL"),
     h("Documentos", "Documents", "company"), ...f("DOCS*", "CN")],
    [h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "GD", "SEAS", "HP"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("TRA*", "BETA", "STAT", "HRH", "GARCH")],
  ],
  index: [
    [h("Visão geral do índice", "Index Overview", "market"), ...f("DESC*", "MEMB*", "BRDTH", "WEI", "GICS"),
     h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("HP", "CHART*", "GD", "SEAS")],
    [h("Análise de negociação", "Trade Analytics", "quant"), ...f("STAT*", "HRH", "GARCH*", "VCON", "REGM", "TRA"),
     h("Mercado", "Market", "market"), ...f("MOST", "IMAP", "MMAP", "VXC")],
  ],
  rate: [
    [h("Visão geral da série", "Series Overview", "macro"), ...f("DESC*", "HP", "CHART*", "SEAS"),
     h("Juros e inflação", "Rates & Inflation", "macro"), ...f("FOCUS*", "INFL", "CURVE", "WIRP")],
    [h("Macro", "Macro", "macro"), ...f("MACRO", "ECON", "BECO", "ECFC", "CAL", "WMA", "ECST", "ECTR", "FEDS", "CENB"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("STAT", "HRH")],
  ],
  curncy: [
    [h("Visão geral da moeda", "Currency Overview", "macro"), ...f("DESC*", "FXIP*", "ALLQ*", "CROSS", "WCR", "FXCA"),
     h("Previsões e prazo", "Forecasts & Forwards", "macro"), ...f("FXFC*", "FXFM", "FRD*", "OVML"),
     h("Crédito soberano", "Sovereign Credit", "macro"), ...f("CRPR")],
    [h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "HP", "SEAS", "GD"),
     h("Posição e volumes", "Positioning & Volumes", "market"), ...f("CFTC", "COTR", "SDRV"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("STAT", "HRH", "GARCH", "VCON")],
  ],
  comdty: [
    [h("Visão geral da commodity", "Commodity Overview", "market"), ...f("DESC*", "COMM*", "GLCO"),
     h("Futuros e curva", "Futures & Curve", "market"), ...f("CT*", "CCRV*", "CFVL*", "FUT"),
     h("Fundamentos", "Fundamentals", "market"), ...f("LINE", "DSET", "BNEF")],
    [h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "HP", "SEAS*", "GD"),
     h("Posição", "Positioning", "market"), ...f("CFTC", "COTR"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("STAT", "HRH", "GARCH", "VCON")],
  ],
  crypto: [
    [h("Visão geral", "Overview", "market"), ...f("DESC*", "CRYPTO", "DEFI"),
     h("Livro e derivativos", "Book & Derivatives", "market"), ...f("DOM*", "TAS", "PERP*")],
    [h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "HP", "SEAS", "GD"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("STAT", "HRH", "GARCH", "VCON", "REGM", "TRA")],
  ],
  perp: [
    [h("Visão geral", "Overview", "market"), ...f("DESC*", "PERP*", "CRYPTO"),
     h("Livro e negócios", "Book & Trades", "market"), ...f("DOM*", "TAS*")],
    [h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "HP"),
     h("Análise de negociação", "Trade Analytics", "quant"), ...f("STAT", "HRH", "GARCH")],
  ],
  basket: [
    [h("Visão geral da cesta", "Basket Overview", "market"), ...f("CIX*", "DESC"),
     h("Gráficos e relatórios", "Charting & Reporting", "charts"), ...f("CHART*", "HP", "SEAS")],
    [h("Análise de negociação", "Trade Analytics", "quant"), ...f("STAT", "HRH", "BETA", "GARCH", "TRA")],
  ],
};

/** Drop-downs and right-click: the main functions of the class, in order. */
const SHORT: Record<AssetClass, string[]> = {
  equity: ["DESC", "FIN", "FIN Q", "CHART", "CHART ADJ", "GD", "CN", "DIV", "DOCS", "EE", "ANR", "COMP"],
  equityUs: ["DESC", "FIN", "FIN Q", "CHART", "CHART ADJ", "GD", "CN", "DIV", "DOCS", "EE", "ANR", "COMP"],
  equityIntl: ["DESC", "CHART", "GD", "HP", "CN", "FIN", "ANR", "TRA"],
  fii: ["DESC", "FII", "FIIM", "DIV", "CHART", "HP", "DOCS", "CN"],
  index: ["DESC", "HP", "CHART", "SEAS", "MEMB", "STAT", "HRH", "GARCH", "REGM"],
  rate: ["DESC", "HP", "CHART", "FOCUS", "INFL"],
  curncy: ["DESC", "HP", "CHART", "SEAS", "FXIP", "FRD", "ALLQ", "FXFC", "FXFM", "OVML", "CFTC", "CROSS"],
  comdty: ["DESC", "HP", "CHART", "SEAS", "CT", "CCRV", "CFVL", "COMM", "CFTC", "GLCO"],
  crypto: ["DESC", "HP", "CHART", "SEAS", "DOM", "TAS", "PERP", "DEFI", "CRYPTO"],
  perp: ["DESC", "HP", "CHART", "DOM", "TAS", "PERP"],
  basket: ["CIX", "DESC", "CHART", "HP", "STAT"],
};

// ------------------------------------------------------------------------------------------------------------ commands
/** "USDBRL.FX" / "EURUSD_X.YF" -> "USDBRL" / "EURUSD". */
export function pairOf(sec: string): string | null {
  const s = macroId(sec) ?? sec;
  return /^([A-Z]{6})(?:_X\.YF|\.FX)$/.exec(s)?.[1] ?? null;
}
/** The product word of a commodity: "CL_F.YF" -> "CL", "BRENT.CMD" -> "BRENT", "CLF27.NYM.YF" -> "CL". */
export function rootOf(sec: string): string {
  return (macroId(sec) ?? sec).replace(/\.(YF|CMD)$/, "").replace(/_F$/, "").replace(/\.(NYM|CMX|CBT|NYB|CME)$/, "")
    .replace(/^([A-Z0-9]{1,3})[FGHJKMNQUVXZ]\d{2}$/, "$1");
}
const ticker = (sec: string) => (sec.endsWith(".US") ? sec.slice(0, -3) : sec);
/** CFVL's own product words for the roots the screen knows. */
const CFVL_ROOTS: Record<string, string> = { CL: "WTI", WTI: "WTI", BZ: "BRENT", BRENT: "BRENT", NG: "NG", HG: "COPPER", COPPER: "COPPER", ZS: "SOY", SOY: "SOY", BGI: "BGI", CCM: "CCM" };
/** Functions that take no security of the panel but read one after their name: what to type. "" = the bare mnemonic. */
const ARG: Readonly<Record<string, (sec: string) => string>> = {
  FRD: (s) => pairOf(s) ?? "", ALLQ: (s) => pairOf(s) ?? "", FXFC: (s) => pairOf(s) ?? "", FXFM: (s) => pairOf(s) ?? "", OVML: (s) => pairOf(s) ?? "",
  CRPR: (s) => { const p = pairOf(s); return p ? (p.slice(0, 3) === "USD" ? p.slice(3) : p.slice(0, 3)) : ""; },
  CT: (s) => (assetClass(s) === "comdty" ? rootOf(s) : ""), CCRV: (s) => (assetClass(s) === "comdty" ? rootOf(s) : ""),
  CFVL: (s) => (assetClass(s) === "comdty" ? CFVL_ROOTS[rootOf(s)] ?? "" : ""),
  MEMB: (s) => (macroId(s) === "IBOV.IDX" ? "IBOV" : ""),
  OPTUS: (s) => (s.endsWith(".US") ? ticker(s) : ""),
  FIIM: (s) => (assetClass(s) === "fii" ? s : ""),
  MNA: (s) => (/^equity/.test(assetClass(s)) ? ticker(s) : ""), BI: (s) => (/^equity/.test(assetClass(s)) ? s : ""),
  SETOR: (s) => (assetClass(s) === "equity" ? s : ""), SALT: (s) => s, EVTS: (s) => (assetClass(s) === "equity" ? s : ""),
  ERN: (s) => (/^equity(Us)?$/.test(assetClass(s)) ? s : ""),
};

/** The command line of `fn` ("FIN", "FIN Q") for a security. */
export function commandFor(fn: string, sec: string | null | undefined): string {
  const [code, ...tails] = fn.split(" ");
  const def = registry.get(code);
  if (!sec) return fn;
  if (def?.needsSecurity) return [sec, code, ...tails].join(" ");
  const arg = ARG[code]?.(sec) ?? "";
  return [code, ...(arg ? [arg] : []), ...tails].join(" ");
}

const LABELS: Record<string, [pt: string, en: string]> = {
  "FIN Q": ["Demonstrações (trimestral)", "Financials (quarterly)"], "CHART ADJ": ["Gráfico ajustado", "Adjusted chart"],
};
/** The name of a function in these menus: its title, with the regulator's name for a security's filings. */
export function relTitle(fn: string, sec?: string | null): string {
  if (LABELS[fn]) return t(...LABELS[fn]);
  if (fn === "DOCS" && sec) return sec.endsWith(".US") ? t("Documentos SEC", "SEC filings") : assetClass(sec) === "equityIntl" ? t("Documentos", "Filings") : t("Documentos CVM", "CVM filings");
  const def = registry.get(fn.split(" ")[0]);
  return def ? t(...def.title) : fn;
}

const known = (fn: string) => { const d = registry.get(fn.split(" ")[0]); return !!d && !isInternal(d); };

/** The menu's two columns for a security: unregistered functions dropped, then headings without any. */
export function columnsFor(sec: string): RelItem[][] {
  return COLUMNS[assetClass(sec)].map((col) => clean(col));
}
function clean(col: RelItem[]): RelItem[] {
  const kept = col.filter((x) => "head" in x || known(x.fn));
  return kept.filter((x, i) => !("head" in x) || (!!kept[i + 1] && !("head" in kept[i + 1])));
}

export interface RelFn { fn: string; cmd: string; title: string }
/** The main functions of a security, as a plain list (drop-downs, right-click). */
export const relatedFor = (sec: string): RelFn[] =>
  SHORT[assetClass(sec)].filter(known).map((fn) => ({ fn, cmd: commandFor(fn, sec), title: relTitle(fn, sec) }));

/** Functions related to a function that takes no security: its next steps, then its category. */
export function relatedToFn(fn: string, max = 20): string[] {
  const out: string[] = [];
  const add = (code: string) => {
    const d = registry.get(code);
    if (d && d.name !== fn && !isInternal(d) && !out.includes(d.name)) out.push(d.name);
  };
  (NEXT_STEPS[fn] ?? []).forEach(add);
  relatedCodes(fn).forEach(add);
  return out.slice(0, max);
}

/** The command of a suggested function from a screen: with the screen's security, else with the currency pair or the
 *  commodity the screen was opened on ("FRD EURUSD" -> "ALLQ EURUSD", "CCRV WTI" -> "CT WTI"). */
export function carry(ctx: Ctx, fn: string): string {
  if (ctx.security) return commandFor(fn, ctx.security);
  const pair = ctx.tails.find((x) => /^[A-Z]{6}$/.test(x) && PAIR_FNS.has(ctx.fn));
  if (pair && PAIR_FNS.has(fn)) return `${fn} ${pair}`;
  const root = ROOT_FNS.has(ctx.fn) ? ctx.tails.find((x) => /^[A-Z][A-Z0-9]{0,7}$/.test(x) && !ROOT_WORDS.has(x)) : undefined;
  return root && ROOT_FNS.has(fn) ? `${fn} ${root}` : fn;
}
const PAIR_FNS = new Set(["FRD", "ALLQ", "FXFC", "FXFM", "OVML"]);
const ROOT_FNS = new Set(["CT", "CCRV"]);
const ROOT_WORDS = new Set(["USD", "EUR", "BRL", "TABLE", "CHART"]);
