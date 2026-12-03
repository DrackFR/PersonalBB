"""POPT: portfolio optimisation tasks on the PBB-BR1 factor model (riskmodel.py), solved by qp.py.

A task (saved by name, versioned: namedcases.NamedCases("opt_task")):
  {"name", "description", "bench": "IBOV"|…|"NONE", "start": "ledger"|"benchmark"|"cash", "cash": BRL added (or the
   whole value for "cash"), "long_only": true, "cost_bps": 10,
   "goals":       [{"action": "max"|"min", "field": "te"|"risk"|"beta"|"turnover"|<factor id>, "tradeoff": 1}],
   "universes":   [{"source": "portfolio"|"benchmark"|"index:<code>"|"list", "tickers": [...],
                    "rule": "trade"|"buy_only"|"sell_only"|"hold"|"exclude"}],
   "constraints": [{"field": "trade_size"|"turnover"|"sector"|"asset_class"|"factor"|"beta"|"te"|"names",
                    "group": "<sector / class / factor id>"|"*", "relative": "portfolio"|"benchmark"|"none",
                    "min": x, "max": y, "tradeoff": 0 (hard) | > 0 (soft: penalty per unit of violation)}],
   "properties":  [{"security": "*"|<ticker>, "relative": "none"|"benchmark", "min": %, "max": %,
                    "min_hold": %, "min_trade": %, "max_trade": %, "lot": shares}]}
Percent fields are in % of the portfolio value; factor bounds are in exposure units (standard deviations).

Objective (minimised): Σ_goals s_g λ_g G_g(w), s = −1 for max, +1 for min, λ = trade-off:
  te    TE² (%²) / 10 = 1000 · a'Σa, a = w − w_b, Σ = X F X' + diag(s²)       risk  1000 · w'Σw
  beta  ex-ante beta vs the benchmark (w'Σw_b / w_b'Σw_b)                    turnover  one-way turnover (decimal)
  <factor id>  active exposure to the factor (vs the benchmark; absolute without one)
Variables: weights of the candidate assets (trade universes ∪ current holdings), active factor exposures y = X'(w − w_b)
(benchmark members outside the candidates enter as constants) and, when turnover is used, t_i ≥ |w_i − w0_i|.
Hard constraints are rows; a soft one (trade-off > 0) gets slack variables penalised by trade-off × 100 per percentage
point (× 1 per exposure unit). A maximum TE is met by raising the risk aversion (bisection). Non-convex properties are
heuristics after the convex solve, at most 3 rounds: maximum number of names (keep the largest), minimum holding (drop
below half of it, else hold at least it), minimum trade (smaller trades are not made); trades are rounded to lots in
the trade list (the rounded weights are reported next to the optimal ones). The "*" lot is the B3 round lot: foreign
assets trade in single shares unless their own row sets a lot, and a sale never exceeds the position.
Weight bounds (properties) are intersected with the trade limits (max trade, trade size); a position whose weight bounds
are out of reach of its trade limit (e.g. 29% held, max 5% active, trades of at most 5%) moves as far toward them as the
limit allows, with a note — the trade limit is never broken to reach a weight bound.
Frontier: the same task with the TE trade-off scaled from 0 to 50× (11 points). Back-test: the task re-run at each
model snapshot (≈ monthly, 1 year) on the data of that date, held to the next one; returns from the snapshot price
relatives (adjusted closes), costs = cost_bps × traded value; against the benchmark (current members carried back by
price) and the starting portfolio held without trading.
"""

import json
import math
import time

from . import qp
from . import riskmodel as rm
from .namedcases import NamedCases

SCHEMA = 1
RISK_SCALE = 1000.0          # TE² in %² ÷ 10 = variance × 10⁴ ÷ 10
PCT = 100.0
cases = NamedCases("opt_task", SCHEMA, r"^[^\x00-\x1f]{1,60}$", "1–60 caracteres")
RULES = ("trade", "buy_only", "sell_only", "hold", "exclude")
CONSTRAINT_FIELDS = ("trade_size", "turnover", "sector", "asset_class", "factor", "beta", "te", "names")
SPECIAL_FIELDS = [("te", "Risco ativo total (TE)", "Active total risk (TE)", "%²/10"),
                  ("risk", "Risco total", "Total risk", "%²/10"),
                  ("beta", "Beta ex-ante", "Ex-ante beta", "β"),
                  ("turnover", "Giro (turnover)", "Turnover", "dec.")]
DEFAULT_TASK = {
    "name": "", "description": "", "bench": "IBOV", "start": "ledger", "cash": 0.0, "long_only": True, "cost_bps": 10.0,
    "goals": [{"action": "max", "field": "MOM", "tradeoff": 1.0}, {"action": "max", "field": "VALUE", "tradeoff": 1.0},
              {"action": "min", "field": "te", "tradeoff": 0.5}],
    "universes": [{"source": "portfolio", "rule": "trade"}, {"source": "benchmark", "rule": "trade"}],
    "constraints": [{"field": "trade_size", "group": "*", "relative": "portfolio", "min": None, "max": 5.0, "tradeoff": 0},
                    {"field": "turnover", "group": "*", "relative": "portfolio", "min": None, "max": 20.0, "tradeoff": 2.0}],
    "properties": [{"security": "*", "relative": "benchmark", "min": -5.0, "max": 5.0, "min_hold": None, "min_trade": None,
                    "max_trade": None, "lot": 100}],
}


# ================================================================ validation

def _num(v, name, lo=-1e9, hi=1e9):
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: número inválido / invalid number") from None
    if not math.isfinite(x) or not lo <= x <= hi:
        raise ValueError(f"{name}: fora do intervalo / out of range")
    return x


