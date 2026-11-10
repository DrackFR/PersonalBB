"""PAIR extras (OB-3.5): Johansen, Granger causality, MacKinnon p-values/critical values from the `analysis` pack, and the
stdlib fallback when the pack is absent. Reference values and their sources are quoted next to each check.

Tests that need the pack are skipped without it; the Granger F hand-check and the fallback tests are stdlib-only."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date
from statistics import NormalDist
from unittest import mock

from personalbb_worker import packs, pairs
from test_pairs import business_days, coint_pair, rw

HAVE = packs.available("analysis")
needs_pack = unittest.skipUnless(HAVE, "analysis pack not installed")


# ---------------------------------------------------------------- fallback (always)

class FallbackTest(unittest.TestCase):
    def _res(self, **kw):
        pa, pb = coint_pair(seed=3, n=400)
        return pairs.analyse(business_days(400, date(2021, 1, 1)), pa, pb, **kw)

    def test_without_the_pack_output_is_the_stdlib_one_plus_hint(self):
        with mock.patch.object(packs, "available", return_value=False):
            res = self._res()
        self.assertIsNone(res["extras"])
        self.assertEqual(res["needs_pack"], "analysis")
        for key in ("alpha", "beta", "eg", "oos_adf", "half_life", "z", "spread", "rolling_beta", "backtest", "params"):
            self.assertIn(key, res)
        self.assertIn("pvalue", res["eg"])
        self.assertEqual(set(res["eg"]), {"stat", "lag", "maxlag", "nobs", "crit", "pvalue", "cointegrated_5"})

    def test_extras_do_not_change_the_stdlib_numbers(self):
        with mock.patch.object(packs, "available", return_value=False):
            base = self._res()
        full = self._res()
        for key in ("alpha", "beta", "eg", "oos_adf", "half_life", "z", "spread", "backtest"):
            self.assertEqual(base[key], full[key], key)
        if HAVE:
            self.assertIsNotNone(full["extras"])
            self.assertIsNone(full["needs_pack"])
        else:
            self.assertEqual(full["needs_pack"], "analysis")

    def test_extras_off_has_no_hint(self):
        res = self._res(extras_on=False)
        self.assertIsNone(res["extras"])
        self.assertIsNone(res["needs_pack"])


# ---------------------------------------------------------------- Granger F (stdlib part, always)

# Fixed data (12 points). Hand computation for p = 1 (rows t = 1…11, n = 11):
#   unrestricted  y_t = c + a y_{t−1} + b x_{t−1};   restricted  y_t = c + a y_{t−1}
#   F = ((SSR_r − SSR_u)/1) / (SSR_u/(11 − 3)).  With ONE restriction F equals the squared t-statistic of b̂ in the
#   unrestricted regression (an identity, so it is checked against ols_cols' own t-value), and both SSRs are rebuilt
#   here from the normal equations of the small system rather than taken from granger_f.
GY = [0.5, -0.2, 0.9, 0.1, -0.4, 0.7, 0.3, -0.6, 0.8, 0.0, -0.1, 0.4]
GX = [0.2, 0.6, -0.3, 0.5, 0.1, -0.5, 0.4, 0.9, -0.2, 0.3, -0.7, 0.2]


class GrangerFTest(unittest.TestCase):
    def test_f_equals_squared_t_and_manual_ssr(self):
        g = pairs.granger_f(GY, GX, 1)
        self.assertEqual((g["df1"], g["df2"], g["nobs"]), (1, 8, 11))
        y = GY[1:]
        one, y1, x1 = [1.0] * 11, GY[:-1], GX[:-1]
        ru = pairs.ols_cols(y, [one, y1, x1])
        rr = pairs.ols_cols(y, [one, y1])
        f_manual = (rr["ssr"] - ru["ssr"]) / (ru["ssr"] / 8)
        self.assertAlmostEqual(g["F"], f_manual, places=10)
        self.assertAlmostEqual(g["F"], ru["t"][2] ** 2, places=8)       # one restriction: F = t²
        # SSR_u by the normal equations solved with pairs.solve (independent of ols_cols' bookkeeping)
        cols = [one, y1, x1]
        beta = pairs.solve([[sum(a * b for a, b in zip(ci, cj)) for cj in cols] for ci in cols],
                           [sum(a * b for a, b in zip(ci, y)) for ci in cols])
        ssr = sum((yt - sum(b * c[i] for b, c in zip(beta, cols))) ** 2 for i, yt in enumerate(y))
        self.assertAlmostEqual(g["ssr_u"], ssr, places=10)

    def test_two_lags_matches_manual_restricted_unrestricted(self):
        g = pairs.granger_f(GY, GX, 2)
        rows = range(2, 12)
        y = [GY[t] for t in rows]
        one = [1.0] * 10
        own = [[GY[t - 1] for t in rows], [GY[t - 2] for t in rows]]
        oth = [[GX[t - 1] for t in rows], [GX[t - 2] for t in rows]]
        su = pairs.ols_cols(y, [one] + own + oth)["ssr"]
        sr = pairs.ols_cols(y, [one] + own)["ssr"]
        self.assertEqual((g["df1"], g["df2"]), (2, 10 - 5))
        self.assertAlmostEqual(g["F"], ((sr - su) / 2) / (su / 5), places=10)

    def test_detects_direction_and_selects_lag(self):
        rng = random.Random(11)
        n = 600
        x = [rng.gauss(0, 1) for _ in range(n)]
        y = [0.0, 0.0]
        for t in range(2, n):
            y.append(0.4 * y[-1] + 0.5 * x[t - 2] + rng.gauss(0, 1))      # x leads y by two sessions
        self.assertEqual(pairs.granger_lag(y, x, 6), 2)
        self.assertGreater(pairs.granger_f(y, x, 2)["F"], 50)               # x → y: huge
        self.assertLess(pairs.granger_f(x, y, 2)["F"], 6)                   # y → x: nothing (5% crit of F(2,≈590) ≈ 3.0)


@needs_pack
class GrangerPackTest(unittest.TestCase):
    def test_pvalue_against_f_table(self):
        from scipy.stats import f
        # Standard F table, upper 5% points: F(1,20) = 4.351, F(2,30) = 3.316, F(5,60) = 2.368 (e.g. Snedecor & Cochran).
        for x, d1, d2 in ((4.351, 1, 20), (3.316, 2, 30), (2.368, 5, 60)):
            self.assertAlmostEqual(float(f.sf(x, d1, d2)), 0.05, delta=0.0006)

    def test_both_directions_on_returns(self):
        rng = random.Random(5)
        n = 500
        ra = [rng.gauss(0, 0.01) for _ in range(n)]
        rb = [0.0] + [0.6 * ra[t - 1] + rng.gauss(0, 0.01) for t in range(1, n)]     # A leads B by one session
        g = pairs.granger(ra, rb)
        self.assertEqual(g["series"], "log returns")
        self.assertTrue(g["a_to_b"]["reject_5"])
        self.assertLess(g["a_to_b"]["pvalue"], 1e-6)
        self.assertFalse(g["b_to_a"]["reject_5"])
        for d in ("a_to_b", "b_to_a"):
            self.assertEqual(g[d]["df1"], g[d]["lags"])
            self.assertEqual(g[d]["df2"], g[d]["nobs"] - 2 * g[d]["lags"] - 1)

    def test_agrees_with_statsmodels_for_a_given_lag(self):
        # cross-check only (not the reference): statsmodels' ssr_ftest uses the same restricted/unrestricted design
        import warnings
        from statsmodels.tsa.stattools import grangercausalitytests
        import numpy as np
        rng = random.Random(8)
        y = [rng.gauss(0, 1) for _ in range(300)]
        x = [rng.gauss(0, 1) + 0.3 * y[t - 1] if t else 0.0 for t in range(300)]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            sm = grangercausalitytests(np.column_stack([y, x]), [3])[3][0]["ssr_ftest"]
        mine = pairs.granger_f(y, x, 3)
        self.assertAlmostEqual(mine["F"], float(sm[0]), places=6)
        self.assertEqual(mine["df2"], int(sm[2]))


# ---------------------------------------------------------------- Johansen

def _eig2(m):
    """Eigenvalues of a 2×2 matrix (real, descending) from its characteristic polynomial."""
    tr, det = m[0][0] + m[1][1], m[0][0] * m[1][1] - m[0][1] * m[1][0]
    d = math.sqrt(tr * tr / 4 - det)
    return tr / 2 + d, tr / 2 - d


def _inv2(m):
    det = m[0][0] * m[1][1] - m[0][1] * m[1][0]
    return [[m[1][1] / det, -m[0][1] / det], [-m[1][0] / det, m[0][0] / det]]


def _mm(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(2)) for j in range(2)] for i in range(2)]


def hand_johansen_k1(ya, yb):
    """Johansen (1991) for VAR(2) in levels = VECM with ONE lagged difference and an unrestricted constant, by hand:
    R0 = residuals of Δy_t on (1, Δy_{t−1}); R1 = residuals of y_{t−1} on (1, Δy_{t−1}); S_ij = R_i'R_j / T;
    eigenvalues λ of S11⁻¹ S10 S00⁻¹ S01; trace_r = −T Σ_{i>r} ln(1−λ_i); maxeig_r = −T ln(1−λ_{r+1})."""
    n = len(ya)
    da = [ya[t] - ya[t - 1] for t in range(1, n)]
    db = [yb[t] - yb[t - 1] for t in range(1, n)]
    rows = range(1, n - 1)                       # Δy_t for t = 2…n−1  ↔  index t−1 of da/db
    one = [1.0] * len(rows)
    z = [one, [da[t - 1] for t in rows], [db[t - 1] for t in rows]]
    cols = [[da[t] for t in rows], [db[t] for t in rows], [ya[t] for t in rows], [yb[t] for t in rows]]
    # rows index t here is the Δ position: Δy at time t+1 = da[t], level y_t (= lag) = ya[t]
    res = [pairs.ols_cols(c, z)["resid"] for c in cols]
    T = len(rows)
    S = lambda i, j: sum(a * b for a, b in zip(res[i], res[j])) / T
    S00 = [[S(0, 0), S(0, 1)], [S(1, 0), S(1, 1)]]
    S11 = [[S(2, 2), S(2, 3)], [S(3, 2), S(3, 3)]]
    S01 = [[S(0, 2), S(0, 3)], [S(1, 2), S(1, 3)]]       # R0' R1
    S10 = [[S01[j][i] for j in range(2)] for i in range(2)]
    lam = _eig2(_mm(_mm(_inv2(S11), S10), _mm(_inv2(S00), S01)))
    return {"T": T, "eig": lam, "trace0": -T * (math.log(1 - lam[0]) + math.log(1 - lam[1])),
            "trace1": -T * math.log(1 - lam[1]), "maxeig0": -T * math.log(1 - lam[0])}


def hand_johansen_k0(ya, yb):
    """VAR(1) in levels (no lagged differences), unrestricted constant: R0 = Δy_t − mean, R1 = y_{t−1} − mean."""
    T = len(ya) - 1
    cols = [[ya[t] - ya[t - 1] for t in range(1, T + 1)], [yb[t] - yb[t - 1] for t in range(1, T + 1)], ya[:-1], yb[:-1]]
    res = [[v - sum(c) / T for v in c] for c in cols]
    S = lambda i, j: sum(a * b for a, b in zip(res[i], res[j])) / T
    S00 = [[S(0, 0), S(0, 1)], [S(1, 0), S(1, 1)]]
    S11 = [[S(2, 2), S(2, 3)], [S(3, 2), S(3, 3)]]
    S01 = [[S(0, 2), S(0, 3)], [S(1, 2), S(1, 3)]]
    S10 = [[S01[j][i] for j in range(2)] for i in range(2)]
    lam = _eig2(_mm(_mm(_inv2(S11), S10), _mm(_inv2(S00), S01)))
    return {"T": T, "eig": lam, "trace0": -T * (math.log(1 - lam[0]) + math.log(1 - lam[1])),
            "trace1": -T * math.log(1 - lam[1]), "maxeig0": -T * math.log(1 - lam[0])}


def sim_levels(seed, n, beta=1.5, phi=0.8, coint=True):
    rng = random.Random(seed)
    lb = rw(rng, n, 0.02, 0.0)
    if coint:
        e = [0.0]
        for _ in range(n - 1):
            e.append(phi * e[-1] + rng.gauss(0, 0.02))
        la = [0.3 + beta * x + u for x, u in zip(lb, e)]
    else:
        la = rw(rng, n, 0.02, 0.0)
    return la, lb


@needs_pack
class JohansenTest(unittest.TestCase):
    def test_statistics_match_the_hand_computation(self):
        for coint in (True, False):
            la, lb = sim_levels(21, 250, coint=coint)
            j = pairs.johansen(la, lb, k_ar_diff=1)
            h = hand_johansen_k1(la, lb)
            self.assertEqual(j["nobs"], h["T"])
            # same algebra, only floating point differs (statsmodels: pinv/Cholesky/eig; here 2×2 closed form)
            self.assertAlmostEqual(j["rows"][0]["eig"], h["eig"][0], places=8)
            self.assertAlmostEqual(j["rows"][1]["eig"], h["eig"][1], places=8)
            self.assertAlmostEqual(j["rows"][0]["trace"], h["trace0"], delta=1e-6 * max(1, h["trace0"]))
            self.assertAlmostEqual(j["rows"][1]["trace"], h["trace1"], delta=1e-6 * max(1, h["trace1"]))
            self.assertAlmostEqual(j["rows"][0]["maxeig"], h["maxeig0"], delta=1e-6 * max(1, h["maxeig0"]))
            self.assertAlmostEqual(j["rows"][1]["maxeig"], h["trace1"], delta=1e-6 * max(1, h["trace1"]))  # last row: max-eig = trace

    def test_lag_zero_is_computed_here_and_matches_the_hand_computation(self):
        # statsmodels 0.15 mis-pairs Δy_t with y_t at k_ar_diff = 0; the worker's own VAR(1) path must follow Johansen (1991)
        for coint in (True, False):
            la, lb = sim_levels(33, 300, coint=coint)
            j = pairs.johansen(la, lb, k_ar_diff=0)
            h = hand_johansen_k0(la, lb)
            self.assertEqual(j["k_ar_diff"], 0)
            self.assertEqual(j["nobs"], h["T"])
            self.assertAlmostEqual(j["rows"][0]["eig"], h["eig"][0], places=9)
            self.assertAlmostEqual(j["rows"][1]["eig"], h["eig"][1], places=9)
            for key, hv in (("trace", h["trace0"]), ("maxeig", h["maxeig0"])):
                self.assertAlmostEqual(j["rows"][0][key], hv, delta=1e-7 * max(1, hv))
            self.assertAlmostEqual(j["rows"][1]["trace"], h["trace1"], delta=1e-7 * max(1, h["trace1"]))
            # same MHM critical values as the k >= 1 path
            self.assertEqual(j["rows"][0]["trace_cv"], pairs.johansen(la, lb, k_ar_diff=1)["rows"][0]["trace_cv"])

    def test_lag_zero_and_lag_one_agree_when_the_dynamics_have_no_lagged_differences(self):
        # data generated by a VECM with no short-run terms: the k=0 and k=1 hedge ratios must agree closely
        la, lb = sim_levels(5, 900, beta=1.5, phi=0.8)
        b0, b1 = pairs.johansen(la, lb, k_ar_diff=0)["beta"], pairs.johansen(la, lb, k_ar_diff=1)["beta"]
        self.assertAlmostEqual(b0, 1.5, delta=0.05)
        self.assertAlmostEqual(b0, b1, delta=0.03)

    def test_critical_values_against_published_tables(self):
        j = pairs.johansen(*sim_levels(2, 200), k_ar_diff=1)
        r0, r1 = j["rows"]
        # MacKinnon, Haug & Michelis (1999, J. Applied Econometrics 14:563-577) response-surface critical values for 2
        # variables, unrestricted constant (the "intercept, no trend" case; the values EViews prints):
        #   trace  r = 0: 10% 13.4288, 5% 15.4947, 1% 19.9371 ;  max-eig r = 0: 10% 12.2965, 5% 14.2646, 1% 18.5200.
        # statsmodels tabulates 13.4294 / 15.4943 / 19.9349 and 12.2971 / 14.2639 / 18.5200 (rounded surface): within 0.01.
        for got, want in zip(r0["trace_cv"], (13.4288, 15.4947, 19.9371)):
            self.assertAlmostEqual(got, want, delta=0.01)
        for got, want in zip(r0["maxeig_cv"], (12.2965, 14.2646, 18.5200)):
            self.assertAlmostEqual(got, want, delta=0.01)
        # r ≤ 1 (one common stochastic trend + unrestricted drift): the limit law is χ²(1) — exact quantiles via the
        # normal: χ²₁(q) = z_{(1+q)/2}²  →  2.7055, 3.8415, 6.6349.
        n = NormalDist()
        for got, q in zip(r1["trace_cv"], (0.90, 0.95, 0.99)):
            self.assertAlmostEqual(got, n.inv_cdf((1 + q) / 2) ** 2, delta=1e-3)
        self.assertEqual(j["levels"], [90, 95, 99])
        # Osterwald-Lenum (1992, Oxford Bull. Econ. Stat. 54:461-472) Table 1 (same case) lists 13.33 / 15.41 / 20.04
        # (simulated, 6 000 replications): the MHM surface is within 0.1 of it — a sanity bound, not the reference.
        for got, want in zip(r0["trace_cv"], (13.33, 15.41, 20.04)):
            self.assertAlmostEqual(got, want, delta=0.12)

    def test_rank_and_hedge_ratio(self):
        la, lb = sim_levels(4, 700, beta=1.5, phi=0.8)
        j = pairs.johansen(la, lb)
        self.assertEqual(j["rank"], 1)
        self.assertAlmostEqual(j["beta"], 1.5, delta=0.05)
        self.assertEqual(j["vector"][0], 1.0)
        self.assertAlmostEqual(j["vector"][1], -j["beta"])
        self.assertTrue(j["vector_identified"])
        la, lb = sim_levels(4, 700, coint=False)
        j0 = pairs.johansen(la, lb)
        self.assertEqual(j0["rank"], 0)
        self.assertFalse(j0["vector_identified"])

    def test_lag_order_choice_is_reported_and_used(self):
        j = pairs.johansen(*sim_levels(9, 400), maxlags=3)
        self.assertLessEqual(j["var_order"], 3)
        self.assertEqual(j["k_ar_diff"], max(j["var_order"] - 1, 0))     # VAR(1) -> 0 lagged differences, no floor
        j = pairs.johansen(*sim_levels(9, 400, coint=False), maxlags=1)  # VAR(1) forced by the cap
        self.assertEqual((j["var_order"], j["k_ar_diff"]), (1, 0))

    def test_extras_block_compares_with_engle_granger(self):
        pa, pb = coint_pair(seed=1, n=900, beta=1.3)
        res = pairs.analyse(business_days(900, date(2020, 1, 1)), pa, pb)
        ex = res["extras"]
        self.assertEqual(ex["window"], "in-sample")
        self.assertAlmostEqual(ex["johansen"]["beta_eg"], res["beta"])
        self.assertAlmostEqual(ex["johansen"]["beta"], res["beta"], delta=0.15)
        self.assertAlmostEqual(ex["johansen"]["beta_diff"], ex["johansen"]["beta"] - res["beta"])
        self.assertEqual(ex["johansen"]["rank"], 1)
        self.assertIn("a_to_b", ex["granger"])
        self.assertEqual(len(ex["granger"]["caveat"]), 2)
        self.assertTrue(ex["granger"]["ecm_hint"])                       # rank 1 -> error-correction hint
        self.assertIn("VECM", ex["granger"]["ecm_note"][1])
        self.assertIn("eg", ex["mackinnon"])
        self.assertIn("oos", ex["mackinnon"])


# ---------------------------------------------------------------- MacKinnon

@needs_pack
class MacKinnonTest(unittest.TestCase):
    def test_asymptotic_critical_values_against_the_paper(self):
        from statsmodels.tsa.adfvalues import mackinnoncrit
        # MacKinnon (2010), "Critical Values for Cointegration Tests", Queen's Econ. Dept. WP 1227, Table 1 (and its
        # 2010 appendix), regression "c": β∞ for N = 1: 1% −3.43035, 5% −2.86154, 10% −2.56677;
        # N = 2: −3.89644, −3.33613, −3.04445.
        paper = {1: (-3.43035, -2.86154, -2.56677), 2: (-3.89644, -3.33613, -3.04445)}
        for N, want in paper.items():
            got = mackinnoncrit(N=N, regression="c", nobs=math.inf)
            for g, w in zip(got, want):
                self.assertAlmostEqual(float(g), w, places=5)

    def test_finite_sample_critical_values(self):
        # c(T) = β∞ + β1/T + β2/T² with the paper's coefficients (N = 2, 5%: −3.33613, −6.1101, −6.823), T = 100:
        want5 = -3.33613 - 6.1101 / 100 - 6.823 / 100 ** 2                         # = −3.39784
        m = pairs.mackinnon_compare(-3.5, 2, 100)
        self.assertAlmostEqual(m["crit_statsmodels"]["5%"], want5, places=4)
        self.assertAlmostEqual(m["crit_stdlib"]["5%"], want5, places=4)
        # N = 1, 5%, T = 100 with the paper's four coefficients (−2.86154, −2.8903, −4.234, −40.040 incl. β₃/T³):
        self.assertAlmostEqual(pairs.mackinnon_crit(1, 100)["5%"], -2.86154 - 2.8903 / 100 - 4.234 / 100 ** 2 - 40.040 / 100 ** 3, places=12)
        self.assertAlmostEqual(pairs.mackinnon_crit(1, 50)["1%"], -3.43035 - 6.5393 / 50 - 16.786 / 50 ** 2 - 79.433 / 50 ** 3, places=12)
        # every stdlib coefficient equals the table statsmodels ships (MacKinnon 2010, Table 2, "c"), all N/levels held
        from statsmodels.tsa.adfvalues import tau_c_2010
        for N in (1, 2):
            for lvl in range(3):
                for got, want in zip(pairs.CRIT_C[N][lvl], tau_c_2010[N - 1][lvl]):
                    self.assertAlmostEqual(got, float(want), places=9)
        # N = 1 against the classical Dickey–Fuller table (Fuller 1976, Table 8.5.2, with constant): n = 100: 1% −3.51,
        # 5% −2.89, 10% −2.58; n = 250: −3.46, −2.88, −2.57 (printed to 2 decimals from a 1976 Monte Carlo with sampling error ≈ 0.01 at 1%: tolerance 0.015).
        for n, want in ((100, (-3.51, -2.89, -2.58)), (250, (-3.46, -2.88, -2.57))):
            c = pairs.mackinnon_compare(-3.0, 1, n)["crit_statsmodels"]
            for g, w in zip((c["1%"], c["5%"], c["10%"]), want):
                self.assertAlmostEqual(g, w, delta=0.015)

    def test_pvalues_at_the_critical_values_and_agreement_with_stdlib(self):
        # At the asymptotic critical values the (1994) surface must return the nominal level: |p − level| < 0.002.
        for N, taus in ((1, (-3.43035, -2.86154, -2.56677)), (2, (-3.89644, -3.33613, -3.04445))):
            for tau, level in zip(taus, (0.01, 0.05, 0.10)):
                m = pairs.mackinnon_compare(tau, N, 10_000_000)
                self.assertAlmostEqual(m["p_statsmodels"], level, delta=0.002)
                self.assertAlmostEqual(m["p_stdlib"], level, delta=0.002)
        # both use the 1994 surface: identical to rounding over the whole range, flag stays False
        for N in (1, 2):
            for i in range(-90, 25):
                s = i / 10
                m = pairs.mackinnon_compare(s, N, 500)
                self.assertAlmostEqual(m["p_statsmodels"], m["p_stdlib"], places=9)
                self.assertFalse(m["differ"])

    def test_differ_flag(self):
        with mock.patch.object(pairs, "mackinnon_p", return_value=0.5):
            self.assertTrue(pairs.mackinnon_compare(-3.0, 2, 200)["differ"])


if __name__ == "__main__":
    unittest.main()
