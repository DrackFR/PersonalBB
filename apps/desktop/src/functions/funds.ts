// FUNDS and FUND: listed FI-Infra, FIAGRO, FIDC and FIP funds on brapi Pro (catalogue, screen, detail).
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { FnDef, View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { barChart, fmtKind, lineChart } from "./fii";
import { kpiTile, ownCard, ownCards, ownHead } from "./ownkit";
import "./ownership.css";
import { fundStart, looksLikeFund } from "./fundpick";

const TYPES: [string, string, string][] = [["fiinfra", "FI-Infra", "FI-Infra"], ["fiagro", "FIAGRO", "FIAGRO"], ["fidc", "FIDC", "FIDC"], ["fip", "FIP", "FIP"],
  ["etf", "ETF", "ETF"], ["fif", "FIF (servidor)", "FIF (server)"], ["other", "Outros", "Other"]];
const cnpjOf = (xs: (string | undefined)[]) => xs.map((x) => (x ?? "").replace(/\D/g, "")).find((x, i) => x.length === 14 && !/[A-Za-z]/.test(xs[i] ?? ""));
const REF_MONTH = /^\d{4}-\d{2}$/;
const typeName = (k?: string | null) => TYPES.find(([x]) => x === k)?.[1] ?? k ?? "—";

const sect = (pt: string, en: string, extra = "") => el("div", { class: "sect" }, t(pt, en) + (extra ? ` · ${extra}` : ""));
const money = (x: any) => (x == null ? null : big(x));
const pctc = (d = 2) => (x: any) => (x == null ? null : pct(x, d));
const count = (x: any) => (x == null ? null : num(x, 0));

// ------------------------------------------------------------------ field labels
// The CVM-derived sections (perfil mensal, carteiras FIDC/FIAGRO, CDA) arrive as brapi's camelCase
// keys; show terminal labels instead. Percent leaves are already fractions (the worker converts
// brapi's points), so "pct" fields format with pct(). Unknown keys fall back to readable words.
type Kind = "money" | "count" | "pct" | "num" | "text";
const FIELD: Record<string, [pt: string, en: string, kind?: Kind]> = {
  // perfil mensal: cotistas, risco, concentração, crédito privado
  individualRetail: ["Pessoa física (varejo)", "Retail individuals", "count"],
  legalEntities: ["Pessoa jurídica", "Legal entities", "count"],
  nonResidents: ["Não residentes", "Non-residents", "count"],
  fundsOrClubs: ["Fundos e clubes", "Funds and clubs", "count"],
  other: ["Outros", "Other", "count"],
  riskModel: ["Modelo de risco", "Risk model", "text"],
  portfolioVar: ["VaR da carteira", "Portfolio VaR", "num"],
  dailyQuotaVariationPercent: ["Variação diária da cota", "Daily unit-value change", "pct"],
  stressedDailyQuotaVariationPercent: ["Variação diária da cota (estresse)", "Daily unit-value change (stress)", "pct"],
  privateCreditExposurePercent: ["Exposição a crédito privado", "Private-credit exposure", "pct"],
  exposurePercent: ["Exposição a crédito privado", "Private-credit exposure", "pct"],
  topCotistaPercent: ["Maior cotista", "Largest unitholder", "pct"],
  // carteira FIAGRO: resumo, cotistas, passivo
  netEquity: ["Patrimônio líquido", "Net assets", "money"],
  totalAssets: ["Ativo total", "Total assets", "money"],
  totalInvested: ["Total investido", "Total invested", "money"],
  liquidityNeeds: ["Necessidades de liquidez", "Liquidity needs", "money"],
  totalLiabilities: ["Passivo total", "Total liabilities", "money"],
  adminFeeExpensePercent: ["Desp. taxa de administração (% PL)", "Admin fee expense (% NA)", "pct"],
  managementFeeExpensePercent: ["Desp. taxa de gestão (% PL)", "Management fee expense (% NA)", "pct"],
  distributionFeeExpensePercent: ["Desp. taxa de distribuição (% PL)", "Distribution fee expense (% NA)", "pct"],
  total: ["Total", "Total", "count"],
  individuals: ["Pessoas físicas", "Individuals", "count"],
  financialCompanies: ["Instituições financeiras", "Financial institutions", "count"],
  nonFinancialCompanies: ["Empresas não financeiras", "Non-financial companies", "count"],
  otherPayables: ["Outros valores a pagar", "Other payables", "money"],
  adminFeesPayable: ["Taxa de administração a pagar", "Admin fees payable", "money"],
  incomeToDistribute: ["Rendimentos a distribuir", "Income to distribute", "money"],
  managementFeesPayable: ["Taxa de gestão a pagar", "Management fees payable", "money"],
  performanceFeesPayable: ["Taxa de performance a pagar", "Performance fees payable", "money"],
  distributionFeesPayable: ["Taxa de distribuição a pagar", "Distribution fees payable", "money"],
  assetAcquisitionObligations: ["Obrigações por aquisição de ativos", "Asset acquisition obligations", "money"],
  // carteira FIDC: setores, cotistas por classe, classes de cotas
  brand: ["Marcas e patentes", "Brands and patents", "money"],
  finance: ["Financeiro", "Financial", "money"],
  commerce: ["Comercial", "Commercial", "money"],
  industry: ["Industrial", "Industrial", "money"],
  judicial: ["Judicial", "Judicial", "money"],
  services: ["Serviços", "Services", "money"],
  factoring: ["Factoring", "Factoring", "money"],
  realEstate: ["Imobiliário", "Real estate", "money"],
  agribusiness: ["Agronegócio", "Agribusiness", "money"],
  creditRights: ["Outros direitos creditórios", "Other receivables", "money"],
  publicSector: ["Setor público", "Public sector", "money"],
  seniorPf: ["Sênior · pessoa física", "Senior · individuals", "count"],
  subordinatedPf: ["Subordinada · pessoa física", "Subordinated · individuals", "count"],
  seniorNonResident: ["Sênior · não residente", "Senior · non-resident", "count"],
  subordinatedNonResident: ["Subordinada · não residente", "Subordinated · non-resident", "count"],
  seniorFinancialInstitution: ["Sênior · instituição financeira", "Senior · financial institution", "count"],
  subordinatedFinancialInstitution: ["Subordinada · instituição financeira", "Subordinated · financial institution", "count"],
  classOrSeries: ["Classe / série", "Class / series", "text"],
  investors: ["Cotistas", "Unitholders", "count"],
  quotaCount: ["Qtde. de cotas", "Units outstanding", "count"],
  quotaValue: ["Valor da cota", "Unit value", "num"],
  monthlyReturn: ["Rentabilidade no mês", "Monthly return", "pct"],
  // CDA (FI/FIF)
  marketValue: ["Valor de mercado", "Market value", "money"],
  costValue: ["Custo", "Cost", "money"],
};

// FIAGRO allocation classes and FIP investor types (keys of /fiagro/portfolio and /fip/reports).
const ALLOC: Record<string, [pt: string, en: string, short: string]> = {
  cpr: ["CPR", "CPR", "CPR"], cra: ["CRA", "CRA", "CRA"], cri: ["CRI", "CRI", "CRI"], cdca: ["CDCA", "CDCA", "CDCA"],
  lca: ["LCA", "LCA", "LCA"], lci: ["LCI", "LCI", "LCI"], fif: ["Cotas de FIF", "FIF units", "FIF"],
  fii: ["Cotas de FII", "FII units", "FII"], fip: ["Cotas de FIP", "FIP units", "FIP"], fidc: ["Cotas de FIDC", "FIDC units", "FIDC"],
  fiim: ["Cotas de FIIM", "FIIM units", "FIIM"], fiagro: ["Cotas de FIAGRO", "FIAGRO units", "FIAGRO"],
  fundShares: ["Cotas de fundos (outros)", "Other fund units", "Fundos"], receivables: ["Valores a receber", "Receivables", "Receb."],
  ruralRealEstate: ["Imóveis rurais", "Rural real estate", "Imóv.rur"], fixedIncomeFunds: ["Fundos de renda fixa", "Fixed-income funds", "FRF"],
  fixedIncomeSecurities: ["Títulos de renda fixa", "Fixed-income securities", "RF"],
};
const FIP_TYPE: Record<string, [string, string]> = {
  individuals: ["Pessoas físicas", "Individuals"], investmentFunds: ["Fundos de investimento", "Investment funds"],
  realEstateFunds: ["Fundos imobiliários", "Real-estate funds"], openPensionFunds: ["Previdência aberta (EAPC)", "Open pension funds"],
  closedPensionFunds: ["Previdência fechada (EFPC)", "Closed pension funds"], publicPensionFunds: ["Regimes próprios (RPPS)", "Public pension funds"],
  commercialBanks: ["Bancos comerciais", "Commercial banks"], nonResidents: ["Não residentes", "Non-residents"],
  otherInvestors: ["Outros", "Other"], insuranceCompanies: ["Seguradoras", "Insurers"], fundDistributors: ["Distribuidores de fundos", "Fund distributors"],
  capitalizationAndLeasingCompanies: ["Capitalização e arrendamento", "Capitalisation and leasing"],
  financialCompanies: ["Instituições financeiras", "Financial institutions"], nonFinancialCompanies: ["Empresas não financeiras", "Non-financial companies"],
  brokersAndDistributors: ["Corretoras e distribuidoras", "Brokers and dealers"],
};
const SECTION: Record<string, [string, string]> = {
  investorBreakdown: ["Cotistas por tipo", "Unitholders by type"], risk: ["Risco", "Risk"], liquidity: ["Liquidez", "Liquidity"],
  concentration: ["Concentração", "Concentration"], privateCredit: ["Crédito privado", "Private credit"],
  sectors: ["Direitos creditórios por setor", "Receivables by sector"],
  maturityBuckets: ["Direitos creditórios a vencer, por prazo", "Receivables by time to maturity"],
  delinquencyBuckets: ["Inadimplência, por dias de atraso", "Delinquency by days overdue"],
  riskBuckets: ["Carteira por nível de risco do devedor (Res. CMN 2.682)", "Portfolio by debtor risk level (CMN Res. 2,682)"],
  quotaClasses: ["Classes de cotas", "Unit classes"], investors: ["Cotistas por classe", "Unitholders by class"], cedentes: ["Cedentes", "Originators"],
  publicBonds: ["Títulos públicos", "Government bonds"], fundHoldings: ["Cotas de fundos", "Fund units"], creditAssets: ["Crédito privado", "Private credit"],
  listedSecurities: ["Ativos listados", "Listed securities"], receivables: ["Valores a receber", "Receivables"], payables: ["Valores a pagar", "Payables"],
};
// Sections that are a distribution of one total: share of the sum is computed, zero rows are folded.
const DISTRIBUTION = new Set(["sectors", "maturityBuckets", "delinquencyBuckets", "riskBuckets", "investors"]);
const RATINGS = ["AA", "A", "B", "C", "D", "E", "F", "G", "H"];

/** "fundsOrClubsPercent" -> "Funds or clubs %" for keys the map doesn't know. */
function humanize(key: string): string {
  const pctKey = key.endsWith("Percent");
  const words = (pctKey ? key.slice(0, -7) : key).replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase();
  return (words.charAt(0).toUpperCase() + words.slice(1)) + (pctKey ? " %" : "");
}

function fieldLabel(key: string): string {
  const days = /^(upTo|over)(\d+)Days$/.exec(key);
  if (days) {
    const n = num(Number(days[2]), 0);
    return days[1] === "upTo" ? t(`Até ${n} dias`, `Up to ${n} days`) : t(`Acima de ${n} dias`, `Over ${n} days`);
  }
  const rating = /^debtor([A-H]{1,2})$/.exec(key);
  if (rating) return t(`Devedor ${rating[1]}`, `Debtor ${rating[1]}`);
  const f = FIELD[key];
  return f ? t(f[0], f[1]) : humanize(key);
}

function fieldKind(key: string, v: unknown): Kind {
  if (FIELD[key]?.[2]) return FIELD[key][2]!;
  if (key.endsWith("Percent")) return "pct";
  if (/^(upTo|over)\d+Days$|^debtor/.test(key)) return "money";
  return typeof v === "number" ? "num" : "text";
}

function fmtField(key: string, v: unknown): string | null {
  if (v === null || v === undefined || v === "") return null;
  if (typeof v !== "number") return String(v).replace(/[\s|]+$/, "");   // CVM text sometimes ends in " |"
  switch (fieldKind(key, v)) {
    case "pct": return pct(v, 2);
    case "count": return num(v, 0);
    case "money": return big(v);
    case "text": return String(v);
    default: return num(v, v !== 0 && Math.abs(v) < 0.01 ? 8 : Math.abs(v) < 10 ? 4 : 2);
  }
}

function bucketOrder(key: string): number {
  const days = /^(upTo|over)(\d+)Days$/.exec(key);
  if (days) return Number(days[2]) + (days[1] === "over" ? 0.5 : 0);
  const rating = /^debtor([A-H]{1,2})$/.exec(key);
  return rating ? RATINGS.indexOf(rating[1]) : 0;
}

const leaf = (path: string) => path.split(".").pop() ?? path;
const pathLabel = (path: string) => path.split(".").map(fieldLabel).join(" · ");
const FIELD_NOTE: Record<string, [string, string]> = {
  portfolioVar: ["Unidade não documentada pela brapi; na CVM (perfil mensal) o VaR é informado em % do PL.",
    "Unit not documented by brapi; CVM's monthly profile reports VaR as % of net assets."],
};

/** A CVM-derived section ([{path, value}]) as a labelled table: lists of objects pivot to one row per
 * item; "x" and "xPercent" share a row (count · %); distributions get a computed share column. */
function fieldTable(section: string, rows: { path: string; value: unknown }[]): HTMLElement {
  if (rows.length && rows.every((r) => /^\[\d+\]\./.test(r.path))) {
    const items: Record<string, unknown>[] = [];
    const keys: string[] = [];
    for (const r of rows) {
      const m = /^\[(\d+)\]\.(.+)$/.exec(r.path)!;
      (items[Number(m[1])] ??= {})[m[2]] = r.value;
      if (!keys.includes(m[2])) keys.push(m[2]);
    }
    const isText = (k: string) => fieldKind(k, items.find((it) => it?.[k] != null)?.[k]) === "text";
    keys.sort((a, b) => Number(isText(b)) - Number(isText(a)));   // names/classes first
    return table(items.filter(Boolean), keys.map((k): Col<any> => ({ key: k, label: fieldLabel(k), num: !isText(k),
      fmt: (x) => fmtField(k, x) })));
  }
  const byPath = new Map(rows.map((r) => [r.path, r.value]));
  type Row = { path: string; label: string; value: unknown; share?: number | null; computed?: boolean };
  let out: Row[] = rows
    .filter((r) => !(r.path.endsWith("Percent") && byPath.has(r.path.slice(0, -7))))
    .map((r) => ({ path: r.path, label: pathLabel(r.path), value: r.value,
                   share: byPath.has(`${r.path}Percent`) ? (byPath.get(`${r.path}Percent`) as number | null) : undefined }));
  let folded = 0;
  if (section === "investorBreakdown") out.sort((a, b) => ((b.value as number) ?? -1) - ((a.value as number) ?? -1));
  if (DISTRIBUTION.has(section)) {
    const totalRow = out.find((r) => r.path === "total");
    const parts = out.filter((r) => r.path !== "total" && typeof r.value === "number");
    const sum = typeof totalRow?.value === "number" ? totalRow.value : parts.reduce((s, r) => s + (r.value as number), 0);
    for (const r of parts) if (r.share === undefined && sum) Object.assign(r, { share: (r.value as number) / sum, computed: true });
    const nonZero = parts.filter((r) => r.value !== 0);
    folded = parts.length - nonZero.length;
    out = [...(totalRow ? [totalRow] : []), ...nonZero.sort((a, b) => bucketOrder(leaf(a.path)) - bucketOrder(leaf(b.path)))];
  }
  const zeroNote = () => el("div", { class: "note" },
    t(`${folded} categoria(s) com valor zero ocultada(s).`, `${folded} zero-valued categor${folded > 1 ? "ies" : "y"} hidden.`));
  if (folded && !out.some((r) => r.path !== "total")) return zeroNote();
  const hasShare = out.some((r) => r.share !== undefined);
  const cols: Col<Row>[] = [
    { key: "label", label: t("Campo", "Field"), title: (r) => FIELD_NOTE[leaf(r.path)] ? t(...FIELD_NOTE[leaf(r.path)]) : r.path },
    { key: "value", label: t("Valor", "Value"), num: true, fmt: (x, r) => fmtField(leaf(r.path), x) },
  ];
  if (hasShare) cols.push({ key: "share", label: "%", num: true, fmt: (x) => (x == null ? null : pct(x, 2)),
    cls: (_, r) => (r.computed ? "fund-calc" : ""),
    headTitle: t("Informado pela fonte; em itálico, calculado aqui sobre o total da seção", "From the source; italics = computed here over the section total") });
  const tbl = table(out, cols);
  if (!folded) return tbl;
  return el("div", {}, tbl, zeroNote());
}

// ------------------------------------------------------------------ FUND
const fundDef: FnDef = {
  name: "FUND",
  title: ["Fundo listado (FI-Infra, FIAGRO, FIDC, FIP)", "Listed fund (FI-Infra, FIAGRO, FIDC, FIP)"],
  needsSecurity: true,
  examples: ["FUND ISNT11", "FUND KNCA11", "FUND OPIM11", "FUND AZIN11", "DEMH11 FUNDO", "FUNDS"],
  usage: "FUND <TICKER|CNPJ> [AAAA-MM]   ex.: FUND ISNT11 · FUND KNCA11 · FUND 08935128000159",
  help: [
    "Ficha de fundo listado não-FII na brapi Pro (requer BRAPI_TOKEN): cadastro (tipo, classificações CVM/ANBIMA/B3, administrador, gestor, taxas), indicadores (cotação, VP/cota, P/VP, PL, cotistas, retorno e DY do mês), histórico do VP/cota, proventos e o que os endpoints do tipo devolvem — FIAGRO: relatórios mensais e carteira por classe (CRA, CRI, FIDC…); FIDC: relatórios e carteira (setores, vencimentos, inadimplência); FIP: relatórios (capital comprometido/integralizado, composição de investidores); FI-Infra e demais FI/FIF: carteira CDA e perfil mensal. Calculado aqui (itálico): DY 12m (proventos dos 12 meses completos ÷ cotação), P/VP, meses pagos, variação e queda do VP/cota. Percentuais que a brapi informa em pontos (1,04 = 1,04%) são convertidos. Ausente fica em branco, nunca zero. Como FUND também é qualificador, use a forma FUND <ticker> (ou <ticker> FUNDO). FUND <CNPJ> abre fundos sem ticker (FIF, FIDC…); AAAA-MM escolhe o mês da carteira e do perfil (brapi v2 com referenceDate). O botão Composição abre o FCOMP (look-through).",
    "Sheet for a listed non-FII fund on brapi Pro (needs BRAPI_TOKEN): registry (type, CVM/ANBIMA/B3 classifications, administrator, manager, fees), indicators (price, NAV/unit, P/NAV, net assets, unitholders, monthly return and yield), NAV/unit history, distributions and whatever the type-specific endpoints return — FIAGRO: monthly reports and portfolio by class (CRA, CRI, FIDC…); FIDC: reports and portfolio (sectors, maturities, delinquency); FIP: reports (committed/paid-in capital, investor mix); FI-Infra and other FI/FIF: CDA portfolio and monthly profile. Computed in-house (italics): 12m yield (12 complete months of distributions ÷ price), P/NAV, months paid, NAV/unit change and drawdown. Percentages brapi gives in points (1.04 = 1.04%) are converted. Missing is blank, never zero. FUND is also a qualifier, so type FUND <ticker> (or <ticker> FUNDO). FUND <CNPJ> opens funds without a ticker (FIF, FIDC…); YYYY-MM picks the month of the portfolio and profile (brapi v2 with referenceDate). The Holdings button opens FCOMP (look-through).",
  ],
  async render(v) {
    const cnpj = cnpjOf([v.ctx.security, ...v.ctx.tails]);
    const ref = v.ctx.tails.find((x) => REF_MONTH.test(x));
    const ident = cnpj ?? v.ctx.security;
    if (!cnpj && !looksLikeFund(v.ctx.security)) return fundStart(v, { fn: "FUNDO", what: ["um fundo listado (FI-Infra, FIAGRO, FIDC, FIP)", "a listed fund (FI-Infra, FIAGRO, FIDC, FIP)"], list: "FUNDS", listLabel: ["Lista de fundos", "Fund list"], examples: ["ISNT11", "KNCA11", "AZIN11"] });
    const load = async (refresh = false) => {
      loading(v, "brapi Pro");
      try {
        const d = await api(`/api/fund/${ident}?${qs({ refresh: refresh ? 1 : undefined, referenceDate: ref })}`, { signal: v.signal });
        renderFund(v, d);
      } catch (e) {
        showError(v, e);
      }
    };
    v.tool.replaceChildren(
      el("button", { class: "btn", onclick: () => v.run("FUNDS") }, t("Lista de fundos", "Fund list")),
      el("button", { class: "btn", onclick: () => v.run(`FCOMP ${ident}`), title: t("Composição com look-through (brapi)", "Holdings with look-through (brapi)") }, t("Composição", "Holdings")),
      el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache e consultar a brapi", "Bypass cache and query brapi") }, t("Atualizar", "Refresh")));
    await load();
  },
};
register(fundDef);
// "<ticker> FUND" parses FUND as a qualifier, so the security-first form uses FUNDO.
register({ ...fundDef, name: "FUNDO", usage: "<TICKER> FUNDO   ex.: KNCA11 FUNDO",
            examples: ["ISNT11 FUNDO", "KNCA11 FUNDO", "OPIM11 FUNDO", "AZIN11 FUNDO", "DEMH11 FUNDO", "FUNDS"] });

function renderFund(v: View, d: any) {
  const r = d.registry ?? {};
  v.subtitle(d.name ?? d.symbol);
  const metrics: any[] = d.metrics ?? [];
  const price = metrics.find((m) => m.key === "price");
  const tiles = el("div", { class: "kpis" }, metrics.map((m) =>
    kpiTile(t(m.pt, m.en), fmtKind(m.kind)(m.value), m.note ?? (m.basis === "computed" ? "calc." : "brapi"),
      { calc: m.basis === "computed", missing: m.value == null,
        title: [m.basis === "computed" ? t("Calculado internamente", "Computed in-house") : m.basis ? t("Fornecido pela brapi", "Provided by brapi") : t("Não disponível na fonte", "Not available from the source"), m.note].filter(Boolean).join(" · ") })));
  const nav: any[] = (d.nav ?? []).filter((x: any) => !x.class_or_series);
  const months: any[] = d.monthly ?? [];
  const fees = r.fees;
  const x = d.extras ?? {};

  fill(v.body,
    ownHead(d.symbol, d.name, [[t("Tipo", "Type"), typeName(d.type)], price?.value != null ? [t("Cotação", "Price"), `R$ ${num(price.value, 2)}`] : null,
      d.indicators?.as_of ? [t("Indicadores em", "Indicators as of"), date(d.indicators.as_of)] : null]),
    d.fixture ? el("div", { class: "note warn" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
    ...(d.errors ?? []).map((e: string) => el("div", { class: "note warn" }, e)),
    tiles,
    ownCards(
      ownCard(t("Cadastro", "Registry"), [["Ticker", d.symbol], ["CNPJ", r.cnpj_fmt ?? r.cnpj], ["ISIN", r.isin], [t("Tipo", "Type"), typeName(d.type)], [t("Situação", "Status"), r.status],
        [t("Classe CVM", "CVM class"), [r.cvm_class_type, r.cvm_class].filter(Boolean).join(" · ") || null], ["ANBIMA", r.anbima_class], ["B3", r.b3_class]]),
      ownCard(t("Administração e taxas", "Management and fees"), [[t("Administrador", "Administrator"), r.administrator], [t("Gestor", "Manager"), r.manager],
        [t("Taxa total a.a.", "Total fee p.a."), fees?.total != null ? pct(fees.total, 2) : null], [t("Taxa de administração", "Admin fee"), fees?.admin != null ? pct(fees.admin, 2) : null],
        [t("Taxa de gestão", "Management fee"), fees?.management != null ? pct(fees.management, 2) : null], [t("Performance", "Performance fee"), fees?.performance]])),
    nav.length > 1 ? sect("VP/cota (R$)", "NAV/unit (R$)", `${date(nav[0].date)} – ${date(nav[nav.length - 1].date)}`) : null,
    nav.length > 1 ? el("div", { class: "fund-chart" }, lineChart(nav.map((p) => ({ label: date(p.date), value: p.nav_per_share })), (y) => num(y, 2))) : null,
    months.some((m) => m.rendimento) ? sect("Proventos mensais (R$/cota, por data-com)", "Monthly distributions (R$/unit, by last-cum date)") : null,
    months.some((m) => m.rendimento) ? el("div", { class: "fund-chart" }, barChart(months.map((m) => ({
      label: `${m.month.slice(5, 7)}/${m.month.slice(2, 4)}`, value: m.rendimento,
      title: m.rendimento == null ? `${m.month}: ${t("sem histórico", "no history")}` : `${m.month}: R$ ${num(m.rendimento, 4)}` })), (y) => num(y, 2))) : null,
    ...extras(x));

  const divCols: Col<any>[] = [
    { key: "ex_date", label: t("Data-com", "Last cum date"), fmt: date },
    { key: "pay_date", label: t("Pagamento", "Payment"), fmt: date },
    { key: "label", label: t("Tipo", "Type") },
    { key: "rate", label: t("R$/cota", "R$/unit"), num: true },
  ];
  v.setExport(() => tableExport(`${d.symbol}_proventos`, d.dividends ?? [], divCols));
  const srcs = Object.values(d.sources ?? {}).map((s: any) => s.source);
  v.status({ source: [...new Set([d.source, ...srcs])].filter(Boolean).join(" + "), ingested: d.ingested_at, event: d.indicators?.as_of,
             base: t("itálico = calculado; % em pontos convertidos", "italic = computed; percent points converted"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
}

/** Type-specific sections, rendered from whatever the endpoint returned (null = unavailable). */
function extras(x: any): (HTMLElement | null)[] {
  const out: (HTMLElement | null)[] = [];
  if ("fiagro_reports" in x) {
    out.push(sect("Relatórios mensais FIAGRO (CVM)", "FIAGRO monthly reports (CVM)"));
    out.push(x.fiagro_reports?.length ? table(x.fiagro_reports, [
      { key: "reference_date", label: t("Mês", "Month"), fmt: (y) => (y ? `${y.slice(5, 7)}/${y.slice(0, 4)}` : null) },
      { key: "equity", label: "PL", num: true, fmt: money },
      { key: "nav_per_share", label: t("VP/cota", "NAV/unit"), num: true, fmt: (y) => (y == null ? null : num(y, 2)) },
      { key: "monthly_return", label: t("Retorno", "Return"), num: true, fmt: pctc() },
      { key: "monthly_yield", label: "DY", num: true, fmt: pctc() },
      { key: "income_to_distribute", label: t("A distribuir", "To distribute"), num: true, fmt: money },
      { key: "admin_fee_expense", label: t("Desp. tx. adm. (% PL)", "Admin fee exp. (% NA)"), num: true, fmt: pctc(3) },
      { key: "investors", label: t("Cotistas", "Unitholders"), num: true, fmt: count },
    ], { sortable: true }) : el("div", { class: "note" }, t("Indisponível na fonte.", "Not available from the source.")));
  }
  if ("fiagro_portfolio" in x) {
    const p = x.fiagro_portfolio;
    out.push(sect("Carteira FIAGRO por classe", "FIAGRO portfolio by class", p ? date(p.reference_date) : ""));
    if (p) {
      const alloc = p.allocations.filter((a: any) => a.value);
      const kvRows = (xs: any[]) => xs.map((s: any) => ({ path: s.key, value: s.value }));
      out.push(alloc.length ? el("div", { class: "fund-chart" }, barChart(alloc.map((a: any) => {
        const name = ALLOC[a.asset_class];
        return { label: name?.[2] ?? a.asset_class.toUpperCase().slice(0, 6), value: a.value,
                 title: `${name ? t(name[0], name[1]) : humanize(a.asset_class)}: R$ ${big(a.value)}` };
      }), (y) => big(y))) : null);
      out.push(el("div", { class: "cols" },
        el("div", {}, sect("Resumo", "Summary"), fieldTable("summary", kvRows(p.summary))),
        el("div", {}, sect("Cotistas por tipo", "Unitholders by type"), fieldTable("investors", kvRows(p.investors)),
          sect("Passivo", "Liabilities"), fieldTable("liabilities", kvRows(p.liabilities)))));
    } else out.push(el("div", { class: "note" }, t("Indisponível na fonte.", "Not available from the source.")));
  }
  if ("fidc_reports" in x) {
    out.push(sect("Relatórios mensais FIDC (CVM)", "FIDC monthly reports (CVM)"));
    out.push(x.fidc_reports?.length ? table(x.fidc_reports, [
      { key: "reference_date", label: t("Mês", "Month"), fmt: date }, { key: "class", label: t("Classe", "Class") },
      { key: "condominium", label: t("Condomínio", "Structure") }, { key: "assets", label: t("Ativo", "Assets"), num: true, fmt: money },
      { key: "portfolio_value", label: t("Carteira", "Portfolio"), num: true, fmt: money }, { key: "equity", label: "PL", num: true, fmt: money },
      { key: "average_equity", label: t("PL médio", "Avg. NA"), num: true, fmt: money }, { key: "liabilities", label: t("Passivo", "Liabilities"), num: true, fmt: money },
    ], { sortable: true }) : el("div", { class: "note" }, t("Indisponível na fonte.", "Not available from the source.")));
  }
  for (const key of ["fidc_portfolio", "profile"]) {
    if (!(key in x)) continue;
    const p = x[key];
    out.push(sect(key === "profile" ? "Perfil mensal (CVM)" : "Carteira FIDC", key === "profile" ? "Monthly profile (CVM)" : "FIDC portfolio", p ? date(p.reference_date) : ""));
    if (!p || !Object.keys(p.sections).length) out.push(el("div", { class: "note" }, t("Indisponível na fonte.", "Not available from the source.")));
    else for (const [name, rows] of Object.entries(p.sections)) {
      out.push(el("div", { class: "sect" }, SECTION[name] ? t(...SECTION[name]) : humanize(name)), fieldTable(name, rows as any[]));
    }
  }
  if ("fip_reports" in x) {
    const rows: any[] = x.fip_reports ?? [];
    out.push(sect("Relatórios FIP (CVM)", "FIP reports (CVM)"));
    out.push(rows.length ? table(rows, [
      { key: "reference_date", label: t("Referência", "Reference"), fmt: date }, { key: "report_type", label: t("Tipo", "Type") },
      { key: "equity", label: "PL", num: true, fmt: money }, { key: "committed", label: t("Comprometido", "Committed"), num: true, fmt: money },
      { key: "subscribed", label: t("Subscrito", "Subscribed"), num: true, fmt: money }, { key: "paid_in", label: t("Integralizado", "Paid-in"), num: true, fmt: money },
      { key: "quota_value", label: t("Valor da cota", "Unit value"), num: true, fmt: (y) => (y == null ? null : num(y, 2)) },
      { key: "investors", label: t("Investidores", "Investors"), num: true, fmt: count },
    ], { sortable: true }) : el("div", { class: "note" }, t("Indisponível na fonte.", "Not available from the source.")));
    if (rows[0]?.by_type?.length) {
      out.push(sect("Composição de investidores (último relatório)", "Investor mix (latest report)"));
      out.push(table(rows[0].by_type, [{ key: "type", label: t("Tipo", "Type"), fmt: (k) => (FIP_TYPE[k] ? t(...FIP_TYPE[k]) : humanize(k)) },
        { key: "investors", label: t("Investidores", "Investors"), num: true, fmt: count },
        { key: "share", label: t("% cotas subscritas", "% subscribed units"), num: true, fmt: pctc(1) }]));
    }
  }
  if ("cda_portfolio" in x) {
    const p = x.cda_portfolio;
    out.push(sect("Carteira (CDA/CVM)", "Portfolio (CVM CDA)", p ? `${date(p.reference_date)} · ${t("a CVM publica com meses de atraso", "CVM publishes it months late")}` : ""));
    if (!p) out.push(el("div", { class: "note" }, t("Indisponível na fonte.", "Not available from the source.")));
    else {
      const posCols: Col<any>[] = [
        { key: "asset_type", label: t("Tipo", "Type") }, { key: "asset_name", label: t("Ativo", "Asset"), title: (r) => r.issuer ?? undefined },
        { key: "issuer", label: t("Emissor", "Issuer") }, { key: "maturity", label: t("Vencimento", "Maturity"), fmt: date },
        { key: "quantity", label: t("Qtde", "Qty"), num: true, fmt: money },
        { key: "market_value", label: t("Valor de mercado", "Market value"), num: true, fmt: money },
        { key: "cost_value", label: t("Custo", "Cost"), num: true, fmt: money },
      ];
      if (p.summary.length) out.push(fieldTable("summary", p.summary));
      for (const [g, rows] of Object.entries(p.groups) as [string, any[]][]) {
        if (!rows.length) continue;
        out.push(el("div", { class: "sect" }, `${SECTION[g] ? t(...SECTION[g]) : humanize(g)} · ${rows.length}`), table(rows, posCols, { sortable: true }));
      }
      if (p.confidential.length) out.push(el("div", { class: "sect" }, t("Posições confidenciais (só total)", "Confidential positions (total only)")), fieldTable("confidential", p.confidential));
    }
  }
  return out;
}

// ------------------------------------------------------------------ FUNDS
register({
  name: "FUNDS",
  title: ["Lista / screening de fundos listados", "Listed fund list / screen"],
  tails: TYPES.map(([k]) => k.toUpperCase()),
  usage: "FUNDS [FIINFRA|FIAGRO|FIDC|FIP|ETF|FIF|OTHER] [expressão]   ex.: FUNDS FIAGRO pvp < 0.9 · FUNDS ETF",
  help: [
    "Catálogo da brapi Pro (requer BRAPI_TOKEN) por tipo — FI-Infra, FIAGRO, FIDC ou FIP — com cotação, VP/cota, P/VP, patrimônio, cotistas, taxa total, administrador e gestor (valores da brapi). Por padrão mostra só fundos com ticker; marque 'todos' para incluir os sem negociação em bolsa (a maioria dos FIDCs). Use a gramática do SCREEN com preco, vp_cota, pvp, pl, cotistas e taxa (ex.: pvp < 0.95 and cotistas > 10000 and taxa < 1%). Cobertura e política de dados ausentes explícitas. Clique numa linha para abrir FUND. ETF, FIF e Outros, e a busca, consultam o /api/v2/funds/list da brapi no servidor (sem o catálogo inteiro em cache); para filtros por rentabilidade, DY ou captação use FSCR.",
    "brapi Pro catalogue (needs BRAPI_TOKEN) by type — FI-Infra, FIAGRO, FIDC or FIP — with price, NAV/unit, P/NAV, net assets, unitholders, total fee, administrator and manager (brapi values). Listed funds only by default; tick 'all' to include unlisted ones (most FIDCs). Use the SCREEN grammar with preco, vp_cota, pvp, pl, cotistas and taxa (e.g. pvp < 0.95 and cotistas > 10000 and taxa < 1%). Coverage and missing-data policy are explicit. Click a row to open FUND. ETF, FIF and Other, and the search, query brapi's /api/v2/funds/list server-side (no whole cached catalogue); for filters on returns, yield or net flows use FSCR.",
  ],
  render(v) {
    const tailType = v.ctx.tails.find((x) => TYPES.some(([k]) => k.toUpperCase() === x))?.toLowerCase();
    const exprTail = v.ctx.tails.filter((x) => !TYPES.some(([k]) => k.toUpperCase() === x)).join(" ").toLowerCase();
    const typ = el("select", { title: t("Tipo", "Type") }, TYPES.map(([k, pt, en]) => el("option", { value: k, selected: k === (tailType ?? "fiinfra") }, t(pt, en)))) as HTMLSelectElement;
    const expr = el("input", { class: "wide", value: exprTail, placeholder: "pvp < 0.95 and cotistas > 10000", "aria-label": t("Expressão", "Expression") }) as HTMLInputElement;
    const policy = el("select", { title: t("Dados ausentes", "Missing data") },
      el("option", { value: "exclude" }, t("ausente: excluir", "missing: exclude")),
      el("option", { value: "fail" }, t("ausente: reprovar", "missing: fail"))) as HTMLSelectElement;
    const sort = el("input", { value: "-pl", style: { width: "70px" }, title: t("Ordenação", "Sort") }) as HTMLInputElement;
    const all = el("input", { type: "checkbox", class: "switch", title: t("Incluir fundos sem ticker", "Include unlisted funds") }) as HTMLInputElement;
    const search = el("input", { class: "field", placeholder: t("busca (nome, ticker, CNPJ)", "search (name, ticker, CNPJ)"), style: { width: "150px" },
      title: t("Busca no servidor da brapi (/api/v2/funds/list)", "Server-side search at brapi (/api/v2/funds/list)") }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => e.key === "Enter" && run());
    const go = el("button", { class: "btn primary", onclick: () => run() }, t("Executar", "Run"));
    v.tool.replaceChildren(typ, search, expr, policy, sort, el("label", {}, all, t("todos", "all")), go);
    expr.addEventListener("keydown", (e) => e.key === "Enter" && run());
    typ.addEventListener("change", () => run());
    all.addEventListener("change", () => run());

    async function run() {
      loading(v, t("brapi Pro (catálogo pode exigir várias páginas na 1ª vez)", "brapi Pro (catalogue may take several pages the first time)"));
      try {
        const d = await api(`/api/funds-list?${qs({ type: typ.value, expr: expr.value.trim(), policy: policy.value, sort: sort.value, all: all.checked ? 1 : undefined,
          search: search.value.trim() || undefined })}`, { signal: v.signal });
        if (!d.funds.length) return emptyState(v, "Nenhum fundo atende aos filtros", "No fund matches the filters");
        const cols: Col<any>[] = [
          { key: "symbol", label: "Ticker", title: (r) => r.cnpj ?? undefined },
          { key: "name", label: t("Fundo", "Fund") },
          { key: "cvm_class", label: t("Classe CVM", "CVM class") },
          { key: "price", label: t("Cotação", "Price"), num: true, fmt: fmtKind("price") },
          { key: "nav_per_share", label: t("VP/cota", "NAV/unit"), num: true, fmt: fmtKind("price") },
          { key: "p_vp", label: "P/VP", num: true, fmt: fmtKind("multiple") },
          { key: "equity", label: "PL", num: true, fmt: fmtKind("money") },
          { key: "investors", label: t("Cotistas", "Unitholders"), num: true, fmt: count },
          { key: "fee_total", label: t("Taxa", "Fee"), num: true, fmt: pctc(2) },
          { key: "manager", label: t("Gestor", "Manager") },
          { key: "status", label: t("Situação", "Status") },
        ];
        fill(v.body,
          el("div", { class: "chips", style: { padding: "6px 8px" } },
            el("span", { class: "covchip" }, `${d.matches} / ${d.universe} ${typeName(d.type)}` + (d.listed_only ? ` · ${t("com ticker", "listed")} (${t("catálogo", "catalogue")} ${d.catalogue})` : "")),
            ...d.coverage.map((c: any) => el("span", { class: "covchip", title: t("Cobertura do critério", "Criterion coverage") }, `${c.criterion}: ${c.available}/${c.total}`)),
            d.excluded_missing ? el("span", { class: "covchip" }, `${d.excluded_missing} ${t("excluídos por dado ausente", "excluded for missing data")}`) : null,
            el("span", { class: "covchip" }, `${t("métricas", "metrics")}: ${d.metrics.join(" ")}`),
            d.truncated ? el("span", { class: "covchip down" }, t("catálogo truncado", "catalogue truncated")) : null),
          d.fixture ? el("div", { class: "note warn" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
          table(d.funds, cols, { sortable: true, onRow: (r) => (r.symbol || r.cnpj) && v.run(`FUND ${r.symbol ?? r.cnpj}`) }));
        v.setExport(() => tableExport(`fundos_${d.type}`, d.funds, cols));
        v.status({ source: d.source, ingested: d.ingested_at, base: `${t("política", "policy")}: ${d.policy}`,
                   ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
      } catch (e) {
        showError(v, e);
      }
    }
    run();
  },
});
