# PBQuant: sharing apps with colleagues

A published PBQuant app (BQNT → Management Center → Apps) can be shared with named colleagues who have a PersonalBB
account. They see it in **BQAP → Shared with you**. There they receive it, review its code, accept it, publish it and pin
it to their own Launchpad.

| Part | Where |
|---|---|
| Server | `supabase/migrations/20261212120000_pbb_app_share.sql`: tables `pbb.app_share` and `pbb.app_share_to`; functions `pbb_share_put`, `pbb_share_list`, `pbb_share_get`, `pbb_share_revoke`. **Not applied to production yet.** |
| Worker | `sidecar/src/personalbb_worker/pbq_share.py`: `GET /api/pbq/shares`; `POST /api/pbq/shares/send`, `/receive`, `/revoke` |
| UI | `apps/desktop/src/pbq-share.ts`, `pbq-share-core.ts`: the BQAP hub |
| Fake server | `scripts/fake-auth-server.py` (`pbb_share_*`), for dev profiles and the unit tests |
| Tests | `sidecar/tests/test_pbq_share.py`, `supabase/tests/test_appshare_sql.py` (Linux with PostgreSQL), `apps/desktop/tests/pbqshare.test.ts` |

## Sharing an app (owner)

1. In BQAP, the row of a published app has a **Share** button.
2. Type the colleagues' usernames, separated by commas, and choose **Share**.
3. The worker:
   - packs the app's *published copy* (`work/apps/<app_id>`, not the project being edited) into the `.pbqz` format of an exported project;
   - checks that it is at most 9 MB;
   - sends it to the server, base64-encoded with its SHA-256, with the recipient list.
4. Choosing **Send current version** again (after republishing) sends a new version to the same share. Version + 1;
   the recipient list is replaced, so anyone removed loses access at once.
5. **Withdraw the share** (two clicks) deletes it from the server. Copies already received stay with whoever received them.
6. The form lists each colleague with the version they fetched.

Server rules:

- Unknown or disabled usernames refuse the whole call, and the refusal names them.
- The owner's own name is dropped.

Limits per owner:

| Limit | Value |
|---|---|
| Shares | 20 |
| Size of one archive | 9 MB |
| All archives together | 60 MB |
| Recipients per share | 50 |

## Receiving an app (recipient)

BQAP → **Shared with you** lists the shares addressed to the user: title, owner, version, size and date. The next step
depends on the state (`pbq-share-core.ts` `inboxState`):

| State | Buttons |
|---|---|
| Not received | **Receive**: downloads the archive, checks its SHA-256 and its contents like any imported archive (names, sizes, counts, links), and installs it as a *received* project. |
| Received, waiting | **Review the code** (opens the project) · **Accept and publish** |
| Accepted, not published | **Publish** |
| Published | **Open the app** · **Pin to the Launchpad** |
| Newer version available | **Update to version N**: replaces the files of the same project, takes a snapshot of the previous state first, and returns the project to *received*. |
| Any state | **Remove from the list**: leaves the share. The received project stays. |

A received project holds someone else's code, and it runs with the recipient's access to data. Like an imported `.pbqz`,
it cannot be run or published until accepted. Changed code is accepted again.

## Access and privacy

- **Who can read a share.** The server checks every call against the caller's session. Only the owner and the listed
  recipients can download an archive. Anyone else gets `not_found`, the same answer as for an id that does not exist.
- **No public link.** There is no public link and no listing of other users' shares.
- **Direct access.** The tables have RLS on with no policies. Only the publishable key (role `anon`) reaches the
  `SECURITY DEFINER` functions, like every `pbb_*` function.
- **Not end-to-end encrypted.** The archive is stored as sent: like the account itself, sharing trusts the accounts
  server. The share form says so: do not put passwords, keys or data you may not share in a shared app.
- **Usernames.** A signed-in user learns whether a username exists, because an unknown recipient is refused by name.
  Accounts are created by the administrator for a closed group, and every refusal is logged in `auth_events`.
- **Dev and test profiles.** The worker refuses to share when a dev or test profile points at the real accounts server
  (`reason: "isolated"`). Use the fake server instead (`PERSONALBB_AUTH_URL`).
- **The assistant.** `GET /api/pbq/shares` is `never` for the assistant (`ai_exposure`): it holds colleagues'
  usernames and account data.

Local bookkeeping lives in `STATE_DIR/pbquant/meta/shares.json`, per user: which share each app was sent as, and which
project and version each received share was installed as.

## Going live

1. Apply the migration to the accounts project. Check its grants with the *Checking for drift* queries of
   `supabase/README.md`.
2. Run `supabase/tests/test_appshare_sql.py` on Linux with PostgreSQL 16.
3. Ship a worker and UI that include `pbq_share`. Until the migration is live, the hub shows "Sharing unavailable"
   with the server's error (the function does not exist), and nothing else changes.
