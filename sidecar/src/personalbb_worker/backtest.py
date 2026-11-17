"""Back-tester (BTST): a periodically rebalanced long-only portfolio with transaction costs, against the Ibovespa
or the CDI.

Target weights at each rebalance:
  - fixed: USER (typed weights), EW (equal weight), CURRENT (today's LEDGER weights — hindsight: today's choice
    applied to the past);
  - optimised: MINVAR, MAXSHARPE, RP (the PORTOPT solvers) recomputed at every rebalance from the `lookback` daily
    total returns that end on the session BEFORE the rebalance day — no look-ahead;
  - screen (DY, MOM, VALUE, EP): top N of a stock universe, equal weight, ranked on information dated on or before
    the session before the rebalance day: DY = cash proceeds with ex date in the last 365 days ÷ that close (brapi
    proceeds and closes, both in current-share units); MOM = total return from 12 months to 1 month back; VALUE = book
    equity attributable to the parent ÷ point-in-time market cap (B/P); EP = trailing-twelve-month net income
    attributable to the parent ÷ market cap (E/P) — CVM DFP/ITR figures received (DT_RECEB) on or before that
    session, share counts from the CVM composição do capital / FRE (pitshares); negative book or income excluded.
    Universe (umode): TODAY = today's most liquid stocks (look-ahead in the list); PIT = at each rebalance the
    companies listed on that date per CVM (delisted ones included) ranked by their traded value over the previous
    92 days, top `universe` — prices from brapi for today's listings and imported COTAHIST for the rest (price only).
An asset enters only once it has a price (and, for optimised methods, floor(0.8 × lookback × 252/365) of its own
sessions in [rebalance day − lookback, rebalance day) — see docs/backtest-eligibility.md); eligibility is checked on
rebalance days only; weights are renormalised over the eligible assets.
Flat assets: an eligible asset whose SAMPLE variance in the window (before any LW shrinkage) is zero, non-finite or
below FLAT_VAR × the median of the eligible set is a stale/suspended price; it is left out of that rebalance's solver
input (row["dropped"], counted in the notes) — otherwise MINVAR and RP pile into it.
Optimiser fallback: when a rebalance has no optimised answer — fewer than MIN_COMMON common returns, every asset flat,
MAXSHARPE with no attainable return above the CDI of the window (Sharpe ≤ 0 everywhere: undefined), or the solver
raising ArithmeticError (no convergence) — the target is equal weight of that rebalance's (non-flat) eligible set
(data before the rebalance only, always within the weight bounds). Each such rebalance carries row["fallback"] = reason,
the notes count them by reason, metrics.fallback_share is their share and above FALLBACK_BIAS a bias line says the
result mixes the method with EW. Previous weights (path-dependent, hides the failure), min-variance (can fail the same
way) and cash (market timing the strategy never asked for) were rejected — see docs/backtest-eligibility.md.

Simulation (daily, close to close): holdings are units of each asset's total-return index, so proceeds are
reinvested in the same asset. On a rebalance day the portfolio trades at the close to the target weights; cost =
bps × traded notional (buys + sells), paid out of the portfolio (post-cost value solved by fixed point). The initial
purchase is a trade too. A missing close is carried forward. Calendar = union of the assets' trading days.
Rebalance days: the start, then the last session of every month (M), quarter (Q) or year (A).
Metrics: CAGR, annualised vol (√252), Sharpe = mean daily excess return over the CDI × 252 ÷ vol, max drawdown,
one-way turnover (½ Σ|Δw| including cash) per year excluding the initial purchase, costs paid, calendar-year returns.
Biases and simplifications: survivorship (today's listings only, unless umode=PIT with imported COTAHIST — names that
went bankrupt, were taken over or delisted are otherwise missing, which flatters results; a delisted holding is carried
at its last close until the next rebalance), hindsight in the choice of tickers, no taxes (IR 15%/20% on gains, 15% on
JCP), long-only without borrow, no liquidity limits or market impact beyond the flat bps.
"""

import math
import statistics
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

from . import native, optimiser
from .optimiser import parse_pct, parse_tickers

PERIODS = {"3Y": 3, "5Y": 5, "10Y": 10, "15Y": 15, "MAX": 30}
REBAL = {"M": "mensal", "Q": "trimestral", "A": "anual"}
FIXED = ("USER", "EW", "CURRENT")
OPTIMISED = ("MINVAR", "MAXSHARPE", "RP")
SCREENS = ("DY", "MOM", "VALUE", "EP")
FUNDAMENTAL = ("VALUE", "EP")
UMODES = ("TODAY", "PIT")
POOL = 300
LOOKBACK = {"6M": 182, "1Y": 365, "2Y": 730, "3Y": 1095}
MAX_FIXED, MAX_OPT = 40, 20
MIN_COMMON = 60          # common daily returns needed to optimise at a rebalance (else equal weight)
# Rebalances where the optimiser has no answer hold equal weights of the eligible set (reason in row["fallback"]).
FB_FEW_COMMON = "poucos pregões em comum (pesos iguais)"
FB_DEGENERATE = "nenhum ativo com variância na janela (pesos iguais)"
# An asset whose SAMPLE variance in the window is below FLAT_VAR × the median of the eligible set (vol below 1% of the
# median vol; zero or non-finite always) is a stale/suspended price, not a near-riskless asset: MINVAR/RP would pile
# into it (LW shrinkage hides an exact zero). It is left out of that rebalance's solver input (row["dropped"]).
FLAT_VAR = 1e-4
FALLBACK_BIAS = 0.25     # share of fallback rebalances above which the method label gets a bias line
FB_NO_EXCESS = "nenhuma carteira possível rende acima do CDI na janela — máximo Sharpe indefinido (pesos iguais)"
FB_SOLVER = "otimizador falhou"
B3_FEES_BPS = 3.0        # B3 emolumentos 0,005% + liquidação 0,025% (pessoa física, ações à vista)


