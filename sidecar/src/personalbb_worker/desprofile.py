"""The security profile behind the DES / DESC screen: what the terminal prints beside the price chart.

  GET /api/des/<ticker>   name and FIGI (OpenFIGI), business summary, industry, website, head office, employees, officers,
                          next earnings date, P/E and EPS (trailing and consensus), PEG, indicated yield, market cap,
                          shares, float, short interest, beta, governance scores.

Profile and figures come from one cached Yahoo quoteSummary answer (unofficial, delayed); the FIGI and the terminal's
short name from OpenFIGI through the security master's week-long cache. Only what the sources state is returned: a
missing figure is null and the screen shows "—". Depositary receipts have no free source and are not returned.
"""

from datetime import date

from . import config, ee, eeg, secmaster
from .net import SourceError
from .sources import openfigi, yahoo

MODULES = ("assetProfile", "summaryDetail", "defaultKeyStatistics", "price", "calendarEvents", "earningsTrend")
MAX_OFFICERS = 3
HONORIFICS = ("Mr.", "Mrs.", "Ms.", "Mx.", "Dr.", "Prof.", "Sir", "Sr.", "Sra.")
COUNTRIES = {"United States": "US", "Brazil": "BR", "United Kingdom": "GB", "Germany": "DE", "France": "FR",
             "Japan": "JP", "Canada": "CA", "China": "CN", "Switzerland": "CH", "Netherlands": "NL"}
GOVERNANCE = ("overallRisk", "auditRisk", "boardRisk", "compensationRisk", "shareHolderRightsRisk")

_raw = eeg._raw


def _person(o: dict) -> dict | None:
    words = str(o.get("name") or "").split()
    while words and words[0] in HONORIFICS:
        words = words[1:]
    if not words:
        return None
    return {"name": " ".join(words), "title": " ".join(str(o.get("title") or "").split()) or None}


def _float_shares(flt: float | None, shares: float | None) -> float | None:
    """Yahoo counts every share class in the float of a multi-class company (more than the class's shares): no float then."""
    if flt is None or shares is None or flt > shares * 1.02:
        return None
    return flt


def build(res: dict, fetched: str, panel_id: str, symbol: str, market: str, today: date) -> dict:
    ap = res.get("assetProfile") or {}
    sd = res.get("summaryDetail") or {}
    ks = res.get("defaultKeyStatistics") or {}
    pr = res.get("price") or {}
    view = eeg.parse(res, fetched)
    price = _raw(pr.get("regularMarketPrice"))
    currency = pr.get("currency") or sd.get("currency")
    fy1 = next((p for p in view["periods"] if p["rel"] == "0y"), None)
    eps_est = fy1["eps"]["current"] if fy1 else None
    # VALE3: the consensus is in USD and the price in BRL — no estimated P/E across currencies.
    same_cur = bool(fy1) and (not fy1.get("currency") or not currency or fy1["currency"] == currency)
    shares = _raw(ks.get("sharesOutstanding"))
    implied = _raw(ks.get("impliedSharesOutstanding"))
    nxt = ee.next_announcement(res, today)
    country = ap.get("country")
    rate = _raw(sd.get("dividendRate"))
    yld = _raw(sd.get("dividendYield"))
    return {
        "ticker": panel_id, "symbol": symbol, "market": market, "currency": currency,
        "name": pr.get("longName") or pr.get("shortName"), "figi_name": None, "figi": None,
        "industry": ap.get("industry"), "sector": ap.get("sector"), "description": ap.get("longBusinessSummary"),
        "website": ap.get("website"), "city": ap.get("city"), "state": ap.get("state"),
        "country": COUNTRIES.get(country, country), "employees": ap.get("fullTimeEmployees"),
        "officers": [p for p in (_person(o) for o in ap.get("companyOfficers") or []) if p][:MAX_OFFICERS],
        "earnings": nxt and {"date": nxt["date"], "estimated": nxt["estimated"]},
        "pe": _raw(sd.get("trailingPE")), "eps_ttm": _raw(ks.get("trailingEps")),
        "eps_est": eps_est if same_cur else None, "eps_est_currency": fy1 and fy1.get("currency"),
        "est_period": fy1 and fy1["end"],
        "pe_est": price / eps_est if same_cur and price and eps_est and eps_est > 0 else None,
        "peg": _raw(ks.get("pegRatio")),
        "dividend_rate": rate, "dividend_yield": yld * 100 if yld is not None else None,
        "market_cap": _raw(pr.get("marketCap")) or _raw(sd.get("marketCap")),
        "shares": shares, "float": _float_shares(_raw(ks.get("floatShares")), shares),
        "short": _raw(ks.get("sharesShort")),
        "short_pct": (lambda x: x * 100 if x is not None else None)(_raw(ks.get("shortPercentOfFloat"))),
        "short_ratio": _raw(ks.get("shortRatio")),
        "beta": _raw(sd.get("beta")) if _raw(sd.get("beta")) is not None else _raw(ks.get("beta")),
        "multi_share": bool(implied > shares * 1.02) if implied and shares else None,
        "governance": {k: ap[k] for k in GOVERNANCE if ap.get(k) is not None},
        "source": yahoo.LABEL, "ingested_at": fetched,
    }


def _figi(panel_id: str, market: str) -> dict | None:
    """The listing's composite FIGI and the name Bloomberg files it under ("ALPHABET INC-CL A")."""
    exch = {"US": "US", "B3": "BZ"}.get(market)
    if not exch:
        return None
    ticker = panel_id.rsplit(".", 1)[0] if market == "US" and panel_id.endswith(".US") else panel_id
    rows = secmaster._figi("TICKER", ticker.replace(".", "/"), exch)
    return openfigi.pick(rows, exch)


def profile(ticker: str) -> dict:
    symbol, panel_id, market = eeg.yahoo_symbol(ticker)
    if config.MODE == "fixtures":
        raise LookupError("modo fixtures não tem perfil / fixtures mode has no profile")
    res, fetched, stale = yahoo.summary_cached(symbol, MODULES)
    out = build(res, fetched, panel_id, symbol, market, ee._today())
    out["stale"] = stale
    out["errors"] = []
    try:
        if best := _figi(panel_id, market):
            out["figi"] = best.get("compositeFIGI") or best.get("figi")
            out["figi_name"] = best.get("name")
    except (SourceError, LookupError, ValueError, OSError) as e:
        out["errors"].append(f"OpenFIGI: {e}")
    return out


def h_des(q, ticker):
    """DES: the security's profile, officers, estimates, dividend, share and short-interest figures."""
    return profile(ticker)


ROUTES_GET = [(r"^/api/des/([A-Za-z0-9.\-]+)$", h_des)]
