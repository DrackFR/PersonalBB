"""CVXPY long-only portfolio optimization on PORTOPT's annualized estimates."""

import json

from . import packs

METHODS = ("MEANVAR", "MINVAR", "MAXSHARPE")


def percent(raw, default=None):
    if raw in (None, ""):
        return default
    text = str(raw).strip().replace(",", ".")
    value = float(text.rstrip("%"))
    if text.endswith("%") or value > 1:
        value /= 100
    if not 0 <= value <= 1:
        raise ValueError("percentual entre 0% e 100% / percentage between 0% and 100%")
    return value


def _object(q, field):
    value = json.loads(q.get(field) or "{}")
    if not isinstance(value, dict):
        raise ValueError(f"{field}: expected an object")
    return value


def controls(q) -> dict:
    method = (q.get("objective") or "MEANVAR").upper()
    aversion = float(q.get("aversion") or 5)
    costs = float(q.get("cost_bps") or 0)
    if method not in METHODS or not 0 < aversion <= 1000 or not 0 <= costs <= 1000:
        raise ValueError("objective ∈ MEANVAR, MINVAR, MAXSHARPE; aversion ∈ (0, 1000]; cost_bps ∈ [0, 1000]")
    benchmark = (q.get("benchmark") or "").strip().upper()
    te = percent(q.get("tracking_error"))
    if te is not None and not benchmark:
        raise ValueError("limite de tracking error exige benchmark / tracking error cap needs a benchmark")
    if benchmark and not all(c.isascii() and (c.isalnum() or c in ".^-_=:/") for c in benchmark):
        raise ValueError("benchmark inválido / invalid benchmark")
    sector_caps = {k.strip().lower(): percent(v) for k, v in _object(q, "sector_caps").items()}
    if any(not k or v is None for k, v in sector_caps.items()):
        raise ValueError("sector_caps must map named sectors to percentages")
    overrides = {}
    for k, v in _object(q, "sectors").items():
        if not isinstance(v, str) or not v.strip():
            raise ValueError("sectors must map tickers to sector names")
        overrides[k.upper()] = v.strip().lower()
    bounds = {}
    for k, v in _object(q, "bounds").items():
        if not isinstance(v, list) or len(v) != 2:
            raise ValueError("bounds must map tickers to [minimum, maximum]")
        bounds[k.upper()] = tuple(percent(b) for b in v)
    return {"objective": method, "aversion": aversion, "cost_bps": costs, "benchmark": benchmark,
            "tracking_error": te, "turnover": percent(q.get("turnover")),
            "sector_max": percent(q.get("sector_max")), "sector_caps": sector_caps,
            "sector_overrides": overrides, "bounds": bounds}


def _sectors(names, opts):
    from . import markets, sectorgroups

    overrides = opts["sector_overrides"]
    extras = (overrides.keys() | opts["bounds"].keys()) - set(names)
    if extras:
        raise ValueError(f"ativos fora do universo / tickers outside the universe: {', '.join(sorted(extras))}")
    if not opts["sector_caps"] and opts["sector_max"] is None:
        return overrides
    brazil = [t for t in names if t not in overrides and markets.route(t) is None]
    inferred = sectorgroups.group_of(brazil) if brazil else {}
    groups = {ticker: group["id"].lower() for ticker, group in inferred.items()
              if group.get("id") and group["id"] not in ("na", "other", "sem-setor")}
    groups.update(overrides)
    missing = [t for t in names if t not in groups]
    if missing:
        raise ValueError(f"informe os setores de / supply sectors for: {', '.join(missing)}")
    invalid = opts["sector_caps"].keys() - set(groups.values())
    if invalid:
        raise ValueError(f"setores fora do universo / sectors outside universe: {', '.join(sorted(invalid))}")
    return groups