def normalize_task(raw: dict, factor_ids: list[str] | None = None) -> dict:
    """Validated copy of a task; raises ValueError naming the bad field."""
    if not isinstance(raw, dict):
        raise ValueError("tarefa deve ser um objeto / task must be an object")
    t = json.loads(json.dumps(DEFAULT_TASK))
    for k in ("name", "description"):
        if raw.get(k) is not None:
            t[k] = str(raw[k])[:200]
    t["bench"] = str(raw.get("bench") or "IBOV").upper()
    t["start"] = raw.get("start") or "ledger"
    if t["start"] not in ("ledger", "benchmark", "cash"):
        raise ValueError("start ∈ ledger|benchmark|cash")
    t["cash"] = _num(raw.get("cash"), "cash", 0, 1e13) or 0.0
    t["long_only"] = bool(raw.get("long_only", True))
    t["cost_bps"] = _num(raw.get("cost_bps"), "cost_bps", 0, 1000) if raw.get("cost_bps") is not None else 10.0
    valid_fields = {f[0] for f in SPECIAL_FIELDS} | set(factor_ids or [])
    goals = []
    for g in raw.get("goals", t["goals"]) or []:
        f = str(g.get("field") or "")
        if factor_ids is not None and f not in valid_fields:
            raise ValueError(f"objetivo: campo desconhecido {f} / goal: unknown field {f}")
        a = g.get("action") or "max"
        if a not in ("max", "min"):
            raise ValueError("objetivo: ação ∈ max|min / goal: action ∈ max|min")
        goals.append({"action": a, "field": f, "tradeoff": _num(g.get("tradeoff"), "trade-off", 0, 1e6) or 0.0})
    t["goals"] = goals
    unis = []
    for u in raw.get("universes", t["universes"]) or []:
        src = str(u.get("source") or "")
        if not (src in ("portfolio", "benchmark", "list") or src.startswith("index:")):
            raise ValueError(f"universo: fonte inválida {src} / universe: bad source {src}")
        rule = u.get("rule") or "trade"
        if rule not in RULES:
            raise ValueError(f"universo: regra ∈ {RULES} / universe: rule ∈ {RULES}")
        tk = [str(x).strip().upper() for x in (u.get("tickers") or []) if str(x).strip()][:500]
        unis.append({"source": src, "rule": rule, "tickers": tk})
    t["universes"] = unis
    cons = []
    for c in raw.get("constraints", t["constraints"]) or []:
        f = c.get("field")
        if f not in CONSTRAINT_FIELDS:
            raise ValueError(f"restrição: campo ∈ {CONSTRAINT_FIELDS} / constraint: field ∈ {CONSTRAINT_FIELDS}")
        rel = c.get("relative") or ("benchmark" if f in ("sector", "asset_class", "factor") else "portfolio")
        if rel not in ("portfolio", "benchmark", "none"):
            raise ValueError("restrição: relativo ∈ portfolio|benchmark|none / constraint: relative ∈ portfolio|benchmark|none")
        g = str(c.get("group") or "*")
        if f == "factor" and factor_ids is not None and g not in factor_ids:
            raise ValueError(f"restrição: fator desconhecido {g} / constraint: unknown factor {g}")
        lo, hi = _num(c.get("min"), "min"), _num(c.get("max"), "max")
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"restrição {f}: min > max / constraint {f}: min > max")
        cons.append({"field": f, "group": g, "relative": rel, "min": lo, "max": hi,
                     "tradeoff": _num(c.get("tradeoff"), "trade-off", 0, 1e6) or 0.0})
    t["constraints"] = cons
    props = []
    for p in raw.get("properties", t["properties"]) or []:
        sec = str(p.get("security") or "*").upper()
        rel = p.get("relative") or "none"
        if rel not in ("none", "benchmark"):
            raise ValueError("propriedade: relativo ∈ none|benchmark / property: relative ∈ none|benchmark")
        props.append({"security": sec, "relative": rel, "min": _num(p.get("min"), "min"), "max": _num(p.get("max"), "max"),
                      "min_hold": _num(p.get("min_hold"), "min_hold", 0, 100), "min_trade": _num(p.get("min_trade"), "min_trade", 0, 100),
                      "max_trade": _num(p.get("max_trade"), "max_trade", 0, 100),
                      "lot": int(_num(p.get("lot"), "lot", 1, 1e7) or 1)})
    t["properties"] = props
    return t


# ================================================================ the problem

class Ctx:
    """Everything a run needs, for one date (today or a back-test snapshot)."""

    def __init__(self, factors, X, spec, wb_all, w0, assets, rules, meta, prices, value, date, n_bench):
        self.factors, self.X, self.spec, self.wb_all, self.w0 = factors, X, spec, wb_all, w0
        self.assets, self.rules, self.meta, self.prices, self.value, self.date = assets, rules, meta, prices, value, date
        self.F = None
        self.n_bench = n_bench
        self.fid = [f["id"] for f in factors]
        self.col = {f: i for i, f in enumerate(self.fid)}


