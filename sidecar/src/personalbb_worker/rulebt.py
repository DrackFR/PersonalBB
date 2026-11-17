"""RBT: rule back-tests on one security (moving averages, momentum, HMM regime filter, vol-target sizing), with
costs, in-sample × out-of-sample, optional walk-forward and a block-bootstrap Monte Carlo. Pure Python (no numpy).

Prices. Daily bars through the CHART path (app.h_prices; brapi indices such as ^BVSP from the stored price_bar rows):
closes back-adjusted for cash proceeds (adj_close), opens adjusted by the same factor of their bar (adj_close/close),
so buy & hold on these closes includes dividends. The test window is the last ?years (default 10); indicators and the
first model fits use the history before it (warm-up) when it exists, otherwise the test starts once every signal is
available (the start date is stated).

Rules (each gives a direction +1 / −1 at the close of session t from data up to and including that close):
  - MA cross (ma=fast,slow): +1 when SMA(fast) > SMA(slow), else −1;
  - price vs MA (pma=n): +1 when the close is above SMA(n), else −1;
  - momentum (mom=n months, n·21 sessions): +1 when the n-month return is > 0 (momref=0) or > the CDI accrued over the
    same window (momref=CDI, absolute momentum), else −1;
  - HMM regime filter (regm=1, k states, regimes.py): +1 in Alta / Lateral, −1 in Baixa / Crash, by the FILTERED
    state (argmax of the forward probability at t — never the smoothed γ or the Viterbi path, which see the future).
Rules combine with AND: direction +1 when every rule says +1, −1 when every rule says −1 (used only with side=LS),
otherwise 0 (flat). No rule = always long (buy & hold, or vol targeting alone).
Sizing (vt=target % a.a.): exposure = direction × min(cap, target ÷ σ̂), σ̂ = the next-session vol forecast known at
the close of t: EWMA (λ = 0.94, seeded with the variance of the first 20 returns) or GARCH(1,1) (garch.py). A vol-
targeted position is re-sized only when the target moves more than `band` (default 0.10 of equity) away from the last
executed target, or on a direction change; between trades the units are held (the weight drifts).

Model fits (HMM and GARCH). fit=EXPANDING (default): refitted at the start of the test and on the first session of each
calendar year on the returns up to that close (at most the last 2,520; at least 500 needed), then run forward with
those parameters until the next refit — no information after t is used at t. fit=FULL: one fit on the whole loaded
sample (in-sample: the parameters saw the future; the state at t is still the forward-filtered one).

Execution (no look-ahead): a decision taken at the close of t is executed at the OPEN of t+1 (exec=OPEN, default; the
overnight move t → open t+1 is earned by the old position) or at the CLOSE of t+1 (exec=CLOSE). When a bar has no
open the trade is done at its close (counted in the notes). Costs: cost + slip bps × traded notional, paid out of the
portfolio. Cash: the uninvested part earns the CDI (cash=CDI; BCB SGS 12, the rate of a business day accruing into the
next) or nothing (cash=ZERO); leverage (exposure > 1) borrows at the CDI; a short keeps the equity as collateral
earning the CDI (short proceeds earn nothing) and pays `borrow` % a.a. on the shorted notional (default 0: the lending
fee is not observed here — set it). No taxes, no margin calls, no liquidity limit.

Metrics: CAGR (calendar days), annualised vol (√252), Sharpe = mean daily excess over the CDI × 252 ÷ vol, Sortino =
same numerator ÷ downside deviation of the daily excess (√(mean min(x,0)²·252)), max drawdown, Calmar = CAGR ÷ |max DD|,
average |exposure|, time in market, trades (a trade = a run of same-sign exposure), win rate (trade return > 0, return
measured on the strategy's equity including costs and cash), turnover and costs; for the strategy, buy & hold (no
costs) and the CDI. In-sample × out-of-sample: the same run split at a date or at a % of the sessions (split=70).
Walk-forward (wf=1): anchored; for each calendar year after the first two, the MA / price-MA / momentum parameters
are re-chosen from a small grid by the Sharpe up to the previous year end, and that year's returns of the chosen set
are stitched (a switch pays the cost of the position change); walk_forward.trials gives every configuration of the
grid as a trial (annualised Sharpe, PBO by CSCV over the days × configurations matrix: overfit.py). Monte Carlo: circular block bootstrap of the daily
strategy returns (block 21 sessions, N = 500, fixed seed 7) → percentiles of CAGR and max drawdown, probability of a loss
and of trailing the CDI.

Results are cached in the kv table per parameters, keyed by the last bar date, the number of bars and the last close.

Rust kernels (sidecar/native/src/rulebt.rs, through native.py): the indicators, the HMM forward filter and the GARCH
paths between refits, directions, targets, the bar-by-bar simulation, the walk-forward grid runs and selection, the
Monte Carlo paths, Sortino and the exposure shares run as bit-identical Rust twins when the extension is built; each
public function below keeps its Python reference (`_name`) and falls back to it when the kernel is absent or returns
None (an argument of a type the twin does not cover). garch.fit / regimes.fit / backtest.metrics stay calls into
their modules.
"""

import math
import random
import time
from bisect import bisect_left
from datetime import date, timedelta

from . import kvcache, native
from .backtest import metrics as _base_metrics

ANN = 252
LAMBDA = 0.94
EWMA_SEED = 20
MIN_FIT = 500
MAX_FIT = 2520
CACHE_TTL = 30 * 86400
CACHE_VERSION = 2  # 2: walk_forward.trials
MC_SEED = 7
MC_DEFAULT = 500
BLOCK_DEFAULT = 21
WF_MIN_YEARS = 2
WF_MA = [(10, 100), (20, 100), (50, 100), (10, 150), (20, 150), (50, 150), (10, 200), (20, 200), (50, 200)]
WF_PMA = [50, 100, 150, 200]
WF_MOM = [3, 6, 9, 12]
WF_MAX_COMBOS = 144
LONG_KEYS = ("alta", "lateral")


def _kernel(name: str):
    """The Rust twin `rulebt_<name>` when the extension is loaded (native.py), else None. A kernel returns None for
    arguments it does not cover; the caller then runs its Python reference."""
    nat = native.module()
    return getattr(nat, "rulebt_" + name, None) if nat is not None else None


# ---------------------------------------------------------------- indicators (all causal: value at i uses ≤ i)

def sma(x: list[float], n: int) -> list[float | None]:
    k = _kernel("sma")
    out = k(x, n) if k is not None else None
    return out if out is not None else _sma(x, n)


def _sma(x: list[float], n: int) -> list[float | None]:
    """Reference implementation of the Rust twin rulebt_sma (sidecar/native/src/rulebt.rs) that sma runs when the
    extension is built (native.py). Change both together; test_native_rulebt checks that they agree exactly."""
    out: list[float | None] = []
    s = 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def log_returns(c: list[float]) -> list[float | None]:
    k = _kernel("log_returns")
    out = k(c) if k is not None else None
    return out if out is not None else _log_returns(c)


def _log_returns(c: list[float]) -> list[float | None]:
    """Reference implementation of the Rust twin rulebt_log_returns (sidecar/native/src/rulebt.rs). Change both
    together; test_native_rulebt checks that they agree exactly."""
    return [None] + [math.log(b / a) for a, b in zip(c, c[1:])]


def ewma_sigma(r: list[float | None], lam: float = LAMBDA, seed: int = EWMA_SEED) -> list[float | None]:
    """Annualised next-session σ known at close i (None until `seed` returns exist)."""
    k = _kernel("ewma_sigma")
    out = k(r, lam, seed) if k is not None else None
    return out if out is not None else _ewma_sigma(r, lam, seed)


