"""Analyst consensus and recommendations from Yahoo Finance (unofficial, personal use) — one shape for every screen.

The same cached quoteSummary answer EE uses (ee.MODULES, kvcache yf:qs:<symbol>:…, SUMMARY_TTL) gives:
  * recommendationTrend — strong buy / buy / hold / sell / strong sell for this month and the three before;
  * financialData — mean / median / low / high target, number of opinions, recommendation mean (1 = strong buy …
    5 = sell) and key, current price;
  * upgradeDowngradeHistory — broker rating changes (firm, from → to, action, price target when Yahoo has it);
  * earningsTrend — EPS / revenue consensus for the current and next quarter and fiscal year (labels as EEG), with
    the 7 / 30 / 60 / 90-day-ago EPS for the revisions;
  * the forward 12M P/E on the provider basis (ee.valuation).

Routes:
  GET /api/analyst/<ticker>             one snapshot (ANR, DES)
  GET /api/analyst?tickers=A,B,…        compact rows for list columns (W, COMP), at most BATCH_MAX names; a name
                                        Yahoo cannot answer comes back with an "error" instead of failing the batch.
Every answer is also an EEG daily snapshot (eeg.save_snap), so the estimate history grows for the names you watch.
Tickers: B3 (PETR4 → PETR4.SA), US (AAPL.US → AAPL), any Yahoo symbol (SAP.DE.YF); see eeg.yahoo_symbol.
"""

from datetime import date, timedelta

from . import config, ee, eeg, fixtures
from .net import SourceError, now_iso
from .sources import yahoo

BATCH_MAX = 60
ACTIONS_MAX = 60
REC_KEYS = ("strongBuy", "buy", "hold", "sell", "strongSell")
_raw = eeg._raw


def _today() -> date:  # patched in tests
    return date.today()


def trend(res: dict) -> list[dict]:
    """[{period: "0m"|"-1m"|…, month: "2026-11", strong_buy, buy, hold, sell, strong_sell, total}] newest first."""
    out = []
    today = _today()
    for r in ((res.get("recommendationTrend") or {}).get("trend") or []):
        p = r.get("period") or ""
        try:
            back = -int(p[:-1]) if p.endswith("m") else None
        except ValueError:
            back = None
        vals = {k: int(_raw(r.get(k)) or 0) for k in REC_KEYS}
        if not sum(vals.values()):
            continue
        month = None
        if back is not None:
            y, m = today.year, today.month - back
            while m <= 0:
                y, m = y - 1, m + 12
            month = f"{y}-{m:02d}"
        out.append({"period": p, "month": month, "strong_buy": vals["strongBuy"], "buy": vals["buy"], "hold": vals["hold"],
                    "sell": vals["sell"], "strong_sell": vals["strongSell"], "total": sum(vals.values())})
    out.sort(key=lambda r: r["month"] or "", reverse=True)
    return out


def actions(res: dict, limit: int = ACTIONS_MAX) -> list[dict]:
    """Broker rating changes, newest first."""
    out = []
    for h in ((res.get("upgradeDowngradeHistory") or {}).get("history") or []):
        d = eeg._ts_date(h.get("epochGradeDate"))
        if not d:
            continue
        out.append({"date": d, "firm": h.get("firm"), "from": h.get("fromGrade") or None, "to": h.get("toGrade") or None,
                    "action": h.get("action"), "target": _raw(h.get("currentPriceTarget")),
                    "prior_target": _raw(h.get("priorPriceTarget")), "target_action": h.get("priceTargetAction") or None,
                    "at": _raw(h.get("epochGradeDate"))})  # raw epoch: Data Wire's clock time when Yahoo has one
    out.sort(key=lambda a: a["date"], reverse=True)
    return out[:limit]


