"""WMA engine: pure maths for the contributions analyzer (no I/O, no imports from the rest of the worker).

A dataset loader (wma_datasets.py) builds a *panel*: a weighted component tree plus series aligned on one contiguous
list of periods. `compute(panel, dim, tr, method)` turns it into the values the screen shows.

Panel (JSON-able, cached by wma.py):
    family   "rates" | "index" | "levels" | "share" | "splice" (parts: [{"from": period, "panel": sub-panel}], each
             sub-panel on the same periods and node ids; values are taken from the latest part whose "from" ≤ period)
    freq     "M" | "Q" | "D";  periods: contiguous ISO dates (month/quarter = first day, daily = the day)
    root     id of the headline node;  nodes: [{id, parent, label: [pt, en], ticker, residual?: bool}] (root first)
    s        {kind: {node: [value | None aligned with periods]}}, kinds:
               "level"            index level / dollar level / employment level
               "rate:<tr>"        published growth rate of the node for transform tr (%)
               "contrib:<tr>"     published (official) contribution for tr (pp)
               "weight"           weight in % per period (time-varying weights, e.g. IPCA "peso mensal")
               "nominal"          nominal level used for share weights (formula F)
    regimes  (family "index") weight periods for chain-linked / fixed-base indices, see `contrib_linked`
    base_weight {node: %}  fixed weights for the "simple" method (contribution = weight × own growth / 100)
    tr       (family "levels") {tr: [window, lag, kind]}, kind "pct" (pp / %) or "chg" (change in units)
    lags     {tr: lag in periods} for families "rates"/"index"/"share"
    unit_level  unit of the "level" kind ("index", "USD mn", "thous.")
    residual    True → a "Residual (rounding/other)" row = total − Σ top-level contributions

Contribution formulas (checked against official figures, see docs/econ-wma.md):
    (A) fixed-base Laspeyres     C_i = w_i · (I_i,t − I_i,t−k) / I_t−k             (links at the base, I = 100)
    (B) monthly weights          C_i = w_i,t · r_i,t / 100                         (IPCA "peso mensal")
    (C) compounded monthly       C_i,12 = Σ_k c_i,k · Π_{j<k} (1 + π_j / 100)      (YoY from monthly contributions)
    (D/E) chain-linked (Dec link) the path t−k → t is split at each link L: Σ I_tot,L · w_i · ΔI_i / I_i,L, ÷ I_tot,t−k
    (F) share × growth           C_i = nominal_i,t−k / nominal_tot,t−k · g_i,t
    (G) levels                   C_i = (S_i,t − S_i,t−lag) / S_tot,t−lag · 100      (exactly additive)
    simple (reference screen)    C_i = base weight_i · g_i / 100
"""

from __future__ import annotations

from datetime import date, timedelta

DIMS = ("contribution", "growth", "level", "weight")
RESID_ID = "_resid"
RESID_LABEL = ["Resíduo (arredondamento/outros)", "Residual (rounding/other)"]


# ------------------------------------------------------------------ periods

def month_add(p: str, k: int) -> str:
    """'YYYY-MM-..' shifted by k months → 'YYYY-MM-01'."""
    y, m = int(p[:4]), int(p[5:7]) - 1 + k
    y, m = y + m // 12, m % 12
    return f"{y:04d}-{m + 1:02d}-01"


def shift(p: str, k: int, freq: str) -> str:
    if freq == "M":
        return month_add(p, k)
    if freq == "Q":
        return month_add(p, 3 * k)
    if freq == "D":
        return (date.fromisoformat(p) + timedelta(days=k)).isoformat()
    raise ValueError(f"freq {freq}")


def norm_period(p: str, freq: str) -> str:
    """Any 'YYYY-MM[-DD]' → the panel's period key (first day of the month / quarter, or the day)."""
    if freq == "D":
        return p[:10]
    y, m = int(p[:4]), int(p[5:7])
    if freq == "Q":
        m = (m - 1) // 3 * 3 + 1
    return f"{y:04d}-{m:02d}-01"


def period_range(first: str, last: str, freq: str) -> list[str]:
    out, p = [], norm_period(first, freq)
    last = norm_period(last, freq)
    while p <= last:
        out.append(p)
        p = shift(p, 1, freq)
    return out


