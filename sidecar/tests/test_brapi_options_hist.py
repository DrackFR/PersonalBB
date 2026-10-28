"""brapi options archive: immutable caching, request counting/budget, 404 caching, token gate, monthly expiry rule (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_options_hist as H
from personalbb_worker.sources.brapi_pro import TokenMissing

CHAIN = {"underlying": "VALE3", "expirationDate": "2024-02-16", "date": "2024-01-19", "tradedOnly": True, "series": [
    {"symbol": "VALEB700", "underlyingSymbol": "VALE3", "side": "call", "strike": 70.0, "expirationDate": "2024-02-16",
     "date": 1705633200, "close": 1.5, "bid": 1.45, "ask": 1.55, "volume": 10000, "trades": 20},
]}
AHIST = {"option": {"symbol": "VALEB700", "side": "call", "strike": 70.0, "expirationDate": "2024-02-16", "analytics": [
    {"date": "2024-01-19", "optionPrice": 1.5, "underlyingPrice": 68.2, "priceSource": "close", "impliedVolatility": None},
    {"date": "2024-01-22", "optionPrice": 1.2, "underlyingPrice": 67.5, "priceSource": "close", "impliedVolatility": None},
]}}


class Fake:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, path, params, source):
        self.calls.append((path, dict(params), source))
        r = self.routes.get(path)
        if isinstance(r, Exception):
            raise r
        return r


class CacheTest(unittest.TestCase):
    def setUp(self):
        H._db().execute("DELETE FROM brapi_opt_hist")
        H._db().commit()
        self.fake = Fake({"v2/options/chain": CHAIN, "v2/options/analytics/history": AHIST,
                          "v2/options/historical": {"option": {"history": []}},
                          "v2/options/expirations": {"expirations": ["2024-02-16", "2024-01-19"]}})
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test"),
                   mock.patch.object(H, "_get", self.fake), mock.patch.object(H, "_today", lambda: "2026-10-28")]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()

    def test_past_chain_is_fetched_once_and_kept(self):
        b = H.Budget(10)
        c1 = H.chain("vale3", "2024-02-16", "2024-01-19", budget=b)
        self.assertEqual(c1["series"][0]["symbol"], "VALEB700")
        self.assertEqual(c1["series"][0]["quote_date"], "2024-01-19")  # unix seconds at 00:00 BRT
        self.assertFalse(c1["cached"])
        with mock.patch.object(H, "_now", lambda: 9e12):  # far future: an immutable row never expires
            c2 = H.chain("VALE3", "2024-02-16", "2024-01-19", budget=b)
        self.assertTrue(c2["cached"])
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(b.as_dict()["requests"], 1)
        self.assertEqual(b.as_dict()["cache_hits"], 1)
        path, params, _ = self.fake.calls[0]
        self.assertEqual(params, {"underlying": "VALE3", "expirationDate": "2024-02-16", "date": "2024-01-19"})
        self.assertNotIn("token", params)  # the token is added inside brapi_pro._get only

    def test_series_history_passes_window_and_maps_underlying(self):
        h = H.series_history("valeb700", "2024-02-16", "2024-01-19", strike=70.0, budget=H.Budget(5))
        self.assertEqual([b["date"] for b in h["bars"]], ["2024-01-19", "2024-01-22"])
        self.assertEqual(h["bars"][1]["close"], 1.2)  # optionPrice fills close when /historical has no bar
        self.assertEqual(h["bars"][0]["underlying_price"], 68.2)
        path, params, _ = self.fake.calls[0]
        self.assertEqual(path, "v2/options/analytics/history")
        self.assertEqual((params["startDate"], params["endDate"], params["sortOrder"]), ("2024-01-19", "2024-02-16", "asc"))
        self.assertEqual(len(self.fake.calls), 1)  # analytics had rows: /historical not needed
        H.series_history("VALEB700", "2024-02-16", "2024-01-19", strike=70.0, bars=True)
        self.assertEqual(self.fake.calls[-1][0], "v2/options/historical")

    def test_recent_data_has_a_ttl(self):
        with mock.patch.object(H, "_now", lambda: 1000.0):
            H.chain("VALE3", "2026-11-19", "2026-10-28")  # today's session: mutable
        with mock.patch.object(H, "_now", lambda: 1000.0 + H.TTL_RECENT - 1):
            self.assertTrue(H.chain("VALE3", "2026-11-19", "2026-10-28")["cached"])
        with mock.patch.object(H, "_now", lambda: 1000.0 + H.TTL_RECENT + 1):
            self.assertFalse(H.chain("VALE3", "2026-11-19", "2026-10-28")["cached"])
        self.assertEqual(len(self.fake.calls), 2)

    def test_past_404_cached_as_empty(self):
        self.fake.routes["v2/options/chain"] = SourceError(H.SOURCE, "HTTP 404", 404)
        c = H.chain("VALE3", "2010-02-16", "2010-01-19")
        self.assertEqual((c["series"], c["status"]), ([], 404))
        c = H.chain("VALE3", "2010-02-16", "2010-01-19")
        self.assertTrue(c["cached"])
        self.assertEqual(len(self.fake.calls), 1)

    def test_other_errors_raise_and_are_not_cached(self):
        self.fake.routes["v2/options/chain"] = SourceError(H.SOURCE, "HTTP 500", 500)
        with self.assertRaises(SourceError):
            H.chain("VALE3", "2011-02-16", "2011-01-19")
        with self.assertRaises(SourceError):
            H.chain("VALE3", "2011-02-16", "2011-01-19")
        self.assertEqual(len(self.fake.calls), 2)

    def test_429_retried_once(self):
        seq = [SourceError(H.SOURCE, "HTTP 429", 429), CHAIN]

        def flaky(path, params, source):
            self.fake.calls.append(path)
            r = seq.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        with mock.patch.object(H, "_get", flaky), mock.patch.object(H, "RETRY_429", 0):
            c = H.chain("VALE3", "2012-02-16", "2012-01-19", budget=H.Budget(1))
        self.assertEqual(len(c["series"]), 1)
        self.assertEqual(len(self.fake.calls), 2)

    def test_budget_and_usage(self):
        b = H.Budget(1)
        H.chain("VALE3", "2013-02-15", "2013-01-18", budget=b)
        with self.assertRaises(H.BudgetExceeded):
            H.chain("VALE3", "2013-03-15", "2013-02-15", budget=b)
        H.chain("VALE3", "2013-02-15", "2013-01-18", budget=b)  # cache hit: free even with the budget spent
        self.assertEqual(b.used, 1)
        u = H.usage()
        self.assertGreaterEqual(u["daily"][0]["requests"], 1)
        self.assertEqual(u["daily"][0]["day"], "2026-10-28")

    def test_reuses_opt_chain_cache(self):
        from personalbb_worker.sources import brapi_options as live
        import json
        live._db().execute("INSERT OR REPLACE INTO brapi_opt_raw VALUES (?,?,?,?,?,?)",
                           ("chain", "VALE3|2014-02-21|2014-01-17", json.dumps(CHAIN), 1.0, live.SOURCE, "2014-01-17T22:00:00+00:00"))
        live._db().commit()
        c = H.chain("VALE3", "2014-02-21", "2014-01-17")
        self.assertTrue(c["cached"])
        self.assertEqual(self.fake.calls, [])

    def test_token_gate_and_fixtures(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""):
            with self.assertRaises(TokenMissing):
                H.chain("VALE3", "2015-02-20", "2015-01-16")
            H.chain("PETR4", "2015-02-20", "2015-01-16")  # keyless sandbox: PETR* only
            self.assertEqual(self.fake.calls[-1][2], H.SANDBOX)
        with mock.patch.object(config, "MODE", "fixtures"), self.assertRaises(SourceError):
            H.chain("VALE3", "2016-02-19", "2016-01-15")

    def test_expirations(self):
        self.assertEqual(H.expirations("vale3"), ["2024-01-19", "2024-02-16"])
        self.assertEqual(self.fake.calls[0][1], {"underlying": "VALE3", "includeExpired": "true"})


class MonthlyExpiryTest(unittest.TestCase):
    LISTED = ["2020-06-15", "2021-02-22", "2021-04-19", "2021-05-21", "2024-03-01", "2024-03-08", "2024-03-15",
              "2024-03-22", "2024-03-28"]

    def test_monday_before_may_2021_friday_after(self):
        self.assertEqual(H.monthly_expiry(self.LISTED, 2020, 6), "2020-06-15")
        self.assertEqual(H.monthly_expiry(self.LISTED, 2021, 2), "2021-02-22")  # Carnaval week
        self.assertEqual(H.monthly_expiry(self.LISTED, 2021, 5), "2021-05-21")
        self.assertEqual(H.monthly_expiry(self.LISTED, 2024, 3), "2024-03-15")  # weeklies around it ignored
        self.assertIsNone(H.monthly_expiry(self.LISTED, 2024, 4))


if __name__ == "__main__":
    unittest.main()
