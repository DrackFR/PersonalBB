<#
.SYNOPSIS
  Read-only report of PersonalBB development storage against the blueprint budgets.
  status  sizes per storage class and free disk space
  plan    what a prune WOULD remove (dry run; nothing is deleted)
#>
param([ValidateSet('status', 'plan')][string]$Mode = 'status')
$ErrorActionPreference = 'Stop'
$la = $env:LOCALAPPDATA
$GiB = 1GB

function SizeOf([string]$path) {
  if (-not (Test-Path -LiteralPath $path)) { return 0 }
  $s = (Get-ChildItem -LiteralPath $path -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
  if ($s) { [int64]$s } else { 0 }
}

$classes = @(
  @{ Name = 'pnpm store (shared)'; Path = "$la\pnpm\store"; Budget = 4 },
  @{ Name = 'Cargo slot 1'; Path = "$la\PersonalBB-Dev\slots\1\cargo"; Budget = 12 },
  @{ Name = 'Cargo slot 2'; Path = "$la\PersonalBB-Dev\slots\2\cargo"; Budget = 12 },
  @{ Name = 'Vite caches'; Path = "$la\PersonalBB-Dev\slots"; Budget = 4; Filter = 'vite' },
  @{ Name = 'Dev state (sqlite)'; Path = "$la\PersonalBB-Dev\state"; Budget = 4 },
  @{ Name = 'Research raw cache'; Path = "$la\PersonalBB\data"; Budget = 20 }
)
$total = 0
$rows = foreach ($c in $classes) {
  $size = if ($c.Filter) {
    (Get-ChildItem -LiteralPath $c.Path -Directory -Recurse -Filter $c.Filter -ErrorAction SilentlyContinue | ForEach-Object { SizeOf $_.FullName } | Measure-Object -Sum).Sum
  } else { SizeOf $c.Path }
  $size = [int64]($size | ForEach-Object { $_ })
  $total += $size
  [pscustomobject]@{ Class = $c.Name; GiB = [math]::Round($size / $GiB, 2); BudgetGiB = $c.Budget; Over = ($size / $GiB) -gt $c.Budget; Path = $c.Path }
}
$rows | Format-Table -AutoSize
$free = (Get-PSDrive -Name ($la.Substring(0, 1))).Free
"Total dev/cache: {0:N2} GiB (warn at 55, stop at 60) · free disk: {1:N1} GiB" -f ($total / $GiB), ($free / $GiB)

if ($Mode -eq 'plan') {
  ''
  'Dry run — candidates (nothing deleted):'
  foreach ($r in $rows | Where-Object Over) { "  over budget: $($r.Class) -> evict as a unit: $($r.Path)" }
  "  pnpm: 'pnpm store prune' removes unreferenced packages"
  $old = Get-ChildItem "$la\PersonalBB-Dev\state" -Directory -ErrorAction SilentlyContinue | Where-Object LastWriteTime -lt (Get-Date).AddDays(-30)
  foreach ($d in $old) { "  stale state (>30 d): $($d.FullName)" }
}
