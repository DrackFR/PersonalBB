"""Comex Stat (MDIC/SECEX) by partner country: one SH4 heading and flow, monthly, through the same keyless API as
sources/comexstat.py with details=["country"] (checked live 2026-11-25). FOB in US$, net weight in kg."""

from datetime import date

from ..kvcache import cached
from ..net import SourceError, post_json
from . import comexstat

SOURCE = comexstat.SOURCE
URL = comexstat.URL
PAGE = comexstat.PAGE
TTL = 12 * 3600


def parse(resp) -> dict[str, dict[str, list[float]]]:
    """{country as published: {"YYYY-MM": [FOB US$, kg]}}."""
    rows = ((resp or {}).get("data") or {}).get("list") if isinstance(resp, dict) else None
    if rows is None:
        raise SourceError(SOURCE, "formato da resposta mudou: sem data.list / response format changed: no data.list")
    out: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        month, name = r.get("monthNumber", r.get("month")), str(r.get("country") or "").strip()
        if r.get("year") is None or month is None or not name:
            raise SourceError(SOURCE, "formato da resposta mudou: linha sem ano, mês ou país / response format changed: row without year, month or country")
        acc = out.setdefault(name, {}).setdefault(f"{int(r['year']):04d}-{int(month):02d}", [0.0, 0.0])
        acc[0] += comexstat._number(r.get("metricFOB", 0))
        acc[1] += comexstat._number(r.get("metricKG", 0))
    return out


def by_country(heading: str, flow: str, first_year: int) -> tuple[dict, str, bool]:
    if not (heading.isdigit() and len(heading) == 4):
        raise ValueError("SH4: 4 dígitos / HS4: 4 digits")
    if flow not in comexstat.FLOWS:
        raise ValueError("flow: export | import")
    today = date.today()
    first_year = max(comexstat.FIRST_YEAR, first_year)
    body = {"flow": flow, "monthDetail": True, "period": {"from": f"{first_year:04d}-01", "to": f"{today.year:04d}-{today.month:02d}"},
            "filters": [{"filter": "heading", "values": [heading]}], "details": ["country"], "metrics": ["metricFOB", "metricKG"]}
    return cached(f"dset:comexdest:v1:{flow}:{heading}:{first_year}", TTL, lambda: parse(post_json(URL, body, SOURCE, idempotent=True)))
