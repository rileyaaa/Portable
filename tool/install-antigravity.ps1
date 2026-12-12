# Standalone Google CLI installer entry point for the portable launcher.
[CmdletBinding()]
param([switch]$Offline)
$ErrorActionPreference = 'Stop'
try {
    $helper = [IO.FileInfo]::new((Join-Path $PSScriptRoot 'antigravity-core.ps1'))
    $directory = $helper.Directory
    while ($directory) {
        if ([IO.File]::GetAttributes($directory.FullName) -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Antigravity installer directory traverses a reparse point.'
        }
        $directory = $directory.Parent
    }
    $attrs = [IO.File]::GetAttributes($helper.FullName)
    if ($attrs -band ([IO.FileAttributes]::ReparsePoint -bor [IO.FileAttributes]::Directory)) {
        throw 'Antigravity installer helper must be an ordinary file.'
    }
    . $helper.FullName
    [void](Resolve-AntigravityCore -Root $helper.Directory.Parent.FullName -Offline:$Offline)
    exit 0
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
