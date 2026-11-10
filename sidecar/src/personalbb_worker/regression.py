"""REG — regression workbench (OB-3.4): y on one or more regressors, each any id memorystats.load accepts (a security →
returns or levels, a SERIES id such as SGS:433, a CALC expression). Needs the `analysis` pack (statsmodels); without it
the route answers 424 (packs.PackMissing). Every third-party import is inside `analyze` / `h_reg`.

    GET /api/reg?y=<id>&x=<id1>,<id2>,…[&tr=…][&years=N][&freq=D|W|M][&const=1][&cov=…][&lags=N][&method=OLS|GLSAR]
                [&roll=N][&bg=N]

  y, x     ids separated by commas OUTSIDE parentheses (ACC(SGS:433,12) is one expression). A single token that looks
           like an id (PETR4, ^BVSP, USDBRL=X, IDX_BVSP.YF, SGS:433, BRK-B) is loaded as a security / SERIES id; anything
           else (SGS:433-SGS:432, ACC(SGS:433,12)) is a CALC expression. A hyphenated token is an id, as in memorystats
           (so PETR4-VALE3 is NOT a spread: write it as PETR4 - VALE3 with spaces, or use CALC). Public data only
           (prices, SERIES, CALC) — the route is PUBLIC.
  tr       one of LEVEL | DIFF | RET | LOGRET (RET and LOGRET are the log return) | PCT (simple return), applied to
           every variable; or a comma list with one entry per variable, y first ("LEVEL,RET,DIFF"). Default per
           variable: RET for a security, LEVEL for a SERIES / CALC.
  years    history window (1–40), passed to each loader.
  calendar Duplicate dates inside a series keep the LAST value (counted in `align.duplicates`, not as join drops).
           The LEVELS of all series are inner-joined first (exact date, or period with freq=), and the transforms are
           applied AFTER the join, so every variable's return spans the same horizon (a day missing in one series makes
           the returns of all series span two days, instead of mismatching the horizons). Without freq, series of
           different frequencies share few dates: the route then answers with an error suggesting freq=M.
  freq     D | W | M: resample each series by its LAST observation in the day / ISO week / month and join by that
           period (a monthly SGS dated on the 1st joins the month-end close). Under W/M a difference never spans a
           missing period: such a row is dropped and counted in `align.span_dropped`. The current (incomplete) week /
           month is dropped and flagged (`partial_period` warning). Rows lost in the join are in `align.series`.
  const    1 (default) adds an intercept; 0 fits through the origin (R² is then uncentred — statsmodels' convention).
  cov      nonrobust (default) | HC0 | HC1 | HC3 | HAC. Inference uses the t distribution with df_resid in every case
           (R's coeftest convention); HAC is Newey–West (Bartlett kernel, no small-sample correction) with `lags`
           (default ⌊4 (n/100)^(2/9)⌋, the Newey–West rule; lags ≥ n − 1 is refused, lags > n/4 warns). HAC with lags = 0 is
           exactly HC0.
  method   OLS (default) | GLSAR (feasible GLS with AR(1) errors, Cochrane–Orcutt style iteration, ≤ 10 rounds; the
           covariance is the GLS one and `cov` is ignored; diagnostics run on the whitened residuals; the first observation
           is lost to the AR filter, so n_used = n − 1; R², F and the residual SD are those of the TRANSFORMED model —
           `r2_original` and `resid_sd_original` are computed on y − Xb; AIC/BIC/loglik are not reported because they
           are not comparable with OLS; `converged` and `iterations` are returned). WLS is not
           offered: there is no defensible weight for market data without the user's own variance model.
  roll     window of RollingOLS (coefficients and nonrobust t-statistics through time).
  bg       Breusch–Godfrey lags (default 12 monthly, 4 quarterly, else 5; capped at n/5).

Diagnostics (statsmodels, residuals of the OLS fit; whitened for GLSAR), each with H0 and the 5 % decision in pt/en:
Durbin–Watson (statistic only: ≈ 2(1−ρ̂)), Breusch–Godfrey LM (H0 no serial correlation up to `bg` lags, χ²(bg)),
Breusch–Pagan LM = n·R² of e² on the regressors (Koenker form, H0 homoskedastic, χ²(k−1)), White LM (e² on the
regressors, squares and cross products, χ²(rank−1)), Jarque–Bera of the residuals (H0 normal, χ²(2)), VIF per regressor
(1/(1−R²_j), regressing x_j on the others plus the intercept), condition number (statsmodels' unscaled value of the
design matrix and the Belsley column-equilibrated one). Durbin–Watson is a reference value only (no exact p).
AIC/BIC follow statsmodels: k counts the coefficients WITHOUT σ², so AIC differs by 2 from R's AIC(lm) (which counts
σ²) and BIC by ln n; compare models only within the same convention.
"""

