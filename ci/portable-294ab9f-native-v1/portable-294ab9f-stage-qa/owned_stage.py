"""Own and attest one staged 294ab9f tree before any Windows work. No executor."""
from __future__ import annotations

import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
import unicodedata
from zipfile import ZipFile

HERE = Path(__file__).absolute().parent
HELPER = HERE.parent/"portable-294ab9f-batch-scratch/assemble_exact.py"
HELPER_PIN = "a2d62404800093e23c95d9a022c255ed3d85a54b728c27ebd0756f6bc77326f6"
ZIP = "294ab9f84205d0b11f7848a444d2c904998a7b7861a60d52501efa071c19551b"
MAP = "a9c1c3616d00aa2f37f8ede588b6bda006b27995682ff71578018940e285450c"
ARCHIVE_SIZE, MEMBER_COUNT, PLAIN_SIZE = 543313991, 9138, 1333496987
MAX_MAP = 1500000
MEMBER_MAX = 500000000
IO_BLOCK = 1048576
MARK = ".portable-294-owned"
ROLE = {"cli":"codex.exe", "host":"codex-code-mode-host.exe", "browser_node":"tool/node/node.exe",
        "chromium":"b01/chrome.exe", "pip_python":"tool/python/python.exe"}
DOS_DEVICES = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]\Z")
HEX = re.compile(r"[a-f0-9]{64}\Z")


class Denied(ValueError):
    pass


def require(ok, tag):
    if not ok:
        raise Denied(tag)


def h(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",",":")).encode("ascii")


def no_duplicates(items):
    out = {}
    for k,v in items:
        require(k not in out, "DUPLICATE_MANIFEST_ENTRY")
        out[k]=v
    return out


hsrc = HELPER.read_bytes()
require(h(hsrc) == HELPER_PIN, "IDENTITY_SOURCE_PIN")
A = {"__file__":str(HELPER), "__name__":"sealed_identity_helper"}
exec(compile(hsrc, str(HELPER), "exec"), A)


def folder(path):
    return A["folder_identity"](path)


def open_id(f):
    return A["open_identity"](f)


def read_guarded(path, cap, *, expected_volume=None):
    A["ordinary"](path)
    with path.open("rb") as f:
        old = open_id(f)
        require(0 < old[1] <= cap and (expected_volume is None or old[0][0] == expected_volume), "FILE_READ_SCOPE")
        body = f.read(cap+1)
        require(len(body) == old[1] and open_id(f) == old, "FILE_CHANGED_WHILE_READING")
    return body, old[0]


