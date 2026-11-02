"""Local HTTP API (stdlib only). Binds to loopback; the UI talks to /api/*."""

import json
import os
import re
import threading
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, bonds, comps, config, connectors, estimates, fixtures, intraday, ledger, markets, newsfeed, ratios, notebook, screen, store, vintages
from .calendar_br import add_business_days
from .net import SourceError, now_iso, raw_cache_usage
from .sources import bcb, brapi, coingecko, cotahist, cvm, finnhub, fred, ipe_feed

# The app (1420), parallel dev/test UIs of other sessions (1421-1425, loopback only) and the Tauri shell.
ALLOWED_ORIGINS = {f"http://{h}:{p}" for h in ("127.0.0.1", "localhost") for p in range(1420, 1426)} | {
    "http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"}

_warm = {"tickers": "pending", "error": None}


def _warm_universe():
    if config.MODE == "fixtures":
        _warm["tickers"] = "fixtures"
        return
    try:
        cvm.load_tickers()
        _warm["tickers"] = "ready"
    except Exception as e:
        _warm.update(tickers="error", error=str(e))


# ------------------------------------------------------------------ helpers

def resolve(ticker: str) -> dict:
    t = ticker.upper()
    if t == fixtures.TICKER:
        return dict(fixtures.SECURITY)
    sec = store.one("SELECT * FROM security WHERE ticker=?", (t,))
    if not sec and _warm["tickers"] == "pending":
        _warm_universe()
        sec = store.one("SELECT * FROM security WHERE ticker=?", (t,))
    if not sec:
        return {"id": f"BR:{t}", "ticker": t, "name": None, "cd_cvm": None, "class": "EQ", "currency": "BRL",
                "mic": "BVMF", "source": "não encontrado no cadastro CVM", "unresolved": True}
    return sec


def _need_cvm(sec: dict):
    if not sec.get("cd_cvm"):
        raise LookupError(f"{sec['ticker']} sem código CVM (não é companhia aberta brasileira ou cadastro indisponível)")


def adjusted(bars: list[dict], divs: list[dict]) -> list[dict]:
    """Back-adjust closes for cash proceeds: factor (1 - D/P) applied to dates <= last date with rights."""
    by_date = {b["date"]: b for b in bars}
    factors = []
    for d in divs:
        last_cum = d.get("ex_date")
        if not last_cum or not d.get("rate") or last_cum not in by_date:
            continue
        p = by_date[last_cum]["close"]
        if p:
            factors.append((last_cum, 1 - d["rate"] / p))
    out = []
    for b in bars:
        f = 1.0
        for dt, fac in factors:
            if b["date"] <= dt:
                f *= fac
        out.append({**b, "adj_close": round(b["close"] * f, 4) if b["close"] is not None else None})
    return out


# ------------------------------------------------------------------ handlers

def h_health(q):
    # "login": whether this worker enforces sign-in; the installed shell never reuses one that doesn't.
    return {"ok": True, "app": "personalbb", "version": __version__, "login": license.required(), "mode": config.MODE,
            "time": now_iso(), "universe": _warm,
            "keys": {c["id"]: c["key_origin"] is not None for c in connectors.status() if c["secret"]}}


def h_status(q):
    return {"mode": config.MODE, "data_dir": str(config.DATA_DIR), "state_dir": str(config.STATE_DIR),
            "raw_cache": raw_cache_usage(), "universe": _warm,
            "counts": {t: store.one(f"SELECT COUNT(*) AS n FROM {t}")["n"]
                       for t in ("security", "company", "fundamental_fact", "price_bar", "macro_obs", "ledger_txn")}}


def h_search(q):
    from . import searchdesc  # market / kind chips and a readable one-liner per item (top-bar search dropdown)

    def enrich(rows):
        for r in rows:
            r.update({k: v for k, v in searchdesc.describe(r["ticker"], r.get("name"), r.pop("class", None)).items()
                      if v or k not in r})
        return rows

    term = (q.get("q") or "").upper().strip()
    if not term:
        return {"items": []}
    if term.isdigit():  # CVM code lookup (used when opening screen results)
        return {"items": enrich(store.rows("SELECT ticker, name, class FROM security WHERE cd_cvm=? "
                                           "ORDER BY length(ticker), ticker", (str(int(term)),)))}
    items = []
    if "." in term or "-" in term:  # explicit market suffix / crypto pair
        try:
            r = markets.route(term)
        except Exception:  # malformed term: fall through to the plain searches
            r = None
        if r:
            try:
                sec = markets.security(r) or {}
            except Exception:  # SEC list unreachable / malformed pair: still offer the id (one keystroke, no error)
                sec = {}
            return {"items": enrich([{"ticker": r.id, "name": sec.get("name"), "class": sec.get("class")}])}
    if fixtures.TICKER.startswith(term) or "DEMO" in term:
        items.append({"ticker": fixtures.TICKER, "name": fixtures.SECURITY["name"], "fixture": True})
    items += store.rows("SELECT ticker, name, class FROM security WHERE ticker LIKE ? ORDER BY length(ticker), ticker LIMIT 12",
                        (term + "%",))
    if len(items) < 8 and len(term) >= 3:
        items += store.rows("SELECT ticker, name, class FROM security WHERE upper(name) LIKE ? AND ticker NOT LIKE ? "
                            "ORDER BY ticker LIMIT 8", (f"%{term}%", term + "%"))
    if len(items) < 15 and config.MODE != "fixtures":
        items += markets.search(term)
    return {"items": enrich(items[:15]), "universe": _warm["tickers"]}


