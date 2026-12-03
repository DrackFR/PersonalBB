"""US quant scores for the RMST tearsheet (RMS, docs/rms.md) — PLUTO's method (qrank.py) on keyless US inputs — and
the score snapshots behind the tearsheet's 1-month change (B3 and US).

Universes (rmsviews.quant picks one)
  peer group  the ticker plus its UD_BUYSIDE_EQ_PEER_GROUP / ?peers= / a ticker-list FACTOR_UNIVERSE (.US names), at
              most MAX_GROUP names;
  S&P 500     the ticker's GICS sector inside the S&P 500 (members and sectors from Wikipedia's constituents list,
              marketmap_us._gics, cached 7 days): one sector, ≈ 20–80 names, never all 500.
Inputs per name (nothing needs a key; every call goes through the app's caches):
  Yahoo quoteSummary  the ee.MODULES answer ANR / DES / EE already cache (yf:qs:…, 6 h): financialData (ROE, ROA, gross
                      profit, operating cash flow, free cash flow, debt, cash, financial currency), defaultKeyStatistics
                      (net income to common), price (market cap, currency), earningsTrend (FY1 / FY2 EPS now and 7 / 30 /
                      60 / 90 days ago, up / down revisions in 30 days); the answer is also an EEG daily snapshot;
  Yahoo chart         daily bars from yahoo.history (split- and dividend-adjusted close = total return), ^GSPC for beta;
  Yahoo timeseries    fundamentals-timeseries (as chartfields): latest total assets and stockholders' equity, trailing
                      operating income (kvcache usquant:yts:<symbol>, TS_TTL);
  FX                  a Yahoo FX quote when the statements' currency differs from the quote's (ADRs: TSM reports in TWD).
Method: qrank's own steps (winsorise 5/95, z-scores within the GICS sector when it has ≥ qrank.MIN_SECTOR values of the
metric, else against the universe and flagged; sign flipped where lower is better; pillar = mean of the available
z-scores with at least half of the applicable metrics; Triage = equal-weight composite of the five pillars with qrank's
coverage rule). Financials (GICS "Financials") have ROIC, gross profitability, accruals, EBIT/EV and FCF yield marked
not applicable. A metric with fewer than min_metric values in the universe is not scored (GROUP_MIN for a peer group,
qrank.MIN_METRIC for an S&P 500 sector).

One month ago (chg_1m until real snapshots exist): the same universe re-scored as of the session LAG_SESSIONS before
the last one: momentum, volatility, beta and dividend yield from the prices up to that day (exact); value ratios at
that day's price with today's fundamentals (approximation); forward E/P and EPS revisions from the 30 / 60 / 90-days-ago
EPS of Yahoo's trend (the 90-day revision becomes a 60-day one, the revision breadth is missing); quality = today's
fundamentals, so its change is not reported. rmsviews prefers a stored snapshot 28–45 days older when one exists.

Cost: an assembly is cached per universe (TTL; PARTIAL_TTL when many names failed). It runs in a background thread
(at most MAX_JOBS at once; Yahoo's per-process throttle spaces the requests): a tearsheet waits up to PEER_WAIT seconds
for a first peer-group assembly and SECTOR_WAIT for an S&P 500 sector (≈ 4 requests per name, about a minute for 70
names), then answers with what is cached and a note. A failed assembly is retried after RETRY_AFTER.

Snapshots: rms_quant_snap keeps every scored name's pillars per (universe, assembly epoch), one assembly per universe
and UTC day (the latest), KEEP_DAYS at most. Scores of a user-chosen universe are personal data (ai_exposure).
"""

import json
import math
import re
import threading
import time
import urllib.parse
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import kvcache, qrank, store
from .net import SourceError, now_iso

CACHE_VERSION = 1
TTL = 12 * 3600
PARTIAL_TTL = 3600
TS_TTL = 7 * 86400          # balance-sheet items move quarterly
HIST_DAYS = 800             # 2-year weekly beta and 12-1 momentum, both also one month back
LAG_SESSIONS = 21           # "one month ago" for the reconstruction
WORKERS = 4
MAX_JOBS = 2
MAX_GROUP = 40
GROUP_MIN = 3               # names with data (and values of a metric) to score a peer group
PEER_WAIT = 25.0            # seconds a tearsheet waits for a first peer-group assembly
SECTOR_WAIT = 4.0           # … for a first S&P 500 sector assembly
REFRESH_WAIT = 2.0          # … for the refresh of a stale one (the stale copy is served meanwhile)
RETRY_AFTER = 600.0
PARTIAL_SHARE = 0.1         # failed names above this share: PARTIAL_TTL
TAX_RATE = 0.21             # US federal rate for ROIC's NOPAT
BENCH = "^GSPC"
MIN_LAG_DAYS, MAX_LAG_DAYS = 28, 45  # snapshot used for the 1M change: this many days older than the current one
KEEP_DAYS = 400
SPX_NAMES = {"S&P500", "SPX", "SP500", "SPX500", "GSPC", "^GSPC", "S&P"}
TS_TYPES = ("quarterlyTotalAssets", "annualTotalAssets", "quarterlyStockholdersEquity", "annualStockholdersEquity",
            "trailingOperatingIncome")
