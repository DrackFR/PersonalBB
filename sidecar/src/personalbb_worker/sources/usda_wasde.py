"""USDA supply and demand, keyless (checked live 2026-12-12).

WASDE monthly CSV of the Office of the Chief Economist, one file per report, the values as published:
  https://www.usda.gov/sites/default/files/documents/oce-wasde-report-data-YYYY-MM.csv   (~1 MB)
Columns: WasdeNumber, ReportDate, ReportTitle, Attribute, Commodity, Region, MarketYear, ProjEstFlag, AnnualQuarterFlag,
Value, Unit, ReleaseDate, … A file holds only the current estimate, so a revision is the difference between two files.
Months without a report (e.g. a government shutdown) have no file and are skipped.

FAS PSD Online for what WASDE has no world table of (coffee, sugar, meat, cattle) — latest values only, no vintages:
  https://apps.fas.usda.gov/psdonline/downloads/psd_{coffee,sugar,livestock,cotton}_csv.zip
(grains and oilseeds come from sources/usda_psd.py)."""

import csv
import io
import zipfile
from datetime import date

from .. import config
from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes

SOURCE = "USDA OCE"
BASE = "https://www.usda.gov/sites/default/files/documents"
PAGE = "https://www.usda.gov/about-usda/general-information/staff-offices/office-chief-economist/commodity-markets/wasde-report"
PSD_SOURCE = "USDA FAS"
PSD_BASE = "https://apps.fas.usda.gov/psdonline/downloads"
PSD_PAGE = "https://apps.fas.usda.gov/psdonline/app/index.html"
TTL_LATEST = 6 * 3600
TTL_PAST = 120 * 86400
PSD_TTL = 3 * 86400
MAX_GAP = 6  # months without a file before giving up

# Our key -> (scope, report title, commodity as written in the CSV)
TABLES: dict[tuple[str, str], tuple[str, str]] = {
    ("SOJA", "world"): ("World Soybean Supply and Use", "Oilseed, Soybean"),
    ("SOJA", "us"): ("U.S. Soybeans and Products Supply and Use (Domestic Measure)", "Oilseed, Soybean"),
    ("FARELO", "world"): ("World Soybean Meal Supply and Use", "Soybean Meal"),
    ("FARELO", "us"): ("U.S. Soybeans and Products Supply and Use (Domestic Measure)", "Meal, Soybean"),
    ("OLEO", "world"): ("World Soybean Oil Supply and Use", "Soybean Oil"),
    ("OLEO", "us"): ("U.S. Soybeans and Products Supply and Use (Domestic Measure)", "Oil, Soybean"),
    ("MILHO", "world"): ("World Corn Supply and Use", "Corn"),
    ("MILHO", "us"): ("U.S. Feed Grain and Corn Supply and Use", "Corn"),
    ("TRIGO", "world"): ("World Wheat Supply and Use", "Wheat"),
    ("TRIGO", "us"): ("U.S. Wheat Supply and Use", "Wheat"),
    ("ARROZ", "world"): ("World Rice Supply and Use  (Milled Basis)", "Rice"),
    ("ARROZ", "us"): ("U.S. Rice Supply and Use", "Rice, Rough"),
    ("ALGODAO", "world"): ("World Cotton Supply and Use", "Cotton"),
    ("ALGODAO", "us"): ("U.S. Cotton Supply and Use", "Cotton"),
    ("ACUCAR", "us"): ("U.S. Sugar Supply and Use", "Sugar"),
    ("BOI", "us"): ("U.S. Meats Supply and Use", "Beef"),
    ("SUINO", "us"): ("U.S. Meats Supply and Use", "Pork"),
    ("FRANGO", "us"): ("U.S. Meats Supply and Use", "Broiler"),
}
_WANTED = {v: k for k, v in TABLES.items()}
# The CSV writes the same idea in several ways; one name per idea (others are kept out).
ATTRS = {
    "Area Planted": "area_planted", "Planted": "area_planted", "Area Harvested": "area_harvested", "Harvested": "area_harvested",
    "Harvested Acres": "area_harvested", "Yield per Harvested Acre": "yield", "Yield": "yield",
    "Beginning Stocks": "beginning", "Beginning stocks": "beginning", "Production": "production", "Imports": "imports",
    "Exports": "exports", "Exports, Total": "exports", "Domestic Total": "domestic", "Domestic, Total": "domestic",
    "Total Domestic": "domestic", "Total  Domestic": "domestic", "Domestic Use": "domestic", "Domestic Crush": "crush",
    "Crushings": "crush", "Domestic Feed": "feed", "Feed and Residual": "feed", "Ethanol & by-products": "ethanol",
    "Food, Seed & Industrial": "fsi", "Total Use": "use", "Use, Total": "use", "Ending Stocks": "ending",
    "Ending stocks": "ending", "Ending Stocks, Total": "ending", "Total Supply": "supply", "Supply, Total": "supply",
    "Avg. Farm Price": "farm_price", "Deliveries": "deliveries",
}


