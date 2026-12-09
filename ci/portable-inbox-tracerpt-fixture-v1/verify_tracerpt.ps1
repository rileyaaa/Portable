$ErrorActionPreference = 'Stop'
try {
  if (-not [Environment]::Is64BitProcess -or $PSVersionTable.PSVersion.Major -ne 5) { throw 'SYSTEM_SHELL_REQUIRED' }
  $root=[Environment]::SystemDirectory
  $file=[IO.Path]::Combine($root,'tracerpt.exe')
  if ($file -ne (Join-Path (Join-Path $env:SystemRoot 'System32') 'tracerpt.exe')) { throw 'SYSTEM_DIRECTORY_MISMATCH' }
  $scope=$file
  while ($scope) {
    if ((Get-Item -Force -LiteralPath $scope).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'REPARSE' }
    $scope=[IO.Path]::GetDirectoryName($scope)
  }
  $module=[IO.Path]::Combine($PSHOME,'Modules','Microsoft.PowerShell.Security','Microsoft.PowerShell.Security.psd1')
  Import-Module -Name $module -ErrorAction Stop
  $sign=Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $file
  if (-not $sign.SignerCertificate -or (''+$sign.Status) -ne 'Valid' -or
      $sign.SignerCertificate.Subject -notmatch '(?i)(?:^|,\s*)O=Microsoft Corporation(?:,|$)' -or
      $sign.IsOSBinary -ne $true) { throw 'MICROSOFT_SYSTEM_BINARY_REQUIRED' }
  $stream=[IO.File]::OpenRead($file)
  try {
    if ($stream.Length -lt 4096 -or $stream.Length -gt 30000000) { throw 'SYSTEM_BINARY_LENGTH' }
    $reader=[IO.BinaryReader]::new($stream)
    if ($reader.ReadUInt16() -ne 23117) { throw 'MZ' }
    $stream.Position=60
    $off=$reader.ReadUInt32()
    if ($off -lt 64 -or $off -gt 8192) { throw 'PE_POINTER' }
    $stream.Position=$off
    if ($reader.ReadUInt32() -ne 17744 -or $reader.ReadUInt16() -ne 34404) { throw 'AMD64' }
    $stream.Position=0
    $h=[Security.Cryptography.SHA256]::Create()
    try { $sha=[BitConverter]::ToString($h.ComputeHash($stream)).Replace('-','').ToLowerInvariant() }
    finally { $h.Dispose() }
  } finally { $stream.Dispose() }
  [Console]::WriteLine('PORTABLE_INBOX_TRACERPT_SHA256='+$sha)
  exit 0
} catch {
  # Never emit local paths, certificate subject, stack, or environment.
  [Console]::WriteLine('PORTABLE_INBOX_TRACERPT_REFUSED')
  exit 7
}
