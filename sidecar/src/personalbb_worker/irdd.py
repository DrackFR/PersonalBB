"""IRDD: a swap's own terms — schedule, accruals, pricing and risk of one trade typed by the user.

The user gives the product (its market-standard conventions come from dlib.py), the start, the tenor or end date, the
notional, the fixed rate (blank = the par rate) and the side; optional overrides change the fixed-leg frequency and day
count, the payment lag and the business-day rule — the terms of a specific confirmation rather than the standard ones.

Schedule  periods generated backward from the unadjusted end date (a short first stub when the tenor is not a whole
          number of periods), each date adjusted with the product's business-day rule on its currency's holiday
          calendar (fxcal.py: rule-based calendars; one-off holidays are not in a rule). Payment = accrual end + lag.
Accrual   ACT/360, ACT/365F, 30/360 (bond basis), ACT/ACT ISDA, or business days / 252 (BRL, calendar_br).
Pricing   single curve: the OIS or IBOR curve bootstrapped from that day's DTCC public swap prints (swapcurves.py).
          Float period rate = (DF(start) / DF(end) − 1) / τ (compounded overnight = simple forward over the period for
          OIS; the IBOR projection on the same curve is an approximation: no basis, no separate discounting curve).
          PV fixed = N·K·Σ τ·DF(pay), PV float = N·Σ τ·F·DF(pay); NPV for the fixed payer = PV float − PV fixed;
          par rate = PV float / (N·Σ τ·DF); DV01 = NPV(zero curve + 1 bp, continuous) − NPV; PV01 = N·Σ τ·DF·1 bp.
          BRL DI × pré is one zero-coupon exchange: fixed N·((1 + K)^(DU/252) − 1), float N·(DF(start)/DF(end) − 1).
Time      curve time = calendar days from the curve date / 365.25 (the convention of swapcurves' tenor grid).
A trade that started before the curve date needs past fixings, which are not here: refused with that reason.
"""

import calendar as _cal
import math
from datetime import date, timedelta

from . import config, fxcal, ratesmath as M
from . import swapcurves as SW
from .calendar_br import business_days
from .net import now_iso

# product → curve id, holiday calendar, fixed (months, day count), float (months, day count), spot lag, payment lag, bdc
PRODUCTS = {
    "USD-SOFR-OIS": dict(curve="USD-SOFR", cal="USD", fixed=(12, "ACT/360"), float=(12, "ACT/360"), spot=2, lag=2, bdc="MF"),
    "USD-FF-OIS": dict(curve="USD-FF", cal="USD", fixed=(12, "ACT/360"), float=(12, "ACT/360"), spot=2, lag=2, bdc="MF"),
    "EUR-ESTR-OIS": dict(curve="EUR-ESTR", cal="EUR", fixed=(12, "ACT/360"), float=(12, "ACT/360"), spot=2, lag=1, bdc="MF"),
    "EUR-EURIBOR6M-IRS": dict(curve="EUR-EURIBOR", cal="EUR", fixed=(12, "30/360"), float=(6, "ACT/360"), spot=2, lag=0, bdc="MF"),
    "GBP-SONIA-OIS": dict(curve="GBP-SONIA", cal="GBP", fixed=(12, "ACT/365F"), float=(12, "ACT/365F"), spot=0, lag=0, bdc="MF"),
    "JPY-TONA-OIS": dict(curve="JPY-TONA", cal="JPY", fixed=(12, "ACT/365F"), float=(12, "ACT/365F"), spot=2, lag=2, bdc="MF"),
    "CHF-SARON-OIS": dict(curve="CHF-SARON", cal="CHF", fixed=(12, "ACT/360"), float=(12, "ACT/360"), spot=2, lag=2, bdc="MF"),
    "BRL-DIxPRE": dict(curve="BRL-CDI", cal="BRL", fixed=(0, "BUS/252"), float=(0, "BUS/252"), spot=0, lag=0, bdc="F"),
}
DAY_COUNTS = ("ACT/360", "ACT/365F", "30/360", "ACT/ACT", "BUS/252")
BDCS = {"MF": ("Dia útil seguinte modificado", "Modified Following"), "F": ("Dia útil seguinte", "Following"),
        "P": ("Dia útil anterior", "Preceding"), "U": ("Sem ajuste", "Unadjusted")}
FREQS = (1, 3, 6, 12)
BP = 1e-4


