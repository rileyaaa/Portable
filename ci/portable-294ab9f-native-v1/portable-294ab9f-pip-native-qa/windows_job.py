"""Unarmed native Windows transport for exact QA commands, exclusive Job/handles."""
from __future__ import annotations

import ctypes as C
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
import time

from owned_stage import A, Denied, require
from live_witness import WindowsProc

PORTABLE_DEADLINE=40
OUTPUT_CAP=262144
D=C.c_uint32
P=C.c_void_p
SIZE=C.c_size_t
I=C.c_int
INVALID=P(-1).value


class Basic(C.Structure):
    _fields_=[("proc_time",C.c_int64),("job_time",C.c_int64),("flags",D),("min_ws",SIZE),("max_ws",SIZE),
              ("proc_limit",D),("affinity",SIZE),("priority",D),("scheduling",D)]


class Extended(C.Structure):
    _fields_=[("basic",Basic),("io",C.c_uint64*6),("proc_mem",SIZE),("job_mem",SIZE),
              ("proc_peak",SIZE),("job_peak",SIZE)]


class Accounting(C.Structure):
    _fields_=[("times",C.c_int64*4),("faults",D),("total",D),("active",D),("terminated",D)]


class ProcEntry(C.Structure):
    _fields_=[("size",D),("usage",D),("pid",D),("heap",SIZE),("module",D),("threads",D),("parent",D),
              ("priority",C.c_int32),("flags",D),("name",C.c_wchar*260)]


def types(k,name,restype,*args):
    f=getattr(k,name)
    f.restype=restype
    f.argtypes=args
    return f


class Win:
    def __init__(self):
        require(os.name=="nt" and sys.version_info[:3]==(3,12,10) and C.sizeof(Basic)==64 and
                C.sizeof(Extended)==144 and C.sizeof(Accounting)==48 and C.sizeof(ProcEntry)==568 and
                ProcEntry.name.offset==44, "WINDOWS_HOST_WINAPI_CONTRACT")
        k=C.WinDLL("kernel32.dll",winmode=0x800,use_last_error=True)
        self.job_create=types(k,"CreateJobObjectW",P,P,C.c_wchar_p)
        self.job_set=types(k,"SetInformationJobObject",I,P,I,P,D)
        self.job_query=types(k,"QueryInformationJobObject",I,P,I,P,D,C.POINTER(D))
        self.job_assign=types(k,"AssignProcessToJobObject",I,P,P)
        self.job_has=types(k,"IsProcessInJob",I,P,P,C.POINTER(I))
        self.job_terminate=types(k,"TerminateJobObject",I,P,D)
        self.close=types(k,"CloseHandle",I,P)
        self.kill_exact=types(k,"TerminateProcess",I,P,D)
        self.wait=types(k,"WaitForSingleObject",D,P,D)
        self.resume=types(k,"ResumeThread",D,P)
        self.exitcode=types(k,"GetExitCodeProcess",I,P,C.POINTER(D))
        self.snapshot=types(k,"CreateToolhelp32Snapshot",P,D,D)
        self.proc_first=types(k,"Process32FirstW",I,P,C.POINTER(ProcEntry))
        self.proc_next=types(k,"Process32NextW",I,P,C.POINTER(ProcEntry))
    def active(self,job):
        a=Accounting();returned=D()
        require(self.job_query(job,1,C.byref(a),C.sizeof(a),C.byref(returned)) and returned.value==C.sizeof(a),
                "JOB_ACCOUNTING_NOT_AVAILABLE")
        return a.active
    def contains(self,job,h):
        value=I()
        require(self.job_has(h,job,C.byref(value)),"JOB_MEMBERSHIP_UNPROVED")
        return bool(value.value)
    def candidates(self,parent):
        h=self.snapshot(0x2,0)
        require(h not in (None,0,INVALID),"PROCESS_CENSUS_UNAVAILABLE")
        try:
            row=ProcEntry();row.size=C.sizeof(row)
            good=self.proc_first(h,C.byref(row))
            require(good,"PROCESS_CENSUS_UNAVAILABLE")
            results=[]
            for _ in range(8192):
                if row.parent==parent and row.name.casefold()=="python.exe":
                    results.append(row.pid)
                row.size=C.sizeof(row)
                if not self.proc_next(h,C.byref(row)):
                    require(C.get_last_error()==18,"PROCESS_CENSUS_UNAVAILABLE")
                    return results
            raise Denied("PROCESS_CENSUS_BOUND")
        finally:
            require(self.close(h),"PROCESS_CENSUS_CLOSE_UNPROVED")


@dataclass(frozen=True)
class Completed:
    exit: int
    stdout: bytes
    stderr: bytes
    image_bound: bool
    job_drained: bool


def start(exe,cmdline,cwd,env,files):
    # The pinned CPython native StartUpInfo handle list limits inheritance to three new owned files.
    import _winapi,msvcrt
    s=subprocess.STARTUPINFO()
    s.dwFlags|=subprocess.STARTF_USESTDHANDLES
    h=[msvcrt.get_osfhandle(f.fileno()) for f in files]
    require(len(set(h))==3,"STD_HANDLE_ALIAS")
    s.hStdInput,s.hStdOutput,s.hStdError=h
    s.lpAttributeList={"handle_list":h}
    launched=None
    restored=True
    try:
        for fd in h:os.set_handle_inheritable(fd,True)
        launched=_winapi.CreateProcess(str(exe),cmdline,None,None,True,0x4|0x08000000,env,str(cwd),s)
    finally:
        for fd in h:
            try:os.set_handle_inheritable(fd,False)
            except OSError:restored=False
    return (*launched,restored)  # Never hide successfully acquired suspended handles from teardown.


