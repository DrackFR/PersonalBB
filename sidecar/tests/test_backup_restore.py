"""BACKUP restore (C03): a backup goes back over a healthy, empty, missing or malformed state file. The backup is
checked before anything is touched, the current file and its -wal/-shm are moved aside unread, never deleted, and a
failure at any step (disk full, interrupt, a file in use, a worker still running) leaves both the backup and the
previous files. Only synthetic databases in _isolation temp dirs."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import contextlib  # noqa: E402
import errno  # noqa: E402
import hashlib  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from datetime import date  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import backup, config, store  # noqa: E402

DAY = date(2026, 11, 2)
DB = "personalbb.sqlite"
FILES = (DB, DB + "-wal", DB + "-shm")


def counts(path: Path) -> dict:
    """Rows per ordinary table, read here independently of backup.py."""
    with contextlib.closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as c:
        names = [n for (n,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE "
                                         "'sqlite_%' AND sql NOT LIKE 'CREATE VIRTUAL%'")]
        return {n: c.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}


def quick_check(path: Path) -> str:
    with contextlib.closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as c:
        return c.execute("PRAGMA quick_check").fetchone()[0]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RestoreCase(unittest.TestCase):
    """A STATE_DIR of its own whose backup set for DAY holds 3 trades, 2 kv rows and 2 notes; the live file has moved on
    since (2 more trades) and is left the way a killed worker leaves it: main file + -wal + -shm."""

    def setUp(self):
        self.state = Path(tempfile.mkdtemp(dir=_TMP))
        self.addCleanup(shutil.rmtree, self.state, ignore_errors=True)
        for patch in (mock.patch.object(config, "STATE_DIR", self.state),
                      mock.patch.dict(backup._state, {"last": None, "error": None}),
                      mock.patch.object(backup, "worker_running", return_value=None)):
            patch.start()
            self.addCleanup(patch.stop)
        live = sqlite3.connect(self.state / DB)
        try:
            live.execute("PRAGMA journal_mode=WAL")
            live.execute("PRAGMA wal_autocheckpoint=0")
            live.executescript(store.SCHEMA)
            live.execute(f"PRAGMA user_version = {len(store.MIGRATIONS)}")
            live.execute("CREATE TABLE user_note (body TEXT)")
            live.executemany("INSERT INTO user_note VALUES (?)", [("tese A",), ("tese B",)])
            live.executemany("INSERT INTO kv VALUES (?, ?)", [("settings:ui", "{}"), ("watchlist", "[]")])
            for t in ("PETR4", "VALE3", "ITUB4"):
                self.trade(live, t)
            live.commit()
            backup.run(DAY)
            for t in ("BBAS3", "WEGE3"):
                self.trade(live, t)
            live.commit()
            kept = {n: (self.state / n).read_bytes() for n in FILES}  # what a killed worker leaves on disk
        finally:
            live.close()
        for n, data in kept.items():
            (self.state / n).write_bytes(data)
        self.source = backup.backups_dir() / DAY.isoformat() / DB
        self.source_digest = digest(self.source)
        self.expected = counts(self.source)

    @staticmethod
    def trade(conn, ticker):
        conn.execute("INSERT INTO ledger_txn(trade_date, account, kind, ticker, qty, created_at) "
                     "VALUES ('2026-10-30', 'PRINCIPAL', 'BUY', ?, 100, 't')", (ticker,))

    def state_files(self) -> dict:
        return {p.name: p.read_bytes() for p in self.state.iterdir() if p.is_file()}

    def aside_dirs(self) -> list:
        return sorted(p for p in backup.backups_dir().iterdir() if p.name.startswith("pre-restore-"))

    def assert_backup_intact(self):
        self.assertEqual(digest(self.source), self.source_digest)
        self.assertEqual(quick_check(self.source), "ok")

    def assert_restored(self, out):
        target = self.state / DB
        self.assertEqual(out["restored"], str(target))
        self.assertEqual(quick_check(target), "ok")
        self.assertEqual(counts(target), self.expected)
        self.assertEqual(self.expected["ledger_txn"], 3)
        self.assertEqual((self.expected["user_note"], self.expected["kv"]), (2, 2))
        self.assertEqual(out["tables"], self.expected)
        for n in FILES[1:] + (DB + "-journal",):
            self.assertFalse((self.state / n).exists(), n)  # no stale companion next to the restored file
        self.assertEqual([p.name for p in self.state.iterdir() if p.name.startswith(".")], [])  # no temp copy
        self.assert_backup_intact()


class RestoreTargetsTest(RestoreCase):
    def test_healthy_target_is_moved_aside_with_its_wal_and_shm(self):
        before = self.state_files()
        self.assertEqual(set(before), set(FILES))
        with mock.patch.object(backup, "_fsync", wraps=backup._fsync) as fsync:
            out = backup.restore(DAY)
        self.assert_restored(out)
        fsync.assert_called_once()
        self.assertTrue(fsync.call_args.args[0].name.startswith(".restore-"))
        (aside,) = self.aside_dirs()
        self.assertRegex(aside.name, r"^pre-restore-\d{8}T\d{6}Z$")
        self.assertEqual(out["set_aside"], str(aside))
        self.assertEqual(out["previous"], str(aside / DB))
        self.assertEqual(sorted(out["moved"]), sorted(FILES))
        self.assertEqual({p.name: p.read_bytes() for p in aside.iterdir()}, before)  # byte for byte, unread
        self.assertEqual([s["date"] for s in backup.listing()["sets"]], ["2026-11-02"])  # not taken for a set

    def test_malformed_target_restores(self):
        """What the audit reproduced (A03): a target SQLite cannot open no longer stops the restore."""
        for label, main in (("garbage", b"this is not a database" * 500),
                            ("bad pages", (self.state / DB).read_bytes()[:100] + b"\xff" * 8000)):
            with self.subTest(label):
                for n in FILES[1:]:   # a real -wal would hand SQLite a sound page 1
                    (self.state / n).unlink(missing_ok=True)
                (self.state / DB).write_bytes(main)
                with self.assertRaises(sqlite3.DatabaseError):   # SQLite cannot use it
                    quick_check(self.state / DB)
                (self.state / (DB + "-wal")).write_bytes(b"\x00junk-wal" * 50)
                (self.state / (DB + "-shm")).write_bytes(b"\x01junk-shm" * 50)
                before = self.state_files()
                out = backup.restore(DAY)
                self.assert_restored(out)
                aside = Path(out["set_aside"])
                self.assertEqual({p.name: p.read_bytes() for p in aside.iterdir()}, before)

    def test_missing_target(self):
        for n in FILES:
            (self.state / n).unlink()
        out = backup.restore(DAY)
        self.assert_restored(out)
        self.assertEqual((out["previous"], out["set_aside"], out["moved"]), (None, None, []))
        self.assertEqual(self.aside_dirs(), [])

    def test_empty_target(self):
        for n in FILES[1:]:
            (self.state / n).unlink()
        (self.state / DB).write_bytes(b"")
        out = backup.restore(DAY)
        self.assert_restored(out)
        self.assertEqual(out["moved"], [DB])
        self.assertEqual((Path(out["previous"])).read_bytes(), b"")

    def test_hot_rollback_journal_is_set_aside_too(self):
        (self.state / (DB + "-journal")).write_bytes(b"hot journal")
        out = backup.restore(DAY)
        self.assert_restored(out)
        self.assertEqual((Path(out["set_aside"]) / (DB + "-journal")).read_bytes(), b"hot journal")

    def test_the_restore_can_be_rolled_back_as_the_runbook_says(self):
        """docs/recovery.md, "Undo a restore": move the restored files into a new folder, the set-aside ones back."""
        out = backup.restore(DAY)
        undone = self.state / "backups" / "undone-restore"
        undone.mkdir()
        for p in list(self.state.iterdir()):
            if p.is_file() and p.name.startswith(DB):
                os.replace(p, undone / p.name)
        for p in Path(out["set_aside"]).iterdir():
            os.replace(p, self.state / p.name)
        with contextlib.closing(sqlite3.connect(self.state / DB)) as conn:   # the killed worker's -wal replays
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ledger_txn").fetchone()[0], 5)
            self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")


class RestoreRefusalsTest(RestoreCase):
    def assert_untouched(self, before):
        self.assertEqual(self.state_files(), before)
        self.assertEqual(self.aside_dirs(), [])
        self.assert_backup_intact()

    def test_refused_while_a_worker_runs(self):
        before = self.state_files()
        with mock.patch.object(backup, "worker_running", return_value="a program is listening on 127.0.0.1:1"):
            with self.assertRaises(backup.WorkerRunning) as cm:
                backup.restore(DAY)
        self.assertIn("nothing was changed", str(cm.exception))
        self.assert_untouched(before)

    def test_worker_started_meanwhile_is_caught_before_the_move(self):
        before = self.state_files()
        with mock.patch.object(backup, "worker_running", side_effect=[None, "the PersonalBB window holds x.lock"]):
            with self.assertRaises(backup.WorkerRunning) as cm:
                backup.restore(DAY)
        self.assertIn("Nothing was moved", str(cm.exception))
        self.assert_untouched(before)

    def test_malformed_backup_is_refused_before_the_target_is_touched(self):
        before = self.state_files()
        self.source.write_bytes(self.source.read_bytes()[:100] + b"\xff" * 8000)
        self.source_digest = digest(self.source)
        with self.assertRaises(backup.RestoreError) as cm:
            backup.restore(DAY)
        self.assertIn(str(self.source), str(cm.exception))
        self.assertEqual(digest(self.source), self.source_digest)
        self.assertEqual(self.state_files(), before)
        self.assertEqual(self.aside_dirs(), [])

    def test_not_a_backup_of_the_state_file_is_refused(self):
        before = self.state_files()
        self.source.unlink()
        with contextlib.closing(sqlite3.connect(self.source)) as c:
            c.execute("CREATE TABLE note (body TEXT)")
            c.commit()
        with self.assertRaises(backup.RestoreError) as cm:
            backup.restore(DAY)
        self.assertIn("ledger_txn", str(cm.exception))
        self.assertEqual(self.state_files(), before)
        self.source.write_bytes(b"plain text")
        with self.assertRaises(backup.RestoreError):
            backup.restore(DAY)
        self.assertEqual(self.state_files(), before)

    def test_names_outside_the_state_folder_are_refused(self):
        for name in ("../personalbb.sqlite", "sub/personalbb.sqlite", DB + "-wal", ".hidden", ""):
            with self.subTest(name), self.assertRaises(ValueError):
                backup.restore(DAY, name)


class RestoreFailuresTest(RestoreCase):
    """Disk full, interrupts and files in use at each step: the backup and the previous files always survive."""

    def partial_copy(self, exc):
        def copy(source, tmp):
            tmp.write_bytes(source.read_bytes()[:4096])   # half-written when the disk fills up / Ctrl+C arrives
            raise exc
        return copy

    def assert_as_before(self, before):
        self.assertEqual(self.state_files(), before)    # no temp copy left either
        self.assertEqual(self.aside_dirs(), [])
        self.assert_backup_intact()

    def test_disk_full_during_the_copy(self):
        before = self.state_files()
        enospc = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(backup, "_copy_into", side_effect=self.partial_copy(enospc)):
            with self.assertRaises(backup.RestoreError) as cm:
                backup.restore(DAY)
        self.assertIs(cm.exception.__cause__, enospc)
        msg = str(cm.exception)
        self.assertIn("Nothing was moved", msg)
        self.assertIn("disk is full", msg)
        self.assertIn("restore 2026-11-02", msg)
        self.assert_as_before(before)
        self.assert_restored(backup.restore(DAY))  # and once there is room, it works

    def test_interrupt_during_the_copy(self):
        before = self.state_files()
        err = io.StringIO()
        with mock.patch.object(backup, "_copy_into", side_effect=self.partial_copy(KeyboardInterrupt())), \
                mock.patch("sys.stderr", err):
            with self.assertRaises(KeyboardInterrupt):
                backup.restore(DAY)
        self.assertIn("Nothing was moved", err.getvalue())
        self.assert_as_before(before)

    def test_copy_that_does_not_match_the_backup_is_not_installed(self):
        before = self.state_files()
        real = backup._copy_into
        short_copy = lambda source, tmp: (real(source, tmp), self._drop_rows(tmp))  # noqa: E731
        with mock.patch.object(backup, "_copy_into", side_effect=short_copy):
            with self.assertRaises(backup.RestoreError) as cm:
                backup.restore(DAY)
        self.assertIn("row counts differ", str(cm.exception))
        self.assert_as_before(before)

    @staticmethod
    def _drop_rows(tmp):
        with contextlib.closing(sqlite3.connect(tmp)) as c:
            c.execute("DELETE FROM ledger_txn")
            c.commit()

    def failing_move(self, when, exc, also=None):
        """_move raising `exc` on the first call for which when(src, dst) holds (also() runs just before)."""
        real = backup._move

        def move(src, dst):
            if when(src, dst):
                if also:
                    also()
                raise exc
            real(src, dst)
        return move

    def test_interrupt_while_setting_aside_puts_everything_back(self):
        before = self.state_files()
        err = io.StringIO()
        when = lambda src, dst: src.name == DB and dst.parent.name.startswith("pre-restore-")  # noqa: E731
        with mock.patch.object(backup, "_move", side_effect=self.failing_move(when, KeyboardInterrupt())), \
                mock.patch("sys.stderr", err):
            with self.assertRaises(KeyboardInterrupt):
                backup.restore(DAY)  # -wal and -shm were already aside when the main file's move was interrupted
        self.assertIn("moved back", err.getvalue())
        self.assert_as_before(before)

    def move_then_raise(self, when, exc, rollback_fails=None):
        """The real rename runs, then `exc` is raised as a Ctrl+C landing right after os.replace returns would be (once,
        for the first call where when(src, dst) holds); rollback_fails(src, dst) makes that move-back fail instead."""
        real, fired = backup._move, []

        def move(src, dst):
            if rollback_fails and rollback_fails(src, dst):
                raise PermissionError(13, "being used by another process")
            real(src, dst)
            if not fired and when(src, dst):
                fired.append(src)
                raise exc
        return move

    def test_interrupt_right_after_a_set_aside_rename_puts_everything_back(self):
        """The rename that the interrupt follows is not lost: neither the main file nor its -wal stays in pre-restore-*
        while the report says the state is as before (the main file away would let SQLite drop the orphaned -wal)."""
        for moved_name in (DB, DB + "-wal"):
            with self.subTest(moved_name):
                before = self.state_files()
                err = io.StringIO()
                def when(src, dst, n=moved_name):
                    return src.name == n and dst.parent.name.startswith("pre-restore-")
                with mock.patch.object(backup, "_move", side_effect=self.move_then_raise(when, KeyboardInterrupt())), \
                        mock.patch("sys.stderr", err):
                    with self.assertRaises(KeyboardInterrupt):
                        backup.restore(DAY)
                self.assertIn("moved back", err.getvalue())
                self.assertNotIn("Nothing was moved", err.getvalue())
                self.assert_as_before(before)

    def test_interrupt_right_after_the_swap_reports_a_completed_restore(self):
        before = self.state_files()
        err = io.StringIO()
        when = lambda src, dst: src.name.startswith(".restore-")  # noqa: E731
        with mock.patch.object(backup, "_move", side_effect=self.move_then_raise(when, KeyboardInterrupt())), \
                mock.patch("sys.stderr", err):
            with self.assertRaises(KeyboardInterrupt):
                backup.restore(DAY)
        target = self.state / DB
        self.assertEqual((quick_check(target), counts(target)), ("ok", self.expected))
        (aside,) = self.aside_dirs()
        self.assertEqual({p.name: p.read_bytes() for p in aside.iterdir()}, before)   # nothing moved over the restore
        msg = err.getvalue()
        self.assertIn("completed", msg)
        self.assertIn(str(aside), msg)
        self.assertNotIn("did not complete", msg)
        self.assertEqual(set(self.state_files()), {DB})
        self.assert_backup_intact()

    def test_rollback_cut_short_names_every_file_left_aside(self):
        """Interrupted after the main file's rename, and the -wal cannot be moved back: the main file is back without
        its -wal, so the report must name the -wal in pre-restore-* and say not to start PersonalBB before step 2."""
        before = self.state_files()
        err = io.StringIO()
        when = lambda src, dst: src.name == DB and dst.parent.name.startswith("pre-restore-")  # noqa: E731
        fails = lambda src, dst: src.name == DB + "-wal" and dst.parent == self.state  # noqa: E731
        with mock.patch.object(backup, "_move",
                               side_effect=self.move_then_raise(when, KeyboardInterrupt(), rollback_fails=fails)), \
                mock.patch("sys.stderr", err):
            with self.assertRaises(KeyboardInterrupt):
                backup.restore(DAY)
        (aside,) = self.aside_dirs()
        left = {p.name: p.read_bytes() for p in aside.iterdir()}
        self.assertIn(DB + "-wal", left)
        self.assertEqual({**self.state_files(), **left}, before)   # every byte still somewhere, nothing doubled
        self.assertFalse(set(left) & set(self.state_files()))
        msg = err.getvalue()
        self.assertEqual(set(left), {DB + "-wal"})
        self.assertIn(f"Your previous files ({DB}-wal) are in {aside}", msg)
        self.assertIn("Already moved back", msg)
        self.assertIn("Do not start PersonalBB", msg)
        self.assertNotIn("Nothing was moved", msg)
        self.assertNotIn("as it was before", msg)
        self.assert_backup_intact()
        for p in aside.iterdir():   # and the steps printed put the set back together
            os.replace(p, self.state / p.name)
        self.assertEqual(self.state_files(), before)

    def test_file_in_use_while_setting_aside(self):
        before = self.state_files()
        busy = PermissionError(13, "The process cannot access the file because it is being used by another process")
        when = lambda src, dst: src.name == DB + "-wal"  # noqa: E731
        with mock.patch.object(backup, "_move", side_effect=self.failing_move(when, busy)):
            with self.assertRaises(backup.RestoreError) as cm:
                backup.restore(DAY)
        self.assertIn("close PersonalBB", str(cm.exception))
        self.assert_as_before(before)

    def test_failed_swap_puts_the_previous_files_back(self):
        before = self.state_files()
        enospc = OSError(errno.ENOSPC, "No space left on device")
        when = lambda src, dst: src.name.startswith(".restore-")  # noqa: E731
        with mock.patch.object(backup, "_move", side_effect=self.failing_move(when, enospc)):
            with self.assertRaises(backup.RestoreError) as cm:
                backup.restore(DAY)
        self.assertIn("moved back", str(cm.exception))
        self.assert_as_before(before)

    def test_failed_swap_with_a_new_file_in_place_leaves_the_previous_files_aside(self):
        """A worker restarted meanwhile creates an empty database where the old one was: nothing is moved over it."""
        before = self.state_files()
        newcomer = lambda: (self.state / DB).write_bytes(b"")  # noqa: E731
        when = lambda src, dst: src.name.startswith(".restore-")  # noqa: E731
        busy = PermissionError(13, "being used by another process")
        with mock.patch.object(backup, "_move", side_effect=self.failing_move(when, busy, also=newcomer)):
            with self.assertRaises(backup.RestoreError) as cm:
                backup.restore(DAY)
        (aside,) = self.aside_dirs()
        self.assertEqual({p.name: p.read_bytes() for p in aside.iterdir()}, before)
        msg = str(cm.exception)
        self.assertIn(str(aside), msg)
        self.assertIn("move every file from", msg)
        self.assertEqual(self.state_files(), {DB: b""})   # the newcomer is left alone; no temp copy
        self.assert_backup_intact()

    def test_command_line_prints_the_recovery_steps(self):
        before = self.state_files()
        err = io.StringIO()
        enospc = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(backup, "_copy_into", side_effect=self.partial_copy(enospc)), \
                mock.patch("sys.stderr", err), mock.patch("sys.stdout"):
            self.assertEqual(backup.main(["restore", "2026-11-02"]), 1)
        self.assertIn("Nothing was moved", err.getvalue())
        self.assertIn("docs/recovery.md", err.getvalue())
        self.assert_as_before(before)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertEqual(backup.main(["restore", "2026-11-02"]), 0)
        self.assertIn("moved to", out.getvalue())
        with mock.patch("sys.stderr", io.StringIO()) as err2:
            self.assertEqual(backup.main(["restore", "2026-10-01"]), 1)   # no such set
        self.assertIn("no backup", err2.getvalue())

    def test_leftover_temp_copy_is_never_taken_for_a_database_and_is_cleared(self):
        leftover = self.state / ".restore-personalbb.sqlite-1-2.tmp"
        shutil.copyfile(self.source, leftover)
        self.assertNotIn(leftover, backup.databases())
        self.assert_restored(backup.restore(DAY))
        self.assertFalse(leftover.exists())


class WorkerProbeTest(unittest.TestCase):
    """worker_running() itself, on ports and lock files of its own (never 18100 / 1420)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=_TMP))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        lock = mock.patch.object(backup, "_shell_lock_path", return_value=self.dir / "personalbb-worker-x.lock")
        lock.start()
        self.addCleanup(lock.stop)

    def listener(self):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
        except OSError as e:
            s.close()
            self.skipTest(f"loopback sockets unavailable here: {e}")
        self.addCleanup(s.close)
        return s

    def test_listener_on_the_port_counts_as_a_running_worker(self):
        s = self.listener()
        port = s.getsockname()[1]
        with mock.patch.object(config, "HOST", "127.0.0.1"), mock.patch.object(config, "PORT", port):
            self.assertIn(f"127.0.0.1:{port}", backup.worker_running())
            s.close()
            self.assertIsNone(backup.worker_running())

    def test_a_probe_that_cannot_run_counts_as_a_running_worker(self):
        blocked = PermissionError(10013, "An attempt was made to access a socket in a way forbidden")
        with mock.patch.object(backup.socket, "create_connection", side_effect=blocked):
            self.assertIn("could not check", backup.worker_running())
        with mock.patch.object(backup.socket, "create_connection", side_effect=ConnectionRefusedError()):
            self.assertIsNone(backup.worker_running())

    @unittest.skipUnless(os.name == "nt", "the shell's share-exclusive lock is a Windows mechanism")
    def test_lock_held_by_the_desktop_shell_counts_as_a_running_worker(self):
        import ctypes
        from ctypes import wintypes
        with socket.socket() as s:   # a port nothing listens on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        path = backup._shell_lock_path()
        # What main.rs try_lock() does: create + write, share mode 0.
        handle = k32.CreateFileW(str(path), 0x40000000, 0, None, 4, 0x80, None)
        self.assertNotEqual(handle, wintypes.HANDLE(-1).value)
        with mock.patch.object(config, "HOST", "127.0.0.1"), mock.patch.object(config, "PORT", port):
            try:
                self.assertIn("holds", backup.worker_running() or "")
            finally:
                k32.CloseHandle(handle)
            self.assertIsNone(backup.worker_running())   # the lock file alone (shell gone) is not a worker


if __name__ == "__main__":
    unittest.main()
