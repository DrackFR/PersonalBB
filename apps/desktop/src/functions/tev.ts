// TEV: ex-ante active risk (tracking error) of the LEDGER portfolio — or a saved POPT proposal — against a B3 index on the
// PBB-BR1 factor model (worker tev.py, riskmodel.py). Layout of the reference "Tracking Error" screen: the suite's page
// tabs, a navigator, the big-figure strip (Total Active Risk, Factor % / Idiosyncratic %, Beta), three Top CTEV bar cards
// (factor group, classification, security), then sub-tabs Overview | Factor Risk | Idiosyncratic | Custom | Historical |
// Risk Change. CTEV is shown in TE points (share × TE: the contributions add up to the TE) and as % of TE.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, loading, showError, table, tableExport, type Col } from "../ui";
import { withBar } from "./actbar";
import { bigStat, hbars, kvBars, kvTable, lineChart, refPanel, SERIES, SLOW_MS, subTabs, sumBox, sumRow } from "./pachart";
import { PA_BENCHES, wsPair, wsSync } from "./paws";
import { card, childRow, excLine, expandable, findable, groupHead, navigator, navRow, navSec, regionToggle, reportShell, shownCols, staged, SUITE_CMDS, suiteTabs } from "./portfolio";

export const BENCHES = PA_BENCHES;
const SUBS: [id: string, pt: string, en: string][] = [
  ["OVERVIEW", "Visão geral", "Overview"], ["FACTOR", "Risco de fatores", "Factor Risk"], ["IDIO", "Idiossincrático", "Idiosyncratic"],
  ["CUSTOM", "Personalizado", "Custom"], ["HIST", "Histórico", "Historical"], ["CHANGE", "Mudança de risco", "Risk Change"],
];
const GROUPINGS: [id: string, tail: string, pt: string, en: string][] = [
  ["sector", "SECTOR", "Setor", "Sector"], ["asset_class", "CLASS", "Classe de ativo", "Asset class"],
  ["ccy", "CCY", "Moeda", "Currency"], ["size", "SIZE", "Quintil de tamanho", "Size quintile"],
];
/** POPT's "Analyze in TEV": the workspace's current tab shows this proposal (popt.ts). */
export const showProposal = (name: string) => wsSync({ pf: `proposal:${name}` });

