"""Ember open data (no key, CC BY 4.0): monthly electricity generation by source and European wholesale prices.

Generation: one 29 MB CSV of 99 areas (columns Area, ISO 3 code, Date YYYY-MM-01, Electricity source, Is aggregated
source, Generation (TWh)...). It is downloaded whole, reduced once to AREAS and the non-aggregated sources, and only the
reduced table is kept; the route that uses it runs it in the background (bnef.py). Prices: a 122 kB CSV, monthly average
day-ahead price per country, EUR/MWh. Both checked live on 2026-11-25. The Ember API needs a key and is not used.
"""

import csv
import io
import math

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "Ember"
GENERATION = "https://files.ember-energy.org/public-downloads/generation/outputs/release_generation_monthly_global.csv"
PRICES = ("https://storage.googleapis.com/emb-prod-bkt-publicdata/public-downloads/price/outputs/"
          "european_wholesale_electricity_price_data_monthly.csv")
PAGE = "https://ember-energy.org/data/monthly-electricity-data/"
PRICE_PAGE = "https://ember-energy.org/data/european-wholesale-electricity-price-data/"
TTL_GENERATION = 15 * 86400
TTL_PRICES = 2 * 86400
# Ember's area name -> the code used everywhere in BNEF (OWID's)
AREAS = {"World": "OWID_WRL", "Brazil": "BRA", "United States": "USA", "China": "CHN", "EU": "OWID_EU27", "India": "IND",
         "Germany": "DEU", "France": "FRA", "United Kingdom": "GBR", "Spain": "ESP", "Italy": "ITA", "Japan": "JPN",
         "South Korea": "KOR", "Australia": "AUS", "Canada": "CAN", "Mexico": "MEX", "Argentina": "ARG", "Chile": "CHL",
         "Colombia": "COL", "Portugal": "PRT", "Poland": "POL", "Netherlands": "NLD", "Norway": "NOR", "Sweden": "SWE",
         "Denmark": "DNK", "South Africa": "ZAF", "Uruguay": "URY", "Egypt": "EGY", "Morocco": "MAR", "Viet Nam": "VNM",
         "Thailand": "THA", "Russia": "RUS", "Russian Federation": "RUS", "Turkey": "TUR", "Türkiye": "TUR",
         "Republic of Korea": "KOR", "Indonesia": "IDN"}
MIX = ("Hydro", "Wind", "Solar", "Bioenergy", "Other renewables", "Nuclear", "Gas", "Coal", "Other fossil")


def reduce_generation(data: bytes) -> dict:
    """{area code: {month "YYYY-MM": [TWh of each MIX source | None]}}."""
    reader = csv.reader(io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", errors="replace", newline=""))
    header = next(reader, [])
    need = ("Area", "Date", "Electricity source", "Generation (TWh)")
    if any(c not in header for c in need):
        raise SourceError(SOURCE, "formato do CSV mensal mudou / monthly CSV format changed")
    ia, idt, isrc, igen = (header.index(c) for c in need)
    pos = {s: i for i, s in enumerate(MIX)}
    out: dict[str, dict[str, list[float | None]]] = {}
    for row in reader:
        code = AREAS.get(row[ia]) if len(row) > igen else None
        j = pos.get(row[isrc]) if code else None
        if j is None or not row[igen]:
            continue
        try:
            x = float(row[igen])
        except ValueError:
            continue
        if math.isfinite(x):
            out.setdefault(code, {}).setdefault(row[idt][:7], [None] * len(MIX))[j] = x
    if not out:
        raise SourceError(SOURCE, "CSV mensal sem as áreas esperadas / monthly CSV without the expected areas")
    return out


def parse_prices(data: bytes) -> dict[str, dict[str, float]]:
    """{ISO3: {month: EUR/MWh}}."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig", "replace")))
    header = next(reader, [])
    need = ("ISO3 Code", "Date", "Price (EUR/MWhe)")
    if any(c not in header for c in need):
        raise SourceError(SOURCE, "formato dos preços mudou / price format changed")
    ic, idt, ip = (header.index(c) for c in need)
    out: dict[str, dict[str, float]] = {}
    for row in reader:
        if len(row) <= ip or not row[ip].strip():
            continue
        try:
            x = float(row[ip])
        except ValueError:
            continue
        if math.isfinite(x):
            out.setdefault(row[ic], {})[row[idt][:7]] = x
    if not out:
        raise SourceError(SOURCE, "arquivo de preços vazio / empty price file")
    return out


def fetch_generation() -> dict:
    return reduce_generation(get_bytes(GENERATION, SOURCE, timeout=120))


def prices() -> tuple[dict, str, bool]:
    return cached("bnef:ember:prices", TTL_PRICES, lambda: parse_prices(get_bytes(PRICES, SOURCE, timeout=40)))
