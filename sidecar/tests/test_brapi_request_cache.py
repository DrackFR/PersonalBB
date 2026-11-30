"""brapi v2 screener / earnings / news answers are cached in the worker: the same request within the TTL costs one
brapi call; a failed refresh serves the stale copy; fixtures mode never touches the cache or the network."""

import _isolation  # noqa: F401

import time
import unittest
from unittest import mock

from personalbb_worker import config, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_news


class RequestCacheTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'brapiv2:%'")
        store.db().commit()

    def test_same_screen_twice_is_one_call(self):
        get = mock.Mock(return_value={"results": [{"symbol": "PETR4"}], "pagination": {"hasMore": False}})
        with mock.patch.object(brapi_news, "_get", get), mock.patch.object(config, "MODE", "live"):
            a = brapi_news.request("stocks/screener", {"sector": "Energy", "page": 1}, brapi_news.SCREEN)
            b = brapi_news.request("stocks/screener", {"page": 1, "sector": "Energy"}, brapi_news.SCREEN)
            brapi_news.request("stocks/screener", {"sector": "Finance", "page": 1}, brapi_news.SCREEN)
        self.assertEqual(a, b)
        self.assertEqual(get.call_count, 2)  # Energy once, Finance once

    def test_failed_refresh_serves_stale(self):
        get = mock.Mock(return_value={"items": [1]})
        with mock.patch.object(brapi_news, "_get", get), mock.patch.object(config, "MODE", "live"):
            brapi_news.request("news", {"limit": 5}, brapi_news.NEWS)
        get.side_effect = SourceError("brapi", "HTTP 500", 500)
        with mock.patch.object(brapi_news, "_get", get), mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(time, "time", return_value=time.time() + 3600):
            self.assertEqual(brapi_news.request("news", {"limit": 5}, brapi_news.NEWS), {"items": [1]})

    def test_uncached_route_and_fixtures_go_straight_through(self):
        get = mock.Mock(return_value={"x": 1})
        with mock.patch.object(brapi_news, "_get", get), mock.patch.object(config, "MODE", "live"):
            brapi_news.request("stocks/other", {}, ())
            brapi_news.request("stocks/other", {}, ())
        self.assertEqual(get.call_count, 2)
        with mock.patch.object(brapi_news, "_get", get), mock.patch.object(config, "MODE", "fixtures"):
            brapi_news.request("news", {}, ())
            brapi_news.request("news", {}, ())
        self.assertEqual(get.call_count, 4)


if __name__ == "__main__":
    unittest.main()