const sp = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const ex = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 2)}`);
const nm = (o: { pt: string; en: string }) => t(o.pt, o.en);
const secName = (s: any) => (Array.isArray(s) ? t(s[1], s[2]) : s ?? "—");

register({
  name: "TEV",
  title: ["Risco ativo (tracking error)", "Active risk (tracking error)"],
  tails: [...BENCHES.map((b) => b[0]), ...SUBS.map((s) => s[0]), ...GROUPINGS.map((g) => g[1])],
  usage: "TEV [IBOV|IBXX|SMLL|…] [OVERVIEW|FACTOR|IDIO|CUSTOM|HIST|CHANGE] [SECTOR|CLASS|CCY|SIZE]",
  help: [
    "Risco ativo ex-ante (tracking error) da carteira do LEDGER — ou de uma proposta salva no POPT — contra um índice da B3, pelo modelo de fatores PBB-BR1: mercado, S&P 500 e dólar (fatores observados), setores da B3 e 11 estilos (tamanho, beta, momento, volatilidade, reversão, liquidez, valor, lucro/preço, dividendos, rentabilidade, crescimento), regressão transversal diária ponderada por √valor de mercado, covariância EWMA (meia-vida 90 pregões) e risco específico encolhido para a mediana do setor. TE² = a′XFX′a + Σa²s² (a = peso ativo). CTEV = contribuição de cada fator, grupo, classe ou ativo para o TE (somam o TE), também em % do TE; beta ex-ante e volatilidades totais pelo modelo. Abas: Visão geral, Risco de fatores (exposições ativas, volatilidade e CTEV por fator; detalhes e correlações do modelo), Idiossincrático (risco específico por ativo), Personalizado (classificação à escolha: setor, classe, moeda, quintil de tamanho), Histórico (o mesmo relatório em cada instantâneo do modelo, ≈ mensal em 1 ano, com a carteira da época) e Mudança de risco (de uma data a hoje, separando o efeito das posições e do modelo). Ativos fora da B3 entram pelos fatores observados (S&P 500, dólar); demais ativos brasileiros por betas de série temporal.",
    "Ex-ante active risk (tracking error) of the LEDGER portfolio — or a proposal saved in POPT — against a B3 index, on the PBB-BR1 factor model: market, S&P 500 and US dollar (observed factors), B3 sectors and 11 styles (size, beta, momentum, volatility, reversal, liquidity, value, earnings yield, dividends, profitability, growth), daily cross-sectional regression weighted by √market cap, EWMA covariance (90-session half-life) and specific risk shrunk to the sector median. TE² = a′XFX′a + Σa²s² (a = active weight). CTEV = each factor's, group's, class's or asset's contribution to TE (they add up to TE), also as % of TE; ex-ante beta and total volatilities from the model. Tabs: Overview, Factor Risk (active exposures, volatility and CTEV per factor; model details and correlations), Idiosyncratic (specific risk per asset), Custom (any classification: sector, asset class, currency, size quintile), Historical (the same report at each model snapshot, ≈ monthly over a year, with the portfolio held then) and Risk Change (from a date to today, split into holdings and model effects). Non-B3 assets enter through the observed factors (S&P 500, USD); other Brazilian assets through time-series betas.",
  ],
  async render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const bench = tails.find((x) => BENCHES.some((b) => b[0] === x)) ?? wsPair().bench;
    const sub = tails.find((x) => SUBS.some((s) => s[0] === x)) ?? "OVERVIEW";
    const group = GROUPINGS.find((g) => tails.includes(g[1]))?.[0] ?? "sector";
    const from = v.ctx.tails.find((x) => /^\d{4}-\d{2}-\d{2}$/.test(x));
    const portfolio = wsPair().pf;
    wsSync({ bench });
    const tailsOf = (s: Record<string, string>) => [s.bench, s.sub, GROUPINGS.find((g) => g[0] === s.group)?.[1] ?? "SECTOR", ...(s.from ? [s.from] : [])];
    v.tool.replaceChildren(withBar(v, { title: t("Risco ativo", "Tracking Error"), cmds: SUITE_CMDS("TEV") }, suiteTabs(v, "TEV")));
    const st = staged({ bench, group, portfolio, sub, from: from ?? "" }, (s) => { wsSync({ pf: s.portfolio, bench: s.bench }); v.retail(tailsOf(s)); });
    const asOf = el("span", { class: "pf-nav-v" }, "—");
    const pfSel = el("select", { class: "field sm", onchange: () => st.set("portfolio", pfSel.value) },
      el("option", { value: "ledger", selected: portfolio === "ledger" }, t("LEDGER (todas as contas)", "LEDGER (all accounts)"))) as HTMLSelectElement;
    if (portfolio !== "ledger") pfSel.append(el("option", { value: portfolio, selected: true }, `POPT · ${portfolio.slice(9)}`));
    api("/api/popt/tasks", { signal: v.signal }).then((r: any) => {
      for (const it of r.items ?? []) {
        const val = `proposal:${it.name}`;
        if (!it.last_run || val === portfolio) continue;
        pfSel.append(el("option", { value: val }, `POPT · ${it.name}`));
      }
    }).catch(() => undefined);
    const fromSel = el("select", { class: "field sm", disabled: true, onchange: () => st.set("from", fromSel.value) },
      el("option", { value: "" }, t("instantâneo anterior", "previous snapshot"))) as HTMLSelectElement;
    const sh = reportShell(v, navigator(t("Navegador de risco ativo", "Tracking Error Navigator"), st.apply,
      navSec(t("Definição do relatório", "Report Definition"),
        navRow(t("Carteira", "Portfolio"), pfSel, t("LEDGER ou a última proposta de uma tarefa do POPT", "LEDGER or the last proposal of a POPT task")),
        navRow(t("Moeda", "Currency"), "BRL"),
        navRow("Benchmark", st.select("bench", BENCHES.map(([c, pt, en]) => [c, t(pt, en)]))),
        navRow(t("Modelo de risco", "Risk model"), "PBB-BR1", t("Modelo de fatores fundamental da B3 (riskmodel.py)", "B3 fundamental factor model (riskmodel.py)")),
        navRow(t("Data-base", "As of"), asOf)),
      navSec(t("Classificação", "Classification"), st.select("group", GROUPINGS.map(([id, , pt, en]) => [id, t(pt, en)]))),
      navSec(t("Mudança de risco", "Risk change"), navRow(t("Desde", "From"), fromSel)),
      st.foot), "TEV", { csv: false, find: false });
    sh.into(() => loading(v, t("modelo de fatores PBB-BR1, carteira e índice", "PBB-BR1 factor model, portfolio and index")));
    try {
      const d: any = await api(`/api/tev?${qs({ bench, group, portfolio, from })}`, { signal: v.signal, timeoutMs: SLOW_MS });
      if (d.empty) return sh.into(() => emptyState(v, "Sem posições — registre operações em LEDGER ou rode uma tarefa no POPT", "No holdings — record trades in LEDGER or run a POPT task", ["LEDGER", "POPT"]));
      asOf.textContent = date(d.as_of);
      for (const h of d.history.slice(0, -1)) fromSel.append(el("option", { value: h.date, selected: h.date === d.change?.from && !!from }, date(h.date)));
      fromSel.disabled = d.history.length < 2;
      draw(v, sh, d, sub, (s) => st.set("sub", s));
    } catch (e) {
      sh.into(() => showError(v, e));
    }
  },
});

function draw(v: View, sh: ReturnType<typeof reportShell>, d: any, sub0: string, setSub: (s: string) => void) {
  const s = d.summary, te: number = s.te;
  const pts = (share: number) => share * te;  // CTEV in TE points
  const secs: any[] = d.securities;
  const specRow = { id: "SPEC", pt: "Idiossincrático", en: "Idiosyncratic", ctev: s.spec_share };
  const groups = [...d.groups, specRow].sort((a: any, b: any) => b.ctev - a.ctev);
  // summary row of the reference: Total Active Risk (Factor % / Idiosyncratic % bars, Beta) and three Top CTEV boxes
  // with "label  value  bar" rows; CTEV in TE percentage points, as plain numbers (the titles carry the "%")
  const p2 = (x: number | null) => (x == null ? "—" : num(x * 100, 2));
  const top = (rows: any[], label: (r: any) => string, title: (r: any) => string, go: (r: any) => void) =>
    kvBars(rows.filter((r) => r.ctev > 0).slice(0, 6).map((r) => ({ label: label(r), value: pts(r.ctev), title: title(r), onclick: () => go(r) })), p2);
  const summary = sumRow("minmax(190px, 270px) repeat(3, minmax(220px, 310px))",
    sumBox(t("Risco ativo total", "Total Active Risk"),
      el("div", { class: "px-bignum", title: t("TE ex-ante anualizado", "ex-ante annualised TE") }, pct(te, 1)),
      kvBars([{ label: t("Fatores (%)", "Factor (%)"), value: s.factor_share, title: t(`${pct(s.factor_share * te, 2)} de TE`, `${pct(s.factor_share * te, 2)} of TE`), onclick: () => pick("FACTOR") },
              { label: t("Idiossincrático (%)", "Idiosyncratic (%)"), value: s.spec_share, title: t(`${pct(s.spec_share * te, 2)} de TE`, `${pct(s.spec_share * te, 2)} of TE`), onclick: () => pick("IDIO") }],
        p2, { max: 1 }),
      el("div", { class: "px-kv1", title: t(`correlação ${num(s.corr, 2)} · risco total ${pct(s.port_vol, 1)} vs ${pct(s.bench_vol, 1)}`,
                                            `correlation ${num(s.corr, 2)} · total risk ${pct(s.port_vol, 1)} vs ${pct(s.bench_vol, 1)}`) },
        el("span", {}, t("Beta (ex-ante)", "Beta (Ex-Ante)")), el("span", {}, num(s.beta, 2)))),
    sumBox(t("Top CTEV (%) por grupo de fatores", "Top CTEV (%) by Factor Group"),
      top(groups, nm, (g) => `${nm(g)}: ${pct(pts(g.ctev), 2)} · ${pct(g.ctev, 1)} ${t("do TE", "of TE")}`, (g) => pick(g.id === "SPEC" ? "IDIO" : "FACTOR"))),
    sumBox(t(`Top CTEV (%) por ${GROUPINGS.find((g) => g[0] === d.grouping)?.[2].toLowerCase() ?? "classificação"}`, `Top CTEV (%) by ${GROUPINGS.find((g) => g[0] === d.grouping)?.[3] ?? "Classification"}`),
      top(d.classes, nm, (c) => `${nm(c)}: ${pct(pts(c.ctev), 2)} · ${t("ativo", "active")} ${sp(c.active, 1)}`, () => pick("CUSTOM"))),
    sumBox(t("Top CTEV (%) por ativo", "Top CTEV (%) by Security"),
      top(secs, (x) => x.ticker, (x) => `${x.name}: ${pct(pts(x.ctev), 2)} · ${t("peso ativo", "active wgt")} ${sp(x.active, 2)}`, (x) => v.run(`${x.ticker} DESC`))));
  const exc = [
    ...d.portfolio.excluded.map((x: string) => t(`${x}: sem dados para o modelo — fora do TE`, `${x}: no model data — left out of TE`)),
    ...Object.entries(d.portfolio.missing ?? {}).filter(([x]) => d.portfolio.excluded.includes(x)).map(([x, why]) => `${x}: ${why}`),
    ...(d.portfolio.unpriced ?? []).map((x: string) => t(`${x}: sem preço`, `${x}: no price`)),
    ...(d.portfolio.excluded_ccy ?? []).map((x: string) => t(`${x}: moeda sem conversão`, `${x}: currency not converted`)),
    ...(d.bench.excluded.length ? [t(`${d.bench.name}: ${d.bench.excluded.length} membros sem dados (${d.bench.excluded.slice(0, 8).join(", ")}${d.bench.excluded.length > 8 ? "…" : ""})`,
                                    `${d.bench.name}: ${d.bench.excluded.length} members without data (${d.bench.excluded.slice(0, 8).join(", ")}${d.bench.excluded.length > 8 ? "…" : ""})`)] : []),
    ...Object.entries(d.portfolio.errors ?? {}).map(([k, e]) => `${k}: ${e}`),
  ];
  const host = el("div", { class: "pa-sub" });
  const views: Record<string, () => (HTMLElement | null)[]> = {
    OVERVIEW: () => overview(v, d, pts),
    FACTOR: () => factorRisk(v, d, pts),
    IDIO: () => idio(v, d, pts),
    CUSTOM: () => custom(v, d, pts),
    HIST: () => history(d),
    CHANGE: () => riskChange(v, d),
  };
  const tabs = subTabs(SUBS.map(([id, pt, en]) => [id, t(pt, en)]), sub0, (id) => pick(id, false));
  function pick(id: string, paintTabs = true) {
    host.replaceChildren(...(views[id] ?? views.OVERVIEW)().filter((x): x is HTMLElement => !!x));
    setSub(id);
    if (paintTabs) tabs.querySelectorAll<HTMLElement>("button").forEach((b) => b.setAttribute("aria-current", b.dataset.id === id ? "page" : "false"));
  }
  const head = el("div", { class: "px-col" }, summary,
    excLine(v, exc, el("span", {}, t(`Posições da carteira em: ${date(d.as_of)}`, `Port Holdings As Of: ${date(d.as_of)}`))));
  sh.bar.lead(regionToggle("TEV", "sum", t("Resumo", "Summary"), head));
  sh.show(el("div", { class: "pf-page" }, head, tabs, host));
  pick(sub0, false);
  const cols = secCols(pts);
  sh.bar.loaded(cols);
  v.setExport(() => tableExport(`tev_${d.bench.code}`, secs, cols));
  v.subtitle(`${d.portfolio.label} vs ${d.bench.name} · TE ${pct(te, 2)}`);
  v.status({ source: t("PBB-BR1 (preços B3, TradingView, PTAX, S&P 500) · LEDGER", "PBB-BR1 (B3 prices, TradingView, PTAX, S&P 500) · LEDGER"),
             base: `${d.model.id} · ${date(d.as_of)}`, badge: "fresh", badgeText: t("calculado", "computed") });
}

function secCols(pts: (x: number) => number): Col<any>[] {
  return [
    { key: "ticker", label: t("Ativo", "Security"), title: (r) => r.name },
    { key: "sector", label: t("Setor", "Sector"), raw: (r) => secName(r.sector), fmt: (_, r) => secName(r.sector) },
    { key: "port", label: "Port", num: true, fmt: (x) => pct(x, 2) },
    { key: "bench", label: "Bmrk", num: true, fmt: (x) => pct(x, 2) },
    { key: "active", label: t("Ativo", "Active"), num: true, fmt: (x) => sp(x, 2), cls: (x) => signClass(x) },
    { key: "total_vol", label: t("Vol total", "Total vol"), num: true, fmt: (x) => pct(x, 1) },
    { key: "spec_vol", label: t("Vol idio.", "Idio. vol"), num: true, fmt: (x) => pct(x, 1) },
    { key: "beta", label: "Beta", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
    { key: "ctev_factor", label: t("CTEV fatores", "CTEV factor"), num: true, raw: (r) => pts(r.ctev_factor), fmt: (_, r) => pct(pts(r.ctev_factor), 2) },
    { key: "ctev_spec", label: t("CTEV idio.", "CTEV idio."), num: true, raw: (r) => pts(r.ctev_spec), fmt: (_, r) => pct(pts(r.ctev_spec), 2) },
    { key: "ctev", label: "CTEV", num: true, raw: (r) => pts(r.ctev), fmt: (_, r) => pct(pts(r.ctev), 2), cls: (_, r) => signClass(r.ctev) },
    { key: "ctev_pct", label: t("% do TE", "% of TE"), num: true, raw: (r) => r.ctev, fmt: (_, r) => pct(r.ctev, 1) },
    { key: "mcte", label: "MCTE", num: true, fmt: (x) => num(x, 3), headTitle: t("∂TE/∂w: variação do TE por 1 de peso", "∂TE/∂w: TE change per unit of weight") },
  ];
}

function overview(v: View, d: any, pts: (x: number) => number): (HTMLElement | null)[] {
  const p = d.portfolio, b = d.bench, m = d.model, sm = d.summary;
  const nExcl = p.excluded.length + (p.unpriced?.length ?? 0) + (p.excluded_ccy?.length ?? 0);
  const infos = el("div", { class: "px-col" },
    kvTable(t("Informações da carteira", "Portfolio Info"), [t("Atributo", "Attribute"), t("Valor", "Value")], [
      [t("Carteira", "Portfolio"), p.label],
      [t("Valor de mercado (mi)", "Total MV (MM)"), p.value != null ? num(p.value / 1e6, 2) : "—", p.value != null ? `R$ ${big(p.value)}` : undefined],
      [t("Posições incluídas", "Positions Included"), String(p.included)], [t("Posições excluídas", "Positions Excluded"), String(nExcl)],
      [t("Risco total", "Total Risk"), pct(sm.port_vol, 2)], [t("Câmbio", "FX"), p.fx_note ? "PTAX" : "BRL", p.fx_note ?? undefined]]),
    kvTable(t("Informações do benchmark", "Benchmark Info"), [t("Atributo", "Attribute"), t("Valor", "Value")], [
      ["Benchmark", `${b.name}`, b.code], [t("Posições incluídas", "Positions Included"), String(b.included)],
      [t("Posições excluídas", "Positions Excluded"), String(b.excluded.length)], [t("Risco total", "Total Risk"), pct(sm.bench_vol, 2)]]),
    kvTable(t("Modelo de risco", "Risk Model"), [t("Atributo", "Attribute"), t("Valor", "Value")], [
      [t("Modelo", "Model"), m.id], [t("Data-base", "As of"), date(m.as_of)], [t("Universo de estimação", "Estimation universe"), String(m.n_universe)],
      [t("Universo", "Universe"), m.universe_mode === "pit" ? t("ponto no tempo", "point in time") : t("membros de hoje", "today's members"),
        m.universe_mode === "pit"
          ? t(`os ${m.n_universe} mais negociados a cada revisão, com dados até a data; ${m.n_delisted ?? 0} saíram da bolsa no período`,
            `the ${m.n_universe} most traded at each refresh, with data up to that date; ${m.n_delisted ?? 0} left the exchange in the window`)
          : t("viés de sobrevivência: membros que saíram não entram", "survivorship bias: members that left are not in it")],
      [t("Fundamentos", "Fundamentals"), m.fundamentals?.mode === "pit" ? t("CVM, ponto no tempo", "CVM, point in time") : t("atuais, levados pelo preço", "current, carried by price"),
        m.fundamentals ? t(`cobertura ${Math.round((m.fundamentals.coverage ?? 0) * 100)}% do universo de hoje`, `coverage ${Math.round((m.fundamentals.coverage ?? 0) * 100)}% of today's universe`) : undefined],
      [t("Histórico", "History"), t(`${m.history_days} pregões`, `${m.history_days} sessions`)],
      [t("Meia-vida cov./espec.", "Half-life cov./spec."), `${m.half_life} / ${m.spec_half_life}`]]));
  const p2 = (x: number | null) => (x == null ? "—" : num(x * 100, 2));
  const fcols: Col<any>[] = [
    { key: "id", label: t("Fator", "Factor"), title: (r) => `${nm(r)} · ${groupName(d, r.group)}`, fmt: (_, r) => nm(r), raw: (r) => r.id },
    { key: "active", label: t("Exp. ativa", "Active Exp."), num: true, fmt: (x) => num(x, 2) },
    { key: "vol", label: t("Vol (desv. %)", "Vol (Std %)"), num: true, fmt: (x) => p2(x) },
    { key: "ctev", label: "CTEV (%)", num: true, raw: (r) => pts(r.ctev), fmt: (_, r) => p2(pts(r.ctev)), headTitle: t("Pontos de TE; somam o TE", "TE points; they add up to TE") },
  ];
  const topF = [...d.factors].sort((a, b) => b.ctev - a.ctev).slice(0, 15);
  const icols: Col<any>[] = [
    { key: "ticker", label: t("Identificador", "Identifier"), title: (r) => r.name },
    { key: "active", label: t("Exp. ativa", "Active Exp."), num: true, fmt: (x) => p2(x), headTitle: t("Peso ativo (%)", "Active weight (%)") },
    { key: "spec_vol", label: t("Vol idio. (%)", "Idio Vol (%)"), num: true, fmt: (x) => p2(x) },
    { key: "ctev_spec", label: "CTEV (%)", num: true, raw: (r) => pts(r.ctev_spec), fmt: (_, r) => p2(pts(r.ctev_spec)) },
  ];
  const topI = [...d.securities].sort((a, b) => b.ctev_spec - a.ctev_spec).slice(0, 15);
  return [
    el("div", { class: "px-3col", style: { gridTemplateColumns: "minmax(220px, 0.9fr) minmax(300px, 1.5fr) minmax(300px, 1.6fr)" } },
      infos,
      refPanel(t("Top 15 CTEV por fator", "Top 15 CTEV by Factor"), null, table(topF, fcols)),
      refPanel(t("Top 15 CTEV idiossincrático", "Top 15 CTEV by Idiosyncratic"), null, findable(table(topI, icols, { onRow: (r) => v.run(`${r.ticker} DESC`) })))),
    note(d)];
}

