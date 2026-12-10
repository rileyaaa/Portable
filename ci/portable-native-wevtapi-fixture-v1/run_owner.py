"""Unarmed independent run ownership and cleanup; no workflow, remote I/O or CLI."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes as C
from dataclasses import dataclass
from hashlib import sha256
import json
import ntpath
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys

import bounded_receipts as report
from native_boundary import Windows, Standard, FileID, P, require_final_name

REPO = "rileyaaa/Portable"
REPO_ID = "1426337408"
WORKFLOW = "rileyaaa/Portable/.github/workflows/portable-etw-calibration-pilot.yml@refs/heads/main"
MARKER = b"portable-wevtapi-owned-fixture-only-v1\n"
GOOD = {
    "GITHUB_EVENT_NAME": "push", "GITHUB_REPOSITORY": REPO, "GITHUB_REPOSITORY_ID": REPO_ID,
    "GITHUB_REF": "refs/heads/main", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_ACTIONS": "true",
    "RUNNER_ENVIRONMENT": "github-hosted", "RUNNER_OS": "Windows", "RUNNER_ARCH": "X64",
    "GITHUB_WORKFLOW_REF": WORKFLOW, "GITHUB_JOB": "fixture",
}
PASS_KEYS = {"SYSTEMROOT","RUNNER_TEMP","GITHUB_RUN_ID","GITHUB_ACTIONS","RUNNER_ENVIRONMENT","GITHUB_REPOSITORY_ID"}
EVENT_KEYS = {"GITHUB_SHA","GITHUB_WORKFLOW_SHA","GITHUB_RUN_ID", "GITHUB_EVENT_PATH"}
RUN = re.compile(r"[1-9][0-9]{0,19}\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
SHA256 = re.compile(r"[a-f0-9]{64}\Z")
NONCE = re.compile(r"[a-f0-9]{32}\Z")
OWNER_CODES = {
    "EVENT_IDENTITY", "EVENT_FRAME", "SOURCE_PATH", "SOURCE_CHANGED", "SOURCE_CLEANUP",
    "MARKER_IDENTITY", "CLEANUP_PATH", "DIRECTORY_IDENTITY", "DIRECTORY_OPEN",
    "DIRECTORY_CLOSE", "DIRECTORY_DISPOSITION", "PREFLIGHT_COLLISION", "RUNNER_ABI",
    "LEASE_MISMATCH", "TRACE_TIMEOUT", "TRACE_INVALID", "TRACE_SESSION_REMAINS",
    "TRACE_REGISTRY_REMAINS", "TRACE_SIDE_EFFECT_UNKNOWN", "TRACE_NOT_CLEAN",
    "TRACE_CONTROLLER_REFUSED", "OWNER_OS_REFUSAL",
}


class Failure(RuntimeError):
    def __init__(self, name):
        if name not in OWNER_CODES:
            raise AssertionError("OWNER_CODE_NOT_APPROVED")
        self.code = name
        super().__init__(name)


def require(value, code):
    if not value:
        raise Failure(code)


def unique(pairs):
    d = {}
    for k, v in pairs:
        require(k not in d, "EVENT_FRAME")
        d[k] = v
    return d


def canonical_env(outer):
    e = {}
    wanted = set(GOOD) | PASS_KEYS | EVENT_KEYS
    for k, v in outer.items():
        if not isinstance(k, str) or not k.isascii() or k.upper() not in wanted:
            continue
        k = k.upper()
        require(k not in e and isinstance(v, str) and 0 < len(v) <= 2048
                and all(ord(c) >= 32 for c in v), "EVENT_IDENTITY")
        e[k] = v
    require(set(e)==wanted and all(e[k]==v for k,v in GOOD.items()), "EVENT_IDENTITY")
    require(RUN.fullmatch(e["GITHUB_RUN_ID"]) and SHA.fullmatch(e["GITHUB_SHA"]) and
            e["GITHUB_WORKFLOW_SHA"]==e["GITHUB_SHA"], "EVENT_IDENTITY")
    return e


def read_event_payload(owned):
    p=Path(owned["GITHUB_EVENT_PATH"])
    root=Path(owned["RUNNER_TEMP"])
    require(root.is_absolute() and p.is_absolute(),"EVENT_FRAME")
    try:
        rel=p.relative_to(root)
    except ValueError:
        raise Failure("EVENT_FRAME") from None
    require(1 < len(rel.parts) <= 4 and rel.name=="event.json" and
            not any(x in (".","..") for x in rel.parts),"EVENT_FRAME")
    ordinary_parents(p)
    try:
        q=p.lstat()
        require(stat.S_ISREG(q.st_mode) and q.st_nlink==1 and
                not getattr(q,"st_file_attributes",0)&0x400 and 0<q.st_size<=2**20,
                "EVENT_FRAME")
        with p.open("rb") as f:
            raw=f.read(2**20+1)
        after=p.lstat()
    except OSError:
        raise Failure("EVENT_FRAME") from None
    require(len(raw)==q.st_size==after.st_size and q.st_mtime_ns==after.st_mtime_ns
            and q.st_ino==after.st_ino and q.st_dev==after.st_dev and after.st_nlink==1 and
            stat.S_ISREG(after.st_mode) and not getattr(after,"st_file_attributes",0)&0x400,"EVENT_FRAME")
    return raw


def selected_event(e, payload, marker):
    require(marker == MARKER, "MARKER_IDENTITY")
    require(isinstance(payload, bytes) and 0 < len(payload) <= 1024*1024, "EVENT_FRAME")
    try:
        v = json.loads(payload, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Failure("EVENT_FRAME") from None
    require(type(v) is dict and type(v.get("repository")) is dict
            and type(v.get("head_commit")) is dict, "EVENT_IDENTITY")
    repo, head = v["repository"], v["head_commit"]
    require(v.get("ref")==GOOD["GITHUB_REF"] and v.get("after")==e["GITHUB_SHA"]
            and head.get("id")==e["GITHUB_SHA"] and repo.get("full_name")==REPO
            and type(repo.get("id")) is int and str(repo["id"])==REPO_ID
            and v.get("forced") is False and v.get("deleted") is False
            and v.get("created") is False, "EVENT_IDENTITY")
    # GitHub Actions' push event intentionally omits commit path lists.
    # The exact authenticated marker bytes are verified separately at e.after.


def new_nonce(e, draw=secrets.token_bytes):
    n = draw(32)
    require(type(n) is bytes and len(n)==32 and any(n), "EVENT_IDENTITY")
    ctx = "\0".join((REPO_ID, e["GITHUB_RUN_ID"], e["GITHUB_SHA"], e["GITHUB_RUN_ATTEMPT"], WORKFLOW))
    return sha256(b"portable-wevtapi-owned-v1\0"+ctx.encode("ascii")+b"\0"+n).hexdigest()[:32]


def expected_paths(tmp, run, nonce):
    require(tmp.is_absolute() and RUN.fullmatch(run) is not None and NONCE.fullmatch(nonce) is not None,
            "SOURCE_PATH")
    return tmp/f"portable-tracerpt-source-{run}", tmp/f"portable-tracerpt-fixture-{run}-{nonce}"


def ordinary_parents(path):
    require(path.is_absolute(), "CLEANUP_PATH")
    for p in reversed(path.parents):
        try:
            m=p.lstat()
        except OSError:
            raise Failure("CLEANUP_PATH") from None
        require(stat.S_ISDIR(m.st_mode) and not stat.S_ISLNK(m.st_mode) and
                not getattr(m,"st_file_attributes",0)&0x400, "CLEANUP_PATH")


def absent(path):
    ordinary_parents(path)
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        raise Failure("CLEANUP_PATH") from None
    # A dangling link counts as present; never infer absence from .exists().
    return False


@dataclass(frozen=True)
class DirectoryState:
    volume: int
    token: str
    delete_pending: bool
    @property
    def lease(self):
        return f"{self.volume:016x}:{self.token}"


class WindowsDirectory:
    def __init__(self, path):
        self.win, self.path, self.h = Windows(), path, None
    def __enter__(self):
        ordinary_parents(self.path)
        w=self.win
        attrs=w.GetFileAttributesW(str(self.path))
        require(attrs!=0xffffffff and attrs&0x10 and not attrs&0x400,"DIRECTORY_IDENTITY")
        # Read attributes; share delete so same directory can be removed in
        # worker while the broker still observes its kernel disposition.
        self.h=w.CreateFileW(str(self.path),0x80,0x7,None,3,0x02200000,None)
        require(self.h not in (None,P(-1).value),"DIRECTORY_OPEN")
        try:
            out=C.create_unicode_buffer(2048)
            require(0<w.GetFinalPathNameByHandleW(self.h,out,len(out),0)<len(out),"DIRECTORY_IDENTITY")
            require_final_name(out.value,str(self.path))
            return self
        except BaseException:
            self.__exit__(None,None,None)
            raise
    def state(self):
        a,f=Standard(),FileID()
        w,h=self.win,self.h
        require(h and w.GetFileInformationByHandleEx(h,1,C.byref(a),C.sizeof(a))
                and a.directory and bool(a.delete_pending or a.links>=1)
                and w.GetFileInformationByHandleEx(h,18,C.byref(f),C.sizeof(f))
                and f.volume and any(f.id),"DIRECTORY_DISPOSITION")
        return DirectoryState(f.volume, bytes(f.id).hex(), bool(a.delete_pending))
    def deletion_pending(self):
        # The retained handle still names the exact object observed before
        # launch. Do not ask Windows to normalize the now-deleted filename
        # or query a new path/ID after RemoveDirectory marks disposition.
        a=Standard()
        require(self.h and self.win.GetFileInformationByHandleEx(
                self.h,1,C.byref(a),C.sizeof(a)) and a.directory, "DIRECTORY_DISPOSITION")
        return bool(a.delete_pending)
    def __exit__(self,*args):
        if self.h:
            old,self.h=self.h,None
            require(self.win.CloseHandle(old),"DIRECTORY_CLOSE")


def lease_check(root, wanted, factory=WindowsDirectory):
    require(type(wanted) is str and re.fullmatch(r"[a-f0-9]{16}:[a-f0-9]{32}",wanted),"LEASE_MISMATCH")
    with factory(root) as live:
        s=live.state()
        require(not s.delete_pending and s.lease==wanted and not list(root.iterdir()),"LEASE_MISMATCH")


def verify_owned_sources(source, manifest, seal):
    ordinary_parents(source / "check-child")
    require(SHA256.fullmatch(seal) is not None and type(manifest) is dict and 0<len(manifest)<=32,
            "SOURCE_CHANGED")
    require(set(p.name for p in source.iterdir())==set(manifest),"SOURCE_CHANGED")
    require(manifest.get("SOURCE-SHA256.json")==seal,"SOURCE_CHANGED")
    def verify(p,pin):
        st=p.lstat()
        require(type(pin) is str and SHA256.fullmatch(pin) is not None and
                stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
                not getattr(st,"st_file_attributes",0)&0x400 and 0<st.st_size<=65536,
                "SOURCE_CHANGED")
        raw=p.read_bytes()
        require(sha256(raw).hexdigest()==pin,"SOURCE_CHANGED")
        return raw
    for name,pin in manifest.items():
        require(isinstance(name,str) and re.fullmatch(r"[a-zA-Z0-9_.-]{2,80}", name) is not None
                and name not in (".",".."),"SOURCE_CHANGED")
        verify(source/name,pin)
    try:
        pinned=json.loads(verify(source/"SOURCE-SHA256.json",seal),object_pairs_hook=unique)
    except (TypeError, ValueError, RecursionError):
        raise Failure("SOURCE_CHANGED") from None
    require(type(pinned) is dict and pinned == {k:v for k,v in manifest.items() if
            k!="SOURCE-SHA256.json"}, "SOURCE_CHANGED")


def remove_owned_sources(source, manifest, seal, lease, factory=WindowsDirectory):
    with factory(source) as current:
        observed=current.state()
        require(not observed.delete_pending and observed.lease==lease,"SOURCE_CLEANUP")
        verify_owned_sources(source,manifest,seal)
        for name in sorted(manifest):
            (source/name).unlink()
        source.rmdir()
        require(current.deletion_pending(),"SOURCE_CLEANUP")
    require(absent(source),"SOURCE_CLEANUP")


def observe_system(nonce, etl):
    # Actual native queries in the broker process, not the controller's stdout.
    # Query only; this never starts/controls/stops a foreign trace or removes a key.
    from fixture_scope import Owner, RegistryWitness, N
    c=Owner(N.Native(),etl)
    registry=RegistryWitness()
    try:
        c.absence()
    except (OSError,ValueError):
        raise Failure("TRACE_SESSION_REMAINS") from None
    try:
        empty=registry.registry_absent("PortableTypedETW-"+nonce)
    except (OSError,ValueError):
        raise Failure("TRACE_SIDE_EFFECT_UNKNOWN") from None
    require(empty, "TRACE_REGISTRY_REMAINS")


def final_outcome(rows, ret, failures, *, proof):
    """Only the caller publishes this closed verdict, after independent cleanup."""
    require(type(failures) is list and all(x in OWNER_CODES for x in failures)
            and set(proof)=={"fixture_disposed","fixture_absent","native_objects_absent","source_disposed"}
            and all(type(x) is bool for x in proof.values()), "TRACE_INVALID")
    final_ok=(ret==0 and not failures and all(proof.values()) and bool(rows)
              and rows[-1].get("stage")=="complete" and rows[-1].get("accepted") is True)
    return {
        "accepted":final_ok,
        "product":"NOT_RUN",
        "outer_checks":dict(proof),
        # Do not forward a controller-only success even if owner checks fail.
        "stages":tuple(v for v in rows if v.get("stage")!="complete"),
        "failures":tuple(dict.fromkeys(failures or ([] if final_ok else ["TRACE_CONTROLLER_REFUSED"]))),
    }


def native_runner_abi():
    return os.name=="nt" and sys.implementation.name=="cpython" and C.sizeof(P)==8


def run_windows(outer, verified_source, marker, manifest, seal):
    # Caller is the exact hosted bootstrap. It already fetched fixed marker
    # and source by immutable event SHA, and independently proved the Python
    # executable is the stock hosted tool-cache x64 interpreter.
    require(native_runner_abi(), "RUNNER_ABI")
    e=canonical_env(outer)
    selected_event(e,read_event_payload(e),marker)
    nonce=new_nonce(e)
    source,fixture=expected_paths(Path(e["RUNNER_TEMP"]),e["GITHUB_RUN_ID"],nonce)
    require(source==verified_source,"SOURCE_PATH")
    verify_owned_sources(source,manifest,seal)
    with WindowsDirectory(source) as cap:
        s=cap.state()
        require(not s.delete_pending,"DIRECTORY_IDENTITY")
        lease=s.lease
    allow=json.loads((source/"DIAGNOSTIC-MAP.json").read_bytes(),object_pairs_hook=unique)

    rows, ret, failures = [], None, []
    proof = dict(fixture_disposed=False,fixture_absent=False,native_objects_absent=False,source_disposed=False)
    try:
        require(absent(fixture),"PREFLIGHT_COLLISION")
        observe_system(nonce,fixture/"fixture.etl")
        fixture.mkdir(exist_ok=False)
        with WindowsDirectory(fixture) as owned:
            init=owned.state()
            require(not init.delete_pending,"DIRECTORY_IDENTITY")
            child={k:e[k] for k in PASS_KEYS}
            child.update(PATH=ntpath.join(e["SYSTEMROOT"],"System32"),TP_OWNER_SOURCE_SHA256=seal,
                         TP_OWNED_NONCE=nonce,TP_OWNED_DIR_ID=init.lease)
            try:
                p=subprocess.run([sys.executable,"-I","-B",str(source/"tracerpt_pilot.py"),"--run"],
                                 env=child,cwd=source,stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                 timeout=100,check=False,creationflags=0x08000000)
                ret=p.returncode
                try:
                    rows=report.consume_report(p.stdout,ret,allow,sandbox_opened=True)
                except (ValueError,TypeError):
                    failures.append("TRACE_INVALID")
            except subprocess.TimeoutExpired:
                failures.append("TRACE_TIMEOUT")
            except OSError:
                failures.append("OWNER_OS_REFUSAL")
            # Preserve independently validated step evidence even when host
            # cleanup is refused. None of these checks ever promotes it.
            try:
                observe_system(nonce,fixture/"fixture.etl")
                proof["native_objects_absent"]=True
            except Failure as err:
                failures.append(err.code)
            proof["fixture_disposed"]=owned.deletion_pending()
            if not proof["fixture_disposed"]:
                failures.append("TRACE_NOT_CLEAN")
        proof["fixture_absent"]=absent(fixture)
        if not proof["fixture_absent"]:
            failures.append("TRACE_NOT_CLEAN")
    except Failure as err:
        failures.append(err.code)
    except (OSError, ValueError):
        failures.append("OWNER_OS_REFUSAL")
    finally:
        try:
            remove_owned_sources(source,manifest,seal,lease)
            proof["source_disposed"]=True
        except (OSError, Failure):
            failures.append("SOURCE_CLEANUP")
    return final_outcome(rows,ret,failures,proof=proof)


# No command-line entrypoint and no call to run_windows in this source tree.
