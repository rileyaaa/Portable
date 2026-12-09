"""Controller for a disposable Windows-only synthetic trace. Never a release."""
from __future__ import annotations
import ctypes as C
import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent
# Python -I deliberately drops script directory. Use the exact verified source
# directory, never PYTHONPATH, CWD, a repository checkout or the product ZIP.
sys.path.insert(0, str(HERE))
import etw_native as N
from pinned_job import ProcessJob
from registry_witness import RegistryWitness

RUN_PATTERN = r"[1-9][0-9]{0,19}"
NONCE_PATTERN = r"[a-f0-9]{32}"
SHA_PATTERN = r"[a-f0-9]{64}"
GATE_BYTES = b"JOB_SCOPED"
SCOPE = dict(enable_flags=0x06020307,log_file_mode=0x02400001,maximum_file_size=64,
             buffer_size=64,minimum_buffers=16,maximum_buffers=64)
ETL = "fixture.etl"
LOSSES = ("events_lost", "log_buffers_lost", "realtime_buffers_lost")
FILE_LAYOUT = {"inside":{"held-source.fixture"},"outside-decoy":{"held-moved.fixture","independent-outside.fixture"}}
ROOT_FILES = {ETL,"job-gate","actor-pid.json","held-proof.json",
              "typed-verified-input.json","reader-gate","typed-out.jsonl","preflight-gate","preflight-out.jsonl"}
NATIVE_DOTNET_SHA = "64a0b49be5cce1c90c1d980fc195eb851be503fc6c66a314df5ccfd06308b0cd"
FEATURE_FILES = {"FixtureApiPreflight.dll","FixtureApiPreflight.runtimeconfig.json","FixtureApiPreflight.deps.json"}
STEPS = {"identity","build_pin","managed_preflight","producer","fixture","stop_and_cleanup",
         "typed_witnesses","final_cleanup","complete"}
PUBLIC_PASS = {
    "fixture":"CORRELATED_SYNTHETIC_ONLY","product":"NOT_RUN",
    "held_rename_and_destination":True,"issue_actor":True,"outside_positive":True,
    "registry_positive":True,"image_positive":True,"producer_loss":0,
    "final_lost_events":0,"final_lost_buffers":0
}
P = C.c_void_p
I32 = C.c_int32
U32 = C.c_uint32


def stop(code):
    raise N.TraceError(code)


def public(stage, **extra):
    if stage not in STEPS:stop("STAGE_ALIAS_UNEXPECTED")
    # Callers pass only fixed booleans and small counts; never stringify native
    # errors, logs, input files, identities, private absolute paths or tokens.
    print("PORTABLE_TYPED_CAL=" + json.dumps(dict(stage=stage,product="NOT_RUN",**extra),sort_keys=True),flush=True)


def normal_path(path, *, directory=False):
    for p in (*reversed(path.parents),path):
        s=p.lstat()
        file=(p==path and not directory)
        if (getattr(s,"st_file_attributes",0)&0x400 or stat.S_ISLNK(s.st_mode)
            or (file and not (stat.S_ISREG(s.st_mode) and s.st_nlink==1))
            or (not file and not stat.S_ISDIR(s.st_mode))):
            stop("PATH_IDENTITY_UNPROVED")
    return s


