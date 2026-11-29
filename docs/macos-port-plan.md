# macOS port: plan for an orchestrator session

Written 2026-11-23 from the code at `56a5f02` (main). Audience: a Claude orchestrator running in a clone of this
repository on the user's MacBook, and the sub-agents it starts. Goal: PersonalBB runs as a native, installable macOS
app with the same features as on Windows, **without changing anything for the Windows build**.

Not in scope here: syncing personal data between machines and the off-site backup (separate plan), the Excel add-in on
Mac (`excel/PersonalBB.bas` uses `MSXML2`/`WinHttp` COM objects; decide later), the Windows installer.

---

## 0. Prompt to give the orchestrator

> You are the orchestrator for the macOS port of PersonalBB. Read `CLAUDE.md`, then `docs/macos-port-plan.md` end to
> end, before any other action. Work milestone by milestone in the order of section 4, respecting the gates in
> section 3 (questions only the user can answer: ask them, do not pick for the user). Claim each milestone in
> `BACKLOG.md` (owner + date) before starting it. Every sub-agent brief repeats section 2 of this plan and
> CLAUDE.md §1 rules 1–4 and 6, names the agent's own `PersonalBB-Dev/state/test-<agent>` dir, and gives the
> milestone's acceptance criteria. Choose model/effort per agent: Opus/high for M0 and M3 (safety and process
> lifecycle), Sonnet/medium for M1, M2, M6, M7, Haiku or Sonnet/low for mechanical edits. Do not commit unless the user
> asks; when they do, follow section 2.5. Report at the end of each milestone: what changed (files), what was
> verified and how, what is still open.

---

## 1. What the code does today (facts the plan relies on)

The worker already runs on POSIX: CI runs the unit tests on `ubuntu-24.04` (`.github/workflows/ci.yml`). The
Windows-only parts are concentrated in paths, the Tauri shell, packaging and a few worker shims.