SRC_YQ = "Yahoo quoteSummary"
SRC_YT = "Yahoo fundamentals-timeseries"
SRC_PX = "Yahoo · fechamento ajustado (retorno total)"
SOURCE = "Yahoo Finance (quoteSummary, preços, fundamentals-timeseries; não oficial) + Wikipédia (GICS do S&P 500)"

# key, pillar, direction (+1 higher is better), applies to financials, pt, en — PLUTO's pillars, US inputs
METRICS = [
    ("roe", "quality", 1, True, "ROE (lucro / PL, 12m)", "ROE (net income / equity, TTM)"),
    ("roa", "quality", 1, True, "ROA (lucro / ativo, 12m)", "ROA (net income / assets, TTM)"),
    ("roic", "quality", 1, False, "ROIC (EBIT × (1 − 21%) / (PL + dív. líq.))", "ROIC (EBIT × (1 − 21%) / (equity + net debt))"),
    ("gpa", "quality", 1, False, "Lucro bruto / ativo", "Gross profit / assets"),
    ("accruals", "quality", -1, False, "Accruals ((lucro − FCO) / ativo)", "Accruals ((net income − CFO) / assets)"),
    ("ey", "value", 1, True, "Lucro 12m / valor de mercado (E/P)", "Earnings yield, TTM (E/P)"),
    ("fey", "value", 1, True, "LPA projetado 12m / preço", "Forward 12M EPS / price"),
    ("ebit_ev", "value", 1, False, "EBIT / EV", "EBIT / EV"),
    ("bp", "value", 1, True, "PL / valor de mercado (B/P)", "Book-to-price (B/P)"),
    ("fcf_y", "value", 1, False, "Fluxo de caixa livre / valor de mercado", "Free-cash-flow yield"),
    ("dy", "value", 1, True, "Dividend yield 12m", "Dividend yield 12m"),
    ("mom_12_1", "momentum", 1, True, "Retorno total 12-1 meses", "Total return 12-1 months"),
    ("mom_6_1", "momentum", 1, True, "Retorno total 6-1 meses", "Total return 6-1 months"),
    ("eps_rev_90d", "revisions", 1, True, "Revisão do LPA FY1 em 90 dias", "FY1 EPS revision over 90 days"),
    ("eps_rev_30d", "revisions", 1, True, "Revisão do LPA FY1 em 30 dias", "FY1 EPS revision over 30 days"),
    ("rev_breadth", "revisions", 1, True, "(altas − baixas) / analistas, 30 dias", "(ups − downs) / analysts, 30 days"),
    ("vol_1y", "lowrisk", -1, True, "Volatilidade 1 ano (diária, anualizada)", "1-year volatility (daily, annualised)"),
    ("beta", "lowrisk", -1, True, "Beta ao S&P 500 (semanal, 2 anos)", "Beta to the S&P 500 (weekly, 2 years)"),
]
METRIC_KEYS = [m[0] for m in METRICS]
NOT_FOR_FINANCIALS = [k for k, _p, _s, fin_ok, *_ in METRICS if not fin_ok]
PRICE_KEYS = ("mom_12_1", "mom_6_1", "dy", "vol_1y", "beta")
SNAP_COLS = ("triage", "value", "quality", "momentum", "revisions", "lowrisk")

_m = qrank._m


def is_spx(s) -> bool:
    """True for the S&P 500 universe spellings (S&P 500, SPX, SP500, S&P500, ^GSPC…)."""
    return re.sub(r"[\s_\-]", "", str(s or "").upper()) in SPX_NAMES


# ------------------------------------------------------------------ scoring (pure; shared with rmsviews for B3)

