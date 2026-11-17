"""OBT: back-test of simple option strategies rolled monthly (OVME-style), on real B3 premiums or a model.

Two pricing modes (mode=):
  market — B3 only. At every roll the past chain of the next monthly expiry is read from brapi Pro
           (sources/brapi_options_hist.py, cached forever once final). Among the series of the
           right side that are LIQUID on the roll session (traded that day with volume >=
           min_volume, or open interest with a two-sided closing book) the one closest to the
           target is picked: strike nearest spot × (1 ± otm) within `tol` of spot, or |delta|
           nearest `delta` when given (delta from the IV of the series' own close). Entry = the
           series' real traded close of that session. Between rolls the leg is marked at its own
           daily close (brapi analytics/history; nominal option and underlying prices mapped into
           the adjusted-price space by the day's adjusted/nominal spot ratio); sessions without a
           trade are marked by Black-Scholes at the IV of the last traded close. Exit = settlement:
           at expiry an ITM option is exercised, worth its intrinsic value against the close.
           Legs with no usable market data (no chain, nothing liquid within `tol`, sanity check
           failed, request budget spent) fall back to the model below; the share of legs priced
           from the market vs the model is reported.
  model  — every premium is European Black-Scholes from options.py (bs_price), T = sessions to
           expiry / 252, r from the local risk-free series, sigma from:
             hv — realised vol of the underlying over the last N sessions (default 21), times
                  `volmult` plus `voladd` vol points (a crude implied-over-realised premium);
             iv — an implied-vol history where one exists (Cboe VIX-family index mapped to the
                  security, or the B3 ATM IV snapshots of ivhist.py), forward-filled up to 7 days;
                  sessions without it fall back to hv and are counted in the result.
Strategies (NAV starts at 100; stock legs are reset to the whole NAV at every roll, as if
called away / put and bought back, so option losses never become leverage):
  covered_call   long the underlying, short 1 call per share, strike = spot × (1 + otm)
  protective_put long the underlying + 1 put per share (bought together with the NAV),
                 strike = spot × (1 − otm)
  short_put      cash-secured: sells NAV/K puts at strike spot × (1 − otm); cash earns r
  straddle       long ATM call + put on NAV/spot units, funded from cash that earns r
                 (market mode prefers a call and a put on the same listed strike)
Rolls: monthly expiries — market mode uses brapi's listed B3 expiries (third Monday until April
2021, third Friday since May 2021); the model mode uses the third-Friday rule with B3 holidays
(options.b3_expiry) or the US third Friday — opened at the expiry close for the next month
(the first one needs 5+ DU). Expiring options settle at intrinsic value in cash (a covered call
keeps its shares).
Costs (fees=):
  b3  (default for B3) — B3 tariffs for individuals: 0.1340% of the premium per option trade
      (negociação 0.0370% + liquidação 0.0275% + registro 0.0695%), an execution cost from the
      session's closing book (a seller gives up close − bid, a buyer ask − close, capped at half the
      spread, min half a tick; no two-sided book: 2.5% of the premium), exercise
      billed as a spot trade (0.0300% of strike × quantity) plus `cost_bps` to rebuild the stock
      leg; `cost_bps` of notional per stock purchase/sale. Source: b3.com.br tarifas (2026-10-28).
  bps (default for the US; the original OBT cost model) — `cost_bps` of the underlying notional
      per option trade and per stock purchase/sale.
Prices are adjusted closes (dividends reinvested), i.e. options are treated as dividend-protected —
B3 adjusts listed strikes for cash dividends; US options do not.
Ignored: early exercise before expiry, intraday execution, margin; model legs also ignore
skew/smile (one sigma for every strike).

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import json
import math
from bisect import bisect_right
from datetime import date, timedelta

from . import config, markets, options, store
from .calendar_br import business_days
from .net import SourceError, now_iso

STRATEGIES = {
    "covered_call": ("Venda coberta (covered call)", "Covered call"),
    "protective_put": ("Put de proteção", "Protective put"),
    "short_put": ("Venda de put coberta por caixa", "Cash-secured short put"),
    "straddle": ("Straddle comprado", "Long straddle"),
}
DEFAULT_OTM = {"covered_call": 0.05, "protective_put": 0.05, "short_put": 0.05, "straddle": 0.0}
PERIODS = {"1Y": 1, "2Y": 2, "3Y": 3, "5Y": 5, "10Y": 10, "MAX": 30}
MODES = ("market", "model")
MIN_SIGMA = 0.05
MIN_DU = 5
DAYS = 252

# B3 tariffs, individuals (b3.com.br > Tarifas > Opções de ações / Ações à vista), checked 2026-10-28.
B3_OPT_FEE = 0.001340        # on the premium, buyer and seller: 0.0370% + 0.0275% + 0.0695%
B3_EXERCISE_FEE = 0.000300   # exercise is billed as a spot trade: 0.0050% + 0.0250% of strike × qty
DEFAULT_HALF_SPREAD = 0.025  # half of a 5% spread when the closing book is not two-sided
TICK = 0.01
B3_FEES = {"opt": B3_OPT_FEE, "exercise": B3_EXERCISE_FEE, "half_spread": DEFAULT_HALF_SPREAD, "tick": TICK}
DEFAULT_TOL = 0.03           # strike within 3% of spot from the target
DEFAULT_MAX_REQUESTS = 500   # brapi requests per run (cache hits are free; Pro = 500k/month)


# ------------------------------------------------------------------ calendars

def us_third_friday(y: int, m: int) -> date:
    d = date(y, m, 1)
    return d + timedelta(days=(4 - d.weekday()) % 7 + 14)


def weekdays_between(a: date, b: date) -> int:
    """Weekdays in [a, b) — the US session count (exchange holidays ignored)."""
    if b <= a:
        return 0
    n, d = 0, a
    full, rem = divmod((b - a).days, 7)
    n = full * 5
    d = a + timedelta(days=full * 7)
    while d < b:
        if d.weekday() < 5:
            n += 1
        d += timedelta(days=1)
    return n


def make_calendar(market: str):
    """(expiry(y, m) -> date, sessions(a, b) -> int) for B3 or the US."""
    if market == "US":
        return us_third_friday, weekdays_between
    return options.b3_expiry, business_days


def listed_calendar(listed: list[str]):
    """expiry(y, m) from brapi's listed B3 expiries (falls back to the third-Friday rule)."""
    from .sources import brapi_options_hist as hist

    def expiry(y: int, m: int) -> date:
        x = hist.monthly_expiry(listed, y, m)
        return date.fromisoformat(x) if x else options.b3_expiry(y, m)
    return expiry


