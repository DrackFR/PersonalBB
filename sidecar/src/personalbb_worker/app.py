"""Local HTTP API (stdlib only). Binds to loopback; the UI talks to /api/*."""

import importlib
import json
import os
import re
import tempfile
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

from . import (__version__, ai, aircraft, alerts, backup, bonds, cachegc, config, connectors, debentures, docviewer,
               fixtures, intraday, ivhist, ledger, license, markets, newsfeed, ratios, salt, screen, store, vintages)
from . import contracts  # C08: versioned response contracts, applied in Handler._run
from . import manifest  # C12: execution manifests, attached in Handler._run
from . import admission  # C13: HTTP lanes with bounded queues, 429/503 + Retry-After, cancellation tokens
from . import pushserver  # PL-3: push channel — one broadcaster thread owns the long-lived stream sockets
from .calendar_br import add_business_days
from .net import SourceError, now_iso, raw_cache_usage
from .sources import bcb, brapi, coingecko, cotahist, cvm, finnhub, fred, ipe_feed

# The app (1420), parallel dev/test UIs of other sessions (1421-1425), scripts/dev.ps1 slots (1431-1432) and
# agent/test instances (1440-1459) — loopback only — and the Tauri shell.
ALLOWED_ORIGINS = {f"http://{h}:{p}" for h in ("127.0.0.1", "localhost")
                   for p in (*range(1420, 1426), *range(1430, 1460))} | {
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
        raise LookupError(f"{sec['ticker']} sem código CVM (não é companhia aberta brasileira ou cadastro indisponível) / {sec['ticker']} has no CVM code (not a Brazilian listed company or registry unavailable)")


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
            "time": now_iso(), "universe": _warm, "schema": store.compat_summary(),  # never blocks (C11)
            "build": manifest.build_id_nowait(),  # C12: cached id, "pending" while it is computed in the background
            "keys": {c["id"]: c["key_origin"] is not None for c in connectors.status() if c["secret"]}}


