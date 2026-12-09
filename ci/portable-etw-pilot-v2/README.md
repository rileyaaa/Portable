# Portable ETW independent calibration v2 (fixture only)

The first isolated Windows run reached named logger start/query/own stop,
but did not report which effective field failed. V2 adds the documented
DISK_IO dependency for DISK_FILE_IO, and explicitly requests the documented
STOP_ON_HYBRID_SHUTDOWN (not PERSIST) policy. It prints the reviewed effective
flags, mode, file capacity and buffer range before any fixture. Only the
exact requested masks and capacity and a bounded internally consistent
buffer pool can continue. A documented normalization label by itself never
allows the fixture. Readback success alone does not imply zero loss.

On a valid bounded named session only, the owned Job-gated child performs
a synthetic cross-directory file rename and a volatile HKCU registry value
write. File identifier, IRP status, process/thread ancestry and image load
must be directly witnessed. A separate bounded ETL reader compares producer
loss counters, finalized file header and actual consumer completion.
Cleanup is proved for the owned trace and the disposable scope only. Output
is restricted to counters, names of requested decoder fields and booleans,
not raw traces or paths. No candidate, product tools, credentials, artifact,
application acceptance, tag or release is used by this pilot. It must not
be run on anyone's actual computer.

Authoritative references:
- [Windows SDK evntrace.h definitions and DiskFileIO dependency](https://raw.githubusercontent.com/microsoft/win32metadata/main/generation/WinSDK/RecompiledIdlHeaders/shared/evntrace.h)
- [Microsoft logging mode and hybrid shutdown defaults](https://learn.microsoft.com/en-us/windows/win32/etw/logging-mode-constants)
- [Microsoft trace properties and buffer normalization](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/ns-evntrace-event_trace_properties)
- [Microsoft ControlTrace query and stop](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/nf-evntrace-controltracew)
