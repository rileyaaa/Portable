"""Offline wire checker for a future separately approved pilot bootstrap."""
from __future__ import annotations
import json
import re
from pathlib import Path
import runpy

DIAG=runpy.run_path(str(Path(__file__).resolve().with_name("witness_diagnostics.py")))

PREFIX=b"PORTABLE_ETW_CAL="
SCOPE="EFFECTIVE_SCOPE_READBACK"
SCOPE_KEYS={"enable_flags","log_mode","file_limit","buffer_range","strict_scope_accepted"}
NORM={"EXACT","UNAVAILABLE","INCREASE_COMPATIBLE_WITH_DOCUMENTED_ROUNDING_NOT_PROVED",
      "NOT_DOCUMENTED_AS_BUFFER_SIZE_ROUNDUP","EQUALS_DOCUMENTED_CPU_FLOOR",
      "LOWER_THAN_REQUEST_LIMIT_POSSIBLE_NOT_PROVED","CONSISTENT_WITH_RAISED_MINIMUM","UNEXPLAINED"}
FIELD_MAP={
 "enable_flags":{"requested","actual","delta","disk_dependency"},
 "log_mode":{"requested","actual","delta","hybrid_default_compatible","disallowed_modes_present"},
 "file_limit":{"requested_mib","actual_native_value","effective_unit","unbounded"},
 "buffer_range":{"requested_kib","actual_kib","requested_min","actual_min","requested_max","actual_max",
                 "allocated_at_readback","free_at_readback","logical_processors","documented_reserve_floor",
                 "normalization_diagnostics","hard_pool_kib"},
}
TEXT={
 "disk_dependency":{None,"SDK_DISK_FILENAME_FLAG_REQUIRES_DISK_IO",
                    "MISSING_DISK_FILENAME_WITH_UNMET_SDK_DEPENDENCY","EXTRA_DISK_BIT_MATCHES_SDK_DEPENDENCY_NOT_PROVED_NORMALIZATION"},
 "hybrid_default_compatible":{None,"STOP_BIT_COMPATIBLE_WITH_DOCUMENTED_DEFAULT","PERSIST_BIT_COMPATIBLE_WITH_DOCUMENTED_DEFAULT"},
 "effective_unit":{"MIB_MODE","KIB_MODE_BIT_PRESENT","UNKNOWN"},
}
END_KEYS={"stage","witness","producer","consumer","peak_sampled","schemas","decode_failure_classes",
          "decode_field_failures","named_session_stopped","fixture_cleanup","product_release","code","synthetic_registry_absent","fixture_process_quiescence_proved","header_checks","witness_diagnostics"}
CEILING=65_536


def plain_integer(v):return v is None or type(v) is int and 0<=v<2**32


def guarded_scope(item):
    if not isinstance(item,dict) or set(item)!={"stage","scope","fixture_started","product_release"} or (
            item["stage"]!=SCOPE or item["fixture_started"] is not False or item["product_release"]!="NOT_TESTED"):
        raise ValueError("unexpected_scope_receipt")
    q=item["scope"]
    if not isinstance(q,dict) or set(q)!=SCOPE_KEYS or type(q["strict_scope_accepted"]) is not bool:
        raise ValueError("unexpected_scope_shape")
    for k,keys in FIELD_MAP.items():
        group=q[k]
        if not isinstance(group,dict) or set(group)!=keys:raise ValueError("unexpected_scope_field")
        for name,v in group.items():
            if name in TEXT:
                if v not in TEXT[name]:raise ValueError("unexpected_scope_label")
            elif name=="delta":
                if v is not None and (not isinstance(v,dict) or set(v)!={"missing","additional"} or
                             any(type(x) is not int or not plain_integer(x) for x in v.values())):
                    raise ValueError("unexpected_scope_delta")
            elif name=="unbounded":
                if v is not None and type(v) is not bool:raise ValueError("unexpected_file_limit")
            elif name=="normalization_diagnostics":
                if not isinstance(v,dict) or set(v)!={"buffer_kib","minimum","maximum"} or any(x not in NORM for x in v.values()):
                    raise ValueError("unexpected_buffer_classification")
            elif not plain_integer(v):
                raise ValueError("unexpected_scope_value")
    return item


def parse(output,rc):
    if len(output)>CEILING or type(rc) is not int:raise ValueError("receipt_limit")
    lines=output.splitlines()
    if len(lines) not in (1,2) or any(not line.startswith(PREFIX) for line in lines):
        raise ValueError("receipt_count")
    def unique(pairs):
        out={}
        for k,v in pairs:
            if k in out:raise ValueError("duplicate_receipt_key")
            out[k]=v
        return out
    supplied=[json.loads(line[len(PREFIX):],object_pairs_hook=unique) for line in lines]
    pre=guarded_scope(supplied[0]) if len(supplied)==2 else None
    end=supplied[-1]
    if (not isinstance(end,dict) or not set(end)<=END_KEYS or end.get("product_release")!="NOT_TESTED"
            or not isinstance(end.get("stage"),str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{2,60}",end["stage"])
            or end["stage"]==SCOPE):
        raise ValueError("unexpected_final_receipt")
    if "header_checks" in end:
        h=end["header_checks"]
        keys={"controller_mode","etl_header_mode","mode_missing_bits","mode_additional_bits","pointer_size",
              "header_start_positive","header_end_after_start","header_start_filetime","header_end_filetime",
              "completeness_checks","buffer_counts"}
        if not isinstance(h,dict) or set(h)!=keys:
            raise ValueError("unreviewed_header_check_fields")
        for label,value in h.items():
            if label=="completeness_checks":
                checks={"reader_returned_complete","callbacks_and_buffers_equal_positive","records_positive",
                        "ordered_nonzero_times","pointer_width_x64","unchanged_logging_mode"}
                if not isinstance(value,dict) or set(value)!=checks or not all(type(v) is bool for v in value.values()):
                    raise ValueError("unreviewed_header_predicates")
            elif label=="buffer_counts":
                if not isinstance(value,dict) or set(value)!={"controller_written","header_written","reported_read","callbacks"} or not all(plain_integer(v) for v in value.values()):
                    raise ValueError("unreviewed_header_buffer_counts")
            elif label in {"header_start_positive","header_end_after_start"}:
                if type(value) is not bool:raise ValueError("unreviewed_header_time_order")
            elif value is not None and (type(value) is not int or not 0<=value<2**63):
                raise ValueError("unreviewed_header_numeric")
    if "witness_diagnostics" in end:
        w=end["witness_diagnostics"]
        if not isinstance(w,dict) or set(w)!=DIAG["NAMES_FIELDS"] or any(
               type(v) is not int or not 0<=v<=DIAG["EVIDENCE_COUNT_CAP"] for v in w.values()):
            raise ValueError("unreviewed_witness_counts")
    if "fixture_process_quiescence_proved" in end and type(end["fixture_process_quiescence_proved"]) is not bool:
        raise ValueError("unexpected_fixture_quiescence")
    if end["stage"]=="EFFECTIVE_SCOPE_UNPROVED" and (not pre or pre["scope"]["strict_scope_accepted"]):
        raise ValueError("missing_failed_scope")
    if (rc==0)!=(end["stage"]=="FIXTURE_CALIBRATED_ONLY"):
        raise ValueError("inconsistent_native_exit")
    if rc==0 and (not pre or not pre["scope"]["strict_scope_accepted"]):
        raise ValueError("unverified_success_scope")
    return pre,end
