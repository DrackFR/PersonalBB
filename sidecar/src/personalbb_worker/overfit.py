"""Back-test validation statistics: how likely a back-test result is luck once the number of trials is counted.

Pure functions over per-period returns (stdlib only: ``statistics.NormalDist``, ``math``, ``itertools``) plus one
route, ``POST /api/overfit``, that computes on the numbers the caller sends and stores nothing. ``moments`` and
``pbo_cscv`` run in Rust when the extension is built (native.py; sidecar/native/src/overfit.rs), bit-identical to the
``_py`` reference functions here, which answer whenever the kernel declines (returns None).

Units. Every formula uses the **per-period** (non-annualised) Sharpe ratio SR = mean / sd of the per-period returns
(sample sd, ddof = 1) and the number of observations T. Annualised figures (× √periods_per_year) are for display only
and carry an ``_ann`` suffix. The returns should be excess returns (over the risk-free rate or a benchmark) when the
question is "is the Sharpe above zero".

References
- Bailey, D. H. & López de Prado, M. (2012). "The Sharpe ratio efficient frontier". Journal of Risk 15(2): PSR and
  the minimum track-record length.
- Bailey, D. H. & López de Prado, M. (2014). "The deflated Sharpe ratio: correcting for selection bias, backtest
  overfitting and non-normality". Journal of Portfolio Management 40(5): DSR and the expected maximum Sharpe.
- Bailey, D. H., Borwein, J., López de Prado, M. & Zhu, Q. J. (2017). "The probability of backtest overfitting".
  Journal of Computational Finance 20(4): PBO by combinatorially symmetric cross-validation (CSCV).
- López de Prado, M. & Bailey, D. H. (2018). "The false strategy theorem" (expected maximum Sharpe under the null).
"""

from __future__ import annotations

import itertools
import math
import random
from statistics import NormalDist

from . import native

N01 = NormalDist()
EULER_GAMMA = 0.5772156649015329          # Euler–Mascheroni constant

MIN_OBS = 3                               # skewness needs 3 points; the route asks for MIN_OBS_ROUTE
MIN_OBS_ROUTE = 30
PBO_MAX_COMBINATIONS = 5000               # C(S, S/2) above this is sampled (seeded) down to this many
PBO_SEED = 20260917
PBO_WORK = 2_000_000                      # splits × columns × blocks one request may cost (pure-Python sums)
PBO_MIN_ROWS_PER_BLOCK = 4

# route caps (the body is also bounded by app.UPLOAD_MAX_BYTES)
MAX_RETURNS = 20_000
MAX_TRIAL_SHARPES = 10_000
MAX_TRIALS = 1_000_000
MAX_MATRIX_ROWS = 20_000
MAX_MATRIX_COLS = 200
MAX_MATRIX_CELLS = 1_000_000

# Conventions, not laws: stated in the payload and in the UI.
THRESHOLDS = {
    "psr": {"pass": 0.95, "weak": 0.5, "rule": "≥ 0.95 pass · 0.5–0.95 weak · < 0.5 fail"},
    "dsr": {"pass": 0.95, "weak": 0.5, "rule": "≥ 0.95 pass · 0.5–0.95 weak · < 0.5 fail"},
    "pbo": {"pass": 0.2, "weak": 0.5, "rule": "≤ 0.2 pass · 0.2–0.5 weak · > 0.5 fail"},
    "min_track_record": {"rule": "actual length ≥ MinTRL pass · otherwise fail"},
}


# ---------------------------------------------------------------- input hygiene

def clean_series(xs, name: str = "returns", min_obs: int = MIN_OBS) -> list[float]:
    """The list as floats; ValueError on a non-list, a None / NaN / ±inf / non-number entry or fewer than min_obs."""
    if not isinstance(xs, (list, tuple)):
        raise ValueError(f"{name}: expected a list of numbers")
    out, bad = [], []
    for i, x in enumerate(xs):
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
            bad.append(i)
        else:
            out.append(float(x))
    if bad:
        raise ValueError(f"{name}: {len(bad)} value(s) are not finite numbers (first at index {bad[0]})")
    if len(out) < min_obs:
        raise ValueError(f"{name}: {len(out)} observations, at least {min_obs} needed")
    return out


