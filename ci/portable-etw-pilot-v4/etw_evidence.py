"""Fixture-only evidence. It cannot approve the Portable release."""
from __future__ import annotations
from dataclasses import dataclass
import ntpath
from pathlib import Path
import runpy
from uuid import UUID

GUIDS={UUID(k):v for k,v in {
    "3d6fa8d0-fe05-11d0-9dda-00c04fd7ba7c":"process",
    "3d6fa8d1-fe05-11d0-9dda-00c04fd7ba7c":"thread",
    "2cb15d1d-5fc1-11d2-abe1-00a0c911f518":"image",
    "90cbdc39-4a3e-11d1-84f4-0000f80464e3":"file",
    "ae53722e-c863-11d2-8659-00c04fa321a1":"registry",
}.items()}
CLASSIC=0x0100
D=runpy.run_path(str(Path(__file__).resolve().with_name("witness_diagnostics.py")))

def aliases(*values):
    a=set()
    for x in values:
        p=ntpath.normcase(x)
        if p.startswith(chr(92)*2+"?"+chr(92)):
            p=p[4:]
        p=ntpath.normcase(ntpath.normpath(p))
        if p and not p.startswith(("..", ".")):a.add(p)
    return frozenset(a)

def exact_path(text, choices):
    # Only independently observed fixture DOS/native names are admitted.
    return bool(aliases(text)&choices)

def safe_zero(d,keys):
    return all(type(d.get(k)) is int and d[k]==0 for k in keys)

def counters(controller,consumer, *, stopped, cap, max_size):
    if not stopped:return "SESSION_STOP_UNPROVED"
    if cap or not 0<consumer.get("raw_size",0)<max_size:
        return "CAPACITY_UNVERIFIED"
    if not safe_zero(controller,("events_lost","log_buffers_lost","realtime_buffers_lost")):
        return "PRODUCER_LOSS_OR_UNKNOWN"
    if not safe_zero(consumer,("events_lost","buffers_lost")):
        return "ETL_HEADER_LOSS_OR_UNKNOWN"
    a=(controller.get("buffers_written"),consumer.get("buffers_written"),
          consumer.get("buffers_read"),consumer.get("buffer_callbacks"))
    if (consumer.get("complete") is not True or not all(type(x) is int and x>0 for x in a)
            or len(set(a))!=1 or not consumer.get("records",0)>0
            or not 0<consumer.get("start_time",0)<consumer.get("end_time",0)
            or consumer.get("pointer_size")!=8
            or consumer.get("log_file_mode")!=controller.get("log_file_mode")):
        return "CONSUMER_COMPLETENESS_UNVERIFIED"
    return "COUNTERS_MATCH"


@dataclass(frozen=True)
class Witness:
    controller:int
    wrapper:int
    child:int
    source:frozenset
    destination:frozenset
    module:frozenset
    registry:frozenset
    job_total:int
    job_active:int
    before_after_identity:bool


