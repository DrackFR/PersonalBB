"""Security-id routing across markets.

  PETR4            -> Brazil (CVM / brapi / COTAHIST), handled in app.py
  AAPL.US          -> United States (SEC EDGAR + Tiingo)
  BTC-USD.CRYPTO   -> crypto (Coinbase / Binance public data)
  ANT.PERP         -> perpetual futures (Polymarket Perps, Hyperliquid; perps.py)
  SAP.DE.YF / ^N225.YF / 7203.T.YF -> any Yahoo Finance symbol (unofficial, personal use). Canonical id uses
                      yahoo.escape (^N225 -> IDX_N225.YF, EURUSD=X -> EURUSD_X.YF) so it fits the /api/ id routes.
  CDI.IDX / BRENT.CMD / USDBRL.FX (and aliases CDI, OIL, DOLAR …) -> INDEX / CMDTY / FX series (macroseries.py)

route() returns None for Brazilian ids so app.py keeps its existing path.
Each handler returns the same shapes as the Brazilian handlers, so every UI
function (DESC, CHART, FIN, DIV, DOCS/CN, W, GD) works unchanged. The macro
markets (MACRO) only have prices: FIN/DIV/DOCS refuse them with a clear message.
"""

import time
from datetime import date, timedelta

from . import macroseries, perps, store
from .net import SourceError, now_iso
from . import config
from .sources import coingecko, crypto, edgar, finnhub, polygon, tiingo, yahoo


MACRO = ("INDEX", "CMDTY", "FX")  # macroseries markets: price series only (no filings, dividends, holders)


class Route:
    def __init__(self, market: str, symbol: str, sec_id: str):
        self.market, self.symbol, self.id = market, symbol, sec_id


def route(raw: str) -> Route | None:
    s = raw.upper()
    if s.endswith(".US"):
        sym = s[:-3]
        return Route("US", sym, f"{sym}.US")
    if s.endswith(".PERP"):
        sym = s[:-5]
        return Route("PERP", sym, f"{sym}.PERP")
    if s.endswith(".YF") and len(s) > 3:
        sym = yahoo.unescape(s[:-3])  # SAP.DE.YF -> SAP.DE; ^N225.YF / IDX_N225.YF -> ^N225
        return Route("YF", sym, f"{yahoo.escape(sym)}.YF")
    if s.endswith(".CIX") and len(s) > 4:  # custom index saved in CIX (customindex.py)
        return Route("CIX", s[:-4], s)
    if s.endswith(".CRYPTO") or s.endswith(".CR"):
        pair = crypto.normalize(s.rsplit(".", 1)[0])
        return Route("CRYPTO", pair, f"{pair}.CRYPTO")
    if sid := macroseries.lookup(s):
        return Route(macroseries.market_of(sid), sid.split(".")[0], sid)
    if yahoo.is_symbol(s):  # SAP.DE, 7203.T, ^N225, EURUSD=X: Yahoo with no ".YF" typed (PETR4.SA stays B3)
        sym = yahoo.unescape(s)
        return Route("YF", sym, f"{yahoo.escape(sym)}.YF")
    return None


def is_macro(r: "Route | None") -> bool:
    return r is not None and r.market in MACRO


def not_applicable(r: Route, fn: str) -> LookupError:
    """Refusal for equity-only functions on INDEX/CMDTY/FX ids."""
    kind = {"INDEX": "índices", "CMDTY": "commodities", "FX": "câmbio", "CIX": "índices customizados"}[r.market]
    return LookupError(f"{fn} não se aplica a {kind} ({r.id}) — use CHART, DES, CORR, BETA ou TRA")


YF_CLASS = {"EQUITY": "EQ", "ETF": "ETF", "MUTUALFUND": "FUND", "INDEX": "INDEX", "CURRENCY": "FX", "FUTURE": "FUT",
            "CRYPTOCURRENCY": "CRYPTO"}


def _yf_security(r: Route) -> dict:
    try:
        q = yahoo.quote(r.symbol)  # chart meta, cached 15 min
    except SourceError as e:
        return {"id": f"YF:{r.symbol}", "ticker": r.id, "symbol": r.symbol, "name": None, "class": "EQ", "currency": None,
                "mic": "—", "market": "YF", "days_per_year": 252, "source": str(e), "unresolved": True}
    kind = q.get("instrument_type") or ""
    return {"id": f"YF:{r.symbol}", "ticker": r.id, "symbol": r.symbol, "name": q["name"], "class": YF_CLASS.get(kind, "EQ"),
            "instrument_type": kind, "currency": q["currency"], "mic": q.get("exchange") or "—", "market": "YF",
            "days_per_year": 365 if kind == "CRYPTOCURRENCY" else 260 if kind == "CURRENCY" else 252,
            "source": yahoo.LABEL}


