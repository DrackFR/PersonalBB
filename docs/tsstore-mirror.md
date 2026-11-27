# Remote copy of the time-series store (PL-2)

The local time-series store (PL-1, `DATA_DIR/tsstore`) is the primary copy and the app works fully offline. The
mirror copies its **closed** partitions to the accounts project on Supabase, so the history survives the loss of the
computer and a second computer can fetch it. It is off by default. It runs only when all four hold: the user turned it
on, the user is signed in, the vault is unlocked, and the administrator gave the account a cap.

Code: `sidecar/src/personalbb_worker/tsmirror.py` (worker), `supabase/migrations/20261127120000_pbb_tsmirror.sql`
(+ `supabase/rollback/20261127120000_pbb_tsmirror_down.sql`), `supabase/functions/pbb-tsstore/index.ts` (Edge Function).
Tests: `sidecar/tests/test_tsmirror.py`, `supabase/tests/test_tsmirror_sql.py`, `supabase/functions/pbb-tsstore/index.test.ts`.

**Status (2026-11-27):** written and tested locally. **Nothing is applied to the Supabase project**: no migration, no
bucket, no function. The go-live steps are below; each one is the owner's decision.

## Supabase Pro quotas and prices (read 2026-11-27)

| Item | Included in Pro | Over the quota | Source |
|---|---|---|---|
| Plan | $25/month, with $10/month of compute credits (one Micro instance) | — | <https://supabase.com/pricing> |
| File Storage | 100 GB | $0.0213 per GB-month, billed as GB-hours ($0.00002919 per GB-hour), averaged over the billing period | <https://supabase.com/pricing>, <https://supabase.com/docs/guides/platform/manage-your-usage/storage-size> |
| Database disk | 8 GB per project | $0.125 per GB-month of *provisioned* disk (gp3). The disk autoscales at 90 % full (+50 %, at most 4 resizes per 24 h). At 95 % with no resize left the project goes **read-only**. Autoscaling past 8 GB needs the spend cap off. | <https://supabase.com/docs/guides/platform/manage-your-usage/disk-size>, <https://supabase.com/docs/guides/platform/database-size> |
| Egress | 250 GB uncached + 250 GB cached (separate quotas) | $0.09 per GB uncached, $0.03 per GB cached | <https://supabase.com/pricing>, <https://supabase.com/docs/guides/platform/manage-your-usage/egress> |
| Edge Function invocations | 2 million | $2 per million (billed per whole million) | <https://supabase.com/docs/guides/platform/manage-your-usage/edge-function-invocations> |
| Max file upload | 500 GB (global); a bucket's own limit can only be lower | — | <https://supabase.com/pricing>, <https://supabase.com/docs/guides/storage/uploads/file-limits> |
| Spend cap | On by default in Pro. While it is on, usage of a capped item beyond the quota is **refused** until the next billing cycle; Storage size, disk size, egress and function invocations are capped items. | — | <https://supabase.com/docs/guides/platform/spend-cap> |

Egress counts data "transmitted out of the system to a connected client", Storage downloads included. Uploads are
not named as egress; that follows from the definition, but the page does not say it outright. None of the pages says
whether a GB is 10⁹ or 2³⁰ bytes. The defaults below use 10⁹, the smaller of the two.

## Decision 1: where the data go — Storage objects, plus a small catalogue table

- **Partition files become Storage objects**, byte for byte as written (sealed first for personal datasets). They go
  in one private bucket, `pbb-tsstore`, under a random per-account prefix: `<32 hex>/<object id>`. The object id
  is an HMAC of path and content under the account's mirror key.
- **The catalogue is one small row per object** in `pbb.ts_object`, private schema `pbb`. The row holds size,
  SHA-256 of the stored bytes, state, change sequence and the partition's metadata (≤ 8 KB). It is written and read
  only through the definer functions `pbb_ts_*`.

Why not Postgres rows (bytea)? Three reasons:

- **Price.** The database disk costs about 6 times more per GB than Storage ($0.125 against $0.0213). Only 8 GB is
  included, against 100 GB of Storage.
- **Risk.** That same disk holds the accounts. When it fills, the whole project goes read-only, and sign-in, licence
  checks and the vault stop for everyone.
- **Size on the wire.** Bytes through PostgREST travel as JSON (base64, +33 %). Storage takes plain HTTP bodies.

A manifest object instead of rows was also rejected. It would need its own concurrency control. A row per object
gives per-account isolation, quota accounting under a lock, and an incremental change list (`pbb_ts_list` by `seq`)
for free. At 1 KB per row, 100 GB of 1 MB partitions is about 100 k rows, roughly 0.1 GB of the 8 GB disk.

