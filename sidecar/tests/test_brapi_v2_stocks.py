"""brapi v2 in the equity price path (sources/brapi.py): v2 first, v1 fallback, the same answer and corrections either
way; the v2 asset list (brapi_pro.quote_list, movers). Network mocked; payloads follow brapi's OpenAPI spec and the
live public answers for MGLU3 / ITUB4 of 2026-11-29 (trimmed)."""

from _isolation import TMP as _TMP  # noqa: F401

import copy
import json
import unittest
import urllib.parse
from unittest import mock

from personalbb_worker import config, movers, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi, brapi_pro

T = "ZZV2"  # suffix with a digit per test so cache keys never collide

BARS = [  # two daily bars around a share event; close split-adjusted, adjustedClose with proceeds, raw* as traded
    {"date": 1765767600, "open": 9.5714, "high": 9.6762, "low": 9.3619, "close": 9.3714, "volume": 17724000,
     "adjustedClose": 9.2842},
    {"date": 1767063600, "open": 9.21, "high": 9.24, "low": 8.87, "close": 8.94, "volume": 12866200, "adjustedClose": 8.8567},
]
RAW = [{"rawOpen": 10.05, "rawHigh": 10.16, "rawLow": 9.83, "rawClose": 9.84}, {"rawOpen": 9.21, "rawHigh": 9.24,
                                                                                 "rawLow": 8.87, "rawClose": 8.94}]
CASH = [
    {"assetIssued": "BRITUBACNPR1", "paymentDate": "2008-01-02T03:00:00.000Z", "rate": 0.5, "relatedTo": "",
     "approvedOn": "2007-09-01T03:00:00.000Z", "isinCode": "BRITUBACNPR1", "label": "JCP",
     "lastDatePrior": "2007-09-27T03:00:00.000Z", "exDate": None, "remarks": ""},
    {"assetIssued": "BRITUBACNPR1", "paymentDate": "2012-01-02T03:00:00.000Z", "rate": 0.2, "relatedTo": "",
     "approvedOn": "2011-10-01T03:00:00.000Z", "isinCode": "BRITUBACNPR1", "label": "DIVIDENDO",
     "lastDatePrior": "2011-10-20T03:00:00.000Z", "exDate": None, "remarks": ""},
]
STOCK = [  # a misdated row (MISDATED_EVENTS) and a net-zero reverse split (NET_ZERO_EVENTS), as brapi lists them
    {"assetIssued": "BRITUBACNPR1", "factor": 2, "completeFactor": "2 para 1", "approvedOn": None,
     "isinCode": "BRITUBACNPR1", "label": "BONIFICACAO", "lastDatePrior": "2007-10-01T03:00:00.000Z", "exDate": None},
    {"assetIssued": "BRITUBACNPR1", "factor": 0.01, "completeFactor": "1 para 100", "approvedOn": None,
     "isinCode": "BRITUBACNPR1", "label": "GRUPAMENTO", "lastDatePrior": "2011-10-31T03:00:00.000Z", "exDate": None},
]
SNAP = {"shortName": "ZZ PN", "longName": "Zeta SA", "currency": "BRL", "regularMarketPrice": 8.94,
        "regularMarketChangePercent": 1.2, "regularMarketTime": "2026-11-29T06:59:39.000Z", "marketCap": 8.2e9,
        "regularMarketVolume": 12866200, "fiftyTwoWeekHigh": 13.93, "fiftyTwoWeekLow": 3.76,
        "logourl": "https://icons.brapi.dev/icons/X.svg"}


def v1_payload(t, raw=False):
    bars = [{**b, **(r if raw else {})} for b, r in zip(BARS, RAW)]
    return {"results": [{"symbol": t, **SNAP, "historicalDataPrice": bars, "usedRange": "3mo", "usedInterval": "1d",
                         "dividendsData": {"cashDividends": copy.deepcopy(CASH), "stockDividends": copy.deepcopy(STOCK),
                                           "subscriptions": []}}]}


