"""Portfolio optimisation (PORTOPT): minimum variance, maximum Sharpe, risk parity and equal weight over a ticker
list (default: the current LEDGER holdings), long-only with a cap (and an optional floor) per asset.

Inputs: daily total-return series (quantdata.series: proceeds reinvested at the ex-date close, USD assets in BRL at
PTAX) on the dates every asset traded inside the window. μ = mean daily simple return × 252 (arithmetic); Σ = daily
covariance × 252, either the sample covariance (n − 1) or Ledoit–Wolf (2004) shrinkage toward a scaled identity
(closed form, the shrinkage intensity δ is reported). Risk-free = CDI (BCB SGS 12, % a.d.): mean daily rate over the
same dates × 252, the same convention as μ.

Solvers (stdlib, exact up to rounding for n ≤ 40):
  - quadratic programme  min ½w'Qw − c'w  s.t. Aw = b, lo ≤ w ≤ hi  by a primal active-set method (Nocedal & Wright,
    algorithm 16.3) from a feasible start — minimum variance (Σw = 1) and every frontier point (Σw = 1, μ'w = m);
  - maximum return: greedy fill of the highest μ (a linear programme over a capped simplex);
  - efficient frontier: 20 target returns evenly spaced from the minimum-variance return to the maximum return;
  - maximum Sharpe: best frontier point, refined by golden-section search on the target return between its
    neighbours (the Sharpe ratio is quasi-concave along the efficient frontier);
  - risk parity (equal risk contribution): Spinu's convex problem min ½y'Σy − Σ b_i ln y_i by cyclical coordinate
    descent (Griveau-Billion, Richard & Roncalli 2013), w = y / Σy. Long-only; the cap is not imposed (it would break
    the equal contributions) — a breach is reported.
Risk contributions are the Euler split of σ_p: w_i (Σw)_i / w'Σw (they add up to 100%).
Caveats: historical μ is a noisy estimate of expected return and maximum-Sharpe weights are very sensitive to it;
past covariance is not future covariance; no transaction costs or taxes.
"""

import math
from datetime import date

PER_YEAR = 252
MAX_ASSETS = 40
MIN_OBS = 120          # common daily returns needed in the window
WINDOWS = {"1Y": 365, "2Y": 730, "3Y": 1095, "5Y": 1826}
N_FRONTIER = 20
METHODS = [  # (id, pt, en)
    ("MINVAR", "Mínima variância", "Minimum variance"),
    ("MAXSHARPE", "Máximo Sharpe", "Maximum Sharpe"),
    ("RP", "Paridade de risco", "Risk parity"),
    ("EW", "Pesos iguais", "Equal weight"),
]


# ---------------------------------------------------------------- linear algebra

