#Requires -Version 5.1
# Offline fixture. No user profile or credential store is inspected.
$ErrorActionPreference = 'Stop'
$source = Join-Path (Split-Path -Parent $PSScriptRoot) 'tool'
. (Join-Path $source 'antigravity-core.ps1')
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('antigravity-core-' + [guid]::NewGuid().ToString('N'))
$root = Join-Path $fixture 'portable with spaces'
$toolsDir = Join-Path $root 'tool'
$bin = Join-Path $root 'bin'
$exe = Join-Path $bin 'agy.exe'
$bytes = [Text.Encoding]::UTF8.GetBytes("synthetic fixture, never executed")
$script:downloads = 0
$script:behavior = 'success'
function Receive-AntigravityCore {
    param([string]$Url, [IO.Stream]$Destination)
    $script:downloads++
    $Destination.Write($bytes, 0, $bytes.Length)
    switch ($script:behavior) {
        'interrupted' { throw 'synthetic connection failure' }
        'truncated' { $Destination.SetLength(1) }
        'race' { [IO.File]::WriteAllText($exe, 'independent publisher') }
    }
}
function Assert-Fails {
    param([scriptblock]$Action, [string]$Expected)
    try { & $Action }
    catch {
        if ($_.Exception.Message -notmatch $Expected) { throw }
        return
    }
    throw "Expected a failure matching $Expected"
}
function Assert-CleanDownload {
    if (@(Get-ChildItem -LiteralPath $bin -Force -Filter '*.partial').Count) {
        throw 'A failed download left staging files behind.'
    }
}
try {
    [void][IO.Directory]::CreateDirectory($toolsDir)
    $pin = [IO.File]::ReadAllText((Join-Path $source 'antigravity-core.json')) | ConvertFrom-Json
    if ($pin.version -ne '1.5.29') { throw 'Update the fixture for the audited upstream release.' }
    $sha = [Security.Cryptography.SHA512]::Create()
    try { $pin.sha512 = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
    $pinPath = Join-Path $toolsDir 'antigravity-core.json'
    [IO.File]::WriteAllText($pinPath, ($pin | ConvertTo-Json))
    Assert-Fails { Resolve-AntigravityCore $root -Offline } 'offline'
    if ([IO.Directory]::Exists($bin) -or $downloads) { throw 'Offline check performed setup.' }
    foreach ($mode in @('interrupted', 'truncated')) {
        $script:behavior = $mode
        Assert-Fails { Resolve-AntigravityCore $root } 'connection failure|SHA-512 mismatch'
        if ([IO.File]::Exists($exe)) { throw 'Published a partial or incorrect download.' }
        Assert-CleanDownload
    }
    $script:behavior = 'race'
    Assert-Fails { Resolve-AntigravityCore $root } 'SHA-512 mismatch'
    if ([IO.File]::ReadAllText($exe) -ne 'independent publisher') { throw 'Overwrote another publisher.' }
    Assert-CleanDownload
    $callsBefore = $downloads
    Assert-Fails { Resolve-AntigravityCore $root } 'SHA-512 mismatch'
    if ($downloads -ne $callsBefore) { throw 'Tried to replace a damaged installed core.' }
    [IO.File]::Delete($exe)
    $script:behavior = 'success'
    if ((Resolve-AntigravityCore $root) -cne $exe) { throw 'Incorrect resolved path.' }
    Assert-CleanDownload
    $installed = [IO.File]::Open($exe, 'Open', 'Read', 'Read')
    try {
        if ((Resolve-AntigravityCore $root -Offline) -cne $exe -or
            (Resolve-AntigravityCore $root) -cne $exe -or $downloads -ne $callsBefore + 1) {
            throw 'Normal or offline reuse redownloaded a running core.'
        }
    } finally { $installed.Dispose() }
    $pin.url = $pin.url.Replace('https:', 'http:')
    [IO.File]::WriteAllText($pinPath, ($pin | ConvertTo-Json))
    Assert-Fails { Resolve-AntigravityCore $root } 'Invalid Google'
    $pin.url = $pin.url.Replace('http:', 'https:')
    [IO.File]::WriteAllText($pinPath, ($pin | ConvertTo-Json))

    # Junctions need no elevated symlink privilege on Windows. Remove the link
    # itself before deleting the fixture; never recursively clean a target.
    $link = Join-Path $fixture 'linked-root'
    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        [void](New-Item -ItemType Junction -Path $link -Target $root)
    } else {
        [void](New-Item -ItemType SymbolicLink -Path $link -Target $root)
    }
    try { Assert-Fails { Resolve-AntigravityCore $link -Offline } 'Unsafe Antigravity path' }
    finally { [IO.Directory]::Delete($link) }

    'Antigravity installer fixture passed.'
} finally {
    if ([IO.Directory]::Exists($fixture)) { [IO.Directory]::Delete($fixture, $true) }
}
