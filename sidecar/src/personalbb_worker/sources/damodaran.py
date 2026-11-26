"""Damodaran Online (NYU Stern), country risk file ctryprem.xlsx (keyless, checked live 2026-11-26): sovereign 10-year CDS
spreads by country, for the CDS strip under GMM.

Sheet "10-year CDS Spreads": a header row ("Country", "Moody's rating", "CDS Spread (12/31/25)", "CDS Spread adj for
Switzerland"), then one row per country with the spread as a fraction (0.0235 = 235 bp) or "NA". The date in the header
is the snapshot's date: the file is updated once or twice a year (January, sometimes July), so this is a level at that
date, never a live quote or a move. Only the plain spread is read (the "adjusted" column nets out Switzerland's CDS for
Damodaran's own risk premium). Kept a week (net.cached_file; a stale copy is used when the refresh fails).
"""

import re
from datetime import date

from ..net import SourceError, cached_file
from .wbpink import sheet

SOURCE = "Damodaran Online"
LABEL = "Damodaran (NYU Stern), ctryprem.xlsx"
URL = "https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctryprem.xlsx"
PAGE = "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/ctryprem.html"
TTL = 7 * 86400
SHEET = "10-year CDS Spreads"


def _as_of(head: str) -> str | None:
    """'CDS Spread (12/31/25)' -> '2025-12-31'."""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", head or "")
    if not m:
        return None
    mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return date(y + 2000 if y < 100 else y, mo, d).isoformat()
    except ValueError:
        return None


def parse(cells: dict[tuple[int, int], object]) -> dict:
    """{"as_of": "2025-12-31", "rows": [{"country", "rating", "cds_bp"}], "na": [countries without a spread]}."""
    head_row = next((r for (r, c), v in sorted(cells.items()) if c == 0 and isinstance(v, str) and v.strip().lower() == "country"), None)
    if head_row is None:
        raise SourceError(SOURCE, "planilha de CDS sem cabeçalho (o formato mudou?) / CDS sheet without a header (did the format change?)")
    heads = {c: str(v) for (r, c), v in cells.items() if r == head_row}
    col = next((c for c, h in sorted(heads.items()) if h.lower().startswith("cds spread") and "adj" not in h.lower()), None)
    rcol = next((c for c, h in heads.items() if "rating" in h.lower()), None)
    if col is None:
        raise SourceError(SOURCE, "coluna de CDS não encontrada / CDS column not found")
    rows, na = [], []
    last = max(r for r, _ in cells)
    for r in range(head_row + 1, last + 1):
        name = cells.get((r, 0))
        if not isinstance(name, str) or not name.strip():
            continue
        v = cells.get((r, col))
        if isinstance(v, float) and 0 < v < 1:
            rating = cells.get((r, rcol)) if rcol is not None else None
            rows.append({"country": name.strip(), "rating": rating.strip() if isinstance(rating, str) else None, "cds_bp": round(v * 1e4, 1)})
        else:
            na.append(name.strip())
    if len(rows) < 20:
        raise SourceError(SOURCE, f"só {len(rows)} países com CDS / only {len(rows)} countries with a CDS spread")
    rows.sort(key=lambda x: -x["cds_bp"])
    return {"as_of": _as_of(heads.get(col, "")), "rows": rows, "na": na}


def cds() -> dict:
    path, meta = cached_file(URL, SOURCE, "ctryprem.xlsx", TTL, headers={"User-Agent": "Mozilla/5.0"})
    out = parse(sheet(path.read_bytes(), SHEET, source=SOURCE))
    return {**out, "source": LABEL, "url": PAGE, "stale": bool(meta.get("stale"))}
