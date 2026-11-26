"""SEAS significance: per calendar month (monthly returns) and per weekday (daily returns) statistics of a security's
closes, so the seasonality chart can say which months (or weekdays) differ from zero or from the rest beyond chance.

Returns: month m = last close of m ÷ last close of m−1 − 1 (the running month is left out until it ends); weekday =
close ÷ previous session's close − 1, attributed to the later session's weekday (a Monday spans the weekend, a session
after a holiday spans the holiday). Prices: the CHART / SEAS path (/api/prices) — closing price, proceeds not
reinvested (as the SEAS chart), or the dividend-adjusted close with adj=1.
Per group: n, mean, median, standard deviation, hit rate (share > 0); one-sample Student t vs zero; Welch t vs the
pooled returns of every other group; a percentile bootstrap 95% CI of the mean (fixed seed, B resamples); Holm and
Bonferroni adjusted p-values over the groups (12 months or 5 weekdays) for each test; `sig` / `sig_vs` only when the
Holm-adjusted p is below ALPHA. One-way ANOVA F across the groups (are the means not all equal?). Every return is
an observation; overlapping-year effects, autocorrelation and the many charts one could look at are not corrected.
"""

import math
import random
import statistics
from datetime import date

from . import kvcache

ALPHA = 0.05
B_MONTH = 2000
B_DAY = 1000
SEED = 20261101
CACHE_TTL = 12 * 3600
MIN_MONTHS = 24  # two years of complete months, at least two observations per calendar month
MONTHS_PT = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAYS_PT = ["Seg", "Ter", "Qua", "Qui", "Sex"]
DAYS_EN = ["Mon", "Tue", "Wed", "Thu", "Fri"]


# ---------------------------------------------------------------- pure computation

def monthly_returns(closes: dict[str, float], today: str | None = None) -> list[tuple[str, float]]:
    """[(YYYY-MM, return)] from month-end to month-end closes; the month of `today` (still running) left out."""
    cur = (today or date.today().isoformat())[:7]
    last: dict[str, float] = {}
    for d in sorted(closes):
        if closes[d] and closes[d] > 0:
            last[d[:7]] = closes[d]
    ms = sorted(last)
    out = []
    for a, b in zip(ms, ms[1:]):
        ya, ma = int(a[:4]), int(a[5:7])
        if (ya * 12 + ma) + 1 != int(b[:4]) * 12 + int(b[5:7]) or b >= cur:
            continue  # a gap in the history, or the running month
        out.append((b, last[b] / last[a] - 1))
    return out


def daily_returns(closes: dict[str, float]) -> list[tuple[str, int, float]]:
    """[(date, weekday 0=Mon..4=Fri, return)] between consecutive sessions (weekend sessions dropped)."""
    ds = [d for d in sorted(closes) if closes[d] and closes[d] > 0]
    out = []
    for a, b in zip(ds, ds[1:]):
        wd = date.fromisoformat(b).weekday()
        if wd < 5 and (date.fromisoformat(b) - date.fromisoformat(a)).days <= 7:
            out.append((b, wd, closes[b] / closes[a] - 1))
    return out


def p_t(t: float | None, df: float) -> float | None:
    from .events import p_t as _p
    return _p(t, df) if t is not None and df >= 1 else None


def p_f(f: float | None, d1: int, d2: int) -> float | None:
    """Upper-tail p of Snedecor's F(d1, d2)."""
    from .events import _ibeta
    if f is None or d1 < 1 or d2 < 1 or not math.isfinite(f):
        return None
    if f <= 0:
        return 1.0
    return _ibeta(d2 / 2, d1 / 2, d2 / (d2 + d1 * f))


def holm(ps: list[float | None]) -> list[float | None]:
    """Holm step-down adjusted p-values (None entries ignored and kept None)."""
    idx = sorted((i for i, p in enumerate(ps) if p is not None), key=lambda i: ps[i])
    m = len(idx)
    out: list[float | None] = [None] * len(ps)
    run = 0.0
    for k, i in enumerate(idx):
        run = max(run, min(1.0, (m - k) * ps[i]))
        out[i] = run
    return out


def bonferroni(ps: list[float | None]) -> list[float | None]:
    m = sum(1 for p in ps if p is not None)
    return [None if p is None else min(1.0, p * m) for p in ps]