def _ewma_sigma(r: list[float | None], lam: float = LAMBDA, seed: int = EWMA_SEED) -> list[float | None]:
    """Reference implementation of the Rust twin rulebt_ewma_sigma (sidecar/native/src/rulebt.rs). Change both
    together; test_native_rulebt checks that they agree exactly."""
    out: list[float | None] = [None] * len(r)
    var = None
    buf: list[float] = []
    for i, x in enumerate(r):
        if x is None:
            continue
        if var is None:
            buf.append(x * x)
            if len(buf) == seed:
                var = sum(buf) / seed
                out[i] = math.sqrt(var * ANN)
            continue
        var = lam * var + (1 - lam) * x * x
        out[i] = math.sqrt(var * ANN)
    return out


def refit_points(dates: list[str], first: int) -> list[int]:
    """Bar indices where the expanding fits run: `first`, then the first session of each later calendar year."""
    k = _kernel("refit_points")
    out = k(dates, first) if k is not None else None
    return out if out is not None else _refit_points(dates, first)


def _refit_points(dates: list[str], first: int) -> list[int]:
    """Reference implementation of the Rust twin rulebt_refit_points (sidecar/native/src/rulebt.rs). Change both
    together; test_native_rulebt checks that they agree exactly."""
    pts = [first]
    for i in range(first + 1, len(dates)):
        if dates[i][:4] != dates[i - 1][:4]:
            pts.append(i)
    return pts


def garch_sigma(r: list[float | None], mode: str, first: int, dates: list[str]) -> tuple[list[float | None], list[dict]]:
    """Annualised GARCH(1,1) next-session σ at each close, by expanding refits (from bar `first`) or one full fit."""
    from . import garch
    n = len(r)
    out: list[float | None] = [None] * n
    fits = []
    if mode == "FULL":
        xs = [x for x in r[1:] if x is not None]
        p = garch.fit(xs)
        segs = [(1, n, p, None)]
        fits.append({"date": dates[-1], "n": p["n"], "persistence": p["persistence"], "method": p["method"], "full": True})
    else:
        pts = refit_points(dates, first)
        segs = []
        for k, j in enumerate(pts):
            lo = max(1, j - MAX_FIT + 1)
            xs = [x for x in r[lo:j + 1] if x is not None]
            p = garch.fit(xs)
            segs.append((j, pts[k + 1] if k + 1 < len(pts) else n, p, lo))
            fits.append({"date": dates[j], "n": p["n"], "persistence": p["persistence"], "method": p["method"]})
    paths = [(j, end, 1 if lo is None else lo, p["mu"], p["omega"], p["alpha"], p["beta"], p["sample_var"])
             for j, end, p, lo in segs]
    k = _kernel("garch_paths")
    res = k(r, paths) if k is not None else None
    if res is not None:
        out = res
    else:
        out = _garch_paths(r, paths, out)
    return out, fits


def _garch_paths(r: list[float | None], paths: list[tuple], out: list[float | None] | None = None) -> list[float | None]:
    """The GARCH filter of each segment (j, end, start, mu, omega, alpha, beta, h0): run from `start` with h0, σ
    written from j on (into `out`, a fresh [None] * len(r) when not given).

    Reference implementation of the Rust twin rulebt_garch_paths (sidecar/native/src/rulebt.rs) that garch_sigma runs
    when the extension is built (native.py). Change both together; test_native_rulebt checks that they agree exactly."""
    if out is None:
        out = [None] * len(r)
    for j, end, start, mu, w, a, b, h in paths:
        for i in range(start, end):
            x = r[i]
            h = w + a * (x - mu) ** 2 + b * h
            if i >= j:
                out[i] = math.sqrt(max(h, 0.0) * ANN)
    return out


def _clip_bounds(x: list[float]) -> tuple[float, float] | None:
    """The robust clip of regimes.prepare (median ± 10·1.4826·MAD of the non-zero returns) computed on a fit window."""
    k = _kernel("clip_bounds")
    if k is not None:
        from .regimes import CLIP_MADS
        res = k(x, CLIP_MADS)
        if res is not None:
            return res[0]
    return _clip_bounds_py(x)