def zscore_rows(stocks: list[dict], metrics: list, min_metric: int, neutral: bool,
                field: str = "metrics") -> tuple[dict[str, dict], dict[str, list]]:
    """({ticker: {triage, quality, value, momentum, revisions, lowrisk}}, {metric: sectors scored against the
    universe}) — qrank's pure steps (winsorise, z-score within sector or universe, pillar coverage rule, equal-weight
    composite) over stocks[i][field]; a metric with fewer than max(2, min_metric) values is not scored."""
    sector_of = {s["ticker"]: (s.get("sector") or {}).get("id") or "na" for s in stocks}
    z_by: dict[str, dict] = {}
    fallback: dict[str, list] = {}
    for key, _pil, sign, *_ in metrics:
        vals = {s["ticker"]: float(m["v"]) for s in stocks
                if (m := (s.get(field) or {}).get(key) or {}).get("v") is not None}
        if len(vals) < max(2, min_metric):
            z_by[key] = {}
            continue
        w, _lim = qrank.winsorise(vals)
        z, fb = qrank.zscores(w, sector_of, neutral)
        z_by[key] = {t: sign * v for t, v in z.items()}
        if fb:
            fallback[key] = fb
    weights = {p: 1.0 for p in qrank.PILLAR_IDS}
    keys = [m[0] for m in metrics]
    out = {}
    for s in stocks:
        mz = {k: z_by[k].get(s["ticker"]) for k in keys}
        pil = {}
        for pid in qrank.PILLAR_IDS:
            app = [k for k, p, _sg, fin_ok, *_ in metrics if p == pid and (fin_ok or not s.get("financial"))]
            pil[pid] = qrank.pillar_score(mz, app)["score"]
        out[s["ticker"]] = {"triage": qrank.composite(pil, weights)["score"], **pil}
    return out, fallback


# ------------------------------------------------------------------ metrics (pure, from one name's raw inputs)

def _raw(x):
    if isinstance(x, dict):
        x = x.get("raw")
    if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x):
        return float(x)
    return None


def _ratio(a, b, positive_den=True):
    if a is None or b is None or b == 0 or (positive_den and b < 0):
        return None
    return a / b


def _latest(bal: dict, name: str) -> float | None:
    """Latest quarterly or annual value of a timeseries item ({type: [[asOfDate, value, ccy]]})."""
    rows = [r for t in (f"quarterly{name}", f"annual{name}", f"trailing{name}") for r in (bal or {}).get(t) or []]
    return float(max(rows, key=lambda r: r[0])[1]) if rows else None


def cut(s: dict | None, day: str | None) -> dict | None:
    """A price series {dates, close, tr, divs} up to and including `day`."""
    if not s or not day:
        return None
    i = bisect_right(s["dates"], day)
    return {"dates": s["dates"][:i], "close": s["close"][:i], "tr": s["tr"][:i],
            "divs": [x for x in s.get("divs") or [] if x[0] <= day]}


def fundamental_metrics(res: dict, bal: dict, fx: float | None, scale: float | None, financial: bool, d: str | None) -> dict:
    """Quality and value metrics (except forward E/P and DY). fx: statements' currency → quote currency (1 when the
    same, None when unknown); scale: price then ÷ price now (1 for today) applied to the market cap."""
    fd = res.get("financialData") or {}
    ks = res.get("defaultKeyStatistics") or {}
    pr = res.get("price") or {}
    sd = res.get("summaryDetail") or {}
    src_q, src_t = f"{SRC_YQ} {d or ''}".strip(), f"{SRC_YQ} · {SRC_YT}"
    ni, cfo = _raw(ks.get("netIncomeToCommon")), _raw(fd.get("operatingCashflow"))
    ta = _latest(bal, "TotalAssets")
    eq = _latest(bal, "StockholdersEquity")
    if eq is None and fx == 1.0 and _raw(ks.get("bookValue")) is not None and _raw(ks.get("sharesOutstanding")):
        eq = _raw(ks["bookValue"]) * _raw(ks["sharesOutstanding"])
    opinc = _latest(bal, "OperatingIncome")
    if opinc is None and _raw(fd.get("operatingMargins")) is not None and _raw(fd.get("totalRevenue")) is not None:
        opinc = _raw(fd["operatingMargins"]) * _raw(fd["totalRevenue"])
    debt, cash = _raw(fd.get("totalDebt")), _raw(fd.get("totalCash"))
    nd = debt - cash if debt is not None and cash is not None else None
    mcap0 = _raw(pr.get("marketCap")) or _raw(sd.get("marketCap"))
    mcap = mcap0 * scale if mcap0 and scale else None
    why_px = "sem valor de mercado / no market cap" if mcap is None else None
    why_fx = "sem câmbio da moeda dos balanços / no FX rate for the statements' currency" if fx is None else None
    f = fx or 0.0

    def conv(x):
        return x * f if x is not None and fx is not None else None
    out = {"roe": _m(_raw(fd.get("returnOnEquity")), d, src_q, "sem ROE / no ROE"),
           "roa": _m(_raw(fd.get("returnOnAssets")), d, src_q, "sem ROA / no ROA"),
           "ey": _m(_ratio(conv(ni), mcap), d, src_q, why_fx or why_px or "sem lucro / no net income"),
           "bp": _m(_ratio(conv(eq), mcap) if eq is not None and eq > 0 else None, d, src_t,
                    why_fx or why_px or "PL ≤ 0 ou ausente / equity ≤ 0 or missing")}
    if financial:
        na = "não se aplica a financeiras / not applicable to financials"
        for k in ("roic", "gpa", "accruals", "ebit_ev", "fcf_y"):
            out[k] = _m(None, why=na)
        return out
    inv = eq + nd if eq is not None and nd is not None else None
    out["roic"] = _m(_ratio(opinc * (1 - TAX_RATE), inv) if opinc is not None else None, d, src_t,
                     "capital investido ≤ 0 ou ausente / invested capital ≤ 0 or missing")
    out["gpa"] = _m(_ratio(_raw(fd.get("grossProfits")), ta), d, src_t, "sem lucro bruto ou ativo / no gross profit or assets")
    out["accruals"] = _m(_ratio(ni - cfo, ta) if ni is not None and cfo is not None else None, d, src_t,
                         "sem FCO, lucro ou ativo / no CFO, net income or assets")
    ev = mcap + conv(nd) if mcap is not None and conv(nd) is not None else None
    out["ebit_ev"] = _m(_ratio(conv(opinc), ev), d, src_t, why_fx or why_px or "EV ≤ 0 ou ausente / EV ≤ 0 or missing")
    out["fcf_y"] = _m(_ratio(conv(_raw(fd.get("freeCashflow"))), mcap), d, src_q,
                      why_fx or why_px or "sem fluxo de caixa livre / no free cash flow")
    return out


