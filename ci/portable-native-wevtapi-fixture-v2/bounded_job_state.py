"""A diagnostic and stricter Job proof, not part of the published workflow."""
import ctypes as C
from dataclasses import dataclass
import time

U32=C.c_uint32
P=C.c_void_p
I32=C.c_int32

# Microsoft JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION and
# JOBOBJECT_BASIC_PROCESS_ID_LIST; read-only QueryInformationJobObject.
class Accounting(C.Structure):
    _fields_=[("times",C.c_int64*4),("faults",U32),("total",U32),("active",U32),("limited",U32)]

class SmallPidList(C.Structure):
    _fields_=[("number_assigned",U32),("number_listed",U32),("ids",C.c_uint64*4)]

class Refused(ValueError):pass

def need(ok,code):
    if not ok:raise Refused(code)

def uint(x,limit=2**32-1):
    return type(x) is int and 0<=x<=limit

@dataclass(frozen=True)
class Counters:
    total:int
    active:int
    limited:int
    def plausible(self):
        return all(uint(n) for n in (self.total,self.active,self.limited)) and self.active<=self.total and self.limited<=self.total

@dataclass(frozen=True,repr=False)
class Members:
    assigned:int
    ids:tuple[int,...]
    def complete(self):
        return uint(self.assigned,4) and type(self.ids) is tuple and self.assigned==len(self.ids)==len(set(self.ids))             and all(uint(n) and n>0 for n in self.ids)

class WindowsJobQuery:
    """Only the authenticated caller's live Job handle; never enumerates a host."""
    def __init__(self,live_job):
        self.job=live_job
        need(C.sizeof(P)==8 and C.sizeof(Accounting)==48 and SmallPidList.ids.offset==8,'JOB_ACCOUNTING_ABI')
        self.fn=live_job.k.QueryInformationJobObject
        self.fn.argtypes=(P,I32,P,U32,P);self.fn.restype=I32

    def snapshot(self):
        a=Accounting()
        need(self.fn(self.job.handle,1,C.byref(a),C.sizeof(a),None),'JOB_COUNTER_QUERY_DENIED')
        result=Counters(a.total,a.active,a.limited)
        need(result.plausible(),'JOB_COUNTERS_INCONSISTENT')
        return result

    def active_members(self):
        # A zero/changed result or insufficient list is evidence refusal. No
        # unbounded reallocation and no invented "all returned" from partial.
        a=SmallPidList()
        need(self.fn(self.job.handle,3,C.byref(a),C.sizeof(a),None),'JOB_ID_LIST_QUERY_DENIED')
        need(a.number_listed<=4 and a.number_assigned==a.number_listed,'JOB_ID_LIST_INCOMPLETE')
        r=Members(a.number_assigned,tuple(map(int,a.ids[:a.number_listed])))
        need(r.complete(),'JOB_ID_LIST_INCONSISTENT')
        return r


def witness_before_unlock(query,wrapper,worker=None):
    # Worker must be blocked at a second exact start gate; no workload can
    # hide by exiting before our two snapshots around membership query.
    need(uint(wrapper) and wrapper>1 and (worker is None or (uint(worker) and worker>1 and worker!=wrapper)),
        'JOB_ROLE_PID_UNPROVED')
    expected={wrapper} if worker is None else {wrapper,worker}
    before=query.snapshot()
    visible=query.active_members()
    after=query.snapshot()
    need(before.plausible() and after.plausible() and visible.complete(),'JOB_ROLE_INVENTORY_MISSING')
    w=len(expected)
    need(before==after==Counters(w,w,0),'JOB_ROLE_ACCOUNTING_UNPROVED')
    need(set(visible.ids)==expected,'JOB_ROLE_ASSIGNMENT_UNPROVED')
    return {'role_count':w,'scope':'EXACT_OWNED_JOB_BEFORE_WORK','contents_not_retained':True}


def drain(query,deadline, *, expected=2, now=time.monotonic, pause=time.sleep, sample=lambda:None):
    need(type(expected) is int and expected in (1,2), "JOB_DRAIN_EXPECTED_ROLES")
    # Preserve the existing caller's absolute per-stage deadline. Positive
    # return requires both the former exact tuple and independent emptiness.
    count=0;last=None
    while now()<deadline:
        sample()
        a=query.snapshot()
        need(a.plausible(),'JOB_COUNTERS_INCONSISTENT')
        if last is not None and (a.total<last.total or a.limited<last.limited):
            raise Refused('JOB_COUNTERS_NONMONOTONIC')
        last=a;count+=1
        if a.limited>0:raise Refused('JOB_PROCESS_LIMIT_TERMINATION')
        if a.total>expected:raise Refused('JOB_UNEXPECTED_ADDITIONAL_PROCESS')
        if a==Counters(expected,0,0):
            members=query.active_members()
            retry=query.snapshot()
            # A mismatch isn't zero. Don't accept a transient inconsistent
            # pair as "old process object references" without observing them.
            if a==retry and members.complete() and members.assigned==0 and now()<deadline:
                return {'scope':'EXACT_OWNED_ROLES_DRAINED','total':expected,'active':0,'limited':0}
            raise Refused('JOB_ZERO_ACCOUNTING_HAS_MEMBERS_OR_RACE')
        pause(.02)
    if count==0:raise Refused('JOB_NO_DRAIN_SAMPLE_BEFORE_DEADLINE')
    if last.total<expected:raise Refused('JOB_ROLES_NOT_ACCOUNTED')
    if last.active:raise Refused('JOB_ACTIVE_COUNT_NOT_ZERO')
    raise Refused('JOB_DRAIN_UNPROVED')