def _eps_rev(p: dict | None, days: int) -> float | None:
    """% change of the period's mean EPS against `days` ago (trend points)."""
    if not p:
        return None
    pts = {x["date"]: x["value"] for x in p["eps"]["points"]}
    cur = p["eps"]["current"]
    ref = (date.fromisoformat(p["eps"]["points"][-1]["date"]) - timedelta(days=days)).isoformat() if p["eps"]["points"] else None
    old = pts.get(ref) if ref else None
    return cur / old - 1 if cur is not None and old and old > 0 else None


def build(res: dict, fetched: str, panel_id: str, symbol: str, market: str) -> dict:
    v = eeg.parse(res, fetched)
    cov = ee.coverage(res)
    fd = res.get("financialData") or {}
    tr = trend(res)
    now = tr[0] if tr else None
    price = cov["price"]
    by = {p["rel"]: p for p in v["periods"]}
    val = ee.valuation(v, price, res, _today())

    def per(rel):
        p = by.get(rel)
        if not p:
            return None
        return {"label": p["label"], "end": p["end"], "currency": p.get("currency") or v["currency"], "eps": p["eps"]["current"], "eps_low": p["eps"]["low"],
                "eps_high": p["eps"]["high"], "eps_n": p["eps"]["analysts"], "eps_year_ago": p["eps"]["year_ago"],
                "eps_growth": p["eps"]["growth"], "up_30d": p["eps"]["up_30d"], "down_30d": p["eps"]["down_30d"],
                "eps_rev_30d": _eps_rev(p, 30), "eps_rev_90d": _eps_rev(p, 90),
                "revenue": p["revenue"]["current"], "revenue_n": p["revenue"]["analysts"], "revenue_growth": p["revenue"]["growth"]}

    tm = cov["target_mean"]
    buys = (now["strong_buy"] + now["buy"]) if now else None
    return {
        "ticker": panel_id, "symbol": symbol, "market": market, "name": v["name"], "currency": v["currency"],
        "price": price,
        "rec": {"mean": cov["rec_mean"], "key": cov["rec_key"], "n": cov["analysts"],
                "buy": buys, "hold": now["hold"] if now else None,
                "sell": (now["sell"] + now["strong_sell"]) if now else None,
                "buy_pct": buys / now["total"] if now and now["total"] else None},
        "trend": tr,
        "target": {"mean": tm, "median": _raw(fd.get("targetMedianPrice")), "low": cov["target_low"],
                   "high": cov["target_high"], "upside": tm / price - 1 if tm and price else None},
        "periods": {"q1": per("0q"), "q2": per("+1q"), "fy1": per("0y"), "fy2": per("+1y")},
        "forward_pe": val["forward_pe"], "forward_eps": val["forward_eps"], "trailing_pe": val["trailing_pe"],
        "ltg": val["ltg"], "actions": actions(res),
        "source": yahoo.LABEL, "ingested_at": fetched,
    }


def _fixture(panel_id: str) -> dict:
    res = {"financialData": {"currentPrice": {"raw": 30.0}, "targetMeanPrice": {"raw": 34.5}, "targetMedianPrice": {"raw": 34.0},
                             "targetLowPrice": {"raw": 28.0}, "targetHighPrice": {"raw": 41.0}, "numberOfAnalystOpinions": {"raw": 8},
                             "recommendationMean": {"raw": 2.1}, "recommendationKey": "buy"},
           "recommendationTrend": {"trend": [{"period": f"-{i}m" if i else "0m", "strongBuy": 2, "buy": 3 - (i > 1), "hold": 2 + (i > 1),
                                              "sell": 1, "strongSell": 0} for i in range(4)]},
           "upgradeDowngradeHistory": {"history": [{"epochGradeDate": int((_today() - date(1970, 1, 1)).days * 86400) - 86400 * 9,
                                                    "firm": "Banco Demo", "fromGrade": "Neutral", "toGrade": "Buy", "action": "up"}]}}
    fv = eeg._fixture_view()
    out = build({**res, "price": {"longName": "Demonstração S.A. (fictícia)", "currency": "BRL"}}, now_iso(), panel_id,
                f"{panel_id}.SA", "B3")
    out["periods"]["fy1"] = {"label": fv["periods"][2]["label"], "end": fv["periods"][2]["end"], "eps": fv["periods"][2]["eps"]["current"],
                             "eps_n": 8, "eps_low": None, "eps_high": None, "eps_year_ago": None, "eps_growth": None,
                             "up_30d": 1, "down_30d": 0, "eps_rev_30d": None, "eps_rev_90d": None, "revenue": 1e10,
                             "revenue_n": 8, "revenue_growth": None}
    out["source"] = fixtures.SOURCE
    return out


