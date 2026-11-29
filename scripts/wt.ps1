<#
.SYNOPSIS
  One git worktree + one branch per working session (decision of 2026-11-23, CLAUDE.md section 2).

  new <name> [-Base main]  create ..\worktrees\<name> (next to the primary checkout) on a new branch wip/<name>,
                           with node_modules linked (junctions) to the primary checkout's, so nothing is reinstalled
  list                     every worktree, its branch and how far it is ahead of / behind main
  verify [-Rev <commit>]   the pre-merge gate: Python unit tests, TypeScript type-check, UI unit tests.
                           Without -Rev it checks this checkout as it is on disk; with -Rev it checks exactly that
                           commit in a throwaway detached worktree (used by the pre-push hook)
  land                     run from inside a worktree, with everything committed: rebase wip/<name> on main, verify,
                           then fast-forward main in the primary checkout. Pushing stays a separate, explicit step
  remove <name> [-Force]   unlink node_modules (the links only, never the primary's packages), remove the worktree
                           and its dev state dirs, delete the branch if it was merged (git branch -d, never -D)

  Shared, never duplicated per worktree: git objects, node_modules (linked), the pnpm store, the Cargo target and
  Vite cache (dev.ps1 slots) and the download cache (PersonalBB-Dev\data\shared). Each worktree gets its own state
  dir automatically (dev.ps1 hashes the checkout path). If a branch changes package.json or pnpm-lock.yaml, the
  linked node_modules no longer match it: tell the user (new dependencies need their approval anyway).
.EXAMPLE
  powershell -File scripts\wt.ps1 new krns-ui
  powershell -File scripts\wt.ps1 list
  powershell -File ..\worktrees\krns-ui\scripts\wt.ps1 land
  powershell -File scripts\wt.ps1 remove krns-ui
#>
param(
  [Parameter(Mandatory = $true, Position = 0)][ValidateSet('new', 'list', 'verify', 'land', 'remove')][string]$Cmd,
  [Parameter(Position = 1)][string]$Name = '',
  [string]$Base = 'main',
  [string]$Rev = '',
  [switch]$Force
)
$ErrorActionPreference = 'Stop'

function Invoke-Git {
  # Runs git, throws on a non-zero exit, returns stdout lines.
  $out = & git @args
  if ($LASTEXITCODE) { throw "git $($args -join ' ') failed (exit $LASTEXITCODE)" }
  $out
}

$here = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot)).TrimEnd('\', '/')
$commonDir = (Invoke-Git -C $here rev-parse --path-format=absolute --git-common-dir) | Select-Object -First 1
$primary = [IO.Path]::GetFullPath((Split-Path -Parent $commonDir)).TrimEnd('\', '/')
$wtRoot = Join-Path (Split-Path -Parent $primary) 'worktrees'
$devRoot = Join-Path $env:LOCALAPPDATA 'PersonalBB-Dev'
# Ignored folders that are linked instead of installed again in every worktree.
$linked = @('node_modules', 'apps\desktop\node_modules', 'apps\setup\node_modules')

function Test-Junction([string]$path) {
  $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
  return ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))
}

function Add-Links([string]$dir) {
  foreach ($rel in $linked) {
    $target = Join-Path $primary $rel
    $link = Join-Path $dir $rel
    if ((Test-Path -LiteralPath $target) -and -not (Test-Path -LiteralPath $link)) {
      New-Item -ItemType Junction -Path $link -Target $target | Out-Null
    }
  }
}

function Remove-Links([string]$dir) {
  # Directory.Delete without recursion removes the junction itself and never touches what it points to.
  foreach ($rel in $linked) {
    $link = Join-Path $dir $rel
    if (Test-Junction $link) { [IO.Directory]::Delete($link) }
  }
}

