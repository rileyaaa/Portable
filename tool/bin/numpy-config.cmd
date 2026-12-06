@echo off
setlocal DisableDelayedExpansion
set "ERRORLEVEL="
set "POWERSHELL_TELEMETRY_OPTOUT=1"
set "PSModuleAnalysisCachePath=NUL"
set "PIP_CONFIG_FILE=nul"
rem R19 preflight: executable and code file are independently checked.
set "_CODEX_BOOTSTRAP_ROOT=%~dp0..\.."
set "_CODEX_BOOTSTRAP_ENTRYDIR=%~dp0."
set "_CODEX_BOOTSTRAP_CODE1=%~dp0..\python\python.exe"
set "_CODEX_BOOTSTRAP_CODE2=%~dp0portable-python-cli.py"
rem Isolate the WinPS bootstrap even when invoked outside the launcher.
setlocal DisableDelayedExpansion
set "CODEX_REPARSE_TARGET=%~dp0."
call :RejectReparse
if errorlevel 1 exit /b 3
for %%A in ("%~dp0..\..\tmp") do set "_PYCLI_TMP=%%~fA"
if not exist "%_PYCLI_TMP%" mkdir "%_PYCLI_TMP%" || exit /b 3
set "CODEX_REPARSE_TARGET=%_PYCLI_TMP%"
call :RejectReparse
if errorlevel 1 exit /b 3
for %%A in ("%_PYCLI_TMP%") do set "_PYCLI_ATTR=%%~aA"
if /i not "%_PYCLI_ATTR:~0,1%"=="d" exit /b 3
set "HOME=%_PYCLI_TMP%"
set "USERPROFILE=%_PYCLI_TMP%"
set "APPDATA=%_PYCLI_TMP%"
set "LOCALAPPDATA=%_PYCLI_TMP%"
set "PROGRAMDATA=%_PYCLI_TMP%"
set "ALLUSERSPROFILE=%_PYCLI_TMP%"
set "TEMP=%_PYCLI_TMP%"
set "TMP=%_PYCLI_TMP%"
set "TMPDIR=%_PYCLI_TMP%"
for %%A in ("%_PYCLI_TMP%") do set "HOMEDRIVE=%%~dA"
set "HOMEPATH=%_PYCLI_TMP:~2%"
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { function Check([string]$p,[bool]$file) { $p=[IO.Path]::GetFullPath($p); if($p -notmatch '^[A-Za-z]:\\' -or $p.Substring(2).Contains(':')){throw 'path'}; $leaf=$true; $c=$p; while($c){$i=Get-Item -LiteralPath $c -Force -ErrorAction Stop; if(($i.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0){throw 'reparse'}; if($leaf -and $file){if($i.PSIsContainer -or $null -eq $i.PSObject.Properties['LinkType'] -or [string]$i.LinkType -eq 'HardLink' -or ([string]$i.Mode).Contains('l')){throw 'file'}}elseif(-not $i.PSIsContainer){throw 'parent'}; $leaf=$false; $c=[IO.Path]::GetDirectoryName($c.TrimEnd('\'))}; return $p }; $r=Check $env:_CODEX_BOOTSTRAP_ROOT $false; $r=$r.TrimEnd('\'); $e=Check $env:_CODEX_BOOTSTRAP_ENTRYDIR $false; $cwd=Check ([Environment]::CurrentDirectory) $false; if(-not ($cwd.Equals($r,[StringComparison]::OrdinalIgnoreCase) -or $cwd.StartsWith($r+'\',[StringComparison]::OrdinalIgnoreCase))){throw 'cwd'}; foreach($raw in @($env:_CODEX_BOOTSTRAP_CODE1,$env:_CODEX_BOOTSTRAP_CODE2)){if($raw){$p=Check $raw $true; if(-not $p.StartsWith($r+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'boundary'}}}; exit 0 } catch { [Console]::Error.WriteLine('Safety stop: unsafe package/code/cwd; target NOT EXECUTED.'); exit 3 }"
if not "%ERRORLEVEL%"=="0" exit /b 3
endlocal
"%~dp0..\python\python.exe" -E -s -B "%~dp0portable-python-cli.py" "numpy-config" %*
exit /b %errorlevel%
:RejectReparse
setlocal DisableDelayedExpansion
rem Check the target and every ancestor before any package directory is created.
set "CODEX_REPARSE_CURSOR="
for %%A in ("%CODEX_REPARSE_TARGET%") do set "CODEX_REPARSE_CURSOR=%%~fA"
if not defined CODEX_REPARSE_CURSOR goto RejectReparseUnsafe
set "CODEX_REPARSE_LEAF=1"
:RejectReparseNext
set "CODEX_REPARSE_ATTR="
for %%A in ("%CODEX_REPARSE_CURSOR%") do set "CODEX_REPARSE_ATTR=%%~aA"
if not defined CODEX_REPARSE_ATTR goto RejectReparseUnsafe
if /i not "%CODEX_REPARSE_ATTR:l=%"=="%CODEX_REPARSE_ATTR%" goto RejectReparseUnsafe
if /i not "%CODEX_REPARSE_ATTR:~0,1%"=="d" if not "%CODEX_REPARSE_ATTR:~0,1%"=="-" goto RejectReparseUnsafe
if not defined CODEX_REPARSE_LEAF if /i not "%CODEX_REPARSE_ATTR:~0,1%"=="d" goto RejectReparseUnsafe
set "CODEX_REPARSE_PARENT="
for %%A in ("%CODEX_REPARSE_CURSOR%") do for %%B in ("%%~dpA.") do set "CODEX_REPARSE_PARENT=%%~fB"
if not defined CODEX_REPARSE_PARENT goto RejectReparseUnsafe
if /i "%CODEX_REPARSE_PARENT%"=="%CODEX_REPARSE_CURSOR%" goto RejectReparseSafe
set "CODEX_REPARSE_CURSOR=%CODEX_REPARSE_PARENT%"
set "CODEX_REPARSE_LEAF="
goto RejectReparseNext
:RejectReparseUnsafe
endlocal
exit /b 1
:RejectReparseSafe
endlocal
exit /b 0
