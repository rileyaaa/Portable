"""System32-native Windows event reader for ONE fixture-owned ETL; unarmed.

Use through the exact authenticated fixture controller only. No audit changes,
PowerShell subprocess, tool binary, NuGet, exports, secrets, or package launch.
XML bytes are held in memory per-event; no raw Windows event data is emitted.
"""
from __future__ import annotations
from contextlib import contextmanager
import ctypes as C
from dataclasses import dataclass
from hashlib import file_digest
import ntpath,os,re,stat,sys,time
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree as X

P=C.c_void_p
U32=C.c_uint32
BOOL=C.c_int32
PW=C.c_wchar_p
SYSTEM32_EXCLUSIVE=0x800
QUERY_FILE_FORWARD=0x2|0x100  # EvtQueryFilePath | EvtQueryForwardDirection
RENDER_XML=1
NO_MORE_ITEMS=259
INSUFFICIENT_BUFFER=122
MAX_ONE_XML=768*1024
MAX_TOTAL_XML=48*1024*1024
MAX_EVENTS=120000
MAX_ETL=48*1024*1024
N='http://schemas.microsoft.com/win/2004/08/events/event'
TRACE='http://schemas.microsoft.com/win/2004/08/events/trace'
CLASSIC_SYSTEM='9e814aad-3204-11d2-9a82-006008a86939'
CLASSIC_HEADER='68fdd900-4a3e-11d1-84f4-0000f80464e3'
RX_KEY=re.compile(r'[A-Za-z_][A-Za-z_0-9.-]{0,90}\Z')
SHA256_RE=re.compile(r'[0-9a-f]{64}\Z')
ACCOUNT_BOUNDARY={'events_lost','log_buffers_lost','realtime_buffers_lost'}

class Refused(RuntimeError):pass
def need(flag,reason):
    if not flag:raise Refused(reason)
def canon(p):
    return ntpath.normcase(ntpath.normpath(str(p)))
def num(value,reason,maxval):
    if not isinstance(value,str) or not re.fullmatch(r'[0-9]{1,20}|0[xX][A-Fa-f0-9]{1,16}',value):
        raise Refused(reason)
    v=int(value,16 if value.lower().startswith('0x') else 10)
    need(0<=v<=maxval,reason)
    return v

def identity(path, *, directory=False):
    p=Path(path)
    need(p.is_absolute() and '..' not in p.parts,'OWNED_ETL_PATH')
    for a in (*reversed(p.parents),p):
        s=a.lstat()
        need(not getattr(s,'st_file_attributes',0)&0x400,'OWNED_ETL_REPARSE')
        if a==p and not directory:
            need(stat.S_ISREG(s.st_mode) and s.st_nlink==1,'OWNED_ETL_UNIQUE_FILE')
        else:need(stat.S_ISDIR(s.st_mode),'OWNED_ETL_ANCESTOR')
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_nlink)

def sealed_fixture(path,owned_root,expected_sha, *, check_name=True):
    p=Path(path);root=Path(owned_root)
    identity(root,directory=True)
    need(p.parent==root and p.name=='fixture.etl' if check_name else p.parent==root,'OWNED_ETL_EXACT_RELATIVE')
    signature=identity(p)
    need(signature[1]>0 and 0<signature[2]<MAX_ETL and
         isinstance(expected_sha,str) and SHA256_RE.fullmatch(expected_sha),'OWNED_ETL_BOUND')
    with p.open('rb') as f:got=file_digest(f,'sha256').hexdigest()
    need(identity(p)==signature and got==expected_sha,'OWNED_ETL_PIN')
    return signature

@dataclass(frozen=True,repr=False)
class Decoded:
    provider:str
    kind:str
    time:str
    eid:int
    version:int
    opcode:int
    pid:int
    tid:int
    fields:tuple[tuple[str,str],...]
    unnamed_or_binary:bool

def q(name):return '{'+N+'}'+name

