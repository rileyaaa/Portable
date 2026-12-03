# Shared production draft-ID/asset-ID validation. Dot-source only after the
# workflow's explicit publication authorization checks. Local tests mock all HTTP.
function Read-ReleaseJson([string]$uri) {
    $response = Invoke-WebRequest -Uri $uri -Method Get -Headers $headers -UseBasicParsing -TimeoutSec 30
    $parsed = [Text.Encoding]::UTF8.GetString($response.RawContentStream.ToArray()) | ConvertFrom-Json
    foreach ($entry in $parsed) { $entry }
}
function Normalize-Notes([string]$value) {
    $value.Replace(([string][char]13 + [char]10), ([string][char]10)).TrimEnd([char[]]@([char]13,[char]10))
}
function Assert-ReleaseHeader($release, [bool]$expectedDraft, [long]$expectedId) {
    if ($expectedId -le 0 -or [string]$release.id -cnotmatch '^[1-9][0-9]*$' -or [long]$release.id -ne $expectedId -or
        $release.draft -isnot [bool] -or $release.draft -ne $expectedDraft -or
        $release.prerelease -isnot [bool] -or $release.prerelease -ne $false -or
        $release.tag_name -cne $tag -or $release.target_commitish -cne $verifiedSource -or
        $release.name -cne $title -or (Normalize-Notes $release.body) -cne (Normalize-Notes $body)) {
        throw 'Release ID, source, tag, notes or state differs'
    }
}
function Assert-VerifiedAsset($asset, [string]$file) {
    $name = Split-Path -Leaf $file
    $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
    if ([string]$asset.id -cnotmatch '^[1-9][0-9]*$' -or [long]$asset.id -le 0 -or
        $asset.name -cne $name -or $asset.state -cne 'uploaded' -or
        [long]$asset.size -ne (Get-Item -LiteralPath $file).Length) {
        throw "Remote asset identity mismatch $name"
    }
    if ([string]$asset.digest -cnotmatch '^sha256:[0-9a-f]{64}$' -or $asset.digest -cne "sha256:$hash") {
        throw "Missing, invalid or mismatched remote asset SHA-256: $name"
    }
    return [long]$asset.id
}
function New-VerifiedDraft {
    if (@($assetFiles).Count -ne 3 -or @($assetFiles | ForEach-Object { Split-Path -Leaf $_ } | Select-Object -Unique).Count -ne 3) {
        throw 'Expected exactly three distinct local assets'
    }
    $request = @{tag_name=$tag; target_commitish=$verifiedSource; name=$title; body=$body; draft=$true; prerelease=$false; make_latest='false'} | ConvertTo-Json -Compress
    $created = Invoke-RestMethod -Uri $releasesUrl -Method Post -Headers $headers -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($request)) -TimeoutSec 30
    # The creation response, never a tag lookup, is the sole draft-ID authority.
    if ([string]$created.id -cnotmatch '^[1-9][0-9]*$') { throw 'Creation did not return a stable draft ID' }
    $createdId = [long]$created.id
    Assert-ReleaseHeader $created $true $createdId
    if ($null -eq $created.assets -or @($created.assets).Count -ne 0) { throw 'New draft is not empty' }
    $ids = @{}
    foreach ($file in $assetFiles) {
        $name = Split-Path -Leaf $file
        $uploadUri = "https://uploads.github.com/repos/$releaseRepository/releases/$createdId/assets?name=" + [Uri]::EscapeDataString($name)
        $uploaded = Invoke-RestMethod -Uri $uploadUri -Method Post -Headers $headers -ContentType 'application/octet-stream' -InFile $file -TimeoutSec 900
        $assetId = Assert-VerifiedAsset $uploaded $file
        if ($ids.Values -contains $assetId) { throw 'Duplicate uploaded asset ID' }
        $ids[$name] = $assetId
    }
    return [pscustomobject]@{ Id=$createdId; AssetIds=$ids }
}
function Get-VerifiedReleaseIdentity([bool]$expectedDraft, [hashtable]$expectedAssetIds = $null) {
    $matches = @(Read-ReleaseJson "$releasesUrl/$draftId")
    if ($matches.Count -ne 1) { throw 'Expected exactly one release by stable ID' }
    $release = $matches[0]
    Assert-ReleaseHeader $release $expectedDraft $draftId
    if (@($assetFiles).Count -ne 3 -or @($release.assets).Count -ne 3) { throw 'Expected exactly three release assets' }
    $seen = @{}
    foreach ($file in $assetFiles) {
        $name = Split-Path -Leaf $file
        $assets = @($release.assets | Where-Object { $_.name -ceq $name })
        if ($assets.Count -ne 1) { throw "Missing unique remote asset $name" }
        $asset = $assets[0]
        $assetId = Assert-VerifiedAsset $asset $file
        if ($seen.ContainsKey($assetId)) { throw 'Duplicate release asset ID' }
        $seen[$assetId] = $true
        if ($null -ne $expectedAssetIds -and (-not $expectedAssetIds.ContainsKey($name) -or [long]$expectedAssetIds[$name] -ne $assetId)) {
            throw "Asset ID differs from upload response: $name"
        }
        "$name=$($assetId):$($asset.size):$($asset.digest)"
    }
}
function Receive-VerifiedDraftAssets([string]$directory, [hashtable]$assetIds) {
    if ($null -eq $assetIds -or $assetIds.Count -ne 3) { throw 'Missing exact uploaded asset IDs' }
    $identity = @(Get-VerifiedReleaseIdentity $true $assetIds)
    $downloadHeaders = $headers.Clone()
    $downloadHeaders['Accept'] = 'application/octet-stream'
    foreach ($file in $assetFiles) {
        $name = Split-Path -Leaf $file
        $assetId = [long]$assetIds[$name]
        $remote = Join-Path $directory $name
        if (Test-Path -LiteralPath $remote) { throw 'Readback destination already exists' }
        # API media response or its download redirect; never use a tag or name lookup.
        [void](Invoke-WebRequest -Uri "$releasesUrl/assets/$assetId" -Method Get -Headers $downloadHeaders -UseBasicParsing -TimeoutSec 900 -OutFile $remote)
        if (-not (Test-Path -LiteralPath $remote -PathType Leaf) -or
            (Get-Item -LiteralPath $remote).Length -ne (Get-Item -LiteralPath $file).Length -or
            (Get-FileHash -LiteralPath $remote -Algorithm SHA256).Hash -cne (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash) {
            throw "Remote asset byte/size mismatch $name"
        }
    }
    if (@(Get-ChildItem -LiteralPath $directory -Force -ErrorAction Stop).Count -ne 3) { throw 'Unexpected release readback asset count' }
    if ((@(Get-VerifiedReleaseIdentity $true $assetIds) -join [Environment]::NewLine) -cne ($identity -join [Environment]::NewLine)) {
        throw 'Draft assets changed during byte readback'
    }
    return $identity
}
