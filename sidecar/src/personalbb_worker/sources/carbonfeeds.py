"""Carbon market files behind CARX (keyless; formats checked on the live files on 2026-12-12).

  ICAP Allowance Price Explorer (/api/systems): every emissions trading system with its primary (auction) and secondary
      allowance prices as {date: [US$, EUR, local currency, …]}, plus auction revenue. Updated about every quarter, so
      the latest date can be months old; it is shown with every price.
  Berkeley Voluntary Registry Offsets Database (xlsx, ~17 MB, CC BY): every project of Verra, Gold Standard, ACR and
      CAR with credits issued, retired and remaining, and issuance and retirement by year. Sheet PROJECTS is streamed.
  CoinGecko: tokenised voluntary credits (Toucan BCT and NCT) as an on-chain price proxy. Thinly traded; not a market
      benchmark, and labelled as such.
Fixtures mode returns a small deterministic set."""

import io
import re
import zipfile
from datetime import date, timedelta
from xml.etree import ElementTree

from .. import config
from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes, get_json, now_iso

ICAP = "ICAP"
ICAP_URL = "https://allowancepriceexplorer.icapcarbonaction.com/api/systems"
ICAP_PAGE = "https://icapcarbonaction.com/en/ets-prices"
VROD = "Berkeley Carbon Trading Project"
VROD_PAGE = ("https://gspp.berkeley.edu/research-and-impact/centers/cepp/projects/berkeley-carbon-trading-project/"
             "offsets-database")
VROD_HOST = "https://gspp.berkeley.edu"
_LINK = re.compile(r'href="([^"]*Voluntary-Registry-Offsets-Database--v(\d{4})-(\d{2})[^"]*\.xlsx)"')
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DAY = 86400
TOKENS = {"toucan-protocol-base-carbon-tonne": ("BCT", "Toucan Base Carbon Tonne"),
          "toucan-protocol-nature-carbon-tonne": ("NCT", "Toucan Nature Carbon Tonne")}


def fixture_mode() -> bool:
    return config.MODE == "fixtures"


# ------------------------------------------------------------------ ICAP

def _series(values: dict) -> list[list]:
    out = []
    for day, row in sorted((values or {}).items()):
        if not isinstance(row, list) or len(row) < 3:
            continue
        usd, eur, local = row[0], row[1], row[2]
        if not isinstance(local, (int, float)) or local <= 0:
            continue
        out.append([day, round(local, 4), round(usd, 2) if isinstance(usd, (int, float)) and usd > 0 else None,
                    round(eur, 2) if isinstance(eur, (int, float)) and eur > 0 else None])
    return out


def _thin(points: list, keep: int = 260) -> list:
    """Every observation of the last year or so, one per month before that."""
    if len(points) <= keep:
        return points
    old: dict = {}
    for p in points[:-keep]:
        old[p[0][:7]] = p
    return [*old.values(), *points[-keep:]]


def _revenue(values: dict) -> list:
    out = []
    for quarter, row in sorted((values or {}).items()):
        if isinstance(row, list) and row and isinstance(row[0], (int, float)):
            out.append([quarter, round(row[0])])
    return out[-24:]


def parse_icap(systems: list) -> list[dict]:
    """One row per trading system: the market whose latest date is newest (secondary wins a tie), with its history.
    The "(download)" duplicates of a system are dropped."""
    out = []
    for s in systems or []:
        name = str(s.get("name") or "").strip()
        if not name or "download" in name.lower():
            continue
        values = s.get("values") or {}
        primary, secondary = _series(values.get("primary")), _series(values.get("secondary"))
        kind, points = ("secondary", secondary) if secondary and (not primary or secondary[-1][0] >= primary[-1][0]) else ("primary", primary)
        if not points:
            continue
        currency = s.get("currency") or []
        out.append({"id": s.get("id"), "name": name, "currency": currency[0] if currency else None, "market": kind,
                    "points": _thin(points), "auctions": _thin(primary, 60) if kind == "secondary" else [],
                    "revenue_usd": _revenue(values.get("revenue"))})
    if not out:
        raise SourceError(ICAP, "nenhum sistema com preço / no system with a price")
    return out


