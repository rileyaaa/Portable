"""Private direct-actor process-object and classic ETW correlation boundary."""
import ctypes as C
from dataclasses import dataclass
import ntpath
import re

P=C.c_void_p
U32=C.c_uint32
I32=C.c_int32
EPOCH_TICKS=116444736000000000
LAST_TICKS=210000000000000000  # bounded fixture epoch scale, not rollover math
ROLE_RX=re.compile(r"[0-9a-f]{32}\Z")

class FileTime(C.Structure):
    _fields_=[("lo",U32),("hi",U32)]
    def total(self):
        return (int(self.hi)<<32)|self.lo

class Refused(ValueError):
    pass

def need(ok,code):
    if not ok:raise Refused(code)

def u(x,lo,hi):
    return type(x) is int and lo<=x<=hi

def utc(x):
    return u(x,EPOCH_TICKS+1,LAST_TICKS)

def pair(range_):
    return (type(range_) is tuple and len(range_)==2 and all(utc(t) for t in range_)
            and 0<=range_[1]-range_[0]<=1_000_000)  # observed comparability guard only

def dos_image(x):
    need(type(x) is str and re.fullmatch(r"[A-Za-z]:",ntpath.splitdrive(x)[0]) is not None and
         ntpath.isabs(x) and ntpath.normpath(x)==x and not "/" in x and ":" not in x[2:] and
         not any(ord(c)<32 for c in x),"ANCHOR_NORMAL_IMAGE_PATH")
    return x.casefold()

@dataclass(frozen=True)
class ProcessLife:
    child:int
    parent:int
    start_min:int
    created:int
    active_min:int
    ended:int
    waited_max:int
    exit_code:int

    def seal(self):
        numbers=(self.start_min,self.created,self.active_min,self.ended,self.waited_max)
        need(u(self.child,2,0xFFFFFFFF) and u(self.parent,2,0xFFFFFFFF) and self.child!=self.parent
             and all(utc(n) for n in numbers) and self.start_min<=self.created<=self.active_min<self.waited_max
             and self.created<=self.ended<=self.waited_max and self.waited_max-self.start_min<=100_000_000
             and type(self.exit_code) is int and self.exit_code==0,"ANCHOR_LIFE_UNPROVED")
        return {"Created":self.created,"ActiveMin":self.active_min,"Ended":self.ended,
                "StartMin":self.start_min,"WaitedMax":self.waited_max,
                "ExitCode":self.exit_code,"Child":self.child,"Parent":self.parent}

    @classmethod
    def from_sealed(cls,fields):
        instance_keys=("Child","Parent","StartMin","Created","ActiveMin","Ended","WaitedMax","ExitCode")
        need(type(fields) is dict and set(fields)==set(instance_keys),"ANCHOR_LIFE_FRAME")
        x=cls(*(fields[n] for n in instance_keys))
        x.seal()
        return x

def checked_pair(value):
    need(pair(value),"ANCHOR_WALL_CLKS_INCOMPARABLE")
    return value

class Native:
    def __init__(self,api=None):
        k=C.WinDLL("kernel32.dll",use_last_error=True,winmode=0x800) if api is None else api
        need(C.sizeof(P)==8 and C.sizeof(FileTime)==8 and FileTime.hi.offset==4,"ANCHOR_WIN64_ABI")
        def f(name,types,result):
            var=getattr(k,name);var.argtypes=types;var.restype=result
            return var
        t=C.POINTER(FileTime)
        self.coarse=f("GetSystemTimeAsFileTime",(t,),None)
        self.precise=f("GetSystemTimePreciseAsFileTime",(t,),None)
        self.pid=f("GetProcessId",(P,),U32)
        self.parent=f("GetCurrentProcessId",(),U32)
        self.query=f("GetProcessTimes",(P,t,t,t,t),I32)
        self.image=f("QueryFullProcessImageNameW",(P,U32,C.c_wchar_p,C.POINTER(U32)),I32)
        self.signaled=f("WaitForSingleObject",(P,U32),U32)
        self.ec=f("GetExitCodeProcess",(P,C.POINTER(U32)),I32)

    def wall(self):
        a,b,c=FileTime(),FileTime(),FileTime()
        # Compare observed readings of both UTC wall APIs, not an
        # invented ETW/process-creation exact equality. No time tolerance
        # applied to event timestamps: outside a measured bound refuses.
        self.coarse(C.byref(a));self.precise(C.byref(b));self.coarse(C.byref(c))
        clocks=(a.total(),b.total(),c.total())
        need(clocks[0]<=clocks[2],"ANCHOR_COARSE_WALL_REVERSED")
        return checked_pair((min(clocks),max(clocks)))

    def snapshot(self,h,*,exit_known):
        birth,exit,kernel,user=(FileTime() for _ in range(4))
        need(self.query(h,C.byref(birth),C.byref(exit),C.byref(kernel),C.byref(user)),
             "ANCHOR_PROCESS_TIMES_REFUSED")
        # Win32 expressly leaves ExitTime undefined until the process exits.
        return birth.total(),exit.total() if exit_known else None

    def process_id(self,h):
        return int(self.pid(h))

    def parent_id(self):
        return int(self.parent())

    def process_image(self,h):
        value=C.create_unicode_buffer(2048)
        n=U32(len(value))
        need(self.image(h,0,value,C.byref(n)) and 0<n.value<len(value) and len(value.value.encode("utf-16le"))//2==n.value,
             "ANCHOR_IMAGE_QUERY_REFUSED")
        return value.value

    def exit_status(self,h):
        need(self.signaled(h,0)==0,"ANCHOR_PROCESS_HANDLE_NOT_SIGNALED")
        code=U32()
        need(self.ec(h,C.byref(code)),"ANCHOR_EXIT_CODE_REFUSED")
        return int(code.value)

