"""brapi v2 company client (sources/brapi_stocks.py) and the v2-first path of brapi_pro.fundamentals().

Network is mocked; payloads are trimmed copies of brapi v2 answers for the public test ticker PETR4 (2026-11-29) and
keep their field names and units (ratios as fractions, money in currency units)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
import urllib.parse
from unittest import mock

from personalbb_worker import comps, config, net
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_pro, brapi_stocks as bs

QUOTE = {"shortName": "PETR4", "longName": "Petroleo Brasileiro SA Pfd", "currency": "BRL", "regularMarketPrice": 42.14,
         "marketCap": 577694733644, "logourl": "https://icons.brapi.dev/icons/PETR4.svg"}
PROFILE = {"sector": "Energia", "sectorDisp": "Energia", "industryDisp": "Petróleo e Gás Integrado", "cnpj": "33000167000101"}
STATS = {"enterpriseValue": 843000198548.54, "sharesOutstanding": 12888732761, "priceToBook": 1.0761509,
         "netIncomeToCommon": 140421000000, "trailingEps": 10.894864732155805, "enterpriseToRevenue": 1.4289593,
         "enterpriseToEbitda": 2.9087427, "marketCap": 543131198548.54, "trailingPE": 3.8678772,
         "earningsPerShare": 10.894864732155805, "dividendYield": 0.0867, "beta": 0.5178894}
FIN = {"totalCash": 62636000000, "ebitda": 289816000000, "totalDebt": 362505000000, "totalRevenue": 589940000000,
       "returnOnEquity": 0.27822778, "grossProfits": 307287000000, "grossMargins": 0.5208784, "ebitdaMargins": 0.4912635,
       "profitMargins": 0.23848528, "debtToEquity": 0.71826124, "targetMeanPrice": None}
INC = [{"type": "yearly", "endDate": "2025-12-31", "consolidationType": "consolidated", "totalRevenue": 497549000000,
        "costOfRevenue": -260551000000, "grossProfit": 236998000000, "ebit": 145628000000, "netIncome": 110605000000,
        "cleanNopat": 96114479999.99998, "basicEarningsPerCommonShare": 8.54}]
BAL = [{"type": "yearly", "endDate": "2025-12-31", "consolidationType": "consolidated", "totalAssets": 1223389000000,
        "totalCurrentAssets": 140026000000, "shareholdersEquity": 417587000000, "cash": 35608000000}]
CF = [{"type": "yearly", "endDate": "2025-12-31", "consolidationType": "consolidated", "operatingCashFlow": 200333000000}]
DATA = {"quote": QUOTE, "profile": PROFILE, "statistics": STATS, "financial-data": FIN, "income-statement": INC,
        "balance-sheet": BAL, "cash-flow": CF, "value-added": []}


def fake_v2(calls=None, omit=(), fail=()):
    """net.get_json stand-in for /api/v2/stocks/<endpoint>?symbols=…; every symbol answers with PETR4's data."""
    def get(url, source):
        path, _, qs = url.partition("?")
        q = dict(urllib.parse.parse_qsl(qs))
        assert q.pop("token", None) == config.BRAPI_TOKEN and config.BRAPI_TOKEN not in source
        ep = path.rsplit("/", 1)[1]
        if calls is not None:
            calls.append((ep, q))
        if "/v2/" not in path:
            raise AssertionError(f"v1 called: {path}")
        if ep in fail:
            raise SourceError("brapi v2", "HTTP 500", 500)
        syms = q["symbols"].split(",")
        return {"results": [{"requestedSymbol": s, "symbol": s, "changed": False, "data": DATA[ep]}
                            for s in syms if s not in omit]}
    return get


def clear():
    conn = bs._db()
    for t in ("brapi_v2_stock", "brapi_v2_doc"):
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM brapi_pro_quote")
    conn.commit()


class _Live(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test"),
                   mock.patch("personalbb_worker.analyst.snapshot", side_effect=LookupError("sem rede"))]
        for p in self._p:
            p.start()
            self.addCleanup(p.stop)  # stopped even when the rest of setUp fails (a leaked patch breaks later modules)
        brapi_pro._db()
        clear()


