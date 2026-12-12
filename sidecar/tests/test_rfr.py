"""RFR: central-bank feed parsers (trimmed live samples of 2026-12-12), the per-rate summary and the routes (fixtures)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from unittest import mock

from personalbb_worker import config, rfr
from personalbb_worker.net import SourceError
from personalbb_worker.sources import rfr_feeds as F

ECB_CSV = """KEY,FREQ,BENCHMARK_ITEM,DATA_TYPE_EST,TIME_PERIOD,OBS_VALUE,OBS_STATUS
EST.B.EU000A2X2A25.WT,B,EU000A2X2A25,WT,2026-12-09,2.444,A
EST.B.EU000A2X2A25.WT,B,EU000A2X2A25,WT,2026-12-08,2.446,A
EST.B.EU000A2X2A25.WT,B,EU000A2X2A25,WT,2026-12-10,,A
"""
IADB = """DATE,IUDSOIA,IUDBEDR
08 Dec 2026,3.9856,4
09 Dec 2026,3.9856,4
10 Dec 2026,,4
"""
SNB = '﻿"CubeId";"snbgwdzid"\n"PublishingDate";"2026-12-07 10:00"\n\n"Date";"D0";"Value"\n' \
      '"2026-12-01";"LZ";"0"\n"2026-12-01";"SARON";"-0.04"\n"2026-12-02";"SARON";"-0.041"\n"2026-12-02";"ENG";""\n'
VALET = {"observations": [{"d": "2026-12-10", "AVG.INTWO": {"v": "2.7500"}}, {"d": "2026-12-09", "AVG.INTWO": {"v": "2.5000"}},
                          {"d": "2026-12-08", "AVG.INTWO": {}}]}
BOJ = {"STATUS": 200, "MESSAGE": "Successfully completed", "RESULTSET": [{"SERIES_CODE": "STRDCLUCON", "VALUES": {
    "SURVEY_DATES": [20261101, 20261102, 20261104], "VALUES": [None, 1.227, 1.228]}}]}
NYFED = {"refRates": [{"effectiveDate": "2026-12-10", "type": "EFFR", "percentRate": 4.14, "targetRateFrom": 4.00, "targetRateTo": 4.25},
                      {"effectiveDate": "2026-12-09", "type": "EFFR", "percentRate": 3.89, "targetRateFrom": 3.75, "targetRateTo": 4.00}]}


class Parsers(unittest.TestCase):
    def test_ecb(self):
        self.assertEqual(F.parse_ecb_csv(ECB_CSV), [("2026-12-08", 2.446), ("2026-12-09", 2.444)])
        with self.assertRaises(SourceError):
            F.parse_ecb_csv("A,B\n1,2\n")

    def test_iadb(self):
        got = F.parse_iadb(IADB)
        self.assertEqual(got["IUDSOIA"], [("2026-12-08", 3.9856), ("2026-12-09", 3.9856)])
        self.assertEqual(len(got["IUDBEDR"]), 3)
        with self.assertRaises(SourceError):
            F.parse_iadb("<html>error</html>")

    def test_snb(self):
        got = F.parse_snb_cube(SNB)
        self.assertEqual(got["SARON"], [("2026-12-01", -0.04), ("2026-12-02", -0.041)])
        self.assertEqual(got["LZ"], [("2026-12-01", 0.0)])
        self.assertNotIn("ENG", got)

    def test_valet_boj_nyfed(self):
        self.assertEqual(F.parse_valet(VALET, "AVG.INTWO"), [("2026-12-09", 2.5), ("2026-12-10", 2.75)])
        self.assertEqual(F.parse_boj(BOJ, "STRDCLUCON"), [("2026-11-02", 1.227), ("2026-11-04", 1.228)])
        with self.assertRaises(SourceError):
            F.parse_boj({"STATUS": 400, "MESSAGE": "bad"}, "X")
        rows = F.parse_nyfed(NYFED)
        self.assertEqual([r["date"] for r in rows], ["2026-12-09", "2026-12-10"])
        self.assertEqual(rows[-1]["target_to"], 4.25)
        with self.assertRaises(ValueError):
            F.nyfed("LIBOR", 5)


class Summary(unittest.TestCase):
    def test_changes_policy_and_average(self):
        pts = [("2025-12-10", 4.0), ("2026-11-09", 4.1), ("2026-12-03", 4.2), ("2026-12-09", 4.3), ("2026-12-10", 4.35)]
        s = rfr.summarize(pts, 360, [("2026-01-01", 4.25)], policy_is_steps=True)
        self.assertEqual(s["date"], "2026-12-10")
        self.assertAlmostEqual(s["d1D"], 5.0, places=9)
        self.assertAlmostEqual(s["d1W"], 15.0, places=9)      # vs 2026-12-03
        self.assertAlmostEqual(s["d1Y"], 35.0, places=9)      # vs 2025-12-10
        self.assertEqual(s["policy"], 4.25)
        self.assertAlmostEqual(s["spread_bp"], 10.0, places=9)
        # 1M window 2026-11-11 .. 2026-12-11: 22 days at 4.1, 6 at 4.2, 1 at 4.3, 1 at 4.35 (ACT/360)
        f = (1 + 0.041 * 22 / 360) * (1 + 0.042 * 6 / 360) * (1 + 0.043 / 360) * (1 + 0.0435 / 360)
        self.assertAlmostEqual(s["avg1M"], (f - 1) * 360 / 30 * 100, places=9)
        self.assertIsNotNone(s["avg6M"])   # the first fixing (2025-12-10) is before the 6M window

    def test_step_value(self):
        changes = [("2026-06-17", 2.25), ("2026-09-16", 2.5)]
        self.assertEqual(rfr.step_value(changes, "2026-09-15"), 2.25)
        self.assertEqual(rfr.step_value(changes, "2026-12-10"), 2.5)
        self.assertIsNone(rfr.step_value(changes, "2026-01-01"))

    def test_empty(self):
        self.assertEqual(rfr.summarize([], 360), {"date": None, "last": None})


class Routes(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_rfr(self):
        r = rfr.h_rfr({})
        ids = [x["id"] for x in r["rows"]]
        self.assertEqual(ids, list(rfr.RATES))
        aonia = next(x for x in r["rows"] if x["id"] == "AONIA")
        self.assertFalse(aonia["available"])
        sofr = next(x for x in r["rows"] if x["id"] == "SOFR")
        self.assertIsNotNone(sofr["avg3M"])
        self.assertEqual(sofr["basis"], "ACT/360")
        cdi = next(x for x in r["rows"] if x["id"] == "CDI")
        self.assertEqual(cdi["basis"], "DU/252")
        with self.assertRaises(ValueError):
            rfr.h_rfr({"ids": "LIBOR"})

    def test_history_and_mm(self):
        h = rfr.h_rfr_history({"id": "estr", "years": "1"})
        self.assertTrue(h["points"])
        self.assertEqual(len(h["policy"]), len(h["points"]))
        with self.assertRaises(ValueError):
            rfr.h_rfr_history({"id": "AONIA"})
        m = rfr.h_mm({})
        self.assertEqual([x["country"] for x in m["rows"]], ["US", "EA", "UK", "JP", "CH", "CA", "BR"])
        us = m["rows"][0]
        self.assertIsNotNone(us["y10"])
        self.assertIsNotNone(us["slope_2s10s_bp"])


if __name__ == "__main__":
    unittest.main()
