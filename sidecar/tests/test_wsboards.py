"""WEI breadth, WSL members/tiles, W's OFAC column (wsboards, sources/ofac) and MOST's world markets (movers). No network:
the scanner answers are mocked with rows shaped like the live ones (2026-11-25); the OFAC lines are copied from the real
SDN.CSV / ALT.CSV files of that day."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import movers, wsboards as W
from personalbb_worker.net import SourceError
from personalbb_worker.sources import ishares_ca, ofac

SDN = """36,"AEROCARIBBEAN AIRLINES",-0- ,"CUBA",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0-
17016,"GAZPROMBANK JOINT STOCK COMPANY",-0- ,"UKRAINE-EO13662] [RUSSIA-EO14024",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,"SWIFT/BIC GAZPRUMM"
17018,"PUBLIC JOINT STOCK COMPANY SBERBANK OF RUSSIA",-0- ,"UKRAINE-EO13662] [RUSSIA-EO14024",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0-
9001,"SMITH, John",individual,"SDGT",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0-
"""
ALT = """36,12,"aka","AERO-CARIBBEAN",-0-
17018,26102,"aka","SBERBANK ROSSII",-0-
9001,1,"aka","JOHNNY SMITH",-0-
"""
CONS = """30001,"HANGZHOU HIKVISION DIGITAL TECHNOLOGY CO., LTD.",-0- ,"CMIC-EO13959",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0-
"""


class OfacTest(unittest.TestCase):
    def test_norm_drops_legal_forms(self):
        self.assertEqual(ofac.norm("Public Joint Stock Company Gazprom Neft"), "GAZPROM NEFT")
        self.assertEqual(ofac.norm("Gazprom Neft PJSC"), "GAZPROM NEFT")
        self.assertEqual(ofac.norm("Hangzhou Hikvision Digital Technology Co., Ltd."), "HANGZHOU HIKVISION DIGITAL TECHNOLOGY")
        self.assertEqual(ofac.norm("Petróleo Brasileiro S.A."), "PETROLEO BRASILEIRO")
        self.assertEqual(ofac.norm("ABC Inc"), "")  # too short to mean anything

    def test_build_keeps_entities_and_aliases(self):
        idx = ofac.build({"SDN.CSV": SDN, "ALT.CSV": ALT, "CONS_PRIM.CSV": CONS})
        self.assertIn("GAZPROMBANK", idx)
        self.assertEqual(idx["GAZPROMBANK"]["program"], "UKRAINE-EO13662, RUSSIA-EO14024")
        self.assertEqual(idx["SBERBANK ROSSII"]["entity"], "PUBLIC JOINT STOCK COMPANY SBERBANK OF RUSSIA")
        self.assertEqual(idx["SBERBANK ROSSII"]["alias"], "aka SBERBANK ROSSII")
        self.assertEqual(idx["HANGZHOU HIKVISION DIGITAL TECHNOLOGY"]["list"], "Consolidated (non-SDN)")
        self.assertNotIn("SMITH JOHN", idx)       # individuals are dropped
        self.assertNotIn("JOHNNY SMITH", idx)     # and so are their aliases

    def test_match(self):
        idx = ofac.build({"SDN.CSV": SDN, "ALT.CSV": ALT})
        with mock.patch.object(ofac, "lists", return_value=(idx, [{"list": "SDN", "fetched": "2026-11-25T00:00:00Z"}])):
            hits, info, n = ofac.match(["Sberbank of Russia PJSC", "Petrobras", "Apple Inc."])
        self.assertEqual(list(hits), ["Sberbank of Russia PJSC"])
        self.assertEqual(n, len(idx))
        self.assertEqual(info[0]["list"], "SDN")


class BreadthTest(unittest.TestCase):
    def test_count(self):
        rows = [{"change": 1.2, "market_cap_basic": 3e11}, {"change": -0.4, "market_cap_basic": 3e11},  # two classes, one company
                {"change": 0, "market_cap_basic": 1e10}, {"change": None, "market_cap_basic": 5e9}, {"change": 2.0}]
        c = W.count(rows)
        self.assertEqual((c["adv"], c["dcl"], c["unch"], c["n"], c["members"]), (2, 1, 1, 4, 5))
        self.assertEqual(c["mcap_usd"], 3e11 + 1e10 + 5e9)
        self.assertTrue(c["ok"])
        self.assertFalse(W.count([{"change": 1}, {"change": None}, {"change": None}])["ok"])

    def test_route_reports_unknown_and_failing_indices(self):
        def scan(sym, columns, sort=None, limit=None):
            if sym == "^DJI":
                return [{"change": 1.0, "market_cap_basic": 1e11}] * 20 + [{"change": -1.0, "market_cap_basic": 2e11}] * 10
            raise SourceError("TradingView", "HTTP 503")
        with mock.patch.object(W, "_scan", side_effect=scan):
            d = W.h_breadth({"ids": "^DJI,^GSPC,^NOPE"})
        self.assertEqual((d["rows"]["^DJI"]["adv"], d["rows"]["^DJI"]["dcl"]), (20, 10))
        self.assertIn("503", d["errors"]["^GSPC"])
        self.assertIn("no free member list", d["errors"]["^NOPE"])

    def test_tsx_is_scanned_over_the_xic_holdings(self):
        seen = {}

        def scan(market, columns, filters, sort=None, desc=True, limit=100, symbols=None):
            seen.update(market=market, filters=filters, symbols=symbols)
            return 2, [{"change": 0.5, "market_cap_basic": 2e11}, {"change": -0.2, "market_cap_basic": 1e11}]
        with mock.patch.object(W.tvs, "scan", side_effect=scan),                 mock.patch.dict(W.HOLDINGS, {"^GSPTSE": lambda: ["TSX:RY", "TSX:TECK.B"]}):
            rows = W._scan("^GSPTSE", ["change", "market_cap_basic"])
        self.assertEqual((seen["market"], seen["filters"], seen["symbols"]), ("canada", [], {"tickers": ["TSX:RY", "TSX:TECK.B"]}))
        c = W.count(rows)
        self.assertEqual((c["adv"], c["dcl"]), (1, 1))


# Shape of the real XIC_holdings.csv (BlackRock Canada, 2026-11-25), trimmed.
XIC = """﻿Fund Holdings as of,"Nov 25, 2026"
 