def next_expiry(d: date, expiry, sessions, min_du: int = MIN_DU) -> date:
    y, m = d.year, d.month
    for _ in range(36):
        e = expiry(y, m)
        if e > d and sessions(d, e) >= min_du:
            return e
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    raise ValueError("sem vencimento mensal à frente / no monthly expiry ahead")


# ------------------------------------------------------------------ inputs

def realised_at(closes: list[float], i: int, n: int) -> float | None:
    """Annualised vol of the n log returns ending at index i (inclusive)."""
    if i < n:
        return None
    rets = [math.log(closes[j] / closes[j - 1]) for j in range(i - n + 1, i + 1) if closes[j - 1] > 0 and closes[j] > 0]
    if len(rets) < max(2, n // 2):
        return None
    m = sum(rets) / len(rets)
    return math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1) * DAYS)


def step_lookup(points: list[tuple[str, float]], max_gap_days: int | None = None):
    """f(iso) -> last value on/before iso (None beyond max_gap_days)."""
    ds = [p[0] for p in points]

    def at(iso: str):
        i = bisect_right(ds, iso) - 1
        if i < 0:
            return None
        if max_gap_days is not None and (date.fromisoformat(iso) - date.fromisoformat(ds[i])).days > max_gap_days:
            return None
        return points[i][1]
    return at


def rate_points(market: str, years: int, errors: list) -> tuple[list[tuple[str, float]], str]:
    """Annual risk-free rates (decimal): CDI (SGS 4389 -> 432) for B3; FRED DTB3 -> Treasury 3-month for the US."""
    if market != "US":
        from .sources import bcb
        for code in options.RATE_SERIES:
            try:
                s = bcb.series(code, years + 1)
                pts = [(o["date"], o["value"] / 100) for o in s["obs"] if o.get("value") is not None]
                if pts:
                    return pts, f"BCB SGS {code}"
            except Exception as e:  # noqa: BLE001
                errors.append(f"SGS {code}: {e}")
        return [], ""
    if config.FRED_API_KEY:
        try:
            from .sources import fred
            s = fred.series("DTB3", years + 1)
            pts = [(o["date"], o["value"] / 100) for o in s["obs"] if o.get("value") is not None]
            if pts:
                return pts, "FRED DTB3 (T-bill 3 meses)"
        except Exception as e:  # noqa: BLE001
            errors.append(f"FRED DTB3: {e}")
    from .sources import ust
    pts = []
    for y in range(date.today().year - years, date.today().year + 1):
        key = f"obt:ust3m:{y}"
        hit = json.loads(store.kv_get(key) or "null")
        if hit is None or (y == date.today().year and hit.get("at", "") < (date.today().isoformat())):
            try:
                c = ust.year("nominal", y)
                idx = next((i for i, (lab, yrs) in enumerate(c["tenors"]) if yrs and abs(yrs - 0.25) < 1e-6), None)
                rows = [[d, v[idx] / 100] for d, v in c["rows"].items() if idx is not None and v[idx] is not None]
                hit = {"at": date.today().isoformat(), "rows": rows}
                store.kv_set(key, json.dumps(hit))
            except Exception as e:  # noqa: BLE001
                errors.append(f"Treasury {y}: {e}")
                hit = hit or {"rows": []}
        pts += [tuple(r) for r in hit["rows"]]
    return sorted(pts), "US Treasury 3 meses (par yield)" if pts else ""


def iv_points(ticker: str, errors: list) -> tuple[list[tuple[str, float]], str | None]:
    from . import ivhist
    r = markets.route(ticker)
    try:
        if r is not None and r.market == "US":
            idx = ivhist.SECURITY_INDEX.get(r.symbol)
            if not idx:
                errors.append(f"{ticker}: sem índice de IV mapeado; usando volatilidade realizada / no IV index mapped; using realized volatility")
                return [], None
            s = ivhist.cboe_series(idx)
            return s["points"], s["source"]
        pts = ivhist.b3_points(ticker.upper())
        out = [(p["trade_date"], p.get("iv_cm") or p.get("iv_front")) for p in pts]
        if not out and ticker.upper() in ivhist.SECURITY_INDEX:
            s = ivhist.cboe_series(ivhist.SECURITY_INDEX[ticker.upper()])
            return s["points"], s["source"] + " (proxy)"
        return out, "snapshots ATM IV locais (HIVG)" if out else None
    except (SourceError, LookupError, OSError) as e:
        errors.append(f"IV: {e}")
        return [], None


def nominal_closes(ticker: str) -> dict[str, float]:
    """{date: close as stored (brapi: split-adjusted, NOT dividend-adjusted; COTAHIST: as traded)}. h_prices restates
    COTAHIST bars to today's shares and keeps the as-traded close in close_raw."""
    from .app import h_prices  # lazy: app imports this module's routes
    return {b["date"]: b.get("close_raw") or b["close"] for b in h_prices({}, ticker)["bars"] if b.get("close")}


# ------------------------------------------------------------------ engine (pure)

