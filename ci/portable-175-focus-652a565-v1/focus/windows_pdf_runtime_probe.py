"""Fresh exact candidate CPython child: actual loaded DLL names/hash, test data in memory.

Use only in a separately authorized disposable Windows x64 validation host.
No install/download, no arbitrary import search paths, no AddDllDirectory
fallback or manual preload, no writes to real user paths or Windows config.
"""
from __future__ import annotations
import argparse
from collections import defaultdict
import ctypes as C
from hashlib import sha256
import json
import ntpath
import os
from pathlib import Path
import re
import runpy
import stat
import sys

EXPECT_VERSION="1.26.6"
# Exact archived bytes from manifest ce57a253...; not runner-derived hashes.
PYTHON_PIN="d718435b892db4ad5b547d12fec61be7baa7faf7a58d857ea58053be24c7a000"
BASE_PINS={
    "python3.dll":"7bb0a7df2d5cb829319dd8d122039843e2a762361bb5a61bb5d24ca34f4040b5",
    "python314.dll":"d8a06cc6ca3348925ea29e343e1c5c5895fe0bb433ff913e1cee44caf358aa6a",
    "vcruntime140.dll":"d1f4225df2cd877dbf130d5668a021dce3f94118455ff5ec952061c30afc9ce7",
    "vcruntime140_1.dll":"a7146c08f89fe5b04541ab507cdb59ff7b44534d4ba3c668a426c6450a03434e",
    "_extra.pyd":"3c7a8b61d0e7edfab9659ac89810031d3e4037e25c8a9eba33ffd9e6c78d6b06",
    "_mupdf.pyd":"155f67bda6a5e5eab7b8164f31c02a95ce0cfc65435a3e0aa181d435f330492f",
    "mupdfcpp64.dll":"b1ba5816e64d2b321b2a21f89c3a9aa39a493f97519ffbeec3b1e30708a32184",
}
MUPDF={"_extra.pyd","_mupdf.pyd","mupdfcpp64.dll"}
NAMES=frozenset(BASE_PINS)|{"msvcp140.dll"}
SIGS=re.compile(r"[a-f0-9]{64}\Z")
CODES={"NOT_WINDOWS_X64","UNSAFE_PATH","BAD_DIGEST","MODULE_API_REFUSED","MODULE_SNAPSHOT_CHANGED",
       "BASELINE_HOST_DEPENDENCY","BASELINE_IMPORT_REFUSED","BASELINE_NO_PROOF","IMPORT_ERROR",
       "UNEXPECTED_EXTENSION_PATH","RENDER_FAILED","AMBIGUOUS_RUNTIME_ORIGIN",
       "HOST_DEPENDENCY","EXPECTED_MODULE_MISSING","PROBE_REFUSED"}

class Fail(RuntimeError):
    pass

def ensure(ok,code):
    if not ok:
        if code not in CODES:raise AssertionError("INVALID_STATUS")
        raise Fail(code)

def sha(path):
    identity_source=Path(__file__).with_name("owned_identity.py")
    ensure(sha256(identity_source.read_bytes()).hexdigest()=="599d40c1faf29af8722f33075b47737c6d67ad5ca88ef0e7507907c34b6853c4", "BAD_DIGEST")
    secure_hash=runpy.run_path(str(identity_source))["hash_same_handle"]
    for p in (*reversed(path.parents),path):
        observed=p.lstat()
        ensure(not stat.S_ISLNK(observed.st_mode) and not getattr(observed,"st_file_attributes",0)&0x400,"UNSAFE_PATH")
        ensure(stat.S_ISREG(observed.st_mode) if p==path else stat.S_ISDIR(observed.st_mode),"UNSAFE_PATH")
    with path.open("rb") as f:return secure_hash(f)

def same(a,b):
    return ntpath.normcase(ntpath.normpath(str(a)))==ntpath.normcase(ntpath.normpath(str(b)))

def assess_snapshot(rows,expected):
    out={}
    for role,target in expected.items():
        got=rows.get(role,[])
        if len(got)!=1:
            out[role]="MISSING" if len(got)==0 else "MULTIPLE"
        else:
            out[role]="EXACT_PACKAGE_PATH" if same(got[0],target) else "HOST_OR_OTHER_PATH"
    return out