Ticker,Name,Sector,Asset Class,Market Value,Weight (%),Notional Value,Shares,Price,Location,Exchange,Currency,FX Rate,Market Currency
"RY","ROYAL BANK OF CANADA","Financials","Equity","2,680,289,971.32","7.66","2,680,289,971.32","9,954,282.00","269.26","Canada","Toronto Stock Exchange","CAD","1.00","CAD"
"TECK.B","TECK RESOURCES SUBORDINATE VOTING","Materials","Equity","300,000.00","0.85","300,000.00","1.00","1.00","Canada","Toronto Stock Exchange","CAD","1.00","CAD"
"TBX.WT","TERRA WARRANT","Materials","Equity","10.00","0.00","10.00","1.00","1.00","Canada","Toronto Stock Exchange","CAD","1.00","CAD"
"2299955D","PLACEHOLDER","Energy","Equity","0.00","0.00","0.00","1.00","0.00","Canada","Toronto Stock Exchange","CAD","1.00","CAD"
"CAD","CAD CASH","Cash and/or Derivatives","Cash","1.00","0.01","1.00","1.00","1.00","Canada","-","CAD","1.00","CAD"
"""


class ISharesTest(unittest.TestCase):
    def test_parse_keeps_tsx_shares_only(self):
        rows, as_of = ishares_ca.parse(XIC)
        self.assertEqual(as_of, "Nov 25, 2026")
        self.assertEqual([r["ticker"] for r in rows], ["RY", "TECK.B"])
        self.assertEqual(rows[0]["weight"], 7.66)

    def test_parse_refuses_a_file_without_header(self):
        with self.assertRaises(SourceError):
            ishares_ca.parse("<html>not a csv</html>")


class SymbolsTest(unittest.TestCase):
    def test_tv_symbols(self):
        self.assertEqual(W.tv_symbols("AAPL.US"), ["NASDAQ:AAPL", "NYSE:AAPL", "AMEX:AAPL", "CBOE:AAPL"])
        self.assertEqual(W.tv_symbols("BRK-B.US")[1], "NYSE:BRK.B")
        self.assertEqual(W.tv_symbols("PETR4"), ["BMFBOVESPA:PETR4"])
        self.assertEqual(W.tv_symbols("IBOV.IDX"), ["BMFBOVESPA:IBOV"])
        self.assertEqual(W.tv_symbols("BTC-USD.CRYPTO"), ["CRYPTO:BTCUSD"])
        self.assertEqual(W.tv_symbols("USDBRL_X.YF"), ["FX_IDC:USDBRL"])
        self.assertEqual(W.tv_symbols("JPY_X.YF"), ["FX_IDC:USDJPY"])
        self.assertEqual(W.tv_symbols("CL_F.YF"), ["NYMEX:CL1!"])
        self.assertEqual(W.tv_symbols("IDX_GDAXI.YF"), ["XETR:DAX"])
        self.assertEqual(W.tv_symbols("DX-Y.NYB.YF"), ["TVC:DXY"])
        self.assertEqual(W.tv_symbols("0700.HK.YF"), ["HKEX:700"])
        self.assertEqual(W.tv_symbols("SAP.DE.YF"), ["XETR:SAP"])
        self.assertEqual(W.tv_symbols("XX_F.YF"), [])
        self.assertEqual(W.tv_symbols("WHATEVER"), [])

    def test_to_id(self):
        self.assertEqual(W.to_id({"symbol": "NASDAQ:AAPL"}, "america"), "AAPL.US")
        self.assertEqual(W.to_id({"symbol": "BMFBOVESPA:PETR4"}, "brazil"), "PETR4")
        self.assertEqual(W.to_id({"symbol": "XETR:SAP"}, "germany"), "SAP.DE.YF")
        self.assertEqual(W.to_id({"symbol": "EURONEXT:MC", "country": "France"}, "euro"), "MC.PA.YF")

    def test_tiles_map_answers_back_to_ids(self):
        ans = {"totalCount": 2, "data": [{"s": "NYSE:JPM", "d": [300.5, 1.25]}, {"s": "FX_IDC:USDBRL", "d": [5.41, -0.5]}]}
        with mock.patch.object(W, "post_json", return_value=ans) as post:
            W._tiles.clear()
            out = W.tiles(["JPM.US", "USDBRL_X.YF", "NOPE"])
        sent = post.call_args.args[1]["symbols"]["tickers"]
        self.assertIn("NYSE:JPM", sent)
        self.assertNotIn("markets", post.call_args.args[1])
        self.assertEqual(out["JPM.US"], {"last": 300.5, "r1d": 0.0125})
        self.assertEqual(out["USDBRL_X.YF"]["r1d"], -0.005)
        self.assertNotIn("NOPE", out)


class WorldMoversTest(unittest.TestCase):
    def test_world_rows(self):
        rows = [{"symbol": "NASDAQ:NVDA", "description": "NVIDIA", "close": 180.0, "change": -3.5, "volume": 2e8, "Value.Traded": 3.6e10, "market_cap_basic": 4.4e12, "currency": "USD"},
                {"symbol": "NASDAQ:NVDA", "close": 180.0, "change": -3.5, "Value.Traded": 1},  # same listing twice
                {"symbol": "NOWHERE:XYZ", "close": 1.0, "change": 50.0, "Value.Traded": 1e7},       # no PersonalBB id
                {"symbol": "NYSE:ZZZ", "close": 10.0, "change": None, "Value.Traded": 1e7}]     # no trade today
        out = movers.world_rows(rows, "america")
        self.assertEqual([r["ticker"] for r in out], ["NVDA.US"])
        self.assertAlmostEqual(out[0]["change_pct"], -0.035)
        self.assertEqual(out[0]["traded"], 3.6e10)

    def test_markets_lists_indexes_per_market(self):
        d = movers.h_markets({})
        us = next(m for m in d["markets"] if m["id"] == "US")
        self.assertIn("^GSPC", [x["id"] for x in us["indexes"]])
        self.assertFalse(any(x["id"] == "000001.SS" for m in d["markets"] for x in m["indexes"]))

    def test_unknown_index_refused(self):
        with self.assertRaises(ValueError):
            movers.h_movers({"market": "US", "universe": "^NOPE"})


class RegionWeightsTest(unittest.TestCase):
    def test_cap_weights_follow_member_value(self):
        from personalbb_worker import config, marketmap
        qs = {s.upper(): {"ret": 0.01, "last": 1.0, "time": "2026-11-25T15:00:00Z"} for s in ("^GSPC", "^BVSP", "^GDAXI", "^DJI")}
        with mock.patch.object(config, "BRAPI_TOKEN", "test"), mock.patch.object(marketmap, "quotes", return_value=(qs, [])),              mock.patch.object(W, "weights", return_value={"^GSPC": 6e13, "^BVSP": 6e11, "^GDAXI": 2e12}):
            d = marketmap.by_region("cap")
            e = marketmap.by_region("equal")
        self.assertEqual(d["region_weights"], "cap")
        ws = {m["ticker"]: m["weight"] for g in d["groups"] for m in g["members"]}
        self.assertGreater(ws["^GSPC"], ws["^GDAXI"])
        self.assertGreater(ws["^GDAXI"], ws["^BVSP"])
        self.assertEqual(ws["^DJI"], 0.0)  # no value given: out of the weighted map, and the note says so
        self.assertIn("^DJI", d["notes"][0]["en"])
        self.assertEqual(e["region_weights"], "equal")


if __name__ == "__main__":
    unittest.main()
