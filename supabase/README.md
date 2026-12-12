# Accounts database (Supabase project `personalbb`)

The accounts live in the private schema `pbb` of the Supabase project `personalbb` (id `afspvnkjhddzpspdonhg`,
sa-east-1). The schema is not exposed by the API: RLS is on for every table with no policies, the `anon` and
`authenticated` roles have no access to the schema, and the app only calls the `SECURITY DEFINER` functions
`public.pbb_*` with the publishable key (role `anon`). Secrets are stored as bcrypt hashes (personal keys and
passwords) or SHA-256 (session tokens, activation keys, recovery codes); the vault and the synced settings hold
ciphertext made by the worker.

The specification is [`docs/auth-v2.md`](../docs/auth-v2.md); its *Contrato* section is the source of truth.

```
supabase/
  migrations/   one file per migration, <version>_<name>.sql, in the order they are applied
  rollback/     hand-run undo script for v2 (not a migration)
  tests/        test_auth_sql.py: every migration against a throwaway PostgreSQL that emulates Supabase
```

## Migrations

The first seven are exactly what production has applied (the text of `supabase_migrations.schema_migrations.statements`,
plus a final newline). They were checked on 2026-11-02: same md5 per migration, same function bodies and grants,
same columns, indexes and constraints (see *Checking for drift*).

| Version | Name | What it does |
|---|---|---|
| 20261028203555 | `pbb_accounts` | Schema `pbb` with `users` (bcrypt personal key `XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX`, role, device limit), `devices` (per-computer session token, SHA-256), `auth_events`; helpers `new_key`, `norm_key`, `sha256`, `log`, `session_user_id`, `admin_id`; entry points `pbb_bootstrap_admin`, `pbb_status`, `pbb_activate`, `pbb_check`, `pbb_logout` and `pbb_admin_create_user/list_users/set_disabled/reset_key/revoke_device`. |
| 20261028203617 | `pbb_accounts_anon_only` | Revokes those entry points from `authenticated`: only the publishable key (`anon`) reaches them. |
| 20261028203638 | `pbb_reset_key_ends_sessions` | `pbb_admin_reset_key` also clears every session token of the user. |
| 20261028203904 | `pbb_activate_keeps_failure_log` | `pbb_activate` returns `{ok: false, error}` instead of raising, so failed sign-ins stay logged and drive the 8-in-15-minutes lockout. |
| 20261101030143 | `pbb_vault` | `vault_meta` (check tag) and `vault` (encrypted API keys); `pbb_vault_get/put/reset`. |
| 20261101030152 | `pbb_vault_revoke_authenticated` | Revokes the vault functions from `authenticated`. |
| 20261101033950 | `pbb_recovery_codes` | `recovery` (SHA-256 of a one-time code the operator inserts) and `pbb_recover_key`. |
| 20261102180357 | `pbb_auth_v2` | **Accounts v2, not applied yet.** See below. |
| 20261123180000 | `pbb_data_sync` | **Not applied yet.** Personal data backup and sync (`docs/cloud-sync.md`): `data_meta` (key tag, head, recovery wrap), `data_blob` (encrypted content-addressed blocks), `data_version` + `data_ref` (encrypted manifests); `pbb_data_state/init/missing/put/commit/get/blobs/set_recovery/recovery/purge`; retention in `pbb.data_retain` (head, 5 newest, 14 daily, 6 monthly, side copies 30 days, 150 MB). Tests: `DataSync` in `tests/test_auth_sql.py`. |
| 20261127120000 | `pbb_tsmirror` | **Not applied.** Remote copy of the time-series store (PL-2): `ts_config`, `ts_account`, `ts_object`, `pbb_ts_*`, service-role-only `pbb_ts_authorize` / `pbb_ts_purged` for the Edge Function `functions/pbb-tsstore`. Spec, go-live steps and rollback: [`docs/tsstore-mirror.md`](../docs/tsstore-mirror.md); tests `tests/test_tsmirror_sql.py`. |
| 20261212120000 | `pbb_app_share` | **Not applied.** PBQuant apps shared with named colleagues (`docs/pbquant-sharing.md`): `app_share` (the project archive of a published app, base64, with its SHA-256 and version) and `app_share_to` (recipients, with the version each fetched); `pbb_share_put/list/get/revoke`. Access by the caller's session only (owner or listed recipient); not end-to-end encrypted. Limits per owner: 20 shares, 9 MB each, 60 MB in all, 50 recipients. Tests: `tests/test_appshare_sql.py`. |