def h_security(q, ticker):
    if r := markets.route(ticker):
        return markets.security_view(r)
    sec = resolve(ticker)
    out = {"security": sec, "company": None, "quote": None, "quote_error": None}
    if sec.get("source") == fixtures.SOURCE:
        bars = fixtures.bars()
        out["company"] = fixtures.COMPANY
        out["quote"] = {"price": bars[-1]["close"], "change_pct": (bars[-1]["close"] / bars[-2]["close"] - 1) * 100,
                        "source": fixtures.SOURCE, "ingested_at": None, "time": bars[-1]["date"]}
        return out
    if sec.get("cd_cvm"):
        out["company"] = cvm.company(sec["cd_cvm"])
    try:
        out["quote"] = brapi.quote(sec["ticker"])
    except Exception as e:
        out["quote_error"] = str(e)
        last = store.one("SELECT date, close, source, ingested_at FROM price_bar WHERE ticker=? ORDER BY date DESC LIMIT 1",
                         (sec["ticker"],))
        if last:
            out["quote"] = {"price": last["close"], "time": last["date"], "source": last["source"],
                            "ingested_at": last["ingested_at"], "stale": True}
    return out


def _fin_ratios(q, ticker):
    """FIN statement "RAT": ratios computed from the same DRE/BPA/BPP columns FIN shows."""
    stmts = {s: h_fin({**q, "stmt": s, "depth": "4"}, ticker) for s in ("DRE", "BPA", "BPP")}
    dre = stmts["DRE"]
    us = markets.route(ticker) is not None
    try:
        view = h_security({}, ticker)
        mcap = view.get("market_cap") or (view.get("quote") or {}).get("market_cap")
    except Exception:
        mcap = None
    scale = 1e6 if us else (1000.0 if dre.get("escala") == "MIL" else 1.0)
    res = ratios.compute(stmts, quarterly=(q.get("doc") or "DFP").upper() == "ITR", us=us, market_cap=mcap, scale=scale)
    keep = {k: dre.get(k) for k in ("security", "doc", "year", "dt_refer", "versao", "escala", "scale_label", "moeda",
                                     "available_at", "col_meta", "multi", "restated", "meta", "fixture")}
    return {**keep, "stmt": "RAT", **res, "market_cap": mcap}


def h_fin(q, ticker):
    if (q.get("stmt") or "").upper() == "RAT":
        return _fin_ratios(q, ticker)
    if r := markets.route(ticker):
        return markets.fin(r, q)
    sec = resolve(ticker)
    doc = (q.get("doc") or "DFP").upper()
    stmt = (q.get("stmt") or "DRE").upper()
    if stmt not in cvm.STATEMENTS:
        raise ValueError(f"statement must be one of {cvm.STATEMENTS}")
    if sec.get("source") == fixtures.SOURCE:
        return {"security": sec, "doc": doc, "stmt": stmt, **fixtures.statement(stmt)}
    _need_cvm(sec)
    if q.get("view") != "filed":
        # Default: several periods side by side (quarters for ITR, fiscal years for DFP).
        last = int(q.get("year") or (date.today().year if doc == "ITR" else date.today().year - 1))
        res = cvm.periods(sec["cd_cvm"], doc, stmt, last, int(q.get("n") or (6 if doc == "ITR" else 4)),
                          int(q.get("depth") or 3))
        if not res["columns"] and "year" not in q and doc == "DFP":
            res = cvm.periods(sec["cd_cvm"], doc, stmt, last - 1, int(q.get("n") or 4), int(q.get("depth") or 3))
        return {"security": sec, "doc": doc, "stmt": stmt, "year": last, **res}
    year = int(q.get("year") or (date.today().year - 1 if doc == "DFP" else date.today().year))
    res = cvm.statement(sec["cd_cvm"], doc, stmt, year, int(q.get("depth") or 3))
    if not res["rows"] and "year" not in q:
        year -= 1
        res = cvm.statement(sec["cd_cvm"], doc, stmt, year, int(q.get("depth") or 3))
    return {"security": sec, "doc": doc, "stmt": stmt, "year": year, **res}


