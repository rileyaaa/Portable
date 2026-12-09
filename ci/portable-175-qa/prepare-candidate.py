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


OPTIONAL_NATIVE_TEST_PINS = {
    "freeze_smoke.py": "e704cd54623b81c1aff00c44f9bb6c51e3fa1fe4c07b1f52db8acec1a3281d51",
    "offline_converter_smoke.cjs": "73d8183f67e1341a5c3a71eefe2bd2adf8c93f4203a382d099417232beb593dc"
}

def verify_optional_test_inputs(kit):
    for filename, digest in OPTIONAL_NATIVE_TEST_PINS.items():
        path=kit/filename
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 16000 or sha(path) != digest:
            raise ValueError("Optional native test input pin differs: "+filename)


def install_test_fixtures(repo, kit, package):
    verify_optional_test_inputs(kit)
    tests = package/"tests"
    tests.mkdir(exist_ok=False)
    for name in TEST_FILES:
        shutil.copyfile(repo/"tests"/name,tests/name)
    for name in ("resume-probe.py","tool-surface.py",*OPTIONAL_NATIVE_TEST_PINS):
        shutil.copyfile(kit/name,tests/name)
    verify_optional_test_inputs(tests)
    return len(TEST_FILES) + 2 + len(OPTIONAL_NATIVE_TEST_PINS)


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
    verify_optional_test_inputs(kit)
    if a.check_controller:
        print("CONTROLLER_BUNDLE_AND_OFFICIAL_RUNTIME_PLAN=PASS")
        return
    if os.name != "nt" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Requires an authorized disposable Windows runner")
    own_temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    run_id = os.environ["GITHUB_RUN_ID"]
    stage = a.stage.absolute()
    if not run_id.isdecimal() or stage != own_temp/("portable-175-qa-"+run_id):
        raise SystemExit("Requires this job's exact fresh runner stage")
    direct = runpy.run_path(str(Path(__file__).resolve(strict=True).with_name("direct_materialize.py")))
    direct["check_root"](own_temp)
    stage.mkdir(exist_ok=False)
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
    direct["configure_pinned_local_cache"](repo,git,environ)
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
    source_inventory, lfs_inventory = direct["stage_exact_tree"](repo,git,environ,rebuilt,TREE)
    print("EXACT_LOCAL_GIT_LFS_MATERIALIZATION="+str(len(lfs_inventory)))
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
    if (manifest["source_commit"]!=SOURCE or manifest["file_count"]!=9138
            or len(manifest["files"])!=9138 or hashlib.sha256(mapping).hexdigest()!=WANTED_MEMBERS):
        raise ValueError("The candidate logical ZIP payload did not reproduce")
    target=stage/"Fresh \u4fbf\u643a Portable"
    target.mkdir()
    strict_extract(definitions["archive"],manifest["files"],target)
    package=target/"Codex"
    count=install_test_fixtures(repo,kit,package)
    print("PINNED_TEST_FIXTURES_ATTACHED="+str(count))
    receipt={"package":str(package),"exact_source":SOURCE,"exact_members":len(manifest["files"]),
             "members_sha256":WANTED_MEMBERS,"windows_checks":"NOT_RUN"}
    (stage/"prepared.json").write_text(json.dumps(receipt,ensure_ascii=True),encoding="utf-8")
    print("PINNED_WINDOWS_CANDIDATE_PREPARED members="+str(len(manifest["files"])))


if __name__=="__main__":
    try:
        main()
    except Exception as e:
        if hasattr(e,"detail") and isinstance(e.detail,dict):
            raise SystemExit(str(e)) from None
        # Known preparation gate errors are safe; avoid raw Windows runner paths
        # from unexpected filesystem/runner failures.
        if type(e) is ValueError:
            raise SystemExit(str(e)) from None
        raise SystemExit("DIRECT_PREPARE_ABORT="+type(e).__name__) from None

