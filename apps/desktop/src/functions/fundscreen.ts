// FSCR: brapi's fund screener (/api/v2/funds/screener) with its whole filter surface — listed funds (FII, FIAGRO,
// FI-Infra, ETF, FIDC, FIP, FIF) by price, yield, P/NAV, liquidity, net assets, holders, fee; or funds without a ticker
// (SEMTICKER = assetType unlisted, by CNPJ) by return, net assets, holders and net flow from the CVM daily report.
// Every metric takes a min / max (fractions as shown: 10% = 0.1 typed as 10). FSCR CARTEIRA keeps the funds of the
// LEDGER. Worker: funds2.py.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, carteiraChip, count, fmtCnpj, inPortfolio, money, note, pc, srcTag, status } from "./fundkit";

const TYPES: [tail: string, id: string, label: string][] = [["", "", "Todos listados"], ["FII", "fii", "FII"], ["FIAGRO", "fiagro", "FIAGRO"],
  ["FIINFRA", "fiinfra", "FI-Infra"], ["ETF", "etf", "ETF"], ["FIDC", "fidc", "FIDC"], ["FIP", "fip", "FIP"], ["FIF", "fif", "FIF"], ["SEMTICKER", "unlisted", "Sem ticker (CNPJ)"]];
type Unit = "money" | "pct" | "pts" | "mult" | "count" | "price";
// key, label pt, label en, unit (pct = fraction shown in %; pts = percent points at brapi, shown in % — the worker converts)
const LISTED: [string, string, string, Unit][] = [
  ["lastPrice", "Preço", "Price", "price"], ["changePercent", "Var. dia", "Day change", "pts"], ["volume", "Volume", "Volume", "count"],
  ["averageDailyTradedValue", "Liquidez diária", "Daily liquidity", "money"], ["marketCap", "Valor de mercado", "Market cap", "money"],
  ["dividendYield", "DY 12m", "12m yield", "pct"], ["lastDividend", "Último rend.", "Last dividend", "price"], ["lastDividendYield", "Yield últ. rend.", "Last div. yield", "pct"],
  ["incomeMonths12m", "Meses c/ rend.", "Months paid", "count"], ["navPerShare", "VP/cota", "NAV/unit", "price"], ["priceToNav", "P/VP", "P/NAV", "mult"],
  ["equity", "PL", "Net assets", "money"], ["totalInvestors", "Cotistas", "Holders", "count"], ["priceChange12m", "Var. 12m", "12m change", "pct"],
  ["totalFeePercent", "Taxa total", "Total fee", "pts"]];
const UNLISTED: [string, string, string, Unit][] = [
  ["navPerShare", "Cota", "Quota", "price"], ["returnDay", "Rent. dia", "Day return", "pct"], ["return1m", "Rent. 1m", "1m return", "pct"],
  ["returnYtd", "Rent. ano", "YTD return", "pct"], ["return12m", "Rent. 12m", "12m return", "pct"], ["return36m", "Rent. 36m", "36m return", "pct"],
  ["equity", "PL", "Net assets", "money"], ["totalInvestors", "Cotistas", "Holders", "count"], ["netFlow1m", "Captação 1m", "1m net flow", "money"]];
// the worker's output key (snake_case, "…Percent" without the suffix)
const outKey = (k: string) => k.replace(/Percent$/, "").replace(/([a-z0-9])([A-Z])/g, "$1_$2").toLowerCase();
const fmtU = (u: Unit) => (x: any) => (x == null ? "—" : u === "money" ? money(x) : u === "pct" || u === "pts" ? pc(x, 2) : u === "mult" ? `${num(x, 2)}x`
  : u === "price" ? `R$ ${num(x, 2)}` : count(x));