def _eps_at(p: dict | None, ago: int, fetched_day: date) -> float | None:
    """The period's mean EPS `ago` days before the fetch (eeg.parse trend points)."""
    if not p:
        return None
    want = (fetched_day - timedelta(days=ago)).isoformat()
    return next((x["value"] for x in p["eps"]["points"] if x["date"] == want), None)


def forward_eps(view: dict, day: date, ago: int, fetched_day: date) -> float | None:
    """Next-12-month EPS as ee.valuation builds it (FY1 and FY2 weighted by the share of FY1 still ahead of `day`),
    from the estimates as they stood `ago` days before the fetch; None when the estimates' currency is not the quote's."""
    from . import ee
    by = {p["rel"]: p for p in view["periods"]}
    cur = view.get("currency")

    def same(p):
        return p is not None and (not p.get("currency") or not cur or p["currency"] == cur)
    y0 = by.get("0y") if same(by.get("0y")) else None
    y1 = by.get("+1y") if same(by.get("+1y")) else None
    e0 = _eps_at(y0, ago, fetched_day)
    if e0 is None:
        return None
    w = ee._fy_fraction_left(y0["end"], day)
    e1 = _eps_at(y1, ago, fetched_day)
    if e1 is not None:
        return w * e0 + (1 - w) * e1
    return e0 if w >= 0.999 else None


def revision_metrics(view: dict | None, fetched_day: date | None, ago: int = 0) -> dict:
    """FY1 EPS revisions as qrank.revision_metrics, from the estimates as they stood `ago` days before the fetch. One
    month back (ago=30) the 90-day revision is 30-days-ago ÷ 90-days-ago (60 days: Yahoo's trend stops at 90 days) and
    the breadth is missing (Yahoo counts revisions only for the last 30 days)."""
    keys = ("eps_rev_90d", "eps_rev_30d", "rev_breadth")
    p = next((p for p in (view or {}).get("periods") or [] if p["rel"] == "0y"), None)
    if not p or fetched_day is None:
        return {k: _m(None, why="sem consenso FY1 / no FY1 consensus") for k in keys}
    d, src = fetched_day.isoformat(), f"Yahoo earningsTrend · {p.get('label') or 'FY1'}"

    def rev(a, b):
        x, y = _eps_at(p, a, fetched_day), _eps_at(p, b, fetched_day)
        return x / y - 1 if x is not None and y and y > 0 else None
    if ago == 0:
        n, up, down = p["eps"].get("analysts"), p["eps"].get("up_30d"), p["eps"].get("down_30d")
        return {"eps_rev_90d": _m(rev(0, 90), d, src, "LPA de 90 dias atrás ausente ou ≤ 0 / EPS 90 days ago missing or ≤ 0"),
                "eps_rev_30d": _m(rev(0, 30), d, src, "LPA de 30 dias atrás ausente ou ≤ 0 / EPS 30 days ago missing or ≤ 0"),
                "rev_breadth": _m((up - down) / n if up is not None and down is not None and n else None, d, src,
                                  "sem contagem de revisões / no revision counts")}
    return {"eps_rev_90d": _m(rev(ago, 90), d, src + " (60 dias / 60 days)", "LPA ausente / EPS missing"),
            "eps_rev_30d": _m(rev(ago, ago + 30), d, src, "LPA ausente / EPS missing"),
            "rev_breadth": _m(None, why="o Yahoo só conta revisões dos últimos 30 dias / Yahoo counts revisions for the last 30 days only")}