class Anchor:
    """Accept only exact process handle retained by the trusted spawning code."""
    def __init__(self,expected_image,api=None):
        self.native=Native() if api is None else api
        self.expected_image=dos_image(expected_image)
        self.origin=None
        self.binding=None
        self.handle_object=None
        self.admitted=None

    def before_spawn(self):
        need(self.origin is None,"ANCHOR_REUSED")
        self.origin=checked_pair(self.native.wall())

    def verify_identity(self,child):
        try:h=int(child._handle)
        except (AttributeError,TypeError,ValueError):raise Refused("ANCHOR_EXACT_HANDLE_REQUIRED") from None
        a=self.native.process_id(h)
        p=self.native.parent_id()
        need(h>0 and u(a,2,0xFFFFFFFF) and u(p,2,0xFFFFFFFF) and a==child.pid and a!=p and
             dos_image(self.native.process_image(h))==self.expected_image,"ANCHOR_PROCESS_ID_OR_IMAGE")
        return h,a,p

    def before_payload(self,child):
        need(self.origin is not None and self.binding is None and child.poll() is None,
             "ANCHOR_ADMISSION_UNPROVED")
        h,a,p=self.verify_identity(child)
        born,_=self.native.snapshot(h,exit_known=False)
        lo,hi=checked_pair(self.native.wall())
        need(utc(born) and self.origin[0]<=born<=hi and hi>=self.origin[1],
             "ANCHOR_BIRTH_NOT_IN_SPAWN_WINDOW")
        self.binding=h,a,p,born
        self.handle_object=child._handle
        self.admitted=(lo,hi)

    def after_exit(self,child):
        need(self.binding is not None and self.admitted is not None and child.returncode==0,
             "ANCHOR_TERMINAL_EXIT_UNPROVED")
        h,a,p,born=self.binding
        # The original handle remains valid after exit until closed.
        # Don't depend on a post-exit PID-based API or OpenProcess: bind the
        # actual retained handle object and the kernel birth time instead.
        need(child._handle is self.handle_object and int(child._handle)==h and
             child.pid==a and self.native.parent_id()==p,"ANCHOR_PROCESS_ID_OR_IMAGE")
        code=self.native.exit_status(h)
        created,ended=self.native.snapshot(h,exit_known=True)
        lo,hi=checked_pair(self.native.wall())
        need(created==born and hi>=self.admitted[1] and lo>=self.admitted[0],
             "ANCHOR_TERMINAL_BIRTH_OR_CLOCK_MISMATCH")
        # active_min = earliest instant at controller's gate check. Coarse
        # Windows creation time can catch up to that reading; no supplied
        # event or child receipt can choose these bounds.
        act_min=max(created,self.admitted[0])
        result=ProcessLife(a,p,self.origin[0],created,act_min,ended,hi,code)
        result.seal()
        return result

def monotonic_window(frame,cs,ce,trace_stop,child,parent):
    '''Track only the exact direct child; ETW generation is not GetProcessTimes.'''
    life=ProcessLife.from_sealed(frame)
    need(utc(trace_stop) and life.waited_max<=trace_stop and trace_stop-life.start_min<=120_000_000
         and child==life.child and parent==life.parent,"direct_fixture_trace_boundaries")
    need(cs>=0 and ce>=0 and cs%100==0 and ce%100==0,
         "direct_fixture_trace_timestamp_scale")
    begin=EPOCH_TICKS+cs//100
    end=EPOCH_TICKS+ce//100
    active=(life.active_min-EPOCH_TICKS)*100
    # Kernel ProcessStart can be recorded during process initialization, not
    # necessarily before CreateProcess's caller returns. End notification
    # need not equal GetProcessTimes. Both must be observed in the same
    # bounded UTC trace and the stop cannot precede the prework gate.
    need(life.start_min<=begin<end<=trace_stop and end>=life.active_min,
         "direct_fixture_trace_lifetime")
    return active