def _last_years(d: dict, years: int | None) -> dict:
    """?years=N (CGRID, SEAS): keep only the last N years of bars — brapi's full history can be ~1 MB of JSON.
    sources / ingested_at describe the bars actually returned."""
    if not years:
        return d
    cut = (date.today() - timedelta(days=366 * years)).isoformat()
    bars = [b for b in d["bars"] if b["date"] >= cut]
    return {**d, "bars": bars, "sources": sorted({b["source"] for b in bars}),
            "ingested_at": max((b["ingested_at"] for b in bars if b.get("ingested_at")), default=None)}


def h_prices(q, ticker):
    years = int(q["years"]) if (q.get("years") or "").isdigit() and int(q["years"]) > 0 else None
    if r := markets.route(ticker):
        # Macro ids: 'years' only trims. The series keeps its default window — and so the same base-100 origin as
        # W/DES/CHART for CDI/SELIC/IPCA — unless more history than that window is asked for.
        window = years if years and markets.is_macro(r) and years > markets.macroseries.default_years(r.id) else None
        return _last_years(markets.prices(r, window), years)
    sec = resolve(ticker)
    t = sec["ticker"]
    if sec.get("source") == fixtures.SOURCE:
        bars = fixtures.bars()
        divs = fixtures.dividends()
        return {"security": sec, "bars": adjusted(bars, divs), "sources": [fixtures.SOURCE], "dividends": divs}
    errors = []
    divs = []
    manual = store.one("SELECT MAX(date) AS d FROM price_bar WHERE ticker=? AND source=?", (t, cotahist.SOURCE))
    if config.MODE != "fixtures" and (not manual["d"] or manual["d"] < (date.today() - timedelta(days=4)).isoformat()):
        try:
            # Paid token: full daily history once (cached 6 h by brapi.quote); free: last 3 months.
            divs = brapi.quote(t, "max" if config.BRAPI_TOKEN else None).get("dividends", [])
            if config.BRAPI_TOKEN:
                brapi.quote(t, "5d")  # the 6-hour history cache would freeze today's bar; recent bars refresh every 15 min
        except Exception as e:
            errors.append(str(e))
    rows = store.rows("SELECT date, open, high, low, close, volume, source, ingested_at FROM price_bar WHERE ticker=? "
                      "ORDER BY date, CASE WHEN source=? THEN 0 ELSE 1 END", (t, cotahist.SOURCE))
    merged = {}
    for r in rows:
        merged.setdefault(r["date"], r)  # COTAHIST wins on overlapping dates
    bars = [merged[d] for d in sorted(merged)]
    return _last_years({"security": sec, "bars": adjusted(bars, divs), "sources": sorted({b["source"] for b in bars}),
                        "dividends": divs, "errors": errors,
                        "ingested_at": max((b["ingested_at"] for b in bars), default=None)}, years)


def _monitor_row(ticker: str) -> dict:
    """One monitor line: last, %1D/%1M/%YTD, volume and a 60-bar sparkline."""
    try:
        d = h_prices({}, ticker)
    except Exception as e:
        return {"ticker": ticker.upper(), "error": str(e)}
    bars = [b for b in d["bars"] if b.get("close") is not None]
    if not bars:
        return {"ticker": ticker.upper(), "name": d["security"].get("name"), "error": "sem preços",
                "errors": d.get("errors")}
    last = bars[-1]

    def ret_since(cutoff: str):
        base = next((b for b in reversed(bars) if b["date"] <= cutoff), None)
        return last["close"] / base["close"] - 1 if base and base["close"] else None

    prev = bars[-2] if len(bars) > 1 else None
    month = (date.fromisoformat(last["date"]) - timedelta(days=30)).isoformat()
    ytd = f"{last['date'][:4]}-01-01"
    ytd_base = next((b for b in reversed(bars) if b["date"] < ytd), None)
    from . import monitorflags  # W row extras (ex-dividend flag, relative volume)
    return {
        "ticker": d["security"]["ticker"], "name": d["security"].get("name"), "last": last["close"],
        "date": last["date"], "volume": last.get("volume"),
        "chg": last["close"] - prev["close"] if prev else None,
        "r1d": last["close"] / prev["close"] - 1 if prev and prev["close"] else None,
        "r1m": ret_since(month),
        "rytd": last["close"] / ytd_base["close"] - 1 if ytd_base else None,
        "spark": [b["close"] for b in bars[-60:]], "source": " + ".join(d["sources"]),
        "history_from": bars[0]["date"],
        **monitorflags.extra(d, bars),
    }


