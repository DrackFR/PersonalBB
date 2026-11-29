"""Build apps/desktop/src/functions/splc-world.json (SPLC's MAP view) from Natural Earth's 110m countries.

Natural Earth (https://www.naturalearthdata.com) is public domain. Source file, downloaded once into its own folder:
  https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson

    python -I scripts/build_world_geo.py <path to ne_110m_admin_0_countries.geojson>

Output: {"v", "source", "licence", "countries": [{"iso2", "name", "rings": [[x0, y0, x1, y1, …], …]}]} with each ring a
flat list of longitude / latitude in tenths of a degree (integers), consecutive duplicates dropped. Stdlib only.
"""

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "apps" / "desktop" / "src" / "functions" / "splc-world.json"
# Natural Earth leaves ISO_A2 as -99 for a few countries; ISO_A2_EH has them, ADM0_A3 is the last resort.
A3_FIX = {"FRA": "FR", "NOR": "NO", "KOS": "XK", "CYN": "CY", "SOL": "SO"}


def iso2(p: dict) -> str | None:
    for k in ("ISO_A2_EH", "ISO_A2", "WB_A2"):
        v = str(p.get(k) or "")
        if len(v) == 2 and v.isalpha():
            return v.upper()
    return A3_FIX.get(str(p.get("ADM0_A3") or ""))


def ring(coords: list) -> list[int]:
    out: list[int] = []
    for lon, lat in coords:
        x, y = round(lon * 10), round(lat * 10)
        if len(out) >= 2 and out[-2] == x and out[-1] == y:
            continue
        out += [x, y]
    return out if len(out) >= 6 else []


def main(src: str) -> int:
    d = json.loads(Path(src).read_text("utf-8"))
    countries = []
    for f in d.get("features") or []:
        p, g = f.get("properties") or {}, f.get("geometry") or {}
        code = iso2(p)
        if not code or code == "AQ":  # Antarctica only takes room on a world map of companies
            continue
        polys = [g["coordinates"]] if g.get("type") == "Polygon" else g.get("coordinates") or [] if g.get("type") == "MultiPolygon" else []
        rings = [r for poly in polys for r in (ring(x) for x in poly) if r]
        if rings:
            countries.append({"iso2": code, "name": str(p.get("NAME") or p.get("ADMIN") or code), "rings": rings})
    countries.sort(key=lambda c: c["iso2"])
    out = {"v": 1, "source": "Natural Earth 1:110m Admin 0 countries", "licence": "public domain (naturalearthdata.com)",
           "countries": countries}
    OUT.write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False) + "\n", "utf-8")
    print(f"{OUT}: {len(countries)} countries, {OUT.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
