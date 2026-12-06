#Requires -Version 5.1
# Execute production early-startup ordering with owned synthetic settings only.
$ErrorActionPreference = 'Stop'
$SourceRoot = Split-Path -Parent $PSScriptRoot
$Source = [IO.File]::ReadAllText((Join-Path $SourceRoot 'run-codex.ps1'))
$Tokens=$null; $Errors=$null
$Ast=[Management.Automation.Language.Parser]::ParseInput($Source,[ref]$Tokens,[ref]$Errors)
if ($Errors.Count) { throw 'Launcher must parse before migration testing.' }
foreach ($Name in @('ConvertFrom-PortableExtensionTomlResponse','Get-PersistableCodexExtensionToml','Initialize-PortableExtensionStore','Get-PortableExtensionCommandNamespace')) {
    $Defs=@($Ast.FindAll({param($Node) $Node -is [Management.Automation.Language.FunctionDefinitionAst]},$true)|Where-Object{$_.Name -ceq $Name})
    if ($Defs.Count -ne 1) { throw ('Expected one production function: ' + $Name) }
    . ([scriptblock]::Create($Defs[0].Extent.Text))
}
$Begin=$Source.IndexOf('$GeneratedConfigPath = Join-Path')
$End=$Source.IndexOf('# Windows /',$Begin)
if ($Begin -lt 0 -or $End -le $Begin) { throw 'Unexpected production startup section.' }
$Startup=[scriptblock]::Create($Source.Substring($Begin,$End-$Begin))
. (Join-Path $SourceRoot 'tool/automation/portable-automation.ps1')
[void](New-AutomationDirectory -Root $SourceRoot -Path (Join-Path $SourceRoot 'tmp'))
$Owned=New-AutomationDirectory -Root $SourceRoot -Path (Join-Path $SourceRoot ('tmp/extension-migration-test-'+[Guid]::NewGuid().ToString('N')))
$OldHome=$env:CODEX_HOME
$Utf8=New-Object Text.UTF8Encoding($false)
$Seed="[mcp_servers.saved]`ncommand = 'synthetic-never-executed'`n[plugins.'saved@local']`nenabled = false`n[features]`nplugins = true`n"
$script:Passed=0
function Check([bool]$Value,[string]$Message) { if (-not $Value) { throw $Message } }
function Rejected([scriptblock]$Body) { $Failed=$false; try { & $Body } catch { $Failed=$true }; Check $Failed 'Expected a rejected startup.' }
function Assert-PortablePath($Name,$Path) {
    [void](Assert-AutomationPath -Root $Root -Path $Path -Directory:([IO.Directory]::Exists($Path)) -MayNotExist)
    if ($script:FailStage -and $Name -eq 'extension migration staging') { throw 'Synthetic staging failure.' }
    if ($script:CommitCollision -and $Name -eq 'extension store commit') {
        [IO.File]::WriteAllText($Path,'SYNTHETIC CONCURRENT OWNER',$Utf8)
    }
}
# Keep the exact production PowerShell projection function, but use the actual
# source-root Python in the isolated fixture (the fixture intentionally has no runtime).
function Invoke-PortableExtensionToml {
    param([AllowEmptyString()][string]$Text, [AllowEmptyCollection()][string[]]$Namespaces, [switch]$ProjectionOnly)
    $python = Join-Path $SourceRoot 'tool/python/python.exe'
    $helper = Join-Path $SourceRoot 'tool/portable-extension-toml.py'
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Text))
    $options = @($Namespaces)
    if ($ProjectionOnly) { $options = @('--projection-only') + $options }
    $result = @($encoded | & $python -I -B $helper @options)
    $exitCode = $LASTEXITCODE
    return (ConvertFrom-PortableExtensionTomlResponse -Response $result -ExitCode $exitCode)
}
function Assert-PortableRegularInputFile($Name,$Path) {
    [void](Assert-AutomationPath -Root $Root -Path $Path)
}
function Case([string]$Name,[scriptblock]$Body) {
    $Root=New-AutomationDirectory -Root $SourceRoot -Path (Join-Path $Owned ('case-'+$script:Passed))
    $FixtureHome=New-AutomationDirectory -Root $SourceRoot -Path (Join-Path $Root 'home')
    $Tmp=New-AutomationDirectory -Root $SourceRoot -Path (Join-Path $Root 'tmp')
    $env:CODEX_HOME=$FixtureHome
    $Config=Join-Path $FixtureHome 'config.toml'; $Store=Join-Path $FixtureHome 'portable-extensions.toml'
    $script:FailStage=$false; $script:CommitCollision=$false
    & $Body
    Check (@(Get-ChildItem -LiteralPath $Tmp -Force).Count -eq 0) 'Migration left staging material.'
    $script:Passed++
    Write-Output ('PASS '+$Name)
}
try {
    Case 'legacy settings are durable before a later command rejection' {
        # Bind the original native pipeline to its exact synthetic fixture,
        # proving whether WinPS prepended a BOM without logging configuration.
        $wirePython = Join-Path $SourceRoot 'tool/python/python.exe'
        $wireProbe = Join-Path $SourceRoot 'tests/test_portable_extension_toml.py'
        [void](Assert-AutomationPath -Root $SourceRoot -Path $wirePython)
        [void](Assert-AutomationPath -Root $SourceRoot -Path $wireProbe)
        $wire = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Seed))
        $wireOptions = @('mcp_servers','plugins')
        $wireReceipt = $wire | & $wirePython -I -B $wireProbe --native-wire-probe @wireOptions
        $wireExit = $LASTEXITCODE
        if ([string]$wireReceipt -cnotmatch '^R4_EXTENSION_WIRE=(PASS|FAIL) bom=[01] legacy_base64_reject=[01] argv_ok=[01] wire_ok=[01]$') {
            throw 'Unexpected extension transport receipt.'
        }
        Write-Output ([string]$wireReceipt)
        Check (($wireExit -eq 0) -and ([string]$wireReceipt -cmatch '^R4_EXTENSION_WIRE=PASS bom=([01]) legacy_base64_reject=\1 argv_ok=1 wire_ok=1$')) 'Original extension fixture wire or arguments differ.'
        [IO.File]::WriteAllText($Config,$Seed,$Utf8)
        . $Startup
        Check (-not (Test-Path -LiteralPath $Config)) 'Stale generated config was not removed.'
        $Saved=[IO.File]::ReadAllText($Store)
        Check ($Saved.Contains('[mcp_servers.saved]') -and $Saved.Contains('saved@local') -and -not $Saved.Contains('[features]')) 'Migration lost extensions or retained forbidden settings.'
        Rejected { $null=Get-PortableExtensionCommandNamespace -Command mcp -AllowedNamespaces @() }
        . $Startup
        Check ($PreservedExtensionToml -ceq $Saved) 'Retry lost migrated settings.'
        Check ([IO.File]::ReadAllText($Store) -ceq $Saved) 'Retry rewrote the persistent store.'
    }
    Case 'existing durable bytes win over stale generated settings' {
        $Saved="# keep user comment`r`n[plugins.'original@local']`r`nenabled = false`r`n"
        [IO.File]::WriteAllText($Store,$Saved,$Utf8)
        [IO.File]::WriteAllText($Config,$Seed,$Utf8)
        . $Startup
        Check ([IO.File]::ReadAllText($Store) -ceq $Saved) 'Startup rewrote durable bytes.'
        Check ($PreservedExtensionToml.Contains('original@local') -and -not $PreservedExtensionToml.Contains('[mcp_servers.saved]')) 'Stale settings overrode the sidecar.'
    }
    Case 'empty durable store prevents legacy resurrection' {
        [IO.File]::WriteAllText($Store,'',$Utf8)
        [IO.File]::WriteAllText($Config,$Seed,$Utf8)
        . $Startup
        Check ($PreservedExtensionToml -ceq '' -and (Get-Item -LiteralPath $Store).Length -eq 0) 'Deleted settings were resurrected.'
    }
    Case 'explicit empty response and fail-closed response framing under strict mode' {
        & {
            Set-StrictMode -Version Latest
            $empty = Invoke-PortableExtensionToml -Text '' -Namespaces @('plugins')
            Check ($empty -is [string] -and $empty.Length -eq 0) 'Empty TOML did not produce a distinct successful empty string.'
            $filtered = Invoke-PortableExtensionToml -Text $Seed -Namespaces @()
            Check ($filtered -is [string] -and $filtered.Length -eq 0) 'Empty namespace selection did not produce a distinct successful empty string.'
            $value = ConvertFrom-PortableExtensionTomlResponse -Response @('R4_EXTENSION_OK:Zg==') -ExitCode 0
            Check ($value -is [string] -and $value -ceq 'f') 'Singleton response decoding changed.'
            $missing = 'Extension TOML response missing or malformed; original configuration retained.'
            $invalid = 'Extension TOML response invalid; original configuration retained.'
            $failed = 'Extension TOML parsing failed; original configuration retained.'
            foreach ($bad in @(
                @{Response=$null; ExitCode=0; Expected=$missing},
                @{Response=@(); ExitCode=0; Expected=$missing},
                @{Response=''; ExitCode=0; Expected=$missing},
                @{Response=@('R4_EXTENSION_OK:','R4_EXTENSION_OK:'); ExitCode=0; Expected=$missing},
                @{Response='unframed'; ExitCode=0; Expected=$missing},
                @{Response='R4_EXTENSION_OK:Zg='; ExitCode=0; Expected=$invalid},
                @{Response='R4_EXTENSION_OK:Zh=='; ExitCode=0; Expected=$invalid},
                @{Response='R4_EXTENSION_OK:/w=='; ExitCode=0; Expected=$invalid},
                @{Response='R4_EXTENSION_OK:'; ExitCode=1; Expected=$failed}
            )) {
                $rejected = $false
                try { $null = ConvertFrom-PortableExtensionTomlResponse -Response $bad.Response -ExitCode $bad.ExitCode }
                catch { $rejected = $_.Exception.Message -ceq $bad.Expected }
                Check $rejected 'Invalid response was accepted or did not reach the expected rejection.'
            }
            Write-Output 'R4_EXTENSION_RESPONSE=PASS empty=2 singleton=1 negatives=9 strict_mode=true'
        }
    }
    Case 'fresh and extension-free configurations need no store' {
        . $Startup
        Check (-not (Test-Path -LiteralPath $Store)) 'Fresh startup created unnecessary store.'
        [IO.File]::WriteAllText($Config,"model = 'synthetic'`n",$Utf8)
        . $Startup
        Check (-not (Test-Path -LiteralPath $Store) -and -not (Test-Path -LiteralPath $Config)) 'Extension-free startup failed.'
    }
    Case 'staging failure keeps the only source for retry' {
        [IO.File]::WriteAllText($Config,$Seed,$Utf8)
        $script:FailStage=$true
        Rejected { . $Startup }
        Check ([IO.File]::ReadAllText($Config) -ceq $Seed) 'Failure discarded legacy config.'
        Check (-not (Test-Path -LiteralPath $Store)) 'Failure created partial persistent data.'
    }
    Case 'commit collision preserves both original and new destination' {
        [IO.File]::WriteAllText($Config,$Seed,$Utf8)
        $script:CommitCollision=$true
        Rejected { . $Startup }
        Check ([IO.File]::ReadAllText($Config) -ceq $Seed) 'Commit failure removed the source.'
        Check ([IO.File]::ReadAllText($Store) -ceq 'SYNTHETIC CONCURRENT OWNER') 'Commit overwrote another destination.'
    }
    Case 'invalid store type is rejected without discarding legacy input' {
        [IO.File]::WriteAllText($Config,$Seed,$Utf8)
        [void][IO.Directory]::CreateDirectory($Store)
        Rejected { . $Startup }
        Check ([IO.File]::ReadAllText($Config) -ceq $Seed) 'Invalid store type discarded source.'
    }
    Case 'hardlinked legacy config is refused before migration' {
        $Target=Join-Path $FixtureHome 'synthetic-target.toml'
        [IO.File]::WriteAllText($Target,$Seed,$Utf8)
        [void](New-Item -ItemType HardLink -Path $Config -Target $Target)
        try {
            Rejected { . $Startup }
            Check (-not (Test-Path -LiteralPath $Store)) 'Linked source was migrated.'
            Check ([IO.File]::ReadAllText($Target) -ceq $Seed) 'Linked target changed.'
        } finally { [IO.File]::Delete($Config) }
    }
    Case 'cleanup recovery precedes bootstrap' {
        $Recovery = Join-Path $FixtureHome 'portable-extensions.legacy.toml'
        [IO.File]::WriteAllText($Recovery,$Seed,$Utf8)
        [IO.File]::WriteAllText($Config,"sandbox_mode = 'read-only'",$Utf8)
        . $Startup
        Check ([IO.File]::ReadAllText($Store).Contains('[mcp_servers.saved]')) 'Cleanup recovery was not migrated.'
        Check (-not (Test-Path -LiteralPath $Recovery)) 'Committed recovery was not retired.'
    }
    Case 'malformed legacy TOML cannot become an empty migration' {
        $Broken = '[mcp_servers.incomplete'
        [IO.File]::WriteAllText($Config,$Broken,$Utf8)
        Rejected { . $Startup }
        Check ([IO.File]::ReadAllText($Config) -ceq $Broken) 'Malformed input was discarded.'
        Check (-not (Test-Path -LiteralPath $Store)) 'Malformed input became an empty store.'
    }
    Write-Output ("$script:Passed production legacy-extension migration groups passed; synthetic inputs only.")
} finally {
    $env:CODEX_HOME=$OldHome
    Remove-AutomationSession -Root $SourceRoot -Path $Owned
}
