"""Philadelphia Fed surveys, keyless (checked live on 2026-12-03 with the worker's own User-Agent): the Survey of
Professional Forecasters (SPF) and the Livingston Survey. Excel files, read with the in-house xlsx reader (nyfed.xlsx_sheets).

SPF (quarterly: February, May, August, November), historical-data folder:
  medianlevel.xlsx   one sheet per variable (RGDP, RCONSUM, CPI, CORECPI, UNEMP, INDPROD, HOUSING, TBILL, TBOND, …).
                     Columns YEAR, QUARTER = the survey round; <VAR>1..6 = quarters (1 = the quarter before the survey, a
                     known value; 2 = the survey quarter; 3-6 = the next four); <VAR>A..D = calendar years (A = the survey
                     year). Real GDP and its parts are levels in chained dollars (SAAR), IP an index, housing starts in
                     millions of units (SAAR), rates in percent. CPI and CORECPI hold annualised q/q inflation in the
                     quarter columns and Q4/Q4 inflation in the year columns.
  mediangrowth.xlsx  annualised q/q growth of the level variables, quarters 2..6 (drgdp2..6, dindprod2..6, …).
  prob.xlsx          mean probabilities; RECESS1..5 = probability of negative real GDP growth in the survey quarter (1) and
                     in each of the next four quarters (2..5). RECESS2 is the SPF "anxious index".
Livingston (June and December), medians.xlsx: one sheet per variable (RGDPX, CPI, IP, TPHS, UNPR, …). Date = Excel serial
  of the survey; _BP base period, _ZM / _6M / _12M levels 0, 6 and 12 months ahead, _BY the actual annual average of the
  year before the survey year, _ZY the survey year, _1Y and _2Y the next two years (_2Y in December surveys only).
"""

from datetime import date, timedelta

from ..kvcache import cached
from ..net import SourceError, get_bytes
from . import nyfed

SOURCE = "Philadelphia Fed"
SPF_BASE = "https://www.philadelphiafed.org/-/media/frbp/assets/surveys-and-data/survey-of-professional-forecasters/historical-data"
LIV_BASE = "https://www.philadelphiafed.org/-/media/frbp/assets/surveys-and-data/livingston-survey/historical-data"
SPF_PAGE = "https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/survey-of-professional-forecasters"
LIV_PAGE = "https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/livingston-survey"
TTL = 86400
FIRST_YEAR = 2005  # rounds kept (history of the forecasts)
SPF_LEVEL_VARS = ("RGDP", "RCONSUM", "CPI", "CORECPI", "PCE", "COREPCE", "UNEMP", "INDPROD", "HOUSING", "TBILL", "TBOND")
SPF_GROWTH_VARS = ("RGDP", "RCONSUM", "INDPROD", "HOUSING")
LIV_VARS = ("RGDPX", "CPI", "IP", "TPHS", "UNPR")


def _num(v) -> float | None:
    return v if isinstance(v, float) and v == v and abs(v) != float("inf") else None


def _grid(cells: dict) -> tuple[dict[int, str], dict[int, dict[int, object]]]:
    """(header {col: name}, {row: {col: value}}) of a sheet whose first used row is the header."""
    rows: dict[int, dict[int, object]] = {}
    for (r, c), v in cells.items():
        rows.setdefault(r, {})[c] = v
    if not rows:
        return {}, {}
    top = min(rows)
    hdr = {c: str(v).strip().upper() for c, v in rows.pop(top).items() if isinstance(v, str)}
    return hdr, rows