register({
  name: "FSCR",
  aliases: ["FUNDSCR", "FSCREEN"],
  title: ["Screener de fundos (brapi)", "Fund screener (brapi)"],
  tails: [...TYPES.map((x) => x[0]).filter(Boolean), "CARTEIRA"],
  usage: "FSCR [FII|FIAGRO|FIINFRA|ETF|FIDC|FIP|FIF|SEMTICKER] [CARTEIRA]",
  examples: ["FSCR FII", "FSCR ETF", "FSCR SEMTICKER", "FSCR CARTEIRA"],
  help: [
    "Screener de fundos da brapi (/api/v2/funds/screener): fundos listados na B3 (FII, FIAGRO, FI-Infra, ETF, FIDC, FIP, FIF) por preço, variação, liquidez, valor de mercado, DY 12m, último rendimento, meses com rendimento, VP/cota, P/VP, patrimônio, cotistas, variação em 12 meses e taxa total; ou fundos sem ticker (SEMTICKER), pelo CNPJ, por cota, rentabilidade no dia / 1 mês / ano / 12 / 36 meses, patrimônio, cotistas e captação de 1 mês (informe diário da CVM, 1 a 3 dias úteis de atraso). Cada métrica aceita mínimo e máximo (percentuais digitados em %: 10 = 10%). FII: tijolo, papel, híbrido, FoF e segmento; ETF: renda fixa, ações, cripto, imobiliário; sem ticker: classe CVM, classificação ANBIMA e gestora. Ordene por qualquer métrica. Clique num fundo para a ficha (FUND / FII). CARTEIRA mantém só os fundos da sua carteira.",
    "brapi's fund screener (/api/v2/funds/screener): B3-listed funds (FII, FIAGRO, FI-Infra, ETF, FIDC, FIP, FIF) by price, change, liquidity, market cap, 12m yield, last dividend, months paid, NAV/unit, P/NAV, net assets, holders, 12-month change and total fee; or funds without a ticker (SEMTICKER), by CNPJ, by quota, return over the day / 1 month / year / 12 / 36 months, net assets, holders and 1-month net flow (CVM daily report, 1 to 3 business days late). Every metric takes a minimum and a maximum (percentages typed in %: 10 = 10%). FII: brick, paper, hybrid, FoF and segment; ETF: fixed income, equity, crypto, real estate; without ticker: CVM class, ANBIMA classification and manager. Sort by any metric. Click a fund for its sheet (FUND / FII). CARTEIRA keeps only the funds of your portfolio.",
  ],
  render(v) {
    const tails = v.ctx.tails;
    const typ = TYPES.find(([tl]) => tl && tails.includes(tl)) ?? TYPES[0];
    const unlisted = typ[1] === "unlisted";
    const port = inPortfolio(v);
    const metrics = unlisted ? UNLISTED : LISTED;
    const sel = (opts: [string, string][], title: string) => el("select", { title }, opts.map(([k, l]) => el("option", { value: k }, l))) as HTMLSelectElement;
    const typeSel = sel(TYPES.map(([tl, , l]) => [tl, l]), t("Tipo", "Type"));
    typeSel.value = typ[0];
    typeSel.addEventListener("change", () => v.retail([...tails.filter((x) => !TYPES.some(([tl]) => tl === x)), ...(typeSel.value ? [typeSel.value] : [])]));
    const search = el("input", { class: "field", placeholder: unlisted ? t("nome ou CNPJ", "name or CNPJ") : t("nome ou ticker", "name or ticker"), style: { width: "140px" } }) as HTMLInputElement;
    const extra: HTMLSelectElement[] = [];
    const extraIn: HTMLInputElement[] = [];
    if (typ[1] === "fii") {
      extra.push(Object.assign(sel([["", t("tijolo/papel…", "brick/paper…")], ["tijolo", t("tijolo", "brick")], ["papel", t("papel", "paper")], ["hibrido", t("híbrido", "hybrid")], ["fof", "FoF"]], "segmentType"), { name: "segmentType" }));
      extraIn.push(Object.assign(el("input", { class: "field", placeholder: t("segmento CVM", "CVM segment"), style: { width: "110px" } }) as HTMLInputElement, { name: "segment" }));
    }
    if (typ[1] === "etf") extra.push(Object.assign(sel([["", t("categoria", "category")], ["fixed-income", t("renda fixa", "fixed income")], ["equity", t("ações", "equity")], ["crypto", t("cripto", "crypto")], ["real-estate", t("imobiliário", "real estate")]], "etfCategory"), { name: "etfCategory" }));
    if (unlisted) {
      extra.push(Object.assign(sel([["", t("classe CVM", "CVM class")], ["renda-fixa", t("renda fixa", "fixed income")], ["multimercado", t("multimercado", "multi-asset")], ["acoes", t("ações", "equity")], ["cambial", t("cambial", "FX")], ["fmp-fgts", "FMP-FGTS"]], "classification"), { name: "classification" }));
      extraIn.push(Object.assign(el("input", { class: "field", placeholder: "ANBIMA", style: { width: "110px" } }) as HTMLInputElement, { name: "anbimaClassification" }));
      extraIn.push(Object.assign(el("input", { class: "field", placeholder: t("gestora", "manager"), style: { width: "110px" } }) as HTMLInputElement, { name: "manager" }));
    }
    const sortSel = sel([["", t("ordem padrão", "default order")], ...metrics.map(([k, pt, en]) => [k, t(pt, en)] as [string, string]), [unlisted ? "cnpj" : "symbol", unlisted ? "CNPJ" : "Ticker"], ["name", t("Nome", "Name")]], t("Ordenar por", "Sort by"));
    const orderSel = sel([["desc", t("maior primeiro", "largest first")], ["asc", t("menor primeiro", "smallest first")]], t("Ordem", "Order"));
    const filters = el("div", { class: "fk-filters" });
    const addFilter = () => {
      const m = sel(metrics.map(([k, pt, en]) => [k, t(pt, en)]), t("Métrica", "Metric"));
      const lo = el("input", { class: "field", placeholder: "min" }) as HTMLInputElement;
      const hi = el("input", { class: "field", placeholder: "max" }) as HTMLInputElement;
      const row = el("div", { class: "fk-frow" }, m, lo, hi, el("button", { class: "btn sm", onclick: () => row.remove(), title: t("Remover", "Remove") }, "×"));
      filters.append(row);
    };
    const go = el("button", { class: "btn primary", onclick: () => run(1) }, t("Filtrar", "Screen"));
    v.tool.replaceChildren(carteiraChip(v), typeSel, search, ...extra, ...extraIn, sortSel, orderSel,
      el("button", { class: "btn", onclick: addFilter }, t("+ filtro", "+ filter")), go);
    search.addEventListener("keydown", (e) => e.key === "Enter" && run(1));

    function params(page: number): Record<string, any> {
      const p: Record<string, any> = { assetType: typ[1] || undefined, search: search.value.trim() || undefined, page, limit: port ? 200 : 50,
        sortBy: sortSel.value || undefined, sortOrder: orderSel.value, scope: port ? "portfolio" : undefined };
      for (const s of extra) if (s.value) p[s.name] = s.value;
      for (const s of extraIn) if (s.value.trim()) p[s.name] = s.value.trim();
      for (const row of Array.from(filters.children)) {
        const [m, lo, hi] = Array.from(row.querySelectorAll("select, input")) as (HTMLSelectElement | HTMLInputElement)[];
        const unit = metrics.find(([k]) => k === m.value)?.[3];
        const conv = (x: string) => { const n = parseFloat(x.replace(",", ".")); return Number.isNaN(n) ? undefined : unit === "pct" || unit === "pts" ? n / 100 : n; };
        if (lo.value.trim()) p[`${m.value}Min`] = conv(lo.value);
        if (hi.value.trim()) p[`${m.value}Max`] = conv(hi.value);
      }
      return p;
    }

    async function run(page: number) {
      loading(v, "brapi — /api/v2/funds/screener");
      try {
        const d = await api(`/api/fundsv2/screener?${qs(params(page))}`, { signal: v.signal, timeoutMs: 120_000 });
        draw(v, d, unlisted, metrics, filters, run, page);
      } catch (e) {
        showError(v, e);
      }
    }
    run(1);
  },
});

