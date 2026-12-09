"""Unarmed, bounded Windows capture driver; emits only aggregate evidence.

No workflow exists for this draft. It deliberately cannot declare release
acceptance, even if all its currently implemented checks succeed.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import time

HERE=Path(__file__).resolve(strict=True).parent
proto=runpy.run_path(str(HERE/"harness_protocol.py"))
sanitize=runpy.run_path(str(HERE/"sanitize-receipts.py"))["sanitize"]
trace=runpy.run_path(str(HERE/"trace-scope.py"))
GROUPS=proto["GROUPS"]
BUDGET=proto["SPOOL_BUDGET"]
REPARSE=0x400
PIN_PM="aa0b10e936feea464348695f8a85a2dcafd2cb3dabd1d47d8a57e7594783b27b"
OS_ENV=("SystemRoot","WINDIR","SystemDrive","ComSpec","PATHEXT","OS","PROCESSOR_ARCHITECTURE",
        "RUNNER_TEMP","RUNNER_ENVIRONMENT","GITHUB_RUN_ID","GITHUB_ACTIONS")

def normal(p, *, directory=None, windows_system_component=False):
    for q in (*reversed(p.parents),p):
        s=q.lstat()
        if stat.S_ISLNK(s.st_mode) or getattr(s,"st_file_attributes",0)&REPARSE:
            raise ValueError("linked_scratch_path")
        if q != p or directory is True:
            if not stat.S_ISDIR(s.st_mode):
                raise ValueError("scratch_ancestor_not_directory")
        elif directory is False and (not stat.S_ISREG(s.st_mode) or (s.st_nlink!=1 and not windows_system_component)):
            raise ValueError("scratch_file_not_ordinary")
    return p

def trusted_system_paths():
    # WinSxS may create hard links to exact Microsoft system components.
    # Discover actual System32 through Win32, not a caller-supplied search path.
    import ctypes
    api=ctypes.WinDLL("kernel32",use_last_error=True).GetSystemDirectoryW
    api.argtypes=(ctypes.c_wchar_p,ctypes.c_uint)
    api.restype=ctypes.c_uint
    buf=ctypes.create_unicode_buffer(32768)
    length=api(buf,len(buf))
    if length==0 or length>=len(buf):
        raise ValueError("windows_sysdir")
    system32=Path(buf.value)
    if (not system32.is_absolute() or system32.name.casefold()!="system32"
            or system32.parent!=Path(os.environ["SystemRoot"])):
        raise ValueError("windows_system_directory_identity")
    normal(system32,directory=True)
    return tuple(normal(system32/p,directory=False,windows_system_component=True) for p in
                 ("WindowsPowerShell/v1.0/powershell.exe","taskkill.exe"))

def small_stat(p):
    try:
        i=p.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(i.st_mode) or i.st_nlink!=1 or getattr(i,"st_file_attributes",0)&REPARSE:
        raise ValueError("nonordinary_capture")
    return i.st_size

def delete_owned_file(p):
    if small_stat(p) is not None:
        p.unlink()

def capture_state(obj, hard=proto["HARD_PML"]):
    try: size=small_stat(obj)
    except ValueError: return "CAPTURE_INVALID_FILE",None
    if size is None:return "CAPTURE_MISSING",None
    if size==0:return "CAPTURE_EMPTY",0
    if size>hard:return "CAPTURE_SIZE_LIMIT",size
    return "CAPTURE_AVAILABLE_NOT_REVIEWED",size

def print_receipt(group,state,**kw):
    print("PORTABLE_GROUP_TRACE="+json.dumps(
        proto["safe_trace_receipt"](group,state=state,**kw),sort_keys=True,separators=(",",":")),flush=True)

def guard(stage, expected_map, expected_count):
    if os.name!="nt" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted" or os.environ.get("GITHUB_ACTIONS")!="true":
        raise ValueError("disposable_windows_required")
    runid=os.environ.get("GITHUB_RUN_ID","")
    if not re.fullmatch(r"[0-9]{1,20}",runid):
        raise ValueError("invalid_run_scope")
    runner=normal(Path(os.environ["RUNNER_TEMP"]).resolve(strict=True),directory=True)
    want=runner/("portable-175-qa-"+runid)
    if stage!=want:raise ValueError("bad_stage")
    normal(want,directory=True)
    rec=json.loads(normal(want/"prepared.json",directory=False).read_bytes())
    if (rec["exact_source"]!=proto["STAGED_CANDIDATE"] or rec["members_sha256"]!=expected_map
            or expected_count!=rec["exact_members"] or not 1<=expected_count<=20000):
        raise ValueError("incorrect_materialization_receipt")
    if not re.fullmatch(r"[0-9a-f]{64}",expected_map):
        raise ValueError("invalid_member_map")
    package=stage/"Fresh \u4fbf\u643a Portable"/"Codex"
    if Path(rec["package"])!=package: raise ValueError("receipt_root_mismatch")
    normal(package,directory=True)
    if not Path(sys.executable).samefile(normal(package/"tool/python/python.exe",directory=False)):
        raise ValueError("not_the_bundled_python")
    return package

def read_pi(collector, engine, taskkill, env):
    normal(collector,directory=False)
    with collector.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=PIN_PM:
            raise ValueError("collector_hash")
    e=dict(env,PORTABLE_PINNED_PROC_MON=str(collector),PORTABLE_QA_WINPS=str(engine),PORTABLE_QA_TASKKILL=str(taskkill))
    # Signature and isolation guard without interpolating a shell path.
    ps=" ".join((
        "$ErrorActionPreference='Stop';",
        "$s=Get-AuthenticodeSignature -LiteralPath $env:PORTABLE_PINNED_PROC_MON;",
        "if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Microsoft Corporation'){exit 41};",
        "foreach($p in @($env:PORTABLE_QA_WINPS,$env:PORTABLE_QA_TASKKILL)){",
        "$s=Get-AuthenticodeSignature -LiteralPath $p;",
        "if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Microsoft (Corporation|Windows)'){exit 43}};",
        "if(Get-Process -Name Procmon,Procmon64,Procmon64a -ErrorAction SilentlyContinue){exit 42};",
        "[Console]::Write('PORTABLE_COLLECTOR_SIG_OK');",
    ))
    r=subprocess.run([engine,"-NoProfile","-NonInteractive","-Command",ps],env=e,
                     stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                     timeout=25,check=False)
    if r.returncode or r.stdout!=b"PORTABLE_COLLECTOR_SIG_OK":
        raise ValueError("collector_signature_or_already_busy")

def no_output_process(args, *, cwd, env):
    return subprocess.Popen([str(a) for a in args],cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def stop_collector(collector, owned, where, env):
    if owned.poll() is None:
        p=no_output_process([collector,"/Terminate"],cwd=where,env=env)
        try:
            p.wait(timeout=25)
            owned.wait(timeout=25)
        except subprocess.TimeoutExpired:
            if p.poll() is None:p.terminate()
            if owned.poll() is None:owned.terminate()
            return False
    return True

def kill_owned_group(taskkill, child, env, root):
    # Only the child process handle started by this controller, never by name.
    if child.poll() is not None:return
    p=no_output_process([taskkill,"/PID",str(child.pid),"/T","/F"],cwd=root,env=env)
    try:
        p.wait(timeout=20)
        child.wait(timeout=20)
    except subprocess.TimeoutExpired:
        if p.poll() is None:p.terminate()
        if child.poll() is None:child.terminate()
        raise ValueError("owned_group_could_not_be_closed")

def export_csv(collector, pml, csv, directory, env):
    exp=no_output_process([collector,"/Quiet","/OpenLog",pml,"/SaveAs",csv],cwd=directory,env=env)
    start=time.monotonic()
    state="EXPORT_MISSING"
    try:
        while exp.poll() is None:
            n=small_stat(csv)
            if n is not None and n>proto["HARD_CSV"]:
                state="EXPORT_SIZE_LIMIT"
                return state,n
            if time.monotonic()-start>=110:
                return "EXPORT_DEADLINE",n
            time.sleep(.5)
        n=small_stat(csv)
        if exp.returncode or not n:return "EXPORT_MISSING",n
        if n>proto["HARD_CSV"]:return "EXPORT_SIZE_LIMIT",n
        return "CAPTURE_AVAILABLE_NOT_REVIEWED",n
    finally:
        if exp.poll() is None:
            exp.terminate()
            try:exp.wait(timeout=10)
            except subprocess.TimeoutExpired:exp.kill()

def signed_observed(csv, seed, sys_root, engine, env):
    import csv as table
    with trace["trace_reader"](csv) as f:
        rows=table.DictReader(f)
        if not rows.fieldnames or not {"PID","Operation","Result","Path","Detail"}<=set(rows.fieldnames):
            raise ValueError("csv_schema")
        selected=trace["observed_windows_candidates"](rows,seed,str(sys_root))
    if len(selected)>512:raise ValueError("unexpected_system_image_inventory")
    # Signed *image loads* may be admitted; never exempt writes to them.
    ps=" ".join((
        "$ErrorActionPreference='Stop';",
        "$items=[Console]::In.ReadToEnd()|ConvertFrom-Json;",
        "$a=@(foreach($p in $items){$s=Get-AuthenticodeSignature -LiteralPath $p;",
        "if($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'Microsoft (Corporation|Windows)'){$p}});",
        "[Console]::Write((ConvertTo-Json -InputObject $a -Compress));",
    ))
    a=subprocess.run([engine,"-NoProfile","-NonInteractive","-Command",ps],env=env,
                     input=json.dumps(selected,ensure_ascii=True).encode("ascii"),
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60,check=False)
    if a.returncode:raise ValueError("system_image_attestation")
    signed=json.loads(a.stdout.decode("utf-8-sig"))
    if not isinstance(signed,list) or not all(isinstance(p,str) and p in selected for p in signed):
        raise ValueError("unsigned_image")
    return signed

def unknown_owned_operations(rows, seed, checker):
    # Do not silently call an unfamiliar write/mutation operation harmless.
    # This bounded classifier supplements the previous checked operation set
    # and never proves that every Windows operation is covered.
    active=set()
    seeded=False
    unknown=0
    new_family=re.compile(r"^(?:Write|Set|Delete|Rename|Reg(?:Set|Delete|Create|Rename|Load|Restore|Replace|Flush)|FastIoWrite)",re.I)
    for row in rows:
        pid=int(row["PID"])
        op=row["Operation"]
        if op=="Process Start":
            m=checker.PARENT.search(row["Detail"])
            parent=int(m[1]) if m else None
            active.discard(pid)
            if pid==seed and not seeded:
                seeded=True
                active.add(pid)
            elif parent in active:
                active.add(pid)
        elif op=="Process Exit":
            active.discard(pid)
        elif pid in active and op not in checker.MUTATIONS and op!="CreateFile" and new_family.match(op):
            unknown+=1
    return unknown

def audit_group(csv, seed, package, witness, signed, tool):
    import csv as table
    spec=importlib.util.spec_from_file_location("verified_candidate_capture_check",tool)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    reports={}
    for name,path in witness.items():
        with trace["trace_reader"](csv) as f:
            reports[name]=mod.check(table.DictReader(f),str(package),seed,signed,str(path))
    start=reports["leading"]
    end=reports["trailing"]
    if start["counts"]!=end["counts"] or start["pids"]!=end["pids"]:
        raise ValueError("capture_changed_while_auditing")
    counters=dict(start["counts"])
    with trace["trace_reader"](csv) as f:
        unresolved=unknown_owned_operations(table.DictReader(f),seed,mod)
    if unresolved:
        counters["unresolved_owned_operation"]=unresolved
    return {"counts":counters,"pids":start["pids"],
            "lifetimes":start["trace_has_complete_lifetimes"] and end["trace_has_complete_lifetimes"],
            "witnesses":{"leading":start["positive_seen"],"trailing":end["positive_seen"]}}

def main():
    a=argparse.ArgumentParser()
    a.add_argument("--stage",required=True,type=Path)
    a.add_argument("--expected-member-map",required=True)
    a.add_argument("--expected-members",required=True,type=int)
    q=a.parse_args()
    stage=q.stage.absolute()
    package=guard(stage,q.expected_member_map,q.expected_members)
    capture=normal(stage/"monitor",directory=True)
    exe=normal(capture/"tool/Procmon64.exe",directory=False)
    engine,taskkill=trusted_system_paths()
    env={k:os.environ[k] for k in OS_ENV if k in os.environ}
    env["PATH"]=str(Path(env["SystemRoot"])/"System32")
    env["PSModuleAnalysisCachePath"]="NUL"
    read_pi(exe,engine,taskkill,env)
    with (capture/"one-owned-controller.lock").open("xb") as lock:
        lock.write(b"Disposable validation only.")
    tmp=package/"tmp"
    tmp.mkdir(exist_ok=True)
    groups_spool=normal(tmp,directory=True)/"native-qa-spool"
    groups_spool.mkdir(exist_ok=False)
    sysroot=Path(env["SystemRoot"])
    native=normal(package/"tests/run-native-group.ps1",directory=False)
    audit=normal(package/"tests/check_candidate_windows_trace.py",directory=False)
    for name,(timeout,_) in GROUPS.items():
        scratch=capture/name
        scratch.mkdir()
        # Synthetic caller locations outside the package prevent package bugs
        # from looking portable merely because the harness pre-redirected HOME.
        host=scratch/"synthetic-caller"
        host.mkdir()
        bound=dict(env)
        for k in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA","PROGRAMDATA","ALLUSERSPROFILE","TEMP","TMP","TMPDIR"):
            f=host/k
            f.mkdir()
            bound[k]=str(f)
        pml=scratch/"group.pml"
        csv=scratch/"group.csv"
        buf=groups_spool/(name+".stdout")
        err=groups_spool/(name+".stderr")
        monitor=None; child=None; broken=None; pml_size=None; seed=None
        try:
            monitor=no_output_process([exe,"/AcceptEula","/Quiet","/Minimized","/BackingFile",pml],cwd=scratch,env=env)
            ready=no_output_process([exe,"/WaitForIdle"],cwd=scratch,env=env)
            try: known=ready.wait(timeout=30)
            except subprocess.TimeoutExpired:
                ready.terminate()
                known=-1
            if known:
                print_receipt(name,state="CAPTURE_READY_FAILED")
                break
            with buf.open("xb") as out,err.open("xb") as stderr:
                child=subprocess.Popen([engine,"-NoLogo","-NoProfile","-NonInteractive","-File",native,
                                        "-Package",package,"-Group",name],cwd=package,env=bound,
                                       stdin=subprocess.DEVNULL,stdout=out,stderr=stderr)
                seed=child.pid
                start=time.monotonic()
                while child.poll() is None:
                    pml_size=small_stat(pml)
                    if pml_size is not None and pml_size>=proto["SOFT_PML"] and broken is None:
                        broken="CAPTURE_SIZE_LIMIT"
                        if not stop_collector(exe,monitor,scratch,env):
                            broken="CAPTURE_STOP_FAILED"
                    output=(small_stat(buf) or 0)+(small_stat(err) or 0)
                    if output>BUDGET or time.monotonic()-start>=timeout:
                        stage0="OUTPUT_BUDGET" if output>BUDGET else "GROUP_DEADLINE"
                        kill_owned_group(taskkill,child,env,package)
                        print_receipt(name,state=stage0)
                        return 7
                    time.sleep(1)
        except (subprocess.SubprocessError,OSError,ValueError):
            if child is not None and child.poll() is None:
                kill_owned_group(taskkill,child,env,package)
            print_receipt(name,state="NATIVE_SPAWN_ERROR")
            return 7
        finally:
            if monitor is not None and not stop_collector(exe,monitor,scratch,env):
                broken="CAPTURE_STOP_FAILED"
        if (small_stat(buf) or 0)+(small_stat(err) or 0)>BUDGET:
            print_receipt(name,state="OUTPUT_BUDGET")
        else:
            with buf.open("r",encoding="utf-8",errors="replace") as lines:
                summary,notes,detail=proto["parse_native_receipt"](lines,name,sanitize)
            if summary is None:
                print_receipt(name,state="NATIVE_RECEIPT_MISSING")
            else:
                print("PORTABLE_GROUP_PROBES="+json.dumps({"group":name,"native_exit":child.returncode,"probes":summary},
                                                                sort_keys=True,separators=(",",":")),flush=True)
                for line in notes+detail: print(line,flush=True)
        if broken:
            print_receipt(name,state=broken,bytes_=pml_size)
            if broken=="CAPTURE_STOP_FAILED":return 7
            for own in (pml,buf,err): delete_owned_file(own)
            continue
        state,n=capture_state(pml)
        if state!="CAPTURE_AVAILABLE_NOT_REVIEWED":
            print_receipt(name,state=state,bytes_=n)
            if state!="CAPTURE_INVALID_FILE":
                for own in (pml,buf,err): delete_owned_file(own)
            continue
        try:
            state,m=export_csv(exe,pml,csv,scratch,env)
            if state!="CAPTURE_AVAILABLE_NOT_REVIEWED":
                print_receipt(name,state=state,bytes_=m)
                continue
            witness={x:package/"tmp/qa-trace-witness"/(name+"-"+x+".txt") for x in ("leading","trailing")}
            signed=signed_observed(csv,seed,sysroot,engine,env)
            result=audit_group(csv,seed,package,witness,signed,audit)
            print_receipt(name,state="AUDIT_DRAFT_COUNTS_ONLY",bytes_=n,**result)
        except (ValueError,OSError,subprocess.SubprocessError):
            print_receipt(name,state="AUDIT_INPUT_REJECTED",bytes_=n)
        finally:
            for own in (pml,csv,buf,err):
                delete_owned_file(own)
    # Completeness/loss cannot be proved by this reader. Keep the gate open.
    print('PORTABLE_WINDOWS_ACCEPTANCE={"capture_completeness_reviewed":false,"native_adb":"NOT_RUN","release_gate":"NOT_ACCEPTED"}',flush=True)
    return 7

if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (ValueError,KeyError,OSError,subprocess.SubprocessError) as exc:
        print("PORTABLE_GROUP_DRIVER_ABORT="+type(exc).__name__)
        raise SystemExit(7) from None
