// OBT (model-priced option back-test), HIVG (implied vs realised vol), SI (short interest / securities lending),
// RELS (related securities / capital structure) and DEB (debentures, CRI/CRA trades).
import { LineSeries, type IChartApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";

// Panel-local styles (styles.css is shared; keep it untouched).
function ensureStyle() {
  if (document.getElementById("drv-style")) return;
  document.head.append(el("style", { id: "drv-style" },
    ".drv-warn { margin: 6px; padding: 4px 8px; border-left: 3px solid var(--accent); color: var(--text-primary); font-size: 12px; }" +
    ".drv-tool input { width: 58px; } .drv-tool label { display: inline-flex; gap: 3px; align-items: center; color: var(--label); font-size: 11px; }" +
    "table.grid tr.drv-open td { color: var(--text-muted); font-style: italic; }" +
    "table.grid tr.drv-total td { font-weight: 600; background: var(--bg-raised); }" +
    "table.grid td.drv-no { color: var(--text-muted); }" +
    ".drv-split { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 0 8px; align-items: start; }"));
}

const signed = (x: number | null | undefined, d = 1) => (x == null ? null : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const p = (x: number | null | undefined, d = 1) => (x == null ? null : pct(x, d));
const chip = (label: string, val: string | null, cls = "", title?: string) =>
  el("span", { class: `covchip ${cls}`, title }, `${label} `, el("b", {}, val ?? "—"));
const PCT_FMT = { type: "custom" as const, formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 };
const BLUE = "#4da6ff", AMBER = "#ffb000";

/** Chart area of a given height with a legend line; returns the box for makeChart. */
function chartArea(height: number, legend: (Node | string | null)[]) {
  const box = el("div", { class: "chart-box" });
  const area = el("div", { style: { position: "relative", height: `${height}px` } },
    el("div", { class: "chart-wrap" }, el("div", { class: "chart-legend" }, ...legend), box));
  return { area, box };
}
const pts = (dates: string[], vals: (number | null)[], k = 1, off = 0) =>
  dates.flatMap((d, i) => (vals[i] == null ? [] : [{ time: d as Time, value: (vals[i]! - off) * k }]));
const line = (chart: IChartApi, color: string, width = 2, style = 0, extra: Record<string, any> = {}) =>
  chart.addSeries(LineSeries, { color, lineWidth: width as 1 | 2 | 3 | 4, lineStyle: style, priceLineVisible: false, priceFormat: PCT_FMT, ...extra });
const legendItem = (color: string, text: string) => el("span", { style: { color, marginRight: "10px" } }, `■ ${text}`);

// ------------------------------------------------------------------ OBT
const STRATS: [tail: string, api: string, pt: string, en: string][] = [
  ["CC", "covered_call", "Venda coberta", "Covered call"],
  ["PP", "protective_put", "Put de proteção", "Protective put"],
  ["SP", "short_put", "Venda de put (caixa)", "Cash-secured put"],
  ["STRADDLE", "straddle", "Straddle comprado", "Long straddle"],
];
const OBT_PERIODS = ["1Y", "2Y", "3Y", "5Y", "10Y", "MAX"];

register({
  name: "OBT",
  title: ["Back-test de opções (modelo)", "Option back-test (model)"],
  needsSecurity: true,
  aliases: ["OVME"],
  tails: [...STRATS.map((s) => s[0]), ...OBT_PERIODS, "IV", "HV"],
  usage: "<TICKER> OBT [CC|PP|SP|STRADDLE] [1Y|2Y|3Y|5Y|10Y|MAX] [HV|IV]",
  examples: ["PETR4 OBT CC", "VALE3 OBT SP 3Y", "AAPL US OBT CC IV", "BOVA11 OBT STRADDLE 2Y"],
  help: [
    "Back-test de estratégias simples com opções rolando todo mês: venda coberta (CC), put de proteção (PP), venda de put coberta por caixa (SP) e straddle comprado. ATENÇÃO: não há cotações históricas gratuitas de opções, então todo prêmio é PRECIFICADO PELO MODELO — Black-Scholes europeu do OPT (T = dias úteis/252, r = CDI na B3 ou T-bill de 3 meses nos EUA) com uma única volatilidade para todos os strikes, sem bid/ask. Volatilidade: HV = realizada dos últimos N pregões (× multiplicador + pontos de vol) ou IV = histórico de volatilidade implícita quando existe (índices da Cboe como VIX/VXAPL; retratos ATM da B3 do HIVG), caindo para a realizada nos dias sem IV. Vencimentos mensais pela regra da 3ª sexta-feira; liquidação pelo valor intrínseco; nas estratégias com ação a posição volta a 100% do patrimônio a cada rolagem (sem alavancagem). Custos em bps do nocional por negociação. Preços ajustados por proventos (equivale a opções protegidas contra dividendos). Mostra a curva de patrimônio contra comprar e manter e o caixa, estatísticas e a tabela de rolagens.",
    "Back-test of simple option strategies rolled monthly: covered call (CC), protective put (PP), cash-secured short put (SP) and long straddle. NOTE: there are no free historical option quotes, so every premium is MODEL-PRICED — OPT's European Black-Scholes (T = business days/252, r = CDI in Brazil or the 3-month T-bill in the US) with a single volatility for all strikes and no bid/ask. Volatility: HV = realised over the last N sessions (× multiplier + vol points) or IV = an implied-vol history where one exists (Cboe indices such as VIX/VXAPL; HIVG's B3 ATM snapshots), falling back to realised on days without IV. Monthly expiries on the third-Friday rule; settlement at intrinsic value; strategies with stock are reset to 100% of NAV at each roll (no leverage). Costs in bps of notional per trade. Dividend-adjusted prices (equivalent to dividend-protected options). Shows the NAV curve against buy-and-hold and cash, statistics and the roll table.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const strat = STRATS.find((s) => tails.includes(s[0])) ?? STRATS[0];
    const period = tails.find((x) => OBT_PERIODS.includes(x)) ?? "5Y";
    const vol = tails.includes("IV") ? "iv" : "hv";
    const keep = (drop: string[], add: string) => v.retail([...tails.filter((x) => !drop.includes(x)), add]);
    const numIn = (val: string, title: string, step = "0.5") =>
      el("input", { type: "number", step, value: val, title, onkeydown: (e: KeyboardEvent) => e.key === "Enter" && load() }) as HTMLInputElement;
    const otmIn = numIn(strat[1] === "straddle" ? "0" : "5", t("Distância do strike ao preço à vista, % (fora do dinheiro)", "Strike distance from spot, % (out of the money)"));
    const winIn = numIn("21", t("Janela da vol. realizada (pregões)", "Realised-vol window (sessions)"), "1");
    const addIn = numIn("0", t("Pontos de vol somados à vol. usada (ex.: 2 = +2 p.p.)", "Vol points added to the vol used (e.g. 2 = +2 pts)"));
    const costIn = numIn("10", t("Custo por negociação, bps do nocional", "Cost per trade, bps of notional"), "1");
    const rIn = el("input", { type: "number", step: "0.01", placeholder: "CDI", title: t("Taxa livre de risco % a.a. (vazio = série histórica)", "Risk-free % p.a. (empty = historical series)"),
                              onkeydown: (e: KeyboardEvent) => e.key === "Enter" && load() }) as HTMLInputElement;
    const lab = (txt: string, input: HTMLElement) => el("label", {}, txt, input);
    v.tool.replaceChildren(el("span", { class: "chips drv-tool" },
      ...STRATS.map((s) => el("button", { class: `chip ${s === strat ? "on" : ""}`, onclick: () => keep(STRATS.map((x) => x[0]), s[0]), title: t(s[2], s[3]) }, s[0])),
      el("span", { style: { width: "6px" } }),
      ...OBT_PERIODS.map((x) => el("button", { class: `chip ${x === period ? "on" : ""}`, onclick: () => keep(OBT_PERIODS, x) }, x)),
      el("span", { style: { width: "6px" } }),
      el("button", { class: `chip ${vol === "hv" ? "on" : ""}`, onclick: () => keep(["IV", "HV"], "HV"), title: t("Volatilidade realizada", "Realised volatility") }, "HV"),
      el("button", { class: `chip ${vol === "iv" ? "on" : ""}`, onclick: () => keep(["IV", "HV"], "IV"), title: t("Histórico de vol. implícita (Cboe / HIVG)", "Implied-vol history (Cboe / HIVG)") }, "IV"),
      lab("OTM %", otmIn), lab(t("janela", "window"), winIn), lab("+vol", addIn), lab(t("custo bps", "cost bps"), costIn), lab("r %", rIn),
      el("button", { class: "btn", onclick: () => load() }, t("Rodar", "Run"))));

    async function load() {
      loading(v, t("preços + modelo Black-Scholes", "prices + Black-Scholes model"));
      try {
        const d = await api(`/api/obt/${v.ctx.security}?${qs({
          strategy: strat[1], period, vol, otm: Number(otmIn.value) / 100, window: winIn.value, voladd: Number(addIn.value) / 100,
          cost_bps: costIn.value, r: rIn.value ? Number(rIn.value) / 100 : undefined })}`, { signal: v.signal });
        renderObt(v, d);
      } catch (e) {
        showError(v, e);
      }
    }
    await load();
  },
});

function renderObt(v: View, d: any) {
  const s = d.stats, st = s.strategy ?? {}, bh = s.bench ?? {}, ro = s.rolls ?? {};
  const label = t(d.label, d.label_en);
  const { area, box } = chartArea(300, [legendItem(cssVar("--chart-line"), `${label} ${signed(st.total) ?? "—"}`),
    legendItem(BLUE, `${t("Comprar e manter", "Buy & hold")} ${signed(bh.total) ?? "—"}`),
    legendItem(AMBER, `${t("Caixa", "Cash")} ${signed(s.cash?.total) ?? "—"}`)]);
  const statCols: Col<any>[] = [
    { key: "name", label: "" },
    { key: "total", label: t("Retorno", "Return"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    { key: "cagr", label: t("a.a.", "p.a."), num: true, fmt: (x) => signed(x) },
    { key: "vol", label: t("Vol. anual", "Ann. vol"), num: true, fmt: (x) => p(x) },
    { key: "sharpe", label: "Sharpe", num: true, fmt: (x) => (x == null ? null : num(x, 2)), headTitle: t("(retorno a.a. − caixa a.a.) ÷ vol", "(CAGR − cash CAGR) ÷ vol") },
    { key: "max_drawdown", label: t("Queda máx.", "Max DD"), num: true, fmt: (x) => p(x), cls: () => "down" },
  ];
  const statRows = [{ name: label, ...st }, { name: t("Comprar e manter (ajustado)", "Buy & hold (adjusted)"), ...bh },
    { name: t(`Caixa (${d.rate_source || "r"})`, `Cash (${d.rate_source || "r"})`), ...s.cash }];
  const rolls: any[] = [...(d.rolls ?? [])].reverse();
  const rollCols: Col<any>[] = [
    { key: "start", label: t("Abertura", "Open"), fmt: (x) => date(x) },
    { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x) => date(x) },
    { key: "du", label: "DU", num: true },
    { key: "spot", label: t("À vista", "Spot"), num: true, fmt: (x) => num(x, 2), headTitle: t("Preço ajustado na abertura", "Adjusted price at open") },
    { key: "strikes", label: "Strike", num: true, raw: (r) => r.strikes?.[0], fmt: (x) => (x?.length ? x.map((k: number) => num(k, 2)).join(" / ") : null) },
    { key: "sigma", label: "σ", num: true, fmt: (x) => p(x), headTitle: t("Volatilidade usada no preço", "Volatility used for pricing") },
    { key: "rate", label: "r", num: true, fmt: (x) => p(x, 2) },
    { key: "premium_pct", label: t("Prêmio % PL", "Prem. % NAV"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x),
      headTitle: t("Prêmio recebido (+) ou pago (−) sobre o patrimônio", "Premium received (+) or paid (−) over NAV") },
    { key: "spot_end", label: t("No venc.", "At exp."), num: true, fmt: (x) => num(x, 2) },
    { key: "underlying_ret", label: t("Ativo", "Underlying"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    { key: "option_pnl", label: t("Opção % PL", "Option % NAV"), num: true, raw: (r) => (r.option_pnl == null ? null : r.option_pnl / r.nav_start),
      fmt: (_, r) => (r.option_pnl == null ? null : signed(r.option_pnl / r.nav_start, 2)), cls: (_, r) => signClass(r.option_pnl) },
    { key: "ret", label: t("Rolagem", "Roll"), num: true, fmt: (x) => signed(x), heat: true },
    { key: "itm", label: "ITM", fmt: (x) => (x == null ? t("aberta", "open") : x ? t("sim", "yes") : t("não", "no")) },
  ];
  fill(v.body,
    el("div", { class: "drv-warn" }, el("b", {}, t("Precificado por modelo. ", "Model-priced. ")),
      t("Sem cotações históricas de opções: prêmios por Black-Scholes com a volatilidade indicada; resultados não são negócios reais.",
        "No historical option quotes: premiums from Black-Scholes with the stated volatility; results are not real trades.")),
    el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip(label, signed(st.cagr), signClass(st.cagr), t("Retorno anualizado", "Annualised return")),
      chip(t("Comprar e manter", "Buy & hold"), signed(bh.cagr), signClass(bh.cagr)),
      chip("Sharpe", st.sharpe == null ? null : num(st.sharpe, 2)),
      chip(t("Queda máx.", "Max DD"), p(st.max_drawdown), "down"),
      chip(t("Rolagens", "Rolls"), ro.n == null ? null : String(ro.n)),
      chip("ITM", p(ro.itm, 0), "", t("Rolagens que venceram dentro do dinheiro", "Rolls that expired in the money")),
      chip(t("Prêmio médio", "Avg premium"), signed(ro.avg_premium_pct, 2)),
      chip(t("σ média", "Avg σ"), p(ro.avg_sigma)),
      chip(t("Vol.", "Vol"), d.vol_source),
      d.iv_fallback_days ? chip(t("dias sem IV (usou HV)", "days without IV (used HV)"), String(d.iv_fallback_days)) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    area,
    table(statRows, statCols),
    el("div", { class: "sect" }, t("Rolagens (mais recente primeiro)", "Rolls (latest first)")),
    table(rolls, rollCols, { rowClass: (r) => (r.open ? "drv-open" : "") }),
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  const chart = makeChart(v, box);
  line(chart, cssVar("--chart-line")).setData(pts(d.dates, d.nav, 1, 100));
  line(chart, BLUE, 1).setData(pts(d.dates, d.bench, 1, 100));
  line(chart, AMBER, 1, 2).setData(pts(d.dates, d.cash, 1, 100));
  chart.timeScale().fitContent();
  v.subtitle(`${d.ticker} · ${label}`);
  v.setExport(() => tableExport(`obt_${d.ticker}_${d.strategy}_${d.params.period}`, d.rolls ?? [], rollCols));
  v.status({ source: d.source, base: t(`modelo BS · DU/252 · r: ${d.rate_source} · σ: ${d.vol_source}`, `BS model · DU/252 · r: ${d.rate_source} · σ: ${d.vol_source}`),
             badge: "manual", badgeText: t("modelo", "model") });
}

// ------------------------------------------------------------------ HIVG
const IV_INDICES = ["VIX", "VIX9D", "VIX3M", "VVIX", "VXN", "RVX", "VXD", "VXEWZ", "VXEEM", "VXEFA", "VXFXI", "OVX", "GVZ", "VXSLV",
  "VXGDX", "VXAPL", "VXAZN", "VXGOG", "VXGS", "VXIBM"];
const IV_PERIODS = ["1Y", "2Y", "5Y", "10Y", "MAX"];

register({
  name: "HIVG",
  title: ["Volatilidade implícita × realizada", "Implied vs realised volatility"],
  needsSecurity: true,
  tails: [...IV_PERIODS, ...IV_INDICES, "RV63"],
  usage: "<TICKER> HIVG [1Y|2Y|5Y|10Y|MAX] [RV63] · <ÍNDICE> HIVG (VIX, VXEWZ, VXAPL…)",
  examples: ["VIX HIVG", "VXEWZ HIVG", "PETR4 HIVG", "AAPL US HIVG"],
  help: [
    "Histórico de volatilidade implícita (IV) contra a realizada (RV, desvio-padrão dos retornos diários × √252, preços ajustados), com percentil (fração do período abaixo do valor atual), IV rank ((atual − mín) ÷ (máx − mín)), IV − RV e o prêmio médio de volatilidade (IV de cada dia menos a RV que se realizou nos 21 pregões seguintes). Índices: VIX e família da Cboe (diário desde 1990 para o VIX), incluindo VXEWZ — IV de 30 dias do ETF EWZ em dólares, a única série longa e gratuita para o Brasil — e VIX de ações (VXAPL, VXAZN, VXGOG, VXGS, VXIBM). Ativos dos EUA mapeados mostram o índice correspondente (AAPL → VXAPL, SPY → VIX). Ações da B3: não há arquivo gratuito de IV; a série é construída aqui com um retrato diário da IV no dinheiro (cadeia brapi Pro + Black-Scholes próprio, interpolada para 21 DU) gravado no banco local a partir do primeiro uso — 'Retrato agora' grava o pregão atual e 'Backfill' reconstrói pontos semanais pelas cadeias passadas da brapi Pro (token pago). VXEWZ aparece como referência de nível.",
    "Implied volatility (IV) history against realised (RV, stdev of daily returns × √252, adjusted prices), with percentile (share of the period below the current value), IV rank ((current − min) ÷ (max − min)), IV − RV and the average volatility premium (each day's IV minus the RV realised over the next 21 sessions). Indices: Cboe's VIX family (daily since 1990 for VIX), including VXEWZ — 30-day IV of the EWZ ETF in dollars, the only long free series for Brazil — and stock VIXes (VXAPL, VXAZN, VXGOG, VXGS, VXIBM). Mapped US securities show their index (AAPL → VXAPL, SPY → VIX). B3 stocks: there is no free IV archive; the series is built here from a daily at-the-money IV snapshot (brapi Pro chain + in-house Black-Scholes, interpolated to 21 business days) stored locally from first use — 'Snapshot now' records the current session and 'Backfill' rebuilds weekly points from brapi Pro's past chains (paid token). VXEWZ is shown as a level reference.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const sec = v.ctx.security!;
    const idx = tails.find((x) => IV_INDICES.includes(x)) ?? (IV_INDICES.includes(sec) ? sec : undefined);
    const period = tails.find((x) => IV_PERIODS.includes(x)) ?? (idx ? "5Y" : "1Y");
    const rv = tails.includes("RV63") ? 63 : 21;
    const b3 = !idx && !/\.(US|CRYPTO)$/.test(sec);
    const idxSel = el("select", { title: t("Ver um índice de volatilidade da Cboe", "Show a Cboe volatility index"),
      onchange: (e: Event) => {
        const x = (e.target as HTMLSelectElement).value;
        v.retail([...tails.filter((y) => !IV_INDICES.includes(y)), ...(x ? [x] : [])]);
      } },
      el("option", { value: "" }, idx ? t("← voltar ao ativo", "← back to security") : t("índice…", "index…")),
      ...IV_INDICES.map((x) => el("option", { value: x, selected: x === idx }, x))) as HTMLSelectElement;
    const go = async (extra: Record<string, string>, msg: string) => {
      loading(v, msg);
      try {
        if (extra.backfill) {
          const r = await api(`/api/hivg/${sec}/backfill?${qs({ weeks: extra.backfill })}`, { signal: v.signal });
          if (r.errors?.length) console.warn("HIVG backfill", r.errors);
        }
        await load(extra.snapshot ? { snapshot: "1" } : {});
      } catch (e) {
        showError(v, e);
      }
    };
    v.tool.replaceChildren(el("span", { class: "chips" },
      ...IV_PERIODS.map((x) => el("button", { class: `chip ${x === period ? "on" : ""}`, onclick: () => v.retail([...tails.filter((y) => !IV_PERIODS.includes(y)), x]) }, x)),
      el("span", { style: { width: "6px" } }),
      el("button", { class: `chip ${rv === 21 ? "on" : ""}`, onclick: () => v.retail(tails.filter((y) => y !== "RV63")), title: t("RV de 21 pregões", "21-session RV") }, "RV21"),
      el("button", { class: `chip ${rv === 63 ? "on" : ""}`, onclick: () => v.retail([...tails.filter((y) => y !== "RV63"), "RV63"]), title: t("RV de 63 pregões", "63-session RV") }, "RV63"),
      el("span", { style: { width: "6px" } }), idxSel,
      b3 ? el("button", { class: "btn", onclick: () => go({ snapshot: "1" }, "brapi Pro"), title: t("Grava a IV no dinheiro do pregão atual", "Records the current session's ATM IV") },
        t("Retrato agora", "Snapshot now")) : null,
      b3 ? el("button", { class: "btn", onclick: () => go({ backfill: "26" }, t("cadeias passadas da brapi Pro (26 semanas)", "brapi Pro past chains (26 weeks)")),
        title: t("Reconstrói 26 pontos semanais pelas cadeias passadas da brapi Pro (1 requisição por pregão; token pago)",
                 "Rebuilds 26 weekly points from brapi Pro past chains (1 request per session; paid token)") }, "Backfill 26s") : null));

    async function load(extra: Record<string, string> = {}) {
      const d = idx ? await api(`/api/hivg?${qs({ index: idx, period, rv })}`, { signal: v.signal })
        : await api(`/api/hivg/${sec}?${qs({ period, rv, ...extra })}`, { signal: v.signal });
      renderHivg(v, d);
    }
    loading(v, idx ? "Cboe" : b3 ? t("banco local + brapi", "local store + brapi") : "Cboe");
    try {
      await load();
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderHivg(v: View, d: any) {
  const s = d.stats ?? {};
  const name = d.kind === "b3" ? `${d.ticker} — ${t("IV no dinheiro 21 DU (retratos locais)", "ATM IV 21 DU (local snapshots)")}`
    : `${d.index} — ${t(d.label, d.label_en)}`;
  const legend = [legendItem(cssVar("--chart-line"), `IV ${p(s.iv) ?? "—"}`), legendItem(AMBER, `RV${d.rv_window} ${p(s.rv) ?? "—"}`),
    d.proxy ? legendItem(BLUE, `${d.proxy.index} (${t("referência", "reference")})`) : null];
  const { area, box } = chartArea(280, legend);
  const blocks: (Node | null)[] = [];
  if (d.kind === "b3") {
    const rows = [...(d.points ?? [])].reverse();
    const cols: Col<any>[] = [
      { key: "trade_date", label: t("Pregão", "Session"), fmt: (x) => date(x) },
      { key: "spot", label: t("À vista", "Spot"), num: true, fmt: (x) => num(x, 2) },
      { key: "iv_front", label: t("IV 1º venc.", "IV 1st exp."), num: true, fmt: (x) => p(x), title: (r) => `${date(r.exp_front)} · ${r.du_front ?? "?"} DU` },
      { key: "iv_next", label: t("IV 2º venc.", "IV 2nd exp."), num: true, fmt: (x) => p(x), title: (r) => (r.exp_next ? `${date(r.exp_next)} · ${r.du_next ?? "?"} DU` : undefined) },
      { key: "iv_cm", label: "IV 21 DU", num: true, fmt: (x) => p(x) },
      { key: "method", label: t("Origem", "Origin"), fmt: (x) => (x === "snapshot" ? t("retrato diário", "daily snapshot") : x === "backfill" ? t("backfill brapi", "brapi backfill") : x) },
    ];
    blocks.push(el("div", { class: "sect" }, t("Retratos da IV no dinheiro", "ATM IV snapshots")),
      rows.length ? table(rows.slice(0, 120), cols)
        : el("div", { class: "empty" }, t("Sem retratos ainda — use 'Retrato agora' ou 'Backfill 26s' (a RV abaixo já aparece).",
                                          "No snapshots yet — use 'Snapshot now' or 'Backfill 26s' (RV is already shown).")));
    v.setExport(() => tableExport(`hivg_${d.ticker}`, d.points ?? [], cols));
  } else {
    const rows = d.dates.map((x: string, i: number) => ({ date: x, iv: d.iv[i], rv: d.rv[i] }));
    v.setExport(() => tableExport(`hivg_${d.index}`, rows, [{ key: "date", label: "Data" }, { key: "iv", label: "IV" }, { key: "rv", label: `RV${d.rv_window}` }]));
  }
  fill(v.body,
    el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip("IV", p(s.iv), "", s.date ? date(s.date) : undefined),
      chip(t("Percentil", "Percentile"), p(s.percentile, 0), "", t(`Fração dos ${s.n ?? "?"} dias do período com IV ≤ atual`, `Share of the period's ${s.n ?? "?"} days with IV ≤ current`)),
      chip("IV rank", p(s.rank, 0)),
      chip(`RV${d.rv_window}`, p(s.rv)),
      chip("IV − RV", s.iv_minus_rv == null ? null : `${s.iv_minus_rv > 0 ? "+" : ""}${num(s.iv_minus_rv * 100, 1)} p.p.`, signClass(s.iv_minus_rv)),
      chip(t("Média", "Mean"), p(s.mean)), chip(t("Mín–máx", "Min–max"), s.min == null ? null : `${p(s.min)} – ${p(s.max)}`),
      chip(t("1 ano", "1 year"), s.low_1y == null ? null : `${p(s.low_1y)} – ${p(s.high_1y)}`),
      chip(t("Δ 1 mês", "Δ 1 month"), s.chg_1m == null ? null : `${s.chg_1m > 0 ? "+" : ""}${num(s.chg_1m * 100, 1)} p.p.`, signClass(s.chg_1m)),
      chip(t("Prêmio de vol. médio", "Avg vol premium"), s.vrp_mean == null ? null : `${num(s.vrp_mean * 100, 1)} p.p. (${p(s.vrp_hit, 0)} > 0)`, "",
        t("Média de IV(t) − RV realizada nos 21 pregões seguintes; entre parênteses, % dos dias em que a IV superou a RV seguinte",
          "Mean of IV(t) − RV realised over the next 21 sessions; in brackets, % of days IV beat the following RV")),
      d.first_snapshot ? chip(t("Desde", "Since"), date(d.first_snapshot)) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    area, ...blocks,
    el("div", { class: "note" }, (d.notes ?? []).join(" "), d.price_source ? ` RV: ${d.price_source}${d.underlying ? ` (${d.underlying})` : ""}.` : ""));
  const chart = makeChart(v, box);
  line(chart, cssVar("--chart-line"), 2, 0, d.kind === "b3" ? { pointMarkersVisible: true } : {}).setData(pts(d.dates, d.iv, 100));
  line(chart, AMBER, 1).setData(d.rv_dates ? pts(d.rv_dates, d.rv_all, 100) : pts(d.dates, d.rv, 100));
  if (d.proxy?.points?.length) {
    line(chart, BLUE, 1, 2).setData(d.proxy.points.map((x: [string, number]) => ({ time: x[0] as Time, value: x[1] * 100 })));
  }
  chart.timeScale().fitContent();
  v.subtitle(name);
  v.status({ source: d.source, event: s.date, ingested: d.ingested_at,
             base: t(`IV anual · RV${d.rv_window} √252 · ${d.period}`, `annual IV · RV${d.rv_window} √252 · ${d.period}`),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 3, d.stale) });
}

// ------------------------------------------------------------------ SI
register({
  name: "SI",
  title: ["Short interest / aluguel de ações", "Short interest / securities lending"],
  needsSecurity: true,
  aliases: ["SIDE"],
  tails: ["TOP"],
  usage: "<TICKER> SI [TOP]",
  examples: ["PETR4 SI", "VALE3 SI", "AAPL US SI", "PETR4 SI TOP"],
  help: [
    "B3: empréstimo de ativos (BTC) pelo Boletim Diário da B3 (gratuito, D-1, ~21 pregões online): posição em aberto em ações e R$ por mercado (eletrônico D+0/D+1, registro), empréstimos registrados no dia e taxas doadora/tomadora (mín/média/máx, % a.a.). Mostra % do free float (FRE da CVM, ações em circulação da classe), % das ações da classe (cadastro B3) e dias para cobrir (saldo ÷ volume médio de 20 pregões). A posição emprestada é um proxy de posição vendida (empréstimos também cobrem arbitragens). Cada consulta grava os dados no banco local, então o histórico cresce além da janela da B3. TOP: ranking do mercado por saldo emprestado e por taxa tomadora. EUA: short interest consolidado da FINRA (quinzenal, publicado ~7 dias úteis após a data de liquidação), % das ações em circulação (SEC) e dias para cobrir.",
    "B3: securities lending (BTC) from B3's Daily Bulletin (free, T-1, ~21 sessions online): open position in shares and R$ by market (electronic T+0/T+1, OTC registration), loans registered that day and lender/borrower rates (min/avg/max, % p.a.). Shows % of free float (CVM FRE, shares outstanding of the class), % of the class (B3 registry) and days to cover (balance ÷ 20-session average volume). Lent stock is a proxy for short positions (loans also back arbitrage). Every query is stored locally, so history grows beyond B3's window. TOP: market ranking by lent balance and by borrower rate. US: FINRA consolidated short interest (twice a month, published ~7 business days after settlement), % of shares outstanding (SEC) and days to cover.",
  ],
  async render(v) {
    ensureStyle();
    const top = v.ctx.tails.includes("TOP");
    const load = async (refresh = false) => {
      loading(v, top ? t("B3 (ranking do mercado)", "B3 (market ranking)") : /\.US$/.test(v.ctx.security!) ? "FINRA" : "B3 BDI");
      try {
        const d = await api(top ? `/api/si?${qs({ refresh: refresh ? 1 : undefined })}`
          : `/api/si/${v.ctx.security}?${qs({ refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        if (top) renderSiTop(v, d);
        else if (d.market === "US") renderSiUs(v, d);
        else renderSiBr(v, d);
      } catch (e) {
        showError(v, e);
      }
    };
    v.tool.replaceChildren(el("span", { class: "chips" },
      el("button", { class: `chip ${top ? "" : "on"}`, onclick: () => v.retail(v.ctx.tails.filter((x) => x !== "TOP")) }, v.ctx.security ?? t("Ativo", "Security")),
      el("button", { class: `chip ${top ? "on" : ""}`, onclick: () => v.retail([...v.ctx.tails.filter((x) => x !== "TOP"), "TOP"]),
        title: t("Ranking da B3 por saldo emprestado e taxa", "B3 ranking by lent balance and rate") }, t("Ranking B3", "B3 ranking")),
      el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache", "Bypass cache") }, t("Atualizar", "Refresh"))));
    await load();
  },
});

const rate = (x: number | null | undefined) => (x == null ? null : `${num(x * 100, 2)}%`);

function renderSiBr(v: View, d: any) {
  const L = d.latest ?? {};
  const hist: any[] = d.history ?? [];
  const { area, box } = chartArea(240, [legendItem(cssVar("--chart-line"), t("Ações emprestadas (mi)", "Shares on loan (mn)")),
    legendItem(AMBER, t("Taxa tomadora média % a.a. (eixo esq.)", "Avg borrower rate % p.a. (left axis)"))]);
  const mk: Record<string, [string, string]> = { "D+0": ["Eletrônico D+0", "Electronic T+0"], "D+1": ["Eletrônico D+1", "Electronic T+1"], REG: ["Registro (balcão)", "Registration (OTC)"] };
  const mrows = [...Object.entries(L.markets ?? {}).map(([k, m]: [string, any]) => ({ market: t(...(mk[k] ?? [k, k])), ...m })),
    { market: "Total", qty: L.qty, balance: L.balance, total: true }];
  const mcols: Col<any>[] = [
    { key: "market", label: t("Mercado", "Market") },
    { key: "qty", label: t("Ações", "Shares"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "avg_price", label: t("Preço médio", "Avg price"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "balance", label: t("Saldo R$", "Balance R$"), num: true, fmt: (x) => (x == null ? null : big(x)) },
  ];
  const hcols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "qty", label: t("Em aberto (ações)", "Open (shares)"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "balance", label: t("Saldo R$", "Balance R$"), num: true, fmt: (x) => (x == null ? null : big(x)) },
    { key: "new_qty", label: t("Novos (ações)", "New (shares)"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "new_contracts", label: t("Contratos", "Contracts"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "tkr_min", label: t("Tomador mín", "Borrow min"), num: true, fmt: rate },
    { key: "tkr_avg", label: t("Tomador méd", "Borrow avg"), num: true, fmt: rate },
    { key: "tkr_max", label: t("Tomador máx", "Borrow max"), num: true, fmt: rate },
    { key: "dnr_avg", label: t("Doador méd", "Lend avg"), num: true, fmt: rate },
  ];
  const ff = d.free_float, cs = d.class_shares;
  fill(v.body,
    el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip(t("Emprestado", "On loan"), L.qty == null ? null : `${big(L.qty)} ${t("ações", "sh")}`, "", L.date ? date(L.date) : undefined),
      chip(t("Saldo", "Balance"), L.balance == null ? null : `R$ ${big(L.balance)}`),
      chip(t("% free float", "% free float"), p(L.pct_free_float, 2), "", ff ? `${t("Ações em circulação", "Free float shares")} ${num(ff.qty, 0)} · FRE ${ff.year ?? ""}` : t("Sem FRE para a classe", "No FRE for the class")),
      chip(t("% da classe", "% of class"), p(L.pct_class, 2), "", cs ? `${num(cs.qty, 0)} ${t("ações", "shares")} · ${cs.source}` : undefined),
      chip(t("Dias p/ cobrir", "Days to cover"), L.days_to_cover == null ? null : num(L.days_to_cover, 1), "",
        L.adv ? `${t("Volume médio 20 pregões", "20-session avg volume")}: ${num(L.adv, 0)}` : undefined),
      chip(t("Taxa tomadora", "Borrow rate"), rate(L.tkr_avg), "", L.rate_date ? `${t("mín", "min")} ${rate(L.tkr_min) ?? "—"} · ${t("máx", "max")} ${rate(L.tkr_max) ?? "—"} · ${date(L.rate_date)}` : undefined),
      chip(t("Taxa doadora", "Lend rate"), rate(L.dnr_avg)),
      L.chg_since ? chip(t(`Δ desde ${date(L.chg_since)}`, `Δ since ${date(L.chg_since)}`), signed(L.chg), signClass(L.chg)) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    area,
    el("div", { class: "drv-split" },
      el("div", {}, el("div", { class: "sect" }, t(`Posição em aberto por mercado (${date(L.date)})`, `Open position by market (${date(L.date)})`)),
        table(mrows, mcols, { rowClass: (r) => (r.total ? "drv-total" : "") })),
      el("div", {}, el("div", { class: "sect" }, t("Identificação", "Identification")),
        el("dl", { class: "kv" }, el("dt", {}, "ISIN"), el("dd", {}, d.isin ?? "—"), el("dt", {}, t("Tipo", "Type")), el("dd", {}, d.kind ?? "—"),
          el("dt", {}, t("Janela B3", "B3 window")), el("dd", {}, `${date(d.window?.from)} – ${date(d.window?.to)}`),
          el("dt", {}, t("Histórico local desde", "Local history since")), el("dd", {}, date(d.local_since))))),
    el("div", { class: "sect" }, t("Histórico diário (mais recente primeiro)", "Daily history (latest first)")),
    table([...hist].reverse(), hcols),
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  const chart = makeChart(v, box);
  chart.applyOptions({ leftPriceScale: { visible: true, borderColor: cssVar("--border") } });
  const mn = { type: "custom" as const, formatter: (x: number) => num(x, 1), minMove: 0.01 };
  line(chart, cssVar("--chart-line"), 2, 0, { priceFormat: mn }).setData(hist.flatMap((h) => (h.qty == null ? [] : [{ time: h.date as Time, value: h.qty / 1e6 }])));
  line(chart, AMBER, 1, 0, { priceScaleId: "left", priceFormat: { type: "custom", formatter: (x: number) => `${num(x, 2)}%`, minMove: 0.001 } })
    .setData(hist.flatMap((h) => (h.tkr_avg == null ? [] : [{ time: h.date as Time, value: h.tkr_avg * 100 }])));
  chart.timeScale().fitContent();
  v.subtitle(d.name ?? d.ticker);
  v.setExport(() => tableExport(`si_${d.ticker}`, hist, hcols));
  v.status({ source: d.source, event: L.date, ingested: d.ingested_at, base: t("B3 D-1 · taxas % a.a.", "B3 T-1 · rates % p.a."),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
}

function renderSiUs(v: View, d: any) {
  const L = d.latest ?? {};
  const hist: any[] = d.history ?? [];
  const { area, box } = chartArea(240, [legendItem(cssVar("--chart-line"), t("Posição vendida (mi de ações)", "Short interest (mn shares)"))]);
  const cols: Col<any>[] = [
    { key: "date", label: t("Liquidação", "Settlement"), fmt: (x) => date(x) },
    { key: "short_qty", label: t("Posição vendida", "Short interest"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "change_pct", label: "Δ", num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    { key: "pct_shares", label: t("% ações em circ.", "% shares out"), num: true, fmt: (x) => p(x, 2) },
    { key: "adv", label: t("Volume médio", "Avg volume"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "days_to_cover", label: t("Dias p/ cobrir", "Days to cover"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "revised", label: t("Revisado", "Revised"), fmt: (x) => (x ? t("sim", "yes") : null) },
  ];
  const so = d.shares_outstanding;
  fill(v.body,
    el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip(t("Posição vendida", "Short interest"), L.short_qty == null ? null : `${big(L.short_qty)} ${t("ações", "sh")}`, "", L.date ? date(L.date) : undefined),
      chip(t("% ações em circ.", "% shares out"), p(L.pct_shares, 2), "", so ? `${num(so.qty, 0)} · ${so.form ?? ""} ${date(so.date)} · ${so.source}` : undefined),
      chip(t("Dias p/ cobrir", "Days to cover"), L.days_to_cover == null ? null : num(L.days_to_cover, 2)),
      chip(t("Δ quinzena", "Δ period"), signed(L.change_pct), signClass(L.change_pct)),
      chip(t("Volume médio", "Avg volume"), L.adv == null ? null : big(L.adv)),
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    area,
    table([...hist].reverse(), cols),
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  const chart = makeChart(v, box);
  line(chart, cssVar("--chart-line"), 2, 0, { priceFormat: { type: "custom", formatter: (x: number) => num(x, 1), minMove: 0.01 } })
    .setData(hist.flatMap((h) => (h.short_qty == null ? [] : [{ time: h.date as Time, value: h.short_qty / 1e6 }])));
  chart.timeScale().fitContent();
  v.subtitle(d.name ?? d.ticker);
  v.setExport(() => tableExport(`short_interest_${d.symbol}`, hist, cols));
  v.status({ source: d.source, event: L.date, ingested: d.ingested_at, base: t("quinzenal · liquidação", "twice monthly · settlement date"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 3, d.stale) });
}

function renderSiTop(v: View, d: any) {
  const cols = (main: "balance" | "tkr_avg"): Col<any>[] => [
    { key: "ticker", label: "Ticker", width: "84px", title: (r) => `${r.company} · ${r.kind}` },
    { key: "company", label: t("Empresa", "Company") },
    { key: "balance", label: t("Saldo R$", "Balance R$"), num: true, width: "84px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "tkr_avg", label: t("Taxa méd.", "Avg rate"), num: true, width: "74px", fmt: rate, heat: main === "tkr_avg" },
    { key: "tkr_max", label: t("Máx", "Max"), num: true, width: "64px", fmt: rate },
  ];
  fill(v.body,
    el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip(t("Pregão", "Session"), date(d.date)), chip(t("Papéis com empréstimo", "Names on loan"), String(d.universe)),
      d.truncated ? el("span", { class: "covchip down" }, t("lista truncada", "list truncated")) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    el("div", { class: "drv-split" },
      el("div", {}, el("div", { class: "sect" }, t("Maior saldo emprestado", "Largest lent balance")),
        table(d.by_balance, cols("balance"), { fit: true, numbered: true, onRow: (r) => v.link(r.ticker) })),
      el("div", {}, el("div", { class: "sect" }, t("Maior taxa tomadora (saldo ≥ R$ 1 mi)", "Highest borrow rate (balance ≥ R$ 1 mn)")),
        table(d.by_rate, cols("tkr_avg"), { fit: true, onRow: (r) => v.link(r.ticker) }))),
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  v.subtitle(t("Ranking de aluguel — B3", "Lending ranking — B3"));
  v.setExport(() => tableExport(`si_ranking_${d.date}`, [...d.by_balance, ...d.by_rate], cols("balance")));
  v.status({ source: d.source, event: d.date, ingested: d.ingested_at, base: t("clique = carregar no grupo", "click = load into group"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
}

// ------------------------------------------------------------------ RELS
register({
  name: "RELS",
  title: ["Títulos relacionados / estrutura de capital", "Related securities / capital structure"],
  needsSecurity: true,
  aliases: ["ISSD"],
  usage: "<TICKER> RELS",
  examples: ["PETR4 RELS", "VALE3 RELS", "AAPL US RELS", "PBR US RELS"],
  help: [
    "Instrumentos listados do mesmo emissor. B3: classes de ação (ON/PN/UNIT com a mesma raiz, lista brapi + cadastro da B3: ISIN, governança, quantidade de ações e valor da classe; último preço e volume do dia; vencimentos de opções na brapi), ADRs (mapa mantido à mão, conferido na lista da SEC; razão ADR:ação e paridade ADR × PTAX ÷ razão contra o fechamento na B3, indicativa) e debêntures ativas do mesmo CNPJ (SND + taxa indicativa ANBIMA). EUA: outras classes com o mesmo CIK na SEC e BDRs na B3 (candidatos pela raiz do código, confirmados pelo nome do emissor no cadastro da B3); um ADR brasileiro (ex.: PBR US) mostra também as ações na B3. Clique numa linha para carregá-la no grupo (debênture abre o DEB).",
    "Listed instruments of the same issuer. B3: share classes (ON/PN/UNIT sharing the root, brapi list + B3 registry: ISIN, governance, shares and class value; last price and the day's volume; option expiries at brapi), ADRs (hand-kept map checked against SEC's list; ADR:share ratio and parity ADR × PTAX ÷ ratio against the B3 close, indicative) and active debentures of the same CNPJ (SND + ANBIMA indicative rate). US: other classes with the same SEC CIK and BDRs on B3 (candidates by code root, confirmed by the issuer name in B3's registry); a Brazilian ADR (e.g. PBR US) also shows the B3 shares. Click a row to load it into the group (a debenture opens DEB).",
  ],
  async render(v) {
    ensureStyle();
    loading(v, "brapi / B3 / SEC / SND");
    try {
      const d = await api(`/api/rels/${v.ctx.security}`, { signal: v.signal });
      renderRels(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderRels(v: View, d: any) {
  const yes = (x: boolean | null | undefined) => (x == null ? null : x ? t("sim", "yes") : t("não", "no"));
  const classCols = (us: boolean): Col<any>[] => [
    { key: "ticker", label: "Ticker", fmt: (x) => x.replace(/\.US$/, ""), title: (r) => r.name ?? undefined },
    { key: "kind", label: t("Tipo", "Type") },
    ...(us ? [] : [
      { key: "isin", label: "ISIN" } as Col<any>,
      { key: "governance", label: t("Governança", "Governance") } as Col<any>,
    ]),
    { key: "close", label: t("Último", "Last"), num: true, fmt: (x, r) => (x == null ? null : `${r.currency === "USD" ? "US$" : "R$"} ${num(x, 2)}`) },
    { key: "change_pct", label: "%", num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
    ...(us ? [] : [
      { key: "traded", label: t("Volume R$", "Traded R$"), num: true, fmt: (x: any) => (x == null ? null : big(x)) } as Col<any>,
      { key: "shares", label: t("Ações", "Shares"), num: true, fmt: (x: any) => (x == null ? null : big(x)) } as Col<any>,
      { key: "class_value", label: t("Valor da classe", "Class value"), num: true, fmt: (x: any) => (x == null ? null : `R$ ${big(x)}`) } as Col<any>,
      { key: "option_expiries", label: t("Opções", "Options"), num: true, fmt: (x: any) => (x == null ? null : `${x} ${t("venc.", "exp.")}`),
        headTitle: t("Vencimentos de opções listados na brapi (token Pro; sem token só PETR4)", "Option expiries listed at brapi (Pro token; PETR4 without)") } as Col<any>,
    ]),
  ];
  const adrCols: Col<any>[] = [
    { key: "symbol", label: "ADR", title: (r) => r.name ?? undefined },
    { key: "underlying_class", label: t("Classe B3", "B3 class") },
    { key: "ratio", label: t("Ações/ADR", "Shares/ADR"), num: true },
    { key: "close", label: t("Último US$", "Last US$"), num: true, fmt: (x) => (x == null ? null : num(x, 2)), title: (r) => (r.date ? date(r.date) : undefined) },
    { key: "change_pct", label: "%", num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
    { key: "implied_brl", label: t("Implícito R$", "Implied R$"), num: true, fmt: (x) => (x == null ? null : num(x, 2)),
      headTitle: t("ADR × PTAX ÷ razão", "ADR × PTAX ÷ ratio"), title: (r) => (r.ptax ? `PTAX ${num(r.ptax, 4)} (${date(r.ptax_date)})` : undefined) },
    { key: "parity", label: t("Paridade", "Parity"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x),
      headTitle: t("Implícito ÷ fechamento na B3 − 1 (horários diferentes: indicativo)", "Implied ÷ B3 close − 1 (different closing times: indicative)") },
    { key: "sec_listed", label: "SEC", fmt: (x) => yes(x), cls: (x) => (x ? "" : "drv-no"),
      headTitle: t("Ticker presente na lista company_tickers da SEC", "Ticker present in SEC's company_tickers list") },
  ];
  const bdrCols: Col<any>[] = [
    { key: "ticker", label: "BDR" }, { key: "name", label: t("Emissor (B3)", "Issuer (B3)") },
    { key: "confirmed", label: t("Confirmado", "Confirmed"), fmt: (x) => yes(x), cls: (x) => (x ? "" : "drv-no"),
      headTitle: t("Nome do emissor no cadastro da B3 igual ao da SEC", "Issuer name in B3's registry matches SEC's") },
    { key: "close", label: t("Último R$", "Last R$"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "change_pct", label: "%", num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
    { key: "traded", label: t("Volume R$", "Traded R$"), num: true, fmt: (x) => (x == null ? null : big(x)) },
    { key: "isin", label: "ISIN" },
  ];
  const debCols: Col<any>[] = [
    { key: "ticker", label: t("Código", "Code") },
    { key: "indexer", label: t("Remuneração", "Coupon") },
    { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
    { key: "issue_size", label: t("Emissão R$", "Issued R$"), num: true, fmt: (x) => (x == null ? null : big(x)) },
    { key: "outstanding", label: t("Saldo R$", "Outstanding R$"), num: true, fmt: (x) => (x == null ? null : big(x)), headTitle: t("Quantidade em mercado × VNA", "Quantity outstanding × current face") },
    { key: "rate", label: t("Taxa ANBIMA", "ANBIMA rate"), num: true, fmt: (x) => (x == null ? null : `${num(x, 2)}%`), title: (r) => (r.anbima_date ? date(r.anbima_date) : undefined) },
    { key: "pu", label: "PU", num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "pct_par", label: t("% par", "% par"), num: true, fmt: (x) => (x == null ? null : `${num(x, 1)}%`) },
    { key: "incentivized", label: "12.431", fmt: (x) => yes(x), headTitle: t("Debênture incentivada (isenta de IR para pessoa física)", "Incentivised (tax-exempt for individuals)") },
  ];
  const us = d.market === "US";
  const sect = (title: string, rows: any[], cols: Col<any>[], onRow: (r: any) => void, empty: string) =>
    [el("div", { class: "sect" }, `${title} (${rows.length})`),
     rows.length ? table(rows, cols, { onRow }) : el("div", { class: "empty" }, empty)];
  fill(v.body,
    el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip(t("Emissor", "Issuer"), d.name ?? null), d.cnpj ? chip("CNPJ", d.cnpj) : null, d.root ? chip(t("Raiz", "Root"), d.root) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    ...sect(us ? t("Classes nos EUA", "US classes") : t("Classes de ação na B3", "B3 share classes"), d.classes ?? [], classCols(us), (r) => v.link(r.ticker),
      t("Nenhuma", "None")),
    ...(d.b3_classes ? sect(t("Ações na B3 (lastro do ADR)", "B3 shares (behind the ADR)"), d.b3_classes, classCols(false), (r) => v.link(r.ticker), "—") : []),
    ...(us ? sect("BDRs (B3)", d.bdrs ?? [], bdrCols, (r) => v.link(r.ticker), t("Nenhum BDR encontrado", "No BDR found"))
      : sect("ADRs", d.adrs ?? [], adrCols, (r) => v.link(r.ticker), t("Sem ADR no mapa interno", "No ADR in the internal map"))),
    ...(us ? [] : sect(t("Debêntures ativas", "Active debentures"), d.debentures ?? [], debCols, (r) => v.run(`DEB ${r.ticker}`),
      d.cnpj ? t("Nenhuma debênture ativa no SND", "No active debenture in the SND") : t("CNPJ desconhecido", "Unknown CNPJ"))),
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  v.subtitle(d.name ?? d.ticker);
  v.setExport(() => {
    const rows = [...(d.classes ?? []), ...(d.b3_classes ?? []), ...(d.adrs ?? []), ...(d.bdrs ?? []), ...(d.debentures ?? [])];
    return tableExport(`rels_${d.ticker}`, rows, [{ key: "ticker", label: "Ticker" }, { key: "type", label: t("Tipo", "Type") },
      { key: "kind", label: t("Classe", "Class") }, { key: "close", label: t("Último", "Last") }, { key: "currency", label: t("Moeda", "Ccy") },
      { key: "indexer", label: t("Remuneração", "Coupon") }, { key: "maturity", label: t("Vencimento", "Maturity") }]);
  });
  v.status({ source: d.source, base: t("clique = carregar no grupo · cotações com atraso", "click = load into group · delayed quotes"),
             badge: "fresh", badgeText: t("composto", "composite") });
}

// ------------------------------------------------------------------ DEB
const DEB_INDEX = ["DI", "IPCA", "IGP-M", "PRÉ"];
const isCode = (s: string) => /^[A-Z0-9]{6,12}$/.test(s) && /\d/.test(s);

register({
  name: "DEB",
  title: ["Debêntures (e negócios de CRI/CRA)", "Debentures (and CRI/CRA trades)"],
  tails: ["ALL", ...DEB_INDEX],
  usage: "DEB [emissor | código | ticker | CNPJ] [ALL] [DI|IPCA|IGP-M|PRÉ] · <TICKER> DEB",
  examples: ["PETR4 DEB", "DEB SABESP", "DEB PETR17", "DEB VALE IPCA"],
  help: [
    "Debêntures do SND (debentures.com.br, arquivo público de características): busca por emissor, código, ticker da ação (pelo CNPJ da companhia) ou CNPJ; mostra código, emissor, remuneração (DI+, % do DI, IPCA+, pré), vencimento, tamanho da emissão, saldo em mercado (quantidade × VNA), incentivada (Lei 12.431) e a taxa indicativa, PU e % do par da ANBIMA (só os últimos 5 dias úteis estão online; cada arquivo lido é gravado no banco local). Por padrão só emissões ativas (ALL inclui vencidas/canceladas). Clique numa debênture para o detalhe: características completas, histórico ANBIMA e negócios registrados na B3 (Boletim Diário, ~18 meses; também funciona para códigos de CRI/CRA). Rating não tem fonte gratuita; características de CRI/CRA só no ANBIMA Data (tela).",
    "Debentures from the SND (debentures.com.br public characteristics file): search by issuer, code, the company's share ticker (via its CNPJ) or CNPJ; shows code, issuer, coupon (DI+, % of DI, IPCA+, fixed), maturity, issue size, amount outstanding (quantity × current face), incentivised (Law 12.431) and ANBIMA's indicative rate, PU and % of par (only the last 5 business days are online; each file read is stored locally). Active issues by default (ALL adds matured/cancelled). Click a debenture for the detail: full terms, ANBIMA history and trades registered at B3 (Daily Bulletin, ~18 months; also works for CRI/CRA codes). Ratings have no free source; CRI/CRA terms are only on the ANBIMA Data screen.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const all = tails.includes("ALL");
    const idx = tails.find((x) => DEB_INDEX.includes(x));
    const terms = tails.filter((x) => x !== "ALL" && !DEB_INDEX.includes(x));
    const q = terms.join(" ");
    const input = el("input", { placeholder: t("emissor, código, ticker ou CNPJ", "issuer, code, ticker or CNPJ"), value: q, style: { width: "200px" },
      onkeydown: (e: KeyboardEvent) => {
        if (e.key !== "Enter") return;
        const words = (e.target as HTMLInputElement).value.trim().toUpperCase().split(/\s+/).filter(Boolean);
        v.retail([...words, ...(all ? ["ALL"] : []), ...(idx ? [idx] : [])]);
      } }) as HTMLInputElement;
    v.tool.replaceChildren(el("span", { class: "chips" }, input,
      el("button", { class: `chip ${all ? "" : "on"}`, onclick: () => v.retail(tails.filter((x) => x !== "ALL")) }, t("Ativas", "Active")),
      el("button", { class: `chip ${all ? "on" : ""}`, onclick: () => v.retail([...tails.filter((x) => x !== "ALL"), "ALL"]) }, t("Todas", "All")),
      el("span", { style: { width: "6px" } }),
      el("button", { class: `chip ${idx ? "" : "on"}`, onclick: () => v.retail(tails.filter((x) => !DEB_INDEX.includes(x))) }, t("Todos índices", "All indices")),
      ...DEB_INDEX.map((x) => el("button", { class: `chip ${idx === x ? "on" : ""}`, onclick: () => v.retail([...tails.filter((y) => !DEB_INDEX.includes(y)), x]) }, x))));
    if (!q && !idx) {
      return emptyState(v, "Digite um emissor, código de debênture, ticker da ação ou CNPJ", "Type an issuer, debenture code, share ticker or CNPJ",
        ["PETR4 DEB", "DEB SABESP", "DEB PETR17", "DEB IPCA"]);
    }
    loading(v, "SND (debentures.com.br) + ANBIMA");
    try {
      if (terms.length === 1 && isCode(q)) {
        const s = await api(`/api/deb?${qs({ q, all: all ? 1 : undefined, index: idx })}`, { signal: v.signal });
        if (s.match === "code" || (!s.rows.length && !/^[A-Z]{4}\d{1,2}$/.test(q))) {
          const d = await api(`/api/deb/${q}`, { signal: v.signal });
          return renderDebDetail(v, d);
        }
        return renderDebList(v, s);
      }
      const s = await api(`/api/deb?${qs({ q, all: all ? 1 : undefined, index: idx })}`, { signal: v.signal });
      renderDebList(v, s);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderDebList(v: View, d: any) {
  const rows: any[] = d.rows ?? [];
  if (!rows.length) return emptyState(v, "Nenhuma debênture encontrada", "No debenture found", d.q ? [`DEB ${d.q} ALL`] : []);
  const cols: Col<any>[] = [
    { key: "code", label: t("Código", "Code"), width: "70px" },
    { key: "issuer", label: t("Emissor", "Issuer"), title: (r) => `${r.issuer} · CNPJ ${r.cnpj ?? "—"}` },
    { key: "indexer", label: t("Remuneração", "Coupon"), width: "120px", fmt: (x, r) => r.anbima_label ?? x },
    { key: "maturity", label: t("Vencimento", "Maturity"), width: "80px", fmt: (x) => date(x) },
    { key: "issue_size", label: t("Emissão R$", "Issued R$"), num: true, width: "80px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "outstanding", label: t("Saldo R$", "Outst. R$"), num: true, width: "80px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "anbima_rate", label: t("Taxa ANBIMA", "ANBIMA rate"), num: true, width: "84px", fmt: (x) => (x == null ? null : `${num(x, 2)}%`) },
    { key: "anbima_pu", label: "PU", num: true, width: "84px", fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "anbima_pct_par", label: t("% par", "% par"), num: true, width: "60px", fmt: (x) => (x == null ? null : `${num(x, 1)}%`) },
    { key: "anbima_duration", label: t("Duration (anos)", "Duration (yrs)"), num: true, width: "70px", fmt: (x) => (x == null ? null : num(x / 252, 2)),
      headTitle: t("Duration ANBIMA em dias úteis ÷ 252", "ANBIMA duration in business days ÷ 252") },
    { key: "incentivized", label: "12.431", width: "50px", fmt: (x) => (x ? t("sim", "yes") : null) },
    { key: "situation", label: t("Situação", "Status"), width: "84px", fmt: (x, r) => (r.active ? t("ativa", "active") : x) },
  ];
  fill(v.body,
    el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip(t("Encontradas", "Found"), `${d.count}${d.truncated ? ` (${t("mostrando", "showing")} ${rows.length})` : ""}`),
      chip(t("Busca", "Match"), d.match === "cnpj" ? `CNPJ${d.issuer_label ? ` · ${d.issuer_label}` : ""}` : d.match),
      chip("ANBIMA", d.anbima_date ? date(d.anbima_date) : t("indisponível", "unavailable")),
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    table(rows, cols, { fit: true, sortable: true, onRow: (r) => v.retail([r.code]) }),
    el("div", { class: "note" }, t(
      "Fonte: SND (debentures.com.br) — características; ANBIMA — taxa indicativa do último dia publicado (só debêntures com cotação ANBIMA). Saldo = quantidade em mercado × VNA. Clique para o detalhe com negócios da B3.",
      "Source: SND (debentures.com.br) — terms; ANBIMA — indicative rate of the last published day (only debentures ANBIMA prices). Outstanding = quantity × current face. Click for the detail with B3 trades.")));
  v.subtitle(d.issuer_label ?? d.q ?? "");
  v.setExport(() => tableExport(`debentures_${(d.q || "busca").replace(/\s+/g, "_")}`, rows, cols));
  v.status({ source: d.source, ingested: d.ingested_at, base: t("taxas % a.a. · PU em R$", "rates % p.a. · PU in R$"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 48, d.stale) });
}

function renderDebDetail(v: View, d: any) {
  const T = d.terms;
  const kv = (k: string, val: string | null | undefined) => [el("dt", {}, k), el("dd", {}, val ?? "—")];
  const anb: any[] = d.anbima ?? [];
  const trades: any[] = d.trades ?? [];
  const { area, box } = chartArea(220, [legendItem(cssVar("--chart-line"), t("B3: preço médio do dia", "B3: day's average price")),
    legendItem(AMBER, t("ANBIMA: PU indicativo", "ANBIMA: indicative PU"))]);
  const anbCols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "index_label", label: t("Remuneração", "Coupon") },
    { key: "bid", label: t("Compra", "Bid"), num: true, fmt: (x) => (x == null ? null : `${num(x, 4)}%`) },
    { key: "ask", label: t("Venda", "Ask"), num: true, fmt: (x) => (x == null ? null : `${num(x, 4)}%`) },
    { key: "rate", label: t("Indicativa", "Indicative"), num: true, fmt: (x) => (x == null ? null : `${num(x, 4)}%`) },
    { key: "pu", label: "PU", num: true, fmt: (x) => (x == null ? null : num(x, 6)) },
    { key: "pct_par", label: t("% par", "% par"), num: true, fmt: (x) => (x == null ? null : `${num(x, 2)}%`) },
    { key: "duration", label: "Duration (DU)", num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "ntnb_ref", label: t("NTN-B ref.", "NTN-B ref."), fmt: (x) => (x ? date(x) : null) },
  ];
  const trCols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "qty", label: t("Quantidade", "Quantity"), num: true, fmt: (x) => num(x, 0) },
    { key: "trades", label: t("Negócios", "Trades"), num: true },
    { key: "min", label: t("Mínimo", "Min"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "avg", label: t("Médio", "Avg"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "max", label: t("Máximo", "Max"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "close", label: t("Fechamento", "Close"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "volume", label: t("Volume R$", "Volume R$"), num: true, fmt: (x) => (x == null ? null : big(x)) },
  ];
  const last = anb[anb.length - 1];
  fill(v.body,
    el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip(t("Código", "Code"), d.code), chip(t("Tipo", "Kind"), d.kind ?? null),
      last ? chip(t("Taxa ANBIMA", "ANBIMA rate"), `${num(last.rate, 4)}%`, "", date(last.date)) : null,
      last ? chip("PU", num(last.pu, 2)) : null,
      trades.length ? chip(t("Último negócio B3", "Last B3 trade"), `${num(trades[trades.length - 1].avg, 2)} (${date(trades[trades.length - 1].date)})`) : null,
      T?.cnpj ? el("button", { class: "chip", onclick: () => v.retail([T.cnpj]), title: t("Outras debêntures do emissor", "Other debentures of the issuer") },
        t("← emissor", "← issuer")) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    T ? el("div", { class: "drv-split" },
      el("dl", { class: "kv" }, ...kv(t("Emissor", "Issuer"), T.issuer), ...kv("CNPJ", T.cnpj), ...kv("ISIN", T.isin),
        ...kv(t("Emissão / série", "Issue / series"), `${T.issue_no ?? "—"} / ${T.series ?? "—"}`), ...kv(t("Situação", "Status"), T.situation),
        ...kv(t("Remuneração", "Coupon"), last?.index_label ?? T.indexer), ...kv(t("Juros a cada", "Coupon every"), T.coupon_every),
        ...kv(t("Amortização", "Amortisation"), T.amort), ...kv(t("Garantia", "Guarantee"), T.guarantee),
        ...kv(t("Incentivada (12.431)", "Incentivised (12.431)"), T.incentivized ? t("sim", "yes") : t("não", "no"))),
      el("dl", { class: "kv" }, ...kv(t("Data de emissão", "Issue date"), date(T.issue_date)), ...kv(t("Vencimento", "Maturity"), date(T.maturity)),
        ...kv(t("Próx. repactuação", "Next reset"), T.next_reset ? date(T.next_reset) : null),
        ...kv(t("Quantidade emitida", "Quantity issued"), T.qty_issued == null ? null : num(T.qty_issued, 0)),
        ...kv(t("Quantidade em mercado", "Quantity outstanding"), T.qty_market == null ? null : num(T.qty_market, 0)),
        ...kv(t("VNE / VNA", "Face at issue / current"), `${num(T.vne, 2)} / ${num(T.vna, 6)} (${date(T.vna_date)})`),
        ...kv(t("Tamanho da emissão", "Issue size"), T.issue_size == null ? null : `R$ ${big(T.issue_size)}`),
        ...kv(t("Saldo em mercado", "Outstanding"), T.outstanding == null ? null : `R$ ${big(T.outstanding)}`),
        ...kv(t("Coordenador líder", "Lead manager"), T.lead), ...kv(t("Agente fiduciário", "Trustee"), T.trustee),
        ...kv(t("Resgate antecipado", "Early redemption"), T.early_redemption ? t("previsto", "allowed") : t("não", "no")))) : null,
    (trades.length || anb.length) ? area : null,
    el("div", { class: "sect" }, t("ANBIMA — taxas indicativas", "ANBIMA — indicative rates")),
    anb.length ? table([...anb].reverse(), anbCols) : el("div", { class: "empty" }, t("Sem cotação ANBIMA para este código", "No ANBIMA quote for this code")),
    el("div", { class: "sect" }, t(`Negócios registrados na B3 (${d.days} dias)`, `Trades registered at B3 (${d.days} days)`)),
    trades.length ? table([...trades].reverse(), trCols) : el("div", { class: "empty" }, t("Sem negócios no período", "No trades in the period")),
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  if (trades.length || anb.length) {
    const chart = makeChart(v, box);
    const money = { type: "custom" as const, formatter: (x: number) => num(x, 2), minMove: 0.01 };
    line(chart, cssVar("--chart-line"), 2, 0, { priceFormat: money }).setData(trades.flatMap((x) => (x.avg == null ? [] : [{ time: x.date as Time, value: x.avg }])));
    line(chart, AMBER, 2, 0, { priceFormat: money }).setData(anb.flatMap((x) => (x.pu == null ? [] : [{ time: x.date as Time, value: x.pu }])));
    chart.timeScale().fitContent();
  }
  v.subtitle(`${d.code}${T?.issuer ? ` · ${T.issuer}` : ""}`);
  v.setExport(() => tableExport(`deb_${d.code}_negocios`, trades, trCols));
  v.status({ source: d.source, ingested: d.ingested_at, base: t("taxas % a.a. · PU em R$", "rates % p.a. · PU in R$"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 48, d.stale) });
}
