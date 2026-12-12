// ATTR: Brinson–Fachler attribution of the LEDGER portfolio vs a B3 index (worker attribution.py), in the layout of the
// reference "Attribution" screen: the suite's page tabs, a navigator, the big-figure strip, then sub-tabs Overview
// (outperformance Port / Bmrk bars, attribution effects, top buckets by allocation, top / bottom contributors by
// security selection, a commentary) | Asset Allocation & Security Selection (sectors opening onto their securities) |
// Custom (security effects regrouped by any classification).
// ATTD: the same attribution as a one-page dashboard (reference BI screen): KPI tiles, a filter row, the return
// distribution summary, a breakdown donut, effects by class and the top / bottom 5 securities by selection effect.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, sectorName, signClass, t } from "../format";
import { attrNarrative, regroup, topBottom, type GroupAttr, type SecAttr } from "../pacore";
import type { View } from "../types";
import { el, emptyState, loading, showError, table, tableExport, type Col } from "../ui";
import { withBar } from "./actbar";
import { donutOut, effectBars, hbars, kvBars, kvTable, refPanel, SERIES, SLOW_MS, subTabs, sumBox, sumRow } from "./pachart";
import { wsPair, wsSync } from "./paws";
import { card, childRow, excLine, expandable, findable, groupHead, navigator, navRow, navSec, regionToggle, reportShell, shownCols, staged, SUITE_CMDS, suiteTabs } from "./portfolio";
import { BENCHES } from "./tev";

const PERIODS = ["1M", "3M", "6M", "YTD", "12M", "ALL"];
const SUBS: [id: string, pt: string, en: string][] = [
  ["OVERVIEW", "Visão geral", "Overview"], ["ALLOC", "Alocação e seleção", "Asset Allocation & Security Selection"], ["CUSTOM", "Personalizado", "Custom"],
];
const CLASSIFS: [id: string, tail: string, pt: string, en: string][] = [
  ["sector", "SECTOR", "Setor (brapi)", "Sector (brapi)"], ["asset_class", "CLASS", "Classe de ativo", "Asset class"],
  ["ccy", "CCY", "Moeda", "Currency"], ["ticker", "SEC", "Ativo", "Security"],
];
const CLASS_NAMES: Record<string, [string, string]> = { br_eq: ["Ações BR", "BR equities"], fii: ["FIIs", "REITs (FII)"], fund: ["ETFs e fundos", "ETFs and funds"],
  bdr: ["BDRs", "BDRs"], us_eq: ["Ações EUA", "US equities"], crypto: ["Cripto", "Crypto"], macro: ["Macro", "Macro"] };

