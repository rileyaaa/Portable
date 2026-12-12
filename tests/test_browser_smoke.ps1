#Requires -Version 5.1
# Real Chromium checks use an owned relocated fixture; never open a user's profile.
param([string]$StartupControlSchedule = '', [long]$StartupControlDeadline = 0,
      [string]$StartupCleanerFixture = '', [string]$StartupCleanerInputFingerprint = '')
$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'The release browser smoke test requires Windows x64.'
}
# Empty startup controls do not copy files, launch browser/Codex or touch
# metadata. Their only child starts mirror the actual -File schedule.
function Wait-StartupControlUntil([long]$Deadline) {
    $remaining = $Deadline - [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    if ($remaining -gt 1200000) { throw 'Idle startup deadline outside bounded test window.' }
    if ($remaining -gt 0) { Start-Sleep -Milliseconds ([int]$remaining) }
}
# Only the standalone observer provisions these fresh sibling directories,
# before its first sample. Keep the parent environment intact: each real
# -File child and its idle counterpart receive their own verified paths.
function Get-SmokeStartupScopes {
    $tmpRoot = Assert-AutomationPath -Root $root -Path (Join-Path $root 'tmp') -Directory
    $scopes = [ordered]@{
        parent = $env:TEMP
        'first-wrapper' = $env:PORTABLE_TEST_STARTUP_FIRST_WRAPPER
        'second-wrapper' = $env:PORTABLE_TEST_STARTUP_SECOND_WRAPPER
        cleaner = $env:PORTABLE_TEST_STARTUP_CLEANER
    }
    $seen = @{}
    foreach ($name in @($scopes.Keys)) {
        $path = Assert-AutomationPath -Root $tmpRoot -Path $scopes[$name] -Directory
        if ((Split-Path -Parent $path) -ine $tmpRoot -or
            (Split-Path -Leaf $path) -cnotmatch '^smoke-host-[0-9a-f]{32}$' -or
            $seen.ContainsKey($path)) { throw 'Invalid or shared owned startup scope.' }
        $scopes[$name] = $path
        $seen[$path] = $true
    }
    return $scopes
}
function Write-SmokeStartupBoundary {
    param($Scopes,[string]$Phase,[string]$Side)
    $start = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $rows = New-Object 'System.Collections.Generic.List[object]'
    foreach ($scope in $Scopes.Keys) {
        $base = $Scopes[$scope]
        $stack = New-Object System.Collections.Stack
        $stack.Push($base)
        while ($stack.Count -gt 0) {
            $path = $stack.Pop()
            $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop
            [void](Assert-AutomationPath -Root $base -Path $path -Directory:$item.PSIsContainer)
            if ($rows.Count -ge 12000) { throw 'Startup boundary entry limit exceeded.' }
            $relative = if ($path -ieq $base) {'.'} else {$path.Substring($base.Length+1).Replace('\','/')}
            $kind = if ($item.PSIsContainer) {'directory'} else {'file'}
            $size = $null; $hash = $null
            $birth = $item.CreationTimeUtc.Ticks; $mtime = $item.LastWriteTimeUtc.Ticks
            if ($item.PSIsContainer) {
                foreach ($child in @(Get-ChildItem -LiteralPath $path -Force -ErrorAction Stop)) {
                    $stack.Push($child.FullName)
                }
            } else {
                $size = $item.Length
                if ($size -lt 0 -or $size -gt 8388608) { throw 'Startup boundary file size outside read-only hash limit.' }
                $sha = [Security.Cryptography.SHA256]::Create()
                $stream = $null
                try {
                    $share = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
                    $stream = [IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,$share)
                    if ($stream.Length -ne $size) { throw 'Startup boundary file changed before read.' }
                    $hash = ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-','').ToLowerInvariant()
                    if ($stream.Length -ne $size) { throw 'Startup boundary file changed during read.' }
                } finally {
                    if ($null -ne $stream) { $stream.Dispose() }
                    $sha.Dispose()
                }
                [void](Assert-AutomationPath -Root $base -Path $path)
            }
            $again = Get-Item -LiteralPath $path -Force -ErrorAction Stop
            if ($again.PSIsContainer -ne $item.PSIsContainer -or
                $again.CreationTimeUtc.Ticks -ne $birth -or $again.LastWriteTimeUtc.Ticks -ne $mtime -or
                (-not $item.PSIsContainer -and $again.Length -ne $size)) { throw 'Startup boundary metadata changed during observation.' }
            $rows.Add([pscustomobject]@{scope=$scope;relative_path=$relative;kind=$kind;size=$size;
                birth_ticks=$birth;mtime_ticks=$mtime;sha256=$hash})
        }
    }
    # Recheck all recorded entries after the complete walk, not only when
    # first encountered. Incomplete/unstable boundaries cannot pass.
    foreach ($row in $rows) {
        $path = $Scopes[$row.scope]
        if ($row.relative_path -cne '.') { $path = Join-Path $path $row.relative_path }
        [void](Assert-AutomationPath -Root $Scopes[$row.scope] -Path $path -Directory:($row.kind -ceq 'directory'))
        $current = Get-Item -LiteralPath $path -Force -ErrorAction Stop
        if ($current.CreationTimeUtc.Ticks -ne $row.birth_ticks -or
            $current.LastWriteTimeUtc.Ticks -ne $row.mtime_ticks -or
            ($row.kind -ceq 'file' -and $current.Length -ne $row.size)) {
            throw 'Startup boundary changed before the complete read finished.'
        }
    }
    $record = [ordered]@{phase=$Phase;side=$Side;started_ms=$start;
        ended_ms=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds();entries=$rows.ToArray()}
    [Console]::WriteLine(('R4_SMOKE_BOUNDARY=' + (ConvertTo-Json -InputObject $record -Depth 6 -Compress)))
}
# The release-only preview is a byte-for-byte copy of the ACTUAL owned
# browser fixture immediately before cleanup. Fingerprint all ordinary
# names, types, lengths and SHA-256 values; no customer/user files are read.
function Get-SmokeTextSha256([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)))).Replace('-','').ToLowerInvariant()
    } finally { $sha.Dispose() }
}
function Get-SmokeCleanerFingerprint([string]$Base) {
    $basePath = Assert-AutomationPath -Root $Base -Path $Base -Directory
    $rows = New-Object 'System.Collections.Generic.List[string]'
    $stack = New-Object System.Collections.Stack
    $stack.Push($basePath)
    while ($stack.Count -gt 0) {
        $path = $stack.Pop()
        $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop
        [void](Assert-AutomationPath -Root $basePath -Path $path -Directory:$item.PSIsContainer)
        if ($rows.Count -ge 12000) { throw 'Cleaner input inventory limit exceeded.' }
        $relative = if ($path -ieq $basePath) {'.'} else {$path.Substring($basePath.Length+1).Replace('\','/')}
        $key = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($relative))
        $birth = $item.CreationTimeUtc.Ticks; $mtime = $item.LastWriteTimeUtc.Ticks
        if ($item.PSIsContainer) {
            $rows.Add(([string]::Join([string][char]9,[string[]]@($key,'d','-','-'))))
            foreach ($child in @(Get-ChildItem -LiteralPath $path -Force -ErrorAction Stop)) {
                $stack.Push($child.FullName)
            }
        } else {
            $length = $item.Length
            $sha = [Security.Cryptography.SHA256]::Create()
            $stream = $null
            try {
                $stream = [IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
                if ($stream.Length -ne $length) { throw 'Cleaner input changed before hash.' }
                $digest = ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-','').ToLowerInvariant()
                if ($stream.Length -ne $length) { throw 'Cleaner input changed during hash.' }
            } finally {
                if ($null -ne $stream) { $stream.Dispose() }
                $sha.Dispose()
            }
            $rows.Add(([string]::Join([string][char]9,[string[]]@($key,'f',$length.ToString([Globalization.CultureInfo]::InvariantCulture),$digest))))
            [void](Assert-AutomationPath -Root $basePath -Path $path)
            $again = Get-Item -LiteralPath $path -Force -ErrorAction Stop
            if ($again.PSIsContainer -or $again.Length -ne $length -or
                $again.CreationTimeUtc.Ticks -ne $birth -or $again.LastWriteTimeUtc.Ticks -ne $mtime) {
                throw 'Cleaner input changed during fingerprint.'
            }
        }
    }
    [string[]]$sorted = $rows.ToArray()
    [Array]::Sort($sorted,[StringComparer]::Ordinal)
    return (Get-SmokeTextSha256 ([string]::Join([string][char]10,$sorted)))
}
function Write-SmokeCleanerIoTiming([string]$Label,[long]$Started) {
    [Console]::WriteLine(('R4_TEST_CLEANER_IO={0} begin_ticks={1} end_ticks={2}' -f
        $Label,$Started,[DateTime]::UtcNow.Ticks))
}
# Metadata-only near-launch guard; the independent Python inventory keeps
# native identities and content hashes for the entire preview tree.
function Get-SmokePreviewLaunchIdentity([string]$PreviewRoot,[string]$PreviewEntry) {
    [void](Assert-AutomationPath -Root $PreviewRoot -Path $PreviewRoot -Directory)
    [void](Assert-AutomationPath -Root $PreviewRoot -Path $PreviewEntry)
    $directory = Get-Item -LiteralPath $PreviewRoot -Force -ErrorAction Stop
    $entry = Get-Item -LiteralPath $PreviewEntry -Force -ErrorAction Stop
    if (-not $directory.PSIsContainer -or $entry.PSIsContainer -or
        ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
        ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw 'Preview launch identity is no longer an ordinary root and file.'
    }
    return ('{0}:{1}:{2}:{3}:{4}:{5}:{6}' -f
        $directory.CreationTimeUtc.Ticks,$directory.LastWriteTimeUtc.Ticks,[int]$directory.Attributes,
        $entry.CreationTimeUtc.Ticks,$entry.LastWriteTimeUtc.Ticks,[int]$entry.Attributes,$entry.Length)
}
function Copy-SmokeCleanerInput([string]$Source) {
    $tmpRoot = Assert-AutomationPath -Root $root -Path (Join-Path $root 'tmp') -Directory
    $target = Assert-AutomationPath -Root $tmpRoot -Path $env:PORTABLE_TEST_CLEANER_PREVIEW_ROOT -Directory
    $scopes = Get-SmokeStartupScopes
    if ((Split-Path -Parent $target) -ine $tmpRoot -or
        (Split-Path -Leaf $target) -cnotmatch '^smoke-host-[0-9a-f]{32}$' -or
        $target -in @($scopes.Values) -or $target -ieq $Source -or
        @(Get-ChildItem -LiteralPath $target -Force).Count -ne 0) {
        throw 'Cleaner preview copy is not a fresh independently owned root.'
    }
    $ioStarted = [DateTime]::UtcNow.Ticks
    Assert-AutomationTree -Root $Source -Path $Source
    Write-SmokeCleanerIoTiming 'source-tree-verify' $ioStarted
    $ioStarted = [DateTime]::UtcNow.Ticks
    foreach ($entry in @(Get-ChildItem -LiteralPath $Source -Force -ErrorAction Stop)) {
        $destination = Join-Path $target $entry.Name
        [void](Assert-AutomationPath -Root $target -Path $destination -Directory:$entry.PSIsContainer -MayNotExist)
        Copy-Item -LiteralPath $entry.FullName -Destination $destination -Recurse -Force -ErrorAction Stop
    }
    Write-SmokeCleanerIoTiming 'fixture-copy' $ioStarted
    $ioStarted = [DateTime]::UtcNow.Ticks
    $sourceFingerprint = Get-SmokeCleanerFingerprint $Source
    Write-SmokeCleanerIoTiming 'source-fingerprint' $ioStarted
    $ioStarted = [DateTime]::UtcNow.Ticks
    $copyFingerprint = Get-SmokeCleanerFingerprint $target
    Write-SmokeCleanerIoTiming 'preview-fingerprint' $ioStarted
    if ($sourceFingerprint -cne $copyFingerprint) { throw 'Cleaner preview input differs from real cleanup input.' }
    return $sourceFingerprint
}
function Get-SmokeCleanerPlanFingerprint([string]$Output) {
    $rows = @([regex]::Matches($Output,'(?m)^[ \t]+(?<dir>home|home-runtime|sqlite|appdata|localappdata|programdata|tmp|work|logs|cache|Microsoft)[ \t]+(?<count>[1-9][0-9]*)[ \t]+[^\r\n]+\r?$'))
    if ($Output -match 'CLEANUP_PLAN_FAILED|CLEANUP_CANCELLED' -or
        @($rows | Where-Object {$_.Groups['dir'].Value -ceq 'cache'}).Count -ne 1 -or
        @($rows | Where-Object {$_.Groups['dir'].Value -ceq 'tmp'}).Count -ne 1 -or
        @($rows | Where-Object {$_.Groups['dir'].Value -ceq 'work'}).Count -ne 0) {
        throw 'Real cleaner plan did not cover cache and tmp while preserving work.'
    }
    [string[]]$lines = @($rows | ForEach-Object {$_.Value.Trim()})
    [Array]::Sort($lines,[StringComparer]::Ordinal)
    return (Get-SmokeTextSha256 ([string]::Join([string][char]10,$lines)))
}
function Invoke-SmokeStartupChild {
    param([string]$Engine,[string]$Phase,[string[]]$NativeArguments,[switch]$Idle,
          [long]$CleanerPreviewDeadline=0, [string]$CleanerInputFingerprint='')
    if ($env:PORTABLE_BROWSER_ISOLATION_TRACE -cne '1') {
        & $Engine @NativeArguments
        if ($LASTEXITCODE -ne 0) { throw ('Real smoke child failed: ' + $Phase + ' exit=' + $LASTEXITCODE) }
        return
    }
    if ($CleanerPreviewDeadline -and (-not $Idle -or $Phase -cne 'cleaner')) {
        throw 'Preview control is restricted to the isolated cleaner stage.'
    }
    $scopes = Get-SmokeStartupScopes
    $startup = $scopes[$Phase]
    if (-not $startup) { throw 'Unrecognized owned startup phase.' }
    $trusted = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if ($Engine -ine $trusted -or -not [IO.File]::Exists($trusted)) { throw 'Untrusted WinPS smoke child.' }
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $trusted
    $start.Arguments = (@($NativeArguments | ForEach-Object {ConvertTo-AutomationArgument $_}) -join ' ')
    $start.WorkingDirectory = $root
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [Console]::OutputEncoding
    $start.StandardErrorEncoding = [Console]::OutputEncoding
    foreach ($name in @('TEMP','TMP','TMPDIR','LOCALAPPDATA','USERPROFILE','HOME','APPDATA')) {
        $start.EnvironmentVariables[$name] = $startup
    }
    foreach ($name in @('TEMP','TMP','TMPDIR','LOCALAPPDATA','USERPROFILE','HOME','APPDATA')) {
        if ($start.EnvironmentVariables[$name] -cne $startup) { throw 'Child startup environment mismatch.' }
    }
    $releaseCleaner = $Phase -ceq 'cleaner' -and $env:PORTABLE_TEST_CLEANER_TEMP_CONTRACT -ceq '1'
    if ($releaseCleaner) {
        # Preserve the four original profile aliases. Only the dedicated
        # test TEMP/TMP/TMPDIR are separated, before the trusted child starts.
        $temp = Assert-AutomationPath -Root $startup -Path (Join-Path $startup 'Temp') -Directory
        if ((Split-Path -Parent $temp) -ine $startup -or
            @(Get-ChildItem -LiteralPath $temp -Force).Count -ne 0 -or
            $CleanerInputFingerprint -cnotmatch '^[0-9a-f]{64}$' -or
            $NativeArguments.Count -ne 8 -or
            ($NativeArguments[0..3] -join ' ') -cne '-NoProfile -ExecutionPolicy Bypass -File' -or
            $NativeArguments[5] -cne '-CleanAll' -or $NativeArguments[6] -cne '-PreserveWork' -or
            $NativeArguments[7] -cne $(if ($Idle) {'-WhatIf'} else {'-Yes'})) {
            throw 'Unproved release cleaner startup or exact input.'
        }
        foreach ($name in @('TEMP','TMP','TMPDIR')) {
            $start.EnvironmentVariables[$name] = $temp
            if ($start.EnvironmentVariables[$name] -cne $temp) { throw 'Cleaner TEMP alias differs.' }
        }
        foreach ($name in @('LOCALAPPDATA','USERPROFILE','HOME','APPDATA')) {
            if ($start.EnvironmentVariables[$name] -cne $startup) { throw 'Cleaner profile alias differs.' }
        }
        # The idle scheduling marker belongs only to the test parent.
        # It is not part of either real cleaner's inherited environment.
        $start.EnvironmentVariables.Remove('PORTABLE_TEST_CONTROL_START_MS')
        if ($start.EnvironmentVariables.ContainsKey('PORTABLE_TEST_CONTROL_START_MS')) {
            throw 'Idle scheduling value leaked into cleaner environment.'
        }
        [Console]::WriteLine(('R4_CLEANER_CONTRACT_INPUT=' + $CleanerInputFingerprint))
        [Console]::WriteLine('R4_CLEANER_CONTRACT_ENV=PASS')
    }
    if ($Phase -ceq 'cleaner') {
        # Match the shipped cleanup BAT: configure the documented module
        # analysis cache setting BEFORE WinPS starts, not after script entry.
        # This is a cache setting, not an execution-policy change. Both the
        # real -Yes and exact -WhatIf control use it; no other child changes.
        $start.EnvironmentVariables['PSModuleAnalysisCachePath'] = 'NUL'
        if ($start.EnvironmentVariables['PSModuleAnalysisCachePath'] -cne 'NUL') {
            throw 'Cleaner startup module cache setting differs.'
        }
        [Console]::WriteLine('R4_CLEANER_STARTUP_ENV=PASS cache=NUL scope=child-only')
    }
    # Do not alter the live parent's environment or move the product's
    # real browser/runtime state. Only the child WinPS startup paths differ.
    Write-SmokeStartupBoundary -Scopes $scopes -Phase $Phase -Side 'before'
    $prefix = if ($Idle) {'R4_STARTUP_IDLE_PHASE='} else {'R3_BROWSER_SMOKE_PHASE='}
    [Console]::WriteLine(('{0}{1}-begin utc_ms={2}' -f $prefix,$Phase,[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()))
    $process = [Diagnostics.Process]::Start($start)
    if ($null -eq $process) { throw 'Owned WinPS child did not start.' }
    try {
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $process.WaitForExit()
        $childExitMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
        $stdout = $stdoutTask.GetAwaiter().GetResult()
        $stderr = $stderrTask.GetAwaiter().GetResult()
        $exitCode = $process.ExitCode
    } finally { $process.Dispose() }
    if ($releaseCleaner) {
        if ($exitCode -ne 0 -or $stderr) { throw 'Real cleaner failed or produced stderr.' }
        $planFingerprint = Get-SmokeCleanerPlanFingerprint $stdout
        [Console]::WriteLine(('R4_CLEANER_CONTRACT_EXIT=' + $childExitMs))
        [Console]::WriteLine(('R4_CLEANER_CONTRACT_PLAN=' + $planFingerprint))
    }
    if ($CleanerPreviewDeadline) {
        # This is the exact shipped cleanup script's real planning path.
        # Prove its result, record the actual child exit separately, then
        # leave the existing stage window under observation without starting
        # anything else. Never pretend the preview child remained alive.
        if ($exitCode -ne 0 -or [regex]::Matches($stdout,'(?m)^CLEANUP_PREVIEW\r?$').Count -ne 1 -or
            $stdout -match 'CLEANUP_PLAN_FAILED|CLEANUP_CANCELLED' -or
            (-not $releaseCleaner -and [regex]::Matches($stdout,'(?m)^[ \t]+cache[ \t]+1[ \t]+').Count -ne 1) -or
            (-not $releaseCleaner -and [regex]::Matches($stdout,'(?m)^[ \t]+tmp[ \t]+1[ \t]+').Count -ne 1) -or
            $stdout -match '(?m)^[ \t]+work[ \t]+[0-9]+[ \t]+') {
            throw ('Exact read-only cleaner control did not complete the expected cache/tmp plan; exit=' + $exitCode)
        }
        [Console]::WriteLine(('R4_CLEANER_READONLY_EXIT=PASS utc_ms={0}' -f $childExitMs))
        if ($releaseCleaner -and $childExitMs -gt $CleanerPreviewDeadline) {
            throw 'Real cleaner preview exceeded its original absolute deadline.'
        }
        Wait-StartupControlUntil $CleanerPreviewDeadline
    }
    [Console]::WriteLine(('{0}{1}-end utc_ms={2}' -f $prefix,$Phase,[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()))
    Write-SmokeStartupBoundary -Scopes $scopes -Phase $Phase -Side 'after'
    if ($stderr) { [Console]::Error.Write($stderr) }
    if ($exitCode -ne 0) { throw ('Owned WinPS child failed: ' + $Phase + ' exit=' + $exitCode) }
    if ($stdout) { $stdout.TrimEnd([char[]]@([char]13,[char]10)) -split '\r?\n' }
}

if ($StartupControlSchedule -or $StartupControlDeadline -or $StartupCleanerFixture -or $StartupCleanerInputFingerprint) {
    if ($env:PORTABLE_BROWSER_ISOLATION_TRACE -cne '1' -or
        $PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) {
        throw 'Idle startup control requires the isolated WinPS 5.1 harness.'
    }
    if ($StartupControlDeadline) {
        if ($StartupControlSchedule -or $StartupCleanerFixture -or $StartupCleanerInputFingerprint -or $StartupControlDeadline -le 0) { throw 'Invalid child idle control.' }
        Wait-StartupControlUntil $StartupControlDeadline
        exit 0
    }
    if ($StartupControlSchedule -cnotmatch '^[0-9]+(?:,[0-9]+){0,6}$' -or
        $env:PORTABLE_TEST_CONTROL_START_MS -cnotmatch '^[0-9]+$') { throw 'Invalid idle startup schedule.' }
    $schedule = @($StartupControlSchedule.Split(',') | ForEach-Object { [long]$_ })
    $anchor = [long]$env:PORTABLE_TEST_CONTROL_START_MS
    $duration = $schedule[0]
    if ($schedule.Count -notin @(1,7) -or $duration -le 0 -or $duration -gt 1200000) { throw 'Invalid bounded idle startup window.' }
    $previous = 0L
    for ($index = 1; $index -lt $schedule.Count; $index++) {
        if ($schedule[$index] -lt $previous -or $schedule[$index] -gt $duration) { throw 'Invalid idle launch offsets.' }
        $previous = $schedule[$index]
    }
    $engine = Join-Path $PSHOME 'powershell.exe'
    if ($schedule.Count -eq 7) {
        $root = Split-Path -Parent $PSScriptRoot
        . (Join-Path $root 'tool/automation/portable-automation.ps1')
        if (-not $StartupCleanerFixture) { throw 'Exact cleaner preview input is required.' }
        if ($env:PORTABLE_TEST_CLEANER_TEMP_CONTRACT -ceq '1') {
            if ($StartupCleanerInputFingerprint -cnotmatch '^[0-9a-f]{64}$' -or
                $StartupCleanerFixture -ine $env:PORTABLE_TEST_CLEANER_PREVIEW_ROOT) {
                throw 'Exact real-input preview fingerprint is required.'
            }
        } elseif ($StartupCleanerInputFingerprint) { throw 'Unexpected preview fingerprint.' }
    } elseif ($StartupCleanerFixture -or $StartupCleanerInputFingerprint) { throw 'Cleaner preview is not a control for r4-safety.' }
    $phases = @('first-wrapper','second-wrapper','cleaner')
    for ($index = 1; $index -lt $schedule.Count; $index += 2) {
        if ($schedule[$index] -ge $schedule[$index+1]) { throw 'Invalid idle child interval.' }
        $phase = $phases[($index-1)/2]
        $plannedStart = $anchor+$schedule[$index]
        if ($phase -ceq 'cleaner') {
            $formalPreview = $env:PORTABLE_TEST_CLEANER_TEMP_CONTRACT -ceq '1'
            if (-not $formalPreview) { Wait-StartupControlUntil $plannedStart }
            # Complete the expensive tree walk in the existing idle gap
            # after the second wrapper. Never spend the cleaner window on
            # preparation or move its original absolute end deadline.
            $ioStarted = [DateTime]::UtcNow.Ticks
            $tmpRoot = Assert-AutomationPath -Root $root -Path (Join-Path $root 'tmp') -Directory
            $previewRoot = Assert-AutomationPath -Root $tmpRoot -Path $StartupCleanerFixture -Directory
            $startupScopes = Get-SmokeStartupScopes
            if ((Split-Path -Parent $previewRoot) -ine $tmpRoot -or
                (Split-Path -Leaf $previewRoot) -cnotmatch '^smoke-host-[0-9a-f]{32}$' -or
                $previewRoot -in @($startupScopes.Values)) { throw 'Read-only cleaner input is not independently owned.' }
            if ($formalPreview) {
                $previewEntry = Assert-AutomationPath -Root $previewRoot -Path (Join-Path $previewRoot '清理缓存.ps1')
                $preparedIdentity = Get-SmokePreviewLaunchIdentity $previewRoot $previewEntry
            }
            Assert-AutomationTree -Root $previewRoot -Path $previewRoot
            if ($formalPreview) {
                if ((Get-SmokePreviewLaunchIdentity $previewRoot $previewEntry) -cne $preparedIdentity) {
                    throw 'Preview launch identity changed during preparation.'
                }
                Write-SmokeCleanerIoTiming 'preview-tree-verify' $ioStarted
                if ([DateTime]::UtcNow.Ticks -gt ([DateTimeOffset]::FromUnixTimeMilliseconds($plannedStart).UtcDateTime.Ticks)) {
                    throw 'Cleaner preview preparation missed its original launch deadline.'
                }
                Wait-StartupControlUntil $plannedStart
                # Recheck the exact ordinary owned root and entry near the
                # real launch. Full-tree metadata is continuously observed
                # and full before/after content fingerprints remain mandatory.
                $ioStarted = [DateTime]::UtcNow.Ticks
                if ((Get-SmokePreviewLaunchIdentity $previewRoot $previewEntry) -cne $preparedIdentity) {
                    throw 'Preview launch identity changed after preparation.'
                }
                Write-SmokeCleanerIoTiming 'preview-launch-verify' $ioStarted
            } else {
                $previewEntry = Assert-AutomationPath -Root $previewRoot -Path (Join-Path $previewRoot '清理缓存.ps1')
            }
            Invoke-SmokeStartupChild -Engine $engine -Phase $phase -Idle -NativeArguments @(
                '-NoProfile','-ExecutionPolicy','Bypass','-File',$previewEntry,'-CleanAll','-PreserveWork','-WhatIf'
            ) -CleanerPreviewDeadline ($anchor+$schedule[$index+1]) -CleanerInputFingerprint $StartupCleanerInputFingerprint
        } else {
            Wait-StartupControlUntil $plannedStart
            Invoke-SmokeStartupChild -Engine $engine -Phase $phase -Idle -NativeArguments @(
                '-NoProfile','-ExecutionPolicy','Bypass','-File',$PSCommandPath,
                '-StartupControlDeadline',[string]($anchor+$schedule[$index+1]))
        }
    }
    Wait-StartupControlUntil ($anchor+$duration)
    Write-Output ('R4_STARTUP_IDLE_CONTROL=PASS starts=' + (1 + (($schedule.Count-1)/2)))
    exit 0
}

$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'tool/automation/portable-automation.ps1')
$owned = $null
$ownedBirth = $null
$primaryError = $null
$ownedPath = Join-Path $root ('tmp\browser-release-' + [Guid]::NewGuid().ToString('N'))
$utf8 = New-Object Text.UTF8Encoding($false)
$engine = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$isolationPhaseTrace = $env:PORTABLE_BROWSER_ISOLATION_TRACE -ceq '1'
function Write-BrowserIsolationPhase([string]$Phase) {
    if ($isolationPhaseTrace) {
        # Only phase markers for this owned synthetic fixture; no external file reads.
        [Console]::WriteLine(('R3_BROWSER_SMOKE_PHASE={0} utc_ms={1}' -f $Phase, [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()))
    }
}
function Test-SmokeSharingViolation([Exception]$ErrorException) {
    # Only ERROR_SHARING_VIOLATION and ERROR_LOCK_VIOLATION qualify.
    for ($cause = $ErrorException; $null -ne $cause; $cause = $cause.InnerException) {
        if ($cause -is [IO.IOException] -and ($cause.HResult -band 0xffff) -in @(32, 33)) {
            return $true
        }
    }
    return $false
}
try {
    if ($isolationPhaseTrace) {
        $tmpRoot = Assert-AutomationPath -Root $root -Path (Join-Path $root 'tmp') -Directory
        $smokeHost = Assert-AutomationPath -Root $tmpRoot -Path $env:TEMP -Directory
        if ((Split-Path -Parent $smokeHost) -ine $tmpRoot -or
            (Split-Path -Leaf $smokeHost) -cnotmatch '^smoke-host-[0-9a-f]{32}$' -or
            $smokeHost -ieq $ownedPath) { throw 'Expected a separate owned browser smoke host directory.' }
        foreach ($name in @('TEMP','TMP','TMPDIR','LOCALAPPDATA','USERPROFILE','HOME','APPDATA')) {
            if ([Environment]::GetEnvironmentVariable($name, 'Process') -ine $smokeHost) {
                throw ('Browser smoke host environment differs: ' + $name)
            }
        }
        [Console]::WriteLine('R3_BROWSER_SMOKE_CHILD_ENV=PASS keys=7')
    }
    $null = Assert-AutomationPath -Root $root -Path $ownedPath -Directory -MayNotExist
    if (Test-Path -LiteralPath $ownedPath) { throw 'Browser fixture path already exists.' }
    $owned = New-AutomationDirectory -Root $root -Path $ownedPath
    $ownedBirth = (Get-Item -LiteralPath $owned -Force).CreationTimeUtc.Ticks
    $fixture = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'Portable relocated')
    Write-BrowserIsolationPhase 'fixture-setup-begin'
    foreach ($relative in @('env.ps1', 'run-codex.ps1', '清理缓存.ps1', 'tool/portable-process.ps1',
        'tool/automation/portable-automation.ps1', 'tool/automation/start-browser.ps1',
        'tool/automation/browser-task.js', 'tool/automation/browser-bridge.js',
        'tool/automation/versions.json', 'tool/node/node.exe',
        'Version_History/AI account format conversion/index.html',
        'Version_History/AI account format conversion/app/app.js',
        'Version_History/AI account format conversion/app/converter.js')) {
        $source = Assert-AutomationPath -Root $root -Path (Join-Path $root $relative)
        $target = Join-Path $fixture $relative
        [void](New-AutomationDirectory -Root $root -Path (Split-Path -Parent $target))
        Copy-Item -LiteralPath $source -Destination $target
    }
    # Only the root marker is needed; this test never executes Codex.
    [IO.File]::WriteAllText((Join-Path $fixture 'codex.exe'), 'synthetic package marker', $utf8)
    foreach ($relative in @('tool/automation/playwright', 'b01')) {
        $source = Join-Path $root $relative
        Assert-AutomationTree -Root $root -Path $source
        Copy-Item -LiteralPath $source -Destination (Join-Path $fixture $relative) -Recurse
    }
    $workspace = New-AutomationDirectory -Root $root -Path (Join-Path $fixture 'work\browser-smoke')
    $first = Join-Path $workspace 'first.cjs'
    $second = Join-Path $workspace 'second.cjs'
    [IO.File]::WriteAllText($first, @'
module.exports = async ({page, context, workspace}) => {
  const path = require('node:path');
  await context.route('**/*', route => route.fulfill({
    status: 200, contentType: 'text/html', body: '<title>Portable smoke</title><h1>Package browser</h1>',
  }));
  await page.goto('https://portable-release.invalid/');
  await context.addCookies([{name: 'portable_release', value: 'persisted',
    url: 'https://portable-release.invalid/', expires: Math.floor(Date.now() / 1000) + 3600}]);
  await page.screenshot({path: path.join(workspace, 'smoke.png')});
  const cdp = await context.newCDPSession(page);
  const version = (await cdp.send('Browser.getVersion')).product.split('/').pop();
  await cdp.detach();
  // Exercise the actual offline converter UI with synthetic fields only.
  const fs = require('node:fs');
  const converterRoot = path.resolve(workspace, '../..', 'Version_History/AI account format conversion');
  const converterPage = await context.newPage();
  try {
    const html = fs.readFileSync(path.join(converterRoot, 'index.html'), 'utf8')
      .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '')
      .replace(/<link\b[^>]*>/gi, '');
    // A routed HTTPS origin supplies a secure context without external traffic.
    await converterPage.goto('https://portable-release.invalid/converter-audit');
    await converterPage.setContent(html);
    for (const script of ['converter.js', 'app.js']) {
      await converterPage.addScriptTag({content: fs.readFileSync(path.join(converterRoot, 'app', script), 'utf8')});
    }
    const marker = '<img src="data:,synthetic" onerror="window.__synthetic_type_marker=1">';
    await converterPage.locator('#inputText').fill(JSON.stringify({accounts:[{
      name:'synthetic',type:marker,credentials:{api_key:'synthetic-not-a-key'},
    }]}));
    await converterPage.locator('#convertBtn').click();
    if (!(await converterPage.locator('#detected').textContent()).includes(marker) ||
        await converterPage.locator('#detected img').count() !== 0 ||
        await converterPage.evaluate(() => Boolean(window.__synthetic_type_marker))) {
      throw new Error('Converter treated an imported type as executable HTML.');
    }
    const zipNamesOk = await converterPage.evaluate(() => {
      const name = '\u4fbf\u643a/\u8d26\u53f7.json';
      const data = makeZip({[name]:'synthetic'});
      const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
      const central = view.getUint32(data.length-6, true);
      return (view.getUint16(6,true)&0x800) === 0x800 &&
        (view.getUint16(central+8,true)&0x800) === 0x800 &&
        new TextDecoder().decode(data.slice(30,30+view.getUint16(26,true))) === name;
    });
    if (!zipNamesOk) throw new Error('Converter ZIP Unicode filename contract failed.');
    // Exercise rule mapping through the actual UI, not just isolated helpers.
    await converterPage.locator('#rulesToggle').check();
    await converterPage.locator('#rulesText').fill('{"token":"api_key"}');
    await converterPage.locator('#inputText').fill(
      '{"data":{"count":1},"items":[{"name":"synthetic-wrapped","token":"synthetic-only","constructor":"preserved","__proto__":{"note":"preserved"}}]}');
    await converterPage.locator('#convertBtn').click();
    const inputRulesOk = await converterPage.evaluate(() => {
      const account = state.canon && state.canon.accounts[0];
      const mapped = AccountConverter.ruleMapObject(
        {metadata:{syntheticFlag:true}}, {metadata:'__proto__'});
      return state.canon && state.canon.accounts.length === 1 &&
        account.name === 'synthetic-wrapped' && account.api_key === 'synthetic-only' &&
        Object.hasOwn(account.raw, 'constructor') && account.raw.constructor === 'preserved' &&
        Object.hasOwn(account.raw, '__proto__') && account.raw.__proto__.note === 'preserved' &&
        account.raw.note === undefined && Object.hasOwn(mapped, '__proto__') &&
        mapped.syntheticFlag === undefined &&
        JSON.parse(JSON.stringify(mapped)).__proto__.syntheticFlag === true;
    });
    if (!inputRulesOk) throw new Error('Converter wrapper/rule mapping lost data or inherited a field.');

    // Real browser Web Crypto and native FileReader, using only synthetic data.
    await converterPage.locator('#rulesToggle').uncheck();
    await converterPage.locator('#vaultToggle').check();
    await converterPage.locator('#vaultPass').fill('synthetic-browser-password');
    await converterPage.locator('#inputText').fill(JSON.stringify(Array.from({length:24},(_,i)=>({
      name:'synthetic-browser-'+i,access_token:'synthetic-'+('a'.repeat(4096)),
      refresh_token:'synthetic-refresh-'+i,
    }))));
    await converterPage.locator('#convertBtn').click();
    const saved = await converterPage.evaluate(async () => {
      const oldDownload = downloadText, downloads = [];
      downloadText = (name,content) => downloads.push(content);
      try {
        await $('#exportVaultBtn').onclick();
        if (downloads.length !== 1) throw new Error('Large browser vault export failed.');
        return {vault: downloads[0], canon: JSON.stringify(state.canon)};
      } finally { downloadText = oldDownload; }
    });
    if (Buffer.byteLength(saved.canon) < 300000) throw new Error('Vault fixture is too small.');
    await converterPage.locator('#clearBtn').click();
    const upload = name => ({name, mimeType:'application/json', buffer:Buffer.from(saved.vault)});
    await converterPage.locator('#vaultFileInput').setInputFiles(upload('synthetic-roundtrip.json'));
    await converterPage.waitForFunction(expected => JSON.stringify(state.canon) === expected, saved.canon);
    const beforeRejected = await converterPage.evaluate(() => JSON.stringify(state));
    await converterPage.locator('#vaultPass').fill('wrong-synthetic-password');
    await converterPage.evaluate(() => { toast.textContent = 'synthetic-pending'; });
    await converterPage.locator('#vaultFileInput').setInputFiles(upload('synthetic-wrong-password.json'));
    await converterPage.waitForFunction(() => toast.textContent.startsWith('vault \u89e3\u5bc6\u5931\u8d25'));
    if (await converterPage.evaluate(() => JSON.stringify(state)) !== beforeRejected)
      throw new Error('Wrong-password import changed browser account state.');
    await converterPage.locator('#vaultPass').fill('synthetic-browser-password');
    await converterPage.evaluate(() => {
      window.__originalVaultKey = keyFromPass;
      window.__originalVaultRead = FileReader.prototype.readAsText;
      window.__vaultStarted = false; window.__vaultImportDone = false;
      const gate = new Promise(resolve => { window.__releaseVaultGate = resolve; });
      keyFromPass = async (...args) => {
        window.__vaultStarted = true; await gate; return window.__originalVaultKey(...args);
      };
      FileReader.prototype.readAsText = function(...args) {
        const originalLoad = this.onload;
        this.onload = async (...events) => {
          try { return await originalLoad.apply(this,events); }
          finally { window.__vaultImportDone = true; }
        };
        return window.__originalVaultRead.apply(this,args);
      };
    });
    try {
      await converterPage.locator('#vaultFileInput').setInputFiles(upload('synthetic-cancelled.json'));
      await converterPage.waitForFunction(() => window.__vaultStarted);
      await converterPage.locator('#clearBtn').click();
      await converterPage.evaluate(() => window.__releaseVaultGate());
      await converterPage.waitForFunction(() => window.__vaultImportDone);
      if (!(await converterPage.evaluate(() => state.canon === null && input.value === '')))
        throw new Error('A stale vault import restored accounts after browser clear.');
    } finally {
      await converterPage.evaluate(() => {
        window.__releaseVaultGate();
        keyFromPass = window.__originalVaultKey;
        FileReader.prototype.readAsText = window.__originalVaultRead;
      });
    }

  } finally {
    await converterPage.close();
  }
  return {title: await page.title(), version, converterUiAndZip: true,
    cookie: (await context.cookies()).find(cookie => cookie.name === 'portable_release')?.value};
};
'@, $utf8)
    [IO.File]::WriteAllText($second, @'
module.exports = async ({context}) => ({
  cookie: (await context.cookies('https://portable-release.invalid/'))
    .find(cookie => cookie.name === 'portable_release')?.value,
});
'@, $utf8)
    $entry = Join-Path $fixture 'tool\automation\start-browser.ps1'
    $expected = (Get-Content -LiteralPath (Join-Path $fixture 'tool\automation\versions.json') -Raw | ConvertFrom-Json).browser.version
    # Exercise a fresh extraction: the production wrapper must create safe tmp.
    if (Test-Path -LiteralPath (Join-Path $fixture 'tmp')) { throw 'Browser fixture must start without tmp.' }
    if ($isolationPhaseTrace) { [Console]::WriteLine('R3_BROWSER_SMOKE_FIXTURE_TMP=ABSENT_BEFORE_FIRST_WRAPPER') }
    Write-BrowserIsolationPhase 'fixture-setup-end'
    $output = Invoke-SmokeStartupChild -Engine $engine -Phase 'first-wrapper' -NativeArguments @(
        '-NoProfile','-ExecutionPolicy','Bypass','-File',$entry,'-Workspace',$workspace,
        '-TaskScript',$first,'-TaskAuthorized','-TaskTimeoutSec','120')
    [void](Assert-AutomationPath -Root $fixture -Path (Join-Path $fixture 'tmp') -Directory)
    $result = ($output -join "`n") | ConvertFrom-Json
    if ($result.title -cne 'Portable smoke' -or $result.cookie -cne 'persisted' -or $result.version -cne $expected -or $result.converterUiAndZip -ne $true) {
        throw 'Real browser navigation, version or cookie write failed.'
    }
    $screenshot = Assert-AutomationPath -Root $fixture -Path (Join-Path $workspace 'smoke.png')
    if ((Get-Item -LiteralPath $screenshot).Length -le 0) { throw 'Browser screenshot is empty.' }
    $browserState = Join-Path $fixture 'cache\browser'
    Assert-AutomationTree -Root $fixture -Path $browserState
    $output = Invoke-SmokeStartupChild -Engine $engine -Phase 'second-wrapper' -NativeArguments @(
        '-NoProfile','-ExecutionPolicy','Bypass','-File',$entry,'-Workspace',$workspace,
        '-TaskScript',$second,'-TaskAuthorized','-TaskTimeoutSec','120')
    $result = ($output -join "`n") | ConvertFrom-Json
    if ($result.cookie -cne 'persisted') {
        throw 'Browser profile did not persist across separate task processes.'
    }
    Write-Output 'PASS real bundled Chromium, relocated path with spaces, page rendering, screenshot and persistent cookie'
    Write-Output 'PASS real converter UI escapes imported types and emits UTF-8 ZIP filenames'
    Write-Output 'PASS real converter UI preserves wrapped arrays and prototype-named mapping fields'
    Write-Output 'PASS real browser vault large roundtrip, wrong-password preservation and cancelled import'
    $cleaner = Join-Path $fixture '清理缓存.ps1'
    $cleanerFingerprint = ''
    if ($env:PORTABLE_TEST_CLEANER_TEMP_CONTRACT -ceq '1') {
        if (-not $isolationPhaseTrace) { throw 'Release TEMP contract requires the monitored browser entry.' }
        # Both modes start with both ordinary locks already present and a
        # real tmp item. The actual browser cache/work are NOT substituted.
        foreach ($lockName in @('.codex-portable.instance.lock','.codex-browser.instance.lock')) {
            $lock = Assert-AutomationPath -Root $fixture -Path (Join-Path $fixture $lockName) -MayNotExist
            if (-not (Test-Path -LiteralPath $lock)) {
                $handle = [IO.File]::Open($lock,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
                $handle.Dispose()
            }
            [void](Assert-AutomationPath -Root $fixture -Path $lock)
        }
        $tempInput = New-AutomationDirectory -Root $fixture -Path (Join-Path $fixture 'tmp/process-build-synthetic')
        $tempEntry = Assert-AutomationPath -Root $fixture -Path (Join-Path $tempInput 'entry') -MayNotExist
        if (Test-Path -LiteralPath $tempEntry) { throw 'Synthetic cleaner input already exists.' }
        [IO.File]::WriteAllText($tempEntry,'synthetic compiler residue',$utf8)
        $cleanerFingerprint = Copy-SmokeCleanerInput $fixture
    }
    Invoke-SmokeStartupChild -Engine $engine -Phase 'cleaner' -NativeArguments @(
        '-NoProfile','-ExecutionPolicy','Bypass','-File',$cleaner,'-CleanAll','-PreserveWork','-Yes') -CleanerInputFingerprint $cleanerFingerprint
    if (Test-Path -LiteralPath $browserState) { throw 'Cache cleaner retained browser state.' }
    if ($cleanerFingerprint -and (Test-Path -LiteralPath $tempInput)) { throw 'Cache cleaner retained the matched tmp input.' }
    if (-not (Test-Path -LiteralPath $screenshot)) { throw 'Cache cleaner removed preserved work output.' }
    Write-Output 'PASS explicit cache cleanup removes browser profile while preserving work output'
} catch {
    $primaryError = $_
    throw
} finally {
    if ($null -ne $owned) {
        try {
            Write-BrowserIsolationPhase 'fixture-cleanup-begin'
            for ($attempt = 1; $attempt -le 3; $attempt++) {
                # Recheck the original owned directory and tree on every attempt,
                # including after partial removal. No broad path or error retry.
                $checkedOwned = Assert-AutomationPath -Root $root -Path $owned -Directory
                if ($checkedOwned -ine $ownedPath -or $null -eq $ownedBirth -or
                    (Get-Item -LiteralPath $checkedOwned -Force).CreationTimeUtc.Ticks -ne $ownedBirth) {
                    throw 'Browser fixture directory is no longer owned.'
                }
                try {
                    Remove-AutomationSession -Root $root -Path $checkedOwned
                    break
                } catch {
                    if ($attempt -ge 3 -or -not (Test-SmokeSharingViolation $_.Exception)) { throw }
                    [Console]::WriteLine(('R3_BROWSER_FIXTURE_CLEANUP_RETRY attempt={0}' -f ($attempt + 1)))
                    Start-Sleep -Milliseconds (200 * $attempt)
                }
            }
            Write-BrowserIsolationPhase 'fixture-cleanup-end'
        } catch {
            if ($null -eq $primaryError) { throw }
            # Preserve the terminating primary ErrorRecord. The secondary note
            # is diagnostic only; it never converts the primary failure to PASS.
            $cleanupKind = $_.Exception.GetType().Name
            $cleanupCode = $_.Exception.HResult -band 0xffff
            [Console]::Error.WriteLine(('R3_BROWSER_FIXTURE_CLEANUP_SECONDARY type={0} code={1}' -f $cleanupKind, $cleanupCode))
        }
    }
}
