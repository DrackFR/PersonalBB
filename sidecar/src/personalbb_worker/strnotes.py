"""SND / YASN: structured note pricer on our own curves and volatilities (stdlib).

Structures (notional 100, one underlying, prices in % of notional):
  PPN       principal-protected note: protection p % at maturity + participation × the underlying's rise from the
            strike, optionally capped:  p·DF + part·(100/S0)·[C(S0) − C(S0·(1+cap))]. `fair participation` solves the
            participation that makes the note worth the issue price (100 − fee).
  RC        reverse convertible: coupon c % a.a. (paid at maturity, simple) + 100 if S_T ≥ K, else 100·S_T/K shares'
            worth:  (100 + 100·c·T)·DF − (100/K)·P(K). With a knock-in barrier (European, observed at maturity on the
            close) the put is a down-and-in put priced by Monte Carlo.
  DIGITAL   capital-protected digital: 100·DF + 100·c·DF·N(d2) (pays coupon c·T if S_T ≥ K).
  AUTOCALL  Phoenix-style autocallable: observations every 12/n months; called at 100 + coupon if S ≥ autocall barrier;
            coupon c/n paid when S ≥ coupon barrier (with memory if asked); at maturity, if never called and S_T < the
            knock-in barrier, redeems 100·S_T/S0. Monte Carlo (GBM, antithetic, fixed seed), standard error shown.
Inputs  rates: the market's zero curve (oas.curve_for: BR DI1 / US Treasury), the drift r(t) − q from the curve's
        forwards; volatility: the user's σ, else the underlying's 1-year realized vol (stats_api.closes), else 25 %.
Output  fair value, components (bond floor, option), the issuer margin vs the issue price, delta (per 1 % of spot) and
        vega (per 1 vol point) by bump with common random numbers, payoff at maturity on a grid, call probabilities.
Limits  flat volatility (no smile: no free implied surface for most underlyings), no issuer credit spread unless the user
        adds one (`credit_bp` lifts the discount curve), no quanto, dividends as a continuous yield.
"""

import math
import random
import statistics

from . import config
from .net import now_iso

STRUCTURES = ("PPN", "RC", "DIGITAL", "AUTOCALL")
DEFAULT_VOL = 0.25
PATHS = 20000


# ------------------------------------------------------------------ Black-Scholes (pure)

def ncdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def bs(kind: str, s: float, k: float, t: float, r: float, q: float, vol: float) -> float:
    """European call/put with continuous rates r, q (decimal)."""
    if t <= 0 or vol <= 0:
        fwd = s * math.exp((r - q) * t)
        intrinsic = max(fwd - k, 0) if kind == "call" else max(k - fwd, 0)
        return intrinsic * math.exp(-r * t)
    sd = vol * math.sqrt(t)
    d1 = (math.log(s / k) + (r - q + vol * vol / 2) * t) / sd
    d2 = d1 - sd
    if kind == "call":
        return s * math.exp(-q * t) * ncdf(d1) - k * math.exp(-r * t) * ncdf(d2)
    return k * math.exp(-r * t) * ncdf(-d2) - s * math.exp(-q * t) * ncdf(-d1)


def digital_prob(s: float, k: float, t: float, r: float, q: float, vol: float) -> float:
    if t <= 0 or vol <= 0:
        return 1.0 if s * math.exp((r - q) * t) >= k else 0.0
    sd = vol * math.sqrt(t)
    return ncdf((math.log(s / k) + (r - q - vol * vol / 2) * t) / sd)


# ------------------------------------------------------------------ closed forms (pure)

def price_ppn(p: dict, s: float, t: float, r: float, q: float, vol: float) -> dict:
    df = math.exp(-r * t)
    s0, part, prot, cap = p["s0"], p["participation"], p["protection"], p.get("cap")
    k = s0 * p.get("strike", 1.0)
    opt = bs("call", s, k, t, r, q, vol)
    if cap is not None:
        opt -= bs("call", s, k * (1 + cap), t, r, q, vol)
    unit = 100 / s0 * opt
    return {"value": prot * 100 * df + part * unit, "floor": prot * 100 * df, "option": part * unit, "option_unit": unit}


