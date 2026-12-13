"""EE: earnings & estimates — the last report, the next one, and what the analysts expect in between.

One Yahoo quoteSummary answer (sources/yahoo.quote_summary, the anonymous cookie + crumb session EEG opened; cached
SUMMARY_TTL) carries everything that is consensus:
  * calendarEvents — the next announcement date (isEarningsDateEstimate: not yet confirmed by the company);
  * earnings / earningsTrend / defaultKeyStatistics / price — parsed by eeg.parse (fiscal labels, the last four
    reported quarters' adjusted EPS actual vs the consensus the day before, the 0q/+1q/0y/+1y estimates); every answer
    also lands in EEG's daily snapshots (eeg.save_snap), so opening EE grows EEG's history too;
  * earningsTrend "+5y" — the long-term EPS growth (LTG) when Yahoo has it;
  * financialData / recommendationTrend — price, mean target, buy / hold / sell counts (this month);
  * summaryDetail — the provider's own trailing / forward P/E (shown only when ours cannot be computed).

Actuals on their stated basis: the adjusted EPS comes from Yahoo (its consensus is on that basis); revenue, net income,
operating profit (EBIT), EBITDA and GAAP EPS come from the filings — SEC XBRL (US) or CVM DFP/ITR (B3) — through
earnmatrix (EM), matched to Yahoo's quarter by period end (± 10 days, 52/53-week years). When a filing is missing the
revenue and net income of Yahoo's financialsChart stand in (marked "yahoo").

Point-in-time estimates for a reported period: Yahoo keeps only the EPS consensus of the day before. The revenue
estimate (and the EPS one when Yahoo has none) comes from EEG's own snapshots: the last one taken BEFORE the report
date — never a later one; none = "—".

P/E on the provider's (adjusted) basis: trailing 12M = price ÷ the last four reported quarters' EPS; forward 12M =
price ÷ the next twelve months' EPS, the current and next fiscal years' estimates weighted by the time left in the
current fiscal year.

Comps scorecard (/api/ee/<t>/comps, lazy: up to 10 more quoteSummary calls, shared with EEG's sector compare): the
last reported EPS surprise of the company against the same-sector peers' last surprises (B3: brapi Pro sector; US:
S&P 500 GICS sub-industry, see eeg._peers): rank, peers' median and how many it beat.
"""

import calendar
import statistics
from datetime import date, timedelta

from . import config, eeg, fixtures
from .net import SourceError, now_iso
from .sources import yahoo

# Shared with analyst.py (ANR, DES, W, COMP): one cached quoteSummary answer per symbol serves them all.
MODULES = ("earningsTrend", "earnings", "defaultKeyStatistics", "price", "calendarEvents", "financialData",
           "recommendationTrend", "summaryDetail", "upgradeDowngradeHistory")
FILED = (("SALES", "revenue"), ("NI", "net_income"), ("EBIT", "operating_profit"), ("EBITDA", "ebitda"),
         ("EPS", "eps_gaap"))
MATCH_DAYS = 10
PRICE_DAYS = 400
FILED_YEARS = {"US": 7, "B3": 5}  # fiscal years of filings (SEC: one download; CVM: one per year)

_raw = eeg._raw
_ts_date = eeg._ts_date


def _today() -> date:  # patched in tests
    return date.today()


# ------------------------------------------------------------------ pieces of the quoteSummary answer

def next_announcement(res: dict, today: date) -> dict | None:
    """{date, estimated} — the first calendarEvents date on or after today (Yahoo sends a window of one or two)."""
    e = (res.get("calendarEvents") or {}).get("earnings") or {}
    days = sorted(d for d in (_ts_date(x) for x in e.get("earningsDate") or []) if d)
    if not days:
        return None
    nxt = next((d for d in days if d >= today.isoformat()), None)
    if nxt is None:
        return None
    est = e.get("isEarningsDateEstimate")
    return {"date": nxt, "end_window": days[-1] if len(days) > 1 and days[-1] != nxt else None,
            "estimated": bool(est) if isinstance(est, bool) else None}