def security(r: Route) -> dict:
    if r.market == "CIX":
        from . import customindex
        return customindex.security(r.symbol)
    if is_macro(r):
        return macroseries.security(r.id)
    if r.market == "PERP":
        return perps.security(r.id, r.symbol)
    if r.market == "YF":
        return _yf_security(r)
    if r.market == "US":
        row = edgar.lookup(r.symbol)
        return {"id": f"US:{r.symbol}", "ticker": r.id, "name": row["name"] if row else None, "cik": row["cik"] if row else None,
                "class": "EQ", "currency": "USD", "mic": "XNYS/XNAS", "market": "US", "days_per_year": 252,
                "source": "SEC company_tickers" if row else "não encontrado na lista da SEC (defina SEC_USER_AGENT)",
                "unresolved": row is None}
    base, quote = r.symbol.split("-")
    return {"id": f"CRYPTO:{r.symbol}", "ticker": r.id, "name": f"{crypto.NAMES.get(base, base)} / {quote}", "class": "CRYPTO",
            "currency": quote, "mic": "—", "market": "CRYPTO", "days_per_year": 365, "source": "exchange public data"}


def _bars(sec_id: str) -> list[dict]:
    rows = store.rows("SELECT date, open, high, low, close, volume, source, ingested_at FROM price_bar WHERE ticker=? "
                      "ORDER BY date", (sec_id,))
    merged = {}
    for r in rows:
        merged[r["date"]] = r
    return [merged[d] for d in sorted(merged)]


US_FALLBACK_TTL = 6 * 3600


def _us_fallback(r: Route, errors: list) -> None:
    """Daily bars for a .US id when Tiingo has no key or failed: Polygon (when POLYGON_API_KEY is set), then Yahoo.
    Raw (as-traded) bars go to price_bar and splits/dividends to tiingo_extra (div_cash/split_factor only, never
    overwriting Tiingo's adj_close), so the US code below — split_adj, DIV, FIN's split restatement — is unchanged."""
    stamp = store.kv_get(f"usfb:{r.id}")
    if stamp and time.time() - float(stamp) < US_FALLBACK_TTL:
        return
    last = store.one("SELECT MAX(date) AS d FROM price_bar WHERE ticker=?", (r.id,))["d"]
    since = date.fromisoformat(last) - timedelta(days=7) if last else date.today() - timedelta(days=365 * 10)
    bars, divs, splits, src = None, [], [], None
    if config.POLYGON_API_KEY:
        try:
            bars, src = polygon.daily(r.symbol, since), polygon.LABEL
        except SourceError as e:
            errors.append(str(e))
        if bars:  # 3 requests per symbol in all; corporate actions are optional (free plan: 5 requests/min)
            try:
                splits = polygon.splits(r.symbol)
                divs = [(d["ex_date"], d["amount"]) for d in polygon.dividends(r.symbol)]
            except SourceError as e:
                errors.append(str(e))
    if not bars:
        try:
            h = yahoo.unadjust(yahoo.history(r.symbol, since))
        except SourceError as e:
            errors.append(str(e))
            return
        bars, divs, splits, src = [b[:6] for b in h["bars"]], h["dividends"], h["splits"], yahoo.LABEL
    ingested = now_iso()
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     [(r.id, d, o, hi, lo, c, v, None, None, src, ingested) for d, o, hi, lo, c, v in bars if c is not None])
    conn.execute("CREATE TABLE IF NOT EXISTS tiingo_extra (ticker TEXT, date TEXT, adj_close REAL, div_cash REAL, "
                 "split_factor REAL, PRIMARY KEY (ticker, date))")
    actions: dict[str, list] = {}
    for d, amt in divs:
        actions.setdefault(d, [None, None])[0] = amt
    for d, f in splits:
        actions.setdefault(d, [None, None])[1] = f
    conn.executemany("INSERT INTO tiingo_extra (ticker, date, div_cash, split_factor) VALUES (?,?,?,?) "
                     "ON CONFLICT(ticker, date) DO UPDATE SET div_cash=coalesce(excluded.div_cash, div_cash), "
                     "split_factor=coalesce(excluded.split_factor, split_factor)",
                     [(r.id, d, a, f) for d, (a, f) in actions.items()])
    conn.commit()
    store.kv_set(f"usfb:{r.id}", str(time.time()))


