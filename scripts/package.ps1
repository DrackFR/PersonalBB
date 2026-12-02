<#
.SYNOPSIS
  Builds the PersonalBB Windows installer (NSIS .exe) with the embeddable Python bundled, so the target PC
  needs no Python. The installed app asks for username + personal key once per computer (Supabase accounts).

  1. Embedded Python: downloads python-<ver>-embed-amd64.zip from python.org once (verified by SHA-256),
     unpacks it into apps\desktop\src-tauri\python and points its ._pth at the bundled worker.
  2. Removes __pycache__ from the worker sources (only .py files are shipped).
  2b. Builds the Rust kernels (scripts\build-native.ps1: sidecar\native → personalbb_worker\_pbbnative.pyd, shipped
      with the worker folder), checks that they load in the embedded Python and signs them when signing is on.
      -NoNative skips the build (the app then runs the pure-Python kernels; an existing .pyd ships as it is).
  3. tauri build (Vite production build + Rust release build) with Cargo output in the shared slot
     %LOCALAPPDATA%\PersonalBB-Dev\slots\1\cargo (the same slot dev.ps1 uses; refuses while it is busy).
  4. Optional code signing (Authenticode, signtool) of the app exe and the installer when a certificate is
     configured; skipped silently otherwise. No certificate lives in the repo:
       PBB_SIGN_CERT       path to a .pfx code-signing certificate (IV/OV), with PBB_SIGN_PASS its password, or
       PBB_SIGN_THUMBPRINT SHA-1 thumbprint of a certificate in the user's store (e.g. on a hardware token)
     Tauri runs the sign command on the exe before it is packed and on the installer it produces
     (bundle.windows.signCommand, merged with --config from a temporary file deleted after the build), so the copy
     inside the installer is signed too; both signatures are verified at the end.
  3b. Packs (third-party Python libraries, docs\packs.md): scripts\build-wheelhouse.ps1 fills
      apps\desktop\src-tauri\wheelhouse with exactly the wheels of sidecar\packs\packs.lock (+ THIRD-PARTY-LICENSES.txt),
      the folder is verified against the lock again, and it ships as the resource "wheelhouse" through a temporary
      --config merge file only (tauri.conf.json does not list it: tauri-build fails on a missing resource folder in
      dev/CI builds). The folder is verified again right after `tauri build` (and the copy next to the release exe, when
      Tauri put one there). -NoPacks ships a wheelhouse with ONLY the hash-verified pip wheel (+ its licence), staged in
      apps\desktop\src-tauri\wheelhouse-pip: the embedded Python has no pip, and the app's PyPI fallback runs pip from
      that wheel. No library is bundled; the app offers the pypi.org install instead.
  4b. In-app updates (BACKLOG AU-1, docs/updates.md): with the updater signing key (-UpdaterKey, default
      $env:PBB_UPDATER_KEY, else %USERPROFILE%\.tauri\personalbb-updater.key; its password, if any, in
      TAURI_SIGNING_PRIVATE_KEY_PASSWORD) Tauri also writes <installer>.sig, and this script writes latest.json next to
      the installer (version, -Notes, signature, download URL under -ReleaseBaseUrl/v<version>/). The public key
      (<key>.pub) goes into the build when tauri.conf.json has none, and must equal it when it has one. Without a key
      the build still works but cannot be published as an update. Refuses when the versions in tauri.conf.json,
      Cargo.toml, package.json and the worker's __version__ differ (the updater and the banner compare them).
      scripts\publish-release.ps1 then uploads installer + latest.json.
  4c. Setup window (BACKLOG AU-2): apps\setup is built after the installer (cargo build --release in the same slot)
      with that installer embedded, and copied next to it as PersonalBB-Setup-<version>.exe: the app's own install
      window (welcome / folder / progress / done) that runs the NSIS installer silently. That is the file people
      download; the NSIS installer stays for in-app updates. Signed too when signing is on. -NoSetupApp skips it.
  5. Prints the installer path (…\cargo\release\bundle\nsis\PersonalBB_<version>_x64-setup.exe), its size and the
     wheelhouse size; warns loudly above 150 MB.
.EXAMPLE
  powershell -File scripts\package.ps1
