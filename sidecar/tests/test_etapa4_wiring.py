"""Etapa 4 wiring: every new GET route is registered and resolves to its module, portfolio-derived routes stay out of
ASK's API catalogue unless the portfolio is allowed, and an encodeURIComponent'd ticker ('%5EBVSP') still routes."""

from _isolation import TMP as _TMP  # noqa: F401

import http.client
import json
import re
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from personalbb_worker import ai, app

ROUTES = {
    "/api/cycl": "cycles", "/api/infl": "inflation", "/api/infl/bei": "inflation", "/api/credit": "credit",
    "/api/usdmon": "usdmon", "/api/yields/spreads": "curves", "/api/liq/holdings": "liquidity",
    "/api/liq/stock/PETR4": "liquidity", "/api/liq/market": "liquidity", "/api/liq/global": "liquidity",
    "/api/flow": "flow", "/api/vcon/^BVSP": "volcones", "/api/rmap": "regimemap", "/api/expo": "exposure",
    "/api/scen": "scenarios", "/api/rrg": "rrg", "/api/corm": "corrmap", "/api/anom": "anomalies",
    "/api/draw": "drawsignal", "/api/draw/^BVSP": "drawsignal",
}


def resolve(path):
    for pat, fn in app.ROUTES_GET:
        if re.match(pat, path):
            return fn.__module__.rsplit(".", 1)[-1]
    return None


class WiringTest(unittest.TestCase):
    def test_routes_resolve_to_their_modules(self):
        for path, mod in ROUTES.items():
            self.assertEqual(resolve(path), mod, path)

    def test_no_duplicate_patterns(self):
        pats = [p for p, _ in app.ROUTES_GET]
        self.assertEqual(len(pats), len(set(pats)))

    def test_portfolio_routes_private(self):
        for p in ("/api/expo", "/api/scen", "/api/liq/holdings", "/api/risk"):
            self.assertIsNotNone(ai.route_allowed(p, {}, False), p)
        for p in ("/api/liq/market", "/api/liq/stock/PETR4", "/api/cycl", "/api/rmap"):
            self.assertIsNone(ai.route_allowed(p, {}, False), p)


class EncodedPathTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_percent_encoded_caret_routes(self):
        stub = [(r"^/api/_wiring/([A-Za-z0-9.\-^]+)$", lambda q, tk: {"ticker": tk})]
        with mock.patch.object(app, "ROUTES_GET", stub + app.ROUTES_GET), mock.patch.object(app.license, "allowed", lambda p: True):
            st, body = self.get("/api/_wiring/%5EBVSP")
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(body)["ticker"], "^BVSP")
            self.assertEqual(self.get("/api/_wiring/PETR4")[0], 200)
            self.assertEqual(self.get("/api/_wiring/a%2Fb")[0], 404)  # decoded '/' still matches nothing


if __name__ == "__main__":
    unittest.main()