class ParamsTest(unittest.TestCase):
    def test_stock_params(self):
        self.assertEqual(bs.stock_params("balance-sheet", "quarterly", "2024-01-01", "2024-12-31"),
                         {"period": "quarterly", "startDate": "2024-01-01", "endDate": "2024-12-31"})
        self.assertEqual(bs.stock_params("statistics", None, None, None, "history"), {"mode": "history", "period": "annual"})
        self.assertEqual(bs.stock_params("profile", "quarterly"), {})  # profile has no period
        self.assertEqual(bs.stock_params("cash-flow", mode="history"), {})  # mode only on statistics / financial-data
        for bad in (dict(period="monthly"), dict(start="2024/01/01")):
            with self.assertRaises(ValueError):
                bs.stock_params("balance-sheet", **bad)
        with self.assertRaises(ValueError):
            bs.stock_params("statistics", mode="all")
        with self.assertRaises(ValueError):
            bs.stock_params("dividends")

    def test_network_and_revenue_params(self):
        self.assertEqual(bs.network_params("petr4", "3", "2,5", "false", "true", "100"),
                         {"symbol": "PETR4", "depth": 3, "minPercent": 2.5, "includePersons": "false",
                          "listedOnly": "true", "limit": 100})
        for kw in (dict(depth=5), dict(min_percent=101), dict(limit=0), dict(include_persons="maybe")):
            with self.assertRaises(ValueError):
                bs.network_params(**kw)
        with self.assertRaises(ValueError):
            bs.year_params(2025, 2024)
        self.assertEqual(bs.activity_code("Oil_Gas.Upstream"), "oil_gas.upstream")
        with self.assertRaises(ValueError):
            bs.activity_code("oil gas; drop")
        with self.assertRaises(ValueError):
            bs.revenue_sources([], [])
        with self.assertRaises(ValueError):
            bs.revenue_sources([], ["123"])


