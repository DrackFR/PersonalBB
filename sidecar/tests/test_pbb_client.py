"""notebooks/pbb.py: the notebook HTTP client, against an in-thread stub server and the real worker
handler in fixtures mode (no network beyond 127.0.0.1)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import os
import socket
import sys
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "notebooks"))
import pbb  # noqa: E402

FIN = {"security": {"ticker": "DEMO3"}, "doc": "DFP", "stmt": "DRE", "escala": "MIL", "moeda": "REAL",
       "columns": ["DFP|2|2024-12-31|x", "DFP|2|2023-12-31|x"],
       "rows": [{"code": "3.01", "label": "Receita", "depth": 1, "values": {"DFP|2|2024-12-31|x": 110.0, "DFP|2|2023-12-31|x": 100.0}},
                {"code": "3.11", "label": "Lucro", "depth": 1, "values": {"DFP|2|2024-12-31|x": 12.0}}]}
ROUTES = {
    "/api/prices/PETR4": {"security": {"ticker": "PETR4", "name": "Petrobras"}, "sources": ["brapi"], "errors": [],
                          "bars": [{"date": d, "close": c, "adj_close": c * 0.9, "source": "brapi"}
                                   for d, c in (("2024-01-02", 30.0), ("2024-01-03", 31.0), ("2024-01-04", 32.0))]},
    "/api/series/SGS:432": {"id": "SGS:432", "label": "Selic meta", "unit": "% a.a.", "source": "BCB",
                            "obs": [{"date": "2024-01-31", "value": 11.25}]},
    "/api/fin/DEMO3": FIN,
    "/api/comps/PETR4": {"ticker": "PETR4", "rows": [{"ticker": "PETR4", "pe": 4.1}, {"ticker": "PRIO3", "pe": 6.0}],
                         "median": {"pe": 5.0}, "mean": {"pe": 5.0}},
    "/api/xl/bdh": {"columns": ["date", "PX_LAST"], "rows": [["2024-01-02", 30.0], ["2024-01-09", 31.5]], "count": 2,
                    "sec": "PETR4", "fields": ["PX_LAST"], "start": "2024-01-01", "end": "2024-01-31", "per": "W"},
    "/api/xl/bdp": {"sec": "PETR4", "kind": "stock", "fields": ["PX_LAST", "COMP_PE"], "values": {"PX_LAST": 32.0, "COMP_PE": None},
                    "errors": {"COMP_PE": "sem dado"}},
    "/api/ql": {"sql": "SELECT 1", "columns": ["a", "b"], "rows": [[1, "x"], [2, "y"]], "row_count": 2, "truncated": False},
    "/api/vint/SGS:433/asof": {"id": "SGS:433", "asof": "2024-06-30", "obs": [{"date": "2024-05-01", "value": 0.46}]},
    "/api/vint/SGS:433": {"id": "SGS:433", "revisions": [{"date": "2024-05-01", "first": 0.44, "latest": 0.46}]},
    "/api/obt/PETR4": {"ticker": "PETR4", "mode": "market"},
}


class Stub(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        Stub.seen.append((u.path, q))
        if u.path == "/api/slow":
            time.sleep(1.0)
        if u.path == "/api/bad":
            return self._send(400, {"error": "PETR9: ticker desconhecido"})
        if u.path == "/api/provider":
            return self._send(502, {"error": "brapi: HTTP 500", "source": "brapi", "status": 500})
        if u.path not in ROUTES:
            return self._send(404, {"error": f"no route {u.path}"})
        self._send(200, ROUTES[u.path])

    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:  # the client gave up (timeout test)
            pass


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class StubClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.url = serve(Stub)
        cls.env = mock.patch.dict(os.environ, {"PERSONALBB_URL": cls.url})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        Stub.seen.clear()

    def test_base_url_from_env(self):
        self.assertEqual(pbb.base_url(), self.url)
        with mock.patch.dict(os.environ, {"PERSONALBB_URL": "", "PERSONALBB_WORKER_URL": "", "PERSONALBB_PORT": "18122"}):
            self.assertEqual(pbb.base_url(), "http://127.0.0.1:18122")
        with mock.patch.dict(os.environ, {"PERSONALBB_URL": "", "PERSONALBB_WORKER_URL": "", "PERSONALBB_PORT": ""}):
            self.assertEqual(pbb.base_url(), "http://127.0.0.1:18100")

    def test_prices_filters_dates_and_keeps_meta(self):
        rows = pbb.prices("petr4", start="2024-01-03")
        self.assertIsInstance(rows, list)
        self.assertEqual([r["date"] for r in rows], ["2024-01-03", "2024-01-04"])
        self.assertEqual(rows.meta["security"], "PETR4")
        self.assertEqual(rows.meta["sources"], ["brapi"])
        self.assertEqual(len(pbb.prices("PETR4", end="2024-01-02")), 1)
        self.assertIn("rows", repr(rows))

    def test_series_and_vint(self):
        s = pbb.series("SGS:432", years=3)
        self.assertEqual(s[0]["value"], 11.25)
        self.assertEqual(Stub.seen[-1], ("/api/series/SGS:432", {"years": "3"}))
        self.assertEqual(pbb.vint("SGS:433", asof="2024-06-30")[0]["value"], 0.46)
        self.assertEqual(Stub.seen[-1][1], {"date": "2024-06-30"})
        self.assertEqual(pbb.vint("SGS:433")[0]["first"], 0.44)

    def test_fin_flattens_periods(self):
        rows = pbb.fin("DEMO3", "quarterly", stmt="dre")
        self.assertEqual(Stub.seen[-1][1], {"doc": "ITR", "stmt": "DRE"})
        self.assertEqual(rows[0], {"code": "3.01", "label": "Receita", "depth": 1, "2024-12-31": 110.0, "2023-12-31": 100.0})
        self.assertIsNone(rows[1]["2023-12-31"])
        self.assertEqual(rows.meta["escala"], "MIL")
        pbb.ratios("DEMO3")
        self.assertEqual(Stub.seen[-1][1], {"doc": "DFP", "stmt": "RAT"})

    def test_comp_bdh_bdp_ql(self):
        self.assertEqual([r["ticker"] for r in pbb.comp("PETR4", peers=["PRIO3", "RECV3"])], ["PETR4", "PRIO3"])
        self.assertEqual(Stub.seen[-1][1], {"peers": "PRIO3,RECV3"})
        h = pbb.bdh("PETR4", ["PX_LAST"], "2024-01-01", "2024-01-31", per="W")
        self.assertEqual(h, [{"date": "2024-01-02", "PX_LAST": 30.0}, {"date": "2024-01-09", "PX_LAST": 31.5}])
        self.assertEqual(Stub.seen[-1][1], {"sec": "PETR4", "fld": "PX_LAST", "start": "2024-01-01", "end": "2024-01-31",
                                            "per": "W", "fmt": "json"})
        p = pbb.bdp("PETR4", "PX_LAST,COMP_PE")
        self.assertEqual(p, [{"sec": "PETR4", "PX_LAST": 32.0, "COMP_PE": None}])
        self.assertEqual(p.meta["errors"], {"COMP_PE": "sem dado"})
        q = pbb.ql("SELECT 1", limit=5)
        self.assertEqual(q, [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}])
        self.assertEqual(Stub.seen[-1][1], {"sql": "SELECT 1", "limit": "5"})

    def test_get_generic(self):
        self.assertEqual(pbb.get("obt/PETR4", strategy="covered_call", mode="market", otm=None)["mode"], "market")
        self.assertEqual(Stub.seen[-1], ("/api/obt/PETR4", {"strategy": "covered_call", "mode": "market"}))
        pbb.get("/api/obt/PETR4", force=True)
        self.assertEqual(Stub.seen[-1][1], {"force": "1"})

    def test_errors(self):
        with self.assertRaises(pbb.PBBError) as cm:
            pbb.get("/api/bad")
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("PETR9: ticker desconhecido", str(cm.exception))
        with self.assertRaises(pbb.PBBError) as cm:
            pbb.get("/api/provider")
        self.assertEqual((cm.exception.status, cm.exception.payload["source"]), (502, "brapi"))
        with self.assertRaises(pbb.PBBError) as cm:
            pbb.get("/api/slow", timeout=0.2)
        self.assertIsNone(cm.exception.status)
        self.assertIn("tempo esgotado", str(cm.exception))

    def test_worker_not_running(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()  # nothing listens there now
        with self.assertRaises(pbb.WorkerNotRunning) as cm:
            pbb.Client(f"http://127.0.0.1:{port}", timeout=3).prices("PETR4")
        self.assertIn("não está rodando", str(cm.exception))
        self.assertIsInstance(cm.exception, pbb.PBBError)

    def test_dataframe_only_with_pandas(self):
        rows = pbb.prices("PETR4")
        with mock.patch.dict(sys.modules, {"pandas": None}), self.assertRaises(ImportError):
            rows.to_df()
        try:
            import pandas  # noqa: F401
        except ImportError:
            self.skipTest("pandas não instalado")
        df = pbb.prices("PETR4", df=True)
        self.assertEqual(list(df["close"]), [30.0, 31.0, 32.0])
        self.assertEqual(str(df.index.dtype)[:10], "datetime64")
        self.assertEqual(len(pbb.ql("SELECT 1", df=True)), 2)


class WorkerHandlerTest(unittest.TestCase):
    """The real app.Handler (fixtures mode, DEMO3) in a thread: the client reads the real payload shapes."""

    @classmethod
    def setUpClass(cls):
        from personalbb_worker import app, config
        cls.mode = mock.patch.object(config, "MODE", "fixtures")
        cls.mode.start()
        cls.srv, cls.url = serve(app.Handler)
        cls.c = pbb.Client(cls.url, timeout=30)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.mode.stop()

    def test_health_prices_ql(self):
        self.assertTrue(self.c.health()["ok"])
        bars = self.c.prices("DEMO3")
        self.assertGreater(len(bars), 100)
        self.assertIn("adj_close", bars[0])
        q = self.c.ql("SELECT 1 AS one, 'a' AS letter", limit=1)
        self.assertEqual(q, [{"one": 1, "letter": "a"}])
        with self.assertRaises(pbb.PBBError) as cm:
            self.c.ql("DELETE FROM price_bar")
        self.assertEqual(cm.exception.status, 400)

    def test_fin_and_unknown_route(self):
        rows = self.c.fin("DEMO3")
        self.assertTrue(rows and "label" in rows[0])
        with self.assertRaises(pbb.PBBError) as cm:
            self.c.get("/api/nope")
        self.assertEqual(cm.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
