"""EEG: earnings estimates graph — how the consensus for each fiscal period moved, against the share price.

Source: Yahoo Finance's analyst consensus (sources/yahoo.quote_summary; unofficial, personal use). For each period that
Yahoo calls 0q / +1q (current and next fiscal quarter) and 0y / +1y (current and next fiscal year) it gives the mean
EPS estimate now and 7, 30, 60 and 90 days ago, and today's revenue estimate. Every answer is also kept as a daily
snapshot (kv eeg:snap:<symbol>), so the history grows past Yahoo's 90 days for the names the user opens; a snapshot is
the value seen that day, never back-filled.

Points of a fixed period (one fiscal period, e.g. the quarter ending 2026-12-31): the snapshots, plus the trend points
dated (fetch date − N days); a snapshot wins on its own date.

Rolling (Q1, Q2, FY1, FY2 = the period that was 0q / +1q / 0y / +1y on each date): a snapshot records its own
relative labels, so it is exact. A trend point of today's 0q is used for dates on or after the last reported quarter's
release (before it, today's 0q was still +1q); today's 0y likewise after the last fiscal year's release, and +1q / +1y
follow the same rule. Without a known release date the trend points are used and a note says so.

Fiscal labels: the fiscal year ends in the month of defaultKeyStatistics.lastFiscalYearEnd (a 52/53-week year ending in
the first week of a month counts as the previous month). A period ending in month m belongs to FY = year (m <= FYE
month) or year + 1, quarter = ((m − FYE − 1) mod 12) // 3 + 1 — Apple's December quarter is Q1 FY of the next year.

Actuals vs estimates: Yahoo's last four reported quarters (earnings.earningsChart: actual and the consensus the day
before, report date). EPS only — Yahoo publishes no revenue estimate history.

Sector compare (compare=sector): the FY1 revision of the company vs the median revision of same-sector peers, each as
% change of its FY1 estimate since the oldest trend point (90 days). Peers: B3 — brapi Pro's asset list, same sector,
nearest market caps (comps.select_peers); US — the S&P 500 constituents of the same GICS sub-industry (Wikipedia),
the sector when fewer than 3. Other markets: none.
"""

import json
import math
import statistics
from datetime import date, timedelta

from . import config, fixtures, store
from .net import SourceError, now_iso
from .sources import yahoo

MODULES = ("earningsTrend", "earnings", "defaultKeyStatistics", "price")
TREND_AGO = (("current", 0), ("7daysAgo", 7), ("30daysAgo", 30), ("60daysAgo", 60), ("90daysAgo", 90))
REL = ("0q", "+1q", "0y", "+1y")
ROLL = {"0q": "Q1", "+1q": "Q2", "0y": "FY1", "+1y": "FY2"}
SNAP_KEEP_DAYS = 10 * 366
SECTOR_PEERS = 10
METRICS = ("eps", "revenue")


def _today() -> date:  # patched in tests
    return date.today()


def _raw(x):
    if isinstance(x, dict):
        x = x.get("raw")
    if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x):
        return float(x)
    return None


