"""Controlled ETW diagnostics only: cannot certify containment or infer data loss."""
from __future__ import annotations
from collections import Counter

EVIDENCE_COUNT_CAP=900_000
NAME_LOOKUP_CAP=512
FILE_OPS=frozenset({64,67,68,71})
FILE_NAMES=frozenset({0,32,35,36})
REG_KEY_OPS=frozenset({10,11,12,22,23,27})
NAMES_FIELDS=frozenset({
    "source_file_key_seen","destination_file_key_seen","source_destination_common_key_diagnostic",
    "name_lookup_failures","name_lookup_skipped_budget","name_lookup_attempts","file_source_open_claim","file_destination_open_claim",
    "file_source_open_child_thread","file_destination_open_child_thread",
    "file_actor_matches_child","file_actor_unknown","file_actor_child_thread_seen_without_window",
    "file_actor_unknown_header_child","file_completion_seen_while_pending","file_completion_matched",
    "file_completion_non_success","file_writer_matched_success",
    "file_rename_matched_success","file_pending_left","file_pending_create",
    "file_pending_read","file_pending_write","file_pending_rename","registry_scope_key_seen",
    "registry_successful_setvalue_seen_while_fixture_live","registry_setvalue_success_child_header",
    "registry_setvalue_child_thread","registry_setvalue_child_thread_hive_or_handle_match",
    "thread_start_for_child","thread_start_before_child_active",
    "thread_end_for_child","unresolved_semantic_counters",
})


def integer(value,limit=2**63):
    return value if type(value) is int and 0<=value<limit else None


def header_receipt(controller,read):
    """Unhide each previously silent comparator, without replacing the strict gate."""
    a=integer(read.get("start_time"))
    b=integer(read.get("end_time"))
    prodmode=integer(controller.get("log_file_mode"),2**32)
    filemode=integer(read.get("log_file_mode"),2**32)
    ptr=integer(read.get("pointer_size"),256)
    buffers={name:integer(d.get(key),2**32) for name,d,key in (
        ("controller_written",controller,"buffers_written"),
        ("header_written",read,"buffers_written"),
        ("reported_read",read,"buffers_read"),
        ("callbacks",read,"buffer_callbacks"),
    )}
    expected=set(buffers.values())
    return {
        "controller_mode":prodmode,
        "etl_header_mode":filemode,
        "mode_missing_bits":None if prodmode is None or filemode is None else prodmode&~filemode,
        "mode_additional_bits":None if prodmode is None or filemode is None else filemode&~prodmode,
        "pointer_size":ptr,
        "header_start_positive":a is not None and a>0,
        "header_end_after_start":a is not None and b is not None and b>a,
        "header_start_filetime":a,"header_end_filetime":b,
        "completeness_checks":{
             "reader_returned_complete":read.get("complete") is True,
             "callbacks_and_buffers_equal_positive":len(expected)==1 and None not in expected and 0 not in expected,
             "records_positive":bool(integer(read.get("records"))),
             "ordered_nonzero_times":a is not None and b is not None and 0<a<b,
             "pointer_width_x64":ptr==8,
             "unchanged_logging_mode":prodmode is not None and filemode==prodmode,
        },
        "buffer_counts":buffers,
    }


class FixtureDiag:
    """Use only exact known fixture path comparisons; store no paths or pointers in receipts."""
    def __init__(self, exact):
        self.exact=exact
        self.count=Counter()
        self.key_roles={"source":set(),"destination":set()}
        self.thread_seen=set()

    def add(self,key):
        if key not in NAMES_FIELDS:raise ValueError("unreviewed_diagnostic_key")
        n=self.count[key]
        if n<EVIDENCE_COUNT_CAP:self.count[key]=n+1

    def allow_name_lookup(self):
        if self.count["name_lookup_attempts"]>=NAME_LOOKUP_CAP:
            self.add("name_lookup_skipped_budget")
            return False
        self.add("name_lookup_attempts")
        return True

    def names(self,op,key,path,w):
        if op not in FILE_NAMES:raise ValueError("unexpected_file_name_opcode")
        if not key:return
        # Windows FileIo_Name's payload FileObject maps to another event's
        # FileKey, not to the per-open FileObject. This is diagnostic only;
        # map membership cannot turn an unknown actor/destination into proof.
        for name,aliases in (("source",w.source),("destination",w.destination)):
            if self.exact(path,aliases):
                self.add(name+"_file_key_seen")
                if len(self.key_roles[name])<16:self.key_roles[name].add(key)

    def thread(self,op,tid,child_live):
        if op==1:
            self.add("thread_start_for_child")
            if not child_live:self.add("thread_start_before_child_active")
            if len(self.thread_seen)<64:self.thread_seen.add(tid)
        elif op==2:self.add("thread_end_for_child")

    def actor(self,actor,seen,header_child):
        if seen:self.add("file_actor_matches_child")
        else:
            self.add("file_actor_unknown")
            if actor in self.thread_seen:self.add("file_actor_child_thread_seen_without_window")
            if header_child:self.add("file_actor_unknown_header_child")

    def open(self,text,w,seen):
        if not text:return
        for name,aliases in (("source",w.source),("destination",w.destination)):
            if self.exact(text,aliases):
                self.add("file_"+name+"_open_claim")
                if seen:self.add("file_"+name+"_open_child_thread")

    def complete(self,op,status):
        self.add("file_completion_matched")
        if status:self.add("file_completion_non_success")
        elif op==68:self.add("file_writer_matched_success")
        elif op==71:self.add("file_rename_matched_success")

    def registry(self,op,pid_matches,tid_matches,handle_match,exact_key,path_matches,status):
        if status==0 and op in REG_KEY_OPS and exact_key:self.add("registry_scope_key_seen")
        if op==14 and status==0:
            self.add("registry_successful_setvalue_seen_while_fixture_live")
            if pid_matches:self.add("registry_setvalue_success_child_header")
            if tid_matches:self.add("registry_setvalue_child_thread")
            if tid_matches and (exact_key or handle_match and path_matches):
                self.add("registry_setvalue_child_thread_hive_or_handle_match")

    def finish(self,e):
        out={k:int(self.count[k]) for k in sorted(NAMES_FIELDS)}
        out["source_destination_common_key_diagnostic"]=int(bool(self.key_roles["source"]&self.key_roles["destination"]))
        out["file_pending_left"]=len(e.pending)
        out["unresolved_semantic_counters"]=e.unresolved
        tags={64:"create",67:"read",68:"write",71:"rename"}
        for event in e.pending.values():
            key=tags.get(event[0])
            if key:out["file_pending_"+key]+=1
        return out
