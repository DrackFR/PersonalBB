"""CCEE (Câmara de Comercialização de Energia Elétrica) hourly PLD: the settlement price of the Brazilian power market.

CKAN datastore of dadosabertos.ccee.org.br (no key, CC BY 4.0), package `pld_horario`: one resource per year since 2021,
found with package_show (a new year brings a new id). Rows: MES_REFERENCIA (YYYYMM), SUBMERCADO, DIA, HORA (0-23),
PLD_HORA (R$/MWh). One call per month (about 2 900 rows), never the whole year: `_id` is not chronological, so the
filter is on MES_REFERENCIA. The day's 24 hours are published the evening before. Checked live on 2026-11-25; the site
refuses some command-line user agents (HTTP 403) but answers the worker's own.
"""

import json
import math
import urllib.parse
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "CCEE"
API = "https://dadosabertos.ccee.org.br/api/3/action/"
PAGE = "https://dadosabertos.ccee.org.br/dataset/pld_horario"
PACKAGE = "pld_horario"
FIRST_YEAR = 2021
SUBMARKETS = {"SUDESTE": "SE", "SUL": "S", "NORDESTE": "NE", "NORTE": "N"}
TTL_INDEX = 86400
TTL_CURRENT = 3 * 3600
TTL_PAST = 30 * 86400
LIMIT = 5000  # a 31-day month has 4 x 24 x 31 = 2 976 rows


def parse_index(d) -> dict[str, str]:
    """{year: resource id} from package_show."""
    try:
        res = d["result"]["resources"]
    except (KeyError, TypeError):
        raise SourceError(SOURCE, "índice do PLD ilegível / unreadable PLD index") from None
    out = {}
    for r in res:
        name = str(r.get("name") or "")
        if name.startswith(PACKAGE + "_") and name[-4:].isdigit() and r.get("id"):
            out[name[-4:]] = r["id"]
    if not out:
        raise SourceError(SOURCE, "nenhum recurso pld_horario_AAAA / no pld_horario_YYYY resource")
    return out


def parse_month(d, month_: str) -> dict[str, dict[str, list[float | None]]]:
    """{day: {subsystem: 24 prices}} from datastore_search; a missing hour is None."""
    try:
        recs = d["result"]["records"]
    except (KeyError, TypeError):
        raise SourceError(SOURCE, "resposta do PLD ilegível / unreadable PLD answer") from None
    out: dict[str, dict[str, list[float | None]]] = {}
    for r in recs:
        sub = SUBMARKETS.get(str(r.get("SUBMERCADO") or "").strip().upper())
        try:
            ym, day, hour, x = str(r["MES_REFERENCIA"]), int(r["DIA"]), int(r["HORA"]), float(r["PLD_HORA"])
            iso = date(int(ym[:4]), int(ym[4:6]), day).isoformat()
        except (KeyError, TypeError, ValueError):
            continue
        if sub is None or ym != month_ or not 0 <= hour <= 23 or not math.isfinite(x):
            continue
        out.setdefault(iso, {}).setdefault(sub, [None] * 24)[hour] = x
    return out


def _index() -> dict[str, str]:
    return cached("bnef:ccee:index", TTL_INDEX, lambda: parse_index(get_json(f"{API}package_show?id={PACKAGE}", SOURCE)))[0]


def month(ym: str) -> tuple[dict, str | None, bool]:
    """(parse_month, ingested_at, stale) of one month "YYYYMM"; ({}, None, False) when that year is not published."""
    rid = _index().get(ym[:4])
    if rid is None:
        return {}, None, False

    def fetch():
        q = urllib.parse.urlencode({"resource_id": rid, "limit": LIMIT, "filters": json.dumps({"MES_REFERENCIA": ym})})
        return parse_month(get_json(f"{API}datastore_search?{q}", SOURCE, timeout=40), ym)

    ttl = TTL_CURRENT if ym >= date.today().strftime("%Y%m") else TTL_PAST
    return cached(f"bnef:ccee:pld:{ym}", ttl, fetch)
