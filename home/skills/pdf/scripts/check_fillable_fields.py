import sys
try:
    from pypdf import PdfReader
except ModuleNotFoundError as exc:
    if __name__ != "__main__" or not sys.flags.isolated or exc.name != "pypdf":
        raise
    from importlib.util import find_spec
    if find_spec("pypdf") is not None:
        raise
    raise SystemExit("Missing optional package-local PDF dependency: pypdf") from None

if sys.flags.isolated:
    if __name__ == "__main__":
        from _portable_skill import bind
        bind(__file__)

from portable_safety import PortablePathError, resolve_inside


def main():
    if len(sys.argv) != 2:
        print("Usage: check_fillable_fields.py [input pdf]", file=sys.stderr)
        raise SystemExit(1)
    try:
        path = resolve_inside(sys.argv[1], must_exist=True, kind="file")
    except (FileNotFoundError, PortablePathError) as e:
        print(f"Error: {e}", file=sys.stderr)
        raise SystemExit(1)
    reader = PdfReader(str(path))
    if reader.get_fields():
        print("This PDF has fillable form fields")
    else:
        print("This PDF does not have fillable form fields; you will need to visually determine where to enter data")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
