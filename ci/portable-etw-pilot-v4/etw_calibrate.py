"""Fixture-only native Windows pilot. Never ships, never starts a real login."""
from __future__ import annotations
import argparse
import ctypes as C
from pathlib import Path
import hashlib
import importlib.util
import json
import ntpath
import os
import re
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import time
from uuid import uuid4

HERE=Path(__file__).resolve().parent
JOB_FILE_SHA="6d36dbdbec4b98104b51f985eeba5411a14b030249aff42d0fa616cd2dca05a2"
SYSTEM_WINMODE=0x800
QW=chr(92)
TIMEOUT=6.0
KEY_PREFIX="PortableEtwCal-"
SCOPE_DIRS={"package-fixture":"entry.pending","outside-fixture":"entry.arrived"}


def load(name):
    spec=importlib.util.spec_from_file_location(name,HERE/(name+".py"))
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m
    spec.loader.exec_module(m)
    return m


N=load("etw_native")
E=load("etw_evidence")
U32=C.c_uint32; I32=C.c_int32; P=C.c_void_p
INVALID=2**(8*struct.calcsize("P"))-1


def emit(stage,**kwargs):
    print("PORTABLE_ETW_CAL="+json.dumps(dict(stage=stage,**kwargs),sort_keys=True,separators=(",",":")),flush=True)


def guard():
    run=os.environ.get("GITHUB_RUN_ID","")
    if (os.name!="nt" or sys.implementation.name!="cpython" or sys.version_info<(3,11)
            or struct.calcsize("P")!=8 or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted"
            or os.environ.get("GITHUB_ACTIONS")!="true" or not re.fullmatch(r"[1-9][0-9]{0,19}",run)):
        raise N.TraceError("DISPOSABLE_WINDOWS_REQUIRED")
    temp=Path(os.environ["RUNNER_TEMP"]).absolute()
    if not temp.is_absolute() or not re.fullmatch(r"[A-Za-z]:",temp.drive):
        raise N.TraceError("RUNNER_SCRATCH_LOCATION")
    normal_directory(temp)
    return temp/("portable-175-etw-calibration-"+run)


def normal_directory(path):
    for q in (*reversed(path.parents),path):
        i=q.lstat()
        if not stat.S_ISDIR(i.st_mode) or stat.S_ISLNK(i.st_mode) or getattr(i,"st_file_attributes",0)&0x400:
            raise N.TraceError("DIR_IDENTITY")
    return path


def root_path(folder,name):
    if name not in {"window.etl","gate","child.json","proof.json","entry.pending","entry.arrived","parent.stderr","parent.stdout","consume-input.json"}:
        raise N.TraceError("UNKNOWN_FIXTURE_FILE")
    for d,n in SCOPE_DIRS.items():
        if n==name:return folder/d/n
    return folder/name


def small_json(path,max_bytes=8192):
    i=N.local_regular(path)
    if i is None or not 0<i.st_size<=max_bytes:raise N.TraceError("RECEIPT_SIZE")
    def no_dupe(pairs):
        d={}
        for k,v in pairs:
            if k in d:raise N.TraceError("DUPLICATE_RECEIPT")
            d[k]=v
        return d
    return json.loads(path.read_bytes(),object_pairs_hook=no_dupe)


