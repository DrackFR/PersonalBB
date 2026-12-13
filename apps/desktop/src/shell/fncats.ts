// The category and the pictogram of every function: the chips of the Function Menu (gallery.ts), the "Related Functions
// Menu" of market-wide functions (relfns.ts) and the fallback of the suggested functions (nextsteps.ts). Pure data: the boot
// chunk reads it without loading the gallery. tests/shellfns.test.ts fails when a registered function is missing here or a
// name here is no longer registered.

export type Cat = "market" | "charts" | "company" | "quant" | "risk" | "macro" | "news" | "tools";
export const CATS: readonly [Cat, string, string][] = [
  ["market", "Mercado", "Markets"],
  ["charts", "Gráficos", "Charts"],
  ["company", "Empresa", "Company"],
  ["quant", "Quant", "Quant"],
  ["risk", "Risco e Carteira", "Risk & Portfolio"],
  ["macro", "Juros, Câmbio e Macro", "Rates, FX & Macro"],
  ["news", "Notícias e IA", "News & AI"],
  ["tools", "Ferramentas", "Tools"],
];

/** Pictogram kinds a Function Menu card can draw. */
export type Pic = "line" | "area" | "candles" | "bars" | "table" | "heat" | "scatter" | "curve" | "big" | "donut" | "news"
  | "chat" | "map" | "clock" | "calendar" | "grid" | "code" | "doc" | "tree" | "hist" | "matrix" | "gauge" | "list"
  | "people" | "waterfall" | "bands" | "volhist" | "phase" | "regime" | "quotes" | "quadrant" | "cone" | "lanes";