def coverage(res: dict) -> dict:
    fd = res.get("financialData") or {}
    trend = ((res.get("recommendationTrend") or {}).get("trend")) or []
    cur = next((r for r in trend if r.get("period") == "0m"), trend[0] if trend else None)
    def n(k):
        v = _raw((cur or {}).get(k))
        return int(v) if v is not None else 0
    buy, hold, sell = n("strongBuy") + n("buy"), n("hold"), n("sell") + n("strongSell")
    return {"buy": buy if cur else None, "hold": hold if cur else None, "sell": sell if cur else None,
            "price": _raw(fd.get("currentPrice")), "target_mean": _raw(fd.get("targetMeanPrice")),
            "target_low": _raw(fd.get("targetLowPrice")), "target_high": _raw(fd.get("targetHighPrice")),
            "analysts": _raw(fd.get("numberOfAnalystOpinions")), "rec_mean": _raw(fd.get("recommendationMean")),
            "rec_key": fd.get("recommendationKey")}


def ltg(res: dict) -> float | None:
    for tr in ((res.get("earningsTrend") or {}).get("trend") or []):
        if tr.get("period") == "+5y":
            return _raw(tr.get("growth"))
    return None


def _fy_fraction_left(end: str, today: date) -> float:
    """Share of the fiscal year ending `end` still ahead of today (0..1)."""
    e = date.fromisoformat(end)
    s = e - timedelta(days=365)
    return max(0.0, min(1.0, (e - today).days / 365.0)) if today >= s else 1.0


def valuation(view: dict, price: float | None, res: dict, today: date) -> dict:
    acts = [a for a in view["actuals"] if a.get("actual") is not None][-4:]
    t_eps = sum(a["actual"] for a in acts) if len(acts) == 4 else None
    by_rel = {p["rel"]: p for p in view["periods"]}
    y0, y1 = by_rel.get("0y"), by_rel.get("+1y")
    f_eps, w = None, None
    # Some names have the EPS consensus in another currency than the price (VALE3: USD estimates, BRL price): no P/E then.
    cur = view.get("currency")
    same = lambda p: p is not None and (not p.get("currency") or not cur or p["currency"] == cur)  # noqa: E731
    y0 = y0 if same(y0) else None
    y1 = y1 if same(y1) else None
    if y0 and y0["eps"]["current"] is not None:
        w = _fy_fraction_left(y0["end"], today)
        if y1 and y1["eps"]["current"] is not None:
            f_eps = w * y0["eps"]["current"] + (1 - w) * y1["eps"]["current"]
        elif w >= 0.999:
            f_eps = y0["eps"]["current"]
    sd = res.get("summaryDetail") or {}
    ks = res.get("defaultKeyStatistics") or {}
    pe = lambda e: price / e if price and e and e > 0 else None  # noqa: E731
    return {"price": price, "trailing_eps": t_eps, "trailing_pe": pe(t_eps), "forward_eps": f_eps,
            "forward_pe": pe(f_eps), "forward_weight": w, "ltg": ltg(res),
            "provider": {"trailing_pe": _raw(sd.get("trailingPE")),
                         "forward_pe": _raw(sd.get("forwardPE")) or _raw(ks.get("forwardPE"))}}


def yahoo_financials(res: dict) -> list[dict]:
    """earnings.financialsChart.quarterly: [{revenue, earnings}] oldest first (Yahoo's own quarter labels)."""
    q = (((res.get("earnings") or {}).get("financialsChart") or {}).get("quarterly")) or []
    return [{"label": r.get("date"), "revenue": _raw(r.get("revenue")), "net_income": _raw(r.get("earnings"))} for r in q]


# ------------------------------------------------------------------ filed actuals (SEC / CVM via EM)