def h_status(q):
    return {"mode": config.MODE, "data_dir": str(config.DATA_DIR), "state_dir": str(config.STATE_DIR),
            "raw_cache": raw_cache_usage(), "universe": _warm, "schema_version": store.schema_version(),
            "schema": store.compat(),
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
            # Yahoo ids show as typed (SAP.DE, ^N225), not as the stored SAP.DE.YF / IDX_N225.YF
            shown = r.symbol if r.market == "YF" and markets.yahoo.is_symbol(r.symbol) else r.id
            return {"items": enrich([{"ticker": shown, "name": sec.get("name"), "class": sec.get("class")}])}
    if fixtures.TICKER.startswith(term) or "DEMO" in term:
        items.append({"ticker": fixtures.TICKER, "name": fixtures.SECURITY["name"], "fixture": True})
    items += store.rows("SELECT ticker, name, class FROM security WHERE ticker LIKE ? ORDER BY length(ticker), ticker LIMIT 12",
                        (term + "%",))
    if len(items) < 8 and len(term) >= 3:
        items += store.rows("SELECT ticker, name, class FROM security WHERE upper(name) LIKE ? AND ticker NOT LIKE ? "
                            "ORDER BY ticker LIMIT 8", (f"%{term}%", term + "%"))
    if len(items) < 15 and config.MODE != "fixtures":
        items += markets.search(term)
    if not any(i.get("ticker") == term for i in items):  # an old B3 code: brapi v2 resolve offers the current one
        from . import brapitickers
        if hit := brapitickers.search_item(term):
            items.insert(0, hit)
    return {"items": enrich(items[:15]), "universe": _warm["tickers"]}


def _follow_rename(sec: dict) -> dict | None:
    """A code the price path found nothing for (not in the CVM registry, no bars, no quote): brapi v2's resolution of
    it, `followed` only for a plain rename (brapitickers.redirect; a conversion keeps its own history, only reported)."""
    if not sec.get("unresolved") or config.MODE == "fixtures":
        return None
    from . import brapitickers
    return brapitickers.redirect(sec["ticker"])


def _resolved(ticker: str, moved: dict | None) -> dict:
    """The keys an answer for an old code carries: resolution (brapi's) and, when followed, resolved_from."""
    if not moved:
        return {}
    return {"resolution": moved, **({"resolved_from": ticker.upper()} if moved.get("followed") else {})}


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
        elif moved := _follow_rename(sec):  # nothing at all for this code: an old one? (brapi v2 resolve)
            out = {**(h_security(q, moved["current"]) if moved.get("followed") else out), **_resolved(ticker, moved)}
    return out


def _latest_page(q, ticker, dre) -> bool:
    """The page ends on the latest period there is (no year typed, or a year that reaches it): only then do today's
    market value and the EV built from it belong on its newest column."""
    if not q.get("year"):
        return True
    try:
        latest = h_fin({k: v for k, v in q.items() if k not in ("year", "view")} | {"stmt": "DRE", "n": "1", "depth": "1"}, ticker)
    except Exception:
        return False
    newest = lambda d: (d.get("columns") or [""])[0].split("|")[-1]
    return bool(newest(dre)) and newest(dre) >= newest(latest)


def _fin_ratios(q, ticker):
    """FIN statement "RAT": ratios computed from the same DRE/BPA/BPP columns FIN shows."""
    quarterly = (q.get("doc") or "DFP").upper() == "ITR"
    n = int(q["n"]) if str(q.get("n") or "").isdigit() and int(q["n"]) > 0 else None
    # TTM multiples need the last 4 quarters even when fewer columns are shown: fetch 4, trim after computing.
    wide = {**q, "n": "4"} if quarterly and n and n < 4 else q
    stmts = {s: h_fin({**wide, "stmt": s, "depth": "4"}, ticker) for s in ("DRE", "BPA", "BPP")}
    dre = stmts["DRE"]
    us = markets.route(ticker) is not None
    try:
        view = h_security({}, ticker)
        mcap = view.get("market_cap") or (view.get("quote") or {}).get("market_cap")
    except Exception:
        mcap = None
    scale = 1e6 if us else (1000.0 if dre.get("escala") == "MIL" else 1.0)
    # Today's market value belongs to the latest page only, not to a past one paged to with a year.
    res = ratios.compute(stmts, quarterly=quarterly, us=us, market_cap=mcap if _latest_page(q, ticker, dre) else None, scale=scale)
    if wide is not q:
        cols = res["columns"][:n]
        res["columns"] = cols
        res["rows"] = [r for r in ({**r, "values": {c: v for c, v in r["values"].items() if c in cols}} for r in res["rows"])
                       if any(v is not None for v in r["values"].values())]
    keep = {k: dre.get(k) for k in ("security", "doc", "year", "dt_refer", "versao", "escala", "scale_label", "moeda",
                                     "available_at", "col_meta", "multi", "restated", "meta", "fixture")}
    if wide is not q and keep.get("col_meta"):  # flags of the quarters shown, not of the extra ones fetched
        keep["col_meta"] = {c: m for c, m in keep["col_meta"].items() if c in res["columns"]}
        keep["restated"] = any((m.get("versao") or 1) > 1 for m in keep["col_meta"].values())
    return {**keep, "stmt": "RAT", **res, "market_cap": mcap if mcap and mcap > 0 else None}  # 0 = unknown (C08)


def _fin_keystats(q, ticker):
    """FIN statement "KEY" (Destaques): enterprise value, revenue/profit lines with growth and margins, EPS and free
    cash flow, from the same as-filed DRE/BPA/BPP/DFC columns FIN shows."""
    quarterly = (q.get("doc") or "DFP").upper() == "ITR"
    n = max(1, min(20, int(q.get("n") or (6 if quarterly else 4))))
    # One more year of periods, so the oldest column shown still has a year-earlier one to grow from.
    wide = {k: v for k, v in q.items() if k != "view"} | {"n": str(n + (4 if quarterly else 1)), "depth": "4"}
    stmts = {"DRE": h_fin({**wide, "stmt": "DRE"}, ticker)}
    for s in ("BPA", "BPP", "DFC_MI"):
        try:
            stmts[s] = h_fin({**wide, "stmt": s}, ticker)
        except Exception:  # a missing statement leaves its rows empty, not the page
            stmts[s] = {"columns": [], "rows": []}
    dre = stmts["DRE"]
    us = markets.route(ticker) is not None
    try:
        view = h_security({}, ticker)
        mcap = view.get("market_cap") or (view.get("quote") or {}).get("market_cap")
    except Exception:
        mcap = None
    scale = 1e6 if us else (1000.0 if dre.get("escala") == "MIL" else 1.0)
    # Today's market value (and the EV built from it) belongs to the latest page only, not to a past one.
    res = ratios.key_stats(stmts, quarterly=quarterly, us=us, market_cap=mcap if _latest_page(q, ticker, dre) else None, scale=scale, n=n)
    keep = {k: dre.get(k) for k in ("security", "doc", "year", "dt_refer", "versao", "escala", "scale_label", "moeda",
                                     "available_at", "col_meta", "multi", "restated", "meta", "fixture")}
    return {**keep, "stmt": "KEY", **res, "market_cap": mcap if mcap and mcap > 0 else None}  # 0 = unknown (C08)


def h_fin(q, ticker):
    if (q.get("stmt") or "").upper() == "RAT":
        return _fin_ratios(q, ticker)
    if (q.get("stmt") or "").upper() == "KEY":
        return _fin_keystats(q, ticker)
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


def _brapi_stale(quote: dict) -> str | None:
    """brapi.quote answered from its cache after a failed refresh: the bars were not refreshed either."""
    if not quote.get("stale"):
        return None
    return f"brapi: falha ao atualizar ({quote.get('stale_error') or 'erro'}); cache de {quote.get('ingested_at') or '?'}"


def _h_prices(q, ticker):
    years = int(q["years"]) if (q.get("years") or "").isdigit() and int(q["years"]) > 0 else None
    if r := markets.route(ticker):
        # Macro ids: 'years' only trims. The series keeps its default window — and so the same base-100 origin as
        # W/DES/CHART for CDI/SELIC/IPCA — unless more history than that window is asked for.
        window = years if years and (r.market == "CRYPTO" or
                                    (markets.is_macro(r) and years > markets.macroseries.default_years(r.id))) else None
        return _last_years(markets.prices(r, window), years)
    sec = resolve(ticker)
    t = sec["ticker"]
    if sec.get("source") == fixtures.SOURCE:
        bars = fixtures.bars()
        divs = fixtures.dividends()
        return {"security": sec, "bars": adjusted(bars, divs), "sources": [fixtures.SOURCE], "dividends": divs,
                "dividends_status": "fetched"}
    errors = []
    divs = []
    bq = None  # brapi's answer: proceeds (current-share units) and share events
    # Contract prices.v1: whether brapi's proceeds (adj_close) and share events were read, and a cached answer.
    extra = {"dividends_status": "not_fetched", "dividends_note": None, "stale_reason": None, "notes": []}
    manual = store.one("SELECT MAX(date) AS d FROM price_bar WHERE ticker=? AND source=?", (t, cotahist.SOURCE))
    fresh_cotahist = bool(manual["d"]) and manual["d"] >= (date.today() - timedelta(days=4)).isoformat()
    if config.MODE == "fixtures":
        extra["dividends_note"] = "modo fixtures: a brapi não é chamada"
    elif fresh_cotahist:
        # A recent COTAHIST import makes brapi's bars unnecessary, but not its proceeds and share events: a cached
        # answer under EVENTS_MAX_AGE serves; an older one is refreshed (quote has its own TTL) and is used only when
        # that fails, with a note — a split brapi learned about since would otherwise leave earlier prices off.
        hit = brapi.cached_quote(t)
        if hit and time.time() - hit[1] < EVENTS_MAX_AGE:
            bq = hit[0]
        else:
            try:
                bq = brapi.quote(t, None)
            except Exception as e:
                errors.append(str(e))
                if hit:
                    bq = hit[0]
                    extra["notes"].append(f"eventos do cache de {str(bq.get('ingested_at') or '?')[:10]}")
                else:
                    extra.update(dividends_status="failed", dividends_note=f"falha na brapi: {e}")
        if bq is not None and hit is not None and bq is hit[0] and "dividends" in bq:
            extra["notes"].append(f"proventos do cache de {bq.get('ingested_at') or '?'}")
    else:
        try:
            # Paid token: full daily history once (cached 6 h by brapi.quote); free: last 3 months.
            bq = brapi.quote(t, "max" if config.BRAPI_TOKEN else None)
            extra["stale_reason"] = _brapi_stale(bq)
            if config.BRAPI_TOKEN:
                # the 6-hour history cache would freeze today's bar; recent bars refresh every 15 min
                extra["stale_reason"] = _brapi_stale(brapi.quote(t, "5d"))
        except Exception as e:
            errors.append(str(e))
            if bq is None:  # the "5d" refresh failing keeps the proceeds already read
                extra.update(dividends_status="failed", dividends_note=f"falha na brapi: {e}")
    if bq is not None:
        divs = bq.get("dividends", [])
        extra.update(dividends_status="fetched" if "dividends" in bq else "unavailable",
                     dividends_note=None if "dividends" in bq else "a resposta da brapi não trouxe proventos")
        if "share_events" in bq:
            extra["share_events"] = [{"date": d, "factor": f} for d, f in brapi.share_events(bq["share_events"])]
    rows = store.rows("SELECT date, open, high, low, close, volume, source, ingested_at FROM price_bar WHERE ticker=? "
                      "ORDER BY date, CASE WHEN source=? THEN 0 ELSE 1 END", (t, cotahist.SOURCE))
    merged = {}
    for r in rows:
        merged.setdefault(r["date"], r)  # COTAHIST wins on overlapping dates
    brapi_close = {r["date"]: r["close"] for r in rows if r["source"] == brapi.SOURCE and r["close"]}
    bars, divs_adj = _current_units([merged[d] for d in sorted(merged)], divs, bq, extra, brapi_close)
    return _last_years({"security": sec, "bars": adjusted(bars, divs_adj), "sources": sorted({b["source"] for b in bars}),
                        "dividends": divs, **extra, "errors": errors,
                        "ingested_at": max((b["ingested_at"] for b in bars), default=None)}, years)


def h_prices(q, ticker):
    out = _h_prices(q, ticker)
    if not out.get("bars") and (moved := _follow_rename(out.get("security") or {})):  # an old code: brapi v2 resolve
        if moved.get("followed"):
            out = _h_prices(q, moved["current"])
        out = {**out, **_resolved(ticker, moved)}
    return out


EVENTS_MAX_AGE = 7 * 86400  # a cached brapi answer older than this is refreshed before its share events are trusted
UNITS_TOLERANCE = 0.01  # restated COTAHIST close vs brapi's close on the same date (relative)…
UNITS_FLOOR = 0.006  # …but never tighter than brapi's half-cent rounding


def _current_units(bars: list[dict], divs: list[dict], bq: dict | None, extra: dict,
                   brapi_close: dict | None = None) -> tuple[list[dict], list[dict]]:
    """COTAHIST bars are raw (as traded); brapi's bars and proceeds are in today's shares. With brapi's share events the
    raw bars are restated the way TRA does it (totalreturn.current_unit_factors): prices ÷ factor, the as-traded close
    kept in close_raw (no split_adj: on US bars that field means the opposite, close / split_adj = today's shares).
    Where brapi also has a bar for a COTAHIST date the two must agree within UNITS_TOLERANCE, else an event is
    missing from brapi's list: cotahist_check says so and the contract marks the basis mixed. Without the events the
    bars stay raw (cotahist_units "raw") and the proceeds going ex on them use their declared, as-traded amount, so
    adjusted() never divides a current-share dividend by a raw price."""
    raw = [b["source"] == cotahist.SOURCE for b in bars]
    if not any(raw):
        return bars, divs
    if bq is not None and "share_events" in bq:
        from .totalreturn import current_unit_factors
        out = []
        for b, k in zip(bars, current_unit_factors([b["date"] for b in bars], raw, bq["share_events"])):
            if k and k != 1.0:
                b = {**b, **{f: b[f] / k for f in ("open", "high", "low", "close") if b.get(f) is not None},
                     "close_raw": b["close"]}
            out.append(b)
        extra["cotahist_units"] = "current"
        # brapi rounds to the cent, so a restated close of 0.15625 vs 0.16 is not a mismatch: the tolerance never
        # goes below half a cent plus a bit, and it takes two overlap dates in a row to call an event missing.
        streak = None
        for b, r in zip(out, raw):
            other = (brapi_close or {}).get(b["date"])
            if not (r and other and b.get("close")):
                continue
            if abs(b["close"] - other) > max(UNITS_TOLERANCE * other, UNITS_FLOOR):
                if streak:
                    extra["cotahist_check"] = (f"{streak}, {b['date']}: COTAHIST convertido {b['close']:.4f} × brapi "
                                               f"{other:.4f} — evento de ações ausente da lista da brapi?")
                    break
                streak = b["date"]
            else:
                streak = None
        return out, divs
    extra["cotahist_units"] = "raw"
    raw_dates = {b["date"] for b, r in zip(bars, raw) if r}
    return bars, [{**d, "rate": d["rate_declared"]} if d.get("ex_date") in raw_dates and d.get("rate_declared") else d
                  for d in divs]


def _monitor_row(ticker: str) -> dict:
    """One monitor line: last, open/high/low, %1D/%1M/%YTD, volume, 52-week range and a 60-bar sparkline."""
    try:
        d = h_prices({}, ticker)
    except Exception as e:
        return {"ticker": ticker.upper(), "error": str(e)}
    bars = [b for b in d["bars"] if b.get("close") is not None]
    if not bars:
        return {"ticker": ticker.upper(), "name": d["security"].get("name"), "error": "sem preços / no prices",
                "errors": d.get("errors")}
    last = bars[-1]

    def ret_since(cutoff: str):
        base = next((b for b in reversed(bars) if b["date"] <= cutoff), None)
        return last["close"] / base["close"] - 1 if base and base["close"] else None

    prev = bars[-2] if len(bars) > 1 else None
    month = (date.fromisoformat(last["date"]) - timedelta(days=30)).isoformat()
    ytd = f"{last['date'][:4]}-01-01"
    ytd_base = next((b for b in reversed(bars) if b["date"] < ytd), None)
    from . import monitorflags, monitorquote  # W row extras: ex-dividend flag, relative volume; open / high / low / 52 weeks / time
    return {
        "ticker": d["security"]["ticker"], "name": d["security"].get("name"), "last": last["close"],
        "date": last["date"], "volume": last.get("volume"),
        "chg": last["close"] - prev["close"] if prev else None,
        "r1d": last["close"] / prev["close"] - 1 if prev and prev["close"] else None,
        "r1m": ret_since(month),
        "rytd": last["close"] / ytd_base["close"] - 1 if ytd_base else None,
        "spark": [b["close"] for b in bars[-60:]], "source": " + ".join(d["sources"]),
        "history_from": bars[0]["date"],
        **monitorflags.extra(d, bars), **monitorquote.extra(d, bars),
    }


def h_monitor(q):
    tickers = [t for t in re.split(r"[,\s]+", (q.get("tickers") or "").upper()) if t]
    tickers = tickers[:60] + [t for t in tickers[60:61] if t == "IBOV.IDX"]  # W's grouped view appends its IBOV root row
    if q.get("data") == "v2":
        from . import monitorfields
        return monitorfields.v2_extras(tickers, (q.get("fields") or "").split(","))
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(_monitor_row, tickers))
    fields = [f for f in (q.get("fields") or "").split(",") if f]
    formulas = None
    if q.get("formulas"):  # formula columns (AF-5.3, aicolumns.py): their inputs are fetched even when not shown
        from . import aicolumns
        formulas = aicolumns.load(q["formulas"])
        shown, fields = fields, list(dict.fromkeys(fields + aicolumns.inputs(formulas)))
    if fields:  # custom columns (W): fundamentals, sector, market cap… merged per ticker
        from . import monitorfields
        ext = monitorfields.extras([r["ticker"] for r in rows if not r.get("error")], fields)
        rows = [{**r, **ext.get(r["ticker"], {})} for r in rows]
    if formulas is not None:  # f_<id> per row; inputs fetched only for the formulas are dropped again
        rows = aicolumns.apply(rows, formulas, (set(fields) - set(shown)) & aicolumns.monitorfields.EXTRA)
    if q.get("group") == "sector":  # W's "Setor" grouping: B3 sector classification, other markets by kind
        from . import sectorgroups
        groups = sectorgroups.group_of([r["ticker"] for r in rows])
        rows = [{**r, "group": groups.get(r["ticker"])} for r in rows]
    return {"rows": rows, "time": now_iso()}


