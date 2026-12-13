"""EMIS (emissions by country, region and sector), EMNA (North America) and EMIT (emitting companies).

Sources (keyless):
  Our World in Data  "greenhouse-gas-emissions-by-sector" (Climate Watch, to 2023) and "total-ghg-emissions" (all gases
      in t CO2e including land use, Jones et al., to 2024): every country plus the regional aggregates.
  EPA GHGRP          US facilities above 25,000 t CO2e a year, with their parent companies (sources/ghgrp.py).
  ICAP               carbon prices of the North American trading systems (sources/carbonfeeds.py).
A company's figure is the sum of the facilities it reports as parent, weighted by its ownership share: US operations
only, direct emissions only (no scope 2 or 3). A ticker is matched to parents by the company's registered name (exact
normalised name, or the name followed by more words); the matched parent names are listed so the reader can check.
ROUTES_GET: /api/emis/regions, /api/emis/na, /api/emit, /api/emit/<ticker>."""

import csv
import io
import re
from datetime import date

from . import config, secmaster
from .kvcache import cached
from .net import SourceError, cached_file, now_iso
from .sources import carbonfeeds as carbon
from .sources import energyfeeds as feeds
from .sources import ghgrp

OWID = "OWID"
OWID_URL = "https://ourworldindata.org/grapher/{slug}.csv?csvType=full"
OWID_PAGE = "https://ourworldindata.org/co2-and-greenhouse-gas-emissions"
SECTOR_SLUG = "greenhouse-gas-emissions-by-sector"
TOTAL_SLUG = "total-ghg-emissions"
TTL = 7 * 86400
FIRST_YEAR = 1990

REGIONS = {"OWID_WRL": ("Mundo", "World"), "OWID_NAM": ("América do Norte", "North America"), "OWID_SAM": ("América do Sul", "South America"),
           "OWID_EUR": ("Europa", "Europe"), "OWID_EU27": ("União Europeia (27)", "European Union (27)"), "OWID_ASI": ("Ásia", "Asia"),
           "OWID_AFR": ("África", "Africa"), "OWID_OCE": ("Oceania", "Oceania")}
SECTORS = {
    "Agriculture": ("Agropecuária", "Agriculture"), "Land-use change and forestry": ("Uso da terra e florestas", "Land use and forestry"),
    "Waste": ("Resíduos", "Waste"), "Buildings": ("Edificações", "Buildings"), "Industry": ("Processos industriais", "Industrial processes"),
    "Manufacturing and construction": ("Manufatura e construção", "Manufacturing and construction"), "Transport": ("Transporte", "Transport"),
    "Electricity and heat": ("Eletricidade e calor", "Electricity and heat"), "Fugitive emissions": ("Emissões fugitivas", "Fugitive emissions"),
    "Other fuel combustion": ("Outra queima de combustível", "Other fuel combustion"), "Aviation and shipping": ("Aviação e navegação", "Aviation and shipping"),
}
NORTH_AMERICA = (("USA", "Estados Unidos", "United States"), ("CAN", "Canadá", "Canada"), ("MEX", "México", "Mexico"))
NA_SYSTEMS = ("Regional Greenhouse Gas Initiative", "California", "Québec", "Washington Cap-and-Invest")
SUFFIXES = {"INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LLC", "LP", "LLP", "PLC", "LTD", "LIMITED", "HOLDINGS", "HOLDING",
            "GROUP", "THE", "NV", "SA", "AG", "SE", "CLASS", "COMMON", "STOCK"}