def filed(panel_id: str, market: str, errors: list[str]) -> tuple[dict, str | None]:
    """({figure: {end: value}} for quarters and {figure_annual: {end: value}}, source)."""
    from . import earnmatrix
    out: dict[str, dict[str, float]] = {}
    source = None
    if market not in ("US", "B3"):
        return out, None
    for code, key in FILED:
        try:
            m = earnmatrix.matrix(panel_id, code, FILED_YEARS[market])
        except (LookupError, SourceError, ValueError) as e:
            if code == "SALES":  # one message for the whole set: the same cause stops every figure
                errors.append(f"demonstrações: {e}")
                return {}, None
            continue
        source = source or (m.get("meta") or {}).get("source")
        qs, ys = {}, {}
        for row in m.get("years") or []:
            for c in row.get("quarters") or []:
                if c and c.get("value") is not None:
                    qs[c["end"]] = c["value"]
            a = row.get("annual") or {}
            if a.get("value") is not None:
                ys[a["end"]] = a["value"]
        out[key], out[f"{key}_annual"] = qs, ys
    return out, source


def _near(by_end: dict[str, float], end: str) -> float | None:
    e = date.fromisoformat(end)
    best = None
    for k, v in by_end.items():
        d = abs((date.fromisoformat(k) - e).days)
        if d <= MATCH_DAYS and (best is None or d < best[0]):
            best = (d, v)
    return best[1] if best else None


def snap_estimate(snaps: dict, key: str, before: str | None, metric: str) -> dict | None:
    """The last snapshot value of `key` dated strictly before `before` (the report date): point-in-time only."""
    if not before:
        return None
    hit = None
    for d, row in sorted((snaps.get("days") or {}).items()):
        if d >= before:
            break
        v = (row.get(key) or {}).get(metric)
        if v is not None:
            hit = {"value": v, "as_of": d}
    return hit


def enrich_actuals(view: dict, snaps: dict, filed_by: dict, yfin: list[dict]) -> list[dict]:
    acts = view["actuals"]
    # Yahoo's financialsChart lists the same reported quarters, oldest first: align from the newest.
    yf = ([None] * len(acts) + list(yfin))[-len(acts):] if acts else []
    out = []
    for a, y in zip(acts, yf):
        key = f"{a['end']}q"
        rev_est = snap_estimate(snaps, key, a.get("reported"), "revenue")
        eps_est = a.get("estimate")
        eps_src = "yahoo" if eps_est is not None else None
        if eps_est is None:
            s = snap_estimate(snaps, key, a.get("reported"), "eps")
            eps_est, eps_src = (s["value"], "snapshot") if s else (None, None)
        f = {k: _near(filed_by.get(k) or {}, a["end"]) for _, k in FILED}
        src = {k: ("filed" if f[k] is not None else None) for k in f}
        for k in ("revenue", "net_income"):
            if f[k] is None and y and y.get(k) is not None:
                f[k], src[k] = y[k], "yahoo"
        out.append({**a, "estimate": eps_est, "estimate_source": eps_src,
                    "surprise": (a["actual"] / eps_est - 1) if a.get("actual") is not None and eps_est and eps_est > 0 else None,
                    "revenue_estimate": rev_est["value"] if rev_est else None,
                    "revenue_estimate_as_of": rev_est["as_of"] if rev_est else None,
                    "filed": f, "filed_source": src})
    return out


