// Workspace templates by task (desk redesign, 2026-11-17) + Bloomberg Desk Presets (2026-11-24):
// Core task templates (TEMPLATES: "Earnings day", "Macro morning", "Portfolio review", "Single-name deep dive") plus
// authentic Bloomberg desk presets (BLOOMBERG_PRESETS: "Launchpad Desk", "FX & Rates Desk", "Commodities Desk",
// "Research & Docs"). One click (or `TPL <name> [ticker]`) builds a NEW workspace — the current one is never touched —
// whose panels share one link group, so the ticker typed in any of them reaches the others.
//
// This file is pure data and logic (no DOM): the declarative templates, the ticker resolution (the command line's own
// rules), the expansion of a template into a ViewDef (panels + snapped tile tree, which panels.ts turns into exact
// tiles or free windows at the same places) and the `TPL` argument parser. The menu / prompt is shell/tplmenu.ts;
// main.ts stores the workspace. Unit tests: tests/wstemplates.test.ts.
//
// Template panels name functions by their registered code (functions/*.ts register({ name })), never by alias: CHART
// (GP), DESC (DES), FIN (FA)… A panel whose function is not registered is dropped when the template is applied and its
// tile goes to the neighbour (the caller reports the dropped codes); tests/wstemplates.test.ts also checks every code
// against the sources, so a renamed function fails the tests instead of silently thinning a template.
import { looksLikeTicker, QUALIFIERS, registry, secLabel, SHELL, withMarket } from "./command";
import { t } from "./format";
import type { ViewDef } from "./panels";
import { ids, leaf, mapIds, remove, split, type Tile } from "./tiling";

type Panel = ViewDef["panels"][number];
export type TplGroup = Panel["group"];

/** One panel of a template. `sec`: the function takes the typed security (it also follows the link group). */
export interface TplPanel {
  fn: string;
  /** Command tails, as typed after the function ("CURVE BR": args ["BR"]). "{BENCH}" becomes the typed security's
   *  market index (benchOf). */
  args?: string[];
  sec?: boolean;
  /** Initial security for a panel in a desk that needs no ticker prompt. */
  defaultSecurity?: string;
  /** Overrides the template's link group (null = not linked). */
  group?: TplGroup;
}

/** Tiling hint: a panel (index into `panels`) or a split. `row` puts a left of b, `col` puts a above b; r = the share
 *  of the first child (0–1). Same meaning as tiling.ts split(). */
export type Lay = number | { dir: "row" | "col"; r: number; a: Lay; b: Lay };
export const row = (r: number, a: Lay, b: Lay): Lay => ({ dir: "row", r, a, b });
export const col = (r: number, a: Lay, b: Lay): Lay => ({ dir: "col", r, a, b });

export interface Template {
  key: string;
  /** Other words `TPL` accepts (any case, accents ignored). */
  aliases: string[];
  label: [pt: string, en: string];
  blurb: [pt: string, en: string];
  /** Needs a security typed by the user (single-name templates); macro and portfolio do not. */
  needsSecurity: boolean;
  /** Link group of every panel (a panel can override it). */
  group: TplGroup;
  panels: TplPanel[];
  layout: Lay;
}

