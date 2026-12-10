"""Data-only, allowlisted ETW readback diagnostics. Nothing here grants a pass."""
from __future__ import annotations

HYBRID_STOP=0x00400000
HYBRID_PERSIST=0x00800000
SYSTEM_LOGGER=0x02000000
SEQUENTIAL=0x00000001
FILE_UNIT_KIB=0x00002000
DISK_IO=0x00000100
DISK_FILENAME=0x00000200
SHARED_BUFFER=0x10000000
UNSAFE_MODES=0x00000002 | 0x00000004 | 0x00000008 | 0x00000100 | 0x00000400
BUFFER_KIB_LIMIT=128
BUFFER_COUNT_LIMIT=128


def u32(value):
    return value if type(value) is int and 0<=value<2**32 else None


def bitdiff(got,want):
    return None if got is None else {"missing":want&~got,"additional":got&~want}


def scope_report(actual,requested,*,logical_processors=None):
    # Field names are fixed. Never serialize Paths, Guid, pointers, buffers,
    # buffer content, environment, privilege or DLL/module output.
    flags=u32(actual.get("enable_flags")); mode=u32(actual.get("log_file_mode"))
    file_limit=u32(actual.get("maximum_file_size")); kb=u32(actual.get("buffer_size"))
    lo=u32(actual.get("minimum_buffers")); hi=u32(actual.get("maximum_buffers"))
    nb=u32(actual.get("number_of_buffers")); free=u32(actual.get("free_buffers"))
    req_flags=requested["enable_flags"]; req_mode=requested["log_file_mode"]
    req_limit=requested["maximum_file_size"]
    fd=bitdiff(flags,req_flags)
    md=bitdiff(mode,req_mode)
    hybrid=None
    if md is not None and md["missing"]==0 and not req_mode&(HYBRID_STOP|HYBRID_PERSIST):
        hybrid={HYBRID_STOP:"STOP_BIT_COMPATIBLE_WITH_DOCUMENTED_DEFAULT",
                HYBRID_PERSIST:"PERSIST_BIT_COMPATIBLE_WITH_DOCUMENTED_DEFAULT"}.get(md["additional"])
    disk_dependency_requested=(bool(req_flags&DISK_FILENAME) and not bool(req_flags&DISK_IO))
    disk_note=None
    if disk_dependency_requested:
        if fd and fd["missing"]==DISK_FILENAME and fd["additional"]==0:
            disk_note="MISSING_DISK_FILENAME_WITH_UNMET_SDK_DEPENDENCY"
        elif fd and fd["missing"]==0 and fd["additional"]==DISK_IO:
            disk_note="EXTRA_DISK_BIT_MATCHES_SDK_DEPENDENCY_NOT_PROVED_NORMALIZATION"
        else:disk_note="SDK_DISK_FILENAME_FLAG_REQUIRES_DISK_IO"
    cpus=u32(logical_processors)
    minimum_floor=(2 if mode is not None and mode&SHARED_BUFFER else cpus*2 if cpus else None)
    normalized={"buffer_kib":"UNAVAILABLE","minimum":"UNAVAILABLE","maximum":"UNAVAILABLE"}
    req_kb=requested["buffer_size"]
    req_lo=requested["minimum_buffers"];req_hi=requested["maximum_buffers"]
    if kb is not None:
        normalized["buffer_kib"]=("EXACT" if kb==req_kb else
                 "INCREASE_COMPATIBLE_WITH_DOCUMENTED_ROUNDING_NOT_PROVED"
                   if kb>req_kb else "NOT_DOCUMENTED_AS_BUFFER_SIZE_ROUNDUP")
    if lo is not None:
        normalized["minimum"]=("EXACT" if lo==req_lo else
                 "EQUALS_DOCUMENTED_CPU_FLOOR" if minimum_floor and lo==minimum_floor>req_lo else
                 "LOWER_THAN_REQUEST_LIMIT_POSSIBLE_NOT_PROVED" if lo<req_lo else "UNEXPLAINED")
    if hi is not None:
        normalized["maximum"]=("EXACT" if hi==req_hi else
                  "CONSISTENT_WITH_RAISED_MINIMUM" if lo and hi>=lo>req_hi else
                  "LOWER_THAN_REQUEST_LIMIT_POSSIBLE_NOT_PROVED" if hi<req_hi else "UNEXPLAINED")
    units="KIB_MODE_BIT_PRESENT" if mode is not None and mode&FILE_UNIT_KIB else "MIB_MODE" if mode is not None else "UNKNOWN"
    # Preserve the original strict flags/mode/capacity and bounded buffer
    # gates while requiring actual internally consistent reserve allocation.
    # No documented-default classification below can change this Boolean.
    strict=(flags==req_flags and mode==req_mode and file_limit==req_limit and
            all(n is not None for n in (kb,lo,hi,nb,free)) and
            0<kb<=BUFFER_KIB_LIMIT and 0<lo<=hi<=BUFFER_COUNT_LIMIT and
            lo<=nb<=hi and 0<=free<=nb)
    return {
       "enable_flags":{"requested":req_flags,"actual":flags,"delta":fd,"disk_dependency":disk_note},
       "log_mode":{"requested":req_mode,"actual":mode,"delta":md,"hybrid_default_compatible":hybrid,
                   "disallowed_modes_present":None if mode is None else mode&UNSAFE_MODES},
       "file_limit":{"requested_mib":req_limit,"actual_native_value":file_limit,"effective_unit":units,
                     "unbounded":file_limit==0 if file_limit is not None else None},
       "buffer_range":{"requested_kib":req_kb,"actual_kib":kb,
                       "requested_min":req_lo,"actual_min":lo,"requested_max":req_hi,"actual_max":hi,
                       "allocated_at_readback":nb,"free_at_readback":free,
                       "logical_processors":cpus,"documented_reserve_floor":minimum_floor,
                       "normalization_diagnostics":normalized,"hard_pool_kib":BUFFER_KIB_LIMIT*BUFFER_COUNT_LIMIT},
       "strict_scope_accepted":strict,
    }