def solve(names, mu, covariance, rf, lower, upper, opts, current=None, tracking=None):
    packs.require("optim")
    import cvxpy as cp
    import numpy as np

    n = len(names)
    min_w, max_w = [], []
    for name in names:
        lo, hi = opts["bounds"].get(name, (None, None))
        min_w.append(max(lower, lo) if lo is not None else lower)
        max_w.append(min(upper, hi) if hi is not None else upper)
    if any(lo > hi for lo, hi in zip(min_w, max_w)) or sum(min_w) > 1 + 1e-9 or sum(max_w) < 1 - 1e-9:
        raise ValueError("limites de peso inviáveis / infeasible weight bounds")
    current_w = np.array([current.get(t, 0) for t in names]) if current else np.zeros(n)
    outside = sum(v for t, v in current.items() if t not in names) if current else 0
    cost_rate = opts["cost_bps"] / 10000
    if (opts["turnover"] is not None or cost_rate) and not current:
        raise ValueError("giro e custos exigem posições atuais no LEDGER / turnover and costs need current LEDGER holdings")

    eig, vectors = np.linalg.eigh(covariance)
    risk_root = np.sqrt(np.maximum(eig, 0))[:, None] * vectors.T
    sector_limits = []
    for sector in sorted(set(opts["sectors"].values())):
        cap = opts["sector_caps"].get(sector, opts["sector_max"])
        if cap is not None:
            if opts["sector_max"] is not None:
                cap = min(cap, opts["sector_max"])
            sector_limits.append((sector, [i for i, t in enumerate(names) if opts["sectors"].get(t) == sector], cap))

    method = opts["objective"]
    w = cp.Variable(n)
    scale = cp.Variable(nonneg=True) if method == "MAXSHARPE" else 1.0
    trades = cp.norm1(w - scale * current_w) + scale * outside
    net_excess = (np.array(mu) - rf) @ w - cost_rate * trades
    portfolio_vol = cp.norm(risk_root @ w, 2)
    constraints = [cp.sum(w) == scale, w >= np.array(min_w) * scale, w <= np.array(max_w) * scale]
    constraints.extend(cp.sum(w[members]) <= cap * scale for _, members, cap in sector_limits)
    if opts["turnover"] is not None:
        constraints.append(0.5 * trades <= opts["turnover"] * scale)
    if opts["tracking_error"] is not None:
        matrix, benchmark = tracking
        constraints.append(cp.norm(matrix @ w - scale * benchmark, 2) <= opts["tracking_error"] * scale)
    if method == "MAXSHARPE":
        # y = t*w, t > 0: constrain net excess of y to at least one, then minimize y's volatility.
        constraints.append(net_excess >= 1)
        objective = cp.Minimize(portfolio_vol)
    elif method == "MINVAR":
        objective = cp.Minimize(cp.sum_squares(risk_root @ w) + cost_rate * trades)
    else:
        objective = cp.Maximize(net_excess - 0.5 * opts["aversion"] * cp.sum_squares(risk_root @ w))
    problem = cp.Problem(objective, constraints)
    try:
        problem.solve(solver=cp.CLARABEL)
    except cp.SolverError as exc:
        raise ArithmeticError("CVXPY: solver sem convergência / solver did not converge") from exc
    if problem.status not in (cp.OPTIMAL, cp.OPTIMAL_INACCURATE) or w.value is None:
        detail = ("; max Sharpe exige excesso líquido positivo / max Sharpe needs positive net excess"
                  if method == "MAXSHARPE" else "")
        raise ValueError(f"sem solução para as restrições / constraints have no solution ({problem.status}){detail}")
    denom = float(scale.value) if method == "MAXSHARPE" else 1
    if not denom > 0:
        raise ArithmeticError("CVXPY: escala inválida / invalid portfolio scale")
    weights = np.maximum(w.value / denom, 0)
    weights /= weights.sum()
    tol = 2e-6
    gross_trade = float(np.abs(weights - current_w).sum()) + outside
    te = float(np.linalg.norm(tracking[0] @ weights - tracking[1])) if tracking else None
    allocation = {sector: float(weights[members].sum()) for sector, members, _ in sector_limits}
    violations = [float(np.max(np.array(min_w) - weights)), float(np.max(weights - np.array(max_w))),
                  *(allocation[s] - cap for s, _, cap in sector_limits)]
    if opts["turnover"] is not None:
        violations.append(gross_trade / 2 - opts["turnover"])
    if opts["tracking_error"] is not None:
        violations.append(te - opts["tracking_error"])
    if not np.all(np.isfinite(weights)) or max(violations) > tol:
        raise ArithmeticError("CVXPY: solução fora dos limites / solution violates constraints")

    vol = float(np.linalg.norm(risk_root @ weights))
    cost = cost_rate * gross_trade
    ret = float(np.array(mu) @ weights)
    net = ret - cost
    return {"id": method, "ret": ret, "net_ret": net, "vol": vol, "sharpe": (net - rf) / vol if vol > 1e-12 else None,
            "weights": dict(zip(names, map(float, weights))), "sector_weights": allocation,
            "turnover": gross_trade / 2 if current else None, "cost": cost if current else None,
            "tracking_error": te, "outside_weight": outside if current else None, "status": problem.status}


def response(names, cols, rf, lower, upper, cov_method, opts, current, benchmark_returns):
    from .optimiser import PER_YEAR, estimate, mean_cov

    opts = {**opts, "sectors": _sectors(names, opts)}
    mu, cov, shrinkage = estimate(cols, cov_method)
    tracking = None
    if benchmark_returns is not None:
        # Use sample covariance of the aligned asset and benchmark returns for the TE constraint.
        _, combined = mean_cov([*cols, benchmark_returns])
        packs.require("optim")
        import numpy as np

        eig, vectors = np.linalg.eigh(np.array(combined) * PER_YEAR)
        root = np.sqrt(np.maximum(eig, 0))[:, None] * vectors.T
        tracking = root[:, :-1], root[:, -1]
    result = solve(names, mu, cov, rf, lower, upper, opts, current, tracking)
    return {**result, "shrinkage": shrinkage, "sectors": opts["sectors"], "sector_caps": opts["sector_caps"],
            "sector_max": opts["sector_max"], "benchmark": opts["benchmark"], "tracking_error_cap": opts["tracking_error"],
            "turnover_cap": opts["turnover"], "cost_bps": opts["cost_bps"], "aversion": opts["aversion"],
            "bounds": {t: opts["bounds"].get(t, (None, None)) for t in names}}
