"""RVC / RVH (rvc.py): statistics by hand, null handling and metric validation. No network."""

import math
import unittest
from unittest import mock

import _isolation  # noqa: F401

from personalbb_worker import config, rvc


def payload(rows, missing=()):
    """A COMP payload with just what rvc reads; the first row is the company."""
    rows = [{"role": "target" if i == 0 else "peer", "notes": [], **r} for i, r in enumerate(rows)]
    return {"ticker": rows[0]["ticker"], "target": rows[0], "rows": rows, "missing": list(missing),
            "metrics": [{"key": k} for k in ("price", "market_cap", "pe", "roe")], "source": "test"}


class Stats(unittest.TestCase):
    def test_ols_r2_and_residual_z(self):
        # x = 1..4, y = 2,4,5,8: Sxx = 5, Sxy = 9.5 -> b = 1.9, a = 0; SSres = 0.7, SStot = 18.75
        f = rvc.fit([1, 2, 3, 4], [2, 4, 5, 8])
        self.assertAlmostEqual(f["b"], 1.9)
        self.assertAlmostEqual(f["a"], 0.0)
        self.assertAlmostEqual(f["r2"], 1 - 0.7 / 18.75)
        self.assertAlmostEqual(f["s"], math.sqrt(0.35))
        r = rvc.residual(f, 5, 11)
        self.assertAlmostEqual(r["fitted"], 9.5)
        self.assertAlmostEqual(r["residual"], 1.5)
        self.assertAlmostEqual(r["z"], 1.5 / math.sqrt(0.35))

    def test_no_fit_and_exact_fit(self):
        self.assertIsNone(rvc.fit([1, 2], [1, 2]))
        self.assertIsNone(rvc.fit([3, 3, 3], [1, 2, 3]))
        self.assertIsNone(rvc.residual(rvc.fit([1, 2, 3], [1, 2, 3]), 4, 9)["z"])
        self.assertIsNone(rvc.fit([1, 2, 3], [5, 5, 5])["r2"])

    def test_percentile_quartiles_and_bins(self):
        v = [1, 2, 3, 4, 5, 6, 7, 8]
        self.assertEqual(rvc.percentile(v, 3), 31.25)  # (2 below + 0.5) / 8
        self.assertEqual(rvc.percentile(v, 100), 100)
        self.assertIsNone(rvc.percentile(v, None))
        self.assertEqual(rvc.quartiles(v), (2.75, 4.5, 6.25))
        hist, rule = rvc.bins(v)  # h = 2·3.5/2 = 3.5, range 7 -> 2 bins
        self.assertEqual((rule["rule"], rule["count"], rule["width"]), ("freedman-diaconis", 2, 3.5))
        self.assertEqual([b["count"] for b in hist], [4, 4])

    def test_bins_degenerate(self):
        hist, rule = rvc.bins([2, 2, 2])
        self.assertEqual((hist[0]["count"], rule["count"]), (3, 1))
        self.assertEqual(rvc.bins([])[0], [])
        hist, rule = rvc.bins([1, 1, 1, 1, 1, 9])  # IQR 0
        self.assertEqual(rule["rule"], "sturges")
        self.assertEqual(sum(b["count"] for b in hist), 6)

    def test_outliers(self):
        self.assertEqual(rvc.outliers([1, 2, 3, 4, 50]), [False, False, False, False, True])
        self.assertEqual(rvc.outliers([1, 1, 1, 9]), [False] * 4)


