"""Recheck the downloaded artifact against the build and the per-member manifest."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import zipfile

base = Path(os.environ["RUNNER_TEMP"])
folder = base / "readback"
names = {"release-manifest.json", "SHA256SUMS"}
if {p.name for p in folder.iterdir()} != names:
    raise ValueError("Unexpected artifact contents")
for name in names:
    with (folder / name).open("rb") as f, (Path(os.environ["BUILT"]) / name).open("rb") as original:
        if hashlib.file_digest(f, "sha256").digest() != hashlib.file_digest(original, "sha256").digest():
            raise ValueError("Artifact round-trip failed for " + name)
m = json.loads((folder / "release-manifest.json").read_text(encoding="utf-8"))
if m["source_commit"] != os.environ["GITHUB_SHA"] or m["package_kind"] != "development":
    raise ValueError("Artifact identity mismatch")
archive = folder / "AI-Portable-r1-windows-x64.zip"
if m["antigravity"]["delivery"] != "bundled":
    raise ValueError("Google CLI must be present on first launch")
shutil.copyfile(Path(os.environ["BUILT"]) / archive.name, archive)
with archive.open("rb") as stream:
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
if f"{digest}  {archive.name}" not in (folder / "SHA256SUMS").read_text().splitlines():
    raise ValueError("Local ZIP differs from published checksum")
runpy.run_path("tool/package-release.py")["verify_zip"](
    archive, m["files"], codex_version=m["codex_version"], ai_development=True)
dest = base / "移动 测试"
dest.mkdir()
with zipfile.ZipFile(archive) as z:
    z.extractall(dest)
with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as f:
    print("AI_ROOT=" + str(dest / "AI-Portable"), file=f)
print("PASS readback and extracted members", len(m["files"]))
