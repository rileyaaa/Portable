# Portable Windows ETW pilot: unarmed, fixture only

No workflow, event marker, product tree, release, uploaded ETL, dependencies to
install, or real credentials. This prototype is not in the customer ZIP.
Native Windows behavior is unproven. Linux refuses native entry.

## Reproduce after separate authorization

Review and verify raw SHA-256 pins in independent-pilot-sha256.json. Copy the
inspected test kit only to a disposable Windows hosted runner, then invoke
python -I -B etw_calibrate.py with no arguments. It uses stock x64 CPython
3.11+, System32 DLLs, the reviewed Job wrapper, and winsound.pyd from the
exact host Python installation. It requires an existing right to start a
kernel system-logger slot. Do not elevate or replace a foreign session to
make it work. No user PC, Portable executables, or official login.

1. Start one owned named system logger, not the shared NT Kernel Logger or
   a private-provider session. The distinctive fixed name is
   PortableQA-Windows-Isolation-Calibration. QPC, only the needed process,
   thread, loader, file IO/init/filename and registry event families, no
   PID/path capture drops, sequential ETL with 48 MiB sampled soft and 64 MiB
   native/re-read hard thresholds. After successful StartTrace, query the
   effective scope. STOP only by this controller's exact live handle even on
   capacity/fixture failure; then independently query name absence. Name
   collision, unavailable privilege/slot and uncertain shutdown fail.
2. Job-gated wrapper and child, verify two job processes and zero active
   before STOP. Fixed six-second synthetic test window. Load the actual
   standard winsound module without audio. Write a harmless file in a mock
   package directory, rename via the **same open handle** to a mock outside
   directory, reopen/read the destination and verify both open handles'
   volume serial and 128-bit File ID. Only the fixture's unique volatile
   HKCU key is used; require newly created disposition, trace a SetValue,
   delete it and independently verify key absence. No persistent settings
   are intended. Unexpected files/links stop private directory cleanup;
   forced runner termination beyond the normal teardown still relies on
   VM disposal. Never silently delete a live or somebody else's log.
3. Separate offline file-only consumer, 12-second callback ceiling and
   17-second parent timer. Digest-bound ETL, finalized header and real
   Open/Process/CloseTrace, no start/end filters on consuming. It counts the
   actual buffers delivered, not EVENT_TRACE_LOGFILEW.EventsLost, which
   Microsoft documents as unused. STOP EventsLost, LogBuffersLost and
   RealTimeBuffersLost and header EventsLost and BuffersLost must independently
   be zero. Reconcile both producers' and consumers' buffer counts and prove
   a complete read; undefined or divergent counters are not guessed.
4. Named TDH properties, no guessed raw MOF offsets. Require actual process
   payload IDs/parent IDs and thread lifetime, exact image path, successful
   registry write from the fixture actor, same source file object's successful
   write/rename correlated by IRP and matching OpEnd, then actual destination
   open/read with that same FileKey. Physical File ID evidence is separate;
   it cannot fill missing ETL data. Exact native schemas and runtime GUID
   mappings remain unproved. If classic FileIo cannot uniquely resolve
   arbitrary rename targets, use a documented and native-tested additional
   correlation source or leave that case unresolved.
5. Output only bounded schema classes/versions, counters, coarse states and
   booleans; no paths, SIDs, pointers, registry contents or trace exports.
   FIXTURE_CALIBRATED_ONLY is never product acceptance. Kernel/COM/WMI
   broker writes can be outside the ordinary Job ancestry. Arbitrary
   hardlinks/reparse paths, memory-mapped/brokered writes, context-specific
   executable byte provenance and other product workflows don't pass because
   the fixture does. Actual product evidence needs complete probe windows,
   physical path/operation completeness and a policy for delegated writes.

Microsoft primary sources: [named system provider sessions](https://learn.microsoft.com/en-us/windows/win32/etw/configuring-and-starting-a-systemtraceprovider-session),
[StartTrace](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/nf-evntrace-starttracew),
[ControlTrace](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/nf-evntrace-controltracew),
[provider fields](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/ns-evntrace-event_trace_properties),
[ETL header counters](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/ns-evntrace-trace_logfile_header),
[outer logfile member semantics](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/ns-evntrace-event_trace_logfilew),
[File IO operations](https://learn.microsoft.com/en-us/windows/win32/etw/fileio),
[IRP completion](https://learn.microsoft.com/en-us/windows/win32/etw/fileio-opend),
[rename](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info),
[physical file ID](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_id_info),
[registry records](https://learn.microsoft.com/en-us/windows/win32/etw/registry-typegroup1),
[volatile key and disposition](https://learn.microsoft.com/en-us/windows/win32/api/winreg/nf-winreg-regcreatekeyexw),
[Job limits and WMI exclusion](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects).

## Highest-priority next env behavior: CODEX_SQLITE_HOME

#6 proved a real native resume/thread ID and configured values in the child;
not which DB was actually written. BAT and launcher pin it to package/sqlite;
the local data-file parser rejects overrides of this protected anchor.
In the existing real BAT -> pinned CLI -> local synthetic provider fixture,
intentionally inherit CODEX_SQLITE_HOME pointing to a fresh empty scratch peer,
not a real host path. First/second turn must report the same synthetic UUID.
After both processes close, demand exactly one new/changed package SQLite
state DB containing that thread, no default-home state change and a still
entirely empty decoy (including unexpected names). Clone only the synthetic
DB and its WAL to package tmp before SELECT so the observer cannot touch the
source SHM. A separate log database observation is allowed and reported,
not confused with session state. This is neither whole host write monitoring
nor evidence of real account login. A second optional negative configuration
can validate the documented env.local.ps1 protected-variable refusal.

The independent sqlite_home_gate.py is ready for fixture wiring. It has not
been added to the pinned resume QA fixture or package. Six tests use actual
local SQLite/WAL, blank owned decoy, wrong UUID/path/file names and link
negative controls; no live CLI or account execution.

## Local results and decision

13 ETW model/controller tests and 6 synthetic SQLite tests passed on Linux.
Tested explicit caps, scoped stop/collision, independent consumer deadline,
loss/counter mismatch, wrong rename object/key/completion, forged parent
source, negative registry, fixture cleanup and native platform refusal.
No actual Windows ETW ABI/provider/throughput or product acceptance proved.

GO only for a separately authorized single fixture-only native calibration.
NO-GO for another full acceptance job via uncalibrated ETW or ProcMon alone.
No Windows, CI, product/ZIP, or release changes were made.
