"""Schema compatibility (store + schema.py + backup.pre_migration), on synthetic databases in throwaway dirs: a fresh
database; upgrades from older versions with a pre-migration backup; interrupted upgrades (exception, Ctrl+C, a killed
process) leave the old version intact; a database written by a newer schema is opened read-only and nothing is
written; module tables present or absent; the user's rows are preserved."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import contextlib  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from datetime import date  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import backup, net, schema, store  # noqa: E402
from personalbb_worker.namedcases import NamedCases  # noqa: E402

PKG = Path(store.__file__).resolve().parent
CURRENT = len(store.MIGRATIONS)

OLD_FACT_TABLE = """
CREATE TABLE fundamental_fact (
  cd_cvm TEXT NOT NULL, doc TEXT NOT NULL, statement TEXT NOT NULL,
  dt_refer TEXT NOT NULL, versao INTEGER NOT NULL, ordem TEXT NOT NULL,
  dt_ini TEXT, dt_fim TEXT, cd_conta TEXT NOT NULL, ds_conta TEXT,
  value REAL, escala TEXT, moeda TEXT, available_at TEXT,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (cd_cvm, doc, statement, dt_refer, versao, ordem, cd_conta)
);
CREATE TABLE fact_loaded (
  cd_cvm TEXT NOT NULL, doc TEXT NOT NULL, year INTEGER NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (cd_cvm, doc, year)
);
"""
# What the user wrote, as an older worker left it (raw SQL, no worker code): ledger, a DCF case, a thesis, a setting.
USER_TABLES = """
CREATE TABLE ledger_txn (
  id INTEGER PRIMARY KEY AUTOINCREMENT, trade_date TEXT NOT NULL, account TEXT NOT NULL, kind TEXT NOT NULL,
  ticker TEXT, qty REAL DEFAULT 0, price REAL DEFAULT 0, amount REAL DEFAULT 0, currency TEXT DEFAULT 'BRL',
  note TEXT, reverses_id INTEGER, created_at TEXT NOT NULL);
CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE dcf_case (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, name TEXT NOT NULL, version INTEGER NOT NULL,
  assumptions_json TEXT NOT NULL, summary_json TEXT, note TEXT, created_at TEXT NOT NULL,
  UNIQUE (ticker, name, version));