const sp = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const pp = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, 2)}`);
const p2 = (x: number | null | undefined) => (x == null ? "—" : num(Math.abs(x) < 5e-5 ? 0 : x * 100, 2));  // no "-0,00"
const keyOf = (c: string) => (s: SecAttr) => c === "asset_class" ? s.asset_class ?? "br_eq" : c === "ccy" ? s.ccy ?? "BRL" : c === "ticker" ? s.ticker : s.sector;
const classLabel = (c: string, id: string) => c === "asset_class" ? t(...(CLASS_NAMES[id] ?? [id, id])) : c === "sector" ? sectorName(id) : id;

interface Params { period: string; bench: string; currency: string; sub: string; classif: string }

function params(tails0: string[]): Params {
  const tails = tails0.map((x) => x.toUpperCase());
  return {
    period: tails.find((x) => PERIODS.includes(x)) ?? "12M",
    bench: tails.find((x) => BENCHES.some((b) => b[0] === x)) ?? wsPair().bench,
    currency: tails.includes("MULTI") ? "multi" : "brl",
    sub: tails.find((x) => SUBS.some((s) => s[0] === x)) ?? "OVERVIEW",
    classif: CLASSIFS.find((c) => tails.includes(c[1]))?.[0] ?? "sector",
  };
}
const tailsOf = (p: Params) => [p.period, p.bench, ...(p.currency === "multi" ? ["MULTI"] : []), p.sub, CLASSIFS.find((c) => c[0] === p.classif)?.[1] ?? "SECTOR"];

register({
  name: "ATTR",
  title: ["Atribuição de desempenho", "Performance attribution"],
  tails: [...PERIODS, ...BENCHES.map((b) => b[0]), "MULTI", ...SUBS.map((s) => s[0]), ...CLASSIFS.map((c) => c[1])],
  usage: "ATTR [1M|3M|6M|YTD|12M|ALL] [IBOV|IBXX|SMLL|…] [MULTI] [OVERVIEW|ALLOC|CUSTOM] [SECTOR|CLASS|CCY|SEC]",
  help: [
    "Atribuição Brinson–Fachler da carteira do LEDGER contra um índice da B3 (Ibovespa por padrão; IBrX, Small Cap, IDIV e outros), por setor e por ativo: alocação (peso diferente em setores que foram melhor ou pior que o índice), seleção (ativos melhores ou piores dentro do setor) e interação; com MULTI, os ativos em dólar entram convertidos pela PTAX e a parte do retorno que veio do câmbio aparece como efeito moeda. Calculada dia a dia com os pesos do início de cada dia e encadeada pelo método de Cariño: a soma dos efeitos é exatamente o retorno ativo composto (carteira − índice). Por ativo: alocação_i = (w_p − w_b)(r_setor do índice − R_índice), seleção_i = (w_p − w_b)(r_i − r_setor do índice) — inclui a interação; somados num setor dão os efeitos do setor, e reagrupados em qualquer classificação (aba Personalizado: classe, moeda, ativo) continuam somando o retorno ativo. A carteira são os ativos em carteira a cada dia, a preços ajustados por proventos (sem caixa, aportes nem o movimento entre o preço da operação e o fechamento — pode diferir do TWR do PERF). O índice é a carteira teórica de hoje da B3 levada para trás com os preços de cada ação (rebalanceamentos não são refeitos); para o Ibovespa, o retorno reconstruído aparece ao lado do ^BVSP publicado. Abas: Visão geral (desempenho relativo, efeitos, setores por alocação, maiores e menores contribuições de seleção e um comentário gerado das próprias contas, com atalho para o ASK), Alocação e seleção (setores que abrem nos ativos) e Personalizado. ATTD mostra o mesmo em um painel.",
    "Brinson–Fachler attribution of the LEDGER portfolio against a B3 index (Ibovespa by default; IBrX, Small Cap, IDIV and others), by sector and by security: allocation (over/underweighting sectors that beat or lagged the index), selection (better or worse stocks within a sector) and interaction; with MULTI, USD assets come in at PTAX and the part of their return that came from the exchange rate shows as a currency effect. Computed daily with start-of-day weights and linked with Cariño's method: the effects add up exactly to the compounded active return (portfolio − index). Per security: allocation_i = (w_p − w_b)(index sector return − index return), selection_i = (w_p − w_b)(r_i − index sector return) — interaction included; summed over a sector they give the sector's effects, and regrouped by any classification (Custom tab: asset class, currency, security) they still add up to the active return. The portfolio is the securities held each day at dividend-adjusted prices (no cash, flows or the move from trade price to the close — it can differ from PERF's TWR). The index is B3's theoretical portfolio of today carried back with each stock's prices (no rebalancing replayed); for the Ibovespa the rebuilt return is shown beside the published ^BVSP. Tabs: Overview (relative performance, effects, sectors by allocation, top and bottom selection contributors and a commentary computed from the numbers, with a shortcut to ASK), Asset Allocation & Security Selection (sectors opening onto their securities) and Custom. ATTD shows the same as a dashboard.",
  ],
  async render(v) {
    const p0 = params(v.ctx.tails);
    wsSync({ bench: p0.bench });
    v.tool.replaceChildren(withBar(v, { title: t("Atribuição de desempenho", "Performance Attribution"), cmds: [...SUITE_CMDS("ATTR"), ["ATTD", t("Painel de atribuição", "Attribution dashboard")]] }, suiteTabs(v, "ATTR")));
    const st = staged({ ...p0 }, (s) => v.retail(tailsOf(s as unknown as Params)));
    const asOf = el("span", { class: "pf-nav-v" }, "—");
    const sh = reportShell(v, navigator(t("Navegador de atribuição", "Attribution Navigator"), st.apply,
      navSec(t("Definição do relatório", "Report Definition"),
        navRow(t("Carteira", "Portfolio"), "LEDGER", t("Todas as contas do LEDGER", "Every LEDGER account")),
        navRow(t("Moeda", "Currency"), st.seg("currency", [["brl", "BRL", t("Só ativos em reais", "BRL assets only")], ["multi", "BRL+USD", t("Ativos em dólar pela PTAX, com efeito moeda", "USD assets at PTAX, with a currency effect")]])),
        navRow("Benchmark", st.select("bench", BENCHES.map(([c, pt, en]) => [c, t(pt, en)]))),
        navRow(t("Data-base", "As of"), asOf),
        navRow(t("Período", "Period"), st.seg("period", PERIODS.map((p) => [p, p === "ALL" ? t("Início", "Inception") : p]))),
        navRow(t("Intervalo de cálculo", "Calc interval"), t("diário", "daily"))),
      navSec(t("Classificação (Personalizado)", "Classification (Custom)"), st.select("classif", CLASSIFS.map(([id, , pt, en]) => [id, t(pt, en)]))),
      navSec(t("Ver também", "See also"), el("div", { class: "pf-nav-links" },
        el("button", { class: "chip", onclick: () => v.run(`ATTD ${tailsOf(p0).join(" ")}`) }, t("Painel (ATTD)", "Dashboard (ATTD)")),
        el("button", { class: "chip", onclick: () => v.run("PERF") }, "PERF"), el("button", { class: "chip", onclick: () => v.run(`TEV ${p0.bench}`) }, "TEV"))),
      st.foot));
    sh.into(() => loading(v, t("preços da carteira e dos constituintes do índice", "portfolio and index constituent prices")));
    try {
      const d: any = await api(`/api/attr?${qs({ period: p0.period, bench: p0.bench, currency: p0.currency })}`, { signal: v.signal, timeoutMs: SLOW_MS });
      if (d.empty) return sh.into(() => emptyState(v, "Sem operações no LEDGER para o período", "No LEDGER trades for the period", ["LEDGER"]));
      asOf.textContent = date(d.until);
      drawAttr(v, sh, d, p0, (s) => st.set("sub", s));
    } catch (e) {
      sh.into(() => showError(v, e));
    }
  },
});

function exceptions(d: any): string[] {
  return [
    ...d.missing_prices.map((x: string) => t(`${x}: sem preço em parte do período`, `${x}: missing prices in part of the period`)),
    ...d.excluded.map((x: string) => t(`${x}: outra moeda — fora (use BRL+USD)`, `${x}: other currency — excluded (use BRL+USD)`)),
    ...(d.holdings as any[]).filter((h) => !h.sector || h.sector === "Outros").map((h) => t(`${h.ticker}: sem setor (Outros)`, `${h.ticker}: no sector (Outros)`)),
    ...Object.entries(d.errors).map(([k, e]) => `${k}: ${e}`),
    ...(d.notes ?? []),
  ];
}

function drawAttr(v: View, sh: ReturnType<typeof reportShell>, d: any, p: Params, setSub: (s: string) => void) {
  const sectors = d.mode === "sectors";
  const tt = d.totals ?? {};
  const multi = d.currency === "multi";
  const selI = tt.selection != null ? tt.selection + (tt.interaction ?? 0) : null;
  // summary row of the reference: Outperformance (Port / Bmrk and their bars), Attribution Effects, Top Buckets by
  // Asset Alloc; values in percentage points as plain numbers
  const mx = Math.max(1e-9, Math.abs(d.port_ret ?? 0), Math.abs(d.bench_ret ?? 0));
  const vbar = (x: number | null, label: string) => el("i", { title: `${label}: ${sp(x)}`,
    style: { height: `${Math.max(2, (Math.abs(x ?? 0) / mx) * 100)}%`, background: (x ?? 0) < 0 ? "var(--down)" : "var(--up)" } });
  const outBox = sumBox(t("Desempenho relativo", "Outperformance"),
    el("div", { class: "px-out" },
      el("div", { class: "px-out-l" },
        el("div", { class: `px-bignum ${signClass(d.active)}`.trim(), title: t("Carteira − benchmark, retornos compostos no período", "Portfolio − benchmark, period compounded returns") }, sp(d.active)),
        el("div", { class: "px-kvs" },
          el("span", { class: "px-kvb-l" }, "Port"), el("span", { class: "px-kvb-v", title: t(`${d.n_days} pregões`, `${d.n_days} sessions`) }, p2(d.port_ret)),
          el("span", { class: "px-kvb-l", title: d.bench_label }, "Bmrk"), el("span", { class: "px-kvb-v" }, p2(d.bench_ret)))),
      el("div", { class: "px-vb", "aria-hidden": "true" }, vbar(d.port_ret, "Port"), vbar(d.bench_ret, "Bmrk"))));
  const effBox = sumBox(t("Efeitos de atribuição", "Attribution Effects"), sectors
    ? kvBars([
        { label: t("Seleção de ativos", "Security Selection"), value: selI, title: t("Seleção, com a interação", "Selection, interaction included") },
        { label: t("Alocação de ativos", "Asset Allocation"), value: tt.allocation },
        ...(multi ? [{ label: t("Moeda", "Currency"), value: tt.currency }] : []),
      ], p2, { signColors: true })
    : el("div", { class: "pa-empty" }, t("Sem setores do benchmark", "No benchmark sectors")));
  const buckets = [...(d.rows as any[])].filter((r) => r.allocation != null).sort((a, b) => Math.abs(b.allocation) - Math.abs(a.allocation)).slice(0, 5);
  const buckBox = sumBox(t("Principais setores por alocação", "Top Buckets by Asset Alloc"), sectors
    ? kvBars(buckets.map((r) => ({ label: sectorName(r.sector), value: r.allocation, title: `${sectorName(r.sector)}: ${pp(r.allocation)} p.p. · ${t("peso ativo", "active wgt")} ${sp(r.wp - r.wb, 1)}` })), p2, { signColors: true })
    : el("div", { class: "pa-empty" }, "—"));
  const recon = d.benchmark_reconstruction;
  const approx = recon?.approximate && sectors;
  const exc = [...exceptions(d),
    ...(approx ? [t(`${d.bench_name}: ${recon.caveat_pt}${recon.approximation_gap != null ? ` Diferença vs publicado: ${sp(recon.approximation_gap)}.` : ""}`,
                    `${d.bench_name}: ${recon.caveat_en}${recon.approximation_gap != null ? ` Gap vs published: ${sp(recon.approximation_gap)}.` : ""}`)] : [])];
  const head = el("div", { class: "px-col" }, sumRow("repeat(3, minmax(230px, 330px))", outBox, effBox, buckBox),
    excLine(v, exc, el("span", {}, t(`Período: ${date(d.since)} → ${date(d.until)} (${d.n_days} pregões)`, `Period: ${date(d.since)} → ${date(d.until)} (${d.n_days} sessions)`)),
      approx ? el("span", { class: "px-muted", title: t(recon.caveat_pt, recon.caveat_en) },
        t(`Benchmark: carteira teórica atual retroprojetada${recon.approximation_gap != null ? ` · diferença vs publicado ${sp(recon.approximation_gap)}` : ""}`,
          `Benchmark: current constituents carried back${recon.approximation_gap != null ? ` · gap vs published ${sp(recon.approximation_gap)}` : ""}`)) : null));
  const host = el("div", { class: "pa-sub" });
  const views: Record<string, () => (HTMLElement | null)[]> = {
    OVERVIEW: () => overview(v, d),
    ALLOC: () => allocation(v, d),
    CUSTOM: () => customView(v, d, p),
  };
  const pick = (id: string) => { host.replaceChildren(...(views[id] ?? views.OVERVIEW)().filter((x): x is HTMLElement => !!x)); setSub(id); };
  const comment = commentary(v, d, p);
  sh.bar.lead(regionToggle("ATTR", "sum", t("Resumo", "Summary"), head),
    regionToggle("ATTR", "comment", t("Comentário da carteira »", "Portfolio Commentary »"), comment, null, true));
  sh.show(el("div", { class: "pf-page" }, head, subTabs(SUBS.map(([id, pt, en]) => [id, t(pt, en)]), p.sub, pick), host, comment, notes(d)));
  pick(p.sub);
  const cols = secCols(d);
  sh.bar.loaded(cols);
  v.setExport(() => tableExport(`atribuicao_${p.period}_${p.bench}`, d.securities, cols));
  v.subtitle(`${d.bench_label} · ${p.period}${multi ? " · BRL+USD" : ""}`);
  v.status({ source: [t("LEDGER + preços ajustados", "LEDGER + adjusted prices"), d.bench_source, d.sector_source].filter(Boolean).join(" · "),
             base: `Brinson–Fachler · ${d.bench_label} · ${p.period}`, badge: "fresh", badgeText: t("calculado", "computed") });
}

function notes(d: any) {
  const parts = [
    t(`${d.n_days} pregões, ${date(d.since)} → ${date(d.until)}.`, `${d.n_days} sessions, ${date(d.since)} → ${date(d.until)}.`),
    d.mode === "sectors" ? t(`${d.bench_name} reconstruído com a carteira teórica de hoje (${d.bench_source}; ${pct(d.bench_coverage, 0)} do índice com preço).`,
                             `${d.bench_name} rebuilt from today's theoretical portfolio (${d.bench_source}; ${pct(d.bench_coverage, 0)} of the index priced).`)
      : t("Sem carteira teórica com preço: só o retorno ativo total é atribuível.", "No priced theoretical portfolio: only the total active return is attributable."),
    t("Carteira = ativos a preços ajustados, sem caixa e sem o movimento do dia da operação; pode diferir do TWR do PERF.", "Portfolio = securities at adjusted prices, no cash and no trade-day move; may differ from PERF's TWR."),
    d.currency === "multi" ? t(`Ativos em USD convertidos pela PTAX (${d.fx_note ?? "BCB"}); efeito moeda = peso × (retorno em R$ − retorno em US$).`, `USD assets converted at PTAX; currency effect = weight × (BRL return − USD return).`) : "",
    d.sector_source ? t(`Setores: ${d.sector_source}; desconhecido = Outros; ativos no exterior = Exterior.`, `Sectors: ${d.sector_source}; unknown = Outros; foreign assets = Exterior.`) : "",
  ].filter(Boolean).join(" ");
  return el("div", { class: "note" }, parts, ...(d.reconciliation_notes ?? []).map((n: any) => el("div", {}, t(n.pt, n.en))));
}