## Decision 2: authentication — signed URLs from an Edge Function, decided by SQL

The app holds only the publishable key and its own session: username, device hash and token, checked by
`pbb.session_user_id`. Those are not Supabase Auth sessions, so Storage RLS by `auth.uid()` is not available.

Chosen path:

1. The worker reserves room with `pbb_ts_begin`. This is a publishable-key RPC, like every existing `pbb_*`. It
   checks the session, the account's cap, the project's cap and the per-object size limit.
2. It POSTs `{op, username, device, token, ids}` to the Edge Function **`pbb-tsstore`**. The function holds the
   project's secret key (`SUPABASE_SECRET_KEYS`, or the legacy `SUPABASE_SERVICE_ROLE_KEY`), which Supabase injects.
   The key never leaves Supabase.
3. The function asks **`pbb_ts_authorize`** which Storage paths this session may act on. Only `service_role` can run
   that function. It returns the account's own pending reservations for `upload`, its objects still in Storage for
   `download`, and its retired objects past the grace period for `purge`. The client never names a path, only ids.
   An id of another account, an unknown id, or an id in the wrong state is left out.
4. The function signs URLs for exactly those paths. Upload URLs use upsert, so a pending reservation can be sent
   again; stored objects are never signed for upload. For `purge` it deletes those paths instead.
5. The worker PUTs or GETs the bytes directly to Storage. It then calls `pbb_ts_commit`, which marks an object
   stored only when `storage.objects` holds exactly the reserved size at the account's path.

Properties:

- **Publishable key only on the user's computer.** Nothing in the app can list or reach the bucket. The bucket is
  private and has no policy for `anon` or `authenticated`.
- **Isolation lives in SQL.** `pbb_ts_authorize` decides, and the SQL tests check it. The Edge Function only signs
  what that function returned.
- **No service-role key on the computer.**

Rejected options:

- **A per-account Storage credential.** Supabase Storage has none apart from Supabase Auth JWTs, which would mean
  minting JWTs, so a signing secret outside the database.
- **RLS policies on `storage.objects` keyed to a grant row.** Anyone holding the publishable key could list the
  granted names during a grant window.
- **Rows only** (decision 1).

## Decision 3: privacy — sealed contents for personal datasets, opaque names for all

Partition paths and contents show which securities the user follows. That is personal data under `ai_exposure.py`.

- **Datasets the catalogue marks `personal` are sealed on the computer, contents and metadata, before upload.** So
  is any dataset the catalogue does not know (fail closed).
  - Construction: the vault's standard-library one, HMAC-SHA256 counter-mode keystream plus HMAC-SHA256 tag, with
    the object id bound into the tag.
  - The nonce comes from the object id, so a resumed upload produces identical bytes. Identical ciphertexts reveal
    only identical partitions, which the id already reveals.
- **Public datasets are stored as they are.** Their metadata is readable JSON with an HMAC tag under the mirror key,
  so the server can neither swap an object and its hash together nor move metadata to another object. They still
  get opaque object names under the random prefix.
- **The mirror key is 32 random bytes**, separate from the vault key. A password change therefore does not
  re-encrypt gigabytes. It is kept in two places:
  - on each computer, in Credential Manager / Keychain as `TSMIRROR_KEY`;
  - in the account vault as the hidden item `VAULT_TSMIRROR_KEY`. The `VAULT_` prefix means it is never served as
    an API key. It is encrypted with the vault key, and `vault.rekey` already re-encrypts every vault item on a
    password change.

  The server keeps only a tag of the key (`key_check`). A computer with another key stops instead of mixing data.
  The mirror is unreadable without the vault, like the synced settings.

**What still leaks to the server, or to anyone with the project's secret key or its database:**

- per account: the number of objects, their sizes, upload and retirement times (so the collection schedule), and
  which objects are personal and which public;
- that two computers uploaded the same partition (same id);
- the full contents and metadata of **public** datasets (dataset, day, rows, time span), which are public market data
  by definition;
- the account's total usage.

Sizes are not padded.

## Rules

- **Upload is idempotent and resumable.** Object ids and sealed bytes are deterministic. An interrupted or short
  upload leaves the reservation pending, and the next pass begins it again: `pbb_ts_begin` answers `upload`, never
  `conflict`, for the same content. Reservations count against the caps at once, so two computers cannot both take
  the last free bytes; `pbb_ts_begin` locks `pbb.ts_config` while it reserves.