const groupName = (d: any, id: string) => { const g = d.groups.find((x: any) => x.id === id); return g ? nm(g) : id; };

function note(d: any) {
  return el("div", { class: "note" },
    t("TE ex-ante = √(a′XFX′a + Σa²s²), a = peso da carteira − peso do índice, X = exposições, F = covariância dos fatores (EWMA, ×252), s² = variância específica. CTEV em pontos de TE (somam o TE) e em % do TE (somam 100%). Pesos: carteira de hoje ao último fechamento (USD pela PTAX, caixa fora); índice = carteira teórica da B3. ",
      "Ex-ante TE = √(a′XFX′a + Σa²s²), a = portfolio − index weight, X = exposures, F = factor covariance (EWMA, ×252), s² = specific variance. CTEV in TE points (they add up to TE) and as % of TE (add up to 100%). Weights: today's portfolio at the last close (USD at PTAX, cash out); index = B3 theoretical portfolio. "),
    ...(d.model.notes ?? []).map((n: string) => el("div", {}, n)));
}

function factorRisk(v: View, d: any, pts: (x: number) => number): (HTMLElement | null)[] {
  const cols: Col<any>[] = [
    { key: "id", label: t("Fator / grupo", "Factor / group"), fmt: (_, r) => nm(r), raw: (r) => r.id },
    { key: "port", label: "Port", num: true, fmt: (x) => ex(x) },
    { key: "bench", label: "Bmrk", num: true, fmt: (x) => ex(x) },
    { key: "active", label: t("Ativa", "Active"), num: true, fmt: (x) => ex(x), cls: (x) => signClass(x) },
    { key: "vol", label: t("Vol do fator", "Factor vol"), num: true, fmt: (x) => pct(x, 1) },
    { key: "ctev", label: "CTEV", num: true, raw: (r) => pts(r.ctev), fmt: (_, r) => pct(pts(r.ctev), 2), cls: (_, r) => signClass(r.ctev) },
    { key: "share", label: t("% do TE", "% of TE"), num: true, raw: (r) => r.ctev, fmt: (_, r) => pct(r.ctev, 1) },
  ];
  const rows = d.groups.map((g: any) => ({ ...g, port: null, bench: null, active: null, vol: null, _g: true }));
  const shown = shownCols("TEV", cols);
  const G: Record<string, string> = { port: t("Exposição (σ)", "Exposure (σ)"), bench: t("Exposição (σ)", "Exposure (σ)"), active: t("Exposição (σ)", "Exposure (σ)"),
    vol: t("Risco", "Risk"), ctev: t("Risco", "Risk"), share: t("Risco", "Risk") };
  const tbl = expandable(groupHead(table(rows, shown, { rowClass: () => "pa-class" }), shown, (k) => G[k] ?? null), (i) =>
    d.factors.filter((f: any) => f.group === rows[i].id).map((f: any) => childRow(nm(f), shown.slice(1).map((c) => {
      const val = c.fmt ? c.fmt(f[c.key], f) : String(f[c.key] ?? "—");
      return typeof val === "string" || val instanceof Node ? val : String(val ?? "");
    }), shown.slice(1).map((c) => `n ${c.cls ? c.cls(f[c.key], f) : ""}`.trim()))), true);
  const model = el("div", {}, el("button", { class: "btn sm", onclick: () => modelDetails(v, model) }, t("Mostrar detalhes do modelo (volatilidade, retornos e correlações dos fatores)", "Show model details (factor volatility, returns and correlations)")));
  const activeBars = hbars([...d.factors].filter((f: any) => f.group === "STYLE").map((f: any) => ({ label: nm(f), value: f.active, title: `${nm(f)}: ${ex(f.active)}σ` })), (x) => ex(x), { signed: true });
  return [el("div", { class: "pa-row2" },
      card(t("Exposições ativas de estilo (σ)", "Active style exposures (σ)"), null, activeBars),
      card(t("CTEV por fator (pontos de TE)", "CTEV by factor (TE points)"), null,
        hbars([...d.factors].sort((a: any, b: any) => b.ctev - a.ctev).slice(0, 14).map((f: any) => ({ label: nm(f), value: pts(f.ctev) })), (x) => pct(x, 2), { signed: true }))),
    card(t("Fatores por grupo — abra um grupo", "Factors by group — open a group"), null, tbl), model];
}

