"""FXFM / FXIP 92 / ALLQ: FX volatility from real sources (GET /api/fxvol/<pair>?asof=), and the routes of the FX core
(quotes, curves, forwards, calendars), which live in fxquotes.py, fxrates.py and fxcal.py.

Sources of the term structure, each labelled, none mixed:
  sdr   implied volatility of the vanilla FX options reported to the DTCC repository (last three sessions, the newest
        that traded each maturity): premium and strike inverted with Garman-Kohlhagen on the spot of the execution time
        (Yahoo intraday) and the covered-parity forward. Packages and trades that give no volatility are left out. ATM =
        notional-weighted median of the strikes within 0.35 standard deviations of the forward; the 25-delta risk
        reversal and butterfly come from a quadratic smile through the day's strikes, only with five trades or more and
        strikes on both sides.
  etf   implied volatility of the options on the currency's US-listed ETF (FXE, FXY…): a proxy, marked as such. Chain
        from Cboe, else Yahoo, else Nasdaq; only out-of-the-money quotes whose spread is under 40% of the mid count.
  real  close-to-close volatility of the pair (24h / 1h from 5-minute bars), and
  ewma  a model: EWMA (0.94) reverting to the average of the history, what the screens showed before.
"""

import math
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import fxcal, fxquotes, fxrates
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import etf_options, sdr_fx

BUCKETS = [("1W", 7), ("2W", 14), ("3W", 21), ("1M", 30), ("2M", 61), ("3M", 91), ("4M", 122), ("6M", 183), ("9M", 274), ("1Y", 365), ("18M", 548), ("2Y", 730), ("3Y", 1096)]
ETF = {"EUR": "FXE", "JPY": "FXY", "GBP": "FXB", "AUD": "FXA", "CAD": "FXC", "CHF": "FXF"}
METAL_ETF = {"XAU": "GLD", "XAG": "SLV"}
WINDOWS = [("1W", 5), ("2W", 10), ("3W", 15), ("1M", 21), ("2M", 42), ("3M", 63), ("4M", 84), ("6M", 126), ("9M", 189), ("1Y", 252)]
SESSIONS = 3


# ------------------------------------------------------------------ Garman-Kohlhagen on the forward

def ncdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def black(f: float, k: float, vol: float, t: float, call: bool) -> float:
    """Undiscounted Black price, in quote currency per unit of base."""
    if vol <= 0 or t <= 0:
        return max(0.0, f - k if call else k - f)
    s = vol * math.sqrt(t)
    d1 = math.log(f / k) / s + s / 2
    return f * ncdf(d1) - k * ncdf(d1 - s) if call else k * ncdf(s - d1) - f * ncdf(-d1)


def implied(price: float, f: float, k: float, t: float, call: bool) -> float | None:
    """Volatility of an undiscounted price; None outside 0.5% - 150% or without time value."""
    intrinsic = max(0.0, f - k if call else k - f)
    if price <= intrinsic * (1 + 1e-9) or price >= (f if call else k):
        return None
    lo, hi = 0.005, 1.5
    if black(f, k, lo, t, call) > price or black(f, k, hi, t, call) < price:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        if black(f, k, mid, t, call) < price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ------------------------------------------------------------------ repository options

def normalise(row: list, b: str, q: str) -> dict | None:
    """A repository option row in the pair's terms: {"at", "expiry", "call" (on the base), "strike", "n" (base), "prem"
    (amount), "prem_ccy"}; None for another pair or an unreadable row."""
    at, c1, c2, n1, n2, call, put, k, prem, pc, en, venue, pkg = row
    if {c1, c2} != {b, q} or pkg:
        return None
    nb = n1 if c1 == b else n2
    nq = n2 if c1 == b else n1
    if call in (b, q):
        is_call = call == b
    elif put in (b, q):
        is_call = put == q
    else:
        return None
    if not nb or not nq or pc not in (b, q):
        return None
    ratio = nq / nb  # the two notionals state the strike in the pair's own order
    strike = k if abs(math.log(k / ratio)) <= abs(math.log(1 / k / ratio)) else 1 / k
    if abs(math.log(strike / ratio)) > 0.05:
        return None
    return {"at": at, "expiry": en, "call": is_call, "strike": strike, "n": nb, "prem": prem, "prem_ccy": pc, "venue": venue}


