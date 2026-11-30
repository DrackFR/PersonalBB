// CROWD: the money of all funds per company (brapi /api/v2/funds/crowding, CVM monthly portfolios): ranking by money,
// by the month's net buying or by number of funds, the sectors, concentration of the money over time
// (/crowding/history: top-5 / top-10 share, effective number of companies) and one company month by month
// (/crowding/timeline). CROWD CARTEIRA keeps the companies of the LEDGER. Worker: funds2.py.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, sectorName, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { barChart, lineChart } from "./fii";
import { card, carteiraChip, chip, count, inPortfolio, kpi, mix, money, note, pc, signedMoney, srcTag, status } from "./fundkit";

const REGIONS: [tail: string, id: string, pt: string, en: string][] = [["", "all", "Todas", "All"], ["BRASIL", "brazil", "Brasil", "Brazil"], ["EXTERIOR", "foreign", "Exterior", "Foreign"]];
const SORTS: [tail: string, id: string, pt: string, en: string][] = [["", "value", "Dinheiro", "Money"], ["FLUXO", "flow", "Saldo do mês", "Month's net buying"],
  ["VENDAS", "flow", "Maiores vendas", "Largest sales"], ["FUNDOS", "funds", "Nº de fundos", "Number of funds"]];
const MONTH = /^\d{4}-\d{2}$/;

register({
  name: "CROWD",
  aliases: ["CROWDING", "FMONEY"],
  title: ["Dinheiro dos fundos por empresa", "Fund money by company"],
  tails: [...REGIONS.map((r) => r[0]), ...SORTS.map((s) => s[0]), "CARTEIRA"].filter(Boolean),
  usage: "CROWD [BRASIL|EXTERIOR] [FLUXO|VENDAS|FUNDOS] [AAAA-MM] [CARTEIRA]",
  examples: ["CROWD", "CROWD FLUXO", "CROWD VENDAS", "CROWD CARTEIRA"],
  help: [
    "Quanto dinheiro todos os fundos registrados na CVM têm em cada empresa num mês e o saldo do mês (comprado − vendido, pela variação de quantidade ajustada por desdobramentos e bonificações vezes o preço do mês), pela carteira mensal dos fundos consolidada pela brapi (/api/v2/funds/crowding). Cada empresa junta as classes de ações, units, BDRs e ADRs; um fundo de fundos não conta o dinheiro duas vezes; quem ainda não entregou o mês entra com o mês anterior. Ordene por dinheiro, saldo (FLUXO), maiores vendas (VENDAS) ou número de fundos (FUNDOS); BRASIL/EXTERIOR filtra a região. Mostra os setores (comprado e vendido), a concentração do dinheiro mês a mês (top-5, top-10, número efetivo de empresas) e, ao clicar numa empresa, o dinheiro, o saldo e os compradores/vendedores mês a mês. CARTEIRA mantém só as empresas da sua carteira.",
    "How much money all CVM-registered funds hold in each company in a month and the month's net buying (bought − sold, by the change in quantity adjusted for splits and bonus shares times the month's price), from the funds' monthly portfolios consolidated by brapi (/api/v2/funds/crowding). Each company joins its share classes, units, BDRs and ADRs; a fund of funds does not count the money twice; funds that have not filed the month enter with the month before. Sort by money, net buying (FLUXO), largest sales (VENDAS) or number of funds (FUNDOS); BRASIL/EXTERIOR filters the region. Shows the sectors (bought and sold), the concentration of the money month by month (top-5, top-10, effective number of companies) and, on a click on a company, its money, net buying and buyers/sellers month by month. CARTEIRA keeps only the companies of your portfolio.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const region = REGIONS.find(([tl]) => tl && tails.includes(tl)) ?? REGIONS[0];
    const sort = SORTS.find(([tl]) => tl && tails.includes(tl)) ?? SORTS[0];
    const month = tails.find((x) => MONTH.test(x));
    const port = inPortfolio(v);
    const keep = (drop: string[], add: string[]) => v.retail([...tails.filter((x) => !drop.includes(x)), ...add]);
    v.tool.replaceChildren(carteiraChip(v), el("span", { class: "fd-gap" }),
      ...REGIONS.map(([tl, , pt, en]) => chip(t(pt, en), tl === region[0], () => keep(REGIONS.map((r) => r[0]), tl ? [tl] : []))),
      el("span", { class: "fd-gap" }),
      ...SORTS.map(([tl, , pt, en]) => chip(t(pt, en), tl === sort[0], () => keep(SORTS.map((s) => s[0]), tl ? [tl] : []))));
    loading(v, "brapi — /api/v2/funds/crowding");
    const q = { region: region[1], sortBy: sort[1], sortOrder: sort[0] === "VENDAS" ? "asc" : "desc", referenceDate: month, limit: 100,
      scope: port ? "portfolio" : undefined };
    try {
      const [d, hist] = await Promise.all([
        api(`/api/fundsv2/crowding?${qs(q)}`, { signal: v.signal, timeoutMs: 120_000 }),
        api(`/api/fundsv2/crowding/history?${qs({ region: region[1] })}`, { signal: v.signal, timeoutMs: 120_000 }).catch(() => null)]);
      draw(v, d, hist, { port, month, keep, region: region[1] });
    } catch (e) {
      showError(v, e);
    }
  },
});

