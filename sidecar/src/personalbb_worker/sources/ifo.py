"""ifo Business Climate Germany (ifo.de, free spreadsheet, no key): climate, current situation and expectations.

ifo publishes one workbook per release month (gsk-e-YYYYMM.xlsx) with the whole monthly history since 2005, index
2015 = 100, seasonally adjusted. The newest file is looked for from the current month backwards (a month not yet
published answers 403 or 404). Attribution: ifo Institute.
"""
import re
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes
from .wbpink import sheet

SOURCE = "ifo Institute"
PAGE = "https://www.ifo.de/en/survey/ifo-business-climate-index-germany"
FILE = "https://www.ifo.de/sites/default/files/secure/timeseries/gsk-e-{ym}.xlsx"
SHEET = "ifo Business Climate"
TTL = 12 * 3600
LOOK_BACK = 4
_MONTH = re.compile(r"^\s*(\d{2})/(\d{4})\s*$")


def parse_cells(cells: dict) -> list[dict]:
    """[{month, climate, situation, expectations}] from the sheet's cells (columns A–D), oldest first."""
    out = []
    for (row, col), value in sorted(cells.items()):
        m = _MONTH.match(value) if col == 0 and isinstance(value, str) else None
        if not m:
            continue
        num = [cells.get((row, c)) for c in (1, 2, 3)]
        climate, situation, expectations = [round(v, 1) if isinstance(v, float) else None for v in num]
        if climate is not None:
            out.append({"month": f"{m.group(2)}-{m.group(1)}", "climate": climate, "situation": situation,
                        "expectations": expectations})
    return sorted(out, key=lambda r: r["month"])


def parse(data: bytes) -> list[dict]:
    rows = parse_cells(sheet(data, SHEET, source=SOURCE))
    if not rows:
        raise SourceError(SOURCE, "formato da planilha mudou / spreadsheet format changed")
    return rows


def _candidates(today: date) -> list[str]:
    y, m, out = today.year, today.month, []
    for _ in range(LOOK_BACK):
        out.append(f"{y}{m:02d}")
        m -= 1
        if not m:
            y, m = y - 1, 12
    return out


def business_climate(today: date | None = None) -> tuple[dict, str, bool]:
    """({"rows", "file"}, ingested_at, stale)."""
    def fetch():
        last = None
        for ym in _candidates(today or date.today()):
            url = FILE.format(ym=ym)
            try:
                raw = get_bytes(url, SOURCE, timeout=60)
            except SourceError as e:
                if e.status not in (403, 404):
                    raise
                last = e
                continue
            return {"rows": parse(raw), "file": url}
        raise last or SourceError(SOURCE, "planilha não encontrada / spreadsheet not found")

    return cached("cli:ifo", TTL, fetch)