def _yf_prices(r: Route, years: int | None, errors: list, stale: list | None = None) -> tuple[list, list]:
    """Bars and dividends of a .YF id straight from yahoo.history (kv-cached: 6 h window + 15 min latest sessions).
    Yahoo's close and dividend amounts are split-adjusted, so no split_adj is needed; adj_close also includes
    dividends."""
    try:
        h = yahoo.history(r.symbol, date.today() - timedelta(days=round(365.25 * (years or 10))))
    except SourceError as e:
        errors.append(str(e))
        return [], []
    if h["stale"]:
        errors.append(f"{yahoo.LABEL}: falha ao atualizar — dados em cache de {h['ingested_at']} / {yahoo.LABEL}: refresh failed — cached data from {h['ingested_at']}")
        if stale is not None:  # structured flag (C08): meta.prices reads stale_reason before any error text
            stale.append(errors[-1])
    bars = [{"date": d, "open": o, "high": hi, "low": lo, "close": c, "volume": v, "source": h["source"],
             "ingested_at": h["ingested_at"], "adj_close": a} for d, o, hi, lo, c, v, a in h["bars"]]
    divs = [{"ex_date": d, "pay_date": "", "approved": "", "rate": amt, "label": "CASH", "related": "", "isin": None}
            for d, amt in sorted(h["dividends"], reverse=True)]
    return bars, divs


def prices(r: Route, years: int | None = None) -> dict:
    if r.market == "CIX":
        from . import customindex
        return customindex.prices(r.symbol, years)
    if is_macro(r):
        return macroseries.prices(r.id, years)
    sec = security(r)
    errors = []
    if r.market == "YF":
        stale: list[str] = []
        bars, divs = _yf_prices(r, years, errors, stale)
        return {"security": sec, "bars": bars, "sources": sorted({b["source"] for b in bars}), "dividends": divs,
                "errors": errors, "ingested_at": max((b["ingested_at"] for b in bars), default=None),
                "stale_reason": stale[0] if stale else None}
    if r.market == "US":
        try:
            tiingo.refresh(r.symbol, r.id)
        except SourceError as e:
            errors.append(str(e))
            _us_fallback(r, errors)
        bars = _bars(r.id)
        extra = tiingo.extras(r.id)
        bars = [{**b, "adj_close": (extra.get(b["date"]) or {}).get("adj_close") or b["close"]} for b in bars]
        # split_adj: product of the splits after the bar (close / split_adj = close in today's shares)
        splits = sorted((d, e["split_factor"]) for d, e in extra.items() if e.get("split_factor") and abs(e["split_factor"] - 1) > 1e-9)
        if splits:
            for b in bars:
                f = 1.0
                for d, k in splits:
                    if d > b["date"]:
                        f *= k
                if f != 1.0:
                    b["split_adj"] = f
        if config.FINNHUB_API_KEY:
            try:
                q = finnhub.quote(r.symbol)
                if q["price"] and (not bars or q["date"] > bars[-1]["date"]):
                    bars.append({"date": q["date"], "open": q["open"], "high": q["high"], "low": q["low"], "close": q["price"],
                                 "volume": None, "source": "Finnhub (ao vivo)", "ingested_at": q["ingested_at"], "adj_close": q["price"]})
            except SourceError as e:
                errors.append(str(e))
        divs = [{"ex_date": d, "pay_date": "", "approved": "", "rate": e["div_cash"], "label": "CASH", "related": "", "isin": None}
                for d, e in sorted(extra.items(), reverse=True) if e.get("div_cash")]
    elif r.market == "PERP":
        errors += perps.refresh(r.id, r.symbol)
        bars = [{**b, "adj_close": b["close"]} for b in _bars(r.id)]
        divs = []
    else:
        from . import brapifirst

        def exchange():
            try:
                crypto.refresh(r.id, r.symbol)
            except SourceError as e:
                errors.append(str(e))
            return {"bars": [{**b, "adj_close": b["close"]} for b in _bars(r.id)]}

        result = brapifirst.prefer(lambda: {"bars": crypto.brapi_bars(r.symbol, years or 3)}, exchange,
                                   what=r.symbol, usable=lambda out: bool(out["bars"]))
        bars = result.pop("bars")
        return {"security": sec, "dividends": [], "errors": errors, "bars": bars,
                "sources": sorted({b["source"] for b in bars}),
                "ingested_at": max((b["ingested_at"] for b in bars), default=None), **result}
    return {"security": sec, "bars": bars, "sources": sorted({b["source"] for b in bars}), "dividends": divs,
            "errors": errors, "ingested_at": max((b["ingested_at"] for b in bars), default=None)}