async function modelDetails(v: View, host: HTMLElement) {
  host.replaceChildren(el("div", { class: "pa-empty" }, t("carregando o modelo…", "loading the model…")));
  try {
    const m: any = await api("/api/riskmodel?series=MKT,SIZE,MOM,VALUE", { signal: v.signal, timeoutMs: SLOW_MS });
    const cols: Col<any>[] = [
      { key: "id", label: t("Fator", "Factor"), fmt: (_, r) => nm(r), raw: (r) => r.id },
      { key: "group", label: t("Grupo", "Group") },
      { key: "vol", label: t("Vol anual", "Ann. vol"), num: true, fmt: (x) => pct(x, 1) },
      ...(["r1m", "r3m", "r1y", "r2y"] as const).map((k) => ({ key: k, label: k.slice(1).toUpperCase(), num: true, fmt: (x: any) => sp(x, 1), cls: (x: any) => signClass(x) } as Col<any>)),
    ];
    const ids: string[] = m.factors.map((f: any) => f.id);
    const corrRows = m.factors.map((f: any, i: number) => ({ id: f.id, ...Object.fromEntries(ids.map((c, j) => [c, m.corr[i][j]])) }));
    const ccols: Col<any>[] = [{ key: "id", label: "" }, ...ids.map((c) => ({ key: c, label: c, num: true, heat: true, fmt: (x: any) => num(x, 2) } as Col<any>))];
    const ser = m.series ?? {};
    const sids = Object.keys(ser);
    host.replaceChildren(
      card(t(`Fatores do ${m.id} — retornos acumulados`, `${m.id} factors — cumulative returns`), t(`universo: ${m.n_universe} ativos`, `universe: ${m.n_universe} assets`), table(m.factors, cols, { sortable: true })),
      sids.length ? card(t("Retorno acumulado de fatores selecionados", "Cumulative return of selected factors"), null,
        lineChart(ser[sids[0]].dates, sids.map((k, i) => ({ name: k, color: SERIES(i), values: ser[k].values.map((x: number) => x - 1) })), { yFmt: (x) => pct(x, 0), xFmt: (x) => date(String(x)) })) : "",
      card(t("Correlação dos fatores", "Factor correlation"), null, table(corrRows, ccols)));
  } catch (e) {
    host.replaceChildren(el("div", { class: "note warn" }, String((e as Error).message)));
  }
}

