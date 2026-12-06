#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$TaskScript,
    [ValidateRange(1,1800)][int]$TaskTimeoutSec = 120,
    [switch]$TaskAuthorized
)
# This entry is deliberately separate from stock Codex exec_command. It
# guards the first user command, not the engine's internal startup itself.
if ($MyInvocation.InvocationName -eq '.' -or $PSVersionTable.PSEdition -ne 'Desktop' -or
    $PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) {
    throw 'Use the built-in Windows PowerShell 5.1 -NoProfile -File entry.'
}
if (-not $TaskAuthorized) { throw 'Select the package task explicitly with -TaskAuthorized.' }
$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules')
$ErrorActionPreference = 'Stop'
# Validate from the filesystem root before dot-sourcing any project helper.
$entry = [IO.Path]::GetFullPath($PSCommandPath)
$ancestors = New-Object System.Collections.Stack
$cursor = $entry
while ($cursor) {
    $ancestors.Push($cursor)
    $parent = Split-Path -Parent $cursor
    if ($parent -eq $cursor) { break }
    $cursor = $parent
}
while ($ancestors.Count -gt 0) {
    $item = Get-Item -LiteralPath $ancestors.Pop() -Force -ErrorAction Stop
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        ($item.PSObject.Properties['LinkType'] -and $item.LinkType) -or
        (-not $item.PSIsContainer -and ([string]$item.Mode).Contains('l'))) {
        throw 'Unsafe PowerShell task entry path.'
    }
}
$helper = Join-Path $PSScriptRoot 'portable-automation.ps1'
$item = Get-Item -LiteralPath $helper -Force -ErrorAction Stop
if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    ($item.PSObject.Properties['LinkType'] -and $item.LinkType) -or ([string]$item.Mode).Contains('l')) {
    throw 'Unsafe PowerShell task helper.'
}
. $helper
$root = Get-AutomationRoot
if ($env:CODEX_INSTALL_DIR -ine $root) { throw 'Use the current package launch environment.' }
$work = Assert-AutomationPath -Root $root -Path (Join-Path $root 'work') -Directory
if (-not [IO.Path]::IsPathRooted($TaskScript)) { $TaskScript = Join-Path $root $TaskScript }
$task = Assert-AutomationPath -Root $work -Path $TaskScript
if ([IO.Path]::GetExtension($task) -ine '.ps1') { throw 'Select a .ps1 file inside package work.' }
$modules = Assert-AutomationPath -Root $root -Path (Join-Path $root 'cache\powershell\modules') -Directory
Assert-AutomationTree -Root $root -Path $modules
$engineDir = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'PowerShell\7'
$engine = Assert-AutomationPath -Root $engineDir -Path (Join-Path $engineDir 'pwsh.exe')
$tmp = New-AutomationDirectory -Root $root -Path (Join-Path $root 'tmp')
$session = Join-Path $tmp ('ps7-task-' + [Guid]::NewGuid().ToString('N'))
if ([IO.Directory]::Exists($session) -or [IO.File]::Exists($session)) { throw 'Task session already exists.' }
$session = New-AutomationDirectory -Root $tmp -Path $session
# No cmdlet/module discovery before these first language/.NET operations.
# The initial raw path is observed, not presented as already isolated.
$prelude = @'
$ErrorActionPreference = 'Stop'
$stage = 'engine'
try {
    if ($PSVersionTable.PSEdition -ne 'Core' -or $PSVersionTable.PSVersion.Major -ne 7 -or
        [Diagnostics.Process]::GetCurrentProcess().MainModule.FileName -ine $env:PORTABLE_PS7_ENGINE) {
        throw 'engine'
    }
    $engineModules = [IO.Path]::Combine($PSHOME, 'Modules')
    $packageModules = $env:PORTABLE_PS7_MODULES
    if (-not [IO.Directory]::Exists($packageModules) -or -not [IO.Directory]::Exists($engineModules)) {
        throw 'modules'
    }
    $stage = 'raw-path'
    $raw = $env:PSModulePath
    $rawPaths = @($raw -split ';')
    $shared = [IO.Path]::Combine([Environment]::GetFolderPath('ProgramFiles'), 'PowerShell\Modules')
    $documents = [Environment]::GetFolderPath('MyDocuments','DoNotVerify')
    $personal = if ($documents) { [IO.Path]::Combine($documents, 'PowerShell\Modules') } else { '' }
    if ($rawPaths -inotcontains $packageModules -or
        $rawPaths -inotcontains $engineModules) { throw 'missing startup path' }
    $extra = 0
    foreach ($p in $rawPaths) {
        if ($p -and $p -ine $packageModules -and $p -ine $engineModules) {
            if ($p -ine $shared -and $p -ine $personal) { throw 'unexpected startup path' }
            $extra++
        }
    }
    $env:PSModulePath = $packageModules + ';' + $engineModules
    $stage = 'preloaded'
    # The core Get-Module cmdlet is not a third-party module. Reject preloaded
    # modules outside the guarded roots rather than removing/reloading them.
    foreach ($m in @(Microsoft.PowerShell.Core\Get-Module)) {
        $path = $m.Path
        if (-not $path) { throw 'preloaded' }
        $full = [IO.Path]::GetFullPath($path)
        if (-not ($full.StartsWith($engineModules+'\',[StringComparison]::OrdinalIgnoreCase) -or
                  $full.StartsWith($packageModules+'\',[StringComparison]::OrdinalIgnoreCase))) {
            throw 'preloaded'
        }
    }
    [Console]::WriteLine(('PS7_GUARDED_FIRST_COMMAND=READY raw_extra={0}' -f $extra))
    $stage = 'task'
    $global:LASTEXITCODE = 0
    & $env:PORTABLE_PS7_TASK
    $taskSucceeded = $?
    $taskExitCode = $LASTEXITCODE
    if ($taskExitCode -ne 0) { exit $taskExitCode }
    if (-not $taskSucceeded) { exit 1 }
    exit 0
} catch {
    [Console]::Error.WriteLine('PS7_GUARDED_TASK=FAILED stage=' + $stage)
    exit 1
}
'@
try {
    Initialize-AutomationSupervisor -Root $root
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($prelude))
    $start = New-AutomationStartInfo -Root $root -FilePath $engine -WindowsPowerShell7 -WorkingDirectory (Split-Path -Parent $task) -SessionDirectory $session -CaptureOutput -Arguments @('-NoLogo','-NoProfile','-NonInteractive','-EncodedCommand',$encoded)
    $start.EnvironmentVariables['CODEX_INSTALL_DIR'] = $root
    $start.EnvironmentVariables['CODEX_HOME'] = Join-Path $root 'home'
    $start.EnvironmentVariables['PSModulePath'] = $modules
    $start.EnvironmentVariables['PORTABLE_PS7_ENGINE'] = $engine
    $start.EnvironmentVariables['PORTABLE_PS7_MODULES'] = $modules
    $start.EnvironmentVariables['PORTABLE_PS7_TASK'] = $task
    $start.EnvironmentVariables['PATH'] = (Join-Path $root 'tool\python') + ';' + (Join-Path $root 'tool\bin') + ';' + (Join-Path ([Environment]::GetFolderPath('Windows')) 'System32')
    # Keep the actual sandbox/proxy policy; no elevation or execution-policy override.
    foreach ($name in @('CODEX_SANDBOX_NETWORK_ACCESS','CODEX_APPROVAL_POLICY','CODEX_SANDBOX_MODE')) {
        $value = [Environment]::GetEnvironmentVariable($name)
        if ($null -ne $value) { $start.EnvironmentVariables[$name] = $value }
    }
    $result = Invoke-PortableProcess -StartInfo $start -PackageRoot $root -TimeoutMs ($TaskTimeoutSec*1000)
    [Console]::Write($result.StdOut)
    [Console]::Error.Write($result.StdErr)
    $exitCode = $result.ExitCode
} finally {
    Remove-AutomationSession -Root $root -Path $session
}
exit $exitCode
