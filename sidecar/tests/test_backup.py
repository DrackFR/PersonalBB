"""BACKUP: daily sets of the state databases through SQLite's online backup API; retention 14 daily + 8 weekly."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import contextlib  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import app, backup, config, store  # noqa: E402

DAY = date(2026, 11, 2)


class StateCase(unittest.TestCase):
    """A STATE_DIR of its own with a live WAL database (a writer keeps it open), a second SQLite file and a JSON."""

    def setUp(self):
        self.state = Path(tempfile.mkdtemp(dir=_TMP))
        self.addCleanup(shutil.rmtree, self.state, ignore_errors=True)
        for patch in (mock.patch.object(config, "STATE_DIR", self.state),
                      mock.patch.dict(backup._state, {"last": None, "error": None})):
            patch.start()
            self.addCleanup(patch.stop)
        self.live = sqlite3.connect(self.state / "personalbb.sqlite")
        self.addCleanup(self.live.close)
        self.live.execute("PRAGMA journal_mode=WAL")
        self.live.execute("PRAGMA wal_autocheckpoint=0")        # rows stay in the -wal file, as in a busy worker
        self.live.executescript(store.SCHEMA)
        self.live.execute(f"PRAGMA user_version = {len(store.MIGRATIONS)}")
        self.add_trade("PETR4")
        self.live.execute("INSERT INTO fact_loaded VALUES ('9512', 'DFP', 2025, 't')")
        self.live.execute("INSERT INTO fundamental_fact(cd_cvm, doc, statement, dt_refer, versao, ordem, cd_conta, "
                          "source, ingested_at) VALUES ('9512', 'DFP', 'DRE', '2025-12-31', 1, 'ÚLTIMO', '3.01', 'c', 't')")
        self.live.commit()
        with contextlib.closing(sqlite3.connect(self.state / "notes.db")) as other:
            other.execute("CREATE TABLE note (body TEXT)")
            other.execute("INSERT INTO note VALUES ('ideia')")
            other.commit()
        (self.state / "notebook_servers.json").write_text("{}")

    def add_trade(self, ticker):
        self.live.execute("INSERT INTO ledger_txn(trade_date, account, kind, ticker, qty, created_at) "
                          "VALUES ('2026-10-30', 'PRINCIPAL', 'BUY', ?, 100, 't')", (ticker,))
        self.live.commit()

    def open_copy(self, day=DAY, name="personalbb.sqlite"):
        conn = sqlite3.connect(backup.backups_dir() / day.isoformat() / name)
        self.addCleanup(conn.close)
        return conn

    def count_trades(self, day=DAY) -> int:
        """Read the copy and close it at once: Windows refuses to rename a set folder while a file in it is open."""
        with contextlib.closing(sqlite3.connect(backup.backups_dir() / day.isoformat() / "personalbb.sqlite")) as conn:
            return conn.execute("SELECT COUNT(*) FROM ledger_txn").fetchone()[0]


class SnapshotTest(StateCase):
    def test_set_holds_every_database_without_derived_tables(self):
        out = backup.run(DAY)
        self.assertEqual([f["name"] for f in out["files"]], ["notes.db", "personalbb.sqlite"])
        folder = backup.backups_dir() / "2026-11-02"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["notes.db", "personalbb.sqlite"])  # no -wal
        copy = self.open_copy()
        self.assertEqual(copy.execute("SELECT ticker FROM ledger_txn").fetchall(), [("PETR4",)])  # WAL rows included
        tables = {r[0] for r in copy.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertFalse(tables & set(backup.DERIVED_TABLES))
        self.assertIn("kv", tables)
        self.assertEqual(copy.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        self.assertEqual(copy.execute("PRAGMA user_version").fetchone()[0], len(store.MIGRATIONS))
        self.assertEqual(self.open_copy(name="notes.db").execute("SELECT body FROM note").fetchall(), [("ideia",)])
        # The live database is untouched.
        self.assertEqual(self.live.execute("SELECT COUNT(*) FROM fundamental_fact").fetchone()[0], 1)

    def test_rebuildable_data_is_left_out(self):
        self.live.executescript("""
            CREATE TABLE pit_loaded (part TEXT, year INTEGER); INSERT INTO pit_loaded VALUES ('fre', 2025);
            CREATE TABLE cvmf_cda_pos (code TEXT); INSERT INTO cvmf_cda_pos VALUES ('PETR4');
            CREATE TABLE nse_doc (id INTEGER PRIMARY KEY, title TEXT);
            CREATE VIRTUAL TABLE nse_fts USING fts5(title, content='nse_doc', content_rowid='id');
            CREATE TRIGGER nse_doc_ai AFTER INSERT ON nse_doc BEGIN
              INSERT INTO nse_fts(rowid, title) VALUES (new.id, new.title); END;
            INSERT INTO nse_doc(title) VALUES ('Petrobras');
            CREATE TABLE kv_access (k TEXT PRIMARY KEY, at REAL NOT NULL);
            INSERT INTO kv VALUES ('settings:ui', '{}'), ('macro:brapi:PETR4', '[1, 2]');
            INSERT INTO kv_access VALUES ('macro:brapi:PETR4', 1);
            CREATE TABLE cvmf_notes (body TEXT);
        """)
        self.live.commit()
        (out,) = [f for f in backup.run(DAY)["files"] if f["name"] == "personalbb.sqlite"]
        self.assertEqual(out["cache_rows"], 1)
        self.assertEqual(set(out["dropped"]), {"fundamental_fact", "fact_loaded", "pit_loaded", "cvmf_cda_pos",
                                               "nse_fts", "nse_doc"})
        copy = self.open_copy()
        tables = {r[0] for r in copy.execute("SELECT name FROM sqlite_master")}
        self.assertFalse({t for t in tables if t.startswith(("nse_", "pit_", "cvmf_cda"))})  # FTS shadows too
        self.assertIn("cvmf_notes", tables)  # not on the list: backed up
        self.assertEqual(copy.execute("SELECT k FROM kv").fetchall(), [("settings:ui",)])
        self.assertEqual(copy.execute("SELECT COUNT(*) FROM kv_access").fetchone()[0], 0)
        self.assertEqual(self.live.execute("SELECT COUNT(*) FROM kv").fetchone()[0], 2)

    def test_restored_copy_rebuilds_the_derived_tables(self):
        backup.run(DAY)
        restored = Path(tempfile.mkdtemp(dir=_TMP)) / "personalbb.sqlite"
        shutil.copy(backup.backups_dir() / "2026-11-02" / "personalbb.sqlite", restored)
        with contextlib.closing(sqlite3.connect(restored)) as conn:
            store._migrate(conn)
            conn.executescript(store.SCHEMA)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fact_loaded").fetchone()[0], 0)  # re-parsed on demand
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ledger_txn").fetchone()[0], 1)

    def test_same_day_run_replaces_the_set(self):
        backup.run(DAY)
        self.add_trade("VALE3")
        backup.run(DAY)
        self.assertEqual(self.count_trades(), 2)
        self.assertEqual(sorted(p.name for p in backup.backups_dir().iterdir()), ["2026-11-02"])

    def test_failure_keeps_the_previous_set_and_is_reported(self):
        backup.run(DAY)
        with mock.patch.object(backup, "_snapshot", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(sqlite3.OperationalError):
                backup.run(DAY)
        self.assertEqual(sorted(p.name for p in backup.backups_dir().iterdir()), ["2026-11-02"])
        self.assertEqual(self.count_trades(), 1)
        self.assertEqual(backup.listing()["error"], "OperationalError: disk full")
        backup.run(DAY)
        self.assertIsNone(backup.listing()["error"])

    def test_interrupted_replacement_is_recovered(self):
        backup.run(DAY)
        (backup.backups_dir() / "2026-11-02").rename(backup.backups_dir() / ".old-2026-11-02")
        (backup.backups_dir() / ".tmp-2026-11-03").mkdir()
        backup.run(DAY + timedelta(days=1))
        self.assertEqual(sorted(p.name for p in backup.backups_dir().iterdir()), ["2026-11-02", "2026-11-03"])


class RestoreTest(StateCase):
    def setUp(self):
        super().setUp()
        # The probe would look at config.PORT (18100: the user's own worker may well be running); test_backup_restore
        # covers it on a port of its own.
        patch = mock.patch.object(backup, "worker_running", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def kill_worker(self):
        """What child.kill() leaves: the -wal file with every change since the last checkpoint."""
        wal = self.state / "personalbb.sqlite-wal"
        kept = wal.read_bytes()
        self.live.close()
        wal.write_bytes(kept)

    def test_stale_wal_is_not_replayed_over_the_restored_file(self):
        backup.run(DAY)
        self.live.execute("DELETE FROM ledger_txn")
        self.live.execute("CREATE TABLE after_backup (x)")
        self.live.commit()
        self.kill_worker()
        out = backup.restore(DAY)
        with contextlib.closing(sqlite3.connect(self.state / "personalbb.sqlite")) as conn:
            self.assertEqual(conn.execute("SELECT ticker FROM ledger_txn").fetchall(), [("PETR4",)])
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
            self.assertNotIn("after_backup", names)
            self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")
        with contextlib.closing(sqlite3.connect(out["previous"])) as previous:   # the replaced state is kept
            self.assertEqual(previous.execute("SELECT COUNT(*) FROM ledger_txn").fetchone()[0], 0)
            self.assertEqual(previous.execute("SELECT COUNT(*) FROM after_backup").fetchone()[0], 0)
        self.assertEqual([s["date"] for s in backup.listing()["sets"]], ["2026-11-02"])

    def test_restored_database_opens_with_the_worker_schema(self):
        backup.run(DAY)
        self.kill_worker()
        backup.restore(DAY)
        with contextlib.closing(sqlite3.connect(self.state / "personalbb.sqlite")) as conn:
            store._migrate(conn)
            conn.executescript(store.SCHEMA)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fact_loaded").fetchone()[0], 0)
            self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")

    def test_missing_set_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            backup.restore(DAY)

    def test_command_line(self):
        backup.run(DAY)
        self.kill_worker()
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(backup.main(["restore", "2026-11-02"]), 0)
            self.assertEqual(backup.main(["restore"]), 2)


class RetentionTest(StateCase):
    def test_daily_and_weekly(self):
        days = [DAY - timedelta(days=i) for i in range(120)]
        kept = backup.retained(days)
        daily = sorted(d for d, why in kept.items() if "daily" in why)
        weekly = sorted(d for d, why in kept.items() if "weekly" in why)
        self.assertEqual(daily, sorted(days[:14]))
        # Newest set of each of the last 8 ISO weeks; DAY is a Monday, so its week has only that day so far.
        self.assertEqual(weekly[-1], DAY)
        self.assertEqual(len(weekly), 8)
        self.assertTrue(all(d.isoweekday() == 7 for d in weekly[:-1]), weekly)
        self.assertEqual(len({d.isocalendar()[:2] for d in weekly}), 8)
        self.assertEqual(len(kept), 14 + 5)            # the three newest weekly sets are also daily ones

    def test_days_without_a_set_do_not_count(self):
        days = [DAY - timedelta(days=3 * i) for i in range(30)]   # the app opened every third day
        kept = backup.retained(days)
        self.assertEqual(sorted(d for d, why in kept.items() if "daily" in why), sorted(days[:14]))

    def test_prune_removes_only_unkept_sets(self):
        root = backup.backups_dir()
        for i in range(40):
            (root / (DAY - timedelta(days=i)).isoformat()).mkdir(parents=True)
        (root / "manual-copy").mkdir()
        removed = backup.prune()
        left = sorted(p.name for p in root.iterdir())
        self.assertIn("manual-copy", left)
        kept = {d.isoformat() for d in backup.retained(DAY - timedelta(days=i) for i in range(40))}
        self.assertEqual(set(left) - {"manual-copy"}, kept)
        self.assertEqual(len(removed), 40 - len(kept))


class RoutesAndPollerTest(StateCase):
    def test_routes_are_registered(self):
        self.assertIn((r"^/api/backup$", backup.h_list), app.ROUTES_GET)
        self.assertIn((r"^/api/backup/now$", backup.h_now), app.ROUTES_POST)

    def test_list_and_now(self):
        with mock.patch.object(backup, "date", wraps=date) as d:
            d.today.return_value = DAY
            out = backup.h_now({})
        self.assertEqual(out["date"], "2026-11-02")
        listed = backup.h_list({})
        self.assertEqual(listed["dir"], str(self.state / "backups"))
        (item,) = listed["sets"]
        self.assertEqual((item["date"], item["kept_as"]), ("2026-11-02", ["daily", "weekly"]))
        self.assertEqual(item["bytes"], sum(f["bytes"] for f in item["files"]))
        self.assertEqual(listed["bytes"], item["bytes"])
        self.assertIsNotNone(listed["last_run"])

    def test_tick_takes_a_set_only_when_today_has_none(self):
        with mock.patch.object(backup, "run") as run:
            self.assertTrue(backup._tick())
            run.assert_called_once_with()
            (backup.backups_dir() / date.today().isoformat()).mkdir(parents=True)
            self.assertTrue(backup._tick())
            run.assert_called_once_with()

    def test_tick_survives_a_failure(self):
        with mock.patch.object(backup, "run", side_effect=OSError("no space")), \
                mock.patch.object(backup.traceback, "print_exc"):
            self.assertFalse(backup._tick())

    def test_poller_is_off_in_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.dict(backup._state, {"poller": False}), \
                mock.patch.object(backup.threading, "Thread") as thread:
            backup.start_poller()
        thread.assert_not_called()


if __name__ == "__main__":
    unittest.main()
