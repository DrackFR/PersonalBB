"""BARG: AMS series, week-on-week / year-ago / 3-year-average math, routes in fixtures mode."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import barge, config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import ams_transport as ams


class MathTests(unittest.TestCase):
    def test_series_skips_rows_without_a_value(self):
        rows = [{"date": "2026-12-08T00:00:00.000", "location": "St. Louis", "rate": "500"},
                {"date": "2026-12-01T00:00:00.000", "location": "St. Louis", "rate": "490.5"},
                {"date": "2026-12-08T00:00:00.000", "location": "Cincinnati"}]
        self.assertEqual(ams.series(rows, "location", "rate"), {"St. Louis": [("2026-12-01", 490.5), ("2026-12-08", 500.0)]})

    def test_stats_against_a_year_ago_and_the_three_year_average(self):
        last = date(2026, 12, 8)
        series = [((last - timedelta(days=364 * k)).isoformat(), v) for k, v in ((3, 300.0), (2, 330.0), (1, 360.0))]
        series += [((last - timedelta(days=7)).isoformat(), 480.0), (last.isoformat(), 495.0)]
        got = barge.stats(series)
        self.assertEqual(got["change"], 15.0)
        self.assertEqual(got["year_ago"], 360.0)
        self.assertAlmostEqual(got["yoy"], 0.375)
        self.assertEqual(got["avg3"], 330.0)
        self.assertAlmostEqual(got["vs_avg3"], 0.5)
        self.assertEqual(got["percentile"], 1.0)
        short = barge.stats(series[-2:])
        self.assertIsNone(short["avg3"])
        self.assertIsNone(short["year_ago"])
        self.assertIsNone(barge.stats([]))

    def test_basis_averages_the_bids_of_a_market_in_a_week(self):
        rows = [{"market_name": "Gulf", "date": "2026-12-04T00:00:00.000", "basis": "1.00"},
                {"market_name": "Gulf", "date": "2026-12-04T00:00:00.000", "basis": "1.50"},
                {"market_name": "Gulf", "date": "2026-12-04T00:00:00.000", "basis": "n/a"}]
        self.assertEqual(barge.basis_series(rows), {"Gulf": [("2026-12-04", 1.25)]})

    def test_query_url(self):
        url = ams.url("basis", date(2023, 1, 1), "commodity = 'Corn'")
        self.assertIn("v85y-3hep.json?", url)
        self.assertIn("commodity", url)
        with self.assertRaises(ValueError):
            ams.rows("nope", 1)


class RouteTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(config, "MODE", "fixtures")
        patch.start()
        self.addCleanup(patch.stop)

    def test_rates_basis_and_brazil(self):
        got = barge.rates({})
        self.assertEqual(len(got["spot"]), len(ams.LOCATIONS))
        self.assertTrue(got["ton"] and got["pnw"])
        self.assertEqual(set(got["curve"][0]), {"name", "spot", "fwd1", "fwd3"})
        basis = barge.basis({"commodity": "Corn", "years": "1"})
        self.assertTrue(basis["markets"])
        brazil = barge.brazil({})
        self.assertTrue(brazil["ocean"] and brazil["truck"])
        with self.assertRaises(ValueError):
            barge.rates({"years": "40"})
        with self.assertRaises(ValueError):
            barge.basis({"commodity": "Corn' OR 1=1"})

    def test_one_failing_dataset_is_reported_and_the_rest_stays(self):
        real = ams.rows

        def flaky(dataset, years, extra=""):
            if dataset == "pnw":
                raise SourceError(ams.SOURCE, "fora do ar")
            return real(dataset, years, extra)

        with mock.patch.object(ams, "rows", flaky):
            got = barge.rates({})
        self.assertEqual(got["pnw"], [])
        self.assertTrue(got["errors"] and got["spot"])

        with mock.patch.object(ams, "rows", mock.Mock(side_effect=SourceError(ams.SOURCE, "fora do ar"))):
            with self.assertRaises(LookupError):
                barge.rates({})


if __name__ == "__main__":
    unittest.main()