def _price_metrics(px: dict | None, bench: dict | None, asof: str) -> dict:
    out = qrank.price_metrics(px, bench, asof)
    for k, m in out.items():
        if m.get("v") is not None:
            m["src"] = f"{SRC_PX} · {BENCH}" if k == "beta" else SRC_PX
    return out


def name_metrics(raw: dict, bench: dict | None, asof: str, then: str | None, financial: bool, fx: float | None) -> tuple[dict, dict]:
    """(metrics today, metrics one month ago) of one name from its raw inputs {res, fetched, px, bal}."""
    res, px, bal = raw.get("res") or {}, raw.get("px"), raw.get("bal") or {}
    fetched = raw.get("fetched")
    fday = date.fromisoformat(fetched[:10]) if fetched else None
    view = None
    if res and fetched:
        from . import eeg
        try:
            view = eeg.parse(res, fetched)
        except (KeyError, TypeError, ValueError):
            view = None
    now = {**fundamental_metrics(res, bal, fx, 1.0, financial, fetched[:10] if fetched else None),
           **_price_metrics(px, bench, asof), **revision_metrics(view, fday, 0)}
    fd = res.get("financialData") or {}
    price = _raw(fd.get("currentPrice")) or _raw((res.get("price") or {}).get("regularMarketPrice"))
    if price is None and px and px["close"]:
        price = px["close"][-1]
    fe = forward_eps(view, date.fromisoformat(asof), 0, fday) if view and fday else None
    now["fey"] = _m(_ratio(fe, price, False) if fe is not None else None, fetched[:10] if fetched else None,
                    "Yahoo earningsTrend (FY1/FY2)", "sem LPA projetado na moeda da cotação / no forward EPS in the quote currency")
    if not then:
        miss = {k: _m(None, why="histórico curto / short history") for k in METRIC_KEYS}
        return now, miss
    pxt = cut(px, then)
    scale = None
    if px and pxt and pxt["close"] and px["close"][-1] and pxt["dates"][-1] >= (date.fromisoformat(then) - timedelta(days=qrank.STALE_DAYS)).isoformat():
        scale = pxt["close"][-1] / px["close"][-1]
    prev = {**fundamental_metrics(res, bal, fx, scale, financial, then),
            **_price_metrics(pxt, cut(bench, then), then), **revision_metrics(view, fday, 30 if fday else 0)}
    for k in ("roe", "roa", "roic", "gpa", "accruals"):  # no point-in-time fundamentals: quality stays today's
        prev[k] = now[k]
    fe_t = forward_eps(view, date.fromisoformat(then), 30, fday) if view and fday else None
    prev["fey"] = _m(_ratio(fe_t, price * scale, False) if fe_t is not None and price and scale else None, then,
                     "Yahoo earningsTrend (30 dias atrás / 30 days ago)", "sem LPA ou preço da data / no EPS or price at that date")
    return now, prev


# ------------------------------------------------------------------ inputs (network, cached)

def _series(symbol: str) -> dict:
    from .sources import yahoo
    h = yahoo.history(symbol, date.today() - timedelta(days=HIST_DAYS))
    bars = [b for b in h["bars"] if b[4]]
    if not bars:
        raise SourceError(yahoo.SOURCE, f"{symbol}: sem preços / no prices")
    return {"dates": [b[0] for b in bars], "close": [float(b[4]) for b in bars],
            "tr": [float(b[6] if b[6] else b[4]) for b in bars], "divs": [list(x) for x in h["dividends"]]}


def _balance(symbol: str) -> dict:
    """Total assets, equity, trailing operating income from Yahoo's fundamentals-timeseries (cached TS_TTL)."""
    from . import chartfields, net
    from .sources import yahoo

    def fetch():
        q = urllib.parse.urlencode({"symbol": symbol, "type": ",".join(TS_TYPES),
                                    "period1": int(time.time()) - 3 * 366 * 86400, "period2": int(time.time()) + 86400})
        url = (f"https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
               f"{urllib.parse.quote(symbol, safe='')}?{q}")
        return chartfields.parse_timeseries(net.get_json(url, yahoo.SOURCE, headers=yahoo._headers()))
    data, _ing, _stale = kvcache.cached(f"usquant:yts:{symbol.upper()}", TS_TTL, fetch)
    return data


def _fetch_bench() -> dict:
    return _series(BENCH)