class SeriesTest(_Live):
    def test_batches_cache_and_stale(self):
        calls = []
        syms = [f"T{i:03d}3" for i in range(25)]
        with mock.patch.object(net, "get_json", side_effect=fake_v2(calls, omit=("T0053",))), \
                mock.patch.object(bs, "_now", return_value=1000.0):
            res = bs.stock("balance-sheet", syms, "quarterly")
        self.assertEqual([len(q["symbols"].split(",")) for _, q in calls], [20, 5])
        self.assertEqual(calls[0][1]["period"], "quarterly")
        self.assertEqual(res["missing"], ["T0053"])
        self.assertEqual(res["records"]["T0013"]["source"], "brapi v2")
        with mock.patch.object(net, "get_json", side_effect=AssertionError("network")), \
                mock.patch.object(bs, "_now", return_value=1000.0 + bs.TTL - 1):
            self.assertFalse(bs.stock("balance-sheet", ["T0013"], "quarterly")["records"]["T0013"]["stale"])
        with mock.patch.object(net, "get_json", side_effect=SourceError("brapi v2", "HTTP 500", 500)), \
                mock.patch.object(bs, "_now", return_value=1000.0 + bs.TTL + 1):
            res = bs.stock("balance-sheet", ["T0013"], "quarterly")
        self.assertTrue(res["records"]["T0013"]["stale"])
        self.assertTrue(res["errors"])

    def test_token_and_fixtures(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(net, "get_json") as g:
            with self.assertRaises(brapi_pro.TokenMissing):
                bs.stock("profile", ["PETR4"])
            g.assert_not_called()
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_json") as g:
            self.assertEqual(bs.stock("profile", ["PETR4"])["missing"], ["PETR4"])
            with self.assertRaises(SourceError):
                bs.revenue_activities()
            g.assert_not_called()

    def test_activities_need_no_token(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), \
                mock.patch.object(net, "get_json", return_value={"activities": [{"code": "energy", "label": "Energia"}]}) as g:
            d = bs.revenue_activities("energy")
        self.assertEqual(d["data"]["activities"][0]["code"], "energy")
        self.assertIn("activity=energy", g.call_args[0][0])
        self.assertNotIn("token=", g.call_args[0][0])


class AdapterTest(_Live):
    def test_v1_shape(self):
        with mock.patch.object(net, "get_json", side_effect=fake_v2()):
            res = bs.v1_records(["PETR4"], list(brapi_pro.MODULES))
        d = res["records"]["PETR4"]
        self.assertEqual(d["regularMarketPrice"], 42.14)
        self.assertEqual(d["defaultKeyStatistics"]["trailingPE"], STATS["trailingPE"])
        self.assertEqual(d["priceEarnings"], STATS["trailingPE"])  # v1 copies it to the top level
        self.assertEqual(d["incomeStatementHistory"][0]["endDate"], "2025-12-31")
        self.assertEqual(d["summaryProfile"]["sectorDisp"], "Energia")
        # COMP reads the adapted record exactly as it read v1 (same fields, ratios as fractions)
        m = comps.metrics({"ticker": "PETR4", "data": d})
        self.assertAlmostEqual(m["pe"], 3.8678772)
        self.assertAlmostEqual(m["dy"], 0.0867)
        self.assertAlmostEqual(m["roe"], 0.27822778)
        self.assertAlmostEqual(m["ev_ebitda"], 2.9087427)
        self.assertAlmostEqual(m["net_debt_ebitda"], (362505000000 - 62636000000) / 289816000000)
        self.assertEqual(m["basis"]["roic"], "computed")

    def test_quarterly_and_history_modules_map(self):
        calls = []
        with mock.patch.object(net, "get_json", side_effect=fake_v2(calls)):
            bs.v1_records(["PETR4"], ["incomeStatementHistoryQuarterly", "defaultKeyStatisticsHistory"])
        got = {(ep, tuple(sorted((k, v) for k, v in q.items() if k != "symbols"))) for ep, q in calls}
        self.assertIn(("income-statement", (("period", "quarterly"),)), got)
        self.assertIn(("statistics", (("mode", "history"), ("period", "annual"))), got)

    def test_any_endpoint_failure_raises(self):
        with mock.patch.object(net, "get_json", side_effect=fake_v2(fail=("financial-data",))):
            with self.assertRaises(SourceError):
                bs.v1_records(["PETR4"], list(brapi_pro.MODULES))


class FundamentalsV2FirstTest(_Live):
    def test_v2_first_then_cache(self):
        with mock.patch.object(net, "get_json", side_effect=fake_v2()):
            res = brapi_pro.fundamentals(["PETR4"])
        rec = res["records"]["PETR4"]
        self.assertEqual((rec["api"], rec["source"], res["source"]), ("v2", "brapi v2", "brapi v2"))
        self.assertNotIn("v2_error", res)
        with mock.patch.object(net, "get_json", side_effect=AssertionError("network")):
            again = brapi_pro.fundamentals(["PETR4"])
        self.assertEqual(again["records"]["PETR4"]["api"], "v2")

    def test_v1_fallback_when_v2_fails(self):
        def get(url, source):
            if "/v2/" in url:
                raise SourceError("brapi v2", "HTTP 403", 403)
            batch = url.split("/quote/")[1].split("?")[0].split(",")
            return {"results": [{"symbol": t, "regularMarketPrice": 10.0, "defaultKeyStatistics": {"trailingPE": 5.0}}
                                for t in batch]}
        with mock.patch.object(net, "get_json", side_effect=get):
            res = brapi_pro.fundamentals(["PETR4", "VALE3"])
        self.assertEqual({r["api"] for r in res["records"].values()}, {"v1"})
        self.assertEqual(res["source"], "brapi Pro")
        self.assertIn("403", res["v2_error"])

    def test_v1_only_for_the_ticker_v2_omits(self):
        seen_v1 = []

        def get(url, source):
            if "/v2/" in url:
                return fake_v2(omit=("ZZZZ3",))(url, source)
            seen_v1.append(url.split("/quote/")[1].split("?")[0])
            return {"results": [{"symbol": "ZZZZ3", "regularMarketPrice": 1.0}]}
        with mock.patch.object(net, "get_json", side_effect=get):
            res = brapi_pro.fundamentals(["PETR4", "ZZZZ3"])
        self.assertEqual(seen_v1, ["ZZZZ3"])
        self.assertEqual(res["records"]["PETR4"]["api"], "v2")
        self.assertEqual(res["records"]["ZZZZ3"]["api"], "v1")
        self.assertIn("ZZZZ3", res["v2_error"])

    def test_comps_reports_v2_source(self):
        with mock.patch.object(net, "get_json", side_effect=fake_v2()):
            r = comps.comps("PETR4", "VALE3")
        self.assertEqual(r["source"], "brapi v2")
        self.assertAlmostEqual(r["target"]["pe"], 3.8678772)


if __name__ == "__main__":
    unittest.main()