export const TEMPLATES: Template[] = [
  {
    key: "earnings", aliases: ["earn", "ern", "ee", "resultados", "resultado"],
    label: ["Dia de resultados", "Earnings day"],
    blurb: ["Resultados e estimativas, movimento implícito, revisões do consenso, gráfico, notícias e analistas do ativo",
            "Results and estimates, implied move, consensus revisions, chart, news and analysts for one security"],
    needsSecurity: true, group: "A",
    panels: [
      { fn: "EE", sec: true },     // 0  Earnings & Estimates: last / next report, consensus vs actual
      { fn: "CHART", sec: true },  // 1  price
      { fn: "EEG", sec: true },    // 2  how the consensus moved against the price
      { fn: "ERNM", sec: true },   // 3  implied move vs the realised ones
      { fn: "CN", sec: true },     // 4  company news and filings (the release lands here)
      { fn: "ANR", sec: true },    // 5  analyst recommendations and revisions
    ],
    //  EE (38 %) | CHART | EEG
    //            | ERNM | CN | ANR
    layout: row(0.38, 0, col(0.5, row(0.5, 1, 2), row(1 / 3, 3, row(0.5, 4, 5)))),
  },
  {
    key: "macro", aliases: ["morning", "manha", "macro-morning", "macromorning"],
    label: ["Manhã macro", "Macro morning"],
    blurb: ["Movimentos globais, agenda econômica, notícias, Focus, curva de juros e trajetória implícita dos juros",
            "Global movers, economic calendar, news, Focus survey, yield curve and the implied policy-rate path"],
    needsSecurity: false, group: "A",
    panels: [
      { fn: "GMM" },                  // 0
      { fn: "NEWS" },                 // 1
      { fn: "CAL" },                  // 2
      { fn: "FOCUS" },                // 3
      { fn: "CURVE", args: ["BR"] },  // 4
      { fn: "WIRP", args: ["BR"] },   // 5
    ],
    //  GMM  | CAL | FOCUS
    //  NEWS |     | CURVE
    //       |     | WIRP
    layout: row(0.36, col(0.55, 0, 1), row(0.4, 2, col(1 / 3, 3, col(0.5, 4, 5)))),
  },
  {
    key: "portfolio", aliases: ["port", "carteira", "review"],
    label: ["Revisão da carteira", "Portfolio review"],
    blurb: ["Posições, desempenho, atribuição, risco, exposições e alertas das suas listas",
            "Positions, performance, attribution, risk, exposures and alerts from your lists"],
    needsSecurity: false, group: "A",
    panels: [
      { fn: "PORT" },   // 0
      { fn: "PERF" },   // 1
      { fn: "ATTR" },   // 2
      { fn: "RISK" },   // 3
      { fn: "EXPO" },   // 4
      { fn: "ALRT" },   // 5  (its tickers drive the link group)
    ],
    //  PORT (38 %) | PERF | ATTR
    //              | RISK | EXPO | ALRT
    layout: row(0.38, 0, col(0.5, row(0.5, 1, 2), row(1 / 3, 3, row(0.5, 4, 5)))),
  },
  {
    key: "deep", aliases: ["dive", "single", "name", "singlename", "deepdive", "ativo"],
    label: ["Análise a fundo do ativo", "Single-name deep dive"],
    blurb: ["Gráfico, descrição, demonstrações, comparáveis, notícias e acionistas do mesmo ativo",
            "Chart, description, financials, comparables, news and shareholders of one security"],
    needsSecurity: true, group: "A",
    panels: [
      { fn: "CHART", sec: true },  // 0
      { fn: "DESC", sec: true },   // 1
      { fn: "FIN", sec: true },    // 2
      { fn: "COMP", sec: true },   // 3
      { fn: "CN", sec: true },     // 4
      { fn: "HDS", sec: true },    // 5
    ],
    //  CHART (40 %) | FIN  | CN
    //  DESC         | COMP | HDS
    layout: row(0.4, col(0.6, 0, 1), row(0.5, col(0.5, 2, 3), col(0.5, 4, 5))),
  },
];

