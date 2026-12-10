"""No-install exact Portable ZIP assembler. Only emits into a new owned scratch dir."""
from __future__ import annotations
import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import struct
import sys
from zipfile import ZipFile, BadZipFile
import zlib

BASE = "652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb"
OUTPUT = "294ab9f84205d0b11f7848a444d2c904998a7b7861a60d52501efa071c19551b"
MEMBER_MAP = "a9c1c3616d00aa2f37f8ede588b6bda006b27995682ff71578018940e285450c"
BASE_SIZE, SIZE = 543309819, 543313991
COUNT, CENTRAL_START, CENTRAL_SIZE = 9138, 542246102, 1063695
COMPRESSOR = "1.3.1"
NAME = "portable-294ab9f.zip"
CHUNK = 1048576
RELEASE_REF = "a5316559fab3629883e998fcc3100868eb26db6e"
# path -> old expanded SHA256, approved Git blob/SHA256, length, level-6 DEFLATE SHA256
FILES = {
    "tool/bin/portable-vba-extract.py": (
        "1d48ab84db4be2f68a1d301c87a497567e4a8b3927e8dfb7281db6cbbc2e74e0",
        "cc9a203a8275a8d85949b9eee4d78e79ac756ea8",
        "9a93f3062fff87dbc7679efeab2139ac7cddc02774da6e28f7d857e153c5d48d", 4651,
        "0bdc713390e28f4c97f377a225f9e2e549b4148550c864e6e5895823bde86042"),
    "tool/bin/portable-python-cli.py": (
        "260ead119fdff0e7ed981aafc9917a9d90d8efe4035bb22dee424b3d265db526",
        "e07bb297b48ef8f50c31a83e852ac9e4c05c5993",
        "f1f127b571d5f7b34ea02cf69e765baccf2828851202d091b2a195539198825c", 10442,
        "90fb72fdb8257b674fc27ec519e052335e18643d26223eaf243c889b7da5e536"),
    "home/skills/pdf-library/SKILL.md": (
        "27ebcbf23368f335abd81ec8b1e6b3c369c03f419f454c52757a8e210f40d38b",
        "406664acfb2403cd3e7b5968bee89ec688d1571d",
        "8605e8456580115db7a495c07f27ee5750ecb57f1df9bd0b98abd401d62c7f50", 8077,
        "6088284bc3279ed5436e1a90a6300064b064d6c6a943d4512b58053f101ab082"),
    "home/skills/pdf-library/scripts/pdf_library.py": (
        "6f3e620c2f0be04518491840a7b6200648f4eaf7569567b22549c6a34524ea9a",
        "50d21ec25bcfb6a5129feaecc667b6c9b84916fa",
        "1ea73ab055e743e6286415a5b5e8c0cc37ac4d930b3306253a1d2df17f0dc6f4", 49042,
        "ff3f5ad389f481a6b288eea6424ae4a55c902ee6386262a1f7a32c97e06c5bb7"),
}
CEN = struct.Struct("<4s6H3I5H2I")
LOC = struct.Struct("<4s5H3I2H")
EXT = struct.Struct("<HHQQ")
END = struct.Struct("<4s4H2IH")


class Stop(ValueError):
    pass


def need(ok, code):
    if not ok:
        raise Stop(code)


def digest(b):
    return hashlib.sha256(b).hexdigest()


def git_oid(b):
    return hashlib.sha1(b"blob "+str(len(b)).encode("ascii")+b"\0"+b).hexdigest()


def canon(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def exact(f, n):
    b = f.read(n)
    need(len(b) == n, "ARCHIVE_SHORT_READ")
    return b


def native_windows_spelling(value):
    p = PureWindowsPath(value)
    need(re.fullmatch(r"[A-Za-z]:", p.drive) is not None and p.root == "\\" and p.is_absolute(),
         "WINDOWS_LOCAL_DRIVE_REQUIRED")
    for component in p.parts[1:]:
        need(all(ord(c) >= 32 and c not in '<>:"|?*' for c in component) and
             not component.endswith((" ", ".")) and
             not re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]",
                              component.split(".", 1)[0].rstrip().upper()), "WINDOWS_PATH_ALIAS")


