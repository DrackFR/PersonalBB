"""Keyless industry statistics for IFS AIR / AUTO / RETAIL (indstats.py).

BTS     US Bureau of Transportation Statistics, "Monthly Transportation Statistics" (data.bts.gov, Socrata crem-w557):
        airline passengers, on-time share, cargo revenue ton-miles and light/heavy vehicle sales (BEA figures as BTS
        republishes them).
BCB     SGS series of ANFAVEA / Fenabrave vehicle figures (api.bcb.gov.br).
ACEA    the monthly EU new-car registration press release, a PDF with a predictable name
        (acea.auto/files/Press_release_car_registrations_<Month>_<Year>.pdf). The two "by market and power source"
        tables are read from the text layer: a row is re-joined from its text runs and each (this year, last year,
        % change) triple is split by checking the two numbers against the printed %. A row that cannot be split that
        way is None, never guessed. Months whose file has another name are skipped (every release also carries the
        same month of the year before).

Parsers are pure; fetch functions cache in kv (`indstats:*`) through kvcache.
"""

import re
import urllib.parse
from datetime import date

from .. import net, pdftext
from ..kvcache import cached
from ..net import SourceError

TTL = 12 * 3600
BTS_URL = "https://data.bts.gov/resource/crem-w557.json"
BTS_PAGE = "https://data.bts.gov/Research-and-Statistics/Monthly-Transportation-Statistics/crem-w557"
SGS_URL = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados"
SGS_PAGE = "https://www3.bcb.gov.br/sgspub/"
ACEA_FILE = "https://www.acea.auto/files/Press_release_car_registrations_{month}_{year}.pdf"
ACEA_PAGE = "https://www.acea.auto/nav/?content=press-releases"

BTS_FIELDS = {
    "pax_total": "u_s_airline_traffic_total_non_seasonally_adjusted",
    "pax_domestic": "u_s_airline_traffic_domestic_non_seasonally_adjusted",
    "pax_international": "u_s_airline_traffic_international_non_seasonally_adjusted",
    "on_time": "u_s_marketing_air_carriers_on_time_performance_percent",
    "cargo_domestic": "u_s_air_carrier_cargo_millions_of_revenue_ton_miles_domestic",
    "cargo_international": "u_s_air_carrier_cargo_millions_of_revenue_ton_miles_international",
    "autos": "auto_sales",
    "light_trucks": "light_truck_sales",
    "heavy_trucks": "heavy_truck_sales",
    "autos_saar": "auto_sales_saar_millions",          # units per year, despite the column's name
    "light_trucks_saar": "light_truck_sales_saar_millions",
}

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]
ACEA_COUNTRIES = ["Austria", "Belgium", "Bulgaria", "Croatia", "Cyprus", "Czechia", "Denmark", "Estonia", "Finland",
                  "France", "Germany", "Greece", "Hungary", "Ireland", "Italy", "Latvia", "Lithuania", "Luxembourg",
                  "Malta", "Netherlands", "Poland", "Portugal", "Romania", "Slovakia", "Slovenia", "Spain", "Sweden",
                  "EUROPEAN UNION", "Iceland", "Norway", "Switzerland", "EFTA", "United Kingdom", "EU + EFTA + UK"]


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ BTS

def parse_bts(rows) -> dict[str, list]:
    """Socrata rows -> {key: [[YYYY-MM-01, value]]}, oldest first, months without the column left out."""
    if not isinstance(rows, list) or not rows:
        raise SourceError("BTS", "resposta sem dados / answer without data")
    out = {k: [] for k in BTS_FIELDS}
    for r in sorted(rows, key=lambda r: str(r.get("date", ""))):
        day = str(r.get("date") or "")[:10]
        if len(day) != 10:
            continue
        for key, col in BTS_FIELDS.items():
            v = _float(r.get(col))
            if v is not None:
                out[key].append([day, v])
    if not any(out.values()):
        raise SourceError("BTS", "colunas mudaram / columns changed")
    return out


def bts(since_year: int) -> tuple[dict, str, bool]:
    def fetch():
        q = urllib.parse.urlencode({"$select": "date," + ",".join(BTS_FIELDS.values()),
                                    "$where": f"date >= '{since_year}-01-01T00:00:00'", "$order": "date", "$limit": "400"})
        return parse_bts(net.get_json(f"{BTS_URL}?{q}", "BTS", timeout=60))
    return cached(f"indstats:bts:{since_year}:v1", TTL, fetch)


# ------------------------------------------------------------------ BCB SGS

def parse_sgs(rows) -> list:
    out = []
    for r in rows if isinstance(rows, list) else []:
        try:
            d, m, y = str(r["data"]).split("/")
            out.append([f"{y}-{m}-{d}", float(r["valor"])])
        except (KeyError, ValueError, TypeError):
            continue
    if not out:
        raise SourceError("BCB", "série vazia / empty series")
    return out


