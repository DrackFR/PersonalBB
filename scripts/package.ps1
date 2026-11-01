<#
.SYNOPSIS
  Builds the PersonalBB Windows installer (NSIS .exe) with the embeddable Python bundled, so the target PC
  needs no Python. The installed app asks for username + personal key once per computer (Supabase accounts).

  1. Embedded Python: downloads python-<ver>-embed-amd64.zip from python.org once (verified by SHA-256),
     unpacks it into apps\desktop\src-tauri\python and points its ._pth at the bundled worker.
  2. Removes __pycache__ from the worker sources (only .py files are shipped).
  3. tauri build (Vite production build + Rust release build) with Cargo output in the shared slot
     %LOCALAPPDATA%\PersonalBB-Dev\slots\1\cargo (the same slot dev.ps1 uses; refuses while it is busy).
  4. Prints the installer path (…\cargo\release\bundle\nsis\PersonalBB_<version>_x64-setup.exe).
.EXAMPLE
  powershell -File scripts\package.ps1
#>
param([ValidateRange(1, 3)][int]$Slot = 1)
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
  node 'node_modules\@tauri-apps\cli\tauri.js' build
  if ($LASTEXITCODE) { throw "tauri build failed ($LASTEXITCODE)" }
} finally {
  Pop-Location
  Remove-Item $lock -ErrorAction SilentlyContinue
}
$setup = Get-ChildItem (Join-Path $env:CARGO_TARGET_DIR 'release\bundle\nsis') -Filter '*-setup.exe' | Sort-Object LastWriteTime | Select-Object -Last 1
Write-Host "Installer: $($setup.FullName)  ($([math]::Round($setup.Length / 1MB, 1)) MB)"