/** Authentic Bloomberg desk presets (usable via `TPL <name>` — all registered function codes). */
export const BLOOMBERG_PRESETS: Template[] = [
  {
    key: "launchpad", aliases: ["lpdesk", "blpdesk", "mesa"],
    label: ["Mesa Launchpad", "Launchpad Desk"],
    blurb: ["Monitor WLIB, First Word, Top News, chat IB, gráfico e descrição do ativo sincronizados",
            "WLIB monitor, First Word wire, Top News, IB chat, price chart and description linked together"],
    needsSecurity: true, group: "A",
    panels: [
      { fn: "WLIB" },              // 0  Bloomberg Worksheet Library / Monitor
      { fn: "CHART", sec: true },  // 1  Price chart
      { fn: "DESC", sec: true },   // 2  Security description
      { fn: "FIRS" },              // 3  First Word wire
      { fn: "TOP" },               // 4  Top News 2-column feed
      { fn: "IB" },                // 5  Instant Bloomberg chat
    ],
    //  WLIB (34%) | CHART | FIRS
    //  DESC       | TOP   | IB
    layout: row(0.34, col(0.55, 0, 2), row(0.55, col(0.5, 1, 4), col(0.5, 3, 5))),
  },
  {
    key: "fxrates", aliases: ["fx", "rates", "cambio", "juros"],
    label: ["Mesa Câmbio e Juros", "FX & Rates Desk"],
    blurb: ["Portal de câmbio, previsões, câmbio a termo, cotações, modelo cambial e volumes SDR",
            "FX portal, forecasts, forwards, quotes, FX rate model and SDR volumes"],
    needsSecurity: false, group: "A",
    panels: [
      { fn: "FXIP" },
      { fn: "FXFC" },
      { fn: "FRD" },
      { fn: "ALLQ" },
      { fn: "FXFM" },
      { fn: "SDRV" },
    ],
    layout: row(0.38, col(0.52, 0, 1), row(0.5, col(0.5, 2, 3), col(0.5, 4, 5))),
  },
  {
    key: "commodities", aliases: ["cmd", "comm", "commod"],
    label: ["Mesa Commodities", "Commodities Desk"],
    blurb: ["Curvas, sazonalidade, valores justos, fluxos globais, catálogo de commodities e pesquisa BI",
            "Commodity curves, seasonality, fair values, global flows, product catalog and BI research"],
    needsSecurity: false, group: "A",
    panels: [
      { fn: "CCRV", args: ["WTI"] },
      { fn: "SEAS", defaultSecurity: "WTI.CMD" },
      { fn: "CFVL" },
      { fn: "LINE" },
      { fn: "COMM" },
      { fn: "BI" },
    ],
    layout: row(0.42, col(0.55, 0, 1), row(0.5, col(0.5, 2, 3), col(0.5, 4, 5))),
  },
  {
    key: "research", aliases: ["docsearch", "pesquisa", "docsdesk"],
    label: ["Pesquisa e Documentos", "Research & Docs"],
    blurb: ["Busca de documentos DS, Visualizador DOCV, Bloomberg Intelligence, Top News, First Word e busca NSE",
            "Document Search (DS), Document Viewer (DOCV), Bloomberg Intelligence, Top News, First Word and NSE"],
    needsSecurity: false, group: "A",
    panels: [
      { fn: "DS" },    // 0  Bloomberg Document Search
      { fn: "DOCV" },  // 1  Bloomberg Document Viewer
      { fn: "BI" },    // 2  Bloomberg Intelligence
      { fn: "TOP" },   // 3  Top News
      { fn: "FIRS" },  // 4  First Word wire
      { fn: "NSE" },   // 5  Local corpus full-text search
    ],
    layout: row(0.36, col(0.58, 0, 5), row(0.56, col(0.55, 1, 2), col(0.5, 3, 4))),
  },
  {
    key: "equitylp", aliases: ["equity", "gddesk", "acoes", "telas"],
    label: ["Mesa de Ações (Launchpad)", "Equity Launchpad"],
    blurb: ["Monitor W, gráfico intradiário de 3 dias contra o índice (eixo próprio), 1 mês intradiário em candles com máxima e mínima, histograma da variação diária e o painel gráfico GD",
            "W monitor, 3-day intraday chart against the index (own axis), 1-month intraday candles with high and low, daily change histogram and the GD graphic dashboard"],
    needsSecurity: true, group: "A",
    panels: [
      { fn: "W" },                                                          // 0  Monitor (Analytics → Top/Bottom for movers)
      { fn: "CHART", sec: true, args: ["3D", "VS", "{BENCH}", "LAX"] },     // 1  Intraday vs the index
      { fn: "CHART", sec: true, args: ["1M", "30MIN", "CANDLE", "HILO"] },  // 2  Intraday 1M, Hi/Lo marked
      { fn: "CHART", sec: true, args: ["3M", "FIELD:CHG_PCT_1D", "HIST"] }, // 3  Histogram of the 1D change
      { fn: "GD", sec: true, args: ["TILES:px2d,iv,chg,peers,lend,eps,avat,ats,research"] }, // 4  Graphic dashboard
    ],
    //  W (30%) | CHART 3D vs index    | GD
    //          | CHART 1M candles     |
    //          | CHART 1D change hist |
    layout: row(0.3, 0, row(0.7, col(0.4, 1, col(0.6, 2, 3)), 4)),
  },
];

/** The market index a security is compared with in a template ("{BENCH}"): the Ibovespa for a B3 ticker, the S&P 500
 *  otherwise. */
