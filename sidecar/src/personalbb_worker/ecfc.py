"""ECFC: economic forecasts — a country × indicator × year (or quarter) grid by contributor, official and private, with a
contributor composite, the actual/forecast boundary and a probability of recession. Doc: docs/econ-ecfc.md.

Contributors (nobody is invented; a source that does not cover a country is simply absent):
  official  IMF World Economic Outlook (sources/imfweo.py), OECD Economic Outlook (sources/oecd_eo.py), European Commission
            AMECO (sources/ameco.py), ECB/Eurosystem staff projections (sources/ecb_spf.py, euro area), Federal Reserve
            SEP medians (FRED GDPC1MD, UNRATEMD, PCECTPIMD, JCXFEMD, FEDTARMD; United States).
  private   Philadelphia Fed SPF medians and Livingston Survey medians (sources/spf_philly.py; United States), ECB Survey of
            Professional Forecasters (mean; euro area), BCB Focus median and Focus Top 5 (sources/bcb_olinda.py; Brazil).
Composite = median of the contributors' values in a cell whose definition matches the row's (annual average vs Q4/Q4 vs
Dec/Dec vs year-end…); values with another definition, another measure (Fed SEP's PCE in the CPI row) or a technical
assumption (OECD exchange rates held constant) stay out of the median and are listed in the cell's `excluded`.
Actual cells come from national data (FRED for the United States, BCB SGS for the Selic, FRED H.10 for exchange rates) or
from the history inside the official datasets, only for periods that ended well before the dataset's edition.
"""

import json
import re
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import admission, config, dsetgeo, ecst, fixtures, store
from .kvcache import cached
from .net import SourceError, get_json, now_iso
from .sources import ameco, bcb, bcb_olinda, ecb_spf, fred, imfweo, oecd_eo, recession, spf_philly

TTL_FOCUS = 6 * 3600
STALE_DAYS = 200  # a contributor whose latest edition is older than this is flagged stale
SPREAD_MAX_AGE = 180  # days: an older last 10y/3m month on FRED gives no model recession probability (MEI copies lag 2-3 months)

SECTIONS = [("activity", "Atividade econômica", "Economic Activity"), ("prices", "Índices de preços", "Price Indices"),
            ("labor", "Mercado de trabalho", "Labor Market"), ("external", "Setor externo", "External Balance"),
            ("fiscal", "Resultado fiscal", "Fiscal Balance"), ("rates", "Juros", "Interest Rates"), ("currency", "Câmbio", "Currency")]

# id, section, parent, label pt, label en, unit, digits, lag after the year (days), lag after the quarter (days)
ROWS = [
    ("gdp", "activity", None, "PIB real (a/a %)", "Real GDP (YoY%)", "%", 1, 75, 45),
    ("gdp_cons", "activity", "gdp", "Consumo privado (a/a %)", "Private Consumption (YoY%)", "%", 1, 75, 45),
    ("gdp_gov", "activity", "gdp", "Consumo do governo (a/a %)", "Government Consumption (YoY%)", "%", 1, 75, 45),
    ("gdp_inv", "activity", "gdp", "Formação bruta de capital fixo (a/a %)", "Fixed Investment (YoY%)", "%", 1, 75, 45),
    ("gdp_exp", "activity", "gdp", "Exportações (a/a %)", "Exports (YoY%)", "%", 1, 75, 45),
    ("gdp_imp", "activity", "gdp", "Importações (a/a %)", "Imports (YoY%)", "%", 1, 75, 45),
    ("gdp_agri", "activity", "gdp", "PIB agropecuária (a/a %)", "GDP: Agriculture (YoY%)", "%", 1, 75, 45),
    ("gdp_ind", "activity", "gdp", "PIB indústria (a/a %)", "GDP: Industry (YoY%)", "%", 1, 75, 45),
    ("gdp_serv", "activity", "gdp", "PIB serviços (a/a %)", "GDP: Services (YoY%)", "%", 1, 75, 45),
    ("ip", "activity", None, "Produção industrial (a/a %)", "Industrial Production (YoY%)", "%", 1, 45, 20),
    ("housing", "activity", None, "Início de obras residenciais (mi, anualizado)", "Housing Starts (Mil, annualized)", "mi / mil", 3, 30, 20),
    ("cpi", "prices", None, "Inflação ao consumidor (a/a %)", "CPI (YoY%)", "%", 1, 20, 20),
    ("core", "prices", "cpi", "Núcleo da inflação (a/a %)", "Core CPI (YoY%)", "%", 1, 20, 20),
    ("unemp", "labor", None, "Desemprego (%)", "Unemployment (%)", "%", 1, 45, 40),
    ("ca", "external", None, "Conta corrente (% do PIB)", "Curr. Acct. (% of GDP)", "% PIB / % GDP", 1, 100, 90),
    ("budget", "fiscal", None, "Resultado fiscal (% do PIB)", "Budget Balance (% of GDP)", "% PIB / % GDP", 1, 120, 100),
    ("debt", "fiscal", None, "Dívida do governo (% do PIB)", "Gov. Debt (% of GDP)", "% PIB / % GDP", 1, 120, 100),
    ("policy", "rates", None, "Juro básico (%)", "Policy Rate (%)", "%", 2, 1, 1),
    ("r3m", "rates", None, "Juro de 3 meses (%)", "3M Rate (%)", "%", 2, 1, 1),
    ("y10", "rates", None, "Juro de 10 anos (%)", "10Y Yield (%)", "%", 2, 1, 1),
    ("fx", "currency", None, "Câmbio contra o dólar", "FX vs USD", "", 4, 1, 1),
]
ROW = {r[0]: r for r in ROWS}
GDP_PARTS = [r[0] for r in ROWS if r[2] == "gdp"]

# Definitions ("basis") a value can have, and the row's canonical one.
BASIS = {"avg": ("média anual", "annual average"), "q4q4": ("4º tri sobre 4º tri", "Q4 over Q4"), "decdec": ("dez./dez.", "Dec over Dec"),
         "q4": ("média do 4º tri", "Q4 average"), "eop": ("fim de período", "end of period"), "ann": ("valor anual", "annual value"),
         "yoy": ("trimestre contra o mesmo trimestre do ano anterior", "quarter over the same quarter a year earlier"),
         "qoq": ("trimestre contra o anterior", "quarter over quarter"), "saar": ("trimestre contra o anterior, anualizado", "quarter over quarter, annualised"),
         "qavg": ("média do trimestre", "quarter average"), "q": ("valor trimestral", "quarterly value")}
CANON_A = {**{r: "avg" for r in ["gdp", *GDP_PARTS, "ip", "housing", "cpi", "core", "unemp", "r3m", "y10"]},
           "ca": "ann", "budget": "ann", "debt": "ann", "policy": "eop", "fx": "eop"}
CANON_Q = {**{r: "saar" for r in GDP_PARTS}, "ip": "saar", "housing": "qavg", "cpi": "yoy", "core": "yoy", "unemp": "qavg",
           "ca": "q", "budget": "q", "debt": "q", "policy": "qavg", "r3m": "qavg", "y10": "qavg", "fx": "eop"}
ACCEPT = {("A", "eop"): {"q4"}}  # a Q4 average stands in for a year-end level (rates, FX) and says so
DECDEC = {"BRA"}  # countries whose headline inflation is quoted December over December
GDP_Q = {**{c: "saar" for c in ("USA", "JPN", "CAN")},
         **{c: "qoq" for c in ("EMU", "DEU", "FRA", "ITA", "ESP", "NLD", "BEL", "AUT", "IRL", "PRT", "FIN", "GRC", "GBR", "AUS", "NZL", "KOR",
                               "CHE", "SWE", "NOR", "DNK", "POL", "CZE", "HUN", "ISL", "MEX", "SVK", "SVN", "EST", "LVA", "LTU", "LUX")}}
Q_GDP_LABEL = {"saar": ("PIB real (t/t % anualizado)", "Real GDP (QoQ% SAAR)"), "qoq": ("PIB real (t/t %)", "Real GDP (QoQ%)"),
               "yoy": ("PIB real (a/a %)", "Real GDP (YoY%)")}
Q_LABEL = {"ip": ("Produção industrial (t/t % anualizado)", "Industrial Production (QoQ% SAAR)")}

# Flags on a value: (kept in the composite?, note).
FLAGS = {"pce": (False, ("mede o deflator do PCE, não o CPI", "measures the PCE price index, not CPI")),
         "technical": (False, ("premissa técnica (câmbio constante), não uma previsão", "technical assumption (rate held constant), not a forecast")),
         "derived": (True, ("derivado pelo PersonalBB de dados da própria fonte", "derived by PersonalBB from the source's own data")),
         "fy": (True, ("ano fiscal (abr.–mar.)", "fiscal year (Apr–Mar)")),
         "dbgg": (False, ("dívida bruta do governo geral no conceito do BCB (sem títulos na carteira do BC), não o do FMI",
                          "general government gross debt in the BCB concept (excludes bonds held by the central bank), not the IMF's")),
         "psc": (True, ("setor público consolidado (BCB), não governo geral", "consolidated public sector (BCB), not general government")),
         "gfl": (True, ("passivos financeiros brutos (OCDE), não dívida de Maastricht", "gross financial liabilities (OECD), not Maastricht debt")),
         "mkt": (True, ("premissa de mercado (curva de juros na data de corte)", "market-based assumption (yield curve at the cut-off)")),
         "hicp_xfe": (True, ("HICP sem energia e alimentos", "HICP excluding energy and food"))}
FORECAST_ONLY_FLAGS = {"technical", "mkt"}  # the same series' history is actual data

