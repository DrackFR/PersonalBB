"""Commodity product catalogue behind COMM, CT, CCRV and CFVL: the roots with listed month contracts and their specs, the
spreads computed from real legs, and how a contract of the CFTC report (commodity futures list) is classified.

Pure data and pure functions (no network, no store). Contract specs (size, tick, settlement, roll rule) are the public
rulebook terms of each exchange, written by hand; prices, months and expiries come from the sources at run time.

Root fields: src yahoo | ice | b3; sfx (Yahoo exchange suffix); cyc (listed month letters) and yrs (how far to look);
conv: "nearby" (a day is priced by the first contract that has not expired) or "month" (a day is priced by the contract of
its own delivery month: gas); gap: how many months ahead of a day its nearby contract may deliver (thin far strips leave a
hole instead of a value); roll: expiry rule used only when the source gives no date (ICE, or Yahoo without its session).
"""

import re
from datetime import date, timedelta

ALL = "FGHJKMNQUVXZ"

CLASSES = {  # class -> (pt, en, parent)
    "ENERGY": ("Energia", "Energy", None), "CRUDE": ("Petróleo", "Oil", "ENERGY"),
    "PRODUCTS": ("Derivados de petróleo", "Refined Products", "ENERGY"), "GAS": ("Gás natural", "Natural Gas", "ENERGY"),
    "NGL": ("Líquidos de gás (GLP)", "Natural Gas Liquids", "ENERGY"), "POWER": ("Energia elétrica", "Electricity", "ENERGY"),
    "BIOFUEL": ("Biocombustíveis", "Biofuels", "ENERGY"),
    "AGRI": ("Agricultura", "Agriculture", None), "GRAINS": ("Grãos", "Grains", "AGRI"),
    "OILSEEDS": ("Oleaginosas", "Oilseeds", "AGRI"), "SOFTS": ("Softs", "Softs", "AGRI"),
    "LIVESTOCK": ("Pecuária", "Livestock", "AGRI"), "DAIRY": ("Laticínios", "Dairy", "AGRI"),
    "FIBER": ("Fibras", "Fibers", "AGRI"), "FOREST": ("Produtos florestais", "Forest Products", "AGRI"),
    "METALS": ("Metais e minerais", "Metals, Minerals & Mining", None), "PRECIOUS": ("Metais preciosos", "Precious Metals", "METALS"),
    "BASE": ("Metais básicos", "Base Metals", "METALS"), "FERROUS": ("Aço", "Steel & Ferrous", "METALS"),
    "BATTERY": ("Metais de bateria", "Battery Metals", "METALS"),
    "ENV": ("Meio ambiente", "Environment", None), "CARBON": ("Carbono", "Carbon Allowances", "ENV"),
    "REC": ("Certificados de energia renovável", "Renewable Energy Certificates", "ENV"), "RIN": ("RINs / LCFS", "RINs / Fuel Credits", "ENV"),
    "CHEM": ("Químicos", "Chemicals", None), "INDEX": ("Índices de commodities", "Commodity Indices", None),
}
TYPES = {"OUTRIGHT": ("Simples", "Outright"), "SPREAD": ("Spread", "Spread")}
SPREADS = {"PRODUCT": ("Diferencial de produto", "Product Differential"), "LOCATION": ("Diferencial de local", "Location Differential"),
           "CALENDAR": ("Entre vencimentos", "Calendar"), "RATIO": ("Razão", "Ratio")}
LOCS = {  # location -> (pt, en, parent)
    "NA": ("América do Norte", "North America", None), "US": ("Estados Unidos", "United States of America", "NA"),
    "CAN": ("Canadá", "Canada", "NA"), "EU": ("Europa", "Europe", None), "NWE": ("Noroeste da Europa", "North West Europe", "EU"),
    "NL": ("Países Baixos", "Netherlands", "EU"), "SEA": ("Mar do Norte", "North Sea", "EU"), "EUU": ("União Europeia", "European Union", "EU"),
    "AS": ("Ásia", "Asia", None), "FE": ("Extremo Oriente", "Far East", "AS"), "MY": ("Malásia", "Malaysia", "AS"),
    "ME": ("Oriente Médio", "Middle East", None), "SAU": ("Arábia Saudita", "Saudi Arabia", "ME"),
    "SA": ("América do Sul", "South America", None), "BR": ("Brasil", "Brazil", "SA"), "GL": ("Global", "Global", None),
}
SOURCES = {  # source -> (pt, en, parent)
    "EXCH": ("Bolsa", "Exchange", None), "NYMEX": ("NYMEX", "NYMEX", "EXCH"), "COMEX": ("COMEX", "COMEX", "EXCH"),
    "CBOT": ("CBOT", "CBOT", "EXCH"), "CME": ("CME", "CME", "EXCH"), "ICEUS": ("ICE Futures U.S.", "ICE Futures U.S.", "EXCH"),
    "ICEEU": ("ICE Futures Europe", "ICE Futures Europe", "EXCH"), "ICENDEX": ("ICE Endex", "ICE Endex", "EXCH"),
    "ICEE": ("ICE Futures Energy Div.", "ICE Futures Energy Div.", "EXCH"), "NODAL": ("Nodal Exchange", "Nodal Exchange", "EXCH"),
    "MIAX": ("MIAX Futures Exchange", "MIAX Futures Exchange", "EXCH"), "COINB": ("Coinbase Derivatives", "Coinbase Derivatives", "EXCH"),
    "B3": ("B3", "B3", "EXCH"), "PBB": ("PersonalBB", "PersonalBB", None),
    "CALC": ("Calculado das pernas", "Computed from legs", "PBB"),
}


