// INS: insider trades — B3 (CVM "negociações de administradores e pessoas vinculadas", via brapi Pro) and
// US ids "<TICKER>.US" (SEC EDGAR Form 4 / 4/A, one row per transaction with the insider's name).
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { barChart } from "./fii";
import { ownCard, ownCards, ownHead, ownSect, ownTable, ownTabs, segOf } from "./ownkit";
import "./ownership.css";

const PERIODS: Record<string, number> = { "6M": 6, "12M": 12, "24M": 24, "36M": 36, "60M": 60, MAX: 96 };
const KIND: Record<string, [string, string]> = { buy: ["Compra", "Buy"], sell: ["Venda", "Sell"], other: ["Outra", "Other"] };
const signed = (x: number | null | undefined, f: (n: number) => string) => (x == null ? null : (x > 0 ? "+" : "") + f(x));
const isUS = (sec: string) => /\.US$/i.test(sec);

register({
  name: "INS",
  title: ["Negociações de insiders", "Insider trades"],
  needsSecurity: true,
  tails: Object.keys(PERIODS),
  aliases: ["PHDC"],
  usage: "<TICKER> INS [6M|12M|24M|36M|60M|MAX]  (PETR4 INS · AAPL.US INS)",
  help: [
    "B3 (ex.: PETR4 INS): negociações de administradores, controladores e pessoas vinculadas informadas mensalmente à CVM (desde dez/2018), via brapi Pro (requer BRAPI_TOKEN). A CVM agrupa as pessoas por cargo (controlador, conselho, diretoria, conselho fiscal, órgão estatutário), sem identificar indivíduos. Compras e vendas vêm do tipo de movimentação (Compra…/Venda…); posse, saída do cargo, transferências etc. aparecem como 'outra' e não entram nas somas. "
      + "EUA (ex.: AAPL.US INS): cada Form 4 / 4/A arquivado na SEC EDGAR (requer SEC_USER_AGENT em SOURCES), com o nome de quem negociou, cargo (officer, conselheiro, acionista com 10%+, outro), ações após a operação, posse direta/indireta e plano 10b5-1. Só os códigos P (compra) e S (venda) de ações contam como negociação; A (concessão), M (exercício), F (imposto), G (doação), derivativos etc. aparecem como 'outra' com o significado do código. Um Form 4/A substitui as linhas do formulário que corrige; filings conjuntos contam uma vez. Até 120 formulários por consulta, os mais recentes (o aviso diz quando truncou). "
      + "Calculado aqui: saldo mensal (ações e R$/US$ comprados − vendidos), resumo por cargo e razão compra/venda em valor e em número de negociações. Data = negociação; entrega = arquivamento na CVM ou na SEC. Dados ausentes (ex.: preço só em nota de rodapé) ficam em branco, nunca zero.",
    "B3 (e.g. PETR4 INS): trades by officers, directors, controlling shareholders and related persons, reported monthly to CVM (since Dec 2018), via brapi Pro (needs BRAPI_TOKEN). CVM groups people by role (controller, board, executive officers, fiscal council, statutory body) and never names individuals. Buys and sells come from the movement type (Compra…/Venda…); grants of office, departures, transfers etc. show as 'other' and are not summed. "
      + "US (e.g. AAPL.US INS): every Form 4 / 4/A filed on SEC EDGAR (needs SEC_USER_AGENT in SOURCES), with the insider's name, role (officer, director, 10% owner, other), shares owned after the transaction, direct/indirect ownership and the 10b5-1 plan flag. Only codes P (purchase) and S (sale) of shares count as trades; A (award), M (exercise), F (tax withholding), G (gift), derivatives etc. show as 'other' with the code's meaning. A Form 4/A replaces the rows of the filing it amends; joint filings count once. Up to 120 filings per query, newest first (a note says when the list was cut). "
      + "Computed in-house: monthly net (shares and R$/US$ bought − sold), per-role summary and buy/sell ratio by value and by trade count. Date = trade date; filed = CVM or SEC filing date. Missing data (e.g. a price given only in a footnote) is blank, never zero.",
  ],
  async render(v) {
    const per = v.ctx.tails.find((x) => x in PERIODS) ?? "12M";
    const us = isUS(v.ctx.security ?? "");
    const portfolio = v.ctx.tails.includes("PORT");
    const select = (key: string, label: string, values: string[]) => [key,
      el("select", { class: "field", "aria-label": label }, el("option", { value: "" }, label),
        ...values.map((value) => el("option", { value }, value))) as HTMLSelectElement] as const;
    const filters = [
      select("companyRelation", t("Relação societária", "Company relation"), ["company", "parent", "subsidiary", "all"]),
      select("direction", t("Direção", "Direction"), ["credit", "debit"]),
      select("roleGroup", t("Grupo do cargo", "Role group"), ["controller", "board", "director", "fiscalCouncil", "statutoryBody"]),
      select("allVersions", t("Todas as versões", "All versions"), ["true", "false"]),
      ["movementType", el("input", { class: "field", placeholder: t("Movimento", "Movement") }) as HTMLInputElement] as const,
    ];
    const load = async (refresh = false) => {
      loading(v, us ? "SEC EDGAR (Form 4)" : "brapi Pro (CVM)");
      try {
        const d = await api(`/api/insiders/${portfolio ? "PORT" : v.ctx.security}?${qs({ months: PERIODS[per], scope: portfolio ? "portfolio" : undefined,
          ...Object.fromEntries(filters.map(([key, field]) => [key, field.value])), refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        if (!portfolio) return renderIns(v, d);
        const rows = (d.companies ?? []).flatMap((company: any) =>
          company.transactions.map((r: any) => ({ ...r, ticker: company.symbol, currency: company.currency, source: company.source })));
        rows.sort((a: any, b: any) => String(b.date).localeCompare(String(a.date)));
        v.body.replaceChildren(...Object.entries(d.errors ?? {}).map(([symbol, error]) =>
          el("div", { class: "note warn" }, `${symbol}: ${error}`)),
          table(rows, [
            { key: "ticker", label: t("Ativo", "Security") }, { key: "date", label: t("Data", "Date") },
            { key: "role_group", label: t("Cargo", "Role") }, { key: "kind", label: t("Movimento", "Movement") },
            { key: "version", label: t("Versão", "Version") },
            { key: "qty", label: t("Quantidade", "Quantity") }, { key: "value", label: t("Valor", "Value") },
            { key: "currency", label: t("Moeda", "Currency") }, { key: "source", label: t("Fonte", "Source") },
          ], { sortable: true }));
      } catch (e) {
        showError(v, e);
      }
    };
    v.tool.replaceChildren(ownTabs(v, "INS"), el("span", { class: "tb-sep" }),
      segOf(Object.keys(PERIODS).map((k) => ({ label: k, on: k === per, run: () => v.retail([...v.ctx.tails.filter((x) => !(x in PERIODS)), k]) }))),
      el("button", { class: "chip", "aria-pressed": String(portfolio),
        onclick: () => v.retail(portfolio ? [per] : [per, "PORT"]) }, t("Carteira", "Portfolio")),
      ...(!us || portfolio ? filters.map(([, field]) => field) : []),
      el("span", { class: "tb-spacer" }),
      el("button", { class: "btn", onclick: () => load(true), title: us ? t("Reler a lista de filings da SEC", "Re-read the SEC filing list") : t("Ignorar cache e consultar a brapi", "Bypass cache and query brapi") }, t("Atualizar", "Refresh")));
    await load();
  },
});

function renderIns(v: View, d: any) {
  v.subtitle(d.company ?? d.symbol);
  const us = d.market === "US";
  const cur = d.currency === "USD" ? "US$" : "R$";
  const filedLabel = us ? t("Entrega SEC", "SEC filed") : t("Entrega CVM", "Filed");
  const s = d.summary ?? {};
  const rows: any[] = d.transactions ?? [];
  const ratio = (x: number | null | undefined) => (x != null ? `${num(x, 2)}x` : null);
  const head = [
    ownHead(d.symbol, d.company, [[t("Período", "Period"), `${date(d.start)} – ${date(d.end)}`],
      [t("Movimentações", "Movements"), us ? `${rows.length} · ${d.documents ?? 0} Form 4` : `${rows.length}${d.total != null && d.total !== rows.length ? ` / ${d.total}` : ""}`],
      d.latest_filing ? [us ? t("Último Form 4 na SEC", "Latest SEC Form 4") : t("Última entrega CVM", "Latest CVM filing"), date(d.latest_filing)] : null]),
    d.fixture ? el("div", { class: "note warn" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
    ...(d.notes ?? []).map((n: string) => el("div", { class: "note warn" }, n)),
    d.all_versions ? null : ownCards(
      ownCard(t("Atividade", "Activity"), [[t("Compras", "Buys"), `${s.buys ?? 0} · ${cur} ${big(s.buy_value)}`, "up"], [t("Vendas", "Sells"), `${s.sells ?? 0} · ${cur} ${big(s.sell_value)}`, "down"],
        s.others ? [t("Outras", "Other"), String(s.others), "", us ? t("Códigos A, M, F, G, derivativos etc. — fora das somas", "Codes A, M, F, G, derivatives etc. — not summed")
          : t("Posse, saída, transferências etc. — fora das somas", "Grants, departures, transfers etc. — not summed")] : null],
        t("calculado", "computed")),
      ownCard(t("Saldo", "Net"), [[t("Ações", "Shares"), signed(s.net_qty, (x) => big(x)), signClass(s.net_qty)], [cur, signed(s.net_value, (x) => big(x)), signClass(s.net_value),
        t("Calculado: compras − vendas", "Computed: buys − sells")]]),
      ownCard(t("Razão compra/venda", "Buy/sell ratio"), [[`${t("Em valor", "By value")} (${cur})`, ratio(s.buy_sell_value_ratio), "", t("Calculado: valor comprado ÷ valor vendido (nulo sem vendas)", "Computed: value bought ÷ value sold (null without sells)")],
        [t("Em nº de negociações", "By trade count"), ratio(s.buy_sell_count_ratio)]]))];
  if (!rows.length) {
    v.body.replaceChildren();
    emptyState(v, "Nenhuma movimentação de insiders no período", "No insider movements in the period", [`${v.ctx.security} INS 36M`]);
    v.body.prepend(...head.filter((x): x is HTMLElement => !!x));
    return status(v, d);
  }

  // Monthly net value (R$): green = net buying, red = net selling; months without trades are not drawn.
  const months: any[] = d.by_month ?? [];
  const chart = months.length ? [ownSect(t(`Saldo mensal (${cur} comprado − vendido)`, `Monthly net (${cur} bought − sold)`)), el("div", { class: "own-chart" },
    (() => {
      const svg = barChart(months.map((m) => ({
        label: `${m.month.slice(5, 7)}/${m.month.slice(2, 4)}`, value: m.net_value,
        title: `${m.month}: ${t("compras", "buys")} ${m.buys} (${cur} ${big(m.buy_value)}) · ${t("vendas", "sells")} ${m.sells} (${cur} ${big(m.sell_value)})`
          + ` · ${t("saldo", "net")} ${cur} ${signed(m.net_value, (x) => big(x)) ?? "—"} · ${signed(m.net_qty, (x) => big(x)) ?? "—"} ${t("ações", "shares")}`,
      })), (x) => big(x), { color: "var(--up)", neg: "var(--down)" });
      return svg;
    })())] : [];

  const moneyCol = (key: string, label: string, sign = false): Col<any> =>
    ({ key, label, num: true, fmt: (x) => (x == null ? null : sign ? signed(x, (n) => big(n)) : big(x)), cls: sign ? (x) => signClass(x) : undefined });
  const roleCols: Col<any>[] = [
    { key: "role_group", label: t("Cargo", "Role"), fmt: (_, r) => t(r.pt, r.en), title: (r) => r.role ?? undefined },
    { key: "buys", label: t("Compras", "Buys"), num: true },
    { key: "sells", label: t("Vendas", "Sells"), num: true },
    { key: "others", label: t("Outras", "Other"), num: true },
    moneyCol("buy_qty", t("Ações compradas", "Shares bought")),
    moneyCol("sell_qty", t("Ações vendidas", "Shares sold")),
    moneyCol("net_qty", t("Saldo ações", "Net shares"), true),
    moneyCol("buy_value", t(`${cur} comprado`, `${cur} bought`)),
    moneyCol("sell_value", t(`${cur} vendido`, `${cur} sold`)),
    moneyCol("net_value", t(`Saldo ${cur}`, `Net ${cur}`), true),
  ];

  const kindSel = el("select", { class: "field sm", title: t("Tipo", "Type") },
    el("option", { value: "" }, t("todas", "all")), ...Object.entries(KIND).map(([k, l]) => el("option", { value: k }, t(...l)))) as HTMLSelectElement;
  const usCols: Col<any>[] = [
    { key: "shares_after", label: t("Ações após", "Shares after"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "direct", label: t("Posse", "Own."), fmt: (x) => (x === "D" ? t("Direta", "Direct") : x === "I" ? t("Indireta", "Indirect") : x), title: (r) => r.nature ?? undefined },
    { key: "plan_10b5_1", label: "10b5-1", fmt: (x) => (x == null ? null : x ? t("sim", "yes") : t("não", "no")),
      headTitle: t("Operação sob plano 10b5-1 (campo aff10b5One do Form 4)", "Trade under a 10b5-1 plan (Form 4 aff10b5One flag)") },
    { key: "link", label: "SEC", raw: (r) => r.accession ?? null,
      fmt: (x, r) => (x ? el("a", { href: x, target: "_blank", rel: "noopener noreferrer", title: `${r.accession ?? ""}${r.amendment ? " · 4/A" : ""}` }, r.amendment ? "4/A ↗" : "4 ↗") : null) },
  ];
  const txCols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: date },
    { key: "filing_date", label: filedLabel, fmt: date },
    ...(d.all_versions ? [{ key: "version", label: t("Versão", "Version"), num: true }] : []),
    ...(us ? [{ key: "name", label: t("Insider", "Insider"), title: (r: any) => (r.owner_cik ? `CIK ${r.owner_cik}` : undefined) }] : []),
    { key: "role", label: t("Cargo", "Role") },
    { key: "kind", label: t("Tipo", "Type"), fmt: (x) => (KIND[x] ? t(...KIND[x]) : x), cls: (x) => (x === "buy" ? "up" : x === "sell" ? "down" : "") },
    { key: "movement", label: t("Movimentação", "Movement"), fmt: (x, r) => (r.movement_en ? t(x, r.movement_en) : x) },
    { key: "security_class", label: us ? t("Título", "Security") : t("Classe", "Class"), fmt: (x, r) => [r.security_type, x].filter(Boolean).join(" ") || null },
    { key: "qty", label: t("Qtde", "Qty"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "value", label: t(`Valor (${cur})`, `Value (${cur})`), num: true, fmt: (x) => (x == null ? null : big(x)) },
    ...(us ? usCols : [
      { key: "intermediary", label: t("Intermediário", "Broker") },
      { key: "company_relation", label: t("Emissor", "Issuer"), fmt: (x: any) => (x === "company" ? null : x), title: (r: any) => r.security_company ?? undefined },
    ]),
  ];
  const txHolder = el("div");
  const paintTx = () => txHolder.replaceChildren(ownTable(table(rows.filter((r) => !kindSel.value || r.kind === kindSel.value), txCols, { sortable: true })));
  kindSel.addEventListener("change", paintTx);
  paintTx();

  fill(v.body, ...head, ...chart,
    ...(d.all_versions ? [] : [
    ownSect(t("Por cargo (calculado)", "By role (computed)")),
    ownTable(table(d.by_role ?? [], roleCols, { sortable: true }))]),
    ownSect(t("Movimentações", "Movements"), el("div", { class: "chips" },
      s.buy_qty != null && s.sell_qty != null && s.buy_qty + s.sell_qty > 0
        ? el("span", { class: "own-note" }, `${t("compras", "buys")} ${pct(s.buy_qty / (s.buy_qty + s.sell_qty), 0)} ${t("das ações negociadas", "of shares traded")}`) : null, kindSel)),
    txHolder);
  v.setExport(() => tableExport(`${d.symbol}_insiders`, rows, txCols));
  status(v, d);
}

function status(v: View, d: any) {
  v.status({ source: d.source, ingested: d.ingested_at, published: d.latest_filing, event: d.latest_report,
             base: d.market === "US" ? t("SEC Form 4; somas só dos códigos P/S", "SEC Form 4; sums of codes P/S only")
               : t("CVM agrupa por cargo; somas só de compras/vendas", "CVM groups by role; sums of buys/sells only"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
}
