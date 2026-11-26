// RISK: VaR/ES, beta, volatility, risk contributions and stress of the LEDGER holdings.
// ATTR: Brinson–Fachler attribution of the LEDGER portfolio vs the Ibovespa by sector.
// Layout of reference 5 (portfolio.ts helpers, portfolio2.css): the suite's page tabs, a navigator with the report
// definition, KPI cards and grouped tables; totals rows (.risk-total) and short-history rows (.risk-muted) there too.
import { api, apiContract, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, sectorName, signClass, t } from "../format";
import { el, emptyState, loading, showError, table, tableExport, type Col } from "../ui";
import { bookRows, card, expandable, findable, groupHead, kpiCard, navigator, navRow, navSec, reportShell, setExceptions, shownCols, staged, SUITE_CMDS, suiteTabs } from "./portfolio";
import { withBar } from "./actbar";

const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const brl = (x: number | null | undefined) => (x == null ? "—" : `R$ ${big(x)}`);
/** A KPI card (was a summary chip): label, value coloured by `cls`, the same tooltip. */
const chip = (label: string, val: string, cls = "", title?: string) => kpiCard(label, val, null, cls, title);

// ------------------------------------------------------------------ RISK

const CONFS = ["95", "99"];
const HORIZONS = ["1D", "10D"];
const WINDOWS = ["6M", "1Y", "2Y", "3Y"];

