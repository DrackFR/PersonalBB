"""CORM: correlation matrix heatmap of a list of securities, ordered by hierarchical clustering.

Correlations are stats.corr_matrix (the same numbers as CORR with three or more tickers): Pearson ρ of simple
returns on dividend-adjusted closes (stats_api.closes: the CHART path), resampled to the last close of each week or
month (?freq=D|W|M), over the last ?period (6M…5Y), each pair on the dates both traded (pairwise: a short history
does not cut the others). A pair with fewer than 8 common returns has no ρ.

Clustering: agglomerative, pure Python, on the distance d = √(½(1 − ρ)) (0 for ρ = 1, 1 for ρ = −1; a pair without ρ
counts as ρ = 0). Linkage ?method= average (UPGMA, default), single (nearest neighbour) or complete (farthest). The
heatmap rows follow the dendrogram's leaf order (each merge puts the larger cluster first, ties by the lower index,
so the order is deterministic). The merge list (left, right, height, size; ids ≥ n are earlier merges) lets the UI draw
the dendrogram.

The rolling correlation of a selected pair is CORR's pair view (/api/corr/pair, stats_api.corr_pair); this module
only serves the matrix. Shared helpers for RRG/ANOM (ticker list parsing, parallel close loading) live here.
"""

import math
import re
from concurrent.futures import ThreadPoolExecutor

from .stats import FREQS, PERIODS, corr_matrix, since_for

MAX_TICKERS = 40
WORKERS = 4
METHODS = ("average", "single", "complete")
TICKER_RX = re.compile(r"^[A-Z0-9^][A-Z0-9.\-^]{0,24}$")


# ---------------------------------------------------------------- shared helpers

def parse_tickers(raw: str | None, limit: int = MAX_TICKERS) -> list[str]:
    """'PETR4, VALE3 itub4' -> ['PETR4', 'VALE3', 'ITUB4'] (upper case, unique, in order, valid ids only)."""
    out: list[str] = []
    for t in re.split(r"[\s,;]+", (raw or "").upper()):
        if t and TICKER_RX.match(t) and t not in out:
            out.append(t)
    return out[:limit]


def load_closes(tickers: list[str], fn=None, workers: int = WORKERS) -> tuple[dict[str, dict], dict[str, str], dict[str, str]]:
    """({ticker: {date: close}}, {ticker: error}, {ticker: source}) through stats_api.closes, in parallel (bounded)."""
    if fn is None:
        from .stats_api import closes as fn  # lazy: stats_api imports app lazily too

    def one(t):
        try:
            c, src = fn(t)
            if not c:
                return t, None, "sem preços", None
            return t, c, None, src
        except Exception as e:  # one ticker failing never stops the others
            return t, None, str(e)[:200], None

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(tickers) or 1))) as pool:
        got = list(pool.map(one, tickers))
    return ({t: c for t, c, _, _ in got if c}, {t: e for t, _, e, _ in got if e},
            {t: s for t, c, _, s in got if c})


# ---------------------------------------------------------------- clustering

def distance(r: float | None) -> float:
    """√(½(1 − ρ)); a missing ρ is treated as 0 (d = √½)."""
    r = 0.0 if r is None else max(-1.0, min(1.0, r))
    return math.sqrt(max(0.0, 0.5 * (1 - r)))