#>
param([ValidateRange(1, 3)][int]$Slot = 1, [switch]$NoNative, [switch]$NoPacks,
      [string]$UpdaterKey = $(if ($env:PBB_UPDATER_KEY) { $env:PBB_UPDATER_KEY } else { Join-Path $env:USERPROFILE '.tauri\personalbb-updater.key' }),
      [string]$Notes = '',
      [string]$ReleaseBaseUrl = 'https://github.com/DrackFR/PersonalBB-releases/releases/download',
      [string]$ExtraConfig = '',  # an extra --config merge file, last (tests: a local feed)
      [switch]$NoSetupApp)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$tauri = Join-Path $repo 'apps\desktop\src-tauri'
$devRoot = Join-Path $env:LOCALAPPDATA 'PersonalBB-Dev'

# ---------------------------------------------------------------- embedded Python
$pyVer = '3.13.17'
$pySha = '9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38'  # python.org release page
$pyDir = Join-Path $tauri 'python'
if (-not (Test-Path (Join-Path $pyDir 'python.exe'))) {
  $dl = Join-Path $devRoot "downloads"
  New-Item -ItemType Directory -Force $dl | Out-Null
  $zip = Join-Path $dl "python-$pyVer-embed-amd64.zip"
  if (-not (Test-Path $zip)) {
    Write-Host "Downloading Python $pyVer embeddable package (python.org)…"
    Invoke-WebRequest -UseBasicParsing "https://www.python.org/ftp/python/$pyVer/python-$pyVer-embed-amd64.zip" -OutFile $zip
  }
  $got = (Get-FileHash -Algorithm SHA256 $zip).Hash.ToLower()
  if ($got -ne $pySha) { Remove-Item $zip; throw "SHA-256 mismatch for the Python download ($got)" }
  Expand-Archive -Force $zip $pyDir
}
$pth = Get-ChildItem $pyDir -Filter 'python*._pth' | Select-Object -First 1
@('python313.zip', '.', '..\sidecar', '', '# PersonalBB: the bundled worker lives next to this interpreter.', '#import site') |
  ForEach-Object { $_ -replace 'python313.zip', ($pth.BaseName + '.zip') } | Set-Content -Encoding ascii $pth.FullName

# ---------------------------------------------------------------- clean worker sources
Get-ChildItem (Join-Path $repo 'sidecar\src\personalbb_worker') -Recurse -Directory -Filter '__pycache__' |
  Remove-Item -Recurse -Force

# ---------------------------------------------------------------- optional code signing
function Find-SignTool {
  $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  $kits = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
  $found = Get-ChildItem $kits -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
    Where-Object { $_.Directory.Name -eq 'x64' } | Sort-Object { $_.Directory.Parent.Name -as [version] } | Select-Object -Last 1
  if (-not $found) { throw 'Code signing requested but signtool.exe was not found (install the Windows SDK).' }
  $found.FullName
}

$signTool = $null
$signId = $null
$signConfig = $null
if ($env:PBB_SIGN_CERT) {
  if (-not (Test-Path $env:PBB_SIGN_CERT)) { throw "PBB_SIGN_CERT points to a missing file." }
  $signId = @('/f', (Resolve-Path $env:PBB_SIGN_CERT).Path)
  if ($env:PBB_SIGN_PASS) { $signId += @('/p', $env:PBB_SIGN_PASS) }
} elseif ($env:PBB_SIGN_THUMBPRINT) {
  $signId = @('/sha1', ($env:PBB_SIGN_THUMBPRINT -replace '\s', ''))
}
if ($signId) {
  $signTool = Find-SignTool
  $signArgs = @('sign', '/fd', 'sha256', '/tr', 'http://timestamp.digicert.com', '/td', 'sha256') + $signId + @('%1')
  $signConfig = Join-Path $env:TEMP "personalbb-sign-$PID.json"  # holds the password: removed right after the build
  $json = @{ bundle = @{ windows = @{ signCommand = @{ cmd = $signTool; args = $signArgs } } } } | ConvertTo-Json -Depth 6
  [IO.File]::WriteAllText($signConfig, $json)  # UTF-8 without BOM: the Tauri CLI's JSON parser rejects a BOM
  Write-Host "Code signing on ($(if ($env:PBB_SIGN_CERT) { 'certificate file' } else { 'certificate store' }))."
}

