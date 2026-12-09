# Stock Windows tracerpt fixture: unarmed

Eleven fixture files plus their exact SHA256 seal are scratch-only.
No product, marker, workflow, package, account or native image is added.

## Different capture/reader

The earlier Windows-observed named producer, scope readback and Job
controller keep their original pinned bytes. The implementation retains
the raw trace limit and owner-only ControlTrace QUERY/STOP. It does not
use ProcMon, custom TDH payload parsing, NuGet, TraceProcessing, checkout
or an installed WPT. Stock System32 x64 tracerpt.exe is admitted only
with a valid Microsoft OS Authenticode, exact binary hash before and
after, native OS directory and PE identity. The normal WinSxS hard-link
case is allowed for trusted stock binaries only: not for scratch files.

Strict inbox XML export does not use best-effort -lr. Exact private
paths, one wrapped child, no breakaway, 155 MiB output cap for XML,
2 MiB summary limit, and in-process per-stage windows. The parser
is streaming and bounded, prohibits DTD/entities, handles UTF-8/16,
and refuses indistinct paths. Independent Windows API
OpenTrace/ProcessTrace only measures headers, buffers and callback
row counts (never decodes payload). All three producer loss fields,
two finalized file fields, three complete buffer counts, documented
first XML EventTrace header and XML row count must match it. Missing,
ambiguous, duplicate or unrecognized metadata is a failure, not zero.

## Required evidence

Documented ExtendedTracingInfo EventGuid + opcode, not captions.
Match issuing MOF TTID to exactly the child's thread lifetime and
IRP start to exact successful OpEnd/NTSTATUS. Require original
source open/write/rename on same opened object, success before exact
Unicode destination reopened/read independently, and repeated real
held and reopened 128-bit FILE_ID_INFO/volume/contents checks by
child and controller. The distinct outside marker needs its own
completed exact child write; also fail on ambiguous writes to known
objects or extra unheard-of child writes. Successful exact Registry
SetValue and image load are separate checks. Where ETW reports only
a value name, an observed exact key handle must remain associated
through SetValue; we never infer by the word Witness alone.

Primary:
[tracerpt](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/tracerpt),
[actual Microsoft Process XML](https://learn.microsoft.com/en-us/archive/msdn-magazine/2009/september/core-os-events-in-windows-7-part-1),
[ETW XML header fields](https://learn.microsoft.com/en-us/windows/win32/etw/eventtrace-header),
[file completion](https://learn.microsoft.com/en-us/windows/win32/etw/fileio-opend),
[rename fields](https://learn.microsoft.com/en-us/windows/win32/etw/fileio-info),
[registry](https://learn.microsoft.com/en-us/windows/win32/etw/registry-typegroup1),
[Authenticode](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/get-authenticodesignature).

## Readiness

16 local tests pass; the privately saved positive UTF-16 control has
30 synthetic schema-shaped records, not native Windows output. Tests
exercise wrong issuer, wrong or missing completion, wrong Unicode/
outside name, registry ambiguity, other child writes, explicit XML loss
and missing header, malicious XML, duplicate and bounded controls.
The Windows executable, exact current XML ABI and native witnesses
must still genuinely pass on Server 2022; fail closed if not proven.

Before any separately authorized one-off pilot: existing supported
hosted Windows 2022 route, one unique exact push marker, no product
checkout, secrets, artifact, releases or cross-triggers. Pin all fixture
input bytes in the trusted Windows launcher before Python imports, place
under uniquely owned portable-tracerpt-source-<run>, pass its exact
manifest SHA, bound the whole job and log only fixed stage/counter
receipts, never raw events. Abort on unproved identity; if a timer hits
or cleanup cannot be proved let disposable runner teardown clean up,
never stop a foreign logger. A positive calibration is not product
acceptance. No retry or product #7 without separate coordination.