def security_view(r: Route) -> dict:
    """Payload of /api/security for non-Brazilian ids."""
    sec = security(r)
    out = {"security": sec, "company": None, "quote": None, "quote_error": None}
    if is_macro(r) and sec.get("unresolved"):
        out["quote_error"] = sec["source"]
        return out
    if r.market == "US" and sec.get("cik"):
        try:
            p = edgar.profile(sec["cik"])
            out["company"] = {"name": p["name"], "sector": p["sector"], "situation": ", ".join(p["exchanges"] or []),
                              "registered": None, "category": p["category"], "control": f"CIK {p['cik']}",
                              "city": p["city"], "uf": p["uf"], "cnpj": p.get("ein")}
        except SourceError as e:
            out["quote_error"] = str(e)
    if r.market == "US" and config.FINNHUB_API_KEY:
        try:
            prof = finnhub.profile(r.symbol)
            if prof:
                out["company"] = {**(out["company"] or {}), "name": prof.get("name") or (out["company"] or {}).get("name"),
                                  "industry": prof.get("finnhubIndustry"), "country": prof.get("country"),
                                  "ipo": prof.get("ipo"), "weburl": prof.get("weburl"), "logo": prof.get("logo")}
                if prof.get("marketCapitalization"):
                    out["market_cap"] = prof["marketCapitalization"] * 1e6
            out["metrics"] = finnhub.metrics(r.symbol)
            out["consensus"] = (finnhub.recommendations(r.symbol) or [None])[0]
        except SourceError as e:
            out["extra_error"] = str(e)
    if r.market == "PERP":
        try:
            out["perp"] = perps.live(r.symbol)
        except (SourceError, LookupError) as e:
            out["extra_error"] = str(e)
    if r.market == "CRYPTO":
        try:
            out["coin"] = coingecko.profile(r.symbol.split("-")[0], r.symbol.split("-")[1] if r.symbol.split("-")[1] in ("USD", "EUR", "BRL", "GBP") else "usd")
            out["attribution"] = coingecko.ATTRIBUTION
        except SourceError as e:
            out["extra_error"] = str(e)
    try:
        p = prices(r)
        b = [x for x in p["bars"] if x["close"] is not None]
        if b:
            last, prev = b[-1], (b[-2] if len(b) > 1 else None)
            year = b[-sec["days_per_year"]:]
            out["quote"] = {"price": last["close"], "time": last["date"], "volume": last["volume"], "market_cap": out.get("market_cap") or (out.get("coin") or {}).get("mcap"),
                            "unit": sec.get("unit"),
                            "change_pct": (last["close"] / prev["close"] - 1) * 100 if prev else None,
                            "high52": max(x["high"] or x["close"] for x in year), "low52": min(x["low"] or x["close"] for x in year),
                            "source": last["source"], "ingested_at": last["ingested_at"], "currency": sec["currency"]}
        lv = out.get("perp")
        if r.market == "PERP" and lv and lv.get("mark") is not None and out.get("quote"):
            # the contract's mark price now (the daily bar closes at 00:00 UTC); change over 24 h, as the venue shows it
            out["quote"].update({"price": lv["mark"], "change_pct": lv["change24_pct"], "source": lv["venue"], "time": now_iso()[:16]})
        if r.market == "CRYPTO":
            spot = crypto.quote(r.symbol, lambda: out['quote'] or {'price': None})
            out.update({key: spot[key] for key in ("source_used", "brapi_error") if key in spot})
            if spot.get("price"):
                out["quote"] = {**(out["quote"] or {}), **spot, "currency": sec["currency"]}
        if p["errors"] and not b and not out["quote"]:
            out["quote_error"] = p["errors"][0]
        if is_macro(r):
            out["notes"], out["errors"] = p.get("notes") or [], p["errors"]
    except SourceError as e:
        out["quote_error"] = str(e)
    except LookupError as e:  # GOLD / IBOV without a brapi token: DES still renders, with the reason
        if not is_macro(r):
            raise
        out["quote_error"] = str(e)
    return out


