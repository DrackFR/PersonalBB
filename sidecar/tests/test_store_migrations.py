"""Schema versioning: PRAGMA user_version + the ordered MIGRATIONS list, set up once per database and process."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import contextlib  # noqa: E402
import io  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import store  # noqa: E402


def _version(conn) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


class MigrateTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.use_steps(*(self.step(n) for n in (1, 2, 3)))

    def database(self, version: int | None = None) -> sqlite3.Connection:
        """A new, empty database, or (with a version) one some earlier worker already wrote to."""
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        if version is not None:
            conn.execute("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            conn.execute(f"PRAGMA user_version = {version}")
        return conn

    def step(self, n):
        return lambda conn: self.calls.append(n)

    def use_steps(self, *steps):
        patch = mock.patch.object(store, "MIGRATIONS", steps)
        patch.start()
        self.addCleanup(patch.stop)

    def test_new_database_is_stamped_without_running_steps(self):
        conn = self.database()
        store._migrate(conn)
        self.assertEqual((self.calls, _version(conn)), ([], 3))

    def test_unversioned_database_runs_every_step_in_order(self):
        conn = self.database(0)
        store._migrate(conn)
        self.assertEqual((self.calls, _version(conn)), ([1, 2, 3], 3))

    def test_only_pending_steps_run_and_only_once(self):
        conn = self.database(2)
        store._migrate(conn)
        store._migrate(conn)
        self.assertEqual((self.calls, _version(conn)), ([3], 3))

    def test_failed_step_keeps_the_last_good_version(self):
        def boom(conn):
            raise sqlite3.OperationalError("disk I/O error")
        self.use_steps(self.step(1), boom, self.step(3))
        conn = self.database(0)
        with self.assertRaises(sqlite3.OperationalError):
            store._migrate(conn)
        self.assertEqual((self.calls, _version(conn)), ([1], 1))
        self.use_steps(self.step(1), self.step(2), self.step(3))   # fixed in the next release: resumes at step 2
        store._migrate(conn)
        self.assertEqual((self.calls, _version(conn)), ([1, 2, 3], 3))

    def test_database_from_a_newer_worker_is_left_alone(self):
        conn = self.database(9)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            store._migrate(conn)
        self.assertEqual((self.calls, _version(conn)), ([], 9))
        self.assertIn("v9 is newer than this worker's v3", out.getvalue())

    def test_returns_the_versions_reached(self):
        self.assertEqual(store._migrate(self.database(1)), [2, 3])
        self.assertEqual(store._migrate(self.database()), [])

    def test_before_hook_runs_once_and_only_when_a_step_is_pending(self):
        seen = []
        store._migrate(self.database(1), seen.append)
        store._migrate(self.database(3), seen.append)
        store._migrate(self.database(), seen.append)    # new database: nothing to convert
        store._migrate(self.database(9), seen.append)    # newer: never migrated down
        self.assertEqual((seen, self.calls), ([1], [2, 3]))

    def test_before_hook_failure_runs_no_step(self):
        def refuse(version):
            raise OSError("disk full")
        conn = self.database(0)
        with self.assertRaises(OSError):
            store._migrate(conn, refuse)
        self.assertEqual((self.calls, _version(conn)), ([], 0))


class StepTransactionTest(unittest.TestCase):
    """Each step and its user_version bump are one transaction, whatever the step does with its connection."""

    def database(self) -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.executescript("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL); INSERT INTO kv VALUES ('a', '1');")
        return conn

    def run_steps(self, conn, *steps):
        with mock.patch.object(store, "MIGRATIONS", steps):
            return store._migrate(conn)

    def state(self, conn):
        return (_version(conn), conn.execute("SELECT k, v FROM kv ORDER BY k").fetchall(),
                sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")))

    def test_a_failing_step_leaves_nothing_behind(self):
        def step(conn):
            with conn:                                   # a no-op inside the step's transaction
                conn.execute("ALTER TABLE kv RENAME TO kv_old")
                conn.executescript("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL); "
                                   "INSERT INTO kv SELECT * FROM kv_old;")
                conn.commit()                            # so is this
                conn.execute("DELETE FROM kv")
            raise sqlite3.OperationalError("disk I/O error")
        conn = self.database()
        before = self.state(conn)
        with self.assertRaises(sqlite3.OperationalError):
            self.run_steps(conn, step)
        self.assertEqual(self.state(conn), before)
        self.assertFalse(conn.in_transaction)

    def test_ctrl_c_in_a_step_rolls_back_and_propagates(self):
        def step(conn):
            conn.execute("UPDATE kv SET v = '2'")
            raise KeyboardInterrupt
        conn = self.database()
        before = self.state(conn)
        with self.assertRaises(KeyboardInterrupt):
            self.run_steps(conn, step)
        self.assertEqual(self.state(conn), before)

    def test_a_step_cannot_roll_back_half_of_itself(self):
        def step(conn):
            conn.execute("UPDATE kv SET v = '2'")
            conn.rollback()
        conn = self.database()
        before = self.state(conn)
        with self.assertRaises(RuntimeError):
            self.run_steps(conn, step)
        self.assertEqual(self.state(conn), before)

    def test_a_step_cannot_end_or_restart_its_transaction(self):
        scripts = ("UPDATE kv SET v = '2'; COMMIT;", "UPDATE kv SET v = '2'; END TRANSACTION;",
                   "UPDATE kv SET v = '2'; /* note */ BEGIN; UPDATE kv SET v = '3';",
                   "UPDATE kv SET v = '2';\n-- undo\n  rollback;", "UPDATE kv SET v = '2'; commit transaction;")
        for script in scripts:
            with self.subTest(script=script):
                conn = self.database()
                before = self.state(conn)
                with self.assertRaises(RuntimeError):
                    self.run_steps(conn, lambda c: c.executescript(script))
                self.assertEqual(self.state(conn), before)
        conn = self.database()
        before = self.state(conn)
        with self.assertRaises(RuntimeError):
            self.run_steps(conn, lambda c: (c.execute("UPDATE kv SET v = '2'"), c.execute("COMMIT")))
        self.assertEqual(self.state(conn), before)

    def test_a_step_gets_no_cursor_nor_the_connection_behind_it(self):
        conn = self.database()
        before = self.state(conn)
        for step in (lambda c: c.cursor().executescript("UPDATE kv SET v = '2'; COMMIT;"),
                     lambda c: c.isolation_level, lambda c: c.in_transaction):
            with self.subTest(step=step):
                with self.assertRaises(AttributeError):
                    self.run_steps(conn, step)
                self.assertEqual(self.state(conn), before)
        # reaching behind it on purpose is still caught before the version bump
        with self.assertRaises(RuntimeError):
            self.run_steps(conn, lambda c: c._conn.commit())
        self.assertEqual(self.state(conn), before)

    def test_step_refuses_a_database_another_worker_moved_meanwhile(self):
        conn = self.database()
        conn.execute("PRAGMA user_version = 1")   # migrated by someone else after this worker read v0
        with mock.patch.object(store, "MIGRATIONS", (lambda c: c.execute("DELETE FROM kv"),)):
            with self.assertRaises(store._Raced):
                store._run_step(conn, 0)
        self.assertEqual(self.state(conn)[:2], (1, [("a", "1")]))

    def test_steps_commit_one_by_one(self):
        def ok(conn):
            conn.execute("UPDATE kv SET v = '2'")

        def boom(conn):
            conn.execute("UPDATE kv SET v = '3'")
            raise sqlite3.OperationalError("x")
        conn = self.database()
        with self.assertRaises(sqlite3.OperationalError):
            self.run_steps(conn, ok, boom)
        self.assertEqual(self.state(conn)[:2], (1, [("a", "2")]))
        self.assertEqual(conn.isolation_level, "")      # the caller's setting is back

    def test_executescript_is_split_like_sqlite_does(self):
        script = (store.SCHEMA + "\nCREATE TRIGGER t1 AFTER INSERT ON kv BEGIN UPDATE kv SET v = 'x;y' "
                  "WHERE k = new.k; END; -- trailing; comment\n")
        parts = store._statements(script)
        self.assertEqual("".join(parts), script)
        self.assertTrue(all(sqlite3.complete_statement(p) for p in parts[:-1]))
        self.assertIn("END;", next(p for p in parts if "CREATE TRIGGER t1" in p))
        conn = self.database()
        self.assertEqual(self.run_steps(conn, lambda c: c.executescript(script)), [1])
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        self.assertTrue({"ledger_txn", "kv", "t1", "ux_fundamental_fact", "schema_capability"} <= names)


class NewerDatabaseThroughDbTest(unittest.TestCase):
    def test_db_opens_a_newer_database_read_only(self):
        path = Path(tempfile.mkdtemp(dir=_TMP)) / "newer.sqlite"
        with contextlib.closing(sqlite3.connect(path)) as conn:
            conn.executescript(store.SCHEMA)
            conn.execute(f"PRAGMA user_version = {len(store.MIGRATIONS) + 1}")
        store.close()
        out = io.StringIO()
        with mock.patch.object(store, "_DB_PATH", path), contextlib.redirect_stdout(out):
            try:
                self.assertEqual(store.rows("SELECT * FROM kv"), [])
                with self.assertRaises(store.SchemaReadOnly):
                    store.kv_set("a", "1")
                self.assertEqual(store.compat()["state"], "newer")
                self.assertEqual(store.schema_version(), len(store.MIGRATIONS) + 1)
            finally:
                store.close()
        self.assertIn("READ-ONLY", out.getvalue())
        with contextlib.closing(sqlite3.connect(path)) as conn:
            self.assertEqual(_version(conn), len(store.MIGRATIONS) + 1)
            self.assertEqual(conn.execute("PRAGMA application_id").fetchone()[0], 0)  # not even stamped


class RealMigrationsTest(unittest.TestCase):
    def test_first_step_is_the_fact_key_migration(self):
        self.assertIs(store.MIGRATIONS[0], store._m1_fact_key)

    def test_worker_database_is_at_the_latest_version(self):
        self.assertEqual(store.schema_version(), len(store.MIGRATIONS))

    def test_worker_database_is_writable_and_recorded(self):
        info = store.compat()
        self.assertEqual((info["writable"], info["state"]), (True, "ok"), info["reasons"])
        self.assertEqual(store.db().execute("PRAGMA application_id").fetchone()[0], store.schema.APPLICATION_ID)
        rows = {r["name"]: r["version"] for r in store.rows("SELECT name, version FROM schema_capability")}
        self.assertEqual(rows, store.schema.CAPABILITIES)


class OncePerProcessTest(unittest.TestCase):
    def open_from_threads(self, path: Path, n: int = 8) -> list:
        results, errors = [], []

        def use():
            try:
                results.append(store.db().execute("SELECT COUNT(*) FROM kv").fetchone()[0])
                store.close()
            except Exception as e:  # surfaced below; a thread cannot fail the test itself
                errors.append(e)

        with mock.patch.object(store, "_DB_PATH", path):
            threads = [threading.Thread(target=use) for _ in range(n)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertEqual(errors, [])
        return results

    def test_schema_is_set_up_once_for_every_thread(self):
        path = Path(tempfile.mkdtemp(dir=_TMP)) / "once.sqlite"
        with mock.patch.object(store, "_migrate", wraps=store._migrate) as migrate:
            self.assertEqual(self.open_from_threads(path), [0] * 8)
            self.assertEqual(migrate.call_count, 1)
            self.open_from_threads(path, 2)
            self.assertEqual(migrate.call_count, 1)
            self.open_from_threads(path.with_name("other.sqlite"), 2)   # another file gets its own set-up
            self.assertEqual(migrate.call_count, 2)
        with contextlib.closing(sqlite3.connect(path)) as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(_version(conn), len(store.MIGRATIONS))


if __name__ == "__main__":
    unittest.main()
