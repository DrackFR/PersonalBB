"""Notas relativas ao setor, cobertura das dimensões e Q (v3.0-rc3, seções 5 e 6.2). Só biblioteca padrão."""
import math


def _quantile(sorted_vals, q):
    """Quantil por interpolação linear (sorted_vals não vazio)."""
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def winsorize(values, lo=0.05, hi=0.95):
    vals = sorted(v for v in values.values() if v is not None)
    if not vals:
        return dict(values)
    a, b = _quantile(vals, lo), _quantile(vals, hi)
    return {k: (None if v is None else min(max(v, a), b)) for k, v in values.items()}


def pct_rank(x, peers):
    """(posição − 0,5)/n, com empates pela posição média."""
    less = sum(1 for p in peers if p < x)
    equal = sum(1 for p in peers if p == x)
    return (less + 0.5 * equal) / len(peers)


def rank_metric(values, group, macro, higher_better=True, min_group=8):
    """Percentil no grupo setorial: setor CVM com ≥ min_group empresas com a métrica; senão o macrogrupo;
    sem setor nem macrogrupo conhecidos, todas as empresas com a métrica (nunca um grupo "sem setor")."""
    w = winsorize(values)
    have = {k: v for k, v in w.items() if v is not None}
    by_group, by_macro = {}, {}
    for k, v in have.items():
        if group.get(k) is not None:
            by_group.setdefault(group[k], []).append(v)
        if macro.get(k) is not None:
            by_macro.setdefault(macro[k], []).append(v)
    out = {}
    for k, v in w.items():
        if v is None:
            out[k] = None
            continue
        g, mg = group.get(k), macro.get(k)
        if g is not None and len(by_group[g]) >= min_group:
            peers = by_group[g]
        elif mg is not None:
            peers = by_macro[mg]
        else:
            peers = list(have.values())
        r = pct_rank(v, peers)
        out[k] = r if higher_better else 1 - r
    return out


def dimension(ranks, essential, n_metrics):
    """Nota da dimensão: exige a métrica essencial e ≥ metade das métricas (n_metrics conta a essencial uma vez).
    Uma essencial com alternativa (tupla, em ordem de preferência) conta como uma métrica: usa-se a primeira presente."""
    ess = essential if isinstance(essential, tuple) else (essential,)
    chosen = next((e for e in ess if ranks.get(e) is not None), None)
    if chosen is None:
        return None
    present = [r for k, r in ranks.items() if r is not None and (k not in ess or k == chosen)]
    if len(present) < math.ceil(n_metrics / 2):
        return None
    return sum(present) / len(present)


def q_raw(dims, active, weights=None):
    """Q bruto com as dimensões ativas (seção 5.1, item 4)."""
    weights = weights or {}
    if "D1" not in active or "D3" not in active:
        raise ValueError("D1 e D3 são sempre ativas")
    if dims.get("D1") is None or dims.get("D3") is None:
        return None
    others = [d for d in active if d not in ("D1", "D3")]
    need = math.ceil(len(others) / 2)
    if sum(1 for d in others if dims.get(d) is not None) < need:
        return None
    valid = [d for d in active if dims.get(d) is not None]
    tw = sum(weights.get(d, 1.0) for d in valid)
    return sum(dims[d] * weights.get(d, 1.0) for d in valid) / tw


def universe_percentile(raw):
    have = [v for v in raw.values() if v is not None]
    return {k: (None if v is None else pct_rank(v, have)) for k, v in raw.items()}


def v_raw(metric_ranks):
    present = [r for r in metric_ranks.values() if r is not None]
    return sum(present) / len(present) if len(present) >= 2 else None