def _ts_date(x) -> str | None:
    v = _raw(x)
    return (date(1970, 1, 1) + timedelta(days=int(v // 86400))).isoformat() if v else None


# ------------------------------------------------------------------ symbol

def yahoo_symbol(ticker: str) -> tuple[str, str, str]:
    """(yahoo symbol, panel id, market) for a panel ticker. LookupError for ids without analyst estimates."""
    from . import markets
    raw = (ticker or "").strip().upper()
    if not raw:
        raise LookupError("informe um ticker / provide a ticker")
    r = markets.route(raw)
    if r is not None:
        if r.market == "US":
            return r.symbol.replace(".", "-"), r.id, "US"
        if r.market == "YF":
            if r.symbol.startswith("^") or "=" in r.symbol:
                raise LookupError(f"EEG não se aplica a {r.id}: só ações têm estimativas de analistas / EEG does not apply to {r.id}: only stocks have analyst estimates")
            return r.symbol, r.id, "YF"
        raise LookupError(f"EEG não se aplica a {r.id}: só ações têm estimativas de analistas / EEG does not apply to {r.id}: only stocks have analyst estimates")
    base = raw[:-3] if raw.endswith(".SA") else raw
    if not base.replace(".", "").isalnum():
        raise LookupError(f"ticker inválido: {raw} / invalid ticker: {raw}")
    return f"{base}.SA", base, "B3"


# ------------------------------------------------------------------ fiscal calendar

def fye_month(last_fy_end: str | None) -> int | None:
    if not last_fy_end:
        return None
    d = date.fromisoformat(last_fy_end)
    return (d.month - 2) % 12 + 1 if d.day <= 7 else d.month


def fiscal_label(end: str, kind: str, fye: int | None) -> dict:
    d = date.fromisoformat(end)
    m = fye or 12
    fy = d.year if d.month <= m else d.year + 1
    if kind == "y":
        return {"fy": fy, "q": None, "label": f"FY{fy % 100:02d}"}
    q = ((d.month - m - 1) % 12) // 3 + 1
    return {"fy": fy, "q": q, "label": f"Q{q} FY{fy % 100:02d}"}


# ------------------------------------------------------------------ parsing

def parse(res: dict, fetched: str) -> dict:
    """Compact view of a quoteSummary answer: periods (with trend points), actuals, fiscal year end, currency, name."""
    ks = res.get("defaultKeyStatistics") or {}
    price = res.get("price") or {}
    fye = fye_month(_ts_date(ks.get("lastFiscalYearEnd")))
    asof = date.fromisoformat(fetched[:10])
    periods = []
    seen = set()
    for tr in ((res.get("earningsTrend") or {}).get("trend") or []):
        rel, end = tr.get("period"), tr.get("endDate")
        if rel not in REL or not end:
            continue
        kind = "q" if rel.endswith("q") else "y"
        key = f"{end}{kind}"
        eps = tr.get("epsTrend") or {}
        rev = tr.get("revenueEstimate") or {}
        ea = tr.get("earningsEstimate") or {}
        cur = _raw(eps.get("current")) if eps else None
        if cur is None:
            cur = _raw(ea.get("avg"))
        rv = _raw(rev.get("avg"))
        if (cur is None and rv is None) or key in seen:  # Yahoo sends empty duplicates for some B3 names
            continue
        seen.add(key)
        pts = []
        for fld, ago in TREND_AGO:
            v = _raw(eps.get(fld)) if eps else None
            if v is None and ago == 0:
                v = cur
            if v is not None:
                pts.append({"date": (asof - timedelta(days=ago)).isoformat(), "value": v, "kind": "trend"})
        pts.sort(key=lambda p: p["date"])
        rev_ = tr.get("epsRevisions") or {}
        periods.append({
            "key": key, "rel": rel, "kind": kind, "end": end, **fiscal_label(end, kind, fye),
            "eps": {"current": cur, "low": _raw(ea.get("low")), "high": _raw(ea.get("high")),
                    "analysts": _raw(ea.get("numberOfAnalysts")), "year_ago": _raw(ea.get("yearAgoEps")),
                    "growth": _raw(tr.get("growth")),
                    "up_30d": _raw(rev_.get("upLast30days")), "down_30d": _raw(rev_.get("downLast30days")),
                    "points": pts},
            "revenue": {"current": rv, "low": _raw(rev.get("low")), "high": _raw(rev.get("high")),
                        "analysts": _raw(rev.get("numberOfAnalysts")), "year_ago": _raw(rev.get("yearAgoRevenue")),
                        "growth": _raw(rev.get("growth")),
                        "points": [{"date": asof.isoformat(), "value": rv, "kind": "trend"}] if rv is not None else []},
            "currency": eps.get("epsTrendCurrency") if eps else None,
        })
    actuals = []
    chart = ((res.get("earnings") or {}).get("earningsChart") or {}).get("quarterly") or []
    for q in chart:
        end = _ts_date(q.get("periodEndDate"))
        if not end:
            continue
        a, e = _raw(q.get("actual")), _raw(q.get("estimate"))
        actuals.append({"end": end, "reported": _ts_date(q.get("reportedDate")), "actual": a, "estimate": e,
                        "surprise": (a / e - 1) if a is not None and e not in (None, 0) and e > 0 else None,
                        "difference": (a - e) if a is not None and e is not None else None,
                        **fiscal_label(end, "q", fye)})
    actuals.sort(key=lambda r: r["end"])
    return {"periods": periods, "actuals": actuals, "fye_month": fye,
            "last_fy_end": _ts_date(ks.get("lastFiscalYearEnd")),
            "name": price.get("longName") or price.get("shortName"),
            "currency": price.get("currency") or next((p["currency"] for p in periods if p.get("currency")), None),
            "fetched": fetched}


# ------------------------------------------------------------------ snapshots

def _snap_key(symbol: str) -> str:
    return f"eeg:snap:{symbol.upper()}"


def load_snaps(symbol: str) -> dict:
    try:
        d = json.loads(store.kv_get(_snap_key(symbol)) or "null")
    except ValueError:
        d = None
    return d if isinstance(d, dict) and d.get("v") == 1 else {"v": 1, "days": {}}


def save_snap(symbol: str, view: dict) -> dict:
    """Record today's values (one row per day, the last fetch of the day wins) and return the whole store."""
    s = load_snaps(symbol)
    day = view["fetched"][:10]
    row = {p["key"]: {"rel": p["rel"], "eps": p["eps"]["current"], "revenue": p["revenue"]["current"]}
           for p in view["periods"]}
    if row:
        s["days"][day] = row
        cut = (date.fromisoformat(day) - timedelta(days=SNAP_KEEP_DAYS)).isoformat()
        s["days"] = {d: r for d, r in sorted(s["days"].items()) if d >= cut}
        try:
            store.kv_set(_snap_key(symbol), json.dumps(s, separators=(",", ":")))
        except Exception:  # noqa: BLE001 — a failed snapshot write never fails the panel
            pass
    return s


def merge_points(trend: list[dict], snaps: dict, key: str, metric: str) -> list[dict]:
    by = {p["date"]: p for p in trend}
    for d, row in snaps.get("days", {}).items():
        v = (row.get(key) or {}).get(metric)
        if v is not None:
            by[d] = {"date": d, "value": v, "kind": "snapshot"}
    return [by[d] for d in sorted(by)]


def _release_dates(view: dict) -> tuple[str | None, str | None]:
    """(last quarterly release, last fiscal-year release) from the actuals' report dates."""
    acts = [a for a in view["actuals"] if a.get("reported")]
    last_q = max((a["reported"] for a in acts), default=None)
    fy_end = view.get("last_fy_end")
    last_y = None
    if fy_end:
        fe = date.fromisoformat(fy_end)
        for a in acts:  # the quarter that closed the fiscal year (month-end vs a 52/53-week date)
            if abs((date.fromisoformat(a["end"]) - fe).days) <= 10:
                last_y = a["reported"]
    return last_q, last_y


def rolling(view: dict, snaps: dict, metric: str) -> tuple[dict, list[str]]:
    """{Q1|Q2|FY1|FY2: [{date, value, key, label, kind}]} and notes."""
    notes = []
    last_q, last_y = _release_dates(view)
    if not last_q:
        notes.append("data da última divulgação desconhecida: os pontos de tendência entram sem o corte de período")
    by_rel = {p["rel"]: p for p in view["periods"]}
    out: dict[str, dict[str, dict]] = {v: {} for v in ROLL.values()}
    for rel, name in ROLL.items():
        p = by_rel.get(rel)
        if not p:
            continue
        cut = last_q if rel.endswith("q") else (last_y or last_q)
        for pt in p[metric]["points"]:
            if cut and pt["date"] < cut:
                continue
            out[name][pt["date"]] = {**pt, "key": p["key"], "label": p["label"]}
    labels = {p["key"]: p["label"] for p in view["periods"]}
    fye = view.get("fye_month")
    for d, row in snaps.get("days", {}).items():
        for key, cell in row.items():
            name = ROLL.get(cell.get("rel"))
            v = cell.get(metric)
            if name and v is not None:
                label = labels.get(key) or fiscal_label(key[:-1], key[-1], fye)["label"]
                out[name][d] = {"date": d, "value": v, "kind": "snapshot", "key": key, "label": label}
    return {k: [v[d] for d in sorted(v)] for k, v in out.items()}, notes


# ------------------------------------------------------------------ prices

def prices(panel_id: str, since: date) -> tuple[list[dict], str | None, str | None]:
    """([{date, close}] raw closes from since, source, error)."""
    from .app import h_prices  # lazy: app imports this module
    years = max(1, math.ceil((_today() - since).days / 365.25) + 1)
    try:
        d = h_prices({"years": str(years)}, panel_id)
    except (SourceError, LookupError, ValueError) as e:
        return [], None, str(e)
    s = since.isoformat()
    out = [{"date": b["date"], "close": b["close"]} for b in d.get("bars") or [] if b.get("close") and b["date"] >= s]
    return out, " + ".join(d.get("sources") or []) or None, None


# ------------------------------------------------------------------ sector

def _peers(panel_id: str, market: str) -> tuple[list[str], dict]:
    if market == "B3":
        from . import comps
        from .sources import brapi_pro
        lst = brapi_pro.quote_list()
        peers, sel = comps.select_peers(panel_id, lst["stocks"], SECTOR_PEERS)
        return [f"{p}.SA" for p in peers], {"group": sel.get("sector"), "method": "brapi_sector"}
    if market == "US":
        from . import marketmap_us
        gics, err, _ = marketmap_us._gics()
        me = gics.get(panel_id.removesuffix(".US"))
        if not me:
            raise LookupError(err or f"{panel_id} não está no S&P 500 (lista GICS da Wikipédia): sem setor para comparar / {panel_id} is not in the S&P 500 (Wikipedia GICS list): no sector to compare")
        sub = sorted(t for t, r in gics.items() if r.get("sub") == me.get("sub") and t != panel_id.removesuffix(".US"))
        if len(sub) >= 3:
            return [t.replace(".", "-") for t in sub[:SECTOR_PEERS]], {"group": me.get("sub"), "method": "gics_sub"}
        sec = sorted(t for t, r in gics.items() if r.get("sector") == me.get("sector") and t != panel_id.removesuffix(".US"))
        return [t.replace(".", "-") for t in sec[:SECTOR_PEERS]], {"group": me.get("sector"), "method": "gics_sector"}
    raise LookupError("comparação setorial só para B3 (brapi Pro) e EUA (S&P 500) / sector comparison only for B3 (brapi Pro) and US (S&P 500)")


def _fy1_pct(view: dict) -> list[dict] | None:
    p = next((p for p in view["periods"] if p["rel"] == "0y"), None)
    pts = [x for x in (p or {}).get("eps", {}).get("points", []) if x["kind"] == "trend"]
    if len(pts) < 2 or not pts[0]["value"] or pts[0]["value"] <= 0:
        return None
    b = pts[0]["value"]
    return [{"date": x["date"], "value": (x["value"] / b - 1) * 100} for x in pts]


def sector(view: dict, panel_id: str, market: str, force: bool, company: list[dict] | None = None) -> dict:
    """`company`: the company's FY1 curve computed before snapshots were merged (else from `view`)."""
    errors = []
    company = company if company is not None else _fy1_pct(view)
    try:
        peers, sel = _peers(panel_id, market)
    except (LookupError, SourceError) as e:
        return {"error": str(e), "peers": [], "series": [], "company": company}
    used, curves = [], []
    for sym in peers:
        try:
            res, fetched, _ = yahoo.summary_cached(sym, MODULES, force)
            pv = parse(res, fetched)
            save_snap(sym, pv)
        except (LookupError, SourceError) as e:
            errors.append(f"{sym}: {e}")
            continue
        c = _fy1_pct(pv)
        if c:
            used.append(sym)
            curves.append({x["date"]: x["value"] for x in c})
    dates = sorted({d for c in curves for d in c})
    series = []
    for d in dates:
        xs = [c[d] for c in curves if d in c]
        if len(xs) >= 2:
            series.append({"date": d, "value": statistics.median(xs), "n": len(xs)})
    return {"group": sel.get("group"), "method": sel.get("method"), "peers": peers, "used": used, "series": series,
            "company": company, "errors": errors, "error": None if series else "nenhum par com estimativas no Yahoo / no peer with estimates on Yahoo"}


# ------------------------------------------------------------------ view

def _fixture_view() -> dict:
    today = _today()
    def pts(base, drift):
        return [{"date": (today - timedelta(days=a)).isoformat(), "value": round(base - drift * a / 90, 4), "kind": "trend"}
                for _, a in reversed(TREND_AGO)]
    periods = []
    for rel, end, kind, base, drift in (("0q", f"{today.year}-12-31", "q", 1.20, 0.08), ("+1q", f"{today.year + 1}-03-31", "q", 1.10, -0.04),
                                        ("0y", f"{today.year}-12-31", "y", 4.80, 0.20), ("+1y", f"{today.year + 1}-12-31", "y", 5.30, 0.10)):
        p = pts(base, drift)
        periods.append({"key": f"{end}{kind}", "rel": rel, "kind": kind, "end": end, **fiscal_label(end, kind, 12),
                        "eps": {"current": p[-1]["value"], "low": None, "high": None, "analysts": 8, "year_ago": None,
                                "growth": None, "up_30d": 1, "down_30d": 0, "points": p},
                        "revenue": {"current": 1e10, "low": None, "high": None, "analysts": 8, "year_ago": None, "growth": None,
                                    "points": [{"date": today.isoformat(), "value": 1e10, "kind": "trend"}]},
                        "currency": "BRL"})
    return {"periods": periods, "actuals": [], "fye_month": 12, "last_fy_end": None, "name": "Demo", "currency": "BRL",
            "fetched": now_iso()}


def view(ticker: str, q: dict | None = None) -> dict:
    q = q or {}
    force = str(q.get("refresh") or "") not in ("", "0")
    compare = (q.get("compare") or "periods").lower()
    try:
        years = max(1, min(30, int(q.get("years") or 3)))
    except ValueError:
        years = 3
    symbol, panel_id, market = yahoo_symbol(ticker)
    stale = False
    if panel_id == fixtures.TICKER or config.MODE == "fixtures":
        v, ingested = _fixture_view(), now_iso()
        snaps = {"v": 1, "days": {}}
    else:
        res, ingested, stale = yahoo.summary_cached(symbol, MODULES, force)
        v = parse(res, ingested)
        snaps = save_snap(symbol, v)
    if not v["periods"] and not v["actuals"]:
        raise LookupError(f"{symbol}: o Yahoo não tem estimativas de analistas para este ativo / {symbol}: Yahoo has no analyst estimates for this asset")
    company = _fy1_pct(v)  # trend points only, like the peers' curves
    for p in v["periods"]:
        for m in METRICS:
            p[m]["points"] = merge_points(p[m]["points"], snaps, p["key"], m)
    roll, notes = {}, []
    for m in METRICS:
        roll[m], n = rolling(v, snaps, m)
        notes += [x for x in n if x not in notes]
    days = sorted(snaps.get("days", {}))
    since = _today() - timedelta(days=int(years * 365.25))
    if days and days[0] < since.isoformat():
        since = date.fromisoformat(days[0])
    px, px_src, px_err = prices(panel_id, since)
    out = {
        "ticker": panel_id, "symbol": symbol, "market": market, "name": v["name"], "currency": v["currency"],
        "fye_month": v["fye_month"], "periods": v["periods"], "rolling": roll, "actuals": v["actuals"],
        "prices": px, "price_source": px_src, "price_error": px_err,
        "snapshots": {"count": len(days), "since": days[0] if days else None},
        "source": yahoo.LABEL, "ingested_at": ingested, "stale": stale, "notes": notes,
        "method": {"points": "média do consenso hoje e 7/30/60/90 dias atrás (Yahoo) + instantâneos diários guardados localmente",
                   "rolling": "Q1/Q2/FY1/FY2 = o período que era 0q/+1q/0y/+1y em cada data",
                   "fiscal": "ano fiscal pelo mês de lastFiscalYearEnd; trimestre contado a partir do início do ano fiscal"},
    }
    if compare == "sector":
        out["sector"] = sector(v, panel_id, market, force, company) if market in ("B3", "US") else {
            "error": "comparação setorial só para B3 e EUA / sector comparison only for B3 and US", "peers": [], "series": [], "company": company}
    return out


def h_eeg(q, ticker):
    return view(ticker, q)


ROUTES_GET = [(r"^/api/eeg/([A-Za-z0-9.\-]+)$", h_eeg)]
