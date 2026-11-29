# Recovering the state database

The single runbook for putting a backup of the user's state back: `personalbb.sqlite` (ledger, theses, decisions,
drawings, DCF cases, paper orders, alerts, SALT rules, ASK conversations…). Code: `sidecar/src/personalbb_worker/backup.py`;
tests: `sidecar/tests/test_backup_restore.py` and `test_backup.py`.

> **Claude sessions and sub-agents:** the real folder `%LOCALAPPDATA%\PersonalBB\state` is read-only for you
> (repo/CLAUDE.md §1). Run a restore there only when the user asks for it in the conversation, after telling them
> what will be moved where. Everything below can be rehearsed on a throwaway state with `scripts/pbb_sandbox.py`.

## Where things are

| What | Path (installed app) |
|---|---|
| State folder (`STATE_DIR`) | `%LOCALAPPDATA%\PersonalBB\state` (or `PERSONALBB_STATE_DIR`) |
| Live database | `STATE_DIR\personalbb.sqlite`, plus `-wal` / `-shm` while (or after) a worker runs |
| Daily backup sets | `STATE_DIR\backups\YYYY-MM-DD\personalbb.sqlite` — one self-contained file per database, taken with SQLite's online backup API; the newest set of each of the last 14 days and of each of the last 8 ISO weeks is kept |
| Files a restore set aside | `STATE_DIR\backups\pre-restore-YYYYMMDDTHHMMSSZ\` (UTC time) — never pruned by retention |

A backup leaves out what the worker rebuilds from public data (CVM statements, point-in-time shares and fund files,
the search index, cache rows of `kv`). After a restore those come back on demand; nothing needs to be done.

**Never delete `personalbb.sqlite-wal` or `-shm` by hand**, and never run `VACUUM` or "repair" tools on a file you
may want back: the `-wal` can hold the newest writes. Move files, don't delete them.

## Restore a backup

1. **Close PersonalBB** — every window. The window supervises the worker and restarts it when it stops, so stopping
   only the worker is not enough. Check nothing listens on the worker port:
   ```powershell
   Get-NetTCPConnection -LocalPort 18100 -State Listen -ErrorAction SilentlyContinue   # must print nothing
   ```
2. **Pick a set**: the folders in `STATE_DIR\backups\` named `YYYY-MM-DD` (or `GET /api/backup` while the app runs).
   Take the newest one from before the problem appeared.
3. **Run the restore** (replace the date):
   ```powershell
   # installed app: the Python bundled with it
   & "<PersonalBB install folder>\python\python.exe" -m personalbb_worker.backup restore 2026-11-08
   # source checkout (only for the user's own state, never from a Claude session without the user's go-ahead)
   $env:PYTHONPATH = "sidecar\src"; python -m personalbb_worker.backup restore 2026-11-08
   ```
   Another database of the set is restored by naming it: `… restore 2026-11-08 notes.db`.
4. On success it prints `restored …\personalbb.sqlite from …; previous files (…) moved to …\pre-restore-…`. Open
   PersonalBB; the worker applies its schema migrations to the restored file and switches it back to WAL mode.

Exit codes: `0` restored, `1` refused or failed (the message says what was left where), `2` wrong arguments.

### What the command does

1. **Refuses while a worker may be running**: something accepts connections on `PERSONALBB_HOST:PERSONALBB_PORT`
   (`127.0.0.1:18100` for the installed app), or the desktop window holds its worker lock
   (`%TEMP%\personalbb-worker-<port>.lock`). The worker writes no pid/lock file into `STATE_DIR`, so the port is the
   signal; any program on that port counts, and so does a probe that cannot run (sockets blocked). To restore a dev state whose worker uses another port, set
   `PERSONALBB_PORT` (and `PERSONALBB_STATE_DIR`) to that worker's values. Checked again right before step 4.
2. **Validates the backup before touching anything**: SQLite header, opened read-only, `PRAGMA quick_check` = `ok`,
   the expected tables present (`ledger_txn`, `kv` for `personalbb.sqlite`). A damaged set is refused: pick another
   day.
3. **Copies the backup** into a temp file in `STATE_DIR` (`.restore-personalbb.sqlite-<pid>-<n>.tmp`) with SQLite's
   backup API, checks the copy again (quick_check, same row count in every table) and flushes it to disk (fsync).
4. **Sets the current files aside without reading them**: `personalbb.sqlite-journal`, `-wal`, `-shm`, then
   `personalbb.sqlite` are *moved* (a rename on the same volume) into `backups\pre-restore-<UTC time>\`. Whatever their
   state — healthy, malformed, empty, or missing — they are not opened, copied, vacuumed or deleted. A stale `-wal` can
   therefore never be replayed over the restored data.
5. **Renames the checked copy into place** (atomic).

### The three target cases

| Current `personalbb.sqlite` | Result |
|---|---|
| Healthy (with or without `-wal`/`-shm` left by a killed worker) | Main file and every companion moved, byte for byte, to `pre-restore-…\`; backup in place. |
| Corrupt / malformed ("file is not a database", "database disk image is malformed") | Same as healthy: the file is never read, so corruption does not stop the restore. |
| Missing or empty (0 bytes) | Missing: nothing to move, no `pre-restore-…` folder. Empty: the 0-byte file is moved aside like any other. |

### When it fails

The backup set is never modified. What happens to the current files depends on the step:

| Failure | State afterwards |
|---|---|
| Worker running, backup missing/damaged/not a backup of that file | Nothing touched. |
| Disk full, Ctrl+C or any error while copying/checking (steps 2–3) | Nothing moved; the partial temp copy is removed. |
| Error or Ctrl+C while setting aside or renaming (steps 4–5) | Files already moved are moved back, so the state is as before — unless a new file appeared in their place meanwhile (e.g. a window restarted the worker and it created an empty database); then they stay in `pre-restore-…\` and nothing is moved over the newcomer. What was moved is read from the disk, so a Ctrl+C landing right after a rename is accounted for. Files are set aside companions first and moved back main file first, so a cut-short move never leaves a `-wal` in `state\` without its main file. If moving back itself fails partway, the message lists which files are back and which are still in `pre-restore-…\`. **Do not start PersonalBB until all of them are together again**: SQLite discards a `-wal` it cannot match to its main file. |
| Ctrl+C landing just after the final rename (step 5) | The restore is complete: the message says so and where the previous files are. To go back, see "Undo a restore". |

In every case the command prints the exact situation and the steps to recover (Ctrl+C prints them before stopping),
for example:

```
restore of personalbb.sqlite from 2026-11-08 did not complete: OSError: [Errno 28] No space left on device (the disk is full: …)
The backup …\backups\2026-11-08\personalbb.sqlite was not changed.
Nothing was moved: …\state\personalbb.sqlite and its -wal/-shm files are as they were.
To try again: close PersonalBB, fix the cause above, then run `python -m personalbb_worker.backup restore 2026-11-08`. …
```

If a temp copy could not be removed it is named in the message; it is only a copy of the backup and can be deleted.
A leftover `.restore-*.tmp` from a killed run is removed by the next restore and is never taken for a database by the
daily backup.

## Restore from the account ("Dados na nuvem")

When cloud data is on (`docs/cloud-sync.md`), the account keeps encrypted versions of what the user wrote (not the
market data, which the worker rebuilds). On a new or rebuilt computer: install, sign in, SOURCES → Dados na nuvem →
Ativar — an empty computer receives the newest version by itself. An older version: SOURCES → the versions table →
Restaurar (the current data is kept as a side version first). If the password was reset by an administrator and no
computer still has the data key, the recovery code is the only way in (SOURCES → Ativar → Recuperar). Every time a
version replaces this computer's data, a plain copy of the replaced data goes to `state\backups\cloud\` first.

## Undo a restore

The previous files are in the `pre-restore-…` folder the success message named. With PersonalBB closed:

```powershell
$state = "$env:LOCALAPPDATA\PersonalBB\state"
$aside = "$state\backups\pre-restore-20261109T153012Z"          # the folder the restore printed
$undo  = New-Item -ItemType Directory "$state\backups\undone-restore-$(Get-Date -Format yyyyMMddTHHmmss)"
# 1. move the restored database (and any companions it has by now) out of the way — moved, not deleted
Get-ChildItem $state -File -Filter "personalbb.sqlite*" | Move-Item -Destination $undo
# 2. move the previous files back
Get-ChildItem $aside -File | Move-Item -Destination $state
```

Open PersonalBB: SQLite replays the previous `-wal` on first open, exactly as if the restore had not happened.
`test_backup_restore.RestoreTargetsTest.test_the_restore_can_be_rolled_back_as_the_runbook_says` rehearses this.

## Inspecting a set-aside file

Never open an original damaged file with SQLite in place: closing a read-write connection to a malformed
`personalbb.sqlite` deletes its `-wal` and `-shm`, and even a read-only (`mode=ro`) connection deletes the `-wal` of a
0-byte main file (both checked on 2026-11-09 with Python 3.12's sqlite3). That is why the restore moves files without
reading them. Copy the whole `pre-restore-…` folder elsewhere first (the `-wal` belongs to the main file and must
travel with it), then open the copy read-only:

```python
import sqlite3; from pathlib import Path
p = Path(r"C:\somewhere\pre-restore-20261109T153012Z\personalbb.sqlite")
conn = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
print(conn.execute("PRAGMA quick_check").fetchone())
```

## Restoring by hand

Only if the command cannot run (e.g. no Python at all). With PersonalBB closed:

1. Create `STATE_DIR\backups\pre-restore-<UTC time>\` and **move** `personalbb.sqlite-journal`, `-wal`, `-shm` and then
   `personalbb.sqlite` into it (those that exist). Do not delete any of them.
2. Copy `STATE_DIR\backups\<date>\personalbb.sqlite` to `STATE_DIR\personalbb.sqlite.new` (a set file is a closed,
   self-contained database: a plain copy is exact), check it — `PRAGMA quick_check` = `ok` on the copy — and rename it
   to `personalbb.sqlite`.
3. Open PersonalBB.

## Going back to before a schema migration

Before a worker changes the schema of `personalbb.sqlite` it copies it into
`STATE_DIR\backups\pre-migration-<UTC time>\personalbb.sqlite` (same contents as a daily set, plus `pre-migration.json`
with the source, its `user_version` and a SHA-256 of the content; never pruned). A worker that finds a database
written by a newer schema opens it **read-only** and says so (docs/schema-compat.md); the usual fix is to update
PersonalBB. To keep using the older version instead, put back the `pre-migration-…` copy that the read-only message
names: the newest one that version can open. Everything written after it (by the newer version) stays only in the
files you set aside. The restore command takes only daily sets (`YYYY-MM-DD`), so do it by hand, with PersonalBB
closed:

1. Create `STATE_DIR\backups\pre-restore-<UTC time>\` and **move** `personalbb.sqlite-journal`, `-wal`, `-shm` and then
   `personalbb.sqlite` into it (those that exist). Do not delete any of them.
2. Copy `STATE_DIR\backups\pre-migration-<UTC time>\personalbb.sqlite` to `STATE_DIR\personalbb.sqlite.new` (it is a
   closed, self-contained file), check the copy (`PRAGMA quick_check` = `ok`, opened `mode=ro`) and rename it to
   `personalbb.sqlite`.
3. Open the older PersonalBB: it opens the copy writable and rebuilds the public data left out of it.

If a migration fails, nothing needs to be restored: each step is one transaction, the database stays at its previous
version, and the worker opens it read-only until the next start retries.

If the worker reports the database as **damaged** (an empty or missing `personalbb.sqlite` next to a `-wal` or
`-journal` that holds data, a file that is not SQLite, or a malformed one), it has not opened it at all, so nothing
was lost by the check. Close PersonalBB and follow "Restore a backup" above; the restore moves those files aside
unread.

## Rehearsing (developers, Claude)

```
python scripts/pbb_sandbox.py path/to/rehearsal.py
```
runs against a throwaway `PersonalBB-Dev` state; build a database there, `backup.run()`, damage it, and
`backup.restore(date)`. The unit tests cover the acceptance cases (healthy / empty / missing / malformed target,
original `-wal`/`-shm` preserved byte for byte, backup validated before the swap, worker running refused, disk full
and Ctrl+C at each step, row counts and quick_check after the restore):

```
$env:PYTHONPATH = "sidecar\src"; python -m unittest discover -s sidecar/tests -t sidecar/tests -p "test_backup*.py"
```