def path_labels(text):
    require(type(text) is str and 0 < len(text.encode("utf-16le"))//2 <= 137, "MEMBER_PATH_BUDGET")
    parts=text.split("/")
    for label in parts:
        require(0 < len(label.encode("utf-16le"))//2 <= 255 and label not in (".","..") and
                unicodedata.normalize("NFC",label) == label and
                not label.endswith((".", " ")) and
                all(ord(c)>=32 and c not in '\\:*?<>|"' for c in label) and
                not DOS_DEVICES.fullmatch(label.split(".",1)[0].rstrip().upper()), "MEMBER_NAME_UNSAFE")
    return tuple(parts)


def inventory(rows):
    require(type(rows) is dict and bool(rows), "MANIFEST_SHAPE")
    files, dirs, fold = set(), set(), {}
    total = 0
    for name,row in rows.items():
        parts=path_labels(name)
        require(type(row) is dict and set(row) == {"sha256","size"} and type(row["size"]) is int and
                0 <= row["size"] <= MEMBER_MAX and type(row["sha256"]) is str and HEX.fullmatch(row["sha256"]),
                "MANIFEST_ROW")
        total+=row["size"]
        require(total <= PLAIN_SIZE,"UNPACK_BYTE_CAP")
        files.add(name)
        for i in range(1,len(parts)+1):
            entry="/".join(parts[:i])
            f=entry.casefold()
            require(fold.setdefault(f,entry)==entry,"UNPACK_CASE_ALIAS")
            if i<len(parts):
                dirs.add(entry)
    require(not dirs & files, "UNPACK_FILE_DIRECTORY_ALIAS")
    return files, dirs, total


def fixed_manifest(data):
    require(type(data) is bytes and 0 < len(data) <= MAX_MAP and h(data) == MAP,"FIXED_294_MANIFEST_PIN")
    rows=json.loads(data,object_pairs_hook=no_duplicates)
    files,dirs,total=inventory(rows)
    require(len(files)==MEMBER_COUNT and total==PLAIN_SIZE and canonical(rows)==data and
            all(r in rows for r in ROLE.values()),"FIXED_294_MANIFEST_CONTENT")
    return rows,dirs


def verify_leaf(path,row,volume):
    A["ordinary"](path)
    with path.open("rb") as f:
        i=open_id(f)
        require(i[0][0]==volume and i[1]==row["size"],"LEAF_VOLUME_OR_SIZE")
        require(hashlib.file_digest(f,"sha256").hexdigest()==row["sha256"] and open_id(f)==i,"LEAF_OR_IDENTITY_CHANGED")
    return i


def scan(root,rows,dirs,volume):
    identities, folder_ids={}, {}
    def visit(path,key):
        anchor=folder(path)
        require(anchor[0]==volume,"PAYLOAD_CROSS_VOLUME")
        folder_ids[key]=anchor
        with os.scandir(path) as entries:
            for e in entries:
                rel=key+"/"+e.name if key else e.name
                node=path/e.name
                if rel in dirs:
                    visit(node,rel)
                else:
                    require(rel in rows and rel not in identities,"UNPACK_UNEXPECTED_ENTRY")
                    identities[rel]=verify_leaf(node,rows[rel],volume)
        require(folder(path)==anchor,"PAYLOAD_DIR_CHANGED")
    visit(root,"")
    require(set(identities)==set(rows) and set(folder_ids)==dirs|{""},"UNPACK_MEMBER_OR_DIR_MISSING")
    return identities,folder_ids


def probe_native_host(parent):
    if os.name != "nt":
        return False
    require(os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_OS") == "Windows" and
            os.environ.get("RUNNER_ARCH") == "X64" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and
            os.environ.get("GITHUB_REPOSITORY_ID") == "1426337408" and os.environ.get("GITHUB_REPOSITORY") == "rileyaaa/Portable" and
            os.environ.get("GITHUB_RUN_ATTEMPT") == "1" and os.environ.get("GITHUB_REF") == "refs/heads/main" and
            os.environ.get("GITHUB_EVENT_NAME") == "push" and re.fullmatch(r"[0-9]{1,22}",os.environ.get("GITHUB_RUN_ID","")) and
            re.fullmatch(r"[a-f0-9]{40}",os.environ.get("GITHUB_SHA","")) and
            Path(os.environ["RUNNER_TEMP"]).absolute()==parent,
            "APPROVED_WINDOWS_CONTEXT_REQUIRED")
    dll=C.WinDLL("kernel32.dll",winmode=0x800,use_last_error=True)
    dll.GetCurrentProcess.restype=C.c_void_p
    check=dll.IsWow64Process2
    check.argtypes=(C.c_void_p,C.POINTER(C.c_uint16),C.POINTER(C.c_uint16));check.restype=C.c_int
    guest,host=C.c_uint16(),C.c_uint16()
    require(check(dll.GetCurrentProcess(),C.byref(guest),C.byref(host)) and guest.value==0 and host.value==0x8664,
            "NATIVE_AMD64_REQUIRED")
    return True


class Once:
    """Transition mechanism only; contains no ability to launch or elevate."""
    def __init__(self):
        self._lock=threading.Lock()
        self.state="FRESH"
        self._key=None
    def issue(self):
        with self._lock:
            require(self.state=="FRESH","PERMIT_ALREADY_ISSUED")
            self._key=object()
            self.state="ISSUED"
            return self._key
    def use(self,key,validate):
        with self._lock:
            require(self.state=="ISSUED" and key is self._key,"STALE_OR_FOREIGN_PERMIT")
            self.state="BURNED"
            self._key=None
            validate()
            self.state="CONSUMED"
    def start_disposal(self,validate):
        with self._lock:
            require(self.state in ("FRESH","ISSUED","BURNED","CONSUMED"),"CLEANUP_TRANSITION_REFUSED")
            self._key=None
            self.state="DISPOSAL_UNPROVED"
            validate()
            self.state="DISPOSAL_STARTED"
    def finish_disposal(self,validate):
        with self._lock:
            require(self.state=="DISPOSAL_STARTED","CLEANUP_TRANSITION_REFUSED")
            self.state="DISPOSAL_FAILED"
            validate()
            self.state="DISPOSED"


class Stage:
    """Private exact-asset role, capability stays in the issuing process."""
    def __init__(self,parent):
        self.parent=A["ordinary"](parent,True)
        self.parent_id=folder(parent)
        self.nonce=secrets.token_hex(12)
        self.wrapper=parent/("p294-"+self.nonce)
        self.root=self.wrapper/"Codex"
        require(os.name!="nt" or (len(str(self.root).encode("utf-16le"))//2 + 1 + 137 < 240),"WINDOWS_UNPACK_PATH_CAP")
        self.wrapper.mkdir()
        self.wrapper_id=folder(self.wrapper)
        require(self.wrapper_id[0]==self.parent_id[0],"STAGE_SAME_VOLUME")
        self.owner_raw=("portable-product-294ab9f-v1\n"+ZIP+"\n"+self.nonce+"\n").encode("ascii")
        owner=self.wrapper/MARK
        with owner.open("xb") as f:
            f.write(self.owner_raw)
            f.flush()
            os.fsync(f.fileno())
            self.owner_id=open_id(f)[0]
        self.root.mkdir()
        self.root_id=folder(self.root)
        require(self.root_id[0]==self.parent_id[0],"PAYLOAD_SAME_VOLUME")
        self.once=Once()
        self._rows=self._dirs=self._snapshot=None
        self._seal=None
        self._archive=None
        self._armed_native=False
        self._session=None
        self._live=None
        self._cleanup_fd=None
    def anchors(self):
        require(folder(self.parent)==self.parent_id and folder(self.wrapper)==self.wrapper_id and
                folder(self.root)==self.root_id,"OWNED_ROOT_CHANGED")
        raw,marker_id=read_guarded(self.wrapper/MARK,256,expected_volume=self.parent_id[0])
        require(raw==self.owner_raw and marker_id==self.owner_id,"OWNERSHIP_MARKER_CHANGED")
        with os.scandir(self.wrapper) as es:
            require({e.name for e in es}=={"Codex",MARK},"WRAPPER_CONTENTS_CHANGED")
    def load(self,zip_path,manifest_bytes=None):
        self.anchors()
        require(self.once.state=="FRESH" and self._snapshot is None,"STAGE_ALREADY_PREPARED")
        supplied=fixed_manifest(manifest_bytes)[0] if manifest_bytes is not None else None
        require(not any(self.root.iterdir()) and A["ordinary"](zip_path)==zip_path,"CLEAN_EMPTY_STAGE_REQUIRED")
        extracted={}
        with zip_path.open("rb") as f:
            zi=open_id(f)
            require(zi[0][0]==self.parent_id[0] and zi[1]==ARCHIVE_SIZE and
                    hashlib.file_digest(f,"sha256").hexdigest()==ZIP,"EXACT_294_ARCHIVE_PIN")
            with ZipFile(f) as z:
                names={}
                for item in z.infolist():
                    require(item.filename.startswith("Codex/") and not item.is_dir() and
                            stat.S_ISREG(item.external_attr>>16), "ZIP_MEMBER_TYPE")
                    n=item.filename[6:]
                    require(n not in names and (supplied is None or
                            (n in supplied and item.file_size==supplied[n]["size"])),"ZIP_MEMBER_VS_MANIFEST")
                    names[n]=item
                require(len(names)==MEMBER_COUNT and not z.comment and all(r in names for r in ROLE.values()) and
                        (supplied is None or set(names)==set(supplied)),"ZIP_MEMBER_SET")
                # This rows table is for bounded extraction only, not a content pin.
                meta={n:{"size":i.file_size,"sha256":"0"*64} for n,i in names.items()}
                _,dirs,sum_sizes=inventory(meta)
                require(sum_sizes==PLAIN_SIZE,"EXACT_UNPACK_SIZE")
                for sub in sorted(dirs,key=lambda x:(x.count("/"),x)):
                    out=self.root.joinpath(*path_labels(sub))
                    A["ordinary"](out.parent,True)
                    out.mkdir()
                    require(folder(out)[0]==self.parent_id[0],"NEW_DIR_CROSS_VOLUME")
                for name in sorted(names):
                    item=names[name]
                    out=self.root.joinpath(*path_labels(name))
                    A["ordinary"](out.parent,True)
                    sha=hashlib.sha256();count=0
                    with out.open("xb") as dest,z.open(item) as src:
                        require(open_id(dest)[0][0]==self.parent_id[0],"OUTPUT_CROSS_VOLUME")
                        while chunk:=src.read(IO_BLOCK):
                            count+=len(chunk)
                            require(count<=item.file_size,"INFLATE_BUDGET")
                            sha.update(chunk)
                            dest.write(chunk)
                    require(count==item.file_size,"INFLATE_BYTES")
                    extracted[name]={"size":count,"sha256":sha.hexdigest()}
            require(open_id(f)==zi,"ARCHIVE_REPLACED_DURING_UNPACK")
        sealed=canonical(extracted)
        rows,dirs=fixed_manifest(sealed)
        require(manifest_bytes is None or sealed==manifest_bytes,"DERIVED_MANIFEST_MISMATCH")
        self.anchors()
        self._rows,self._dirs,self._seal=rows,dirs,sealed
        self._archive=(zip_path,zi)
        self._snapshot=scan(self.root,rows,dirs,self.parent_id[0])
        self.anchors()
        return self.local_evidence()
    def local_evidence(self):
        require(self._snapshot is not None and self._seal is not None,"NO_EXACT_UNPACK")
        return {"archive":ZIP,"manifest_map_sha256":MAP,"members":MEMBER_COUNT,
                "switch":"STATIC_UNPACK_VERIFIED","native_probe":"NOT_RUN","accepted":False}
    def _recheck(self,claimed):
        require(claimed==self.root,"WRONG_PRODUCT_ROOT")
        self.anchors()
        require(self._snapshot is not None and h(self._seal)==MAP,"NO_EXACT_UNPACK")
        path,expected=self._archive
        A["ordinary"](path)
        with path.open("rb") as f:
            require(open_id(f)==expected and hashlib.file_digest(f,"sha256").hexdigest()==ZIP and
                    open_id(f)==expected,"ARCHIVE_OR_ORIGIN_CHANGED")
        require(scan(self.root,self._rows,self._dirs,self.parent_id[0])==self._snapshot,"UNPACK_IDENTITY_SWAP")
        self.anchors()
    def issue(self):
        self.anchors()
        require(self._snapshot is not None,"NO_EXACT_UNPACK")
        self._armed_native=probe_native_host(self.parent)
        return self.once.issue()
    def consume(self,permit,claimed):
        self.once.use(permit,lambda:self._recheck(claimed))
        verdict="WINDOWS_EXACT_INPUT_ONLY" if self._armed_native else "STATIC_LOCAL_ONLY"
        self._session=secrets.token_hex(16)
        return {"archive":ZIP,"authority":verdict,"members":MEMBER_COUNT,"native_product_calls":False,
                "native_execution_authorized_elsewhere":False,"accepted":False}
    def bind_live(self):
        require(self.once.state=="CONSUMED" and self._armed_native and self._session and self._live is None,
                "NATIVE_LIVE_BINDING_UNAVAILABLE")
        self.anchors()
        from live_witness import create_for_native_stage
        self._live=create_for_native_stage(self)
        return self._live
    def begin_cleanup(self):
        def validate():
            self.anchors()
            require(self._live is None or self._live.closed, "LIVE_WITNESSES_NOT_DRAINED")
            if os.name=="posix":
                handle=os.open(self.wrapper,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:
                    st=os.fstat(handle)
                    require((st.st_dev,st.st_ino)==self.wrapper_id and stat.S_ISDIR(st.st_mode),
                            "CLEANUP_ANCHOR_CHANGED")
                except BaseException:
                    os.close(handle)
                    raise
                self._cleanup_fd=handle
        self.once.start_disposal(validate)
    def confirm_path_absent(self):
        def done():
            require(folder(self.parent)==self.parent_id and not os.path.lexists(self.wrapper)
                    and folder(self.parent)==self.parent_id,"OWNED_ABSENCE_UNPROVED")
            if os.name=="posix":
                require(self._cleanup_fd is not None,"CLEANUP_ANCHOR_UNAVAILABLE")
                st=os.fstat(self._cleanup_fd)
                require((st.st_dev,st.st_ino)==self.wrapper_id and st.st_nlink==0,
                        "DIRECTORY_MOVED_NOT_DISPOSED")
        try:
            self.once.finish_disposal(done)
        finally:
            if self._cleanup_fd is not None:
                os.close(self._cleanup_fd)
                self._cleanup_fd=None
        # Windows absence does not prove disposition by the separately required Win32 cleanup helper.
        return {"scoped_path_absent":True, "posix_owned_inode_disposed":os.name=="posix",
                "termination_and_native_deletion":"NOT_PROVED",
                "windows_cleanup_acceptance":False,"accepted":False}

