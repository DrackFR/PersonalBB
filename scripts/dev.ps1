<#
.SYNOPSIS
  PersonalBB dev runner. Never builds an installer.

  worker   Python worker from source (stdlib only, no venv needed) on 127.0.0.1:18100+slot-1
  web      Vite dev server (hot reload) on 127.0.0.1:1420+slot-1, proxies /api to the worker
  desktop  Tauri dev window using the shared Cargo slot in %LOCALAPPDATA%\PersonalBB-Dev\slots\<slot>\cargo
  test     Python unit tests + TypeScript type-check

  Shared/external storage (nothing heavy inside the checkout):
    %LOCALAPPDATA%\pnpm\store              pnpm content store (hard links into node_modules)
    %LOCALAPPDATA%\PersonalBB\data          immutable raw download cache (shared by all worktrees)
    %LOCALAPPDATA%\PersonalBB-Dev\state\    mutable sqlite per worktree/slot
    %LOCALAPPDATA%\PersonalBB-Dev\slots\N\  Cargo target + Vite cache per native slot (1 by default, 2 max)
.EXAMPLE
  powershell -File scripts\dev.ps1 worker
  powershell -File scripts\dev.ps1 web
  powershell -File scripts\dev.ps1 desktop
#>
param(
  [Parameter(Mandatory = $true)][ValidateSet('worker', 'web', 'desktop', 'test')][string]$Mode,
  [ValidateRange(1, 2)][int]$Slot = 1,
  [ValidateSet('live', 'fixtures')][string]$Data = 'live'
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$devRoot = Join-Path $env:LOCALAPPDATA 'PersonalBB-Dev'
$worktreeId = (Split-Path -Leaf $repo) -replace '[^A-Za-z0-9_-]', '_'
$uiPort = 1419 + $Slot
$workerPort = 18099 + $Slot

$env:PERSONALBB_MODE = $Data
$env:PERSONALBB_PORT = "$workerPort"
$env:PERSONALBB_STATE_DIR = Join-Path $devRoot "state\$worktreeId-slot$Slot"
$env:PERSONALBB_UI_PORT = "$uiPort"
$env:PERSONALBB_VITE_CACHE_DIR = Join-Path $devRoot "slots\$Slot\vite"
$env:PERSONALBB_WORKER_URL = "http://127.0.0.1:$workerPort"
$env:PYTHONPATH = Join-Path $repo 'sidecar\src'
$env:PYTHONDONTWRITEBYTECODE = '1'

$sha = (git -C $repo rev-parse --short HEAD 2>$null)
Write-Host "PersonalBB dev: mode=$Mode slot=$Slot data=$Data sha=$sha"

function Ensure-NodeModules {
  if (-not (Test-Path (Join-Path $repo 'apps\desktop\node_modules\vite'))) {
    Push-Location $repo; try { pnpm install --frozen-lockfile; if ($LASTEXITCODE) { throw 'pnpm install failed' } } finally { Pop-Location }
  }
}

switch ($Mode) {
  'worker' {
    Write-Host "worker -> http://127.0.0.1:$workerPort  state=$env:PERSONALBB_STATE_DIR"
    python -m personalbb_worker
  }
  'web' {
    Ensure-NodeModules
    Write-Host "ui -> http://127.0.0.1:$uiPort  (api proxied to $env:PERSONALBB_WORKER_URL)"
    pnpm --dir (Join-Path $repo 'apps\desktop') run dev
  }
  'desktop' {
    Ensure-NodeModules
    $slotDir = Join-Path $devRoot "slots\$Slot"
    $lock = Join-Path $slotDir 'owner.json'
    New-Item -ItemType Directory -Force $slotDir | Out-Null
    if (Test-Path $lock) {
      $owner = Get-Content $lock -Raw | ConvertFrom-Json
      if ((Get-Process -Id $owner.pid -ErrorAction SilentlyContinue) -and $owner.pid -ne $PID) {
        throw "Native slot $Slot is in use by PID $($owner.pid) ($($owner.worktree)). Stop it or use -Slot 2."
      }
    }
    @{ pid = $PID; worktree = $repo; sha = $sha; started = (Get-Date).ToString('o'); uiPort = $uiPort } | ConvertTo-Json | Set-Content -Encoding utf8 $lock
    $env:CARGO_TARGET_DIR = Join-Path $slotDir 'cargo'
    try {
      pnpm --dir (Join-Path $repo 'apps\desktop') exec tauri dev --config src-tauri/tauri.dev.conf.json
    } finally {
      Remove-Item $lock -ErrorAction SilentlyContinue
    }
  }
  'test' {
    python -m unittest discover -s (Join-Path $repo 'sidecar\tests')
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
    Ensure-NodeModules
    pnpm --dir (Join-Path $repo 'apps\desktop') run check
  }
}