def h_news(q):
    from . import brapifirst
    from .sources import brapi_news

    portfolio = not brapi_news.public_scope(q)
    if portfolio and not q.get("tickers") and q.get("ticker"):
        q = {**q, "tickers": q["ticker"]}
    raw_tickers = q.get("tickers")
    if portfolio:
        tickers, _ = brapifirst.scope_tickers(q)
    else:
        tickers = [t.strip().upper() for t in (raw_tickers or "").split(",") if t.strip()]

    def fallback():
        if not tickers:
            return _legacy_news(q)
        feeds = [_legacy_news({**q, "region": "BR", "ticker": ticker}) for ticker in tickers]
        unique = {r["key"]: r for feed in feeds for r in feed.get("groups", [])}
        rows = sorted(unique.values(), key=lambda r: (bool(r.get("alert")) if portfolio else False,
                      r.get("latest") or r.get("published_at") or ""), reverse=True)
        return {**feeds[0], "groups": rows[:int(q.get("limit") or 150)], "total_groups": len(rows)}

    if not portfolio and (q.get("region") or "BR").upper() != "BR":
        return _legacy_news(q)
    if not portfolio and any(q.get(k) for k in ("q", "kind", "publisher", "topic")):
        return fallback()
    def primary():
        data = brapi_news.news(q)
        sources = newsfeed.source_catalogue()
        return {**data, "sources": sources, "publishers": sorted({s["publisher"] for s in sources if s["enabled"]})}

    return brapifirst.prefer(primary, fallback, what="news",
                             usable=lambda out: bool(out.get("results")) or any(q.get(k) for k in
                                 ("eventTypes", "sentiment", "minImportance", "cursor", "from", "to")))


def h_news_market(q):
    """Brazilian market news, independent of company or portfolio scope."""
    from .sources.brapi_news import NEWS
    return h_news({k: q[k] for k in (*NEWS, "hours") if k in q})


def h_news_detail(q, story_id):
    from .sources.brapi_news import detail
    return detail(q, story_id)


def h_stock_screener(q):
    from . import brapifirst
    from .sources import brapi_news
    return brapifirst.prefer(lambda: brapi_news.screen(q), None, what="stock screener")


def _legacy_news(q):
    region = (q.get("region") or "BR").upper()
    if region in ("US", "CRYPTO") and config.MODE != "fixtures":
        if not config.FINNHUB_API_KEY:  # keyless: the international RSS stories (newspages.py)
            from . import newspages
            return newspages.region_items(region, newsfeed.search_terms(q.get("q")), int(q.get("limit") or 80))
        rows = finnhub.market_news("crypto" if region == "CRYPTO" else "general")
        terms = newsfeed.search_terms(q.get("q"))
        return {"items": [{"delivered": n["delivered"], "time": n["time"], "company": n["related"], "ticker": n["related"] or None,
                           "category": n["source"], "subject": n["headline"], "link": n["link"], "alert": False, "src": "Finnhub"}
                          for n in rows if newsfeed.matches({"title": n["headline"], "tickers": [n["related"] or ""]}, terms)]
                         [: int(q.get("limit") or 80)], "meta": {"source": "Finnhub"}}
    if region == "GLOBAL":  # GDELT DOC 2.0 global coverage (titles + links only; no full text)
        if config.MODE == "fixtures":
            return {"items": [{"delivered": "2026-11-25", "time": "2026-11-25T14:00:00Z", "company": "Global",
                               "ticker": None, "category": "GDELT", "subject": "Global markets headline (fixture)",
                               "link": "https://example.com/gdelt", "alert": False, "src": "example.com"}],
                    "meta": {"source": fixtures.SOURCE}}
        from .sources import gdelt
        raw_q = (q.get("q") or "").replace(";", " ").replace("|", " OR ").strip() or None
        res = gdelt.articles(raw_q, timespan=q.get("timespan") or "1m", maxrecords=int(q.get("limit") or 60),
                             country=(q.get("country") or "").strip() or None)
        return {"items": [{"delivered": x.get("date") or "", "time": x.get("published_at") or x.get("date") or "",
                           "company": x.get("country") or "", "ticker": None, "category": x.get("country") or "Global",
                           "subject": x["title"], "link": x["url"], "alert": False, "src": x["domain"],
                           "tone": x.get("tone")}
                          for x in res["items"]],
                "meta": {"source": gdelt.SOURCE, "ingested_at": res.get("ingested_at"), "stale": res.get("stale")}}
    if region == "DOCS":  # CVM IPE filings of every listed company (fatos relevantes as alerts)
        if config.MODE == "fixtures":
            return {"items": [{**f, "company": fixtures.SECURITY["name"], "ticker": fixtures.TICKER,
                               "alert": f["category"] == "Fato Relevante"} for f in fixtures.filings()["items"]],
                    "meta": {"source": fixtures.SOURCE}}
        return ipe_feed.feed(int(q.get("limit") or 80))
    # BR: official releases + press headlines, filtered, tagged and grouped by story (newsfeed.py)
    return newsfeed.feed(kind=q.get("kind") or None, publisher=q.get("publisher") or None, topic=q.get("topic") or None,
                         ticker=q.get("ticker") or None, hours=int(q.get("hours") or 72), limit=int(q.get("limit") or 150),
                         q=q.get("q") or None)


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
    from . import ecst  # IPEA:, IMF:, PTAX:, ECB: (ECON series browser and CROSS fixings); WB:, DBN:… via globalseries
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
            # This dashboard shows current observations. /api/series retains the SGS vintage recorder.
            s = bcb.market_series(sid[4:], 2) if region == "BR" and config.MODE != "fixtures" else _series(sid, 2)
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
    return intraday.bars(ticker, q.get("interval") or "5m", q.get("range") or "1d",
                         stored=str(q.get("stored") or "").lower() in ("1", "true"))  # TSSTORE history (PL-1)


