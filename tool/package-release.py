#!/usr/bin/env python3
"""Build and verify a customer release ZIP from a clean, hydrated checkout."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import time
import zipfile


CHUNK = 1024 * 1024
LFS_HEADER = b"version https://git-lfs.github.com/spec/v1"
RUNTIME_FILES = {
    "codex.exe", "codex-code-mode-host.exe", "codex-command-runner.exe",
    "codex-windows-sandbox-setup.exe", "codex-package.json", "codex-path/rg.exe",
}
STATE_ROOTS = {
    "tmp", "cache", "logs", "sqlite", "appdata", "localappdata", "programdata",
    "home-runtime", "work", "login_json", ".codex", ".agents",
}
PLACEHOLDERS = {".keep", ".gitkeep"}
HOME_SOURCE_FILES = {
    "home/.agents/plugins/marketplace.json",
    "home/rules/default.rules",
}
# Match only audited first-party development paths. In particular, do not
# remove files named "test" or "docs" from pinned third-party runtime packages:
# those can be imported by tools or covered by their integrity manifests.
DEVELOPMENT_DIRECTORIES = {
    "tests/": "Project regression tests; run from the source checkout.",
    ".github/": "Repository automation and CI configuration.",
    "ci/": "CI receipts and diagnostics; not customer payload.",
    "Version_History/AI account format conversion/test/":
        "Converter development audits, regression tests and synthetic fixtures.",
}
DEVELOPMENT_FILES = {
    ".gitignore": "Git checkout configuration.",
    ".gitattributes": "Git checkout and LFS configuration.",
    ".ac-trigger": "Windows acceptance trigger; not customer payload.",
    "DEVELOPMENT.md": "Development evidence; not customer documentation.",
    "DEVELOPMENT-history-through-08ce8f92.md": "Archived development evidence; not customer documentation.",
    "tool/release-httpx-inputs.py": "Fixed-wheel release resolver; run from the source checkout.",
    "tool/package-release.py": "Release builder; run from the source checkout.",
    "tool/httpx-build-inputs.json": "Fixed wheel build-input specification; generated runtime manifest is shipped.",
}


def ordinary(path: Path, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Linked/reparse path refused: " + str(path))
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Expected an ordinary directory: " + str(path))
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected a single-link ordinary file: " + str(path))
    return info


def check_root(root: Path) -> None:
    for ancestor in (*reversed(root.parents), root):
        ordinary(ancestor, directory=True)


def safe_name(name: str) -> None:
    parts = name.split("/")
    if not name or "\\" in name or PurePosixPath(name).is_absolute():
        raise ValueError("Invalid archive path.")
    for part in parts:
        if (not part or part in (".", "..") or part.lower() == ".git"
                or part.endswith((" ", ".")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
                or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", part)):
            raise ValueError("Path is not portable to Windows: " + name)
    lowered = [part.lower() for part in parts]
    if lowered[0] in {"env.local.ps1", ".codex-portable.instance.lock", ".codex-browser.instance.lock"}:
        raise ValueError("Private runtime state cannot be released: " + name)
    if lowered[0] in STATE_ROOTS and lowered[-1] not in PLACEHOLDERS:
        raise ValueError("Private runtime state cannot be released: " + name)
    if lowered[0] == "home" and not (
        len(parts) > 2 and lowered[1] in {"skills", "plugins"}
        or len(parts) == 2 and lowered[1] in PLACEHOLDERS
        or name in HOME_SOURCE_FILES
    ):
        raise ValueError("Private home state cannot be released: " + name)


def package_file(root: Path, name: str) -> Path:
    safe_name(name)  # Reject sensitive names before any filesystem access.
    cursor = root
    for part in name.split("/")[:-1]:
        cursor /= part
        ordinary(cursor, directory=True)
    path = root / name
    info = ordinary(path)
    if name.split("/")[0].lower() in STATE_ROOTS and info.st_size:
        raise ValueError("Runtime directory placeholders must be empty: " + name)
    return path


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)


def unique_windows_names(names: list[str]) -> None:
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("Case-colliding archive paths are not supported on Windows.")


def clean_checkout(root: Path) -> tuple[str, int, list[str]]:
    check_root(root)
    ordinary(root / ".git", directory=True)
    commit = git(root, "rev-parse", "HEAD").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("Cannot determine the source commit.")
    names = []
    for record in git(root, "ls-tree", "-rz", "--full-tree", "HEAD").split(b"\0"):
        if not record:
            continue
        header, raw_name = record.split(b"\t", 1)
        mode, kind, _ = header.split()
        name = raw_name.decode("utf-8")
        safe_name(name)
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError("Links and submodules cannot be released: " + name)
        names.append(name)
    unique_windows_names(names)
    # Validate index names before asking Git to inspect working files. Never scan
    # untracked files, including local credentials and user work directories.
    for record in git(root, "ls-files", "-v", "-z").split(b"\0"):
        if record:
            flag, name = record[:1], record[2:].decode("utf-8")
            safe_name(name)
            if flag != b"H":
                raise ValueError("Release requires a normal, fully checked-out Git index.")
    for name in names:
        with package_file(root, name).open("rb") as stream:
            if stream.read(128).startswith(LFS_HEADER):
                raise ValueError("Unhydrated Git LFS pointer: " + name)
    if git(root, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("Commit tracked changes before building a release.")
    timestamp = int(git(root, "show", "-s", "--format=%ct", "HEAD"))
    return commit, timestamp, sorted(names)


def customer_files(names: list[str]) -> tuple[list[str], dict[str, str]]:
    """Select customer files without weakening validation of the source tree."""
    unique_windows_names(names)
    included = []
    excluded = {}
    exact = {path.casefold(): reason for path, reason in DEVELOPMENT_FILES.items()}
    prefixes = {path.casefold(): reason for path, reason in DEVELOPMENT_DIRECTORIES.items()}
    for name in sorted(names):
        safe_name(name)
        folded = name.casefold()
        reason = exact.get(folded)
        if reason is None:
            reason = next((reason for prefix, reason in prefixes.items()
                           if folded.startswith(prefix)), None)
        if reason is None:
            included.append(name)
        else:
            excluded[name] = reason
    return included, excluded


def digest_stream(stream) -> str:
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(CHUNK), b""):
        digest.update(block)
    return digest.hexdigest()


def runtime_identity(root: Path, names: list[str]) -> dict:
    manifest_path = package_file(root, "tool/runtime-manifest.json")
    if manifest_path.stat().st_size > CHUNK:
        raise ValueError("Runtime manifest is unexpectedly large.")
    raw = manifest_path.read_bytes()
    manifest = json.loads(raw)
    if (manifest.get("target") != "x86_64-pc-windows-msvc"
            or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", manifest.get("version", ""))
            or set(manifest.get("files", {})) != RUNTIME_FILES):
        raise ValueError("Unexpected portable runtime layout or identity.")
    launcher = package_file(root, "run-codex.ps1").read_text(encoding="utf-8-sig")
    pinned = re.search(r'\$ExpectedRuntimeManifestSha256\s*=\s*"([0-9a-fA-F]{64})"', launcher)
    if not pinned or pinned[1].lower() != hashlib.sha256(raw).hexdigest():
        raise ValueError("Launcher and runtime manifest identities differ.")
    for name, record in manifest["files"].items():
        if name not in names:
            raise ValueError("Runtime file is not committed: " + name)
        path = package_file(root, name)
        with path.open("rb") as stream:
            if digest_stream(stream) != record.get("sha256"):
                raise ValueError("Runtime file is missing, altered or an LFS pointer: " + name)
            if name.endswith((".exe", ".dll")):
                stream.seek(0)
                if stream.read(2) != b"MZ":
                    raise ValueError("Runtime file is not a native Windows binary: " + name)
                stream.seek(0x3C)
                offset = struct.unpack("<I", stream.read(4))[0]
                stream.seek(offset)
                if stream.read(6) != b"PE\0\0\x64\x86":
                    raise ValueError("Runtime file is not Windows x64: " + name)
    metadata = json.loads(package_file(root, "codex-package.json").read_bytes())
    if any(metadata.get(key) != value for key, value in {
        "version": manifest["version"], "target": manifest["target"],
        "entrypoint": "codex.exe", "resourcesDir": "codex-resources", "pathDir": "codex-path",
    }.items()):
        raise ValueError("Codex package metadata does not match the release layout.")
    if "execServer" in metadata or "codex-exec-server.exe" in names:
        raise ValueError("Standalone exec server is not part of this local-only portable package.")
    ordinary(root / "codex-resources", directory=True)
    return manifest


def browser_identity(root: Path, names: list[str]) -> dict:
    required = {"tool/automation/install-browser.py", "tool/automation/browser-manifest.json",
                "tool/automation/versions.json"}
    if not required.issubset(names):
        raise ValueError("Browser identity and verifier must be committed.")
    versions = json.loads(package_file(root, "tool/automation/versions.json").read_bytes())
    if (versions["browser"].get("payloadBundled") is not True or
            versions["browser"].get("payloadManifest") != "browser-manifest.json"):
        raise ValueError("Customer releases require the pinned browser payload.")
    # Share the installer's strict official-source, inventory and PE checks.
    verifier = package_file(root, "tool/automation/install-browser.py")
    spec = importlib.util.spec_from_file_location("portable_browser_verifier", verifier)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    manifest, prefix = module.load_manifest(root)
    for name in manifest["files"]:
        safe_name(name)
    # A clean customer ZIP must contain exactly one physical payload, and
    # cannot accidentally ship the old deep browser tree as a second copy.
    tracked_payload = {name for name in names
                       if name.casefold().startswith((prefix.casefold(), "tool/automation/browsers/"))}
    if tracked_payload != set(manifest["files"]):
        raise ValueError("Committed browser inventory differs from the pinned manifest.")
    module.verify_payload(root, manifest)
    return manifest


def verify_zip(archive: Path, files: dict) -> None:
    ordinary(archive)
    with zipfile.ZipFile(archive) as zipped:
        if zipped.namelist() != ["Codex/" + name for name in files]:
            raise ValueError("Archive member list differs from the release input.")
        for name, expected in files.items():
            info = zipped.getinfo("Codex/" + name)
            if info.file_size != expected["size"]:
                raise ValueError("Archive member size differs: " + name)
            with zipped.open(info) as stream:
                if digest_stream(stream) != expected["sha256"]:
                    raise ValueError("Archive member digest differs: " + name)
            # Reading through EOF also checks zipfile's CRC validation.


def ocr_distribution_identity(root: Path, names: list[str]) -> dict | None:
    """The native course OCR payload requires its exact committed notice closure."""
    lockname = "tool/automation/course/ocr-native-lock.json"
    prefix = "tool/automation/course/ocr-native/"
    notices = "tool/licenses/course-ocr/"
    native = {n for n in names if n.startswith(prefix)}
    bundled_notices = {n for n in names if n.startswith(notices)}
    if lockname not in names:
        if native or bundled_notices:
            raise ValueError("Native OCR lock missing.")
        return None
    lock_path = package_file(root, lockname)
    if lock_path.stat().st_size > 4096:
        raise ValueError("Native OCR lock size.")
    lock = json.loads(lock_path.read_bytes())
    if (lock.get("format"), lock.get("engine"), lock.get("modelLanguage")) != (1, "tesseract-5.5.4", "chi_sim"):
        raise ValueError("Native OCR lock identity.")
    if lock.get("distributionQualified") is False:
        if native or bundled_notices or lock.get("exe") is not None:
            raise ValueError("Native OCR redistribution is not qualified.")
        return None
    def identity(name, want, maximum=32 * CHUNK):
        path = package_file(root, name)
        if (not isinstance(want, dict) or type(want.get("size")) is not int
                or not 0 < want["size"] <= maximum
                or not re.fullmatch(r"[0-9a-f]{64}", want.get("sha256", ""))
                or path.stat().st_size != want["size"]):
            raise ValueError("Native OCR identity: " + name)
        with path.open("rb") as f:
            if digest_stream(f) != want["sha256"]:
                raise ValueError("Native OCR digest: " + name)
    model = {"size": 2469156, "sha256": "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730"}
    config = {"size": 22, "sha256": "59d079bb75d8b3d7c839a3564580cb559e362c93a9d70f234e421c0c3e767e04"}
    manifest_name = notices + "manifest.json"
    if (lock.get("distributionQualified") is not True
            or lock.get("evidence") != manifest_name
            or native != {prefix+"bin/tesseract.exe", prefix+"tessdata/chi_sim.traineddata", prefix+"tessdata/configs/tsv"}
            or manifest_name not in bundled_notices):
        raise ValueError("Native OCR qualified inventory.")
    identity(prefix+"bin/tesseract.exe", lock.get("exe"))
    identity(prefix+"tessdata/chi_sim.traineddata", model)
    identity(prefix+"tessdata/configs/tsv", config)
    identity(manifest_name, lock.get("noticeManifest"), 2 * CHUNK)
    proof = json.loads(package_file(root, manifest_name).read_bytes())
    required = {"source-map.json", "source-notices.txt", "source-proof.json", "README.txt",
                "upstream/zlib/LICENSE", "upstream/png/LICENSE", "upstream/png/LICENSES/MIT.txt",
                "upstream/png/LICENSES/MIT-0.txt", "upstream/lept/leptonica-license.txt",
                "upstream/tess/LICENSE", "upstream/model/LICENSE", "upstream/llvm/libcxx/LICENSE.TXT",
                "upstream/llvm/libcxxabi/LICENSE.TXT", "upstream/llvm/libunwind/LICENSE.TXT",
                "upstream/llvm/compiler-rt/LICENSE.TXT", "upstream/llvm/libcxx/CREDITS.TXT",
                "upstream/llvm/libcxxabi/CREDITS.TXT", "upstream/llvm/compiler-rt/CREDITS.TXT",
                "upstream/mingw/COPYING", "upstream/mingw/DISCLAIMER.PD", "upstream/mingw/AUTHORS",
                "upstream/mingw/COPYING.MinGW-w64-runtime/COPYING.MinGW-w64-runtime.txt"}
    docs = proof.get("noticeFiles", {})
    if (proof.get("format") != 1 or proof.get("distributionQualified") is not True
            or proof.get("reviewedSourceRun") != 45764713894 or proof.get("linkedNameCount") != 407
            or proof.get("sourceMapGitBlob") != "45c0fe7dc7265a0a2b7d78dbd2aba1b4c592e573"
            or proof.get("unresolved") != [] or proof.get("runtime") != lock["exe"]
            or proof.get("model") != model or proof.get("config") != config
            or not isinstance(docs, dict) or not required <= set(docs)
            or bundled_notices != {manifest_name} | {notices+n for n in docs}):
        raise ValueError("Native OCR notice qualification is incomplete.")
    for name, expected in docs.items():
        identity(notices+name, expected, 16 * CHUNK)
    raw = package_file(root, notices+"source-map.json").read_bytes()
    blob = hashlib.sha1(b"blob "+str(len(raw)).encode("ascii")+b"\0"+raw, usedforsecurity=False).hexdigest()
    if blob != proof["sourceMapGitBlob"]:
        raise ValueError("Native OCR reviewed object map changed.")
    source_proof = json.loads(package_file(root, notices+"source-proof.json").read_bytes())
    if (source_proof.get("source_map_git_blob") != blob or source_proof.get("linked_names") != 407
            or source_proof.get("unresolved") != [] or source_proof.get("exe") != lock["exe"]
            or source_proof.get("source_notice_review_passed") is not True
            or source_proof.get("actual_link_matches_review") is not True):
        raise ValueError("Native OCR source/link proof mismatch.")
    return {"engine": lock["engine"], "exe": lock["exe"], "notice_manifest": lock["noticeManifest"]}


def validate_release_tag(codex_version: str, version: str | None) -> str:
    # Only omission selects the existing default; an explicit empty tag is invalid.
    if version is None:
        version = "v" + codex_version + "-portable.1"
    label = re.fullmatch(
        r"v(?P<codex>(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2})"
        r"-portable\.(?P<revision>[1-9][0-9]*)", version)
    if label is None or label.group("codex") != codex_version:
        raise ValueError("Release tag must match bundled Codex version and vX.Y.Z-portable.N format.")
    return version


HTTPX_BUILD_SPEC = "tool/httpx-build-inputs.json"


def independent_shell_preflight(root, source_names, commit):
    """Existing Windows gate's pre-build check; no HTTPX or external downloads."""
    if (os.name != "nt" or os.environ.get("GITHUB_REPOSITORY") != "rileyaaa/Portable"
            or os.environ.get("GITHUB_REF") != "refs/heads/dev/portable-stable-rebuild"
            or os.environ.get("GITHUB_SHA") != commit):
        return None
    test = "tests/check_portable_shell_entries.py"
    needed = {"env.ps1", "tool/portable-adb.py", "tool/android/platform-tools/adb.exe",
              "tool/portable-process.ps1", "tool/automation/portable-automation.ps1",
              "tool/automation/start-powershell7.ps1"}
    needed |= {n for n in source_names if re.fullmatch(r"tool/python/[^/]+", n)}
    if not (needed | {test, "tool/python/python.exe"}) <= set(source_names):
        raise ValueError("Independent shell source fixture inputs absent.")
    scratch = root / "tmp"
    if not scratch.exists():
        scratch.mkdir()
    ordinary(scratch, True)
    import uuid
    owned = scratch / ("shell-entry-" + uuid.uuid4().hex)
    owned.mkdir()
    try:
        target = owned / "Relocated \u4fbf\u643a Portable"
        target.mkdir()
        for name in sorted(needed):
            src = package_file(root, name)
            dest = target / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            check_root(dest.parent)
            with src.open("rb") as a, dest.open("xb") as b:
                shutil.copyfileobj(a,b)
        runtime = target / "tmp" / "preflight-runtime"
        runtime.mkdir(parents=True)
        check_root(runtime)
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "SystemDrive", "ComSpec",
               "PATHEXT", "OS", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS")
               if k in os.environ}
        env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
        for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
                  "PROGRAMDATA", "ALLUSERSPROFILE", "PUBLIC", "XDG_CONFIG_HOME",
                  "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
            env[k] = str(runtime)
        env["PSModuleAnalysisCachePath"] = str(runtime / "module-cache")
        env["POWERSHELL_TELEMETRY_OPTOUT"] = "1"
        result = subprocess.run([str(target/"tool/python/python.exe"),"-I","-B",
                    str(package_file(root,test)),str(target),str(owned)],
                    cwd=target, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                    timeout=600, check=False)
        # The source check produces only fixed diagnostic rows.
        rows = result.stdout.decode("utf-8","replace").splitlines()
        if result.returncode:
            print(json.dumps({"independent_shell_source_preflight":rows,"exit":result.returncode},ensure_ascii=True))
            raise ValueError("Independent Windows shell preflight failed.")
        return rows
    finally:
        check_root(owned)
        shutil.rmtree(owned)


