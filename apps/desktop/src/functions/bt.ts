// BT <GO>: Backtesting & Optimization of a rule strategy on one security (worker bt_engine.py: /api/bt/presets,
// /api/bt/strategies, /api/bt/run, /api/bt/optimize). Layout after the terminal's BT screen: the crimson bar (security,
// 95) Edit, 96) Actions), a control strip (dates, frequency, title and preset, Run, Optimize), folder tabs 1) Chart,
// 2) Trade Table, 3) Scatter Plot, and a collapsible inspector at the right (Statistics | Factors | Settings).
// Chart: three synchronised lightweight-charts panes (price with overlays and trade signals, profit/loss against the
// benchmarks, a study sub-panel); Trade Table: filter chips and the trades, a row focuses its trade on the chart;
// Scatter Plot: the optimiser's scenarios on picked axes with the Pareto frontier, a click applies a point and re-runs,
// then the top 10, the benchmarks and the Monte Carlo fan and histograms. Pure parts: bt-core.ts (unit-tested).
// Every colour comes from design tokens: CSS (bt.css) and cssVar() resolved values for lightweight-charts and canvas.
import {
  BaselineSeries, CandlestickSeries, HistogramSeries, LineSeries, createSeriesMarkers,
  type IChartApi, type ISeriesApi, type MouseEventParams, type SeriesMarker, type SeriesType, type Time,
} from "lightweight-charts";
import { api, post } from "../api";
import { register } from "../command";
import { cssVar, onThemeChange, withAlpha } from "../design/theme";
import { date, num, signClass, t } from "../format";
import type { MenuItem } from "../menus";
import { head, menuAct, numberKeys, pickField, redBar, tabsRow } from "../screen";
import { workbook } from "../shell/xlsx";
import { settings } from "../state";
import type { ExportData, View } from "../types";
import { downloadCsv, el, fill, table, toast, type Col } from "../ui";
import * as core from "./bt-core";
import { makeChart } from "./charts";
import "./bt.css";

register({
  name: "BT",
  aliases: ["BTOPT"],
  title: ["Backtesting e otimização de estratégias", "Backtesting & Optimization"],
  needsSecurity: true,
  tails: ["1Y", "2Y", "3Y", "5Y", "10Y", "15Y", "20Y", "MAX", "D", "W", "LONG", "SHORT", "LS", "OPT"],
  usage: "<TICKER> BT [1Y|2Y|3Y|5Y|10Y|15Y|20Y|MAX] [D|W] [LONG|SHORT|LS] [PRESET=id] [FROM=AAAA-MM-DD] [TO=AAAA-MM-DD] [OBJ=sharpe] [TRIALS=1000] [MC=1000] [OPT]",
  help: [
    "Backtesting e otimização de uma estratégia de regras sobre um ativo, no leiaute do BT do terminal. Monte a estratégia com 15 tipos de regra (cruzamento de médias simples ou exponenciais, média defasada, preço × média, IFR, MACD, Bollinger, Donchian, Keltner, supertendência, momento ROC, reversão por z-score, filtro de volatilidade, regime HMM, força relativa contra um índice) combinadas por E ou OU, ou carregue um modelo pronto; defina capital, lado (comprado, vendido ou ambos), dimensionamento, execução na abertura ou no fechamento, custos e derrapagem em bps, aluguel, stop, alvo, stop móvel e prazo máximo. 1) Gráfico: preço com médias e setas de entrada e saída, lucro/prejuízo contra compra e mantém e outros índices de referência, e um painel de estudo (ROC da média, vol 3M, IFR, drawdown, exposição), os três sincronizados. 2) Tabela de operações com filtros (compradas, vendidas, vencedoras, perdedoras); um clique leva a operação ao gráfico. 3) Dispersão: otimização de até 600 combinações de parâmetros nos eixos escolhidos, fronteira eficiente de Pareto, um clique aplica os parâmetros do ponto e roda de novo; as 10 melhores, a comparação com os índices e o leque de Monte Carlo (1.000 a 5.000 cenários, p5 a p95) com histogramas, P(perda) e P(bater compra e mantém). Estatísticas comprado | vendido | total como no BT. Exporta operações em CSV ou Excel e a apresentação em .pptx. FROM/TO fixam as datas, PRESET= carrega um modelo, OPT otimiza ao abrir.",
    "Backtesting and optimisation of a rule strategy on one security, in the layout of the terminal's BT. Build the strategy from 15 rule types (simple or exponential MA cross, lagged MA, price vs MA, RSI, MACD, Bollinger, Donchian, Keltner, Supertrend, ROC momentum, z-score reversion, volatility filter, HMM regime, relative strength against a benchmark) combined with AND or OR, or load a ready-made preset; set capital, side (long, short or both), sizing, execution at the open or the close, costs and slippage in bps, borrow, stop-loss, take-profit, trailing stop and maximum holding. 1) Chart: price with averages and entry and exit arrows, profit/loss against buy & hold and other benchmarks, and a study sub-panel (ROC of MA, 3M vol, RSI, drawdown, exposure), all three synchronised. 2) Trade table with filters (long, short, winners, losers); a click brings the trade to the chart. 3) Scatter plot: optimisation over up to 600 parameter combinations on the chosen axes, the Pareto efficient frontier, a click applies the point's parameters and runs again; the top 10, the benchmark comparison and the Monte Carlo fan (1,000 to 5,000 scenarios, p5 to p95) with histograms, P(loss) and P(beat buy & hold). Long | Short | Total statistics as in BT. Exports the trades as CSV or Excel and the presentation as .pptx. FROM/TO fix the dates, PRESET= loads a preset, OPT optimises on opening.",
  ],
  render(v) { return renderBt(v); },
});

// ------------------------------------------------------------------------------------------------ small helpers

const NS = "http://www.w3.org/2000/svg";
const lang = (): core.Lang => (settings.lang === "en" ? "en" : "pt");
const L = (b: core.Bi) => b[lang() === "en" ? 1 : 0];
const n2 = (x: number | null | undefined, d = 2) => (x == null || !Number.isFinite(x) ? "—" : num(x, d));
const pctTxt = (x: number | null | undefined, d = 2, sign = false) => (x == null || !Number.isFinite(x) ? "—" : `${sign && x > 0 ? "+" : ""}${num(x, d)}%`);
const money = (x: number | null | undefined, sign = false) => (x == null || !Number.isFinite(x) ? "—" : `${sign && x > 0 ? "+" : ""}${num(x, 2)}`);
const isoOf = (tm: Time | undefined): string | undefined => {
  if (tm == null) return undefined;
  if (typeof tm === "string") return tm;
  if (typeof tm === "number") return new Date(tm * 1000).toISOString().slice(0, 10);
  return `${tm.year}-${String(tm.month).padStart(2, "0")}-${String(tm.day).padStart(2, "0")}`;
};
/** The first of `tokens` that resolves to a colour lightweight-charts and canvas can parse (#hex / rgb[a]; they throw on
 *  color-mix()); the theme's chart line when none does. */