def parse_spf(sheets: dict, wanted: tuple[str, ...], first_year: int = FIRST_YEAR) -> dict[str, dict[str, dict[str, float]]]:
    """{VAR: {"2026Q4": {"1".."6", "A".."D": value}}} of the wanted sheets (level file: <VAR>1, <VAR>A; growth file:
    d<var>2). A sheet missing or without YEAR/QUARTER columns is skipped; nothing at all raises SourceError."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    for var in wanted:
        cells = next((c for n, c in sheets.items() if n.strip().upper() == var), None)
        if not cells:
            continue
        hdr, rows = _grid(cells)
        cy = next((c for c, h in hdr.items() if h == "YEAR"), None)
        cq = next((c for c, h in hdr.items() if h == "QUARTER"), None)
        if cy is None or cq is None:
            continue
        cols = {}
        for c, h in hdr.items():
            for pre in (var, f"D{var}"):
                tail = h[len(pre):] if h.startswith(pre) else None
                if tail and tail in ("1", "2", "3", "4", "5", "6", "A", "B", "C", "D"):
                    cols[c] = tail
        for row in rows.values():
            y, q = _num(row.get(cy)), _num(row.get(cq))
            if y is None or q is None or y < first_year or not 1 <= q <= 4:
                continue
            vals = {k: v for c, k in cols.items() if (v := _num(row.get(c))) is not None}
            if vals:
                out.setdefault(var, {})[f"{int(y)}Q{int(q)}"] = vals
    if not out:
        raise SourceError(SOURCE, "planilha da SPF sem as variáveis esperadas / SPF workbook without the expected variables")
    return out


def parse_prob(sheets: dict, first_year: int = FIRST_YEAR) -> dict[str, dict[str, float]]:
    """{"2026Q4": {"1".."5": mean probability in %}} of the RECESS sheet."""
    cells = next((c for n, c in sheets.items() if n.strip().upper() == "RECESS"), None)
    if not cells:
        raise SourceError(SOURCE, "prob.xlsx sem a aba RECESS / prob.xlsx without the RECESS sheet")
    hdr, rows = _grid(cells)
    cy = next((c for c, h in hdr.items() if h == "YEAR"), None)
    cq = next((c for c, h in hdr.items() if h == "QUARTER"), None)
    cols = {c: h[6:] for c, h in hdr.items() if h.startswith("RECESS") and h[6:] in ("1", "2", "3", "4", "5")}
    out: dict[str, dict[str, float]] = {}
    for row in rows.values():
        y, q = _num(row.get(cy)), _num(row.get(cq))
        if y is None or q is None or y < first_year:
            continue
        vals = {k: v for c, k in cols.items() if (v := _num(row.get(c))) is not None}
        if vals:
            out[f"{int(y)}Q{int(q)}"] = vals
    if not out:
        raise SourceError(SOURCE, "aba RECESS vazia / RECESS sheet is empty")
    return out


def excel_day(v) -> str | None:
    v = _num(v)
    return (date(1899, 12, 30) + timedelta(days=int(v))).isoformat() if v and v > 1 else None


def parse_livingston(sheets: dict, wanted: tuple[str, ...] = LIV_VARS, first_year: int = FIRST_YEAR) -> dict[str, dict[str, dict[str, float]]]:
    """{VAR: {"2026-06-01": {"BP", "ZM", "6M", "12M", "BY", "ZY", "1Y", "2Y": value}}}."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    for var in wanted:
        cells = next((c for n, c in sheets.items() if n.strip().upper() == var), None)
        if not cells:
            continue
        hdr, rows = _grid(cells)
        cd = next((c for c, h in hdr.items() if h == "DATE"), None)
        cols = {c: h[len(var) + 1:] for c, h in hdr.items() if h.startswith(var + "_")}
        if cd is None:
            continue
        for row in rows.values():
            day = excel_day(row.get(cd))
            if not day or int(day[:4]) < first_year:
                continue
            vals = {k: v for c, k in cols.items() if (v := _num(row.get(c))) is not None}
            if vals:
                out.setdefault(var, {})[day] = vals
    if not out:
        raise SourceError(SOURCE, "planilha da Livingston sem as variáveis esperadas / Livingston workbook without the expected variables")
    return out


def _sheets(url: str) -> dict:
    data = get_bytes(url, SOURCE, timeout=90)
    if data[:2] != b"PK":
        raise SourceError(SOURCE, "resposta não é uma planilha xlsx / answer is not an xlsx workbook")
    try:
        return nyfed.xlsx_sheets(data)[0]
    except Exception as e:  # a damaged or changed workbook must not become a 500
        raise SourceError(SOURCE, f"planilha ilegível / unreadable workbook ({type(e).__name__})") from e


def spf_levels() -> tuple[dict, str, bool]:
    return cached("ecfc:spf:level:v1", TTL, lambda: parse_spf(_sheets(f"{SPF_BASE}/medianlevel.xlsx"), SPF_LEVEL_VARS))


def spf_growth() -> tuple[dict, str, bool]:
    return cached("ecfc:spf:growth:v1", TTL, lambda: parse_spf(_sheets(f"{SPF_BASE}/mediangrowth.xlsx"), SPF_GROWTH_VARS))


def spf_prob() -> tuple[dict, str, bool]:
    return cached("ecfc:spf:prob:v1", TTL, lambda: parse_prob(_sheets(f"{SPF_BASE}/prob.xlsx")))


def livingston() -> tuple[dict, str, bool]:
    return cached("ecfc:liv:v1", TTL, lambda: parse_livingston(_sheets(f"{LIV_BASE}/medians.xlsx")))


def latest_round(data: dict) -> str | None:
    rounds = {r for per in data.values() for r in per}
    return max(rounds, key=lambda r: (int(r[:4]), int(r[5]))) if rounds else None


def round_date(rnd: str) -> str:
    """Release month of an SPF round (mid-February, May, August, November)."""
    return f"{rnd[:4]}-{int(rnd[5]) * 3 - 1:02d}-15"


def test() -> str:
    data, _, _ = spf_levels()
    rnd = latest_round(data)
    rg = (data.get("RGDP") or {}).get(rnd or "", {})
    return f"SPF {rnd}: real GDP {rnd[:4] if rnd else '?'} level {rg.get('A')}"