- **Every download is verified.** In order:
  1. SHA-256 of the stored bytes against the catalogue row;
  2. for sealed objects, the tag;
  3. SHA-256 of the partition against its authenticated metadata.

  Any mismatch is rejected and logged, never registered. Restore never overwrites a different closed version of the
  same path on this computer; that case is counted as a conflict.
- **Budget.**
  - Defaults: hard limit = the Pro Storage quota (100 GB = 10¹¹ bytes), soft limit 80 %. Both are configurable
    (`POST /api/tsmirror/settings {hard_bytes, soft_pct}`).
  - The server adds two caps: the account's (`pbb_admin_ts_set_cap`; 0 = off, the default for every account) and
    the project's over all accounts (`pbb.ts_config.project_cap_bytes`, default 10¹¹).
  - Reaching any limit only stops uploading (`hard_limit`, `server_cap`, `quota`). Nothing is ever deleted to make
    room.
- **Deletion is explicit, positive, logged and slow.**
  - The background pass never retires or deletes. It only marks objects `superseded` (metadata) when the local
    catalogue says so.
  - `POST /api/tsmirror/prune` is a dry run unless the body carries `{"confirm": "APAGAR"}`. It retires only objects
    the local catalogue **positively** marks `superseded`, or `dropped` once the user allowed that
    (`prune_dropped`).
  - It is refused when the local store is empty (`local_empty`), or when the candidates exceed 25 % of the remote
    objects (`too_many`).
  - The server allows at most `retire_daily_max` (200) retirements per account per 24 h, and logs each call in
    `pbb.auth_events`.
  - A retired object stays in Storage, downloadable and restorable with `pbb_ts_unretire`, for `retire_grace_days`
    (7). Only then does the Edge Function's `purge` delete it. The row becomes a tombstone (`deleted`, no longer
    counted) only once `storage.objects` no longer lists the object.
  - A local store that suddenly looks empty is reported in the status (`local_empty … restore?`), never propagated.
- **Never in the way.**
  - The pass runs on its own thread every 15 min, one job at a time, at most 512 MiB per pass.
  - It backs off after failures (1, 2, 4… min, up to 6 h), on top of net.py's retries, circuit breaker and download
    slots.
  - It never runs inside a request handler, except `prune`, which is explicit.
  - Nothing starts in fixtures mode or under a dev/test profile, and a dev/test profile refuses the production
    project URL.
- **One account per computer.** The first account to turn the mirror on owns this computer's mirror state. Another
  account signed in on the same Windows user gets `other_account` until it rebinds
  (`POST /api/tsmirror/settings {"rebind": true}`).

## Routes and ASK exposure

- `GET /api/tsmirror/status`, ASK class **never**. It returns on/off and why, budget (hard, soft, used, server cap,
  project room), pending, object counts by state, last sync / restore and their results, errors (path plus
  message), warnings and the last 20 log lines. It never returns a key or partition data.
- `POST /api/tsmirror/settings {enabled?, hard_bytes?, soft_pct?, interval_s?, prune_dropped?, rebind?}`.
- `POST /api/tsmirror/sync` and `POST /api/tsmirror/restore {include_superseded?}` start in the background and
  return at once.
- `POST /api/tsmirror/prune {confirm?}`.
- Local state lives in its own SQLite file, `STATE_DIR/tsmirror.sqlite` (`OWN_DATABASE`; its tables are catalogued as
  `memory` in `schema.CATALOGUE`, outside the state database the assistant can query). It is a per-computer cache of
  the remote list plus the upload outbox. It is not part of the state database, its backups or cloud sync; it can be
  deleted and is rebuilt from the server.
- No UI yet: the routes are ready for a SOURCES → Conta panel.

## Threat model

