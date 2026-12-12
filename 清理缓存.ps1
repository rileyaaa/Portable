# ============================================================
# [codex-clean-cache] Codex Portable - 缓存 / 运行残留清理脚本
# 默认只清可重建缓存；额外状态必须明确传入 Clean 开关。
# 参数：-CleanSkills -CleanWork -CleanPlugins -CleanAll -Preserve* -WhatIf -Yes
# ============================================================
param(
    [switch]$WhatIf,
    [switch]$Yes,
    [switch]$PreserveSkills,
    [switch]$PreserveWork,
    [switch]$PreservePlugins,
    [switch]$CleanSkills,
    [switch]$CleanWork,
    [switch]$CleanPlugins,
    [switch]$CleanAll,
    [switch]$InteractiveMode
)
$ErrorActionPreference = 'Stop'
# Cleanup needs no persistent module-analysis cache; the BAT sets NUL before WinPS starts.
$env:PSModuleAnalysisCachePath = 'NUL'
$Root = $PSScriptRoot
# Reject a linked package ancestor before checking markers or opening either lock.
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
        throw '缓存清理入口及其祖先目录不能是 hardlink/reparse/link。'
    }
}

foreach ($g in @('codex.exe', 'run-codex.ps1', 'env.ps1')) {
    if (-not (Test-Path -LiteralPath (Join-Path $Root $g))) {
        Write-Host "[安全终止] 当前目录不像 Codex 便携包（缺少 $g），未删除任何文件。" -ForegroundColor Red
        exit 1
    }
}

