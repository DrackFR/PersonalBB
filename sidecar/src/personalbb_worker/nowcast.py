"""NOWC: nowcast of the IBC-Br (monthly GDP proxy, seasonally adjusted, BCB SGS 24364) month-on-month change from
monthly indicators that come out earlier, with a one-factor dynamic factor approach, and the quarter it implies.

Indicators (levels): industrial production SA (SGS 28503), retail volume (SGS 1455), heavy-vehicle toll traffic SA
(ABCR, SGS 28553), formal-job stock (CAGED, SGS 28763), electric load (ONS, SIN monthly mean) and export volume (Comex
Stat, total kg). Steps:
  1. seasonally adjust the unadjusted ones (classical multiplicative decomposition: centred 2×12 moving average of the
     log, mean deviation per calendar month, normalised to zero), then m/m growth = 100 × Δ ln;
  2. standardise each over the estimation sample — the months up to the last IBC-Br print where every indicator exists;
  3. first principal component of their correlation matrix (power iteration): loadings w, factor f = Σ w·z;
  4. bridge regression by OLS: IBC-Br m/m = a + b·f + c·(IBC-Br m/m a month earlier);
  5. ragged edge: in months after the last IBC-Br print only some indicators exist; the factor is then the least-squares
     estimate from those, f = Σ_avail w·z ÷ Σ_avail w², and the lag is the previous nowcast when there is no print.
     Contribution of indicator i = b·w_i·z_i ÷ Σ_avail w²; with the constant and the lag term they add up to the nowcast.
Bands: ± 1.96 × the bridge's residual standard deviation (ignores parameter and factor uncertainty — understated).
History: pseudo out-of-sample — for each of the last 36 IBC-Br months, everything above re-estimated with data up to
the month before, then the month predicted from that month's indicators; RMSE against an AR(1) on the IBC-Br alone and
against the sample mean. It uses today's revised data, not the vintages available at the time.
Quarter: mean IBC-Br level of the quarter (prints, then nowcasts, then the last level carried flat) vs the previous
quarter; and quarterly GDP q/q (SA volume index, SGS 22109) bridged on the IBC-Br quarterly change by OLS.
Fixtures mode runs the same model on a synthetic factor-driven panel (FIXTURE).
"""

import math
import random
from datetime import date

from . import config, fixtures
from .altdata import month_shift
from .kvcache import cached
from .net import SourceError
from .optimiser import solve
from .sources import bcb, caged, comexstat, ons

TARGET = ("IBCBR", "24364", ("IBC-Br dessazonalizado", "IBC-Br (seasonally adjusted)"))
GDP = ("22109", ("PIB — índice de volume dessazonalizado", "GDP — seasonally adjusted volume index"))
# id, label pt, label en, source, code, already seasonally adjusted
INDICATORS = [
    ("PIM", "Produção industrial (dessaz.)", "Industrial production (SA)", "sgs", "28503", True),
    ("VAREJO", "Vendas no varejo (volume)", "Retail sales (volume)", "sgs", "1455", False),
    ("PESADOS", "Fluxo de veículos pesados (ABCR, dessaz.)", "Heavy-vehicle toll traffic (ABCR, SA)", "sgs", "28553", True),
    ("CAGED", "Emprego formal (CAGED)", "Formal employment (CAGED)", "caged", caged.CODE, False),
    ("CARGA", "Carga de energia (ONS, SIN)", "Electric load (ONS, SIN)", "ons", "SIN", False),
    ("EXPORT", "Exportações em volume (Comex Stat, kg)", "Export volume (Comex Stat, kg)", "comex", "TOTAL", False),
]
SPEC = {i[0]: i for i in INDICATORS}
YEARS = 15
MIN_BALANCED = 36
OOS = 36
HORIZON = 3  # nowcast at most this many months past the last IBC-Br print
TTL = 6 * 3600
Z95 = 1.96


# ---------------------------------------------------------------- pure computation

