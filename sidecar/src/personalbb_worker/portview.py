"""Portfolio overview: small, independent summaries of today's open LEDGER positions, for PORT's "Visão geral" strip,
EXPO's look-through KPIs and HOME's "Carteira hoje" card.

GET /api/portview?part=<part>[&days=][&hours=][&refresh=1] — one part per request, so the UI fills each block on its own
and one failing source only marks its own block. Every part is built from the module that owns the data (nothing new is
fetched here) and cached in kv (`portview:<part>:<positions signature>:…`) for a TTL per part: a trade changes the
signature, so the cache follows the ledger, and repeated opens of PORT / HOME do not spend brapi quota.

Parts:
  look    look-through (funds2.lookthrough, EXPO's valuation; brapi /funds/exposure, CVM CDA fallback): top issuers
          (direct + via funds), concentration by final issuer next to the holdings' own (HHI, effective N, top-1/5),
          sector / class / country of the final assets, coverage. `source_used` says brapi or fallback.
  events  next `days` (default 30, ≤ 120) of holdings' events: results dates (events.h_ern scope=portfolio: brapi
          earnings calendar, CVM IPE / SEC fallback) and proceeds (dvdcal.calendar: data-com and payment dates, amount
          per current share and as declared, receivable = amount × quantity held). Each source fails on its own.
  news    stories of the last `hours` (default 72) about the holdings (app.h_news scope=portfolio: brapi v2 news
          first, the local feed as fallback): count by brapi importance (1–5) and the top stories by importance.
  mix     economic currency (BDRs as USD, as EXPO) and asset class of the book (funds2._book: EXPO's valuation).
  income  fixed income and FIIs held (debentures.h_income_portfolio): next FII distribution, DY, P/VP; maturity and
          rate of debentures / Tesouro titles. Skipped (no request) when nothing held looks like one.
  derivs  options and futures held (long or short), with the expiry from the B3 code (options.infer_from_symbol, futures
          rules) — local only, no request; FUTOPT's Carteira view has the chains and greeks.

Every answer is personal (derived from the ledger): ai_exposure classifies the route as such.
"""

import hashlib
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import store
from .kvcache import cached
from .net import now_iso

PARTS = ("look", "events", "news", "mix", "income", "derivs")
TTL = {"look": 3 * 3600, "events": 3 * 3600, "news": 15 * 60, "mix": 30 * 60, "income": 3 * 3600, "derivs": 30 * 60}
TOP_ISSUERS = 40
TOP_NEWS = 8
DVD_MAX = 120   # dvdcal.MAX_TICKERS
_FUT = re.compile(r"^[A-Z0-9]{3}[FGHJKMNQUVXZ]\d{2}$")
_INCOME_LIKE = re.compile(r"^(TESOURO-.*|[A-Z]{4}\d{2,3}[A-Z]?)$")


def _net_positions() -> dict[str, dict]:
    """{ticker: {qty, currency}} summed over accounts, long or short (qty ≠ 0)."""
    from . import ledger
    out: dict[str, dict] = {}
    for p in ledger.positions()["positions"]:
        h = out.setdefault(p["ticker"], {"qty": 0.0, "currency": (p.get("currency") or "BRL").upper()})
        h["qty"] += float(p["qty"] or 0)
    return {t: h for t, h in out.items() if abs(h["qty"]) > 1e-9}


def signature(pos: dict[str, dict]) -> str:
    raw = ";".join(f"{t}:{round(h['qty'], 6)}" for t, h in sorted(pos.items()))
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _int(q: dict, key: str, default: int, lo: int, hi: int) -> int:
    v = str(q.get(key) or "")
    return max(lo, min(hi, int(v))) if v.isdigit() else default


# ------------------------------------------------------------------ parts

def part_look(q: dict, pos: dict) -> dict:
    from . import exposure, funds2
    d = funds2.lookthrough({"limit": str(TOP_ISSUERS), "refresh": q.get("refresh")})
    if d.get("empty"):
        return {"empty": True}
    keep = ("name", "symbol", "b3_symbols", "sector", "country", "weight", "value", "direct_weight", "indirect_weight",
            "via_inputs", "local")
    cov = d.get("coverage") or {}
    return {
        "value": d.get("value"), "n": d.get("n"), "funds_weight": d.get("funds_weight"), "as_of": d.get("as_of"),
        "companies": [{k: c.get(k) for k in keep} for c in (d.get("companies") or [])[:TOP_ISSUERS]],
        "companies_count": (d.get("totals") or {}).get("companies_count"),
        "concentration": d.get("concentration"),
        "direct_concentration": exposure.concentration([h.get("weight") or 0 for h in d.get("holdings") or []]),
        "by_sector": (d.get("by_sector") or [])[:20], "by_class": d.get("by_class") or [],
        "by_country": (d.get("by_country") or [])[:10], "sector_basis": d.get("sector_basis"),
        "overlap_count": len(d.get("overlap") or []),
        "coverage": {"resolved": cov.get("resolved"), "oldest_reference_date": cov.get("oldest_reference_date")},
        "unpriced": d.get("unpriced") or [], "excluded": d.get("excluded") or [],
        "source": d.get("source"), "source_used": d.get("source_used"), "brapi_error": d.get("brapi_error"),
    }


