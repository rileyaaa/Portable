# ============================================================
# AI Portable 隔离检查脚本
# 默认只检查包内；读取真实用户目录/注册表属于包外操作，必须显式授权。
# 用法：
#   .\检查隔离.ps1                       # 仅包内
#   .\检查隔离.ps1 -ScanHostResidue      # 本次明确允许只读扫描宿主残留
#   .\检查隔离.ps1 -PromptHostScan       # 交互询问一次
# ============================================================
param(
    [switch]$Pause,
    [switch]$ScanHostResidue,
    [switch]$PromptHostScan
)

$ErrorActionPreference = "Stop"
$Root = [System.IO.Path]::GetFullPath((Split-Path -Parent $MyInvocation.MyCommand.Path)).TrimEnd("\\")
# Match the other direct PS1 entry points: validate the entry and every
# ancestor before creating any runtime directory or reading package state.
$bootstrapAncestors = New-Object System.Collections.Stack
$bootstrapCursor = [IO.Path]::GetFullPath($PSCommandPath)
while ($bootstrapCursor) {
    $bootstrapAncestors.Push($bootstrapCursor)
    $bootstrapParent = Split-Path -Parent $bootstrapCursor
    if ($bootstrapParent -eq $bootstrapCursor) { break }
    $bootstrapCursor = $bootstrapParent
}
while ($bootstrapAncestors.Count -gt 0) {
    $bootstrapItem = Get-Item -LiteralPath $bootstrapAncestors.Pop() -Force -ErrorAction Stop
    if (($bootstrapItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
        ($bootstrapItem.PSObject.Properties['LinkType'] -and $bootstrapItem.LinkType) -or
        (-not $bootstrapItem.PSIsContainer -and ([string]$bootstrapItem.Mode).Contains('l'))) {
        throw '隔离检查入口及其祖先目录不能是 hardlink/reparse/link。'
    }
}

function Test-IsUnderDirectory {
    param([string]$Path, [string]$Directory)
    try {
        if ([string]::IsNullOrWhiteSpace($Path) -or [string]::IsNullOrWhiteSpace($Directory)) { return $false }
        $fullPath = [System.IO.Path]::GetFullPath($Path).TrimEnd("\\")
        $baseDir = [System.IO.Path]::GetFullPath($Directory).TrimEnd("\\")
        if (-not (Test-Path -LiteralPath $baseDir)) { return $false }
        $baseItem = Get-Item -LiteralPath $baseDir -Force -ErrorAction Stop
        if (($baseItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return $false }
        if ($fullPath.Equals($baseDir, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
        $prefix = $baseDir + "\"
        if (-not $fullPath.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
        $relative = $fullPath.Substring($prefix.Length)
        $current = $baseDir
        foreach ($segment in @($relative -split '\\')) {
            if ([string]::IsNullOrWhiteSpace($segment)) { continue }
            $current = Join-Path $current $segment
            if (Test-Path -LiteralPath $current) {
                $item = Get-Item -LiteralPath $current -Force -ErrorAction Stop
                if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return $false }
            }
        }
        return $true
    } catch { return $false }
}

$PortableHome = Join-Path $Root "home-runtime"
$PortableAppData = Join-Path $Root "appdata"
$PortableLocalAppData = Join-Path $Root "localappdata"
$PortableProgramData = Join-Path $Root "programdata"
$PortableTmp = Join-Path $Root "tmp"
$PortableCache = Join-Path $Root "cache"
foreach ($dir in @(
    $PortableHome, $PortableAppData, $PortableLocalAppData, $PortableProgramData, $PortableTmp,
    (Join-Path $PortableLocalAppData "Microsoft\Windows\PowerShell"),
    $PortableCache, (Join-Path $PortableCache "pip"), (Join-Path $PortableCache "npm"),
    (Join-Path $PortableCache "npm-prefix"), (Join-Path $PortableCache "python-userbase"),
    (Join-Path $PortableCache "pycache")
)) {
    if (-not (Test-IsUnderDirectory -Path $dir -Directory $Root)) { throw "拒绝包外或重解析点目录：$dir" }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
}

$env:HOME=$PortableHome; $env:USERPROFILE=$PortableHome
$env:APPDATA=$PortableAppData; $env:LOCALAPPDATA=$PortableLocalAppData
$env:PROGRAMDATA=$PortableProgramData; $env:ALLUSERSPROFILE=$PortableProgramData
$env:TEMP=$PortableTmp; $env:TMP=$PortableTmp; $env:TMPDIR=$PortableTmp
$env:XDG_CACHE_HOME=$PortableCache; $env:XDG_CONFIG_HOME=$PortableAppData
$env:XDG_DATA_HOME=$PortableLocalAppData; $env:XDG_STATE_HOME=Join-Path $PortableLocalAppData "state"
$env:PSModuleAnalysisCachePath=Join-Path $PortableLocalAppData "Microsoft\Windows\PowerShell\ModuleAnalysisCache"
$env:PIP_CACHE_DIR=Join-Path $PortableCache "pip"; $env:PYTHONUSERBASE=Join-Path $PortableCache "python-userbase"
$env:PYTHONPYCACHEPREFIX=Join-Path $PortableCache "pycache"; $env:NPM_CONFIG_CACHE=Join-Path $PortableCache "npm"
$env:NPM_CONFIG_PREFIX=Join-Path $PortableCache "npm-prefix"; $env:NPM_CONFIG_GLOBALCONFIG=Join-Path $PortableCache "npm\global.npmrc"
$env:NPM_CONFIG_USERCONFIG=Join-Path $PortableHome ".npmrc"
$env:CODEX_INSTALL_DIR=$Root; $env:POWERSHELL_TELEMETRY_OPTOUT="1"

if ($PromptHostScan -and -not $ScanHostResidue) {
    $answer = Read-Host "隔离检查需要读取真实用户目录和 HKCU 注册表才能扫描包外残留。是否仅本次允许只读扫描宿主？(y/N)"
    if ($answer -match '^(?i:y|yes)$') { $ScanHostResidue = $true }
}

function Get-FixedPackageDirectoryState {
    param([string]$DirectoryRoot,[string]$Relative)
    # Only fixed names under the root already checked by this script's bootstrap.
    if ($Relative -cnotmatch '^(?:[a-z][a-z_-]*|[.](?:agents|gemini))(?:\\(?:[a-z][a-z_-]*|[.](?:agents|gemini)))*$') {
        return 'UNVERIFIABLE'
    }
    $current=$DirectoryRoot
    foreach ($segment in ($Relative -split '\\')) {
        try {
            $current=Join-Path $current $segment
            $item=Get-Item -LiteralPath $current -Force -ErrorAction Stop
        } catch {
            if ($_.CategoryInfo.Category -eq [System.Management.Automation.ErrorCategory]::ObjectNotFound -and
                $_.FullyQualifiedErrorId -ceq 'PathNotFound,Microsoft.PowerShell.Commands.GetItemCommand') {
                return 'MISSING'
            }
            return 'UNVERIFIABLE'
        }
        if ($null -eq $item -or $item.PSProvider.Name -ne 'FileSystem' -or
            ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
            ($item.PSObject.Properties['LinkType'] -and $item.LinkType) -or
            ([string]$item.Mode).Contains('l')) {
            return 'UNVERIFIABLE'
        }
        if (-not $item.PSIsContainer) { return 'WRONG_TYPE' }
    }
    return 'DIRECTORY'
}

function Write-FixedPackageDirectoryState {
    param([string]$Path,[string]$State,[switch]$Optional)
    switch ($State) {
        'DIRECTORY'  { Write-Host "  OK  $Path" }
        'MISSING'    {
            if ($Optional) { Write-Host "  提示：可选目录缺少：$Path" -ForegroundColor DarkGray }
            else { Write-Host "  缺少目录：$Path" -ForegroundColor Yellow }
        }
        'WRONG_TYPE' { Write-Host "  警告：不是目录（或父路径不是目录）：$Path" -ForegroundColor Yellow }
        default      { Write-Host "  警告：无法验证目录（可能为链接或无法读取）：$Path" -ForegroundColor Yellow }
    }
}

Write-Host "当前便携包目录： $Root" -ForegroundColor Cyan
Write-Host ""
Write-Output 'PACKAGE_PATH_SNAPSHOT=POST_BOOTSTRAP_FIXED_PATHS_ONLY'
Write-Output 'HOST_WRITE_MONITOR=NOT_RUN'
Write-Host "这是启动初始化后的固定路径快照；初始化可能已补建部分目录。"
Write-Host "包根安全检查：" -ForegroundColor Green
Write-Host "  OK  入口及包根祖先不含 hardlink/junction/symlink/reparse point"

$KnownInside = @('home','logs','sqlite','login_json','tmp','work','cache','appdata','localappdata','programdata','home-runtime','tool')
$KnownInsideStates = @{}
$PackageWarnings = $false
Write-Host ""
Write-Host "包内固定目录快照：" -ForegroundColor Green
foreach ($relative in $KnownInside) {
    $state=Get-FixedPackageDirectoryState -DirectoryRoot $Root -Relative $relative
    $KnownInsideStates[$relative]=$state
    Write-FixedPackageDirectoryState -Path (Join-Path $Root $relative) -State $state
    if ($state -ne 'DIRECTORY') { $PackageWarnings=$true }
}

# These directories are absent on a Codex-only installation. Never create a
# Google profile or open its settings, sessions or credentials during a check.
Write-Host 'Antigravity 可选目录与本地核心检查：' -ForegroundColor Green
foreach ($relative in @('antigravity\home','antigravity\home\.gemini',
                         'antigravity\home\.gemini\config\skills','antigravity\appdata',
                         'antigravity\cache','antigravity\tmp')) {
    $state = Get-FixedPackageDirectoryState -DirectoryRoot $Root -Relative $relative
    Write-FixedPackageDirectoryState -Path (Join-Path $Root $relative) -State $state -Optional
    if ($state -in @('WRONG_TYPE','UNVERIFIABLE')) { $PackageWarnings = $true }
}
$binState = Get-FixedPackageDirectoryState -DirectoryRoot $Root -Relative 'bin'
try {
    if ($binState -in @('WRONG_TYPE','UNVERIFIABLE')) { throw 'Unsafe bin' }
    if ($binState -eq 'DIRECTORY' -and (Test-Path -LiteralPath (Join-Path $Root 'bin\agy.exe') -ErrorAction Stop)) {
        if ($KnownInsideStates['tool'] -ne 'DIRECTORY') { throw 'Unsafe tool directory' }
        $helper = Get-Item -LiteralPath (Join-Path $Root 'tool\antigravity-core.ps1') -Force -ErrorAction Stop
        if ($helper.PSIsContainer -or $helper.LinkType -or ([string]$helper.Mode).Contains('l') -or
            ($helper.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unsafe core verifier' }
        . $helper.FullName
        [void](Resolve-AntigravityCore -Root $Root -Offline)
        Write-Output 'ANTIGRAVITY_CORE=VERIFIED'
    } else {
        Write-Output 'ANTIGRAVITY_CORE=NOT_INSTALLED'
    }
} catch {
    $PackageWarnings = $true
    Write-Output 'ANTIGRAVITY_CORE=UNVERIFIABLE'
}
Write-Output 'ANTIGRAVITY_CREDENTIAL_STORE=NOT_INSPECTED'

function Test-LegacyOpenPyxlRootTemp($item) {
    if ($null -eq $item -or $item.PSIsContainer) { return $false }
    if ([System.IO.Path]::GetDirectoryName($item.FullName).TrimEnd('\\') -ne $Root.TrimEnd('\\')) { return $false }
    return $item.Name -like 'openpyxl.*'
}
function Test-LoginJsonTempFile($item) {
    if ($null -eq $item -or $item.PSIsContainer) { return $false }
    return ($item.Name -like 'login-json-http-*' -or $item.Name -like 'login-json-probe-*.json' -or
        $item.Name -like 'login-json-*.body' -or $item.Name -like 'login-json-*.headers' -or
        $item.Name -like 'login-json-*.request.json' -or $item.Name -like 'login-json-*.stderr' -or
        $item.Name -like '__PSScriptPolicyTest_*' -or $item.Name -like 'openpyxl.*')
}
Write-Host ""
Write-Host "包内临时残留检查：" -ForegroundColor Green
$RootTempJunk=@(Get-ChildItem -LiteralPath $Root -Force -File -ErrorAction Stop | Where-Object { Test-LegacyOpenPyxlRootTemp $_ })
$TmpTempJunk=@(); $TmpDir=Join-Path $Root 'tmp'
$TmpExamined=($KnownInsideStates['tmp'] -eq 'DIRECTORY' -and (Test-IsUnderDirectory -Path $TmpDir -Directory $Root))
if ($TmpExamined) { $TmpTempJunk=@(Get-ChildItem -LiteralPath $TmpDir -Force -File -ErrorAction Stop | Where-Object { Test-LoginJsonTempFile $_ }) }
if ($RootTempJunk.Count) { $PackageWarnings=$true; Write-Host "  发现包根旧版 openpyxl 临时残留：$($RootTempJunk.Count) 个" -ForegroundColor Yellow } else { Write-Host "  未发现包根旧版 openpyxl 临时残留" }
if (-not $TmpExamined) { $PackageWarnings=$true; Write-Host "  未检查 tmp 内临时残留：目录无法验证。" -ForegroundColor Yellow }
elseif ($TmpTempJunk.Count) { $PackageWarnings=$true; Write-Host "  发现 tmp 内账号检测临时残留：$($TmpTempJunk.Count) 个" -ForegroundColor Yellow } else { Write-Host "  未发现 tmp 内账号检测临时残留" }

Write-Host ""
Write-Host "插件隔离检查（包内）：" -ForegroundColor Green
$CodexHome=Join-Path $Root 'home'; $PluginRoot=Join-Path $CodexHome 'plugins'; $PluginMarketplace=Join-Path $CodexHome '.agents\plugins\marketplace.json'
$PluginRootState=Get-FixedPackageDirectoryState -DirectoryRoot $Root -Relative 'home\plugins'
$MarketplaceParentState=Get-FixedPackageDirectoryState -DirectoryRoot $Root -Relative 'home\.agents\plugins'
Write-FixedPackageDirectoryState -Path $PluginRoot -State $PluginRootState -Optional
Write-FixedPackageDirectoryState -Path (Split-Path -Parent $PluginMarketplace) -State $MarketplaceParentState -Optional
if ($PluginRootState -in @('WRONG_TYPE','UNVERIFIABLE')) { $PackageWarnings=$true }
if ($MarketplaceParentState -in @('WRONG_TYPE','UNVERIFIABLE') -or
    ($MarketplaceParentState -eq 'DIRECTORY' -and -not (Test-IsUnderDirectory -Path $PluginMarketplace -Directory $Root))) {
    $PackageWarnings=$true
    Write-Host "  警告：Marketplace JSON 路径不安全或无法验证，未读取。" -ForegroundColor Yellow
} elseif ($MarketplaceParentState -eq 'DIRECTORY' -and (Test-Path -LiteralPath $PluginMarketplace)) {
    try {
        $marketItem=Get-Item -LiteralPath $PluginMarketplace -Force -ErrorAction Stop
        if ($marketItem.PSIsContainer -or
            ($marketItem.PSObject.Properties['LinkType'] -and $marketItem.LinkType) -or
            ([string]$marketItem.Mode).Contains('l')) {
            throw 'Marketplace must be a regular single-link file.'
        }
        $jsonText=[System.IO.File]::ReadAllText($PluginMarketplace)
        $null=$jsonText | ConvertFrom-Json
        Write-Host "  OK  Marketplace JSON 可解析"
        foreach ($m in [regex]::Matches($jsonText, '(\.\.?[/\\][^"'']+|[A-Za-z]:[/\\][^"'']+)')) {
            $ref=$m.Value; $resolved=if ([IO.Path]::IsPathRooted($ref)){$ref}else{Join-Path $CodexHome $ref}
            if (-not (Test-IsUnderDirectory -Path $resolved -Directory $PluginRoot)) { $PackageWarnings=$true; Write-Host "  警告：Marketplace 引用疑似越界：$ref" -ForegroundColor Yellow }
        }
    } catch { $PackageWarnings=$true; Write-Host "  警告：Marketplace JSON 非安全普通文件、无法读取或格式错误" -ForegroundColor Yellow }
}
# A path warning is not authorization to enumerate the linked target.
if ($PluginRootState -eq 'DIRECTORY' -and (Test-IsUnderDirectory -Path $PluginRoot -Directory $Root)) {
    foreach ($dir in Get-ChildItem -LiteralPath $PluginRoot -Directory -Force -ErrorAction Stop) {
        $manifest=Join-Path $dir.FullName '.codex-plugin\plugin.json'
        if (-not (Test-IsUnderDirectory -Path $manifest -Directory $Root)) {
            $PackageWarnings=$true
            Write-Host "  警告：插件目录或清单路径不安全：$($dir.FullName)" -ForegroundColor Yellow
            continue
        }
        if (Test-Path -LiteralPath $manifest -PathType Leaf) { Write-Host "  OK  插件清单：$manifest" } else { Write-Host "  提示：缺少插件清单：$($dir.FullName)" -ForegroundColor DarkGray }
    }
}

function Get-RegistryValue { param([string]$Path,[string]$Name)
    try { $item=Get-ItemProperty -LiteralPath $Path -ErrorAction Stop; $prop=$item.PSObject.Properties[$Name]; if($null-ne $prop -and -not [string]::IsNullOrWhiteSpace([string]$prop.Value)){return [string]$prop.Value} } catch {
        if ($_.CategoryInfo.Category -ne [System.Management.Automation.ErrorCategory]::ObjectNotFound) { throw }
    }
    return ''
}
function Get-ActualKnownFolder { param([string]$EnvName,[string]$ShellName,[string]$SpecialFolder)
    $value=Get-RegistryValue 'HKCU:\Volatile Environment' $EnvName
    if([string]::IsNullOrWhiteSpace($value)-and $ShellName){$value=Get-RegistryValue 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders' $ShellName}
    if([string]::IsNullOrWhiteSpace($value)-and $SpecialFolder){$value=[Environment]::GetFolderPath($SpecialFolder)}
    return $value
}

$FoundHostResidue=$false
if ($ScanHostResidue) {
    Write-Host ""
    Write-Host "宿主只读残留检查（已获本次授权；仅检查预设路径是否存在）：" -ForegroundColor Green
    Write-Output 'HOST_RESIDUE_SCOPE=KNOWN_PATHS_ONLY'
    $ActualUserProfile=Get-ActualKnownFolder 'USERPROFILE' '' 'UserProfile'
    $ActualAppData=Get-ActualKnownFolder 'APPDATA' 'AppData' 'ApplicationData'
    $ActualLocalAppData=Get-ActualKnownFolder 'LOCALAPPDATA' 'Local AppData' 'LocalApplicationData'
    if (@($ActualUserProfile,$ActualAppData,$ActualLocalAppData | Where-Object { [string]::IsNullOrWhiteSpace($_) }).Count -gt 0) {
        throw 'Host residue enumeration incomplete: known folder unavailable.'
    }
    $targets=New-Object System.Collections.Generic.List[string]
    foreach($pair in @(@($ActualUserProfile,'.codex'),@($ActualUserProfile,'.openai'),@($ActualUserProfile,'.agents\plugins'),@($ActualUserProfile,'plugins'),@($ActualAppData,'OpenAI'),@($ActualLocalAppData,'OpenAI'),@($ActualLocalAppData,'Programs\OpenAI\Codex'))){
        if(-not [string]::IsNullOrWhiteSpace([string]$pair[0])){$t=Join-Path $pair[0] $pair[1]; if(-not (Test-IsUnderDirectory -Path $t -Directory $Root)){$targets.Add($t)|Out-Null}}
    }
    foreach($p in $targets|Select-Object -Unique){if(Test-Path -LiteralPath $p -ErrorAction Stop){$FoundHostResidue=$true;Write-Host "  发现包外残留：$p" -ForegroundColor Yellow}else{Write-Host "  未发现：$p"}}
    $RootDrive=[IO.Path]::GetPathRoot($Root); $driveCache=Join-Path $RootDrive 'Microsoft\Windows\PowerShell\StartupProfileData-NonInteractive'
    if(-not (Test-IsUnderDirectory -Path $driveCache -Directory $Root) -and (Test-Path -LiteralPath $driveCache -ErrorAction Stop)){$FoundHostResidue=$true;Write-Host "  发现盘根 PowerShell 缓存：$driveCache" -ForegroundColor Yellow}
} else {
    Write-Host ""
    Write-Host "宿主残留检查：未执行。" -ForegroundColor DarkGray
    Write-Output 'HOST_RESIDUE_SCOPE=NOT_SCANNED'
    Write-Host "  原因：读取真实用户目录/注册表属于包外只读操作，尚未取得本次授权。" -ForegroundColor DarkGray
    Write-Host "  需要时运行：检查隔离.bat（会询问）或 检查隔离.ps1 -ScanHostResidue" -ForegroundColor DarkGray
}

Write-Host ""
if ($FoundHostResidue) { Write-Host "已发现宿主残留；本脚本只报告，不删除包外内容。" -ForegroundColor Yellow }
elseif ($ScanHostResidue -and $PackageWarnings) { Write-Host "宿主常见残留未发现；包内仍有警告。" -ForegroundColor Yellow }
elseif ($ScanHostResidue) { Write-Host "宿主常见残留未发现。" -ForegroundColor Green }
elseif ($PackageWarnings) { Write-Host "包内检查完成，但有警告；宿主未扫描。" -ForegroundColor Yellow }
else { Write-Host "包内固定路径快照未发现警告；宿主未扫描。" -ForegroundColor Green }
Write-Host "这个快照不还原初始化前状态，不追踪进程写入，也不能判断已有残留由谁产生。零命中不等于无包外写入。" -ForegroundColor Yellow
Write-Host "仅在干净 Windows 测试环境用前后对照和进程文件访问记录验证实际写入。本脚本不扫描整台电脑、不清除宿主资料。"
Write-Host "注意：Windows 事件日志、杀毒记录、DNS/系统网络缓存等不属于应用目录，便携脚本无法完全阻止。"
if ($Pause) { pause }
