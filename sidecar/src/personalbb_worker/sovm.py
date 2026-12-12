"""SOVM: sovereign monitor — 10-year yields by country, spreads vs Bund and UST, ratings, debt/GDP and a risk panel;
listed government-bond futures (WIR / WBF).

Yields  OECD Main Economic Indicators "long-term government bond yields: 10-year" (monthly averages) through FRED's
        public CSV (IRLTLT01<CC>M156N, keyless, ~2 months of lag; 29 countries checked live 2026-12-12 — Brazil, India,
        China, Colombia, Turkey and Indonesia have no series). Spreads vs Germany and the US are taken on the same month.
        The countries the app reads daily (US Treasury par, ECB AAA spot, MoF JGB, BoE zero gilts, BoC benchmark, B3 DI1
        2520 DU) also show their latest daily 10-year rate (rfr money-market panel), labelled with its own curve.
Ratings S&P, Moody's and Fitch long-term foreign-currency ratings from the public compilation sovereign_ratings.py
        reads (Wikipedia; every row carries its date). Score 1 (AAA/Aaa) … 22 (D), averaged over the agencies that rate.
Debt    IMF WEO general government gross debt, % of GDP (GGXWDG_NGDP), current year (WEO estimate, flagged).
Risk    A ranking aid, not a model: spread vs UST and Bund, rating score, debt/GDP side by side, sorted by spread vs UST.
Futures Treasury futures continuous front contracts (CBOT 2/5/10/Ultra-10/30/Ultra-30-year, 3-month SOFR) from Yahoo
        Finance (unofficial, delayed). Eurex Bund/Bobl/Schatz and ICE Long Gilt have no free feed: listed as unavailable.
"""

from datetime import date, timedelta

from . import config
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import fred, imfweo, sovereign_ratings

TTL = 12 * 3600
# ISO2: (pt name, en name, ISO3 for IMF, Wikipedia country name)
COUNTRIES = {
    "US": ("Estados Unidos", "United States", "USA", "United States"), "DE": ("Alemanha", "Germany", "DEU", "Germany"),
    "FR": ("França", "France", "FRA", "France"), "IT": ("Itália", "Italy", "ITA", "Italy"), "ES": ("Espanha", "Spain", "ESP", "Spain"),
    "PT": ("Portugal", "Portugal", "PRT", "Portugal"), "NL": ("Holanda", "Netherlands", "NLD", "Netherlands"),
    "BE": ("Bélgica", "Belgium", "BEL", "Belgium"), "AT": ("Áustria", "Austria", "AUT", "Austria"),
    "IE": ("Irlanda", "Ireland", "IRL", "Ireland"), "GR": ("Grécia", "Greece", "GRC", "Greece"), "FI": ("Finlândia", "Finland", "FIN", "Finland"),
    "GB": ("Reino Unido", "United Kingdom", "GBR", "United Kingdom"), "CH": ("Suíça", "Switzerland", "CHE", "Switzerland"),
    "SE": ("Suécia", "Sweden", "SWE", "Sweden"), "NO": ("Noruega", "Norway", "NOR", "Norway"), "DK": ("Dinamarca", "Denmark", "DNK", "Denmark"),
    "PL": ("Polônia", "Poland", "POL", "Poland"), "CZ": ("Tchéquia", "Czech Republic", "CZE", "Czech Republic"),
    "HU": ("Hungria", "Hungary", "HUN", "Hungary"), "JP": ("Japão", "Japan", "JPN", "Japan"), "KR": ("Coreia do Sul", "South Korea", "KOR", "South Korea"),
    "AU": ("Austrália", "Australia", "AUS", "Australia"), "NZ": ("Nova Zelândia", "New Zealand", "NZL", "New Zealand"),
    "CA": ("Canadá", "Canada", "CAN", "Canada"), "MX": ("México", "Mexico", "MEX", "Mexico"), "CL": ("Chile", "Chile", "CHL", "Chile"),
    "ZA": ("África do Sul", "South Africa", "ZAF", "South Africa"), "IL": ("Israel", "Israel", "ISR", "Israel"),
    "BR": ("Brasil", "Brazil", "BRA", "Brazil"),
}
NO_OECD = {"BR"}  # no IRLTLT01 series: daily DI1 only
DAILY = {"US": "US", "DE": None, "GB": "UK", "JP": "JP", "CA": "CA", "BR": "BR"}  # rfr money-market rows
SP_SCALE = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-",
            "CCC+", "CCC", "CCC-", "CC", "C", "D"]
MOODYS_SCALE = ["Aaa", "Aa1", "Aa2", "Aa3", "A1", "A2", "A3", "Baa1", "Baa2", "Baa3", "Ba1", "Ba2", "Ba3", "B1", "B2", "B3",
                "Caa1", "Caa2", "Caa3", "Ca", "C"]
