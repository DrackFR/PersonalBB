<#
.SYNOPSIS
  Fills apps\desktop\src-tauri\wheelhouse with exactly the wheels of sidecar\packs\packs.lock (the third-party
  "packs": see docs\packs.md and docs\dependencies.md), from PyPI only, and writes THIRD-PARTY-LICENSES.txt next to them.

  1. Parses packs.lock (pip requirements with one --hash each; a distribution shared by two packs is deduplicated).
  2. Wheels already in the folder whose SHA-256 is in the lock are kept (idempotent); any other *.whl is removed.
  3. `pip download --require-hashes --only-binary=:all: --no-deps` (win_amd64 / cp313 / abi3 / none; explicit
     https://pypi.org/simple, --isolated so no pip.ini / env index applies) fetches only the missing ones.
  4. Verifies the folder holds exactly the lock's wheels: no extras, every SHA-256 equal to the lock.
  5. Writes THIRD-PARTY-LICENSES.txt from the wheel licence files and any supplemental notices for that exact wheel.
  6. Prints the wheel count and total size.
  -VerifyOnly skips 2-3 and 5 (package.ps1 uses it right before and after the build): it only checks, and throws on any
  difference. -PipOnly restricts everything to the `# tool: pip` section of the lock (the installer's own pip wheel, ~2 MB)
  and defaults -Wheelhouse to apps\desktop\src-tauri\wheelhouse-pip, a separate staging folder, so the full dev wheelhouse
  is never touched (package.ps1 -NoPacks ships that folder as the "wheelhouse" resource).
  The lock is never edited here (scripts\lock_packs.py writes it).
.EXAMPLE
  powershell -File scripts\build-wheelhouse.ps1
  powershell -File scripts\build-wheelhouse.ps1 -VerifyOnly
  powershell -File scripts\build-wheelhouse.ps1 -PipOnly
#>
param(
  [switch]$VerifyOnly,
  [switch]$PipOnly,
  [string]$Python = 'python',
  [string]$Lock,
  [string]$Wheelhouse
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
if (-not $Lock) { $Lock = Join-Path $repo 'sidecar\packs\packs.lock' }
if (-not $Wheelhouse) { $Wheelhouse = Join-Path $repo $(if ($PipOnly) { 'apps\desktop\src-tauri\wheelhouse-pip' } else { 'apps\desktop\src-tauri\wheelhouse' }) }
if (-not (Test-Path $Lock)) { throw "Lock file not found: $Lock (run scripts\lock_packs.py first)." }
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

# ---------------------------------------------------------------- parse the lock
$target = $null
$inTool = $false          # inside the "# tool: pip" section (the installer's own tool, not a pack)
$entries = [ordered]@{}   # "name==version" -> sha256
foreach ($line in Get-Content $Lock -Encoding UTF8) {
  $l = $line.Trim()
  if ($l -match '^#\s*target:\s*(\S+)') { $target = $Matches[1]; continue }
  if ($l -match '^#\s*tool:\s*(\S+)') { $inTool = ($Matches[1] -eq 'pip'); continue }
  if ($l -match '^#\s*pack:') { $inTool = $false; continue }
  if (-not $l -or $l.StartsWith('#')) { continue }
  if ($PipOnly -and -not $inTool) { continue }
  if ($l -notmatch '^([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9._+!-]+)\s+--hash=sha256:([0-9a-f]{64})\s*$') {
    throw "Unrecognised line in the lock: $l"
  }
  $key = "$($Matches[1])==$($Matches[2])"
  if ($entries.Contains($key) -and $entries[$key] -ne $Matches[3]) { throw "$key appears with two different hashes in the lock." }
  $entries[$key] = $Matches[3]
}
if ($entries.Count -eq 0) { throw "The lock has no $(if ($PipOnly) { '# tool: pip ' })requirements: $Lock" }
if ($target -and $target -ne 'cp313-win_amd64') { throw "Lock target is $target; this script downloads cp313-win_amd64 wheels." }
$lockHashes = @{}
foreach ($k in $entries.Keys) { $lockHashes[$entries[$k]] = $k }
Write-Host "Lock: $($entries.Count) distributions ($Lock)"

New-Item -ItemType Directory -Force $Wheelhouse | Out-Null
$sidecarFiles = @('THIRD-PARTY-LICENSES.txt')
function Get-Wheels { Get-ChildItem $Wheelhouse -File | Where-Object { $sidecarFiles -notcontains $_.Name } }

# ---------------------------------------------------------------- keep verified wheels, drop the rest, download missing
if (-not $VerifyOnly) {
  $have = @{}
  foreach ($f in Get-Wheels) {
    $h = (Get-FileHash -Algorithm SHA256 $f.FullName).Hash.ToLower()
    if ($f.Extension -eq '.whl' -and $lockHashes.ContainsKey($h) -and -not $have.ContainsKey($h)) { $have[$h] = $f.Name }
    else { Write-Host "Removing $($f.Name): not in the lock (or a duplicate)."; Remove-Item $f.FullName -Force }
  }
  $missing = @($entries.Keys | Where-Object { -not $have.ContainsKey($entries[$_]) })
  if ($missing.Count) {
    Write-Host "Downloading $($missing.Count) wheel(s) from PyPI: $($missing -join ', ')"
    $req = Join-Path $env:TEMP "pbb-wheelhouse-$PID.txt"
    try {
      $text = ($missing | ForEach-Object { "$_ --hash=sha256:$($entries[$_])" }) -join "`n"
      [IO.File]::WriteAllText($req, $text + "`n", (New-Object Text.UTF8Encoding $false))
      & $Python -m pip download --isolated --no-input --disable-pip-version-check --require-hashes --only-binary=:all: --no-deps `
        --platform win_amd64 --python-version 3.13 --implementation cp --abi cp313 --abi abi3 --abi none `
        --index-url https://pypi.org/simple -r $req -d $Wheelhouse
      if ($LASTEXITCODE) { throw "pip download failed ($LASTEXITCODE)." }
    } finally { Remove-Item $req -ErrorAction SilentlyContinue }
  } else {
    Write-Host 'All wheels already present and verified; nothing to download.'
  }
}

# ---------------------------------------------------------------- verify: exactly the lock's wheels
$problems = @()
$seen = @{}
$total = 0
foreach ($f in Get-Wheels) {
  $total += $f.Length
  $h = (Get-FileHash -Algorithm SHA256 $f.FullName).Hash.ToLower()
  if ($f.Extension -ne '.whl') { $problems += "extra file: $($f.Name)"; continue }
  if (-not $lockHashes.ContainsKey($h)) { $problems += "extra or altered wheel (SHA-256 not in the lock): $($f.Name)"; continue }
  if ($seen.ContainsKey($h)) { $problems += "duplicate wheel: $($f.Name) = $($seen[$h])"; continue }
  $seen[$h] = $f.Name
}
foreach ($k in $entries.Keys) { if (-not $seen.ContainsKey($entries[$k])) { $problems += "missing wheel: $k" } }
if ($problems.Count) { throw ("Wheelhouse does not match the lock:`n  " + ($problems -join "`n  ")) }
Write-Host "Verified: $($seen.Count) wheels, every SHA-256 equals the lock, no extras."

# ---------------------------------------------------------------- THIRD-PARTY-LICENSES.txt
if (-not $VerifyOnly) {
  $notices = Join-Path $repo 'sidecar\packs\notices'
  # .dist-info licence files plus any LICENSE* / LICENCE* / COPYING* / NOTICE* file anywhere in the wheel (fonts, bundled libs)
  $licRe = '(?i)(^|/)[^/]*\.dist-info/(licenses?/.*|(licen[cs]e|copying|notice|copyright|authors)[^/]*)$|(^|/)(licen[cs]e|copying|notice)[^/]*$'
  $vcRe = '(?i)(^|/)(msvcp|vcruntime|concrt|vcomp|vccorlib|mfc)[0-9a-z_.-]*\.dll$'
  $vcFound = [ordered]@{}   # wheel -> Microsoft VC runtime DLL names shipped inside it
  $seenLic = @{}            # content SHA-256 -> first path that printed it
  $sha = [Security.Cryptography.SHA256]::Create()
  $sb = New-Object Text.StringBuilder
  [void]$sb.AppendLine('PersonalBB third-party Python libraries (packs). Generated by scripts/build-wheelhouse.ps1 from the')
  [void]$sb.AppendLine('licence and notice files each wheel ships (.dist-info and any LICENSE*/LICENCE*/COPYING*/NOTICE* file inside it);')
  [void]$sb.AppendLine('supplemental notices from sidecar/packs/notices also apply to the named wheels.')
  [void]$sb.AppendLine('identical wheel texts are printed once. Do not edit. Wheels listed in sidecar/packs/packs.lock.')
  foreach ($f in (Get-Wheels | Sort-Object Name)) {
    $zip = [IO.Compression.ZipFile]::OpenRead($f.FullName)
    try {
      $meta = $zip.Entries | Where-Object { $_.FullName -match '(?i)\.dist-info/METADATA$' } | Select-Object -First 1
      $declared = ''; $cls = @()
      if ($meta) {
        $sr = New-Object IO.StreamReader($meta.Open(), [Text.Encoding]::UTF8)
        try {
          while (($ln = $sr.ReadLine()) -ne $null -and $ln -ne '') {
            if ($ln -match '^License-Expression:\s*(.+)$') { $declared = $Matches[1] }
            if ($ln -match '^Classifier:\s*License :: (?:OSI Approved :: )?(.+)$') { $cls += $Matches[1] }
          }
        } finally { $sr.Dispose() }
      }
      if (-not $declared -and $cls) { $declared = ($cls -join '; ') }   # classifiers when there is no SPDX expression
      [void]$sb.AppendLine(); [void]$sb.AppendLine(('=' * 78))
      [void]$sb.AppendLine("$($f.BaseName)    licence: $(if ($declared) { $declared } else { '(see the files below)' })")
      [void]$sb.AppendLine(('=' * 78))
      $lic = @($zip.Entries | Where-Object { $_.Length -gt 0 -and $_.FullName -match $licRe } | Sort-Object FullName)
      if (-not $lic.Count) { [void]$sb.AppendLine('(the wheel carries no separate licence file; see its METADATA / the licence named above)') }
      foreach ($e in $lic) {
        $sr = New-Object IO.StreamReader($e.Open(), [Text.Encoding]::UTF8)
        try { $txt = $sr.ReadToEnd().TrimEnd() } finally { $sr.Dispose() }
        $ch = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($txt))).Replace('-', '')
        [void]$sb.AppendLine(); [void]$sb.AppendLine("--- $($e.FullName)"); [void]$sb.AppendLine()
        if ($seenLic.ContainsKey($ch)) { [void]$sb.AppendLine("(identical to $($seenLic[$ch]), printed above)"); continue }
        $seenLic[$ch] = "$($f.BaseName): $($e.FullName)"
        [void]$sb.AppendLine($txt)
      }
      $notice = Join-Path $notices "$($f.BaseName).txt"
      if (Test-Path -LiteralPath $notice -PathType Leaf) {
        [void]$sb.AppendLine()
        [void]$sb.AppendLine('--- Supplemental notices for this wheel')
        [void]$sb.AppendLine((Get-Content -LiteralPath $notice -Raw -Encoding UTF8).TrimEnd())
      }
      $vc = @($zip.Entries | Where-Object { $_.FullName -match $vcRe } | ForEach-Object { $_.FullName })
      if ($vc.Count) { $vcFound[$f.BaseName] = $vc }
    } finally { $zip.Dispose() }
  }
  if ($vcFound.Count) {
    [void]$sb.AppendLine(); [void]$sb.AppendLine(('=' * 78))
    [void]$sb.AppendLine('Microsoft Visual C++ runtime DLLs')
    [void]$sb.AppendLine(('=' * 78)); [void]$sb.AppendLine()
    [void]$sb.AppendLine('The wheels below contain Microsoft Visual C++ runtime DLLs. They are redistributed unmodified, exactly as')
    [void]$sb.AppendLine('shipped inside the PyPI wheels, under the Microsoft Visual C++ runtime redistribution terms (the')
    [void]$sb.AppendLine('"redistributable" files of Visual Studio); they are not covered by the libraries'' own licences above.')
    foreach ($k in $vcFound.Keys) { [void]$sb.AppendLine(); [void]$sb.AppendLine("  $k"); foreach ($n in $vcFound[$k]) { [void]$sb.AppendLine("    $n") } }
  }
  [IO.File]::WriteAllText((Join-Path $Wheelhouse 'THIRD-PARTY-LICENSES.txt'), $sb.ToString(), (New-Object Text.UTF8Encoding $false))
  Write-Host "Wrote THIRD-PARTY-LICENSES.txt ($([math]::Round($sb.Length / 1KB)) KB)."
}

$all = Get-ChildItem $Wheelhouse -File | Measure-Object Length -Sum
Write-Host "Wheelhouse: $($seen.Count) wheels, $([math]::Round($total / 1MB, 1)) MB (folder total $([math]::Round($all.Sum / 1MB, 1)) MB) at $Wheelhouse"