def _earnings(days: int) -> dict:
    from . import events
    d = events.h_ern({"scope": "portfolio", "days": str(days)})
    rows = [{"date": r["date"], "ticker": r["ticker"], "name": r.get("name"), "kind": r["kind"], "period": r.get("period"),
             "status": r.get("status"), "days": r.get("days"), "source": r.get("source")} for r in d.get("rows") or []]
    errs = d.get("errors") or {}
    return {"rows": rows, "source_used": d.get("source_used"), "brapi_error": d.get("brapi_error"),
            "errors": [f"{k}: {v}" for k, v in errs.items()] if isinstance(errs, dict) else list(errs)}


def _proceeds(tickers: list[str], days: int) -> dict:
    from . import dvdcal
    d = dvdcal.calendar(tickers[:DVD_MAX], back=0, ahead=days)
    keep = ("ticker", "name", "ex_date", "pay_date", "label", "rate", "rate_declared", "share_factor", "rate_basis",
            "status", "receivable", "currency", "yield")
    return {"rows": [{k: r.get(k) for k in keep} for r in d["rows"] if r["status"] != "pago"],
            "receivable": d.get("receivable"), "source": d.get("source"),
            "errors": [f"{e['ticker']}: {e['error']}" for e in d.get("errors") or []]}


def part_events(q: dict, pos: dict) -> dict:
    days = _int(q, "days", 30, 1, 120)
    longs = [t for t, h in sorted(pos.items(), key=lambda kv: -kv[1]["qty"]) if h["qty"] > 0]
    today = date.today()
    end = (today + timedelta(days=days)).isoformat()
    with ThreadPoolExecutor(max_workers=2) as pool:
        fe = pool.submit(_earnings, days)
        fd = pool.submit(_proceeds, longs, days)
        got = {}
        for name, fut in (("earnings", fe), ("proceeds", fd)):
            try:
                got[name] = fut.result()
            except Exception as e:  # noqa: BLE001 — one source down leaves the other one's dates
                got[name] = {"rows": [], "error": str(e) or type(e).__name__}
    items = []
    for r in got["earnings"]["rows"]:
        items.append({"date": r["date"], "type": "earnings", "ticker": r["ticker"], "kind": r["kind"],
                      "period": r.get("period"), "status": r.get("status"), "source": r.get("source")})
    for r in got["proceeds"]["rows"]:
        base = {"ticker": r["ticker"], "label": r.get("label"), "rate": r.get("rate"), "rate_declared": r.get("rate_declared"),
                "rate_basis": r.get("rate_basis"), "receivable": r.get("receivable"), "currency": r.get("currency")}
        if r.get("ex_date") and today.isoformat() <= r["ex_date"] <= end:
            items.append({**base, "date": r["ex_date"], "type": "ex"})
        if r.get("pay_date") and today.isoformat() <= r["pay_date"] <= end:
            items.append({**base, "date": r["pay_date"], "type": "pay"})
    order = {"earnings": 0, "ex": 1, "pay": 2}
    items.sort(key=lambda x: (x["date"], order[x["type"]], x["ticker"]))
    for x in items:
        x["days"] = (date.fromisoformat(x["date"]) - today).days
    return {"days": days, "today": today.isoformat(), "items": items, "earnings": got["earnings"], "proceeds": got["proceeds"],
            "counts": {k: sum(1 for x in items if x["type"] == k) for k in order}}


def part_news(q: dict, pos: dict) -> dict:
    from .app import h_news  # lazy: app imports this module
    hours = _int(q, "hours", 72, 1, 336)
    d = h_news({"scope": "portfolio", "hours": str(hours), "limit": "100"})
    rows = d.get("groups") or []
    by_imp = {str(i): 0 for i in range(1, 6)}
    for r in rows:
        imp = r.get("importance")
        if isinstance(imp, (int, float)) and 1 <= imp <= 5:
            by_imp[str(int(round(imp)))] += 1
    rated = sum(by_imp.values())
    top = sorted(rows, key=lambda r: (r.get("importance") or 0, bool(r.get("alert")), r.get("latest") or r.get("published_at") or ""),
                 reverse=True)[:TOP_NEWS]
    keep = ("id", "key", "title", "url", "publisher", "published_at", "latest", "tickers", "importance", "sentiment",
            "eventType", "alert", "outlets", "summary")
    return {"hours": hours, "total": len(rows), "by_importance": by_imp, "rated": rated,
            "high": sum(by_imp[k] for k in ("4", "5")),
            "top": [{k: r.get(k) for k in keep} for r in top],
            "source_used": d.get("source_used"), "brapi_error": d.get("brapi_error")}


