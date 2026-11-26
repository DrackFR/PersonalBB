"""OSTR: option strategy builder — ready-made templates, automatic leg selection, P&L curves at several dates and the
probability of profit under an explicit hypothesis.

Templates (`template=`; `dir=short` flips every quantity):
  bull_call   +1 call K1, -1 call K2 (K1 < K2)       debit vertical; K1 = ATM unless a target is given
  bear_put    +1 put K2, -1 put K1 (K1 < K2)         debit vertical; K2 = ATM unless a target is given
  bear_call   -1 call K1, +1 call K2                 credit vertical; K1 at |delta| 0.30 by default
  bull_put    -1 put K2, +1 put K1                   credit vertical; K2 at |delta| 0.30 by default
  straddle    +1 call K, +1 put K                    K = the strike nearest the spot with both sides eligible
  strangle    +1 put Kp, +1 call Kc                  |delta| 0.25 by default
  iron_condor -1 put Kp, +1 put Kp - w, -1 call Kc, +1 call Kc + w   (short by default; |delta| 0.20)
  iron_butterfly  -1 call K, -1 put K, +1 put K - w, +1 call K + w   (short by default; K = ATM)
  butterfly_call / butterfly_put   +1 K - w, -2 K, +1 K + w          (long; K = ATM; wings picked independently)
  calendar_call / calendar_put     -1 near K, +1 far K               (long; K = ATM of the near expiry)
  diagonal_call / diagonal_put     -1 near at |delta| 0.30, +1 far ATM
Leg selection (`sel=delta|otm|atm`, `delta=`, `otm=`, `wing=` fraction of spot or `wing_abs=` in price units) only
picks among ELIGIBLE series: a premium (price_used), an IV (series without IV are excluded), OI >= min_oi=, session
volume >= min_vol= and at most max_age= sessions since the last trade (default 5) — the liquidity fields are OPTA's
(optagg.contract_row). The wing is the eligible strike nearest K +/- width, strictly beyond K. `legs=<JSON>` replaces the
template's legs (editable legs): [{"kind": "call"|"put", "qty", "strike", "expiry", "premium"?, "iv"?}] — a leg found
in the chain takes its premium/IV/liquidity from it unless given; a premium without IV has its IV backed out.

Pricing (B3: options.py's engine): European Black-Scholes, T = sessions / 252 (B3: national business days, calendar_br;
US: NYSE sessions — weekdays minus NYSE holidays), r = ln(1 + CDI) for B3 (SGS 4389 -> 432), ln(1 + T-bill 3m) for the
US (FRED DTB3 -> Treasury par yield), r= overrides. Entry premium `price=auto|mid|cross`: auto = close of the chain
session, else the closing mid, else an older close (flagged); mid; cross = long legs pay the ask, short legs receive
the bid. Every leg is marked at its chain IV (sticky strike: each leg keeps its IV whatever the spot and the date), so
with price=cross today's curve starts at minus the cost of crossing the spread.

Curves (per unit of qty, x `scale` for the position): today (chain session), mid (half the sessions to the first
expiry), the session before the first expiry, and the first expiry itself (legs expiring then at intrinsic value,
later legs — calendars, diagonals — by Black-Scholes with their own IV and the sessions left to their own expiry).
Breakevens and max profit/loss come from the first-expiry curve over 0 .. max(3 x spot, 2 x top strike) including every
strike (exact when all legs share one expiry: the payoff is piecewise linear with kinks at the strikes); unbounded
profit/loss = net calls held (calls' value grows 1:1 with the spot as S -> infinity, puts' vanishes).

Probability of profit (horizon = first expiry): ln S_T ~ N(ln S + (mu - sigma^2/2) T, sigma^2 T), with sigma = the ATM
IV of the first expiry (mean of the call and put IV at the strike nearest the spot; `vol=atm`), the close-to-close
historical vol of the last 63 sessions x sqrt(252) (`vol=hv`) or a number (`vol=0.35`); mu = r - q (`drift=rn`,
risk-neutral, default) or 0 (`drift=zero`, E[S_T] = S). PoP = sum of the lognormal probability of the intervals between
breakevens where the P&L is positive. Expected P&L = E[P&L(S_T)] by Simpson quadrature over z in [-8, 8] (undiscounted:
P&L at the horizon). Contract size: B3 = 1 share per option (checked on the data, optagg.contract_multiplier), qty in
options (default 100 = one standard lot; if the data point to 100-share contracts, qty in contracts, default 1); US =
100 shares per contract ASSUMED (OCC standard: Cboe does not report the multiplier; only standard roots are used),
qty in contracts (default 1). US IV: backed out of the mid with q=; when that fails, Cboe's IV rescaled from its
calendar clock (days/365) to the session clock (sessions/252) so sigma^2 T is unchanged. Fees optional (`fees=b3`: B3 tariffs for individuals on the premium, 0.1340%, checked
2026-10-28 — a parameter, not a guarantee; `fees=<rate>`; entry only, no exercise or brokerage fees).
Missing premium or IV never becomes zero: the leg is flagged and every number that needs it is null with its reason.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import json
import math
from datetime import date, timedelta

from . import markets, optagg, options
from .calendar_br import business_days, is_business_day

DAYS = 252
DEFAULT_MAX_AGE = 5
HV_WINDOW = 63
SPAN_DEFAULT = 0.25
N_DEFAULT = 121
QUAD_N = 2001          # Simpson points over z in [-8, 8]
PRICE_MODES = ("auto", "mid", "cross")
VOL_MODES = ("atm", "hv")
DRIFTS = ("rn", "zero")
SELS = ("delta", "otm", "atm")

# name: (pt, en, default qty sign multiplier for dir=long, body target {"delta"| "atm"}, needs 2 expiries)
TEMPLATES: dict[str, dict] = {
    "bull_call": {"pt": "Trava de alta com calls", "en": "Bull call spread", "target": ("atm", None), "two": False},
    "bear_put": {"pt": "Trava de baixa com puts", "en": "Bear put spread", "target": ("atm", None), "two": False},
    "bear_call": {"pt": "Trava de baixa com calls (crédito)", "en": "Bear call spread (credit)",
                  "target": ("delta", 0.30), "two": False},
    "bull_put": {"pt": "Trava de alta com puts (crédito)", "en": "Bull put spread (credit)",
                 "target": ("delta", 0.30), "two": False},
    "straddle": {"pt": "Straddle", "en": "Straddle", "target": ("atm", None), "two": False},
    "strangle": {"pt": "Strangle", "en": "Strangle", "target": ("delta", 0.25), "two": False},
    "iron_condor": {"pt": "Iron condor (vendido)", "en": "Iron condor (short)", "target": ("delta", 0.20), "two": False},
    "iron_butterfly": {"pt": "Iron butterfly (vendido)", "en": "Iron butterfly (short)", "target": ("atm", None),
                       "two": False},
    "butterfly_call": {"pt": "Borboleta com calls", "en": "Call butterfly", "target": ("atm", None), "two": False},
    "butterfly_put": {"pt": "Borboleta com puts", "en": "Put butterfly", "target": ("atm", None), "two": False},
    "calendar_call": {"pt": "Calendário com calls", "en": "Call calendar", "target": ("atm", None), "two": True},
    "calendar_put": {"pt": "Calendário com puts", "en": "Put calendar", "target": ("atm", None), "two": True},
    "diagonal_call": {"pt": "Diagonal com calls", "en": "Call diagonal", "target": ("delta", 0.30), "two": True},
    "diagonal_put": {"pt": "Diagonal com puts", "en": "Put diagonal", "target": ("delta", 0.30), "two": True},
}


# ------------------------------------------------------------------ calendars (sessions)

def _us_holidays(y: int) -> frozenset:
    from .markethours import nyse_holidays
    return nyse_holidays(y)


def us_sessions(a: date, b: date) -> int:
    """NYSE sessions in [a, b): weekdays minus NYSE holidays."""
    n, d = 0, a
    while d < b:
        if d.weekday() < 5 and d not in _us_holidays(d.year):
            n += 1
        d += timedelta(days=1)
    return n


def cboe_iv_on_sessions(iv_cal: float | None, settle: date, expiry: date, T_sessions: float) -> float | None:
    """Cboe's IV is annualised on calendar time (days / 365); legs here are priced with T = sessions / 252, so the
    total variance sigma^2 T must match: sigma_s = sigma_cal x sqrt(T_cal / T_sessions) (as optagg does for brapi)."""
    T_cal = (expiry - settle).days / 365
    if not iv_cal or T_cal <= 0 or T_sessions <= 0:
        return None
    return iv_cal * math.sqrt(T_cal / T_sessions)


def is_session(market: str, d: date) -> bool:
    if market == "US":
        return d.weekday() < 5 and d not in _us_holidays(d.year)
    return is_business_day(d)


def sessions_fn(market: str):
    return us_sessions if market == "US" else business_days


def prev_session(market: str, d: date) -> date:
    d -= timedelta(days=1)
    while not is_session(market, d):
        d -= timedelta(days=1)
    return d


def add_sessions(market: str, d: date, n: int) -> date:
    while n > 0:
        d += timedelta(days=1)
        if is_session(market, d):
            n -= 1
    return d


# ------------------------------------------------------------------ small math

def _t(pt: str, en: str) -> dict:
    """A text the UI shows: {"pt", "en"} (the UI picks one with t())."""
    return {"pt": pt, "en": en}


def _cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def intrinsic(kind: str, K: float, S: float) -> float:
    return max(0.0, S - K) if kind == "call" else max(0.0, K - S)


def leg_value(leg: dict, S: float, on: date, r: float, q: float, sessions) -> float | None:
    """Value per unit on `on`: intrinsic on/after its expiry, Black-Scholes with the leg's own IV before it."""
    T = max(sessions(on, date.fromisoformat(leg["expiry"])), 0) / DAYS
    if T <= 0:
        return intrinsic(leg["kind"], leg["strike"], S)
    if not leg.get("iv") or r is None:
        return None
    return options.bs_price(S, leg["strike"], T, r, leg["iv"], leg["kind"], q)


