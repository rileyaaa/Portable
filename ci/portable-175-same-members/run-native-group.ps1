#Requires -Version 5.1
param(
  [Parameter(Mandatory=$true)][string]$Package,
  [Parameter(Mandatory=$true)]
  [ValidateSet('entrypoints','native-core','browser','documents-and-build','maintenance')][string]$Group,
  [switch]$FunctionalOnly
)
$ErrorActionPreference='Stop'
if ($env:RUNNER_ENVIRONMENT -cne 'github-hosted' -or $env:GITHUB_ACTIONS -cne 'true' -or
    $env:GITHUB_RUN_ID -cnotmatch '^[0-9]{1,20}\z') { throw 'Disposable runner required.' }
$root = Join-Path $env:RUNNER_TEMP ('portable-175-qa-'+$env:GITHUB_RUN_ID)
$want = Join-Path $root 'Fresh 便携 Portable\Codex'
if ([IO.Path]::GetFullPath($Package) -ine [IO.Path]::GetFullPath($want)) { throw 'Unexpected package path.' }
Set-Location -LiteralPath $Package
$py=Join-Path $Package 'tool\python\python.exe'
$node=Join-Path $Package 'tool\node\node.exe'
$engine=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$results=[ordered]@{}
function Invoke-QA([string]$Name,[string]$Exe,[string[]]$Arguments) {
    & $Exe @Arguments
    $script:results[$Name]=[int]$LASTEXITCODE
}
$witness=Join-Path $Package 'tests\qa-write-witness.py'
$lead=Join-Path $Package ('tmp\qa-trace-witness\'+$Group+'-leading.txt')
$tail=Join-Path $Package ('tmp\qa-trace-witness\'+$Group+'-trailing.txt')
if (-not $FunctionalOnly) { Invoke-QA 'trace-leading-write' $py @('-I','-B',$witness,$lead) }
switch ($Group) {
  'entrypoints' {
    Invoke-QA 'normal-bat-with-native-cli' $py @('-I','-B','tests/normal-version-probe.py',$Package)
    Invoke-QA 'actual-packaged-cli-surface' $py @('-I','-B','tests/tool-surface-diagnostics.py')
    Invoke-QA 'real-packaged-httpx-loopback' $py @('-I','-B','tests/check_release_httpx_cli.py')
  }
  'native-core' {
    Invoke-QA 'real-local-native-resume' $py @('-I','-B','tests/resume-probe.py')
    Invoke-QA 'portable-native-core-and-host' $py @('-I','-B','tests/check_codex_tool_discovery.py','normal')
    Invoke-QA 'portable-native-relocated-provider' $py @('-I','-B','tests/check_codex_tool_discovery.py','unknown')
  }
  'browser' {
    Invoke-QA 'portable-browser-host-and-chromium' $py @('-I','-B','tests/check_codex_tool_discovery.py','browser')
    Invoke-QA 'portable-browser-mcp' $py @('-I','-B','tests/check_browser_mcp_stdio.py')
    Invoke-QA 'portable-offline-converter-native' $node @('tests/offline_converter_smoke.cjs',$Package)
    Invoke-QA 'portable-course-and-ocr-local' $py @('-I','-B','tests/check_r3_course.py')
  }
  'documents-and-build' {
    Invoke-QA 'portable-office-package-native' $py @('-I','-B','tests/check_codex_tool_discovery.py','documents')
    Invoke-QA 'portable-pyinstaller-onedir-runtime' $py @('-I','-B','tests/freeze_smoke.py',$Package)
    Invoke-QA 'portable-ssh-and-sftp-local' $py @('-I','-B','tests/check_ssh_protocol.py')
  }
  'maintenance' {
    Invoke-QA 'portable-npm-root-sandbox' $node @('--test','tests/test_portable_npm.js')
    Invoke-QA 'winps-portable-npm-npx-corepack' $engine @('-NoProfile','-File','tests/test_npm_entrypoints.ps1')
    Invoke-QA 'preserve-and-opt-in-cleanup' $engine @('-NoProfile','-File','tests/test_cleanup_partial_failure.ps1')
    Invoke-QA 'isolation-no-host-read-default' $engine @('-NoProfile','-File','tests/test_isolation_link_boundaries.ps1')
  }
}
if (-not $FunctionalOnly) { Invoke-QA 'trace-trailing-write' $py @('-I','-B',$witness,$tail) }
[Console]::WriteLine(('WINDOWS_SCOPED_PROBES='+($results | ConvertTo-Json -Compress)))
if (@($results.Values | Where-Object { $_ -ne 0 }).Count) {exit 7}
exit 0
