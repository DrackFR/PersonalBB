"""Comex Stat (MDIC/SECEX) monthly Brazilian exports and imports by product, through the official API (no key).

POST https://api-comexstat.mdic.gov.br/general with
  {"flow": "export"|"import", "monthDetail": true, "period": {"from": "YYYY-MM", "to": "YYYY-MM"},
   "filters": [{"filter": "heading", "values": ["2601"]}], "details": [], "metrics": ["metricFOB", "metricKG"]}
answers {"data": {"list": [{"year": "2025", "monthNumber": "1", "metricFOB": "…", "metricKG": "…"}, …]}} — one row per
month (and per detail, none asked here). "heading" filters by SH4 (4-digit HS heading), "ncm" by 8-digit NCM; an empty
filter list is the country's total. FOB in US$, net weight in kg; numbers may come as strings. Shape taken from the API
documentation (api-comexstat.mdic.gov.br/docs) and public clients; the host is blocked in this build's CI, so the
parser accepts both key spellings seen in clients (monthNumber / month) and refuses anything else loudly.

The API rate-limits hard (HTTP 429): one query per product and flow, cached 12 h in the kv cache.
"""

import math
import random
from datetime import date

from .. import config, fixtures
from ..kvcache import cached
from ..net import SourceError, post_json

SOURCE = "Comex Stat"
URL = "https://api-comexstat.mdic.gov.br/general"
PAGE = "https://comexstat.mdic.gov.br/"
TTL = 12 * 3600
FLOWS = ("export", "import")
FIRST_YEAR = 1997
# id -> (label pt, label en, filter, codes). SH4 headings unless noted; TOTAL = every product.
PRODUCTS = {
    "TOTAL": ("Total", "Total", None, ()),
    "MINERIO": ("Minério de ferro (2601)", "Iron ore (2601)", "heading", ("2601",)),
    "PETROLEO": ("Petróleo bruto (2709)", "Crude oil (2709)", "heading", ("2709",)),
    "SOJA": ("Soja em grão (1201)", "Soybeans (1201)", "heading", ("1201",)),
    "FARELO": ("Farelo de soja (2304)", "Soybean meal (2304)", "heading", ("2304",)),
    "MILHO": ("Milho (1005)", "Corn (1005)", "heading", ("1005",)),
    "BOVINA": ("Carne bovina (0201+0202)", "Beef (0201+0202)", "heading", ("0201", "0202")),
    "FRANGO": ("Carne de frango (0207)", "Poultry (0207)", "heading", ("0207",)),
    "CAFE": ("Café (0901)", "Coffee (0901)", "heading", ("0901",)),
    "ACUCAR": ("Açúcar (1701)", "Sugar (1701)", "heading", ("1701",)),
    "CELULOSE": ("Celulose (4703)", "Wood pulp (4703)", "heading", ("4703",)),
}


def _number(x) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise SourceError(SOURCE, f"valor não numérico na resposta: {str(x)[:20]!r} / non-numeric value in the response: {str(x)[:20]!r}") from None
    if not math.isfinite(v):
        raise SourceError(SOURCE, "valor não finito na resposta / non-finite value in the response")
    return v


def body(product: str, flow: str, start: str, end: str) -> dict:
    _, _, kind, codes = PRODUCTS[product]
    return {"flow": flow, "monthDetail": True, "period": {"from": start, "to": end},
            "filters": [{"filter": kind, "values": list(codes)}] if kind else [],
            "details": [], "metrics": ["metricFOB", "metricKG"]}


def parse(resp) -> dict[str, list[float]]:
    """{"YYYY-MM": [FOB US$, kg]} summed over the rows of each month."""
    rows = ((resp or {}).get("data") or {}).get("list") if isinstance(resp, dict) else None
    if rows is None:
        raise SourceError(SOURCE, "formato da resposta mudou: sem data.list / response format changed: no data.list")
    out: dict[str, list[float]] = {}
    for r in rows:
        month = r.get("monthNumber", r.get("month"))
        if r.get("year") is None or month is None:
            raise SourceError(SOURCE, "formato da resposta mudou: linha sem ano/mês / response format changed: row without year/month")
        key = f"{int(r['year']):04d}-{int(month):02d}"
        acc = out.setdefault(key, [0.0, 0.0])
        acc[0] += _number(r.get("metricFOB", 0))
        acc[1] += _number(r.get("metricKG", 0))
    return dict(sorted(out.items()))


def synthetic(product: str, flow: str, first_year: int) -> dict[str, list[float]]:
    rng = random.Random(f"{product}:{flow}")
    scale = 3.0e10 if product == "TOTAL" else rng.uniform(5e8, 4e9)
    price = rng.uniform(150, 3000)  # US$ per tonne
    today = date.today()
    out, level = {}, 1.0
    for y in range(first_year, today.year + 1):
        for m in range(1, 13):
            if (y, m) >= (today.year, today.month):  # the current month is not published yet
                break
            level *= math.exp(rng.gauss(0.004, 0.06))
            price *= math.exp(rng.gauss(0.0, 0.03))
            season = 1 + 0.15 * math.sin(2 * math.pi * (m - 3) / 12)
            fob = scale * level * season * (0.5 if flow == "import" and product != "TOTAL" else 1)
            out[f"{y:04d}-{m:02d}"] = [round(fob, 0), round(fob / price * 1000, 0)]
    return out


def monthly(product: str, flow: str, years: int) -> dict:
    """Monthly FOB and kg for the last `years` calendar years plus provenance."""
    if product not in PRODUCTS:
        raise ValueError(f"produto: {' '.join(PRODUCTS)} / product: {' '.join(PRODUCTS)}")
    if flow not in FLOWS:
        raise ValueError("flow: export | import")
    today = date.today()
    first = max(FIRST_YEAR, today.year - years)
    if config.MODE == "fixtures":
        return {"months": synthetic(product, flow, first), "fixture": True,
                "meta": {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False}}
    start, end = f"{first:04d}-01", f"{today.year:04d}-{today.month:02d}"
    data, ingested, stale = cached(f"comex:{flow}:{product}:{start}", TTL,
                                   lambda: parse(post_json(URL, body(product, flow, start, end), SOURCE, idempotent=True)))
    return {"months": data, "fixture": False, "meta": {"source": SOURCE, "url": PAGE, "fetched_at": ingested, "stale": stale}}