def trade_vol(o: dict, spot: float, fwd_at, df_quote) -> dict | None:
    """Volatility of one trade: fwd_at(years) and df_quote(years) are the pair's forward ratio F/S and the discount factor."""
    ex, en = date.fromisoformat(o["at"][:10]), date.fromisoformat(o["expiry"])
    days = (en - ex).days
    if days < 4 or days > 1200:
        return None
    t = days / 365
    f = spot * fwd_at(t)
    unit = o["prem"] / o["n"] if o["prem_ccy"] != o["base"] else o["prem"] / o["n"] * spot  # quote currency per unit of base
    v = implied(unit / df_quote(t), f, o["strike"], t, o["call"])
    if v is None:
        return None
    x = math.log(o["strike"] / f) / math.sqrt(t)
    return {"days": days, "vol": v, "x": x, "n": o["n"], "strike": o["strike"], "f": f, "call": o["call"], "at": o["at"], "expiry": o["expiry"], "otm": (o["strike"] >= f) == o["call"]}


def bucket(days: int) -> tuple[str, int] | None:
    b = min(BUCKETS, key=lambda t: abs(math.log(t[1] / days)))
    return b if abs(math.log(b[1] / days)) < 0.22 else None


def solve3(a: list[list[float]], y: list[float]) -> list[float] | None:
    """3x3 linear system (Cramer)."""
    def det(m):
        return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    d = det(a)
    if abs(d) < 1e-14:
        return None
    return [det([[y[i] if j == k else a[i][j] for j in range(3)] for i in range(3)]) / d for k in range(3)]


def fit_smile(pts: list[tuple[float, float, float]]) -> list[float] | None:
    """Weighted quadratic vol(z) = a + b z + c z² through (z, vol, weight)."""
    s = [sum(w * z ** p for z, _, w in pts) for p in range(5)]
    y = [sum(w * v * z ** p for z, v, w in pts) for p in range(3)]
    return solve3([[s[0], s[1], s[2]], [s[1], s[2], s[3]], [s[2], s[3], s[4]]], y)


def summarize(tv: list[dict]) -> list[dict]:
    """Per maturity: ATM, its range, trades, smile, 25-delta risk reversal and butterfly (vol points, %)."""
    by: dict[str, list[dict]] = {}
    for x in tv:
        bk = bucket(x["days"])
        if bk:
            by.setdefault(bk[0], []).append(x)
    out = []
    for label, days in BUCKETS:
        v = by.get(label)
        if not v:
            continue
        rough = statistics.median(x["vol"] for x in sorted(v, key=lambda x: abs(x["x"]))[:7])
        atm = [x for x in v if abs(x["x"]) <= 0.35 * rough and 0.4 * rough < x["vol"] < 2.5 * rough]
        if not atm:
            continue
        a = fxrates.weighted_median([x["vol"] for x in atm], [x["n"] for x in atm])
        vs = sorted(x["vol"] for x in atm)
        row = {"tenor": label, "days": days, "atm": round(100 * a, 4), "lo": round(100 * vs[0], 4), "hi": round(100 * vs[-1], 4), "n": len(atm),
               "notional": round(sum(x["n"] for x in v)), "trades": len(v), "date": max(x["at"] for x in v)[:10], "time": max(x["at"] for x in atm), "rr": None, "bf": None, "smile": None, "smile_n": 0}
        wing = [(x["x"] / a, x["vol"], min(x["n"], 5e7)) for x in v if (x["otm"] or abs(x["x"]) < 0.2 * a) and abs(x["x"] / a) < 2 and 0.5 * a < x["vol"] < 2 * a]
        if len(wing) >= 5 and any(z > 0.25 for z, _, _ in wing) and any(z < -0.25 for z, _, _ in wing):
            c = fit_smile(wing)
            if c and 0.5 * a < c[0] < 1.6 * a and -0.02 < c[2] < 0.5 * a and abs(c[1]) < 0.5 * a:
                z25 = 0.6745
                row.update(rr=round(200 * c[1] * z25, 4), bf=round(100 * c[2] * z25 ** 2, 4), smile=[round(x, 6) for x in c], smile_n=len(wing))
        out.append(row)
    return out


def drop_vol_outliers(rows: list[dict]) -> list[dict]:
    """A maturity with one or two trades, more than a third away from the line between its neighbours, is a bad report."""
    out = sorted(rows, key=lambda r: r["days"])
    i = 1
    while i < len(out) - 1:
        a, x, b = out[i - 1], out[i], out[i + 1]
        line = a["atm"] + (b["atm"] - a["atm"]) * (x["days"] - a["days"]) / (b["days"] - a["days"])
        if x["n"] <= 2 and abs(x["atm"] / line - 1) > 0.33:
            out.pop(i)
            i = max(1, i - 1)
        else:
            i += 1
    return out


