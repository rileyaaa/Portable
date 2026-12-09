# Official typed trace calibration, local source only (unarmed)

**No execution authorization is included.** This tree is isolated from Portable
source, the current candidate, existing workflows, and releases. No GitHub
write or run was performed. No raw ETL/log publication and no customer data.

## Why reuse the named ETW producer

[WPR CLI documentation](https://learn.microsoft.com/en-us/windows-hardware/test/wpt/wpr-command-line-options)
documents an instance name and displayed lost buffers but does not establish a
stable named-owner output contract for all the kernel's three producer counters.
This code instead uses the exact three previously native-observed source files
(etw_native, scope_readback, pinned_job), preserving the request 0x06020307 and
mode 0x02400001, 64 MiB hard bound, 48 MiB local abort bound, 64 KiB buffers
and original 16–64 requested buffer counts. It does **not** call the discarded
custom TDH consumer. The API is
[StartTraceW](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/nf-evntrace-starttracew)
and [ControlTraceW](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/nf-evntrace-controltracew).
The fixed proven name is queried (not stopped) before start and after owned
stop. A collision never starts or stops the trace. During capture QUERY and
STOP bind by returned handle and returned GUID. Live before/during/after and
final STOP values independently require all three
[producer loss counters](https://learn.microsoft.com/en-us/windows/win32/etw/event-trace-properties)
to exist and be zero, and the buffer count must be monotone and positive at
STOP. The file hash and byte limit are checked before and after typed reading.

The verified Windows x64 .NET 10.0.405 SDK archive is expanded only to fresh
disposable runner scratch in a **future** approved run. The build preparer
accepts pre-staged official bytes only, verifies every digest, requires native
[signed package verification](https://learn.microsoft.com/en-us/dotnet/core/tools/dotnet-nuget-verify)
with online certificate-revocation policy, normal restore from the one local
feed, exact generated NuGet lock match, and a second locked restore. It
compiles with no restore/install, checks byte-for-byte twenty-two managed
EventTracing DLLs and the complete Toolkit x64/common map, and emits one
manifest SHA for the controller. The provenance-verified source package
closure is a hypothesis until actual net10.0 restore. No broad SDK
revocation/trust fallback is permitted. Certificate validation could need
official CRL/OCSP from Windows; no user account, telemetry or arbitrary
network access is used. This checks signed bytes, not vulnerability auditing.
No candidate/proprietary SDK files enter the workflow or outputs.

## Explicit independent positives

A bounded no-breakaway Job starts a parent wrapper then exactly one actor (or
one managed reader) only after assigning and proving membership, releases
owned process handles, requires exact total 2/active 0/terminated 0, and
kills/drains on timeout. The actor writes one new file, explicitly renames
through the held DELETE-capable handle, reopens the otherwise new destination,
reads it through both handles, and creates an independent outside positive.
The parent independently reopens destination and distinct decoy and checks
content, OS-resolved names and
[volume plus actual 128-bit file identity](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_id_info).
Relative/remote/reparse paths, collisions, wrong guard/SID/PID and unresolved
aliases fail closed. The child separately creates an exclusive volatile HKCU
key, really sets a value and deletes only its own key, and really loads the
known stdlib image. The parent checks registry absence before and after.
Unknown files/hardlinks are not deleted by scratch cleanup. The whole future
job needs an outer disposable-host timeout in case Windows itself blocks a
synchronous ETW call; no fixture source stops a foreign named logger.

Only after cleanly stopping the producer does the pinned
[typed TraceProcessor](https://learn.microsoft.com/en-us/windows/apps/trace-processing/tutorial)
accept finalized bytes. The reader requires properly correlated issuing
process and thread lifetimes, one write, one typed same-file-object rename
and destination read in order, a truly distinct outside write, exact
registry-set and image-load positives, a non-inverted timeline, and zero final
ETL lost events/buffers. Its only public positive reads
CORRELATED_SYNTHETIC_ONLY, product NOT_RUN. The raw TraceProcessor API does
not supply an independent typed rename destination: the held-object read
and real separately reopened FileId prove the synthetic destination only.
Windows OS or brokers not attributable to a logged process are not thereby
ruled out. Old ETL header mode bits are not substituted for actual producer
or consumer loss counters. No claim here applies to arbitrary product
writes, Windows startup, actual user accounts, real UI, or ADB.

## Status and executable gates

Linux tests exercised exact mocked ControlTrace semantics and physical
local hard links, strict positive/negative input and receipt logic, actual
official SDK archive namespace and actual signed-feed bytes. They did
**not** call Windows, execute managed code, alter a Windows host, register
a logger, validate native NuGet signatures or resolve its net10.0 lock.
Source directory, signed inputs and build output are explicitly separate.
TOCTOU protection assumes pinned single-owner ephemeral runner with no
untrusted concurrent jobs; this is not a sandbox for untrusted binaries.

Before a separate authorized native run: pre-pin how exact official inputs
reach a clean supported Windows runner, use a reviewed one-job fixture-only
owner path and manifest SHA (do not change unrelated workflow/event), and
ensure scoped cleanup/no external raw output. If trusted SDK/restore/build
or source identity fails, there is no trace start. No automatic retries.
