// The sample worksheets of WSL (also WLIB's Communities folder): securities, columns and groups of each, all PersonalBB's
// own. A sheet built on an index holds the index's members when it is opened (B3's portfolio of the day, or the members of
// the index on TradingView through the worker), never a list typed here. Data only; opening one is wlib-open.ts.

export interface SheetGroup { name: [pt: string, en: string]; tickers: string[] }
export interface Template {
  id: string; n: number;
  /** name of the W list it creates: letters, digits, _ and - (20 at most) */
  list: string;
  title: [pt: string, en: string];
  blurb: [pt: string, en: string];
  cats: string[];
  groups?: SheetGroup[];
  /** members of an index instead of a typed list: `memb` = B3 (MEMB), `index` = WEI's Yahoo symbol */
  members?: { memb: string } | { index: string; n?: number };
  cols: string[];
  /** how the list is drawn: in its groups, by sector, or the plain list */
  by?: "custom" | "sector" | "rank";
  /** the function of the same subject, the card's link line */
  link?: string;
  added: string;
}

const WATCH = ["d2", "spark", "last", "r1d", "zscore", "r1d_bar", "r1m", "chg", "rytd"];
const MACRO = ["d2", "spark", "last", "r1d", "chg", "r1m", "rytd", "high52", "low52"];
const FUND = ["last", "r1d", "r1m", "rytd", "pe", "pvp", "ev_ebitda", "dy", "roe", "market_cap"];
const BANK = ["last", "r1d", "r1m", "rytd", "pe", "forward_pe", "dy", "roe", "target_upside", "n_analysts"];
const ANALYST = ["last", "r1d", "ern_next", "recommendation", "target_mean", "target_upside", "n_analysts", "buy_pct", "forward_pe", "eps_rev_30d"];
const VOLUME = ["d2", "last", "r1d", "volume", "avg_volume20", "rvol", "r1m", "rytd"];
const PRICE = ["d2", "spark", "last", "r1d", "r1d_bar", "r1m", "rytd", "volume", "rvol"];
const ADDED = "2026-11-25";
const us = (s: string) => s.split(" ").map((x) => `${x}.US`);
const yf = (s: string) => s.split(" ").map((x) => `${x}.YF`);