CONTRIBUTORS = {  # id: (name, kind, url)
    "imf": ("IMF World Economic Outlook", "official", imfweo.PAGE),
    "oecd": ("OECD Economic Outlook", "official", oecd_eo.PAGE),
    "ec": ("European Commission (AMECO)", "official", ameco.PAGE),
    "ecb": ("ECB/Eurosystem staff projections", "official", ecb_spf.MPD_PAGE),
    "fed": ("Federal Reserve SEP (median)", "official", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"),
    "spf": ("Philadelphia Fed SPF (median)", "private", spf_philly.SPF_PAGE),
    "liv": ("Livingston Survey (median)", "private", spf_philly.LIV_PAGE),
    "ecbspf": ("ECB Survey of Professional Forecasters (mean)", "private", ecb_spf.SPF_PAGE),
    "focus": ("BCB Focus (median)", "private", bcb_olinda.URL_FOCUS),
    "top5": ("BCB Focus Top 5 (medium-term ranking, median)", "private", bcb_olinda.URL_FOCUS),
}
# Where actual values come from, first hit wins: national data, then the official datasets with full precision (the IMF
# DataMapper rounds to one decimal). The euro area prefers the ECB and the Commission (current composition; OECD = EA17).
ACTUAL_ORDER = ["nat", "oecd", "ec", "ecb", "imf"]
ACTUAL_ORDER_EMU = ["nat", "ecb", "ec", "imf", "oecd"]

EURO = {"AUT", "BEL", "BGR", "HRV", "CYP", "EST", "FIN", "FRA", "DEU", "GRC", "IRL", "ITA", "LVA", "LTU", "LUX", "MLT", "NLD", "PRT", "SVK", "SVN", "ESP"}
EU = EURO | {"CZE", "DNK", "HUN", "POL", "ROU", "SWE"}
CCY = {"USA": "USD", "JPN": "JPY", "GBR": "GBP", "CHN": "CNY", "IND": "INR", "BRA": "BRL", "CAN": "CAD", "MEX": "MXN", "KOR": "KRW", "CHE": "CHF",
       "AUS": "AUD", "NZL": "NZD", "SWE": "SEK", "NOR": "NOK", "DNK": "DKK", "ZAF": "ZAR", "TUR": "TRY", "RUS": "RUB", "IDN": "IDR", "SAU": "SAR",
       "ARG": "ARS", "CHL": "CLP", "COL": "COP", "PER": "PEN", "CZE": "CZK", "HUN": "HUF", "POL": "PLN", "ROU": "RON", "ISR": "ILS", "ISL": "ISK",
       "CRI": "CRC", "THA": "THB", "SGP": "SGD", "HKG": "HKD", "TWN": "TWD", "MYS": "MYR", "PHL": "PHP", "VNM": "VND", "LKA": "LKR", **{c: "EUR" for c in EURO}}
USD_QUOTED = {"EUR", "GBP", "AUD", "NZD"}  # quoted as US dollars per unit (EURUSD); every other pair as units per dollar
# FRED H.10 monthly averages: id, True when FRED quotes US dollars per unit.
FX_FRED = {"JPY": ("EXJPUS", False), "EUR": ("EXUSEU", True), "GBP": ("EXUSUK", True), "CNY": ("EXCHUS", False), "INR": ("EXINUS", False),
           "BRL": ("EXBZUS", False), "CAD": ("EXCAUS", False), "MXN": ("EXMXUS", False), "KRW": ("EXKOUS", False), "CHF": ("EXSZUS", False),
           "AUD": ("EXUSAL", True), "NZD": ("EXUSNZ", True), "SEK": ("EXSDUS", False), "NOK": ("EXNOUS", False), "DKK": ("EXDNUS", False),
           "ZAR": ("EXSFUS", False), "SGD": ("EXSIUS", False), "HKD": ("EXHKUS", False), "TWD": ("EXTAUS", False), "THB": ("EXTHUS", False),
           "MYR": ("EXMAUS", False), "LKR": ("EXSLUS", False)}
SPECIAL = {"EMU": {"iso3": "EMU", "iso2": "EU", "name": ["Zona do euro", "Euro area"], "imf": "EURO", "oecd": "EA17", "ameco": ("EA21", "EA20"), "ccy": "EUR"},
           "WLD": {"iso3": "WLD", "iso2": None, "name": ["Mundo", "World"], "imf": "WEOWORLD", "oecd": "W", "ameco": (), "ccy": None}}
ALIASES = {"EA": "EMU", "EZ": "EMU", "EURO": "EMU", "EUROZONE": "EMU", "EUROAREA": "EMU", "EURO AREA": "EMU", "EA17": "EMU", "EA20": "EMU", "EA21": "EMU",
           "U2": "EMU", "EUR": "EMU", "ZONA DO EURO": "EMU", "WORLD": "WLD", "MUNDO": "WLD", "WEOWORLD": "WLD"}
US_IDS = ["GDPC1", "PCECC96", "INDPRO", "HOUST", "CPIAUCSL", "CPILFESL", "UNRATE", "DFEDTARU", "TB3MS", "GS10",
          "GDPC1MD", "UNRATEMD", "PCECTPIMD", "JCXFEMD", "FEDTARMD"]


# ------------------------------------------------------------------ periods (pure)

def qkey(d: date) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def qshift(k: str, n: int) -> str:
    i = int(k[:4]) * 4 + int(k[5]) - 1 + n
    return f"{i // 4}Q{i % 4 + 1}"


def period_end(p: str) -> date:
    if "Q" in p:
        y, q = int(p[:4]), int(p[5])
        return date(y + (q == 4), q % 4 * 3 + 1, 1) - timedelta(days=1)
    return date(int(p), 12, 31)


def qlabel(k: str) -> str:
    return f"Q{k[5]} {k[2:4]}"


def date_kind(p: str, lag: int, today: date) -> str:
    """actual when the period ended `lag` days ago or more; estimate when it is over (or the year is) but not yet
    published in full; else forecast."""
    end = period_end(p)
    if end + timedelta(days=lag) <= today:
        return "actual"
    if end < today or ("Q" not in p and int(p) < today.year):
        return "estimate"
    return "forecast"


def growth(a, b) -> float | None:
    return (a / b - 1.0) * 100.0 if a is not None and b else None


def saar_from_qoq(x: float) -> float:
    return ((1 + x / 100.0) ** 4 - 1) * 100.0


def qoq_from_saar(x: float) -> float:
    return ((1 + x / 100.0) ** 0.25 - 1) * 100.0


def as_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10] if len(s) >= 10 else f"{s[:7]}-01")
    except ValueError:
        return None


def periods(obs: list, freq: str, how: str = "avg", per_year: int | None = 12) -> dict[str, float]:
    """Aggregate dated observations [(iso date, value)] into complete years ("2025") or quarters ("2025Q3"): the
    average or the last value (eop). per_year = observations a full year holds (12 monthly, 4 quarterly; None for daily
    series, complete when the period ended before the last observation)."""
    groups: dict[str, list] = {}
    for d, v in obs:
        if v is None:
            continue
        k = d[:4] if freq == "A" else qkey(date.fromisoformat(d[:10]))
        groups.setdefault(k, []).append((d, v))
    last = max((d for d, _ in obs), default=None)
    out = {}
    for k, xs in groups.items():
        xs.sort()
        need = (per_year if freq == "A" else per_year // 4) if per_year else None
        done = len(xs) >= need if need else (last is not None and period_end(k).isoformat() <= last)
        if done:
            out[k] = xs[-1][1] if how == "eop" else sum(v for _, v in xs) / len(xs)
    return out


def chain_yoy(levels: dict[str, float], saar: dict[str, float], quarters: list[str]) -> dict[str, float]:
    """Quarterly y/y from actual quarterly levels extended by annualised q/q forecasts (each forecast quarter continues the
    previous level)."""
    lv = dict(levels)
    out = {}
    for q in sorted(quarters):
        if q not in lv and q in saar and qshift(q, -1) in lv:
            lv[q] = lv[qshift(q, -1)] * (1 + saar[q] / 100.0) ** 0.25
        if q in saar and q in lv and qshift(q, -4) in lv:
            out[q] = growth(lv[q], lv[qshift(q, -4)])
    return out


# ------------------------------------------------------------------ countries

def resolve(text: str | None) -> dict:
    t = re.sub(r"\s+", " ", (text or "").strip().upper())
    if not t:
        raise ValueError("country= obrigatório (ISO-3, ISO-2 ou nome) / country= is required (ISO-3, ISO-2 or name)")
    t = ALIASES.get(t, t)
    if t in SPECIAL:
        return dict(SPECIAL[t])
    iso2 = dsetgeo.find(t)
    c = dsetgeo.COUNTRIES.get(iso2 or "")
    if not c:
        raise ValueError(f"país desconhecido: {text} / unknown country: {text}")
    iso3 = c["iso3"]
    return {"iso3": iso3, "iso2": iso2, "name": [c["pt"], c["en"]], "imf": iso3, "oecd": iso3,
            "ameco": ("ROM",) if iso3 == "ROU" else (iso3,), "ccy": CCY.get(iso3)}


def fx_pair(ccy: str | None) -> str | None:
    if not ccy or ccy == "USD":
        return None
    return f"{ccy}USD" if ccy in USD_QUOTED else f"USD{ccy}"


def to_pair(ccy: str, units_per_usd: float | None) -> float | None:
    """Units per US dollar → the pair's market quote."""
    if not units_per_usd:
        return None
    return 1.0 / units_per_usd if ccy in USD_QUOTED else units_per_usd


# ------------------------------------------------------------------ provider plumbing

def new_box(pid: str, name: str, kind: str, as_of: str | None, edition: str | None = None, url: str | None = None) -> dict:
    return {"id": pid, "name": name, "kind": kind, "as_of": as_of, "edition": edition, "url": url, "A": {}, "Q": {},
            "ingested_at": None, "stale": False}


def put(box: dict, freq: str, row: str, period: str, basis: str, value, *flags) -> None:
    if value is None or isinstance(value, bool):
        return
    try:
        v = float(value)
    except (TypeError, ValueError):
        return
    if v != v or abs(v) == float("inf"):
        return
    box[freq].setdefault(row, {}).setdefault(period, []).append((basis, v, tuple(flags)))


def _stamp(box: dict, ingested: str | None, stale: bool) -> None:
    if ingested and (box["ingested_at"] is None or ingested < box["ingested_at"]):
        box["ingested_at"] = ingested
    box["stale"] = box["stale"] or bool(stale)


def _weo(ind: str):
    if ind in imfweo.INDICATORS:
        return imfweo.indicator(ind)
    return cached(f"dset:weo:v1:{ind}", imfweo.TTL, lambda: imfweo.parse(get_json(f"{imfweo.API}/{ind}", imfweo.SOURCE, timeout=40), ind))


MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september",
                                      "october", "november", "december"), 1)}


def weo_month(edition: str | None) -> str | None:
    m = re.search(r"\((\w+) (\d{4})\)", edition or "")
    return f"{m.group(2)}-{MONTHS[m.group(1).lower()]:02d}" if m and m.group(1).lower() in MONTHS else None


# ------------------------------------------------------------------ providers (each returns a box or None)

IMF_MAP = [("gdp", "NGDP_RPCH", "avg"), ("cpi", "PCPIPCH", "avg"), ("cpi", "PCPIEPCH", "decdec"), ("unemp", "LUR", "avg"),
           ("ca", "BCA_NGDPD", "ann"), ("budget", "GGXCNL_NGDP", "ann"), ("debt", "GGXWDG_NGDP", "ann")]


def p_imf(c: dict) -> dict | None:
    code = c["imf"]
    ed = imfweo.edition()
    box = new_box("imf", "IMF World Economic Outlook", "official", weo_month(ed), ed, imfweo.PAGE)
    flags = ("fy",) if c["iso3"] == "IND" else ()
    with ThreadPoolExecutor(max_workers=4) as ex:
        got = list(ex.map(admission.carry(lambda ind: (ind, *_weo(ind))), sorted({m[1] for m in IMF_MAP})))
    data = {}
    for ind, d, ing, stale in got:
        data[ind] = (d or {}).get(code) or {}
        _stamp(box, ing, stale)
    if not any(data.values()):
        return None
    for row, ind, basis in IMF_MAP:
        for y, v in data[ind].items():
            put(box, "A", row, y, basis, v, *flags)
    box["series"] = {row: f"IMF:{ind}.{code}" for row, ind, _ in IMF_MAP if data[ind]}
    return box


EO_A = [("gdp", "GDPV_ANNPCT"), ("gdp_cons", "CPV_ANNPCT"), ("gdp_gov", "CGV_ANNPCT"), ("gdp_inv", "ITV_ANNPCT"), ("gdp_exp", "XGSV_ANNPCT"),
        ("gdp_imp", "MGSV_ANNPCT"), ("unemp", "UNR"), ("r3m", "IRS"), ("y10", "IRL")]
EO_RATIO = [("ca", "CBGDPR", ()), ("budget", "NLGQ", ()), ("debt", "GGFLQ", ("gfl",))]