def legs_for(strategy: str, S: float, nav: float, otm: float, put_premium: float = 0.0,
             strike: float | None = None) -> tuple[float, list[dict]]:
    """(shares to hold, option legs) for a roll opened at spot S with portfolio value nav.

    `strike` overrides the target strike (a listed series picked in market mode). Stock strategies
    are reset to fully invested at every roll (as if called away / put and bought back), so
    cumulative option losses never turn into leverage."""
    if strategy == "covered_call":
        n = nav / S
        return n, [{"kind": "call", "K": strike or S * (1 + otm), "qty": -n}]
    if strategy == "protective_put":
        n = nav / (S + put_premium)  # shares + their puts cost exactly the NAV
        return n, [{"kind": "put", "K": strike or S * (1 - otm), "qty": n}]
    if strategy == "short_put":
        K = strike or S * (1 - otm)
        return 0.0, [{"kind": "put", "K": K, "qty": -nav / K}]
    if strategy == "straddle":
        n = nav / S
        K = strike or S * (1 + otm)
        return 0.0, [{"kind": "call", "K": K, "qty": n}, {"kind": "put", "K": K, "qty": n}]
    raise ValueError(f"strategy ∈ {list(STRATEGIES)}")


def _inv_cdf(p: float) -> float:
    """Standard normal quantile (bisection on the erfc-based CDF; |error| < 1e-10)."""
    p = min(max(p, 1e-12), 1 - 1e-12)
    lo, hi = -10.0, 10.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if 0.5 * math.erfc(-mid / math.sqrt(2)) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def strike_for_delta(S: float, T: float, r: float, sigma: float, delta: float, kind: str) -> float:
    """Black-Scholes strike whose |delta| equals `delta` (0 < delta < 1)."""
    d = min(max(abs(delta), 1e-4), 1 - 1e-4)
    d1 = _inv_cdf(d) if kind == "call" else -_inv_cdf(d)
    vt = sigma * math.sqrt(max(T, 1e-9))
    return S * math.exp(-(d1 * vt - (r + 0.5 * sigma * sigma) * T))