def sdr_vols(b: str, q: str, d: date) -> dict | None:
    try:
        days = sdr_fx.latest("FOREX", d, sessions=SESSIONS, back=7)
    except SourceError:
        return None
    cb, cq = fxrates.pair_curves(b, q, d)
    fam = fxrates.pick_family(cb, cq)

    def fwd_at(t):
        return fxrates.cip(1.0, cb, cq, t, fam) if fam else 1.0

    def df(t):
        r = fxrates.lin(cq["families"][fam]["pts"], t) if fam else 0
        return 1 / fxrates.growth(r or 0, t)

    rows, used, spots = [], 0, {}
    for s in days:
        got = []
        for raw in s["options"]:
            o = normalise(raw, b, q)
            if not o:
                continue
            o["base"] = b
            ex = date.fromisoformat(o["at"][:10])
            if ex not in spots:
                try:
                    spots[ex] = fxrates.intraday(b, q, ex)
                except (SourceError, LookupError, ValueError):
                    spots[ex] = []
            sp = fxrates.spot_at(spots[ex], datetime.fromisoformat(o["at"].replace("Z", "+00:00")).timestamp())
            if not sp:
                continue
            used += 1
            x = trade_vol(o, sp, fwd_at, df)
            if x:
                got.append(x)
        for r in summarize(got):  # the newest session that traded each maturity
            if not any(o["tenor"] == r["tenor"] for o in rows):
                rows.append({**r, "session": s["date"]})
    rows = drop_vol_outliers(rows)
    if not rows:
        return None
    return {"rows": rows, "date": days[0]["date"], "read": used, "source": sdr_fx.SOURCE, "url": sdr_fx.PAGE, "family": fam}


# ------------------------------------------------------------------ ETF options (proxy)

def etf_vols(b: str, q: str, d: date) -> dict | None:
    """ATM and 25-delta skew per expiry of the ETF's chain (today only)."""
    sym, inv = None, False
    if b in METAL_ETF and q == "USD":
        sym = METAL_ETF[b]
    elif q == "USD" and b in ETF:
        sym = ETF[b]
    elif b == "USD" and q in ETF:
        sym, inv = ETF[q], True
    if not sym or d < date.today():
        return None
    ch = etf_options.chain(sym)
    s = ch["spot"]
    out = []
    for en, legs in sorted(ch["expiries"].items()):
        days = (date.fromisoformat(en) - d).days
        if days < 5 or days > 800:
            continue
        t = days / 365
        pts = []
        for k, side, bid, ask, oi in legs:
            mid = (bid + ask) / 2
            call = side == "call"
            if bid <= 0 or ask <= bid or (ask - bid) > 0.4 * mid or (k >= s) != call or abs(math.log(k / s)) > 0.25:
                continue
            v = implied(mid, s, k, t, call)
            if v:
                pts.append((math.log(k / s) / math.sqrt(t), v, max(1.0, oi or 0)))
        if len(pts) < 2:
            continue
        near = sorted(pts, key=lambda p: abs(p[0]))[:4]
        atm = statistics.median(p[1] for p in near)
        if abs(near[0][0]) > 0.6 * atm:
            continue
        row = {"tenor": en, "days": days, "expiry": en, "atm": round(100 * atm, 4), "lo": round(100 * min(p[1] for p in near), 4), "hi": round(100 * max(p[1] for p in near), 4),
               "n": len(pts), "rr": None, "bf": None, "smile": None, "date": d.isoformat(), "oi": round(sum(p[2] for p in pts))}
        z = [(x / atm, v, w) for x, v, w in pts]
        if len(z) >= 5 and any(p[0] > 0.25 for p in z) and any(p[0] < -0.25 for p in z):
            c = fit_smile([(a, v, 1.0) for a, v, _ in z])
            if c and 0.5 * atm < c[0] < 1.6 * atm and abs(c[1]) < 0.6 * atm and -0.02 < c[2] < 0.6 * atm:
                # for a dollar-base pair the ETF moves the other way: the skew changes side
                row.update(rr=round(200 * c[1] * 0.6745 * (-1 if inv else 1), 4), bf=round(100 * c[2] * 0.6745 ** 2, 4), smile=[round(c[0], 6), round(-c[1] if inv else c[1], 6), round(c[2], 6)], smile_n=len(z))
        out.append(row)
    return {"rows": out, "symbol": sym, "spot": s, "date": ch["date"], "source": ch["source"], "url": ch["url"], "proxy": True} if out else None


# ------------------------------------------------------------------ the pair's own history

def realized(closes: list[float], n: int) -> float | None:
    r = [math.log(b / a) for a, b in zip(closes, closes[1:])][-n:]
    if len(r) < min(n, 5):
        return None
    m = sum(r) / len(r)
    return 100 * math.sqrt(sum((x - m) ** 2 for x in r) / max(1, len(r) - 1) * 252)


