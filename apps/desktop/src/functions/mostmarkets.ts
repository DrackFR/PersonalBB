// MOST's markets and indices: the tail typed after MOST, the worker's market code (movers.WORLD) and, for an index, its
// Yahoo symbol (wsboards.INDEXES). Data only.

export interface MostMarket { tail: string; id: string; pt: string; en: string }
export const MOST_MARKETS: MostMarket[] = ([
  ["US", "US", "EUA", "US"], ["CAN", "CA", "Canadá", "Canada"], ["MEX", "MX", "México", "Mexico"], ["UK", "UK", "Reino Unido", "UK"], ["GER", "DE", "Alemanha", "Germany"],
  ["FRA", "FR", "França", "France"], ["ITA", "IT", "Itália", "Italy"], ["ESP", "ES", "Espanha", "Spain"], ["NLD", "NL", "Holanda", "Netherlands"], ["SWI", "CH", "Suíça", "Switzerland"],
  ["SWE", "SE", "Suécia", "Sweden"], ["JPN", "JP", "Japão", "Japan"], ["HKG", "HK", "Hong Kong", "Hong Kong"], ["CHN", "CN", "China", "China"], ["IND", "IN", "Índia", "India"],
  ["KOR", "KR", "Coreia", "Korea"], ["TWN", "TW", "Taiwan", "Taiwan"], ["AUS", "AU", "Austrália", "Australia"],
] as const).map(([tail, id, pt, en]) => ({ tail, id, pt, en }));

export interface MostIndex { tail: string; sym: string; name: string }
export const IDX_TAILS: Record<string, MostIndex> = Object.fromEntries(([
  ["SPX", "US", "^GSPC", "S&P 500"], ["INDU", "US", "^DJI", "Dow Jones"], ["NDX", "US", "^NDX", "Nasdaq 100"], ["CCMP", "US", "^IXIC", "Nasdaq Composite"], ["RTY", "US", "^RUT", "Russell 2000"],
  ["MEXBOL", "MEX", "^MXX", "S&P/BMV IPC"], ["UKX", "UK", "^FTSE", "FTSE 100"], ["DAX", "GER", "^GDAXI", "DAX"], ["CAC", "FRA", "^FCHI", "CAC 40"], ["IBEX", "ESP", "^IBEX", "IBEX 35"],
  ["FTSEMIB", "ITA", "FTSEMIB.MI", "FTSE MIB"], ["OMX", "SWE", "^OMX", "OMX Stockholm 30"], ["SMI", "SWI", "^SSMI", "SMI"], ["AEX", "NLD", "^AEX", "AEX"], ["NKY", "JPN", "^N225", "Nikkei 225"],
  ["HSI", "HKG", "^HSI", "Hang Seng"], ["CSI300", "CHN", "000300.SS", "CSI 300"], ["ASX200", "AUS", "^AXJO", "S&P/ASX 200"], ["KOSPI", "KOR", "^KS11", "KOSPI"],
  ["SENSEX", "IND", "^BSESN", "Sensex"], ["NIFTY", "IND", "^NSEI", "Nifty 50"],
] as const).map(([k, tail, sym, name]) => [k, { tail, sym, name }]));

/** WEI's symbol → the MOST tail that lists its members' movers. */
export const MOST_OF: Record<string, string> = { ...Object.fromEntries(Object.entries(IDX_TAILS).map(([k, x]) => [x.sym, k])), "^BVSP": "IBOV", "^TWII": "TWN", "000001.SS": "CHN" };