def moments(returns) -> dict:
    """Sample statistics of per-period returns: n, mean, sd (ddof = 1), per-period Sharpe sr = mean / sd, skewness
    γ3 = m3 / m2^{3/2} and (non-excess) kurtosis γ4 = m4 / m2² from the central moments m_k = Σ(x − x̄)^k / n, as in
    Bailey & López de Prado (2012). ValueError on zero variance."""
    nat = native.module()
    if nat is not None:
        out = nat.overfit_moments(returns)
        if out is not None:
            return out
    return _moments_py(returns)


def _moments_py(returns) -> dict:
    """Reference implementation of the Rust twin (native/src/overfit.rs, moments_core) that moments runs when the
    extension is built (native.py) and the input is in its domain (the kernel returns None otherwise, and this code
    answers or raises). Change both together; test_native_overfit checks that they agree exactly."""
    r = clean_series(returns)
    n = len(r)
    mu = math.fsum(r) / n
    d = [x - mu for x in r]
    m2 = math.fsum(x * x for x in d) / n
    if m2 <= 0 or math.sqrt(m2) <= 1e-15 * max(1.0, abs(mu)):
        raise ValueError("returns: zero variance — the Sharpe ratio is undefined")
    m3 = math.fsum(x ** 3 for x in d) / n
    m4 = math.fsum(x ** 4 for x in d) / n
    sd = math.sqrt(m2 * n / (n - 1))
    return {"n": n, "mean": mu, "sd": sd, "sr": mu / sd, "skew": m3 / m2 ** 1.5, "kurtosis": m4 / m2 ** 2}


# ---------------------------------------------------------------- PSR, MinTRL

def _sr_var_term(sr: float, skew: float, kurt: float) -> float:
    """1 − γ3·SR + (γ4 − 1)/4 · SR²: (T − 1) × the asymptotic variance of the Sharpe estimator (Mertens 2002, as used
    by Bailey & López de Prado 2012). ValueError when it is not positive (extreme skew with a large SR)."""
    v = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if not v > 0:
        raise ValueError(f"the Sharpe variance term 1 − γ3·SR + (γ4−1)/4·SR² = {v:.4g} is not positive "
                         f"(skew {skew:.3g}, kurtosis {kurt:.3g}): PSR undefined for this sample")
    return v


def psr_from_stats(sr: float, n: int, skew: float, kurt: float, sr_benchmark: float = 0.0) -> float:
    """PSR(SR*) = Φ( (SR − SR*) · √(T − 1) / √(1 − γ3·SR + (γ4 − 1)/4 · SR²) ) — Bailey & López de Prado (2012),
    eq. for the probabilistic Sharpe ratio. sr and sr_benchmark per period; kurt non-excess (normal = 3)."""
    if n < 2:
        raise ValueError("PSR needs at least 2 observations")
    z = (sr - sr_benchmark) * math.sqrt(n - 1) / math.sqrt(_sr_var_term(sr, skew, kurt))
    return N01.cdf(z)


def psr(returns, sr_benchmark: float = 0.0, periods_per_year: float | None = None) -> dict:
    """Probabilistic Sharpe ratio (Bailey & López de Prado 2012): the probability that the true per-period Sharpe
    exceeds sr_benchmark, given the sample Sharpe, its length T, skewness γ3 and kurtosis γ4:

        PSR(SR*) = Φ( (SR̂ − SR*) √(T − 1) / √(1 − γ3 SR̂ + (γ4 − 1)/4 SR̂²) )

    sr_benchmark is PER PERIOD (divide an annual benchmark by √periods_per_year). periods_per_year only adds the
    annualised Sharpe for display. Returns {value, z, sr, sr_ann, n, skew, kurtosis, sr_benchmark}."""
    m = moments(returns)
    v = _sr_var_term(m["sr"], m["skew"], m["kurtosis"])
    z = (m["sr"] - sr_benchmark) * math.sqrt(m["n"] - 1) / math.sqrt(v)
    out = {"value": N01.cdf(z), "z": z, "sr": m["sr"], "n": m["n"], "skew": m["skew"], "kurtosis": m["kurtosis"],
           "sr_benchmark": sr_benchmark}
    if periods_per_year:
        out["sr_ann"] = m["sr"] * math.sqrt(periods_per_year)
        out["sr_benchmark_ann"] = sr_benchmark * math.sqrt(periods_per_year)
    return out