function idio(v: View, d: any, pts: (x: number) => number): (HTMLElement | null)[] {
  const cols = shownCols("TEV", secCols(pts));
  const G: Record<string, string> = { port: t("Peso", "Weight"), bench: t("Peso", "Weight"), active: t("Peso", "Weight"),
    total_vol: t("Risco", "Risk"), spec_vol: t("Risco", "Risk"), beta: t("Risco", "Risk"),
    ctev_factor: t("Contribuição ao TE", "Contribution to TE"), ctev_spec: t("Contribuição ao TE", "Contribution to TE"), ctev: t("Contribuição ao TE", "Contribution to TE"),
    ctev_pct: t("Contribuição ao TE", "Contribution to TE"), mcte: t("Contribuição ao TE", "Contribution to TE") };
  const top = [...d.securities].sort((a, b) => b.ctev_spec - a.ctev_spec).slice(0, 12);
  return [el("div", { class: "pa-row2" },
      card(t("CTEV idiossincrático por ativo", "Idiosyncratic CTEV by security"), null,
        hbars(top.map((x) => ({ label: x.ticker, value: pts(x.ctev_spec), onclick: () => v.run(`${x.ticker} DESC`) })), (x) => pct(x, 2))),
      card(t("Risco específico × peso ativo", "Specific risk × active weight"), null,
        hbars([...d.securities].sort((a, b) => Math.abs(b.active) - Math.abs(a.active)).slice(0, 12).map((x) => ({ label: x.ticker, value: x.active, title: `${x.ticker}: ${sp(x.active, 2)} · ${t("vol idio.", "idio vol")} ${pct(x.spec_vol, 1)}` })),
          (x) => sp(x, 2), { signed: true }))),
    card(t("Todos os ativos (carteira ∪ índice)", "All securities (portfolio ∪ index)"), null,
      findable(groupHead(table(d.securities, cols, { sortable: false, onRow: (r) => v.run(`${r.ticker} DESC`) }), cols, (k) => G[k] ?? null)))];
}