def align(points, periods: list[str], freq: str) -> list:
    """{date: v} or [(date, v)] → list aligned with `periods` (None where absent)."""
    items = points.items() if isinstance(points, dict) else points
    m = {}
    for d, v in items:
        if v is not None:
            m[norm_period(d, freq)] = float(v)
    return [m.get(p) for p in periods]


# ------------------------------------------------------------------ small helpers

def pct(a, b):
    return (a / b - 1.0) * 100.0 if a is not None and b not in (None, 0) else None


def lagged(xs: list, lag: int) -> list:
    return [xs[i - lag] if i - lag >= 0 else None for i in range(len(xs))]


def rolling_sum(xs: list, w: int) -> list:
    """Sum of the last w values ending at each position; None when any of them is missing (never zero-filled)."""
    if w <= 1:
        return list(xs)
    out, s, miss = [], 0.0, 0
    for i, x in enumerate(xs):
        if x is None:
            miss += 1
        else:
            s += x
        if i >= w:
            old = xs[i - w]
            if old is None:
                miss -= 1
            else:
                s -= old
        out.append(s if i >= w - 1 and miss == 0 else None)
    return out


def growth(xs: list, lag: int, window: int = 1) -> list:
    s = rolling_sum(xs, window)
    return [pct(a, b) for a, b in zip(s, lagged(s, lag))]


def residual(total: list, parts: list[list]) -> list:
    """total − Σ parts, None where the total or any part is missing."""
    out = []
    for i, t in enumerate(total):
        vals = [p[i] for p in parts]
        out.append(t - sum(vals) if t is not None and vals and all(v is not None for v in vals) else None)
    return out


def total_of(parts: list[list]) -> list:
    out = []
    for i in range(len(parts[0]) if parts else 0):
        vals = [p[i] for p in parts]
        out.append(sum(vals) if all(v is not None for v in vals) else None)
    return out


# ------------------------------------------------------------------ contribution methods

def contrib_weighted_rate(w: list, rate: list) -> list:
    """(B) and the simple method: weight (%) × rate (%) / 100 → pp."""
    return [a * b / 100.0 if a is not None and b is not None else None for a, b in zip(w, rate)]


def contrib_compound(c: list, pi: list, n: int) -> list:
    """(C) contribution over n periods from per-period contributions c and the headline's per-period change pi (%):
    Σ_{k=t−n+1..t} c_k · Π_{j=t−n+1..k−1} (1 + pi_j / 100). Exact when the headline aggregates its parts each period."""
    out = []
    for t in range(len(c)):
        if t - n + 1 < 0:
            out.append(None)
            continue
        acc, factor, ok = 0.0, 1.0, True
        for k in range(t - n + 1, t + 1):
            if c[k] is None or pi[k] is None:
                ok = False
                break
            acc += c[k] * factor
            factor *= 1 + pi[k] / 100.0
        out.append(acc if ok else None)
    return out


def regime_index(regimes: list[dict], i: int) -> int | None:
    """Regime r covers positions (start_r, start_{r+1}]; regimes sorted by start."""
    r = None
    for k, reg in enumerate(regimes):
        if reg["start"] < i:
            r = k
        else:
            break
    return r


def contrib_linked(idx: list, tot: list, regimes: list[dict], node: str, lag: int) -> list:
    """(A)/(D)/(E): contribution (pp) of `node` (index levels `idx`) to the % change of the total index `tot` between
    t−lag and t, for an index that is chain-linked at each regime's link period with weights fixed inside a regime.

    regime = {"start": position of the link period (may be < 0), "w": {node: share of 1},
              optional "link_tot": total index at the link, "link": {node: index at the link}} — the explicit link
    values are for a fixed base (e.g. a 2024=100 index: link_tot = 100, link = {node: 100}, start = −10**9).
    Path t0 → t is split at every link L inside it; each piece adds I_tot,L · w_i · (I_i,b − I_i,a) / I_i,L."""
    n = len(tot)
    out = []
    for t in range(n):
        t0 = t - lag
        if t0 < 0 or tot[t0] in (None, 0):
            out.append(None)
            continue
        r0, r1 = regime_index(regimes, t0), regime_index(regimes, t)
        if r0 is None and regimes and regimes[0]["start"] == t0:
            r0 = 0   # t0 is the first regime's own link period: the path t0 → t starts inside that regime
        if r0 is None or r1 is None:
            out.append(None)
            continue
        acc, a, ok = 0.0, t0, True
        for r in range(r0, r1 + 1):
            reg = regimes[r]
            b = t if r == r1 else regimes[r + 1]["start"]
            if b <= a:
                continue
            w = (reg.get("w") or {}).get(node)
            if "link_tot" in reg and reg.get("link_tot") is not None:
                lt, li = reg["link_tot"], (reg.get("link") or {}).get(node)
            else:
                s = reg["start"]
                lt = tot[s] if 0 <= s < n else None
                li = idx[s] if 0 <= s < n else None
            ia, ib = idx[a], idx[b]
            if w is None or lt is None or li in (None, 0) or ia is None or ib is None:
                ok = False
                break
            acc += lt * w * (ib - ia) / li
            a = b
        out.append(100.0 * acc / tot[t0] if ok else None)
    return out