function Resolve-FullPath([string]$Path) {
    return [IO.Path]::GetFullPath($Path).TrimEnd([IO.Path]::DirectorySeparatorChar)
}
function Test-IsUnderDirectory {
    param([string]$Path, [string]$Directory, [switch]$FailOnInspectionError)
    try {
        if ([string]::IsNullOrWhiteSpace($Path) -or [string]::IsNullOrWhiteSpace($Directory)) { return $false }
        $fullPath = Resolve-FullPath $Path
        $baseDir = Resolve-FullPath $Directory
        $sep = [IO.Path]::DirectorySeparatorChar
        $prefix = $baseDir + $sep
        if (-not $fullPath.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase) -or
            $fullPath.Length -le $prefix.Length) { return $false }
        $baseAttributes = [IO.File]::GetAttributes($baseDir)
        if (($baseAttributes -band [IO.FileAttributes]::Directory) -eq 0 -or
            ($baseAttributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { return $false }
        $current = $baseDir
        foreach ($segment in $fullPath.Substring($prefix.Length).Split($sep)) {
            if ([string]::IsNullOrWhiteSpace($segment)) { return $false }
            $current = Join-Path $current $segment
            try {
                if (([IO.File]::GetAttributes($current) -band [IO.FileAttributes]::ReparsePoint) -ne 0) { return $false }
            } catch [IO.FileNotFoundException] {
                # A missing candidate need not exist to be classified as lexical/package-local.
                return $true
            } catch [IO.DirectoryNotFoundException] {
                return $true
            }
        }
        return $true
    } catch {
        if ($FailOnInspectionError) { throw }
        return $false
    }
}
function Assert-PackagePath([string]$Path) {
    if (-not (Test-IsUnderDirectory -Path $Path -Directory $Root)) { throw "拒绝包外或包根路径：$Path" }
}

# 与启动器/账号检查共用包根独占文件锁：运行中的便携包不允许同时清缓存。
$CleanupPackageFileLock = $null
$CleanupBrowserFileLock = $null
$CleanupGoogleLock = $null
$CleanupPackageLockPath = Join-Path $Root '.codex-portable.instance.lock'
Assert-PackagePath $CleanupPackageLockPath
if (Test-Path -LiteralPath $CleanupPackageLockPath -PathType Leaf) {
    $lockItem = Get-Item -LiteralPath $CleanupPackageLockPath -Force -ErrorAction Stop
    $lockLinkTypeProperty = $lockItem.PSObject.Properties['LinkType']
    $lockLinkType = if ($null -ne $lockLinkTypeProperty) { [string]$lockLinkTypeProperty.Value } else { '' }
    if (($lockItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or
        $lockLinkType -eq 'HardLink' -or ([string]$lockItem.Mode).Contains('l')) {
        Write-Host "[安全终止] 包级锁文件是 hardlink/reparse/link；未清理任何文件。" -ForegroundColor Red
        exit 2
    }
}
try {
try {
    $CleanupPackageFileLock = [System.IO.File]::Open(
        $CleanupPackageLockPath,
        [System.IO.FileMode]::OpenOrCreate,
        [System.IO.FileAccess]::ReadWrite,
        [System.IO.FileShare]::None
    )
} catch {
    Write-Host "[安全终止] Codex 便携包正在运行，或无法安全创建包级锁文件；未清理任何文件。" -ForegroundColor Red
    exit 2
}
# Only maintenance holds both locks. Launchers never acquire each other's lock.
try {
    $googleLockPath = Join-Path $Root '.antigravity.instance.lock'
    Assert-PackagePath $googleLockPath
    if (Test-Path -LiteralPath $googleLockPath) {
        $item = Get-Item -LiteralPath $googleLockPath -Force -ErrorAction Stop
        if ($item.PSIsContainer -or $item.LinkType -or ([string]$item.Mode).Contains('l')) { throw 'Unsafe lock' }
    }
    $CleanupGoogleLock = [IO.File]::Open($googleLockPath, 'OpenOrCreate', 'ReadWrite', 'None')
} catch {
    Write-Host 'Antigravity 正在运行或状态锁不可用，未清理任何文件。' -ForegroundColor Red
    exit 2
}
# A browser task may run independently of Codex. Hold its own lock for the whole
# preview/cleanup operation so persistent profiles cannot be deleted during use.
try {
    $CleanupBrowserFileLock = & {
        param([string]$PackageRoot)
        $helper = Join-Path $PackageRoot 'tool\automation\portable-automation.ps1'
        # Inspect the complete helper ancestry before loading any project code.
        $ancestors = New-Object System.Collections.Stack
        $cursor = [IO.Path]::GetFullPath($helper)
        while ($cursor) {
            $ancestors.Push($cursor)
            $parent = Split-Path -Parent $cursor
            if ($parent -eq $cursor) { break }
            $cursor = $parent
        }
        while ($ancestors.Count -gt 0) {
            $item = Get-Item -LiteralPath $ancestors.Pop() -Force -ErrorAction Stop
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
                ($item.PSObject.Properties['LinkType'] -and $item.LinkType) -or
                (-not $item.PSIsContainer -and ([string]$item.Mode).Contains('l'))) {
                throw 'Browser cleanup helper path must not contain links.'
            }
        }
        if ($item.PSIsContainer) { throw 'Browser cleanup helper must be an ordinary file.' }
        # The child scope keeps helper StrictMode and functions out of this script.
        . $helper
        Open-AutomationBrowserLock -Root $PackageRoot
    } $Root
} catch {
    Write-Host '[安全终止] 浏览器正在运行，或浏览器状态锁/清理助手不安全；未清理任何文件。' -ForegroundColor Red
    exit 2
}
function Read-YesNo([string]$Prompt, [string]$Default = 'N') {
    while ($true) {
        $ans = ([string](Read-Host "$Prompt [Y/N，默认 $Default]")).Trim()
        if ([string]::IsNullOrWhiteSpace($ans)) { $ans = $Default }
        switch -Regex ($ans) {
            '^(y|yes|是)$' { return $true }
            '^(n|no|否)$' { return $false }
            default { Write-Host "输入无效，请输入 Y 或 N。" -ForegroundColor Yellow }
        }
    }
}

# 默认和交互双击都只选可重建缓存，不把普通确认变成状态重置。
# Preserve 开关仍能缩小同一范围的显式 Clean 请求。
$FullReset = [bool]$CleanAll
$PreserveSkills = [bool]$PreserveSkills -or -not ($FullReset -or $CleanSkills)
$PreserveWork = [bool]$PreserveWork -or -not ($FullReset -or $CleanWork)
$PreservePlugins = [bool]$PreservePlugins -or -not ($FullReset -or $CleanPlugins)

$PortableHome = Join-Path $Root 'home-runtime'
$PortableAppData = Join-Path $Root 'appdata'
$PortableLocalAppData = Join-Path $Root 'localappdata'
$PortableProgramData = Join-Path $Root 'programdata'
$PortableTmp = Join-Path $Root 'tmp'
$PortableCache = Join-Path $Root 'cache'
$env:CODEX_HOME = Join-Path $Root 'home'
$env:CODEX_SQLITE_HOME = Join-Path $Root 'sqlite'
# Keep the BAT's isolated startup profile/temp paths throughout this process.
# No external runtime is launched here. Rebinding the live WinPS process to
# business directories before confirmation can recreate them during planning.
# A direct invocation in an already-running shell does not launch a new host.
$env:XDG_CACHE_HOME = $PortableCache; $env:XDG_CONFIG_HOME = $PortableAppData
$env:XDG_DATA_HOME = $PortableLocalAppData; $env:XDG_STATE_HOME = Join-Path $PortableLocalAppData 'state'
$env:PIP_CACHE_DIR = Join-Path $PortableCache 'pip'; $env:PYTHONUSERBASE = Join-Path $PortableCache 'python-userbase'
$env:PYTHONPYCACHEPREFIX = Join-Path $PortableCache 'pycache'; $env:NPM_CONFIG_CACHE = Join-Path $PortableCache 'npm'
$env:NPM_CONFIG_PREFIX = Join-Path $PortableCache 'npm-prefix'; $env:NPM_CONFIG_GLOBALCONFIG = Join-Path $PortableCache 'npm\global.npmrc'
$env:NPM_CONFIG_USERCONFIG = Join-Path $PortableHome '.npmrc'
$env:CODEX_INSTALL_DIR = $Root; $env:POWERSHELL_TELEMETRY_OPTOUT = '1'
$env:ANDROID_HOME = Join-Path $Root 'tool\android\sdk'
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
$env:ANDROID_USER_HOME = Join-Path $Root 'home-runtime\.android'
$env:ANDROID_SDK_HOME = Join-Path $Root 'home-runtime'
$env:JAVA_HOME = Join-Path $Root 'tool\android\jdk'
$env:ADB_VENDOR_KEYS = Join-Path $Root 'home-runtime\.android\adbkey'
$env:APKTOOL_FRAMEWORK_DIR = Join-Path $PortableCache 'android\apktool-framework'
$env:FRIDA_CACHE_DIR = Join-Path $PortableCache 'android\frida'
$env:MITMPROXY_HOME = Join-Path $PortableCache 'android\mitmproxy'
$env:APPIUM_HOME = Join-Path $PortableCache 'android\appium'
$env:APK_LAB_CACHE_DIR = Join-Path $PortableCache 'android\apk-lab'
$env:APK_LAB_TMP_DIR = Join-Path $Root 'tmp\android'
$env:APK_LAB_JOBS_DIR = Join-Path $Root 'work\apk-jobs'

# 预览和取消不创建运行目录；只在确认执行后重建必要的安全骨架。
$PluginKeep = Join-Path $Root 'home\plugins\.keep'
function Restore-CleanupSkeleton {
    foreach ($dir in @('home','home\plugins')) {
        $dirPath = Join-Path $Root $dir
        Assert-PackagePath $dirPath
        New-Item -ItemType Directory -Force -Path $dirPath | Out-Null
    }
    Assert-PackagePath $PluginKeep
    if (-not (Test-Path -LiteralPath $PluginKeep)) { New-Item -ItemType File -Path $PluginKeep | Out-Null }
}

$Protected = New-Object System.Collections.Generic.List[object]
# Authorization rules are persistent policy, not cache, even under -CleanAll.
[void]$Protected.Add([pscustomobject]@{Name='Rules'; Path=(Join-Path $Root 'home\rules')})
if ($PreserveSkills) { $Protected.Add([pscustomobject]@{Name='Skills'; Path=(Join-Path $Root 'home\skills')}) | Out-Null }
if ($PreserveWork) { $Protected.Add([pscustomobject]@{Name='work'; Path=(Join-Path $Root 'work')}) | Out-Null }
if ($PreservePlugins) {
    $Protected.Add([pscustomobject]@{Name='Plugins'; Path=(Join-Path $Root 'home\plugins')}) | Out-Null
    $Protected.Add([pscustomobject]@{Name='Plugins Marketplace'; Path=(Join-Path $Root 'home\.agents\plugins')}) | Out-Null
}
function Test-IsProtectedPath([string]$Path) {
    # Failed transactions retain these paths for recovery, not cache disposal.
    $full = Resolve-FullPath $Path
    $baseRoot = Resolve-FullPath $Root
    if ($full.StartsWith($baseRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
        $relative = $full.Substring($baseRoot.Length + 1)
        if ($relative -match '^tmp\\codex-official-update-[0-9a-f]{32}(\\|$)' -or
            $relative -match '^home\\[^\\]+\.bak-[0-9a-f]{32}$') { return $true }
    }
    foreach ($entry in $Protected) {
        $full = Resolve-FullPath $Path; $base = Resolve-FullPath $entry.Path
        if ($full.Equals($base, [System.StringComparison]::OrdinalIgnoreCase) -or $full.StartsWith($base + '\', [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}
$PersistentHomeFilePaths = @(
    'auth.json','auth-account-json.json','auth-browser.json','auth-transition.block','logout-browser.block','logout-account_json.block','installation_id','mode','portable-extensions.toml','cap_sid'
) | ForEach-Object { Resolve-FullPath (Join-Path $Root ('home\' + $_)) }
# Persistent files must be visible to both the planner and the recursive
# deletion guard. Do not execute env.ps1 or env.local.ps1 while cleaning.
foreach ($relative in @('home-runtime\.npmrc','cache\npm\global.npmrc','home\portable-extensions.legacy.toml')) {
    [void]$Protected.Add([pscustomobject]@{Name='Persistent configuration'; Path=(Join-Path $Root $relative)})
}
foreach ($path in $PersistentHomeFilePaths) {
    [void]$Protected.Add([pscustomobject]@{Name='Persistent home state'; Path=$path})
}
$instructionHome = Join-Path $Root 'home'
if (Test-Path -LiteralPath $instructionHome -PathType Container -ErrorAction Stop) {
    Assert-PackagePath $instructionHome
    foreach ($md in @(Get-ChildItem -LiteralPath $instructionHome -Filter '*.md' -File -Force -ErrorAction Stop)) {
        Assert-PackagePath $md.FullName
        [void]$Protected.Add([pscustomobject]@{Name='Persistent instructions'; Path=$md.FullName})
    }
}
foreach ($name in @('env.ps1','env.local.ps1')) {
    $configSource = Join-Path $Root $name
    if (-not (Test-Path -LiteralPath $configSource -ErrorAction Stop)) { continue }
    Assert-PackagePath $configSource
    $sourceItem = Get-Item -LiteralPath $configSource -Force -ErrorAction Stop
    if ($sourceItem.PSIsContainer -or ($sourceItem.PSObject.Properties['LinkType'] -and $sourceItem.LinkType) -or ([string]$sourceItem.Mode).Contains('l')) {
        throw 'Cannot safely inspect instruction references; no cleanup performed.'
    }
    foreach ($line in ([IO.File]::ReadAllLines($configSource,(New-Object Text.UTF8Encoding($false,$true))))) {
        if ($line -notmatch '^\s*\$env:CODEX_MODEL_INSTRUCTIONS_FILE\s*=') { continue }
        if ($line -match '^\s*\$env:CODEX_MODEL_INSTRUCTIONS_FILE\s*=\s*"([^"]*)"\s*(?:#.*)?$') { $reference = $Matches[1] }
        elseif ($line -match '^\s*\$env:CODEX_MODEL_INSTRUCTIONS_FILE\s*=\s*''((?:''''|[^''])*)''\s*(?:#.*)?$') { $reference = $Matches[1].Replace("''", "'") }
        elseif ($name -eq 'env.ps1' -and $line -match '^\s*\$env:CODEX_MODEL_INSTRUCTIONS_FILE\s*=\s*Find-CodexPortableModelInstructions -Model \$env:CODEX_MODEL\s*$') { continue }
        else { throw 'Unsupported model instruction reference; no cleanup performed.' }
        $reference = $reference.Trim()
        if (-not $reference) { continue }
        if (-not [IO.Path]::IsPathRooted($reference)) { $reference = Join-Path $instructionHome $reference }
        $reference = Resolve-FullPath $reference
        Assert-PackagePath $reference
        if ($reference -ieq (Join-Path $instructionHome 'config.toml')) { throw 'Instruction file conflicts with generated configuration; no cleanup performed.' }
        if (Test-Path -LiteralPath $reference -ErrorAction Stop) {
            $item = Get-Item -LiteralPath $reference -Force -ErrorAction Stop
            if ($item.PSIsContainer -or ($item.PSObject.Properties['LinkType'] -and $item.LinkType) -or ([string]$item.Mode).Contains('l')) { throw 'Unsafe instruction reference; no cleanup performed.' }
        }
        [void]$Protected.Add([pscustomobject]@{Name='Referenced instructions'; Path=$reference})
    }
}
# `.keep` is a package skeleton marker only at known package-owned locations. Do not
# preserve an arbitrary user/project file merely because its basename is `.keep`.
$ExpectedKeepFilePaths = @(
    'appdata\.keep',
    'cache\.keep','cache\aws\.keep','cache\azure\.keep','cache\cargo\.keep','cache\composer\.keep',
    'cache\docker\.keep','cache\dotnet\.keep','cache\gradle\.keep','cache\maven\.keep',
    'cache\npm\.keep','cache\nuget\.keep','cache\pip\.keep','cache\pnpm\.keep','cache\pycache\.keep',
    'cache\ruby\.keep','cache\rustup\.keep','cache\yarn\.keep',
    'home-runtime\.keep','home\.keep','home\.sandbox\.keep','home\plugins\.keep',
    'localappdata\.keep','logs\.keep','programdata\.keep','sqlite\.keep','tmp\.keep','work\.keep'
) | ForEach-Object { Resolve-FullPath (Join-Path $Root $_) }
function Test-ContainsProtectedPath([string]$Path) {
    $full = Resolve-FullPath $Path
    foreach ($entry in $Protected) {
        $base = Resolve-FullPath $entry.Path
        if ($base.StartsWith($full + '\', [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}
function Get-RemovableItems([string]$dir) {
    $out = New-Object System.Collections.Generic.List[object]
    foreach ($child in (Get-ChildItem -LiteralPath $dir -Force -ErrorAction Stop)) {
        if (Test-IsProtectedPath $child.FullName) { continue }
        if (-not (Test-IsUnderDirectory -Path $child.FullName -Directory $Root -FailOnInspectionError)) { continue }
        if (-not $child.PSIsContainer) {
            $childFullPath = Resolve-FullPath $child.FullName
            $homeRootForState = Resolve-FullPath (Join-Path $Root 'home')
            $isPersistentHomeFile = $childFullPath -in $PersistentHomeFilePaths
            $isExpectedKeep = $childFullPath -in $ExpectedKeepFilePaths
            $isInvalidAuthBackup = ((Resolve-FullPath ([System.IO.Path]::GetDirectoryName($child.FullName))) -eq $homeRootForState) -and
                                   ($child.Name -like 'auth*.json.invalid-*')
            if (-not $isPersistentHomeFile -and -not $isExpectedKeep -and -not $isInvalidAuthBackup) { $out.Add($child) }
        } else {
            if (($child.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
            $expectedKeepPath = Resolve-FullPath (Join-Path $child.FullName '.keep')
            $hasKeep = ($expectedKeepPath -in $ExpectedKeepFilePaths) -and (Test-Path -LiteralPath $expectedKeepPath -PathType Leaf -ErrorAction Stop)
            $mustRecurseSafely = $hasKeep -or (Test-ContainsProtectedPath $child.FullName) -or (Test-ContainsReparsePoint $child.FullName)
            if ($mustRecurseSafely) { foreach ($sub in (Get-RemovableItems $child.FullName)) { $out.Add($sub) } }
            else { $out.Add($child) }
        }
    }
    return $out
}
function Test-ContainsReparsePoint([string]$Path) {
    Assert-PackagePath $Path
    try {
        $rootItem = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
        if (($rootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return $true }
        if (-not $rootItem.PSIsContainer) { return $false }

        # 不使用 Get-ChildItem -Recurse：手工遍历并在重解析点处立即停止，
        # 避免枚举器本身跟随 junction/symlink 进入包外。
        $pending = New-Object 'System.Collections.Generic.Stack[string]'
        $pending.Push($rootItem.FullName)
        while ($pending.Count -gt 0) {
            $dir = $pending.Pop()
            foreach ($entry in (Get-ChildItem -LiteralPath $dir -Force -ErrorAction Stop)) {
                if (($entry.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return $true }
                if ($entry.PSIsContainer) { $pending.Push($entry.FullName) }
            }
        }
        return $false
    } catch {
        # An incomplete scan is a plan failure, not an empty or protected tree.
        throw
    }
}

function Get-SafeTreeSnapshot([string]$Path) {
    Assert-PackagePath $Path
    $directories = New-Object 'System.Collections.Generic.List[object]'
    $files = New-Object 'System.Collections.Generic.List[object]'
    $pending = New-Object 'System.Collections.Generic.Stack[string]'
    try {
        $rootItem = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
        if (($rootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            return [pscustomobject]@{ Safe=$false; Reason='root-reparse'; Directories=@(); Files=@() }
        }
        if (-not $rootItem.PSIsContainer) {
            return [pscustomobject]@{ Safe=$true; Reason=''; Directories=@(); Files=@($rootItem) }
        }
        $pending.Push($rootItem.FullName)
        while ($pending.Count -gt 0) {
            $dir = $pending.Pop()
            $dirItem = Get-Item -LiteralPath $dir -Force -ErrorAction Stop
            if (($dirItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                return [pscustomobject]@{ Safe=$false; Reason=('reparse:' + $dir); Directories=$directories.ToArray(); Files=$files.ToArray() }
            }
            if (Test-IsProtectedPath $dir) {
                return [pscustomobject]@{ Safe=$false; Reason=('protected:' + $dir); Directories=$directories.ToArray(); Files=$files.ToArray() }
            }
            [void]$directories.Add($dirItem)
            foreach ($entry in @(Get-ChildItem -LiteralPath $dir -Force -ErrorAction Stop)) {
                if (-not (Test-IsUnderDirectory -Path $entry.FullName -Directory $Root -FailOnInspectionError)) {
                    return [pscustomobject]@{ Safe=$false; Reason=('outside:' + $entry.FullName); Directories=$directories.ToArray(); Files=$files.ToArray() }
                }
                if (($entry.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                    return [pscustomobject]@{ Safe=$false; Reason=('reparse:' + $entry.FullName); Directories=$directories.ToArray(); Files=$files.ToArray() }
                }
                if (Test-IsProtectedPath $entry.FullName) {
                    return [pscustomobject]@{ Safe=$false; Reason=('protected:' + $entry.FullName); Directories=$directories.ToArray(); Files=$files.ToArray() }
                }
                if ($entry.PSIsContainer) { $pending.Push($entry.FullName) } else { [void]$files.Add($entry) }
            }
        }
        return [pscustomobject]@{ Safe=$true; Reason=''; Directories=$directories.ToArray(); Files=$files.ToArray() }
    } catch {
        return [pscustomobject]@{ Safe=$false; Reason=('enumeration:' + $_.Exception.Message); Directories=$directories.ToArray(); Files=$files.ToArray() }
    }
}
function Get-ItemSize($item) {
    if (-not $item.PSIsContainer) { return [long]$item.Length }
    $snapshot = Get-SafeTreeSnapshot $item.FullName
    if (-not $snapshot.Safe) {
        if ($snapshot.Reason -like 'enumeration:*') { throw 'Unable to enumerate planned directory.' }
        return 0L
    }
    [long]$sum = 0L
    foreach ($file in @($snapshot.Files)) { $sum += [long]$file.Length }
    return $sum
}
function Save-UnmigratedExtensionConfig {
    $config = Join-Path $Root 'home\config.toml'
    $store = Join-Path $Root 'home\portable-extensions.toml'
    $legacy = Join-Path $Root 'home\portable-extensions.legacy.toml'
    foreach ($path in @($config,$store,$legacy)) { Assert-PackagePath $path }
    # An existing sidecar is authoritative, including an empty store. An
    # existing legacy recovery is never overwritten by a later bootstrap.
    foreach ($path in @($store,$legacy)) {
        if (Test-Path -LiteralPath $path -ErrorAction Stop) {
            $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop
            if ($item.PSIsContainer -or ($item.PSObject.Properties['LinkType'] -and $item.LinkType) -or ([string]$item.Mode).Contains('l')) { throw 'Unsafe extension migration state; no cleanup performed.' }
            return
        }
    }
    if (-not (Test-Path -LiteralPath $config -ErrorAction Stop)) { return }
    $source = Get-Item -LiteralPath $config -Force -ErrorAction Stop
    if ($source.PSIsContainer -or ($source.PSObject.Properties['LinkType'] -and $source.LinkType) -or ([string]$source.Mode).Contains('l')) { throw 'Unsafe legacy extension source; no cleanup performed.' }
    $stage = Join-Path (Split-Path -Parent $legacy) ('.extension-recovery-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    Assert-PackagePath $stage
    $owned = $false
    try {
        $inputStream = [IO.File]::Open($config,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        try {
            $outputStream = [IO.File]::Open($stage,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
            $owned = $true
            try { $inputStream.CopyTo($outputStream); $outputStream.Flush($true) }
            finally { $outputStream.Dispose() }
        } finally { $inputStream.Dispose() }
        Assert-PackagePath $legacy
        [IO.File]::Move($stage,$legacy)
        $owned = $false
    } finally {
        if ($owned) { [IO.File]::Delete($stage) }
    }
}

function Write-SafeBootstrapConfig {
    $configPath = Join-Path $Root 'home\config.toml'
    Assert-PackagePath $configPath
    if (Test-Path -LiteralPath $configPath -PathType Leaf) {
        $existing = Get-Item -LiteralPath $configPath -Force -ErrorAction Stop
        $linkTypeProperty = $existing.PSObject.Properties['LinkType']
        $linkType = if ($null -ne $linkTypeProperty) { [string]$linkTypeProperty.Value } else { '' }
        if (($existing.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or
            $linkType -eq 'HardLink' -or ([string]$existing.Mode).Contains('l')) {
            throw '拒绝覆盖 hardlink/reparse/link 的 home\config.toml。'
        }
    } elseif (Test-Path -LiteralPath $configPath) {
        throw 'home\config.toml 存在但不是普通文件。'
    }

    $bootstrap = @"
# Bootstrap-only safe fallback. run-codex.ps1 replaces this file on every supported launch.
# Do not put secrets, machine-specific absolute paths, or trusted-project state here.

check_for_update_on_startup = false
cli_auth_credentials_store = "file"
mcp_oauth_credentials_store = "file"
sandbox_mode = "read-only"
approval_policy = "on-request"

[history]
persistence = "none"

[windows]
sandbox = "unelevated"
"@
    $tmp = Join-Path (Split-Path -Parent $configPath) ('.config.toml.bootstrap-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    $replaceBackup = Join-Path (Split-Path -Parent $configPath) ('.config.toml.bootstrap-backup-' + [Guid]::NewGuid().ToString('N') + '.bak')
    Assert-PackagePath $tmp
    Assert-PackagePath $replaceBackup
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $bytes = $utf8NoBom.GetBytes($bootstrap)
    $stream = $null; $temporaryOwned = $false
    try {
        $stream = New-Object System.IO.FileStream($tmp, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        $temporaryOwned = $true
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
        $stream.Dispose(); $stream = $null
        if (Test-Path -LiteralPath $configPath -PathType Leaf) {
            if (Test-Path -LiteralPath $replaceBackup) { throw 'bootstrap config replace-backup collision' }
            [System.IO.File]::Replace($tmp, $configPath, $replaceBackup, $true)
            $temporaryOwned = $false
            $backupItem = Get-Item -LiteralPath $replaceBackup -Force -ErrorAction Stop
            $backupLinkProperty = $backupItem.PSObject.Properties['LinkType']
            $backupLinkType = if ($null -ne $backupLinkProperty) { [string]$backupLinkProperty.Value } else { '' }
            if ($backupItem.PSIsContainer -or ($backupItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or
                $backupLinkType -eq 'HardLink' -or ([string]$backupItem.Mode).Contains('l')) {
                throw 'bootstrap config replace backup is not a safe regular file'
            }
            Remove-Item -LiteralPath $replaceBackup -Force -ErrorAction Stop
        } else {
            [System.IO.File]::Move($tmp, $configPath)
            $temporaryOwned = $false
        }
    } finally {
        if ($null -ne $stream) { try { $stream.Dispose() } catch {} }
        if ($temporaryOwned) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    }
}

function Remove-PortableItem($item) {
    $path = $item.FullName
    if (Test-IsProtectedPath $path) { Write-Host "[跳过] 保护区：$path" -ForegroundColor DarkGray; return $false }
    if (-not (Test-IsUnderDirectory -Path $path -Directory $Root)) { Write-Host "[跳过] 拒绝清理包外路径：$path" -ForegroundColor Yellow; return $false }
    if (-not $item.PSIsContainer) {
        # 包根文件不属于运行期缓存，不能根据文件名推断归属。
        if ((Resolve-FullPath ([System.IO.Path]::GetDirectoryName($path))) -eq (Resolve-FullPath $Root)) { return $false }
        Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        return (-not (Test-Path -LiteralPath $path))
    }

    $snapshot = Get-SafeTreeSnapshot $path
    if (-not $snapshot.Safe) {
        Write-Host "[跳过] 目录树无法安全验证，拒绝清理：$path [$($snapshot.Reason)]" -ForegroundColor Yellow
        return $false
    }
    foreach ($file in @($snapshot.Files)) { Remove-Item -LiteralPath $file.FullName -Force -ErrorAction Stop }
    foreach ($dir in @($snapshot.Directories | Sort-Object { $_.FullName.Length } -Descending)) {
        Remove-Item -LiteralPath $dir.FullName -Force -ErrorAction Stop
    }
    return (-not (Test-Path -LiteralPath $path))
}

# Scope names and file shapes are based on this package's pip CacheControl,
# npm cacache v5/v2 and 3.14 bytecode prefix. Unknown contents are not cache.
function Get-PortableCleanupTargets {
    param([bool]$FullReset,[bool]$KeepSkills,[bool]$KeepWork,[bool]$KeepPlugins)
    if ($FullReset) {
        foreach ($relative in @('home','home-runtime','sqlite','appdata','localappdata','programdata','tmp','work','logs','cache','Microsoft')) {
            [pscustomobject]@{Relative=$relative; Kind='legacy-reset'}
        }
        return
    }
    foreach ($target in @(
        @('cache\pycache','pyc'),
        @('cache\pip\http-v2','pip-http'),
        @('cache\npm\_cacache\index-v5','npm-index'),
        @('cache\npm\_cacache\content-v2\sha512','npm-content')
    )) {
        [pscustomobject]@{Relative=$target[0]; Kind=$target[1]}
        [pscustomobject]@{Relative=('antigravity\' + $target[0]); Kind=$target[1]}
    }
    if (-not $KeepSkills) { [pscustomobject]@{Relative='home\skills'; Kind='explicit'} }
    if (-not $KeepWork) { [pscustomobject]@{Relative='work'; Kind='explicit'} }
    if (-not $KeepPlugins) {
        [pscustomobject]@{Relative='home\plugins'; Kind='explicit'}
        [pscustomobject]@{Relative='home\.agents\plugins'; Kind='explicit'}
    }
}

function Test-RebuildableCacheLeaf($Item,[string]$Directory,[string]$Kind) {
    if ($Item.PSIsContainer -or ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
        ($Item.PSObject.Properties['LinkType'] -and $Item.LinkType) -or
        ([string]$Item.Mode).Contains('l') -or
        ($Item.Attributes -band [IO.FileAttributes]::ReadOnly) -ne 0) { return $false }
    if (-not (Test-IsUnderDirectory -Path $Item.FullName -Directory $Directory -FailOnInspectionError)) { return $false }
    if (-not (Test-IsUnderDirectory -Path $Item.FullName -Directory $Root -FailOnInspectionError)) { return $false }
    if (Test-IsProtectedPath $Item.FullName) { return $false }
    $relative = (Resolve-FullPath $Item.FullName).Substring((Resolve-FullPath $Directory).Length + 1).Replace('\','/')
    switch ($Kind) {
        'pyc' { return $Item.Name -cmatch '^.+\.cpython-314(?:\.opt-[12])?\.pyc$' }
        'pip-http' {
            if ($relative -cnotmatch '^([a-f0-9])/([a-f0-9])/([a-f0-9])/([a-f0-9])/([a-f0-9])/([a-f0-9]{56})(?:\.body)?$') { return $false }
            return $Matches[6].StartsWith(($Matches[1]+$Matches[2]+$Matches[3]+$Matches[4]+$Matches[5]),[StringComparison]::Ordinal)
        }
        'npm-index' {
            if ($relative -cnotmatch '^[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{60}$') { return $false }
            return $true
        }
        'npm-content' {
            if ($relative -cnotmatch '^[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{124}$') { return $false }
            return $true
        }
        default { return $false }
    }
}

function Get-RebuildableCacheItems([string]$Directory,[string]$Kind) {
    $snapshot = Get-SafeTreeSnapshot $Directory
    if (-not $snapshot.Safe) {
        if ($snapshot.Reason -like 'enumeration:*') { throw 'Unable to enumerate rebuildable cache.' }
        $reason = switch -Regex ([string]$snapshot.Reason) {
            '\Aprotected:' { '目录含受保护项目'; break }
            '\A(?:root-reparse|reparse|outside)(?::|\z)' { '路径或链接检查未通过'; break }
            default { '无法确认目录安全' }
        }
        Write-Host ("[跳过] 无法安全扫描缓存：{0}（{1}）" -f (Format-CleanupRelativePath $Directory),$reason) -ForegroundColor Yellow
        return
    }
    foreach ($file in @($snapshot.Files)) {
        if (Test-RebuildableCacheLeaf $file $Directory $Kind) { $file }
    }
}

function Get-FrozenExplicitNodes([string]$Directory) {
    foreach ($item in @(Get-RemovableItems $Directory)) {
        if (-not $item.PSIsContainer) { $item; continue }
        $snapshot = Get-SafeTreeSnapshot $item.FullName
        if (-not $snapshot.Safe) { throw 'Cannot freeze this explicit cleanup selection.' }
        $snapshot.Files
        $snapshot.Directories | Sort-Object { $_.FullName.Length } -Descending
    }
}

function Test-PlannableCleanupNode($Item,[string]$Directory,[string]$Kind) {
    if (-not (Test-IsUnderDirectory -Path $Item.FullName -Directory $Root -FailOnInspectionError) -or
        -not (Test-IsUnderDirectory -Path $Item.FullName -Directory $Directory -FailOnInspectionError) -or
        (Test-IsProtectedPath $Item.FullName)) { return $false }
    if ($Kind -ne 'explicit') { return (Test-RebuildableCacheLeaf $Item $Directory $Kind) }
    return (($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) -eq 0 -and
        -not ($Item.PSObject.Properties['LinkType'] -and $Item.LinkType) -and
        -not ([string]$Item.Mode).Contains('l') -and
        ($Item.Attributes -band [IO.FileAttributes]::ReadOnly) -eq 0)
}

function Get-FrozenCleanupEntry($Item,[string]$Directory,[string]$Kind) {
    if (-not (Test-IsUnderDirectory -Path $Item.FullName -Directory $Root -FailOnInspectionError)) { throw 'Unsafe planned path.' }
    $current = Get-Item -LiteralPath $Item.FullName -Force -ErrorAction Stop
    if (-not (Test-PlannableCleanupNode $current $Directory $Kind)) { throw 'Unsafe item in exact cleanup selection.' }
    $size = if ($current.PSIsContainer) { 0L } else { [long]$current.Length }
    $stamp = [long]$current.LastWriteTimeUtc.Ticks
    $sha = if ($current.PSIsContainer) { '' } else { (Get-FileHash -LiteralPath $current.FullName -Algorithm SHA256).Hash }
    $current.Refresh()
    if (-not $current.Exists -or [long]$current.LastWriteTimeUtc.Ticks -ne $stamp -or
        (-not $current.PSIsContainer -and [long]$current.Length -ne $size)) { throw 'Changed during cleanup planning.' }
    [pscustomobject]@{FullName=$current.FullName; IsDirectory=[bool]$current.PSIsContainer;
        PortablePlannedSize=$size; MtimeUtc=$stamp; SHA256=$sha}
}

function Test-FrozenCleanupEntry($Entry,[string]$Directory,[string]$Kind,[switch]$ForRemoval) {
    if (-not (Test-IsUnderDirectory -Path $Entry.FullName -Directory $Root -FailOnInspectionError)) { return $false }
    $current = Get-Item -LiteralPath $Entry.FullName -Force -ErrorAction Stop
    if (-not (Test-PlannableCleanupNode $current $Directory $Kind) -or
        [bool]$current.PSIsContainer -ne $Entry.IsDirectory) { return $false }
    if ($Entry.IsDirectory) {
        # A previously removed listed child can legitimately change directory mtime.
        return ($ForRemoval.IsPresent -or [long]$current.LastWriteTimeUtc.Ticks -eq $Entry.MtimeUtc)
    }
    if ([long]$current.Length -ne $Entry.PortablePlannedSize -or
        [long]$current.LastWriteTimeUtc.Ticks -ne $Entry.MtimeUtc) { return $false }
    if (-not $ForRemoval) { return $true }
    $digest = (Get-FileHash -LiteralPath $current.FullName -Algorithm SHA256).Hash
    $current.Refresh()
    return ($current.Exists -and [long]$current.Length -eq $Entry.PortablePlannedSize -and
        [long]$current.LastWriteTimeUtc.Ticks -eq $Entry.MtimeUtc -and $digest -ceq $Entry.SHA256 -and
        (Test-PlannableCleanupNode $current $Directory $Kind))
}

function Remove-FrozenCleanupEntry($Entry,[string]$Directory,[string]$Kind) {
    if (-not (Test-FrozenCleanupEntry $Entry $Directory $Kind -ForRemoval)) { return $false }
    if ($Entry.IsDirectory) {
        # Never follow or recursively consume children that arrived after the preview.
        [IO.Directory]::Delete($Entry.FullName, $false)
    } else {
        [IO.File]::Delete($Entry.FullName)
    }
    return (-not (Test-Path -LiteralPath $Entry.FullName))
}

function Format-CleanupRelativePath([string]$Path) {
    $relative = (Resolve-FullPath $Path).Substring((Resolve-FullPath $Root).Length + 1)
    # Quote the relative path; no absolute paths, hash values or file contents.
    $quoted = ConvertTo-Json -InputObject $relative -Compress
    return [regex]::Replace($quoted, '[\p{Cc}\p{Cf}]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
}

$targets = @(Get-PortableCleanupTargets -FullReset:$FullReset -KeepSkills:$PreserveSkills -KeepWork:$PreserveWork -KeepPlugins:$PreservePlugins)
Write-Host ""
Write-Host "AI Portable - 缓存 / 运行残留清理" -ForegroundColor Cyan
Write-Host '以下路径均相对于当前便携包。'
Write-Host "本次清理范围："
Write-Host ("  Skills  ：" + $(if ($PreserveSkills) {'保留'} else {'清理'}))
Write-Host ("  work    ：" + $(if ($PreserveWork) {'保留'} else {'清理'}))
Write-Host ("  Plugins ：" + $(if ($PreservePlugins) {'保留'} else {'清理'}))
if ($FullReset) {
    Write-Host '  显式完整重置：清理本地对话、历史、工具资料及浏览器 Cookies / 网站登录；保留受保护认证/规则。' -ForegroundColor Red
} else {
    Write-Host '  仅清已识别的可重建缓存；保留本地对话、认证、配置、浏览器 Cookies / 网站登录和未明确选择的用户资料。'
}
if (-not $PreserveWork) { Write-Host "注意：本次会清理 work 工作区中的项目文件。" -ForegroundColor Red }

$plan=@(); $grand=0L
try {
# 仅枚举已定义的运行期目录；包根的用户工作簿等文件不进入清理计划。
foreach ($target in $targets) {
    $p = Join-Path $Root $target.Relative
    Assert-PackagePath $p
    if (-not (Test-Path -LiteralPath $p -PathType Container -ErrorAction Stop)) { continue }
    if (Test-IsProtectedPath $p) { continue }
    if ($FullReset) {
        $items = @(Get-RemovableItems $p)
        foreach ($it in $items) { $it | Add-Member PortablePlannedSize ([long](Get-ItemSize $it)) -Force }
    } else {
        $nodes = @(if ($target.Kind -eq 'explicit') { Get-FrozenExplicitNodes $p } else { Get-RebuildableCacheItems $p $target.Kind })
        $items = @(foreach ($node in $nodes) { Get-FrozenCleanupEntry $node $p $target.Kind })
    }
    if ($items.Count -eq 0) { continue }
    $size = 0L
    foreach ($it in $items) { $size += [long]$it.PortablePlannedSize }
    $plan += [pscustomobject]@{Dir=$target.Relative;Path=$p;Kind=$target.Kind;Items=$items;Count=$items.Count;Size=$size}
    $grand+=$size
}
} catch {
    Write-Host ("CLEANUP_PLAN_FAILED rows=" + $plan.Count + " (incomplete enumeration; no cleanup performed)") -ForegroundColor Red
    exit 1
}
if ($plan.Count -eq 0) {
    Write-Host "已经很干净，没有可清理的运行期残留。" -ForegroundColor Green
}

Write-Host ""
Write-Host "将清理以下内容：" -ForegroundColor Yellow
foreach ($row in $plan) { Write-Host ("  {0,-18} {1,5} 项  {2,12:N0} 字节" -f $row.Dir,$row.Count,$row.Size) }
Write-Host ("  ---- 合计约 " + [math]::Round($grand / 1MB, 2) + " MB ----") -ForegroundColor Yellow
if ($FullReset) {
    Write-Host '完整重置仅显示上方范围摘要：执行时会按原规则重新检查已选目录，并可能重建配置；不是逐路径清单。' -ForegroundColor Red
} else {
    Write-Host '本次逐路径清单（只会处理这些项目；目录到删除时必须为空）：'
    foreach ($row in $plan) {
        foreach ($entry in $row.Items) {
            $label = if ($entry.IsDirectory) { '空目录' } else { '文件' }
            Write-Host ("  [{0}] {1}" -f $label,(Format-CleanupRelativePath $entry.FullName))
        }
    }
}
if ($WhatIf) { [Console]::WriteLine('CLEANUP_PREVIEW'); Write-Host "[预览模式] 未删除任何文件。" -ForegroundColor Cyan; if ($null -ne $CleanupPackageFileLock) { $CleanupPackageFileLock.Dispose(); $CleanupPackageFileLock = $null }; exit 0 }
if (-not $Yes) { if (-not (Read-YesNo "确认执行清理？" 'N')) { [Console]::WriteLine(); [Console]::WriteLine('CLEANUP_CANCELLED'); Write-Host "已取消，未删除任何文件。" -ForegroundColor Cyan; if ($null -ne $CleanupPackageFileLock) { $CleanupPackageFileLock.Dispose(); $CleanupPackageFileLock = $null }; exit 0 } }
# Preserve the exact legacy bytes before the first destructive operation.
# The next launcher parses them strictly and commits the sidecar before removal.
if ($FullReset) {
    try { Save-UnmigratedExtensionConfig }
    catch { Write-Host 'CLEANUP_LEGACY_PRESERVATION_FAILED; no cleanup performed.' -ForegroundColor Red; exit 1 }
}
if (-not $FullReset) {
    try {
        foreach ($row in $plan) {
            foreach ($entry in $row.Items) {
                if (-not (Test-FrozenCleanupEntry $entry $row.Path $row.Kind)) { throw 'Cleanup snapshot changed.' }
            }
        }
    } catch {
        Write-Host 'CLEANUP_SNAPSHOT_CHANGED：计划已变化，未删除任何文件；请重新预览。' -ForegroundColor Yellow
        exit 1
    }
}

$freed=0L; $errs=0
# A locked/unremovable child can make directory removal throw after earlier
# items have already been removed (including generated config.toml).
# Count that item as failed and finish the existing cleanup/bootstrap path.
# Each remaining item still goes through its original path/tree checks.
foreach ($row in $plan) {
    foreach ($item in $row.Items) {
        try {
            $removed = if ($FullReset) { Remove-PortableItem $item } else { Remove-FrozenCleanupEntry $item $row.Path $row.Kind }
            if ($removed) {
                if ($item.PSObject.Properties['PortablePlannedSize']) { $freed += [long]$item.PortablePlannedSize }
            } else {
                $errs++
                if (-not $FullReset) {
                    Write-Host ("[跳过] 项目已变化、受保护或无法清理：" + (Format-CleanupRelativePath $item.FullName)) -ForegroundColor Yellow
                }
            }
        } catch {
            $errs++
            Write-Host ("[失败] 无法完整清理：" + (Format-CleanupRelativePath $item.FullName)) -ForegroundColor Yellow
        }
    }
}
if ($FullReset) {
    try {
        Restore-CleanupSkeleton
        # config.toml is generated runtime state, not persistent user configuration.
        # Recreate a location-independent fail-safe bootstrap instead of preserving a
        # possibly stale maintenance/YOLO snapshot. portable-extensions.toml is kept.
        # cap_sid is intentionally preserved once Windows creates it: it is a sandbox
        # capability-SID ledger tied to NTFS ACLs, not an ordinary disposable cache.
        Write-SafeBootstrapConfig
    } catch {
        $errs++
        Write-Host ("[失败] 无法重建安全 bootstrap config：" + $_.Exception.Message) -ForegroundColor Red
    }
}
Write-Host ""
if ($errs -eq 0) { Write-Host ("清理完成，释放约 " + [math]::Round($freed / 1MB, 2) + " MB。") -ForegroundColor Green }
else { Write-Host ("清理基本完成（释放约 " + [math]::Round($freed / 1MB, 2) + " MB），但有 $errs 项失败或受保护未删除。") -ForegroundColor Yellow }
if ($null -ne $CleanupPackageFileLock) { $CleanupPackageFileLock.Dispose(); $CleanupPackageFileLock = $null }
if ($errs -gt 0) { exit 1 }
exit 0

} finally {
    if ($null -ne $CleanupGoogleLock) { $CleanupGoogleLock.Dispose() }
    if ($null -ne $CleanupBrowserFileLock) {
        try { $CleanupBrowserFileLock.Dispose() } catch {}
        $CleanupBrowserFileLock = $null
    }
    if ($null -ne $CleanupPackageFileLock) {
        try { $CleanupPackageFileLock.Dispose() } catch {}
        $CleanupPackageFileLock = $null
    }
}
