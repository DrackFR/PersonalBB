"""Option chains of US-listed ETFs, whole chain reduced to (strike, side, bid, ask, open interest) per expiry.

Order: Cboe delayed quotes (sources/cboe.py), else Yahoo v7/finance/options (unofficial; the anonymous cookie + crumb
session of sources/yahoo.py), else Nasdaq's public option-chain JSON. Checked 2026-11-25: cdn.cboe.com answered 403 to every
symbol from this machine, Yahoo and Nasdaq answered FXE with 4 expiries. Nothing here is redistributed.
"""

import re
import time
import urllib.parse
from datetime import date, datetime, timezone

from ..kvcache import cached
from ..net import SourceError, get_json
from . import cboe, yahoo

NASDAQ = "Nasdaq"
NASDAQ_URL = ("https://api.nasdaq.com/api/quote/{sym}/option-chain?assetclass={kind}&limit=3000&fromdate=all&todate=undefined"
              "&excode=oprac&callput=callput&money=all&type=all")
YAHOO_URL = "https://query2.finance.yahoo.com/v7/finance/options/"
TTL = 15 * 60
SYMBOL = re.compile(r"^[A-Z][A-Z.]{0,5}$")


def _num(x) -> float:
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return 0.0


# ------------------------------------------------------------------ Yahoo

def parse_yahoo(d: dict) -> tuple[dict, list[list], str | None]:
    """(quote, legs [[strike, side, bid, ask, oi]] of the expiry in the answer, that expiry)."""
    r = (((d or {}).get("optionChain") or {}).get("result") or [None])[0]
    if not r:
        raise LookupError("sem opções no Yahoo / no options on Yahoo")
    legs, exp = [], None
    for o in r.get("options") or []:
        exp = datetime.fromtimestamp(o["expirationDate"], timezone.utc).date().isoformat()
        for side in ("calls", "puts"):
            for x in o.get(side) or []:
                legs.append([_num(x.get("strike")), side[:-1], _num(x.get("bid")), _num(x.get("ask")), _num(x.get("openInterest"))])
    return r, legs, exp


def _yahoo_get(sym: str, when: int | None) -> dict:
    for attempt in (0, 1):
        with yahoo._session_lock:
            s = yahoo._session.get("s")
            if attempt or not s or time.time() - s["at"] > yahoo.CRUMB_TTL:
                s = yahoo._session["s"] = yahoo._new_session()
        q = {"crumb": s["crumb"], **({"date": when} if when else {})}
        try:
            return get_json(f"{YAHOO_URL}{urllib.parse.quote(sym, safe='')}?{urllib.parse.urlencode(q)}", yahoo.SOURCE, timeout=20, headers={**yahoo._headers(), "Cookie": s["cookie"]})
        except SourceError as e:
            if e.status == 401 and not attempt:
                continue
            raise
    raise SourceError(yahoo.SOURCE, "sessão do Yahoo recusada / Yahoo session rejected")


def spread_expiries(stamps: list[int], now: float | None = None) -> list[int]:
    """At most eight expiries spread over the curve (a daily-expiry ETF lists dozens): the nearest to each usual maturity."""
    now = now or time.time()
    out: list[int] = []
    for days in (7, 14, 30, 60, 90, 180, 365, 540):
        ahead = [t for t in stamps if t > now]
        if ahead:
            t = min(ahead, key=lambda x: abs((x - now) / 86400 - days))
            if t not in out:
                out.append(t)
    return sorted(out)


def from_yahoo(sym: str) -> dict:
    r, legs, exp = parse_yahoo(_yahoo_get(sym, None))
    out = {exp: legs} if exp else {}
    for ts in spread_expiries(r.get("expirationDates") or []):
        e = datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
        if e not in out:
            _, l2, e2 = parse_yahoo(_yahoo_get(sym, ts))
            if e2:
                out[e2] = l2
    q = r.get("quote") or {}
    when = q.get("regularMarketTime")
    return {"spot": _num(q.get("regularMarketPrice")), "expiries": out, "source": yahoo.LABEL, "url": f"https://finance.yahoo.com/quote/{sym}/options",
            "date": datetime.fromtimestamp(when, timezone.utc).date().isoformat() if when else date.today().isoformat()}


# ------------------------------------------------------------------ Nasdaq

def parse_nasdaq(d: dict) -> dict:
    data = (d or {}).get("data") or {}
    m = re.search(r"\$([\d.,]+)\s*\(AS OF ([A-Z]{3} \d{1,2}, \d{4})", data.get("lastTrade") or "")
    if not m:
        raise LookupError("sem opções na Nasdaq / no options on Nasdaq")
    out: dict[str, list] = {}
    for r in ((data.get("table") or {}).get("rows")) or []:
        occ = re.search(r"(\d{6})[cp]\d{8}$", r.get("drillDownURL") or "")
        if not occ or not r.get("strike"):
            continue
        y = occ.group(1)
        e = f"20{y[:2]}-{y[2:4]}-{y[4:6]}"
        k = _num(r["strike"])
        out.setdefault(e, []).append([k, "call", _num(r.get("c_Bid")), _num(r.get("c_Ask")), _num(r.get("c_Openinterest"))])
        out[e].append([k, "put", _num(r.get("p_Bid")), _num(r.get("p_Ask")), _num(r.get("p_Openinterest"))])
    return {"spot": _num(m.group(1)), "expiries": out, "source": NASDAQ, "date": datetime.strptime(m.group(2).title(), "%b %d, %Y").date().isoformat()}


def from_nasdaq(sym: str, kind: str = "etf") -> dict:
    d = get_json(NASDAQ_URL.format(sym=sym, kind=kind), NASDAQ, timeout=25, headers={"User-Agent": yahoo.UA, "Accept": "application/json, text/plain, */*"})
    return {**parse_nasdaq(d), "url": f"https://www.nasdaq.com/market-activity/etf/{sym.lower()}/option-chain"}


def from_cboe(sym: str) -> dict:
    raw = cboe.raw_chain(sym)
    out: dict[str, list] = {}
    for s in raw["series"]:
        if s["root"] == raw["underlying"]:
            out.setdefault(s["expiration"], []).append([s["strike"], s["side"], s["bid"] or 0.0, s["ask"] or 0.0, s["open_interest"] or 0.0])
    q = raw["quote"]
    return {"spot": q.get("current_price") or q.get("close") or 0.0, "expiries": out, "source": f"{cboe.SOURCE} (delayed)", "url": cboe.PAGE_OPT, "date": raw["session"] or date.today().isoformat()}


def chain(sym: str) -> dict:
    """{"spot", "expiries": {iso: [[strike, side, bid, ask, oi]]}, "source", "url", "date"} from the first provider that answers."""
    sym = sym.upper()
    if not SYMBOL.match(sym):
        raise ValueError(f"símbolo inválido: {sym} / invalid symbol: {sym}")

    def fetch():
        errs = []
        for fn in (from_cboe, from_yahoo, from_nasdaq):
            try:
                c = fn(sym)
                if c["spot"] > 0 and c["expiries"]:
                    return c
                errs.append(f"{fn.__name__}: vazio / empty")
            except (SourceError, LookupError) as e:
                errs.append(str(e))
        raise SourceError("ETF options", "; ".join(errs))

    data, ingested, stale = cached(f"etfopt:{sym}", TTL, fetch)
    return {**data, "ingested_at": ingested, "stale": stale}
