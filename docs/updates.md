# In-app updates

BACKLOG AU-1. The installed app checks for a new version at start and every 6 h, downloads it in the background,
checks its signature and then shows **Restart to update**. Nothing is installed until the user clicks it.

## How it works

| Piece | Where |
|---|---|
| Feed | `https://github.com/DrackFR/PersonalBB-releases/releases/latest/download/latest.json` (public repo, installers only; the code repo is private) |
| Check, download, signature check | `tauri-plugin-updater` in the shell, `apps/desktop/src-tauri/src/updates.rs` (commands `update_check`, `update_state`, `update_install`) |
| Trust | minisign public key in `tauri.conf.json` → `plugins.updater.pubkey`; `requireSignedVersion: true` binds every signature to its version (no replay of an old installer as a "newer" one) |
| Strip in the UI | `apps/desktop/src/update.ts`: "Downloading version X… 42%" → "Version X ready · Restart to update · Later" |
| Install | the shell stops its worker and any PersonalBB worker on 18100 (the installer must overwrite `python\` and the sidecar), runs the NSIS installer with `/P /UPDATE /R` (passive: a small progress window, no questions) and exits; the installer reopens PersonalBB. User data in `%LOCALAPPDATA%\PersonalBB` is not touched by the installer |
| Fallback | when the updater is off (debug builds, no public key, `PERSONALBB_NO_UPDATER=1`, plain browser) or the feed fails, the old banner from USERS → Release (`/api/app/info`) with a "Download ↗" link |

## One-time setup: the signing key

The private key signs every update; anyone holding it can ship an update to every installed copy. Generate it once,
keep it outside the repo, back it up (if it is lost, installed copies can only be updated by a manual install of a
build carrying a new public key):

```
cd apps\desktop
node node_modules\@tauri-apps\cli\tauri.js signer generate -w %USERPROFILE%\.tauri\personalbb-updater.key
```

Choose a password; put it in `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` in the shell you build from. Then paste the
content of `personalbb-updater.key.pub` into `tauri.conf.json` → `plugins.updater.pubkey` and commit that (the public
key is not a secret). The key was generated on 2026-11-17 and its pubkey is set; `package.ps1` refuses to build when the `.pub` file and `tauri.conf.json` disagree.

## Releasing a version

1. Bump the version in **all four** places: `apps/desktop/src-tauri/tauri.conf.json`, `apps/desktop/src-tauri/Cargo.toml`,
   `apps/desktop/package.json`, `sidecar/src/personalbb_worker/__init__.py` (`package.ps1` refuses when they differ).
2. `powershell -File scripts\package.ps1 -Notes "What changed"`: builds the installer, `<installer>.sig`,
   `latest.json` and the setup window `PersonalBB-Setup-<version>.exe` in
   `%LOCALAPPDATA%\PersonalBB-Dev\slots\1\cargo\release\bundle\nsis`.
3. `powershell -File scripts\publish-release.ps1` (or `-Draft` to check on GitHub first): creates release
   `v<version>` in DrackFR/PersonalBB-releases with those four files. Installed copies pick it up within 6 h, or at
   their next start.
4. Copies installed before the updater existed (0.1.0) only know the banner: publish the same version once in
   USERS → Release with the **PersonalBB-Setup** link so they can install it by hand; from then on they update in-app.

## Setup window (BACKLOG AU-2)

`PersonalBB-Setup-<version>.exe` (`apps/setup`) is the file people download. It is a small Tauri app in the app's
design (dark/light from Windows, Portuguese/English from Windows) with the NSIS installer embedded at build time, and it
runs that installer silently underneath (`/S`, `/NS` without the desktop shortcut, `/D=<folder>`):

| Screen | What it does |
|---|---|
| Options | Detects an existing install in the registry (`HKCU\…\Uninstall\PersonalBB`): **Install** (new: folder + Browse, desktop shortcut), **Update** (older version: same folder, locked), **Reinstall** (same version), or "a newer version is already installed" (no install, only **Open PersonalBB**). Warns when PersonalBB is open (the installer closes it). Refuses the data folders (`state`, `data`, `backups`) as targets |
| Progress | Bytes written into the install folder against the size package.ps1 measured; closing the window is blocked meanwhile |
| Done / Error | **Open PersonalBB** (automatic when "Open when done" is on), or the reason (installer exit code, antivirus block, …) with **Try again** |

**PBQuant Desktop (optional).** The options screen offers "Install PBQuant Desktop too" (off by default) when the
installer carries the pack wheels (`package.ps1` sets `PBB_SETUP_PACKS_BUNDLED=1` unless `-NoPacks`); the extra space
shown is the manifest's `size_mb.disk` of `pbquant` plus any required pack not yet installed (`analysis`). If it is
already installed the screen says so and does nothing; a `-NoPacks` build shows it disabled with how to install it
later. After PersonalBB itself is installed, the setup runs the app's own Python,
`python\python.exe -I -X utf8 -m personalbb_worker.packs install <pack> --source wheelhouse --yes`, for `analysis` (if
missing) and then `pbquant`: hidden, without inheriting `PERSONALBB_*` / `PYTHON*`, with a 35-minute limit per pack and
a **Skip** button (the process tree is killed; the packs folder stays consistent and the next install cleans
leftovers). A failure never fails the setup: the done screen says PersonalBB is installed and PBQuant Desktop could not
be installed now (the reason in one line: another window installing, incomplete wheelhouse, disk full, timeout…), and
that it can be installed later with `BQNT` or SOURCES → Packs. "Open PersonalBB when done" waits for this step and does
not auto-open after a packs failure. Not exercised yet: the real NSIS flow with this step (it was rehearsed against a
throwaway packs folder only).

So the same file installs on a new computer and updates an existing install by hand; the data in
`%LOCALAPPDATA%\PersonalBB` is never touched. The in-app updater keeps using the NSIS installer directly.
The window's pure logic is unit-tested with `rustc --edition 2021 --test apps/setup/src-tauri/src/logic.rs`.

## Testing

Never install a test build over the user's app, and never point one at port 18100. The updater can be exercised in
a debug shell on the test ports with `PERSONALBB_UPDATER_TEST=1` and a build-time `TAURI_CONFIG` that sets a
throwaway public key, a local feed (`dangerousInsecureTransportProtocol: true`) and `build.devUrl` on 1440-1459.
