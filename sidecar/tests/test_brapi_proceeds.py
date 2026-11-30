"""brapi cash proceeds are restated to current shares exactly once (v5): brapi's `rate` is already restated, its
`rawRate` (includeRaw) is the declared amount. Numbers from live answers of 2026-11-29 (MGLU3, ITUB4)."""

import _isolation  # noqa: F401

import unittest

from personalbb_worker.sources import brapi

MGLU3_EVENTS = [{"date": d, "factor": f, "label": lbl} for d, f, lbl in (
    ("2025-12-29", 1.05, "BONIFICACAO"), ("2024-05-24", 0.1, "GRUPAMENTO"), ("2020-10-13", 4, "DESDOBRAMENTO"),
    ("2019-08-05", 8, "DESDOBRAMENTO"), ("2017-09-04", 8, "DESDOBRAMENTO"), ("2015-09-30", 0.125, "GRUPAMENTO"))]


class ProceedsTest(unittest.TestCase):
    def test_brapi_rate_alone_is_not_divided_again(self):
        d = {"ex_date": "2017-04-25", "rate": 0.037844549725}
        out = brapi.proceeds_current_units([d], MGLU3_EVENTS)[0]
        self.assertAlmostEqual(out["rate"], 0.037844549725, places=12)
        self.assertAlmostEqual(out["share_factor"], 26.88, places=9)
        self.assertAlmostEqual(out["rate_declared"], 1.0173, places=4)   # estimate: rate × our factor
        self.assertEqual(out["rate_basis"], "brapi")

    def test_declared_amount_restated_once_with_our_factors(self):
        d = {"ex_date": "2017-04-25", "rate": 0.037844549725, "rate_raw": 1.017261496617}
        out = brapi.proceeds_current_units([d], MGLU3_EVENTS)[0]
        self.assertAlmostEqual(out["rate"], 1.017261496617 / 26.88, places=12)
        self.assertAlmostEqual(out["rate"], 0.037844549725, places=9)      # agrees with brapi when factors agree
        self.assertEqual(out["rate_declared"], 1.017261496617)
        self.assertNotIn("rate_basis", out)

    def test_our_corrections_win_over_brapis_factor(self):
        # ITUB4: the 2007 split (factor 2) is listed on its first ex session; MISDATED_EVENTS moves it to the last
        # cum session 2007-09-28, so a proceed with that cum date is per old share (B3 quotes, corpus C10-B4).
        events = [brapi.share_event_item({"lastDatePrior": "2007-10-01", "factor": 2, "label": "DESDOBRAMENTO",
                                          "isinCode": "BRITUBACNPR1"})]
        d = {"ex_date": "2007-09-28", "rate": 0.006, "rate_raw": 0.012}
        out = brapi.proceeds_current_units([d], events)[0]
        self.assertAlmostEqual(out["rate"], 0.006, places=12)
        self.assertEqual(out["share_factor"], 2.0)

    def test_no_event_after_leaves_the_amount_alone(self):
        d = {"ex_date": "2026-01-10", "rate": 0.5, "rate_raw": 0.5}
        self.assertEqual(brapi.proceeds_current_units([d], MGLU3_EVENTS)[0]["rate"], 0.5)
        d = {"ex_date": "2026-01-10", "rate": 0.5}
        self.assertEqual(brapi.proceeds_current_units([d], MGLU3_EVENTS), [d])

    def test_ingest_uses_it(self):
        payload = {"results": [{"symbol": "MGLU3", "historicalDataPrice": [], "dividendsData": {
            "cashDividends": [{"lastDatePrior": "2017-04-25T03:00:00.000Z", "rate": 0.037844549725, "label": "DIVIDENDO"}],
            "stockDividends": [{"lastDatePrior": e["date"] + "T03:00:00.000Z", "factor": e["factor"], "label": e["label"]}
                               for e in MGLU3_EVENTS]}}]}
        out = brapi._ingest("ZZTEST3", "max", payload)
        self.assertAlmostEqual(out["dividends"][0]["rate"], 0.037844549725, places=12)


if __name__ == "__main__":
    unittest.main()
