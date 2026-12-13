"""NDF curves built from the trades reported to DTCC (XNDF).

Routes (public data):
  GET /api/fxndf?date=                  every NDF currency: composite points and implied yields at standard tenors
  GET /api/fxndf/{ccy}?date=&sessions=  one currency: every expiry traded in the last session and recent history

Method: fxrates.sdr_ndf reduces the latest DTCC session into forward points per expiry (trade outright minus the spot of
the same hour, volume-weighted median). A tenor is read by linear interpolation in days between the traded expiries,
from zero points at the value date, never beyond the last expiry plus 40 days. This composite is the close published
here; it is not a dealer's closing quote. Implied yield: the rate of the NDF currency that makes covered parity hold
with the dollar OIS curve. The change is against the previous session's composite.

Settlement fixings shown: the official rate of each currency where a free source publishes it (PTAX, CFETS central
parity, dólar observado, TRM, BNM, BCRA). KRW (KFTC MAR), TWD (TAIFX1), INR (FBIL), IDR (JISDOR) and PHP (BAP) fixings
have no free feed, so a central-bank reference rate is shown and marked "proxy"."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, fxbasis, fxrates
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import sdr_fx

TENORS = [("1W", 7), ("2W", 14), ("1M", 30), ("2M", 61), ("3M", 91), ("6M", 183), ("9M", 274), ("1Y", 365)]
CCYS = ["BRL", "CLP", "COP", "CNY", "INR", "IDR", "KRW", "MYR", "PHP", "TWD", "ARS"]
# currency -> (fxfix source, settlement rate the market uses, True when the source is only a proxy for it)
FIXINGS = {
    "BRL": ("ptax", "PTAX (PTAXV)", False), "CNY": ("cfets", "CFETS central parity", False), "CLP": ("clp", "Dólar observado", False),
    "COP": ("trm", "TRM", False), "MYR": ("bnm", "BNM (MYR reference)", False), "ARS": ("bcra", "BCRA A3500", False),
    "KRW": ("fed", "KFTC MAR18", True), "TWD": ("fed", "TAIFX1", True), "INR": ("fed", "FBIL", True),
    "IDR": ("ecb", "JISDOR", True), "PHP": ("ecb", "BAP PHP PM", True),
}


def fixing(ccy: str, day: date, errors: list[str]) -> dict | None:
    from . import fxfix
    src, market_rate, proxy = FIXINGS[ccy]
    try:
        series = [x for x in fxfix.series_of(fxfix.table(src, 20), f"USD{ccy}") if x[0] <= day.isoformat()]
    except SourceError as e:
        errors.append(f"{ccy} {src}: {e}")
        return None
    if not series:
        return None
    return {"value": series[-1][1], "date": series[-1][0], "source": fxfix.meta(src)["name"], "settles": market_rate, "proxy": proxy}


def composite(rows: list[dict], session: date, spot: float, usd: dict | None) -> dict:
    """{tenor: {points, outright, yield}} read off a session's expiries."""
    pts = fxbasis.rows_by_days(rows, session)
    out = {}
    for tenor, days in TENORS:
        p = fxbasis.interp_points(pts, days)
        if p is None:
            continue
        y = days / 365
        r_usd = fxrates.lin(usd["families"]["OIS"]["pts"], y) if usd and "OIS" in usd["families"] else None
        implied = fxbasis.implied_basis(spot + p, spot, y, r_usd, 0.0, True)[0] if r_usd is not None else None
        out[tenor] = {"points": p, "outright": spot + p, "yield": implied}
    return out


def session_ndf(ccy: str, day: date) -> dict | None:
    """One session's trades and composite for USD{ccy}, or None."""
    got = fxrates.sdr_ndf("USD", ccy, day)
    if not got or not got.get("rows"):
        return None
    sess = date.fromisoformat(got["date"])
    spot = fxbasis.spot_for("USD", ccy, sess)["value"]
    try:
        usd = fxrates.curve("USD", sess)
    except (SourceError, LookupError):
        usd = None
    return {"session": got["date"], "spot": spot, "rows": got["rows"], "tenors": composite(got["rows"], sess, spot, usd), "url": got["url"]}


