"""Deribit public market-data API (keyless JSON-RPC over HTTP): BTC/ETH options, DVOL index, historical vol and futures.

Endpoints (www.deribit.com/api/v2/public/...):
  * get_book_summary_by_currency (kind=option)  — all listed strikes/expiries: mark_iv, bid/ask/mark, OI, underlying_price
  * get_book_summary_by_currency (kind=future)  — perpetual + dated futures: mark_price, OI, 24h volume, 8h funding
  * get_volatility_index_data                   — DVOL 30-day forward implied volatility index OHLC history
  * get_historical_volatility                   — Deribit 15-day realized volatility series

All option prices on Deribit are quoted in the underlying coin (BTC/ETH); USD equivalents are price * underlying_price.
"""

import math
import re
import time
import urllib.parse
from datetime import date, datetime, timezone

from .. import kvcache, net
from ..net import SourceError

SOURCE = "Deribit"
BASE = "https://www.deribit.com/api/v2/public"
PAGE = "https://www.deribit.com/statistics/BTC/volatility-index"
CURRENCIES = ("BTC", "ETH")
BOOK_TTL = 120
DVOL_TTL = 900
HV_TTL = 1800

net.MIN_INTERVAL.setdefault(SOURCE, 0.25)

_MON = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
        "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}
_OPT_RX = re.compile(r"^([A-Z]+)-(\d{1,2})([A-Z]{3})(\d{2})-(\d+(?:\.\d+)?)-([CP])$")
_FUT_RX = re.compile(r"^([A-Z]+)-(\d{1,2})([A-Z]{3})(\d{2})$")


def _num(x) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _pos(x) -> float | None:
    v = _num(x)
    return v if v is not None and v > 0 else None


def norm_currency(ccy: str) -> str:
    s = (ccy or "BTC").strip().upper()
    for suf in ("-USD.CRYPTO", "-USDT.CRYPTO", ".CRYPTO", "-USD", "USD", ".PERP"):
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    if s.startswith("HL-"):
        s = s[3:]
    if s not in CURRENCIES:
        raise ValueError(f"moeda não suportada na Deribit: {ccy!r} (use BTC ou ETH) / unsupported Deribit currency: {ccy!r} (use BTC or ETH)")
    return s


def _exp_iso(day: str, mon: str, yr: str) -> str | None:
    m = _MON.get(mon.upper())
    if not m:
        return None
    try:
        return date(2000 + int(yr), m, int(day)).isoformat()
    except ValueError:
        return None


def parse_option_name(name: str) -> dict | None:
    m = _OPT_RX.match((name or "").strip().upper())
    if not m:
        return None
    ccy, d, mon, y, k, cp = m.groups()
    exp = _exp_iso(d, mon, y)
    if not exp:
        return None
    return {"currency": ccy, "expiry": exp, "strike": float(k), "side": "call" if cp == "C" else "put"}


def parse_future_name(name: str) -> dict | None:
    s = (name or "").strip().upper()
    if s.endswith("-PERPETUAL"):
        return {"currency": s.split("-", 1)[0], "expiry": None, "is_perp": True}
    m = _FUT_RX.match(s)
    if not m:
        return None
    ccy, d, mon, y = m.groups()
    exp = _exp_iso(d, mon, y)
    if not exp:
        return None
    return {"currency": ccy, "expiry": exp, "is_perp": False}