def ordinary(p, directory=False):
    if os.name == "nt":
        native_windows_spelling(p)
    need(p.is_absolute() and p.resolve(strict=True) == p, "NONCANONICAL_PATH")
    for q in (*reversed(p.parents), p):
        s = q.lstat()
        need(not stat.S_ISLNK(s.st_mode) and not getattr(s, "st_file_attributes", 0) & 0x400,
             "LINK_OR_REPARSE")
        need(stat.S_ISDIR(s.st_mode) if q != p or directory else stat.S_ISREG(s.st_mode),
             "UNEXPECTED_PATH_KIND")
    return p


def _windows_id(handle, directory):
    D = C.c_uint32
    class FileID(C.Structure):
        _fields_ = [("volume", C.c_uint64), ("id", C.c_ubyte * 16)]
    class Standard(C.Structure):
        _fields_ = [("allocation", C.c_int64), ("end", C.c_int64),
                    ("links", D), ("delete_pending", C.c_ubyte), ("directory", C.c_ubyte)]
    class Tag(C.Structure):
        _fields_ = [("attrs", D), ("tag", D)]
    need(C.sizeof(FileID) == 24 and C.sizeof(Standard) == 24 and Standard.links.offset == 16 and
         C.sizeof(Tag) == 8, "NATIVE_FILE_ID_ABI")
    api = C.WinDLL("kernel32.dll", winmode=0x800, use_last_error=True)
    info = api.GetFileInformationByHandleEx
    info.argtypes = C.c_void_p, C.c_int, C.c_void_p, D
    info.restype = C.c_int
    kind = api.GetFileType
    kind.argtypes = C.c_void_p,
    kind.restype = D
    tag, fileid, special = Tag(), FileID(), Standard()
    need(kind(handle) == 1 and all(info(handle, op, C.byref(x), C.sizeof(x))
         for op, x in ((9, tag), (18, fileid), (1, special))), "NATIVE_FILE_ID_UNAVAILABLE")
    need(not tag.attrs & 0x400 and bool(tag.attrs & 0x10) == directory and
         bool(special.directory) == directory and not special.delete_pending and
         any(fileid.id) and (directory or special.links == 1), "NATIVE_PATH_IDENTITY_REFUSED")
    return fileid.volume, bytes(fileid.id)


def open_identity(f):
    fs = os.fstat(f.fileno())
    if os.name == "nt":
        import msvcrt
        fid = _windows_id(msvcrt.get_osfhandle(f.fileno()), False)
    else:
        need(stat.S_ISREG(fs.st_mode) and fs.st_nlink == 1, "NONORDINARY_OPEN_HANDLE")
        fid = fs.st_dev, fs.st_ino
    return fid, fs.st_size, fs.st_mtime_ns


def folder_identity(p):
    ordinary(p, True)
    if os.name != "nt":
        fs = p.lstat()
        return fs.st_dev, fs.st_ino
    api = C.WinDLL("kernel32.dll", winmode=0x800, use_last_error=True)
    begin, finish = api.CreateFileW, api.CloseHandle
    begin.argtypes = C.c_wchar_p, C.c_uint32, C.c_uint32, C.c_void_p, C.c_uint32, C.c_uint32, C.c_void_p
    begin.restype = C.c_void_p
    finish.argtypes = C.c_void_p,
    finish.restype = C.c_int
    fh = begin(str(p), 0x80, 7, None, 3, 0x02200000, None)  # READ_ATTRIBUTES, BACKUP_SEMANTICS, OPEN_REPARSE_POINT
    need(fh not in (None, C.c_void_p(-1).value), "STAGE_DIR_HANDLE_UNAVAILABLE")
    try:
        return _windows_id(fh, True)
    finally:
        need(bool(finish(fh)), "STAGE_DIR_HANDLE_NOT_CLOSED")


def safe_file(p, role):
    p = ordinary(p)
    with p.open("rb") as f:
        before = open_identity(f)
        data = exact(f, role)
        need(not f.read(1) and open_identity(f) == before, "SOURCE_SIZE_OR_IDENTITY_CHANGED")
    return data