function draw(v: View, d: any, hist: any, c: { port: boolean; month?: string; keep: (drop: string[], add: string[]) => void; region: string }) {
  const x = d.data ?? {};
  const s = x.summary ?? {};
  const rows: any[] = x.companies ?? [];
  v.subtitle(`${t("carteiras de", "portfolios as of")} ${date(x.reference_date)}${c.port ? ` · ${t("carteira", "portfolio")}` : ""}`);
  const timeline = el("div", {});
  const cols: Col<any>[] = [
    { key: "name", label: t("Empresa", "Company"), title: (r) => `${r.name}\n${(r.b3_symbols ?? []).join(", ")}${r.cnpj ? `\n${r.cnpj}` : ""}` },
    { key: "symbol", label: "Ticker", fmt: (y, r) => (r.b3_symbols?.length ? r.b3_symbols.join("/") : y ?? "—") },
    { key: "sector", label: t("Setor", "Sector"), fmt: (y) => (y ? sectorName(y) : "—") },
    { key: "value", label: t("Dinheiro dos fundos", "Fund money"), num: true, fmt: (y) => money(y) },
    { key: "weight", label: t("Parcela", "Share"), num: true, fmt: (y) => pc(y, 2) },
    { key: "flow_value", label: t("Saldo do mês", "Net buying"), num: true, fmt: (y) => signedMoney(y), cls: (y) => signClass(y) },
    { key: "funds_count", label: t("Fundos (diretos)", "Funds (direct)"), num: true, fmt: (y) => count(y), headTitle: t("Fundos com posição direta; o tooltip traz todos, inclusive por outros fundos", "Funds with a direct position") , title: (r) => `${t("todos, inclusive indiretos", "all, indirect included")}: ${count(r.all_funds_count)}` },
    { key: "buyers_count", label: t("Compr.", "Buyers"), num: true, fmt: (y) => count(y) },
    { key: "sellers_count", label: t("Vend.", "Sellers"), num: true, fmt: (y) => count(y) },
    { key: "foreign_funds_value", label: t("Via exterior", "Via foreign funds"), num: true, fmt: (y) => (y ? money(y) : "—") },
  ];
  const months: any[] = hist?.data?.months ?? [];
  fill(v.body, el("div", { class: "fd-root" },
    el("div", { class: "fk-head" }, el("span", {}, t("Fonte", "Source"), srcTag(d)),
      el("span", {}, t("mês anterior: ", "previous month: "), el("b", {}, date(x.previous_reference_date)))),
    (x.available_dates ?? []).length ? el("div", { class: "fk-crumb" }, el("span", {}, t("Mês:", "Month:")),
      ...(x.available_dates as string[]).slice(0, 13).map((m) => chip(m.slice(0, 7), (c.month ?? x.reference_date?.slice(0, 7)) === m.slice(0, 7),
        () => c.keep((x.available_dates as string[]).map((y) => y.slice(0, 7)), m === x.available_dates[0] ? [] : [m.slice(0, 7)])))) : null,
    el("div", { class: "kpis sm fd-kpis" },
      kpi(t("Em ações", "In equities"), money(s.total_value), t(`${count(s.companies_count)} empresas · ${count(s.funds_count)} fundos`, `${count(s.companies_count)} companies · ${count(s.funds_count)} funds`)),
      kpi(t("Saldo do mês", "Month's net buying"), signedMoney(s.flow_value), t(`${count(s.bought_companies_count)} compradas · ${count(s.sold_companies_count)} vendidas`, `${count(s.bought_companies_count)} bought · ${count(s.sold_companies_count)} sold`), signClass(s.flow_value)),
      kpi(t("Top 5 / top 10", "Top 5 / top 10"), `${pc(s.top5_weight, 0)} / ${pc(s.top10_weight, 0)}`, t(`nº efetivo ${num(s.effective_companies, 1)}`, `effective N ${num(s.effective_companies, 1)}`)),
      s.late_funds_count ? kpi(t("Atrasados", "Late filers"), count(s.late_funds_count), money(s.late_filers_value)) : null,
      s.confidential_equity_value ? kpi(t("Confidencial", "Confidential"), money(s.confidential_equity_value), t("fora dos totais", "outside the totals")) : null),
    c.port && (d.not_ranked ?? []).length ? note(`Fora do ranking (sem fundos ou fora das 1000 maiores): ${d.not_ranked.join(", ")}.`, `Not ranked (no funds or outside the top 1000): ${d.not_ranked.join(", ")}.`) : null,
    card(t("Empresas · clique para o mês a mês", "Companies · click for month by month"),
      table(rows, cols, { sortable: true, numbered: true, onRow: (r) => showTimeline(v, timeline, r, c), sec: (r) => r.symbol ?? null })),
    timeline,
    el("div", { class: "fd-cols" },
      (x.sectors ?? []).length ? card(t("Setores: dinheiro dos fundos", "Sectors: fund money"), mix((x.sectors as any[]).slice(0, 14).map((r) => ({ label: sectorName(r.sector), value: r.weight,
        title: `${sectorName(r.sector)}: ${money(r.value)} · ${t("saldo", "net")} ${signedMoney(r.flow_value)} (${t("comprado", "bought")} ${money(r.bought_value)}, ${t("vendido", "sold")} ${money(r.sold_value)})` })))) : null,
      (x.sectors ?? []).length ? card(t("Setores: saldo do mês", "Sectors: month's net buying"), el("div", { class: "fd-chart" },
        barChart((x.sectors as any[]).slice(0, 14).map((r) => ({ label: sectorName(r.sector).slice(0, 10), value: r.flow_value, title: `${sectorName(r.sector)}: ${signedMoney(r.flow_value)}` })),
          (y) => money(y), { height: 140, color: "var(--up)", neg: "var(--down)" }))) : null),
    months.length > 1 ? el("div", { class: "fd-cols" },
      card(t("Concentração: parcela das 10 maiores empresas", "Concentration: share of the 10 largest companies"),
        el("div", { class: "fd-chart" }, lineChart(months.map((m) => ({ label: date(m.reference_date), value: m.top10_weight })), (y) => pc(y, 0)))),
      card(t("Número efetivo de empresas (1 / HHI)", "Effective number of companies (1 / HHI)"),
        el("div", { class: "fd-chart" }, lineChart(months.map((m) => ({ label: date(m.reference_date), value: m.effective_companies })), (y) => num(y, 1)))),
      card(t("Saldo mensal em ações", "Monthly net buying in equities"), el("div", { class: "fd-chart" },
        barChart(months.slice(-24).map((m) => ({ label: m.reference_date.slice(2, 7), value: m.flow_value, title: `${m.reference_date.slice(0, 7)}: ${signedMoney(m.flow_value)}` })),
          (y) => money(y), { height: 140, color: "var(--up)", neg: "var(--down)" })))) : null,
    note("Carteiras mensais entregues à CVM (saem com meses de atraso). Saldo = variação de quantidade (ajustada por eventos) × preço do mês: a alta ou a queda do preço não conta. Um fundo sem carteira no mês anterior, ou com posições confidenciais, fica fora do saldo.",
      "Monthly portfolios filed with CVM (months late). Net buying = change in quantity (adjusted for events) × the month's price: price moves do not count. A fund with no portfolio the month before, or with confidential positions, is left out of the net buying.")));
  v.setExport(() => tableExport(`crowd_${x.reference_date}`, rows, cols));
  status(v, d, `${t("carteiras CVM", "CVM portfolios")} ${x.reference_date ?? ""}`, x.reference_date);
}