/** Overview of the reference: Top/Bottom Contributors by Security Selection (Neg Outper bar | name | Outper | Pos
 *  Outper bar, grouped) beside the Attribution Effects table. */
function overview(v: View, d: any): (HTMLElement | null)[] {
  const tt = d.totals ?? {};
  const secs: SecAttr[] = d.securities ?? [];
  const sectors = d.mode === "sectors";
  if (!sectors) return [el("div", { class: "pa-empty" }, t("Sem carteira teórica do benchmark com preço: só o retorno ativo total é atribuível.", "No priced benchmark constituents: only the total active return is attributable."))];
  const tb = topBottom(secs.filter((s) => s.selection != null), (s) => s.selection, 10);
  const mx = Math.max(1e-12, ...[...tb.top, ...tb.bottom].map((s) => Math.abs(s.selection ?? 0)));
  const bar = (x: number, neg: boolean) => el("span", { class: `px-cb${neg ? " neg" : ""}` }, el("i", { style: { width: `${(Math.abs(x) / mx) * 100}%` } }));
  const row = (s: SecAttr) => {
    const x = s.selection ?? 0;
    return el("tr", { class: "click", "data-sec": s.ticker, onclick: () => v.run(`${s.ticker} DESC`),
      title: `${s.ticker} · ${sectorName(s.sector)}: ${t("seleção", "selection")} ${pp(s.selection)} p.p. · ${t("retorno", "return")} ${sp(s.ret, 1)} · ${t("peso ativo", "active wgt")} ${sp(s.active, 2)}` },
      el("td", { class: "px-cbc" }, x < 0 ? bar(x, true) : null),
      el("td", { class: "px-kv-l" }, s.ticker),
      el("td", { class: `n ${signClass(x)}` }, p2(x)),
      el("td", { class: "px-cbc" }, x > 0 ? bar(x, false) : null));
  };
  const grp = (label: string) => el("tr", { class: "px-grp" }, el("td", {}), el("td", { colspan: "3" }, label));
  const tbl = el("table", { class: "grid px-tb pf-find" },
    el("thead", {}, el("tr", {}, el("th", { class: "n" }, t("Desemp. neg.", "Neg Outper")), el("th", {}, t("Ativo", "Instrument Name")),
      el("th", { class: "n" }, t("Contrib.", "Outper")), el("th", {}, t("Desemp. pos.", "Pos Outper")))),
    el("tbody", {}, grp(t("Maiores contribuições", "Top Contributors")), ...tb.top.map(row),
      grp(t("Menores contribuições", "Bottom Contributors")), ...tb.bottom.map(row)));
  const selI = tt.selection != null ? tt.selection + (tt.interaction ?? 0) : null;
  const effects = kvTable(t("Efeitos de atribuição", "Attribution Effects"), [t("Fator", "Factor"), t("Contr. ao desempenho relativo", "Contr to Outperformance")], [
    [t("Seleção de ativos", "Security Selection"), p2(selI), t(`Seleção ${pp(tt.selection)} + interação ${pp(tt.interaction)}`, `Selection ${pp(tt.selection)} + interaction ${pp(tt.interaction)}`)],
    [t("Alocação de ativos", "Asset Allocation"), p2(tt.allocation)],
    ...(d.currency === "multi" ? [[t("Moeda", "Currency"), p2(tt.currency)] as [string, string]] : []),
    [t("Total", "Total"), p2(tt.total), t("Soma = retorno ativo composto", "Sum = compounded active return")],
  ]);
  return [el("div", { class: "px-3col", style: { gridTemplateColumns: "minmax(0, 2.3fr) minmax(250px, 1fr)" } },
    refPanel(t("Maiores e menores contribuições por seleção de ativos", "Top/Bottom Contributors by Security Selection"), "p.p.", tbl), effects)];
}

