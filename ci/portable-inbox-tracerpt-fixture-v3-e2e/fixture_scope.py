"""Reviewed producer/fixture helpers; no consumer, install or production."""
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
FILE_LAYOUT = {"inside":{"held-source.fixture"},"outside-decoy":{"held-moved-測試.fixture","independent-outside.fixture"}}
ROOT_FILES = {ETL,"job-gate","actor-pid.json","held-proof.json","decode-gate","trace.xml","summary.txt"}
P = C.c_void_p
I32 = C.c_int32
U32 = C.c_uint32


def stop(code):
    raise N.TraceError(code)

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
    return Path(env["RUNNER_TEMP"])/("portable-tracerpt-fixture-"+env["GITHUB_RUN_ID"]+"-"+nonce)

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
            wrapper=subprocess.Popen([sys.executable,"-I","-B",str(HERE/"tracerpt_pilot.py"),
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
            if wrapper.returncode!=0:
                if mode=="--fixture-child":
                    import bounded_receipts as diagnostic
                    stop(diagnostic.actor_reason(wrapper.returncode))
                if mode=="--tracerpt-child":
                    stop({113:"CHILD_SYSTEM_TOOL_PIN",114:"CHILD_EXPORT_REFUSED",115:"CHILD_EXPORT_TIMEOUT",
                          116:"CHILD_EXPORT_OUTPUT"}.get(wrapper.returncode,"OWNED_CHILD_FAILED"))
                stop("OWNED_CHILD_FAILED")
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
            wrapper.wait(timeout=2)

def clean_root(root, *, require_now_absent=True):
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
    if require_now_absent and (root.exists() or root.is_symlink()):stop("ROOT_CLEANUP_UNPROVED")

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
    d,v2=alias(root/"outside-decoy"/"held-moved-測試.fixture",raw["destination_nt"])
    o,v3=alias(root/"outside-decoy"/"independent-outside.fixture",raw["outside_nt"])
    m,_=alias(dll,raw["image_nt"])
    if len({v1,v2,v3})!=1:stop("FIXTURE_VOLUME_CORRELATION")
    key=r"Software\PortableTypedETW-"+nonce
    return dict(TraceSha256=digest,ChildPid=actor,WrapperPid=wrapper,JobMembershipAndDrain=True,
                OwnedSessionAndStop=True,BeforeAndAfterProducerLossProved=True,
                SameHeldAndIndependentlyReopenedFileId=True, RegistryCleanupProved=True,
                ProducerLoss=[0,0,0],Source=s,Destination=d,Outside=o,Module=m,
                Registry=[r"\REGISTRY\USER"+"\\"+sid+"\\"+key,r"HKCU"+"\\"+key,r"HKEY_CURRENT_USER"+"\\"+key],
                ProofFile=[str(root/"held-proof.json"),v2+str(root/"held-proof.json")[2:]])

def check_independent_files(root, proof, actor_path):
    # Truly independent controller reopen after the child exited; do not
    # accept an affidavit as the sole observation of identity or bytes.
    import runpy
    fixture=runpy.run_path(str(actor_path))
    api=fixture["Windows"]()
    src=root/"inside"/"held-source.fixture"
    if src.exists() or src.is_symlink():stop("RENAME_SOURCE_STILL_PRESENT")
    for name,id_key,alias_key in (("held-moved-測試.fixture","reopened_id","destination_nt"),
                                  ("independent-outside.fixture","outside_id","outside_nt")):
        p=root/"outside-decoy"/name
        normal_path(p)
        with api.handle(p,False) as h:
            if api.file_id(h)!=identity(proof[id_key]) or api.verify_name(h,p).casefold()!=proof[alias_key].casefold():
                stop("PARENT_FILE_IDENTITY_OR_PATH")
            api.read_once(h)
