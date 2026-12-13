// SDIR (Bloomberg STAT): the directory of the statistics in the terminal, by subject, with the function that shows each
// and its free source. renderDirectory is exported for STAT without a security (stat.ts). No worker route: a static list.
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, table, tableExport, type Col } from "../ui";
import { card, note } from "./altdata";
import { seg } from "./macrokit";

type Entry = [cmd: string, pt: string, en: string, source: string];
export const DIRECTORY: { key: string; pt: string; en: string; entries: Entry[] }[] = [
  { key: "OVERVIEW", pt: "Painéis e países", en: "Boards and countries", entries: [
    ["ECST", "Estatísticas econômicas mundiais por país e conceito", "World economic statistics by country and concept", "OCDE, FMI, BIS, Eurostat, IBGE, FRED"],
    ["COUN BR", "Painel de um país (PIB, preços, contas, governança)", "Country board (GDP, prices, accounts, governance)", "FMI WEO, Banco Mundial"],
    ["ECON BR", "Indicadores e calendário por país", "Indicators and calendar by country", "FXStreet, fontes oficiais"],
    ["OECD", "Painel da OCDE (CLI, confiança, preços, desemprego, juros)", "OECD board (CLI, confidence, prices, unemployment, rates)", "OCDE"],
    ["WMA", "Contribuições de PIB, inflação e gasto", "GDP, inflation and spending contributions", "IBGE, BEA, fontes oficiais"]] },
  { key: "ACTIVITY", pt: "Atividade e sondagens", en: "Activity and surveys", entries: [
    ["PMI", "PMIs por país, difusão e histórico", "PMIs by country, breadth and history", "FXStreet"],
    ["CLI", "Indicadores antecedentes e sondagens", "Leading indicators and surveys", "OCDE, Feds regionais, NBS"],
    ["IFMO", "ifo e sondagens de atividade", "ifo and activity surveys", "ifo, OCDE"],
    ["NOWC", "Nowcast do IBC-Br", "IBC-Br nowcast", "BCB, IBGE"],
    ["ALT", "Dados alternativos do Brasil (comércio, energia, combustíveis, emprego)", "Brazil alternative data (trade, power, fuels, jobs)", "Comex Stat, ONS, ANP, CAGED"]] },
  { key: "PRICES", pt: "Preços e projeções", en: "Prices and forecasts", entries: [
    ["INFL", "IPCA e CPI", "IPCA and CPI", "IBGE, BLS"],
    ["SURV", "Projeções de juro, inflação e PIB", "Rate, inflation and GDP forecasts", "Focus, SPF, BCE"],
    ["ECFC", "Projeções econômicas oficiais e privadas", "Official and private economic forecasts", "FMI, OCDE, SPF, Focus"],
    ["BYFC", "Previsões de juros e prêmio de prazo", "Yield forecasts and term premium", "SPF, FOMC, BCE, NY Fed, Fed"]] },
  { key: "RATES", pt: "Juros, moedas e bancos centrais", en: "Rates, currencies and central banks", entries: [
    ["CBRT", "Bancos centrais: taxa, decisões e ativos", "Central banks: rate, decisions and assets", "BIS, bancos centrais"],
    ["WB", "Juros soberanos de 55 países e curvas", "Sovereign yields of 55 countries and curves", "TradingView"],
    ["WBIX", "Índices de títulos e ETFs", "Bond indices and ETFs", "FRED (ICE BofA), TradingView"],
    ["RFR", "Taxas overnight de referência", "Overnight reference rates", "bancos centrais"],
    ["BBT", "Letras do Tesouro dos EUA", "US Treasury bills", "Tesouro dos EUA"],
    ["FXIP", "Portal de câmbio", "FX information portal", "BCE, BIS, TradingView"]] },
  { key: "SOVEREIGN", pt: "Soberanos e fluxos", en: "Sovereigns and flows", entries: [
    ["SOVM", "Painel de soberanos", "Sovereign panel", "OCDE, FMI, Wikipedia"],
    ["SRSK", "Risco soberano", "Sovereign risk", "DTCC, Damodaran, FMI"],
    ["WCDM", "CDS soberanos", "Sovereign CDS", "DTCC"],
    ["CRPR", "Ratings soberanos", "Sovereign ratings", "ESMA, compilações públicas"],
    ["RATC", "Mudanças de rating", "Rating changes", "ESMA"],
    ["WFII", "Fluxos de carteira (EUA, Japão, zona do euro)", "Portfolio flows (US, Japan, euro area)", "TIC, MoF Japão, BCE"]] },
  { key: "MARKETS", pt: "Mercados", en: "Markets", entries: [
    ["EMKT", "Emergentes: ações, moedas e juros", "Emerging markets: equities, FX and rates", "TradingView, Yahoo"],
    ["MRV", "Valor relativo entre países", "Cross-country relative value", "BIS, TradingView, Damodaran"],
    ["WEIF", "Futuros de índices no mundo", "World equity index futures", "TradingView"],
    ["GMM", "Maiores movimentos globais", "Global macro movers", "várias"],
    ["DOE", "Estatísticas de energia", "Energy statistics", "EIA"],
    ["ISLM", "Finanças islâmicas", "Islamic finance", "TradingView, Bank Negara Malaysia"]] },
];

