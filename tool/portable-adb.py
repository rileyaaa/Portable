#!/usr/bin/env python3
"""Fail-closed preflight for the fixed native Windows ADB; never starts ADB.

A package-local environment is not evidence of a package-local Windows profile.
No caller may use a successful configuration check as permission to run ADB.
"""
import ctypes
import hashlib
import os
from pathlib import Path
import stat
import sys

FIXED_ADB_BLOB = "f581ea7217ac120d8286cf1e13c5b0913d477b4b"
FIXED_ADB_SIZE = 8273560
STRIP = ("ADB_SERVER_SOCKET", "ADB_TRACE", "ANDROID_SERIAL",
         "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT")


def same(a, b):
    return os.path.normcase(os.path.normpath(os.fspath(a))) == os.path.normcase(os.path.normpath(os.fspath(b)))


def ordinary(path, directory, allow_missing=False):
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            if allow_missing:
                return
            raise
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("linked path")
        if entry != path or directory:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("expected directory")
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("expected ordinary single-link file")


def local_path(root, raw):
    if not raw:
        raise ValueError("empty path")
    p = Path(raw)
    if not p.is_absolute() or p.parts[0].startswith("\\\\") or ".." in p.parts or any(
            ":" in x or x.endswith((".", " ")) for x in p.parts[1:]):
        raise ValueError("not an ordinary absolute local path")
    p = Path(os.path.abspath(p))
    if not p.is_relative_to(root):
        raise ValueError("outside package")
    return p


def windows_paths():
    from ctypes import wintypes
    # System32 only; never load from a task directory or PATH.
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800)
    shell = ctypes.WinDLL("shell32.dll", winmode=0x800)
    profile = shell.SHGetFolderPathW
    profile.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.HANDLE,
                        wintypes.DWORD, wintypes.LPWSTR)
    profile.restype = ctypes.c_long
    p = ctypes.create_unicode_buffer(260)
    # CSIDL_PROFILE, no CREATE flag.
    if profile(None, 0x28, None, 0, p) != 0 or not p.value:
        raise ValueError("profile API failed")
    temp = kernel.GetTempPathW
    temp.argtypes = (wintypes.DWORD, wintypes.LPWSTR)
    temp.restype = wintypes.DWORD
    t = ctypes.create_unicode_buffer(32768)
    n = temp(len(t), t)
    if not 0 < n < len(t):
        raise ValueError("temp API failed")
    return Path(p.value), Path(t.value)


def validate_local(root, env, native_temp):
    home = root / "home-runtime"
    android = home / ".android"
    paths = {"CODEX_INSTALL_DIR": root, "USERPROFILE": home,
             "ANDROID_USER_HOME": android, "ANDROID_SDK_HOME": home,
             "ADB_VENDOR_KEYS": android / "adbkey"}
    for name, expected in paths.items():
        actual = local_path(root, env.get(name))
        if not same(actual, expected):
            raise ValueError("configured path mismatch")
        ordinary(actual, name != "ADB_VENDOR_KEYS", allow_missing=True)
    if any(name in env for name in STRIP):
        raise ValueError("inherited ADB server selection")
    tmp = local_path(root, env.get("TEMP"))
    for name in ("TMP", "TMPDIR"):
        if not same(local_path(root, env.get(name)), tmp):
            raise ValueError("temp alias mismatch")
    if not same(local_path(root, native_temp), tmp):
        raise ValueError("native temp mismatch")
    ordinary(tmp, True)
    log = env.get("ANDROID_ADB_LOG_PATH")
    if log and not same(local_path(root, log), tmp / "adb.log"):
        raise ValueError("log path mismatch")
    ordinary(tmp / "adb.log", False, allow_missing=True)
    ordinary(android / "adbkey.pub", False, allow_missing=True)
    return home


def checked_binary(root):
    binary = root / "tool/android/platform-tools/adb.exe"
    ordinary(binary, False)
    if binary.stat().st_size != FIXED_ADB_SIZE:
        raise ValueError("fixed ADB size mismatch")
    digest = hashlib.sha1(b"blob " + str(FIXED_ADB_SIZE).encode("ascii") + b"\0", usedforsecurity=False)
    with binary.open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            digest.update(block)
    if digest.hexdigest() != FIXED_ADB_BLOB:
        raise ValueError("fixed ADB identity mismatch")


def main():
    if os.name != "nt" or sys.argv[1:] != ["--check"]:
        print("ADB_GUARD=REFUSED native=NOT_RUN")
        return 2
    root = Path(os.path.abspath(__file__)).parents[1]
    try:
        ordinary(Path(os.path.abspath(__file__)), False)
        ordinary(root / "env.ps1", False)
        ordinary(root / "tool/python/python.exe", False)
        if not same(sys.executable, root / "tool/python/python.exe"):
            raise ValueError("use package Python")
        profile, temp = windows_paths()
        home = validate_local(root, os.environ, temp)
        checked_binary(root)
        # Compare lexically first. Never inspect a profile outside the package.
        if not profile.is_absolute() or not same(profile, home):
            print("ADB_GUARD=BLOCKED_PROFILE config=PASS temp=PASS native=NOT_RUN")
            return 3
        ordinary(profile, True)
        # Even a package-local profile does not prove server/device/key
        # ownership. This version has no reviewed native launch path.
        print("ADB_GUARD=BLOCKED_NATIVE_UNVALIDATED config=PASS temp=PASS native=NOT_RUN")
        return 4
    except (OSError, ValueError, TypeError):
        print("ADB_GUARD=REFUSED native=NOT_RUN")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
