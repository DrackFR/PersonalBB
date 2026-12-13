"""Emerging-market country monitor (OTC): each currency's spot, moves, rates, NDF yield and official fixing.

Routes (public data):
  GET /api/fxem?region=ALL|LATAM|EMEA|ASIA&date=

Method: spot and moves from Yahoo daily closes (USDxxx, indicative over-the-counter mid; Yahoo's bid/ask for currencies
is not reliable, so no bid/ask is shown). Realised volatility is the standard deviation of the last 22 daily log
returns, annualised by sqrt(252). Policy rate (BIS), three-month and ten-year rates from fxrates.curve. NDF 3M implied
yield from fxndf (DTCC trades). Fixing: the home central bank's official rate (fxfix sources); HKD, SGD, INR, KRW,
TWD, THB, IDR, PHP, HUF, MXN and ZAR use a foreign reference rate, named in the row.

Colombia (TRM) and Peru (BCRP interbank) take spot and moves from the official daily series, because Yahoo's jumps
between two levels for days; the row names the source.

One-day bad ticks of the Yahoo series are dropped before the moves (despike). Limits: there is no free feed of dealers' quotes; rows missing a figure show it empty, never zero."""

import math
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, fxndf, fxrates
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import yahoo

REGIONS = {"LATAM": ["BRL", "MXN", "CLP", "COP", "PEN", "ARS"],
           "EMEA": ["PLN", "HUF", "CZK", "RON", "TRY", "ILS", "ZAR"],
           "ASIA": ["CNY", "HKD", "SGD", "INR", "KRW", "TWD", "THB", "IDR", "MYR", "PHP"]}
COUNTRY = {"BRL": ("Brasil", "Brazil"), "MXN": ("México", "Mexico"), "CLP": ("Chile", "Chile"), "COP": ("Colômbia", "Colombia"),
           "PEN": ("Peru", "Peru"), "ARS": ("Argentina", "Argentina"), "PLN": ("Polônia", "Poland"), "HUF": ("Hungria", "Hungary"),
           "CZK": ("Tchéquia", "Czechia"), "RON": ("Romênia", "Romania"), "TRY": ("Turquia", "Turkey"), "ILS": ("Israel", "Israel"),
           "ZAR": ("África do Sul", "South Africa"), "CNY": ("China", "China"), "HKD": ("Hong Kong", "Hong Kong"),
           "SGD": ("Singapura", "Singapore"), "INR": ("Índia", "India"), "KRW": ("Coreia", "Korea"), "TWD": ("Taiwan", "Taiwan"),
           "THB": ("Tailândia", "Thailand"), "IDR": ("Indonésia", "Indonesia"), "MYR": ("Malásia", "Malaysia"),
           "PHP": ("Filipinas", "Philippines")}
HOME_FIX = {"BRL": "ptax", "CNY": "cfets", "TRY": "tcmb", "ILS": "boi", "CZK": "cnb", "RON": "bnr", "MYR": "bnm", "ARS": "bcra",
            "COP": "trm", "CLP": "clp", "PLN": "nbp", "MXN": "ecb", "ZAR": "ecb", "HKD": "ecb", "SGD": "ecb", "INR": "ecb",
            "KRW": "ecb", "THB": "ecb", "IDR": "ecb", "PHP": "ecb", "HUF": "ecb", "TWD": "fed", "PEN": "bcrp"}
# currencies whose Yahoo series jumps between two levels for days: spot and moves come from the official daily series
OFFICIAL_SPOT = {"COP": "trm", "PEN": "bcrp"}


def despike(rows: list[tuple]) -> list[tuple]:
    """Drop a close that jumps away from both neighbours by over 1.5% while they agree: Yahoo's EM series carry such
    one-day bad ticks (COP, PEN). The last close is kept (nothing to compare it with)."""
    out = list(rows[:1])
    for i in range(1, len(rows) - 1):
        p, c, n = out[-1][1], rows[i][1], rows[i + 1][1]
        if abs(c / p - 1) > 0.015 and abs(c / n - 1) > 0.015 and (c - p) * (c - n) > 0 and abs(n / p - 1) < 0.015:
            continue
        out.append(rows[i])
    return out + list(rows[len(rows) - 1:]) if len(rows) > 1 else out


def moves(bars: list[tuple], day: str) -> dict | None:
    """From daily (date, close) rows up to `day`: last value, changes and 22-day realised volatility (%)."""
    rows = despike([(d, c) for d, c in bars if d <= day and c])
    if len(rows) < 2:
        return None
    last_date, last = rows[-1]
    cal = date.fromisoformat(last_date)

    def since(cut: str):
        before = [c for d, c in rows if d <= cut]
        return last / before[-1] - 1 if before else None

    tail = [c for _, c in rows[-23:]]
    rets = [math.log(b / a) for a, b in zip(tail, tail[1:])]
    return {"spot": last, "date": last_date, "1d": last / rows[-2][1] - 1,
            "1w": since((cal - timedelta(days=7)).isoformat()), "1m": since((cal - timedelta(days=30)).isoformat()),
            "ytd": since(f"{cal.year - 1}-12-31"), "1y": since((cal - timedelta(days=365)).isoformat()),
            "vol_1m": statistics.pstdev(rets) * math.sqrt(252) * 100 if len(rets) >= 15 else None,
            "spark": [c for _, c in rows[-60:]]}


