"""Probability of recession: the New York Fed yield-curve model, plus the prediction-market lookups and the model formula the
ECFC screen uses for other countries.

NY Fed (keyless, checked live on 2026-12-03): allmonth.xls (legacy BIFF workbook, ~140 KB), sheet rec_prob: Date, 10 Year
  Treasury Yield, 3 Month Treasury Yield, its bond-equivalent, Spread (10y minus 3m bond-equivalent), Rec_prob (probability
  of a US recession in that month, from the spread twelve months earlier), NBER_Rec. The model is a probit,
  P = Φ(-0.5333 - 0.6330 × spread); the three latest rows were checked against the formula to 4 decimals.
  https://www.newyorkfed.org/medialibrary/media/research/capital_markets/allmonth.xls
Markets: Polymarket (sources/polymarket_gamma.py, public search "recession") and Kalshi (sources/kalshi.py, series KXWRECSS
  "recession in <year>" by country, settled on IMF data). A market price (US$ per US$1 share) is the implied probability.
"""

import math
import re
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes
from . import kalshi, nyfed, polymarket_gamma

SOURCE = "NY Fed"
URL = "https://www.newyorkfed.org/medialibrary/media/research/capital_markets/allmonth.xls"
PAGE = "https://www.newyorkfed.org/research/capital_markets/ycfaq"
TTL = 86400
ALPHA, BETA = -0.5333, -0.6330
KALSHI_SERIES = "KXWRECSS"

# Words that name a country in a market question (lower-cased), and Kalshi's market-ticker suffixes. The dotted forms
# ("u.s.", "u.k.") end in a dot, so they are bounded by letter lookarounds rather than \b; "america" alone is the US only
# when no "latin / south / central / north" comes before it.
NAMES = {"USA": r"(?<![a-z])(u\.s\.a\.?|u\.s\.?|usa|us|united states|(?<!latin )(?<!south )(?<!central )(?<!north )america)(?![a-z])",
         "GBR": r"(?<![a-z])(u\.k\.?|uk|united kingdom|britain|british)(?![a-z])",
         "JPN": r"\bjapan", "DEU": r"\bgerman", "FRA": r"\bfrance|\bfrench", "ITA": r"\bital", "ESP": r"\bspain|\bspanish",
         "CHN": r"\bchina|\bchinese", "IND": r"\bindia\b", "BRA": r"\bbrazil", "CAN": r"\bcanad", "MEX": r"\bmexic",
         "KOR": r"\b(south korea|korea)\b", "AUS": r"\baustralia", "EMU": r"\b(euro ?zone|euro area)\b", "RUS": r"\brussia",
         "ARG": r"\bargentin", "TUR": r"\bturk", "ZAF": r"\bsouth africa", "NLD": r"\bnetherlands|\bdutch", "CHE": r"\bswitzerland|\bswiss"}
KALSHI_CODES = {"US": "USA", "USA": "USA", "UK": "GBR", "GB": "GBR", "IN": "IND", "PRC": "CHN", "CN": "CHN", "JP": "JPN", "DE": "DEU",
                "FR": "FRA", "IT": "ITA", "CA": "CAN", "BR": "BRA", "MX": "MEX", "EU": "EMU", "EZ": "EMU", "KR": "KOR", "AU": "AUS"}


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def probit(spread: float) -> float:
    """Recession probability (%) twelve months ahead from a 10y-3m spread (pp), with the NY Fed coefficients."""
    return 100.0 * norm_cdf(ALPHA + BETA * spread)


def _num(v) -> float | None:
    return v if isinstance(v, float) and math.isfinite(v) else None


def parse_allmonth(data: bytes) -> list[dict]:
    """[{"date": "2027-10-01", "spread": pp | None, "prob": % | None, "nber": 0|1|None}], oldest first."""
    if data[:8] != nyfed.CFB_MAGIC:
        raise SourceError(SOURCE, "allmonth.xls não é uma planilha Excel / allmonth.xls is not an Excel workbook")
    try:
        sheets, d1904 = nyfed.biff_sheets(nyfed.cfb_stream(data, ("Workbook", "Book")))
    except Exception as e:  # a changed file must not become a 500
        raise SourceError(SOURCE, f"allmonth.xls ilegível / allmonth.xls unreadable ({type(e).__name__})") from e
    cells = next((c for n, c in sheets.items() if "rec" in n.lower()), None) or next(iter(sheets.values()), {})
    heads = {(r, c): str(v).strip().lower() for (r, c), v in cells.items() if isinstance(v, str)}
    hdr = next((r for (r, c), v in heads.items() if v == "rec_prob"), None)
    if hdr is None:
        raise SourceError(SOURCE, "allmonth.xls sem a coluna Rec_prob / allmonth.xls without the Rec_prob column")
    cols = {v: c for (r, c), v in heads.items() if r == hdr}
    cd, cs, cp, cn = cols.get("date", 0), cols.get("spread"), cols["rec_prob"], cols.get("nber_rec")
    out = []
    for r in sorted({r for r, _ in cells if r > hdr}):
        day = nyfed._as_day(cells.get((r, cd)), d1904)
        if not day:
            continue
        p = _num(cells.get((r, cp)))
        out.append({"date": day[:8] + "01", "spread": _num(cells.get((r, cs))) if cs is not None else None,
                    "prob": round(p * 100, 4) if p is not None and p <= 1 else p, "nber": _num(cells.get((r, cn))) if cn is not None else None})
    if not any(x["prob"] is not None for x in out):
        raise SourceError(SOURCE, "allmonth.xls sem probabilidades / allmonth.xls without probabilities")
    return out


