"""brapi.dev quotes, daily history and dividends (token optional).

Without a token only brapi's public test tickers work (PETR4, VALE3, ITUB4,
MGLU3) and history is limited to ~3 months; COTAHIST imports cover the rest.
With a paid token (BRAPI_TOKEN) longer ranges are accepted: brapi's OpenAPI
spec lists range = 1d 2d 5d 7d 1mo 3mo 6mo 1y 2y 5y 10y ytd max, and the plan
decides which of them work (Pro: 10+ years). A range outside the plan comes
back from brapi as an HTTP error, which surfaces as SourceError.
"""

import json
import math
import time
import urllib.parse

from .. import config, store
from ..net import get_json, now_iso

SOURCE = "brapi"
TTL = 15 * 60
LONG_TTL = 6 * 3600  # long histories change by one bar a day; no need to refetch every 15 min

DEFAULT_RANGE = "3mo"
# Documented `range` values for /api/quote/{tickers} (brapi OpenAPI, v1 quote).
RANGES = ("1d", "2d", "5d", "7d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max")
FREE_RANGES = ("1d", "2d", "5d", "7d", "1mo", "3mo")


def check_range(range_: str) -> str:
    """Validate a history range; ranges beyond 3 months need a token."""
    r = (range_ or DEFAULT_RANGE).lower()
    if r not in RANGES:
        raise ValueError(f"range deve ser um de {', '.join(RANGES)}")
    if r not in FREE_RANGES and not config.BRAPI_TOKEN:
        raise LookupError(f"range {r} exige token brapi (defina BRAPI_TOKEN); sem token o limite é {DEFAULT_RANGE}")
    return r


# brapi's stockDividends list also carries mergers (INCORPORACAO), receipt redemptions (RESG TOTAL RV) and the like,
# with factors that are not share-count changes (BRAV3 "80.5", HBSA3 "100"). Only these restate prices and proceeds.
SHARE_EVENTS = ("DESDOBRAMENTO", "GRUPAMENTO", "BONIFICACAO")


def share_events(events: list[dict]) -> list[tuple[str, float]]:
    """(last cum date, factor = new shares per old share) of the splits, reverse splits and bonus issues."""
    import unicodedata
    def norm(s):
        return "".join(c for c in unicodedata.normalize("NFD", (s or "").upper()) if not unicodedata.combining(c))
    return [(e["date"], float(e["factor"])) for e in events
            if e.get("date") and e.get("factor") and norm(e.get("label")).startswith(SHARE_EVENTS)]


def restate_dividends(divs: list[dict], events: list[dict]) -> list[dict]:
    """Cash proceeds in current-share units, like brapi's closes. brapi quotes cashDividends as declared (per share
    at the time) but restates its price history for every later split, reverse split or bonus; each amount is
    divided by the factors (new shares per old share) of the events whose last cum date is on or after its own.
    The declared amount stays in rate_declared."""
    evs = share_events(events)
    out = []
    for d in divs:
        f = math.prod(k for dt, k in evs if dt >= d["ex_date"]) if d.get("ex_date") and d.get("rate") else 1.0
        out.append({**d, "rate": d["rate"] / f, "rate_declared": d["rate"], "share_factor": f} if f and abs(f - 1) > 1e-9 else d)
    return out


def quote(ticker: str, range_: str | None = None) -> dict:
    """Quote + daily bars (upserted into price_bar) + cash dividends.

    range_=None keeps the historical 3mo behaviour for existing callers.
    """
    range_ = check_range(range_ or DEFAULT_RANGE)
    ttl = TTL if range_ in FREE_RANGES else LONG_TTL
    cache_key = f"brapi:{ticker}:{range_}:v3"  # v3: dividends restated by share events only (not mergers)
    cached = store.kv_get(cache_key)
    if cached:
        c = json.loads(cached)
        from ..monitorflags import closing_refresh_due  # lazy: monitorflags imports futures
        if time.time() - c["epoch"] < ttl and not (ttl == TTL and closing_refresh_due(c["epoch"])):
            return c["data"]
    params = {"range": range_, "interval": "1d", "dividends": "true"}
    if config.BRAPI_TOKEN:
        params["token"] = config.BRAPI_TOKEN  # never logged: SourceError messages carry no URL
    url = f"https://brapi.dev/api/quote/{urllib.parse.quote(ticker)}?{urllib.parse.urlencode(params)}"
    try:
        payload = get_json(url, SOURCE)
    except Exception:
        if cached:
            return {**json.loads(cached)["data"], "stale": True}
        raise
    res = (payload.get("results") or [{}])[0]
    ingested = now_iso()
    bars = []
    for b in res.get("historicalDataPrice") or []:
        d = time.strftime("%Y-%m-%d", time.gmtime(b["date"]))
        bars.append({"date": d, "open": b.get("open"), "high": b.get("high"), "low": b.get("low"),
                     "close": b.get("close"), "volume": b.get("volume")})
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     [(ticker, b["date"], b["open"], b["high"], b["low"], b["close"], b["volume"], None, None,
                       SOURCE, ingested) for b in bars if b["close"] is not None])
    conn.commit()
    divs = [
        {"ex_date": (d.get("lastDatePrior") or "")[:10], "pay_date": (d.get("paymentDate") or "")[:10],
         "approved": (d.get("approvedOn") or "")[:10], "rate": d.get("rate"), "label": d.get("label"),
         "related": d.get("relatedTo"), "isin": d.get("isinCode")}
        for d in ((res.get("dividendsData") or {}).get("cashDividends") or [])
    ]
    events = [{"date": (e.get("lastDatePrior") or "")[:10], "factor": e.get("factor"), "label": e.get("label")}
              for e in ((res.get("dividendsData") or {}).get("stockDividends") or [])]
    divs = restate_dividends(divs, events)
    data = {
        "ticker": ticker, "name": res.get("longName") or res.get("shortName"), "currency": res.get("currency"),
        "price": res.get("regularMarketPrice"), "change_pct": res.get("regularMarketChangePercent"),
        "time": res.get("regularMarketTime"), "volume": res.get("regularMarketVolume"),
        "market_cap": res.get("marketCap"), "high52": res.get("fiftyTwoWeekHigh"), "low52": res.get("fiftyTwoWeekLow"),
        "dividends": divs, "share_events": events, "bars": len(bars), "range": res.get("usedRange") or range_,
        "source": SOURCE, "ingested_at": ingested,
    }
    store.kv_set(cache_key, json.dumps({"epoch": time.time(), "data": data}))
    return data


def history(ticker: str, range_: str = "max") -> dict:
    """Long daily history (paid token). Bars land in price_bar like quote()."""
    return quote(ticker, range_)