def p_oecd(c: dict) -> dict | None:
    cov, ing0, st0 = oecd_eo.coverage()
    area = c["oecd"]
    if area not in cov["areas"]:
        return None
    d, ing, stale = oecd_eo.area(area)
    ver = d.get("_version")
    ed = cov["edition"] if not ver or ver == cov.get("version") else f"Economic Outlook (v{ver})"
    box = new_box("oecd", f"OECD {ed}" if ed else "OECD Economic Outlook", "official", oecd_eo.edition_month(cov.get("number")), ed, oecd_eo.PAGE)
    _stamp(box, ing0, st0)
    _stamp(box, ing, stale)
    fy = ("fy",) if c["iso3"] == "IND" else ()
    A = lambda m: (d.get(m) or {}).get("A") or {}  # noqa: E731
    Q = lambda m: (d.get(m) or {}).get("Q") or {}  # noqa: E731
    for row, m in EO_A:
        for y, v in A(m).items():
            put(box, "A", row, y, "avg", v, *fy)
    cpi = "CPI_YTYPCT" if A("CPI_YTYPCT") else "CPIH_YTYPCT"
    core = "PCORE_YTYPCT" if A("PCORE_YTYPCT") else "PCOREH_YTYPCT"
    for row, m in (("cpi", cpi), ("core", core)):
        for y, v in A(m).items():
            put(box, "A", row, y, "avg", v, *fy)
        for q, v in Q(m).items():
            put(box, "Q", row, q, "yoy", v)
    for row, m, fl in EO_RATIO:
        for y, v in A(m).items():
            put(box, "A", row, y, "ann", v, *fl)
        for q, v in Q(m).items():
            put(box, "Q", row, q, "q", v, *fl)
    # policy rate: the Q4 average stands for the year-end level; the annual average is kept as such
    for y, v in A("IRCB").items():
        q4 = Q("IRCB").get(f"{y}Q4")
        put(box, "A", "policy", y, "q4" if q4 is not None else "avg", q4 if q4 is not None else v)
    for row, m in (("policy", "IRCB"), ("r3m", "IRS"), ("y10", "IRL"), ("unemp", "UNR")):
        for q, v in Q(m).items():
            put(box, "Q", row, q, "qavg", v)
    if c.get("ccy") and c["ccy"] != "USD":
        for y in A("EXCHUD"):
            q4 = Q("EXCHUD").get(f"{y}Q4")
            put(box, "A", "fx", y, "q4" if q4 is not None else "avg", to_pair(c["ccy"], q4 if q4 is not None else A("EXCHUD")[y]), "technical")
        for q, v in Q("EXCHUD").items():
            put(box, "Q", "fx", q, "qavg", to_pair(c["ccy"], v), "technical")
    lv = Q("GDPV")
    for q, v in lv.items():
        prev, ago = lv.get(qshift(q, -1)), lv.get(qshift(q, -4))
        if prev:
            put(box, "Q", "gdp", q, "qoq", growth(v, prev))
            put(box, "Q", "gdp", q, "saar", saar_from_qoq(growth(v, prev)))
        if ago:
            put(box, "Q", "gdp", q, "yoy", growth(v, ago))
    if not lv:
        for q, v in Q("GDPV_ANNPCT").items():
            put(box, "Q", "gdp", q, "saar", v)
            put(box, "Q", "gdp", q, "qoq", qoq_from_saar(v))
    box["series"] = {"gdp": f"OECD:EO.{area}.GDPV_ANNPCT.A", "cpi": f"OECD:EO.{area}.{cpi}.A", "core": f"OECD:EO.{area}.{core}.A",
                     "unemp": f"OECD:EO.{area}.UNR.A", "ca": f"OECD:EO.{area}.CBGDPR.A", "budget": f"OECD:EO.{area}.NLGQ.A",
                     "debt": f"OECD:EO.{area}.GGFLQ.A", "policy": f"OECD:EO.{area}.IRCB.Q", "r3m": f"OECD:EO.{area}.IRS.A",
                     "y10": f"OECD:EO.{area}.IRL.A", **{r: f"OECD:EO.{area}.{m}.A" for r, m in EO_A if r.startswith("gdp_")}}
    return box if box["A"] or box["Q"] else None


AMECO_GROWTH = [("gdp", "OVGD"), ("gdp_cons", "OCPH"), ("gdp_gov", "OCTG"), ("gdp_inv", "OIGT"), ("gdp_exp", "OXGS"), ("gdp_imp", "OMGS")]


def p_ec(c: dict) -> dict | None:
    if not c["ameco"]:
        return None
    d, ing, stale = ameco.load()
    area = next((a for a in c["ameco"] if a in d["countries"]), None)
    if not area:
        return None
    x = d["countries"][area]
    box = new_box("ec", f"European Commission (AMECO, {ameco.season(d.get('built')) or '?'})", "official", d.get("built"),
                  ameco.season(d.get("built")), ameco.PAGE)
    _stamp(box, ing, stale)

    def grow(var):
        s = x.get(var) or {}
        return {y: growth(v, s.get(str(int(y) - 1))) for y, v in s.items() if s.get(str(int(y) - 1))}
    for row, var in AMECO_GROWTH:
        for y, v in grow(var).items():
            put(box, "A", row, y, "avg", v)
    hicp = c["iso3"] in EU or c["iso3"] == "EMU" or not x.get("ZCPIN")
    for y, v in grow("ZCPIH" if hicp else "ZCPIN").items():
        put(box, "A", "cpi", y, "avg", v)
    for row, var, basis in (("unemp", "ZUTN", "avg"), ("ca", "UBCA", "ann"), ("budget", "UBLG", "ann"), ("debt", "UDGG", "ann")):
        for y, v in (x.get(var) or {}).items():
            put(box, "A", row, y, basis, v)
    return box


MPD_ROWS = {"YER": "gdp", "PCR": "gdp_cons", "GCR": "gdp_gov", "ITR": "gdp_inv", "XTR": "gdp_exp", "MTR": "gdp_imp", "HIC": "cpi", "HEF": "core",
            "URX": "unemp", "CAN": "ca", "SED": "budget", "MAL": "debt", "STN": "r3m", "LTN": "y10"}
MPD_BASIS = {"CAN": "ann", "SED": "ann", "MAL": "ann"}
SEASON = {"W": "March", "G": "June", "S": "September", "A": "December"}


def exercise_name(code: str | None) -> str | None:
    m = re.fullmatch(r"([GSAW])(\d{2})", code or "")
    return f"{SEASON[m.group(1)]} 20{m.group(2)}" if m else code


def p_ecb(c: dict) -> dict | None:
    if c["iso3"] != "EMU":
        return None
    d, ing, stale = ecb_spf.mpd()
    ex = d.get("latest")
    if not ex:
        return None
    box = new_box("ecb", f"ECB/Eurosystem staff projections ({exercise_name(ex)})", "official", ecb_spf.mpd_date(ex), ex, ecb_spf.MPD_PAGE)
    _stamp(box, ing, stale)
    for item, vals in (d["exercises"].get(ex) or {}).items():
        row = MPD_ROWS.get(item)
        fl = ("mkt",) if item in ("STN", "LTN") else ("hicp_xfe",) if item == "HEF" else ()
        for y, v in vals.items():
            put(box, "A", row, y, MPD_BASIS.get(item, "avg"), v, *fl)
    for item, x in (d.get("quarterly") or {}).items():
        row = MPD_ROWS.get(item)
        for q, v in (x.get("values") or {}).items():
            if item == "YER" and x.get("denom") == "P":
                put(box, "Q", "gdp", q, "qoq", v)
                put(box, "Q", "gdp", q, "saar", saar_from_qoq(v))
            elif item in ("HIC", "HEF"):
                put(box, "Q", row, q, "yoy", v, *(("hicp_xfe",) if item == "HEF" else ()))
            elif item in ("URX", "STN", "LTN"):
                put(box, "Q", row, q, "qavg", v, *(("mkt",) if item != "URX" else ()))
    return box


def us_fred() -> tuple[dict, str, bool]:
    return fred.public_many(US_IDS, start=f"{date.today().year - 11}-01-01")


def p_fed(c: dict) -> dict | None:
    if c["iso3"] != "USA":
        return None
    obs, ing, stale = us_fred()
    meta = {}
    try:
        meta = fred.meta_many(["GDPC1MD"]).get("GDPC1MD") or {}
    except SourceError:
        pass
    last = (meta.get("last_updated") or "")[:10] or None
    box = new_box("fed", "Federal Reserve SEP (median)", "official", last, f"SEP {last[:7]}" if last else "SEP", CONTRIBUTORS["fed"][2])
    _stamp(box, ing, stale)
    for sid, row, basis, fl in (("GDPC1MD", "gdp", "q4q4", ()), ("UNRATEMD", "unemp", "q4", ()), ("PCECTPIMD", "cpi", "q4q4", ("pce",)),
                                ("JCXFEMD", "core", "q4q4", ("pce",)), ("FEDTARMD", "policy", "eop", ())):
        for d, v in obs.get(sid) or []:
            put(box, "A", row, d[:4], basis, v, *fl)
    return box if box["A"] else None


def _fred_avg_prev(obs: dict, sid: str, year: int, per_year: int) -> float | None:
    return periods([(d, v) for d, v in obs.get(sid) or []], "A", "avg", per_year).get(str(year))


def _vintage_ratio(spf_level: float | None, obs: dict, sid: str, quarter: str, per_year: int) -> float | None:
    """The SPF's known quarter (column 1) over today's FRED level for it, when they agree within 1% (same base year), else
    None. Multiplying today's FRED base by it puts the base in the survey's data vintage, so a level revision published
    after the survey cancels out of the survey-year growth."""
    fq = periods([(d, v) for d, v in obs.get(sid) or []], "Q", "avg", per_year).get(quarter)
    if not (spf_level and fq):
        return None
    r = spf_level / fq
    return r if abs(r - 1) < 0.01 else None


