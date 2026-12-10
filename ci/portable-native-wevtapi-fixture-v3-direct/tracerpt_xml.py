"""Bounded strict reader of an inbox tracerpt XML Export; synthetic witness only."""
from __future__ import annotations
import calendar,datetime,re,time,uuid
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from xml.parsers import expat

SYSTEM="9e814aad-3204-11d2-9a82-006008a86939"
PROCESS="3d6fa8d0-fe05-11d0-9dda-00c04fd7ba7c"
THREAD="3d6fa8d1-fe05-11d0-9dda-00c04fd7ba7c"
IMAGE="2cb15d1d-5fc1-11d2-abe1-00a0c911f518"
FILE="90cbdc39-4a3e-11d1-84f4-0000f80464e3"
REG="ae53722e-c863-11d2-8659-00c04fa321a1"
HEADER="68fdd900-4a3e-11d1-84f4-0000f80464e3"
CLASSES={PROCESS,THREAD,IMAGE,FILE,REG,HEADER}
EVENT_NS={p+"://schemas.microsoft.com/win/2004/08/events/event" for p in ("http","https")}
TRACE_NS={p+"://schemas.microsoft.com/win/2004/08/events/trace" for p in ("http","https")}
MAX_XML=155*1024*1024
MAX_EVENTS=180_000
MAX_WITNESS=55_000
NEED_OPS={HEADER:{0},PROCESS:{1,2},THREAD:{1,2},IMAGE:{10},FILE:{64,66,67,68,69,70,71,72,73,74,75,76},REG:{10,11,14,22,23,27}}

def need(condition,reason):
    if not condition:raise ValueError(reason)

import process_anchor as anchors

def number(value,bits,*,nonzero=False):
    need(isinstance(value,str) and re.fullmatch(r"(?:[0-9]{1,20}|0[xX][0-9a-fA-F]{1,16})",value) is not None,"not_bounded_numeric_data")
    n=int(value,16 if value[:2].lower()=="0x" else 10)
    need((1 if nonzero else 0)<=n<(1<<bits),"numeric_data_range")
    return n

def num(row,key,bits,*,nonzero=False):
    need(key in row,"missing_native_payload_field")
    return number(row[key],bits,nonzero=nonzero)

def clock(txt):
    m=re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,9}))?Z",txt or "")
    need(m is not None,"native_timestamp_format")
    t=datetime.datetime.fromisoformat(m[1])
    return calendar.timegm(t.utctimetuple())*10**9+int((m[2] or "").ljust(9,"0"))

def sp(s):
    return tuple(s.rsplit(" ",1)) if " " in s else ("",s)

def exact_guid(s):
    need(isinstance(s,str) and re.fullmatch(r"(?:\{[0-9a-fA-F-]{36}\}|[0-9a-fA-F-]{36})",s) is not None,"invalid_trace_guid")
    return str(uuid.UUID(s.strip("{}")))

def pick(path):
    # Equality against ground truth by Windows case-insensitive simple lookup.
    # Do not normalize dot segments, strip roots, or invent device aliases.
    need(isinstance(path,str) and 0<len(path)<=2048 and all(ord(c)>=32 for c in path),"trace_path_shape")
    return path.casefold()

@dataclass
class Node:
    name:tuple
    attrs:dict
    chars:list
    nodes:list
    @property
    def text(self):return "".join(self.chars)

def one(parent,name,namespaces,*,optional=False):
    q=[x for x in parent.nodes if x.name[1]==name and x.name[0] in namespaces]
    if optional and not q:return None
    need(len(q)==1,"xml_node_ambiguity")
    return q[0]

@dataclass(frozen=True)
class Row:
    cls:str
    op:int
    time:int
    pid:int
    tid:int
    data:dict
    ordinal:int