def own_env(source=None, *, system_directory=None, require_native=True):
    if require_native and (os.name!="nt" or sys.implementation.name!="cpython" or
        sys.version_info<(3,11) or C.sizeof(P)!=8):
        stop("WINDOWS_X64_HOSTED_ONLY")
    incoming=os.environ if source is None else source
    keys={"SYSTEMROOT","RUNNER_TEMP","RUNNER_ENVIRONMENT","GITHUB_ACTIONS","GITHUB_REPOSITORY_ID","GITHUB_RUN_ID"}
    e={}
    for key in incoming:
        if not isinstance(key,str) or not key.isascii() or key.upper() not in keys:continue
        k=key.upper()
        if k in e:stop("DUPLICATE_WINDOWS_ENV")
        v=incoming[key]
        if not isinstance(v,str) or not 0<len(v)<=2048 or any(ord(c)<32 for c in v):
            stop("UNSAFE_ENV")
        e[k]=v
    if (set(e)!=keys or e["GITHUB_ACTIONS"]!="true" or e["RUNNER_ENVIRONMENT"]!="github-hosted"
        or e["GITHUB_REPOSITORY_ID"]!="1426337408" or re.fullmatch(RUN_PATTERN,e["GITHUB_RUN_ID"]) is None):
        stop("EXACT_OWNED_JOB_REQUIRED")
    for k in ("SYSTEMROOT","RUNNER_TEMP"):
        windows_path(e[k])
    if system_directory is None:
        k=C.WinDLL("kernel32.dll",use_last_error=True,winmode=0x800)
        f=k.GetSystemDirectoryW
        f.argtypes=(C.c_wchar_p,U32);f.restype=U32
        out=C.create_unicode_buffer(2048)
        if not 0<f(out,len(out))<len(out):stop("NATIVE_SYSTEM_DIRECTORY")
        system_directory=out.value
    if windows_path(system_directory)!=ntpath.join(windows_path(e["SYSTEMROOT"]),"system32"):
        stop("SYSTEMROOT_ALIAS_MISMATCH")
    e["PATH"]=system_directory
    # The owner later marks HOST path and TEMP under a rooted scratch clone.
    return e


def windows_path(s):
    if (not isinstance(s,str) or re.fullmatch(r"[A-Za-z]:",ntpath.splitdrive(s)[0]) is None
        or not ntpath.isabs(s) or ntpath.normpath(s)!=s or "/" in s or ":" in s[2:]
        or any(ord(c)<32 for c in s)):
        stop("NOT_ORDINARY_ABSOLUTE_DOS_PATH")
    return s.casefold()


def stage_path(env, nonce):
    if re.fullmatch(NONCE_PATTERN,nonce) is None:stop("FIXTURE_NONCE")
    return Path(env["RUNNER_TEMP"])/("portable-wpt-fixture-"+env["GITHUB_RUN_ID"]+"-"+nonce)


def sha(path, *, cap):
    size=normal_path(path).st_size
    if not 0<size<=cap:stop("DIGEST_BYTE_BOUND")
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def nodup(pairs):
    d={}
    for k,v in pairs:
        if k in d:stop("FILE_DUPLICATE_JSON_MEMBER")
        d[k]=v
    return d


def read_json(path, cap=8192):
    if not 0<normal_path(path).st_size<=cap:stop("PRIVATE_JSON_SIZE")
    return json.loads(path.read_bytes(),object_pairs_hook=nodup)