def _bars(ccy: str, day: date) -> list[tuple]:
    if config.MODE == "fixtures":
        from .sources.cbank_fixings import _USD
        base = 1 / _USD.get(ccy, 0.1)
        out, d = [], day
        for i in range(300):
            if d.weekday() < 5:
                out.append((d.isoformat(), base * (1 + 0.03 * math.sin((i + len(ccy)) / 17))))
            d -= timedelta(days=1)
        return out[::-1]
    h = yahoo.history(f"{ccy}=X", day - timedelta(days=420))
    return [(b[0], b[4]) for b in h["bars"] if b[4] and date.fromisoformat(b[0]).weekday() < 5]


def fixing_of(ccy: str, day: date) -> dict | None:
    from . import fxfix
    src = HOME_FIX.get(ccy)
    if not src:
        return None
    series = [x for x in fxfix.series_of(fxfix.table(src, 20), f"USD{ccy}") if x[0] <= day.isoformat()]
    if not series:
        return None
    return {"value": series[-1][1], "date": series[-1][0], "source": fxfix.meta(src)["name"]}


def history_of(ccy: str, day: date, errors: list[str]) -> tuple[list[tuple], str]:
    """Daily (date, close) rows and their source: the official series where Yahoo's is unreliable."""
    src = OFFICIAL_SPOT.get(ccy)
    if src and config.MODE != "fixtures":
        from . import fxfix
        try:
            rows = fxfix.series_of(fxfix.table(src, 400 + max(0, (date.today() - day).days)), f"USD{ccy}")
            if len(rows) >= 2:
                return rows, fxfix.meta(src)["name"]
        except SourceError as e:
            errors.append(f"{ccy} {src}: {e}")
    return _bars(ccy, day), "Yahoo Finance"


def row(ccy: str, day: date, errors: list[str]) -> dict | None:
    try:
        bars, spot_source = history_of(ccy, day, errors)
        m = moves(bars, day.isoformat())
    except (SourceError, LookupError, ValueError) as e:
        errors.append(f"{ccy}: {e}")
        return None
    if not m:
        return None
    out = {"ccy": ccy, "pair": f"USD{ccy}", "country": list(COUNTRY[ccy]), **m, "spot_source": spot_source,
           "policy": None, "three_month": None, "ten_year": None, "ndf_3m": None, "fixing": None}
    try:
        c = fxrates.curve(ccy, day)
        out["policy"] = {k: c["policy"][k] for k in ("value", "date", "prev", "changed")} if c.get("policy") else None
        out["three_month"], out["ten_year"] = c.get("three"), c.get("ten")
    except (SourceError, LookupError, ValueError) as e:
        errors.append(f"{ccy} curve: {e}")
    if ccy in fxndf.CCYS:
        try:
            got = fxndf.session_ndf(ccy, day)
            cell = (got or {}).get("tenors", {}).get("3M")
            if cell:
                out["ndf_3m"] = {"yield": cell["yield"], "points": cell["points"], "session": got["session"]}
        except (SourceError, LookupError, ValueError) as e:
            errors.append(f"{ccy} NDF: {e}")
    try:
        out["fixing"] = fixing_of(ccy, day)
    except (SourceError, LookupError) as e:
        errors.append(f"{ccy} fixing: {e}")
    return out


def monitor(q: dict) -> dict:
    region = (q.get("region") or "ALL").upper()
    if region != "ALL" and region not in REGIONS:
        raise ValueError(f"region: ALL {' '.join(REGIONS)}")
    day = fxrates.as_day(q.get("date"))
    errors: list[str] = []
    wanted = [(r, c) for r, cs in REGIONS.items() if region in ("ALL", r) for c in cs]

    def compute():
        with ThreadPoolExecutor(max_workers=4) as pool:
            got = list(pool.map(lambda x: (x[0], row(x[1], day, errors)), wanted))
        rows = [{"region": r, **v} for r, v in got if v]
        if not rows:
            raise SourceError("Yahoo Finance", "; ".join(errors) or "sem dados / no data")
        return {"rows": rows, "errors": errors}

    if config.MODE == "fixtures":
        got, ingested, stale = compute(), None, False
    else:
        got, ingested, stale = cached(f"fxfix:em:{region}:{day.isoformat()}", 1800 if day >= date.today() else 86400, compute)
    return {"region": region, "date": day.isoformat(), **got, "ingested_at": ingested, "stale": stale,
            "fetched_at": now_iso(), "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/fxem$", monitor)]
ROUTES_POST: list = []