def v2_payloads(t, raw=False, changed_to=None):
    sym = changed_to or t
    head = {"requestedSymbol": t, "symbol": sym, "changed": bool(changed_to)}
    cash = [{**c, **({"rawRate": c["rate"] * 2} if raw else {})} for c in copy.deepcopy(CASH)]
    return {
        "historical": {"results": [{**head, "data": {"usedInterval": "1d", "usedRange": "3mo", "historicalDataPrice":
                                                     [{**b, **(r if raw else {})} for b, r in zip(BARS, RAW)]}}]},
        "dividends": {"results": [{**head, "data": {"cashDividends": cash, "stockDividends": copy.deepcopy(STOCK),
                                                    "subscriptions": []}}]},
        "quote": {"results": [{**head, "data": dict(SNAP)}]},
    }


class Net:
    """URL-dispatching fake for brapi.get_json: records every call (path, params without the token)."""

    def __init__(self, t, v2=None, v1=None, fail=None):
        self.t, self.v2, self.v1, self.fail, self.calls = t, v2, v1, fail or {}, []

    def __call__(self, url, source, *a, **k):
        u = urllib.parse.urlsplit(url)
        params = dict(urllib.parse.parse_qsl(u.query))
        params.pop("token", None)
        path = u.path.replace("/api/v2/stocks/", "v2:").replace("/api/quote/", "v1:")
        self.calls.append((path, params))
        for key, err in self.fail.items():
            if path.startswith(key):
                raise err
        if path.startswith("v2:"):
            return copy.deepcopy(self.v2[path[3:]])
        return copy.deepcopy(self.v1)

    def paths(self):
        return [p for p, _ in self.calls]


def strip(d):
    return {k: v for k, v in d.items() if k not in ("ingested_at", "brapi_api", "brapi_v2_error")}


class _Base(unittest.TestCase):
    n = 0

    def setUp(self):
        _Base.n += 1
        self.t = f"{T}{_Base.n}"
        brapi._v2_skip.clear()
        brapi._raw_refused["until"] = 0.0
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test")]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()


