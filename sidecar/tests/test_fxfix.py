"""FXFIX: central-bank parsers, cross rates and gaps, the dollar index math, routes in fixtures mode."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, fxfix, fxrates
from personalbb_worker.net import SourceError
from personalbb_worker.sources import cbank_fixings as cbank

WEIGHTS_HTML = """<table><tr><th>Country or Region</th><th>2026</th><th>2025</th></tr>
<tr><td>*Australia</td><td>1.5</td><td>1.5</td></tr><tr><td>Euro Area</td><td>55.0</td><td>60.0</td></tr>
<tr><td>Japan</td><td>43.5</td><td>38.5</td></tr><tr><td>TOTAL</td><td>100</td><td>100</td></tr></table>"""


class ParserTests(unittest.TestCase):
    def test_boc_and_norges(self):
        boc = cbank.parse_boc({"observations": [{"d": "2026-12-11", "FXUSDCAD": {"v": "1.4000"}, "FXEURCAD": {"v": "1.5100"}, "FXMYRCAD": {}}]})
        self.assertEqual(boc, {"2026-12-11": {"USD": 1.4, "EUR": 1.51, "CAD": 1.0}})
        raw = ("FREQ;Frequency;BASE_CUR;Base Currency;QUOTE_CUR;UNIT_MULT;TIME_PERIOD;OBS_VALUE\n"
               "B;Business;USD;US dollar;NOK;0;2026-12-11;10,5\nB;Business;JPY;Yen;NOK;2;2026-12-11;6.8\n"
               "B;Business;I44;Index;NOK;0;2026-12-11;110\n").encode("utf-8")
        got = cbank.parse_norges(raw)["2026-12-11"]
        self.assertEqual(got["USD"], 10.5)
        self.assertAlmostEqual(got["JPY"], 0.068)
        self.assertNotIn("I44", got)

    def test_riksbank_leaves_stale_series_out(self):
        payload = [{"seriesId": "SEKUSDPMI", "date": "2026-12-11", "value": 10.9}, {"seriesId": "SEKEEKPMI", "date": "2011-01-01", "value": 1},
                   {"seriesId": "SEKETT", "date": "2026-12-11", "value": 1}]
        self.assertEqual(cbank.parse_riksbank(payload, date(2026, 12, 12)), {"2026-12-11": {"USD": 10.9, "SEK": 1.0}})

    def test_nbp_boe_and_fed(self):
        nbp = cbank.parse_nbp([{"effectiveDate": "2026-12-11", "rates": [{"code": "USD", "mid": 4.0}, {"code": "XDR", "mid": 5}]}])
        self.assertEqual(nbp, {"2026-12-11": {"USD": 4.0, "PLN": 1.0}})
        boe = cbank.parse_boe(b"DATE,XUDLUSS,XUDLERS\n10 Dec 2026,1.25,1.20\n11 Dec 2026,1.30,\n")
        self.assertAlmostEqual(fxfix.cross(boe["2026-12-10"], "GBPUSD"), 1.25)
        self.assertAlmostEqual(fxfix.cross(boe["2026-12-10"], "EURUSD"), 1.25 / 1.20)
        self.assertNotIn("EUR", boe["2026-12-11"])
        with self.assertRaises(SourceError):
            cbank.parse_boe(b"<html>")
        fed = cbank.from_fed({"DEXUSEU": [("2026-12-04", 1.10)], "DEXBZUS": [("2026-12-04", 5.5)]})["2026-12-04"]
        self.assertAlmostEqual(fxfix.cross(fed, "EURUSD"), 1.10)
        self.assertAlmostEqual(fxfix.cross(fed, "USDBRL"), 5.5)
        with self.assertRaises(SourceError):
            cbank.parse_nbp([])


class ComparisonTests(unittest.TestCase):
    def test_gap_only_between_values_of_the_same_date(self):
        got = fxfix.compare({"a": ("2026-12-11", 5.00), "b": ("2026-12-11", 5.01), "c": ("2026-12-04", 4.0)})
        self.assertEqual(got["date"], "2026-12-11")
        self.assertEqual(got["n"], 2)
        self.assertNotIn("c", got["gaps"])
        self.assertAlmostEqual(got["median"], 5.005)
        self.assertAlmostEqual(got["range_bp"], (5.01 - 5.00) / 5.005 * 1e4)
        alone = fxfix.compare({"a": ("2026-12-11", 5.0)})
        self.assertIsNone(alone["median"])
        self.assertIsNone(alone["range_bp"])

    def test_matrix_uses_the_reference_date_of_each_source(self):
        tables = {"a": {"2026-12-10": {"USD": 1.0, "EUR": 1.10}, "2026-12-11": {"USD": 1.0, "EUR": 1.11}},
                  "b": {"2026-12-11": {"USD": 4.0, "EUR": 4.44}}, "c": {"2026-12-12": {"USD": 1.0, "EUR": 1.3}},
                  "d": {"2026-12-04": {"USD": 1.0, "EUR": 1.0}}}
        row = fxfix.matrix_rows(tables, ["EURUSD", "USDXXX"])[0]
        self.assertEqual(row["date"], "2026-12-11")
        self.assertEqual(row["n"], 2)
        self.assertAlmostEqual(row["cells"]["a"]["value"], 1.11)
        self.assertIsNone(row["cells"]["d"]["gap_bp"])
        self.assertIsNone(row["cells"]["c"]["gap_bp"])

    def test_pair_history_summary(self):
        tables = {"a": {"2026-12-10": {"USD": 1.0, "BRL": 0.2}}, "b": {"2026-12-10": {"USD": 1.0, "BRL": 0.2 / 1.001}}}
        got = fxfix.pair_history(tables, "USDBRL")
        self.assertEqual(len(got["rows"]), 1)
        by = {s["source"]: s for s in got["summary"]}
        self.assertLess(by["a"]["mean_bp"], 0)
        self.assertGreater(by["b"]["mean_bp"], 0)
        self.assertAlmostEqual(by["a"]["mean_abs_bp"], 5.0, places=1)


class IndexTests(unittest.TestCase):
    def test_weights_table(self):
        got = fxfix.parse_weights(WEIGHTS_HTML)
        self.assertEqual(got["2026"], {"AUD": 0.015, "EUR": 0.55, "JPY": 0.435})
        pick = fxfix.weights_for(got)
        self.assertEqual(pick("2025-03-01")["EUR"], 0.60)
        self.assertEqual(pick("2027-01-01")["EUR"], 0.55)
        self.assertEqual(pick("2001-01-01")["EUR"], 0.60)
        with self.assertRaises(SourceError):
            fxfix.parse_weights("<table><tr><th>Country</th><th>2026</th></tr><tr><td>Japan</td><td>5</td></tr></table>")

    def test_chain_index_renormalises_over_what_is_quoted(self):
        table = {"2026-01-02": {"EUR": 1.0, "JPY": 100.0}, "2026-01-05": {"EUR": 1.1, "JPY": 100.0},
                 "2026-01-06": {"EUR": 1.1}, "2026-01-07": {}}
        weights = {"EUR": 0.4, "JPY": 0.4, "TWD": 0.2}
        got = fxfix.chain_index(table, lambda d: weights)
        self.assertEqual([d for d, _, _ in got], ["2026-01-02", "2026-01-05", "2026-01-06"])
        self.assertAlmostEqual(got[1][1], 100 * math.exp(0.5 * math.log(1.1)))
        self.assertAlmostEqual(got[1][2], 0.8)
        self.assertAlmostEqual(got[2][1], got[1][1])  # no move when the only quoted currency is flat
        self.assertAlmostEqual(got[2][2], 0.4)

    def test_dxy_formula_and_ecb_conversion(self):
        row = {"EUR": 1 / 1.08, "JPY": 150.0, "GBP": 1 / 1.27, "CAD": 1.36, "SEK": 10.5, "CHF": 0.88}
        official = 50.14348112 * 1.08 ** -0.576 * 150 ** 0.136 * 1.27 ** -0.119 * 1.36 ** 0.091 * 10.5 ** 0.042 * 0.88 ** 0.036
        self.assertAlmostEqual(fxfix.dxy(row), official)
        self.assertIsNone(fxfix.dxy({"EUR": 1.0}))
        got = fxfix.per_usd({"USD": {"2026-12-11": 1.25}, "JPY": {"2026-12-11": 200.0}})["2026-12-11"]
        self.assertAlmostEqual(got["EUR"], 0.8)
        self.assertAlmostEqual(got["JPY"], 160.0)
        self.assertEqual(got["SAR"], 3.75)

    def test_changes(self):
        got = fxfix.changes([("2025-12-31", 100.0), ("2026-12-01", 110.0), ("2026-12-11", 121.0)])
        self.assertAlmostEqual(got["ytd"], 0.21)
        self.assertAlmostEqual(got["1w"], 0.1)
        self.assertIsNone(got["1y"])


class RouteTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(config, "MODE", "fixtures")
        patch.start()
        self.addCleanup(patch.stop)

    def test_matrix_pair_and_index(self):
        for quote in ("USD", "BRL"):
            got = fxfix.matrix({"quote": quote})
            self.assertEqual(got["errors"], [])
            self.assertTrue(got["rows"])
            self.assertEqual([s["id"] for s in got["sources"]], fxfix.SOURCE_ORDER)
        pair = fxfix.pair({"pair": "usd/brl", "days": "30"})
        self.assertTrue(pair["rows"] and pair["summary"])
        for basket in fxfix.BASKETS:
            got = fxfix.index({"basket": basket, "years": "1"})
            self.assertGreater(len(got["series"]), 100, basket)
            self.assertLessEqual(got["coverage"], 1.0)

    def test_bad_input(self):
        for q in ({"quote": "JPY"},):
            with self.assertRaises(ValueError):
                fxfix.matrix(q)
        for q in ({"pair": "USDUSD"}, {"pair": "US1BRL"}, {"days": "x"}):
            with self.assertRaises(ValueError):
                fxfix.pair(q)
        with self.assertRaises(ValueError):
            fxfix.index({"basket": "NOPE"})
        with self.assertRaises(LookupError):
            fxfix.pair({"pair": "XXXYYY"})

    def test_ndf_collects_dtcc_trades(self):
        nd = {"rows": [{"date": "2026-12-16", "points": 0.01, "n": 3, "usd": 1e6}], "date": "2026-12-11", "source": "DTCC", "url": "u"}
        days = [{"date": "2026-12-11", "xccy": {"JPY": {"1Y": {"mid": -20.0, "n": 4}}}}]
        with mock.patch.object(fxrates, "sdr_ndf", lambda b, q, d: nd if q == "BRL" else None), \
                mock.patch.object(fxrates, "sessions", lambda d: days):
            got = fxfix.ndf({})
        self.assertEqual([x["pair"] for x in got["ndf"]], ["USDBRL"])
        self.assertEqual(got["basis"][0]["points"][0]["bp"], -20.0)
        with mock.patch.object(fxrates, "sdr_ndf", lambda b, q, d: None), mock.patch.object(fxrates, "sessions", lambda d: []):
            with self.assertRaises(LookupError):
                fxfix.ndf({})


if __name__ == "__main__":
    unittest.main()