def solve(M: list[list[float]], rhs: list[float], tol: float = 1e-14) -> list[float] | None:
    """Gaussian elimination with partial pivoting; None when the matrix is (numerically) singular."""
    n = len(rhs)
    a = [row[:] + [rhs[i]] for i, row in enumerate(M)]
    scale = max((abs(x) for row in M for x in row), default=0.0) or 1.0
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) <= tol * scale:
            return None
        a[col], a[piv] = a[piv], a[col]
        p = a[col][col]
        for r in range(col + 1, n):
            f = a[r][col] / p
            if f:
                ar, ac = a[r], a[col]
                for k in range(col, n + 1):
                    ar[k] -= f * ac[k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (a[r][n] - sum(a[r][k] * x[k] for k in range(r + 1, n))) / a[r][r]
    return x


def mat_vec(M: list[list[float]], v: list[float]) -> list[float]:
    return [sum(a * b for a, b in zip(row, v)) for row in M]


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def inverse(M: list[list[float]]) -> list[list[float]] | None:
    n = len(M)
    cols = []
    for j in range(n):
        x = solve(M, [1.0 if i == j else 0.0 for i in range(n)])
        if x is None:
            return None
        cols.append(x)
    return [[cols[j][i] for j in range(n)] for i in range(n)]


# ---------------------------------------------------------------- covariance

def mean_cov(cols: list[list[float]]) -> tuple[list[float], list[list[float]]]:
    """Means and sample covariance (n − 1) of equally long return columns."""
    n = len(cols[0])
    mu = [sum(c) / n for c in cols]
    xs = [[x - m for x in c] for c, m in zip(cols, mu)]
    p = len(cols)
    cov = [[0.0] * p for _ in range(p)]
    for i in range(p):
        for j in range(i, p):
            cov[i][j] = cov[j][i] = dot(xs[i], xs[j]) / (n - 1)
    return mu, cov


def ledoit_wolf(cols: list[list[float]]) -> tuple[list[list[float]], float]:
    """Ledoit & Wolf (2004) shrinkage of the covariance toward μ·I, μ = tr(S)/p, on demeaned returns.

    S = X'X / n (maximum likelihood), d² = ‖S − μI‖² / p, b̄² = Σ_k ‖x_k x_k' − S‖² / (n² p), b² = min(b̄², d²),
    δ = b² / d²; returns (δ μ I + (1 − δ) S, δ). ‖·‖ is the Frobenius norm. Uses ‖x_k x_k' − S‖² summed over k
    = Σ_k (x_k'x_k)² − n ‖S‖² (since S is the mean of x_k x_k')."""
    p, n = len(cols), len(cols[0])
    xs = [[x - sum(c) / n for x in c] for c in cols]
    S = [[0.0] * p for _ in range(p)]
    for i in range(p):
        for j in range(i, p):
            S[i][j] = S[j][i] = dot(xs[i], xs[j]) / n
    mu = sum(S[i][i] for i in range(p)) / p
    s2 = sum(x * x for row in S for x in row)
    d2 = (s2 - 2 * mu * mu * p + p * mu * mu) / p          # ‖S − μI‖² / p  (tr S = pμ)
    sq = [sum(xs[i][k] ** 2 for i in range(p)) for k in range(n)]
    b2bar = (sum(v * v for v in sq) - n * s2) / (n * n * p)
    b2 = min(max(b2bar, 0.0), d2)
    delta = b2 / d2 if d2 > 0 else 0.0
    shrunk = [[delta * mu * (i == j) + (1 - delta) * S[i][j] for j in range(p)] for i in range(p)]
    return shrunk, delta


# ---------------------------------------------------------------- solvers

def qp(Q: list[list[float]], c: list[float], A: list[list[float]], b: list[float], lo: list[float], hi: list[float],
       w0: list[float], tol: float = 1e-11) -> list[float]:
    """min ½w'Qw − c'w  s.t. Aw = b, lo ≤ w ≤ hi — primal active set from a feasible w0 (Q positive semi-definite,
    positive definite on the null space of the active constraints; rows of A independent)."""
    n, k = len(c), len(A)
    w = list(w0)
    work: dict[int, str] = {}                       # bounds held active: i -> "lo" | "hi"
    for _ in range(30 * n + 200):
        g = [gi - ci for gi, ci in zip(mat_vec(Q, w), c)]
        free = [i for i in range(n) if i not in work]
        m = len(free)
        M = [[0.0] * (m + k) for _ in range(m + k)]
        for a, i in enumerate(free):
            row = M[a]
            for bb, j in enumerate(free):
                row[bb] = Q[i][j]
            for r in range(k):
                row[m + r] = -A[r][i]
                M[m + r][a] = A[r][i]
        sol = solve(M, [-g[i] for i in free] + [0.0] * k)
        if sol is None:                             # degenerate: no move inside the working set
            step, nu = [0.0] * m, _least_squares_nu(A, g, free)
        else:
            step, nu = sol[:m], sol[m:]
        if max((abs(x) for x in step), default=0.0) <= tol:
            gscale = 1e-12 * (1 + max(abs(x) for x in g))
            worst, drop = -gscale, None
            for i, side in sorted(work.items()):
                lam = g[i] - sum(A[r][i] * nu[r] for r in range(k))
                mult = lam if side == "lo" else -lam
                if mult < worst:
                    worst, drop = mult, i
            if drop is None:
                return [min(max(x, l_), h_) for x, l_, h_ in zip(w, lo, hi)]
            del work[drop]
            continue
        alpha, block = 1.0, None
        for a, i in enumerate(free):
            p = step[a]
            if p < -1e-15:
                s = (lo[i] - w[i]) / p
            elif p > 1e-15:
                s = (hi[i] - w[i]) / p
            else:
                continue
            if s < alpha:
                alpha, block = max(s, 0.0), (i, "lo" if p < 0 else "hi")
        for a, i in enumerate(free):
            w[i] += alpha * step[a]
        if block:
            i, side = block
            w[i] = lo[i] if side == "lo" else hi[i]
            work[i] = side
    raise ArithmeticError("otimizador não convergiu")


def _least_squares_nu(A: list[list[float]], g: list[float], free: list[int]) -> list[float]:
    """Equality multipliers that best fit g on the free set (ridge-regularised normal equations)."""
    k = len(A)
    N = [[sum(A[r][i] * A[s][i] for i in free) + (1e-12 if r == s else 0.0) for s in range(k)] for r in range(k)]
    return solve(N, [sum(A[r][i] * g[i] for i in free) for r in range(k)]) or [0.0] * k


def bounds(n: int, max_w: float, min_w: float = 0.0) -> tuple[list[float], list[float]]:
    if n < 1:
        raise ValueError("nenhum ativo")
    if not 0 <= min_w <= max_w <= 1:
        raise ValueError("pesos: 0 ≤ mínimo ≤ máximo ≤ 100%")
    if n * max_w < 1 - 1e-12 or n * min_w > 1 + 1e-12:
        raise ValueError(f"inviável: {n} ativos com peso entre {min_w:.0%} e {max_w:.0%} não somam 100%")
    return [min_w] * n, [max_w] * n


def _ridge(cov: list[list[float]]) -> list[list[float]]:
    eps = 1e-12 * (sum(cov[i][i] for i in range(len(cov))) / len(cov) or 1.0)
    return [[x + (eps if i == j else 0.0) for j, x in enumerate(row)] for i, row in enumerate(cov)]


def min_variance(cov: list[list[float]], lo: list[float], hi: list[float]) -> list[float]:
    n = len(cov)
    return qp(_ridge(cov), [0.0] * n, [[1.0] * n], [1.0], lo, hi, [1.0 / n] * n)


def max_return(mu: list[float], lo: list[float], hi: list[float]) -> list[float]:
    """Highest μ'w on {Σw = 1, lo ≤ w ≤ hi}: start at the floors, fill the best assets up to their caps."""
    w = list(lo)
    left = 1.0 - sum(w)
    for i in sorted(range(len(mu)), key=lambda i: (-mu[i], i)):
        add = min(hi[i] - w[i], left)
        w[i] += add
        left -= add
        if left <= 1e-15:
            break
    return w


def target_return(cov: list[list[float]], mu: list[float], m: float, lo: list[float], hi: list[float],
                  start: list[float]) -> list[float]:
    """Minimum variance with μ'w = m (start: any feasible point with that return)."""
    n = len(cov)
    if max(mu) - min(mu) < 1e-12:
        return min_variance(cov, lo, hi)
    return qp(_ridge(cov), [0.0] * n, [[1.0] * n, list(mu)], [1.0, m], lo, hi, start)


def risk_parity(cov: list[list[float]], budgets: list[float] | None = None, tol: float = 1e-12) -> list[float]:
    """Equal (or budgeted) risk contributions, long-only, fully invested."""
    n = len(cov)
    b = budgets or [1.0 / n] * n
    if any(cov[i][i] <= 0 for i in range(n)):
        raise ValueError("paridade de risco: ativo sem variância")
    y = [1.0 / math.sqrt(cov[i][i]) for i in range(n)]
    for _ in range(20000):
        for i in range(n):
            s = sum(cov[i][j] * y[j] for j in range(n) if j != i)
            y[i] = (-s + math.sqrt(s * s + 4 * cov[i][i] * b[i])) / (2 * cov[i][i])
        sy = mat_vec(cov, y)
        if max(abs(y[i] * sy[i] - b[i]) for i in range(n)) < tol:
            break
    t = sum(y)
    return [x / t for x in y]


def stats(w: list[float], mu: list[float], cov: list[list[float]], rf: float) -> dict:
    """Annualised return/vol/Sharpe and Euler risk shares of a weight vector (μ, Σ already annual)."""
    sw = mat_vec(cov, w)
    var = max(0.0, dot(w, sw))
    vol = math.sqrt(var)
    ret = dot(w, mu)
    return {"ret": ret, "vol": vol, "sharpe": (ret - rf) / vol if vol > 0 else None,
            "rc": [wi * s / var if var > 0 else None for wi, s in zip(w, sw)]}


def frontier(mu: list[float], cov: list[list[float]], lo: list[float], hi: list[float],
             points: int = N_FRONTIER) -> list[tuple[float, list[float]]]:
    """[(target return, weights)] from the minimum-variance portfolio to the maximum-return one."""
    wmv = min_variance(cov, lo, hi)
    wmr = max_return(mu, lo, hi)
    m0, m1 = dot(mu, wmv), dot(mu, wmr)
    if m1 - m0 < 1e-10:
        return [(m0, wmv)]
    out = [(m0, wmv)]
    for k in range(1, points):
        m = m0 + (m1 - m0) * k / (points - 1)
        pw = out[-1][1]
        pm = dot(mu, pw)
        a = (m - pm) / (m1 - pm) if m1 > pm else 1.0
        start = [(1 - a) * x + a * y for x, y in zip(pw, wmr)]   # feasible, return exactly m
        out.append((m, target_return(cov, mu, m, lo, hi, start)))
    return out


def max_sharpe(mu: list[float], cov: list[list[float]], rf: float, lo: list[float], hi: list[float],
               front: list[tuple[float, list[float]]] | None = None) -> list[float]:
    """Highest (μ'w − rf)/σ on the efficient frontier: best grid point, then golden section between its neighbours."""
    front = front or frontier(mu, cov, lo, hi)
    sr = lambda w: stats(w, mu, cov, rf)["sharpe"] or -math.inf
    best = max(range(len(front)), key=lambda k: sr(front[k][1]))
    if len(front) == 1:
        return front[0][1]
    a_i, b_i = max(0, best - 1), min(len(front) - 1, best + 1)
    wa, wb = front[a_i][1], front[b_i][1]
    ma, mb = dot(mu, wa), dot(mu, wb)

    def at(m):
        x = (m - ma) / (mb - ma) if mb > ma else 0.0
        start = [(1 - x) * p + x * q for p, q in zip(wa, wb)]
        return target_return(cov, mu, m, lo, hi, start)
    g = (math.sqrt(5) - 1) / 2
    lo_m, hi_m = ma, mb
    c, d = hi_m - g * (hi_m - lo_m), lo_m + g * (hi_m - lo_m)
    wc, wd = at(c), at(d)
    fc, fd = sr(wc), sr(wd)
    for _ in range(40):
        if hi_m - lo_m < 1e-9:
            break
        if fc >= fd:
            hi_m, d, wd, fd = d, c, wc, fc
            c = hi_m - g * (hi_m - lo_m)
            wc = at(c)
            fc = sr(wc)
        else:
            lo_m, c, wc, fc = c, d, wd, fd
            d = lo_m + g * (hi_m - lo_m)
            wd = at(d)
            fd = sr(wd)
    cand = [front[best][1], wc, wd]
    return max(cand, key=sr)


# ---------------------------------------------------------------- estimation inputs

def align(series: dict[str, dict[str, float]], since: str) -> tuple[list[str], dict[str, list[float]]]:
    """Dates on/after since that every series has, and each series' simple returns between consecutive ones."""
    sets = [{d for d, v in s.items() if v and d >= since} for s in series.values()]
    common = sorted(set.intersection(*sets)) if sets else []
    return common[1:], {k: [s[b] / s[a] - 1 for a, b in zip(common, common[1:])] for k, s in series.items()}


def estimate(cols: list[list[float]], method: str = "SAMPLE") -> tuple[list[float], list[list[float]], float | None]:
    """Annualised μ and Σ from daily return columns; method SAMPLE or LW (returns the shrinkage δ)."""
    mu, cov = mean_cov(cols)
    delta = None
    if method == "LW":
        cov, delta = ledoit_wolf(cols)
    return [m * PER_YEAR for m in mu], [[x * PER_YEAR for x in row] for row in cov], delta


def optimise(names: list[str], cols: list[list[float]], rf: float, max_w: float, min_w: float = 0.0,
             cov_method: str = "SAMPLE", current: dict[str, float] | None = None) -> dict:
    """Every method on one set of daily return columns (rf annual). current: {name: weight} to compare."""
    n = len(names)
    mu, cov, delta = estimate(cols, cov_method)
    eff_max = max(max_w, 1.0 / n)
    lo, hi = bounds(n, eff_max, min_w)
    front = frontier(mu, cov, lo, hi)
    weights = {
        "MINVAR": front[0][1],
        "MAXSHARPE": max_sharpe(mu, cov, rf, lo, hi, front),
        "RP": risk_parity(cov),
        "EW": [1.0 / n] * n,
    }
    rows = []
    for mid, pt, en in METHODS + ([("CURRENT", "Carteira atual", "Current portfolio")] if current else []):
        w = weights[mid] if mid != "CURRENT" else [current.get(x, 0.0) for x in names]
        s = stats(w, mu, cov, rf)
        rows.append({"id": mid, "pt": pt, "en": en, "ret": s["ret"], "vol": s["vol"], "sharpe": s["sharpe"],
                     "weights": {x: _clean(v) for x, v in zip(names, w)},
                     "rc": {x: _clean(v) for x, v in zip(names, s["rc"])}})
    rp_max = max(weights["RP"])
    vols = [math.sqrt(cov[i][i]) for i in range(n)]
    corr = [[cov[i][j] / (vols[i] * vols[j]) if vols[i] and vols[j] else None for j in range(n)] for i in range(n)]
    return {
        "methods": rows, "mu": mu, "vol": vols, "corr": corr, "shrinkage": delta, "max_weight_effective": eff_max,
        "rp_breach": rp_max > eff_max + 1e-9,
        "frontier": [{"ret": m, "vol": stats(w, mu, cov, rf)["vol"], "sharpe": stats(w, mu, cov, rf)["sharpe"],
                      "weights": {x: _clean(v) for x, v in zip(names, w)}} for m, w in front],
    }


def _clean(x: float | None) -> float | None:
    if x is None:
        return None
    return 0.0 if abs(x) < 1e-10 else round(x, 10)


# ---------------------------------------------------------------- HTTP handler

def parse_tickers(raw: str | None) -> list[str]:
    return list(dict.fromkeys(t.strip().upper() for t in (raw or "").replace(";", ",").replace(" ", ",").split(",")
                              if t.strip()))


def parse_pct(raw, default: float, name: str) -> float:
    if raw in (None, ""):
        return default
    x = float(str(raw).replace(",", ".").rstrip("%"))
    x = x / 100 if x > 1 else x
    if not 0 <= x <= 1:
        raise ValueError(f"{name} entre 0 e 100%")
    return x


def h_portopt(q):
    from . import quantdata
    from .stats import since_for
    window = (q.get("window") or "3Y").upper()
    if window not in WINDOWS:
        raise ValueError(f"window ∈ {list(WINDOWS)}")
    cov_method = (q.get("cov") or "SAMPLE").upper()
    if cov_method not in ("SAMPLE", "LW"):
        raise ValueError("cov ∈ SAMPLE, LW")
    max_w = parse_pct(q.get("max"), 0.30, "max")
    min_w = parse_pct(q.get("min"), 0.0, "min")
    tickers = parse_tickers(q.get("tickers"))
    source, current, excluded = "input", None, {}
    if not tickers:
        hold = quantdata.ledger_weights()
        if not hold["weights"]:
            return {"empty": True, "excluded": hold["excluded"]}
        tickers, current, source = sorted(hold["weights"]), hold["weights"], "ledger"
        excluded.update({t: "moeda sem conversão" for t in hold["excluded"]})
    if len(tickers) > MAX_ASSETS:
        raise ValueError(f"no máximo {MAX_ASSETS} ativos")
    since = since_for(window)
    data, errors, notes = quantdata.load(tickers, "BRL")
    closes = {t: dict(zip(s["dates"], s["tr"])) for t, s in data.items()}
    for t in list(closes):
        n_in = sum(1 for d in closes[t] if d >= since)
        if n_in < MIN_OBS:
            excluded[t] = f"histórico curto ({n_in} pregões na janela)"
            del closes[t]
    for t, e in errors.items():
        excluded[t] = e
    names = [t for t in tickers if t in closes]
    if len(names) < 2:
        raise LookupError("são necessários ao menos 2 ativos com histórico na janela"
                          + (f" (fora: {', '.join(f'{k}: {v}' for k, v in excluded.items())})" if excluded else ""))
    dates, rets = align({t: closes[t] for t in names}, since)
    if len(dates) < MIN_OBS:
        raise LookupError(f"poucos pregões em comum entre os ativos ({len(dates)}; mínimo {MIN_OBS})")
    cols = [rets[t] for t in names]
    rf = quantdata.cdi_annual_mean(dates[0], dates[-1])
    if current:
        tot = sum(current.get(t, 0.0) for t in names)
        current = {t: current.get(t, 0.0) / tot for t in names} if tot > 0 else None
    res = optimise(names, cols, rf, max_w, min_w, cov_method, current)
    if res["max_weight_effective"] > max_w + 1e-12:
        notes.append(f"teto por ativo elevado de {max_w:.0%} para {res['max_weight_effective']:.1%} (= 1/{len(names)}) "
                     "para os pesos somarem 100%")
    if res["rp_breach"]:
        notes.append("paridade de risco não respeita o teto por ativo (impor o teto quebraria a igualdade das contribuições)")
    if current and source == "ledger":
        notes.append("carteira atual = posições do LEDGER a preço de mercado (USD pela PTAX), só os ativos modelados, sem caixa")
    assets = [{"ticker": t, "mu": res["mu"][i], "vol": res["vol"][i],
               "sharpe": (res["mu"][i] - rf) / res["vol"][i] if res["vol"][i] else None,
               "current": current.get(t) if current else None} for i, t in enumerate(names)]
    return {
        "source": source, "tickers": names, "window": window, "since": dates[0], "until": dates[-1], "n_obs": len(dates),
        "rf": rf, "rf_source": "CDI (BCB SGS 12): média diária da janela × 252",
        "cov": cov_method, "shrinkage": res["shrinkage"], "max_weight": max_w, "min_weight": min_w,
        "max_weight_effective": res["max_weight_effective"], "assets": assets, "methods": res["methods"],
        "frontier": res["frontier"], "corr": res["corr"], "excluded": excluded, "notes": notes,
        "basis": "retornos diários de retorno total (proventos reinvestidos; USD em BRL pela PTAX), μ aritmético × 252",
        "as_of": date.today().isoformat(),
    }


ROUTES_GET = [(r"^/api/portopt$", h_portopt)]