register({
  name: "RISK",
  title: ["Risco da carteira", "Portfolio risk"],
  tails: [...CONFS, ...HORIZONS, ...WINDOWS],
  usage: "RISK [95|99] [1D|10D] [6M|1Y|2Y|3Y]",
  help: [
    "Risco das posições atuais do LEDGER (somadas entre contas, avaliadas no último fechamento; caixa fora, então os % são do valor investido; posições em USD convertidas pela PTAX). VaR e Expected Shortfall de 1 e 10 dias a 95% e 99%, em R$ e %: histórico (simulação com os pesos de hoje sobre os retornos diários da janela; VaR = k-ésimo pior dia, k = ⌈n(1−c)⌉; ES = média dos k piores) e paramétrico (normal, média zero, matriz de covariância). 10 dias = 1 dia × √10. Beta vs Ibovespa por regressão diária (Σ peso × beta), volatilidade anualizada, queda máxima da carteira simulada e, por posição, peso, volatilidade, beta, participação no risco (decomposição de Euler) e contribuição para o VaR paramétrico e o ES histórico. Estresse: janelas históricas (2008, Joesley Day, greve dos caminhoneiros 2018, Covid-19) repetidas nas posições atuais — sem histórico na janela, usa beta × Ibovespa — e choques simples (Ibovespa −10%/−20% via beta; dólar ±10% nas posições em USD). Posições com menos de 60 pregões na janela ficam fora da estatística de retornos. Aproximações: pesos constantes, retornos i.i.d. para escalar o horizonte, sem liquidez. VaR condicional GARCH (1 dia, 95/99): σ GARCH(1,1) de amanhã de cada posição — simulação histórica filtrada (resíduos padronizados da janela reescalados) e paramétrico com a correlação dos resíduos —, ao lado do VaR incondicional.",
    "Risk of the current LEDGER holdings (summed across accounts, valued at the last close; cash left out, so % are of the invested value; USD positions converted at PTAX). 1- and 10-day VaR and Expected Shortfall at 95% and 99%, in R$ and %: historical (today's weights on the window's daily returns; VaR = k-th worst day, k = ⌈n(1−c)⌉; ES = mean of the k worst) and parametric (normal, zero mean, covariance matrix). 10-day = 1-day × √10. Beta vs Ibovespa from daily regressions (Σ weight × beta), annualised volatility, max drawdown of the simulated portfolio and, per holding, weight, volatility, beta, risk share (Euler decomposition) and contribution to parametric VaR and historical ES. Stress: historical windows (2008, Joesley Day, 2018 truckers' strike, Covid-19) replayed on today's holdings — without history in the window, beta × Ibovespa is used — and simple shocks (Ibovespa −10%/−20% via beta; USD ±10% on USD positions). Holdings with fewer than 60 sessions in the window are left out of the return statistics. Approximations: constant weights, i.i.d. returns for horizon scaling, no liquidity. GARCH conditional VaR (1 day, 95/99): each holding's GARCH(1,1) σ for tomorrow — filtered historical simulation (the window's standardised residuals rescaled) and parametric with the residual correlation — next to the unconditional VaR.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const conf = tails.find((x) => CONFS.includes(x)) ?? "95";
    const hz = tails.find((x) => HORIZONS.includes(x)) ?? "1D";
    const window = tails.find((x) => WINDOWS.includes(x)) ?? "1Y";
    v.tool.replaceChildren(withBar(v, { title: t("Risco da carteira", "Portfolio Risk"), cmds: SUITE_CMDS("RISK") }, suiteTabs(v, "RISK")));
    // the navigator's edits are staged; Apply & Reload (or Enter) runs them
    const st = staged({ conf, hz, window }, (s) => v.retail([s.conf, s.hz, s.window]));
    const asOf = el("span", { class: "pf-nav-v" }, "—");
    const sh = reportShell(v, navigator(t("Navegador de risco", "Risk Navigator"), st.apply,
      navSec(t("Definição do relatório", "Report Definition"), ...bookRows(),
        navRow("Benchmark", "Ibovespa"),
        navRow(t("Data-base", "As of"), asOf, t("Último fechamento usado", "Last close used")),
        navRow(t("Confiança", "Confidence"), st.seg("conf", CONFS.map((c) => [c, `${c}%`]))),
        navRow(t("Horizonte", "Horizon"), st.seg("hz", HORIZONS.map((h) => [h, t(h === "1D" ? "1 dia" : "10 dias", h === "1D" ? "1 day" : "10 days")]))),
        navRow(t("Janela", "Window"), st.seg("window", WINDOWS.map((w) => [w, w, t("Janela de retornos", "Return window")])))),
      st.foot));
    sh.into(() => loading(v, t("preços das posições e Ibovespa", "holding prices and Ibovespa")));
    try {
      const d: any = await apiContract("risk.v1", `/api/risk?${qs({ conf, horizon: hz === "10D" ? 10 : 1, window })}`, { signal: v.signal });
      if (d.empty) return sh.into(() => emptyState(v, "Sem posições — registre operações em LEDGER", "No holdings — record trades in LEDGER", ["LEDGER"]));
      const m = d.metrics;
      const h = d.horizon;
      const hzLabel = t(h === 1 ? "1 dia" : `${h} dias`, h === 1 ? "1 day" : `${h} days`);
      const confLabel = `${num(d.conf * 100, d.conf * 100 % 1 ? 1 : 0)}%`;

      const varCols: Col<any>[] = [
        { key: "conf", label: t("Confiança", "Confidence"), fmt: (x) => `${num(x * 100, x * 100 % 1 ? 1 : 0)}%` },
        { key: "horizon", label: t("Horizonte", "Horizon"), num: true, fmt: (x) => t(x === 1 ? "1 dia" : `${x} dias`, x === 1 ? "1 day" : `${x} days`) },
        { key: "hist_var", label: t("VaR hist.", "Hist. VaR"), num: true, fmt: (x) => pct(x, 2) },
        { key: "hist_var_brl", label: "R$", num: true, fmt: (x) => big(x) },
        { key: "hist_es", label: t("ES hist.", "Hist. ES"), num: true, fmt: (x) => pct(x, 2) },
        { key: "hist_es_brl", label: "R$", num: true, fmt: (x) => big(x) },
        { key: "param_var", label: t("VaR param.", "Param. VaR"), num: true, fmt: (x) => pct(x, 2) },
        { key: "param_var_brl", label: "R$", num: true, fmt: (x) => big(x) },
        { key: "param_es", label: t("ES param.", "Param. ES"), num: true, fmt: (x) => pct(x, 2) },
        { key: "param_es_brl", label: "R$", num: true, fmt: (x) => big(x) },
      ];
      const posCols: Col<any>[] = [
        { key: "ticker", label: "Ticker", title: (r) => (r.modelled ? undefined : t("Histórico curto: fora da estatística de retornos", "Short history: outside the return statistics")) },
        { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pct(x, 1) },
        { key: "mv", label: t("Valor (R$)", "Value (R$)"), num: true, fmt: (x) => big(x) },
        { key: "price", label: t("Preço", "Price"), num: true, fmt: (x, r) => `${num(x, 2)}${r.currency === "USD" ? " ¹" : ""}`,
          title: (r) => `${date(r.price_date)}${r.currency === "USD" ? t(" · convertido pela PTAX", " · converted at PTAX") : ""}` },
        { key: "vol", label: t("Vol. anual", "Ann. vol"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 1)) },
        { key: "beta", label: "Beta", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
        { key: "risk_share", label: t("% do risco", "% of risk"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 1)),
          headTitle: t("Participação na volatilidade (Euler): peso × covariância com a carteira ÷ variância da carteira",
                       "Share of volatility (Euler): weight × covariance with the portfolio ÷ portfolio variance") },
        { key: "cvar_brl", label: t(`VaR comp. ${confLabel}`, `Comp. VaR ${confLabel}`), num: true, fmt: (x) => (x == null ? "—" : big(x)),
          headTitle: t(`Contribuição para o VaR paramétrico de ${hzLabel} (R$); soma = VaR`, `Contribution to the ${hzLabel} parametric VaR (R$); sums to VaR`) },
        { key: "es_contrib_brl", label: t("ES hist. (R$)", "Hist. ES (R$)"), num: true, fmt: (x) => (x == null ? "—" : big(x)),
          headTitle: t("Perda média da posição nos piores dias da carteira; soma = ES histórico", "Holding's mean loss on the portfolio's worst days; sums to historical ES") },
      ];
      const scCols: Col<any>[] = [
        { key: "name", label: t("Cenário", "Scenario"), raw: (r) => t(r.pt, r.en), fmt: (_, r) => t(r.pt, r.en) },
        { key: "window", label: t("Janela / choque", "Window / shock"), width: "170px", raw: (r) => r.start ?? r.shock,
          fmt: (_, r) => (r.kind === "historical" ? `${date(r.start)} → ${date(r.end)}` : signed(r.shock, 0)) },
        { key: "bench_ret", label: "Ibovespa", num: true, width: "90px", fmt: (x, r) => (r.kind === "historical" ? signed(x) : "—"), cls: (x) => signClass(x) },
        { key: "pnl_pct", label: t("Carteira %", "Portfolio %"), num: true, width: "95px", fmt: (x) => signed(x), cls: (x) => signClass(x) },
        { key: "pnl_brl", label: "R$", num: true, width: "90px", fmt: (x) => (x == null ? "—" : big(x)), cls: (x) => signClass(x) },
        { key: "basis", label: t("Base", "Basis"), width: "190px",
          raw: (r) => (r.kind === "historical" ? `${r.n_hist}/${r.n_proxy}` : ""),
          fmt: (_, r) => r.kind === "historical"
            ? t(`${r.n_hist} hist. · ${r.n_proxy} via beta${r.missing.length ? ` · sem dado: ${r.missing.join(", ")}` : ""}`,
                `${r.n_hist} hist. · ${r.n_proxy} via beta${r.missing.length ? ` · no data: ${r.missing.join(", ")}` : ""}`)
            : r.beta_assumed_1?.length ? t(`beta 1 assumido: ${r.beta_assumed_1.join(", ")}`, `beta 1 assumed: ${r.beta_assumed_1.join(", ")}`) : "" },
      ];

      const notes = [
        t(`Janela ${date(d.since)} → ${date(d.until)}, ${d.n_obs} retornos diários; ${pct(d.coverage, 0)} do valor modelado (VaR em R$ sobre R$ ${big(d.value_modelled)}).`,
          `Window ${date(d.since)} → ${date(d.until)}, ${d.n_obs} daily returns; ${pct(d.coverage, 0)} of value modelled (R$ VaR on R$ ${big(d.value_modelled)}).`),
        d.short_history.length ? t(`Histórico curto (fora do VaR): ${d.short_history.join(", ")}.`, `Short history (outside VaR): ${d.short_history.join(", ")}.`) : "",
        d.unpriced.length ? t(`Sem preço: ${d.unpriced.join(", ")}.`, `No price: ${d.unpriced.join(", ")}.`) : "",
        d.excluded.length ? t(`Fora (moeda sem conversão): ${d.excluded.join(", ")}.`, `Excluded (currency not converted): ${d.excluded.join(", ")}.`) : "",
        !d.bench ? t("Sem Ibovespa na janela: beta indisponível; choques usam beta 1.", "No Ibovespa in the window: beta unavailable; shocks use beta 1.") : "",
        d.fx_note ? t(`¹ ${d.fx_note}.`, "¹ USD converted at the PTAX closing (sell) rate.") : "",
        Object.keys(d.errors).length ? t(`Erros: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}.`,
                                         `Errors: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}.`) : "",
        t("Estresse e choques são aproximações: retorno ponta a ponta das posições de hoje, sem liquidez nem rebalanceamento; posições sem histórico na janela usam beta × Ibovespa.",
          "Stress and shocks are approximations: end-to-end returns of today's holdings, no liquidity or rebalancing; holdings without history in the window use beta × Ibovespa."),
      ].filter(Boolean).join(" ");

      const hist = t("Histórico", "Historical"), param = t("Paramétrico", "Parametric");
      const VG: Record<string, string> = { hist_var: hist, hist_var_brl: hist, hist_es: hist, hist_es_brl: hist,
        param_var: param, param_var_brl: param, param_es: param, param_es_brl: param };
      const PG: Record<string, string> = { weight: t("Posição", "Position"), mv: t("Posição", "Position"), price: t("Posição", "Position"),
        vol: t("Risco", "Risk"), beta: t("Risco", "Risk"), risk_share: t("Risco", "Risk"), cvar_brl: t("Contribuição", "Contribution"), es_contrib_brl: t("Contribuição", "Contribution") };
      const SG: Record<string, string> = { bench_ret: t("Retorno", "Return"), pnl_pct: t("Retorno", "Return"), pnl_brl: t("Retorno", "Return") };
      sh.show(el("div", { class: "pf-page" },
        el("div", { class: "kpis sm" },
          chip(t("Valor", "Value"), brl(d.value)),
          chip(`VaR ${confLabel} ${hzLabel}`, `${brl(m.var_hist_brl)} · ${pct(m.var_hist, 2)}`, "down", t("Histórico", "Historical")),
          chip(`ES ${confLabel}`, `${brl(m.es_hist_brl)} · ${pct(m.es_hist, 2)}`, "down", t("Histórico", "Historical")),
          chip(t("VaR param.", "Param. VaR"), `${brl(m.var_param_brl)} · ${pct(m.var_param, 2)}`, "", t("Normal, média zero", "Normal, zero mean")),
          chip(t("Vol. anual", "Ann. vol"), pct(m.vol, 1)),
          chip("Beta", m.beta == null ? "—" : num(m.beta, 2), "", m.r2 == null ? undefined : `R² ${num(m.r2, 2)} · ${t("ajustado", "adjusted")} ${num(m.beta_adj, 2)}`),
          chip(t("Queda máx.", "Max DD"), pct(m.max_drawdown, 1), "down", t("Carteira simulada com os pesos de hoje na janela", "Simulated portfolio, today's weights, over the window")),
          chip(t("Retorno na janela", "Window return"), signed(m.window_return), signClass(m.window_return))),
        card(t("VaR e Expected Shortfall", "VaR and Expected Shortfall"), null,
          groupHead(table(d.var_table, varCols, { rowClass: (r) => (r.conf === d.conf && r.horizon === d.horizon ? "risk-total" : "") }), varCols, (k) => VG[k] ?? null)),
        card(t("Posições e contribuição para o risco", "Holdings and risk contribution"), null,
          findable(groupHead(table(d.positions, shownCols("RISK", posCols), { sortable: true, rowClass: (r) => (r.modelled ? "" : "risk-muted") }), shownCols("RISK", posCols), (k) => PG[k] ?? null))),
        card(t("Estresse", "Stress"), null, groupHead(table(d.scenarios, scCols), scCols, (k) => SG[k] ?? null)),
        el("div", { class: "note" }, notes),
        ...garchSection(d)));
      asOf.textContent = date(d.until);
      sh.bar.loaded(posCols);
      setExceptions(v, [
        ...d.short_history.map((x: string) => t(`${x}: histórico curto — fora do VaR`, `${x}: short history — outside VaR`)),
        ...d.unpriced.map((x: string) => t(`${x}: sem preço`, `${x}: no price`)),
        ...d.excluded.map((x: string) => t(`${x}: moeda sem conversão`, `${x}: currency not converted`)),
        ...(!d.bench ? [t("Ibovespa sem dados na janela: beta indisponível", "No Ibovespa in the window: beta unavailable")] : []),
        ...Object.entries(d.errors).map(([k, e]) => `${k}: ${e}`),
      ]);
      v.setExport(() => tableExport(`risco_${conf}_${hz}_${window}`, d.positions, posCols), { manifests: [d.manifest] });
      v.status({ source: t("LEDGER + preços ajustados · Ibovespa: brapi", "LEDGER + adjusted prices · Ibovespa: brapi"),
                 base: `VaR ${confLabel} · ${hzLabel} · ${window}`, badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      sh.into(() => showError(v, e));
    }
  },
});

/** "VaR condicional GARCH" (risk.garch_var): 1-day VaR/ES with each holding's GARCH σ for the next session. */
function garchSection(d: any): (HTMLElement | null)[] {
  const g = d.garch;
  const title = t("VaR condicional GARCH (1 dia)", "GARCH conditional VaR (1 day)");
  if (!g) return [];
  if (g.error) return [card(title, null, el("div", { class: "note" }, t(`Indisponível: ${g.error}`, `Unavailable: ${g.error}`)))];
  const hist = new Map((d.var_table as any[]).filter((r) => r.horizon === 1).map((r) => [r.conf, r]));
  const rows = (g.var_table as any[]).map((r) => ({ ...r, hist_var: hist.get(r.conf)?.hist_var, hist_param: hist.get(r.conf)?.param_var }));
  const cols: Col<any>[] = [
    { key: "conf", label: t("Confiança", "Confidence"), fmt: (x) => `${num(x * 100, 0)}%` },
    { key: "fhs_var", label: t("VaR FHS", "FHS VaR"), num: true, fmt: (x) => pct(x, 2),
      headTitle: t("Simulação histórica filtrada: resíduos padronizados da janela × σ GARCH de amanhã", "Filtered historical simulation: the window's standardised residuals × tomorrow's GARCH σ") },
    { key: "fhs_var_brl", label: "R$", num: true, fmt: (x) => big(x) },
    { key: "fhs_es", label: t("ES FHS", "FHS ES"), num: true, fmt: (x) => pct(x, 2) },
    { key: "fhs_es_brl", label: "R$", num: true, fmt: (x) => big(x) },
    { key: "param_var", label: t("VaR param. GARCH", "GARCH param. VaR"), num: true, fmt: (x) => pct(x, 2),
      headTitle: t("Normal com σ GARCH de cada posição e a correlação dos resíduos", "Normal with each holding's GARCH σ and the residual correlation") },
    { key: "param_var_brl", label: "R$", num: true, fmt: (x) => big(x) },
    { key: "param_es", label: t("ES param. GARCH", "GARCH param. ES"), num: true, fmt: (x) => pct(x, 2) },
    { key: "hist_var", label: t("VaR hist. (incond.)", "Hist. VaR (uncond.)"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 2)),
      headTitle: t("O VaR histórico de 1 dia da tabela acima, para comparar", "The 1-day historical VaR of the table above, for comparison") },
  ];
  const pcols: Col<any>[] = [
    { key: "ticker", label: "Ticker" },
    { key: "weight_model", label: t("Peso", "Weight"), num: true, fmt: (x) => pct(x, 1) },
    { key: "sigma_next_ann", label: t("σ GARCH amanhã", "GARCH σ tomorrow"), num: true, fmt: (x) => pct(x, 1),
      headTitle: t("σ condicional do próximo pregão, anualizado (√252)", "Next-session conditional σ, annualised (√252)") },
    { key: "sigma_window_ann", label: t("σ da janela", "Window σ"), num: true, fmt: (x) => pct(x, 1) },
    { key: "ratio", label: t("GARCH / janela", "GARCH / window"), num: true, fmt: (x) => (x == null ? "—" : `${num(x, 2)}×`),
      cls: (x) => (x == null ? "" : x > 1.15 ? "down" : x < 0.85 ? "up" : "") },
    { key: "persistence", label: "α+β", num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
    { key: "risk_share", label: t("% do risco", "% of risk"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 1)) },
    { key: "method", label: t("Método", "Method"), fmt: (x) => (x === "sample" ? t("σ amostral (sem GARCH)", "sample σ (no GARCH)") : x === "qmle" ? "QMLE" : t("alvo de variância", "variance targeting")) },
  ];
  const note = [
    t(`σ da carteira hoje (GARCH): ${pct(g.sigma_ann, 1)} a.a. vs ${pct(g.sigma_window_ann, 1)} na janela. GARCH(1,1) ajustado em até ${g.fit_years} anos dos retornos em R$ de cada posição; resíduos e correlação na janela ${date(g.since)} → ${date(g.until)} (${g.n_obs} dias). FHS: cenário_t = Σ wᵢ σᵢ,amanhã zᵢ,t; paramétrico: σ_p = √(w′DRDw), correlação constante dos resíduos. Média zero, só 1 dia.`,
      `Portfolio σ today (GARCH): ${pct(g.sigma_ann, 1)} p.a. vs ${pct(g.sigma_window_ann, 1)} over the window. GARCH(1,1) fitted on up to ${g.fit_years} years of each holding's BRL returns; residuals and correlation over ${date(g.since)} → ${date(g.until)} (${g.n_obs} days). FHS: scenario_t = Σ wᵢ σᵢ,tomorrow zᵢ,t; parametric: σ_p = √(w′DRDw), constant residual correlation. Zero mean, 1 day only.`),
    g.fallback?.length ? t(`Sem GARCH (σ amostral da janela): ${g.fallback.map((f: any) => `${f.ticker} (${f.reason})`).join("; ")}.`,
                           `No GARCH (window sample σ): ${g.fallback.map((f: any) => `${f.ticker} (${f.reason})`).join("; ")}.`) : "",
  ].filter(Boolean).join(" ");
  const fhs = t("Simulação histórica filtrada", "Filtered historical simulation"), gp = t("Paramétrico GARCH", "GARCH parametric");
  const G: Record<string, string> = { fhs_var: fhs, fhs_var_brl: fhs, fhs_es: fhs, fhs_es_brl: fhs, param_var: gp, param_var_brl: gp, param_es: gp,
    hist_var: t("Incondicional", "Unconditional") };
  return [card(title, null, groupHead(table(rows, cols, {}), cols, (k) => G[k] ?? null)),
    card(t("σ GARCH por posição", "GARCH σ by holding"), null, table(g.positions, pcols, { sortable: true })),
    el("div", { class: "note" }, note)];
}