def annual(view: dict, snaps: dict, filed_by: dict) -> list[dict]:
    """Fiscal years: filed EPS / revenue / net income / operating profit / EBITDA (SEC/CVM), the provider-basis EPS of the last year (0y's year-ago figure) and
    the 0y / +1y estimates."""
    fye = view.get("fye_month")
    rows: dict[int, dict] = {}
    def row(fy):
        return rows.setdefault(fy, {"fy": fy, "label": f"FY{fy % 100:02d}", "end": None, "actual": None, "estimate": None,
                                    "eps_gaap": None, "revenue": None, "revenue_estimate": None, "analysts": None,
                                    "net_income": None, "operating_profit": None, "ebitda": None})
    for _, key in FILED:
        for end, v in (filed_by.get(f"{key}_annual") or {}).items():
            r = row(eeg.fiscal_label(end, "y", fye)["fy"])
            r[key], r["end"] = v, r["end"] or end
    for p in view["periods"]:
        if p["kind"] != "y":
            continue
        r = row(p["fy"])
        r.update(end=p["end"], estimate=p["eps"]["current"], revenue_estimate=p["revenue"]["current"],
                 analysts=p["eps"]["analysts"], rel=p["rel"])
        if p["rel"] == "0y" and p["eps"].get("year_ago") is not None:
            row(p["fy"] - 1)["actual"] = p["eps"]["year_ago"]
    return [rows[k] for k in sorted(rows)][-9:]


# ------------------------------------------------------------------ view

def _fixture() -> tuple[dict, dict, dict]:
    v = eeg._fixture_view()
    today = _today()
    acts = []
    for i, (a, e) in enumerate(((1.02, 0.98), (1.10, 1.05), (0.95, 1.00), (1.18, 1.12))):
        end = date(today.year - 1, 3, 31) + timedelta(days=91 * i)
        end = date(end.year, end.month, calendar.monthrange(end.year, end.month)[1])
        acts.append({"end": end.isoformat(), "reported": (end + timedelta(days=30)).isoformat(), "actual": a, "estimate": e,
                     "surprise": a / e - 1, "difference": a - e, **eeg.fiscal_label(end.isoformat(), "q", 12)})
    v["actuals"] = acts
    nxt = today + timedelta(days=30)
    res = {"calendarEvents": {"earnings": {"earningsDate": [{"raw": (nxt - date(1970, 1, 1)).days * 86400}],
                                           "isEarningsDateEstimate": True}},
           "financialData": {"currentPrice": {"raw": 30.0}, "targetMeanPrice": {"raw": 34.5}, "numberOfAnalystOpinions": {"raw": 8}},
           "recommendationTrend": {"trend": [{"period": "0m", "strongBuy": 2, "buy": 3, "hold": 2, "sell": 1, "strongSell": 0}]}}
    return v, res, {"v": 1, "days": {}}


def view(ticker: str, q: dict | None = None) -> dict:
    q = q or {}
    force = str(q.get("refresh") or "") not in ("", "0")
    symbol, panel_id, market = eeg.yahoo_symbol(ticker)
    today = _today()
    errors: list[str] = []
    stale = False
    fixture = panel_id == fixtures.TICKER or config.MODE == "fixtures"
    if fixture:
        v, res, snaps = _fixture()
        ingested = now_iso()
    else:
        res, ingested, stale = yahoo.summary_cached(symbol, MODULES, force)
        v = eeg.parse(res, ingested)
        snaps = eeg.save_snap(symbol, v)
    if not v["periods"] and not v["actuals"]:
        raise LookupError(f"{symbol}: o Yahoo não tem estimativas de analistas para este ativo / {symbol}: Yahoo has no analyst estimates for this asset")
    for p in v["periods"]:
        for m in eeg.METRICS:
            p[m]["points"] = eeg.merge_points(p[m]["points"], snaps, p["key"], m)
    # The filings (first CVM download of a company: a minute or more) only on request: the UI asks for them in a second
    # pass (?filed=1) after drawing the consensus.
    want_filed = str(q.get("filed") or "") not in ("", "0")
    filed_by, filed_src = ({}, None) if fixture or not want_filed else filed(panel_id, market, errors)
    acts = enrich_actuals(v, snaps, filed_by, [] if fixture else yahoo_financials(res))
    cov = coverage(res)
    price = cov["price"]
    px, px_src, px_err = ([], None, None) if fixture else eeg.prices(panel_id, today - timedelta(days=PRICE_DAYS))
    if px_err:
        errors.append(f"preços: {px_err}")
    if price is None and px:
        price = cov["price"] = px[-1]["close"]
    reported = [a["reported"] for a in acts if a.get("reported")]
    beats = [a for a in acts if a.get("surprise") is not None]
    return {
        "ticker": panel_id, "symbol": symbol, "market": market, "name": v["name"], "currency": v["currency"],
        "fye_month": v["fye_month"], "today": today.isoformat(),
        "next": next_announcement(res, today), "prior": max(reported) if reported else None,
        "valuation": valuation(v, price, res, today), "coverage": cov,
        "periods": v["periods"], "actuals": acts, "annual": annual(v, snaps, filed_by),
        "past_surprise": {"beat": sum(1 for a in beats if a["surprise"] > 0), "n": len(beats)},
        "prices": px, "price_source": px_src,
        "snapshots": {"count": len(snaps.get("days") or {})},
        "sources": {"consensus": yahoo.LABEL, "actuals": " + ".join(x for x in (filed_src, "Yahoo (LPA ajustado)") if x),
                    "prices": px_src},
        "source": yahoo.LABEL if not fixture else fixtures.SOURCE, "ingested_at": ingested, "stale": stale,
        "fixture": fixture, "errors": errors,
        "filed": "done" if want_filed or fixture else ("pending" if market in ("US", "B3") else "none"),
    }


