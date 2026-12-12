#Requires -Version 5.1
$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules')
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$nativeArgs = @($args)
if ($Root.Contains(';') -or $Root -notmatch '^[A-Za-z]:\\') { throw 'Unsupported package path.' }
$automation = Join-Path $Root 'tool\automation\portable-automation.ps1'
for ($p = $automation; $p; $p = [IO.Path]::GetDirectoryName($p)) {
    $item = Get-Item -LiteralPath $p -Force
    if ($item.LinkType -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        ([string]$item.Mode).Contains('l')) { throw 'Unsafe bootstrap path.' }
}
. $automation
$lockPath = Assert-AutomationPath $Root (Join-Path $Root '.antigravity.instance.lock') -MayNotExist
try { $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None') }
catch { Write-Host 'Antigravity 已启动或正在维护。'; exit 2 }

$session = $null
try {
    foreach ($file in @('tool\portable-process.ps1','tool\antigravity-skills.ps1',
        'tool\antigravity\menu.py','tool\antigravity-core.ps1','tool\antigravity-core.json',
        'tool\install-antigravity.ps1','tool\python\python.exe','tool\node\node.exe')) {
        [void](Assert-AutomationPath $Root (Join-Path $Root $file))
    }
    . (Join-Path $Root 'tool\portable-process.ps1')
    . (Join-Path $Root 'tool\antigravity-skills.ps1')
    $private = New-AutomationDirectory $Root (Join-Path $Root 'antigravity')
    $profileHome = New-AutomationDirectory $Root (Join-Path $private 'home')
    $work = New-AutomationDirectory $Root (Join-Path $Root 'work')
    [void](New-AutomationDirectory $Root (Join-Path $Root 'tmp'))
    $session = New-AutomationDirectory $Root (Join-Path $private ('tmp\' + [guid]::NewGuid().ToString('N')))
    # Do not import env.ps1, API configuration or inherited provider credentials.
    $keep = 'COMPUTERNAME','USERNAME','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','OS',
        'TERM','TERM_PROGRAM','WT_SESSION','COLORTERM','NO_COLOR','LANG','LC_ALL','PSModulePath',
        'SystemRoot','WINDIR','SystemDrive','ComSpec','PSExecutionPolicyPreference','PSModuleAnalysisCachePath'
    foreach ($key in @([Environment]::GetEnvironmentVariables().Keys)) {
        if ($key -notin $keep) { [Environment]::SetEnvironmentVariable($key, $null) }
    }
    $system = [Environment]::SystemDirectory
    $env:SystemRoot = $env:WINDIR = [IO.Path]::GetDirectoryName($system)
    $env:SystemDrive = [IO.Path]::GetPathRoot($system).TrimEnd('\')
    $env:ComSpec = Join-Path $system 'cmd.exe'
    $env:PATHEXT = '.COM;.EXE;.BAT;.CMD'
    $env:NoDefaultCurrentDirectoryInExePath = '1'
    $env:PSModuleAnalysisCachePath = 'NUL'
    $env:POWERSHELL_TELEMETRY_OPTOUT = '1'
    $env:HOME = $env:USERPROFILE = $profileHome
    $env:HOMEDRIVE = $Root.Substring(0,2)
    $env:HOMEPATH = $profileHome.Substring(2)
    $env:TEMP = $env:TMP = $env:TMPDIR = $session
    $env:AGY_CLI_DISABLE_AUTO_UPDATE = 'true'
    $env:AGY_CLI_FORCE_FILE_TOKEN_STORAGE = '1'
    $env:ANTIGRAVITY_PORTABLE_ROOT = $Root
    $env:ANTIGRAVITY_PORTABLE_WORK = $work
    $env:ANTIGRAVITY_PORTABLE_HOME = $profileHome
    $env:ANTIGRAVITY_PORTABLE_SKILLS = Join-Path $Root 'home\skills'
    $env:ANTIGRAVITY_PORTABLE_CHROME = Join-Path $Root 'b01\chrome.exe'
    $env:ANTIGRAVITY_PORTABLE_PLAYWRIGHT = Join-Path $Root 'tool\automation\playwright\node_modules\playwright'
    $env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1'
    $dirs = @{
        APPDATA='appdata\roaming'; LOCALAPPDATA='appdata\local'; PROGRAMDATA='appdata\program'
        XDG_CONFIG_HOME='appdata\config'; XDG_DATA_HOME='appdata\data'; XDG_STATE_HOME='appdata\state'
        XDG_CACHE_HOME='cache\xdg'; NPM_CONFIG_CACHE='cache\npm'; NPM_CONFIG_PREFIX='cache\npm-prefix'
        PYTHONUSERBASE='cache\python-userbase'; PYTHONPYCACHEPREFIX='cache\pycache'; PIP_CACHE_DIR='cache\pip'
        NODE_COMPILE_CACHE='cache\node'; COREPACK_HOME='cache\corepack'; PLAYWRIGHT_BROWSERS_PATH='cache\playwright'
        GEMINI_HOME='home\.gemini'; ANDROID_USER_HOME='home\.android'; GRADLE_USER_HOME='cache\gradle'
    }
    foreach ($key in $dirs.Keys) {
        [Environment]::SetEnvironmentVariable($key,(New-AutomationDirectory $Root (Join-Path $private $dirs[$key])))
    }
    $env:ALLUSERSPROFILE = $env:PROGRAMDATA
    $env:ANTIGRAVITY_PORTABLE_ANDROID_TOOLS = Join-Path $Root 'tool\android\platform-tools'
    $env:ANDROID_SDK_HOME = $profileHome
    $env:ADB_VENDOR_KEYS = Join-Path $env:ANDROID_USER_HOME 'adbkey'
    $env:ANDROID_ADB_LOG_PATH = Join-Path $session 'adb.log'
    $env:PIP_CONFIG_FILE = 'nul'
    $env:PYTHONUTF8 = $env:PYTHONNOUSERSITE = $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:NPM_CONFIG_USERCONFIG = Join-Path $profileHome '.npmrc'
    $env:NPM_CONFIG_GLOBALCONFIG = Join-Path $env:NPM_CONFIG_CACHE 'global.npmrc'
    $env:NPM_CONFIG_UPDATE_NOTIFIER = 'false'
    $env:NODE_REPL_HISTORY = Join-Path $profileHome '.node_repl_history'
    $env:GIT_CONFIG_NOSYSTEM = '1'
    $env:GIT_CONFIG_GLOBAL = Join-Path $profileHome '.gitconfig'
    $env:GIT_CEILING_DIRECTORIES = $Root
    $paths = foreach ($rel in @('bin','python','python\Scripts','node','git\cmd','android\cli\bin',
        'android\sdk\platform-tools','android\jdk\bin')) {
        $path = Join-Path $Root ('tool\' + $rel)
        if ([IO.Directory]::Exists($path)) { Assert-AutomationPath $Root $path -Directory }
    }
    $env:Path = (@($paths) + @($system,$env:SystemRoot,(Join-Path $system 'Wbem'),$PSHOME)) -join ';'
    foreach ($rel in @('antigravity-cli\settings.json','config\mcp_config.json')) {
        [void](Assert-AutomationPath $Root (Join-Path $env:GEMINI_HOME $rel) -MayNotExist)
    }
    Sync-AntigravitySkills -Root $Root -Home $profileHome
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path $Root 'tool\python\python.exe'
    $psi.WorkingDirectory = $work
    $psi.UseShellExecute = $false
    $psi.EnvironmentVariables.Remove('PSExecutionPolicyPreference')
    $argv = @('-I','-B','-X','utf8','-u',(Join-Path $Root 'tool\antigravity\menu.py')) + $nativeArgs
    $psi.Arguments = (@($argv | ForEach-Object { ConvertTo-AutomationArgument $_ }) -join ' ')
    $result = Invoke-PortableProcess -StartInfo $psi -PackageRoot $Root -TimeoutMs 0
    exit $result.ExitCode
} finally {
    try {
        if ($session) {
            Assert-AutomationTree -Root $Root -Path $session
            Remove-Item -LiteralPath $session -Recurse -Force
        }
    } catch { Write-Warning '本次临时目录未清空，请关闭占用程序后重试。' }
    $lock.Dispose()
}