def httpx_build_helper(root, source_names, commit):
    if HTTPX_BUILD_SPEC not in source_names:
        return None
    helper_name = "tool/release-httpx-inputs.py"
    if helper_name not in source_names:
        raise ValueError("HTTPX build resolver must be committed.")
    helper = package_file(root, helper_name)
    # The resolver uses assertions for strict archive/metadata validation.
    import sys
    if sys.flags.optimize:
        raise ValueError("HTTPX wheel validation cannot run optimized.")
    import runpy
    functions = runpy.run_path(str(helper))
    functions["validate_build_inputs"](root, source_names, commit, lambda *args: git(root, *args))
    return functions


def checked_overlay_names(names, additions, old_paths):
    """Permit only the exact reviewed dependency roots and two lock files."""
    site = "tool/python/Lib/site-packages/"
    old_dirs = tuple(site + n + "/" for n in ("httpx", "httpx-0.28.1.dist-info",
                                               "rich", "rich-15.0.0.dist-info"))
    new_dirs = tuple(site + n + "/" for n in ("httpx", "httpx-0.29.0.dist-info",
                                               "rich", "rich-14.3.4.dist-info",
                                               "click", "click-8.5.1.dist-info"))
    locks = {"tool/python-packages.in.txt", "tool/python-packages.lock.txt"}
    manifest = "tool/httpx-cli-manifest.json"
    source = set(names)
    if (old_paths != {p for p in source if p.startswith(old_dirs)}
            or not old_paths or not locks <= source or not (locks | {manifest}) <= additions.keys()
            or any(p not in locks | {manifest} and not p.startswith(new_dirs) for p in additions)
            or (source & additions.keys()) - old_paths - locks
            or manifest in source):
        raise ValueError("Unexpected HTTPX overlay scope.")
    new = sorted((source - old_paths) | additions.keys())
    unique_windows_names(new)
    for name in new:
        safe_name(name)
    return new