def bootstrap_ci(xs: list[float], b: int, seed: int, level: float = 0.95) -> tuple[float | None, float | None]:
    """Percentile bootstrap CI of the mean (fixed seed: same data → same interval)."""
    n = len(xs)
    if n < 3:
        return None, None
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(xs, k=n)) / n for _ in range(b))
    lo = means[int(math.floor((1 - level) / 2 * (b - 1)))]
    hi = means[int(math.ceil((1 + level) / 2 * (b - 1)))]
    return lo, hi


def _mean_sd(xs: list[float]) -> tuple[float, float | None]:
    m = sum(xs) / len(xs)
    return m, (math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else None)


def group_stats(groups: list[list[float]], b: int, seed: int = SEED) -> dict:
    """Statistics per group (see module doc) plus the Holm/Bonferroni adjustments and the ANOVA F."""
    rows = []
    for k, xs in enumerate(groups):
        row: dict = {"k": k, "n": len(xs), "mean": None, "median": None, "sd": None, "hit": None, "t": None, "p": None,
                     "t_vs": None, "p_vs": None, "diff_vs": None, "ci_lo": None, "ci_hi": None}
        if xs:
            m, sd = _mean_sd(xs)
            row.update(mean=m, median=statistics.median(xs), sd=sd, hit=sum(1 for x in xs if x > 0) / len(xs))
            if sd and len(xs) >= 3:
                row["t"] = m / (sd / math.sqrt(len(xs)))
                row["p"] = p_t(row["t"], len(xs) - 1)
            others = [x for j, ys in enumerate(groups) if j != k for x in ys]
            if len(xs) >= 3 and len(others) >= 3:
                mo, so = _mean_sd(others)
                va, vb = (sd or 0) ** 2 / len(xs), (so or 0) ** 2 / len(others)
                if va + vb > 0:
                    row["diff_vs"] = m - mo
                    row["t_vs"] = (m - mo) / math.sqrt(va + vb)
                    df = (va + vb) ** 2 / ((va * va / (len(xs) - 1) if va else 0) + (vb * vb / (len(others) - 1) if vb else 0) or 1e-300)
                    row["df_vs"] = df
                    row["p_vs"] = p_t(row["t_vs"], df)
            row["ci_lo"], row["ci_hi"] = bootstrap_ci(xs, b, seed + 7919 * k)
        rows.append(row)
    for key in ("p", "p_vs"):
        ps = [r[key] for r in rows]
        for r, h, bf in zip(rows, holm(ps), bonferroni(ps)):
            r[f"{key}_holm"], r[f"{key}_bonf"] = h, bf
    for r in rows:
        r["sig"] = r["p_holm"] is not None and r["p_holm"] < ALPHA
        r["sig_vs"] = r["p_vs_holm"] is not None and r["p_vs_holm"] < ALPHA
        r["sig_raw"] = r["p"] is not None and r["p"] < ALPHA
    return {"rows": rows, "anova": anova(groups)}


def anova(groups: list[list[float]]) -> dict:
    gs = [g for g in groups if g]
    n, k = sum(len(g) for g in gs), len(gs)
    if k < 2 or n - k < 1:
        return {"f": None, "p": None, "df1": k - 1, "df2": n - k}
    grand = sum(sum(g) for g in gs) / n
    ssb = sum(len(g) * (sum(g) / len(g) - grand) ** 2 for g in gs)
    ssw = sum((x - sum(g) / len(g)) ** 2 for g in gs for x in g)
    f = (ssb / (k - 1)) / (ssw / (n - k)) if ssw > 0 else None
    return {"f": f, "p": p_f(f, k - 1, n - k), "df1": k - 1, "df2": n - k}


