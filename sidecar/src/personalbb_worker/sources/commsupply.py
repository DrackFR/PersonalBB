"""Who produces (and exports) each commodity, and LME daily settlement prices: the public inputs of CPLY / CRR
(commresearch.py).

USGS      Mineral Commodity Summaries data release (ScienceBase, annual CSV): world mine or smelter production by
          country for metals and fertiliser minerals; the last year is USGS's estimate.
OWID      Our World in Data grapher CSVs (CC BY 4.0; Energy Institute / EIA data): oil and gas production by country.
USDA FAS  PSD Online bulk files: agricultural production and exports by country and marketing year; the running and
          later years are USDA forecasts.
LME       cash settlement prices as published daily by Westmetall (public HTML table, one year per page).

Shares are of the sum of the countries in the same file (or the file's own world total when it has one). Parsers are
pure; fetches cache the parsed result in kv (`commsupply:*`).
"""

import csv
import io
import re
import zipfile
from datetime import date

from .. import net
from ..kvcache import cached
from ..net import SourceError, cached_file

TTL = 7 * 86400
TOP = 10
USGS_URL = ("https://www.sciencebase.gov/catalog/file/get/696a75d5d4be0228872d3bf8"
            "?f=__disk__eb%2F4d%2Fd1%2Feb4dd129d4f08cfba010a8b11cbbd2d88bbefdcb")
USGS_PAGE = "https://www.sciencebase.gov/catalog/item/696a75d5d4be0228872d3bf8"
USGS_SOURCE = "USGS Mineral Commodity Summaries 2026"
# our commodity key -> [(USGS commodity, statistics detail, pt, en)]
USGS_ITEMS = {
    "COBRE": [("Copper", "Mine production", "Produção de mina", "Mine production")],
    "MINERIO": [("Iron Ore", "Mine production: Usable ore", "Produção de minério utilizável", "Usable ore production")],
    "NIQUEL": [("Nickel", "Mine production", "Produção de mina", "Mine production")],
    "ALUMINIO": [("Aluminum", "Smelter production", "Produção de alumínio primário", "Smelter production")],
    "OURO": [("Gold", "Mine production", "Produção de mina", "Mine production")],
    "PRATA": [("Silver", "Mine production", "Produção de mina", "Mine production")],
    "ZINCO": [("Zinc", "Mine production", "Produção de mina", "Mine production")],
    "CHUMBO": [("Lead", "Mine production", "Produção de mina", "Mine production")],
    "LITIO": [("Lithium", "Mine production", "Produção de mina", "Mine production")],
    "FERTILIZANTE": [("Potash", "Mine production", "Potássio (mina)", "Potash (mine)"),
                     ("Phosphate Rock", "Mine production", "Rocha fosfática", "Phosphate rock"),
                     ("Nitrogen (Fixed)", "Plant production", "Nitrogênio (amônia)", "Nitrogen (ammonia)")],
}
OWID_URL = "https://ourworldindata.org/grapher/{slug}.csv?v=1&csvType=full&useColumnShortNames=true"
OWID_ITEMS = {"PETROLEO": ("oil-production-by-country", "Produção de petróleo", "Oil production"),
              "GAS": ("gas-production-by-country", "Produção de gás natural", "Natural gas production")}
PSD_BASE = "https://apps.fas.usda.gov/psdonline/downloads"
PSD_PAGE = "https://apps.fas.usda.gov/psdonline/app/index.html"
PSD_ITEMS = {"SOJA": ("psd_oilseeds_csv.zip", "2222000"), "MILHO": ("psd_grains_pulses_csv.zip", "0440000"),
             "TRIGO": ("psd_grains_pulses_csv.zip", "0410000"), "ARROZ": ("psd_grains_pulses_csv.zip", "0422110"),
             "CEVADA": ("psd_grains_pulses_csv.zip", "0430000"), "CAFE": ("psd_coffee_csv.zip", "0711100"),
             "ACUCAR": ("psd_sugar_csv.zip", "0612000"), "ALGODAO": ("psd_cotton_csv.zip", "2631000"),
             "BOI": ("psd_livestock_csv.zip", "0111000"), "SUINO": ("psd_livestock_csv.zip", "0113000"),
             "FRANGO": ("psd_livestock_csv.zip", "0115000")}
