# One invocation selects exactly one adapter. No provider state or lock here.
$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules')
$ErrorActionPreference = 'Stop'
$forward = @($args)
$picker = ($forward.Count -eq 0)
$provider = 'codex'
if ($picker) {
    do {
        Write-Host "`n========== AI Portable =========="
        Write-Host '[1] OpenAI Codex'
        Write-Host '[2] Google Antigravity'
        Write-Host '[0] 退出'
        $answer = Read-Host '请选择'
        if ($null -eq $answer -or $answer -eq '0') { exit 0 }
    } until ($answer -in @('1','2'))
    if ($answer -eq '2') { $provider = 'antigravity' }
} elseif ($forward[0] -in @('--codex','--antigravity')) {
    $provider = $forward[0].Substring(2).ToLowerInvariant()
    $forward = @($forward | Select-Object -Skip 1)
}
$adapter = Join-Path $PSScriptRoot "run-$provider.ps1"
$item = Get-Item -LiteralPath $adapter -Force
if ($item.PSIsContainer -or $item.LinkType -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    ([string]$item.Mode).Contains('l')) { throw 'Unsafe AI adapter.' }
$global:LASTEXITCODE = 0
& $adapter @forward
if ($LASTEXITCODE -eq 80 -and !$picker -and !$forward.Count) { exit 0 }
exit $LASTEXITCODE
