"""Check a complete Process Monitor CSV for one owned Windows test process tree.

The capture must be made on a disposable Windows runner, started before the
seed process and stopped after its children exit. This checks the documented CSV
export; it is not a collector and cannot prove event loss/coverage by itself.
No raw trace rows, account/command text or host paths are emitted.
"""
from __future__ import annotations

import argparse
import csv
import json
import ntpath
import re
from collections import Counter
from pathlib import Path

PARENT = re.compile(r"(?:^|,\s*)Parent PID:\s*([0-9]+)(?:\D|$)", re.I)
MUTATIONS = {
    "WriteFile", "SetRenameInformationFile", "SetDispositionInformationFile",
    "SetLinkInformationFile", "SetEndOfFileInformationFile",
    "SetAllocationInformationFile", "SetBasicInformationFile",
    "RegSetValue", "RegCreateKey", "RegDeleteValue", "RegDeleteKey",
    "RegSetKeySecurity", "RegRenameKey", "SetSecurityFile",
}
STARTS = {"Process Start", "Process Create"}
EXIT = "Process Exit"


def canonical(value):
    if value.startswith(r"\\?\\"):
        raise ValueError("Unrecognized Windows device namespace")
    p = ntpath.normcase(ntpath.normpath(value))
    if not re.match(r"^[a-z]:\\", p) or ":" in p[2:]:
        raise ValueError("Expected a local drive path")
    return p


def within(path, root):
    try:
        return ntpath.commonpath((path, root)) == root
    except ValueError:
        return False


def check(rows, package, seed, system_images, positive):
    counts = Counter()
    package = canonical(package)
    system_images = {canonical(p) for p in system_images}
    positive = canonical(positive)
    if not within(positive, package):
        raise ValueError("Positive control must be owned by the package")
    live = set()
    started = set()
    seeded = False
    positive_seen = False
    for row in rows:
        pid = int(row["PID"])
        op = row["Operation"]
        result = row["Result"]
        path = row["Path"]
        detail = row["Detail"]
        if op in STARTS:
            # Process Create is often emitted on the *parent* PID; only
            # Process Start establishes the child identity and ordering.
            if op != "Process Start":
                continue
            m = PARENT.search(detail)
            ppid = int(m[1]) if m else None
            if pid in live:
                counts["process_order_unproved"] += 1
            live.discard(pid)
            if pid == seed and not seeded:
                seeded = True
            elif ppid not in live:
                if ppid in started:
                    counts["process_order_unproved"] += 1
                continue
            if ppid is None:
                counts["process_order_unproved"] += 1
            live.add(pid)
            started.add(pid)
        if pid not in live:
            continue
        if op == EXIT:
            live.discard(pid)
            continue
        counts["owned_events"] += 1
        if op in STARTS or op == "Load Image":
            try:
                resolved = canonical(path)
            except ValueError:
                counts["unresolved_image"] += 1
                continue
            if not within(resolved, package) and resolved not in system_images:
                counts["host_image"] += 1
            continue
        # Windows can express creation or truncation through a successful
        # CreateFile. Mere write-capable Open grants are conservatively tested
        # as outside attempts; they are not evidence of a completed mutation.
        write_open = op == "CreateFile" and bool(re.search(
            r"(?:Generic Write|Write Data|Append Data|Delete|Write Attributes|Write DAC|Write Owner)",
            detail, re.I))
        opened_as_mutation = op == "CreateFile" and bool(re.search(
            r"\bOpenResult:\s*(?:Created|Overwritten|Superseded)\b", detail, re.I))
        if op not in MUTATIONS and not write_open and not opened_as_mutation:
            continue
        try:
            resolved = canonical(path)
            own = within(resolved, package)
        except ValueError:
            resolved = ""
            own = False
        if not own:
            counts["outside_write" if result == "SUCCESS" and
                   (op in MUTATIONS or opened_as_mutation) else "outside_attempt"] += 1
            continue
        if result == "SUCCESS" and (op in MUTATIONS or opened_as_mutation):
            counts["observed_package_writes"] += 1
            positive_seen |= resolved == positive and op == "WriteFile"
        if op in {"SetRenameInformationFile", "SetLinkInformationFile"} and result == "SUCCESS":
            # The apparent path may be inside but the destination in Detail
            # may be outside. Unknown format is a failed proof, not a pass.
            m = re.search(r"(?:^|,\s*)FileName:\s*(.+)$", detail, re.I)
            try:
                target = canonical(m[1]) if m else ""
            except ValueError:
                target = ""
            if not target:
                counts["unresolved_mutation_target"] += 1
            elif not within(target, package):
                counts["outside_write"] += 1
    blockers = {"process_order_unproved","unresolved_image","host_image","outside_write",
                "outside_attempt","unresolved_mutation_target"}
    return {
        "pids": len(started), "counts": dict(counts), "positive_seen": positive_seen,
        "trace_has_complete_lifetimes": seeded and not live,
        "fail": not seeded or bool(live) or not positive_seen or any(counts[k] for k in blockers),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--csv", type=Path, required=True)
    p.add_argument("--package", required=True)
    p.add_argument("--seed-pid", type=int, required=True)
    p.add_argument("--positive-write", required=True)
    p.add_argument("--trusted-system-image", action="append", default=[])
    p.add_argument("--capture-completeness-reviewed", action="store_true",
                   help="Only after reviewing capture setup, no loss, and full process lifetime")
    args = p.parse_args()
    with args.csv.open(encoding="utf-8-sig", newline="") as trace:
        rows = csv.DictReader(trace)
        required = {"PID","Operation","Path","Result","Detail"}
        if not rows.fieldnames or not required.issubset(rows.fieldnames):
            raise ValueError("The trace is not a supported Process Monitor CSV")
        result = check(rows,args.package,args.seed_pid,args.trusted_system_image,args.positive_write)
    result["capture_completeness_reviewed"] = args.capture_completeness_reviewed
    print(json.dumps(result, sort_keys=True))
    return int(result["fail"] or not args.capture_completeness_reviewed)


if __name__ == "__main__":
    raise SystemExit(main())