def h_crypto_markets(q):
    vs = (q.get("vs") or "usd").lower()
    return {"vs": vs, "rows": coingecko.markets(vs, int(q.get("n") or 100)), "global": coingecko.global_stats(),
            "attribution": coingecko.ATTRIBUTION}


def h_connectors(q):
    return {"connectors": connectors.status()}


def h_ledger(q):
    return {"entries": ledger.entries(), **ledger.positions()}


APP_GET, APP_POST = "app:GET", "app:POST"  # this module's own routes in ROUTE_MODULES
_OWN_ROUTES = {
    APP_GET: SimpleNamespace(ROUTES_GET=[
        (r"^/api/health$", h_health),
        (r"^/api/status$", h_status),
        (r"^/api/search$", h_search),
        (r"^/api/security/([A-Za-z0-9._^=\-]+)$", h_security),
        (r"^/api/fin/([A-Za-z0-9._^=\-]+)$", h_fin),
        (r"^/api/prices/([A-Za-z0-9._^=\-]+)$", h_prices),
        (r"^/api/div/([A-Za-z0-9._^=\-]+)$", h_div),
        (r"^/api/docs/([A-Za-z0-9._^=\-]+)$", h_docs),
        (r"^/api/series/([A-Za-z0-9:%_.\-]+)$", h_series),
        (r"^/api/macro/([A-Za-z]+)$", h_macro),
        (r"^/api/bond$", h_bond),
        (r"^/api/screen$", h_screen),
        (r"^/api/ledger$", h_ledger),
        (r"^/api/monitor$", h_monitor),
        (r"^/api/news$", h_news),
        (r"^/api/connectors$", h_connectors),
        (r"^/api/crypto/markets$", h_crypto_markets),
        (r"^/api/bars/([A-Za-z0-9._^=\-]+)$", h_bars),
        (r"^/api/news/market$", h_news_market),
        (r"^/api/news/([A-Za-z0-9_-]+)$", h_news_detail),
        (r"^/api/stocks/screener$", h_stock_screener),
    ]),
    APP_POST: SimpleNamespace(ROUTES_POST=[
        (r"^/api/news/poll$", lambda body: newsfeed.poll(force=True)),
        (r"^/api/news/sources/([a-z0-9_]+)$", lambda body, sid: newsfeed.set_enabled(sid, bool(body.get("enabled", True)))),
        (r"^/api/connectors/([a-z0-9]+)/key$", lambda body, cid: connectors.set_key(cid, body.get("value", ""), body.get("secret"))),
        (r"^/api/connectors/([a-z0-9]+)/test$", lambda body, cid: connectors.test(cid)),
        (r"^/api/connectors/([a-z0-9]+)/enabled$", lambda body, cid: connectors.set_enabled(cid, bool(body.get("enabled", True)))),
    ]),
}

