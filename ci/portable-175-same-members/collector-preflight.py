"""Bounded disposable-Windows preflight; emits only exact stage classes."""
from __future__ import annotations
import hashlib
import json
import subprocess
import time

OK=b"PORTABLE_QA_ATTESTED"
TIMEOUTS={
    "WINPS_START":14,
    "COLLECTOR_SIGNATURE":35,
    "WINPS_SIGNATURE":24,
    "TASKKILL_SIGNATURE":24,
    "COLLECTOR_SLOT":8,
}
SIGNATURE_SUBJECTS={
    "COLLECTOR_SIGNATURE":"Microsoft Corporation",
    "WINPS_SIGNATURE":"Microsoft (Corporation|Windows)",
    "TASKKILL_SIGNATURE":"Microsoft (Corporation|Windows)",
}
MARKER="[Console]::Write('PORTABLE_QA_ATTESTED');"
# Lock down built-in attestation module resolution and the text transport;
# do not inherit modules/data from the profile or alter the product's env.
PS_BOOTSTRAP=("$env:PSModulePath=$PSHOME+'\\Modules'; "
              "[Console]::InputEncoding=[Text.UTF8Encoding]::new($false); "
              "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); ")
REASONS=frozenset({"TIMEOUT","START_ERROR","INVALID_SIGNATURE","SIGNATURE_CHECK_ERROR",
                   "COLLECTOR_BUSY","SLOT_QUERY_ERROR","UNEXPECTED_MARKER","NATIVE_NONZERO",
                   "HASH_MISMATCH","HASH_READ_ERROR","NONCANONICAL_SYSTEM_PATH"})
class PreflightRejected(ValueError):
    def __init__(self, receipt):
        self.receipt=receipt
        super().__init__(receipt["stage"]+":"+receipt["reason"])

def report(stage, status, started, output, *, reason=None, limit=None, exit_code=None):
    valid=set(TIMEOUTS)|{"SYSTEM32_PATH","COLLECTOR_BINARY"}
    if stage not in valid or status not in {"PASS","FAIL"} or (status=="FAIL")!=(reason in REASONS):
        raise ValueError("preflight_receipt_schema")
    value={"elapsed_ms":max(0,round(1000*(time.monotonic()-started))),
           "stage":stage,"status":status}
    if limit is not None:value["timeout_seconds"]=limit
    if exit_code is not None:
        if not isinstance(exit_code,int) or not -(2**31)<=exit_code<2**32:
            raise ValueError("preflight_invalid_exit")
        value["exit"]=exit_code
    if reason is not None:value["reason"]=reason
    output("PORTABLE_COLLECTOR_PREFLIGHT="+json.dumps(value,sort_keys=True,separators=(",",":")))
    if status=="FAIL":raise PreflightRejected(value)

def validate_system_paths(get_paths, *, output=print):
    began=time.monotonic()
    try: paths=get_paths()
    except (ValueError,KeyError,OSError): report("SYSTEM32_PATH","FAIL",began,output,reason="NONCANONICAL_SYSTEM_PATH")
    report("SYSTEM32_PATH","PASS",began,output)
    return paths

def hash_binary(collector, expected, *, output=print):
    began=time.monotonic()
    try:
        if not 1<=collector.stat().st_size<=6_000_000:
            report("COLLECTOR_BINARY","FAIL",began,output,reason="HASH_READ_ERROR")
        with collector.open("rb") as f:
            actual=hashlib.file_digest(f,"sha256").hexdigest()
    except OSError:
        report("COLLECTOR_BINARY","FAIL",began,output,reason="HASH_READ_ERROR")
    if actual!=expected:
        report("COLLECTOR_BINARY","FAIL",began,output,reason="HASH_MISMATCH")
    report("COLLECTOR_BINARY","PASS",began,output)