| Area | Where | Today | On macOS |
|---|---|---|---|
| Data folders | `sidecar/src/personalbb_worker/config.py:6` | `LOCALAPPDATA`, falling back to `~/AppData/Local` | Would create `~/AppData/Local/PersonalBB` on a Mac — wrong |
| Same, in the sandbox | `scripts/pbb_sandbox.py:23-24` | `LOCALAPPDATA`, falling back to `~/.local/share` | **Disagrees with config.py**: the sandbox's "real folder" check guards a different folder than the worker uses |
| Same, in native builds | `scripts/build-native.ps1` | falls back to `~/.local/share` | Third spelling |
| Shell log folder | `apps/desktop/src-tauri/src/main.rs` `log_path()` | `app_local_data_dir().parent()/PersonalBB/logs` | Resolves to `~/Library/Application Support/PersonalBB/logs` — a fourth location |
| Real-folder guard | `config.py` `inside_real_root`, `guard_profile` | Windows aliases (`\\?\`, `\\localhost\C$`), `normcase` | On macOS `normcase` does nothing but APFS is **case-insensitive** by default: `personalbb` and `PersonalBB` are the same folder; `/var` → `/private/var` symlinks; the `samefile` fallback only works when the real folder exists |
| API keys | `secrets.py:101` | Credential Manager on Windows | **Keychain already implemented** (`security` tool); `PersonalBB-Dev/<NAME>` target for isolated runs — verify, do not rewrite |
| Device id | `license.py:80` `machine_id()` | Windows `MachineGuid` | Falls back to `hostname|user`; macOS hostnames change with the network (`MacBook-Pro.local`, DHCP names) → the same Mac would register as new devices |
| Packs | `packs.py:123-133` | `interpreter_tag()` hard-codes `win_amd64`; installs refused off Windows | Packs unavailable on Mac until M6 (functions needing them show "needs <pack>") |
| Packs lock | `packs.py:320-335` | `msvcrt` on Windows, `fcntl` elsewhere | OK |
| Process check | `notebook.py:190-212` | `kernel32` on Windows, `os.kill(pid, 0)` elsewhere | OK |
| Native kernels | `sidecar/native` (PyO3, abi3 ≥ 3.12) | `build-native.ps1` → `_pbbnative.pyd` | Builds as `.abi3.so`; the README says so; the script is PowerShell |
| Worker launch | `main.rs` `worker_command()` | release: `resources/python/python.exe`; `PYTHONPATH` ignored by the embeddable Python's `._pth` | Needs `python/bin/python3` and its own path setup |
| Start lock | `main.rs` `try_lock()` | temp file opened with `share_mode(0)` (exclusive) | Opens fine twice on macOS: **no lock at all** |
| Worker dies with the shell | `main.rs` `bind_to_shell()` | Job Object, kill-on-close | No-op: a crashed shell leaves the worker running on 18100 |
| Kill an old worker | `main.rs` `kill_listener()` | `netstat` / `tasklist` / `taskkill` | Commands do not exist |
| Window chrome | `tauri.conf.json` `decorations: false`; `titlebar.ts`, `windows.ts`, `shell/topbar.ts` | Custom min/max/close, DWM square corners | Mac users expect the traffic lights at top left |
| Shortcuts | `apps/desktop/src` | 28 `ctrlKey` checks, 21 `metaKey` | Ctrl vs Cmd to be decided (gate G5) |
| Bundled Python | `scripts/package.ps1` | python.org *embeddable* zip | **No embeddable build exists for macOS** (gate G3) |
| Installer | `tauri.conf.json` `bundle.targets: ["nsis"]` | NSIS | `.app` + `.dmg`, signed and notarised (gate G2) |
| Updates | `tauri.conf.json` `plugins.updater`; `scripts/publish-release.ps1:39` | Feed entry `windows-x86_64` only | Needs `darwin-aarch64` (and `darwin-x86_64` if Intel) entries, same minisign key |
| Dev servers | `scripts/dev.ps1`, `.claude/launch.json` | PowerShell | No `pwsh` on a Mac by default (gate G4) |
| CI | `ci.yml` | Ubuntu + Windows jobs | No macOS job (gate G6) |

---

## 2. Rules for this port (repeat in every sub-agent brief)

### 2.1 The user's data, on a Mac

CLAUDE.md §1 applies unchanged; only the folder names differ. Until M0 lands, treat **all** of these as the user's
real folders (read-only, never a dev/test target): `~/Library/Application Support/PersonalBB`,
`~/AppData/Local/PersonalBB`, `~/.local/share/PersonalBB`. Dev/test state goes under
`~/Library/Application Support/PersonalBB-Dev/state/test-<agent>` (or the location M0 settles on), deleted when the
agent is done. Every Python that imports `personalbb_worker` runs through `python3 scripts/pbb_sandbox.py`, with the
`PersonalBB-Dev` assertion. If the PC's installed app or a Windows session is mentioned: never touch it from the Mac.

### 2.2 Ports

Same table as CLAUDE.md §1 rule 3: never use 1420 / 18100 (reserved for the installed app, on the Mac too once it is
installed); agents and test instances use 1440-1459 / 18140-18159 with `PERSONALBB_PROFILE=test`.

### 2.3 Windows must not change

Every edit keeps the Windows behaviour bit for bit: platform code goes behind `sys.platform == "darwin"` /
`#[cfg(target_os = "macos")]` / a `tauri.macos.conf.json` overlay, never by editing the Windows branch. Paths on
Windows stay `%LOCALAPPDATA%\PersonalBB` and `PersonalBB-Dev`. A change to shared code (config.py, main.rs, titlebar)
lists in its report why Windows is unaffected. The Windows side is verified by the user's Windows sessions or the CI
Windows job (gate G6); say which checks are still owed.

### 2.4 Dependencies

CLAUDE.md §3: **ask the user before any new dependency** — Python wheel, npm package, Rust crate, Homebrew formula,
dev tool (PowerShell 7, create-dmg, …), downloaded runtime (python-build-standalone). One line: what, why stdlib or
the existing tree cannot do it, size, licence. A sub-agent that needs one stops and reports to the orchestrator, who
asks the user. Prefer what is already there: Rust std (`File::try_lock` is stable since Rust 1.89), `libc` calls via
`extern "C"`, macOS command-line tools (`security`, `ioreg`, `lsof`, `codesign`, `xcrun notarytool`, `hdiutil`).

### 2.5 Shared repository

Other sessions (on the Windows PC) edit the same repo. `git pull --rebase` before starting a milestone; re-read shared
files (`config.py`, `main.rs`, `tauri.conf.json`, `titlebar.ts`, `README.md`, `BACKLOG.md`) right before editing them;
append rather than rewrite. Commits only when the user asks, message starting with `[skip ci]` unless the user asks
for CI, only this port's hunks, built with a private `GIT_INDEX_FILE`.

### 2.6 Machine load

Ask before heavy runs (full release builds, notarisation, many workers). Prefer `cargo check`, `tsc --noEmit`, the
unit tests, one test worker.

---

## 3. Gates: decisions only the user can make

Ask these as each becomes relevant (G1-G4 before M1 finishes). Recommendations in italics.

| # | Question | Needed by | Options |
|---|---|---|---|
| G1 | Which Macs must run it? | M4, M5 | *Apple Silicon only (arm64)*; or universal (arm64 + Intel), doubling native and Python builds |
| G2 | Apple Developer Program (US$ 99/year)? | M5 | *Yes*: Developer ID signing + notarisation, silent updates. No: ad-hoc signing, every install and update needs right-click → Open / `xattr -d com.apple.quarantine`, and the in-app updater is fragile |
| G3 | Python runtime to bundle | M4 | *python-build-standalone (`install_only` build, pinned + SHA-256; new dependency, MPL-2.0/PSF, ≈ 45-60 MB unpacked)*; or python.org framework installer relocated by hand (fragile, more work) |
| G4 | Dev scripts on Mac | M1 | *POSIX `scripts/dev.sh` and `scripts/build-native.sh` mirroring the `.ps1` (no dependency)*; or install PowerShell 7 and make the `.ps1` cross-platform (new dev tool) |
| G5 | Shortcuts and window chrome | M3 | *Cmd where Windows uses Ctrl, native traffic lights with the app's own top bar beside them*; or keep Ctrl and the custom buttons |
| G6 | macOS CI | M5 | *One macOS job on manual trigger (release only)*; macOS runner minutes cost ≈ 10× Linux on private repos; or build releases on the MacBook |
| G7 | Does the Excel add-in matter on Mac? | later | *Not now* |

---

## 4. Milestones

Order: **M0 → (M1 ∥ M2) → M3 → M4 → M5**; M6 and M7 when their inputs exist. One agent per milestone unless stated.

### M0 — One source of truth for folders, and the guard on macOS  *(blocking; Opus/high)*

Before anything else runs on the Mac, the four disagreeing spellings (section 1) become one.

- New module `sidecar/src/personalbb_worker/paths.py` (stdlib, **no import of config**, safe for `secrets.py` and
  scripts): `local_base()` → Windows `%LOCALAPPDATA%` (unchanged), macOS `~/Library/Application Support`, Linux
  `$XDG_DATA_HOME` or `~/.local/share`; `real_root()`, `dev_root()`.
- `config.py`, `scripts/pbb_sandbox.py`, `sidecar/tests/_isolation.py` (check it), `scripts/build-native.ps1`
  default target dir use it. `main.rs` `log_path()` resolves to the same `real_root()/logs` on every OS.
- Guard on macOS: compare paths case-insensitively when the volume is case-insensitive (`os.path.normcase` does not;
  use `.casefold()` on darwin, or probe the volume), resolve symlinks (`/var` ↔ `/private/var`, `~` through symlinked
  homes), keep the `samefile` check, and **fail closed**. Also refuse when a dev/test dir is inside any of the legacy
  spellings in 2.1.
- One-time migration: if a Mac already has data in `~/AppData/Local/PersonalBB` (only possible if someone ran the
  worker without a profile), do **not** move it; log a warning that names both folders and tell the user.
- Tests in `sidecar/tests` (they run on Linux in CI too): guard refuses `PersonalBB`, `personalbb`, `PERSONALBB`,
  symlinked and `..` spellings on darwin; Windows tests unchanged and still pass.
- Update CLAUDE.md §1 with the macOS paths (append a "macOS" paragraph; do not rewrite the Windows text).

**Done when:** on the Mac, `python3 scripts/pbb_sandbox.py -c "from personalbb_worker import config; print(config.STATE_DIR)"`
prints a `PersonalBB-Dev` path under `~/Library/Application Support`, the sandbox refuses a state dir set to any
spelling of the real folder, the full unit-test suite passes on the Mac and on Linux, and no Windows path changed.

### M1 — Dev loop on the Mac  *(Sonnet/medium; needs G4)*

- Toolchain check (report, do not install without asking): Xcode Command Line Tools, rustup/cargo, Node + pnpm
  versions matching `package.json`, a python.org or Homebrew Python 3.13.
- `scripts/dev.sh` (worker, web, `env -Slot N`; same slots, ports, `PersonalBB-Dev/state/<folder>-<hash>-slotN`
  naming and `PERSONALBB_PROFILE=dev` as `dev.ps1`) and `scripts/build-native.sh` (writes `_pbbnative.abi3.so`, same
  smoke test). `.claude/launch.json`: add `*-mac` entries next to the existing ones.
- Unit tests: `PYTHONPATH=sidecar/src python3 -m unittest discover -s sidecar/tests -t sidecar/tests` green; any
  Windows-only test skips with a reason instead of failing. Same run with the native module built (parity tests).
- Frontend: `tsc --noEmit`, the existing UI tests, `vite` dev server on a test port.

**Done when:** a test worker (18140+) and the web UI (1440+) run from the Mac, panels load with fixtures
(`PERSONALBB_MODE=fixtures`), unit tests pass with and without `_pbbnative`.

### M2 — Worker shims  *(Sonnet/medium; parallel with M1)*

- `license.machine_id()` on darwin: `IOPlatformUUID` from `ioreg -rd1 -c IOPlatformExpertDevice`; fall back to the
  current string. Unit test with a stubbed `ioreg` output.
- `secrets.py` Keychain branch: exercise read/write/delete on the `PersonalBB-Dev/<NAME>` target only; confirm the
  value never reaches argv-visible process listings longer than the `security` call, or move it to stdin if the tool
  allows; no real `PersonalBB/<NAME>` access.
- Sweep for remaining Windows assumptions: `python.exe` in user-facing text (`mcp.py`, `mcp_server.py`), `explorer`,
  backslash paths in messages, `os.startfile`, `USERNAME`, `\r\n`, file locking, `os.replace` over open files.
  `grep -rn "win32\|os.name\|windll\|winreg\|msvcrt\|LOCALAPPDATA" sidecar/src` is the starting list.
- `backup.py` restore: the "refuses while anything listens on the worker port" check works on macOS.

**Done when:** every hit of the grep is either correct on macOS or behind a platform branch, with a test where one is
practical.

### M3 — Tauri shell on macOS  *(Opus/high; after M1; needs G5)*

All in `apps/desktop/src-tauri/src/main.rs` (and `updates.rs` where the same patterns appear), macOS branches only:

- `worker_command()`: release interpreter path for the bundle chosen in M4; set `PYTHONPATH`/`PYTHONHOME` as that
  runtime needs (no `._pth` on macOS).
- `try_lock()`: a real exclusive lock (`File::try_lock`, Rust ≥ 1.89, or `flock` through `extern "C"`), not
  inherited by the child (`O_CLOEXEC` is the std default).
- `bind_to_shell()`: macOS has no Job Objects. Make the worker exit when the shell dies — e.g. the shell passes its
  pid (`PERSONALBB_PARENT_PID`) and the worker exits when `os.getppid()` changes, or the shell keeps the child's
  stdin open and the worker exits on EOF. Python side behind the env var, so Windows is unaffected.
- `kill_listener()`: `lsof -nP -iTCP:<port> -sTCP:LISTEN -Fpc`, kill only a `python*` image, same rules as Windows.
- Window chrome via `src-tauri/tauri.macos.conf.json` (merged by Tauri over `tauri.conf.json` on macOS only):
  `titleBarStyle: "Overlay"`, hidden title, traffic lights; `titlebar.ts` / `windows.ts` hide the custom
  min/max/close on macOS and leave room for the traffic lights; popped-out windows the same. Follow
  `docs/ui-design-system.md` and both themes.
- Shortcuts per G5: one helper (e.g. `isPrimaryMod(e)` = `metaKey` on macOS, `ctrlKey` elsewhere) used by the 28
  `ctrlKey` sites; do not change Windows behaviour.
- App lifecycle: closing the main window ends the app (current rule) — keep it; Cmd+Q quits cleanly and stops the
  worker.

**Done when:** `cargo check` clean on both targets you can build; a debug shell on the Mac starts and stops its test
worker, a killed shell (`kill -9`) leaves no worker behind, a second shell does not start a second worker, windows
look native, shortcuts behave per G5.

### M4 — Bundled Python and the packaged app  *(Sonnet/medium; needs G1, G3)*

- Fetch the chosen runtime (pinned version, SHA-256 checked, cached under `PersonalBB-Dev`), unpack into
  `src-tauri/python` (macOS build), strip tests/idle/tkinter if safe, add the worker path.
- Build `_pbbnative.abi3.so` for the G1 architectures (`lipo` for universal) and place it with the bundled worker.
- `scripts/package.sh`: the macOS twin of `package.ps1` — same resource layout (`sidecar/personalbb_worker`,
  `python`, `sidecar/packs`), version checks, size report; `tauri build --bundles app,dmg` with the macOS overlay
  config. NSIS config untouched.
- First-run test on the Mac **as a fresh user** (a second macOS user account, or a clean `HOME`): installs, signs in,
  creates `~/Library/Application Support/PersonalBB`, keys in Keychain under `PersonalBB/<NAME>`. Note: this is the
  first time a real folder exists on the Mac — from here on CLAUDE.md §1 rule 4 applies to it.

**Done when:** a `.dmg` installs an app that starts, signs in and runs the main panels on a Mac without Python,
Rust or Node installed.

### M5 — Signing, notarisation, updates, release  *(Sonnet/medium; needs G2, G6)*

- Hardened runtime; entitlements the embedded Python needs (likely
  `com.apple.security.cs.disable-library-validation` so packs installed later under the user's folder can load, and
  `allow-unsigned-executable-memory` only if a library proves it needs it — test, do not add by default).
- `codesign` every Mach-O inside the bundle (Python dylibs, `.so` modules, `_pbbnative`) inside-out, then the app;
  `xcrun notarytool submit --wait`; `xcrun stapler staple`. Credentials only from the Keychain / CI secrets; never in
  files or logs (CLAUDE.md rule 7).
- Updater: produce `.app.tar.gz` + `.sig` with the existing minisign key; extend `publish-release.ps1` (or a sh twin)
  to add `darwin-aarch64` (and `darwin-x86_64`) to `latest.json` without touching the `windows-x86_64` entry. Test
  an update from version N to N+1 on the Mac.
- CI per G6.

**Done when:** a downloaded `.dmg` opens with no Gatekeeper warning (if G2 = yes), and the in-app updater moves an
installed Mac app to a newer published version.

### M6 — Packs on macOS  *(Sonnet/medium; later)*

`packs.interpreter_tag()` per platform (`cp313-macosx_11_0_arm64` etc.), `install_supported()` accepts the macOS
target, `sidecar/packs/packs.lock` gains macOS wheels with hashes (`scripts/lock_packs.py`), a wheelhouse build for
macOS, `test_with_packs.py` on the Mac. Same rules as CLAUDE.md §3 (no new libraries; only new platform wheels of
already-approved ones — still tell the user the size).

### M7 — Docs  *(Haiku or Sonnet/low; alongside each milestone)*

README (install on macOS, requirements), `docs/recovery.md` (paths and the restore command on macOS: the bundled
`python/bin/python3`), `docs/updates.md`, `docs/packs.md`, `docs/dependencies.md` (anything approved under 2.4),
`docs/account-vault-sync.md` §3 (Keychain instead of Credential Manager), CLAUDE.md macOS paragraph (from M0).

---

## 5. Risks to watch

- **Safety first:** M0's guard is what stops a Mac session from writing into the user's data once the app is installed
  there. Do not let later milestones start before it is merged and tested.
- **Shared code regressions on Windows** (config.py, main.rs, titlebar): call out every such change for a Windows
  check.
- **Library validation and quarantine** are the usual reasons a signed Python app fails only after download: test the
  `.dmg` from a browser download, not only from the build folder.
- **Device registration:** without M2's stable machine id, every network change on the Mac uses a device slot.
- **Rosetta:** an arm64 app with an x86_64 Python (or the reverse) runs slowly or fails to load `_pbbnative`; keep
  architectures consistent per G1.