function draw(v: View, d: any, unlisted: boolean, metrics: [string, string, string, Unit][], filters: HTMLElement, run: (p: number) => void, page: number) {
  const x = d.data ?? {};
  const rows: any[] = (x.results ?? []).map((r: any) => ({ ...r, ...(r.metrics ?? {}), ...(r.quote ?? {}), fund_type: r.fund?.type ?? r.asset_type ?? r.sub_type,
    manager: r.fund?.manager_name ?? r.manager_name, cnpj: r.cnpj ?? r.fund?.cnpj }));
  const cols: Col<any>[] = [
    unlisted ? { key: "cnpj", label: "CNPJ", fmt: (y) => fmtCnpj(y) } : { key: "symbol", label: "Ticker" },
    { key: "name", label: t("Fundo", "Fund"), title: (r) => [r.long_name ?? r.legal_name, r.manager && `${t("Gestora", "Manager")}: ${r.manager}`, r.anbima_classification].filter(Boolean).join("\n") },
    { key: "fund_type", label: t("Tipo", "Type"), fmt: (y, r) => [y, r.fund?.segment_type, r.fund?.etf_category, r.classification].filter(Boolean).join(" · ") || "—" },
    ...metrics.map(([k, pt, en, u]) => ({ key: outKey(k), label: t(pt, en), num: true, fmt: fmtU(u) } as Col<any>)),
    ...(unlisted ? [{ key: "nav_date", label: t("Informe", "Report"), fmt: (y: any) => date(y) } as Col<any>] : []),
  ];
  const pag = x.pagination ?? {};
  fill(v.body, el("div", { class: "fd-root" },
    el("div", { class: "fk-head" }, el("span", {}, t("Fonte", "Source"), srcTag(d)),
      el("span", {}, `${count(pag.total_items ?? rows.length)} ${t("fundos", "funds")}`), filters.children.length ? null : el("span", { class: "fd-note" }, t("use “+ filtro” para mínimo / máximo de qualquer métrica (percentuais em %)", "use “+ filter” for a min / max of any metric (percentages in %)"))),
    filters,
    card(t("Resultado · clique para a ficha do fundo", "Results · click for the fund sheet"),
      table(rows, cols, { sortable: true, numbered: true, start: ((pag.page ?? page) - 1) * (pag.limit ?? 50) + 1,
        onRow: (r) => (r.symbol ? v.run(r.fund_type === "fii" ? `${r.symbol} FII` : `FUND ${r.symbol}`) : r.cnpj ? v.run(`FUND ${r.cnpj}`) : undefined),
        sec: (r) => r.symbol ?? null }),
      pag.total_pages > 1 && !d.portfolio ? el("div", { class: "fk-crumb" },
        el("button", { disabled: page <= 1 ? true : undefined, onclick: () => run(page - 1) }, t("‹ anterior", "‹ previous")),
        el("span", {}, `${t("página", "page")} ${page} / ${pag.total_pages}`),
        el("button", { disabled: pag.has_next_page ? undefined : true, onclick: () => run(page + 1) }, t("próxima ›", "next ›"))) : null),
    note(unlisted ? "Fundos sem ticker: informe diário da CVM (1 a 3 dias úteis de atraso); rentabilidade = variação da cota, bruta de IR e líquida de taxas."
      : "Fundos listados: DY 12m = rendimentos dos últimos 12 meses pela data-com ÷ último preço; P/VP pelo VP do último informe; liquidez = média do valor negociado nos últimos 30 dias.",
    unlisted ? "Funds without a ticker: CVM daily report (1 to 3 business days late); return = quota change, gross of income tax and net of fees."
      : "Listed funds: 12m yield = distributions of the last 12 months by last-cum date ÷ last price; P/NAV from the last report's NAV; liquidity = average traded value over the last 30 days.")));
  v.setExport(() => tableExport(`fscr_${unlisted ? "semticker" : "listados"}`, rows, cols));
  status(v, d, t("screener de fundos", "fund screener"), null, 60 * 12);
}