export const FN_CATS: Readonly<Record<string, readonly [Cat, Pic]>> = {
  AGRI: ["market", "table"], CCAL: ["market", "calendar"], BARG: ["market", "line"], CRVP: ["market", "bands"],
  AGEX: ["company", "table"], FXFIX: ["macro", "matrix"], BDXY: ["macro", "line"], XNDF: ["macro", "table"],
  RFR: ["macro", "table"], BTMM: ["macro", "table"], ILBE: ["macro", "curve"], FWCM: ["macro", "heat"], GC3D: ["macro", "heat"],
  ICVS: ["macro", "curve"], COC: ["macro", "table"], HZ1: ["macro", "heat"], ASW: ["macro", "table"], PDH1: ["macro", "table"],
  YLDH: ["macro", "line"], SOVM: ["macro", "table"], WIR: ["macro", "table"], DLIB: ["macro", "table"],
  REITP: ["company", "table"], REITBR: ["market", "bars"], REITUS: ["market", "bars"],
  CBRT: ["macro", "table"], ECB: ["macro", "big"], BOE: ["macro", "big"], BOC: ["macro", "big"], RBA: ["macro", "big"], BOJ: ["macro", "big"], PBOC: ["macro", "big"], SNB: ["macro", "big"],
  CBR: ["macro", "big"], RBI: ["macro", "big"], FOMS: ["macro", "doc"], FCI: ["macro", "line"], CLI: ["macro", "table"],
  IFMO: ["macro", "table"], COUN: ["macro", "grid"], EMRV: ["macro", "table"], WFII: ["macro", "bars"],
  EQRP: ["macro", "table"], SURV: ["macro", "table"], CPFC: ["macro", "table"],
  NRGP: ["market", "table"], CRKS: ["market", "line"], CARC: ["market", "line"],
  EIU: ["macro", "grid"], NRGB: ["market", "table"], PICK: ["macro", "table"],
  WS: ["macro", "heat"], OIS: ["macro", "table"], NSV: ["macro", "heat"], VCUB: ["macro", "heat"], BBAM: ["macro", "table"], BBTI: ["macro", "table"],
  EMMR: ["macro", "table"], SWIL: ["macro", "curve"], ILBI: ["macro", "table"], IRDD: ["macro", "table"], WBF: ["macro", "table"], HG: ["macro", "table"],
  RATC: ["macro", "list"], RATT: ["macro", "matrix"], SRSK: ["macro", "table"], WCDM: ["macro", "table"],
  FICM: ["macro", "table"], WB: ["macro", "table"], WBIX: ["macro", "table"], WEIF: ["market", "table"], EMKT: ["market", "table"],
  MRV: ["macro", "table"], EMEQ: ["market", "table"], PMI: ["macro", "table"], OECD: ["macro", "grid"],
  BYFC: ["macro", "curve"], ISLM: ["market", "table"], BBT: ["macro", "curve"], DDISH: ["company", "line"],
  SDIR: ["macro", "list"],
  CTOP: ["news", "news"], ETOP: ["news", "news"], PGEO: ["company", "bars"], CRR: ["market", "heat"], FMV: ["market", "bars"],
  CPLY: ["market", "doc"], BBAR: ["news", "list"], IHC: ["company", "table"], TECH: ["charts", "table"], STDY: ["charts", "doc"],
  PDF: ["tools", "list"],
  FIXI: ["macro", "matrix"], BFIX: ["macro", "line"], XCCY: ["macro", "table"], FXFA: ["macro", "table"], EFP: ["macro", "table"],
  OTC: ["macro", "table"], XECR: ["macro", "table"], XDF: ["macro", "table"], XODF: ["macro", "table"],
  OAS1: ["macro", "table"], FIBC: ["macro", "table"], PXAM: ["macro", "table"], BLRV: ["macro", "table"], TED: ["macro", "table"],
  SS: ["macro", "curve"], MSM: ["macro", "table"], MOSB: ["macro", "table"], SND: ["macro", "table"], NIM: ["macro", "table"],
  STGO: ["macro", "table"], CDRA: ["macro", "table"], SPLY: ["macro", "table"], SMUN: ["macro", "table"], MNPL: ["macro", "table"],
  VOLT: ["market","line"], FLSW: ["market","table"], ICE: ["market","table"], EMNA: ["macro","table"], EMIT: ["macro","table"], ESG: ["company","doc"], PVMO: ["macro","line"], NEFW: ["macro","doc"],
  CRUD: ["market", "table"], NATG: ["market", "table"], EGAS: ["market", "line"], BTU: ["market", "bars"], COAL: ["market", "line"], RVP: ["market", "bands"],
  OIL: ["market", "grid"], NRG: ["market", "grid"], NRGF: ["market", "curve"], NRGS: ["market", "curve"], CLOP: ["market", "curve"], SWPP: ["market", "table"], CMBQ: ["market", "quotes"],
  APIS: ["macro", "bands"], LNG: ["macro", "table"], BURN: ["macro", "bars"], ENST: ["macro", "table"], FDM: ["macro", "table"], RIG: ["macro", "line"], CPF: ["macro", "table"], ENRG: ["news", "news"],
  DOE: ["macro", "bands"], REFO: ["macro", "bands"], NRGZ: ["macro", "bands"], ECO10: ["macro", "calendar"],
  ELXN: ["market", "line"], SPRK: ["market", "table"], UOUT: ["market", "area"], LCOE: ["macro", "line"], ISO: ["market", "table"],
  CARX: ["macro", "line"], EMIS: ["macro", "table"], CDM: ["macro", "bars"], OPEC: ["macro", "line"], BIOM: ["macro", "line"],
  STORM: ["macro", "map"], GCAS: ["macro", "map"], UNTC: ["tools", "table"],
  LAB: ["quant", "matrix"],
  // Mercado: monitors, movers, listed instruments, commodities
  W: ["market", "table"], WLIB: ["market", "list"], WSL: ["market", "list"], MKT: ["market", "grid"], GICS: ["market", "bars"],
  MOST: ["market", "bars"], WEI: ["market", "table"], MMAP: ["market", "tree"], IMAP: ["market", "tree"], GMM: ["market", "heat"],
  BRDTH: ["market", "area"], CRYPTO: ["market", "list"], PERP: ["market", "quotes"], DOM: ["market", "bars"], TAS: ["market", "list"], MT5: ["market", "quotes"],
  PRED: ["market", "bars"], DEFI: ["market", "bars"], GLCO: ["market", "heat"], COMM: ["market", "list"], CT: ["market", "table"],
  CCRV: ["market", "curve"], CFVL: ["market", "bands"], LINE: ["market", "map"], DSET: ["market", "table"], CFTC: ["market", "gauge"],
  COTR: ["market", "bars"], FUT: ["market", "curve"], FUTOPT: ["market", "table"], OPT: ["market", "table"], OPTA: ["market", "bars"], OPTUS: ["market", "table"],
  OSTR: ["market", "line"], VXC: ["market", "curve"], FII: ["market", "big"], FIIS: ["market", "list"], FIIM: ["market", "table"],
  FUND: ["market", "big"], FUNDS: ["market", "list"], FFLOW: ["market", "bars"], MEMB: ["market", "donut"], HP: ["market", "table"],
  COT: ["market", "quotes"], CIX: ["market", "line"], HOME: ["market", "grid"],
  // Gráficos
  GIP: ["charts", "bars"], GIPS: ["charts", "bars"], GIPW: ["charts", "bars"],
  CHART: ["charts", "candles"], G: ["charts", "grid"], GPC: ["charts", "candles"], GPO: ["charts", "bars"], HS: ["charts", "bars"], MAE: ["charts", "bands"], GPTR: ["charts", "candles"],
  SERIES: ["charts", "line"], CGRID: ["charts", "grid"], GD: ["charts", "area"],
  SEAS: ["charts", "bars"], TRA: ["charts", "line"], FQ: ["charts", "big"],
  // Empresa: fundamentals, filings, holders, valuation
  DESC: ["company", "doc"], FIN: ["company", "table"], DIV: ["company", "bars"], DOCS: ["company", "doc"], COMP: ["company", "table"], RV: ["company", "table"],
  EST: ["company", "bars"], EE: ["company", "bars"], EEG: ["company", "line"], EM: ["company", "matrix"], ANR: ["company", "bars"],
  MODL: ["company", "table"], ERN: ["company", "calendar"], ERNM: ["company", "cone"], INS: ["company", "list"], HDS: ["company", "donut"],
  HDSI: ["company", "donut"], FHLD: ["company", "list"], FHLDU: ["company", "list"], WACC: ["company", "big"], DCF: ["company", "waterfall"], DCFMC: ["company", "hist"], DDM: ["company", "waterfall"], PEBD: ["company", "bands"], PFP: ["charts", "grid"], MRGC: ["company", "table"], KPI: ["company", "table"], GUID: ["company", "cone"], COV: ["company", "gauge"], LITI: ["company", "list"], IFS: ["company", "table"], HSN: ["charts", "line"], HSP: ["charts", "line"], SGP: ["charts", "bands"], RVC: ["company", "scatter"], RVH: ["company", "hist"], MGF: ["company", "line"], LTEC: ["charts", "candles"], NI: ["news", "list"], MCN: ["news", "list"], TNI: ["news", "news"], STNI: ["news", "list"], MNI: ["news", "bars"], READ: ["news", "list"], NRR: ["news", "bars"], NZPD: ["news", "doc"], NSEH: ["news", "clock"], TTS: ["news", "chat"], GPMR: ["charts", "candles"], IGOC: ["charts", "candles"], IGPF: ["charts", "candles"], IPTS: ["charts", "candles"], ITAS: ["charts", "candles"], PTPS: ["charts", "candles"], WLPR: ["charts", "candles"], KAOS: ["quant", "volhist"], HSE: ["charts", "line"], SGIP: ["charts", "bands"], ISGP: ["charts", "line"], VAT: ["charts", "bars"], VBAR: ["charts", "bars"], GEDU: ["charts", "doc"], TDEF: ["charts", "doc"], GFLD: ["company", "bands"], MGR: ["company", "bands"], GR: ["charts", "line"], GRET: ["charts", "line"], IRR: ["market", "bars"], SKEW: ["quant", "curve"], VCMP: ["quant", "bands"], MCCL: ["market", "area"],
  FFLD: ["company", "bands"], SCORE: ["company", "gauge"], RELS: ["company", "tree"], SI: ["company", "area"], SCREEN: ["company", "table"],
  GEQS: ["company", "table"], XSCR: ["company", "table"], DVDCAL: ["company", "calendar"], RATG: ["company", "list"], MNA: ["company", "list"],
  TEAR: ["company", "doc"], CACS: ["company", "calendar"], MGMT: ["company", "people"], FH: ["company", "table"], SETOR: ["company", "bars"], TRNS: ["company", "doc"], THEMIS: ["company", "gauge"], SKPI: ["company", "bars"], ALTD: ["company", "line"],
  IDS: ["company", "tree"], CNPJ: ["company", "table"], GOVC: ["company", "list"], CO2: ["company", "bars"],  // DG-4
  SPLC: ["company", "tree"],  // supply chain map
  SEGM: ["company", "bars"], OWNN: ["company", "tree"], FDMT: ["company", "table"],  // brapi v2 company data (companyv2.ts)
  // Quant: statistics, factor research, back-tests
  BETA: ["quant", "scatter"], CORR: ["quant", "matrix"], REG: ["quant", "scatter"], STAT: ["quant", "table"], SDIAG: ["quant", "volhist"],
  HRH: ["quant", "hist"], FACT: ["quant", "line"], BENCH: ["quant", "bars"], NEFIN: ["quant", "line"], BTST: ["quant", "area"], BT: ["quant", "area"],
  PORTOPT: ["quant", "scatter"], EVTS: ["quant", "bands"], OBT: ["quant", "hist"], HIVG: ["quant", "bands"], NB: ["quant", "code"], BQNT: ["quant", "code"], BQAP: ["quant", "list"],
  ALGO: ["quant", "code"], FCST: ["quant", "cone"], TSCR: ["quant", "table"], GARCH: ["quant", "volhist"], VOLS: ["quant", "phase"],
  REGM: ["quant", "regime"], VCON: ["quant", "cone"], RMAP: ["quant", "lanes"], RRG: ["quant", "quadrant"], CORM: ["quant", "matrix"],
  ANOM: ["quant", "table"], DRAW: ["quant", "gauge"], PAIR: ["quant", "bands"], HYPO: ["quant", "hist"], RBT: ["quant", "area"],
  IVS: ["quant", "heat"], DVOL: ["quant", "bands"], FCTR: ["quant", "line"], FAMA: ["quant", "line"], REIA: ["quant", "bands"], PLUTO: ["quant", "list"],
  // Risco e Carteira
  PORT: ["risk", "donut"], ALOC: ["risk", "donut"], LEDGER: ["risk", "list"], PERF: ["risk", "area"], RISK: ["risk", "gauge"], ATTR: ["risk", "waterfall"],
  EXPO: ["risk", "bars"], FRSK: ["risk", "bars"], SCEN: ["risk", "waterfall"], TEV: ["risk", "gauge"], POPT: ["risk", "scatter"], ATTD: ["risk", "bars"], VTGT: ["risk", "bars"], TESE: ["risk", "doc"], DECI: ["risk", "list"],
  // RMS research management (docs/rms.md)
  RMS: ["company", "doc"], RMSI: ["company", "table"], RMST: ["company", "doc"], NOTE: ["company", "doc"], UDF: ["company", "list"],
  PLAN: ["risk", "area"], ERA: ["risk", "donut"], ARGOS: ["risk", "gauge"],
  // Juros, câmbio e macro
  MACRO: ["macro", "line"], CURVE: ["macro", "curve"], YIELDS: ["macro", "bars"], FOCUS: ["macro", "line"], ECON: ["macro", "table"],
  CAL: ["macro", "calendar"], CALC: ["macro", "code"], WIRP: ["macro", "bars"], SWAP: ["macro", "curve"], CENB: ["macro", "big"],
  VINT: ["macro", "bands"], BOND: ["macro", "curve"], TD: ["macro", "curve"], DEB: ["macro", "table"], SRCH: ["macro", "table"], COMB: ["macro", "table"], AUCT: ["macro", "table"],
  CYCL: ["macro", "quadrant"], INFL: ["macro", "heat"], SURP: ["macro", "bars"], NOWC: ["macro", "line"], TERMP: ["macro", "curve"],
  CRED: ["macro", "bars"], CRPR: ["macro", "list"], USD: ["macro", "line"], LIQ: ["macro", "area"], FLOW: ["macro", "bars"],
  CROSS: ["macro", "matrix"], FXIP: ["macro", "grid"], FXFC: ["macro", "table"], FXFM: ["macro", "cone"], FRD: ["macro", "table"],
  BRMFX: ["macro", "table"],
  WMA: ["macro", "bars"], ECFC: ["macro", "table"], ECTR: ["macro", "lanes"], ECST: ["macro", "tree"], BECO: ["macro", "grid"],
  FEDS: ["macro", "bars"],
  ALLQ: ["macro", "quotes"], FXCA: ["macro", "big"], WCR: ["macro", "table"], DMMV: ["macro", "bars"], OVML: ["macro", "line"],
  SDRV: ["macro", "bars"], BNEF: ["macro", "bars"], ALT: ["macro", "line"], SMF: ["macro", "heat"], ATLAS: ["macro", "tree"], MAPS: ["macro", "map"],
  // Notícias e IA (and alternative data)
  NEWS: ["news", "news"], TOP: ["news", "news"], FIRS: ["news", "news"], CN: ["news", "news"], BI: ["news", "doc"], DS: ["news", "doc"],
  DOCV: ["news", "doc"], NSE: ["news", "doc"], SEAR: ["news", "chat"], NSIG: ["news", "gauge"], NTRD: ["news", "gauge"], BRIEF: ["news", "doc"], AIOD: ["news", "doc"], ATTN: ["news", "area"], TV: ["news", "big"], ALRT: ["news", "news"],
  SALT: ["news", "gauge"], WATCH: ["news", "gauge"], IB: ["news", "chat"], ASK: ["news", "chat"], ASKV: ["news", "line"], AIP: ["news", "grid"],
  RPT: ["news", "doc"], HERMES: ["news", "doc"], CLIO: ["news", "doc"], GAIA: ["news", "doc"], PHEME: ["news", "gauge"], MNEME: ["news", "bands"],
  ATHENA: ["news", "chat"], DELPHI: ["news", "chat"], AIR: ["news", "map"], SHIP: ["news", "map"], KRNS: ["news", "map"],
  REGS: ["news", "news"],
  // Ferramentas / Sistema
  HELP: ["tools", "doc"], LAST: ["tools", "list"], FAV: ["tools", "list"], RTN: ["tools", "list"], LP: ["tools", "grid"],
  IMPORT: ["tools", "code"], FONTS: ["tools", "doc"], STATUS: ["tools", "gauge"], PTIM: ["tools", "gauge"], SOURCES: ["tools", "list"], USERS: ["tools", "people"], TSDB: ["tools", "gauge"],
  FLDS: ["tools", "table"], BFLD: ["tools", "table"], TKRS: ["company", "list"], XL: ["tools", "grid"], QL: ["tools", "code"], SNAP: ["tools", "doc"], APIDOC: ["tools", "code"],
  MCP: ["tools", "code"], CLOCK: ["tools", "clock"],
  BANKS: ["company", "table"], FEDM: ["macro", "table"], TRACE: ["macro", "table"],
  // DG-7: QuantLib pricers (pricing pack) and pdfplumber extractions (pdf pack)
  YASQ: ["macro", "curve"], CDSW: ["macro", "table"], SWPM: ["macro", "table"], OVMX: ["macro", "line"],
  DDIS: ["company", "bars"], TBLX: ["tools", "table"],
  // brapi v2 funds / ETFs: look-through, holdings, fund money by company, index composition, fund screener
  LOOK: ["risk", "tree"], FCOMP: ["market", "tree"], CROWD: ["market", "bars"], ICOMP: ["market", "donut"], FSCR: ["market", "table"],
};

