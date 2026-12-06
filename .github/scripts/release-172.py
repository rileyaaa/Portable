#!/usr/bin/env python3
"""Read-only exact-tree, ZIP and native preflight for the approved 0.172.0 r4 source."""
import argparse
import hashlib
import importlib.util
import json
import importlib.metadata
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import zipfile
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
# One release identity for the reviewed integration and formal main run.
TAG = "v0.172.0-portable.4"
ARCHIVE = "Codex-Portable-" + TAG + "-windows-x64.zip"
R3_BASE = "4c4b221fa0151ec37d7ed1a8c0e0216a70f0928b"
R4_BASE = "70807cb328bdf3173c1441c9f9cc62a55fa18688"
BASE = "1e249dfe4c16e717ebc114d02fb248f0c8fe2363"
R2 = "5a884575089e5a730abe229cd2588020bb948802"
MAIN_RETIREMENTS = (
    "d6d2a465c61a851127a3645de6939ebd18acf2d2",
    "ddd0941cd71c586caf19300ae3a551bb66ac760a",
    "8c528c259bdd4dc9a666378d15fd49930fe7d1df",
    R3_BASE,
)
FORBIDDEN_BLOB = "943d57b05f8d913382ff094300d8d59bb15d8493"
FIXED_OBJECTS = {
    "tool/bin/rg.exe": "391714d2a8658f6bc5edddc36c55347fce41b580",
    "tool/node/node.exe": "9bc2b5ab4c033292c1c418d727cdd186163a7eac",
    "tool/node/node_modules/npm": "b473eb75c621a74ad8709c91d6c4b2eae5f9ac10",
    "tool/node/portable-npm.js": "a15d1106b846c6b67a8c50115c0ba54fb1e7d318",
    "tool/licenses/ripgrep": "1dcd1892fae479c5f9cdbd0dd1409af76d756318",
    "codex-path/rg.exe": "752f2a6f41267511d635499c69e3a081eee674d2",
    "tool/runtime-manifest.json": "c3677d5962ec02f0c6d755d775052d0d907c2a06",
}
FIXED_LFS = {
    "tool/bin/rg.exe": ("a140ac0ec5346e6aa59e13bdb09f001237632bafcede54c13b885e08efcecf64", 4074496),
    "tool/node/node.exe": ("14c768f33959dd5678c37be4d8c31784f6821dedd3b7fe49831858d6d1345623", 99791176),
    "codex-path/rg.exe": ("14231169855ec5205cf5a1b6f1db358ff4aed4247c86b69ce8aae647c77f6680", 4218880),
}
REMOVED_CONTROLS = frozenset((
    ".ac-trigger", ".ac-import", "ci/r3-receipt.json",
    ".github/workflows/tool-upgrade-r3.yml", ".github/workflows/import-r3-once.yml",
    ".github/maintenance/r3-inputs.json", ".github/maintenance/r3-validate.py",
    ".github/maintenance/r3-import.py", ".github/maintenance/r3-import-record.json",
    ".github/maintenance/r3-lfs-correct.py", ".github/maintenance/r3-lfs-record.json",
    "tests/check_r3_native_batch.py",
))
HARNESS = (
    "test_launcher_smoke.ps1", "test_browser_smoke.ps1",
    "check_browser_mcp_stdio.py", "check_codex_browser_mcp.py",
    "check_release_httpx_cli.py", "test_npm_entrypoints.ps1",
    "test_portable_npm.js", "test_course_policy.js", "test_course_ocr.js",
    "check_r3_course.py", "ocr_synthetic_glyphs.json", "check_ssh_protocol.py",
    "check_codex_tool_discovery.py", "r3_native_argv.py", "check_browser_isolation.py",
    "test_r4_safety.ps1", "winps_temp_observation.py", "winps_temp_observer.cs",
)
POINTER = re.compile(rb"version https://git-lfs.github.com/spec/v1\n"
                     rb"oid sha256:([0-9a-f]{64})\nsize (0|[1-9][0-9]*)\n")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def file_identity(path):
    size = path.stat().st_size
    git = hashlib.sha1(b"blob " + str(size).encode("ascii") + b"\0")
    sha = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            git.update(block)
            sha.update(block)
            total += len(block)
    require(total == size and path.stat().st_size == size, "File changed while hashing")
    return git.hexdigest(), {"size": size, "sha256": sha.hexdigest()}


