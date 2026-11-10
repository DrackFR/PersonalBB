"""MCP bridge, worker side (mcp.py): catalogue, policy-checked GET, call caps and the call log (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import inspect
import json
import os
import unittest
from unittest import mock

from personalbb_worker import ai, ai_exposure, app, mcp
from personalbb_worker.net import SourceError

PRICES = r"^/api/prices/([A-Za-z0-9._^=\-]+)$"
FIN = r"^/api/fin/([A-Za-z0-9._^=\-]+)$"


class Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        mcp.reset()
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("PERSONALBB_MCP_PER_MIN", None)
        os.environ.pop("PERSONALBB_MCP_PER_DAY", None)
        self.clock = Clock()
        self.clk = mock.patch.object(mcp, "_now", self.clock)
        self.clk.start()

    def tearDown(self):
        self.clk.stop()
        self.env.stop()
        mcp.reset()

    def fake_routes(self, routes):
        return mock.patch.object(app, "ROUTES_GET", routes)

    def status(self, path: str) -> int:
        try:
            mcp.h_get({"path": path})
        except mcp.HttpError as e:
            return e.status
        except SourceError:
            return 502
        except (ValueError, LookupError):
            return 400
        return 200


class CatalogueTest(Base):
    @classmethod
    def setUpClass(cls):
        mcp.reset()
        cls.cat = mcp.catalogue()

    def test_shape(self):
        c = self.cat
        self.assertEqual(c["version"], 1)
        self.assertGreater(len(c["routes"]), 50)
        for r in c["routes"]:
            self.assertEqual(set(r), {"id", "pattern", "path", "example_path", "path_params", "query", "params_doc",
                                      "summary", "module", "category", "pinned"})
        ids = [r["id"] for r in c["routes"]]
        self.assertEqual(len(ids), len(set(ids)))
        cats = {k["key"]: k["count"] for k in c["categories"]}
        for r in c["routes"]:
            self.assertIn(r["category"], cats)
        self.assertEqual(sum(cats.values()), len(c["routes"]))
        self.assertTrue(all(k["label"] for k in c["categories"]))
        self.assertTrue(c["fields_count"] is None or c["fields_count"] > 0)
        json.dumps(c)  # serialisable as is

    def test_only_public_or_public_when(self):
        for r in self.cat["routes"]:
            cls = ai_exposure.route_class(r["pattern"])
            self.assertTrue(cls == ai_exposure.PUBLIC or r["pattern"] in ai_exposure.PUBLIC_WHEN, r["pattern"])

    def test_excludes_factset_never_personal_raw(self):
        paths = {r["path"] for r in self.cat["routes"]}
        patterns = {r["pattern"] for r in self.cat["routes"]}
        for p in patterns:
            low = p.lower()
            self.assertNotIn("/api/factset", low)
            self.assertNotIn("/api/mcp", low)
            self.assertNotIn("/api/xl/", low)
            self.assertFalse(mcp.excluded(p), p)
        for gone in ("/api/ledger", "/api/connectors", "/api/health", "/api/status", "/api/_routes", "/api/krns/img",
                     "/api/xl/bdp", "/api/ai/status"):
            self.assertNotIn(gone, paths)
        for p in patterns:
            self.assertNotEqual(ai_exposure.route_class(p), ai_exposure.NEVER)
        self.assertTrue(any(ai_exposure.route_class(p) == ai_exposure.NEVER for p, _ in app.ROUTES_GET))  # sanity

    def test_excluded_helper(self):
        for p in (r"^/api/factset/forward$", r"^/api/factset/fh/([A-Za-z0-9.\-]+)$", r"^/api/xl/bdp$",
                  r"^/api/krns/img$", r"^/api/health$", r"^/api/status$", r"^/api/_routes$", r"^/api/diag$",
                  r"^/api/mcp/get$"):
            self.assertTrue(mcp.excluded(p), p)
        for p in (PRICES, r"^/api/krns/news$", r"^/api/statusbar$", r"^/api/fx/cross$"):
            self.assertFalse(mcp.excluded(p), p)

    def test_pinned_resolve_and_are_public(self):
        pinned = self.cat["pinned"]
        self.assertGreaterEqual(len(pinned), 15)
        tools = [p["tool"] for p in pinned]
        self.assertEqual(len(tools), len(set(tools)))
        by_id = {r["id"]: r for r in self.cat["routes"]}
        for p in pinned:
            r = by_id[p["id"]]
            self.assertEqual(r["pinned"], p["tool"])
            self.assertEqual(ai_exposure.route_class(r["pattern"]), ai_exposure.PUBLIC)
            hit = ai_exposure.resolve(r["example_path"], app.ROUTES_GET)
            self.assertEqual(hit[0], r["pattern"], p)
            self.assertIsNone(ai.route_allowed(r["example_path"], {}, False), p)
        self.assertEqual(sum(1 for r in self.cat["routes"] if r["pinned"]), len(pinned))
        for must in ("quote_history", "financials", "macro_series", "yield_curve", "news_search", "fx_cross"):
            self.assertIn(must, tools)

    def test_pinned_dropped_when_not_public(self):
        def h(q):
            """X."""
            return {}

        def h2(q, ticker):
            """Y."""
            return {}
        with self.fake_routes([(r"^/api/ledger$", h), (PRICES, h2)]), \
                mock.patch.object(mcp, "PINNED", [("ledger", "/api/ledger"), ("quote_history", "/api/prices/{ticker}")]):
            mcp.reset()
            c = mcp.catalogue()
        mcp.reset()
        self.assertEqual([p["tool"] for p in c["pinned"]], ["quote_history"])
        self.assertEqual([r["path"] for r in c["routes"]], ["/api/prices/{ticker}"])


class GetTest(Base):
    def test_refusals_without_running_handlers(self):
        cases = {
            "/api/ledger": 403,                              # personal
            "/api/connectors": 403,                          # never
            "/api/health": 403,                              # never
            "/api/obt/PETR4?mode=market": 403,               # side effect (paid calls)
            "/api/hivg/PETR4?snapshot=1": 403,               # side effect (writes)
            "/api/portopt": 403,                             # personal unless explicit tickers
            "/api/factset/forward": 403,
            "/API/FACTSET/forward": 403,
            "/api//factset/forward": 403,
            "%2Fapi%2Ffactset%2Fforward": 403,
            "%252Fapi%252Ffactset%252Fforward": 403,
            "/api/%66actset/forward": 403,
            "/api/mcp/get?path=/api/prices/PETR4": 403,
            "/api/mcp/log": 403,
            "/api/xl/bdp?sec=PETR4&fld=PX_LAST&fmt=json": 403,  # public for ASK, but bytes unless fmt=json: not served
            "/api/krns/img?u=x": 403,
            "/api/_routes": 403,
            "/api/series/CIX:MINHA": 403,                    # names a custom index
            "/api/does-not-exist": 404,
            "https://evil.example/api/prices/PETR4": 400,
            "/api/../api/ledger": 400,
            "": 400,
        }
        ran = []

        def boom(*a, **k):
            ran.append(a)
            raise AssertionError("handler ran")
        routes = [(p, boom) for p, _ in app.ROUTES_GET]
        with self.fake_routes(routes):
            for path, want in cases.items():
                self.assertEqual(self.status(path), want, path)
        self.assertEqual(ran, [])
        log = mcp.h_log({})["calls"]
        self.assertEqual(len(log), len(cases))
        self.assertTrue(all(c["chars"] == 0 for c in log))

    def test_ok_with_provenance(self):
        seen = {}

        def h(q, ticker):
            seen.update(q=q, ticker=ticker)
            return {"ticker": ticker, "source": "B3 (fixture)", "as_of": "2026-11-09", "bars": [[1, 2]]}
        with self.fake_routes([(PRICES, h)]):
            out = mcp.h_get({"path": "/api/prices/PETR4?range=1y"})
        self.assertEqual(seen, {"q": {"range": "1y"}, "ticker": "PETR4"})
        self.assertEqual(out["ok"], True)
        self.assertEqual(out["route"], PRICES)
        self.assertEqual(out["source"], "B3 (fixture)")
        self.assertEqual(out["asof"], "2026-11-09")
        self.assertFalse(out["truncated"])
        self.assertEqual(json.loads(out["text"])["ticker"], "PETR4")
        self.assertEqual(out["chars"], len(out["text"]))
        self.assertEqual(set(out), {"ok", "route", "source", "asof", "text", "truncated", "chars"})

    def test_encoded_path_param(self):
        def h(q, ticker):
            return {"t": ticker}
        with self.fake_routes([(PRICES, h)]):
            out = mcp.h_get({"path": "/api/prices/%5EBVSP"})
        body = json.loads(out["text"])
        self.assertEqual(body["contract"], "prices.v1")  # C08: the MCP bridge carries contracts (lenient)
        self.assertEqual(body["t"], "^BVSP")  # the decoded path param reached the handler

    def test_public_when_with_explicit_query_runs(self):
        def h(q):
            return {"ok": q.get("tickers")}
        with self.fake_routes([(r"^/api/portopt$", h)]):
            out = mcp.h_get({"path": "/api/portopt?tickers=PETR4,VALE3"})
            self.assertEqual(json.loads(out["text"]), {"ok": "PETR4,VALE3"})
            self.assertEqual(self.status("/api/portopt?tickers=LEDGER"), 403)

    def test_size_cap(self):
        def h(q, ticker):
            return {"source": "x", "rows": [{"i": i, "pad": "y" * 200} for i in range(5000)]}
        with self.fake_routes([(PRICES, h)]):
            out = mcp.h_get({"path": "/api/prices/PETR4"})
        self.assertTrue(out["truncated"])
        self.assertLessEqual(out["chars"], ai.TOOL_RESULT_CHARS + 20)
        self.assertEqual(out["chars"], len(out["text"]))
        self.assertEqual(mcp.h_log({})["calls"][0]["chars"], out["chars"])

    def test_redaction_refuses_custom_index_in_result(self):
        def h(q, ticker):
            return {"source": "x", "note": "see MINHA.CIX"}
        with self.fake_routes([(PRICES, h)]):
            self.assertEqual(self.status("/api/prices/PETR4"), 403)

    def test_handler_errors(self):
        def src(q, ticker):
            raise SourceError("brapi", "down")

        def bad(q, ticker):
            raise ValueError("ticker inválido")

        def missing(q, ticker):
            raise LookupError("sem código CVM")
        with self.fake_routes([(PRICES, src), (FIN, bad)]):
            with self.assertRaises(SourceError):
                mcp.h_get({"path": "/api/prices/PETR4"})
            with self.assertRaises(ValueError) as cm:
                mcp.h_get({"path": "/api/fin/PETR4"})
            self.assertNotIsInstance(cm.exception, mcp.HttpError)
        with self.fake_routes([(PRICES, missing)]):
            with self.assertRaises(LookupError):  # a handler's LookupError stays 400, not 404
                mcp.h_get({"path": "/api/prices/PETR4"})
        self.assertEqual([c["status"] for c in mcp.h_log({})["calls"]], [400, 400, 502])

    def test_os_permission_error_is_not_a_policy_refusal(self):
        def locked(q, ticker):  # e.g. os.replace on a cache file another thread holds open (WinError 5/32)
            raise PermissionError(13, "Access is denied", r"C:\Users\someone\AppData\x.json")
        with self.fake_routes([(PRICES, locked)]):
            with self.assertRaises(Exception) as cm:
                mcp.h_get({"path": "/api/prices/PETR4"})
        self.assertNotIsInstance(cm.exception, mcp.HttpError)
        self.assertEqual(mcp._status_of(cm.exception), 500)
        self.assertNotIn("someone", str(cm.exception))
        self.assertNotIn("AppData", str(cm.exception))
        self.assertEqual(mcp.h_log({})["calls"][0]["status"], 500)

    def test_policy_permission_error_stays_403(self):
        def refused(q, ticker):
            raise PermissionError(ai_exposure._CIX_REASON)
        with self.fake_routes([(PRICES, refused)]):
            self.assertEqual(self.status("/api/prices/PETR4"), 403)

    def test_http_error_degrades_to_400(self):
        e = mcp.HttpError(403, "no")
        self.assertIsInstance(e, ValueError)
        self.assertEqual(e.payload, {"error": "no"})


class CapsAndLogTest(Base):
    def setUp(self):
        super().setUp()

        def h(q, ticker):
            return {"source": "x", "secret_value": "SHOULD-NOT-BE-LOGGED"}
        self.routes = self.fake_routes([(PRICES, h)])
        self.routes.start()

    def tearDown(self):
        self.routes.stop()
        super().tearDown()

    def test_per_minute_cap(self):
        os.environ["PERSONALBB_MCP_PER_MIN"] = "3"
        for _ in range(3):
            mcp.h_get({"path": "/api/prices/PETR4"})
        with self.assertRaises(mcp.HttpError) as cm:
            mcp.h_get({"path": "/api/prices/PETR4"})
        self.assertEqual(cm.exception.status, 429)
        self.assertEqual(cm.exception.payload["limit"], "minute")
        self.assertGreaterEqual(cm.exception.payload["retry_after"], 1)
        self.clock.t += 61
        mcp.h_get({"path": "/api/prices/PETR4"})
        used = mcp.h_log({})
        self.assertEqual(used["limits"]["per_min"], 3)
        self.assertEqual(used["used"]["minute"], 1)
        self.assertEqual(used["used"]["day"], 4)

    def test_refused_calls_count(self):
        os.environ["PERSONALBB_MCP_PER_MIN"] = "2"
        self.assertEqual(self.status("/api/prices/MINHA.CIX"), 403)
        self.assertEqual(self.status("/api/factset/forward"), 403)
        self.assertEqual(self.status("/api/prices/PETR4"), 429)

    def test_per_day_cap_and_reset(self):
        os.environ["PERSONALBB_MCP_PER_DAY"] = "5"
        for _ in range(5):
            mcp.h_get({"path": "/api/prices/PETR4"})
            self.clock.t += 120
        with self.assertRaises(mcp.HttpError) as cm:
            mcp.h_get({"path": "/api/prices/PETR4"})
        self.assertEqual((cm.exception.status, cm.exception.payload["limit"]), (429, "day"))
        self.clock.t += 86400
        mcp.h_get({"path": "/api/prices/PETR4"})

    def test_bad_env_falls_back_to_defaults(self):
        os.environ["PERSONALBB_MCP_PER_MIN"] = "abc"
        os.environ["PERSONALBB_MCP_PER_DAY"] = "0"
        self.assertEqual(mcp.limits(), {"per_min": 60, "per_day": 2000})

    def test_log_has_no_query_values(self):
        mcp.h_get({"path": "/api/prices/SECRETTICK?range=PRIVATEVALUE"})
        try:
            mcp.h_get({"path": "/api/ledger?account=MYACCOUNT"})
        except mcp.HttpError:
            pass
        out = mcp.h_log({})
        dump = json.dumps(out)
        for s in ("SECRETTICK", "PRIVATEVALUE", "MYACCOUNT", "SHOULD-NOT-BE-LOGGED", "ledger"):
            self.assertNotIn(s, dump)
        newest, older = out["calls"]
        self.assertEqual(set(newest), {"at", "route", "status", "ms", "chars"})
        self.assertEqual((newest["status"], newest["route"]), (404, None))  # only PRICES is registered here
        self.assertEqual((older["status"], older["route"]), (200, PRICES))
        self.assertGreater(older["chars"], 0)
        self.assertEqual(out["size"], 200)

    def test_log_launch_has_port(self):
        from personalbb_worker import config
        launch = mcp.h_log({})["launch"]
        self.assertEqual(launch["port"], config.PORT)
        self.assertEqual(launch["module"], "personalbb_worker.mcp_server")

    def test_log_ring_buffer(self):
        os.environ["PERSONALBB_MCP_PER_MIN"] = "1000"
        for _ in range(230):
            mcp.h_get({"path": "/api/prices/PETR4"})
        self.assertEqual(len(mcp.h_log({})["calls"]), 200)


class RoutesTest(unittest.TestCase):
    def test_routes_and_docstrings(self):
        pats = [p for p, _ in mcp.ROUTES_GET]
        self.assertEqual(pats, [r"^/api/mcp/catalogue$", r"^/api/mcp/get$", r"^/api/mcp/log$"])
        for _, fn in mcp.ROUTES_GET:
            self.assertIn("\n\nq:", inspect.getdoc(fn))
        self.assertEqual(mcp.ROUTES_POST, [])


if __name__ == "__main__":
    unittest.main()
