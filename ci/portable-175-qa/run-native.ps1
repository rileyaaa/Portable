#Requires -Version 5.1
param([Parameter(Mandatory=$true)][string]$Package)
$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -cne 'github-hosted') { throw 'Only an authorized disposable Windows runner is allowed.' }
Set-Location -LiteralPath $Package
$py = Join-Path $Package 'tool\python\python.exe'
$bat = Join-Path $Package '启动Codex.bat'
$results = [ordered]@{}
function Invoke-QA([string]$Name,[string]$Exe,[string[]]$Arguments) {
    & $Exe @Arguments
    $script:results[$Name] = [int]$LASTEXITCODE
}
$positive = Join-Path $Package 'tmp\qa-trace-owned-write.txt'
Invoke-QA 'package-native-python-and-trace-positive' $py @('-I','-B','-c',
    'from pathlib import Path; import sys; p=Path(sys.argv[1]); p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b"package-owned synthetic trace control")',
    $positive)
if (-not (Test-Path -LiteralPath $positive -PathType Leaf)) { throw 'Positive trace witness file was not produced.' }
Invoke-QA 'normal-bat-with-native-cli' $env:ComSpec @('/d','/s','/c',('""'+$bat+'" --portable-auth api --version"'))
Invoke-QA 'actual-packaged-cli-surface' $py @('-I','-B','tests/tool-surface.py')
Invoke-QA 'real-local-native-resume' $py @('-I','-B','tests/resume-probe.py')
Invoke-QA 'real-packaged-httpx-loopback' $py @('-I','-B','tests/check_release_httpx_cli.py')
Invoke-QA 'portable-native-core-and-host' $py @('-I','-B','tests/check_codex_tool_discovery.py','normal')
Invoke-QA 'portable-native-relocated-provider' $py @('-I','-B','tests/check_codex_tool_discovery.py','unknown')
Invoke-QA 'portable-browser-host-and-chromium' $py @('-I','-B','tests/check_codex_tool_discovery.py','browser')
Invoke-QA 'portable-office-package-native' $py @('-I','-B','tests/check_codex_tool_discovery.py','documents')
Invoke-QA 'portable-browser-mcp' $py @('-I','-B','tests/check_browser_mcp_stdio.py')
Invoke-QA 'portable-ssh-and-sftp-local' $py @('-I','-B','tests/check_ssh_protocol.py')
Invoke-QA 'portable-course-and-ocr-local' $py @('-I','-B','tests/check_r3_course.py')
Invoke-QA 'portable-npm-root-sandbox' (Join-Path $Package 'tool\node\node.exe') @('--test','tests/test_portable_npm.js')
$engine = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
Invoke-QA 'winps-portable-npm-npx-corepack' $engine @('-NoProfile','-File','tests/test_npm_entrypoints.ps1')
Invoke-QA 'preserve-and-opt-in-cleanup' $engine @('-NoProfile','-File','tests/test_cleanup_partial_failure.ps1')
Invoke-QA 'isolation-no-host-read-default' $engine @('-NoProfile','-File','tests/test_isolation_link_boundaries.ps1')
$results['adb-native'] = 'NOT_RUN_GUARD_BLOCKED'
$results['official-login'] = 'NOT_RUN_NO_AUTHORIZATION_OR_FIXTURE'
$results['full-variable-and-executable-coverage'] = 'NOT_RUN_REQUIRES_EXPLICIT_EVIDENCE'
[Console]::WriteLine(('WINDOWS_SCOPED_PROBES='+($results | ConvertTo-Json -Compress)))
if (@($results.Values | Where-Object { $_ -is [int] -and $_ -ne 0 }).Count -ne 0) { exit 7 }
exit 0