def verify_identity(path, oid, read_pointer):
    blob, actual = file_identity(path)
    if blob == oid:
        with path.open("rb") as stream:
            require(not stream.read(128).startswith(b"version https://git-lfs.github.com/spec/v1"),
                    "Unhydrated LFS pointer: " + path.name)
        return actual, False
    pointer = read_pointer(oid)
    match = POINTER.fullmatch(pointer)
    require(match is not None, "Tracked bytes differ from Git blob: " + path.name)
    require(hashlib.sha1(b"blob " + str(len(pointer)).encode("ascii") + b"\0" + pointer).hexdigest() == oid,
            "LFS pointer Git identity mismatch")
    require(actual == {"sha256": match[1].decode("ascii"), "size": int(match[2])},
            "Hydrated LFS payload differs from pointer: " + path.name)
    return actual, True


def release_module():
    spec = importlib.util.spec_from_file_location("portable_release", ROOT / "tool/package-release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def approved_release_scope(expected):
    return (os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("GITHUB_REPOSITORY") == "rileyaaa/Portable" and
            (os.environ.get("GITHUB_REF"), os.environ.get("GITHUB_EVENT_NAME")) in (
                ("refs/heads/dev/portable-0.172.0-r4-repack6", "push"),
                ("refs/heads/main", "workflow_dispatch")) and
            os.environ.get("GITHUB_SHA") == expected)


def squash_tree(release, expected):
    def git(*args):
        return release.git(ROOT, *args)

    require(git("rev-parse", "HEAD").decode().strip() == expected, "Squash source SHA mismatch")
    require(git("rev-list", "--parents", "-n", "1", expected).decode().split() == [expected, BASE],
            "Expected a single squash parent equal to the reviewed main base")
    require(git("rev-list", "--first-parent", "--reverse", R2 + ".." + R3_BASE).decode().split()
            == list(MAIN_RETIREMENTS), "Post-r2 main history differs")
    require(git("rev-list", "--parents", "-n", "1", R4_BASE).decode().split() == [R4_BASE, R3_BASE],
            "Published r3 ancestry mismatch")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        require(approved_release_scope(expected), "Exact r4 integration or main dispatch source required")
    names = {name.decode("utf-8") for name in git("ls-tree", "-r", "--name-only", "-z", expected).split(b"\0") if name}
    require(not REMOVED_CONTROLS.intersection(names) and not any(n.startswith("ci/") for n in names),
            "Retired dev-only controls entered integration")
    require({"tests/" + name for name in HARNESS + ("test_local_env_atomic.ps1", "test_release_publish_guard.ps1")}
            <= names, "Required standalone regression source missing")
    require({".github/workflows/release.yml"} == {n for n in names if n.startswith(".github/workflows/")},
            "Unexpected workflow in integration")
    for path, oid in FIXED_OBJECTS.items():
        require(git("rev-parse", expected + ":" + path).decode().strip() == oid, "Fixed Git object differs: " + path)
    for path, (digest, size) in FIXED_LFS.items():
        expected_pointer = ("version https://git-lfs.github.com/spec/v1\n"
                            "oid sha256:" + digest + "\nsize " + str(size) + "\n").encode("ascii")
        require(git("show", expected + ":" + path) == expected_pointer, "Noncanonical fixed LFS pointer: " + path)
        attributes = git("check-attr", "-z", "filter", "diff", "merge", "text", "--", path).split(b"\0")
        require(attributes == sum(([path.encode(), key, value] for key, value in
                                   ((b"filter", b"lfs"), (b"diff", b"lfs"), (b"merge", b"lfs"), (b"text", b"unset"))), []) + [b""],
                "Fixed LFS attributes differ: " + path)
    history = git("rev-list", "--objects", expected)
    require(all(row.split(b" ", 1)[0] != FORBIDDEN_BLOB.encode() for row in history.splitlines()),
            "Forbidden old ordinary rg blob is reachable")
    print("SQUASH_TREE=PASS source=" + expected + " parent=" + BASE +
          " post_r2_commits=4 fixed_lfs=3 forbidden_blob_unreachable=true", flush=True)


def source_inventory(release, expected):
    commit, _, names = release.clean_checkout(ROOT)
    require(commit == expected and re.fullmatch("[0-9a-f]{40}", commit), "Source SHA mismatch")
    tree = {}
    for row in release.git(ROOT, "ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
        if row:
            header, path = row.split(b"\t", 1)
            mode, kind, oid = header.split()
            require(kind == b"blob" and mode in (b"100644", b"100755"), "Nonordinary source member")
            tree[path.decode("utf-8")] = oid.decode("ascii")
    require(set(tree) == set(names), "Git source inventory mismatch")

    def pointer(oid):
        size = int(release.git(ROOT, "cat-file", "-s", oid))
        require(0 < size <= 256, "Non-LFS Git blob bytes differ")
        return release.git(ROOT, "cat-file", "blob", oid)

    records = {}
    lfs = 0
    for name in names:
        records[name], hydrated = verify_identity(release.package_file(ROOT, name), tree[name], pointer)
        lfs += int(hydrated)
    require(lfs > 0 and release.clean_checkout(ROOT)[0] == expected, "Source changed or no LFS payloads")
    print("EXACT_SOURCE=PASS files=" + str(len(records)) + " hydrated_lfs=" + str(lfs), flush=True)
    return names, records


def source_dependencies(release, names, records):
    runtime = release.runtime_identity(ROOT, names)
    browser = release.browser_identity(ROOT, names)
    require(runtime["version"] == "0.172.0" and runtime["target"] == "x86_64-pc-windows-msvc",
            "Unexpected runtime pin")
    require(browser["browserVersion"] == "158.0.8127.88" and browser["revision"] == "1727472",
            "Unexpected browser pin")
    versions = json.loads((ROOT / "tool/automation/versions.json").read_bytes())
    require(versions["playwright"] == versions["playwrightMcp"] == "1.65.1"
            and versions["mcpImplementation"] == "playwright-core", "Unexpected Playwright pin")
    deps = json.loads((ROOT / "tool/automation/dependency-manifest.json").read_bytes())
    for name, sha in deps["files"].items():
        require(records[name]["sha256"] == sha, "Playwright dependency digest mismatch: " + name)
    for record in json.loads((ROOT / "tool/cli-versions.json").read_bytes())["tools"]:
        require(records[record["windows_path"]]["sha256"] == record["windows_sha256"],
                "CLI digest mismatch: " + record["name"])
    release.ocr_distribution_identity(ROOT, names)
    release.httpx_build_helper(ROOT, names, release.git(ROOT, "rev-parse", "HEAD").decode().strip())
    for path, (sha256, size) in FIXED_LFS.items():
        require(records[path] == {"sha256": sha256, "size": size}, "Hydrated fixed LFS differs: " + path)
    require(json.loads((ROOT / "tool/node/node_modules/npm/package.json").read_bytes())["version"] == "11.21.3",
            "Fixed npm version differs")
    print("FIXED_DEPENDENCY_IDENTITIES=PASS", flush=True)


def verify_sums(directory):
    archive = directory / ARCHIVE
    manifest = directory / "release-manifest.json"
    sums = directory / "SHA256SUMS"
    actual = {path.name: file_identity(path)[1] for path in (archive, manifest)}
    expected = "".join(actual[name]["sha256"] + "  " + name + "\n"
                       for name in (ARCHIVE, "release-manifest.json"))
    require(sums.read_bytes() in (expected.encode("ascii"), expected.replace("\n", "\r\n").encode("ascii")), "SHA256SUMS differs from actual assets")
    return actual


def archive_audit(release, expected, directory):
    directory = directory.absolute()
    require(directory.is_relative_to(ROOT / "tmp") and directory != ROOT / "tmp", "Not an owned release directory")
    release.check_root(directory)
    for filename in (ARCHIVE, "release-manifest.json", "SHA256SUMS"):
        release.ordinary(directory / filename)
    names, records = source_inventory(release, expected)
    included, excluded = release.customer_files(names)
    metadata = json.loads((directory / "release-manifest.json").read_bytes())
    require(metadata["source_commit"] == expected and metadata["release_version"] == TAG
            and metadata["package_kind"] == "customer" and metadata["target"] == "x86_64-pc-windows-msvc"
            and metadata["codex_version"] == "0.172.0"
            and metadata["browser_version"] == "158.0.8127.88" and metadata["browser_revision"] == "1727472"
            and metadata["archive"] == ARCHIVE, "Manifest release identity mismatch")
    require(metadata["source_file_count"] == len(names) and metadata["excluded_files"] == excluded
            and metadata["excluded_file_count"] == len(excluded), "Excluded source accounting mismatch")
    build = metadata["httpx_build_inputs"]
    specification = ROOT / "tool/httpx-build-inputs.json"
    require(build["specification"] == json.loads(specification.read_bytes())
            and build["specification_sha256"] == records["tool/httpx-build-inputs.json"]["sha256"]
            and build["offline_reconstruction"] == "identical-derived-bytes"
            and build["source_customer_file_count"] == len(included)
            and len(set(build["changed_source_members"])) == 60, "Fixed-wheel build accounting mismatch")
    derived = build["derived_members"]
    removed = set(build["removed_source_members"])
    expected_names = release.checked_overlay_names(included, derived, removed)
    files = metadata["files"]
    require(set(files) == set(expected_names) and metadata["file_count"] == len(files)
            and metadata["uncompressed_bytes"] == sum(x["size"] for x in files.values()),
            "ZIP inventory or totals differ")
    require(not set(excluded).intersection(files), "Development content entered ZIP")
    for name, record in files.items():
        require(record == (derived[name] if name in derived else records[name]),
                "ZIP member differs from source/approved wheel staging: " + name)
    release.verify_zip(directory / ARCHIVE, files)
    assets = verify_sums(directory)
    print(json.dumps({"source_commit": expected, "file_count": len(files),
                      "archive_bytes": assets[ARCHIVE]["size"],
                      "archive_sha256": assets[ARCHIVE]["sha256"],
                      "manifest_sha256": assets["release-manifest.json"]["sha256"]}), flush=True)


def checked_release_directory(release, directory):
    require(directory.is_absolute() and directory.parent == ROOT / "tmp" and
            directory.name.startswith("release-"), "Not an owned release build directory")
    release.check_root(directory)
    return directory


def check_native_scope(release, expected, directory, root):
    require(os.name == "nt" and approved_release_scope(expected),
            "Only the authorized Windows release-preflight scope")
    checked_release_directory(release, directory)
    require(root.is_absolute() and root.name == "\u4fbf\u643a \u5305" and
            root.parent.parent == Path(os.environ["RUNNER_TEMP"]).absolute() and
            re.fullmatch("p-[0-9a-f]{8}", root.parent.name), "Not the fresh owned runner extraction")


def checked_manifest(directory, expected, zip_sha, manifest_sha):
    archive, manifest = directory / ARCHIVE, directory / "release-manifest.json"
    require(re.fullmatch("[0-9a-f]{64}", zip_sha or "") and
            re.fullmatch("[0-9a-f]{64}", manifest_sha or ""), "Missing verified ZIP/manifest identity")
    assets = verify_sums(directory)
    require(assets[ARCHIVE]["sha256"] == zip_sha and assets[manifest.name]["sha256"] == manifest_sha,
            "Verified ZIP or manifest changed")
    metadata = json.loads(manifest.read_bytes())
    require(metadata["source_commit"] == expected and metadata["release_version"] == TAG and
            metadata["package_kind"] == "customer" and metadata["archive"] == ARCHIVE and
            metadata["file_count"] == len(metadata["files"]) and metadata["files"],
            "Release manifest identity differs")
    return metadata


def relocate(release, expected, directory, root, zip_sha, manifest_sha):
    check_native_scope(release, expected, directory, root)
    release.check_root(root.parent.parent)
    require(not os.path.lexists(root.parent), "Relocation parent already exists")
    metadata = checked_manifest(directory, expected, zip_sha, manifest_sha)
    archive = directory / ARCHIVE
    release.verify_zip(archive, metadata["files"])
    with zipfile.ZipFile(archive) as zipped:
        require(all(not info.is_dir() and stat.S_IFMT(info.external_attr >> 16) == stat.S_IFREG
                    for info in zipped.infolist()), "Nonordinary archive member")
        root.parent.mkdir()
        zipped.extractall(root.parent)
    release.check_root(root.parent / "Codex")
    (root.parent / "Codex").rename(root)
    release.check_root(root)
    extracted(release, root, metadata["files"], exact=True)
    print("RELEASE_RELOCATION=PASS unicode_space=true zip=" + zip_sha, flush=True)


def extracted(release, root, files, exact):
    release.check_root(root)
    for name, record in files.items():
        require(file_identity(release.package_file(root, name))[1] == record, "Extracted member mismatch: " + name)
    if exact:
        actual = set()
        for path in root.rglob("*"):
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                release.ordinary(path, directory=True)
            else:
                release.ordinary(path)
                actual.add(path.relative_to(root).as_posix())
        require(actual == set(files), "Extracted inventory differs")
    print("EXTRACTED_MEMBERS=PASS exact=" + str(exact), flush=True)


def native_versions(release, expected, directory, root, zip_sha, manifest_sha):
    check_native_scope(release, expected, directory, root)
    require(os.path.normcase(str(Path(sys.executable).absolute())) ==
            os.path.normcase(str(root / "tool/python/python.exe")), "Use extracted package Python")
    require(sys.version_info[:3] == (3, 14, 10), "Python version differs")
    metadata = checked_manifest(directory, expected, zip_sha, manifest_sha)
    files = metadata["files"]
    runtime = root / "tmp"
    runtime.mkdir(exist_ok=True)
    release.check_root(runtime)
    rows = []
    with tempfile.TemporaryDirectory(prefix="release-versions-", dir=runtime) as scratch:
        cwd = Path(scratch)
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "SystemDrive", "ComSpec", "PATHEXT", "OS") if k in os.environ}
        env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PUBLIC", "TEMP", "TMP", "TMPDIR",
                    "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "COREPACK_HOME"):
            env[key] = scratch
        env["COREPACK_ENABLE_NETWORK"] = "0"
        env["NPM_CONFIG_OFFLINE"] = "true"

        def hashed(rel):
            path = release.package_file(root, rel)
            record = file_identity(path)[1]
            require(record == files[rel], "Native executable/script differs from verified ZIP: " + rel)
            return record["sha256"]

        def run(rel, *args, expected=0):
            executable = release.package_file(root, rel)
            hashed(rel)
            p = subprocess.run([str(executable), *args], cwd=cwd, env=env, capture_output=True, timeout=60)
            require(p.returncode == expected, "Native version/probe failed: " + rel)
            return p.stdout.decode("utf-8", "strict").strip()

        node, wrapper = "tool/node/node.exe", "tool/node/portable-npm.js"
        npm_cli = "tool/node/node_modules/npm/bin/npm-cli.js"
        for name, path, version, command in (
                ("Node", node, "26.14.0", (node, "--version")),
                ("npm", wrapper, "11.21.3", (node, wrapper, "npm", "--version")),
                ("ripgrep", "tool/bin/rg.exe", "16.0.0", ("tool/bin/rg.exe", "--version")),
                ("Codex ripgrep", "codex-path/rg.exe", "15.2.0", ("codex-path/rg.exe", "--version"))):
            # The npm row binds both actually executed interpreter/guard and
            # the guarded CLI loaded by the fixed npm wrapper.
            args = tuple(str(root / a) if a == wrapper else a for a in command[1:])
            output = run(command[0], *args)
            first = output.splitlines()[0] if output else ""
            wanted = "v" + version if name == "Node" else version if name == "npm" else "ripgrep " + version
            if name.endswith("ripgrep"):
                first = first.split(" (rev ", 1)[0]
            require(first == wanted, "Native tool version differs: " + name)
            row = {"name": name, "path": path, "version": version, "sha256": hashed(path), "argv": list(command)}
            if name == "npm":
                row.update(executable=node, executable_sha256=hashed(node),
                           cli_path=npm_cli, cli_sha256=hashed(npm_cli))
            else:
                sha256, size = FIXED_LFS[path]
                require(files[path] == {"sha256": sha256, "size": size}, "Fixed native executable identity differs")
            rows.append(row)
            print("RELEASE_NATIVE_TOOL=" + json.dumps(row, sort_keys=True), flush=True)
        for path, args, wanted in (
                ("tool/bin/fd.exe", ("--version",), "fd 10.5.2"),
                ("tool/bin/jq.exe", ("--version",), "jq-1.8.2"),
                (node, (str(root / wrapper), "corepack", "--version"), "0.35.0")):
            require(run(path, *args).splitlines()[0] == wanted, "Retained native tool version differs")
        probe = cwd / "probe.txt"
        probe.write_bytes(b"portable-release-needle\nother\n")
        rg = "tool/bin/rg.exe"
        require(run(rg, "--no-config", "--fixed-strings", "portable-release-needle", str(probe)) ==
                "portable-release-needle", "rg positive search differs")
        require(run(rg, "--no-config", "--fixed-strings", "absent-release-needle", str(probe), expected=1) ==
                "", "rg negative search differs")
    for name, version in {"httpx": "0.29.0", "rich": "14.3.4", "click": "8.5.1", "paramiko": "5.1.0"}.items():
        require(importlib.metadata.version(name) == version, "Extracted Python dependency differs: " + name)
    with (directory / "native-tools.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(rows, out, ensure_ascii=True, sort_keys=True)
        out.write("\n")
    print("RELEASE_NATIVE_VERSIONS=PASS; ADB_NATIVE=NOT_RUN", flush=True)


def native_suite(release, expected, directory, root, zip_sha, manifest_sha):
    check_native_scope(release, expected, directory, root)
    require(os.path.normcase(str(Path(sys.executable).absolute())) ==
            os.path.normcase(str(root / "tool/python/python.exe")), "Use extracted package Python")
    metadata = checked_manifest(directory, expected, zip_sha, manifest_sha)
    extracted(release, root, metadata["files"], exact=True)
    tests = root / "tests"
    tests.mkdir()
    for name in HARNESS:
        source = release.package_file(ROOT, "tests/" + name)
        target = tests / name
        shutil.copyfile(source, target)
        require(file_identity(source)[1] == file_identity(target)[1], "Regression harness differs")
    spec = importlib.util.spec_from_file_location("check_browser_isolation", tests / "check_browser_isolation.py")
    browser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(browser)
    browser.self_test()
    # This is the exact relocated customer ZIP plus independently copied
    # test-only harness. The successful diagnostic run is not a release
    # receipt: the live browser cleaner contract must execute here.
    temp_contract = browser.load_temp_contract()
    py, node = root / "tool/python/python.exe", root / "tool/node/node.exe"
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # Same existing bounded host observer and controls; no new process or
    # file-event attribution. The browser CLI builds its own fresh controls.
    versions = [py, "-I", "-B", Path(__file__).absolute(), "native-tools",
                "--source", expected, "--directory", directory, "--root", root,
                "--zip-sha256", zip_sha, "--manifest-sha256", manifest_sha]
    groups = [("versions", versions), ("npm-config", [node, "--test", tests / "test_portable_npm.js"]),
              ("control-python-idle", [py, "-I", "-B", "-c", "import time; time.sleep(2)"]),
              browser.winps_readonly_control(ps),
              ("npm-corepack-entries", [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tests / "test_npm_entrypoints.ps1"])]
    groups += [(name, [node, tests / name]) for name in ("test_course_policy.js", "test_course_ocr.js")]
    groups += [(name, [py, "-I", "-B", tests / name]) for name in
               ("check_ssh_protocol.py", "check_r3_course.py", "check_release_httpx_cli.py")]
    groups += [("test_launcher_smoke.ps1", [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                          tests / "test_launcher_smoke.ps1"])]
    groups += [(name, [py, "-I", "-B", tests / name]) for name in
               ("check_browser_mcp_stdio.py", "check_codex_browser_mcp.py")]
    groups += [("native-env-" + mode, [py, "-I", "-B", tests / "check_codex_tool_discovery.py", mode])
               for mode in ("normal", "unknown")]
    groups += [("r4-safety", [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                              tests / "test_r4_safety.ps1"])]
    failures = browser.run_groups(groups)
    temp_receipts = []
    launch = None
    try:
        # Capture real host roots from this ORIGINAL environment before
        # starting the isolated Python observer; retain the exact WinPS
        # trust and shell path observations from the existing Actions shell.
        launch_env, launch = temp_contract.prepare_release_launch(browser, expected, zip_sha)
        with subprocess.Popen([str(py), "-I", "-B", str(tests / "check_browser_isolation.py"),
                               "--owned-extraction"], cwd=root, env=launch_env,
                              stdout=subprocess.PIPE, shell=False) as standalone:
            for line in standalone.stdout:
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
                if line.startswith(b"R4_RELEASE_TEMP_GATE="):
                    temp_receipts.append(json.loads(line[len(b"R4_RELEASE_TEMP_GATE="):]))
            if standalone.wait():
                failures.append("browser-isolation-standalone")
        wanted = ("passed", "setup_pass", "comparison_pass", "same_engine",
                  "same_environment", "same_inputs", "same_plan")
        if (len(temp_receipts) != 1
                or any(temp_receipts[0].get(key) is not True for key in wanted)
                or temp_receipts[0].get("source") != expected
                or temp_receipts[0].get("zip_sha256") != zip_sha
                or temp_receipts[0].get("host_change_exemption") is not False):
            failures.append("release-cleaner-temp-receipt")
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError, KeyError) as error:
        print("RELEASE_CLEANER_TEMP_UNRESOLVED=" + type(error).__name__, flush=True)
        failures.append("browser-isolation-standalone")
    finally:
        if launch is not None:
            try:
                browser.cleanup_smoke_host(*launch)
            except (OSError, ValueError):
                failures.append("release-observer-launch-cleanup")
    print("RELEASE_NATIVE_FAILURES=" + json.dumps(failures), flush=True)
    # Keep post-run artifact and member checks even on test failures.
    extracted(release, root, metadata["files"], exact=False)
    checked_manifest(directory, expected, zip_sha, manifest_sha)
    require(release.clean_checkout(ROOT)[0] == expected, "Source changed during native checks")
    require(not failures, "Native release preflight failed")
    rows = json.loads((directory / "native-tools.json").read_bytes())
    require([row["name"] for row in rows] == ["Node", "npm", "ripgrep", "Codex ripgrep"] and
            all(row["sha256"] == metadata["files"][row["path"]]["sha256"] for row in rows) and
            rows[1]["cli_sha256"] == metadata["files"][rows[1]["cli_path"]]["sha256"] and
            rows[1]["executable_sha256"] == metadata["files"][rows[1]["executable"]]["sha256"],
            "Native tools receipt incomplete or differs from manifest")
    receipt = {"scope": "Windows x64 preflight; no release/tag mutation",
               "source_commit": expected, "parent": BASE, "release_version": TAG,
               "run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"],
               "zip_sha256": zip_sha, "manifest_sha256": manifest_sha,
               "file_count": metadata["file_count"], "archive_bytes": (directory / ARCHIVE).stat().st_size,
               "native_tools": rows, "native_failures": [],
               "standalone_browser": "PASS", "extracted_original_members": "PASS",
               "release_cleaner_temp": temp_receipts[0],
               "source_and_artifact_identity": "PASS",
               "boundaries": {"default_ps7": "UNRESOLVED", "native_adb": "NOT_RUN",
                              "interactive_node_repl": "NOT_RUN", "writer_attribution": "NOT_ESTABLISHED"}}
    with (directory / "preflight-receipt.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(receipt, out, indent=2, ensure_ascii=True, sort_keys=True)
        out.write("\n")
    print("RELEASE_NATIVE_PREFLIGHT=PASS source=" + expected + " zip=" + zip_sha, flush=True)


class IdentityTests(unittest.TestCase):
    def test_ordinary_and_tampered_blob(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "file"
            p.write_bytes(b"verified")
            oid = hashlib.sha1(b"blob 8\0verified").hexdigest()
            self.assertFalse(verify_identity(p, oid, lambda _: self.fail("unexpected pointer"))[1])
            p.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                verify_identity(p, oid, lambda _: b"verified")

    def test_lfs_bytes_pointer_and_wrong_size(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "file"
            p.write_bytes(b"payload")
            pointer = ("version https://git-lfs.github.com/spec/v1\noid sha256:"
                       + hashlib.sha256(b"payload").hexdigest() + "\nsize 7\n").encode()
            oid = hashlib.sha1(b"blob " + str(len(pointer)).encode() + b"\0" + pointer).hexdigest()
            self.assertTrue(verify_identity(p, oid, lambda _: pointer)[1])
            p.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                verify_identity(p, oid, lambda _: pointer)
            p.write_bytes(pointer)
            with self.assertRaises(ValueError):
                verify_identity(p, oid, lambda _: pointer)

    def test_asset_sums_reject_changed_zip(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            (d / ARCHIVE).write_bytes(b"zip")
            (d / "release-manifest.json").write_bytes(b"manifest")
            (d / "SHA256SUMS").write_bytes(
                (hashlib.sha256(b"zip").hexdigest() + "  " + ARCHIVE + "\n"
                 + hashlib.sha256(b"manifest").hexdigest() + "  release-manifest.json\n").encode())
            verify_sums(d)
            (d / ARCHIVE).write_bytes(b"bad")
            with self.assertRaises(ValueError):
                verify_sums(d)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("tree", "source", "archive", "relocate", "native-tools", "native-suite", "self-test"))
    parser.add_argument("--source")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--zip-sha256")
    parser.add_argument("--manifest-sha256")
    args = parser.parse_args()
    if args.mode == "self-test":
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(IdentityTests))
        raise SystemExit(0 if result.wasSuccessful() else 1)
    require(args.source is not None and re.fullmatch("[0-9a-f]{40}", args.source), "Missing fixed source SHA")
    require(not sys.flags.optimize, "Assertions must be enabled")
    release = release_module()
    if args.mode == "tree":
        squash_tree(release, args.source)
    elif args.mode == "source":
        squash_tree(release, args.source)
        names, records = source_inventory(release, args.source)
        source_dependencies(release, names, records)
    elif args.mode == "archive":
        require(args.directory is not None, "Missing archive directory")
        archive_audit(release, args.source, args.directory)
    else:
        require(args.directory is not None and args.root is not None, "Missing native preflight paths")
        function = {"relocate": relocate, "native-tools": native_versions, "native-suite": native_suite}[args.mode]
        function(release, args.source, args.directory, args.root, args.zip_sha256, args.manifest_sha256)


if __name__ == "__main__":
    main()
