# PersonalBB — rules for Claude sessions and sub-agents

## 1. Never touch the user's real data (read this first)

The user's own databases live in **`%LOCALAPPDATA%\PersonalBB\state`** (`personalbb.sqlite`: ledger, theses,
decisions, drawings, DCF cases, alerts, ASK threads…) and **`%LOCALAPPDATA%\PersonalBB\data`**. They are the
**defaults** in `sidecar/src/personalbb_worker/config.py`, shared with the installed app. Any Python that imports
`personalbb_worker` without overriding them opens the real database.

On 2026-11-09 a one-off `python -c "…connectors.test(…)"` run without the override opened the real database (it
turned out to be already corrupt and was restored from the daily backup). These rules exist so that never happens
again:

1. **Every** script, one-liner, REPL or live check that imports `personalbb_worker` runs through the sandbox helper:
   ```
   python scripts/pbb_sandbox.py -c "from personalbb_worker import connectors; print(connectors.test('bcb'))"
   python scripts/pbb_sandbox.py path/to/check.py
   ```
   It points `PERSONALBB_STATE_DIR` / `PERSONALBB_DATA_DIR` at a throwaway dir under `%LOCALAPPDATA%\PersonalBB-Dev`,
   refuses to run if they resolve into the real folder, and deletes the dir afterwards (`--keep NAME` to reuse one).
   If you can't use it, set both variables to a `PersonalBB-Dev` path **before the import** and assert
   `"PersonalBB-Dev" in str(config.STATE_DIR)` right after it.
2. Unit tests are already safe: `scripts/wt.ps1 test` / `verify` (pytest + xdist, `docs/testing.md`) or
   `python -m unittest discover -s sidecar/tests -t sidecar/tests` (PYTHONPATH=sidecar/src) — every test module imports
   `_isolation` before anything that is not stdlib, which pins temp dirs (`test_isolation_env` enforces it), and
   `sidecar/tests/conftest.py` gives each parallel worker its own. Keep that first import in new test files.
3. Dev servers only through `scripts/dev.ps1` or the `*-test-*` entries of `.claude/launch.json`. A test worker sets
   **both** `PERSONALBB_STATE_DIR` and `PERSONALBB_DATA_DIR` to `PersonalBB-Dev` dirs, plus `PERSONALBB_PROFILE=test`
   (or `dev`). With a profile set, the worker refuses to start if either dir is inside the real
   `%LOCALAPPDATA%\PersonalBB`, including the same folder spelled `\\?\…`, `\\?\Volume{…}\…` or `\\localhost\C$\…`,
   and any device path it cannot map to a drive. `dev.ps1` uses `PersonalBB-Dev\data\shared` (a dev-only,
   re-downloadable cache shared by all checkouts) and `PersonalBB-Dev\state\<folder>-<hash of the full path>-slotN`;
   Claude's isolated test workers use their own `test-<agent>` data dir. Ports: installed app **1420 / 18100**;
   `dev.ps1` slots 1431-1432 / 18111-18112 (`dev.ps1 env -Slot N` prints them); agent and test instances
   1440-1459 / 18140-18159. Never start a worker or UI on the user's ports **1420 / 18100**, and never script the
   user's browser tab there.
4. The real folders are **read-only for Claude**: no writes, no deletes, no `VACUUM`, no restore — unless the user
   asks in this conversation. When the user asks for an inspection, open SQLite with
   `sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)`. If the file may be damaged or is 0 bytes, copy it
   together with its `-wal`/`-shm` and open the copy (even `mode=ro` deletes the `-wal` of an empty main file). When something looks wrong, stop and tell the
   user before acting.
5. **Sub-agent briefs must repeat rules 1–4 and 6** (paste this section or point to this file) and name the agent's own
   `PersonalBB-Dev\state\test-<agent>` dir. Agents delete their test dirs when done.
6. **Keys follow the same split.** With a profile set (`dev`/`test`, so also `pbb_sandbox.py` and the unit tests)
   `secrets.py` never reads the real Credential Manager target `PersonalBB/<NAME>`, the account vault, plain
   env vars (a `setx` key lands in every process) or HKCU\Environment. It reads only `PersonalBB-Dev/<NAME>` (what
   `secrets.put` writes there) or `PERSONALBB_TEST_<NAME>`; no key = "sem chave de teste". To run a live check,
   store a *test* key (free tier, not the real one) in one of those. Installed app unchanged.
