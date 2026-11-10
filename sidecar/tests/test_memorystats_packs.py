"""SDIAG extras (OB-3.7): Shapiro–Wilk, Lilliefors, Anderson–Darling, distribution fits — need the `analysis` pack."""
from _isolation import TMP as _TMP  # noqa: F401

import math
import statistics
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import memorystats as ms
from personalbb_worker import packs

HAVE = packs.available("analysis")
NORM = statistics.NormalDist()


def _dates(n):
    d, out = date(2015, 1, 5), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class NoPackTests(unittest.TestCase):
    """The stdlib battery is unchanged and the extras are null with a hint when the pack is missing."""

    def test_extras_null_without_pack(self):
        xs = [NORM.inv_cdf((i + 0.5) / 400) * 0.01 for i in range(400)]
        vals = [100.0]
        for v in xs:
            vals.append(vals[-1] * math.exp(v))
        with mock.patch.object(packs, "available", return_value=False):
            r = ms.diagnose(_dates(len(vals)), vals, "RET")
        self.assertIsNone(r["extras"])
        self.assertEqual(r["needs_pack"], "analysis")
        for key in ("moments", "jarque_bera", "dagostino", "tails", "dependence", "memory", "stationarity"):
            self.assertIn(key, r)

    def test_extras_raise_packmissing_directly(self):
        with mock.patch.object(packs, "available", return_value=False), \
                mock.patch.object(packs, "require", side_effect=packs.PackMissing("analysis")):
            with self.assertRaises(packs.PackMissing):
                ms.shapiro_wilk([1.0, 2.0, 4.0, 3.5])

    def test_anderson_p_formula_at_stephens_critical_values(self):
        # Stephens (1974) / D'Agostino & Stephens (1986) table 4.7, case 4 (mean and variance estimated): the critical values
        # of A*^2 are 0.631 (10 %), 0.752 (5 %), 1.035 (1 %). The p formula must return those levels (tolerance 0.002:
        # the published values are rounded to 3 decimals). n -> infinity makes A*^2 = A^2.
        for a2, p in ((0.631, 0.10), (0.752, 0.05), (1.035, 0.01)):
            self.assertAlmostEqual(ms.ad_pvalue(a2, 10 ** 9), p, delta=0.002)