function custom(v: View, d: any, pts: (x: number) => number): (HTMLElement | null)[] {
  const g = GROUPINGS.find((x) => x[0] === d.grouping) ?? GROUPINGS[0];
  const cols: Col<any>[] = [
    { key: "id", label: t(g[2], g[3]), fmt: (_, r) => nm(r), raw: (r) => r.id },
    { key: "n", label: "#", num: true },
    { key: "port", label: "Port", num: true, fmt: (x) => pct(x, 2) },
    { key: "bench", label: "Bmrk", num: true, fmt: (x) => pct(x, 2) },
    { key: "active", label: "Diff", num: true, fmt: (x) => sp(x, 2), cls: (x) => signClass(x) },
    { key: "ctev_factor", label: t("Fatores", "Factor"), num: true, raw: (r) => pts(r.ctev_factor), fmt: (_, r) => pct(pts(r.ctev_factor), 2) },
    { key: "ctev_spec", label: t("Idio.", "Idio."), num: true, raw: (r) => pts(r.ctev_spec), fmt: (_, r) => pct(pts(r.ctev_spec), 2) },
    { key: "ctev", label: "Total", num: true, raw: (r) => pts(r.ctev), fmt: (_, r) => pct(pts(r.ctev), 2), cls: (_, r) => signClass(r.ctev) },
    { key: "share", label: t("% do TE", "% of TE"), num: true, raw: (r) => r.ctev, fmt: (_, r) => pct(r.ctev, 1) },
  ];
  const G: Record<string, string> = { port: t("% Peso", "% Wgt"), bench: t("% Peso", "% Wgt"), active: t("% Peso", "% Wgt"),
    ctev_factor: "CTEV", ctev_spec: "CTEV", ctev: "CTEV", share: "CTEV" };
  const key = (s: any) => d.grouping === "asset_class" ? s.asset_class : d.grouping === "ccy" ? s.ccy : d.grouping === "size" ? null : (Array.isArray(s.sector) ? s.sector[0] : s.sector);
  const members = (c: any) => d.grouping === "size" ? [] : d.securities.filter((s: any) => (key(s) ?? "") === c.id);
  const tbl = expandable(groupHead(table(d.classes, cols, { rowClass: () => "pa-class" }), cols, (k) => G[k] ?? null), (i) =>
    members(d.classes[i]).map((s: any) => childRow(s.ticker, ["", pct(s.port, 2), pct(s.bench, 2), sp(s.active, 2), pct(pts(s.ctev_factor), 2), pct(pts(s.ctev_spec), 2), pct(pts(s.ctev), 2), pct(s.ctev, 1)],
      ["n", "n", "n", `n ${signClass(s.active)}`, "n", "n", "n", "n"])));
  tbl.classList.add("pf-find");
  return [el("div", { class: "toolbar" }, el("span", { class: "cap" }, t("Classificação:", "Classification:")),
      ...GROUPINGS.map(([id, tail, pt, en]) => el("button", { class: `chip${id === d.grouping ? " on" : ""}`, onclick: () => {
        const tails = v.ctx.tails.filter((x) => !GROUPINGS.some((gg) => gg[1] === x.toUpperCase()) && !SUBS.some((s) => s[0] === x.toUpperCase()));
        v.retail([...tails, tail, "CUSTOM"]);
      } }, t(pt, en)))),
    el("div", { class: "pa-row2" },
      card(t("CTEV por classe", "CTEV by class"), null, hbars(d.classes.map((c: any) => ({ label: nm(c), value: pts(c.ctev) })), (x) => pct(x, 2), { signed: true })),
      card(t("Peso ativo por classe", "Active weight by class"), null, hbars(d.classes.map((c: any) => ({ label: nm(c), value: c.active })), (x) => sp(x, 1), { signed: true }))),
    card(t("Risco ativo por classe — abra uma classe para os ativos", "Active risk by class — open a class for its securities"), null, tbl)];
}

