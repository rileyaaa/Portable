# Final diagnostic-only Windows ETW fixture pilot (v4)

This is a bounded disposable GitHub-hosted Windows fixture, not Portable
product verification, candidate execution or publishing. This repeats
the same native file/rename/registry/image and Job child fixture as v3,
using the unchanged exact controller scope, loss checks, and acceptance
decision. The parent receives a closed set of per-field header predicates
and bounded operation counters, not an ETL file or raw event payloads.
The additional file-name metadata budget is 512 requests; budget
exhaustion is counted, never treated as completeness. No new event filter
or alternative actor/operation rules can create a positive verdict.

Inputs are pinned source text at the exact pushed commit, not checked-out
product code or artifacts. Only the main exact marker is armed once;
automatic retries are not intended. The job uses no external secrets,
shared account data, releases, uploads or candidate executables. All
specimen paths and registry state are synthetic and ephemeral. Earlier
pilot kits are retained as history. Even a fixture calibration PASS
would not establish package isolation or authorize the next product run.
