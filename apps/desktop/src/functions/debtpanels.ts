// BBT (worker: bbt.py) and DDISH (ddishist.py): the US Treasury bill panel and a company's debt distribution over time.
// docs/bbt.md, docs/ddishist.md.
import { api } from "../api";
import { register } from "../command";
import { big, date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, table, tableExport, type Col } from "../ui";
import { card, lineChart, note } from "./altdata";
import { sourceList, statusOf } from "./macrosurv";
import { bp, calc, n, pc, signCls } from "./ratesxkit";

const root = (v: View) => { const r = el("div", { class: "alt-root" }); v.body.replaceChildren(r); return r; };
const get = async (v: View, path: string, what: string) => { loading(v, what); return api(path, { signal: v.signal, timeoutMs: 180_000 }); };
const moved = (x: number | null | undefined) => (x == null ? "—" : el("span", { class: signCls(-x) }, bp(x, 0)));
const bn = (x: number | null | undefined) => (x == null ? "—" : big(x * 1e9));

register({
  name: "BBT",
  title: ["Painel de T-bills", "Treasury bills panel"],
  usage: "BBT",
  examples: ["BBT", "BBT US"],
  help: [
    "Letras do Tesouro dos EUA: curva por prazo com variações de 1 semana, 1 mês e 1 ano, bills em circulação por CUSIP (com rendimento e preço interpolados da curva), leilões recentes e anunciados. Fontes: Tesouro dos EUA (curva de bills), MSPD e TreasuryDirect. BBT US abre o ativo.",
    "US Treasury bills: the curve by tenor with 1-week, 1-month and 1-year changes, bills outstanding by CUSIP (with yield and price interpolated from the curve), recent and announced auctions. Sources: US Treasury bill rates, MSPD and TreasuryDirect. BBT US opens the security.",
  ],
  async render(v) {
    v.tool.replaceChildren(el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("SOVM") }, "SOVM"),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("RFR") }, "RFR"));
    let d: any;
    try { d = await get(v, "/api/bbt", "US Treasury · TreasuryDirect"); } catch (e) { return showError(v, e); }
    const tenors = (d.curve?.tenors ?? []) as any[];
    const tcols: Col<any>[] = [{ key: "weeks", label: t("Prazo (semanas)", "Tenor (weeks)") }, { key: "discount", label: t("Desconto", "Discount"), num: true, fmt: (x) => pc(x, 2) },
      { key: "coupon_eq", label: t("Equivalente a cupom", "Coupon equivalent"), num: true, fmt: (x) => pc(x, 2) },
      { key: "chg_1w_bp", label: "1S (bp)", num: true, fmt: moved }, { key: "chg_1m_bp", label: "1M (bp)", num: true, fmt: moved }, { key: "chg_1y_bp", label: "1A (bp)", num: true, fmt: moved }];
    const bcols: Col<any>[] = [{ key: "cusip", label: "CUSIP" }, { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) }, { key: "days", label: t("Dias", "Days"), num: true },
      { key: "outstanding_bn", label: t("Em circulação (US$)", "Outstanding (USD)"), num: true, fmt: bn },
      { key: "yield_interp", label: t("Rendimento (interp.)", "Yield (interp.)"), num: true, fmt: (x) => calc(pc(x, 3)) },
      { key: "price_interp", label: t("Preço (interp.)", "Price (interp.)"), num: true, fmt: (x) => calc(n(x, 4)) }];
    const acols: Col<any>[] = [{ key: "auction_date", label: t("Leilão", "Auction"), fmt: (x) => date(x) }, { key: "term", label: t("Prazo", "Term") }, { key: "type", label: t("Tipo", "Type") },
      { key: "cusip", label: "CUSIP", fmt: (x) => x ?? "—" }, { key: "high", label: t("Taxa máx.", "High rate"), num: true, fmt: (x) => pc(x, 3) },
      { key: "investment_rate", label: t("Taxa de investimento", "Investment rate"), num: true, fmt: (x) => pc(x, 3) },
      { key: "btc", label: "Bid/cover", num: true, fmt: (x) => n(x, 2) }, { key: "offering", label: t("Oferta (US$)", "Offering (USD)"), num: true, fmt: (x) => (x == null ? "—" : big(x)) }];
    const ucols = acols.filter((c) => ["auction_date", "term", "type", "cusip", "offering"].includes(c.key));
    const box = root(v);
    const cards: HTMLElement[] = [];
    if (d.curve) cards.push(card(t(`Curva de bills · ${date(d.curve.date)}`, `Bill curve · ${date(d.curve.date)}`), table(tenors, tcols, { kit: false, sortable: false })));
    cards.push(card(t(`Bills em circulação${d.total_bn == null ? "" : ` · ${bn(d.total_bn)} (calculado)`}`, `Bills outstanding${d.total_bn == null ? "" : ` · ${bn(d.total_bn)} (computed)`}`),
      table(d.bills, bcols), note(t("Rendimento e preço de cada CUSIP são interpolados da curva do Tesouro (não são cotações).", "Each CUSIP's yield and price are interpolated from the Treasury curve (not quotes)."))));
    cards.push(card(t("Leilões dos últimos 60 dias", "Auctions of the last 60 days"), table(d.results, acols)));
    if (d.upcoming.length) cards.push(card(t("Próximos leilões", "Upcoming auctions"), table(d.upcoming, ucols, { kit: false })));
    box.replaceChildren(...cards, sourceList(d.sources));
    v.setExport(() => tableExport("t_bills", d.bills, bcols));
    statusOf(v, "US Treasury", d.sources, d.fixture, 360);
  },
});

