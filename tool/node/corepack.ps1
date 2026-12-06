# Portable Corepack entrypoint. Do not search host Node or global Corepack installations.
$ErrorActionPreference = 'Stop'
function Assert-NpmBootstrapPath {
    param([string]$Path, [bool]$File)
    $Path = [IO.Path]::GetFullPath($Path)
    if ($Path -notmatch '^[A-Za-z]:\\' -or $Path.Substring(2).Contains(':')) { throw 'Local Windows paths are required.' }
    # Compute the chain lexically; inspect parents before touching descendants.
    $Ancestors = New-Object 'System.Collections.Generic.Stack[string]'
    $Cursor = $Path
    while (-not [string]::IsNullOrWhiteSpace($Cursor)) {
        $Ancestors.Push($Cursor)
        $Cursor = [IO.Path]::GetDirectoryName($Cursor)
    }
    while ($Ancestors.Count) {
        $Cursor = $Ancestors.Pop()
        $Item = Get-Item -LiteralPath $Cursor -Force -ErrorAction Stop
        if (($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Reparse points are not allowed.' }
        if ($Cursor -eq $Path -and $File) {
            if ($Item.PSIsContainer -or $null -eq $Item.PSObject.Properties['LinkType'] -or
                [string]$Item.LinkType -eq 'HardLink' -or ([string]$Item.Mode).Contains('l')) { throw 'A regular single-link file is required.' }
        } elseif (-not $Item.PSIsContainer) { throw 'A directory is required.' }
    }
}
try {
    $PortableNpmRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')).TrimEnd('\')
    $CurrentDirectory = (Get-Location).ProviderPath
    if ([string]::IsNullOrWhiteSpace($CurrentDirectory) -or -not (
        $CurrentDirectory.Equals($PortableNpmRoot, [StringComparison]::OrdinalIgnoreCase) -or
        $CurrentDirectory.StartsWith($PortableNpmRoot + '\', [StringComparison]::OrdinalIgnoreCase))) {
        throw 'Working directory must remain inside this portable package.'
    }
    Assert-NpmBootstrapPath $PortableNpmRoot $false
    Assert-NpmBootstrapPath $CurrentDirectory $false
    $NodeExecutable = Join-Path $PSScriptRoot 'node.exe'
    $PortableNpmScript = Join-Path $PSScriptRoot 'portable-npm.js'
    foreach ($Path in @($PSCommandPath, $NodeExecutable, $PortableNpmScript)) {
        Assert-NpmBootstrapPath $Path $true
    }
} catch {
    [Console]::Error.WriteLine('Safety stop: unsafe package/code/cwd; Corepack NOT EXECUTED.')
    exit 3
}
$StartupVariables = @('NODE_OPTIONS','NODE_PATH','NODE_EXTRA_CA_CERTS','NODE_COMPILE_CACHE',
    'NODE_V8_COVERAGE','NODE_REDIRECT_WARNINGS','OPENSSL_CONF','SSL_CERT_FILE','SSL_CERT_DIR')
$PreviousNodeSettings = @{}
$NpmExitCode = 1
try {
    foreach ($Name in $StartupVariables) {
        $PreviousNodeSettings[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
        [Environment]::SetEnvironmentVariable($Name, $null, 'Process')
    }
    function ConvertTo-NativeArgument([AllowEmptyString()][string]$Argument) {
        if ([string]::IsNullOrEmpty($Argument)) { return '""' }
        if ($Argument -notmatch '[\s"]') { return $Argument }
        $builder = New-Object Text.StringBuilder
        [void]$builder.Append('"')
        $slashes = 0
        foreach ($ch in $Argument.ToCharArray()) {
            if ($ch -eq '\') { $slashes++; continue }
            if ($ch -eq '"') { [void]$builder.Append(('\' * (2*$slashes+1))); [void]$builder.Append('"'); $slashes=0; continue }
            if ($slashes) { [void]$builder.Append(('\' * $slashes)); $slashes=0 }
            [void]$builder.Append($ch)
        }
        if ($slashes) { [void]$builder.Append(('\' * (2*$slashes))) }
        [void]$builder.Append('"')
        return $builder.ToString()
    }
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = $NodeExecutable
    $psi.WorkingDirectory = $CurrentDirectory
    $psi.Arguments = (@($PortableNpmScript,'corepack') + @($args) | ForEach-Object { ConvertTo-NativeArgument ([string]$_) }) -join ' '
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $MyInvocation.ExpectingInput
    $process = [Diagnostics.Process]::Start($psi)
    try {
        if ($psi.RedirectStandardInput) {
            try { foreach ($line in ($input | Out-String -Stream)) { $process.StandardInput.WriteLine($line) } }
            finally { $process.StandardInput.Close() }
        }
        $process.WaitForExit()
        $NpmExitCode = $process.ExitCode
    } finally { $process.Dispose() }
} finally {
    foreach ($Name in $PreviousNodeSettings.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $PreviousNodeSettings[$Name], 'Process')
    }
}
exit $NpmExitCode
