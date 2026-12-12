#Requires -Version 5.1
function Sync-AntigravitySkills {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory=$true)][string]$Root,
        [Parameter(Mandatory=$true)][Alias('Home')][string]$ProfileHome
    )
    $package = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
    if ([IO.Path]::GetFullPath($Root) -ine $package -or
        [IO.Path]::GetFullPath($ProfileHome) -ine (Join-Path $package 'antigravity\home')) {
        throw 'Skill discovery requires the current package and its Google profile.'
    }
    $python = Join-Path $package 'tool\python\python.exe'
    $helper = Join-Path $package 'tool\antigravity-skills.py'
    foreach ($file in @($python, $helper)) {
        $chain = New-Object 'System.Collections.Generic.Stack[string]'
        $cursor = $file
        while ($cursor) {
            $chain.Push($cursor)
            $cursor = [IO.Path]::GetDirectoryName($cursor)
        }
        while ($chain.Count) {
            $current = $chain.Pop()
            $item = Get-Item -LiteralPath $current -Force -ErrorAction Stop
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
                ($item.PSObject.Properties['LinkType'] -and $item.LinkType) -or
                ($current -eq $file -and ($item.PSIsContainer -or ([string]$item.Mode).Contains('l')))) {
                throw "Linked skill launcher path: $current"
            }
        }
    }
    & $python -I -B -X utf8 $helper $ProfileHome
    if ($LASTEXITCODE -ne 0) { throw 'Antigravity skill discovery failed.' }
}