class CurrentProcess:
    def __init__(self):
        ensure(os.name=="nt" and C.sizeof(C.c_void_p)==8,"NOT_WINDOWS_X64")
        w=C.WinDLL("kernel32.dll",winmode=0x800,use_last_error=True)
        P,U=C.c_void_p,C.c_uint32
        self.p,self.u=P,U
        self.fn=w.K32EnumProcessModulesEx
        self.fn.argtypes=(P,C.POINTER(P),U,C.POINTER(U),U);self.fn.restype=C.c_int
        self.name=w.GetModuleFileNameW
        self.name.argtypes=(P,C.c_wchar_p,U);self.name.restype=U
        w.GetCurrentProcess.argtypes=();w.GetCurrentProcess.restype=P
        self.self=w.GetCurrentProcess()
        wow=w.IsWow64Process2
        wow.argtypes=(P,C.POINTER(C.c_ushort),C.POINTER(C.c_ushort));wow.restype=C.c_int
        process,native=C.c_ushort(),C.c_ushort()
        ensure(wow(self.self,C.byref(process),C.byref(native)) and (process.value,native.value)==(0,0x8664),
               "NOT_WINDOWS_X64")

    def once(self):
        # Current PID only; no global enumeration and no other PID handle.
        a=(self.p*1024)()
        n=self.u()
        ensure(self.fn(self.self,a,C.sizeof(a),C.byref(n),3)
               and 0<n.value<=C.sizeof(a) and n.value%C.sizeof(self.p)==0,"MODULE_API_REFUSED")
        result=defaultdict(list)
        b=C.create_unicode_buffer(32768)
        for idx in range(n.value//C.sizeof(self.p)):
            chars=self.name(a[idx],b,len(b))
            ensure(0<chars<len(b),"MODULE_API_REFUSED")
            path=b.value
            key=ntpath.basename(path).lower()
            if key in NAMES:result[key].append(path)
        return {k:sorted(v,key=ntpath.normcase) for k,v in result.items()}

    def stable(self):
        a=self.once();b=self.once()
        ensure(a==b,"MODULE_SNAPSHOT_CHANGED")
        return b

def package_expected(root):
    py=root/"tool/python"
    pm=py/"Lib/site-packages/pymupdf"
    return {x:(pm if x in MUPDF else py)/x for x in sorted(NAMES)}


def verify_member_pins(expected,pins):
    for role,pin in pins.items():
        ensure(sha(expected[role])==pin,"BAD_DIGEST")

def probe(root,baseline,python_pin,crt_pin):
    ensure(os.name=="nt" and sys.flags.isolated and sys.dont_write_bytecode,"NOT_WINDOWS_X64")
    path=Path(root)
    ensure(path.is_absolute() and same(sys.executable,path/"tool/python/python.exe"),"UNSAFE_PATH")
    ensure(python_pin==PYTHON_PIN and sha(Path(sys.executable))==PYTHON_PIN,"BAD_DIGEST")
    expected=package_expected(path)
    original=expected["msvcp140.dll"]
    pins=BASE_PINS.copy()
    if baseline:
        ensure(not os.path.lexists(original),"BAD_DIGEST")
    else:
        ensure(type(crt_pin) is str and SIGS.fullmatch(crt_pin) is not None,"BAD_DIGEST")
        pins["msvcp140.dll"]=crt_pin
    verify_member_pins(expected,pins)
    snapshot=CurrentProcess()
    try:
        import pymupdf
        pm=Path(pymupdf.__file__).parent
        ensure(same(pm,path/"tool/python/Lib/site-packages/pymupdf") and pymupdf.VersionBind==EXPECT_VERSION,
               "UNEXPECTED_EXTENSION_PATH")
    except (ImportError,OSError):
        if baseline:
            return dict(accepted=False,reason="BASELINE_IMPORT_REFUSED",loaded=assess_snapshot(snapshot.stable(),expected),
                        render=False,requires_fresh_signed_runtime=not baseline)
        raise Fail("IMPORT_ERROR") from None
    # A minimal real font extraction, no files or network; do not rely on
    # module import alone as a functional result.
    try:
        with pymupdf.open() as doc:
            page=doc.new_page()
            page.insert_text((35,45),"portable runtime check")
            payload=doc.tobytes()
        with pymupdf.open(stream=payload,filetype="pdf") as reopened:
            page=reopened[0]
            pix=page.get_pixmap(matrix=pymupdf.Matrix(.2,.2),alpha=False)
            ensure("portable runtime check" in page.get_text() and min(pix.samples)<220,
                   "RENDER_FAILED")
    except (OSError,RuntimeError,ValueError):
        raise Fail("RENDER_FAILED") from None
    loaded=assess_snapshot(snapshot.stable(),expected)
    if baseline:
        return dict(accepted=False, reason="BASELINE_HOST_DEPENDENCY" if loaded["msvcp140.dll"]=="HOST_OR_OTHER_PATH"
                    else "BASELINE_NO_PROOF",loaded=loaded,render=True,requires_fresh_signed_runtime=False)
    ensure(not any(s=="MULTIPLE" for s in loaded.values()),"AMBIGUOUS_RUNTIME_ORIGIN")
    ensure(not any(s=="HOST_OR_OTHER_PATH" for s in loaded.values()),"HOST_DEPENDENCY")
    ensure(all(loaded[k]=="EXACT_PACKAGE_PATH" for k in pins),"EXPECTED_MODULE_MISSING")
    verify_member_pins(expected,pins)
    return dict(accepted=True,reason="OBSERVED_EXACT_APP_LOCAL_LOADED_MODULE",loaded=loaded,render=True,
                requires_fresh_signed_runtime=True)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",required=True)
    p.add_argument("--python-sha",required=True)
    p.add_argument("--crt-sha")
    p.add_argument("--baseline",action="store_true")
    a=p.parse_args()
    try:v=probe(a.root,a.baseline,a.python_sha,a.crt_sha)
    except (Fail,OSError,AttributeError,TypeError,ValueError) as err:
        code=str(err) if isinstance(err,Fail) and str(err) in CODES else "PROBE_REFUSED"
        v=dict(accepted=False,reason=code,loaded={},render=False)
    print(json.dumps(v,sort_keys=True))
    return 0 if v["accepted"] else 7

if __name__=="__main__":
    raise SystemExit(main())
