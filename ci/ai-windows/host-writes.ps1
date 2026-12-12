# Disposable Windows runner only. No event payloads or native output enter the log.
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Collections.Concurrent;
public sealed class Probe : IDisposable {
    readonly FileSystemWatcher watcher;
    public readonly ConcurrentQueue<string> events = new ConcurrentQueue<string>();
    public volatile bool failed;
    public Probe(string dir) {
        watcher = new FileSystemWatcher(dir);
        watcher.InternalBufferSize = 65536;
        watcher.IncludeSubdirectories = true;
        watcher.Created += Record;
        watcher.Changed += Record;
        watcher.Deleted += Record;
        watcher.Renamed += (s,e) => { events.Enqueue(e.OldFullPath); Record(s,e); };
        watcher.Error += (s,e) => { failed = true; };
        watcher.EnableRaisingEvents = true;
    }
    void Record(object sender, FileSystemEventArgs e) { events.Enqueue(e.FullPath); }
    public void Dispose() { watcher.Dispose(); }
}
'@
$root = $env:AI_ROOT
$fake = Join-Path $env:RUNNER_TEMP ('host-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($fake)
$canary = Join-Path $fake 'control'
$watch = @()
try {
    foreach ($dir in @($fake,$env:USERPROFILE,$env:ProgramData)) {
        $watch += [Probe]::new($dir)
    }
    [IO.File]::WriteAllText($canary,'test')
    [IO.File]::Delete($canary)
    $bat = [string][char]0x542f + [char]0x52a8 + 'AI.bat'
    function Invoke-Managed([string]$command, [int]$expected, [string]$pattern='') {
        $si = New-Object Diagnostics.ProcessStartInfo
        $si.FileName = "$env:windir\System32\cmd.exe"
        $si.Arguments = "/d /c $bat $command"
        $si.WorkingDirectory = $root
        $si.UseShellExecute = $false
        $si.RedirectStandardInput = $si.RedirectStandardOutput = $si.RedirectStandardError = $true
        foreach ($key in 'HOME','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','TEMP','TMP','TMPDIR','CODEX_HOME','CODEX_SQLITE_HOME','GEMINI_HOME','XDG_CACHE_HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_STATE_HOME','ANTIGRAVITY_PORTABLE_HOME') {
            $si.EnvironmentVariables[$key] = $fake
        }
        $p = [Diagnostics.Process]::Start($si)
        try {
            $p.StandardInput.Close()
            $out = $p.StandardOutput.ReadToEndAsync()
            $err = $p.StandardError.ReadToEndAsync()
            if (!$p.WaitForExit(180000)) {
                taskkill /f /t /pid $p.Id | Out-Null
                throw "Timed out $command"
            }
            if (($expected -eq -1 -and !$p.ExitCode) -or ($expected -ge 0 -and $p.ExitCode -ne $expected) -or
                (($out.Result + $err.Result) -notmatch $pattern)) { throw "Unexpected result $command ($($p.ExitCode))" }
            Write-Host "PASS $command ($($p.ExitCode))"
        } finally { $p.Dispose() }
    }
    $runtime = Get-Content "$root\tool\runtime-manifest.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    $lock = Get-Content "$root\tool\antigravity-core.json" -Raw | ConvertFrom-Json
    Invoke-Managed '--codex --version' 0 ([regex]::Escape($runtime.version)+'(?![.0-9-])')
    Invoke-Managed '--antigravity --version' 0 ([regex]::Escape($lock.version)+'(?![.0-9-])')
    Invoke-Managed '--antigravity login --status' 1
    Invoke-Managed '--codex update' -1
    Invoke-Managed '--antigravity update' -1
    Invoke-Managed '--antigravity install' -1
    Start-Sleep -Milliseconds 800
    if ($watch.failed -contains $true) { throw 'Host observation incomplete' }
    if ($watch[0].events.Count -lt 2 -or @($watch[0].events | Where-Object { $_ -ne $canary }).Count -or
        @(Get-ChildItem -Force -LiteralPath $fake).Count) { throw 'Inherited path write or missed control' }
    foreach ($obs in $watch[1..2]) {
        $outside = @($obs.events | Where-Object { !$_.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase) })
        $product = @($outside | Where-Object { $_ -match '(?i)\\[.]?(codex|agy|antigravity|gemini|openai|ai-portable|playwright|ms-playwright|npm-cache|\.npm)([-. \\]|$)' })
        Write-Host "Host notifications (all processes) $($outside.Count), matching product paths $($product.Count)"
        if ($product.Count) { throw 'Product path changed outside package' }
    }
    foreach ($file in $runtime.files.psobject.Properties) {
        if ((Get-FileHash -LiteralPath (Join-Path $root $file.Name)).Hash -ne $file.Value.sha256) { throw 'Runtime drift' }
    }
    if ((Get-FileHash "$root\bin\agy.exe" -Algorithm SHA512).Hash -ne $lock.sha512) { throw 'Google runtime drift' }
    Write-Host 'PASS inherited paths, selected host directories and runtime integrity'
} finally {
    foreach ($probe in $watch) { $probe.Dispose() }
}