def regime_weight(regimes: list[dict], node: str, n: int) -> list:
    """Weight (%) of `node` in force at each position."""
    out = []
    for t in range(n):
        r = regime_index(regimes, t)
        w = (regimes[r].get("w") or {}).get(node) if r is not None else None
        out.append(w * 100.0 if w is not None else None)
    return out


def contrib_levels(li: list, lt: list, window: int, lag: int) -> list:
    """(G) (S_i,t − S_i,t−lag) / S_tot,t−lag × 100 with S = rolling sum over `window` periods: adds up exactly."""
    si, st = rolling_sum(li, window), rolling_sum(lt, window)
    out = []
    for t in range(len(li)):
        b = t - lag
        if b < 0 or si[t] is None or si[b] is None or st[b] in (None, 0):
            out.append(None)
        else:
            out.append((si[t] - si[b]) / st[b] * 100.0)
    return out


def change_levels(li: list, window: int, lag: int) -> list:
    s = rolling_sum(li, window)
    return [s[t] - s[t - lag] if t - lag >= 0 and s[t] is not None and s[t - lag] is not None else None
            for t in range(len(li))]


def weight_levels(li: list, lt: list, window: int, lag: int) -> list:
    """Share (%) of the node in the total over the comparison window (t−lag); lag 0 = current window."""
    si, st = rolling_sum(li, window), rolling_sum(lt, window)
    out = []
    for t in range(len(li)):
        b = t - lag
        out.append(si[b] / st[b] * 100.0 if b >= 0 and si[b] is not None and st[b] not in (None, 0) else None)
    return out


def contrib_share(nom_i: list, nom_t: list, rate: list, lag: int) -> list:
    """(F) nominal share at t−lag × volume growth at t (pp)."""
    out = []
    for t in range(len(rate)):
        b = t - lag
        if b < 0 or rate[t] is None or nom_i[b] is None or nom_t[b] in (None, 0):
            out.append(None)
        else:
            out.append(nom_i[b] / nom_t[b] * rate[t])
    return out


# ------------------------------------------------------------------ tree

def children_map(nodes: list[dict]) -> dict[str, list[str]]:
    ch: dict[str, list[str]] = {}
    for n in nodes:
        if n.get("parent") is not None:
            ch.setdefault(n["parent"], []).append(n["id"])
    return ch


def subtree(nodes: list[dict], root: str) -> list[dict]:
    """Nodes of the subtree under `root` (root first, original order kept)."""
    ch = children_map(nodes)
    keep, stack = set(), [root]
    while stack:
        x = stack.pop()
        keep.add(x)
        stack.extend(ch.get(x, []))
    return [n for n in nodes if n["id"] in keep]


def depths(nodes: list[dict], root: str) -> dict[str, int]:
    parent = {n["id"]: n.get("parent") for n in nodes}
    out = {}
    for n in nodes:
        d, x = 0, n["id"]
        while x != root and x is not None and d < 50:
            x = parent.get(x)
            d += 1
        out[n["id"]] = d if x == root else None
    return out


# ------------------------------------------------------------------ compute

def _lag(panel: dict, tr: str) -> int:
    lag = (panel.get("lags") or {}).get(tr)
    if lag is None:
        raise ValueError(f"transformação {tr} indisponível / transform {tr} not available")
    return int(lag)


