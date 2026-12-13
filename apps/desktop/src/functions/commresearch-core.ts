// Pure part of CRR / FMV / CPLY / BBAR (commresearch.ts).
export type Period = "r1d" | "r1w" | "r1m" | "r3m" | "ytd" | "r1y";

export const PERIODS: readonly [id: Period, word: string, pt: string, en: string][] = [
  ["r1d", "1D", "1 dia", "1 day"], ["r1w", "1S", "1 semana", "1 week"], ["r1m", "1M", "1 mês", "1 month"],
  ["r3m", "3M", "3 meses", "3 months"], ["ytd", "YTD", "No ano", "Year to date"], ["r1y", "1A", "1 ano", "1 year"]];

export const periodOf = (tails: string[], fallback: Period = "ytd"): Period => {
  const words = tails.map((x) => x.toUpperCase().replace("1W", "1S").replace("1Y", "1A"));
  return PERIODS.find(([, w]) => words.includes(w))?.[0] ?? fallback;
};

/** Best return of the period first; series without one go to the bottom. */
export function ranked<T extends Partial<Record<Period, number | null>>>(rows: T[], period: Period): T[] {
  return [...rows].sort((a, b) => (b[period] ?? -Infinity) - (a[period] ?? -Infinity));
}

/** The research-library nodes that cover each commodity (bi_taxonomy ids). */
export const COMMODITY_NODES: Readonly<Record<string, string>> = {
  SOJA: "agri", MILHO: "agri", TRIGO: "agri", ARROZ: "agri", ALGODAO: "agri", CAFE: "agri", ACUCAR: "agri", ETANOL: "agri", CEVADA: "agri",
  BOI: "protein,agri", FRANGO: "protein,agri", SUINO: "protein,agri", PETROLEO: "cong,cop,ioil", GAS: "lng,ngp", NAFTA: "chemicals",
  MINERIO: "steel", ACO: "steel", COBRE: "steel", NIQUEL: "steel", ZINCO: "steel", CHUMBO: "steel", LITIO: "steel", ALUMINIO: "aluminum",
  OURO: "gold", PRATA: "gold", CELULOSE: "paper", FERTILIZANTE: "fertilisers",
};
export const ALL_NODES = "agri,ogc,steel,aluminum,gold,fertilisers";

/** Regular official publications on commodities (all free). */
export const PUBLICATIONS: readonly [name: string, pt: string, en: string, url: string][] = [
  ["World Bank", "Commodity Markets Outlook e Pink Sheet", "Commodity Markets Outlook and Pink Sheet", "https://www.worldbank.org/en/research/commodity-markets"],
  ["EIA", "Short-Term Energy Outlook", "Short-Term Energy Outlook", "https://www.eia.gov/outlooks/steo/"],
  ["IEA", "Oil Market Report (resumo público)", "Oil Market Report (public summary)", "https://www.iea.org/topics/oil-market-report"],
  ["USDA", "WASDE (oferta e demanda agrícola mundial)", "WASDE (world agricultural supply and demand)", "https://www.usda.gov/about-usda/general-information/staff-offices/office-chief-economist/commodity-markets/wasde-report"],
  ["FAO", "Food Outlook e índice de preços de alimentos", "Food Outlook and Food Price Index", "https://www.fao.org/worldfoodsituation/foodpricesindex/en/"],
  ["USGS", "Mineral Commodity Summaries", "Mineral Commodity Summaries", "https://www.usgs.gov/centers/national-minerals-information-center/mineral-commodity-summaries"],
  ["Conab", "Acompanhamento da safra brasileira", "Brazilian crop survey", "https://www.gov.br/conab/pt-br/atuacao/informacoes-agropecuarias/safras"],
  ["CFTC", "Commitments of Traders", "Commitments of Traders", "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm"],
];