def min_track_record(returns, sr_benchmark: float = 0.0, confidence: float = 0.95,
                     periods_per_year: float | None = None) -> dict:
    """Minimum track-record length (Bailey & López de Prado 2012): the number of observations needed for
    PSR(SR*) ≥ confidence, at the sample's SR̂, γ3 and γ4:

        MinTRL = 1 + (1 − γ3 SR̂ + (γ4 − 1)/4 SR̂²) · ( Φ⁻¹(confidence) / (SR̂ − SR*) )²

    In periods (and years when periods_per_year is given). value None + reason when SR̂ ≤ SR* (no length is enough)."""
    if not 0.5 < confidence < 1:
        raise ValueError("confidence must be in (0.5, 1)")
    m = moments(returns)
    out = {"n": m["n"], "confidence": confidence, "sr": m["sr"], "sr_benchmark": sr_benchmark}
    if m["sr"] <= sr_benchmark:
        return out | {"value": None, "years": None,
                      "reason": "sample Sharpe ≤ benchmark: no track record is long enough"}
    v = _sr_var_term(m["sr"], m["skew"], m["kurtosis"])
    val = 1.0 + v * (N01.inv_cdf(confidence) / (m["sr"] - sr_benchmark)) ** 2
    return out | {"value": val, "years": val / periods_per_year if periods_per_year else None}


# ---------------------------------------------------------------- expected max Sharpe, DSR

def expected_max_sharpe(n_trials: int, var_trial_sharpes: float) -> float:
    """Expected maximum of n_trials Sharpe estimates whose true value is zero (the False Strategy theorem; Bailey &
    López de Prado 2014, eq. for SR₀):

        E[max SR] ≈ √V · ( (1 − γ) Φ⁻¹(1 − 1/N) + γ Φ⁻¹(1 − 1/(N e)) ),   γ = Euler–Mascheroni

    V = variance of the trials' Sharpe ratios, in the same (per-period) units as the result. N = 1 → 0 (no selection)."""
    if isinstance(n_trials, bool) or not isinstance(n_trials, int) or n_trials < 1:
        raise ValueError("n_trials must be an integer ≥ 1")
    if not (isinstance(var_trial_sharpes, (int, float)) and math.isfinite(var_trial_sharpes) and var_trial_sharpes >= 0):
        raise ValueError("var_trial_sharpes must be a finite number ≥ 0")
    if n_trials == 1:
        return 0.0
    n = float(n_trials)
    return math.sqrt(var_trial_sharpes) * ((1 - EULER_GAMMA) * N01.inv_cdf(1 - 1 / n)
                                           + EULER_GAMMA * N01.inv_cdf(1 - 1 / (n * math.e)))


def deflated_sharpe(returns, n_trials: int, var_trial_sharpes: float | None = None,
                    periods_per_year: float | None = None) -> dict:
    """Deflated Sharpe ratio (Bailey & López de Prado 2014): PSR against the expected maximum Sharpe of n_trials
    zero-skill trials, DSR = PSR(SR₀) with SR₀ = expected_max_sharpe(N, V).

    var_trial_sharpes is the variance of the PER-PERIOD Sharpe ratios of all trials. When it is unknown (None), V is
    taken as the null sampling variance of a per-period Sharpe estimate, 1 / (T − 1), i.e. N independent zero-skill
    trials of this length — stated in ``var_source``. Correlated trials (a parameter grid) make the effective N smaller
    than N, so this choice is conservative in N but not in V."""
    m = moments(returns)
    if var_trial_sharpes is None:
        var, source = 1.0 / (m["n"] - 1), "null_sampling"
    else:
        var, source = float(var_trial_sharpes), "trial_sharpes"
    sr0 = expected_max_sharpe(n_trials, var)
    p = psr(returns, sr0, periods_per_year)
    return p | {"n_trials": n_trials, "var_trial_sharpes": var, "var_source": source, "expected_max_sr": sr0}


# ---------------------------------------------------------------- PBO (CSCV)

