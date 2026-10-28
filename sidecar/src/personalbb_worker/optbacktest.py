"""OBT: model-priced back-test of simple option strategies rolled monthly (OVME-style).

There are no free historical option quotes, so every option here is PRICED BY THE MODEL:
European Black-Scholes from options.py (bs_price), T = sessions to expiry / 252, r from the
local risk-free series, sigma from a volatility input:
  * hv  — realised vol of the underlying over the last N sessions (default 21), times
          `volmult` plus `voladd` vol points (a crude implied-over-realised premium);
  * iv  — an implied-vol history where one exists (Cboe VIX-family index mapped to the
          security, or the B3 ATM IV snapshots of ivhist.py), forward-filled up to 7 days;
          sessions without it fall back to hv and are counted in the result.
Strategies (NAV starts at 100; stock legs are reset to the whole NAV at every roll, as if
called away / put and bought back, so option losses never become leverage):
  covered_call   long the underlying, short 1 call per share, strike = spot × (1 + otm)
  protective_put long the underlying + 1 put per share (bought together with the NAV),
                 strike = spot × (1 − otm)
  short_put      cash-secured: sells NAV/K puts at strike spot × (1 − otm); cash earns r
  straddle       long ATM call + put on NAV/spot units, funded from cash that earns r
Rolls: monthly expiries — B3 third-Friday rule with B3 holidays (options.b3_expiry) or the US
third Friday — opened at the expiry close for the next month (the first one needs 5+ DU).
Expiring options settle at intrinsic value in cash (a covered call keeps its shares).
Costs: `cost_bps` of the underlying notional per option trade and per stock purchase/sale. Prices are adjusted closes (dividends reinvested), i.e. options are treated
as dividend-protected — B3 adjusts listed strikes for cash dividends; US options do not.
Ignored: bid/ask, early exercise, skew/smile (one sigma for every strike), margin.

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
MIN_SIGMA = 0.05
MIN_DU = 5
DAYS = 252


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


def next_expiry(d: date, expiry, sessions, min_du: int = MIN_DU) -> date:
    y, m = d.year, d.month
    for _ in range(36):
        e = expiry(y, m)
        if e > d and sessions(d, e) >= min_du:
            return e
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    raise ValueError("sem vencimento mensal à frente")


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
                errors.append(f"{ticker}: sem índice de IV mapeado; usando volatilidade realizada")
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


# ------------------------------------------------------------------ engine (pure)

def legs_for(strategy: str, S: float, nav: float, otm: float, put_premium: float = 0.0) -> tuple[float, list[dict]]:
    """(shares to hold, option legs) for a roll opened at spot S with portfolio value nav.

    Stock strategies are reset to fully invested at every roll (as if called away / put and
    bought back), so cumulative option losses never turn into leverage."""
    if strategy == "covered_call":
        n = nav / S
        return n, [{"kind": "call", "K": S * (1 + otm), "qty": -n}]
    if strategy == "protective_put":
        n = nav / (S + put_premium)  # shares + their puts cost exactly the NAV
        return n, [{"kind": "put", "K": S * (1 - otm), "qty": n}]
    if strategy == "short_put":
        K = S * (1 - otm)
        return 0.0, [{"kind": "put", "K": K, "qty": -nav / K}]
    if strategy == "straddle":
        n = nav / S
        K = S * (1 + otm)
        return 0.0, [{"kind": "call", "K": K, "qty": n}, {"kind": "put", "K": K, "qty": n}]
    raise ValueError(f"strategy ∈ {list(STRATEGIES)}")


def simulate(dates: list[str], closes: list[float], strategy: str, *, otm: float, sigma_at, rate_at,
             market: str = "BR", cost_bps: float = 10.0, start: int = 0) -> dict:
    """Daily NAV of the strategy from dates[start]. sigma_at(i) -> annual vol; rate_at(iso) -> annual rate."""
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy ∈ {list(STRATEGIES)}")
    expiry_fn, sessions = make_calendar(market)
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

    def leg_value(leg, S, d: date, sigma, r):
        du = sessions(d, leg["expiry"])
        return options.bs_price(S, leg["K"], du / DAYS, r, sigma, leg["kind"])

    def open_roll(i: int, d: date, nav: float, sigma: float, r: float):
        nonlocal cash, legs, cur, shares
        S = closes[i]
        e = next_expiry(d, expiry_fn, sessions)
        T = sessions(d, e) / DAYS
        pp = options.bs_price(S, S * (1 - otm), T, r, sigma, "put") if strategy == "protective_put" else 0.0
        new_shares, legs = legs_for(strategy, S, nav, otm, pp)
        if abs(new_shares - shares) > 1e-12:  # stock bought/sold at this close
            cash += (shares - new_shares) * S - abs(new_shares - shares) * S * cost
            shares = new_shares
        prem = 0.0
        for leg in legs:
            leg["expiry"] = e
            p = options.bs_price(S, leg["K"], T, r, sigma, leg["kind"])
            leg["entry"] = p
            cash -= leg["qty"] * p + abs(leg["qty"]) * S * cost
            prem += leg["qty"] * p
        cur = {"start": dates[i], "expiry": e.isoformat(), "spot": S, "strikes": [leg["K"] for leg in legs],
               "sigma": sigma, "rate": rate_at(dates[i]), "du": sessions(d, e), "premium": -prem,
               "premium_pct": -prem / nav if nav else None, "nav_start": nav,
               "qty": legs[0]["qty"] if legs else 0}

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
        nav = shares * S + cash + sum(leg["qty"] * leg_value(leg, S, d, sigma, r) for leg in legs)
        out_nav.append(nav / nav0 * 100)
        out_bench.append(S / S0 * 100)
        out_cash.append(cash_idx * 100)
        out_sigma.append(sigma)
        prev_d = d
    if cur:  # open roll at the end: marked to model
        cur.update(end=None, spot_end=closes[-1], payoff=None, nav_end=out_nav[-1] / 100 * nav0, ret=None,
                   underlying_ret=closes[-1] / cur["spot"] - 1, itm=None, option_pnl=None, open=True)
        rolls.append(cur)
    return {"dates": dates[start:], "nav": out_nav, "bench": out_bench, "cash": out_cash, "sigma": out_sigma,
            "rolls": rolls}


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


# ------------------------------------------------------------------ run

def run(ticker: str, strategy: str = "covered_call", period: str = "5Y", otm: float | None = None, vol: str = "hv",
        window: int = 21, volmult: float = 1.0, voladd: float = 0.0, cost_bps: float = 10.0, r_override=None) -> dict:
    from . import stats_api
    t = ticker.upper()
    strategy = strategy.lower()
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy ∈ {list(STRATEGIES)}")
    if period not in PERIODS:
        raise ValueError(f"period ∈ {list(PERIODS)}")
    route = markets.route(t)
    if route is not None and route.market != "US":
        raise LookupError("OBT: ações/ETFs da B3 e dos EUA")
    market = "US" if route is not None else "BR"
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
        raise LookupError(f"{t}: histórico de preços insuficiente para o período {period}")
    start = max(first, window)  # need `window` sessions before the start for realised vol
    if len(pts) - start < 40:
        raise LookupError(f"{t}: histórico insuficiente para vol realizada de {window} pregões + período")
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
            raise LookupError("taxa livre de risco indisponível; informe r= (ex.: r=0.1065)")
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
    sim = simulate(dates, closes, strategy, otm=otm, sigma_at=sigma_at, rate_at=rate_at, market=market,
                   cost_bps=cost_bps, start=start)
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
    return {
        "ticker": t, "market": market, "strategy": strategy, "label": label_pt, "label_en": label_en,
        "params": {"period": period, "otm": otm, "vol": vol, "window": window, "volmult": volmult, "voladd": voladd,
                   "cost_bps": cost_bps, "r": r_override},
        **{k: sim[k] for k in ("dates", "nav", "bench", "cash", "sigma")}, "rolls": sim["rolls"], "stats": sstats,
        "vol_source": (ivsrc or "—") if vol == "iv" else f"realizada {window} pregões × {volmult:g} + {voladd * 100:g} p.p.",
        "iv_fallback_days": fallback[0] if vol == "iv" else None, "rate_source": rate_src, "price_source": price_src,
        "source": f"modelo Black-Scholes (options.py) · preços {price_src}", "ingested_at": now_iso(),
        "errors": errors, "model_priced": True,
        "notes": [
            "PRECIFICADO POR MODELO: não há cotações históricas gratuitas de opções; cada prêmio é Black-Scholes "
            "europeu com T = pregões/252, r da série livre de risco e uma única volatilidade para todos os strikes "
            "(sem smile/skew, sem bid/ask).",
            "Preços ajustados por proventos (dividendos reinvestidos): equivale a opções protegidas contra dividendos "
            "(a B3 ajusta os strikes; nos EUA, não).",
            f"Custos: {cost_bps:g} bps do nocional por negociação de opção e de ação. Vencimentos liquidados pelo "
            "valor intrínseco em dinheiro; nas estratégias com ação, a posição volta a 100% do patrimônio a cada "
            "rolagem (como exercício + recompra), sem alavancagem.",
            "Calendário: 3ª sexta-feira (B3: dia útil anterior em feriado; EUA: feriados ignorados).",
        ],
    }


def h_obt(q, ticker):
    """q: strategy=covered_call|protective_put|short_put|straddle, period=1Y..MAX, otm=0.05, vol=hv|iv,
    window=21, volmult=1, voladd=0 (decimal, 0.02 = +2 vol pts), cost_bps=10, r= (annual)."""
    if config.MODE == "fixtures" and ticker.upper() != "DEMO3":
        raise LookupError("modo fixtures: OBT só para DEMO3")
    f = lambda k, d: float(q[k]) if q.get(k) not in (None, "") else d  # noqa: E731
    otm = q.get("otm")
    return run(ticker, (q.get("strategy") or "covered_call"), (q.get("period") or "5Y").upper(),
               float(otm) if otm not in (None, "") else None, (q.get("vol") or "hv").lower(), int(f("window", 21)),
               f("volmult", 1.0), f("voladd", 0.0), f("cost_bps", 10.0), q.get("r"))


ROUTES_GET = [(r"^/api/obt/([A-Za-z0-9.\-]+)$", h_obt)]