class PricePathTest(_Base):
    def test_v2_answer_equals_v1_answer(self):
        """Same keys and values (prices.v1 callers, cached_quote), corrections applied identically."""
        v2 = Net(self.t, v2=v2_payloads(self.t))
        with mock.patch.object(brapi, "get_json", v2):
            a = brapi.quote(self.t, "3mo")
        self.assertEqual(sorted(v2.paths()), ["v2:dividends", "v2:historical", "v2:quote"])
        hist = dict(v2.calls)["v2:historical"]
        self.assertEqual(hist, {"symbols": self.t, "range": "3mo", "interval": "1d", "sortOrder": "asc", "includeRaw": "true"})
        self.assertEqual(dict(v2.calls)["v2:dividends"], {"symbols": self.t, "sortBy": "lastDatePrior", "sortOrder": "desc",
                                                         "includeRaw": "true"})  # v1's order of the proceeds
        self.assertEqual(a["brapi_api"], "v2")
        bars_v2 = store.rows("SELECT date, open, high, low, close, volume, source FROM price_bar WHERE ticker=? ORDER BY date",
                             (self.t,))
        store.db().execute("DELETE FROM price_bar WHERE ticker=?", (self.t,))
        store.db().commit()
        t1 = self.t + "B"
        v1 = Net(t1, v1=v1_payload(t1))
        with mock.patch.object(config, "BRAPI_TOKEN", None), mock.patch.object(brapi, "get_json", v1):
            b = brapi.quote(t1, "3mo")
        self.assertEqual(v1.paths(), [f"v1:{t1}"])
        self.assertEqual(v1.calls[0][1], {"range": "3mo", "interval": "1d", "dividends": "true"})  # today's request
        self.assertEqual(b["brapi_api"], "v1")
        self.assertNotIn("brapi_v2_error", b)  # no token: v2 not tried, nothing to report
        self.assertEqual(strip(a), {**strip(b), "ticker": self.t})
        bars_v1 = store.rows("SELECT date, open, high, low, close, volume, source FROM price_bar WHERE ticker=? ORDER BY date",
                             (t1,))
        self.assertEqual(bars_v2, bars_v1)
        # the corrections: the misdated 2007 row moved to its last cum date, the 2011 reverse split neutralised
        ev = {e["date"]: e for e in a["share_events"]}
        self.assertIn("2007-09-28", ev)
        self.assertEqual(ev["2007-09-28"]["factor"], 2)
        self.assertEqual(ev["2011-10-31"]["factor"], 1.0)
        self.assertEqual(ev["2011-10-31"]["factor_listed"], 0.01)
        d07 = next(d for d in a["dividends"] if d["ex_date"] == "2007-09-27")
        # brapi's rate is already in current shares (v5): kept, not divided again; the declared amount is estimated
        # with our factor (2: the net-zero event left out)
        self.assertAlmostEqual(d07["rate"], 0.5)
        self.assertAlmostEqual(d07["rate_declared"], 1.0)
        self.assertEqual(d07["rate_basis"], "brapi")
        self.assertNotIn("rate_raw", d07)  # no includeRaw field in this answer: the key stays out

    def test_include_raw_kept_beside_the_adjusted_values(self):
        v2 = Net(self.t, v2=v2_payloads(self.t, raw=True))
        with mock.patch.object(brapi, "get_json", v2):
            a = brapi.quote(self.t, "3mo")
        raw = brapi.raw_bars(self.t)
        self.assertEqual(raw["2025-12-15"]["close_raw"], 9.84)
        self.assertEqual(raw["2025-12-15"]["open_raw"], 10.05)
        adj = store.one("SELECT close FROM price_bar WHERE ticker=? AND date='2025-12-15'", (self.t,))
        self.assertEqual(adj["close"], 9.3714)  # price_bar keeps brapi's adjusted close: meaning unchanged
        d07 = next(d for d in a["dividends"] if d["ex_date"] == "2007-09-27")
        self.assertEqual(d07["rate_raw"], 1.0)
        self.assertEqual(d07["rate_declared"], 1.0)  # the declared amount (rawRate) is restated once by our factors
        self.assertAlmostEqual(d07["rate"], 0.5)
        self.assertNotIn("rate_basis", d07)

    def test_include_raw_refused_asks_again_without_it(self):
        class N(Net):
            def __call__(self, url, source, *a, **k):
                params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
                if params.get("includeRaw"):
                    self.calls.append(("refused", params))
                    raise SourceError("brapi", "HTTP 403", 403)
                return super().__call__(url, source)
        net = N(self.t, v2=v2_payloads(self.t))
        with mock.patch.object(brapi, "get_json", net):
            a = brapi.quote(self.t, "3mo")
        self.assertEqual(a["brapi_api"], "v2")
        self.assertGreater(brapi._raw_refused["until"], 0)
        n = len(net.calls)
        with mock.patch.object(brapi, "get_json", net):
            brapi.quote(self.t, "5d")
        self.assertTrue(all(not p.get("includeRaw") for _, p in net.calls[n:]))  # not asked again for a while

    def test_v2_failure_falls_back_to_v1(self):
        net = Net(self.t, v2=v2_payloads(self.t), v1=v1_payload(self.t),
                  fail={"v2:historical": SourceError("brapi", "HTTP 500", 500)})
        with mock.patch.object(brapi, "get_json", net):
            a = brapi.quote(self.t, "3mo")
        self.assertEqual(a["brapi_api"], "v1")
        self.assertIn("HTTP 500", a["brapi_v2_error"])
        self.assertEqual(net.paths()[-1], f"v1:{self.t}")
        self.assertEqual(a["price"], 8.94)
        self.assertTrue(brapi.v2_wanted(self.t))  # a 5xx is transient: v2 is tried again next time

    def test_refusal_and_swapped_ticker_skip_v2_for_a_while(self):
        net = Net(self.t, v2=v2_payloads(self.t), v1=v1_payload(self.t),
                  fail={"v2:dividends": SourceError("brapi", "HTTP 400", 400)})  # e.g. a FII on /stocks/dividends
        with mock.patch.object(brapi, "get_json", net):
            brapi.quote(self.t, "3mo")
        self.assertFalse(brapi.v2_wanted(self.t))
        t2 = self.t + "X"
        net = Net(t2, v2=v2_payloads(t2, changed_to="NEWC3"), v1=v1_payload(t2))
        with mock.patch.object(brapi, "get_json", net):
            a = brapi.quote(t2, "3mo")
        self.assertEqual(a["brapi_api"], "v1")
        self.assertIn("NEWC3", a["brapi_v2_error"])
        self.assertFalse(brapi.v2_wanted(t2))

    def test_index_symbols_stay_on_v1(self):
        net = Net("^ZZ", v1=v1_payload("^ZZ"))
        with mock.patch.object(brapi, "get_json", net):
            brapi.quote(f"^ZZ{self.n}", "5d")
        self.assertEqual(len(net.calls), 1)
        self.assertTrue(net.paths()[0].startswith("v1:"))

    def test_both_fail_serves_stale_copy(self):
        net = Net(self.t, v2=v2_payloads(self.t))
        with mock.patch.object(brapi, "get_json", net):
            brapi.quote(self.t, "3mo")
        key = brapi.cache_key(self.t, "3mo")
        rec = json.loads(store.kv_get(key))
        rec["epoch"] -= 10 * brapi.TTL
        store.kv_set(key, json.dumps(rec))
        with mock.patch.object(brapi, "get_json", side_effect=SourceError("brapi", "HTTP 502", 502)):
            a = brapi.quote(self.t, "3mo")
        self.assertTrue(a["stale"])
        self.assertIn("HTTP 502", a["stale_error"])

    def test_single_flight_one_v2_round_per_key(self):
        net = Net(self.t, v2=v2_payloads(self.t))
        with mock.patch.object(brapi, "get_json", net):
            brapi.quote(self.t, "1mo")
            brapi.quote(self.t, "1mo")  # cached
        self.assertEqual(len(net.calls), 3)


