"""EIA outlook workbooks (no key, public domain): the Short-Term Energy Outlook and the Annual Energy Outlook tables.

STEO: https://www.eia.gov/outlooks/steo/xls/STEO_m.xlsx (about 1.1 MB, monthly): one sheet per table; column A holds the
series code (COPRPUS...), column B the label, columns C... the 72 months given by the years in row 3 and the month names
in row 4. The sheet "Dates" gives the last historical month, so every later month is EIA's forecast.
AEO: https://www.eia.gov/outlooks/aeo/excel/aeotab{n}.xlsx: annual projections of one case; the header rows give the
report, the case and the release date, then a row of years. The AEO 2026 files hold the "Counterfactual Baseline" case:
its name is returned and must be shown. These are the EIA's own projections, never ours.

The reader below is a minimal stdlib one (zip + regex over the sheet XML): values and shared strings only, no formulas,
no dates, no styles. Both layouts were checked on the live files of 2026-11-25.
"""

import html
import io
import re
import zipfile
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "EIA outlooks"
STEO_URL = "https://www.eia.gov/outlooks/steo/xls/STEO_m.xlsx"
STEO_PAGE = "https://www.eia.gov/outlooks/steo/"
AEO_URL = "https://www.eia.gov/outlooks/aeo/excel/aeotab{n}.xlsx"
AEO_PAGE = "https://www.eia.gov/outlooks/aeo/tables_ref.php"
TTL_STEO = 24 * 3600
TTL_AEO = 14 * 86400
MAX_XML = 40_000_000

