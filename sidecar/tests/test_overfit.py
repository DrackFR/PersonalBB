"""overfit.py: probabilistic and deflated Sharpe, minimum track record, expected maximum Sharpe, PBO by CSCV and the
POST /api/overfit payload (computed on the posted numbers, nothing stored)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest

from personalbb_worker import apidoc, overfit as O


def noise(n, mu=0.0, sd=0.01, seed=1):
    rnd = random.Random(seed)
    return [rnd.gauss(mu, sd) for _ in range(n)]


class Moments(unittest.TestCase):
    def test_hand_computed_sample(self):
        # x = 1, 2, 3, 4, 10: mean 4, central m2 10, m3 36, m4 278.8; sd (ddof 1) √12.5
        m = O.moments([1, 2, 3, 4, 10])
        self.assertEqual(m["n"], 5)
        self.assertAlmostEqual(m["mean"], 4.0)
        self.assertAlmostEqual(m["sd"], math.sqrt(12.5))
        self.assertAlmostEqual(m["sr"], 4 / math.sqrt(12.5))
        self.assertAlmostEqual(m["skew"], 36 / 10 ** 1.5)
        self.assertAlmostEqual(m["kurtosis"], 2.788)

    def test_bad_inputs(self):
        for bad in ([0.01, None, 0.02, 0.03], [0.01, float("nan"), 0.0, 0.1], [0.01, float("inf"), 0, 0.2],
                    [0.01, "x", 0.0, 0.1], [0.01, True, 0.0, 0.1]):
            with self.assertRaises(ValueError):
                O.moments(bad)
        with self.assertRaisesRegex(ValueError, "at least 3"):
            O.moments([0.1, 0.2])
        with self.assertRaisesRegex(ValueError, "zero variance"):
            O.moments([0.01] * 50)
        with self.assertRaises(ValueError):
            O.moments("0.1,0.2")


class PSR(unittest.TestCase):
    def test_normal_closed_form(self):
        # skew 0, kurtosis 3: PSR = Φ(SR √(T−1) / √(1 + SR²/2)); SR 0.1, T 101 → Φ(1/√1.005) = 0.84074
        self.assertAlmostEqual(O.psr_from_stats(0.1, 101, 0.0, 3.0), 0.840741, places=5)
        self.assertAlmostEqual(O.psr_from_stats(0.0, 101, 0.0, 3.0), 0.5)

    def test_skew_and_kurtosis(self):
        # skew −1, kurtosis 6: variance term 1 + 0.1 + 5/4 · 0.01 = 1.1125 → Φ(1/√1.1125) = 0.82846
        self.assertAlmostEqual(O.psr_from_stats(0.1, 101, -1.0, 6.0), 0.828458, places=5)
        self.assertLess(O.psr_from_stats(0.1, 101, -1.0, 6.0), O.psr_from_stats(0.1, 101, 0.0, 3.0))

    def test_psr_matches_its_stats(self):
        r = noise(500, 0.0005, 0.01, 3)
        p = O.psr(r, 0.0, 252)
        self.assertAlmostEqual(p["value"], O.psr_from_stats(p["sr"], p["n"], p["skew"], p["kurtosis"]))
        self.assertAlmostEqual(p["sr_ann"], p["sr"] * math.sqrt(252))
        self.assertLess(O.psr(r, 0.05)["value"], p["value"])          # a higher benchmark is harder to beat

    def test_longer_sample_higher_psr(self):
        base = noise(250, 0.0006, 0.01, 5)
        vals = [O.psr(base * k)["value"] for k in (1, 2, 4, 8)]      # same moments, more observations
        self.assertEqual(vals, sorted(vals))
        self.assertLess(vals[0], vals[-1])

    def test_variance_term_not_positive(self):
        with self.assertRaisesRegex(ValueError, "not positive"):
            O.psr_from_stats(2.0, 100, 1.0, 1.0)


class MinTRL(unittest.TestCase):
    def test_round_trip_exact(self):
        for sr, skew, kurt in ((0.08, 0.0, 3.0), (0.05, -0.8, 7.0), (0.12, 0.4, 4.0)):
            m = 1 + O._sr_var_term(sr, skew, kurt) * (O.N01.inv_cdf(0.95) / sr) ** 2
            self.assertAlmostEqual(O.psr_from_stats(sr, m, skew, kurt), 0.95, places=10)

    def test_round_trip_on_a_sample(self):
        base = noise(300, 0.001, 0.01, 11)
        mt = O.min_track_record(base, 0.0, 0.95, 252)
        k = max(1, round(mt["value"] / len(base)))
        tiled = base * k                                             # same γ3, γ4 and (almost) the same SR
        scale = mt["value"] / len(tiled)
        # PSR on a sample of exactly MinTRL periods with these moments ≈ the confidence
        p = O.psr_from_stats(O.moments(tiled)["sr"], mt["value"], O.moments(base)["skew"], O.moments(base)["kurtosis"])
        self.assertAlmostEqual(p, 0.95, delta=0.01)
        self.assertGreater(scale, 0)
        self.assertAlmostEqual(mt["years"], mt["value"] / 252)

    def test_negative_sharpe_has_no_length(self):
        mt = O.min_track_record(noise(300, -0.001, 0.01, 2))
        self.assertIsNone(mt["value"])
        self.assertIn("no track record", mt["reason"])
        with self.assertRaises(ValueError):
            O.min_track_record(noise(300), confidence=1.2)


class ExpectedMaxAndDSR(unittest.TestCase):
    def test_expected_max_against_simulation(self):
        for n in (10, 50):
            rnd = random.Random(n)
            sim = sum(max(rnd.gauss(0, 1) for _ in range(n)) for _ in range(4000)) / 4000
            self.assertAlmostEqual(O.expected_max_sharpe(n, 1.0), sim, delta=0.04 * sim)
        self.assertEqual(O.expected_max_sharpe(1, 1.0), 0.0)
        self.assertAlmostEqual(O.expected_max_sharpe(20, 4.0), 2 * O.expected_max_sharpe(20, 1.0))  # scales with √V

    def test_expected_max_bad_inputs(self):
        for n, v in ((0, 1.0), (2.5, 1.0), (True, 1.0), (10, -1.0), (10, float("nan"))):
            with self.assertRaises(ValueError):
                O.expected_max_sharpe(n, v)

    def test_more_trials_lower_dsr(self):
        r = noise(1000, 0.0008, 0.01, 7)
        vals = [O.deflated_sharpe(r, n, None, 252)["value"] for n in (1, 2, 10, 50, 500)]
        self.assertEqual(vals, sorted(vals, reverse=True))
        self.assertAlmostEqual(vals[0], O.psr(r)["value"])          # one trial: DSR = PSR against 0
        d = O.deflated_sharpe(r, 50, None)
        self.assertEqual(d["var_source"], "null_sampling")
        self.assertAlmostEqual(d["var_trial_sharpes"], 1 / 999)
        self.assertEqual(O.deflated_sharpe(r, 50, 0.002)["var_source"], "trial_sharpes")


class PBO(unittest.TestCase):
    def test_noise_is_about_one_half(self):
        rnd = random.Random(42)
        mat = [[rnd.gauss(0, 0.01) for _ in range(30)] for _ in range(1600)]
        p = O.pbo_cscv(mat, n_blocks=12)
        self.assertEqual(p["combinations_total"], 924)
        self.assertFalse(p["sampled"])
        self.assertGreater(p["value"], 0.25)
        self.assertLess(p["value"], 0.75)

    def test_dominant_configuration_is_near_zero(self):
        rnd = random.Random(9)
        mat = [[rnd.gauss(0.004 if j == 0 else 0.0, 0.01) for j in range(20)] for _ in range(1200)]
        p = O.pbo_cscv(mat, n_blocks=10)
        self.assertLess(p["value"], 0.05)
        self.assertEqual(p["prob_oos_loss"], 0.0)

    def test_combination_cap(self):
        rnd = random.Random(3)
        mat = [[rnd.gauss(0, 0.01) for _ in range(5)] for _ in range(160)]
        p = O.pbo_cscv(mat, n_blocks=16, max_combinations=100)
        self.assertEqual(p["combinations_total"], 12870)
        self.assertEqual(p["combinations_used"], 100)
        self.assertTrue(p["sampled"])
        self.assertEqual(p, O.pbo_cscv(mat, n_blocks=16, max_combinations=100))   # seeded: reproducible
        self.assertEqual(p["rows_used"], 160)

    def test_bad_matrices(self):
        ok = [[0.01, -0.02], [0.0, 0.01]] * 40
        for mat, blocks, msg in (([], 16, "non-empty"), (ok, 3, "even"), (ok, 34, "even"),
                                 ([[0.01], [0.02]] * 40, 4, "2 configurations"),
                                 (ok[:20], 16, "rows for 16 blocks"),
                                 (ok[:-1] + [[0.01]], 4, "columns"),
                                 (ok[:-1] + [[0.01, None]], 4, "not finite"),
                                 ([[0.01, 0.0] for _ in range(80)], 4, "constant")):
            with self.assertRaisesRegex(ValueError, msg):
                O.pbo_cscv(mat, blocks)


class Route(unittest.TestCase):
    def test_full_payload(self):
        rnd = random.Random(5)
        mat = [[rnd.gauss(0.0004, 0.01) for _ in range(12)] for _ in range(800)]
        r = [row[0] for row in mat]
        d = O.h_overfit({"returns": r, "periods_per_year": 252, "trial_sharpes": [0.2, 0.5, -0.1, 0.9, 0.3],
                         "n_trials": 12, "matrix": mat, "n_blocks": 8})
        for k in ("psr", "min_track_record", "expected_max_sharpe", "dsr", "pbo"):
            self.assertIn("reading", d[k], k)
            self.assertTrue(d[k]["reading"]["pt"] and d[k]["reading"]["en"], k)
        self.assertFalse(d["stored"])
        self.assertEqual(d["dsr"]["inputs"]["var_source"], "trial_sharpes")
        self.assertEqual(d["dsr"]["inputs"]["n_trials"], 12)
        # trial Sharpes arrive annualised and are used per period
        var = sum((x - 0.36) ** 2 for x in [0.2, 0.5, -0.1, 0.9, 0.3]) / 4 / 252
        self.assertAlmostEqual(d["expected_max_sharpe"]["var_trial_sharpes"], var)
        self.assertLessEqual(d["dsr"]["value"], d["psr"]["value"])
        self.assertIn(d["psr"]["verdict"], ("pass", "weak", "fail"))
        self.assertIn("12 trial(s)", d["dsr"]["reading"]["en"])
        self.assertEqual(d["pbo"]["n_configs"], 12)
        self.assertAlmostEqual(d["sample"]["sr_ann"], d["sample"]["sr"] * math.sqrt(252))

    def test_minimal_payload_says_what_is_missing(self):
        d = O.h_overfit({"returns": noise(300, 0.0005)})
        self.assertIsNotNone(d["psr"]["value"])
        self.assertIsNone(d["dsr"]["value"])
        self.assertIn("n_trials", d["dsr"]["reason"]["en"])
        self.assertIsNone(d["pbo"]["value"])
        self.assertIn("matrix", d["pbo"]["reason"]["en"])
        self.assertEqual(d["periods_per_year"], 252)

    def test_null_variance_when_only_n_trials(self):
        d = O.h_overfit({"returns": noise(300, 0.0005), "n_trials": 48})
        self.assertEqual(d["dsr"]["inputs"]["var_source"], "null_sampling")
        self.assertIn("48 trial(s)", d["dsr"]["reading"]["en"])
        self.assertIn("48 tentativa(s)", d["dsr"]["reading"]["pt"])

    def test_benchmark_is_annualised(self):
        r = noise(500, 0.0005, 0.01, 8)
        d = O.h_overfit({"returns": r, "benchmark_sr": 0.5, "periods_per_year": 252})
        self.assertAlmostEqual(d["psr"]["value"], O.psr(r, 0.5 / math.sqrt(252))["value"])

    def test_bad_pbo_matrix_is_a_reason_not_an_error(self):
        d = O.h_overfit({"returns": noise(300), "matrix": [[0.01, 0.02]] * 10})
        self.assertIsNone(d["pbo"]["value"])
        self.assertIn("rows", d["pbo"]["reason"]["en"])

    def test_rejections(self):
        for body in ({}, {"returns": "x"}, {"returns": noise(10)}, {"returns": noise(O.MAX_RETURNS + 1)},
                     {"returns": noise(100) + [None]}, {"returns": noise(100), "periods_per_year": 0},
                     {"returns": noise(100), "n_trials": 0}, {"returns": noise(100), "n_trials": 2.5},
                     {"returns": noise(100), "trial_sharpes": [0.1] * (O.MAX_TRIAL_SHARPES + 1)},
                     {"returns": noise(100), "matrix": [[0.0] * (O.MAX_MATRIX_COLS + 1)]},
                     {"returns": noise(100), "matrix": [[0.0]] * (O.MAX_MATRIX_ROWS + 1)},
                     {"returns": [0.01] * 100}, []):
            with self.assertRaises(ValueError, msg=str(body)[:80]):
                O.h_overfit(body)

    def test_route_documented(self):
        self.assertEqual(apidoc.audit([O]), [])
        self.assertIn(r"^/api/overfit$", {p for p, _ in O.ROUTES_POST})
        self.assertEqual(O.ROUTES_GET, [])


if __name__ == "__main__":
    unittest.main()