/** The category of a function ("tools" for one without a mapping). */
export const catOf = (fn: string): Cat => FN_CATS[fn]?.[0] ?? "tools";
export const picOf = (fn: string): Pic => FN_CATS[fn]?.[1] ?? "table";
export const catLabel = (c: Cat): [string, string] => { const x = CATS.find(([k]) => k === c)!; return [x[1], x[2]]; };

/** Screens of one family, closer to each other than the rest of their category. */
export const FN_FAMILY: readonly (readonly string[])[] = [
  ["RMS", "RMSI", "RMST", "NOTE", "UDF", "TESE", "DS"],
  ["FXIP", "FXFC", "FXFM", "FRD", "ALLQ", "FXCA", "WCR", "DMMV", "OVML", "CRPR", "CROSS", "USD", "SDRV", "FXFIX", "BDXY", "XNDF", "FIXI", "BFIX", "XCCY", "FXFA", "EFP", "OTC", "XECR", "XDF", "XODF"],
  ["COMM", "CT", "CCRV", "CFVL", "LINE", "DSET", "GLCO", "CFTC", "COTR", "FUT", "BNEF", "FUTOPT"],
  ["BI", "BNEF", "DS", "DOCV", "TOP", "FIRS", "NSE"], ["TOP", "FIRS", "BRIEF", "NEWS", "BI", "NSIG", "NTRD", "ATTN", "AIOD", "DS", "TV"],
  ["W", "WLIB", "WSL", "CGRID", "COT", "MOST"], ["WEI", "MOST", "IMAP", "MMAP", "GMM", "GICS", "MKT", "BRDTH"],
  ["SDRV", "SWAP", "CURVE", "AUCT", "CRED", "DEB", "SRCH", "COMB"], ["CAL", "ECON", "FOCUS", "SURP", "NOWC", "INFL"],
  ["FEDS", "CENB", "WIRP", "CAL", "BECO"], ["BECO", "ECFC", "WMA", "ECTR", "ECST", "FEDS", "CAL", "ECON", "SURP"],
  ["PORT", "ALOC", "PERF", "RISK", "TEV", "ATTR", "ATTD", "EXPO", "FRSK", "SCEN", "POPT", "LEDGER"], ["PERP", "DOM", "TAS", "MT5", "CRYPTO", "DEFI", "PRED", "DVOL"],
  ["OPTUS", "VXC", "OPT", "OPTA", "OSTR", "IVS", "DVOL"], ["XSCR", "GEQS", "SCREEN", "TSCR", "DELPHI"],
  ["FII", "FIIS", "FIIM", "REITP", "REITBR", "REITUS"], ["RFR", "BTMM", "FWCM", "GC3D", "ICVS", "ILBE", "WS", "OIS", "NSV", "VCUB", "BBAM", "BBTI", "EMMR", "SWIL", "ILBI"], ["COC", "HZ1", "ASW", "PDH1", "YLDH"],
  ["OAS1", "FIBC", "PXAM", "BLRV", "TED", "SS", "MSM", "MOSB", "SND", "NIM", "STGO", "CDRA", "SPLY", "SMUN", "MNPL"], ["SOVM", "WIR", "DLIB", "IRDD", "WBF", "HG"], ["CHART", "GIP", "GIPS", "GIPW", "G", "GPC", "GPO", "HS", "HSN", "HSP", "SGP", "GPTR", "MAE", "IGOC", "IGPF", "IPTS", "ITAS", "PTPS", "WLPR", "HSE", "SGIP", "ISGP", "VAT", "VBAR", "GEDU", "TDEF", "CGRID", "SEAS", "HP", "GD"], ["EE", "EEG", "EM", "EST", "ANR", "MODL", "ERN"], ["IB", "ALRT", "SALT", "NEWS"],
  ["IDS", "CNPJ", "RELS", "MGMT", "HDS", "GOVC", "CO2", "SPLC", "MAPS"],
  ["BT", "RBT", "BTST", "HYPO", "PORTOPT", "VTGT"],
  ["YASQ", "BOND", "SWPM", "SWAP", "CDSW", "CRED", "DEB"], ["OVMX", "OVML"], ["DDIS", "RATG", "DOCS", "TBLX"],
  ["REGS", "TOP", "BI", "CENB", "CAL", "DOCV", "ALRT"],
  ["ALTD", "SMF", "ALT", "SKPI", "EE", "NOWC"],
];

/** The functions closest to `fn`: its family, then its category (the ones drawn like it first). */
export function relatedCodes(fn: string): string[] {
  const family = FN_FAMILY.find((x) => x.includes(fn)) ?? [];
  return [...new Set([...family.filter((x) => x !== fn), ...sameCategory(fn)])];
}

/** The functions of `fn`'s category, the ones drawn like it first, without `fn` itself. */
export function sameCategory(fn: string): string[] {
  const cat = FN_CATS[fn]?.[0];
  if (!cat) return [];
  const pic = picOf(fn);
  const list = Object.keys(FN_CATS).filter((k) => k !== fn && FN_CATS[k][0] === cat);
  return [...list.filter((k) => FN_CATS[k][1] === pic), ...list.filter((k) => FN_CATS[k][1] !== pic)];
}
