"""Exact 294ab9f F2FS version role. Direct suspended process; no disk/image args."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import ctypes as C
import hashlib
import os
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import threading
import time
import weakref

HERE=Path(__file__).absolute().parent
PIP_SOURCE=HERE.parent/"portable-294ab9f-pip-native-qa"
PINS={
    "pip_runner.py":"34620fb537bfaca0ac6e5e9411eb2f8e8b71e64af87bff9cebc1a94bd8f5009d",
    "windows_job.py":"52fa36eca426c219a8ea8d0024930e69709ec6ef825e11074ca4c563791ebc81",
}
for name,digest in PINS.items():
    if hashlib.sha256((PIP_SOURCE/name).read_bytes()).hexdigest()!=digest:
        raise ValueError("F2FS_DEPENDENCY_SOURCE_PIN")
sys.path.insert(0,str(PIP_SOURCE))
import pip_runner as PIP
import windows_job as W
import owned_stage as S

ROLES={
    "F2FS_NORMAL":("make_f2fs.exe","a1d8e18474636972e4ebaf2617ac17c880e76642fad7fa3e51ae5cd3c1fe5d17"),
    "F2FS_CASEFOLD":("make_f2fs_casefold.exe","9ac076516c2a1f620df24e148660becf3e7d4102b46ddda66970d35c59db2962"),
}
F2FS_VERSION=b"mkfs.f2fs 1.16.0 (2023-04-11)"
I386,AMD64,PE32=0x14c,0x8664,0x10b
EXECUTABLE_BYTES=473752
CAP=16384
SECONDS=12
STATUS={
    0xc0000135:"F2FS_LOADER_DEPENDENCY_NOT_FOUND", 0xc000007b:"F2FS_LOADER_WRONG_IMAGE",
    0xc000012f:"F2FS_LOADER_INVALID_IMAGE",0xc000001d:"F2FS_ILLEGAL_INSTRUCTION",
}
_OWNERS=weakref.WeakSet()
_OWNER_LOCK=threading.Lock()


class RoleFailure(S.Denied):
    def __init__(self,tag,safe_to_continue):
        super().__init__(tag)
        self.safe_to_continue=safe_to_continue


def need(ok,tag):S.require(ok,tag)


@dataclass(frozen=True)
class Plan:
    role: str
    path: Path
    row: dict
    file_id: tuple
    volume: int
    @property
    def argv(self):
        # Non-mutable, no caller-supplied switch or operand. Never uses cmd.exe.
        return str(self.path),"-V"


@dataclass(frozen=True)
class Snapshot:
    pid:int
    path:Path
    created:int
    machine:int
    host:int


@dataclass(frozen=True)
class Output:
    identity: Snapshot|None
    resume_confirmed: bool
    exited: bool
    exit: int
    stdout: bytes
    stderr: bytes
    final_job_totals: tuple


def pe_header(f):
    f.seek(0)
    b=f.read(64)
    need(len(b)==64 and b[:2]==b"MZ","F2FS_MZ_HEADER")
    off=struct.unpack_from("<I",b,60)[0]
    need(64<=off<=4096,"F2FS_PE_HEADER_OFFSET")
    f.seek(off)
    row=f.read(26)
    need(len(row)==26 and row[:4]==b"PE\0\0","F2FS_PE_HEADER")
    machine=struct.unpack_from("<H",row,4)[0]
    optional=struct.unpack_from("<H",row,24)[0]
    need((machine,optional)==(I386,PE32),"F2FS_STATIC_I386_PE32_REQUIRED")
    return machine,optional


def verify_open_image(plan,f):
    prior=S.open_id(f)
    need(prior==plan.file_id and prior[0][0]==plan.volume and prior[1]==EXECUTABLE_BYTES,
         "F2FS_FILE_ID_OR_VOLUME")
    f.seek(0)
    need(hashlib.file_digest(f,"sha256").hexdigest()==plan.row["sha256"] and
         pe_header(f)==(I386,PE32) and S.open_id(f)==prior,"F2FS_ROLE_CONTENT")
    return plan


def verify_plan(plan):
    with S.A["ordinary"](plan.path).open("rb") as f:
        return verify_open_image(plan,f)


@contextmanager
def hold_native_image(plan):
    # Keep a read-only handle with no write/delete sharing while creating the image.
    need(os.name=="nt","F2FS_NATIVE_IMAGE_HOLD_UNAVAILABLE")
    import msvcrt
    k=C.WinDLL("kernel32.dll",winmode=0x800,use_last_error=True)
    op=W.types(k,"CreateFileW",W.P,C.c_wchar_p,W.D,W.D,W.P,W.D,W.D,W.P)
    close=W.types(k,"CloseHandle",C.c_int,W.P)
    path=S.A["ordinary"](plan.path)
    h=op(str(path),0x80000000,1,None,3,0x00200000,None)
    need(h not in (None,0,W.INVALID),"F2FS_HELD_IMAGE_OPEN_REFUSED")
    try:
        fd=msvcrt.open_osfhandle(h,os.O_RDONLY|os.O_BINARY)
    except BaseException:
        close(h)
        raise
    try:
        f=os.fdopen(fd,"rb")
    except BaseException:
        os.close(fd)
        raise
    with f:
        verify_open_image(plan,f)
        yield f


def make_plan(stage,role):
    need(role in ROLES and stage.once.state=="CONSUMED","F2FS_FIXED_OWNED_ROLE")
    stage.anchors()
    leaf,digest=ROLES[role]
    location="tool/android/platform-tools/"+leaf
    row=stage._rows.get(location)
    need(row=={"sha256":digest,"size":EXECUTABLE_BYTES},"F2FS_EXACT_MEMBER_PIN")
    return verify_plan(Plan(role,stage.root/location,row,stage._snapshot[0][location],stage.parent_id[0]))


def bind_identity(plan,observed,expected_pid,verify=verify_plan):
    need(type(observed) is Snapshot and type(expected_pid) is int and expected_pid>0 and
         observed.pid==expected_pid and type(observed.created) is int and observed.created>0,
         "F2FS_PROCESS_LIFETIME_UNBOUND")
    need(observed.path==plan.path,"F2FS_PROCESS_IMAGE_OUTSIDE_PACKAGE_ROLE")
    need((observed.machine,observed.host)==(I386,AMD64),"F2FS_LIVE_I386_WOW64_REQUIRED")
    verify(plan)
    return observed


def classify(output,*,native=False):
    need(type(output) is Output and type(output.stdout) is bytes and type(output.stderr) is bytes and
         type(output.exit) is int and len(output.stdout)+len(output.stderr)<=CAP,"F2FS_BOUNDED_RECEIPT")
    need(type(output.identity) is Snapshot and (output.identity.machine,output.identity.host)==(I386,AMD64)
         and output.resume_confirmed is True and output.exited is True and output.final_job_totals==(1,0),
         "F2FS_PRE_EXECUTION_IDENTITY_OR_DRAIN_UNPROVED")
    if output.exit!=0:raise S.Denied(STATUS.get(output.exit&0xffffffff,"F2FS_PROGRAM_NONZERO"))
    need(not output.stderr,"F2FS_UNEXPECTED_STDERR")
    need(output.stdout in {F2FS_VERSION+b"\r\n",F2FS_VERSION+b"\n"},"F2FS_OPTION_V_STDOUT_NOT_EXACT")
    return {"status":"NATIVE_BOUND_VERSION_WITNESSED" if native else "LOCAL_MODEL_ONLY",
            "version":"1.16.0","option":"-V","stdout_exact":True,
            "pre_resume_wow64_identity":native,"device_or_image_operand":False,
            "native_execution":native,"whole_machine_isolation":False,"accepted":False}


def read_identity(hp):
    # hp is exactly the process handle from the still suspended CreateProcess call.
    need(os.name=="nt","WINDOWS_F2FS_OBSERVER_UNAVAILABLE")
    k=C.WinDLL("kernel32.dll",winmode=0x800,use_last_error=True)
    pid=W.types(k,"GetProcessId",W.D,W.P)
    image=W.types(k,"QueryFullProcessImageNameW",C.c_int,W.P,W.D,C.c_wchar_p,C.POINTER(W.D))
    T=W.D*2
    times=W.types(k,"GetProcessTimes",C.c_int,W.P,*((C.POINTER(T),)*4))
    cpu=W.types(k,"IsWow64Process2",C.c_int,W.P,C.POINTER(C.c_uint16),C.POINTER(C.c_uint16))
    first,exited,system,user=(T() for _ in range(4))
    machine,host=C.c_uint16(),C.c_uint16()
    dest=C.create_unicode_buffer(32768)
    n=W.D(len(dest))
    actual=pid(hp)
    need(actual and image(hp,0,dest,C.byref(n)) and 0<n.value<len(dest) and
         times(hp,C.byref(first),C.byref(exited),C.byref(system),C.byref(user)) and
         cpu(hp,C.byref(machine),C.byref(host)),"F2FS_NATIVE_PROCESS_ID_UNKNOWN")
    return Snapshot(actual,Path(dest.value),(first[1]<<32)|first[0],machine.value,host.value)


def job_totals(w,job):
    data=W.Accounting()
    n=W.D()
    need(w.job_query(job,1,C.byref(data),C.sizeof(data),C.byref(n)) and n.value==C.sizeof(data),
         "F2FS_JOB_ACCOUNTING_UNAVAILABLE")
    return int(data.total),int(data.active)


class RootGate:
    def __init__(self):
        self.assigned=False
        self.resumed=False
        self.attempted=False
    def permit(self,w,job,hp,ht,pid,plan,observer,*,verify=verify_plan,totals=job_totals):
        need(not self.attempted,"F2FS_ROLE_ALREADY_STARTED")
        self.attempted=True
        need(w.job_assign(job,hp),"F2FS_SUSPENDED_JOB_REFUSED")
        self.assigned=True
        need(w.contains(job,hp) and totals(w,job)==(1,1) and w.wait(hp,0)==258,
             "F2FS_SUSPENDED_OWNER_UNPROVED")
        # The fresh handle is the one returned by CreateProcess, not a PID opened later.
        # Compare its creation stamp across reads, not against a clock with different precision.
        observed=bind_identity(plan,observer(hp),pid,verify)
        need(w.contains(job,hp) and w.wait(hp,0)==258 and observer(hp)==observed,"F2FS_PRE_RESUME_CHANGED")
        need(w.resume(ht)==1,"F2FS_RESUME_NOT_EXACTLY_ONE")
        self.resumed=True
        return observed


class F2fsControl:
    def __init__(self,stage):
        need(stage.once.state=="CONSUMED","F2FS_CONTROL_REQUIRES_CONSUMED_STAGE")
        stage.anchors()
        with _OWNER_LOCK:
            need(stage not in _OWNERS,"F2FS_CONTROL_ALREADY_ATTACHED")
            _OWNERS.add(stage)
        self._attempted=set()
        self._role_lock=threading.Lock()
        self.stage=stage
        self.cwd=stage.root/("qa-f2fs-"+secrets.token_hex(8))
        self.capture=stage.parent/("qa-f2fs-output-"+secrets.token_hex(8))
        self.cwd.mkdir()
        self.capture.mkdir()
        self.ids={p:S.folder(p) for p in (self.cwd,self.capture)}
        need(all(i[0]==stage.parent_id[0] for i in self.ids.values()),"F2FS_CONTROL_WRONG_VOLUME")
        self.scratch=self.cwd/"tmp"
        self.scratch.mkdir()
        self.ids[self.scratch]=S.folder(self.scratch)
    def claim(self,role):
        with self._role_lock:
            need(role in ROLES and role not in self._attempted,"F2FS_ROLE_ALREADY_CLAIMED")
            self._attempted.add(role)
            self.validate()
    def validate(self):
        need(self.stage.once.state=="CONSUMED","F2FS_CONTROL_STAGE_CLOSED")
        self.stage.anchors()
        need(all(S.folder(p)==i for p,i in self.ids.items()),"F2FS_CONTROL_OWNERSHIP_CHANGED")
    def env(self,system):
        sys32=system/"System32"
        return {"SystemRoot":str(system),"WINDIR":str(system),"SystemDrive":system.drive,"Path":str(sys32),
                **{k:str(self.scratch) for k in ("TMP","TEMP","TMPDIR","HOME","APPDATA","USERPROFILE","LOCALAPPDATA")}}


def run_native_role(control,role,system):
    if os.name!="nt" or not control.stage._armed_native:
        raise RoleFailure("F2FS_NATIVE_ONLY",True)
    control.claim(role)
    plan=make_plan(control.stage,role)
    command=subprocess.list2cmdline(plan.argv)  # direct process, never cmd.exe.
    w=W.Win()
    job=w.job_create(None,None)
    if job in (None,0,W.INVALID):
        raise RoleFailure("F2FS_NEW_JOB_UNAVAILABLE",True)
    gate=RootGate()
    hp=ht=None
    finished=False
    result=None
    failure=None
    stopped=True
    try:
        capture=control.capture/role
        capture.mkdir()  # uniqueness per fixed role, no rerun through same outcome.
        expect=control.ids[control.capture]
        need(S.folder(capture)[0]==expect[0],"F2FS_CAPTURE_WRONG_VOLUME")
        with (capture/"i").open("xb"):
            pass
        with hold_native_image(plan) as held,(capture/"i").open("rb") as inp, \
             (capture/"o").open("x+b") as out,(capture/"e").open("x+b") as err:
            cfg=W.Extended();cfg.basic.flags=0x2000
            need(w.job_set(job,9,C.byref(cfg),C.sizeof(cfg)) and job_totals(w,job)==(0,0),
                 "F2FS_PRIVATE_JOB_NOT_EMPTY")
            control.validate()
            def verify_held(p):
                verify_open_image(p,held)
                return verify_plan(p)
            verify_held(plan)
            try:
                hp,ht,pid,_,restored=W.start(plan.path,command,control.cwd,control.env(system),(inp,out,err))
            except OSError as exc:
                if getattr(exc,"winerror",0)==32:raise S.Denied("F2FS_HELD_IMAGE_SHARING_REFUSED") from None
                raise
            need(restored,"F2FS_STD_HANDLE_RESTORE")
            observed=gate.permit(w,job,hp,ht,pid,plan,read_identity,verify=verify_held)
            deadline=time.monotonic()+SECONDS
            totals=(1,1)
            while time.monotonic()<deadline:
                need(sum(os.fstat(f.fileno()).st_size for f in (out,err))<=CAP,"F2FS_OUTPUT_CAP")
                state=w.wait(hp,0)
                need(state in (0,258),"F2FS_WAIT_UNPROVED")
                if state==0:
                    totals=job_totals(w,job)
                    need(totals[0]==1,"F2FS_UNEXPECTED_JOB_PROCESS")
                    if totals==(1,0):
                        finished=True
                        break
                time.sleep(.0125)
            need(finished,"F2FS_OPTION_V_TIMEOUT")
            ec=W.D()
            need(w.exitcode(hp,C.byref(ec)),"F2FS_EXIT_CODE_UNPROVED")
            out.seek(0);err.seek(0)
            result=Output(observed,gate.resumed,finished,int(ec.value),out.read(CAP+1),err.read(CAP+1),totals)
            control.validate()
    except (OSError,ValueError,S.Denied) as e:
        failure=str(e) if type(e) is S.Denied else "F2FS_NATIVE_IO_OR_JOB_REFUSED"
    finally:
        if hp is not None and not finished:
            wait=w.wait(hp,0)
            if gate.assigned:
                stopped=bool(w.job_terminate(job,88))
            elif wait==258:
                stopped=bool(w.kill_exact(hp,88))
            stopped=(w.wait(hp,8000)==0 and stopped)
            if gate.assigned:
                until=time.monotonic()+8
                try:
                    while job_totals(w,job)[1]!=0 and time.monotonic()<until:
                        time.sleep(.05)
                    stopped=(job_totals(w,job)[1]==0 and stopped)
                except S.Denied:
                    stopped=False
        for obj in (ht,hp,job):
            if obj is not None:stopped=(bool(w.close(obj)) and stopped)
    if not stopped:raise RoleFailure("F2FS_JOB_TEARDOWN_UNPROVED",False)
    if failure is not None:raise RoleFailure(failure,True)
    need(result is not None,"F2FS_EMPTY_RESULT")
    return classify(result,native=True)

