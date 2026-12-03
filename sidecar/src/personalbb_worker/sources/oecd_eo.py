"""OECD Economic Outlook projections (dataflow DSD_EO@DF_EO, the latest edition), keyless (checked live on 2026-12-03:
Economic Outlook 119 of June 2026, 58 areas). One batched query per country (all measures, annual and quarterly), cached
a day; the OECD API allows about 20 queries a minute (requests are spaced 3 s apart by sources/oecd.py, imported here).

  https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD,DSD_EO@DF_EO,/<AREA>.<MEASURES>.A+Q?startPeriod=Y&format=csvfile
  https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD,DSD_EO@DF_EO,/.GDPV_ANNPCT.A?…&format=csvfilewithlabels  coverage

Measures used: GDPV_ANNPCT real GDP growth (quarterly = annualised q/q), GDPV real GDP level (quarterly SAAR), CPV / CGV /
ITV / XGSV / MGSV _ANNPCT demand components, CPI_YTYPCT (CPIH_YTYPCT for HICP areas) headline inflation, PCORE_YTYPCT
(PCOREH_YTYPCT) core inflation, UNR unemployment, CBGDPR current account % of GDP, NLGQ general government net lending
% of GDP, GGFLQ gross financial liabilities % of GDP, IRCB central bank rate, IRS short rate, IRL long rate, EXCHUD
national currency per US dollar (a technical assumption: held constant). The data carry no actual/projection flag
(OBS_STATUS is empty). Editions: odd numbers are June, even numbers December (EO 119 = June 2026)."""

import csv
import io
import re
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes
from . import oecd as _oecd  # noqa: F401  (its import paces the "OECD" source at 3 s per request)

SOURCE = "OECD"
API = "https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD,DSD_EO@DF_EO,"
PAGE = "https://www.oecd.org/en/publications/oecd-economic-outlook_16097408.html"
TTL = 86400
COVERAGE_TTL = 7 * 86400
MEASURES = ("GDPV_ANNPCT", "GDPV", "CPV_ANNPCT", "CGV_ANNPCT", "ITV_ANNPCT", "XGSV_ANNPCT", "MGSV_ANNPCT", "CPI_YTYPCT",
            "CPIH_YTYPCT", "PCORE_YTYPCT", "PCOREH_YTYPCT", "UNR", "CBGDPR", "NLGQ", "GGFLQ", "IRCB", "IRS", "IRL", "EXCHUD")


def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def parse(text: str) -> dict:
    """{"version": "1.5", "areas": {area: {measure: {"A": {"2026": v}, "Q": {"2026Q4": v}}}}}."""
    out: dict = {}
    version = None
    for r in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        v = _f(r.get("OBS_VALUE"))
        p = (r.get("TIME_PERIOD") or "").replace("-", "")
        f = r.get("FREQ")
        if v is None or f not in ("A", "Q") or not re.fullmatch(r"\d{4}(Q[1-4])?", p):
            continue
        m = re.search(r"\(([\d.]+)\)", r.get("DATAFLOW") or r.get("STRUCTURE_ID") or "")
        version = version or (m and m.group(1))
        out.setdefault(r.get("REF_AREA") or "", {}).setdefault(r.get("MEASURE") or "", {}).setdefault(f, {})[p] = v
    if not out:
        raise SourceError(SOURCE, "Economic Outlook sem dados / Economic Outlook without data")
    return {"version": version, "areas": out}


def parse_coverage(text: str) -> dict:
    """{"edition": "Economic Outlook 119", "number": 119, "version": "1.5", "areas": [codes]}."""
    areas, name, version = set(), None, None
    for r in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        if r.get("REF_AREA") and _f(r.get("OBS_VALUE")) is not None:
            areas.add(r["REF_AREA"])
        name = name or r.get("STRUCTURE_NAME")
        m = re.search(r"\(([\d.]+)\)", r.get("STRUCTURE_ID") or "")
        version = version or (m and m.group(1))
    if not areas:
        raise SourceError(SOURCE, "Economic Outlook sem áreas / Economic Outlook without areas")
    n = re.search(r"(\d{3})", name or "")
    return {"edition": name, "number": int(n.group(1)) if n else None, "version": version, "areas": sorted(areas)}


def edition_month(number: int | None) -> str | None:
    """EO 119 -> '2026-06', EO 120 -> '2026-12' (two editions a year since EO 1 of July 1967)."""
    if not number:
        return None
    return f"{2026 + (number - 119) // 2}-06" if number % 2 else f"{2026 + (number - 120) // 2}-12"


def coverage() -> tuple[dict, str, bool]:
    y = date.today().year
    url = f"{API}/.GDPV_ANNPCT.A?startPeriod={y}&endPeriod={y}&format=csvfilewithlabels"
    return cached("ecfc:eo:cov:v1", COVERAGE_TTL, lambda: parse_coverage(get_bytes(url, SOURCE, timeout=60).decode("utf-8", "replace")))


def area(code: str) -> tuple[dict, str, bool]:
    """{measure: {"A": {...}, "Q": {...}}, "_version": "1.5"} of one area (empty measures when the area has none)."""
    if not re.fullmatch(r"[A-Z0-9_]{1,12}", code or ""):
        raise ValueError("área OCDE inválida / invalid OECD area")
    start = date.today().year - 10

    def fetch():
        url = f"{API}/{code}.{'+'.join(MEASURES)}.A+Q?startPeriod={start}&format=csvfile"
        got = parse(get_bytes(url, SOURCE, timeout=90).decode("utf-8", "replace"))
        return {**(got["areas"].get(code) or {}), "_version": got["version"]}
    return cached(f"ecfc:eo:v1:{code}", TTL, fetch)


def test() -> str:
    cov, _, _ = coverage()
    return f"{cov['edition']}: {len(cov['areas'])} areas"
