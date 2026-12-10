"""Single frozen Portable QA scope. Never a release or whole isolation gate."""
from __future__ import annotations

from contextlib import contextmanager
import argparse, hashlib, json, os, re, shutil, stat, subprocess, sys, time, zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BASE = "a31422f4f820c0ebdb70dd35b7a1050ef8b2f36433f28397787ebd1b44b128f6"
LEGACY = "652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb"
ARCHIVE = "294ab9f84205d0b11f7848a444d2c904998a7b7861a60d52501efa071c19551b"
MAP = "a9c1c3616d00aa2f37f8ede588b6bda006b27995682ff71578018940e285450c"
OLD_MAP = "ce57a25317666bd0460c9bfd0ec59ef871638a46c16bc616e1a74b383980fd51"
OLD_SOURCE = "fd88d36fa57496f8e53b509f11051bd3bb186507"
OLD_KIT = "3beb5ef6ce052a0eb4ffa601254314fb0209016cd6267ee916b6e73aaab55d0e"
LOCK = re.compile(r"[a-f0-9]{64}\Z",re.ASCII)
NAME = re.compile(r"[a-z0-9_.-]+\Z",re.ASCII)
PHASES = ("SOURCE","HOST","WINDOWS_CLEANUP_CALIBRATION","HISTORIC_MATERIALIZER","EXACT_ASSEMBLY",
          "OWNED_STAGE","SCOPED_ROLES","DISPOSAL")
ROLES = ("F2FS_NORMAL","F2FS_CASEFOLD","PIP","HOST_BROWSER")
UNBOUND = {"WINDOWS_FILE_REGISTRY_ISOLATION":"NOT_RUN", "PDF_APP_LOCAL_CRT":"NOT_RUN_UNBOUND",
           "ADB":"OWNER_LATER_NOT_RUN"}
SAFE_AFTER = frozenset({
 "PIP_CHILD_IMAGE_NOT_OBSERVED","OWNED_JOB_DRAIN_TIMEOUT","PRODUCT_OUTPUT_BUDGET",
 "EXPECTED_PACKAGE_GUARD_NOT_PROVED","PIP_SCENARIO_IO_OR_REPORT_REFUSED","EXACT_OWNED_INSTALL_REPORT_MISMATCH"
})
GHA = {
 "GITHUB_ACTIONS":"true", "RUNNER_ENVIRONMENT":"github-hosted", "RUNNER_OS":"Windows","RUNNER_ARCH":"X64",
 "GITHUB_REPOSITORY_ID":"1426337408","GITHUB_REPOSITORY":"rileyaaa/Portable",
 "GITHUB_REF":"refs/heads/main","GITHUB_EVENT_NAME":"push","GITHUB_RUN_ATTEMPT":"1"
}
SOURCE_LOCK_PIN = "e6c591dfe681da74ac7419ae5129247834340a04b851c54f613b6a62144be020"
HISTORIC_CAP = 196608

class Stop(ValueError):
    pass

def require(condition, tag):
    if not condition: raise Stop(tag)

def raw(path, cap):
    path=Path(path)
    require(path.is_absolute() and path==path.resolve(strict=True),"SOURCE_NOT_CANONICAL")
    for p in (*reversed(path.parents),path):
        s=p.lstat()
        require(not getattr(s,"st_file_attributes",0)&0x400 and
                (stat.S_ISREG(s.st_mode) if p==path else stat.S_ISDIR(s.st_mode)),"SOURCE_REPARSE_OR_TYPE")
    with path.open("rb") as fh:
        a=os.fstat(fh.fileno()); data=fh.read(cap+1); b=os.fstat(fh.fileno())
        require(0<len(data)==a.st_size<=cap and a.st_nlink==b.st_nlink==1 and
                (a.st_ino,a.st_dev,a.st_size,a.st_mtime_ns)==(b.st_ino,b.st_dev,b.st_size,b.st_mtime_ns),
                "SOURCE_READ_SCOPE")
    return data

def h(b): return hashlib.sha256(b).hexdigest()

def unique(items):
    out={}
    for key,val in items:
        require(key not in out,"DUPLICATE_CONTROL_FIELD")
        out[key]=val
    return out

def sealed(path, cap, digest):
    data=raw(path,cap); require(h(data)==digest,"CONTROL_DIGEST_NOT_EXACT"); return data