def compute(panel: dict, dim: str, tr: str, method: str | None = None) -> dict:
    """→ {"values": {node: list}, "total": list, "unit": str, "weights": {node: list (%)}, "notes": [[pt, en]]}.
    "values" covers every node except the root; the root's series is "total" (for contributions: the headline's
    growth, i.e. the published total, never the sum of the bars)."""
    fam = panel["family"]
    if dim not in DIMS:
        raise ValueError(f"dim: {' | '.join(DIMS)} / dim: {' | '.join(DIMS)}")
    fn = {"rates": _compute_rates, "index": _compute_index, "levels": _compute_levels, "share": _compute_share,
          "splice": _compute_splice}.get(fam)
    if fn is None:
        raise ValueError(f"família desconhecida {fam} / unknown family {fam}")
    out = fn(panel, dim, tr, method)
    out.setdefault("notes", [])
    if dim == "contribution" and panel.get("residual") and not any(n.get("residual") for n in panel["nodes"]):
        top = [n["id"] for n in panel["nodes"] if n.get("parent") == panel["root"]]
        parts = [out["values"].get(i) for i in top]
        if parts and all(p is not None for p in parts):
            out["values"][RESID_ID] = residual(out["total"], parts)
    return out


def _series(panel: dict, kind: str, node: str) -> list | None:
    return (panel["s"].get(kind) or {}).get(node)


def _none(n: int) -> list:
    return [None] * n


def _compute_rates(panel: dict, dim: str, tr: str, method) -> dict:
    """IPCA-style: per-period rates and weights per node; contributions (B), longer horizons by (C)."""
    root, n = panel["root"], len(panel["periods"])
    ids = [x["id"] for x in panel["nodes"] if x["id"] != root]
    lag = _lag(panel, tr)
    base = panel.get("base_tr") or "mom"
    w = {i: _series(panel, "weight", i) or _none(n) for i in ids}
    vals, unit = {}, "%"
    if dim == "contribution":
        unit = "pp"
        pi = _series(panel, f"rate:{base}", root) or _none(n)
        for i in ids:
            c = contrib_weighted_rate(w[i], _series(panel, f"rate:{base}", i) or _none(n))
            vals[i] = c if lag == 1 else contrib_compound(c, pi, lag)
        total = _series(panel, f"rate:{tr}", root) or _none(n)
    elif dim == "growth":
        for i in ids:
            vals[i] = _series(panel, f"rate:{tr}", i) or _none(n)
        total = _series(panel, f"rate:{tr}", root) or _none(n)
    elif dim == "weight":
        vals = w
        total = _series(panel, "weight", root) or [100.0] * n
    else:
        raise ValueError("nível indisponível para este conjunto / level not available for this dataset")
    return {"values": vals, "total": total, "unit": unit, "weights": w}


def _compute_index(panel: dict, dim: str, tr: str, method) -> dict:
    """Index levels with chain-linked or fixed-base weights, official contributions when published, or the simple
    method (base weight × own growth)."""
    root, n = panel["root"], len(panel["periods"])
    ids = [x["id"] for x in panel["nodes"] if x["id"] != root]
    lag = _lag(panel, tr)
    regimes = panel.get("regimes") or []
    base_w = panel.get("base_weight") or {}
    tot_level = _series(panel, "level", root)
    notes = []

    def own_growth(i):
        r = _series(panel, f"rate:{tr}", i)
        if r is not None and any(v is not None for v in r):
            return r
        lv = _series(panel, "level", i)
        return growth(lv, lag) if lv is not None else _none(n)

    if regimes:
        weights = {i: regime_weight(regimes, i, n) for i in ids}
    elif base_w:
        weights = {i: [base_w[i]] * n if base_w.get(i) is not None else _none(n) for i in ids}
    else:
        weights = {i: _series(panel, "weight", i) or _none(n) for i in ids}
    if panel["s"].get("weight") and regimes:  # published weights (e.g. HICP item weights) win over regime shares
        for i in ids:
            if _series(panel, "weight", i):
                weights[i] = _series(panel, "weight", i)
    vals, unit = {}, "%"
    total = own_growth(root)
    if dim == "contribution":
        unit = "pp"
        m = method or panel.get("default_method") or "exact"
        for i in ids:
            off = _series(panel, f"contrib:{tr}", i)
            if m == "simple" and base_w:
                c = contrib_weighted_rate(weights[i], own_growth(i))
            elif regimes and tot_level is not None and _series(panel, "level", i) is not None:
                c = contrib_linked(_series(panel, "level", i), tot_level, regimes, i, lag)
            else:
                c = _none(n)
            if off is not None:  # official contributions where published, the formula elsewhere
                c = [o if o is not None else x for o, x in zip(off, c)]
            vals[i] = c
    elif dim == "growth":
        vals = {i: own_growth(i) for i in ids}
    elif dim == "level":
        unit = panel.get("unit_level") or "index"
        vals = {i: _series(panel, "level", i) or _none(n) for i in ids}
        total = tot_level or _none(n)
    else:
        vals = weights
        total = [100.0] * n
    return {"values": vals, "total": total, "unit": unit, "weights": weights, "notes": notes}


