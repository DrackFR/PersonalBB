"""OPT: B3 listed options — chain, Black-Scholes IV/greeks on DU/252, multi-leg P&L.

Pricing model: European Black-Scholes(-Merton) with
  T = business_days(settle, expiry) / 252   (national calendar, calendar_br)
  r = ln(1 + CDI)                            (SGS 4389, fallback Selic meta 432;
                                              override with r=, annual DU/252 rate)
  q = continuous dividend yield, 0 unless given (q=).
The settle date defaults to the chain's session (the date the closing prices
refer to), so IV is measured on the same clock as the quotes. Greeks: delta,
gamma, vega (per 1.00 of vol and per 1 p.p.), theta (per year and per DU) and
rho (per 1.00 and per 1 p.p.).

American exercise: most B3 equity calls are American and most puts European
(brapi `optionStyle`). Without dividends an American call is worth the
European one, so BS is exact there; American puts (and calls ahead of a large
dividend) carry an early-exercise premium BS ignores, which shows up as a
slightly higher IV. brapi's own analytics (binomial for American series,
calendar days / 365) are shown beside ours as a cross-check, never mixed in.

B3 code rules (third Friday, A-L calls / M-X puts for Jan-Dec, Wn weeklies =
n-th Friday) are only a fallback when brapi omits side or expiry; such fields
are listed in the record's `inferred`.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import json
import math
import random
import re
from bisect import bisect_right
from datetime import date, timedelta

from . import config, fixtures, store
from .calendar_br import business_days, is_business_day
from .net import SourceError
from .sources import bcb, brapi_futopts
from .sources import brapi_options as src

DAYS = 252
SQRT_2PI = math.sqrt(2 * math.pi)
VOL_LO, VOL_HI = 1e-4, 10.0      # IV search bracket (0.01% .. 1000% a.a.)
DEFAULT_SIGMA = 0.30             # strategy legs without an IV
RATE_SERIES = ("4389", "432")    # CDI anualizado (252), then Selic meta
FIXTURE_RATE = 0.10              # annual, fixtures mode only
PRICE_BASES = ("auto", "close", "mid")


# ------------------------------------------------------------------ Black-Scholes

def _cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def _pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT_2PI


def _d1d2(S, K, T, r, sigma, q):
    vt = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / vt
    return d1, d1 - vt


def bs_price(S: float, K: float, T: float, r: float, sigma: float, kind: str, q: float = 0.0) -> float:
    """European price; r and q continuous, T in years. T<=0 or sigma<=0 -> (discounted) intrinsic."""
    call = kind == "call"
    if S <= 0:
        return 0.0 if call else K * math.exp(-r * max(T, 0.0))
    if T <= 0:
        return max(0.0, S - K) if call else max(0.0, K - S)
    if sigma <= 0:
        fwd = S * math.exp(-q * T) - K * math.exp(-r * T)
        return max(0.0, fwd) if call else max(0.0, -fwd)
    d1, d2 = _d1d2(S, K, T, r, sigma, q)
    if call:
        return S * math.exp(-q * T) * _cdf(d1) - K * math.exp(-r * T) * _cdf(d2)
    return K * math.exp(-r * T) * _cdf(-d2) - S * math.exp(-q * T) * _cdf(-d1)


def greeks(S: float, K: float, T: float, r: float, sigma: float, kind: str, q: float = 0.0) -> dict:
    """Analytic greeks. theta is dV/dt (value lost as time passes); one DU = 1/252 year."""
    if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
        return {}
    d1, d2 = _d1d2(S, K, T, r, sigma, q)
    eq, er, sq = math.exp(-q * T), math.exp(-r * T), math.sqrt(T)
    gamma = eq * _pdf(d1) / (S * sigma * sq)
    vega = S * eq * _pdf(d1) * sq
    decay = -S * eq * _pdf(d1) * sigma / (2 * sq)
    if kind == "call":
        delta = eq * _cdf(d1)
        theta = decay - r * K * er * _cdf(d2) + q * S * eq * _cdf(d1)
        rho = K * T * er * _cdf(d2)
    else:
        delta = eq * (_cdf(d1) - 1)
        theta = decay + r * K * er * _cdf(-d2) - q * S * eq * _cdf(-d1)
        rho = -K * T * er * _cdf(-d2)
    return {"delta": delta, "gamma": gamma, "vega": vega, "vega_pp": vega / 100, "theta": theta,
            "theta_du": theta / DAYS, "rho": rho, "rho_pp": rho / 100}


def implied_vol(price, S, K, T, r, kind, q: float = 0.0, tol: float = 1e-8) -> tuple[float | None, str | None]:
    """IV by safeguarded Newton (falls back to bisection) -> (sigma, None) or (None, reason).

    Reasons: invalid_input, expired, below_intrinsic (price under the European
    no-arbitrage floor — common for deep ITM American calls), no_time_value,
    above_max, no_convergence.
    """
    if price is None or S is None or K is None or price <= 0 or S <= 0 or K <= 0:
        return None, "invalid_input"
    if T <= 0:
        return None, "expired"
    dS, dK = S * math.exp(-q * T), K * math.exp(-r * T)
    floor = max(0.0, dS - dK) if kind == "call" else max(0.0, dK - dS)
    cap = dS if kind == "call" else dK
    if price < floor - 1e-9:
        return None, "below_intrinsic"
    if price >= cap:
        return None, "above_max"
    lo, hi = VOL_LO, VOL_HI
    if price <= bs_price(S, K, T, r, lo, kind, q):
        return None, "no_time_value"
    if price > bs_price(S, K, T, r, hi, kind, q):
        return None, "above_max"
    # Brenner-Subrahmanyam start, clipped into the bracket.
    sigma = min(max(SQRT_2PI / math.sqrt(T) * price / S, 0.05), 3.0)
    for _ in range(200):
        diff = bs_price(S, K, T, r, sigma, kind, q) - price
        if abs(diff) < tol:
            return sigma, None
        if diff > 0:
            hi = sigma
        else:
            lo = sigma
        vega = greeks(S, K, T, r, sigma, kind, q).get("vega", 0.0)
        nxt = sigma - diff / vega if vega > 1e-12 else None
        sigma = nxt if nxt is not None and lo < nxt < hi else 0.5 * (lo + hi)
        if hi - lo < 1e-12:
            return sigma, None
    return None, "no_convergence"


# ------------------------------------------------------------------ time and rates

def year_fraction(settle: date, expiry: date) -> tuple[int, float]:
    """(DU, DU/252) from settle (inclusive) to expiry (exclusive): the sessions left until the expiry close."""
    du = business_days(settle, expiry)
    return du, du / DAYS


def cont_rate(annual: float) -> float:
    """Annual effective rate (DU/252, as CDI/Selic are quoted) -> continuous rate."""
    return math.log1p(annual)


def _parse_rate(v) -> float:
    x = float(v)
    return x / 100 if x > 1 else x  # "13.65" and "0.1365" both mean 13.65% a.a.


def rate_curve() -> dict:
    """Daily annual rates (decimal) from SGS: {"points": [(iso, annual)], "series", "source", ...}."""
    if config.MODE == "fixtures":
        return {"points": [], "series": None, "source": fixtures.SOURCE, "ingested_at": None, "stale": False}
    for code in RATE_SERIES:
        try:
            s = bcb.series(code, 2)
        except Exception:  # noqa: BLE001 — try the next series
            continue
        pts = [(o["date"], o["value"] / 100) for o in s["obs"] if o.get("value") is not None]
        if pts:
            return {"points": pts, "series": f"SGS:{code}", "label": s.get("label"), "source": s["source"],
                    "ingested_at": s.get("ingested_at"), "stale": s.get("stale", False)}
    return {"points": [], "series": None, "source": None, "ingested_at": None, "stale": True}


def rate_on(curve: dict, on: str | None) -> tuple[float | None, str | None]:
    pts = curve["points"]
    if not pts:
        return None, None
    i = bisect_right([p[0] for p in pts], on) - 1 if on else len(pts) - 1
    d, v = pts[max(i, 0)]
    return v, d


def fixture_rate() -> dict:
    return {"annual": FIXTURE_RATE, "r_cont": cont_rate(FIXTURE_RATE), "source": fixtures.SOURCE, "series": None,
            "date": None, "override": False}


def risk_free(override=None, on: str | None = None, curve: dict | None = None) -> dict:
    """{"annual", "r_cont", "source", "series", "date", "override"}; LookupError when nothing is available."""
    if override not in (None, ""):
        a = _parse_rate(override)
        return {"annual": a, "r_cont": cont_rate(a), "source": "informado (r=)", "series": None, "date": None,
                "override": True}
    if config.MODE == "fixtures":
        return fixture_rate()
    curve = curve or rate_curve()
    a, d = rate_on(curve, on)
    if a is None:
        raise LookupError("taxa livre de risco indisponível (CDI SGS 4389 e Selic SGS 432); informe r= (ex.: r=0.1365) / risk-free rate unavailable (CDI SGS 4389 and Selic SGS 432); provide r= (e.g. r=0.1365)")
    return {"annual": a, "r_cont": cont_rate(a), "source": curve["source"], "series": curve["series"], "date": d,
            "override": False, "stale": curve.get("stale", False)}


# ------------------------------------------------------------------ B3 code / calendar rules (fallback)

CALL_LETTERS = "ABCDEFGHIJKL"
PUT_LETTERS = "MNOPQRSTUVWX"
_CODE = re.compile(r"^([A-Z]{4})([A-X])(\d{1,4})([A-Z0-9]*)$")


def nth_friday(year: int, month: int, n: int) -> date | None:
    """n-th Friday of the month moved back to the previous business day if it is a holiday."""
    d = date(year, month, 1)
    d += timedelta(days=(4 - d.weekday()) % 7 + 7 * (n - 1))
    if d.month != month:
        return None
    while not is_business_day(d):
        d -= timedelta(days=1)
    return d


def b3_expiry(year: int, month: int) -> date:
    """Monthly B3 equity-option expiry: third Friday (previous business day on a holiday)."""
    return nth_friday(year, month, 3)


def infer_from_symbol(symbol: str, ref: date) -> dict | None:
    """Side/expiry from the B3 code (e.g. PETRJ568W5). Year = first one whose expiry is >= ref.

    Wn suffix = weekly on the n-th Friday. The strike digits are not used: B3
    adjusts strikes for dividends, so the code no longer matches the strike.
    """
    m = _CODE.match((symbol or "").upper())
    if not m:
        return None
    letter, suffix = m.group(2), m.group(4)
    side = "call" if letter in CALL_LETTERS else "put"
    month = (CALL_LETTERS if side == "call" else PUT_LETTERS).index(letter) + 1
    wk = re.match(r"^W([1-5])$", suffix)
    n = int(wk.group(1)) if wk else 3
    exp = None
    for y in (ref.year, ref.year + 1, ref.year + 2):
        d = nth_friday(y, month, n)
        if d and d >= ref:
            exp = d
            break
    return {"side": side, "month": month, "weekly": bool(wk), "expiration": exp.isoformat() if exp else None,
            "inferred": True, "rule": f"{'W' + str(n) if wk else '3ª'} sexta-feira; {letter} = "
                                      f"{'call' if side == 'call' else 'put'} mês {month}"}


def is_monthly(expiry: str) -> bool:
    d = date.fromisoformat(expiry)
    return b3_expiry(d.year, d.month) == d


def pick_expiry(exps: list[str], wanted: str | None, ref: str | None = None) -> str:
    """Explicit YYYY-MM-DD, or YYYY-MM (that month's monthly expiry first), else the next monthly one."""
    if not exps:
        raise LookupError("nenhum vencimento disponível / no expiry available")
    if wanted:
        w = wanted.strip()
        if w in exps:
            return w
        month = [e for e in exps if e.startswith(w[:7])] if re.match(r"^\d{4}-\d{2}", w) else []
        if not month:
            raise ValueError(f"vencimento {w} não listado; disponíveis: {', '.join(exps[:12])} / expiry {w} not listed; available: {', '.join(exps[:12])}")
        return next((e for e in month if is_monthly(e)), month[0])
    future = [e for e in exps if not ref or e >= ref] or exps
    return next((e for e in future if is_monthly(e)), future[0])


# ------------------------------------------------------------------ chain

def pick_price(s: dict, trade_date: str | None, basis: str = "auto") -> tuple[float | None, str | None]:
    """Premium used for IV. auto: close if the series traded on the chain session, else the
    closing mid, else the older close (flagged close_stale)."""
    bid, ask, close = s.get("bid"), s.get("ask"), s.get("close")
    mid = (bid + ask) / 2 if bid and ask and ask >= bid else None
    fresh = close is not None and s.get("quote_date") == trade_date
    if basis == "close":
        return (close, "close" if fresh else "close_stale") if close is not None else (None, None)
    if basis == "mid":
        return (mid, "mid") if mid is not None else (None, None)
    if fresh:
        return close, "close"
    if mid is not None:
        return mid, "mid"
    return (close, "close_stale") if close is not None else (None, None)


def enrich(s: dict, *, spot, settle: date, trade_date: str | None, r: float, q: float, basis: str,
           expiry: str, brapi_row: dict | None = None) -> dict:
    """Chain series + our IV/greeks (+ brapi's as a cross-check)."""
    out = dict(s)
    inferred = []
    if out.get("side") is None or not out.get("expiration"):
        inf = infer_from_symbol(out["symbol"], date.fromisoformat(trade_date) if trade_date else settle)
        if inf and out.get("side") is None:
            out["side"] = inf["side"]
            inferred.append("side")
        if inf and not out.get("expiration") and inf["expiration"]:
            out["expiration"] = inf["expiration"]
            inferred.append("expiration")
    out["expiration"] = out.get("expiration") or expiry
    out["inferred"] = inferred
    bid, ask = out.get("bid"), out.get("ask")
    out["mid"] = (bid + ask) / 2 if bid and ask and ask >= bid else None
    out["stale_quote"] = bool(out.get("quote_date") and trade_date and out["quote_date"] < trade_date)
    du, T = year_fraction(settle, date.fromisoformat(out["expiration"]))
    out["du"], out["t"] = du, T
    price, used = pick_price(out, trade_date, basis)
    out["price_used"], out["price_basis"] = price, used
    iv, reason = (None, "no_spot") if not spot else (None, "no_side") if not out.get("side") else \
        (None, "no_price") if price is None else implied_vol(price, spot, out["strike"], T, r, out["side"], q)
    out["iv"], out["iv_reason"] = iv, reason
    g = greeks(spot, out["strike"], T, r, iv, out["side"], q) if iv else {}
    for k in ("delta", "gamma", "vega_pp", "theta_du", "rho_pp"):
        out[k] = g.get(k)
    b = brapi_row or {}
    out.update({"iv_brapi": b.get("iv"), "delta_brapi": b.get("delta"), "model_brapi": b.get("model"),
                "confidence_brapi": b.get("confidence"), "null_reason_brapi": b.get("null_reason")})
    return out


def _by_strike(series: list[dict]) -> tuple[list[dict], int]:
    """Calls|strike|puts rows. Duplicate (side, strike) pairs keep the most traded series."""
    rows: dict[float, dict] = {}
    dup = 0
    for s in series:
        if s.get("strike") is None or s.get("side") not in ("call", "put"):
            continue
        row = rows.setdefault(s["strike"], {"strike": s["strike"], "call": None, "put": None})
        cur = row[s["side"]]
        if cur is not None:
            dup += 1
            if (cur.get("volume") or 0) >= (s.get("volume") or 0):
                continue
        row[s["side"]] = s
    return [rows[k] for k in sorted(rows)], dup


def _spot_from_analytics(an: dict | None, trade_date: str | None):
    vals = [r["underlying_price"] for r in (an or {}).get("rows", {}).values()
            if r.get("underlying_price") and (not trade_date or r.get("date") == trade_date)]
    if not vals:
        return None
    return max(set(vals), key=vals.count)


def _live_spot(u: str, an: dict | None, trade_date: str | None, errors: list) -> tuple[float | None, str | None]:
    s = _spot_from_analytics(an, trade_date)
    if s:
        return s, f"{src.SOURCE} (underlyingPrice, {trade_date})"
    try:
        from .sources import brapi  # free quote endpoint; also upserts price_bar
        p = brapi.quote(u).get("price")
        if p:
            return float(p), "brapi (cotação)"
    except Exception as e:  # noqa: BLE001
        errors.append(f"spot: {e}")
    row = store.one("SELECT close, date FROM price_bar WHERE ticker=? ORDER BY date DESC LIMIT 1", (u,))
    if row and row["close"]:
        return float(row["close"]), f"último fechamento local ({row['date']})"
    return None, None


def _date_q(q: dict, key: str) -> date | None:
    v = (q.get(key) or "").strip()
    return date.fromisoformat(v) if v else None


def chain_view(underlying: str, expiry: str | None = None, q: dict | None = None) -> dict:
    q = q or {}
    u = underlying.upper()
    force = q.get("refresh") == "1"
    basis = (q.get("price") or "auto").lower()
    if basis not in PRICE_BASES:
        raise ValueError(f"price deve ser um de {PRICE_BASES} / price must be one of {PRICE_BASES}")
    div_q = float(q.get("q") or 0)
    errors: list[str] = []
    fixture = u == fixtures.TICKER or config.MODE == "fixtures"
    if fixture:
        if u != fixtures.TICKER:
            raise LookupError(f"modo fixtures: OPT disponível só para {fixtures.TICKER} / fixtures mode: OPT available only for {fixtures.TICKER}")
        fx = fixture_market()
        exps, meta = fx["expirations"], {"source": fixtures.SOURCE, "ingested_at": None, "stale": False}
        expiry = pick_expiry(exps, expiry or q.get("expiry"), fx["date"])
        bounds = src.option_filters(q)
        side = bounds.get("side")
        if side and side not in ("call", "put"):
            raise ValueError("side deve ser call ou put")
        lower, upper = float(bounds.get("minStrike", "-inf")), float(bounds.get("maxStrike", "inf"))
        series = [row for row in fx["chains"][expiry]
                  if lower <= row["strike"] <= upper and (not side or row["side"] == side)]
        ch = {"underlying": u, "expiration": expiry, "date": fx["date"], "series": series,
              **meta, "error": None}
        an = None
        spot, spot_src = fx["spot"], fixtures.SOURCE
    else:
        ex = src.expirations(u, force)
        exps = ex["expirations"]
        if ex.get("error"):
            errors.append(ex["error"])
        if not exps:
            raise LookupError(f"{u}: sem opções negociadas na brapi / {u}: no options traded on brapi")
        expiry = pick_expiry(exps, expiry or q.get("expiry"), date.today().isoformat())
        args = (u, expiry, q.get("date") or None, force)
        filters = src.option_filters(q)
        ch = src.chain(*args, **({"filters": filters} if filters else {}))
        if ch.get("error"):
            errors.append(ch["error"])
        try:
            filters = src.option_filters(q, analytics=True)
            an = src.analytics(*args, **({"filters": filters} if filters else {}))
        except (SourceError, LookupError) as e:  # cross-check only
            an = None
            errors.append(f"analytics: {e}")
        spot, spot_src = (float(q["spot"]), "informado (spot=)") if q.get("spot") else \
            _live_spot(u, an, ch.get("date"), errors)
    if q.get("spot") and fixture:
        spot, spot_src = float(q["spot"]), "informado (spot=)"
    trade_date = ch.get("date") or (q.get("date") or None)
    settle = _date_q(q, "settle") or (date.fromisoformat(trade_date) if trade_date else date.today())
    rate = risk_free(q.get("r"), trade_date) if q.get("r") or not fixture else fixture_rate()
    an_rows = (an or {}).get("rows", {})
    series = [enrich(s, spot=spot, settle=settle, trade_date=trade_date, r=rate["r_cont"], q=div_q, basis=basis,
                     expiry=expiry, brapi_row=an_rows.get((s["symbol"], s.get("strike"))))
              for s in ch["series"]]
    rows, dup = _by_strike(series)
    atm = min(rows, key=lambda r: abs(r["strike"] - spot))["strike"] if rows and spot else None
    du, T = year_fraction(settle, date.fromisoformat(expiry))
    if not fixture and series:
        src.save_capture([{**s, "underlying": u, "trade_date": trade_date, "spot": spot, "r_cont": rate["r_cont"],
                           "source": ch["source"], "ingested_at": ch["ingested_at"]} for s in series])
    styles: dict[str, int] = {}
    for s in series:
        styles[s.get("style") or "?"] = styles.get(s.get("style") or "?", 0) + 1
    return {
        "underlying": u, "spot": spot, "spot_source": spot_src, "expirations": exps, "expiry": expiry,
        "monthly": is_monthly(expiry), "trade_date": trade_date, "settle": settle.isoformat(), "du": du, "t": T,
        "rate": rate, "q": div_q, "price_basis": basis, "rows": rows, "atm_strike": atm,
        "series_count": len(series), "duplicates": dup, "styles": styles,
        "stale_quotes": sum(1 for s in series if s["stale_quote"]),
        "inferred": sum(1 for s in series if s["inferred"]),
        "brapi_analytics": bool(an_rows),
        "history": {"provider_daily": not fixture, "first_capture": None if fixture else src.first_capture(u)},
        "source": ch["source"], "ingested_at": ch["ingested_at"], "stale": bool(ch.get("stale")),
        "errors": errors, "fixture": fixture,
    }


# ------------------------------------------------------------------ option history

def option_history(symbol: str, q: dict | None = None) -> dict:
    """Daily premium history for one series with our IV per session (and brapi's beside it)."""
    q = q or {}
    s = symbol.upper()
    errors: list[str] = []
    inferred = []
    expiry = q.get("expiry") or None
    if not expiry:
        inf = infer_from_symbol(s, date.today())
        if not inf or not inf["expiration"]:
            raise ValueError("informe expiry=YYYY-MM-DD (não foi possível inferir pelo código) / provide expiry=YYYY-MM-DD (could not infer it from the code)")
        expiry = inf["expiration"]
        inferred.append("expiration")
    strike = float(q["strike"]) if q.get("strike") else None
    div_q = float(q.get("q") or 0)
    fixture = s.startswith(fixtures.TICKER[:4]) or config.MODE == "fixtures"
    curve = None
    if fixture:
        h = fixture_history(s, expiry)
        fixed = risk_free(q.get("r")) if q.get("r") else fixture_rate()
    else:
        args = (s, expiry, strike, q.get("refresh") == "1")
        if any(q.get(k) for k in ("startDate", "endDate", "sortOrder")) or q.get("positions") == "1":
            h = src.history(*args, filters=q, positions=q.get("positions") == "1")
        else:
            h = src.history(*args)
        errors += h.get("errors") or []
        fixed = risk_free(q["r"]) if q.get("r") else None
        curve = None if fixed else rate_curve()
    opt = h.get("option") or {}
    side = opt.get("side")
    if side is None:
        inf = infer_from_symbol(s, date.today())
        side = inf["side"] if inf else None
        if side:
            inferred.append("side")
    K = opt.get("strike") or strike
    exp_d = date.fromisoformat(opt.get("expiration") or expiry)
    u = opt.get("underlying")
    bars = []
    for b in h["bars"]:
        S = b.get("underlying_price")
        if S is None and u:
            row = store.one("SELECT close FROM price_bar WHERE ticker=? AND date=? LIMIT 1", (u, b["date"]))
            S = row["close"] if row else None
        rate = fixed or (risk_free(None, b["date"], curve) if curve["points"] else None)
        du, T = year_fraction(date.fromisoformat(b["date"]), exp_d)
        iv, reason = (None, "no_rate") if rate is None else (None, "no_spot") if S is None else \
            implied_vol(b.get("close"), S, K, T, rate["r_cont"], side, div_q) if side and K else (None, "no_side")
        bars.append({**b, "underlying_price": S, "du": du, "r_cont": rate["r_cont"] if rate else None,
                     "iv": iv, "iv_reason": reason})
    caps = [] if fixture else src.captures(s, opt.get("expiration") or expiry)
    return {"symbol": s, "option": opt, "expiry": opt.get("expiration") or expiry, "side": side, "strike": K,
            "bars": bars, "captures": caps, "positions": h.get("positions", []),
            "positions_source": h.get("positions_source"), "inferred": inferred, "rate_series": (curve or {}).get("series"),
            "source": h.get("source"), "ingested_at": h.get("ingested_at"), "stale": h.get("stale", False),
            "errors": errors, "fixture": fixture, "first_bar": bars[0]["date"] if bars else None}


# ------------------------------------------------------------------ strategies

def _leg(raw: dict, i: int) -> dict:
    kind = (raw.get("kind") or raw.get("type") or "").lower()
    if kind not in ("call", "put", "stock"):
        raise ValueError(f"perna {i + 1}: kind deve ser call, put ou stock / leg {i + 1}: kind must be call, put or stock")
    qty = float(raw.get("qty") or 0)
    if qty == 0:
        raise ValueError(f"perna {i + 1}: qty não pode ser zero / leg {i + 1}: qty cannot be zero")
    if raw.get("premium") in (None, ""):
        raise ValueError(f"perna {i + 1}: informe premium (preço de entrada) / leg {i + 1}: provide premium (entry price)")
    leg = {"kind": kind, "qty": qty, "premium": float(raw["premium"]), "symbol": raw.get("symbol")}
    if kind != "stock":
        if raw.get("strike") in (None, "") or not raw.get("expiry"):
            raise ValueError(f"perna {i + 1}: opção precisa de strike e expiry / leg {i + 1}: option needs strike and expiry")
        leg["strike"] = float(raw["strike"])
        leg["expiry"] = str(raw["expiry"])[:10]
        iv = raw.get("iv")
        leg["iv"] = float(iv) if iv not in (None, "") else None
    return leg


def _value(leg: dict, S: float, on: date, r: float, q: float, sigma_default: float) -> float:
    """Leg value per unit on `on` (intrinsic on its own expiry, BS before it)."""
    if leg["kind"] == "stock":
        return S
    _, T = year_fraction(on, date.fromisoformat(leg["expiry"]))
    return bs_price(S, leg["strike"], T, r, leg["iv"] or sigma_default, leg["kind"], q)


def strategy(legs: list[dict], spot: float, r: float, settle: date, q: float = 0.0,
             sigma_default: float = DEFAULT_SIGMA, span: float = 0.35, n: int = 121) -> dict:
    """Multi-leg P&L: at the first option expiry (later legs still priced by BS) and today."""
    if not legs:
        raise ValueError("informe ao menos uma perna / provide at least one leg")
    if not spot or spot <= 0:
        raise ValueError("spot inválido / invalid spot")
    legs = [_leg(x, i) for i, x in enumerate(legs)]
    n = max(11, min(int(n), 801))
    horizon = min((date.fromisoformat(x["expiry"]) for x in legs if x["kind"] != "stock"), default=settle)
    lo, hi = spot * (1 - span), spot * (1 + span)
    grid = sorted({round(lo + (hi - lo) * i / (n - 1), 6) for i in range(n)} |
                  {x["strike"] for x in legs if x["kind"] != "stock" and lo < x["strike"] < hi})

    def pnl(S, on):
        return sum(x["qty"] * (_value(x, S, on, r, q, sigma_default) - x["premium"]) for x in legs)

    at_exp = [pnl(S, horizon) for S in grid]
    today = [pnl(S, settle) for S in grid]
    breakevens = []
    for i in range(1, len(grid)):
        a, b = at_exp[i - 1], at_exp[i]
        if a == 0 and (i == 1 or at_exp[i - 2] != 0):
            breakevens.append(grid[i - 1])
        elif a * b < 0:
            breakevens.append(grid[i - 1] + (grid[i] - grid[i - 1]) * (-a) / (b - a))
    # Beyond the grid: S -> 0 is a finite point; S -> inf follows the net call + stock exposure.
    at_zero = pnl(0.0, horizon)
    slope_up = sum(x["qty"] for x in legs if x["kind"] in ("call", "stock"))
    cands = at_exp + [at_zero]
    g = {"delta": 0.0, "gamma": 0.0, "vega_pp": 0.0, "theta_du": 0.0}
    for x in legs:
        if x["kind"] == "stock":
            g["delta"] += x["qty"]
            continue
        _, T = year_fraction(settle, date.fromisoformat(x["expiry"]))
        gg = greeks(spot, x["strike"], T, r, x["iv"] or sigma_default, x["kind"], q)
        for k in g:
            g[k] += x["qty"] * gg.get(k, 0.0)
    return {
        "legs": [{**x, "iv_assumed": x["kind"] != "stock" and x["iv"] is None} for x in legs],
        "spot": spot, "r_cont": r, "q": q, "settle": settle.isoformat(), "horizon": horizon.isoformat(),
        "grid": grid, "pnl_expiry": at_exp, "pnl_today": today, "pnl_at_zero": at_zero,
        "breakevens": [round(b, 4) for b in breakevens],
        "max_profit": None if slope_up > 0 else max(cands), "max_loss": None if slope_up < 0 else min(cands),
        "unbounded_profit": slope_up > 0, "unbounded_loss": slope_up < 0,
        "net_premium": sum(x["qty"] * x["premium"] for x in legs), "greeks": g,
        "sigma_default": sigma_default,
    }


def payoff_at_expiry(legs: list[dict], S: float) -> float:
    """P&L per unit at expiry for single-expiry legs (pure intrinsic; for tests and quick checks)."""
    out = 0.0
    for x in (_leg(raw, i) for i, raw in enumerate(legs)):
        v = S if x["kind"] == "stock" else max(0.0, S - x["strike"]) if x["kind"] == "call" else max(0.0, x["strike"] - S)
        out += x["qty"] * (v - x["premium"])
    return out


# ------------------------------------------------------------------ fixtures (FICTIONAL)

def _fixture_vol(k: float, s: float, i: int) -> float:
    m = math.log(k / s)
    return 0.30 + 0.8 * m * m - 0.06 * m + 0.01 * i  # mild skew/smile + upward term structure


def fixture_market() -> dict:
    """Deterministic synthetic DEMO3 chains (3 monthly expiries) priced by BS; no network."""
    bars = fixtures.bars()
    spot = bars[-1]["close"]
    d0 = date.fromisoformat(bars[-1]["date"])
    exps = []
    y, m = d0.year, d0.month
    while len(exps) < 3:
        e = b3_expiry(y, m)
        if e > d0:
            exps.append(e)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    r = cont_rate(FIXTURE_RATE)
    step = 0.5 if spot < 25 else 1.0
    base = round(spot / step) * step
    strikes = [round(base + step * j, 2) for j in range(-8, 9) if base + step * j > 0]
    chains = {}
    for i, e in enumerate(exps):
        _, T = year_fraction(d0, e)
        series = []
        for side in ("call", "put"):
            letter = (CALL_LETTERS if side == "call" else PUT_LETTERS)[e.month - 1]
            for k in strikes:
                rng = random.Random(f"{e}{side}{k}")
                px = round(bs_price(spot, k, T, r, _fixture_vol(k, spot, i), side), 2)
                if px < 0.01:
                    continue
                traded = rng.random() > 0.15
                spread = max(0.01, round(px * 0.04, 2))
                series.append({
                    "symbol": f"DEMO{letter}{int(round(k * 10)):03d}", "underlying": fixtures.TICKER, "side": side,
                    "style": "american" if side == "call" else "european", "market": "equity", "strike": k,
                    "lot": 100, "expiration": e.isoformat(), "first_trade": None, "last_trade": d0.isoformat(),
                    "open": px if traded else None, "high": px if traded else None, "low": px if traded else None,
                    "average": px if traded else None, "close": px if traded else None, "reference": None,
                    "bid": max(0.01, round(px - spread / 2, 2)), "ask": round(px + spread / 2, 2),
                    "trades": rng.randint(1, 400) if traded else 0,
                    "volume": rng.randint(1, 500) * 100 if traded else 0, "financial_volume": None,
                    "quote_date": d0.isoformat(), "open_interest": rng.randint(0, 900) * 100, "oi_change": None,
                    "oi_date": d0.isoformat(),
                })
        chains[e.isoformat()] = series
    return {"spot": spot, "date": d0.isoformat(), "expirations": [e.isoformat() for e in exps], "chains": chains,
            "strikes": strikes}


def fixture_history(symbol: str, expiry: str) -> dict:
    fx = fixture_market()
    s = next((x for x in fx["chains"].get(expiry, []) if x["symbol"] == symbol), None)
    if s is None:
        raise LookupError(f"modo fixtures: série {symbol} {expiry} não existe na cadeia sintética de {fixtures.TICKER} / fixtures mode: series {symbol} {expiry} does not exist in the synthetic chain of {fixtures.TICKER}")
    i = fx["expirations"].index(expiry)
    r = cont_rate(FIXTURE_RATE)
    e = date.fromisoformat(expiry)
    bars = []
    for b in fixtures.bars()[-30:]:
        _, T = year_fraction(date.fromisoformat(b["date"]), e)
        px = round(bs_price(b["close"], s["strike"], T, r, _fixture_vol(s["strike"], b["close"], i), s["side"]), 2)
        if px >= 0.01:
            bars.append({"date": b["date"], "close": px, "bid": None, "ask": None, "volume": None,
                         "underlying_price": b["close"], "iv_brapi": None})
    meta = {k: s[k] for k in ("symbol", "underlying", "side", "style", "market", "strike", "lot", "expiration")}
    return {"option": meta, "bars": bars, "source": fixtures.SOURCE, "ingested_at": None, "stale": False}


# ------------------------------------------------------------------ routes

def h_chain(q, ticker):
    """Chain + IV/greeks. q: expiry=, r=, settle=, spot=, q= (div. yield), price=auto|close|mid, date=, refresh=1."""
    return chain_view(ticker, q.get("expiry"), q)


def h_history(q, symbol):
    """One series' daily history. q: expiry= (else inferred from the code), strike=, r=, q=."""
    return option_history(symbol, q)


def h_strategy(q):
    """Multi-leg P&L. q: legs=<JSON list>, spot=, r=, settle=, q=, sigma=, span=, n=.

    Each leg: {"kind": "call"|"put"|"stock", "qty": +long/-short units, "premium": entry price,
               "strike", "expiry": "YYYY-MM-DD", "iv": decimal (optional)}.
    """
    try:
        legs = json.loads(q.get("legs") or "[]")
    except json.JSONDecodeError as e:
        raise ValueError(f"legs não é JSON válido: {e} / legs is not valid JSON: {e}") from e
    if not isinstance(legs, list):
        raise ValueError("legs deve ser uma lista JSON / legs must be a JSON list")
    if not q.get("spot"):
        raise ValueError("informe spot= / provide spot=")
    settle = _date_q(q, "settle") or date.today()
    rate = risk_free(q.get("r"), settle.isoformat())
    out = strategy(legs, float(q["spot"]), rate["r_cont"], settle, float(q.get("q") or 0),
                   float(q.get("sigma") or DEFAULT_SIGMA), float(q.get("span") or 0.35), int(q.get("n") or 121))
    return {**out, "rate": rate}


ROUTES_GET = [
    (r"^/api/opt/([A-Za-z0-9.]+)$", h_chain),
    (r"^/api/opt/([A-Za-z0-9.]+)/history$", h_history),
    (r"^/api/opt-strategy$", h_strategy),
]


def _provider_handler(path):
    def handle(q):
        return brapi_futopts.query(path, q, future=False)
    return handle


ROUTES_GET += [(rf"^/api/opt-data/{path}$", _provider_handler(path)) for path in brapi_futopts.ROUTES]