| Who | Can | Cannot |
|---|---|---|
| Anyone with the app (publishable key, public by design) | call `pbb_ts_*` and the Edge Function | do anything without a valid session token (`28000`); call `pbb_ts_authorize` / `pbb_ts_purged` (`service_role` only); read `pbb.*` or list the bucket |
| A signed-in user of another account | use their own mirror | see, download, overwrite, mark or retire another account's objects: every function scopes by the session's user, and paths come only from SQL (tested) |
| Someone who obtains a signed URL (they are never logged: net.py keeps URLs out of messages) | download that one object for its lifetime (600 s), or upload to that one pending path (Supabase signed upload URLs last 2 h, whatever `upload_ttl_s` says) | anything else. A substituted upload fails `pbb_ts_commit` (wrong size) or the restore checks (hash, tag). Signed URLs cannot be revoked one by one. |
| The server / Supabase / anyone with the secret key or a database copy | read public partitions; see the metadata listed under decision 3; withhold or delete objects (availability) | read sealed partitions or their metadata; forge or swap any object without the restore noticing (hashes, tags, authenticated metadata) |
| A stolen, unlocked computer | read the mirror (key in Credential Manager plus a valid session), like the vault | delete quickly: at most 200 retirements a day, each restorable for 7 days. Revoke the device (`pbb_admin_revoke_device`). |
| A compromised password | the same as the account's owner | the same limits; the owner can `pbb_ts_unretire` during the grace period |
| A buggy client or a local accident (empty store, wrong drive, reinstall) | — | delete remote data: deletion needs positive local evidence plus an explicit call, and the server enforces the daily limit and the grace period |
| An administrator password reset | — (the vault copy of the key can no longer be opened) | — Computers that still hold `TSMIRROR_KEY` keep working and warn `vault_copy`; after the user resets the vault, the next worker start saves the key into it again. A new computer cannot read sealed objects until then. |

## Cost estimate

The Pro plan's $25/month is paid anyway; it hosts the accounts.

| Scenario | Storage | Database | Egress | Function calls | Extra per month |
|---|---|---|---|---|---|
| **Default budget: 100 GB mirrored** | 100 GB, included | ~0.1 GB of rows, included | uploads are not egress; one full restore of 100 GB is included (250 GB) | one per 64 objects per operation: thousands per month, against 2 M included | **$0** |
| **2× the budget: 200 GB** (needs the spend cap off) | 100 GB over × $0.0213 = $2.13 | included | one full restore of 200 GB is included; a second one in the same month would add 150 GB × $0.09 = $13.50 | included | **≈ $2.13** (+ $13.50 in a month with two full restores) |

**The spend cap matters.** With it on (the Pro default), Storage beyond 100 GB is *refused*, not billed. Uploads then
fail with Storage errors even below the app's own limits. Going "a little over" therefore means turning the spend
cap off for the organisation, which uncaps every capped item, not only Storage. The alternative is to keep it on and
set `project_cap_bytes` below 100 GB.

## Owner's go-live checklist (in order)

Each step says what it changes in production and how to undo it. Nothing here was done by the agent.

1. **Run the SQL tests on Linux** (they were not run on this Windows PC: no PostgreSQL here):
   `python3 -m unittest discover -s supabase/tests -v`. That runs `test_tsmirror_sql.py` next to `test_auth_sql.py`.
   Also run `node --test supabase/functions/pbb-tsstore/index.test.ts`. *Changes nothing.*
2. **Check that the migration's functions can read Storage metadata.** In the SQL editor (read-only), run
   `select rolbypassrls from pg_roles where rolname = 'postgres';` and
   `select count(*) from storage.objects;`. Both must work, and the first must be `true`. Otherwise
   `pbb_ts_commit` would see no objects and refuse every upload as `missing`; it fails closed, but would not work.
   *Changes nothing.*
3. **Apply the migration** `20261127120000_pbb_tsmirror.sql`, either with `supabase db push` after
   `supabase link --project-ref afspvnkjhddzpspdonhg`, or with MCP `apply_migration` named `pbb_tsmirror`. With MCP,
   rename the file to the recorded version afterwards, as `supabase/README.md` explains.
   - *Changes:* 3 tables, 1 sequence, 7 helpers in `pbb`, 12 `public.pbb_*ts*` functions. Every account's mirror
     stays off (default cap 0). Existing functions and grants are untouched.
   - *Undo:* `rollback/20261127120000_pbb_tsmirror_down.sql` in one transaction (`psql -1 -f`).
4. **Create the bucket.** Dashboard → Storage → New bucket:
   - name `pbb-tsstore`, **Public off**;
   - file size limit 100 MB, matching `pbb.ts_config.max_object_bytes`;
   - allowed MIME type `application/octet-stream`.

   **Add no policies.** *Changes:* one empty private bucket. *Undo:* delete the bucket (empty it first).
5. **Deploy the Edge Function** from the repository root:
   `supabase functions deploy pbb-tsstore --no-verify-jwt --project-ref afspvnkjhddzpspdonhg`. Alternatively set
   `[functions.pbb-tsstore] verify_jwt = false` in `supabase/config.toml`; the caller has no user JWT.
   - It uses the secrets Supabase injects (`SUPABASE_URL`, `SUPABASE_SECRET_KEYS` / `SUPABASE_SERVICE_ROLE_KEY`).
     No secret is added.
   - *Changes:* one function at `/functions/v1/pbb-tsstore`.
   - *Undo:* `supabase functions delete pbb-tsstore --project-ref afspvnkjhddzpspdonhg`.