CREATE TABLE thesis (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, title TEXT NOT NULL, side TEXT NOT NULL, body TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
INSERT INTO ledger_txn(trade_date, account, kind, ticker, qty, price, amount, note, created_at) VALUES
  ('2026-10-01', 'PRINCIPAL', 'BUY', 'PETR4', 100, 38.5, -3850, 'compra açúcar ç', '2026-10-01T10:00:00Z'),
  ('2026-10-02', 'PRINCIPAL', 'DIVIDEND', 'PETR4', 0, 0, 120.75, NULL, '2026-10-02T10:00:00Z');
INSERT INTO dcf_case(ticker, name, version, assumptions_json, summary_json, note, created_at) VALUES
  ('WEGE3', 'base', 1, '{"wacc": 0.11, "g": 0.04}', '{"value": 41.2}', 'caso sintético', '2026-10-03T10:00:00Z');
INSERT INTO thesis(ticker, title, side, body, created_at, updated_at) VALUES
  ('VALE3', 'minério', 'long', 'texto da tese', '2026-10-04T10:00:00Z', '2026-10-04T10:00:00Z');
INSERT INTO kv VALUES ('settings:ui', '{"theme": "classic"}');
"""
FACT_ROW = ("999001", "ITR", "DRE", "2025-06-30", 1, "ÚLTIMO", "2025-04-01", "2025-06-30", "3.01", "Receita", 300.0,
            "MIL", "REAL", "2025-08-10", "CVM ITR", "t")
USER = ("ledger_txn", "dcf_case", "thesis", "kv")


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def dump(path: Path, tables=USER) -> dict:
    """Every row of the user's tables, in rowid order (closed before returning: Windows keeps open files)."""
    with contextlib.closing(_ro(path)) as c:
        return {t: c.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall() for t in tables}


def header(path: Path) -> tuple:
    with contextlib.closing(_ro(path)) as c:
        return (c.execute("PRAGMA user_version").fetchone()[0], c.execute("PRAGMA application_id").fetchone()[0])


def master(path: Path) -> list:
    with contextlib.closing(_ro(path)) as c:
        return c.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()


def capabilities(path: Path) -> dict:
    with contextlib.closing(_ro(path)) as c:
        return {n: (v, mw, at) for n, v, mw, at in c.execute("SELECT * FROM schema_capability")}


class StoreOn(unittest.TestCase):
    """store pointed at a database file of the test's own, as a worker process would open it."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=_TMP))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = self.dir / "personalbb.sqlite"
        store.close()
        # net's side-writes thread (started by other tests) follows store._DB_PATH: keep it off these files
        for patch in (mock.patch.object(net, "_side_writers", []), mock.patch.object(store, "_DB_PATH", self.path)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.restart)
        self.out = io.StringIO()
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def restart(self):
        """A new worker process: the per-process check runs again on the next db()."""
        store.close()
        store._initialized.discard(str(self.path))
        store._compat.pop(str(self.path), None)

    def build(self, script: str, version: int, wal: bool = False) -> None:
        with contextlib.closing(sqlite3.connect(self.path)) as c:
            if wal:
                c.execute("PRAGMA journal_mode=WAL")
            c.executescript(script)
            c.execute(f"PRAGMA user_version = {version}")
            c.commit()

    def build_old(self) -> None:
        """A database last written before user_version existed (v0): the old fundamental_fact key, user data."""
        self.build(OLD_FACT_TABLE + USER_TABLES, 0)
        with contextlib.closing(sqlite3.connect(self.path)) as c:
            c.execute("INSERT INTO fundamental_fact VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", FACT_ROW)
            c.execute("INSERT INTO fact_loaded VALUES ('999001', 'ITR', 2025, 't')")
            c.commit()

    def build_current(self, version: int = CURRENT, extra: str = "") -> None:
        """What this worker's own schema looks like, plus user data, at `version`."""
        self.build(store.SCHEMA + USER_TABLES.replace("CREATE TABLE ledger_txn", "CREATE TABLE IF NOT EXISTS ledger_txn")
                   .replace("CREATE TABLE kv", "CREATE TABLE IF NOT EXISTS kv") + extra, version)

    def pre_migration_sets(self) -> list[Path]:
        root = self.dir / "backups"
        return sorted(p for p in root.iterdir() if p.name.startswith("pre-migration-")) if root.is_dir() else []

    def assert_read_only(self, state: str):
        info = store.compat()
        self.assertEqual((info["writable"], info["state"]), (False, state), info["reasons"])
        self.assertTrue(info["message"])
        with self.assertRaises(store.SchemaReadOnly) as cm:
            store.kv_set("settings:ui", "{}")
        self.assertEqual(str(cm.exception), info["message"])
        with self.assertRaises(store.SchemaReadOnly):
            store.db().execute("INSERT INTO ledger_txn(trade_date, account, kind, created_at) VALUES ('x','x','x','x')")
        with self.assertRaises(store.SchemaReadOnly):
            store.db().executescript("CREATE TABLE IF NOT EXISTS zz_new (x)")
        with self.assertRaises(sqlite3.OperationalError):  # also an OperationalError, for existing except clauses
            store.kv_set("settings:ui", "{}")
        with contextlib.closing(store.connect(isolation_level=None)) as own:  # cachegc / side writers' connection
            with self.assertRaises(store.SchemaReadOnly):
                own.execute("DELETE FROM kv")
        self.assertFalse(store.writable())
        self.assertEqual(store.compat_summary(), {"writable": False, "state": state, "message": info["message"]})
        self.assertIn("READ-ONLY", self.out.getvalue())
        return info


class FreshDatabase(StoreOn):
    def test_new_file_gets_the_current_schema_and_its_record(self):
        store.db()
        info = store.compat()
        self.assertEqual((info["writable"], info["state"], info["message"], info["migrated"]), (True, "ok", None, []))
        self.assertEqual(header(self.path), (CURRENT, schema.APPLICATION_ID))
        caps = capabilities(self.path)
        self.assertEqual({n: (v, mw) for n, (v, mw, _) in caps.items()},
                         {n: (v, schema.MIN_WRITER.get(n, 0)) for n, v in schema.CAPABILITIES.items()})
        self.assertEqual(self.pre_migration_sets(), [])  # nothing to convert, nothing to back up
        store.kv_set("settings:ui", "{}")                # writable

    def test_summary_never_waits_for_the_check(self):
        self.assertEqual(store.compat_summary(), {"writable": None, "state": "pending", "message": None})
        self.assertFalse(self.path.exists())          # it did not open (or create) the file
        store.db()
        self.assertEqual(store.compat_summary(), {"writable": True, "state": "ok", "message": None})

    def test_reopening_writes_nothing_when_the_record_is_current(self):
        store.db()
        before = capabilities(self.path)
        self.restart()
        store.db()
        self.assertEqual(capabilities(self.path), before)
        self.assertEqual(store.compat()["state"], "ok")

    def test_an_empty_file_is_a_new_database(self):
        self.path.write_bytes(b"")
        store.db()
        self.assertEqual(header(self.path), (CURRENT, schema.APPLICATION_ID))
        self.assertEqual(store.compat()["migrated"], [])


class Upgrade(StoreOn):
    def test_v0_database_is_backed_up_then_migrated_and_user_rows_are_kept(self):
        self.build_old()
        user = dump(self.path)
        store.db()
        info = store.compat()
        self.assertEqual((info["writable"], info["state"], info["migrated"]), (True, "ok", [1]))
        self.assertEqual(header(self.path), (CURRENT, schema.APPLICATION_ID))
        self.assertEqual(dump(self.path), user)  # row for row
        sql = dict((n, s) for _, n, s in master(self.path))["fundamental_fact"]
        self.assertNotIn("PRIMARY KEY", sql)
        self.assertEqual(store.rows("SELECT value FROM fundamental_fact"), [{"value": 300.0}])
        self.assertEqual(store.rows("SELECT * FROM fact_loaded"), [])   # re-parsed on demand
        # the pre-migration copy: taken before the step, user rows complete, derived tables left out, checked
        sets = self.pre_migration_sets()
        self.assertEqual(len(sets), 1)
        self.assertRegex(sets[0].name, r"^pre-migration-\d{8}T\d{6}Z$")
        self.assertEqual(info["pre_migration_backup"], str(sets[0]))
        copy = sets[0] / "personalbb.sqlite"
        self.assertEqual(dump(copy), user)
        self.assertEqual(header(copy), (0, 0))  # the database as it was: v0
        with contextlib.closing(_ro(copy)) as c:
            self.assertEqual(c.execute("PRAGMA quick_check").fetchone()[0], "ok")
            names = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
        self.assertNotIn("fundamental_fact", names)
        self.assertEqual(info["pre_migration_backups"], [sets[0].name])

    def test_each_older_version_runs_only_its_pending_steps(self):
        def step(n):
            def run(conn):
                conn.execute(f"CREATE TABLE IF NOT EXISTS step{n} (x)")
                conn.execute(f"INSERT INTO step{n} VALUES ({n})")
            return run
        steps = (step(1), step(2), step(3))
        base = self.dir
        for start in (0, 1, 2):
            with self.subTest(start=start):
                self.restart()
                self.dir = base / f"from-v{start}"   # a state folder of its own (Windows keeps files open)
                self.dir.mkdir()
                self.path = self.dir / "personalbb.sqlite"
                self.build_current(start)
                user = dump(self.path)
                with mock.patch.object(store, "MIGRATIONS", steps), mock.patch.object(store, "_DB_PATH", self.path):
                    store.db()
                    self.assertEqual(store.compat()["migrated"], list(range(start + 1, 4)))
                    self.assertEqual(header(self.path), (3, schema.APPLICATION_ID))
                self.assertEqual(dump(self.path), user)
                names = {r[1] for r in master(self.path)}
                self.assertEqual({n for n in names if n.startswith("step")}, {f"step{n}" for n in range(start + 1, 4)})
                self.assertEqual(len(self.pre_migration_sets()), 1)
                self.assertEqual(header(self.pre_migration_sets()[0] / "personalbb.sqlite")[0], start)

    def test_module_tables_absent_are_created_on_demand(self):
        # an older worker's database: its central tables only (no module ever ran, no capability record)
        self.build(store.SCHEMA + "DROP TABLE schema_capability;", CURRENT)
        store.db()
        self.assertTrue(store.writable())
        self.assertEqual(store.compat()["unknown_objects"], [])
        cases = NamedCases("plan_case", 1)
        cases.save("plano", {"a": 1})
        self.assertEqual([r["name"] for r in store.rows("SELECT name FROM plan_case")], ["plano"])

    def test_module_tables_present_are_kept_and_unknown_ones_reported(self):
        self.build_current(CURRENT, "CREATE TABLE zz_from_a_newer_worker (x); INSERT INTO zz_from_a_newer_worker "
                                    "VALUES (1);")
        user = dump(self.path, USER + ("zz_from_a_newer_worker",))
        store.db()
        info = store.compat()
        self.assertTrue(info["writable"])                       # a new table alone is additive
        self.assertEqual(info["unknown_objects"], ["zz_from_a_newer_worker"])
        self.assertEqual(dump(self.path, USER + ("zz_from_a_newer_worker",)), user)

    def test_failed_backup_means_no_migration_and_read_only(self):
        self.build_old()
        before, user = master(self.path), dump(self.path)
        with mock.patch.object(backup, "_snapshot", side_effect=OSError(28, "No space left on device")):
            store.db()
        info = self.assert_read_only("backup_failed")
        self.assertIn("No space left", info["error"])
        self.assertEqual((master(self.path), dump(self.path), header(self.path)), (before, user, (0, 0)))
        self.assertEqual(self.pre_migration_sets(), [])
        self.assertEqual([p.name for p in (self.dir / "backups").iterdir()], [])  # the partial copy is gone
        self.assertEqual(store.rows("SELECT ticker FROM thesis"), [{"ticker": "VALE3"}])  # still readable


class Killer:
    """The step's connection, failing at a chosen statement (after the step has already changed things)."""

    def __init__(self, conn, at: str, exc: BaseException):
        self.conn, self.at, self.exc = conn, at, exc

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def __enter__(self):
        return self.conn.__enter__()

    def __exit__(self, *exc):
        return self.conn.__exit__(*exc)

    def execute(self, sql, params=()):
        if sql.startswith(self.at):
            raise self.exc
        return self.conn.execute(sql, params)


class InterruptedUpgrade(StoreOn):
    def interrupted_m1(self, exc):
        return (lambda conn: store._m1_fact_key(Killer(conn, "DROP TABLE fundamental_fact_old", exc)),)

    def test_error_inside_a_step_rolls_it_back_and_opens_read_only(self):
        self.build_old()
        before, user = master(self.path), dump(self.path, USER + ("fundamental_fact", "fact_loaded"))
        with mock.patch.object(store, "MIGRATIONS", self.interrupted_m1(sqlite3.OperationalError("disk I/O error"))):
            store.db()
            info = self.assert_read_only("migration_failed")
        self.assertIn("step 1 failed", info["reasons"][-1])
        # never half-migrated: the old key, every row, no fundamental_fact_old, fact_loaded kept, still v0
        self.assertEqual((master(self.path), dump(self.path, USER + ("fundamental_fact", "fact_loaded")),
                          header(self.path)), (before, user, (0, 0)))
        self.assertEqual(len(self.pre_migration_sets()), 1)
        self.restart()                         # the next start, with a step that works, migrates
        store.db()
        self.assertEqual((store.compat()["state"], header(self.path)[0]), ("ok", CURRENT))
        self.assertEqual(dump(self.path), {t: user[t] for t in USER})

    def test_ctrl_c_inside_a_step_leaves_the_old_version(self):
        self.build_old()
        before, user = master(self.path), dump(self.path, USER + ("fundamental_fact", "fact_loaded"))
        with mock.patch.object(store, "MIGRATIONS", self.interrupted_m1(KeyboardInterrupt())):
            with self.assertRaises(KeyboardInterrupt):
                store.db()
        self.assertEqual((master(self.path), dump(self.path, USER + ("fundamental_fact", "fact_loaded")),
                          header(self.path)), (before, user, (0, 0)))
        self.restart()
        store.db()
        self.assertEqual(header(self.path)[0], CURRENT)

    def test_step_using_commit_with_and_executescript_is_still_one_transaction(self):
        self.build_current(0)
        user = dump(self.path)

        def step(conn):
            with conn:
                conn.execute("DELETE FROM ledger_txn")
                conn.commit()
                conn.executescript("CREATE TABLE half (x); INSERT INTO half VALUES (1);")
            raise sqlite3.OperationalError("boom after commit()")
        with mock.patch.object(store, "MIGRATIONS", (step,)):
            store.db()
            self.assertEqual(store.compat()["state"], "migration_failed")
        self.assertEqual((dump(self.path), header(self.path)[0]), (user, 0))
        self.assertNotIn("half", {r[1] for r in master(self.path)})


# A worker process killed (os._exit, no cleanup, no rollback by Python) in the middle of a migration step.
_KILLED = r"""
import os, sys
from pathlib import Path
state = Path(os.environ["PERSONALBB_STATE_DIR"]).resolve()
assert Path(os.environ["PERSONALBB_TEST_TMP"]).resolve() in state.parents, state
from personalbb_worker import config, store
assert Path(config.STATE_DIR).resolve() == state, config.STATE_DIR
path, mode = Path(sys.argv[1]), sys.argv[2]
assert Path(os.environ["PERSONALBB_TEST_TMP"]).resolve() in path.resolve().parents, path
store._DB_PATH = path
real = store._m1_fact_key

class Kill:
    def __init__(self, conn): self.conn = conn
    def __getattr__(self, name): return getattr(self.conn, name)
    def __enter__(self): return self.conn.__enter__()
    def __exit__(self, *exc): return self.conn.__exit__(*exc)
    def execute(self, sql, params=()):
        if sql.startswith("DROP TABLE fundamental_fact_old"):
            os._exit(3)
        return self.conn.execute(sql, params)

def step1(conn):
    conn.execute("CREATE TABLE step1 (x)")
    conn.execute("INSERT INTO step1 VALUES (1)")

def step2(conn):
    conn.execute("CREATE TABLE step2 (x)")
    conn.execute("DELETE FROM ledger_txn")
    os._exit(3)

store.MIGRATIONS = {"inside-m1": (lambda conn: real(Kill(conn)),), "between-steps": (step1, step2)}[mode]
store.db()
print("not killed")
"""


class KilledUpgrade(StoreOn):
    def kill(self, mode: str):
        state = self.dir / "child" / "state"  # the child's own throwaway dirs, whatever another test left in environ
        env = {**os.environ, "PERSONALBB_TEST_TMP": _TMP, "PERSONALBB_STATE_DIR": str(state),
               "PERSONALBB_DATA_DIR": str(state.parent / "data"), "PERSONALBB_PROFILE": "test",
               "PYTHONPATH": str(PKG.parent) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        res = subprocess.run([sys.executable, "-c", _KILLED, str(self.path), mode], env=env, capture_output=True,
                             text=True, timeout=120, cwd=str(PKG.parent))
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr[-3000:])

    def test_killed_inside_the_step(self):
        self.build_old()
        before, user = master(self.path), dump(self.path, USER + ("fundamental_fact", "fact_loaded"))
        self.kill("inside-m1")
        self.assertEqual((master(self.path), dump(self.path, USER + ("fundamental_fact", "fact_loaded")),
                          header(self.path)), (before, user, (0, 0)))
        with contextlib.closing(_ro(self.path)) as c:
            self.assertEqual(c.execute("PRAGMA quick_check").fetchone()[0], "ok")
        store.db()                              # the next start migrates it
        self.assertEqual((store.compat()["state"], header(self.path)[0]), ("ok", CURRENT))
        self.assertEqual(dump(self.path), {t: user[t] for t in USER})

    def test_killed_between_steps(self):
        self.build_current(0)
        user = dump(self.path)
        self.kill("between-steps")
        names = {r[1] for r in master(self.path)}
        self.assertEqual(header(self.path)[0], 1)  # step 1 committed with its bump, step 2 never happened
        self.assertIn("step1", names)
        self.assertNotIn("step2", names)
        self.assertEqual(dump(self.path), user)    # step 2's DELETE was not kept

        ran = []
        with mock.patch.object(store, "MIGRATIONS", (lambda c: ran.append(1), lambda c: ran.append(2))):
            store.db()
        self.assertEqual((ran, header(self.path)[0]), ([2], 2))


class Downgrade(StoreOn):
    """A database written by a newer schema, opened by this (older) code: read-only, no write, nothing migrated."""

    def check_untouched(self, state: str):
        raw, user, master_before = self.path.read_bytes(), dump(self.path), master(self.path)
        store.db()
        info = self.assert_read_only(state)
        self.assertEqual(store.rows("SELECT ticker FROM ledger_txn ORDER BY id"),
                         [{"ticker": "PETR4"}, {"ticker": "PETR4"}])      # reads work
        self.assertEqual(store.one("SELECT name FROM dcf_case")["name"], "base")
        NamedCases("plan_case", 1)._db()  # an existing module table: CREATE ... IF NOT EXISTS is a no-op
        with self.assertRaises(store.SchemaReadOnly):                     # an absent one cannot be created
            NamedCases("cix_def", 1)._db()
        self.restart()
        self.assertEqual(self.path.read_bytes(), raw)                       # byte for byte
        self.assertEqual((dump(self.path), master(self.path)), (user, master_before))
        self.assertEqual(self.pre_migration_sets(), [])
        return info

    def test_newer_central_version(self):
        self.build_current(CURRENT + 1, "CREATE TABLE IF NOT EXISTS plan_case (id INTEGER PRIMARY KEY, name TEXT);")
        info = self.check_untouched("newer")
        self.assertEqual(header(self.path)[0], CURRENT + 1)  # never migrated down
        self.assertIn(f"central schema v{CURRENT + 1} is newer than this worker's v{CURRENT}", info["reasons"][0])

    def test_newer_capability_that_older_writers_must_not_touch(self):
        self.build_current(CURRENT, "CREATE TABLE IF NOT EXISTS plan_case (id INTEGER PRIMARY KEY, name TEXT);"
                                    "INSERT INTO schema_capability VALUES ('dcf', 3, 2, '2027-01-01T00:00:00Z');")
        info = self.check_untouched("newer")
        self.assertEqual(info["newer_capabilities"], {"dcf": [3, 1]})
        self.assertIn("capability dcf v3 needs a writer at v2", info["reasons"][0])

    def test_unknown_module_that_older_writers_must_not_touch(self):
        self.build_current(CURRENT, "CREATE TABLE IF NOT EXISTS plan_case (id INTEGER PRIMARY KEY, name TEXT);"
                                    "INSERT INTO schema_capability VALUES ('newmod', 1, 1, '2027-01-01T00:00:00Z');")
        self.assertIn("unknown module", self.check_untouched("newer")["reasons"][0])

    def test_foreign_application_id(self):
        self.build_current(CURRENT, "CREATE TABLE IF NOT EXISTS plan_case (id INTEGER PRIMARY KEY, name TEXT);"
                                    "PRAGMA application_id = 1234;")
        self.check_untouched("foreign")

    def test_unreadable_record(self):
        self.build_current(CURRENT, "CREATE TABLE IF NOT EXISTS plan_case (id INTEGER PRIMARY KEY, name TEXT);"
                                    "INSERT INTO schema_capability VALUES ('ai', 'x', 0, 't');")
        self.check_untouched("unreadable")

    def test_newer_wal_database_left_by_a_killed_newer_worker(self):
        self.build_current(CURRENT + 1, "CREATE TABLE IF NOT EXISTS plan_case (id INTEGER PRIMARY KEY);")
        newer = sqlite3.connect(self.path)            # the newer worker, still holding its -wal
        self.addCleanup(newer.close)
        newer.execute("PRAGMA journal_mode=WAL")
        newer.execute("PRAGMA wal_autocheckpoint=0")
        newer.execute("INSERT INTO ledger_txn(trade_date, account, kind, ticker, created_at) "
                      "VALUES ('2026-11-09', 'PRINCIPAL', 'BUY', 'ITUB4', 't')")
        newer.commit()
        store.db()
        self.assert_read_only("newer")
        self.assertEqual(store.one("SELECT ticker FROM ledger_txn ORDER BY id DESC LIMIT 1")["ticker"], "ITUB4")
        self.assertEqual(header(self.path)[0], CURRENT + 1)

    def test_newer_additive_change_stays_writable_and_the_record_is_never_lowered(self):
        self.build_current(CURRENT, "INSERT INTO schema_capability VALUES ('ai', 5, 0, '2027-01-01T00:00:00Z'), "
                                    "('newmod', 2, 0, '2027-01-01T00:00:00Z');")
        store.db()
        info = store.compat()
        self.assertEqual((info["writable"], info["newer_capabilities"]), (True, {"ai": [5, 2], "newmod": [2, 0]}))
        caps = capabilities(self.path)
        self.assertEqual((caps["ai"][:2], caps["newmod"][:2]), ((5, 0), (2, 0)))   # kept as the newer worker left
        self.assertEqual(caps["store"][:2], (1, 0))                                 # added by this one
        store.kv_set("settings:ui", "{}")

    def test_message_names_the_newest_pre_migration_copy_this_worker_can_open(self):
        def copy_at(name, version):
            d = self.dir / "backups" / name
            d.mkdir(parents=True)
            with contextlib.closing(sqlite3.connect(d / "personalbb.sqlite")) as c:
                c.execute("CREATE TABLE kv (k, v)")
                c.execute(f"PRAGMA user_version = {version}")
        copy_at("pre-migration-20261101T100000Z", CURRENT - 1)
        copy_at("pre-migration-20261103T100000Z", CURRENT)
        copy_at("pre-migration-20261105T100000Z", CURRENT + 1)       # taken by an even newer worker: too new
        (self.dir / "backups" / "pre-migration-20261107T100000Z").mkdir()   # no copy in it
        self.build_current(CURRENT + 1)
        store.db()
        info = store.compat()
        self.assertEqual(info["pre_migration_backups"][:2], ["pre-migration-20261107T100000Z",
                                                             "pre-migration-20261105T100000Z"])
        self.assertIn("pre-migration-20261103T100000Z", info["message"])
        self.assertNotIn("20261105", info["message"])
        self.assertNotIn("20261107", info["message"])


def killed_wal_writer(path: Path, version: int, rows=(("ITUB4",),)) -> bytes:
    """A WAL database whose last rows live only in its -wal, as a killed worker leaves it; returns the -wal bytes."""
    with contextlib.closing(sqlite3.connect(path)) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(store.SCHEMA)
        c.execute(f"PRAGMA user_version = {version}")
        c.commit()
    c = sqlite3.connect(path)
    c.execute("PRAGMA wal_autocheckpoint=0")
    c.executemany("INSERT INTO ledger_txn(trade_date, account, kind, ticker, created_at) "
                  "VALUES ('2026-11-09', 'PRINCIPAL', 'BUY', ?, 't')", rows)
    c.commit()
    wal = path.with_name(path.name + "-wal")
    kept = wal.read_bytes()
    c.close()                  # a clean close checkpoints and deletes the -wal: put it back as a kill would leave it
    wal.write_bytes(kept)
    return kept


class DamagedFile(StoreOn):
    """Files SQLite must not open at all (CLAUDE.md §1.4): nothing is created, deleted or changed, the state says why."""

    def files(self) -> dict:
        return {p.name: p.read_bytes() for p in self.dir.iterdir() if p.is_file()}

    def check_damaged(self):
        before = self.files()
        with self.assertRaises(store.DatabaseDamaged) as cm:
            store.db()
        self.assertIsInstance(cm.exception, store.SchemaReadOnly)  # app.py answers it with 409 and the message
        self.assertIn("docs/recovery.md", str(cm.exception))
        with self.assertRaises(store.DatabaseDamaged):
            store.connect(isolation_level=None)
        info = store.compat()
        self.assertEqual((info["writable"], info["state"]), (False, "damaged"))
        self.assertEqual(store.compat_summary(), {"writable": False, "state": "damaged", "message": info["message"]})
        self.restart()
        self.assertEqual(self.files(), before)  # byte for byte, no file added or removed
        return info

    def test_empty_main_file_next_to_a_wal_with_data(self):
        wal = killed_wal_writer(self.path, CURRENT)
        self.assertGreater(len(wal), 1000)
        self.path.write_bytes(b"")
        info = self.check_damaged()
        self.assertIn("empty (0 bytes)", info["reasons"][0])
        self.assertEqual(self.path.with_name("personalbb.sqlite-wal").read_bytes(), wal)

    def test_missing_main_file_next_to_a_wal_with_data(self):
        killed_wal_writer(self.path, CURRENT)
        self.path.unlink()
        self.assertIn("missing", self.check_damaged()["reasons"][0])

    def test_all_zero_header_without_a_journal(self):
        self.path.write_bytes(b"\x00" * 4096)
        self.assertIn("not a SQLite database", self.check_damaged()["reasons"][0])

    def test_not_a_database_next_to_its_wal(self):
        killed_wal_writer(self.path, CURRENT)
        self.path.write_bytes(b"this is not a database" * 100)
        self.assertIn("not a SQLite database", self.check_damaged()["reasons"][0])

    def test_malformed_database(self):
        self.build_current(CURRENT)
        raw = bytearray(self.path.read_bytes())
        raw[100:4096] = b"\xff" * (4096 - 100)   # page 1 after the header: sqlite_master is garbage
        self.path.write_bytes(bytes(raw))
        self.check_damaged()

    def test_empty_main_file_with_an_empty_wal_is_a_new_database(self):
        self.path.write_bytes(b"")
        self.path.with_name("personalbb.sqlite-wal").write_bytes(b"")
        store.db()
        self.assertEqual((store.compat()["state"], header(self.path)), ("ok", (CURRENT, schema.APPLICATION_ID)))


JOURNAL = b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7" * 64  # a rollback journal's header: before-images only


class FileBeingCreated(StoreOn):
    """Another process creating the database (rollback mode): only a -journal beside an empty, missing or all-zero
    main file. Undecided: nothing is opened or cached, and the next use decides once the file is complete."""

    def files(self) -> dict:
        return {p.name: p.read_bytes() for p in self.dir.iterdir() if p.is_file()}

    def check_not_ready(self):
        before = self.files()
        with self.assertRaises(store.DatabaseNotReady):
            store.db()
        summary = store.compat_summary()
        self.assertEqual(summary["state"], "error")
        self.assertIn("another process seems to be creating it", summary["error"])
        self.assertEqual(self.files(), before)
        self.path.with_name("personalbb.sqlite-journal").unlink()   # the other process finished
        if self.path.exists():
            self.path.unlink()
        self.build_current(CURRENT)
        store.db()                                                  # decided now: not cached before
        self.assertEqual(store.compat()["state"], "ok")

    def test_empty_main_file_next_to_a_journal(self):
        self.path.write_bytes(b"")
        self.path.with_name("personalbb.sqlite-journal").write_bytes(JOURNAL)
        self.check_not_ready()

    def test_missing_main_file_next_to_a_journal(self):
        self.path.with_name("personalbb.sqlite-journal").write_bytes(JOURNAL)
        self.check_not_ready()

    def test_all_zero_header_next_to_a_journal(self):
        self.path.write_bytes(b"\x00" * 4096)
        self.path.with_name("personalbb.sqlite-journal").write_bytes(JOURNAL)
        self.check_not_ready()

    def test_a_wal_with_data_is_still_damaged_even_with_a_journal(self):
        killed_wal_writer(self.path, CURRENT)
        self.path.write_bytes(b"")
        self.path.with_name("personalbb.sqlite-journal").write_bytes(JOURNAL)
        with self.assertRaises(store.DatabaseDamaged):
            store.db()


def busy(name: str = "SQLITE_BUSY") -> sqlite3.OperationalError:
    e = sqlite3.OperationalError("database is locked" if name == "SQLITE_BUSY" else "database table is locked")
    e.sqlite_errorname = name
    return e


class BusyIsUndecided(StoreOn):
    """SQLITE_BUSY / SQLITE_LOCKED while migrating or setting up: re-raised, never a lasting state; the next use
    tries again."""

    def test_busy_during_a_step(self):
        self.build_current(0)
        user = dump(self.path)
        calls = []

        def step(conn):
            calls.append(1)
            conn.execute("DELETE FROM ledger_txn")
            if len(calls) == 1:
                raise busy()
        with mock.patch.object(store, "MIGRATIONS", (step,)):
            with self.assertRaises(sqlite3.OperationalError):
                store.db()
            self.assertEqual(store.compat_summary()["state"], "error")
            self.assertEqual((dump(self.path), header(self.path)[0]), (user, 0))   # rolled back
            store.db()                                                          # retried, not cached
            self.assertEqual((store.compat()["state"], header(self.path)[0]), ("ok", 1))
        self.assertEqual(len(self.pre_migration_sets()), 1)                    # the retry reused the copy

    def test_locked_while_setting_up(self):
        self.build_current(CURRENT)
        with mock.patch.object(schema, "merge", side_effect=busy("SQLITE_LOCKED")):
            with self.assertRaises(sqlite3.OperationalError):
                store.db()
        self.assertEqual(store.compat_summary()["state"], "error")
        self.assertEqual(header(self.path), (CURRENT, 0))                      # rolled back with the check
        store.db()
        self.assertEqual((store.compat()["state"], header(self.path)), ("ok", (CURRENT, schema.APPLICATION_ID)))

    def test_busy_while_backing_up(self):
        self.build_current(0)
        with mock.patch.object(backup, "_snapshot", side_effect=busy()):
            with self.assertRaises(sqlite3.OperationalError):
                store.db()
        self.assertEqual(store.compat_summary()["state"], "error")              # not "backup_failed"
        store.db()
        self.assertEqual(store.compat()["state"], "ok")

    def test_other_errors_still_stick(self):
        self.build_current(0)
        with mock.patch.object(store, "MIGRATIONS", (lambda c: (_ for _ in ()).throw(sqlite3.OperationalError("x")),)):
            store.db()
            self.assertEqual(store.compat_summary()["state"], "migration_failed")


class UndecidedCheck(StoreOn):
    def test_capability_table_in_another_format_is_read_only_not_an_error(self):
        self.build_current(CURRENT, "DROP TABLE schema_capability; "
                                    "CREATE TABLE schema_capability (name TEXT PRIMARY KEY, data TEXT); "
                                    "INSERT INTO schema_capability VALUES ('store', '{\"v\": 2}');")
        raw = self.path.read_bytes()
        store.db()                                 # no OperationalError('no such column: version')
        info = self.assert_read_only("unreadable")
        self.assertIn("no such column", info["reasons"][0])
        self.assertEqual(store.rows("SELECT ticker FROM thesis"), [{"ticker": "VALE3"}])
        self.restart()
        self.assertEqual(self.path.read_bytes(), raw)

    def test_busy_or_other_errors_never_fall_back_to_read_write(self):
        self.build_current(CURRENT)
        raw = self.path.read_bytes()
        err = sqlite3.OperationalError("database is locked")
        err.sqlite_errorname = "SQLITE_BUSY"
        opened = []
        real = sqlite3.connect

        def spy(*args, **kwargs):
            opened.append(kwargs.get("uri", False))
            return real(*args, **kwargs)
        with mock.patch.object(store, "_inspect", side_effect=err), mock.patch.object(store.sqlite3, "connect", spy):
            with self.assertRaises(sqlite3.OperationalError):
                store.db()
        self.assertEqual(opened, [True])           # only the read-only probe
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(store.compat_summary()["state"], "error")    # not "pending" forever
        self.assertIn("database is locked", store.compat_summary()["error"])
        store.db()                                 # not decided: the next use checks again
        self.assertEqual(store.compat_summary()["state"], "ok")

    def test_hot_journal_is_rolled_back_by_a_read_write_open(self):
        other = self.dir / "elsewhere"
        other.mkdir()
        src = other / "personalbb.sqlite"
        with contextlib.closing(sqlite3.connect(src)) as c:
            c.executescript(store.SCHEMA + USER_TABLES.replace("CREATE TABLE ledger_txn", "CREATE TABLE IF NOT EXISTS "
                            "ledger_txn").replace("CREATE TABLE kv", "CREATE TABLE IF NOT EXISTS kv"))
            c.execute(f"PRAGMA user_version = {CURRENT}")
            c.commit()
        user = dump(src)
        w = sqlite3.connect(src)                   # a writer stopped mid-transaction: its journal is hot
        self.addCleanup(w.close)
        w.execute("PRAGMA cache_size=1")
        w.execute("BEGIN")
        w.execute("DELETE FROM ledger_txn")
        w.executemany("INSERT INTO kv VALUES (?, ?)", [(f"k{i}", "x" * 200) for i in range(3000)])
        journal = src.with_name(src.name + "-journal")
        self.assertTrue(journal.exists())
        shutil.copy(src, self.path)
        shutil.copy(journal, self.path.with_name(self.path.name + "-journal"))
        w.rollback()
        store.db()
        self.assertEqual(store.compat()["state"], "ok")
        self.assertEqual(dump(self.path), user)    # the half-done transaction was rolled back, not kept


class RaceBetweenCheckAndWrite(StoreOn):
    def test_database_upgraded_by_another_worker_after_the_check(self):
        self.build_current(CURRENT + 1)            # what the file is when the read-write connection opens
        raw = self.path.read_bytes()
        stale = {"user_version": CURRENT, "application_id": 0, "objects": {"kv": "table"}, "capabilities": None}
        with mock.patch.object(store, "_probe", return_value=stale):   # what the unlocked check saw a moment before
            store.db()
        info = self.assert_read_only("newer")
        self.assertIn("changed between the read-only check and the read-write open", info["reasons"][-1])
        self.restart()
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.pre_migration_sets(), [])

    def test_set_up_checks_again_under_the_write_lock_before_creating_anything(self):
        self.build_current(CURRENT, "DROP TABLE macro_obs; DROP TABLE screen_metric;")  # tables SCHEMA would create
        real = store._inspect
        calls = []

        def inspect(conn):  # the third read is the one inside _record's transaction: a newer worker got there first
            calls.append(1)
            out = real(conn)
            return {**out, "user_version": CURRENT + 1} if len(calls) == 3 else out
        with mock.patch.object(store, "_inspect", inspect):
            store.db()
        info = self.assert_read_only("newer")
        self.assertEqual(len(calls), 3)
        self.assertIn("changed by another worker meanwhile", info["reasons"][-1])
        self.assertEqual(header(self.path), (CURRENT, 0))   # not stamped
        self.assertNotIn("store", capabilities(self.path))
        names = {r[1] for r in master(self.path)}
        self.assertFalse({"macro_obs", "screen_metric"} & names)   # no empty table recreated inside the newer file
        with contextlib.closing(_ro(self.path)) as c:
            self.assertEqual(c.execute("PRAGMA journal_mode").fetchone()[0], "delete")  # WAL comes after the check