def _y(root, sfx, cyc, yrs, pt, en, cls, ex, loc, unit, cur, size, tick, settle, *, conv="nearby", gap=2, roll=None, cot=None,
       alias=(), alt=""):
    return {"root": root, "src": "yahoo", "sfx": sfx, "cyc": cyc, "yrs": yrs, "pt": pt, "en": en, "cls": cls, "ex": ex, "loc": loc,
            "unit": unit, "cur": cur, "size": size, "tick": tick, "settle": settle, "conv": conv, "gap": gap, "roll": roll,
            "cot": cot, "alias": tuple(alias), "front": f"{root}=F", "words": alt}


def _i(root, pid, hub, pt, en, cls, ex, loc, unit, cur, size, tick, settle, *, conv="nearby", gap=2, roll=None, cot=None, alias=(),
       alt=""):
    return {"root": root, "src": "ice", "pid": pid, "hub": hub, "pt": pt, "en": en, "cls": cls, "ex": ex, "loc": loc, "unit": unit,
            "cur": cur, "size": size, "tick": tick, "settle": settle, "conv": conv, "gap": gap, "roll": roll, "cot": cot,
            "alias": tuple(alias), "front": None, "words": alt}


def _b(root, pt, en, cls, unit, cur, size, alias=(), rate=False):
    return {"root": root, "src": "b3", "pt": pt, "en": en, "cls": cls, "ex": "B3", "loc": "BR", "unit": unit, "cur": cur,
            "size": size, "tick": None, "settle": None, "conv": "nearby", "gap": 4, "roll": None, "cot": None,
            "alias": tuple(alias), "front": None, "rate": rate, "words": ""}


