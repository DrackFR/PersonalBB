"""brapi first, the original source on failure (user decision, 2026-11-29).

Where the product already had a source for some data (BCB SGS, PTAX, CVM, ANBIMA/SND, GDELT, exchanges...) and brapi
v2 offers the same data, brapi is tried first and the original source answers when brapi fails. "Fails" means: no
BRAPI_TOKEN, fixtures mode, a SourceError (HTTP error, timeout, quota), TokenMissing, or an answer the caller judges
empty or unusable (`usable` returns False). A ValueError (bad user input) is NOT a brapi failure: it propagates, so the
user sees the mistake instead of a silent fallback.

Every answer says which source answered and, after a fallback, why brapi did not:

    out = brapifirst.prefer(lambda: from_brapi(x), lambda: from_bcb(x), what="macro SELIC")
    out["source_used"]      # "brapi" | "fallback"
    out["brapi_error"]      # only after a fallback: the reason (never a URL or token)

Both callables return a dict. The wrapper never mutates them beyond adding those two keys (a shallow copy).

Portfolio scope: `portfolio_tickers()` gives the tickers of today's open LEDGER positions (accounts summed), so every
per-ticker feature can take `scope=portfolio` (UI: "Carteira") the same way.
"""

from __future__ import annotations

from typing import Callable

from . import config
from .net import SourceError


class BrapiUnusable(Exception):
    """Raised (or implied by usable() == False) when brapi answered but the answer cannot be used."""


def brapi_ready() -> str | None:
    """None when a brapi call may be tried, else the reason it is skipped."""
    if config.MODE == "fixtures":
        return "brapi: offline (fixtures mode)"
    if not config.BRAPI_TOKEN:
        return "brapi: token ausente (BRAPI_TOKEN) / token missing"
    return None


def prefer(primary: Callable[[], dict], fallback: Callable[[], dict] | None, what: str = "",
           usable: Callable[[dict], bool] | None = None, needs_token: bool = True) -> dict:
    """brapi (`primary`) first; `fallback` (the original source) when brapi is not ready, fails or is unusable.

    With fallback=None a brapi failure propagates (brapi is the only source). If the fallback fails too, its error
    propagates (a SourceError naming the original source) with the brapi reason attached as `.brapi_error`."""
    reason = brapi_ready() if needs_token else (None if config.MODE != "fixtures" else "brapi: offline (fixtures mode)")
    if reason is None:
        try:
            out = primary()
            if usable is not None and not usable(out):
                raise BrapiUnusable(f"brapi: resposta vazia ou inutilizável ({what}) / empty or unusable answer")
            return {**out, "source_used": "brapi"}
        except ValueError:
            raise
        except (SourceError, LookupError, BrapiUnusable, KeyError, TypeError) as e:  # LookupError: TokenMissing
            reason = str(e) or type(e).__name__
            if fallback is None:
                raise
    elif fallback is None:
        from .sources.brapi_pro import TokenMissing
        raise TokenMissing(reason)
    try:
        out = fallback()
    except Exception as e:
        e.brapi_error = reason  # type: ignore[attr-defined]
        raise
    return {**out, "source_used": "fallback", "brapi_error": reason}


def portfolio_tickers(currencies: tuple[str, ...] | None = None) -> list[str]:
    """Tickers with an open position in the LEDGER today (accounts summed), largest quantity first.
    `currencies` (e.g. ("BRL",)) keeps only positions in those currencies."""
    from . import ledger  # lazy: ledger imports store
    agg: dict[str, float] = {}
    for p in ledger.positions()["positions"]:
        if currencies and (p.get("currency") or "BRL").upper() not in currencies:
            continue
        agg[p["ticker"]] = agg.get(p["ticker"], 0.0) + float(p["qty"] or 0)
    return [t for t, q in sorted(agg.items(), key=lambda kv: -kv[1]) if q > 1e-9]


def scope_tickers(q: dict, key: str = "tickers", max_n: int | None = None) -> tuple[list[str], str]:
    """(tickers, scope) from a route query: scope=portfolio (or tickers=PORT / CARTEIRA) reads the LEDGER, otherwise
    the comma/space separated `key` list. Raises ValueError when neither gives a ticker."""
    import re
    raw = (q.get(key) or "").strip()
    scope = (q.get("scope") or "").lower()
    if scope in ("portfolio", "carteira") or raw.upper() in ("PORT", "CARTEIRA"):
        out = portfolio_tickers()
        if not out:
            raise ValueError("carteira vazia: nenhuma posição aberta no LEDGER / empty portfolio: no open LEDGER position")
        scope = "portfolio"
    else:
        out = list(dict.fromkeys(t for t in re.split(r"[,\s]+", raw.upper()) if t))
        if not out:
            raise ValueError(f"informe {key}=… ou scope=portfolio / enter {key}=… or scope=portfolio")
        scope = "tickers"
    if max_n and len(out) > max_n:
        out = out[:max_n]
    return out, scope
