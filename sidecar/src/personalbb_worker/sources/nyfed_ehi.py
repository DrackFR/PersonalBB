"""NY Fed Economic Heterogeneity Indicators (EHI): consumer spending growth by household income band, keyless (checked
live 2026-12-03).

One workbook (ehi-national-data.xlsx, ~1.3 MB, real .xlsx) linked from the EHI page. The spending sheets "Retail
Spending (nominal|real)", "FoodBev Spending (nominal|real)" and "Gas Spending (nominal|real)" share one layout: a
banner, then a header row starting with "Date", then one row per month (Excel serial date of the 1st, 43831 =
2020-01-01) with the year-over-year change in percent for "Low Income (<$40k)", "Middle Income ($40k-$125k)", "High
Income ($125k+)" and other demographic splits (education, age, race, urbanicity; not read here). Source data:
Numerator's receipt panel (scanned shopping receipts and e-receipts of a consumer panel), so these are receipts, not
card transactions; real = deflated by the matching CPI. Updated monthly with a lag of about three months.
NY Fed public data: use with citation.

Only the six spending sheets are read (zipfile + xml.etree, no dependency); error cells (#N/A) and blanks are None.
"""

import io
import random
import re
import zipfile
from datetime import date, datetime, timedelta
from xml.etree import ElementTree

from .. import config, fixtures, net
from ..kvcache import cached
from ..net import SourceError

SOURCE = "NY Fed"
URL = ("https://www.newyorkfed.org/medialibrary/research/interactives/data/economic-heterogeneity-indicators/"
       "downloads/ehi-national-data.xlsx")
PAGE = "https://www.newyorkfed.org/research/economic-heterogeneity-indicators"
TTL = 24 * 3600
KEY = "spend:ehi:v1"
SECTORS = {  # sector id -> (sheet name prefix, normalised; pt; en)
    "retail": ("retail spending", "Varejo", "Retail"),
    "food": ("foodbev spending", "Alimentos e bebidas", "Food and beverages"),
    "gas": ("gas spending", "Gasolina", "Gasoline"),
}
BANDS = {  # band id -> (header prefix, normalised; pt; en)
    "low": ("low income", "Renda baixa (< US$ 40 mil)", "Low income (<$40k)"),
    "middle": ("middle income", "Renda média (US$ 40-125 mil)", "Middle income ($40-125k)"),
    "high": ("high income", "Renda alta (US$ 125 mil+)", "High income ($125k+)"),
}
BAND_DEF = "<$40k / $40-125k / $125k+ household income, Numerator receipt panel"
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_EXCEL_EPOCH = date(1899, 12, 30)