def h_monitor(q):
    tickers = [t for t in re.split(r"[,\s]+", (q.get("tickers") or "").upper()) if t]
    tickers = tickers[:60] + [t for t in tickers[60:61] if t == "IBOV.IDX"]  # W's grouped view appends its IBOV root row
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(_monitor_row, tickers))
    fields = [f for f in (q.get("fields") or "").split(",") if f]
    if fields:  # custom columns (W): fundamentals, sector, market cap… merged per ticker
        from . import monitorfields
        ext = monitorfields.extras([r["ticker"] for r in rows if not r.get("error")], fields)
        rows = [{**r, **ext.get(r["ticker"], {})} for r in rows]
    if q.get("group") == "sector":  # W's "Setor" grouping: B3 sector classification, other markets by kind
        from . import sectorgroups
        groups = sectorgroups.group_of([r["ticker"] for r in rows])
        rows = [{**r, "group": groups.get(r["ticker"])} for r in rows]
    return {"rows": rows, "time": now_iso()}


def h_news(q):
    region = (q.get("region") or "BR").upper()
    if region in ("US", "CRYPTO") and config.MODE != "fixtures":
        rows = finnhub.market_news("crypto" if region == "CRYPTO" else "general")
        return {"items": [{"delivered": n["delivered"], "time": n["time"], "company": n["related"], "ticker": n["related"] or None,
                           "category": n["source"], "subject": n["headline"], "link": n["link"], "alert": False, "src": "Finnhub"}
                          for n in rows][: int(q.get("limit") or 80)], "meta": {"source": "Finnhub"}}
    if region == "DOCS":  # CVM IPE filings of every listed company (fatos relevantes as alerts)
        if config.MODE == "fixtures":
            return {"items": [{**f, "company": fixtures.SECURITY["name"], "ticker": fixtures.TICKER,
                               "alert": f["category"] == "Fato Relevante"} for f in fixtures.filings()["items"]],
                    "meta": {"source": fixtures.SOURCE}}
        return ipe_feed.feed(int(q.get("limit") or 80))
    # BR: official releases + press headlines, filtered, tagged and grouped by story (newsfeed.py)
    return newsfeed.feed(kind=q.get("kind") or None, publisher=q.get("publisher") or None, topic=q.get("topic") or None,
                         ticker=q.get("ticker") or None, hours=int(q.get("hours") or 72), limit=int(q.get("limit") or 150))


def h_div(q, ticker):
    if r := markets.route(ticker):
        return markets.div(r)
    sec = resolve(ticker)
    if sec.get("source") == fixtures.SOURCE:
        return {"security": sec, "items": fixtures.dividends(), "source": fixtures.SOURCE}
    data = brapi.quote(sec["ticker"])
    return {"security": sec, "items": data.get("dividends", []), "source": "brapi", "ingested_at": data.get("ingested_at"),
            "stale": data.get("stale", False)}


def h_docs(q, ticker):
    if r := markets.route(ticker):
        return markets.docs(r)
    sec = resolve(ticker)
    if sec.get("source") == fixtures.SOURCE:
        return {"security": sec, **fixtures.filings()}
    _need_cvm(sec)
    year = int(q.get("year") or date.today().year)
    res = cvm.filings(sec["cd_cvm"], year)
    if not res["items"] and "year" not in q:
        year -= 1
        res = cvm.filings(sec["cd_cvm"], year)
    return {"security": sec, "year": year, **res}


def _series(sid: str, years: int):
    src, code = sid.split(":", 1)
    if config.MODE == "fixtures":
        label, unit, freq = bcb.CATALOG.get(code, (code, "", "D")) if src == "SGS" else (*fred.CATALOG.get(code, (code, "")), "D")
        return fixtures.macro(sid, label, unit, 10.0, 0.05, freq)
    if src == "SGS":
        return bcb.series(code, years)
    if src == "FRED":
        return fred.series(code, years)
    from . import ecst  # IPEA:, IMF:, PTAX:, ECB: (ECON series browser and CROSS fixings)
    return ecst.series(src, code, years)


_series = vintages.wrap(_series)  # VINT: record each fetch -> BR revision history (FRED/PTAX/ECB/daily pass through)


def h_series(q, sid):
    return _series(urllib.parse.unquote(sid).upper(), int(q.get("years") or 5))


def h_macro(q, region):
    region = region.upper()
    ids = {"BR": [f"SGS:{c}" for c in bcb.MACRO_BR], "US": [f"FRED:{c}" for c in fred.MACRO_US]}.get(region)
    if ids is None:
        raise ValueError("MACRO region must be BR or US")
    def tile(sid):
        try:
            s = _series(sid, 2)
            obs = [o for o in s["obs"] if o["value"] is not None]
            return {**{k: v for k, v in s.items() if k != "obs"},
                    "last": obs[-1] if obs else None, "prev": obs[-2] if len(obs) > 1 else None,
                    "spark": [o["value"] for o in obs[-60:]]}
        except SourceError as e:
            return {"id": sid, "label": sid, "error": str(e), "source": e.source}

    # Fetch in parallel; a small pool keeps us polite to the provider.
    with ThreadPoolExecutor(max_workers=4) as pool:
        tiles = list(pool.map(tile, ids))
    return {"region": region, "tiles": tiles}


