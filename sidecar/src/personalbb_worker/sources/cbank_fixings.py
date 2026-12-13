"""Daily FX reference rates of central banks, keyless (checked live 2026-12-12). ECB and BCB PTAX are read by the
modules that already have them (sources/ecb.py, sources/bcb_olinda.py); this one adds:

  boc       Bank of Canada Valet, group FX_RATES_DAILY         CAD per 1 unit, published ~16:30 Toronto
  norges    Norges Bank data API, EXR/B..NOK.SP                NOK per 1 or 100 units (column UNIT_MULT)
  riksbank  Riksbank SWEA, latest observations of group 130    SEK per 1 unit; latest day only, ~5 calls/min
  nbp       Narodowy Bank Polski, table A                      PLN per 1 unit (mid), ~11:45 Warsaw; 67 days max
  boe       Bank of England IADB, spot series XUDL*            foreign units per GBP, ~16:00 London
  fed       Federal Reserve H.10 via FRED keyless CSV (DEX*)   USD per unit or units per USD, noon New York

Emerging-market fixings (also the settlement rates of several NDFs; checked live 2026-12-13), loaded only for pairs that
involve their currency and by the EM matrix:
  cfets     China Foreign Exchange Trade System central parity  CNY per unit (some quoted units per CNY), 09:15 Beijing
  tcmb      Central Bank of Turkey indicative rates, per day     TRY per unit, mid of forex buying/selling, 15:30 Ankara
  boi       Bank of Israel representative rates (SDMX)           ILS per unit
  cnb       Czech National Bank daily fixing, per day            CZK per unit, 14:30 Prague
  bnr       National Bank of Romania, last 10 days (XML)         RON per unit, 13:00 Bucharest
  bnm       Bank Negara Malaysia, month of USD (public API)      MYR per USD, mid of buying/selling
  bcra      BCRA estadísticas cambiarias (A3500 family)          ARS per unit
  trm       Colombia TRM (datos.gov.co, Superfinanciera)         COP per USD
  clp       Chile dólar observado, via mindicador.cl (mirror of the Banco Central de Chile series)   CLP per USD
  bcrp      BCRP series PD04638PD, interbank sell rate (official API)          PEN per USD

Uniform shape: {date: {CCY: price of 1 unit of CCY in the source's base currency}}, the base included as 1. So
base/quote = P[base] / P[quote] whatever the source. Sources not used: RBA (answers 403 to scripts), CNB (connection
timed out), SNB (monthly averages only), Banxico (needs a token)."""

import csv
import io
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

from .. import config
from ..kvcache import cached
from ..net import SourceError, get_bytes, get_json

TTL = 6 * 3600
BOE_CODES = {"USD": "XUDLUSS", "EUR": "XUDLERS", "JPY": "XUDLJYS", "CHF": "XUDLSFS", "CAD": "XUDLCDS", "AUD": "XUDLADS",
             "NZD": "XUDLNDS", "NOK": "XUDLNKS", "SEK": "XUDLSKS", "DKK": "XUDLDKS", "HKD": "XUDLHDS", "SGD": "XUDLSGS",
             "ZAR": "XUDLZRS", "CNY": "XUDLBK89", "INR": "XUDLBK97", "ILS": "XUDLBK78", "MYR": "XUDLBK83"}
# currency -> (FRED series of the H.10 release, True when the series is USD per unit)
FED_SERIES = {
    "EUR": ("DEXUSEU", True), "GBP": ("DEXUSUK", True), "AUD": ("DEXUSAL", True), "NZD": ("DEXUSNZ", True),
    "BRL": ("DEXBZUS", False), "CAD": ("DEXCAUS", False), "CNY": ("DEXCHUS", False), "DKK": ("DEXDNUS", False),
    "HKD": ("DEXHKUS", False), "INR": ("DEXINUS", False), "JPY": ("DEXJPUS", False), "KRW": ("DEXKOUS", False),
    "MYR": ("DEXMAUS", False), "MXN": ("DEXMXUS", False), "NOK": ("DEXNOUS", False), "SEK": ("DEXSDUS", False),
    "ZAR": ("DEXSFUS", False), "SGD": ("DEXSIUS", False), "LKR": ("DEXSLUS", False), "CHF": ("DEXSZUS", False),
    "TWD": ("DEXTAUS", False), "THB": ("DEXTHUS", False),
}
NORGES_SKIP = {"XDR", "TWI", "I44"}