# Where every route comes from, in precedence order: a request goes to the first pattern that matches, so an earlier
# entry shadows a later one. Each name is a module of this package with ROUTES_GET and/or ROUTES_POST (POST handlers
# take the decoded JSON body). New modules go at the end; test_app_core names any module left out.
ROUTE_MODULES = (
    APP_GET, "comps", "estimates", "notebook", APP_POST,
    "options", "futures", "fii", "funds", "insiders", "tesouro",  # brapi Pro data
    "stats_api",  # BETA, CORR, corporate events
    "drawings",  # chart drawings per security
    "performance",  # TWR + benchmarks from the ledger
    "fx", "focus", "ecst", "econcal", "curves", "calc",  # CROSS, FOCUS, ECON, CAL, CURVE/YIELDS, CALC
    "curveanalytics",  # CURVE BR analytics: Regime / Risco / PU / Modelo
    "totalreturn",  # TRA: price vs total return
    "fields",  # FLDS data dictionary
    "docviewer",  # filings as filed, by SHA-256
    "movers", "worldmarkets",  # MOST, WEI
    "monitorfields",  # W custom columns catalogue
    "risk", "attribution",  # RISK VaR/ES/stress, ATTR Brinson–Fachler
    "alerts",  # ALRT: CVM IPE / SEC filing alerts for the W lists
    "holders", "members", "wacc",  # HDS, MEMB, WACC
    "gmm", "marketmap", "weather",  # GMM, MMAP, CLOCK weather
    "markethours",  # B3 / NYSE open-closed state for the status bar
    "salt", "ql", "nse", "snapshots", "apidoc",  # SALT, QL, NSE, SNAP, APIDOC
    "commodities", "ratepath", "swaps", "cbank",  # GLCO, WIRP, SWAP, CENB
    "aircraft", "vessels",  # AIR, SHIP
    "optimiser", "backtest", "factors",  # PORTOPT, BTST, FACT
    "optbacktest", "ivhist", "lending", "relsec", "debentures",  # OBT, HIVG, SI, RELS, DEB
    "ats",  # GD ATS tile: FINRA weekly ATS / non-ATS volume (US)
    "desprofile",  # DES: security profile (Yahoo + OpenFIGI)
    "vintages",  # VINT revision history
    "xl",  # Excel BDP/BDH/BDS, PersonalBB.bas
    "events",  # ERN results calendar, EVTS event study
    "dcf",  # DCF valuation, saved cases
    "pitshares",  # point-in-time shares and universe
    "license",  # sign-in for installed copies
    "vault",  # per-account API key vault
    "ai",  # ASK assistant; also serves aidocs' routes (summaries, Q&A, news brief, SQL)
    "paper",  # CHART paper trading
    "garch", "regimes",  # GARCH, VOLS, REGM
    "quotes",  # COT multi-asset quote table
    # Etapa 4 — portfolio, macro, risk (/api/yields/spreads is in curves)
    "cycles", "inflation", "credit", "usdmon", "liquidity", "flow", "volcones", "regimemap", "exposure", "scenarios",
    "rrg", "corrmap", "anomalies", "drawsignal",
    # Etapa 5 — management, research, extras
    "thesis", "decisions", "hypo", "rulebt", "vtgt", "pairs", "brfactors", "seasstats", "volsurface",
    "backup",  # daily backup of the state databases
    "cachegc",  # raw download / kv cache size limit
    "diag",  # /api/diag support bundle (zip, redacted), /api/app/info
    "settingsync",  # encrypted settings sync with the account
    "tsmirror",  # PL-2: remote copy of the time-series store (docs/tsstore-mirror.md)
    "dvdcal", "sectorpanel",  # DVDCAL dividend calendar, SETOR sector panel
    "cvmfunds",  # FHLD, FFLOW, FIIM: CVM fund open data
    "iperatings", "nefin",  # RATG/TRNS (IPE), NEFIN factors
    "globalfactors", "nport", "factorrisk",  # FAMA, FHLDU, FRSK
    "altdata", "nowcast", "termprem",  # ALT, NOWC, TERMP
    "krns",  # KRNS AI add-on: PortWatch logistics, policy listener, topic news, trends
    "era",  # ERA: portfolios by the economic-cycle phase (KRNS family)
    "perps",  # PERP monitor: Polymarket Perps + Hyperliquid (ids <SYM>.PERP route through markets.py)
    "globalseries",  # SERIES prefixes ported from FinceptTerminal: WB, DBN, ESTAT, OECD, BIS, BLS, BEA, EIA, FISCAL, CFTC, YF
    "breadth",  # BRDTH market breadth (Fincept round 2)
    "defi",  # DEFI: DefiLlama TVL/protocols/stablecoins/DEX/fees/yields, crypto Fear & Greed
    "predmkt",  # PRED: Kalshi + Polymarket prediction markets (read-only)
    "geqs",  # GEQS: global equity screener (TradingView scanner, unofficial)
    "plan", "customindex",  # PLAN goals/retirement Monte Carlo, CIX custom indices
    "mna",  # MNA: M&A deal scanner (SEC EDGAR full-text search + CVM IPE)
    "forecast",  # FCST forecasting (stdlib ETS/ARIMA/Theta)
    "algo",  # ALGO/LEAN: LEAN-compatible strategy engine + Fincept catalogue
    "factset",  # FH + consensus for COMP/EST/DCF: FactSet financial highlights, memory only (never persisted)
    "thirteenf",  # HDSI: 13F institutional holders + manager portfolios (SEC data sets, own sqlite in DATA_DIR)
    "mcp",  # /api/mcp/*: the stdio MCP bridge (mcp_server.py) reads through ASK's public policy; never for ASK
    "newssignals",  # NSIG: news coverage acceleration, themes, multi-source events vs price/volume (NEWS feed)
    "surprise",  # SURP/ECSU: point-in-time consensus capture, macro surprises, asset reaction
    "memorystats",  # SDIAG: distribution, normality, tails, dependence and memory of any series (W2-3)
    "auctions",  # AUCT: US Treasury (FiscalData + TreasuryDirect) and Tesouro Nacional (BCB Selic) auctions (W2-4)
    "optionsus",  # OPTUS + VXC: Cboe delayed US option chains and VIX futures curve (W2-4)
    "cotscreen",  # CFTC: Commitments of Traders positioning screen — ranking, movers, contract detail (W1-1)
    "fscores",  # SCORE: Piotroski F, Altman Z family, Beneish M from CVM/SEC statements (W1-2)
    "techscreen",  # TSCR: technical-condition screen over typed tickers or a B3 index (W1-3)
    "optagg",  # OPTA: aggregated B3 options analysis — put/call, OI by strike, max pain, GEX (W1-4)
    "football",  # FFLD: valuation football field — DCF + COMP + analyst + price ranges (W1-5)
    "routines",  # RTN: command routines and their run history (W4-4, OB-4.4)
    "techind",  # /api/studies: chart study registry (W3-1 / OB-3.2)
    "optstrat",  # OSTR: option strategy builder - templates, auto leg selection, P&L curves, PoP (W3-2)
    "earnmove",  # ERNM: earnings implied move - straddle vs past post-results moves (W3-2)
    "packs",  # OB-0.2: optional-library packs (status / install / remove), W5-4
    "regression",  # REG: regression workbench on securities / SERIES / CALC ids — analysis pack (OB-3.4, W5-4)
    "dcfmc",  # DCFMC: DCF Monte Carlo + tornado (W5-1)
    "xbrlscreen",  # XSCR: SEC XBRL frames cross-sectional screen (W5-2)
    "admission",  # C13: /api/admission — lanes, download cap and job queues (diagnostics)
    "retstats",  # HRH return distribution, STAT return / risk statistics
    "fisearch",  # SRCH fixed-income search, COMB bond comparables (PBQuant × BQuant gaps)
    "orderbook",  # DOM market depth, TAS time & sales: Hyperliquid l2Book / recentTrades (DEMO3 = FIXTURE book)
    "logos",  # /api/logo/<ticker>: brapi company logo for the UI marks (cached image, never for ASK)
    "livetv",  # TV: what a saved YouTube channel is broadcasting now (/api/tv/resolve)
    "aipanels",  # AIP: AI panels built by ASK from a spec, saved and refreshed without AI (AF-3)
    "aimemory",  # /api/ai/memory: ASK memory notes the user saved (AF-5.1)
    "aireports",  # /api/ai/report: research reports written by specialist agents (AF-5.2, docs/ai-reports.md)
    "aicolumns",  # W formula columns: /api/monitor/formulas, /api/ai/column draft (AF-5.3, docs/ai-columns.md)
    "aiwatch",  # /api/ai/watch: AI watchers — filing digests, scheduled runs, inbox (AF-5.4, docs/ai-watchers.md)
    "earnmatrix",  # EM: earnings matrix — one figure by fiscal quarter × year, growth, multiples inputs (EM-1)
    "eeg",  # EEG: earnings estimates graph — consensus per fiscal period over time vs price (EEG-1)
    "ee",  # EE: earnings & estimates — last/next report, consensus vs actuals, coverage, review (EE-1)
    "analyst",  # ANR + DES/W/COMP: Yahoo analyst consensus, recommendations, targets, rating changes (EE-2)
    "krnsx",  # KRNS: tone history, statement redline, chokepoints, signal strip, brief (KA-1, docs/krns-ai-plan.md)
    "forensic",  # THEMIS: accounting forensics — accruals, working capital, cash conversion, restatements (KA-2)
    "debate",  # ATHENA: investment-committee debate — /api/debate, /api/debate/run, /api/debate/<ticker> (KA-3)
    "qrank",  # PLUTO: quantamental rank over a B3 index preset (KA-4)
    "atlas",  # ATLAS: macro → equity map — betas to rates, dollar, oil; behaviour by cycle phase (KA-5)
    "dcfxlsx",  # DCF → .xlsx model with live formulas (KA-6)
    "factorbench",  # BENCH: factor-test bench — rank IC, decay, quantiles, turnover, costs, overfitting (KA-10)
    "ernnote",  # CLIO: post-result earnings note — the result sheet and the AI note on a click (KA-11)
    "sentiment",  # PHEME: lexicon sentiment per ticker over time, own archive (KA-12)
    "analogues",  # MNEME: event analogues — similar past setups and what followed (KA-13)
    "btcritic",  # RBT: AI critique of a back-test result on a click (KA-14)
    "screenparse",  # DELPHI: describe a screen → GEQS / XSCR spec (AI on a click), run through the engine (KA-15)
    "primer",  # GAIA: industry primer — sector aggregates of an index preset, AI narrative on a click (KA-16)
    "hermes",  # HERMES: the daily KRNS brief delivered to the inbox (KA-17)
    "argos",  # ARGOS: thesis monitor — signals per open thesis, AI check on a click (KA-9, docs/krns-ai-plan.md)
    "overfit",  # back-test validation: PSR, deflated Sharpe, MinTRL, PBO (POST /api/overfit, stores nothing; KA-7)
    "home",  # HOME: start-of-day screen — P&L, alerts since last seen, today's calendar + earnings, top news (H1)
    "aitrace",  # PBB-01: local privacy-sanitised task telemetry (/api/ai/telemetry*)
    "capabilities",  # PBB-02..04: semantic capability catalogue, availability check & intent retriever
    "wsops",  # PBB-10: validated incremental workspace operations (/api/ai/workspace/preview|apply)
    "bi",  # BI: research feed, taxonomy, industry dashboards, key data, directory, podcasts (BF-1)
    "bnef",  # BNEF: energy-transition research, data and tools on public sources (BF-1)
    "commcurve",  # COMM / CT / CCRV / CFVL: commodity products, listed contracts, futures curves, fair values (BF-2)
    "gasflows",  # LINE: commodity flows - ENTSOG gas flows and other real flow pages (BF-2)
    "datasets",  # DSET: dataset library with pivots (BF-2)
    "fxfc",  # FXFC: FX forecasts - official surveys, forwards, models and their measured accuracy (BF-2)
    "fxvol",  # FXFM / FXIP 92 / ALLQ: FX implied and realized volatility, distributions (BF-2)
    "fxratings",  # CRPR: sovereign ratings (BF-2)
    "sdr",  # SDRV: swap data repository volumes - DTCC public dissemination (BF-2)
    "docsearch",  # DS / DOCV: document search (EDGAR full text, CVM, local corpus), readable text of a document (BF-2)
    "chartfields",  # CHART: field catalogue, field history, chart events (BF-3)
    "newspages",  # TOP / FIRS / NSE: sections, key themes, saved searches, story access (BF-3)
    "wsboards",  # WEI breadth, WSL sample worksheets, WLIB versions (BF-3)
    "bidask",  # security header: best bid / ask of public sources (Coinbase, Hyperliquid book, AwesomeAPI)
    "compfree",  # COMP without brapi Pro: TradingView peers, TTM or filings basis
    "mgmt",  # MGMT: officers, board, committees and pay (CVM FRE; Yahoo / SEC Form 4 elsewhere)
    "mt5feed",  # MT5: B3 quote / book / ticks / bars from the user's own MetaTrader 5 terminal (pack realtime, read-only)
    "sectorkpi",  # SKPI: Brazilian regulator sector KPIs (SUSEP, ANAC, ANS, ANATEL, ANP E&P, CONAB)
    "ratescredit",  # BANKS, FEDM, TRACE
    "gdelt_api",  # GDELT DOC 2.0: global news volume, tone and titles/links (NSIG / NEWS global coverage)
    "deribit_api",  # DVOL + BTC/ETH IVS: Deribit public options, DVOL index, HV, futures curve & basis
    "attention",  # ATTN + NSIG: Wikimedia Pageviews attention proxy per company
    "secmaster", "cnpjdb", "govcontracts", "co2",  # IDS identifier map + LEI tree, CNPJ registry/QSA/group, GOVC, CO2 (DG-4)
    "pricing",  # CDSW, SWPM, /api/qlbond (BOND/YAS QuantLib engine, DEB), /api/ovx (OVML exotics) — pricing pack (DG-7)
    "pdfx",  # TBLX/DOCS tables, DDIS debt maturities, RATG layout parse (/api/ipe/parse) — pdf pack (DG-7)
    "tsstore",  # TSSTORE: local time-series store and its collector — status, stored bars, settings (PL-1)
    "pushserver",  # PL-3: /api/push/stream, /api/push/subs, /api/push/status — push channel (docs/push.md)
    "cloudsync",  # personal data in the account: encrypted backup + one-machine-at-a-time sync (/api/cloud/*)
    "splc",  # SPLC: supply chain map — SEC XBRL customer concentration (own + reverse), 13F, 13D/G, CVM FRE, peers, AI reading
    "brapi_mfx_routes",
    "company",  # brapi v2 company data: FIN statements brapi-first, control, fundamentals, ownership network, revenue sources
    "brapitickers",  # brapi v2 tickers / resolve / renames / coverage / dictionary, stocks routes, LEDGER ticker check
    "funds2",  # brapi v2 funds/ETFs: holdings, exposure, holders, crowding, index composition, screener; LOOK look-through
    "portview",  # PORT Visão geral / HOME Carteira hoje: cached look-through, events, news, currency, income, derivatives
    "pbquant",  # BQNT / BQAP: PBQuant Desktop — the Jupyter server from the pbquant pack (docs/pbquant.md)
    "pbq_projects",  # PBQuant Desktop: projects, snapshots, examples catalogue, published apps (docs/pbquant.md)
    "pbq_share",  # PBQuant apps shared with named colleagues through the account (docs/pbquant-sharing.md)
    "tev", "optask", "scengrid",  # TEV active risk (PBB-BR1 factor model), POPT optimization tasks, SCEN historical grid
    "bt_engine",  # BT <GO>: composable multi-factor backtesting, optimizer, Pareto frontier and Monte Carlo engine
    "geomap",  # MAPS <GO>: Global Perspectives geospatial infrastructure, trade flows, risk zones and spatial analysis
    "pbq_assistant",  # PBQuant Assistant: the AI panel beside a notebook (POST /api/ai/pbq; docs/pbquant.md)
    # RMS research management (docs/rms.md): store + fields, search, Office capture, pipeline/tearsheet, ASK pack
    "rms", "rmssearch", "rmsoffice", "rmsviews", "rmsask",
    "allocation",  # ALOC model portfolios: target allocation, drift, read-only rebalance (docs/target-allocation.md)
    "datawire",  # FIRS Data Wire: template stories from public data (GET /api/datawire, POST /api/datawire/run)
    "briefing",  # BRIEF: the morning brief — editions, archive, settings, build (NT-2)
    "newstrends",  # NTRD: news trends (news/social sentiment, volume, velocity, reader activity) + socialfeed poller
    "aiod",  # AIOD: automated security summary — template text (pt/en) over prices, peer group, index, estimates, lending, headlines; AI paragraph only on a click
    "regs",  # REGS: regulatory feeds, BI mirrors, press, subscriptions (docs/regs.md)
    "regs_brief",  # REGS: AI briefing note (POST /api/ai/regs/brief) and official document text (GET /api/regs/doc/<key>)
    "wma", "ecfc", "ectr", "wes", "ecocal", "fedsent",  # WMA, ECFC, ECTR, ECST, ECO extras, FEDS (econ analyzers)
    "spend",  # SMF panels: category spending panels (Census/FRED, CARTS, Visa, Stone, PMC, Pix, NY Fed EHI) (/api/spend/*)
    "smfeeds",  # SMF: PersonalBB Second Measure, licensed panel feeds (own SQLite state/smf/panel.sqlite) (/api/smf/*)
    "lab",  # Versioned research runs, private POST API
    "altd",  # ALTD: alternative data per company: datasets, QTD, KPI correlation, trend, inflection (docs/altd.md)
    "dockpi",  # KPI, GUID, COV, CL: operating KPIs, guidance, covenants and contingencies read by the AI in releases (docs/dockpi.md)
    "ddm",  # DDM: three-stage dividend discount model
    "pebd",  # PEBD: P/E, P/B, EV/EBITDA, P/S bands
    "pfp",  # PFP: point and figure chart
    "mrgc",  # MRGC: merger simulation, accretion / dilution
    "kpisector",  # IFS: industry KPI table across TradingView peers from dockpi's AI readings; POST starts the sector reading job
    "hsx",  # HSN/HSP/SGP: normalised, percentage and statistical (hedge-ratio, z-score) spreads of two securities
    "rvc",  # RVC/RVH: relative value scatter and histogram on COMP's peers
    "mgf",  # MGF: graph financials, fundamentals over time with peers
    "newsthemes",  # NI/MCN: thematic news channels (dictionary, opt-in AI batches) and the user's custom channels
    "newsread",  # TNI/STNI/MNI/READ/NRR/NZPD/NSEH/GPMR: top stories by press coverage, reading and search history
    "sectorai",  # BI VIEW: AI analyst view per industry over public inputs, each item citing them; POST generates on click
    "gfields",  # GFLD/MGR/RG/GR/GRET: fields over time with bands, pairs and compared changes
    "irr",  # IRR: return rankings of an index, market or W list
    "volskew",  # SKEW/VCMP: skew term structure and smiles; implied vs realised volatility
    "hsxi",  # HSE/SGIP/ISGP: intraday spreads of two securities
    "volat",  # VAT/VBAR: volume at time and volume bars by interval
    "chartpat",  # LTEC/CTEC: chart patterns on one security and across an index (scan job)
    "fiireit",  # FIIs as listed real estate / REITs: classes, FFO, cap rate, spread vs NTN-B (docs/fiireit.md)
    "reitus",  # US listed REITs under the FII metric contract (docs/reitus.md)
    "fiidocs",  # FII documents on B3 Fundos.NET for the AI reader (docs/fiidocs.md)
    "agri", "barge", "commrv", "commexp", "fxfix",  # AGRI/CCAL, BARG, CRVP, AGEX, FXFIX/BDXY/XNDF
    "rfr", "fwcm", "ilbe", "coc", "sovm", "dlib",  # RFR/BTMM, FWCM/GC3D/ICVS, ILBE, COC/HZ1/ASW/PDH1/YLDH, SOVM/WIR, DLIB
    "cbpanel", "fomsdiff", "fcicli", "countrypanel", "eqrp", "wfii", "survfc", "cpfc",  # central banks, conditions, countries, forecasts
    "energyprices", "energystats", "powermarket", "carbonmarket", "opecmarket", "biofuels", "stormwatch", "countryreport", "energyboard", "swapcurves", "ratefut", "sovratings", "sovrisk", "worldmkts", "pmiboard", "byfc", "islm", "oecdboard", "bbt", "ddishist", "indstats", "secsegments", "commresearch", "techsummary", "fxintraday", "fxbasis", "fxndf", "fxem", "fxecr", "oas", "pxam", "bondrv", "strnotes", "nim", "muni", "powerflows", "solarpv", "emissions", "esg",  # energy screens (docs/energy.md)
)


