"""Sector of each W row for the monitor's "Setor" grouping (/api/monitor?group=sector).

B3 stocks use B3's own sector classification (the same canonical names as MMAP, marketmap.sector), read from the
day's portfolio of the broad IBrA index; FIIs come from IFIX and BDRs from BDRX. A B3 ticker in none of them falls
back to brapi's list of funds/ETFs and BDRs, else "Sem setor". Other markets are grouped by kind: US equities,
crypto, indices, commodities and FX. The ticker -> sector map is kept in memory for MAP_TTL.
"""

import threading
import time

from . import markets, marketmap, members, movers

MAP_TTL = 3600
SOURCES = (("IBRA", None), ("IFIX", ("fii", "Fundos imobiliários", "Real estate funds")),
           ("BDRX", ("bdr", "BDRs", "BDRs")))
FUNDS = ("fund", "Fundos e ETFs", "Funds and ETFs")
NONE = ("na", "Sem setor", "No sector")
BY_MARKET = {"US": ("us", "Ações EUA", "US equities"), "CRYPTO": ("cry", "Cripto", "Crypto"),
             "INDEX": ("idx", "Índices", "Indices"), "CMDTY": ("cmd", "Commodities", "Commodities"),
             "FX": ("fx", "Câmbio", "FX")}

_cache: dict = {"epoch": 0.0, "map": {}}
_lock = threading.Lock()


def _b3_map() -> dict[str, tuple[str, str, str]]:
    with _lock:
        if _cache["map"] and time.time() - _cache["epoch"] < MAP_TTL:
            return _cache["map"]
        out: dict[str, tuple[str, str, str]] = {}
        for idx, fixed in SOURCES:
            try:
                rows = members.members(idx)["rows"]
            except Exception:
                continue  # B3 endpoint down: those tickers fall back below
            for r in rows:
                out.setdefault(r["ticker"], fixed or marketmap.sector(r.get("sector")))
        if out:
            _cache.update(epoch=time.time(), map=out)
        return out


def _brapi_kind(ticker: str) -> tuple[str, str, str] | None:
    for kind, group in (("fund", FUNDS), ("bdr", SOURCES[2][1])):
        try:
            if any(r["ticker"] == ticker for r in movers.universe(kind)):
                return group
        except Exception:
            return None
    return None


def group_of(tickers: list[str]) -> dict[str, dict]:
    """{ticker: {"id", "pt", "en"}} for the monitor rows."""
    out, b3 = {}, None
    for t in tickers:
        r = markets.route(t)
        if r is not None:
            g = BY_MARKET.get(r.market, NONE)
        else:
            b3 = _b3_map() if b3 is None else b3
            g = b3.get(t) or _brapi_kind(t) or NONE
        out[t] = {"id": g[0], "pt": g[1], "en": g[2]}
    return out
