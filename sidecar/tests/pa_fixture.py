"""Shared offline fixture for the PORT analytics handlers (TEV, POPT, SCEN grid): a PBB-BR1 model built once on the
synthetic market of test_riskmodel, and stand-ins for the network-backed lookups. Import after _isolation."""

from contextlib import ExitStack
from unittest import mock

from personalbb_worker import riskmodel as rm
from personalbb_worker import tev
from test_riskmodel import synthetic

_CACHE: dict = {}
FOREIGN = "AAPL.US"


def model() -> tuple[dict, dict]:
    if "m" not in _CACHE:
        d = synthetic()
        d["sources"], d["notes"] = {"prices": "synthetic"}, []
        _CACHE["d"], _CACHE["m"] = d, rm.build(d)
    return _CACHE["m"], _CACHE["d"]


def classify(tickers, currency=None):
    _, d = model()
    out = {}
    for t in tickers:
        if t.endswith(".US") or (currency or {}).get(t, "BRL") != "BRL":
            out[t] = {"kind": "foreign", "sector": ("ext", "Exterior", "Foreign"), "asset_class": "us_eq", "ccy": "USD"}
        else:
            out[t] = {"kind": "br_eq", "sector": d["sector"].get(t, rm.OTHER_SECTOR), "asset_class": "br_eq", "ccy": "BRL"}
    return out


def foreign_closes() -> dict[str, float]:
    """A US stock in BRL: S&P 500 level × USD/BRL (so its SPX and USD betas are one)."""
    _, d = model()
    return {k: d["spx"][k] * d["usd"][k] / 4000 for k in d["dates"]}


def bench() -> dict[str, float]:
    _, d = model()
    names = d["universe"][:30]
    tot = sum(d["caps"][t] for t in names)
    return {t: d["caps"][t] / tot for t in names}


def portfolio(with_foreign: bool = True) -> dict:
    m, d = model()
    names = d["universe"][30:36]
    w = {t: 0.15 for t in names}
    closes = {t: d["closes"][t] for t in names}
    ccy = {t: "BRL" for t in names}
    if with_foreign:
        w[FOREIGN] = 0.10
        closes[FOREIGN] = foreign_closes()
        ccy[FOREIGN] = "USD"
    tot = sum(w.values())
    w = {t: x / tot for t, x in w.items()}
    return {"weights": w, "value": 1_000_000.0, "label": "LEDGER", "currency": ccy, "closes": closes, "unpriced": [],
            "excluded": [], "errors": {}, "fx_note": None, "qty": {t: 100.0 for t in w}, "kind": "ledger"}


def past_holdings(dates):
    pf = portfolio()
    return {d: {t: 100.0 for t in pf["weights"]} for d in dates}, dict(pf["currency"])


def patched(stack: ExitStack, with_foreign: bool = True):
    """Enter every offline stand-in on `stack`."""
    m, _ = model()
    stack.enter_context(mock.patch.object(rm, "model", return_value=m))
    stack.enter_context(mock.patch.object(rm, "classify_assets", side_effect=classify))
    stack.enter_context(mock.patch.object(rm, "fetch_prices", return_value=({}, {}, {})))
    stack.enter_context(mock.patch.object(tev, "_portfolio", return_value=portfolio(with_foreign)))
    stack.enter_context(mock.patch.object(tev, "_bench", return_value=(bench(), "IBOV", "Ibovespa")))
    stack.enter_context(mock.patch.object(tev, "_past_holdings", side_effect=past_holdings))
    stack.enter_context(mock.patch.object(tev, "_names", return_value={}))
    return stack
