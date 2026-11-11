# Vault cryptography review (plan task C15, audit finding A11)

Reviewed 2026-11-10 at `683b721` plus the hardening in this change. Scope: the home-made encryption of the account
key vault (`vault.py`) and of the synced settings (`settingsync.py`), the way the vault key is derived, kept and
replaced (`license.py`, `secrets.py`), and the SQL that stores the result (`supabase/migrations/20261101030143_pbb_vault.sql`,
`20261102180357_pbb_auth_v2.sql`). Two readings were done separately (the session lead and a second reviewer who was
given the code but not the lead's conclusions); section 6 says where they differed.

Not in scope (still open in C15): real PostgreSQL permission tests, comparison with the remote schema, sync conflict
rules, machine-versus-account scope of local data.

## 1. What the scheme is

| Step | Construction | Where |
|---|---|---|
| Vault key | `scrypt(secret, salt, N=2^15, r=8, p=1, 32 bytes)`. Salt `personalbb-vault\|<username lower>` and normalised secret for `pw_kind = key`; salt `personalbb-vault-v2\|<username lower>` and the exact password for `pw_kind = password` | `vault.derive`, `derive_password` |
| Subkeys | `HMAC-SHA256(vault key, label)` for `enc`, `mac`, `check`; settings use `HMAC(vault key, "personalbb-settings")` as their own root and derive `enc`/`mac` from it | `vault._sub`, `settingsync._key` |
| Encryption | Keystream block *i* = `HMAC-SHA256(enc key, nonce ‖ i)` (16-byte random nonce, 4-byte big-endian counter), XOR with the UTF-8 value | `vault._stream`, `encrypt` |
| Authentication | Encrypt-then-MAC: `HMAC-SHA256(mac key, "v1\|" ‖ name ‖ "\|" ‖ nonce ‖ ciphertext)`, full 32 bytes, compared in constant time before anything is decrypted | `vault._tag`, `decrypt` |
| Blob | `"v1." ‖ base64url(nonce ‖ ciphertext ‖ tag)` | |
| Check tag | first 24 bytes of `HMAC(vault key, "check")`, stored by the server next to the vault so a device can tell that its key is not the one the vault was written with | `vault.check_tag` |
| Where the key lives | derived at sign-in, kept in Credential Manager / Keychain as `VAULT_KEY`; sign-out deletes it | `license._signed_in`, `vault.store_master` |
| Password change | every item and setting is opened with the old key and closed with the new one, and sent in the same `pbb_change_password` call, which swaps password, vault and settings in one transaction | `vault.rekey`, `pbb.replace_vault` |

## 2. What is sound (keep as it is)

- **HMAC-SHA256 in counter mode is a sound stream cipher.** HMAC is a PRF; distinct `(nonce, counter)` inputs give
  independent blocks. With random 128-bit nonces a repeat is out of reach (2^64 encryptions for a 50% chance) and the
  32-bit counter allows 128 GiB per value; values are at most a few hundred KB.
- **Encrypt-then-MAC with separate keys**, tag checked before decryption, constant-time comparison, full-length tag.
  No padding, so no padding oracle. Every flipped byte, truncation and extension is refused (`TamperTest`).
- **Key separation.** Encryption, MAC, check tag and settings use different subkeys; a settings blob does not open as a
  vault item and the reverse (`test_bound_to_name_key_and_not_a_vault_item`, `ConstructionTest.test_subkeys_are_separate`).
- **A blob is bound to its name and to the format version**, so the server cannot serve the value of one key under
  another name, nor a setting as a vault item.
- **The check tag leaks nothing useful**: it is a PRF output under the vault key, independent of the other subkeys.
  It does give whoever holds the database an offline test for password guesses, but so does every stored tag and the
  bcrypt hash; each guess costs one scrypt.
- **Password change is atomic on the server**, and a vault the current secret cannot open at all is sent back
  untouched and reported, never re-encrypted from garbage. (Single unreadable items were dropped silently: K4, fixed.)
- **Only standard-library primitives** (`hashlib.scrypt`, `hmac`, `os.urandom`): nothing was hand-written below the
  PRF level. The test suite now also pins `hashlib.scrypt` to an RFC 7914 vector.

There is no reason to replace the cipher with a library AEAD for its own sake: the construction is the textbook
generic composition and it is small enough to review in full. A new dependency would not remove any finding below.

## 3. Findings

Severity is for this product as deployed: a private app, few accounts, the administrator runs the accounts database.

### F1 — medium — "end to end" holds against a database dump, not against the accounts server

The password (or personal key) itself is sent to the server at every sign-in (`pbb_login(p_password)`,
`pbb_change_password(p_current, p_new)`), where it is checked with bcrypt. The vault key is derived from that same
password with a public salt. So anyone who can see the RPC arguments — the database operator, a statement log, a
compromised Supabase project — can derive the vault key and open every stored API key. What the scheme protects against
is a copy of the tables (`pbb.vault`, `pbb.users`): there the attacker has to guess the password through scrypt or
bcrypt.

- The module docstring and `docs/auth-v2.md` say "encrypted end to end" and "the server only ever sees ciphertext".
  That is true for the stored rows, not for the server as a party. The texts are corrected in this change.
- Check on the project (read-only, when access is authorised): `show log_statement; show log_min_duration_statement;
  show log_parameter_max_length;`. If slow statements are logged with parameters, a sign-in slower than the threshold
  (two bcrypt checks on a cold free-tier instance) would write the password to the Postgres log. **Checked
  2026-11-11 (authorised, read-only): `log_statement = ddl`, `log_min_duration_statement = -1`,
  `log_parameter_max_length_on_error = 0` — parameters are not logged today** (`docs/account-vault-sync.md` §5).
- A fix needs a protocol change (accounts v3), not a client patch: the client would send an authentication key derived
  from the password (`HMAC(scrypt(password, salt), "auth")`) instead of the password, the server would bcrypt that, and
  the vault key would be a different subkey of the same scrypt output. Old installed clients send the plain password,
  so both paths have to coexist during a transition. **Decision for the user** (section 5).

### F2 — low — the tag input was ambiguous for names containing `|` (fixed)

The tag covers `"v1|" + name + "|" + nonce + ciphertext` with no length prefix. `put_many` only writes names matching
`^[A-Z][A-Z0-9_]{1,63}$`, but `decrypt` accepted whatever name the server sent. A server could take a genuine blob
stored as `NAME` whose nonce-and-ciphertext bytes contain a `|` after a UTF-8-valid prefix `P`, and present it as an
item named `NAME|P` with the remaining bytes shifted: the tag verifies. The decryption is then garbage (the nonce
changed), under a name no connector asks for, so no key could be read or replaced through it; it was a defect of the
format, not a leak.

Fixed without changing a stored byte: `vault._tag` refuses any name that is not a vault name or `settings|<setting
name>` (`BOUND_RE`), `_apply` skips items whose name is not a vault name, and `settingsync.pull` reports such rows as
unreadable. `NameBindingTest` builds the spliced blob, shows that its tag verifies in the raw construction and that the
client refuses it. A v2 format should length-prefix the fields (section 4).

### F3 — low — a malformed server answer could raise out of the vault loader (fixed)

`_apply` caught `ValueError`/`KeyError` only. An answer with a non-text blob, a non-text name, an item that is not an
object, or `items` that is not a list raised `AttributeError`/`TypeError` out of `load()`, and from there out of
`secrets.lookup` for every connector: a broken or hostile accounts server could stop all keyed sources, including
keys saved on this computer. Now nothing in the answer is trusted: wrong shapes are skipped, a blob of the wrong type
counts as a failed tag, a corrupt offline copy reads as empty, and `_reencrypt` names such rows as lost instead of
raising in the middle of a password change (`UntrustedAnswerTest`).

### F4 — low — scrypt cost is below current guidance and cannot be raised without a format version

`N = 2^15, r = 8, p = 1` (32 MiB, about 0.1 s here). OWASP's current minimum for scrypt is `N = 2^17, r = 8, p = 1`
(128 MiB, about 0.4 s here). The parameters are constants, the salt label is the only version marker, and the check
tag carries no parameter record, so they cannot change without making every existing vault unreadable to the new
client or the new vault unreadable to installed older clients (which would show "vault encrypted with another
password" and offer to reset it). The password rule (10 bytes minimum) keeps this low. Needs the versioned key record
of section 4; **decision for the user**.

### F5 — low — the salt is public and derived from the username

`personalbb-vault-v2|<username>` is unique per account, which defeats shared rainbow tables, but it is predictable:
an attacker can precompute guesses for a known username before obtaining the tables, and the same password always
gives the same vault key for that account (a password changed and changed back re-creates the old key). A random
per-account salt has to be stored by the server and handed out before sign-in completes; that is part of the same
v2/v3 change as F1 and F4.

### F6 — info — the server can roll back, withhold or replay

Nothing binds a blob to "the latest value". The server can return an older blob for a name (an API key the user
replaced), drop items, or return an older settings blob (the `at` timestamp is inside the ciphertext, so the UI's
last-writer rule then prefers the newer local copy, but a fresh device would accept the old one). It cannot forge or
move values. Detecting rollback needs client state (a counter per account kept locally and bound into the tag); not
worth it for this deployment. Documented, not changed.

### F7 — info — lengths and names are visible

Ciphertext length equals value length, and item names are stored in clear, so the tables show which providers a user
has keys for and how long each key is. Settings are compressed before encryption, so their length also reflects how
compressible the content is; no attacker-chosen text is mixed with secrets in one blob, so this does not become a
compression oracle.

### F8 — info — any process of the same Windows user can read `VAULT_KEY`

Credential Manager protects against other users and against the disk being read offline, not against malware running
as the user. The same is true of the API keys the vault protects once they are in memory. Signing out removes the key.

### F9 — info — lost update during a password change

`rekey` reads the vault, re-encrypts it and sends it with the password change; `pbb.replace_vault` deletes and
re-inserts. A key saved from another computer between the read and the change is dropped. The window is one request
and the other computer's session ends with the password change anyway. Documented, not changed.

### F10 — info — base64 decoding is lenient

`urlsafe_b64decode` ignores characters outside the alphabet, so several texts decode to the same bytes. The tag covers
the decoded bytes, so this changes nothing an attacker can do. A v2 parser should be strict.

## 4. Versioned format (proposal, not implemented)

What exists today: the blob carries `v1`, bound into the tag; the key derivation is versioned only by the salt label
and `pw_kind`. A v2 is justified by F1, F4 and F5 together, not by any weakness of the cipher. Proposal:

```
key record  (one per account, stored by the server, returned before the password is checked)
  k2$scrypt$N=131072,r=8,p=1$<base64 random salt, 16 bytes>
root        = scrypt(password, salt, N, r, p, 64 bytes)
auth key    = HMAC(root[:32], "personalbb/auth/v2")        -> sent to the server instead of the password (F1)
vault key   = HMAC(root[32:], "personalbb/vault/v2")       -> never leaves the computer
blob        = "v2." base64url( nonce(16) ‖ ct ‖ tag(32) )
tag         = HMAC(mac key, "v2" ‖ len(name) as 2 bytes ‖ name ‖ nonce ‖ ct)     (F2, by construction)
check       = "k2$" base64url(HMAC(vault key, "check")[:24])                       (says which key record made it)
```

Migration: a client that knows v2 reads `v1.` and `v2.` blobs and writes `v2.` only after the account's key record
says `k2`; the switch happens at a password change (the only moment old and new keys are both present), in the same
atomic call that exists today. Installed clients that only know v1 must be updated before an account moves, or they
will report the vault as written with another password. The server change is a migration plus a second sign-in path;
it has to be tested on a temporary PostgreSQL first (the open half of C15) and nothing in production changes without
the user's go-ahead.

## 5. Decisions for the user

1. **F1**: accept "protected against a database copy, not against the accounts server" as the documented guarantee
   (the administrator of the database is the user), or schedule accounts v3 with an authentication key. Recommendation:
   accept and document now; do v3 only if the app is ever opened to accounts the user does not administer.
2. **F4/F5**: raise scrypt to `N = 2^17` with a random salt as part of the same v2, or leave it. Recommendation: bundle
   with decision 1; on its own it is not worth a format change.
3. Authorise the read-only check of the Postgres logging settings named in F1.

**Decision 1 was taken on 2026-11-11 (user): accept and document.** The guarantee is "protected against a copy of
the database, not against the accounts server"; accounts v3 is not scheduled. Decisions 2–6 stay open.

## 6. Second review

The second reviewer reached F1–F10 without seeing this document and agreed that the cipher should stay. It added
findings about what happens *around* the cipher, mostly paths that steer the user or the client into deleting data.
They matter more than F2–F10 for a future format: an old client that reads "unknown format" as "wrong key, reset the
vault" would destroy a v2 vault.

| Id | Severity | Finding | Status |
|---|---|---|---|
| K1 | medium | Adds to F1: a server holding only a session can force a new sign-in (answer "sessão inválida") and capture the password; a TLS-inspecting proxy trusted by Windows also sees it | documented (decision 1) |
| K2 | medium | Accounts still on `pw_kind = key` use an administrator-issued secret as the vault secret: whoever saw the key when it was handed over, plus the rows, opens the vault | open — decision 4 |
| K3 | medium | Any failing item set `mismatch` for the whole vault, so the only action offered was "reset the vault"; a damaged stored key of any length was accepted as a key | **fixed**: a failing item under the right check tag is listed in `unreadable` (status route), the others keep working and saving the key again replaces it; a stored key that is not 32 bytes reads as "locked". The SOURCES panel does not show `unreadable` yet |
| K4 | medium | A password change deleted rows it could not read and reported afterwards | **fixed**: `h_password` refuses with code `vault_loss` naming the rows; the dialog asks and resends with `discard_unreadable`. (Not asked when the whole vault is under another key: that vault is sent back untouched.) Dialog not exercised in a browser |
| K5 | medium, unverified | An installed pre-v2 client signing in to a password account through `pbb_activate` derives the old-style key, sees a mismatch and offers reset, which wipes the vault for every device | open — needs an old installer to confirm and a server gate (decision 5) |
| K6 | low | `h_password` saved the new session before the new vault key; a crash in between left a stale key | **fixed** (key first) |
| K7 | low | `h_migrate` deleted the local copy of a key because the server listed its name, even if that blob did not open | **fixed**: deleted only when the vault copy opened to the same value |
| K8 | low | A refresh in flight during sign-out could repopulate the previous account's values for up to 15 minutes | **fixed**: an epoch bumped by `forget()` and `store_master()`; an answer from an older epoch is dropped and not cached |
| K9 | low | Gaps in the F3 hardening: a check tag with a lone surrogate raised; name patterns accepted a trailing newline; one unguarded index in `rekey` | **fixed** |
| K10 | low–medium | Dump resistance equals password strength, and the rule accepts `1234567890` | open — decision 6 |
| K12 | low | = F9, plus: a setting pushed during the window is marked sent by the UI and not pushed again | documented |
| K13 | low | A setting containing a lone surrogate made `seal` raise and blocked the whole sync batch | **fixed** (ASCII-escaped JSON; older blobs read the same) |
| K14 | info | = F6, plus: a replayed old tombstone removes the local value on a device that never synced | documented |
| K15 | info | A very large account (64 keys and 128 settings near the size caps, about 32 MB) might not complete a password change within the 20 s request timeout; it fails atomically | documented |

Where the two readings differed, the second reviewer was right and the text above was changed accordingly:

- "Fails safe on the client" was true for a wholly unreadable vault, not for single items (K4).
- A v2 migration cannot rely on "old clients must be updated first". The server has to refuse v1 entry points for a v2
  account with a readable "atualize o PersonalBB" (installed clients already show server messages), so an old client
  fails closed instead of offering reset. This server gate is a precondition of section 4.
- A key record handed out before the password is checked must return a deterministic fake record for unknown
  usernames (otherwise it enumerates accounts), and the client must pin the record's version and cost and refuse a
  lower one (otherwise the server can downgrade).

Additional decisions:

4. **K2**: require accounts still on a personal key to choose a password (`must_change_password`, a server-side
   update, or a prompt in the client). Recommendation: yes; the existing password change already moves the vault.
5. **K5**: confirm with an old installer, then add the server gate. Until then, do not sign in to a password account
   from a pre-v2 installed client.
6. **K10**: enforce the strength meter (not only the 10-byte rule) at sign-up and password change.

## 7. Tests added

`sidecar/tests/test_vault.py`: `NameBindingTest` (F2), `UntrustedAnswerTest` (F3), `ConstructionTest` (a second
implementation written from the description opens what `vault.encrypt` writes at block boundaries; keystream blocks
distinct and nonce-bound; subkeys separate; RFC 7914 vector for `hashlib.scrypt`). The known-answer vectors that pin
existing vaults (`KnownAnswerTest`) are unchanged and still pass: no stored byte changed.
