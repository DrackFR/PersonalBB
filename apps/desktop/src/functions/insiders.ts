// INS: insider trades (CVM "negociações de administradores e pessoas vinculadas") via brapi Pro.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { barChart } from "./fii";

const PERIODS: Record<string, number> = { "6M": 6, "12M": 12, "24M": 24, "36M": 36, "60M": 60, MAX: 96 };
const KIND: Record<string, [string, string]> = { buy: ["Compra", "Buy"], sell: ["Venda", "Sell"], other: ["Outra", "Other"] };
const signed = (x: number | null | undefined, f: (n: number) => string) => (x == null ? null : (x > 0 ? "+" : "") + f(x));

register({
  name: "INS",
  title: ["Negociações de insiders", "Insider trades"],
  needsSecurity: true,
  tails: Object.keys(PERIODS),
  aliases: ["PHDC"],
  usage: "<TICKER> INS [6M|12M|24M|36M|60M|MAX]",
  help: [
    "Negociações de administradores, controladores e pessoas vinculadas informadas mensalmente à CVM (desde dez/2018), via brapi Pro (requer BRAPI_TOKEN). A CVM agrupa as pessoas por cargo (controlador, conselho, diretoria, conselho fiscal, órgão estatutário), sem identificar indivíduos. Compras e vendas vêm do tipo de movimentação (Compra…/Venda…); posse, saída do cargo, transferências etc. aparecem como 'outra' e não entram nas somas. Calculado aqui: saldo mensal (ações e R$ compradas − vendidas), resumo por cargo e razão compra/venda em valor e em número de negociações. Data = negociação; entrega = arquivamento na CVM. Dados ausentes ficam em branco, nunca zero.",
    "Trades by officers, directors, controlling shareholders and related persons, reported monthly to CVM (since Dec 2018), via brapi Pro (needs BRAPI_TOKEN). CVM groups people by role (controller, board, executive officers, fiscal council, statutory body) and never names individuals. Buys and sells come from the movement type (Compra…/Venda…); grants of office, departures, transfers etc. show as 'other' and are not summed. Computed in-house: monthly net (shares and R$ bought − sold), per-role summary and buy/sell ratio by value and by trade count. Date = trade date; filed = CVM filing date. Missing data is blank, never zero.",
  ],
  async render(v) {
    const per = v.ctx.tails.find((x) => x in PERIODS) ?? "12M";
    const load = async (refresh = false) => {
      loading(v, "brapi Pro (CVM)");
      try {
        const d = await api(`/api/insiders/${v.ctx.security}?${qs({ months: PERIODS[per], refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        renderIns(v, d);
      } catch (e) {
        showError(v, e);
      }
    };
    v.tool.replaceChildren(
      ...Object.keys(PERIODS).map((k) => el("button", { class: `chip ${k === per ? "on" : ""}`, onclick: () => v.retail([...v.ctx.tails.filter((x) => !(x in PERIODS)), k]) }, k)),
      el("span", { style: { width: "8px" } }),
      el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache e consultar a brapi", "Bypass cache and query brapi") }, t("Atualizar", "Refresh")));
    await load();
  },
});

function renderIns(v: View, d: any) {
  v.subtitle(d.company ?? d.symbol);
  const s = d.summary ?? {};
  const rows: any[] = d.transactions ?? [];
  const head = [
    el("div", { class: "chips", style: { padding: "6px 8px" } },
      el("span", { class: "covchip" }, `${date(d.start)} – ${date(d.end)}`),
      el("span", { class: "covchip" }, `${rows.length} ${t("movimentações", "movements")}` + (d.total != null && d.total !== rows.length ? ` / ${d.total}` : "")),
      el("span", { class: "covchip up" }, `${t("Compras", "Buys")}: ${s.buys ?? 0} · R$ ${big(s.buy_value)}`),
      el("span", { class: "covchip down" }, `${t("Vendas", "Sells")}: ${s.sells ?? 0} · R$ ${big(s.sell_value)}`),
      el("span", { class: `covchip ${signClass(s.net_value)}`, style: { fontStyle: "italic" }, title: t("Calculado: compras − vendas", "Computed: buys − sells") },
        `${t("Saldo", "Net")}: ${signed(s.net_qty, (x) => big(x)) ?? "—"} ${t("ações", "shares")} · R$ ${signed(s.net_value, (x) => big(x)) ?? "—"}`),
      el("span", { class: "covchip", style: { fontStyle: "italic" }, title: t("Calculado: valor comprado ÷ valor vendido (nulo sem vendas)", "Computed: value bought ÷ value sold (null without sells)") },
        `${t("Compra/venda (R$)", "Buy/sell (R$)")}: ${s.buy_sell_value_ratio != null ? num(s.buy_sell_value_ratio, 2) + "x" : "—"}`),
      el("span", { class: "covchip", style: { fontStyle: "italic" } },
        `${t("Compra/venda (nº)", "Buy/sell (#)")}: ${s.buy_sell_count_ratio != null ? num(s.buy_sell_count_ratio, 2) + "x" : "—"}`),
      s.others ? el("span", { class: "covchip", title: t("Posse, saída, transferências etc. — fora das somas", "Grants, departures, transfers etc. — not summed") },
        `${s.others} ${t("outras", "other")}`) : null,
      d.latest_filing ? el("span", { class: "covchip" }, `${t("Última entrega CVM", "Latest CVM filing")}: ${date(d.latest_filing)}`) : null,
      ...(d.notes ?? []).map((n: string) => el("span", { class: "covchip down" }, n))),
    d.fixture ? el("div", { class: "note" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
  ];
  if (!rows.length) {
    v.body.replaceChildren();
    emptyState(v, "Nenhuma movimentação de insiders no período", "No insider movements in the period", [`${v.ctx.security} INS 36M`]);
    v.body.prepend(...head.filter((x): x is HTMLDivElement => !!x));
    return status(v, d);
  }

  // Monthly net value (R$): green = net buying, red = net selling; months without trades are not drawn.
  const months: any[] = d.by_month ?? [];
  const chart = months.length ? el("div", { style: { padding: "2px 8px" } },
    el("div", { style: { color: "var(--label)", fontSize: "11px", padding: "4px 0" } }, t("Saldo mensal (R$ comprado − vendido)", "Monthly net (R$ bought − sold)")),
    (() => {
      const svg = barChart(months.map((m) => ({
        label: `${m.month.slice(5, 7)}/${m.month.slice(2, 4)}`, value: m.net_value,
        title: `${m.month}: ${t("compras", "buys")} ${m.buys} (R$ ${big(m.buy_value)}) · ${t("vendas", "sells")} ${m.sells} (R$ ${big(m.sell_value)})`
          + ` · ${t("saldo", "net")} R$ ${signed(m.net_value, (x) => big(x)) ?? "—"} · ${signed(m.net_qty, (x) => big(x)) ?? "—"} ${t("ações", "shares")}`,
      })), (x) => big(x), { color: "var(--up)", neg: "var(--down)" });
      svg.style.width = "100%";
      svg.style.maxWidth = "900px";
      svg.style.height = "auto";
      return svg;
    })()) : null;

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
    moneyCol("buy_value", t("R$ comprado", "R$ bought")),
    moneyCol("sell_value", t("R$ vendido", "R$ sold")),
    moneyCol("net_value", t("Saldo R$", "Net R$"), true),
  ];

  const kindSel = el("select", { title: t("Tipo", "Type") },
    el("option", { value: "" }, t("todas", "all")), ...Object.entries(KIND).map(([k, l]) => el("option", { value: k }, t(...l)))) as HTMLSelectElement;
  const txCols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: date },
    { key: "filing_date", label: t("Entrega CVM", "Filed"), fmt: date },
    { key: "role", label: t("Cargo", "Role") },
    { key: "kind", label: t("Tipo", "Type"), fmt: (x) => (KIND[x] ? t(...KIND[x]) : x), cls: (x) => (x === "buy" ? "up" : x === "sell" ? "down" : "") },
    { key: "movement", label: t("Movimentação", "Movement") },
    { key: "security_class", label: t("Classe", "Class"), fmt: (x, r) => [r.security_type, x].filter(Boolean).join(" ") || null },
    { key: "qty", label: t("Qtde", "Qty"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "value", label: t("Valor (R$)", "Value (R$)"), num: true, fmt: (x) => (x == null ? null : big(x)) },
    { key: "intermediary", label: t("Intermediário", "Broker") },
    { key: "company_relation", label: t("Emissor", "Issuer"), fmt: (x) => (x === "company" ? null : x), title: (r) => r.security_company ?? undefined },
  ];
  const txHolder = el("div");
  const paintTx = () => txHolder.replaceChildren(table(rows.filter((r) => !kindSel.value || r.kind === kindSel.value), txCols, { sortable: true }));
  kindSel.addEventListener("change", paintTx);
  paintTx();

  fill(v.body, ...head, chart,
    el("div", { style: { color: "var(--label)", fontSize: "11px", padding: "8px 8px 2px" } }, t("Por cargo (calculado)", "By role (computed)")),
    table(d.by_role ?? [], roleCols, { sortable: true }),
    el("div", { style: { display: "flex", gap: "8px", alignItems: "center", padding: "8px 8px 2px" } },
      el("span", { style: { color: "var(--label)", fontSize: "11px" } }, t("Movimentações", "Movements")), kindSel,
      s.buy_qty != null && s.sell_qty != null && s.buy_qty + s.sell_qty > 0
        ? el("span", { class: "muted", style: { fontSize: "11px" } }, `${t("compras", "buys")} ${pct(s.buy_qty / (s.buy_qty + s.sell_qty), 0)} ${t("das ações negociadas", "of shares traded")}`) : null),
    txHolder);
  v.setExport(() => tableExport(`${d.symbol}_insiders`, rows, txCols));
  status(v, d);
}

function status(v: View, d: any) {
  v.status({ source: d.source, ingested: d.ingested_at, published: d.latest_filing, event: d.latest_report,
             base: t("CVM agrupa por cargo; somas só de compras/vendas", "CVM groups by role; sums of buys/sells only"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
}