function history(d: any): (HTMLElement | null)[] {
  const h: any[] = d.history;
  if (h.length < 2) return [el("div", { class: "pa-empty" }, t("Histórico indisponível: o modelo precisa de instantâneos anteriores com posições.", "No history: the model needs earlier snapshots with holdings."))];
  const xs = h.map((r) => r.date);
  const gids: string[] = d.groups.map((g: any) => g.id);
  const cols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "te", label: "TE", num: true, fmt: (x) => pct(x, 2) },
    { key: "factor_share", label: t("Fatores %", "Factor %"), num: true, fmt: (x) => pct(x, 1) },
    { key: "spec_share", label: t("Idio. %", "Idio. %"), num: true, fmt: (x) => pct(x, 1) },
    { key: "beta", label: "Beta", num: true, fmt: (x) => num(x, 2) },
    { key: "port_vol", label: t("Vol cart.", "Port vol"), num: true, fmt: (x) => pct(x, 1) },
    { key: "bench_vol", label: t("Vol bench.", "Bmrk vol"), num: true, fmt: (x) => pct(x, 1) },
    { key: "n", label: t("Posições", "Holdings"), num: true },
    ...gids.map((g) => ({ key: `g_${g}`, label: groupName(d, g), num: true, raw: (r: any) => r.groups[g] ?? null, fmt: (_: any, r: any) => pct((r.groups[g] ?? 0) * r.te, 2) } as Col<any>)),
  ];
  return [el("div", { class: "pa-row2" },
      card(t("Risco ativo ex-ante ao longo do tempo", "Ex-ante active risk over time"), null,
        lineChart(xs, [{ name: "TE", color: SERIES(0), values: h.map((r) => r.te) },
          { name: t("Vol carteira", "Portfolio vol"), color: SERIES(2), values: h.map((r) => r.port_vol), dash: true },
          { name: t("Vol benchmark", "Benchmark vol"), color: "var(--pa-bench)", values: h.map((r) => r.bench_vol), dash: true }],
          { yFmt: (x) => pct(x, 1), xFmt: (x) => date(String(x)), dots: true, yZero: true })),
      card(t("CTEV por grupo de fatores (pontos de TE)", "CTEV by factor group (TE points)"), null,
        lineChart(xs, [...gids.map((g, i) => ({ name: groupName(d, g), color: SERIES(i + 1), values: h.map((r) => (r.groups[g] ?? 0) * r.te) })),
          { name: t("Idiossincrático", "Idiosyncratic"), color: SERIES(0), values: h.map((r) => r.spec_share * r.te) }],
          { yFmt: (x) => pct(x, 1), xFmt: (x) => date(String(x)), dots: true, yZero: true }))),
    card(t("Instantâneos do modelo", "Model snapshots"), t("carteira da época · índice atual levado para trás pelo preço", "portfolio held then · current index carried back by price"),
      groupHead(table([...h].reverse(), cols), cols, (k) => (k.startsWith("g_") ? "CTEV" : null))),
  ];
}

