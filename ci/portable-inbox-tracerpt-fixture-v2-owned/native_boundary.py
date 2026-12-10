"""Unarmed QA input. No CLI, ETW, candidate execution, or runner hookup."""
from __future__ import annotations

import base64
import ctypes as C
from contextlib import contextmanager
from hashlib import sha256
import ntpath
import os
import re
import struct
import subprocess

U32, U16, I64, U64 = C.c_uint32, C.c_uint16, C.c_int64, C.c_uint64
P, WIDE = C.c_void_p, C.c_wchar_p
AMD64, PE32PLUS = 0x8664, 0x20B
MIN_OS, MAX_OS = 4096, 30_000_000
SHELL_SCRIPT_SHA256 = "aebcdc91a9e584066b7a73f735d64f10dc639e22888c178d280c5e7ea365f2c7"
SYS_NAMES = {
    "tracerpt": ("tracerpt.exe",),
    "shell": ("WindowsPowerShell", "v1.0", "powershell.exe"),
}
CODES = frozenset("""
WINDOWS_API_REQUIRED X64_NATIVE_REQUIRED SYSTEM_DIRECTORY SYSTEM_ROOT_MISMATCH
SYSTEM_PATH_ROLE ANCESTOR_LOOKUP ANCESTOR_UNSAFE FILE_LOOKUP FILE_REPARSE
OPEN_PINNED FILE_DISK_TYPE FINAL_PATH FILE_STANDARD FILE_ID FILE_LENGTH
FILE_SEEK FILE_READ FILE_CHANGED PE_MZ PE_OFFSET PE_SIGNATURE PE_MACHINE
PE_OPTIONAL_HEADER PS_LAUNCH PS_TIMEOUT PS_RETURN_CODE PS_FRAME PS_ABI
PS_SYSTEM_PATH PS_IMPORT PS_CHECK PS_NO_CERT PS_NOT_OS_BINARY PS_PUBLISHER
PS_NOT_SIGNED PS_HASH_MISMATCH PS_NOT_TRUSTED PS_UNSUPPORTED PS_INCOMPATIBLE
PS_UNKNOWN_SIGNATURE PS_OTHER_SIGNATURE PS_BYTES_CHANGED PS_SCRIPT_CHANGED
""".split())
PS_RC = {
    b"PS_ABI": 10, b"PS_SYSTEM_PATH": 11, b"PS_IMPORT": 12, b"PS_CHECK": 13,
    b"PS_NO_CERT": 14, b"PS_NOT_OS_BINARY": 15, b"PS_PUBLISHER": 16,
    b"PS_NOT_SIGNED": 17, b"PS_HASH_MISMATCH": 18, b"PS_NOT_TRUSTED": 19,
    b"PS_UNSUPPORTED": 20, b"PS_INCOMPATIBLE": 21, b"PS_UNKNOWN_SIGNATURE": 22,
    b"PS_OTHER_SIGNATURE": 23,
}


class Refusal(RuntimeError):
    def __init__(self, code):
        if code not in CODES:
            raise AssertionError("UNKNOWN_BOUNDARY_CODE")
        self.code = code
        super().__init__(code)


class Standard(C.Structure):
    _fields_ = (("alloc", I64), ("end", I64), ("links", U32),
                ("delete_pending", C.c_ubyte), ("directory", C.c_ubyte))


class FileID(C.Structure):
    _fields_ = (("volume", U64), ("id", C.c_ubyte * 16))


if C.sizeof(Standard) != 24 or C.sizeof(FileID) != 24:
    raise AssertionError("WIN64_FILE_LAYOUT")


def canonical_dos(value):
    if (not isinstance(value, str) or not 3 <= len(value) < 2048 or
            re.fullmatch(r"[A-Za-z]:", ntpath.splitdrive(value)[0]) is None or
            not ntpath.isabs(value) or ntpath.normpath(value) != value or
            any(ord(x) < 32 or x in '<>"/|?*' for x in value[2:]) or
            ":" in value[2:] or any(s.endswith((".", " ")) for s in value[3:].split("\\"))):
        raise Refusal("SYSTEM_DIRECTORY")
    return ntpath.normcase(value)


def system_paths(system_dir, provided_root):
    system_dir = canonical_dos(system_dir)
    if system_dir != ntpath.join(canonical_dos(provided_root), "system32"):
        raise Refusal("SYSTEM_ROOT_MISMATCH")
    return {name: ntpath.join(system_dir, *parts) for name, parts in SYS_NAMES.items()}


def require_final_name(final_name, expected):
    if not isinstance(final_name, str) or not final_name.startswith("\\\\?\\") or canonical_dos(final_name[4:]) != canonical_dos(expected):
        raise Refusal("FINAL_PATH")