def part_mix(q: dict, pos: dict) -> dict:
    from . import exposure, funds2
    book = funds2._book()
    if book.get("empty"):
        return {"empty": True}
    rows = book["rows"]
    lbl_c = lambda k, r: exposure.CURRENCIES.get(k, (k, k))  # noqa: E731
    lbl_k = lambda k, r: exposure.CLASSES.get(k, (k, k))  # noqa: E731
    return {"value": book["value"], "n": len(rows),
            "by_currency": exposure.aggregate(rows, lambda r: r.get("ccy"), lbl_c),
            "by_class": exposure.aggregate(rows, lambda r: r.get("asset_class"), lbl_k),
            "listing": exposure.aggregate(rows, lambda r: (r.get("currency") or "BRL").upper(), lambda k, r: (k, k)),
            "fx_note": book.get("fx_note"), "unpriced": book.get("unpriced") or [], "excluded": book.get("excluded") or []}


def part_income(q: dict, pos: dict) -> dict:
    from . import debentures, fii
    longs = [t for t, h in pos.items() if h["qty"] > 0 and h["currency"] == "BRL"]
    if not any(fii._FII.fullmatch(t) or _INCOME_LIKE.fullmatch(t) for t in longs):
        return {"rows": [], "none": True, "errors": []}
    d = debentures.h_income_portfolio({"scope": "portfolio"})
    rows = d.get("rows") or []
    today = date.today().isoformat()
    nxt = sorted((r for r in rows if r.get("kind") == "FII" and r.get("dividend")),
                 key=lambda r: r["dividend"].get("pay_date") or "")
    mats = sorted((r for r in rows if r.get("kind") != "FII" and (r.get("maturity") or "") >= today),
                  key=lambda r: r.get("maturity") or "")
    kinds: dict[str, int] = {}
    for r in rows:
        kinds[r.get("kind") or "?"] = kinds.get(r.get("kind") or "?", 0) + 1
    return {"rows": rows, "kinds": kinds, "next_distributions": nxt[:8], "next_maturities": mats[:8],
            "errors": d.get("errors") or [], "sources": sorted({r.get("source") for r in rows if r.get("source")})}


def part_derivs(q: dict, pos: dict) -> dict:
    from . import futures, options
    days = _int(q, "days", 30, 1, 365)
    today = date.today()
    rows = []
    for t, h in pos.items():
        if h["currency"] != "BRL":
            continue
        exp, kind, side = None, None, None
        if _FUT.fullmatch(t) and t[:3] in futures.RULES:  # a known contract root: HGLG11 is not a "HGL G11" future
            try:
                e = futures.expiry_for(t)
            except ValueError:
                e = None
            exp, kind = (e.isoformat() if e else None), "future"
        else:
            inf = options.infer_from_symbol(t, today)
            if inf:
                exp, kind, side = inf.get("expiration"), "option", inf.get("side")
        if not kind:
            continue
        n = (date.fromisoformat(exp) - today).days if exp else None
        rows.append({"ticker": t, "kind": kind, "side": side, "qty": h["qty"], "position": "short" if h["qty"] < 0 else "long",
                     "expiry": exp, "days": n, "soon": n is not None and 0 <= n <= days, "inferred": True})
    rows.sort(key=lambda r: (r["expiry"] or "9999", r["ticker"]))
    return {"days": days, "rows": rows, "soon": sum(1 for r in rows if r["soon"]), "none": not rows,
            "note": "Vencimento inferido pelo código B3 (opções: 3ª sexta ou Wn; futuros: regra do contrato)."}


_BUILD = {"look": part_look, "events": part_events, "news": part_news, "mix": part_mix, "income": part_income,
          "derivs": part_derivs}


def h_portview(q):
    """Portfolio overview block (PORT Visão geral, HOME Carteira hoje): one part of the open LEDGER positions, cached.

    q: part= look|events|news|mix|income|derivs; days= events / derivatives horizon (default 30); hours= news window
    (default 72); refresh=1 bypasses the cache"""
    part = (q.get("part") or "").lower()
    if part not in _BUILD:
        raise ValueError(f"part= {'|'.join(PARTS)}")
    pos = _net_positions()
    if not pos:
        return {"part": part, "empty": True}
    extra = f"{q.get('days') or ''}:{q.get('hours') or ''}"
    key = f"portview:{part}:{signature(pos)}:{date.today().isoformat()}:{extra}"
    built: dict = {}

    def build():
        built["data"] = _BUILD[part](q, pos)
        return built["data"]
    if q.get("refresh") == "1":
        try:
            store.kv_set(key, "")
        except sqlite3.OperationalError:
            pass
    try:
        data, ingested, stale = cached(key, TTL[part], build)
    except sqlite3.OperationalError:
        # the kv write lost a race with a long writer ("database is locked"): serve what was just built, uncached
        if "data" not in built:
            raise
        data, ingested, stale = built["data"], now_iso(), False
    return {**data, "part": part, "ingested_at": ingested, "stale": stale}


ROUTES_GET = [(r"^/api/portview$", h_portview)]
