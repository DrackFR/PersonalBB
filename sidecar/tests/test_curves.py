"""CURVE / YIELDS: file parsers (Treasury, MoF, BoE, ECB YC), comparisons, breakeven and the BR curve.

No network: CSV snippets are trimmed copies of the official files (2026-10); the BR curve runs on session B's
fixture DI1 term structure and fixture Tesouro titles (fixtures mode)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, curves as K, store
from personalbb_worker.sources import ecb, jgb_boe, ust

UST_NOMINAL = ('Date,"1 Mo","1.5 Month","2 Mo","3 Mo","4 Mo","6 Mo","1 Yr","2 Yr","3 Yr","5 Yr","7 Yr","10 Yr","20 Yr","30 Yr"\n'
               "10/27/2026,4.10,4.11,4.18,4.22,4.31,4.34,4.50,4.70,4.80,4.82,4.91,4.99,5.34,5.30\n"
               "10/26/2026,4.11,4.13,4.18,4.22,4.32,4.35,4.47,4.68,4.79,4.84,4.91,5.00,5.35,5.31\n"
               "09/25/2026,4.04,4.14,4.20,4.24,4.32,4.33,4.50,4.81,4.94,4.98,5.06,5.17,5.54,5.49\n")
UST_REAL = 'Date,"5 YR","7 YR","10 YR","20 YR","30 YR"\n10/27/2026,2.37,2.50,2.64,2.91,3.05\n'
UST_2025 = ('Date,"1 Mo","2 Mo","3 Mo","4 Mo","6 Mo","1 Yr","2 Yr","3 Yr","5 Yr","7 Yr","10 Yr","20 Yr","30 Yr"\n'
            "10/27/2025,3.09,3.10,3.89,3.88,3.73,3.59,3.48,3.50,3.61,3.81,4.01,4.55,4.57\n")
MOF = ("Interest Rate (October 2026),,,,,,,,,,,,,,,(Unit : %)\nDate,1Y,2Y,3Y,4Y,5Y,6Y,7Y,8Y,9Y,10Y,15Y,20Y,25Y,30Y,40Y\n"
       "2026/10/1,1.668,1.939,2.077,2.274,2.407,2.534,2.657,2.82,2.952,3.092,3.62,3.91,4.154,4.122,4.125\n"
       "2026/10/27,1.6,1.888,2.0,2.2,2.3,2.4,2.5,2.6,2.7,2.829,3.4,3.7,3.9,3.95,4.0\n,,,,,,,,,,,,,,,\n"
       '"  If you cannot download the latest csv data, please clear the browser\'s cache and download again.",,,,,,,,,,,,,,,\n')
BOE = "DATE,IUDSNZC,IUDMNZC\n22 Oct 2026,4.9294,5.312\n23 Oct 2026,4.9613,5.3475\n"
ECB_YC = {"dataSets": [{"series": {"0:0:0:0:0:0:0": {"observations": {"0": [3.3694, 0, 0, None, None], "1": [3.3735, 0, 0, None, None]}},
                                   "0:0:0:0:0:0:1": {"observations": {"0": [3.0253, 0, 0, None, None], "1": [3.0254, 0, 0, None, None]}}}}],
          "structure": {"dimensions": {
              "series": [{"id": "FREQ", "values": [{"id": "B"}]}, {"id": "REF_AREA", "values": [{"id": "U2"}]}, {"id": "CURRENCY", "values": [{"id": "EUR"}]},
                         {"id": "PROVIDER_FM", "values": [{"id": "4F"}]}, {"id": "INSTRUMENT_FM", "values": [{"id": "G_N_A"}]},
                         {"id": "PROVIDER_FM_ID", "values": [{"id": "SV_C_YM"}]},
                         {"id": "DATA_TYPE_FM", "values": [{"id": "SR_10Y", "name": "10-year"}, {"id": "SR_2Y", "name": "2-year"}]}],
              "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2026-10-23"}, {"id": "2026-10-26"}]}]}}}


class ParseTest(unittest.TestCase):
    def test_treasury_csv(self):
        p = ust.parse(UST_NOMINAL)
        self.assertEqual(p["tenors"][1], ["1.5 Month", 0.125])
        self.assertEqual(p["tenors"][-1], ["30 Yr", 30.0])
        self.assertEqual(list(p["rows"])[0], "2026-09-25")  # sorted ascending
        self.assertEqual(p["rows"]["2026-10-27"][11], 4.99)
        self.assertEqual(ust.tenor_years("10 YR"), 10.0)

    def test_mof_and_boe(self):
        j = jgb_boe.parse_mof(MOF)
        self.assertEqual(j["tenors"][9], ["10Y", 10.0])
        self.assertEqual(list(j["rows"]), ["2026-10-01", "2026-10-27"])
        b = jgb_boe.parse_boe(BOE)
        self.assertEqual(b["tenors"], [["IUDSNZC", 5.0], ["IUDMNZC", 10.0]])
        self.assertEqual(b["rows"]["2026-10-23"], [4.9613, 5.3475])

    def test_ecb_yield_curve(self):
        with mock.patch.object(ecb, "_get", return_value=ECB_YC):
            yc = ecb.yield_curve(date(2026, 10, 1))
        self.assertEqual(yc["10Y"], {"2026-10-23": 3.3694, "2026-10-26": 3.3735})
        self.assertEqual(set(yc), {"10Y", "2Y"})


class MathTest(unittest.TestCase):
    def test_compare_table_and_breakeven(self):
        n = ust.parse(UST_NOMINAL)
        r = ust.parse(UST_REAL)
        t = K.compare_table(n["tenors"], n["rows"], r)
        self.assertEqual((t["date"], t["compare"]["1D"], t["compare"]["1M"]), ("2026-10-27", "2026-10-26", "2026-09-25"))
        ten = next(x for x in t["tenors"] if x["tenor"] == "10 Yr")
        self.assertAlmostEqual(ten["d1D"], -1.0)
        self.assertAlmostEqual(ten["d1M"], -18.0)
        self.assertIsNone(ten["d1Y"])  # no row a year back in this snippet
        self.assertAlmostEqual(ten["bei"], 4.99 - 2.64)
        self.assertNotIn("bei", next(x for x in t["tenors"] if x["tenor"] == "2 Yr"))
        self.assertAlmostEqual(K.breakeven(14.88, 8.03), (1.1488 / 1.0803 - 1) * 100)

    def test_us_years_with_different_tenors(self):
        tables = {("nominal", date.today().year): ust.parse(UST_NOMINAL), ("nominal", date.today().year - 1): ust.parse(UST_2025),
                  ("real", date.today().year): ust.parse(UST_REAL), ("real", date.today().year - 1): ust.parse(UST_REAL)}
        store.db().execute("DELETE FROM kv WHERE k LIKE 'curve:%'")
        store.db().commit()
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(ust, "year", side_effect=lambda k, y: tables[(k, y)]):
            m, _, _ = K._ust_merged("nominal")
        self.assertEqual(len(m["tenors"]), 14)
        self.assertIsNone(m["rows"]["2025-10-27"][1])  # 2025 had no 1.5-month bill
        self.assertEqual(m["rows"]["2025-10-27"][2], 3.10)


class FixtureTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "fixtures")
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def test_br_curve(self):
        c = K.h_curve({}, "br")
        self.assertTrue(c["fixture"])
        self.assertTrue(c["di"])
        self.assertEqual([r["du"] for r in c["di"]], sorted(r["du"] for r in c["di"]))
        reals = [r for r in c["titles"] if r["kind"] in ("NTN-B", "NTN-B-P")]
        for r in reals:
            if r["beyond_di"]:
                self.assertIsNone(r.get("bei"))
            elif r["di"] is not None:
                self.assertAlmostEqual(r["bei"], K.breakeven(r["di"], r["rate"]))
        self.assertTrue(all("spread_bp" in r for r in c["titles"] if r["kind"] in ("LTN", "NTN-F")))

    def test_yields_and_validation(self):
        y = K.h_yields({})
        self.assertEqual([r["country"] for r in y["rows"]], ["US", "EU", "BR"])
        self.assertTrue(y["fixture"])
        self.assertIsNotNone(y["rows"][-1]["y2"])
        self.assertRaises(ValueError, K.h_curve, {}, "JP")
        self.assertTrue(K.h_curve({}, "US")["tenors"])


if __name__ == "__main__":
    unittest.main()