def nyfed_model() -> tuple[list[dict], str, bool]:
    return cached("ecfc:rec:nyfed:v1", TTL, lambda: parse_allmonth(get_bytes(URL, SOURCE, timeout=60)))


def latest_prob(rows: list[dict]) -> dict | None:
    """The last month with a probability: {"target": "2027-10-01", "value": %, "spread_month": "2026-10-01", "spread"}."""
    hits = [x for x in rows if x.get("prob") is not None]
    if not hits:
        return None
    last = hits[-1]
    y, m = int(last["date"][:4]), int(last["date"][5:7])
    src = f"{y - 1}-{m:02d}-01"
    sp = next((x["spread"] for x in rows if x["date"] == src), None)
    return {"target": last["date"], "value": last["prob"], "spread_month": src, "spread": sp}


# ------------------------------------------------------------------ prediction markets

def _months_to(close: str | None, today: date) -> float | None:
    try:
        d = date.fromisoformat((close or "")[:10])
    except ValueError:
        return None
    return (d - today).days / 30.44


def pick_market(events: list[dict], iso3: str, today: date | None = None) -> dict | None:
    """The open binary 'recession' market about a country whose close is nearest to twelve months ahead."""
    pat = NAMES.get(iso3)
    if not pat:
        return None
    today = today or date.today()
    best = None
    for e in events or []:
        q = (e.get("question") or "").lower()
        outs = e.get("outcomes") or []
        if "recession" not in q or not re.search(pat, q) or e.get("kind") not in (None, "binary") or len(outs) != 1:
            continue
        p = outs[0].get("price")
        mo = _months_to(e.get("close_time") or outs[0].get("close_time"), today)
        if p is None or mo is None or mo <= 0:
            continue
        score = abs(mo - 12)
        if best is None or score < best[0]:
            best = (score, e, p)
    if not best:
        return None
    _, e, p = best
    return {"value": round(p * 100, 2), "question": e.get("question"), "close": (e.get("close_time") or "")[:10] or None,
            "url": e.get("url"), "venue": e.get("venue")}


def kalshi_pick(events: list[dict], iso3: str) -> dict | None:
    """Kalshi KXWRECSS: one market per country, ticker KXWRECSS-<yy>-<country> ("recession in 20yy")."""
    for e in events or []:
        for o in e.get("outcomes") or []:
            parts = (o.get("id") or "").upper().split("-")
            if len(parts) < 3 or KALSHI_CODES.get(parts[-1]) != iso3 or o.get("price") is None:
                continue
            year = f"20{parts[-2][-2:]}" if parts[-2][-2:].isdigit() else None
            return {"value": round(o["price"] * 100, 2), "question": f"{o.get('name') or iso3}: recession in {year or '?'}",
                    "year": year, "close": (o.get("close_time") or "")[:10] or None, "url": e.get("url"), "venue": "kalshi"}
    return None


def market(iso3: str) -> dict | None:
    """A market probability for a country (Polymarket first, then Kalshi), or None. Errors of the venues are swallowed:
    the caller falls back to a model."""
    try:
        events, _, _ = polymarket_gamma.search("recession", 40)
        hit = pick_market(events, iso3)
        if hit:
            return hit
    except (SourceError, LookupError, ValueError):
        pass
    try:
        events, _, _ = kalshi.series_events(KALSHI_SERIES)
        return kalshi_pick(events, iso3)
    except (SourceError, LookupError, ValueError):
        return None


def test() -> str:
    rows, _, _ = nyfed_model()
    last = latest_prob(rows)
    return f"NY Fed recession model: {last['value'] if last else '?'}% for {last['target'] if last else '?'}"