def parse_owid(data: bytes) -> dict:
    """{columns, names: {code: entity}, rows: {code: {year: [values]}}} of a full grapher CSV, from FIRST_YEAR."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig", "replace")))
    header = next(reader, [])
    if header[:3] != ["Entity", "Code", "Year"]:
        raise SourceError(OWID, "formato do CSV mudou / CSV format changed")
    names, rows = {}, {}
    for r in reader:
        if len(r) < 4 or not r[1]:
            continue
        try:
            year = int(r[2])
            if year < FIRST_YEAR:
                continue
            values = [float(x) if x.strip() else None for x in r[3:len(header)]]
        except ValueError:
            continue
        names[r[1]] = r[0]
        rows.setdefault(r[1], {})[year] = values
    return {"columns": header[3:], "names": names, "rows": rows}


def _fixture_owid(columns: list[str]) -> dict:
    codes = {**{k: v[1] for k, v in REGIONS.items()}, "BRA": "Brazil", "USA": "United States", "CHN": "China", "IND": "India",
             "CAN": "Canada", "MEX": "Mexico"}
    rows = {c: {y: [1e8 * (i + 2) * (j + 1) / len(columns) * (1 + (y - 2000) / 100) for j in range(len(columns))] for y in range(1990, 2024)}
            for i, c in enumerate(codes)}
    return {"columns": columns, "names": codes, "rows": rows}


def owid_table(slug: str) -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return _fixture_owid(list(SECTORS) if slug == SECTOR_SLUG else ["total"]), now_iso(), False

    def fetch():
        path, _ = cached_file(OWID_URL.format(slug=slug), OWID, f"full_{slug}.csv", TTL)
        data = parse_owid(path.read_bytes())
        data["rows"] = {c: {str(y): v for y, v in by.items()} for c, by in data["rows"].items()}
        return data
    data, ingested, stale = cached(f"nrg:ghg:{slug}", TTL, fetch)
    data["rows"] = {c: {int(y): v for y, v in by.items()} for c, by in data["rows"].items()}
    return data, ingested, stale


def total_row(code: str, table: dict, world: dict) -> dict | None:
    """Latest total of one entity: Mt CO2e, change over 1 and 10 years, share of the world and the series."""
    by = table["rows"].get(code) or {}
    have = sorted(y for y, v in by.items() if v and v[0] is not None)
    if not have:
        return None
    year = have[-1]
    value = by[year][0]

    def at(y):
        row = by.get(y)
        return row[0] if row else None
    world_row = world.get(year)
    prev, ten = at(year - 1), at(year - 10)
    return {"code": code, "name": table["names"].get(code, code), "year": year, "mt": value / 1e6,
            "y_pct": (value / prev - 1) * 100 if prev else None, "y10_pct": (value / ten - 1) * 100 if ten else None,
            "share": value / world_row[0] * 100 if world_row and world_row[0] else None,
            "points": [[y, round(by[y][0] / 1e6, 2)] for y in have]}


def sector_block(code: str, table: dict) -> dict:
    by = table["rows"].get(code) or {}
    if not by:
        return {"year": None, "sectors": [], "years": []}
    year = max(by)
    columns = table["columns"]
    total = sum(v for v in by[year] if v is not None and v > 0)
    sectors = []
    for i, name in enumerate(columns):
        value = by[year][i]
        if value is None:
            continue
        pt, en = SECTORS.get(name, (name, name))
        sectors.append({"id": name, "name_pt": pt, "name_en": en, "mt": value / 1e6, "share": value / total * 100 if total and value > 0 else None,
                        "points": [[y, round(by[y][i] / 1e6, 2)] for y in sorted(by) if by[y][i] is not None]})
    return {"year": year, "sectors": sorted(sectors, key=lambda s: -s["mt"]), "years": sorted(by)}


def _named(row: dict) -> dict:
    pt, en = REGIONS.get(row["code"], (row["name"], row["name"]))
    return {**row, "name_pt": pt, "name_en": en}


def build_regions(totals: dict, sectors: dict, selected: str) -> dict:
    world = totals["rows"].get("OWID_WRL") or {}
    regions = [r for r in (total_row(c, totals, world) for c in REGIONS) if r]
    countries = [r for r in (total_row(c, totals, world) for c in totals["rows"] if not c.startswith("OWID")) if r]
    countries.sort(key=lambda r: -r["mt"])
    chosen = total_row(selected, totals, world)
    return {"regions": [_named(r) for r in regions], "countries": [_named(r) for r in countries[:40]],
            "selected": _named(chosen) if chosen else None, **sector_block(selected, sectors),
            "codes": sorted([[c, n] for c, n in totals["names"].items() if c in sectors["rows"]], key=lambda x: x[1]),
            "unit": "Mt CO2e"}


def _load(errors: list) -> tuple[dict, dict, str | None, bool]:
    a = feeds.attempt(errors, owid_table, TOTAL_SLUG)
    b = feeds.attempt(errors, owid_table, SECTOR_SLUG)
    if not a and not b:
        raise SourceError(OWID, "; ".join(errors) or "sem dados / no data")
    empty = {"columns": [], "names": {}, "rows": {}}
    stamps = [x[1] for x in (a, b) if x and x[1]]
    return (a[0] if a else empty), (b[0] if b else empty), min(stamps, default=None), bool((a and a[2]) or (b and b[2]))


def h_regions(q):
    code = str(q.get("code") or "OWID_WRL").upper()
    if not re.fullmatch(r"[A-Z0-9_]{3,12}", code):
        raise ValueError("code: ISO-3 ou OWID_xxx / ISO-3 or OWID_xxx")
    errors: list = []
    totals, sectors, ingested, stale = _load(errors)
    return {"code": code, **build_regions(totals, sectors, code), "errors": errors,
            **feeds.prov("Our World in Data (Climate Watch · Jones et al.)", OWID_PAGE, ingested, stale)}


# ------------------------------------------------------------------ companies (GHGRP)

def normal(name: str) -> str:
    words = [w for w in re.split(r"[^A-Z0-9&]+", (name or "").upper()) if w]
    while words and words[-1] in SUFFIXES:
        words.pop()
    while words and words[0] == "THE":
        words.pop(0)
    return " ".join(words)


def by_parent(facilities: list[dict]) -> list[dict]:
    """Totals per parent company (ownership-weighted), largest first."""
    out: dict[str, dict] = {}
    for f in facilities:
        for name, share in f["parents"]:
            key = name.upper().strip()
            p = out.setdefault(key, {"name": name.strip(), "co2e_t": 0.0, "facilities": 0, "sectors": {}, "states": set()})
            value = f["co2e_t"] * share
            p["co2e_t"] += value
            p["facilities"] += 1
            p["sectors"][f["sector"]] = p["sectors"].get(f["sector"], 0.0) + value
            p["states"].add(f["state"])
    rows = []
    for p in out.values():
        main = max(p["sectors"], key=p["sectors"].get)
        rows.append({"name": p["name"], "co2e_t": round(p["co2e_t"]), "facilities": p["facilities"], "sector": main,
                     "states": len(p["states"])})
    return sorted(rows, key=lambda r: -r["co2e_t"])


def _group(facilities: list[dict], key: str, limit: int = 20) -> list[dict]:
    out: dict[str, float] = {}
    for f in facilities:
        out[f[key]] = out.get(f[key], 0.0) + f["co2e_t"]
    return [{"name": k, "co2e_t": round(v)} for k, v in sorted(out.items(), key=lambda kv: -kv[1])[:limit]]


def matches(parent: str, company: str) -> bool:
    """Same words once legal suffixes are dropped, ignoring spaces ("EXXONMOBIL" = "EXXON MOBIL"); a longer parent name
    counts only when the company's name has two words or more, so "SOUTHERN" does not take "SOUTHERN COPPER"."""
    p, c = normal(parent).split(), normal(company).split()
    if not p or not c:
        return False
    joined = "".join(c)
    if "".join(p) == joined:
        return True
    return len(c) > 1 and "".join(p[:len(c)]) == joined