def _bounds(ctx: Ctx, task: dict, notes: list | None = None) -> tuple[list[float], list[float]]:
    """Per-asset weight bounds: the security properties (weights), intersected with the trade limits (max trade, trade
    size) and the universe rule. When the weight bounds cannot be reached within the trade limits (a position far
    outside them), the trade limits win: the asset moves as far toward its weight bounds as they allow (noted)."""
    props = {p["security"]: p for p in task["properties"]}
    dflt = props.get("*", {})
    lo, hi = [], []
    for t in ctx.assets:
        p = {**dflt, **{k: v for k, v in props.get(t, {}).items() if v is not None}}
        w0, wb = ctx.w0.get(t, 0.0), ctx.wb_all.get(t, 0.0)
        base = wb if p.get("relative") == "benchmark" else 0.0
        a = base + p["min"] / PCT if p.get("min") is not None else (0.0 if task["long_only"] else -1.0)
        b = base + p["max"] / PCT if p.get("max") is not None else 1.0
        if task["long_only"]:
            a = max(0.0, a)
        b = max(a, b)  # a relative maximum below the long-only floor (bench weight 0, max −5%): the floor
        ta, tb = -1.0, 2.0  # trade limits as weight bounds
        if p.get("max_trade") is not None:
            ta, tb = max(ta, w0 - p["max_trade"] / PCT), min(tb, w0 + p["max_trade"] / PCT)
        for c in task["constraints"]:
            if c["field"] == "trade_size" and c["max"] is not None and c["group"] in ("*", t):
                ta, tb = max(ta, w0 - c["max"] / PCT), min(tb, w0 + c["max"] / PCT)
        if b < ta or a > tb:
            near = ta if b < ta else tb
            if notes is not None:
                notes.append(f"{t}: limite de peso {a:.1%}–{b:.1%} fora do alcance do limite de operação; vai a {near:.1%} nesta rodada"
                             f" / weight bounds {a:.1%}–{b:.1%} out of reach of the trade limit; moves to {near:.1%} this round")
            a = b = near
        else:
            a, b = max(a, ta), min(b, tb)
        rule = ctx.rules.get(t, "hold")
        if rule == "hold":
            a = b = w0
        elif rule == "exclude":
            a = b = 0.0
        elif rule == "buy_only":
            a, b = max(a, w0), max(b, w0)
        elif rule == "sell_only":
            a, b = min(a, w0), min(b, w0)
        lo.append(a)
        hi.append(b)
    return lo, hi


def _group_of(ctx: Ctx, field: str, t: str) -> str:
    m = ctx.meta.get(t, {})
    if field == "sector":
        return (m.get("sector") or ["outros"])[0]
    return m.get("asset_class", "br_eq")


def build(ctx: Ctx, task: dict, lo: list[float], hi: list[float], te_extra: float = 0.0) -> tuple[qp.Problem, dict]:
    n, K = len(ctx.assets), len(ctx.factors)
    F, X, s2 = ctx.F, ctx.X, ctx.spec
    wb = [ctx.wb_all.get(t, 0.0) for t in ctx.assets]
    c = [0.0] * K                       # X' w_b over every benchmark member
    for t, w in ctx.wb_all.items():
        x = X.get(t)
        if x is not None:
            for k in range(K):
                c[k] += w * x[k]
    need_t = any(g["field"] == "turnover" for g in task["goals"]) or any(k["field"] == "turnover" for k in task["constraints"])
    soft = [k for k in task["constraints"] if k["tradeoff"] > 0 and k["field"] in ("turnover", "sector", "asset_class", "factor", "beta")]
    W, Y, T = 0, n, n + K
    N = n + K + (n if need_t else 0)
    layout = {"W": W, "Y": Y, "T": T if need_t else None, "n": n, "K": K, "c": c, "wb": wb}
    pb = qp.Problem(N)
    lam_te = sum(g["tradeoff"] for g in task["goals"] if g["field"] == "te" and g["action"] == "min") + te_extra
    lam_te -= sum(g["tradeoff"] for g in task["goals"] if g["field"] == "te" and g["action"] == "max")
    lam_r = sum((1 if g["action"] == "min" else -1) * g["tradeoff"] for g in task["goals"] if g["field"] == "risk")
    lam_q = max(0.0, lam_te) + max(0.0, lam_r)
    if lam_q <= 0:
        lam_q = 1e-4  # a little risk aversion keeps the problem strictly convex
        lam_te = lam_q
    for i, t in enumerate(ctx.assets):
        v = s2.get(t, 0.0)
        pb.p[W + i] = 2 * RISK_SCALE * (max(0.0, lam_te) + max(0.0, lam_r)) * v
        pb.q[W + i] = -2 * RISK_SCALE * max(0.0, lam_te) * v * wb[i]
    pb.block(list(range(Y, Y + K)), F, 2 * RISK_SCALE * lam_q)
    if lam_r > 0:
        Fc = rm.la.matvec(F, c)
        for k in range(K):
            pb.q[Y + k] += 2 * RISK_SCALE * lam_r * Fc[k]
    vb = rm.la.quad(c, F) + sum(w * w * s2.get(t, 0.0) for t, w in ctx.wb_all.items())
    Fc = rm.la.matvec(F, c)
    for g in task["goals"]:
        sg = -1.0 if g["action"] == "max" else 1.0
        lam = g["tradeoff"]
        if not lam:
            continue
        f = g["field"]
        if f in ctx.col:
            pb.q[Y + ctx.col[f]] += sg * lam
        elif f == "beta" and vb > 0:
            for k in range(K):
                pb.q[Y + k] += sg * lam * Fc[k] / vb
            for i, t in enumerate(ctx.assets):
                pb.q[W + i] += sg * lam * s2.get(t, 0.0) * wb[i] / vb
        elif f == "turnover" and need_t:
            for i in range(n):
                pb.q[T + i] += sg * lam * 0.5
    # rows
    pb.row({W + i: 1.0 for i in range(n)}, 1.0, 1.0)
    for k in range(K):
        e = {Y + k: 1.0}
        for i, t in enumerate(ctx.assets):
            x = X.get(t)
            if x is not None and x[k]:
                e[W + i] = -x[k]
        pb.row(e, -c[k], -c[k])
    for i in range(n):
        pb.row({W + i: 1.0}, lo[i], hi[i])
    if need_t:
        for i, t in enumerate(ctx.assets):
            w0 = ctx.w0.get(t, 0.0)
            pb.row({T + i: 1.0, W + i: -1.0}, -w0, qp.INF)
            pb.row({T + i: 1.0, W + i: 1.0}, w0, qp.INF)
    # constraint rows (hard or with slacks)
    extra_slacks: list[tuple[dict, float, float, float]] = []
    for k_ in task["constraints"]:
        f = k_["field"]
        rows: list[tuple[dict, float, float, str]] = []
        if f == "turnover" and need_t and k_["max"] is not None:
            rows.append(({T + i: 0.5 for i in range(n)}, -qp.INF, k_["max"] / PCT, "pct"))
        elif f in ("sector", "asset_class"):
            groups = sorted({_group_of(ctx, f, t) for t in ctx.assets} | {_group_of(ctx, f, t) for t in ctx.wb_all if t in ctx.meta}) \
                if k_["group"] == "*" else [k_["group"]]
            for g in groups:
                e = {W + i: 1.0 for i, t in enumerate(ctx.assets) if _group_of(ctx, f, t) == g}
                base = sum(w for t, w in ctx.wb_all.items() if t in ctx.meta and _group_of(ctx, f, t) == g) if k_["relative"] == "benchmark" else 0.0
                if not e:
                    continue
                lo_ = base + k_["min"] / PCT if k_["min"] is not None else -qp.INF
                hi_ = base + k_["max"] / PCT if k_["max"] is not None else qp.INF
                rows.append((e, lo_, hi_, "pct"))
        elif f == "factor" and k_["group"] in ctx.col:
            kk = ctx.col[k_["group"]]
            shift = 0.0 if k_["relative"] == "benchmark" else c[kk]
            rows.append(({Y + kk: 1.0}, (k_["min"] - shift) if k_["min"] is not None else -qp.INF,
                         (k_["max"] - shift) if k_["max"] is not None else qp.INF, "unit"))
        elif f == "beta" and vb > 0:
            e = {Y + k: Fc[k] / vb for k in range(K)}
            for i, t in enumerate(ctx.assets):
                if wb[i]:
                    e[W + i] = s2.get(t, 0.0) * wb[i] / vb
            const = rm.la.dot(c, Fc) / vb
            rows.append((e, (k_["min"] - const) if k_["min"] is not None else -qp.INF,
                         (k_["max"] - const) if k_["max"] is not None else qp.INF, "unit"))
        for e, lo_, hi_, unit in rows:
            if k_["tradeoff"] > 0:
                extra_slacks.append((e, lo_, hi_, k_["tradeoff"] * (PCT if unit == "pct" else 1.0)))
            else:
                pb.row(e, lo_, hi_)
    if extra_slacks:
        base = pb.n
        add = 0
        for e, lo_, hi_, pen in extra_slacks:
            e2 = dict(e)
            if math.isfinite(lo_):
                e2[base + add] = 1.0
                add += 1
            if math.isfinite(hi_):
                e2[base + add] = -1.0
                add += 1
            pb.row(e2, lo_, hi_)
        pb.n += add
        pb.p += [0.0] * add
        pb.q += [0.0] * add
        j = 0
        for e, lo_, hi_, pen in extra_slacks:
            for ok in (math.isfinite(lo_), math.isfinite(hi_)):
                if ok:
                    pb.q[base + j] = pen
                    pb.row({base + j: 1.0}, 0.0, qp.INF)
                    j += 1
    layout["N"] = pb.n
    return pb, layout