# STEO series shown: code -> (sheet, group, pt, en, unit pt, unit en, digits)
STEO = {
    "WTIPUUS": ("1tab", "prices", "Petróleo WTI", "WTI crude oil", "US$/barril", "US$/barrel", 2),
    "BREPUUS": ("2tab", "prices", "Petróleo Brent", "Brent crude oil", "US$/barril", "US$/barrel", 2),
    "NGHHUUS": ("1tab", "prices", "Gás natural Henry Hub", "Henry Hub natural gas", "US$/MMBtu", "US$/MMBtu", 2),
    "ESRCUUS": ("2tab", "prices", "Eletricidade residencial (EUA)", "Residential electricity (US)", "cents/kWh", "cents/kWh", 2),
    "COPRPUS": ("1tab", "supply", "Produção de petróleo (EUA)", "Crude oil production (US)", "mi b/d", "mb/d", 2),
    "NGPRPUS": ("1tab", "supply", "Produção de gás seco (EUA)", "Dry natural gas production (US)", "bcf/d", "bcf/d", 1),
    "PATCPUSX": ("1tab", "supply", "Consumo de líquidos (EUA)", "Liquid fuels consumption (US)", "mi b/d", "mb/d", 2),
    "NGTCPUS": ("1tab", "supply", "Consumo de gás (EUA)", "Natural gas consumption (US)", "bcf/d", "bcf/d", 1),
    "TOEPGEN_US": ("7d(1)tab", "power", "Geração total (EUA)", "Total generation (US)", "TWh/mês", "TWh/month", 1),
    "NGEPGEN_US": ("7d(1)tab", "power", "Geração a gás (EUA)", "Natural gas generation (US)", "TWh/mês", "TWh/month", 1),
    "CLEPGEN_US": ("7d(1)tab", "power", "Geração a carvão (EUA)", "Coal generation (US)", "TWh/mês", "TWh/month", 1),
    "NUEPGEN_US": ("7d(1)tab", "power", "Geração nuclear (EUA)", "Nuclear generation (US)", "TWh/mês", "TWh/month", 1),
    "WNEPGEN_US": ("7d(1)tab", "power", "Geração eólica (EUA)", "Wind generation (US)", "TWh/mês", "TWh/month", 1),
    "SOEPGEN_US": ("7d(1)tab", "power", "Geração solar (EUA)", "Solar generation (US)", "TWh/mês", "TWh/month", 1),
    "SPEPCGWX_US": ("7etab", "capacity", "Capacidade solar fotovoltaica (EUA)", "Solar PV capacity (US)", "GW", "GW", 1),
    "WNEPCGW_US": ("7etab", "capacity", "Capacidade eólica (EUA)", "Wind capacity (US)", "GW", "GW", 1),
    "BAEPCGW_US": ("7etab", "capacity", "Baterias (EUA)", "Battery storage (US)", "GW", "GW", 1),
    "NGEPCGW_US": ("7etab", "capacity", "Capacidade a gás (EUA)", "Natural gas capacity (US)", "GW", "GW", 1),
    "CLEPCGW_US": ("7etab", "capacity", "Capacidade a carvão (EUA)", "Coal capacity (US)", "GW", "GW", 1),
}
# AEO rows shown: (table number, code in column A) -> (pt, en, unit)
AEO = {
    (8, "ESD000:ga_TotalElectric"): ("Geração total de eletricidade", "Total electricity generation", "TWh"),
    (8, "ESD000:xx_CoalInSocks"): ("Geração a carvão", "Coal generation", "TWh"),
    (8, "ESD000:xx_NaturalGas"): ("Geração a gás natural", "Natural gas generation", "TWh"),
    (8, "ESD000:xx_NuclearPower"): ("Geração nuclear", "Nuclear generation", "TWh"),
    (8, "ESD000:xx_RenewableSour"): ("Geração renovável", "Renewable generation", "TWh"),
    (8, "ESD000:ia_Residential"): ("Vendas residenciais", "Residential sales", "TWh"),
    (8, "ESD000:ia_Commercial"): ("Vendas comerciais (inclui data centers)", "Commercial sales (data centres included)", "TWh"),
    (8, "ESD000:ia_Industrial"): ("Vendas industriais", "Industrial sales", "TWh"),
    (8, "ESD000:ia_Transportatio"): ("Vendas para transporte", "Transportation sales", "TWh"),
    (16, "REN000:x1_AllSunnyOut"): ("Capacidade solar (todos os setores)", "Solar capacity (all sectors)", "GW"),
    (16, "REN000:x1_WetandDryWind"): ("Capacidade eólica (todos os setores)", "Wind capacity (all sectors)", "GW"),
    (16, "REN000:x1_TotalTotal"): ("Capacidade renovável total", "Total renewable capacity", "GW"),
}
MONTHS = {m: i + 1 for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"))}

_T = re.compile(r"<t\b[^>]*>(.*?)</t>", re.S)
_ROW = re.compile(r'<row\b[^>]*?\br="(\d+)"[^>]*?(?:/>|>(.*?)</row>)', re.S)
_CELL = re.compile(r"<c\b([^>]*?)(?:/>|>(.*?)</c>)", re.S)
_REF = re.compile(r'\br="([A-Z]+)\d+"')
_TYPE = re.compile(r'\bt="(\w+)"')
_V = re.compile(r"<v>(.*?)</v>", re.S)


def col_index(ref: str) -> int:
    n = 0
    for c in ref:
        n = n * 26 + ord(c) - 64
    return n - 1


def workbook(data: bytes, want: set[str] | None = None) -> dict[str, dict[int, dict[int, object]]]:
    """{sheet: {row: {column: value}}} (columns from 0), only the sheets of `want` when given."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = set(z.namelist())

        def read(n: str) -> str:
            if z.getinfo(n).file_size > MAX_XML:
                raise SourceError(SOURCE, "planilha grande demais / workbook too large")
            return z.read(n).decode("utf-8", "replace")

        sst = []
        if "xl/sharedStrings.xml" in names:
            for si in re.findall(r"<si\b[^>]*>(.*?)</si>", read("xl/sharedStrings.xml"), re.S):
                sst.append(html.unescape("".join(_T.findall(si))))
        rels = {}
        for tag in re.findall(r"<Relationship\b[^>]*>", read("xl/_rels/workbook.xml.rels")):
            i, t = re.search(r'\bId="([^"]+)"', tag), re.search(r'\bTarget="([^"]+)"', tag)
            if i and t:
                rels[i[1]] = t[1]
        out: dict = {}
        for tag in re.findall(r"<sheet\b[^>]*>", read("xl/workbook.xml")):
            nm, rid = re.search(r'\bname="([^"]+)"', tag), re.search(r'\br:id="([^"]+)"', tag)
            name = html.unescape(nm[1]) if nm else ""
            if not nm or not rid or (want is not None and name not in want):
                continue
            part = rels.get(rid[1], "").lstrip("/")
            part = part if part.startswith("xl/") else "xl/" + part
            if part not in names:
                continue
            rows: dict = {}
            for rm in _ROW.finditer(read(part)):
                cells = {}
                for c in _CELL.finditer(rm[2] or ""):
                    ref, typ, v = _REF.search(c[1]), _TYPE.search(c[1]), _V.search(c[2] or "")
                    if not ref:
                        continue
                    kind = typ[1] if typ else "n"
                    if kind == "inlineStr":
                        val: object = html.unescape("".join(_T.findall(c[2] or "")))
                    elif not v:
                        continue
                    elif kind == "s":
                        val = sst[int(v[1])]
                    elif kind in ("str", "e"):
                        val = html.unescape(v[1])
                    else:
                        val = float(v[1])
                    cells[col_index(ref[1])] = val
                rows[int(rm[1])] = cells
            out[name] = rows
        return out
    except (zipfile.BadZipFile, KeyError, IndexError, ValueError) as e:
        raise SourceError(SOURCE, "planilha ilegível / unreadable workbook") from e


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) else None


def parse_steo(data: bytes) -> dict:
    """{issue, forecast_from "YYYY-MM", series: {code: {"YYYY-MM": value}}} of the codes in STEO."""
    wb = workbook(data, {"Dates", *(v[0] for v in STEO.values())})
    issue = last = None
    for r in wb.get("Dates", {}).values():
        label = str(r.get(0) or "")
        if label.startswith("Forecast Month"):
            issue = str(r.get(3) or "") or None
        if label.startswith("Last Historical Month") and _num(r.get(3)):
            last = int(r[3])
    series: dict[str, dict[str, float]] = {}
    for code, spec in STEO.items():
        rows = wb.get(spec[0])
        if not rows:
            continue
        years, months = rows.get(3, {}), rows.get(4, {})
        cols, y = {}, None
        for c in range(2, max(months, default=1) + 1):
            if _num(years.get(c)):
                y = int(years[c])
            m = MONTHS.get(str(months.get(c) or "").strip()[:3])
            if y and m:
                cols[c] = f"{y}-{m:02d}"
        row = next((r for r in rows.values() if str(r.get(0) or "").strip() == code), None)
        if row and cols:
            series[code] = {k: row[c] for c, k in cols.items() if _num(row.get(c)) is not None}
    if not series:
        raise SourceError(SOURCE, "formato da planilha STEO mudou / STEO workbook format changed")
    nxt = None
    if last:
        y, m = divmod(last, 100)
        nxt = date(y + m // 12, m % 12 + 1, 1).isoformat()[:7]
    return {"issue": issue, "forecast_from": nxt, "series": series}


def parse_aeo(data: bytes, n: int) -> dict:
    """{report, case, released, series: {code: {year: value}}} of the codes of table n in AEO."""
    wb = workbook(data)
    rows = next(iter(wb.values()), {})
    info = {}
    for r in rows.values():
        key = str(r.get(2) or "").strip()
        if key in ("Report", "Scenario", "Release Date"):
            texts = [str(v).strip() for c, v in sorted(r.items()) if c > 2 and isinstance(v, str) and v.strip()]
            info[key] = texts[-1] if texts else None

    def year_cols(r: dict) -> dict[int, int]:
        return {c: int(v) for c, v in r.items() if c >= 2 and _num(v) is not None and 1990 <= v <= 2100 and v == int(v)}

    years = next((y for r in rows.values() if len(y := year_cols(r)) >= 10), {})
    series = {}
    for tab, code in AEO:
        if tab != n:
            continue
        row = next((r for r in rows.values() if str(r.get(0) or "").strip() == code), None)
        if row:
            series[code] = {str(y): row[c] for c, y in years.items() if _num(row.get(c)) is not None}
    if not series or not years:
        raise SourceError(SOURCE, f"formato da tabela {n} do AEO mudou / AEO table {n} format changed")
    return {"report": info.get("Report"), "case": info.get("Scenario"), "released": info.get("Release Date"), "series": series}


def steo() -> tuple[dict, str, bool]:
    return cached("bnef:eia:steo", TTL_STEO, lambda: parse_steo(get_bytes(STEO_URL, SOURCE, timeout=40)))


def aeo(n: int) -> tuple[dict, str, bool]:
    return cached(f"bnef:eia:aeo:{n}", TTL_AEO, lambda: parse_aeo(get_bytes(AEO_URL.format(n=n), SOURCE, timeout=40), n))
