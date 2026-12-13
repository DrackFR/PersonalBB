"""Where things are and where storms are going, for STORM and GCAS.

  NOAA / National Weather Service, NHC tropical weather summary (ArcGIS map service, keyless): the forecast positions of
      every active Atlantic and East Pacific cyclone, one point per forecast hour.
  WRI Global Power Plant Database v1.3 (CC BY 4.0): name, fuel, capacity, owner and coordinates of the world's power
      plants; the last release is from 2021, so newer plants are missing and retired ones may remain. Kept: >= MIN_MW."""

import csv
import io
from datetime import date

from ..kvcache import cached
from ..net import SourceError, cached_file, get_json, now_iso
from . import energyfeeds as feeds

NHC_GIS = ("https://mapservices.weather.noaa.gov/tropical/rest/services/tropical/NHC_tropical_weather_summary/MapServer/5/query"
           "?where=1%3D1&outFields=*&f=geojson")
NHC = "NHC"
WRI_URL = "https://raw.githubusercontent.com/wri/global-power-plant-database/master/output_database/global_power_plant_database.csv"
WRI = "WRI GPPD"
WRI_PAGE = "https://datasets.wri.org/dataset/globalpowerplantdatabase"
MIN_MW = 300.0


def parse_forecast(doc) -> list[dict]:
    """[{storm, type, advisory, points: [{tau, lat, lon, kt, valid}]}] from the forecast-points GeoJSON."""
    features = (doc or {}).get("features") if isinstance(doc, dict) else None
    if features is None:
        raise SourceError(NHC, "resposta ilegível / unreadable answer")
    storms: dict[str, dict] = {}
    for f in features:
        p = f.get("properties") or {}
        try:
            coords = (f.get("geometry") or {}).get("coordinates")
            lon, lat = (float(coords[0]), float(coords[1])) if coords else (float(p["lon"]), float(p["lat"]))
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        name = str(p.get("stormname") or "").strip()
        if not name:
            continue
        s = storms.setdefault(name, {"storm": name, "type": p.get("stormtype"), "advisory": p.get("advdate"), "points": []})
        s["points"].append({"tau": int(p["tau"]) if p.get("tau") is not None else None, "lat": lat, "lon": lon,
                            "kt": p.get("maxwind"), "valid": p.get("datelbl") or p.get("validtime")})
    for s in storms.values():
        s["points"].sort(key=lambda x: x["tau"] or 0)
    return sorted(storms.values(), key=lambda s: s["storm"])


def nhc_forecast() -> tuple[list, str | None, bool]:
    if feeds.fixture_mode():
        return [{"storm": "Exemplo", "type": "HU", "advisory": date.today().isoformat(),
                 "points": [{"tau": t, "lat": 26.5 + t / 24, "lon": -91.0 - t / 36, "kt": 90, "valid": f"+{t}h"} for t in (0, 24, 48, 72)]}], now_iso(), False
    return cached("nrg:nhc:forecast", 30 * 60, lambda: parse_forecast(get_json(NHC_GIS, NHC, timeout=45)))


def parse_plants(data: bytes, min_mw: float = MIN_MW) -> list[dict]:
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig", "replace")))
    need = {"country", "name", "capacity_mw", "latitude", "longitude", "primary_fuel"}
    if not need <= set(reader.fieldnames or []):
        raise SourceError(WRI, "formato do CSV mudou / CSV format changed")
    out = []
    for r in reader:
        try:
            mw, lat, lon = float(r["capacity_mw"]), float(r["latitude"]), float(r["longitude"])
        except (TypeError, ValueError):
            continue
        if mw >= min_mw:
            out.append({"name": r["name"], "country": r["country"], "fuel": r["primary_fuel"], "mw": mw, "lat": round(lat, 3),
                        "lon": round(lon, 3), "owner": r.get("owner") or None})
    return out


def _fixture_plants() -> list[dict]:
    return [{"name": "Gulf Plant", "country": "USA", "fuel": "Gas", "mw": 1200.0, "lat": 29.8, "lon": -93.4, "owner": "Exemplo Power"},
            {"name": "Itaipu", "country": "BRA", "fuel": "Hydro", "mw": 14000.0, "lat": -25.41, "lon": -54.59, "owner": "Itaipu Binacional"},
            {"name": "Usina Norte", "country": "BRA", "fuel": "Gas", "mw": 500.0, "lat": -3.1, "lon": -60.0, "owner": None}]


def power_plants() -> tuple[list, str | None, bool]:
    if feeds.fixture_mode():
        return _fixture_plants(), now_iso(), False

    def fetch():
        path, _ = cached_file(WRI_URL, WRI, "global_power_plant_database.csv", 90 * 86400)
        rows = parse_plants(path.read_bytes())
        if not rows:
            raise SourceError(WRI, "base vazia / empty database")
        return rows
    return cached(f"nrg:wri:{int(MIN_MW)}", 30 * 86400, fetch)