FUTURES = [("ZT=F", "Treasury 2 anos", "2-Year T-Note", "CBOT"), ("ZF=F", "Treasury 5 anos", "5-Year T-Note", "CBOT"),
           ("ZN=F", "Treasury 10 anos", "10-Year T-Note", "CBOT"), ("TN=F", "Ultra 10 anos", "Ultra 10-Year T-Note", "CBOT"),
           ("ZB=F", "T-Bond 30 anos", "30-Year T-Bond", "CBOT"), ("UB=F", "Ultra T-Bond", "Ultra T-Bond", "CBOT"),
           ("SR3=F", "SOFR 3 meses", "3-Month SOFR", "CME")]
NOT_FREE = [("FGBL", "Bund (Eurex)", "Bund (Eurex)"), ("FGBM", "Bobl (Eurex)", "Bobl (Eurex)"), ("FGBS", "Schatz (Eurex)", "Schatz (Eurex)"),
            ("FBTP", "BTP (Eurex)", "BTP (Eurex)"), ("R", "Long Gilt (ICE)", "Long Gilt (ICE)"), ("JGB", "JGB 10 anos (OSE)", "10-Year JGB (OSE)")]


# ------------------------------------------------------------------ pure

def rating_score(rating: str | None) -> int | None:
    """1 (AAA / Aaa) … 22 (D / SD / RD); None when unrated or unknown."""
    if not rating:
        return None
    r = rating.strip().split()[0].replace("(", "").replace(")", "")
    if r in ("SD", "RD"):
        return 22
    if r in SP_SCALE:
        return SP_SCALE.index(r) + 1
    if r in MOODYS_SCALE:
        return MOODYS_SCALE.index(r) + 1
    return None


def same_month(a: list[tuple[str, float]], month: str) -> float | None:
    return next((v for d, v in a if d[:7] == month), None)


def build_rows(series: dict[str, list[tuple[str, float]]], ratings: dict, debt: dict, daily: dict) -> list[dict]:
    """Rows per country from monthly 10-year yields {ISO2: [(day, %)]}, ratings {agency: {wiki name: row}},
    debt {ISO3: {year: value}} and daily {ISO2: (date, %, curve)}."""
    de, us = series.get("DE") or [], series.get("US") or []
    year = str(date.today().year)
    out = []
    for iso, (pt, en, iso3, wiki) in COUNTRIES.items():
        pts = series.get(iso) or []
        last = pts[-1] if pts else None
        month = last[0][:7] if last else None
        y = last[1] if last else None

        def back(n):
            if not pts or len(pts) <= n:
                return None
            return (y - pts[-1 - n][1]) * 100

        de_m, us_m = (same_month(de, month), same_month(us, month)) if month else (None, None)
        rts = {k: (ratings.get(k) or {}).get(wiki) for k in sovereign_ratings.AGENCIES}
        scores = [s for s in (rating_score((r or {}).get("rating")) for r in rts.values()) if s is not None]
        d = (debt.get(iso3) or {})
        dy = year if year in d else (max(d) if d else None)
        dd = daily.get(iso)
        du = daily.get("US")
        out.append({"iso": iso, "name": [pt, en], "month": month, "y10": y, "d1m_bp": back(1), "d12m_bp": back(12),
                    "vs_de_bp": (y - de_m) * 100 if y is not None and de_m is not None else None,
                    "vs_us_bp": (y - us_m) * 100 if y is not None and us_m is not None else None,
                    "daily": {"date": dd[0], "y10": dd[1], "curve": dd[2],
                              "vs_us_bp": (dd[1] - du[1]) * 100 if du and dd[1] is not None and du[1] is not None else None} if dd else None,
                    "ratings": {k: (r and {"rating": r.get("rating"), "outlook": r.get("outlook"), "date": r.get("date")}) for k, r in rts.items()},
                    "rating_score": sum(scores) / len(scores) if scores else None,
                    "debt_gdp": d.get(dy) if dy else None, "debt_year": dy, "debt_estimate": bool(dy and dy >= year)})
    out.sort(key=lambda r: (r["vs_us_bp"] is None, -(r["vs_us_bp"] or 0)))
    return out


# ------------------------------------------------------------------ data

def _fred_id(iso: str) -> str:
    return f"IRLTLT01{iso}M156N"


def _monthly(years: int) -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        out, start = {}, date.today().replace(day=1)
        for i, iso in enumerate(c for c in COUNTRIES if c not in NO_OECD):
            out[iso] = [((start - timedelta(days=30 * k)).replace(day=1).isoformat(), round(2.5 + 0.12 * i + 0.01 * k, 3))
                        for k in range(12 * years, 0, -1)]
        return out, None, False
    ids = [_fred_id(c) for c in COUNTRIES if c not in NO_OECD]
    start = (date.today() - timedelta(days=365 * years + 62)).isoformat()
    got, ing, stale = fred.public_many(ids, start, ttl=TTL)
    return {c: got.get(_fred_id(c), []) for c in COUNTRIES if c not in NO_OECD}, ing, stale