def ewma(closes: list[float], years: float, lam: float = 0.94) -> float | None:
    """The model the screens label 'EWMA': today's EWMA variance reverting to the sample's with a 3-month half-life."""
    r = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    if len(r) < 60:
        return None
    v = sum(x * x for x in r[:20]) / 20
    for x in r:
        v = lam * v + (1 - lam) * x * x
    lr, k = sum(x * x for x in r) / len(r), math.log(2) / 0.25
    w = (1 - math.exp(-k * years)) / (k * years) if years > 0 else 1.0
    return 100 * math.sqrt((lr + (v - lr) * w) * 252)


def intraday_vol(bars: list[tuple[int, float]], hours: float, now: float) -> tuple[float, int] | None:
    """Annualised volatility of 5-minute returns over the last hours (trading hours: 24 x 260 a year)."""
    x = [c for t, c in bars if now - hours * 3600 <= t <= now]
    r = [math.log(b / a) for a, b in zip(x, x[1:]) if a > 0]
    if len(r) < 6:
        return None
    step = (max(t for t, _ in bars if t <= now) - min(t for t, _ in bars if t >= now - hours * 3600)) / max(1, len(r))
    if step <= 0:
        return None
    return 100 * math.sqrt(sum(v * v for v in r) / len(r) * (260 * 86400 / step)), len(r)


_mem: dict[tuple, tuple[float, dict]] = {}


def fxvol(b: str, q: str, d: date) -> dict:
    key = (b, q, d)
    hit = _mem.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    errors: dict[str, str] = {}
    metal = b in METAL_ETF
    out: dict = {"pair": b + q, "asof": d.isoformat(), "sources": {}, "errors": errors, "fetched_at": now_iso()}

    def run(name, fn):
        try:
            return fn()
        except (SourceError, LookupError, ValueError, KeyError, ZeroDivisionError) as e:
            errors[name] = str(e)
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        fs = {"sdr": pool.submit(run, "sdr", lambda: None if metal else sdr_vols(b, q, d)), "etf": pool.submit(run, "etf", lambda: etf_vols(b, q, d))}
        fh = pool.submit(run, "history", lambda: None if metal else fxrates.history(b, q, max(3, (date.today() - d).days // 365 + 3)))
        for k, f in fs.items():
            x = f.result()
            if x:
                out["sources"][k] = x
        h = fh.result()
    if h:
        bars = [x for x in h["bars"] if x[0] <= d.isoformat()]
        cl = [x[1] for x in bars]
        if len(cl) > 30:
            out.update(spot=cl[-1], spot_date=bars[-1][0], spot_source=h["source"])
            out["sources"]["real"] = {"rows": [{"tenor": t, "days": dict(BUCKETS)[t], "atm": round(v, 4), "window": n, "date": bars[-1][0]} for t, n in WINDOWS if (v := realized(cl, n)) is not None],
                                      "date": bars[-1][0], "source": h["source"]}
            out["sources"]["ewma"] = {"rows": [{"tenor": t, "days": n, "atm": round(v, 4), "date": bars[-1][0]} for t, n in BUCKETS if (v := ewma(cl[-760:], n / 365)) is not None],
                                      "date": bars[-1][0], "source": "EWMA 0.94 (model)", "model": True}
            if d == date.today():
                def intr():
                    x = fxrates.intraday(b, q, d - timedelta(days=1)) + fxrates.intraday(b, q, d)
                    now = x[-1][0] if x else time.time()
                    return [(lab, r) for lab, hrs in (("1H", 1.1), ("24H", 24.0)) if (r := intraday_vol(x, hrs, now))]
                for lab, r in run("intraday", intr) or []:
                    out["sources"]["real"]["rows"].insert(0, {"tenor": lab, "days": 1, "atm": round(r[0], 4), "window": r[1], "date": now_iso(), "intraday": True})
    _mem[key] = (time.time(), out)
    if len(_mem) > 200:
        _mem.clear()
    return out


def h_fxvol(q, pair):
    p = pair.upper()
    d = fxrates.as_day(q.get("asof"))
    if p[:3] in METAL_ETF and p[3:] == "USD":
        return fxvol(p[:3], "USD", d)
    b, c = fxrates.check_pair(p)
    if fxrates.market_pair(b, c) != (b, c):
        raise ValueError(f"use o par na convenção do mercado: {''.join(fxrates.market_pair(b, c))} / use the market's own order: {''.join(fxrates.market_pair(b, c))}")
    return fxvol(b, c, d)


ROUTES_GET: list = [
    (r"^/api/fxvol/([A-Za-z]{6})$", h_fxvol),
    *fxquotes.ROUTES,
    *fxrates.ROUTES,
    *fxcal.ROUTES,
]
ROUTES_POST: list = []
