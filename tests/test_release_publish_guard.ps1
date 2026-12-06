#Requires -Version 5.1
# Only parse the workflow and execute its actual pure, pre-network guard.
# No GitHub API, token, draft, tag or Release is accessed by this test.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$yaml = [IO.File]::ReadAllLines((Join-Path $root '.github/workflows/release.yml'))
function Read-PublishBlock([string]$Name) {
    $index = [Array]::IndexOf($yaml, ('      - name: ' + $Name))
    if ($index -lt 0) { throw 'Missing production publication step' }
    $run = $index + 1
    while ($run -lt $yaml.Count -and $yaml[$run] -cne '        run: |') {
        if ($yaml[$run].StartsWith('      - name: ')) { throw 'Missing production step run block' }
        $run++
    }
    if ($run -ge $yaml.Count) { throw 'Missing production run block' }
    $body = New-Object 'System.Collections.Generic.List[string]'
    for ($i = $run + 1; $i -lt $yaml.Count; $i++) {
        if ($yaml[$i].StartsWith('          ')) { [void]$body.Add($yaml[$i].Substring(10)) }
        elseif ([string]::IsNullOrWhiteSpace($yaml[$i])) { [void]$body.Add('') }
        else { break }
    }
    $code = $body -join [Environment]::NewLine
    $tokens = $null; $errors = $null
    [void][Management.Automation.Language.Parser]::ParseInput($code, [ref]$tokens, [ref]$errors)
    if ($errors.Count) { throw ('Production publication PowerShell parse failed: ' + $Name) }
    return $code
}
$draft = Read-PublishBlock 'Create and independently verify the exact draft without publishing'
$publish = Read-PublishBlock 'Publish only the previously verified stable draft ID'
if ($publish -match 'gh\s+release\s+edit' -or $publish -notmatch 'Invoke-RestMethod -Uri "\$releasesUrl/\$draftId" -Method Patch' -or
    $draft -notmatch '"draft_id=\$draftId" \| Out-File') { throw 'Stable draft handoff or ID-targeted publication differs' }
$boundary = $publish.IndexOf('$tag = $env:RELEASE_TAG', [StringComparison]::Ordinal)
if ($boundary -le 0) { throw 'Missing pure guard boundary' }
$guardText = $publish.Substring(0, $boundary)
$tokens = $null; $errors = $null
$ast = [Management.Automation.Language.Parser]::ParseInput($guardText, [ref]$tokens, [ref]$errors)
if ($errors.Count -or @($ast.FindAll({param($n) $n -is [Management.Automation.Language.CommandAst]}, $true)).Count) {
    throw 'Publication guard must be pure before any API or external command'
}
$guard = [scriptblock]::Create($guardText + [Environment]::NewLine + 'return $draftId')
$keys = @('VERIFIED_DRAFT_ID','VERIFIED_DRAFT_IDENTITY','VERIFIED_NOTES_SHA','GITHUB_REPOSITORY','GITHUB_EVENT_NAME',
          'GITHUB_REF','PUBLISH_AUTHORIZED','RELEASE_TAG','APPROVED_SOURCE','VERIFIED_SHA','GITHUB_SHA')