# ---------------------------------------------------------------- pure engine
# Rust twins (sidecar/native/src/backtest.rs, via native.py): the public functions below call the kernel when the
# extension is built; a kernel returns None when it declines the input (ints where Python's results or types could
# differ, non-ASCII dates, inputs on which Python raises) and the reference implementation (the _-prefixed function, or
# the body itself) runs. Each reference says "change both together": test_native_backtest checks native ==
# python_only() exactly.

def _nat(name: str, *args):
    """The named Rust twin's result, or None (extension not built or built without this module's kernels, or the
    kernel declined: run the Python reference)."""
    fn = getattr(native.module(), name, None)
    return None if fn is None else fn(*args)


def period_key(d: str, rebal: str) -> str:
    """Twin: backtest_period_key (exported, not routed: a single key costs less in Python than the FFI call)."""
    if rebal == "M":
        return d[:7]
    if rebal == "Q":
        return f"{d[:4]}Q{(int(d[5:7]) - 1) // 3}"
    return d[:4]


def schedule(dates: list[str], i0: int, rebal: str) -> list[int]:
    """Rebalance indices: i0, then the last session of each period after it (never the final session alone)."""
    ok = type(i0) is int and 0 <= i0 < 1 << 62 and isinstance(rebal, str)
    out = _nat("backtest_schedule", dates, i0, rebal) if ok else None
    return out if out is not None else _schedule(dates, i0, rebal)


def _schedule(dates: list[str], i0: int, rebal: str) -> list[int]:
    """Reference implementation of the Rust twin backtest_schedule (sidecar/native/src/backtest.rs): change both
    together."""
    out = [i0]
    for i in range(i0 + 1, len(dates) - 1):
        if period_key(dates[i], rebal) != period_key(dates[i + 1], rebal):
            out.append(i)
    return out


def on_calendar(dates: list[str], obs_dates: list[str], values: list[float]) -> list[float | None]:
    """Values carried forward onto the calendar (None before the first observation)."""
    out = _nat("backtest_on_calendar", dates, obs_dates, values)
    return out if out is not None else _on_calendar(dates, obs_dates, values)


def _on_calendar(dates: list[str], obs_dates: list[str], values: list[float]) -> list[float | None]:
    """Reference implementation of the Rust twin backtest_on_calendar (sidecar/native/src/backtest.rs): change both
    together."""
    out, j = [], -1
    for d in dates:
        while j + 1 < len(obs_dates) and obs_dates[j + 1] <= d:
            j += 1
        out.append(values[j] if j >= 0 else None)
    return out


def trade(value: float, current: dict[str, float], target: dict[str, float], bps: float) -> tuple[float, float]:
    """(post-cost value, traded notional) when moving holdings worth `current` (by asset, plus implicit cash) to
    `target` weights of the post-cost value; cost = bps/10⁴ × traded, paid out of the portfolio.

    Reference implementation of the Rust twin backtest_trade (exported, not routed: simulate() runs the whole loop in
    Rust); change both together."""
    c = bps / 1e4
    post = value
    names = set(current) | set(target)
    traded = 0.0
    for _ in range(50):
        traded = sum(abs(target.get(t, 0.0) * post - current.get(t, 0.0)) for t in names)
        nxt = value - c * traded
        if abs(nxt - post) <= 1e-12 * max(1.0, value):
            post = nxt
            break
        post = nxt
    return post, traded


def simulate(dates: list[str], px: dict[str, list[float | None]], targets: dict[int, dict[str, float]],
             bps: float, capital: float) -> dict:
    """Daily values from the first rebalance; targets: {calendar index: {asset: weight}} (weights may sum < 1: cash)."""
    # the Rust loop, unless trade() was replaced (a test spying on it must see the Python loop)
    out = _nat("backtest_simulate", dates, px, targets, bps, capital) if trade is _TRADE else None
    return out if out is not None else _simulate(dates, px, targets, bps, capital)


_TRADE = trade