PHYS, CASH = "physical", "cash"
_SPECS = [
    _y("CL", "NYM", ALL, 10, "Petróleo WTI, futuro", "US Crude WTI Future", "CRUDE", "NYMEX", "US", "USD/bbl", "USD", "1,000 bbl", 0.01, PHYS,
       roll="cl", cot="067651", alias=("WTI", "CL1", "OIL"), alt="crude petroleo"),
    _y("BZ", "NYM", ALL, 7, "Petróleo Brent, futuro (NYMEX, último dia)", "European Crude Brent Future (NYMEX last day)", "CRUDE", "NYMEX", "SEA",
       "USD/bbl", "USD", "1,000 bbl", 0.01, CASH, roll="bz", gap=3, cot="06765T", alias=("BRENT", "CO1", "CO"), alt="crude petroleo"),
    _i("B", 254, 403, "Petróleo Brent, futuro (ICE)", "European Crude Brent Future (ICE)", "CRUDE", "ICEEU", "SEA", "USD/bbl", "USD", "1,000 bbl",
       0.01, CASH, roll="bz", gap=3, alias=("ICEBRENT",), alt="crude petroleo"),
    _i("T", 425, 619, "Petróleo WTI, futuro (ICE)", "US Crude WTI Future (ICE)", "CRUDE", "ICEEU", "US", "USD/bbl", "USD", "1,000 bbl", 0.01, CASH,
       roll="cl", cot="067411", alias=("ICEWTI",), alt="crude petroleo"),
    _y("RB", "NYM", ALL, 4, "Gasolina RBOB, futuro", "US Gasoline RBOB Future", "PRODUCTS", "NYMEX", "US", "USD/gal", "USD", "42,000 gal", 0.0001, PHYS,
       roll="mend", cot="111659", alias=("RBOB", "XB", "XB1"), alt="gasoline"),
    _y("HO", "NYM", ALL, 4, "Óleo de aquecimento / diesel ULSD, futuro", "US NY Harbor ULSD (Heating Oil) Future", "PRODUCTS", "NYMEX", "US", "USD/gal",
       "USD", "42,000 gal", 0.0001, PHYS, roll="mend", cot="022651", alias=("ULSD", "HO1"), alt="heating oil diesel"),
    _i("G", 5817, 9373, "Gasóleo de baixo enxofre, futuro (ICE)", "European Low Sulphur Gasoil Future", "PRODUCTS", "ICEEU", "NWE", "USD/t", "USD",
       "100 t", 0.25, PHYS, roll="gasoil", gap=1, alias=("GASOIL", "QS", "QS1"), alt="gasoil diesel"),
    _y("NG", "NYM", ALL, 10, "Gás natural Henry Hub, futuro", "US Natural Gas Henry Hub Future", "GAS", "NYMEX", "US", "USD/MMBtu", "USD",
       "10,000 MMBtu", 0.001, PHYS, conv="month", roll="ng", cot="023651", alias=("NG1", "HENRYHUB", "HH"), alt="natural gas"),
    _i("TTF", 4331, 7979, "Gás natural TTF (Países Baixos), futuro", "Netherlands Natural Gas TTF Future", "GAS", "ICENDEX", "NL", "EUR/MWh", "EUR",
       "1 MW × h", 0.005, PHYS, conv="month", roll="ttf", alias=("TTF1", "TFM"), alt="natural gas"),
    _i("EUA", 390, 564, "Permissões de carbono da UE (EUA), futuro", "EU Carbon Allowance EUA Future", "CARBON", "ICENDEX", "EUU", "EUR/t CO2",
       "EUR", "1,000 t", 0.01, PHYS, gap=12, roll="eua", alias=("CARBON", "MO1"), alt="carbon emissions co2"),
    _y("GC", "CMX", ALL, 4, "Ouro, futuro", "Gold Future", "PRECIOUS", "COMEX", "US", "USD/t oz", "USD", "100 t oz", 0.1, PHYS, roll="m3", cot="088691",
       alias=("GOLD", "GC1", "OURO")),
    _y("SI", "CMX", ALL, 4, "Prata, futuro", "Silver Future", "PRECIOUS", "COMEX", "US", "USD/t oz", "USD", "5,000 t oz", 0.005, PHYS, roll="m3",
       cot="084691", alias=("SILVER", "SI1", "PRATA")),
    _y("PL", "NYM", ALL, 2, "Platina, futuro", "Platinum Future", "PRECIOUS", "NYMEX", "US", "USD/t oz", "USD", "50 t oz", 0.1, PHYS, roll="m3", gap=3,
       cot="076651", alias=("PLATINUM",)),
    _y("PA", "NYM", ALL, 2, "Paládio, futuro", "Palladium Future", "PRECIOUS", "NYMEX", "US", "USD/t oz", "USD", "100 t oz", 0.5, PHYS, roll="m3", gap=3,
       cot="075651", alias=("PALLADIUM",)),
    _y("HG", "CMX", ALL, 3, "Cobre USD/lb, futuro", "Copper USD/lb Future", "BASE", "COMEX", "US", "USD/lb", "USD", "25,000 lb", 0.0005, PHYS, roll="m3",
       cot="085692", alias=("COPPER", "HG1", "COBRE")),
    _y("ALI", "CMX", ALL, 2, "Alumínio, futuro", "Aluminum Future", "BASE", "COMEX", "US", "USD/t", "USD", "25 t", 0.25, PHYS, roll="m3",
       alias=("ALUMINUM",)),
    _y("HRC", "CMX", ALL, 2, "Bobina de aço a quente EUA (CRU), futuro", "US Midwest Hot-Rolled Coil Steel (CRU) Future", "FERROUS", "COMEX", "US",
       "USD/short ton", "USD", "20 short tons", 1.0, CASH, roll="mend", cot="192651", alias=("STEEL",)),
    _y("ZC", "CBT", "HKNUZ", 3, "Milho, futuro", "Corn Future", "GRAINS", "CBOT", "US", "US¢/bu", "USX", "5,000 bu", 0.25, PHYS, roll="cbot", gap=4,
       cot="002602", alias=("CORN", "C1", "MILHO")),
    _y("ZW", "CBT", "HKNUZ", 3, "Trigo SRW, futuro", "Wheat SRW Future", "GRAINS", "CBOT", "US", "US¢/bu", "USX", "5,000 bu", 0.25, PHYS, roll="cbot", gap=4,
       cot="001602", alias=("WHEAT", "W1", "TRIGO")),
    _y("KE", "CBT", "HKNUZ", 3, "Trigo HRW, futuro", "Wheat HRW Future", "GRAINS", "CBOT", "US", "US¢/bu", "USX", "5,000 bu", 0.25, PHYS, roll="cbot", gap=4,
       cot="001612"),
    _y("ZO", "CBT", "HKNUZ", 3, "Aveia, futuro", "Oat Future", "GRAINS", "CBOT", "US", "US¢/bu", "USX", "5,000 bu", 0.25, PHYS, roll="cbot", gap=4,
       cot="004603"),
    _y("ZR", "CBT", "FHKNUX", 2, "Arroz, futuro", "Rough Rice Future", "GRAINS", "CBOT", "US", "USD/cwt", "USD", "2,000 cwt", 0.005, PHYS, roll="cbot", gap=4,
       cot="039601"),
    _y("ZS", "CBT", "FHKNQUX", 4, "Soja, futuro", "Soybean Future", "OILSEEDS", "CBOT", "US", "US¢/bu", "USX", "5,000 bu", 0.25, PHYS, roll="cbot", gap=4,
       cot="005602", alias=("SOYBEANS", "S1", "SOJA")),
    _y("ZM", "CBT", "FHKNQUVZ", 3, "Farelo de soja, futuro", "Soybean Meal Future", "OILSEEDS", "CBOT", "US", "USD/short ton", "USD", "100 short tons",
       0.1, PHYS, roll="cbot", gap=4, cot="026603", alias=("MEAL",)),
    _y("ZL", "CBT", "FHKNQUVZ", 3, "Óleo de soja, futuro", "Soybean Oil Future", "OILSEEDS", "CBOT", "US", "US¢/lb", "USX", "60,000 lb", 0.01, PHYS, roll="cbot",
       gap=4, cot="007601", alias=("SOYOIL",)),
    _y("KC", "NYB", "HKNUZ", 3, "Café arábica C, futuro", "Coffee C Arabica Future", "SOFTS", "ICEUS", "GL", "US¢/lb", "USX", "37,500 lb", 0.05, PHYS,
       roll="m8", gap=4, cot="083731", alias=("COFFEE", "KC1", "CAFE")),
    _y("SB", "NYB", "HKNV", 3, "Açúcar nº 11, futuro", "Sugar No. 11 Future", "SOFTS", "ICEUS", "GL", "US¢/lb", "USX", "112,000 lb", 0.01, PHYS, roll="mend",
       gap=6, cot="080732", alias=("SUGAR", "SB1")),
    _y("CC", "NYB", "HKNUZ", 3, "Cacau, futuro", "Cocoa Future", "SOFTS", "ICEUS", "GL", "USD/t", "USD", "10 t", 1.0, PHYS, roll="m11", gap=4, cot="073732",
       alias=("COCOA", "CC1", "CACAU")),
    _y("CT", "NYB", "HKNVZ", 3, "Algodão nº 2, futuro", "Cotton No. 2 Future", "FIBER", "ICEUS", "GL", "US¢/lb", "USX", "50,000 lb", 0.01, PHYS, roll="m17",
       gap=5, cot="033661", alias=("COTTON", "CT1", "ALGODAO")),
    _y("OJ", "NYB", "FHKNUX", 2, "Suco de laranja (FCOJ-A), futuro", "FCOJ-A Orange Juice Future", "SOFTS", "ICEUS", "GL", "US¢/lb", "USX", "15,000 lb", 0.05,
       PHYS, roll="m14", gap=4, cot="040701", alias=("ORANGE",)),
    _y("LE", "CME", "GJMQVZ", 2, "Boi gordo, futuro", "Live Cattle Future", "LIVESTOCK", "CME", "US", "US¢/lb", "USX", "40,000 lb", 0.025, PHYS, roll="mlast",
       gap=3, cot="057642", alias=("CATTLE", "LC1")),
    _y("GF", "CME", "FHJKQUVX", 2, "Bezerro (feeder cattle), futuro", "Feeder Cattle Future", "LIVESTOCK", "CME", "US", "US¢/lb", "USX", "50,000 lb", 0.025,
       CASH, roll="mlast", gap=3, cot="061641", alias=("FEEDER",)),
    _y("HE", "CME", "GJKMNQVZ", 2, "Suíno magro, futuro", "Lean Hog Future", "LIVESTOCK", "CME", "US", "US¢/lb", "USX", "40,000 lb", 0.025, CASH, roll="b10",
       gap=3, cot="054642", alias=("HOGS",)),
    _y("DC", "CME", ALL, 2, "Leite Classe III, futuro", "Class III Milk Future", "DAIRY", "CME", "US", "USD/cwt", "USD", "200,000 lb", 0.01, CASH, conv="month",
       roll="mend", cot="052641", alias=("MILK",)),
    _y("GDK", "CME", ALL, 2, "Leite Classe IV, futuro", "Class IV Milk Future", "DAIRY", "CME", "US", "USD/cwt", "USD", "200,000 lb", 0.01, CASH, conv="month",
       roll="mend", cot="052644"),
    _y("CB", "CME", ALL, 2, "Manteiga, futuro", "Cash-Settled Butter Future", "DAIRY", "CME", "US", "US¢/lb", "USX", "20,000 lb", 0.025, CASH, conv="month",
       roll="mend", cot="050642"),
    _y("CSC", "CME", ALL, 2, "Queijo, futuro", "Cash-Settled Cheese Future", "DAIRY", "CME", "US", "USD/lb", "USD", "20,000 lb", 0.001, CASH, conv="month",
       roll="mend", cot="063642"),
    _y("GNF", "CME", ALL, 2, "Leite em pó desnatado, futuro", "Nonfat Dry Milk Future", "DAIRY", "CME", "US", "US¢/lb", "USX", "44,000 lb", 0.025, CASH,
       conv="month", roll="mend", cot="052642"),
    _y("LBR", "CME", "FHKNUX", 2, "Madeira, futuro", "Lumber Future", "FOREST", "CME", "US", "USD/mbf", "USD", "27,500 board ft", 0.5, PHYS, roll="cbot", gap=4,
       cot="058644", alias=("LUMBER",)),
    _b("BGI", "Boi gordo B3, futuro", "B3 Live Cattle Future", "LIVESTOCK", "BRL/@ (15 kg)", "BRL", "330 @"),
    _b("CCM", "Milho B3, futuro", "B3 Corn Future", "GRAINS", "BRL/60 kg", "BRL", "450 × 60 kg"),
    _b("SJC", "Soja B3 (mini CME), futuro", "B3 Soybean (CME mini) Future", "OILSEEDS", "USD/60 kg", "USD", "450 × 60 kg"),
    _b("SOY", "Soja FOB Santos, futuro", "Santos FOB Soybean Future", "OILSEEDS", "USD/t", "USD", "136 t"),
    _b("ICF", "Café arábica 4/5 B3, futuro", "B3 Arabica Coffee 4/5 Future", "SOFTS", "USD/60 kg", "USD", "100 × 60 kg"),
    _b("CNL", "Café conilon B3, futuro", "B3 Conilon Coffee Future", "SOFTS", "BRL/60 kg", "BRL", "100 × 60 kg"),
    _b("ETH", "Etanol hidratado B3, futuro", "B3 Hydrous Ethanol Future", "BIOFUEL", "BRL/m³", "BRL", "30 m³"),
]
ROOTS: dict[str, dict] = {s["root"]: s for s in _SPECS}
# B3 financial curves that CCRV also draws (not products of the catalogue).
FINANCIAL: dict[str, dict] = {s["root"]: s for s in (
    _b("DI1", "DI de um dia", "One-Day Interbank Deposit (DI)", "RATES", "% a.a.", "BRL", None, ("DI",), rate=True),
    _b("DOL", "Dólar comercial B3", "B3 US Dollar Future", "FX", "BRL/1.000 USD", "BRL", "50,000 USD", ("USDBRL", "DOLAR")))}