/** "Portfolio Commentary" (toolbar toggle): computed from this screen's own numbers, with a shortcut to ASK. */
function commentary(v: View, d: any, p: Params): HTMLElement {
  const n = attrNarrative({ ...d, bench_name: d.bench_name, period: p.period }, sectorName);
  const q = t(`Comente a atribuição de desempenho da minha carteira contra o ${d.bench_name} no período ${p.period} (função ATTR): o que explicou o resultado?`,
    `Comment on my portfolio's performance attribution against the ${d.bench_name} over ${p.period} (ATTR function): what drove the result?`);
  return refPanel(t("Comentário da carteira", "Portfolio Commentary"), t("gerado das contas desta tela (sem IA)", "generated from this screen's numbers (no AI)"),
    el("div", { class: "pa-comment" }, t(n.pt, n.en),
      el("div", { class: "pa-comment-f" },
        el("button", { class: "btn sm", title: t("Abre o assistente com a pergunta (precisa da permissão de dados pessoais em ASK → Ajustes)", "Opens the assistant with the question (needs the personal-data opt-in in ASK → Settings)"),
          onclick: () => v.run(`ASK ${q}`) }, t("Perguntar ao ASK", "Ask ASK")))));
}

function secCols(d: any): Col<any>[] {
  const multi = d.currency === "multi";
  return [
    { key: "ticker", label: t("Ativo", "Security") },
    { key: "sector", label: t("Setor", "Sector"), fmt: (x) => sectorName(x), raw: (r) => r.sector },
    { key: "wp", label: t("Peso cart.", "Port wt"), num: true, fmt: (x) => pct(x, 2) },
    { key: "wb", label: t("Peso bench.", "Bmrk wt"), num: true, fmt: (x) => pct(x, 2) },
    { key: "active", label: "Diff", num: true, fmt: (x) => sp(x, 2), cls: (x) => signClass(x) },
    { key: "ret", label: t("Retorno", "Return"), num: true, fmt: (x) => sp(x, 1), cls: (x) => signClass(x) },
    { key: "allocation", label: t("Alocação", "Allocation"), num: true, heat: true, fmt: (x) => pp(x) },
    { key: "selection", label: t("Seleção", "Selection"), num: true, heat: true, fmt: (x) => pp(x), headTitle: t("Inclui a interação", "Includes interaction") },
    ...(multi ? [{ key: "currency", label: t("Moeda", "Currency"), num: true, heat: true, fmt: (x: any) => pp(x) } as Col<any>] : []),
    { key: "total", label: "Total", num: true, heat: true, fmt: (x) => pp(x) },
  ];
}