def _fetch_name(t: str) -> dict:
    """{symbol, res, fetched, px, bal, errors} for one .US ticker; "error" when neither consensus nor prices came."""
    from . import ee, eeg
    from .sources import yahoo
    sym, _pid, _mkt = eeg.yahoo_symbol(t)
    out = {"symbol": sym, "res": None, "fetched": None, "px": None, "bal": {}, "errors": []}
    try:
        res, fetched, _stale = yahoo.summary_cached(sym, ee.MODULES)
        out["res"], out["fetched"] = res, fetched
        try:
            eeg.save_snap(sym, eeg.parse(res, fetched))  # as analyst.snapshot: the estimate history grows
        except Exception:  # noqa: BLE001
            pass
    except (LookupError, SourceError, ValueError) as e:
        out["errors"].append(f"quoteSummary: {e}"[:200])
    try:
        out["px"] = _series(sym)
    except (LookupError, SourceError, ValueError) as e:
        out["errors"].append(f"preços / prices: {e}"[:200])
    if out["res"] is not None:
        try:
            out["bal"] = _balance(sym)
        except (LookupError, SourceError, ValueError) as e:
            out["errors"].append(f"timeseries: {e}"[:200])
    if out["res"] is None and out["px"] is None:
        out["error"] = "; ".join(out["errors"])[:240]
    return out


def _fx(frm: str | None, to: str | None) -> float | None:
    """Statements' currency → quote currency (1.0 when the same or unknown), from a Yahoo FX quote."""
    if not frm or not to or frm.upper() == to.upper():
        return 1.0
    from .sources import yahoo
    try:
        p = yahoo.quote(f"{frm.upper()}{to.upper()}=X").get("price")
    except (LookupError, SourceError, ValueError):
        return None
    return float(p) if p and p > 0 else None


def _gics() -> tuple[dict[str, dict], str | None]:
    """({ticker as Wikipedia spells it: {name, sector, sub}}, error) — marketmap_us's cached S&P 500 GICS list."""
    from . import marketmap_us
    m, err, _stale = marketmap_us._gics()
    return m or {}, err


def _sector(row: dict | None) -> dict:
    from . import marketmap_us
    en = (row or {}).get("sector")
    if not en:
        return {"id": "na", "pt": "sem setor GICS", "en": "no GICS sector"}
    sid, pt = marketmap_us.GICS.get(en, (en.lower(), en))
    return {"id": sid, "pt": pt, "en": en}


# ------------------------------------------------------------------ assembly (background job, cached)

def assemble(members: list[str], sectors: dict[str, dict], job: dict | None = None) -> dict:
    """Raw metrics (today and one month ago) of every member; per-name failures are listed, never raised."""
    t0 = time.time()
    notes: list[str] = []
    bench = None
    try:
        bench = _fetch_bench()
    except (LookupError, SourceError, ValueError) as e:
        notes.append(f"S&P 500 ({BENCH}) indisponível: sem beta / unavailable: no beta ({e})"[:240])
    lock = threading.Lock()

    def one(t):
        try:
            r = _fetch_name(t)
        except Exception as e:  # noqa: BLE001 — one odd answer never fails the universe
            r = {"error": str(e)[:240]}
        if job is not None:
            with lock:
                job["done"] += 1
        return t, r
    raw: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for t, r in pool.map(one, members):
            raw[t] = r
    series = [r["px"]["dates"] for r in raw.values() if r.get("px") and r["px"].get("dates")]
    ref = bench["dates"] if bench and bench.get("dates") else max(series, key=len, default=[])
    asof = ref[-1] if ref else date.today().isoformat()
    then = ref[-1 - LAG_SESSIONS] if len(ref) > LAG_SESSIONS else None
    fx_cache: dict[tuple, float | None] = {}
    stocks = []
    for t in members:
        r = raw.get(t) or {}
        sec = sectors.get(t) or _sector(None)
        fin = sec.get("en") == "Financials"
        res = r.get("res") or {}
        key = ((res.get("financialData") or {}).get("financialCurrency"),
               (res.get("price") or {}).get("currency") or (res.get("summaryDetail") or {}).get("currency"))
        if key not in fx_cache:
            fx_cache[key] = _fx(*key)
        if r.get("error"):
            now = {k: _m(None, why=r["error"]) for k in METRIC_KEYS}
            prev = dict(now)
        else:
            now, prev = name_metrics(r, bench, asof, then, fin, fx_cache[key])
        name = (res.get("price") or {}).get("longName") or (res.get("price") or {}).get("shortName")
        stocks.append({"ticker": t, "name": name, "sector": sec, "financial": fin, "metrics": now,
                       "metrics_then": prev, "errors": r.get("errors") or ([r["error"]] if r.get("error") else [])})
    failed = sorted(t for t in members if (raw.get(t) or {}).get("error"))
    return {"members": members, "stocks": stocks, "asof": asof, "then": then, "failed": failed, "notes": notes,
            "partial": bench is None or len(failed) > PARTIAL_SHARE * len(members),
            "seconds": round(time.time() - t0, 1)}


_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()
_slots = threading.BoundedSemaphore(MAX_JOBS)


def _cache_key(ukey: str) -> str:
    return f"usquant:v{CACHE_VERSION}:{ukey}"