### `pbb_auth_v2`

- `users` gains `pw_kind` (`key` / `password`, default `key`), `must_change_password` (default false),
  `license_expires_at` (null = no expiry), `activation_key_id`, `password_changed_at`. The defaults keep every existing
  account as it is: same key, no expiry, sessions and vault untouched.
- New tables: `activation_keys` (SHA-256 of the normalised key, hint, days, purpose, redemption and revocation),
  `redemptions` (history; `key_id` is unique as a second guard against double redemption), `user_settings`
  (encrypted preferences) and `app_release` (single row). Index on `auth_events (device_hash, at)` for the
  per-computer lockout.
- `session_user_id` also refuses a session idle for more than 60 days or with an expired license.
- Replaced with the same signatures: `pbb_bootstrap_admin`, `pbb_status` (+ `signup: true`), `pbb_activate` (checks by
  `pw_kind`, refuses an expired license), `pbb_check` (+ license, `pw_kind`, `must_change_password`),
  `pbb_admin_create_user`, `pbb_admin_list_users` (+ license, `pw_kind`, `activation_key_hint`, `last_login`),
  `pbb_admin_reset_key`, `pbb_recover_key`.
- New: `pbb_login`, `pbb_signup`, `pbb_redeem_key`, `pbb_change_password`, `pbb_settings_get/put`, `pbb_app_info`,
  `pbb_admin_create_keys/list_keys/revoke_key/set_license/reset_password/events/set_release`.

Details the specification leaves open, as implemented:

- **Refusals** are `{"ok": false, "error", "code"}` with the codes of the spec, plus `invalid_device` for a device id
  that is not 64 hex characters (not logged). Input refusals (`invalid_username`, `weak_password`) are not logged
  either; every other refusal is logged and counts towards the lockout.
- **Session errors** still raise `28000 sessao invalida`. When the token itself is right, the error detail says why:
  `idle` or `license_expired` (PostgREST returns it as `details`).
- **Lockout**: 8 failures in 15 minutes per username across `activate`, `login`, `redeem` and `change_password`, or per
  computer across `signup` and `redeem`.
- **Hashes**: everything new is bcrypt cost 12. Accounts from before v2 have cost-10 hashes, re-hashed at cost 12 by
  their first successful v2 sign-in (`pbb_check` never re-hashes, so a client that stays signed in keeps cost 10).
  So that timing tells neither which usernames exist nor which accounts predate v2, every secret check costs one
  cost-12 bcrypt plus, while any cost-10 hash is left, one cost-10 bcrypt: unknown users and cost-12 accounts pay a
  dummy cost-10 round, cost-10 accounts a dummy cost-12 one. Signing in once with each pre-v2 account (or resetting
  its key) removes the extra round for everyone.
- **Activation keys**: normalisation is uppercase, `O→0`, `I/L→1`, drop everything outside `[A-Z0-9]`, and drop the
  `PBB` prefix only when the result has 23 characters (a key can itself start with `PBB`). `p_count` is 1–100.
  A key whose `purpose` does not fit is refused with `invalid_key` and a specific message. Signup checks the key
  before the username, so usernames cannot be probed without a valid key; a taken username does not spend the key.
- **`pbb_change_password(p_vault)`**: `null` leaves the vault as it is (the worker sends null when the vault is empty or
  the current secret cannot open it). Otherwise `{"check", "items"}` replaces the vault in the same transaction, and an
  optional `"settings": [{"name", "blob"}]` replaces the synced settings too (left as they are when absent). A
  malformed `p_vault` raises and nothing changes.
- **Settings**: names `^[a-z][a-z0-9._-]{1,63}$`, blobs of 16 to 262144 characters, at most 64 items per call and
  128 per user; puts are not logged.
- **Admin input errors** (bad days, unknown user, a key already used, a bad version or URL) raise `22023`, like the
  existing admin functions.