def seasonal_adjust(levels: dict[str, float]) -> dict[str, float]:
    """Classical multiplicative adjustment of a monthly positive series (needs ≥ 36 months, else returned as is)."""
    months = sorted(m for m, v in levels.items() if v and v > 0)
    if len(months) < 36:
        return dict(levels)
    logs = [math.log(levels[m]) for m in months]
    dev: dict[int, list[float]] = {}
    for i in range(6, len(months) - 6):
        trend = (0.5 * logs[i - 6] + sum(logs[i - 5:i + 6]) + 0.5 * logs[i + 6]) / 12
        dev.setdefault(int(months[i][5:7]), []).append(logs[i] - trend)
    factor = {m: sum(v) / len(v) for m, v in dev.items()}
    mean = sum(factor.values()) / len(factor)
    return {m: math.exp(lg - (factor.get(int(m[5:7]), mean) - mean)) for m, lg in zip(months, logs)}


def growth(levels: dict[str, float]) -> dict[str, float]:
    """m/m change in % (100 × Δ ln) on consecutive months."""
    return {m: 100 * math.log(v / levels[p]) for m, v in levels.items()
            if (p := month_shift(m, -1)) in levels and v > 0 and levels[p] > 0}


def first_pc(cols: list[list[float]]) -> tuple[list[float], float]:
    """Loadings (unit norm) of the first principal component of the columns' correlation matrix, and the share of the
    total variance it explains. Columns are already standardised."""
    n, k = len(cols[0]), len(cols)
    corr = [[sum(a * b for a, b in zip(cols[i], cols[j])) / (n - 1) for j in range(k)] for i in range(k)]
    w = [1 / math.sqrt(k)] * k
    lam = 0.0
    for _ in range(1000):
        v = [sum(corr[i][j] * w[j] for j in range(k)) for i in range(k)]
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        nxt = [x / norm for x in v]
        done = max(abs(a - b) for a, b in zip(nxt, w)) < 1e-12
        w, lam = nxt, norm
        if done:
            break
    return w, lam / k


def ols(rows: list[list[float]], y: list[float]) -> dict | None:
    """Coefficients, R² and residual standard deviation (n − p degrees of freedom); None if singular or too short."""
    n, p = len(rows), len(rows[0]) if rows else 0
    if n <= p + 1:
        return None
    xtx = [[sum(r[i] * r[j] for r in rows) for j in range(p)] for i in range(p)]
    xty = [sum(r[i] * v for r, v in zip(rows, y)) for i in range(p)]
    beta = solve(xtx, xty)
    if beta is None:
        return None
    fit = [sum(b * x for b, x in zip(beta, r)) for r in rows]
    sse = sum((v - f) ** 2 for v, f in zip(y, fit))
    mean = sum(y) / n
    sst = sum((v - mean) ** 2 for v in y)
    return {"beta": beta, "r2": 1 - sse / sst if sst else None, "sigma": math.sqrt(sse / (n - p)), "n": n}


def estimate(target: dict[str, float], growths: dict[str, dict[str, float]], until: str) -> dict | None:
    """Standardisation, loadings and bridge from the balanced months ≤ `until`; None when the sample is too short."""
    ids = list(growths)
    months = sorted(m for m in target if m <= until and month_shift(m, -1) in target and all(m in growths[i] for i in ids))
    if len(months) < MIN_BALANCED or len(ids) < 2:
        return None
    stats = {}
    for i in ids:
        xs = [growths[i][m] for m in months]
        mu = sum(xs) / len(xs)
        sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / (len(xs) - 1))
        if sd == 0:
            return None
        stats[i] = (mu, sd)
    z = [[(growths[i][m] - stats[i][0]) / stats[i][1] for m in months] for i in ids]
    w, share = first_pc(z)
    f = [sum(w[k] * z[k][t] for k in range(len(ids))) for t in range(len(months))]
    y = [target[m] for m in months]
    if sum(a * b for a, b in zip(f, y)) < 0:  # orient the factor so that it rises with activity
        w, f = [-x for x in w], [-x for x in f]
    fit = ols([[1.0, f[t], target[month_shift(m, -1)]] for t, m in enumerate(months)], y)
    if fit is None:
        return None
    return {"ids": ids, "stats": stats, "w": dict(zip(ids, w)), "share": share, "fit": fit, "months": months}


