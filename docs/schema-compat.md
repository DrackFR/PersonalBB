# State database: schema catalogue and compatibility

How the worker knows whether it may write `personalbb.sqlite`, and what it does before and while it changes the
schema. Code: `sidecar/src/personalbb_worker/schema.py` (catalogue, rules), `store.py` (check, migrations,
read-only mode), `backup.py` (`pre_migration`). Tests: `sidecar/tests/test_schema_catalogue.py`,
`test_schema_compat.py`, `test_store_migrations.py`. Audit finding A06, plan row C11.

## The problem

The schema is not created in one place. `store.SCHEMA` and the ordered `store.MIGRATIONS` hold the central tables;
some forty modules create their own tables, indexes, triggers and columns on first use (`CREATE … IF NOT EXISTS`,
`ALTER TABLE … ADD COLUMN`). `PRAGMA user_version` counts only the central steps, and before this change a worker that
found a newer `user_version` printed a warning and kept writing. An older worker (the installed app after a newer dev
build ran on the same state, or after a rollback) could therefore write into a schema it does not understand.

## What a database records

| Where | What | Written by |
|---|---|---|
| `PRAGMA user_version` | number of central `MIGRATIONS` steps applied (unchanged meaning, so workers from before this change still read it) | each step, in the step's own transaction |
| `PRAGMA application_id` | `0x50424231` ("PBB1"): the file is a PersonalBB state database | the first writable open by a worker with this change |
| table `schema_capability` (`name`, `version`, `min_writer`, `updated_at`) | one row per module capability (`schema.CAPABILITIES`: the highest `since` among the module's catalogued objects) plus `schema`, the format of these rows | every writable open, only when a value goes up |

Values are only ever raised (`max`): an older but compatible worker keeps what a newer one recorded. The table is
classified `never` for the assistant (ai_exposure) and is part of every backup, so a restored backup carries the record
of the workers that wrote it.

## The catalogue

`schema.CATALOGUE` lists every object with its kind (`table`, `virtual`, `shadow`, `index`, `trigger`, `column`, `temp`,
`transient`, `memory`), the module that creates it, the table it belongs to, and `since` (the owner's capability
version that introduced it). `test_schema_catalogue` fails when:

- a `CREATE TABLE / VIRTUAL TABLE / INDEX / TRIGGER / VIEW` or `NamedCases("…")` in the worker's source is not
  catalogued under the module that runs it (or with the wrong kind or table);
- an `ALTER TABLE` appears that is not catalogued (`ADD COLUMN` → a `column` entry `table.column`; `RENAME TO` →
  a `transient` entry); any other `ALTER` shape fails until it gets a kind of its own;
- a DDL statement names its object through an f-string placeholder outside `schema.DYNAMIC_DDL`;
- an entry is stale (its name no longer appears in its module);
- a fresh database built by importing every module and running its schema has an object the catalogue does not know,
  misses a catalogued one, or lacks a catalogued column;
- the catalogue's tables and `ai_exposure.TABLES` disagree, or `backup.DERIVED_TABLES` / `EXPECTED_TABLES` name an
  uncatalogued table.

The catalogue is fed without touching the modules: it is a central registry in `schema.py` that `store.py` consults,
and the tests read the modules' DDL from the source and from a fresh database.

### Changing a schema

| Change | What to do |
|---|---|
| New table, index or trigger in a module | Add it to `CATALOGUE` (owner = the module) and to `ai_exposure.TABLES`. Additive: older workers simply never touch it. |
| New column (`ALTER TABLE … ADD COLUMN`) | Add `"table.column": Obj("column", owner, table, since=N)` with N = the owner's current version + 1. This raises the owner's capability; older workers keep writing (a nullable new column is additive). |
| Change older code would get wrong (re-key, a column whose meaning changes, rows older code must not write) | As above, and set `MIN_WRITER[owner] = N`: workers whose version of that owner is below N open the database read-only. |
| Central change in `store.py` | Append a step to `MIGRATIONS` (never edit a shipped step). Any `user_version` above an older worker's `len(MIGRATIONS)` makes that worker read-only. |

Evolve by modules: no monolithic migration. A module that later wants versioned, backed-up, transactional steps of
its own can get a `MIGRATIONS`-like list registered in `schema.py`; today only the central list exists.

## Opening the database (`store._prepare`, once per file and process)

1. **Check, without writing.**
   - `store.damaged_reason(path)` checks the file system alone (no SQLite) — the same check `research.connect()` runs
     before a notebook opens the store. The main file is missing or empty (0 bytes) **and** its `-wal` holds data,
     or the file does not start with the SQLite header, or SQLite reports it malformed (`SQLITE_NOTADB` /
     `SQLITE_CORRUPT`): state **`damaged`**. The file is never opened by SQLite, not even `mode=ro` (that alone deletes the `-wal` of an empty
     main file, CLAUDE.md §1.4), and nothing is created, deleted or changed. Every `store.db()` / `store.connect()`
     raises `store.DatabaseDamaged` (a `SchemaReadOnly`, so the API answers 409 with the message) pointing to
     docs/recovery.md.
   - An empty, missing or all-zero main file next to a rollback `-journal` only: another process is creating the
     file (a journal holds only before-images, nothing of the user's). Undecided: `store.DatabaseNotReady` is raised,
     nothing is opened or cached, and the next use checks again.
   - No file, or an empty one with nothing beside it (or only empty companions): a new database.
   - Otherwise `user_version`, `application_id`, `sqlite_master` and the `schema_capability` rows are read on a
     `mode=ro` connection. Only a hot rollback journal (`SQLITE_READONLY_ROLLBACK` / `_RECOVERY`), which only a writer
     may roll back, falls back to a read-write open, as every worker always did. Any other error (busy, I/O,
     permissions) raises without deciding; `compat_summary()` reports `error` and the next use checks again.
2. **Decide** (`schema.assess`). Read-only when any of these holds, writable otherwise:

   | State | Cause |
   |---|---|
   | `newer` | `user_version` > this worker's `len(MIGRATIONS)`, or a row's `min_writer` > this worker's version of that capability (0 for a module this worker does not have) |
   | `foreign` | `application_id` is set and is not PersonalBB's |
   | `unreadable` | `schema_capability` cannot be read (a table in another format, values that are not integers) |
   | `damaged` | see step 1 (not opened at all) |
   | `backup_failed` / `migration_failed` | see steps 4–5 |

   A capability newer than this worker's but with `min_writer` within reach (an additive change) only shows up in
   `newer_capabilities`; objects this worker does not catalogue show up in `unknown_objects`.
3. **Check again under the write lock.** The read-write connection re-reads the header and the capability rows inside
   `BEGIN IMMEDIATE` before its first write; if another worker made the file newer meanwhile, it goes read-only and
   writes nothing. Each migration step checks `user_version` again inside its own transaction, and the record is
   written in a transaction that re-runs the whole check.
4. **Back up first** when a step is pending, or when recording this worker would raise a `min_writer` (a non-additive
   module change is about to land). `backup.pre_migration()` takes the same consistent, checked copy as a daily set
   (user data complete, rebuildable public data left out) into `state\backups\pre-migration-<UTC time>\personalbb.sqlite`
   plus `pre-migration.json` (source, `user_version`, SHA-256 of the copy's content). It is written into a `.tmp-` folder
   and renamed when complete; such folders are never pruned by retention and never deleted by the worker. When the
   newest folder already holds exactly the same content (a step that fails start after start), the new copy is
   dropped and that folder is reused, so failed starts do not pile up copies. If the backup fails, nothing is migrated
   and the database opens read-only (`backup_failed`).
5. **Migrate**, each step in **one transaction together with its `user_version` bump** (`BEGIN IMMEDIATE` … `COMMIT`).
   The step gets a connection that offers only `execute`, `executemany`, `executescript` (statement by statement inside
   the transaction), a no-op `commit()` and `with`: no `cursor()`, no forwarding to the real connection. A
   `BEGIN` / `COMMIT` / `END` / `ROLLBACK` statement is refused, and the transaction must still be open after every
   statement and before the bump. An exception, Ctrl+C or a killed process therefore leaves the database exactly at the
   previous version, never half-migrated. A failing step is rolled back and the database opens read-only
   (`migration_failed`) for this process; the next start tries again. Ctrl+C propagates.
6. **Set up** in one `BEGIN IMMEDIATE` that starts with the re-check: the `SCHEMA` statements (one by one), then the
   record (`application_id`, `schema_capability`, written only when something changes). If the re-check finds the
   file newer, nothing is created, not even an empty table. `PRAGMA journal_mode=WAL` runs after that transaction
   (it cannot run inside one).

`SQLITE_BUSY` / `SQLITE_LOCKED` anywhere in steps 3–6 (or while backing up) is undecided, never a lasting state: the
transaction is rolled back, the error is raised, `compat_summary()` reports `error`, and the next use tries again.

Never migrated down: a newer database is never touched, whatever its version.

## Read-only mode (decision: read-only, not refuse)

A worker that must not write still opens the database, so the user can see their ledger, theses, cases and charts.
Refusing to open would lock them out of their own data and make the window restart the worker in a loop. (A `damaged`
file is the exception: it is not opened at all.) Every connection from `store.db()` and `store.connect()` is then
`mode=ro` with `PRAGMA query_only = ON`: SQLite itself refuses every write. The worker raises `store.SchemaReadOnly`, a
subclass of `sqlite3.OperationalError` so existing `except` clauses still work. Its message is the user-facing text
(pt-BR) saying why and what to do: update PersonalBB, or restore the newest `pre-migration-…` copy that this worker
can open (one whose `user_version` is not above this worker's `len(MIGRATIONS)`; the folder is named in the message).
Reads, and module `CREATE … IF NOT EXISTS` on tables that already exist, keep working; creating a missing module
table fails with the same error. Nothing restarts or loops: the worker boots, and a poller that tries to write logs
the error. GET routes that cache what they read also fail while read-only.
This includes the contracted routes (prices, fin, series…) when the answer has to be fetched: they answer HTTP 409
until the cache already holds the data. Contracts and manifests themselves never write.

`store.compat()` returns the whole state for diagnostics: `writable`, `state`, `message`, `reasons`, `database`
(user_version, application_id, capabilities), `worker` (what this worker knows), `newer_capabilities`,
`unknown_objects`, `migrated`, `pre_migration_backup`, `pre_migration_backups`, `error`. `store.writable()` is the
boolean. `store.compat_summary()` returns `writable`, `state` and `message` (`state = "pending"` before the first open,
`"error"` plus `error` while a check fails undecided). It never opens the file nor waits for a migration in progress:
it is the one `/api/health` uses, since the shell probes it every few seconds; `/api/status` carries `compat()`, and a
refused write answers HTTP 409. `GET /api/backup` lists the `pre_migration` folders. The worker log gets one line:
`store: …\personalbb.sqlite opened READ-ONLY (newer): central schema v2 is newer than this worker's v1`.

Read-only connections use `store.ro_uri(path)`, which also handles a state folder on a UNC share
(`\\server\share\…` → `file:////server/share/…`; `file://server/…` would name a host, which SQLite refuses).
`backup._open_ro`, QL (`ql._db_uri`) and the notebooks' `research.connect()` do the same. The daily and pre-migration
backups read the live database through it, so a backup
never checkpoints or deletes a `-wal` (of a newer worker, or of one that was killed).

### Limits

- **Workers built before this change do not check anything.** They still warn and write into a newer database. The
  protection starts with the first release that includes it; the pre-migration backup is what covers the older ones.
- cachegc's runs and net's side writers open their connections with `store.connect(...)`, so they follow the same
  read-only decision. Code that calls `sqlite3.connect(store._DB_PATH)` itself would not: use `store.connect`.
- A migration step that deliberately reaches the real connection behind its proxy (`conn._conn`) and commits is
  caught before the version bump, but what it committed stays: steps stay idempotent.
- The check runs once per process (plus the rechecks under the write lock). Two worker versions writing at the same
  time on the same state is not a supported setup (the desktop shell's lock keeps one worker per port).

## Modules with a database of their own

DDL for a SQLite file other than `personalbb.sqlite` (for example thirteenf's 13F build database) is not part of the
state schema. Its module declares it with one line, and the catalogue tests then neither require its DDL in
`CATALOGUE` nor run it against the state database in the fresh-database probe:

```python
OWN_DATABASE = "sec13f/thirteenf.sqlite"  # schema.py: DDL here is for that file, not personalbb.sqlite
```

Until the module has that line it can be listed in `schema.OWN_DATABASES` (thirteenf is, today).

## Scenarios (all on synthetic databases, `test_schema_compat.py`)

| Scenario | Result |
|---|---|
| New file, or empty file with no companion holding data | current schema, `user_version` = `len(MIGRATIONS)`, `application_id` and record written, no backup |
| Empty or missing main file next to a `-wal` with data; a file that is not SQLite (all-zero header without a journal included); a malformed file | `damaged`: never opened; every file byte-for-byte unchanged (the `-wal` included), nothing created; `DatabaseDamaged` (409) naming docs/recovery.md; a notebook (`research.connect`) refuses it too, leaving the `-wal` intact |
| Empty, missing or all-zero main file next to a rollback `-journal` only (being created) | undecided: `DatabaseNotReady`, nothing opened or cached; the next use decides |
| `SQLITE_BUSY` / `SQLITE_LOCKED` during a step, the backup or the set-up | rolled back, raised, health `error`; the retry migrates (reusing the pre-migration copy) |
| Older database (v0 with the old `fundamental_fact` key; each version of a three-step chain) | backup in `pre-migration-…`, only the pending steps run, user rows (ledger, DCF case, thesis, settings) identical row for row; the backup holds them and is the database as it was |
| Exception / Ctrl+C inside a step; worker killed inside a step or between two steps; a step that runs `COMMIT`, `END`, `BEGIN`, `ROLLBACK` or asks for a cursor | database at the previous version, `sqlite_master` and every row identical, `quick_check` ok; the next start migrates |
| A step that keeps failing | one pre-migration copy, reused start after start; a new one only once the data changed |
| Recording a raised `min_writer` | a pre-migration copy first (not for a new database, nor once recorded) |
| Backup before migration fails | nothing migrated, no partial folder left, read-only `backup_failed` |
| Newer `user_version`, newer non-additive capability, unknown module with `min_writer`, foreign `application_id`, unreadable or differently shaped record, newer database with a live `-wal` | read-only; writes raise `SchemaReadOnly`; the file is byte-for-byte unchanged; no backup, no migration, record untouched |
| File made newer by another worker between the check and the read-write open, or before the set-up | read-only, nothing written (no `application_id`, no table created, journal mode unchanged) |
| Busy / I/O error while checking | no read-write fallback, health `error`, checked again on the next use; a hot journal is rolled back by a read-write open as before |
| Daily backup of a newer WAL database with a live `-wal` | the copy has the `-wal` rows; the main file and its `-wal` are byte-for-byte unchanged |
| Newer additive capability | writable; the newer values stay in the record |
| Module tables absent / present / unknown | created on demand / kept / listed in `unknown_objects` |
| State folder on a UNC path | read-only opens work (`file:////server/share/…`) |

Run them: `$env:PYTHONPATH = "sidecar\src"; python -m unittest discover -s sidecar/tests -t sidecar/tests -p "test_schema*.py"`.