def p_spf(c: dict) -> dict | None:
    if c["iso3"] != "USA":
        return None
    lv, ing, stale = spf_philly.spf_levels()
    gr, ing2, stale2 = spf_philly.spf_growth()
    rnd = spf_philly.latest_round(lv)
    if not rnd:
        return None
    box = new_box("spf", f"Philadelphia Fed SPF {rnd[:4]} Q{rnd[5]} (median)", "private", spf_philly.round_date(rnd), f"{rnd[:4]} Q{rnd[5]}", spf_philly.SPF_PAGE)
    _stamp(box, ing, stale)
    _stamp(box, ing2, stale2)
    ry = int(rnd[:4])
    years = {k: str(ry + i) for i, k in enumerate("ABCD")}
    try:
        obs, ing3, st3 = us_fred()
        _stamp(box, ing3, st3)
    except SourceError:
        obs = {}
    known_q = qshift(rnd, -1)
    for var, row, sid, per in (("RGDP", "gdp", "GDPC1", 4), ("RCONSUM", "gdp_cons", "PCECC96", 4), ("INDPROD", "ip", "INDPRO", 12)):
        x = (lv.get(var) or {}).get(rnd) or {}
        ratio = _vintage_ratio(x.get("1"), obs, sid, known_q, per)
        avg = _fred_avg_prev(obs, sid, ry - 1, per) if ratio else None
        prev = avg * ratio if avg is not None else None
        for k in "ABCD":
            if k not in x:
                break
            v = growth(x[k], prev)
            put(box, "A", row, years[k], "avg", v, *(("derived",) if k == "A" else ()))
            prev = x[k]
    for var, row, basis in (("HOUSING", "housing", "avg"), ("CPI", "cpi", "q4q4"), ("CORECPI", "core", "q4q4"), ("UNEMP", "unemp", "avg"),
                            ("TBILL", "r3m", "avg"), ("TBOND", "y10", "avg")):
        x = (lv.get(var) or {}).get(rnd) or {}
        for k, y in years.items():
            put(box, "A", row, y, basis, x.get(k))
    # quarters: column k is the round's quarter shifted by k-2 (column 1 is the known quarter before the survey)
    qs = {str(k): qshift(rnd, k - 2) for k in range(2, 7)}
    for var, row in (("RGDP", "gdp"), ("INDPROD", "ip")):
        x = (gr.get(var) or {}).get(rnd) or {}
        for k, q in qs.items():
            if x.get(k) is not None:
                put(box, "Q", row, q, "saar", x[k])
                put(box, "Q", row, q, "qoq", qoq_from_saar(x[k]))
    for var, row in (("HOUSING", "housing"), ("UNEMP", "unemp"), ("TBILL", "r3m"), ("TBOND", "y10")):
        x = (lv.get(var) or {}).get(rnd) or {}
        for k, q in qs.items():
            put(box, "Q", row, q, "qavg", x.get(k))
    for var, row, sid in (("CPI", "cpi", "CPIAUCSL"), ("CORECPI", "core", "CPILFESL")):
        x = (lv.get(var) or {}).get(rnd) or {}
        saar = {q: x[k] for k, q in qs.items() if x.get(k) is not None}
        for q, v in saar.items():
            put(box, "Q", row, q, "saar", v)
        levels = periods([(d, v) for d, v in obs.get(sid) or []], "Q", "avg", 12)
        levels = {q: v for q, v in levels.items() if q <= known_q}
        for q, v in chain_yoy(levels, saar, list(saar)).items():
            put(box, "Q", row, q, "yoy", v, "derived")
    return box


def p_liv(c: dict) -> dict | None:
    if c["iso3"] != "USA":
        return None
    d, ing, stale = spf_philly.livingston()
    day = max((dd for per in d.values() for dd in per), default=None)
    if not day:
        return None
    box = new_box("liv", f"Livingston Survey {day[:7]} (median)", "private", day, day[:7], spf_philly.LIV_PAGE)
    _stamp(box, ing, stale)
    y = int(day[:4])
    cols = [("BY", y - 1), ("ZY", y), ("1Y", y + 1), ("2Y", y + 2)]
    for var, row in (("RGDPX", "gdp"), ("CPI", "cpi"), ("IP", "ip")):
        x = (d.get(var) or {}).get(day) or {}
        for (k0, _), (k1, y1) in zip(cols, cols[1:]):
            put(box, "A", row, str(y1), "avg", growth(x.get(k1), x.get(k0)))
    for var, row in (("TPHS", "housing"), ("UNPR", "unemp")):
        x = (d.get(var) or {}).get(day) or {}
        for k, yy in cols[1:]:
            put(box, "A", row, str(yy), "avg", x.get(k))
    return box


def p_ecbspf(c: dict) -> dict | None:
    if c["iso3"] != "EMU":
        return None
    pts, ing, stale = ecb_spf.spf_points()
    rnd = ecb_spf.latest_spf_round(pts)
    if not rnd:
        return None
    box = new_box("ecbspf", f"ECB SPF {rnd[:4]} Q{rnd[5]} (mean)", "private", ecb_spf.round_date(rnd), f"{rnd[:4]} Q{rnd[5]}", ecb_spf.SPF_PAGE)
    _stamp(box, ing, stale)
    for topic, row in (("RGDP", "gdp"), ("HICP", "cpi"), ("CORE", "core"), ("UNEM", "unemp")):
        for h, per in (pts.get(topic) or {}).items():
            if re.fullmatch(r"\d{4}", h) and per.get(rnd) is not None:
                put(box, "A", row, h, "avg", per[rnd], *(("hicp_xfe",) if topic == "CORE" else ()))
    return box


# BCB Focus: (Indicador, IndicadorDetalhe) → row, basis, flags
FOCUS_A = {("PIB Total", None): ("gdp", "avg", ()), ("PIB Despesa de consumo das famílias", None): ("gdp_cons", "avg", ()),
           ("PIB Despesa de consumo da administração pública", None): ("gdp_gov", "avg", ()),
           ("PIB Formação Bruta de Capital Fixo", None): ("gdp_inv", "avg", ()), ("PIB Exportação de bens e serviços", None): ("gdp_exp", "avg", ()),
           ("PIB Importação de bens e serviços", None): ("gdp_imp", "avg", ()), ("PIB Agropecuária", None): ("gdp_agri", "avg", ()),
           ("PIB Indústria", None): ("gdp_ind", "avg", ()), ("PIB Serviços", None): ("gdp_serv", "avg", ()), ("IPCA", None): ("cpi", "decdec", ()),
           ("Taxa de desocupação", None): ("unemp", "q4", ()), ("Resultado nominal", None): ("budget", "ann", ("psc",)),
           ("Dívida bruta do governo geral", None): ("debt", "ann", ("dbgg",)), ("Selic", None): ("policy", "eop", ()), ("Câmbio", None): ("fx", "eop", ())}
FOCUS_TOP5 = {"PIB Total": ("gdp", "avg"), "IPCA": ("cpi", "decdec"), "Taxa de desocupação": ("unemp", "q4"), "Selic": ("policy", "eop"),
              "Câmbio": ("fx", "eop")}


def _focus_latest(entity: str, extra: str, select: str) -> tuple[list[dict], str, bool]:
    """Rows of the latest survey date of a Focus entity (looked for in the last three weeks)."""
    d0 = (date.today() - timedelta(days=21)).isoformat()

    def fetch():
        rows = bcb_olinda.focus(entity, f"Data ge '{d0}'{extra}", select)
        if not rows:
            raise SourceError(bcb_olinda.SOURCE_FOCUS, f"{entity}: sem pesquisa recente / no recent survey")
        last = max(r["Data"] for r in rows)
        return [r for r in rows if r["Data"] == last]
    return cached(f"ecfc:focus:{entity}", TTL_FOCUS, fetch)


def focus_ref(ref: str) -> str | None:
    """'4/2026' → '2026Q4'; '2027' → '2027'."""
    m = re.fullmatch(r"(\d)/(\d{4})", ref or "")
    if m:
        return f"{m.group(2)}Q{m.group(1)}"
    return ref if re.fullmatch(r"\d{4}", ref or "") else None


def _ipca_quarters() -> dict[str, float]:
    """Accumulated IPCA change of each complete quarter (BCB SGS 433, monthly % change)."""
    s = bcb.series("433", 11)
    groups: dict[str, list[float]] = {}
    for o in s.get("obs") or []:
        if o.get("value") is not None:
            groups.setdefault(qkey(date.fromisoformat(o["date"][:10])), []).append(o["value"])
    out = {}
    for q, xs in groups.items():
        if len(xs) == 3:
            acc = 1.0
            for x in xs:
                acc *= 1 + x / 100.0
            out[q] = (acc - 1) * 100.0
    return out


def p_focus(c: dict) -> dict | None:
    if c["iso3"] != "BRA":
        return None
    rows, ing, stale = _focus_latest("ExpectativasMercadoAnuais", " and baseCalculo eq 0",
                                     "Indicador,IndicadorDetalhe,Data,DataReferencia,Mediana,numeroRespondentes")
    day = rows[0]["Data"] if rows else None
    box = new_box("focus", f"BCB Focus {day} (median)", "private", day, day, bcb_olinda.URL_FOCUS)
    _stamp(box, ing, stale)
    ngdpd = {}
    try:
        w, _, _ = _weo("NGDPD")
        ngdpd = w.get("BRA") or {}
    except SourceError:
        pass
    resp = {}
    for r in rows:
        y = focus_ref(r.get("DataReferencia"))
        spec = FOCUS_A.get((r.get("Indicador"), r.get("IndicadorDetalhe")))
        if y and spec:
            put(box, "A", spec[0], y, spec[1], r.get("Mediana"), *spec[2])
            resp.setdefault(spec[0], {})[y] = r.get("numeroRespondentes")
        if y and r.get("Indicador") == "Conta corrente" and ngdpd.get(y):
            put(box, "A", "ca", y, "ann", r["Mediana"] / ngdpd[y] * 100.0, "derived")
    box["respondents"] = resp
    try:
        qrows, ing2, st2 = _focus_latest("ExpectativasMercadoTrimestrais", " and baseCalculo eq 0", "Indicador,Data,DataReferencia,Mediana")
        _stamp(box, ing2, st2)
    except SourceError:
        qrows = []
    ipca = {}
    for r in qrows:
        q, ind = focus_ref(r.get("DataReferencia")), r.get("Indicador")
        if not q:
            continue
        if ind == "PIB Total":
            put(box, "Q", "gdp", q, "yoy", r.get("Mediana"))
        elif ind == "Taxa de desocupação":
            put(box, "Q", "unemp", q, "qavg", r.get("Mediana"))
        elif ind == "Câmbio":
            put(box, "Q", "fx", q, "eop", r.get("Mediana"))
        elif ind == "IPCA" and r.get("Mediana") is not None:
            ipca[q] = r["Mediana"]
    if ipca:
        try:
            actual = _ipca_quarters()
        except SourceError:
            actual = {}
        cur = qkey(date.today())
        merged = {**{q: v for q, v in actual.items() if q < cur}, **{q: v for q, v in ipca.items() if q >= cur or q not in actual}}
        for q in ipca:
            chain = [merged.get(qshift(q, -k)) for k in range(4)]
            if all(x is not None for x in chain):
                acc = 1.0
                for x in chain:
                    acc *= 1 + x / 100.0
                put(box, "Q", "cpi", q, "yoy", (acc - 1) * 100.0, "derived")
    return box if box["A"] or box["Q"] else None


def p_top5(c: dict) -> dict | None:
    if c["iso3"] != "BRA":
        return None
    rows, ing, stale = _focus_latest("ExpectativasMercadoTop5Anuais", "", "Indicador,Data,DataReferencia,tipoCalculo,Mediana")
    day = rows[0]["Data"] if rows else None
    box = new_box("top5", f"BCB Focus Top 5 {day}", "private", day, day, bcb_olinda.URL_FOCUS)
    _stamp(box, ing, stale)
    tipo = top5_ranking(rows)
    box["ranking"] = {FOCUS_TOP5[k][0]: TOP5_TIPO[t] for k, t in tipo.items() if k in FOCUS_TOP5}
    for r in rows:
        spec, y = FOCUS_TOP5.get(r.get("Indicador")), focus_ref(r.get("DataReferencia"))
        if spec and y and r.get("tipoCalculo") == tipo.get(r.get("Indicador")):
            put(box, "A", spec[0], y, spec[1], r.get("Mediana"))
    return box if box["A"] else None


TOP5_TIPO = {"M": ["médio prazo", "medium term"], "C": ["curto prazo", "short term"], "L": ["longo prazo", "long term"]}


def top5_ranking(rows: list[dict]) -> dict[str, str]:
    """Which Top 5 ranking to read per indicator: medium term (M) when published, else short (C), else long term (L)."""
    have: dict[str, set] = {}
    for r in rows:
        have.setdefault(r.get("Indicador"), set()).add(r.get("tipoCalculo"))
    return {k: next(t for t in "MCL" if t in v) for k, v in have.items() if v & set("MCL")}