class Evidence:
    def __init__(self,w:Witness):
        self.w=w
        self.live={}
        self.seen=set()
        self.thread={}
        self.pending={}
        self.checked=[]
        self.registry_keys={}
        self.image_seen=False
        self.registry_seen=False
        self.unresolved=0

    @property
    def ordered(self):return self.unresolved==0

    def process(self, op,timestamp,pid,parent):
        if op==1:
            if pid in self.seen:
                self.unresolved+=1
                return
            if pid==self.w.wrapper and parent==self.w.controller or (
                    pid==self.w.child and parent==self.w.wrapper and parent in self.live):
                self.live[pid]=parent;self.seen.add(pid)
            else:
                self.unresolved+=1
        elif op==2:
            if pid not in self.live or any(p==pid for p in self.live.values()):
                self.unresolved+=1
            else:self.live.pop(pid,None)
        else:self.unresolved+=1

    def thread_event(self,op, pid,tid):
        if op==1 and pid==self.w.child and pid in self.live:
            if not tid or tid in self.thread:self.unresolved+=1
            else:self.thread[tid]=pid
        elif op==2 and pid==self.w.child:
            if self.thread.pop(tid,None)!=pid:self.unresolved+=1

    def image(self,pid,path):
        if pid==self.w.child:
            self.image_seen|=pid in self.live and exact_path(path,self.w.module)

    def registry(self,op,pid,tid,handle,path,status):
        if not handle:return
        if op in (10,11,22) and exact_path(path,self.w.registry) and status==0:
            self.registry_keys[handle]=True
        if op in (12,23,27):
            self.registry_keys.pop(handle,None)
        if op!=14:return
        if self.thread.get(tid)!=self.w.child or pid not in (0,0xffffffff,self.w.child):
            return
        if status==0 and (exact_path(path,self.w.registry) or
                self.registry_keys.get(handle) and (not path or path.casefold()=="witness")):
            self.registry_seen=True

    def file_begin(self,op,ts,tid,irp,obj,key=None,path=None):
        if self.thread.get(tid)!=self.w.child or self.w.child not in self.live:return
        if not irp or not obj or irp in self.pending or len(self.pending)>=256:
            self.unresolved+=1;return
        self.pending[irp]=(op,ts,tid,obj,key,path)

    def file_end(self,ts,irp,status):
        q=self.pending.pop(irp,None)
        if q is None:return
        op,begin,tid,obj,key,path=q
        if ts<begin or len(self.checked)>=512:
            self.unresolved+=1;return
        self.checked.append((op,ts,obj,key,path,status))

    def observations(self):
        # Native validation drives one regular file through create -> write ->
        # same-volume rename -> verify dest-open/read. Rename must be seen in
        # the ETL, successfully completed on the original file object/key,
        # and tied to a destination actual open/read using that same FileKey.
        # OS FileId on the two ends is a separate invariant, never fills in a
        # missing ETW record. This witnesses this exact calibration fixture,
        # not an omniscient target decoder for arbitrary rename/link ops.
        mut=(64,67,68,71)
        records=sorted((r for r in self.checked if r[0] in mut and r[-1]==0),key=lambda r:r[1])
        create=[r for r in records if r[0]==64 and r[4] is not None and exact_path(r[4],self.w.source)]
        moved=[r for r in records if r[0]==64 and r[4] is not None and exact_path(r[4],self.w.destination)]
        writes={r[2] for r in records if r[0]==68}
        rename_ok=False
        earliest_source={}
        for row in create:
            earliest_source[row[2]]=min(row[1],earliest_source.get(row[2],row[1]))
        sources={}
        for row in records:
            _,t,ob,k,_,_=row
            if row[0]==68 and k and ob in earliest_source and earliest_source[ob]<=t:
                sources[(ob,k)]=min(t,sources.get((ob,k),t))
        last_dest={}
        read_by_object={}
        for row in records:
            if row[0]==67 and row[3]:read_by_object.setdefault(row[2],[]).append((row[1],row[3]))
        for row in moved:
            for read_at,key in read_by_object.get(row[2],[]):
                if read_at>=row[1]:last_dest[key]=max(row[1],last_dest.get(key,row[1]))
        for row in records:
            _,t,ob,k,_,_=row
            if row[0]==71 and (ob,k) in sources and sources[(ob,k)]<=t<=last_dest.get(k,-1):
                rename_ok=True
        ancestry=(self.w.job_total==2 and self.w.job_active==0 and not self.live and not self.thread
                  and self.seen=={self.w.wrapper,self.w.child})
        return {"process_job_ancestry":ancestry,"file_source_write_seen":any(x[2] in writes for x in create),
                "rename_same_object_key_and_destination":rename_ok and self.w.before_after_identity,
                "registry_set_value_seen":self.registry_seen,"image_load_seen":self.image_seen,
                "scope_coherent":not self.unresolved and not self.pending}


