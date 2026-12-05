@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Inherited ERRORLEVEL must not shadow the actual child exit code.
set "ERRORLEVEL="
rem PATH and PSModulePath are semicolon-delimited. Reject before any writes.
set "_CODEX_PACKAGE_ROOT=%~dp0"
if not "%_CODEX_PACKAGE_ROOT:;=%"=="%_CODEX_PACKAGE_ROOT%" (
  echo [Codex] Safety stop: package root contains a semicolon. Move the package to a directory without semicolons.
  exit /b 3
)
rem CMD's dynamic __APPDIR__ describes this running interpreter, not ComSpec.
rem Clear an inherited variable of the same name before resolving it.
set "_CODEX_ENGINE_CHECK=appdir"
set "__APPDIR__="
set "_CODEX_CMD_DIR=%__APPDIR__%"
if not defined _CODEX_CMD_DIR goto InvalidSystemEngine
for %%A in ("%_CODEX_CMD_DIR%.") do set "_CODEX_CMD_DIR=%%~fA"
set "_CODEX_ENGINE_CHECK=normalized-drive"
if not "%_CODEX_CMD_DIR:~1,2%"==":\" goto InvalidSystemEngine
set "_CODEX_ENGINE_CHECK=system32-suffix"
if /i not "%_CODEX_CMD_DIR:~-9%"=="\System32" goto InvalidSystemEngine
for %%A in ("%_CODEX_CMD_DIR%\..") do set "_CODEX_WINDOWS_ROOT=%%~fA"
set "_CODEX_BOOTSTRAP_PS=%_CODEX_CMD_DIR%\WindowsPowerShell\v1.0\powershell.exe"
rem IF EXIST "file\." can also match a regular file after normalization.
rem Require actual file attributes, then retain the full ancestor reparse gate.
set "_CODEX_ENGINE_CHECK=cmd-exists"
if not exist "%_CODEX_CMD_DIR%\cmd.exe" goto InvalidSystemEngine
set "_CODEX_ENGINE_CHECK=cmd-file-type"
set "_CODEX_ENGINE_ATTR="
for %%A in ("%_CODEX_CMD_DIR%\cmd.exe") do set "_CODEX_ENGINE_ATTR=%%~aA"
if not defined _CODEX_ENGINE_ATTR goto InvalidSystemEngine
if not "%_CODEX_ENGINE_ATTR:~0,1%"=="-" goto InvalidSystemEngine
set "_CODEX_ENGINE_CHECK=winps-exists"
if not exist "%_CODEX_BOOTSTRAP_PS%" goto InvalidSystemEngine
set "_CODEX_ENGINE_CHECK=winps-file-type"
set "_CODEX_ENGINE_ATTR="
for %%A in ("%_CODEX_BOOTSTRAP_PS%") do set "_CODEX_ENGINE_ATTR=%%~aA"
if not defined _CODEX_ENGINE_ATTR goto InvalidSystemEngine
if not "%_CODEX_ENGINE_ATTR:~0,1%"=="-" goto InvalidSystemEngine
set "_CODEX_ENGINE_CHECK=cmd-reparse"
set "CODEX_REPARSE_TARGET=%_CODEX_CMD_DIR%\cmd.exe"
call :RejectReparse
if errorlevel 1 goto InvalidSystemEngine
set "_CODEX_ENGINE_CHECK=winps-reparse"
set "CODEX_REPARSE_TARGET=%_CODEX_BOOTSTRAP_PS%"
call :RejectReparse
if errorlevel 1 goto InvalidSystemEngine
set "SystemRoot=%_CODEX_WINDOWS_ROOT%"
set "WINDIR=%_CODEX_WINDOWS_ROOT%"
set "SystemDrive=%_CODEX_WINDOWS_ROOT:~0,2%"
set "ComSpec=%_CODEX_CMD_DIR%\cmd.exe"
set "CODEX_REPARSE_TARGET=%~dp0."
call :RejectReparse
if errorlevel 1 (
  echo [Codex] Safety stop: package root is a reparse point: "%~dp0"
  exit /b 3
)
cd /d "%~dp0"
if errorlevel 1 exit /b 3
if not exist "%~dpn0.ps1" (
  echo [Codex] Safety stop: required script is missing: "%~dpn0.ps1"
  exit /b 3
)
set "CODEX_REPARSE_TARGET=%~dpn0.ps1"
call :RejectReparse
if errorlevel 1 (
  echo [Codex] Safety stop: target script is a reparse point: "%~dpn0.ps1"
  exit /b 3
)
for %%D in ("home" "sqlite" "tmp" "home-runtime" "appdata" "localappdata" "programdata" "cache" "login_json" "tool") do (
  if exist "%~dp0%%~D" (
    set "CODEX_REPARSE_TARGET=%~dp0%%~D"
    call :RejectReparse
    if errorlevel 1 (
      echo [Codex] Safety stop: package directory is a reparse point: "%~dp0%%~D"
      exit /b 3
    )
  )
)
rem WinPS creates profile/AppData and temp paths before executing any command.
rem Keep both trusted-engine invocations in a fresh owned startup directory,
rem never in real business state or the caller's host profile/temp directory.
set "RANDOM="
set "_CODEX_CLEANUP_STARTUP=%~dp0.codex-cleanup-startup-%RANDOM%-%RANDOM%-%RANDOM%"
if exist "%_CODEX_CLEANUP_STARTUP%" exit /b 3
mkdir "%_CODEX_CLEANUP_STARTUP%" >nul 2>nul
if not "%ERRORLEVEL%"=="0" exit /b 3
set "CODEX_REPARSE_TARGET=%_CODEX_CLEANUP_STARTUP%"
call :RejectReparse
if errorlevel 1 exit /b 3
set "CODEX_HOME=%~dp0home"
set "CODEX_SQLITE_HOME=%~dp0sqlite"
set "HOME=%_CODEX_CLEANUP_STARTUP%"
set "USERPROFILE=%_CODEX_CLEANUP_STARTUP%"
set "HOMEDRIVE=%~d0"
for %%A in ("%_CODEX_CLEANUP_STARTUP%") do set "HOMEPATH=%%~pnxA"
set "APPDATA=%_CODEX_CLEANUP_STARTUP%\AppData\Roaming"
set "LOCALAPPDATA=%_CODEX_CLEANUP_STARTUP%\AppData\Local"
set "PROGRAMDATA=%_CODEX_CLEANUP_STARTUP%"
set "ALLUSERSPROFILE=%_CODEX_CLEANUP_STARTUP%"
set "TEMP=%_CODEX_CLEANUP_STARTUP%"
set "TMP=%_CODEX_CLEANUP_STARTUP%"
set "TMPDIR=%_CODEX_CLEANUP_STARTUP%"
set "_CODEX_CLEANUP_PAUSE="
set "POWERSHELL_TELEMETRY_OPTOUT=1"
set "PSModuleAnalysisCachePath=NUL"
rem WinPS5.1 startup: do not trigger AllUsers insertion by including PSHOME.
set "PSModulePath=%~dp0cache\powershell\modules"
set "XDG_CACHE_HOME=%~dp0cache"
set "XDG_CONFIG_HOME=%~dp0appdata"
set "XDG_DATA_HOME=%~dp0localappdata"
set "XDG_STATE_HOME=%~dp0localappdata\state"
set "PIP_CONFIG_FILE=nul"
set "PIP_CACHE_DIR=%~dp0cache\pip"
set "PYTHONUSERBASE=%~dp0cache\python-userbase"
set "PYTHONPYCACHEPREFIX=%~dp0cache\pycache"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONNOUSERSITE=1"
set "NPM_CONFIG_CACHE=%~dp0cache\npm"
set "NPM_CONFIG_PREFIX=%~dp0cache\npm-prefix"
set "NPM_CONFIG_GLOBALCONFIG=%~dp0cache\npm\global.npmrc"
set "NPM_CONFIG_USERCONFIG=%~dp0home-runtime\.npmrc"
set "NODE_REPL_HISTORY=%~dp0home-runtime\.node_repl_history"
set "YARN_CACHE_FOLDER=%~dp0cache\yarn"
set "PNPM_HOME=%~dp0cache\pnpm"
set "PNPM_STORE_DIR=%~dp0cache\pnpm-store"
set "GOPATH="
set "GOCACHE="
set "GOMODCACHE="
set "GOROOT="
set "GOTOOLCHAIN="
set "GRADLE_USER_HOME=%~dp0cache\gradle"
set MAVEN_OPTS=-Dmaven.repo.local="%~dp0cache\maven"
set "UV_CACHE_DIR="
set "UV_PYTHON_INSTALL_DIR="
set "UV_TOOL_DIR="
set "UV_TOOL_BIN_DIR="
set "CODEX_INSTALL_DIR=%~dp0"
set "ANDROID_HOME=%~dp0tool\android\sdk"
set "ANDROID_SDK_ROOT=%~dp0tool\android\sdk"
set "ANDROID_USER_HOME=%~dp0home-runtime\.android"
set "ANDROID_SDK_HOME=%~dp0home-runtime"
set "JAVA_HOME=%~dp0tool\android\jdk"
set "ADB_VENDOR_KEYS=%~dp0home-runtime\.android\adbkey"
set "APKTOOL_FRAMEWORK_DIR=%~dp0cache\android\apktool-framework"
set "FRIDA_CACHE_DIR=%~dp0cache\android\frida"
set "MITMPROXY_HOME=%~dp0cache\android\mitmproxy"
set "APPIUM_HOME=%~dp0cache\android\appium"
set "APK_LAB_CACHE_DIR=%~dp0cache\android\apk-lab"
set "APK_LAB_TMP_DIR=%~dp0tmp\android"
set "APK_LAB_JOBS_DIR=%~dp0work\apk-jobs"
set "PATH=%~dp0tool\bin;%~dp0tool\python;%~dp0tool\python\Scripts;%~dp0cache\python-userbase\Scripts;%~dp0tool\node;%~dp0cache\npm-prefix;%~dp0cache\npm-prefix\node_modules\.bin;%~dp0cache\pnpm;%~dp0tool\android\jdk\bin;%~dp0tool\android\sdk\platform-tools;%~dp0tool\android\sdk\emulator;%~dp0tool\android\sdk\cmdline-tools\latest\bin;%~dp0tool\android\jadx\bin;%~dp0tool\android\dex2jar;%~dp0tool\android\apktool;%~dp0tool\android\maestro\bin;%~dp0tool\android\cli;%~dp0tool\android\cli\bin;%~dp0tool\android\bundletool;%~dp0tool\office\libreoffice\program;%~dp0tool\office\pandoc;%~dp0tool\pdf\poppler\Library\bin;%~dp0tool\pdf\poppler\bin;%~dp0tool\pdf\qpdf\bin;%~dp0tool\media\ffmpeg\bin;%~dp0tool\ocr\tesseract;%_CODEX_CMD_DIR%;%_CODEX_WINDOWS_ROOT%;%_CODEX_CMD_DIR%\WindowsPowerShell\v1.0;%_CODEX_CMD_DIR%\Wbem"
rem R19 preflight: executable and code file are independently checked.
set "_CODEX_BOOTSTRAP_ROOT=%~dp0."
set "_CODEX_BOOTSTRAP_ENTRYDIR=%~dp0."
set "_CODEX_BOOTSTRAP_CODE1=%~dpn0.ps1"
set "_CODEX_BOOTSTRAP_CODE2="
rem Do not inherit caller-supplied CLR profiling configuration into the trusted engine.
for %%V in (COR_ENABLE_PROFILING COR_ENABLE_PROFILING_32 COR_ENABLE_PROFILING_64 COR_ENABLE_PROFILING_ARM32 COR_ENABLE_PROFILING_ARM64 COR_ENABLE_PROFILING_X86 COR_ENABLE_PROFILING_X64 COR_PROFILER COR_PROFILER_32 COR_PROFILER_64 COR_PROFILER_ARM32 COR_PROFILER_ARM64 COR_PROFILER_X86 COR_PROFILER_X64 COR_PROFILER_PATH COR_PROFILER_PATH_32 COR_PROFILER_PATH_64 COR_PROFILER_PATH_ARM32 COR_PROFILER_PATH_ARM64 COR_PROFILER_PATH_X86 COR_PROFILER_PATH_X64) do set "%%V="
for %%V in (CORECLR_ENABLE_PROFILING CORECLR_ENABLE_PROFILING_32 CORECLR_ENABLE_PROFILING_64 CORECLR_ENABLE_PROFILING_ARM32 CORECLR_ENABLE_PROFILING_ARM64 CORECLR_ENABLE_PROFILING_X86 CORECLR_ENABLE_PROFILING_X64 CORECLR_PROFILER CORECLR_PROFILER_32 CORECLR_PROFILER_64 CORECLR_PROFILER_ARM32 CORECLR_PROFILER_ARM64 CORECLR_PROFILER_X86 CORECLR_PROFILER_X64 CORECLR_PROFILER_PATH CORECLR_PROFILER_PATH_32 CORECLR_PROFILER_PATH_64 CORECLR_PROFILER_PATH_ARM32 CORECLR_PROFILER_PATH_ARM64 CORECLR_PROFILER_PATH_X86 CORECLR_PROFILER_PATH_X64) do set "%%V="
"%_CODEX_BOOTSTRAP_PS%" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$env:PSModulePath=$PSHOME+'\Modules'; $ErrorActionPreference='Stop'; try { $sys=[IO.Path]::GetFullPath([Environment]::SystemDirectory).TrimEnd('\'); $win=[IO.Path]::GetFullPath([Environment]::GetFolderPath('Windows')).TrimEnd('\'); $engine=Join-Path $sys 'WindowsPowerShell\v1.0\powershell.exe'; if($sys -ine $env:_CODEX_CMD_DIR -or $win -ine $env:_CODEX_WINDOWS_ROOT -or $engine -ine $env:_CODEX_BOOTSTRAP_PS -or (Split-Path -Parent $engine) -ine $PSHOME -or $PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1){throw 'system engine'}; function Check([string]$p,[bool]$file) { $p=[IO.Path]::GetFullPath($p); if($p -notmatch '^[A-Za-z]:\\' -or $p.Substring(2).Contains(':')){throw 'path'}; $leaf=$true; $c=$p; while($c){$i=Get-Item -LiteralPath $c -Force -ErrorAction Stop; if(($i.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0){throw 'reparse'}; if($leaf -and $file){if($i.PSIsContainer -or $null -eq $i.PSObject.Properties['LinkType'] -or [string]$i.LinkType -eq 'HardLink' -or ([string]$i.Mode).Contains('l')){throw 'file'}}elseif(-not $i.PSIsContainer){throw 'parent'}; $leaf=$false; $c=[IO.Path]::GetDirectoryName($c.TrimEnd('\'))}; return $p }; $r=Check $env:_CODEX_BOOTSTRAP_ROOT $false; $r=$r.TrimEnd('\'); if($r.Contains(';')){throw 'semicolon'}; $e=Check $env:_CODEX_BOOTSTRAP_ENTRYDIR $false; $cwd=Check ([Environment]::CurrentDirectory) $false; if(-not ($cwd.Equals($r,[StringComparison]::OrdinalIgnoreCase) -or $cwd.StartsWith($r+'\',[StringComparison]::OrdinalIgnoreCase))){throw 'cwd'}; foreach($raw in @($env:_CODEX_BOOTSTRAP_CODE1,$env:_CODEX_BOOTSTRAP_CODE2)){if($raw){$p=Check $raw $true; if(-not $p.StartsWith($r+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'boundary'}}}; exit 0 } catch { [Console]::Error.WriteLine('Safety stop: unsafe package/code/cwd; target NOT EXECUTED.'); exit 3 }" <nul
if not "%ERRORLEVEL%"=="0" goto BootstrapRejected
if not "%~1"=="" goto RunWithArguments
set "_CODEX_CLEANUP_PAUSE=1"
"%_CODEX_BOOTSTRAP_PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dpn0.ps1" -InteractiveMode
set "CODEX_EXIT_CODE=%ERRORLEVEL%"
goto FinishCleanup
:RunWithArguments
"%_CODEX_BOOTSTRAP_PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dpn0.ps1" %*
set "CODEX_EXIT_CODE=%ERRORLEVEL%"
goto FinishCleanup
:BootstrapRejected
set "CODEX_EXIT_CODE=3"
:FinishCleanup
rem Both WinPS children have exited. Reclaim only the exact startup artifacts
rem in this invocation's fresh directory. Never recursively delete, never
rem touch a pre-existing path, and fail closed on an unexpected residual.
call :RemoveStartupFile "AppData\Local\Microsoft\Windows\PowerShell\StartupProfileData-NonInteractive"
if errorlevel 1 goto StartupCleanupFailed
call :RemoveStartupFile "AppData\Local\Microsoft\Windows\PowerShell\StartupProfileData-Interactive"
if errorlevel 1 goto StartupCleanupFailed
call :RemoveStartupDirectory "AppData\Local\Microsoft\Windows\PowerShell"
if errorlevel 1 goto StartupCleanupFailed
call :RemoveStartupDirectory "AppData\Local\Microsoft\Windows"
if errorlevel 1 goto StartupCleanupFailed
call :RemoveStartupDirectory "AppData\Local\Microsoft"
if errorlevel 1 goto StartupCleanupFailed
call :RemoveStartupDirectory "AppData\Local"
if errorlevel 1 goto StartupCleanupFailed
call :RemoveStartupDirectory "AppData\Roaming"
if errorlevel 1 goto StartupCleanupFailed
call :RemoveStartupDirectory "AppData"
if errorlevel 1 goto StartupCleanupFailed
set "CODEX_REPARSE_TARGET=%_CODEX_CLEANUP_STARTUP%"
call :RejectReparse
if errorlevel 1 goto StartupCleanupFailed
rd "%_CODEX_CLEANUP_STARTUP%" 2>nul
if not "%ERRORLEVEL%"=="0" goto StartupCleanupFailed
if exist "%_CODEX_CLEANUP_STARTUP%" goto StartupCleanupFailed
goto CleanupExit
:StartupCleanupFailed
echo [Codex] CLEANUP_STARTUP_REMAINDER: refused unsafe or unexpected startup residue in "%_CODEX_CLEANUP_STARTUP%".
if "%CODEX_EXIT_CODE%"=="0" set "CODEX_EXIT_CODE=4"
:CleanupExit
if defined _CODEX_CLEANUP_PAUSE pause
exit /b %CODEX_EXIT_CODE%
:RemoveStartupFile
setlocal DisableDelayedExpansion
set "CODEX_REPARSE_TARGET=%_CODEX_CLEANUP_STARTUP%\%~1"
if not exist "%CODEX_REPARSE_TARGET%" goto StartupPathAbsent
call :RejectReparse
if errorlevel 1 goto StartupPathUnsafe
set "_CODEX_STARTUP_ATTR="
for %%A in ("%CODEX_REPARSE_TARGET%") do set "_CODEX_STARTUP_ATTR=%%~aA"
if not "%_CODEX_STARTUP_ATTR:~0,1%"=="-" goto StartupPathUnsafe
del /q "%CODEX_REPARSE_TARGET%" >nul 2>nul
if not "%ERRORLEVEL%"=="0" goto StartupPathUnsafe
if exist "%CODEX_REPARSE_TARGET%" goto StartupPathUnsafe
goto StartupPathAbsent
:RemoveStartupDirectory
setlocal DisableDelayedExpansion
set "CODEX_REPARSE_TARGET=%_CODEX_CLEANUP_STARTUP%\%~1"
if not exist "%CODEX_REPARSE_TARGET%" goto StartupPathAbsent
call :RejectReparse
if errorlevel 1 goto StartupPathUnsafe
set "_CODEX_STARTUP_ATTR="
for %%A in ("%CODEX_REPARSE_TARGET%") do set "_CODEX_STARTUP_ATTR=%%~aA"
if /i not "%_CODEX_STARTUP_ATTR:~0,1%"=="d" goto StartupPathUnsafe
rd "%CODEX_REPARSE_TARGET%" 2>nul
if not "%ERRORLEVEL%"=="0" goto StartupPathUnsafe
if exist "%CODEX_REPARSE_TARGET%" goto StartupPathUnsafe
:StartupPathAbsent
endlocal
exit /b 0
:StartupPathUnsafe
endlocal
exit /b 1
:InvalidSystemEngine
echo [Codex] Safety stop: unable to locate a trusted Windows System32 PowerShell 5.1 engine. Target NOT EXECUTED.
echo [Codex] Engine check: %_CODEX_ENGINE_CHECK%
exit /b 3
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