def price_rc(p: dict, s: float, t: float, r: float, q: float, vol: float) -> dict:
    df = math.exp(-r * t)
    k = p["s0"] * p.get("strike", 1.0)
    bond = (100 + 100 * p["coupon"] * t) * df
    put = 100 / k * bs("put", s, k, t, r, q, vol)
    return {"value": bond - put, "floor": bond, "option": -put}


def price_digital(p: dict, s: float, t: float, r: float, q: float, vol: float) -> dict:
    df = math.exp(-r * t)
    k = p["s0"] * p.get("strike", 1.0)
    prob = digital_prob(s, k, t, r, q, vol)
    dig = 100 * p["coupon"] * t * df * prob
    return {"value": 100 * df * p.get("protection", 1.0) + dig, "floor": 100 * df * p.get("protection", 1.0), "option": dig,
            "probability": prob}


def fair_participation(p: dict, s: float, t: float, r: float, q: float, vol: float, target: float) -> float | None:
    unit = price_ppn({**p, "participation": 1.0}, s, t, r, q, vol)["option_unit"]
    floor = p["protection"] * 100 * math.exp(-r * t)
    return (target - floor) / unit if unit > 1e-12 else None


# ------------------------------------------------------------------ Monte Carlo (pure)

def normals(n: int, steps: int, seed: int = 7) -> list[list[float]]:
    """n/2 antithetic pairs of `steps` standard normals (fixed seed: repeatable, common numbers across bumps)."""
    rng = random.Random(seed)
    out = []
    for _ in range(max(1, n // 2)):
        z = [rng.gauss(0, 1) for _ in range(steps)]
        out.append(z)
        out.append([-x for x in z])
    return out


def mc_autocall(p: dict, s: float, times: list[float], rates: list[float], dfs: list[float], q: float, vol: float,
                zs: list[list[float]]) -> dict:
    """Autocall / knock-in note on observation `times`; rates[i] = continuous forward rate over (t_{i-1}, t_i]; dfs[i]
    = DF(t_i). Returns value, standard error, call probability per date and expected life."""
    s0 = p["s0"]
    ac, cb, ki = p["autocall"] * s0, p["coupon_barrier"] * s0, p["ki"] * s0
    cpn, memory = p["coupon"] / p["freq"], p.get("memory", False)
    called = [0] * len(times)
    vals, life = [], 0.0
    for z in zs:
        x, prev_t, pv, owed = s, 0.0, 0.0, 0.0
        done = False
        for i, t in enumerate(times):
            dt = t - prev_t
            x *= math.exp((rates[i] - q - vol * vol / 2) * dt + vol * math.sqrt(dt) * z[i])
            prev_t = t
            last = i == len(times) - 1
            if x >= cb:
                pv += 100 * (cpn + owed) * dfs[i]
                owed = 0.0
            elif memory:
                owed += cpn
            if not last and x >= ac:
                pv += 100 * dfs[i]
                called[i] += 1
                life += t
                done = True
                break
        if not done:
            pv += (100 if x >= ki else 100 * x / s0) * dfs[-1]
            life += times[-1]
        vals.append(pv)
    n = len(vals)
    m = statistics.fmean(vals)
    se = statistics.pstdev([(a + b) / 2 for a, b in zip(vals[::2], vals[1::2])]) / math.sqrt(n / 2) if n > 1 else None
    return {"value": m, "stderr": se, "call_prob": [c / n for c in called], "expected_life": life / n}


def mc_ki_put(p: dict, s: float, t: float, r: float, q: float, vol: float, zs: list[list[float]]) -> float:
    """Down-and-in put (barrier on the maturity close) per unit of notional / K, for RC with a knock-in."""
    k, b, df = p["s0"] * p.get("strike", 1.0), p["ki"] * p["s0"], math.exp(-r * t)
    tot = 0.0
    for z in zs:
        x = s * math.exp((r - q - vol * vol / 2) * t + vol * math.sqrt(t) * z[0])
        if x < b:
            tot += max(k - x, 0)
    return tot / len(zs) * df * 100 / k


# ------------------------------------------------------------------ dispatcher (pure, given a DF function)

def obs_times(t: float, freq: int) -> list[float]:
    n = max(1, round(t * freq))
    return [t * (i + 1) / n for i in range(n)]


def value(structure: str, p: dict, s: float, vol: float, df, q: float, zs: list[list[float]] | None = None) -> dict:
    t = p["years"]
    r = -math.log(df(t)) / t
    if structure == "PPN":
        return price_ppn(p, s, t, r, q, vol)
    if structure == "DIGITAL":
        return price_digital(p, s, t, r, q, vol)
    if structure == "RC":
        if p.get("ki") is not None:
            bond = (100 + 100 * p["coupon"] * t) * df(t)
            put = mc_ki_put(p, s, t, r, q, vol, zs or normals(PATHS, 1))
            return {"value": bond - put, "floor": bond, "option": -put}
        return price_rc(p, s, t, r, q, vol)
    if structure == "AUTOCALL":
        times = obs_times(t, p["freq"])
        dfs = [df(x) for x in times]
        rates, prev = [], (0.0, 1.0)
        for x, d in zip(times, dfs):
            rates.append(math.log(prev[1] / d) / (x - prev[0]))
            prev = (x, d)
        out = mc_autocall(p, s, times, rates, dfs, q, vol, zs or normals(PATHS, len(times)))
        out["dates"] = times
        out["floor"] = 100 * df(t)
        out["option"] = out["value"] - out["floor"]
        return out
    raise ValueError(f"structure: {', '.join(STRUCTURES)}")


def payoff(structure: str, p: dict, ratio: float) -> float:
    """Redemption + coupons at maturity (undiscounted, % of notional) for S_T / S0 = ratio, never called."""
    t = p["years"]
    k = p.get("strike", 1.0)
    if structure == "PPN":
        up = max(ratio - k, 0)
        if p.get("cap") is not None:
            up = min(up, k * p["cap"])
        return 100 * p["protection"] + 100 * p["participation"] * up / 1.0
    if structure == "RC":
        knocked = p.get("ki") is None or ratio < p["ki"]
        return 100 * p["coupon"] * t + (100 * ratio / k if ratio < k and knocked else 100)
    if structure == "DIGITAL":
        return 100 * p.get("protection", 1.0) + (100 * p["coupon"] * t if ratio >= k else 0)
    if structure == "AUTOCALL":
        cpn = 100 * p["coupon"] / p["freq"] if ratio >= p["coupon_barrier"] else 0
        return cpn + (100 if ratio >= p["ki"] else 100 * ratio)
    raise ValueError(structure)


def analyse(structure: str, p: dict, vol: float, df, q: float, issue_price: float) -> dict:
    s = p["s0"]
    t = p["years"]
    steps = len(obs_times(t, p["freq"])) if structure == "AUTOCALL" else 1
    zs = normals(PATHS if structure in ("AUTOCALL", "RC") else 2, steps)
    base = value(structure, p, s, vol, df, q, zs)
    up = value(structure, p, s * 1.01, vol, df, q, zs)["value"]
    dn = value(structure, p, s * 0.99, vol, df, q, zs)["value"]
    vega = value(structure, p, s, vol + 0.01, df, q, zs)["value"] - base["value"]
    out = {**base, "delta_1pct": (up - dn) / 2, "vega_1pt": vega, "issue_price": issue_price,
           "margin": issue_price - base["value"], "rate": -math.log(df(t)) / t * 100,
           "payoff": [{"ratio": x / 100, "payoff": payoff(structure, p, x / 100)} for x in range(40, 165, 5)]}
    if structure == "PPN":
        fp = fair_participation(p, s, t, -math.log(df(t)) / t, q, vol, issue_price)
        out["fair_participation"] = fp * 100 if fp is not None else None
    return out


# ------------------------------------------------------------------ I/O

def realized_vol(ticker: str) -> dict | None:
    if config.MODE == "fixtures" or not ticker:
        return None
    from . import stats_api
    try:
        c, src = stats_api.closes(ticker)
    except Exception:  # noqa: BLE001 — realized vol is optional; the default stands in
        return None
    pts = sorted((d, v) for d, v in c.items() if v)[-253:]
    rets = [math.log(b / a) for (_, a), (_, b) in zip(pts, pts[1:]) if a > 0 and b > 0]
    if len(rets) < 60:
        return None
    return {"vol": statistics.pstdev(rets) * math.sqrt(252), "source": src, "from": pts[0][0], "to": pts[-1][0],
            "spot": pts[-1][1], "n": len(rets)}


def _f(q, key, default, lo=None, hi=None):
    raw = q.get(key)
    if raw in (None, ""):
        return default
    try:
        x = float(str(raw).replace(",", "."))
    except ValueError:
        raise ValueError(f"{key}: número inválido / {key}: invalid number") from None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError(f"{key}: fora do intervalo [{lo}, {hi}] / {key}: out of range [{lo}, {hi}]")
    return x


def h_notes(q):
    from . import oas
    structure = (q.get("structure") or "PPN").upper()
    if structure not in STRUCTURES:
        raise ValueError(f"structure: {', '.join(STRUCTURES)}")
    market = (q.get("market") or "BR").upper()
    if market not in ("BR", "US"):
        raise ValueError("market: BR ou US / market: BR or US")
    ticker = (q.get("ticker") or "").strip().upper()
    rv = realized_vol(ticker) if ticker and q.get("vol") in (None, "") else None
    vol_in = _f(q, "vol", None, 1, 200)
    vol = vol_in / 100 if vol_in is not None else (rv["vol"] if rv else DEFAULT_VOL)
    vol_from = "user" if vol_in is not None else ("realized" if rv else "default")
    p = {"years": _f(q, "years", 3.0, 0.1, 15), "s0": 100.0, "strike": _f(q, "strike", 100.0, 10, 300) / 100,
         "participation": _f(q, "participation", 100.0, 0, 1000) / 100, "protection": _f(q, "protection", 100.0, 0, 120) / 100,
         "cap": (lambda c: c / 100 if c is not None else None)(_f(q, "cap", None, 0, 1000)),
         "coupon": _f(q, "coupon", 12.0 if market == "BR" else 8.0, 0, 100) / 100,
         "ki": (lambda k: k / 100 if k is not None else None)(_f(q, "ki", 70.0 if structure == "AUTOCALL" else None, 1, 150)),
         "autocall": _f(q, "autocall", 100.0, 10, 200) / 100, "coupon_barrier": _f(q, "coupon_barrier", 70.0, 1, 200) / 100,
         "freq": int(_f(q, "freq", 2, 1, 12)), "memory": str(q.get("memory") or "").lower() in ("1", "true", "yes", "sim")}
    if p["freq"] not in (1, 2, 4, 12):
        raise ValueError("freq: 1, 2, 4 ou 12 / freq: 1, 2, 4 or 12")
    div = _f(q, "q", 0.0, -20, 30) / 100
    credit = _f(q, "credit_bp", 0.0, -500, 5000) / 1e4
    fee = _f(q, "fee", 2.0, -20, 50)
    curve, info = oas.curve_for(market)
    base = oas.df_fn(curve, credit)
    r = analyse(structure, p, vol, base, div, 100 - fee)
    return {"structure": structure, "market": market, "ticker": ticker or None, **r, "params": {**p, "q": div, "credit_bp": credit * 1e4},
            "vol": vol * 100, "vol_from": vol_from, "realized": rv, "curve": info, "paths": PATHS if structure in ("AUTOCALL",) or (structure == "RC" and p["ki"] is not None) else None,
            "label": {"pt": "valor teórico (modelo), não é preço de emissão nem cotação", "en": "theoretical (model) value, not an issue price or quote"},
            "assumptions": [
                {"pt": "Black-Scholes com volatilidade constante; deriva = forward da curva − dividendos; sem smile de volatilidade.",
                 "en": "Black-Scholes with flat volatility; drift = curve forward − dividends; no volatility smile."},
                {"pt": "Desconto na curva zero do mercado (DI1 no Brasil, Treasury nos EUA) mais o spread de crédito informado.",
                 "en": "Discounting on the market's zero curve (DI1 in Brazil, Treasury in the US) plus the credit spread given."},
                {"pt": "Margem = preço de emissão (100 − taxa) − valor teórico: o que o emissor embute.",
                 "en": "Margin = issue price (100 − fee) − theoretical value: what the issuer builds in."}],
            "source": f"{info.get('source')} · modelo", "fixture": bool(info.get("fixture")), "fetched_at": now_iso()}


ROUTES_GET = [(r"^/api/strnotes$", h_notes)]