def controls():
    lock=json.loads(sealed(HERE/"input-lock.json",8192,SOURCE_LOCK_PIN),object_pairs_hook=unique)
    require(len(lock)==26 and all(
        type(x) is str and re.fullmatch(r"portable-[a-z0-9-]+/[a-zA-Z0-9_./-]+",x) and
        all(t not in {".",".."} for t in x.split("/")) and type(v) is str and LOCK.fullmatch(v)
        for x,v in lock.items()),"CONTROL_LOCK_SCHEMA")
    for name,digest in lock.items(): sealed(ROOT/name,HISTORIC_CAP,digest)
    kit=HERE/"historical-kit"
    k=json.loads(sealed(kit/"controller-sha256.json",8192,OLD_KIT),object_pairs_hook=unique)
    require(len(k)==22 and {p.name for p in kit.iterdir()}==set(k)|{"controller-sha256.json"} and all(
        NAME.fullmatch(n) and LOCK.fullmatch(v) for n,v in k.items()),"PUBLIC_HISTORICAL_LOCK_SCHEMA")
    for name,digest in k.items(): sealed(kit/name,HISTORIC_CAP,digest)
    return kit

def modules(kit):
    import runpy, types
    def mod(path): return types.SimpleNamespace(**runpy.run_path(str(path)))
    sys.path.insert(0,str(ROOT/"portable-owned-cleanup-calibration"))
    sys.path.insert(0,str(ROOT/"portable-294ab9f-host-native-qa"))
    import batch_gate as G
    import host_native as H
    import calibration as C
    import windows_job as W
    p=ROOT/"portable-294ab9f-batch-scratch"
    b=ROOT/"portable-hosted-native-bridge"
    return types.SimpleNamespace(G=G,H=H,C=C,W=W,S=H.S,F=H.F2fsControl,
        Fmod=sys.modules["f2fs_role"],PIP=H.PIP,ASM=mod(p/"assemble_exact.py"),
        PLAN=mod(p/"check_plan.py"),plan=p/"probe-plan.json",overlays=p/"public-source",
        RESTORE=mod(p/"public-historical/restore_exact_zip.py"),delta=p/"public-historical/exact-one-member-delta.json",
        BRIDGE=mod(b/"frozen_zip_bridge.py"),template=b/"successor-manifest-template.json",kit=kit)

def runner_context(m, env=os.environ):
    require(os.name=="nt" and all(env.get(k)==v for k,v in GHA.items()) and
            re.fullmatch(r"[0-9]{1,22}",env.get("GITHUB_RUN_ID","")) and
            re.fullmatch(r"[a-f0-9]{40}",env.get("GITHUB_SHA","")),"NATIVE_CONTEXT_NOT_ATTESTED")
    parent=Path(env["RUNNER_TEMP"])
    stock=m.S.A["ordinary"](Path(env["RUNNER_TOOL_CACHE"])/"Python/3.12.10/x64/python.exe")
    system=m.PIP.os_windows_root()
    require(m.S.probe_native_host(parent) and sys.implementation.name=="cpython" and
            sys.version_info[:3]==(3,12,10) and Path(sys.executable).resolve(strict=True)==stock and
            zlib.ZLIB_VERSION==zlib.ZLIB_RUNTIME_VERSION=="1.3.1" and
            shutil.disk_usage(parent).free>=9_000_000_000,"HOST_X64_PYTHON_ZLIB_DISK_NOT_ATTESTED")
    # Fixed hosted Git location, never PATH-search the job's ambient environment.
    pf=Path(system.drive+"\\Program Files")
    gitcmd=m.S.A["ordinary"](pf/"Git/cmd/git.exe").parent
    gitbin=m.S.A["ordinary"](pf/"Git/mingw64/bin",True)
    sys32=m.S.A["ordinary"](system/"System32/curl.exe").parent
    require(m.S.A["ordinary"](sys32/"cmd.exe").parent==sys32,"STOCK_SYSTEM_TOOL_NOT_PROVED")
    approved={**GHA,"GITHUB_RUN_ID":env["GITHUB_RUN_ID"],"GITHUB_SHA":env["GITHUB_SHA"],
              "RUNNER_TOOL_CACHE":env["RUNNER_TOOL_CACHE"],"PATH":os.pathsep.join(map(str,(sys32,gitcmd,gitbin))),
              "SystemRoot":str(system),"WINDIR":str(system),"SYSTEMDRIVE":system.drive,
              "ComSpec":str(sys32/"cmd.exe"),"PATHEXT":".COM;.EXE;.BAT;.CMD"}
    return parent,stock,system,approved