def classify_exit(stage, code):
    if stage in SIGNATURE_SUBJECTS:
        return {41:"INVALID_SIGNATURE",42:"SIGNATURE_CHECK_ERROR"}.get(code,"NATIVE_NONZERO")
    if stage=="COLLECTOR_SLOT":
        return {43:"COLLECTOR_BUSY",44:"SLOT_QUERY_ERROR"}.get(code,"NATIVE_NONZERO")
    return "NATIVE_NONZERO"

def execute_stage(stage, engine, env, *, target=None, runner=subprocess.run,
                  limits=TIMEOUTS, output=print):
    if stage not in TIMEOUTS:raise ValueError("collector_stage_unknown")
    timeout=limits[stage]
    if not 0<timeout<=TIMEOUTS[stage]:raise ValueError("collector_stage_limit")
    bounded={k:v for k,v in env.items() if k!="PORTABLE_QA_SIGNATURE_TARGET"}
    if stage in SIGNATURE_SUBJECTS:
        if target is None:raise ValueError("collector_signature_target_required")
        bounded["PORTABLE_QA_SIGNATURE_TARGET"]=str(target)
        subject=SIGNATURE_SUBJECTS[stage]
        ps=("$ErrorActionPreference='Stop'; try { "
            "$s=Microsoft.PowerShell.Security\\Get-AuthenticodeSignature -LiteralPath $env:PORTABLE_QA_SIGNATURE_TARGET; "
            "if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch '"+subject+"'){exit 41}; "
            "} catch {exit 42}; "+MARKER)
    elif stage=="COLLECTOR_SLOT":
        if target is not None:raise ValueError("unexpected_signature_target")
        ps=("$ErrorActionPreference='Stop'; try { "
            "$n=@(Microsoft.PowerShell.Management\\Get-Process -ErrorAction Stop | Where-Object { $_.ProcessName -in @('Procmon','Procmon64','Procmon64a') });"
            "if($n.Count -ne 0){exit 43}; } catch {exit 44}; "+MARKER)
    else:
        if target is not None:raise ValueError("unexpected_signature_target")
        ps=MARKER
    started=time.monotonic()
    try:
        r=runner([str(engine),"-NoLogo","-NoProfile","-NonInteractive","-Command",PS_BOOTSTRAP+ps],
                  env=bounded,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                  timeout=timeout,check=False)
    except subprocess.TimeoutExpired:
        report(stage,"FAIL",started,output,reason="TIMEOUT",limit=timeout)
    except (OSError,subprocess.SubprocessError):
        report(stage,"FAIL",started,output,reason="START_ERROR",limit=timeout)
    if r.returncode:
        report(stage,"FAIL",started,output,reason=classify_exit(stage,r.returncode),exit_code=r.returncode,limit=timeout)
    if r.stdout!=OK:
        report(stage,"FAIL",started,output,reason="UNEXPECTED_MARKER",limit=timeout)
    report(stage,"PASS",started,output,limit=timeout)

def verify_platform(engine, taskkill, env, *, output=print):
    for stage,target in (("WINPS_START",None),("WINPS_SIGNATURE",engine),("TASKKILL_SIGNATURE",taskkill)):
        execute_stage(stage,engine,env,target=target,output=output)

def verify_telemetry(collector, engine, env, expected, *, output=print):
    # An occupied collector is a stop, not permission to terminate another instance.
    execute_stage("COLLECTOR_SLOT",engine,env,output=output)
    hash_binary(collector,expected,output=output)
    execute_stage("COLLECTOR_SIGNATURE",engine,env,target=collector,output=output)

def verify(collector, engine, taskkill, env, expected, *, runner=subprocess.run,
           limits=TIMEOUTS, output=print):
    hash_binary(collector,expected,output=output)
    for stage,target in (
            ("WINPS_START",None),
            ("COLLECTOR_SIGNATURE",collector),
            ("WINPS_SIGNATURE",engine),
            ("TASKKILL_SIGNATURE",taskkill),
            ("COLLECTOR_SLOT",None)):
        execute_stage(stage,engine,env,target=target,runner=runner,limits=limits,output=output)
