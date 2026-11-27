"""FINRA TRACE public monthly volume files and authenticated Query API aggregates."""

import base64
import calendar
import math
import re
from datetime import date, timedelta
from xml.etree import ElementTree
from zipfile import BadZipFile

from .. import config, fixtures, secrets
from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes, post_json, request_json
from .nyfed import xlsx_sheets

SOURCE = "FINRA TRACE"
SOURCE_API = "FINRA TRACE API"
PAGE = "https://www.finra.org/finra-data/fixed-income"
FILES = "https://www.finra.org/finra-data/browse-catalog/trace-volume-reports/trace-monthly-volume-files"
XLSX = "https://cdn.finra.org/trace/volume/monthly/TRACE_Public_Monthly_Report_"
API = "https://api.finra.org/data/group/fixedIncomeMarket/name/"
AUTH = "https://ews.fip.finra.org/fip/rest/ews/oauth2/access_token?grant_type=client_credentials"
TERMS = "https://developer.finra.org/specific-terms-fixed-income-data"
CLIENT_ID = "FINRA_API_KEY"
CLIENT_SECRET = "FINRA_API_SECRET"
TTL = 12 * 3600
DATASETS = {"corporate": "corporateMarketBreadth", "agency": "agencyMarketBreadth",
            "144a": "corporate144AMarketBreadth", "treasury": "treasuryDailyAggregates"}
CATEGORIES = ("CORP", "AGCY", "CONV", "CHRC", "ELN", "ABS", "ABSX", "CMO", "MBS", "TBA")


def _number(value) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def parse_monthly(data: bytes, month: str) -> list[dict]:
    """The official workbook has four groups of columns, each with a validated Total."""
    totals = {4: "trades", 8: "par_mn", 13: "avg_trades", 17: "avg_par_mn"}
    groups = {1: "Trades", 5: "Par Value (in millions)",
              10: "Average Daily Trades", 14: "Average Daily Par Value (in millions)"}
    try:
        sheets, _ = xlsx_sheets(data)
        cells = next(c for c in sheets.values() if all(c.get((0, i)) == title for i, title in groups.items())
                     and all(c.get((1, i)) == "Total" for i in totals))
        year, m = map(int, month.split("-"))
        stamp = date(year, m, calendar.monthrange(year, m)[1]).isoformat()
        rows = [{"date": stamp, "category": cat, **{name: _number(cells.get((r, c))) for c, name in totals.items()}}
                for (r, col), cat in sorted(cells.items()) if col == 0 and cat in CATEGORIES]
        if not rows:
            raise ValueError("missing volume rows")
        return rows
    except (BadZipFile, ElementTree.ParseError, StopIteration, KeyError, ValueError, IndexError):
        raise SourceError(SOURCE, "formato inesperado do relatório mensal / unexpected monthly report format") from None


def monthly(month: str = "") -> dict:
    if month and not re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])", month):
        raise ValueError("month: YYYY-MM")
    if config.MODE == "fixtures":
        return {"rows": [], "source": fixtures.SOURCE, "url": FILES, "asof": None}
    def latest():
        links = get_bytes(FILES, SOURCE, timeout=15).decode("utf-8", "replace")
        matches = re.findall(re.escape(XLSX) + r"([0-9]{4}-[0-9]{2})\.xlsx", links)
        if not matches:
            raise SourceError(SOURCE, "lista de arquivos vazia / no published monthly file links")
        return max(matches)

    old = False
    if not month:
        month, _, old = cached("trace:monthly:index", TTL, latest)
    url = f"{XLSX}{month}.xlsx"
    path, meta = cached_file(url, SOURCE, f"TRACE_Public_Monthly_Report_{month}.xlsx", TTL, headers={"Referer": FILES})
    rows = parse_monthly(path.read_bytes(), month)
    return {"rows": rows, "source": SOURCE, "url": url, "asof": rows[0]["date"],
            "ingested_at": meta.get("fetched_at"), "stale": old or bool(meta.get("stale"))}


def parse_query(rows: list, group: str) -> list[dict]:
    if not isinstance(rows, list):
        raise SourceError(SOURCE_API, "resposta não contém linhas / response has no row list")
    treasury = group == "treasury"
    date_field = "tradeDate" if treasury else "tradeReportDate"
    names = ({"dealer_bn": "dealerCustomerVolume", "interdealer_bn": "atsInterdealerVolume",
              "dealer_count": "dealerCustomerCount", "interdealer_count": "atsInterdealerCount",
              "vwap": "volumeWeightedAveragePrice"} if treasury else
             {"volume_mn": "totalVolume", "securities": "totalTrades", "advances": "advances",
              "declines": "declines", "unchanged": "unchanged", "high": "fiftyTwoWeekHigh", "low": "fiftyTwoWeekLow"})
    out = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get(date_field), str) or not row.get("productCategory"):
            raise SourceError(SOURCE_API, "formato inesperado da linha / unexpected row format")
        out.append({"date": row[date_field], "category": row["productCategory"],
                    **({"maturity": row.get("yearsToMaturity"), "benchmark": row.get("benchmark")} if treasury else {}),
                    **{k: _number(row.get(v)) for k, v in names.items()}})
    return sorted(out, key=lambda r: r["date"], reverse=True)


def _authenticate(key: str, secret: str) -> str:
    credentials = base64.b64encode(f"{key}:{secret}".encode()).decode("ascii")
    try:
        payload, _ = request_json(AUTH, SOURCE_API, headers={"Authorization": f"Basic {credentials}",
                                                             "Content-Type": "application/x-www-form-urlencoded"},
                                  data={}, timeout=15)
        token = payload["access_token"]
        if not isinstance(token, str) or not token:
            raise ValueError
        return token
    except (KeyError, TypeError, ValueError, SourceError):
        raise SourceError(SOURCE_API, "falha na autenticação FINRA / FINRA authentication failed") from None


def aggregate(group: str) -> dict:
    if group not in DATASETS:
        raise ValueError("group: monthly, corporate, agency, 144a, treasury")
    key, secret = secrets.get(CLIENT_ID), secrets.get(CLIENT_SECRET)
    base = {"group": group, "source": SOURCE_API, "url": TERMS}
    if not key or not secret:
        return {**base, "status": "sem chave de teste" if config.PROFILE else "sem chave", "asof": None, "rows": []}
    if config.MODE == "fixtures":
        return {**base, "source": fixtures.SOURCE, "status": "fixtures", "asof": None, "rows": []}
    token = _authenticate(key, secret)
    end = date.today()
    start = end - timedelta(days=14)
    date_field = "tradeDate" if group == "treasury" else "tradeReportDate"
    body = {"limit": 400,
            "dateRangeFilters": [{"fieldName": date_field, "startDate": start.isoformat(), "endDate": end.isoformat()}]}
    rows = parse_query(post_json(API + DATASETS[group], body, SOURCE_API,
                                 headers={"Authorization": f"Bearer {token}"}, timeout=20, idempotent=True), group)
    return {**base, "status": "ok", "rows": rows, "asof": rows[0]["date"] if rows else None}


def test() -> str:
    result = aggregate("treasury")
    if result["status"].startswith("sem chave"):
        raise SourceError(SOURCE_API, f'{result["status"]} ({CLIENT_ID}, {CLIENT_SECRET})')
    return f'{len(result["rows"])} linhas TRACE / TRACE rows'