CURVES = {**ROOTS, **FINANCIAL}
# Quoted indices and index futures (Yahoo): id, pt, en, unit
INDICES = [("^SPGSCI", "Índice S&P GSCI", "S&P GSCI Index", "pts"), ("GD=F", "S&P GSCI, futuro", "S&P GSCI Index Future", "pts"),
           ("AW=F", "Índice de commodities Bloomberg, futuro", "Bloomberg Commodity Index Future", "pts")]

_ALIAS = {a: r for r, s in CURVES.items() for a in s["alias"]}


def root_of(raw: str) -> str | None:
    """The root behind what a user may type: 'CL', 'WTI', 'BRENT.CMD', 'CL=F', 'CL_F.YF', 'CLF27.NYM.YF', 'DI1F27'."""
    s = (raw or "").strip().upper()
    s = re.sub(r"\s+(COMDTY|CMDTY|INDEX|CURNCY)$", "", s)
    for end in (".YF", ".CMD", ".FX"):
        s = s.removesuffix(end)
    s = re.sub(r"[=_]F$", "", s)
    s = re.sub(r"\.(NYM|CMX|CBT|NYB|CME)$", "", s)
    if s in CURVES:
        return s
    if s in _ALIAS:
        return _ALIAS[s]
    m = re.match(r"^([A-Z0-9]{1,3})[FGHJKMNQUVXZ]\d{2}$", s)
    return m.group(1) if m and m.group(1) in CURVES else None