def put_json(path,body):
    data=json.dumps(body,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode("ascii")
    if len(data)>8192:raise N.TraceError("RECEIPT_CAP")
    with path.open("xb") as f:f.write(data)


class FileID(C.Structure):
    _fields_=[("volume",C.c_uint64),("file_id",C.c_uint8*16)]


class WitnessOS:
    def __init__(self):
        k=C.WinDLL("kernel32.dll",use_last_error=True,winmode=SYSTEM_WINMODE)
        a=C.WinDLL("advapi32.dll",use_last_error=True,winmode=SYSTEM_WINMODE)
        def fn(lib,name,args,res):
            f=getattr(lib,name);f.argtypes=args;f.restype=res;return f
        self.create=fn(k,"CreateFileW",[C.c_wchar_p,U32,U32,P,U32,U32,P],P)
        self.close=fn(k,"CloseHandle",[P],I32)
        self.fileinfo=fn(k,"GetFileInformationByHandleEx",[P,I32,P,U32],I32)
        self.pathname=fn(k,"GetFinalPathNameByHandleW",[P,C.c_wchar_p,U32,U32],U32)
        self.write=fn(k,"WriteFile",[P,P,U32,C.POINTER(U32),P],I32)
        self.read=fn(k,"ReadFile",[P,P,U32,C.POINTER(U32),P],I32)
        self.flush=fn(k,"FlushFileBuffers",[P],I32)
        self.set_info=fn(k,"SetFileInformationByHandle",[P,I32,P,U32],I32)
        self.getproc=fn(k,"GetCurrentProcess",[],P)
        self.current=fn(a,"OpenProcessToken",[P,U32,C.POINTER(P)],I32)
        self.token=fn(a,"GetTokenInformation",[P,I32,P,U32,C.POINTER(U32)],I32)
        self.to_sid=fn(a,"ConvertSidToStringSidW",[P,C.POINTER(P)],I32)
        self.free=fn(k,"LocalFree",[P],P)
        self.create_key=fn(a,"RegCreateKeyExW",[P,C.c_wchar_p,U32,C.c_wchar_p,U32,U32,P,C.POINTER(P),C.POINTER(U32)],I32)
        self.open_key=fn(a,"RegOpenKeyExW",[P,C.c_wchar_p,U32,U32,C.POINTER(P)],I32)
        self.set_value=fn(a,"RegSetValueExW",[P,C.c_wchar_p,U32,U32,P,U32],I32)
        self.close_key=fn(a,"RegCloseKey",[P],I32)
        self.del_key=fn(a,"RegDeleteKeyW",[P,C.c_wchar_p],I32)

    def open(self,p,create=False,dll=False):
        # FILE_READ_ATTRIBUTES for module; explicit synchronous I/O for test files.
        access=0x80 if dll else (0x80000000| (0x40010000 if create else 0))
        h=self.create(str(p),access,7,None,1 if create else 3,0x00200080,None)
        if h in (None,INVALID):raise N.TraceError("CONTROL_REGULAR_FILE",C.get_last_error())
        return h

    def identity(self,h):
        rec=FileID()
        if not self.fileinfo(h,18,C.byref(rec),C.sizeof(rec)):
            raise N.TraceError("FILE_ID_UNSUPPORTED",C.get_last_error())
        i=bytes(rec.file_id)
        if not rec.volume or not any(i):raise N.TraceError("FILE_ID_EMPTY")
        return (rec.volume,i)

    def name(self,h,style):
        b=C.create_unicode_buffer(4096)
        n=self.pathname(h,b,len(b),style)
        if not 0<n<len(b):raise N.TraceError("FILE_FINAL_PATH_UNPROVED",C.get_last_error())
        return b.value

    def rename(self,h,dst):
        # FILE_RENAME_INFO: DWORD flag/BOOLEAN union, optional root handle,
        # byte-count, UTF-16 name. Same original DELETE-capable handle;
        # no replace and no path-based MoveFileEx opening a different object.
        class RenameInfo(C.Structure):
            _fields_=[("replace",U32),("directory",P),("length",U32),("first",C.c_uint16)]
        name=str(dst).encode("utf-16-le")
        cap=RenameInfo.first.offset+len(name)+2
        if not 0<len(name)<8192 or RenameInfo.first.offset!=20:
            raise N.TraceError("CONTROL_RENAME_ABI")
        buf=C.create_string_buffer(cap)
        info=RenameInfo.from_buffer(buf)
        info.length=len(name)
        C.memmove(C.addressof(buf)+RenameInfo.first.offset,name,len(name))
        if not self.set_info(h,3,buf,cap):
            raise N.TraceError("CONTROL_FILE_RENAME",C.get_last_error())

    def sid(self):
        k=P();n=U32()
        if not self.current(self.getproc(),8,C.byref(k)):raise N.TraceError("TOKEN_QUERY")
        try:
            self.token(k,1,None,0,C.byref(n)) # TokenUser
            if not 0<n.value<=16_384:raise N.TraceError("TOKEN_SIZE")
            raw=C.create_string_buffer(n.value)
            if not self.token(k,1,raw,n.value,C.byref(n)):raise N.TraceError("TOKEN_QUERY")
            sid=C.cast(raw,C.POINTER(P))[0]
            s=P()
            if not self.to_sid(sid,C.byref(s)):raise N.TraceError("TOKEN_SID_QUERY")
            try:value=C.wstring_at(s)
            finally:self.free(s)
            if not re.fullmatch(r"S-1-[0-9-]{2,160}",value):raise N.TraceError("TOKEN_SID_VALUE")
            return value
        finally:self.close(k)

    def registry(self,key):
        if not re.fullmatch(r"PortableEtwCal-[0-9a-f]{24}",key):raise N.TraceError("CONTROL_NAME")
        name="Software"+QW+key
        # Predefined HKEY constants are sign-extended LONGs in the Windows SDK.
        hkcu=P(C.c_int32(0x80000001).value)
        h=P();new=U32()
        # Volatile key is not retained after the runner's user hive unload.
        rc=self.create_key(hkcu,name,0,None,1,2,None,C.byref(h),C.byref(new))
        if rc:raise N.TraceError("CONTROL_REGISTRY_OPEN",rc)
        if new.value!=1: # REG_CREATED_NEW_KEY; never alter a prior key.
            self.close_key(h)
            raise N.TraceError("CONTROL_REGISTRY_COLLISION")
        try:
            data="synthetic fixture".encode("utf-16-le")+b"\x00\x00"
            b=C.create_string_buffer(data)
            rc=self.set_value(h,"Witness",0,1,b,len(data))
            if rc:raise N.TraceError("CONTROL_REGISTRY_WRITE",rc)
        finally:
            rc=self.close_key(h)
            rd=self.del_key(hkcu,name)
            if rc or rd:raise N.TraceError("CONTROL_REGISTRY_CLEANUP",rc or rd)

    def registry_absent(self,key):
        h=P()
        hkcu=P(C.c_int32(0x80000001).value)
        rc=self.open_key(hkcu,"Software"+QW+key,0,1,C.byref(h))
        if rc==0:self.close_key(h)
        return rc==2


def fixture_child(root,key):
    normal_directory(root)
    wait_gate(root_path(root,"gate"))
    api=WitnessOS()
    # A real load witnessed through the OS, with no audio playback.
    import winsound
    src=root_path(root,"entry.pending"); dst=root_path(root,"entry.arrived")
    normal_directory(src.parent);normal_directory(dst.parent)
    if src.exists() or dst.exists():raise N.TraceError("COLLIDING_SYNTHETIC_FILE")
    h=api.open(src,create=True)
    payload=b"portable-ETW-file-rename-probe"
    try:
        before=api.identity(h)
        old=api.name(h,2)   # VOLUME_NAME_NT; no guessed device-path aliases.
        count=U32()
        buffer=C.create_string_buffer(payload)
        if not api.write(h,buffer,len(payload),C.byref(count),None) or count.value!=len(payload) or not api.flush(h):
            raise N.TraceError("CONTROL_FILE_WRITE")
        # No replace, no cross-volume copy fallback; keep original handle open
        # through the rename and independently reopen/read the destination.
        api.rename(h,dst)
        other=api.open(dst)
        try:
            new=api.name(other,2)
            actual=api.identity(other)
            buf=C.create_string_buffer(len(payload))
            if (not api.read(other,buf,len(payload),C.byref(count),None)
                    or count.value!=len(payload) or buf.raw!=payload):
                raise N.TraceError("CONTROL_FILE_READBACK")
            if before!=api.identity(h) or before!=actual or src.exists():
                raise N.TraceError("CONTROL_IDENTITY_CHANGED")
        finally:
            if not api.close(other):raise N.TraceError("CONTROL_FILE_CLOSE")
        api.registry(key)
        put_json(root_path(root,"proof.json"),{"before":old,"after":new,"same_open_file":True})
    finally:
        if not api.close(h):raise N.TraceError("CONTROL_FILE_CLOSE")
    return 0


def wait_gate(gate):
    until=time.monotonic()+6
    while time.monotonic()<until:
        s=N.local_regular(gate)
        if s is not None and s.st_size==10 and gate.read_bytes()==b"JOB_PROVED":
            return
        time.sleep(.03)
    raise N.TraceError("FIXTURE_JOB_MEMBERSHIP_GATE")


def fixture_parent(root,key):
    normal_directory(root)
    wait_gate(root_path(root,"gate"))
    child=subprocess.Popen([sys.executable,"-B","-I",str(Path(__file__).resolve()),"--child",key],
        cwd=root,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        put_json(root_path(root,"child.json"),{"pid":child.pid})
        return child.wait(timeout=TIMEOUT-1.0)
    finally:
        if child.poll() is None:child.kill();child.wait(timeout=1)


CHILD_ENV_ALLOWED=frozenset({"SYSTEMROOT","WINDIR","SYSTEMDRIVE","COMSPEC","PATHEXT","OS",
    "PROCESSOR_ARCHITECTURE","RUNNER_ENVIRONMENT","RUNNER_TEMP","GITHUB_ACTIONS","GITHUB_RUN_ID"})
CHILD_ENV_REQUIRED=frozenset({"SYSTEMROOT","RUNNER_ENVIRONMENT","RUNNER_TEMP","GITHUB_ACTIONS","GITHUB_RUN_ID"})


def real_system_directory():
    if os.name!="nt":raise N.TraceError("CHILD_ENV_WINDOWS_SYSTEM_DIRECTORY_REQUIRED")
    kernel=C.WinDLL("kernel32.dll",use_last_error=True,winmode=SYSTEM_WINMODE)
    query=kernel.GetSystemDirectoryW
    query.restype=U32
    query.argtypes=(C.c_wchar_p,U32)
    buffer=C.create_unicode_buffer(32768)
    length=query(buffer,len(buffer))
    if not 0<length<len(buffer):
        raise N.TraceError("CHILD_ENV_WINDOWS_SYSTEM_DIRECTORY_UNPROVED",C.get_last_error())
    return buffer.value


def canonical_local_windows(p):
    if not isinstance(p,str) or not re.fullmatch(r"[A-Za-z]:",ntpath.splitdrive(p)[0]):
        raise N.TraceError("CHILD_ENV_UNTRUSTED_WINDOWS_PATH")
    if not ntpath.isabs(p) or any(ord(x)<32 for x in p) or ":" in p[2:]:
        raise N.TraceError("CHILD_ENV_UNTRUSTED_WINDOWS_PATH")
    return ntpath.normcase(ntpath.normpath(p))


def child_environment(source=None,*,native_system_directory=None):
    # os.environ exposes upper-case keys in CPython on Windows. Canonicalize
    # the name before checking the allowlist. Read no nonallowlisted value.
    incoming=os.environ if source is None else source
    env={}
    for k in incoming:
        if not isinstance(k,str) or not k.isascii():continue
        name=k.upper()
        if name not in CHILD_ENV_ALLOWED:continue
        if name in env:raise N.TraceError("CHILD_ENV_DUPLICATE_ALLOWLIST_KEY")
        value=incoming[k]
        if not isinstance(value,str) or not value or len(value)>32768 or any(ord(c)<32 for c in value):
            raise N.TraceError("CHILD_ENV_INVALID_ALLOWLIST_VALUE")
        env[name]=value
    if not CHILD_ENV_REQUIRED<=set(env):
        raise N.TraceError("CHILD_ENV_REQUIRED_OS_FIELD_MISSING")
    if (env["RUNNER_ENVIRONMENT"]!="github-hosted" or env["GITHUB_ACTIONS"]!="true" or
            not re.fullmatch(r"[1-9][0-9]{0,19}",env["GITHUB_RUN_ID"])):
        raise N.TraceError("CHILD_ENV_DISPOSABLE_SCOPE_UNPROVED")
    native=real_system_directory() if native_system_directory is None else native_system_directory
    actual=canonical_local_windows(native)
    if (ntpath.basename(actual)!="system32" or
            ntpath.dirname(actual)!=canonical_local_windows(env["SYSTEMROOT"])):
        raise N.TraceError("CHILD_ENV_SYSTEM_ROOT_MISMATCH")
    if "WINDIR" in env and canonical_local_windows(env["WINDIR"])!=ntpath.dirname(actual):
        raise N.TraceError("CHILD_ENV_WINDIR_MISMATCH")
    if "SYSTEMDRIVE" in env and env["SYSTEMDRIVE"].casefold()!=ntpath.splitdrive(actual)[0]:
        raise N.TraceError("CHILD_ENV_SYSTEMDRIVE_MISMATCH")
    if "COMSPEC" in env and canonical_local_windows(env["COMSPEC"])!=ntpath.join(actual,"cmd.exe"):
        raise N.TraceError("CHILD_ENV_COMSPEC_MISMATCH")
    canonical_local_windows(env["RUNNER_TEMP"])
    env["PATH"]=native
    return env


def live_job_class():
    # Reuse only this already reviewed inert Job implementation, not the
    # old workflow, collector, triggers or targeted package.
    f=HERE/"pinned_job.py"
    i=N.local_regular(f)
    if not i or i.st_size>32768 or hashlib.sha256(f.read_bytes()).hexdigest()!=JOB_FILE_SHA:
        raise N.TraceError("PINNED_JOB_CODE_REQUIRED")
    return runpy.run_path(str(f))["ProcessJob"]


class JobAccounting(C.Structure):
    _fields_=[("times",C.c_int64*4),("faults",U32),("total",U32),("active",U32),("terminated",U32)]


def job_report(job):
    a=job.k.QueryInformationJobObject
    a.argtypes=(P,I32,P,U32,P)
    a.restype=I32
    q=JobAccounting()
    if not a(job.handle,1,C.byref(q),C.sizeof(q),None):
        raise N.TraceError("JOB_ACCOUNTING")
    return (q.total,q.active,q.terminated)


def fixture_job(trace,root,key,Job,env):
    child=None
    gate=root_path(root,"gate")
    try:
        with Job() as job:
            child=subprocess.Popen([sys.executable,"-B","-I",str(Path(__file__).resolve()),"--wrapper",key],
                cwd=root,env=dict(env),stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            job.place(child)
            with gate.open("xb") as f:f.write(b"JOB_PROVED")
            end=time.monotonic()+TIMEOUT
            while child.poll() is None and time.monotonic()<end:
                trace.sample();time.sleep(.05)
            if child.poll() is None:raise N.TraceError("CALIBRATION_FIXTURE_DEADLINE")
            if child.returncode!=0:raise N.TraceError("CALIBRATION_CHILD_EXIT",child.returncode)
            close_exact=getattr(getattr(child,"_handle",None),"Close",None)
            if not callable(close_exact):raise N.TraceError("FIXTURE_OWNED_HANDLE_CLOSE_UNPROVED")
            close_exact()
            while time.monotonic()<end:
                trace.sample()
                total,active,terminated=job_report(job)
                if (total,active,terminated)==(2,0,0):
                    return (child.pid,total,active)
                time.sleep(.02)
            raise N.TraceError("CALIBRATION_JOB_DRAIN_UNPROVED")
    finally:
        if child is not None and child.returncode is None:
            if not gate.exists() and child.poll() is None:child.terminate()
            child.wait(timeout=2)


def limited_cleanup(root):
    normal_directory(root)
    slots=list(root.iterdir())
    for f in slots:
        if f.name in SCOPE_DIRS:
            normal_directory(f)
            for child in f.iterdir():
                if child.name!=SCOPE_DIRS[f.name] or N.local_regular(child) is None:
                    raise N.TraceError("CLEANUP_FILE_UNPROVED")
        elif root_path(root,f.name)!=f or N.local_regular(f) is None:
            raise N.TraceError("CLEANUP_FILE_UNPROVED")
    for f in slots:
        if f.name in SCOPE_DIRS:
            for file in f.iterdir():file.unlink()
            f.rmdir()
        else:f.unlink()
    root.rmdir()


def trace_digest(etl):
    st=N.local_regular(etl)
    if st is None or not 0<st.st_size<N.HARD_BYTES:raise N.TraceError("ETL_BUDGET")
    with etl.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def consume_entry(root):
    # This role cannot start/stop tracing or touch registry/other files.
    # Parent launches it after the session was stopped. The ETL path is fixed.
    normal_directory(root)
    parent=small_json(root_path(root,"consume-input.json"))
    if set(parent)!={"expected","etl_sha256"}:
        raise N.TraceError("CONSUMER_INPUT_FIELDS")
    if not isinstance(parent["expected"],dict) or set(parent["expected"])!=set(E.Witness.__dataclass_fields__):
        raise N.TraceError("CONSUMER_WITNESS_FIELDS")
    mapping=dict(parent["expected"])
    for k in ("source","destination","module","registry"):
        if not isinstance(mapping[k],list) or not 1<=len(mapping[k])<=4 or any(
                not isinstance(x,str) or not 1<=len(x)<=4096 for x in mapping[k]):
            raise N.TraceError("CONSUMER_WITNESS_PATHS")
        mapping[k]=frozenset(mapping[k])
    if any(type(mapping[x]) is not int or not 0<=mapping[x]<2**32
           for x in ("controller","wrapper","child","job_total","job_active")):
        raise N.TraceError("CONSUMER_WITNESS_IDS")
    if type(mapping["before_after_identity"]) is not bool:
        raise N.TraceError("CONSUMER_WITNESS_IDENTITY")
    etl=root_path(root,"window.etl")
    digest=trace_digest(etl)
    if digest!=parent["etl_sha256"]:raise N.TraceError("CONSUMER_ETL_PIN")
    w=E.Witness(**mapping)
    e=E.Evidence(w);d=E.Decoder(e)
    read=N.consume(N.Native(),etl,d,seconds=12)
    if trace_digest(etl)!=digest:raise N.TraceError("CONSUMER_ETL_MUTATED")
    result={"consumer":read,"observed":e.observations(),"schemas":sorted(d.types),
            "decode_failure_classes":d.decode_failures,"decode_field_failures":d.decode_field_failures,
            "witness_diagnostics":d.diagnostic.finish(e),"same_etl":True}
    text=json.dumps(result,sort_keys=True,separators=(",",":"))
    if len(text)>32768:raise N.TraceError("CONSUMER_OUTPUT_CAP")
    print(text,flush=True)
    return 0


def bounded_consumer(root,w,env):
    d={k:sorted(v) if isinstance(v,frozenset) else v for k,v in vars(w).items()}
    put_json(root_path(root,"consume-input.json"),
             {"expected":d,"etl_sha256":trace_digest(root_path(root,"window.etl"))})
    try:
        p=subprocess.run([sys.executable,"-I","-B",str(Path(__file__).resolve()),"--consume"],
                         cwd=root,env=dict(env),stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=17,check=False)
    except subprocess.TimeoutExpired:raise N.TraceError("CONSUMER_HARD_DEADLINE") from None
    if p.returncode or not 0<len(p.stdout)<=32768:
        raise N.TraceError("CONSUMER_HELPER_FAILED",p.returncode)
    try:o=json.loads(p.stdout)
    except ValueError:raise N.TraceError("CONSUMER_HELPER_FORMAT") from None
    if not isinstance(o,dict) or set(o)!={"consumer","observed","schemas","decode_failure_classes","decode_field_failures","witness_diagnostics","same_etl"} or o["same_etl"] is not True:
        raise N.TraceError("CONSUMER_HELPER_FORMAT")
    for d0,keys in ((o["consumer"],{"events_lost","buffers_lost","buffers_written","start_time","end_time",
               "log_file_mode","pointer_size","buffers_read","buffer_callbacks","records","raw_size","complete"}),
              (o["observed"],{"process_job_ancestry","file_source_write_seen","rename_same_object_key_and_destination",
                               "registry_set_value_seen","image_load_seen","scope_coherent"})):
        if not isinstance(d0,dict) or set(d0)!=keys:raise N.TraceError("CONSUMER_FIELDS")
    if any(type(v) is not bool for v in o["observed"].values()) or any(
            type(v) is not int or not 0<=v<2**63 for k,v in o["consumer"].items() if k!="complete"):
        raise N.TraceError("CONSUMER_COUNTS")
    if not isinstance(o["schemas"],list) or len(o["schemas"])>160 or any(
        not isinstance(x,list) or len(x)!=3 or x[0] not in E.GUIDS.values()
            or any(type(n) is not int or not 0<=n<=255 for n in x[1:]) for x in o["schemas"]):
        raise N.TraceError("CONSUMER_SCHEMAS")
    e=o["decode_failure_classes"]
    if not isinstance(e,dict) or len(e)>160 or any(not re.fullmatch(r"(?:process|thread|image|file|registry):[0-9]{1,3}:[0-9]{1,3}",k)
                           or type(v) is not int or not 0<=v<=N.MAX_RECORDS for k,v in e.items()):
        raise N.TraceError("CONSUMER_FAILURE_COUNTS")
    e=o["decode_field_failures"]
    fields=("ProcessId|ParentId|TThreadId|FileName|TTID|IrpPtr|FileObject|FileKey|OpenPath|NtStatus|Status|KeyHandle|KeyName")
    if not isinstance(e,dict) or len(e)>160 or any(
            not re.fullmatch(r"(?:process|thread|image|file|registry):[0-9]{1,3}:[0-9]{1,3}:(?:"+fields+")",k)
            or type(v) is not int or not 0<=v<=N.MAX_RECORDS for k,v in e.items()):
        raise N.TraceError("CONSUMER_FIELD_FAILURE_COUNTS")
    trace_counts=o["witness_diagnostics"]
    if not isinstance(trace_counts,dict) or set(trace_counts)!=E.D["NAMES_FIELDS"] or any(
        type(v) is not int or not 0<=v<=N.MAX_RECORDS for v in trace_counts.values()):
        raise N.TraceError("CONSUMER_WITNESS_DIAGNOSTIC_COUNTS")
    return o


def cleanup_decision(trace,fixture_attempted,fixture_drained):
    # Keep both dimensions separate: job state cannot prove collector stop,
    # and stopped/absent collector cannot prove its potential writers stopped.
    child_proved=not fixture_attempted or fixture_drained
    trace_proved=trace.stop_verified or trace.id.value==0
    return trace_proved and child_proved,child_proved


def run(root):
    # Resolve required Windows fields before claiming a named ETW scope.
    # The exact allowlisted snapshot is reused by the fixture and ETL reader.
    env=child_environment()
    if shutil.disk_usage(root.parent).free<512*1024*1024:
        raise N.TraceError("DISK_SPACE")
    J=live_job_class()
    win=WitnessOS()
    module=Path(importlib.util.find_spec("winsound").origin)
    if module.suffix.lower()!=".pyd" or not module.is_relative_to(Path(sys.base_prefix)):
        raise N.TraceError("KNOWN_IMAGE_PATH_UNPROVED")
    normal_directory(module.parent)
    if N.local_regular(module) is None:raise N.TraceError("KNOWN_IMAGE_PATH_UNPROVED")
    handle=win.open(module,dll=True)
    try:load_legal=E.aliases(str(module),win.name(handle,2),win.name(handle,0))
    finally:win.close(handle)
    sid=win.sid()
    key=KEY_PREFIX+uuid4().hex[:24]
    registry=E.aliases(*(QW.join((prefix,sid,"Software",key)) for prefix in
                (QW+"REGISTRY"+QW+"USER","HKU","HKEY_USERS")),
                QW.join(("HKCU","Software",key)))
    native=N.Native()
    root.mkdir(exist_ok=False)
    etl=root_path(root,"window.etl")
    trace=N.OwnedSession(native,etl,on_scope=lambda data:emit("EFFECTIVE_SCOPE_READBACK",
          scope=data,fixture_started=False,product_release="NOT_TESTED"))
    fixture_attempted=False
    fixture_drained=False
    try:
        for d in SCOPE_DIRS:
            (root/d).mkdir(exist_ok=False)
        with trace:
            fixture_attempted=True
            wrapper,total,active=fixture_job(trace,root,key,J,env)
            # fixture_job returns outside the native Job context only after
            # its real process accounting and own handle cleanup succeeded.
            fixture_drained=True
        proof=small_json(root_path(root,"proof.json"))
        meta=small_json(root_path(root,"child.json"))
        if (set(proof)!={"before","after","same_open_file"} or proof["same_open_file"] is not True
                or not all(isinstance(proof[k],str) and proof[k].startswith(QW+"Device"+QW+"HarddiskVolume") for k in ("before","after"))
                or not proof["before"].casefold().endswith((QW+"package-fixture"+QW+"entry.pending").casefold())
                or not proof["after"].casefold().endswith((QW+"outside-fixture"+QW+"entry.arrived").casefold())
                or set(meta)!={"pid"} or type(meta["pid"]) is not int or not 1< meta["pid"] < 2**32):
            raise N.TraceError("SYNTHETIC_RECEIPT_FORMAT")
        w=E.Witness(os.getpid(),wrapper,meta["pid"],E.aliases(str(root_path(root,"entry.pending")),proof["before"]),
                     E.aliases(str(root_path(root,"entry.arrived")),proof["after"]),load_legal,registry,total,active,True)
        result=bounded_consumer(root,w,env)
        consumed=result["consumer"];seen=result["observed"]
        state=E.counters(trace.stop_stats,consumed,stopped=trace.stop_verified,
                          cap=trace.cap_hit,max_size=N.HARD_BYTES)
        if state=="COUNTERS_MATCH":
            state="FIXTURE_CALIBRATED_ONLY" if all(seen.values()) else "FIXTURE_COVERAGE_UNVERIFIED"
        if not win.registry_absent(key):raise N.TraceError("REGISTRY_ABSENCE_UNPROVED")
        limited_cleanup(root)
        out_stop={k:v for k,v in trace.stop_stats.items() if k in
                  {"events_lost","log_buffers_lost","realtime_buffers_lost","buffers_written"}}
        header_checks=E.D["header_receipt"](trace.stop_stats,consumed)
        out_read={k:v for k,v in consumed.items() if k in
                  {"events_lost","buffers_lost","buffers_written","buffers_read","buffer_callbacks","records","raw_size"}}
        emit(state,witness=seen,producer=out_stop,consumer=out_read,peak_sampled=trace.peak,
             schemas=result["schemas"],decode_failure_classes=result["decode_failure_classes"],
             decode_field_failures=result["decode_field_failures"],named_session_stopped=True,
             header_checks=header_checks,witness_diagnostics=result["witness_diagnostics"],
             fixture_cleanup=True,fixture_process_quiescence_proved=True,product_release="NOT_TESTED")
        return 0 if state=="FIXTURE_CALIBRATED_ONLY" else 7
    except (N.TraceError,KeyError,AttributeError,TypeError,OSError,ValueError,subprocess.SubprocessError) as ex:
        # A foreign session collision never grants cleanup rights. If own
        # stop is unproved, leave its file alone and end on the disposable VM.
        safe_remove,child_proved=cleanup_decision(trace,fixture_attempted,fixture_drained)
        cleaned=False
        if safe_remove:
            try:limited_cleanup(root);cleaned=True
            except (N.TraceError,OSError):pass
        registry_cleared=False
        if child_proved:
            try:registry_cleared=win.registry_absent(key)
            except (N.TraceError,OSError,ValueError):registry_cleared=False
        safe_error={KeyError:"NATIVE_CALIBRATION_STATE_KEY_UNPROVED",
                    AttributeError:"NATIVE_CALIBRATION_RUNTIME_INTERFACE_UNPROVED",
                    TypeError:"NATIVE_CALIBRATION_ABI_OR_ARGUMENT_UNPROVED"}
        emit(ex.stage if isinstance(ex,N.TraceError) else safe_error.get(type(ex),"NATIVE_CALIBRATION_REFUSED"),
             code=ex.code if isinstance(ex,N.TraceError) else None,fixture_cleanup=cleaned,
             named_session_stopped=trace.stop_verified,synthetic_registry_absent=registry_cleared,
             fixture_process_quiescence_proved=child_proved,product_release="NOT_TESTED")
        return 7


def main():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--wrapper")
    mode.add_argument("--child")
    mode.add_argument("--consume",action="store_true")
    args=p.parse_args()
    path=guard()
    if args.wrapper:return fixture_parent(path,args.wrapper)
    if args.child:return fixture_child(path,args.child)
    if args.consume:return consume_entry(path)
    return run(path)


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (N.TraceError,KeyError,OSError,ValueError,subprocess.SubprocessError) as e:
        if len(sys.argv)==1:
            emit(e.stage if isinstance(e,N.TraceError) else "CALIBRATION_PREREQUISITE_REFUSED",
                 product_release="NOT_TESTED")
        raise SystemExit(7) from None