def cached(ukey: str) -> dict | None:
    """The stored assembly {epoch, ingested_at, data} of a universe key, whatever its age (None when never built)."""
    raw = store.kv_get(_cache_key(ukey))
    try:
        rec = json.loads(raw) if raw else None
    except ValueError:
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("data"), dict) and "epoch" in rec else None


def _fresh(rec: dict) -> bool:
    return time.time() - rec["epoch"] < (PARTIAL_TTL if rec["data"].get("partial") else TTL)


def _start(ukey: str, members: list[str], sectors: dict[str, dict]) -> dict:
    with _jobs_lock:
        job = _jobs.get(ukey)
        if job and (not job["finished"] or (job.get("error") and time.time() - job["at"] < RETRY_AFTER)):
            return job
        job = _jobs[ukey] = {"done": 0, "total": len(members), "finished": False, "error": None, "at": time.time(),
                             "event": threading.Event()}

    def work():
        try:
            with _slots:
                data = assemble(members, sectors, job)
            if not any(any(m.get("v") is not None for m in s["metrics"].values()) for s in data["stocks"]):
                raise LookupError("nenhum nome com dados no Yahoo / no name with data on Yahoo"
                                  + (f" ({data['stocks'][0]['errors'][0]})" if data["stocks"] and data["stocks"][0]["errors"] else ""))
            store.kv_set(_cache_key(ukey), json.dumps({"epoch": time.time(), "ingested_at": now_iso(), "data": data},
                                                      ensure_ascii=False))
            kvcache.touch(_cache_key(ukey))
        except Exception as e:  # noqa: BLE001 — reported on the next tearsheet; retried after RETRY_AFTER
            job["error"] = str(e)[:240]
        finally:
            job["finished"], job["at"] = True, time.time()
            job["event"].set()
            store.close()
    threading.Thread(target=work, daemon=True, name=f"usquant-{ukey[:40]}").start()
    return job


def ensure(ukey: str, members: list[str], sectors: dict[str, dict], first_wait: float) -> tuple[dict | None, dict | None]:
    """(assembly record or None, job or None): a fresh cache is returned at once; otherwise a background assembly is
    started (or joined) and awaited up to first_wait seconds (REFRESH_WAIT when a stale copy exists, served meanwhile)."""
    rec = cached(ukey)
    if rec and _fresh(rec):
        kvcache.touch(_cache_key(ukey))
        return rec, None
    job = _start(ukey, members, sectors)
    if not job["finished"]:
        job["event"].wait(REFRESH_WAIT if rec else first_wait)
    if job["finished"]:
        rec = cached(ukey) or rec
    return rec, job


def _min_metric(kind: str) -> int:
    return GROUP_MIN if kind == "group" else qrank.MIN_METRIC


def universe(t: str, members: list[str] | None = None) -> dict:
    """Scores of `t` (NVDA.US) within its peer group (members, `t` first, .US spellings) or, members=None, within its
    GICS sector of the S&P 500. {ok, kind, key, sector, members, epoch, ingested_at, asof, scores: {ticker: pillars},
    then: {ticker: pillars one month ago}, then_date, pending, progress, notes, error}."""
    notes: list[str] = []
    gics, gerr = _gics()
    kind = "group" if members is not None else "spx"
    sector = None
    if kind == "spx":
        me = gics.get(t[:-3])
        if not me:
            why = (f"lista do S&P 500 indisponível ({gerr}) / S&P 500 list unavailable ({gerr})" if gerr and not gics else
                   f"{t} não está no S&P 500 (lista GICS da Wikipédia): defina um grupo de pares (UD_BUYSIDE_EQ_PEER_GROUP) / "
                   f"{t} is not in the S&P 500 (Wikipedia GICS list): set a peer group (UD_BUYSIDE_EQ_PEER_GROUP)")
            return {"ok": False, "kind": kind, "key": None, "sector": None, "notes": [why], "pending": False}
        sector = _sector(me)
        members = sorted(f"{k}.US" for k, r in gics.items() if r.get("sector") == me.get("sector"))
        ukey = f"US:SPX:{me.get('sector')}"
        wait = SECTOR_WAIT
    else:
        members = list(dict.fromkeys([t, *members]))[:MAX_GROUP]
        ukey = "US:GRP:" + ",".join(sorted(members))
        wait = PEER_WAIT
    sectors = {m: _sector(gics.get(m[:-3])) for m in members}
    rec, job = ensure(ukey, members, sectors, wait)
    out = {"ok": False, "kind": kind, "key": ukey, "sector": sector, "members": members, "notes": notes,
           "pending": bool(job and not job["finished"]), "error": (job or {}).get("error"),
           "progress": {"done": job["done"], "total": job["total"]} if job else None}
    if out["pending"]:
        notes.append(f"montando {len(members)} nomes em segundo plano ({job['done']}/{job['total']}); reabra em instantes / "
                     f"assembling {len(members)} names in the background ({job['done']}/{job['total']}); reopen shortly"
                     + (" — cópia anterior exibida / previous copy shown" if rec else ""))
    if out["error"]:
        notes.append(f"montagem falhou / assembly failed: {out['error']}"
                     + (" — cópia anterior exibida / previous copy shown" if rec else ""))
    if not rec:
        return out
    data = rec["data"]
    stocks = data["stocks"]
    mm = _min_metric(kind)
    now, fb = zscore_rows(stocks, METRICS, mm, True, "metrics")
    then, _fb = zscore_rows(stocks, METRICS, mm, True, "metrics_then") if data.get("then") else ({}, {})
    have = [s["ticker"] for s in stocks if now.get(s["ticker"], {}).get("triage") is not None]
    if data.get("failed"):
        notes.append(f"sem dados no Yahoo / no Yahoo data: {', '.join(data['failed'][:12])}"
                     + (f" (+{len(data['failed']) - 12})" if len(data["failed"]) > 12 else ""))
    if fb and kind == "group":
        notes.append("setores GICS com menos de 5 nomes pontuados contra o grupo inteiro / GICS sectors with fewer than 5 "
                     "names scored against the whole group")
    notes += data.get("notes") or []
    out.update({"ok": True, "members": [s["ticker"] for s in stocks if s["ticker"] in have] or data["members"],
                "n_scored": len(have), "epoch": rec["epoch"], "ingested_at": rec["ingested_at"],
                "asof": data.get("asof"), "then_date": data.get("then"), "scores": now, "then": then,
                "fallback": fb, "stale": not _fresh(rec)})
    return out