def pe_amd64(read_at, size):
    h = read_at(0, 64)
    if len(h) != 64 or h[:2] != b"MZ":
        raise Refusal("PE_MZ")
    off = struct.unpack_from("<I", h, 60)[0]
    if not 64 <= off <= min(8192, size - 26):
        raise Refusal("PE_OFFSET")
    p = read_at(off, 26)
    if len(p) != 26 or p[:4] != b"PE\x00\x00":
        raise Refusal("PE_SIGNATURE")
    if struct.unpack_from("<H", p, 4)[0] != AMD64:
        raise Refusal("PE_MACHINE")
    sz = struct.unpack_from("<H", p, 20)[0]
    if sz < 112 or off + 24 + sz > size or struct.unpack_from("<H", p, 24)[0] != PE32PLUS:
        raise Refusal("PE_OPTIONAL_HEADER")


def sealed_script(script):
    if (not isinstance(script, bytes) or len(script) > 8192
            or sha256(script).hexdigest() != SHELL_SCRIPT_SHA256):
        raise Refusal("PS_SCRIPT_CHANGED")
    return base64.b64encode(script.decode("ascii").encode("utf-16le")).decode("ascii")


def parse_signature(rc, frame, expected):
    # Never report the received string (it may be an OS path or certificate).
    if type(rc) is not int or not isinstance(frame, bytes) or not 0 < len(frame) <= 96:
        raise Refusal("PS_FRAME")
    p = re.fullmatch(rb"INBOX_OS=(OK:[a-f0-9]{64}|PS_[A-Z_]+)\r?\n", frame)
    if p is None:
        raise Refusal("PS_FRAME")
    token = p[1]
    if token.startswith(b"OK:"):
        if rc != 0:
            raise Refusal("PS_RETURN_CODE")
        if token[3:] != expected.encode("ascii"):
            raise Refusal("PS_BYTES_CHANGED")
        return
    if token not in PS_RC:
        raise Refusal("PS_FRAME")
    if rc != PS_RC[token]:
        raise Refusal("PS_RETURN_CODE")
    raise Refusal(token.decode("ascii"))


class Windows:
    """Windows documented handles only; no POSIX stat-equivalence assumption."""
    def __init__(self):
        if os.name != "nt" or C.sizeof(P) != 8:
            raise Refusal("WINDOWS_API_REQUIRED")
        try:
            self.k = C.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
            self.bind("GetCurrentProcess", P)
            self.bind("IsWow64Process2", C.c_int, P, C.POINTER(U16), C.POINTER(U16))
            self.bind("GetSystemDirectoryW", U32, WIDE, U32)
            self.bind("GetFileAttributesW", U32, WIDE)
            self.bind("CreateFileW", P, WIDE, U32, U32, P, U32, U32, P)
            self.bind("GetFileType", U32, P)
            self.bind("GetFinalPathNameByHandleW", U32, P, WIDE, U32, U32)
            self.bind("GetFileInformationByHandleEx", C.c_int, P, C.c_int, P, U32)
            self.bind("SetFilePointerEx", C.c_int, P, I64, C.POINTER(I64), U32)
            self.bind("ReadFile", C.c_int, P, P, U32, C.POINTER(U32), P)
            self.bind("CloseHandle", C.c_int, P)
        except (OSError, AttributeError):
            raise Refusal("WINDOWS_API_REQUIRED") from None
        proc, native = U16(), U16()
        if (not self.IsWow64Process2(self.GetCurrentProcess(), C.byref(proc), C.byref(native))
                or (proc.value, native.value) != (0, AMD64)):
            raise Refusal("X64_NATIVE_REQUIRED")

    def bind(self, name, result, *args):
        f = getattr(self.k, name)
        f.restype, f.argtypes = result, args
        setattr(self, name, f)

    def paths(self, system_root):
        out = C.create_unicode_buffer(2048)
        if not 0 < self.GetSystemDirectoryW(out, len(out)) < len(out):
            raise Refusal("SYSTEM_DIRECTORY")
        return system_paths(out.value, system_root)

    def ancestors(self, path):
        parents = []
        p = ntpath.dirname(path)
        while True:
            parents.append(p)
            parent = ntpath.dirname(p)
            if parent == p:
                break
            p = parent
        for p in reversed(parents):
            bits = self.GetFileAttributesW(p)
            if bits == 0xFFFFFFFF:
                raise Refusal("ANCESTOR_LOOKUP")
            if bits & 0x400 or not bits & 0x10:
                raise Refusal("ANCESTOR_UNSAFE")
        bits = self.GetFileAttributesW(path)
        if bits == 0xFFFFFFFF:
            raise Refusal("FILE_LOOKUP")
        if bits & (0x400 | 0x10):
            raise Refusal("FILE_REPARSE")

    @contextmanager
    def pinned(self, paths, name):
        if name not in SYS_NAMES or set(paths) != set(SYS_NAMES):
            raise Refusal("SYSTEM_PATH_ROLE")
        p = paths[name]
        self.ancestors(p)
        # Dedicated ordinary Microsoft files may be WinSxS hardlinks. Keep a
        # read-only handle while checking path/signature/data; deny write and
        # delete sharing. Scratch fixtures retain their stricter single-link policy.
        h = self.CreateFileW(p, 0x80000000, 1, None, 3, 0x00200000, None)
        if h in (None, P(-1).value):
            raise Refusal("OPEN_PINNED")
        try:
            yield Locked(self, p, h)
        finally:
            self.CloseHandle(h)