def cluster(matrix: list[list[float | None]], method: str = "average") -> dict:
    """Agglomerative clustering of an n×n correlation matrix. Returns {order, merges: [[a, b, height, size]]}.
    Cluster ids: 0…n−1 the leaves, n + k the k-th merge (scipy's linkage convention)."""
    if method not in METHODS:
        raise ValueError(f"method ∈ {', '.join(METHODS)}")
    n = len(matrix)
    if n == 0:
        return {"order": [], "merges": []}
    d0 = [[0.0 if i == j else distance(matrix[i][j]) for j in range(n)] for i in range(n)]
    members: dict[int, list[int]] = {i: [i] for i in range(n)}
    leaves: dict[int, list[int]] = {i: [i] for i in range(n)}   # leaf order inside each cluster
    dist: dict[tuple[int, int], float] = {(i, j): d0[i][j] for i in range(n) for j in range(i + 1, n)}
    merges = []
    nxt = n
    while len(members) > 1:
        (a, b), h = min(dist.items(), key=lambda kv: (kv[1], kv[0]))
        ma, mb = members.pop(a), members.pop(b)
        la, lb = leaves.pop(a), leaves.pop(b)
        if len(lb) > len(la):   # larger cluster first; ties keep the lower id first
            la, lb = lb, la
        for k in [k for k in dist if a in k or b in k]:
            del dist[k]
        new = ma + mb
        for c, mc in members.items():
            ds = [d0[i][j] for i in new for j in mc]
            v = min(ds) if method == "single" else max(ds) if method == "complete" else sum(ds) / len(ds)
            dist[(c, nxt)] = v
        members[nxt] = new
        leaves[nxt] = la + lb
        merges.append([a, b, h, len(new)])
        nxt += 1
    return {"order": next(iter(leaves.values())), "merges": merges}


def summary(names: list[str], matrix: list[list[float | None]]) -> dict:
    """Average off-diagonal ρ, the most and least correlated pairs."""
    pairs = [(matrix[i][j], names[i], names[j]) for i in range(len(names)) for j in range(i + 1, len(names))
             if matrix[i][j] is not None]
    if not pairs:
        return {"mean": None, "max": None, "min": None, "pairs": 0}
    hi, lo = max(pairs), min(pairs)
    return {"mean": sum(p[0] for p in pairs) / len(pairs), "pairs": len(pairs),
            "max": {"a": hi[1], "b": hi[2], "corr": hi[0]}, "min": {"a": lo[1], "b": lo[2], "corr": lo[0]}}


def analyse(series: dict[str, dict[str, float]], freq: str, since: str, method: str = "average") -> dict:
    """Matrix in the input order plus the clustered order (pure)."""
    res = corr_matrix(series, freq, since)
    cl = cluster(res["matrix"], method)
    return {**res, **cl, "summary": summary(res["names"], res["matrix"])}


# ---------------------------------------------------------------- route

def h_corm(q):
    tickers = parse_tickers(q.get("tickers"))
    if len(tickers) < 2:
        raise ValueError("informe pelo menos 2 tickers (tickers=PETR4,VALE3,…) / give at least 2 tickers")
    period = (q.get("period") or "1Y").upper()
    freq = (q.get("freq") or "D").upper()
    method = (q.get("method") or "average").lower()
    if period not in PERIODS or freq not in FREQS or method not in METHODS:
        raise ValueError(f"period ∈ {list(PERIODS)}, freq ∈ {list(FREQS)}, method ∈ {list(METHODS)}")
    series, errors, sources = load_closes(tickers)
    if len(series) < 2:
        raise LookupError(f"menos de 2 ativos com preços / fewer than 2 securities with prices: {errors}")
    from .stats_api import label
    out = analyse(series, freq, since_for(period), method)
    return {**out, "labels": [label(n) for n in out["names"]], "period": period, "freq": freq, "method": method,
            "since": since_for(period), "errors": errors, "sources": sorted(set(sources.values())),
            "rule": {"pt": "ρ de Pearson dos retornos simples (fechamento ajustado), medidos nos mesmos intervalos: para cada par, só as datas em que os dois negociaram; ordem por "
                           "agrupamento hierárquico na distância √(½(1 − ρ)).",
                     "en": "Pearson ρ of simple returns (adjusted closes), measured over the same intervals: per pair, only the dates both traded; order by hierarchical "
                           "clustering on the distance √(½(1 − ρ))."}}


ROUTES_GET = [(r"^/api/corm$", h_corm)]
