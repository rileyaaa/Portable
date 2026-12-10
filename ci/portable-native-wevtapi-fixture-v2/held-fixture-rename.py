"""Controlled Windows fixture; uses one open handle across write/rename/read."""
from __future__ import annotations
from contextlib import contextmanager
import ctypes as C
import json, ntpath, os, re, struct, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from registry_witness import RegistryWitness

P=C.c_void_p
U=C.c_uint32
BOOL=C.c_int
INVALID=C.c_void_p(-1).value
RENAME_INFO=3
FILE_ID_INFO=18
TEXT=b"portable-held-fixture-20261209\n"

def rename_record(path):
    drive,rest=ntpath.splitdrive(path)
    if re.fullmatch(r"[A-Za-z]:",drive) is None or not rest.startswith("\\") or "\0" in path or ntpath.normpath(path)!=path:
        raise ValueError("unsafe_rename_destination")
    name=path.encode("utf-16-le")
    if not 0<len(name)<=2048 or len(name)%2:raise ValueError("rename_record_cap")
    # x64 FILE_RENAME_INFO: DWORD flags, HANDLE at 8, DWORD
    # FileNameLength at 16, variable UTF-16 content at offset 20.
    return struct.pack("<I4xQI",0,0,len(name))+name+b"\x00\x00"

class Windows:
    def __init__(self):
        if os.name!="nt" or C.sizeof(P)!=8:raise ValueError("native_windows_x64_required")
        k=C.WinDLL("kernel32.dll",use_last_error=True,winmode=0x800)
        def f(n,a,r):
            x=getattr(k,n);x.argtypes=a;x.restype=r;return x
        self.open_native=f("CreateFileW",[C.c_wchar_p,U,U,P,U,U,P],P)
        self.close=f("CloseHandle",[P],BOOL)
        self.write=f("WriteFile",[P,P,U,C.POINTER(U),P],BOOL)
        self.read=f("ReadFile",[P,P,U,C.POINTER(U),P],BOOL)
        self.flush=f("FlushFileBuffers",[P],BOOL)
        self.seek=f("SetFilePointerEx",[P,C.c_int64,C.POINTER(C.c_int64),U],BOOL)
        self.set=f("SetFileInformationByHandle",[P,C.c_int,P,U],BOOL)
        self.identity=f("GetFileInformationByHandleEx",[P,C.c_int,P,U],BOOL)
        self.final=f("GetFinalPathNameByHandleW",[P,C.c_wchar_p,U,U],U)

    @contextmanager
    def handle(self,path,create):
        rights=0x80000000|(0x40000000|0x10000 if create else 0)
        h=self.open_native(str(path),rights,7,None,1 if create else 3,0x00200080,None)
        if not h or h==INVALID:raise ValueError("synthetic_handle_open")
        try:yield h
        finally:
            if not self.close(h):raise ValueError("synthetic_handle_close")

    def file_id(self,h):
        out=C.create_string_buffer(24)
        if not self.identity(h,FILE_ID_INFO,out,24):raise ValueError("file_identity_unavailable")
        volume=struct.unpack_from("<Q",out.raw)[0]
        value=out.raw[8:]
        if not volume or not any(value):raise ValueError("file_identity_unavailable")
        return volume,value.hex()

    def verify_name(self,h,expected):
        out=C.create_unicode_buffer(2048)
        n=self.final(h,out,len(out),0)
        x=out.value
        if not 0<n<len(out) or not x.startswith("\\\\?\\") or x[4:].casefold()!=str(expected).casefold():
            raise ValueError("file_name_not_exact")
        return self.native_alias(h)

    def native_alias(self,h):
        out=C.create_unicode_buffer(2048)
        n=self.final(h,out,len(out),2)  # VOLUME_NAME_NT
        if not 0<n<len(out) or not out.value.casefold().startswith("\\device\\"):
            raise ValueError("native_file_name_unproved")
        return out.value

    def write_once(self,h):
        b=C.create_string_buffer(TEXT);n=U()
        if not self.write(h,b,len(TEXT),C.byref(n),None) or n.value!=len(TEXT) or not self.flush(h):
            raise ValueError("write_fixture_bytes")

    def read_once(self,h):
        b=C.create_string_buffer(len(TEXT)+3);n=U()
        if not self.seek(h,0,None,0) or not self.read(h,b,len(b),C.byref(n),None) or b.raw[:n.value]!=TEXT:
            raise ValueError("read_fixture_bytes")

    def move_without_replacing(self,h,path):
        b=rename_record(str(path));arg=C.create_string_buffer(b)
        if not self.set(h,RENAME_INFO,arg,len(b)):
            raise ValueError("held_handle_rename_failed")