def _simulate(dates: list[str], px: dict[str, list[float | None]], targets: dict[int, dict[str, float]],
              bps: float, capital: float) -> dict:
    """Reference implementation of the Rust twin backtest_simulate (sidecar/native/src/backtest.rs): change both
    together (test_native_backtest)."""
    first = min(targets)
    units: dict[str, float] = {}
    cash = capital
    values, log = [], []
    for i in range(first, len(dates)):
        if i in targets:
            hold = {t: u * px[t][i] for t, u in units.items()}
            value = cash + sum(hold.values())
            tgt = {t: w for t, w in targets[i].items() if w > 0 and px[t][i]}
            s = sum(tgt.values())
            if s > 1 + 1e-9:
                tgt = {t: w / s for t, w in tgt.items()}
            post, traded = trade(value, hold, tgt, bps)
            w_old = {t: v / value for t, v in hold.items()} | {"_cash": cash / value}
            w_new = dict(tgt) | {"_cash": 1 - sum(tgt.values())}
            turnover = sum(abs(w_new.get(t, 0.0) - w_old.get(t, 0.0)) for t in set(w_old) | set(w_new)) / 2
            units = {t: w * post / px[t][i] for t, w in tgt.items()}
            cash = post * (1 - sum(tgt.values()))
            log.append({"date": dates[i], "index": i, "n": len(tgt), "turnover": turnover, "cost": value - post,
                        "traded": traded, "weights": tgt})
        values.append(cash + sum(u * px[t][i] for t, u in units.items()))
    return {"dates": dates[first:], "values": values, "log": log}


def metrics(values: list[float], dates: list[str], rf_index: list[float]) -> dict:
    if native.module() is not None:
        try:
            days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
        except Exception:  # noqa: BLE001 — the reference below raises it, in its own order
            days = None
        out = _nat("backtest_metrics", values, rf_index, days) if type(days) is int else None
        if out is not None:
            return out
    return _metrics(values, dates, rf_index)


def _metrics(values: list[float], dates: list[str], rf_index: list[float]) -> dict:
    """Reference implementation of the Rust twin backtest_metrics (sidecar/native/src/backtest.rs), which receives the
    day count computed here: change both together (test_native_backtest)."""
    rets = [b / a - 1 for a, b in zip(values, values[1:]) if a]
    rf = [b / a - 1 for a, b in zip(rf_index, rf_index[1:])]
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    total = values[-1] / values[0] - 1
    cagr = (values[-1] / values[0]) ** (365.25 / days) - 1 if days >= 365 and values[-1] > 0 else None
    vol = None
    if len(rets) > 2:
        m = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1) * 252)
    ex = [r - f for r, f in zip(rets, rf)]
    sharpe = (sum(ex) / len(ex) * 252 / vol) if ex and vol else None
    peak, mdd, dd = -math.inf, 0.0, []
    for v in values:
        peak = max(peak, v)
        dd.append(v / peak - 1)
        mdd = min(mdd, dd[-1])
    return {"total": total, "cagr": cagr, "vol": vol, "sharpe": sharpe, "max_drawdown": mdd, "days": days}, dd


def yearly(dates: list[str], series: dict[str, list[float]]) -> list[dict]:
    """Calendar-year returns of each series (the first year measured from the start: partial)."""
    out = _nat("backtest_yearly", dates, series)
    return out if out is not None else _yearly(dates, series)


def _yearly(dates: list[str], series: dict[str, list[float]]) -> list[dict]:
    """Reference implementation of the Rust twin backtest_yearly (sidecar/native/src/backtest.rs): change both
    together."""
    ends: dict[str, int] = {}
    for i, d in enumerate(dates):
        ends[d[:4]] = i
    out, prev = [], 0
    years = sorted(ends)
    for k, y in enumerate(years):
        i = ends[y]
        partial = (k == 0 and dates[0][5:] > "01-10") or (k == len(years) - 1 and dates[-1][5:] < "12-20")
        row = {"year": int(y), "partial": partial}
        for name, s in series.items():
            row[name] = s[i] / s[prev] - 1 if s[prev] else None
        out.append(row)
        prev = i
    return out


# ---------------------------------------------------------------- target weights

def _window(obs_dates: list[str], obs: list[float], end_excl: str, since: str) -> dict[str, float]:
    """Twin: backtest_window (exported, not routed: bisect and dict(zip()) are C already, the FFI call costs more)."""
    a, b = bisect_left(obs_dates, since), bisect_left(obs_dates, end_excl)
    return dict(zip(obs_dates[a:b], obs[a:b]))


def _sample_var(c: list[float]) -> float:
    out = _nat("backtest_sample_var", c)
    return out if out is not None else _sample_var_py(c)


def _sample_var_py(c: list[float]) -> float:
    """Reference implementation of the Rust twin backtest_sample_var (sidecar/native/src/backtest.rs): change both
    together."""
    m = sum(c) / len(c)
    return sum((x - m) ** 2 for x in c) / (len(c) - 1)