def project(n,ordinal):
    ns=n.name[0]
    ext=one(n,"ExtendedTracingInfo",TRACE_NS,optional=True)
    eg=one(ext,"EventGuid",TRACE_NS,optional=True) if ext else None
    system=one(n,"System",{ns})
    provider_guid=one(system,"Provider",{ns}).attrs.get("Guid")
    if eg is not None:
        cls=exact_guid(eg.text.strip())
        if cls in CLASSES:
            need(exact_guid(provider_guid) in {SYSTEM,cls},"kernel_class_provider_unproved")
    else:
        cls=exact_guid(provider_guid) if provider_guid else ""
        need(cls not in CLASSES,"missing_classic_event_identity")
    if cls not in CLASSES:return None
    op=number(one(system,"Opcode",{ns}).text.strip(),8)
    if op not in NEED_OPS[cls]:return None
    t=clock(one(system,"TimeCreated",{ns}).attrs.get("SystemTime"))
    if cls==HEADER:
        p=th=0
    else:
        execution=one(system,"Execution",{ns})
        p=number(execution.attrs.get("ProcessID"),32)
        th=number(execution.attrs.get("ThreadID"),32)
    data=one(n,"EventData",{ns})
    result={}
    for v in data.nodes:
        key=v.attrs.get("Name","").casefold()
        need(v.name==(ns,"Data") and not v.nodes and re.fullmatch(r"[a-z0-9_]{1,64}",key) is not None
             and key not in result,"unproved_named_native_fields")
        # Paths are exact; only numeric fields may have formatting spaces.
        result[key]=v.text
    return Row(cls,op,t,p,th,result,ordinal)

def parse_raw(reader,*,byte_cap=MAX_XML,deadline=18):
    """No DTD/entities, no external resources, caps on nodes/text/records."""
    started=time.monotonic()
    x=expat.ParserCreate(namespace_separator=" ")
    stack=[]
    rows=[]
    count=0
    bytes_seen=0
    text_size=0
    nodes_count=0
    envelope_closed=False

    def check():
        need(time.monotonic()-started<deadline,"xml_deadline")

    def start(el,attrs):
        nonlocal text_size,nodes_count
        check()
        label=sp(el)
        need(len(stack)<12 and len(attrs)<=20 and all(len(k)<=100 and len(v)<=2048 for k,v in attrs.items()),
             "xml_shape_budget")
        if not stack:
            # Microsoft's per-event XML schema is documented; exact wrapper
            # on Server 2022 remains an owned native calibration condition.
            need(label[1] in {"Events","EventTrace"} and label[0] in EVENT_NS|TRACE_NS|{""},
                 "xml_wrapper_unrecognized")
        elif len(stack)==1:
            need(label[1]=="Event" and label[0] in EVENT_NS,"unexpected_xml_record_wrapper")
            text_size=0
            nodes_count=0
        if len(stack)>=1:
            nodes_count+=1
            need(nodes_count<=220,"xml_event_node_cap")
        stack.append(Node(label,attrs,[],[]))
    def text(s):
        nonlocal text_size
        if len(stack)<2:
            need(not s.strip(),"xml_unexpected_root_text")
            return
        text_size+=len(s)
        need(text_size<=56*1024,"xml_event_text_cap")
        stack[-1].chars.append(s)
    def end(el):
        nonlocal count,envelope_closed
        n=stack.pop()
        if len(stack)==1:
            count+=1
            need(count<=MAX_EVENTS,"xml_event_count_cap")
            e=project(n,count)
            if e is not None:
                rows.append(e)
                need(len(rows)<=MAX_WITNESS,"xml_witness_count_cap")
        elif stack:stack[-1].nodes.append(n)
        else:envelope_closed=True

    def no_dtd(*args):raise ValueError("xml_dtd_or_entity_refused")

    x.StartElementHandler=start
    x.EndElementHandler=end
    x.CharacterDataHandler=text
    x.StartDoctypeDeclHandler=no_dtd
    x.ExternalEntityRefHandler=no_dtd
    x.EntityDeclHandler=no_dtd
    x.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    while True:
        check()
        b=reader.read(64*1024)
        bytes_seen+=len(b)
        need(0<bytes_seen<=byte_cap,"xml_byte_cap")
        try:x.Parse(b,not b)
        except expat.ExpatError:raise ValueError("xml_truncated_or_invalid") from None
        if not b:break
    need(count>0 and envelope_closed and not stack,"xml_incomplete")
    return count,rows

