#Requires -Version 5.1
# Real BAT -> launcher -> pinned native client, with synthetic API settings only.
param([switch]$BatPreflightOnly)
$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { throw 'This integration check requires Windows.' }
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'tool/automation/portable-automation.ps1')
[void](New-AutomationDirectory -Root $root -Path (Join-Path $root 'tmp'))
$owned = New-AutomationDirectory -Root $root -Path (Join-Path $root ('tmp/launcher-smoke-' + [Guid]::NewGuid().ToString('N')))
$fixture = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'Portable initial')
$cwd = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'unrelated cwd')
$utf8 = New-Object Text.UTF8Encoding($false)
$systemDir = [Environment]::SystemDirectory
$trustedCmd = Join-Path $systemDir 'cmd.exe'
$trustedEngine = Join-Path $systemDir 'WindowsPowerShell\v1.0\powershell.exe'
$entry = ([string][char]0x542f + [char]0x52a8 + 'AI.bat')
$maintenance = ([string][char]0x542f + [char]0x52a8 + 'Codex-' + [char]0x7ef4 + [char]0x62a4 + [char]0x6a21 + [char]0x5f0f + '.bat')
function Invoke-OwnedSmokeProcess {
    param([Diagnostics.ProcessStartInfo]$StartInfo, [switch]$ExpectFailure, [int]$ExpectedExitCode = -1, [string]$InputText = '', [string]$InputPrompt = '',
          [ValidateSet('Writer','Raw')][string]$InputMode = 'Writer', [hashtable]$InputProbe = $null)
    $p = New-Object Diagnostics.Process
    $p.StartInfo = $StartInfo
    try {
        [void]$p.Start()
        if ($null -ne $InputProbe) {
            $InputProbe['CodePage'] = $p.StandardInput.Encoding.CodePage
            $InputProbe['PreambleLength'] = $p.StandardInput.Encoding.GetPreamble().Length
        }
        $err = $p.StandardError.ReadToEndAsync()
        $prefix = ''
        if ($InputPrompt.Length) {
            if (-not $InputText.Length) { throw 'Interactive smoke requires a line of input.' }
            # Wait for the real CMD prompt, including its trailing space and
            # lack of a newline. Do not feed the earlier WinPS process.
            $seen = New-Object Text.StringBuilder
            $one = New-Object 'char[]' 1
            $clock = [Diagnostics.Stopwatch]::StartNew()
            while (-not $seen.ToString().EndsWith($InputPrompt,[StringComparison]::Ordinal)) {
                $remaining = 30000 - $clock.ElapsedMilliseconds
                if ($remaining -le 0 -or $seen.Length -ge 32768) { throw 'Owned menu prompt not reached within its bound.' }
                $read = $p.StandardOutput.ReadAsync($one,0,1)
                if (-not $read.Wait([int]$remaining)) { throw 'Owned menu prompt timed out.' }
                if ($read.GetAwaiter().GetResult() -ne 1) { throw ('Owned menu exited before its prompt: ' + $seen.ToString()) }
                [void]$seen.Append($one[0])
            }
            $prefix = $seen.ToString()
        }
        $out = $p.StandardOutput.ReadToEndAsync()
        if ($InputText.Length) {
            if ($InputMode -ceq 'Raw') {
                if ($InputText -cmatch '[^\x00-\x7F]') { throw 'Raw smoke input must be synthetic ASCII.' }
                $bytes = [Text.Encoding]::ASCII.GetBytes($InputText)
                # Framework may have emitted a preamble at Process.Start:
                # the independent receiver below measures the actual bytes.
                $p.StandardInput.BaseStream.Write($bytes,0,$bytes.Length)
                $p.StandardInput.BaseStream.Flush()
            } else {
                $p.StandardInput.Write($InputText); $p.StandardInput.Flush()
            }
        }
        $p.StandardInput.Close()
        if (-not $p.WaitForExit(180000)) {
            & (Join-Path $env:SystemRoot 'System32/taskkill.exe') /PID $p.Id /T /F 2>&1 | Out-Null
            throw 'Owned launcher smoke process exceeded its finite deadline.'
        }
        $stdout = $prefix + $out.GetAwaiter().GetResult(); $stderr = $err.GetAwaiter().GetResult()
        if ($ExpectFailure) {
            if ($p.ExitCode -eq 0 -or ($ExpectedExitCode -ge 0 -and $p.ExitCode -ne $ExpectedExitCode)) {
                throw ('Expected launcher rejection did not occur; exit=' + $p.ExitCode + "`n" + $stdout + "`n" + $stderr)
            }
            return ($stdout + "`n" + $stderr)
        }
        if ($p.ExitCode -ne 0) { throw ('Synthetic launcher smoke failed; exit=' + $p.ExitCode + "`n" + $stdout + "`n" + $stderr) }
        return $stdout
    } finally {
        if ($null -ne $p) {
            try { if (-not $p.HasExited) { & (Join-Path $env:SystemRoot 'System32/taskkill.exe') /PID $p.Id /T /F 2>&1 | Out-Null } } catch {}
            $p.Dispose()
        }
    }
}
function Test-TrustedSystemEngineLocation {
    # Read-only replay of the legacy predicates in the actual native context.
    # No executable selected by this probe is launched.
    $probe = Join-Path $owned 'engine-location-probe.bat'
    $normal = [regex]::Match([IO.File]::ReadAllText((Join-Path $root $entry)), '(?ms)^:RejectReparse\r?\n.*\z')
    $maint = [regex]::Match([IO.File]::ReadAllText((Join-Path $root $maintenance)), '(?ms)^:RejectReparse\r?\n.*\z')
    if (-not $normal.Success -or -not $maint.Success -or $normal.Value -cne $maint.Value) {
        throw 'Launcher ancestor gates are missing or differ.'
    }
    $probeBody = @'
@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
set "__APPDIR__="
set "_CODEX_CMD_DIR=%__APPDIR__%"
echo R3_ENGINE_APPDIR=[%_CODEX_CMD_DIR%]
if not defined _CODEX_CMD_DIR exit /b 3
for %%A in ("%_CODEX_CMD_DIR%.") do set "_CODEX_CMD_DIR=%%~fA"
echo R3_ENGINE_NORMALIZED=[%_CODEX_CMD_DIR%]
if not "%_CODEX_CMD_DIR:~1,2%"==":\" exit /b 3
if /i not "%_CODEX_CMD_DIR:~-9%"=="\System32" exit /b 3
for %%A in ("%_CODEX_CMD_DIR%\..") do set "_CODEX_WINDOWS_ROOT=%%~fA"
set "_CODEX_BOOTSTRAP_PS=%_CODEX_CMD_DIR%\WindowsPowerShell\v1.0\powershell.exe"
echo R3_ENGINE_WINDOWS_ROOT=[%_CODEX_WINDOWS_ROOT%]
echo R3_ENGINE_WINPS=[%_CODEX_BOOTSTRAP_PS%]
set "_CODEX_LEGACY_FIRST=none"
if not exist "%_CODEX_CMD_DIR%\cmd.exe" exit /b 3
if exist "%_CODEX_CMD_DIR%\cmd.exe\." (echo R3_ENGINE_CMD_DOT_EXISTS=1) else (echo R3_ENGINE_CMD_DOT_EXISTS=0)
if exist "%_CODEX_CMD_DIR%\cmd.exe\." set "_CODEX_LEGACY_FIRST=cmd-dot-exists"
if not exist "%_CODEX_BOOTSTRAP_PS%" exit /b 3
if exist "%_CODEX_BOOTSTRAP_PS%\." (echo R3_ENGINE_WINPS_DOT_EXISTS=1) else (echo R3_ENGINE_WINPS_DOT_EXISTS=0)
if "%_CODEX_LEGACY_FIRST%"=="none" if exist "%_CODEX_BOOTSTRAP_PS%\." set "_CODEX_LEGACY_FIRST=winps-dot-exists"
echo R3_ENGINE_LEGACY_FIRST=%_CODEX_LEGACY_FIRST%
set "_CODEX_ENGINE_ATTR="
for %%A in ("%_CODEX_CMD_DIR%\cmd.exe") do set "_CODEX_ENGINE_ATTR=%%~aA"
echo R3_ENGINE_CMD_ATTR=%_CODEX_ENGINE_ATTR%
if not defined _CODEX_ENGINE_ATTR exit /b 3
if not "%_CODEX_ENGINE_ATTR:~0,1%"=="-" exit /b 3
set "_CODEX_ENGINE_ATTR="
for %%A in ("%_CODEX_BOOTSTRAP_PS%") do set "_CODEX_ENGINE_ATTR=%%~aA"
echo R3_ENGINE_WINPS_ATTR=%_CODEX_ENGINE_ATTR%
if not defined _CODEX_ENGINE_ATTR exit /b 3
if not "%_CODEX_ENGINE_ATTR:~0,1%"=="-" exit /b 3
set "CODEX_REPARSE_TARGET=%_CODEX_CMD_DIR%\cmd.exe"
call :RejectReparse
if errorlevel 1 exit /b 3
echo R3_ENGINE_CMD_REPARSE=PASS
set "CODEX_REPARSE_TARGET=%_CODEX_BOOTSTRAP_PS%"
call :RejectReparse
if errorlevel 1 exit /b 3
echo R3_ENGINE_WINPS_REPARSE=PASS
exit /b 0
'@
    [IO.File]::WriteAllText($probe, ($probeBody.TrimEnd() + [Environment]::NewLine + $normal.Value), $utf8)
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $trustedCmd
    $start.Arguments = '/d /s /c ""' + $probe + '""'
    $start.WorkingDirectory = $cwd
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true; $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = $utf8; $start.StandardErrorEncoding = $utf8
    $poison = Join-Path $owned 'not-a-windows-root'
    $start.EnvironmentVariables['SystemRoot'] = $poison
    $start.EnvironmentVariables['WINDIR'] = $poison
    $start.EnvironmentVariables['ComSpec'] = Join-Path $poison 'cmd.exe'
    $start.EnvironmentVariables['__APPDIR__'] = $poison + '\'
    $output = Invoke-OwnedSmokeProcess -StartInfo $start
    $expected = @{
        APPDIR = $systemDir.TrimEnd('\') + '\'
        NORMALIZED = $systemDir.TrimEnd('\')
        WINDOWS_ROOT = [Environment]::GetFolderPath('Windows').TrimEnd('\')
        WINPS = $trustedEngine
    }
    foreach ($key in $expected.Keys) {
        $line = 'R3_ENGINE_' + $key + '=[' + $expected[$key] + ']'
        if ($output -notmatch ('(?m)^' + [regex]::Escape($line) + '\r?$')) {
            throw ('CMD engine location disagrees with independent OS path: ' + $key + [Environment]::NewLine + $output)
        }
    }
    foreach ($file in @($trustedCmd,$trustedEngine)) {
        $attributes = [IO.File]::GetAttributes($file)
        if (($attributes -band ([IO.FileAttributes]::Directory -bor [IO.FileAttributes]::ReparsePoint)) -ne 0) {
            throw ('System engine is not an ordinary file: ' + $file)
        }
    }
    if ($output -notmatch '(?m)^R3_ENGINE_CMD_REPARSE=PASS\r?$' -or
        $output -notmatch '(?m)^R3_ENGINE_WINPS_REPARSE=PASS\r?$') {
        throw ('Actual BAT ancestor check not proven.' + [Environment]::NewLine + $output)
    }
    return $output
}

function New-OwnedCmdSmokeStartInfo {
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $trustedCmd
    $start.WorkingDirectory = $cwd
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true; $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = $utf8; $start.StandardErrorEncoding = $utf8
    return $start
}

function Set-AsciiSmokeInput([string]$Path,[string]$Text) {
    if ($Text -cmatch '[^\x00-\x7F]') { throw 'Smoke input must be synthetic ASCII.' }
    $bytes = [Text.Encoding]::ASCII.GetBytes($Text)
    [IO.File]::WriteAllBytes($Path,$bytes)
    if ([BitConverter]::ToString([IO.File]::ReadAllBytes($Path)) -cne [BitConverter]::ToString($bytes)) {
        throw 'Synthetic stdin file does not contain the exact requested bytes.'
    }
}

function Test-CmdStdinTransport {
    # Independent controls, not a rewritten production BAT. Same WinPS5.1
    # ProcessStartInfo and prompt-synchronized sender as the real smoke.
    if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) { throw 'CMD stdin probe requires WinPS5.1.' }
    $probeRoot = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'stdin & probe')
    $inspect = Join-Path $probeRoot 'inspect.ps1'
    $bytesBat = Join-Path $probeRoot 'bytes.bat'
    $choiceBat = Join-Path $probeRoot 'choice.bat'
    $inputFile = Join-Path $probeRoot 'ascii-input.txt'
    $line = '2' + [Environment]::NewLine
    Set-AsciiSmokeInput $inputFile $line
    [IO.File]::WriteAllText($inspect, @'
param([ValidateSet('Bytes','Value')][string]$Mode)
$ErrorActionPreference = 'Stop'
if ($Mode -ceq 'Value') {
    $value = [string][Environment]::GetEnvironmentVariable('R3_STDIN_CHOICE')
    $marker = if ($value -ceq '2') { 'EXACT_2' } else { 'OTHER' }
    Write-Output ('R3_CMD_VALUE=' + $marker)
    Write-Output ('R3_CMD_VALUE_LENGTH=' + $value.Length)
} else {
    [Console]::Write('R3_BYTES_READY: ')
    [Console]::Out.Flush()
}
# Only this owned synthetic line is supplied; never inspect user input.
# Drain the inherited pipe even if CMD already consumed a partial line.
$stream = [Console]::OpenStandardInput()
$bytes = New-Object 'System.Collections.Generic.List[byte]'
while (($next = $stream.ReadByte()) -ne -1) {
    if ($bytes.Count -ge 16) { throw 'Synthetic input exceeded its bound.' }
    $bytes.Add([byte]$next)
}
if ($Mode -ceq 'Bytes') {
    [Console]::WriteLine()
    $hex = if ($bytes.Count) { [BitConverter]::ToString($bytes.ToArray()) } else { 'EMPTY' }
    Write-Output ('R3_STDIN_BYTES=' + $hex)
}
exit 0
'@, $utf8)
    [IO.File]::WriteAllText($bytesBat, @'
@echo off
setlocal EnableExtensions DisableDelayedExpansion
"%R3_STDIN_ENGINE%" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%R3_STDIN_INSPECT%" -Mode Bytes
exit /b %ERRORLEVEL%
'@, $utf8)
    [IO.File]::WriteAllText($choiceBat, @'
@echo off
setlocal EnableExtensions DisableDelayedExpansion
if 1==1 (
  set "R3_STDIN_CHOICE="
  set /p "R3_STDIN_CHOICE=R3_CMD_READY: "
  echo.
  setlocal EnableDelayedExpansion
  if "!R3_STDIN_CHOICE!"=="2" (
    endlocal
    echo R3_CMD_BRANCH=EXACT_2
  ) else (
    endlocal
    echo R3_CMD_BRANCH=OTHER
  )
)
"%R3_STDIN_ENGINE%" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%R3_STDIN_INSPECT%" -Mode Value
exit /b %ERRORLEVEL%
'@, $utf8)
    $start = New-OwnedCmdSmokeStartInfo
    # This independent receiver uses only a bounded, owned synthetic session.
    $start.EnvironmentVariables.Clear()
    $win = [Environment]::GetFolderPath('Windows')
    $start.EnvironmentVariables['SystemRoot'] = $win
    $start.EnvironmentVariables['WINDIR'] = $win
    $start.EnvironmentVariables['ComSpec'] = $trustedCmd
    $start.EnvironmentVariables['PATH'] = $systemDir + ';' + (Split-Path -Parent $trustedEngine)
    foreach ($key in @('HOME','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','ALLUSERSPROFILE','PUBLIC','TEMP','TMP','TMPDIR')) {
        $start.EnvironmentVariables[$key] = $probeRoot
    }
    $start.EnvironmentVariables['PSModulePath'] = Join-Path $probeRoot 'ps-modules'
    $start.EnvironmentVariables['PSModuleAnalysisCachePath'] = Join-Path $probeRoot 'module-cache'
    $start.EnvironmentVariables['POWERSHELL_TELEMETRY_OPTOUT'] = '1'
    $start.EnvironmentVariables['R3_STDIN_ENGINE'] = $trustedEngine
    $start.EnvironmentVariables['R3_STDIN_INSPECT'] = $inspect
    $rows = @{}
    foreach ($mode in @('Writer','Raw','File')) {
        $data = @{}
        $got = @{}
        foreach ($sample in @(@{Path=$bytesBat; Prompt='R3_BYTES_READY: '; Key='Bytes'},@{Path=$choiceBat; Prompt='R3_CMD_READY: '; Key='Choice'})) {
            if ($mode -ceq 'File') {
                $start.Arguments = '/d /s /c ""' + $sample.Path + '" < "' + $inputFile + '""'
                $got[$sample.Key] = Invoke-OwnedSmokeProcess -StartInfo $start -InputProbe $data
            } else {
                $start.Arguments = '/d /s /c ""' + $sample.Path + '""'
                $got[$sample.Key] = Invoke-OwnedSmokeProcess -StartInfo $start -InputText $line -InputPrompt $sample.Prompt -InputMode $mode -InputProbe $data
            }
        }
        if ($got.Bytes -cnotmatch '(?m)^R3_STDIN_BYTES=([0-9A-F-]+|EMPTY)\r?$') { throw 'Missing independent synthetic stdin byte receipt.' }
        $hex = $Matches[1]
        if ($got.Choice -cnotmatch '(?m)^R3_CMD_VALUE=(EXACT_2|OTHER)\r?$') { throw 'Missing actual CMD set /p value marker.' }
        $value = $Matches[1]
        if ($got.Choice -cnotmatch '(?m)^R3_CMD_BRANCH=(EXACT_2|OTHER)\r?$') { throw 'Missing independent CMD branch marker.' }
        $branch = $Matches[1]
        if ($got.Choice -cnotmatch '(?m)^R3_CMD_VALUE_LENGTH=([0-9]+)\r?$') { throw 'Missing actual CMD value length.' }
        $length = [int]$Matches[1]
        Write-Host ("R3_CMD_STDIN_PROBE mode=$mode codepage=$($data.CodePage) encoding_preamble_length=$($data.PreambleLength) received_bytes=$hex value=$value value_length=$length branch=$branch")
        if ($value -cne $branch -or ($value -ceq 'EXACT_2' -and $length -ne 1)) { throw 'CMD comparison disagrees with the independently checked set /p value.' }
        $rows[$mode] = @{Bytes=$hex; Value=$value}
    }
    $expected = '32-0D-0A'
    if ($rows.File.Bytes -cne $expected -or $rows.File.Value -cne 'EXACT_2') {
        throw 'Independent BOM-free file control did not deliver exactly 2; refusing to change the smoke transport.'
    }
    # Prefer the same prompt-synchronized pipe if exact. BaseStream alone
    # cannot undo a preamble already written by the Framework StreamWriter.
    # A measured bad pipe may instead use the verified ASCII file as CMD stdin.
    $transport = if ($rows.Raw.Bytes -ceq $expected -and $rows.Raw.Value -ceq 'EXACT_2') { 'Raw' } else { 'File' }
    Write-Host ("R3_CMD_STDIN_TRANSPORT=PASS selected=$transport writer_bytes_exact=$($rows.Writer.Bytes -ceq $expected) writer_value_exact=$($rows.Writer.Value -ceq 'EXACT_2') raw_bytes_exact=$($rows.Raw.Bytes -ceq $expected) raw_value_exact=$($rows.Raw.Value -ceq 'EXACT_2') ascii_file_exact=true")
    return $transport
}

function Test-BatPreflightHardening {
    # Exact shipped BAT bytes, real CMD/WinPS and only synthetic target scripts.
    # The negative fixture substitutes just the preflight command, not its exit gate.
    $transport = Test-CmdStdinTransport
    $base = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'BAT & paths')
    $profiles = @(foreach ($prefix in @('COR','CORECLR')) {
        foreach ($kind in @('ENABLE_PROFILING','PROFILER','PROFILER_PATH')) {
            foreach ($suffix in @('','_32','_64','_ARM32','_ARM64','_X86','_X64')) { $prefix + '_' + $kind + $suffix }
        }
    })
    $cases = @(
        @{Name=$entry; Script='run-ai.ps1'; Args='--version'; Login=$false},
        @{Name=$maintenance; Script='run-codex.ps1'; Args='--version'; Login=$false},
        @{Name='检查隔离.bat'; Script='检查隔离.ps1'; Args='-PromptHostScan'; Login=$false},
        @{Name='检查login_json.bat'; Script='login-json.ps1'; Args='-NoProxyPrompt -Sequential'; Login=$true},
        @{Name='清理缓存.bat'; Script='清理缓存.ps1'; Args='-WhatIf'; Login=$false}
    )
    $index = 0
    foreach ($case in $cases) {
        $index++
        $caseRoot = New-AutomationDirectory -Root $root -Path (Join-Path $base ([string]$index))
        $bat = Join-Path $caseRoot $case.Name
        $source = Join-Path $root $case.Name
        Copy-Item -LiteralPath $source -Destination $bat
        if ((Get-FileHash -LiteralPath $bat).Hash -cne (Get-FileHash -LiteralPath $source).Hash) { throw 'BAT probe bytes differ from shipped entry' }
        $target = Join-Path $caseRoot $case.Script
        [IO.File]::WriteAllText($target, @'
$expected = '-Dmaven.repo.local="' + (Join-Path $PSScriptRoot 'cache\maven') + '"'
if ($env:MAVEN_OPTS -cne $expected) { throw 'MAVEN_OPTS does not retain the literal quoted path' }
foreach ($name in ($env:PORTABLE_TEST_PROFILE_NAMES -split ',')) {
    if ([Environment]::GetEnvironmentVariable($name)) { throw 'Inherited profiling setting survived' }
}
if ($env:PORTABLE_TEST_LOGIN_EXPECT -eq 'none') {
    if ($env:CODEX_LOGIN_JSON_PROXY_MODE_OVERRIDE) { throw 'Inherited login override survived argument entry' }
} elseif ($env:PORTABLE_TEST_LOGIN_EXPECT -ne 'skip') {
    if ($env:CODEX_LOGIN_JSON_PROXY_MODE_OVERRIDE -cne $env:PORTABLE_TEST_LOGIN_EXPECT) {
        throw ('Interactive selection was not applied: expected=' + $env:PORTABLE_TEST_LOGIN_EXPECT + '; actual=' + $env:CODEX_LOGIN_JSON_PROXY_MODE_OVERRIDE)
    }
    if ($env:PORTABLE_TEST_LOGIN_EXPECT -eq 'proxy') {
        if ($env:CODEX_PROXY_ENABLED -cne 'true' -or $env:CODEX_PROXY_BYPASS_MODEL -cne 'false') { throw 'Interactive proxy flags differ' }
    } elseif ($env:CODEX_PROXY_ENABLED -cne 'false') { throw 'Interactive direct flag differs' }
    if ($env:PORTABLE_TEST_MENU_INJECTED) { throw 'Menu input was interpreted as a command' }
}
Write-Output 'BAT_ENV_OK'
exit 0
'@, $utf8)
        $start = New-OwnedCmdSmokeStartInfo
        $start.Arguments = '/d /s /c ""' + $bat + '" ' + $case.Args + '"'
        $start.EnvironmentVariables['ERRORLEVEL'] = '99'
        $start.EnvironmentVariables['PORTABLE_TEST_PROFILE_NAMES'] = $profiles -join ','
        foreach ($name in $profiles) { $start.EnvironmentVariables[$name] = 'synthetic-invalid-profile-value' }
        $start.EnvironmentVariables['CODEX_LOGIN_JSON_PROXY_MODE_OVERRIDE'] = 'proxy'
        $start.EnvironmentVariables['PORTABLE_TEST_LOGIN_EXPECT'] = if ($case.Login) {'none'} else {'skip'}
        $output = Invoke-OwnedSmokeProcess -StartInfo $start
        if ($output -notmatch 'BAT_ENV_OK') { throw ('Actual BAT environment probe failed: ' + $case.Name) }
        if ($case.Login) {
            $start.Arguments = '/d /s /c ""' + $bat + '""'
            $start.EnvironmentVariables['LOGIN_JSON_PROXY_CHOICE'] = '2'
            $start.EnvironmentVariables.Remove('PORTABLE_TEST_MENU_INJECTED')
            foreach ($choice in @(
                @{Label='explicit-1'; Input='1'; Expected='direct'},
                @{Label='explicit-2'; Input='2'; Expected='proxy'},
                @{Label='empty-default'; Input=''; Expected='direct'},
                @{Label='invalid-22'; Input='22'; Expected='direct'},
                @{Label='literal-metacharacters'; Input='2" & set "PORTABLE_TEST_MENU_INJECTED=1" & rem "'; Expected='direct'},
                @{Label='literal-expansion'; Input='!2!%LOGIN_JSON_PROXY_CHOICE%^|'; Expected='direct'}
            )) {
                $start.EnvironmentVariables['PORTABLE_TEST_LOGIN_EXPECT'] = $choice.Expected
                $start.EnvironmentVariables['CODEX_LOGIN_JSON_PROXY_MODE_OVERRIDE'] = if ($choice.Expected -ceq 'proxy') {'direct'} else {'proxy'}
                $prompt = 'Use local proxy? (1/2, Enter=1): '
                $line = $choice.Input + [Environment]::NewLine
                try {
                    if ($transport -ceq 'Raw') {
                        $start.Arguments = '/d /s /c ""' + $bat + '""'
                        $output = Invoke-OwnedSmokeProcess -StartInfo $start -InputPrompt $prompt -InputText $line -InputMode Raw
                    } else {
                        # A known-bad Framework pipe must not contaminate the
                        # real BAT's stdin. CMD redirects the exact ASCII file;
                        # the actual menu/set /p and target are still executed.
                        $inputFile = Join-Path $caseRoot 'menu-input.txt'
                        Set-AsciiSmokeInput $inputFile $line
                        $start.Arguments = '/d /s /c ""' + $bat + '" < "' + $inputFile + '""'
                        $output = Invoke-OwnedSmokeProcess -StartInfo $start
                    }
                } catch { throw ('Interactive login case ' + $choice.Label + ': ' + $_.Exception.Message) }
                if (-not $output.Contains($prompt) -or $output -notmatch 'BAT_ENV_OK') { throw ('Actual menu prompt or selection was not observed: ' + $choice.Label) }
                Write-Output ('PASS actual interactive login menu: ' + $choice.Label + ' -> ' + $choice.Expected + ' stdin=' + $transport)
            }
        }
        $raw = [IO.File]::ReadAllText($bat)
        $match = [regex]::Matches($raw, '(?m)^"%_CODEX_BOOTSTRAP_PS%" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command [^\r\n]+')
        if ($match.Count -ne 1) { throw 'Cannot locate unique actual BAT preflight' }
        $negative = '"%_CODEX_BOOTSTRAP_PS%" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "foreach($name in ($env:PORTABLE_TEST_PROFILE_NAMES -split '','')) { if ([Environment]::GetEnvironmentVariable($name)) { exit 8 } }; Write-Output ''FIRST_WINPS_ENV_OK''; exit -7" <nul'
        [IO.File]::WriteAllText($bat,$raw.Replace($match[0].Value,$negative),$utf8)
        $start.Arguments = '/d /s /c ""' + $bat + '" ' + $case.Args + '"'
        $start.EnvironmentVariables['ERRORLEVEL'] = '0'
        $start.EnvironmentVariables['PORTABLE_TEST_LOGIN_EXPECT'] = if ($case.Login) {'none'} else {'skip'}
        $output = Invoke-OwnedSmokeProcess -StartInfo $start -ExpectFailure -ExpectedExitCode 3
        if ($output -notmatch 'FIRST_WINPS_ENV_OK' -or $output -match 'BAT_ENV_OK') { throw ('Negative child status or first-engine environment proof failed: ' + $case.Name) }
        Write-Output ('PASS BAT ampersand path, inherited ERRORLEVEL/profiling, negative preflight: ' + $case.Name)
    }
    Write-Output "R3_FINAL_BAT_HARDENING=PASS entries=5 negative_exit=5 first_winps_env=5 login_argument=1 interactive=6 prompt_observed=6 empty_default=1 invalid_input=3 stdin=$transport"
}

function Test-CleanupPlanFailure([string]$PackageRoot, [string]$Sentinel) {
    # Owned synthetic directory ACL only. No host-wide security changes.
    $blocked = Join-Path $PackageRoot 'home\plan-denied'
    [void](New-AutomationDirectory -Root $root -Path $blocked)
    $originalAcl = Get-Acl -LiteralPath $blocked
    $denyAcl = Get-Acl -LiteralPath $blocked
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $rule = [Security.AccessControl.FileSystemAccessRule]::new($sid,[Security.AccessControl.FileSystemRights]::ListDirectory,[Security.AccessControl.AccessControlType]::Deny)
    $denyAcl.AddAccessRule($rule)
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $trustedCmd
    $start.WorkingDirectory = $cwd
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true; $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = $utf8; $start.StandardErrorEncoding = $utf8
    $start.EnvironmentVariables['ERRORLEVEL'] = '0'
    $bat = Join-Path $PackageRoot '清理缓存.bat'
    $sentinelHash = (Get-FileHash -LiteralPath $Sentinel).Hash
    try {
        Set-Acl -LiteralPath $blocked -AclObject $denyAcl
        $denied = $false
        try { $null = Get-ChildItem -LiteralPath $blocked -Force -ErrorAction Stop }
        catch { $denied = $_.CategoryInfo.Category -in @('PermissionDenied','SecurityError') }
        if (-not $denied) { throw 'Owned ACL negative control did not produce Access Denied' }
        # Only an explicit reset selects home and tmp in these owned fixtures.
        foreach ($arg in @('-CleanAll -PreserveWork -WhatIf','-CleanAll -PreserveWork -Yes')) {
            $start.Arguments = '/d /s /c ""' + $bat + '" ' + $arg + '"'
            $output = Invoke-OwnedSmokeProcess -StartInfo $start -ExpectFailure -ExpectedExitCode 1
            if ($output -notmatch 'CLEANUP_PLAN_FAILED rows=0' -or
                -not [IO.File]::Exists($Sentinel) -or (Get-FileHash -LiteralPath $Sentinel).Hash -cne $sentinelHash) {
                throw ('Incomplete zero-row plan reported success or changed data: ' + $arg + ' ' + $output)
            }
        }
    } finally {
        Set-Acl -LiteralPath $blocked -AclObject $originalAcl
    }
    $start.Arguments = '/d /s /c ""' + $bat + '" -CleanAll -PreserveWork -Yes"'
    $null = Invoke-OwnedSmokeProcess -StartInfo $start
    if ([IO.Directory]::Exists($blocked) -or [IO.File]::Exists($Sentinel)) { throw 'Explicit reset did not remove owned test residue' }
    Write-Output 'R3_CLEANUP_PLAN=PASS access_denied_preview=1 access_denied_execute=1 empty_plan_exit1=2 normal_cleanup_exit0=1'
}

function Test-R4RepackExecutionPolicy {
    # Use shipped BAT bytes and the actual launcher functions/config, but no
    # credentials, native Codex session, or changes to machine/user policies.
    foreach ($bat in @($entry,$maintenance)) {
        $probe = New-AutomationDirectory -Root $root -Path (Join-Path $owned ('policy-' + [Guid]::NewGuid().ToString('N')))
        Copy-Item -LiteralPath (Join-Path $root $bat) -Destination (Join-Path $probe $bat)
        Copy-Item -LiteralPath (Join-Path $root 'env.ps1') -Destination (Join-Path $probe 'env.ps1')
        Copy-Item -LiteralPath (Join-Path $root 'run-ai.ps1') -Destination $probe
        Copy-Item -LiteralPath (Join-Path $root 'run-codex.ps1') -Destination (Join-Path $probe 'production-launcher.ps1')
        [IO.File]::WriteAllText((Join-Path $probe 'codex.exe'),'owned marker; never executed',$utf8)
        [IO.File]::WriteAllText((Join-Path $probe 'run-codex.ps1'),@'
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$policy = 'PSExecutionPolicyPreference'
if ($env:PSExecutionPolicyPreference -cne 'Bypass' -or (Get-ExecutionPolicy -Scope Process) -ne 'Bypass') { throw 'Actual BAT did not establish process policy.' }
$policyScopes = (Get-ExecutionPolicy -List | ForEach-Object { "$($_.Scope)=$($_.ExecutionPolicy)" }) -join ';'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Root 'production-launcher.ps1'),[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'Actual launcher parse failed.' }
foreach ($name in @('Get-CodexTrustedWindowsRoot','Reset-CodexTrustedSystemEnvironment','Get-PortableFixedChildEnvironmentNames','Clear-UnconfiguredPortableEnvironment','Get-ConfiguredHeaderEnvironmentVariableNames','Set-ProcessEnvironmentValue','Set-CodexChildPortableEnvironment')) {
    $defs=@($ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -ceq $name},$true))
    if ($defs.Count -ne 1) { throw 'Missing production function.' }
    . ([scriptblock]::Create($defs[0].Extent.Text))
}
# The modeled client with no other scopes is Restricted if Process is
# absent; do not change the real runner's configured policies to force it.
function Model-ClientFallback { if ($env:PSExecutionPolicyPreference) { return $env:PSExecutionPolicyPreference }; return 'Restricted' }
$originalPolicy = $env:PSExecutionPolicyPreference
try {
    Remove-Item Env:PSExecutionPolicyPreference
    if ((Model-ClientFallback) -cne 'Restricted') { throw 'Negative client fallback did not reproduce.' }
    $actualFallback = Get-ExecutionPolicy
} finally { $env:PSExecutionPolicyPreference = $originalPolicy }
Clear-UnconfiguredPortableEnvironment
if ((Model-ClientFallback) -cne 'Bypass' -or (Get-ExecutionPolicy -Scope Process) -ne 'Bypass') { throw 'Launcher lost its actual process policy.' }
. (Join-Path $Root 'env.ps1')
if ($env:CODEX_PORTABLE_PROFILE -cne 'strict' -or $env:CODEX_INSTALL_DIR -ine $Root) { throw 'Actual env.ps1 was not loaded.' }
$PortableWindowsRoot = Get-CodexTrustedWindowsRoot
$PortablePsModules = Join-Path $PSHOME 'Modules'
$env:CODEX_ENV_HTTP_HEADERS_TOML = '{ "X-Policy" = "psexecutionpolicypreference" }'
$psi = New-Object Diagnostics.ProcessStartInfo
$psi.FileName = Join-Path $PortableWindowsRoot 'System32\cmd.exe'
$psi.Arguments = '/d /c "if defined PSExecutionPolicyPreference (exit /b 41) else (exit /b 0)"'
$psi.WorkingDirectory=$Root; $psi.UseShellExecute=$false; $psi.CreateNoWindow=$true
Set-CodexChildPortableEnvironment -ProcessStartInfo $psi
if ($psi.EnvironmentVariables.ContainsKey($policy)) { throw 'Codex child environment includes Process policy.' }
$child=[Diagnostics.Process]::Start($psi)
try { if (-not $child.WaitForExit(10000)) { $child.Kill(); throw 'Owned native check timeout.' }; if ($child.ExitCode -ne 0) { throw 'Native child received policy.' } } finally { $child.Dispose() }
if (((Get-ExecutionPolicy -List | ForEach-Object { "$($_.Scope)=$($_.ExecutionPolicy)" }) -join ';') -cne $policyScopes) { throw 'Policy scopes changed.' }
Write-Output ('R4_REPACK_POLICY=PASS actual_bat=1 real_env=1 native_child=1 model_without_process=Restricted actual_without_process='+$actualFallback)
'@,$utf8)
        $start=New-OwnedCmdSmokeStartInfo
        $start.Arguments='/d /s /c ""'+(Join-Path $probe $bat)+'" --version"'
        $output=Invoke-OwnedSmokeProcess -StartInfo $start
        if ($output -notmatch 'R4_REPACK_POLICY=PASS actual_bat=1 real_env=1 native_child=1 model_without_process=Restricted') { throw 'Actual BAT policy evidence missing.' }
        Write-Output $output.Trim()
    }
}

function Test-R4RepackLogoutHelp([string]$PackageRoot) {
    # A synthetic profile, never a real login, through both actual BAT entries.
    $fixtureHome = Join-Path $PackageRoot 'home'
    [void](New-AutomationDirectory -Root $PackageRoot -Path $fixtureHome)
    $paths = @('auth.json','auth-account-json.json','auth-browser.json','mode','config.toml','portable-extensions.toml')
    $saved = @{}
    foreach ($leaf in $paths) {
        $path = Join-Path $fixtureHome $leaf
        $saved[$leaf] = if ([IO.File]::Exists($path)) { [IO.File]::ReadAllBytes($path) } else { $null }
        [IO.File]::WriteAllText($path,('synthetic help state '+$leaf),$utf8)
    }
    try {
        foreach ($bat in @($entry,$maintenance)) {
            foreach ($command in @('--portable-auth browser logout --help','--portable-auth account_json logout -h','help logout')) {
                $psi = New-OwnedCmdSmokeStartInfo
                $psi.Arguments = '/d /s /c ""' + (Join-Path $PackageRoot $bat) + '" ' + $command + '"'
                $result = Invoke-OwnedSmokeProcess -StartInfo $psi
                if ($result -notmatch 'Usage: Codex launcher') { throw 'Logout help did not use read-only entry.' }
                foreach ($leaf in $paths) {
                    if ([IO.File]::ReadAllText((Join-Path $fixtureHome $leaf)) -cne ('synthetic help state '+$leaf)) { throw 'Logout help altered persistent state.' }
                }
                foreach ($leaf in @('logout-browser.block','logout-account_json.block','auth-transition.block')) {
                    if ([IO.File]::Exists((Join-Path $fixtureHome $leaf))) { throw 'Logout help wrote a transition marker.' }
                }
            }
        }
    } finally {
        foreach ($leaf in $paths) {
            $path=Join-Path $fixtureHome $leaf
            if ($null -eq $saved[$leaf]) { [IO.File]::Delete($path) }
            else { [IO.File]::WriteAllBytes($path,[byte[]]$saved[$leaf]) }
        }
    }
    Write-Output 'R4_REPACK_LOGOUT_HELP=PASS actual_bat=6 persistent_bytes=unchanged'
}

function Test-AuthSnapshotExitPrecedence([string]$PackageRoot) {
    # Actual atomic replacement with an exclusively locked synthetic destination.
    # Only the injected copy-exception negative uses a mock, never real credentials.
    $Root = $PackageRoot
    $tokens = $null; $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $Root 'run-codex.ps1'), [ref]$tokens, [ref]$errors)
    if ($errors.Count -or $ast.Extent.Text -notmatch 'Invoke-CodexChild -LaunchArgs @\(\$CodexLaunchArgs\)\s*\r?\n\s*\$script:PortableLifecycleExitCode = \$script:CodexProcessExitCode') {
        throw 'Child status is not immediately preserved in production'
    }
    foreach ($name in @('Test-IsUnderDirectory','Assert-PortablePath','Assert-PortableRegularInputFile','Test-CodexAuthFile','Move-TemporaryFileIntoPlace',
                         'Copy-CodexAuthAtomic','Get-CodexLogoutBlockPath','Test-CodexLogoutBlocked','Save-PortableLifecycleAuthSnapshots','Resolve-PortableLifecycleExitCode')) {
        $nodes = @($ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -ceq $name}, $true))
        if ($nodes.Count -ne 1) { throw ('Missing actual auth lifecycle function: ' + $name) }
        . ([scriptblock]::Create($nodes[0].Extent.Text))
    }
    $dir = New-AutomationDirectory -Root $Root -Path (Join-Path $Root ('tmp/auth-snapshot-proof-' + [Guid]::NewGuid().ToString('N')))
    $ActiveAuthPath = Join-Path $dir 'auth.json'
    $AccountJsonAuthPath = Join-Path $dir 'auth-account-json.json'
    $BrowserAuthPath = Join-Path $dir 'auth-browser.json'
    $activeText = '{"auth_mode":"chatgpt","OPENAI_API_KEY":null,"tokens":{"access_token":"SYNTHETIC_PRIVATE_AUTH_SENTINEL","refresh_token":""}}'
    $oldText = '{"auth_mode":"chatgpt","OPENAI_API_KEY":null,"tokens":{"access_token":"SYNTHETIC_PREVIOUS","refresh_token":""}}'
    [IO.File]::WriteAllText($ActiveAuthPath,$activeText,$utf8)
    [IO.File]::WriteAllText($AccountJsonAuthPath,$oldText,$utf8)
    [IO.File]::WriteAllText($BrowserAuthPath,$oldText,$utf8)
    $oldHome = $env:CODEX_HOME
    $oldExit = Get-Variable -Name PortableLifecycleExitCode -Scope Script -ValueOnly -ErrorAction SilentlyContinue
    $oldCleanup = Get-Variable -Name PortableLifecycleCleanupSucceeded -Scope Script -ValueOnly -ErrorAction SilentlyContinue
    try {
        $env:CODEX_HOME = $dir
        foreach ($mode in @('account_json','browser')) {
            $dest = if ($mode -eq 'account_json') {$AccountJsonAuthPath} else {$BrowserAuthPath}
            $handle = [IO.File]::Open($dest,[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
            try {
                foreach ($code in @(0,7)) {
                    $script:PortableLifecycleExitCode = $code
                    $script:PortableLifecycleCleanupSucceeded = $true
                    $output = Save-PortableLifecycleAuthSnapshots -AccountJson ($mode -eq 'account_json') -Browser ($mode -eq 'browser') -ActivePath $ActiveAuthPath -AccountPath $AccountJsonAuthPath -BrowserPath $BrowserAuthPath *>&1 | Out-String
                    $expected = if ($code -eq 0) {4} else {$code}
                    if ($script:PortableLifecycleCleanupSucceeded -or $script:PortableLifecycleExitCode -ne $code -or
                        (Resolve-PortableLifecycleExitCode -ChildExitCode $script:PortableLifecycleExitCode -CleanupSucceeded $script:PortableLifecycleCleanupSucceeded) -ne $expected -or
                        $output -notmatch 'Credential snapshot cleanup failed' -or $output -match 'SYNTHETIC_PRIVATE_AUTH_SENTINEL') {
                        throw 'Atomic snapshot failure changed child status or exposed synthetic credential'
                    }
                }
            } finally { $handle.Dispose() }
            if ([IO.File]::ReadAllText($dest) -cne $oldText) { throw 'Failed replacement modified prior snapshot' }
            $script:PortableLifecycleExitCode = 0
            $script:PortableLifecycleCleanupSucceeded = $true
            Save-PortableLifecycleAuthSnapshots -AccountJson ($mode -eq 'account_json') -Browser ($mode -eq 'browser') -ActivePath $ActiveAuthPath -AccountPath $AccountJsonAuthPath -BrowserPath $BrowserAuthPath
            if (-not $script:PortableLifecycleCleanupSucceeded -or [IO.File]::ReadAllText($dest) -cne $activeText -or
                (Resolve-PortableLifecycleExitCode -ChildExitCode 0 -CleanupSucceeded $script:PortableLifecycleCleanupSucceeded) -ne 0) {
                throw 'Actual unlocked atomic snapshot failed'
            }
        }
        # Existing source must be readable as well as the destination writable.
        $handle = [IO.File]::Open($ActiveAuthPath,[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
        try {
            $script:PortableLifecycleCleanupSucceeded = $true
            $output = Save-PortableLifecycleAuthSnapshots -AccountJson $true -Browser $false -ActivePath $ActiveAuthPath -AccountPath $AccountJsonAuthPath -BrowserPath $BrowserAuthPath *>&1 | Out-String
            if ($script:PortableLifecycleCleanupSucceeded -or $output -notmatch 'Credential snapshot cleanup failed') { throw 'Unreadable source was reported as success.' }
        } finally { $handle.Dispose() }
        function Copy-CodexAuthAtomic { param($Source,$Destination) throw 'SYNTHETIC_PRIVATE_AUTH_SENTINEL' }
        foreach ($code in @(0,7)) {
            $script:PortableLifecycleExitCode = $code
            $script:PortableLifecycleCleanupSucceeded = $true
            $output = Save-PortableLifecycleAuthSnapshots -AccountJson $true -Browser $false -ActivePath $ActiveAuthPath -AccountPath $AccountJsonAuthPath -BrowserPath $BrowserAuthPath *>&1 | Out-String
            $expected = if ($code -eq 0) {4} else {$code}
            if ($script:PortableLifecycleCleanupSucceeded -or
                (Resolve-PortableLifecycleExitCode -ChildExitCode $script:PortableLifecycleExitCode -CleanupSucceeded $script:PortableLifecycleCleanupSucceeded) -ne $expected -or
                $output -match 'SYNTHETIC_PRIVATE_AUTH_SENTINEL') { throw 'Injected copy failure was not safely classified' }
        }
        Write-Output 'R3_AUTH_SNAPSHOT_EXIT=PASS actual_locked_replace=4 actual_unlocked=2 injected_copy=2 child_0_cleanup_4=true child_7_preserved=true'
    } finally {
        $env:CODEX_HOME = $oldHome
        $script:PortableLifecycleExitCode = $oldExit
        $script:PortableLifecycleCleanupSucceeded = $oldCleanup
    }
}

function Test-AuxiliaryBatEntries {
    # Actual shipped scripts from the already exact-verified extraction.
    # No real credentials, external requests or host scan; cleanup only in the owned fixture.
    $aux = New-AutomationDirectory -Root $root -Path (Join-Path $owned '辅助 BAT')
    $bad = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'aux;reject')
    $cases = @(
        @{ Name='检查隔离.bat'; Script='检查隔离.ps1'; Args='-PromptHostScan'; InputText=('n' + [Environment]::NewLine) },
        @{ Name='检查login_json.bat'; Script='login-json.ps1'; Args='-NoProxyPrompt -Sequential'; InputText='' },
        @{ Name='清理缓存.bat'; Script='清理缓存.ps1'; Args='-WhatIf'; InputText='' }
    )
    $files = @('env.ps1','run-codex.ps1','codex.exe','tool/automation/portable-automation.ps1')
    foreach ($case in $cases) { $files += @($case.Name,$case.Script) }
    foreach ($relative in $files) {
        $source = Assert-AutomationPath -Root $root -Path (Join-Path $root $relative)
        $target = Join-Path $aux $relative
        [void](New-AutomationDirectory -Root $root -Path (Split-Path -Parent $target))
        Copy-Item -LiteralPath $source -Destination $target
        if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -cne (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash) {
            throw ('Auxiliary smoke input bytes differ: ' + $relative)
        }
    }
    [void](New-AutomationDirectory -Root $root -Path (Join-Path $aux 'login_json'))
    [void](New-AutomationDirectory -Root $root -Path (Join-Path $aux 'tmp'))
    # A real workbook at package root is user data, even with this prefix.
    # Exercise the bundled openpyxl writer with the existing package-local
    # temporary-directory environment, leaving one owned synthetic residue.
    $openpyxlProbe = Join-Path $owned 'openpyxl-cleanup-proof.py'
    [IO.File]::WriteAllText($openpyxlProbe, @'
from pathlib import Path
import sys
import tempfile
import openpyxl
from openpyxl.worksheet import _writer

fixture = Path(sys.argv[1]).resolve()
tmp = fixture / "tmp"
assert Path(tempfile.gettempdir()).resolve() == tmp, "openpyxl temp environment escaped package tmp"
book = fixture / "openpyxl.xlsx"
wb = openpyxl.Workbook()
wb.active["A1"] = "synthetic preserved workbook"
wb.save(book)
wb.close()
with book.open("rb") as source:
    restored = openpyxl.load_workbook(source, read_only=True)
    try:
        assert restored.active["A1"].value == "synthetic preserved workbook"
    finally:
        restored.close()
# Use the actual installed writer to create a temp file. Remove only this
# fixture's registration so that ordinary atexit simulates a leftover.
residue = Path(_writer.create_temporary_file())
assert residue.resolve().parent == tmp and residue.name.startswith("openpyxl.")
assert str(residue) in _writer.ALL_TEMP_FILES
_writer.ALL_TEMP_FILES.remove(str(residue))
residue.write_bytes(b"synthetic abandoned worksheet temp")
print("R3_OPENPYXL_TMP=PASS actual_writer=1 package_tmp=1 workbook_readback=1")
'@, $utf8)
    $openpyxlStart = New-AutomationStartInfo -Root $root -FilePath (Join-Path $root 'tool/python/python.exe') -WorkingDirectory $aux -SessionDirectory (Join-Path $aux 'tmp') -CaptureOutput -Arguments @('-I','-B',$openpyxlProbe,$aux)
    $openpyxlStart.StandardOutputEncoding = $utf8; $openpyxlStart.StandardErrorEncoding = $utf8
    $openpyxlOutput = Invoke-OwnedSmokeProcess -StartInfo $openpyxlStart
    if ($openpyxlOutput -notmatch 'R3_OPENPYXL_TMP=PASS actual_writer=1 package_tmp=1 workbook_readback=1') { throw 'Bundled openpyxl temporary-file control failed' }
    Write-Output $openpyxlOutput.Trim()
    $workbook = Join-Path $aux 'openpyxl.xlsx'
    $workbookHash = (Get-FileHash -LiteralPath $workbook -Algorithm SHA256).Hash
    $residues = @(Get-ChildItem -LiteralPath (Join-Path $aux 'tmp') -Filter 'openpyxl.*' -File -ErrorAction Stop)
    if ($residues.Count -ne 1) { throw 'Expected one owned openpyxl residue in package tmp' }
    $openpyxlResidue = $residues[0].FullName
    $openpyxlResidueHash = (Get-FileHash -LiteralPath $openpyxlResidue -Algorithm SHA256).Hash
    $sentinel = Join-Path $aux 'tmp/aux-preview-sentinel.txt'
    [IO.File]::WriteAllText($sentinel, 'preview must preserve this', $utf8)
    $sentinelHash = (Get-FileHash -LiteralPath $sentinel -Algorithm SHA256).Hash
    $poison = Join-Path $owned 'not-a-windows-root'
    foreach ($case in $cases) {
        foreach ($targetRoot in @($bad,$aux)) {
            if ($targetRoot -eq $bad) {
                foreach ($name in @($case.Name,$case.Script)) {
                    Copy-Item -LiteralPath (Join-Path $aux $name) -Destination (Join-Path $bad $name)
                }
            }
            $start = New-Object Diagnostics.ProcessStartInfo
            $start.FileName = $trustedCmd
            $start.Arguments = '/d /s /c ""' + (Join-Path $targetRoot $case.Name) + '" ' + $case.Args + '"'
            $start.WorkingDirectory = $cwd
            $start.UseShellExecute = $false; $start.CreateNoWindow = $true
            $start.RedirectStandardInput = $true; $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
            $start.StandardOutputEncoding = $utf8; $start.StandardErrorEncoding = $utf8
            $start.EnvironmentVariables['SystemRoot'] = $poison
            $start.EnvironmentVariables['WINDIR'] = $poison
            $start.EnvironmentVariables['ComSpec'] = Join-Path $poison 'cmd.exe'
            $start.EnvironmentVariables['__APPDIR__'] = $poison + '\'
            $start.EnvironmentVariables['PATH'] = $poison
            $start.EnvironmentVariables['PSModulePath'] = $poison
            $start.EnvironmentVariables['ERRORLEVEL'] = '99'
            if ($targetRoot -eq $bad) {
                $output = Invoke-OwnedSmokeProcess -StartInfo $start -ExpectFailure -ExpectedExitCode 3
                if ($output -notmatch 'package root contains a semicolon') { throw ('Wrong auxiliary semicolon rejection: ' + $case.Name + ' ' + $output) }
                foreach ($leaf in @('home','tmp','work','cache','sqlite','appdata','login_json','.codex-portable.instance.lock')) {
                    if (Test-Path -LiteralPath (Join-Path $bad $leaf)) { throw ('Auxiliary rejection created state: ' + $leaf) }
                }
                Write-Output ('PASS real auxiliary BAT semicolon rejection before state: ' + $case.Name)
                continue
            }
            if ($case.Script -eq 'login-json.ps1' -and @(Get-ChildItem -LiteralPath (Join-Path $aux 'login_json') -Force).Count) {
                throw 'The auxiliary login fixture must have no credentials or reports before its real run.'
            }
            $output = Invoke-OwnedSmokeProcess -StartInfo $start -InputText $case.InputText
            if ($case.Script -eq '检查隔离.ps1') {
                # -PromptHostScan received n; only the package audit may run.
                # Its cache/pip directory is created by the actual PS1, not BAT.
                if ($output -notmatch 'OK\s+' -or -not [IO.Directory]::Exists((Join-Path $aux 'cache/pip'))) {
                    throw ('Actual package-only isolation audit did not execute: ' + $output)
                }
            } elseif ($case.Script -eq 'login-json.ps1') {
                $report = Join-Path $aux 'login_json/login_json_report.csv'
                $cache = Join-Path $aux 'login_json/login_json_report.cache.json'
                if ($output -notmatch 'No JSON files found in:' -or -not [IO.File]::Exists($report) -or -not [IO.File]::Exists($cache)) {
                    throw ('Actual empty login check did not produce reports: ' + $output)
                }
                $scan = Get-Content -LiteralPath $cache -Raw | ConvertFrom-Json
                if (@($scan.files).Count -ne 0 -or @($scan.results).Count -ne 0) { throw 'Empty login fixture unexpectedly scanned credentials.' }
            } else {
                if ($output -notmatch '----' -or -not [IO.File]::Exists($sentinel) -or
                    (Get-FileHash -LiteralPath $sentinel -Algorithm SHA256).Hash -cne $sentinelHash) {
                    throw ('Actual cache preview did not preserve its owned sentinel: ' + $output)
                }
                if (-not [IO.File]::Exists($workbook) -or (Get-FileHash -LiteralPath $workbook -Algorithm SHA256).Hash -cne $workbookHash -or
                    -not [IO.File]::Exists($openpyxlResidue) -or (Get-FileHash -LiteralPath $openpyxlResidue -Algorithm SHA256).Hash -cne $openpyxlResidueHash) {
                    throw 'Cleanup preview changed the owned workbook or worksheet temp.'
                }
            }
            Write-Output ('PASS real auxiliary BAT uses trusted WinPS and actual script: ' + $case.Name)
        }
    }
    Test-CleanupPlanFailure -PackageRoot $aux -Sentinel $sentinel
    # The preceding function ran the real cleanup BAT with an explicit reset.
    if (-not [IO.File]::Exists($workbook) -or (Get-FileHash -LiteralPath $workbook -Algorithm SHA256).Hash -cne $workbookHash -or
        [IO.File]::Exists($openpyxlResidue)) {
        throw 'Actual cleanup must retain the root workbook byte-for-byte and remove the package tmp residue.'
    }
    Write-Output 'R3_OPENPYXL_CLEANUP=PASS root_workbook_sha256_unchanged=1 tmp_residue_removed=1 whatif_preserved=2 actual_bat=1'
}

function Test-RelocatedNativeCwd {
    param([string]$PackageRoot)
    # A separate real native exec on the SAME renamed fixture, without a cwd
    # override. The existing synthetic Responses fixture speaks loopback only.
    # No tools are requested, no real model/account, no external networking.
    $probe = Join-Path $owned 'native-cwd-proof.py'
    [IO.File]::WriteAllText($probe, @'
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tomllib
import uuid
import xml.etree.ElementTree as ET

if os.name != "nt" or sys.flags.optimize:
    raise RuntimeError("Unoptimized native Windows proof required")
owned = Path(__file__).absolute().parent
root = owned.parent.parent
fixture, cmd, outside, old = map(Path, sys.argv[1:])
expected = fixture / "work"
if fixture.parent != owned or old.parent != owned or outside.parent != owned:
    raise RuntimeError("Wrong owned relocation scope")
if fixture.name != "\u4ea4\u4ed8 [\u5ba2\u6236 A]" or old.name != "Portable initial":
    raise RuntimeError("Wrong relocated fixture")

def ordinary(path, directory=None):
    for p in (*reversed(path.parents), path):
        info = p.lstat()
        if getattr(info, "st_file_attributes", 0) & 0x400 or stat.S_ISLNK(info.st_mode):
            raise RuntimeError("Linked cwd evidence path")
        if p != path and not stat.S_ISDIR(info.st_mode):
            raise RuntimeError("Non-directory ancestor")
    if directory is True and not stat.S_ISDIR(info.st_mode):
        raise RuntimeError("Not an ordinary directory")
    if directory is False and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise RuntimeError("Not an ordinary file")
    return info

for p in (owned, fixture, expected, old, outside):
    ordinary(p, True)
# System binaries may have legitimate WinSxS hard links. Keep the existing
# trusted absolute CMD selection and verify type/reparse, not fixture link count.
if not stat.S_ISREG(ordinary(cmd).st_mode):
    raise RuntimeError("Trusted CMD is not a regular file")
if cmd.name.lower() != "cmd.exe" or cmd.parent.name.lower() != "system32":
    raise RuntimeError("Unexpected trusted CMD")
identity = ordinary(expected, True)
if not identity.st_ino:
    raise RuntimeError("Work directory identity unavailable")
work_id = (identity.st_dev, identity.st_ino)
sentinel = old / "env.local.ps1"
ordinary(sentinel, False)
sentinel_bytes = sentinel.read_bytes()
if sentinel_bytes != b"SENTINEL - obsolete path must not be read":
    raise RuntimeError("Old-path sentinel changed before native cwd proof")

helper = root / "tests/check_codex_browser_mcp.py"
ordinary(helper, False)
spec = importlib.util.spec_from_file_location("relocated_native_cwd_provider", helper)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
model = "portable-model-smoke"
marker = "RELOCATED_NATIVE_CWD_" + uuid.uuid4().hex
prompt = "Return the local synthetic acknowledgement."
bat = fixture / "\u542f\u52a8AI.bat"
ordinary(bat, False)

def observed_cwd(body):
    # Pinned rust-v0.172.0 renders the native runtime environment as a
    # contextual user fragment. Do not search arbitrary stdout, instructions,
    # prompt substrings, model replies, or a caller-provided workdir.
    contexts = []
    for item in body.get("input", []):
        if item.get("type") != "message" or item.get("role") != "user":
            continue
        for content in item.get("content", []):
            if content.get("type") != "input_text":
                continue
            text = content.get("text", "").strip()
            if text.startswith("<environment_context>") and text.endswith("</environment_context>"):
                contexts.append(ET.fromstring(text))
    if len(contexts) != 1:
        raise ValueError("Expected exactly one native environment context")
    context = contexts[0]
    if context.tag != "environment_context":
        raise ValueError("Unexpected context type")
    direct = context.findall("cwd")
    environments = context.findall("environments/environment")
    if direct and not environments and len(direct) == 1:
        cwd = direct[0].text
    elif not direct and environments:
        primary = [e for e in environments if e.get("primary") == "true"]
        if len(primary) != 1:
            raise ValueError("Missing unique primary environment")
        nodes = primary[0].findall("cwd")
        if len(nodes) != 1:
            raise ValueError("Missing unique primary cwd")
        cwd = nodes[0].text
    else:
        raise ValueError("Ambiguous native cwd")
    if not cwd:
        raise ValueError("Empty native cwd")
    p = Path(cwd)
    if not p.is_absolute() or os.path.normcase(os.path.normpath(cwd)) != os.path.normcase(str(expected)):
        raise ValueError("Native cwd mismatch: " + ascii(cwd))
    info = ordinary(p, True)
    if (info.st_dev, info.st_ino) != work_id or not p.samefile(expected):
        raise ValueError("Native cwd physical identity mismatch")
    return str(p)

def context_body(path):
    context = ET.Element("environment_context")
    ET.SubElement(context, "cwd").text = str(path)
    return {"input": [{"type": "message", "role": "user", "content": [
        {"type": "input_text", "text": ET.tostring(context, encoding="unicode")},
        # An expected path mentioned elsewhere must not satisfy the verifier.
        {"type": "input_text", "text": "Expected work path: " + str(expected)}]}]}

# Verify the same acceptance function rejects existing old/external dirs,
# missing structured context and a fake path even with expected text present.
for wrong in (old, outside, fixture):
    try:
        observed_cwd(context_body(wrong))
    except ValueError:
        pass
    else:
        raise RuntimeError("False cwd accepted")
try:
    observed_cwd({"input": [{"type": "message", "role": "user", "content": [
        {"type": "input_text", "text": "Workdir: " + str(expected)}]}]})
except ValueError:
    pass
else:
    raise RuntimeError("Banner text accepted as native cwd")
if observed_cwd(context_body(expected)) != str(expected):
    raise RuntimeError("Positive verifier control failed")
print("R3_NATIVE_CWD_VERIFIER_CONTROLS=PASS old=REJECT outside=REJECT package_root=REJECT banner=REJECT", flush=True)

evidence = []
def handler(body, _):
    if evidence:
        raise RuntimeError("Unexpected repeated native request")
    path = observed_cwd(body)
    evidence.append(path)
    print("R3_NATIVE_CWD_CONTEXT=" + json.dumps({
        "cwd": path, "device": work_id[0], "file_id": work_id[1],
        "source": "native Responses environment_context", "cwd_override": False
    }, ensure_ascii=True), flush=True)
    return {"id": "msg_cwd", "type": "message", "role": "assistant",
            "status": "completed", "content": [
                {"type": "output_text", "text": marker, "annotations": []}]}

# Reuse the original test's caller location and poisoned inherited location
# hints. The actual absolute CMD and BAT resolve the engine and work directory.
poison = owned / "not-a-windows-root"
env = os.environ.copy()
env.update(SystemRoot=str(poison), WINDIR=str(poison), ComSpec=str(poison / "cmd.exe"),
           __APPDIR__=str(poison) + "\\", CODEX_INSTALL_DIR=str(old))
# The mock binds 127.0.0.1 only and the temporary configuration points only to it.
local = fixture / "env.local.ps1"
ordinary(local, False)
previous = local.read_bytes()
def checked_local_env(port):
    # Same six settings as the already-green native tool-discovery fixture.
    # Read the copied preset's policy arrays as data, never execute its script
    # here and never override its protected sandbox/network values.
    settings = {
        "CODEX_AUTH_MODE": "api",
        "CODEX_PROXY_ENABLED": "false",
        "CODEX_DISABLE_WEBSOCKET": "true",
        "CODEX_MODEL": model,
        "CODEX_BASE_URL": f"http://127.0.0.1:{port}/v1",
        "OPENAI_API_KEY": "synthetic-offline-not-a-real-key",
    }
    preset = fixture / "env.ps1"
    ordinary(preset, False)
    source = preset.read_text(encoding="utf-8-sig")

    def policy_array(pattern):
        blocks = re.findall(pattern, source, flags=re.S)
        if len(blocks) != 1:
            raise RuntimeError("Cannot uniquely read env.local policy array")
        block = blocks[0]
        names = re.findall(r"'([^']+)'", block)
        if not names or re.sub(r"'[^']+'|[\s,]", "", block):
            raise RuntimeError("Unexpected env.local policy syntax")
        return names

    protected = {s.upper() for s in policy_array(
        r"\$protectedExact = [^\r\n]+\r?\n\s*foreach \(\$name in @\((.*?)\)\) \{ \[void\]\$protectedExact\.Add\(\$name\) \}")}
    patterns = [re.compile(p) for p in policy_array(
        r"\$protectedPatterns = @\((.*?)\r?\n\s*\)")]
    supported = {s.upper() for s in policy_array(
        r"\$supportedCodex = [^\r\n]+\r?\n\s*foreach \(\$name in @\((.*?)\)\) \{ \[void\]\$supportedCodex\.Add\(\$name\) \}")}

    def forbidden(name):
        return (name.upper() in protected or any(p.search(name) for p in patterns)
                or (name.upper().startswith("CODEX_") and name.upper() not in supported))

    # Negative controls for each production policy mechanism.
    for name in ("CODEX_SANDBOX_NETWORK_ACCESS", "PATH", "PYTHONPATH", "CODEX_UNREVIEWED_FIXTURE"):
        if not forbidden(name):
            raise RuntimeError("Local env policy negative control failed: " + name)
    data = "".join(f'$env:{name} = "{value}"\n' for name, value in settings.items())
    local.write_bytes(data.encode("utf-8"))
    actual = {}
    for line in local.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r'\$env:([A-Za-z_][A-Za-z0-9_]*) = "([^"]*)"', line)
        if not match:
            raise RuntimeError("Generated local env is not a plain data assignment")
        name, value = match.groups()
        if forbidden(name) or name in actual:
            raise RuntimeError("Generated local env forbidden/duplicate key: " + name)
        actual[name] = value
    if actual != settings:
        raise RuntimeError("Generated local env differs from reviewed loopback settings")
    for name, value in (("CODEX_SANDBOX_MODE", "workspace-write"),
                        ("CODEX_SANDBOX_NETWORK_ACCESS", "false"),
                        ("CODEX_PROXY_FOR_SUBPROCESS", "false")):
        if re.findall(r'(?m)^\$env:' + name + r'\s*=\s*"([^"]*)"\s*$', source) != [value]:
            raise RuntimeError("Normal preset no longer has the required safe default: " + name)
    print("R3_NATIVE_CWD_LOCAL_ENV_GATE=PASS keys=" + ",".join(sorted(actual))
          + " protected=0 duplicates=0 policy_negative_controls=4", flush=True)

def refused_cwd_override(result):
    # Require the exact two lines from the real argument guard, not just an
    # arbitrary exit 3 or an echoed argument. WinPS console encoding can vary.
    lines = (result.stdout + b"\n" + result.stderr).splitlines()
    expected = ("严格便携模式拒绝 Codex 参数：--cd",
                "该参数可覆盖便携包固定的配置、审批、沙箱、工作目录或 Provider。")
    return result.returncode == 3 and not m.MODEL_REQUESTS and not m.MODEL_ERRORS and any(
        all(message.encode(encoding, errors="replace") in lines for message in expected)
        for encoding in ("utf-8", "mbcs", "oem"))

def launch(extra):
    command = ('"' + str(cmd) + '" /d /s /c ""' + str(bat) + '" ' + extra + '"')
    return subprocess.run(command, executable=str(cmd), cwd=outside, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=120, check=False)

def show_failure(result):
    print("R3_NATIVE_CWD_EXIT=" + str(result.returncode), flush=True)
    for data in (result.stdout, result.stderr):
        print(ascii(data.decode("utf-8", "replace")[-10000:]), flush=True)

try:
    with m.serving(m.provider("", model=model, handler=handler)) as port:
        checked_local_env(port)
        # Actual strict BAT must refuse both caller-chosen cwd overrides
        # before any Responses request. No external directory is modified.
        for wrong in (old, outside):
            result = launch('exec --cd "' + str(wrong) + '" --skip-git-repo-check --json -m='
                            + model + ' "' + prompt + '"')
            if not refused_cwd_override(result):
                show_failure(result)
                raise RuntimeError("Actual BAT failed to refuse cwd override")
        print("R3_NATIVE_CWD_BAT_NEGATIVES=PASS old=exit3 outside=exit3 requests=0", flush=True)
        result = launch('exec --skip-git-repo-check --json --ephemeral -m=' + model + ' "' + prompt + '"')
        if result.returncode or m.MODEL_ERRORS or len(m.MODEL_REQUESTS) != 1 or len(evidence) != 1:
            show_failure(result)
            raise RuntimeError("Real native cwd proof failed: " + repr(m.MODEL_ERRORS))
        config_path = fixture / "home/config.toml"
        ordinary(config_path, False)
        cfg = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
        if (cfg.get("sandbox_mode") != "workspace-write" or
                cfg.get("sandbox_workspace_write", {}).get("network_access") is not False or
                cfg.get("shell_environment_policy", {}).get("set", {}).get("CODEX_SANDBOX_NETWORK_ACCESS") != "false"):
            raise RuntimeError("Native cwd proof did not retain the protected sandbox/network defaults")
        print("R3_NATIVE_CWD_SANDBOX=PASS workspace-write network=false", flush=True)
        events = []
        for line in result.stdout.decode("utf-8", "replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.append(event)
        if not any(e.get("type") == "turn.completed" for e in events):
            show_failure(result)
            raise RuntimeError("Native turn completion missing")
        if not any(e.get("type") == "item.completed" and
                   e.get("item", {}).get("type") == "agent_message" and
                   e["item"].get("text") == marker for e in events):
            show_failure(result)
            raise RuntimeError("Native synthetic acknowledgement missing")
finally:
    ordinary(local, False)
    local.write_bytes(previous)
if sentinel.read_bytes() != sentinel_bytes:
    raise RuntimeError("Old sentinel was modified by native cwd proof")
print("R3_NATIVE_CWD=PASS real_relocated_bat=1 native_turn=1 physical_identity=1 loopback_only=1", flush=True)
'@, $utf8)
    $python = Join-Path $root 'tool/python/python.exe'
    [void](Assert-AutomationPath -Root $root -Path $python)
    [void](Assert-AutomationPath -Root $owned -Path $probe)
    [void](Assert-AutomationPath -Root $owned -Path $PackageRoot -Directory)
    & $python -I -B $probe $PackageRoot $trustedCmd $cwd $oldRoot
    if ($LASTEXITCODE -ne 0) { throw 'Relocated native cwd proof failed; see R3_NATIVE_CWD evidence.' }
}

function Test-LauncherSessionCleanup {
    param([string]$PackageRoot)
    # Exercise the exact production functions, not a mocked deletion result.
    $Root = $PackageRoot
    $tokens = $null; $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $Root 'run-codex.ps1'), [ref]$tokens, [ref]$errors)
    if ($errors.Count -ne 0) { throw 'Launcher AST parse failed.' }
    foreach ($name in @('Test-IsUnderDirectory','Inspect-PortableTree','Remove-PortableSessionTree','Resolve-PortableLifecycleExitCode')) {
        $nodes = @($ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -ceq $name}, $true))
        if ($nodes.Count -ne 1) { throw ('Missing production cleanup function: ' + $name) }
        . ([scriptblock]::Create($nodes[0].Extent.Text))
    }
    $session = New-AutomationDirectory -Root $Root -Path (Join-Path $Root ('tmp/session-state-' + [Guid]::NewGuid().ToString('N')))
    $busy = Join-Path $session 'busy.txt'
    [IO.File]::WriteAllText($busy, 'owned test file', $utf8)
    $handle = [IO.File]::Open($busy, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    try {
        $cleaned = Remove-PortableSessionTree -Path $session
        if ($cleaned -isnot [bool] -or $cleaned -or -not [IO.File]::Exists($busy)) { throw 'Busy file cleanup was not an explicit failure.' }
        if ((Resolve-PortableLifecycleExitCode -ChildExitCode 7 -CleanupSucceeded $cleaned) -ne 7 -or
            (Resolve-PortableLifecycleExitCode -ChildExitCode 0 -CleanupSucceeded $cleaned) -ne 4) {
            throw 'Cleanup overwrote a native nonzero code or failed to report cleanup-only failure.'
        }
    } finally { $handle.Dispose() }
    $cleaned = Remove-PortableSessionTree -Path $session
    if ($cleaned -isnot [bool] -or -not $cleaned -or [IO.Directory]::Exists($session) -or
        (Resolve-PortableLifecycleExitCode -ChildExitCode 0 -CleanupSucceeded $cleaned) -ne 0 -or
        (Resolve-PortableLifecycleExitCode -ChildExitCode 7 -CleanupSucceeded $cleaned) -ne 7) {
        throw 'Successful owned cleanup did not preserve native status.'
    }
    if (-not (Remove-PortableSessionTree -Path $session)) { throw 'Already absent session is not idempotent.' }
    Write-Output 'PASS actual launcher cleanup busy-file and native-exit precedence (0/7, cleanup-only 4)'
    $session = New-AutomationDirectory -Root $Root -Path (Join-Path $Root ('tmp/session-state-' + [Guid]::NewGuid().ToString('N')))
    $peer = New-AutomationDirectory -Root $Root -Path (Join-Path $Root ('tmp/cleanup-peer-' + [Guid]::NewGuid().ToString('N')))
    $sentinel = Join-Path $peer 'sentinel.txt'
    [IO.File]::WriteAllText($sentinel, 'preserve', $utf8)
    $link = Join-Path $session 'owned-junction'
    $linkCreated = $false
    try {
        [void](New-Item -ItemType Junction -Path $link -Target $peer -ErrorAction Stop)
        $linkCreated = $true
        if (Remove-PortableSessionTree -Path $session) { throw 'Reparse cleanup unexpectedly succeeded.' }
        if ([IO.File]::ReadAllText($sentinel) -cne 'preserve' -or
            ((Get-Item -LiteralPath $link -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -eq 0) {
            throw 'Reparse cleanup modified its owned peer or link.'
        }
    } finally {
        if ($linkCreated) {
            $item = Get-Item -LiteralPath $link -Force -ErrorAction Stop
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -eq 0) { throw 'Owned test junction changed type.' }
            [IO.Directory]::Delete($link, $false)
        }
    }
    if (-not (Remove-PortableSessionTree -Path $session)) { throw 'Cleanup after removing owned test link failed.' }
    Write-Output 'PASS actual launcher session cleanup rejects reparse and preserves peer'
}

function Test-SemicolonLaunchers {
    $bad = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'reject;semicolon')
    foreach ($name in @('run-codex.ps1','env.ps1',$entry,$maintenance)) {
        Copy-Item -LiteralPath (Join-Path $root $name) -Destination (Join-Path $bad $name)
    }
    # Root discovery only; the semicolon guard must stop before any native
    # child or pinned runtime check, and before any package-state creation.
    [IO.File]::WriteAllText((Join-Path $bad 'codex.exe'), 'non-executable root marker', $utf8)
    $scratch = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'reject-runtime')
    foreach ($name in @($entry,$maintenance,'run-codex.ps1')) {
        $negative = New-Object Diagnostics.ProcessStartInfo
        if ($name -eq 'run-codex.ps1') {
            $negative.FileName = $trustedEngine
            $negative.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + (Join-Path $bad $name) + '" --version'
        } else {
            $negative.FileName = $trustedCmd
            $negative.Arguments = '/d /s /c ""' + (Join-Path $bad $name) + '" --version"'
        }
        $negative.WorkingDirectory = $cwd
        $negative.UseShellExecute = $false; $negative.CreateNoWindow = $true
        $negative.RedirectStandardInput = $true; $negative.RedirectStandardOutput = $true; $negative.RedirectStandardError = $true
        $negative.StandardOutputEncoding = $utf8; $negative.StandardErrorEncoding = $utf8
        foreach ($key in @('TEMP','TMP','TMPDIR','LOCALAPPDATA','USERPROFILE','HOME','APPDATA')) { $negative.EnvironmentVariables[$key] = $scratch }
        $output = Invoke-OwnedSmokeProcess -StartInfo $negative -ExpectFailure -ExpectedExitCode 3
        if ($output -notmatch 'package root contains a semicolon') { throw ('Wrong semicolon rejection: ' + $name + ' ' + $output) }
        foreach ($leaf in @('home','tmp','work','cache','sqlite','appdata','.codex-portable.instance.lock')) {
            if (Test-Path -LiteralPath (Join-Path $bad $leaf)) { throw ('Semicolon rejection created state: ' + $leaf) }
        }
    }
    Write-Output 'PASS actual BAT, maintenance BAT and direct PowerShell semicolon rejection before package state'
}
try {
    if ($BatPreflightOnly) {
        Test-BatPreflightHardening
        Test-R4RepackExecutionPolicy
        Write-Output 'R3_EARLY_BAT_PREFLIGHT=PASS'
        return
    }
    Test-SemicolonLaunchers
    $manifest = Get-Content -LiteralPath (Join-Path $root 'tool/runtime-manifest.json') -Raw | ConvertFrom-Json
    $relativeFiles = @('env.ps1','run-ai.ps1','run-codex.ps1','tool/runtime-manifest.json','tool/portable-process.ps1','tool/portable-extension-toml.py',$entry,$maintenance)
    $relativeFiles += @($manifest.files.PSObject.Properties | ForEach-Object { $_.Name })
    foreach ($relative in $relativeFiles) {
        $source = Assert-AutomationPath -Root $root -Path (Join-Path $root $relative)
        $destination = Join-Path $fixture $relative
        [void](New-AutomationDirectory -Root $root -Path (Split-Path -Parent $destination))
        Copy-Item -LiteralPath $source -Destination $destination
    }
    # The real strict TOML parser uses the embedded interpreter. Copy only
    # the runtime's top-level files, not arbitrary installed site packages.
    $fixturePy = New-AutomationDirectory -Root $root -Path (Join-Path $fixture 'tool/python')
    foreach ($file in @(Get-ChildItem -LiteralPath (Join-Path $root 'tool/python') -File -Force -ErrorAction Stop)) {
        [void](Assert-AutomationPath -Root $root -Path $file.FullName)
        Copy-Item -LiteralPath $file.FullName -Destination $fixturePy
    }
    [void](New-AutomationDirectory -Root $root -Path (Join-Path $fixture 'codex-resources'))
    [IO.File]::WriteAllText((Join-Path $fixture 'env.local.ps1'), @'
$env:CODEX_AUTH_MODE = "api"
$env:CODEX_BASE_URL = "http://127.0.0.1:9/v1"
$env:OPENAI_API_KEY = "synthetic-offline-key-not-a-credential"
'@, $utf8)
    $validator = Join-Path $owned 'validate_config.py'
    [IO.File]::WriteAllText($validator, @'
import os, pathlib, sys, tomllib
root = pathlib.Path(sys.argv[1]).resolve()
mode = sys.argv[2]
cfg = tomllib.loads((root / 'home' / 'config.toml').read_text(encoding='utf-8-sig'))
if len(sys.argv) > 3 and sys.argv[3]:
    assert cfg['model'] == sys.argv[3], 'CLI model and generated configuration differ'
assert cfg['approval_policy'] == 'on-request'
assert cfg['sandbox_mode'] == 'workspace-write'
assert cfg['service_tier'] == 'default'
assert cfg['cli_auth_credentials_store'] == 'file'
catalog_path=pathlib.Path(cfg['model_catalog_json'])
assert catalog_path.is_relative_to(root), 'Custom API catalog escaped portable package'
catalog=__import__('json').loads(catalog_path.read_text(encoding='utf-8-sig'))
assert catalog['models'][0]['slug']==cfg['model']
assert catalog['models'][0]['use_responses_lite'] is False, 'Custom API silently selected private Responses Lite'
assert cfg['windows']['sandbox'] == 'unelevated'
assert cfg['sandbox_workspace_write']['network_access'] is False
expected = [root] if mode == 'maintenance' else [root/'work', root/'tmp']
norm = lambda p: os.path.normcase(os.path.normpath(str(p)))
assert set(map(norm, cfg['sandbox_workspace_write']['writable_roots'])) == set(map(norm, expected))
for feature in ('apps','plugins','plugin_sharing','fast_mode','in_app_voice','in_app_dictation'):
    assert cfg['features'][feature] is False, feature
assert 'realtime_conversation' not in cfg['features']
assert cfg['shell_environment_policy']['inherit'] == 'core'
assert cfg['shell_environment_policy']['set']['PIP_CONFIG_FILE'] == 'nul'
for key in ('CODEX_PROXY_ENABLED','CODEX_PROXY_FOR_SUBPROCESS','CODEX_SANDBOX_NETWORK_ACCESS'):
    assert cfg['shell_environment_policy']['set'][key] == 'false', key
assert not any(key in cfg['shell_environment_policy']['set'] for key in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY'))
for key in ('HOME','USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','CODEX_HOME','CODEX_SQLITE_HOME'):
    path = cfg['shell_environment_policy']['set'][key]
    assert os.path.commonpath([norm(root), norm(path)]) == norm(root), key
assert not any(key.startswith(('GO','UV_')) for key in cfg['shell_environment_policy']['set'])
assert not list((root / 'tmp').glob('session-state-*')), 'Session scratch leaked after launcher exit'
assert not list((root / 'home').glob('auth*.json')), 'Offline smoke must not create authentication'
print('PASS full launcher generated configuration: ' + mode)
'@, $utf8)
    Test-LauncherSessionCleanup -PackageRoot $fixture
    Test-AuthSnapshotExitPrecedence -PackageRoot $fixture
    # Regression: native help must not alter any existing persistent auth/config.
    Test-R4RepackLogoutHelp -PackageRoot $fixture
    $engineProbe = Test-TrustedSystemEngineLocation
    Write-Output $engineProbe
    # The framework Directory.Move calls Win32 MoveFile. Use that same
    # no-replace rename operation so the original Win32 error is observable.
    # The helper runs only in this disposable, already owned fixture.
    $moveHelper = Join-Path $owned 'relocate_fixture.py'
    [IO.File]::WriteAllText($moveHelper, @'
import ctypes as C
from ctypes import wintypes as W
import hashlib, json, os, re, stat, sys, time
from pathlib import Path

owned = Path(__file__).absolute().parent
root = owned.parent.parent
source = owned / 'Portable initial'
target = owned / '交付 [客戶 A]'
record = owned / 'relocation-identity.json'
if os.name != 'nt' or owned.parent != root / 'tmp' or not re.fullmatch(r'launcher-smoke-[0-9a-f]{32}', owned.name):
    raise RuntimeError('Not the owned Windows launcher fixture')

kernel = C.WinDLL('kernel32', use_last_error=True)
move = kernel.MoveFileW
move.argtypes = [W.LPCWSTR, W.LPCWSTR]
move.restype = W.BOOL
open_file = kernel.CreateFileW
open_file.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
open_file.restype = W.HANDLE
close = kernel.CloseHandle
close.argtypes = [W.HANDLE]
close.restype = W.BOOL
security = C.WinDLL('advapi32', use_last_error=True).GetFileSecurityW
security.argtypes = [W.LPCWSTR, W.DWORD, W.LPVOID, W.DWORD, C.POINTER(W.DWORD)]
security.restype = W.BOOL
INVALID_HANDLE = C.c_void_p(-1).value

def emit(label, value):
    print(label + '=' + json.dumps(value, ensure_ascii=True, sort_keys=True), flush=True)

def ordinary(path, directory=None):
    info = path.lstat()
    is_dir = stat.S_ISDIR(info.st_mode)
    if (info.st_file_attributes & 0x400 or stat.S_ISLNK(info.st_mode)
            or (not is_dir and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
            or (directory is not None and is_dir != directory)):
        raise RuntimeError('Unsafe owned fixture entry: ' + str(path))
    return info

def identity(path):
    info = ordinary(path, True)
    if not info.st_ino:
        raise RuntimeError('Directory identity unavailable')
    return [info.st_dev, info.st_ino, info.st_birthtime_ns]

def acl_digest(path):
    # Owner, group and DACL; no privileges or security settings changed.
    needed = W.DWORD()
    if security(str(path), 7, None, 0, C.byref(needed)) or C.get_last_error() != 122 or not 0 < needed.value <= 1048576:
        raise RuntimeError('Cannot obtain security descriptor size: ' + str(path))
    buf = C.create_string_buffer(needed.value)
    if not security(str(path), 7, buf, len(buf), C.byref(needed)):
        raise C.WinError(C.get_last_error())
    return hashlib.sha256(buf.raw[:needed.value]).hexdigest()

def absent(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise RuntimeError('Relocation path must be absent: ' + str(path))

def state(current, missing):
    # Check every ancestor, including those above the package.
    for path in reversed((owned, *owned.parents)):
        ordinary(path, True)
    absent(missing)
    return {'root': identity(root), 'tmp': identity(root / 'tmp'),
            'owned': identity(owned), 'fixture': identity(current),
            'owned_acl': acl_digest(owned), 'fixture_acl': acl_digest(current)}

def tree_entries():
    pending = [source]
    entries = []
    while pending:
        path = pending.pop()
        info = ordinary(path)
        entries.append(path)
        if len(entries) > 12000:
            raise RuntimeError('Owned fixture inventory too large')
        if stat.S_ISDIR(info.st_mode):
            with os.scandir(path) as children:
                pending.extend(Path(child.path) for child in children)
    return entries

def access_error(path, access):
    # OPEN_EXISTING, all share modes, directory-compatible, no reparse follow.
    # DELETE access is requested only to test rename sharing; no disposition,
    # deletion, ACL edit, or handle left open.
    ordinary(path)
    handle = open_file(str(path), access, 7, None, 3, 0x02200000, None)
    if handle == INVALID_HANDLE:
        return C.get_last_error()
    if not close(handle):
        raise C.WinError(C.get_last_error())
    return 0

def verify(expected, current, missing):
    actual = state(current, missing)
    if actual != expected:
        emit('R3_RELOCATION_IDENTITY_MISMATCH', {'expected': expected, 'actual': actual})
        raise RuntimeError('Owned identity or ACL changed')

if sys.argv[1:] == ['capture']:
    original = state(source, target)
    with record.open('x', encoding='utf-8') as stream:
        json.dump(original, stream)
    emit('R3_RELOCATION_BASELINE', original)
elif sys.argv[1:] == ['move']:
    ordinary(record, False)
    original = json.loads(record.read_text(encoding='utf-8'))
    for attempt in range(1, 4):
        verify(original, source, target)
        entries = tree_entries()  # scandir handles are closed before MoveFileW
        if move(str(source), str(target)):
            verify(original, target, source)
            emit('R3_RELOCATION_PASS', {'attempt': attempt, 'identity_acl_same': True,
                 'source_absent': True, 'destination': target.name, 'native': 'MoveFileW'})
            break
        error = C.get_last_error()
        emit('R3_RELOCATION_MOVE_ERROR', {'attempt': attempt, 'winerror': error})
        verify(original, source, target)
        # Read-only effective-access and sharing checks, limited to owned paths.
        # FILE_ADD_SUBDIRECTORY and FILE_DELETE_CHILD on the common parent.
        parent_add = access_error(owned, 4)
        parent_delete = access_error(owned, 0x40)
        failures = []
        for path in entries:
            code = access_error(path, 0x10000)  # DELETE
            if code:
                failures.append({'path': path.relative_to(source).as_posix(), 'winerror': code})
        emit('R3_RELOCATION_ACCESS', {'parent_add_subdirectory': parent_add,
             'parent_delete_child': parent_delete, 'delete_access_failures': failures})
        if parent_add or parent_delete or any(item['winerror'] not in (32, 33) for item in failures):
            raise C.WinError(error)
        # ACCESS_DENIED alone is not a sharing violation. Only direct Win32
        # sharing/lock errors or a contemporaneous DELETE-share conflict on
        # this exact owned tree justify a bounded retry.
        share_evidence = error in (32, 33) or (error == 5 and bool(failures))
        if not share_evidence or attempt == 3:
            raise C.WinError(error)
        emit('R3_RELOCATION_RETRY', {'next_attempt': attempt + 1, 'winerror': error,
             'share_conflict_observed': True, 'writer_attribution': 'NOT_ESTABLISHED'})
        time.sleep(0.2 * attempt)
else:
    raise RuntimeError('Unknown relocation operation')
'@, $utf8)
    $fixturePython = Join-Path $root 'tool/python/python.exe'
    [void](Assert-AutomationPath -Root $root -Path $fixturePython)
    Assert-AutomationTree -Root $root -Path $fixture
    & $fixturePython -I -B $moveHelper capture
    if ($LASTEXITCODE -ne 0) { throw 'Could not capture owned relocation identity.' }
    $oldRoot = $fixture
    foreach ($case in @('normal', 'relocated', 'maintenance')) {
        if ($case -eq 'relocated') {
            $newRoot = Join-Path $owned '交付 [客戶 A]'
            [void](Assert-AutomationPath -Root $root -Path $newRoot -Directory -MayNotExist)
            Assert-AutomationTree -Root $root -Path $fixture
            & $fixturePython -I -B $moveHelper move
            if ($LASTEXITCODE -ne 0) { throw 'Owned native fixture relocation failed; see R3_RELOCATION evidence.' }
            [void](Assert-AutomationPath -Root $root -Path $newRoot -Directory)
            if (Test-Path -LiteralPath $oldRoot) { throw 'Old fixture path still exists after native relocation.' }
            $fixture = $newRoot
            [void](New-AutomationDirectory -Root $root -Path $oldRoot)
            [IO.File]::WriteAllText((Join-Path $oldRoot 'env.local.ps1'), 'SENTINEL - obsolete path must not be read', $utf8)
        }
        $bat = if ($case -eq 'maintenance') { $maintenance } else { $entry }
        $expectedModel = if ($case -eq 'relocated') { 'portable-model-smoke' } else { '' }
        $modelArgument = if ($expectedModel) { ' "Logout" -m=' + $expectedModel } else { '' }
        $start = New-Object Diagnostics.ProcessStartInfo
        $start.FileName = $trustedCmd
        $start.Arguments = '/d /s /c ""' + (Join-Path $fixture $bat) + '"' + $modelArgument + ' --version"'
        $start.WorkingDirectory = $cwd
        $start.UseShellExecute = $false; $start.CreateNoWindow = $true
        $start.RedirectStandardInput = $true; $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
        $start.StandardOutputEncoding = $utf8; $start.StandardErrorEncoding = $utf8
        $start.EnvironmentVariables['CODEX_INSTALL_DIR'] = $oldRoot
        # The real absolute CMD is launched, but all inherited location hints
        # are deliberately wrong. Both preflight and launch must use its actual
        # System32 location, not any of these caller-controlled variables.
        $poison = Join-Path $owned 'not-a-windows-root'
        $start.EnvironmentVariables['SystemRoot'] = $poison
        $start.EnvironmentVariables['WINDIR'] = $poison
        $start.EnvironmentVariables['ComSpec'] = Join-Path $poison 'cmd.exe'
        $start.EnvironmentVariables['__APPDIR__'] = $poison + '\'
        $output = Invoke-OwnedSmokeProcess -StartInfo $start
        if ($output -notmatch ('codex-cli ' + [regex]::Escape($manifest.version))) { throw 'Full launcher did not execute the pinned native client.' }
        Write-Output ('PASS real BAT ignores inherited system location hints: ' + $case)
        if ($case -eq 'relocated') {
            # The version invocation is still a real launcher/model-override test.
            # Its human-readable banner is diagnostic only, never cwd evidence.
            Write-Output ('R3_RELOCATED_VERSION_WORKDIR_LABEL_PRESENT=' + [bool]($output -match '(?m)^Workdir\s*:'))
        }
        # --version alone bypasses native configuration loading. The read-only
        # features/list implementation in the pinned release actually loads it.
        # Invoke only that exact command in this synthetic fixture; the production
        # launcher still rejects general feature-management commands.
        $consumerState = New-AutomationDirectory -Root $root -Path (Join-Path $fixture 'tmp/config-consumer')
        $consumerArgs = @('features','list')
        if ($expectedModel) { $consumerArgs = @('-m=' + $expectedModel) + $consumerArgs }
        $native = New-AutomationStartInfo -Root $fixture -FilePath (Join-Path $fixture 'codex.exe') -WorkingDirectory (Join-Path $fixture 'work') -SessionDirectory $consumerState -CaptureOutput -Arguments $consumerArgs
        $native.EnvironmentVariables['CODEX_HOME'] = Join-Path $fixture 'home'
        $native.EnvironmentVariables['CODEX_SQLITE_HOME'] = Join-Path $fixture 'sqlite'
        $native.StandardOutputEncoding = $utf8; $native.StandardErrorEncoding = $utf8
        $configPath = Join-Path $fixture 'home/config.toml'
        $configHash = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
        $features = Invoke-OwnedSmokeProcess -StartInfo $native
        foreach ($feature in @('apps','plugins','plugin_sharing','fast_mode','in_app_voice','in_app_dictation')) {
            if ($features -cnotmatch ('(?m)^' + [regex]::Escape($feature) + '\s+[^\r\n]+\s+false\s*$')) {
                throw ('Native config consumer did not retain the disabled feature: ' + $feature)
            }
        }
        if ((Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash -cne $configHash) { throw 'Read-only config inspection changed the generated configuration.' }
        Write-Output ('PASS native client consumes generated configuration: ' + $case)
        $python = Join-Path $root 'tool/python/python.exe'
        $policy = if ($case -eq 'maintenance') { 'maintenance' } else { 'normal' }
        & $python -B $validator $fixture $policy $expectedModel
        if ($LASTEXITCODE -ne 0) { throw 'Full launcher generated configuration did not match the portable contract.' }
        Write-Output ('PASS real BAT/native launch: ' + $case)
        if ($case -eq 'relocated') {
            Test-RelocatedNativeCwd -PackageRoot $fixture
            Write-Output 'PASS real relocated native cwd uses literal Chinese/space/bracket work directory'
        }
    }
    # Require proof of the exact old false rejection, not just a green new launcher.
    if ($engineProbe -notmatch '(?m)^R3_ENGINE_LEGACY_FIRST=(cmd-dot-exists|winps-dot-exists)\r?$') {
        throw 'Legacy file/directory false rejection was not demonstrated in the real native context.'
    }
    Write-Output 'PASS legacy file-dot false rejection reproduced; real launchers retained the ancestor gate'
    # A real offline maintenance lifecycle must keep the inactive plugin sidecar.
    # These stdio entries are synthetic non-existent commands; add/list/remove
    # manage configuration only and must never launch an MCP server.
    $store = Join-Path $fixture 'home/portable-extensions.toml'
    $seed = "[mcp_servers.existing]`ncommand = 'synthetic-never-executed'`n[plugins.'saved@local']`nenabled = false`n"
    if (Test-Path -LiteralPath $store) { throw 'Fresh fixture unexpectedly has an extension store.' }
    # Simulate upgrading a legacy installation whose only copy is config.toml.
    [IO.File]::WriteAllText((Join-Path $fixture 'home/config.toml'), $seed, $utf8)
    $start.Arguments = '/d /s /c ""' + (Join-Path $fixture $maintenance) + '" mcp list"'
    $denied = Invoke-OwnedSmokeProcess -StartInfo $start -ExpectFailure
    if ($denied -notmatch 'Extension configuration management requires') { throw 'MCP command failed for an unexpected reason.' }
    $migrated = [IO.File]::ReadAllText($store)
    if ($migrated -notmatch '\[mcp_servers.existing\]' -or $migrated -notmatch 'saved@local') { throw 'Rejected startup discarded legacy extensions.' }
    Write-Output 'PASS rejected real launcher preserves legacy extensions for retry'
    [IO.File]::AppendAllText((Join-Path $fixture 'env.local.ps1'), "`n" + '$env:CODEX_PORTABLE_ALLOW_USER_MCP = "true"' + "`n", $utf8)
    foreach ($command in @('mcp add added -- synthetic-never-executed', 'mcp list', 'mcp remove added', 'mcp remove existing')) {
        $start.Arguments = '/d /s /c ""' + (Join-Path $fixture $maintenance) + '" --portable-extensions ' + $command + '"'
        $beforeStoreHash = (Get-FileHash -LiteralPath $store -Algorithm SHA256).Hash
        $null = Invoke-OwnedSmokeProcess -StartInfo $start
        if ($command -eq 'mcp list' -and (Get-FileHash -LiteralPath $store -Algorithm SHA256).Hash -cne $beforeStoreHash) { throw 'Read-only native command rewrote persistent settings.' }
        $saved = [IO.File]::ReadAllText($store)
        if ($saved -notmatch '\[plugins\.' -or $saved -notmatch 'saved@local') { throw 'Native MCP command lost the inactive plugin settings.' }
        if ($command -eq 'mcp add added -- synthetic-never-executed' -and ($saved -notmatch '\[mcp_servers.added\]' -or $saved -notmatch '\[mcp_servers.existing\]')) { throw 'Native MCP add did not retain both servers.' }
    }
    if ([IO.File]::ReadAllText($store) -match '\[mcp_servers\.') { throw 'Deleted last MCP entry was resurrected.' }
    Write-Output 'PASS real maintenance MCP add/list/remove and inactive plugin preservation'
    if ([IO.File]::ReadAllText((Join-Path $oldRoot 'env.local.ps1')) -cne 'SENTINEL - obsolete path must not be read') { throw 'Old fixture was modified.' }
    Test-BatPreflightHardening
    Test-AuxiliaryBatEntries
} finally {
    Remove-AutomationSession -Root $root -Path $owned
}
