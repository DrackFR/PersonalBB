"""Bank Negara Malaysia Open API (keyless): the Islamic interbank money market and the overnight policy rate.

Every call needs the header Accept: application/vnd.BNM.API.v1+json. Rates are percent a year; a tenor without trades
that day is null.
"""
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "Bank Negara Malaysia"
PAGE = "https://apikijangportal.bnm.gov.my/openapi"
API = "https://api.bnm.gov.my/public"
HEADERS = {"Accept": "application/vnd.BNM.API.v1+json"}
TENORS = ("overnight", "1_week", "1_month", "3_month", "6_month", "1_year")
TTL = 6 * 3600


def parse_rates(payload) -> list[dict]:
    """[{date, overnight, 1_week, ...}] oldest first of an islamic-interbank-rate answer (one day or a month)."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if data is None:
        raise SourceError(SOURCE, "resposta sem 'data' / answer without 'data'")
    rows = data if isinstance(data, list) else [data]
    out = [{"date": r["date"], **{t: r.get(t) for t in TENORS}} for r in rows if isinstance(r, dict) and r.get("date")]
    out.sort(key=lambda r: r["date"])
    return out


def parse_opr(payload) -> list[dict]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if data is None:
        raise SourceError(SOURCE, "resposta sem 'data' / answer without 'data'")
    rows = data if isinstance(data, list) else [data]
    return sorted([{"date": r["date"], "level": r.get("new_opr_level"), "change": r.get("change_in_opr")}
                   for r in rows if isinstance(r, dict) and r.get("date")], key=lambda r: r["date"])


def months_back(today: date, n: int) -> list[tuple[int, int]]:
    y, m, out = today.year, today.month, []
    for _ in range(n):
        out.append((y, m))
        m -= 1
        if not m:
            y, m = y - 1, 12
    return out[::-1]


def _get(path: str):
    return get_json(f"{API}/{path}", SOURCE, headers=HEADERS, timeout=30)


def islamic_rates(today: date, months: int = 13) -> tuple[list[dict], str, bool]:
    """Daily Islamic interbank rates of the last `months` months (one cached call per month)."""
    out, ingested, stale = [], None, False
    for y, m in months_back(today, months):
        current = (y, m) == (today.year, today.month)
        rows, at, old = cached(f"bnm:iibr:{y}-{m:02d}", TTL if current else 30 * 86400,
                               lambda y=y, m=m: parse_rates(_get(f"islamic-interbank-rate/year/{y}/month/{m}")))
        out.extend(rows)
        ingested, stale = at if ingested is None else min(ingested, at), stale or old
    return out, ingested, stale


def opr(today: date) -> tuple[list[dict], str, bool]:
    def fetch():
        rows = []
        for year in (today.year - 1, today.year):
            rows += parse_opr(_get(f"opr/year/{year}"))
        return rows

    return cached("bnm:opr", TTL, fetch)
