"""NY Fed Global Supply Chain Pressure Index, monthly, keyless (checked live 2026-11-25). The ".xlsx" served is an OLE .xls."""

import struct
from datetime import datetime

from ..kvcache import cached
from ..net import SourceError, cached_file
from . import nyfed

SOURCE = "NY Fed"
URL = "https://www.newyorkfed.org/medialibrary/research/interactives/gscpi/downloads/gscpi_data.xlsx"
PAGE = "https://www.newyorkfed.org/research/policy/gscpi"
TTL = 86400


def parse(data: bytes) -> dict[str, float]:
    try:
        sheets, _ = nyfed.biff_sheets(nyfed.cfb_stream(data, ("Workbook", "Book"))) if data[:8] == nyfed.CFB_MAGIC else nyfed.xlsx_sheets(data)
    except (nyfed.FormatError, struct.error, KeyError, IndexError, ValueError) as e:
        raise SourceError(SOURCE, f"planilha GSCPI ilegível ({type(e).__name__}) / unreadable GSCPI spreadsheet ({type(e).__name__})") from None
    cells = next((c for n, c in sheets.items() if "monthly" in n.lower()), {})
    out = {}
    for (r, c), v in cells.items():
        if c != 0 or not isinstance(v, str) or not isinstance(cells.get((r, 1)), float):
            continue
        try:
            out[datetime.strptime(v.strip(), "%d-%b-%Y").strftime("%Y-%m")] = round(cells[(r, 1)], 4)
        except ValueError:
            continue
    if not out:
        raise SourceError(SOURCE, "GSCPI sem observações / GSCPI without observations")
    return out


def monthly() -> tuple[dict, str, bool]:
    return cached("dset:gscpi:v1", TTL, lambda: parse(cached_file(URL, SOURCE, "gscpi.xls", TTL)[0].read_bytes()))