# ------------------------------------------------------------------ dates (pure)

def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, _cal.monthrange(y, m)[1]))


def adjust(d: date, bdc: str, cal: str) -> date:
    if bdc == "U":
        return d
    if bdc == "P":
        while fxcal.is_off(d, (cal,)):
            d -= timedelta(days=1)
        return d
    a = d
    while fxcal.is_off(a, (cal,)):
        a += timedelta(days=1)
    if bdc == "MF" and a.month != d.month:
        a = d
        while fxcal.is_off(a, (cal,)):
            a -= timedelta(days=1)
    return a


def add_business(d: date, n: int, cal: str) -> date:
    return fxcal.add_business(d, n, (cal,)) if n > 0 else d


def parse_tenor(s: str) -> tuple[int, int]:
    """'5Y' → (60 months, 0 days); '18M' → (18, 0); '3W' → (0, 21); '10D' → (0, 10)."""
    s = (s or "").strip().upper()
    if len(s) < 2 or not s[:-1].isdigit() or s[-1] not in "DWMY":
        raise ValueError("tenor: número + D, W, M ou Y (ex.: 5Y, 18M) / tenor: number + D, W, M or Y (e.g. 5Y, 18M)")
    n = int(s[:-1])
    if n <= 0 or (s[-1] == "Y" and n > 60):
        raise ValueError("tenor: entre 1D e 60Y / tenor: between 1D and 60Y")
    return {"D": (0, n), "W": (0, 7 * n), "M": (n, 0), "Y": (12 * n, 0)}[s[-1]]


def schedule(start: date, end: date, months: int, bdc: str, cal: str) -> list[tuple[date, date]]:
    """Adjusted accrual periods, generated backward from the unadjusted end (short front stub). months 0 = one period."""
    if end <= start:
        raise ValueError("fim antes do início / end before start")
    if months == 0:
        return [(adjust(start, bdc, cal), adjust(end, bdc, cal))]
    unadj = [end]
    k = 1
    while True:
        d = add_months(end, -months * k)
        if d <= start + timedelta(days=6):  # a stub shorter than a week merges into the first period
            break
        unadj.append(d)
        k += 1
    unadj.append(start)
    unadj.reverse()
    adj = [adjust(d, bdc, cal) for d in unadj]
    return [(a, b) for a, b in zip(adj, adj[1:]) if b > a]


def year_frac(a: date, b: date, dc: str, cal: str = "BRL") -> float:
    if dc == "ACT/360":
        return (b - a).days / 360
    if dc == "ACT/365F":
        return (b - a).days / 365
    if dc == "30/360":
        d1, d2 = min(a.day, 30), b.day
        if d1 == 30 and d2 == 31:
            d2 = 30
        return (360 * (b.year - a.year) + 30 * (b.month - a.month) + (d2 - d1)) / 360
    if dc == "ACT/ACT":
        if a.year == b.year:
            return (b - a).days / (366 if _cal.isleap(a.year) else 365)
        f = (date(a.year + 1, 1, 1) - a).days / (366 if _cal.isleap(a.year) else 365)
        f += b.year - a.year - 1
        return f + (b - date(b.year, 1, 1)).days / (366 if _cal.isleap(b.year) else 365)
    if dc == "BUS/252":
        return business_days(a, b) / 252
    raise ValueError(f"day count: {', '.join(DAY_COUNTS)}")


# ------------------------------------------------------------------ pricing (pure)

def bumped(curve: M.Curve, bp: float) -> M.Curve:
    """The curve with every zero rate (continuous) shifted by bp basis points."""
    return M.Curve([(t, math.exp(l - bp * BP * t)) for t, l in zip(curve.t[1:], curve.lndf[1:])])