def predict(model: dict, growths: dict[str, dict[str, float]], month: str, lag: float) -> dict | None:
    """Nowcast of one month from the indicators available in it, with each one's contribution."""
    avail = [i for i in model["ids"] if month in growths[i]]
    if not avail:
        return None
    a, b, c = model["fit"]["beta"]
    mass = sum(model["w"][i] ** 2 for i in avail)
    z = {i: (growths[i][month] - model["stats"][i][0]) / model["stats"][i][1] for i in avail}
    contrib = {i: b * model["w"][i] * z[i] / mass for i in avail}
    value = a + c * lag + sum(contrib.values())
    return {"value": value, "const": a, "lag": lag, "lag_contrib": c * lag, "z": z, "contrib": contrib, "coverage": mass,
            "factor": sum(model["w"][i] * z[i] for i in avail) / mass}


def pseudo_oos(target: dict[str, float], growths: dict[str, dict[str, float]], n: int = OOS) -> dict:
    """Recursive out-of-sample nowcasts of the last n target months, with AR(1) and mean benchmarks."""
    months = [m for m in sorted(target) if month_shift(m, -1) in target][-n:]
    out = {"months": [], "nowcast": [], "actual": [], "ar1": [], "mean": []}
    for m in months:
        prev = month_shift(m, -1)
        model = estimate(target, growths, prev)
        if model is None:
            continue
        p = predict(model, growths, m, target[prev])
        past = [t for t in sorted(target) if t <= prev and month_shift(t, -1) in target]
        ar = ols([[1.0, target[month_shift(t, -1)]] for t in past], [target[t] for t in past])
        if p is None or ar is None:
            continue
        out["months"].append(m)
        out["nowcast"].append(p["value"])
        out["actual"].append(target[m])
        out["ar1"].append(ar["beta"][0] + ar["beta"][1] * target[prev])
        out["mean"].append(sum(target[t] for t in past) / len(past))

    def rmse(key: str) -> float | None:
        e = [(x - a) ** 2 for x, a in zip(out[key], out["actual"])]
        return math.sqrt(sum(e) / len(e)) if e else None

    out["rmse"] = {"model": rmse("nowcast"), "ar1": rmse("ar1"), "mean": rmse("mean"), "n": len(out["months"])}
    return out


def quarter_of(month: str) -> str:
    return f"{month[:4]}Q{(int(month[5:7]) - 1) // 3 + 1}"


def quarter_months(q: str) -> list[str]:
    y, k = int(q[:4]), int(q[5])
    return [f"{y:04d}-{3 * (k - 1) + j:02d}" for j in (1, 2, 3)]


def prev_quarter(q: str) -> str:
    y, k = int(q[:4]), int(q[5])
    return f"{y - 1}Q4" if k == 1 else f"{y}Q{k - 1}"


def quarterly_means(levels: dict[str, float]) -> dict[str, float]:
    out = {}
    for q in sorted({quarter_of(m) for m in levels}):
        ms = quarter_months(q)
        if all(m in levels for m in ms):
            out[q] = sum(levels[m] for m in ms) / 3
    return out


def quarter_view(levels: dict[str, float], nowcast_levels: dict[str, float], gdp: dict[str, float] | None) -> dict:
    """The quarter of the last nowcast month: mean level from prints, then nowcasts, then the last level held flat."""
    last = max(nowcast_levels or levels)
    q = quarter_of(last)
    path = {**levels, **nowcast_levels}
    fill, out_months = path[last], []
    for m in quarter_months(q):
        if m not in path:
            path[m] = fill
            out_months.append(m)
    cur = sum(path[m] for m in quarter_months(q)) / 3
    pq = prev_quarter(q)
    if not all(m in path for m in quarter_months(pq)):
        return {"quarter": q, "qoq": None}
    prev = sum(path[m] for m in quarter_months(pq)) / 3
    qoq = 100 * (cur / prev - 1)
    res = {"quarter": q, "qoq": qoq, "annualised": 100 * ((1 + qoq / 100) ** 4 - 1),
           "sources": {m: "print" if m in levels else "nowcast" if m in nowcast_levels else "carried"
                       for m in quarter_months(q)}, "carried": out_months, "gdp": None}
    if gdp:
        ibq = quarterly_means(levels)
        pairs = [(100 * (ibq[k] / ibq[prev_quarter(k)] - 1), 100 * (gdp[k] / gdp[prev_quarter(k)] - 1))
                 for k in sorted(gdp) if k in ibq and prev_quarter(k) in ibq and prev_quarter(k) in gdp]
        fit = ols([[1.0, x] for x, _ in pairs], [y for _, y in pairs]) if len(pairs) >= 12 else None
        if fit:
            a, b = fit["beta"]
            res["gdp"] = {"qoq": a + b * qoq, "lo": a + b * qoq - Z95 * fit["sigma"], "hi": a + b * qoq + Z95 * fit["sigma"],
                          "alpha": a, "beta": b, "r2": fit["r2"], "n": fit["n"], "last": max(gdp),
                          "last_qoq": 100 * (gdp[max(gdp)] / gdp[prev_quarter(max(gdp))] - 1) if prev_quarter(max(gdp)) in gdp else None}
    return res