$before = @{}
foreach ($key in $keys) { $before[$key] = [Environment]::GetEnvironmentVariable($key, [EnvironmentVariableTarget]::Process) }
try {
    $env:VERIFIED_DRAFT_IDENTITY = ('a' * 64)
    $env:VERIFIED_NOTES_SHA = ('b' * 64)
    $env:GITHUB_REPOSITORY = 'rileyaaa/Portable'
    $env:GITHUB_EVENT_NAME = 'workflow_dispatch'
    $env:GITHUB_REF = 'refs/heads/main'
    $env:PUBLISH_AUTHORIZED = 'true'
    $env:RELEASE_TAG = 'v0.172.0-portable.4'
    $env:APPROVED_SOURCE = ('c' * 40)
    $env:VERIFIED_SHA = $env:APPROVED_SOURCE
    $env:GITHUB_SHA = $env:APPROVED_SOURCE
    foreach ($id in @('', '0', 'tag', '../123')) {
        [Environment]::SetEnvironmentVariable('VERIFIED_DRAFT_ID', $id, [EnvironmentVariableTarget]::Process)
        $rejected = $false
        try { $null = & $guard } catch { $rejected = $_.Exception.Message -match 'Missing previously verified draft ID' }
        if (-not $rejected) { throw 'Invalid or missing ID did not stop before publication' }
    }
    $env:VERIFIED_DRAFT_ID = '123'
    foreach ($case in @(
        @{Key='GITHUB_REF'; Value='refs/heads/integrate/r3-clean'},
        @{Key='GITHUB_REF'; Value='refs/heads/dev/portable-0.172.0-r4-repack6'},
        @{Key='GITHUB_EVENT_NAME'; Value='push'},
        @{Key='PUBLISH_AUTHORIZED'; Value='false'},
        @{Key='RELEASE_TAG'; Value='v0.172.0-portable.3'},
        @{Key='APPROVED_SOURCE'; Value=('d' * 40)},
        @{Key='GITHUB_SHA'; Value=('d' * 40)},
        @{Key='GITHUB_REPOSITORY'; Value='synthetic/not-portable'}
    )) {
        $saved = [Environment]::GetEnvironmentVariable($case.Key, [EnvironmentVariableTarget]::Process)
        [Environment]::SetEnvironmentVariable($case.Key, $case.Value, [EnvironmentVariableTarget]::Process)
        $rejected = $false
        try { $null = & $guard } catch { $rejected = $_.Exception.Message -match 'Explicit main publication authorization' }
        finally { [Environment]::SetEnvironmentVariable($case.Key, $saved, [EnvironmentVariableTarget]::Process) }
        if (-not $rejected) { throw ('Publication authorization guard failed: ' + $case.Key) }
    }
    if ((& $guard) -ne 123) { throw 'Valid synthetic verified ID did not survive pure guard' }
    Write-Output 'RELEASE_DRAFT_GUARD=PASS missing_invalid_id=4 unauthorized=8 valid_id=1 parse_both_steps=true network_requests=0'
} finally {
    foreach ($key in $keys) { [Environment]::SetEnvironmentVariable($key, $before[$key], [EnvironmentVariableTarget]::Process) }
}