6. **Decide on the spend cap** (organisation → Billing → Cost control):
   - keep it on and stay under 100 GB: `update pbb.ts_config set project_cap_bytes = 90000000000;`
   - or turn it off to allow "a little over". *Undo:* turn it back on.
7. **Turn the mirror on for your account.**
   - Through the admin function from the app (`pbb_admin_ts_set_cap`), or in the SQL editor:
     `insert into pbb.ts_account (user_id, prefix, cap_bytes) select id, encode(extensions.gen_random_bytes(16), 'hex'), 100000000000 from pbb.users where username = '<you>' on conflict (user_id) do update set cap_bytes = excluded.cap_bytes;`
   - *Changes:* that account may reserve up to the cap. *Undo:* set `cap_bytes = 0`. Nothing new is accepted, and
     what is stored stays.
8. **Land the worker code and smoke-test with the installed app.** A dev/test profile refuses the production project
   by design.
   1. Sign in.
   2. `POST /api/tsmirror/settings {"enabled": true}`, then `POST /api/tsmirror/sync`.
   3. `GET /api/tsmirror/status`: `last_result.uploaded > 0`, no errors.
   4. The bucket shows objects with opaque names under one hex prefix.
   5. `select public.pbb_admin_ts_usage(...)`, or `select state, count(*) from pbb.ts_object group by 1`, matches.

   This first real call also checks the Storage REST details. The docs do not spell them out: the response shapes of
   `/object/upload/sign`, of `/object/sign/{bucket}` (batch) and of `DELETE /object/{bucket} {prefixes}`. The code
   follows Supabase's storage server and client. If a step fails, the status shows `502 storage` and nothing is
   half-stored.
9. **Test a restore on a second computer** (or a second Windows user): sign in, turn the mirror on, then
   `POST /api/tsmirror/restore`. Restored partitions must have the same SHA-256 as the originals.
10. **Run the security advisors**. Expected: no new findings beyond the existing "RLS enabled, no policy" notes for
    `pbb.*`.

## Restore on a new computer

1. Install PersonalBB and sign in with the same account. The vault must open: same password, not reset by an
   administrator since the mirror key was saved.
2. Turn the mirror on (`POST /api/tsmirror/settings {"enabled": true}`). The key comes from the vault (`VAULT_TSMIRROR_KEY`)
   into this computer's Credential Manager.
3. `POST /api/tsmirror/restore`, adding `{"include_superseded": true}` to also fetch old versions. Then follow
   `GET /api/tsmirror/status` → `jobs.restore` for `{wanted, restored, rejected, conflicts}`. Every partition is
   verified before the store registers it. Rejected ones are listed under `errors`; run restore again later.
4. The background pass then keeps uploading what this computer collects. Restored partitions are not uploaded again.

If the vault was reset and no computer still has the key, the sealed (personal) objects are lost. The public ones
are lost too, because their metadata tags need the key. The administrator can then retire everything of that account
(or the user prunes) and the mirror starts over with a new key once `key_check` is cleared:
`update pbb.ts_account set key_check = null where user_id = …`. That is a deliberate owner action.

## Interface assumed from PL-1

`tsmirror.StoreAPI` (a Protocol). `tsmirror.default_store()` uses `personalbb_worker.tsstore` when that module defines
all six functions below, else `ContractStore`, which implements them over the on-disk contract.

```python
changed_since(cursor: str | None, limit: int = 500) -> tuple[list[dict], str | None]
    # closed/superseded/dropped partitions changed after the cursor, oldest first; next cursor (None = no cursor kept)
read_partition(path: str) -> bytes
partition(path: str) -> dict | None                      # catalogue row
register_partition(row: dict, data: bytes) -> None       # verify sha256, write the file, add the row; never over another closed version
dataset(dataset_id: str) -> dict | None                  # needs "personal" (0/1)
bytes_by_dataset() -> dict[str, int]                     # bytes of closed partitions
```

Rows are catalogue rows as dicts with the contract's columns: path, dataset, day, state, format, bytes, rows,
sha256, min_ts, max_ts, closed_at, schema_version. The mirror uploads only partitions up to the server's
`max_object_bytes` (100 MB); bigger ones are reported (`too_large`) and should be split with the `-<part>` suffix.