SOURCES = {
    "boc": {"name": "Bank of Canada", "base": "CAD", "page": "https://www.bankofcanada.ca/rates/exchange/daily-exchange-rates/",
            "time": "16:30 Toronto"},
    "norges": {"name": "Norges Bank", "base": "NOK", "page": "https://www.norges-bank.no/en/topics/Statistics/exchange_rates/",
               "time": "~16:00 Oslo"},
    "riksbank": {"name": "Sveriges Riksbank", "base": "SEK",
                 "page": "https://www.riksbank.se/en-gb/statistics/interest-rates-and-exchange-rates/", "time": "16:15 Stockholm"},
    "nbp": {"name": "Narodowy Bank Polski", "base": "PLN", "page": "https://api.nbp.pl/en.html", "time": "~11:45 Warsaw"},
    "boe": {"name": "Bank of England", "base": "GBP", "page": "https://www.bankofengland.co.uk/boeapps/database/",
            "time": "~16:00 London"},
    "fed": {"name": "Federal Reserve H.10", "base": "USD", "page": "https://www.federalreserve.gov/releases/h10/current/",
            "time": "12:00 New York"},
    "cfets": {"name": "CFETS central parity", "base": "CNY", "page": "https://www.chinamoney.com.cn/english/bmkcpr/", "time": "09:15 Beijing"},
    "tcmb": {"name": "TCMB (Turkey)", "base": "TRY", "page": "https://www.tcmb.gov.tr/kurlar/today.xml", "time": "15:30 Ankara"},
    "boi": {"name": "Bank of Israel", "base": "ILS", "page": "https://www.boi.org.il/en/economic-roles/statistics/", "time": "~15:15 Jerusalem"},
    "cnb": {"name": "Czech National Bank", "base": "CZK",
            "page": "https://www.cnb.cz/en/financial-markets/foreign-exchange-market/", "time": "14:30 Prague"},
    "bnr": {"name": "Banca Națională a României", "base": "RON", "page": "https://www.bnr.ro/Exchange-rates-1224.aspx", "time": "13:00 Bucharest"},
    "bnm": {"name": "Bank Negara Malaysia", "base": "MYR", "page": "https://www.bnm.gov.my/exchange-rates", "time": "11:30 Kuala Lumpur"},
    "bcra": {"name": "BCRA (Argentina)", "base": "ARS", "page": "https://www.bcra.gob.ar/", "time": "~15:00 Buenos Aires"},
    "trm": {"name": "TRM (Colombia)", "base": "COP", "page": "https://www.datos.gov.co/resource/32sa-8pi3", "time": "daily, set the evening before"},
    "clp": {"name": "Dólar observado (Chile)", "base": "CLP", "page": "https://www.mindicador.cl/", "time": "daily, BCCh series"},
    "bcrp": {"name": "BCRP (Peru)", "base": "PEN", "page": "https://estadisticas.bcrp.gob.pe/estadisticas/series/", "time": "daily interbank average, Lima"},
}
# emerging-market fixings and the currency each one is loaded for
EM_HOME = {"cfets": "CNY", "tcmb": "TRY", "boi": "ILS", "cnb": "CZK", "bnr": "RON", "bnm": "MYR", "bcra": "ARS", "trm": "COP", "clp": "CLP", "bcrp": "PEN"}
PER_DAY_CAP = 10  # sources that publish one file per day: how many business days are asked at most
CFETS_PAGE, CFETS_PAGES = 30, 6


