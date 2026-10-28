"""HTTP handlers for BETA, CORR and corporate events (splits/bonuses).

Prices come through app.h_prices (imported lazily: app imports this module),
so every market and source works the same way as CHART. Benchmarks: Ibovespa
(brapi ^BVSP) for Brazil, SPY for the US, BTC for crypto.
"""

import json
import time
import urllib.parse

from . import config, markets, store
from .net import SourceError, get_json, now_iso
from .stats import FREQS, PERIODS, aligned_returns, corr_matrix, regress, since_for

INDEX_NAMES = {"^BVSP": "Ibovespa", "^IFIX": "IFIX"}


def default_bench(ticker: str) -> str:
    r = markets.route(ticker)
    return "^BVSP" if r is None else "SPY.US" if r.market == "US" else "BTC-USD.CRYPTO"


def closes(ticker: str) -> tuple[dict[str, float], str]:
    """{date: adjusted close} and a source label for any security id or a brapi index (^BVSP)."""
    t = ticker.upper()
    if t.startswith("^"):
        if not config.BRAPI_TOKEN:
            raise SourceError("brapi", "índices (^BVSP) exigem token brapi")
        stamp = store.kv_get(f"index:{t}")
        if not stamp or time.time() - float(stamp) > 6 * 3600:
            params = urllib.parse.urlencode({"range": "max", "interval": "1d", "token": config.BRAPI_TOKEN})
            res = (get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(t)}?{params}", "brapi").get("results") or [{}])[0]
            ing = now_iso()
            conn = store.db()
            conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
                (t, time.strftime("%Y-%m-%d", time.gmtime(b["date"])), b.get("open"), b.get("high"), b.get("low"), b.get("close"),
                 b.get("volume"), None, None, "brapi", ing) for b in res.get("historicalDataPrice") or [] if b.get("close") is not None])
            conn.commit()
            store.kv_set(f"index:{t}", str(time.time()))
        rows = store.rows("SELECT date, close FROM price_bar WHERE ticker=? ORDER BY date", (t,))
        return {r["date"]: r["close"] for r in rows}, "brapi"
    from .app import h_prices  # lazy: app imports this module
    d = h_prices({}, t)
    return {b["date"]: (b.get("adj_close") or b["close"]) for b in d["bars"] if b.get("close")}, " + ".join(d["sources"])


def label(ticker: str) -> str:
    return INDEX_NAMES.get(ticker.upper(), ticker.upper())


def h_beta(q, ticker):
    bench = (q.get("bench") or default_bench(ticker)).upper()
    period = (q.get("period") or "2Y").upper()
    freq = (q.get("freq") or "W").upper()
    if period not in PERIODS or freq not in FREQS:
        raise ValueError(f"period ∈ {list(PERIODS)}, freq ∈ {list(FREQS)}")
    sec, src_a = closes(ticker)
    ben, src_b = closes(bench)
    xy = aligned_returns(sec, ben, freq, since_for(period))
    stats = regress(xy, FREQS[freq])
    return {"ticker": ticker.upper(), "bench": bench, "bench_label": label(bench), "period": period, "freq": freq, **stats,
            "points": [{"date": d, "x": x, "y": y} for d, x, y in xy], "sources": [src_a, src_b]}


def h_corr(q):
    tickers = [t.strip().upper() for t in (q.get("tickers") or "").replace(" ", ",").split(",") if t.strip()][:20]
    if len(tickers) < 2:
        raise ValueError("informe pelo menos 2 tickers")
    period = (q.get("period") or "1Y").upper()
    freq = (q.get("freq") or "D").upper()
    series, errors = {}, {}
    for t in tickers:
        try:
            series[t] = closes(t)[0]
        except Exception as e:
            errors[t] = str(e)
    res = corr_matrix(series, freq, since_for(period))
    return {**res, "labels": [label(n) for n in res["names"]], "period": period, "freq": freq, "errors": errors}


def h_events(q, ticker):
    """Splits, reverse splits and bonus shares (brapi stockDividends for Brazil, Tiingo splitFactor for the US)."""
    r = markets.route(ticker)
    if r is not None:
        if r.market != "US":
            return {"items": [], "source": "—"}
        from .sources import tiingo
        markets.prices(r)  # refresh Tiingo history (and its splitFactor column)
        items = [{"date": d, "label": "DESDOBRAMENTO" if e["split_factor"] > 1 else "GRUPAMENTO", "factor": e["split_factor"],
                  "text": f"{e['split_factor']:g} para 1"} for d, e in sorted(tiingo.extras(r.id).items(), reverse=True)
                 if e.get("split_factor") and abs(e["split_factor"] - 1) > 1e-9]
        return {"items": items, "source": "Tiingo"}
    key = f"events:{ticker.upper()}"
    cached = store.kv_get(key)
    if cached and time.time() - json.loads(cached)["epoch"] < 12 * 3600:
        return json.loads(cached)["data"]
    params = {"range": "1d", "interval": "1d", "dividends": "true"}
    if config.BRAPI_TOKEN:
        params["token"] = config.BRAPI_TOKEN
    res = (get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(ticker.upper())}?{urllib.parse.urlencode(params)}", "brapi")
           .get("results") or [{}])[0]
    items = [{"date": (s.get("lastDatePrior") or "")[:10], "approved": (s.get("approvedOn") or "")[:10], "label": s.get("label"),
              "factor": s.get("factor"), "text": s.get("completeFactor"), "isin": s.get("isinCode")}
             for s in ((res.get("dividendsData") or {}).get("stockDividends") or [])]
    data = {"items": sorted(items, key=lambda x: x["date"], reverse=True), "source": "brapi"}
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}))
    return data


ROUTES_GET = [
    (r"^/api/beta/([A-Za-z0-9.\-^]+)$", h_beta),
    (r"^/api/corr$", h_corr),
    (r"^/api/events/([A-Za-z0-9.\-]+)$", h_events),
]