def h_bond(q):
    kind = (q.get("kind") or "LTN").upper()
    if kind not in bonds.KINDS:
        raise ValueError(f"kind must be one of {bonds.KINDS}")
    maturity = date.fromisoformat(q["maturity"])
    settle = date.fromisoformat(q["settle"]) if q.get("settle") else add_business_days(date.today(), 1)
    vna = float(q["vna"]) if q.get("vna") else None
    # "stn" is the full Tesouro rule table, validated to the cent against published TD prices.
    method = q.get("method") or "stn"
    if q.get("price"):
        rate = bonds.yield_from_price(kind, maturity, float(q["price"]), settle, method=method)
    else:
        rate = float(q.get("rate") or 0.12)
    return bonds.price(kind, maturity, rate, settle, vna, method=method)


def h_screen(q):
    year = int(q.get("year") or date.today().year - 1)
    if config.MODE != "fixtures":
        cvm.build_screen_metrics(year)
    return screen.run(q.get("expr") or "receita > 0", year, q.get("policy") or "exclude", q.get("sort"))


def h_bars(q, ticker):
    return intraday.bars(ticker, q.get("interval") or "5m", q.get("range") or "1d")


def h_crypto_markets(q):
    vs = (q.get("vs") or "usd").lower()
    return {"vs": vs, "rows": coingecko.markets(vs, int(q.get("n") or 100)), "global": coingecko.global_stats(),
            "attribution": coingecko.ATTRIBUTION}


def h_connectors(q):
    return {"connectors": connectors.status()}


def h_ledger(q):
    return {"entries": ledger.entries(), **ledger.positions()}


ROUTES_GET = [
    (r"^/api/health$", h_health),
    (r"^/api/status$", h_status),
    (r"^/api/search$", h_search),
    (r"^/api/security/([A-Za-z0-9.\-]+)$", h_security),
    (r"^/api/fin/([A-Za-z0-9.\-]+)$", h_fin),
    (r"^/api/prices/([A-Za-z0-9.\-]+)$", h_prices),
    (r"^/api/div/([A-Za-z0-9.\-]+)$", h_div),
    (r"^/api/docs/([A-Za-z0-9.\-]+)$", h_docs),
    (r"^/api/series/([A-Za-z0-9:%_.\-]+)$", h_series),
    (r"^/api/macro/([A-Za-z]+)$", h_macro),
    (r"^/api/bond$", h_bond),
    (r"^/api/screen$", h_screen),
    (r"^/api/ledger$", h_ledger),
    (r"^/api/monitor$", h_monitor),
    (r"^/api/news$", h_news),
    (r"^/api/connectors$", h_connectors),
    (r"^/api/crypto/markets$", h_crypto_markets),
    (r"^/api/bars/([A-Za-z0-9.\-]+)$", h_bars),
]
# Feature modules contribute their own routes (POST handlers take the decoded JSON body).
ROUTES_GET += comps.ROUTES_GET + estimates.ROUTES_GET + notebook.ROUTES_GET
from . import fii, funds, futures, insiders, options, tesouro  # noqa: E402  (brapi Pro data)
ROUTES_GET += (options.ROUTES_GET + futures.ROUTES_GET + fii.ROUTES_GET + funds.ROUTES_GET + insiders.ROUTES_GET
               + tesouro.ROUTES_GET)