def evaluate(ctx: Ctx, w: dict[str, float], task: dict) -> dict:
    """Risk, exposures and goal values of a weight vector (all benchmark members in the active risk)."""
    dec = rm.decompose(w, ctx.wb_all, ctx.X, ctx.F, ctx.spec)
    K = len(ctx.factors)
    xp = dec["x_port"]
    turnover = sum(abs(w.get(t, 0.0) - ctx.w0.get(t, 0.0)) for t in set(w) | set(ctx.w0)) / 2
    goals = []
    for g in task["goals"]:
        f = g["field"]
        if f == "te":
            v = dec["te"] * 100
        elif f == "risk":
            v = dec["port_vol"] * 100
        elif f == "beta":
            v = dec["beta"]
        elif f == "turnover":
            v = turnover * 100
        elif f in ctx.col:
            v = dec["x_active"][ctx.col[f]] if ctx.wb_all else xp[ctx.col[f]]
        else:
            v = None
        goals.append({**g, "value": v})
    names = sum(1 for v in w.values() if v > 1e-4)
    return {"te": dec["te"], "risk": dec["port_vol"], "beta": dec["beta"], "factor_share": dec["factor_share"],
            "turnover": turnover, "names": names, "goals": goals,
            "exposures": {ctx.fid[k]: {"port": xp[k], "bench": dec["x_bench"][k], "active": dec["x_active"][k]} for k in range(K)}}


def _solve_once(ctx, task, lo, hi, te_extra=0.0, x0=None):
    """x0: a start point, or a previous result's {"x", "y", "rho"} (warm start of primal, dual and step size)."""
    pb, lay = build(ctx, task, lo, hi, te_extra)
    warm = x0 if isinstance(x0, dict) else {"x": x0}
    x = warm.get("x")
    r = qp.solve(pb, x0=x if x is not None and len(x) == pb.n else None, y0=warm.get("y"),
                 **({"rho": warm["rho"]} if warm.get("rho") else {}))
    w = {t: r["x"][lay["W"] + i] for i, t in enumerate(ctx.assets)}
    w = {t: (0.0 if abs(v) < 1e-7 else v) for t, v in w.items()}
    return w, r, pb, lay