function Get-WorktreeId([string]$dir) {
  # Same id as scripts\dev.ps1: folder name + first 8 hex of sha256(lower-cased full path).
  $full = [IO.Path]::GetFullPath($dir).TrimEnd('\', '/')
  $sha256 = [Security.Cryptography.SHA256]::Create()
  $hash = -join ($sha256.ComputeHash([Text.Encoding]::UTF8.GetBytes($full.ToLowerInvariant())) | ForEach-Object { $_.ToString('x2') })
  ((Split-Path -Leaf $full) -replace '[^A-Za-z0-9_-]', '_') + '-' + $hash.Substring(0, 8)
}

function Invoke-Checks([string]$root) {
  # Same checks the user would otherwise get from CI. Unit tests isolate their own state (sidecar/tests/_isolation.py).
  $env:PYTHONPATH = Join-Path $root 'sidecar\src'
  $env:PYTHONDONTWRITEBYTECODE = '1'
  Write-Host "verify: Python unit tests ($root)"
  & python -m unittest discover -s (Join-Path $root 'sidecar\tests') -t (Join-Path $root 'sidecar\tests')
  if ($LASTEXITCODE) { throw 'verify: Python unit tests failed' }
  $desktop = Join-Path $root 'apps\desktop'
  if (-not (Test-Path (Join-Path $desktop 'node_modules\typescript\bin\tsc'))) {
    throw "verify: $desktop\node_modules is missing (run 'pnpm install' in the primary checkout, or wt.ps1 new links it)"
  }
  Push-Location $desktop
  try {
    Write-Host 'verify: TypeScript type-check'
    & node node_modules/typescript/bin/tsc --noEmit
    if ($LASTEXITCODE) { throw 'verify: tsc failed' }
    Write-Host 'verify: UI unit tests'
    & node --run test
    if ($LASTEXITCODE) { throw 'verify: UI unit tests failed' }
  } finally { Pop-Location }
  Write-Host 'verify: all checks passed'
}

function Assert-Name {
  if ($Name -notmatch '^[a-z0-9][a-z0-9-]{0,39}$') { throw "Give a worktree name: lower-case letters, digits and '-' (got '$Name')" }
}

switch ($Cmd) {
  'new' {
    Assert-Name
    $dir = Join-Path $wtRoot $Name
    $branch = "wip/$Name"
    if (Test-Path -LiteralPath $dir) { throw "$dir already exists" }
    & git -C $primary show-ref --verify --quiet "refs/heads/$branch"
    if (-not $LASTEXITCODE) { throw "Branch $branch already exists (pick another name, or remove the old worktree first)" }
    New-Item -ItemType Directory -Force $wtRoot | Out-Null
    Invoke-Git -C $primary worktree add -b $branch $dir $Base | Out-Null
    Add-Links $dir
    Write-Host "Worktree ready: $dir  (branch $branch from $Base)"
    Write-Host "  dev state dir: $devRoot\state\$(Get-WorktreeId $dir)-slotN  (scripts\dev.ps1 env shows it)"
    Write-Host "  start the session in that folder; land with: powershell -File `"$dir\scripts\wt.ps1`" land"
  }
  'list' {
    $entries = @(); $cur = $null
    foreach ($line in (Invoke-Git -C $primary worktree list --porcelain)) {
      if ($line -like 'worktree *') { $cur = [ordered]@{ Path = $line.Substring(9); Branch = '(detached)'; Ahead = ''; Behind = '' }; $entries += $cur }
      elseif ($line -like 'branch *') { $cur.Branch = $line.Substring(7) -replace '^refs/heads/', '' }
    }
    foreach ($e in $entries) {
      if ($e.Branch -ne '(detached)' -and $e.Branch -ne $Base) {
        $counts = ((Invoke-Git -C $primary rev-list --left-right --count "$Base...$($e.Branch)") -split '\s+')
        $e.Behind = $counts[0]; $e.Ahead = $counts[1]
      }
      [pscustomobject]$e
    }
  }
  'verify' {
    if (-not $Rev) { Invoke-Checks $here; break }
    $sha = (Invoke-Git -C $here rev-parse --verify "$Rev^{commit}") | Select-Object -First 1
    $tmp = Join-Path $devRoot ("verify\" + $sha.Substring(0, 12) + '-' + [Guid]::NewGuid().ToString('N').Substring(0, 6))
    New-Item -ItemType Directory -Force (Split-Path -Parent $tmp) | Out-Null
    Invoke-Git -C $primary worktree add --detach $tmp $sha | Out-Null
    try {
      Add-Links $tmp
      Invoke-Checks $tmp
    } finally {
      Remove-Links $tmp
      & git -C $primary worktree remove --force $tmp
      if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
      & git -C $primary worktree prune
    }
  }
  'land' {
    if ($here -eq $primary) { throw 'Run land from inside a worktree (..\worktrees\<name>\scripts\wt.ps1 land), not from the primary checkout' }
    $branch = (Invoke-Git -C $here symbolic-ref --short HEAD) | Select-Object -First 1
    if ($branch -notlike 'wip/*') { throw "land works on wip/<name> branches (this worktree is on '$branch')" }
    if (Invoke-Git -C $here status --porcelain) { throw 'Commit (or drop) every change first: land checks and moves only committed work' }
    $primaryBranch = (Invoke-Git -C $primary symbolic-ref --short HEAD) | Select-Object -First 1
    if ($primaryBranch -ne $Base) { throw "The primary checkout is on '$primaryBranch', not '$Base'; leave it on $Base" }
    if (Invoke-Git -C $here diff --name-only "$Base...HEAD" -- BACKLOG.md) {
      throw 'This branch edits BACKLOG.md. Claims and status live only in the primary checkout''s BACKLOG.md: move that edit there and drop it from the branch'
    }
    Write-Host "land: rebasing $branch on $Base"
    & git -C $here rebase $Base
    if ($LASTEXITCODE) { throw "Rebase stopped on a conflict. Resolve it in $here (git status), 'git rebase --continue', then run land again; or 'git rebase --abort'" }
    Invoke-Checks $here
    Write-Host "land: fast-forwarding $Base in $primary"
    & git -C $primary merge --ff-only $branch
    if ($LASTEXITCODE) {
      throw "Fast-forward refused: $Base moved while the checks ran, or the primary checkout has uncommitted edits in the same files. Run land again (it rebases first); if it keeps failing, tell the user"
    }
    Write-Host "land: $Base is now at $((Invoke-Git -C $primary rev-parse --short HEAD) | Select-Object -First 1). Nothing was pushed."
  }
  'remove' {
    Assert-Name
    $dir = Join-Path $wtRoot $Name
    if (-not (Test-Path -LiteralPath $dir)) { throw "$dir does not exist" }
    if ((Invoke-Git -C $dir status --porcelain) -and -not $Force) { throw "$dir has uncommitted changes; commit them or pass -Force to discard them" }
    $id = Get-WorktreeId $dir
    Remove-Links $dir
    if ($Force) { Invoke-Git -C $primary worktree remove --force $dir | Out-Null } else { Invoke-Git -C $primary worktree remove $dir | Out-Null }
    Get-ChildItem -LiteralPath (Join-Path $devRoot 'state') -Directory -Filter "$id-slot*" -ErrorAction SilentlyContinue | ForEach-Object {
      if ($_.FullName -like "*\PersonalBB-Dev\state\*") { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
    }
    & git -C $primary branch -d "wip/$Name"
    if ($LASTEXITCODE) { Write-Host "Kept branch wip/${Name}: it is not merged into the current branch (delete it yourself only if the work is no longer wanted)" }
    Write-Host "Removed worktree $dir"
  }
}