def source_overlays(read):
    need(zlib.ZLIB_VERSION == zlib.ZLIB_RUNTIME_VERSION == COMPRESSOR, "COMPRESSION_ABI_MISMATCH")
    found = {}
    for name, (before, oid, expected, length, packed) in FILES.items():
        b = read(name, length)
        need(type(b) is bytes and len(b) == length and digest(b) == expected and git_oid(b) == oid, "SOURCE_BLOB_PIN")
        c = zlib.compressobj(6, zlib.DEFLATED, -zlib.MAX_WBITS)
        enc = c.compress(b)+c.flush()
        need(digest(enc) == packed, "SOURCE_COMPRESSED_PIN")
        found[("Codex/"+name).encode("ascii")] = (before, enc, length, zlib.crc32(b))
    return found


def central(f, overlays):
    f.seek(CENTRAL_START)
    prior, shift = -1, 0
    updates, out = [], bytearray()
    for _ in range(COUNT):
        r = list(CEN.unpack(exact(f, CEN.size)))
        n, extra, comment = r[10:13]
        offset = r[-1]
        need(r[0] == b"PK\x01\x02" and prior < offset < CENTRAL_START and 0 < n <= 512 and
             not (extra or comment or r[13]) and r[4] == 8 and not r[3] & ~0x800, "CENTRAL_LAYOUT")
        prior = offset
        label = exact(f, n)
        r[-1] += shift
        if label in overlays:
            before, enc, size, crc = overlays[label]
            old_crc, old_enc, old_size = r[7:10]
            need(0 < old_enc < 60000 and 0 < old_size < 60000, "OLD_OVERLAY_SIZE")
            updates.append((offset, label, before, enc, size, crc, old_crc, old_enc, old_size))
            r[7:10] = [crc, len(enc), size]
            shift += len(enc)-old_enc
        out.extend(CEN.pack(*r))
        out.extend(label)
    e = list(END.unpack(exact(f, END.size)))
    need(e == [b"PK\x05\x06", 0, 0, COUNT, COUNT, CENTRAL_SIZE, CENTRAL_START, 0] and f.tell() == BASE_SIZE
         and not f.read(1) and len(out) == CENTRAL_SIZE and len(updates) == len(overlays) and
         len({x[1] for x in updates}) == len(overlays) and BASE_SIZE+shift == SIZE, "EOCD_LAYOUT")
    e[6] += shift
    return updates, out, END.pack(*e)


def local_patch(f, rec):
    off, label, before, packed, size, crc, old_crc, old_enc, old_size = rec
    f.seek(off)
    row = list(LOC.unpack(exact(f, LOC.size)))
    need(row[:4] == [b"PK\x03\x04", 45, 0, 8] and
         row[6:] == [old_crc, 0xffffffff, 0xffffffff, len(label), EXT.size] and exact(f, len(label)) == label and
         EXT.unpack(exact(f, EXT.size)) == (1, 16, old_size, old_enc), "OLD_LOCAL_LAYOUT")
    dec = zlib.decompressobj(-zlib.MAX_WBITS)
    previous = dec.decompress(exact(f, old_enc), old_size+1)
    need(len(previous) == old_size and digest(previous) == before and zlib.crc32(previous) == old_crc and
         dec.eof and not dec.unused_data and not dec.unconsumed_tail, "OLD_MEMBER_PIN")
    row[6] = crc
    return LOC.pack(*row)+label+EXT.pack(1, 16, size, len(packed))+packed, f.tell()


def span(f, out, first, last):
    need(0 <= first <= last <= CENTRAL_START, "COPY_BOUND")
    f.seek(first)
    while first < last:
        b = exact(f, min(CHUNK, last-first))
        out.write(b)
        first += len(b)


def stream(f, out, overlays):
    updates, tail, end = central(f, overlays)
    cursor = 0
    for update in updates:
        span(f, out, cursor, update[0])
        patch, cursor = local_patch(f, update)
        out.write(patch)
    span(f, out, cursor, CENTRAL_START)
    out.write(tail)
    out.write(end)