PSD_METRICS = {"028": ("production", "Produção", "Production"), "088": ("exports", "Exportação", "Exports")}
LME_URL = "https://www.westmetall.com/en/markdaten.php?action=table&field=LME_{code}_cash"
LME = {"LME_AL": ("Al", "Alumínio (LME, à vista)", "Aluminium (LME cash)"), "LME_ZN": ("Zn", "Zinco (LME, à vista)", "Zinc (LME cash)"),
       "LME_NI": ("Ni", "Níquel (LME, à vista)", "Nickel (LME cash)"), "LME_PB": ("Pb", "Chumbo (LME, à vista)", "Lead (LME cash)"),
       "LME_SN": ("Sn", "Estanho (LME, à vista)", "Tin (LME cash)")}
MONTHS = {m: i + 1 for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August",
                                           "September", "October", "November", "December"))}


def top_rows(values: dict[str, float], world: float | None = None) -> tuple[list[dict], float]:
    """(largest TOP countries with shares, world total)."""
    total = world or sum(values.values())
    rows = sorted(values.items(), key=lambda x: -x[1])[:TOP]
    return [{"country": c, "value": v, "share": round(v / total, 6) if total else None} for c, v in rows if v > 0], total


# ------------------------------------------------------------------ USGS

def _number(s: str) -> float | None:
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return None  # "W" (withheld), "—", "NA"


def parse_usgs(text: str) -> dict:
    """The MCS CSV -> {key: [{pt, en, year, unit, world, rows}]} for USGS_ITEMS."""
    found: dict[tuple, dict] = {}
    for r in csv.DictReader(io.StringIO(text)):
        if not (r.get("Section") or "").startswith("World") or r.get("Statistics") != "Production":
            continue
        value = _number(r.get("Value"))
        if value is None:
            continue
        name, detail = r.get("Commodity") or "", r.get("Statistics_detail") or ""
        base = detail.removesuffix(": rounded")
        found.setdefault((name, base), {}).setdefault(r.get("Year"), {})[r.get("Country") or ""] = (value, r.get("Unit"))
    out: dict[str, list] = {}
    for key, items in USGS_ITEMS.items():
        for name, detail, pt, en in items:
            got = next((v for (n, d), v in found.items() if n.startswith(name) and d == detail), None)
            if not got:
                continue
            year = max(got)
            countries = got[year]
            unit = next(iter(countries.values()))[1]
            world = next((v for c, (v, _) in countries.items() if c.startswith("World")), None)
            values = {c: v for c, (v, _) in countries.items() if not c.startswith(("World", "Other"))}
            rows, total = top_rows(values, world)
            out.setdefault(key, []).append({"pt": pt, "en": en, "year": year, "unit": unit, "world": total, "rows": rows})
    if not out:
        raise SourceError("USGS", "arquivo sem produção mundial / file without world production")
    return out


def usgs() -> tuple[dict, str, bool]:
    return cached("commsupply:usgs:v1", 30 * 86400,
                  lambda: parse_usgs(net.get_bytes(USGS_URL, "USGS", timeout=120).decode("cp1252", "replace")))


# ------------------------------------------------------------------ OWID

def parse_owid(text: str) -> dict:
    """A production-by-country grapher CSV -> {year, unit, world, rows} of the latest year."""
    reader = csv.reader(io.StringIO(text))
    head = next(reader, [])
    if len(head) < 4:
        raise SourceError("OWID", "formato mudou / format changed")
    years: dict[int, dict[str, float]] = {}
    world: dict[int, float] = {}
    for row in reader:
        if len(row) < 4 or not row[2].isdigit():
            continue
        value = _number(row[3])
        if value is None:
            continue
        year = int(row[2])
        if row[1] == "OWID_WRL":
            world[year] = value
        elif len(row[1]) == 3:  # countries only: regions and income groups have no ISO code
            years.setdefault(year, {})[row[0]] = value
    if not years:
        raise SourceError("OWID", "arquivo sem países / file without countries")
    year = max(years)
    rows, total = top_rows(years[year], world.get(year))
    return {"year": str(year), "unit": "TWh", "world": total, "rows": rows}


def owid(key: str) -> tuple[list, str, bool]:
    slug, pt, en = OWID_ITEMS[key]
    return cached(f"commsupply:owid:{slug}:v1", TTL,
                  lambda: [{"pt": pt, "en": en, **parse_owid(net.get_bytes(OWID_URL.format(slug=slug), "OWID", timeout=90).decode("utf-8", "replace"))}])


# ------------------------------------------------------------------ USDA PSD

