// RISK: VaR/ES, beta, volatility, risk contributions and stress of the LEDGER holdings.
// (ATTR, the attribution report, lives in attr.ts.)
// Layout of reference 5 (portfolio.ts helpers, portfolio2.css): the suite's page tabs, a navigator with the report
// definition, KPI cards and grouped tables; totals rows (.risk-total) and short-history rows (.risk-muted) there too.
import { apiContract, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { el, emptyState, loading, showError, table, tableExport, type Col } from "../ui";
import { bookRows, card, findable, groupHead, kpiCard, navigator, navRow, navSec, reportShell, setExceptions, shownCols, staged, SUITE_CMDS, suiteTabs } from "./portfolio";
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
