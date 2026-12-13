// COUN (one country) and EMRV (emerging / developed comparison) (worker countrypanel.py, docs/countrypanel.md).
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { moveText, signed } from "./macrosurv-core";
import { seg, sect, sourceList, statusOf, tile } from "./macrosurv";

const PICKS = ["BR", "US", "CN", "IN", "MX", "DE", "JP", "GB", "ZA", "TR"];
const lang = () => t("pt", "en") as "pt" | "en";
const pc = (x: number | null | undefined, d = 1) => (x === null || x === undefined ? null : `${num(x, d)}%`);
const sg = (x: number | null | undefined) => (x === null || x === undefined ? null : `${signed(x, 1)}%`);

function picker(v: View, current?: string) {
  const input = el("input", { class: "field", placeholder: t("país (BR, CHN…)", "country (BR, CHN…)"), "aria-label": t("País", "Country"), value: current ?? "" }) as HTMLInputElement;
  input.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter" && input.value.trim()) v.retail([input.value.trim().toUpperCase()]); });
  v.tool.replaceChildren(input, seg(PICKS.map((c) => ({ label: c, on: c === current, run: () => v.retail([c]) }))),
    el("span", { class: "tb-spacer" }), el("button", { type: "button", class: "btn", onclick: () => v.run("EMRV") }, "EMRV"));
}