def growth(view: dict) -> dict:
    """{"0q" / "0y": {eps, revenue}}: the consensus growth year on year of the periods still to report."""
    return {p["rel"]: {m: p[m].get("growth") for m in eeg.METRICS} for p in view.get("periods") or [] if p["rel"] in ("0q", "0y")}


def comps(ticker: str, q: dict | None = None) -> dict:
    """The company's last EPS surprise against the same-sector peers' last surprises."""
    q = q or {}
    force = str(q.get("refresh") or "") not in ("", "0")
    symbol, panel_id, market = eeg.yahoo_symbol(ticker)
    if panel_id == fixtures.TICKER or config.MODE == "fixtures":
        return {"error": "sem pares no modo de demonstração / no peers in demo mode", "peers": [], "company": None}
    res, ingested, _ = yahoo.summary_cached(symbol, MODULES, force)
    me = [a for a in eeg.parse(res, ingested)["actuals"] if a.get("surprise") is not None]
    company = me[-1] if me else None
    try:
        peers, sel = eeg._peers(panel_id, market)
    except (LookupError, SourceError) as e:
        return {"error": str(e), "peers": [], "company": company}
    rows, errors = [], []
    for sym in peers:
        try:
            r, f, _ = yahoo.summary_cached(sym, eeg.MODULES, force)  # EEG's cache key: shared with its sector compare
            pv = eeg.parse(r, f)
            eeg.save_snap(sym, pv)
        except (LookupError, SourceError) as e:
            errors.append(f"{sym}: {e}")
            continue
        last = [a for a in pv["actuals"] if a.get("surprise") is not None]
        if last:
            rows.append({"symbol": sym, "name": pv.get("name"), "surprise": last[-1]["surprise"], "end": last[-1]["end"],
                         "label": last[-1]["label"], "growth": growth(pv)})
    out = {"group": sel.get("group"), "method": sel.get("method"), "company": company, "peers": rows, "errors": errors,
           "error": None if rows else "nenhum par com surpresa de LPA no Yahoo / no peer with EPS surprise on Yahoo"}
    if company and rows:
        xs = [r["surprise"] for r in rows]
        s = company["surprise"]
        out.update(n=len(xs) + 1, rank=1 + sum(1 for x in xs if x > s), beat=sum(1 for x in xs if s > x),
                   median=statistics.median(xs))
    return out


def h_ee(q, ticker):
    return view(ticker, q)


def h_ee_comps(q, ticker):
    return comps(ticker, q)


ROUTES_GET = [
    (r"^/api/ee/([A-Za-z0-9.\-]+)$", h_ee),
    (r"^/api/ee/([A-Za-z0-9.\-]+)/comps$", h_ee_comps),
]