# ------------------------------------------------------------------ expiry rules (fallback)

def _bd(d: date) -> bool:
    return d.weekday() < 5 and (d.month, d.day) not in ((1, 1), (12, 25))


def _back(d: date, n: int) -> date:
    """n business days before d."""
    while n:
        d -= timedelta(days=1)
        n -= _bd(d)
    return d


def _shift(y: int, m: int, k: int) -> tuple[int, int]:
    i = y * 12 + m - 1 + k
    return i // 12, i % 12 + 1


def rule_expiry(rule: str | None, month: str) -> str:
    """Last trading day from the exchange rule (weekday calendar, no exchange holidays: may be a day off)."""
    y, m = int(month[:4]), int(month[5:7])
    first = date(y, m, 1)
    nxt = date(*_shift(y, m, 1), 1)
    prev = date(*_shift(y, m, -1), 1)
    if rule == "cl":
        d = date(prev.year, prev.month, 25)
        while not _bd(d):
            d -= timedelta(days=1)
        return _back(d, 3).isoformat()
    if rule == "bz":
        return _back(prev, 1).isoformat()            # last business day of the second month before delivery
    if rule == "mend":
        return _back(first, 1).isoformat()           # last business day of the month before
    if rule == "ng":
        return _back(first, 3).isoformat()
    if rule == "ttf":
        return _back(first, 2).isoformat()
    if rule == "gasoil":
        return _back(date(y, m, 14), 2).isoformat()
    if rule == "eua":
        d = _back(nxt, 1)
        while d.weekday() != 0:
            d -= timedelta(days=1)
        return d.isoformat()
    if rule == "cbot":
        return _back(date(y, m, 15), 1).isoformat()
    if rule in ("m3", "m8", "m11", "m14", "m17"):
        return _back(nxt, int(rule[1:])).isoformat()
    if rule == "b10":
        return _back(date(y, m, 15), 1).isoformat()
    return _back(nxt, 1).isoformat()