def _float(x) -> float | None:
    try:
        v = float(str(x).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _finish(out: dict[str, dict[str, float]], base: str, source: str) -> dict[str, dict[str, float]]:
    if not out:
        raise SourceError(source, "resposta sem cotações / answer without rates")
    for row in out.values():
        row[base] = 1.0
    return dict(sorted(out.items()))


def parse_boc(payload: dict) -> dict:
    out: dict[str, dict[str, float]] = {}
    for obs in payload.get("observations") or []:
        day = obs.get("d")
        for series, cell in obs.items():
            if day and series.startswith("FX") and series.endswith("CAD") and len(series) == 8:
                v = _float((cell or {}).get("v"))
                if v:
                    out.setdefault(day, {})[series[2:5]] = v
    return _finish(out, "CAD", "Bank of Canada")


def parse_norges(raw: bytes) -> dict:
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace")), delimiter=";"))
    out: dict[str, dict[str, float]] = {}
    for r in rows:
        ccy, day, v = r.get("BASE_CUR") or "", r.get("TIME_PERIOD") or "", _float(r.get("OBS_VALUE"))
        if len(ccy) != 3 or ccy in NORGES_SKIP or not v or len(day) != 10:
            continue
        try:
            scale = 10 ** int(r.get("UNIT_MULT") or 0)
        except ValueError:
            continue
        out.setdefault(day, {})[ccy] = v / scale
    return _finish(out, "NOK", "Norges Bank")


def parse_riksbank(payload: list, today: date | None = None) -> dict:
    """Series SEK<CCY>PMI; ones that stopped more than 10 days ago and the trade-weighted SEKETT are left out."""
    floor = ((today or date.today()) - timedelta(days=10)).isoformat()
    out: dict[str, dict[str, float]] = {}
    for r in payload or []:
        sid, day, v = str(r.get("seriesId") or ""), str(r.get("date") or ""), _float(r.get("value"))
        if len(sid) == 9 and sid.startswith("SEK") and sid.endswith("PMI") and sid != "SEKETT" and v and day >= floor:
            out.setdefault(day, {})[sid[3:6]] = v
    return _finish(out, "SEK", "Riksbank")


def parse_nbp(payload: list) -> dict:
    out: dict[str, dict[str, float]] = {}
    for table in payload or []:
        day = table.get("effectiveDate")
        for r in table.get("rates") or []:
            code, v = str(r.get("code") or ""), _float(r.get("mid"))
            if day and len(code) == 3 and code != "XDR" and v:
                out.setdefault(day, {})[code] = v
    return _finish(out, "PLN", "NBP")


def parse_boe(raw: bytes) -> dict:
    """CSV "DATE,XUDLUSS,..." with dates like "01 Dec 2026"; values are units of the currency per 1 GBP."""
    text = raw.decode("utf-8-sig", "replace")
    if text.lstrip().startswith("<"):
        raise SourceError("Bank of England", "resposta HTML em vez de CSV / HTML instead of CSV")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or not rows[0] or rows[0][0].strip().upper() != "DATE":
        raise SourceError("Bank of England", "cabeçalho inesperado / unexpected header")
    by_code = {v: k for k, v in BOE_CODES.items()}
    ccys = [by_code.get(c.strip()) for c in rows[0][1:]]
    out: dict[str, dict[str, float]] = {}
    for r in rows[1:]:
        try:
            day = datetime.strptime(r[0].strip(), "%d %b %Y").date().isoformat()
        except (ValueError, IndexError):
            continue
        for ccy, cell in zip(ccys, r[1:]):
            v = _float(cell)
            if ccy and v:
                out.setdefault(day, {})[ccy] = 1.0 / v
    return _finish(out, "GBP", "Bank of England")


def from_fed(series: dict[str, list]) -> dict:
    """USD prices of one unit from the H.10 series of FRED ({id: [(date, value)]})."""
    out: dict[str, dict[str, float]] = {}
    for ccy, (sid, usd_per_unit) in FED_SERIES.items():
        for day, value in series.get(sid) or []:
            v = _float(value)
            if v:
                out.setdefault(day, {})[ccy] = v if usd_per_unit else 1.0 / v
    return _finish(out, "USD", "Federal Reserve")


def parse_cfets(payload: dict) -> dict:
    """records[{date, values}] against data.head pairs like "USD/CNY", "100JPY/CNY" or "CNY/MYR" (units per CNY)."""
    head = ((payload.get("data") or {}).get("head")) or []
    out: dict[str, dict[str, float]] = {}
    for rec in payload.get("records") or []:
        day = rec.get("date")
        for name, cell in zip(head, rec.get("values") or []):
            v = _float(cell)
            a, _, b = str(name).partition("/")
            if not day or not v:
                continue
            if b == "CNY" and len(a) >= 3:
                unit = 100.0 if a.startswith("100") else 1.0
                out.setdefault(day, {})[a[-3:]] = v / unit
            elif a == "CNY" and len(b) == 3:
                out.setdefault(day, {})[b] = 1.0 / v
    return _finish(out, "CNY", "CFETS")


def parse_tcmb(raw: bytes) -> dict:
    """One day's XML: <Tarih_Date Tarih="11.12.2026"> with <Currency CurrencyCode> Unit / ForexBuying / ForexSelling."""
    root = ET.fromstring(raw)
    day = datetime.strptime(root.get("Tarih") or "", "%d.%m.%Y").date().isoformat()
    out: dict[str, float] = {}
    for c in root.findall("Currency"):
        code = c.get("CurrencyCode") or ""
        bid, ask, unit = _float(c.findtext("ForexBuying")), _float(c.findtext("ForexSelling")), _float(c.findtext("Unit")) or 1.0
        if len(code) == 3 and bid and ask and code != "XDR":
            out[code] = (bid + ask) / 2 / unit
    return _finish({day: out} if out else {}, "TRY", "TCMB")


def parse_boi(raw: bytes) -> dict:
    """SDMX CSV: SERIES_CODE, BASE_CURRENCY, TIME_PERIOD, OBS_VALUE, UNIT_MULT (value per 10**UNIT_MULT units)."""
    out: dict[str, dict[str, float]] = {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace"))):
        code, day, v = r.get("BASE_CURRENCY") or "", r.get("TIME_PERIOD") or "", _float(r.get("OBS_VALUE"))
        if (r.get("COUNTER_CURRENCY") or "ILS") != "ILS" or len(code) != 3 or len(day) != 10 or not v:
            continue
        try:
            scale = 10 ** int(r.get("UNIT_MULT") or 0)
        except ValueError:
            continue
        out.setdefault(day, {})[code] = v / scale
    return _finish(out, "ILS", "Bank of Israel")


def parse_cnb(payload: dict) -> dict:
    out: dict[str, dict[str, float]] = {}
    for r in payload.get("rates") or []:
        day, code, v, amt = r.get("validFor"), r.get("currencyCode") or "", _float(r.get("rate")), _float(r.get("amount")) or 1.0
        if day and len(code) == 3 and code != "XDR" and v:
            out.setdefault(day, {})[code] = v / amt
    return _finish(out, "CZK", "CNB")


def parse_bnr(raw: bytes) -> dict:
    """<Cube date> with <Rate currency multiplier?> in RON."""
    root = ET.fromstring(raw)
    out: dict[str, dict[str, float]] = {}
    for cube in root.iter():
        if not cube.tag.endswith("Cube") or not cube.get("date"):
            continue
        for rate in cube:
            code, v = rate.get("currency") or "", _float(rate.text)
            if len(code) == 3 and code not in ("XAU", "XDR") and v:
                out.setdefault(cube.get("date"), {})[code] = v / (_float(rate.get("multiplier")) or 1.0)
    return _finish(out, "RON", "BNR")


def parse_bnm(payload: dict) -> dict:
    """{data: {currency_code, unit, rate: [{date, buying_rate, selling_rate, middle_rate}]}} (MYR per unit)."""
    data = payload.get("data") or {}
    code, unit = data.get("currency_code") or "", _float(data.get("unit")) or 1.0
    rows = data.get("rate")
    out: dict[str, dict[str, float]] = {}
    for r in rows if isinstance(rows, list) else [rows or {}]:
        bid, ask, mid = _float(r.get("buying_rate")), _float(r.get("selling_rate")), _float(r.get("middle_rate"))
        v = mid or ((bid + ask) / 2 if bid and ask else None)
        if r.get("date") and len(code) == 3 and v:
            out.setdefault(r["date"], {})[code] = v / unit
    return _finish(out, "MYR", "Bank Negara Malaysia")


def parse_bcra(payloads: list[dict]) -> dict:
    """Cotizaciones/{ccy} answers: results[{fecha, detalle[{codigoMoneda, tipoCotizacion}]}] (ARS per unit)."""
    out: dict[str, dict[str, float]] = {}
    for p in payloads:
        for r in p.get("results") or []:
            for d in r.get("detalle") or []:
                code, v = d.get("codigoMoneda") or "", _float(d.get("tipoCotizacion"))
                if r.get("fecha") and len(code) == 3 and v:
                    out.setdefault(r["fecha"][:10], {})[code] = v
    return _finish(out, "ARS", "BCRA")


def parse_trm(payload: list) -> dict:
    out: dict[str, dict[str, float]] = {}
    for r in payload or []:
        day, v = str(r.get("vigenciadesde") or "")[:10], _float(r.get("valor"))
        if len(day) == 10 and v:
            out[day] = {"USD": v}
    return _finish(out, "COP", "TRM")


def parse_clp(payload: dict) -> dict:
    out: dict[str, dict[str, float]] = {}
    for r in payload.get("serie") or []:
        day, v = str(r.get("fecha") or "")[:10], _float(r.get("valor"))
        if len(day) == 10 and v:
            out[day] = {"USD": v}
    return _finish(out, "CLP", "mindicador.cl")


BCRP_SERIES = "PD04638PD"  # interbank exchange rate, sell, PEN per USD
_MONTHS_ES = {"Ene": 1, "Feb": 2, "Mar": 3, "Abr": 4, "May": 5, "Jun": 6, "Jul": 7, "Ago": 8, "Set": 9, "Sep": 9, "Oct": 10, "Nov": 11, "Dic": 12}


def parse_bcrp(payload: dict) -> dict:
    """Periods named "20.Nov.26" with Spanish months; "n.d." marks a day without a rate."""
    out: dict[str, dict[str, float]] = {}
    for p in payload.get("periods") or []:
        parts = str(p.get("name") or "").split(".")
        v = _float((p.get("values") or [None])[0])
        if len(parts) != 3 or parts[1] not in _MONTHS_ES or not v:
            continue
        try:
            day = date(2000 + int(parts[2]), _MONTHS_ES[parts[1]], int(parts[0]))
        except ValueError:
            continue
        out[day.isoformat()] = {"USD": v}
    return _finish(out, "PEN", "BCRP")


def _business_days(n: int, today: date | None = None) -> list[date]:
    out, d = [], today or date.today()
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


def _per_day(source: str, days: int) -> dict:
    """TCMB and CNB publish one document per day; past days are kept for good."""
    out: dict[str, dict[str, float]] = {}
    today = date.today()
    last_error: SourceError | None = None
    for d in _business_days(min(PER_DAY_CAP, max(2, days * 5 // 7)), today):
        def one(d=d):
            if source == "tcmb":
                u = ("https://www.tcmb.gov.tr/kurlar/today.xml" if d >= today else f"https://www.tcmb.gov.tr/kurlar/{d:%Y%m}/{d:%d%m%Y}.xml")
                try:
                    return parse_tcmb(get_bytes(u, "TCMB"))
                except (ET.ParseError, ValueError) as e:
                    raise SourceError("TCMB", f"XML ilegível / unreadable XML: {e}") from e
            return parse_cnb(get_json(f"https://api.cnb.cz/cnbapi/exrates/daily?date={d.isoformat()}&lang=EN", "CNB"))
        try:
            got = cached(f"fxfix:{source}:day:{d.isoformat()}", TTL if d >= today - timedelta(days=1) else 400 * 86400, one)[0]
        except SourceError as e:  # a holiday answers 404; keep the other days
            last_error = e
            continue
        out.update(got)
    if not out:
        raise last_error or SourceError(SOURCES[source]["name"], "sem cotações / no rates")
    return dict(sorted(out.items()))


def _cfets(days: int) -> dict:
    """The site answers 403 to large pages, so ask 30 rows at a time (newest first), a few pages at most."""
    records: list[dict] = []
    head: list[str] = []
    for page in range(1, 1 + min(CFETS_PAGES, max(1, days // 45 + 1))):
        got = get_json(url("cfets", days).replace("pageNum=1", f"pageNum={page}"), SOURCES["cfets"]["name"])
        head = ((got.get("data") or {}).get("head")) or head
        rows = got.get("records") or []
        records.extend(rows)
        if len(rows) < CFETS_PAGE:
            break
    return parse_cfets({"data": {"head": head}, "records": records})


def url(source: str, days: int) -> str:
    today = date.today()
    start = today - timedelta(days=days)
    if source == "boc":
        return ("https://www.bankofcanada.ca/valet/observations/group/FX_RATES_DAILY/json?"
                + urllib.parse.urlencode({"start_date": start.isoformat()}))
    if source == "norges":
        return ("https://data.norges-bank.no/api/data/EXR/B..NOK.SP?"
                + urllib.parse.urlencode({"format": "csv", "startPeriod": start.isoformat()}))
    if source == "riksbank":
        return "https://api.riksbank.se/swea/v1/Observations/Latest/ByGroup/130"
    if source == "nbp":
        return f"https://api.nbp.pl/api/exchangerates/tables/A/last/{max(1, min(67, days * 5 // 7))}/?format=json"
    if source == "cfets":
        return ("https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew?"
                + urllib.parse.urlencode({"startDate": start.isoformat(), "endDate": today.isoformat(), "pageNum": 1, "pageSize": CFETS_PAGE}))
    if source == "boi":
        return ("https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/dataflow/BOI.STATISTICS/EXR/1.0/?"
                + urllib.parse.urlencode({"c[DATA_TYPE]": "OF00", "startperiod": start.isoformat(), "format": "csv"}))
    if source == "bnr":
        return "https://curs.bnr.ro/nbrfxrates10days.xml"
    if source == "bnm":
        return f"https://api.bnm.gov.my/public/exchange-rate/USD/year/{today.year}/month/{today.month}"
    if source == "trm":
        return ("https://www.datos.gov.co/resource/32sa-8pi3.json?"
                + urllib.parse.urlencode({"$where": f"vigenciadesde >= '{start.isoformat()}T00:00:00'", "$order": "vigenciadesde", "$limit": 500}))
    if source == "clp":
        return "https://mindicador.cl/api/dolar" + (f"/{today.year}" if days > 30 else "")
    if source == "bcrp":
        return f"https://estadisticas.bcrp.gob.pe/estadisticas/series/api/{BCRP_SERIES}/json/{start.isoformat()}/{today.isoformat()}"
    if source == "boe":
        params = {"Datefrom": start.strftime("%d/%b/%Y"), "Dateto": today.strftime("%d/%b/%Y"),
                  "SeriesCodes": ",".join(BOE_CODES.values()), "CSVF": "TN", "UsingCodes": "Y", "VPD": "Y", "VFD": "N"}
        return ("https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes&"
                + urllib.parse.urlencode(params, safe="/,"))
    raise ValueError(f"fonte desconhecida / unknown source: {source}")


def _read(source: str, days: int) -> dict:
    """_fetch with an unreadable answer (an HTML error page where JSON was due) reported as the source failing."""
    try:
        return _fetch(source, days)
    except ValueError as e:
        raise SourceError(SOURCES[source]["name"], f"resposta ilegível / unreadable answer: {type(e).__name__}") from e


def _fetch(source: str, days: int) -> dict:
    name = SOURCES[source]["name"]
    if source == "boc":
        return parse_boc(get_json(url(source, days), name))
    if source == "norges":
        return parse_norges(get_bytes(url(source, days), name))
    if source == "riksbank":
        return parse_riksbank(get_json(url(source, days), name))
    if source == "nbp":
        return parse_nbp(get_json(url(source, days), name))
    if source in ("tcmb", "cnb"):
        return _per_day(source, days)
    if source == "cfets":
        return _cfets(days)
    if source == "boi":
        return parse_boi(get_bytes(url(source, days), name))
    if source == "bnr":
        try:
            return parse_bnr(get_bytes(url(source, days), name))
        except ET.ParseError as e:
            raise SourceError(name, f"XML ilegível / unreadable XML: {e}") from e
    if source == "bnm":
        return parse_bnm(get_json(url(source, days), name, headers={"Accept": "application/vnd.BNM.API.v1+json"}))
    if source == "bcra":
        start = date.today() - timedelta(days=days)
        q = urllib.parse.urlencode({"fechadesde": start.isoformat(), "fechahasta": date.today().isoformat(), "limit": 1000})
        return parse_bcra([get_json(f"https://api.bcra.gob.ar/estadisticascambiarias/v1.0/Cotizaciones/{c}?{q}", name)
                           for c in ("USD", "EUR", "BRL")])
    if source == "trm":
        return parse_trm(get_json(url(source, days), name))
    if source == "clp":
        return parse_clp(get_json(url(source, days), name))
    if source == "bcrp":
        return parse_bcrp(get_json(url(source, days), name))
    return parse_boe(get_bytes(url(source, days), name))


def load(source: str, days: int = 20) -> tuple[dict, str | None, bool]:
    """({date: {ccy: price in base}}, ingested_at, stale) of the last `days` calendar days."""
    if source not in SOURCES:
        raise ValueError(f"fonte desconhecida / unknown source: {source}")
    if config.MODE == "fixtures":
        return synthetic(source), None, False
    if source == "fed":
        from . import fred
        series, ingested, stale = fred.public_many([sid for sid, _ in FED_SERIES.values()],
                                                   (date.today() - timedelta(days=days)).isoformat())
        return from_fed(series), ingested, stale
    return cached(f"fxfix:{source}:{days}", TTL, lambda: _read(source, days))


# USD price of one unit, for the synthetic data only
_USD = {"USD": 1.0, "EUR": 1.10, "GBP": 1.30, "JPY": 0.0067, "CHF": 1.15, "CAD": 0.72, "AUD": 0.66, "NZD": 0.60,
        "NOK": 0.094, "SEK": 0.096, "DKK": 0.147, "PLN": 0.25, "BRL": 0.18, "MXN": 0.055, "CNY": 0.14,
        "TRY": 0.02, "ILS": 0.3, "CZK": 0.048, "RON": 0.22, "MYR": 0.24, "ARS": 0.00062, "COP": 0.00028, "CLP": 0.00097, "PEN": 0.29}


def synthetic(source: str, days: int = 8) -> dict:
    base = SOURCES[source]["base"]
    out, day, i = {}, date.today(), 0
    while len(out) < days:
        day -= timedelta(days=1)
        if day.weekday() >= 5:
            continue
        i += 1
        k = 1 + (sum(map(ord, source)) % 7 - 3) * 1e-4 + i * 1e-4
        out[day.isoformat()] = {c: (1.0 if c == base else v / _USD[base] * (k if c != "USD" else 1.0)) for c, v in _USD.items()}
    return dict(sorted(out.items()))
