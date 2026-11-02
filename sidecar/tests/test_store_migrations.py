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


class RealMigrationsTest(unittest.TestCase):
    def test_first_step_is_the_fact_key_migration(self):
        self.assertIs(store.MIGRATIONS[0], store._m1_fact_key)

    def test_worker_database_is_at_the_latest_version(self):
        self.assertEqual(store.schema_version(), len(store.MIGRATIONS))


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