def _provider(name: str):
    return _OWN_ROUTES.get(name) or importlib.import_module(f".{name}", __package__)


def _collect(attr: str) -> list:
    return [route for name in ROUTE_MODULES for route in getattr(_provider(name), attr, ())]


# Module-level lists: apidoc, ai and tests read them, and tests patch them.
ROUTES_GET = _collect("ROUTES_GET")
ROUTES_POST = _collect("ROUTES_POST")


# ------------------------------------------------------------------ dispatch

_LITERAL_HEAD = re.compile(r"\^?/api/([A-Za-z0-9_-]+)(?:/(?![?*+{])|\$\Z)")


def first_segment(pattern: str) -> str | None:
    """The literal first segment after /api/ of every path the pattern matches, or None when the pattern does not
    pin one down (an alternation, a quantified or partial segment, inline flags…)."""
    m = None if "|" in pattern else _LITERAL_HEAD.match(pattern)
    return m.group(1) if m else None


class RouteTable:
    """Routes grouped by the first path segment after /api/: a request is tried only against its own group plus
    the patterns without a literal segment, in list order — the same answer as scanning the whole list."""

    def __init__(self, routes: list):
        self.routes, self.size = routes, len(routes)
        compiled = [(re.compile(p), fn, first_segment(p)) for p, fn in routes]
        self._unpinned = [(rx, fn) for rx, fn, seg in compiled if seg is None]
        self._groups = {seg: [(rx, fn) for rx, fn, s in compiled if s in (seg, None)]
                        for seg in {s for *_, s in compiled if s is not None}}

    def match(self, path: str) -> tuple | None:
        """(handler, groups) of the first matching route, or None."""
        hit = self.match_route(path)
        return hit[:2] if hit else None

    def match_route(self, path: str) -> tuple | None:
        """(handler, groups, pattern) of the first matching route, or None."""
        # '$' also matches before one trailing newline (a decoded %0A), so that newline is not part of the segment.
        seg = path[5:].split("/", 1)[0].removesuffix("\n") if path.startswith("/api/") else None
        for rx, fn in self._groups.get(seg, self._unpinned):
            if m := rx.match(path):
                return fn, m.groups(), rx.pattern
        return None