def trimmed_number(row,key,bits,*,nonzero=False):
    return num({key:row[key].strip()} if key in row else {},key,bits,nonzero=nonzero)

def field(row,word,limit=32,*,nonzero=False):
    return trimmed_number(row.data,word,limit,nonzero=nonzero)

def unique(seq,reason):
    q=list(seq)
    need(len(q)==1,reason)
    return q[0]

def trust_proof(proof):
    names=("ChildPid","ControllerPid","TraceStop","ProcessLife","JobMembershipAndDrain","OwnedSessionAndStop",
           "BeforeAndAfterProducerLossProved","SameHeldAndIndependentlyReopenedFileId","RegistryCleanupProved",
           "ProducerLoss","TraceSha256","Source","Destination","Outside","Module","Registry","ProofFile")
    need(type(proof) is dict and set(proof)==set(names),"unexpected_receipt_fields")
    for k in ("JobMembershipAndDrain","OwnedSessionAndStop","BeforeAndAfterProducerLossProved",
              "SameHeldAndIndependentlyReopenedFileId","RegistryCleanupProved"):
        need(proof[k] is True,"unverified_native_identity")
    for z in ("ChildPid","ControllerPid"):
        need(type(proof[z]) is int and 1<proof[z]<2**32,"invalid_synthetic_process")
    need(proof["ChildPid"]!=proof["ControllerPid"],"ambiguous_synthetic_process")
    need(type(proof["ProducerLoss"]) is list and len(proof["ProducerLoss"])==3 and
         all(type(q) is int and q==0 for q in proof["ProducerLoss"]),"producer_loss_absent_or_nonzero")
    need(re.fullmatch(r"[0-9a-f]{64}",proof["TraceSha256"] or "") is not None,"trace_unbound_digest")
    groups={}
    for k in ("Source","Destination","Outside","Module","Registry","ProofFile"):
        q=proof[k]
        need(type(q) is list and 1<=len(q)<=4,"invalid_exact_path_group")
        values=[pick(i) for i in q]
        need(len(set(values))==len(values),"aliases_duplicated")
        groups[k]=set(values)
    for k in ("Source","Destination","Outside","ProofFile"):
        for j in ("Source","Destination","Outside","ProofFile"):
            if j!=k:need(not groups[j].intersection(groups[k]),"fixture_aliases_overlap")
    return groups

def read_health(producer,consumer,xml_rows):
    # XML may not silently omit records relative to an independent complete
    # inbox API pass. Keep numeric zero strict even from out-of-band receipts.
    n=producer.get("buffers_written")
    need(type(n) is int and n>0,"producer_buffers_missing")
    for k in ("events_lost","log_buffers_lost","realtime_buffers_lost"):
        need(type(producer.get(k)) is int and producer[k]==0,"producer_loss")
    for k in ("events_lost","buffers_lost"):
        need(type(consumer.get(k)) is int and consumer[k]==0,"closed_trace_loss")
    for k in ("buffers_written","buffers_read","buffer_callbacks"):
        need(type(consumer.get(k)) is int and consumer[k]==n,"closed_trace_buffer_counts_mismatch")
    need(consumer.get("complete") is True and consumer.get("pointer_size")==8,"consumer_drain_unproved")
    need(type(consumer.get("start_time")) is int and type(consumer.get("end_time")) is int and
         0<consumer["start_time"]<consumer["end_time"],"consumer_time_window_unproved")
    need(type(xml_rows) is int and 0<xml_rows<=MAX_EVENTS and type(consumer.get("records")) is int and
         consumer["records"]==xml_rows,"xml_closed_record_count_mismatch")

