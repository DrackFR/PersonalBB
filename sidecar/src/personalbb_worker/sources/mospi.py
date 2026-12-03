"""MOSPI (India, Ministry of Statistics and Programme Implementation) CPI API — keyless, JSON.

Two series (checked live 2026-12-03):
  2012 base (groups and subgroups, All India = state 99, Combined = sector 3), Jan-2013 … Dec-2025 (series ended):
      GET {API}/getCPIIndex?base_year=2012&series=Current&year=YYYY&state_code=99&sector_code=3&limit=200&page=N
      336 records a year (28 a month), ≤ 200 per page. Fields: year, month (name), group, subgroup ("<group>-Overall"
      for the group itself), index (1 decimal), inflation (2 decimals), status (F final / P provisional).
  2024 base (COICOP 2018 divisions; All India = state 1), from Jan-2025:
      GET {API}/getCPIData?base_year=2024&series=Current&year=YYYY&month_code=M&state_code=1&sector_code=3&limit=20&page=1
      668 records a month; the first page lists "CPI (General)" then the divisions (codes 01..11 and 13), then groups.
Weights are not in the API (hardcoded in wma_datasets.py from the official releases). Reuse: Government Open Data
License – India.
"""

from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "MOSPI"
API = "https://api.mospi.gov.in/api/cpi"
TTL = 12 * 3600                 # the current year / recent months
PAST_TTL = 30 * 86400           # closed years and months older than a quarter (revisions are rare)
LAST_2012 = 2025                # the 2012-base series ends in Dec-2025
MONTHS = {m: i + 1 for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August",
                                           "September", "October", "November", "December"))}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_2012(payload) -> list[list]:
    """getCPIIndex answer → [[YYYY-MM-01, group, subgroup, index, inflation, status]]."""
    if not isinstance(payload, dict):
        raise SourceError(SOURCE, "resposta inesperada / unexpected answer")
    rows = payload.get("data")
    if rows is None:
        msg = payload.get("msg") or payload.get("message") or ""
        if "no data" in str(msg).lower():
            return []
        raise SourceError(SOURCE, f"resposta sem dados: {str(msg)[:120]} / answer without data")
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        m = MONTHS.get(str(r.get("month") or "").strip().title())
        try:
            y = int(r.get("year"))
        except (TypeError, ValueError):
            continue
        if not m:
            continue
        out.append([f"{y:04d}-{m:02d}-01", str(r.get("group") or "").strip(), str(r.get("subgroup") or "").strip(),
                    _num(r.get("index")), _num(r.get("inflation")), r.get("status")])
    return out


def cpi2012_year(year: int) -> tuple[list[list], str, bool]:
    """All 2012-base All-India Combined rows of a year (two pages), cached."""
    def fetch():
        out, page, pages = [], 1, 1
        while page <= pages and page <= 5:
            d = get_json(f"{API}/getCPIIndex?base_year=2012&series=Current&year={year}&state_code=99&sector_code=3"
                         f"&limit=200&page={page}&format=json", SOURCE, timeout=60)
            out += parse_2012(d)
            try:
                pages = int(((d or {}).get("meta_data") or {}).get("totalPages") or 1)
            except (TypeError, ValueError):
                pages = 1
            page += 1
        return out
    return cached(f"wma:src:mospi:2012:{year}", PAST_TTL if year < LAST_2012 else TTL, fetch)


def parse_2024(payload) -> list[list]:
    """getCPIData answer → division rows [[YYYY-MM-01, code ('' = general), name, index, inflation]]."""
    if not isinstance(payload, dict):
        raise SourceError(SOURCE, "resposta inesperada / unexpected answer")
    rows = payload.get("data")
    if rows is None:
        msg = payload.get("msg") or payload.get("message") or ""
        if "no data" in str(msg).lower():
            return []
        raise SourceError(SOURCE, f"resposta sem dados: {str(msg)[:120]} / answer without data")
    out = []
    for r in rows:
        if not isinstance(r, dict) or r.get("group") not in (None, ""):
            continue  # divisions and the general index only
        m = MONTHS.get(str(r.get("month") or "").strip().title())
        try:
            y = int(r.get("year"))
        except (TypeError, ValueError):
            continue
        if not m:
            continue
        code = str(r.get("code") or "").strip()
        out.append([f"{y:04d}-{m:02d}-01", code, str(r.get("division") or "").strip(), _num(r.get("index")),
                    _num(r.get("inflation"))])
    return out


def cpi2024_month(year: int, month: int, want: int = 13) -> tuple[list[list], str, bool]:
    """General index + divisions of one month (2024 base). [] when the month is not released yet."""
    def fetch():
        base = f"{API}/getCPIData?base_year=2024&series=Current&year={year}&month_code={month}&state_code=1&sector_code=3"
        rows = parse_2024(get_json(f"{base}&limit=20&page=1&format=json", SOURCE, timeout=60))
        if rows and len({r[1] for r in rows}) < want:  # divisions not all on the first page: read the whole month
            rows, page = [], 1
            while page <= 4:
                got = parse_2024(get_json(f"{base}&limit=200&page={page}&format=json", SOURCE, timeout=60))
                if not got and page > 1:
                    break
                rows += got
                page += 1
        return rows
    today = date.today()
    age = (today.year - year) * 12 + today.month - month
    return cached(f"wma:src:mospi:2024:{year}-{month:02d}", PAST_TTL if age > 3 else TTL, fetch)


def test() -> str:
    rows, _, _ = cpi2024_month(2025, 10)
    gen = [r for r in rows if r[1] == ""]
    if not gen:
        raise SourceError(SOURCE, "sem índice geral / no general index")
    return f"IPC Índia (base 2024) out/2025: {gen[0][3]}"
