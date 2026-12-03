# Personal data in the account: backup and sync

User request of 2026-11-23: protect the data against the loss of the computer, and use PersonalBB on several
computers (Windows and, later, macOS) — **one at a time**. Decision recorded in `docs/account-vault-sync.md` §4
(option 3, in this simpler one-at-a-time form). Code: `sidecar/src/personalbb_worker/cloudsync.py`,
`apps/desktop/src/cloud.ts`, server `supabase/migrations/20261123180000_pbb_data_sync.sql`.

## What travels and what does not

Only what the user wrote. Every table of the state database is classified (`test_cloudsync` fails on an unclassified
personal or private table; public-data tables always stay local):

| Travels (`cloudsync.SYNC_TABLES`, `KV_KEYS`, `FILE_DIRS`) | Stays on each computer (`LOCAL_TABLES`, plus every public table) |
|---|---|
| ledger, theses + reviews, decisions, DCF / PLAN cases, CIX definitions, chart drawings, paper orders, ALRT watch list + log, SALT rules + triggers, W formula columns, AIR / HIVG watch lists, NEWS source switches, SNAP snapshots, routines, ASK conversations, memory, spending, panels (+ versions), reports, debates, inbox, schedules, RMS research (documents, versions, comments, attachments, fields, KPI log, saved searches) and its attachment files (manifest `bins`, see below); kv `geqs:saved`, `hermes:settings`, `ai:watch`; `STATE_DIR/algos/*.py` | market data and caches (rebuilt), search indexes (`rms_fts` is rebuilt from `rms_doc` by `rms.ensure_index`), aircraft tracks and B3 IV captured by this computer, run logs, traces, budget reservations, ASK workflows (they already travel with the account settings, `pbb.askwf`) |

UI preferences, workspaces and W lists keep travelling through the settings sync (`settingsync.py`), and API keys
through the vault. A new table that holds what the user writes goes into `SYNC_TABLES` in the same change.

## How it works

- **Snapshot.** Each synced table is cut into pages (rowid or primary-key order; ≤ 1000 rows or ≈ 192 KB of JSON).
  A page's id is `HMAC(data key, content)`, so an unchanged page keeps its id and is uploaded once; the server can
  neither compute nor confirm ids. A **version** is an encrypted manifest: tables, columns, DDL, page ids, kv and files.
- **Attachment files** (`bins`, since 2026-12-03). The files under `STATE_DIR/rms/files/<sha256>` that an `rms_attachment` row names travel as 2 MB pages (`BIN_CHUNK`) encrypted like the table pages, newest attachment first, at most 64 MB per version (`BIN_BUDGET`; skipped files keep their row and extracted text and are counted in `bins_skipped`). On apply a file is written only when missing and its bytes match its sha256; none is ever deleted. The plain local copy in `backups/cloud/` holds the tables, not the files.
- **Encryption.** Same construction as the vault (HMAC-SHA256 keystream + HMAC-SHA256 tag over version, label, nonce
  and ciphertext), standard library only, under subkeys of a random 32-byte **data key**. Pages are zlib-compressed
  first. On download every page is checked twice: its tag, then its id recomputed from the content.
- **The data key** is made once per account and kept (1) on each computer (Credential Manager / Keychain,
  `CLOUD_DATA_KEY`), (2) in the account vault as the hidden item `VAULT_DATA_KEY` (encrypted with the vault key, so a
  password change re-encrypts it in the same server call, `vault.rekey`), (3) optionally under a **recovery code**
  (25 characters, shown once; scrypt). The server stores a tag of the key (`key_check`): a computer with another key
  stops instead of mixing data. Guarantee as for the vault (`docs/vault-crypto-review.md`, F1): protected against a
  copy of the database, not against the accounts server, which sees the password at sign-in.
- **Sync, one computer at a time.** The account has a *head* version; this computer remembers the version its data
  was last equal to (*base*) and a digest of its data then. Every minute (first check 3 s after start):

  | account head | this computer | action |
  |---|---|---|
  | none | — | first upload |
  | = base | unchanged | nothing |
  | = base | changed | upload a new version once the data stopped changing for a minute (or after 5 min) |
  | moved | unchanged | apply the account's version here (the UI shows "updated from another computer — reload") |
  | moved | changed | **conflict**: nothing applied or uploaded until the user chooses in SOURCES |
  | exists, this computer never synced | empty | apply |
  | exists, this computer never synced | has data | conflict ("first") |

  A commit names the head it was based on; the server refuses it (`conflict`) if the head moved meanwhile.
- **Nothing is lost.** Choosing "use the account's data" first stores this computer's data as a *side* version
  (kept 30 days) and as a plain copy in `STATE_DIR/backups/cloud/` (newest 10). "Keep this computer's" makes it the
  new head; the previous head stays a version. Restoring an older version keeps the current data as a side version
  and makes the old one the head on every computer. The local daily backups (`backup.py`) are unchanged.
- **Retention** (server, after each commit): the head; the 5 newest; the newest of each of the last 14 days and of
  each of the last 6 months; side versions for 30 days; then the oldest versions go while the account is above
  150 MB. Uploads are refused above 200 MB. Blocks no version uses are deleted after one day.
- **Compatibility.** A version written by a newer PersonalBB (a synced table or column this one does not know) is
  refused with "update this computer" — never applied partly, so it cannot be dropped at the next upload. A synced
  table this computer has not created yet is created from the version's own DDL.

## Turning it on, and the guards

- Off until the user turns it on per computer (SOURCES → "Dados na nuvem" → Ativar), and only while signed in with
  the vault unlocked.
- The database file is bound to the first account that turns it on (`kv cloud:owner`); another account signed in on
  the same Windows user cannot upload this one's ledger without an explicit "bind to this account".
- Dev / test workers (`PERSONALBB_PROFILE=dev|test`) refuse the real accounts project: they use the fake server
  (`scripts/fake-auth-server.py`, which implements every `pbb_data_*` function). The poller never starts in the unit
  test profile.
- "Apagar da conta" (typed confirmation `APAGAR`) deletes every version, block, the key tag and the vault copy of the
  key; the data on this computer is untouched.

## Routes

`GET /api/cloud/status` (ASK class: never) — on/off and why, head, base, conflict, errors, versions, quota; never a
key or data. `POST /api/cloud/enable {force_owner?}`, `disable`, `sync`, `backup {label?}`,
`resolve {keep: "local"|"remote"}`, `restore {gen}`, `recovery` (returns the code once), `recovery/remove`,
`recover {code}`, `purge {confirm: "APAGAR"}`. Refusals answer `{ok: false, code, error}` with the status.

## Server functions (`pbb_data_*`, publishable key only)

`state`, `init(key_check)`, `missing(ids)`, `put(blobs)` (≤ 64 / 8 MB per call), `commit(expected, kind, manifest,
refs, bytes, label)`, `get(gen)`, `blobs(ids)` (≤ 64), `set_recovery`, `recovery`, `purge`. Tables `pbb.data_meta`,
`data_blob`, `data_version`, `data_ref`: RLS on, no policies, reached only through the definer functions.

## Not done / open

- The migration is **not applied** to the Supabase project yet (needs the user's go-ahead).
- `supabase/tests/test_auth_sql.py::DataSync` needs PostgreSQL (CI); not run on this PC.
- Not seen in a running app yet (only unit tests, `tsc`, UI unit tests).
- No per-row merge: with one computer at a time, a conflict is resolved by choosing a side (the other is kept).