class BackupNeverWritesTheSource(StoreOn):
    def test_daily_backup_of_a_newer_wal_database_keeps_its_wal(self):
        wal = killed_wal_writer(self.path, CURRENT + 1, rows=(("ITUB4",), ("BBAS3",)))
        main = self.path.read_bytes()
        with mock.patch.object(backup.config, "STATE_DIR", self.dir), \
                mock.patch.dict(backup._state, {"last": None, "error": None}):
            backup.run(date(2026, 11, 2))
        self.assertEqual(self.path.with_name("personalbb.sqlite-wal").read_bytes(), wal)
        self.assertEqual(self.path.read_bytes(), main)
        copy = self.dir / "backups" / "2026-11-02" / "personalbb.sqlite"
        self.assertEqual([r[0] for r in dump(copy, ("ledger_txn",))["ledger_txn"]], [1, 2])  # rows from the -wal


class PreMigrationReuse(StoreOn):
    def test_a_step_that_keeps_failing_reuses_its_backup_until_the_data_changes(self):
        def boom(conn):
            raise sqlite3.OperationalError("step bug")
        self.build_current(0)
        with mock.patch.object(store, "MIGRATIONS", (boom,)):
            store.db()
            first = store.compat()["pre_migration_backup"]
            for _ in range(2):                           # two more starts
                self.restart()
                store.db()
                self.assertEqual(store.compat()["state"], "migration_failed")
                self.assertEqual(store.compat()["pre_migration_backup"], first)
            self.assertEqual(len(self.pre_migration_sets()), 1)
            self.assertIn("reused", self.out.getvalue())
            self.restart()
            with contextlib.closing(sqlite3.connect(self.path)) as c:   # e.g. an older worker wrote meanwhile
                c.execute("UPDATE thesis SET body = 'texto editado'")
                c.commit()
            store.db()
            self.assertNotEqual(store.compat()["pre_migration_backup"], first)
        sets = self.pre_migration_sets()
        self.assertEqual(len(sets), 2)                   # the first one is kept
        self.assertEqual(dump(sets[0] / "personalbb.sqlite")["thesis"][0][4], "texto da tese")
        manifest = backup._manifest(Path(first))
        self.assertEqual((manifest["source"], manifest["user_version"]), (str(self.path), 0))

    def test_raising_a_min_writer_backs_up_first(self):
        self.build_current(CURRENT)
        with mock.patch.dict(schema.MIN_WRITER, {"dcf": 1}):
            store.db()
            info = store.compat()
            self.assertTrue(info["writable"])
            self.assertEqual(len(self.pre_migration_sets()), 1)
            self.assertEqual(capabilities(self.path)["dcf"][:2], (1, 1))
            self.restart()
            store.db()                                   # already recorded: no new backup
            self.assertIsNone(store.compat()["pre_migration_backup"])
        self.assertEqual(len(self.pre_migration_sets()), 1)

    def test_a_new_database_needs_no_backup_for_a_min_writer(self):
        with mock.patch.dict(schema.MIN_WRITER, {"dcf": 1}):
            store.db()
        self.assertEqual(self.pre_migration_sets(), [])