def _clip_bounds_py(x: list[float]) -> tuple[float, float] | None:
    """Reference implementation of the Rust twin rulebt_clip_bounds (sidecar/native/src/rulebt.rs). Change both
    together; test_native_rulebt checks that they agree exactly."""
    nz = sorted(v for v in x if v != 0.0)
    if not nz:
        return None

    def median(a):
        m = len(a)
        return a[m // 2] if m % 2 else 0.5 * (a[m // 2 - 1] + a[m // 2])
    med = median(nz)
    sc = 1.4826 * median(sorted(abs(v - med) for v in nz))
    if sc <= 0:
        mu = sum(nz) / len(nz)
        sc = math.sqrt(sum((v - mu) ** 2 for v in nz) / len(nz))
    if sc <= 0:
        return None
    from .regimes import CLIP_MADS
    return med - CLIP_MADS * sc, med + CLIP_MADS * sc


def _filtered_states(xs: list[float], f: dict, bounds, k: int, skip: int = 0) -> list[int]:
    """Index of the most probable filtered state (`max(range(k), …)`: the first on ties) after each return, from
    step `skip` on."""
    kern = _kernel("forward_states")
    out = kern(xs, f["means"], f["vars"], f["A"], f["pi"], bounds, k, skip) if kern is not None else None
    return out if out is not None else _filtered_states_py(xs, f, bounds, k, skip)


def _filtered_states_py(xs: list[float], f: dict, bounds, k: int, skip: int = 0) -> list[int]:
    """Reference implementation of the Rust twin rulebt_forward_states (sidecar/native/src/rulebt.rs) that
    hmm_states runs when the extension is built (native.py). Change both together; test_native_rulebt checks that
    they agree exactly."""
    return [max(range(k), key=lambda s: p[s]) for p in _forward(xs, f, bounds)[skip:]]


def _forward(xs: list[float], f: dict, bounds, alpha0=None):
    """Forward (filtered) state probabilities after each return; zero returns are missing observations.

    Reference implementation of the Rust twin rulebt_forward (sidecar/native/src/rulebt.rs; hmm_states uses its
    argmax form, rulebt_forward_states). Change both together; test_native_rulebt checks that they agree exactly."""
    K = len(f["means"])
    A = f["A"]
    cols = list(zip(*A))
    sd = [math.sqrt(v) for v in f["vars"]]
    nrm = [1 / (math.sqrt(2 * math.pi) * s) for s in sd]
    iv = [0.5 / v for v in f["vars"]]
    a = list(alpha0) if alpha0 is not None else None
    out = []
    for x in xs:
        if bounds is not None and x != 0.0:
            x = min(max(x, bounds[0]), bounds[1])
        if x == 0.0:
            b = [1.0] * K
        else:
            b = [max(nrm[j] * math.exp(-(x - f["means"][j]) ** 2 * iv[j]), 1e-300) for j in range(K)]
        if a is None:
            p = [f["pi"][j] * b[j] for j in range(K)]
        else:
            p = [sum(ai * cj for ai, cj in zip(a, cols[j])) * b[j] for j in range(K)]
        s = sum(p) or 1.0
        a = [v / s for v in p]
        out.append(a)
    return out


def hmm_states(r: list[float | None], k: int, mode: str, first: int, dates: list[str]) -> tuple[list[str | None], list[dict]]:
    """Regime key (alta / lateral… / baixa / crash) of the filtered state at each close."""
    from . import regimes
    n = len(r)
    out: list[str | None] = [None] * n
    fits = []
    if mode == "FULL":
        xs = [x for x in r[1:]]
        f = regimes.fit(xs, k)
        keys = regimes.label_states(f["means"], [math.sqrt(v) for v in f["vars"]])
        for i, s in enumerate(_filtered_states(xs, f, _clip_bounds(xs), k), start=1):
            out[i] = keys[s]
        fits.append({"date": dates[-1], "n": len(xs), "states": _fit_summary(f, keys), "full": True})
        return out, fits
    pts = refit_points(dates, first)
    for kk, j in enumerate(pts):
        lo = max(1, j - MAX_FIT + 1)
        xs = r[lo:j + 1]
        f = regimes.fit(xs, k)
        keys = regimes.label_states(f["means"], [math.sqrt(v) for v in f["vars"]])
        bounds = _clip_bounds(xs)
        end = pts[kk + 1] if kk + 1 < len(pts) else n
        for i, s in enumerate(_filtered_states(xs + r[j + 1:end], f, bounds, k, j - lo), start=j):
            out[i] = keys[s]
        fits.append({"date": dates[j], "n": len(xs), "states": _fit_summary(f, keys)})
    return out, fits


def _fit_summary(f: dict, keys: list[str]) -> list[dict]:
    return sorted(({"key": keys[j], "mu_ann": f["means"][j] * ANN, "sigma_ann": math.sqrt(f["vars"][j] * ANN)}
                   for j in range(len(keys))), key=lambda s: -s["mu_ann"])


# ---------------------------------------------------------------- signals

def _rule_args(rules: dict) -> tuple:
    """The active rules as the Rust kernels take them: (fast, slow, pma, mom, momref is CDI), None for an inactive one
    (the same truthiness tests and `f, s = rules["ma"]` unpacking as _directions)."""
    ma = rules.get("ma")
    f, s = ma if ma else (None, None)
    return f, s, rules.get("pma") or None, rules.get("mom") or None, rules.get("momref") == "CDI"


def directions(c: list[float], rules: dict, cdi_idx: list[float] | None, regime: list[str | None] | None) -> list[int | None]:
    """Combined direction at each close: +1 / −1 when every active rule agrees, 0 otherwise, None while warming up."""
    k = _kernel("directions")
    if k is not None:
        ra = _rule_args(rules)
        out = k(c, ra, cdi_idx if ra[3] and ra[4] else None, regime, LONG_KEYS)
        if out is not None:
            return out
    return _directions(c, rules, cdi_idx, regime)


def _directions(c: list[float], rules: dict, cdi_idx: list[float] | None, regime: list[str | None] | None) -> list[int | None]:
    """Reference implementation of the Rust twin rulebt_directions (sidecar/native/src/rulebt.rs). Change both
    together; test_native_rulebt checks that they agree exactly."""
    n = len(c)
    parts: list[list[int | None]] = []
    if rules.get("ma"):
        f, s = rules["ma"]
        a, b = sma(c, f), sma(c, s)
        parts.append([None if a[i] is None or b[i] is None else (1 if a[i] > b[i] else -1) for i in range(n)])
    if rules.get("pma"):
        m = sma(c, rules["pma"])
        parts.append([None if m[i] is None else (1 if c[i] > m[i] else -1) for i in range(n)])
    if rules.get("mom"):
        L = rules["mom"] * 21
        use_cdi = rules.get("momref") == "CDI" and cdi_idx is not None
        row: list[int | None] = []
        for i in range(n):
            if i < L:
                row.append(None)
                continue
            ret = c[i] / c[i - L] - 1
            ref = (cdi_idx[i] / cdi_idx[i - L] - 1) if use_cdi else 0.0
            row.append(1 if ret > ref else -1)
        parts.append(row)
    if regime is not None:
        parts.append([None if s is None else (1 if s.startswith(LONG_KEYS) else -1) for s in regime])
    if not parts:
        return [1] * n
    out: list[int | None] = []
    for i in range(n):
        v = [p[i] for p in parts]
        if any(x is None for x in v):
            out.append(None)
        elif all(x == 1 for x in v):
            out.append(1)
        elif all(x == -1 for x in v):
            out.append(-1)
        else:
            out.append(0)
    return out


def targets(direction: list[int | None], sigma: list[float | None] | None, side: str, vt: float | None, cap: float) -> list[float | None]:
    """Desired exposure decided at each close (fraction of equity, signed)."""
    k = _kernel("targets")
    out = k(direction, sigma, side, vt, cap) if k is not None else None
    return out if out is not None else _targets(direction, sigma, side, vt, cap)


def _targets(direction: list[int | None], sigma: list[float | None] | None, side: str, vt: float | None, cap: float) -> list[float | None]:
    """Reference implementation of the Rust twin rulebt_targets (sidecar/native/src/rulebt.rs). Change both together;
    test_native_rulebt checks that they agree exactly."""
    out: list[float | None] = []
    for i, d in enumerate(direction):
        if d is None:
            out.append(None)
            continue
        if d < 0 and side != "LS":
            d = 0
        if vt is None:
            out.append(float(d))
            continue
        s = sigma[i] if sigma else None
        if s is None:
            out.append(None)
            continue
        out.append(d * min(cap, vt / s) if s > 0 else d * cap)
    return out


# ---------------------------------------------------------------- simulation

def _sgn(x: float) -> int:
    return (x > 1e-12) - (x < -1e-12)


def simulate(dates: list[str], c: list[float], o: list[float | None], cash_r: list[float], want: list[float | None],
             start: int, exec_mode: str = "OPEN", cost_bps: float = 5.0, slip_bps: float = 5.0, borrow: float = 0.0,
             band: float = 0.0) -> dict:
    """Daily equity from the close of `start` (1.0, flat). want[i] = exposure decided at close i, executed at the open
    (or close) of i+1. Returns equity, exposure at each close, trades and cost totals."""
    kern = _kernel("simulate")
    res = kern(c, o, cash_r, want, start, len(dates), exec_mode, cost_bps, slip_bps, borrow, band) if kern is not None else None
    if res is None:
        return _simulate(dates, c, o, cash_r, want, start, exec_mode, cost_bps, slip_bps, borrow, band)
    eq, expo, held, rows, costs, turnover, executions, no_open = res
    trades: list[dict] = []
    for e_i, e_open, side, x_i, x_kind, ret, px_ret, sessions, is_open in rows:
        # prices, dates and the exposure are the caller's own objects (an int want or price stays an int)
        tr = {"entry": dates[e_i], "entry_px": (o if e_open else c)[e_i], "side": side, "exposure": want[e_i - 1],
              "exit": dates[x_i] if x_kind < 2 else dates[-1],
              "exit_px": (o if x_kind == 0 else c)[x_i] if x_kind < 2 else c[-1],
              "ret": ret, "px_ret": px_ret, "sessions": sessions}
        if is_open:
            tr["open"] = True
        trades.append(tr)
    return {"equity": eq, "exposure": expo, "held": held, "trades": trades, "costs": costs, "turnover": turnover,
            "executions": executions, "no_open": no_open}


def _simulate(dates: list[str], c: list[float], o: list[float | None], cash_r: list[float], want: list[float | None],
              start: int, exec_mode: str = "OPEN", cost_bps: float = 5.0, slip_bps: float = 5.0, borrow: float = 0.0,
              band: float = 0.0) -> dict:
    """Reference implementation of the Rust twin rulebt_simulate (sidecar/native/src/rulebt.rs; the trade dicts are
    built by simulate). Change both together; test_native_rulebt checks that they agree exactly."""
    k = (cost_bps + slip_bps) / 1e4
    fee_d = borrow / 100 / ANN
    E, A, last = 1.0, 0.0, 0.0
    eq, expo, held = [1.0], [0.0], []
    trades: list[dict] = []
    cur: dict | None = None
    costs = traded_sum = 0.0
    n_trades_exec = no_open = 0

    def do_trade(i: int, w: float, E_pre: float, A_pre: float, px: float):
        nonlocal costs, traded_sum, cur, n_trades_exec, last
        traded = abs(w * E_pre - A_pre)
        cst = k * traded
        E_post = E_pre - cst
        costs += cst / E_pre
        traded_sum += traded / E_pre
        n_trades_exec += 1
        e0 = E_pre
        if cur is not None and _sgn(w) != cur["side"]:
            cur.update({"exit": dates[i], "exit_px": px, "ret": E_post / cur["_e0"] - 1,
                        "px_ret": cur["side"] * (px / cur["entry_px"] - 1), "sessions": i - cur["_i0"]})
            trades.append(cur)
            cur = None
            e0 = E_post   # a flip: the whole cost is charged to the trade that closes
        if cur is None and _sgn(w) != 0:
            cur = {"entry": dates[i], "entry_px": px, "side": _sgn(w), "exposure": w, "_e0": e0, "_i0": i}
        last = w
        return E_post, w * E_post

    for i in range(start + 1, len(dates)):
        w = want[i - 1]
        w = 0.0 if w is None else w
        go = _sgn(w) != _sgn(last) or abs(w - last) > band + 1e-12
        cash_int = cash_r[i] * (E - max(A, 0.0))
        fee = fee_d * max(-A, 0.0)
        held.append(A / E if E else 0.0)
        if exec_mode == "OPEN" and o[i]:
            A1 = A * o[i] / c[i - 1]
            E1 = (E - A) + A1
            if go:
                E1, A1 = do_trade(i, w, E1, A1, o[i])
            A2 = A1 * c[i] / o[i]
            E = (E1 - A1) + A2 + cash_int - fee
            A = A2
        else:
            if exec_mode == "OPEN" and go:
                no_open += 1
            A1 = A * c[i] / c[i - 1]
            E = (E - A) + A1 + cash_int - fee
            A = A1
            if go:
                E, A = do_trade(i, w, E, A, c[i])
        if E <= 0:
            E, A = 1e-12, 0.0   # ruin: equity wiped out (only possible with leverage or shorts)
        eq.append(E)
        expo.append(A / E)
    if cur is not None:
        cur.update({"exit": dates[-1], "exit_px": c[-1], "ret": eq[-1] / cur["_e0"] - 1,
                    "px_ret": cur["side"] * (c[-1] / cur["entry_px"] - 1), "sessions": len(dates) - 1 - cur["_i0"],
                    "open": True})
        trades.append(cur)
    for tr in trades:
        tr.pop("_e0", None)
        tr.pop("_i0", None)
    return {"equity": eq, "exposure": expo, "held": held, "trades": trades, "costs": costs, "turnover": traded_sum,
            "executions": n_trades_exec, "no_open": no_open}


# ---------------------------------------------------------------- metrics

def perf(values: list[float], dates: list[str], rf_index: list[float]) -> tuple[dict, list[float]]:
    """backtest.metrics (total, CAGR, vol, Sharpe vs the rf index, max DD) + Sortino and Calmar."""
    m, dd = _base_metrics(values, dates, rf_index)
    k = _kernel("sortino")
    res = k(values, rf_index) if k is not None else None
    sortino = res[0] if res is not None else _sortino(values, rf_index)
    calmar = (m["cagr"] / abs(m["max_drawdown"])) if m["cagr"] is not None and m["max_drawdown"] < 0 else None
    return m | {"sortino": sortino, "calmar": calmar}, dd


def _sortino(values: list[float], rf_index: list[float]) -> float | None:
    """Sortino of the daily excess over the rf index (None without returns or downside).

    Reference implementation of the Rust twin rulebt_sortino (sidecar/native/src/rulebt.rs) that perf runs when the
    extension is built (native.py). Change both together; test_native_rulebt checks that they agree exactly."""
    rets = [b / a - 1 for a, b in zip(values, values[1:]) if a]
    rf = [b / a - 1 for a, b in zip(rf_index, rf_index[1:])]
    ex = [r - f for r, f in zip(rets, rf)]
    sortino = None
    if ex:
        down = math.sqrt(sum(min(x, 0.0) ** 2 for x in ex) / len(ex) * ANN)
        sortino = (sum(ex) / len(ex) * ANN / down) if down > 0 else None
    return sortino


def trade_stats(trades: list[dict], exposure_held: list[float], years: float, sim: dict) -> dict:
    closed = [t for t in trades if not t.get("open")]
    wins = [t for t in closed if t["ret"] > 0]
    out = {
        "trades": len(trades), "closed": len(closed),
        "win_rate": len(wins) / len(closed) if closed else None,
        "avg_trade": sum(t["ret"] for t in closed) / len(closed) if closed else None,
        "avg_win": sum(t["ret"] for t in wins) / len(wins) if wins else None,
        "avg_loss": (sum(t["ret"] for t in closed if t["ret"] <= 0) / (len(closed) - len(wins))) if len(closed) > len(wins) else None,
        "avg_sessions": sum(t["sessions"] for t in trades) / len(trades) if trades else None,
    }
    k = _kernel("held_stats")
    res = k(exposure_held) if k is not None else None
    exposure, in_market, long_share, short_share = res if res is not None else _held_stats(exposure_held)
    return out | {
        "exposure": exposure, "time_in_market": in_market, "long_share": long_share, "short_share": short_share,
        "turnover_ann": sim["turnover"] / years if years > 0 else None,
        "costs": sim["costs"], "executions": sim["executions"],
    }


def _held_stats(exposure_held: list[float]) -> tuple[float, float, float, float]:
    """(average |exposure|, time in market, long share, short share) of the exposures held over each session.

    Reference implementation of the Rust twin rulebt_held_stats (sidecar/native/src/rulebt.rs) that trade_stats runs
    when the extension is built (native.py). Change both together; test_native_rulebt checks that they agree exactly."""
    n = len(exposure_held) or 1
    return (sum(abs(x) for x in exposure_held) / n,
            sum(1 for x in exposure_held if abs(x) > 1e-9) / n,
            sum(1 for x in exposure_held if x > 1e-9) / n,
            sum(1 for x in exposure_held if x < -1e-9) / n)


def _segment(series: dict[str, list[float] | None], dates: list[str], a: int, b: int, cdi: list[float]) -> dict:
    out = {}
    rf = cdi[a:b + 1]
    for name, s in series.items():
        if s is None:
            continue
        seg = s[a:b + 1]
        out[name] = perf([v / seg[0] for v in seg], dates[a:b + 1], rf)[0] if seg[0] else None
    return out


# ---------------------------------------------------------------- Monte Carlo

def quantile(xs: list[float], q: float) -> float:
    s = sorted(xs)
    pos = q * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _hist(xs: list[float], bins: int = 24) -> dict:
    k = _kernel("hist")
    res = k(xs, bins) if k is not None else None
    return {"edges": res[0], "counts": res[1]} if res is not None else _hist_py(xs, bins)


def _hist_py(xs: list[float], bins: int = 24) -> dict:
    """Reference implementation of the Rust twin rulebt_hist (sidecar/native/src/rulebt.rs). Change both together;
    test_native_rulebt checks that they agree exactly."""
    lo, hi = min(xs), max(xs)
    if hi - lo < 1e-12:
        hi = lo + 1e-6
    w = (hi - lo) / bins
    cnt = [0] * bins
    for x in xs:
        cnt[min(bins - 1, int((x - lo) / w))] += 1
    return {"edges": [lo + w * i for i in range(bins + 1)], "counts": cnt}


def monte_carlo(rets: list[float], days: int, n_paths: int = MC_DEFAULT, block: int = BLOCK_DEFAULT, seed: int = MC_SEED,
                cdi_cagr: float | None = None) -> dict:
    """Circular block bootstrap of daily returns: CAGR (over the same calendar span) and max drawdown per path."""
    n = len(rets)
    years = days / 365.25
    k = _kernel("mc_paths")
    res = k(rets, years, n_paths, block, seed) if k is not None else None
    cagrs, mdds, finals = res if res is not None else _mc_paths(rets, years, n_paths, block, seed)
    qs = (0.05, 0.25, 0.5, 0.75, 0.95)
    return {
        "n": n_paths, "block": block, "seed": seed, "sessions": n,
        "cagr": {f"p{int(q * 100)}": quantile(cagrs, q) for q in qs} | {"mean": sum(cagrs) / n_paths},
        "max_drawdown": {f"p{int(q * 100)}": quantile(mdds, q) for q in qs} | {"mean": sum(mdds) / n_paths},
        "prob_loss": sum(1 for f in finals if f < 1) / n_paths,
        "prob_below_cdi": (sum(1 for g in cagrs if g < cdi_cagr) / n_paths) if cdi_cagr is not None else None,
        "hist_cagr": _hist(cagrs), "hist_mdd": _hist(mdds),
    }


def _mc_paths(rets: list[float], years: float, n_paths: int, block: int, seed: int) -> tuple[list, list, list]:
    """(CAGR, max drawdown, final value) of each bootstrap path.

    Reference implementation of the Rust twin rulebt_mc_paths (sidecar/native/src/rulebt.rs) that monte_carlo runs
    when the extension is built (native.py). Change both together; test_native_rulebt checks that they agree exactly.
    (The twin raises ValueError for block < 1, where this loops forever.)"""
    rng = random.Random(seed)
    n = len(rets)
    cagrs, mdds, finals = [], [], []
    for _ in range(n_paths):
        v, peak, mdd, got = 1.0, 1.0, 0.0, 0
        while got < n:
            u = rng.randrange(n)
            for j in range(min(block, n - got)):
                v *= 1 + rets[(u + j) % n]
                if v > peak:
                    peak = v
                elif v / peak - 1 < mdd:
                    mdd = v / peak - 1
            got += min(block, n - got)
        finals.append(v)
        cagrs.append(v ** (1 / years) - 1 if years > 0 and v > 0 else -1.0)
        mdds.append(mdd)
    return cagrs, mdds, finals


# ---------------------------------------------------------------- walk-forward

_SIM_KEYS = {"exec_mode", "cost_bps", "slip_bps", "borrow", "band"}

def walk_forward(dates, c, o, cash_r, cdi_idx, rules, regime, sigma, side, vt, cap, start, sim_kw) -> dict | None:
    """Anchored yearly re-selection of the MA / price-MA / momentum parameters by in-sample Sharpe."""
    grids = []
    if rules.get("ma"):
        grids.append(("ma", WF_MA))
    if rules.get("pma"):
        grids.append(("pma", WF_PMA))
    if rules.get("mom"):
        grids.append(("mom", WF_MOM))
    if not grids:
        return None
    combos: list[dict] = [{}]
    for key, vals in grids:
        combos = [cb | {key: v} for cb in combos for v in vals]
    combos = combos[:WF_MAX_COMBOS]
    rule_sets = [rules | cb for cb in combos]
    runs = None
    kern = _kernel("wf_runs")
    if kern is not None and set(sim_kw) <= _SIM_KEYS:
        args = [_rule_args(rl) for rl in rule_sets]
        runs = kern(c, o, cash_r, cdi_idx if any(a[3] and a[4] for a in args) else None, args, regime, LONG_KEYS,
                    sigma, side, vt, cap, start, len(dates), sim_kw.get("exec_mode", "OPEN"),
                    sim_kw.get("cost_bps", 5.0), sim_kw.get("slip_bps", 5.0), sim_kw.get("borrow", 0.0),
                    sim_kw.get("band", 0.0))
    if runs is None:
        runs = _wf_runs(dates, c, o, cash_r, cdi_idx, rule_sets, regime, sigma, side, vt, cap, start, sim_kw)
    td = dates[start:]
    rf = [b / a - 1 for a, b in zip(cdi_idx[start:], cdi_idx[start + 1:])] if cdi_idx else [0.0] * (len(td) - 1)
    year_first = {}
    for i in range(1, len(td)):
        year_first.setdefault(td[i][:4], i)   # index into the return lists (return i-1 → day td[i])
    years = sorted(year_first)
    y0 = int(td[0][:4]) + WF_MIN_YEARS + (0 if td[0][5:] <= "01-15" else 1)
    oos_years = [y for y in years if int(y) >= y0]
    if not oos_years:
        return {"years": [], "note": "período curto: o walk-forward precisa de 2 anos completos dentro da amostra"}
    k = (sim_kw.get("cost_bps", 0) + sim_kw.get("slip_bps", 0)) / 1e4
    spans = []
    for yi, y in enumerate(oos_years):
        a = year_first[y] - 1
        b = (year_first[oos_years[yi + 1]] - 1) if yi + 1 < len(oos_years) else len(td) - 1
        spans.append((a, b))
    select = getattr(runs, "select", None)   # the Rust RulebtWfRuns keeps the grid's series on its side
    res = select(rf, spans, k) if select is not None else None
    if res is None:
        if select is not None:
            runs = [runs.run(j) for j in range(len(runs))]
        res = _wf_select([r for r, _ in runs], [e for _, e in runs], rf, spans, k)
    picks, eq = res
    sel = [{"year": int(y), "params": combos[best], "is_sharpe": score, "ret": ret}
           for y, (best, score, ret) in zip(oos_years, picks)]
    a0 = year_first[oos_years[0]] - 1
    wf_dates = td[a0:a0 + len(eq)]
    return {"years": sel, "start": wf_dates[0], "dates": wf_dates, "equity": eq, "grid": len(combos),
            "trials": wf_trials(runs, combos, rf), "_a0": a0}


WF_PBO_BLOCKS = 16


def wf_trials(runs, combos: list[dict], rf: list[float]) -> dict:
    """Every configuration of the walk-forward grid as a trial for overfit.py (DSR from the measured trial variance,
    PBO from the real matrix): {n, params, sharpe_ann, n_obs, periods_per_year, pbo} — each configuration's annualised
    Sharpe of its daily excess returns over the CDI across the whole test (mean ÷ sample sd × √252, None when flat) and
    the PBO by CSCV (overfit.pbo_cscv, WF_PBO_BLOCKS blocks) over the days × configurations matrix of those excess
    returns ({value: None, reason {pt, en}} when it does not apply). runs: the grid's (returns, exposure) list or the
    Rust RulebtWfRuns, whose .trials computes the same on its side."""
    from . import overfit
    kern = getattr(runs, "trials", None)
    if kern is not None:
        got = kern(rf, ANN, WF_PBO_BLOCKS, overfit.PBO_MAX_COMBINATIONS, overfit.PBO_SEED, overfit.PBO_WORK,
                   overfit.PBO_MIN_ROWS_PER_BLOCK)
        if got is not None:
            return {"n": len(combos), "params": combos, "sharpe_ann": got[0], "n_obs": len(rf), "periods_per_year": ANN,
                    "pbo": got[1]}
    return _wf_trials(runs, combos, rf)


def _wf_trials(runs, combos: list[dict], rf: list[float]) -> dict:
    """Reference implementation of the Rust twin RulebtWfRuns.trials (sidecar/native/src/rulebt.rs, PBO through
    overfit.rs pbo_core) that wf_trials runs when the extension is built (native.py). Change both together;
    test_native_rulebt checks that they agree exactly."""
    from . import overfit
    series = [runs.run(j)[0] for j in range(len(runs))] if hasattr(runs, "run") else [r for r, _ in runs]
    ex = [[x - f for x, f in zip(r, rf)] for r in series]
    sharpes = []
    for e in ex:
        n = len(e)
        sd = None
        if n >= 2:
            m = sum(e) / n
            sd = math.sqrt(sum((x - m) ** 2 for x in e) / (n - 1))
        sharpes.append(m / sd * math.sqrt(ANN) if sd else None)
    out = {"n": len(combos), "params": combos, "sharpe_ann": sharpes, "n_obs": len(rf), "periods_per_year": ANN}
    if len(ex) < 2:
        out["pbo"] = {"value": None, "reason": {"pt": "uma configuração só: não há escolha a avaliar",
                                                "en": "a single configuration: no selection to assess"}}
        return out
    try:
        out["pbo"] = overfit.pbo_cscv(list(zip(*ex)), WF_PBO_BLOCKS)
    except ValueError as e:
        out["pbo"] = {"value": None, "reason": {"pt": str(e), "en": str(e)}}
    return out


def _wf_runs(dates, c, o, cash_r, cdi_idx, rule_sets, regime, sigma, side, vt, cap, start, sim_kw) -> list[tuple]:
    """(daily strategy returns, exposure) of each rule set over the whole test.

    Reference implementation of the Rust twin rulebt_wf_runs (sidecar/native/src/rulebt.rs) that walk_forward runs
    when the extension is built (native.py). Change both together; test_native_rulebt checks that they agree exactly."""
    runs = []
    for rl in rule_sets:
        d = directions(c, rl, cdi_idx, regime)
        w = targets(d, sigma, side, vt, cap)
        s = simulate(dates, c, o, cash_r, w, start, **sim_kw)
        e = s["equity"]
        runs.append(([b / a - 1 for a, b in zip(e, e[1:])], s["exposure"]))
    return runs


def _wf_select(rets: list[list[float]], expos: list[list[float]], rf: list[float], spans: list[tuple[int, int]],
               k: float) -> tuple[list[tuple], list[float]]:
    """For each out-of-sample span [a, b) of the return lists: the rule set with the best Sharpe on the returns before
    a, its score and its return over the span (a switch pays k × the change of exposure); and the stitched equity.

    Reference implementation of the Rust twin RulebtWfRuns.select (sidecar/native/src/rulebt.rs) that walk_forward
    runs when the extension is built (native.py). Change both together; test_native_rulebt checks that they agree
    exactly."""
    stitched, picks, prev = [], [], None
    for a, b in spans:
        def sharpe(r):
            ex = [x - f for x, f in zip(r[:a], rf[:a])]
            if len(ex) < 60:
                return -math.inf
            m = sum(ex) / len(ex)
            sd = math.sqrt(sum((x - m) ** 2 for x in ex) / (len(ex) - 1))
            return m / sd * math.sqrt(ANN) if sd > 0 else -math.inf
        scores = [sharpe(r) for r in rets]
        best = max(range(len(rets)), key=lambda j: scores[j])
        seg = list(rets[best][a:b])
        if prev is not None and prev != best and seg:
            dpos = abs(expos[best][a] - expos[prev][a])
            seg[0] = (1 + seg[0]) * (1 - k * dpos) - 1
        stitched += seg
        picks.append((best, scores[best], math.prod(1 + x for x in seg) - 1 if seg else None))
        prev = best
    eq = [1.0]
    for x in stitched:
        eq.append(eq[-1] * (1 + x))
    return picks, eq


# ---------------------------------------------------------------- data

def _bars(ticker: str) -> tuple[list[str], list[float], list[float | None], str, str | None, str]:
    """(dates, adjusted closes, adjusted opens, source, name, currency) through the CHART price path."""
    t = ticker.upper()
    from . import store
    if t.startswith("^"):
        from . import stats_api
        _, src = stats_api.closes(t)
        rows = store.rows("SELECT date, open, close FROM price_bar WHERE ticker=? ORDER BY date", (t,))
        ds, cs, os_ = [], [], []
        for r in rows:
            if r["close"] and r["close"] > 0 and (not ds or r["date"] > ds[-1]):
                ds.append(r["date"])
                cs.append(float(r["close"]))
                os_.append(float(r["open"]) if r["open"] and r["open"] > 0 else None)
        return ds, cs, os_, src, stats_api.label(t), "BRL"
    from .app import h_prices  # lazy: app imports the feature modules
    d = h_prices({}, t)
    sec = d.get("security") or {}
    ds, cs, os_ = [], [], []
    for b in d["bars"]:
        cl = b.get("close")
        if not cl or cl <= 0:
            continue
        adj = b.get("adj_close") or cl
        f = adj / cl
        op = b.get("open")
        ds.append(b["date"])
        cs.append(float(adj))
        os_.append(float(op) * f if op and op > 0 else None)
    return ds, cs, os_, " + ".join(d.get("sources") or []), sec.get("name"), (sec.get("currency") or "BRL")


def _bad_opens(c: list[float], o: list[float | None]) -> int:
    """Drop opens that cannot belong to the same price scale as the closes (unadjusted split prints): > ×3 or < ÷3 of
    the previous close. Returns how many were dropped (the trade on such a day is done at the close)."""
    bad = 0
    for i in range(1, len(o)):
        if o[i] is not None and not (c[i - 1] / 3 < o[i] < c[i - 1] * 3):
            o[i] = None
            bad += 1
    return bad


# ---------------------------------------------------------------- handler helpers

def _num(q, key, default, lo, hi, kind=float):
    v = q.get(key)
    if v is None or str(v).strip() == "":
        return default
    try:
        x = kind(str(v).replace(",", ".").replace("%", ""))
    except ValueError:
        raise ValueError(f"{key} inválido: {v} / invalid {key}: {v}") from None
    if not lo <= x <= hi:
        raise ValueError(f"{key} deve estar entre {lo} e {hi} / {key} must be between {lo} and {hi}")
    return x


def _choice(q, key, default, options):
    v = (q.get(key) or default).upper()
    if v not in options:
        raise ValueError(f"{key} ∈ {list(options)}")
    return v


def _ma(raw):
    if not raw:
        return None
    parts = [p for p in str(raw).replace(";", ",").replace("/", ",").replace(" ", ",").split(",") if p]
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise ValueError("ma=rápida,lenta (ex.: 50,200) / ma=fast,slow (e.g. 50,200)")
    f, s = int(parts[0]), int(parts[1])
    if not 2 <= f < s <= 400:
        raise ValueError("ma: 2 ≤ rápida < lenta ≤ 400 / ma: 2 ≤ fast < slow ≤ 400")
    return (f, s)


def _rule_text(rules: dict, vt, vol_model: str, cap: float, side: str) -> list[dict]:
    out = []
    if rules.get("ma"):
        f, s = rules["ma"]
        out.append({"id": "MA", "pt": f"Cruzamento de médias: MM{f} > MM{s}", "en": f"MA cross: SMA{f} > SMA{s}"})
    if rules.get("pma"):
        n = rules["pma"]
        out.append({"id": "PMA", "pt": f"Preço acima da MM{n}", "en": f"Price above SMA{n}"})
    if rules.get("mom"):
        n = rules["mom"]
        ref = rules.get("momref") == "CDI"
        out.append({"id": "MOM", "pt": f"Momento {n}m > {'CDI' if ref else '0'}", "en": f"{n}m momentum > {'CDI' if ref else '0'}"})
    if rules.get("regm"):
        out.append({"id": "REGM", "pt": f"Regime HMM (K={rules['k']}) em Alta/Lateral", "en": f"HMM regime (K={rules['k']}) in Bull/Sideways"})
    if vt is not None:
        out.append({"id": "VT", "pt": f"Vol-alvo {vt * 100:g}% ({vol_model}, teto {cap:g}×)", "en": f"Vol target {vt * 100:g}% ({vol_model}, cap {cap:g}×)"})
    if not out:
        out.append({"id": "BH", "pt": "Sem regra: sempre comprado (compra e mantém com custos)", "en": "No rule: always long (buy & hold with costs)"})
    if side == "LS":
        out.append({"id": "LS", "pt": "Vendido quando todas as regras indicam −1", "en": "Short when every rule says −1"})
    return out


def run(dates, c, o, cash_r, cdi_idx, cfg: dict) -> dict:
    """Pure engine over prepared bars (the handler adds data loading, caching and provenance)."""
    t0 = time.perf_counter()
    rules = cfg["rules"]
    n = len(dates)
    i_win = max(1, bisect_left(dates, cfg["window_start"]))
    r = log_returns(c)
    first_fit = max(i_win, MIN_FIT) if cfg["fit"] == "EXPANDING" else 1
    notes: list[str] = []
    refits: dict[str, list] = {}
    regime = None
    if rules.get("regm"):
        if first_fit >= n - 20:
            raise ValueError(f"histórico curto para o HMM: {n - 1} retornos ({MIN_FIT} antes do início necessários) / short history for the HMM: {n - 1} returns ({MIN_FIT} needed before the start)")
        regime, refits["hmm"] = hmm_states(r, rules["k"], cfg["fit"], first_fit, dates)
    sigma = None
    if cfg["vt"] is not None:
        if cfg["vol"] == "GARCH":
            if first_fit >= n - 20:
                raise ValueError(f"histórico curto para o GARCH: {n - 1} retornos ({MIN_FIT} antes do início necessários) / short history for the GARCH: {n - 1} returns ({MIN_FIT} needed before the start)")
            sigma, refits["garch"] = garch_sigma(r, cfg["fit"], first_fit, dates)
        else:
            sigma = ewma_sigma(r)
    d = directions(c, rules, cdi_idx, regime)
    want = targets(d, sigma, cfg["side"], cfg["vt"], cfg["cap"])
    ready = next((i for i in range(i_win, n) if want[i] is not None), None)
    if ready is None or ready >= n - 60:
        raise ValueError("histórico curto: os sinais só ficam disponíveis no fim da série (aumente o período ou reduza as janelas) / short history: signals only become available at the end of the series (increase the period or reduce the windows)")
    start = ready
    if start > i_win:
        notes.append(f"início em {dates[start]} (primeiro pregão com todos os sinais; aquecimento antes do período pedido "
                     f"insuficiente)")
    sim_kw = {"exec_mode": cfg["exec"], "cost_bps": cfg["cost"], "slip_bps": cfg["slip"], "borrow": cfg["borrow"], "band": cfg["band"]}
    sim = simulate(dates, c, o, cash_r, want, start, **sim_kw)
    td = dates[start:]
    eq = sim["equity"]
    bh = [x / c[start] for x in c[start:]]
    cdi = [x / cdi_idx[start] for x in cdi_idx[start:]] if cdi_idx else None
    rf = cdi or [1.0] * len(td)
    m, dd = perf(eq, td, rf)
    mb, ddb = perf(bh, td, rf)
    mc_ = perf(cdi, td, rf)[0] if cdi else None
    years = max(m["days"] / 365.25, 1e-9)
    st = trade_stats(sim["trades"], sim["held"], years, sim)
    m |= st
    m["excess_cagr_bh"] = (m["cagr"] - mb["cagr"]) if m["cagr"] is not None and mb["cagr"] is not None else None
    m["excess_cagr_cdi"] = (m["cagr"] - mc_["cagr"]) if mc_ and m["cagr"] is not None and mc_["cagr"] is not None else None
    if sim["no_open"]:
        notes.append(f"{sim['no_open']} execução(ões) no fechamento por falta de abertura no pregão")

    # in-sample × out-of-sample
    L = len(td)
    if cfg["split_date"]:
        k = bisect_left(td, cfg["split_date"])
    else:
        k = round(cfg["split_pct"] * (L - 1))
    if not 60 <= k <= L - 61:
        k = None
        notes.append("divisão dentro × fora da amostra ignorada: cada parte precisa de pelo menos 60 pregões")
    split = None
    if k is not None:
        ser = {"strategy": eq, "bh": bh, "cdi": cdi}
        split = {"date": td[k], "index": k, "is": _segment(ser, td, 0, k, rf), "oos": _segment(ser, td, k, L - 1, rf),
                 "is_sessions": k, "oos_sessions": L - 1 - k}

    # walk-forward
    wf = None
    if cfg["wf"]:
        wf = walk_forward(dates, c, o, cash_r, cdi_idx, rules, regime, sigma, cfg["side"], cfg["vt"], cfg["cap"], start, sim_kw)
        if wf is None:
            notes.append("walk-forward: só se aplica às regras com parâmetro (médias, preço × média, momento)")
        elif wf.get("dates"):
            a0 = wf.pop("_a0")
            seg_rf = rf[a0:a0 + len(wf["equity"])]
            wf["metrics"] = perf(wf["equity"], wf["dates"], seg_rf)[0]
            ref = eq[a0:a0 + len(wf["equity"])]
            wf["fixed_metrics"] = perf([v / ref[0] for v in ref], wf["dates"], seg_rf)[0]
            refb = bh[a0:a0 + len(wf["equity"])]
            wf["bh_metrics"] = perf([v / refb[0] for v in refb], wf["dates"], seg_rf)[0]
            wf["equity"] = [round(v, 6) for v in wf["equity"]]

    # Monte Carlo
    mc = None
    if cfg["mc"]:
        rets = [b / a - 1 for a, b in zip(eq, eq[1:])]
        mc = monte_carlo(rets, m["days"], cfg["mc"], cfg["block"], MC_SEED, mc_["cagr"] if mc_ else None)
        mc["actual"] = {"cagr": m["cagr"], "max_drawdown": m["max_drawdown"]}

    trades = [{**tr, "entry_px": round(tr["entry_px"], 4), "exit_px": round(tr["exit_px"], 4)} for tr in sim["trades"]]
    return {
        "start": td[0], "end": td[-1], "sessions": L - 1, "requested_start": dates[i_win],
        "dates": td, "equity": [round(v, 6) for v in eq], "bh": [round(v, 6) for v in bh],
        "cdi": [round(v, 6) for v in cdi] if cdi else None,
        "drawdown": [round(v, 5) for v in dd], "drawdown_bh": [round(v, 5) for v in ddb],
        "exposure": [round(v, 4) for v in sim["exposure"]],
        "metrics": {"strategy": m, "bh": mb, "cdi": mc_},
        "split": split, "walk_forward": wf, "monte_carlo": mc, "trades": trades,
        "refits": refits, "notes": notes,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000),
    }