async function showTimeline(v: View, box: HTMLElement, r: any, c: { port: boolean; region: string }) {
  fill(box, card(t("Carregando o mês a mês…", "Loading month by month…")));
  try {
    const d = await api(`/api/fundsv2/crowding/timeline?${qs({ region: c.region, limit: 300 })}`, { signal: v.signal, timeoutMs: 120_000 });
    const tl = d.data ?? {};
    const syms = new Set([r.symbol, ...(r.b3_symbols ?? [])]);
    const co = (tl.companies ?? []).find((x: any) => syms.has(x.symbol) || (x.b3_symbols ?? []).some((s: string) => syms.has(s)));
    if (!co) return fill(box, card(t(`${r.name}: fora das 300 maiores do mês a mês`, `${r.name}: not among the 300 largest of the timeline`)));
    const ms: string[] = tl.months ?? [];
    fill(box, el("div", { class: "fd-cols" },
      card(t(`${co.name}: dinheiro dos fundos`, `${co.name}: fund money`), el("div", { class: "fd-chart" }, lineChart(ms.map((m, i) => ({ label: date(m), value: co.values?.[i] ?? null })), (y) => money(y)))),
      card(t(`${co.name}: saldo do mês`, `${co.name}: month's net buying`), el("div", { class: "fd-chart" },
        barChart(ms.slice(-24).map((m, i, a) => { const k = ms.length - a.length + i; return { label: m.slice(2, 7), value: co.flow_values?.[k] ?? null,
          title: `${m.slice(0, 7)}: ${signedMoney(co.flow_values?.[k])} · ${count(co.buyers_counts?.[k])} ${t("compradores", "buyers")} / ${count(co.sellers_counts?.[k])} ${t("vendedores", "sellers")}` }; }),
          (y) => money(y), { height: 140, color: "var(--up)", neg: "var(--down)" })))));
  } catch (e) {
    fill(box, card(t("Mês a mês indisponível", "Timeline unavailable"), el("div", { class: "fd-note fd-err" }, e instanceof Error ? e.message : String(e))));
  }
}