def optimised_weights(method: str, data: dict[str, dict], names: list[str], day: str, lookback: int,
                      cdi: dict[str, float], max_w: float, min_w: float, cov: str,
                      info: dict | None = None) -> tuple[dict[str, float], str | None]:
    """Weights from the `lookback` days of total returns before `day` (exclusive). Returns (weights, fallback reason);
    info (optional, filled in): {"dropped": [tickers left out for a ~zero variance in the window]}."""
    info = {} if info is None else info
    info["dropped"] = []
    since = (date.fromisoformat(day) - timedelta(days=lookback)).isoformat()
    need = int(0.8 * lookback * 252 / 365)
    series = {}
    for t in names:
        s = _window(data[t]["dates"], data[t]["tr"], day, since)
        if len(s) >= need:
            series[t] = s
    if not series:
        return {}, "sem histórico suficiente"
    if len(series) == 1:
        return {next(iter(series)): 1.0}, None
    ds, rets = optimiser.align(series, since)
    names = list(series)
    if len(ds) < MIN_COMMON:
        return {t: 1 / len(names) for t in names}, FB_FEW_COMMON
    # Solver fallback (FB_*): equal weight of this rebalance's eligible set — see the module docstring.
    ew = {t: 1 / len(names) for t in names}
    var = {t: _sample_var(rets[t]) for t in names}       # SAMPLE, before any shrinkage
    finite = [v for v in var.values() if math.isfinite(v)]
    floor = FLAT_VAR * statistics.median(finite) if finite else 0.0
    info["dropped"] = [t for t in names if not (math.isfinite(var[t]) and var[t] > 0 and var[t] >= floor)]
    names = [t for t in names if t not in info["dropped"]]
    if not names:
        return ew, FB_DEGENERATE
    if len(names) == 1:
        return {names[0]: 1.0}, None
    ew = {t: 1 / len(names) for t in names}               # a solver failure below: equal weight without the flat ones
    cols = [rets[t] for t in names]
    mu, cv, _ = optimiser.estimate(cols, cov)
    n = len(names)
    lo, hi = optimiser.bounds(n, max(max_w, 1.0 / n), min(min_w, 1.0 / n))
    try:
        if method == "MINVAR":
            w = optimiser.min_variance(cv, lo, hi)
        elif method == "RP":
            w = optimiser.risk_parity(cv)
        else:
            r = [v for d, v in cdi.items() if since <= d < day]
            rf = sum(r) / len(r) * 252 if r else 0.0
            # Highest attainable return within the bounds ≤ rf: every portfolio has Sharpe ≤ 0 and "max Sharpe"
            # would reward volatility — undefined, not a solution.
            if optimiser.dot(mu, optimiser.max_return(mu, lo, hi)) <= rf:
                return ew, FB_NO_EXCESS
            w = optimiser.max_sharpe(mu, cv, rf, lo, hi, optimiser.frontier(mu, cv, lo, hi, 8))
    except ArithmeticError as e:
        if type(e) is not ArithmeticError:   # ZeroDivisionError / OverflowError are bugs here, not solver outcomes
            raise
        return ew, f"{FB_SOLVER}: {e} (pesos iguais)"
    return {t: x for t, x in zip(names, w) if x > 1e-9}, None


def screen_weights(kind: str, data: dict[str, dict], day: str, top: int, allowed: set[str] | None = None,
                   value_of=None) -> tuple[dict[str, float], list[dict]]:
    """Top-N equal weight on information dated before `day` (signal = the previous session's close). allowed: the
    universe on that date (None = every series); value_of(ticker, session) → B/P or E/P known on that session."""
    d0 = date.fromisoformat(day)
    year_ago = (d0 - timedelta(days=365)).isoformat()
    month_ago = (d0 - timedelta(days=30)).isoformat()
    stale = (d0 - timedelta(days=10)).isoformat()
    scored = []
    for t, s in data.items():
        if allowed is not None and t not in allowed:
            continue
        ds = s["dates"]
        j = bisect_left(ds, day) - 1                  # last session strictly before the rebalance day
        if j < 0 or ds[j] < stale or ds[0] > year_ago:
            continue                                   # no recent close, or less than a year of history
        if kind == "DY":
            cash = sum(a for d, a in s["divs"] if year_ago < d <= ds[j])
            score = cash / s["close"][j] if s["close"][j] else None
        elif kind == "MOM":
            a, b = bisect_right(ds, year_ago) - 1, bisect_right(ds, month_ago) - 1
            score = s["tr"][b] / s["tr"][a] - 1 if a >= 0 and b > a and s["tr"][a] else None
        else:
            score = value_of(t, ds[j]) if value_of else None
        if score is not None:
            scored.append({"ticker": t, "score": score})
    scored.sort(key=lambda r: -r["score"])
    pick = scored[:top]
    return {r["ticker"]: 1 / len(pick) for r in pick} if pick else {}, pick


