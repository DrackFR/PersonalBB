"""US Census Bureau, U.S. trade in goods by country: the public workbook behind the "Trade in Goods by Country" pages
(keyless; checked live 2026-12-03 — the Census data API now answers 302 to missing_key.html without a key).

  https://www.census.gov/foreign-trade/balance/country.xlsx

One sheet "country", one row per year and country: year, CTY_CODE, CTYNAME, IJAN..IDEC, IYR, EJAN..EDEC, EYR — imports
(general imports, customs basis) and exports (total, F.A.S.), not seasonally adjusted except the group rows that say so,
in millions of US dollars, 1985 onwards. CTY_CODE below 1000 are groups (0003 European Union, 0004 World seasonally
adjusted, 0015 World not seasonally adjusted, 0021/0022 USMCA, regions…), 1000 and up are countries (Census schedule C).
Months not yet published are written as 0: they are dropped here (never read as a zero month), using the last month
with a positive world total as the latest. About 1.9 MB; refreshed daily. Public domain (US government work).
"""

from ..kvcache import cached
from ..net import SourceError, get_bytes
from . import nyfed

SOURCE = "US Census"
URL = "https://www.census.gov/foreign-trade/balance/country.xlsx"
PAGE = "https://www.census.gov/foreign-trade/balance/index.html"
TTL = 86400
WORLD_NSA, WORLD_SA, EU = "0015", "0004", "0003"
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _year(v) -> int | None:
    """The year cell: a number or a text like "2026" (the workbook stores text)."""
    try:
        y = int(float(v))
    except (TypeError, ValueError):
        return None
    return y if 1900 < y < 2200 else None


def _code(v) -> str:
    if isinstance(v, float):
        return f"{int(v):04d}"
    s = str(v or "").strip()
    return s.zfill(4) if s.isdigit() else s


def parse(data: bytes, years: int = 2) -> dict:
    """{"latest": "YYYY-MM", "countries": {code: {"name", "I": {"YYYY-MM": USD mn}, "E": {...}}}} for the last `years`
    calendar years present (two cover the latest month, its year-ago month and both year-to-date sums). Raises
    SourceError when the sheet does not have the expected header."""
    try:
        sheets, _ = nyfed.xlsx_sheets(data)
    except Exception as e:  # noqa: BLE001 — a broken workbook is a source failure, not a crash
        raise SourceError(SOURCE, f"planilha ilegível ({type(e).__name__}) / unreadable workbook ({type(e).__name__})") from None
    cells = sheets.get("country") or (next(iter(sheets.values())) if sheets else {})
    head = {str(v).strip().upper(): c for (r, c), v in cells.items() if r == 0}
    need = ["YEAR", "CTY_CODE", "CTYNAME"] + [f"I{m}" for m in MONTHS] + [f"E{m}" for m in MONTHS]
    if any(n not in head for n in need):
        raise SourceError(SOURCE, "cabeçalho de country.xlsx mudou / country.xlsx header changed")
    nrows = max((r for r, _ in cells), default=0)
    yrs = sorted({y for (r, c), v in cells.items() if r > 0 and c == head["YEAR"] and (y := _year(v))})
    keep = set(yrs[-years:])
    out: dict = {}
    for r in range(1, nrows + 1):
        y = _year(cells.get((r, head["YEAR"])))
        if y is None or y not in keep:
            continue
        code = _code(cells.get((r, head["CTY_CODE"])))
        if not code:
            continue
        rec = out.setdefault(code, {"name": str(cells.get((r, head["CTYNAME"])) or code).strip(), "I": {}, "E": {}})
        for i, m in enumerate(MONTHS):
            for fl in ("I", "E"):
                v = cells.get((r, head[f"{fl}{m}"]))
                if isinstance(v, float):
                    rec[fl][f"{y:04d}-{i + 1:02d}"] = round(v, 6)
    world = out.get(WORLD_NSA) or {}
    pos = [p for p, v in (world.get("I") or {}).items() if v > 0]
    if not pos:
        raise SourceError(SOURCE, "country.xlsx sem total mundial / country.xlsx without a world total")
    latest = max(pos)
    for rec in out.values():  # unpublished months are zeros: drop them
        for fl in ("I", "E"):
            rec[fl] = {p: v for p, v in rec[fl].items() if p <= latest}
    return {"latest": latest, "countries": out}


def monthly() -> tuple[dict, str, bool]:
    return cached("ectr:census:v2", TTL, lambda: parse(get_bytes(URL, SOURCE, timeout=120)))


def test() -> str:
    d, _, _ = monthly()
    w = d["countries"][WORLD_NSA]
    return f"EUA {d['latest']}: importações US$ {w['I'][d['latest']] / 1000:,.1f} bi, exportações US$ {w['E'][d['latest']] / 1000:,.1f} bi"