def _facility_row(f: dict, share: float = 1.0) -> dict:
    return {"id": f["id"], "name": f["name"], "state": f["state"], "lat": f["lat"], "lon": f["lon"], "sector": f["sector"],
            "co2e_t": round(f["co2e_t"] * share), "share": share, "parents": "; ".join(f"{n} ({s * 100:g}%)" for n, s in f["parents"])}


def company_view(data: dict, company: str) -> dict:
    """Facilities of the parents whose registered name matches `company`, ownership-weighted."""
    names, rows = set(), []
    for f in data["facilities"]:
        mine = [(n, s) for n, s in f["parents"] if matches(n, company)]
        if mine:
            names.update(n for n, _ in mine)
            rows.append(_facility_row(f, sum(s for _, s in mine)))
    rows.sort(key=lambda r: -r["co2e_t"])
    return {"company": company, "parents": sorted(names), "facilities": rows[:200], "n_facilities": len(rows),
            "co2e_t": sum(r["co2e_t"] for r in rows) if rows else None,
            "by_sector": _group(rows, "sector"), "by_state": _group(rows, "state")}


def _ghgrp_prov(errors: list, ingested, stale) -> dict:
    return {"errors": errors, **feeds.prov("EPA GHGRP (Envirofacts)", ghgrp.PAGE, ingested, stale)}