def p_nat(c: dict) -> dict | None:
    """National actual data: FRED (United States), BCB SGS 432 (Selic target), FRED H.10 exchange rates."""
    box = new_box("nat", "National data", "actual", date.today().isoformat())
    box["series"] = {}
    errors = []
    if c["iso3"] == "USA":
        try:
            obs, ing, stale = us_fred()
            _stamp(box, ing, stale)
            o = lambda sid: [(d, v) for d, v in obs.get(sid) or []]  # noqa: E731
            gdp_a = periods(o("GDPC1"), "A", "avg", 4)
            for y, v in gdp_a.items():
                put(box, "A", "gdp", y, "avg", growth(v, gdp_a.get(str(int(y) - 1))))
            gq = periods(o("GDPC1"), "Q", "avg", 4)
            for q, v in gq.items():
                if gq.get(qshift(q, -1)):
                    put(box, "Q", "gdp", q, "qoq", growth(v, gq[qshift(q, -1)]))
                    put(box, "Q", "gdp", q, "saar", saar_from_qoq(growth(v, gq[qshift(q, -1)])))
                put(box, "Q", "gdp", q, "yoy", growth(v, gq.get(qshift(q, -4))))
            for sid, row in (("INDPRO", "ip"), ("CPIAUCSL", "cpi"), ("CPILFESL", "core")):
                a, qq = periods(o(sid), "A", "avg", 12), periods(o(sid), "Q", "avg", 12)
                for y, v in a.items():
                    put(box, "A", row, y, "avg", growth(v, a.get(str(int(y) - 1))))
                for q, v in qq.items():
                    put(box, "Q", row, q, "yoy", growth(v, qq.get(qshift(q, -4))))
                    if qq.get(qshift(q, -1)):
                        put(box, "Q", row, q, "saar", saar_from_qoq(growth(v, qq[qshift(q, -1)])))
            for sid, row, scale in (("HOUST", "housing", 1000.0), ("UNRATE", "unemp", 1.0), ("TB3MS", "r3m", 1.0), ("GS10", "y10", 1.0)):
                for y, v in periods(o(sid), "A", "avg", 12).items():
                    put(box, "A", row, y, "avg", v / scale)
                for q, v in periods(o(sid), "Q", "avg", 12).items():
                    put(box, "Q", row, q, "qavg", v / scale)
            for y, v in periods(o("DFEDTARU"), "A", "eop", None).items():
                put(box, "A", "policy", y, "eop", v)
            for q, v in periods(o("DFEDTARU"), "Q", "avg", None).items():
                put(box, "Q", "policy", q, "qavg", v)
            box["series"].update({"gdp": "FRED:GDPC1", "ip": "FRED:INDPRO", "housing": "FRED:HOUST", "cpi": "FRED:CPIAUCSL", "core": "FRED:CPILFESL",
                                  "unemp": "FRED:UNRATE", "policy": "FRED:DFEDTARU", "r3m": "FRED:TB3MS", "y10": "FRED:GS10"})
        except SourceError as e:
            errors.append(f"FRED: {e}")
    if c["iso3"] == "BRA":
        try:
            s = bcb.series("432", 11)
            ob = [(x["date"], x["value"]) for x in s.get("obs") or []]
            for y, v in periods(ob, "A", "eop", None).items():
                put(box, "A", "policy", y, "eop", v)
            for q, v in periods(ob, "Q", "avg", None).items():
                put(box, "Q", "policy", q, "qavg", v)
            _stamp(box, s.get("ingested_at"), s.get("stale"))
            box["series"]["policy"] = "SGS:432"
        except (SourceError, LookupError) as e:
            errors.append(f"BCB SGS: {e}")
        try:
            brazil_actuals(box)
        except (SourceError, LookupError) as e:
            errors.append(f"BCB SGS: {e}")
    spec = FX_FRED.get(c.get("ccy") or "")
    if spec:
        sid, usd_per_unit = spec
        try:
            obs, ing, stale = fred.public_many([sid], start=f"{date.today().year - 11}-01-01")
            _stamp(box, ing, stale)
            ob = [(d, v) for d, v in obs.get(sid) or []]
            conv = (lambda v: v if (usd_per_unit == (c["ccy"] in USD_QUOTED)) else 1.0 / v)  # noqa: E731
            for y, v in periods(ob, "A", "eop", 12).items():
                put(box, "A", "fx", y, "eop", conv(v))
            for q, v in periods(ob, "Q", "eop", 12).items():
                put(box, "Q", "fx", q, "eop", conv(v))
            box["series"]["fx"] = f"FRED:{sid}"
        except SourceError as e:
            errors.append(f"FRED H.10: {e}")
    if c["iso3"] != "USA":
        try:
            obs, ing, stale, ids = mei_rates(c)
            if ids:
                _stamp(box, ing, stale)
                for row, sid in (("y10", ids[0]), ("r3m", ids[1])):
                    ob = [(d, v) for d, v in obs.get(sid) or []]
                    for y, v in periods(ob, "A", "avg", 12).items():
                        put(box, "A", row, y, "avg", v)
                    for q, v in periods(ob, "Q", "avg", 12).items():
                        put(box, "Q", row, q, "qavg", v)
                    if ob:
                        box["series"][row] = f"FRED:{sid}"
        except SourceError as e:
            if "404" not in str(e):  # FRED answers 404 when it has neither series for the country
                errors.append(f"FRED MEI: {e}")
    box["errors"] = errors
    return box if box["A"] or box["Q"] else None


def brazil_actuals(box: dict) -> None:
    """IBGE data through BCB SGS: GDP (22099, quarterly volume index, not seasonally adjusted), unemployment (24369,
    PNAD Contínua; the rolling quarter ending in March, June, September, December is the calendar quarter) and IPCA (433)."""
    gdp = bcb.series("22099", 11)
    lv = {qkey(date.fromisoformat(o["date"][:10])): o["value"] for o in gdp.get("obs") or [] if o.get("value") is not None}
    for q, v in lv.items():
        put(box, "Q", "gdp", q, "yoy", growth(v, lv.get(qshift(q, -4))))
    ya = {}
    for q, v in lv.items():
        ya.setdefault(q[:4], []).append(v)
    ya = {y: sum(xs) for y, xs in ya.items() if len(xs) == 4}
    for y, v in ya.items():
        put(box, "A", "gdp", y, "avg", growth(v, ya.get(str(int(y) - 1))))
    un = bcb.series("24369", 11)
    uq = {qkey(date.fromisoformat(o["date"][:10])): o["value"] for o in un.get("obs") or []
          if o.get("value") is not None and o["date"][5:7] in ("03", "06", "09", "12")}
    for q, v in uq.items():
        put(box, "Q", "unemp", q, "qavg", v)
    ua = {}
    for q, v in uq.items():
        ua.setdefault(q[:4], []).append(v)
    for y, xs in ua.items():
        if len(xs) == 4:
            put(box, "A", "unemp", y, "avg", sum(xs) / 4)
    ipca = _ipca_quarters()
    for q in ipca:
        chain = [ipca.get(qshift(q, -k)) for k in range(4)]
        if all(x is not None for x in chain):
            acc = 1.0
            for x in chain:
                acc *= 1 + x / 100.0
            put(box, "Q", "cpi", q, "yoy", (acc - 1) * 100.0)
            if q.endswith("Q4"):
                put(box, "A", "cpi", q[:4], "decdec", (acc - 1) * 100.0)
    for x in (gdp, un):
        _stamp(box, x.get("ingested_at"), x.get("stale"))
    box["series"].update({"gdp": "SGS:22099", "unemp": "SGS:24369", "cpi": "SGS:433"})


def mei_rates(c: dict) -> tuple[dict, str | None, bool, list[str]]:
    """Monthly 10-year and 3-month rates of a country (OECD Main Economic Indicators on FRED: IRLTLT01ccM156N,
    IR3TIB01ccM156N; EZ for the euro area). Ids FRED does not know come back empty."""
    cc = "EZ" if c["iso3"] == "EMU" else c.get("iso2")
    if not cc or c["iso3"] == "WLD":
        return {}, None, False, []
    ids = [f"IRLTLT01{cc}M156N", f"IR3TIB01{cc}M156N"]
    obs, ing, stale = fred.public_many(ids, start=f"{date.today().year - 11}-01-01")
    return obs, ing, stale, ids


PROVIDERS = {"nat": p_nat, "imf": p_imf, "oecd": p_oecd, "ec": p_ec, "ecb": p_ecb, "fed": p_fed, "spf": p_spf, "liv": p_liv,
             "ecbspf": p_ecbspf, "focus": p_focus, "top5": p_top5}


def gather(c: dict) -> tuple[dict[str, dict], dict[str, str]]:
    """Every provider's box for a country (in parallel), and the errors of those that failed."""
    boxes, errors = {}, {}

    def run(pid):
        try:
            return pid, PROVIDERS[pid](c), None
        except (SourceError, LookupError, ValueError, KeyError, TypeError, ZeroDivisionError, OSError) as e:
            return pid, None, f"{type(e).__name__}: {e}" if not isinstance(e, SourceError) else str(e)
    with ThreadPoolExecutor(max_workers=6) as ex:
        for pid, box, err in ex.map(admission.carry(run), list(PROVIDERS)):
            if err:
                errors[pid] = err
            elif box:
                boxes[pid] = box
                for e in box.get("errors") or []:
                    errors[f"{pid}:{e.split(':')[0]}"] = e
    return boxes, errors


# ------------------------------------------------------------------ composition (pure)

def canon(row: str, freq: str, iso3: str) -> str:
    if freq == "A":
        return "decdec" if row == "cpi" and iso3 in DECDEC else CANON_A[row]
    if row == "gdp":
        return GDP_Q.get(iso3, "yoy")
    return CANON_Q[row]


def pick(cands, want: str, accept: set, forecast: bool = True):
    """(value, basis, flags, match) of the candidate fitting the canonical basis: exact, compatible, else the first one
    (mismatch). None without candidates."""
    if not cands:
        return None
    for match, ok in (("exact", lambda b: b == want), ("compat", lambda b: b in accept)):
        for b, v, fl in cands:
            if ok(b):
                return v, b, fl if forecast else tuple(f for f in fl if f not in FORECAST_ONLY_FLAGS), match
    b, v, fl = cands[0]
    return v, b, fl if forecast else tuple(f for f in fl if f not in FORECAST_ONLY_FLAGS), "mismatch"


def actual_ok(box: dict, period: str, lag: int) -> bool:
    if box["id"] == "nat":
        return True
    d = as_date(box.get("as_of"))
    return bool(d) and period_end(period) + timedelta(days=lag) <= d


def why_excluded(basis: str, flags: tuple, match: str) -> str | None:
    """Why a value stays out of the composite: another measure or a technical assumption first, then another definition."""
    bad = [f for f in flags if not FLAGS.get(f, (True,))[0]]
    if bad:
        return bad[0]
    return f"basis:{basis}" if match == "mismatch" else None


def note_for(code: str) -> list[str]:
    if code.startswith("basis:"):
        b = BASIS.get(code[6:], (code[6:], code[6:]))
        return [f"outra definição: {b[0]}", f"another definition: {b[1]}"]
    pt, en = FLAGS.get(code, (True, (code, code)))[1]
    return [pt, en]