def optimize(ctx: Ctx, task: dict, te_extra: float = 0.0, heuristics: bool = True, x0=None) -> dict:
    bound_notes: list[str] = []
    lo, hi = _bounds(ctx, task, bound_notes)
    if sum(lo) > 1 + 1e-9 or sum(hi) < 1 - 1e-9:
        raise ValueError(f"limites por ativo inviáveis: Σmin = {sum(lo):.1%}, Σmax = {sum(hi):.1%} / infeasible asset bounds: Σmin = {sum(lo):.1%}, Σmax = {sum(hi):.1%}")
    t0 = time.time()
    w, r, pb, lay = _solve_once(ctx, task, lo, hi, te_extra, x0)
    iters, rounds, notes = r["iter"], 0, bound_notes
    # maximum TE: raise the risk aversion until it holds (bisection)
    te_cap = next((c["max"] / PCT for c in task["constraints"] if c["field"] == "te" and c["max"] is not None), None)
    if te_cap is not None:
        te = evaluate(ctx, w, task)["te"]
        if te > te_cap * (1 + 1e-3):
            a, b = te_extra, max(1.0, te_extra * 2)
            for _ in range(24):
                wb_, rb_, _, _ = _solve_once(ctx, task, lo, hi, b, r["x"])
                if evaluate(ctx, wb_, task)["te"] <= te_cap:
                    break
                a, b = b, b * 4
            for _ in range(14):
                mid = (a + b) / 2
                wm, rm_, _, _ = _solve_once(ctx, task, lo, hi, mid, r["x"])
                if evaluate(ctx, wm, task)["te"] <= te_cap:
                    b = mid
                else:
                    a = mid
            w, r, pb, lay = _solve_once(ctx, task, lo, hi, b, r["x"])
            te_extra = b
            notes.append(f"aversão ao risco elevada para TE ≤ {te_cap:.2%} / risk aversion raised for TE ≤ {te_cap:.2%}")
    if heuristics:
        props = {p["security"]: p for p in task["properties"]}
        dflt = props.get("*", {})
        max_names = next((int(c["max"]) for c in task["constraints"] if c["field"] == "names" and c["max"] is not None), None)
        for rounds in range(1, 4):
            changed = False
            free = [i for i, t in enumerate(ctx.assets) if hi[i] - lo[i] > 1e-12]
            if max_names is not None:
                held = sorted((i for i in range(len(ctx.assets)) if w[ctx.assets[i]] > 1e-4), key=lambda i: -w[ctx.assets[i]])
                if len(held) > max_names:
                    for i in held[max_names:]:
                        if i in free and lo[i] <= 0:
                            hi[i] = lo[i] = 0.0
                            changed = True
            for i in free:
                t = ctx.assets[i]
                p = {**dflt, **{k: v for k, v in props.get(t, {}).items() if v is not None}}
                mh, mt = p.get("min_hold"), p.get("min_trade")
                if mh and 1e-6 < w[t] < mh / PCT:
                    if w[t] < mh / PCT / 2 and lo[i] <= 0:
                        lo[i] = hi[i] = 0.0
                    elif hi[i] >= mh / PCT:
                        lo[i] = mh / PCT
                    changed = True
                d = w[t] - ctx.w0.get(t, 0.0)
                if mt and 1e-6 < abs(d) < mt / PCT and lo[i] <= ctx.w0.get(t, 0.0) <= hi[i]:
                    lo[i] = hi[i] = ctx.w0.get(t, 0.0)
                    changed = True
            if not changed or sum(lo) > 1 or sum(hi) < 1:
                break
            w, r, pb, lay = _solve_once(ctx, task, lo, hi, te_extra, r["x"])
            iters += r["iter"]
    return {"weights": w, "status": r["status"], "iter": iters, "rounds": rounds, "seconds": time.time() - t0,
            "te_extra": te_extra, "notes": notes, "x": r["x"], "lo": lo, "hi": hi,
            "warm": {"x": r["x"], "y": r.get("y"), "rho": r.get("rho")}}


def trades(ctx: Ctx, w: dict[str, float], task: dict) -> tuple[list[dict], dict[str, float]]:
    """Trade list in shares (rounded to each security's lot) and the weights after rounding."""
    props = {p["security"]: p for p in task["properties"]}
    lot_d = (props.get("*") or {}).get("lot") or 1
    V = ctx.value or 0.0
    out, after = [], {}
    for t in sorted(set(w) | set(ctx.w0)):
        w1, w0 = w.get(t, 0.0), ctx.w0.get(t, 0.0)
        px = ctx.prices.get(t)
        # the lot of "*" is the B3 round lot; a foreign asset trades in single shares unless its own row says otherwise
        lot = (props.get(t) or {}).get("lot") or (1 if (ctx.meta.get(t) or {}).get("kind") == "foreign" else lot_d)
        q0 = w0 * V / px if px and V else None
        if px and V:
            q_target = w1 * V / px
            dq = q_target - (q0 or 0.0)
            dq_r = round(dq / lot) * lot
            if q0 and (abs(w1) < 1e-9 or dq_r < -q0):
                dq_r = -q0  # selling out sells everything, not a lot multiple; never more than is held
            q1 = (q0 or 0.0) + dq_r
            after[t] = q1 * px / V
        else:
            dq = dq_r = q1 = None
            after[t] = w1
        if abs(w1 - w0) > 1e-6:
            out.append({"ticker": t, "side": "BUY" if w1 > w0 else "SELL", "w0": w0, "w1": w1, "dw": w1 - w0,
                        "price": px, "shares": dq_r, "shares_exact": dq, "value": dq_r * px if dq_r is not None and px else None,
                        "lot": lot, "q0": q0, "q1": q1, "w_rounded": after[t]})
    out.sort(key=lambda r: -abs(r["dw"]))
    tot = sum(after.values())
    return out, after


# ================================================================ data