def _compute_levels(panel: dict, dim: str, tr: str, method) -> dict:
    """Dollar / employment levels: contributions (G) add up exactly; weights = share of the comparison window."""
    root, n = panel["root"], len(panel["periods"])
    ids = [x["id"] for x in panel["nodes"] if x["id"] != root]
    spec = (panel.get("tr") or {}).get(tr)
    if spec is None:
        raise ValueError(f"transformação {tr} indisponível / transform {tr} not available")
    window, lag, kind = int(spec[0]), int(spec[1]), spec[2]
    L = {i: _series(panel, "level", i) or _none(n) for i in ids}
    LT = _series(panel, "level", root) or _none(n)
    weights = {i: weight_levels(L[i], LT, window, lag) for i in ids}
    unit_level = panel.get("unit_level") or ""
    if dim == "contribution":
        if kind == "chg":
            vals, total, unit = {i: change_levels(L[i], window, lag) for i in ids}, change_levels(LT, window, lag), unit_level
        else:
            vals, total, unit = {i: contrib_levels(L[i], LT, window, lag) for i in ids}, growth(LT, lag, window), "pp"
    elif dim == "growth":
        vals, total, unit = {i: growth(L[i], lag, window) for i in ids}, growth(LT, lag, window), "%"
    elif dim == "level":
        vals, total, unit = L, LT, unit_level
    else:
        vals, total, unit = weights, [100.0 if v is not None else None for v in weight_levels(LT, LT, window, lag)], "%"
    return {"values": vals, "total": total, "unit": unit, "weights": weights}


def _compute_share(panel: dict, dim: str, tr: str, method) -> dict:
    """(F) GDP: nominal share at t−lag × volume growth; total = published GDP volume growth."""
    root, n = panel["root"], len(panel["periods"])
    ids = [x["id"] for x in panel["nodes"] if x["id"] != root]
    lag = _lag(panel, tr)
    NT = _series(panel, "nominal", root) or _none(n)
    rate = {i: _series(panel, f"rate:{tr}", i) or _none(n) for i in ids}
    weights = {i: weight_levels(_series(panel, "nominal", i) or _none(n), NT, 1, lag) for i in ids}
    total = _series(panel, f"rate:{tr}", root) or _none(n)
    if dim == "contribution":
        vals = {i: contrib_share(_series(panel, "nominal", i) or _none(n), NT, rate[i], lag) for i in ids}
        unit = "pp"
    elif dim == "growth":
        vals, unit = rate, "%"
    elif dim == "level":
        vals, total, unit = ({i: _series(panel, "nominal", i) or _none(n) for i in ids}, NT, panel.get("unit_level") or "")
    else:
        vals, total, unit = weights, [100.0] * n, "%"
    return {"values": vals, "total": total, "unit": unit, "weights": weights}


def _compute_splice(panel: dict, dim: str, tr: str, method) -> dict:
    """Several sub-panels on the same periods (e.g. two index bases); each period takes the latest part in force."""
    periods = panel["periods"]
    parts = sorted(panel["parts"], key=lambda p: p["from"])
    outs = [compute(p["panel"], dim, tr, method) for p in parts]
    starts = [next((i for i, x in enumerate(periods) if x >= p["from"]), len(periods)) for p in parts]
    owner = [max((k for k, s0 in enumerate(starts) if s0 <= t), default=0) for t in range(len(periods))]

    def pick(get):
        return [get(outs[owner[t]])[t] if get(outs[owner[t]]) is not None else None for t in range(len(periods))]

    keys = set().union(*(o["values"].keys() for o in outs))
    vals = {k: pick(lambda o, k=k: o["values"].get(k)) for k in keys}
    wkeys = set().union(*(o["weights"].keys() for o in outs))
    weights = {k: pick(lambda o, k=k: o["weights"].get(k)) for k in wkeys}
    notes = []
    for o in outs:
        notes += [x for x in o.get("notes") or [] if x not in notes]
    return {"values": vals, "total": pick(lambda o: o["total"]), "unit": outs[-1]["unit"], "weights": weights, "notes": notes}