def decode(xml):
    need(isinstance(xml,str) and 0<len(xml)<=MAX_ONE_XML and
         '<!' not in xml and '\x00' not in xml,'XML_BOUND_DECLARATION')
    try:root=X.fromstring(xml)
    except X.ParseError:raise Refused('XML_SYNTAX') from None
    need(root.tag==q('Event'),'XML_EVENT_NAMESPACE')
    stack=[(root,0)];nodes=0
    while stack:
        e,depth=stack.pop();nodes+=1
        need(nodes<=220 and depth<=12 and len(e.attrib)<=20 and
             all(len(k)<=100 and len(v)<=2048 for k,v in e.attrib.items()),'XML_STRUCTURAL_BUDGET')
        stack.extend((n,depth+1) for n in e)
    s=root.find(q('System'))
    need(s is not None and len(root.findall(q('System')))==1,'XML_EVENT_HEADER')
    provider=s.find(q('Provider'));exe=s.find(q('Execution'))
    need(provider is not None,'XML_PROVIDER_IDENTITY')
    ext='{'+TRACE+'}ExtendedTracingInfo'
    exts=root.findall(ext)
    need(len(exts)<=1,'XML_MULTIPLE_TRACE_EXTENSIONS')
    identity_override=exts[0].findtext('{'+TRACE+'}EventGuid') if exts else None
    try:
        guid=str(UUID(provider.get('Guid','').strip('{}')))
        kind=str(UUID(identity_override.strip('{}'))) if identity_override is not None else guid
    except ValueError:raise Refused('XML_PROVIDER_IDENTITY') from None
    need(kind==guid or guid==CLASSIC_SYSTEM,'XML_CLASS_AND_PROVIDER_MISMATCH')
    t=s.find(q('TimeCreated'))
    need(t is not None and t.get('SystemTime') is not None,'XML_TIME_REQUIRED')
    event=num(s.findtext(q('EventID')),'XML_EVENT_ID',65535)
    ver=num(s.findtext(q('Version')),'XML_EVENT_VERSION',255)
    opcode=num(s.findtext(q('Opcode')),'XML_OPCODE',255)
    if kind==CLASSIC_HEADER:
        pid=tid=0
    else:
        need(exe is not None,'XML_REQUIRED_EXECUTION')
        pid=num(exe.get('ProcessID'),'XML_PID',2**32-1)
        tid=num(exe.get('ThreadID'),'XML_TID',2**32-1)
    event_data=root.find(q('EventData'));fields={};opaque=False
    if len(root.findall(q('EventData')))>1:raise Refused('XML_DUPLICATE_PAYLOAD')
    if event_data is not None:
        need(len(event_data)<=96,'XML_PAYLOAD_FIELD_CAP')
        for d in event_data:
            name=d.get('Name','')
            if d.tag!=q('Data') or not RX_KEY.fullmatch(name):
                opaque=True
                continue
            name=name.casefold()
            need(name not in fields and len(d)==0,'XML_PAYLOAD_DUPLICATE_OR_TREE')
            v=d.text or ''
            need(len(v)<=32768,'XML_VALUE_CAP')
            fields[name]=v
    # A legacy record may be exposed as UserData, Binary or without names.
    # This is not independently typed evidence; never interpret its raw words.
    if any(c.tag not in (q('System'),q('EventData'),q('RenderingInfo'),ext) for c in root):
        opaque=True
    return Decoded(guid,kind,t.get('SystemTime'),event,ver,opcode,pid,tid,tuple(sorted(fields.items())),opaque)