def prepare_fixed_wheel_stage(root, source_names, commit, names, httpx, stage, wheel_dir=None):
    """Use exactly the production build overlay and its offline byte replay."""
    source_customer_names = set(names)
    stage.mkdir()
    acquisition = stage / "acquisition"
    acquisition.mkdir()
    # The CLI caller expects stdout to be exactly JSON. Keep fixed wheel
    # verification diagnostics in the release manifest, not native stderr.
    import contextlib
    import io
    verification = io.StringIO()
    with contextlib.redirect_stdout(verification):
        overlay, removed, changed = httpx["release_overlay"](
            root, source_names, commit, lambda *args: git(root, *args), acquisition, wheel_dir)
    # Reuse only the three already-verified wheel files for an offline
    # reconstruction. This does not create a second ZIP or download.
    offline = stage / "offline-wheels"
    offline.mkdir()
    for wheel in httpx["vendor_input_identity"]()["wheels"]:
        name = wheel["name"] + "-" + wheel["version"] + "-py3-none-any.whl"
        with (offline / name).open("xb") as stream:
            stream.write((acquisition / name).read_bytes())
    replay = stage / "offline-replay"
    replay.mkdir()
    with contextlib.redirect_stdout(verification):
        offline_result = httpx["release_overlay"](
            root, source_names, commit, lambda *args: git(root, *args), replay, offline)
    if offline_result != (overlay, removed, changed):
        raise ValueError("Offline wheel reconstruction differs from build input.")
    names = checked_overlay_names(names, overlay, removed)
    payload = stage / "payload"
    payload.mkdir()
    for name, data in sorted(overlay.items()):
        target = payload / name
        parent = payload
        for part in name.split("/")[:-1]:
            parent = parent / part
            try:
                ordinary(parent, directory=True)
            except FileNotFoundError:
                parent.mkdir()
            ordinary(parent, directory=True)
        with target.open("xb") as stream:
            stream.write(data)
        if package_file(payload, name).read_bytes() != data:
            raise ValueError("Derived wheel member changed: " + name)
    build_inputs = {"specification": httpx["vendor_input_identity"](),
                    "specification_sha256": hashlib.sha256(
                        package_file(root, HTTPX_BUILD_SPEC).read_bytes()).hexdigest(),
                    "offline_reconstruction": "identical-derived-bytes",
                    "source_customer_file_count": len(source_customer_names),
                    "removed_source_members": sorted(removed),
                    "changed_source_members": sorted(changed),
                    "verification": verification.getvalue().splitlines(),
                    "derived_members": {n: httpx["identity"](v) for n, v in sorted(overlay.items())}}
    return names, payload, overlay, removed, build_inputs