7. Never print or log API keys, the SEC user agent or account data; never send them anywhere but their own provider.

### If the real database is damaged
Runbook: `docs/recovery.md`. Only with the user's go-ahead in this conversation and PersonalBB closed (every window):
`python -m personalbb_worker.backup restore YYYY-MM-DD` (installed app: its bundled `python\python.exe`). It works
whether `personalbb.sqlite` is healthy, malformed, empty or missing, and refuses while anything listens on the worker
port (or the window holds its worker lock). It checks the backup read-only (quick_check, expected tables), copies it
to a checked, fsynced temp file in `state\`, then **moves** `personalbb.sqlite`, `-wal`, `-shm` and `-journal` unread
into `state\backups\pre-restore-<UTC time>\` (never deleted, never vacuumed) and renames the copy into place. Any
failure, Ctrl+C included, leaves the backup and the previous files intact and prints which file is where and the
recovery steps (exit 1). To undo a restore, see "Undo a restore" in the runbook. Never open the damaged original with
SQLite in place (closing a connection to a malformed file deletes its `-wal`/`-shm`): copy the `pre-restore-…`
folder elsewhere and inspect the copy with `mode=ro`. The worker rebuilds cached public data itself.

## 2. Working in this repo

- **One worktree and one branch per session (user decision, 2026-11-23).** `C:\Users\hypir\PersonalBB\repo` is the
  *primary checkout*: it stays on `main` and is where work lands, not where sessions edit. Every working session
  (Claude or human) creates its own worktree with `scripts/wt.ps1` and works only there:
  ```
  powershell -File scripts\wt.ps1 new <name>      # ..\worktrees\<name> on branch wip/<name>, node_modules linked
  powershell -File scripts\wt.ps1 list            # who is where, ahead/behind main
  powershell -File ..\worktrees\<name>\scripts\wt.ps1 land   # rebase on main, verify, fast-forward main
  powershell -File scripts\wt.ps1 remove <name>   # after landing; unlinks node_modules first, never deletes them
  ```
  Use `wt.ps1`, not other worktree creators (`git worktree add`, Claude/T3 worktree options): it links
  `node_modules` (junctions; never delete through them, `remove` unlinks first) and its folder name gives the worktree
  its own dev state dir via `dev.ps1`. Commits on your `wip/<name>` branch, like every commit, need the user's ask;
  `land` moves `main` (so it is a commit to main: only when the user asks), and pushing is separate and also only on
  request. Conflicts in shared files (app.py ROUTE_MODULES, connectors.py, command.ts, functions/index.ts, styles.css,
  README) are resolved at rebase time in your worktree; keep edits to them small and append rather than rewrite.
  Sessions that were already editing the primary checkout before 2026-11-23 finish there under the old rules
  (re-read shared files right before editing, commit only own hunks through a private `GIT_INDEX_FILE`), then move to
  worktrees.
- `BACKLOG.md` is the shared plan: claim an item (owner + date) before starting. Claims and status are edited **only in
  the primary checkout's `BACKLOG.md`** (that is the copy every session reads), never on a `wip/` branch — `land`
  refuses a branch that changes it.
- **Gate before `main` and before a push:** `wt.ps1 verify` runs the full Python unit suite (in parallel on pytest-xdist,
  about 1.5 min; one-time setup and the `wt.ps1 test` edit loop in `docs/testing.md`), `tsc --noEmit` and the UI unit
  tests (alongside it). Tests must not depend on what other modules ran before them (`docs/testing.md`). `land` runs it on the rebased branch; the `pre-push` hook (`.githooks/`, enabled with
  `git config core.hooksPath .githooks`) runs it on each pushed commit in a throwaway worktree. Never bypass it
  (`--no-verify`) unless the user says so. This replaces cloud CI, which commits skip with `[skip ci]`.
- Sub-agents work inside their lead's worktree: they create only new files (own module, tests, `functions/*.ts`), do
  not edit shared files, and report the wiring lines for the lead to add. A sub-agent that must change shared code
  gets its own `wt.ps1` worktree from the lead instead.
- Worker: Python stdlib is the **default, not a rigid rule**; third-party libraries (pydantic, numpy, pandas, scipy,
  statsmodels…) are **allowed** since 2026-11-09 (user decision) under the rules in section 3 — but **always ask the
  user before adding any new dependency** (see section 3). UI: TypeScript; functions
  auto-register from `apps/desktop/src/functions/*.ts`; design for the two themes with the tokens of
  `apps/desktop/src/design/tokens.css` and the kit classes (contract: `docs/ui-design-system.md`; the old `--bb-*`
  tokens were removed on 2026-11-11).
- ASK exposure policy (`sidecar/src/personalbb_worker/ai_exposure.py`): the assistant reads only routes, tables and
  kv namespaces classified there — `public` (always), `personal` (only with the ASK → Ajustes opt-in), `never`
  (secrets, account, settings, diagnostics, side-effect jobs). **Unclassified = refused**, and `test_ai_exposure`
  fails until every registered GET route and every table of a fresh database has a class. When you add a GET route,
  add its pattern to `ROUTES` (plus `PUBLIC_WHEN` / `SIDE_EFFECT_WHEN` / `REDACT` when parameters or marks in the
  result change the class); a new table goes into `TABLES`, a kv namespace the model may read into `KV`. Anything
  the user wrote, or derived from the ledger, a watch list, a user-chosen universe or a saved definition, is personal.
- The same guard tests cover the other registries: a new table, index or `ALTER` goes into `schema.CATALOGUE`
  (`test_schema_catalogue`; own SQLite files declare `OWN_DATABASE`); a new contracted route into `manifest.FLOWS`
  (`test_manifest_flows`); a new `sources/*.py` module or connector into `sources_inventory.py`, then regenerate
  `docs/sources.md` (`test_sources_inventory`). See docs/contracts.md, schema-compat.md, manifests.md, sources.md.
- Commit only when the user asks; every commit message starts with `[skip ci]` unless the user asks for CI. In a
  shared checkout (the primary one, during the transition), commit only your own hunks through a private index.

## 3. Third-party Python libraries (decision of 2026-11-09)

The user allows external libraries in the worker (pydantic, numpy, pandas, scipy, statsmodels, matplotlib and similar;
wheels are bundled in the installer, decision D1). Plan and
mechanics: `docs/openbb-implementation-plan.md` §1.

> **Warning (user, 2026-11-10): stdlib-only does not need to be applied stiffly, but the user must ALWAYS be asked
> before a new dependency is included.** When a library is clearly the better tool (it saves a large or risky rewrite),
> propose it with a one-line justification, its size and license, and wait for an explicit yes in the conversation.
> This applies to every new dependency — Python wheels, npm packages, Rust crates, dev/test tools — and to an earlier
> approval only for the library it named. Never add one silently or on your own judgment; a sub-agent that needs one
> stops and reports it to the lead, who asks the user.

Mechanically, a Python library can only ship once Phase 0 of that plan has landed (`personalbb_worker/packs.py`
exists); until then an approved library waits for packs (or the approval includes doing Phase 0 first). After it lands:

1. **Every dependency ships with the product.** It must be listed, pinned with hashes, in the packs lock file and its
   wheel must go into the installer's wheelhouse (`scripts/package.ps1`). No library that only works on a developer's PC.
2. **Detect, then prompt.** The worker checks whether the library is importable (system Python in a source checkout,
   the per-user packs folder when installed). If it is missing the user is asked to install it; **nothing is downloaded
   or installed silently.** The installer prompt is shown by the UI, never by a worker thread blocking on input.
3. **Lazy and optional.** Import third-party modules only inside the function that needs them, through
   `packs.require("<pack>")`; never at module top level (a missing pack must not stop the worker from booting, and the
   existing stdlib functions must keep working). The UI shows "needs <pack> (≈ N MB) — Install" for the functions that
   need it.
4. **Tests:** a test that needs a pack uses `skipUnless(packs.available(...))`; CI has one job without packs (the boot
   guard: every route module imports) and one with them. Test and sandbox runs set `PERSONALBB_PACKS_DIR` to a
   throwaway dir like the state dirs (section 1), and the packs installer never touches the real folder from Claude.
5. **Supply chain:** versions pinned and hash-checked (`--require-hashes`, wheels only, PyPI only); license listed in
   `docs/dependencies.md`; adding a dependency is a BACKLOG item with a one-line justification (what stdlib could not do), created only after the
   user approved it.
6. Prefer stdlib when the formula is short (the existing ADF, GARCH, optimiser stay as they are); use a library where
   rewriting it would cost more than the dependency (regression diagnostics, Johansen, schema validation).
