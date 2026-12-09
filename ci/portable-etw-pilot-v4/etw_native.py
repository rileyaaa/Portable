"""Native ETW ABI and bounded named controller/consumer; Windows pilot only."""
from __future__ import annotations
import ctypes as C
from pathlib import Path
from uuid import UUID,uuid4
import os
import time
import hashlib
import stat
import runpy

U8=C.c_uint8; U16=C.c_uint16; U32=C.c_uint32; U64=C.c_uint64
I32=C.c_int32; I64=C.c_int64; P=C.c_void_p
SESSION="PortableQA-Windows-Isolation-Calibration"
SYSTEM_LOGGER=0x02000000
FILE_SEQUENTIAL=1
WNODE_TRACED_GUID=0x00020000
DISK_IO=0x00000100
DISK_FILE_IO=0x00000200
# The SDK explicitly requires DISK_IO for DISK_FILE_IO.
FLAGS=(0x1|0x2|0x4|DISK_IO|DISK_FILE_IO|0x00020000|0x02000000|0x04000000)
MAX_MIB=64
SOFT_BYTES=48*1024*1024
HARD_BYTES=MAX_MIB*1024*1024
STOP_ON_HYBRID_SHUTDOWN=0x00400000
# Avoid letting Windows choose STOP versus PERSIST implicitly. The stricter
# nonpersistent documented policy is explicitly requested and read back.
WINMODE=SYSTEM_LOGGER|FILE_SEQUENTIAL|STOP_ON_HYBRID_SHUTDOWN
HEADER_RECORD=0x10000000
MAX_RECORDS=900_000
REPARSE=0x400
KEYSIZE=1024
INSTANCE_NOT_FOUND=4201
CLASSIC=0x0100
SCOPE=runpy.run_path(str(Path(__file__).resolve().with_name("scope_readback.py")))
REQUEST_SCOPE=dict(enable_flags=FLAGS,log_file_mode=WINMODE,maximum_file_size=MAX_MIB,
                   buffer_size=64,minimum_buffers=16,maximum_buffers=64)

class Guid(C.Structure):
    _fields_=[("data1",U32),("data2",U16),("data3",U16),("data4",U8*8)]
    def uuid(self):
        return UUID(bytes_le=bytes(self))

class Wnode(C.Structure):
    _fields_=[("buffer_size",U32),("provider_id",U32),("historical_context",U64),
              ("system_time",I64),("guid",Guid),("client_context",U32),("flags",U32)]

class Properties(C.Structure):
    _fields_=[("wnode",Wnode),*( (x,U32) for x in
       ("buffer_size","minimum_buffers","maximum_buffers","maximum_file_size","log_file_mode","flush_timer",
        "enable_flags","age_limit","number_of_buffers","free_buffers","events_lost","buffers_written",
        "log_buffers_lost","realtime_buffers_lost")),
       ("logger_thread_id",P),("log_file_name_offset",U32),("logger_name_offset",U32)]

class Descriptor(C.Structure):
    _fields_=[("id",U16),("version",U8),("channel",U8),("level",U8),("opcode",U8),
              ("task",U16),("keyword",U64)]

class EventHeader(C.Structure):
    _fields_=[("size",U16),("header_type",U16),("flags",U16),("property",U16),
              ("thread",U32),("process",U32),("ts",I64),("provider",Guid),
              ("descriptor",Descriptor),("cpu_time",U64),("activity",Guid)]

class EventRecord(C.Structure):
    _fields_=[("header",EventHeader),("buffer_context",U32),("extended_count",U16),
              ("length",U16),("extended",P),("data",P),("context",P)]

class LegacyHeader(C.Structure):
    _fields_=[("size",U16),("type_flags",U16),("version",U32),("thread",U32),("process",U32),
              ("ts",I64),("guid",Guid),("times",U64)]

class LegacyEvent(C.Structure):
    _fields_=[("header",LegacyHeader),("instance",U32),("parent_instance",U32),
              ("parent",Guid),("data",P),("length",U32),("context",U32)]

class TZ(C.Structure):
    _fields_=[("bias",I32),("standard_name",U16*32),("standard_date",U16*8),("standard_bias",I32),
              ("daylight_name",U16*32),("daylight_date",U16*8),("daylight_bias",I32)]