function allocation(v: View, d: any): (HTMLElement | null)[] {
  const sectors = d.mode === "sectors";
  const multi = d.currency === "multi";
  const rows: any[] = d.rows;
  const secs: SecAttr[] = d.securities ?? [];
  const tt = d.totals ?? {};
  const totalRow = { sector: "Total", wp: rows.reduce((s, r) => s + r.wp, 0), wb: rows.reduce((s, r) => s + r.wb, 0), rp: d.port_ret, rb: d.bench_ret, ...tt, _total: true };
  const curOf = (sector: string) => secs.filter((s) => s.sector === sector).reduce((a, s) => a + (s.currency ?? 0), 0);
  const P = d.period === "ALL" ? t("Início", "Inception") : d.period;
  const W = t("% Peso", "% Wgt"), R = t("Retorno", "Return"), E = t("Efeitos (p.p.)", "Effects (pp)");
  const AG: Record<string, string[]> = { wp: [W, P], wb: [W, P], wd: [W, P], rp: [R, P], rb: [R, P], rd: [R, P],
    allocation: [E, P], selection: [E, P], interaction: [E, P], currency: [E, P], total: [E, P] };
  const cols: Col<any>[] = [
    { key: "sector", label: t("Classe", "Class"), fmt: (x, r) => (r._total ? t("Total", "Total") : sectorName(x)), raw: (r) => r.sector },
    { key: "wp", label: "Port", num: true, fmt: (x) => num(x * 100, 2) },
    ...(sectors ? [{ key: "wb", label: "Bmrk", num: true, fmt: (x: any) => num(x * 100, 2) } as Col<any>,
      { key: "wd", label: "Diff", num: true, raw: (r: any) => r.wp - r.wb, fmt: (_: any, r: any) => pp(r.wp - r.wb), cls: (_: any, r: any) => signClass(r.wp - r.wb) } as Col<any>] : []),
    { key: "rp", label: "Port", num: true, fmt: (x) => pp(x), cls: (x) => signClass(x) },
    ...(sectors ? [{ key: "rb", label: "Bmrk", num: true, fmt: (x: any) => pp(x), cls: (x: any) => signClass(x) } as Col<any>,
      { key: "rd", label: "Diff", num: true, raw: (r: any) => (r.rp == null || r.rb == null ? null : r.rp - r.rb),
        fmt: (_: any, r: any) => (r.rp == null || r.rb == null ? "—" : pp(r.rp - r.rb)), cls: (_: any, r: any) => signClass(r.rp == null || r.rb == null ? null : r.rp - r.rb) } as Col<any>,
      { key: "allocation", label: t("Alocação", "Allocation"), num: true, heat: true, fmt: (x: any) => pp(x), headTitle: "(w_p − w_b)(r_b,s − R_b)" } as Col<any>,
      { key: "selection", label: t("Seleção", "Selection"), num: true, heat: true, fmt: (x: any) => pp(x), headTitle: "w_b (r_p,s − r_b,s)" } as Col<any>,
      { key: "interaction", label: t("Interação", "Interaction"), num: true, heat: true, fmt: (x: any) => pp(x), headTitle: "(w_p − w_b)(r_p,s − r_b,s)" } as Col<any>,
      ...(multi ? [{ key: "currency", label: t("Moeda", "Currency"), num: true, heat: true, raw: (r: any) => (r._total ? tt.currency : curOf(r.sector)),
        fmt: (_: any, r: any) => pp(r._total ? tt.currency : curOf(r.sector)) } as Col<any>] : []),
      { key: "total", label: "Total", num: true, heat: true, raw: (r: any) => (r._total ? tt.total : r.total == null ? null : r.total + (multi ? curOf(r.sector) : 0)),
        fmt: (_: any, r: any) => pp(r._total ? tt.total : r.total == null ? null : r.total + (multi ? curOf(r.sector) : 0)) } as Col<any>] : []),
  ];
  const shown = shownCols("ATTR", cols);
  const viewRows = sectors ? [totalRow, ...rows] : rows;
  const cell = (c: Col<any>, s: SecAttr): string => {
    switch (c.key) {
      case "wp": return num(s.wp * 100, 2);
      case "wb": return num(s.wb * 100, 2);
      case "wd": return pp(s.active);
      case "rp": return s.wp > 0 ? pp(s.ret) : "—";
      case "rb": return s.wb > 0 ? pp(s.ret) : "—";
      case "rd": return "";
      case "allocation": return pp(s.allocation);
      case "selection": return pp(s.selection);
      case "interaction": return "·";
      case "currency": return pp(s.currency);
      case "total": return pp(s.total);
      default: return "";
    }
  };
  const tbl = expandable(groupHead(table(viewRows, shown, { rowClass: (r) => (r._total ? "risk-total" : "pa-class") }), shown, (k) => AG[k] ?? null),
    (i) => (viewRows[i]._total ? [] : secs.filter((s) => s.sector === viewRows[i].sector).sort((a, b) => (b.total ?? b.contrib_p) - (a.total ?? a.contrib_p))
      .map((s) => childRow(s.ticker, shown.slice(1).map((c) => cell(c, s)), shown.slice(1).map((c) => {
        const raw = c.key === "allocation" ? s.allocation : c.key === "selection" ? s.selection : c.key === "currency" ? s.currency : c.key === "total" ? s.total : c.key === "wd" ? s.active : null;
        return `n ${signClass(raw)}`;
      })))));
  tbl.classList.add("pf-find");
  const holdCols: Col<any>[] = [
    { key: "ticker", label: "Ticker", width: "90px" },
    { key: "sector", label: t("Setor", "Sector"), fmt: (x) => sectorName(x), raw: (r) => r.sector },
    { key: "qty", label: t("Qtde.", "Qty"), num: true, width: "100px", fmt: (x) => num(x, x % 1 ? 2 : 0) },
  ];
  return [card(sectors ? t("Atribuição por setor — abra um setor para os ativos (seleção do ativo inclui a interação)", "Attribution by sector — open a sector for its securities (a security's selection includes interaction)")
      : t("Carteira por setor", "Portfolio by sector"), null, tbl),
    card(t("Todos os ativos", "All securities"), null, findable(table(secs, secCols(d), { sortable: true, onRow: (r) => v.run(`${r.ticker} DESC`) }))),
    card(t("Classificação das posições atuais", "Current holdings classification"), null, findable(table(d.holdings, holdCols)))];
}

