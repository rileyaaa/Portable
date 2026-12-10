"""Exactly one immutable actor or reader; private synthetic-only launch gate."""
from dataclasses import dataclass
import re
import subprocess
import time

from bounded_job_state import Refused, WindowsJobQuery, drain, need, witness_before_unlock
from process_anchor import ProcessLife

SCOPES = {"--fixture-actor":("job-gate",None), "--wevtapi-worker":("decode-gate","reader-result.json")}

@dataclass(frozen=True, repr=False)
class OwnedExit:
    pid:int
    life:ProcessLife|None
    reconciled_total:int

def launch(*, mode, nonce, root, limit, spawn, job_factory, scoped_bytes, normal_path,
           close_child, child_error, sample=lambda:None, out_name=None, anchor=None,
           query_factory=WindowsJobQuery, now=time.monotonic, pause=time.sleep):
    need(mode in SCOPES and type(nonce) is str and re.fullmatch(r"[a-f0-9]{32}",nonce)
         and type(limit) is int and 0<limit<=30,"JOB_DIRECT_INPUT")
    gate,expected_out=SCOPES[mode]
    need(out_name==expected_out and (anchor is not None)==(mode=="--fixture-actor"),"JOB_DIRECT_ROLE_SCOPE")
    names={gate} | ({out_name} if out_name else set())
    need(all(not ((root/x).exists() or (root/x).is_symlink()) for x in names),"JOB_GATE_OR_OUTPUT_PREEXISTS")
    child=None;admitted=False;released=False
    end=now()+limit
    def checkpoint():
        sample()
        if out_name:
            try:need(normal_path(root/out_name).st_size<=4096,"READER_OUTPUT_CAP")
            except FileNotFoundError:pass
    try:
        with job_factory() as job:
            if anchor is not None:anchor.before_spawn()
            child=spawn(mode,nonce,root)
            job.place(child)
            query=query_factory(job)
            rc=child.poll()
            if rc is not None:
                if rc!=0:child_error(rc)
                raise Refused("JOB_ROLE_EXITED_BEFORE_WORK")
            witness_before_unlock(query,child.pid)
            if anchor is not None:anchor.before_payload(child)
            need(now()<end,"JOB_ADMISSION_DEADLINE")
            with (root/gate).open("xb") as h:h.write(scoped_bytes)
            admitted=True
            while child.poll() is None and now()<end:
                checkpoint()
                s=query.snapshot()
                need(s.limited==0,"JOB_PROCESS_LIMIT_TERMINATION")
                need(s.total==1,"JOB_UNEXPECTED_ADDITIONAL_PROCESS")
                pause(.025)
            rc=child.poll()
            need(rc is not None,"OWNED_CHILD_DEADLINE")
            if rc!=0:
                child_error(rc)
                raise Refused("JOB_CHILD_ERROR_HANDLER_RETURNED")
            checkpoint()
            life=anchor.after_exit(child) if anchor is not None else None
            close_child(child)
            released=True
            receipt=drain(query,end,expected=1,now=now,pause=pause,sample=checkpoint)
            need(receipt["total"]==1,"JOB_DRAIN_RESULT_MISMATCH")
        return OwnedExit(child.pid,life,receipt["total"])
    finally:
        if child is not None and not released:
            try:
                if child.poll() is None:
                    if not admitted:child.terminate()
                    child.wait(timeout=2)
                close_child(child)
            except (OSError,ValueError,subprocess.SubprocessError):
                raise Refused("JOB_CHILD_CLEANUP_UNPROVED") from None