class LogHeader(C.Structure):
    _fields_=[("buffer_size",U32),("version",U32),("provider_version",U32),("number_of_processors",U32),
              ("end_time",I64),("timer_resolution",U32),("maximum_file_size",U32),("log_file_mode",U32),
              ("buffers_written",U32),("start_buffers",U32),("pointer_size",U32),("events_lost",U32),
              ("cpu_mhz",U32),("logger_name",P),("log_file_name",P),("time_zone",TZ),
              ("boot_time",I64),("perf_freq",I64),("start_time",I64),("reserved_flags",U32),
              ("buffers_lost",U32)]

class LogFile(C.Structure):
    _fields_=[("log_file_name",P),("logger_name",P),("current_time",I64),("buffers_read",U32),
              ("trace_mode",U32),("current_event",LegacyEvent),("header",LogHeader),("on_buffer",P),
              ("buffer_size",U32),("filled",U32),("events_lost_unused",U32),
              ("on_event",P),("is_kernel_trace",U32),("context",P)]

class PropertyDataDescriptor(C.Structure):
    _fields_=[("property_name",U64),("array_index",U32),("reserved",U32)]


def verify_abi():
    # x64 LLP64; no binding may start until these offsets are checked.
    if (C.sizeof(P)!=8 or C.sizeof(Guid)!=16 or C.sizeof(Wnode)!=48
        or C.sizeof(Properties)!=120 or Properties.logger_thread_id.offset!=104
        or C.sizeof(EventHeader)!=80 or EventHeader.activity.offset!=64 or C.sizeof(EventRecord)!=112
        or EventRecord.data.offset!=96 or C.sizeof(LegacyEvent)!=88
        or C.sizeof(TZ)!=172 or C.sizeof(LogHeader)!=280 or LogHeader.buffers_lost.offset!=276
        or C.sizeof(LogFile)!=448 or LogFile.header.offset!=120 or LogFile.on_event.offset!=424):
        raise ValueError("unsupported_x64_etw_abi")


def local_regular(path):
    try:s=path.lstat()
    except FileNotFoundError:return None
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or getattr(s,"st_file_attributes",0)&REPARSE:
        raise ValueError("invalid_trace_file_identity")
    return s


class Native:
    def __init__(self):
        verify_abi()
        if os.name!="nt" or C.sizeof(C.c_wchar)!=2:
            raise ValueError("windows_only")
        # Do not load arbitrary DLLs in package/search paths.
        system32=0x00000800   # LOAD_LIBRARY_SEARCH_SYSTEM32
        def api(module,name,args,ret):
            f=getattr(module,name);f.argtypes=args;f.restype=ret
            return f
        k=C.WinDLL("kernel32.dll",use_last_error=True,winmode=system32)
        self.active_processor_count=api(k,"GetActiveProcessorCount",[U16],U32)
        n=C.WinDLL("advapi32.dll",use_last_error=True,winmode=system32)
        t=C.WinDLL("tdh.dll",use_last_error=True,winmode=system32)
        self.start=api(n,"StartTraceW",[C.POINTER(U64),C.c_wchar_p,P],U32)
        self.control=api(n,"ControlTraceW",[U64,C.c_wchar_p,P,U32],U32)
        self.open=api(n,"OpenTraceW",[C.POINTER(LogFile)],U64)
        self.process=api(n,"ProcessTrace",[C.POINTER(U64),U32,P,P],U32)
        self.close=api(n,"CloseTrace",[U64],U32)
        self.p_size=api(t,"TdhGetPropertySize",[C.POINTER(EventRecord),U32,P,U32,
                             C.POINTER(PropertyDataDescriptor),C.POINTER(U32)],U32)
        self.p_get=api(t,"TdhGetProperty",[C.POINTER(EventRecord),U32,P,U32,
                             C.POINTER(PropertyDataDescriptor),U32,P],U32)

    def processor_sample(self):
        # ALL_PROCESSOR_GROUPS. A failure is recorded as unknown, never
        # supplied as a fabricated zero core count.
        got=self.active_processor_count(0xffff)
        return got or None

    def value(self,event,name,kind):
        # Named TDH properties, never guess classic MOF alignment or raw offset.
        w=C.create_unicode_buffer(name)
        desc=PropertyDataDescriptor(C.addressof(w),0xffffffff,0)
        n=U32()
        code=self.p_size(event,0,None,1,C.byref(desc),C.byref(n))
        if code!=0 or not 0<n.value<=32768:
            raise ValueError("property_size")
        buf=C.create_string_buffer(n.value)
        if self.p_get(event,0,None,1,C.byref(desc),n.value,buf):
            raise ValueError("property_data")
        raw=buf.raw
        if kind=="DWORD":
            if len(raw)!=4:raise ValueError("property_dword")
            return int.from_bytes(raw,"little")
        if kind=="THREAD_ID":
            # Semantic DWORD; some classic MOF descriptions tag it Pointer.
            # Permit the corroborated x64 representation only if no high bits.
            if (len(raw)==4 or len(raw)==8 and (event.contents.header.flags&0x60)==0x40
                    and raw[4:]==bytes(4)):
                return int.from_bytes(raw,"little")
            raise ValueError("property_thread_id_width")
        if kind=="POINTER":
            flags=event.contents.header.flags
            expected=4 if (flags&0x60)==0x20 else 8 if (flags&0x60)==0x40 else 0
            if not expected or len(raw)!=expected:
                raise ValueError("property_pointer")
            return int.from_bytes(raw,"little")
        if kind=="UTF16":
            if len(raw)%2 or raw[-2:]!=b"\x00\x00":raise ValueError("property_utf16")
            answer=raw[:-2].decode("utf-16-le","strict")
            if "\0" in answer:raise ValueError("property_string_ambiguous")
            return answer
        raise ValueError("unknown_tdh_type")


