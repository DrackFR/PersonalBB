"""ALGO routes and catalogue (offline): static classifier, header parsing, user folder copy / save, parameter
validation, the job flow (run in-process with test bars), the result cache and the child-process entry."""

from _isolation import TMP as _TMP  # noqa: F401  (throwaway state dir before importing the worker)

import json
import math
import time
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import algo, config
from personalbb_worker.lean import catalogue, feed, runner


def bars(n=200, d0=date(2022, 1, 3)):
    out, d, p = [], d0, 50.0
    while len(out) < n:
        if d.weekday() < 5:
            o = p
            p = p * (1 + 0.004 * math.sin(len(out) / 7))
            out.append((d.isoformat(), o, max(o, p) * 1.01, min(o, p) * 0.99, p, 1e5))
        d += timedelta(days=1)
    return out


SRC = '''# Category: Momentum
# Description: test strategy
from AlgorithmImports import *

class TestAlgo(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2022, 2, 1)
        self.set_end_date(2022, 9, 1)
        self.add_equity("SPY", Resolution.MINUTE)
        self.fast = self.ema("SPY", 5)
    def on_data(self, data):
        if self.fast.is_ready and not self.portfolio.invested:
            self.set_holdings("SPY", 1)
'''


class CatalogueTest(unittest.TestCase):
    def test_static_reasons_and_header(self):
        self.assertEqual(catalogue.static_reasons(SRC), [])
        self.assertTrue(catalogue.static_reasons("self.add_option('SPY')")[0].startswith("options"))
        self.assertIn("futures", catalogue.static_reasons("self.add_future(Futures.Indices.SP_500_E_MINI)"))
        self.assertEqual(catalogue.static_reasons("self.add_universe(self.coarse_selection)"), [])  # runs now
        self.assertIn("custom-data universe", catalogue.static_reasons("self.add_universe(NyseTopGainers, 'x', self.f)"))
        self.assertEqual(catalogue.static_reasons("self.add_option('PETR4')"), [])
        self.assertTrue(catalogue.static_reasons("self.add_option('GOOG')")[0].startswith("options"))
        self.assertIn("ML / scientific library", catalogue.static_reasons("import sklearn.linear_model\n"))
        self.assertIn("custom data feed", catalogue.static_reasons("self.add_data(Bitcoin, 'BTC')"))
        h = catalogue.header(SRC)
        self.assertEqual((h["category"], h["description"], h["symbols"], h["resolution"], h["intraday"], h["start"]),
                         ("Momentum", "test strategy", ["SPY"], "MINUTE", True, "2022-02-01"))

    def test_classify_error(self):
        from personalbb_worker.lean.symbols import UnsupportedData
        self.assertEqual(runner.classify_error(UnsupportedData("x")), "unsupported")
        self.assertEqual(runner.classify_error(NameError("OptionChain")), "unsupported")
        self.assertEqual(runner.classify_error(TimeoutError()), "timeout")
        self.assertEqual(runner.classify_error(ValueError("boom")), "runtime")

    def test_user_folder_save_copy_and_listing(self):
        r = catalogue.save_user("My Strat", SRC)
        self.assertEqual(r["id"], "u:My_Strat")
        self.assertTrue((config.STATE_DIR / "algos" / "My_Strat.py").is_file())
        ent = [e for e in catalogue.entries() if e["id"] == "u:My_Strat"][0]
        self.assertEqual((ent["status"], ent["category"]), ("unknown", "Momentum"))
        c = catalogue.copy_to_user("u:My_Strat")
        self.assertEqual(c["id"], "u:My_Strat_2")
        self.assertEqual(catalogue.safe_name("../x"), "My___x")  # path characters are neutralised, never followed
        with self.assertRaises(ValueError):
            catalogue.safe_name("x" * 200)
        with self.assertRaises(LookupError):
            catalogue.resolve("u:Nope")
        self.assertTrue(catalogue.entries(q="test strategy"))

    def test_build_classifies_and_copies(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            dest = Path(td) / "dest"
            (src / "alphas").mkdir(parents=True)
            (src / "Good.py").write_text(SRC.replace("TestAlgo", "Good"), encoding="utf-8")
            (src / "Opt.py").write_text("from AlgorithmImports import *\nclass Opt(QCAlgorithm):\n    def initialize(self):\n"
                                        "        self.add_option('SPY')\n", encoding="utf-8")
            (src / "Boom.py").write_text("from AlgorithmImports import *\nclass Boom(QCAlgorithm):\n    def initialize(self):\n"
                                         "        self.add_equity('SPY')\n    def on_data(self, d):\n        raise ValueError('x')\n",
                                         encoding="utf-8")
            counts = catalogue.build(src, lambda: feed.StaticProvider({"SPY.US": bars()}), "2022-03-01", "2022-06-01",
                                     dest=dest, log=lambda *a: None, examples=False)
            self.assertEqual(counts, {"total": 3, "runnable": 1, "intraday": 1})
            data = json.loads((dest / "catalogue.json").read_text(encoding="utf-8"))
            by = {r["name"]: r for r in data["strategies"]}
            self.assertEqual(by["Good"]["status"], "intraday")
            self.assertTrue((dest / "Good.py").is_file())
            self.assertEqual(by["Opt"]["stage"], "static")
            self.assertFalse((dest / "Opt.py").exists())
            self.assertEqual(by["Boom"]["stage"], "engine")


class RoutesTest(unittest.TestCase):
    def setUp(self):
        self.p = [mock.patch.object(algo, "INPROC", True),
                  mock.patch.object(algo, "PROVIDER", lambda: feed.StaticProvider({"SPY.US": bars(), "PETR4": bars()}))]
        for p in self.p:
            p.start()
        catalogue.save_user("RouteAlgo", SRC)

    def tearDown(self):
        for p in self.p:
            p.stop()

    def wait(self, jid):
        for _ in range(200):
            j = algo.h_job({"result": "0"}, jid)
            if j["status"] in ("done", "error"):
                return algo.h_job({}, jid)
            time.sleep(0.02)
        self.fail("job did not finish")

    def test_params_validation(self):
        with self.assertRaises(ValueError):
            algo.parse_params({"start": "2022-05-01", "end": "2022-01-01"})
        with self.assertRaises(ValueError):
            algo.parse_params({"fill": "noon"})
        with self.assertRaises(ValueError):
            algo.parse_params({"symbols": {"SPY": "../../etc"}})
        p = algo.parse_params({"cash": "1,000", "symbols": {"spy": "petr4", "QQQ": ""}})
        self.assertEqual((p["cash"], p["symbols"], p["fill"], p["fees"]), (1000.0, {"SPY": "PETR4"}, "open", "auto"))

    def test_run_job_and_cache(self):
        j = algo.h_run({"id": "u:RouteAlgo", "start": "2022-03-01"})
        done = self.wait(j["id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        res = done["result"]
        self.assertEqual(res["status"], "completed")
        self.assertTrue(any("DAILY" in n for n in res["notes"]))  # minute request runs on daily bars
        self.assertEqual(res["strategy"], "u:RouteAlgo")
        # C12: a cache hit is served by the job thread once the inputs' hashes are checked (no longer at once)
        again = self.wait(algo.h_run({"id": "u:RouteAlgo", "start": "2022-03-01"})["id"])
        self.assertTrue(again["cached"])
        self.assertEqual(again["status"], "done")
        sub = self.wait(algo.h_run({"id": "u:RouteAlgo", "symbols": {"SPY": "PETR4"}})["id"])
        self.assertEqual(sub["result"]["currency"], "BRL")
        info = algo.h_strategy({"id": "u:RouteAlgo"})
        self.assertIn("class TestAlgo", info["code"])
        self.assertTrue(info["editable"])
        cat = algo.h_catalogue({"q": "RouteAlgo"})
        self.assertEqual([s["id"] for s in cat["strategies"]], ["u:RouteAlgo"])
        with self.assertRaises(LookupError):
            algo.h_job({}, "0123456789abcdef")

    def test_child_entry_writes_result(self):
        import io
        import sys
        from personalbb_worker.lean import child
        out = config.STATE_DIR / "child_test.json"
        req = {"source": SRC, "filename": "x.py", "folders": [], "params": {"start": "2022-03-01"}, "out": str(out)}
        with mock.patch.object(feed, "DirectProvider", lambda: feed.StaticProvider({"SPY.US": bars()})), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(req))), \
                mock.patch.object(sys, "stdout", io.StringIO()) as so:
            self.assertEqual(child.main(), 0)
        lines = [json.loads(x) for x in so.getvalue().splitlines()]
        self.assertTrue(any("progress" in x for x in lines))
        self.assertTrue(lines[-1].get("done"))
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["status"], "completed")


if __name__ == "__main__":
    unittest.main()