function riskChange(v: View, d: any): (HTMLElement | null)[] {
  const c = d.change;
  if (!c) return [el("div", { class: "pa-empty" }, t("Sem instantâneo anterior para comparar.", "No earlier snapshot to compare with."))];
  const strip = el("div", { class: "pa-bigs" },
    bigStat(t(`TE em ${date(c.from)}`, `TE on ${date(c.from)}`), pct(c.te_from, 2)),
    bigStat(t(`TE em ${date(c.to)}`, `TE on ${date(c.to)}`), pct(c.te_to, 2)),
    bigStat(t("Variação", "Change"), sp(c.delta, 2), { cls: signClass(-c.delta) }),
    bigStat(t("Efeito das posições", "Holdings effect"), sp(c.holdings_effect, 2), { foot: t("carteira nova, modelo antigo", "new portfolio, old model") }),
    bigStat(t("Efeito do modelo", "Model effect"), sp(c.model_effect, 2), { foot: t("mesma carteira, modelo novo", "same portfolio, new model") }));
  const dcols = (lbl: string, nameOf: (r: any) => string): Col<any>[] => [
    { key: "id", label: lbl, raw: nameOf, fmt: (_, r) => nameOf(r) },
    { key: "from", label: date(c.from), num: true, fmt: (x) => pct(x, 2) },
    { key: "to", label: date(c.to), num: true, fmt: (x) => pct(x, 2) },
    { key: "delta", label: "Δ", num: true, fmt: (x) => sp(x, 2), cls: (x) => signClass(-x) },
  ];
  const facCols: Col<any>[] = [...dcols(t("Fator", "Factor"), (r) => nm(r)),
    { key: "active_from", label: t("Exp. antes", "Exp. before"), num: true, fmt: (x) => ex(x) },
    { key: "active_to", label: t("Exp. agora", "Exp. now"), num: true, fmt: (x) => ex(x) }];
  const secCols2: Col<any>[] = [...dcols(t("Ativo", "Security"), (r) => r.ticker),
    { key: "active_from", label: t("Peso ativo antes", "Active wgt before"), num: true, fmt: (x) => sp(x, 2) },
    { key: "active_to", label: t("Peso ativo agora", "Active wgt now"), num: true, fmt: (x) => sp(x, 2) }];
  return [strip,
    el("div", { class: "pa-row2" },
      card(t("Variação da CTEV por grupo", "CTEV change by group"), null, hbars(c.groups.map((g: any) => ({ label: nm(g), value: g.delta })), (x) => sp(x, 2), { signed: true })),
      card(t("Maiores variações por ativo", "Largest changes by security"), null,
        hbars(c.securities.slice(0, 12).map((s: any) => ({ label: s.ticker, value: s.delta, onclick: () => v.run(`${s.ticker} DESC`) })), (x) => sp(x, 2), { signed: true }))),
    el("div", { class: "pa-row2" },
      card(t("Fatores (pontos de TE)", "Factors (TE points)"), null, table(c.factors.slice(0, 20), facCols, { sortable: true })),
      card(t("Ativos (pontos de TE)", "Securities (TE points)"), null, findable(table(c.securities.slice(0, 30), secCols2, { sortable: true })))),
    el("div", { class: "note" }, t("Efeito das posições = TE da carteira de hoje no modelo da data inicial − TE da carteira da época; efeito do modelo = o resto (covariância, exposições e riscos específicos atualizados).",
      "Holdings effect = TE of today's portfolio on the start date's model − TE of the portfolio held then; model effect = the rest (updated covariance, exposures and specific risks)."))];
}