def _col(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def sheet_cells(data: bytes, wanted) -> dict:
    """Pure: {sheet name: {(row, col): str | float}} (0-based) of the sheets of an .xlsx whose name passes wanted(name).
    Blank and error cells (#N/A, #DIV/0!) are left out; shared and inline strings are resolved."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{_NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{_NS}t")))
        rels = {r.get("Id"): r.get("Target") or "" for r in ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        sheets = ElementTree.fromstring(z.read("xl/workbook.xml")).find(f"{_NS}sheets")
        out = {}
        for sh in (list(sheets) if sheets is not None else []):
            name = sh.get("name") or ""
            if not wanted(name):
                continue
            target = rels.get(sh.get(_RID), "").lstrip("/")
            path = target if target.startswith("xl/") else f"xl/{target}"
            if path not in names:
                continue
            cells = {}
            for c in ElementTree.fromstring(z.read(path)).iter(f"{_NS}c"):
                m = re.fullmatch(r"([A-Z]+)(\d+)", c.get("r") or "")
                t = c.get("t")
                if not m or t == "e":
                    continue
                if t == "inlineStr":
                    value = "".join(x.text or "" for x in c.iter(f"{_NS}t"))
                else:
                    v = c.find(f"{_NS}v")
                    if v is None or v.text is None:
                        continue
                    if t == "s":
                        i = int(v.text)
                        if not 0 <= i < len(shared):
                            continue
                        value = shared[i]
                    elif t == "str":
                        value = v.text
                    elif t == "b":
                        continue
                    else:
                        try:
                            value = float(v.text)
                        except ValueError:
                            continue
                cells[(int(m.group(2)) - 1, _col(m.group(1)))] = value
            out[name] = cells
    return out


def _sheet_key(name: str) -> str | None:
    """'Retail Spending (real)' -> 'retail.real'; anything else -> None."""
    n = re.sub(r"\s+", " ", name.strip().lower())
    for sector, (prefix, _, _) in SECTORS.items():
        if n.startswith(prefix):
            measure = "real" if "(real" in n else "nominal" if "(nominal" in n else None
            return f"{sector}.{measure}" if measure else None
    return None


def _month_end(d: date) -> str:
    return (date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1)).isoformat()


def _as_date(v) -> date | None:
    if isinstance(v, float):
        return _EXCEL_EPOCH + timedelta(days=int(v)) if 20000 <= v <= 80000 else None
    s = str(v or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y-%m", "%b-%Y", "%b %Y", "%B %Y"):
        try:
            return datetime.strptime(s[:10] if fmt == "%Y-%m-%d" else s, fmt).date()
        except ValueError:
            continue
    return None


def parse_sheet(cells: dict) -> dict:
    """Pure: one spending sheet's cells -> {band: [[month end, y/y decimal or None]]}. SourceError without the header
    row or a band column."""
    head = next(((r, c) for (r, c), v in sorted(cells.items()) if isinstance(v, str) and v.strip().lower() == "date"), None)
    if head is None:
        raise SourceError(SOURCE, "planilha EHI sem a linha 'Date' / EHI sheet without the 'Date' row")
    hr, dc = head
    cols = {}
    for (r, c), v in cells.items():
        if r != hr or not isinstance(v, str):
            continue
        h = re.sub(r"\s+", " ", v.strip().lower())
        for band, (prefix, _, _) in BANDS.items():
            if h.startswith(prefix) and ("year-over-year" in h or "yoy" in h or "y/y" in h):
                cols.setdefault(band, c)
    missing = [b for b in BANDS if b not in cols]
    if missing:
        raise SourceError(SOURCE, f"planilha EHI sem as faixas {', '.join(missing)} / EHI sheet without bands {', '.join(missing)}")
    rows: dict[str, dict] = {}
    for (r, c), v in cells.items():
        if r <= hr or c != dc:
            continue
        d = _as_date(v)
        if d is None:
            continue
        vals = {}
        for band, col in cols.items():
            x = cells.get((r, col))
            vals[band] = round(x / 100, 6) if isinstance(x, float) else None
        if any(x is not None for x in vals.values()):
            rows[_month_end(d)] = vals
    return {band: [[end, rows[end][band]] for end in sorted(rows)] for band in BANDS}


def parse(data: bytes) -> dict:
    """Pure: the EHI workbook -> {"<sector>.<nominal|real>": {band: [[month end, y/y decimal]]}}. SourceError when the
    file is unreadable or has none of the six spending sheets (a partial set is returned as is)."""
    try:
        sheets = sheet_cells(data, lambda n: _sheet_key(n) is not None)
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, ValueError) as e:
        raise SourceError(SOURCE, f"planilha EHI ilegível ({type(e).__name__}) / unreadable EHI workbook") from None
    out = {}
    for name, cells in sheets.items():
        out[_sheet_key(name)] = parse_sheet(cells)
    if not out:
        raise SourceError(SOURCE, "planilha EHI sem as abas de gasto / EHI workbook without the spending sheets")
    return out


def synthetic() -> dict:
    """Deterministic data in the parsed shape (fixtures mode): 2020-01 to four months ago."""
    today = date.today()
    last = today.year * 12 + today.month - 5
    out = {}
    for sector in SECTORS:
        for measure in ("nominal", "real"):
            bands = {}
            for k, band in enumerate(BANDS):
                rng = random.Random(f"ehi:{sector}:{measure}:{band}")
                pts = []
                for i in range(2020 * 12, last + 1):
                    y, m = divmod(i, 12)
                    base = 0.05 - 0.03 * (measure == "real") + 0.005 * k
                    pts.append([_month_end(date(y, m + 1, 1)), round(base + rng.gauss(0, 0.02), 6)])
                bands[band] = pts
            out[f"{sector}.{measure}"] = bands
    return out


def data(force: bool = False) -> tuple[dict, str | None, bool, bool]:
    """(parsed workbook, fetched_at, stale, fixture); cached 24 h in kv spend:ehi:v1."""
    if config.MODE == "fixtures":  # first: every net call raises SourceError in fixtures mode
        return synthetic(), None, False, True
    got, fetched_at, stale = cached(KEY, 0 if force else TTL, lambda: parse(net.get_bytes(URL, SOURCE, timeout=90)))
    return got, fetched_at, stale, False


def cohort(sector: str, real: bool = False, got: tuple | None = None) -> dict:
    """{"sector", "measure", "band_def", "series": [{"band", "label": [pt, en], "points": [[month end, y/y]]}],
    "through", "source", "url", "fetched_at", "stale", "fixture"}. ValueError for an unknown sector, LookupError when
    the workbook lacks the sheet."""
    if sector not in SECTORS:
        raise ValueError(f"setor desconhecido {sector} (retail|food|gas) / unknown sector {sector} (retail|food|gas)")
    parsed, fetched_at, stale, fixture = got or data()
    key = f"{sector}.{'real' if real else 'nominal'}"
    sheet = parsed.get(key)
    if not sheet:
        raise LookupError(f"EHI sem a aba {key} / EHI without sheet {key}")
    series = [{"band": b, "label": [BANDS[b][1], BANDS[b][2]], "points": sheet.get(b) or []} for b in BANDS]
    through = max((s["points"][-1][0] for s in series if s["points"]), default=None)
    return {"sector": sector, "measure": "real" if real else "nominal", "band_def": BAND_DEF, "series": series,
            "through": through, "source": fixtures.SOURCE if fixture else "NY Fed EHI (Numerator)", "url": PAGE,
            "fetched_at": fetched_at, "stale": stale, "fixture": fixture}


def check(parsed: dict, today: date | None = None) -> str:
    """Pure canary check: all six spending sheets with the three bands, data at most six months old."""
    today = today or date.today()
    keys = [f"{s}.{m}" for s in SECTORS for m in ("nominal", "real")]
    missing = [k for k in keys if not all((parsed.get(k) or {}).get(b) for b in BANDS)]
    if missing:
        raise AssertionError(f"EHI sem {', '.join(missing)}")
    last = max(parsed[k]["low"][-1][0] for k in keys)
    if (today.year * 12 + today.month) - (int(last[:4]) * 12 + int(last[5:7])) > 6:
        raise AssertionError(f"EHI parado em {last[:7]}")
    v = parsed["retail.nominal"]["low"][-1][1]
    return f"EHI até {last[:7]}; varejo renda baixa {v * 100:+.1f}% a/a" if v is not None else f"EHI até {last[:7]}"


def test() -> str:
    """One live download of the workbook."""
    return check(parse(net.get_bytes(URL, SOURCE, timeout=90)))
