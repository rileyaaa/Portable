"""Seeded near/far bracket controls in a disposable staged Windows package."""
import os
from pathlib import Path
import re
import sys

if (os.name != "nt" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted"
        or os.environ.get("GITHUB_ACTIONS")!="true"):
    raise SystemExit(7)
root=Path(__file__).resolve(strict=True).parents[1]
own=root/"tmp"/"qa-trace-witness"
witness=Path(sys.argv[1]).absolute()
if witness.parent!=own or not re.fullmatch(
        r"(?:entrypoints|native-core|browser|documents-and-build|maintenance)-(?:leading|trailing)\.txt",witness.name):
    raise SystemExit(7)
for parent in reversed(own.parents):
    i=parent.lstat()
    if not parent.is_dir() or parent.is_symlink() or getattr(i,"st_file_attributes",0)&0x400:
        raise SystemExit(7)
own.mkdir(exist_ok=True)
i=own.lstat()
if not own.is_dir() or own.is_symlink() or getattr(i,"st_file_attributes",0)&0x400:
    raise SystemExit(7)
with witness.open("xb") as f:
    f.write(b"portable synthetic bracket witness")