import math
import re
import urllib.parse
from datetime import date

from . import packs
from .forecast import adf, kpss   # stdlib implementations (no pack needed)

MAX_POINTS = 1500
FREQS = ("D", "W", "M")
TRS = ("LEVEL", "DIFF", "RET", "LOGRET", "PCT")
COVS = ("nonrobust", "HC0", "HC1", "HC3", "HAC")
METHODS = ("OLS", "GLSAR")
ID_RE = re.compile(r"^(\^?[A-Z0-9._=\-]+|[A-Z]+:[A-Z0-9_.]+)$")


def _n(x):
    """JSON-safe float (None for NaN / inf), 10 significant digits."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return float(f"{x:.10g}") if math.isfinite(x) else None


def _split_top(s: str) -> list[str]:
    """Split on commas at parenthesis depth 0 (ACC(SGS:433,12) stays whole)."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur).strip())
    return [x for x in out if x]


def _load(token: str, years: int | None) -> dict:
    """{kind, id, label, unit, source, dates, values, …}: an id (wider than memorystats' _ID: also `_`, `=`) goes to
    forecast.load_input (what memorystats.load does for its own ids); anything else is a CALC expression."""
    tok = urllib.parse.unquote(token).strip()
    sid = tok.upper()
    if ID_RE.match(sid):
        from .forecast import load_input
        yrs = years or (15 if ":" in sid else 5)
        return load_input(sid, yrs) | {"years": yrs}
    from . import memorystats
    return memorystats.load({"expr": tok} | ({"years": str(years)} if years else {}))


# ---------------------------------------------------------------- alignment (pure, stdlib)

def _period_key(d: str, freq: str):
    if freq == "D":
        return d[:10]
    dt = date.fromisoformat(d[:10])
    if freq == "W":
        iso = dt.isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    return d[:7]


def resample_last(dates: list[str], values: list[float], freq: str | None) -> tuple[list, list[str], list[float]]:
    """(keys, last date of each period, last value of each period); no freq → the date itself is the key."""
    if not freq:
        return list(dates), list(dates), list(values)
    keys, ds, vs = [], [], []
    for d, v in zip(dates, values):
        k = _period_key(d, freq)
        if keys and keys[-1] == k:
            ds[-1], vs[-1] = d, v
        else:
            keys.append(k)
            ds.append(d)
            vs.append(v)
    return keys, ds, vs


def _transform(dates: list[str], values: list[float], tr: str) -> tuple[list[str], list[float]]:
    tr = "RET" if tr == "LOGRET" else tr
    if tr == "LEVEL":
        return list(dates), list(values)
    if tr in ("RET", "PCT") and any(v <= 0 for v in values):
        raise ValueError("retornos exigem valores positivos: use DIFF ou LEVEL / returns need positive values: use DIFF or LEVEL")
    pairs = list(zip(values, values[1:]))
    if tr == "RET":
        xs = [math.log(b / a) for a, b in pairs]
    elif tr == "PCT":
        xs = [b / a - 1 for a, b in pairs]
    elif tr == "DIFF":
        xs = [b - a for a, b in pairs]
    else:
        raise ValueError(f"tr ∈ {list(TRS)}")
    return dates[1:], xs


def dedupe(dates: list[str], values: list[float]) -> tuple[list[str], list[float], int]:
    """Sorted by date, duplicates keep the LAST value; returns the number of duplicate rows removed."""
    last: dict[str, float] = {}
    for d, v in zip(dates, values):
        last[d[:10] if len(d) > 10 else d] = v
    ds = sorted(last)
    return ds, [last[d] for d in ds], len(dates) - len(ds)


def drop_partial(keys: list, ds: list[str], vs: list[float], freq: str | None) -> bool:
    """Under freq=W/M the period that contains today is still open: drop it. True when it was dropped."""
    if freq in ("W", "M") and keys and keys[-1] == _period_key(date.today().isoformat(), freq):
        keys.pop(), ds.pop(), vs.pop()
        return True
    return False


def _period_index(key: str, freq: str | None):
    if freq == "M":
        y, m = key.split("-")
        return int(y) * 12 + int(m)
    if freq == "W":
        y, w = key.split("-W")
        return date.fromisocalendar(int(y), int(w), 1).toordinal() // 7
    return None