const col = (...tokens: string[]) => {
  for (const tk of tokens) {
    const c = cssVar(tk);
    if (/^(#[0-9a-f]{3,8}|rgba?\()/i.test(c)) return c;
  }
  return cssVar("--chart-line");
};
const seriesCol = (i: number) => col(`--series-${(i % 8) + 1}`, "--accent");

function svgEl<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number> = {}, text?: string): SVGElementTagNameMap[K] {
  const e = document.createElementNS(NS, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  if (text != null) e.textContent = text;
  return e;
}

function fmtStat(x: number | string | null, row: core.StatRow): string {
  if (x == null || x === "") return "—";
  if (typeof x === "string" && !Number.isFinite(Number(x))) return row.fmt === "date" ? date(x) : x;
  const v = Number(x);
  switch (row.fmt) {
    case "int": return num(v, 0);
    case "money": return money(v, row.sign);
    case "pct": return pctTxt(v, 2, row.sign);
    case "ratio": return n2(v);
    case "bars": return n2(v, 1);
    case "date": return String(x);
  }
}

/** The presentation module (present.ts) when it is part of the build. The input mirrors its SlideCaptureInput, declared
 *  here so this file compiles whether or not present.ts is present (it is loaded through import.meta.glob). */
interface SlideInput {
  root: HTMLElement; title: string; subtitle?: string; badge?: string; source?: string; annotations?: string[];
  table?: { headers: string[]; rows: string[][] };
}
interface PresentMod {
  openPresentationExport?: (v: View, initial?: SlideInput) => Promise<void>;
  addSlideToDeck?: (input: SlideInput) => Promise<number>;
}
async function loadPresent(): Promise<PresentMod | null> {
  const mods = import.meta.glob<PresentMod>("./present.ts");
  const load = mods["./present.ts"];
  if (!load) return null;
  try { return await load(); } catch { return null; }
}

const store = {
  get<T>(k: string, d: T): T { try { const x = localStorage.getItem(`pbb.bt.${k}`); return x == null ? d : JSON.parse(x) as T; } catch { return d; } },
  set(k: string, x: unknown) { try { localStorage.setItem(`pbb.bt.${k}`, JSON.stringify(x)); } catch { /* storage off */ } },
};

// ------------------------------------------------------------------------------------------------ the screen

type PnlMode = "pnl" | "pct";

async function renderBt(v: View) {
  const tk = v.ctx.security!;
  const today = new Date().toISOString().slice(0, 10);
  const parsed = core.parseBtTails(v.ctx.tails, tk);
  let st: core.BtState = core.cloneState(parsed);
  let applied: core.BtState = core.cloneState(st);
  let savedId: string | null = null;
  let presets: core.BtPreset[] = [];
  let strategies: any[] = [];
  let result: any = null;
  let trades: core.BtTrade[] = [];
  let opt: any = null;
  let tab = 0;
  let inspTab = store.get("insp.tab", 0);
  let inspOpen = store.get("insp.open", true);
  let busy: AbortController | null = null;
  // chart pane state
  let candle = store.get("candle", true);
  let track = true;
  let pnlMode: PnlMode = store.get("pnl", "pct") as PnlMode;
  let study = st.subPanels[0] ?? "ROC_MA";
  let focused: core.BtTrade | null = null;
  let tradeFilter: core.TradeFilter = "ALL";
  let xAxis = store.get("x", "max_dd"), yAxis = store.get("y", "total_return");

  // ---------------------------------------------------------------- chrome (v.tool)
  const titleIn = el("input", { class: "field sm bt-title-in", placeholder: t("Título da estratégia", "Strategy Title"), value: st.title,
    oninput: () => { st.title = titleIn.value; } }) as HTMLInputElement;
  const fromIn = el("input", { type: "date", class: "field sm bt-date", title: t("De", "From"),
    onchange: () => { st.start = fromIn.value || null; markDirty(); } }) as HTMLInputElement;
  const toIn = el("input", { type: "date", class: "field sm bt-date", title: t("Até", "To"),
    onchange: () => { st.end = toIn.value || null; st.today = !toIn.value; syncControls(); markDirty(); } }) as HTMLInputElement;
  const todayIn = el("input", { type: "checkbox", onchange: () => { st.today = todayIn.checked; if (st.today) st.end = null; syncControls(); markDirty(); } }) as HTMLInputElement;
  const perSel = el("select", { class: "dark-select bt-sel", title: t("Período (quando De está vazio)", "Period (when From is empty)"),
    onchange: () => { st.period = perSel.value; st.start = null; syncControls(); markDirty(); } },
    ...core.PERIODS.map((p) => el("option", { value: p }, p))) as HTMLSelectElement;
  const freqSel = el("select", { class: "dark-select bt-sel", title: t("Frequência das barras", "Bar frequency"),
    onchange: () => { st.freq = freqSel.value as core.Freq; markDirty(); } },
    el("option", { value: "D" }, t("Diária", "Daily")), el("option", { value: "W" }, t("Semanal", "Weekly"))) as HTMLSelectElement;
  const presetHost = el("span", { class: "bt-preset-host" });
  const runBtn = el("button", { type: "button", class: "btn sm primary bt-run", onclick: () => void run(), title: t("Roda o back-test (Enter)", "Run the back-test (Enter)") }, t("Rodar", "Run"));
  const optBtn = el("button", { type: "button", class: "btn sm bt-opt", onclick: () => void optimize(),
    title: t("Otimiza os parâmetros das regras (até 600 combinações) e roda 1.000+ cenários de Monte Carlo", "Optimises the rule parameters (up to 600 combinations) and runs 1,000+ Monte Carlo scenarios") },
    t("Otimizar (1.000+ cenários)", "Optimize (1,000+ Scenarios)"));
  const tabsHost = el("div", { class: "bt-tabs-host" });

  const presetName = (p: core.BtPreset) => (lang() === "pt" && p.name_pt ? p.name_pt : p.name);
  const presetItems = (): MenuItem[] => presets.map((p, i) => ({
    label: presetName(p), head: i === 0 ? t("Carregar modelo", "Load Preset") : undefined, checked: st.presetId === p.id, run: () => usePreset(p),
  }));
  const editMenu = (): MenuItem[] => {
    const items = presetItems();
    if (!items.length) items.push({ label: t("Nenhum modelo (worker sem /api/bt/presets)", "No presets (worker without /api/bt/presets)"), disabled: true, run: () => {} });
    items.push(
      { label: t("Salvar estratégia…", "Save Strategy…"), sep: true, run: () => { openInspector(1); setTimeout(() => saveNameIn.focus(), 0); } },
      { label: t("Clonar", "Clone"), run: () => { st = core.cloneState(st); st.title = `${st.title || t("Estratégia", "Strategy")} (${t("cópia", "copy")})`; st.presetId = null; savedId = null; syncControls(); renderInspector(); toast(t("Estratégia clonada", "Strategy cloned"), 1800); } },
      { label: t("Restaurar padrão", "Reset"), run: () => { st = core.defaultState(tk); savedId = null; syncControls(); renderInspector(); void run(); } },
    );
    return items;
  };
  const actionsMenu = (): MenuItem[] => [
    { label: t("Exportar tabela de operações (CSV)", "Export Trade Table (CSV)"), disabled: !trades.length, run: () => downloadCsv(tradeExport(), [metaLine()]) },
    { label: t("Exportar tabela de operações (Excel)", "Export Trade Table (XLSX)"), disabled: !trades.length, run: exportXlsx },
    { label: t("Exportar apresentação (.pptx)", "Export Presentation (.pptx)"), sep: true, disabled: !result, run: () => void presentation("open") },
    { label: t("Adicionar slide ao deck", "Add Slide to Deck"), disabled: !result, run: () => void presentation("add") },
    { label: t("Abrir no CHART", "Open in CHART"), sep: true, run: () => v.run(`${tk} CHART`) },
    { label: t("Abrir no RBT", "Open in RBT"), run: () => v.run(rbtCommand()) },
  ];

  const drawTabs = () => tabsHost.replaceChildren(tabsRow([
    { n: 1, label: t("Gráfico", "Chart"), on: tab === 0, run: () => setTab(0) },
    { n: 2, label: t(`Tabela de operações${trades.length ? ` (${trades.length})` : ""}`, `Trade Table${trades.length ? ` (${trades.length})` : ""}`), on: tab === 1, run: () => setTab(1) },
    { n: 3, label: t("Dispersão", "Scatter Plot"), on: tab === 2, run: () => setTab(2) },
  ]));

  v.tool.replaceChildren(head(
    redBar({
      sec: tk,
      acts: [menuAct(95, t("Editar", "Edit"), editMenu), menuAct(96, t("Ações", "Actions"), actionsMenu)],
      right: [t("Backtesting e otimização: análise de estratégia", "Backtesting & Optimization: Strategy Analysis")],
    }),
    el("div", { class: "fa-line bt-ctl" },
      el("span", { class: "fa-lbl" }, t("De", "From")), fromIn, perSel,
      el("span", { class: "fa-lbl" }, t("Até", "To")), toIn,
      el("label", { class: "bt-chk", title: t("Até hoje", "Up to today") }, todayIn, t("Hoje", "Today")),
      freqSel,
      el("span", { class: "fa-lbl" }, t("Estratégia", "Strategy")), titleIn, presetHost,
      el("span", { class: "fa-gap" }), runBtn, optBtn),
    tabsHost,
  ));
  titleIn.addEventListener("keydown", (e) => { if (e.key === "Enter") void run(); });

  numberKeys(v, (n) => {
    if (n >= 1 && n <= 3) { setTab(n - 1); return true; }
    if (n === 95 || n === 96) { setTimeout(() => v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`)?.click()); return true; }
    return false;
  });

  function syncControls() {
    titleIn.value = st.title;
    const start = st.start ?? core.periodStart(st.period, today) ?? "";
    fromIn.value = st.start ?? "";
    fromIn.placeholder = start;
    fromIn.title = st.start ? t("De", "From") : t(`De (período ${st.period}: ${start || "todo o histórico"})`, `From (period ${st.period}: ${start || "all history"})`);
    perSel.value = st.period;
    perSel.disabled = !!st.start;
    toIn.value = st.today ? "" : st.end ?? "";
    toIn.disabled = st.today;
    todayIn.checked = st.today;
    freqSel.value = st.freq;
    presetHost.replaceChildren(pickField(presetLabel(), () => presets.length ? presetItems()
      : [{ label: t("Nenhum modelo disponível", "No presets available"), disabled: true, run: () => {} }], "bt-preset"));
    drawTabs();
  }
  const presetLabel = () => {
    const p = presets.find((x) => x.id === st.presetId);
    return p ? presetName(p) : t("Modelo…", "Preset…");
  };
  function markDirty() { runBtn.classList.add("bt-dirty"); }

  // ---------------------------------------------------------------- body: stage + inspector
  const kpiHost = el("div", { class: "bt-kpis" });
  const chartPage = el("div", { class: "bt-page bt-page-chart" });
  const tradePage = el("div", { class: "bt-page bt-page-trades", hidden: true });
  const scatterPage = el("div", { class: "bt-page bt-page-scatter", hidden: true });
  const busyEl = el("div", { class: "bt-busy", hidden: true });
  const stage = el("div", { class: "bt-stage" }, kpiHost, chartPage, tradePage, scatterPage, busyEl);
  const inspBody = el("div", { class: "bt-insp-body" });
  const inspTabs = el("div", { class: "seg bt-insp-tabs", role: "tablist" });
  const foldBtn = el("button", { type: "button", class: "btn sm ghost bt-fold", onclick: () => toggleInspector() });
  const inspector = el("aside", { class: "bt-insp" }, el("div", { class: "bt-insp-head" }, inspTabs, foldBtn), inspBody);
  const root = el("div", { class: `bt-root${inspOpen ? "" : " insp-off"}` }, stage, inspector);
  fill(v.body, root);

  function setTab(i: number) {
    tab = i;
    chartPage.hidden = i !== 0; tradePage.hidden = i !== 1; scatterPage.hidden = i !== 2;
    drawTabs();
    if (i === 0) requestAnimationFrame(() => paintOverlay());
    if (i === 1) drawTrades();
    if (i === 2) drawScatter();
  }
  function toggleInspector(open = !inspOpen) {
    inspOpen = open;
    store.set("insp.open", open);
    root.classList.toggle("insp-off", !open);
    foldBtn.textContent = open ? "»" : "«";
    foldBtn.title = open ? t("Recolher o painel", "Collapse the inspector") : t("Abrir o painel", "Open the inspector");
  }
  function openInspector(i: number) { inspTab = i; store.set("insp.tab", i); toggleInspector(true); renderInspector(); }

  function setBusy(text: string | null, cancel?: () => void) {
    busyEl.hidden = text == null;
    runBtn.disabled = optBtn.disabled = text != null;
    if (text != null) busyEl.replaceChildren(el("div", { class: "bt-busy-box" }, el("span", { class: "bt-spin", "aria-hidden": "true" }), el("span", {}, text),
      cancel ? el("button", { type: "button", class: "btn sm", onclick: cancel }, t("Cancelar", "Cancel")) : null));
  }
  const request = () => {
    const controller = new AbortController();
    const stop = () => controller.abort();
    v.signal.addEventListener("abort", stop, { once: true });
    busy = controller;
    return { controller, done: () => v.signal.removeEventListener("abort", stop) };
  };
  const stageError = (e: unknown, retry: () => void) => {
    if ((e as Error)?.name === "AbortError") return;
    const msg = e instanceof Error ? e.message : String(e);
    const page = tab === 2 ? scatterPage : tab === 1 ? tradePage : chartPage;
    const box = el("div", { class: "err bt-err", role: "alert" }, el("strong", {}, t("Erro", "Error")), el("div", {}, msg),
      el("button", { type: "button", class: "btn sm primary", onclick: () => { box.remove(); retry(); } }, t("Tentar de novo", "Retry")));
    page.prepend(box);
    v.status({ source: "bt_engine", badge: "error", badgeText: t("erro", "error") });
  };

  // ---------------------------------------------------------------- run / optimise
  /** False (and the reason shown, the Factors tab open) when the worker would refuse the rules. */
  function rulesOk(): boolean {
    const why = core.ruleProblem(st.rules);
    if (!why) return true;
    toast(L(why), 3200);
    openInspector(1);
    return false;
  }

  async function run() {
    if (busy || !rulesOk()) return;
    const req = request();
    const submitted = core.cloneState(st);
    const sig = JSON.stringify(submitted);
    setBusy(t("Rodando o back-test…", "Running the back-test…"), () => req.controller.abort());
    chartPage.querySelector(".bt-err")?.remove();
    try {
      const d = await post("/api/bt/run", core.buildRunBody(submitted, today), {}, { signal: req.controller.signal, timeoutMs: 180_000 });
      result = d;
      applied = submitted;
      trades = (Array.isArray(d?.trades) ? d.trades : []).map((r: Record<string, unknown>, i: number) => core.normalizeTrade(r, i));
      if (JSON.stringify(st) === sig) runBtn.classList.remove("bt-dirty");
      focused = null;
      drawKpis();
      paintChart();
      if (tab === 1) drawTrades();
      drawTabs();
      renderInspector();
      v.subtitle(`${d?.title || applied.title || applied.rules.map((r) => core.ruleText(r, lang())).join(` ${applied.logic} `)}`);
      v.setExport(tradeExport);
      v.status({ source: d?.source ?? "bt_engine", ingested: d?.ingested_at ?? null,
                 base: `BT · ${applied.freq === "W" ? t("semanal", "weekly") : t("diário", "daily")} · ${applied.settings.side} · ${applied.settings.cost_bps}+${applied.settings.slip_bps} bps`,
                 badge: d?.fixture ? "fixture" : "fresh", badgeText: d?.fixture ? "FIXTURE" : t("calculado", "computed") });
    } catch (e) {
      stageError(e, () => void run());
    } finally {
      req.done();
      busy = null;
      setBusy(null);
    }
  }

  async function optimize() {
    if (busy || !rulesOk()) return;
    const req = request();
    setTab(2);
    setBusy(t(`Otimizando: até ${num(Math.min(st.maxTrials, 600), 0)} combinações + ${num(st.mcScenarios, 0)} cenários de Monte Carlo…`,
              `Optimizing: up to ${num(Math.min(st.maxTrials, 600), 0)} combinations + ${num(st.mcScenarios, 0)} Monte Carlo scenarios…`), () => req.controller.abort());
    scatterPage.querySelector(".bt-err")?.remove();
    try {
      opt = await post("/api/bt/optimize", core.buildOptimizeBody(st, today), {}, { signal: req.controller.signal, timeoutMs: 600_000 });
      drawScatter();
    } catch (e) {
      stageError(e, () => void optimize());
    } finally {
      req.done();
      busy = null;
      setBusy(null);
    }
  }

  function usePreset(p: core.BtPreset) {
    st = core.applyPreset(st, p, lang());
    study = st.subPanels[0] ?? study;
    savedId = null;
    syncControls();
    renderInspector();
    void run();
  }

  // ---------------------------------------------------------------- KPI strip
  function drawKpis() {
    const fb = core.tradeStats(trades);
    const s = result?.stats;
    const get = (k: string) => {
      const row = core.STAT_ROWS.find((r) => r.key === k)!;
      const x = core.statValue(s, "total", row, fb);
      return { row, x: x == null ? null : Number(x) };
    };
    const kp = (label: string, k: string, cls?: (x: number) => string) => {
      const { row, x } = get(k);
      return el("span", { class: "bt-kpi" }, el("span", { class: "bt-kpi-l" }, label),
        el("span", { class: `bt-kpi-v ${x == null ? "" : cls ? cls(x) : ""}` }, fmtStat(x, row)));
    };
    const period = result?.period;
    const span = period ? `${date(period.start ?? period.from ?? period[0])} → ${date(period.end ?? period.to ?? period[1])}` : "";
    fill(kpiHost,
      kp(t("Retorno total", "Total Return"), "total_return", signClass),
      kp("Sharpe", "sharpe"), kp("Sortino", "sortino"),
      kp(t("Queda máx.", "Max DD"), "max_dd", () => "down"),
      kp(t("Operações", "Trades"), "trades"),
      kp(t("% Vencedoras", "Win %"), "pct_winning"),
      kp(t("Fator de lucro", "Profit Factor"), "profit_factor"),
      el("span", { class: "bt-kpi-span" }, span, applied.rules.length ? ` · ${applied.rules.map((r) => core.ruleText(r, lang())).join(` ${applied.logic} `)}` : ""));
  }

  // ---------------------------------------------------------------- 1) Chart: three synchronised panes
  const legendTop = el("div", { class: "bt-legend" }), legendMid = el("div", { class: "bt-legend" }), legendBot = el("div", { class: "bt-legend" });
  const boxTop = el("div", { class: "bt-cbox" }), boxMid = el("div", { class: "bt-cbox" }), boxBot = el("div", { class: "bt-cbox" });
  const overlay = el("canvas", { class: "bt-signals", "aria-hidden": "true" }) as HTMLCanvasElement;
  const pills = el("div", { class: "seg bt-pills" });
  const chartBar = el("div", { class: "bt-cbar" });
  const empty = el("div", { class: "bt-empty" }, t("Rode o back-test para ver o gráfico.", "Run the back-test to see the chart."));
  const paneTop = el("div", { class: "bt-pane bt-pane-top" }, legendTop, boxTop, overlay);
  const paneMid = el("div", { class: "bt-pane bt-pane-mid" }, el("div", { class: "bt-pane-h" }, t("Lucro/Prejuízo", "Profit/Loss")), legendMid, boxMid);
  const paneBot = el("div", { class: "bt-pane bt-pane-bot" }, el("div", { class: "bt-pane-h" }, pills), legendBot, boxBot);
  chartPage.append(chartBar, el("div", { class: "bt-panes" }, paneTop, paneMid, paneBot), empty);

  const scaleOpts = { rightPriceScale: { minimumWidth: 72 } };
  const cTop = makeChart(v, boxTop), cMid = makeChart(v, boxMid), cBot = makeChart(v, boxBot);
  const charts: IChartApi[] = [cTop, cMid, cBot];
  for (const c of charts) c.applyOptions(scaleOpts);
  cMid.applyOptions({ timeScale: { visible: false } });
  cTop.applyOptions({ timeScale: { visible: false } });
  const owned = new Map<IChartApi, ISeriesApi<SeriesType>[]>(charts.map((c) => [c, []]));
  let priceSeries: ISeriesApi<SeriesType> | null = null;
  let dates: string[] = [];
  let signals: core.Signal[] = [];
  const barsByDate = new Map<string, { open: number; high: number; low: number; close: number }>();
  // what each pane shows at a date (legends and the synced crosshair)
  interface PaneVals { chart: IChartApi; main: () => ISeriesApi<SeriesType> | null; sync: Map<string, number>;
                      lines: { name: string; color: string; vals: Map<string, number>; fmt: (x: number) => string }[] }
  const paneVals: PaneVals[] = [
    { chart: cTop, main: () => priceSeries, sync: new Map(), lines: [] },
    { chart: cMid, main: () => owned.get(cMid)![0] ?? null, sync: new Map(), lines: [] },
    { chart: cBot, main: () => owned.get(cBot)![0] ?? null, sync: new Map(), lines: [] },
  ];

  const add = <T extends SeriesType>(c: IChartApi, s: ISeriesApi<T>) => { owned.get(c)!.push(s as unknown as ISeriesApi<SeriesType>); return s; };
  const clearChart = (c: IChartApi) => {
    for (const s of owned.get(c)!) { try { c.removeSeries(s); } catch { /* already gone */ } }
    owned.set(c, []);
  };

  // logical range and crosshair kept in step across the three panes (every pane carries the same dates, whitespace
  // where it has no value, so logical indexes line up)
  let syncing = false;
  for (const c of charts) {
    c.timeScale().subscribeVisibleLogicalRangeChange((r) => {
      if (syncing || !r) return;
      syncing = true;
      for (const o of charts) if (o !== c) o.timeScale().setVisibleLogicalRange(r);
      syncing = false;
      paintOverlay();
    });
    c.subscribeCrosshairMove((p: MouseEventParams<Time>) => {
      if (!p.sourceEvent) return; // a move set by the sync below, not by the mouse
      const tm = isoOf(p.time);
      for (const pv of paneVals) {
        if (pv.chart === c) continue;
        const s = pv.main();
        if (!s) continue;
        const val = tm ? pv.sync.get(tm) : undefined;
        if (tm && val != null) pv.chart.setCrosshairPosition(val, tm as Time, s);
        else pv.chart.clearCrosshairPosition();
      }
      drawLegends(track ? tm : undefined);
    });
  }
  const leave = () => { for (const c of charts) c.clearCrosshairPosition(); drawLegends(); };
  for (const box of [boxTop, boxMid, boxBot]) box.addEventListener("mouseleave", leave);
  const ro = new ResizeObserver(() => paintOverlay());
  ro.observe(paneTop);
  v.onDispose(() => ro.disconnect());
  v.onDispose(onThemeChange(() => { if (result) paintChart(); }));

  function drawLegends(tm?: string) {
    const at = tm ?? dates[dates.length - 1];
    const one = (host: HTMLElement, pv: PaneVals, lead?: (string | HTMLElement)[]) => {
      host.replaceChildren(...(lead ?? []), ...pv.lines.flatMap((ln) => {
        const x = at ? ln.vals.get(at) : undefined;
        return [el("span", { class: "bt-lg" }, el("i", { style: { background: ln.color } }), `${ln.name} `, el("b", {}, x == null ? "—" : ln.fmt(x)))];
      }));
    };
    const bar = at ? barsByDate.get(at) : undefined;
    one(legendTop, paneVals[0], [
      el("span", { class: "bt-lg bt-lg-sec" }, el("b", {}, tk), at ? ` ${date(at)}` : ""),
      bar ? el("span", { class: "bt-lg" }, `O ${n2(bar.open)} H ${n2(bar.high)} L ${n2(bar.low)} C `, el("b", {}, n2(bar.close))) : "",
    ]);
    one(legendMid, paneVals[1]);
    one(legendBot, paneVals[2]);
  }

  function drawChartBar() {
    const chip = (on: boolean, label: string, title: string, click: () => void) =>
      el("button", { type: "button", class: `chip${on ? " on" : ""}`, title, "aria-pressed": String(on), onclick: click }, label);
    chartBar.replaceChildren(
      chip(track, t("Acompanhar", "Track"), t("A legenda acompanha o cursor", "The legend follows the cursor"), () => { track = !track; drawChartBar(); drawLegends(); }),
      el("span", { class: "seg" },
        chip(candle, t("Candle", "Candle"), t("Candles", "Candlesticks"), () => { candle = true; store.set("candle", true); drawChartBar(); paintChart(); }),
        chip(!candle, t("Linha", "Line"), t("Linha do fechamento", "Close line"), () => { candle = false; store.set("candle", false); drawChartBar(); paintChart(); })),
      chip(false, t("Ajustar", "Zoom Fit"), t("Mostra o período inteiro", "Show the whole period"), () => { focused = null; cTop.timeScale().fitContent(); paintOverlay(); }),
      el("span", { class: "bt-cbar-gap" }),
      el("span", { class: "bt-cbar-l" }, t("L&P", "P&L")),
      el("span", { class: "seg" },
        chip(pnlMode === "pct", "%", t("Em % do capital", "In % of capital"), () => { pnlMode = "pct"; store.set("pnl", "pct"); drawChartBar(); paintChart(); }),
        chip(pnlMode === "pnl", t("Valor", "Value"), t("Em moeda", "In currency"), () => { pnlMode = "pnl"; store.set("pnl", "pnl"); drawChartBar(); paintChart(); })),
    );
    pills.replaceChildren(...core.SUB_PANELS.map((sp) =>
      el("button", { type: "button", class: study === sp.id ? "on" : "", onclick: () => { study = sp.id; drawChartBar(); paintStudy(); } }, L(sp.label))));
  }
  drawChartBar();

  const toMap = (vals: (number | null)[]) => {
    const m = new Map<string, number>();
    vals.forEach((x, i) => { if (x != null) m.set(dates[i], x); });
    return m;
  };
  const lineData = (vals: (number | null)[]) => dates.map((d, i) => (vals[i] == null ? { time: d as Time } : { time: d as Time, value: vals[i]! }));

  function paintChart() {
    if (!result) return;
    empty.hidden = true;
    const bars = core.normalizeBars(result.bars);
    const pc = result.pnl_curve ?? {};
    dates = bars.length ? bars.map((b) => b.time) : (Array.isArray(pc.dates) ? pc.dates.map((d: string) => String(d).slice(0, 10)) : []);
    barsByDate.clear();
    for (const b of bars) barsByDate.set(b.time, b);
    signals = core.signalsOf(result.trade_markers, trades);

    // ---- top: price, overlays, signals
    clearChart(cTop);
    const up = col("--chart-candle-up", "--up"), down = col("--chart-candle-down", "--down");
    const lineCol = col("--chart-line", "--series-1");
    const closes = dates.map((d) => barsByDate.get(d)?.close ?? null);
    if (candle && bars.length) {
      priceSeries = add(cTop, cTop.addSeries(CandlestickSeries, { upColor: up, downColor: down, borderVisible: false, wickUpColor: up, wickDownColor: down, priceLineVisible: false }));
      priceSeries.setData(bars.map((b) => ({ time: b.time as Time, open: b.open, high: b.high, low: b.low, close: b.close })) as any);
    } else {
      priceSeries = add(cTop, cTop.addSeries(LineSeries, { color: lineCol, lineWidth: 2, priceLineVisible: false }));
      priceSeries.setData(lineData(closes) as any);
    }
    paneVals[0].lines = [];
    core.namedSeries(result.overlays).forEach((ov, i) => {
      const vals = core.alignSeries(dates, ov.data);
      if (!vals.some((x) => x != null)) return;
      const c = seriesCol(i + 1);
      add(cTop, cTop.addSeries(LineSeries, { color: c, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }))
        .setData(lineData(vals) as any);
      paneVals[0].lines.push({ name: ov.name, color: c, vals: toMap(vals), fmt: (x) => n2(x) });
    });
    // the synced crosshair sits on the close; the line chart also lists it in the legend (candles show O H L C)
    paneVals[0].sync = toMap(closes);
    if (!candle) paneVals[0].lines.unshift({ name: t("Fech.", "Close"), color: lineCol, vals: paneVals[0].sync, fmt: (x) => n2(x) });
    const many = signals.length > 300;
    const markers: SeriesMarker<Time>[] = signals.map((s) => {
      const longEntry = s.kind === "entry" && s.side === "LONG", shortExit = s.kind === "exit" && s.side === "SHORT";
      const upArrow = longEntry || shortExit;
      return { time: s.time as Time, position: upArrow ? "belowBar" : "aboveBar", shape: upArrow ? "arrowUp" : "arrowDown",
               color: upArrow ? up : down, size: many ? 0.5 : 0.9, text: many ? undefined : s.kind === "entry" ? (s.side === "LONG" ? "B" : "S") : "X" } as SeriesMarker<Time>;
    });
    if (markers.length) createSeriesMarkers(priceSeries, markers);

    // ---- middle: P&L and benchmarks
    clearChart(cMid);
    const capital = applied.settings.initial_capital || 1;
    const pcDates: string[] = Array.isArray(pc.dates) ? pc.dates.map((d: string) => String(d).slice(0, 10)) : dates;
    const pick = (arr: unknown) => core.alignSeries(dates, { dates: pcDates, values: arr });
    let strat = pnlMode === "pct" ? pick(pc.pct) : pick(pc.pnl);
    if (!strat.some((x) => x != null)) strat = pnlMode === "pct" ? pick(pc.pnl).map((x) => (x == null ? null : (x / capital) * 100)) : pick(pc.pct).map((x) => (x == null ? null : (x / 100) * capital));
    const upL = col("--up"), downL = col("--down");
    add(cMid, cMid.addSeries(BaselineSeries, {
      baseValue: { type: "price", price: 0 }, lineWidth: 2, priceLineVisible: false,
      topLineColor: upL, topFillColor1: withAlpha(upL, 0.28), topFillColor2: withAlpha(upL, 0.04),
      bottomLineColor: downL, bottomFillColor1: withAlpha(downL, 0.04), bottomFillColor2: withAlpha(downL, 0.28),
      priceFormat: pnlMode === "pct" ? { type: "custom", formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 } : { type: "price", precision: 0, minMove: 1 },
    })).setData(lineData(strat) as any);
    const fmtP = (x: number) => (pnlMode === "pct" ? pctTxt(x, 2, true) : money(x, true));
    paneVals[1].sync = toMap(strat);
    paneVals[1].lines = [{ name: t("Estratégia", "Strategy"), color: upL, vals: paneVals[1].sync, fmt: fmtP }];
    core.namedSeries(pc.benchmarks).forEach((b, i) => {
      const raw = b.raw;
      const bd: string[] = Array.isArray(raw.dates) ? raw.dates.map((d: string) => String(d).slice(0, 10)) : pcDates;
      const arr = Array.isArray(b.data) ? b.data : pnlMode === "pct" ? raw.pct ?? raw.values : raw.pnl ?? raw.values;
      let vals = core.alignSeries(dates, { dates: bd, values: arr });
      if (!Array.isArray(b.data) && pnlMode === "pnl" && raw.pnl == null && Array.isArray(raw.pct)) vals = core.alignSeries(dates, { dates: bd, values: raw.pct }).map((x) => (x == null ? null : (x / 100) * capital));
      if (Array.isArray(b.data) && pnlMode === "pnl") vals = vals.map((x) => (x == null ? null : (x / 100) * capital));
      if (!vals.some((x) => x != null)) return;
      const c = seriesCol(i + 1);
      add(cMid, cMid.addSeries(LineSeries, { color: c, lineWidth: 1, lineStyle: b.id === "BH" ? 0 : 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }))
        .setData(lineData(vals) as any);
      paneVals[1].lines.push({ name: b.id === "BH" ? t("Compra e mantém", "Buy & Hold") : b.name, color: c, vals: toMap(vals), fmt: fmtP });
    });

    paintStudy(false);
    cTop.timeScale().fitContent();
    drawLegends();
    requestAnimationFrame(() => paintOverlay());
  }

  function paintStudy(fit = true) {
    if (!result) return;
    clearChart(cBot);
    const pc = result.pnl_curve ?? {};
    const pcDates: string[] = Array.isArray(pc.dates) ? pc.dates.map((d: string) => String(d).slice(0, 10)) : dates;
    const closes = dates.map((d) => barsByDate.get(d)?.close ?? null);
    const fromWorker = core.namedSeries(result.sub_panels).find((s) => String(s.raw.id ?? s.name).toUpperCase().replace(/[^A-Z0-9]/g, "_") === study
      || String(s.name).toUpperCase().replace(/[^A-Z0-9]/g, "_") === study);
    let vals: (number | null)[] = fromWorker ? core.alignSeries(dates, fromWorker.data) : [];
    const weekly = st.freq === "W";
    if (!vals.some((x) => x != null)) {
      // the worker's definitions: ROC (1 bar) of the first rule's average (else the 50-bar SMA), 63-bar vol, RSI 14
      const maRule = st.rules.find((r) => ["sma_cross", "ema_cross", "price_vs_ma", "ma_lagged"].includes(r.type));
      if (study === "ROC_MA") vals = core.rocOfMa(closes, Number(maRule?.params.fast ?? maRule?.params.period ?? 50), 1);
      else if (study === "VOL_3M") vals = core.rollingVol(closes, 63, weekly ? 52 : 252);
      else if (study === "RSI_14") vals = core.rsiOf(closes, 14);
      else if (study === "DRAWDOWN") {
        vals = core.alignSeries(dates, { dates: pcDates, values: pc.drawdown_pct });
        if (!vals.some((x) => x != null)) {
          const eq = core.alignSeries(dates, { dates: pcDates, values: pc.pnl }).map((x) => (x == null ? null : st.settings.initial_capital + x));
          vals = core.drawdownOf(eq).dd;
        }
      } else if (study === "EXPOSURE") vals = core.alignSeries(dates, { dates: pcDates, values: pc.exposure }); // % of equity
    }
    const label = L(core.SUB_PANELS.find((s) => s.id === study)?.label ?? [study, study]);
    const c = study === "DRAWDOWN" ? col("--down") : study === "EXPOSURE" ? col("--accent", "--series-1") : col("--bb-amber", "--series-2");
    const pctAxis = study !== "RSI_14";
    const fmt = (x: number) => (pctAxis ? pctTxt(x, 2) : n2(x, 1));
    const priceFormat = { type: "custom" as const, formatter: fmt, minMove: 0.01 };
    if (study === "EXPOSURE") {
      add(cBot, cBot.addSeries(HistogramSeries, { color: withAlpha(c, 0.6), priceLineVisible: false, priceFormat, base: 0 })).setData(lineData(vals) as any);
    } else {
      const s = add(cBot, cBot.addSeries(LineSeries, { color: c, lineWidth: 1, priceLineVisible: false, priceFormat }));
      s.setData(lineData(vals) as any);
      const muted = col("--text-muted");
      if (study === "RSI_14") for (const lv of [30, 70]) s.createPriceLine({ price: lv, color: muted, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "" });
      if (study === "ROC_MA") s.createPriceLine({ price: 0, color: muted, lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" });
    }
    paneVals[2].sync = toMap(vals);
    paneVals[2].lines = [{ name: label, color: c, vals: paneVals[2].sync, fmt }];
    if (fit) {
      const r = cTop.timeScale().getVisibleLogicalRange();
      if (r) cBot.timeScale().setVisibleLogicalRange(r);
    }
    drawLegends();
  }

  /** The signal stems and flags (and the focused trade's band) over the price pane, at the chart's own coordinates. */
  function paintOverlay() {
    const w = paneTop.clientWidth, h = paneTop.clientHeight;
    const dpr = window.devicePixelRatio || 1;
    if (overlay.width !== Math.round(w * dpr) || overlay.height !== Math.round(h * dpr)) {
      overlay.width = Math.round(w * dpr); overlay.height = Math.round(h * dpr);
      overlay.style.width = `${w}px`; overlay.style.height = `${h}px`;
    }
    const g = overlay.getContext("2d");
    if (!g) return;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    if (!priceSeries || !result || tab !== 0) return;
    const ts = cTop.timeScale();
    const plotW = w - (cTop.priceScale("right").width() || 0);
    const up = col("--up"), down = col("--down"), ink = col("--chart-bg");
    if (focused) {
      const x0 = ts.timeToCoordinate(focused.entryDate.slice(0, 10) as Time), x1 = focused.exitDate ? ts.timeToCoordinate(focused.exitDate.slice(0, 10) as Time) : plotW;
      if (x0 != null && x1 != null) {
        g.fillStyle = withAlpha(col("--bb-amber"), 0.12);
        g.fillRect(Math.min(x0, x1), 0, Math.abs(x1 - x0) || 2, h);
      }
    }
    // stems only when the signals are far enough apart to read
    const vr = ts.getVisibleLogicalRange();
    const visibleBars = vr ? vr.to - vr.from : dates.length;
    const visible = signals.filter((s) => { const x = ts.timeToCoordinate(s.time as Time); return x != null && x >= 0 && x <= plotW; });
    if (!visible.length || visible.length > Math.max(12, plotW / 14) || visibleBars <= 0) return;
    g.font = `600 9px ${cssVar("--mono") || "monospace"}`;
    g.textAlign = "center";
    g.textBaseline = "middle";
    for (const s of visible) {
      const x = ts.timeToCoordinate(s.time as Time)!;
      const bar = barsByDate.get(s.time);
      if (!bar) continue;
      const upward = (s.kind === "entry" && s.side === "LONG") || (s.kind === "exit" && s.side === "SHORT");
      const yRef = priceSeries.priceToCoordinate(upward ? bar.low : bar.high);
      if (yRef == null) continue;
      const c = upward ? up : down;
      const dir = upward ? 1 : -1;
      const y0 = yRef + dir * 14, y1 = y0 + dir * 16;
      g.strokeStyle = c;
      g.lineWidth = 1;
      g.beginPath(); g.moveTo(Math.round(x) + 0.5, y0); g.lineTo(Math.round(x) + 0.5, y1); g.stroke();
      const label = s.kind === "entry" ? (s.side === "LONG" ? "L" : "S") : "X";
      g.fillStyle = c;
      g.fillRect(Math.round(x), y1 - 5, 12, 10);
      g.fillStyle = ink;
      g.fillText(label, Math.round(x) + 6, y1);
    }
  }

  function focusTrade(tr: core.BtTrade) {
    focused = tr;
    setTab(0);
    const w = core.tradeWindow(dates, tr.entryDate, tr.exitDate, st.freq === "W" ? 8 : 20);
    if (w) cTop.timeScale().setVisibleLogicalRange(w);
    drawLegends(tr.entryDate.slice(0, 10));
    paintOverlay();
  }

  // ---------------------------------------------------------------- 2) Trade Table
  const tradeCols = (): Col<core.BtTrade>[] => [
    { key: "n", label: "#", num: true, fmt: (x) => num(x, 0), width: "40px" },
    { key: "side", label: t("Lado", "Side"), fmt: (x) => (x === "LONG" ? t("Compra", "Long") : t("Venda", "Short")), cls: (x) => (x === "LONG" ? "up" : "down") },
    { key: "entryDate", label: t("Data entrada", "Entry Date"), fmt: (x) => date(x) },
    { key: "entryPx", label: t("Preço entrada", "Entry Px"), num: true, fmt: (x) => n2(x) },
    { key: "exitDate", label: t("Data saída", "Exit Date"), fmt: (x, r) => (r.open ? `${t("aberta", "open")} ●` : date(x)) },
    { key: "exitPx", label: t("Preço saída", "Exit Px"), num: true, fmt: (x) => n2(x) },
    { key: "bars", label: t("Barras", "Bars"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
    { key: "gross", label: t("L&P bruto", "Gross P&L"), num: true, fmt: (x) => money(x, true), cls: (x) => signClass(x) },
    { key: "costs", label: t("Custos", "Costs"), num: true, fmt: (x) => money(x) },
    { key: "net", label: t("L&P líquido", "Net P&L"), num: true, fmt: (x) => money(x, true), cls: (x) => signClass(x) },
    { key: "pct", label: t("% L&P", "% P&L"), num: true, fmt: (x) => pctTxt(x, 2, true), cls: (x) => signClass(x) },
    { key: "mae", label: "MAE %", num: true, fmt: (x) => pctTxt(x, 2), headTitle: t("Pior variação contra a posição durante a operação", "Maximum adverse excursion during the trade") },
    { key: "mfe", label: "MFE %", num: true, fmt: (x) => pctTxt(x, 2), headTitle: t("Melhor variação a favor da posição durante a operação", "Maximum favourable excursion during the trade") },
    { key: "reason", label: t("Motivo", "Reason") },
  ];
  function drawTrades() {
    tradePage.querySelector(".bt-err")?.remove();
    if (!result) { fill(tradePage, el("div", { class: "bt-empty" }, t("Rode o back-test para ver as operações.", "Run the back-test to see the trades."))); return; }
    const count = (f: core.TradeFilter) => core.filterTrades(trades, f).length;
    const labels: Record<core.TradeFilter, string> = { ALL: t("Todas", "All"), LONG: t("Compradas", "Long"), SHORT: t("Vendidas", "Short"), WIN: t("Vencedoras", "Winners"), LOSS: t("Perdedoras", "Losers") };
    const rows = core.filterTrades(trades, tradeFilter);
    fill(tradePage,
      el("div", { class: "bt-filters" },
        ...core.TRADE_FILTERS.map((f) => el("button", { type: "button", class: `chip${tradeFilter === f ? " on" : ""}`, "aria-pressed": String(tradeFilter === f),
          onclick: () => { tradeFilter = f; drawTrades(); } }, `${labels[f]} (${count(f)})`)),
        el("span", { class: "bt-cbar-gap" }),
        el("span", { class: "bt-hint" }, t("Clique numa operação para vê-la no gráfico", "Click a trade to see it on the chart"))),
      rows.length ? el("div", { class: "bt-x" }, table(rows, tradeCols(), { sortable: true, onRow: (r) => focusTrade(r),
                                                                         rowClass: (r) => (focused && r.n === focused.n ? "bt-row-on" : "") }))
        : el("div", { class: "bt-empty" }, t("Nenhuma operação neste filtro.", "No trades in this filter.")));
  }
  const tradeExport = (): ExportData => {
    const cols = tradeCols();
    return { name: `bt_trades_${tk}`, header: cols.map((c) => c.label),
             rows: trades.map((r) => cols.map((c) => { const x = (r as any)[c.key]; return x == null ? "" : typeof x === "number" ? x : String(x); })) };
  };
  const metaLine = () => `${tk} BT · ${st.title || ""} · ${st.rules.map((r) => core.ruleText(r, "en")).join(` ${st.logic} `)}`;
  function exportXlsx() {
    const data = tradeExport();
    const statsRows = core.STAT_ROWS.map((row) => [L(row.label), ...core.STAT_SIDES.map((sd) => {
      const x = core.statValue(result?.stats, sd, row, core.tradeStats(trades));
      return x == null ? null : typeof x === "number" ? x : String(x);
    })]);
    const bytes = workbook([
      { name: t("Operações", "Trades"), meta: [metaLine()], header: data.header, rows: data.rows },
      { name: t("Estatísticas", "Statistics"), meta: [metaLine()], header: ["", t("Compra", "Long"), t("Venda", "Short"), "Total"], rows: statsRows },
    ]);
    const blob = new Blob([bytes as BlobPart], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
    const a = el("a", { href: URL.createObjectURL(blob), download: `bt_${tk}.xlsx` });
    document.body.append(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }

  // ---------------------------------------------------------------- 3) Scatter Plot
  function drawScatter() {
    scatterPage.querySelector(".bt-err")?.remove();
    const optBig = el("button", { type: "button", class: "btn primary", onclick: () => void optimize() }, t("Otimizar (1.000+ cenários)", "Optimize (1,000+ Scenarios)"));
    const points: any[] = Array.isArray(opt?.points) ? opt.points : [];
    if (!opt || !points.length) {
      fill(scatterPage, el("div", { class: "bt-empty bt-empty-opt" },
        el("div", {}, opt ? t("A otimização não devolveu cenários.", "The optimisation returned no scenarios.")
                          : t("Rode a otimização para ver os cenários: cada ponto é uma combinação de parâmetros das regras.", "Run the optimisation to see the scenarios: each dot is one combination of the rules' parameters.")),
        optBig));
      return;
    }
    const xa = core.axisById(xAxis) ?? core.X_AXES[0], ya = core.axisById(yAxis) ?? core.Y_AXES[0];
    const axSel = (axes: core.Axis[], cur: string, set: (id: string) => void) =>
      el("select", { class: "dark-select bt-sel", onchange: (e: Event) => set((e.target as HTMLSelectElement).value) },
        ...axes.map((a) => el("option", { value: a.id, selected: a.id === cur }, L(a.label))));
    const benches = core.namedSeries(opt.benchmarks);
    const best = opt.best ?? null;
    const fan = core.mcFan(opt.monte_carlo);
    const mc = opt.monte_carlo ?? {};
    const pLoss = core.mcProb(mc, "prob_loss", "p_loss", "prob_loss_pct", "p_loss_pct");
    const pBeat = core.mcProb(mc, "prob_beat_bh", "p_beat_bh", "prob_beat_bh_pct", "p_beat_bh_pct");
    fill(scatterPage,
      el("div", { class: "bt-sbar" },
        el("span", { class: "fa-lbl" }, t("Eixo X", "X axis")), axSel(core.X_AXES, xa.id, (id) => { xAxis = id; store.set("x", id); drawScatter(); }),
        el("span", { class: "fa-lbl" }, t("Eixo Y", "Y axis")), axSel(core.Y_AXES, ya.id, (id) => { yAxis = id; store.set("y", id); drawScatter(); }),
        el("span", { class: "bt-hint" }, t(`${num(opt.trials_run ?? points.length, 0)} cenários · objetivo ${opt.objective ?? st.objective} · ${num(opt.mc_scenarios ?? st.mcScenarios, 0)} trajetórias MC`,
                                          `${num(opt.trials_run ?? points.length, 0)} scenarios · objective ${opt.objective ?? st.objective} · ${num(opt.mc_scenarios ?? st.mcScenarios, 0)} MC paths`)),
        el("span", { class: "bt-cbar-gap" }), el("span", { class: "bt-hint" }, t("Clique num ponto para aplicar e rodar", "Click a dot to apply and run"))),
      scatterSvg(points, xa, ya, benches, best),
      el("div", { class: "bt-grid2" },
        el("section", { class: "bt-card" }, el("h4", {}, t("10 melhores estratégias", "Top-10 Ranked Strategies")), topTable(points, xa, ya)),
        el("section", { class: "bt-card" }, el("h4", {}, t("Comparação com os índices de referência", "Multi-Benchmark Comparison")), benchTable(best, benches))),
      el("section", { class: "bt-card" },
        el("h4", {}, t(`Monte Carlo · ${num(opt.mc_scenarios ?? st.mcScenarios, 0)} cenários`, `Monte Carlo · ${num(opt.mc_scenarios ?? st.mcScenarios, 0)} scenarios`)),
        el("div", { class: "bt-mc" },
          fan ? fanSvg(fan) : el("div", { class: "bt-hint" }, t("Sem leque de Monte Carlo nesta resposta.", "No Monte Carlo fan in this answer.")),
          el("div", { class: "bt-mc-k" },
            el("div", { class: "bt-mc-kpi" }, el("span", {}, "P(Loss)"), el("b", { class: pLoss != null && pLoss > 0.5 ? "down" : "" }, pLoss == null ? "—" : pctTxt(pLoss * 100, 1))),
            el("div", { class: "bt-mc-kpi" }, el("span", {}, t("P(bater C&M)", "P(Beat B&H)")), el("b", { class: pBeat != null && pBeat > 0.5 ? "up" : "" }, pBeat == null ? "—" : pctTxt(pBeat * 100, 1))))),
        el("div", { class: "bt-hists" },
          histSvg(core.mcHist(mc, "hist_return", "return_hist", "hist_total_return", "returns", "total_returns"), t("Distribuição do retorno %", "Return % distribution")),
          histSvg(core.mcHist(mc, "hist_mdd", "mdd_hist", "hist_max_dd", "max_dds", "max_drawdowns"), t("Distribuição da queda máx. %", "Max DD % distribution")))),
    );
  }

  const applyPoint = (p: any) => {
    st = core.applyPointParams(st, p);
    savedId = null;
    syncControls();
    renderInspector();
    toast(t(`Parâmetros aplicados: ${core.paramsText(p, lang())}`, `Parameters applied: ${core.paramsText(p, lang())}`), 2200);
    setTab(0);
    void run();
  };

  function scatterSvg(points: any[], xa: core.Axis, ya: core.Axis, benches: ReturnType<typeof core.namedSeries>, best: any): HTMLElement {
    const W = 760, H = 360, ml = 54, mr = 16, mt = 12, mb = 36;
    const pts = points.map((p) => ({ p, x: core.axisValue(p, xa), y: core.axisValue(p, ya) })).filter((q): q is { p: any; x: number; y: number } => q.x != null && q.y != null);
    const bpts = benches.map((b) => ({ id: b.id, name: b.name, x: core.axisValue(b.raw, xa), y: core.axisValue(b.raw, ya) })).filter((q): q is { id: string; name: string; x: number; y: number } => q.x != null && q.y != null);
    const [x0, x1] = core.extent([...pts.map((q) => q.x), ...bpts.map((q) => q.x)]);
    const [y0, y1] = core.extent([...pts.map((q) => q.y), ...bpts.map((q) => q.y)]);
    const X = core.linScale(x0, x1, ml, W - mr), Y = core.linScale(y0, y1, H - mb, mt);
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "bt-scatter", role: "img" });
    for (const tx of core.niceTicks(x0, x1, 8)) {
      svg.append(svgEl("line", { x1: X(tx), x2: X(tx), y1: mt, y2: H - mb, class: "bt-grid" }), svgEl("text", { x: X(tx), y: H - mb + 14, class: "bt-tick", "text-anchor": "middle" }, num(tx, Math.abs(tx) < 10 ? 1 : 0)));
    }
    for (const ty of core.niceTicks(y0, y1, 6)) {
      svg.append(svgEl("line", { x1: ml, x2: W - mr, y1: Y(ty), y2: Y(ty), class: ty === 0 ? "bt-zero" : "bt-grid" }), svgEl("text", { x: ml - 6, y: Y(ty) + 3, class: "bt-tick", "text-anchor": "end" }, num(ty, Math.abs(ty) < 10 ? 2 : 0)));
    }
    svg.append(svgEl("text", { x: (ml + W - mr) / 2, y: H - 4, class: "bt-axl", "text-anchor": "middle" }, L(xa.label)),
      svgEl("text", { x: 12, y: (mt + H - mb) / 2, class: "bt-axl", "text-anchor": "middle", transform: `rotate(-90 12 ${(mt + H - mb) / 2})` }, L(ya.label)));
    const front = core.paretoFrontier(pts, xa.better, ya.better);
    const frontSet = new Set(front);
    if (front.length > 1) svg.append(svgEl("polyline", { points: front.map((i) => `${X(pts[i].x)},${Y(pts[i].y)}`).join(" "), class: "bt-front" }));
    const tip = el("div", { class: "bt-tip", hidden: true });
    const wrap = el("div", { class: "bt-scatter-wrap" }, svg, tip);
    const show = (e: MouseEvent, lines: (string | HTMLElement)[]) => {
      const r = wrap.getBoundingClientRect();
      tip.replaceChildren(...lines.map((ln) => el("div", {}, ln)));
      tip.hidden = false;
      const left = e.clientX - r.left + 12, top = e.clientY - r.top + 12;
      tip.style.left = `${Math.min(left, r.width - 230)}px`;
      tip.style.top = `${Math.min(top, r.height - 90)}px`;
    };
    const bestKey = best ? JSON.stringify(best.params ?? best.rules ?? best.id ?? null) : null;
    const sh = core.axisById("sharpe")!, tr = core.axisById("total_return")!, dd = core.axisById("max_dd")!;
    pts.forEach((q, i) => {
      const isBest = bestKey != null && JSON.stringify(q.p.params ?? q.p.rules ?? q.p.id ?? null) === bestKey;
      const c = svgEl("circle", { cx: X(q.x), cy: Y(q.y), r: isBest ? 5.5 : frontSet.has(i) ? 3.6 : 2.6, class: `bt-dot${frontSet.has(i) ? " front" : ""}${isBest ? " best" : ""}`, tabindex: 0 });
      c.addEventListener("mousemove", (e) => show(e as MouseEvent, [
        el("b", {}, core.paramsText(q.p, lang()) || `#${i + 1}`),
        `${L(xa.label)} ${n2(q.x)} · ${L(ya.label)} ${n2(q.y)}`,
        `Sharpe ${n2(core.axisValue(q.p, sh))} · ${t("Ret.", "Ret.")} ${pctTxt(core.axisValue(q.p, tr), 1, true)} · DD ${pctTxt(core.axisValue(q.p, dd), 1)}`,
        isBest ? t("★ melhor pelo objetivo", "★ best by the objective") : frontSet.has(i) ? t("na fronteira eficiente", "on the efficient frontier") : "",
      ].filter(Boolean) as (string | HTMLElement)[]));
      c.addEventListener("mouseleave", () => { tip.hidden = true; });
      c.addEventListener("click", () => applyPoint(q.p));
      c.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") applyPoint(q.p); });
      svg.append(c);
    });
    for (const b of bpts) {
      const x = X(b.x), y = Y(b.y), s = 6;
      const d = svgEl("path", { d: `M${x} ${y - s}L${x + s} ${y}L${x} ${y + s}L${x - s} ${y}Z`, class: "bt-bench" });
      d.addEventListener("mousemove", (e) => show(e as MouseEvent, [el("b", {}, b.id === "BH" ? t("Compra e mantém", "Buy & Hold") : b.name), `${L(xa.label)} ${n2(b.x)} · ${L(ya.label)} ${n2(b.y)}`]));
      d.addEventListener("mouseleave", () => { tip.hidden = true; });
      svg.append(d, svgEl("text", { x: x + 8, y: y - 6, class: "bt-bench-t" }, b.id === "BH" ? "B&H" : b.id));
    }
    return wrap;
  }

  function topTable(points: any[], xa: core.Axis, ya: core.Axis): HTMLElement {
    const top = core.topPoints(points, ya, 10);
    const sh = core.axisById("sharpe")!, tr = core.axisById("total_return")!, dd = core.axisById("max_dd")!, nt = core.axisById("trades")!;
    return el("div", { class: "bt-x" }, el("table", { class: "bt-tbl" },
      el("thead", {}, el("tr", {}, ...["#", t("Parâmetros", "Parameters"), L(ya.label), L(xa.label), "Sharpe", t("Ret. %", "Ret. %"), "DD %", t("Oper.", "Trades")].map((h, i) => el("th", { class: i > 1 ? "num" : "" }, h)))),
      el("tbody", {}, ...top.map(({ p, v: y }, i) => el("tr", { class: "bt-click", title: t("Aplicar e rodar", "Apply and run"), onclick: () => applyPoint(p) },
        el("td", {}, String(i + 1)), el("td", { class: "bt-params" }, core.paramsText(p, lang())),
        el("td", { class: "num" }, n2(y)), el("td", { class: "num" }, n2(core.axisValue(p, xa))),
        el("td", { class: "num" }, n2(core.axisValue(p, sh))), el("td", { class: `num ${signClass(core.axisValue(p, tr))}` }, pctTxt(core.axisValue(p, tr), 1, true)),
        el("td", { class: "num down" }, pctTxt(core.axisValue(p, dd), 1)), el("td", { class: "num" }, n2(core.axisValue(p, nt), 0)))))));
  }

  function benchTable(best: any, benches: ReturnType<typeof core.namedSeries>): HTMLElement {
    const ax = ["total_return", "cagr", "sharpe", "sortino", "max_dd", "vol"].map((id) => core.axisById(id)!);
    const rows: { name: string; raw: any; cls?: string }[] = [
      ...(best ? [{ name: t("Melhor estratégia", "Best strategy"), raw: best, cls: "bt-best" }] : []),
      ...benches.map((b) => ({ name: b.id === "BH" ? t("Compra e mantém", "Buy & Hold") : b.name, raw: b.raw })),
    ];
    if (!rows.length) return el("div", { class: "bt-hint" }, t("Sem índices de referência nesta resposta.", "No benchmarks in this answer."));
    return el("div", { class: "bt-x" }, el("table", { class: "bt-tbl" },
      el("thead", {}, el("tr", {}, el("th", {}, ""), ...ax.map((a) => el("th", { class: "num" }, L(a.label))))),
      el("tbody", {}, ...rows.map((r) => el("tr", { class: r.cls ?? "" }, el("td", {}, r.name), ...ax.map((a) => {
        const x = core.axisValue(r.raw, a);
        return el("td", { class: `num ${a.id === "total_return" || a.id === "cagr" ? signClass(x) : ""}` }, a.id === "sharpe" || a.id === "sortino" ? n2(x) : pctTxt(x, 1, a.better === "high"));
      }))))));
  }

  function fanSvg(f: core.Fan): SVGSVGElement {
    const W = 560, H = 200, ml = 48, mr = 10, mt = 10, mb = 22;
    const [y0, y1] = core.extent([...f.p5, ...f.p95], 0.04);
    const X = core.linScale(f.x[0], f.x[f.x.length - 1], ml, W - mr), Y = core.linScale(y0, y1, H - mb, mt);
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "bt-fan", role: "img" });
    for (const ty of core.niceTicks(y0, y1, 5)) svg.append(svgEl("line", { x1: ml, x2: W - mr, y1: Y(ty), y2: Y(ty), class: "bt-grid" }), svgEl("text", { x: ml - 5, y: Y(ty) + 3, class: "bt-tick", "text-anchor": "end" }, num(ty, Math.abs(ty) < 10 ? 1 : 0)));
    const band = (lo: number[], hi: number[], cls: string) => svgEl("path", { class: cls,
      d: `M${f.x.map((x, i) => `${X(x)},${Y(hi[i])}`).join("L")}L${f.x.map((x, i) => `${X(x)},${Y(lo[i])}`).reverse().join("L")}Z` });
    svg.append(band(f.p5, f.p95, "bt-fan-o"), band(f.p25, f.p75, "bt-fan-i"),
      svgEl("polyline", { points: f.x.map((x, i) => `${X(x)},${Y(f.p50[i])}`).join(" "), class: "bt-fan-m" }));
    const last = f.x.length - 1;
    for (const [k, arr] of [["p95", f.p95], ["p50", f.p50], ["p5", f.p5]] as [string, number[]][])
      svg.append(svgEl("text", { x: W - mr - 2, y: Y(arr[last]) - 3, class: "bt-tick", "text-anchor": "end" }, `${k.toUpperCase()} ${num(arr[last], 1)}`));
    svg.append(svgEl("text", { x: ml, y: H - 6, class: "bt-tick" }, String(f.x[0])), svgEl("text", { x: W - mr, y: H - 6, class: "bt-tick", "text-anchor": "end" }, `${f.x[last]} ${t("barras", "bars")}`));
    return svg;
  }

  function histSvg(h: { edges: number[]; counts: number[] } | null, label: string): Element {
    if (!h) return el("div", { class: "bt-hint" }, `${label}: —`);
    const W = 320, H = 110, l = 6, r = 6, tp = 14, b = 18;
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "bt-hist" });
    const lo = h.edges[0], hi = h.edges[h.edges.length - 1];
    const X = core.linScale(lo, hi, l, W - r);
    const mx = Math.max(1, ...h.counts), bw = (W - l - r) / h.counts.length;
    h.counts.forEach((c, i) => {
      const bh = (c / mx) * (H - tp - b);
      const rect = svgEl("rect", { x: l + i * bw + 0.5, y: H - b - bh, width: Math.max(bw - 1, 1), height: bh, class: h.edges[i + 1] <= 0 ? "bt-hbar neg" : "bt-hbar" });
      rect.append(svgEl("title", {}, `${num(h.edges[i], 1)} – ${num(h.edges[i + 1], 1)}: ${c}`));
      svg.append(rect);
    });
    svg.append(svgEl("line", { x1: l, x2: W - r, y1: H - b, y2: H - b, class: "bt-grid" }),
      svgEl("text", { x: l, y: H - 5, class: "bt-tick" }, num(lo, 1)), svgEl("text", { x: W - r, y: H - 5, class: "bt-tick", "text-anchor": "end" }, num(hi, 1)),
      svgEl("text", { x: l, y: 10, class: "bt-axl" }, label));
    if (lo < 0 && hi > 0) svg.append(svgEl("line", { x1: X(0), x2: X(0), y1: tp, y2: H - b, class: "bt-zero" }));
    return svg;
  }

  // ---------------------------------------------------------------- inspector
  const saveNameIn = el("input", { class: "field sm bt-save-in", placeholder: t("Nome da estratégia", "Strategy name") }) as HTMLInputElement;

  function renderInspector() {
    const names = [t("Estatísticas", "Statistics"), t("Fatores", "Factors"), t("Ajustes", "Settings")];
    inspTabs.replaceChildren(...names.map((nm, i) => el("button", { type: "button", class: inspTab === i ? "on" : "", role: "tab", "aria-selected": String(inspTab === i),
      onclick: () => { inspTab = i; store.set("insp.tab", i); renderInspector(); } }, nm)));
    foldBtn.textContent = inspOpen ? "»" : "«";
    fill(inspBody, inspTab === 0 ? statsPane() : inspTab === 1 ? factorsPane() : settingsPane());
  }

  function statsPane(): HTMLElement {
    if (!result) return el("div", { class: "bt-hint" }, t("Rode o back-test para ver as estatísticas.", "Run the back-test to see the statistics."));
    const fb = core.tradeStats(trades);
    return el("div", { class: "bt-x" }, el("table", { class: "bt-tbl bt-stats" },
      el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", { class: "num" }, t("Compra", "Long")), el("th", { class: "num" }, t("Venda", "Short")), el("th", { class: "num" }, "Total"))),
      el("tbody", {}, ...core.STAT_ROWS.map((row) => el("tr", {}, el("td", {}, L(row.label)), ...core.STAT_SIDES.map((sd) => {
        const x = core.statValue(result.stats, sd, row, fb);
        const nx = typeof x === "number" ? x : x != null && Number.isFinite(Number(x)) ? Number(x) : null;
        const cls = row.key === "max_dd" ? "down" : row.sign ? signClass(nx) : "";
        return el("td", { class: `num ${cls}` }, fmtStat(x, row));
      }))))));
  }

  const numIn = (val: number | null, on: (x: number | null) => void, o: { step?: number; min?: number; max?: number; ph?: string; title?: string } = {}) => {
    const e = el("input", { type: "number", class: "field sm bt-num", value: val ?? "", step: o.step ?? "any", min: o.min, max: o.max, placeholder: o.ph ?? "", title: o.title }) as HTMLInputElement;
    e.addEventListener("change", () => { const x = e.value.trim() === "" ? null : Number(e.value); on(x != null && Number.isFinite(x) ? x : null); markDirty(); });
    return e;
  };
  const selIn = <T extends string>(val: T, opts: [T, string][], on: (x: T) => void, title?: string) =>
    el("select", { class: "dark-select bt-sel", title, onchange: (e: Event) => { on((e.target as HTMLSelectElement).value as T); markDirty(); } },
      ...opts.map(([k, lab]) => el("option", { value: k, selected: k === val }, lab)));
  const row = (label: string, ...ctl: (HTMLElement | string | null)[]) => el("div", { class: "bt-frow" }, el("span", { class: "bt-flab" }, label), el("span", { class: "bt-fctl" }, ...ctl));

  function factorsPane(): HTMLElement {
    const rules = st.rules.map((r, i) => {
      const spec = core.ruleSpec(r.type);
      const params = spec ? spec.params.map((p) => p.choices
        ? el("label", { class: "bt-param" }, L(p.label), selIn(String(r.params[p.key] ?? p.def).toUpperCase(), p.choices.map((c) => [c, c] as [string, string]), (x) => { r.params[p.key] = x; }))
        : p.text ? el("label", { class: "bt-param" }, L(p.label), el("input", { class: "field sm bt-txt", value: String(r.params[p.key] ?? p.def),
            onchange: (e: Event) => { r.params[p.key] = (e.target as HTMLInputElement).value.trim().toUpperCase() || String(p.def); markDirty(); } }))
        : el("label", { class: "bt-param" }, L(p.label), numIn(Number(r.params[p.key] ?? p.def), (x) => { r.params[p.key] = x ?? (p.def as number); }, { step: p.step, min: p.min, max: p.max })))
        : Object.entries(r.params).map(([k, val]) => el("label", { class: "bt-param" }, k,
            typeof val === "number" ? numIn(val, (x) => { r.params[k] = x ?? val; }) : el("input", { class: "field sm", value: val, onchange: (e: Event) => { r.params[k] = (e.target as HTMLInputElement).value; markDirty(); } })));
      return el("div", { class: "bt-rule" },
        el("div", { class: "bt-rule-h" },
          el("span", { class: "bt-rule-n" }, String(i + 1)),
          selIn(r.type, [...core.RULE_TYPES.map((x) => [x.type, L(x.label)] as [string, string]), ...(spec ? [] : [[r.type, r.type] as [string, string]])],
            (x) => { st.rules[i] = { ...core.newRule(x), id: r.id }; renderInspector(); }, spec ? L(spec.hint) : undefined),
          el("button", { type: "button", class: "btn sm ghost bt-x-btn", title: t("Remover a regra", "Remove the rule"), disabled: st.rules.length <= 1,
            onclick: () => { st.rules.splice(i, 1); markDirty(); renderInspector(); } }, "×")),
        el("div", { class: "bt-params-row" }, ...params),
        spec ? el("div", { class: "bt-rule-hint" }, L(spec.hint)) : null);
    });
    const addSel = el("select", { class: "dark-select bt-sel", onchange: (e: Event) => {
      const x = (e.target as HTMLSelectElement).value;
      if (!x) return;
      st.rules.push(core.newRule(x)); markDirty(); renderInspector();
    } }, el("option", { value: "" }, t("+ Adicionar regra…", "+ Add rule…")), ...core.RULE_TYPES.map((x) => el("option", { value: x.type }, L(x.label))));
    const subs = core.SUB_PANELS.map((sp) => {
      const on = st.subPanels.includes(sp.id);
      const cb = el("input", { type: "checkbox", checked: on, onchange: () => {
        st.subPanels = cb.checked ? [...st.subPanels, sp.id] : st.subPanels.filter((x) => x !== sp.id);
        if (cb.checked) { study = sp.id; drawChartBar(); paintStudy(); }
      } }) as HTMLInputElement;
      return el("label", { class: "bt-chk" }, cb, L(sp.label));
    });
    saveNameIn.value = saveNameIn.value || st.title;
    const save = el("button", { type: "button", class: "btn sm primary", onclick: () => void saveStrategy() }, t("Salvar", "Save"));
    const list = strategies.length ? strategies.map((s) => el("div", { class: `bt-strat${s.id === savedId ? " on" : ""}` },
      el("span", { class: "bt-strat-n", title: (s.rules ?? []).map((r: unknown, i: number) => core.normalizeRule(r, i)).filter(Boolean).map((r: core.BtRule | null) => core.ruleText(r!, lang())).join(` ${s.logic ?? "AND"} `) },
        s.name ?? s.id),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => loadStrategy(s) }, t("Carregar", "Load")),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => void deleteStrategy(s) }, t("Excluir", "Delete"))))
      : [el("div", { class: "bt-hint" }, t("Nenhuma estratégia salva.", "No saved strategies."))];
    const presetList = presets.length ? presets.map((p) => el("div", { class: `bt-strat${p.id === st.presetId ? " on" : ""}`, title: lang() === "pt" ? p.description_pt ?? p.description ?? "" : p.description ?? "" },
      el("span", { class: "bt-strat-n" }, lang() === "pt" && p.name_pt ? p.name_pt : p.name, p.category ? el("small", {}, ` · ${p.category}`) : ""),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => usePreset(p) }, t("Usar", "Use")))) : [];
    return el("div", { class: "bt-factors" },
      el("div", { class: "bt-sect" }, t("Regras", "Rules"),
        el("span", { class: "seg bt-logic" }, ...(["AND", "OR"] as core.Logic[]).map((lg) =>
          el("button", { type: "button", class: st.logic === lg ? "on" : "", title: lg === "AND" ? t("Todas as regras precisam concordar", "Every rule must agree") : t("Basta uma regra", "Any one rule is enough"),
            onclick: () => { st.logic = lg; markDirty(); renderInspector(); } }, lg === "AND" ? t("E", "AND") : t("OU", "OR"))))),
      ...rules, addSel,
      el("div", { class: "bt-sect" }, t("Painéis de estudo", "Study sub-panels")), el("div", { class: "bt-subs" }, ...subs),
      el("div", { class: "bt-sect" }, t("Estratégias salvas", "Saved strategies")),
      el("div", { class: "bt-save" }, saveNameIn, save), ...list,
      presetList.length ? el("div", { class: "bt-sect" }, t("Modelos", "Presets")) : null, ...presetList);
  }

  function settingsPane(): HTMLElement {
    const s = st.settings;
    const benchOn = (b: string) => st.benchmarks.includes(b);
    const benchChk = (b: string, label: string) => {
      const cb = el("input", { type: "checkbox", checked: benchOn(b), onchange: () => {
        st.benchmarks = cb.checked ? [...st.benchmarks, b] : st.benchmarks.filter((x) => x !== b); markDirty();
      } }) as HTMLInputElement;
      return el("label", { class: "bt-chk" }, cb, label);
    };
    const custom = st.benchmarks.filter((b) => !core.BENCH_CHOICES.includes(b));
    const addIn = el("input", { class: "field sm bt-bench-in", placeholder: t("+ ticker (Enter)", "+ ticker (Enter)") }) as HTMLInputElement;
    addIn.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const x = addIn.value.trim().toUpperCase();
      if (x && !st.benchmarks.includes(x)) { st.benchmarks.push(x); markDirty(); renderInspector(); }
    });
    return el("div", { class: "bt-settings" },
      el("div", { class: "bt-sect" }, t("Posição", "Position")),
      row(t("Capital", "Capital"), numIn(s.initial_capital, (x) => { s.initial_capital = x && x > 0 ? x : core.DEFAULT_SETTINGS.initial_capital; }, { step: 1000, min: 1 })),
      row(t("Lado", "Side"), selIn(s.side, [["LONG", t("Comprado", "Long")], ["SHORT", t("Vendido", "Short")], ["LS", t("Comprado e vendido", "Long/Short")]], (x) => { s.side = x; })),
      row(t("Dimensionamento", "Sizing"), selIn(s.sizing, [["PCT_EQUITY", t("% do patrimônio", "% of equity")], ["FIXED", t("Valor fixo", "Fixed amount")], ["VOL_TARGET", t("Vol-alvo", "Vol target")]], (x) => { s.sizing = x; renderInspector(); })),
      row(s.sizing === "FIXED" ? t("Valor por operação", "Amount per trade") : s.sizing === "VOL_TARGET" ? t("Teto (% do patrimônio)", "Cap (% of equity)") : t("% do patrimônio", "% of equity"),
        numIn(s.size_value, (x) => { s.size_value = x != null && x >= 0 ? x : s.size_value; }, { min: 0, step: s.sizing === "FIXED" ? 1000 : 5 })),
      s.sizing === "VOL_TARGET" ? row(t("Vol-alvo (% a.a.)", "Vol target (% p.a.)"), numIn(s.vol_target_pct, (x) => { s.vol_target_pct = x != null && x >= 0 ? x : s.vol_target_pct; }, { min: 0, step: 1 })) : null,
      row(t("Execução", "Execution"), selIn(s.exec, [["OPEN", t("Abertura t+1", "Open t+1")], ["CLOSE", t("Fechamento t+1", "Close t+1")]], (x) => { s.exec = x; })),
      el("div", { class: "bt-sect" }, t("Custos", "Costs")),
      row(t("Custo (bps)", "Cost (bps)"), numIn(s.cost_bps, (x) => { s.cost_bps = x ?? 0; }, { min: 0, step: 0.5 })),
      row(t("Derrapagem (bps)", "Slippage (bps)"), numIn(s.slip_bps, (x) => { s.slip_bps = x ?? 0; }, { min: 0, step: 0.5 })),
      row(t("Aluguel (% a.a.)", "Borrow (% p.a.)"), numIn(s.borrow_pa, (x) => { s.borrow_pa = x ?? 0; }, { min: 0, step: 0.1 })),
      el("div", { class: "bt-sect" }, t("Saídas de risco", "Risk exits")),
      row(t("Stop (%)", "Stop-Loss (%)"), numIn(s.stop_loss_pct, (x) => { s.stop_loss_pct = x && x > 0 ? x : null; }, { min: 0, step: 0.5, ph: t("desligado", "off") })),
      row(t("Alvo (%)", "Take-Profit (%)"), numIn(s.take_profit_pct, (x) => { s.take_profit_pct = x && x > 0 ? x : null; }, { min: 0, step: 0.5, ph: t("desligado", "off") })),
      row(t("Stop móvel (%)", "Trailing Stop (%)"), numIn(s.trailing_stop_pct, (x) => { s.trailing_stop_pct = x && x > 0 ? x : null; }, { min: 0, step: 0.5, ph: t("desligado", "off") })),
      row(t("Prazo máx. (barras)", "Max Hold (bars)"), numIn(s.max_hold_bars, (x) => { s.max_hold_bars = x && x > 0 ? Math.round(x) : null; }, { min: 0, step: 1, ph: t("desligado", "off") })),
      el("div", { class: "bt-sect" }, t("Índices de referência", "Benchmarks")),
      el("div", { class: "bt-subs" }, benchChk("BH", t("Compra e mantém", "Buy & Hold")), benchChk("SPY.US", "SPY.US"), benchChk("IBOV.IDX", "IBOV.IDX"), benchChk("CDI.IDX", "CDI.IDX"),
        ...custom.map((b) => benchChk(b, b))),
      addIn,
      el("div", { class: "bt-sect" }, t("Otimização", "Optimization")),
      row(t("Objetivo", "Objective"), selIn(st.objective, core.OBJECTIVES.map((o) => [o.id, L(o.label)] as [string, string]), (x) => { st.objective = x; })),
      row(t("Combinações", "Trials"), selIn(String(st.maxTrials), core.TRIAL_CHOICES.map((n) => [String(n), num(n, 0)] as [string, string]), (x) => { st.maxTrials = Number(x); })),
      row("Monte Carlo", selIn(String(st.mcScenarios), core.MC_CHOICES.map((n) => [String(n), num(n, 0)] as [string, string]), (x) => { st.mcScenarios = Number(x); })),
      el("div", { class: "bt-hint" }, t("As mudanças valem no próximo Rodar / Otimizar.", "Changes apply on the next Run / Optimize.")));
  }

  // ---------------------------------------------------------------- saved strategies
  async function saveStrategy() {
    const name = saveNameIn.value.trim() || st.title.trim();
    if (!name) { saveNameIn.focus(); toast(t("Dê um nome à estratégia", "Name the strategy"), 1800); return; }
    try {
      const r = await post("/api/bt/strategies", { action: "save", strategy: core.strategyOf(st, name, savedId ?? undefined) }, {}, { signal: v.signal });
      strategies = Array.isArray(r?.items) ? r.items : strategies;
      savedId = strategies.find((s) => s.name === name)?.id ?? savedId;
      st.title = st.title || name;
      syncControls();
      renderInspector();
      toast(t(`Estratégia "${name}" salva`, `Strategy "${name}" saved`), 1800);
    } catch (e) {
      if ((e as Error)?.name !== "AbortError") toast(t(`Não foi possível salvar: ${(e as Error)?.message ?? e}`, `Could not save: ${(e as Error)?.message ?? e}`));
    }
  }
  async function deleteStrategy(s: any) {
    try {
      const r = await post("/api/bt/strategies", { action: "delete", id: s.id }, {}, { signal: v.signal });
      strategies = Array.isArray(r?.items) ? r.items : strategies.filter((x) => x.id !== s.id);
      if (savedId === s.id) savedId = null;
      renderInspector();
    } catch (e) {
      if ((e as Error)?.name !== "AbortError") toast(t(`Não foi possível excluir: ${(e as Error)?.message ?? e}`, `Could not delete: ${(e as Error)?.message ?? e}`));
    }
  }
  function applySavedStrategy(s: any) {
    st = core.applyPreset(st, { id: "", name: s.name ?? "", rules: s.rules, logic: s.logic, settings: s.settings, sub_panels: s.sub_panels });
    st.presetId = null;
    if (Array.isArray(s.benchmarks)) st.benchmarks = s.benchmarks.map(String);
    if (s.freq === "W" || s.freq === "D") st.freq = s.freq;
    savedId = s.id ?? null;
    saveNameIn.value = s.name ?? "";
    study = st.subPanels[0] ?? study;
  }
  function loadStrategy(s: any) {
    const savedTk = typeof s?.ticker === "string" ? s.ticker.trim().toUpperCase() : "";
    if (savedTk && savedTk !== tk.toUpperCase()) {
      v.run(`${savedTk} BT${s?.id ? ` SAVED=${s.id}` : ""}`);
      return;
    }
    applySavedStrategy(s);
    syncControls();
    renderInspector();
    void run();
  }

  // ---------------------------------------------------------------- exports
  function rbtCommand(): string {
    const ma = st.rules.find((r) => r.type === "sma_cross");
    const pma = st.rules.find((r) => r.type === "price_vs_ma");
    const tails = [ma ? `MA=${ma.params.fast}/${ma.params.slow}` : "", pma ? `PMA=${pma.params.period}` : "", st.settings.side === "LS" ? "LS" : "",
                   st.settings.exec === "CLOSE" ? "CLOSE" : "", `COST=${st.settings.cost_bps}`, `SLIP=${st.settings.slip_bps}`].filter(Boolean);
    return `${tk} RBT ${tails.join(" ")}`.trim();
  }

  /** What the presentation export captures: the stage (KPI strip and the three chart panes), the rules as subtitle, the
   *  headline figures as notes and the Long | Short | Total statistics as the slide table. */
  function slideSpec(): SlideInput {
    const fb = core.tradeStats(trades);
    const val = (k: string, sd: core.SideKey = "total") => {
      const r = core.STAT_ROWS.find((x) => x.key === k)!;
      return fmtStat(core.statValue(result?.stats, sd, r, fb), r);
    };
    const period = result?.period;
    const from = period?.start ?? period?.from, to = period?.end ?? period?.to;
    return {
      root: stage,
      title: applied.title || result?.title || `${tk} · ${t("Backtest", "Backtest")}`,
      subtitle: `${tk} · ${applied.rules.map((r) => core.ruleText(r, lang())).join(` ${applied.logic} `)}${from && to ? ` · ${date(from)} → ${date(to)}` : ""}`,
      badge: result?.fixture ? "FIXTURE" : "BT",
      source: result?.source ?? "bt_engine",
      annotations: [
        `${t("Retorno total", "Total return")} ${val("total_return")} · Sharpe ${val("sharpe")} · Sortino ${val("sortino")}`,
        `${t("Queda máx.", "Max DD")} ${val("max_dd")} · Calmar ${val("calmar")} · ${t("Fator de lucro", "Profit factor")} ${val("profit_factor")}`,
        `${t("Operações", "Trades")} ${val("trades")} · ${t("% Vencedoras", "Win %")} ${val("pct_winning")} · ${t("Custos", "Costs")} ${val("total_costs")}`,
      ],
      table: {
        headers: ["", t("Compra", "Long"), t("Venda", "Short"), "Total"],
        rows: core.STAT_ROWS.slice(0, 20).map((r) => [L(r.label), ...core.STAT_SIDES.map((sd) => fmtStat(core.statValue(result?.stats, sd, r, fb), r))]),
      },
    };
  }
  async function presentation(mode: "open" | "add") {
    if (tab !== 0) setTab(0);
    const mod = await loadPresent();
    const fn = mode === "open" ? mod?.openPresentationExport : mod?.addSlideToDeck;
    if (!fn) { toast(t("Exportação de apresentação indisponível nesta versão.", "Presentation export is not available in this build."), 2600); return; }
    try {
      await (mode === "open" ? mod!.openPresentationExport!(v, slideSpec()) : mod!.addSlideToDeck!(slideSpec()));
      if (mode === "add") toast(t("Slide adicionado ao deck", "Slide added to the deck"), 1800);
    } catch (e) {
      toast(t(`Falha na apresentação: ${(e as Error)?.message ?? e}`, `Presentation failed: ${(e as Error)?.message ?? e}`));
    }
  }

  // ---------------------------------------------------------------- start
  syncControls();
  toggleInspector(inspOpen);
  renderInspector();
  drawKpis();
  setTab(0);
  v.tabMenu?.(() => [...editMenu(), ...actionsMenu()]);

  const presetsP = api("/api/bt/presets", { signal: v.signal }).then((r: any) => { presets = Array.isArray(r?.presets) ? r.presets : []; }).catch(() => { presets = []; });
  const stratP = api("/api/bt/strategies", { signal: v.signal }).then((r: any) => { strategies = Array.isArray(r?.items) ? r.items : []; if (inspTab === 1) renderInspector(); }).catch(() => {});
  if (parsed.savedTail) {
    await stratP;
    const saved = strategies.find((x) => String(x?.id ?? "").toLowerCase() === parsed.savedTail!.toLowerCase());
    if (saved) applySavedStrategy(saved);
    else toast(t(`Estratégia "${parsed.savedTail}" não encontrada`, `Strategy "${parsed.savedTail}" not found`), 2400);
    if (parsed.explicitSide) st.settings.side = parsed.explicitSide;
  } else if (parsed.presetTail) {
    await presetsP;
    const p = presets.find((x) => x.id.toLowerCase() === parsed.presetTail);
    if (p) st = core.applyPreset(st, p, lang());
    else toast(t(`Modelo "${parsed.presetTail}" não encontrado`, `Preset "${parsed.presetTail}" not found`), 2400);
    if (parsed.explicitSide) st.settings.side = parsed.explicitSide;
    study = st.subPanels[0] ?? study;
  } else {
    void presetsP.then(() => syncControls());
  }
  syncControls();
  renderInspector();
  await run();
  if (st.autoOptimize && result) await optimize();
}