def _row(ccy: str, day: date, errors: list[str]) -> dict | None:
    try:
        now = session_ndf(ccy, day)
        if not now:
            return None
        before = None
        try:
            before = session_ndf(ccy, date.fromisoformat(now["session"]) - timedelta(days=1))
        except (SourceError, LookupError) as e:
            errors.append(f"{ccy} D-1: {e}")
    except (SourceError, LookupError, ValueError) as e:
        errors.append(f"{ccy}: {e}")
        return None
    for tenor, cell in now["tenors"].items():
        prev = (before or {}).get("tenors", {}).get(tenor)
        cell["change"] = cell["outright"] - prev["outright"] if prev else None
    return {"ccy": ccy, "pair": f"USD{ccy}", "session": now["session"], "prev_session": (before or {}).get("session"),
            "spot": now["spot"], "tenors": now["tenors"], "trades": sum(r.get("n") or 0 for r in now["rows"]),
            "usd": sum(r.get("usd") or 0 for r in now["rows"]), "fixing": fixing(ccy, date.fromisoformat(now["session"]), errors)}


def matrix(q: dict) -> dict:
    day = fxrates.as_day(q.get("date"))
    errors: list[str] = []

    def compute():
        with ThreadPoolExecutor(max_workers=2) as pool:  # each session file is read once and shared by the pairs
            rows = [r for r in pool.map(lambda c: _row(c, day, errors), CCYS) if r]
        if not rows:
            raise SourceError(sdr_fx.SOURCE, "; ".join(errors) or "sem negócios / no trades")
        return {"rows": rows, "errors": errors}

    if config.MODE == "fixtures":
        got, ingested, stale = compute(), None, False
    else:
        got, ingested, stale = cached(f"fxfix:ndfm:{day.isoformat()}", 3600 if day >= date.today() else 86400, compute)
    return {"date": day.isoformat(), "tenors": [t for t, _ in TENORS], **got, "source": sdr_fx.SOURCE, "url": sdr_fx.PAGE,
            "ingested_at": ingested, "stale": stale, "computed": True, "fixture": config.MODE == "fixtures"}


def one(q: dict, ccy: str) -> dict:
    ccy = fxrates.check_ccy(ccy)
    if ccy not in CCYS:
        raise ValueError(f"NDF: {' '.join(CCYS)}")
    day = fxrates.as_day(q.get("date"))
    try:
        n = int(q.get("sessions") or 8)
    except ValueError:
        raise ValueError("sessions: 1-20") from None
    n = max(1, min(20, n))
    errors: list[str] = []
    history: list[dict] = []
    latest = None
    d = day
    for _ in range(n):
        try:
            got = session_ndf(ccy, d)
        except (SourceError, LookupError, ValueError) as e:
            errors.append(f"{d}: {e}")
            got = None
        if not got:
            break
        latest = latest or got
        history.append({"session": got["session"], "spot": got["spot"],
                        "tenors": {t: {"points": v["points"], "yield": v["yield"]} for t, v in got["tenors"].items()}})
        d = date.fromisoformat(got["session"]) - timedelta(days=1)
    if not latest:
        raise LookupError("; ".join(errors) or f"sem negócios de NDF de {ccy} / no {ccy} NDF trades")
    expiries = [{k: r.get(k) for k in ("date", "points", "mid", "lo", "hi", "n", "usd")}
                | {"days": (date.fromisoformat(r["date"]) - date.fromisoformat(latest["session"])).days} for r in latest["rows"]]
    return {"ccy": ccy, "pair": f"USD{ccy}", "session": latest["session"], "spot": latest["spot"], "tenors": latest["tenors"],
            "expiries": expiries, "history": history[::-1], "fixing": fixing(ccy, date.fromisoformat(latest["session"]), errors),
            "errors": errors, "source": sdr_fx.SOURCE, "url": latest["url"], "fetched_at": now_iso(), "computed": True,
            "fixture": config.MODE == "fixtures"}


ROUTES_GET = [
    (r"^/api/fxndf$", matrix),
    (r"^/api/fxndf/([A-Za-z]{3})$", one),
]
ROUTES_POST: list = []