def simulate(dates: list[str], closes: list[float], strategy: str, *, otm: float, sigma_at, rate_at,
             market: str = "BR", cost_bps: float = 10.0, start: int = 0, pricer=None, fees: dict | None = None,
             expiry_fn=None, delta: float | None = None) -> dict:
    """Daily NAV of the strategy from dates[start]. sigma_at(i) -> annual vol; rate_at(iso) -> annual rate.

    pricer: optional object with resolve(iso, S, legs, expiry, T, r, sigma) that replaces model legs
    by listed series (sets K, entry, src, marks, half_spread, iv, symbol...). fees: None = `cost_bps`
    of notional per option trade (original model); a dict like B3_FEES = premium fees + spread +
    exercise. expiry_fn overrides the calendar's monthly expiry. delta targets |delta| instead of otm."""
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy ∈ {list(STRATEGIES)}")
    cal_expiry, sessions = make_calendar(market)
    expiry_fn = expiry_fn or cal_expiry
    cost = cost_bps / 1e4
    d0 = date.fromisoformat(dates[start])
    S0 = closes[start]
    nav0 = S0  # one unit of notional; reported rebased to 100
    shares = 0.0
    cash = nav0
    legs: list[dict] = []
    rolls: list[dict] = []
    cur: dict | None = None
    out_nav, out_bench, out_cash, out_sigma = [], [], [], []
    cash_idx = 1.0
    prev_d = d0
    tally = {"legs_market": 0, "legs_model": 0, "marks_market": 0, "marks_model": 0,
             "fees": 0.0, "spread": 0.0, "stock": 0.0, "exercise": 0.0}

    def leg_value(leg, S, d: date, iso: str, sigma, r):
        du = sessions(d, leg["expiry"])
        marks = leg.get("marks")
        if marks and iso in marks:
            px = marks[iso]
            tally["marks_market"] += 1
            if du > 0:  # keep the market IV for the next session without a trade
                iv, _ = options.implied_vol(px, S, leg["K"], du / DAYS, r, leg["kind"])
                if iv:
                    leg["iv"] = iv
            return px
        if leg.get("src") == "market":
            tally["marks_model"] += 1
        return options.bs_price(S, leg["K"], du / DAYS, r, leg.get("iv") or sigma, leg["kind"])

    def option_cost(leg, price: float, S: float) -> float:
        q = abs(leg["qty"])
        if fees is None:
            c = q * S * cost
            tally["fees"] += c
            return c
        hs = leg.get("half_spread")
        if hs is None:
            hs = max(fees["tick"] / 2, fees["half_spread"] * price)
        f, s = q * price * fees["opt"], q * hs
        tally["fees"] += f
        tally["spread"] += s
        return f + s

    def open_roll(i: int, d: date, nav: float, sigma: float, r: float):
        nonlocal cash, legs, cur, shares
        S = closes[i]
        e = next_expiry(d, expiry_fn, sessions)
        T = sessions(d, e) / DAYS
        # targets (model strikes); the pricer may swap them for listed series
        targets = legs_for(strategy, S, nav, otm)[1]
        for leg in targets:
            leg["expiry"] = e
            if delta:
                dt = 0.5 if strategy == "straddle" else abs(delta)
                leg["K"] = strike_for_delta(S, T, r, sigma, dt, leg["kind"])
                leg["delta_target"] = dt
        if pricer is not None:
            targets = pricer.resolve(dates[i], S, targets, e, T, r, sigma)
        for leg in targets:
            if leg.get("entry") is None:
                leg["entry"] = options.bs_price(S, leg["K"], T, r, sigma, leg["kind"])
                leg["src"] = "model"
                leg.pop("marks", None)
            tally["legs_market" if leg["src"] == "market" else "legs_model"] += 1
        pp = next((leg["entry"] for leg in targets if leg["kind"] == "put"), 0.0) if strategy == "protective_put" else 0.0
        new_shares, sized = legs_for(strategy, S, nav, otm, pp, strike=targets[0]["K"])
        for leg, sz in zip(targets, sized):
            leg["qty"] = sz["qty"] if strategy != "short_put" else -nav / leg["K"]
        legs = targets
        if abs(new_shares - shares) > 1e-12:  # stock bought/sold at this close
            c = abs(new_shares - shares) * S * cost
            tally["stock"] += c
            cash += (shares - new_shares) * S - c
            shares = new_shares
        prem = 0.0
        for leg in legs:
            p = leg["entry"]
            cash -= leg["qty"] * p + option_cost(leg, p, S)
            prem += leg["qty"] * p
        ivs = [leg.get("iv_entry") for leg in legs if leg.get("iv_entry")]
        cur = {"start": dates[i], "expiry": e.isoformat(), "spot": S, "strikes": [leg["K"] for leg in legs],
               "sigma": ivs[0] if ivs else sigma, "rate": rate_at(dates[i]), "du": sessions(d, e), "premium": -prem,
               "premium_pct": -prem / nav if nav else None, "nav_start": nav,
               "qty": legs[0]["qty"] if legs else 0,
               "priced": "market" if all(x["src"] == "market" for x in legs) else
                         "model" if all(x["src"] == "model" for x in legs) else "mixed",
               "legs": [{k: leg.get(k) for k in ("kind", "K", "qty", "entry", "src", "symbol", "strike_nominal",
                                                  "price_nominal", "spot_nominal", "volume", "trades", "half_spread",
                                                  "iv_entry", "delta", "reason")} for leg in legs]}

    for i in range(start, len(dates)):
        d = date.fromisoformat(dates[i])
        S = closes[i]
        r_ann = rate_at(dates[i]) or 0.0
        if i > start:  # accrue one period of interest on cash (B3 business days or weekdays)
            dt = max(sessions(prev_d, d), 1) / DAYS
            g = math.exp(options.cont_rate(r_ann) * dt)
            cash *= g
            cash_idx *= g
        sigma = max(sigma_at(i) or MIN_SIGMA, MIN_SIGMA)
        r = options.cont_rate(r_ann)
        if legs and d >= legs[0]["expiry"]:  # settle at intrinsic, then roll at this close
            payoff = 0.0
            for leg in legs:
                intr = max(0.0, S - leg["K"]) if leg["kind"] == "call" else max(0.0, leg["K"] - S)
                cash += leg["qty"] * intr
                payoff += leg["qty"] * intr
                if intr > 0 and fees is not None:  # exercise: spot-trade fee + rebuilding the stock position
                    q = abs(leg["qty"])
                    ex, st = q * leg["K"] * fees["exercise"], q * S * cost
                    tally["exercise"] += ex
                    tally["stock"] += st
                    cash -= ex + st
            nav = shares * S + cash
            if cur:
                cur.update(end=dates[i], spot_end=S, payoff=payoff, nav_end=nav,
                           ret=nav / cur["nav_start"] - 1 if cur["nav_start"] else None,
                           underlying_ret=S / cur["spot"] - 1, itm=payoff != 0)
                cur["option_pnl"] = cur["premium"] + payoff
                rolls.append(cur)
            legs, cur = [], None
        if not legs and i < len(dates) - 1:
            open_roll(i, d, shares * S + cash, sigma, r)
            nav = shares * S + cash + sum(leg["qty"] * leg["entry"] for leg in legs)  # opened at the entry price
        else:
            nav = shares * S + cash + sum(leg["qty"] * leg_value(leg, S, d, dates[i], sigma, r) for leg in legs)
        out_nav.append(nav / nav0 * 100)
        out_bench.append(S / S0 * 100)
        out_cash.append(cash_idx * 100)
        out_sigma.append(sigma)
        prev_d = d
    if cur:  # open roll at the end: marked to market/model
        cur.update(end=None, spot_end=closes[-1], payoff=None, nav_end=out_nav[-1] / 100 * nav0, ret=None,
                   underlying_ret=closes[-1] / cur["spot"] - 1, itm=None, option_pnl=None, open=True)
        rolls.append(cur)
    n_legs = tally["legs_market"] + tally["legs_model"]
    n_marks = tally["marks_market"] + tally["marks_model"]
    pricing = {**{k: tally[k] for k in ("legs_market", "legs_model", "marks_market", "marks_model")},
               "market_share": tally["legs_market"] / n_legs if n_legs else None,
               "model_share": tally["legs_model"] / n_legs if n_legs else None,
               "marks_market_share": tally["marks_market"] / n_marks if n_marks else None,
               "costs_pct": {k: tally[k] / nav0 for k in ("fees", "spread", "stock", "exercise")}}
    return {"dates": dates[start:], "nav": out_nav, "bench": out_bench, "cash": out_cash, "sigma": out_sigma,
            "rolls": rolls, "pricing": pricing}


def stats(series: list[float], dates: list[str], cash: list[float] | None = None) -> dict:
    if len(series) < 2:
        return {}
    rets = [b / a - 1 for a, b in zip(series, series[1:]) if a]
    years = max((date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days / 365.25, 1e-9)
    total = series[-1] / series[0] - 1
    cagr = (1 + total) ** (1 / years) - 1 if total > -1 else None
    m = sum(rets) / len(rets)
    vol = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1) * DAYS) if len(rets) > 2 else None
    peak, mdd = -math.inf, 0.0
    for x in series:
        peak = max(peak, x)
        mdd = min(mdd, x / peak - 1)
    out = {"total": total, "cagr": cagr, "vol": vol, "max_drawdown": mdd, "years": years}
    if cash and len(cash) == len(series) and vol:
        cash_cagr = (cash[-1] / cash[0]) ** (1 / years) - 1
        out["sharpe"] = (cagr - cash_cagr) / vol if cagr is not None else None
    return out