# ------------------------------------------------------------------ CFTC contracts

_EXCHANGES = {"NEW YORK MERCANTILE EXCHANGE": "NYMEX", "COMMODITY EXCHANGE INC.": "COMEX", "CHICAGO BOARD OF TRADE": "CBOT",
              "CHICAGO MERCANTILE EXCHANGE": "CME", "ICE FUTURES U.S.": "ICEUS", "ICE FUTURES EUROPE": "ICEEU",
              "ICE FUTURES ENERGY DIV": "ICEE", "NODAL EXCHANGE": "NODAL", "MIAX FUTURES EXCHANGE": "MIAX",
              "COINBASE DERIVATIVES, LLC": "COINB"}
_KEEP = set("WTI PJM ERCOT NYISO CAISO MISO ISO ISONE HB NE RT DA DAP AEP APS BGE PPL PSEG PECO JCPL DOM ATSI NYC OPIS RIN RINS REC RECS SREC SRECS "
            "AEC AECS RGGI LCFS FSC CRS TX PA CT DC USGC HSFO CBOB RBOB ULSD CIF ARA FOB FP TET MB MT HSC NGPL NNG NWP TCO CG CIG REX TGT "
            "TETCO SONAT AECO MWP HRC SRW HRW LD1 PEN GDD EP ELA WLA PCW PGP ICE NY PK OFF USD MWH KV SP15 NP15 II III IV A B C D4 D6 V1 "
            "SW WCS TMX C5 BALMO AFEI T2 INCL USDA CME NYME 1A M2 M3 SPR PG&E LDH NGL EU UK NI IL IN N S".split())


_HOURS = {"on": "Peak", "off": "Off-Peak", "7x8": "7x8"}
_MARKET = {"dap": "Day-Ahead", "rtp": "Real-Time"}


def pretty(name: str) -> str:
    """'CRUDE DIFF-WCS HOUSTON/WTI 1ST' -> 'Crude Diff-WCS Houston/WTI 1ST': words, not market acronyms."""
    def word(m):
        w = m.group(0)
        if w.upper() in _KEEP or any(c.isdigit() for c in w) or (len(w) > 1 and w != w.upper()):
            return w
        return w[:1].upper() + w[1:].lower()
    name = re.sub(r"_mo(?:nth)?_(on|off|7x8)_(dap|rtp)$", lambda m: f" {_HOURS[m.group(1)]} {_MARKET[m.group(2)]}", name.strip())
    if re.match(r"^(PJM|MISO|NYISO|ERCOT|ISONE)\.", name):  # Nodal codes: PJM.WESTERN HUB, ERCOT.HB_NORTH
        name = re.sub(r"(?<=[A-Za-z])[._](?=[A-Za-z])", " ", name)
    return re.sub(r"[A-Za-z][A-Za-z&0-9]*", word, re.sub(r"\s+", " ", name))


def _has(name: str, *words) -> bool:
    return any(re.search(rf"(?<![A-Z]){re.escape(w)}(?![A-Z])", name) for w in words)


def classify(name: str, group: str, sub: str) -> str | None:
    """Class of a CFTC commodity contract; None for financial ones."""
    n, s = name.upper(), (sub or "").upper()
    if s == "EMISSIONS":
        if "RIN" in n or "LOW CARBON" in n:
            return "RIN"
        return "CARBON" if "CARBON" in n or "RGGI" in n else "REC"
    if s.startswith("ELECTRICITY"):
        return "POWER"
    if s.startswith("NATURAL GAS"):
        return "NGL" if any(w in n for w in ("PROPANE", "ETHANE", "BUTANE", "GASLNE", "GASOLINE", "BUTAN")) else "GAS"
    if s.startswith("PETROLEUM"):
        if "ETHANOL" in n:
            return "BIOFUEL"
        return "CRUDE" if any(w in n for w in ("CRUDE", "WTI", "BRENT", "CONDENSATE")) and "HSFO" not in n else "PRODUCTS"
    if s == "PRECIOUS METALS":
        return "PRECIOUS"
    if s == "BASE METALS":
        return "FERROUS" if "STEEL" in n else "BATTERY" if "LITHIUM" in n or "COBALT" in n else "BASE"
    if s == "CHEMICALS":
        return "CHEM"
    if s == "WOOD PRODUCTS":
        return "FOREST"
    return {"GRAINS": "GRAINS", "OILSEED AND PRODUCTS": "OILSEEDS", "FOODSTUFFS/SOFTS": "SOFTS", "FIBER": "FIBER",
            "LIVESTOCK/MEAT PRODUCTS": "LIVESTOCK", "DAIRY PRODUCTS": "DAIRY"}.get(s)