class UncPaths(StoreOn):
    # Windows path semantics: elsewhere Path(r"\\server\share\…") is a PosixPath whose backslashes are ordinary
    # characters (the Ubuntu CI job), so there is no UNC path to convert.
    @unittest.skipUnless(os.name == "nt", "UNC and drive-letter paths exist only on Windows")
    def test_uri_of_a_unc_path(self):
        self.assertEqual(store.ro_uri(Path(r"\\server\share\PersonalBB\state\personalbb.sqlite")),
                         "file:////server/share/PersonalBB/state/personalbb.sqlite?mode=ro")
        self.assertEqual(store.ro_uri(Path(r"C:\Users\x\state\personalbb.sqlite")),
                         "file:C:/Users/x/state/personalbb.sqlite?mode=ro")

    def test_unc_path_opens_read_only(self):
        drive, rest = os.path.splitdrive(str(self.path))
        unc = Path(f"\\\\localhost\\{drive[0]}$" + rest) if len(drive) == 2 else None
        if unc is None or not os.path.exists(unc.parent):
            self.skipTest("no \\\\localhost\\<drive>$ administrative share here")
        self.build_current(CURRENT)
        with contextlib.closing(sqlite3.connect(store.ro_uri(unc), uri=True)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM ledger_txn").fetchone()[0], 2)
        with contextlib.closing(backup._open_ro(unc)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM thesis").fetchone()[0], 1)


class PreMigrationBackup(StoreOn):
    def test_folders_are_never_pruned_and_are_listed(self):
        self.build_current(CURRENT)
        with mock.patch.object(backup.config, "STATE_DIR", self.dir), \
                mock.patch.dict(backup._state, {"last": None, "error": None}):
            first = backup.pre_migration(self.path)
            with contextlib.closing(sqlite3.connect(self.path)) as c:
                c.execute("UPDATE thesis SET title = 'outro'")
                c.commit()
            second = backup.pre_migration(self.path)          # other content, same second: a folder of its own
            self.assertNotEqual(first["dir"], second["dir"])
            self.assertFalse(second["reused"])
            backup.run(date(2026, 11, 2))
            backup.prune()
            names = sorted(p.name for p in (self.dir / "backups").iterdir())
            self.assertEqual(names, sorted(["2026-11-02", Path(first["dir"]).name, Path(second["dir"]).name]))
            self.assertEqual({s["name"] for s in backup.listing()["pre_migration"]},
                             {Path(first["dir"]).name, Path(second["dir"]).name})
        self.assertEqual(dump(Path(second["dir"]) / "personalbb.sqlite"), dump(self.path))
        self.assertEqual(dump(Path(first["dir"]) / "personalbb.sqlite")["thesis"][0][2], "minério")

    def test_interrupted_copy_leaves_no_pre_migration_folder(self):
        self.build_current(CURRENT)
        with mock.patch.object(backup, "_snapshot", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                backup.pre_migration(self.path)
        self.assertEqual(list((self.dir / "backups").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