def _ratings(errors: dict) -> dict:
    if config.MODE == "fixtures":
        return {}
    try:
        data, _, _ = cached("sovm:ratings", 24 * 3600, sovereign_ratings.wikipedia)
        return data
    except SourceError as e:
        errors["ratings"] = str(e)
        return {}


def _debt(errors: dict) -> tuple[dict, str | None]:
    if config.MODE == "fixtures":
        return {}, None
    try:
        data, _, _ = imfweo.indicator("GGXWDG_NGDP")
        return data, imfweo.edition()
    except (SourceError, ValueError) as e:
        errors["debt"] = str(e)
        return {}, None


def _daily(errors: dict) -> dict:
    if config.MODE == "fixtures":
        return {}
    try:
        from . import rfr
        rows, errs = rfr._mm_rows({})
        errors.update({f"daily:{k}": v for k, v in errs.items()})
    except (SourceError, LookupError, ValueError) as e:
        errors["daily"] = str(e)
        return {}
    out = {}
    for iso, mm in DAILY.items():
        if not mm:
            continue
        r = next((x for x in rows if x["country"] == mm), None)
        if r and r.get("y10") is not None:
            out[iso] = (r.get("curve_date"), r["y10"], r.get("curve"))
    return out


def _int(q, key, default, lo, hi) -> int:
    try:
        return max(lo, min(hi, int(q.get(key) or default)))
    except ValueError:
        raise ValueError(f"{key}: inteiro de {lo} a {hi} / integer from {lo} to {hi}") from None


# ------------------------------------------------------------------ routes

def h_sovm(q):
    errors: dict[str, str] = {}
    try:
        series, ing, stale = _monthly(2)
    except SourceError as e:
        series, ing, stale = {}, None, False
        errors["yields"] = str(e)
    debt, edition = _debt(errors)
    rows = build_rows(series, _ratings(errors), debt, _daily(errors))
    return {"rows": rows, "errors": errors, "ingested_at": ing, "stale": stale, "weo_edition": edition,
            "sources": {"yields": "OECD MEI via FRED (IRLTLT01, média mensal / monthly average)",
                        "ratings": sovereign_ratings.WIKI_PAGE, "debt": imfweo.PAGE},
            "fixture": config.MODE == "fixtures", "fetched_at": now_iso()}


def h_history(q):
    iso = (q.get("country") or "DE").upper()
    if iso not in COUNTRIES or iso in NO_OECD:
        raise ValueError(f"country: {', '.join(c for c in COUNTRIES if c not in NO_OECD)}")
    years = _int(q, "years", 10, 1, 30)
    series, ing, stale = _monthly(years)
    pts = series.get(iso) or []
    de, us = dict(series.get("DE") or []), dict(series.get("US") or [])
    return {"country": iso, "name": list(COUNTRIES[iso][:2]), "years": years,
            "points": [{"date": d, "y10": v, "vs_de_bp": (v - de[d]) * 100 if d in de else None,
                        "vs_us_bp": (v - us[d]) * 100 if d in us else None} for d, v in pts],
            "source": "OECD MEI via FRED", "id": _fred_id(iso), "ingested_at": ing, "stale": stale}


def h_futures(q):
    rows, error = [], None
    if config.MODE != "fixtures":
        try:
            from .sources import yahoofut
            got, _, _ = cached("sovm:futures", 900, lambda: yahoofut.quotes([s for s, *_ in FUTURES]))
        except SourceError as e:
            got, error = {}, str(e)
    else:
        got = {}
    for sym, pt, en, exch in FUTURES:
        x = got.get(sym) or {}
        last, prev = x.get("last"), x.get("prev")
        rows.append({"symbol": sym, "name": [pt, en], "exchange": exch, "last": last, "prev": prev,
                     "chg": last - prev if last is not None and prev is not None else None, "date": x.get("date"),
                     "expiry": x.get("expiry"), "oi": x.get("oi"), "volume": x.get("volume"), "delay_min": x.get("delay_min"),
                     "implied_rate": 100 - last if sym == "SR3=F" and last is not None else None})
    return {"rows": rows, "unavailable": [{"symbol": s, "name": [pt, en]} for s, pt, en in NOT_FREE], "error": error,
            "source": "Yahoo Finance (não oficial, com atraso / unofficial, delayed)", "fetched_at": now_iso(),
            "note": {"pt": "Sem fonte gratuita para Eurex (Bund/Bobl/Schatz/BTP), ICE Long Gilt e JGB da OSE.",
                     "en": "No free feed for Eurex (Bund/Bobl/Schatz/BTP), ICE Long Gilt or OSE JGB futures."}}


ROUTES_GET = [(r"^/api/sovm$", h_sovm), (r"^/api/sovm/history$", h_history), (r"^/api/sovm/futures$", h_futures)]
