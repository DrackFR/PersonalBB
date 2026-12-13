// CRR (commodity ranked returns), FMV (commodity index movers), CPLY (commodity playbook) and BBAR (commodity analysis
// reading list). Worker: commresearch.py; CPLY also reads AGEX (exposed companies), BBAR the BI research library.
import "./altdata.css";
import "./commresearch.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, chip, note, signedPct, sourceLine } from "./altdata";
import { figure } from "./bichart";
import { ALL_NODES, COMMODITY_NODES, PERIODS, PUBLICATIONS, periodOf, ranked, type Period } from "./commresearch-core";

const MONTHS_PT = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const retCol = (key: string, label: string): Col<any> => ({ key, label, num: true, heat: true, fmt: (x: number | null) => el("i", {}, signedPct(x)) });
const price = (x: number | null) => (x === null || x === undefined ? "—" : num(x, x < 100 ? 2 : x < 10000 ? 1 : 0));
const periodChips = (v: View, period: Period, rest: string[]) => PERIODS.map(([id, word, pt, en]) => chip(t(pt, en), id === period, () => v.retail([...rest, word])));
const fail = (errors: string[]) => errors.map((e) => note(e, "alt-err"));

async function crr(v: View) {
  const period = periodOf(v.ctx.tails);
  loading(v, "Yahoo / LME");
  try {
    const d = await api<any>("/api/commresearch/returns", { signal: v.signal, timeoutMs: 120_000 });
    v.tool.replaceChildren(...periodChips(v, period, []));
    const rows = ranked(d.rows as any[], period).map((r, i) => ({ ...r, rank: r[period] === null ? null : i + 1 }));
    const cols: Col<any>[] = [
      { key: "rank", label: "#", num: true, fmt: (x) => (x === null ? "—" : String(x)) },
      { key: "name", label: "Commodity", raw: (r) => t(r.pt, r.en), fmt: (_x, r) => t(r.pt, r.en) },
      { key: "group", label: t("Grupo", "Group"), raw: (r) => t(r.group, r.group_en), fmt: (_x, r) => t(r.group, r.group_en) },
      { key: "last", label: t("Último", "Last"), num: true, fmt: price },
      { key: "unit", label: t("Unidade", "Unit") },
      ...PERIODS.map(([id, , pt, en]) => retCol(id, t(pt, en))),
      { key: "date", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") },
      { key: "source", label: t("Fonte", "Source") },
    ];
    fill(v.body, el("div", { class: "alt-root" }, table(rows, cols, { fit: false }),
      note(t("Ordenado pelo período escolhido. Retornos (itálico) calculados aqui sobre o preço dos futuros contínuos (sem o custo da rolagem) e o preço à vista da LME.",
        "Sorted by the chosen period. Returns (italic) computed here on continuous futures prices (without the roll) and LME cash settlements.")),
      ...fail(d.errors), sourceLine({ source: d.source, fetched_at: d.as_of }, d.fixture)));
    v.setExport(() => tableExport("crr", rows, [{ key: "rank", label: "rank" }, { key: "symbol", label: "symbol" }, { key: "en", label: "name" },
      { key: "last", label: "last" }, ...PERIODS.map(([id]) => ({ key: id, label: id })), { key: "date", label: "date" }] as Col<any>[]));
    v.status({ source: d.source, ingested: d.as_of });
  } catch (e) {
    showError(v, e);
  }
}

async function fmv(v: View) {
  const period = periodOf(v.ctx.tails, "r1d");
  loading(v, "Yahoo / LME");
  try {
    const d = await api<any>("/api/commresearch/movers", { signal: v.signal, timeoutMs: 120_000 });
    v.tool.replaceChildren(...periodChips(v, period, []));
    const p = d.periods[period];
    const cols: Col<any>[] = [
      { key: "name", label: t("Componente", "Component"), fmt: (x, r) => (r.proxy ? `${x} (${t("aproximado por óleo de aquecimento", "heating oil stands in")})` : x) },
      { key: "weight", label: t("Peso estimado", "Estimated weight"), num: true, fmt: (x: number | null) => el("i", {}, x === null ? "—" : pct(x, 1)) },
      retCol("ret", t("Retorno", "Return")),
      { key: "contribution", label: t("Contribuição (p.p.)", "Contribution (pp)"), num: true, heat: true, fmt: (x: number | null) => el("i", {}, x === null ? "—" : num(x * 100, 2)) },
      { key: "target", label: t("Peso-alvo 2026", "2026 target weight"), num: true, fmt: (x: number) => pct(x, 2) },
      { key: "date", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") },
    ];
    fill(v.body, el("div", { class: "alt-root" },
      el("div", { class: "cr-sum" }, el("span", {}, `${t("Soma das contribuições", "Sum of contributions")}: `, el("b", {}, el("i", {}, signedPct(p.sum)))),
        el("span", {}, `${t("DJP (ETN do BCOM total return)", "DJP (BCOM total return ETN)")}: `, el("b", {}, signedPct(p.index))),
        el("span", { class: "alt-lbl" }, `${t("cobertura", "coverage")} ${pct(p.coverage, 0)}`)),
      table(p.rows, cols, { fit: true, kit: false }),
      note(t(`Estimativa: pesos-alvo de 2026 do índice Bloomberg Commodity corrigidos pelo preço desde ${date(d.base_date)}, vezes o retorno do futuro de cada componente. Não inclui rolagem nem juros do colateral, por isso não fecha com o índice.`,
        `Estimate: Bloomberg Commodity Index 2026 target weights drifted by price since ${date(d.base_date)}, times each component's futures return. No roll or collateral yield, so it does not add up to the index exactly.`)),
      ...fail(d.errors), sourceLine({ source: `${d.weights_source}; ${d.source}`, url: d.weights_url, fetched_at: d.as_of }, d.fixture)));
    v.setExport(() => tableExport(`fmv_${period}`, p.rows, cols));
    v.status({ source: d.source, ingested: d.as_of });
  } catch (e) {
    showError(v, e);
  }
}

const roleName = (roles: Record<string, { pt: string; en: string }>, company: any, key: string) => {
  const role = roles[company.exposures.find((e: any) => e.commodity === key)?.role];
  return role ? t(role.pt, role.en) : "—";
};

async function cply(v: View) {
  const key = (v.ctx.tails[0] ?? "PETROLEO").toUpperCase();
  loading(v, "Yahoo / USDA / USGS");
  try {
    const d = await api<any>(`/api/commresearch/playbook/${encodeURIComponent(key)}`, { signal: v.signal, timeoutMs: 180_000 });
    v.tool.replaceChildren(...(d.keys as any[]).map((k) => chip(t(k.pt, k.en), k.key === d.key, () => v.retail([k.key]))));
    const months = settings.lang === "en" ? MONTHS_EN : MONTHS_PT;
    const body: (Node | null)[] = [];
    if (d.price) {
      body.push(card(`${t(d.pt, d.en)} · ${t("preço", "price")}`,
        table([d.price], [{ key: "symbol", label: t("Série", "Series") }, { key: "last", label: t("Último", "Last"), num: true, fmt: price },
          ...PERIODS.map(([id, , pt, en]) => retCol(id, t(pt, en)))], { fit: true, kit: false }),
        d.history.length > 1 ? figure(v, { kind: "line", x: d.history.map((p: any) => p[0]), series: [{ name: t(d.pt, d.en), values: d.history.map((p: any) => p[1]) }], unit: "", freq: "D", height: 150 }) : null));
    } else body.push(note(t("Sem série de preço diária gratuita para esta commodity (veja o Banco Mundial em BBAR).", "No free daily price series for this commodity (see the World Bank in BBAR).")));
    const season = (d.seasonality ?? []) as any[];
    if (season.some((s) => s.mean !== null)) {
      body.push(card(t("Sazonalidade: retorno médio de cada mês", "Seasonality: average return of each month"),
        figure(v, { kind: "bar", x: season.map((s) => months[s.month - 1]), series: [{ name: t("Média", "Average"), values: season.map((s) => (s.mean === null ? null : s.mean * 100)) }], unit: "%", freq: "", height: 130 }),
        table(season, [{ key: "month", label: t("Mês", "Month"), fmt: (x: number) => months[x - 1] },
          { key: "mean", label: t("Retorno médio", "Average return"), num: true, heat: true, fmt: (x: number | null) => el("i", {}, signedPct(x)) },
          { key: "up", label: t("Meses de alta", "Months up"), num: true, fmt: (x: number | null) => el("i", {}, x === null ? "—" : pct(x, 0)) },
          { key: "n", label: t("Anos", "Years"), num: true }], { fit: true, kit: false })));
    }
    for (const tab of d.supply?.tables ?? []) {
      body.push(card(`${t(tab.pt, tab.en)} · ${tab.year} (${tab.unit})`,
        table(tab.rows, [{ key: "country", label: t("País", "Country") }, { key: "value", label: t("Volume", "Volume"), num: true, fmt: (x: number) => num(x, 0) },
          { key: "share", label: t("Parte do mundo", "World share"), num: true, fmt: (x: number | null) => el("i", {}, x === null ? "—" : pct(x, 1)) }], { fit: true, kit: false })));
    }
    if (d.supply) body.push(sourceLine({ source: d.supply.source, url: d.supply.url, fetched_at: d.supply.ingested_at, stale: d.supply.stale }, d.fixture));
    const companies = el("div", {});
    body.push(companies, el("div", { class: "alt-hrow" },
      el("button", { type: "button", class: "chip", onclick: () => v.run(`AGEX ${d.key}`) }, `AGEX ${d.key}`),
      el("button", { type: "button", class: "chip", onclick: () => v.run(`BBAR ${d.key}`) }, t("Análises (BBAR)", "Analysis (BBAR)")),
      el("button", { type: "button", class: "chip", onclick: () => v.run("CTOP") }, t("Notícias (CTOP)", "News (CTOP)")),
      el("button", { type: "button", class: "chip", onclick: () => v.run("CRR") }, "CRR")),
      ...fail(d.errors));
    fill(v.body, el("div", { class: "alt-root" }, ...body));
    v.status({ source: [d.price?.symbol, d.supply?.source].filter(Boolean).join(" · ") || "PersonalBB", ingested: d.as_of });
    v.setExport(() => ({ name: `CPLY_${d.key}`, header: ["tabela", "pais_ou_mes", "valor", "parte"],
      rows: [...(d.supply?.tables ?? []).flatMap((tab: any) => tab.rows.map((r: any) => [tab.en, r.country, r.value, r.share])),
        ...season.map((s) => ["seasonality", s.month, s.mean, s.up])] }));
    try {
      const x = await api<any>(`/api/agex?${qs({ commodity: d.key })}`, { signal: v.signal });
      if (!v.signal.aborted && x.companies.length) {
        fill(companies, card(t("Empresas expostas (B3 e EUA)", "Exposed companies (B3 and US)"),
          table(x.companies.map((c: any) => ({ ticker: c.ticker, name: c.name, role: roleName(x.roles, c, d.key) })),
            [{ key: "ticker", label: "Ticker" }, { key: "name", label: t("Empresa", "Company") }, { key: "role", label: t("Papel", "Role") }],
            { fit: true, kit: false, sec: (r: any) => r.ticker, onRow: (r: any) => v.run(`AGEX ${r.ticker}`) })));
      }
    } catch {
      // a commodity outside the AGEX map (silver, lithium…) simply has no company block
    }
  } catch (e) {
    showError(v, e);
  }
}

async function bbar(v: View) {
  const key = v.ctx.tails[0]?.toUpperCase() ?? "";
  const nodes = COMMODITY_NODES[key] ?? ALL_NODES;
  v.tool.replaceChildren(chip(t("Todas", "All"), !COMMODITY_NODES[key], () => v.retail([])),
    ...Object.keys(COMMODITY_NODES).map((k) => chip(k, k === key, () => v.retail([k]))));
  const links = card(t("Publicações oficiais recorrentes", "Regular official publications"),
    el("ul", { class: "cr-links" }, ...PUBLICATIONS.map(([who, pt, en, url]) => el("li", {}, el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, `${who}: ${t(pt, en)}`)))));
  loading(v, t("biblioteca de pesquisa", "research library"));
  try {
    const d = await api<any>(`/api/bi/research?${qs({ nodes, kind: "analysis,data,paper", limit: 80, days: 120, lang: settings.lang })}`, { signal: v.signal, timeoutMs: 90_000 });
    const rows = d.items as any[];
    const list = rows.length
      ? table(rows, [{ key: "published_at", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") },
          { key: "publisher", label: t("Quem publicou", "Publisher") },
          { key: "title", label: t("Título", "Title"), fmt: (x, r) => (r.url ? el("a", { href: r.url, target: "_blank", rel: "noopener noreferrer", title: r.summary ?? "" }, x) : x) },
          { key: "kind", label: t("Tipo", "Kind") }], { fit: true })
      : note(t("A biblioteca ainda não tem análises deste tema nos últimos 120 dias (a coleta roda ao abrir o BI).", "The library has no analysis of this subject in the last 120 days yet (collection runs when BI is opened)."));
    fill(v.body, el("div", { class: "alt-root" },
      card(t("Análises e estudos sobre commodities", "Commodity analysis and studies"), list), links,
      note(t("Somente título, resumo do próprio feed e link: o texto fica no site de quem publicou.", "Title, the feed's own summary and link only: the text stays on the publisher's site."))));
    v.setExport(() => ({ name: "BBAR", header: ["data", "publicador", "titulo", "url"], rows: rows.map((r) => [r.published_at, r.publisher, r.title, r.url]) }));
    v.status({ source: t("biblioteca de pesquisa do BI (feeds públicos)", "BI research library (public feeds)"), base: `${rows.length} ${t("itens", "items")}` });
  } catch (e) {
    showError(v, e);
  }
}

const WORDS = PERIODS.map(([, w]) => w);
const KEYS = ["SOJA", "MILHO", "TRIGO", "ARROZ", "ALGODAO", "CAFE", "ACUCAR", "ETANOL", "BOI", "FRANGO", "SUINO", "CEVADA", "PETROLEO", "GAS", "NAFTA",
  "MINERIO", "ACO", "ALUMINIO", "COBRE", "NIQUEL", "OURO", "PRATA", "ZINCO", "CHUMBO", "LITIO", "CELULOSE", "FERTILIZANTE"];

register({
  name: "CRR",
  title: ["Ranking de retorno das commodities", "Commodity ranked returns"],
  usage: "CRR [1D|1S|1M|3M|YTD|1A]",
  tails: WORDS,
  examples: ["CRR", "CRR 1M", "CRR 1D"],
  help: [
    "As commodities ordenadas pelo retorno no período: energia, metais, grãos, softs e pecuária (futuros contínuos do Yahoo, com atraso) e os metais à vista da LME (Westmetall). Mostra também 1 dia, 1 semana, 1 e 3 meses, ano e 12 meses. Os retornos são de preço, calculados aqui (itálico), sem o custo de rolagem dos futuros.",
    "Commodities ranked by return over the period: energy, metals, grains, softs and livestock (Yahoo continuous futures, delayed) and LME cash metals (Westmetall), with 1 day, 1 week, 1 and 3 months, year to date and 12 months. Price returns computed here (italic), without the futures roll.",
  ],
  render: (v) => crr(v),
});
register({
  name: "FMV",
  title: ["O que moveu o índice de commodities", "Commodity index movers"],
  usage: "FMV [1D|1S|1M|3M|YTD|1A]",
  tails: WORDS,
  examples: ["FMV", "FMV YTD"],
  help: [
    "Quais componentes mais puxaram o índice Bloomberg Commodity (BCOM) no período: contribuição de cada um = peso estimado × retorno. Os pesos são os pesos-alvo de 2026 publicados, corrigidos pelo preço desde janeiro (os diários não são públicos); o retorno é o dos futuros contínuos, sem rolagem. O ETN DJP aparece ao lado como referência do índice. É uma estimativa, não o cálculo oficial.",
    "Which components moved the Bloomberg Commodity Index (BCOM) most over the period: each one's contribution = estimated weight × return. Weights are the published 2026 target weights drifted by price since January (daily weights are not public); returns are continuous futures, without roll. The DJP ETN is shown beside as a reference for the index. An estimate, not the official calculation.",
  ],
  render: (v) => fmv(v),
});
register({
  name: "CPLY",
  title: ["Ficha de cada commodity", "Commodity playbook"],
  usage: "CPLY [SOJA|PETROLEO|COBRE|MINERIO|…]",
  tails: KEYS,
  examples: ["CPLY PETROLEO", "CPLY SOJA", "CPLY COBRE"],
  help: [
    "Uma commodity por tela: preço e retornos, sazonalidade (retorno médio de cada mês nos últimos 10 anos), quem produz e exporta (USDA PSD para agrícolas, USGS para metais e fertilizantes, Our World in Data para petróleo e gás) e as empresas da B3 e dos EUA expostas (mapa do AGEX). Nem toda commodity tem série de preço gratuita.",
    "One commodity per screen: price and returns, seasonality (average return of each month over the last 10 years), who produces and exports it (USDA PSD for farm goods, USGS for metals and fertiliser minerals, Our World in Data for oil and gas) and the exposed B3 and US companies (the AGEX map). Not every commodity has a free price series.",
  ],
  render: (v) => cply(v),
});
register({
  name: "BBAR",
  title: ["Análises de commodities", "Commodity analysis"],
  usage: "BBAR [SOJA|PETROLEO|COBRE|…]",
  tails: KEYS,
  examples: ["BBAR", "BBAR PETROLEO"],
  help: [
    "Leitura de análise de commodities: estudos, dados e artigos recentes da biblioteca de pesquisa do app (órgãos oficiais, bancos centrais, universidades, consultorias com feed aberto) filtrados pela commodity, e os links das publicações recorrentes (World Bank, EIA, IEA, USDA, FAO, USGS, Conab, CFTC). A análise exclusiva da Bloomberg Intelligence não é redistribuível: aqui entram fontes públicas, com título, resumo do feed e link.",
    "Commodity analysis reading: recent studies, data and articles of the app's research library (official bodies, central banks, universities, consultancies with open feeds) filtered by commodity, plus links to the recurring publications (World Bank, EIA, IEA, USDA, FAO, USGS, Conab, CFTC). Bloomberg Intelligence's own analysis cannot be redistributed: public sources only, with title, feed summary and link.",
  ],
  render: (v) => bbar(v),
});