# ---------------------------------------------------------------- in-app updates (version check, signing key)
$conf = Get-Content (Join-Path $tauri 'tauri.conf.json') -Raw | ConvertFrom-Json
$appVersion = $conf.version
$versions = [ordered]@{
  'tauri.conf.json' = $appVersion
  'Cargo.toml'      = (Select-String -Path (Join-Path $tauri 'Cargo.toml') -Pattern '^version\s*=\s*"([^"]+)"' | Select-Object -First 1).Matches[0].Groups[1].Value
  'package.json'    = (Get-Content (Join-Path $repo 'apps\desktop\package.json') -Raw | ConvertFrom-Json).version
  '__version__'     = (Select-String -Path (Join-Path $repo 'sidecar\src\personalbb_worker\__init__.py') -Pattern '^__version__\s*=\s*"([^"]+)"' | Select-Object -First 1).Matches[0].Groups[1].Value
}
if (@($versions.Values | Select-Object -Unique).Count -ne 1) {
  throw "Versions differ ($(($versions.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', ')): bump all four together."
}
$updaterConfig = $null
$confPub = "$($conf.plugins.updater.pubkey)".Trim()
if ($UpdaterKey -and (Test-Path $UpdaterKey)) {
  $pubFile = "$UpdaterKey.pub"
  if (-not (Test-Path $pubFile)) { throw "Updater key $UpdaterKey has no $pubFile next to it." }
  $pub = (Get-Content $pubFile -Raw).Trim()
  if ($confPub -and $confPub -ne $pub) {
    throw "The updater public key in tauri.conf.json is not ${pubFile}: installed copies would reject this build's updates."
  }
  $env:TAURI_SIGNING_PRIVATE_KEY = (Resolve-Path $UpdaterKey).Path  # a path; the key itself is never printed
  $updaterConfig = Join-Path $env:TEMP "personalbb-updater-$PID.json"
  $json = @{ bundle = @{ createUpdaterArtifacts = $true }; plugins = @{ updater = @{ pubkey = $pub } } } | ConvertTo-Json -Depth 6
  [IO.File]::WriteAllText($updaterConfig, $json)
  Write-Host "Updater signing on (version $appVersion)."
} else {
  Write-Warning "No updater key at '$UpdaterKey': this build cannot be published as an in-app update$(if (-not $confPub) { ', and its in-app updater stays off (no public key)' })."
}

# ---------------------------------------------------------------- Rust kernels (optional speed-up of GARCH/HMM fits)
$workerDir = Join-Path $repo 'sidecar\src\personalbb_worker'
$pyd = Join-Path $workerDir '_pbbnative.pyd'
if ($NoNative) {
  if (Test-Path $pyd) { Write-Warning "-NoNative: the existing $pyd ships as it is (delete it to ship none)." }
} else {
  & (Join-Path $PSScriptRoot 'build-native.ps1')
  $check = "import importlib.util as u, sys; s = u.spec_from_file_location('_pbbnative', sys.argv[1]); " +
           "m = u.module_from_spec(s); s.loader.exec_module(m); print(m.ABI_VERSION)"
  $abi = & (Join-Path $pyDir 'python.exe') -I -c $check $pyd
  if ($LASTEXITCODE) { throw "The Rust kernels do not load in the embedded Python $pyVer." }
  Write-Host "Rust kernels load in the embedded Python $pyVer (ABI $abi)."
}
foreach ($old in Get-ChildItem $workerDir -Filter '_pbbnative*.old-*') {
  try { Remove-Item $old.FullName -Force }
  catch { throw "$($old.FullName) is held by a running worker of this checkout; stop it and retry (it would ship)." }
}
if ($signTool -and (Test-Path $pyd)) {
  $pydSign = @($signArgs | Select-Object -SkipLast 1) + @($pyd)  # signArgs ends with Tauri's %1 placeholder
  & $signTool @pydSign
  if ($LASTEXITCODE) { throw "Signing $pyd failed." }
}