def verify_complete(f):
    mark = open_identity(f)
    need(mark[1] == SIZE, "OUTPUT_SIZE")
    f.seek(0)
    need(hashlib.file_digest(f, "sha256").hexdigest() == OUTPUT, "OUTPUT_DIGEST")
    members, seen = {}, set()
    with ZipFile(f) as obj:
        need(len(obj.infolist()) == COUNT and not obj.comment, "MEMBER_COUNT")
        for item in obj.infolist():
            label = item.filename
            need(label.startswith("Codex/") and not item.is_dir() and
                 stat.S_ISREG(item.external_attr >> 16) and 0 <= item.file_size <= 500000000 and
                 label.casefold() not in seen, "INVALID_MEMBER_BOUNDARY")
            seen.add(label.casefold())
            with obj.open(item) as part:
                members[label[6:]] = {"size":item.file_size, "sha256": hashlib.file_digest(part, "sha256").hexdigest()}
    need(digest(canon(members)) == MEMBER_MAP and open_identity(f) == mark, "OUTPUT_MEMBER_MAP_OR_IDENTITY")
    return {"archive_sha256": OUTPUT, "bytes": SIZE, "member_map_sha256": MEMBER_MAP, "members": COUNT,
            "exact_source_overlays": len(FILES), "native_probes": "NOT_RUN", "release": False}


def only_remove(p, fid):
    if p is not None:
        with ordinary(p).open("rb") as f:
            need(open_identity(f)[0] == fid, "CLEANUP_OUTPUT_REPLACED")
        p.unlink()
        need(not os.path.lexists(p), "CLEANUP_OUTPUT_PRESENT")


def assemble(base, source, parent, stage_name, *, write=stream, verify=verify_complete):
    need(stage_name.isascii() and stage_name.startswith("portable-qa-") and
         stage_name[12:].isalnum() and len(stage_name) <= 48, "STAGE_BASENAME")
    parent = ordinary(parent, True)
    if os.name == "nt":
        need(len(str(parent/stage_name/NAME).encode("utf-16le"))//2 < 200, "WINDOWS_SCRATCH_PATH_TOO_LONG")
    base = ordinary(base)
    overlays = source_overlays(lambda s,n: safe_file(source/s,n))
    with base.open("rb") as f:
        mark = open_identity(f)
        need(mark[1] == BASE_SIZE and hashlib.file_digest(f, "sha256").hexdigest() == BASE, "BASE_ARCHIVE_PIN")
        stage = parent/stage_name
        host = folder_identity(parent)
        stage.mkdir()
        place = folder_identity(stage)
        product, fid = None, None
        try:
            path = stage/NAME
            with path.open("x+b") as out:
                product = path
                fid = open_identity(out)[0]
                write(f,out,overlays)
                out.flush()
                os.fsync(out.fileno())
                need(mark == open_identity(f), "BASE_IDENTITY_CHANGED")
                report = verify(out)
                need(open_identity(out)[0] == fid and folder_identity(stage) == place and
                     folder_identity(parent) == host, "STAGE_IDENTITY_CHANGED")
            return path, report
        except BaseException:
            try:
                need(folder_identity(parent) == host and folder_identity(stage) == place, "CLEANUP_DIR_REPLACED")
                if product is not None:
                    need(fid is not None, "CLEANUP_OUTPUT_NOT_ANCHORED")
                    only_remove(product, fid)
                stage.rmdir()
                need(not os.path.lexists(stage), "CLEANUP_STAGE_PRESENT")
            except (Stop, OSError) as exc:
                raise Stop("ASSEMBLY_CLEANUP_UNPROVED") from exc
            raise


def main():
    a = argparse.ArgumentParser()
    for name in ("base", "public-source", "owned-parent"):
        a.add_argument("--"+name, type=lambda p: Path(p).absolute(), required=True)
    a.add_argument("--stage", required=True)
    opt = a.parse_args()
    try:
        _, receipt = assemble(opt.base, opt.public_source, opt.owned_parent, opt.stage)
    except (Stop, OSError, BadZipFile, zlib.error) as e:
        receipt = {"ok":False, "stage": "ASSEMBLE", "reason":str(e) if type(e) is Stop else "INCOMPLETE_ARCHIVE_OR_IO",
                   "native_probes":"NOT_RUN", "release":False}
        print(canon(receipt).decode("ascii"), flush=True)
        return 2
    print(canon(receipt).decode("ascii"), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