def analyse(closes: dict[str, float], today: str | None = None, b_month: int = B_MONTH, b_day: int = B_DAY) -> dict:
    mr = monthly_returns(closes, today)
    dr = daily_returns(closes)
    by_m: list[list[float]] = [[] for _ in range(12)]
    for ym, r in mr:
        by_m[int(ym[5:7]) - 1].append(r)
    by_d: list[list[float]] = [[] for _ in range(5)]
    for _, wd, r in dr:
        by_d[wd].append(r)
    months = group_stats(by_m, b_month)
    for r in months["rows"]:
        r.update(id=r["k"] + 1, pt=MONTHS_PT[r["k"]], en=MONTHS_EN[r["k"]],
                 years=sorted({int(ym[:4]) for ym, _ in mr if int(ym[5:7]) == r["k"] + 1}))
        r["first_year"], r["last_year"] = (r["years"][0], r["years"][-1]) if r["years"] else (None, None)
        del r["years"]
    days = group_stats(by_d, b_day, SEED + 1)
    for r in days["rows"]:
        r.update(id=r["k"], pt=DAYS_PT[r["k"]], en=DAYS_EN[r["k"]])
    return {"months": months["rows"], "months_anova": months["anova"], "weekdays": days["rows"],
            "weekdays_anova": days["anova"], "n_months": len(mr), "n_days": len(dr),
            "first": mr[0][0] if mr else None, "last": mr[-1][0] if mr else None,
            "first_day": dr[0][0] if dr else None, "last_day": dr[-1][0] if dr else None,
            "alpha": ALPHA, "bootstrap": {"months": b_month, "weekdays": b_day, "seed": SEED, "level": 0.95}}


# ---------------------------------------------------------------- HTTP handler

def _closes(ticker: str, years: int, adj: bool) -> tuple[dict[str, float], dict]:
    from .app import h_prices  # lazy: app imports this module
    d = h_prices({"years": str(years)}, ticker)
    key = "adj_close" if adj else "close"
    c = {str(b["date"])[:10]: float(b.get(key) or b["close"]) for b in d.get("bars") or [] if b.get("close")}
    return c, d


def h_seas_sig(q, ticker):
    """SEAS significance: per-month and per-weekday mean, median, hit rate, t and p vs zero and vs the other groups,
    bootstrap 95% CI, Holm/Bonferroni adjusted p and the significant flags, ANOVA F.

    q: years= history 3–30 (default 15); adj= 1 for dividend-adjusted closes (default: closing price, as the chart)."""
    t = ticker.upper()
    y = q.get("years") or "15"
    if not str(y).isdigit() or not 3 <= int(y) <= 30:
        raise ValueError("years entre 3 e 30 / years between 3 and 30")
    years, adj = int(y), q.get("adj") == "1"
    closes, d = _closes(t, years, adj)
    n_m = len(monthly_returns(closes))
    if n_m < MIN_MONTHS:
        raise LookupError(f"{t}: histórico curto para estatística ({n_m} meses completos; mínimo {MIN_MONTHS}) / "
                          f"history too short for statistics ({n_m} complete months; minimum {MIN_MONTHS})")
    ds = sorted(closes)
    key = f"seas:sig:v1:{t}:{years}:{int(adj)}:{ds[0]}:{ds[-1]}:{len(ds)}:{closes[ds[-1]]:.6g}:{date.today().isoformat()[:7]}"
    data, ingested, _ = kvcache.cached(key, CACHE_TTL, lambda: analyse(closes))
    sec = d.get("security") or {}
    return {"ticker": t, "name": sec.get("name"), "years": years, "adjusted": adj, "sources": d.get("sources") or [],
            "ingested_at": d.get("ingested_at"), "computed_at": ingested, **data,
            "method": {"pt": "Mês = fechamento do fim do mês ÷ fim do mês anterior − 1 (mês corrente fora); dia da semana = "
                             "fechamento ÷ pregão anterior − 1. t de Student vs zero, t de Welch vs os demais grupos, IC 95% "
                             "por bootstrap (semente fixa), p ajustado por Holm (e Bonferroni) entre os 12 meses / 5 dias; "
                             "marcado só com p de Holm < 5%. ANOVA F: as médias são todas iguais? Retornos tratados como "
                             "independentes; olhar muitos ativos e janelas gera falsos positivos.",
                       "en": "Month = month-end close ÷ previous month-end − 1 (current month left out); weekday = close ÷ "
                             "previous session − 1. Student t vs zero, Welch t vs the other groups, bootstrap 95% CI (fixed "
                             "seed), Holm (and Bonferroni) adjusted p across the 12 months / 5 weekdays; flagged only when "
                             "the Holm p < 5%. ANOVA F: are all means equal? Returns treated as independent; looking at many "
                             "assets and windows yields false positives."}}


ROUTES_GET = [(r"^/api/seas/sig/([A-Za-z0-9._^=\-]+)$", h_seas_sig)]