def parse_psd(lines, code: str, today_year: int) -> list:
    """PSD rows of one commodity -> production and exports of the latest marketing year not after `today_year`."""
    got: dict[str, dict[int, dict[str, float]]] = {}
    unit = ""
    for x in csv.DictReader(lines):
        attr = x.get("Attribute_ID")
        if x.get("Commodity_Code") != code or attr not in PSD_METRICS:
            continue
        value, year = _number(x.get("Value")), int(x.get("Market_Year") or 0)
        if value is None or not year or year > today_year:
            continue
        unit = (x.get("Unit_Description") or "").strip("() ")
        got.setdefault(attr, {}).setdefault(year, {})[x.get("Country_Name") or ""] = value
    out = []
    for attr, (_name, pt, en) in PSD_METRICS.items():
        if attr not in got:
            continue
        year = max(got[attr])
        rows, total = top_rows(got[attr][year])
        out.append({"pt": pt, "en": en, "year": f"{year}/{(year + 1) % 100:02d}", "unit": unit, "world": total, "rows": rows})
    if not out:
        raise SourceError("USDA FAS", "produto sem linhas no arquivo PSD / commodity without rows in the PSD file")
    return out


def psd(key: str) -> tuple[list, str, bool]:
    name, code = PSD_ITEMS[key]

    def fetch():
        path, _ = cached_file(f"{PSD_BASE}/{name}", "USDA FAS", name, TTL)
        try:
            with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as f:
                return parse_psd(io.TextIOWrapper(f, "utf-8-sig", newline=""), code, date.today().year)
        except (zipfile.BadZipFile, KeyError, ValueError) as e:
            raise SourceError("USDA FAS", f"arquivo PSD ilegível ({type(e).__name__}) / PSD file unreadable") from None
    return cached(f"commsupply:psd:{key}:v1", TTL, fetch)


def supply(key: str) -> tuple[list, dict] | None:
    """(tables, {source, url, ingested_at, stale}) of one commodity, or None when no public file covers it."""
    if key in PSD_ITEMS:
        data, at, stale = psd(key)
        meta = {"source": "USDA FAS PSD", "url": PSD_PAGE}
    elif key in OWID_ITEMS:
        data, at, stale = owid(key)
        meta = {"source": "Our World in Data (Energy Institute / EIA), CC BY 4.0", "url": f"https://ourworldindata.org/grapher/{OWID_ITEMS[key][0]}"}
    elif key in USGS_ITEMS:
        all_, at, stale = usgs()
        data, meta = all_.get(key), {"source": USGS_SOURCE, "url": USGS_PAGE}
        if not data:
            return None
    else:
        return None
    return data, {**meta, "ingested_at": at, "stale": stale}


# ------------------------------------------------------------------ LME

_LME_ROW = re.compile(r"<td[^>]*>\s*(\d{1,2})\.\s*([A-Za-z]+)\s+(\d{4})\s*</td>\s*<td[^>]*>\s*([\d,]+\.\d+)\s*</td>")


def parse_lme(html: str) -> list:
    """[[YYYY-MM-DD, cash US$/t]] oldest first."""
    out = {}
    for d, month, y, value in _LME_ROW.findall(html):
        if month in MONTHS:
            out[f"{y}-{MONTHS[month]:02d}-{int(d):02d}"] = float(value.replace(",", ""))
    if not out:
        raise SourceError("Westmetall", "tabela de preços não encontrada / price table not found")
    return [[k, out[k]] for k in sorted(out)]


def lme(key: str) -> tuple[list, str, bool]:
    """Cash settlements of the last two calendar years."""
    code = LME[key][0]
    year = date.today().year

    def one(url: str) -> list:
        return parse_lme(net.get_bytes(url, "Westmetall", timeout=60).decode("utf-8", "replace"))

    def fetch():
        now = one(LME_URL.format(code=code))
        try:
            before = one(f"{LME_URL.format(code=code)}&year={year - 1}")
        except SourceError:
            before = []
        return [list(p) for p in sorted({d: v for d, v in before + now}.items())]
    return cached(f"commsupply:lme:{code}:v1", 6 * 3600, fetch)


def test() -> str:
    """One small live request (LME zinc)."""
    got = parse_lme(net.get_bytes(LME_URL.format(code="Zn"), "Westmetall", timeout=60).decode("utf-8", "replace"))
    return f"LME Zn {got[-1][0]}: {got[-1][1]}"