// ------------------------------------------------------------------ ATTR

const PERIODS = ["1M", "3M", "6M", "YTD", "12M", "ALL"];

register({
  name: "ATTR",
  title: ["Atribuição de desempenho", "Performance attribution"],
  tails: PERIODS,
  usage: "ATTR [1M|3M|6M|YTD|12M|ALL]",
  help: [
    "Atribuição Brinson–Fachler da carteira do LEDGER contra o Ibovespa, por setor: alocação (peso diferente em setores que foram melhor ou pior que o índice), seleção (ativos melhores ou piores dentro do setor) e interação. Calculada dia a dia com os pesos do início de cada dia e encadeada pelo método de Cariño, de modo que a soma dos efeitos é exatamente o retorno ativo composto (carteira − índice). A carteira são os ativos em reais em carteira a cada dia, a preços ajustados por proventos (sem caixa, aportes nem o movimento entre o preço da operação e o fechamento — pode diferir do TWR do PERF). O índice é a carteira teórica de hoje da B3 levada para trás com os preços de cada ação (quantidades constantes: rebalanceamentos quadrimestrais não são refeitos); o retorno reconstruído aparece ao lado do ^BVSP publicado. Setores da lista de ativos da brapi, iguais para os dois lados; desconhecido = Outros (setor fora do índice: o excesso todo aparece como interação). Sem dados dos constituintes, mostra só o retorno ativo total contra o Ibovespa (sem setores).",
    "Brinson–Fachler attribution of the LEDGER portfolio against the Ibovespa, by sector: allocation (over/underweighting sectors that beat or lagged the index), selection (better or worse stocks within a sector) and interaction. Computed daily with start-of-day weights and linked with Cariño's method, so the effects add up exactly to the compounded active return (portfolio − index). The portfolio is the BRL securities held each day at dividend-adjusted prices (no cash, flows or the move from trade price to the close — it can differ from PERF's TWR). The index is B3's theoretical portfolio of today carried back with each stock's prices (constant quantities: the four-monthly rebalancings are not replayed); the reconstructed return is shown beside the published ^BVSP. Sectors from brapi's asset list, the same for both sides; unknown = Outros (a sector outside the index shows its whole excess as interaction). Without constituent data, only the total active return vs the Ibovespa is shown (no sectors).",
  ],
  async render(v) {
    const period = v.ctx.tails.find((x) => PERIODS.includes(x)) ?? "12M";
    v.tool.replaceChildren(withBar(v, { title: t("Atribuição de desempenho", "Performance Attribution"), cmds: SUITE_CMDS("ATTR") }, suiteTabs(v, "ATTR")));
    const st = staged({ period }, (s) => v.retail([s.period]));
    const asOf = el("span", { class: "pf-nav-v" }, "—");
    const sh = reportShell(v, navigator(t("Navegador de atribuição", "Attribution Navigator"), st.apply,
      navSec(t("Definição do relatório", "Report Definition"), ...bookRows(),
        navRow("Benchmark", "Ibovespa"),
        navRow(t("Data-base", "As of"), asOf),
        navRow(t("Período", "Period"), st.seg("period", PERIODS.map((p) => [p, p === "ALL" ? t("Início", "Inception") : p])))),
      navSec(t("Classificação", "Classification"),
        el("select", { class: "field sm", disabled: true, title: t("Única classificação com dados para os dois lados", "The only classification with data for both sides") },
          el("option", {}, t("Setor (brapi)", "Sector (brapi)")))),
      st.foot));
    sh.into(() => loading(v, t("preços da carteira e dos constituintes do Ibovespa", "portfolio and Ibovespa constituent prices")));
    try {
      const d = await api(`/api/attr?${qs({ period })}`, { signal: v.signal });
      if (d.empty) return sh.into(() => emptyState(v, "Sem operações em reais no LEDGER", "No BRL trades in LEDGER", ["LEDGER"]));
      const sectors = d.mode === "sectors";
      const eff = (key: string, label: string, title: string): Col<any> =>
        ({ key, label, num: true, heat: true, fmt: (x) => signed(x), headTitle: title });
      const cols: Col<any>[] = [
        { key: "sector", label: t("Setor", "Sector"), fmt: (x) => sectorName(x), raw: (r) => r.sector },
        { key: "wp", label: t("Peso cart.", "Port. wt"), num: true, width: "80px", fmt: (x) => pct(x, 1), headTitle: t("Peso médio no período", "Average weight over the period") },
        ...(sectors ? [{ key: "wb", label: t("Peso Ibov", "Ibov wt"), num: true, width: "80px", fmt: (x: any) => pct(x, 1) } as Col<any>] : []),
        { key: "rp", label: t("Ret. cart.", "Port. ret"), num: true, width: "80px", fmt: (x) => signed(x), cls: (x) => signClass(x),
          headTitle: t("Retorno composto do setor nos dias em carteira", "Sector's compounded return on days held") },
        ...(sectors ? [
          { key: "rb", label: t("Ret. Ibov", "Ibov ret"), num: true, width: "80px", fmt: (x: any) => signed(x), cls: (x: any) => signClass(x) } as Col<any>,
          eff("allocation", t("Alocação", "Allocation"), "(w_p − w_b)(r_b,s − R_b)"),
          eff("selection", t("Seleção", "Selection"), "w_b (r_p,s − r_b,s)"),
          eff("interaction", t("Interação", "Interaction"), "(w_p − w_b)(r_p,s − r_b,s)"),
          eff("total", "Total", t("Soma dos efeitos (p.p. do retorno ativo)", "Sum of effects (pp of active return)")),
        ] : []),
      ];
      const totalRow = { sector: "Total", wp: d.rows.reduce((s: number, r: any) => s + r.wp, 0), wb: d.rows.reduce((s: number, r: any) => s + r.wb, 0),
                         rp: d.port_ret, rb: d.bench_ret, ...(d.totals ?? {}), _total: true };
      const rows = sectors ? [...d.rows, totalRow] : d.rows;
      const holdCols: Col<any>[] = [
        { key: "ticker", label: "Ticker", width: "90px" },
        { key: "sector", label: t("Setor (brapi)", "Sector (brapi)"), fmt: (x) => sectorName(x), raw: (r) => r.sector },
        { key: "qty", label: t("Qtde.", "Qty"), num: true, width: "100px", fmt: (x) => num(x, x % 1 ? 2 : 0) },
      ];
      const notes = [
        t(`${d.n_days} pregões, ${date(d.since)} → ${date(d.until)}.`, `${d.n_days} sessions, ${date(d.since)} → ${date(d.until)}.`),
        sectors ? t(`Ibovespa reconstruído com a carteira teórica de hoje (${d.bench_source}; ${pct(d.bench_coverage, 0)} do índice com preço): ${signed(d.bench_ret)} vs ${signed(d.bench_published)} publicado — diferença ${signed(d.bench_gap)} é o erro da aproximação (quantidades constantes).`,
                    `Ibovespa rebuilt from today's theoretical portfolio (${d.bench_source}; ${pct(d.bench_coverage, 0)} of the index priced): ${signed(d.bench_ret)} vs ${signed(d.bench_published)} published — the ${signed(d.bench_gap)} gap is the approximation error (constant quantities).`)
          : t("Benchmark = Ibovespa total publicado (sem setores): só o retorno ativo total é atribuível.", "Benchmark = published Ibovespa total (no sectors): only the total active return is attributable."),
        t("Carteira = ativos em reais a preços ajustados, sem caixa e sem o movimento do dia da operação; pode diferir do TWR do PERF.",
          "Portfolio = BRL securities at adjusted prices, no cash and no trade-day move; may differ from PERF's TWR."),
        d.sector_source ? t(`Setores: ${d.sector_source}; desconhecido = Outros.`, `Sectors: ${d.sector_source}; unknown = Outros.`)
          : t("Lista de setores indisponível: tudo em Outros.", "Sector list unavailable: everything in Outros."),
        ...d.notes,
        d.missing_prices.length ? t(`Sem preço em parte do período: ${d.missing_prices.join(", ")}.`, `Missing prices in part of the period: ${d.missing_prices.join(", ")}.`) : "",
        d.excluded.length ? t(`Fora (outra moeda): ${d.excluded.join(", ")}.`, `Excluded (other currency): ${d.excluded.join(", ")}.`) : "",
        Object.keys(d.errors).length ? t(`Erros: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}.`,
                                         `Errors: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}.`) : "",
      ].filter(Boolean).join(" ");
      const tt = d.totals ?? {};
      // On screen (reference 5): Total first, then the sector rows, each opening onto its current holdings;
      // "% Wgt" / Return / Effects → the period → Port / Bmrk / Diff. The export keeps the columns and order above.
      const pLabel = period === "ALL" ? t("Início", "Inception") : period;
      const W = t("% Peso", "% Wgt"), R = t("Retorno", "Return"), E = t("Efeitos (p.p.)", "Effects (pp)");
      const AG: Record<string, string[]> = { wp: [W, pLabel], wb: [W, pLabel], wd: [W, pLabel], rp: [R, pLabel], rb: [R, pLabel], rd: [R, pLabel],
        allocation: [E, pLabel], selection: [E, pLabel], interaction: [E, pLabel], total: [E, pLabel] };
      const sp = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, 2)}`);
      const viewCols: Col<any>[] = [
        { key: "sector", label: t("Classe", "Class"), fmt: (x, r) => (r._total ? t("Total", "Total") : sectorName(x)), raw: (r) => r.sector },
        { key: "wp", label: "Port", num: true, fmt: (x) => num(x * 100, 2), headTitle: t("Peso médio no período", "Average weight over the period") },
        ...(sectors ? [
          { key: "wb", label: t("Ibov", "Bmrk"), num: true, fmt: (x: any) => num(x * 100, 2) } as Col<any>,
          { key: "wd", label: "Diff", num: true, raw: (r: any) => r.wp - r.wb, fmt: (_: any, r: any) => sp(r.wp - r.wb), cls: (_: any, r: any) => signClass(r.wp - r.wb) } as Col<any>,
        ] : []),
        { key: "rp", label: "Port", num: true, fmt: (x) => sp(x), cls: (x) => signClass(x), headTitle: t("Retorno composto do setor nos dias em carteira", "Sector's compounded return on days held") },
        ...(sectors ? [
          { key: "rb", label: t("Ibov", "Bmrk"), num: true, fmt: (x: any) => sp(x), cls: (x: any) => signClass(x) } as Col<any>,
          { key: "rd", label: "Diff", num: true, raw: (r: any) => (r.rp == null || r.rb == null ? null : r.rp - r.rb),
            fmt: (_: any, r: any) => (r.rp == null || r.rb == null ? "—" : sp(r.rp - r.rb)), cls: (_: any, r: any) => signClass(r.rp == null || r.rb == null ? null : r.rp - r.rb) } as Col<any>,
          ...cols.filter((c) => ["allocation", "selection", "interaction", "total"].includes(c.key)).map((c) => ({ ...c, fmt: (x: any) => sp(x) })),
        ] : []),
      ];
      const shown = shownCols("ATTR", viewCols);
      const viewRows = sectors ? [totalRow, ...d.rows] : d.rows;
      const held = (s: string) => (d.holdings as any[]).filter((h) => h.sector === s);
      const sectorTbl = expandable(groupHead(table(viewRows, shown, { rowClass: (r) => (r._total ? "risk-total" : "") }), shown, (k) => AG[k] ?? null),
        (i) => (viewRows[i]._total ? [] : held(viewRows[i].sector).map((h) => el("tr", {},
          el("td", { class: "pf-cl" }, h.ticker),
          el("td", { class: "pf-cn", colspan: String(shown.length - 1) }, `${t("Qtde.", "Qty")} ${num(h.qty, h.qty % 1 ? 2 : 0)}`)))));
      sectorTbl.classList.add("pf-find");
      const recon = d.benchmark_reconstruction;
      const approxBanner = recon?.approximate
        ? el("div", { class: "note warn" },
            el("span", { class: "badge warn" }, t("Benchmark aproximado (carteira atual)", "Approximate benchmark (current constituents)")),
            " ",
            t(recon.caveat_pt, recon.caveat_en),
            recon.approximation_gap != null
              ? ` ${t("Diferença vs publicado", "Gap vs published")}: ${signed(recon.approximation_gap)}.`
              : "")
        : null;
      const reconNotes = Array.isArray(d.reconciliation_notes) && d.reconciliation_notes.length
        ? d.reconciliation_notes.map((n: any) => el("div", {}, t(n.pt, n.en)))
        : [];
      sh.show(el("div", { class: "pf-page" },
        approxBanner,
        el("div", { class: "kpis sm" },
          chip(t("Carteira", "Portfolio"), signed(d.port_ret), signClass(d.port_ret)),
          chip(sectors ? t("Ibovespa (reconstr.)", "Ibovespa (rebuilt)") : "Ibovespa", signed(d.bench_ret), signClass(d.bench_ret)),
          chip(t("Ativo", "Active"), signed(d.active), signClass(d.active)),
          sectors ? chip(t("Alocação", "Allocation"), signed(tt.allocation), signClass(tt.allocation)) : null,
          sectors ? chip(t("Seleção", "Selection"), signed(tt.selection), signClass(tt.selection)) : null,
          sectors ? chip(t("Interação", "Interaction"), signed(tt.interaction), signClass(tt.interaction)) : null,
          sectors && d.bench_published != null ? chip(t("^BVSP publicado", "^BVSP published"), signed(d.bench_published)) : null),
        card(sectors ? t("Atribuição por setor — abra um setor para ver as posições", "Attribution by sector — open a sector for its holdings")
          : t("Carteira por setor", "Portfolio by sector"), null, sectorTbl),
        card(t("Classificação das posições atuais", "Current holdings classification"), null, findable(table(d.holdings, holdCols))),
        el("div", { class: "note" }, notes, ...reconNotes)));
      asOf.textContent = date(d.until);
      sh.bar.loaded(viewCols);
      setExceptions(v, [
        ...d.missing_prices.map((x: string) => t(`${x}: sem preço em parte do período`, `${x}: missing prices in part of the period`)),
        ...d.excluded.map((x: string) => t(`${x}: outra moeda — fora`, `${x}: other currency — excluded`)),
        ...(d.holdings as any[]).filter((h) => !h.sector || h.sector === "Outros").map((h) => t(`${h.ticker}: sem setor (Outros)`, `${h.ticker}: no sector (Outros)`)),
        ...Object.entries(d.errors).map(([k, e]) => `${k}: ${e}`),
      ]);
      v.setExport(() => tableExport(`atribuicao_${period}`, rows, cols));
      v.status({ source: [t("LEDGER + preços ajustados", "LEDGER + adjusted prices"), d.bench_source, d.sector_source].filter(Boolean).join(" · "),
                 base: `Brinson–Fachler · ${d.bench_label} · ${period}`, badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      sh.into(() => showError(v, e));
    }
  },
});