def price(curve: M.Curve, val: date, terms: dict) -> dict:
    """Legs, PVs, par rate and risk of a swap on `curve` (time 0 = val). terms: start, end, notional, rate (% or None),
    side (pay|receive fixed), fixed_months, fixed_dc, float_months, float_dc, lag, bdc, cal."""
    cal, bdc = terms["cal"], terms["bdc"]
    N = terms["notional"]

    def t_of(d: date) -> float:
        return (d - val).days / 365.25

    def legs(c: M.Curve):
        fixed, flt = [], []
        for a, b in schedule(terms["start"], terms["end"], terms["fixed_months"], bdc, cal):
            pay = add_business(b, terms["lag"], cal)
            fixed.append({"start": a, "end": b, "pay": pay, "tau": year_frac(a, b, terms["fixed_dc"], cal), "df": c.df(t_of(pay))})
        for a, b in schedule(terms["start"], terms["end"], terms["float_months"], bdc, cal):
            pay = add_business(b, terms["lag"], cal)
            ds, de = c.df(t_of(a)), c.df(t_of(b))
            tau = year_frac(a, b, terms["float_dc"], cal)
            fwd = (ds / de - 1) / tau if ds and de and tau > 0 else None
            flt.append({"start": a, "end": b, "pay": pay, "tau": tau, "df": c.df(t_of(pay)), "rate": fwd})
        return fixed, flt

    def value(c: M.Curve, k: float | None):
        fixed, flt = legs(c)
        if any(p["df"] is None for p in fixed + flt) or any(p["rate"] is None for p in flt):
            raise ValueError("a curva do dia não cobre o prazo da operação / the day's curve does not reach the trade's end")
        zero = terms["fixed_dc"] == "BUS/252" and terms["fixed_months"] == 0
        pv_float = N * sum(p["tau"] * p["rate"] * p["df"] for p in flt)
        if zero:  # BRL DI × pré: (1 + K)^(DU/252) − 1 on the notional
            p = fixed[0]
            par = ((1 + flt[0]["rate"] * flt[0]["tau"]) ** (1 / p["tau"]) - 1) if p["tau"] > 0 else None
            kk = par if k is None else k
            pv_fixed = N * ((1 + kk) ** p["tau"] - 1) * p["df"]
            annuity = p["tau"] * (1 + kk) ** (p["tau"] - 1) * p["df"]  # d PV_fixed / dK per unit notional
        else:
            annuity = sum(p["tau"] * p["df"] for p in fixed)
            par = pv_float / (N * annuity) if annuity else None
            kk = par if k is None else k
            pv_fixed = N * kk * annuity
        sign = 1 if terms["side"] == "pay" else -1
        return {"fixed": fixed, "float": flt, "pv_fixed": pv_fixed, "pv_float": pv_float, "npv": sign * (pv_float - pv_fixed),
                "par": par, "rate": kk, "annuity": annuity}

    k = terms["rate"] / 100 if terms["rate"] is not None else None
    base = value(curve, k)
    up = value(bumped(curve, 1), base["rate"])
    for p in base["fixed"]:
        p["amount"] = N * base["rate"] * p["tau"] if not (terms["fixed_months"] == 0 and terms["fixed_dc"] == "BUS/252") \
            else N * ((1 + base["rate"]) ** p["tau"] - 1)
        p["pv"] = p["amount"] * p["df"]
    for p in base["float"]:
        p["amount"] = N * p["rate"] * p["tau"]
        p["pv"] = p["amount"] * p["df"]
    for leg in ("fixed", "float"):
        for p in base[leg]:
            for key in ("start", "end", "pay"):
                p[key] = p[key].isoformat()
            if p.get("rate") is not None:
                p["rate"] *= 100
    return {"fixed": base["fixed"], "float": base["float"], "pv_fixed": base["pv_fixed"], "pv_float": base["pv_float"],
            "npv": base["npv"], "par_rate": base["par"] * 100 if base["par"] is not None else None, "fixed_rate": base["rate"] * 100,
            "dv01": up["npv"] - base["npv"], "pv01": N * base["annuity"] * BP}


# ------------------------------------------------------------------ route

def canon(pid: str | None) -> str:
    """The product id as listed (case-insensitive: brl-dixpre → BRL-DIxPRE); unknown ids come back upper-cased."""
    up = (pid or "USD-SOFR-OIS").strip().upper()
    return next((k for k in PRODUCTS if k.upper() == up), up)


def _float(q, key, default=None, lo=None, hi=None) -> float | None:
    raw = (q.get(key) or "").strip().replace(",", ".")
    if not raw:
        return default
    try:
        x = float(raw)
    except ValueError:
        raise ValueError(f"{key}: número / {key}: a number") from None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError(f"{key}: entre {lo} e {hi} / {key}: between {lo} and {hi}")
    return x