def pnl_at(legs: list[dict], S: float, on: date, r, q: float, sessions, fee: float = 0.0) -> float | None:
    """P&L per unit of qty (premiums per share) on `on`; None when a premium or a needed IV is missing."""
    tot = -fee
    for x in legs:
        if x.get("premium") is None:
            return None
        v = leg_value(x, S, on, r, q, sessions)
        if v is None:
            return None
        tot += x["qty"] * (v - x["premium"])
    return tot


def _zero_tol(ys) -> float:
    """|P&L| at or under this counts as exactly zero (float noise of sums of premiums)."""
    return 1e-9 * max(1.0, max((abs(y) for y in ys), default=0.0))


def breakevens(xs: list[float], ys: list[float]) -> list[float]:
    """Zero crossings by linear interpolation (exact for a piecewise-linear payoff when the kinks are grid points).

    A run of zeros (a plateau where the P&L is exactly 0 — zero-cost spreads, or a net premium equal to a payoff
    level) yields a breakeven at each end that borders a non-zero P&L; a single zero point between two non-zero
    values yields one."""
    tol = _zero_tol(ys)
    sg = [0 if abs(y) <= tol else (1 if y > 0 else -1) for y in ys]
    out: list[float] = []
    n, i = len(xs), 0
    while i < n:
        if sg[i] == 0:
            j = i
            while j + 1 < n and sg[j + 1] == 0:
                j += 1
            if i > 0:
                out.append(xs[i])
            if j > i and j < n - 1:
                out.append(xs[j])
            i = j + 1
            continue
        if i + 1 < n and sg[i + 1] != 0 and sg[i + 1] != sg[i]:
            a, b = ys[i], ys[i + 1]
            out.append(xs[i] + (xs[i + 1] - xs[i]) * (-a) / (b - a))
        i += 1
    return out


def lognormal_cdf(x: float, S0: float, mu: float, sigma: float, T: float) -> float:
    """P(S_T <= x) for ln S_T ~ N(ln S0 + (mu - sigma^2/2) T, sigma^2 T)."""
    if x <= 0:
        return 0.0
    if math.isinf(x):
        return 1.0
    return _cdf((math.log(x / S0) - (mu - 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T)))


def prob_profit(pnl_fn, bes: list[float], S0: float, mu: float, sigma: float, T: float) -> float | None:
    """Lognormal probability mass of the intervals between breakevens where pnl_fn is strictly positive (a zero
    plateau is not a profit)."""
    pts = [0.0] + sorted(bes) + [math.inf]
    p = 0.0
    tol = 1e-9 * max(1.0, S0)
    for a, b in zip(pts, pts[1:]):
        if b - a <= 0:
            continue
        mid = (a + b) / 2 if not math.isinf(b) else (a * 1.5 if a > 0 else S0 * 3)
        v = pnl_fn(mid)
        if v is None:
            return None
        if v > tol:
            p += lognormal_cdf(b, S0, mu, sigma, T) - lognormal_cdf(a, S0, mu, sigma, T)
    return min(max(p, 0.0), 1.0)


def expected_pnl(pnl_fn, S0: float, mu: float, sigma: float, T: float, n: int = QUAD_N, zmax: float = 8.0) -> float | None:
    """E[pnl(S_T)] under the lognormal, Simpson's rule over the standard normal z."""
    n = n if n % 2 == 1 else n + 1
    h = 2 * zmax / (n - 1)
    sd, m = sigma * math.sqrt(T), (mu - 0.5 * sigma * sigma) * T
    tot = 0.0
    for i in range(n):
        z = -zmax + i * h
        v = pnl_fn(S0 * math.exp(m + sd * z))
        if v is None:
            return None
        w = 1 if i in (0, n - 1) else (4 if i % 2 else 2)
        tot += w * v * math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)
    return tot * h / 3


def closed_form_expected(legs: list[dict], S0: float, mu: float, sigma: float, T: float, fee: float = 0.0) -> float:
    """Single-expiry legs: E[payoff] = F N(d1) - K N(d2) (calls), K N(-d2) - F N(-d1) (puts), F = S0 e^(mu T)."""
    F = S0 * math.exp(mu * T)
    sd = sigma * math.sqrt(T)
    tot = -fee
    for x in legs:
        d1 = (math.log(F / x["strike"]) + 0.5 * sd * sd) / sd
        d2 = d1 - sd
        e = F * _cdf(d1) - x["strike"] * _cdf(d2) if x["kind"] == "call" else x["strike"] * _cdf(-d2) - F * _cdf(-d1)
        tot += x["qty"] * (e - x["premium"])
    return tot


def hist_vol(closes: list[float], n: int = HV_WINDOW) -> float | None:
    """Close-to-close vol of the last n log returns, annualised x sqrt(252); None with fewer than n returns."""
    cs = [c for c in closes if c and c > 0]
    if len(cs) < n + 1:
        return None
    rets = [math.log(cs[i] / cs[i - 1]) for i in range(len(cs) - n, len(cs))]
    m = sum(rets) / n
    var = sum((x - m) ** 2 for x in rets) / (n - 1)
    return math.sqrt(var * DAYS)


# ------------------------------------------------------------------ analysis (pure)

