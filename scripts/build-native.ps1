<#
.SYNOPSIS
  Builds the optional Rust kernels (sidecar\native, PyO3 abi3) and installs the extension next to the worker code:
  sidecar\src\personalbb_worker\_pbbnative.pyd (.abi3.so on Linux/macOS).

  The worker runs without it (personalbb_worker\native.py falls back to the pure-Python kernels); with it, GARCH and
  HMM fits run in Rust with bit-identical results and without holding the GIL. One abi3 build serves Python >= 3.12:
  the dev interpreter and the installer's embedded 3.13 alike.

  - Cargo output goes to %LOCALAPPDATA%\PersonalBB-Dev\cargo-native (outside the repo), unless CARGO_TARGET_DIR is set.
  - Needs cargo and a Python >= 3.12 with its import library (a python.org install; not the embeddable package).
  - A running worker keeps the old .pyd loaded (Windows locks it): the old file is renamed aside and the new one put in
    place; the worker picks it up on its next start. Leftover renamed files are removed on later runs.
  - Ends with a smoke test: the new module is loaded on its own (no worker import, no state dir) and its ABI checked.
.EXAMPLE
  powershell -File scripts\build-native.ps1
  powershell -File scripts\build-native.ps1 -Python C:\Python313\python.exe
#>
param([string]$Python = 'python', [switch]$DebugBuild)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$crate = Join-Path $repo 'sidecar\native'
$pkg = Join-Path $repo 'sidecar\src\personalbb_worker'
$onWindows = $env:OS -eq 'Windows_NT'
$base = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME '.local/share' }
if (-not $env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR = Join-Path $base 'PersonalBB-Dev\cargo-native' }

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { throw 'cargo not found: install Rust (https://rustup.rs).' }
$py = (Get-Command $Python -ErrorAction Stop).Source
$ver = & $py -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$ver -lt [version]'3.12') { throw "Python $ver at ${py}: the kernels need Python >= 3.12 (abi3-py312)." }
$env:PYO3_PYTHON = $py

$buildProfile = if ($DebugBuild) { 'debug' } else { 'release' }
Push-Location $crate
try {
  $cargoArgs = @('build', '--locked') + $(if ($DebugBuild) { @() } else { @('--release') })
  & cargo @cargoArgs
  if ($LASTEXITCODE) { throw "cargo build failed ($LASTEXITCODE)" }
} finally { Pop-Location }

$out = Join-Path $env:CARGO_TARGET_DIR $buildProfile
if ($onWindows) {
  $src = Join-Path $out '_pbbnative.dll'; $dst = Join-Path $pkg '_pbbnative.pyd'
} elseif (Test-Path (Join-Path $out 'lib_pbbnative.dylib')) {
  $src = Join-Path $out 'lib_pbbnative.dylib'; $dst = Join-Path $pkg '_pbbnative.abi3.so'
} else {
  $src = Join-Path $out 'lib_pbbnative.so'; $dst = Join-Path $pkg '_pbbnative.abi3.so'
}
if (-not (Test-Path $src)) { throw "build output not found: $src" }

# Remove renamed-aside builds that no process holds any more.
Get-ChildItem $pkg -Filter '_pbbnative*.old-*' -ErrorAction SilentlyContinue |
  ForEach-Object { Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue }
if (Test-Path $dst) {
  try { Remove-Item $dst -Force }
  catch { Move-Item $dst "$dst.old-$([DateTime]::UtcNow.ToString('yyyyMMddHHmmss'))" -Force }  # loaded by a worker
}
Copy-Item $src $dst

$check = "import importlib.util as u, sys; s = u.spec_from_file_location('_pbbnative', sys.argv[1]); " +
         "m = u.module_from_spec(s); s.loader.exec_module(m); print(m.__version__, m.ABI_VERSION)"
$got = & $py -I -c $check $dst
if ($LASTEXITCODE) { throw "the new module does not load in $py" }
Write-Host "Installed $dst (version/ABI: $got; $([math]::Round((Get-Item $dst).Length / 1KB)) KB)"
