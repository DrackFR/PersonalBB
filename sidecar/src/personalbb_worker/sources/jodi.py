"""JODI (Joint Organisations Data Initiative) bulk files, keyless (checked live 2026-11-25).

  oil  https://www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/primary/primaryyear2026.csv  (running year)
       …/primary/<YYYY>.csv (closed years): ~8.5 MB each, REF_AREA,TIME_PERIOD,ENERGY_PRODUCT,FLOW_BREAKDOWN,UNIT_MEASURE,
       OBS_VALUE,ASSESSMENT_CODE; "-" and "x" = not available. Only KBD (thousand barrels a day) rows are kept.
  gas  …/gas-data/GAS_world_NewFormat.zip: million m3 rows. The public file stopped at April 2025 (the newest period is said
       wherever it is shown).
Assessment codes: 1 reasonable comparability, 2 consult the metadata, 3 data not assessed."""

import csv
import io
import zipfile
from datetime import date

from ..kvcache import cached
from ..net import SourceError, cached_file

SOURCE = "JODI"
BASE = "https://www.jodidata.org/_resources/files/downloads"
PAGE = "https://www.jodidata.org/"
GAS_URL = f"{BASE}/gas-data/GAS_world_NewFormat.zip"
TTL_NOW = 86400
TTL_PAST = 14 * 86400
OIL_FLOWS = ("INDPROD", "TOTIMPSB", "TOTEXPSB", "REFINOBS", "CLOSTLV", "STOCKCH")
OIL_PRODUCTS = ("CRUDEOIL", "NGL", "TOTCRUDE")
GAS_FLOWS = ("INDPROD", "TOTIMPSB", "TOTEXPSB", "IMPLNG", "EXPLNG", "IMPPIP", "EXPPIP", "TOTDEMC", "CLOSTLV")


def _number(s) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def parse(lines, unit: str, flows, products=None) -> dict[str, dict]:
    """{"AREA|PRODUCT|FLOW": {"YYYY-MM": value}} of one unit (oil stocks come in KBBL whatever the unit asked)."""
    out: dict[str, dict] = {}
    r = csv.DictReader(lines)
    if not r.fieldnames or "OBS_VALUE" not in r.fieldnames:
        raise SourceError(SOURCE, "formato do arquivo mudou / file format changed")
    for x in r:
        f = x["FLOW_BREAKDOWN"]
        want = "KBBL" if unit == "KBD" and f in ("CLOSTLV", "STOCKCH") else unit
        if x["UNIT_MEASURE"] != want or f not in flows or (products and x["ENERGY_PRODUCT"] not in products):
            continue
        v = _number(x["OBS_VALUE"])
        if v is not None:
            out.setdefault(f"{x['REF_AREA']}|{x['ENERGY_PRODUCT']}|{f}", {})[x["TIME_PERIOD"]] = round(v, 2)
    if not out:
        raise SourceError(SOURCE, "arquivo sem observações / file without observations")
    return out


def oil_year(year: int) -> tuple[dict, str, bool]:
    now = year >= date.today().year
    name = f"primaryyear{year}.csv" if now else f"{year}.csv"

    def fetch():
        path, _ = cached_file(f"{BASE}/oil-data/annual-csv/primary/{name}", SOURCE, f"jodi-oil-{year}.csv", TTL_NOW if now else TTL_PAST)
        with open(path, encoding="utf-8-sig", newline="") as f:
            return parse(f, "KBD", OIL_FLOWS, OIL_PRODUCTS)
    return cached(f"dset:jodioil:v1:{year}", TTL_NOW if now else TTL_PAST, fetch)


def gas() -> tuple[dict, str, bool]:
    def fetch():
        path, _ = cached_file(GAS_URL, SOURCE, "jodi-gas.zip", TTL_PAST)
        try:
            with zipfile.ZipFile(path) as z:
                with z.open(next(n for n in z.namelist() if n.lower().endswith(".csv"))) as f:
                    got = parse(io.TextIOWrapper(f, "utf-8-sig", newline=""), "M3", GAS_FLOWS)
        except (zipfile.BadZipFile, StopIteration) as e:
            raise SourceError(SOURCE, f"zip ilegível ({type(e).__name__}) / unreadable zip ({type(e).__name__})") from None
        return {k: kept for k, s in got.items() if (kept := {p: v for p, v in s.items() if p >= "2018"})}
    return cached("dset:jodigas:v1", TTL_PAST, fetch)
