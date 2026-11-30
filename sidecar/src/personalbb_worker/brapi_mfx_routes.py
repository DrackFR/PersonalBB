"""Public brapi catalogues and market data, plus opt-in LEDGER valuation."""

from functools import partial

from . import brapifirst, fx, ledger
from .net import SourceError
from .sources import brapi_mfx, crypto


def portfolio_scope(query):
    return (query.get("scope") or "").lower() in ("portfolio", "carteira")


def _convert(currency, ptax):
    if currency == "BRL":
        return {"price": 1.0, "source_used": "BRL"}

    def fallback():
        row = ptax.get(currency)
        if row:
            return {"price": row["rate"], "source": "PTAX", "time": row["date"]}
        try:
            series = fx.series("PTAX", currency, 1)
            last = next((r for r in reversed(series["obs"]) if brapi_mfx.positive(r["value"])), None)
        except (SourceError, LookupError, ValueError):
            last = None
        return {"price": last["value"] if last else None, "source": "PTAX", "time": last["date"] if last else None}

    return brapifirst.prefer(lambda: brapi_mfx.fx_quote(currency, "BRL"), fallback, what=currency)


def _portfolio(endpoint):
    positions = ledger.positions()
    fx = {}
    rows = []
    exposure = {}
    for p in positions["positions"]:
        if abs(p["qty"]) <= 1e-9:
            continue
        ticker = p["ticker"]
        if endpoint == "crypto" and not ticker.upper().endswith((".CRYPTO", ".CR")):
            continue
        currency = (p.get("currency") or "BRL").upper()
        if currency not in fx:
            fx[currency] = _convert(currency, positions.get("fx") or {})
        rate = fx[currency]
        quote = {"price": p.get("last"), "source_used": p.get("price_source") or "LEDGER"}
        if endpoint == "crypto":
            pair = crypto.normalize(ticker.upper().rsplit(".", 1)[0])
            coin, quoted_in = pair.split("-", 1)
            cached_quote = quote if quoted_in == currency else {"price": None}
            quote = crypto.quote(f"{coin}-{currency}", lambda: cached_quote)
        local = p["qty"] * quote["price"] if quote.get("price") is not None else None
        converted = local * rate["price"] if local is not None and rate.get("price") else None
        rows.append({"ticker": ticker, "currency": currency, "quantity": p["qty"], "value": local,
                     "value_brl": converted, "quote": quote, "fx": rate})
        subtotal = exposure.setdefault(currency, {"value": 0.0, "value_brl": 0.0})
        for key, amount in (("value", local), ("value_brl", converted)):
            subtotal[key] = subtotal[key] + amount if subtotal[key] is not None and amount is not None else None
    total = sum(r["value_brl"] for r in rows) if all(r["value_brl"] is not None for r in rows) else None
    return {"scope": "portfolio", "rows": rows, "fx": fx, "value_brl": total, "exposure": exposure, "source_used": "LEDGER"}


def handle(endpoint, query):
    if endpoint in ("currency", "crypto") and portfolio_scope(query):
        return _portfolio(endpoint)
    return brapi_mfx.request(endpoint, **query)


ROUTES_GET = [(f"^/api/brapi/{endpoint}$", partial(handle, endpoint)) for endpoint in brapi_mfx.PARAMS]
