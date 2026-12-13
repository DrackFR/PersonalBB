"""Bank forecast parsers, the emerging-market fixing parsers and the BBG basket, offline."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, fxfc, fxfix
from personalbb_worker.net import SourceError
from personalbb_worker.sources import cbank_fixings as cbank
from personalbb_worker.sources import fxbanks

ING_HTML = """<html><head><title>LATAM FX Talking: x | ING THINK</title></head><script>{"datePublished":"2026-10-12"}</script>
<table class="t"><thead><tr><th>Spot</th><th>1M</th></tr></thead><tbody><tr>
<td><span class="currencies">USD/BRL</span><span class="spot_reference">5.0000</span></td><td><span class="ahead_bias">Mildly Bearish<svg></svg></span></td>
<td><span class="range_1q">4.95</span></td><td><span class="range_2q">4.80</span></td><td><span class="range_3q">4.75</span></td><td><span class="range_year">4.70</span></td>
</tr></tbody></table></html>"""


class BankTests(unittest.TestCase):
    def test_ing_article(self):
        got = fxbanks.parse_ing(ING_HTML)
        self.assertEqual((got["published"], got["title"]), ("2026-10-12", "LATAM FX Talking: x"))
        self.assertEqual(got["rows"], [{"pair": "USDBRL", "spot": 5.0, "bias": "Mildly Bearish",
                                        "values": {"1M": 4.95, "3M": 4.8, "6M": 4.75, "12M": 4.7}}])
        with self.assertRaises(SourceError):
            fxbanks.parse_ing("<html></html>")

    def test_scotia_table_rows(self):
        lines = ["2026f 2027f 2028f", "Q4 Q1 Q2 Q3 Q4 Q1 Q2 Q3 Q4", "Brazil USDBRL 5.35 5.40 5.45 5.35 5.35 5.35 5.40 5.40 5.40 5.40 5.45 5.45",
                 "Euro zone EURUSD 1.15 1.20 1.20 1.15 1.16 1.17 1.18 1.20 1.20 1.20 1.20 1.20", "USDCLP 950 950 930 900"]
        rows = fxbanks.parse_scotia_table(lines)
        self.assertEqual([r["pair"] for r in rows], ["USDBRL", "EURUSD"])
        self.assertEqual(rows[0]["annual"], {"2026": 5.35, "2027": 5.4, "2028": 5.45})
        self.assertEqual((rows[0]["quarters"]["2026Q4"], rows[0]["quarters"]["2027Q1"], rows[0]["quarters"]["2028Q4"]), (5.35, 5.35, 5.45))
        self.assertEqual(fxbanks.parse_scotia_table(["no header"]), [])
        self.assertEqual(fxbanks.quarter_end("2026Q4"), date(2026, 12, 31))
        self.assertEqual(fxbanks.quarter_end("2027Q1"), date(2027, 3, 31))

    def test_horizon_values(self):
        ing = {"source": fxbanks.ING, "published": "2026-10-12"}
        row = {"spot": 5.0, "values": {"1M": 4.9, "3M": 4.8}}
        self.assertIsNone(fxfc.bank_value(ing, row, "2026Q4", "2026-10-20"))        # too close to the article
        self.assertAlmostEqual(fxfc.bank_value(ing, row, "x", "2026-11-11"), 4.9)   # the 1M point
        mid = fxfc.bank_value(ing, row, "x", "2026-12-12")
        self.assertTrue(4.8 < mid < 4.9)
        self.assertIsNone(fxfc.bank_value(ing, row, "x", "2027-06-30"))             # past the last point
        sc = {"source": fxbanks.SCOTIA, "published": "2026-11-05"}
        r = {"quarters": {"2026Q4": 5.35}, "annual": {"2027": 5.4}}
        self.assertEqual((fxfc.bank_value(sc, r, "2026Q4", ""), fxfc.bank_value(sc, r, "2027", ""), fxfc.bank_value(sc, r, "2029", "")), (5.35, 5.4, None))

    def test_issues_report_a_source_that_fails(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(fxbanks, "scotia", mock.Mock(side_effect=SourceError(fxbanks.SCOTIA, "offline"))):
            errors = []
            got = fxbanks.all_issues(errors)
        self.assertEqual({x["source"] for x in got}, {fxbanks.ING})
        self.assertEqual(len(errors), 1)


class FixingParserTests(unittest.TestCase):
    def test_cfets_units_both_ways(self):
        payload = {"data": {"head": ["USD/CNY", "100JPY/CNY", "CNY/MYR"]}, "records": [{"date": "2026-12-11", "values": ["7.0", "4.5", "0.6"]}]}
        day = cbank.parse_cfets(payload)["2026-12-11"]
        self.assertAlmostEqual(day["USD"], 7.0)
        self.assertAlmostEqual(day["JPY"], 0.045)
        self.assertAlmostEqual(day["MYR"], 1 / 0.6)
        self.assertEqual(day["CNY"], 1.0)

    def test_tcmb_boi_cnb_bnr(self):
        xml = (b'<Tarih_Date Tarih="11.12.2026"><Currency CurrencyCode="USD"><Unit>1</Unit><ForexBuying>50</ForexBuying><ForexSelling>52</ForexSelling></Currency>'
               b'<Currency CurrencyCode="JPY"><Unit>100</Unit><ForexBuying>30</ForexBuying><ForexSelling>32</ForexSelling></Currency></Tarih_Date>')
        got = cbank.parse_tcmb(xml)["2026-12-11"]
        self.assertEqual((got["USD"], got["TRY"]), (51.0, 1.0))
        self.assertAlmostEqual(got["JPY"], 0.31)
        csv_ = (b"SERIES_CODE,FREQ,BASE_CURRENCY,COUNTER_CURRENCY,UNIT_MULT,TIME_PERIOD,OBS_VALUE\n"
                b"a,D,USD,ILS,0,2026-12-11,3.3\nb,D,JPY,ILS,2,2026-12-11,2.1\nc,D,USD,EUR,0,2026-12-11,1\n")
        got = cbank.parse_boi(csv_)["2026-12-11"]
        self.assertAlmostEqual(got["JPY"], 0.021)
        self.assertEqual(got["USD"], 3.3)
        cnb = cbank.parse_cnb({"rates": [{"validFor": "2026-12-11", "currencyCode": "HUF", "amount": 100, "rate": 6.0}]})
        self.assertAlmostEqual(cnb["2026-12-11"]["HUF"], 0.06)
        bnr = cbank.parse_bnr(b'<DataSet xmlns="https://www.bnr.ro/xsd"><Body><Cube date="2026-12-11"><Rate currency="USD">4.9</Rate>'
                              b'<Rate currency="HUF" multiplier="100">1.4</Rate></Cube></Body></DataSet>')
        self.assertAlmostEqual(bnr["2026-12-11"]["HUF"], 0.014)

    def test_latin_and_asian_apis(self):
        bnm = cbank.parse_bnm({"data": {"currency_code": "USD", "unit": 1, "rate": [{"date": "2026-12-11", "buying_rate": 4.1, "selling_rate": 4.2, "middle_rate": None}]}})
        self.assertAlmostEqual(bnm["2026-12-11"]["USD"], 4.15)
        bcra = cbank.parse_bcra([{"results": [{"fecha": "2026-12-11", "detalle": [{"codigoMoneda": "USD", "tipoCotizacion": 1600}]}]}])
        self.assertEqual(bcra["2026-12-11"], {"USD": 1600.0, "ARS": 1.0})
        bcrp = cbank.parse_bcrp({"periods": [{"name": "20.Nov.26", "values": ["3.45"]}, {"name": "02.Dic.26", "values": ["3.47"]},
                                             {"name": "08.Dic.26", "values": ["n.d."]}]})
        self.assertEqual(bcrp, {"2026-11-20": {"USD": 3.45, "PEN": 1.0}, "2026-12-02": {"USD": 3.47, "PEN": 1.0}})
        self.assertEqual(cbank.parse_trm([{"valor": "3500.5", "vigenciadesde": "2026-12-12T00:00:00.000"}])["2026-12-12"]["USD"], 3500.5)
        self.assertEqual(cbank.parse_clp({"serie": [{"fecha": "2026-12-11T03:00:00.000Z", "valor": 1000}]})["2026-12-11"], {"USD": 1000.0, "CLP": 1.0})
        with self.assertRaises(SourceError):
            cbank.parse_trm([{"valor": "x"}])


    def test_an_unreadable_answer_is_the_source_failing(self):
        with mock.patch.object(cbank, "get_json", mock.Mock(side_effect=ValueError("Expecting value"))):
            with self.assertRaises(SourceError):
                cbank._read("bcrp", 20)


class BasketTests(unittest.TestCase):
    def test_weights_follow_the_july_rebalance(self):
        self.assertAlmostEqual(sum(fxfix.bbg_weights("2025-08-01").values()), 1.0, 9)
        self.assertAlmostEqual(sum(fxfix.bbg_weights("2026-12-01").values()), 1.0, 9)
        self.assertEqual(fxfix.bbg_weights("2024-01-01"), fxfix.bbg_weights("2025-07-01"))
        self.assertNotEqual(fxfix.bbg_weights("2026-06-30"), fxfix.bbg_weights("2026-07-01"))

    def test_yahoo_rates_are_turned_into_units_per_dollar(self):
        got = fxfix.yahoo_per_usd({"EUR": {"d1": 1.25, "d2": 1.0}, "JPY": {"d1": 150.0}, "CNH": {"d2": 7.0}})
        self.assertEqual(got, {"d1": {"EUR": 0.8, "JPY": 150.0}})  # a day without the yen is left out
        self.assertEqual((fxfix.yahoo_symbol("EUR"), fxfix.yahoo_symbol("TWD"), fxfix.yahoo_symbol("DXY")), ("EURUSD=X", "TWD=X", "DX-Y.NYB"))

    def test_bbg_index_and_emerging_view_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            got = fxfix.index({"basket": "BBG", "years": "2"})
            self.assertEqual(got["market"]["id"], "DXY")
            self.assertEqual(len(got["weights"]), 12)
            self.assertGreater(len(got["series"]), 300)
            em = fxfix.matrix({"quote": "EM"})
        self.assertEqual([s["id"] for s in em["sources"]], fxfix.EM_SOURCE_ORDER)
        self.assertIn("USDTRY", [r["pair"] for r in em["rows"]])
        self.assertIn("cfets", fxfix.sources_for("USDCNY"))
        self.assertNotIn("cfets", fxfix.sources_for("EURUSD"))


if __name__ == "__main__":
    unittest.main()