def run(target_levels: dict[str, float], indicator_levels: dict[str, dict[str, float]], sa: dict[str, bool],
        gdp: dict[str, float] | None = None) -> dict:
    """The whole nowcast from monthly levels (keys YYYY-MM)."""
    target = growth(target_levels)
    if not target:
        raise LookupError("IBC-Br sem dados suficientes / IBC-Br without enough data")
    growths = {i: growth(lv if sa[i] else seasonal_adjust(lv)) for i, lv in indicator_levels.items() if len(lv) >= 24}
    last_print = max(target)
    model = estimate(target, growths, last_print)
    if model is None:
        raise LookupError(f"amostra balanceada curta: são precisos {MIN_BALANCED} meses com todos os indicadores / balanced sample too short: {MIN_BALANCED} months with all indicators are needed")
    nowcasts, levels, lag = [], {}, target[last_print]
    level = target_levels[last_print]
    for k in range(1, HORIZON + 1):
        m = month_shift(last_print, k)
        p = predict(model, growths, m, lag)
        if p is None:
            break
        sigma = model["fit"]["sigma"]
        level *= math.exp(p["value"] / 100)
        levels[m] = level
        nowcasts.append({"month": m, "value": p["value"], "lo": p["value"] - Z95 * sigma, "hi": p["value"] + Z95 * sigma,
                         "level": level, "coverage": p["coverage"], "factor": p["factor"], "const": p["const"],
                         "lag": p["lag"], "lag_contrib": p["lag_contrib"], "lag_is_nowcast": k > 1,
                         "contributions": [{"id": i, "z": p["z"][i], "contrib": p["contrib"][i]} for i in model["ids"] if i in p["z"]],
                         "missing": [i for i in model["ids"] if i not in p["z"]]})
        lag = p["value"]
    a, b, c = model["fit"]["beta"]
    return {
        "last_print": last_print,
        "indicators": [{"id": i, "loading": model["w"][i], "mean": model["stats"][i][0], "sd": model["stats"][i][1],
                        "last": max(growths[i]), "sa_here": not sa[i]} for i in model["ids"]],
        "dropped": [i for i in indicator_levels if i not in growths],
        "factor": {"share": model["share"], "n": len(model["months"]), "since": model["months"][0], "until": model["months"][-1]},
        "bridge": {"const": a, "beta_factor": b, "beta_lag": c, "r2": model["fit"]["r2"], "sigma": model["fit"]["sigma"],
                   "n": model["fit"]["n"]},
        "nowcasts": nowcasts,
        "actual": {"months": sorted(target)[-60:], "mom": [target[m] for m in sorted(target)[-60:]]},
        "history": pseudo_oos(target, growths),
        "quarter": quarter_view(target_levels, levels, gdp),
    }


# ---------------------------------------------------------------- data

def _monthly(obs) -> dict[str, float]:
    return {d[:7]: v for d, v in obs if v is not None}


def _sgs(code: str) -> tuple[dict[str, float], dict]:
    s = bcb.series(code, YEARS)
    if not s["obs"]:
        raise SourceError(bcb.SOURCE, s.get("error") or f"série {code} vazia / series {code} empty")
    return _monthly((o["date"], o["value"]) for o in s["obs"]), {"source": bcb.SOURCE, "fetched_at": s.get("ingested_at"),
                                                                 "stale": bool(s.get("stale"))}


