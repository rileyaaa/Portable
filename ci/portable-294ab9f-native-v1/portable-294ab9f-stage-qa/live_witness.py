"""Bind a fresh synthetic marker to actually observed process images, not a full census."""
from __future__ import annotations

import ctypes as C
import hmac
import os
from pathlib import Path
import secrets
import select
import time

from owned_stage import Denied, ROLE, require, verify_leaf


class LinuxProc:
    """Only controlled POSIX fixture witness, never Windows acceptance."""
    def __init__(self,pid):
        require(os.name=="posix" and hasattr(os,"pidfd_open"),"POSIX_PROCESS_HANDLE_UNAVAILABLE")
        self.pid=pid
        self.handle=os.pidfd_open(pid,0)
    def exited(self):
        poll=select.poll()
        poll.register(self.handle,select.POLLIN|select.POLLERR|select.POLLNVAL)
        mask=poll.poll(0)
        require(not mask or mask==[(self.handle,select.POLLIN)] or
                mask==[(self.handle,select.POLLIN|select.POLLHUP)],"POSIX_PROCESS_WAIT_UNKNOWN")
        return bool(mask)
    def read(self):
        require(not self.exited(),"PROCESS_NOT_LIVE")
        proc=Path("/proc")/str(self.pid)
        path=Path(os.readlink(proc/"exe"))
        raw=(proc/"stat").read_text(encoding="ascii")
        born=int(raw.rsplit(")",1)[1].split()[19])
        require(not self.exited() and not str(path).endswith(" (deleted)"),"PROCESS_IDENTITY_UNPROVED")
        return path,born
    def release(self):
        os.close(self.handle)


class WindowsProc:
    """Read lifetime/path from one OS process handle. No process start/kill."""
    def __init__(self,pid):
        require(os.name=="nt","WINDOWS_OBSERVER_NOT_AVAILABLE")
        self.pid=pid
        self.k=C.WinDLL("kernel32.dll",winmode=0x800,use_last_error=True)
        def bind(name,restype,*args):
            f=getattr(self.k,name)
            f.restype=restype;f.argtypes=args
            return f
        p,d=C.c_void_p,C.c_uint32
        self.close=bind("CloseHandle",C.c_int,p)
        self.wait=bind("WaitForSingleObject",d,p,d)
        self.image=bind("QueryFullProcessImageNameW",C.c_int,p,d,C.c_wchar_p,C.POINTER(d))
        self.times=bind("GetProcessTimes",C.c_int,p,*((C.POINTER(d),)*4))  # assigned exact FILETIME below
        self.time_t=d*2
        self.times.argtypes=(p,*((C.POINTER(self.time_t),)*4))
        open_proc=bind("OpenProcess",p,d,C.c_int,d)
        self.handle=open_proc(0x100000|0x1000,False,pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        require(self.handle not in (None,0),"WINDOWS_PROCESS_OPEN_FAILED")
    def exited(self):
        result=self.wait(self.handle,0)
        require(result in (0,258),"WINDOWS_PROCESS_WAIT_UNKNOWN")
        return result==0
    def read(self):
        require(not self.exited(),"PROCESS_NOT_LIVE")
        size=C.c_uint32(32768)
        path=C.create_unicode_buffer(size.value)
        c,e,k,u=(self.time_t() for _ in range(4))
        require(self.image(self.handle,0,path,C.byref(size)) and 0<size.value<32768 and
                self.times(self.handle,C.byref(c),C.byref(e),C.byref(k),C.byref(u)) and
                not self.exited(),"WINDOWS_PROCESS_IDENTITY_UNPROVED")
        return Path(path.value),(c[1]<<32)|c[0]
    def release(self):
        require(bool(self.close(self.handle)),"WINDOWS_PROCESS_CLOSE_FAILED")


def clock(native):
    if native:
        require(os.name=="nt","WINDOWS_ONLY")
        dll=C.WinDLL("kernel32.dll",winmode=0x800,use_last_error=True)
        t=C.c_uint64()
        now=dll.GetSystemTimePreciseAsFileTime
        now.argtypes=C.POINTER(C.c_uint64),
        now.restype=None
        now(C.byref(t))
        return t.value
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)*os.sysconf("SC_CLK_TCK")//1000000000


class Binding:
    """Bound to one gate session. A marker alone is never a receipt."""
    def __init__(self,roles,scope,*,native):
        self.roles,self.scope,self.native=roles,scope,native
        self.created_after=clock(native)
        self.marker=secrets.token_hex(16)
        self.observed={}
        self.closed=False
    def observe(self,role,pid,marker):
        require(not self.closed and type(pid) is int and 0<pid<2**31 and role in self.roles and
                role not in self.observed and type(marker) is str and len(marker)==32 and marker.isascii() and
                hmac.compare_digest(marker,self.marker),"MISSING_STALE_OR_REPEATED_PROCESS_MARKER")
        self.scope()
        handle=(WindowsProc if self.native else LinuxProc)(pid)
        try:
            path,born=handle.read()
            expected,row,fid=self.roles[role]
            require(born>self.created_after and path==expected,"OUTSIDE_OR_STALE_PROCESS_IMAGE")
            require(verify_leaf(path,row,fid[0][0])==fid,"PROCESS_IMAGE_FILE_SWAP")
            require(handle.read()==(path,born) and (pid,born) not in {v[1] for v in self.observed.values()},
                    "PROCESS_LIFETIME_MISMATCH")
            self.scope()
        except BaseException:
            handle.release()
            raise
        self.observed[role]=(handle,(pid,born))
        return {"role":role,"status":"WINDOWS_OBSERVED_IMAGE_ONLY" if self.native else "POSIX_FIXTURE_OBSERVED_ONLY",
                "whole_process_tree":False,"isolated_for_all_writes":False}
    def drain(self):
        require(not self.closed and bool(self.observed),"PROCESS_BINDING_EMPTY_OR_CLOSED")
        self.scope()
        require(all(v[0].exited() for v in self.observed.values()),"OBSERVED_PROCESS_STILL_RUNNING")
        for obj,_ in self.observed.values():
            obj.release()
        self.closed=True
        return {"observed_processes_exited":True,"whole_process_tree":False,"accepted":False}


def create_for_native_stage(stage):
    require(stage.once.state=="CONSUMED" and stage._armed_native and os.name=="nt",
            "NATIVE_LIVE_BINDING_UNAVAILABLE")
    expected={k:(stage.root/rel,stage._rows[rel],stage._snapshot[0][rel]) for k,rel in ROLE.items()}
    session=stage._session
    def active():
        require(stage.once.state=="CONSUMED" and stage._session is session, "PROCESS_STAGE_CLOSED")
        stage.anchors()
    return Binding(expected,active,native=True)

