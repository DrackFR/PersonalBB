"""Listed futures month contracts on Yahoo Finance (unofficial, personal use): quotes of many symbols and their closes.

A contract is <root><month letter><yy>.<exchange>: CLF27.NYM (NYMEX), HGH27.CMX (COMEX), ZCH27.CBT (CBOT), KCH27.NYB (ICE
Futures US), LEG27.CME. Checked live on 2026-11-25:

quote (v7, with the anonymous crumb session of yahoo.py): /v7/finance/quote?symbols=A,B&crumb= — up to 100 per call. A
  contract Yahoo does not list is left out. Gives last, time, previous settlement, open / high / low, volume, bid / ask,
  open interest and expireIsoDate (last trading day). The last price of a contract that has not traded for weeks is
  weeks old: callers must look at `date`.
spark (v7, no session): /v7/finance/spark?symbols=A,B&range=1y&interval=1d — at most 20 per call (HTTP 400 above).
  The daily close of a listed contract is its settlement, also on days without a trade (CLN28 printed a close every
  session while its last trade was a month old); the running session of a contract with no trade yet is null. Expired
  contracts are not served any more ("No data found"). Delay: exchange-dependent, typically 10-15 minutes.
"""

import time
import urllib.parse

from .. import net
from . import yahoo

LABEL = yahoo.LABEL
QUOTE_BATCH = 100
SPARK_BATCH = 20
MONTHS = "FGHJKMNQUVXZ"
FIELDS = ("regularMarketPrice,regularMarketTime,regularMarketPreviousClose,regularMarketOpen,regularMarketDayHigh,"
          "regularMarketDayLow,regularMarketVolume,bid,ask,openInterest,expireIsoDate,currency,shortName,fullExchangeName,"
          "exchangeDataDelayedBy,gmtOffSetMilliseconds")


def symbol(root: str, suffix: str, year: int, month: int) -> str:
    return f"{root}{MONTHS[month - 1]}{year % 100:02d}.{suffix}"


def month_of(sym: str) -> str | None:
    """'CLF27.NYM' -> '2027-01'; None when it is not a month contract (CL=F)."""
    base = sym.partition(".")[0]
    if len(base) < 4 or not base[-2:].isdigit() or base[-3] not in MONTHS:
        return None
    return f"20{base[-2:]}-{MONTHS.index(base[-3]) + 1:02d}"


def _f(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def parse_quotes(payload: dict) -> dict[str, dict]:
    out = {}
    for r in ((payload or {}).get("quoteResponse") or {}).get("result") or []:
        ts, off = _f(r.get("regularMarketTime")), int((r.get("gmtOffSetMilliseconds") or 0) / 1000)
        last = _f(r.get("regularMarketPrice"))
        if not r.get("symbol") or last is None or ts is None:
            continue
        out[r["symbol"]] = {
            "symbol": r["symbol"], "last": last, "epoch": int(ts), "date": yahoo._local_date(int(ts), off),
            "prev": _f(r.get("regularMarketPreviousClose")), "open": _f(r.get("regularMarketOpen")) or None,
            "high": _f(r.get("regularMarketDayHigh")) or None, "low": _f(r.get("regularMarketDayLow")) or None,
            "volume": _f(r.get("regularMarketVolume")), "bid": _f(r.get("bid")) or None, "ask": _f(r.get("ask")) or None,
            "oi": _f(r.get("openInterest")), "expiry": (r.get("expireIsoDate") or "")[:10] or None,
            "currency": r.get("currency"), "name": r.get("shortName"), "exchange": r.get("fullExchangeName"),
            "delay_min": _f(r.get("exchangeDataDelayedBy"))}
    return out


def parse_spark(payload: dict) -> dict[str, dict]:
    """{symbol: {"bars": [(date, close)], "price", "epoch", "date", "currency", "name", "exchange"}}; null closes dropped."""
    out = {}
    for r in ((payload or {}).get("spark") or {}).get("result") or []:
        x = (r.get("response") or [None])[0] or {}
        m = x.get("meta") or {}
        off = int(m.get("gmtoffset") or 0)
        closes = ((x.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        bars: dict[str, float] = {}
        for t, c in zip(x.get("timestamp") or [], closes):
            if c is not None:
                bars[yahoo._local_date(int(t), off)] = float(c)
        ts = _f(m.get("regularMarketTime"))
        if r.get("symbol"):
            out[r["symbol"]] = {"bars": sorted(bars.items()), "price": _f(m.get("regularMarketPrice")),
                                "epoch": int(ts) if ts else None, "date": yahoo._local_date(int(ts), off) if ts else None,
                                "currency": m.get("currency"), "name": m.get("shortName"),
                                "exchange": m.get("fullExchangeName"), "high": _f(m.get("regularMarketDayHigh")),
                                "low": _f(m.get("regularMarketDayLow")), "volume": _f(m.get("regularMarketVolume"))}
    return out


def _quote_batch(symbols: list[str]) -> dict[str, dict]:
    for attempt in (0, 1):
        with yahoo._session_lock:
            sess = yahoo._session.get("s")
            if attempt or not sess or time.time() - sess["at"] > yahoo.CRUMB_TTL:
                sess = yahoo._session["s"] = yahoo._new_session()
        url = f"{yahoo.BASE}/v7/finance/quote?" + urllib.parse.urlencode(
            {"symbols": ",".join(symbols), "crumb": sess["crumb"], "fields": FIELDS}, safe=",")
        try:
            return parse_quotes(net.get_json(url, yahoo.SOURCE, headers={**yahoo._headers(), "Cookie": sess["cookie"]}))
        except net.SourceError as e:
            if e.status == 401 and not attempt:
                continue
            raise
    return {}


def quotes(symbols) -> dict[str, dict]:
    """{symbol: quote} for any number of symbols (uncached; a symbol Yahoo does not know is absent)."""
    syms, out = list(dict.fromkeys(symbols)), {}
    for i in range(0, len(syms), QUOTE_BATCH):
        out.update(_quote_batch(syms[i:i + QUOTE_BATCH]))
    return out


def spark(symbols, rng: str = "1y", interval: str = "1d") -> dict[str, dict]:
    """{symbol: closes} for any number of symbols (uncached). A batch with no known symbol answers 404: skipped."""
    syms, out = list(dict.fromkeys(symbols)), {}
    for i in range(0, len(syms), SPARK_BATCH):
        url = f"{yahoo.BASE}/v7/finance/spark?" + urllib.parse.urlencode(
            {"symbols": ",".join(syms[i:i + SPARK_BATCH]), "range": rng, "interval": interval}, safe=",")
        try:
            out.update(parse_spark(net.get_json(url, yahoo.SOURCE, headers=yahoo._headers())))
        except net.SourceError as e:
            if e.status != 404:
                raise
    return out