def analyze(rows,proof):
    g=trust_proof(proof)
    child,controller=proof["ChildPid"],proof["ControllerPid"]
    by=defaultdict(list)
    for e in rows:by[e.cls,e.op].append(e)

    def proc(pid,op):
        return unique((e for e in by[PROCESS,op] if field(e,"processid")==pid),"unproved_process_lifetime")
    cs,ce=proc(child,1),proc(child,2)
    need(cs.time<ce.time and field(cs,"parentid")==controller and
         field(cs,"uniqueprocesskey",64,nonzero=True)==field(ce,"uniqueprocesskey",64,nonzero=True) and
         field(ce,"exitstatus")==0,"direct_exact_process_tree")
    # Controller predates the fixture trace; a new start/end for it is PID
    # ambiguity, not acceptable corroboration. Reject any actor descendant.
    need(not any(field(e,"processid")==controller or
                 (cs.time<e.time<=ce.time and field(e,"parentid")==child) for e in by[PROCESS,1])
         and not any(field(e,"processid")==controller for e in by[PROCESS,2]),
         "direct_process_tree_has_unexpected_roles")
    active_min=anchors.monotonic_window(proof["ProcessLife"],cs.time,ce.time,proof["TraceStop"],child,controller)
    all_started=defaultdict(list)
    all_finished=defaultdict(list)
    for e in by[THREAD,1]+by[THREAD,2]:
        t=field(e,"tthreadid",nonzero=True)
        p=field(e,"processid")
        (all_started if e.op==1 else all_finished)[t].append((e.time,p))
    def actor(tick,tid):
        if not cs.time<tick<ce.time or tid==0:return False
        prior=[(t,p) for t,p in all_started[tid] if t<tick]
        if not prior:return False
        st,pid=max(prior)
        if pid!=child:return False
        ends=[(t,p) for t,p in all_finished[tid] if t>st]
        if not ends:return False
        et,who=min(ends)
        return who==child and tick<et<=ce.time
    def mine(e,tid):
        # File payload TTID identifies the actual issuing thread, while the
        # kernel log header can be another context; don't substitute it.
        return actor(e.time,tid)
    window=[e for e in rows if cs.time<e.time<ce.time]
    starts=[e for e in window if e.cls==FILE and e.op in {64,67,68,69,70,71,72,73,74,75}]
    all_irps=defaultdict(list)
    for e in starts:all_irps[field(e,"irpptr",64)].append(e)
    endings=defaultdict(list)
    for e in by[FILE,76]:
        if cs.time<e.time<ce.time:endings[field(e,"irpptr",64)].append(e)
    def completed(row):
        ptr=field(row,"irpptr",64,nonzero=True)
        boundary=min((e.time for e in all_irps[ptr] if e.time>row.time),default=ce.time)
        end=unique((r for r in endings[ptr] if row.time<r.time<boundary),"missing_or_ambiguous_io_completion")
        need(field(end,"ntstatus")==0,"native_io_completed_with_error")
        return end
    creates=defaultdict(list)
    own_creates=[]
    for e in starts:
        if e.op!=64:continue
        tid=field(e,"ttid")
        if not mine(e,tid):continue
        ident=field(e,"fileobject",64,nonzero=True)
        spelling=pick(e.data.get("openpath"))
        creates[ident].append(e)
        own_creates.append((e,ident,spelling))
    def open_exact(label,lo,hi):
        e,v,_=unique((x for x in own_creates if lo<x[0].time<hi and x[2] in g[label]),"unproved_exact_native_open")
        need(len(creates[v])==1,"file_object_identity_reused")
        return e,v,completed(e).time
    def op_exact(op,fo,lo,hi):
        e=unique((e for e in starts if e.op==op and lo<e.time<hi and
                  mine(e,field(e,"ttid")) and field(e,"fileobject",64,nonzero=True)==fo),
                  "unproved_exact_native_file_operation")
        if op in (67,68):need(field(e,"iosize",32,nonzero=True)>0,"native_file_size_missing")
        return e,completed(e).time
    # Exact destination is independently reopened; generic Rename lacks a
    # reliable destination field. OS-file ID proof ties the two known opens.
    _,same,st=open_exact("Source",max(cs.time,active_min-1),ce.time)
    first,after_write=op_exact(68,same,st,ce.time)
    move,after_rename=op_exact(71,same,after_write,ce.time)
    _,reopened,dst=open_exact("Destination",after_rename,ce.time)
    need(reopened!=same,"independent_file_object_unproved")
    rd,r_done=op_exact(67,reopened,dst,ce.time)
    _,outside,ext=open_exact("Outside",r_done,ce.time)
    need(outside not in {same,reopened},"outside_file_object_aliased")
    out,out_done=op_exact(68,outside,ext,ce.time)
    # Reject other successful or ambiguous writes by this fixture actor. A
    # known internal receipt file is allowed only as exact, successful I/O.
    pivots={same,reopened,outside}
    for e in starts:
        if e.op==68 and field(e,"fileobject",64) in pivots:
            need(mine(e,field(e,"ttid")),"ambiguous_writer_of_known_fixture_object")
    own_writes=[e for e in starts if e.op==68 and mine(e,field(e,"ttid"))]
    for w in own_writes:
        if w.ordinal in {first.ordinal,out.ordinal}:continue
        proof_obj=field(w,"fileobject",64,nonzero=True)
        q=creates[proof_obj]
        need(len(q)==1 and out_done<q[0].time<w.time and pick(q[0].data.get("openpath")) in g["ProofFile"],
             "unresolved_or_unexpected_fixture_actor_write")
        completed(q[0]);completed(w)
    actor_regs=[e for e in by[REG,14] if cs.time<e.time<ce.time and e.pid==child and actor(e.time,e.tid)]
    setv=unique(actor_regs,"unproved_exact_registry_set")
    need(setv.time>out_done and field(setv,"status")==0,"registry_set_completion_unproved")
    key=pick(setv.data.get("keyname"))
    if key not in {q+"\\witness" for q in g["Registry"]}:
        h=field(setv,"keyhandle",64,nonzero=True)
        mapping=[e for e in by[REG,22] if cs.time<e.time<setv.time and field(e,"keyhandle",64,nonzero=True)==h]
        bind=unique(mapping,"registry_key_handle_unproved")
        need(key=="witness" and pick(bind.data.get("keyname")) in g["Registry"] and
             not any(bind.time<e.time<setv.time and field(e,"keyhandle",64,nonzero=True)==h
                     for e in by[REG,23]),"unproved_registry_value_path")
    img=unique((e for e in by[IMAGE,10] if out_done<e.time<setv.time<ce.time and field(e,"processid")==child and
                pick(e.data.get("filename")) in g["Module"]),"unproved_exact_image_load")
    return {"exact_issuing_child":True,"completed_held_rename_and_reopen":True,"exact_completed_outside_write":True,
            "exact_completed_registry_value":True,"exact_image_load":True,"product":"NOT_RUN"}

def verify_xml(reader,proof,producer,consumer):
    count,rows=parse_raw(reader)
    read_health(producer,consumer,count)
    header=unique((e for e in rows if e.cls==HEADER and e.op==0),"missing_or_duplicate_xml_trace_header")
    need(header.ordinal==1 and field(header,"bufferswritten")==producer["buffers_written"] and
         field(header,"bufferslost")==0 and field(header,"eventslost")==0 and field(header,"pointersize")==8,
         "xml_trace_header_counters_inconsistent")
    return analyze(rows,proof)
