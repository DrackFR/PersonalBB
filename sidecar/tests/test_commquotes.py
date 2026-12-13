"""COMM prices of the CFTC-only products: ICE contract parsing and choice, Yahoo month contracts, the reasons shown when there
is no free price, and the catalogue rows (no network; payloads are cuts of real answers of 2026-12-11)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import commcurve as C
from personalbb_worker import commquotes as Q
from personalbb_worker import kvcache
from personalbb_worker.sources import icefut, yahoofut

TODAY = date(2026, 12, 13)
PJM = [{"marketId": 5449284, "marketStrip": "Dec26", "endDate": 1798693200000, "lastPrice": 63.55, "volume": 61,
        "lastTime": "12/11/2026 09:31 PM GMT", "change": -2.2608428175945847},
       {"marketId": 5600066, "marketStrip": "Jan27", "endDate": 1801371600000, "lastPrice": 111.50, "volume": 4728,
        "lastTime": "12/11/2026 10:12 PM GMT", "change": 0.895846529725812},
       {"marketId": 5600079, "marketStrip": "Jan27-Feb27", "endDate": 1803790800000, "lastPrice": 101.55, "volume": 1693,
        "lastTime": "12/11/2026 09:26 PM GMT", "change": 0.0}]
UNTRADED = [{"marketId": 5890586, "marketStrip": "Jan27", "endDate": 1801371600000, "lastPrice": None, "volume": 0, "lastTime": None, "change": 0.0}]
DAILY = [{"marketId": 610968, "marketStrip": "Next Day", "endDate": 1797310800000, "lastPrice": 34.55, "volume": 3350,
          "lastTime": "12/11/2026 10:32 PM GMT", "change": 0.0}]
HIST = {"bars": [["Thu Dec 10 00:00:00 2026", 43.25], ["Fri Dec 11 00:00:00 2026", 42.97]]}
CODE = "0643DF"  # PJM Western Hub RT peak (1 MW) on ICE


class IceTest(unittest.TestCase):
    def test_parse_keeps_every_strip(self):
        rows = icefut.parse_contracts(PJM + UNTRADED)
        self.assertEqual([r["month"] for r in rows], ["2026-12", "2027-01", None, "2027-01"])
        self.assertEqual(rows[0]["end"], "2026-12-31")
        self.assertAlmostEqual(rows[1]["prev"], 111.5 / 1.00895846529725812)
        self.assertIsNone(rows[3]["last"])
        rec = icefut.parse_contracts([{"marketId": 9, "marketStrip": "Jul28 V28", "endDate": 1848700800000, "lastPrice": 157.75,
                                       "lastTime": "12/11/2026 07:29 PM GMT", "change": 0.0}])
        self.assertEqual((rec[0]["month"], rec[0]["strip"]), ("2028-07", "Jul28 V28"))  # some pages list only what traded

    def test_prompt_month_for_averaging_contracts(self):
        rows = icefut.parse_contracts(PJM)
        self.assertEqual(Q.choose(rows, TODAY, True)["strip"], "Jan27")   # December is half priced already
        self.assertEqual(Q.choose(rows, TODAY, False)["strip"], "Dec26")  # vintage / physical: the first not ended
        self.assertEqual(Q.choose(icefut.parse_contracts(DAILY), TODAY, True)["strip"], "Next Day")
        self.assertIsNone(Q.choose(icefut.parse_contracts(PJM[:1]), date(2027, 1, 2), True))

    def test_trade_or_settlement(self):
        with mock.patch.object(icefut, "_get", side_effect=[PJM]):
            x = Q.ice_quote(CODE, TODAY)
        self.assertEqual((x["value"], x["kind"], x["contract"], x["date"]), (111.5, "last", "Jan27", "2026-12-11"))
        with mock.patch.object(icefut, "_get", side_effect=[UNTRADED, HIST]):
            x = Q.ice_quote(CODE, TODAY)
        self.assertEqual((x["value"], x["prev"], x["kind"], x["date"]), (42.97, 43.25, "settle", "2026-12-11"))

    def test_table_is_consistent(self):
        for code, row in Q.ICE_PRODUCTS.items():
            self.assertEqual(len(row), 7, code)
            self.assertTrue(all(isinstance(x, int) for x in row[:3]), code)
            self.assertTrue(row[3] and row[5], code)
        self.assertFalse(set(Q.ICE_PRODUCTS) & set(Q.YAHOO_PRODUCTS))

    def test_stored_and_no_thread_in_tests(self):
        key = Q._key(CODE)
        kvcache.cached(key, Q.TTL, lambda: {"value": 111.5, "prev": 110.5, "date": "2026-12-11", "kind": "last", "contract": "Jan27"})
        got, due = Q.stored()
        self.assertEqual(got[CODE]["value"], 111.5)
        self.assertNotIn(CODE, due)
        with mock.patch.object(Q, "BACKGROUND", False), mock.patch.object(Q.threading, "Thread") as t:
            Q.kick(due)
        t.assert_not_called()


class YahooTest(unittest.TestCase):
    def test_month_settlement_when_the_line_is_old(self):
        q = {"NN=F": {"last": 6.295, "prev": 6.1, "date": "2022-11-11", "name": "Henry Hub Natural Gas Last Day"}}
        spark = {"NNF27.NYM": {"bars": [["2026-12-10", 3.9], ["2026-12-11", 3.971]]}, "NNG27.NYM": {"bars": [["2026-12-11", 3.418]]}}
        x = Q.yahoo_quote("03565B", q, spark, TODAY)
        self.assertEqual((x["value"], x["prev"], x["contract"], x["kind"]), (3.971, 3.9, "NNF27", "settle"))

    def test_live_line_first_and_old_prints(self):
        q = {"MGC=F": {"last": 3743.7, "prev": 3720.0, "date": "2026-12-11", "name": "Micro Gold Futures,Feb-2027"}}
        self.assertEqual(Q.yahoo_quote("088695", q, {}, TODAY)["value"], 3743.7)
        old = {"LTH=F": {"last": 12.62, "prev": 12.5, "date": "2026-11-17"}}
        self.assertEqual(Q.yahoo_quote("189691", old, {}, TODAY)["value"], 12.62)  # thin: shown, marked stale by the catalogue
        gone = {"CPO=F": {"last": 820.0, "prev": 810.0, "date": "2024-03-11"}}
        self.assertEqual(Q.yahoo_quote("037021", gone, {}, TODAY), {"value": None, "seen": "2024-03-11"})

    def test_symbols(self):
        fronts, months = Q.yahoo_symbols(TODAY)
        self.assertIn("HTT=F", fronts)
        self.assertIn("NNF27.NYM", months)
        self.assertNotIn("HTTF27.NYM", months)  # Yahoo lists no month contract of it


class CatalogueTest(unittest.TestCase):
    COT = [{"cftc_contract_market_code": CODE, "market_and_exchange_names": "PJM WESTERN HUB RT PEAK MINI - ICE FUTURES ENERGY DIV",
            "commodity_subgroup_name": "ELECTRICITY AND SOURCES", "open_interest_all": "383394"},
           {"cftc_contract_market_code": "064FHK", "market_and_exchange_names": "PJM.WESTERN HUB DAP - NODAL EXCHANGE",
            "commodity_subgroup_name": "ELECTRICITY AND SOURCES", "open_interest_all": "248253"},
           {"cftc_contract_market_code": "189691", "market_and_exchange_names": "LITHIUM HYDROXIDE - COMMODITY EXCHANGE INC.",
            "commodity_subgroup_name": "BASE METALS", "open_interest_all": "30866"},
           {"cftc_contract_market_code": "06665P", "market_and_exchange_names": "MT BELVIEU ETHANE OPIS - NEW YORK MERCANTILE EXCHANGE",
            "commodity_subgroup_name": "NATURAL GAS AND PRODUCTS", "open_interest_all": "54190"}]

    def test_rows(self):
        got = {CODE: {"value": 111.5, "prev": 110.5, "date": "2026-12-11", "kind": "last", "contract": "Jan27"}}
        q = {"LTH=F": {"last": 12.62, "prev": 12.5, "date": "2026-11-17", "name": "Lithium Hydroxide"}}
        extra = Q.extra(TODAY, q, {}, got)
        items = {p["id"]: p for p in C.build_products(TODAY, {}, {}, {}, self.COT, {}, extra)}
        pjm = items[f"COT:{CODE}"]
        self.assertEqual((pjm["last"], pjm["unit"], pjm["source"], pjm["stale"]), (111.5, "USD/MWh", icefut.LABEL, False))
        self.assertIn("Jan27", pjm["contract"])
        self.assertIn("captcha", items["COT:064FHK"]["note"][1])
        self.assertTrue(items["COT:189691"]["stale"])
        self.assertIn("CME Group", items["COT:06665P"]["note"][1])

    def test_loading_note(self):
        extra = Q.extra(TODAY, {}, {}, {}, loading=True)
        self.assertIn("background", extra[CODE]["note"][1])
        self.assertIn("Yahoo", extra["088695"]["note"][1])


if __name__ == "__main__":
    unittest.main()