def _universe_tickers(task: dict, held: list[str], bench: list[str]) -> dict[str, str]:
    """{ticker: rule}: the last universe listing a ticker sets its rule; held names outside every universe are held."""
    from . import members
    rules: dict[str, str] = {}
    for u in task["universes"]:
        if u["source"] == "portfolio":
            names = held
        elif u["source"] == "benchmark":
            names = bench
        elif u["source"].startswith("index:"):
            names = [t.upper() for t in members.weights(members.code(u["source"].split(":", 1)[1]))]
        else:
            names = u["tickers"]
        for t in names:
            rules[t] = u["rule"]
    for t in held:
        rules.setdefault(t, "hold")
    return rules


def context(task: dict, m: dict | None = None) -> tuple[Ctx, dict]:
    from .tev import _bench, normalize
    m = m or rm.model()
    info = {"notes": [], "excluded": {}}
    book = None
    w0: dict[str, float] = {}
    value = task.get("cash") or 0.0
    currency, closes = {}, None
    if task["start"] == "ledger":
        from .exposure import load_book
        book = load_book()
        if not book["empty"]:
            w0 = {h["ticker"]: h["weight"] for h in book["priced"] if h.get("weight")}
            currency = {h["ticker"]: h["currency"] for h in book["priced"]}
            closes = book["closes"]
            v0 = book["value"]
            if value:
                w0 = {t: w * v0 / (v0 + value) for t, w in w0.items()}  # new cash dilutes the book (budget = 1)
            value += v0
    if task["bench"] in ("NONE", ""):
        wb_raw, bcode, bname = {}, "NONE", "—"
    else:
        wb_raw, bcode, bname = _bench(task["bench"])
    if task["start"] == "benchmark":
        w0 = dict(wb_raw)
    rules = _universe_tickers(task, sorted(w0), sorted(wb_raw))
    tickers = sorted(set(rules) | set(w0) | set(wb_raw))
    view = rm.universe_view(m, tickers, currency, closes)
    have = set(view["X"])
    info["excluded"] = view["missing"]
    wb = normalize({t: w for t, w in wb_raw.items() if t in have})
    lost = sum(w for t, w in w0.items() if t not in have)
    if lost > 1e-9:
        info["notes"].append(f"{lost:.1%} da carteira sem dados do modelo fica fora / {lost:.1%} of the portfolio without model data is left out")
    w0 = normalize({t: w for t, w in w0.items() if t in have})
    assets = [t for t in tickers if t in have and (t in rules or t in w0)]
    prices = dict(view["last"])
    if closes:
        prices.update({t: c[max(c)] for t, c in closes.items() if c})
    ctx = Ctx(m["factors"], view["X"], view["spec"], wb, w0, assets, rules, view["meta"], prices, value, m["as_of"], len(wb_raw))
    ctx.F = m["cov"]
    ctx.col_assets = set(assets)
    info.update({"bench": {"code": bcode, "name": bname, "n": len(wb_raw), "included": len(wb)}, "view": view, "model": m})
    return ctx, info


def _report(ctx: Ctx, task: dict, res: dict) -> dict:
    w = res["weights"]
    tr, after = trades(ctx, w, task)
    init, opt, rnd = evaluate(ctx, ctx.w0, task), evaluate(ctx, w, task), evaluate(ctx, after, task)
    secs = []
    for i, t in enumerate(ctx.assets):
        m = ctx.meta.get(t, {})
        secs.append({"ticker": t, "sector": m.get("sector"), "asset_class": m.get("asset_class"), "rule": ctx.rules.get(t, "hold"),
                     "w0": ctx.w0.get(t, 0.0), "w1": w.get(t, 0.0), "wb": ctx.wb_all.get(t, 0.0), "lo": res["lo"][i], "hi": res["hi"][i],
                     "w_rounded": after.get(t, w.get(t, 0.0)), "price": ctx.prices.get(t),
                     "exposures": {f["id"]: ctx.X[t][k] for k, f in enumerate(ctx.factors) if f["group"] == "STYLE"}})
    secs.sort(key=lambda r: -max(r["w1"], r["w0"]))
    sect: dict[str, dict] = {}
    for t in set(w) | set(ctx.wb_all):
        if t not in ctx.meta:
            continue
        s = ctx.meta[t].get("sector") or ["outros", "Outros", "Other"]
        r = sect.setdefault(s[0], {"id": s[0], "pt": s[1], "en": s[2], "w0": 0.0, "w1": 0.0, "wb": 0.0})
        r["w0"] += ctx.w0.get(t, 0.0)
        r["w1"] += w.get(t, 0.0)
        r["wb"] += ctx.wb_all.get(t, 0.0)
    checks = []
    for c in task["constraints"]:
        v = None
        if c["field"] == "turnover":
            v = opt["turnover"] * 100
        elif c["field"] == "te":
            v = opt["te"] * 100
        elif c["field"] == "names":
            v = opt["names"]
        elif c["field"] == "beta":
            v = opt["beta"]
        elif c["field"] == "factor" and c["group"] in ctx.col:
            e = opt["exposures"][c["group"]]
            v = e["active"] if c["relative"] == "benchmark" else e["port"]
        elif c["field"] == "trade_size":
            v = max((abs(w.get(t, 0.0) - ctx.w0.get(t, 0.0)) * 100 for t in set(w) | set(ctx.w0)), default=0.0)
        elif c["field"] in ("sector", "asset_class") and c["group"] != "*":
            v = sum(w.get(t, 0.0) - (ctx.wb_all.get(t, 0.0) if c["relative"] == "benchmark" else 0.0)
                    for t in set(w) | set(ctx.wb_all) if t in ctx.meta and _group_of(ctx, c["field"], t) == c["group"]) * 100
        ok = v is None or ((c["min"] is None or v >= c["min"] - 1e-3) and (c["max"] is None or v <= c["max"] + 1e-3))
        checks.append({**c, "value": v, "ok": ok})
    return {"initial": init, "optimal": opt, "rounded": rnd, "trades": tr, "securities": secs,
            "sectors": sorted(sect.values(), key=lambda r: -max(r["w1"], r["wb"])), "checks": checks,
            "solver": {k: res[k] for k in ("status", "iter", "rounds", "seconds", "te_extra", "notes")},
            "value": ctx.value, "n_assets": len(ctx.assets)}