def put_json(path, v):
    b=json.dumps(v,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode("ascii")
    if not 0<len(b)<=16384:stop("PRIVATE_JSON_BOUND")
    with path.open("xb") as f:f.write(b)


def wait_gate(gate, seconds=6):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        try:
            if normal_path(gate).st_size==len(GATE_BYTES) and gate.read_bytes()==GATE_BYTES:return
        except FileNotFoundError:
            pass
        time.sleep(.02)
    stop("GATE_DEADLINE_OR_IDENTITY")


def confirmed_loss(v):
    # Check actual values and types even if a receipt omits keys; False/=0
    # is intentionally not a valid reading. Never manufacture missing loss.
    if any(type(v.get(key)) is not int or v[key]!=0 for key in LOSSES):
        stop("PRODUCER_LOSS_OR_MISSING")
    if type(v.get("buffers_written")) is not int or v["buffers_written"]<0:
        stop("PRODUCER_BUFFER_COUNTER_UNPROVED")
    return v["buffers_written"]


class Owner(N.OwnedSession):
    ever_started=False

    def query(self):
        self.ever_started=True
        return super().query()

    def absence(self):
        # Name is used solely for read-only absence, never to stop another
        # session. For QUERY/STOP actual controller uses only its own handle
        # with GUID readback, retaining production-proven limits.
        b,_=self.buffer(own=False)
        rc=self.api.control(0,N.SESSION,b,0)
        if rc!=N.INSTANCE_NOT_FOUND:stop("NAMED_SESSION_ALREADY_PRESENT_OR_UNKNOWN")

    def __enter__(self):
        if N.REQUEST_SCOPE!=SCOPE:stop("PINNED_PRODUCER_SCOPE_CHANGED")
        self.absence()
        return super().__enter__()

    def checkpoint(self):
        self.sample()
        return confirmed_loss(self.query())

    def final(self, before, midway, after):
        if self.active or not self.stop_verified or self.cap_hit or not self.stop_stats:
            stop("STOP_OR_ABSENCE_UNPROVED")
        # After stopping the known owner, parent calls this before reader.
        self.absence()
        n=confirmed_loss(self.stop_stats)
        if not 0<=before<=midway<=after<=n or n<=0:stop("PRODUCER_BUFFERS_NOT_MONOTONE")
        self.captured_hash=sha(self.etl,cap=N.SOFT_BYTES-1)
        return n


class JobAccounting(C.Structure):
    _fields_=[("times",C.c_int64*4),("faults",U32),("total",U32),("active",U32),("terminated",U32)]


def job_state(job):
    fn=job.k.QueryInformationJobObject
    fn.argtypes=(P,I32,P,U32,P);fn.restype=I32
    a=JobAccounting()
    if not fn(job.handle,1,C.byref(a),C.sizeof(a),None):stop("JOB_COUNTERS")
    return (a.total,a.active,a.terminated)


def close_exact(child):
    f=getattr(getattr(child,"_handle",None),"Close",None)
    if not callable(f):stop("CHILD_HANDLE_RELEASE_UNPROVED")
    f()


def maybe_no_console():
    # A no-console worker should not create a surprise conhost Job member.
    return getattr(subprocess,"CREATE_NO_WINDOW",0)


def launch_gated(mode, nonce, root, env, gate_name, out_name=None, sample=lambda:None, limit=8):
    gate=root/gate_name
    wrapper=None
    go=False
    artifact=root/out_name if out_name else None
    try:
        with ProcessJob() as job:
            wrapper=subprocess.Popen([sys.executable,"-I","-B",str(HERE/"typed_controller.py"),
                                      mode,nonce],cwd=root,env=env,stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                      creationflags=maybe_no_console())
            job.place(wrapper)
            with gate.open("xb") as f:f.write(GATE_BYTES)
            go=True
            stop_at=time.monotonic()+limit
            while wrapper.poll() is None and time.monotonic()<stop_at:
                sample()
                if artifact is not None:
                    try:
                        if normal_path(artifact).st_size>4096:stop("READER_OUTPUT_CAP")
                    except FileNotFoundError:
                        pass
                time.sleep(.025)
            if wrapper.poll() is None:stop("OWNED_CHILD_DEADLINE")
            if wrapper.returncode!=0:stop("OWNED_CHILD_FAILED")
            pid=wrapper.pid
            close_exact(wrapper)
            while time.monotonic()<stop_at:
                sample()
                if job_state(job)==(2,0,0):return pid
                time.sleep(.02)
            stop("JOB_DRAIN_UNPROVED")
    finally:
        if wrapper is not None and wrapper.poll() is None:
            if not go:wrapper.terminate() # harmless gate waiter not scoped yet
            wrapper.wait(timeout=2) # scoped job handle was already closed


def clean_root(root):
    # Inventory before deleting anything. Don't follow links/reparse points
    # or delete unrelated entries even on a malicious/malformed fixture.
    normal_path(root,directory=True)
    items=list(root.iterdir())
    nested={}
    for entry in items:
        if entry.name in ROOT_FILES:normal_path(entry)
        elif entry.name in FILE_LAYOUT:
            normal_path(entry,directory=True)
            children=list(entry.iterdir())
            if not {c.name for c in children}<=FILE_LAYOUT[entry.name]:stop("UNKNOWN_CLEANUP_CHILD")
            for child in children:normal_path(child)
            nested[entry]=children
        else:stop("UNKNOWN_CLEANUP_ENTRY")
    for p in items:
        if p in nested:
            for c in nested[p]:c.unlink()
            p.rmdir()
        else:p.unlink()
    root.rmdir()
    if root.exists() or root.is_symlink():stop("ROOT_CLEANUP_UNPROVED")


def alias(path, nt_name):
    path=str(path)
    suffix=windows_path(path)[2:]
    if not isinstance(nt_name,str) or len(nt_name)>2048 or any(ord(c)<32 for c in nt_name):
        stop("NATIVE_PATH_ALIAS_FIELD")
    n=nt_name.casefold()
    if not n.endswith(suffix) or re.fullmatch(r"\\device\\harddiskvolume[0-9]{1,10}",n[:-len(suffix)]) is None:
        stop("NATIVE_PATH_ALIAS_NOT_EXACT")
    return [path,nt_name], n[:-len(suffix)]


def identity(row):
    if (not isinstance(row,list) or len(row)!=2 or type(row[0]) is not int or not 0<row[0]<2**64
        or not isinstance(row[1],str) or re.fullmatch(NONCE_PATTERN,row[1]) is None or int(row[1],16)==0):
        stop("WINDOWS_FILE_ID_UNPROVED")
    return tuple(row)


PROOF_KEYS={"pid","nonce","source_nt","destination_nt","outside_nt","image_nt","source_id","reopened_id",
            "outside_id","sid","registry_disposition","same_open_handle_before_after","readback_verified"}


def controller_input(raw, *, root, nonce, wrapper, actor, dll, digest, parent_registry_absent, registry_sid):
    if (set(raw)!=PROOF_KEYS or type(raw["pid"]) is not int or raw["pid"]!=actor or type(actor) is not int
        or not actor>1 or type(wrapper) is not int or not wrapper>1 or actor==wrapper
        or raw["nonce"]!=nonce or raw["sid"]!=registry_sid
        or re.fullmatch(NONCE_PATTERN,nonce) is None or re.fullmatch(SHA_PATTERN,digest) is None
        or raw["registry_disposition"]!="created_deleted" or parent_registry_absent is not True
        or raw["same_open_handle_before_after"] is not True or raw["readback_verified"] is not True):
        stop("FIXTURE_NATIVE_RESULT_UNPROVED")
    sid=raw["sid"]
    if not isinstance(sid,str) or re.fullmatch(r"S-1-(?:[0-9]{1,20}-){1,14}[0-9]{1,20}",sid) is None:
        stop("FIXTURE_SID_UNPROVED")
    src, reopened, distinct=(identity(raw[x]) for x in ("source_id","reopened_id","outside_id"))
    if src!=reopened or distinct==src or distinct[0]!=src[0]:stop("FIXTURE_IDENTITY_CORRELATION")
    s,v1=alias(root/"inside"/"held-source.fixture",raw["source_nt"])
    d,v2=alias(root/"outside-decoy"/"held-moved.fixture",raw["destination_nt"])
    o,v3=alias(root/"outside-decoy"/"independent-outside.fixture",raw["outside_nt"])
    m,_=alias(dll,raw["image_nt"])
    if len({v1,v2,v3})!=1:stop("FIXTURE_VOLUME_CORRELATION")
    key=r"Software\PortableTypedETW-"+nonce
    return dict(TraceSha256=digest,ChildPid=actor,WrapperPid=wrapper,JobMembershipAndDrain=True,
                OwnedSessionAndStop=True,BeforeAndAfterProducerLossProved=True,
                SameHeldAndIndependentlyReopenedFileId=True, RegistryCleanupProved=True,
                ProducerLoss=[0,0,0],Source=s,Destination=d,Outside=o,Module=m,
                Registry=[r"\REGISTRY\USER"+"\\"+sid+"\\"+key,r"HKCU"+"\\"+key,r"HKEY_CURRENT_USER"+"\\"+key])

def checked_build(env, receipt_sha):
    # Upstream, the separately pinned build step must perform genuine signed
    # restore and runtime checks. Don't create this receipt from self-report
    # flags alone, and never authorize this step based on host dist-tags.
    base=Path(env["RUNNER_TEMP"])/("portable-typed-build-"+env["GITHUB_RUN_ID"])
    receipt=base/"verified-build.json"
    if (re.fullmatch(SHA_PATTERN,receipt_sha) is None
        or sha(receipt,cap=2_000_000)!=receipt_sha):
        stop("ATTESTED_BUILD_INPUT_UNPROVED")
    q=read_json(receipt,2_000_000)
    if (not isinstance(q,dict) or set(q)!={"sdk","runtime","package_count","verified_signed_locked_outputs","members"}
        or q["sdk"]!="10.0.405" or q["runtime"]!="10.0.16" or type(q["package_count"]) is not int
        or q["package_count"]!=26 or q["verified_signed_locked_outputs"] is not True):
        stop("BUILD_ATTESTATION_FIELDS")
    dotnet, app=owned_tools(env)
    files=q["members"]
    if not isinstance(files,dict) or not 30<=len(files)<=7_000:
        stop("BUILD_ATTESTATION_MEMBERS")
    known=set()
    for sub in ("sdk","out"):
        top=base/sub
        normal_path(top,directory=True)
        for folder,dirs,items in os.walk(top,followlinks=False):
            parent=Path(folder)
            for name in dirs:normal_path(parent/name,directory=True)
            for name in items:
                f=parent/name
                if len(known)>=7000:stop("BUILD_MEMBER_COUNT_CAP")
                rel=f.relative_to(base).as_posix()
                digest=files.get(rel)
                if not isinstance(digest,str) or re.fullmatch(SHA_PATTERN,digest) is None or sha(f,cap=96*1024*1024)!=digest:
                    stop("BUILD_MEMBER_DIGEST")
                known.add(rel)
    if (known!=set(files) or not all("out/"+k in known for k in FEATURE_FILES) or
        not any(name.startswith("out/wpt/Catalog/") for name in known) or
        files.get("sdk/dotnet.exe")!=NATIVE_DOTNET_SHA):
        stop("BUILD_MEMBERS_LAYOUT_UNPROVED")
    return dotnet,app


def owned_tools(env):
    b=Path(env["RUNNER_TEMP"])/("portable-typed-build-"+env["GITHUB_RUN_ID"])
    host=b/"sdk"/"dotnet.exe";app=b/"out"/"FixtureApiPreflight.dll"
    normal_path(host);normal_path(app)
    return host,app


def result(path, expected):
    if not 0<normal_path(path).st_size<=4096:stop("TYPED_RESULT_SIZE")
    lines=path.read_bytes().splitlines()
    prefix=b"PORTABLE_TRACEPROCESSING_STAGE="
    if len(lines)!=1 or not lines[0].startswith(prefix):stop("TYPED_RESULT_ENVELOPE")
    data=json.loads(lines[0][len(prefix):],object_pairs_hook=nodup)
    if type(data) is not dict or set(data)!=set(expected) or any(
        type(data[key]) is not type(value) or data[key]!=value for key,value in expected.items()):
        stop("TYPED_RESULT_INCOMPLETE")


def run_wrapper(mode, env, nonce):
    root=stage_path(env,nonce)
    if Path.cwd().absolute()!=root:stop("WRAPPER_ROOT_UNPROVED")
    normal_path(root,directory=True)
    env.update(TEMP=str(root),TMP=str(root))
    if mode=="--fixture-child":
        wait_gate(root/"job-gate")
        child=subprocess.Popen([sys.executable,"-I","-B",str(HERE/"held-fixture-rename.py"),nonce],
            cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,creationflags=maybe_no_console())
        try:
            put_json(root/"actor-pid.json",{"pid":child.pid})
            return child.wait(timeout=6)
        finally:
            if child.poll() is None:child.terminate();child.wait(timeout=1)
            close_exact(child)
    if mode not in {"--managed-preflight","--typed-reader"}:stop("UNEXPECTED_WRAPPER")
    pre=mode=="--managed-preflight"
    wait_gate(root/("preflight-gate" if pre else "reader-gate"))
    host,app=owned_tools(env)
    if sha(host,cap=2_000_000)!=NATIVE_DOTNET_SHA:stop("OWNED_DOTNET_HOST_CHANGED")
    env.update(DOTNET_CLI_HOME=str(root),DOTNET_NOLOGO="1",DOTNET_CLI_TELEMETRY_OPTOUT="1",
        DOTNET_ROOT=str(host.parent),DOTNET_MULTILEVEL_LOOKUP="0")
    argv=[str(host),str(app)]
    if not pre:argv.extend(["--read-fixture",str(root)])
    with (root/("preflight-out.jsonl" if pre else "typed-out.jsonl")).open("xb") as stdout:
        child=subprocess.Popen(argv,cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=stdout,
            stderr=subprocess.DEVNULL,creationflags=maybe_no_console())
        try:return child.wait(timeout=6 if pre else 21)
        finally:
            if child.poll() is None:child.terminate();child.wait(timeout=2)
            close_exact(child)


def check_independent_files(root, proof, actor_path):
    # Truly independent controller reopen after the child exited; do not
    # accept an affidavit as the sole observation of identity or bytes.
    import runpy
    fixture=runpy.run_path(str(actor_path))
    api=fixture["Windows"]()
    src=root/"inside"/"held-source.fixture"
    if src.exists() or src.is_symlink():stop("RENAME_SOURCE_STILL_PRESENT")
    for name,id_key,alias_key in (("held-moved.fixture","reopened_id","destination_nt"),
                                  ("independent-outside.fixture","outside_id","outside_nt")):
        p=root/"outside-decoy"/name
        normal_path(p)
        with api.handle(p,False) as h:
            if api.file_id(h)!=identity(proof[id_key]) or api.verify_name(h,p).casefold()!=proof[alias_key].casefold():
                stop("PARENT_FILE_IDENTITY_OR_PATH")
            api.read_once(h)


def run(env, receipt_sha):
    current="identity"
    launch_env=dict(env)
    nonce=uuid4().hex
    root=stage_path(env,nonce)
    made=False
    owner=None
    reg=None
    attempted_fixture=False
    try:
        windows_path(str(root))
        normal_path(root.parent,directory=True)
        current="build_pin"
        checked_build(env,receipt_sha)
        root.mkdir(exist_ok=False)
        made=True
        normal_path(root,directory=True)
        launch_env.update(TEMP=str(root),TMP=str(root))
        current="managed_preflight"
        launch_gated("--managed-preflight",nonce,root,launch_env,"preflight-gate","preflight-out.jsonl")
        result(root/"preflight-out.jsonl",{"typed_managed_contract":True,"capture":"NOT_RUN","product":"NOT_RUN"})
        # The in-trace actor only accepts these three exact slots; remove
        # preflight data before tracing so no earlier activity is confused.
        (root/"preflight-gate").unlink()
        (root/"preflight-out.jsonl").unlink()
        public("managed_preflight",accepted=True)
        current="producer"
        reg=RegistryWitness()
        key="PortableTypedETW-"+nonce
        if not reg.registry_absent(key):stop("SYNTHETIC_REGISTRY_COLLISION")
        reg_sid=reg.sid()
        owner=Owner(N.Native(),root/ETL)
        with owner as trace:
            before=trace.checkpoint()
            current="fixture"
            midpoint=before
            next_query=time.monotonic()+.20
            def sample():
                nonlocal midpoint,next_query
                trace.sample()
                if time.monotonic()>=next_query:
                    v=trace.checkpoint()
                    if v<midpoint:stop("PRODUCER_BUFFERS_NOT_MONOTONE")
                    midpoint=v
                    next_query=time.monotonic()+.20
            attempted_fixture=True
            wrapper=launch_gated("--fixture-child",nonce,root,launch_env,"job-gate",sample=sample)
            after=trace.checkpoint()
        current="stop_and_cleanup"
        n=owner.final(before,midpoint,after)
        present=reg.registry_absent(key)
        if not present:stop("OWNED_KEY_CLEANUP_UNPROVED")
        public("producer",start_owned=True,final_owned=True,buffers_written=n,
               active_losses=[0,0,0],final_losses=[0,0,0],all_checks_before_consumer=True)
        proof=read_json(root/"held-proof.json")
        actor=read_json(root/"actor-pid.json")
        if type(actor) is not dict or set(actor)!={"pid"} or type(proof) is not dict:
            stop("FIXTURE_WITNESS_RECEIPT")
        image=Path(sys.base_prefix)/"DLLs"/"winsound.pyd"
        normal_path(image)
        input=controller_input(proof,root=root,nonce=nonce,wrapper=wrapper,actor=actor["pid"],dll=image,
            digest=owner.captured_hash,parent_registry_absent=present,registry_sid=reg_sid)
        check_independent_files(root,proof,HERE/"held-fixture-rename.py")
        put_json(root/"typed-verified-input.json",input)
        public("fixture",job_drained=True,independent_file_id_128=True,registry_absence=True)
        current="typed_witnesses"
        launch_gated("--typed-reader",nonce,root,launch_env,"reader-gate","typed-out.jsonl",limit=25)
        result(root/"typed-out.jsonl",PUBLIC_PASS)
        if sha(root/ETL,cap=N.SOFT_BYTES-1)!=owner.captured_hash:stop("TRACE_BYTES_CHANGED")
        public("typed_witnesses",accepted=True)
    except Exception:
        public(current,accepted=False)
        raise
    finally:
        if made:
            # Never unlink a live logger's file or delete arbitrary keys.
            # A killed fixture key was created VOLATILE, and the disposable
            # VM unload is the outer stop; report cleanup unproved if present.
            if (owner is not None and (owner.active or (owner.ever_started and not owner.stop_verified))
                    or attempted_fixture and not reg.registry_absent("PortableTypedETW-"+nonce)):
                public("final_cleanup",accepted=False)
                stop("LIVE_OR_UNPROVED_OWNED_OBJECT")
            try:
                clean_root(root)
            except Exception:
                public("final_cleanup",accepted=False)
                raise
            public("final_cleanup",accepted=True)
    public("complete",fixture="CORRELATED_SYNTHETIC_ONLY",accepted=True)
    return 0


def checked_sources(expected):
    # Digest passed by an authentic pinned source gate, not self-generated.
    # These files have a fixed allowlisted source directory on the runner.
    lock=HERE/"CONTROLLER-SHA256.json"
    if re.fullmatch(SHA_PATTERN,expected) is None or sha(lock,cap=8_192)!=expected:
        stop("SOURCE_SEAL_UNPROVED")
    files=read_json(lock)
    names={"etw_native.py","scope_readback.py","pinned_job.py","registry_witness.py","held-fixture-rename.py",
           "typed_controller.py","global.json","NuGet.Config","FixtureApiPreflight.csproj","Program.cs",
           "TraceFixtureReader.cs","test_controller.py","test_held_record.py","DECISION.md",
           "prepare_typed_build.py","test_build_prepare.py","sealed-nupkg-input-lock.json",
           "sealed-toolkit-x64-full-copy-map.json"}
    if set(files)!=names:
        stop("SOURCE_SEAL_MEMBER_SET")
    for name,digest in files.items():
        if not isinstance(digest,str) or re.fullmatch(SHA_PATTERN,digest) is None or sha(HERE/name,cap=64*1024)!=digest:stop("SOURCE_SEAL_MEMBER_DIGEST")


def main():
    env=own_env()
    if len(sys.argv) != 3:stop("WRONG_CONTROLLER_ARGUMENTS")
    mode,value=sys.argv[1:]
    if mode=="--run":
        normal_path(HERE,directory=True)
        if HERE != Path(env["RUNNER_TEMP"])/("portable-typed-source-"+env["GITHUB_RUN_ID"]):
            stop("WRONG_OWNED_SOURCE_PATH")
        # Native run requires hashes supplied by a separate pinned
        # disposable CI parent. This bundle does NOT include a trigger.
        checked_sources(os.environ.get("TP_OWNER_SOURCE_SHA256",""))
        return run(env,value)
    return run_wrapper(mode,env,value)


if __name__=="__main__":
    try:raise SystemExit(main())
    except (OSError,ValueError,subprocess.SubprocessError,KeyError,TypeError):
        raise SystemExit(7) from None