# ------------------------------------------------------------------ snapshots (B3 and US)

SNAP_SCHEMA = """
CREATE TABLE IF NOT EXISTS rms_quant_snap (
    universe TEXT NOT NULL, epoch REAL NOT NULL, ingested_at TEXT, ticker TEXT NOT NULL,
    triage REAL, value REAL, quality REAL, momentum REAL, revisions REAL, lowrisk REAL,
    PRIMARY KEY (universe, epoch, ticker));
CREATE INDEX IF NOT EXISTS ix_rms_quant_snap_t ON rms_quant_snap(universe, ticker, epoch);
"""
_ready: set[int] = set()
_snap_lock = threading.Lock()


def snap_db():
    conn = store.db()
    if id(conn) not in _ready:
        with _snap_lock:
            conn.executescript(SNAP_SCHEMA)
            _ready.add(id(conn))
    return conn


def save_snapshot(universe_key: str, epoch: float, ingested_at: str | None, scores: dict[str, dict]) -> bool:
    """Store the pillars of every scored name of one assembly (once per epoch). Pruning: one assembly per universe and
    UTC day (an earlier one of the same day is replaced) and nothing older than KEEP_DAYS. True when rows were added."""
    conn = snap_db()
    if conn.execute("SELECT 1 FROM rms_quant_snap WHERE universe=? AND epoch=? LIMIT 1", (universe_key, epoch)).fetchone():
        return False
    rows = [(universe_key, epoch, ingested_at, t, *[sc.get(c) for c in SNAP_COLS]) for t, sc in scores.items()
            if any(sc.get(c) is not None for c in SNAP_COLS)]
    if not rows:
        return False
    day0 = epoch - epoch % 86400
    with _snap_lock, conn:
        conn.executemany("INSERT OR IGNORE INTO rms_quant_snap (universe, epoch, ingested_at, ticker, triage, value, "
                         "quality, momentum, revisions, lowrisk) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute("DELETE FROM rms_quant_snap WHERE universe=? AND epoch>=? AND epoch<?", (universe_key, day0, epoch))
        conn.execute("DELETE FROM rms_quant_snap WHERE epoch<?", (epoch - KEEP_DAYS * 86400,))
    return True


def snapshot_base(universe_key: str, ticker: str, epoch: float) -> dict | None:
    """The newest stored pillars of `ticker` in `universe_key` that are MIN_LAG_DAYS to MAX_LAG_DAYS older than
    `epoch` ({triage, …, epoch, ingested_at}), else None."""
    r = snap_db().execute(
        "SELECT * FROM rms_quant_snap WHERE universe=? AND ticker=? AND epoch<=? AND epoch>=? ORDER BY epoch DESC LIMIT 1",
        (universe_key, ticker, epoch - MIN_LAG_DAYS * 86400, epoch - MAX_LAG_DAYS * 86400)).fetchone()
    return dict(r) if r else None


def first_snapshot(universe_key: str) -> str | None:
    """UTC date of the oldest stored snapshot of a universe."""
    r = snap_db().execute("SELECT MIN(epoch) AS e FROM rms_quant_snap WHERE universe=?", (universe_key,)).fetchone()
    e = r[0] if r else None
    return datetime.fromtimestamp(e, timezone.utc).date().isoformat() if e else None
