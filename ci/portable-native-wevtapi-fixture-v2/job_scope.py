"""Synthetic Windows Job orchestrator; no product invocations or remote triggers."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import time

from bounded_job_state import (
    Counters, Refused, WindowsJobQuery, drain, need, uint, witness_before_unlock,
)

SEQUENCE = {
    "--fixture-child": ("job-gate", "actor-start.gate", "actor-pid.json", "actor-ready.gate"),
    "--wevtapi-worker": ("decode-gate", None, None, None),
}
NONCE = re.compile(r"[a-f0-9]{32}\Z")


def ownership_token(role: str, nonce: str) -> bytes:
    need(role in {"actor-ready", "actor-start"} and type(nonce) is str and NONCE.fullmatch(nonce),
         "JOB_ROLE_NONCE_UNPROVED")
    return (role + ":" + nonce).encode("ascii")


@dataclass(frozen=True, repr=False)
class OwnedExit:
    pid: int
    actor: int | None
    reconciled_total: int


def exclusive(path, data):
    with path.open("xb") as f:
        f.write(data)


def ready(path, expected, normal_path):
    try:
        meta = normal_path(path)
    except FileNotFoundError:
        return False
    # A private exclusive file is briefly visible before the write closes.
    # A partial exact prefix waits; unrelated tokens refuse immediately.
    need(meta.st_size <= len(expected), "JOB_ROLE_READY_IDENTITY")
    with path.open("rb") as f:
        raw = f.read(len(expected)+1)
    need(expected.startswith(raw), "JOB_ROLE_READY_IDENTITY")
    return raw == expected


def claimed_actor(row, nonce, wrapper):
    need(type(row) is dict and set(row) == {"nonce","wrapper","actor"} and row["nonce"] == nonce
         and type(row["wrapper"]) is int and row["wrapper"] == wrapper
         and uint(row["actor"]) and row["actor"] > 1 and row["actor"] != wrapper,
         "JOB_ROLE_CLAIM_UNPROVED")
    return row["actor"]


def admitted_launch(*, mode, nonce, root, limit, spawn, job_factory, gate_bytes, normal_path,
                    read_json, close_child, child_error, sample=lambda:None, out_name=None,
                    query_factory=WindowsJobQuery, now=time.monotonic, pause=time.sleep):
    """Bind exact local roles before payload executes, then require a clean drain.

    One existing deadline from before process creation. The reader needs no
    nested launch: the one admitted process is the native reader itself.
    Only this caller controls its anonymous non-inheritable Job and gates.
    """
    need(mode in SEQUENCE and type(nonce) is str and NONCE.fullmatch(nonce) and
         type(limit) is int and 0 < limit <= 30, "JOB_LAUNCH_INPUT_UNPROVED")
    gate, payload_gate, claim, announce = SEQUENCE[mode]
    paired = payload_gate is not None
    need(out_name == (None if paired else "reader-result.json"), "JOB_OUTPUT_SCOPE_UNPROVED")
    paths = [root/name for name in (gate,payload_gate,claim,announce,out_name) if name]
    need(all(not (p.exists() or p.is_symlink()) for p in paths), "JOB_GATE_OR_OUTPUT_PREEXISTS")
    child = None
    awaiting_work = True
    released = False
    end = now()+limit
    count = 2 if paired else 1

    def bounds():
        sample()
        if out_name:
            p = root/out_name
            try:
                need(normal_path(p).st_size <= 4096, "READER_OUTPUT_CAP")
            except FileNotFoundError:
                pass

    def live():
        rc=child.poll()
        if rc is not None:
            if rc!=0:child_error(rc)
            raise Refused("JOB_ROLE_EXITED_BEFORE_WORK")

    try:
        with job_factory() as job:
            child = spawn(mode, nonce, root)
            job.place(child)  # IsProcessInJob on the exact Popen handle.
            query = query_factory(job)
            live()
            witness_before_unlock(query, child.pid)
            need(now()<end, "JOB_ADMISSION_DEADLINE")
            exclusive(root/gate, gate_bytes)
            pid = child.pid
            actor = None
            if paired:
                claim_seen = False
                while now()<end:
                    bounds()
                    live()
                    a = query.snapshot()
                    need(a.limited==0, "JOB_PROCESS_LIMIT_TERMINATION")
                    need(a.total<=count, "JOB_UNEXPECTED_ADDITIONAL_PROCESS")
                    if ready(root/announce,ownership_token("actor-ready",nonce),normal_path):
                        claim_seen = True
                        break
                    pause(.02)
                need(claim_seen, "JOB_ROLE_CLAIM_DEADLINE")
                try:
                    actor = claimed_actor(read_json(root/claim,512), nonce, pid)
                except (OSError, ValueError, TypeError, KeyError) as e:
                    if isinstance(e,Refused):
                        raise
                    raise Refused("JOB_ROLE_CLAIM_UNPROVED") from None
                # Both children are still live and parked in the exact pinned
                # source. No workload ran between the two accounting samples.
                live()
                witness_before_unlock(query, pid, actor)
                need(now()<end, "JOB_ADMISSION_DEADLINE")
                exclusive(root/payload_gate,ownership_token("actor-start",nonce))
            awaiting_work = False
            while child.poll() is None and now()<end:
                bounds()
                a = query.snapshot()
                need(a.limited==0, "JOB_PROCESS_LIMIT_TERMINATION")
                need(a.total<=count, "JOB_UNEXPECTED_ADDITIONAL_PROCESS")
                pause(.025)
            code = child.poll()
            need(code is not None, "OWNED_CHILD_DEADLINE")
            if code != 0:
                child_error(code)
                raise Refused("JOB_CHILD_ERROR_HANDLER_RETURNED")
            bounds()
            try:
                close_child(child)
            except (OSError, ValueError, AttributeError, TypeError):
                raise Refused("JOB_HANDLE_RELEASE_UNPROVED") from None
            released = True
            done = drain(query, end, expected=count, now=now, pause=pause, sample=bounds)
            need(done["total"]==count, "JOB_DRAIN_RESULT_MISMATCH")
        return OwnedExit(pid, actor, count)
    finally:
        # The Job is already closed here. If assignment failed, only the
        # exact harmless owned gate waiter could be outside it; never kill by PID.
        if child is not None and not released:
            try:
                if child.poll() is None:
                    if awaiting_work:
                        child.terminate()
                    child.wait(timeout=2)
                close_child(child)
            except (OSError, ValueError, subprocess.SubprocessError):
                raise Refused("JOB_CHILD_CLEANUP_UNPROVED") from None