- **Grants**: new entry points are revoked from `public` and `authenticated` and granted to `anon`. Like every existing
  `pbb_*`, they also keep `EXECUTE` for `service_role` through Supabase's default privileges (that key is never in the
  app). New helpers are revoked from `public`, `anon` and `authenticated`.

## Tests

```bash
python3 -m unittest discover -s supabase/tests -v
```

They need the PostgreSQL server binaries with pgcrypto (default `/usr/lib/postgresql/16/bin`; set `PBB_PG_BIN` for
another location) and are skipped when those are missing. As root, the server runs as the `postgres` OS account
through `runuser`. Each run creates a cluster in a temporary directory that listens only on a Unix socket, and deletes
it afterwards (about 20 seconds; most of it is bcrypt).

The emulation matches the hosted project: roles `anon`, `authenticated`, `service_role` and a non-superuser
`postgres` that applies the migrations, schema `extensions` with pgcrypto, and the default privileges Supabase gives
`postgres` in `public`. The seven production migrations are applied, then today's state is built with the old
functions (bootstrap administrator, activated computers, vault items), then v2, then the scenarios: old key through
`pbb_activate` and `pbb_login`, old sessions and vault still valid, signup with a key, key reuse (also two
connections racing for one key), revoked/expired/unknown keys, validation, generic error and bcrypt timing for unknown
users, lockout per user and per computer, idle sessions, license expiry and renewal, password change re-keying the
vault atomically, temporary passwords, settings, release info, non-admin refusals, and the permissions of `anon`.
A second database applies v2 and then the rollback script and compares the catalog with the pre-v2 one.

## Applying

**Status:** `pbb_auth_v2` was applied to production on 2026-11-02 (recorded version `20261102180357`).


Apply only after the tests pass, and only to production when you mean to:

- **Supabase CLI** (keeps the file's version): `supabase link --project-ref afspvnkjhddzpspdonhg`, then
  `supabase db push`. It applies, in one transaction each, the files in `migrations/` that the project has not
  recorded.
- **Supabase MCP**: `apply_migration` with `name: "pbb_auth_v2"` and the file's content as `query`. It records the
  apply time as the version, so rename the local file to `<recorded version>_pbb_auth_v2.sql` afterwards (that is how
  the seven earlier files got their versions); otherwise the CLI would later try to apply it again.

Then check: `select version, name from supabase_migrations.schema_migrations order by version desc limit 1`, the
security advisors (no new findings), and `select public.pbb_status()` showing `"signup" : true`. The installed app
keeps working before and after: old clients call `pbb_activate`/`pbb_check`, whose signatures and answers are kept.

## Rollback of v2

`rollback/20261102180357_pbb_auth_v2_down.sql` restores the pre-v2 schema exactly (the test checks the catalog
against the pre-v2 one). Run it in one transaction: `psql -1 -f ...`, or as a new migration through `apply_migration`
(name `pbb_auth_v2_rollback`) so the history stays linear. It drops activation keys, redemptions, synced settings and
the release row, and the license and password columns. The old schema has no expiry, so before dropping the column
it disables every account that had a license (`license_expires_at` set, expired or not) and ends its sessions;
otherwise the tokens it holds, or its password through the old `pbb_activate`, would give it lifetime access. To let
one back in on the old terms, give it a new key with `pbb_admin_reset_key` (which does not re-enable) and then call
`pbb_admin_set_disabled(..., false)`. Lifetime accounts keep their sessions; those that changed their password
(`pw_kind = 'password'`) cannot sign in again with the old functions, because those compare a normalised personal key,
until they get a new key with `pbb_admin_reset_key`. Accounts from before v2 keep working (a re-hashed key is still
accepted). Export `pbb.activation_keys` and `pbb.users` first if the licenses must survive.

## Checking for drift

Read-only queries that compare production with these files (run them with the MCP `execute_sql` or `psql`):

```sql
-- one md5 per migration; compare with md5 of each file without its final newline
select version, name, md5(array_to_string(statements, E'\n;\n')) from supabase_migrations.schema_migrations order by version;
-- function bodies and grants
select p.oid::regprocedure, p.proacl, md5(p.prosrc) from pg_proc p join pg_namespace n on n.oid = p.pronamespace
 where n.nspname = 'pbb' or (n.nspname = 'public' and p.proname like 'pbb\_%') order by 1;
```