_tables: dict[str, RouteTable] = {}


def _match(method: str, routes: list, path: str, with_pattern: bool = False) -> tuple | None:
    table = _tables.get(method)
    if table is None or table.routes is not routes or table.size != len(routes):
        table = _tables[method] = RouteTable(routes)  # first request, or the list was patched / extended
    return table.match_route(path) if with_pattern else table.match(path)


# ------------------------------------------------------------------ request guard

def _loopback_host(host: str | None) -> bool:
    host = (host or "").strip().lower()
    name = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
    return name in ("127.0.0.1", "localhost", "::1")


def _origin_of(url: str | None) -> str | None:
    parts = urllib.parse.urlsplit((url or "").strip())
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme and parts.netloc else None


def refusal(headers) -> str | None:
    """Why this worker must answer 403 instead of serving the request, or None.

    Host must name the loopback: a page that rebinds its own domain to 127.0.0.1 (DNS rebinding) still sends that
    domain in Host, so it gets nothing back — not the ledger, the cache or the QL console.
    Browsers mark a request started by another site's page Sec-Fetch-Site: cross-site. It is served only when its
    Origin, or the origin of its Referer (an iframe navigation carries no Origin), is this app; so other sites cannot
    spend source quotas or start work with plain GETs either. Requests without the header (curl, Excel WEBSERVICE,
    notebooks) and same-origin / same-site / typed-in (none) ones pass; the Vite proxy forwards the page's
    same-origin."""
    if not _loopback_host(headers.get("Host")):
        return "host not allowed"
    if (headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site" and \
            headers.get("Origin") not in ALLOWED_ORIGINS and _origin_of(headers.get("Referer")) not in ALLOWED_ORIGINS:
        return "cross-site request not allowed"
    return None


# ------------------------------------------------------------------ server

HTTP_THREADS_DEFAULT = 16
UPLOAD_MAX_BYTES = 600 * 1024 * 1024
UPLOAD_SPOOL_BYTES = 8 * 1024 * 1024  # a larger body is written to a temp file as it arrives
_CHUNK = 1024 * 1024


def http_threads() -> int:
    """Request threads: PERSONALBB_HTTP_THREADS (1–256), default 16."""
    try:
        n = int(os.environ.get("PERSONALBB_HTTP_THREADS") or HTTP_THREADS_DEFAULT)
    except ValueError:
        return HTTP_THREADS_DEFAULT
    return max(1, min(n, 256))


class Server(HTTPServer):
    """Answers on fixed pools of threads instead of a new thread per request: concurrency stays bounded, and each
    thread keeps its sqlite connection. C13 (admission.py, docs/admission.md): a connection goes to a lane by its
    request line — fast (health, job polling), stream (model calls), cpu (simulations) or general (`threads`) —
    and waits in that lane's bounded queue while its threads are busy; a full queue answers 503 + Retry-After.
    Responses keep the HTTP/1.0 close-after-response semantics, which the NDJSON streams rely on to end."""

    # Windows SO_REUSEADDR lets a second worker bind the same port and share it silently: fail instead.
    allow_reuse_address = os.name != "nt"
    request_queue_size = 128  # kernel backlog: the accept loop only hands connections over, a burst must not be refused

    def __init__(self, address, handler, threads: int | None = None):
        self._admission = None
        self._threads: list[threading.Thread] = []  # set before binding: a failed bind calls server_close()
        self.push = None  # PL-3: the push broadcaster (its thread starts with the first push connection)
        super().__init__(address, handler)
        self._admission = admission.Intake(self._serve_one, self.shutdown_request, threads or http_threads(),
                                           origins=ALLOWED_ORIGINS, idle_timeout=lambda: handler.timeout,
                                           on_thread_exit=store.close)
        self._threads = self._admission.threads
        self.push = pushserver.Broadcaster()

    def process_request(self, request, client_address):
        self._admission.accept(request, client_address)

    def _serve_one(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)

    def server_close(self):
        super().server_close()
        if self.push is not None:
            self.push.close()  # PL-3: bye to every push client, sockets closed, thread joined
        if self._admission is not None:
            self._admission.close()


class Handler(BaseHTTPRequestHandler):
    server_version = f"PersonalBBWorker/{__version__}"
    # A connection that never sends its request (a browser's speculative preconnect) frees its thread after this.
    timeout = 60

    def log_message(self, fmt, *args):  # quieter console; the shell probes /api/health every 3 s (worker.log)
        if config.MODE != "fixtures" and not getattr(self, "path", "").startswith("/api/health"):
            # The request line (and send_error messages quoting it) may carry ?token=…/api_key=…: masked first.
            from .redaction import redact_url
            super().log_message(fmt, *(redact_url(a) if isinstance(a, str) else a for a in args))

    def _cors(self):
        origin = self.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send(self, status: int, payload):
        # NaN/±Inf become null (and are logged) on every route, contracted or not: never the invalid NaN token (C08).
        body = contracts.dumps(payload, urllib.parse.urlsplit(getattr(self, "path", "") or "").path).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if status in (429, 503) and isinstance(payload, dict) and payload.get("retry_after"):  # C13: busy, not broken
            self.send_header("Retry-After", str(payload["retry_after"]))
        self._cors()
        self.end_headers()
        admission.answered()  # C13: the client hanging up after this is the normal end, not a cancellation
        self.wfile.write(body)

    def _send_raw(self, raw):
        self.send_response(200)
        self.send_header("Content-Type", raw.content_type)
        self.send_header("Content-Length", str(len(raw.body)))
        for k, v in raw.headers.items():
            self.send_header(k, v)
        self._cors()
        self.end_headers()
        admission.answered()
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
        admission.current_token().on_cancel(stream.cancel)  # C13: the client left while nothing was being written
        try:
            for ev in stream.events:
                self.wfile.write((contracts.dumps(ev, urllib.parse.urlsplit(self.path).path) + "\n").encode("utf-8"))
                self.wfile.flush()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            stream.cancel()
        except Exception as e:
            traceback.print_exc()
            msg = f"{e.source}: {getattr(e, 'detail', None) or e}" if isinstance(e, SourceError) else str(e)
            ev = {"type": "error", "error": msg}
            if isinstance(e, ai.ConsentRequired):  # AF-5.0: the UI asks for consent on this code
                ev["code"] = e.code
            try:
                self.wfile.write((json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8"))
            except OSError:
                pass
        finally:
            admission.answered()  # the stream is over: the connection closing now is its normal end

    def _run(self, fn, *args):
        try:
            out = fn(*args)
            if isinstance(out, pushserver.Attach):  # PL-3: the socket goes to the push broadcaster
                return out.take(self)
            if isinstance(out, docviewer.Raw):
                return self._send_raw(out)
            if isinstance(out, ai.Stream):
                return self._send_stream(out)
            if self.command == "GET":  # versioned contracts (C08, contracts/): stamp + validate the routes they cover
                out = contracts.respond(urllib.parse.urlsplit(self.path).path, out, getattr(self, "_route_pattern", None))
                out = manifest.attach(self.path, out)  # C12: execution manifest of contracted answers
            self._send(200, out)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, admission.Cancelled):
            return  # the UI cancelled the request (panel re-rendered); nothing to report
        except admission.Busy as e:  # C13: a job quota (429) or a saturated limit (503), with Retry-After
            self._send(e.status, e.payload)
        except SourceError as e:
            if getattr(e, "saturated", False):  # C13: the worker's own download cap, not the provider
                return self._send(503, {"error": str(e), "source": e.source, "busy": True,
                                        "retry_after": max(1, int(e.retry_after or 5))})
            self._send(502, {"error": str(e), "source": e.source, "status": e.status})
        except store.SchemaReadOnly as e:  # a newer schema: this worker opened the database read-only (C11)
            self._send(409, {"error": str(e), "read_only": True, "schema": store.compat_summary()})
        except (ValueError, KeyError, LookupError) as e:
            status, payload = getattr(e, "status", None), getattr(e, "payload", None)
            if isinstance(status, int) and 400 <= status < 500 and isinstance(payload, dict):  # mcp.HttpError (403/404/429)
                return self._send(status, payload)
            self._send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})
        finally:
            conn = getattr(store._local, "conn", None)
            if conn is not None and conn.in_transaction:
                try:
                    conn.rollback()
                except Exception:
                    pass

    def _refused(self) -> bool:
        reason = refusal(self.headers)
        if reason:
            self._send(403, {"error": reason})
        return reason is not None

    def do_OPTIONS(self):
        if self._refused():
            return
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if self._refused():
            return
        url = urllib.parse.urlsplit(self.path)
        if not license.allowed(url.path):
            return self._send(401, {"error": "entre com seu usuário e chave / sign in first", "login": True})
        q = dict(urllib.parse.parse_qsl(url.query))
        hit = _match("GET", ROUTES_GET, url.path, with_pattern=True)
        # encodeURIComponent turns '^BVSP' into '%5EBVSP', which no [...^] ticker class matches: retry decoded.
        if hit is None and (dec := urllib.parse.unquote(url.path)) != url.path:
            hit = _match("GET", ROUTES_GET, dec, with_pattern=True)
        if hit is None:
            return self._send(404, {"error": f"no route {url.path}"})
        fn, groups, self._route_pattern = hit  # the pattern picks the response contract (C08)
        self._run(fn, q, *groups)

    def _content_length(self) -> int:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("invalid Content-Length") from None
        if n < 0:
            raise ValueError("invalid Content-Length")
        if n > UPLOAD_MAX_BYTES:
            raise ValueError("upload too large")
        return n

    def _body(self) -> bytes:
        n = self._content_length()
        data = self.rfile.read(n)
        if len(data) < n:
            raise ValueError("request body truncated")
        admission.body_consumed()  # C13: from here on, readable bytes on the socket mean the client left
        return data

    def _upload(self):
        """The request body as a file at position 0: in memory up to UPLOAD_SPOOL_BYTES, then on disk, so a large
        upload is never held in memory while it arrives. The caller closes it (the temp file goes with it)."""
        left = self._content_length()
        f = tempfile.SpooledTemporaryFile(max_size=UPLOAD_SPOOL_BYTES)
        try:
            while left:
                chunk = self.rfile.read(min(left, _CHUNK))
                if not chunk:
                    raise ValueError("request body truncated")
                f.write(chunk)
                left -= len(chunk)
            f.seek(0)
            return f
        except BaseException:
            f.close()
            raise

    def _import_cotahist(self) -> dict:
        with self._upload() as f:
            return cotahist.import_bytes(f.read(), self.headers.get("X-Filename") or "")

    def _rms_upload(self) -> dict:
        """One research file as the raw body (X-Filename: URL-encoded name): imported as a new RMS document, or
        attached to ?doc_id= (rmsoffice.upload)."""
        from . import rmsoffice
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        with self._upload() as f:
            return rmsoffice.upload(f.read(), self.headers.get("X-Filename") or "", query)

    def do_POST(self):
        if self._refused():
            return
        path = urllib.parse.urlsplit(self.path).path
        # Browsers always send Origin on cross-site POSTs: refuse any page that is not this app,
        # so a website cannot write keys, ledger entries or imports into the local worker.
        origin = self.headers.get("Origin")
        if origin and origin not in ALLOWED_ORIGINS:
            return self._send(403, {"error": "origin not allowed"})
        if not license.allowed(path):
            return self._send(401, {"error": "entre com seu usuário e chave / sign in first", "login": True})
        # Inline routes keep the `return self._run(lambda: ...)` shape: apidoc reads them from this source.
        if path == "/api/import/cotahist":
            return self._run(lambda: self._import_cotahist())
        if path == "/api/rms/upload":
            return self._run(lambda: self._rms_upload())
        if path == "/api/ledger":
            return self._run(lambda: ledger.add(json.loads(self._body() or b"{}")))
        m = re.match(r"^/api/ledger/(\d+)/reverse$", path)
        if m:
            return self._run(lambda: ledger.reverse(int(m.group(1))))
        hit = _match("POST", ROUTES_POST, path)
        if hit is None:
            return self._send(404, {"error": f"no route {path}"})
        fn, groups = hit
        self._run(lambda: fn(json.loads(self._body() or b"{}"), *groups))


