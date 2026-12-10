# No CLI, ETW, changes to trust/revocation, network flags, or product bytes.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
function Reject([string]$Why, [int]$Code) {
  [Console]::WriteLine('INBOX_OS=' + $Why)
  exit $Code
}
if (-not [Environment]::Is64BitProcess -or $PSVersionTable.PSVersion.Major -ne 5) {
  Reject 'PS_ABI' 10
}
$root=[Environment]::SystemDirectory
$file=[IO.Path]::Combine($root, 'tracerpt.exe')
if ($file -ne (Join-Path (Join-Path $env:SystemRoot 'System32') 'tracerpt.exe')) {
  Reject 'PS_SYSTEM_PATH' 11
}
try {
  $module=[IO.Path]::Combine($PSHOME,'Modules','Microsoft.PowerShell.Security','Microsoft.PowerShell.Security.psd1')
  Import-Module -Name $module -ErrorAction Stop
} catch {
  Reject 'PS_IMPORT' 12
}
try {
  $s=Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $file
  if ($null -eq $s) { Reject 'PS_CHECK' 13 }
  switch -CaseSensitive ($s.Status.ToString()) {
    'Valid' {}
    'NotSigned' { Reject 'PS_NOT_SIGNED' 17 }
    'HashMismatch' { Reject 'PS_HASH_MISMATCH' 18 }
    'NotTrusted' { Reject 'PS_NOT_TRUSTED' 19 }
    'NotSupportedFileFormat' { Reject 'PS_UNSUPPORTED' 20 }
    'Incompatible' { Reject 'PS_INCOMPATIBLE' 21 }
    'UnknownError' { Reject 'PS_UNKNOWN_SIGNATURE' 22 }
    default { Reject 'PS_OTHER_SIGNATURE' 23 }
  }
  if ($null -eq $s.SignerCertificate) { Reject 'PS_NO_CERT' 14 }
  if ($s.IsOSBinary -ne $true) { Reject 'PS_NOT_OS_BINARY' 15 }
  if ($s.SignerCertificate.Subject -notmatch '(?i)(?:^|,\s*)O=Microsoft Corporation(?:,|$)') {
    Reject 'PS_PUBLISHER' 16
  }
  $stream=[IO.File]::OpenRead($file)
  $h=[Security.Cryptography.SHA256]::Create()
  try { $id=[BitConverter]::ToString($h.ComputeHash($stream)).Replace('-','').ToLowerInvariant() }
  finally { $h.Dispose(); $stream.Dispose() }
  [Console]::WriteLine('INBOX_OS=OK:' + $id)
  exit 0
} catch {
  Reject 'PS_CHECK' 13
}
