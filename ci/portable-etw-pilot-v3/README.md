# Portable ETW isolated fixture-only v3

V2 reached a valid Windows ETW scope (0x06020307 flags, 0x02400001 modes,
64 MiB ETL limit and 64 KiB / min 16 / max 64 buffers) but failed before
spawning the fixture. V3 retains those controls. It normalizes the
documented Windows uppercase environment namespace before matching the
fixed allowlist, validates the OS directory through GetSystemDirectoryW
and never reads or inherits unrelated settings. The fixture and separate
ETL reader get the same fixed environment. Scope and native outcome
receipts contain only allowlisted diagnostic fields, not process paths,
environment values, account data, or raw ETL.

After an attempted fixture launch, cleanup requires both confirmed
owned logger stop and proven quiescence of the fixture Job. Ambiguous
native state is never described as an acceptance pass or cleaned up by
guessing. This does not execute the Portable candidate, any shipped tools,
real credentials, artifact upload, tag or release. It is a disposable
Windows calibration of synthetic operations only, not a full acceptance.

[Python Windows environment semantics](https://docs.python.org/3.12/library/os.html#os.environ)
and [Microsoft GetSystemDirectoryW](https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-getsystemdirectoryw).