def curve_dates(market: str, settle: date, first: date) -> list[dict]:
    """today, mid, the session before the first expiry, the first expiry (dates at or past it dropped)."""
    ses = sessions_fn(market)
    du = ses(settle, first)
    out = [{"key": "today", "date": settle, "du_left": du}]
    if du >= 4:
        mid = add_sessions(market, settle, du // 2)
        out.append({"key": "mid", "date": mid, "du_left": ses(mid, first)})
    if du >= 2:
        pre = prev_session(market, first)
        out.append({"key": "pre", "date": pre, "du_left": ses(pre, first)})
    out.append({"key": "expiry", "date": first, "du_left": 0})
    return out


def analyse(legs: list[dict], *, spot: float, r: float | None, q: float, settle: date, market: str,
            sigma: float | None, drift: str, fee_rate: float = 0.0, span: float = SPAN_DEFAULT, n: int = N_DEFAULT,
            scale: float = 1.0) -> dict:
    """Curves, breakevens, max P/L, greeks, PoP and expected P&L of `legs` (kind, qty, strike, expiry, premium, iv)."""
    ses = sessions_fn(market)
    first = min(date.fromisoformat(x["expiry"]) for x in legs)
    single = len({x["expiry"] for x in legs}) == 1
    strikes = sorted({x["strike"] for x in legs})
    missing_px = [i for i, x in enumerate(legs) if x.get("premium") is None]
    fee = sum(abs(x["qty"]) * x["premium"] * fee_rate for x in legs) if not missing_px else None
    net = sum(x["qty"] * x["premium"] for x in legs) if not missing_px else None
    reasons: dict[str, dict] = {}
    if missing_px:
        ids = ", ".join(str(i + 1) for i in missing_px)
        reasons["premium"] = _t(f"pernas sem prêmio: {ids}", f"legs without a premium: {ids}")
    lo, hi = spot * (1 - span), spot * (1 + span)
    grid = sorted({lo + (hi - lo) * i / (n - 1) for i in range(n)} | {k for k in strikes if lo < k < hi} | {spot})
    curves = []
    for cd in curve_dates(market, settle, first):
        vals = [pnl_at(legs, S, cd["date"], r, q, ses, fee or 0.0) for S in grid] if fee is not None else None
        why = None
        if vals is None:
            why = reasons["premium"]
        elif any(v is None for v in vals):
            vals, why = None, _t("pernas sem IV (ou sem taxa) para precificar antes do vencimento",
                                 "legs without IV (or no rate) to price before expiry")
        curves.append({"key": cd["key"], "date": cd["date"].isoformat(), "du_left": cd["du_left"], "pnl": vals,
                       "reason": why})
    # first-expiry curve on the full range: breakevens, extremes
    far = max(3 * spot, 2 * strikes[-1])
    full = sorted({far * i / 1200 for i in range(1201)} | set(strikes) | {spot})
    ff = (lambda S: pnl_at(legs, S, first, r, q, ses, fee)) if fee is not None else (lambda S: None)
    exp_vals = [ff(S) for S in full]
    ok = all(v is not None for v in exp_vals)
    slope_up = sum(x["qty"] for x in legs if x["kind"] == "call")
    metrics = {"net_premium": net, "debit": None if net is None else net > 0, "fees": fee, "fee_rate": fee_rate,
               "breakevens": [], "max_profit": None, "max_loss": None, "unbounded_profit": slope_up > 0,
               "unbounded_loss": slope_up < 0, "extremes_basis": "exact" if single else "grid",
               "at_spot_expiry": ff(spot) if ok else None, "reason": None}
    if ok:
        bes = breakevens(full, exp_vals)
        metrics["breakevens"] = [round(b, 6) for b in bes]
        metrics["max_profit"] = None if slope_up > 0 else max(exp_vals)
        metrics["max_loss"] = None if slope_up < 0 else min(exp_vals)
        if metrics["max_profit"] is not None and metrics["max_loss"] is not None and metrics["max_loss"] < 0:
            metrics["reward_risk"] = metrics["max_profit"] / -metrics["max_loss"]
    else:
        metrics["reason"] = reasons.get("premium") or _t(
            "perna de vencimento posterior sem IV: curva no 1º vencimento indisponível",
            "later-expiry leg without IV: first-expiry curve unavailable")
    # greeks of the position at the spot, today
    g = {"delta": 0.0, "gamma": 0.0, "vega_pp": 0.0, "theta_du": 0.0}
    g_reason = None
    for x in legs:
        T = ses(settle, date.fromisoformat(x["expiry"])) / DAYS
        if not x.get("iv") or r is None or T <= 0:
            g_reason = _t("pernas sem IV, sem taxa ou vencidas", "legs without IV, no rate, or expired")
            break
        gg = options.greeks(spot, x["strike"], T, r, x["iv"], x["kind"], q)
        for k in g:
            g[k] += x["qty"] * gg.get(k, 0.0)
    greeks = None if g_reason else g
    # probability of profit
    T_h = ses(settle, first) / DAYS
    mu = None if drift == "rn" and r is None else (r - q if drift == "rn" else 0.0)
    pop = {"pop": None, "expected_pnl": None, "horizon": first.isoformat(), "t": T_h, "sigma": sigma, "drift": drift,
           "mu": mu, "range_1sd": None, "basis": "exact" if single else "grid",
           "expected_basis": "closed_form" if single else "quadrature", "reason": None}
    if sigma is None or sigma <= 0:
        pop["reason"] = _t("sem volatilidade para a hipótese (IV ATM / vol histórica indisponível)",
                           "no volatility for the hypothesis (ATM IV / historical vol unavailable)")
    elif mu is None:
        pop["reason"] = _t("deriva neutra ao risco sem taxa livre de risco: informe r= ou use drift=zero",
                           "risk-neutral drift without a risk-free rate: give r= or use drift=zero")
    elif T_h <= 0:
        pop["reason"] = _t("1º vencimento já chegou: sem horizonte", "first expiry reached: no horizon")
    elif not ok:
        pop["reason"] = metrics["reason"]
    else:
        pop["pop"] = prob_profit(ff, metrics["breakevens"], spot, mu, sigma, T_h)
        # single expiry: closed form (piecewise-linear payoff); else Simpson quadrature of the first-expiry curve
        pop["expected_pnl"] = closed_form_expected(legs, spot, mu, sigma, T_h, fee) if single else             expected_pnl(ff, spot, mu, sigma, T_h)
        m, sd = (mu - 0.5 * sigma * sigma) * T_h, sigma * math.sqrt(T_h)
        pop["range_1sd"] = [spot * math.exp(m - sd), spot * math.exp(m + sd)]
    total = lambda v: None if v is None else v * scale  # noqa: E731
    return {
        "spot": spot, "settle": settle.isoformat(), "first_expiry": first.isoformat(), "single_expiry": single,
        "grid": grid, "curves": curves, "metrics": metrics, "greeks": greeks, "greeks_reason": g_reason, "pop": pop,
        "scale": scale,
        "totals": {"net_premium": total(net), "fees": total(fee), "max_profit": total(metrics["max_profit"]),
                   "max_loss": total(metrics["max_loss"]), "expected_pnl": total(pop["expected_pnl"]),
                   "delta_shares": total(greeks["delta"]) if greeks else None,
                   "gamma": total(greeks["gamma"]) if greeks else None,
                   "vega_pp": total(greeks["vega_pp"]) if greeks else None,
                   "theta_du": total(greeks["theta_du"]) if greeks else None},
    }


# ------------------------------------------------------------------ chains -> candidate rows

def _num(q: dict, key: str, default, lo: float, hi: float):
    v = q.get(key)
    if v in (None, ""):
        return default
    try:
        x = float(str(v).replace(",", "."))
    except ValueError as e:
        raise ValueError(f"{key} deve ser um número / {key} must be a number") from e
    if not lo <= x <= hi:
        raise ValueError(f"{key} deve estar entre {lo:g} e {hi:g} / {key} must be between {lo:g} and {hi:g}")
    return x


def params(q: dict) -> dict:
    tpl = (q.get("template") or "iron_condor").lower()
    if tpl not in TEMPLATES and tpl != "custom":
        raise ValueError(f"template deve ser um de {sorted(TEMPLATES)} (ou custom com legs=) / template must be one of {sorted(TEMPLATES)} (or custom with legs=)")
    d = (q.get("dir") or "long").lower()
    if d not in ("long", "short"):
        raise ValueError("dir deve ser long ou short / dir must be long or short")
    sel = (q.get("sel") or "").lower() or None
    if sel and sel not in SELS:
        raise ValueError(f"sel deve ser um de {SELS} / sel must be one of {SELS}")
    price = (q.get("price") or "auto").lower()
    if price not in PRICE_MODES:
        raise ValueError(f"price deve ser um de {PRICE_MODES} / price must be one of {PRICE_MODES}")
    vol = (q.get("vol") or "atm").lower()
    vol_num = None
    if vol not in VOL_MODES:
        vol_num = _num(q, "vol", None, 0.001, 5.0)
        vol = "fixed"
    drift = (q.get("drift") or "rn").lower()
    if drift not in DRIFTS:
        raise ValueError(f"drift deve ser um de {DRIFTS} (rn = neutra ao risco, zero = sem deriva) / drift must be one of {DRIFTS} (rn = risk-neutral, zero = no drift)")
    fees = (q.get("fees") or "none").lower()
    if fees in ("", "none", "0"):
        fee_rate, fee_src = 0.0, None
    elif fees == "b3":
        from .optbacktest import B3_OPT_FEE
        fee_rate, fee_src = B3_OPT_FEE, "B3, pessoa física: 0,1340% do prêmio (negociação + liquidação + registro), conferido em 2026-10-28"
    else:
        fee_rate, fee_src = _num(q, "fees", 0.0, 0.0, 0.05), "informada (fees=)"
    legs = None
    if q.get("legs"):
        try:
            legs = json.loads(q["legs"])
        except json.JSONDecodeError as e:
            raise ValueError(f"legs não é JSON válido: {e} / legs is not valid JSON: {e}") from e
        if not isinstance(legs, list) or not legs:
            raise ValueError("legs deve ser uma lista JSON não vazia / legs must be a non-empty JSON list")
    return {"template": tpl, "dir": d, "sel": sel, "delta": _num(q, "delta", None, 0.01, 0.99),
            "otm": _num(q, "otm", None, -0.5, 1.0), "wing": _num(q, "wing", 0.05, 0.001, 1.0),
            "wing_abs": _num(q, "wing_abs", None, 1e-6, 1e9),
            "expiry": (q.get("expiry") or "").strip() or None, "expiry2": (q.get("expiry2") or "").strip() or None,
            "min_oi": _num(q, "min_oi", 0.0, 0.0, 1e12), "min_vol": _num(q, "min_vol", 0.0, 0.0, 1e12),
            "max_age": None if str(q.get("max_age") or "").lower() == "off" else
            int(_num(q, "max_age", DEFAULT_MAX_AGE, 0, 60)),
            "require_iv": q.get("require_iv", "1") != "0", "price": price, "vol": vol, "vol_num": vol_num,
            "drift": drift, "fee_rate": fee_rate, "fee_source": fee_src, "size": _num(q, "size", None, 1e-6, 1e9),
            "span": _num(q, "span", SPAN_DEFAULT, 0.02, 0.9), "n": int(_num(q, "n", N_DEFAULT, 11, 801)),
            "r": q.get("r") or None, "spot": _num(q, "spot", None, 1e-6, 1e9), "q": _num(q, "q", 0.0, 0.0, 1.0),
            "refresh": q.get("refresh") == "1", "legs": legs}


def _row(s: dict, *, market: str, trade_date: str | None, age, oi, vol_session, spread, iv, iv_source, delta) -> dict:
    return {"symbol": s.get("symbol"), "side": s.get("side"), "strike": s.get("strike"),
            "expiry": (s.get("expiration") or "")[:10] or None, "style": s.get("style"), "lot": s.get("lot"),
            "close": s.get("close"), "bid": s.get("bid"), "ask": s.get("ask"), "mid": s.get("mid"),
            "price_used": s.get("price_used"), "price_basis": s.get("price_basis"), "quote_date": s.get("quote_date"),
            "iv": iv, "iv_source": iv_source, "iv_reason": None if iv else (s.get("iv_reason") or "no_iv"),
            "delta": delta, "oi": oi, "vol_session": vol_session, "age_du": age, "spread_pct": spread,
            "du": s.get("du"), "trade_date": trade_date, "market": market}


def eligible(rows: list[dict], p: dict) -> tuple[list[dict], dict[str, int]]:
    """Rows the automatic selection may pick, and how many were dropped per (first) reason."""
    out, dropped = [], {}
    for r in rows:
        why = None
        if r["price_used"] is None:
            why = "no_price"
        elif p["require_iv"] and not r["iv"]:
            why = "no_iv"
        elif p["min_oi"] and (r["oi"] is None or r["oi"] < p["min_oi"]):
            why = "low_oi"
        elif p["min_vol"] and (r["vol_session"] is None or r["vol_session"] < p["min_vol"]):
            why = "low_volume"
        elif p["max_age"] is not None and (r["age_du"] is None or r["age_du"] > p["max_age"]):
            why = "stale"
        if why:
            dropped[why] = dropped.get(why, 0) + 1
        else:
            out.append(r)
    return out, dropped


def _load_br(u: str, p: dict, two: bool, errors: list, want: list[str] | None = None) -> dict:
    lp = optagg.params({"expiry": p["expiry"] or "", "r": p["r"], "spot": p["spot"] and str(p["spot"]),
                        "q": str(p["q"]) if p["q"] else None, "refresh": "1" if p["refresh"] else None})
    if want:
        loads = [optagg.load(u, {**lp, "expiry": e}) for e in want]
        d = loads[0]
        chains = [c for x in loads for c in x["chains"]]
        for x in loads:
            errors += [e for e in x["errors"] if e not in errors]
        two = False
    else:
        d = optagg.load(u, lp)
        errors += d["errors"]
        chains = list(d["chains"])
    if two:
        first = chains[0]["expiry"]
        later = [e for e in d["expirations"] if e > first]
        if p["expiry2"]:
            e2 = options.pick_expiry(later, p["expiry2"], first) if later else None
        else:
            e2 = next((e for e in later if options.is_monthly(e)), later[0] if later else None)
        if not e2:
            raise LookupError(f"{u}: sem vencimento posterior a {first} para a perna longa / {u}: no expiry after {first} for the long leg")
        d2 = optagg.load(u, {**lp, "expiry": e2})
        errors += [e for e in d2["errors"] if e not in errors]
        chains += d2["chains"]
    mult = optagg.contract_multiplier([s for c in chains for s in c["enriched"]])
    du = optagg._du_cache()
    liq = optagg.params({})
    rows = []
    for c in chains:
        td = c.get("date") or d["trade_date"]
        for s in c["enriched"]:
            cr = optagg.contract_row(s, trade_date=td, du=du, prev=None, p=liq)
            rows.append(_row(s, market="BR", trade_date=td, age=cr["age_du"], oi=cr["oi"],
                             vol_session=cr["vol_session"], spread=cr["spread_pct"], iv=s.get("iv"),
                             iv_source="own" if s.get("iv") else None, delta=s.get("delta")))
    lots = sorted({r["lot"] for r in rows if r["lot"]})
    td = d["trade_date"]
    return {"market": "BR", "spot": d["spot"], "spot_source": d["spot_source"], "rate": d["rate"], "trade_date": td,
            "expirations": d["expirations"], "expiries": [c["expiry"] for c in chains], "rows": rows,
            "contract": br_contract(mult, lots),
            "source": " + ".join(sorted({c["source"] for c in chains if c.get("source")})),
            "ingested_at": max((c["ingested_at"] for c in chains if c.get("ingested_at")), default=None),
            "stale": any(c.get("stale") for c in chains), "fixture": d["fixture"]}


BR_MULT_TEXT = {
    "confirmed": ("1 opção = 1 ação, conferido nos dados (valor negociado ÷ volume × preço médio ≈ 1)",
                  "1 option = 1 share, checked on the data (traded value ÷ volume × average price ≈ 1)"),
    "detected_100": ("os dados indicam contratos de 100 ações (valor negociado ÷ volume × preço médio ≈ 100)",
                     "the data point to 100-share contracts (traded value ÷ volume × average price ≈ 100)"),
    "unavailable": ("1 opção = 1 ação ASSUMIDO: sem volume financeiro para conferir",
                    "1 option = 1 share ASSUMED: no traded value to check it against"),
    "inconsistent": ("1 opção = 1 ação ASSUMIDO: a razão dos dados não bate com 1 nem com 100",
                     "1 option = 1 share ASSUMED: the data ratio matches neither 1 nor 100"),
}


def br_contract(mult: dict, lots: list) -> dict:
    """Contract block for B3 from optagg.contract_multiplier: with 1 share per option the size unit is options (default
    one standard lot); with a detected multiplier (100) the unit is contracts and the default size 1 — the position
    scale is size x multiplier, so the lot must not be counted twice."""
    m = mult["multiplier"]
    lot = lots[0] if lots else None
    if m == 1.0:
        size_default = float(lot) if lot else 100.0
        unit = _t(f"opções (1 lote-padrão = {lot or 100})", f"options (1 standard lot = {lot or 100})")
    else:
        size_default = 1.0
        unit = _t(f"contratos ({m:g} ações cada)", f"contracts ({m:g} shares each)")
    pt, en = BR_MULT_TEXT.get(mult.get("check"), (mult.get("basis") or "", mult.get("basis") or ""))
    return {**mult, "lot": lot, "size_default": size_default, "size_unit": unit, "basis": _t(pt, en)}


def _us_rate(p: dict, errors: list) -> dict | None:
    if p["r"]:
        return options.risk_free(p["r"])
    from .optbacktest import rate_points
    pts, src = rate_points("US", 1, errors)
    if not pts:
        errors.append("taxa livre de risco dos EUA indisponível (FRED DTB3 / Treasury 3m): informe r=")
        return None
    d, a = pts[-1]
    return {"annual": a, "r_cont": options.cont_rate(a), "source": src, "series": "UST 3M", "date": d, "override": False}


def _load_us(u: str, p: dict, two: bool, errors: list, want_in: list[str] | None = None) -> dict:
    from . import optionsus
    raw = optionsus.raw_chain(u, want_in or ())
    und, session = raw["underlying"], raw["session"]
    spot = p["spot"] or raw["quote"].get("current_price") or raw["quote"].get("close")
    spot_src = "informado (spot=)" if p["spot"] else f"{raw['source']} ({raw['timestamp'] or session} UTC, atraso ≥ 15 min)"
    errors.extend(raw.get("errors") or [])
    exps = optionsus.open_expiries(raw)
    if not exps:
        raise LookupError(f"{u}: cadeia da Cboe sem vencimentos em aberto / {u}: Cboe chain has no open expiries")
    e1 = want_in[0] if want_in else optionsus.pick_expiry(exps, p["expiry"], session)
    want = list(want_in) if want_in else [e1]
    if two and not want_in:
        later = [e for e in exps if e > e1]
        e2 = None
        if p["expiry2"]:
            e2 = next((e for e in later if e.startswith(p["expiry2"])), None)
        else:
            e2 = next((e for e in later if optionsus.third_friday(date.fromisoformat(e))), later[0] if later else None)
        if not e2:
            raise LookupError(f"{u}: sem vencimento posterior a {e1} para a perna longa / {u}: no expiry after {e1} for the long leg")
        want.append(e2)
    raw = optionsus.ensure(raw, u, want)
    rate = _us_rate(p, errors)
    settle = date.fromisoformat(session) if session else date.today()
    rows, roots_used = [], set()
    for e in want:
        es = [s for s in raw["series"] if s["expiration"] == e]
        root = optionsus.standard_root(und, {s["root"] for s in es})
        if not root:
            errors.append(f"{e}: sem raiz padrão ({und}, {und}W) — vencimento ignorado / no standard root ({und}, {und}W) — expiry skipped")
            continue
        roots_used.add(root)
        T_du = us_sessions(settle, date.fromisoformat(e))
        T = T_du / DAYS
        for s in es:
            if s["root"] != root:
                continue
            x = dict(s)
            bid, ask = x.get("bid"), x.get("ask")
            x["mid"] = (bid + ask) / 2 if bid and ask and ask >= bid else None
            if x["mid"] is not None:
                x["price_used"], x["price_basis"] = x["mid"], "mid"
            elif x.get("close") is not None:
                x["price_used"] = x["close"]
                x["price_basis"] = "close" if x.get("quote_date") == session else "close_stale"
            else:
                x["price_used"], x["price_basis"] = None, None
            x["du"] = T_du
            iv, src, reason = None, None, None
            if rate and spot and x["price_used"]:
                iv, reason = options.implied_vol(x["price_used"], spot, x["strike"], T, rate["r_cont"], x["side"],
                                                 p["q"])
                src = "own" if iv else None
            if not iv and x.get("iv_cboe"):
                iv = cboe_iv_on_sessions(x["iv_cboe"], settle, date.fromisoformat(e), T)
                src = "cboe_rescaled" if iv else None
            x["iv_reason"] = reason or ("no_rate" if not rate else None)
            g = options.greeks(spot, x["strike"], T, rate["r_cont"], iv, x["side"], p["q"]) if iv and rate and spot else {}
            qd = x.get("quote_date")
            age = us_sessions(date.fromisoformat(qd), settle) if qd and session and qd <= session else (0 if qd else None)
            spread = (ask - bid) / x["mid"] if x["mid"] else None
            rows.append(_row(x, market="US", trade_date=session, age=age, oi=x.get("open_interest"),
                             vol_session=x.get("volume"), spread=spread, iv=iv, iv_source=src,
                             delta=g.get("delta", x.get("delta_cboe") if iv else None)))
    roots = ", ".join(sorted(roots_used)) or "—"
    return {"market": "US", "spot": spot, "spot_source": spot_src, "rate": rate, "trade_date": session,
            "expirations": exps, "expiries": want, "rows": rows,
            # The Cboe payload has no multiplier field (its parser fills lot=100 as a constant), so the multiplier is
            # an assumption: the OCC standard of 100 shares, which holds for standard roots; adjusted roots (deliverable
            # changed by a corporate action, other multipliers) are left out.
            "contract": {"multiplier": 100.0, "check": "assumed_occ_standard", "ratio": None, "n": len(rows),
                         "lot": None, "size_default": 1.0,
                         "size_unit": _t("contratos (100 ações cada)", "contracts (100 shares each)"),
                         "basis": _t(f"contrato padrão OCC de 100 ações ASSUMIDO: a Cboe não informa o multiplicador; só "
                                     f"raízes padrão ({roots}), raízes ajustadas ficam de fora",
                                     f"standard OCC contract of 100 shares ASSUMED: Cboe does not report the multiplier; "
                                     f"standard roots only ({roots}), adjusted roots are left out")},
            "source": raw["source"], "ingested_at": raw["ingested_at"], "stale": raw["stale"], "fixture": False,
            "timestamp": raw.get("timestamp")}


def load_chains(u: str, p: dict, two: bool = False, errors: list | None = None, want: list[str] | None = None) -> dict:
    """Chains of the first (and, for calendars, a later) expiry — or exactly the expiries in `want` — as candidate
    rows, with spot / rate / contract."""
    errors = errors if errors is not None else []
    r = markets.route(u)
    if r is None:
        return _load_br(u, p, two, errors, want)
    if r.market == "US":
        return _load_us(r.id, p, two, errors, want)
    raise LookupError("OSTR: só opções listadas da B3 (brapi) ou dos EUA (Cboe, TICKER.US) / OSTR: only listed options from B3 (brapi) or the US (Cboe, TICKER.US)")


def list_expirations(u: str, refresh: bool = False) -> dict:
    """{"market", "expirations", "ref"}: listed expiries (B3: brapi or the DEMO3 fixture; US: Cboe) and the date they
    count from (the chain session for fixtures and Cboe, today for brapi)."""
    r = markets.route(u)
    if r is not None and r.market == "US":
        from . import optionsus
        raw = optionsus.raw_chain(r.id)
        return {"market": "US", "expirations": optionsus.open_expiries(raw), "ref": raw["session"]}
    if r is not None:
        raise LookupError("só opções listadas da B3 (brapi) ou dos EUA (Cboe, TICKER.US) / only listed options from B3 (brapi) or the US (Cboe, TICKER.US)")
    from . import config, fixtures
    if u == fixtures.TICKER or config.MODE == "fixtures":
        if u != fixtures.TICKER:
            raise LookupError(f"modo fixtures: opções disponíveis só para {fixtures.TICKER} / fixtures mode: options available only for {fixtures.TICKER}")
        fx = options.fixture_market()
        return {"market": "BR", "expirations": fx["expirations"], "ref": fx["date"]}
    from .sources import brapi_options as src
    ex = src.expirations(u, refresh)
    if not ex["expirations"]:
        raise LookupError(f"{u}: sem opções negociadas na brapi / {u}: no options traded on brapi")
    return {"market": "BR", "expirations": ex["expirations"], "ref": optagg._today().isoformat()}


# ------------------------------------------------------------------ automatic leg selection

def _pick_delta(c: list[dict], side: str, target: float) -> dict | None:
    xs = [r for r in c if r["side"] == side and r["delta"] is not None]
    return min(xs, key=lambda r: (abs(abs(r["delta"]) - target), r["strike"])) if xs else None


def _pick_strike(c: list[dict], side: str, K: float) -> dict | None:
    xs = [r for r in c if r["side"] == side]
    return min(xs, key=lambda r: (abs(r["strike"] - K), r["strike"])) if xs else None


def _pick_wing(c: list[dict], side: str, K: float, width: float, up: bool) -> dict | None:
    xs = [r for r in c if r["side"] == side and (r["strike"] > K + 1e-9 if up else r["strike"] < K - 1e-9)]
    goal = K + width if up else K - width
    return min(xs, key=lambda r: (abs(r["strike"] - goal), r["strike"])) if xs else None


def _pick_atm_pair(c: list[dict], spot: float) -> float | None:
    calls = {r["strike"] for r in c if r["side"] == "call"}
    both = [k for k in {r["strike"] for r in c if r["side"] == "put"} if k in calls]
    return min(both, key=lambda k: (abs(k - spot), k)) if both else None


def _body(c: list[dict], side: str, spot: float, p: dict, default: tuple) -> tuple[dict | None, dict]:
    """The template's main strike for one side: ATM, by |delta| or by % OTM."""
    sel = p["sel"] or ("delta" if p["delta"] is not None else "otm" if p["otm"] is not None else default[0])
    if sel == "delta":
        tgt = p["delta"] if p["delta"] is not None else (default[1] if default[1] is not None else 0.50)
        return _pick_delta(c, side, tgt), _t(f"|delta| ≈ {tgt:.2f}", f"|delta| ≈ {tgt:.2f}")
    if sel == "otm":
        o = p["otm"] if p["otm"] is not None else 0.05
        K = spot * (1 + o) if side == "call" else spot * (1 - o)
        return _pick_strike(c, side, K), _t(f"{o:+.1%} fora do dinheiro (strike alvo {K:.2f})",
                                            f"{o:+.1%} out of the money (target strike {K:.2f})")
    return _pick_strike(c, side, spot), _t("ATM (strike mais próximo do spot)", "ATM (strike nearest the spot)")


def select_legs(template: str, direction: str, rows: list[dict], expiries: list[str], spot: float, p: dict) -> dict:
    """Template -> legs [{kind, qty, row, role}] picked among eligible rows, with the rule used for each strike."""
    t = TEMPLATES[template]
    width = p["wing_abs"] if p["wing_abs"] else spot * p["wing"]
    c1 = [r for r in rows if r["expiry"] == expiries[0]]
    c2 = [r for r in rows if len(expiries) > 1 and r["expiry"] == expiries[1]]
    legs: list[dict] = []
    rules: list[dict] = []
    notes: list[dict] = []
    auto = not (p["sel"] or p["delta"] is not None or p["otm"] is not None)   # template default, not a user target

    def add(kind, qty, row, role):
        if row is None:
            raise LookupError(f"{TEMPLATES[template]['en']}: nenhuma série elegível para a perna '{role}' "
                              f"({kind}, {expiries[0] if role != 'far' else expiries[-1]}) — afrouxe os filtros "
                              "(min_oi, min_vol, max_age) ou edite as pernas / "
                              f"{TEMPLATES[template]['en']}: no eligible series for the '{role}' leg "
                              f"({kind}, {expiries[0] if role != 'far' else expiries[-1]}) — loosen the filters "
                              "(min_oi, min_vol, max_age) or edit the legs")
        legs.append({"kind": kind, "qty": qty, "row": row, "role": role})

    def wing(side, K, up):
        return _pick_wing(c1, side, K, width, up)

    def moved(side, was, now):
        notes.append(_t(f"corpo ({side}) movido do strike {was:g} para {now:g}: {was:g} não tem strike elegível além "
                        "dele para a asa (cadeia curta, comum a poucos dias do vencimento)",
                        f"body ({side}) moved from strike {was:g} to {now:g}: {was:g} has no eligible strike beyond it "
                        "for the wing (short chain, common a few days before expiry)"))

    def body(side, *ups):
        """_body; with the template's default target, kept to strikes that still have an eligible strike on each side
        a wing needs (ups: True = above). Near expiry the far strikes have no price, so the plain pick can land on the
        last one listed. A strike the user asked for (sel=, delta=, otm=) is never moved, and when no strike has room
        for the wings the plain pick is returned: in both cases add() reports the missing wing."""
        b, rule = _body(c1, side, spot, p, t["target"])
        if b is None or auto is False or all(wing(side, b["strike"], up) for up in ups):
            return b, rule
        ok = [r for r in c1 if r["side"] == side and all(wing(side, r["strike"], up) for up in ups)]
        if not ok:
            return b, rule
        b2, _ = _body(ok, side, spot, p, t["target"])
        if b2 is None:              # e.g. a delta target and no strike with room has a delta
            return b, rule
        moved(side, b["strike"], b2["strike"])
        return b2, rule

    if template in ("bull_call", "bear_call"):
        b, rule = body("call", True)
        s = 1 if template == "bull_call" else -1
        add("call", s, b, "body")
        add("call", -s, wing("call", b["strike"], True) if b else None, "wing")
        rules.append(rule)
    elif template in ("bear_put", "bull_put"):
        b, rule = body("put", False)
        s = 1 if template == "bear_put" else -1
        add("put", s, b, "body")
        add("put", -s, wing("put", b["strike"], False) if b else None, "wing")
        rules.append(rule)
    elif template in ("straddle", "iron_butterfly"):
        K = _pick_atm_pair(c1, spot) if auto else None
        if K is not None and template == "iron_butterfly" and not (wing("put", K, False) and wing("call", K, True)):
            ok = [r for r in c1 if wing("put", r["strike"], False) and wing("call", r["strike"], True)]
            K2 = _pick_atm_pair(ok, spot)
            if K2 is not None:
                moved("call/put", K, K2)
                K = K2
        if K is None:
            cb, rule = _body(c1, "call", spot, p, t["target"])
            K = cb["strike"] if cb else None
        else:
            rule = _t("ATM: strike mais próximo do spot com call e put elegíveis",
                      "ATM: strike nearest the spot with an eligible call and put")
        s = 1 if template == "straddle" else -1
        add("call", s, _pick_strike([r for r in c1 if r["strike"] == K], "call", K) if K else None, "body")
        add("put", s, _pick_strike([r for r in c1 if r["strike"] == K], "put", K) if K else None, "body")
        if template == "iron_butterfly":
            add("put", 1, wing("put", K, False), "wing")
            add("call", 1, wing("call", K, True), "wing")
        rules.append(rule)
    elif template in ("strangle", "iron_condor"):
        condor = template == "iron_condor"
        cb, rule = body("call", True) if condor else _body(c1, "call", spot, p, t["target"])
        pb, _ = body("put", False) if condor else _body(c1, "put", spot, p, t["target"])
        s = 1 if template == "strangle" else -1
        add("put", s, pb, "body")
        add("call", s, cb, "body")
        if condor:
            add("put", 1, wing("put", pb["strike"], False) if pb else None, "wing")
            add("call", 1, wing("call", cb["strike"], True) if cb else None, "wing")
        rules.append(rule)
    elif template in ("butterfly_call", "butterfly_put"):
        side = "call" if template == "butterfly_call" else "put"
        b, rule = body(side, False, True)
        add(side, 1, wing(side, b["strike"], False) if b else None, "wing")
        add(side, -2, b, "body")
        add(side, 1, wing(side, b["strike"], True) if b else None, "wing")
        rules.append(rule)
    elif template.startswith(("calendar", "diagonal")):
        side = "call" if template.endswith("call") else "put"
        if not c2:
            raise LookupError("calendário/diagonal: sem cadeia do segundo vencimento / calendar/diagonal: no chain for the second expiry")
        b, rule = _body(c1, side, spot, p, t["target"])
        add(side, -1, b, "near")
        if template.startswith("calendar"):
            far = _pick_strike(c2, side, b["strike"]) if b else None
            rules.append(_t(rule["pt"] + "; perna longa no mesmo strike do vencimento seguinte (o mais próximo listado)",
                            rule["en"] + "; long leg at the same strike of the later expiry (nearest listed)"))
        else:
            far = _pick_strike(c2, side, spot)
            rules.append(_t(rule["pt"] + "; perna longa ATM no vencimento seguinte",
                            rule["en"] + "; long leg ATM on the later expiry"))
        add(side, 1, far, "far")
    if direction == "short":
        for x in legs:
            x["qty"] = -x["qty"]
    wpt, wen = ("informado", "given") if p["wing_abs"] else (f"{p['wing']:.1%} do spot", f"{p['wing']:.1%} of spot")
    rules.append(_t(f"asas: strike elegível mais próximo de K ± {width:.4g} ({wpt}), estritamente além de K",
                    f"wings: eligible strike nearest K ± {width:.4g} ({wen}), strictly beyond K"))
    if template.startswith("calendar") and legs[0]["row"]["strike"] != legs[-1]["row"]["strike"]:
        notes.append(_t("strike da perna longa difere do da curta (não listado no 2º vencimento): na prática, uma diagonal",
                        "the long leg's strike differs from the short one's (not listed on the 2nd expiry): in effect a "
                        "diagonal"))
    if template.startswith("butterfly"):
        ks = [x["row"]["strike"] for x in legs]
        if abs((ks[1] - ks[0]) - (ks[2] - ks[1])) > 1e-9:
            notes.append(_t("asas assimétricas: os strikes listados não são equidistantes do corpo",
                            "asymmetric wings: the listed strikes are not equidistant from the body"))
    return {"legs": legs, "rules": rules, "notes": notes}


# ------------------------------------------------------------------ legs -> priced legs

def _entry_premium(row: dict, qty: float, mode: str) -> tuple[float | None, str | None]:
    if mode == "auto":
        return row["price_used"], row["price_basis"]
    if mode == "mid":
        m = row["mid"] if row.get("mid") is not None else (
            (row["bid"] + row["ask"]) / 2 if row.get("bid") and row.get("ask") and row["ask"] >= row["bid"] else None)
        return (m, "mid") if m is not None else (None, None)
    px = row.get("ask") if qty > 0 else row.get("bid")
    return (px, "ask" if qty > 0 else "bid") if px else (None, None)


def priced_leg(kind: str, qty: float, row: dict | None, *, mode: str, user: dict | None = None,
               spot: float | None = None, r: float | None = None, settle: date | None = None,
               sessions=None, q: float = 0.0) -> dict:
    """One leg with premium / IV / liquidity, flagged when anything is missing (never priced at zero)."""
    user = user or {}
    flags = []
    leg = {"kind": kind, "qty": qty, "strike": float(user["strike"]) if user.get("strike") not in (None, "") else row["strike"],
           "expiry": str(user.get("expiry") or row["expiry"])[:10]}
    if row:
        leg.update({k: row[k] for k in ("symbol", "oi", "vol_session", "age_du", "spread_pct", "bid", "ask",
                                        "quote_date", "delta", "style")})
        premium, basis = _entry_premium(row, qty, mode)
        iv, iv_src = row["iv"], row["iv_source"]
    else:
        flags.append("not_in_chain")
        premium = basis = iv = iv_src = None
        leg.update({"symbol": None, "oi": None, "vol_session": None, "age_du": None, "spread_pct": None, "bid": None,
                    "ask": None, "quote_date": None, "delta": None, "style": None})
    if user.get("premium") not in (None, ""):
        premium, basis = float(user["premium"]), "user"
    if user.get("iv") not in (None, ""):
        iv, iv_src = float(user["iv"]), "user"
    elif user.get("premium") not in (None, ""):
        # a typed premium without IV: its own IV, so the leg is marked at what the user paid
        T = sessions(settle, date.fromisoformat(leg["expiry"])) / DAYS if settle and sessions else 0
        if spot and r is not None and T > 0:
            v, _ = options.implied_vol(premium, spot, leg["strike"], T, r, kind, q)
            if v:
                iv, iv_src = v, "inverted_user_premium"
    if premium is None:
        flags.append("no_price")
    if not iv:
        flags.append("no_iv")
    if basis == "close_stale":
        flags.append("stale_close")
    if row and row.get("age_du") is not None and row["age_du"] > DEFAULT_MAX_AGE:
        flags.append("idle")
    if row and row.get("spread_pct") is not None and row["spread_pct"] > optagg.WIDE_SPREAD:
        flags.append("wide_spread")
    if row and row.get("oi") is None:
        flags.append("no_oi")
    leg.update({"premium": premium, "price_basis": basis, "iv": iv, "iv_source": iv_src, "flags": flags})
    return leg


def _user_legs(raw: list, rows: list[dict], p: dict, ctx: dict) -> list[dict]:
    out = []
    for i, x in enumerate(raw):
        if not isinstance(x, dict):
            raise ValueError(f"perna {i + 1}: deve ser um objeto / leg {i + 1}: must be an object")
        kind = (x.get("kind") or x.get("type") or "").lower()
        if kind not in ("call", "put"):
            raise ValueError(f"perna {i + 1}: kind deve ser call ou put / leg {i + 1}: kind must be call or put")
        try:
            qty = float(x.get("qty") or 0)
        except (TypeError, ValueError) as e:
            raise ValueError(f"perna {i + 1}: qty inválida / leg {i + 1}: invalid qty") from e
        if qty == 0:
            raise ValueError(f"perna {i + 1}: qty não pode ser zero / leg {i + 1}: qty cannot be zero")
        if x.get("strike") in (None, "") or not x.get("expiry"):
            raise ValueError(f"perna {i + 1}: informe strike e expiry / leg {i + 1}: provide strike and expiry")
        K, e = float(x["strike"]), str(x["expiry"])[:10]
        row = next((r for r in rows if r["side"] == kind and r["expiry"] == e and abs(r["strike"] - K) < 1e-6), None)
        out.append(priced_leg(kind, qty, row, mode=p["price"], user={**x, "strike": K, "expiry": e}, **ctx))
    return out


# ------------------------------------------------------------------ view

def _atm_iv(rows: list[dict], expiry: str, spot: float) -> tuple[float | None, float | None]:
    xs = [r for r in rows if r["expiry"] == expiry and r["iv"]]
    if not xs or not spot:
        return None, None
    K = min({r["strike"] for r in xs}, key=lambda k: (abs(k - spot), k))
    ivs = [r["iv"] for r in xs if r["strike"] == K]
    return sum(ivs) / len(ivs), K


def _hv(u: str, errors: list) -> tuple[float | None, str | None]:
    try:
        from .volcones import ohlc_bars
        bars, src = ohlc_bars(u)
    except Exception as e:  # noqa: BLE001
        errors.append(f"vol histórica: {e}")
        return None, None
    v = hist_vol([b[4] for b in bars])
    return v, f"{src} (até {bars[-1][0]})" if bars else src


ASSUMPTIONS = {
    "pt": [
        "Black-Scholes europeu; T = pregões até o vencimento ÷ 252 (B3: calendário nacional; EUA: pregões da NYSE). "
        "Opções americanas: o prêmio de exercício antecipado não é modelado.",
        "Sticky strike: cada perna mantém a sua IV de entrada em qualquer preço do ativo e em qualquer data das curvas.",
        "Curva no 1º vencimento: pernas que vencem nele pelo valor intrínseco; pernas posteriores (calendário, diagonal) "
        "por Black-Scholes com a própria IV e os pregões que lhes restam.",
        "Probabilidade de lucro: lognormal com a volatilidade e a deriva escolhidas, horizonte = 1º vencimento; é uma "
        "hipótese, não uma previsão. P&L esperado não descontado.",
        "Taxas: só na entrada, sobre o prêmio, quando informadas; sem corretagem, exercício, margem ou impostos.",
        "Prêmio ausente ou IV ausente nunca vira zero: a perna é marcada e os números que dependem dela ficam em branco.",
    ],
    "en": [
        "European Black-Scholes; T = sessions to expiry ÷ 252 (B3: national calendar; US: NYSE sessions). American "
        "options: the early-exercise premium is not modelled.",
        "Sticky strike: each leg keeps its entry IV at every underlying price and on every curve date.",
        "First-expiry curve: legs expiring then at intrinsic value; later legs (calendar, diagonal) by Black-Scholes with "
        "their own IV and the sessions they have left.",
        "Probability of profit: lognormal with the chosen vol and drift, horizon = first expiry; a hypothesis, not a "
        "forecast. Expected P&L undiscounted.",
        "Fees: entry only, on the premium, when given; no brokerage, exercise, margin or taxes.",
        "A missing premium or IV never becomes zero: the leg is flagged and the numbers that need it stay blank.",
    ],
}

FLAG_TEXT = {"no_price": "sem prêmio", "no_iv": "sem IV", "stale_close": "fechamento antigo", "idle": "sem negócio recente",
             "wide_spread": "spread largo", "no_oi": "sem OI", "not_in_chain": "fora da cadeia"}


def view(underlying: str, q: dict | None = None) -> dict:
    q = q or {}
    u = underlying.upper()
    p = params(q)
    if p["template"] == "custom" and not p["legs"]:
        raise ValueError("template=custom exige legs=<JSON> / template=custom requires legs=<JSON>")
    errors: list[str] = []
    two = TEMPLATES.get(p["template"], {}).get("two", False) if not p["legs"] else False
    want = None
    if p["legs"]:
        # edited legs: load the chain of EVERY expiry they use (a leg on a middle expiry must keep its quote)
        exps = sorted({str(x.get("expiry") or "")[:10] for x in p["legs"] if isinstance(x, dict)} - {""})
        if len(exps) > 1:
            want = exps
        elif exps:
            p = {**p, "expiry": p["expiry"] or exps[0]}
    d = load_chains(u, p, two, errors, want=want)
    spot = d["spot"]
    if not spot:
        raise LookupError(f"{u}: sem preço do ativo (spot) — informe spot= / {u}: no underlying price (spot) — provide spot=")
    rate = d["rate"]
    r = rate["r_cont"] if rate else None
    market = d["market"]
    ses = sessions_fn(market)
    settle = date.fromisoformat(d["trade_date"]) if d["trade_date"] else date.today()
    cands, dropped = eligible(d["rows"], p)
    ctx = {"spot": spot, "r": r, "settle": settle, "sessions": ses, "q": p["q"]}
    selection = {"method": None, "rules": [], "notes": [], "candidates": len(cands), "series": len(d["rows"]),
                 "dropped": dropped, "filters": {k: p[k] for k in ("min_oi", "min_vol", "max_age", "require_iv")}}
    if p["legs"]:
        legs = _user_legs(p["legs"], d["rows"], p, ctx)
        selection["method"] = "user"
        tpl = p["template"] if p["template"] in TEMPLATES and q.get("template") else "custom"
    else:
        sl = select_legs(p["template"], p["dir"], cands, d["expiries"], spot, p)
        legs = [priced_leg(x["kind"], x["qty"], x["row"], mode=p["price"], **ctx) | {"role": x["role"]}
                for x in sorted(sl["legs"], key=lambda x: (x["row"]["expiry"], x["row"]["strike"], x["kind"]))]
        selection.update(method="auto", rules=sl["rules"], notes=sl["notes"])
        tpl = p["template"]
    for x in legs:
        if x["expiry"] < settle.isoformat():
            raise ValueError(f"perna {x['kind']} {x['strike']} venceu em {x['expiry']} / leg {x['kind']} {x['strike']} expired on {x['expiry']}")
    # vol hypothesis
    first = min(x["expiry"] for x in legs)
    atm_iv, atm_k = _atm_iv(d["rows"], first, spot)
    if p["vol"] == "atm":
        sigma, vol_src = atm_iv, (_t(f"IV ATM do vencimento {first} (strike {atm_k:g}, média call/put)",
                                     f"ATM IV of the {first} expiry (strike {atm_k:g}, call/put mean)")
                                  if atm_iv else None)
    elif p["vol"] == "hv":
        sigma, hv_src = _hv(u, errors)
        vol_src = _t(f"vol histórica {HV_WINDOW} pregões (fech.-fech., ×√252) — {hv_src}",
                     f"historical vol, {HV_WINDOW} sessions (close-to-close, ×√252) — {hv_src}") if sigma else None
    else:
        sigma, vol_src = p["vol_num"], _t("informada (vol=)", "given (vol=)")
    size = p["size"] or d["contract"]["size_default"]
    scale = size * d["contract"]["multiplier"]
    a = analyse(legs, spot=spot, r=r, q=p["q"], settle=settle, market=market, sigma=sigma, drift=p["drift"],
                fee_rate=p["fee_rate"], span=p["span"], n=p["n"], scale=scale)
    a["pop"].update(vol_mode=p["vol"], vol_source=vol_src, atm_iv=atm_iv,
                    hypothesis={"pt": f"lognormal, σ = {sigma:.2%} a.a. ({vol_src['pt']}); deriva "
                                      f"{'neutra ao risco μ = r − q' if p['drift'] == 'rn' else 'zero (E[S_T] = S)'}; "
                                      f"horizonte {first}" if sigma else "sem volatilidade disponível",
                                "en": f"lognormal, σ = {sigma:.2%} p.a. ({vol_src['en']}); "
                                      f"{'risk-neutral drift μ = r − q' if p['drift'] == 'rn' else 'zero drift (E[S_T] = S)'}; "
                                      f"horizon {first}" if sigma else "no volatility available"})
    flagged = [i + 1 for i, x in enumerate(legs) if x["flags"]]
    curr = "US$" if market == "US" else "R$"
    return {
        "underlying": u, "market": market, "currency": curr, "spot": spot, "spot_source": d["spot_source"],
        "trade_date": d["trade_date"], "settle": settle.isoformat(), "rate": rate, "q": p["q"],
        "template": tpl, "template_label": {"pt": TEMPLATES[tpl]["pt"], "en": TEMPLATES[tpl]["en"]} if tpl in TEMPLATES
        else {"pt": "Pernas editadas", "en": "Edited legs"}, "dir": p["dir"],
        "params": {k: v for k, v in p.items() if k not in ("legs",)},
        "expirations": d["expirations"], "expiries": d["expiries"], "selection": selection, "legs": legs,
        "flagged_legs": flagged, "flag_text": FLAG_TEXT,
        "contract": {**d["contract"], "size": size, "scale": scale,
                     "unit_note": _t(f"curvas por unidade de qty (prêmio por ação); posição = × {size:g} "
                                     f"{d['contract']['size_unit']['pt']} × multiplicador {d['contract']['multiplier']:g}",
                                     f"curves per unit of qty (premium per share); position = × {size:g} "
                                     f"{d['contract']['size_unit']['en']} × multiplier {d['contract']['multiplier']:g}")},
        "fees": {"rate": p["fee_rate"], "source": p["fee_source"]},
        **a,
        "assumptions": ASSUMPTIONS,
        "price_mode": p["price"],
        "templates": {k: {"pt": v["pt"], "en": v["en"], "two": v["two"]} for k, v in TEMPLATES.items()},
        "asof": {"trade_date": d["trade_date"], "source": d["source"], "ingested_at": d["ingested_at"]},
        "source": d["source"], "ingested_at": d["ingested_at"], "stale": d["stale"], "errors": errors,
        "fixture": d["fixture"],
    }


# ------------------------------------------------------------------ routes

def h_ostr(q, ticker):
    """Option strategy builder. q: template= (see TEMPLATES; custom with legs=), dir=long|short, expiry=, expiry2=,
    sel=delta|otm|atm, delta=, otm=, wing= (fraction of spot), wing_abs=, min_oi=, min_vol=, max_age= (sessions, off),
    require_iv=0, price=auto|mid|cross, vol=atm|hv|<number>, drift=rn|zero, fees=none|b3|<rate>, size=, span=, n=,
    legs=<JSON>, r=, spot=, q=, refresh=1."""
    return view(ticker, q)


ROUTES_GET = [(r"^/api/ostr/([A-Za-z0-9.\-]+)$", h_ostr)]
