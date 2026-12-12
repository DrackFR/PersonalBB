import _isolation  # noqa: F401  (must be first: temp state/data dirs)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import desprofile

RES = {
    "assetProfile": {
        "country": "United States", "city": "Mountain View", "state": "CA", "fullTimeEmployees": 100,
        "companyOfficers": [{"name": "Mr. Sundar  Pichai", "title": "CEO & Director"}, {"name": "Dr. "},
                            {"name": "Ms. Ruth M. Porat", "title": "President"}, {"name": "A B"}, {"name": "C D"}],
        "overallRisk": 10,
    },
    "summaryDetail": {"currency": "USD", "trailingPE": {"raw": 20.0}},
    "defaultKeyStatistics": {"sharesOutstanding": {"raw": 1000}, "floatShares": {"raw": 1900},
                             "impliedSharesOutstanding": {"raw": 2000}, "shortPercentOfFloat": {"raw": 0.0149}},
    "price": {"regularMarketPrice": {"raw": 100.0}, "currency": "USD", "longName": "Alphabet Inc."},
    "earningsTrend": {"trend": [{"period": "0y", "endDate": "2026-12-31",
                                 "earningsEstimate": {"avg": {"raw": 5.0}, "earningsCurrency": "USD"}}]},
}


class BuildTest(unittest.TestCase):
    def build(self, res=RES):
        return desprofile.build(res, "2026-12-12T00:00:00+00:00", "GOOGL", "GOOGL", "US", date(2026, 12, 12))

    def test_profile_fields(self):
        d = self.build()
        self.assertEqual([o["name"] for o in d["officers"]], ["Sundar Pichai", "Ruth M. Porat", "A B"])
        self.assertEqual(d["country"], "US")
        self.assertEqual(d["pe"], 20.0)
        self.assertEqual(d["pe_est"], 20.0)
        self.assertAlmostEqual(d["short_pct"], 1.49)
        self.assertTrue(d["multi_share"])
        self.assertEqual(d["governance"], {"overallRisk": 10})

    def test_float_of_all_classes_is_left_out(self):
        self.assertIsNone(self.build()["float"])

    def test_missing_modules_give_nulls(self):
        d = self.build({})
        self.assertEqual(d["officers"], [])
        for k in ("pe", "pe_est", "eps_est", "market_cap", "beta", "multi_share", "earnings", "dividend_yield"):
            self.assertIsNone(d[k], k)

    def test_figi_failure_keeps_the_profile(self):
        with mock.patch.object(desprofile.yahoo, "summary_cached", return_value=(RES, "2026-12-12T00:00:00+00:00", False)), \
             mock.patch.object(desprofile.config, "MODE", "live"), \
             mock.patch.object(desprofile.secmaster, "_figi", side_effect=OSError("off")):
            d = desprofile.profile("GOOGL.US")
        self.assertIsNone(d["figi"])
        self.assertTrue(d["errors"])


if __name__ == "__main__":
    unittest.main()
