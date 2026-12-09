"""Unarmed grouped Windows QA: fixed names and safe, limited evidence."""
from __future__ import annotations
import json
import re

# Budgets total 53 min; allow time for verified archive preparation and bounded
# export; job-wide budget is still authoritative. Nothing here is a workflow.
GROUPS={
  "entrypoints":(480,("normal-bat-with-native-cli","actual-packaged-cli-surface","real-packaged-httpx-loopback")),
  "native-core":(900,("real-local-native-resume","portable-native-core-and-host","portable-native-relocated-provider")),
  "browser":(600,("portable-browser-host-and-chromium","portable-browser-mcp","portable-offline-converter-native","portable-course-and-ocr-local")),
  "documents-and-build":(660,("portable-office-package-native","portable-pyinstaller-onedir-runtime","portable-ssh-and-sftp-local")),
  "maintenance":(540,("portable-npm-root-sandbox","winps-portable-npm-npx-corepack","preserve-and-opt-in-cleanup","isolation-no-host-read-default")),
}
SOFT_PML=512_000_000
HARD_PML=544_000_000
HARD_CSV=920_000_000
SPOOL_BUDGET=2_500_000
EVIDENCE_CONTROLS=("trace-leading-write","trace-trailing-write")
STAGED_CANDIDATE="fd88d36fa57496f8e53b509f11051bd3bb186507"
MONITOR_STAGES=frozenset({
 "COLLECTOR_UNAVAILABLE","COLLECTOR_IDENTITY_MISMATCH","CAPTURE_READY_FAILED",
 "CAPTURE_SIZE_LIMIT","CAPTURE_MISSING","CAPTURE_EMPTY","CAPTURE_INVALID_FILE",
 "CAPTURE_STOP_FAILED","CAPTURE_AVAILABLE_NOT_REVIEWED","GROUP_DEADLINE",
 "OUTPUT_BUDGET","NATIVE_SPAWN_ERROR","NATIVE_RECEIPT_MISSING","EXPORT_MISSING",
 "EXPORT_SIZE_LIMIT","EXPORT_DEADLINE","AUDIT_INPUT_REJECTED","AUDIT_DRAFT_COUNTS_ONLY",
 "NOT_RUN_PREVIOUS_SAFETY_STOP","NATIVE_EXITED",
})
COUNTERS=frozenset({
 "owned_events","observed_package_writes","outside_write","outside_attempt",
 "unresolved_image","host_image","process_order_unproved","unresolved_mutation_target",
 "unresolved_owned_operation","witness_write",
})
PASS_NOTES=frozenset({
"WINDOWS_PYINSTALLER_PACKAGED_MODULE_ONEDIR_RELOCATED_EXECUTION=PASS",
"WINDOWS_PACKAGED_CHROMIUM_CONVERTER_FILE_ENTRY_AND_DOWNLOAD=PASS",
})

def int32(value):
    return type(value) is int and -(2**31) <= value < 2**32

def unique_keys(seq):
    out={}
    for key,value in seq:
        if key in out:
            raise ValueError("duplicate_receipt_key")
        out[key]=value
    return out

def parse_native_receipt(lines, group, sanitizer, *, functional_only=False):
    """Accept exact per-group keys only, plus fixed narrow tool receipts."""
    if group not in GROUPS:
        raise ValueError("unknown_group")
    known=set(GROUPS[group][1]+(() if functional_only else EVIDENCE_CONTROLS))
    reports=[]
    constants=[]
    receipts=[]
    for raw in lines:
        if len(raw)>2048:
            continue
        line=raw.rstrip("\r\n")
        if line in PASS_NOTES:
            constants.append(line)
        line_safe=sanitizer(raw)
        if line_safe:
            receipts.append(line_safe)
        prefix,sep,data=line.partition("=")
        if prefix!="WINDOWS_SCOPED_PROBES" or not sep:
            continue
        try:
            d=json.loads(data,object_pairs_hook=unique_keys)
        except ValueError:
            return None,[],[]
        if not isinstance(d,dict) or set(d)!=known or not all(int32(v) for v in d.values()):
            return None,[],[]
        reports.append(d)
    if len(reports)!=1 or len(receipts)>200:
        return None,[],[]
    return reports[0], sorted(set(constants)), receipts

def safe_trace_receipt(group, *, state, bytes_=None, counts=None,
                       pids=None, lifetimes=None, witnesses=None):
    if group not in GROUPS or state not in MONITOR_STAGES:
        raise ValueError("unknown_receipt_class")
    o={"group":group,"state":state,"capture_completeness_reviewed":False}
    for k,v in (("bytes",bytes_),("pids",pids)):
        if v is not None:
            if type(v) is not int or not 0<=v<2**63:
                raise ValueError("invalid_count")
            o[k]=v
    if counts is not None:
        if (not isinstance(counts,dict) or not set(counts)<=COUNTERS or
                not all(type(v) is int and 0<=v<2**63 for v in counts.values())):
            raise ValueError("unknown_counter")
        o["counts"]=counts
    if lifetimes is not None:
        if type(lifetimes) is not bool:
            raise ValueError("invalid_lifetime_flag")
        o["lifetimes"]=lifetimes
    if witnesses is not None:
        if not isinstance(witnesses,dict) or set(witnesses)!={"leading","trailing"} or not all(type(x)is bool for x in witnesses.values()):
            raise ValueError("invalid_witnesses")
        o["witnesses"]=witnesses
    return o
