"""GLCO: brapi quote parsing, B3 front contract, EIA WPSR table, panel assembly (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
import urllib.parse
from datetime import date
from unittest import mock

from personalbb_worker import commodities as C
from personalbb_worker import config, store

EIA_CSV = '''"STUB_1","10/23/26","10/16/26","Difference","10/24/25","Percent Change","10/25/24","Percent Change"
"Crude Oil","693.208","695.200","-1.992","825.063","-16.000","811.340","-14.600"
"Commercial (Excluding SPR)","410.625","412.517","-1.892","415.966","-1.300","425.509","-3.500"
"Cushing","26.970","27.594","-0.624","22.565","19.500","25.357","6.400"
"SPR","282.583","282.683","-0.100","409.097","-30.900","385.831","-26.800"
"Total Stocks (Excluding SPR)","1,212.556","1,215.562","-3.006","1,250.000","-3.000","1,240.000","-2.200"
'''


def _contract(sym, expiry, day, settle, volume):
    return {"symbol": sym, "root": sym[:3], "expiry": expiry, "date": day, "settle": settle, "volume": volume, "currency": "BRL"}


class PureTest(unittest.TestCase):
    def test_contract_month_and_quote(self):
        self.assertEqual(C.contract_month("Crude Oil Dec 26"), "2026-12")
        self.assertIsNone(C.contract_month("ZC=F"))
        self.assertEqual(C.contract_month("Corn Futures,Mar-2027"), "2027-03")
        q = C.parse_quote({"symbol": "CL=F", "shortName": "Crude Oil Dec 26", "currency": "USD", "regularMarketPrice": 103.4,
                           "regularMarketChange": 3.5, "regularMarketChangePercent": 3.5, "regularMarketPreviousClose": 99.9})
        self.assertEqual(q["contract"], "2026-12")
        self.assertAlmostEqual(q["pct"], 0.035)

    def test_front_prefers_traded_live_contract(self):
        cs = [_contract("BGIV26", "2026-10-27", "2026-10-27", 380, 10),      # expires on the session: not live
              _contract("BGIX26", "2026-11-30", "2026-10-27", 401.6, 0),
              _contract("BGIZ26", "2026-12-30", "2026-10-27", 401.75, 4294)]
        self.assertEqual(C.front(cs)["symbol"], "BGIZ26")
        cs[2]["volume"] = None
        self.assertEqual(C.front(cs)["symbol"], "BGIX26")  # nobody traded: nearest live
        self.assertIsNone(C.front([]))

    def test_b3_row(self):
        cs = [_contract("CCMX26", "2026-11-16", "2026-10-27", 66.39, 6860)]
        bars = [{"date": "2025-12-30", "settle": 60.0}, {"date": "2026-09-25", "settle": 70.0}, {"date": "2026-10-26", "settle": 66.89},
                {"date": "2026-10-27", "settle": 66.39}]
        r = C.b3_row(C.B3_ROOTS[1], cs, bars, date(2026, 10, 28))
        self.assertEqual(r["contract"], "CCMX26")
        self.assertAlmostEqual(r["chg"], -0.5)
        self.assertAlmostEqual(r["pct"], 66.39 / 66.89 - 1)
        self.assertAlmostEqual(r["r1m"], 66.39 / 70.0 - 1)
        self.assertAlmostEqual(r["rytd"], 66.39 / 60.0 - 1)
        self.assertIsNone(r["r1y"])
        self.assertEqual(r["spark"][-1], 66.39)

    def test_parse_eia(self):
        e = C.parse_eia(EIA_CSV)
        self.assertEqual((e["week"], e["prev_week"], e["year_ago"]), ("2026-10-23", "2026-10-16", "2025-10-24"))
        rows = {r["key"]: r for r in e["rows"]}
        self.assertAlmostEqual(rows["Crude Oil"]["chg"], -1.992)
        self.assertAlmostEqual(rows["Total Stocks (Excluding SPR)"]["now"], 1212.556)
        self.assertAlmostEqual(rows["Cushing"]["yoy"], 26.970 / 22.565 - 1)
        with self.assertRaises(LookupError):
            C.parse_eia("garbage")


def _yq(sym, last, prev, day, name=None):
    return {"symbol": sym, "last": last, "prev": prev, "date": day, "epoch": 1795630450, "currency": "USD", "name": name}


class HandlerTest(unittest.TestCase):
    def setUp(self):
        self.yq = mock.patch.object(C.yahoofut, "quotes", return_value={})
        self.ys = mock.patch.object(C.yahoofut, "spark", return_value={})
        self.yahoo, self.spark = self.yq.start(), self.ys.start()
        self.addCleanup(self.yq.stop)
        self.addCleanup(self.ys.stop)
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'glco:%'")
        conn.commit()

    def test_panel_with_mocked_sources(self):
        results = [{"symbol": s, "shortName": "Gold Dec 26" if s == "GC=F" else s, "currency": "USD", "regularMarketPrice": 100.0,
                    "regularMarketChange": 1.0, "regularMarketChangePercent": 1.0, "regularMarketPreviousClose": 99.0}
                   for _, _, _, items in C.GROUPS for s, *_ in items if s != "OJ=F"]
        hist = [("2025-10-28", 80.0), ("2025-12-31", 90.0), ("2026-09-28", 95.0), ("2026-10-27", 99.0)]
        ts = {"contracts": [_contract("BGIX26", "2026-11-30", "2026-10-27", 401.6, 4268)], "stale": False}
        def brapi(url, src):
            asked = urllib.parse.unquote(url.split("/quote/")[1].split("?")[0]).split(",")
            return {"results": [r for r in results if r["symbol"] in asked]}

        with mock.patch.object(config, "BRAPI_TOKEN", "test"), mock.patch.object(C, "get_json", side_effect=brapi), \
                mock.patch.object(C.worldmarkets, "history", return_value=hist), \
                mock.patch.object(C.brapi_futures, "term_structure", return_value=ts), \
                mock.patch.object(C.brapi_futures, "history", return_value={"bars": [{"date": "2026-10-24", "settle": 400.0},
                                                                                       {"date": "2026-10-27", "settle": 401.6}]}), \
                mock.patch.object(C, "get_bytes", return_value=EIA_CSV.encode()):
            out = C.h_glco({})
        groups = {g["id"]: g for g in out["groups"]}
        self.assertEqual(set(groups), {"energy", "metals", "grains", "softs", "livestock", "b3"})
        gold = next(r for r in groups["metals"]["rows"] if r["symbol"] == "GC=F")
        self.assertEqual((gold["contract"], gold["unit"]), ("2026-12", "US$/oz t"))
        self.assertAlmostEqual(gold["r1y"], 100 / 80 - 1)
        self.assertNotIn("OJ=F", [r["symbol"] for r in groups["softs"]["rows"]])  # no quote → no row, no zero
        self.assertEqual(len(groups["b3"]["rows"]), len(C.B3_ROOTS))
        self.assertEqual(out["eia"]["week"], "2026-10-23")
        self.assertFalse(out["limited"])

    def test_without_token_or_yahoo_only_eia(self):
        self.yahoo.side_effect = C.SourceError("Yahoo Finance", "HTTP 429", 429)
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(C, "get_bytes", return_value=EIA_CSV.encode()):
            out = C.h_glco({})
        self.assertEqual(out["groups"], [])
        self.assertTrue(out["limited"])
        self.assertIn("Yahoo", out["errors"])
        self.assertEqual(len(out["eia"]["rows"]), 5)

    def test_without_token_yahoo_fills_the_rows(self):
        today = date.today().isoformat()
        self.yahoo.return_value = {"CL=F": _yq("CL=F", 83.5, 82.0, today, "Crude Oil Jan 27"), "TTF=F": _yq("TTF=F", 88.1, 92.0, today),
                                   "ZO=F": _yq("ZO=F", 1.0, 1.0, "2021-08-11")}
        self.spark.return_value = {"CL=F": {"bars": [("2020-01-02", 60.0), (today, 83.5)]}}
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(C, "get_bytes", return_value=EIA_CSV.encode()):
            out = C.h_glco({})
        groups = {g["id"]: g for g in out["groups"]}
        self.assertEqual(set(groups), {"energy"})  # no quote → no row; a 2021 price is not a quote
        cl, ttf = groups["energy"]["rows"]
        self.assertEqual((cl["symbol"], cl["last"], cl["contract"]), ("CL=F", 83.5, "2027-01"))
        self.assertAlmostEqual(cl["pct"], 83.5 / 82 - 1)
        self.assertAlmostEqual(cl["r1y"], 83.5 / 60 - 1)
        self.assertEqual(ttf["symbol"], "TTF=F")
        self.assertFalse(out["limited"])
        self.assertTrue(out["keyless"])
        self.assertIn("Yahoo", out["source"])


if __name__ == "__main__":
    unittest.main()