def r4(v):
    return None if v is None else round(v, 4)


def build_cell(row: str, period: str, freq: str, kind: str, boxes: dict, mode: str, kinds: str, want: str, accept: set) -> dict:
    lag = ROW[row][7 if freq == "A" else 8]
    if kind == "actual":
        for pid in (ACTUAL_ORDER_EMU if boxes.get("ecb") else ACTUAL_ORDER):
            b = boxes.get(pid)
            if not b or not actual_ok(b, period, lag):
                continue
            hit = pick(b[freq].get(row, {}).get(period), want, accept, forecast=False)
            if hit and hit[3] != "mismatch" and not why_excluded(hit[1], hit[2], hit[3]):
                cell = {"value": r4(hit[0]), "kind": "actual", "n": None, "min": None, "max": None, "contributors": {}, "source": pid}
                notes = [note_for(f) for f in hit[2]] + ([note_for(f"basis:{hit[1]}")] if hit[3] == "compat" else [])
                if notes:
                    cell["notes"] = notes
                return cell
        was_actual, kind = True, "estimate"
    else:
        was_actual = False
    vals, excl, notes = {}, {}, []
    for pid, b in boxes.items():
        if pid == "nat" or (mode != "composite" and pid != mode):
            continue
        if mode == "composite" and kinds != "all" and b["kind"] != kinds:
            continue
        hit = pick(b[freq].get(row, {}).get(period), want, accept)
        if not hit:
            continue
        v, basis, fl, match = hit
        why = why_excluded(basis, fl, match)
        if why and mode == "composite":
            excl[pid] = {"value": r4(v), "why": why}
            continue
        vals[pid] = v
        for f in fl:
            if f in FLAGS and note_for(f) not in notes:
                notes.append(note_for(f))
        if why or match == "compat":
            notes.append(note_for(f"basis:{basis}") if match != "exact" else note_for(why))
    xs = list(vals.values())
    if was_actual and not xs:
        kind = "actual"
    cell = {"value": r4(statistics.median(xs)) if xs else None, "kind": kind, "n": len(xs),
            "min": r4(min(xs)) if xs else None, "max": r4(max(xs)) if xs else None, "contributors": {k: r4(v) for k, v in vals.items()}}
    if excl:
        cell["excluded"] = excl
    if notes:
        cell["notes"] = notes
    if not xs:
        cell["why"] = (["só há valores com outra definição ou premissas técnicas (veja excluded)",
                        "only values with another definition or technical assumptions (see excluded)"] if excl else
                       ["sem dado publicado nas fontes usadas", "no published value in the sources used"] if kind == "actual" else
                       ["nenhum contribuinte cobre esta célula", "no contributor covers this cell"])
    return cell


def columns(freq: str, boxes: dict, today: date, mode: str) -> list[dict]:
    if freq == "A":
        cy = today.year
        keys = [str(y) for y in range(cy - 8, cy + 2)]
        for extra in (cy + 2, cy + 3):
            if any(str(extra) in (b["A"].get(r) or {}) for pid, b in boxes.items() if pid != "nat" and (mode == "composite" or pid == mode)
                   for r in ("gdp", "cpi", "unemp", "ip", "housing", "policy")):
                keys.append(str(extra))
            else:
                break
        return [{"key": k, "label": k, "kind": date_kind(k, ROW["gdp"][7], today)} for k in keys]
    cq = qkey(today)
    keys = [qshift(cq, k) for k in range(-4, 6)]
    for k in (6, 7):
        q = qshift(cq, k)
        if any(q in (b["Q"].get(r) or {}) for pid, b in boxes.items() if pid != "nat" and (mode == "composite" or pid == mode) for r in ("gdp", "cpi", "unemp")):
            keys.append(q)
        else:
            break
    return [{"key": k, "label": qlabel(k), "kind": date_kind(k, ROW["gdp"][8], today)} for k in keys]


def compose(c: dict, boxes: dict, freq: str, mode: str, kinds: str, today: date) -> dict:
    cols = columns(freq, boxes, today, mode)
    sections, omitted = [], []
    for sid, pt, en in SECTIONS:
        rows = []
        for rid, sec, parent, lpt, len_, unit, digits, lag_a, lag_q in ROWS:
            if sec != sid:
                continue
            if rid == "fx" and not fx_pair(c.get("ccy")):
                continue
            want = canon(rid, freq, c["iso3"])
            accept = ACCEPT.get((freq, want), set())
            label = [lpt, len_]
            if freq == "Q" and rid == "gdp":
                label = list(Q_GDP_LABEL[want])
            elif freq == "Q" and rid in Q_LABEL:
                label = list(Q_LABEL[rid])
            if rid == "fx":
                label = [f"Câmbio: {fx_pair(c['ccy'])}", f"Currency: {fx_pair(c['ccy'])}"]
            cells = [build_cell(rid, col["key"], freq, date_kind(col["key"], lag_a if freq == "A" else lag_q, today), boxes, mode, kinds, want, accept)
                     for col in cols]
            has = any(x["value"] is not None for x in cells)
            if not has:
                omitted.append({"id": rid, "label": label, "parent": parent,
                                "why": ["nenhuma fonte usada cobre este indicador para este país", "no source used covers this indicator for this country"]})
                continue
            used = [x["source"] for x in cells if x.get("source")]
            series = next((boxes[s].get("series", {}).get(rid) for s in reversed(used) if boxes.get(s)), None)
            rows.append({"id": rid, "label": label, "unit": unit, "digits": digits, "parent": parent, "expandable": False,
                         "definition": list(BASIS[want]), "basis": want, "series": series, "cells": cells})
        for r in rows:
            r["expandable"] = any(x["parent"] == r["id"] for x in rows)
        if rows:
            sections.append({"id": sid, "label": [pt, en], "rows": rows})
    return {"columns": cols, "sections": sections, "omitted_rows": omitted}


# ------------------------------------------------------------------ recession probability

def recession_prob(c: dict) -> dict | None:
    iso3 = c["iso3"]
    alts = []
    if iso3 == "USA":
        try:
            rows, ing, _ = recession.nyfed_model()
            last = recession.latest_prob(rows)
        except SourceError:
            last = None
        try:
            pr, _, _ = spf_philly.spf_prob()
            rnd = max(pr, key=lambda r: (int(r[:4]), int(r[5]))) if pr else None
            if rnd and pr[rnd].get("5") is not None:
                alts.append({"value": round(pr[rnd]["5"], 2), "kind": "survey", "source": "Philadelphia Fed SPF (RECESS5, mean)",
                             "horizon": qshift(rnd, 4), "definition": ["probabilidade média de PIB real em queda no trimestre",
                                                                       "mean probability of negative real GDP growth in the quarter"]})
        except SourceError:
            pass
        mk = recession.market("USA")
        if mk:
            alts.append({**_market_out(mk)})
        if last:
            return {"value": round(last["value"], 2), "unit": "%", "kind": "model", "horizon": last["target"][:7],
                    "source": "NY Fed yield-curve model", "url": recession.PAGE, "as_of": last["spread_month"][:7],
                    "definition": ["probit do spread 10a–3m (Treasuries): probabilidade de recessão nos EUA daqui a 12 meses",
                                   "probit on the 10y–3m Treasury spread: probability of a US recession twelve months ahead"],
                    "alternatives": alts}
        return alts[0] if alts else None
    if iso3 == "EMU":
        try:
            pts, _, _ = ecb_spf.spf_points()
            rnd = ecb_spf.latest_spf_round(pts)
            hz = str(int(rnd[:4]) + 1)
            bins, _, _ = ecb_spf.spf_bins("RGDP", hz)
            p = ecb_spf.prob_negative(bins)
            if p is not None:
                return {"value": round(p, 2), "unit": "%", "kind": "survey", "horizon": hz, "source": f"ECB SPF {bins['round']}",
                        "url": ecb_spf.SPF_PAGE, "as_of": bins["round"],
                        "definition": [f"probabilidade média de crescimento do PIB real da zona do euro abaixo de zero em {hz}",
                                       f"mean probability that euro-area real GDP growth in {hz} is below zero"], "alternatives": alts}
        except (SourceError, TypeError, ValueError):
            pass
    mk = recession.market(iso3) if iso3 not in ("WLD",) else None
    if mk:
        return {**_market_out(mk), "alternatives": alts}
    model = spread_model(c)
    if model:
        return {**model, "alternatives": alts}
    return {"value": None, "unit": "%", "kind": None, "horizon": None, "source": None, "alternatives": alts,
            "why": ["sem mercado de previsão aberto nem curva de juros (10a e 3m) na FRED para este país",
                    "no open prediction market and no 10y/3m rates on FRED for this country"]}


def _market_out(mk: dict) -> dict:
    venue = "Polymarket" if mk.get("venue") == "polymarket" else "Kalshi"
    year = mk.get("year") or (re.search(r"\b(20\d\d)\b", mk.get("question") or "") or [None, None])[1]
    return {"value": mk["value"], "unit": "%", "kind": "market", "horizon": year or mk.get("close"), "close": mk.get("close"), "source": venue,
            "url": mk.get("url"),
            "definition": [f"preço do mercado de previsão: \"{mk.get('question')}\"", f"prediction-market price: \"{mk.get('question')}\""]}


def spread_model(c: dict) -> dict | None:
    try:
        obs, _, _, ids = mei_rates(c)
    except SourceError:
        return None
    if not ids:
        return None
    lt, st = dict(obs.get(ids[0]) or []), dict(obs.get(ids[1]) or [])
    common = sorted(set(lt) & set(st))
    if not common:
        return None
    d = common[-1]
    if (date.today() - date.fromisoformat(d[:7] + "-01")).days > SPREAD_MAX_AGE:
        # the OECD MEI copies on FRED of some countries stopped years ago: an old spread is not today's probability
        return {"value": None, "unit": "%", "kind": None, "horizon": None, "source": None, "as_of": d[:7],
                "why": [f"curva de juros 10a/3m na FRED parou em {d[:7]}", f"10y/3m rates on FRED stop at {d[:7]}"]}
    spread = lt[d] - st[d]
    return {"value": round(recession.probit(spread), 2), "unit": "%", "kind": "model", "horizon": f"{int(d[:4]) + 1}{d[4:7]}",
            "source": "PersonalBB model (NY Fed coefficients)", "url": recession.PAGE, "as_of": d[:7], "spread": round(spread, 3),
            "definition": ["modelo: probit do spread 10a–3m do país com os coeficientes do NY Fed para os EUA (não estimado para este país)",
                           "model: probit on the country's 10y–3m spread with the NY Fed's US coefficients (not estimated for this country)"]}


# ------------------------------------------------------------------ vintages kept here (sources that do not archive their own)

def keep_vintages(c: dict, boxes: dict) -> None:
    """The first time an edition of IMF / OECD / EC / Fed SEP is seen for a country, keep its annual values that match the
    rows' definitions (for the forecast-evolution chart; these sources publish only their latest edition)."""
    for pid in ("imf", "oecd", "ec", "fed"):
        b = boxes.get(pid)
        tag = b and (b.get("edition") or b.get("as_of"))
        if not tag:
            continue
        key = f"ecfc:vint:{pid}:{c['iso3']}:{tag}"
        if store.kv_get(key):
            continue
        snap = {}
        for row, per in b["A"].items():
            want = canon(row, "A", c["iso3"])
            for p, cands in per.items():
                hit = pick(cands, want, ACCEPT.get(("A", want), set()))
                if hit and not why_excluded(hit[1], hit[2], hit[3]):
                    snap.setdefault(row, {})[p] = round(hit[0], 4)
        store.kv_set(key, json.dumps({"as_of": b.get("as_of"), "first_seen": date.today().isoformat(), "values": snap}))


