#Requires -Version 5.1
# Execute the real parser from each preset, without executing unrelated preset
# initialization or accessing any personal env.local.ps1.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'tool/automation/portable-automation.ps1')
$owned = New-AutomationDirectory -Root $root -Path (Join-Path $root ('tmp/local-env-atomic-' + [Guid]::NewGuid().ToString('N')))
$local = Join-Path $owned 'env.local.ps1'
$names = @('CODEX_MODEL','CODEX_MODEL_INSTRUCTIONS_FILE','PORTABLE_ATOMIC_TEST_HEADER','PATH','CODEX_ATOMIC_UNAPPROVED')
$original = @{}
foreach ($key in $names) { $original[$key] = [Environment]::GetEnvironmentVariable($key, [EnvironmentVariableTarget]::Process) }
$utf8 = New-Object Text.UTF8Encoding($false)
$common = 'Version_History/' + [string][char]0x5e38 + [char]0x7528 + [char]0x6a21 + [char]0x5f0f
$suffix = [string][char]0x4e13 + [char]0x7528 + [char]0x5305 + '-env.ps1'
$presets = @('env.ps1', ($common + $suffix), ('Version_History/YOLO mode' + $suffix))
try {
    foreach ($preset in $presets) {
        $tokens = $null; $errors = $null
        $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $root $preset), [ref]$tokens, [ref]$errors)
        $fn = @($ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -ceq 'Import-CodexPortableLocalEnv'}, $true))
        if ($errors.Count -or $fn.Count -ne 1) { throw 'Cannot read real local-env importer.' }
        . ([scriptblock]::Create($fn[0].Extent.Text))
        $env:CODEX_MODEL = 'before-model'
        $env:CODEX_MODEL_INSTRUCTIONS_FILE = 'before-instructions'
        [Environment]::SetEnvironmentVariable('PORTABLE_ATOMIC_TEST_HEADER', $null, [EnvironmentVariableTarget]::Process)
        $script:CodexPortableAutoModelInstructions = $true
        $baseline = @{}
        foreach ($key in $names) { $baseline[$key] = [Environment]::GetEnvironmentVariable($key, [EnvironmentVariableTarget]::Process) }
        $first = @('$env:CODEX_MODEL = "staged-model"', '$env:CODEX_MODEL_INSTRUCTIONS_FILE = "staged-path"',
                   '$env:PORTABLE_ATOMIC_TEST_HEADER = "staged-custom"')
        foreach ($last in @('$env:PATH = "forbidden"', '$env:CODEX_ATOMIC_UNAPPROVED = "forbidden"',
                            '$env:CODEX_MODEL = "bad"; Write-Output "not-data"')) {
            [IO.File]::WriteAllLines($local, [string[]]($first + $last), $utf8)
            $rejected = $false
            try { Import-CodexPortableLocalEnv -Path $local } catch { $rejected = $true }
            if (-not $rejected -or -not $script:CodexPortableAutoModelInstructions) { throw 'Late invalid data was not rejected atomically.' }
            foreach ($key in $names) {
                if ([Environment]::GetEnvironmentVariable($key, [EnvironmentVariableTarget]::Process) -cne $baseline[$key]) {
                    throw ('Partial environment mutation: ' + $key)
                }
            }
        }
        [IO.File]::WriteAllLines($local, [string[]]($first + '$env:CODEX_MODEL = "last-model"'), $utf8)
        Import-CodexPortableLocalEnv -Path $local
        if ($env:CODEX_MODEL -cne 'last-model' -or $env:CODEX_MODEL_INSTRUCTIONS_FILE -cne 'staged-path' -or
            $env:PORTABLE_ATOMIC_TEST_HEADER -cne 'staged-custom' -or $script:CodexPortableAutoModelInstructions) {
            throw 'Valid full local-env data did not apply in source order.'
        }
        Write-Output ('LOCAL_ENV_ATOMIC=PASS late-protected/unknown/syntax=3 valid=1 preset=' + $preset)
    }
} finally {
    foreach ($key in $names) { [Environment]::SetEnvironmentVariable($key, $original[$key], [EnvironmentVariableTarget]::Process) }
    Remove-AutomationSession -Root $root -Path $owned
}
