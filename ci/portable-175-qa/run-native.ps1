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
# Windows PowerShell 5.1 native marshalling can strip inline Python's quotes.
$positiveScript = Join-Path $Package 'tests\qa-trace-write-positive.py'
if (Test-Path -LiteralPath $positiveScript) { throw 'Trace witness script unexpectedly exists.' }
[IO.File]::WriteAllText($positiveScript,@'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.parent.mkdir(parents=True, exist_ok=True)
p.write_bytes(b"package-owned synthetic trace control")
'@,[Text.Encoding]::ASCII)
Invoke-QA 'package-native-python-and-trace-positive' $py @('-I','-B',$positiveScript,$positive)
if (-not (Test-Path -LiteralPath $positive -PathType Leaf)) { throw 'Positive trace witness file was not produced.' }
# Pass the intentional cmd.exe quoting unchanged for the space/non-ASCII package root.
$batStart = New-Object Diagnostics.ProcessStartInfo
$batStart.FileName = $env:ComSpec
$batStart.Arguments = '/d /s /c ""'+$bat+'" --portable-auth=api --version"'
$batStart.UseShellExecute = $false
$batStart.WorkingDirectory = $Package
$batStart.RedirectStandardOutput = $true
$batStart.RedirectStandardError = $true
$batProcess = [Diagnostics.Process]::Start($batStart)
$batStdout = $batProcess.StandardOutput.ReadToEndAsync()
$batStderr = $batProcess.StandardError.ReadToEndAsync()
if (-not $batProcess.WaitForExit(45000)) { throw 'Native version witness timed out.' }
$batLine = $batStdout.GetAwaiter().GetResult()
$null = $batStderr.GetAwaiter().GetResult()
$results['normal-bat-with-native-cli'] = if ($batProcess.ExitCode -eq 0 -and
    $batLine -match '(?m)^codex-cli 0\.175\.0\s*$') { 0 } else { 1 }
Invoke-QA 'actual-packaged-cli-surface' $py @('-I','-B','tests/tool-surface.py')
Invoke-QA 'real-local-native-resume' $py @('-I','-B','tests/resume-probe.py')
Invoke-QA 'portable-pyinstaller-onedir-runtime' $py @('-I','-B','tests/freeze_smoke.py',$Package)
$node = Join-Path $Package 'tool\node\node.exe'
Invoke-QA 'portable-offline-converter-native' $node @('tests/offline_converter_smoke.cjs',$Package)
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