def _indicator(source: str, code: str) -> tuple[dict[str, float], dict]:
    if source == "sgs":
        return _sgs(code)
    if source == "caged":
        got = caged.stock(YEARS)
        return _monthly(got["obs"]), got["meta"]
    if source == "ons":
        t = ons.load(YEARS)
        sums: dict[str, list] = {}
        for d, v in zip(t["dates"], t[ons.SIN]):
            if v is not None:
                sums.setdefault(d[:7], []).append(v)
        today = date.today().isoformat()[:7]
        return {m: sum(v) / len(v) for m, v in sums.items() if m < today and len(v) >= 28}, t["meta"]
    got = comexstat.monthly(code, "export", YEARS)
    return {m: v[1] for m, v in got["months"].items() if v[1] > 0}, got["meta"]


def synthetic() -> tuple[dict, dict, dict]:
    """A factor-driven monthly panel ending with a ragged edge like the real one (IBC-Br two months back)."""
    rng = random.Random(24364)
    today = date.today()
    end = f"{today.year:04d}-{today.month:02d}"
    months = [month_shift(end, -k) for k in range(12 * YEARS, 0, -1)]
    load = {"PIM": 0.9, "VAREJO": 0.6, "PESADOS": 0.8, "CAGED": 0.4, "CARGA": 0.5, "EXPORT": 0.3}
    lag_end = {"PIM": 2, "VAREJO": 2, "PESADOS": 1, "CAGED": 2, "CARGA": 1, "EXPORT": 1}
    lv = {i: 100.0 for i in load}
    ib, f = 100.0, 0.0
    target, ind, gdp = {}, {i: {} for i in load}, {}
    for k, m in enumerate(months):
        f = 0.3 * f + rng.gauss(0, 1)
        left = len(months) - k
        if left > 3:
            ib *= math.exp((0.15 + 0.55 * f + rng.gauss(0, 0.35)) / 100)
            target[m] = ib
        season = 1 + 0.06 * math.sin(2 * math.pi * int(m[5:7]) / 12)
        for i, b in load.items():
            lv[i] *= math.exp((0.1 + b * f + rng.gauss(0, 0.6)) / 100)
            if left > lag_end[i]:
                ind[i][m] = lv[i] * (1 if i in ("PIM", "PESADOS") else season)
    for q, val in quarterly_means(target).items():
        gdp[q] = val * (1 + rng.gauss(0, 0.002))
    return target, ind, gdp


def h_nowcast(q):
    """IBC-Br m/m nowcast (one-factor bridge, ragged edge), contributions, out-of-sample history, quarter and GDP."""
    errors, meta = {}, {}
    if config.MODE == "fixtures":
        target, ind, gdp = synthetic()
        meta = {"IBCBR": {"source": fixtures.SOURCE, "fetched_at": None, "stale": False}}
    else:
        def load():
            out = {"target": _sgs(TARGET[1]), "ind": {}, "errors": {}, "gdp": None}
            for i, spec in SPEC.items():
                try:
                    out["ind"][i] = _indicator(spec[3], spec[4])
                except (SourceError, LookupError, ValueError) as e:
                    out["errors"][i] = str(e)
            try:
                gl, _ = _sgs(GDP[0])
                out["gdp"] = {quarter_of(m): v for m, v in gl.items()}
            except SourceError as e:
                out["errors"]["GDP"] = str(e)
            return out
        got, _, _ = cached("nowcast:data", TTL, load)
        target, tmeta = got["target"]
        ind = {i: lv for i, (lv, _) in got["ind"].items()}
        gdp, errors = got["gdp"], got["errors"]
        meta = {"IBCBR": tmeta, **{i: m for i, (_, m) in got["ind"].items()}}
    res = run(target, ind, {i: SPEC[i][5] for i in ind}, gdp)
    labels = {i: [s[1], s[2]] for i, s in SPEC.items()}
    for x in res["indicators"]:
        x.update({"label": labels[x["id"]], "source": SPEC[x["id"]][3], "code": SPEC[x["id"]][4]})
    return {**res, "target": {"id": TARGET[0], "code": TARGET[1], "label": list(TARGET[2])}, "labels": labels,
            "gdp_label": list(GDP[1]), "errors": errors, "sources": meta, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/nowcast$", h_nowcast)]