register({
  name: "DDISH",
  title: ["Histórico da distribuição da dívida", "Debt distribution history"],
  needsSecurity: true,
  usage: "<TICKER> DDISH",
  examples: ["PETR4 DDISH", "AAPL US DDISH"],
  help: [
    "Como a distribuição da dívida de uma companhia mudou no tempo. Brasil: balanços trimestrais da CVM (curto e longo prazo, debêntures, arrendamento, caixa e dívida líquida calculada). EUA: a escada de vencimentos do 10-K (XBRL) ano a ano, que precisa do agente SEC configurado. Para os vencimentos por ano de uma companhia brasileira, DDIS.",
    "How a company's debt distribution changed over time. Brazil: CVM quarterly balance sheets (short and long term, debentures, leases, cash and computed net debt). US: the maturity ladder of each 10-K (XBRL), which needs the SEC user agent set. For a Brazilian company's per-year maturities, DDIS.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    v.tool.replaceChildren(el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`${sec} DDIS`) }, "DDIS"));
    let d: any;
    try { d = await get(v, `/api/ddis-hist/${encodeURIComponent(sec)}`, "CVM · SEC"); } catch (e) { return showError(v, e); }
    v.subtitle(d.name ?? d.ticker);
    const rows = d.rows as any[];
    const br = d.market === "BR";
    const money = (key: string, label: string): Col<any> => ({ key, label, num: true, fmt: (x) => (x == null ? "—" : big(x * 1e6)) });
    const share: Col<any> = { key: "st_share", label: br ? t("% curto prazo", "% short term") : t("% no 1º ano", "% in year 1"), num: true, fmt: (x) => calc(pc(x, 1)) };
    const cols: Col<any>[] = br
      ? [{ key: "label", label: t("Trimestre", "Quarter") }, money("st", t("Curto prazo", "Short term")), money("lt", t("Longo prazo", "Long term")), money("total", t("Total", "Total")), share,
        money("debentures", t("Debêntures", "Debentures")), money("leases", t("Arrendamento", "Leases")), money("cash", t("Caixa", "Cash")), money("net_debt", t("Dívida líquida", "Net debt"))]
      : [{ key: "label", label: t("Exercício", "Year") }, money("y1", t("Ano 1", "Year 1")), money("y2", t("Ano 2", "Year 2")), money("y3", t("Ano 3", "Year 3")),
        money("y4", t("Ano 4", "Year 4")), money("y5", t("Ano 5", "Year 5")), money("after", t("Depois", "Thereafter")), money("total", "Total"), share];
    const series = br ? [["st", t("Curto prazo", "Short term"), "var(--series-6)"], ["lt", t("Longo prazo", "Long term"), "var(--series-2)"]] as const
      : [["y1", t("Vence no 1º ano", "Due in year 1"), "var(--series-6)"], ["total", "Total", "var(--series-2)"]] as const;
    const chart = lineChart(v, 220, series.map(([k, name, color]) => ({ name, color, dates: rows.map((r) => r.end), values: rows.map((r) => r[k]) })), (x) => big(x * 1e6));
    const box = root(v);
    box.replaceChildren(card(t(`Dívida no tempo (${d.currency})`, `Debt over time (${d.currency})`), chart.wrap,
      note(br ? t("Empréstimos e financiamentos (circulante e não circulante) do balanço. Dívida líquida = total − caixa (calculada).", "Loans and financing (current and non-current) of the balance sheet. Net debt = total less cash (computed).")
        : t("Cada linha é a escada de um 10-K, na data do balanço.", "Each row is one 10-K's ladder, at its balance sheet date.")),
      sourceList({ d: { source: d.source, url: d.url, ingested_at: d.ingested_at, stale: d.stale } })),
      card(t("Por período", "By period"), table([...rows].reverse(), cols)));
    requestAnimationFrame(() => chart.draw());
    v.setExport(() => tableExport(`${sec}_debt_history`, rows, cols));
    statusOf(v, "DDISH", { d: { source: d.source, ingested_at: d.ingested_at, stale: d.stale } }, d.fixture, 1440);
  },
});