def icap() -> tuple[list, str, bool]:
    if fixture_mode():
        today = date.today()
        out = []
        for i, (name, cur, level) in enumerate((("European Union Emissions Trading System (from 2019)", "EUR", 80.0),
                                                 ("California Cap-and-Trade Program", "USD", 30.0),
                                                 ("China National Emissions Trading System", "CNY", 90.0))):
            points = [[(today - timedelta(days=n)).isoformat(), round(level * (1 + 0.05 * ((n // 30) % 3 - 1)), 2), round(level * 1.1, 2), level]
                      for n in range(420, 0, -7)]
            out.append({"id": 100 + i, "name": name, "currency": cur, "market": "secondary", "points": points, "auctions": [],
                        "revenue_usd": [["2026 Q3", 1000000000]]})
        return out, now_iso(), False
    return cached("nrg:icap", DAY, lambda: parse_icap(get_json(ICAP_URL, ICAP, timeout=60)))


# ------------------------------------------------------------------ Berkeley VROD

def latest_link(page: str) -> str:
    found = sorted((y, m, href) for href, y, m in _LINK.findall(page))
    if not found:
        raise SourceError(VROD, "a página não tem o link da base / the page has no database link")
    href = found[-1][2]
    return href if href.startswith("http") else VROD_HOST + href


def _col_index(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch) - 64
    return n


def _shared_strings(z: zipfile.ZipFile) -> list[str]:
    out = []
    with z.open("xl/sharedStrings.xml") as fh:
        for _, el in ElementTree.iterparse(fh):
            if el.tag == NS + "si":
                out.append("".join(t.text or "" for t in el.iter(NS + "t")))
                el.clear()
    return out


def sheet_rows(z: zipfile.ZipFile, path: str, strings: list[str]):
    """{column index: value} of each row of a worksheet, streamed (numbers as float)."""
    with z.open(path) as fh:
        for _, el in ElementTree.iterparse(fh):
            if el.tag != NS + "row":
                continue
            row = {}
            for c in el.findall(NS + "c"):
                v = c.find(NS + "v")
                if v is None or v.text is None:
                    inline = c.find(NS + "is")
                    if inline is not None:
                        row[_col_index(c.get("r") or "")] = "".join(t.text or "" for t in inline.iter(NS + "t"))
                    continue
                if c.get("t") == "s":
                    row[_col_index(c.get("r") or "")] = strings[int(v.text)]
                elif c.get("t") == "str":
                    row[_col_index(c.get("r") or "")] = v.text
                else:
                    try:
                        row[_col_index(c.get("r") or "")] = float(v.text)
                    except ValueError:
                        row[_col_index(c.get("r") or "")] = v.text
            el.clear()
            yield row


def sheet_path(z: zipfile.ZipFile, name: str) -> str:
    """The worksheet file of a sheet name (workbook.xml order matched through its relationship ids)."""
    wb = z.read("xl/workbook.xml").decode("utf-8", "replace")
    rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "replace")
    targets = {}
    for tag in re.findall(r"<Relationship\b[^>]*>", rels):
        i, t = re.search(r'\bId="([^"]+)"', tag), re.search(r'\bTarget="([^"]+)"', tag)
        if i and t:
            targets[i.group(1)] = t.group(1).lstrip("/")
    for tag in re.findall(r"<sheet\b[^>]*>", wb):
        n, r = re.search(r'\bname="([^"]+)"', tag), re.search(r'\br:id="([^"]+)"', tag)
        if n and r and n.group(1).strip().lower() == name.lower() and r.group(1) in targets:
            target = targets[r.group(1)]
            return target if target.startswith("xl/") else "xl/" + target
    raise SourceError(VROD, f"sem a planilha {name} / no sheet {name}")


GROUPS = {"issued by vintage": "issued_vintage", "retired or cancelled in": "retired_year", "remaining by vintage": "remaining_vintage",
          "issued by issuance year": "issued_year"}


def reduce_vrod(rows) -> dict:
    """Aggregates of the PROJECTS sheet: by registry, scope, country and year, the largest projects and Brazil's."""
    labels: dict[int, str] = {}  # first column of each year group -> group
    header: dict[str, int] = {}
    years: dict[int, tuple[str, str]] = {}  # column -> (group, year)
    registry: dict = {}
    scope: dict = {}
    country: dict = {}
    by_year: dict = {"issued_year": {}, "retired_year": {}}
    projects: list = []
    n = 0
    for row in rows:
        if not header:
            for col, value in row.items():
                if isinstance(value, str):
                    for words, group in GROUPS.items():
                        if words in value.lower():
                            labels[col] = group
            if str(row.get(1) or "").strip().lower() == "project id":
                header = {" ".join(str(v).split()).lower(): c for c, v in row.items() if isinstance(v, str)}
                starts = sorted(labels)
                for col, value in row.items():
                    year = str(int(value)) if isinstance(value, float) else str(value).strip()
                    if not (len(year) == 4 and year.isdigit()):
                        continue
                    before = [s for s in starts if s <= col]
                    if before:
                        years[col] = (labels[before[-1]], year)
            continue
        ident = str(row.get(1) or "").strip()
        if not ident:
            continue

        def get(name: str):
            col = header.get(name)
            return row.get(col) if col else None

        def num(name: str) -> float:
            v = get(name)
            return v if isinstance(v, float) else 0.0

        n += 1
        issued, retired, remaining = num("total credits issued"), num("total credits retired"), num("total credits remaining")
        reg, sco, cty = (str(get(k) or "?").strip() or "?" for k in ("voluntary registry", "scope", "country"))
        for table, key in ((registry, reg), (scope, sco), (country, cty)):
            cell = table.setdefault(key, [0, 0.0, 0.0, 0.0])
            cell[0] += 1
            cell[1] += issued
            cell[2] += retired
            cell[3] += remaining
        for col, (group, year) in years.items():
            if group in by_year:
                v = row.get(col)
                if isinstance(v, float) and v:
                    by_year[group][year] = by_year[group].get(year, 0.0) + v
        if issued > 0:
            projects.append({"id": ident, "name": str(get("project name") or "").strip()[:140], "registry": reg, "scope": sco,
                             "type": str(get("type") or "").strip(), "country": cty, "status": str(get("voluntary status") or "").strip(),
                             "issued": issued, "retired": retired, "remaining": remaining})
    if not header or not n:
        raise SourceError(VROD, "planilha PROJECTS sem cabeçalho / PROJECTS sheet without header")

    def table(t: dict, limit: int | None = None) -> list:
        rows_ = [{"name": k, "projects": v[0], "issued": v[1], "retired": v[2], "remaining": v[3]} for k, v in t.items()]
        return sorted(rows_, key=lambda r: -r["issued"])[:limit]

    top = sorted(projects, key=lambda p: -p["issued"])
    return {"projects": n, "registry": table(registry), "scope": table(scope, 15), "country": table(country, 25),
            "issued_by_year": {y: round(v) for y, v in sorted(by_year["issued_year"].items())},
            "retired_by_year": {y: round(v) for y, v in sorted(by_year["retired_year"].items())},
            "top": top[:40], "brazil": [p for p in top if p["country"] == "Brazil"][:150],
            "brazil_total": sum(1 for p in projects if p["country"] == "Brazil")}


def parse_vrod(data: bytes) -> dict:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return reduce_vrod(sheet_rows(z, sheet_path(z, "PROJECTS"), _shared_strings(z)))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, IndexError, ValueError) as e:
        raise SourceError(VROD, f"planilha ilegível ({type(e).__name__}) / unreadable workbook ({type(e).__name__})") from None


def _fixture_vrod() -> dict:
    def t(name, issued, retired):
        return {"name": name, "projects": 3, "issued": issued, "retired": retired, "remaining": issued - retired}
    p = {"id": "VCS1", "name": "Projeto exemplo", "registry": "VCS", "scope": "Forestry & Land Use", "type": "REDD+", "country": "Brazil",
         "status": "Registered", "issued": 5e6, "retired": 2e6, "remaining": 3e6}
    return {"version": "2026-10", "url": None, "projects": 12, "registry": [t("VCS", 9e6, 4e6), t("GOLD", 3e6, 1e6)],
            "scope": [t("Forestry & Land Use", 8e6, 3e6)], "country": [t("Brazil", 5e6, 2e6)],
            "issued_by_year": {"2024": 3000000, "2025": 4000000}, "retired_by_year": {"2024": 2000000, "2025": 2500000},
            "top": [p], "brazil": [p], "brazil_total": 1}


def vrod() -> tuple[dict, str, bool]:
    if fixture_mode():
        return _fixture_vrod(), now_iso(), False

    def fetch():
        page = get_bytes(VROD_PAGE, VROD, timeout=40, headers={"User-Agent": "Mozilla/5.0"}).decode("utf-8", "replace")
        url = latest_link(page)
        match = re.search(r"--v(\d{4}-\d{2})", url)
        path, _ = cached_file(url, VROD, "vrod.xlsx" if not match else f"vrod_{match.group(1)}.xlsx", 30 * DAY,
                              headers={"User-Agent": "Mozilla/5.0"})
        return {"version": match.group(1) if match else None, "url": url, **parse_vrod(path.read_bytes())}
    return cached("nrg:vrod", 7 * DAY, fetch)


# ------------------------------------------------------------------ tokenised credits

def parse_tokens(rows) -> list[dict]:
    out = []
    for r in rows or []:
        meta = TOKENS.get(r.get("id"))
        if not meta or not isinstance(r.get("current_price"), (int, float)):
            continue
        out.append({"symbol": meta[0], "name": meta[1], "price": r["current_price"], "date": str(r.get("last_updated") or "")[:10] or None,
                    "volume_usd": r.get("total_volume"), "d_pct": r.get("price_change_percentage_24h")})
    return out


def tokens() -> tuple[list, str, bool]:
    if fixture_mode():
        return [{"symbol": "BCT", "name": "Toucan Base Carbon Tonne", "price": 0.3, "date": date.today().isoformat(), "volume_usd": 1000, "d_pct": 0.5}], now_iso(), False
    url = "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&ids=" + ",".join(TOKENS)
    return cached("nrg:carbontokens", 6 * 3600, lambda: parse_tokens(get_json(url, "CoinGecko", timeout=30)))
