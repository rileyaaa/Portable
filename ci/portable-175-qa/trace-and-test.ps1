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
if ($receipt.exact_source -cne 'f18f95f6c73110017309a72d65a5fa7cf2fbffe1' -or $receipt.exact_members -ne 9138) {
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
$test = Join-Path $package 'tests\run-native.ps1'
Copy-Item -LiteralPath (Join-Path $Kit 'run-native.ps1') -Destination $test
$profile = Join-Path $package 'tmp\qa-harness'
$temp = Join-Path $profile 'Temp'
[void](New-Item -ItemType Directory -Path $temp)
$engine = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$pml = Join-Path $traceDir 'owned.pml'
$csv = Join-Path $traceDir 'owned.csv'
if ($pml.Contains('"') -or $package.Contains('"')) { throw 'Unexpected quote in disposable path.' }
# The collector writes its own trace outside the package; only the independently
# started test process (and its children) belong to the package-owned PID scope.
$monitor = Start-Process $pm -PassThru -ArgumentList @('/AcceptEula','/Quiet','/Minimized','/BackingFile',('"'+$pml+'"'))
try {
    $ready = Start-Process $pm -PassThru -ArgumentList @('/WaitForIdle')
    if (-not $ready.WaitForExit(30000) -or $ready.ExitCode -ne 0) { throw 'Process Monitor did not signal a usable capture.' }
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = $engine
    $psi.Arguments = '-NoLogo -NoProfile -NonInteractive -File "'+$test+'" -Package "'+$package+'"'
    $psi.WorkingDirectory = $package
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    foreach ($entry in @($psi.EnvironmentVariables.Keys)) {
        if ($entry -match '^(?i)(OPENAI_|AZURE_OPENAI_|CODEX_|GH_|GITHUB_TOKEN$|ACTIONS_RUNTIME_TOKEN$|HTTP_PROXY$|HTTPS_PROXY$|ALL_PROXY$)') {
            $psi.EnvironmentVariables.Remove($entry)
        }
    }
    foreach ($name in @('HOME','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','ALLUSERSPROFILE')) {
        $psi.EnvironmentVariables[$name] = $profile
    }
    foreach ($name in @('TMP','TEMP','TMPDIR')) { $psi.EnvironmentVariables[$name] = $temp }
    $psi.EnvironmentVariables['PSModuleAnalysisCachePath'] = 'NUL'
    $psi.EnvironmentVariables['ComSpec'] = Join-Path $env:SystemRoot 'System32\cmd.exe'
    $qa = [Diagnostics.Process]::Start($psi)
    $stdoutTask = $qa.StandardOutput.ReadToEndAsync()
    $stderrTask = $qa.StandardError.ReadToEndAsync()
    if (-not $qa.WaitForExit(3900000)) { throw 'Owned native QA did not finish within the complete-capture window.' }
    $nativeExit = $qa.ExitCode
    $rawOut = $stdoutTask.GetAwaiter().GetResult()
    $null = $stderrTask.GetAwaiter().GetResult()
    # Print only validated probe identifiers, numeric results or known scope lines.
    $summaries = @([regex]::Matches($rawOut,'(?m)^WINDOWS_SCOPED_PROBES=(\{[^\r\n]+\})\r?$'))
    if ($summaries.Count -ne 1) { throw 'Native QA did not produce the safe aggregate.' }
    $properties = ($summaries[0].Groups[1].Value | ConvertFrom-Json).PSObject.Properties
    $safe = [ordered]@{}
    foreach ($item in $properties) {
        if ($item.Name -notmatch '^[a-z-]+$' -or
            ($item.Value -isnot [int] -and $item.Value -isnot [long] -and
             $item.Value -cnotin @('NOT_RUN_GUARD_BLOCKED','NOT_RUN_NO_AUTHORIZATION_OR_FIXTURE','NOT_RUN_REQUIRES_EXPLICIT_EVIDENCE'))) {
            throw 'Unsafe aggregate field.'
        }
        $safe[$item.Name] = $item.Value
    }
    Write-Output ('WINDOWS_SCOPED_PROBES='+($safe | ConvertTo-Json -Compress))
    # Existing controlled native output never goes to the Actions log. These
    # extra lines are exact pass markers or narrowly allowed failure classes.
    $optionalPattern = '(?m)^(WINDOWS_PYINSTALLER_PACKAGED_MODULE_ONEDIR_RELOCATED_EXECUTION=PASS|WINDOWS_PACKAGED_CHROMIUM_CONVERTER_FILE_ENTRY_AND_DOWNLOAD=PASS|PYINSTALLER_PROBE_FAILED=(job_scope|exact_package|not_bundled_python|unexpected_path|linked_path|not_windows_x64_executable|bundled_module_build_failed|frozen_execution_failed|frozen_owned_write_failed|TimeoutExpired|FileNotFoundError|PermissionError|OSError|invalid_input)|CONVERTER_PROBE_FAILED=(job_scope|exact_package|not_bundled_node|path_boundary|path_type|path_reparse|masked_preview|download_name|download_size|download_contents|page_network_or_script_failure|native_invocation))\r?$'
    foreach ($item in @([regex]::Matches($rawOut,$optionalPattern))) {
        Write-Output $item.Groups[1].Value
    }
    $seed = $qa.Id
} finally {
    $stop = Start-Process $pm -PassThru -ArgumentList @('/Terminate')
    if (-not $stop.WaitForExit(30000)) { throw 'Incomplete Process Monitor shutdown.' }
    if (-not $monitor.WaitForExit(30000)) { throw 'Process Monitor log did not close.' }
}
if (-not (Test-Path -LiteralPath $pml -PathType Leaf) -or (Get-Item -LiteralPath $pml).Length -gt 1600000000) { throw 'Trace missing or exceeded bounded capture size; no result.' }
$export = Start-Process $pm -PassThru -ArgumentList @('/Quiet','/OpenLog',('"'+$pml+'"'),'/SaveAs',('"'+$csv+'"'))
if (-not $export.WaitForExit(120000) -or -not (Test-Path -LiteralPath $csv -PathType Leaf)) { throw 'Process Monitor CSV export not observed.' }
$py = Join-Path $package 'tool\python\python.exe'
# Allow only the actually observed, exact Microsoft-signed system binaries.
# Nothing under Host Program Files, real user profile or system Chrome is exempt.
$traceScope = Join-Path $Kit 'trace-scope.py'
& $py -I -B $traceScope --phase candidate-system-images --trace $csv --root $env:SystemRoot --seed $seed | Set-Variable -Name wanted
if ($LASTEXITCODE -ne 0) { throw 'Observed Windows dependency inventory could not be parsed.' }
$trusted = @(foreach ($name in @($wanted | ConvertFrom-Json)) {
    $sig = Get-AuthenticodeSignature -LiteralPath $name
    if ($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -match 'Microsoft (Corporation|Windows)') { $name }
})
$listPath = Join-Path $traceDir 'reviewed-system-images.json'
[IO.File]::WriteAllText($listPath,(ConvertTo-Json -InputObject $trusted -Compress),(New-Object Text.UTF8Encoding($false)))
Write-Output ('EXACT_SIGNED_SYSTEM_IMAGES='+$trusted.Count)
& $py -I -B $traceScope --phase count --trace $csv --root $env:SystemRoot --seed $seed --package $package --tool (Join-Path $package 'tests\check_candidate_windows_trace.py') --positive (Join-Path $package 'tmp\qa-trace-owned-write.txt') --attested-system-files $listPath
$traceExit = $LASTEXITCODE
Write-Output ('NATIVE_AND_TRACE pending_full_gate native_exit='+$nativeExit+' trace_exit='+$traceExit)
if ($traceExit -ne 0 -or $nativeExit -ne 0) { exit 7 }
throw 'The draft runner cannot declare full acceptance without reviewed coverage receipts.'