def run(root,nonce):
    win=Windows()
    inner=root/"inside";outer=root/"outside-decoy";inner.mkdir();outer.mkdir()
    start=inner/"held-source.fixture";moved=outer/"held-moved-測試.fixture";extra=outer/"independent-outside.fixture"
    with win.handle(start,True) as handle:
        win.write_once(handle)
        start_nt=win.verify_name(handle,start)
        before=win.file_id(handle)
        if moved.exists() or moved.is_symlink():raise ValueError("unexpected_existing_destination")
        win.move_without_replacing(handle,moved)
        moved_nt=win.verify_name(handle,moved)
        if win.file_id(handle)!=before:raise ValueError("identity_changed_in_held_handle")
        win.read_once(handle)
        with win.handle(moved,False) as other:
            if win.verify_name(other,moved).casefold()!=moved_nt.casefold():raise ValueError("wrong_reopened_name")
            reopened = win.file_id(other)
            if reopened!=before:raise ValueError("wrong_reopened_identity")
            win.read_once(other)
        if start.exists() or start.is_symlink():raise ValueError("source_not_renamed")
        with win.handle(extra,True) as separate:
            win.write_once(separate)
            extra_nt=win.verify_name(separate,extra)
            ident=win.file_id(separate)
            if ident==before or ident[0]!=before[0]:raise ValueError("outside_must_be_distinct_same_volume")
    import winsound
    module=Path(winsound.__file__)
    if module!=Path(sys.base_prefix)/"DLLs"/"winsound.pyd":
        raise ValueError("known_image_unavailable")
    from fixture_scope import normal_path, put_json
    normal_path(module)
    with win.handle(module,False) as mh:
        mod_nt=win.verify_name(mh,module)
    key="PortableTypedETW-"+nonce
    reg=RegistryWitness()
    reg.registry(key)
    if not reg.registry_absent(key):raise ValueError("registry_cleanup")
    put_json(root/"held-proof.json", {
         "pid":os.getpid(),"nonce":nonce,
         "source_nt":start_nt,"destination_nt":moved_nt,"outside_nt":extra_nt,
         "image_nt":mod_nt,"source_id":list(before),"reopened_id":list(reopened),
         "outside_id":list(ident),"sid":reg.sid(),"registry_disposition":"created_deleted",
         "same_open_handle_before_after":True,"readback_verified":True})

if __name__=="__main__":
    try:
        from fixture_scope import stage_path, own_env, wait_gate, normal_path, jobs
        e=own_env()
        root=stage_path(e,sys.argv[1] if len(sys.argv)==2 else "")
        if root!=Path.cwd().absolute():raise ValueError("wrong_fixture_cwd")
        normal_path(root,directory=True)
        wait_gate(root/"actor-start.gate",exact=jobs.ownership_token("actor-start",sys.argv[1]))
        if not {p.name for p in root.iterdir()}<={"job-gate","actor-ready.gate","actor-start.gate","fixture.etl","actor-pid.json"}:
            raise ValueError("unexpected_fixture_scope")
        run(root,sys.argv[1])
    except Exception as failure:
        import bounded_receipts as receipts
        raise SystemExit(receipts.actor_exit(failure)) from None
