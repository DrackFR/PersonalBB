"""EEX EU ETS primary auction report (EUA), keyless yearly xlsx (checked live 2026-11-25):
  https://public.eex-group.com/eex/eua-auction-report/emission-spot-primary-market-auction-report-<YYYY>-data.xlsx
Sheet "EU ETS1", header in the row whose second cell is "Date"; cancelled auctions have no price."""

import zipfile
from datetime import date, timedelta
from xml.etree import ElementTree

from ..kvcache import cached
from ..net import SourceError, cached_file
from . import wbpink

SOURCE = "EEX"
URL = "https://public.eex-group.com/eex/eua-auction-report/emission-spot-primary-market-auction-report-{year}-data.xlsx"
PAGE = "https://www.eex.com/en/market-data/market-data-hub/environmentals/eex-eua-primary-auction-spot-download"
TTL = 6 * 3600
TTL_PAST = 30 * 86400
SHEETS = ("EU ETS1", "Primary Market Auction")
COLS = {"price": "auction price", "volume": "auction volume", "bids": "total amount of bids", "bidders": "total number of bidders"}


def parse(data: bytes) -> list[dict]:
    cells = wbpink.sheet(data, *SHEETS, source=SOURCE)
    head = next((r for (r, c), v in sorted(cells.items()) if c == 1 and v == "Date"), None)
    if head is None:
        raise SourceError(SOURCE, "formato do relatório mudou / report format changed")
    heads = {c: str(v).lower() for (r, c), v in cells.items() if r == head}
    col = {k: next((c for c, v in heads.items() if v.startswith(w)), None) for k, w in COLS.items()}
    out = []
    for r in range(head + 1, max(x for x, _ in cells) + 1):
        d, name, st = cells.get((r, 1)), cells.get((r, 3)), cells.get((r, 5))
        if not isinstance(d, float) or not name:
            continue
        row = {"date": (date(1899, 12, 30) + timedelta(days=int(d))).isoformat(), "name": str(name), "status": str(st or "")}
        for k, c in col.items():
            v = cells.get((r, c)) if c is not None else None
            row[k] = v if isinstance(v, float) else None
        out.append(row)
    if not out:
        raise SourceError(SOURCE, "relatório sem leilões / report without auctions")
    return out


def auctions(year: int) -> tuple[list, str, bool]:
    ttl = TTL if year >= date.today().year else TTL_PAST

    def fetch():
        path, _ = cached_file(URL.format(year=year), SOURCE, f"eua-{year}.xlsx", ttl)
        try:
            return parse(path.read_bytes())
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
            raise SourceError(SOURCE, f"relatório ilegível ({type(e).__name__}) / unreadable report ({type(e).__name__})") from None
    return cached(f"dset:eua:v1:{year}", ttl, fetch)
