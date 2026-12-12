"""Damodaran Online (NYU Stern): equity risk premiums by country and the implied US premium over time (keyless).

Two files of the site, both updated once or twice a year, so these are estimates as of the file and not quotes:

* ctryprem.xlsx, sheet "ERPs by country": Moody's rating, rating-based default spread, total equity risk premium and
  country risk premium of each country, plus the mature-market premium the file starts from. The same download feeds
  the CDS strip of sources/damodaran.py. The sheet's "Date of update" cell is not kept up to date and is not used.
* histimpl.html: the implied premium of the S&P 500 (free cash flow to equity method) for each year end since 1960,
  with the earnings and dividend yields, the index level and the 10-year Treasury rate of that date.
"""
import html
import re

from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes
from .damodaran import PAGE, SOURCE, TTL, URL
from .wbpink import sheet

SHEET = "ERPs by country"
HISTORY_URL = "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/histimpl.html"
UA = {"User-Agent": "Mozilla/5.0"}
_COLUMNS = {"rating": "moody's rating", "default_spread": "rating-based default spread",
            "erp": "total equity risk premium", "crp": "country risk premium", "cds": "sovereign cds, net of swiss cds"}


def _frac(v) -> float | None:
    """A fraction of the sheet as percent, None for "NA" or blank."""
    return round(v * 100, 2) if isinstance(v, float) else None


def parse_country(cells: dict[tuple[int, int], object]) -> dict:
    """{"mature_erp", "us_erp", "rows": [{country, region, rating, default_spread, erp, crp, cds}]} in percent."""
    head_row = next((r for (r, c), v in sorted(cells.items()) if c == 0 and isinstance(v, str) and v.strip().lower() == "country"), None)
    if head_row is None:
        raise SourceError(SOURCE, "aba de ERP sem cabeçalho (o formato mudou?) / ERP sheet without a header (did the format change?)")
    heads = {str(v).strip().lower(): c for (r, c), v in sorted(cells.items(), reverse=True) if r == head_row}
    cols = {key: heads.get(label) for key, label in _COLUMNS.items()}
    if cols["erp"] is None or cols["crp"] is None:
        raise SourceError(SOURCE, "colunas de ERP não encontradas / ERP columns not found")
    rows = []
    r = head_row + 1
    while isinstance(name := cells.get((r, 0)), str) and name.strip():
        rating = cells.get((r, cols["rating"])) if cols["rating"] is not None else None
        region = cells.get((r, 1))
        row = {"country": name.strip(), "region": region.strip() if isinstance(region, str) else None,
               "rating": rating.strip() if isinstance(rating, str) else None}
        for key in ("default_spread", "erp", "crp", "cds"):
            row[key] = _frac(cells.get((r, cols[key]))) if cols[key] is not None else None
        if row["erp"] is not None:
            rows.append(row)
        r += 1
    if len(rows) < 20:
        raise SourceError(SOURCE, f"só {len(rows)} países com prêmio / only {len(rows)} countries with a premium")
    premiums = {}
    for (row_n, c), v in cells.items():
        if c == 0 and row_n < head_row and isinstance(v, str):
            value = next((_frac(cells[(row_n, k)]) for k in range(1, 8) if isinstance(cells.get((row_n, k)), float)), None)
            if "mature equity market" in v:
                premiums["mature_erp"] = value
            elif "risk premium for the US" in v:
                premiums["us_erp"] = value
    return {"mature_erp": premiums.get("mature_erp"), "us_erp": premiums.get("us_erp"), "rows": rows}


def _pct(text: str) -> float | None:
    try:
        return float(text.rstrip("%").replace(",", ""))
    except ValueError:
        return None


def parse_history(page: str) -> list[dict]:
    """[{year, earnings_yield, dividend_yield, sp500, tbond, erp}] oldest first (the page repeats its last rows)."""
    years: dict[int, dict] = {}
    names: list[str] = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", c))).strip()
                 for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)]
        if cells and cells[0] == "Year":
            names = cells
        elif names and cells and re.fullmatch(r"(19|20)\d\d", cells[0]):
            row = dict(zip(names, cells))
            erp = next((v for k, v in row.items() if k.startswith("Implied ERP")), "")
            years[int(cells[0])] = {"year": int(cells[0]), "earnings_yield": _pct(row.get("Earnings Yield", "")),
                                    "dividend_yield": _pct(row.get("Dividend Yield", "")),
                                    "sp500": _pct(row.get("S&P 500", "")), "tbond": _pct(row.get("T.Bond Rate", "")),
                                    "erp": _pct(erp)}
    if len(years) < 30:
        raise SourceError(SOURCE, "tabela de ERP implícito não reconhecida / implied ERP table not recognised")
    return [years[y] for y in sorted(years)]


def country_erp() -> tuple[dict, str, bool]:
    def fetch():
        path, _ = cached_file(URL, SOURCE, "ctryprem.xlsx", TTL, headers=UA)
        return parse_country(sheet(path.read_bytes(), SHEET, source=SOURCE))

    return cached("eqrp:country", TTL, fetch)


def implied_history() -> tuple[list, str, bool]:
    def fetch():
        return parse_history(get_bytes(HISTORY_URL, SOURCE, timeout=60, headers=UA).decode("mac_roman"))

    return cached("eqrp:history", TTL, fetch)