def terms_from(q, val: date) -> tuple[str, dict, dict]:
    pid = canon(q.get("product"))
    if pid not in PRODUCTS:
        raise ValueError(f"product: {', '.join(PRODUCTS)}")
    p = PRODUCTS[pid]
    cal = p["cal"]
    start_s = (q.get("start") or "").strip()
    start = date.fromisoformat(start_s) if start_s else add_business(val, p["spot"], cal)
    if start < val:
        raise ValueError("início antes da data da curva: os fixings passados não estão disponíveis / start before the curve "
                         "date: past fixings are not available")
    end_s = (q.get("end") or "").strip()
    if end_s:
        end = date.fromisoformat(end_s)
    else:
        mo, dd = parse_tenor(q.get("tenor") or "5Y")
        end = add_months(start, mo) + timedelta(days=dd)
    if (end - start).days > 60 * 366:
        raise ValueError("prazo acima de 60 anos / tenor above 60 years")
    fm = int(_float(q, "fixed_months", p["fixed"][0]))
    fdc = (q.get("fixed_dc") or p["fixed"][1]).upper()
    if fdc not in DAY_COUNTS:
        raise ValueError(f"fixed_dc: {', '.join(DAY_COUNTS)}")
    if pid != "BRL-DIxPRE" and fm not in FREQS:
        raise ValueError("fixed_months: 1, 3, 6, 12")
    bdc = (q.get("bdc") or p["bdc"]).upper()
    if bdc not in BDCS:
        raise ValueError(f"bdc: {', '.join(BDCS)}")
    side = (q.get("side") or "pay").lower()
    if side not in ("pay", "receive"):
        raise ValueError("side: pay ou receive / side: pay or receive")
    t = {"start": start, "end": end, "notional": _float(q, "notional", 10_000_000.0, 1, 1e12), "rate": _float(q, "rate", None, -5, 100),
         "side": side, "fixed_months": fm, "fixed_dc": fdc, "float_months": p["float"][0], "float_dc": p["float"][1],
         "lag": int(_float(q, "lag", p["lag"], 0, 10)), "bdc": bdc, "cal": cal}
    overrides = {k: q.get(k) for k in ("fixed_months", "fixed_dc", "lag", "bdc") if q.get(k)}
    return pid, t, overrides


def h_price(q):
    """GET /api/dlib/price?product=&start=&tenor=|end=&notional=&rate=&side=pay|receive[&fixed_months=&fixed_dc=&lag=&bdc=&date=]"""
    s = SW.latest((q.get("date") or "").strip() or None)
    cid = PRODUCTS.get(canon(q.get("product")), PRODUCTS["USD-SOFR-OIS"])["curve"]
    curve = SW.built_curve(s, cid)
    if curve is None:
        raise LookupError(f"{cid}: sem negócios suficientes em {s['date']} para montar a curva / not enough prints on {s['date']} to build the curve")
    val = date.fromisoformat(s["date"])
    pid, terms, overrides = terms_from(q, val)
    res = price(curve, val, terms)
    from . import dlib
    conv = next((e for e in dlib.ENTRIES if e["id"] == pid), None)
    return {"product": pid, "curve": cid, "curve_name": SW.curve_label(cid), "curve_date": s["date"], "valuation": val.isoformat(),
            "start": terms["start"].isoformat(), "end": terms["end"].isoformat(), "notional": terms["notional"], "side": terms["side"],
            "terms": {k: terms[k] for k in ("fixed_months", "fixed_dc", "float_months", "float_dc", "lag", "bdc", "cal")},
            "overrides": overrides, "bdc_names": {k: list(v) for k, v in BDCS.items()}, **res,
            "conventions": conv, "products": list(PRODUCTS), "day_counts": list(DAY_COUNTS),
            "source": "FIXTURE (sintético)" if s.get("fixture") else SW.SOURCE, "url": None if s.get("fixture") else SW.URL,
            "fixture": bool(s.get("fixture")) or config.MODE == "fixtures", "fetched_at": now_iso(),
            "method": {"pt": "Curva única do dia (negócios DTCC), projeção e desconto na mesma curva; calendários por regra (sem feriados "
                             "avulsos). DV01 = variação do valor com a curva zero +1 bp; PV01 = anuidade × nocional × 1 bp. Valores calculados.",
                       "en": "Single curve of the day (DTCC prints), projection and discounting on the same curve; rule-based calendars (no "
                             "one-off holidays). DV01 = value change for the zero curve +1 bp; PV01 = annuity × notional × 1 bp. Computed values."}}
