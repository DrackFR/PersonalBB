"""IFS AIR / AUTO / RETAIL: parsers, changes, the EU tables and the fixtures route (offline)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import json
import re
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, indstats
from personalbb_worker.net import SourceError
from personalbb_worker.sources import industry

# text runs of one row of the ACEA October 2026 table, split where the PDF splits them (mid-number)
GERMANY = ["Germany 94,086 52,425 +79.5 28,499 30,946 -7.9 67,432 70,65", "2 -4.6 2,077 942 +120.5 38,516 64,706 -40.5 23,882 30,462 -21",
           ".6 254,492 250,133 +1.7"]
UNION = ("EUROPEAN UNION 279,799 173,309 +61.4 102,301 96,625 +5.9 3 16,940 316,010 +0.3 30,260 29,592 +2.3 "
         "158,970 226,323 -29. 8 51,177 73,845 -30.7 939,447 915,704 +2.6")
SPAIN = "Spain 16,425 9,065 +81.2 14,619 12,628 +15.8 43,314 42,001 + 3.1 4,396 5,412 -18.8 17,131 22,219 -22.9 2,602 5,459 -52.3 9 8,487 96,784 +1.8"


class Acea(unittest.TestCase):
    def test_rows_split_by_checking_the_percentage(self):
        got = industry.parse_row("".join(GERMANY))
        self.assertEqual(got, {"name": "Germany", "bev": (94086, 52425), "phev": (28499, 30946), "total": (254492, 250133)})
        self.assertEqual(industry.parse_row(UNION)["total"], (939447, 915704))
        self.assertEqual(industry.parse_row(SPAIN)["total"], (98487, 96784))
        self.assertIsNone(industry.parse_row("Includes full and mild hybrids"))
        self.assertIsNone(industry.split_pair("1234", 5.0))

    def test_the_two_tables_are_found_by_their_headings(self):
        def page(n, kind):
            head = ["NEW CAR REGISTRATIONS BY MARKET AND POWER SOURCE", kind, "BATTERY ELECTRIC"]
            runs = [(n, 800 - 10 * i, 75, t) for i, t in enumerate(head)]
            return runs + [(n, 300, 75 + 300 * i, t) for i, t in enumerate(GERMANY)]
        with mock.patch.object(industry.pdftext, "extract", return_value=page(2, "MONTHLY") + page(3, "YEAR-TO-DATE")):
            got = industry.parse_acea(b"%PDF")
        self.assertEqual([r["name"] for r in got["month"]], ["Germany"])
        self.assertEqual(got["ytd"][0]["total"], (254492, 250133))
        with mock.patch.object(industry.pdftext, "extract", return_value=[]), self.assertRaises(SourceError):
            industry.parse_acea(b"%PDF")

    def test_release_months_and_history(self):
        self.assertEqual(industry.acea_months(date(2026, 12, 12), 2), [(2026, 10), (2026, 9)])
        self.assertEqual(industry.acea_months(date(2027, 1, 25), 2), [(2026, 12), (2026, 11)])
        row = {"name": "EUROPEAN UNION", "bev": (200, 100), "phev": (50, 40), "total": (1000, 800)}
        got = indstats.eu_blocks({(2026, 10): {"month": [row]}})
        eu = got["series"][0]
        self.assertEqual(eu["points"], [["2025-10-01", 0.8], ["2026-10-01", 1.0]])
        self.assertAlmostEqual(eu["yoy"], 0.25)
        bev = next(s for s in got["series"] if s["id"] == "eu_bev")
        self.assertAlmostEqual(bev["last"][1], 0.2)
        self.assertTrue(bev["computed"])
        self.assertEqual(got["table"]["rows"][0]["bev_share"], 0.2)


class Parsers(unittest.TestCase):
    def test_bts_and_sgs(self):
        got = industry.parse_bts([{"date": "2026-02-01T00:00:00", "auto_sales": "2"}, {"date": "2026-01-01T00:00:00", "auto_sales": "1"}])
        self.assertEqual(got["autos"], [["2026-01-01", 1.0], ["2026-02-01", 2.0]])
        self.assertEqual(got["pax_total"], [])
        with self.assertRaises(SourceError):
            industry.parse_bts([])
        self.assertEqual(industry.parse_sgs([{"data": "01/11/2026", "valor": "229652"}, {"data": "x"}]), [["2026-11-01", 229652.0]])
        with self.assertRaises(SourceError):
            industry.parse_sgs({"erro": 1})

    def test_changes(self):
        got = indstats.summary([["2025-03-01", 100.0], ["2026-02-01", None], ["2026-03-01", 110.0]])
        self.assertAlmostEqual(got["yoy"], 0.1)
        self.assertAlmostEqual(got["pop"], 0.1)
        self.assertEqual(indstats.summary([])["last"], None)
        self.assertIsNone(indstats.summary([["2026-03-01", 1.0]])["yoy"])
        self.assertAlmostEqual(indstats.summary([["2025-03-01", 0.80], ["2026-03-01", 0.83]], share=True)["yoy"], 0.03)


class Route(unittest.TestCase):
    def test_fixtures_pages_and_unknown_page(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            for page in ("air", "auto", "retail"):
                got = indstats.h_page({}, page)
                self.assertTrue(got["fixture"])
                self.assertTrue(all(b["series"] for b in got["blocks"]))
                json.dumps(got)
            self.assertEqual(indstats.h_page({}, "air")["blocks"], indstats.h_page({}, "air")["blocks"])
        with self.assertRaises(LookupError):
            indstats.h_page({}, "steel")
        self.assertTrue(re.match(indstats.ROUTES_GET[0][0], "/api/indstats/retail"))

    def test_a_failing_source_keeps_the_others(self):
        def boom():
            raise SourceError("BTS", "HTTP 503")
        got = indstats._block("us", "a", "b", "BTS", "u", boom)
        self.assertIn("503", got["error"])
        self.assertEqual(got["series"], [])


if __name__ == "__main__":
    unittest.main()