/** The directory, one card per subject; `only` shows one. Used by SDIR and by STAT when no security is loaded. */
export function renderDirectory(v: View, only?: string) {
  const sections = DIRECTORY.filter((s) => !only || s.key === only);
  const cols: Col<any>[] = [
    { key: "cmd", label: t("Função", "Function"), fmt: (x) => el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.run(x); } }, x) },
    { key: "what", label: t("Estatística", "Statistics") },
    { key: "source", label: t("Fontes gratuitas", "Free sources") },
  ];
  const rows = (s: (typeof DIRECTORY)[number]) => s.entries.map(([cmd, pt, en, source]) => ({ cmd, what: t(pt, en), source }));
  const root = el("div", { class: "alt-root" },
    ...sections.map((s) => card(t(s.pt, s.en), table(rows(s), cols, { kit: false }))),
    note(t("Cada função mostra a fonte e a data de cada número. Para uma série específica, ECST ou ECON buscam por termo.",
      "Each function shows the source and date of every figure. For a specific series, ECST or ECON search by term.")));
  v.body.replaceChildren(root);
  v.setExport(() => tableExport("statistics_directory", sections.flatMap((s) => rows(s).map((r) => ({ subject: t(s.pt, s.en), ...r }))),
    [{ key: "subject", label: t("Assunto", "Subject") }, ...cols]));
}

register({
  name: "SDIR",
  title: ["Diretório de estatísticas", "Statistics directory"],
  usage: "SDIR [OVERVIEW|ACTIVITY|PRICES|RATES|SOVEREIGN|MARKETS]",
  tails: DIRECTORY.map((s) => s.key),
  examples: ["SDIR", "SDIR RATES"],
  help: [
    "Diretório das estatísticas do terminal por assunto, com a função que mostra cada uma e a fonte gratuita (o STAT da Bloomberg). Clique no código para abrir.",
    "Directory of the terminal's statistics by subject, with the function showing each and its free source (Bloomberg's STAT). Click the code to open it.",
  ],
  render(v) {
    const only = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => DIRECTORY.some((s) => s.key === x));
    v.tool.replaceChildren(seg([{ label: t("Tudo", "All"), on: !only, run: () => v.retail([]) },
      ...DIRECTORY.map((s) => ({ label: t(s.pt, s.en), on: s.key === only, run: () => v.retail([s.key]) }))]));
    renderDirectory(v, only);
    v.status({ source: t("catálogo do app", "app catalogue"), badge: "fresh", badgeText: t("catálogo", "catalogue") });
  },
});