def stored_vintages(pid: str, iso3: str) -> list[dict]:
    rows = store.rows("SELECT k, v FROM kv WHERE k LIKE ?", (f"ecfc:vint:{pid}:{iso3}:%",))
    out = []
    for r in rows:
        try:
            out.append(json.loads(r["v"]))
        except (ValueError, TypeError, KeyError):
            continue
    return sorted(out, key=lambda x: x.get("as_of") or x.get("first_seen") or "")


# ------------------------------------------------------------------ routes

def _params(q: dict) -> tuple[dict, str, str, str]:
    c = resolve(q.get("country") or "USA")
    freq = (q.get("freq") or "A").upper()
    if freq not in ("A", "Q"):
        raise ValueError("freq: A | Q / freq: A | Q")
    kinds = (q.get("kind") or "all").lower()
    if kinds not in ("all", "private", "official"):
        raise ValueError("kind: all | private | official / kind: all | private | official")
    mode = (q.get("contributor") or "composite").lower()
    if mode not in ("composite", *CONTRIBUTORS):
        raise ValueError(f"contributor: composite | {' | '.join(CONTRIBUTORS)} / contributor: composite | {' | '.join(CONTRIBUTORS)}")
    return c, freq, kinds, mode


def contributor_list(boxes: dict, errors: dict, today: date) -> list[dict]:
    out = []
    for pid, (name, kind, url) in CONTRIBUTORS.items():
        b = boxes.get(pid)
        if b:
            d = as_date(b.get("as_of"))
            out.append({"id": pid, "name": b["name"], "kind": kind, "edition": b.get("edition"), "as_of": b.get("as_of"), "url": url,
                        "has_quarterly": bool(b["Q"]), "stale": bool(d and (today - d).days > STALE_DAYS), "ingested_at": b.get("ingested_at")})
        elif pid in errors:
            out.append({"id": pid, "name": name, "kind": kind, "edition": None, "as_of": None, "url": url, "has_quarterly": False,
                        "error": errors[pid]})
    return out


NOTES = [
    ["Composto = mediana dos contribuintes em cada célula com a mesma definição da linha; n = quantos entraram.",
     "Composite = median of the contributors in each cell that share the row's definition; n = how many were used."],
    ["Real: dado nacional (FRED, BCB SGS, FRED H.10) ou o histórico dos conjuntos oficiais (FMI, OCDE, CE, BCE) para períodos encerrados antes da edição; "
     "estimado (e): período encerrado ainda sem o dado completo publicado.",
     "Actual: national data (FRED, BCB SGS, FRED H.10) or the history inside the official datasets (IMF, OECD, EC, ECB) for periods that ended before "
     "the edition; estimate (e): the period is over but its full data are not published yet."],
    ["Câmbio de OCDE é premissa técnica (taxa constante) e fica fora do composto.",
     "OECD exchange rates are technical assumptions (rate held constant) and stay out of the composite."],
]


def h_ecfc(q: dict):
    """Economic forecasts grid of a country: indicator × year (or quarter), composite of contributors or one of them.

    q: country= ISO-3 / ISO-2 / name, EMU (euro area) or WLD; contributor= composite | imf | oecd | ec | ecb | fed | spf | liv | ecbspf | focus | top5; freq= A | Q; kind= all | private | official"""
    c, freq, kinds, mode = _params(q)
    today = date.today()
    if config.MODE == "fixtures":
        return _fixture(c, freq, kinds, mode, today)
    boxes, errors = gather(c)
    if mode != "composite" and mode not in boxes and mode in errors:
        raise SourceError(CONTRIBUTORS[mode][0], errors[mode])  # a failed source is not "no coverage"
    if mode != "composite" and mode not in boxes:
        avail = [p for p in boxes if p != "nat"]
        raise LookupError(f"{mode} não cobre {c['iso3']} (disponíveis: {', '.join(avail) or 'nenhum'}) / "
                          f"{mode} does not cover {c['iso3']} (available: {', '.join(avail) or 'none'})")
    if not any(p != "nat" for p in boxes):
        raise SourceError("ECFC", "; ".join(errors.values()) or "nenhuma fonte respondeu / no source answered")
    grid = compose(c, boxes, freq, mode, kinds, today)
    try:
        keep_vintages(c, boxes)
    except Exception:  # noqa: BLE001  (keeping vintages must never break the grid)
        pass
    try:
        rec = recession_prob(c)
    except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
        rec, errors["recession"] = None, str(e)
    stamps = [b["ingested_at"] for b in boxes.values() if b.get("ingested_at")]
    used = [b["name"] for pid, b in boxes.items() if pid != "nat"]
    notes = list(NOTES)
    if c["iso3"] == "IND":
        notes.append(["Índia: FMI e OCDE usam o ano fiscal (abr.–mar.).", "India: the IMF and the OECD use the fiscal year (Apr–Mar)."])
    if c["iso3"] in DECDEC:
        notes.append(["Inflação anual dez./dez. (como o IPCA); FMI = inflação de fim de período.",
                      "Annual inflation is December over December (as IPCA is quoted); IMF = end-of-period inflation."])
    return {"country": {"iso3": c["iso3"], "iso2": c["iso2"], "name": c["name"]}, "freq": freq, "kind": kinds, "contributor": mode,
            "contributors": contributor_list(boxes, errors, today), **grid, "recession": rec, "notes": notes,
            "sources": {pid: {"name": b["name"], "url": b.get("url"), "as_of": b.get("as_of"), "edition": b.get("edition"),
                              "ingested_at": b.get("ingested_at"), "stale": b.get("stale")} for pid, b in boxes.items()},
            "source": f"Calculado pelo PersonalBB com dados de {', '.join(used)} / Computed by PersonalBB using data from {', '.join(used)}",
            "errors": errors, "ingested_at": min(stamps) if stamps else now_iso(), "stale": any(b.get("stale") for b in boxes.values()),
            "as_of": today.isoformat()}


def h_countries(q: dict):
    """Countries and areas the forecasts screen can show, with the contributors that cover each.

    q: (none)"""
    errors = {}
    cover: dict[str, set] = {}
    names: dict[str, str] = {}
    stamps = []
    if config.MODE == "fixtures":
        cover = {"USA": {"imf", "oecd", "fed", "spf", "liv"}, "BRA": {"imf", "oecd", "focus", "top5"}, "EMU": {"imf", "oecd", "ecb", "ecbspf"}}
    else:
        try:
            d, ing, _ = _weo("NGDP_RPCH")
            stamps.append(ing)
            for code in d:
                cover.setdefault({"EURO": "EMU", "WEOWORLD": "WLD"}.get(code, code), set()).add("imf")
        except SourceError as e:
            errors["imf"] = str(e)
        try:
            cov, ing, _ = oecd_eo.coverage()
            stamps.append(ing)
            for code in cov["areas"]:
                cover.setdefault({"EA17": "EMU", "W": "WLD"}.get(code, code), set()).add("oecd")
        except SourceError as e:
            errors["oecd"] = str(e)
        try:
            a, ing, _ = ameco.load()
            stamps.append(ing)
            for code in a["countries"]:
                if code in ("EA21", "EA20"):
                    cover.setdefault("EMU", set()).add("ec")
                elif len(code) == 3 and code[:2] not in ("EU", "EA", "DA", "DU"):
                    cover.setdefault("ROU" if code == "ROM" else code, set()).add("ec")
        except SourceError as e:
            errors["ec"] = str(e)
        try:
            names = ecst.countries()
        except SourceError:
            names = {}
        for iso3, more in (("USA", {"fed", "spf", "liv"}), ("EMU", {"ecb", "ecbspf"}), ("BRA", {"focus", "top5"})):
            cover.setdefault(iso3, set()).update(more)
    out = []
    for code, ids in cover.items():
        if code in SPECIAL:
            sp = SPECIAL[code]
            iso2, name = sp["iso2"], sp["name"]
        else:
            iso2 = dsetgeo.BY_ISO3.get(code)
            if not iso2:
                continue  # IMF regional aggregates and areas without an ISO code
            cc = dsetgeo.COUNTRIES[iso2]
            name = [cc["pt"], cc["en"] or names.get(code, code)]
        order = [p for p in CONTRIBUTORS if p in ids]
        out.append({"iso3": code, "iso2": iso2, "name": name, "contributors": order,
                    "official": sum(CONTRIBUTORS[p][1] == "official" for p in order), "private": sum(CONTRIBUTORS[p][1] == "private" for p in order),
                    "quarterly": "oecd" in ids or code in ("USA", "EMU", "BRA"), "has_flag": bool(iso2), "group": code in SPECIAL})
    out.sort(key=lambda x: (not x["group"], x["name"][1]))
    return {"countries": out, "contributors": {p: {"name": n, "kind": k, "url": u} for p, (n, k, u) in CONTRIBUTORS.items()},
            "errors": errors, "ingested_at": min(stamps) if stamps else now_iso(), "stale": False,
            "source": "IMF WEO, OECD EO, EC AMECO coverage; national surveys (US, euro area, Brazil)"}


def h_history(q: dict):
    """Forecast evolution of one indicator (each contributor's successive forecasts for the coming years) and its actual history.

    q: country= ISO-3 / EMU; row= gdp | cpi | core | unemp | ip | housing | ca | budget | debt | policy | r3m | y10 | fx | gdp_cons …; contributor= composite | <id>; freq= A | Q; kind= all | private | official"""
    c, freq, kinds, mode = _params(q)
    row = (q.get("row") or "gdp").lower()
    if row not in ROW:
        raise ValueError(f"row: {' | '.join(ROW)} / row: {' | '.join(ROW)}")
    today = date.today()
    if config.MODE == "fixtures":
        return {"country": {"iso3": c["iso3"], "name": c["name"]}, "row": row, "freq": freq, "actual": [], "forecasts": [],
                "source": fixtures.SOURCE, "fixture": True, "ingested_at": None, "stale": False}
    boxes, errors = gather(c)
    want = canon(row, freq, c["iso3"])
    accept = ACCEPT.get((freq, want), set())
    lag = ROW[row][7 if freq == "A" else 8]
    actual, src = [], {}
    keys = sorted({p for b in boxes.values() for p in (b[freq].get(row) or {})})
    for p in keys:
        if date_kind(p, lag, today) != "actual":
            continue
        cell = build_cell(row, p, freq, "actual", boxes, "composite", "all", want, accept)
        if cell["kind"] == "actual" and cell["value"] is not None:
            actual.append({"date": p, "value": cell["value"], "source": cell["source"]})
            src[cell["source"]] = True
    forecasts, left_out, other_def, off_notes = [], {}, {}, []

    def shown(pid):
        return (mode == "composite" or pid == mode) and (mode != "composite" or kinds == "all" or CONTRIBUTORS[pid][1] == kinds)
    if freq == "A":
        targets = [str(y) for y in range(today.year - 1, today.year + 3)]
        for pid, pts in evolution(c, row, targets, errors, left_out, mode, other_def).items():
            if not shown(pid):
                continue
            for tgt, xs in pts.items():
                if xs:
                    forecasts.append({"id": pid, "name": CONTRIBUTORS[pid][0], "kind": CONTRIBUTORS[pid][1], "target": tgt,
                                      "points": [{"date": d, "value": r4(v)} for d, v in sorted(xs)]})
        for pid, why in left_out.items():
            if shown(pid):
                pt, en = note_for(why)
                off_notes.append([f"{CONTRIBUTORS[pid][0]} fora do gráfico: {pt}", f"{CONTRIBUTORS[pid][0]} left out of the chart: {en}"])
        for pid, why in other_def.items():
            if shown(pid):
                pt, en = note_for(why)
                off_notes.append([f"{CONTRIBUTORS[pid][0]}: {pt}", f"{CONTRIBUTORS[pid][0]}: {en}"])
    stamps = [b["ingested_at"] for b in boxes.values() if b.get("ingested_at")]
    r = ROW[row]
    return {"country": {"iso3": c["iso3"], "iso2": c["iso2"], "name": c["name"]}, "row": row, "label": [r[3], r[4]], "unit": r[5],
            "freq": freq, "definition": list(BASIS[want]), "basis": want, "actual": actual, "actual_sources": sorted(src),
            "forecasts": forecasts, "left_out": {p: w for p, w in left_out.items() if shown(p)}, "errors": errors,
            "notes": [["Evolução: cada ponto é a previsão publicada naquela data para o ano-alvo; FMI, OCDE, CE e Fed só têm as edições vistas por este app.",
                       "Evolution: each point is the forecast published on that date for the target year; IMF, OECD, EC and the Fed only have the editions this app has seen."]]
            + ([["Trimestral: só o histórico real.", "Quarterly: actual history only."]] if freq == "Q" else []) + off_notes,
            "ingested_at": min(stamps) if stamps else now_iso(), "stale": any(b.get("stale") for b in boxes.values())}


