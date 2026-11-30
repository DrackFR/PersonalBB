"""brapi v2 macro, indicative FX and crypto market data."""

import json
import math
from datetime import date, timedelta

from .. import brapifirst, kvcache
from ..net import SourceError
from . import brapi_pro

SOURCE = "brapi"
PREFIX = "BRAPI"
KEY = "BRAPI_TOKEN"
EXAMPLES = [("BRAPI:IPCA", "IPCA mensal", "Monthly IPCA")]

PARAMS = {
    "macro": "symbols startDate endDate sortOrder limit",
    "macro/latest": "symbols",
    "macro/available": "q category",
    "currency": "currency",
    "currency/historical": "currency startDate endDate sortOrder limit",
    "currency/available": "search",
    "crypto": "coin currency startDate endDate range interval",
    "crypto/available": "search",
}
RESULT_KEYS = {"currency": "currency", "currency/available": "currencies",
               "crypto": "coins", "crypto/available": "coins"}

# Match only equivalent series and units; in particular daily CDI differs from SGS 4389.
SGS = {
    "432": ("selic", "percentPerYear", "daily"),
    "11": ("selicovernight", "percentPerDay", "daily"),
    "12": ("cdi", "percentPerDay", "daily"),
    "433": ("ipca", "percentPerMonth", "monthly"),
    "13522": ("ipca12m", "percent", "monthly"),
    "189": ("igpm", "percentPerMonth", "monthly"),
    "188": ("inpc", "percentPerMonth", "monthly"),
    "190": ("igpdi", "percentPerMonth", "monthly"),
    "24369": ("desemprego", "percent", "monthly"),
    "4380": ("pibmensal", "brlMillion", "monthly"),
    "13621": ("reservas", "usdMillion", "daily"),
}


def request(endpoint: str, **query) -> dict:
    reason = brapifirst.brapi_ready()
    if reason:
        raise brapi_pro.TokenMissing(reason)
    params = {k: query[k] for k in PARAMS[endpoint].split() if query.get(k) not in (None, "")}
    key = "brapi-mfx:" + endpoint + ":" + json.dumps(params, sort_keys=True)

    def fetch():
        payload = brapi_pro._get("v2/" + endpoint, params, "brapi " + endpoint)
        if not isinstance(payload, dict) or not isinstance(payload.get(RESULT_KEYS.get(endpoint, "results")), list):
            raise SourceError("brapi", "resposta invalida")
        return payload

    ttl = 21600 if endpoint.endswith("/available") else 120 if endpoint in ("currency", "crypto") else 900
    data, ingested, stale = kvcache.cached(key, ttl, fetch)
    return {**data, "source_used": "brapi", "ingested_at": ingested, "stale": stale}


def positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def fx_pair(base, quote):
    if "BRL" not in (base, quote):
        raise brapifirst.BrapiUnusable("brapi: fora da cobertura BRL")
    pairs = {row["name"] for row in request("currency/available")["currencies"]}
    for pair in (f"{base}-{quote}", f"{quote}-{base}"):
        if pair in pairs:
            return pair
    raise brapifirst.BrapiUnusable("brapi: par ausente do catalogo")


def fx_quote(base, quote):
    pair = fx_pair(base, quote)
    data = request("currency", currency=pair)
    row = next((r for r in data["currency"] if r["fromCurrency"] + "-" + r["toCurrency"] == pair), None)
    bid, ask = (positive(row.get("bidPrice")), positive(row.get("askPrice"))) if row else (None, None)
    if not bid or not ask or ask < bid or data["stale"]:
        raise brapifirst.BrapiUnusable("brapi: cotacao de cambio indisponivel")
    if pair != f"{base}-{quote}":
        bid, ask = 1 / ask, 1 / bid
    return {"bid": bid, "ask": ask, "price": (bid + ask) / 2, "time": positive(row.get("updatedAtTimestamp")),
            "source": "brapi", "ingested_at": data["ingested_at"]}


def fx_close(base: str, quote: str, day: date) -> dict:
    pair = fx_pair(base, quote)
    data = request("currency/historical", currency=pair, startDate=(day - timedelta(days=10)).isoformat(),
                   endDate=day.isoformat(), sortOrder="desc", limit=10)
    observations = next((r["observations"] for r in data["results"] if r["pair"] == pair), [])
    rows = [(r["date"], positive(r["value"])) for r in observations if r["date"] <= day.isoformat()]
    row = max((r for r in rows if r[1] is not None), default=None)
    if row is None or data["stale"]:
        raise brapifirst.BrapiUnusable("brapi: fechamento de cambio indisponivel")
    observed, price = row
    if pair != f"{base}-{quote}":
        price = 1 / price
    return {"date": observed, "price": price, "source": "brapi"}


def coin_data(coin, currency, **params):
    if coin not in request("crypto/available")["coins"]:
        raise brapifirst.BrapiUnusable("brapi: moeda ausente do catalogo")
    data = request("crypto", coin=coin, currency=currency, **params)
    row = next((r for r in data["coins"] if r["coin"] == coin and r["currency"].upper() == currency), None)
    if row is None or data["stale"]:
        raise brapifirst.BrapiUnusable("brapi: dados da criptomoeda indisponiveis")
    return {**row, "ingested_at": data["ingested_at"]}

def search(text: str, limit: int = 12) -> list[dict]:
    rows = request("macro/available", q=text)["results"]
    return [{"id": f"BRAPI:{r['slug'].upper()}", "code": r["slug"], "name": r["name"],
             "source": SOURCE, "freq": r["frequency"], "unit": r["unit"], "updated": None}
            for r in rows[:limit]]


def series(code: str, years: int) -> dict:
    today = date.today()
    years = max(1, min(years, 40))
    data = request("macro", symbols=code.lower(), startDate=(today - timedelta(days=365 * years)).isoformat(),
                   endDate=today.isoformat(), sortOrder="asc", limit=366 * years + 1)
    if not data["results"]:
        raise SourceError(SOURCE, "serie indisponivel")
    row = data["results"][0]
    meta = row["series"]
    return {"id": f"BRAPI:{meta['slug'].upper()}", "label": meta["name"], "unit": meta["unit"],
            "freq": {"daily": "D", "monthly": "M", "quarterly": "Q", "annual": "A"}.get(meta["frequency"], meta["frequency"]),
            "obs": row["observations"], "source": SOURCE, "source_used": SOURCE,
            "url": "https://brapi.dev/docs/macro", "error": None,
            "ingested_at": data["ingested_at"], "stale": data["stale"]}

def test() -> str:
    rows = request("macro/available", q="selic")["results"]
    if not rows:
        raise SourceError(SOURCE, "catalogo macro vazio")
    return f"{SOURCE}: {len(rows)} series Selic"
