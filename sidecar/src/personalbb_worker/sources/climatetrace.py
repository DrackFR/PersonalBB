"""Climate TRACE API (keyless, beta, CC BY 4.0 — cite "Climate TRACE"): emitting assets with their owners and
estimated emissions, owner search, and country totals. Base v6 (checked 2026-11-26; v7 answers too). The API is beta
and may change or be unavailable: the worker keeps volume low (MIN_GAP between calls, at most MAX_ASSETS asset
records per owner, a month of cache in co2.py).

Owners are identified by the Global Energy Monitor entity id (CompanyId "E100000000084"), the same id GLEIF stores as
`gem` on an LEI record — so an LEI links to its Climate TRACE owner exactly, without name matching."""

import urllib.parse

from .. import net

SOURCE = "Climate TRACE"
BASE = "https://api.climatetrace.org/v6"
MIN_GAP = 0.5
MAX_ASSETS = 25
GAS = "co2e_100yr"
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)


def fix_text(s):
    """Some owner names arrive UTF-8 decoded as latin-1 ("PetrÃ³leo"): undo it when that is what happened."""
    if isinstance(s, str) and ("Ã" in s or "Â" in s):
        try:
            return s.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return s
    return s


def _get(path: str, params: dict | None = None):
    return net.get_json(f"{BASE}{path}" + ("?" + urllib.parse.urlencode(params) if params else ""), SOURCE, timeout=60)


def search_owners(name: str) -> list[dict]:
    out = _get("/search", {"name": name}) or []
    return [{"id": x.get("item_id"), "name": fix_text(x.get("name"))} for x in out if isinstance(x, dict) and x.get("type") == "owner"]


def owner(owner_id: str) -> dict:
    d = _get(f"/owners/{urllib.parse.quote(owner_id)}") or {}
    return {"id": d.get("id") or owner_id, "name": fix_text(d.get("name"))}


def owner_asset_ids(owner_id: str) -> list[int]:
    d = _get(f"/search/results/owner/{urllib.parse.quote(owner_id)}") or []
    return [int(x) for x in d if isinstance(x, (int, str)) and str(x).isdigit()]


def asset(asset_id: int) -> dict:
    d = _get(f"/assets/{int(asset_id)}") or {}
    em = [e for e in d.get("EmissionsDetails") or [] if e.get("Gas") == GAS and e.get("EmissionsQuantity") is not None]
    if em:
        year = max(e.get("Year") or 0 for e in em) or None
        qty = sum(e["EmissionsQuantity"] for e in em if (e.get("Year") or 0) == (year or 0))
    else:
        year = None
        qty = next((e.get("EmissionsQuantity") for e in d.get("EmissionsSummary") or [] if e.get("Gas") == GAS), None)
    cen = (d.get("Centroid") or {}).get("Geometry") or [None, None]
    return {"id": d.get("Id") or asset_id, "name": fix_text(d.get("Name")), "country": d.get("Country"), "sector": d.get("Sector"),
            "type": d.get("AssetType") or None, "co2e_t": qty, "year": year,
            "owners": [{"id": o.get("CompanyId"), "name": fix_text(o.get("CompanyName"))} for o in d.get("Owners") or [] if isinstance(o, dict)],
            "lon": cen[0] if len(cen) > 1 else None, "lat": cen[1] if len(cen) > 1 else None}


def country(iso3: str, since: int, to: int) -> dict:
    d = _get("/country/emissions", {"countries": iso3.upper(), "since": since, "to": to}) or []
    row = d[0] if isinstance(d, list) and d else {}
    em = row.get("emissions") or {}
    world = row.get("worldEmissions") or {}
    return {"country": row.get("country") or iso3.upper(), "rank": row.get("rank"), "previous_rank": row.get("previousRank"),
            "co2e_t": em.get(GAS), "co2_t": em.get("co2"), "ch4_t": em.get("ch4"), "n2o_t": em.get("n2o"),
            "world_co2e_t": world.get(GAS), "change_co2e_t": (row.get("emissionsChange") or {}).get(GAS)}


def country_sectors(iso3: str, year: int) -> list[dict]:
    d = _get("/assets/emissions", {"countries": iso3.upper(), "years": year}) or {}
    rows = d.get(iso3.upper()) if isinstance(d, dict) else None
    return [{"sector": r.get("Sector"), "co2e_t": r.get("Emissions"), "assets": r.get("AssetCount")}
            for r in rows or [] if isinstance(r, dict) and r.get("Gas") == GAS]