export function benchOf(security: string | undefined): string {
  const s = (security ?? "").toUpperCase();
  return /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(s) || s.endsWith(".SA") ? "IBOV.IDX" : "IDX_GSPC.YF";
}

export const ALL_TEMPLATES: Template[] = [...TEMPLATES, ...BLOOMBERG_PRESETS];

/** The function codes a template uses, in panel order. */
export const templateFns = (tpl: Template) => tpl.panels.map((p) => p.fn);

// ---------------------------------------------------------------- layout

/** The panel indices a layout uses, left-to-right. */
export function layIndices(l: Lay): number[] {
  return typeof l === "number" ? [l] : [...layIndices(l.a), ...layIndices(l.b)];
}

/** Problems of a template (empty = sound): every panel appears once in the layout, shares are inside (0, 1). */
export function checkTemplate(tpl: Template): string[] {
  const out: string[] = [];
  const used = layIndices(tpl.layout);
  tpl.panels.forEach((_, i) => {
    const n = used.filter((x) => x === i).length;
    if (n !== 1) out.push(`${tpl.key}: panel ${i} (${tpl.panels[i]!.fn}) appears ${n} times in the layout`);
  });
  for (const x of used) if (!tpl.panels[x]) out.push(`${tpl.key}: layout names panel ${x}, which does not exist`);
  const shares = (l: Lay): void => {
    if (typeof l === "number") return;
    if (!(l.r > 0 && l.r < 1)) out.push(`${tpl.key}: split share ${l.r} is not between 0 and 1`);
    shares(l.a);
    shares(l.b);
  };
  shares(tpl.layout);
  return out;
}

/** The snapped tile tree of a layout; panel index i becomes tile id i + 1. */
function toTile(l: Lay): Tile {
  return typeof l === "number" ? leaf(l + 1) : split(l.dir, toTile(l.a), toTile(l.b), l.r);
}

// ---------------------------------------------------------------- security

export type Resolved = { ok: true; security: string; label: string } | { ok: false; message: string };

/** What the user typed as a security → the id panels use, by the command line's own rules (command.ts: looksLikeTicker,
 *  withMarket, qualifiers): "petr4" → PETR4, "aapl us" → AAPL.US, "btc crypto" → BTC-USD.CRYPTO, "SAP.DE" → SAP.DE.YF,
 *  "cdi" → CDI. A bare function code ("CHART") is refused ("COMP US" is the security COMP). */
export function resolveSecurity(raw: string): Resolved {
  const text = raw.trim();
  if (!text) return { ok: false, message: t("Digite o ativo (ex.: PETR4, AAPL US).", "Type the security (e.g. PETR4, AAPL US).") };
  const tk = text.toUpperCase().split(/\s+/);
  const bad = (): Resolved => ({ ok: false, message: t(`Ativo não reconhecido: ${text}`, `Security not recognised: ${text}`) });
  if (!looksLikeTicker(tk[0]!)) return bad();
  const [id, used] = withMarket(tk[0]!, tk[1]);
  let rest = tk.slice(1 + used);
  if (rest.length && QUALIFIERS.has(rest[0]!)) rest = rest.slice(1);
  if (rest.length) return bad();
  if (used === 0 && id === tk[0] && (registry.has(id) || SHELL.has(id))) {
    return { ok: false, message: t(`${id} é uma função — para o ativo, acrescente o mercado (${id} US).`, `${id} is a function — for the security add the market (${id} US).`) };
  }
  return { ok: true, security: id, label: secLabel(id) };
}

// ---------------------------------------------------------------- expansion

export interface Expansion {
  /** The workspace's name: "<template> · <security>", made unique against `taken`. */
  name: string;
  view: ViewDef;
  /** Codes of panels dropped because the function is not registered. */
  dropped: string[];
}

export interface ExpandOpts {
  /** The resolved security (required when the template needs one). */
  security?: string;
  /** Whether a function code exists (default: registered in the command registry). */
  exists?: (fn: string) => boolean;
  /** Workspace names already taken. */
  taken?: ReadonlySet<string>;
}

/** `base`, else "base 2", "base 3"… not in `taken`. */
export function uniqueName(base: string, taken: ReadonlySet<string> = new Set()): string {
  let name = base;
  for (let k = 2; taken.has(name); k++) name = `${base} ${k}`;
  return name;
}