class Decoder:
    """Named TDH fields. Unknown schema inside a witness is not discarded."""
    def __init__(self,evidence):
        self.e=evidence
        self.types=set()
        self.decode_failures={}
        self.decode_field_failures={}
        self.diagnostic=D["FixtureDiag"](exact_path)

    def __call__(self,api,event):
        h=event.contents.header
        src=GUIDS.get(h.provider.uuid())
        if src is None:return
        op=int(h.descriptor.opcode)
        version=int(h.descriptor.version)
        item=(src,op,version)
        if len(self.types)<160:self.types.add(item)
        ts=int(h.ts)
        failed_field=None
        def v(field,kind):
            nonlocal failed_field
            # Mark the closed decoder's *requested field* only. If TDH
            # ever emits unfamiliar data, no property value is logged.
            try:return api.value(event,field,kind)
            except (ValueError,OverflowError,UnicodeError):
                failed_field=field
                raise
        number=lambda s:v(s,"DWORD")
        pointer=lambda s:v(s,"POINTER")
        string=lambda s:v(s,"UTF16")
        pid=int(h.process);tid=int(h.thread)
        # TDH sometimes exposes undocumented classic name aliases, which
        # are not accepted here until a native calibration establishes them.
        try:
            if src=="process" and op in (1,2):
                target=number("ProcessId")
                if target in (self.e.w.child,self.e.w.wrapper):
                    self.e.process(op,ts,target,number("ParentId") if op==1 else None)
            elif src=="thread" and op in (1,2):
                target=number("ProcessId")
                if target==self.e.w.child:
                    tid0=number("TThreadId")
                    self.diagnostic.thread(op,tid0,target in self.e.live)
                    self.e.thread_event(op,target,tid0)
            elif src=="image" and op==10:
                target=number("ProcessId")
                if target==self.e.w.child:self.e.image(target,string("FileName"))
            elif src=="file" and op in D["FILE_NAMES"]:
                # Actor and path are different witness classes. Never use a
                # FileIo_Name match to bless otherwise unproved ancestry.
                if self.e.w.child in self.e.seen and self.diagnostic.allow_name_lookup():
                    try:self.diagnostic.names(op,pointer("FileObject"),string("FileName"),self.e.w)
                    except (ValueError,OverflowError,UnicodeError):
                        self.diagnostic.add("name_lookup_failures")
            elif src=="file" and op in (64,67,68,71):
                actor=v("TTID","THREAD_ID")
                seen=self.e.thread.get(actor)==self.e.w.child
                if self.e.w.child in self.e.live:self.diagnostic.actor(actor,seen,pid==self.e.w.child)
                path=None
                if op==64 and (seen or ((pid==self.e.w.child or actor in self.diagnostic.thread_seen) and
                                         self.diagnostic.allow_name_lookup())):
                    # Additional diagnostically bounded path metadata only.
                    # Its failure for a nonattributed actor cannot affect
                    # or relax the original strict child timestamp gate.
                    try:path=string("OpenPath")
                    except (ValueError,OverflowError,UnicodeError):
                        if seen:raise
                        self.diagnostic.add("name_lookup_failures")
                    if path:self.diagnostic.open(path,self.e.w,seen)
                if seen:
                    self.e.file_begin(op,ts,actor,pointer("IrpPtr"),pointer("FileObject"),
                        pointer("FileKey") if op!=64 else None,path)
            elif src=="file" and op==76 and self.e.pending:
                irp=pointer("IrpPtr")
                self.diagnostic.add("file_completion_seen_while_pending")
                if irp in self.e.pending:
                    status=number("NtStatus")
                    self.diagnostic.complete(self.e.pending[irp][0],status)
                    self.e.file_end(ts,irp,status)
            elif src=="registry" and op in (10,11,12,14,22,23,27) and self.e.w.child in self.e.live:
                # Decode hive/name controls and the value write, but never
                # credit it without the witnessed actor thread.
                s=number("Status")
                k=pointer("KeyHandle")
                n=string("KeyName")
                self.diagnostic.registry(op,pid==self.e.w.child,self.e.thread.get(tid)==self.e.w.child,
                    self.e.registry_keys.get(k,False),exact_path(n,self.e.w.registry),
                    not n or n.casefold()=="witness",s)
                self.e.registry(op,pid,tid,k,n,s)
        except (ValueError,OverflowError,UnicodeError):
            name=src+":"+str(op)+":"+str(version)
            if len(self.decode_failures)<160:
                self.decode_failures[name]=self.decode_failures.get(name,0)+1
            # Only fail the witness on unparsed actor-relevant records; all
            # pre/post/background unknowns remain in separate rate counters.
            if failed_field and len(self.decode_field_failures)<160:
                key=name+":"+failed_field
                self.decode_field_failures[key]=self.decode_field_failures.get(key,0)+1
            active=self.e.w.child in self.e.live
            if active and (pid in (self.e.w.child,self.e.w.wrapper) or tid in self.e.thread or (
                    src=="file" and op==76 and self.e.pending)):
                self.e.unresolved+=1


def outcome(w,evidence,controller,consumer,*,cap,stop,max_size):
    observed=evidence.observations()
    loss=counters(controller,consumer,stopped=stop,cap=cap,max_size=max_size)
    if loss!="COUNTERS_MATCH":return loss,observed
    if not all(observed.values()):return "FIXTURE_COVERAGE_UNVERIFIED",observed
    return "FIXTURE_CALIBRATED_ONLY",observed