def fundamental_scorer(kind: str, data: dict[str, dict], book, events: dict[str, list], traded=None):
    """value_of(ticker, session) for the VALUE (B/P) and EP (E/P) screens: CVM figures received on or before the
    session, market cap from the closes of that session; None when unknown, ≤ 0 or implausible (turnover check with
    the traded value of the 92 days to the session when `traded` is given)."""
    def value_of(t: str, day: str):
        cd = book.cd_of(t)
        if not cd:
            return None
        tv = None
        if traded is not None:
            tot, k, _ = traded.window(t, (date.fromisoformat(day) - timedelta(days=92)).isoformat(), day)
            tv = tot / k if k else None

        def price_of(x):
            s = data.get(x)
            if not s:
                return None
            k = bisect_right(s["dates"], day) - 1
            if k < 0 or s["dates"][k] < (date.fromisoformat(day) - timedelta(days=10)).isoformat():
                return None
            return s["close"][k], (s.get("events") if s.get("raw") else events.get(x)), bool(s.get("raw"))
        sig = book.signals(cd, day, day, price_of, tv)
        v = sig and sig["bp" if kind == "VALUE" else "ep"]
        return v if v and v > 0 else None
    return value_of


def parse_weights(raw: str | None) -> dict[str, float]:
    """'PETR4:40,VALE3:60' or 'PETR4=0.4 VALE3=0.6' → {ticker: weight} normalised to 1."""
    out: dict[str, float] = {}
    for part in (raw or "").replace(";", ",").replace(" ", ",").split(","):
        if not part.strip():
            continue
        k, _, v = part.replace("=", ":").partition(":")
        if not v:
            raise ValueError(f"peso sem valor: {part} (use TICKER:peso) / weight without a value: {part} (use TICKER:weight)")
        x = float(v.replace("%", "").replace(",", "."))
        if x < 0:
            raise ValueError("pesos negativos não são aceitos (só compra) / negative weights are not accepted (long only)")
        out[k.strip().upper()] = out.get(k.strip().upper(), 0.0) + x
    s = sum(out.values())
    if out and s <= 0:
        raise ValueError("pesos somam zero / weights sum to zero")
    return {k: v / s for k, v in out.items()}


# ---------------------------------------------------------------- HTTP handler