class SuspendedGate:
    def __init__(self):
        self.assigned=False
        self.used=False
    def resume_once(self,w,job,process,thread):
        require(not self.used,"SUSPENDED_GATE_ALREADY_USED")
        self.used=True
        require(w.job_assign(job,process),"SUSPENDED_PROCESS_JOB_REFUSED")
        self.assigned=True
        require(w.contains(job,process) and w.active(job)==1 and w.wait(process,0)==258,
                "SUSPENDED_PROCESS_JOB_UNPROVED")
        require(w.resume(thread)==1,"PROCESS_RESUME_PREVIOUS_COUNT")


def bounded_capture(exe,cmdline,cwd,env,control,label,attester):
    w=Win()
    job=w.job_create(None,None)
    require(job not in (None,0,INVALID),"NEW_JOB_UNAVAILABLE")
    hp=ht=None
    gate=SuspendedGate()
    witnessed=None
    drained=False
    complete=None
    soft_failure=None
    c=control/label
    try:
        c.mkdir()
        cap_paths=[c/"stdin",c/"stdout",c/"stderr"]
        with cap_paths[0].open("xb") as inp,cap_paths[1].open("x+b") as out,cap_paths[2].open("x+b") as err:
            # Reopen owned empty stdin read-only. Child inherits only these three verified handles.
            inp.flush()
            with cap_paths[0].open("rb") as read:
                k=Extended();k.basic.flags=0x2000 # set kill-on-close, no breakaway enable flags
                require(w.job_set(job,9,C.byref(k),C.sizeof(k)) and w.active(job)==0,"NEW_JOB_LIMIT_UNPROVED")
                hp,ht,pid,_,restored=start(exe,cmdline,cwd,env,(read,out,err))
            require(restored,"STD_HANDLE_RESTORE_REFUSED")
            gate.resume_once(w,job,hp,ht)
            end=time.monotonic()+PORTABLE_DEADLINE
            while time.monotonic()<end:
                if sum(os.fstat(f.fileno()).st_size for f in (out,err))>OUTPUT_CAP:
                    raise Denied("PRODUCT_OUTPUT_BUDGET")
                wait=w.wait(hp,0)
                require(wait in (0,258),"PROCESS_WAIT_UNPROVED")
                if wait==258 and witnessed is None:
                    for cpid in w.candidates(pid):
                        child=None
                        try:
                            child=WindowsProc(cpid)
                            if child.exited() or not w.contains(job,child.handle):continue
                            # Membership and file identity must be observed on this exact live handle.
                            attester(child)
                            witnessed=child
                            child=None
                            break
                        except Denied as e:
                            if str(e) not in {"PROCESS_NOT_LIVE","WINDOWS_PROCESS_IDENTITY_UNPROVED","WINDOWS_PROCESS_OPEN_FAILED"}:
                                raise
                        finally:
                            if child is not None:child.release()
                if wait==0 and w.active(job)==0:
                    drained=True
                    break
                time.sleep(.020)
            require(drained,"OWNED_JOB_DRAIN_TIMEOUT")
            if witnessed is not None:
                require(witnessed.exited(),"WITNESSED_PROCESS_NOT_DRAINED")
            code=D()
            require(w.exitcode(hp,C.byref(code)),"PROCESS_EXIT_CODE_UNKNOWN")
            out.seek(0);err.seek(0)
            b,e=out.read(OUTPUT_CAP+1),err.read(OUTPUT_CAP+1)
            require(len(b)+len(e)<=OUTPUT_CAP,"PRODUCT_OUTPUT_BUDGET")
            complete=Completed(code.value,b,e,witnessed is not None,True)
    except (OSError,Denied,ValueError) as e:
        soft_failure=(str(e) if type(e) is Denied else "NATIVE_TOOL_OR_FILESYSTEM_REFUSED")
    finally:
        released=True
        # Do not terminate a PID by name. Act only on the job we created or its exact suspended root handle.
        if hp is not None and not drained:
            q=w.wait(hp,0)
            if gate.assigned:
                released=bool(w.job_terminate(job,88))
            elif q==258:
                released=bool(w.kill_exact(hp,88))
            released=bool(w.wait(hp,8000)==0) and released
            if gate.assigned:
                until=time.monotonic()+8
                try:
                    while w.active(job)!=0 and time.monotonic()<until:
                        time.sleep(.05)
                    released=(w.active(job)==0 and released)
                except Denied:
                    released=False
        if witnessed is not None:
            try:witnessed.release()
            except Denied:released=False
        for handle in (ht,hp,job):
            if handle is not None:
                released=bool(w.close(handle)) and released
        require(released,"NATIVE_PROCESS_TEARDOWN_UNPROVED")
    require(soft_failure is None and complete is not None,soft_failure or "NO_NATIVE_RECEIPT")
    return complete