def h_rbt(q, ticker):
    """Rule back-test of one security: ma=fast,slow · pma=n · mom=months (momref=0|CDI) · regm=1 (k=2..5) ·
    vt=target vol % (vol=EWMA|GARCH, cap, band) · side=LONG|LS · exec=OPEN|CLOSE · cost / slip bps · borrow % a.a. ·
    cash=CDI|ZERO · fit=EXPANDING|FULL · split=YYYY-MM-DD or % · wf=1 · mc=N (0 = off) · block · years."""
    t = ticker.upper()
    years = _num(q, "years", 10, 1, 30, int)
    rules: dict = {"ma": _ma(q.get("ma"))}
    rules["pma"] = _num(q, "pma", None, 2, 400, int)
    rules["mom"] = _num(q, "mom", None, 1, 24, int)
    rules["momref"] = _choice(q, "momref", "0", ("0", "CDI"))
    rules["regm"] = (q.get("regm") or "0") in ("1", "true", "on", "yes")
    rules["k"] = _num(q, "k", 4, 2, 5, int)
    vt = _num(q, "vt", None, 1, 100)
    vt = vt / 100 if vt is not None else None
    vol_model = _choice(q, "vol", "EWMA", ("EWMA", "GARCH"))
    cap = _num(q, "cap", 1.0, 0.1, 3.0)
    band = _num(q, "band", 0.10, 0.0, 1.0)
    side = _choice(q, "side", "LONG", ("LONG", "LS"))
    exec_mode = _choice(q, "exec", "OPEN", ("OPEN", "CLOSE"))
    cost = _num(q, "cost", 5.0, 0, 500)
    slip = _num(q, "slip", 5.0, 0, 500)
    borrow = _num(q, "borrow", 0.0, 0, 50)
    fit = _choice(q, "fit", "EXPANDING", ("EXPANDING", "FULL"))
    split_raw = (q.get("split") or "70").strip()
    split_date, split_pct = None, None
    if len(split_raw) == 10 and split_raw[4] == "-":
        date.fromisoformat(split_raw)
        split_date = split_raw
    else:
        split_pct = _num({"split": split_raw}, "split", 70, 10, 90) / 100
    wf = (q.get("wf") or "0") in ("1", "true", "on", "yes")
    mc_n = _num(q, "mc", MC_DEFAULT, 0, 2000, int)
    if 0 < mc_n < 100:
        raise ValueError("mc: 0 (desligado) ou de 100 a 2000 trajetórias / mc: 0 (off) or 100 to 2000 paths")
    block = _num(q, "block", BLOCK_DEFAULT, 5, 126, int)

    ds, cs, os_, source, name, currency = _bars(t)
    if len(ds) < 120:
        raise LookupError(f"{t}: histórico curto ({len(ds)} pregões) / {t}: short history ({len(ds)} trading days)")
    cash = _choice(q, "cash", "CDI" if currency == "BRL" else "ZERO", ("CDI", "ZERO"))
    window_start = (date.fromisoformat(ds[-1]) - timedelta(days=round(365.25 * years))).isoformat()
    # warm-up kept before the window: indicators and, for expanding fits, up to MAX_FIT returns of fit history
    warm = max([EWMA_SEED + 1, (rules["ma"] or (0, 0))[1], rules["pma"] or 0, (rules["mom"] or 0) * 21 + 1]
               + ([MAX_FIT + 1] if (rules["regm"] or (vt is not None and vol_model == "GARCH")) else [])
               + ([max(WF_MA[-1][1], WF_PMA[-1], WF_MOM[-1] * 21 + 1)] if wf else []))
    i_win = bisect_left(ds, window_start)
    lo = max(0, i_win - warm)
    ds, cs, os_ = ds[lo:], cs[lo:], os_[lo:]
    bad = _bad_opens(cs, os_)
    cfg = {"rules": rules, "vt": vt, "vol": vol_model, "cap": cap, "band": band if vt is not None else 0.0, "side": side,
           "exec": exec_mode, "cost": cost, "slip": slip, "borrow": borrow if side == "LS" else 0.0, "fit": fit,
           "split_date": split_date, "split_pct": split_pct, "wf": wf, "mc": mc_n, "block": block,
           "window_start": window_start, "cash": cash}
    sig = "|".join(f"{k}={cfg[k]}" for k in sorted(cfg) if k != "rules") + "|" + "|".join(f"{k}={rules[k]}" for k in sorted(rules))
    key = f"rbt:v{CACHE_VERSION}:{t}:{sig}:{ds[-1]}:{len(ds)}:{cs[-1]:.6g}"

    def compute():
        notes = []
        cdi_idx = None
        try:
            from . import quantdata
            # from the momentum look-back before the window on (cash accrues only after the start; the HMM/GARCH
            # fit history further back needs no CDI) — a shorter SGS 12 request than the whole warm-up
            since = ds[max(0, bisect_left(ds, window_start) - (rules["mom"] or 0) * 21 - 5)]
            rates = quantdata.cdi_rates(since)
            cdi_idx = quantdata.cdi_index(ds, rates) if rates else None
        except Exception as e:  # CDI unavailable: cash earns nothing, Sharpe against 0
            notes.append(f"CDI indisponível ({e}): caixa sem remuneração e Sharpe contra taxa zero")
        if cdi_idx is None and cash == "CDI":
            notes.append("sem CDI: caixa sem remuneração")
        cash_r = [0.0] + ([b / a - 1 for a, b in zip(cdi_idx, cdi_idx[1:])] if cdi_idx and cash == "CDI" else [0.0] * (len(ds) - 1))
        out = run(ds, cs, os_, cash_r, cdi_idx, cfg)
        out["notes"] = notes + out["notes"]
        return out
    data, ingested, _ = kvcache.cached(key, CACHE_TTL, compute)
    notes = list(data["notes"])
    if bad:
        notes.append(f"{bad} abertura(s) fora da escala dos fechamentos descartada(s) (execução no fechamento nesses dias)")
    if currency != "BRL":
        notes.append(f"ativo em {currency}, sem conversão cambial; o CDI (BRL) é só referência"
                     + ("" if cash == "ZERO" else " e remunera o caixa — moedas misturadas"))
    if side == "LS" and borrow == 0:
        notes.append("vendido sem taxa de aluguel (borrow=0): informe a taxa para um resultado realista")
    biases = [
        "Sem impostos (IR 15% sobre ganhos; day trade 20%), sem chamada de margem nem limite de liquidez além dos bps.",
        "Os parâmetros das regras foram escolhidos por você, possivelmente olhando o passado: o período fora da amostra só "
        "é limpo se não foram ajustados nele (use o walk-forward para a escolha automática ano a ano).",
    ]
    if fit == "FULL" and (rules["regm"] or (vt is not None and vol_model == "GARCH")):
        biases.insert(0, "Ajuste FULL: HMM/GARCH estimados na amostra inteira — os parâmetros viram o futuro (dentro da "
                         "amostra). Use EXPANDING para reajuste anual só com o passado.")
    return {
        "ticker": t, "name": name, "source": source, "currency": currency, "years": years, "computed_at": ingested,
        "params": {"ma": list(rules["ma"]) if rules["ma"] else None, "pma": rules["pma"], "mom": rules["mom"],
                   "momref": rules["momref"], "regm": rules["regm"], "k": rules["k"], "vt": vt, "vol": vol_model,
                   "cap": cap, "band": cfg["band"], "side": side, "exec": exec_mode, "cost": cost, "slip": slip,
                   "borrow": cfg["borrow"], "cash": cash, "fit": fit, "split": split_date or split_pct, "wf": wf,
                   "mc": mc_n, "block": block},
        "rules": _rule_text(rules, vt, vol_model, cap, side),
        **{k: v for k, v in data.items() if k != "notes"}, "notes": notes, "biases": biases,
        "timing": {"pt": f"Sinal no fechamento do pregão t com dados até t; execução na {'abertura' if exec_mode == 'OPEN' else 'fechamento'} "
                         f"de t+1. Custos {cost:g} + {slip:g} bps (derrapagem) sobre o valor negociado.",
                   "en": f"Signal at the close of session t from data up to t; executed at the {'open' if exec_mode == 'OPEN' else 'close'} "
                         f"of t+1. Costs {cost:g} + {slip:g} bps (slippage) on the traded notional."},
    }


ROUTES_GET = [(r"^/api/rbt/([A-Za-z0-9.\-^]+)$", h_rbt)]