def h_btst(q):
    from . import quantdata
    method = (q.get("method") or "EW").upper()
    if method not in FIXED + OPTIMISED + SCREENS:
        raise ValueError(f"method ∈ {list(FIXED + OPTIMISED + SCREENS)}")
    screen = method in SCREENS
    rebal = (q.get("rebal") or ("A" if screen else "M")).upper()
    if rebal not in REBAL:
        raise ValueError("rebal ∈ M, Q, A")
    period = (q.get("period") or "5Y").upper()
    if period not in PERIODS:
        raise ValueError(f"period ∈ {list(PERIODS)}")
    lb_key = (q.get("lookback") or "1Y").upper()
    if lb_key not in LOOKBACK:
        raise ValueError(f"lookback ∈ {list(LOOKBACK)}")
    bps = float(str(q.get("cost") or "5").replace(",", "."))
    if not 0 <= bps <= 500:
        raise ValueError("cost entre 0 e 500 bps / cost must be between 0 and 500 bps")
    capital = float(q.get("capital") or 100_000)
    fx = (q.get("fx") or "BRL").upper()
    if fx not in ("BRL", "LOCAL"):
        raise ValueError("fx ∈ BRL, LOCAL")
    bench_id = (q.get("bench") or "^BVSP").upper()
    max_w = parse_pct(q.get("max"), 0.30, "max")
    min_w = parse_pct(q.get("min"), 0.0, "min")
    cov = (q.get("cov") or "SAMPLE").upper()
    if cov not in ("SAMPLE", "LW"):
        raise ValueError("cov ∈ SAMPLE, LW")
    top = max(3, min(int(q.get("n") or 10), 30))
    uni_n = max(20, min(int(q.get("universe") or 60), 100))
    umode = (q.get("umode") or "TODAY").upper()
    if umode not in UMODES:
        raise ValueError(f"umode ∈ {list(UMODES)}")
    pit_mode = screen and umode == "PIT"
    notes: list[str] = []
    user_w: dict[str, float] = {}
    current: dict[str, float] = {}
    picks_log: list[dict] = []
    coverage: list[dict] = []
    source = "input"
    today = date.today()
    start = (today - timedelta(days=round(365.25 * PERIODS[period]))).isoformat()
    book, aux, cvm_notes = None, [], []

    if screen:
        from . import pitshares
        uni = quantdata.pit_pool(POOL) if pit_mode else quantdata.universe(uni_n)
        tickers = [r["ticker"] for r in uni]
        source = "pit" if pit_mode else "universe"
        if pit_mode or method in FUNDAMENTAL:
            cvm_notes = pitshares.ensure(pitshares.years_for(start))
            book = pitshares.pit()
            book.add_names(uni)
        if method in FUNDAMENTAL:
            aux = quantdata.class_tickers(tickers, book, today.isoformat())
    else:
        user_w = parse_weights(q.get("weights")) if method == "USER" else {}
        tickers = list(user_w) if user_w else parse_tickers(q.get("tickers"))
        if method == "USER" and not user_w:
            raise ValueError("USER: informe weights=TICKER:peso,… / USER: provide weights=TICKER:weight,…")
        if not tickers or method == "CURRENT":
            hold = quantdata.ledger_weights()
            if not hold["weights"]:
                return {"empty": True, "excluded": hold["excluded"]}
            current = hold["weights"]
            if method == "CURRENT" or not tickers:
                tickers = sorted(current)
            source = "ledger"
            if method == "EW" and not q.get("tickers"):
                notes.append("ativos = posições atuais do LEDGER (a escolha de hoje aplicada ao passado)")
        cap = MAX_OPT if method in OPTIMISED else MAX_FIXED
        if len(tickers) > cap:
            raise ValueError(f"no máximo {cap} ativos para {method} / at most {cap} assets for {method}")

    data, errors, load_notes = quantdata.load(tickers + aux, fx)
    notes += load_notes + cvm_notes
    if not data:
        raise LookupError("nenhum ativo com histórico: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))
    local: dict[str, dict] = {}
    if pit_mode:
        local = pitshares.cotahist_series([r["ticker"] for r in pitshares.cotahist_tickers() if r["ticker"] not in data])
        data.update(local)
    traded, value_of = None, None
    if pit_mode or method in FUNDAMENTAL:
        from .factors import _events
        events = _events([t for t in data if t not in local])
        traded = pitshares.Traded(set(data) | (set(book.tickers) | set(book.orphans) if pit_mode else set()), events)
        if method in FUNDAMENTAL:
            value_of = fundamental_scorer(method, data, book, events, traded)
    allowed_today = set(tickers) if screen else None
    cal = sorted({d for s in data.values() for d in s["dates"]})
    i0 = max(1, bisect_left(cal, start))
    if i0 >= len(cal) - 20:
        raise LookupError("histórico curto demais para o período / history too short for the period")
    if method in FIXED:  # fixed weights need the assets to exist: start when the first one trades
        firsts = [s["dates"][0] for s in data.values()]
        i0 = max(i0, bisect_left(cal, min(firsts)))
    px = {t: on_calendar(cal, s["dates"], s["tr"]) for t, s in data.items()}
    cdi_since = (date.fromisoformat(cal[i0]) - timedelta(days=LOOKBACK[lb_key] + 10)).isoformat()
    cdi = quantdata.cdi_rates(cdi_since)
    lookback = LOOKBACK[lb_key]

    sched = schedule(cal, i0, rebal)
    targets: dict[int, dict[str, float]] = {}
    fallbacks: dict[str, str] = {}      # rebalance day -> why the optimiser's weights were not used
    dropped: dict[str, list[str]] = {}  # rebalance day -> assets left out of the solver (variance ~0 in the window)
    for i in sched:
        day = cal[i]
        priced = [t for t in data if px[t][i] is not None]
        if method in OPTIMISED:
            info: dict = {}
            w, why = optimised_weights(method, data, [t for t in tickers if t in priced], day, lookback, cdi, max_w, min_w,
                                       cov, info)
            if why:
                fallbacks[day] = why
            if info["dropped"]:
                dropped[day] = info["dropped"]
        elif screen:
            allowed = allowed_today
            if pit_mode:
                u = pitshares.universe_asof(cal[i - 1], uni_n, series=data, traded=traded, book=book)
                allowed = {r["ticker"] for r in u["rows"]}
                coverage.append({"date": cal[i - 1], "members": u["members"], "orphans": u["orphans"], "priced": u["priced"],
                                 "universe": len(u["rows"]), "missing": len(u["missing"])})
            w, pick = screen_weights(method, data, day, top, allowed, value_of)
            picks_log.append({"date": day, "picks": pick})
        else:
            base = user_w or current or {t: 1.0 for t in data}
            elig = {t: base.get(t, 0.0) for t in priced if base.get(t, 0.0) > 0}
            s = sum(elig.values())
            w = {t: v / s for t, v in elig.items()} if s else {}
        targets[i] = w
    # Start on the first rebalance that could invest.
    while sched and not targets[sched[0]]:
        targets.pop(sched.pop(0))
    if not sched:
        raise LookupError("nenhum rebalanceamento com ativos elegíveis no período (histórico curto?) / no rebalance with eligible assets in the period (short history?)")
    sim = simulate(cal, px, targets, bps, capital)
    dates, values = sim["dates"], sim["values"]
    cdi_idx = quantdata.cdi_index(dates, cdi)
    m, dd = metrics(values, dates, cdi_idx)
    bench, bench_label, bench_err, bench_src = None, None, None, None
    if bench_id == "CDI":
        bench, bench_label = cdi_idx, "CDI"
    else:
        try:
            b = quantdata.series(bench_id)
            if b["currency"] == "USD" and fx == "BRL":
                b = quantdata.to_brl(b, quantdata.ptax(today.year - int(dates[0][:4]) + 1))
            bench_src = b
            braw = on_calendar(dates, b["dates"], b["tr"])
            b0 = braw[0]
            if b0:
                bench = [(v or b0) / b0 for v in braw]
                from . import stats_api
                bench_label = stats_api.label(bench_id)
            else:
                bench_err = f"{bench_id}: sem histórico no início do back-test"
        except Exception as e:
            bench_err = f"{bench_id}: {e}"
    bm = metrics(bench, dates, cdi_idx)[0] if bench else None
    cm = metrics(cdi_idx, dates, cdi_idx)[0]
    years_span = max(m["days"] / 365.25, 1e-9)
    log = sim["log"]
    turn_ann = sum(r["turnover"] for r in log[1:]) / years_span if len(log) > 1 else 0.0
    costs = sum(r["cost"] for r in log)
    avg_value = sum(values) / len(values)
    avg_w: dict[str, float] = {}
    for r in log:
        for t, w in r["weights"].items():
            avg_w[t] = avg_w.get(t, 0.0) + w / len(log)
    last_w = log[-1]["weights"]
    # drift from the last rebalance to the final close
    final_hold = {t: last_w[t] * (px[t][-1] / px[t][log[-1]["index"]]) for t in last_w}
    fh = sum(final_hold.values())
    assets = [{"ticker": t, "avg_weight": avg_w.get(t, 0.0), "last_target": last_w.get(t), "final_weight": final_hold[t] / fh
               if t in final_hold and fh else None, "first_date": data[t]["dates"][0], "name": data[t].get("name"),
               "tr": (px[t][-1] / px[t][sched[0]] - 1) if px[t][sched[0]] and px[t][-1] else None}
              for t in sorted(data, key=lambda t: -avg_w.get(t, 0.0)) if avg_w.get(t) or not screen]

    kept = [r["date"] for r in log if r["date"] in fallbacks]   # leading rebalances without a target were dropped
    if kept:
        count: dict[str, int] = {}
        for d in kept:
            count[fallbacks[d]] = count.get(fallbacks[d], 0) + 1
        notes.append(f"{len(kept)} de {len(log)} rebalanceamento(s) sem a otimização {method}: "
                     + "; ".join(f"{k}× {reason}" for reason, k in sorted(count.items(), key=lambda x: -x[1]))
                     + f"; primeiro: {kept[0]}")
    flat = [r["date"] for r in log if r["date"] in dropped]
    if flat:
        per: dict[str, int] = {}
        for d in flat:
            for t in dropped[d]:
                per[t] = per.get(t, 0) + 1
        notes.append(f"{len(flat)} rebalanceamento(s) com ativo(s) fora da otimização por variância ≈ 0 na janela "
                     f"(preço parado ou suspenso; < {FLAT_VAR:g} × a variância mediana): "
                     + ", ".join(f"{t} ({k}×)" for t, k in sorted(per.items(), key=lambda x: -x[1]))
                     + f"; primeiro: {flat[0]}")
    fallback_share = len(kept) / len(log) if method in OPTIMISED else None
    late = [t for t, s in data.items() if s["dates"][0] > dates[0]]
    if late and not screen:
        notes.append(f"entraram depois do início (sem histórico antes): {', '.join(late)}")
    if bench_err:
        notes.append(bench_err)
    if pit_mode:
        biases = [
            "Universo ponto-no-tempo: em cada rebalanceamento, as empresas listadas na data segundo o cadastro e o FCA da "
            "CVM (inclusive as que saíram depois), ranqueadas pelo volume dos 92 dias anteriores. Empresas sem preço "
            "(sem COTAHIST importado para o ano) ficam de fora — ver cobertura; sem COTAHIST o viés de sobrevivência "
            "persiste em parte.",
            "Ações só do COTAHIST: fechamento bruto, sem proventos (DY = 0), desdobramentos detectados pelo salto de "
            "preço; ao sair da bolsa a posição fica no último preço até o rebalanceamento seguinte.",
        ]
    else:
        biases = [
            "Viés de sobrevivência: só existem dados de ativos listados hoje — empresas que quebraram, foram compradas ou "
            "saíram da bolsa no período não aparecem, o que tende a inflar o resultado.",
            "Ativos escolhidos hoje (retrospectiva): o back-test não sabe como eles seriam escolhidos no passado."
            if not screen else
            "Universo = ações mais líquidas de hoje (liquidez e listagem de hoje aplicadas ao passado: look-ahead no "
            "universo). Use o universo PIT (ponto-no-tempo) para incluir empresas que saíram da bolsa.",
        ]
    biases.append("Sem impostos (IR sobre ganhos e JCP), sem aluguel, sem limite de liquidez nem impacto de mercado além dos bps.")
    if fallback_share is not None and fallback_share > FALLBACK_BIAS:
        biases.append(f"Rótulo {method} só em parte: em {fallback_share:.0%} dos rebalanceamentos o otimizador não teve "
                      f"resposta e a carteira ficou em pesos iguais (ver notas e a coluna da tabela de rebalanceamentos) — "
                      f"o resultado mistura {method} e EW.")
    if method in FUNDAMENTAL:
        biases.append("VALUE/EP ponto-no-tempo: patrimônio e lucro (12 meses) dos controladores das DFP/ITR da CVM e "
                      "ações em circulação por classe (composição do capital; antes de 2020 o Formulário de Referência, "
                      "uma foto por ano), só com versões recebidas (DT_RECEB) até o pregão anterior — a base aberta da "
                      "CVM guarda só a última versão de cada documento, válida a partir do seu recebimento.")
    elif screen:
        biases.append("DY e momentum usam só preços e proventos com data ≤ pregão anterior.")
    rebal_rows = [{"date": r["date"], "n": r["n"], "turnover": r["turnover"], "cost": r["cost"],
                   "fallback": fallbacks.get(r["date"]), "dropped": dropped.get(r["date"], []),
                   "top": ", ".join(f"{t} {w:.0%}" for t, w in sorted(r["weights"].items(), key=lambda x: -x[1])[:6])}
                  for r in log]
    series = {"port": values, "cdi": cdi_idx} | ({"bench": bench} if bench else {})
    out = {
        "method": method, "rebal": rebal, "period": period, "cost_bps": bps, "capital": capital, "fx": fx,
        "lookback": lb_key if method in OPTIMISED else None, "source": source, "bench_id": bench_id,
        "bench_label": bench_label, "tickers": sorted(data), "errors": errors,
        "dates": dates, "port": [v / capital for v in values], "bench": bench, "cdi": cdi_idx, "drawdown": dd,
        "metrics": {**m, "final_value": values[-1], "turnover_ann": turn_ann, "costs": costs, "costs_pct": costs / capital,
                    "cost_drag": costs / avg_value / years_span, "n_rebalances": len(log),
                    "avg_holdings": sum(r["n"] for r in log) / len(log), "fallback_share": fallback_share,
                    "excess_cagr": (m["cagr"] - bm["cagr"]) if bm and m["cagr"] is not None and bm["cagr"] is not None else None},
        "bench_metrics": bm, "cdi_metrics": cm,
        "yearly": yearly(dates, series), "rebalances": rebal_rows, "assets": assets,
        "picks": picks_log[-1]["picks"] if picks_log else None,
        "max_weight": max_w if method in OPTIMISED else None, "cov": cov if method in OPTIMISED else None,
        "screen_top": top if screen else None, "universe": uni_n if screen else None,
        "umode": umode if screen else None, "coverage": coverage,
        "cotahist": ({"years": pitshares.cotahist_years(), "suggest": pitshares.suggest_years(dates[0], dates[-1])}
                     if pit_mode else None),
        "notes": notes, "biases": biases,
        "cost_note": f"{bps:g} bps por operação sobre o valor negociado (compras + vendas); emolumentos + liquidação da "
                     f"B3 ≈ {B3_FEES_BPS:g} bps (0,030%) para pessoa física — o resto cobre corretagem/spread",
        "timing": "sinal e estimação com dados até o pregão anterior; negociação no fechamento do dia do rebalanceamento",
    }
    from . import manifest
    return manifest.with_recipe(out, lambda: _recipe(  # C12: what BTST read; attach() turns it into the manifest
        today, start, tickers, source, current, data, cdi, bench_src,
        {"method": method, "rebal": rebal, "period": period, "lookback": lb_key, "cost_bps": bps, "capital": capital,
         "fx": fx, "bench": bench_id, "max": max_w, "min": min_w, "cov": cov, "n": top, "universe": uni_n, "umode": umode,
         "weights": user_w}, method in FUNDAMENTAL, pit_mode))


def _recipe(today, start, tickers, source, current, data, cdi, bench_src, params, fundamental, pit_mode) -> dict:
    """C12: resolved parameters (today and the start it gives), the asset list asked or chosen, the LEDGER weights
    (method CURRENT / no tickers), each asset's series as read (dates, total-return index, closes, proceeds), the CDI
    rates and the benchmark series. CVM fundamentals and the PIT membership book are named, not hashed."""
    from . import manifest
    inputs = [manifest.data_input("tickers", sorted(tickers), source=source)]
    if current:
        inputs.append(manifest.data_input("ledger_weights", dict(sorted(current.items()))))
    inputs += [manifest.series_input(t, s["dates"], s["tr"], s.get("close"), divs=manifest.digest(s.get("divs") or []))
               for t, s in sorted(data.items())]
    inputs.append(manifest.mapping_input("CDI", cdi))
    if bench_src:
        inputs.append(manifest.series_input(f"bench:{params['bench']}", bench_src["dates"], bench_src["tr"]))
    missing = (["fundamentos CVM (patrimônio, lucro, ações) / CVM fundamentals (book, income, shares)"] if fundamental
               else []) + (["universo PIT (cadastro/FCA da CVM) / PIT universe (CVM registry)"] if pit_mode else [])
    return manifest.recipe("btst", "backtest", params={**params, "start": start}, inputs=inputs,
                           not_fingerprinted=missing, clock=today)


ROUTES_GET = [(r"^/api/btst$", h_btst)]
