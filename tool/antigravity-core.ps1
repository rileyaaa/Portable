# Windows PowerShell 5.1. Resolve only the release pinned beside this script.
function Test-AntigravityPath {
    param([string]$Path, [switch]$Directory, [switch]$AllowMissing)
    $parent = [IO.Path]::GetDirectoryName($Path)
    if ($parent) { [void](Test-AntigravityPath -Path $parent -Directory) }
    try { $attrs = [IO.File]::GetAttributes($Path) }
    catch [IO.FileNotFoundException] {
        if ($AllowMissing) { return $false }
        throw
    }
    catch [IO.DirectoryNotFoundException] {
        if ($AllowMissing) { return $false }
        throw
    }
    if (($attrs -band [IO.FileAttributes]::ReparsePoint) -or
        ([bool]($attrs -band [IO.FileAttributes]::Directory) -ne [bool]$Directory)) {
        throw "Unsafe Antigravity path: $Path"
    }
    return $true
}

function Assert-AntigravityHash {
    param([string]$Path, [string]$Expected)
    [void](Test-AntigravityPath -Path $Path)
    $stream = [IO.File]::Open($Path, 'Open', 'Read', 'Read')
    try {
        $hash = [Security.Cryptography.SHA512]::Create()
        try { $actual = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '') }
        finally { $hash.Dispose() }
    } finally { $stream.Dispose() }
    if ($actual -ne $Expected) { throw "Antigravity SHA-512 mismatch: $Path" }
}

function Receive-AntigravityCore {
    param([string]$Url, [IO.Stream]$Destination)
    # PowerShell 5.1 pipes transcode bytes. Read the native stdout stream directly.
    $curl = Join-Path ([Environment]::SystemDirectory) 'curl.exe'
    [void](Test-AntigravityPath -Path $curl)
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $curl
    $info.Arguments = "--disable --silent --show-error --fail --proto =https --proto-redir =https --location --max-redirs 0 --connect-timeout 30 --max-time 480 --url $Url"
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    # Pass only the selected proxy and OS settings, excluding ambient curl
    # config, CA overrides and key logging. --disable ignores per-user curlrc.
    $info.EnvironmentVariables.Clear()
    foreach ($name in @('SystemRoot', 'WINDIR', 'TEMP', 'TMP')) {
        $value = [Environment]::GetEnvironmentVariable($name)
        if ($value) { $info.EnvironmentVariables[$name] = $value }
    }
    foreach ($name in @('HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY')) {
        $value = [Environment]::GetEnvironmentVariable($name)
        if ($value) {
            $proxy = $null
            if (-not [Uri]::TryCreate($value, [UriKind]::Absolute, [ref]$proxy) -or
                $proxy.Scheme -notin @('http', 'https', 'socks5', 'socks5h') -or
                -not $proxy.Host -or $proxy.UserInfo -or $proxy.Query -or
                $proxy.Fragment -or $proxy.AbsolutePath -notin @('', '/')) {
                throw 'Invalid proxy address for the Google CLI download.'
            }
            $info.EnvironmentVariables['HTTPS_PROXY'] = $value
            break
        }
    }
    $proc = [Diagnostics.Process]::Start($info)
    try {
        $inputStream = $proc.StandardOutput.BaseStream
        $buffer = New-Object byte[] 131072
        while (($count = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
            if ($Destination.Length + $count -gt 512MB) { throw 'Antigravity download exceeds 512 MiB.' }
            $Destination.Write($buffer, 0, $count)
        }
        $proc.WaitForExit()
        if ($proc.ExitCode -ne 0) { throw "Google CLI download failed (curl exit $($proc.ExitCode))." }
    } finally {
        try { if (-not $proc.HasExited) { $proc.Kill(); $proc.WaitForExit() } }
        finally { $proc.Dispose() }
    }
}

function Resolve-AntigravityCore {
    [CmdletBinding()]
    param([Parameter(Mandatory=$true)][string]$Root, [switch]$Offline)
    $ErrorActionPreference = 'Stop'
    $Root = [IO.Path]::GetFullPath($Root)
    [void](Test-AntigravityPath -Path $Root -Directory)
    $manifest = Join-Path (Join-Path $Root 'tool') 'antigravity-core.json'
    [void](Test-AntigravityPath -Path $manifest)
    $pin = [IO.File]::ReadAllText($manifest) | ConvertFrom-Json
    if ($pin.version -cnotmatch '\A[0-9]+\.[0-9]+\.[0-9]+\z' -or
        $pin.sha512 -cnotmatch '\A[0-9a-f]{128}\z' -or
        $pin.url -cnotmatch ('\Ahttps://storage\.googleapis\.com/antigravity-public/antigravity-cli/' +
            [regex]::Escape($pin.version) + '-[0-9]+/windows-x64/cli_windows_x64\.exe\z')) {
        throw 'Invalid Google Antigravity release pin.'
    }
    $bin = Join-Path $Root 'bin'
    $exe = Join-Path $bin 'agy.exe'
    if (Test-AntigravityPath -Path $bin -Directory -AllowMissing) {
        if (Test-AntigravityPath -Path $exe -AllowMissing) {
            Assert-AntigravityHash $exe $pin.sha512
            return $exe
        }
    }
    if ($Offline) { throw 'Pinned Antigravity CLI is missing in offline mode.' }

    # A mutex serializes first-use downloads. Atomic non-overwriting publication
    # also handles callers in different Windows sessions. A live CLI is immutable.
    $hasher = [Security.Cryptography.SHA256]::Create()
    try {
        $rootKey = [Text.Encoding]::UTF8.GetBytes($Root.TrimEnd('\','/').ToUpperInvariant())
        $key = [BitConverter]::ToString($hasher.ComputeHash($rootKey)).Replace('-', '')
    } finally { $hasher.Dispose() }
    $mutex = [Threading.Mutex]::new($false, "Local\PortableAntigravity-$key")
    $entered = $false
    try {
        try { $entered = $mutex.WaitOne([TimeSpan]::FromMinutes(9)) }
        catch [Threading.AbandonedMutexException] { $entered = $true }
        if (-not $entered) { throw 'Timed out waiting for another Antigravity installation.' }
        if (-not (Test-AntigravityPath -Path $bin -Directory -AllowMissing)) {
            [void][IO.Directory]::CreateDirectory($bin)
        }
        [void](Test-AntigravityPath -Path $bin -Directory)
        if (-not (Test-AntigravityPath -Path $exe -AllowMissing)) {
            [Console]::Error.WriteLine("Downloading Google Antigravity CLI $($pin.version) and verifying SHA-512...")
            $stage = Join-Path $bin ('.agy-download-' + [Guid]::NewGuid().ToString('N') + '.partial')
            $outStream = [IO.File]::Open($stage, 'CreateNew', 'Write', 'None')
            try {
                try { Receive-AntigravityCore -Url $pin.url -Destination $outStream }
                finally { $outStream.Dispose() }
                Assert-AntigravityHash $stage $pin.sha512
                try { [IO.File]::Move($stage, $exe) }
                catch [IO.IOException] {
                    if (-not (Test-AntigravityPath -Path $exe -AllowMissing)) { throw }
                }
            } finally {
                if (Test-AntigravityPath -Path $stage -AllowMissing) { [IO.File]::Delete($stage) }
            }
        }
        Assert-AntigravityHash $exe $pin.sha512
        return $exe
    } finally {
        if ($entered) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}
