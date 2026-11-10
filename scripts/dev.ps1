<#
.SYNOPSIS
  PersonalBB dev runner. Never builds an installer, never uses the installed app's ports or folders.

  worker   Python worker from source (stdlib only, no venv needed) on 127.0.0.1:18110+slot (18111, 18112)
  web      Vite dev server (hot reload) on 127.0.0.1:1430+slot (1431, 1432), proxies /api to the slot's worker
  desktop  Tauri dev window on the slot's UI port, using the shared Cargo slot in %LOCALAPPDATA%\PersonalBB-Dev\slots\<slot>\cargo
  test     Python unit tests + TypeScript type-check
  env      prints the resolved profile, ports and folders (KEY=VALUE lines) and starts nothing
  packs    third-party Python libraries ("packs", docs\packs.md) in the dev profile's own folder:
             dev.ps1 packs status
             dev.ps1 packs install <analysis|plots|schema> [-Source wheelhouse|pypi]   (asks you to type y first)
             dev.ps1 packs remove <pack>                                                 (asks you to type y first)
           PERSONALBB_PACKS_DIR defaults to %LOCALAPPDATA%\PersonalBB-Dev\packs (never the installed app's packs folder).
           The packs are built for the installer's Python 3.13 (cp313-win_amd64). A source checkout running another
           Python (e.g. 3.12) cannot install them: install numpy/pandas/scipy/statsmodels/matplotlib/pydantic into
           that Python yourself (pip install ...) and they show up as "system" in `packs status`.

  Ports: 1420 / 18100 belong to the installed app (and the user's own browser tab); dev slots use 1431-1432 /
  18111-18112; agent/test instances use 1440-1459 / 18140-18159.

  Shared/external storage (nothing heavy inside the checkout, nothing in the real %LOCALAPPDATA%\PersonalBB):
    %LOCALAPPDATA%\pnpm\store                     pnpm content store (hard links into node_modules)
    %LOCALAPPDATA%\PersonalBB-Dev\data\shared     dev-only raw download cache (shared by all worktrees)
    %LOCALAPPDATA%\PersonalBB-Dev\state\<id>-slotN mutable sqlite per checkout/slot; <id> = folder name + hash of
                                                   the full path, so two checkouts with the same name never share it
    %LOCALAPPDATA%\PersonalBB-Dev\slots\N\        Cargo target + Vite cache + Tauri devUrl per native slot (1 by default, 2 max)
  PERSONALBB_PROFILE=dev makes the worker refuse to start if a state/data dir points into the real folder.
  API keys: a dev/test worker never reads the user's real keys (Credential Manager "PersonalBB/<NAME>", account vault,
  plain env vars, setx). It reads only the target "PersonalBB-Dev/<NAME>" or the env var PERSONALBB_TEST_<NAME>;
  without one a live check says "sem chave de teste".
.EXAMPLE
  powershell -File scripts\dev.ps1 worker
  powershell -File scripts\dev.ps1 web
  powershell -File scripts\dev.ps1 desktop
  powershell -File scripts\dev.ps1 env -Slot 2
  powershell -File scripts\dev.ps1 packs status
  powershell -File scripts\dev.ps1 packs install analysis -Source pypi
#>
param(
  [Parameter(Mandatory = $true, Position = 0)][ValidateSet('worker', 'web', 'desktop', 'test', 'env', 'packs')][string]$Mode,
  [Parameter(Position = 1)][ValidateSet('', 'status', 'install', 'remove')][string]$Action = '',
  [Parameter(Position = 2)][ValidateSet('', 'analysis', 'plots', 'schema')][string]$Pack = '',
  [ValidateSet('wheelhouse', 'pypi')][string]$Source = 'wheelhouse',
  [ValidateRange(1, 2)][int]$Slot = 1,
  [ValidateSet('live', 'fixtures')][string]$Data = 'live'
)
$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot)).TrimEnd('\', '/')
$devRoot = Join-Path $env:LOCALAPPDATA 'PersonalBB-Dev'
# Folder name for humans + first 8 hex of sha256(full lower-cased path) so same-named checkouts stay apart.
$sha256 = [Security.Cryptography.SHA256]::Create()
$pathHash = -join ($sha256.ComputeHash([Text.Encoding]::UTF8.GetBytes($repo.ToLowerInvariant())) | ForEach-Object { $_.ToString('x2') })
$worktreeId = ((Split-Path -Leaf $repo) -replace '[^A-Za-z0-9_-]', '_') + '-' + $pathHash.Substring(0, 8)
$uiPort = 1430 + $Slot
$workerPort = 18110 + $Slot
$slotDir = Join-Path $devRoot "slots\$Slot"
$devUrl = "http://127.0.0.1:$uiPort"

$env:PERSONALBB_PROFILE = 'dev'
$env:PERSONALBB_MODE = $Data
$env:PERSONALBB_PORT = "$workerPort"
$env:PERSONALBB_STATE_DIR = Join-Path $devRoot "state\$worktreeId-slot$Slot"
$env:PERSONALBB_DATA_DIR = Join-Path $devRoot 'data\shared'
$env:PERSONALBB_UI_PORT = "$uiPort"
$env:PERSONALBB_VITE_CACHE_DIR = Join-Path $slotDir 'vite'
$env:PERSONALBB_WORKER_URL = "http://127.0.0.1:$workerPort"
if (-not $env:PERSONALBB_PACKS_DIR) { $env:PERSONALBB_PACKS_DIR = Join-Path $devRoot 'packs' }
$env:PYTHONPATH = Join-Path $repo 'sidecar\src'
$env:PYTHONDONTWRITEBYTECODE = '1'

if ($Mode -eq 'env') {
  # Machine-readable, starts nothing and creates nothing (tests read it; humans can too).
  $info = [ordered]@{
    PERSONALBB_PROFILE = $env:PERSONALBB_PROFILE; PERSONALBB_MODE = $env:PERSONALBB_MODE; SLOT = $Slot
    WORKTREE_ID = $worktreeId; REPO = $repo
    PERSONALBB_UI_PORT = $env:PERSONALBB_UI_PORT; PERSONALBB_PORT = $env:PERSONALBB_PORT
    PERSONALBB_WORKER_URL = $env:PERSONALBB_WORKER_URL; TAURI_DEV_URL = $devUrl
    PERSONALBB_STATE_DIR = $env:PERSONALBB_STATE_DIR; PERSONALBB_DATA_DIR = $env:PERSONALBB_DATA_DIR; PERSONALBB_PACKS_DIR = $env:PERSONALBB_PACKS_DIR
    PERSONALBB_VITE_CACHE_DIR = $env:PERSONALBB_VITE_CACHE_DIR; SLOT_DIR = $slotDir
  }
  $info.GetEnumerator() | ForEach-Object { Write-Output "$($_.Key)=$($_.Value)" }
  exit 0
}

$sha = $null
try { $sha = (git -C $repo rev-parse --short HEAD 2>$null) } catch { }
Write-Host "PersonalBB dev: mode=$Mode slot=$Slot data=$Data sha=$sha"

function Ensure-NodeModules {
  if (-not (Test-Path (Join-Path $repo 'apps\desktop\node_modules\vite'))) {
    Push-Location $repo; try { pnpm install --frozen-lockfile; if ($LASTEXITCODE) { throw 'pnpm install failed' } } finally { Pop-Location }
  }
}

switch ($Mode) {
  'worker' {
    Write-Host "worker -> http://127.0.0.1:$workerPort  state=$env:PERSONALBB_STATE_DIR  data=$env:PERSONALBB_DATA_DIR"
    python -m personalbb_worker
  }
  'web' {
    Ensure-NodeModules
    Write-Host "ui -> http://127.0.0.1:$uiPort  (api proxied to $env:PERSONALBB_WORKER_URL)"
    pnpm --dir (Join-Path $repo 'apps\desktop') run dev
  }
  'desktop' {
    Ensure-NodeModules
    $lock = Join-Path $slotDir 'owner.json'
    New-Item -ItemType Directory -Force $slotDir | Out-Null
    if (Test-Path $lock) {
      $owner = Get-Content $lock -Raw | ConvertFrom-Json
      if ((Get-Process -Id $owner.pid -ErrorAction SilentlyContinue) -and $owner.pid -ne $PID) {
        throw "Native slot $Slot is in use by PID $($owner.pid) ($($owner.worktree)). Stop it or use -Slot 2."
      }
    }
    @{ pid = $PID; worktree = $repo; sha = $sha; started = (Get-Date).ToString('o'); uiPort = $uiPort; workerPort = $workerPort } | ConvertTo-Json | Set-Content -Encoding utf8 $lock
    # The window opens the slot's Vite (merged over tauri.dev.conf.json); the debug shell probes/spawns the worker on
    # PERSONALBB_PORT (main.rs), and the UI reaches it through the Vite proxy. UTF-8 without BOM for Tauri's parser.
    $slotConf = Join-Path $slotDir 'tauri.slot.json'
    [IO.File]::WriteAllText($slotConf, (@{ build = @{ devUrl = $devUrl } } | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding $false))
    $env:CARGO_TARGET_DIR = Join-Path $slotDir 'cargo'
    try {
      pnpm --dir (Join-Path $repo 'apps\desktop') exec tauri dev --config src-tauri/tauri.dev.conf.json --config $slotConf
    } finally {
      Remove-Item $lock -ErrorAction SilentlyContinue
    }
  }
  'packs' {
    # The worker CLI (personalbb_worker.packs) with the dev profile env above; it refuses a packs/state/data dir inside
    # the real %LOCALAPPDATA%\PersonalBB. --yes is passed only after the human types y here.
    if (-not $Action) { throw 'Usage: dev.ps1 packs status | install <pack> [-Source wheelhouse|pypi] | remove <pack>' }
    Write-Host "packs dir: $env:PERSONALBB_PACKS_DIR"
    if ($Action -eq 'status') { python -m personalbb_worker.packs status; exit $LASTEXITCODE }
    if (-not $Pack) { throw "Name the pack: dev.ps1 packs $Action <analysis|plots|schema>" }
    $what = if ($Action -eq 'install') { "Install pack '$Pack' from $Source into $env:PERSONALBB_PACKS_DIR" + $(if ($Source -eq 'pypi') { ' (downloads from pypi.org)' }) }
            else { "Remove pack '$Pack' from $env:PERSONALBB_PACKS_DIR" }
    if ((Read-Host "$what. Type y to confirm") -ne 'y') { Write-Host 'Cancelled.'; exit 1 }
    if ($Action -eq 'install') { python -m personalbb_worker.packs install $Pack --source $Source --yes }
    else { python -m personalbb_worker.packs remove $Pack --yes }
    exit $LASTEXITCODE
  }
  'test' {
    python -m unittest discover -s (Join-Path $repo 'sidecar\tests')
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
    Ensure-NodeModules
    pnpm --dir (Join-Path $repo 'apps\desktop') run check
  }
}