def fin(r: Route, q: dict) -> dict:
    sec = security(r)
    if is_macro(r) or r.market == "CIX":
        raise not_applicable(r, "FIN")
    if r.market == "YF":
        raise LookupError(f"FIN não disponível para {r.id} (Yahoo Finance: só preços e proventos) / FIN not available for {r.id} (Yahoo Finance: only prices and dividends)")
    if r.market != "US":
        raise LookupError("FIN não se aplica a perpétuos (sem demonstrações) / FIN does not apply to perpetuals (no statements)"
                          if r.market == "PERP" else "FIN não se aplica a cripto / FIN does not apply to crypto")
    if not sec.get("cik"):
        raise LookupError(f"{r.symbol}: CIK não encontrado (defina SEC_USER_AGENT em SOURCES) / {r.symbol}: CIK not found (set SEC_USER_AGENT in SOURCES)")
    stmt = (q.get("stmt") or "DRE").upper()
    if stmt not in edgar.CONCEPTS:
        raise ValueError(f"statement must be one of {tuple(edgar.CONCEPTS)}")
    doc = (q.get("doc") or "DFP").upper()
    # The year buttons mean the company's fiscal year (NVIDIA's FY2027 ends in January 2027); none = latest.
    year = int(q["year"]) if q.get("year") else None
    # Split dates from Tiingo's daily history restate older EPS and share counts (empty without a Tiingo key).
    if not tiingo.extras(r.id):
        try:
            prices(r)
        except Exception:
            pass
    splits = sorted((d, e["split_factor"]) for d, e in tiingo.extras(r.id).items() if e.get("split_factor") and abs(e["split_factor"] - 1) > 1e-9)
    periods = max(1, min(24, int(q.get("n") or (6 if doc == "ITR" else 5))))  # Key Stats asks n + 4 quarters
    res = edgar.statement(sec["cik"], stmt, quarterly=doc == "ITR", periods=periods, last_fy=year, splits=splits)
    return {"security": sec, "doc": "10-Q" if doc == "ITR" else "10-K", "stmt": stmt, "year": year, **res}


def docs(r: Route) -> dict:
    if is_macro(r) or r.market == "CIX":
        raise not_applicable(r, "DOCS/CN")
    sec = security(r)
    if r.market != "US" or not sec.get("cik"):
        return {"security": sec, "items": [], "meta": {"source": "—"}}
    res = edgar.filings(sec["cik"])
    items = [{**f, "src": "SEC"} for f in res["items"]]
    if config.FINNHUB_API_KEY:
        try:
            items += [{"delivered": n["delivered"], "time": n["time"], "category": n["source"], "subject": n["headline"],
                       "link": n["link"], "alert": False, "src": "Finnhub"} for n in finnhub.company_news(r.symbol)]
        except SourceError:
            pass
    else:  # keyless: Yahoo Finance's public per-symbol headlines
        try:
            from . import newspages
            items += newspages.company_items(f"{r.symbol}.US")
        except SourceError:
            pass
    items.sort(key=lambda x: (x.get("time") or x["delivered"]), reverse=True)
    return {"security": sec, "items": items, "meta": res["meta"]}


def div(r: Route) -> dict:
    if is_macro(r) or r.market == "CIX":
        raise not_applicable(r, "DIV")
    p = prices(r)
    if r.market == "US":
        source = " + ".join(s for s in p["sources"] if "Finnhub" not in s) or "Tiingo"
    else:
        source = yahoo.LABEL if r.market == "YF" else "—"
    return {"security": p["security"], "items": p["dividends"], "source": source, "ingested_at": p["ingested_at"]}


def _yahoo_hit(x: dict) -> dict:
    """A Yahoo search result as the user would type it: SAP.DE / ^N225 / EURUSD=X open from Yahoo as they are,
    PETR4.SA becomes the native B3 ticker, a suffix-less US listing becomes AAPL.US, anything else keeps .YF."""
    sym = (x.get("symbol") or "").upper()
    name = x.get("shortname") or sym
    if b3 := yahoo.b3_of(sym):
        return {"ticker": b3, "name": name}
    if yahoo.is_symbol(sym):
        return {"ticker": sym, "name": name, "market": yahoo.exchange_of(sym), "yahoo": True}
    if "." not in sym and "=" not in sym and not sym.startswith("^"):
        return {"ticker": f"{sym}.US", "name": name}
    return {"ticker": f"{yahoo.escape(sym)}.YF", "name": name, "market": x.get("exchange_name") or x.get("exchange"), "yahoo": True}


def search(term: str) -> list[dict]:
    items = macroseries.search(term) + crypto.search(term) + perps.search(term)
    try:
        items += [{"ticker": f"{x['ticker']}.US", "name": x["name"]} for x in edgar.search(term)]
    except Exception:
        pass
    if len(term) >= 3:  # one Yahoo request per new term (cached a day); [] when Yahoo refuses
        items += [_yahoo_hit(x) for x in yahoo.search(term, 6)]
    return items