class TraceError(ValueError):
    def __init__(self,stage,code=0):
        super().__init__(stage)
        self.stage=stage;self.code=int(code)


def stats(p):
    return {k:int(getattr(p,k)) for k in ("events_lost","log_buffers_lost","realtime_buffers_lost",
              "buffers_written","enable_flags","log_file_mode","maximum_file_size","buffer_size",
              "minimum_buffers","maximum_buffers","number_of_buffers","free_buffers")}


class OwnedSession:
    def __init__(self,api,etl,*,on_scope=None):
        self.on_scope=on_scope
        self.api=api;self.etl=etl
        self.id=U64()
        self.guid=uuid4()
        self.active=False
        self.peak=0
        self.samples=0
        self.cap_hit=False
        self.stop_stats=None
        self.stop_verified=False
        self.scope_readback=None

    def buffer(self,starting=False, own=True):
        cap=C.sizeof(Properties)+2*KEYSIZE*2
        b=C.create_string_buffer(cap); p=Properties.from_buffer(b)
        p.wnode.buffer_size=cap
        if own:p.wnode.guid=Guid.from_buffer_copy(self.guid.bytes_le)
        p.logger_name_offset=C.sizeof(Properties);p.log_file_name_offset=p.logger_name_offset+KEYSIZE*2
        if starting:
            p.wnode.client_context=1  # QPC; ProcessTrace normalizes to FILETIME.
            p.wnode.flags=WNODE_TRACED_GUID
            for name,value in REQUEST_SCOPE.items():setattr(p,name,value)
            p.flush_timer=1
            v=str(self.etl).encode("utf-16-le")+b"\x00\x00"
            if len(v)>KEYSIZE*2:raise TraceError("ETL_PATH_LENGTH")
            C.memmove(C.addressof(b)+p.log_file_name_offset,v,len(v))
        return b,p

    def __enter__(self):
        if self.etl.exists() or self.etl.is_symlink():
            raise TraceError("ETL_PREEXISTS")
        b,p=self.buffer(starting=True)
        code=self.api.start(C.byref(self.id),SESSION,b)
        if code!=0:  # Includes collision/foreign instance; never stop it.
            raise TraceError("START_REFUSED",code)
        self.active=True
        try:
            q=self.query()
            sample=getattr(self.api,"processor_sample",lambda:None)()
            self.scope_readback=SCOPE["scope_report"](q,REQUEST_SCOPE,logical_processors=sample)
            if self.on_scope is not None:self.on_scope(self.scope_readback)
            if not self.scope_readback["strict_scope_accepted"]:
                raise TraceError("EFFECTIVE_SCOPE_UNPROVED")
        except BaseException:
            self.__exit__(None,None,None)
            raise
        return self

    def query(self):
        if not self.active:raise TraceError("SESSION_NOT_OWNED")
        b,p=self.buffer()
        rc=self.api.control(self.id.value,None,b,0)
        if rc:raise TraceError("QUERY_REFUSED",rc)
        if p.wnode.guid.uuid()!=self.guid:
            raise TraceError("QUERY_IDENTITY")
        return stats(p)

    def sample(self):
        f=local_regular(self.etl)
        if f is not None:
            self.peak=max(self.peak,f.st_size);self.samples+=1
            if f.st_size>=SOFT_BYTES:
                self.cap_hit=True
                raise TraceError("ETL_SAMPLE_LIMIT")

    def __exit__(self,*_):
        if not self.active:return
        b,p=self.buffer()
        rc=self.api.control(self.id.value,None,b,1)
        self.active=False
        if rc:raise TraceError("OWNED_STOP_UNPROVED",rc)
        if p.wnode.guid.uuid()!=self.guid:raise TraceError("STOP_IDENTITY")
        self.stop_stats=stats(p)
        b,_=self.buffer(own=False)
        rc=self.api.control(0,SESSION,b,0)
        if rc!=INSTANCE_NOT_FOUND:
            raise TraceError("SESSION_ABSENCE_UNPROVED",rc)
        self.stop_verified=True