function groupCols(c: string, multi: boolean): Col<GroupAttr>[] {
  const cl = CLASSIFS.find((x) => x[0] === c) ?? CLASSIFS[0];
  return [
    { key: "id", label: t(cl[2], cl[3]), fmt: (x) => classLabel(c, x), raw: (r) => r.id },
    { key: "n", label: "#", num: true },
    { key: "wp", label: "Port", num: true, fmt: (x) => num(x * 100, 2) },
    { key: "wb", label: "Bmrk", num: true, fmt: (x) => num(x * 100, 2) },
    { key: "active", label: "Diff", num: true, fmt: (x) => pp(x), cls: (x) => signClass(x) },
    { key: "contrib_p", label: "Port", num: true, fmt: (x) => pp(x) },
    { key: "contrib_b", label: "Bmrk", num: true, fmt: (x) => pp(x) },
    { key: "active_contrib", label: "Diff", num: true, fmt: (x) => pp(x), cls: (x) => signClass(x) },
    { key: "allocation", label: t("Alocação", "Allocation"), num: true, heat: true, fmt: (x) => pp(x) },
    { key: "selection", label: t("Seleção", "Selection"), num: true, heat: true, fmt: (x) => pp(x) },
    ...(multi ? [{ key: "currency", label: t("Moeda", "Currency"), num: true, heat: true, fmt: (x: any) => pp(x) } as Col<GroupAttr>] : []),
    { key: "total", label: "Total", num: true, heat: true, fmt: (x) => pp(x) },
  ];
}

function customView(v: View, d: any, p: Params): (HTMLElement | null)[] {
  const secs: SecAttr[] = d.securities ?? [];
  const multi = d.currency === "multi";
  const groups = regroup(secs, keyOf(p.classif));
  const cols = groupCols(p.classif, multi);
  const G: Record<string, string> = { wp: t("% Peso médio", "% Avg Wgt"), wb: t("% Peso médio", "% Avg Wgt"), active: t("% Peso médio", "% Avg Wgt"),
    contrib_p: t("Contribuição (p.p.)", "Contribution (pp)"), contrib_b: t("Contribuição (p.p.)", "Contribution (pp)"), active_contrib: t("Contribuição (p.p.)", "Contribution (pp)"),
    allocation: t("Efeitos (p.p.)", "Effects (pp)"), selection: t("Efeitos (p.p.)", "Effects (pp)"), currency: t("Efeitos (p.p.)", "Effects (pp)"), total: t("Efeitos (p.p.)", "Effects (pp)") };
  const bySec = new Map(secs.map((s) => [s.ticker, s]));
  const tbl = expandable(groupHead(table(groups, cols, { rowClass: () => "pa-class" }), cols, (k) => G[k] ?? null), (i) =>
    p.classif === "ticker" ? [] : groups[i].members.map((tk) => bySec.get(tk)!).sort((a, b) => (b.total ?? 0) - (a.total ?? 0)).map((s) =>
      childRow(s.ticker, ["", num(s.wp * 100, 2), num(s.wb * 100, 2), pp(s.active), pp(s.contrib_p), pp(s.contrib_b), pp(s.contrib_p - s.contrib_b),
        pp(s.allocation), pp(s.selection), ...(multi ? [pp(s.currency)] : []), pp(s.total)],
        ["n", "n", "n", `n ${signClass(s.active)}`, "n", "n", `n ${signClass(s.contrib_p - s.contrib_b)}`, `n ${signClass(s.allocation)}`, `n ${signClass(s.selection)}`, ...(multi ? [`n ${signClass(s.currency)}`] : []), `n ${signClass(s.total)}`])));
  tbl.classList.add("pf-find");
  const chips = el("div", { class: "toolbar" }, el("span", { class: "cap" }, t("Classificação:", "Classification:")),
    ...CLASSIFS.map(([id, , pt, en]) => el("button", { class: `chip${id === p.classif ? " on" : ""}`, onclick: () => v.retail(tailsOf({ ...p, classif: id, sub: "CUSTOM" })) }, t(pt, en))));
  const top = [...groups].filter((g) => g.total != null).sort((a, b) => Math.abs(b.total as number) - Math.abs(a.total as number)).slice(0, 12);
  return [chips,
    el("div", { class: "pa-row2" },
      card(t("Efeito total por grupo", "Total effect by group"), "p.p.", hbars(top.map((g) => ({ label: classLabel(p.classif, g.id), value: g.total })), pp, { signed: true })),
      card(t("Peso ativo médio por grupo", "Average active weight by group"), "%", hbars(top.map((g) => ({ label: classLabel(p.classif, g.id), value: g.active })), (x) => sp(x, 1), { signed: true }))),
    card(t("Atribuição reagrupada — os efeitos dos ativos somados por grupo", "Regrouped attribution — security effects summed by group"), null, tbl),
    el("div", { class: "note" }, t("Os efeitos por ativo (alocação, seleção com interação, moeda) somam o retorno ativo em qualquer agrupamento; a contribuição de cada lado é peso × retorno encadeado pelos mesmos fatores de Cariño (a diferença soma o retorno ativo).",
      "Security effects (allocation, selection with interaction, currency) add up to the active return under any grouping; each side's contribution is weight × return linked with the same Cariño factors (the difference adds up to the active return)."))];
}

// ------------------------------------------------------------------ ATTD