@unittest.skipUnless(HAVE, "analysis pack not installed")
class ExtrasTests(unittest.TestCase):
    def test_shapiro_wilk_published_example(self):
        # Shapiro & Wilk (1965), Biometrika 52, example in §4: weights of 11 men (lb). The paper gives W = 0.79, significant
        # at the 1 % level (n = 11 critical W: 0.792 at 1 %); R's shapiro.test gives W = 0.7888, p = 0.0067 (Royston).
        x = [148.0, 154, 158, 160, 161, 162, 166, 170, 182, 195, 236]
        # by hand with the published coefficients a_i for n = 11 (Shapiro–Wilk 1965, table 5):
        a = [0.5601, 0.3315, 0.2260, 0.1429, 0.0695]
        b = sum(c * (x[-1 - i] - x[i]) for i, c in enumerate(a))
        m = math.fsum(x) / 11
        w_hand = b * b / math.fsum((v - m) ** 2 for v in x)
        self.assertAlmostEqual(w_hand, 0.7888, delta=0.001)      # coefficients are rounded to 4 decimals
        r = ms.shapiro_wilk(x)
        self.assertAlmostEqual(r["stat"], 0.79, delta=0.005)     # the paper's two decimals
        self.assertAlmostEqual(r["stat"], w_hand, delta=0.001)
        self.assertLess(r["p"], 0.01)                            # W < 0.792, the 1 % point
        self.assertAlmostEqual(r["p"], 0.0067, delta=0.0005)
        self.assertTrue(r["reject_5"])
        self.assertEqual((r["n"], r["subsampled"]), (11, False))

    def test_shapiro_subsamples_above_5000_deterministically(self):
        x = [NORM.inv_cdf((i + 0.5) / 7000) for i in range(7000)]
        a, b = ms.shapiro_wilk(x), ms.shapiro_wilk(x)
        self.assertTrue(a["subsampled"])
        self.assertEqual((a["n"], a["step"]), (3500, 2))
        self.assertEqual(a["stat"], b["stat"])

    def test_lilliefors_statistic_by_hand(self):
        # x = 1..5: mean 3, s = sqrt(2.5) = 1.58114; z = ±1.26491, ±0.63246, 0; Phi = .10295 .26354 .5 .73646 .89705.
        # D+ = i/n − F = .09705 .13646 .10000 .06354 .10295 ; D− = F − (i−1)/n = .10295 .06354 .1 .13646 .09705
        # => D = 0.13646 (= .4 − Phi(−0.63246)).
        r = ms.lilliefors_test([1.0, 2, 3, 4, 5])
        self.assertAlmostEqual(r["stat"], 0.4 - NORM.cdf(-0.63246), delta=1e-4)
        self.assertAlmostEqual(r["stat"], 0.13646, delta=1e-4)
        self.assertGreater(r["p"], 0.2)
        self.assertFalse(r["reject_5"])
        self.assertEqual(r["pvalmethod"], "approx")

    def test_lilliefors_p_at_published_critical_values_n20(self):
        # Molin & Abdi (1998) / Abdi & Molin (2007), "Lilliefors/Van Soest's test of normality", Table 2 (Monte Carlo
        # critical values), N = 20: 0.1764 (10 %), 0.1920 (5 %), 0.2226 (1 %).
        # Source: https://www.utdallas.edu/~herve/Abdi-Lillie2007-pretty.pdf
        # The p of the "approx" method (Dallal & Wilkinson 1986 formula) at those D must return those levels; tolerance
        # 0.004 in p (the formula is a fit to older simulations: it gives about .103 / .051 / .0100 at these points).
        from statsmodels.stats import _lilliefors as L
        for d, p in ((0.1764, 0.10), (0.1920, 0.05), (0.2226, 0.01)):
            self.assertAlmostEqual(L.pval_lf(d, 20), p, delta=0.004)

    def test_lilliefors_decision_flips_across_the_5pct_point(self):
        # n = 20: D = 0.20 > 0.192 rejects at 5 %, D = 0.15 (< 0.160, the 20 % point) does not.
        def sample(shift):
            base = [NORM.inv_cdf((i + 0.5) / 20) for i in range(20)]
            return base[:19] + [base[19] + shift]
        calm = ms.lilliefors_test(sample(0.0))
        self.assertFalse(calm["reject_5"])
        skew = ms.lilliefors_test([0.0] * 12 + [1.0] * 8)        # strongly non-normal, two atoms
        self.assertTrue(skew["reject_5"])
        self.assertGreater(skew["stat"], 0.192)

    def test_anderson_stat_by_hand(self):
        # A^2 = −n − (1/n) Σ (2i−1)[ln F(z_(i)) + ln(1 − F(z_(n+1−i)))], z standardised with s (n−1); x = 1..5.
        x = [1.0, 2, 3, 4, 5]
        m, s = 3.0, math.sqrt(2.5)
        F = [NORM.cdf((v - m) / s) for v in x]
        a2 = -5 - sum((2 * (i + 1) - 1) * (math.log(F[i]) + math.log(1 - F[4 - i])) for i in range(5)) / 5
        r = ms.anderson_darling(x)
        self.assertAlmostEqual(r["stat"], a2, delta=1e-9)
        self.assertEqual([c["level"] for c in r["critical"]], [0.15, 0.10, 0.05, 0.025, 0.01])
        self.assertEqual(r["h0"][1][:2], "H0")

    def test_normal_fit_is_the_closed_form_mle_and_aic_by_hand(self):
        x = [NORM.inv_cdf((i + 0.5) / 500) * 0.02 + 0.001 for i in range(500)]
        x = [v ** 3 / 0.0004 + v for v in x]                      # skewed, non-normal but deterministic
        f = {q["name"]: q for q in ms.fit_distributions(x)["fits"]}["norm"]
        n, m, s2 = len(x), math.fsum(x) / len(x), statistics.pvariance(x)
        self.assertAlmostEqual(f["params"]["loc"], m, delta=1e-6 * abs(m) + 1e-9)
        self.assertAlmostEqual(f["params"]["scale"], math.sqrt(s2), delta=1e-6 * math.sqrt(s2))
        ll = -n / 2 * (math.log(2 * math.pi * s2) + 1)             # closed-form maximised normal log-likelihood
        self.assertAlmostEqual(f["loglik"], ll, delta=1e-6 * abs(ll))
        self.assertAlmostEqual(f["aic"], 2 * 2 - 2 * ll, delta=1e-5 * abs(ll))
        self.assertAlmostEqual(f["bic"], 2 * math.log(n) - 2 * ll, delta=1e-5 * abs(ll))

    def test_student_t_mle_recovers_known_parameters(self):
        # Deterministic "perfect" sample: the (i − ½)/n quantiles of t(4) scaled 0.01 and shifted 0.0005, n = 20000. Its empirical
        # cdf is within 1/n of the true one, so the MLE sits at the true parameters up to O(1/n) plus the optimiser
        # tolerance: df within 0.15 (df is the weakly identified one), loc within 2e-5, scale within 1 %.
        from scipy import stats
        n = 20000
        x = [float(stats.t.ppf((i + 0.5) / n, 4)) * 0.01 + 0.0005 for i in range(n)]
        res = ms.fit_distributions(x)
        f = {q["name"]: q for q in res["fits"]}
        self.assertEqual(res["best"], "t")
        self.assertAlmostEqual(f["t"]["params"]["df"], 4.0, delta=0.15)
        self.assertAlmostEqual(f["t"]["params"]["loc"], 0.0005, delta=2e-5)
        self.assertAlmostEqual(f["t"]["params"]["scale"], 0.01, delta=1e-4)
        self.assertLess(f["t"]["aic"], f["norm"]["aic"])
        self.assertEqual([q["rank"] for q in res["fits"]], [1, 2, 3, 4])
        self.assertEqual(res["fits"][0]["delta_aic"], 0.0)
        # AIC = 2k − 2LL and BIC = k ln n − 2LL for every family, by hand
        for q in res["fits"]:
            self.assertAlmostEqual(q["aic"], 2 * q["k"] - 2 * q["loglik"], delta=1e-6)
            self.assertAlmostEqual(q["bic"], q["k"] * math.log(n) - 2 * q["loglik"], delta=1e-6)
        # implied tails: the t(4) quantile at 1 % is 3.7469 (tables) => VaR = 0.01 * 3.7469 − 0.0005
        v1 = f["t"]["implied"][0]
        self.assertAlmostEqual(v1["var_left"], 0.01 * 3.7469 - 0.0005, delta=3e-4)
        self.assertAlmostEqual(v1["var_right"], 0.01 * 3.7469 + 0.0005, delta=3e-4)
        self.assertGreater(v1["es_left"], v1["var_left"])

    def test_normal_implied_var_es_closed_form(self):
        # normal(0, 1): VaR 5 % = 1.64485, ES 5 % = phi(1.64485)/0.05 = 2.06284 (textbook values)
        x = [NORM.inv_cdf((i + 0.5) / 4000) for i in range(4000)]
        f = {q["name"]: q for q in ms.fit_distributions(x)["fits"]}["norm"]
        q5 = f["implied"][1]
        self.assertAlmostEqual(q5["var_left"], 1.64485, delta=2e-3)
        self.assertAlmostEqual(q5["es_left"], 2.06284, delta=3e-3)
        self.assertAlmostEqual(q5["es_right"], 2.06284, delta=3e-3)

    def test_diagnose_has_extras_with_the_pack(self):
        n = 800
        xs = [NORM.inv_cdf((i + 0.5) / n) * 0.01 for i in range(n)]
        rng_order = sorted(range(n), key=lambda i: (i * 7919) % n)
        xs = [xs[i] for i in rng_order]
        vals = [100.0]
        for v in xs:
            vals.append(vals[-1] * math.exp(v))
        r = ms.diagnose(_dates(len(vals)), vals, "RET")
        self.assertIsNone(r["needs_pack"])
        e = r["extras"]
        for key in ("shapiro", "lilliefors", "anderson", "fit"):
            self.assertIn(key, e)
        self.assertFalse(e["shapiro"]["reject_5"])       # a perfectly normal quantile sample
        self.assertEqual(e["fit"]["fits"][0]["name"] in ("norm", "t", "skewnorm", "laplace"), True)
        # the existing keys are intact
        self.assertIn("jarque_bera", r)
        self.assertEqual(r["n"], n)

    def test_extras_part_failure_is_contained(self):
        # one failing scipy part returns {"error": ...} for that part only; the others are still computed
        x = [NORM.inv_cdf((i + 0.5) / 300) for i in range(300)]
        with mock.patch.object(ms, "shapiro_wilk", side_effect=RuntimeError("boom")):
            e = ms.extras(x)
        self.assertIn("boom", e["shapiro"]["error"])
        self.assertNotIn("error", e["lilliefors"])
        self.assertNotIn("error", e["anderson"])
        self.assertTrue(e["fit"]["fits"])

    def test_one_failing_fit_family_is_contained(self):
        x = [NORM.inv_cdf((i + 0.5) / 300) for i in range(300)]
        real = ms._fit_one

        def flaky(name, z):
            if name == "skewnorm":
                raise ValueError("no luck")
            return real(name, z)
        with mock.patch.object(ms, "_fit_one", side_effect=flaky):
            r = ms.fit_distributions(x)
        self.assertEqual({f["name"] for f in r["fits"]}, {"norm", "t", "laplace"})
        self.assertEqual(r["errors"][0]["name"], "skewnorm")

    def test_failing_implied_does_not_drop_the_fit(self):
        x = [NORM.inv_cdf((i + 0.5) / 300) for i in range(300)]
        with mock.patch.object(ms, "_implied", side_effect=RuntimeError("quad failed")):
            r = ms.fit_distributions(x)
        self.assertEqual(len(r["fits"]), 4)
        self.assertIn("quad failed", r["fits"][0]["implied"]["error"])

    def test_t_with_df_le_1_has_undefined_es(self):
        # Cauchy-like sample (t, df = 1): the mean does not exist, so ES is infinite -> None; VaR stays finite.
        from scipy import stats
        n = 3000
        x = [float(stats.t.ppf((i + 0.5) / n, 1)) * 0.01 for i in range(n)]
        t_fit = next(f for f in ms.fit_distributions(x)["fits"] if f["name"] == "t")
        self.assertLessEqual(t_fit["params"]["df"], 1.2)       # df ~ 1 (<= 1 gives None below)
        d = stats.t
        im = ms._implied(d, (0.8, 0.0, 0.01), mean_exists=False)
        self.assertIsNone(im[0]["es_left"])
        self.assertIsNone(im[0]["es_right"])
        self.assertTrue(math.isfinite(im[0]["var_left"]))
        if t_fit["params"]["df"] <= 1:
            self.assertIsNone(t_fit["implied"][0]["es_left"])


if __name__ == "__main__":
    unittest.main()