class Locked:
    def __init__(self, win, expected, handle):
        self.win, self.expected, self.handle = win, expected, handle
        self.identity = self.metadata()
        self.size = self.identity[0]

    def metadata(self):
        w, h = self.win, self.handle
        if w.GetFileType(h) != 1:
            raise Refusal("FILE_DISK_TYPE")
        z = C.create_unicode_buffer(2048)
        # FILE_NAME_NORMALIZED | VOLUME_NAME_DOS = 0.
        if not 0 < w.GetFinalPathNameByHandleW(h, z, len(z), 0) < len(z):
            raise Refusal("FINAL_PATH")
        require_final_name(z.value, self.expected)
        std, fid = Standard(), FileID()
        if (not w.GetFileInformationByHandleEx(h, 1, C.byref(std), C.sizeof(std))
                or std.delete_pending or std.directory or std.links < 1):
            raise Refusal("FILE_STANDARD")
        if not MIN_OS <= std.end <= MAX_OS:
            raise Refusal("FILE_LENGTH")
        if (not w.GetFileInformationByHandleEx(h, 18, C.byref(fid), C.sizeof(fid))
                or not any(fid.id)):
            raise Refusal("FILE_ID")
        return std.end, fid.volume, bytes(fid.id)

    def read_at(self, offset, length):
        if not 0 <= offset <= self.size - length or not 0 < length <= 65536:
            raise Refusal("FILE_READ")
        w, h = self.win, self.handle
        seek, got, buf = I64(), U32(), C.create_string_buffer(length)
        if not w.SetFilePointerEx(h, offset, C.byref(seek), 0) or seek.value != offset:
            raise Refusal("FILE_SEEK")
        if not w.ReadFile(h, buf, length, C.byref(got), None) or got.value != length:
            raise Refusal("FILE_READ")
        return buf.raw

    def inspect(self):
        pe_amd64(self.read_at, self.size)
        h = sha256()
        for off in range(0, self.size, 65536):
            h.update(self.read_at(off, min(65536, self.size - off)))
        if self.metadata() != self.identity:
            raise Refusal("FILE_CHANGED")
        return h.hexdigest()


def validate_signed_inbox(system_root, private_scratch, reviewed_powershell):
    """Inputs only from trusted authenticated fixture controller, not user paths.

    Never executes tracerpt. Invoke PS with sealed script and absolute OS path.
    Path/digest/subject/error text stay private. External native validation required.
    """
    win = Windows()
    paths = win.paths(system_root)
    canonical_dos(private_scratch)
    scratch = private_scratch
    if len(reviewed_powershell) > 8192:
        raise Refusal("PS_FRAME")
    argv = [paths["shell"], "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
            base64.b64encode(reviewed_powershell.encode("utf-16-le")).decode("ascii")]
    env = {"SystemRoot": system_root, "WINDIR": system_root, "PATH": ntpath.dirname(paths["tracerpt"]),
           "TEMP": scratch, "TMP": scratch, "PSModulePath": ntpath.join(ntpath.dirname(paths["shell"]), "Modules")}
    with win.pinned(paths, "shell") as shell, win.pinned(paths, "tracerpt") as target:
        expected_shell, expected_target = shell.inspect(), target.inspect()
        try:
            p = subprocess.run(argv, cwd=scratch, env=env, timeout=12, shell=False,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, creationflags=0x08000000)
        except subprocess.TimeoutExpired:
            raise Refusal("PS_TIMEOUT") from None
        except OSError:
            raise Refusal("PS_LAUNCH") from None
        parse_signature(p.returncode, p.stdout, expected_target)
        if expected_shell != shell.inspect() or expected_target != target.inspect():
            raise Refusal("FILE_CHANGED")
        return expected_target
