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

# Measure the real WinPS/.NET fallback paths on synthetic bytes only.
# Legacy GetString gets precisely the old zero-based payload; the direct
# GetChars overload receives the original buffer/range used by the importer.
function Get-Utf8FallbackObservation {
    param([byte[]]$Bytes,[int]$Offset,[switch]$Legacy)
    $strict = New-Object Text.UTF8Encoding($false,$true)
    $count = $Bytes.Length - $Offset
    try {
        if ($Legacy) {
            $payload = New-Object 'byte[]' $count
            [Array]::Copy($Bytes,$Offset,$payload,0,$count)
            [void]$strict.GetString($payload)
        } else {
            $chars = [char[]]::new($strict.GetMaxCharCount($count))
            [void]$strict.GetChars($Bytes,$Offset,$count,$chars,0)
        }
    } catch {
        $exception = $_.Exception
        $types = @()
        $index = $null
        $unknownLength = 0
        while ($null -ne $exception) {
            $types += $exception.GetType().FullName
            if ($exception -is [Text.DecoderFallbackException]) {
                $index = $exception.Index
                $unknownLength = $exception.BytesUnknown.Length
            }
            $exception = $exception.InnerException
        }
        if ($null -eq $index) {
            throw ('Expected decoder exception; types=' + ($types -join '>'))
        }
        return [pscustomobject]@{ Index=$index; UnknownLength=$unknownLength; Types=($types -join '>') }
    }
    throw 'Strict decoder accepted an invalid synthetic byte sequence.'
}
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
        $expectedHeader = [string][char]0x6D4B + [char]0x8BD5 + [char]::ConvertFromUtf32(0x1F600)
        $validText = ($first + '$env:CODEX_MODEL = "last-model"' + ('$env:PORTABLE_ATOMIC_TEST_HEADER = "' + $expectedHeader + '"')) -join [Environment]::NewLine
        $validBytes = $utf8.GetBytes($validText)
        $prefix = $utf8.GetBytes(($first -join [Environment]::NewLine) + [Environment]::NewLine + '# ')
        $unicodePrefix = [byte[]](@($prefix) + @($utf8.GetBytes(([string][char]0x6D4B + [char]0x8BD5))))
        $cases = @(
            @{ Label='original-gbk-pair'; Prefix=$prefix; Tail=[byte[]](0xB2,0xE2) }
            @{ Label='at-start'; Prefix=[byte[]]@(); Tail=[byte[]](0x80) }
            @{ Label='invalid-continuation'; Prefix=$unicodePrefix; Tail=[byte[]](0xE2,0x41) }
            @{ Label='truncated-2'; Prefix=$unicodePrefix; Tail=[byte[]](0xC2) }
            @{ Label='truncated-3'; Prefix=$unicodePrefix; Tail=[byte[]](0xE2,0x82) }
            @{ Label='truncated-4'; Prefix=$unicodePrefix; Tail=[byte[]](0xF0,0x9F,0x92) }
            @{ Label='overlong'; Prefix=$unicodePrefix; Tail=[byte[]](0xC0,0xAF) }
            @{ Label='surrogate'; Prefix=$unicodePrefix; Tail=[byte[]](0xED,0xA0,0x80) }
            @{ Label='out-of-range'; Prefix=$unicodePrefix; Tail=[byte[]](0xF4,0x90,0x80,0x80) }
        )
        $invalidCount = 0
        foreach ($bom in @($false,$true)) {
            $preamble = @(if ($bom) { 0xEF; 0xBB; 0xBF })
            foreach ($case in $cases) {
                $bad = [byte[]](@($preamble) + @($case.Prefix) + @($case.Tail))
                $expectedOffset = $preamble.Count + $case.Prefix.Length
                if ($preset -ceq 'env.ps1') {
                    $legacy = Get-Utf8FallbackObservation -Bytes $bad -Offset $preamble.Count -Legacy
                    $direct = Get-Utf8FallbackObservation -Bytes $bad -Offset $preamble.Count
                    Write-Output ('UTF8_FALLBACK case={0} bom={1} expected={2} legacy_index={3} legacy_length={4} legacy_types={5} direct_index={6} direct_length={7} direct_types={8}' -f $case.Label,$preamble.Count,$expectedOffset,$legacy.Index,$legacy.UnknownLength,$legacy.Types,$direct.Index,$direct.UnknownLength,$direct.Types)
                    if (($preamble.Count + $direct.Index) -ne $expectedOffset) {
                        throw ('Direct decoder offset mismatch: case={0} expected={1} actual={2}' -f $case.Label,$expectedOffset,($preamble.Count+$direct.Index))
                    }
                }
                [IO.File]::WriteAllBytes($local,$bad)
                $actualOffset = -1
                $caughtType = 'none'
                try { Import-CodexPortableLocalEnv -Path $local } catch {
                    $caughtType = $_.Exception.GetType().FullName
                    if ($_.Exception.Message -cmatch '^env\.local\.ps1 invalid UTF-8 encoding at byte offset ([0-9]+) \(zero-based\); expected UTF-8 with or without BOM\. Input omitted\.$') {
                        $actualOffset = [int]$Matches[1]
                    }
                }
                if ($actualOffset -ne $expectedOffset -or -not $script:CodexPortableAutoModelInstructions) {
                    throw ('Invalid UTF-8 offset/atomicity mismatch: case={0} bom={1} expected={2} actual={3} exception={4}' -f $case.Label,$preamble.Count,$expectedOffset,$actualOffset,$caughtType)
                }
                foreach ($key in $names) {
                    if ([Environment]::GetEnvironmentVariable($key, [EnvironmentVariableTarget]::Process) -cne $baseline[$key]) { throw 'Invalid encoding partially changed environment.' }
                }
                $invalidCount++
            }
            # Empty input (including BOM-only) is valid and applies nothing.
            [IO.File]::WriteAllBytes($local,[byte[]]$preamble)
            Import-CodexPortableLocalEnv -Path $local
            if (-not $script:CodexPortableAutoModelInstructions) { throw 'Empty local-env changed model instruction state.' }
            foreach ($key in $names) {
                if ([Environment]::GetEnvironmentVariable($key, [EnvironmentVariableTarget]::Process) -cne $baseline[$key]) { throw 'Empty local-env changed environment.' }
            }
        }
        if ($invalidCount -ne 18) { throw 'Incomplete UTF-8 negative cases.' }
        foreach ($bom in @($false,$true)) {
            $preamble = @(if ($bom) { 0xEF; 0xBB; 0xBF })
            [IO.File]::WriteAllBytes($local,[byte[]](@($preamble) + @($validBytes)))
            Import-CodexPortableLocalEnv -Path $local
            if ($env:CODEX_MODEL -cne 'last-model' -or $env:CODEX_MODEL_INSTRUCTIONS_FILE -cne 'staged-path' -or
                $env:PORTABLE_ATOMIC_TEST_HEADER -cne $expectedHeader -or $script:CodexPortableAutoModelInstructions) {
                throw 'Valid full UTF-8 data did not apply in source order.'
            }
        }
        Write-Output ('LOCAL_ENV_ATOMIC=PASS late-protected/unknown/syntax=3 invalid_utf8_offsets=18 empty_utf8=2 valid_utf8=2 preset=' + $preset)
    }
} finally {
    foreach ($key in $names) { [Environment]::SetEnvironmentVariable($key, $original[$key], [EnvironmentVariableTarget]::Process) }
    Remove-AutomationSession -Root $root -Path $owned
}