def run(raw_task: dict, save_as: str | None = None) -> dict:
    m = rm.model()
    task = normalize_task(raw_task, [f["id"] for f in m["factors"]])
    ctx, info = context(task, m)
    if not ctx.assets:
        raise LookupError("nenhum ativo candidato com dados do modelo / no candidate asset with model data")
    res = optimize(ctx, task)
    rep = _report(ctx, task, res)
    out = {"task": task, "as_of": m["as_of"], "model": {"id": m["id"], "as_of": m["as_of"]}, "bench": info["bench"],
           "excluded": info["excluded"], "notes": info["notes"] + res["notes"] + m.get("notes", []), **rep}
    name = save_as or task.get("name")
    if name:
        from . import store
        store.kv_set(f"popt:last:{name}", json.dumps({"weights": res["weights"], "value": ctx.value, "label": f"POPT · {name}",
                                                      "run_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                      "bench": task["bench"], "summary": {"te": rep["optimal"]["te"]}}))
        out["saved_proposal"] = name
    return out


def frontier(raw_task: dict, points: int = 11) -> dict:
    m = rm.model()
    task = normalize_task(raw_task, [f["id"] for f in m["factors"]])
    ctx, info = context(task, m)
    base = sum(g["tradeoff"] for g in task["goals"] if g["field"] == "te" and g["action"] == "min") or 1.0
    t2 = {**task, "goals": [g for g in task["goals"] if g["field"] != "te"],
          "constraints": [c for c in task["constraints"] if c["field"] != "te"]}
    mults = [0.0, 0.05, 0.1, 0.2, 0.35, 0.5, 1.0, 2.0, 5.0, 15.0, 50.0][:max(3, min(11, points))]
    out, x0 = [], None
    for mlt in mults:
        res = optimize(ctx, t2, te_extra=base * mlt, heuristics=False, x0=x0)
        x0 = res["warm"]          # the next point starts from this one (primal, dual and ρ)
        ev = evaluate(ctx, res["weights"], task)
        score = sum((1 if g["action"] == "max" else -1) * g["tradeoff"] * (g["value"] or 0.0)
                    for g in ev["goals"] if g["field"] not in ("te", "risk", "turnover"))
        out.append({"mult": mlt, "lambda": base * mlt, "te": ev["te"], "risk": ev["risk"], "beta": ev["beta"], "score": score,
                    "turnover": ev["turnover"], "names": ev["names"], "goals": ev["goals"], "status": res["status"]})
    cur = evaluate(ctx, ctx.w0, task)
    cur_score = sum((1 if g["action"] == "max" else -1) * g["tradeoff"] * (g["value"] or 0.0)
                    for g in cur["goals"] if g["field"] not in ("te", "risk", "turnover"))
    return {"task": task, "points": out, "current": {"te": cur["te"], "risk": cur["risk"], "score": cur_score},
            "base_lambda": base, "bench": info["bench"], "as_of": m["as_of"]}


def backtest(raw_task: dict) -> dict:
    """The task re-run at each model snapshot on that date's data (see the module doc)."""
    from .tev import _past_holdings, _value_weights, normalize
    m = rm.model()
    task = normalize_task(raw_task, [f["id"] for f in m["factors"]])
    ctx_now, info = context(task, m)
    view = info["view"]
    snaps = [s for s in m["snapshots"] if s["date"] < m["as_of"]]
    if len(snaps) < 2:
        raise LookupError("poucos instantâneos do modelo para o back-test / too few model snapshots for the back-test")
    dates = [s["date"] for s in snaps] + [m["as_of"]]
    prel_at = {d: view["snapshots"].get(d, {}).get("prel", {}) for d in dates[:-1]}
    prel_at[m["as_of"]] = {t: 1.0 for t in view["X"]}
    # starting portfolio: the ledger then, else the benchmark then
    start_w: dict[str, float] = {}
    if task["start"] == "ledger":
        past, _ = _past_holdings([dates[0]])
        if past.get(dates[0]):
            from .exposure import load_book
            b = load_book()
            closes = b["closes"] if not b["empty"] else {}
            start_w = _value_weights(past[dates[0]], closes, dates[0])
    wb_now = ctx_now.wb_all
    cost = (task.get("cost_bps") or 0.0) / 1e4
    series = [{"date": dates[0], "opt": 1.0, "bench": 1.0, "init": 1.0}]
    periods = []
    w_prev: dict[str, float] | None = None
    init_w = None
    v_opt = v_b = v_i = 1.0
    for k, s in enumerate(snaps):
        d, d1 = s["date"], dates[k + 1]
        sv = view["snapshots"].get(d, {})
        X, spec, prel = sv.get("x", {}), sv.get("spec", {}), prel_at[d]
        wb = normalize({t: w * prel[t] for t, w in wb_now.items() if t in X and t in prel})
        if w_prev is None:
            w0 = normalize({t: w for t, w in (start_w or wb).items() if t in X}) or wb
            init_w = dict(w0)
        else:
            w0 = normalize({t: w for t, w in w_prev.items() if t in X})
        assets = [t for t in ctx_now.assets if t in X]
        for t in w0:
            if t not in assets:
                assets.append(t)
        c = Ctx(m["factors"], X, spec, wb, w0, assets, {**ctx_now.rules, **{t: ctx_now.rules.get(t, "hold") for t in w0}},
                ctx_now.meta, {}, 0.0, d, len(wb))
        c.F = s["cov"]
        c.col_assets = set(assets)
        try:
            res = optimize(c, task, heuristics=True)
        except (ValueError, ArithmeticError) as e:
            periods.append({"date": d, "error": str(e)})
            w_new = w0
        else:
            w_new = res["weights"]
        ev = evaluate(c, w_new, task)
        turnover = sum(abs(w_new.get(t, 0.0) - w0.get(t, 0.0)) for t in set(w_new) | set(w0)) / 2
        p1 = prel_at[d1]

        def grow(w):
            g = {t: x * (p1[t] / prel[t]) for t, x in w.items() if t in p1 and t in prel and prel[t]}
            return sum(g.values()) / max(1e-12, sum(x for t, x in w.items() if t in p1 and t in prel)), g
        r_opt, g_opt = grow(w_new)
        r_b, _ = grow(wb)
        r_i, g_i = grow(normalize({t: x for t, x in init_w.items()}))
        r_opt_net = r_opt * (1 - 2 * turnover * cost)
        v_opt *= r_opt_net
        v_b *= r_b
        v_i *= r_i
        init_w = normalize(g_i)
        w_prev = normalize(g_opt)
        periods.append({"date": d, "to": d1, "ret_opt": r_opt_net - 1, "ret_bench": r_b - 1, "ret_init": r_i - 1,
                        "active": r_opt_net - r_b, "turnover": turnover, "te_ex_ante": ev["te"], "names": ev["names"],
                        "goals": ev["goals"]})
        series.append({"date": d1, "opt": v_opt, "bench": v_b, "init": v_i})
    act = [p["active"] for p in periods if "active" in p]
    n = len(act)
    mu = sum(act) / n if n else 0.0
    sd = math.sqrt(sum((a - mu) ** 2 for a in act) / (n - 1)) if n > 1 else 0.0
    per_year = 252 / rm.REFRESH
    stats = {"total_opt": v_opt - 1, "total_bench": v_b - 1, "total_init": v_i - 1, "active": v_opt - v_b,
             "te_realized": sd * math.sqrt(per_year), "ir": (mu * per_year) / (sd * math.sqrt(per_year)) if sd > 0 else None,
             "hit_rate": sum(1 for a in act if a > 0) / n if n else None,
             "avg_turnover": sum(p.get("turnover", 0.0) for p in periods) / max(1, len(periods)), "periods": n}
    return {"task": task, "series": series, "periods": periods, "stats": stats, "bench": info["bench"], "as_of": m["as_of"],
            "cost_bps": task.get("cost_bps")}


def proposal(name: str) -> dict:
    from . import store
    raw = store.kv_get(f"popt:last:{name}")
    if not raw:
        raise LookupError(f"nenhuma proposta salva para '{name}' — rode a tarefa no POPT / no saved proposal for '{name}' — run the task in POPT")
    return json.loads(raw)


def fields() -> dict:
    m = rm.model()
    out = [{"id": f[0], "pt": f[1], "en": f[2], "unit": f[3], "group": "SPECIAL"} for f in SPECIAL_FIELDS]
    out += [{"id": f["id"], "pt": f["pt"], "en": f["en"], "unit": "σ", "group": f["group"]} for f in m["factors"]]
    sectors = {}
    for t, s in m["sector"].items():
        sectors[s[0]] = {"id": s[0], "pt": s[1], "en": s[2]}
    return {"fields": out, "constraints": list(CONSTRAINT_FIELDS), "rules": list(RULES),
            "sectors": sorted(sectors.values(), key=lambda s: s["pt"]), "default": DEFAULT_TASK, "as_of": m["as_of"]}


# ================================================================ routes

def h_fields(q):
    return fields()


def h_tasks(q):
    out = []
    from . import store
    for r in cases.list():
        last = store.kv_get(f"popt:last:{r['name']}")
        out.append({"name": r["name"], "version": r["version"], "versions": r.get("versions"), "created_at": r["created_at"],
                    "description": r["payload"].get("description"), "bench": r["payload"].get("bench"),
                    "last_run": json.loads(last).get("run_at") if last else None})
    return {"items": out}


def h_task(q, name):
    import urllib.parse
    return cases.get(urllib.parse.unquote(name), q.get("version"))


def h_proposal(q, name):
    import urllib.parse
    return proposal(urllib.parse.unquote(name))


def p_save(body):
    task = normalize_task(body.get("task") or {})
    name = body.get("name") or task.get("name")
    task["name"] = cases.name(name)
    return cases.save(task["name"], task, {"goals": len(task["goals"]), "constraints": len(task["constraints"]), "bench": task["bench"]},
                      body.get("base_version"))


def p_delete(body, name):
    import urllib.parse
    from . import store
    n = urllib.parse.unquote(name)
    out = cases.delete(n)
    store.kv_set(f"popt:last:{n}", "")
    return out


ROUTES_GET = [
    (r"^/api/popt/fields$", h_fields),
    (r"^/api/popt/tasks$", h_tasks),
    (r"^/api/popt/task/([^/]+)$", h_task),
    (r"^/api/popt/proposal/([^/]+)$", h_proposal),
]
ROUTES_POST = [
    (r"^/api/popt/run$", lambda body: run(body.get("task") or {}, body.get("save_as"))),
    (r"^/api/popt/frontier$", lambda body: frontier(body.get("task") or {}, int(body.get("points") or 11))),
    (r"^/api/popt/backtest$", lambda body: backtest(body.get("task") or {})),
    (r"^/api/popt/task$", p_save),
    (r"^/api/popt/task/([^/]+)/delete$", p_delete),
]