type Row = Omit<Template, "n" | "added">;
const ROWS: Row[] = [
  { id: "btc-etf", list: "BITCOIN_ETFS", title: ["ETFs de bitcoin à vista", "Bitcoin Spot ETFs"], cats: ["feat", "fund", "eq", "am", "surv"], cols: PRICE, link: "CRYPTO",
    blurb: ["Os ETFs de bitcoin à vista listados nos EUA, com o bitcoin e o ether", "US-listed spot bitcoin ETFs with bitcoin and ether beside them"], by: "custom",
    groups: [{ name: ["Cripto", "Crypto"], tickers: ["BTC-USD.CRYPTO", "ETH-USD.CRYPTO"] }, { name: ["ETFs de bitcoin", "Bitcoin ETFs"], tickers: us("IBIT FBTC GBTC ARKB BITB HODL BRRR EZBC BTCO BTCW BTC") }] },
  { id: "gsib", list: "GSIB_BANKS", title: ["Bancos globais sistêmicos (G-SIB)", "G-SIB Banks"], cats: ["feat", "fi", "eq", "am", "emea", "apac", "corp"], cols: BANK, link: "BI FIN",
    blurb: ["Os bancos listados da lista do FSB de novembro de 2024, por região", "The listed banks of the FSB list of November 2024, by region"], by: "custom",
    groups: [{ name: ["América do Norte", "North America"], tickers: [...us("JPM BAC C GS MS WFC BNY STT"), ...yf("RY.TO TD.TO")] },
      { name: ["Europa", "Europe"], tickers: yf("HSBA.L BARC.L STAN.L BNP.PA GLE.PA ACA.PA DBK.DE INGA.AS SAN.MC UBSG.SW") },
      { name: ["Ásia", "Asia"], tickers: yf("8306.T 8316.T 8411.T 1398.HK 0939.HK 1288.HK 3988.HK 3328.HK") }] },
  { id: "wei", list: "WORLD_INDICES", title: ["Índices de ações do mundo", "World Equity Indices"], cats: ["feat", "eq", "eco", "am", "emea", "apac", "surv"], cols: MACRO, by: "custom", link: "WEI",
    blurb: ["As bolsas do WEI por região, com a faixa de 52 semanas", "WEI's markets by region, with the 52-week range"],
    groups: [{ name: ["Américas", "Americas"], tickers: ["IDX_DJI.YF", "IDX_GSPC.YF", "IDX_IXIC.YF", "IDX_GSPTSE.YF", "IDX_MXX.YF", "IBOV.IDX"] },
      { name: ["EMEA", "EMEA"], tickers: yf("IDX_STOXX50E IDX_FTSE IDX_FCHI IDX_GDAXI IDX_IBEX FTSEMIB.MI IDX_OMX IDX_SSMI") },
      { name: ["Ásia/Pacífico", "Asia/Pacific"], tickers: yf("IDX_N225 IDX_HSI 000300.SS IDX_AXJO IDX_KS11 IDX_TWII IDX_BSESN") }] },
  { id: "ibov", list: "IBOVESPA", title: ["Ibovespa por setor", "Ibovespa by Sector"], cats: ["feat", "eq", "am", "surv"], cols: WATCH, by: "sector", members: { memb: "IBOV" }, link: "MEMB IBOV",
    blurb: ["A carteira do dia do Ibovespa (B3), agrupada por setor", "Today's Ibovespa portfolio (B3), grouped by sector"] },
  { id: "ibov-value", list: "IBOV_VALUATION", title: ["Ibovespa: múltiplos", "Ibovespa: Valuation"], cats: ["feat", "eq", "am", "idea", "corp"], cols: FUND, by: "sector", members: { memb: "IBOV" },
    blurb: ["P/L, P/VP, EV/EBITDA, dividendos e ROE dos membros do Ibovespa", "P/E, P/B, EV/EBITDA, dividend yield and ROE of the Ibovespa members"], link: "COMP" },
  { id: "idiv", list: "IDIV_DIVIDENDS", title: ["Dividendos: carteira do IDIV", "Dividends: IDIV Members"], cats: ["feat", "eq", "am", "idea"], cols: ["last", "r1d", "r1m", "rytd", "dy", "pe", "roe", "net_debt_ebitda", "market_cap"], members: { memb: "IDIV" },
    blurb: ["As pagadoras do índice de dividendos da B3, com o yield e o endividamento", "The payers of B3's dividend index, with yield and leverage"], link: "DVDCAL" },
  { id: "smll", list: "SMALL_CAPS_BR", title: ["Small caps da B3 (SMLL)", "B3 Small Caps (SMLL)"], cats: ["eq", "am", "idea"], cols: WATCH, by: "rank", members: { memb: "SMLL" }, blurb: ["A carteira do SMLL em maiores altas e baixas", "The SMLL portfolio in top and bottom movers"] },
  { id: "ifnc", list: "BR_FINANCIALS", title: ["Financeiras da B3 (IFNC)", "B3 Financials (IFNC)"], cats: ["eq", "am", "corp"], cols: BANK, members: { memb: "IFNC" }, blurb: ["Bancos, seguradoras e bolsa da carteira do IFNC", "Banks, insurers and the exchange of the IFNC portfolio"] },
  { id: "imat", list: "BR_MATERIALS", title: ["Materiais básicos da B3 (IMAT)", "B3 Materials (IMAT)"], cats: ["eq", "cmd", "am"], cols: FUND, members: { memb: "IMAT" }, blurb: ["Mineração, siderurgia e papel da carteira do IMAT", "Mining, steel and pulp of the IMAT portfolio"] },
  { id: "ieex", list: "BR_POWER", title: ["Energia elétrica da B3 (IEEX)", "B3 Power (IEEX)"], cats: ["eq", "am", "idea"], cols: FUND, members: { memb: "IEEX" }, blurb: ["Geração, transmissão e distribuição da carteira do IEEX", "Generation, transmission and distribution of the IEEX portfolio"] },
  { id: "ifix", list: "FII_IFIX", title: ["Fundos imobiliários (IFIX)", "Brazilian REITs (IFIX)"], cats: ["feat", "fund", "eq", "am"], cols: ["d2", "spark", "last", "r1d", "r1m", "rytd", "volume", "rvol", "dy"], members: { memb: "IFIX" }, link: "FII",
    blurb: ["A carteira do IFIX, com volume relativo", "The IFIX portfolio, with relative volume"] },
  { id: "bdrx", list: "BDRS", title: ["BDRs (BDRX)", "BDRs (BDRX)"], cats: ["eq", "am"], cols: WATCH, members: { memb: "BDRX" }, blurb: ["Os recibos de ações estrangeiras da carteira do BDRX", "The foreign share receipts of the BDRX portfolio"] },
  { id: "dow", list: "DOW_30", title: ["Dow Jones Industrial", "Dow Jones Industrial"], cats: ["feat", "eq", "am"], cols: WATCH, members: { index: "^DJI" }, link: "IMAP DJIA", blurb: ["Os 30 membros do DJIA", "The 30 members of the DJIA"] },
  { id: "spx", list: "SPX_TOP_100", title: ["S&P 500: as 100 maiores", "S&P 500: Largest 100"], cats: ["feat", "eq", "am", "surv"], cols: WATCH, by: "rank", members: { index: "^GSPC", n: 100 }, link: "IMAP",
    blurb: ["As cem maiores por valor de mercado, em Top / Bottom do dia", "The hundred largest by market value, as the day's Top / Bottom"] },
  { id: "ndx", list: "NASDAQ_100", title: ["Nasdaq 100", "Nasdaq 100"], cats: ["eq", "am", "surv"], cols: VOLUME, members: { index: "^NDX", n: 110 }, blurb: ["Os membros do Nasdaq 100 e o volume contra a média", "The Nasdaq 100 members and their volume against the average"] },
  { id: "earn-us", list: "EARNINGS_US", title: ["EUA: resultados e analistas", "US Earnings & Analysts"], cats: ["feat", "eq", "am", "news", "corp"], cols: ANALYST, members: { index: "^DJI" }, link: "ERN",
    blurb: ["Próximo resultado, recomendação, preço-alvo e revisões do consenso (DJIA)", "Next report, rating, target and consensus revisions (DJIA)"] },
  { id: "sx5e", list: "EURO_STOXX_50", title: ["Euro Stoxx 50", "Euro Stoxx 50"], cats: ["feat", "eq", "emea"], cols: WATCH, members: { index: "^STOXX50E" }, blurb: ["Os 50 membros do índice da zona do euro", "The 50 members of the euro-area index"] },
  { id: "ftse", list: "FTSE_100", title: ["FTSE 100", "FTSE 100"], cats: ["eq", "emea"], cols: WATCH, members: { index: "^FTSE", n: 110 }, blurb: ["Os membros do FTSE 100 (preços em pence)", "The FTSE 100 members (prices in pence)"] },
  { id: "dax", list: "DAX_40", title: ["DAX 40", "DAX 40"], cats: ["eq", "emea"], cols: WATCH, members: { index: "^GDAXI" }, blurb: ["Os membros do DAX", "The DAX members"] },
  { id: "cac", list: "CAC_40", title: ["CAC 40", "CAC 40"], cats: ["eq", "emea"], cols: WATCH, members: { index: "^FCHI" }, blurb: ["Os membros do CAC 40", "The CAC 40 members"] },
  { id: "nky", list: "NIKKEI_TOP_60", title: ["Nikkei: as 60 maiores", "Nikkei: Largest 60"], cats: ["eq", "apac"], cols: WATCH, members: { index: "^N225", n: 60 }, blurb: ["As maiores do Nikkei 225 por valor de mercado", "The largest of the Nikkei 225 by market value"] },
  { id: "hsi", list: "HANG_SENG", title: ["Hang Seng e sanções", "Hang Seng & Sanctions"], cats: ["feat", "eq", "apac", "surv"], cols: [...WATCH, "sanc"], members: { index: "^HSI", n: 100 }, blurb: ["Os membros do Hang Seng, com a coluna de sanções da OFAC", "The Hang Seng members, with the OFAC sanctions column"] },
  { id: "sensex", list: "SENSEX_30", title: ["Sensex 30", "Sensex 30"], cats: ["eq", "apac"], cols: WATCH, members: { index: "^BSESN" }, blurb: ["Os membros do Sensex", "The Sensex members"] },
  { id: "sect-us", list: "US_SECTORS", title: ["Setores e fatores dos EUA", "US Sectors & Factors"], cats: ["feat", "eq", "fund", "am", "idea"], cols: WATCH, by: "custom", link: "GICS",
    blurb: ["Os onze setores GICS pelos SPDRs e os fatores pelos ETFs iShares", "The eleven GICS sectors as SPDRs and the factors as iShares ETFs"],
    groups: [{ name: ["Setores", "Sectors"], tickers: us("XLK XLV XLF XLY XLP XLE XLI XLB XLU XLRE XLC") }, { name: ["Fatores", "Factors"], tickers: us("MTUM VLUE QUAL SIZE USMV") }, { name: ["Mercado", "Market"], tickers: us("SPY RSP IWM QQQ DIA") }] },
  { id: "countries", list: "COUNTRY_ETFS", title: ["Países pelos ETFs", "Country ETFs"], cats: ["eq", "fund", "emea", "apac", "am", "idea"], cols: WATCH, by: "custom", blurb: ["Uma bolsa por ETF em dólar, por região", "One market per dollar ETF, by region"],
    groups: [{ name: ["Desenvolvidos", "Developed"], tickers: us("EWJ EWU EWG EWQ EWL EWC EWA EWI EWP EWN EWD") }, { name: ["Emergentes", "Emerging"], tickers: us("EWZ EWW INDA FXI MCHI EWY EWT EZA TUR ECH ARGT EPOL") }] },
  { id: "ai", list: "AI_SEMIS", title: ["IA e semicondutores", "AI & Semiconductors"], cats: ["feat", "eq", "idea", "am", "apac"], cols: ["d2", "spark", "last", "r1d", "zscore", "r1m", "rytd", "rvol", "forward_pe", "target_upside"], by: "custom", link: "BI TECH",
    blurb: ["Chips, equipamentos, nuvem e redes da cadeia de IA", "Chips, equipment, cloud and networks of the AI chain"],
    groups: [{ name: ["Chips", "Chips"], tickers: us("NVDA AMD AVGO TSM MU QCOM MRVL ARM INTC") }, { name: ["Equipamentos", "Equipment"], tickers: [...us("ASML AMAT LRCX KLAC"), "8035.T.YF", "6857.T.YF"] }, { name: ["Nuvem", "Cloud"], tickers: us("MSFT GOOGL AMZN META ORCL") }] },
  { id: "adr-br", list: "BRAZIL_ADRS", title: ["ADRs brasileiros", "Brazilian ADRs"], cats: ["eq", "am", "fx"], cols: WATCH, blurb: ["As ações brasileiras negociadas em Nova York, com o dólar e o EWZ", "Brazilian shares traded in New York, with the dollar and EWZ"],
    groups: [{ name: ["Mercado", "Market"], tickers: ["EWZ.US", "USDBRL_X.YF"] }, { name: ["ADRs", "ADRs"], tickers: us("PBR PBR-A VALE ITUB BBD ABEV NU XP STNE PAGS GGB SID SUZ SBS CIG BAK UGP TIMB VIV") }], by: "custom" },
  { id: "ust-etf", list: "FIXED_INCOME_ETFS", title: ["ETFs de renda fixa", "Fixed Income ETFs"], cats: ["feat", "fi", "fund", "am", "fim"], cols: PRICE, by: "custom", link: "CURVE US",
    blurb: ["Treasuries por prazo, TIPS, crédito, hipotecas, munis e emergentes", "Treasuries by maturity, TIPS, credit, mortgages, munis and emerging markets"],
    groups: [{ name: ["Treasuries", "Treasuries"], tickers: us("BIL SHY IEI IEF TLH TLT TIP") }, { name: ["Crédito", "Credit"], tickers: us("LQD VCIT HYG JNK BKLN") }, { name: ["Outros", "Other"], tickers: us("AGG MBB MUB EMB") }] },
  { id: "br-rf", list: "RENDA_FIXA_B3", title: ["ETFs de renda fixa da B3", "B3 Fixed Income ETFs"], cats: ["fi", "fund", "am", "fim"], cols: PRICE, link: "CURVE BR", blurb: ["IMA-B, prefixados, pós-fixados e debêntures por ETF", "Inflation-linked, fixed-rate, floating and debentures through ETFs"],
    groups: [{ name: ["ETFs", "ETFs"], tickers: ["IMAB11", "B5P211", "IB5M11", "IRFM11", "FIXA11", "LFTS11", "DEBB11"] }] },
  { id: "yields", list: "US_YIELDS", title: ["Juros americanos", "US Yields"], cats: ["feat", "fi", "eco", "am", "fim"], cols: MACRO, by: "custom", link: "CURVE US", blurb: ["Taxas de 13 semanas a 30 anos (CBOE, % a.a.) e os futuros de Treasury", "13-week to 30-year yields (CBOE, % p.a.) and the Treasury futures"],
    groups: [{ name: ["Taxas", "Yields"], tickers: yf("IDX_IRX IDX_FVX IDX_TNX IDX_TYX") }, { name: ["Futuros", "Futures"], tickers: yf("ZT_F ZF_F ZN_F ZB_F") }] },
  { id: "at1", list: "COCO_PREFERRED", title: ["AT1, CoCos e preferenciais", "AT1, CoCos & Preferreds"], cats: ["fi", "fund", "emea", "am", "sf"], cols: PRICE, blurb: ["Fundos de AT1 e de preferenciais bancárias: os títulos em si não têm fonte gratuita", "AT1 and bank preferred funds: the bonds themselves have no free source"],
    groups: [{ name: ["AT1 (Londres)", "AT1 (London)"], tickers: yf("AT1.L AT1D.L COCB.L") }, { name: ["Preferenciais (EUA)", "Preferreds (US)"], tickers: us("PFF PGX FPE PFFD") }], by: "custom" },
  { id: "g10", list: "FX_MAJORS", title: ["Moedas principais", "FX Majors"], cats: ["feat", "fx", "eco", "am", "emea", "apac"], cols: MACRO, by: "custom", link: "FXIP", blurb: ["O índice dólar e as moedas do G10 contra o dólar", "The dollar index and the G10 currencies against the dollar"],
    groups: [{ name: ["Dólar", "Dollar"], tickers: ["DX-Y.NYB.YF"] }, { name: ["G10", "G10"], tickers: yf("EURUSD_X GBPUSD_X AUDUSD_X NZDUSD_X USDJPY_X USDCHF_X USDCAD_X USDSEK_X USDNOK_X") }] },
  { id: "emfx", list: "FX_EMERGING", title: ["Moedas emergentes", "Emerging FX"], cats: ["fx", "eco", "am", "emea", "apac"], cols: MACRO, by: "custom", link: "FXIP", blurb: ["O dólar contra as moedas da América Latina, da Ásia e da EMEA", "The dollar against Latin American, Asian and EMEA currencies"],
    groups: [{ name: ["América Latina", "Latin America"], tickers: yf("USDBRL_X USDMXN_X USDCLP_X USDCOP_X USDPEN_X") }, { name: ["Ásia", "Asia"], tickers: yf("USDCNY_X USDINR_X USDKRW_X USDTWD_X USDIDR_X USDTHB_X USDPHP_X") }, { name: ["EMEA", "EMEA"], tickers: yf("USDZAR_X USDTRY_X USDPLN_X USDHUF_X USDCZK_X USDILS_X") }] },
  { id: "cmd", list: "COMMODITY_FUTURES", title: ["Futuros de commodities", "Commodity Futures"], cats: ["feat", "cmd", "eco", "surv"], cols: MACRO, by: "custom", link: "COMM", blurb: ["Primeiro vencimento de energia, metais, grãos, softs e carnes", "Front months of energy, metals, grains, softs and livestock"],
    groups: [{ name: ["Energia", "Energy"], tickers: yf("CL_F BZ_F NG_F RB_F HO_F") }, { name: ["Metais", "Metals"], tickers: yf("GC_F SI_F HG_F PL_F PA_F") }, { name: ["Grãos", "Grains"], tickers: yf("ZC_F ZW_F ZS_F ZM_F ZL_F") }, { name: ["Softs", "Softs"], tickers: yf("KC_F SB_F CC_F CT_F OJ_F") }, { name: ["Carnes", "Livestock"], tickers: yf("LE_F GF_F HE_F") }] },
  { id: "clean", list: "CLEAN_ENERGY", title: ["Transição energética", "Energy Transition"], cats: ["feat", "esg", "eq", "fund", "cmd", "idea"], cols: PRICE, by: "custom", link: "BNEF", blurb: ["Energia limpa, carbono, urânio e metais de bateria por ETF", "Clean energy, carbon, uranium and battery metals through ETFs"],
    groups: [{ name: ["Energia limpa", "Clean energy"], tickers: us("ICLN TAN FAN PBW QCLN GRID") }, { name: ["Carbono", "Carbon"], tickers: us("KRBN") }, { name: ["Materiais", "Materials"], tickers: us("LIT URA COPX REMX") }] },
  { id: "esg", list: "ESG_FUNDS", title: ["Fundos ESG", "ESG Funds"], cats: ["esg", "fund", "eq", "am"], cols: PRICE, link: "BI ESG", blurb: ["ETFs amplos com filtro ESG contra o mercado sem filtro; notas ESG por empresa não têm fonte gratuita", "Broad ESG-screened ETFs against the unscreened market; company ESG scores have no free source"], by: "custom",
    groups: [{ name: ["ESG", "ESG"], tickers: us("ESGU SUSA DSI ESGV ESGD ESGE") }, { name: ["Mercado", "Market"], tickers: us("SPY EFA EEM") }] },
  { id: "idxfut", list: "INDEX_FUTURES", title: ["Futuros de índices e volatilidade", "Index Futures & Volatility"], cats: ["feat", "der", "eq", "surv"], cols: MACRO, by: "custom", link: "OPT SPY.US", blurb: ["Futuros de ações americanos e as medidas de volatilidade da CBOE", "US equity futures and CBOE's volatility gauges"],
    groups: [{ name: ["Futuros", "Futures"], tickers: yf("ES_F NQ_F YM_F RTY_F NKD_F") }, { name: ["Volatilidade", "Volatility"], tickers: yf("IDX_VIX IDX_VIX9D IDX_VIX3M IDX_VVIX IDX_SKEW IDX_GVZ IDX_OVX") }, { name: ["ETPs", "ETPs"], tickers: us("VIXY SVXY UVXY") }] },
  { id: "crypto", list: "CRYPTO", title: ["Criptoativos", "Digital Assets"], cats: ["oth", "surv"], cols: WATCH, link: "CRYPTO", blurb: ["As maiores criptomoedas em dólar", "The largest crypto assets in dollars"],
    groups: [{ name: ["Cripto", "Crypto"], tickers: ["BTC", "ETH", "SOL", "XRP", "BNB", "ADA", "DOGE", "AVAX", "LINK", "LTC"].map((x) => `${x}-USD.CRYPTO`) }] },
  { id: "macro360", list: "MACRO_360", title: ["Macro 360", "Macro 360"], cats: ["feat", "eco", "fx", "cmd", "fi", "surv"], cols: MACRO, by: "custom", link: "GMM", blurb: ["Uma linha por fator: bolsa, juros, dólar, petróleo, ouro, cobre, volatilidade e bitcoin", "One row per factor: equities, rates, dollar, oil, gold, copper, volatility and bitcoin"],
    groups: [{ name: ["Risco", "Risk"], tickers: ["IDX_GSPC.YF", "IBOV.IDX", "IDX_VIX.YF", "HYG.US", "BTC-USD.CRYPTO"] }, { name: ["Juros e dólar", "Rates & dollar"], tickers: ["IDX_TNX.YF", "DX-Y.NYB.YF", "USDBRL_X.YF"] }, { name: ["Commodities", "Commodities"], tickers: yf("CL_F GC_F HG_F ZS_F") }] },
];

/** Numbers stay with their sheet: the newest has the largest. */
export const TEMPLATES: Template[] = ROWS.map((r, i) => ({ ...r, n: 100 + ROWS.length - i, added: ADDED }));
export const templateById = (id: string) => TEMPLATES.find((x) => x.id === id);
/** The securities typed here (an index sheet has none: they come from its members). */
export const typedTickers = (x: Template): string[] => [...new Set((x.groups ?? []).flatMap((g) => g.tickers))];