def align(series: list[dict]) -> dict:
    """series: [{name, keys, dates, values}] of LEVELS. Inner join by key → {keys, dates, cols, align}."""
    maps = [dict(zip(s["keys"], zip(s["dates"], s["values"]))) for s in series]
    common = set(maps[0])
    for m in maps[1:]:
        common &= set(m)
    keys = sorted(common)
    dates = [max(m[k][0] for m in maps) for k in keys]
    cols = [[m[k][1] for k in keys] for m in maps]
    rep = [{"name": s["name"], "obs": len(s["keys"]), "used": len(keys), "dropped": len(s["keys"]) - len(keys)} for s in series]
    return {"keys": keys, "dates": dates, "cols": cols,
            "align": {"n": len(keys), "series": rep, "first": dates[0] if dates else None, "last": dates[-1] if dates else None}}


def transform_joined(keys: list, dates: list[str], cols: list[list[float]], trs: list[str], freq: str | None):
    """Transform the JOINED levels (so every variable's return spans the same horizon). Row 0 has no return and, when
    any variable is differenced, is dropped for every variable; under freq=W/M a row whose previous joined period is
    not the adjacent one is dropped as well (a difference never spans a missing period). → (dates, cols, span_dropped)."""
    trs = ["RET" if t == "LOGRET" else t for t in trs]
    if all(t == "LEVEL" for t in trs):
        return list(dates), [list(c) for c in cols], 0
    keep, span = [], 0
    for i in range(1, len(keys)):
        if freq in ("W", "M") and _period_index(keys[i], freq) - _period_index(keys[i - 1], freq) != 1:
            span += 1
            continue
        keep.append(i)
    out = []
    for col, tr in zip(cols, trs):
        if tr == "LEVEL":
            out.append([col[i] for i in keep])
            continue
        if tr in ("RET", "PCT") and any(v <= 0 for v in col):
            raise ValueError("retornos exigem valores positivos: use DIFF ou LEVEL / returns need positive values: use DIFF or LEVEL")
        if tr == "RET":
            out.append([math.log(col[i] / col[i - 1]) for i in keep])
        elif tr == "PCT":
            out.append([col[i] / col[i - 1] - 1 for i in keep])
        elif tr == "DIFF":
            out.append([col[i] - col[i - 1] for i in keep])
        else:
            raise ValueError(f"tr ∈ {list(TRS)}")
    return [dates[i] for i in keep], out, span


# ---------------------------------------------------------------- the regression (needs the pack)

def _decision(p, what_pt: str, what_en: str) -> dict:
    if p is None:
        return {"reject": None, "pt": "indisponível", "en": "unavailable"}
    rej = p < 0.05
    pp = "< 0,0001" if p < 1e-4 else f"= {p:.4g}".replace(".", ",")
    pe = "< 0.0001" if p < 1e-4 else f"= {p:.4g}"
    return {"reject": rej,
            "pt": f"p {pp} {'<' if rej else '≥'} 5%: {'rejeita' if rej else 'não rejeita'} H0 ({what_pt})",
            "en": f"p {pe} {'<' if rej else '≥'} 5%: {'reject' if rej else 'do not reject'} H0 ({what_en})"}


def _test(name, stat, p, df, h0_pt, h0_en, **extra) -> dict:
    return {"name": name, "stat": _n(stat), "p": _n(p), "df": df, "h0_pt": h0_pt, "h0_en": h0_en,
            **_decision(None if p is None or not math.isfinite(p) else float(p), h0_pt, h0_en), **extra}