def url(ym: str) -> str:
    return f"{BASE}/oce-wasde-report-data-{ym}.csv"


def month_back(ym: str, n: int = 1) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    k = y * 12 + (m - 1) - n
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def parse(text: str) -> dict:
    """{report, release_date, t: {"KEY|scope|Region": {"units": {attr: unit}, "flags": {my: flag}, "v": {my: {attr: value}}}}}."""
    reader = csv.DictReader(io.StringIO(text))
    need = {"ReportTitle", "Attribute", "Commodity", "Region", "MarketYear", "Value", "Unit"}
    if not reader.fieldnames or not need <= {f.lstrip("﻿") for f in reader.fieldnames}:
        raise SourceError(SOURCE, "formato do CSV do WASDE mudou / WASDE CSV format changed")
    out: dict = {}
    report = release = None
    for r in reader:
        r = {k.lstrip("﻿"): v for k, v in r.items() if k}
        report = report or (r.get("ReportDate") or "").strip() or None
        release = release or (r.get("ReleaseDate") or "").strip()[:10] or None
        key = _WANTED.get(((r.get("ReportTitle") or "").strip(), (r.get("Commodity") or "").strip()))
        attr = ATTRS.get((r.get("Attribute") or "").strip())
        if not key or not attr or (r.get("AnnualQuarterFlag") or "Annual").strip() != "Annual":
            continue
        try:
            value = float((r.get("Value") or "").replace(",", ""))
        except ValueError:
            continue
        region = (r.get("Region") or "").strip()
        my = (r.get("MarketYear") or "").strip()
        if not region or not my:
            continue
        cell = out.setdefault(f"{key[0]}|{key[1]}|{region}", {"units": {}, "flags": {}, "v": {}})
        # A U.S. table repeats some rows in metric units under the same commodity: the first unit seen stays.
        unit = (r.get("Unit") or "").strip()
        if cell["units"].setdefault(attr, unit) != unit:
            continue
        flag = (r.get("ProjEstFlag") or "").strip()
        if flag:
            cell["flags"][my] = flag
        cell["v"].setdefault(my, {})[attr] = value
    if not out:
        raise SourceError(SOURCE, "CSV do WASDE sem as tabelas esperadas / WASDE CSV without the expected tables")
    return {"report": report, "release_date": release, "t": out}


def _fetch_month(ym: str) -> dict:
    return parse(get_bytes(url(ym), SOURCE, timeout=90).decode("utf-8-sig", "replace"))


def release(ym: str, latest: bool = False) -> tuple[dict, str, bool]:
    return cached(f"wasde:v1:{ym}", TTL_LATEST if latest else TTL_PAST, lambda: _fetch_month(ym))


def releases(n: int = 2, today: date | None = None) -> list[dict]:
    """The last `n` published reports, newest first: [{ym, report, release_date, t, ingested_at, stale}]."""
    if config.MODE == "fixtures":
        return synthetic(n, today or date.today())
    today = today or date.today()
    ym = f"{today.year:04d}-{today.month:02d}"
    out: list[dict] = []
    gap, first_error = 0, None
    while len(out) < n and gap <= MAX_GAP:
        try:
            data, ingested, stale = release(ym, latest=not out)
            out.append({"ym": ym, **data, "ingested_at": ingested, "stale": stale})
            gap = 0
        except SourceError as e:
            if e.status != 404:
                if not out:
                    first_error = first_error or e
                    raise first_error
                break
            gap += 1
        ym = month_back(ym)
    if not out:
        raise SourceError(SOURCE, "nenhum relatório WASDE nos últimos meses / no WASDE report in the last months")
    return out


def synthetic(n: int, today: date) -> list[dict]:
    """Deterministic made-up releases (fixtures mode only)."""
    out = []
    ym = f"{today.year:04d}-{today.month:02d}"
    y = today.year % 100
    years = [f"20{y - 2:02d}/{y - 1:02d}", f"20{y - 1:02d}/{y:02d}", f"20{y:02d}/{y + 1:02d}"]
    for k in range(n):
        t = {}
        for (key, scope), _ in TABLES.items():
            regions = ["World", "United States", "Brazil", "Argentina", "China"] if scope == "world" else ["United States"]
            for i, region in enumerate(regions):
                base = (400 if region == "World" else 90) + i * 7 + len(key)
                v = {}
                for j, my in enumerate(years):
                    prod = base + j * 5 - k * 0.6
                    v[my] = {"production": prod, "imports": 2.0, "exports": round(prod * 0.3, 2), "domestic": round(prod * 0.65, 2),
                             "ending": round(prod * 0.22 - k * 0.3, 2), "beginning": round(prod * 0.2, 2)}
                t[f"{key}|{scope}|{region}"] = {"units": {a: "FIXTURE" for a in ("production", "imports", "exports", "domestic", "ending", "beginning")},
                                                "flags": {years[1]: "Est.", years[2]: "Proj."}, "v": v}
        out.append({"ym": ym, "report": f"FIXTURE {ym}", "release_date": f"{ym}-10", "t": t, "ingested_at": None, "stale": False})
        ym = month_back(ym)
    return out