/** A template as a new workspace: panels numbered 1…n in template order (each with the link group, the function and,
 *  for `sec` panels, the security), and the tile tree with dropped panels removed (their neighbour fills the space). */
export function expand(tpl: Template, opts: ExpandOpts = {}): Expansion {
  const exists = opts.exists ?? ((fn: string) => registry.has(fn));
  if (tpl.needsSecurity && !opts.security) throw new Error(`template ${tpl.key} needs a security`);
  const keep = tpl.panels.map((p) => exists(p.fn));
  const dropped = tpl.panels.filter((_, i) => !keep[i]).map((p) => p.fn);
  let tree: Tile | null = toTile(tpl.layout);
  const number = new Map<number, number>();
  let n = 0;
  for (let i = 0; i < tpl.panels.length; i++) {
    if (keep[i]) number.set(i + 1, ++n);
    else if (tree) tree = remove(tree, i + 1);
  }
  if (tree) tree = mapIds(tree, number);
  const panels: Panel[] = tpl.panels.filter((_, i) => keep[i]).map((p, i) => ({
    id: i + 1, group: p.group === undefined ? tpl.group : p.group, pinned: false,
    ctx: { fn: p.fn, security: p.sec ? opts.security : p.defaultSecurity, tails: (p.args ?? []).map((a) => (a === "{BENCH}" ? benchOf(opts.security) : a)) }, back: [],
  }));
  const base = (tpl.needsSecurity ? `${t(...tpl.label)} · ${opts.security}` : t(...tpl.label)).slice(0, 40);
  // the tree must name exactly the panels (panels.ts prunes strays, but a template that disagrees is a bug)
  if (tree && ids(tree).length !== panels.length) throw new Error(`template ${tpl.key}: layout and panels disagree`);
  return { name: uniqueName(base, opts.taken), view: { layout: "auto", panels, tree }, dropped };
}

// ---------------------------------------------------------------- the TPL command

const fold = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

/** The template a word names: key or alias (any case, accents ignored), else the one template whose key or alias it
 *  starts ("earn" → earnings, "ports" → none: two letters or more, unique). Searches core TEMPLATES and BLOOMBERG_PRESETS. */
export function findTemplate(word: string): Template | undefined {
  const w = fold(word.trim());
  if (!w) return undefined;
  const names = (tpl: Template) => [tpl.key, ...tpl.aliases, fold(tpl.label[0]), fold(tpl.label[1])].map(fold);
  const exact = ALL_TEMPLATES.find((tpl) => names(tpl).includes(w));
  if (exact) return exact;
  if (w.length < 2) return undefined;
  const near = ALL_TEMPLATES.filter((tpl) => names(tpl).some((n) => n.startsWith(w)));
  return near.length === 1 ? near[0] : undefined;
}

export type TplCommand =
  | { kind: "menu" }                                       // `TPL`: show the picker
  | { kind: "apply"; tpl: Template; security: string }     // `TPL EARNINGS PETR4`, `TPL MACRO`
  | { kind: "ask"; tpl: Template; message?: string }       // a template that needs a security, none (or a bad one) typed: prompt
  | { kind: "unknown"; word: string };

/** The words after `TEMPLATE` / `TPL` / `MODELO` (any case): `<name> [security …]`. */
export function parseTpl(args: string[]): TplCommand {
  const words = args.map((a) => a.trim()).filter(Boolean);
  if (!words.length) return { kind: "menu" };
  const tpl = findTemplate(words[0]!);
  if (!tpl) return { kind: "unknown", word: words[0]! };
  if (!tpl.needsSecurity) return { kind: "apply", tpl, security: "" };
  const typed = words.slice(1).join(" ");
  if (!typed) return { kind: "ask", tpl };
  const r = resolveSecurity(typed);
  return r.ok ? { kind: "apply", tpl, security: r.security } : { kind: "ask", tpl, message: r.message };
}

/** "Dia de resultados (EARNINGS), Manhã macro (MACRO)…" for the unknown-name message. */
export const templateNames = () => ALL_TEMPLATES.map((tpl) => `${t(...tpl.label)} (${tpl.key.toUpperCase()})`).join(", ");
