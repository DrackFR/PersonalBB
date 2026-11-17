<#
.SYNOPSIS
  Publishes the installer that scripts\package.ps1 built as an in-app update (BACKLOG AU-1, docs/updates.md).

  Reads latest.json next to the newest *-setup.exe in the slot's bundle\nsis folder, checks that it names this
  installer, that its signature is the .sig file next to it and that the version is newer than the release already
  published, then creates the GitHub release v<version> in the public repo (default DrackFR/PersonalBB-releases) with
  the installer, its .sig, latest.json and the setup window PersonalBB-Setup-<version>.exe (BACKLOG AU-2, the file
  people download for a first install). Installed copies poll
  https://github.com/<repo>/releases/latest/download/latest.json, so the release must be the repo's "latest"
  (not a draft, not a pre-release): -Draft uploads it as a draft to check first, then publish it on GitHub.
  Needs the GitHub CLI signed in (gh auth status). Nothing is uploaded without running this script.

  Copies installed before the updater existed (0.1.0) see only the admin banner: publish the same version in
  USERS -> Release (link = the installer's release URL) once so they can download it by hand.
.EXAMPLE
  powershell -File scripts\publish-release.ps1
  powershell -File scripts\publish-release.ps1 -Draft
#>
param([ValidateRange(1, 3)][int]$Slot = 1,
      [string]$Repo = 'DrackFR/PersonalBB-releases',
      [switch]$Draft)
$ErrorActionPreference = 'Stop'
$nsis = Join-Path $env:LOCALAPPDATA "PersonalBB-Dev\slots\$Slot\cargo\release\bundle\nsis"
$setup = Get-ChildItem $nsis -Filter '*-setup.exe' | Where-Object { $_.Name -notlike 'PersonalBB-Setup-*' } | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $setup) { throw "No installer in ${nsis}: run scripts\package.ps1 first." }
$sig = "$($setup.FullName).sig"
$latest = Join-Path $nsis 'latest.json'
foreach ($f in @($sig, $latest)) {
  if (-not (Test-Path $f)) { throw "Missing ${f}: build with the updater key (scripts\package.ps1 -UpdaterKey …)." }
  if ((Get-Item $f).LastWriteTime -lt $setup.LastWriteTime) { throw "$f is older than $($setup.Name): rebuild." }
}
$feed = Get-Content $latest -Raw | ConvertFrom-Json
$version = $feed.version
# The setup window (BACKLOG AU-2) is what people download for a first install; the NSIS installer serves the updater.
$setupApp = Join-Path $nsis "PersonalBB-Setup-$version.exe"
if (-not (Test-Path $setupApp)) { $setupApp = $null; Write-Warning "No PersonalBB-Setup-$version.exe (built with -NoSetupApp?): publishing the NSIS installer only." }
elseif ((Get-Item $setupApp).LastWriteTime -lt $setup.LastWriteTime) { throw "$setupApp is older than $($setup.Name): rebuild." }
$entry = $feed.platforms.'windows-x86_64'
if ($entry.signature -ne (Get-Content $sig -Raw).Trim()) { throw 'latest.json does not carry this installer''s signature.' }
if (-not $entry.url.EndsWith("/v$version/$([uri]::EscapeDataString($setup.Name))")) { throw "latest.json points at $($entry.url), not this installer." }
if ($entry.url -notlike "https://github.com/$Repo/releases/download/*") { throw "latest.json points outside $Repo ($($entry.url))." }

$eap = $ErrorActionPreference
$ErrorActionPreference = 'Continue'  # gh writes progress to stderr
try {
  & gh auth status *> $null
  if ($LASTEXITCODE) { throw 'GitHub CLI is not signed in (gh auth login).' }
  $current = & gh release view --repo $Repo --json tagName --jq .tagName 2>$null
  if (-not $LASTEXITCODE -and $current) {
    $cur = [version]($current.TrimStart('v'))
    if ([version]$version -le $cur) { throw "v$version is not newer than the published ${current}: bump the version (tauri.conf.json, Cargo.toml, package.json, __version__)." }
  }
  $notes = if ($feed.notes) { $feed.notes } else { "PersonalBB $version" }
  if ($setupApp) { $notes += "`n`nNew install: download **$(Split-Path -Leaf $setupApp)** and run it. Installed copies update themselves (Restart to update)." }
  $ghArgs = @('release', 'create', "v$version", '--repo', $Repo, '--title', "PersonalBB $version", '--notes', $notes, '--latest')
  if ($Draft) { $ghArgs += '--draft' }
  $assets = @($setup.FullName, $sig, $latest) + $(if ($setupApp) { @($setupApp) } else { @() })
  & gh @ghArgs @assets
  if ($LASTEXITCODE) { throw "gh release create failed ($LASTEXITCODE)." }
} finally { $ErrorActionPreference = $eap }
Write-Host "Published v$version to $Repo$(if ($Draft) { ' as a DRAFT (publish it on GitHub to reach installed copies)' })."
Write-Host "Feed: https://github.com/$Repo/releases/latest/download/latest.json"
if ($setupApp) { Write-Host "Download link for new installs: https://github.com/$Repo/releases/download/v$version/$(Split-Path -Leaf $setupApp)" }
