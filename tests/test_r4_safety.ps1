#Requires -Version 5.1
# r4 destructive-action regressions. Real shipped BAT/PS1, isolated synthetic
# files; the only login code replaced in the owned fixture is HTTP transport.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'tool/automation/portable-automation.ps1')
[void](New-AutomationDirectory -Root $root -Path (Join-Path $root 'tmp'))
$owned = New-AutomationDirectory -Root $root -Path (Join-Path $root ('tmp/r4-safety-' + [Guid]::NewGuid().ToString('N')))
$cwd = $owned
$utf8 = New-Object Text.UTF8Encoding($false)
$utf8bom = New-Object Text.UTF8Encoding($true)
$trustedCmd = Join-Path ([Environment]::SystemDirectory) 'cmd.exe'
$tokens = $null; $errors = $null
$smokeAst = [Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'test_launcher_smoke.ps1'),[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'Launcher harness parse failed' }
foreach ($name in @('Invoke-OwnedSmokeProcess','New-OwnedCmdSmokeStartInfo','Set-AsciiSmokeInput')) {
    $nodes = @($smokeAst.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.FunctionDefinitionAst] -and $_.Name -ceq $name })
    if ($nodes.Count -ne 1) { throw 'Missing exact native process helper' }
    . ([scriptblock]::Create($nodes[0].Extent.Text))
}
function Assert-R4([bool]$Condition,[string]$Label) {
    if (-not $Condition) { throw ('R4 safety assertion failed: ' + $Label) }
}
function Copy-R4Exact([string]$Package,[string]$Relative) {
    $source = Assert-AutomationPath -Root $root -Path (Join-Path $root $Relative)
    $target = Join-Path $Package $Relative
    [void](New-AutomationDirectory -Root $root -Path (Split-Path -Parent $target))
    Copy-Item -LiteralPath $source -Destination $target
    Assert-R4 ((Get-FileHash -LiteralPath $source).Hash -ceq (Get-FileHash -LiteralPath $target).Hash) 'exact fixture source bytes'
}
function Invoke-R4Bat([string]$Package,[string]$Name,[string]$Arguments,[string]$InputLine='') {
    $start = New-OwnedCmdSmokeStartInfo
    $start.WorkingDirectory = $cwd
    $bat = Join-Path $Package $Name
    $redirect = ''
    if ($InputLine) {
        $inputPath = Join-Path $owned ('stdin-' + [Guid]::NewGuid().ToString('N') + '.txt')
        Set-AsciiSmokeInput $inputPath ($InputLine + [Environment]::NewLine)
        $redirect = ' < "' + $inputPath + '"'
    }
    $start.Arguments = '/d /s /c ""' + $bat + '" ' + $Arguments + $redirect + '"'
    $start.EnvironmentVariables['ERRORLEVEL'] = '99'
    return (Invoke-OwnedSmokeProcess -StartInfo $start)
}
function Get-R4TreeSnapshot([string]$Package) {
    Assert-AutomationTree -Root $Package -Path $Package
    return @(
        Get-ChildItem -LiteralPath $Package -Force -Recurse -ErrorAction Stop | ForEach-Object {
            [pscustomobject]@{
                Path = $_.FullName.Substring($Package.Length + 1)
                Kind = $(if ($_.PSIsContainer) {'directory'} else {'file'})
                Hash = $(if ($_.PSIsContainer) {''} else {(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash})
            }
        } | Sort-Object Path
    )
}
function New-R4CleanupFixture([string]$Label) {
    $package = New-AutomationDirectory -Root $root -Path (Join-Path $owned ('cleanup & ' + $Label))
    foreach ($name in @('清理缓存.bat','清理缓存.ps1','env.ps1','run-codex.ps1','tool/automation/portable-automation.ps1')) { Copy-R4Exact $package $name }
    [IO.File]::WriteAllText((Join-Path $package 'codex.exe'),'owned marker; never executable',$utf8)
    foreach ($name in @('work','cache')) { [void](New-AutomationDirectory -Root $root -Path (Join-Path $package $name)) }
    [IO.File]::WriteAllText((Join-Path $package 'work/project.txt'),'synthetic user project',$utf8)
    [IO.File]::WriteAllText((Join-Path $package 'cache/residue.txt'),'synthetic cache',$utf8)
    $initial = @(Get-R4TreeSnapshot $package)
    $expected = @('cache','cache\residue.txt','codex.exe','env.ps1','run-codex.ps1','tool','tool\automation',
                  'tool\automation\portable-automation.ps1','work','work\project.txt','清理缓存.bat','清理缓存.ps1')
    Assert-R4 ($initial.Count -eq $expected.Count -and @($initial | Where-Object {$_.Path -cnotin $expected}).Count -eq 0) 'sparse initial cleanup fixture'
    Write-Host ('R4_CLEANUP_INITIAL stage=' + $Label + ' paths=' + (ConvertTo-Json -InputObject @($initial.Path) -Compress))
    return $package
}
function Invoke-R4CleanupReadOnlyStage {
    param([string]$Package,[string]$Label,[string]$Arguments,[string]$InputLine='',[string]$RequiredMarker)
    $before = @(Get-R4TreeSnapshot $Package)
    $entryFailure = $null
    $output = ''
    try { $output = Invoke-R4Bat $Package '清理缓存.bat' $Arguments $InputLine }
    catch { $entryFailure = $_ }
    $after = @(Get-R4TreeSnapshot $Package)
    $added = @($after | Where-Object {$_.Path -cnotin @($before.Path)} | ForEach-Object {$_.Path})
    $removed = @($before | Where-Object {$_.Path -cnotin @($after.Path)} | ForEach-Object {$_.Path})
    $changed = @(foreach ($entry in $before) {
        $current = @($after | Where-Object {$_.Path -ceq $entry.Path})
        if ($current.Count -eq 1 -and ($current[0].Hash -cne $entry.Hash -or $current[0].Kind -cne $entry.Kind)) { $entry.Path }
    })
    # Preserve the existing two exact lock exceptions, never exempt scratch
    # directories or any new business path after either process exits.
    $business = @($added | Where-Object {$_ -cnotin @('.codex-portable.instance.lock','.codex-browser.instance.lock')})
    Write-Host ('R4_CLEANUP_DELTA stage=' + $Label + ' added=' + (ConvertTo-Json -InputObject $added -Compress) +
        ' removed=' + (ConvertTo-Json -InputObject $removed -Compress) + ' changed=' + (ConvertTo-Json -InputObject $changed -Compress) +
        ' business_added=' + (ConvertTo-Json -InputObject $business -Compress))
    Assert-R4 ($removed.Count -eq 0 -and $changed.Count -eq 0) ($Label + ' read-only stage changed existing paths or bytes')
    Assert-R4 ($business.Count -eq 0) ($Label + ' created business path, .keep or unreclaimed startup residue')
    if ($null -ne $entryFailure) { throw $entryFailure }
    Assert-R4 ($output -match ('(?m)^' + [regex]::Escape($RequiredMarker) + '\r?$')) ($Label + ' actual product result marker missing')
    if ($Label -like '*preview') { Assert-R4 ($output -match '----' -and $output -notmatch '(?m)^CLEANUP_CANCELLED\r?$') ($Label + ' actual preview plan') }
    if ($Label -like '*cancel') { Assert-R4 ($output -match '----' -and $output -notmatch '(?m)^CLEANUP_PREVIEW\r?$') ($Label + ' actual cancellation result') }
    foreach ($lock in @('.codex-portable.instance.lock','.codex-browser.instance.lock')) {
        Assert-R4 ([IO.File]::Exists((Join-Path $Package $lock))) ($Label + ' real coordination lock missing')
    }
}
function Test-R4Cleanup {
    # Old negative source is already pinned and observed in 47067181570 /
    # 144117266183: preflight alone created home-runtime/AppData/Local,
    # Roaming and tmp; -File added StartupProfileData-NonInteractive.
    # The legacy cancel's prompt was not captured; do not equate that with
    # cancellation failure or rerun it as a gate in front of current tests.
    Write-Host 'R4_LEGACY_STARTUP_EVIDENCE run=47067181570 job=144117266183 phase=preflight_and_entry legacy_cancel_prompt=NOT_CAPTURED'
    $previewPackage = New-R4CleanupFixture -Label 'current-preview'
    Invoke-R4CleanupReadOnlyStage -Package $previewPackage -Label 'current-preview' -Arguments '-WhatIf -CleanAll' -RequiredMarker 'CLEANUP_PREVIEW'
    $package = New-R4CleanupFixture -Label 'current-cancel'
    Invoke-R4CleanupReadOnlyStage -Package $package -Label 'current-cancel' -Arguments '-CleanWork' -InputLine 'n' -RequiredMarker 'CLEANUP_CANCELLED'
    $work = Join-Path $package 'work/project.txt'
    $cache = Join-Path $package 'cache/residue.txt'
    $workHash = (Get-FileHash -LiteralPath $work).Hash
    # Actual cleaner: persistent .npmrc and model instruction references must
    # survive even when the parent directory has no .keep. Legacy config is
    # retained byte-for-byte before bootstrap replacement.
    foreach ($leaf in @('home','home-runtime','cache/npm','cache/owned-nested')) {
        [void](New-AutomationDirectory -Root $package -Path (Join-Path $package $leaf))
    }
    $persisted = @('home/gpt5.5-unrestricted.md','home-runtime/.npmrc','cache/npm/global.npmrc','cache/owned-nested/instructions.md')
    foreach ($leaf in $persisted) { [IO.File]::WriteAllText((Join-Path $package $leaf),('synthetic:'+$leaf),$utf8) }
    [IO.File]::WriteAllText((Join-Path $package 'env.local.ps1'), '$env:CODEX_MODEL_INSTRUCTIONS_FILE = ''../cache/owned-nested/instructions.md''',$utf8)
    $legacy = "[mcp_servers.synthetic]`ncommand = 'never-executed'`n"
    [IO.File]::WriteAllText((Join-Path $package 'home/config.toml'),$legacy,$utf8)
    $null = Invoke-R4Bat $package '清理缓存.bat' '-Yes'
    Assert-R4 ([IO.File]::ReadAllText((Join-Path $package 'home/config.toml')) -ceq $legacy) 'default cleanup rewrote configuration'
    Assert-R4 ([IO.File]::ReadAllText($cache) -ceq 'synthetic cache') 'default cleanup deleted unknown cache content'
    $bytecode = Join-Path (New-AutomationDirectory -Root $root -Path (Join-Path $package 'cache/pycache')) 'sample.cpython-314.pyc'
    [IO.File]::WriteAllText($bytecode,'synthetic bytecode fixture',$utf8)
    $null = Invoke-R4Bat $package '清理缓存.bat' '-PreserveSkills -Yes'
    Assert-R4 (-not [IO.File]::Exists($bytecode) -and [IO.File]::Exists($cache)) 'preserve-only cleanup did not select just the recognized cache'
    Assert-R4 ([IO.File]::Exists($work) -and (Get-FileHash -LiteralPath $work).Hash -ceq $workHash) 'PreserveSkills authorized unrelated work deletion'
    $null = Invoke-R4Bat $package '清理缓存.bat' '-CleanAll -PreserveWork -Yes'
    Assert-R4 (-not [IO.File]::Exists($cache)) 'explicit reset retained the selected cache'
    foreach ($leaf in $persisted) {
        Assert-R4 ([IO.File]::ReadAllText((Join-Path $package $leaf)) -ceq ('synthetic:'+$leaf)) ('persistent configuration lost: '+$leaf)
    }
    Assert-R4 ([IO.File]::ReadAllText((Join-Path $package 'home/portable-extensions.legacy.toml')) -ceq $legacy) 'legacy extension source lost before migration'
    Assert-R4 ([IO.File]::ReadAllText((Join-Path $package 'home/config.toml')) -match 'sandbox_mode = "read-only"') 'safe bootstrap not restored'
    Assert-R4 ([IO.File]::Exists($work) -and (Get-FileHash -LiteralPath $work).Hash -ceq $workHash) 'PreserveWork did not shrink CleanAll'
    $null = Invoke-R4Bat $package '清理缓存.bat' '-CleanWork -Yes'
    Assert-R4 (-not [IO.File]::Exists($work)) 'explicit CleanWork did not remove owned project'
    Assert-R4 (@(Get-ChildItem -LiteralPath $package -Force | Where-Object {$_.Name -like '.codex-cleanup-startup-*'}).Count -eq 0) 'confirmed cleanup leaked startup residue'
    Write-Output 'R4_CLEANUP_SCOPE=PASS preview=1 cancel=1 no_business_creation=2 preserve_only=1 preserve_overrides_clean=1 explicit_work=1 scratch_reclaimed=5'
}
function Test-R4CleanupInputAndResidue {
    # Separate transport observation after the actual product gate. Same
    # exact BAT, trusted WinPS and ASCII-file stdin; only owned PS1 replaced.
    $package = New-R4CleanupFixture -Label 'readhost-control'
    $target = Join-Path $package '清理缓存.ps1'
    [IO.File]::WriteAllText($target,@'
param([switch]$CleanWork)
$ErrorActionPreference='Stop'
$scratch = $env:_CODEX_CLEANUP_STARTUP
if (-not $CleanWork -or -not $scratch -or
    [IO.Path]::GetDirectoryName($scratch) -cne $PSScriptRoot -or
    [IO.Path]::GetFileName($scratch) -notmatch '^\.codex-cleanup-startup-[0-9]+-[0-9]+-[0-9]+$' -or
    $env:USERPROFILE -cne $scratch -or $env:TEMP -cne $scratch -or
    $env:TMP -cne $scratch -or
    $env:LOCALAPPDATA -cne (Join-Path $scratch 'AppData\Local') -or
    $env:APPDATA -cne (Join-Path $scratch 'AppData\Roaming')) { throw 'Startup environment escaped owned scratch' }
foreach ($name in @('home-runtime','tmp','home','localappdata','appdata','programdata','sqlite','login_json','logs')) {
    if (Test-Path -LiteralPath (Join-Path $PSScriptRoot $name)) { throw ('Business path created before target entry: '+$name) }
}
$answer = Read-Host 'R4_READHOST_PROMPT [Y/N]'
if ($answer -cne 'n') { throw 'ASCII-file stdin did not arrive as exact n' }
[Console]::WriteLine(); [Console]::WriteLine('R4_READHOST_EXACT_N=PASS')
'@,$utf8)
    $before = @(Get-R4TreeSnapshot $package)
    $output = Invoke-R4Bat $package '清理缓存.bat' '-CleanWork' 'n'
    Assert-R4 ($output -match '(?m)^R4_READHOST_EXACT_N=PASS\r?$') 'real redirected Read-Host did not receive n'
    $after = @(Get-R4TreeSnapshot $package)
    Assert-R4 (($before.Path -join '|') -ceq ($after.Path -join '|') -and ($before.Hash -join '|') -ceq ($after.Hash -join '|')) 'startup-only input control changed package state'
    Write-Output ('R4_CLEANUP_INPUT=PASS exact_n=1 prompt_captured=' + [bool]($output -match 'R4_READHOST_PROMPT \[Y/N\]') + ' isolated_startup=1')
    # The new owned scratch must not become a general deletion allowlist.
    # An unrecognized ordinary file must be retained and surface exit 4.
    [IO.File]::WriteAllText($target,@'
param([switch]$WhatIf)
[IO.File]::WriteAllText((Join-Path $env:_CODEX_CLEANUP_STARTUP 'unexpected-owned.txt'),'synthetic')
'@,$utf8)
    $start = New-OwnedCmdSmokeStartInfo
    $start.WorkingDirectory = $cwd
    $start.Arguments = '/d /s /c ""' + (Join-Path $package '清理缓存.bat') + '" -WhatIf"'
    $output = Invoke-OwnedSmokeProcess -StartInfo $start -ExpectFailure -ExpectedExitCode 4
    $residual = @(Get-ChildItem -LiteralPath $package -Force -Directory | Where-Object {$_.Name -like '.codex-cleanup-startup-*'})
    Assert-R4 ($output -match 'CLEANUP_STARTUP_REMAINDER' -and $residual.Count -eq 1) 'unexpected scratch residue did not fail closed'
    $file = Join-Path $residual[0].FullName 'unexpected-owned.txt'
    Assert-R4 ([IO.File]::Exists($file) -and [IO.File]::ReadAllText($file) -ceq 'synthetic') 'unknown startup residue was deleted'
    Write-Output 'R4_CLEANUP_STARTUP_NEGATIVE=PASS unknown_retained=1 exit4=1'
}
function Test-R4LoginEntry {
    $package = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'login & paths')
    foreach ($name in @('检查login_json.bat','env.ps1','login-json.ps1')) { Copy-R4Exact $package $name }
    # env.ps1 resolves its own root by codex.exe + env.ps1. Without this
    # owned marker it walks up to the source checkout/extraction, ignores
    # our env.local.ps1, and can load an unrelated local configuration.
    # Get-CodexClientVersion only hashes the marker; never execute it.
    [IO.File]::WriteAllText((Join-Path $package 'codex.exe'),'owned login root marker; never executable',$utf8)
    $login = New-AutomationDirectory -Root $root -Path (Join-Path $package 'login_json')
    [IO.File]::WriteAllText((Join-Path $package 'env.local.ps1'),'$env:CODEX_LOGIN_JSON_PROXY_MODE = "direct"',$utf8)
    $fixtures = [ordered]@{
        '01-refresh-ok.json'='{"account_id":"owned-ok","refresh_token":"synthetic-refresh-ok"}'
        '02-refresh-empty.json'='{"account_id":"owned-empty","refresh_token":"synthetic-refresh-empty"}'
        '03-refresh-generic.json'='{"account_id":"owned-generic","refresh_token":"synthetic-refresh-generic"}'
        '04-model401.json'='{"account_id":"owned-model","access_token":"synthetic-model401","refresh_token":"synthetic-do-not-refresh"}'
        '05-permanent.json'='{"account_id":"owned-permanent","refresh_token":"synthetic-permanent"}'
        '06-prune-ok.json'='{"credentials":[{"account_id":"owned-prune","refresh_token":"synthetic-permanent"},{"account_id":"owned-sibling-06","access_token":"synthetic-model-ok"}]}'
        '07-revision.json'='{"credentials":[{"account_id":"owned-stale-revision","refresh_token":"synthetic-stale-revision"},{"account_id":"owned-sibling-07","access_token":"synthetic-model-ok"}],"note":"original"}'
        '08-identity.json'='{"credentials":[{"account_id":"owned-stale-identity","refresh_token":"synthetic-stale-identity"},{"account_id":"owned-sibling-08","access_token":"synthetic-model-ok"}]}'
        '09-model-after-refresh.json'='{"account_id":"owned-model-after","access_token":"synthetic-model-expired","refresh_token":"synthetic-refresh-after"}'
    }
    foreach ($name in $fixtures.Keys) { [IO.File]::WriteAllText((Join-Path $login $name),$fixtures[$name],$utf8) }
    $retained = @{}
    foreach ($name in @('02-refresh-empty.json','03-refresh-generic.json','04-model401.json')) { $retained[$name] = (Get-FileHash -LiteralPath (Join-Path $login $name)).Hash }
    $report = Join-Path $login 'login_json_report.csv'
    [IO.File]::WriteAllText($report,'synthetic previous complete report',$utf8)
    $target = Join-Path $package 'login-json.ps1'
    $source = [IO.File]::ReadAllText($target)
    $t = $null; $e = $null
    $ast = [Management.Automation.Language.Parser]::ParseInput($source,[ref]$t,[ref]$e)
    Assert-R4 ($e.Count -eq 0) 'login source parse'
    $nodes = @($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.FunctionDefinitionAst] -and $_.Name -ceq 'Invoke-JsonHttpAttempt' })
    Assert-R4 ($nodes.Count -eq 1) 'one exact HTTP mock seam'
    $mock = @'
function Invoke-JsonHttpAttempt {
    param([string]$Method,[string]$Url,[hashtable]$Headers=@{},$Body=$null,[int]$TimeoutSec=45,[string]$ProxyUrl='')
    Assert-AllowedLoginJsonRequest $Method $Url $Headers $Body $TimeoutSec $ProxyUrl
    if ($ProxyUrl -or (Get-LoginJsonProxyMode) -cne 'direct' -or
        $Script:CodexPortableRoot -cne $Root -or $env:CODEX_INSTALL_DIR -cne $Root -or
        $env:CODEX_PROXY_ENABLED -cne 'false') {
        throw 'Unexpected route or configuration root in synthetic fixture'
    }
    # Only these synthetic endpoint/method/account combinations may be
    # answered. This replacement never delegates to the original transport.
    # Record fixed case labels only, never Authorization or token values.
    $formal = Join-Path $LoginDir 'login_json_report.csv'
    $trace = Join-Path $Root 'tmp/r4-mock-trace.txt'
    $case = ''
    if ([IO.File]::ReadAllText($formal) -cne 'synthetic previous complete report') { throw 'Incomplete scan overwrote previous complete CSV' }
    $status = 200; $responseBody = ''; $json = $null
    if ($Method -ceq 'POST' -and $Url -ceq 'https://auth.openai.com/oauth/token' -and
        $Body.grant_type -ceq 'refresh_token') {
        switch -CaseSensitive ([string]$Body.refresh_token) {
            'synthetic-refresh-ok' { $case='R01'; $json = [pscustomobject]@{access_token='synthetic-model-ok';refresh_token='synthetic-rotated-ok'} }
            'synthetic-refresh-empty' {
                $case='R02'
                if (-not [IO.File]::Exists($formal + '.partial')) { throw 'Progress did not write partial report' }
                $partial = @(Import-Csv -LiteralPath ($formal + '.partial') -Encoding UTF8)
                if ($partial.Count -ne 1 -or $partial[0].'账号ID' -cne 'owned-ok' -or $partial[0].'状态' -cne 'VALID') {
                    throw 'Partial report did not contain the exact completed first credential'
                }
                $status=401
            }
            'synthetic-refresh-generic' { $case='R03'; $status=401; $responseBody='{"error":"unauthorized"}' }
            'synthetic-permanent' { $case='RP'; $status=400; $responseBody='{"error":"invalid_grant"}' }
            'synthetic-stale-revision' {
                $case='R07'
                $p = Join-Path $LoginDir '07-revision.json'
                $changed = [IO.File]::ReadAllText($p) | ConvertFrom-Json
                if ($changed.note -ceq 'original') {
                    $changed.note = 'externally edited'
                    Write-Utf8JsonFile -Path $p -InputObject $changed
                }
                $status=400; $responseBody='{"error":"invalid_grant"}'
            }
            'synthetic-stale-identity' {
                $case='R08'
                $p = Join-Path $LoginDir '08-identity.json'
                $changed = [IO.File]::ReadAllText($p) | ConvertFrom-Json
                $changed.credentials[0] = [pscustomobject]@{account_id='owned-replacement';access_token='synthetic-model-ok'}
                Write-Utf8JsonFile -Path $p -InputObject $changed
                $status=400; $responseBody='{"error":{"code":"refresh_token_revoked"}}'
            }
            'synthetic-refresh-after' { $case='R09'; $json=[pscustomobject]@{access_token='synthetic-model401-after'} }
            default { throw 'Unexpected synthetic refresh request' }
        }
    } elseif ($Method -ceq 'GET' -and $Url -ceq 'https://chatgpt.com/backend-api/codex/models?client_version=0.0.0' -and $Headers['version'] -ceq '0.0.0') {
        $account = [string]$Headers['ChatGPT-Account-Id']
        switch -CaseSensitive ([string]$Headers.Authorization) {
            'Bearer synthetic-model-ok' {
                $case = switch -CaseSensitive ($account) {
                    'owned-ok' {'M01'}
                    'owned-sibling-06' {'M06'}
                    'owned-sibling-07' {'M07'}
                    'owned-sibling-08' {'M08'}
                    'owned-replacement' {'M08R'}
                    default {throw 'Unexpected synthetic valid model account'}
                }
                $json=[pscustomobject]@{models=@([pscustomobject]@{slug='synthetic-model'})}
            }
            'Bearer synthetic-model401' { if ($account -cne 'owned-model') { throw 'Unexpected synthetic 401 account' }; $case='M04'; $status=401; $responseBody='{"error":{"message":"invalid_grant"}}' }
            'Bearer synthetic-model-expired' { if ($account -cne 'owned-model-after') { throw 'Unexpected synthetic expired account' }; $case='M09E'; $status=401; $responseBody='{"error":{"code":"token_expired"}}' }
            'Bearer synthetic-model401-after' { if ($account -cne 'owned-model-after') { throw 'Unexpected synthetic post-refresh account' }; $case='M09'; $status=401 }
            default { throw 'Unexpected synthetic model request' }
        }
    } elseif ($Method -ceq 'GET' -and $Url -ceq 'https://chatgpt.com/backend-api/wham/usage' -and $Headers.Authorization -ceq 'Bearer synthetic-model-ok') {
        $case = switch -CaseSensitive ([string]$Headers['ChatGPT-Account-Id']) {
            'owned-ok' {'U01'}
            'owned-sibling-06' {'U06'}
            'owned-sibling-07' {'U07'}
            'owned-sibling-08' {'U08'}
            'owned-replacement' {'U08R'}
            default {throw 'Unexpected synthetic usage account'}
        }
        $json=[pscustomobject]@{rate_limit=[pscustomobject]@{allowed=$true}}
    } else { throw 'Unexpected synthetic endpoint' }
    if (-not $case) { throw 'Unclassified synthetic request' }
    [IO.File]::AppendAllText($trace,$case + [Environment]::NewLine,[Text.Encoding]::ASCII)
    return [pscustomobject]@{StatusCode=$status;Body=$responseBody;Json=$json;Error='';RequestNotSent=$false}
}
'@
    $node = $nodes[0].Extent
    $mockSource = $source.Substring(0,$node.StartOffset) + $mock + $source.Substring($node.EndOffset)
    [IO.File]::WriteAllText($target,$mockSource,$utf8bom)
    $t=$null; $e=$null
    [void][Management.Automation.Language.Parser]::ParseFile($target,[ref]$t,[ref]$e)
    Assert-R4 ($e.Count -eq 0) 'mocked entry parse'
    try { $output = Invoke-R4Bat $package '检查login_json.bat' '-NoProxyPrompt -Sequential -MaxFiles 0 -MaxCredentials 0' }
    catch { throw ($_.Exception.Message -replace 'synthetic-(?:refresh|model|rotated)-[A-Za-z0-9_-]+','[synthetic token omitted]') }
    # Do not echo the captured output: only fixed synthetic evidence markers.
    Assert-R4 ([regex]::Matches($output,'rescanning once').Count -eq 1 -and
        $output -match 'Checking 12 credential entries from 9 login JSON file\(s\) sequentially' -and
        $output -match 'Checking 10 credential entries from 8 login JSON file\(s\) sequentially' -and
        $output -notmatch 'synthetic-(refresh|model|rotated)-') '12-to-10 bounded actual rescan/no token output'
    # Account-specific request labels prove both scans reached every surviving
    # entry, two confirmed rejections did not replay, and neither stale entry
    # was pruned before the fresh scan. No request ever left the mock.
    $trace = @([IO.File]::ReadAllLines((Join-Path $package 'tmp/r4-mock-trace.txt')))
    $expectedTrace = @(
        'R01','M01','U01','R02','R03','M04','RP','RP','M06','U06',
        'R07','M07','U07','R08','M08','U08','M09E','R09','M09',
        'M01','U01','R02','R03','M04','M06','U06','R07','M07','U07',
        'M08R','U08R','M08','U08','M09'
    )
    if (($trace -join ',') -cne ($expectedTrace -join ',')) {
        throw ('R4 synthetic request order/count mismatch: labels=' + ($trace -join ','))
    }
    Write-Host 'R4_LOGIN_ROUTE=PASS mode=direct initial=12 rescan=10 mock_requests=34 external_requests=0'
    Assert-R4 (-not [IO.File]::Exists($report+'.partial')) 'complete scan did not retire partial CSV'
    $fresh = [IO.File]::ReadAllText((Join-Path $login '01-refresh-ok.json')) | ConvertFrom-Json
    Assert-R4 ($fresh.access_token -ceq 'synthetic-model-ok' -and $fresh.refresh_token -ceq 'synthetic-rotated-ok') 'refresh-only source did not recover and persist rotated token'
    foreach ($name in $retained.Keys) { Assert-R4 ((Get-FileHash -LiteralPath (Join-Path $login $name)).Hash -ceq $retained[$name]) 'ambiguous 401 source changed' }
    Assert-R4 (-not [IO.File]::Exists((Join-Path $login '05-permanent.json'))) 'explicit permanent rejection did not remove owned single entry'
    $good = [IO.File]::ReadAllText((Join-Path $login '06-prune-ok.json')) | ConvertFrom-Json
    Assert-R4 (@($good.credentials).Count -eq 1 -and $good.credentials[0].account_id -ceq 'owned-sibling-06') 'matching multi-entry proof did not prune exact entry'
    $rev = [IO.File]::ReadAllText((Join-Path $login '07-revision.json')) | ConvertFrom-Json
    $id = [IO.File]::ReadAllText((Join-Path $login '08-identity.json')) | ConvertFrom-Json
    Assert-R4 (@($rev.credentials).Count -eq 2 -and $rev.note -ceq 'externally edited') 'changed revision was pruned'
    Assert-R4 (@($id.credentials).Count -eq 2 -and $id.credentials[0].account_id -ceq 'owned-replacement') 'changed identity was pruned'
    $after = [IO.File]::ReadAllText((Join-Path $login '09-model-after-refresh.json')) | ConvertFrom-Json
    Assert-R4 ($after.access_token -ceq 'synthetic-model401-after') 'post-refresh 401 removed source'
    $rows = @(Import-Csv -LiteralPath $report -Encoding UTF8)
    $expectedRows = [ordered]@{
        '01-refresh-ok.json|0'=@('owned-ok','VALID','root')
        '02-refresh-empty.json|0'=@('owned-empty','ERROR_KEPT','root')
        '03-refresh-generic.json|0'=@('owned-generic','ERROR_KEPT','root')
        '04-model401.json|0'=@('owned-model','ERROR_KEPT','root')
        '06-prune-ok.json|0'=@('owned-sibling-06','VALID','credentials[0]')
        '07-revision.json#1|0'=@('owned-stale-revision','INVALID_KEPT','credentials[0]')
        '07-revision.json#2|1'=@('owned-sibling-07','VALID','credentials[1]')
        '08-identity.json#1|0'=@('owned-replacement','VALID','credentials[0]')
        '08-identity.json#2|1'=@('owned-sibling-08','VALID','credentials[1]')
        '09-model-after-refresh.json|0'=@('owned-model-after','ERROR_KEPT','root')
    }
    Assert-R4 ($rows.Count -eq $expectedRows.Count) 'completed CSV must contain exactly the ten surviving entries'
    $seen = @{}
    foreach ($row in $rows) {
        $key = $row.'文件名' + '|' + $row.'凭证序号'
        Assert-R4 ($expectedRows.Contains($key) -and -not $seen.ContainsKey($key)) ('unexpected or duplicate completed CSV row: ' + $key)
        $expected = $expectedRows[$key]
        Assert-R4 ($row.'账号ID' -ceq $expected[0] -and $row.'状态' -ceq $expected[1] -and $row.'来源' -ceq $expected[2]) ('incorrect CSV identity/status after rescan: ' + $key)
        $seen[$key] = $true
    }
    Assert-R4 (@(Get-ChildItem -LiteralPath $login -Force | Where-Object { $_.Name -like '.codex-csv-*' -or $_.Name -like '*.partial' }).Count -eq 0) 'completed report leaked partial or atomic staging files'
    $cache = [IO.File]::ReadAllText((Join-Path $login 'login_json_report.cache.json')) | ConvertFrom-Json
    Assert-R4 ($cache.cache_version -eq 5 -and $cache.complete -eq $true -and $cache.scan_limit -eq 0 -and $cache.credential_limit -eq 0 -and
        @($cache.files).Count -eq 8 -and @($cache.results).Count -eq 10) 'final cache scope does not match rescan'
    $seen = @{}
    foreach ($record in $cache.results) {
        $key = $record.File + '|' + $record.CredentialIndex
        Assert-R4 ($expectedRows.Contains($key) -and -not $seen.ContainsKey($key)) ('unexpected or duplicate cache row: ' + $key)
        $expected = $expectedRows[$key]
        Assert-R4 ($record.AccountId -ceq $expected[0] -and $record.Status -ceq $expected[1] -and $record.Source -ceq $expected[2]) ('incorrect cache identity/status after rescan: ' + $key)
        $seen[$key] = $true
    }
    foreach ($state in $cache.files) {
        $file = Get-Item -LiteralPath (Join-Path $login $state.file) -ErrorAction Stop
        Assert-R4 ($file.Length -eq [long]$state.length -and $file.LastWriteTimeUtc.ToString('o') -ceq [string]$state.last_write_utc -and
            $state.relative_path -ceq ('login_json\' + $file.Name)) 'cache metadata does not match retained source'
    }
    Assert-R4 (@($cache.results | Where-Object { $_.PSObject.Properties['FileRevision'] -or $_.PSObject.Properties['EntryIdentity'] -or $_.PSObject.Properties['Credential'] -or $_.PSObject.Properties['RescanRequired'] }).Count -eq 0) 'transient proof or credential persisted in cache'
    $forbidden = 'synthetic-(refresh|model|rotated)-'
    Assert-R4 ([IO.File]::ReadAllText($report) -notmatch $forbidden -and
        [IO.File]::ReadAllText((Join-Path $login 'login_json_report.cache.json')) -notmatch $forbidden) 'synthetic token leaked into report or cache'
    Write-Host 'R4_LOGIN_FINAL=PASS files=8 entries=10 valid=5 error_kept=4 invalid_kept=1 removed_single=1 removed_multi=1 exact_csv_cache_identity=10'
    Write-Output 'R4_LOGIN_ENTRY=PASS refresh_only=1 ambiguous_refresh=2 model_401=1 post_refresh_401=1 permanent_single=1 exact_prune=1 stale_revision=1 stale_identity=1 partial_then_atomic_final=1 actual_bat=1 mock_transport_only=1'
}
function Test-R4CacheAndIdentity {
    # Import real top-level function definitions only; no login initialization,
    # external HTTP, or selection of any account. All paths are owned fixture data.
    $fixtureRoot = New-AutomationDirectory -Root $root -Path (Join-Path $owned 'proof-cache')
    $Root = $fixtureRoot
    $LoginDir = New-AutomationDirectory -Root $root -Path (Join-Path $Root 'login_json')
    $ScanCachePath = Join-Path $LoginDir 'login_json_report.cache.json'
    $ScanCacheVersion=5; $ScanErrorCacheSeconds=60; $MaxFiles=0; $MaxCredentials=0
    $t=$null; $e=$null
    $ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path (Split-Path -Parent $PSScriptRoot) 'login-json.ps1'),[ref]$t,[ref]$e)
    Assert-R4 ($e.Count -eq 0) 'identity/cache production parse'
    foreach ($definition in @($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.FunctionDefinitionAst] })) {
        . ([scriptblock]::Create($definition.Extent.Text))
    }
    $path=Join-Path $LoginDir 'multi.json'
    [IO.File]::WriteAllText($path,'{"credentials":[{"account_id":"owned-a","refresh_token":"synthetic-a"},{"account_id":"owned-b","access_token":"synthetic-b"}]}',$utf8)
    $entries=@(Get-CredentialEntriesForFile -Path $path)
    Assert-R4 ($entries.Count -eq 2 -and -not $entries[0].LoadError) 'real revision proof entries'
    $row=New-ScanResult -Path $path -Entry $entries[0]
    $row.Status='INVALID_KEPT'
    $probe=ConvertTo-ResultRecord $row -IncludeSavedFileState
    Assert-R4 ($probe.FileRevision -ceq $row.FileRevision -and $probe.EntryIdentity -ceq $row.EntryIdentity) 'probe proof roundtrip'
    $row.EntryIdentity=('0'*64)
    $hash=(Get-FileHash -LiteralPath $path).Hash
    Assert-R4 ((Prune-InvalidCredentialEntries -Results @($row)) -eq 0 -and $row.RescanRequired -and (Get-FileHash -LiteralPath $path).Hash -ceq $hash) 'identity mismatch with exact revision must refuse pruning'
    $files=@(Get-LoginCredentialFiles)
    [void](Write-ScanCache -Results @($row) -ClientVersion 'synthetic' -ScannedFiles $files -ScanLimit 0 -CredentialLimit 0)
    Assert-R4 ($null -ne (Read-ScanCache -ClientVersion 'synthetic')) 'fresh ERROR_KEPT cache'
    $cache=[IO.File]::ReadAllText($ScanCachePath) | ConvertFrom-Json
    $cache.generated_at=[DateTimeOffset]::UtcNow.AddMinutes(-2).ToString('o')
    Write-Utf8JsonFile -Path $ScanCachePath -InputObject $cache
    Assert-R4 ($null -eq (Read-ScanCache -ClientVersion 'synthetic')) 'expired ERROR_KEPT cache must rescan'
    # CSV fallback must not bypass a retained-error refresh requirement.
    # First prove a valid legacy row can be read, then add a retained error.
    $valid = New-ScanResult -Path $path -Entry $entries[1]
    $valid.Status='VALID'; $valid.Quota='HAS_QUOTA'; $valid.AccountId='owned-b'
    $valid.Models=@([pscustomobject]@{slug='synthetic-model'})
    $oldModel = $env:CODEX_MODEL
    try {
        $env:CODEX_MODEL='synthetic-model'
        [void](Write-Report -Results @($valid) -ClientVersion 'synthetic' -TotalFiles 1)
        Assert-R4 ($null -eq (Read-CsvReportCache)) 'sampled legacy CSV must not be reused'
        $other = New-ScanResult -Path $path -Entry $entries[0]
        $other.Status = 'INVALID_KEPT'
        [void](Write-Report -Results @($valid,$other) -ClientVersion 'synthetic' -TotalFiles 1)
        Assert-R4 (@(Read-CsvReportCache).Count -eq 1 -and $null -ne (Read-CsvReportCache)) 'valid legacy CSV control'
        [void](Write-Report -Results @($valid,$row) -ClientVersion 'synthetic' -TotalFiles 1)
        Assert-R4 ($null -eq (Read-CsvReportCache)) 'retained-error CSV must not bypass rescan'
    } finally { $env:CODEX_MODEL=$oldModel }
    Write-Output 'R4_LOGIN_PROOF_CACHE=PASS exact_revision_wrong_identity_kept=1 probe_proof=1 short_ttl=1 expired_cache_miss=1 valid_csv_control=1 retained_error_csv_miss=1'
}
try {
    Test-R4Cleanup
    Test-R4CleanupInputAndResidue
    Test-R4LoginEntry
    Test-R4CacheAndIdentity
} finally {
    Remove-AutomationSession -Root $root -Path $owned
}