from . import stats_api  # noqa: E402  (BETA, CORR, corporate events; imports app lazily)
ROUTES_GET += stats_api.ROUTES_GET
from . import drawings  # noqa: E402  (chart drawings per security)
ROUTES_GET += drawings.ROUTES_GET
from . import performance  # noqa: E402  (TWR + benchmarks from the ledger)
ROUTES_GET += performance.ROUTES_GET
from . import calc, curves, econcal, ecst, focus, fx  # noqa: E402  (CROSS, FOCUS, ECON, CAL, CURVE/YIELDS, CALC)
ROUTES_GET += fx.ROUTES_GET + focus.ROUTES_GET + ecst.ROUTES_GET + econcal.ROUTES_GET + curves.ROUTES_GET + calc.ROUTES_GET
from . import curveanalytics  # noqa: E402  (CURVE BR analytics: Regime / Risco / PU / Modelo)
ROUTES_GET += curveanalytics.ROUTES_GET
from . import totalreturn  # noqa: E402  (TRA: price vs total return, any market)
ROUTES_GET += totalreturn.ROUTES_GET
from . import fields  # noqa: E402  (FLDS data dictionary)
ROUTES_GET += fields.ROUTES_GET
from . import docviewer  # noqa: E402  (document viewer: filings as filed, by SHA-256)
ROUTES_GET += docviewer.ROUTES_GET
from . import movers, worldmarkets  # noqa: E402  (MOST movers, WEI world markets)
ROUTES_GET += movers.ROUTES_GET + worldmarkets.ROUTES_GET
from . import monitorfields  # noqa: E402  (W custom columns catalogue)
ROUTES_GET += monitorfields.ROUTES_GET
from . import attribution, risk  # noqa: E402  (RISK: VaR/ES/stress; ATTR: Brinson–Fachler vs Ibovespa)
ROUTES_GET += risk.ROUTES_GET + attribution.ROUTES_GET
from . import alerts  # noqa: E402  (ALRT: CVM IPE / SEC filing alerts for the W lists)
ROUTES_GET += alerts.ROUTES_GET
from . import holders, members, wacc  # noqa: E402  (HDS shareholders, MEMB index members, WACC)
ROUTES_GET += holders.ROUTES_GET + members.ROUTES_GET + wacc.ROUTES_GET
from . import gmm, marketmap, weather  # noqa: E402  (GMM macro movers, MMAP market map, CLOCK weather)
ROUTES_GET += gmm.ROUTES_GET + marketmap.ROUTES_GET + weather.ROUTES_GET
from . import markethours  # noqa: E402  (B3 / NYSE open-closed state for the status bar)
ROUTES_GET += markethours.ROUTES_GET
ROUTES_POST =estimates.ROUTES_POST + notebook.ROUTES_POST + [
    (r"^/api/news/poll$", lambda body: newsfeed.poll(force=True)),
    (r"^/api/news/sources/([a-z0-9_]+)$", lambda body, sid: newsfeed.set_enabled(sid, bool(body.get("enabled", True)))),
    (r"^/api/connectors/([a-z0-9]+)/key$", lambda body, cid: connectors.set_key(cid, body.get("value", ""), body.get("secret"))),
    (r"^/api/connectors/([a-z0-9]+)/test$", lambda body, cid: connectors.test(cid)),
]
ROUTES_POST += drawings.ROUTES_POST
ROUTES_POST += alerts.ROUTES_POST
from . import apidoc, nse, ql, salt, snapshots  # noqa: E402  (SALT alerts, QL console, NSE search, SNAP exports, API reference)
ROUTES_GET += salt.ROUTES_GET + ql.ROUTES_GET + nse.ROUTES_GET + snapshots.ROUTES_GET + apidoc.ROUTES_GET
ROUTES_POST += salt.ROUTES_POST + nse.ROUTES_POST + snapshots.ROUTES_POST
from . import cbank, commodities, ratepath, swaps  # noqa: E402  (GLCO, WIRP, SWAP, CENB)
ROUTES_GET += commodities.ROUTES_GET + ratepath.ROUTES_GET + swaps.ROUTES_GET + cbank.ROUTES_GET
from . import aircraft, vessels  # noqa: E402  (AIR aircraft map/watchlist/trails, SHIP AIS vessels)
ROUTES_GET += aircraft.ROUTES_GET + vessels.ROUTES_GET
ROUTES_POST += aircraft.ROUTES_POST
from . import backtest, factors, optimiser  # noqa: E402  (PORTOPT optimiser, BTST back-tester, FACT factor research)
ROUTES_GET += optimiser.ROUTES_GET + backtest.ROUTES_GET + factors.ROUTES_GET
from . import debentures, ivhist, lending, optbacktest, relsec  # noqa: E402  (OBT, HIVG, SI, RELS, DEB)
ROUTES_GET += optbacktest.ROUTES_GET + ivhist.ROUTES_GET + lending.ROUTES_GET + relsec.ROUTES_GET + debentures.ROUTES_GET
ROUTES_GET += vintages.ROUTES_GET  # VINT: /api/vint, /api/vint/<id>, /asof, /compare
from . import xl  # noqa: E402  (XL: Excel BDP/BDH/BDS formulas, PersonalBB.bas download)
ROUTES_GET += xl.ROUTES_GET
from . import events  # noqa: E402  (ERN results calendar, EVTS event study)
ROUTES_GET += events.ROUTES_GET
ROUTES_POST += events.ROUTES_POST
from . import dcf  # noqa: E402  (DCF: FCFF / residual-income valuation, saved cases)
ROUTES_GET += dcf.ROUTES_GET
ROUTES_POST += dcf.ROUTES_POST
from . import pitshares  # noqa: E402  (PIT shares/universe: /api/pitshares/<ticker|cd_cvm>?date=, /api/pitu?date=&n=&min=)
ROUTES_GET += pitshares.ROUTES_GET
from . import license  # noqa: E402  (sign-in for installed copies: username + personal key, session per computer)
ROUTES_GET += license.ROUTES_GET
ROUTES_POST += license.ROUTES_POST
from . import vault  # noqa: E402  (per-account API key vault, end-to-end encrypted, in the accounts database)
ROUTES_GET += vault.ROUTES_GET
ROUTES_POST += vault.ROUTES_POST
from . import ai  # noqa: E402  (ASK assistant, document summaries/Q&A, news brief, plain-language SQL)
ROUTES_GET += ai.ROUTES_GET
ROUTES_POST += ai.ROUTES_POST
from . import paper  # noqa: E402  (CHART paper trading: simulated orders at the worker's delayed last price)
ROUTES_GET += paper.ROUTES_GET
ROUTES_POST += paper.ROUTES_POST
from . import garch, regimes  # noqa: E402  (GARCH vol, VOLS vol state, CHART GARCH bands, REGM HMM regimes)
ROUTES_GET += garch.ROUTES_GET + regimes.ROUTES_GET
from . import quotes  # noqa: E402  (COT multi-asset quote table: /api/quotes?ids=)
ROUTES_GET += quotes.ROUTES_GET
# Etapa 4 — Fase 2 (portfólio, macro, risco). /api/yields/spreads is already in curves.ROUTES_GET.
from . import cycles, inflation  # noqa: E402  (CYCL business-cycle quadrant, INFL IPCA/cores/breakeven/US CPI)
ROUTES_GET += cycles.ROUTES_GET + inflation.ROUTES_GET
from . import credit, usdmon  # noqa: E402  (CRED credit spreads, USD dollar monitor)
ROUTES_GET += credit.ROUTES_GET + usdmon.ROUTES_GET
from . import flow, liquidity  # noqa: E402  (LIQ liquidity /api/liq/*, FLOW investor + FX flow /api/flow)
ROUTES_GET += liquidity.ROUTES_GET + flow.ROUTES_GET
from . import regimemap, volcones  # noqa: E402  (VCON vol cones, RMAP multi-asset regime map)
ROUTES_GET += volcones.ROUTES_GET + regimemap.ROUTES_GET
from . import exposure, scenarios  # noqa: E402  (EXPO exposure by sector/currency/class/factor/regime; SCEN scenario shocks)
ROUTES_GET += exposure.ROUTES_GET + scenarios.ROUTES_GET
from . import anomalies, corrmap, drawsignal, rrg  # noqa: E402  (RRG, CORM, ANOM, DRAW)
ROUTES_GET += rrg.ROUTES_GET + corrmap.ROUTES_GET + anomalies.ROUTES_GET + drawsignal.ROUTES_GET
# Etapa 5 — Fase 3 (gestão, pesquisa, extras)
from . import pairs, vtgt  # noqa: E402  (VTGT vol targeting /api/vtgt; PAIR cointegration /api/pair, /api/pair/scan)
ROUTES_GET += vtgt.ROUTES_GET + pairs.ROUTES_GET
from . import decisions, thesis  # noqa: E402  (TESE theses linked to SALT rules, DECI decision journal)
ROUTES_GET += thesis.ROUTES_GET + decisions.ROUTES_GET
ROUTES_POST += thesis.ROUTES_POST + decisions.ROUTES_POST
from . import hypo  # noqa: E402  (HYPO hypothesis tester: /api/hypo, /api/hypo/grammar, POST /api/hypo/run, /api/hypo/parse)
ROUTES_GET += hypo.ROUTES_GET
ROUTES_POST += hypo.ROUTES_POST
from . import rulebt  # noqa: E402  (RBT rule back-test per security: /api/rbt/<ticker>)
ROUTES_GET += rulebt.ROUTES_GET
from . import volsurface  # noqa: E402  (IVS implied-vol surface /api/ivs/<TICKER>)
ROUTES_GET += volsurface.ROUTES_GET
from . import brfactors, seasstats  # noqa: E402  (FCTR fatores Brasil /api/fctr; SEAS significance /api/seas/sig/<ticker>)
ROUTES_GET += brfactors.ROUTES_GET + seasstats.ROUTES_GET