# ------------------------------------------------------------------ market data (B3, brapi Pro)

def _price_ok(px: float, kind: str, S: float, K: float) -> bool:
    """No-arbitrage sanity on a traded premium: positive, below the spot (call) / strike (put) and not far
    below intrinsic (an American option can trade a little under the European floor, junk prints cannot)."""
    if px is None or px <= 0:
        return False
    intr = max(0.0, S - K) if kind == "call" else max(0.0, K - S)
    cap = S if kind == "call" else K
    return px < cap and px >= intr - max(0.05, 0.02 * S)


def liquid_price(s: dict, on: str, min_volume: float = 1) -> tuple[float | None, str | None]:
    """(price, basis) of a chain series on session `on`: its traded close when it traded that session
    with volume >= min_volume; else the closing mid when it has open interest and a two-sided book
    that session; else (None, None) — not liquid."""
    fresh = s.get("quote_date") == on
    vol, trades = s.get("volume"), s.get("trades")
    traded = (vol or 0) >= max(min_volume, 1e-9) or (vol is None and (trades or 0) > 0)
    if fresh and s.get("close") and traded:
        return s["close"], "close"
    bid, ask = s.get("bid"), s.get("ask")
    if fresh and (s.get("open_interest") or 0) > 0 and bid and ask and ask >= bid:
        return (bid + ask) / 2, "mid"
    return None, None


def execution_cost(s: dict, on: str, sell: bool, tick: float = TICK) -> float | None:
    """Per-unit cost of trading at the session's close instead of the touch, from the closing book:
    a seller gives up close − bid, a buyer ask − close, capped at half the spread and at least half a
    tick. None (use the default) when the book is not two-sided that session or is wider than the price."""
    bid, ask, px = s.get("bid"), s.get("ask"), s.get("price") or s.get("close")
    if not (bid and ask and px and ask >= bid and s.get("quote_date") == on) or ask - bid > px:
        return None
    gap = (px - bid) if sell else (ask - px)
    return max(tick / 2, min((ask - bid) / 2, max(gap, 0.0)))


def select_series(series: list[dict], kind: str, target_K: float, spot: float, on: str, *, tol: float = DEFAULT_TOL,
                  min_volume: float = 1, delta: float | None = None, T: float | None = None, r: float = 0.0) -> dict | None:
    """Liquid series of side `kind` on session `on` closest to the target.

    Target = strike target_K (within tol × spot), or |delta| when `delta` is given (delta from the IV
    of the series' own price; strikes within ±50% of spot). Ties go to the larger volume.
    Returns the chain series + {"price", "basis", "iv", "delta"} or None."""
    best, best_key = None, None
    for s in series:
        if s.get("side") != kind or not s.get("strike"):
            continue
        K = s["strike"]
        px, basis = liquid_price(s, on, min_volume)
        if px is None or not _price_ok(px, kind, spot, K):
            continue
        iv = dl = None
        if T and T > 0:
            iv, _ = options.implied_vol(px, spot, K, T, r, kind)
            if iv:
                dl = options.greeks(spot, K, T, r, iv, kind).get("delta")
        if delta:
            if dl is None or abs(K / spot - 1) > 0.5:
                continue
            dist = abs(abs(dl) - abs(delta))
        else:
            dist = abs(K - target_K) / spot
            if dist > tol + 1e-12:
                continue
        key = (round(dist, 9), -(s.get("volume") or 0))
        if best_key is None or key < best_key:
            best, best_key = {**s, "price": px, "basis": basis, "iv": iv, "delta": dl}, key
    return best