def _sharpe(s1: float, s2: float, n: int) -> tuple[float, bool]:
    """Per-period Sharpe from the sum s1 and the sum of squares s2 of n returns, and whether it was degenerate (zero
    variance → 0 if the mean is 0, else ±1e9; counted in the payload, never silent)."""
    mu = s1 / n
    var = (s2 - n * mu * mu) / (n - 1)
    if var > 1e-30 * max(1.0, s2 / n):
        return mu / math.sqrt(var), False
    return (0.0 if mu == 0 else math.copysign(1e9, mu)), True


def _avg_rank(values: list[float], j: int) -> float:
    """1-based ascending rank of values[j] with ties averaged."""
    x = values[j]
    below = sum(1 for v in values if v < x)
    equal = sum(1 for v in values if v == x)
    return below + (equal + 1) / 2


def pbo_cscv(matrix, n_blocks: int = 16, max_combinations: int = PBO_MAX_COMBINATIONS, seed: int = PBO_SEED) -> dict:
    """Probability of backtest overfitting by combinatorially symmetric cross-validation (Bailey, Borwein, López de
    Prado & Zhu 2017). matrix: T rows (periods) × N columns (configurations) of per-period returns.

    1. Split the rows into S = n_blocks contiguous blocks of equal size (the T mod S last rows are dropped).
    2. For each of the C(S, S/2) ways to pick S/2 blocks as in-sample (IS; the rest is out-of-sample, OOS): the
       configuration n* with the best IS Sharpe; its relative OOS rank ω = rank / (N + 1) (ascending, ties averaged);
       the logit λ = ln(ω / (1 − ω)).
    3. PBO = share of λ ≤ 0 (the IS winner ranks at or below the OOS median).
    Also the performance degradation: OLS slope and intercept of OOS Sharpe(n*) on IS Sharpe(n*) across splits
    (a negative slope = IS excellence does not carry over), and P(OOS Sharpe(n*) < 0).

    More than max_combinations splits → a seeded uniform sample of that many (``sampled`` true). Sharpe per period."""
    nat = native.module()
    if nat is not None:
        out = nat.overfit_pbo_cscv(matrix, n_blocks, max_combinations, seed, PBO_WORK, PBO_MIN_ROWS_PER_BLOCK)
        if out is not None:
            return out
    return _pbo_cscv_py(matrix, n_blocks, max_combinations, seed)