def independent_httpx_after_shell_failure(root, source_names, names, commit):
    # The frozen workflow stops before creating a ZIP on a shell-preflight
    # failure. Independently exercise the actual production wheel stage here;
    # never mask that failure or represent this staging as a customer ZIP.
    owned = None
    try:
        httpx = httpx_build_helper(root, source_names, commit)
        if httpx is None:
            print("HTTPX_INDEPENDENT_STAGE=NOT_RUN no-fixed-inputs", flush=True)
            return
        scratch = root / "tmp"
        try:
            ordinary(scratch, directory=True)
        except FileNotFoundError:
            scratch.mkdir()
        check_root(scratch)
        owned = Path(tempfile.mkdtemp(prefix="httpx-preflight-", dir=scratch))
        _, _, _, _, metadata = prepare_fixed_wheel_stage(
            root, source_names, commit, names, httpx, owned / "fixed-wheel-stage")
        if clean_checkout(root)[0] != commit:
            raise ValueError("Source checkout changed during independent stage.")
        # No raw exception messages or machine paths. Counts refer to the
        # actual, exact production stage, not a mocked or historical wheel run.
        check_root(owned)
        shutil.rmtree(owned)
        owned = None
        print("HTTPX_INDEPENDENT_STAGE=PASS fixed_wheels="+str(len(metadata["specification"]["wheels"]))+
              " changed="+str(len(metadata["changed_source_members"]))+
              " offline=identical-derived-bytes customer_zip=NOT_RUN cleanup=PASS", flush=True)
    except Exception as error:
        print("HTTPX_INDEPENDENT_STAGE=FAIL kind="+type(error).__name__+" customer_zip=NOT_RUN", flush=True)
    finally:
        if owned is not None:
            check_root(owned)
            shutil.rmtree(owned)