def snapshot(ticker: str, force: bool = False) -> dict:
    symbol, panel_id, market = eeg.yahoo_symbol(ticker)
    if panel_id == fixtures.TICKER or config.MODE == "fixtures":
        return _fixture(panel_id)
    res, fetched, stale = yahoo.summary_cached(symbol, ee.MODULES, force)
    try:
        eeg.save_snap(symbol, eeg.parse(res, fetched))
    except Exception:  # noqa: BLE001 — a snapshot failure never hides the answer
        pass
    out = build(res, fetched, panel_id, symbol, market)
    out["stale"] = stale
    if out["rec"]["n"] is None and not out["trend"] and out["target"]["mean"] is None and not any(out["periods"].values()):
        raise LookupError(f"{symbol}: o Yahoo não tem cobertura de analistas para este ativo / {symbol}: Yahoo has no analyst coverage for this asset")
    return out


COMPACT = ("price", "forward_pe", "trailing_pe")


def compact(s: dict) -> dict:
    """The flat row the list screens use."""
    fy1 = s["periods"].get("fy1") or {}
    return {"ticker": s["ticker"], "symbol": s["symbol"], "price": s["price"],
            "target_mean": s["target"]["mean"], "target_low": s["target"]["low"], "target_high": s["target"]["high"],
            "target_upside": s["target"]["upside"], "n_analysts": s["rec"]["n"], "recommendation": s["rec"]["key"],
            "recommendation_mean": s["rec"]["mean"], "buy_pct": s["rec"]["buy_pct"],
            "rec_buy": s["rec"]["buy"], "rec_hold": s["rec"]["hold"], "rec_sell": s["rec"]["sell"],
            "eps_fy1": fy1.get("eps"), "eps_fy1_label": fy1.get("label"), "eps_rev_30d": fy1.get("eps_rev_30d"),
            "forward_pe": s["forward_pe"], "ltg": s["ltg"], "source": s["source"], "ingested_at": s["ingested_at"]}


def batch(tickers: list[str], force: bool = False) -> dict[str, dict]:
    """{ticker: compact row | {"error": …}} — sequential (Yahoo throttle), cached per symbol."""
    out: dict[str, dict] = {}
    for t in tickers[:BATCH_MAX]:
        try:
            out[t] = compact(snapshot(t, force))
        except (LookupError, SourceError, ValueError) as e:
            out[t] = {"ticker": t, "error": str(e)}
    return out


def h_analyst(q, ticker):
    return snapshot(ticker, str(q.get("refresh") or "") not in ("", "0"))


def h_analyst_batch(q):
    raw = [x.strip().upper() for x in str(q.get("tickers") or "").split(",") if x.strip()]
    if not raw:
        raise ValueError("informe tickers=A,B,… / provide tickers=A,B,...")
    seen = list(dict.fromkeys(raw))
    return {"rows": batch(seen, str(q.get("refresh") or "") not in ("", "0")), "max": BATCH_MAX,
            "truncated": len(seen) > BATCH_MAX, "source": yahoo.LABEL}


ROUTES_GET = [
    (r"^/api/analyst/([A-Za-z0-9.\-]+)$", h_analyst),
    (r"^/api/analyst$", h_analyst_batch),
]