# ------------------------------------------------------------------ PSD (coffee, sugar, meats, cotton)

PSD_FILES = {"coffee": "psd_coffee_csv.zip", "sugar": "psd_sugar_csv.zip", "livestock": "psd_livestock_csv.zip", "cotton": "psd_cotton_csv.zip"}
# our key -> (file, commodity code, unit)
PSD_CODES = {
    "CAFE": ("coffee", "0711100", "mil sacas 60 kg / 1000 60-kg bags"),
    "ACUCAR": ("sugar", "0612000", "mil t (valor bruto) / 1000 t raw value"),
    "BOI": ("livestock", "0111000", "mil t equivalente carcaça / 1000 t CWE"),
    "SUINO": ("livestock", "0113000", "mil t equivalente carcaça / 1000 t CWE"),
    "FRANGO": ("livestock", "0115000", "mil t / 1000 t"),
    "ALGODAO": ("cotton", "2631000", "mil fardos 480 lb / 1000 480-lb bales"),
}
PSD_ATTRS = {"028": "production", "057": "imports", "088": "exports", "125": "domestic", "126": "domestic", "139": "food",
             "142": "domestic", "176": "ending", "020": "beginning", "004": "area_harvested"}
PSD_FIRST = 2015


def parse_psd(lines, codes: set[str], first: int = PSD_FIRST) -> dict:
    """{rows: {"CODE|CC|attr": {year: value}}, names: {cc: name}, asof: "YYYY-MM"}."""
    rows: dict[str, dict] = {}
    names: dict[str, str] = {}
    asof = ""
    for x in csv.DictReader(lines):
        c, a, y = x.get("Commodity_Code"), PSD_ATTRS.get(x.get("Attribute_ID", "")), x.get("Market_Year")
        if c not in codes or not a or not y or int(y) < first:
            continue
        try:
            v = float(x["Value"])
        except (ValueError, KeyError):
            continue
        cc = x["Country_Code"]
        names[cc] = x["Country_Name"]
        cell = rows.setdefault(f"{c}|{cc}|{a}", {})
        # "126 total disappearance" and "125 domestic consumption" both mean domestic use: the larger one is the total.
        cell[y] = max(cell.get(y, v), v)
        asof = max(asof, f"{x.get('Calendar_Year', '')}-{x.get('Month', '')}")
    if not rows:
        raise SourceError(PSD_SOURCE, "arquivo PSD sem linhas / PSD file without rows")
    return {"rows": rows, "names": names, "asof": asof}


def psd(kind: str) -> tuple[dict, str, bool]:
    name = PSD_FILES[kind]
    codes = {c for f, c, _ in PSD_CODES.values() if f == kind}

    def fetch():
        path, _ = cached_file(f"{PSD_BASE}/{name}", PSD_SOURCE, name, PSD_TTL)
        try:
            with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as f:
                return parse_psd(io.TextIOWrapper(f, "utf-8-sig", newline=""), codes)
        except (zipfile.BadZipFile, KeyError, IndexError) as e:
            raise SourceError(PSD_SOURCE, f"arquivo PSD ilegível ({type(e).__name__}) / PSD file unreadable ({type(e).__name__})") from None

    if config.MODE == "fixtures":
        return synthetic_psd(codes), None, False
    return cached(f"agri:psd:v1:{kind}", PSD_TTL, fetch)


def synthetic_psd(codes: set[str]) -> dict:
    rows: dict = {}
    names = {"BR": "Brazil", "US": "United States", "CH": "China", "VM": "Vietnam"}
    this = date.today().year
    for code in codes:
        for i, cc in enumerate(names):
            for attr, share in (("production", 1.0), ("domestic", 0.55), ("exports", 0.4), ("imports", 0.05), ("ending", 0.15)):
                rows[f"{code}|{cc}|{attr}"] = {str(y): round((1000 + 100 * i + 10 * (y - this)) * share, 1) for y in range(this - 4, this + 1)}
    return {"rows": rows, "names": names, "asof": f"{this}-01"}