def independent_preflights(root, source_names, names, commit):
    rows = None
    try:
        if "tests/check_portable_shell_entries.py" in source_names:
            rows = independent_shell_preflight(root, source_names, commit)
    except (OSError, ValueError, AssertionError, subprocess.SubprocessError):
        # A failed independent check is still fatal; even a secondary staging
        # or cleanup failure may not silently turn the package check green.
        independent_httpx_after_shell_failure(root, source_names, names, commit)
        raise
    httpx_build_helper(root, source_names, commit)
    return rows


def build_release(root: Path, version: str | None = None, wheel_dir: Path | None = None) -> dict:
    # Validate every tracked input, including excluded development files, before
    # filtering. Exclusion must not hide linked paths, private state or LFS stubs.
    commit, timestamp, source_names = clean_checkout(root)
    names, excluded = customer_files(source_names)
    source_customer_names = set(names)
    ocr_identity = ocr_distribution_identity(root, names)
    manifest = runtime_identity(root, names)
    browser = browser_identity(root, names)
    version = validate_release_tag(manifest["version"], version)
    httpx = httpx_build_helper(root, source_names, commit)
    if wheel_dir is not None:
        if httpx is None:
            raise ValueError("No fixed-wheel build specification in this source.")
        wheel_dir = Path(os.path.abspath(wheel_dir))
        if not wheel_dir.is_relative_to(root / "tmp") or wheel_dir == root / "tmp":
            raise ValueError("Offline wheels must be in a dedicated package tmp directory.")
        check_root(wheel_dir)
    scratch = root / "tmp"
    try:
        ordinary(scratch, directory=True)
    except FileNotFoundError:
        scratch.mkdir()
    output = Path(tempfile.mkdtemp(prefix="release-", dir=scratch))
    try:
        stem = f"Codex-Portable-{version}-windows-x64"
        archive = output / (stem + ".zip")
        files = {}
        overlay = {}
        removed = set()
        build_inputs = None
        stage = output / "fixed-wheel-stage"
        if httpx is not None:
            names, payload, overlay, removed, build_inputs = prepare_fixed_wheel_stage(
                root, source_names, commit, names, httpx, stage, wheel_dir)
        stamp = time.gmtime(max(315532800, min(timestamp, 4354819199)))[:6]
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
            for name in names:
                path = package_file(payload if name in overlay else root, name)
                before = path.stat()
                digest = hashlib.sha256()
                info = zipfile.ZipInfo("Codex/" + name, date_time=stamp)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                with path.open("rb") as source:
                    first = source.read(CHUNK)
                    if first.startswith(LFS_HEADER):
                        raise ValueError("Unhydrated Git LFS pointer: " + name)
                    with zipped.open(info, "w", force_zip64=True) as destination:
                        block = first
                        while block:
                            destination.write(block)
                            digest.update(block)
                            block = source.read(CHUNK)
                after = ordinary(path)
                if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                        after.st_ino, after.st_size, after.st_mtime_ns):
                    raise ValueError("Source file changed while packaging: " + name)
                files[name] = {"size": before.st_size, "sha256": digest.hexdigest()}
        if clean_checkout(root)[0] != commit:
            raise ValueError("Source checkout changed while packaging.")
        verify_zip(archive, files)
        if build_inputs is not None:
            if set(files) != (source_customer_names - removed) | overlay.keys():
                raise ValueError("ZIP member accounting differs from approved overlay.")
            if any(files[n] != record for n, record in build_inputs["derived_members"].items()):
                raise ValueError("ZIP wheel overlay identity differs from staging.")
            shutil.rmtree(stage)
        metadata = {
            "format": 1, "source_commit": commit, "release_version": version,
            "package_kind": "customer", "source_file_count": len(source_names),
            "excluded_file_count": len(excluded), "excluded_files": excluded,
            "codex_version": manifest["version"],
            "browser_version": browser["browserVersion"], "browser_revision": browser["revision"],
            "browser_archive_sha256": browser["archive"]["sha256"],
            "target": manifest["target"], "archive": archive.name, "file_count": len(files),
            "uncompressed_bytes": sum(record["size"] for record in files.values()),
            "files": files,
            "course_ocr": ocr_identity,
        }
        if build_inputs is not None:
            metadata["httpx_build_inputs"] = build_inputs
        metadata_path = output / "release-manifest.json"
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        hashes = {}
        for path in (archive, metadata_path):
            with path.open("rb") as stream:
                hashes[path.name] = digest_stream(stream)
        checksum = output / "SHA256SUMS"
        checksum.write_text("".join(f"{digest}  {name}\n" for name, digest in hashes.items()), encoding="ascii")
        return {"output_dir": str(output), "archive": str(archive), "manifest": str(metadata_path),
                "checksums": str(checksum), "source_commit": commit, "file_count": len(files),
                "source_file_count": len(source_names), "excluded_file_count": len(excluded),
                "uncompressed_bytes": metadata["uncompressed_bytes"], "archive_bytes": archive.stat().st_size,
                "archive_sha256": hashes[archive.name]}
    except BaseException:
        # This private directory was created above; never clean shared tmp/user data.
        shutil.rmtree(output)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check committed inputs without creating an archive")
    parser.add_argument("--version", help="release tag, for example v0.164.0-portable.1 (specify for official releases)")
    parser.add_argument("--wheel-dir", type=Path, help="offline exact wheel input directory below package tmp (build only)")
    args = parser.parse_args()
    root = Path(os.path.abspath(__file__)).parent.parent
    if args.check:
        commit, _, source_names = clean_checkout(root)
        names, excluded = customer_files(source_names)
        ocr_distribution_identity(root, names)
        manifest = runtime_identity(root, names)
        browser = browser_identity(root, names)
        validate_release_tag(manifest["version"], args.version)
        if args.wheel_dir is not None:
            raise ValueError("--wheel-dir is for the build, not source-only --check.")
        rows = independent_preflights(root, source_names, names, commit)
        result = {"source_commit": commit, "codex_version": manifest["version"],
                  "browser_version": browser["browserVersion"],
                  "file_count": len(names), "source_file_count": len(source_names),
                  "excluded_file_count": len(excluded)}
        if rows is not None:
            result["independent_shell_source_preflight"] = rows
        print(json.dumps(result))
    else:
        # ASCII JSON remains parseable through Windows legacy-codepage pipes;
        # JSON readers recover the original Unicode path from escaped strings.
        print(json.dumps(build_release(root, args.version, args.wheel_dir), ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, AssertionError, struct.error, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        raise SystemExit("Release packaging failed: " + str(error))