# Execute the same production helper used by both release steps, with every
# HTTP request intercepted locally. No real token, draft, tag or network.
if (($draft + $publish) -match 'gh\s+release\s+(create|view|download|edit)' -or
    $draft -notmatch '\$created = New-VerifiedDraft' -or
    $draft -notmatch 'Receive-VerifiedDraftAssets \$received \$created.AssetIds' -or
    $publish -notmatch 'Get-VerifiedReleaseIdentity \$true' -or
    $publish -notmatch 'Get-VerifiedReleaseIdentity \$false') {
    throw 'Production draft or final ID-bound readback is disconnected'
}
function Test-LocalDraftIdReadback {
    $ErrorActionPreference = 'Stop'
    $releaseRepository = 'rileyaaa/Portable'
    $releasesUrl = "https://api.github.com/repos/$releaseRepository/releases"
    $tag = 'v0.172.0-portable.4'
    $verifiedSource = 'a' * 40
    $title = 'Synthetic draft only'
    # PowerShell variable names are case-insensitive: mock parameter $Body
    # contains the actual request bytes, not the expected notes text.
    $expectedDraftBody = 'Synthetic notes'
    $body = $expectedDraftBody
    $headers = @{Accept='application/vnd.github+json'; 'X-GitHub-Api-Version'='2022-11-28'}
    $mockId = [long]812345
    $temp = Join-Path $root ('tmp/release-id-mock-' + [Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($temp)
    $mock = @{release=$null; files=@{}; requests=(New-Object 'System.Collections.Generic.List[string]'); corrupt=$false}
    . (Join-Path $root '.github/scripts/release-draft.ps1')
    function Invoke-RestMethod {
        param([string]$Uri,[string]$Method,[hashtable]$Headers,[string]$ContentType,[byte[]]$Body,[string]$InFile,[int]$TimeoutSec)
        $mock.requests.Add("$Method $Uri")
        if ($Method -cne 'Post') { throw 'Mock rejected unexpected write' }
        if ($Uri -ceq $releasesUrl) {
            if ($null -ne $mock.release) { throw 'Duplicate draft creation' }
            $request = [Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json
            if ($request.draft -ne $true -or $request.prerelease -ne $false -or
                $request.tag_name -cne $tag -or $request.target_commitish -cne $verifiedSource -or
                $request.name -cne $title -or $request.body -cne $expectedDraftBody) { throw 'Incorrect draft create body' }
            $mock.release = [pscustomobject]@{id=$mockId; draft=$true; prerelease=$false; tag_name=$tag; target_commitish=$verifiedSource; name=$title; body=$expectedDraftBody; assets=@()}
            return $mock.release
        }
        $name = Split-Path -Leaf $InFile
        $expected = "https://uploads.github.com/repos/$releaseRepository/releases/$mockId/assets?name=" + [Uri]::EscapeDataString($name)
        if ($Uri -cne $expected -or $ContentType -cne 'application/octet-stream' -or $InFile -notin $assetFiles) { throw 'Mock rejected upload not targeted to creation response ID' }
        $id = [long](90000 + $mock.release.assets.Count)
        $item = [pscustomobject]@{id=$id; name=$name; state='uploaded'; size=(Get-Item -LiteralPath $InFile).Length; digest=('sha256:' + (Get-FileHash -LiteralPath $InFile -Algorithm SHA256).Hash.ToLowerInvariant())}
        $mock.release.assets += $item
        $mock.files[$id] = $InFile
        return $item
    }
    function Invoke-WebRequest {
        param([string]$Uri,[string]$Method,[hashtable]$Headers,[switch]$UseBasicParsing,[int]$TimeoutSec,[string]$OutFile)
        $mock.requests.Add("$Method $Uri")
        if ($Method -cne 'Get') { throw 'Mock rejected unexpected HTTP method' }
        if ($Uri -ceq "$releasesUrl/$mockId" -and -not $OutFile) {
            $raw = [Text.Encoding]::UTF8.GetBytes(($mock.release | ConvertTo-Json -Depth 10 -Compress))
            $stream = New-Object IO.MemoryStream
            $stream.Write($raw,0,$raw.Length)
            return [pscustomobject]@{RawContentStream=$stream}
        }
        if ($Uri -cmatch ('^' + [regex]::Escape("$releasesUrl/assets/") + '([1-9][0-9]*)$') -and
            $Headers.Accept -ceq 'application/octet-stream' -and $OutFile) {
            $id = [long]$Matches[1]
            if (-not $mock.files.ContainsKey($id)) { throw 'Mock rejected unknown asset ID' }
            $bytes = [IO.File]::ReadAllBytes($mock.files[$id])
            if ($mock.corrupt) { $bytes[0] = [byte]($bytes[0] -bxor 1) }
            [IO.File]::WriteAllBytes($OutFile,$bytes)
            return
        }
        throw 'Mock rejected lookup that was not a stable draft or asset ID'
    }
    function Assert-LocalRejection([scriptblock]$Action,[string]$Reason) {
        $failed = $false
        try { $null = & $Action } catch { $failed = $_.Exception.Message -like "*$Reason*" }
        if (-not $failed) { throw "Expected precise local rejection: $Reason" }
    }
    try {
        $assetFiles = @(foreach ($name in @('archive.zip','manifest.json','SHA256SUMS.txt')) {
            $file = Join-Path $temp $name
            [IO.File]::WriteAllText($file,('synthetic ' + $name),(New-Object Text.UTF8Encoding($false)))
            $file
        })
        # The mock must still reject altered real request bytes, before creating
        # a synthetic draft or receiving any assets. Keep the expectation fixed.
        $body = 'Unexpected synthetic notes'
        try {
            Assert-LocalRejection { New-VerifiedDraft } 'Incorrect draft create body'
            if ($null -ne $mock.release -or $mock.files.Count -ne 0 -or $mock.requests.Count -ne 1 -or
                $mock.requests[0] -cne "Post $releasesUrl") {
                throw 'Incorrect notes negative control reached draft or asset creation'
            }
        } finally { $body = $expectedDraftBody }
        $created = New-VerifiedDraft
        $draftId = [long]$created.Id
        if ($draftId -ne $mockId -or $created.AssetIds.Count -ne 3) { throw 'Lost creation response identity' }
        $received = Join-Path $temp 'received'
        [void][IO.Directory]::CreateDirectory($received)
        $identity = @(Receive-VerifiedDraftAssets $received $created.AssetIds) -join [Environment]::NewLine
        if (@($mock.requests | Where-Object { $_ -cmatch '^Get .+/releases/assets/[1-9][0-9]*$' }).Count -ne 3) { throw 'Did not read exactly three asset IDs' }
        if (@($mock.requests | Where-Object { $_ -cmatch '^Post https://uploads.github.com/' }).Count -ne 3) { throw 'Did not upload exactly three assets to draft ID' }
        $first = $mock.release.assets[0]
        $originalDigest = $first.digest
        foreach ($value in @('', 'sha256:invalid', ('sha256:' + ('0' * 64)))) {
            $first.digest = $value
            Assert-LocalRejection { Get-VerifiedReleaseIdentity $true $created.AssetIds } 'remote asset SHA-256'
        }
        $first.digest = $originalDigest
        $originalId = $first.id
        $first.id = $mock.release.assets[1].id
        Assert-LocalRejection { Get-VerifiedReleaseIdentity $true } 'Duplicate release asset ID'
        $first.id = 99999
        Assert-LocalRejection { Get-VerifiedReleaseIdentity $true $created.AssetIds } 'Asset ID differs'
        $first.id = $originalId
        $originalAssets = @($mock.release.assets)
        $mock.release.assets = @($originalAssets[0],$originalAssets[1])
        Assert-LocalRejection { Get-VerifiedReleaseIdentity $true } 'exactly three release assets'
        $mock.release.assets = $originalAssets
        $mock.release.id = $mockId + 1
        Assert-LocalRejection { Get-VerifiedReleaseIdentity $true } 'Release ID'
        $mock.release.id = $mockId
        $mock.corrupt = $true
        $bad = Join-Path $temp 'corrupt'
        [void][IO.Directory]::CreateDirectory($bad)
        Assert-LocalRejection { Receive-VerifiedDraftAssets $bad $created.AssetIds } 'Remote asset byte/size mismatch'
        $mock.corrupt = $false
        # Read-only simulation of the final state: same stable ID and identity.
        $mock.release.draft = $false
        if ((@(Get-VerifiedReleaseIdentity $false) -join [Environment]::NewLine) -cne $identity) { throw 'Final ID-bound identity changed' }
        Write-Output 'RELEASE_DRAFT_ASSET_IDS=PASS incorrect_notes_rejected=1 create_response_id=1 uploads=3 downloads=3 digest_negatives=3 duplicate_id=1 changed_id=1 count=1 wrong_draft=1 same_length_corruption=1 final_same_id=1 network_requests=0'
    } finally {
        # Only the unique mock directory created by this test is removed.
        [IO.Directory]::Delete($temp,$true)
    }
}
Test-LocalDraftIdReadback
