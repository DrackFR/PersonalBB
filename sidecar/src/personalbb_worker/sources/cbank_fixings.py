"""Daily FX reference rates of central banks, keyless (checked live 2026-12-12). ECB and BCB PTAX are read by the
modules that already have them (sources/ecb.py, sources/bcb_olinda.py); this one adds:

  boc       Bank of Canada Valet, group FX_RATES_DAILY         CAD per 1 unit, published ~16:30 Toronto
  norges    Norges Bank data API, EXR/B..NOK.SP                NOK per 1 or 100 units (column UNIT_MULT)
  riksbank  Riksbank SWEA, latest observations of group 130    SEK per 1 unit; latest day only, ~5 calls/min
  nbp       Narodowy Bank Polski, table A                      PLN per 1 unit (mid), ~11:45 Warsaw; 67 days max
  boe       Bank of England IADB, spot series XUDL*            foreign units per GBP, ~16:00 London
  fed       Federal Reserve H.10 via FRED keyless CSV (DEX*)   USD per unit or units per USD, noon New York

Uniform shape: {date: {CCY: price of 1 unit of CCY in the source's base currency}}, the base included as 1. So
base/quote = P[base] / P[quote] whatever the source. Sources not used: RBA (answers 403 to scripts), CNB (connection
timed out), SNB (monthly averages only), Banxico (needs a token)."""

import csv
import io
import urllib.parse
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
}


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
    if source == "boe":
        params = {"Datefrom": start.strftime("%d/%b/%Y"), "Dateto": today.strftime("%d/%b/%Y"),
                  "SeriesCodes": ",".join(BOE_CODES.values()), "CSVF": "TN", "UsingCodes": "Y", "VPD": "Y", "VFD": "N"}
        return ("https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes&"
                + urllib.parse.urlencode(params, safe="/,"))
    raise ValueError(f"fonte desconhecida / unknown source: {source}")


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
    return cached(f"fxfix:{source}:{days}", TTL, lambda: _fetch(source, days))


# USD price of one unit, for the synthetic data only
_USD = {"USD": 1.0, "EUR": 1.10, "GBP": 1.30, "JPY": 0.0067, "CHF": 1.15, "CAD": 0.72, "AUD": 0.66, "NZD": 0.60,
        "NOK": 0.094, "SEK": 0.096, "DKK": 0.147, "PLN": 0.25, "BRL": 0.18, "MXN": 0.055, "CNY": 0.14}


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