def default_bg(n: int, freq: str | None) -> int:
    base = 12 if freq == "M" else 4 if freq == "Q" else 5
    return max(1, min(base, n // 5))


def analyze(*a, **kw) -> dict:
    """Fit y ~ X (X: n × m regressors WITHOUT the intercept) and run every diagnostic. Needs the analysis pack.
    analyze(dates, y, X, names, *, y_name, const, cov, lags, method, roll, bg, freq, level_flags). statsmodels' own
    warnings (future API notes, rank notes on auxiliary regressions) are silenced: the rank of the design is checked
    here and every failed auxiliary test is reported in its own `error` field."""
    import warnings
    packs.require("analysis")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return _analyze(*a, **kw)


def _analyze(dates: list[str], y, X, names: list[str], *, y_name: str = "y", const: bool = True, cov: str = "nonrobust",
             lags: int | None = None, method: str = "OLS", roll: int | None = None, bg: int | None = None,
             freq: str | None = None, level_flags: dict | None = None) -> dict:

    import numpy as np
    import statsmodels.api as sm
    from scipy import stats as sps
    from statsmodels.regression.rolling import RollingOLS
    from statsmodels.stats import diagnostic as dg
    from statsmodels.stats.outliers_influence import variance_inflation_factor
    from statsmodels.stats.stattools import durbin_watson, jarque_bera

    cov = cov if cov in COVS else "nonrobust"
    if method not in METHODS:
        raise ValueError(f"method ∈ {list(METHODS)}")
    yv = np.asarray(y, dtype=float)
    Xr = np.asarray(X, dtype=float)
    if Xr.ndim == 1:
        Xr = Xr[:, None]
    n, m = Xr.shape
    if m != len(names):
        raise ValueError("names e colunas de X divergem / names and X columns differ")
    if not (np.isfinite(yv).all() and np.isfinite(Xr).all()):
        raise ValueError("valores não finitos na amostra alinhada / non-finite values in the aligned sample")
    Xd = sm.add_constant(Xr, prepend=True, has_constant="add") if const else Xr
    pnames = (["const"] if const else []) + list(names)
    k = Xd.shape[1]
    if n - k < 3:
        raise ValueError(f"amostra curta: n = {n} para {k} parâmetros (mínimo: n − k ≥ 3) / sample too short: n = {n} for {k} parameters")
    if np.linalg.matrix_rank(Xd) < k:
        raise ValueError("regressores perfeitamente colineares (ou constantes) / perfectly collinear (or constant) regressors")

    if lags is not None and lags >= n - 1:
        raise ValueError(f"lags deve ser menor que n − 1 = {n - 1} (recebido {lags}) / lags must be below n − 1 = {n - 1} (got {lags})")
    L = lags if lags is not None else int(4 * (n / 100) ** (2 / 9))
    model = sm.OLS(yv, Xd)
    base = model.fit()
    rho = None
    glsar_extra = {}
    if method == "GLSAR":
        gm = sm.GLSAR(yv, Xd, rho=1)
        res = gm.iterative_fit(maxiter=10)
        rho = float(np.atleast_1d(gm.rho)[0])
        diag = sm.OLS(gm.wendog, gm.wexog).fit()   # diagnostics on the whitened regression
        cov_used = "GLSAR"
        r_o = yv - Xd @ np.asarray(res.params)
        sst = float(((yv - yv.mean()) ** 2).sum()) if const else float((yv ** 2).sum())
        glsar_extra = {"r2_original": _n(1 - float((r_o ** 2).sum()) / sst),
                       "resid_sd_original": _n(math.sqrt(float((r_o ** 2).sum()) / (n - k))),
                       "n_used": int(res.nobs), "converged": bool(res.converged), "iterations": int(res.iter)}
    else:
        if cov == "nonrobust":
            res = base
        elif cov == "HAC":
            res = model.fit(cov_type="HAC", cov_kwds={"maxlags": L}, use_t=True)
        else:
            res = model.fit(cov_type=cov, use_t=True)
        diag = base
        cov_used = cov
    ci = np.asarray(res.conf_int(0.05))
    coefs = [{"name": pnames[i], "coef": _n(res.params[i]), "se": _n(res.bse[i]), "t": _n(res.tvalues[i]),
              "p": _n(res.pvalues[i]), "ci_lo": _n(ci[i][0]), "ci_hi": _n(ci[i][1])} for i in range(k)]

    fit = {"n": int(n), "k": int(k), "df_resid": int(res.df_resid), "df_model": int(res.df_model),
           "r2": _n(res.rsquared), "r2_adj": _n(res.rsquared_adj), "r2_uncentered": not const,
           "f": _n(res.fvalue), "f_p": _n(res.f_pvalue), "f_robust": cov_used not in ("nonrobust", "GLSAR"),
           "aic": _n(res.aic), "bic": _n(res.bic), "loglik": _n(res.llf), "resid_sd": _n(math.sqrt(res.scale)),
           "ssr": _n(res.ssr), "n_used": int(n), "whitened": method == "GLSAR"}
    if method == "GLSAR":
        # R², F, SD and SSR above belong to the TRANSFORMED (whitened) model; information criteria are not comparable
        # with OLS, so they are not reported.
        fit |= glsar_extra | {"aic": None, "bic": None, "loglik": None}
    if cov_used in ("nonrobust", "GLSAR") and method == "OLS":
        fit["f_nonrobust"] = fit["f"]
    elif method == "OLS":
        fit["f_nonrobust"] = _n(base.fvalue)
        fit["f_nonrobust_p"] = _n(base.f_pvalue)

    e = np.asarray(diag.resid)
    Xe = np.asarray(diag.model.exog)
    bg_n = bg if bg else default_bg(n, freq)
    bg_n = max(1, min(bg_n, n - k - 1))
    diagnostics = {}
    dw = float(durbin_watson(e))
    diagnostics["dw"] = {"name": "Durbin–Watson", "stat": _n(dw), "rho_hat": _n(1 - dw / 2),
                         "reference_only": True,
                         "reading_pt": "referência (sem p-valor; veja Breusch–Godfrey): ≈ 2 sem autocorrelação de 1ª ordem; < 2 positiva, > 2 negativa (ρ̂ ≈ 1 − DW/2)",
                         "reading_en": "reference only (no p-value; see Breusch–Godfrey): ≈ 2 with no first-order autocorrelation; < 2 positive, > 2 negative (ρ̂ ≈ 1 − DW/2)"}
    try:
        lm, lmp, _f, _fp = dg.acorr_breusch_godfrey(diag, nlags=bg_n)
        diagnostics["bg"] = _test("Breusch–Godfrey", lm, lmp, bg_n, f"sem autocorrelação serial até a defasagem {bg_n}",
                                  f"no serial correlation up to lag {bg_n}", lags=bg_n)
    except Exception as ex:  # noqa: BLE001 - a failed auxiliary test must not sink the fit
        diagnostics["bg"] = {"name": "Breusch–Godfrey", "error": str(ex)}
    try:
        lm, lmp, _f, _fp = dg.het_breuschpagan(e, Xe)
        diagnostics["bp"] = _test("Breusch–Pagan", lm, lmp, int(Xe.shape[1] - 1), "homocedasticidade", "homoskedasticity")
    except Exception as ex:  # noqa: BLE001
        diagnostics["bp"] = {"name": "Breusch–Pagan", "error": str(ex)}
    try:
        if method == "GLSAR":
            raise ValueError("White não é calculado sobre os resíduos transformados do GLSAR (use OLS) / White is not computed on GLSAR's whitened residuals (use OLS)")
        if not const:
            raise ValueError("White precisa de intercepto no modelo / White needs an intercept in the model")
        lm, lmp, _f, _fp = dg.het_white(e, Xe)
        i0, i1 = np.triu_indices(Xe.shape[1])
        rk = int(np.linalg.matrix_rank(Xe[:, i0] * Xe[:, i1]))
        diagnostics["white"] = _test("White", lm, lmp, rk - 1, "homocedasticidade", "homoskedasticity")
    except Exception as ex:  # noqa: BLE001
        diagnostics["white"] = {"name": "White", "error": str(ex)}
    try:
        jb, jbp, sk, ku = jarque_bera(e)
        diagnostics["jb"] = _test("Jarque–Bera", jb, jbp, 2, "resíduos normais", "normal residuals",
                                  skew=_n(sk), kurtosis=_n(ku))
    except Exception as ex:  # noqa: BLE001
        diagnostics["jb"] = {"name": "Jarque–Bera", "error": str(ex)}

    vif = []
    for i, nm in enumerate(pnames):
        if nm == "const" and const:
            continue
        v = 1.0 if (m == 1) else float(variance_inflation_factor(Xd, i))
        vif.append({"name": nm, "vif": _n(v)})
    scaled = Xd / np.linalg.norm(Xd, axis=0)
    cond = {"unscaled": _n(np.linalg.cond(Xd)), "scaled": _n(np.linalg.cond(scaled))}

    ends = slice(-MAX_POINTS, None)
    fitted = np.asarray(res.fittedvalues) if method == "OLS" else Xd @ np.asarray(res.params)
    resid = yv - fitted
    series = {"dates": list(dates)[ends], "y": [_n(v) for v in yv[ends]], "fitted": [_n(v) for v in fitted[ends]],
              "resid": [_n(v) for v in resid[ends]]}

    rolling = None
    if roll:
        if not (k + 5 <= roll <= n):
            raise ValueError(f"roll entre {k + 5} e n = {n} / roll between {k + 5} and n = {n}")
        rr = RollingOLS(yv, Xd, window=int(roll)).fit()
        P, T = np.asarray(rr.params), np.asarray(rr.tvalues)
        ok = ~np.isnan(P).any(axis=1)
        idx = [i for i in range(n) if ok[i]][-MAX_POINTS:]
        rolling = {"window": int(roll), "dates": [dates[i] for i in idx],
                   "series": [{"name": pnames[j], "beta": [_n(P[i, j]) for i in idx], "t": [_n(T[i, j]) for i in idx]}
                              for j in range(k)]}

    warns = []

    def warn(code, level, pt, en):
        warns.append({"code": code, "level": level, "pt": pt, "en": en})

    flags = level_flags or {}
    r2 = res.rsquared if const else None
    xnon = [nm for nm in names if flags.get(nm)]
    if flags.get(y_name) and xnon:
        # heuristic: y and at least one regressor look I(1) (KPSS rejects on their levels) AND the residuals look
        # non-stationary too (KPSS rejects and the ADF does not reject a unit root). Cointegrated levels have
        # stationary residuals and are fine; a stationary y with one I(1) regressor is not flagged.
        rl = [float(v) for v in resid]
        kp, ad = (kpss(rl) if len(rl) >= 12 else None), (adf(rl) if len(rl) >= 12 else None)
        # ADF on residuals needs Engle–Granger (MacKinnon) critical values, not Dickey–Fuller's: 5 % with a constant and
        # N = 1 + regressors variables: N=2 -3.34, 3 -3.74, 4 -4.10, 5 -4.42, 6+ -4.71.
        eg5 = {2: -3.34, 3: -3.74, 4: -4.10, 5: -4.42}.get(len(names) + 1, -4.71)
        if kp and ad and kp.get("stationarity_rejected") and ad["stat"] > eg5:
            warn("spurious_levels", "warn",
                 f"Possível regressão espúria (heurística): {y_name} e {', '.join(xnon)} parecem I(1) em nível (KPSS rejeita) e os resíduos também parecem "
                 "não estacionários (KPSS rejeita, ADF não rejeita raiz unitária com valores críticos de Engle–Granger). R² alto e t enormes podem não indicar relação real; use DIFF/RET ou teste cointegração (PAIR).",
                 f"Possible spurious regression (heuristic): {y_name} and {', '.join(xnon)} look I(1) in levels (KPSS rejects) and the residuals also look "
                 "non-stationary (KPSS rejects, ADF does not reject a unit root at Engle–Granger critical values). A high R² and huge t may not mean a real relation; use DIFF/RET or test cointegration (PAIR).")
            if r2 is not None and r2 > dw:
                warn("granger_newbold", "warn", "R² > Durbin–Watson: a regra de Granger–Newbold também aponta regressão espúria.",
                     "R² > Durbin–Watson: the Granger–Newbold rule of thumb also points to a spurious regression.")
    vmax = max((v["vif"] for v in vif if v["vif"] is not None), default=0)
    if vmax and vmax > 10:
        hi = [v["name"] for v in vif if (v["vif"] or 0) > 10]
        warn("vif_high", "warn", f"VIF > 10 ({', '.join(hi)}): multicolinearidade forte — os coeficientes individuais ficam instáveis e com EP inflado.",
             f"VIF > 10 ({', '.join(hi)}): strong multicollinearity — individual coefficients are unstable with inflated SEs.")
    if cond["scaled"] and cond["scaled"] > 30:
        warn("cond_high", "warn", f"Número de condição (colunas equilibradas) {cond['scaled']:.0f} > 30: matriz de regressores quase singular.",
             f"Condition number (equilibrated columns) {cond['scaled']:.0f} > 30: nearly singular regressor matrix.")
    nonrob = method == "OLS" and cov == "nonrobust"
    bgp = (diagnostics.get("bg") or {}).get("p")
    if bgp is not None and bgp < 0.05 and method == "OLS" and cov != "HAC":
        warn("autocorr_nonrobust", "warn", f"Resíduos autocorrelacionados (Breusch–Godfrey rejeita) com EP {'não robustos' if nonrob else cov}: HC não corrige autocorrelação, então os erros-padrão e testes t/F ficam errados. Use cov=HAC (Newey–West) ou method=GLSAR.",
             f"Autocorrelated residuals (Breusch–Godfrey rejects) with {'non-robust' if nonrob else cov} SEs: HC does not correct autocorrelation, so standard errors and t/F tests are wrong. Use cov=HAC (Newey–West) or method=GLSAR.")
    if cov_used == "HAC" and L > n / 4:
        warn("hac_lags_high", "warn", f"HAC com {L} defasagens (> n/4 = {n / 4:.0f}): o estimador fica instável e subestima a incerteza com poucas observações efetivas.",
             f"HAC with {L} lags (> n/4 = {n / 4:.0f}): the estimator becomes unstable and understates uncertainty with few effective observations.")
    hp = [p for p in ((diagnostics.get("bp") or {}).get("p"), (diagnostics.get("white") or {}).get("p")) if p is not None]
    if hp and min(hp) < 0.05 and nonrob:
        warn("hetero_nonrobust", "warn", "Heterocedasticidade detectada (Breusch–Pagan/White rejeita) com EP não robustos: use cov=HC3 (ou HAC).",
             "Heteroskedasticity detected (Breusch–Pagan/White rejects) with non-robust SEs: use cov=HC3 (or HAC).")
    jbp = (diagnostics.get("jb") or {}).get("p")
    if jbp is not None and jbp < 0.05 and n < 50:
        warn("nonnormal_small", "info", "Resíduos não normais com n < 50: os p-valores t/F (exatos só sob normalidade) são aproximados.",
             "Non-normal residuals with n < 50: the t/F p-values (exact only under normality) are approximate.")
    if n < 30 or n - k < 10:
        warn("small_sample", "info", f"Amostra pequena (n = {n}, gl = {n - k}): inferência frágil; erros robustos (HC/HAC) são assintóticos.",
             f"Small sample (n = {n}, df = {n - k}): fragile inference; robust errors (HC/HAC) are asymptotic.")
    if method == "GLSAR":
        warn("glsar_cov", "info", f"GLSAR: ρ̂ = {rho:.3f}; a covariância é a de GLS (cov ignorado) e os diagnósticos usam resíduos transformados.",
             f"GLSAR: ρ̂ = {rho:.3f}; the covariance is the GLS one (cov ignored) and diagnostics use whitened residuals.")
    if not const:
        warn("no_const", "info", "Sem intercepto: o R² é não centrado (não comparável ao R² com constante).",
             "No intercept: R² is uncentred (not comparable with an R² with a constant).")
    _ = sps  # scipy is loaded so a missing wheel fails here, not inside statsmodels
    return {"y": y_name, "regressors": list(names), "const": bool(const), "method": method, "cov": cov_used,
            "lags": L if cov_used == "HAC" else None, "rho": _n(rho) if rho is not None else None,
            "fit": fit, "coefs": coefs, "diagnostics": diagnostics, "vif": vif, "cond": cond,
            "series": series, "rolling": rolling, "warnings": warns}


# ---------------------------------------------------------------- HTTP

def _int(q, key, lo, hi) -> int | None:
    v = (q.get(key) or "").strip()
    if not v:
        return None
    if not v.isdigit() or not lo <= int(v) <= hi:
        raise ValueError(f"{key} entre {lo} e {hi} / {key} between {lo} and {hi}")
    return int(v)


def h_reg(q):
    packs.require("analysis")
    y_tok = urllib.parse.unquote(q.get("y") or "").strip()
    x_toks = _split_top(urllib.parse.unquote(q.get("x") or ""))
    if not y_tok or not x_toks:
        raise ValueError("informe y e x: /api/reg?y=SGS:433&x=SGS:4390,PETR4 / give y and x")
    if len(x_toks) > 8:
        raise ValueError("no máximo 8 regressores / at most 8 regressors")
    years = _int(q, "years", 1, 40)
    freq = (q.get("freq") or "").upper() or None
    if freq and freq not in FREQS:
        raise ValueError(f"freq ∈ {list(FREQS)}")
    cov = (q.get("cov") or "nonrobust")
    cov = "nonrobust" if cov.lower() == "nonrobust" else cov.upper()
    if cov not in COVS:
        raise ValueError(f"cov ∈ {list(COVS)}")
    method = (q.get("method") or "OLS").upper()
    method = "GLSAR" if method in ("GLS-AR1", "GLSAR", "GLS") else method
    if method not in METHODS:
        raise ValueError(f"method ∈ {list(METHODS)}")
    const = (q.get("const") or "1").lower() not in ("0", "false", "no")
    lags = _int(q, "lags", 0, 100)
    roll = _int(q, "roll", 5, 100000)
    bg = _int(q, "bg", 1, 100)
    toks = [y_tok] + x_toks
    trs = [t.strip().upper() for t in (q.get("tr") or "").split(",") if t.strip()]
    if any(t not in TRS for t in trs):
        raise ValueError(f"tr ∈ {list(TRS)}")
    if len(trs) not in (0, 1, len(toks)):
        raise ValueError("tr: um valor para todas as variáveis ou um por variável (y primeiro) / tr: one value or one per variable (y first)")

    loaded, ser, trl, partial = [], [], [], []
    for i, tok in enumerate(toks):
        src = _load(tok, years)
        loaded.append(src)
        trl.append(("RET" if (trs[0] if len(trs) == 1 else trs[i]) == "LOGRET" else (trs[0] if len(trs) == 1 else trs[i]))
                   if trs else ("RET" if src["kind"] == "security" else "LEVEL"))
        name = src["id"] if src["kind"] != "expr" else src["label"]
        ds, vs, ndup = dedupe(src["dates"], src["values"])
        keys, ds, vs = resample_last(ds, vs, freq)
        if drop_partial(keys, ds, vs, freq):
            partial.append(name)
        ser.append({"name": name, "keys": keys, "dates": ds, "values": vs, "duplicates": ndup})
    al = align(ser)
    if len(al["keys"]) < len(toks) + 4:
        raise ValueError(f"só {len(al['keys'])} datas em comum após o alinhamento; tente freq=M (ou W) para séries de frequências diferentes / "
                         f"only {len(al['keys'])} common dates after alignment; try freq=M (or W) for series of different frequencies")
    dates, cols, span = transform_joined(al["keys"], al["dates"], al["cols"], trl, freq)
    n = len(dates)
    if n < len(toks) + 3:
        raise ValueError(f"só {n} observações após alinhar e transformar / only {n} observations after aligning and transforming")
    names = [s["name"] for s in ser]
    flags = {}
    for nm, col, tr in zip(names, cols, trl):
        if tr == "LEVEL":
            kp = kpss(col) if len(col) >= 8 else None
            flags[nm] = bool(kp and kp.get("stationarity_rejected"))
    out = analyze(dates, cols[0], list(zip(*cols[1:])), names[1:], y_name=names[0], const=const, cov=cov,
                  lags=lags, method=method, roll=roll, bg=bg, freq=freq or _freq_of(dates), level_flags=flags)
    rep = al["align"]
    rep["joined"] = rep["n"]
    rep["n"] = n
    rep["first"], rep["last"] = dates[0], dates[-1]
    rep["span_dropped"] = span
    rep["duplicates"] = [{"name": s["name"], "rows": s["duplicates"]} for s in ser]
    rep["partial_period"] = partial
    if any(s["dropped"] for s in rep["series"]):
        d = "; ".join(f"{s['name']}: {s['dropped']}" for s in rep["series"] if s["dropped"])
        out["warnings"].append({"code": "dropped_rows", "level": "info",
                                "pt": f"Linhas descartadas no alinhamento por data (junção interna dos níveis): {d}.",
                                "en": f"Rows dropped by the date alignment (inner join of the levels): {d}."})
    if span:
        out["warnings"].append({"code": "span_dropped", "level": "info",
                                "pt": f"{span} linha(s) descartada(s) por diferença que atravessaria um período ausente (freq={freq}).",
                                "en": f"{span} row(s) dropped because a difference would span a missing period (freq={freq})."})
    dups = [s for s in ser if s["duplicates"]]
    if dups:
        d = "; ".join(f"{s['name']}: {s['duplicates']}" for s in dups)
        out["warnings"].append({"code": "duplicates", "level": "info",
                                "pt": f"Datas duplicadas (mantida a última observação): {d}.",
                                "en": f"Duplicate dates (the last observation was kept): {d}."})
    if partial:
        out["warnings"].append({"code": "partial_period", "level": "info",
                                "pt": f"O período corrente ({'semana' if freq == 'W' else 'mês'} em andamento) foi descartado em: {', '.join(partial)}.",
                                "en": f"The current (still open) {'week' if freq == 'W' else 'month'} was dropped in: {', '.join(partial)}."})
    out["inputs"] = [{"name": s["name"], "tr": tr, "label": src["label"], "kind": src["kind"], "unit": src.get("unit") or "",
                      "source": src.get("source"), "stale": bool(src.get("stale")),
                      "level_nonstationary": flags.get(s["name"]) if tr == "LEVEL" else None}
                     for s, tr, src in zip(ser, trl, loaded)]
    out["align"] = rep
    out["freq"] = freq
    return out


def _freq_of(dates: list[str]) -> str | None:
    if len(dates) < 3:
        return None
    from .memorystats import detect_freq
    f = detect_freq(dates)
    return f if f in ("D", "W", "M", "Q") else None


ROUTES_GET = [(r"^/api/reg$", h_reg)]