class Views(unittest.TestCase):
    def test_scatter_drops_nulls_and_keeps_company_out_of_the_fit(self):
        d = payload([{"ticker": "AAA3", "roe": 5, "pe": 100}, {"ticker": "B", "roe": 1, "pe": 2}, {"ticker": "C", "roe": 2, "pe": 4},
                     {"ticker": "D", "roe": 3, "pe": 6}, {"ticker": "E", "roe": None, "pe": 1},
                     {"ticker": "F", "roe": 2, "pe": None, "notes": ["pe: valor não significativo (-3.00) -> nulo"]}], ["G"])
        out = rvc.scatter(d, "industry", "roe", "pe")
        self.assertEqual(out["dropped"], {"no_data": 1, "missing_x": 1, "not_meaningful_y": 1})
        self.assertEqual([p["ticker"] for p in out["points"]], ["AAA3", "B", "C", "D"])
        self.assertEqual(out["n_peers"], 3)
        self.assertAlmostEqual(out["fit"]["b"], 2)
        self.assertAlmostEqual(out["residual"]["residual"], 90)
        self.assertIsNone(out["log_fit"])
        self.assertEqual({m["key"] for m in out["metrics"]}, {"market_cap", "pe", "roe"})

    def test_company_without_a_value(self):
        d = payload([{"ticker": "AAA3", "roe": None, "pe": 3}] + [{"ticker": f"P{i}", "roe": i, "pe": i} for i in range(1, 5)])
        out = rvc.scatter(d, "industry", "roe", "pe")
        self.assertIsNone(out["residual"])
        self.assertIsNone(out["company"]["x"])

    def test_log_fit_for_size_and_trim(self):
        rows = [{"ticker": "AAA3", "market_cap": math.e ** 2, "pe": 7}]
        rows += [{"ticker": f"P{i}", "market_cap": math.e ** i, "pe": 2 * i + 1} for i in range(1, 6)]
        out = rvc.scatter(payload(rows), "industry", "market_cap", "pe")
        self.assertAlmostEqual(out["log_fit"]["b"], 2)
        self.assertAlmostEqual(out["log_residual"]["residual"], 2)
        rows.append({"ticker": "BIG", "market_cap": 10.0, "pe": 500})
        flagged = rvc.scatter(payload(rows), "industry", "market_cap", "pe")
        trimmed = rvc.scatter(payload(rows), "industry", "market_cap", "pe", trim=True)
        self.assertTrue(next(p for p in flagged["points"] if p["ticker"] == "BIG")["outlier"])
        self.assertEqual((flagged["n_peers"], trimmed["n_peers"]), (7 - 1, 5))

    def test_histogram(self):
        d = payload([{"ticker": "AAA3", "pe": 3}] + [{"ticker": f"P{i}", "pe": i} for i in (1, 2, 3, 4, 5)] + [{"ticker": "N", "pe": None}])
        out = rvc.histogram(d, "sector", "pe")
        self.assertEqual((out["n_peers"], out["median"], out["mean"], out["q1"], out["q3"]), (5, 3, 3, 2, 4))
        self.assertEqual(out["percentile"], 50)
        self.assertEqual(out["dropped"], {"missing": 1})
        self.assertEqual(sum(b["count"] for b in out["bins"]), 5)


class Routes(unittest.TestCase):
    def test_metric_validation_before_any_fetch(self):
        with mock.patch.object(rvc, "load") as load:
            for q in ({"x": "price"}, {"y": "recommendation"}, {"x": "nope"}):
                with self.assertRaises(ValueError):
                    rvc.h_rvc(q, "PETR4")
            with self.assertRaises(ValueError):
                rvc.h_rvh({"metric": "target_mean"}, "PETR4")
        load.assert_not_called()

    def test_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            out = rvc.h_rvc({"x": "roe", "y": "pvp"}, "DEMO3")
            self.assertTrue(out["fixture"])
            self.assertIsNotNone(out["fit"])
            self.assertTrue(rvc.h_rvh({"metric": "market_cap", "peers": "sector"}, "DEMO3")["bins"])

    def test_source_choice(self):
        d = payload([{"ticker": "PETR4"}])
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(rvc.comps, "comps", side_effect=LookupError("sem token")) as pro, \
                mock.patch.object(rvc.compfree, "view", return_value=d) as tv:
            self.assertEqual(rvc.load("PETR4", {})[1], "industry")
            pro.assert_not_called()
            out, _ = rvc.load("PETR4", {"peers": "sector"})
            self.assertIn("sem token", out["errors"][0])
            rvc.load("PETR4", {"peers": "PRIO3,XOM.US"})
            self.assertEqual(tv.call_args.args[1]["ccy"], "USD")
            self.assertEqual(pro.call_count, 1)


if __name__ == "__main__":
    unittest.main()
