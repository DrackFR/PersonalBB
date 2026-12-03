"""research.py (read-only notebook data API) and notebook.py (NB launcher)."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede personalbb_worker imports)

import contextlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import notebook, research, store

COT = research.COTAHIST_SOURCE


def _bar(t, d, close, source):
    return (t, d, close, close, close, close, 1000, None, None, source, "2024-01-01T00:00:00+00:00")


class ResearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = store.db()
        # test_snapshot_manifest reads the newest ingested_at of the whole table: start from this module's rows only
        # (other modules on the same worker leave theirs; docs/testing.md, "Order-dependent tests")
        conn.execute("DELETE FROM price_bar")
        conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
            _bar("NBTS3", "2024-01-02", 10.0, "brapi"),
            _bar("NBTS3", "2024-01-03", 11.0, "brapi"),
            _bar("NBTS3", "2024-01-03", 11.5, COT),
            _bar("NBTS3", "2024-01-04", 12.0, COT),
        ])
        conn.execute("INSERT OR REPLACE INTO security (id, ticker, name, cd_cvm, source, ingested_at) "
                     "VALUES ('BR:NBTS3', 'NBTS3', 'NB TESTE', '99901', 'test', '2024-01-01')")
        facts = [
            # v1 received 2024-03-01, restated v2 received 2024-06-10
            ("99901", "DFP", "DRE", "2023-12-31", 1, "ÚLTIMO", "2023-01-01", "2023-12-31", "3.01", "Receita",
             100.0, "MIL", "REAL", "2024-03-01", "CVM DFP", "2024-07-01"),
            ("99901", "DFP", "DRE", "2023-12-31", 2, "ÚLTIMO", "2023-01-01", "2023-12-31", "3.01", "Receita",
             120.0, "MIL", "REAL", "2024-06-10", "CVM DFP", "2024-07-01"),
            ("99901", "DFP", "BPA", "2023-12-31", 1, "ÚLTIMO", None, "2023-12-31", "1", "Ativo",
             500.0, "MIL", "REAL", None, "CVM DFP", "2024-07-01"),
        ]
        conn.executemany("INSERT OR REPLACE INTO fundamental_fact VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", facts)
        conn.execute("INSERT OR REPLACE INTO screen_metric VALUES (1999, '99901', 'NB TESTE', ?, '2024-03-01', 'CVM', 'x')",
                     (json.dumps({"receita": 100.0, "roe": 0.12}),))
        conn.execute("INSERT OR REPLACE INTO macro_obs VALUES ('SGS:99432', '1999-01-04', 11.75, 'BCB SGS', 'x')")
        conn.commit()

    def test_read_only_connection(self):
        conn = research.connect()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("CREATE TABLE nope (x)")
        finally:
            conn.close()

    def test_price_merge_cotahist_wins(self):
        bars = research.prices("nbts3")
        self.assertEqual([b["date"] for b in bars], ["2024-01-02", "2024-01-03", "2024-01-04"])
        self.assertEqual(bars[1]["close"], 11.5)
        self.assertEqual(bars[1]["source"], COT)
        self.assertEqual(len(research.prices("NBTS3", start="2024-01-03", end="2024-01-03")), 1)

    def test_price_adjustment_with_given_dividends(self):
        bars = research.prices("NBTS3", adjusted=[{"ex_date": "2024-01-03", "rate": 1.15}])
        self.assertAlmostEqual(bars[0]["adj_close"], 10.0 * 0.9, places=4)
        self.assertEqual(bars[2]["adj_close"], 12.0)

    def test_fixture_prices(self):
        self.assertTrue(research.prices("DEMO3"))

    def test_pit_facts(self):
        early = research.facts("NBTS3", statement="DRE", as_of="2024-03-01")
        self.assertEqual([(r["versao"], r["value"]) for r in early], [(1, 100.0)])
        later = research.facts("99901", statement="dre", as_of="2024-12-31")
        self.assertEqual([(r["versao"], r["value"]) for r in later], [(2, 120.0)])
        self.assertEqual(research.facts("NBTS3", as_of="2024-02-01"), [])
        # Unknown availability is invisible in PIT mode but visible without as_of.
        self.assertEqual(len(research.facts("99901", statement="BPA", as_of="2030-01-01")), 0)
        self.assertEqual(len(research.facts("99901", statement="BPA")), 1)
        self.assertEqual(len(research.facts("99901", latest_only=False)), 3)
        with self.assertRaises(LookupError):
            research.facts("ZZZZ3")

    def test_screen_macro_ledger(self):
        m = [x for x in research.screen_metrics(1999) if x["cd_cvm"] == "99901"]
        self.assertEqual(m[0]["roe"], 0.12)
        self.assertNotIn("metrics_json", m[0])
        self.assertEqual(research.macro("99432")[0]["value"], 11.75)
        self.assertIsInstance(research.ledger(), list)

    def test_estimates_missing_then_present(self):
        if "estimate" not in research.tables():
            self.assertEqual(research.estimates(), [])
        # Simulate the table in a separate db so the shared store is not touched.
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "e.sqlite"
            c = sqlite3.connect(p)
            c.execute("CREATE TABLE estimate (id INTEGER PRIMARY KEY, ticker TEXT, metric TEXT, period TEXT, value REAL, "
                      "currency TEXT, source TEXT, note TEXT, as_of TEXT, created_at TEXT, supersedes_id INTEGER, deleted INTEGER)")
            c.executemany("INSERT INTO estimate (ticker, metric, period, value, as_of, deleted) VALUES (?,?,?,?,?,?)",
                          [("NBTS3", "EPS", "2025", 1.0, "2025-01-01", 0), ("NBTS3", "EPS", "2026", 2.0, "2025-01-01", 1),
                           ("OTHR3", "EPS", "2025", 3.0, "2025-01-01", 0)])
            c.commit()
            c.close()
            with mock.patch.object(research, "DB_PATH", p):
                self.assertEqual([e["value"] for e in research.estimates("nbts3")], [1.0])
                self.assertEqual(len(research.estimates(include_deleted=True)), 3)
                self.assertEqual(research.tables(), ["estimate"])

    def test_snapshot_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "sub" / "snap.json"
            m = research.snapshot(out)
            disk = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(disk["tables"]["price_bar"]["rows"], m["tables"]["price_bar"]["rows"])
            self.assertGreaterEqual(m["tables"]["price_bar"]["rows"], 4)
            self.assertEqual(m["tables"]["price_bar"]["max_ingested_at"], "2024-01-01T00:00:00+00:00")
            self.assertIn("max_created_at", m["tables"]["ledger_txn"])
            self.assertIn("git_sha", m)
            self.assertIn("created_at", m)

    def test_as_frame_without_pandas(self):
        with mock.patch.dict("sys.modules", {"pandas": None}):
            with self.assertRaises(ImportError):
                research.macro("99432", as_frame=True)


class DamagedStoreTest(unittest.TestCase):
    """A notebook opened while the worker reports the store "damaged" must not finish the damage: SQLite discards
    the -wal of an empty main file even on a mode=ro open (CLAUDE.md §1.4)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=_TMP))
        self.path = self.dir / "personalbb.sqlite"

    def files(self) -> dict:
        return {p.name: p.read_bytes() for p in self.dir.iterdir()}

    def test_empty_main_file_next_to_a_wal_is_never_opened(self):
        with contextlib.closing(sqlite3.connect(self.path)) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE ledger_txn (id INTEGER PRIMARY KEY, ticker TEXT)")
            c.commit()
        c = sqlite3.connect(self.path)
        c.execute("PRAGMA wal_autocheckpoint=0")
        c.executemany("INSERT INTO ledger_txn(ticker) VALUES (?)", [(f"T{i}",) for i in range(500)])
        c.commit()
        wal_file = self.dir / "personalbb.sqlite-wal"
        wal = wal_file.read_bytes()
        c.close()
        wal_file.write_bytes(wal)          # as a killed worker leaves it
        self.path.write_bytes(b"")         # ... with an empty main file
        before = self.files()
        with mock.patch.object(research, "DB_PATH", self.path):
            for call in (research.tables, research.connect):
                with self.assertRaises(sqlite3.DatabaseError) as cm:
                    call()
                self.assertIn("docs/recovery.md", str(cm.exception))
        self.assertEqual(self.files(), before)          # nothing created or removed
        self.assertEqual(wal_file.read_bytes(), wal)    # the -wal byte for byte
        self.assertGreater(len(wal), 10000)

    def test_store_being_created_is_not_ready(self):
        self.path.write_bytes(b"")
        (self.dir / "personalbb.sqlite-journal").write_bytes(b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7" * 64)
        before = self.files()
        with mock.patch.object(research, "DB_PATH", self.path):
            with self.assertRaises(store.DatabaseNotReady):
                research.connect()
        self.assertEqual(self.files(), before)


class NotebookTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.nbdir = Path(self._dir.name) / "notebooks"
        self.nbdir.mkdir()
        (self.nbdir / "price_returns.py").write_text("# template\n", encoding="utf-8")
        self.reg = Path(self._dir.name) / "servers.json"
        self.patches = [mock.patch.object(notebook, "NOTEBOOK_DIR", self.nbdir),
                        mock.patch.object(notebook, "REGISTRY", self.reg),
                        mock.patch.object(notebook, "LOG_DIR", Path(self._dir.name) / "logs")]
        for p in self.patches:
            p.start()
        notebook._servers.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        notebook._servers.clear()
        self._dir.cleanup()

    def _which(self, available):
        return mock.patch.object(notebook.shutil, "which", side_effect=lambda n: f"C:/bin/{n}.exe" if n in available else None)

    def test_runner_detection_order(self):
        with self._which({"uvx", "uv"}):
            self.assertEqual(notebook.detect_runner()["id"], "uvx")
        with self._which({"uv"}):
            self.assertEqual(notebook.detect_runner()["id"], "uv")
        with self._which(set()), mock.patch.object(notebook, "_has_module", side_effect=lambda m: m == "marimo"):
            self.assertEqual(notebook.detect_runner()["id"], "python-marimo")
        with self._which(set()), mock.patch.object(notebook, "_has_module", side_effect=lambda m: m == "jupyterlab"):
            self.assertEqual(notebook.detect_runner()["id"], "python-jupyter")
        with self._which(set()), mock.patch.object(notebook, "_has_module", return_value=False):
            self.assertIsNone(notebook.detect_runner())
            info = notebook.h_nb({})
            self.assertIsNone(info["runner"])
            self.assertIn("uv tool install marimo", info["install"]["recommended"])
            with self.assertRaises(LookupError) as cm:
                notebook.h_nb_open({"name": "price_returns.py"})
            self.assertIn("uv tool install marimo", str(cm.exception))

    def test_path_traversal_rejected(self):
        for bad in ("../x.py", "..\\x.py", "C:/Windows/x.py", "/etc/passwd", "sub/x.py", "", "..", "a..b.py", ".hidden"):
            with self.assertRaises(ValueError, msg=bad):
                notebook.safe_path(bad)
        self.assertEqual(notebook.safe_path("price_returns").name, "price_returns.py")

    def test_create_from_template(self):
        p = notebook.create("mine", "prices")
        self.assertEqual(p.read_text(encoding="utf-8"), "# template\n")
        with self.assertRaises(ValueError):
            notebook.create("mine", "prices")  # never overwrites
        self.assertIn("marimo.App", notebook.create("blank1", "blank").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            notebook.create("x", "nope")
        names = [n["name"] for n in notebook.notebooks()]
        self.assertEqual(names, ["blank1.py", "mine.py", "price_returns.py"])

    def test_build_commands(self):
        nb = self.nbdir / "price_returns.py"
        argv, url = notebook.build_command({"id": "uvx", "exe": "uvx"}, nb, 5555, "tok")
        self.assertEqual(argv[:3], ["uvx", "marimo", "edit"])
        self.assertIn("127.0.0.1", argv)
        self.assertEqual(url, "http://127.0.0.1:5555/?access_token=tok")
        argv, _ = notebook.build_command({"id": "uv", "exe": "uv"}, nb, 5555, "tok")
        self.assertEqual(argv[:5], ["uv", "tool", "run", "marimo", "edit"])
        argv, _ = notebook.build_command({"id": "python-marimo", "exe": "py"}, nb, 5555, "tok")
        self.assertEqual(argv[:4], ["py", "-m", "marimo", "edit"])
        argv, url = notebook.build_command({"id": "python-jupyter", "exe": "py"}, nb, 5555, "tok")
        self.assertEqual(argv[:4], ["py", "-m", "jupyter", "lab"])
        self.assertIn("--ip=127.0.0.1", argv)
        self.assertEqual(url, "http://127.0.0.1:5555/lab/tree/price_returns.py?token=tok")
        with mock.patch.dict(os.environ, {"PERSONALBB_NB_WITH": "pandas, altair"}):
            argv, _ = notebook.build_command({"id": "uvx", "exe": "uvx"}, nb, 1, "t")
            self.assertEqual(argv[:6], ["uvx", "--with", "pandas", "--with", "altair", "marimo"])

    def test_launch_list_stop(self):
        fake = mock.MagicMock(pid=424242)
        with self._which({"uvx"}), mock.patch.object(notebook.subprocess, "Popen", return_value=fake) as popen, \
                mock.patch.object(notebook, "free_port", return_value=40123):
            info = notebook.h_nb_open({"name": "fresh", "new": "prices"})
        self.assertTrue(info["created"])
        self.assertEqual(info["port"], 40123)
        self.assertTrue(info["url"].startswith("http://127.0.0.1:40123/?access_token="))
        argv = popen.call_args.args[0]
        kw = popen.call_args.kwargs
        self.assertEqual(Path(argv[3]).resolve(), (self.nbdir / "fresh.py").resolve())  # Windows: 8.3 short vs long temp path
        self.assertEqual(Path(kw["cwd"]).resolve(), self.nbdir.resolve())
        env = kw["env"]
        self.assertEqual(env["PERSONALBB_STATE_DIR"], str(notebook.config.STATE_DIR))
        self.assertEqual(env["PERSONALBB_DATA_DIR"], str(notebook.config.DATA_DIR))
        self.assertTrue(env["PYTHONPATH"].startswith(str(notebook.SRC_DIR)))
        if os.name == "nt":
            self.assertTrue(kw["creationflags"] & notebook.subprocess.DETACHED_PROCESS)
            self.assertTrue(kw["creationflags"] & notebook.subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            self.assertTrue(kw["start_new_session"])
        self.assertEqual(json.loads(self.reg.read_text(encoding="utf-8"))[0]["pid"], 424242)

        with mock.patch.object(notebook, "_alive", return_value=True), mock.patch.object(notebook, "_listening", return_value=False):
            listed = notebook.servers()
            self.assertEqual([s["pid"] for s in listed], [424242])
        with self.assertRaises(LookupError):
            notebook.h_nb_stop({"pid": 1})  # never kills a PID we did not start
        with mock.patch.object(notebook, "_alive", return_value=True), \
                mock.patch.object(notebook.subprocess, "run") as run, mock.patch.object(notebook.os, "killpg", create=True) as killpg:
            self.assertEqual(notebook.h_nb_stop({"pid": 424242})["stopped"], 424242)
            self.assertTrue(run.called or killpg.called)
        with mock.patch.object(notebook, "_alive", return_value=False):
            self.assertEqual(notebook.servers(), [])

    def test_dead_servers_pruned_and_missing_notebook(self):
        self.reg.write_text(json.dumps([{"pid": 7, "port": 1, "url": "u", "notebook": "n"}]), encoding="utf-8")
        with mock.patch.object(notebook, "_alive", return_value=False):
            self.assertEqual(notebook.servers(), [])
        with self._which({"uvx"}), self.assertRaises(LookupError):
            notebook.launch("does_not_exist")

    def test_routes_shape(self):
        import re
        self.assertTrue(any(re.match(p, "/api/nb") for p, _ in notebook.ROUTES_GET))
        for path in ("/api/nb/open", "/api/nb/stop", "/api/nb/new"):
            self.assertTrue(any(re.match(p, path) for p, _ in notebook.ROUTES_POST), path)


if __name__ == "__main__":
    unittest.main()
