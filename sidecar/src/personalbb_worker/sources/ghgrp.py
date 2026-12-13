"""EPA Greenhouse Gas Reporting Program (GHGRP) through the Envirofacts REST service, no key (formats checked live on
2026-12-12).

  PUB_DIM_FACILITY/YEAR/=/<y>/…/CSV           one row per facility: name, state, coordinates, NAICS, parent companies
                                              as "NAME (share%); NAME (share%)".
  PUB_FACTS_SECTOR_GHG_EMISSION/YEAR/=/<y>/…  emissions per facility, sector and gas in t CO2e.
  PUB_DIM_SECTOR/CSV                          sectors and their type: E = direct emitter, S = supplier, I = CO2 injection.
Only direct emitters (type E) are summed, biogenic CO2 (gas BIOCO2) left out, as EPA's own totals do. Only US facilities
above 25,000 t CO2e a year report. A parent's figure is each facility's emissions times its reported ownership share.
Fixtures mode returns a small deterministic set."""

import csv
import io
import re
from datetime import date

from .. import config
from ..kvcache import cached
from ..net import SourceError, get_bytes, now_iso

SOURCE = "EPA GHGRP"
BASE = "https://data.epa.gov/efservice"
PAGE = "https://www.epa.gov/ghgreporting"
TTL = 30 * 86400
BIOGENIC_GAS = 8
_PARENT = re.compile(r"^\s*(.*?)\s*\(\s*([0-9]+(?:\.[0-9]+)?)\s*%\s*\)\s*$")


def _rows(data: bytes, need: tuple[str, ...]):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig", "replace")))
    fields = [f.lower() for f in reader.fieldnames or []]
    if any(n not in fields for n in need):
        raise SourceError(SOURCE, "formato mudou: faltam colunas / format changed: missing columns")
    reader.fieldnames = fields
    return reader


def _num(s) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def parents_of(text: str) -> list[tuple[str, float]]:
    """"A INC (60%); B LP (40%)" -> [("A INC", 0.6), ("B LP", 0.4)]; a name without a share counts whole."""
    out = []
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        m = _PARENT.match(part)
        out.append((m.group(1), min(float(m.group(2)), 100.0) / 100) if m else (part, 1.0))
    return out


def direct_sectors(data: bytes) -> dict[int, str]:
    return {int(float(r["sector_id"])): r["sector_name"] for r in _rows(data, ("sector_id", "sector_name", "sector_type")) if r["sector_type"] == "E"}


def combine(facilities: bytes, emissions: bytes, sectors: dict[int, str]) -> list[dict]:
    """One dict per facility with direct emissions: id, name, state, lat, lon, naics, parents, sector (largest), co2e_t."""
    total: dict[str, dict[int, float]] = {}
    for r in _rows(emissions, ("facility_id", "sector_id", "gas_id", "co2e_emission")):
        sector, gas, value = _num(r["sector_id"]), _num(r["gas_id"]), _num(r["co2e_emission"])
        if value is None or sector is None or int(sector) not in sectors or (gas is not None and int(gas) == BIOGENIC_GAS):
            continue
        cell = total.setdefault(r["facility_id"].split(".")[0], {})
        cell[int(sector)] = cell.get(int(sector), 0.0) + value
    out = []
    for r in _rows(facilities, ("facility_id", "facility_name", "state", "latitude", "longitude", "parent_company")):
        fid = r["facility_id"].split(".")[0]
        parts = total.get(fid)
        if not parts:
            continue
        out.append({"id": fid, "name": r["facility_name"].strip(), "state": r["state"].strip(), "lat": _num(r["latitude"]),
                    "lon": _num(r["longitude"]), "naics": (r.get("naics_code") or "").strip(), "parents": parents_of(r["parent_company"]),
                    "sector": sectors[max(parts, key=parts.get)], "co2e_t": round(sum(parts.values()))})
    if not out:
        raise SourceError(SOURCE, "nenhuma instalação com emissões / no facility with emissions")
    return sorted(out, key=lambda f: -f["co2e_t"])


def _fixture() -> dict:
    rows = [("1", "Refinaria Exemplo", "TX", 29.7, -95.0, "324110", [("EXEMPLO ENERGY CORP", 1.0)], "Refineries", 12_000_000),
            ("2", "Usina a gás Exemplo", "CA", 34.1, -118.2, "221112", [("EXEMPLO POWER LLC", 0.6), ("OUTRO PARTNER LP", 0.4)], "Power Plants", 4_000_000),
            ("3", "Siderúrgica Exemplo", "OH", 41.5, -81.7, "331110", [("EXEMPLO STEEL INC", 1.0)], "Metals", 2_500_000)]
    keys = ("id", "name", "state", "lat", "lon", "naics", "parents", "sector", "co2e_t")
    return {"year": date.today().year - 3, "facilities": [dict(zip(keys, r)) for r in rows]}


def _count(year: int) -> int:
    text = get_bytes(f"{BASE}/PUB_DIM_FACILITY/YEAR/=/{year}/COUNT/JSON", SOURCE, timeout=60).decode("utf-8", "replace")
    m = re.search(r'"TOTALQUERYRESULTS"\s*:\s*(\d+)', text)
    return int(m.group(1)) if m else 0


def _fetch() -> dict:
    newest = date.today().year - 1
    for year in range(newest, newest - 5, -1):
        if _count(year) > 1000:
            break
    else:
        raise SourceError(SOURCE, "sem ano com dados / no year with data")
    facilities = get_bytes(f"{BASE}/PUB_DIM_FACILITY/YEAR/=/{year}/ROWS/0:20000/CSV", SOURCE, timeout=240)
    emissions = get_bytes(f"{BASE}/PUB_FACTS_SECTOR_GHG_EMISSION/YEAR/=/{year}/ROWS/0:60000/CSV", SOURCE, timeout=240)
    sectors = direct_sectors(get_bytes(f"{BASE}/PUB_DIM_SECTOR/CSV", SOURCE, timeout=60))
    return {"year": year, "facilities": combine(facilities, emissions, sectors)}


def facilities() -> tuple[dict, str, bool]:
    """({year, facilities}, ingested_at, stale); the list is sorted by emissions."""
    if config.MODE == "fixtures":
        data = _fixture()
        return data, now_iso(), False
    data, ingested, stale = cached("nrg:ghgrp", TTL, _fetch)
    return data, ingested, stale