def consume(api,etl,decode,*,seconds=15):
    if os.name!="nt":raise TraceError("WINDOWS_ONLY")
    file=local_regular(etl)
    if file is None or not 0<file.st_size<HARD_BYTES:raise TraceError("ETL_CLOSED_SIZE")
    buf_cb=C.WINFUNCTYPE(U32,C.POINTER(LogFile)); evt_cb=C.WINFUNCTYPE(None,C.POINTER(EventRecord))
    deadline=time.monotonic()+seconds
    count=0; cb_count=0; api_buffers=0; abort=None
    def on_event(event):
        nonlocal count,abort
        # Exceptions must never escape a ctypes callback.
        count+=1
        if abort is not None:return
        if count>MAX_RECORDS or time.monotonic()>=deadline:
            abort="CONSUMER_BUDGET";return
        try:decode(api,event)
        except Exception:abort="UNEXPECTED_CONSUMER_ERROR"
    def on_buffer(payload):
        nonlocal cb_count,api_buffers,abort
        cb_count+=1
        value=payload.contents.buffers_read
        if value<=api_buffers:abort="CONSUMER_BUFFER_ORDER"
        api_buffers=value
        if time.monotonic()>=deadline:abort=abort or "CONSUMER_BUDGET"
        return 0 if abort else 1
    handler=buf_cb(on_buffer);event=evt_cb(on_event)
    path=C.create_unicode_buffer(str(etl))
    log=LogFile()
    log.log_file_name=C.addressof(path);log.trace_mode=HEADER_RECORD
    log.on_buffer=C.cast(handler,P).value;log.on_event=C.cast(event,P).value
    h=api.open(C.byref(log))
    if h==2**64-1:raise TraceError("OPEN_LOG_REFUSED",C.get_last_error())
    handle=U64(h)
    pre_header={k:int(getattr(log.header,k)) for k in
                ("events_lost","buffers_lost","buffers_written","start_time","end_time","log_file_mode","pointer_size")}
    try:
        code=api.process(C.byref(handle),1,None,None)
    finally:
        close=api.close(handle)
    after=local_regular(etl)
    if close:raise TraceError("CONSUMER_CLOSE",close)
    if abort is not None:raise TraceError(abort,code)
    if code!=0:raise TraceError("CONSUMER_NOT_DRAINED",code)
    if after is None or any(getattr(after,k)!=getattr(file,k) for k in
            ("st_size","st_mtime_ns","st_ino","st_dev","st_nlink")):
        raise TraceError("ETL_CHANGED_DURING_CONSUME")
    return dict(pre_header,buffers_read=api_buffers,buffer_callbacks=cb_count,records=count,
                raw_size=file.st_size,complete=True)
