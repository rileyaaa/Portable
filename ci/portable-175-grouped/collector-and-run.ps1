#Requires -Version 5.1
param([Parameter(Mandatory=$true)][string]$Kit,[Parameter(Mandatory=$true)][string]$Stage)
$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -cne 'github-hosted' -or $env:GITHUB_ACTIONS -cne 'true') {
    throw 'Do not run this collector on an owner workstation or occupied runner.'
}
$stageFull = [IO.Path]::GetFullPath($Stage)
if (-not $stageFull.StartsWith(([IO.Path]::GetFullPath($env:RUNNER_TEMP).TrimEnd('\')+'\'),[StringComparison]::OrdinalIgnoreCase)) {
    throw 'QA stage must be within fresh hosted Runner.Temp.'
}
if (Get-Process -Name Procmon,Procmon64,Procmon64a -ErrorAction SilentlyContinue) {
    throw 'A Process Monitor session is already running; refusing to affect it.'
}
$receipt = Get-Content -LiteralPath (Join-Path $Stage 'prepared.json') -Raw | ConvertFrom-Json
if ($receipt.exact_source -cne 'fd88d36fa57496f8e53b509f11051bd3bb186507' -or $receipt.exact_members -ne 9138 -or
    $receipt.members_sha256 -cne 'ce57a25317666bd0460c9bfd0ec59ef871638a46c16bc616e1a74b383980fd51') {
    throw 'Missing exact prepared package identity.'
}
$package = [IO.Path]::GetFullPath([string]$receipt.package)
if (-not $package.StartsWith($stageFull.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Prepared package path escaped the disposable stage.'
}
$traceDir = Join-Path $Stage 'monitor'
[void](New-Item -ItemType Directory -Path $traceDir)
$archive = Join-Path $traceDir 'procmon.zip'
$curl = Join-Path $env:SystemRoot 'System32\curl.exe'
& $curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location --max-time 45 --max-filesize 6000000 -o $archive 'https://download.sysinternals.com/files/ProcessMonitor.zip'
if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $archive).Hash -ine '97330813853e0e514a11ee16a47d4c6fe90148fae834649839afb30487cc8b0b') {
    throw 'Microsoft monitoring archive identity differs; stop without execution.'
}
Expand-Archive -LiteralPath $archive -DestinationPath (Join-Path $traceDir 'tool')
$pm = Join-Path $traceDir 'tool\Procmon64.exe'
$signature = Get-AuthenticodeSignature -LiteralPath $pm
if ((Get-FileHash -LiteralPath $pm).Hash -ine 'aa0b10e936feea464348695f8a85a2dcafd2cb3dabd1d47d8a57e7594783b27b' -or
    $signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Microsoft Corporation') {
    throw 'Microsoft collector signature or SHA differs.'
}
$python = Join-Path $package 'tool/python/python.exe'
& $python -I -B (Join-Path $Kit 'capture-runner.py') --stage $stageFull --expected-members 9138 --expected-member-map ce57a25317666bd0460c9bfd0ec59ef871638a46c16bc616e1a74b383980fd51
exit $LASTEXITCODE
