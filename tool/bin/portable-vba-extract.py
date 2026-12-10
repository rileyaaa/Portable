"""Adapt the fixed XlsxWriter script's erroneous success exit, without editing it."""
import hashlib
import os
from pathlib import Path
import stat
import sys
from zipfile import BadZipFile, ZipFile

VENDOR_SHA256 = "6ec92c6dd8dc9c3175e11fcfcdebdce837ebc80fa417dabf26b31d9b2fd12a37"
VENDOR = Path("tool/python/Lib/site-packages/bin/vba_extract.py")
OUTPUTS = ("vbaProject.bin", "vbaProjectSignature.bin")


def ordinary(path, directory):
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("linked VBA path")
        if part != path or directory:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("invalid VBA directory")
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("invalid VBA file")


def run_vba(root, args):
    vendor = root / VENDOR
    try:
        cwd = Path.cwd()
        if not cwd.is_relative_to(root):
            raise ValueError("VBA cwd outside package")
        ordinary(cwd, True)
        ordinary(vendor, False)
        source = vendor.read_bytes()
        if hashlib.sha256(source).hexdigest() != VENDOR_SHA256:
            raise ValueError("unreviewed VBA vendor script")
        if args:
            for name in OUTPUTS:
                try:
                    ordinary(cwd / name, False)
                except FileNotFoundError:
                    continue
                if name == OUTPUTS[1]:
                    # An unsigned input never touches an unrelated prior signature file.
                    # Match the SHA-pinned vendor's exact signature-member check.
                    try:
                        with ZipFile(args[0], "r") as book:
                            if "xl/" + name not in book.namelist():
                                continue
                    except (BadZipFile, OSError, ValueError):
                        # Leave the original input error handling to the vendor.
                        # Actual creation remains exclusive even if the input changes.
                        continue
                print("portable-vba-extract: output already exists; choose an empty package directory", file=sys.stderr)
                return 3
    except (OSError, ValueError):
        print("portable-vba-extract: unsafe path or unreviewed vendor; target NOT EXECUTED", file=sys.stderr)
        return 3
    # Execute exactly the bytes verified above; no arbitrary script argument.
    # In this fixed source, bare sys.exit() means usage (no arguments) or
    # a caught extraction error. Normal completion means actual extraction.
    old_argv = sys.argv
    def exclusive_output(name, mode):
        # The SHA-pinned vendor only opens these two fixed outputs with wb.
        # x is enforced by the filesystem even if another file appears after preflight.
        if name not in OUTPUTS or mode != "wb":
            raise ValueError("unexpected VBA output request")
        return open(name, "xb")

    namespace = {"__name__": "__main__", "__file__": str(vendor), "open": exclusive_output}
    sys.argv = [str(vendor), *args]
    try:
        exec(compile(source, str(vendor), "exec"), namespace)
    except SystemExit as exc:
        if exc.code is None:
            return 1 if args else 0
        raise
    finally:
        # The pinned vendor leaves xlsm_zip in its script globals. With exec,
        # the globals/function cycle can retain the archive after return/exit.
        # Close this exact owned reader on every path, without waiting for GC.
        try:
            archive = namespace.get("xlsm_zip")
            if archive is not None:
                archive.close()
        finally:
            sys.argv = old_argv
    return 0


def main():
    root = Path(__file__).absolute().parents[2]
    if os.name != "nt" or Path(sys.executable).absolute() != root / "tool/python/python.exe":
        print("portable-vba-extract: use bundled Windows Python", file=sys.stderr)
        return 3
    try:
        ordinary(Path(__file__).absolute(), False)
        ordinary(Path(sys.executable).absolute(), False)
    except (OSError, ValueError):
        print("portable-vba-extract: unsafe launcher; target NOT EXECUTED", file=sys.stderr)
        return 3
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    return run_vba(root, sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