class MarketPricer:
    """Resolves each roll's legs to listed B3 series from brapi Pro's archive (see the module doc).

    adj_at / raw_at: iso -> adjusted / stored nominal close of the underlying. The nominal spot used to
    compare with listed strikes is the stored close × `ratio`, corrected from brapi's own underlying
    price of the session when it differs by more than 3% (splits / bonus shares after the date)."""

    def __init__(self, underlying: str, adj_at, raw_at, *, budget=None, tol: float = DEFAULT_TOL, min_volume: float = 1,
                 first_listed: str | None = None, errors: list | None = None, hist=None):
        if hist is None:
            from .sources import brapi_options_hist as hist
        self.hist = hist
        self.u = underlying.upper()
        self.adj_at, self.raw_at = adj_at, raw_at
        self.budget = budget
        self.tol, self.min_volume = tol, min_volume
        self.first_listed = first_listed
        self.errors = errors if errors is not None else []
        self.ratio = 1.0
        self.reasons: dict[str, int] = {}
        self.dead = None  # set when the budget/token is gone: no further requests this run

    def _miss(self, leg: dict, reason: str) -> dict:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1
        leg["reason"] = reason
        return leg

    def _history(self, s: dict, on: str, exp: str) -> dict | None:
        try:
            return self.hist.series_history(s["symbol"], exp, on, exp, strike=s.get("strike"), budget=self.budget)
        except self.hist.BudgetExceeded as e:
            self.dead = str(e)
        except (SourceError, LookupError) as e:
            self.errors.append(f"{s['symbol']}: {e}")
        return None

    def _rescale(self, series: list[dict], on: str, exp: str, raw: float) -> None:
        """When the session's liquid strikes sit far from the stored close (a split or bonus issue after
        the date: stored closes are split-adjusted, listed strikes are not), read the nominal spot from
        the most traded series' history and re-anchor `ratio` before picking anything."""
        liquid = [s for s in series if s.get("strike") and liquid_price(s, on, self.min_volume)[0] is not None]
        if not liquid:
            return
        ks = sorted(s["strike"] for s in liquid)
        if 0.6 < ks[len(ks) // 2] / (raw * self.ratio) < 1.6:
            return
        h = self._history(max(liquid, key=lambda s: s.get("volume") or 0), on, exp)
        und = next((b.get("underlying_price") for b in (h or {}).get("bars") or []
                    if b.get("date") == on and b.get("underlying_price")), None)
        if und:
            self.ratio = und / raw

    def resolve(self, on: str, S: float, legs: list[dict], expiry: date, T: float, r: float, sigma: float) -> list[dict]:
        exp = expiry.isoformat()
        if self.dead:
            return [self._miss(leg, "orçamento/token") for leg in legs]
        if self.first_listed and exp < self.first_listed:
            return [self._miss(leg, "antes do arquivo brapi") for leg in legs]
        raw = self.raw_at(on)
        if not raw:
            return [self._miss(leg, "sem preço nominal") for leg in legs]
        try:
            ch = self.hist.chain(self.u, exp, on, budget=self.budget)
        except self.hist.BudgetExceeded as e:
            self.dead = str(e)
            self.errors.append(str(e))
            return [self._miss(leg, "orçamento/token") for leg in legs]
        except LookupError as e:  # TokenMissing
            self.dead = str(e)
            self.errors.append(str(e))
            return [self._miss(leg, "orçamento/token") for leg in legs]
        except SourceError as e:
            self.errors.append(f"cadeia {exp} em {on}: {e}")
            return [self._miss(leg, "cadeia indisponível") for leg in legs]
        series = ch.get("series") or []
        if not series:
            return [self._miss(leg, "cadeia vazia") for leg in legs]
        self._rescale(series, on, exp, raw)
        out = []
        pinned = None  # straddle: the put follows the call's listed strike when it can
        for leg in legs:
            spot_nom = raw * self.ratio
            f = S / spot_nom
            target = (pinned if pinned is not None else leg["K"] / f)
            tol = 0.0005 if pinned is not None else self.tol
            pick = select_series(series, leg["kind"], target, spot_nom, on, tol=tol, min_volume=self.min_volume,
                                 delta=leg.get("delta_target") if pinned is None else None, T=T, r=r)
            if pick is None and pinned is not None:
                pick = select_series(series, leg["kind"], leg["K"] / f, spot_nom, on, tol=self.tol,
                                     min_volume=self.min_volume, T=T, r=r)
            if pick is None:
                out.append(self._miss(leg, "nada líquido perto do alvo"))
                continue
            h = None if self.dead else self._history(pick, on, exp)
            bars = (h or {}).get("bars") or []
            und = next((b.get("underlying_price") for b in bars if b.get("date") == on and b.get("underlying_price")), None)
            if und and abs(und / spot_nom - 1) > 0.03:  # stored closes are split-adjusted: re-anchor and re-pick
                self.ratio = und / raw
                spot_nom, f = und, S / und
                again = select_series(series, leg["kind"], (pinned if pinned is not None else leg["K"] / f), spot_nom, on,
                                      tol=self.tol, min_volume=self.min_volume, delta=leg.get("delta_target"), T=T, r=r)
                if again is None:
                    out.append(self._miss(leg, "nada líquido perto do alvo"))
                    continue
                if again["symbol"] != pick["symbol"] or again.get("strike") != pick.get("strike"):
                    pick = again
                    h = None if self.dead else self._history(pick, on, exp)
                    bars = (h or {}).get("bars") or []
            elif und:
                spot_nom, f = und, S / und
            marks = {}
            for b in bars:
                if b.get("date") and on < b["date"] <= exp and b.get("close"):
                    sa = self.adj_at(b["date"])
                    fb = sa / b["underlying_price"] if sa and b.get("underlying_price") else f
                    marks[b["date"]] = b["close"] * fb
            hs = execution_cost(pick, on, sell=leg.get("qty", 0) < 0)
            hs = hs * f if hs is not None else None
            K = pick["strike"] * f
            entry = pick["price"] * f
            iv, _ = options.implied_vol(entry, S, K, T, r, leg["kind"]) if T > 0 else (None, None)
            leg.update(K=K, entry=entry, src="market", symbol=pick["symbol"], strike_nominal=pick["strike"],
                       price_nominal=pick["price"], spot_nominal=spot_nom, volume=pick.get("volume"),
                       trades=pick.get("trades"), half_spread=hs, iv_entry=iv, iv=iv, delta=pick.get("delta"),
                       marks=marks, basis=pick.get("basis"))
            if leg["kind"] == "call" and len(legs) == 2:
                pinned = pick["strike"]
            out.append(leg)
        return out


# ------------------------------------------------------------------ run

def run(ticker: str, strategy: str = "covered_call", period: str = "5Y", otm: float | None = None, vol: str = "hv",
        window: int = 21, volmult: float = 1.0, voladd: float = 0.0, cost_bps: float = 10.0, r_override=None,
        mode: str = "model", delta: float | None = None, tol: float = DEFAULT_TOL, min_volume: float = 1,
        max_requests: int | None = DEFAULT_MAX_REQUESTS, fees: str | None = None) -> dict:
    from . import stats_api
    t = ticker.upper()
    strategy = strategy.lower()
    mode = (mode or "model").lower()
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy ∈ {list(STRATEGIES)}")
    if period not in PERIODS:
        raise ValueError(f"period ∈ {list(PERIODS)}")
    if mode not in MODES:
        raise ValueError(f"mode ∈ {list(MODES)}")
    route = markets.route(t)
    if route is not None and route.market != "US":
        raise LookupError("OBT: ações/ETFs da B3 e dos EUA / OBT: B3 and US stocks/ETFs only")
    market = "US" if route is not None else "BR"
    if mode == "market" and market == "US":
        raise LookupError("OBT modo mercado: só opções da B3 (brapi Pro); nos EUA use o modo modelo / OBT market mode: only B3 options (brapi Pro); for the US use model mode")
    fees = (fees or ("b3" if market == "BR" else "bps")).lower()
    if fees not in ("b3", "bps"):
        raise ValueError("fees ∈ b3, bps")
    if delta is not None and not 0 < abs(delta) < 1:
        raise ValueError("delta entre 0 e 1 (ex.: 0.30) / delta between 0 and 1 (e.g. 0.30)")
    otm = DEFAULT_OTM[strategy] if otm is None else otm
    window = max(5, min(int(window), 252))
    errors: list[str] = []
    c, price_src = stats_api.closes(t)
    pts = sorted((d, v) for d, v in c.items() if v and v > 0)
    pts = [p for p in pts if p[0] < date.today().isoformat()]  # drop today's live/intraday bar: closes only
    years = PERIODS[period]
    cut = (date.today() - timedelta(days=int(365.25 * years))).isoformat()
    first = next((i for i, p in enumerate(pts) if p[0] >= cut), None)
    if first is None or len(pts) - first < 40:
        raise LookupError(f"{t}: histórico de preços insuficiente para o período {period} / {t}: insufficient price history for period {period}")
    start = max(first, window)  # need `window` sessions before the start for realised vol
    if len(pts) - start < 40:
        raise LookupError(f"{t}: histórico insuficiente para vol realizada de {window} pregões + período / {t}: insufficient history for {window}-session realized vol + period")
    dates = [p[0] for p in pts]
    closes = [p[1] for p in pts]
    if r_override not in (None, ""):
        fixed = options._parse_rate(r_override)
        rate_at, rate_src = (lambda iso: fixed), "informada (r=)"
    elif config.MODE == "fixtures":
        rate_at, rate_src = (lambda iso: options.FIXTURE_RATE), "FIXTURE (10% a.a.)"
    else:
        rpts, rate_src = rate_points(market, years, errors)
        if not rpts:
            raise LookupError("taxa livre de risco indisponível; informe r= (ex.: r=0.1065) / risk-free rate unavailable; provide r= (e.g. r=0.1065)")
        rate_at = step_lookup(rpts)
    hv = [realised_at(closes, i, window) for i in range(len(closes))]
    fallback = [0]
    ivsrc = None
    if vol == "iv":
        ivp, ivsrc = iv_points(t, errors)
        iv_at = step_lookup(ivp, 7) if ivp else (lambda iso: None)

        def sigma_at(i):
            x = iv_at(dates[i])
            if x is None:
                fallback[0] += 1
                return (hv[i] or MIN_SIGMA) * volmult + voladd
            return x
    elif vol == "hv":
        sigma_at = lambda i: (hv[i] or MIN_SIGMA) * volmult + voladd  # noqa: E731
    else:
        raise ValueError("vol ∈ hv, iv")
    fee_model = B3_FEES if fees == "b3" else None
    pricer, budget, expiry_fn, model_cmp = None, None, None, None
    if mode == "market":
        from .sources import brapi_options_hist as hist
        budget = hist.Budget(max_requests)
        listed: list[str] = []
        try:
            listed = hist.expirations(t, budget)
        except (SourceError, LookupError) as e:
            errors.append(f"vencimentos listados: {e}")
        if listed:
            expiry_fn = listed_calendar(listed)
        raw: dict[str, float] = {}
        try:
            raw = nominal_closes(t)
        except Exception as e:  # noqa: BLE001 — without nominal closes every leg falls back to the model
            errors.append(f"preços nominais: {e}")
        adj = dict(pts)
        pricer = MarketPricer(t, adj.get, raw.get, budget=budget, tol=tol, min_volume=min_volume,
                              first_listed=listed[0] if listed else None, errors=errors)
    sim = simulate(dates, closes, strategy, otm=otm, sigma_at=sigma_at, rate_at=rate_at, market=market,
                   cost_bps=cost_bps, start=start, pricer=pricer, fees=fee_model, expiry_fn=expiry_fn, delta=delta)
    if mode == "market":  # the same back-test fully model-priced, for the side-by-side
        m = simulate(dates, closes, strategy, otm=otm, sigma_at=sigma_at, rate_at=rate_at, market=market,
                     cost_bps=cost_bps, start=start, fees=fee_model, expiry_fn=expiry_fn, delta=delta)
        model_cmp = {"strategy": stats(m["nav"], m["dates"], m["cash"]), "nav": m["nav"],
                     "costs_pct": m["pricing"]["costs_pct"]}
    done = [x for x in sim["rolls"] if not x.get("open")]
    sstats = {"strategy": stats(sim["nav"], sim["dates"], sim["cash"]), "bench": stats(sim["bench"], sim["dates"], sim["cash"]),
              "cash": stats(sim["cash"], sim["dates"])}
    sstats["rolls"] = {
        "n": len(done), "itm": sum(1 for x in done if x["itm"]) / len(done) if done else None,
        "win": sum(1 for x in done if (x["ret"] or 0) > 0) / len(done) if done else None,
        "avg_premium_pct": sum(x["premium_pct"] or 0 for x in done) / len(done) if done else None,
        "avg_ret": sum(x["ret"] or 0 for x in done) / len(done) if done else None,
        "best": max((x["ret"] for x in done if x["ret"] is not None), default=None),
        "worst": min((x["ret"] for x in done if x["ret"] is not None), default=None),
        "avg_sigma": sum(x["sigma"] for x in done) / len(done) if done else None,
    }
    label_pt, label_en = STRATEGIES[strategy]
    pricing = {**sim["pricing"], "mode": mode,
               "requests": budget.as_dict() if budget else None,
               "fallback_reasons": pricer.reasons if pricer else {}}
    model_used = mode == "model" or (pricing["legs_model"] or 0) > 0
    vol_desc = (ivsrc or "—") if vol == "iv" else f"realizada {window} pregões × {volmult:g} + {voladd * 100:g} p.p."
    if mode == "market":
        source = f"brapi Pro (cadeias e séries históricas de opções da B3) · preços {price_src}"
    else:
        source = f"modelo Black-Scholes (options.py) · preços {price_src}"
    notes = []
    if mode == "market":
        ms = pricing["market_share"]
        notes.append(
            f"PREÇOS DE MERCADO: {ms * 100:.0f}% das pernas abertas ao fechamento negociado da série listada (brapi Pro, "
            f"cadeia do pregão da rolagem; série líquida mais próxima do alvo, strike até {tol * 100:g}% do à vista do alvo"
            + (f", |delta| alvo {abs(delta):g}" if delta else "") + "); marcação diária pelo fechamento da própria série e, "
            "sem negócio no dia, Black-Scholes na IV do último negócio. Saída = liquidação no vencimento (exercício pelo "
            "valor intrínseco)." if ms is not None else "PREÇOS DE MERCADO: nenhuma rolagem.")
        if model_used:
            notes.append(f"MODELO onde faltou dado de mercado ({pricing['legs_model']} pernas): Black-Scholes europeu com "
                         f"σ = {vol_desc}. Motivos: " + (", ".join(f"{k} ({v})" for k, v in pricing["fallback_reasons"].items()) or "—") + ".")
    else:
        notes.append("PRECIFICADO POR MODELO: cada prêmio é Black-Scholes europeu com T = pregões/252, r da série livre de "
                     "risco e uma única volatilidade para todos os strikes (sem smile/skew, sem bid/ask)"
                     + (" — use o modo mercado para prêmios reais da B3 (brapi Pro)." if market == "BR" else "."))
    notes.append("Preços ajustados por proventos (dividendos reinvestidos): equivale a opções protegidas contra dividendos "
                 "(a B3 ajusta os strikes; nos EUA, não); prêmios e strikes de mercado entram na mesma escala pela razão "
                 "ajustado/nominal do à vista em cada pregão.")
    if fees == "b3":
        notes.append(f"Custos B3 (pessoa física): {B3_OPT_FEE * 100:.4f}% do prêmio por negociação de opção, custo de execução "
                     "pelo livro de fechamento (venda: fechamento − bid; compra: ask − fechamento; no máximo meio spread; "
                     f"sem livro: {DEFAULT_HALF_SPREAD * 100:g}% do prêmio), exercício "
                     f"{B3_EXERCISE_FEE * 100:.4f}% do strike + {cost_bps:g} bps para recompor a ação; {cost_bps:g} bps "
                     "por compra/venda de ação. Sem corretagem.")
    else:
        notes.append(f"Custos: {cost_bps:g} bps do nocional por negociação de opção e de ação.")
    notes.append("Vencimentos liquidados pelo valor intrínseco em dinheiro; nas estratégias com ação, a posição volta a "
                 "100% do patrimônio a cada rolagem (como exercício + recompra), sem alavancagem.")
    notes.append("Calendário: vencimentos listados na B3 (3ª segunda-feira até abr/2021, 3ª sexta-feira depois)."
                 if expiry_fn else "Calendário: 3ª sexta-feira (B3: dia útil anterior em feriado; EUA: feriados ignorados).")
    return {
        "ticker": t, "market": market, "strategy": strategy, "label": label_pt, "label_en": label_en, "mode": mode,
        "params": {"period": period, "otm": otm, "vol": vol, "window": window, "volmult": volmult, "voladd": voladd,
                   "cost_bps": cost_bps, "r": r_override, "mode": mode, "delta": delta, "tol": tol,
                   "min_volume": min_volume, "max_requests": max_requests, "fees": fees},
        **{k: sim[k] for k in ("dates", "nav", "bench", "cash", "sigma")}, "rolls": sim["rolls"], "stats": sstats,
        "pricing": pricing, "model_compare": model_cmp,
        "vol_source": vol_desc, "iv_fallback_days": fallback[0] if vol == "iv" else None, "rate_source": rate_src,
        "price_source": price_src, "source": source, "ingested_at": now_iso(), "errors": errors[:20],
        "model_priced": model_used, "notes": notes,
    }


def h_obt(q, ticker):
    """q: strategy=covered_call|protective_put|short_put|straddle, period=1Y..MAX, otm=0.05, vol=hv|iv,
    window=21, volmult=1, voladd=0 (decimal, 0.02 = +2 vol pts), cost_bps=10, r= (annual),
    mode=model|market (market: real B3 premiums from brapi Pro), delta= (|delta| target instead of otm),
    tol=0.03 (strike distance from the target, fraction of spot), min_volume=1, max_requests=500, fees=b3|bps."""
    if config.MODE == "fixtures" and ticker.upper() != "DEMO3":
        raise LookupError("modo fixtures: OBT só para DEMO3 / fixtures mode: OBT only for DEMO3")
    f = lambda k, d: float(q[k]) if q.get(k) not in (None, "") else d  # noqa: E731
    otm = q.get("otm")
    mr = q.get("max_requests")
    return run(ticker, (q.get("strategy") or "covered_call"), (q.get("period") or "5Y").upper(),
               float(otm) if otm not in (None, "") else None, (q.get("vol") or "hv").lower(), int(f("window", 21)),
               f("volmult", 1.0), f("voladd", 0.0), f("cost_bps", 10.0), q.get("r"),
               mode=(q.get("mode") or "model").lower(), delta=f("delta", None), tol=f("tol", DEFAULT_TOL),
               min_volume=f("min_volume", 1), max_requests=int(mr) if mr not in (None, "") else DEFAULT_MAX_REQUESTS,
               fees=q.get("fees") or None)


ROUTES_GET = [(r"^/api/obt/([A-Za-z0-9.\-]+)$", h_obt)]