EVO_ECBSPF = {"gdp": "RGDP", "cpi": "HICP", "core": "CORE", "unemp": "UNEM"}
EVO_SPF = {"cpi": "CPI", "core": "CORECPI", "unemp": "UNEMP", "housing": "HOUSING", "r3m": "TBILL", "y10": "TBOND"}
EVO_MPD = {v: k for k, v in MPD_ROWS.items()}
EVO_FOCUS = {"gdp": "PIB Total", "cpi": "IPCA", "policy": "Selic", "fx": "Câmbio", "unemp": "Taxa de desocupação", "budget": "Resultado nominal",
             "debt": "Dívida bruta do governo geral", "gdp_cons": "PIB Despesa de consumo das famílias", "gdp_inv": "PIB Formação Bruta de Capital Fixo"}
# (contributor, row) → (basis, flags) of the evolution paths read raw from a source, when not the row's canonical definition
# (the same definitions the providers give the grid: p_spf, p_focus / FOCUS_A, FOCUS_TOP5, p_ecb, p_ecbspf).
EVO_BASIS = {("spf", "cpi"): ("q4q4", ()), ("spf", "core"): ("q4q4", ()), ("focus", "cpi"): ("decdec", ()), ("top5", "cpi"): ("decdec", ()),
             ("focus", "unemp"): ("q4", ()), ("top5", "unemp"): ("q4", ()), ("focus", "debt"): ("ann", ("dbgg",)),
             ("focus", "budget"): ("ann", ("psc",)), ("ecb", "core"): ("avg", ("hicp_xfe",)), ("ecbspf", "core"): ("avg", ("hicp_xfe",)),
             ("ecb", "r3m"): ("avg", ("mkt",)), ("ecb", "y10"): ("avg", ("mkt",))}


def _focus_hist(entity: str, indicator: str, ref: str, top5: bool) -> list[list]:
    filt = f"Indicador eq '{indicator}' and DataReferencia eq '{ref}' and Data ge '{int(ref) - 3}-01-01'" + ("" if top5 else " and baseCalculo eq 0")
    sel = "Data,Mediana,tipoCalculo" if top5 else "Data,Mediana"
    end = date(int(ref), 12, 31)
    ttl = 400 * 86400 if end < date.today() - timedelta(days=60) else TTL_FOCUS

    def fetch():
        rows = bcb_olinda.focus(entity, filt, sel, "Data asc")
        if top5:
            tipo = top5_ranking(rows).get(indicator)
            rows = [r for r in rows if r.get("tipoCalculo") == tipo]
        out, last = [], None
        for r in rows:  # one point a week
            if r.get("Mediana") is None:
                continue
            if last is None or (date.fromisoformat(r["Data"]) - last).days >= 7:
                out.append([r["Data"], r["Mediana"]])
                last = date.fromisoformat(r["Data"])
        return out
    return cached(f"ecfc:focushist:{'t5' if top5 else 'a'}:{indicator}:{ref}", ttl, fetch)[0]


def evolution(c: dict, row: str, targets: list[str], errors: dict, left_out: dict | None = None,
              mode: str = "composite", other_def: dict | None = None) -> dict[str, dict[str, list]]:
    """{contributor: {target year: [(date, value)]}} from the sources that keep their past forecasts, plus the editions
    of IMF / OECD / EC / Fed kept by this app. A source path whose definition the grid keeps out of the composite (EVO_BASIS)
    is left out of the chart too, with its reason code in `left_out` — except the contributor chosen in `mode`, whose own
    value the grid shows with a definition note: its path stays, with its reason code in `other_def`."""
    out: dict[str, dict[str, list]] = {}
    iso3 = c["iso3"]
    try:
        if iso3 == "EMU" and row in EVO_ECBSPF:
            pts, _, _ = ecb_spf.spf_points()
            per_h = (pts.get(EVO_ECBSPF[row]) or {})
            out["ecbspf"] = {t: [(ecb_spf.round_date(r), v) for r, v in (per_h.get(t) or {}).items()] for t in targets}
        if iso3 == "EMU" and row in EVO_MPD:
            d, _, _ = ecb_spf.mpd()
            out["ecb"] = {t: [(ecb_spf.mpd_date(ex), x[EVO_MPD[row]][t]) for ex, x in d["exercises"].items()
                              if (x.get(EVO_MPD[row]) or {}).get(t) is not None and ecb_spf.mpd_date(ex)] for t in targets}
        if iso3 == "USA" and (row in EVO_SPF or row in ("gdp", "ip", "gdp_cons")):
            lv, _, _ = spf_philly.spf_levels()
            res = {t: [] for t in targets}
            for rnd in lv.get("RGDP", {}):
                ry = int(rnd[:4])
                for i, k in enumerate("ABCD"):
                    t = str(ry + i)
                    if t not in res:
                        continue
                    if row in EVO_SPF:
                        v = ((lv.get(EVO_SPF[row]) or {}).get(rnd) or {}).get(k)
                    elif i > 0:
                        var = {"gdp": "RGDP", "ip": "INDPROD", "gdp_cons": "RCONSUM"}[row]
                        x = (lv.get(var) or {}).get(rnd) or {}
                        v = growth(x.get(k), x.get("ABCD"[i - 1]))
                    else:
                        v = None
                    if v is not None:
                        res[t].append((spf_philly.round_date(rnd), v))
            out["spf"] = res
            d, _, _ = spf_philly.livingston()
            var = {"gdp": "RGDPX", "cpi": "CPI", "ip": "IP", "housing": "TPHS", "unemp": "UNPR"}.get(row)
            if var:
                res = {t: [] for t in targets}
                for day, x in (d.get(var) or {}).items():
                    y = int(day[:4])
                    seq = [("BY", y - 1), ("ZY", y), ("1Y", y + 1), ("2Y", y + 2)]
                    for (k0, _), (k1, y1) in zip(seq, seq[1:]):
                        if str(y1) in res:
                            v = growth(x.get(k1), x.get(k0)) if var in ("RGDPX", "CPI", "IP") else x.get(k1)
                            if v is not None:
                                res[str(y1)].append((day, v))
                out["liv"] = res
        if iso3 == "BRA" and row in EVO_FOCUS:
            out["focus"] = {t: [tuple(p) for p in _focus_hist("ExpectativasMercadoAnuais", EVO_FOCUS[row], t, False)] for t in targets}
            if row in ("gdp", "cpi", "policy", "fx", "unemp"):
                out["top5"] = {t: [tuple(p) for p in _focus_hist("ExpectativasMercadoTop5Anuais", EVO_FOCUS[row], t, True)] for t in targets}
    except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
        errors["evolution"] = str(e)
    want = canon(row, "A", iso3)
    for pid in list(out):
        basis, fl = EVO_BASIS.get((pid, row), (want, ()))
        match = "exact" if basis == want else "compat" if basis in ACCEPT.get(("A", want), set()) else "mismatch"
        why = why_excluded(basis, fl, match)
        if why and pid == mode:  # the grid's rule for one contributor: its own value, with a definition note
            if other_def is not None:
                other_def[pid] = why
        elif why:  # the grid's rule for the composite: only values on the row's definition are compared
            del out[pid]
            if left_out is not None:
                left_out[pid] = why
    for pid in ("imf", "oecd", "ec", "fed"):  # stored vintages hold only values that matched the rows' definitions
        for snap in stored_vintages(pid, iso3):
            vals = (snap.get("values") or {}).get(row) or {}
            day = snap.get("as_of") or snap.get("first_seen")
            for t in targets:
                if vals.get(t) is not None and day:
                    out.setdefault(pid, {}).setdefault(t, []).append((day if len(day) >= 10 else f"{day[:7]}-01", vals[t]))
    return out


# ------------------------------------------------------------------ fixtures mode

def _fixture(c: dict, freq: str, kinds: str, mode: str, today: date) -> dict:
    """Synthetic grid for the UI in fixtures mode (clearly marked; never real numbers)."""
    boxes = {}
    for k, pid in enumerate(("imf", "oecd")):
        b = new_box(pid, CONTRIBUTORS[pid][0], "official", f"{today.year}-06-01", "fixture")
        for i, (rid, *_rest) in enumerate(ROWS):
            if ROW[rid][2]:
                continue
            for y in range(today.year - 9, today.year + 3):
                put(b, "A", rid, str(y), canon(rid, "A", c["iso3"]), round(1 + 0.1 * i + 0.05 * (y - today.year) + 0.1 * k, 3))
            for j in range(-6, 8):
                put(b, "Q", rid, qshift(qkey(today), j), canon(rid, "Q", c["iso3"]), round(1 + 0.1 * i + 0.02 * j + 0.1 * k, 3))
        boxes[pid] = b
    grid = compose(c, boxes, freq, mode if mode in boxes else "composite", kinds, today)
    return {"country": {"iso3": c["iso3"], "iso2": c["iso2"], "name": c["name"]}, "freq": freq, "kind": kinds, "contributor": mode,
            "contributors": contributor_list(boxes, {}, today), **grid,
            "recession": {"value": 10.0, "unit": "%", "kind": "model", "horizon": None, "source": fixtures.SOURCE, "definition": ["sintético", "synthetic"]},
            "notes": NOTES, "sources": {}, "source": fixtures.SOURCE, "fixture": True, "errors": {}, "ingested_at": None, "stale": False,
            "as_of": today.isoformat()}


ROUTES_GET = [
    (r"^/api/econ/ecfc$", h_ecfc),
    (r"^/api/econ/ecfc/countries$", h_countries),
    (r"^/api/econ/ecfc/history$", h_history),
]