def spread_kind(name: str) -> str | None:
    """LOCATION (basis, differentials of one product), PRODUCT (cracks, one product over another) or None (outright)."""
    n = name.upper()
    if "CRACK" in n or "/BRENT" in n or "A2 PL RBOB" in n or re.search(r"\bSPR\b", n) or re.search(r"3%.*/3\.5%", n):
        return "PRODUCT"
    if re.search(r"\bBASIS?\b|\bBASI$|\bDIFF?\b|/WTI| VS |TET/AFEI|\bPREM\b", n):
        return "LOCATION"
    return None


def location(name: str, ex: str) -> str:
    n = name.upper()
    if any(w in n for w in ("AECO", "TMX", "CANOLA")):
        return "CAN"
    if any(w in n for w in ("CIF ARA", "RDAM", "EURO", "T2 FOB")):
        return "NWE"
    if "FAR EAST" in n:
        return "FE"
    if "SAUDI" in n:
        return "SAU"
    if "MALAYSIAN" in n:
        return "MY"
    if "BRENT LAST" in n:
        return "SEA"
    if any(w in n for w in ("COBALT", "LITHIUM")):
        return "GL"
    return "GL" if ex == "ICEUS" else "US"


def cftc_product(row: dict, label: tuple | None = None) -> dict | None:
    """A catalogue product from one row of the CFTC's legacy report; None for financial contracts."""
    code = str(row.get("cftc_contract_market_code") or "").strip().upper()
    full = str(row.get("market_and_exchange_names") or "").strip()
    market, _, exch = full.rpartition(" - ")
    cls = classify(market, row.get("commodity_group_name") or "", row.get("commodity_subgroup_name") or "")
    if not cls or not code:
        return None
    ex = _EXCHANGES.get(exch.strip().upper(), "EXCH")
    kind = spread_kind(market)
    units = str(row.get("contract_units") or "").strip()
    units = re.sub(r"^\(?(?:contracts of )?(.*?)\)?$", r"\1", units, flags=re.I)
    try:
        oi = int(float(row.get("open_interest_all") or 0))
    except ValueError:
        oi = 0
    name = pretty(market)
    return {"id": f"COT:{code}", "pt": (label[1] if label else name), "en": (label[2] if label else name), "cls": cls,
            "type": "SPREAD" if kind else "OUTRIGHT", "spread": kind, "src": ex, "exchange": exch.strip(), "loc": location(market, ex),
            "unit": None, "size": units.lower() or None, "cot": code, "oi": oi, "active": oi > 0}


# ------------------------------------------------------------------ spreads computed from legs

BBL_T_GASOIL = 7.45     # barrels of gasoil per tonne (ICE's usual conversion)
GAL_BBL = 42
MWH_MMBTU = 3.412142    # MMBtu per MWh