function governanceBlock(d: any): HTMLElement[] {
  if (!d.governance?.length) return [];
  const cols: Col<any>[] = [
    { key: "name", label: t("Indicador", "Indicator"), fmt: (_, r) => t(r.pt, r.en), raw: (r) => t(r.pt, r.en) },
    { key: "value", label: t("Nota (−2,5 a 2,5)", "Score (−2.5 to 2.5)"), num: true, fmt: (x) => num(x, 2), cls: (x) => signClass(x) },
    { key: "chg", label: t("Var. 1 ano", "1y change"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
    { key: "year", label: t("Ano", "Year"), num: true },
  ];
  return [sect(t("Governança (Banco Mundial, WGI)", "Governance (World Bank, WGI)")),
    el("div", { class: "ms-scroll" }, table(d.governance, cols, { sortable: false, kit: false }))];
}

async function country(v: View) {
  const word = v.ctx.tails[0];
  picker(v, word);
  if (!word) return emptyState(v, "Escolha um país.", "Pick a country.", PICKS.map((c) => `COUN ${c}`));
  loading(v, "IMF, BIS, World Bank");
  try {
    const d = await api(`/api/coun/${encodeURIComponent(word)}`, { signal: v.signal, timeoutMs: 150_000 });
    v.subtitle(t(d.name_pt, d.name_en));
    const years: number[] = d.macro.years;
    const rows = d.macro.rows.map((r: any) => ({ id: r.id, name: t(r.pt, r.en), unit: r.unit, ...Object.fromEntries(years.map((y, i) => [String(y), r.values[i]])) }));
    const macroCols: Col<any>[] = [
      { key: "name", label: t("FMI (WEO)", "IMF (WEO)") },
      { key: "unit", label: t("Unidade", "Unit") },
      ...years.map((y): Col<any> => ({ key: String(y), label: y >= d.macro.forecast_from ? `${y}p` : String(y), num: true,
        headTitle: y >= d.macro.forecast_from ? t("projeção", "forecast") : undefined, fmt: (x) => (x === null ? null : num(x, 1)) })),
    ];
    const t0 = d.target;
    const ratings = d.ratings ?? {};
    fill(v.body, el("div", { class: "ms" },
      el("div", { class: "kpis sm" },
        tile(t("Juro básico", "Policy rate"), pc(d.rate, 2), d.rate_date ? `${date(d.rate_date)}${d.last_move ? ` · ${moveText(d.last_move, lang())}` : ""}` : null),
        tile(t("Inflação a/a", "CPI y/y"), pc(d.cpi, 2), d.cpi_month ?? null),
        tile(t("Juro real", "Real rate"), pc(d.real_rate, 2), t0?.mid !== undefined && t0?.mid !== null ? t(`meta ${num(t0.mid, 1)}%`, `target ${num(t0.mid, 1)}%`) : null, { calc: true }),
        tile(`${d.ccy} / US$`, d.fx ? num(d.fx.per_usd, d.fx.per_usd > 100 ? 1 : 4) : null, d.fx ? `${date(d.fx.date)} · ${t("no ano", "YTD")} ${sg(d.fx.ytd_pct) ?? "—"}` : null, { title: t("Moeda por US$; variação positiva = moeda mais forte", "Currency per US$; a positive change = stronger currency") }),
        tile(d.index?.symbol ?? t("Índice de ações", "Equity index"), d.index ? num(d.index.last, 0) : null, d.index ? `${t("no ano", "YTD")} ${sg(d.index.ytd_pct) ?? "—"} · 1a ${sg(d.index.y1_pct) ?? "—"}` : null),
        tile("S&P · Fitch · Moody's", [ratings.SP, ratings.FITCH, ratings.MOODYS].map((r: any) => r?.rating ?? "—").join(" · "), t("Wikipedia (agências)", "Wikipedia (agencies)")),
        tile(t("Prêmio de risco (ERP)", "Equity risk premium"), pc(d.premium?.erp, 2), d.premium ? `CRP ${pc(d.premium.crp, 2) ?? "—"} · Damodaran` : null),
        tile(t("Reservas", "Reserves"), d.reserves_months?.value !== undefined && d.reserves_months?.value !== null ? `${num(d.reserves_months.value, 1)} ${t("meses", "months")}` : null, d.reserves_months?.year ? t(`de importações, ${d.reserves_months.year}`, `of imports, ${d.reserves_months.year}`) : null),
        tile(t("IED líquido", "Net FDI"), pc(d.fdi_pct_gdp?.value, 1), d.fdi_pct_gdp?.year ? t(`% do PIB, ${d.fdi_pct_gdp.year}`, `% of GDP, ${d.fdi_pct_gdp.year}`) : null)),
      sect(t("Macro, com projeções do FMI (p)", "Macro, with IMF forecasts (p)")),
      el("div", { class: "ms-scroll" }, table(rows, macroCols, { sortable: false, kit: false })),
      ...governanceBlock(d),
      el("div", { class: "ms-m ms-links" }, t("Relacionados: ", "Related: "),
        ...[`CRPR ${d.code}`, "SRSK", "WCDM", "OECD"].map((c) => el("button", { type: "button", class: "btn sm", onclick: () => v.run(c) }, c.split(" ")[0]))),
      sourceList(d.sources)));
    v.setExport(() => tableExport(`country_${d.code}`, rows, macroCols));
    statusOf(v, "IMF · BIS", d.sources, d.fixture, 36 * 60);
  } catch (e) {
    showError(v, e);
  }
}

async function compare(v: View) {
  const set = v.ctx.tails.includes("DM") ? "dm" : v.ctx.tails.includes("ALL") ? "all" : "em";
  v.tool.replaceChildren(seg([["em", t("Emergentes", "Emerging")], ["dm", t("Desenvolvidos", "Developed")], ["all", t("Todos", "All")]]
    .map(([k, label]) => ({ label, on: k === set, run: () => v.retail([k.toUpperCase()]) }))));
  loading(v, "IMF, BIS, Yahoo, World Bank");
  try {
    const d = await api(`/api/emrv?${qs({ set })}`, { signal: v.signal, timeoutMs: 180_000 });
    v.subtitle(t("Comparação de países", "Country comparison"));
    const n = (digits: number) => (x: number | null) => (x === null || x === undefined ? null : num(x, digits));
    const cols: Col<any>[] = [
      { key: "name", label: t("País", "Country"), fmt: (_, r) => t(r.name_pt, r.name_en), raw: (r) => t(r.name_pt, r.name_en) },
      { key: "growth", label: t(`PIB ${d.year}`, `GDP ${d.year}`), num: true, fmt: n(1), headTitle: t("FMI WEO, var. % real", "IMF WEO, real % change") },
      { key: "growth_next", label: t(`PIB ${d.year + 1}`, `GDP ${d.year + 1}`), num: true, fmt: n(1) },
      { key: "inflation", label: t("Inflação (FMI)", "Inflation (IMF)"), num: true, fmt: n(1) },
      { key: "cpi", label: t("IPC a/a", "CPI y/y"), num: true, fmt: n(1), title: (r) => r.cpi_month },
      { key: "rate", label: t("Juro", "Rate"), num: true, fmt: n(2) },
      { key: "real_rate", label: t("Juro real", "Real rate"), num: true, fmt: (x) => (x === null ? null : el("span", { class: "ms-calc" }, num(x, 2))) },
      { key: "current_account", label: t("C. corrente % PIB", "Current acct % GDP"), num: true, fmt: n(1), cls: (x) => signClass(x) },
      { key: "fiscal_balance", label: t("Fiscal % PIB", "Fiscal % GDP"), num: true, fmt: n(1), cls: (x) => signClass(x) },
      { key: "debt", label: t("Dívida % PIB", "Debt % GDP"), num: true, fmt: n(0) },
      { key: "reserves_months", label: t("Reservas (meses)", "Reserves (months)"), num: true, fmt: n(1), title: (r) => (r.reserves_year ? String(r.reserves_year) : undefined) },
      { key: "fx_ytd", label: t("Moeda no ano %", "FX YTD %"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x), headTitle: t("positivo = moeda mais forte contra o dólar", "positive = currency stronger against the dollar") },
      { key: "equity_ytd", label: t("Bolsa no ano %", "Equity YTD %"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x), title: (r) => r.equity_symbol },
      { key: "sp", label: "S&P", fmt: (x) => x ?? null },
      { key: "crp", label: "CRP %", num: true, fmt: n(2), headTitle: t("prêmio de risco-país (Damodaran)", "country risk premium (Damodaran)") },
    ];
    fill(v.body, el("div", { class: "ms" }, el("div", { class: "ms-scroll" }, table(d.rows, cols, { onRow: (r) => v.run(`COUN ${r.code}`) })), sourceList(d.sources)));
    v.setExport(() => tableExport(`countries_${d.set}`, d.rows, cols));
    statusOf(v, "IMF · BIS · Yahoo", d.sources, d.fixture, 36 * 60);
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "COUN",
  title: ["Painel de país", "Country panel"],
  examples: ["COUN BR", "COUN CN", "COUN US"],
  usage: "COUN <país>   ex.: COUN BR, COUN CHN",
  help: [
    "Um país numa tela: juro básico, inflação e juro real (calculado), câmbio e índice de ações no ano, ratings, prêmio de risco (Damodaran), reservas em meses de importação, investimento direto, a tabela macro do FMI (WEO) com projeções e os indicadores de governança do Banco Mundial (WGI). Fontes e datas em cada bloco; o que a fonte não cobre fica em branco.",
    "One country on one screen: policy rate, inflation and real rate (computed), currency and equity index year to date, ratings, risk premium (Damodaran), reserves in months of imports, direct investment, the IMF WEO macro table with forecasts and the World Bank governance indicators (WGI). Sources and dates on every block; what a source does not cover stays blank.",
  ],
  aliases: ["EIU"],
  render: (v) => country(v),
});

register({
  name: "EMRV",
  title: ["Emergentes e desenvolvidos lado a lado", "Emerging and developed markets side by side"],
  examples: ["EMRV", "EMRV DM", "EMRV ALL"],
  usage: "EMRV [EM|DM|ALL]",
  help: [
    "Tabela comparativa de países: crescimento e inflação (FMI), juro e juro real (BIS), conta corrente, resultado fiscal e dívida (% do PIB), reservas em meses de importação, moeda e bolsa no ano, rating S&P e prêmio de risco-país. Clique numa linha para abrir COUN.",
    "Country comparison: growth and inflation (IMF), policy and real rate (BIS), current account, fiscal balance and debt (% of GDP), reserves in months of imports, currency and equity year to date, S&P rating and country risk premium. Click a row to open COUN.",
  ],
  tails: ["EM", "DM", "ALL"],
  render: (v) => compare(v),
});
