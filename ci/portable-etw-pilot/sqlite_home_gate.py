"""Local-only helper: prove SQLite fixture state, not real user DB or live Windows."""
from pathlib import Path
from contextlib import closing
import hashlib
import re
import stat
import shutil
import sqlite3
from uuid import UUID

STATE=re.compile(r"state(?:_[0-9]{1,6})?\.sqlite\Z",re.ASCII)
AUX=re.compile(r"(?:state|logs)(?:_[0-9]{1,6})?\.sqlite(?:-(?:wal|shm|journal))?\Z",re.ASCII)
HARD=32*1024*1024


def directory(path,*,may_be_missing=False):
    for q in (*reversed(path.parents),path):
        try:t=q.lstat()
        except FileNotFoundError:
            if q==path and may_be_missing:return False
            raise
        if not stat.S_ISDIR(t.st_mode) or stat.S_ISLNK(t.st_mode) or getattr(t,"st_file_attributes",0)&0x400:
            raise ValueError("unsafe_fixture_directory")
    return True


def regular(path,*,may_be_missing=False):
    try:t=path.lstat()
    except FileNotFoundError:
        if may_be_missing:return False
        raise
    if not stat.S_ISREG(t.st_mode) or stat.S_ISLNK(t.st_mode) or t.st_nlink!=1 or t.st_size>HARD or getattr(t,"st_file_attributes",0)&0x400:
        raise ValueError("unsafe_or_large_fixture_file")
    return True


def state_files(folder):
    if not directory(folder,may_be_missing=True):return {}
    out={}
    for x in folder.iterdir():
        if not AUX.fullmatch(x.name):continue
        regular(x)
        with x.open("rb") as f:out[x.name]=hashlib.file_digest(f,"sha256").hexdigest()
    return out


def snapshot(package,decoy):
    # Test controller must create this as a unique owned empty fixture
    # before invoking the original batch, never pass a real user profile.
    if decoy.is_relative_to(package) or package.is_relative_to(decoy):
        raise ValueError("decoy_not_a_disposable_peer_directory")
    for p in (package,decoy):directory(p)
    # The test decoy must remain an entirely empty, owned directory,
    # including unexpected file names. No real host directories scanned.
    results={key:state_files(folder) for key,folder in (("sqlite",package/"sqlite"),
            ("home",package/"home"),("decoy",decoy))}
    results["decoy_empty"]=not any(decoy.iterdir())
    return results


def exact_thread_id(x):
    u=UUID(x)
    if not isinstance(x,str) or str(u)!=x:raise ValueError("not_a_canonical_fixture_uuid")
    return x


def has_thread(copied,tid):
    # On a staging copy: mode=ro allows SQLite to create its own SHM on
    # the copy if a real WAL exists. Never use immutable=1 to ignore a WAL.
    with closing(sqlite3.connect(copied.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        info=db.execute("PRAGMA quick_check(1)").fetchall()
        if info!=[("ok",)]:raise ValueError("invalid_synthetic_sqlite")
        return db.execute("SELECT 1 FROM threads WHERE id=? LIMIT 1",(tid,)).fetchone()==(1,)


def verify(package,decoy,proof_dir,before,thread_id):
    tid=exact_thread_id(thread_id)
    directory(proof_dir)
    if not proof_dir.is_relative_to(package/"tmp") or any(proof_dir.iterdir()):
        raise ValueError("staging_not_an_empty_owned_temporary_directory")
    after=snapshot(package,decoy)
    home_state=lambda x:{k:v for k,v in x["home"].items() if k.startswith("state")}
    if not (before["decoy_empty"] and after["decoy_empty"]) or home_state(after)!=home_state(before):
        raise ValueError("decoy_or_default_home_state_changed")
    changed=[n for n,h in after["sqlite"].items() if STATE.fullmatch(n) and (
             before["sqlite"].get(n)!=h or before["sqlite"].get(n+"-wal")!=after["sqlite"].get(n+"-wal"))]
    if not 1<=len(changed)<=8:raise ValueError("expected_new_or_changed_payload_database")
    matches=0
    for name in changed:
        source=package/"sqlite"/name;dest=proof_dir/name
        for suffix in ("","-wal"):
            original=source.with_name(source.name+suffix)
            if not regular(original,may_be_missing=bool(suffix)):continue
            actual=dest.with_name(dest.name+suffix)
            with original.open("rb") as a,actual.open("xb") as b:
                shutil.copyfileobj(a,b,1024*1024)
        # A rollback journal in a quiescent fixture is not complete recovery
        # evidence. Decline instead of silently choosing the file format.
        if regular(source.with_name(source.name+"-journal"),may_be_missing=True):
            raise ValueError("unresolved_restart_journal")
        matches+=has_thread(dest,tid)
    if matches!=1:raise ValueError("thread_not_in_one_expected_sqlite_database")
    return {"package_sqlite_contents":True,"known_decoy_untouched":True,
             "legacy_home_state_unchanged":True,
            "home_log_database_delta":any(k.startswith("logs") and before["home"].get(k)!=v for k,v in after["home"].items()),
            "outside_writes_proven":False}