# ---------------------------------------------------------------- packs wheelhouse (third-party libraries, optional)
$wheelhouse = Join-Path $tauri 'wheelhouse'
$packsConfig = $null
$wheelhouseMB = 0
$shipDir = $wheelhouse     # the folder that ships as the "wheelhouse" resource
$shipArgs = @{}            # extra build-wheelhouse.ps1 switches for that folder (hashtable splat: a real switch)
if ($NoPacks) {
  Write-Warning '-NoPacks: no library is bundled; the installer ships a wheelhouse with ONLY the hash-verified pip wheel (needed for the PyPI install, the embedded Python has no pip). The app will offer the pypi.org install for the packs.'
  $shipDir = Join-Path $tauri 'wheelhouse-pip'   # separate staging folder: the full dev wheelhouse is left alone
  $shipArgs = @{ PipOnly = $true }
}
& (Join-Path $PSScriptRoot 'build-wheelhouse.ps1') @shipArgs -Wheelhouse $shipDir
if ($LASTEXITCODE) { throw 'build-wheelhouse.ps1 failed.' }
& (Join-Path $PSScriptRoot 'build-wheelhouse.ps1') @shipArgs -Wheelhouse $shipDir -VerifyOnly   # throws unless the folder is exactly the lock's wheels
if ($LASTEXITCODE) { throw 'The wheelhouse does not match packs.lock.' }
$wheelhouseMB = [math]::Round((Get-ChildItem $shipDir -File | Measure-Object Length -Sum).Sum / 1MB, 1)
# JSON merge patch (RFC 7396) over tauri.conf.json: a "<source>": "wheelhouse" entry is added to bundle.resources (source
# relative to src-tauri, like "python": "python"; the installed folder is always <app>\wheelhouse), the existing resources
# (worker, python, excel) are kept.
$packsConfig = Join-Path $env:TEMP "personalbb-packs-$PID.json"
$packsJson = @{ bundle = @{ resources = @{ ((Split-Path -Leaf $shipDir)) = 'wheelhouse' } } } | ConvertTo-Json -Depth 5 -Compress
[IO.File]::WriteAllText($packsConfig, $packsJson, (New-Object Text.UTF8Encoding $false))