register({
  name: "ATTD",
  title: ["Painel de atribuição", "Attribution dashboard"],
  tails: [...PERIODS, ...BENCHES.map((b) => b[0]), "MULTI", ...CLASSIFS.map((c) => c[1])],
  usage: "ATTD [1M|3M|6M|YTD|12M|ALL] [IBOV|IBXX|SMLL|…] [MULTI] [SECTOR|CLASS|CCY|SEC]",
  help: [
    "Painel da atribuição de desempenho da carteira do LEDGER (mesmos cálculos do ATTR: Brinson–Fachler diário encadeado por Cariño, efeitos por ativo): retornos da carteira, do benchmark e ativo, efeitos de alocação, seleção e moeda; filtros de período, benchmark, moeda e classificação; resumo da distribuição de retornos por classe (peso ativo médio, contribuição ativa, atribuição total, alocação, seleção, efeito moeda), composição média da carteira, efeitos por classe e os 5 maiores e 5 menores ativos por efeito de seleção.",
    "Dashboard of the LEDGER portfolio's performance attribution (the same computation as ATTR: daily Brinson–Fachler linked by Cariño, effects per security): portfolio, benchmark and active returns, allocation, selection and currency effects; period, benchmark, currency and classification filters; return distribution summary by class (average active weight, active contribution, total attribution, allocation, selection, currency effect), average portfolio breakdown, effects by class and the top 5 and bottom 5 securities by selection effect.",
  ],
  async render(v) {
    const p = params(v.ctx.tails);
    wsSync({ bench: p.bench });
    const go = (q: Partial<Params>) => v.retail(tailsOf({ ...p, ...q, sub: "OVERVIEW" }).filter((x) => !SUBS.some((s) => s[0] === x)));
    v.tool.replaceChildren(withBar(v, { title: t("Painel de atribuição", "Attribution Dashboard"), cmds: [["ATTR", t("Atribuição (relatório)", "Attribution (report)")], ...SUITE_CMDS("ATTR")] }));
    // left column of the reference BI page: each filter = orange label, the current value in bold, a dropdown
    const dateV = el("span", { class: "pd-f-v" }, "—");
    const filt = (label: string, value: string | Node, opts: [string, string][] | null, cur = "", on?: (x: string) => void) => {
      const mk = (o: [string, string][]) => {
        const sel = el("select", { class: "pd-sel", disabled: !on, "aria-label": label, onchange: () => on?.(sel.value) },
          ...o.map(([x, l]) => el("option", { value: x, selected: x === cur }, l))) as HTMLSelectElement;
        return sel;
      };
      const s = opts ? mk(opts) : null;
      return el("div", { class: "pd-f" }, el("div", { class: "pd-f-l" }, label), typeof value === "string" ? el("span", { class: "pd-f-v" }, value) : value, s);
    };
    const benchName = (c: string) => { const b = BENCHES.find((x) => x[0] === c); return b ? t(b[1], b[2]) : c; };
    const cl = CLASSIFS.find((c) => c[0] === p.classif) ?? CLASSIFS[0];
    const side = el("aside", { class: "pd-side" },
      el("div", { class: "pd-brand" }, "PersonalBB"),
      filt(t("Carteira", "Portfolio"), "LEDGER", [["LEDGER", t("Carteira padrão", "Default Portfolio")]], "LEDGER"),
      filt(t("Data", "Date"), dateV, null),
      filt(t("Período", "Period"), p.period === "ALL" ? t("Início", "Inception") : p.period, PERIODS.map((x) => [x, x === "ALL" ? t("Início", "Inception") : x]), p.period, (x) => go({ period: x })),
      filt("Benchmark", p.bench, BENCHES.map(([c, pt, en]) => [c, t(pt, en)]), p.bench, (x) => go({ bench: x })),
      filt(t("Moeda", "Currency"), p.currency === "multi" ? "BRL+USD" : "BRL", [["brl", "BRL"], ["multi", "BRL+USD"]], p.currency, (x) => go({ currency: x })),
      filt(t("Classificação", "Classification"), t(cl[2], cl[3]), CLASSIFS.map(([id, , pt, en]) => [id, t(pt, en)]), p.classif, (x) => go({ classif: x })),
      filt(t("Intervalo de cálculo", "Calc Interval"), t("DIÁRIO", "DAILY"), [["D", t("Diário", "Daily")]], "D"),
      el("button", { class: "btn sm pd-rep", title: benchName(p.bench), onclick: () => v.run(`ATTR ${tailsOf(p).join(" ")}`) }, t("Relatório (ATTR) »", "Report (ATTR) »")));
    const host = el("div", { class: "pd-main" }, el("div", { class: "pa-empty" }, t("calculando a atribuição…", "computing the attribution…")));
    v.body.replaceChildren(el("div", { class: "pd" }, side, host));
    try {
      const d: any = await api(`/api/attr?${qs({ period: p.period, bench: p.bench, currency: p.currency })}`, { signal: v.signal, timeoutMs: SLOW_MS });
      if (d.empty) { host.replaceChildren(el("div", { class: "empty" }, t("Sem operações no LEDGER para o período", "No LEDGER trades for the period"))); return; }
      dateV.textContent = date(d.until);
      dashboard(v, host, d, p);
    } catch (e) {
      host.replaceChildren(el("div", { class: "note warn" }, String((e as Error).message)));
    }
  },
});

/** The BI page of reference 5: KPI figures, Return Distribution Summary (%), Sector Breakdown donut, Attribution
 *  Effects bars, Top / Bottom 5 securities by selection effect. Figures in % / p.p. as plain numbers. */