class Native:
    def __init__(self):
        need(os.name=='nt' and sys.implementation.name=='cpython' and C.sizeof(P)==8 and C.sizeof(C.c_wchar)==2,
             'WINDOWS_X64_STANDARD_ABI_REQUIRED')
        # Platform DLL, not a downloaded external tool or an alternative trust
        # gate. Prove the loaded module path is native GetSystemDirectory().
        k=C.WinDLL('kernel32.dll',winmode=SYSTEM32_EXCLUSIVE,use_last_error=True)
        w=C.WinDLL('wevtapi.dll',winmode=SYSTEM32_EXCLUSIVE,use_last_error=True)
        system_name=k.GetSystemDirectoryW;system_name.argtypes=(PW,U32);system_name.restype=U32
        module_name=k.GetModuleFileNameW;module_name.argtypes=(P,PW,U32);module_name.restype=U32
        cur=k.GetCurrentProcess;cur.argtypes=();cur.restype=P
        wow=k.IsWow64Process2;wow.argtypes=(P,C.POINTER(C.c_uint16),C.POINTER(C.c_uint16));wow.restype=BOOL
        a,b=C.c_uint16(),C.c_uint16()
        need(wow(cur(),C.byref(a),C.byref(b)) and (a.value,b.value)==(0,0x8664),
             'WINDOWS_NATIVE_AMD64_REQUIRED')
        d=C.create_unicode_buffer(2048)
        m=C.create_unicode_buffer(2048)
        need(0<system_name(d,len(d))<len(d) and 0<module_name(w._handle,m,len(m))<len(m)
             and canon(m.value)==canon(ntpath.join(d.value,'wevtapi.dll')),'NATIVE_MODULE_ORIGIN')
        self.dll=w
        self.query=w.EvtQuery; self.query.argtypes=(P,PW,PW,U32);self.query.restype=P
        self.next=w.EvtNext; self.next.argtypes=(P,U32,C.POINTER(P),U32,U32,C.POINTER(U32));self.next.restype=BOOL
        self.render=w.EvtRender; self.render.argtypes=(P,P,U32,U32,P,C.POINTER(U32),C.POINTER(U32));self.render.restype=BOOL
        self.close=w.EvtClose; self.close.argtypes=(P,);self.close.restype=BOOL

    @contextmanager
    def handle(self,h,missing):
        need(bool(h),missing)
        try:yield h
        finally:need(self.close(h),'NATIVE_CLOSE_FAILED')

    def render_xml(self,h):
        used,props=U32(),U32()
        good=self.render(None,h,RENDER_XML,0,None,C.byref(used),C.byref(props))
        need(not good and C.get_last_error()==INSUFFICIENT_BUFFER and 2<=used.value<=MAX_ONE_XML
             and used.value%2==0,'NATIVE_XML_SIZE_REFUSED')
        buf=C.create_string_buffer(used.value)
        need(self.render(None,h,RENDER_XML,len(buf),buf,C.byref(used),C.byref(props)) and
             2<=used.value<=len(buf) and used.value%2==0,'NATIVE_RENDER_REFUSED')
        raw=buf.raw[:used.value]
        need(raw.endswith(b'\0\0'),'NATIVE_XML_TERMINATOR')
        try:return raw[:-2].decode('utf-16-le'),len(raw)
        except UnicodeError:raise Refused('NATIVE_XML_ENCODING') from None

    def frames(self,etl, *, overall_s=9):
        need(0<overall_s<=12,'NATIVE_READER_TIMEOUT_BOUND')
        deadline=time.monotonic()+overall_s
        with self.handle(self.query(None,str(etl),None,QUERY_FILE_FORWARD),'NATIVE_ETL_QUERY_DENIED') as qh:
            slot=(P*1)()
            seen,byte_count=0,0
            while time.monotonic()<deadline:
                n=U32()
                ok=self.next(qh,1,slot,250,0,C.byref(n))
                if not ok:
                    err=C.get_last_error()
                    if err==NO_MORE_ITEMS and n.value==0:return
                    raise Refused('NATIVE_ETL_DRAIN_REFUSED')
                need(n.value==1 and bool(slot[0]),'NATIVE_EVENT_COUNT_UNPROVED')
                with self.handle(slot[0],'NATIVE_EVENT_HANDLE'):
                    xml,size=self.render_xml(slot[0])
                seen+=1;byte_count+=size
                need(seen<=MAX_EVENTS and byte_count<=MAX_TOTAL_XML,'NATIVE_COLLECTION_BUDGET')
                yield xml
            raise Refused('NATIVE_ETL_READER_DEADLINE')

def loss_and_count(producer,other_reader,decoded_count):
    need(type(producer) is dict and type(other_reader) is dict,'INDEPENDENT_COUNTERS_REQUIRED')
    need(all(type(producer.get(k)) is int and producer[k]==0 for k in ACCOUNT_BOUNDARY),
         'PRODUCER_DROP_OR_UNKNOWN')
    need(other_reader.get('complete') is True and
         all(type(other_reader.get(k)) is int and other_reader[k]==0 for k in ('events_lost','buffers_lost')),
         'REFERENCE_READER_DROP_OR_INCOMPLETE')
    p=producer.get('buffers_written');a=other_reader.get('buffers_written');b=other_reader.get('buffers_read')
    c=other_reader.get('buffer_callbacks')
    need(all(type(k) is int for k in (p,a,b,c)) and p==a==b==c and p>0,'BUFFER_ACCOUNTING_MISMATCH')
    a=other_reader.get('start_time');b=other_reader.get('end_time')
    need(type(a) is int and type(b) is int and 0<a<b and other_reader.get('pointer_size')==8,'REFERENCE_TIME_OR_ABI_NOT_PROVED')
    # Do not invent a reader-specific off-by-N relation just to claim complete.
    # Document a normalization only if genuine native evidence proves it.
    n=other_reader.get('records')
    need(type(n) is int and type(decoded_count) is int and decoded_count==n and n>0,'CROSS_READER_COUNT_UNPROVED')

def run_owned(etl,root,expected_sha,producer,counter_reader,check_event):
    sig=sealed_fixture(etl,root,expected_sha)
    # A previously matched controller/Job is responsible for hard process
    # timeout (EvtQuery/EvtRender duration is not separately guaranteed).
    api=Native()
    count=0
    for frame in api.frames(etl):
        count+=1
        check_event(decode(frame))
    loss_and_count(producer,counter_reader,count)
    need(sealed_fixture(etl,root,expected_sha)==sig,'READBACK_ETL_MUTATED')
    return {'native_reader':'System32/wevtapi.dll','event_count':count,'all_frames_drained':True,
            'independent_buffer_match':True,'application_isolation':'NOT_PROVED_BY_READER_ALONE'}

if __name__=='__main__':
    raise SystemExit('Unarmed fixture reader; no Windows query from the standalone entry.')
