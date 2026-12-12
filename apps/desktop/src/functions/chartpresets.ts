// Chart apps of CHART: pre-packaged chart templates (a tail recipe each), the user's own saved templates, the keyboard
// shortcuts of the chart panel, and the four terminal shortcut commands GPC (candles), GPO (OHLC bars), HS (historical
// spread) and GPTR (total return). The recipes and the tail builders are pure (tested in Node); the dialogs build DOM only
// when opened. The register() blocks are static literals (scripts/fn-meta.mjs reads them without running this module).
import { register } from "../command";
import { t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { REGISTRY_STUDY_DEFS } from "./studyregistry";

// ------------------------------------------------------------------ templates
export interface ChartTemplate {
  id: string;
  category: "Valuation" | "Technical" | "Relative" | "Volatility" | "Macro" | "Workflows";
  name: [string, string];
  description: [string, string];
  /** CHART tails; "." is the chart's own security (the security the template is applied to). */
  tails: string[];
  /** A template that is another function rather than a chart: the command word to run on the security ("BT", "MAPS"). */
  commandFn?: string;
}

export const CHART_APP_TEMPLATES: ChartTemplate[] = [
  { id: "pe-relative", category: "Valuation", name: ["P/L relativo (3 painéis + distribuição)", "P/E Estimate Relative (3-Pane + Distribution)"],
    description: ["P/L do ativo, razão do P/L contra o SPY e a média do período com o perfil de distribuição em cada painel.", "The security's P/E, its P/E ratio to SPY, and the range average with the distribution profile on each pane."],
    tails: ["5Y", "LINE", "FIELD:PE_RATIO", "EXPR:REL1;DIV;.|PE_RATIO;SPY.US|PE_RATIO", "DEV:MAIN", "DEV:EXPR:REL1", "DIST"] },
  { id: "gpc-candles", category: "Technical", name: ["Candles + MM(50) + volume + eventos (GPC)", "Candles + SMA(50) + Volume + Events (GPC)"],
    description: ["O gráfico de candles padrão do terminal: média de 50, volume e eventos corporativos.", "The terminal's standard candle chart: 50-day average, volume and key events."],
    tails: ["1Y", "CANDLE", "MOVAVGS", "MAS:50S", "SHOWVOL", "EVENTS"] },
  { id: "hs-spread", category: "Relative", name: ["Spread histórico e distribuição (HS)", "Historical Spread & Distribution (HS)"],
    description: ["Preço contra um par no mesmo eixo, a razão, o spread e a distribuição do spread. Troque o ticker depois de VS.", "Price against a peer on the same axis, the ratio, the spread and its distribution. Change the ticker after VS."],
    tails: ["1Y", "LINE", "VS", "SPY.US", "PX", "SHOWRATIO", "SPREAD", "DEV:RATIO", "DIST"] },
  { id: "tech-pack", category: "Technical", name: ["Pacote técnico: Bollinger + IFR + MACD", "Bollinger + RSI + MACD Technical Pack"],
    description: ["Bandas de Bollinger sobre os candles, IFR e MACD em painéis abaixo, com volume.", "Bollinger bands over the candles, RSI and MACD in panes below, with volume."],
    tails: ["1Y", "CANDLE", "BB", "RSI", "MACD", "SHOWVOL"] },
  { id: "ichimoku-adx", category: "Technical", name: ["Ichimoku + ADX (sistema de tendência)", "Ichimoku Cloud + ADX Trend System"],
    description: ["Nuvem de Ichimoku para a direção e ADX com +DI / −DI para a força da tendência.", "Ichimoku cloud for direction and ADX with +DI / −DI for trend strength."],
    tails: ["2Y", "CANDLE", "ICHI", "ADX"] },
  { id: "vap-vwap", category: "Technical", name: ["Perfil de volume (VAP) + VWAP institucional", "Volume Profile (VAP) + VWAP Institutional"],
    description: ["Volume por preço com POC e área de valor, mais o VWAP, para ver onde o volume negociou.", "Volume at price with POC and value area, plus VWAP, to see where the volume traded."],
    tails: ["6M", "CANDLE", "VAP", "VWAP", "SHOWVOL"] },
  { id: "garch-vol", category: "Volatility", name: ["Bandas de vol GARCH + vol realizada", "GARCH Volatility Bands + Realized Vol"],
    description: ["Bandas GARCH(1,1) de 1 e 2 σ sobre o preço, ATR e a volatilidade realizada de 30 dias em painéis próprios.", "GARCH(1,1) 1σ and 2σ bands over the price, ATR and 30-day realised volatility in panes of their own."],
    tails: ["1Y", "CANDLE", "GARCH", "ATR", "ADD:.|VOLATILITY_30D"] },
  { id: "px-eps-target", category: "Valuation", name: ["Preço × LPA de consenso e preço-alvo", "Price vs EPS Consensus & Target Price"],
    description: ["O preço com o LPA estimado e o preço-alvo do consenso, para ver para onde os analistas apontam.", "Price with the consensus EPS estimate and target price, to see where analysts point."],
    tails: ["1Y", "MTN", "ADD:.|BE008", "ADD:.|BE090"] },
  { id: "tr-vs-benchmark", category: "Relative", name: ["Retorno total × benchmark + razão relativa", "Total Return vs Benchmark + Relative Ratio"],
    description: ["Retorno total em base 100 contra o IBOV e a razão relativa em painel próprio, com média e distribuição.", "Total return in base 100 against IBOV and the relative ratio in its own pane, with average and distribution."],
    tails: ["1Y", "LINE", "VS", "IBOV.IDX", "B100", "ADJ", "EXPR:REL1;DIV;.|PR005;IBOV.IDX|PR005", "DEV:EXPR:REL1", "DIST"] },
  { id: "drawdown-tail", category: "Volatility", name: ["Queda desde o topo e distribuição de cauda", "Drawdown & Tail Risk Distribution"],
    description: ["A queda desde o máximo ao longo de 5 anos, com a média do período e o histograma da cauda.", "The drop from the running high over 5 years, with the range average and the tail histogram."],
    tails: ["5Y", "LINE", "FIELD:DRAWDOWN", "DEV:MAIN", "DIST"] },
  { id: "kc-supertrend", category: "Technical", name: ["Canais de Keltner + Supertrend (momentum)", "Keltner Channels + Supertrend Momentum"],
    description: ["Canal de Keltner e Supertrend sobre o preço, com o ROC como momento.", "Keltner channel and Supertrend over the price, with ROC as momentum."],
    tails: ["1Y", "CANDLE", "KC", "SUPERT", "ROC"] },
  { id: "mtf-desk", category: "Workflows", name: ["Mesa multi-tempo gráfico (MTF, 3 janelas)", "Multi-Timeframe (MTF) 3-Frame Desk"],
    description: ["O mesmo ativo em três tempos gráficos lado a lado.", "The same security on three timeframes side by side."],
    tails: ["MTF"] },
  { id: "band-hilo", category: "Valuation", name: ["Gráfico de banda + canais de desvio máx./mín.", "Band Chart + High-Low Deviation Channels"],
    description: ["Faixa entre máxima e mínima com a média do período, ±σ e o perfil de distribuição.", "High-low band with the range average, ±σ and the distribution profile."],
    tails: ["2Y", "BAND", "DEV:MAIN", "DIST"] },
  { id: "backtest", category: "Workflows", name: ["Backtest e otimização (BT)", "Backtesting & Optimization (BT)"],
    description: ["Abre o backtest de regras sobre o ativo, com varredura de parâmetros.", "Opens the rule backtest on the security, with a parameter sweep."],
    tails: [], commandFn: "BT" },
  { id: "supply-map", category: "Macro", name: ["Cadeia de suprimentos global e mapa (MAPS)", "Global Supply Chain & Map (MAPS)"],
    description: ["Abre o mapa da cadeia de suprimentos e da exposição geográfica do ativo.", "Opens the map of the security's supply chain and geographic exposure."],
    tails: [], commandFn: "MAPS" },
];

export interface UserTemplate { id: string; name: string; category: string; tails: string[]; createdAt: string }
const USER_KEY = "pbb.chart.userTemplates";

/** Tails of a chart as a reusable recipe: the saved-graph marks and a literal "security" word go, and the chart's own
 *  security becomes "." (in added series, expressions and as a bare tail; a "VS <itself>" pair is dropped). */
export function sanitizeTemplateTails(tails: string[], subjectId: string): string[] {
  const me = subjectId.trim().toUpperCase();
  const swap = (x: string) => (me ? x.replace(/^(ADD:)([^|;]+)/i, (_, p, id) => `${p}${id.toUpperCase() === me ? "." : id}`)
    .replace(/^(EXPR:[^;]*;[^;]*;)([^|;]+)(\|[^;]*;)([^|;]+)/i, (_, a, l, m, r) => `${a}${l.toUpperCase() === me ? "." : l}${m}${r.toUpperCase() === me ? "." : r}`) : x);
  const out: string[] = [];
  for (let i = 0; i < tails.length; i++) {
    const x = tails[i];
    if (typeof x !== "string" || !x.trim() || /^graph:/i.test(x) || /^security(:|$)/i.test(x)) continue;
    if (me && x.toUpperCase() === me) { if (out[out.length - 1]?.toUpperCase() === "VS") out.pop(); continue; }
    out.push(swap(x.trim()));
  }
  return out;
}

/** The tails to run for a template: no blanks, no repeats, order kept. */
export function applyTemplateTails(templateTails: string[]): string[] {
  return [...new Set(templateTails.filter((x) => typeof x === "string" && x.trim()).map((x) => x.trim()))];
}

export const listUserTemplates = (): UserTemplate[] => {
  const raw = load<unknown>(USER_KEY, []);
  return Array.isArray(raw) ? raw.filter((x): x is UserTemplate => !!x && typeof x.id === "string" && typeof x.name === "string" && Array.isArray(x.tails)) : [];
};
export function saveUserTemplate(name: string, tails: string[], category = "Workflows"): UserTemplate {
  const rec: UserTemplate = { id: `u${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`, name: name.trim().slice(0, 80) || "Template", category, tails: applyTemplateTails(tails), createdAt: new Date().toISOString() };
  save(USER_KEY, [...listUserTemplates(), rec]);
  return rec;
}
export function deleteUserTemplate(id: string): void {
  save(USER_KEY, listUserTemplates().filter((x) => x.id !== id));
}

const CATEGORY_NAMES: Record<string, [string, string]> = {
  Valuation: ["Valuation", "Valuation"], Technical: ["Técnico", "Technical"], Relative: ["Relativo", "Relative"],
  Volatility: ["Volatilidade", "Volatility"], Macro: ["Macro", "Macro"], Workflows: ["Fluxos", "Workflows"],
};
const categoryName = (c: string) => { const n = CATEGORY_NAMES[c]; return n ? t(n[0], n[1]) : c; };

/** The chart-apps window: every packaged template by category and the user's own, with "save the current chart". Applying
 *  runs "<security> CHART <tails>" in this panel; a commandFn template runs that function (onRunFn, else v.run). */
export function showTemplatesDialog(v: View, currentSec: string, currentTails: string[], onRunFn?: (fn: string) => void): void {
  void buildTemplatesDialog(v, currentSec, currentTails, onRunFn);
}
// The DOM kit and the dialog frame load when a window opens, so the recipes and builders here import in Node.
const dom = () => Promise.all([import("../ui"), import("./charttools")]);
async function buildTemplatesDialog(v: View, currentSec: string, currentTails: string[], onRunFn?: (fn: string) => void): Promise<void> {
  const [{ el }, { chartDialog }] = await dom();
  let close: () => void = () => {};
  const apply = (tails: string[]) => { close(); v.run([currentSec, "CHART", ...applyTemplateTails(tails)].filter(Boolean).join(" ")); };
  const runFn = (fn: string) => { close(); if (onRunFn) onRunFn(fn); else v.run([currentSec, fn].filter(Boolean).join(" ")); };
  const list = el("div", { class: "gp-properties", style: { maxHeight: "55vh", overflow: "auto" } });
  const item = (name: string, desc: string, tails: string[], go: () => void, del?: () => void) =>
    el("div", { class: "gp-property", title: tails.join(" ") }, el("span", {}, el("strong", {}, name), desc ? el("div", { style: { opacity: "0.75", fontSize: "0.9em" } }, desc) : null),
      el("span", { style: { display: "flex", gap: "6px" } },
        el("button", { type: "button", class: "btn sm", onclick: go }, t("Aplicar", "Apply")),
        del ? el("button", { type: "button", class: "btn sm", "aria-label": t("Excluir", "Delete"), onclick: del }, "×") : null));
  const render = () => {
    const mine = listUserTemplates();
    list.replaceChildren(
      ...(["Valuation", "Technical", "Relative", "Volatility", "Macro", "Workflows"] as const).flatMap((cat) => {
        const rows = CHART_APP_TEMPLATES.filter((x) => x.category === cat);
        return rows.length ? [el("div", { class: "gp-prop-head" }, el("span", {}, categoryName(cat))),
          ...rows.map((x) => item(t(x.name[0], x.name[1]), t(x.description[0], x.description[1]), x.tails, () => (x.commandFn ? runFn(x.commandFn) : apply(x.tails))))] : [];
      }),
      el("div", { class: "gp-prop-head" }, el("span", {}, t("Meus templates", "My templates"))),
      ...(mine.length ? mine.map((x) => item(x.name, categoryName(x.category), x.tails, () => apply(x.tails), () => { deleteUserTemplate(x.id); render(); }))
        : [el("div", { class: "gp-property", style: { opacity: "0.7" } }, t("Nenhum ainda: salve o gráfico atual abaixo.", "None yet: save the current chart below."))]));
  };
  render();
  const name = el("input", { class: "gp-field", type: "text", maxlength: 80, placeholder: t("Nome do template", "Template name"), "aria-label": t("Nome do template", "Template name") });
  const saveBtn = el("button", { type: "button", class: "btn sm", onclick: () => {
    const n = name.value.trim();
    if (!n) { name.focus(); return; }
    saveUserTemplate(n, sanitizeTemplateTails(currentTails, currentSec));
    name.value = "";
    render();
  } }, t("Salvar gráfico atual", "Save current chart"));
  close = chartDialog(v, t("Gráficos prontos e templates", "Chart apps & templates"), el("div", {}, list, el("div", { class: "gp-property" }, name, saveBtn)), []);
}

// ------------------------------------------------------------------ keyboard
export interface ChartShortcutActions {
  track?: () => void; annotate?: () => void; news?: () => void; events?: () => void; dist?: () => void; log?: () => void; pct?: () => void;
  invert?: () => void; present?: () => void; templates?: () => void; shortcuts?: () => void;
}
/** key (as typed, upper case) → action name and the label of the reference window. */
export const CHART_SHORTCUTS: { key: string; action: keyof ChartShortcutActions; label: [string, string] }[] = [
  { key: "Alt+T", action: "track", label: ["Track: cruz e leitura", "Track: crosshair and readout"] },
  { key: "Alt+A", action: "annotate", label: ["Annotate: barra de desenho", "Annotate: drawing bar"] },
  { key: "Alt+N", action: "news", label: ["News: manchetes no gráfico", "News: headlines on the chart"] },
  { key: "Alt+E", action: "events", label: ["Eventos: resultados, proventos, desdobramentos…", "Key events: earnings, dividends, splits…"] },
  { key: "Alt+D", action: "dist", label: ["Perfil de distribuição", "Distribution profile"] },
  { key: "Alt+L", action: "log", label: ["Escala logarítmica", "Log scale"] },
  { key: "Alt+P", action: "pct", label: ["Escala em %", "Percent scale"] },
  { key: "Alt+I", action: "invert", label: ["Escala invertida", "Invert scale"] },
  { key: "Alt+Shift+E", action: "present", label: ["Modo apresentação", "Presentation mode"] },
  { key: "Alt+Shift+T", action: "templates", label: ["Gráficos prontos e templates", "Chart apps & templates"] },
  { key: "?", action: "shortcuts", label: ["Esta lista de atalhos", "This shortcut list"] },
];

/** The shortcut reference window. */
export function showChartShortcuts(v: View): void {
  void dom().then(([{ el }, { chartDialog }]) => {
    const rows = CHART_SHORTCUTS.map((s) => el("tr", {}, el("td", {}, el("kbd", {}, s.key)), el("td", {}, t(s.label[0], s.label[1]))));
    chartDialog(v, t("Atalhos do gráfico", "Chart shortcuts"), el("div", { class: "gp-properties" },
      el("table", { class: "grid" }, el("tbody", {}, ...rows)),
      el("div", { class: "gp-hint", style: { opacity: "0.75", marginTop: "6px" } }, t("Valem com Alt+tecla enquanto o painel está ativo e o foco fora de um campo de texto.", "Active with Alt+key while this panel is selected and focus is outside a text field."))));
  });
}

/** Binds the Alt+key chart shortcuts to this chart panel; they act only while the panel is `.panel.active`, focus is
 *  not in a field (input, textarea, select, contenteditable), no modal overlay is open, and never with Ctrl / Meta.
 *  Returns the unbinder; it also unbinds when the view is disposed. */
export function bindChartShortcuts(v: View, actions: ChartShortcutActions): () => void {
  const handler = (e: KeyboardEvent) => {
    if (e.defaultPrevented || !e.altKey || e.ctrlKey || e.metaKey) return;
    if (!v.body.isConnected || !v.body.closest(".panel.active")) return;
    const target = e.target as HTMLElement | null;
    if (target?.closest?.("input, textarea, select, [contenteditable]")) return;
    if (document.querySelector(".gal-overlay, .sc-sheet, .dlg-backdrop")) return;
    const k = /^Key([A-Z])$/.exec(e.code)?.[1] ?? (e.key.length === 1 ? e.key.toUpperCase() : "");
    const name = /^[A-Z]$/.test(k) ? (e.shiftKey ? `Alt+Shift+${k}` : `Alt+${k}`) : "";
    const hit = CHART_SHORTCUTS.find((s) => s.key === name);
    const fn = hit && actions[hit.action];
    if (!fn) return;
    e.preventDefault();
    fn();
  };
  document.addEventListener("keydown", handler);
  const off = () => document.removeEventListener("keydown", handler);
  v.onDispose(off);
  return off;
}

// ------------------------------------------------------------------ shortcut commands (GPC, GPO, HS, GPTR)
const STYLE_TAILS = ["LINE", "MTN", "CANDLE", "BARS", "HA", "HIST"];
/** Default tails of a shortcut, minus the ones the user's own tails already decide (a style replaces the style). */
function withDefaults(defaults: string[], tails: string[]): string[] {
  const own = new Set(tails);
  const styled = tails.some((x) => STYLE_TAILS.includes(x));
  return [...new Set([...defaults.filter((d) => !own.has(d) && !(styled && STYLE_TAILS.includes(d))), ...tails])];
}
/** GPC: candles, moving averages, volume and key events. */
export const gpcTails = (tails: string[]) => withDefaults(["CANDLE", "MOVAVGS", "SHOWVOL", "EVENTS"], tails);
/** GPO: OHLC bars with volume. */
export const gpoTails = (tails: string[]) => withDefaults(["BARS", "SHOWVOL"], tails);
/** GPTR: total return (the dividend-adjusted line); a VS comparison goes to base 100. */
export function gptrTails(tails: string[]): string[] {
  const out = withDefaults(["MTN", "ADJ"], tails);
  return out.includes("VS") && !out.includes("B100") && !out.includes("PX") ? [...out, "B100"] : out;
}

const KEYWORD = /^(\d+(MIN|D|W|M|Y|H)|YTD|MAX|ALL|DAILY|WEEKLY|MONTHLY|QUARTERLY|SEMI|YEARLY|SPREAD|RATIO|SHOWRATIO|PX|B100|ADJ|RAW|SEMAJ|VS|DIST|EVENTS|SHOWVOL|NOVOL|MOVAVGS|NOMAS|HILO|MTF|[A-Z]+:.*|MAS:.*)$/;
const BASE_STUDIES = ["MA", "EMA", "BB", "VWAP", "ICHI", "VAP", "GARCH", "RSI", "MACD", "STOCH", "ADX", "ATR", "OBV"];
const isStyleOrStudy = (x: string) => STYLE_TAILS.includes(x) || BASE_STUDIES.includes(x) || x in REGISTRY_STUDY_DEFS || KEYWORD.test(x);
/** HS arguments: the two securities (from the tails, the panel's own security first) and the rest of the tails. Missing
 *  ones fall back to PETR4 and VALE3; RATIO or SPREAD picks one view, none shows both. */
export function hsArgs(tails: string[], security?: string): { first: string; second: string; rest: string[]; mode: "BOTH" | "RATIO" | "SPREAD" } {
  const names = [...(security ? [security] : []), ...tails.filter((x) => !isStyleOrStudy(x) && /^[A-Z0-9][A-Z0-9.\-_^=]*$/.test(x))];
  const [first = "PETR4", second = "VALE3"] = [...new Set(names)];
  const mode = tails.includes("RATIO") ? "RATIO" : tails.includes("SPREAD") ? "SPREAD" : "BOTH";
  return { first, second: second === first ? "VALE3" : second, rest: tails.filter((x) => !names.includes(x) && x !== "RATIO" && x !== "SPREAD"), mode };
}
/** The CHART line HS runs. */
export function hsCommand(tails: string[], security?: string): string {
  const { first, second, rest, mode } = hsArgs(tails, security);
  const own = withDefaults(["LINE"], rest);
  return [first, "CHART", ...own, "VS", second, "PX", ...(mode !== "SPREAD" ? ["SHOWRATIO"] : []), ...(mode !== "RATIO" ? ["SPREAD"] : []), "DEV:RATIO", "DIST"].join(" ");
}
const chartLine = (sec: string, tails: string[]) => [sec, "CHART", ...tails].join(" ");

register({
  name: "GPC",
  title: ["Gráfico de candles", "Candlestick chart"],
  needsSecurity: true,
  tails: ["1M", "3M", "6M", "1Y", "2Y", "5Y", "10Y", "MAX", "DAILY", "WEEKLY", "MONTHLY", "LINE", "MTN", "BARS", "HA", "BB", "RSI", "MACD", "VWAP", "ICHI", "VAP"],
  usage: "<TICKER> GPC [período] [estudos]",
  examples: ["PETR4 GPC", "AAPL.US GPC 5Y BB RSI"],
  help: [
    "Atalho do gráfico de candles: o mesmo que CHART com candles, médias móveis, volume e eventos. Aceita período e estudos como CHART (ex.: PETR4 GPC 5Y BB RSI); um estilo seu (LINE, BARS…) substitui os candles.",
    "Candlestick chart shortcut: the same as CHART with candles, moving averages, volume and key events. Takes a range and studies as CHART does (e.g. PETR4 GPC 5Y BB RSI); a style of your own (LINE, BARS…) replaces the candles.",
  ],
  render(v) { v.run(chartLine(v.ctx.security ?? "", gpcTails(v.ctx.tails))); },
});

register({
  name: "GPO",
  title: ["Gráfico de barras OHLC", "OHLC bar chart"],
  needsSecurity: true,
  tails: ["1M", "3M", "6M", "1Y", "2Y", "5Y", "10Y", "MAX", "DAILY", "WEEKLY", "MONTHLY", "CANDLE", "LINE", "MTN", "HA", "BB", "RSI", "MACD", "VWAP", "ICHI", "VAP"],
  usage: "<TICKER> GPO [período] [estudos]",
  examples: ["PETR4 GPO", "AAPL.US GPO 2Y MACD"],
  help: [
    "Atalho do gráfico de barras OHLC com volume: o mesmo que CHART com barras. Aceita período e estudos como CHART (ex.: PETR4 GPO 2Y MACD).",
    "OHLC bar chart shortcut with volume: the same as CHART with bars. Takes a range and studies as CHART does (e.g. PETR4 GPO 2Y MACD).",
  ],
  render(v) { v.run(chartLine(v.ctx.security ?? "", gpoTails(v.ctx.tails))); },
});

register({
  name: "HS",
  title: ["Spread histórico", "Historical spread"],
  needsSecurity: false,
  tails: ["1M", "3M", "6M", "1Y", "2Y", "5Y", "10Y", "MAX", "SPREAD", "RATIO", "PETR4", "VALE3", "SPY.US", "IBOV.IDX"],
  usage: "HS <TICKER1> <TICKER2> [período] [SPREAD|RATIO]",
  examples: ["HS PETR4 VALE3", "HS AAPL.US MSFT.US 5Y RATIO"],
  help: [
    "Spread histórico entre dois ativos: o preço dos dois no mesmo eixo, a razão e o spread em painéis próprios, com a média do período, ±σ e o perfil de distribuição. Sem tickers usa PETR4 e VALE3; SPREAD ou RATIO escolhe só uma das duas visões.",
    "Historical spread between two securities: both prices on the same axis, the ratio and the spread in panes of their own, with the range average, ±σ and the distribution profile. Without tickers it uses PETR4 and VALE3; SPREAD or RATIO picks one of the two views.",
  ],
  render(v) { v.run(hsCommand(v.ctx.tails, v.ctx.security)); },
});

register({
  name: "MAE",
  title: ["Envelope de média móvel", "Moving-average envelope"],
  needsSecurity: true,
  tails: ["1M", "3M", "6M", "1Y", "2Y", "5Y", "10Y", "MAX", "DAILY", "WEEKLY", "MONTHLY", "CANDLE", "LINE", "BARS", "RSI", "MACD"],
  usage: "<TICKER> MAE [período] [estudos]",
  examples: ["PETR4 MAE", "AAPL.US MAE 2Y WEEKLY"],
  help: [
    "Envelope de média móvel: o gráfico do ativo com a média simples de 20 barras e duas bandas a ±2,5 % dela. Períodos e distância mudam no painel de estudos do gráfico (estudo MAE); o mesmo estudo entra em qualquer CHART com a palavra MAE.",
    "Moving-average envelope: the security's chart with the 20-bar simple average and two bands ±2.5 % from it. Periods and distance change in the chart's study panel (study MAE); the same study goes on any CHART with the word MAE.",
  ],
  render(v) { v.run(chartLine(v.ctx.security ?? "", withDefaults(["CANDLE", "SHOWVOL", "MAE"], v.ctx.tails))); },
});

register({
  name: "GPTR",
  title: ["Retorno total", "Total return chart"],
  needsSecurity: true,
  tails: ["1M", "3M", "6M", "1Y", "2Y", "5Y", "10Y", "MAX", "VS", "CDI", "IBOV", "LINE", "CANDLE", "B100", "PX"],
  usage: "<TICKER> GPTR [período] [VS <TICKER>]",
  examples: ["PETR4 GPTR", "PETR4 GPTR 5Y VS IBOV"],
  help: [
    "Retorno total do ativo: a série ajustada por proventos (reinvestidos) sobre o preço. Com VS <TICKER> compara com outro ativo ou índice em base 100.",
    "Total return of the security: the dividend-adjusted series (reinvested) over the price. With VS <TICKER> it compares with another security or index in base 100.",
  ],
  render(v) { v.run(chartLine(v.ctx.security ?? "", gptrTails(v.ctx.tails))); },
});