function dashboard(v: View, host: HTMLElement, d: any, p: Params) {
  const tt = d.totals ?? {};
  const secs: SecAttr[] = d.securities ?? [];
  const multi = d.currency === "multi";
  const selI = tt.selection != null ? tt.selection + (tt.interaction ?? 0) : null;
  const kpi = (label: string, x: number | null | undefined, title = "") => el("div", { class: "pd-kpi", title }, el("div", { class: "pd-kpi-l" }, label), el("div", { class: "pd-kpi-v" }, p2(x)));
  const kpis = el("div", { class: "pd-kpis" },
    kpi(t("Retorno da carteira", "Portfolio Return"), d.port_ret, `${date(d.since)} → ${date(d.until)}`),
    kpi(t("Retorno do benchmark", "Benchmark Return"), d.bench_ret, d.bench_label),
    kpi(t("Retorno ativo", "Active Return"), d.active, t("carteira − benchmark", "portfolio − benchmark")),
    kpi(t("Efeito alocação", "Allocation Effect"), tt.allocation),
    kpi(t("Efeito seleção", "Selection Effect"), selI, t("com a interação", "interaction included")),
    multi ? kpi(t("Efeito moeda", "Currency Effect"), tt.currency) : null);
  const groups = regroup(secs, keyOf(p.classif)).sort((a, b) => b.active - a.active);
  const label = (id: string) => classLabel(p.classif, id);
  const cl = CLASSIFS.find((c) => c[0] === p.classif) ?? CLASSIFS[0];
  const dcols: Col<GroupAttr>[] = [
    { key: "id", label: t(cl[2], cl[3]), fmt: (x) => label(x), raw: (r) => r.id, cls: () => "pd-lab" },
    { key: "active", label: t("Peso ativo médio", "Active Avg Weight"), num: true, fmt: (x) => p2(x) },
    { key: "active_contrib", label: t("Contrib. ativa ao retorno", "Active Contr to Rtn"), num: true, fmt: (x) => p2(x) },
    { key: "total", label: t("Atribuição total", "Total Attribution"), num: true, fmt: (x) => p2(x) },
    { key: "allocation", label: t("Efeito alocação", "Allocation Effect"), num: true, fmt: (x) => p2(x) },
    { key: "selection", label: t("Efeito seleção", "Selection Effect"), num: true, fmt: (x) => p2(x) },
    { key: "currency", label: t("Efeito moeda", "Currency Effect"), num: true, fmt: (x) => p2(x) },
  ];
  const sum = (k: keyof GroupAttr) => groups.reduce((s, g) => s + ((g[k] as number) ?? 0), 0);
  const totRow: any = { id: t("Total", "Total"), active: sum("active"), active_contrib: sum("active_contrib"), total: tt.total ?? sum("total"),
    allocation: sum("allocation"), selection: sum("selection"), currency: sum("currency"), _t: true };
  const distTbl = table([...groups, totRow], dcols, { sortable: true, rowClass: (r: any) => (r._t ? "risk-total" : "") });
  const held = groups.filter((g) => g.wp > 1e-6).sort((a, b) => b.wp - a.wp);
  const top8 = held.slice(0, 8);
  const rest = held.slice(8).reduce((s, g) => s + g.wp, 0);
  const donutItems = [...top8.map((g, i) => ({ label: label(g.id), value: g.wp, color: SERIES(i) })), ...(rest > 1e-6 ? [{ label: t("Outros", "Others"), value: rest, color: "var(--text-faint)" }] : [])];
  const eff = effectBars([
    { label: t("Alocação", "Allocation"), value: tt.allocation ?? null, color: "var(--pa-blue)" },
    { label: t("Seleção", "Selection"), value: selI, color: "var(--text-primary)" },
    ...(multi ? [{ label: t("Moeda", "Currency"), value: tt.currency ?? null, color: "var(--bb-amber-text)" }] : []),
  ], (x) => num(x * 100, 2), multi ? t("Alocação, seleção e moeda", "Allocation, Selection and Currency") : t("Alocação e seleção", "Allocation and Selection"));
  const tb = topBottom(secs.filter((s) => s.selection != null), (s) => s.selection, 5);
  const tbCols: Col<SecAttr>[] = [
    { key: "ticker", label: t("Ativo", "Securities"), cls: () => "pd-lab", title: (r) => sectorName(r.sector) },
    { key: "active", label: t("Peso ativo", "Active Weight"), num: true, fmt: (x) => p2(x) },
    { key: "ret", label: t("Retorno total", "Total Return"), num: true, fmt: (x) => p2(x) },
    { key: "selection", label: t("Efeito seleção", "Selection Effect"), num: true, fmt: (x) => p2(x) },
  ];
  const sec = (title: string, ...body: (HTMLElement | null)[]) => el("section", { class: "pd-sec" }, el("div", { class: "pd-sec-t" }, title), ...body.filter((x): x is HTMLElement => !!x));
  host.replaceChildren(kpis,
    sec(t("Resumo da distribuição de retornos (%)", "Return Distribution Summary (%)"), el("div", { class: "pd-scroll" }, distTbl)),
    el("div", { class: "pd-row" },
      sec(t(`Composição por ${cl[2].toLowerCase()} (%)`, `${cl[3]} Breakdown (%)`), donutItems.length ? donutOut(donutItems, (x) => pct(x, 1)) : el("div", { class: "pa-empty" }, "—")),
      sec(t("Efeitos de atribuição", "Attribution Effects"), eff)),
    el("div", { class: "pd-row" },
      sec(t("5 maiores por efeito seleção", "Top 5 Securities by Selection Effect"), table(tb.top, tbCols, { onRow: (r) => v.run(`${r.ticker} DESC`) })),
      sec(t("5 menores por efeito seleção", "Bottom 5 Securities by Selection Effect"), table(tb.bottom, tbCols, { onRow: (r) => v.run(`${r.ticker} DESC`) }))),
    el("div", { class: "note" }, t(`Benchmark: ${d.bench_label}. ${d.n_days} pregões. Valores em % e p.p.; efeitos por ativo somados por ${cl[2].toLowerCase()} (a soma é o retorno ativo).`,
      `Benchmark: ${d.bench_label}. ${d.n_days} sessions. Values in % and pp; security effects summed by ${cl[3].toLowerCase()} (they add up to the active return).`)));
  v.setExport(() => tableExport(`attd_${p.period}_${p.bench}`, groups as any[], dcols as any));
  v.subtitle(`${d.bench_name} · ${p.period}`);
  v.status({ source: [t("LEDGER + preços ajustados", "LEDGER + adjusted prices"), d.bench_source].filter(Boolean).join(" · "),
             base: `Brinson–Fachler · ${p.period}`, badge: "fresh", badgeText: t("calculado", "computed") });
}
