"""USDA FAS PSD Online bulk files, keyless (checked live 2026-11-25): world supply and demand by country, commodity and
marketing year, as of the latest WASDE month of each row. Units: 1000 tonnes.

  https://apps.fas.usda.gov/psdonline/downloads/psd_grains_pulses_csv.zip   2.9 MB (52 MB unzipped)
  https://apps.fas.usda.gov/psdonline/downloads/psd_oilseeds_csv.zip        3.8 MB (78 MB unzipped)
The marketing years after the running one are USDA forecasts; a marketing year starts in a month that differs by country."""

import csv
import io
import zipfile

from ..kvcache import cached
from ..net import SourceError, cached_file

SOURCE = "USDA FAS"
BASE = "https://apps.fas.usda.gov/psdonline/downloads"
PAGE = "https://apps.fas.usda.gov/psdonline/app/index.html"
TTL = 3 * 86400
FIRST = 2015
FILES = {"grains": "psd_grains_pulses_csv.zip", "oilseeds": "psd_oilseeds_csv.zip"}
COMMODITIES = {"0440000": ["Milho", "Corn"], "0410000": ["Trigo", "Wheat"], "0422110": ["Arroz beneficiado", "Rice, milled"], "0459200": ["Sorgo", "Sorghum"],
               "0430000": ["Cevada", "Barley"], "0452000": ["Aveia", "Oats"],
               "2222000": ["Soja em grão", "Soybeans"], "0813100": ["Farelo de soja", "Soybean meal"], "4232000": ["Óleo de soja", "Soybean oil"],
               "4243000": ["Óleo de palma", "Palm oil"], "2226000": ["Canola (colza)", "Rapeseed"], "2224000": ["Girassol", "Sunflowerseed"]}
ATTR = {"028": ["Produção", "Production"], "057": ["Importação", "Imports"], "088": ["Exportação", "Exports"], "125": ["Consumo doméstico", "Domestic consumption"],
        "176": ["Estoque final", "Ending stocks"], "020": ["Estoque inicial", "Beginning stocks"], "007": ["Esmagamento", "Crush"]}


def parse(lines, first: int = FIRST) -> dict:
    """{rows: {"COMMODITY|COUNTRY|ATTR": {year: 1000 t}}, names: {country code: name}, asof: "YYYY-MM"}."""
    rows: dict[str, dict] = {}
    names: dict[str, str] = {}
    asof = ""
    for x in csv.DictReader(lines):
        c, a, y = x["Commodity_Code"], x["Attribute_ID"], x["Market_Year"]
        if c not in COMMODITIES or a not in ATTR or int(y) < first:
            continue
        try:
            v = float(x["Value"])
        except ValueError:
            continue
        names[x["Country_Code"]] = x["Country_Name"]
        rows.setdefault(f"{c}|{x['Country_Code']}|{a}", {})[y] = v
        asof = max(asof, f"{x['Calendar_Year']}-{x['Month']}")
    rows = {k: s for k, s in rows.items() if any(s.values())}
    if not rows:
        raise SourceError(SOURCE, "arquivo PSD sem linhas / PSD file without rows")
    return {"rows": rows, "names": names, "asof": asof}


def load(kind: str) -> tuple[dict, str, bool]:
    name = FILES[kind]

    def fetch():
        path, _ = cached_file(f"{BASE}/{name}", SOURCE, name, TTL)
        try:
            with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as f:
                return parse(io.TextIOWrapper(f, "utf-8-sig", newline=""))
        except (zipfile.BadZipFile, KeyError) as e:
            raise SourceError(SOURCE, f"arquivo PSD ilegível ({type(e).__name__}) / PSD file unreadable ({type(e).__name__})") from None
    return cached(f"dset:psd:v1:{kind}", TTL, fetch)