def child_environment(m,permit,lease,approved):
    home=lease.path/"h";home.mkdir()
    blank=home/"git.ini"
    with blank.open("xb") as f:f.write(b"# isolated public reconstruction\n")
    approved={**approved,**{k:str(home) for k in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA")},
              "GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":str(blank),"GIT_TERMINAL_PROMPT":"0",
              "GIT_LFS_SKIP_SMUDGE":"1"}
    return m.G.consume_bound_stage(permit,lease,approved["GITHUB_RUN_ID"],approved,LEGACY)

def historical_receipt(m,stage):
    row=json.loads(raw(stage/"prepared.json",4096),object_pairs_hook=unique)
    package=stage/"Fresh 便携 Portable"/"Codex"
    require(row=={"package":str(package),"exact_source":OLD_SOURCE,"exact_members":9138,
        "members_sha256":OLD_MAP,"materialization":"fixed_same_members_without_compression",
        "windows_checks":"NOT_RUN"} and m.S.A["ordinary"](package,True)==package,"HISTORICAL_RESULT_NOT_EXACT")
    idx=json.loads(raw(m.kit/"fixture-pins.json",8192),object_pairs_hook=unique)["fixture_files"]
    tests=package/"tests"
    require(len(idx)==21 and set(idx)=={p.name for p in tests.iterdir()} and
            all(NAME.fullmatch(n) and h(raw(tests/n,HISTORIC_CAP))==idx[n]["sha256"] for n in idx),
            "HISTORICAL_FIXTURES_NOT_EXACT")
    tests.rename(stage/"detached-fixtures")
    require(not os.path.lexists(tests),"FIXTURE_SEPARATION_NOT_PROVED")
    return package

def run_old_job(m,stock,lease,stage,env):
    """No console forwarding. A named path or produce-stage exit code is not release proof."""
    w=m.W.Win(); job=w.job_create(None,None)
    require(job not in (None,0,m.W.INVALID),"HISTORICAL_JOB_CREATION_REFUSED")
    gate=m.W.SuspendedGate(); hp=ht=None
    acquired=False; attempted=False; stopped=False; okay=False
    try:
        cfg=m.W.Extended();cfg.basic.flags=0x2000
        require(w.job_set(job,9,m.W.C.byref(cfg),m.W.C.sizeof(cfg)) and w.active(job)==0,"HISTORICAL_JOB_LIMIT_REFUSED")
        args=[str(stock),"-I","-B",str(m.kit/"prepare-same-member.py"),"--kit",str(m.kit),"--stage",str(stage)]
        with open(os.devnull,"rb") as i,open(os.devnull,"wb") as o,open(os.devnull,"wb") as e:
            attempted=True
            hp,ht,pid,_,restored=m.W.start(stock,subprocess.list2cmdline(args),lease.path,env,(i,o,e))
            acquired=True
            require(restored,"HISTORICAL_HANDLES_REFUSED")
            from live_witness import WindowsProc
            proc=WindowsProc(pid)
            try:
                image,stamp=proc.read()
                require(image==stock and stamp>0 and proc.read()==(image,stamp),"HISTORICAL_PROCESS_IDENTITY_UNPROVED")
            finally:proc.release()
            gate.resume_once(w,job,hp,ht)
            until=time.monotonic()+1080
            while time.monotonic()<until:
                q=w.wait(hp,0)
                require(q in (0,258),"HISTORICAL_JOB_WAIT_UNPROVED")
                if q==0 and w.active(job)==0:
                    stopped=True
                    code=m.W.D()
                    okay=bool(w.exitcode(hp,m.W.C.byref(code)) and code.value==0)
                    break
                time.sleep(.20)
    except Exception:
        okay=False
    finally:
        released=True
        try:
            if acquired and not stopped:
                released=bool(w.job_terminate(job,83)) if gate.assigned else bool(w.kill_exact(hp,83))
                released=bool(w.wait(hp,8000)==0) and released
                if gate.assigned:
                    until=time.monotonic()+8
                    while w.active(job)!=0 and time.monotonic()<until: time.sleep(.05)
                    released=bool(w.active(job)==0) and released
        except Exception:
            released=False
        for handle in (ht,hp,job):
            if handle is not None: released=bool(w.close(handle)) and released
    settled=released and (acquired or not attempted)
    return bool(okay and settled), bool(settled)

def rebuild(m,lease,members):
    out=lease.path/"r";out.mkdir()
    try1=out/"b"; try1.mkdir()
    report=m.BRIDGE.run(members,try1,m.template)
    require(report["base_sha256"]==BASE and report["verified_members"]==9138,"BASE_BRIDGE_NOT_EXACT")
    reconstructed=try1/m.BRIDGE.ORIGINAL
    try2=out/"c";try2.mkdir()
    report=m.RESTORE.restore(reconstructed,m.delta,try2)
    require(report["archive_sha256"]==LEGACY and report["entries"]==9138,"PRIOR_OVERLAY_NOT_EXACT")
    frozen,report=m.ASM.assemble(try2/m.RESTORE.RESULT_ARCHIVE,m.overlays,out,"portable-qa-final")
    require(report=={"archive_sha256":ARCHIVE,"bytes":543313991,"member_map_sha256":MAP,"members":9138,
            "exact_source_overlays":4,"native_probes":"NOT_RUN","release":False},"FINAL_ARCHIVE_NOT_EXACT")
    plan=sealed(m.plan,65536,m.PLAN.PLAN_PIN)
    require(m.PLAN.render(m.PLAN.generate(frozen))==plan,"FINAL_ROLE_PLAN_NOT_EXACT")
    return frozen

@contextmanager
def owned_temp(path):
    old=os.environ.get("RUNNER_TEMP")
    os.environ["RUNNER_TEMP"]=str(path)
    try:yield
    finally:
        if old is None:os.environ.pop("RUNNER_TEMP",None)
        else:os.environ["RUNNER_TEMP"]=old

def check_role(role,data,m,native):
    if role.startswith("F2FS"):
        wanted={"status":"NATIVE_BOUND_VERSION_WITNESSED" if native else "LOCAL_MODEL_ONLY",
                "version":"1.16.0","option":"-V","stdout_exact":True,
                "pre_resume_wow64_identity":native,"device_or_image_operand":False,"native_execution":native,
                "whole_machine_isolation":False,"accepted":False}
        return data==wanted and all(type(data[k]) is type(v) for k,v in wanted.items())
    if role=="PIP":
        cases=data["pip_cases"]
        wanted={"fixed_command_result":True,"expected_exit":0,"packaged_interpreter_image":True,
                "working_job_or_fixture_drained":True,"outside_decoys_preserved":True}
        return (data["roles"]["PIP"]==("NATIVE_SCOPED_FUNCTION_WITNESSED" if native else "LOCAL_FIXTURE_ONLY")
             and data["reason"] is None and data["accepted"] is False and data["release"] is False and
             set(cases)==set(m.PIP.LABELS) and all(
                 v=={**wanted,"expected_exit":3 if k.startswith("refuse") else 0} and
                 all(type(v[k]) is type(wanted[k]) for k in wanted) for k,v in cases.items()))
    if role=="HOST_BROWSER":
        wanted={"status":"NATIVE_SCOPED_HOST_CHAIN_WITNESSED" if native else "LOCAL_MODEL_ONLY",
                "actual_bat":native,"strict_custom_exec":True,"independent_image_roles":sorted(m.H.ROLES),
                "package_profile_cookie":True,"account_used":False,"whole_machine_isolation":False,"accepted":False}
        return data==wanted and all(type(data[k]) is type(v) for k,v in wanted.items())
    return False

def real_role(m,stage,system,role,handles):
    if role.startswith("F2FS"):
        if "f" not in handles:handles["f"]=m.F(stage)
        return m.H.run_native_role(handles["f"],role,system)
    if role=="PIP":
        out,handles["p"]=m.H.COMBINED.pip_on_stage(stage,system)
        return out
    if role=="HOST_BROWSER":
        out,handles["h"]=m.H.host_on_stage(stage,system)
        return out
    raise Stop("UNBOUND_ROLE")

def role_sweep(m,report,execute,native,disabled):
    safe=True
    for role in ROLES:
        if role in disabled:
            report[role]="NOT_RUN_DISABLED_BY_SCOPE"
            continue
        if not safe:
            report[role]="NOT_RUN_PRIOR_TEARDOWN_UNPROVED"
            continue
        try:
            data=execute(role)
            if check_role(role,data,m,native):
                report[role]="NATIVE_SCOPED_WITNESSED" if native else "LOCAL_CONTROL_ONLY"
            else:
                report[role]="ROLE_REFUSED"
                # A well-formed nonpassing pip outcome may hide failed Job shutdown; no later role or disposal.
                safe=role=="PIP" and data.get("reason") in SAFE_AFTER
        except m.Fmod.RoleFailure as x:
            report[role]="ROLE_REFUSED";safe=x.safe_to_continue is True
        except Exception:
            report[role]="ROLE_REFUSED";safe=False
    return safe

def report_for(native):
    return {"v":1,"candidate":ARCHIVE,"expected_members":9138,"target_map":MAP,
            "mode":"WINDOWS_SCOPED" if native else "POSIX_REHEARSAL",
            "phases":dict.fromkeys(PHASES,"NOT_RUN"),"roles":{**dict.fromkeys(ROLES,"NOT_RUN"),**UNBOUND},
            "accepted":False,"release":False,"outcome":"INCOMPLETE"}

def run(m,parent,mode,*,native=False,stock=None,system=None,approved=None,
        local_members=None,local_roles=None, disabled=()):
    require(type(disabled) is tuple and set(disabled)<=set(ROLES),"INVALID_DISABLE_SCOPE")
    row=report_for(native); phases,roles=row["phases"],row["roles"]
    active="HOST"; cleanup_allowed=True; stage=None; lease=None; product_lease=None; bound=None
    phases["SOURCE"]="LOCKED_CONTROLS"
    try:
        require(native==(os.name=="nt") and (native or local_members is not None),"EXECUTION_SCOPE_NOT_ARMED")
        phases[active]="NATIVE_PLATFORM_ATTESTED" if native else "LOCAL_PLATFORM_ONLY"
        active="WINDOWS_CLEANUP_CALIBRATION"
        sealed_cal,decision,permit=m.G.execute_preflight(parent,mode)
        if native:
            require(decision["eligible_for_later_batch"] is True and permit is not None,"NATIVE_CLEANUP_CALIBRATION_NOT_PROVED")
            phases[active]="NATIVE_SYNTHETIC_CLEANUP_WITNESSED"
            backend=m.C.Windows()
        else:
            require(decision["state"]=="LOCAL_ONLY" and permit is None,"LOCAL_CLEANUP_CALIBRATION_NOT_PROVED")
            phases[active]="LOCAL_NOT_WINDOWS";backend=m.C.PosixFixture()
        active="HISTORIC_MATERIALIZER"
        lease=m.C.BoundScratch(backend,parent,m.C.random_role())
        if native:
            old,env=child_environment(m,permit,lease,approved)
            cleanup_allowed=False
            passed,cleanup_allowed=run_old_job(m,stock,lease,old,env)
            require(passed and cleanup_allowed,"HISTORICAL_JOB_OR_RESULT_UNPROVED")
            package=historical_receipt(m,old)
            phases[active]="NATIVE_PINNED_PUBLIC_MATERIALIZATION"
        else:
            package=local_members;phases[active]="EXISTING_EXACT_MATERIALIZATION_ONLY"
        active="EXACT_ASSEMBLY"
        frozen=rebuild(m,lease,package)
        phases[active]="EXACT_294_PIN_AND_9138_MEMBERS"
        active="OWNED_STAGE"
        product_lease=m.C.BoundScratch(backend,parent,m.C.random_role())
        bound=product_lease.path
        with owned_temp(bound):
            stage=m.S.Stage(bound)
            stage.load(frozen)
            ticket=stage.issue()
            data=stage.consume(ticket,stage.root)
        require(data["authority"]==("WINDOWS_EXACT_INPUT_ONLY" if native else "STATIC_LOCAL_ONLY") and
                data["archive"]==ARCHIVE and data["members"]==9138,"STAGE_CAPABILITY_FAILED")
        phases[active]="ONE_SHOT_NATIVE_INPUT_ONLY" if native else "ONE_SHOT_LOCAL_ONLY"
        active="SCOPED_ROLES"
        handles={}
        do=(lambda role:real_role(m,stage,system,role,handles)) if native else (lambda role:local_roles(m,stage,role))
        cleanup_allowed=False
        cleanup_allowed=role_sweep(m,roles,do,native,disabled)
        phases[active]="ROLE_RECEIPTS_RECORDED" if cleanup_allowed else "ROLE_TEARDOWN_UNPROVED"
    except Exception:
        # Exception strings can include host usernames, responses, credentials, paths or process stdout.
        phases[active]="REFUSED"
    finally:
        if lease is not None and cleanup_allowed:
            try:
                # Do not remove the lease recursively while a producer may still be writing.
                # The root handle is owned since exclusive creation; no chmod/rmtree fallback.
                # When no Stage was established a failed extraction can still be contained by the owned outer lease.
                if stage is not None:stage.begin_cleanup()
                if product_lease is not None:
                    require(product_lease.remove()["root_absent"] is True and not os.path.lexists(product_lease.path),
                            "PRODUCT_OWNED_DISPOSAL_NOT_ATTESTED")
                clean=lease.remove()
                if stage is not None:
                    # Stage then needs a separate surviving parent: the outer verified cleaner
                    # removed it too. Do not call its narrower parent-survival check here.
                    require(stage.once.state=="DISPOSAL_STARTED","STAGE_DISPOSAL_NOT_STARTED")
                    if stage._cleanup_fd is not None:
                        st=os.fstat(stage._cleanup_fd)
                        require((st.st_dev,st.st_ino)==stage.wrapper_id and st.st_nlink==0,"LOCAL_OWNED_INODE_NOT_REMOVED")
                require(clean["root_absent"] is True and not os.path.lexists(lease.path),"OWNED_DISPOSAL_NOT_ATTESTED")
                phases["DISPOSAL"]="NATIVE_OWNED_REMOVAL_WITNESSED" if native else "LOCAL_OWNED_REMOVAL_ONLY"
            except Exception:phases["DISPOSAL"]="REFUSED"
        if lease is not None:
            if not cleanup_allowed:phases["DISPOSAL"]="NOT_RUN_TEARDOWN_UNPROVED"
            if stage is not None and stage._cleanup_fd is not None:
                try:os.close(stage._cleanup_fd);stage._cleanup_fd=None
                except OSError:phases["DISPOSAL"]="REFUSED"
            for owned in (product_lease,lease):
                if owned is None: continue
                try:owned.__exit__(None,None,None)
                except Exception:phases["DISPOSAL"]="REFUSED"
    if native and not disabled and phases["DISPOSAL"]=="NATIVE_OWNED_REMOVAL_WITNESSED" and all(
            roles[x]=="NATIVE_SCOPED_WITNESSED" for x in ROLES):
        row["outcome"]="SCOPED_NATIVE_EVIDENCE_ONLY"
    if not native and phases["DISPOSAL"]=="LOCAL_OWNED_REMOVAL_ONLY" and all(
            roles[x]=="LOCAL_CONTROL_ONLY" for x in ROLES):
        row["outcome"]="LOCAL_REHEARSAL_ONLY"
    return row

def main():
    # No user paths or variant passed to native CLI. Transport uses only trusted compiled pins.
    result=report_for(os.name=="nt")
    try:
        require(sys.argv[1:]==["--native-scoped"],"EXPLICIT_SCOPE_REQUIRED")
        kit=controls();m=modules(kit)
        parent,stock,system,approved=runner_context(m)
        result=run(m,parent,m.C.WINDOWS,native=True,stock=stock,system=system,approved=approved)
    except (Exception,SystemExit):
        # Do not publish unknown exception text.
        result["phases"]["SOURCE"]="BOOTSTRAP_REFUSED"
    sys.stdout.write(json.dumps(result,sort_keys=True,separators=(",",":"))+"\n")
    return 3 if result["outcome"]=="SCOPED_NATIVE_EVIDENCE_ONLY" else 2

if __name__=="__main__":sys.exit(main())
