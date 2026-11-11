# Account, vault and sync: recovery, conflicts and what lives where (plan task C15)

Written 2026-11-11 from the code as it is (`license.py`, `vault.py`, `settingsync.py`, `apps/desktop/src/sync.ts`,
`supabase/migrations/`). It covers the parts of C15 that are documentation and decisions. The cryptography review is
`docs/vault-crypto-review.md`. Still not done in C15: the real PostgreSQL tests on a developer machine (they run on
Ubuntu in CI, `supabase/tests/test_auth_sql.py`; user decision 2026-11-11: leave them to CI) and the read-only
comparison with the remote schema, which the plan makes conditional on the user authorising that access (not
authorised so far).

## 1. Recovering access, and what happens to the secrets

| Situation | What the user does | Session | Vault (API keys) | Synced settings |
|---|---|---|---|---|
| Forgot the password, an administrator is reachable | Admin: USERS → temporary password (`pbb_admin_reset_password`); the user signs in with it and must choose a new one | every session of the user ends | **Unreadable for good**: it was encrypted with a key derived from the old password, which nobody has. After the password change the panel shows "encrypted with another password"; the user resets the vault and saves the keys again (keys kept on a computer's Credential Manager are still there and can be migrated again) | The account's copies are unreadable; each computer still has its own values in localStorage and pushes them again after sign-in |
| Forgot the password, remembers it later | Signs in with the old password before changing anything | — | Opens again: the key is derived from the password and the username only | Same |
| Changed the password (knows the current one) | `POST /api/license/password` | other computers must sign in again | Re-encrypted and swapped in the same server transaction as the password. Rows that do not open are named first and the change waits for a confirmation (`vault_loss`) | Same call, same rule |
| The only administrator is locked out | Offline recovery code: the operator inserts the SHA-256 of a code the user generated; `pbb_recover_key` exchanges the code for a new personal key (single use, expires) | ends | Unreadable, as after a reset | As after a reset |
| Lost the computer | Admin: "liberar computador" (`pbb_admin_revoke_device`), or change the password | that device's session ends at its next check; offline it keeps working for at most 30 days (`license.OFFLINE_DAYS`) and never past the licence date | The lost computer holds the vault key in its Credential Manager and the last ciphertext: change the password (new key) and rotate the API keys at their providers | The lost computer keeps its local copy |
| Licence expired | Renewal key (`pbb_redeem_key`) | blocked until renewed | Untouched | Untouched |

There is no way to recover a vault without the password it was written with, by design: the server never stores
the vault key. What can be recovered is access to the account; the API keys are then typed again. The interface says
so in the temporary-password flow.

Not covered anywhere today: exporting the vault to a file as a personal backup. If wanted, it would be an encrypted
export under a passphrase the user types, never a plain file.

## 2. Sync conflicts

What syncs is a fixed list of UI settings (`SYNC_KEYS` in `sync.ts`: settings, palette, saved workspaces, W lists and
their layout, favourites, typed scenarios, ASK workflows…). Each key is one item; the worker encrypts it with a
subkey of the vault key.

- **Rule: last writer wins, per key**, on the time the UI wrote it (`at`, the writing computer's clock, stored inside
  the ciphertext). Two computers that change *different* keys never conflict. Two that change the *same* key (for
  instance both edit the saved workspaces) keep the later write whole; the earlier one is lost, with no merge inside
  a key and no notice.
- **When it is applied:** at sign-in the main window pulls, merges and reloads once. During a session it only pushes
  its own changes (2.5 s after a change); it does not pull, because modules keep copies in memory. "Sincronizar agora"
  pushes, pulls and reloads.
- **Deletions** travel as an encrypted tombstone, so a computer that still has the value does not bring it back.
- **Clock skew** decides ties wrongly: a computer whose clock is ahead wins until the other writes after that time.
  Not corrected today.
- **Unreadable items** (written with another vault key, e.g. after an administrator reset) are ignored by the merge
  and overwritten by this computer's copy.
- **A failed pull changes nothing** and pushes nothing; local data is never wiped.
- **Vault items (API keys)** are not merged at all: a save replaces that name's value on the server, last write wins,
  and every computer downloads the vault at most every 15 minutes. A write that lands while another computer is
  changing the password is dropped (documented in the crypto review, F9/K12).
- **The server can replay** an old value or an old tombstone; nothing detects it (crypto review, F6/K14).

Known weak spots, in order of how likely they are to bite: whole-key overwrite of saved workspaces and W lists when
two computers are used the same day; clock skew; no "this was overwritten by another computer" notice.

## 3. What lives on the computer and what lives in the account

| Data | Where | Follows the account to another computer? |
|---|---|---|
| Ledger, theses, decisions, drawings, DCF cases, alerts, ASK conversations and usage, snapshots | `%LOCALAPPDATA%\PersonalBB\state\personalbb.sqlite` | **No.** Per computer and per Windows user, whoever is signed in. Protected by the daily local backup only |
| Downloaded public data and caches | `%LOCALAPPDATA%\PersonalBB\data` | No; rebuilt on demand |
| API keys | Account vault (ciphertext) when signed in and unlocked; otherwise Credential Manager / environment of this computer. FactSet keys always local | Yes when in the vault |
| UI settings in `SYNC_KEYS` | localStorage, plus an encrypted copy in the account | Yes |
| Other UI state (open panels, history, ASK in progress, popped-out windows) | localStorage | No |
| Session token, vault key | Credential Manager of this computer | No; derived again at sign-in |
| Licence, devices, activation keys, audit events | Accounts database | — |

Consequences worth knowing:

- Signing in on a second computer brings keys and settings but **an empty portfolio**: the ledger and everything
  derived from it stay on the first computer.
- Two accounts used on the same Windows user share one `personalbb.sqlite`: the second account sees the first one's
  ledger. Today the app is private and one person per Windows user is assumed.
- A computer's backup protects the ledger; the account protects nothing of it.

## 4. Decision for the user: machine or account?

The plan asks to decide the scope of local data. Options:

1. **Keep as it is and say so** (recommended now): personal data is per computer, the account carries keys and
   settings. Add one sentence to the sign-in screen and the first-run wizard ("your portfolio stays on this
   computer"), and a manual export/import of the personal tables for moving to another computer. Small, no server
   change, no new confidentiality exposure.
2. **Per-account local database**: `state\<username>\personalbb.sqlite`, so two accounts on one Windows user do not
   see each other's data. Needs a migration of the existing file to the first account that signs in, and changes the
   backup and restore paths (`docs/recovery.md`). Worth it only if the app gets more than one user per machine.
3. **Sync the personal tables through the account**: the ledger and the rest encrypted like the settings. This is a
   real sync engine (row-level merge, conflicts, size limits far above the current 256 KB per item) and it puts
   personal financial data on the accounts server, under the guarantee the crypto review describes (protected
   against a copy of the database, not against the server). Not recommended before accounts v3 and the PostgreSQL
   tests.

Until decided, option 1's behaviour is what the code does; only its user-facing sentence and the export are missing.