def h_emit(q):
    sector = str(q.get("sector") or "").strip()
    query = " ".join(str(q.get("q") or "").split())[:80]
    data, ingested, stale = ghgrp.facilities()
    facilities = data["facilities"]
    sectors = sorted({f["sector"] for f in facilities})
    if sector:
        facilities = [f for f in facilities if f["sector"] == sector]
    parents = by_parent(facilities)
    found = None
    if query:
        words = [w for w in re.split(r"\s+", query.upper()) if w]
        parents = [p for p in parents if all(w in p["name"].upper() for w in words)]
        found = [_facility_row(f) for f in facilities
                 if all(w in f["name"].upper() for w in words) or any(all(w in n.upper() for w in words) for n, _ in f["parents"])][:200]
    return {"year": data["year"], "query": query or None, "sector": sector or None, "sectors": sectors, "parents": parents[:60],
            "facilities": found if found is not None else [_facility_row(f) for f in facilities[:60]],
            "total_t": sum(f["co2e_t"] for f in facilities), "n_facilities": len(facilities),
            "by_sector": _group(facilities, "sector"), "by_state": _group(facilities, "state"), "computed": True,
            **_ghgrp_prov([], ingested, stale)}


_B3 = re.compile(r"^[A-Z]{4}[0-9]{1,2}[A-Z]?$")


def security_id(raw: str) -> tuple[str, str]:
    """(bare ticker, the id the registry resolves) from "PETR4", "PETR4.SA", "PETR4 BZ", "XOM", "XOM.US" or "XOM US"."""
    t = " ".join(raw.upper().split()).removesuffix(" BZ").removesuffix(".SA").removesuffix(" US").removesuffix(".US")
    return t, t if _B3.match(t) else f"{t}.US"


def h_emit_ticker(q, ticker):
    ticker, key = security_id(ticker)
    try:
        ids = secmaster.ids_for(key)
    except Exception:  # noqa: BLE001 — no registry entry: say so instead of guessing
        ids = {}
    name = ids.get("name")
    if not name:
        raise ValueError(f"EMIT: sem nome registrado para {ticker} / no registered name for {ticker}")
    data, ingested, stale = ghgrp.facilities()
    return {"ticker": ticker, "year": data["year"], **company_view(data, name), "computed": True, **_ghgrp_prov([], ingested, stale)}


# ------------------------------------------------------------------ North America

def na_prices(errors: list) -> list[dict]:
    from . import carbonmarket
    got = feeds.attempt(errors, carbon.icap)
    if not got:
        return []
    rows = [carbonmarket.market_row(s) for s in got[0] if any(k.lower() in s["name"].lower() for k in NA_SYSTEMS)]
    return [r for r in rows if r["active"]]


def h_na(q):
    errors: list = []
    totals, sectors, ingested, stale = _load(errors)
    world = totals["rows"].get("OWID_WRL") or {}
    countries = []
    for code, pt, en in NORTH_AMERICA:
        row = total_row(code, totals, world)
        if row:
            countries.append({**row, "name_pt": pt, "name_en": en, **sector_block(code, sectors)})
    us = None
    got = feeds.attempt(errors, ghgrp.facilities)
    if got:
        data, when, old = got
        stale = stale or old
        us = {"year": data["year"], "by_state": _group(data["facilities"], "state", 20), "by_sector": _group(data["facilities"], "sector"),
              "parents": by_parent(data["facilities"])[:15], "total_t": sum(f["co2e_t"] for f in data["facilities"])}
    return {"countries": countries, "us": us, "prices": na_prices(errors), "errors": errors, "year_now": date.today().year,
            **feeds.prov("Our World in Data · EPA GHGRP · ICAP", OWID_PAGE, ingested, stale)}


ROUTES_GET = [
    (r"^/api/emis/regions$", h_regions),
    (r"^/api/emis/na$", h_na),
    (r"^/api/emit$", h_emit),
    (r"^/api/emit/([A-Za-z0-9.\-]+(?: US)?)$", h_emit_ticker),
]