def _pbo_cscv_py(matrix, n_blocks: int = 16, max_combinations: int = PBO_MAX_COMBINATIONS, seed: int = PBO_SEED) -> dict:
    """Reference implementation of the Rust twin (native/src/overfit.rs, pbo_core; the split sample through pyrand.rs
    sample_range = random.Random(seed).sample) that pbo_cscv runs when the extension is built (native.py) and the input
    is in its domain (the kernel returns None otherwise, and this code answers or raises). Change both together;
    test_native_overfit checks that they agree exactly."""
    if not isinstance(matrix, (list, tuple)) or not matrix:
        raise ValueError("matrix: expected a non-empty list of rows")
    if isinstance(n_blocks, bool) or not isinstance(n_blocks, int) or n_blocks < 2 or n_blocks % 2 or n_blocks > 32:
        raise ValueError("n_blocks must be an even integer between 2 and 32")
    if max_combinations < 2:
        raise ValueError("max_combinations must be ≥ 2")
    rows = []
    width = None
    for i, row in enumerate(matrix):
        r = clean_series(row, f"matrix row {i}", 1)
        if width is None:
            width = len(r)
        elif len(r) != width:
            raise ValueError(f"matrix row {i}: {len(r)} columns, row 0 has {width}")
        rows.append(r)
    t, n = len(rows), width
    if n < 2:
        raise ValueError("matrix: at least 2 configurations (columns) needed")
    per = t // n_blocks
    if per < PBO_MIN_ROWS_PER_BLOCK:
        raise ValueError(f"matrix: {t} rows for {n_blocks} blocks; at least {PBO_MIN_ROWS_PER_BLOCK * n_blocks} rows "
                         f"needed ({PBO_MIN_ROWS_PER_BLOCK} per block) — send more periods or fewer blocks")
    for j in range(n):
        col = [rows[i][j] for i in range(t)]
        if max(col) == min(col):
            raise ValueError(f"matrix column {j}: constant returns — its Sharpe ratio is undefined")
    used = per * n_blocks
    # per block and column: sum and sum of squares (each split's Sharpe then costs O(S × N), not O(T × N))
    bs1 = [[math.fsum(rows[i][j] for i in range(b * per, (b + 1) * per)) for j in range(n)] for b in range(n_blocks)]
    bs2 = [[math.fsum(rows[i][j] ** 2 for i in range(b * per, (b + 1) * per)) for j in range(n)] for b in range(n_blocks)]
    half = per * n_blocks // 2
    total = math.comb(n_blocks, n_blocks // 2)
    max_combinations = min(max_combinations, max(200, PBO_WORK // (n * n_blocks)))   # bound one request's CPU
    if total > max_combinations:
        rnd = random.Random(seed)
        seen: set[tuple] = set()
        while len(seen) < max_combinations:
            seen.add(tuple(sorted(rnd.sample(range(n_blocks), n_blocks // 2))))
        combos = sorted(seen)
    else:
        combos = list(itertools.combinations(range(n_blocks), n_blocks // 2))
    logits, is_best, oos_best, degenerate = [], [], [], 0
    for c in combos:
        cs = set(c)
        oc = [b for b in range(n_blocks) if b not in cs]
        is_sr, oos_sr = [], []
        for j in range(n):
            a, da = _sharpe(sum(bs1[b][j] for b in c), sum(bs2[b][j] for b in c), half)
            b, db = _sharpe(sum(bs1[b][j] for b in oc), sum(bs2[b][j] for b in oc), half)
            degenerate += da + db
            is_sr.append(a)
            oos_sr.append(b)
        best = max(range(n), key=lambda j: is_sr[j])
        w = _avg_rank(oos_sr, best) / (n + 1)
        logits.append(math.log(w / (1 - w)))
        is_best.append(is_sr[best])
        oos_best.append(oos_sr[best])
    k = len(logits)
    mx, my = math.fsum(is_best) / k, math.fsum(oos_best) / k
    sxx = math.fsum((x - mx) ** 2 for x in is_best)
    slope = (math.fsum((x - mx) * (y - my) for x, y in zip(is_best, oos_best)) / sxx) if sxx > 0 else None
    return {
        "value": sum(1 for x in logits if x <= 0) / k,
        "n_configs": n, "n_rows": t, "rows_used": used, "n_blocks": n_blocks, "rows_per_block": per,
        "combinations_total": total, "combinations_used": k, "sampled": total > k, "seed": seed if total > k else None,
        "logit_mean": math.fsum(logits) / k, "logit_median": sorted(logits)[k // 2] if k % 2 else
        (sorted(logits)[k // 2 - 1] + sorted(logits)[k // 2]) / 2,
        "degradation_slope": slope, "degradation_intercept": (my - slope * mx) if slope is not None else None,
        "prob_oos_loss": sum(1 for y in oos_best if y < 0) / k,
        "is_sr_mean": mx, "oos_sr_mean": my, "degenerate_blocks": degenerate,
    }


# ---------------------------------------------------------------- route

def _verdict(kind: str, x: float | None) -> str | None:
    if x is None:
        return None
    th = THRESHOLDS[kind]
    if kind == "pbo":
        return "pass" if x <= th["pass"] else "weak" if x <= th["weak"] else "fail"
    return "pass" if x >= th["pass"] else "weak" if x >= th["weak"] else "fail"


def _f(x: float, d: int = 2, lang: str = "en") -> str:
    s = f"{x:,.{d}f}"
    return s.replace(",", "\0").replace(".", ",").replace("\0", ".") if lang == "pt" else s


def _pc(x: float, lang: str = "en") -> str:
    return f"{_f(100 * x, 0, lang)}%"


def _num_field(body: dict, key: str, lo: float, hi: float, default=None, integer: bool = False):
    v = body.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{key}: expected a finite number")
    if integer and v != int(v):
        raise ValueError(f"{key}: expected an integer")
    if not lo <= v <= hi:
        raise ValueError(f"{key}: must be between {lo:g} and {hi:g}")
    return int(v) if integer else float(v)


def _missing(reason_pt: str, reason_en: str) -> dict:
    return {"value": None, "verdict": None, "reason": {"pt": reason_pt, "en": reason_en}}


def analyse(body: dict) -> dict:
    """Everything the inputs allow (see h_overfit). Each statistic: {value, verdict, inputs, reading {pt, en}} or
    {value: None, reason {pt, en}}. Raises ValueError on a malformed or oversized body."""
    if not isinstance(body, dict):
        raise ValueError("body: expected a JSON object")
    ppy = _num_field(body, "periods_per_year", 1, 366, 252)
    raw = body.get("returns")
    if not isinstance(raw, list):
        raise ValueError("returns: expected a list of per-period returns")
    if len(raw) > MAX_RETURNS:
        raise ValueError(f"returns: {len(raw)} values, at most {MAX_RETURNS}")
    returns = clean_series(raw, "returns", MIN_OBS_ROUTE)
    bench_ann = _num_field(body, "benchmark_sr", -10, 10, 0.0)
    bench = bench_ann / math.sqrt(ppy)
    n_trials = _num_field(body, "n_trials", 1, MAX_TRIALS, None, integer=True)
    conf = _num_field(body, "confidence", 0.51, 0.999, 0.95)
    trial = body.get("trial_sharpes")
    if trial is not None:
        if not isinstance(trial, list) or len(trial) > MAX_TRIAL_SHARPES:
            raise ValueError(f"trial_sharpes: expected a list of at most {MAX_TRIAL_SHARPES} annualised Sharpe ratios")
        trial = [x / math.sqrt(ppy) for x in clean_series(trial, "trial_sharpes", 2)]
    matrix = body.get("matrix")
    if matrix is not None:
        if not isinstance(matrix, list) or len(matrix) > MAX_MATRIX_ROWS:
            raise ValueError(f"matrix: expected a list of at most {MAX_MATRIX_ROWS} rows")
        cols = max((len(r) for r in matrix if isinstance(r, list)), default=0)
        if cols > MAX_MATRIX_COLS or len(matrix) * cols > MAX_MATRIX_CELLS:
            raise ValueError(f"matrix: at most {MAX_MATRIX_COLS} columns and {MAX_MATRIX_CELLS} cells")
    n_blocks = _num_field(body, "n_blocks", 2, 32, 16, integer=True)

    rt = math.sqrt(ppy)
    m = moments(returns)
    out: dict = {
        "units": {
            "pt": f"Fórmulas com o Sharpe por período (média ÷ desvio dos retornos de cada período); os campos *_ann são "
                  f"× √{_f(ppy, 0, 'pt')} (anualizados) só para exibição. benchmark_sr e trial_sharpes chegam anualizados.",
            "en": f"Formulas use the per-period Sharpe (mean ÷ sd of the per-period returns); *_ann fields are "
                  f"× √{_f(ppy, 0)} (annualised) for display only. benchmark_sr and trial_sharpes arrive annualised.",
        },
        "periods_per_year": ppy, "n_obs": m["n"],
        "sample": m | {"sr_ann": m["sr"] * rt, "excess_kurtosis": m["kurtosis"] - 3},
        "thresholds": THRESHOLDS,
        "references": [
            "Bailey & López de Prado (2012), The Sharpe ratio efficient frontier, J. Risk 15(2) — PSR, MinTRL",
            "Bailey & López de Prado (2014), The deflated Sharpe ratio, J. Portfolio Management 40(5) — DSR, E[max SR]",
            "Bailey, Borwein, López de Prado & Zhu (2017), The probability of backtest overfitting, J. Comp. Finance 20(4) — PBO/CSCV",
        ],
        "stored": False,
    }
    years = m["n"] / ppy

    # PSR
    try:
        p = psr(returns, bench, ppy)
        miss = 1 - p["value"]
        out["psr"] = {"value": p["value"], "z": p["z"], "verdict": _verdict("psr", p["value"]),
                      "inputs": {"n": m["n"], "sr": m["sr"], "sr_ann": p["sr_ann"], "skew": m["skew"],
                                 "kurtosis": m["kurtosis"], "benchmark_sr": bench, "benchmark_sr_ann": bench_ann},
                      "reading": {
                          "pt": f"PSR {_f(p['value'], 2, 'pt')}: {_pc(p['value'], 'pt')} de probabilidade de o Sharpe "
                                f"verdadeiro superar {_f(bench_ann, 2, 'pt')} (Sharpe anual medido {_f(p['sr_ann'], 2, 'pt')}, "
                                f"{_f(m['n'], 0, 'pt')} períodos, assimetria {_f(m['skew'], 2, 'pt')}, curtose {_f(m['kurtosis'], 1, 'pt')}); "
                                f"{_pc(miss, 'pt')} de não superar.",
                          "en": f"PSR {_f(p['value'])}: {_pc(p['value'])} probability that the true Sharpe exceeds "
                                f"{_f(bench_ann)} (measured annual Sharpe {_f(p['sr_ann'])}, {_f(m['n'], 0)} periods, "
                                f"skew {_f(m['skew'])}, kurtosis {_f(m['kurtosis'], 1)}); {_pc(miss)} that it does not."}}
    except ValueError as e:
        out["psr"] = _missing(str(e), str(e))

    # MinTRL
    try:
        mt = min_track_record(returns, bench, conf, ppy)
        if mt["value"] is None:
            out["min_track_record"] = _missing(
                f"Sharpe da amostra ≤ referência ({_f(bench_ann, 2, 'pt')} a.a.): nenhum histórico é longo o bastante.",
                f"Sample Sharpe ≤ benchmark ({_f(bench_ann)} p.a.): no track record is long enough.") | {"verdict": "fail"}
        else:
            ok = m["n"] >= mt["value"]
            out["min_track_record"] = {
                "value": mt["value"], "years": mt["years"], "actual": m["n"], "actual_years": years, "confidence": conf,
                "verdict": "pass" if ok else "fail",
                "inputs": {"sr": m["sr"], "skew": m["skew"], "kurtosis": m["kurtosis"], "benchmark_sr": bench},
                "reading": {
                    "pt": f"Histórico mínimo: {_f(math.ceil(mt['value']), 0, 'pt')} períodos (≈ {_f(mt['years'], 1, 'pt')} anos) "
                          f"para {_pc(conf, 'pt')} de confiança de Sharpe > {_f(bench_ann, 2, 'pt')}; a amostra tem "
                          f"{_f(m['n'], 0, 'pt')} (≈ {_f(years, 1, 'pt')} anos){'' if ok else ' — curta demais'}.",
                    "en": f"Minimum track record: {_f(math.ceil(mt['value']), 0)} periods (≈ {_f(mt['years'], 1)} years) "
                          f"for {_pc(conf)} confidence that Sharpe > {_f(bench_ann)}; the sample has {_f(m['n'], 0)} "
                          f"(≈ {_f(years, 1)} years){'' if ok else ' — too short'}."}}
    except ValueError as e:
        out["min_track_record"] = _missing(str(e), str(e))

    # expected max Sharpe and DSR
    if n_trials is None and trial is not None:
        n_trials = len(trial)
    if n_trials is None:
        out["expected_max_sharpe"] = _missing("Informe n_trials (quantas configurações foram testadas).",
                                              "Send n_trials (how many configurations were tried).")
        out["dsr"] = dict(out["expected_max_sharpe"])
    else:
        if trial is not None:
            mu_t = math.fsum(trial) / len(trial)
            var = math.fsum((x - mu_t) ** 2 for x in trial) / (len(trial) - 1)
            source = "trial_sharpes"
        else:
            var, source = 1.0 / (m["n"] - 1), "null_sampling"
        src_txt = {"trial_sharpes": (f"variância dos {len(trial or [])} Sharpes das tentativas",
                                     f"variance of the {len(trial or [])} trial Sharpes"),
                   "null_sampling": ("variância suposta = 1/(T−1), a de um Sharpe sem habilidade nesta amostra "
                                     "(Sharpes das tentativas não enviados)",
                                     "variance assumed = 1/(T−1), that of a zero-skill Sharpe on this sample "
                                     "(trial Sharpes not sent)")}[source]
        sr0 = expected_max_sharpe(n_trials, var)
        out["expected_max_sharpe"] = {
            "value": sr0, "value_ann": sr0 * rt, "n_trials": n_trials, "var_trial_sharpes": var, "var_source": source,
            "verdict": None, "inputs": {"n_trials": n_trials, "var_trial_sharpes": var, "var_source": source},
            "reading": {
                "pt": f"O melhor de {_f(n_trials, 0, 'pt')} tentativas sem habilidade mostraria Sharpe anual ≈ "
                      f"{_f(sr0 * rt, 2, 'pt')} só por sorte ({src_txt[0]}).",
                "en": f"The best of {_f(n_trials, 0)} zero-skill trials would show an annual Sharpe ≈ {_f(sr0 * rt)} "
                      f"by luck alone ({src_txt[1]})."}}
        try:
            p = psr(returns, sr0, ppy)
            out["dsr"] = {
                "value": p["value"], "z": p["z"], "verdict": _verdict("dsr", p["value"]),
                "inputs": {"n_trials": n_trials, "expected_max_sr": sr0, "expected_max_sr_ann": sr0 * rt,
                           "var_trial_sharpes": var, "var_source": source, "sr": m["sr"], "sr_ann": m["sr"] * rt, "n": m["n"]},
                "reading": {
                    "pt": f"DSR {_f(p['value'], 2, 'pt')}: depois de {_f(n_trials, 0, 'pt')} tentativa(s), "
                          f"{_pc(1 - p['value'], 'pt')} de chance de o Sharpe verdadeiro não superar o "
                          f"{_f(sr0 * rt, 2, 'pt')} anual que a sorte sozinha daria ao melhor delas "
                          f"(Sharpe medido {_f(m['sr'] * rt, 2, 'pt')}).",
                    "en": f"DSR {_f(p['value'])}: after {_f(n_trials, 0)} trial(s) there is a {_pc(1 - p['value'])} "
                          f"chance that the true Sharpe does not beat the {_f(sr0 * rt)} annual that luck alone would "
                          f"give the best of them (measured Sharpe {_f(m['sr'] * rt)})."}}
        except ValueError as e:
            out["dsr"] = _missing(str(e), str(e))

    # PBO
    if matrix is None:
        out["pbo"] = _missing("Sem matriz de retornos por configuração (T períodos × N configurações): o PBO precisa da "
                              "série de cada configuração testada, não só da escolhida.",
                              "No per-configuration returns matrix (T periods × N configurations): PBO needs the "
                              "series of every configuration tried, not only the chosen one.")
    else:
        try:
            pb = pbo_cscv(matrix, n_blocks)
            sl = pb["degradation_slope"]
            out["pbo"] = pb | {
                "verdict": _verdict("pbo", pb["value"]),
                "inputs": {"n_configs": pb["n_configs"], "n_rows": pb["n_rows"], "n_blocks": n_blocks,
                           "combinations_used": pb["combinations_used"], "sampled": pb["sampled"]},
                "reading": {
                    "pt": f"PBO {_f(pb['value'], 2, 'pt')}: em {_pc(pb['value'], 'pt')} das "
                          f"{_f(pb['combinations_used'], 0, 'pt')} divisões dentro/fora da amostra a melhor de "
                          f"{pb['n_configs']} configurações ficou na metade de baixo fora da amostra"
                          + (f"; inclinação da degradação {_f(sl, 2, 'pt')}." if sl is not None else "."),
                    "en": f"PBO {_f(pb['value'])}: in {_pc(pb['value'])} of the {_f(pb['combinations_used'], 0)} "
                          f"in/out-of-sample splits the best of {pb['n_configs']} configurations ranked in the bottom "
                          f"half out of sample" + (f"; degradation slope {_f(sl)}." if sl is not None else ".")}}
        except ValueError as e:
            out["pbo"] = _missing(str(e), str(e))
    return out


def h_overfit(body):
    """Back-test validation statistics (Bailey & López de Prado): probabilistic Sharpe (PSR), minimum track record,
    expected maximum Sharpe of N trials, deflated Sharpe (DSR) and the probability of backtest overfitting (PBO, CSCV).
    Body: {returns: [per-period excess returns], periods_per_year (default 252), benchmark_sr (annualised, default 0),
    n_trials, trial_sharpes: [annualised Sharpe of every trial], matrix: [[T × N per-period returns]], n_blocks (even,
    default 16), confidence (default 0.95)}. Computes on the numbers sent; stores nothing. /
    Back-test validation statistics on the posted numbers; nothing is stored."""
    return analyse(body)


ROUTES_GET: list = []
ROUTES_POST = [
    (r"^/api/overfit$", h_overfit),
]