# ---------------------------------------------------------------- build stamp (C12)
# The installed worker has no .git: personalbb_worker\BUILD.json carries the commit and whether the shipped paths were
# dirty (manifest.py reads it; build id "<commit12>[-dirty]", "-unknown" without git). Written into the source folder
# the bundle copies as the first step inside the build's try, so the finally removes it on any failure or Ctrl+C
# (a leftover is harmless in a checkout: .git is read first; .gitignore lists it).
$stamp = Join-Path $workerDir 'BUILD.json'
$commit = $null
$dirty = $null
if (Get-Command git -ErrorAction SilentlyContinue) {
  # Windows PowerShell 5.1 turns a native command's stderr into errors, fatal under 'Stop': relax it for git only.
  $eap = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $head = @(& git -C $repo rev-parse HEAD 2>$null)  # no Select-Object -First: it stops git early (exit -1)
    if (-not $LASTEXITCODE -and $head.Count -and "$($head[0])".Trim() -match '^[0-9a-f]{40}$') { $commit = "$($head[0])".Trim() }
    # same scope as manifest.SHIPPED_PATHS; --no-optional-locks: no index refresh written
    $changes = @(& git --no-optional-locks -C $repo status --porcelain -- sidecar/src apps/desktop/src apps/desktop/src-tauri scripts 2>$null)
    if (-not $LASTEXITCODE) { $dirty = $changes.Count -gt 0 }
  } finally { $ErrorActionPreference = $eap }
}
$verLine = Select-String -Path (Join-Path $workerDir '__init__.py') -Pattern '^__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
$stampObj = [ordered]@{ schema = 'personalbb.build/1'; commit = $commit; dirty = $dirty
                        version = $(if ($verLine) { $verLine.Matches[0].Groups[1].Value } else { $null })
                        built_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
$stampJson = $stampObj | ConvertTo-Json
if (-not $commit) { Write-Warning 'Build stamp without a commit (git missing or not a checkout): the app will report build "unknown".' }
elseif ($null -eq $dirty) { Write-Warning "git status failed: the app will report build $($commit.Substring(0, 12))-unknown." }
elseif ($dirty) { Write-Warning "Building from a DIRTY tree: the app will report build $($commit.Substring(0, 12))-dirty." }
else { Write-Host "Build stamp: $($commit.Substring(0, 12))" }

# ---------------------------------------------------------------- build
$slotDir = Join-Path $devRoot "slots\$Slot"
$lock = Join-Path $slotDir 'owner.json'
New-Item -ItemType Directory -Force $slotDir | Out-Null
if (Test-Path $lock) {
  $owner = Get-Content $lock -Raw | ConvertFrom-Json
  if ((Get-Process -Id $owner.pid -ErrorAction SilentlyContinue) -and $owner.pid -ne $PID) {
    throw "Native slot $Slot is in use by PID $($owner.pid) ($($owner.worktree)). Stop it or use -Slot 2."
  }
}
@{ pid = $PID; worktree = $repo; started = (Get-Date).ToString('o'); task = 'package' } | ConvertTo-Json | Set-Content -Encoding utf8 $lock
$env:CARGO_TARGET_DIR = Join-Path $slotDir 'cargo'
# The Tauri CLI is called through node directly: the pnpm .ps1 shim can return 0 without running anything when
# PowerShell's execution policy blocks nested scripts.
Push-Location (Join-Path $repo 'apps\desktop')
try {
  [IO.File]::WriteAllText($stamp, $stampJson, (New-Object Text.UTF8Encoding $false))  # removed by the finally below
  # --config may repeat (dev.ps1 does the same with tauri dev); each file is merge-patched over tauri.conf.json in order.
  $tauriArgs = @('build') + $(if ($signConfig) { @('--config', $signConfig) } else { @() }) +
    $(if ($packsConfig) { @('--config', $packsConfig) } else { @() }) +
    $(if ($updaterConfig) { @('--config', $updaterConfig) } else { @() }) +
    $(if ($ExtraConfig) { @('--config', (Resolve-Path $ExtraConfig).Path) } else { @() })
  node 'node_modules\@tauri-apps\cli\tauri.js' @tauriArgs
  if ($LASTEXITCODE) { throw "tauri build failed ($LASTEXITCODE)" }
} finally {
  Pop-Location
  Remove-Item $lock -ErrorAction SilentlyContinue
  Remove-Item $stamp -ErrorAction SilentlyContinue
  if ($signConfig) { Remove-Item $signConfig -ErrorAction SilentlyContinue }
  if ($packsConfig) { Remove-Item $packsConfig -ErrorAction SilentlyContinue }
  if ($updaterConfig) { Remove-Item $updaterConfig -ErrorAction SilentlyContinue }
  Remove-Item Env:TAURI_SIGNING_PRIVATE_KEY -ErrorAction SilentlyContinue
}
# The build takes minutes: check again that the folder that was packed is still exactly the lock's wheels.
& (Join-Path $PSScriptRoot 'build-wheelhouse.ps1') @shipArgs -Wheelhouse $shipDir -VerifyOnly
if ($LASTEXITCODE) { throw 'The wheelhouse changed during the build (no longer matches packs.lock); the installer must not be released.' }
# Tauri also copies bundle resources next to the release exe, keeping the mapped target path (<target>\release\wheelhouse).
# Not documented as guaranteed, so a missing copy is only reported; a copy that exists must match the lock as well.
$releaseCopy = Join-Path $env:CARGO_TARGET_DIR 'release\wheelhouse'
if (Test-Path $releaseCopy) {
  & (Join-Path $PSScriptRoot 'build-wheelhouse.ps1') @shipArgs -Wheelhouse $releaseCopy -VerifyOnly
  if ($LASTEXITCODE) { throw "The wheelhouse copy next to the release exe ($releaseCopy) does not match packs.lock." }
} else {
  Write-Warning "No resource copy at $releaseCopy (Tauri's resource location was not confirmed); only the source folder $shipDir was verified."
}
$setup = Get-ChildItem (Join-Path $env:CARGO_TARGET_DIR 'release\bundle\nsis') -Filter '*-setup.exe' | Where-Object { $_.Name -notlike 'PersonalBB-Setup-*' } | Sort-Object LastWriteTime | Select-Object -Last 1
if ($signTool) {
  foreach ($f in @((Join-Path $env:CARGO_TARGET_DIR 'release\personalbb.exe'), $setup.FullName)) {
    & $signTool verify /pa /q $f
    if ($LASTEXITCODE) { throw "Signature check failed for $f" }
  }
  Write-Host 'Signed and verified: personalbb.exe and the installer.'
}
# ---------------------------------------------------------------- setup window (BACKLOG AU-2)
$setupApp = $null
if (-not $NoSetupApp) {
  # What the installer writes, for the progress bar (approximate: the exe and the bundled resource folders).
  $expected = [int64]0
  foreach ($p in @((Join-Path $env:CARGO_TARGET_DIR 'release\personalbb.exe'), $pyDir, $workerDir,
                   (Join-Path $repo 'sidecar\packs'), $shipDir, (Join-Path $repo 'excel\PersonalBB.bas'))) {
    if (Test-Path $p) { $expected += [int64](Get-ChildItem $p -Recurse -File -Force | Measure-Object Length -Sum).Sum }
  }
  @{ pid = $PID; worktree = $repo; started = (Get-Date).ToString('o'); task = 'package-setup' } | ConvertTo-Json | Set-Content -Encoding utf8 $lock
  $env:PBB_SETUP_PAYLOAD = $setup.FullName                     # embedded by apps\setup\src-tauri\build.rs
  $env:PBB_SETUP_EXPECTED_BYTES = "$expected"
  $env:PBB_SETUP_PACKS_BUNDLED = $(if ($NoPacks) { '0' } else { '1' })   # the setup window offers PBQuant Desktop only with the wheels
  $env:TAURI_CONFIG = (@{ version = $appVersion } | ConvertTo-Json -Compress)  # the window shows the app's version
  try {
    & cargo build --release --manifest-path (Join-Path $repo 'apps\setup\src-tauri\Cargo.toml')
    if ($LASTEXITCODE) { throw "Setup window build failed ($LASTEXITCODE)." }
  } finally {
    Remove-Item Env:PBB_SETUP_PAYLOAD, Env:PBB_SETUP_EXPECTED_BYTES, Env:PBB_SETUP_PACKS_BUNDLED, Env:TAURI_CONFIG -ErrorAction SilentlyContinue
    Remove-Item $lock -ErrorAction SilentlyContinue
  }
  $setupApp = Join-Path $setup.DirectoryName "PersonalBB-Setup-$appVersion.exe"
  Get-ChildItem $setup.DirectoryName -Filter 'PersonalBB-Setup-*.exe' | Where-Object { $_.FullName -ne $setupApp } | Remove-Item -Force
  Copy-Item -Force (Join-Path $env:CARGO_TARGET_DIR 'release\personalbb-setup.exe') $setupApp
  if ($signTool) {
    $appSign = @($signArgs | Select-Object -SkipLast 1) + @($setupApp)
    & $signTool @appSign
    if ($LASTEXITCODE) { throw "Signing $setupApp failed." }
    & $signTool verify /pa /q $setupApp
    if ($LASTEXITCODE) { throw "Signature check failed for $setupApp" }
  }
}
if ($updaterConfig) {
  $sig = "$($setup.FullName).sig"
  if (-not (Test-Path $sig) -or (Get-Item $sig).LastWriteTime -lt $setup.LastWriteTime) { throw "No fresh updater signature at $sig." }
  $feed = [ordered]@{
    version  = $appVersion
    notes    = $Notes
    pub_date = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    platforms = [ordered]@{ 'windows-x86_64' = [ordered]@{
      signature = (Get-Content $sig -Raw).Trim()
      url       = "$($ReleaseBaseUrl.TrimEnd('/'))/v$appVersion/$([uri]::EscapeDataString($setup.Name))" } }
  }
  $latest = Join-Path $setup.DirectoryName 'latest.json'
  [IO.File]::WriteAllText($latest, ($feed | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding $false))
  Write-Host "Update feed: $latest (+ $($setup.Name).sig). Publish with scripts\publish-release.ps1."
}
$setupMB = [math]::Round($setup.Length / 1MB, 1)
Write-Host "Installer: $($setup.FullName)  ($setupMB MB)"
if ($setupApp) { Write-Host "Setup window (the file people download): $setupApp  ($([math]::Round((Get-Item $setupApp).Length / 1MB, 1)) MB)" }
if ($NoPacks) { Write-Host "Wheelhouse: pip only ($wheelhouseMB MB, -NoPacks): no libraries bundled; the PyPI install is offered instead." }
else { Write-Host "Wheelhouse bundled: $wheelhouseMB MB of wheels (+ THIRD-PARTY-LICENSES.txt), installed at <app folder>\wheelhouse." }
if ($setupMB -gt 150) {
  Write-Warning "INSTALLER IS $setupMB MB, OVER THE 150 MB LIMIT (docs/openbb-implementation-plan.md D1). Move a pack (plots/scipy) out of the wheelhouse or ask the user before releasing."
}