class AssetListTest(_Base):
    V2_ROW = {"symbol": "AAAA3", "name": "A SA", "longName": "A", "assetType": "stock", "subType": "stock",
              "exchange": "B3", "currency": "BRL", "sector": "Finance", "subsector": "Bancos", "isActive": True,
              "logoUrl": "https://icons.brapi.dev/icons/AAAA3.svg",
              "quote": {"lastPrice": 16.07, "changePercent": 1.52, "volume": 151343700, "marketCap": 1.7e11}}
    V1_ROW = {"stock": "AAAA3", "name": "A SA", "close": 16.07, "change": 1.52, "volume": 151343700, "market_cap": 1.7e11,
              "logo": "https://icons.brapi.dev/icons/AAAA3.svg", "sector": "Finance", "subsector": "Bancos",
              "type": "stock", "subType": "stock"}

    def setUp(self):
        super().setUp()
        conn = brapi_pro._db()
        conn.execute("DELETE FROM brapi_pro_list")
        conn.commit()
        store.db().execute("DELETE FROM kv WHERE k LIKE 'movers:%'")
        store.db().commit()

    def test_v2_item_maps_to_the_v1_keys(self):
        self.assertEqual(brapi_pro.v2_list_item(self.V2_ROW), self.V1_ROW)

    def test_quote_list_v2_then_v1(self):
        calls = []

        def fake(url, source, *a, **k):
            calls.append(url.split("?")[0])
            if "/v2/tickers" in url:
                return {"results": [self.V2_ROW, {**self.V2_ROW, "symbol": "GONE3", "isActive": False}],
                        "pagination": {"hasNextPage": False}}
            raise AssertionError("v1 not needed")
        with mock.patch.object(brapi_pro.net, "get_json", side_effect=fake):
            lst = brapi_pro.quote_list()
        self.assertEqual(lst["stocks"], [self.V1_ROW])
        self.assertEqual(lst["brapi_api"], "v2")
        brapi_pro._db().execute("DELETE FROM brapi_pro_list")

        def broken(url, source, *a, **k):
            if "/v2/tickers" in url:
                raise SourceError("brapi", "HTTP 503", 503)
            return {"stocks": [self.V1_ROW], "hasNextPage": False}
        with mock.patch.object(brapi_pro.net, "get_json", side_effect=broken):
            lst = brapi_pro.quote_list(force=True)
        self.assertEqual(lst["stocks"], [self.V1_ROW])
        self.assertEqual(lst["brapi_api"], "v1")
        self.assertIn("HTTP 503", lst["brapi_v2_error"])

    def test_quote_list_v2_pages_and_cache(self):
        pages = [{"results": [self.V2_ROW], "pagination": {"hasNextPage": True}},
                 {"results": [{**self.V2_ROW, "symbol": "BBBB3"}], "pagination": {"hasNextPage": False}}]
        with mock.patch.object(brapi_pro.net, "get_json", side_effect=pages) as g:
            lst = brapi_pro.quote_list()
            brapi_pro.quote_list()
        self.assertEqual(g.call_count, 2)  # two pages, then cached
        self.assertEqual([s["stock"] for s in lst["stocks"]], ["AAAA3", "BBBB3"])
        self.assertIn("page=2", g.call_args[0][0])

    def test_movers_filters_cached_v2_rows_before_ranking(self):
        quote = self.V2_ROW["quote"]
        data = {"results": [
            self.V2_ROW,
            {**self.V2_ROW, "symbol": "BBBB11", "subType": "unit", "quote": {**quote, "marketCap": 8e9}},
            {**self.V2_ROW, "symbol": "CCCC11", "subType": "unit", "quote": {**quote, "marketCap": 9e9}},
            {**self.V2_ROW, "symbol": "DDDD11", "subType": "unit", "sector": "Utilities"},
        ]}
        with mock.patch.object(movers, "get_json", return_value=data) as fetch:
            initial = movers.h_movers({})
            filtered = movers.h_movers({"subType": "unit", "sector": "Finance", "sortBy": "marketCap"})
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(initial["sectors"], ["Finance", "Utilities"])
        self.assertEqual([row["ticker"] for row in filtered["active"]], ["CCCC11", "BBBB11"])
        self.assertEqual(filtered["universe"], 2)

    def test_movers_universe_v2_and_fallback(self):
        pages = [{"results": [self.V2_ROW], "pagination": {"hasNextPage": False}}]
        with mock.patch.object(movers, "get_json", side_effect=pages) as g:
            u = movers.universe("stock")
        self.assertIn("/api/v2/tickers?", g.call_args[0][0])
        self.assertEqual(u[0]["ticker"], "AAAA3")
        self.assertAlmostEqual(u[0]["change_pct"], 0.0152)
        store.db().execute("DELETE FROM kv WHERE k LIKE 'movers:%'")

        def fake(url, source):
            if "/v2/" in url:
                raise SourceError("brapi", "HTTP 500", 500)
            return {"stocks": [self.V1_ROW], "hasNextPage": False}
        with mock.patch.object(movers, "get_json", side_effect=fake):
            u2 = movers.universe("stock")
        self.assertEqual(u2, u)

    def test_no_token_lists_stay_on_v1(self):
        with mock.patch.object(config, "BRAPI_TOKEN", None), \
                mock.patch.object(movers, "get_json", return_value={"stocks": [self.V1_ROW], "hasNextPage": False}) as g:
            movers.universe("stock")
        self.assertEqual(g.call_count, 1)
        self.assertIn("/api/quote/list?", g.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