def _rpc(method: str, params: dict):
    url = f"{BASE}/{method}?{urllib.parse.urlencode(params)}"
    d = net.get_json(url, SOURCE, timeout=20)
    if not isinstance(d, dict):
        raise SourceError(SOURCE, f"{method}: resposta não é objeto JSON / response is not a JSON object")
    if d.get("error"):
        err = d["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise SourceError(SOURCE, f"{method}: {msg}")
    if "result" not in d:
        raise SourceError(SOURCE, f"{method}: formato mudou (sem 'result') / format changed (no 'result')")
    return d["result"]


# ------------------------------------------------------------------ pure parsers

def parse_option_book(result) -> list[dict]:
    """Parse get_book_summary_by_currency(kind=option) result -> normalized option contract rows."""
    if not isinstance(result, list):
        raise SourceError(SOURCE, "cadeia de opções Deribit mudou (esperada lista) / Deribit option book format changed")
    out: list[dict] = []
    for r in result:
        if not isinstance(r, dict):
            continue
        inst = str(r.get("instrument_name") or "")
        p = parse_option_name(inst)
        if not p:
            continue
        und = _pos(r.get("underlying_price"))
        mark_iv_pct = _pos(r.get("mark_iv"))
        bid_coin = _pos(r.get("bid_price"))
        ask_coin = _pos(r.get("ask_price"))
        mark_coin = _pos(r.get("mark_price"))
        last_coin = _pos(r.get("last"))
        out.append({
            "symbol": inst,
            "currency": p["currency"],
            "expiry": p["expiry"],
            "strike": p["strike"],
            "side": p["side"],
            "underlying_price": und,
            "underlying_index": r.get("underlying_index"),
            "mark_iv_pct": mark_iv_pct,
            "mark_iv": mark_iv_pct / 100.0 if mark_iv_pct is not None else None,
            "bid_coin": bid_coin,
            "ask_coin": ask_coin,
            "mark_coin": mark_coin,
            "last_coin": last_coin,
            "bid_usd": bid_coin * und if bid_coin and und else None,
            "ask_usd": ask_coin * und if ask_coin and und else None,
            "mark_usd": mark_coin * und if mark_coin and und else None,
            "last_usd": last_coin * und if last_coin and und else None,
            "open_interest": _num(r.get("open_interest")) or 0.0,
            "volume": _num(r.get("volume")) or 0.0,
            "volume_usd": _num(r.get("volume_usd")) or 0.0,
            "interest_rate": _num(r.get("interest_rate")) or 0.0,
            "timestamp": r.get("creation_timestamp"),
        })
    return out


def parse_future_book(result) -> list[dict]:
    """Parse get_book_summary_by_currency(kind=future) result -> perpetual + dated futures."""
    if not isinstance(result, list):
        raise SourceError(SOURCE, "livro de futuros Deribit mudou (esperada lista) / Deribit futures book format changed")
    out: list[dict] = []
    for r in result:
        if not isinstance(r, dict):
            continue
        inst = str(r.get("instrument_name") or "")
        p = parse_future_name(inst)
        if not p:
            continue
        out.append({
            "symbol": inst,
            "currency": p["currency"],
            "expiry": p["expiry"],
            "is_perp": p["is_perp"],
            "mark_price": _pos(r.get("mark_price")),
            "index_price": _pos(r.get("estimated_delivery_price")) or _pos(r.get("underlying_price")),
            "bid_price": _pos(r.get("bid_price")),
            "ask_price": _pos(r.get("ask_price")),
            "last": _pos(r.get("last")),
            "open_interest": _num(r.get("open_interest")) or 0.0,
            "volume_usd": _num(r.get("volume_usd")) or 0.0,
            "funding_8h": _num(r.get("funding_8h")),
            "current_funding": _num(r.get("current_funding")),
            "price_change_24h": _num(r.get("price_change")),
            "timestamp": r.get("creation_timestamp"),
        })
    out.sort(key=lambda x: (0 if x["is_perp"] else 1, x["expiry"] or ""))
    return out


def parse_dvol(result) -> list[dict]:
    """Parse get_volatility_index_data result -> [{"date", "ts", "open", "high", "low", "close"}] ascending."""
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise SourceError(SOURCE, "formato do DVOL Deribit mudou (sem 'data') / Deribit DVOL format changed (no 'data')")
    by_day: dict[str, dict] = {}
    for row in result["data"]:
        if not isinstance(row, list) or len(row) < 5:
            continue
        ts = _num(row[0])
        o, h, lo, c = _num(row[1]), _num(row[2]), _num(row[3]), _num(row[4])
        if ts is None or c is None:
            continue
        day = datetime.fromtimestamp(ts / 1000.0, timezone.utc).date().isoformat()
        by_day[day] = {"date": day, "ts": int(ts), "open": o, "high": h, "low": lo, "close": c}
    return [by_day[d] for d in sorted(by_day)]


def parse_hv(result) -> list[dict]:
    """Parse get_historical_volatility result -> [{"date", "ts", "hv"}] ascending."""
    if not isinstance(result, list):
        raise SourceError(SOURCE, "formato de HV Deribit mudou (esperada lista) / Deribit HV format changed")
    by_day: dict[str, dict] = {}
    for row in result:
        if not isinstance(row, list) or len(row) < 2:
            continue
        ts, hv = _num(row[0]), _num(row[1])
        if ts is None or hv is None:
            continue
        day = datetime.fromtimestamp(ts / 1000.0, timezone.utc).date().isoformat()
        by_day[day] = {"date": day, "ts": int(ts), "hv": round(hv, 3)}
    return [by_day[d] for d in sorted(by_day)]


# ------------------------------------------------------------------ cached fetchers

def option_book(currency: str = "BTC", force: bool = False) -> tuple[list[dict], str | None, bool]:
    ccy = norm_currency(currency)
    return kvcache.cached(f"deribit:opt:{ccy}", 0 if force else BOOK_TTL,
                          lambda: parse_option_book(_rpc("get_book_summary_by_currency", {"currency": ccy, "kind": "option"})))


def future_book(currency: str = "BTC", force: bool = False) -> tuple[list[dict], str | None, bool]:
    ccy = norm_currency(currency)
    return kvcache.cached(f"deribit:fut:{ccy}", 0 if force else BOOK_TTL,
                          lambda: parse_future_book(_rpc("get_book_summary_by_currency", {"currency": ccy, "kind": "future"})))


def dvol_history(currency: str = "BTC", days: int = 90, resolution: str = "1D", force: bool = False) -> tuple[list[dict], str | None, bool]:
    ccy = norm_currency(currency)
    days = max(7, min(730, int(days)))
    def _fetch():
        end_ms = int(time.time() * 1000)
        start_ms = end_ms - days * 86400 * 1000
        return parse_dvol(_rpc("get_volatility_index_data", {
            "currency": ccy, "start_timestamp": start_ms, "end_timestamp": end_ms, "resolution": resolution,
        }))
    return kvcache.cached(f"deribit:dvol:{ccy}:{days}:{resolution}", 0 if force else DVOL_TTL, _fetch)


def historical_volatility(currency: str = "BTC", force: bool = False) -> tuple[list[dict], str | None, bool]:
    ccy = norm_currency(currency)
    return kvcache.cached(f"deribit:hv:{ccy}", 0 if force else HV_TTL,
                          lambda: parse_hv(_rpc("get_historical_volatility", {"currency": ccy})))


def test() -> str:
    """Small live check for SOURCES and canary."""
    dvol, _, _ = dvol_history("BTC", days=10, force=True)
    if not dvol or not isinstance(dvol[-1].get("close"), (int, float)):
        raise SourceError(SOURCE, "DVOL BTC sem observações numéricas / BTC DVOL returned no numeric observations")
    futs, _, _ = future_book("BTC", force=True)
    if not futs:
        raise SourceError(SOURCE, "futuros BTC vazios / empty BTC futures book")
    last = dvol[-1]
    return f"BTC DVOL {last['close']:.2f}% em {last['date']} · {len(futs)} futuros"
