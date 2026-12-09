"""Validation-only prepare/replay for the pinned Portable candidate.

Never use a user's workstation. This has no upload, tag, release or ref-update path.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
from urllib.parse import urlsplit
from zipfile import ZipFile

REPO = "https://github.com/rileyaaa/Portable.git"
BASE = "77728c897cec05e6025a8912ca32ab9528322ed0"
SOURCE = "f18f95f6c73110017309a72d65a5fa7cf2fbffe1"
TREE = "9f749b953c413ee49a523088b3939c692f8fc88d"
BUNDLE = "a9bc4408ee8d836d1a1a598eac3e35a6900fd40500e568d5c824bdcd05f41031"
WANTED_MEMBERS = "0078b1222b878027c75319f5ad6354e0c885f42295d66a8f71dc5ee8b3f0d9f7"
RUNTIME_SHA = "d573b2f9ccf380d05a1628b2e17c991230e7efa7064c6899c98653c019a51886"
RUNTIME_URL = ("https://github.com/openai/codex/releases/download/rust-v0.175.0/"
               "codex-package-x86_64-pc-windows-msvc.tar.gz")
TEST_FILES = (
    "check_codex_tool_discovery.py", "check_codex_browser_mcp.py",
    "check_browser_mcp_stdio.py", "r3_native_argv.py", "check_ssh_protocol.py",
    "check_candidate_windows_trace.py", "test_cleanup_partial_failure.ps1",
    "test_isolation_link_boundaries.ps1", "test_portable_npm.js", "check_r3_course.py",
    "test_npm_entrypoints.ps1", "check_release_httpx_cli.py", "ocr_synthetic_glyphs.json",
)


def run(args, *, cwd=None, capture=False, env=None):
    return subprocess.run([str(a) for a in args], cwd=cwd, check=True, env=env,
                          stdout=subprocess.PIPE if capture else None).stdout


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def materialize_git_lfs(repo, git, env, generated):
    # Cache the locally reconstructed official bytes through LFS and prove
    # they produce the exact committed pointer, not a different object.
    for rel, data in generated.items():
        expected = run([*git, "show", "HEAD:" + rel], capture=True, env=env)
        stored = subprocess.run([*map(str, git), "lfs", "clean", "--", rel],
                                input=data, check=True, stdout=subprocess.PIPE, env=env).stdout
        if stored != expected:
            raise ValueError("Reconstructed Git LFS pointer differs")
    inventory = json.loads(run([*git,"lfs","ls-files","--json"],capture=True,env=env))["files"]
    if len(inventory) != 312 or len({i["name"] for i in inventory}) != len(inventory):
        raise ValueError("Unexpected pinned Git LFS inventory")
    for i in inventory:
        rel, h, n = i["name"], i["oid"], i["size"]
        if not (rel.startswith("b01/") or rel in generated or rel in {"tool/bin/rg.exe","tool/node/node.exe"}):
            raise ValueError("Unplanned Git LFS object")
        if i["oid_type"] != "sha256" or len(h) != 64 or not all(c in "0123456789abcdef" for c in h):
            raise ValueError("Invalid Git LFS object identifier")
        cached = repo/".git/lfs/objects"/h[:2]/h[2:4]/h
        if cached.stat().st_size != n or sha(cached) != h:
            raise ValueError("Locally cached Git LFS bytes differ")
    # All pinned data is already local; no hydration network fallback is needed.
    # Git (not a file copy or git lfs checkout) refreshes worktree/index stats.
    checkout_env = dict(env)
    checkout_env.pop("GIT_LFS_SKIP_SMUDGE", None)
    run([*git, "-c", "lfs.url=file:///__portable_qa_lfs_cache_only__/", "checkout-index",
         "--force", "--index", "--all"], env=checkout_env)
    for i in inventory:
        path=repo/i["name"]
        if path.stat().st_size != i["size"] or sha(path) != i["oid"]:
            raise ValueError("Replayed materialized Git LFS data differs")
    if run([*git,"status","--porcelain","--untracked-files=no"],capture=True,env=checkout_env):
        raise ValueError("Exact replay left a dirty checkout")
    return len(inventory)


def download(url, dst, n, digest):
    host = urlsplit(url)
    if host.scheme != "https" or host.netloc not in {"github.com", "files.pythonhosted.org"}:
        raise ValueError("Noncanonical source")
    run(["curl.exe" if os.name == "nt" else "curl", "--proto", "=https",
         "--proto-redir", "=https", "--fail", "--silent", "--show-error",
         "--location", "--max-time", "180", "--max-filesize", str(n),
         "-o", dst, url])
    if dst.stat().st_size != n or sha(dst) != digest:
        raise ValueError("Pinned input size/digest differs")


def strict_extract(zipname, expected, stage):
    with ZipFile(zipname) as z:
        entries = z.infolist()
        if [i.filename for i in entries] != ["Codex/" + k for k in expected]:
            raise ValueError("ZIP inventory differs")
        for info in entries:
            path = stage / info.filename
            cur = path.resolve()
            if not cur.is_relative_to(stage.resolve()) or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("Unsafe ZIP member")
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as source, path.open("xb") as dest:
                shutil.copyfileobj(source, dest)
            k = info.filename.removeprefix("Codex/")
            if sha(path) != expected[k]["sha256"] or path.stat().st_size != expected[k]["size"]:
                raise ValueError("Fresh extraction differs")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--kit", type=Path, required=True)
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--check-controller", action="store_true")
    a = p.parse_args()
    kit = a.kit.resolve(strict=True)
    plan_path = kit/"runtime-plan.json"
    if sha(plan_path) != "157e42f14626bbe1252c69c098bc78f48226b58be2e2b7ef144bf44da840c1f2":
        raise ValueError("Official release metadata pin differs")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    encoded = b"".join((kit/"candidate.bundle.b64").read_bytes().split())
    bundle = base64.b64decode(encoded, validate=True)
    if hashlib.sha256(bundle).hexdigest() != BUNDLE:
        raise ValueError("Candidate Git bundle differs")
    if plan.get("version") != "0.175.0" or plan["archive"]["url"] != RUNTIME_URL \
            or plan["archive"]["sha256"] != RUNTIME_SHA or plan["archive"]["size"] != 198048919:
        raise ValueError("Official runtime plan differs")
    if a.check_controller:
        print("CONTROLLER_BUNDLE_AND_OFFICIAL_RUNTIME_PLAN=PASS")
        return
    stage = a.stage.absolute()
    stage.mkdir()
    if stage.resolve(strict=True) != stage or os.name != "nt" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Requires a fresh ordinary directory on an authorized hosted Windows runner")
    repo = stage / "source"
    repo.mkdir()
    bundle_file = stage / "inputs.bundle"
    bundle_file.write_bytes(bundle)
    git = ["git", "-C", repo, "-c", "core.autocrlf=false", "-c", "credential.helper="]
    environ = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1")
    run([*git, "init", "-q"],env=environ)
    run([*git, "config", "--local", "core.autocrlf", "false"],env=environ)
    run([*git, "remote", "add", "origin", REPO],env=environ)
    run([*git, "fetch", "--no-tags", "--depth=1", "origin", BASE],env=environ)
    run([*git, "bundle", "verify", bundle_file],env=environ)
    run([*git, "fetch", bundle_file, "HEAD"],env=environ)
    got = run([*git, "rev-parse", "FETCH_HEAD", "FETCH_HEAD^{tree}"], capture=True, env=environ)
    if got.decode("ascii").splitlines() != [SOURCE,TREE]:
        raise ValueError("Exact candidate Git identity differs")
    run([*git, "lfs", "install", "--local", "--force", "--skip-repo"],env=environ)
    run([*git, "checkout", "--detach", SOURCE],env=environ)
    run([*git, "lfs", "fetch", "origin", BASE, "--include=b01/**,tool/bin/rg.exe,tool/node/node.exe", "--exclude="],env=environ)
    archive = stage / "official-windows.tar.gz"
    download(RUNTIME_URL,archive,198048919,RUNTIME_SHA)
    tool = runpy.run_path(str(repo/".github/maintenance/01-upgrade-runtime.py"))
    files,*_ = tool["collect"](archive,plan)
    meta=json.loads((repo/"tool/runtime-manifest.json").read_text(encoding="utf-8"))
    if set(files)!=set(meta["files"]):
        raise ValueError("Runtime member selection differs")
    rebuilt = {}
    for rel,b in files.items():
        target=repo/rel
        if hashlib.sha256(b).hexdigest()!=meta["files"][rel]["sha256"]:
            raise ValueError("Runtime member bytes differ")
        if rel=="codex-package.json":
            if target.read_bytes()!=b:
                raise ValueError("Package metadata differs")
        else:
            rebuilt[rel]=b
    count=materialize_git_lfs(repo,git,environ,rebuilt)
    print("EXACT_LOCAL_GIT_LFS_MATERIALIZATION="+str(count))
    build_inputs=json.loads((repo/"tool/httpx-build-inputs.json").read_text(encoding="utf-8"))
    wheels=repo/"tmp/official-wheels-175"
    wheels.mkdir(parents=True,exist_ok=False)
    for w in build_inputs["wheels"]:
        download(w["url"],wheels/Path(urlsplit(w["url"]).path).name,w["size"],w["sha256"])
    executable=repo/"tool/python/python.exe"
    packer=repo/"tool/package-release.py"
    args=[executable,"-I","-B",packer,"--version","v0.175.0-portable.1","--wheel-dir",wheels]
    definitions=json.loads(run(args,cwd=repo,capture=True).decode("utf-8"))
    manifest=json.loads(Path(definitions["manifest"]).read_text(encoding="utf-8"))
    mapping=json.dumps(manifest["files"],sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
    if hashlib.sha256(mapping).hexdigest()!=WANTED_MEMBERS:
        raise ValueError("The candidate logical ZIP payload did not reproduce")
    target=stage/"Fresh \u4fbf\u643a Portable"
    target.mkdir()
    strict_extract(definitions["archive"],manifest["files"],target)
    package=target/"Codex"
    tests=package/"tests"
    tests.mkdir()
    for name in TEST_FILES:
        shutil.copyfile(repo/"tests"/name,tests/name)
    for name in ("resume-probe.py","tool-surface.py"):
        shutil.copyfile(kit/name,tests/name)
    receipt={"package":str(package),"exact_source":SOURCE,"exact_members":len(manifest["files"]),
             "members_sha256":WANTED_MEMBERS,"windows_checks":"NOT_RUN"}
    (stage/"prepared.json").write_text(json.dumps(receipt,ensure_ascii=True),encoding="utf-8")
    print("PINNED_WINDOWS_CANDIDATE_PREPARED members="+str(len(manifest["files"])))


if __name__=="__main__":
    main()

