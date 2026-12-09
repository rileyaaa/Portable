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
BASE = "51bbd151caf782b22011e3195737fc8ee5616ff2"
SOURCE = "fd88d36fa57496f8e53b509f11051bd3bb186507"
TREE = "6803d76f73dbc140fba0a016f2242559f3c632c4"
BUNDLE = "4a456d1eb0a54a10a4238b9e35d62589f9ada3cab3acbd03c415353f017ae5c3"
WANTED_MEMBERS = "ce57a25317666bd0460c9bfd0ec59ef871638a46c16bc616e1a74b383980fd51"
RUNTIME_SHA = "d573b2f9ccf380d05a1628b2e17c991230e7efa7064c6899c98653c019a51886"
RUNTIME_URL = ("https://github.com/openai/codex/releases/download/rust-v0.175.0/"
               "codex-package-x86_64-pc-windows-msvc.tar.gz")
EXPECTED_SOURCE_FILES = 9243
CONTROLLER_PINNED = {'fixture_install.py': 'dfeed406606c4f131bd95387f96f538a47b02c2ef6affc58f8a2b6f7d4e1fb97', 'fixture-pins.json': '91597a24cf750d08ed407e46b147c0ee544523f1675d5529869e64367d6b0161', 'direct_materialize.py': '8990c5c38da91393a0ff39ff0f2baf39faf4f55c8cf0079a31d4bd3d83bc0a38', 'direct-package.py': '808cc84d464a41e4eb5a9c6e0801a7c5984177db9e09cc152c2126cf60b25a57', 'capture-runner.py': '5f68bcb52057e5e640a10ccf89dff43dd3cb3db3d2282d8d6ecbae51146e8faa', 'collector-preflight.py': 'ca655f523e60371468563b3ee2b8d8934bca9ffb1feea33727f1edd4273872c8', 'collector-acquisition.py': 'abe27adfdc06722227da36414640725bd7041e29d96a69753ca0844a2bb29a24', 'winjob-fallback.py': 'edc40e35a58f2564dcebbaea8e5592a7b3c114be25ad8d657f09d02b94cfcd4c', 'harness_protocol.py': 'b9530abf7ab406c88e7b688860f1d7126856e488d59f4499c8af8c4e5b35771d', 'trace-scope.py': '13072d25cd6be7e554e0a60ba2f38b4be487a7f0c239eb5ec3d7393e7328f2ed', 'sanitize-receipts.py': 'e48cbd77d81060171527b3242f0e782647feab9497eb465f6d67027913f0e0f1'}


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


def verify_qa_controller(kit):
    for rel,digest in CONTROLLER_PINNED.items():
        path=kit/rel
        info=path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                or getattr(info,"st_file_attributes",0)&0x400 or info.st_size>196608 or sha(path)!=digest):
            raise ValueError("QA controller pin differs: "+rel)
    module=runpy.run_path(str(kit/"fixture_install.py"))
    manifest=json.loads((kit/"fixture-pins.json").read_bytes())
    tested={**manifest["fixture_files"],**{k:{"role":"harness","sha256":h} for k,h in manifest["reporting_files"].items()}}
    for rel,v in tested.items():
        if v["role"]=="source": continue
        if module["digest"](kit/rel)!=v["sha256"]:
            raise ValueError("QA fixture controller file differs: "+rel)
    return module,manifest

def install_test_fixtures(repo,kit,package,controller):
    module,manifest=controller
    return module["attach_to_extracted_package"](package,{"source":repo/"tests","legacy":kit,"harness":kit},manifest)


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
    controller=verify_qa_controller(kit)
    if a.check_controller:
        print("CONTROLLER_BUNDLE_OFFICIAL_RUNTIME_QA_PIN_SET=PASS")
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
    if len(source_inventory)!=EXPECTED_SOURCE_FILES or len(lfs_inventory)!=312:
        raise ValueError("Full source or LFS inventory differs")
    print("EXACT_LOCAL_GIT_LFS_MATERIALIZATION="+str(len(lfs_inventory)))
    build_inputs=json.loads((repo/"tool/httpx-build-inputs.json").read_text(encoding="utf-8"))
    wheels=repo/"tmp/official-wheels-175"
    wheels.mkdir(parents=True,exist_ok=False)
    for w in build_inputs["wheels"]:
        download(w["url"],wheels/Path(urlsplit(w["url"]).path).name,w["size"],w["sha256"])
    # Use only the runner's host Python until exact bytes are in place.
    materializer=runpy.run_path(str(kit/"direct-package.py"))
    target=stage/"Fresh \u4fbf\u643a Portable"
    package=target/"Codex"
    entries=materializer["materialize"](repo,stage,package,wheels)
    if len(entries)!=9138 or materializer["digest"](materializer["canonical"](entries))!=WANTED_MEMBERS:
        raise ValueError("same_member_candidate_mismatch")
    count=install_test_fixtures(repo,kit,package,controller)
    if count!=21: raise ValueError("Unexpected post-extraction fixture count")
    print("PINNED_TEST_FIXTURES_ATTACHED="+str(count))
    receipt={"package":str(package),"exact_source":SOURCE,"exact_members":len(entries),
             "members_sha256":WANTED_MEMBERS,"materialization":"fixed_same_members_without_compression","windows_checks":"NOT_RUN"}
    (stage/"prepared.json").write_text(json.dumps(receipt,ensure_ascii=True),encoding="utf-8")
    print("PINNED_WINDOWS_CANDIDATE_PREPARED members="+str(len(entries)))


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