class Server(ThreadingHTTPServer):
    # Windows SO_REUSEADDR lets a second worker bind the same port and share it silently: fail instead.
    allow_reuse_address = os.name != "nt"


class Handler(BaseHTTPRequestHandler):
    server_version = f"PersonalBBWorker/{__version__}"

    def log_message(self, fmt, *args):  # quieter console; the shell probes /api/health every 3 s (worker.log)
        if config.MODE != "fixtures" and not getattr(self, "path", "").startswith("/api/health"):
            super().log_message(fmt, *args)

    def _cors(self):
        origin = self.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send(self, status: int, payload):
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _send_raw(self, raw):
        self.send_response(200)
        self.send_header("Content-Type", raw.content_type)
        self.send_header("Content-Length", str(len(raw.body)))
        for k, v in raw.headers.items():
            self.send_header(k, v)
        self._cors()
        self.end_headers()
        self.wfile.write(raw.body)

    def _send_stream(self, stream):
        """Newline-delimited JSON events, flushed one by one (the AI assistant streams its answer). HTTP/1.0
        style: no Content-Length, the connection closes when the generator ends. An error after the headers
        went out can only be reported in-band, as a final {"type": "error"} event."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self._cors()
        self.end_headers()
        try:
            for ev in stream.events:
                self.wfile.write((json.dumps(ev, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
                self.wfile.flush()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            stream.cancel()
        except Exception as e:
            traceback.print_exc()
            msg = f"{e.source}: {getattr(e, 'detail', None) or e}" if isinstance(e, SourceError) else str(e)
            try:
                self.wfile.write((json.dumps({"type": "error", "error": msg}, ensure_ascii=False) + "\n").encode("utf-8"))
            except OSError:
                pass

    def _run(self, fn, *args):
        try:
            out = fn(*args)
            if isinstance(out, docviewer.Raw):
                return self._send_raw(out)
            if isinstance(out, ai.Stream):
                return self._send_stream(out)
            self._send(200, out)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return  # the UI cancelled the request (panel re-rendered); nothing to report
        except SourceError as e:
            self._send(502, {"error": str(e), "source": e.source, "status": e.status})
        except (ValueError, KeyError, LookupError) as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def _host_ok(self) -> bool:
        """Only answer requests addressed to a loopback name. A page on another site that rebinds its own
        domain to 127.0.0.1 (DNS rebinding) still sends its domain in Host, so it gets nothing back —
        not the ledger, the cache or the QL console."""
        host = (self.headers.get("Host") or "").strip().lower()
        name = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
        if name in ("127.0.0.1", "localhost", "::1"):
            return True
        self._send(403, {"error": "host not allowed"})
        return False

    def do_OPTIONS(self):
        if not self._host_ok():
            return
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if not self._host_ok():
            return
        url = urllib.parse.urlsplit(self.path)
        if not license.allowed(url.path):
            return self._send(401, {"error": "entre com seu usuário e chave / sign in first", "login": True})
        q = dict(urllib.parse.parse_qsl(url.query))
        for pattern, fn in ROUTES_GET:
            m = re.match(pattern, url.path)
            if m:
                return self._run(fn, q, *m.groups())
        # encodeURIComponent turns '^BVSP' into '%5EBVSP', which no [...^] ticker class matches: retry decoded.
        dec = urllib.parse.unquote(url.path)
        if dec != url.path:
            for pattern, fn in ROUTES_GET:
                m = re.match(pattern, dec)
                if m:
                    return self._run(fn, q, *m.groups())
        self._send(404, {"error": f"no route {url.path}"})

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 600 * 1024 * 1024:
            raise ValueError("upload too large")
        return self.rfile.read(n)

    def do_POST(self):
        if not self._host_ok():
            return
        path = urllib.parse.urlsplit(self.path).path
        # Browsers always send Origin on cross-site POSTs: refuse any page that is not this app,
        # so a website cannot write keys, ledger entries or imports into the local worker.
        origin = self.headers.get("Origin")
        if origin and origin not in ALLOWED_ORIGINS:
            return self._send(403, {"error": "origin not allowed"})
        if not license.allowed(path):
            return self._send(401, {"error": "entre com seu usuário e chave / sign in first", "login": True})
        if path == "/api/import/cotahist":
            return self._run(lambda: cotahist.import_bytes(self._body(), self.headers.get("X-Filename") or ""))
        if path == "/api/ledger":
            return self._run(lambda: ledger.add(json.loads(self._body() or b"{}")))
        m = re.match(r"^/api/ledger/(\d+)/reverse$", path)
        if m:
            return self._run(lambda: ledger.reverse(int(m.group(1))))
        for pattern, fn in ROUTES_POST:
            m = re.match(pattern, path)
            if m:
                return self._run(lambda: fn(json.loads(self._body() or b"{}"), *m.groups()))
        self._send(404, {"error": f"no route {path}"})


def main():
    threading.Thread(target=_warm_universe, daemon=True).start()
    newsfeed.start_poller()
    alerts.start_poller()
    aircraft.start_poller()
    ivhist.start_poller()  # daily ATM-IV snapshot for watched B3 underlyings
    debentures.start_poller()  # ANBIMA 5-day file every 6 h -> local history
    salt.start_poller()
    srv = Server((config.HOST, config.PORT), Handler)
    print(f"PersonalBB worker {__version__} on http://{config.HOST}:{config.PORT} mode={config.MODE} "
          f"state={config.STATE_DIR}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