# id, pt, en, class, kind, unit, loc, common months, [(root, weight, month offset)], how ("sum": Σ weight × price; "ratio": a / b)
SPREAD_SPECS = [
    ("CRACK321", "Crack 3:2:1 WTI:RBOB:HO", "321 WTI:RBOB:HO Future Crack Spread", "CRUDE", "PRODUCT", "USD/bbl", "US", ALL,
     [("RB", 2 * GAL_BBL / 3, 0), ("HO", GAL_BBL / 3, 0), ("CL", -1, 0)], "sum"),
    ("RBCRACK", "Crack RBOB-WTI", "US Gasoline RBOB vs WTI Crack", "PRODUCTS", "PRODUCT", "USD/bbl", "US", ALL, [("RB", GAL_BBL, 0), ("CL", -1, 0)], "sum"),
    ("HOCRACK", "Crack HO-WTI", "US ULSD (Heating Oil) vs WTI Crack", "PRODUCTS", "PRODUCT", "USD/bbl", "US", ALL, [("HO", GAL_BBL, 0), ("CL", -1, 0)], "sum"),
    ("RBBRENT", "Crack RBOB-Brent", "US Gasoline RBOB vs Brent Crack", "PRODUCTS", "PRODUCT", "USD/bbl", "US", ALL, [("RB", GAL_BBL, 0), ("BZ", -1, 0)], "sum"),
    ("HOBRENT", "Crack HO-Brent", "US ULSD (Heating Oil) vs Brent Crack", "PRODUCTS", "PRODUCT", "USD/bbl", "US", ALL, [("HO", GAL_BBL, 0), ("BZ", -1, 0)], "sum"),
    ("RBHO", "RBOB-HO", "US Gasoline RBOB vs ULSD", "PRODUCTS", "PRODUCT", "US¢/gal", "US", ALL, [("RB", 100, 0), ("HO", -100, 0)], "sum"),
    ("HOGO", "HO-Gasóleo (HOGO)", "US ULSD vs European Gasoil (HOGO)", "PRODUCTS", "LOCATION", "US¢/gal", "US", ALL,
     [("HO", 100, 0), ("G", -100 / (BBL_T_GASOIL * GAL_BBL), 0)], "sum"),
    ("BRENTWTI", "Brent-WTI", "European Brent vs US WTI", "CRUDE", "LOCATION", "USD/bbl", "SEA", ALL, [("BZ", 1, 0), ("CL", -1, 0)], "sum"),
    ("ARBB", "Brent ICE-WTI ICE", "ICE Brent vs ICE WTI", "CRUDE", "LOCATION", "USD/bbl", "SEA", ALL, [("B", 1, 0), ("T", -1, 0)], "sum"),
    ("GOCRACK", "Crack Gasóleo-Brent", "European Gasoil vs Brent Crack", "PRODUCTS", "PRODUCT", "USD/bbl", "NWE", ALL,
     [("G", 1 / BBL_T_GASOIL, 0), ("B", -1, 0)], "sum"),
    ("CALCL", "WTI 1º-2º vencimento", "US Crude WTI Calendar Spread", "CRUDE", "CALENDAR", "USD/bbl", "US", ALL, [("CL", 1, 0), ("CL", -1, 1)], "sum"),
    ("CALBZ", "Brent 1º-2º vencimento", "European Brent Calendar Spread", "CRUDE", "CALENDAR", "USD/bbl", "SEA", ALL, [("BZ", 1, 0), ("BZ", -1, 1)], "sum"),
    ("CALHO", "HO 1º-2º vencimento", "US ULSD Calendar Spread", "PRODUCTS", "CALENDAR", "USD/gal", "US", ALL, [("HO", 1, 0), ("HO", -1, 1)], "sum"),
    ("CALRB", "RBOB 1º-2º vencimento", "US Gasoline RBOB Calendar Spread", "PRODUCTS", "CALENDAR", "USD/gal", "US", ALL, [("RB", 1, 0), ("RB", -1, 1)], "sum"),
    ("CALNG", "Gás Henry Hub 1º-2º vencimento", "US Natural Gas Henry Hub Calendar Spread", "GAS", "CALENDAR", "USD/MMBtu", "US", ALL,
     [("NG", 1, 0), ("NG", -1, 1)], "sum"),
    ("NGHJ", "Gás Henry Hub mar-abr", "US Natural Gas Henry Hub Mar-Apr Spread", "GAS", "CALENDAR", "USD/MMBtu", "US", "H", [("NG", 1, 0), ("NG", -1, 1)], "sum"),
    ("CRUSH", "Esmagamento de soja (board crush)", "Soybean Board Crush", "OILSEEDS", "PRODUCT", "US¢/bu", "US", "FHKNQ",
     [("ZM", 2.2, 0), ("ZL", 11, 0), ("ZS", -1, 0)], "sum"),
    ("WHCORN", "Trigo SRW-Milho", "Wheat SRW vs Corn", "GRAINS", "PRODUCT", "US¢/bu", "US", "HKNUZ", [("ZW", 1, 0), ("ZC", -1, 0)], "sum"),
    ("KWW", "Trigo HRW-SRW", "Wheat HRW vs SRW", "GRAINS", "PRODUCT", "US¢/bu", "US", "HKNUZ", [("KE", 1, 0), ("ZW", -1, 0)], "sum"),
    ("SOYCORN", "Razão soja/milho", "Soybean / Corn Ratio", "OILSEEDS", "RATIO", "x", "US", "HKNU", [("ZS", 1, 0), ("ZC", 1, 0)], "ratio"),
    ("GOLDSILVER", "Razão ouro/prata", "Gold / Silver Ratio", "PRECIOUS", "RATIO", "x", "US", "GJMQVZHKNU", [("GC", 1, 0), ("SI", 1, 0)], "ratio"),
    ("PLGC", "Platina-Ouro", "Platinum vs Gold", "PRECIOUS", "PRODUCT", "USD/t oz", "US", "FJNV", [("PL", 1, 0), ("GC", -1, 0)], "sum"),
    ("CALHG", "Cobre 1º-2º vencimento", "Copper Calendar Spread", "BASE", "CALENDAR", "USD/lb", "US", "HKNUZ", [("HG", 1, 0), ("HG", -1, 1)], "sum"),
]


def skip_of(roots) -> int:
    """Days between today and the first day of a spread's month: Brent stops trading a month before its delivery month."""
    return 45 if set(roots) & {"BZ", "B"} else 20


def next_month(cyc: str, today: date, skip_days: int = 20) -> str:
    """The first listed month of a cycle whose first day is at least skip_days away: both legs are still trading."""
    for k in range(0, 26):
        y, m = _shift(today.year, today.month, k)
        if ALL[m - 1] in cyc and (date(y, m, 1) - today).days >= skip_days:
            return f"{y}-{m:02d}"
    raise ValueError("ciclo de meses inválido / invalid month cycle")


def add_months(month: str, k: int) -> str:
    y, m = _shift(int(month[:4]), int(month[5:7]), k)
    return f"{y}-{m:02d}"


def facet_labels() -> dict:
    def two(d):
        return {k: {"pt": v[0], "en": v[1], "parent": v[2] if len(v) > 2 else None} for k, v in d.items()}
    return {"cls": two(CLASSES), "type": two(TYPES), "src": two(SOURCES), "loc": two(LOCS), "spread": two(SPREADS)}