def _start_pollers():
    from . import nse  # an NSE index of an older version may hold watch-list rows: dropped now, rebuilt lazily
    threading.Thread(target=nse.boot, daemon=True, name="nse-boot").start()
    threading.Thread(target=_warm_universe, daemon=True).start()
    manifest.warm()  # C12: build id and code hash in the background, so no request waits on them
    newsfeed.start_poller()
    from . import bi_feed
    bi_feed.start_poller()  # BI: public research feeds, first poll 90 s after boot (no-op in fixtures mode)
    from . import newspages
    newspages.start_poller(90.0)  # TOP / FIRS international RSS feeds (world-poller; no-op in fixtures mode)
    from . import regs
    regs.start_poller()  # REGS: regulatory feeds + BI mirrors, first pass 120 s after boot (no-op in fixtures mode)
    alerts.start_poller()
    aircraft.start_poller()
    ivhist.start_poller()  # daily ATM-IV snapshot for watched B3 underlyings
    debentures.start_poller()  # ANBIMA 5-day file every 6 h -> local history
    salt.start_poller()
    backup.start_poller()  # daily copy of the state databases
    from . import cloudsync
    cloudsync.start_poller()  # account backup/sync of the user's own data (only once turned on here)
    cachegc.start_poller()  # raw download / kv cache size limit
    from . import surprise
    surprise.start_poller()  # SURP: CAL consensus snapshots before each release (every 15 min)
    from . import aiwatch
    aiwatch.start()  # AF-5.4: filing digests and scheduled AI runs (nothing in a test/dev profile)
    from . import hermes
    hermes.start()  # HERMES: the daily KRNS brief in the inbox (no-op in fixtures mode)
    from . import briefing
    briefing.start()  # BRIEF: the daily morning brief at the chosen hour (nothing in fixtures mode or a dev/test profile)
    from . import tsstore
    tsstore.start_poller()  # TSSTORE (PL-1): scheduled capture into the local store (nothing in a test/dev profile)
    from . import tsmirror
    tsmirror.start_poller()  # PL-2: store mirror (off until the user turns it on; nothing in a dev/test profile)
    from . import datawire
    datawire.start_poller()  # FIRS Data Wire: a round every 10 min (nothing in fixtures mode; Yahoo sweep, dividends and M&A only on demand in a dev/test profile)
    from . import altd_capture
    altd_capture.start_poller()  # ALTD: daily app / web / store / consensus capture (nothing in fixtures mode or a test/dev profile)


def main():
    admission.tune_interpreter()  # C13: 0.5 ms thread switch interval, so computing threads do not starve I/O ones
    _start_pollers()
    srv = Server((config.HOST, config.PORT), Handler)
    print(f"PersonalBB worker {__version__} on http://{config.HOST}:{config.PORT} mode={config.MODE} "
          f"state={config.STATE_DIR} threads={http_threads()}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