def sgs(code: int, since_year: int) -> tuple[list, str, bool]:
    url = (f"{SGS_URL.format(code=code)}?formato=json&dataInicial=01/01/{since_year}"
           f"&dataFinal={date.today():%d/%m/%Y}")

    def fetch():
        try:
            return parse_sgs(net.get_json(url, "BCB", timeout=60))
        except ValueError:  # the API answers an HTML page when it refuses or is overloaded
            raise SourceError("BCB", f"SGS {code}: resposta não é JSON / answer is not JSON") from None
    return cached(f"indstats:sgs:{code}:{since_year}:v1", TTL, fetch)


# ------------------------------------------------------------------ ACEA

_PCT = re.compile(r"[+-]\d+\.\d")
_GROUPED = re.compile(r"^\d{1,3}(?:,\d{3})*$")


def split_pair(digits: str, pct: float) -> tuple[int, int] | None:
    """'98,48796,784' and +1.8 -> (98487, 96784): the one split into two comma-grouped numbers that matches the %."""
    hits = []
    for i in range(1, len(digits)):
        a, b = digits[:i], digits[i:]
        if _GROUPED.match(a) and _GROUPED.match(b):
            cur, prior = int(a.replace(",", "")), int(b.replace(",", ""))
            if prior and abs((cur / prior - 1) * 100 - pct) <= 0.06:
                hits.append((cur, prior))
    return hits[0] if len(hits) == 1 else None


def parse_row(text: str) -> dict | None:
    """One table row (text runs joined without separators) -> {name, bev, phev, total}; each a (cur, prior) pair or
    None."""
    name = next((c for c in sorted(ACEA_COUNTRIES, key=len, reverse=True) if text.startswith(c)), None)
    if not name:
        return None
    body = re.sub(r"\s+", "", text[len(name):]).replace("−", "-")
    pcts = list(_PCT.finditer(body))
    if len(pcts) < 2:
        return None
    segments, at = [], 0
    for m in pcts:
        segments.append((body[at:m.start()], float(m.group(0))))
        at = m.end()
    if at < len(body):
        return None  # the row ends in the total's % change
    total = split_pair(*segments[-1])
    return {"name": name, "bev": split_pair(*segments[0]), "phev": split_pair(*segments[1]), "total": total} if total else None


def parse_acea(data: bytes) -> dict:
    """The release PDF -> {"month": [rows], "ytd": [rows]} of the two tables by market and power source."""
    items = pdftext.extract(data)
    pages: dict[int, list] = {}
    for p, y, x, t in items:
        pages.setdefault(p, []).append((y, x, t))
    out: dict[str, list] = {}
    for p, runs in sorted(pages.items()):
        rows: list[tuple[float, list]] = []
        for y, x, t in sorted(runs, key=lambda r: (-r[0], r[1])):
            if rows and abs(rows[-1][0] - y) <= 2.0:
                rows[-1][1].append((x, t))
            else:
                rows.append((y, [(x, t)]))
        lines = ["".join(t for _, t in sorted(parts, key=lambda r: r[0])).strip() for _, parts in rows]
        head = " ".join(lines[:6]).upper().replace(" ", "")
        if "POWERSOURCE" not in head:
            continue
        kind = "ytd" if "YEAR-TO-DATE" in head else "month" if "MONTHLY" in head else None
        if not kind or kind in out:
            continue
        got = [r for r in (parse_row(line) for line in lines) if r]
        if got:
            out[kind] = got
    if "month" not in out:
        raise SourceError("ACEA", "tabela mensal não encontrada no PDF / monthly table not found in the PDF")
    return out


def acea_months(today: date, n: int) -> list[tuple[int, int]]:
    """The last n (year, month) a release can exist for, newest first (published about three weeks after the month)."""
    idx = today.year * 12 + today.month - 1 - (1 if today.day >= 18 else 2)
    return [(i // 12, i % 12 + 1) for i in range(idx, idx - n, -1)]


def acea(year: int, month: int) -> tuple[dict, str, bool]:
    url = ACEA_FILE.format(month=MONTH_NAMES[month - 1], year=year)
    return cached(f"indstats:acea:{year}-{month:02d}:v1", 45 * 86400,
                  lambda: parse_acea(net.get_bytes(url, "ACEA", timeout=60)))


def test() -> str:
    """One small live request (the latest BTS month)."""
    got = parse_bts(net.get_json(f"{BTS_URL}?$order=date%20DESC&$limit=18", "BTS", timeout=60))
    last = max((s[-1][0] for s in got.values() if s), default="")
    return f"BTS: {last}"
