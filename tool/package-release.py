#!/usr/bin/env python3
"""Build and verify a Portable ZIP from a clean, hydrated checkout."""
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
import sys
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
    "home-runtime", "work", "login_json", ".codex", ".agents", "bin",
}
PLACEHOLDERS = {".keep", ".gitkeep"}
AI_PREFIX = "AI-Portable/"
AI_CODEX_VERSION = "0.177.3"
AI_REVISION = "r1"
AGY_MEMBER = "bin/agy.exe"
AGY_LOCK = "tool/antigravity-core.json"
AGY_PIN = {
    "version": "1.5.29",
    "url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/"
           "1.5.29-4984632496750592/windows-x64/cli_windows_x64.exe",
    "sha512": "63eefc00e67f8ccde8a0d24abcb1af4a6ebb275f81391ffd2d6393f67048e53"
              "68b4bcfa3fcf8eeb73ab219a8ca4ac03fc56eae12ac1154f2507805cc9a0bd4ab",
}
AI_REQUIRED = RUNTIME_FILES | {
    "启动AI.bat", "启动Codex-维护模式.bat", "run-ai.ps1", "run-codex.ps1",
    "run-antigravity.ps1", "env.ps1", "login-json.ps1", "login-json-http.py",
    AGY_LOCK, "tool/antigravity-core.ps1", "tool/install-antigravity.ps1", "tool/codex-manual-login.py",
    "tool/antigravity/menu.py", "tool/antigravity-skills.ps1", "tool/antigravity-skills.py",
    "tool/runtime-manifest.json", "tool/portable-process.ps1", "tool/python/python.exe",
    "tool/node/node.exe", "b01/chrome.exe", "README.md",
}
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
    ".ac-import": "Source import trigger; not customer payload.",
    "DEVELOPMENT.md": "Development evidence; not customer documentation.",
    "DEVELOPMENT-history-through-08ce8f92.md": "Archived development evidence; not customer documentation.",
    "tool/release-httpx-inputs.py": "Fixed-wheel release resolver; run from the source checkout.",
    "tool/package-release.py": "Release builder; run from the source checkout.",
    "tool/httpx-build-inputs.json": "Fixed wheel build-input specification; generated runtime manifest is shipped.",
}


# The audited .175 review cohort intentionally omits exactly this optional
# historical helper. Keep other releases and unversioned inventory unchanged.
CHERRY_LEGACY = "Version_History/AI_API_Get_Models_Cherry_Rules.bat"
CHERRY_EXCLUDED_CODEX_VERSION = "0.175.0"
CHERRY_EXCLUDED_REASON = "Legacy optional Cherry helper omitted from the reviewed 0.175 customer cohort."
REQUIRED_175_CUSTOMER_ENTRIES = RUNTIME_FILES | {
    "启动Codex.bat", "tool/portable-process.ps1", "tool/portable-extension-toml.py",
    "tool/python/python.exe", "login-json.ps1", "login-json-http.py",
    "tool/python/_portable_skill.py", "tool/python/python314._pth",
    "tool/runtime-manifest.json", "env.ps1", "run-codex.ps1",
    "Version_History/AI account format conversion/index.html",
    "Version_History/AI account format conversion/app/app.js",
    "Version_History/AI account format conversion/app/converter.js",
    "Version_History/AI account format conversion/app/style.css",
    "Version_History/YOLO mode专用包-env.ps1",
    "Version_History/YOLO mode专用包-run-codex.ps1",
    "tool/portable-adb.py", "tool/android/platform-tools/adb.exe",
}


def excludes_cherry_for_version(name: str, codex_version: str | None) -> bool:
    return codex_version == CHERRY_EXCLUDED_CODEX_VERSION and name.casefold() == CHERRY_LEGACY.casefold()


def require_versioned_customer_members(names, codex_version: str | None) -> None:
    if codex_version == CHERRY_EXCLUDED_CODEX_VERSION:
        missing = REQUIRED_175_CUSTOMER_ENTRIES - set(names)
        if missing:
            raise ValueError("Missing required 0.175 customer entries: " + ", ".join(sorted(missing)))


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
    if (lowered[0] in {"env.local.ps1", ".codex-portable.instance.lock", ".codex-browser.instance.lock",
                        ".antigravity.instance.lock", "antigravity", "home-api", ".gemini",
                        "gp.local.json", "antigravity.local.json"}
            or lowered[-1] == "agy.exe"):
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
    folded = {name.casefold() for name in names}
    if len(folded) != len(names):
        raise ValueError("Case-colliding archive paths are not supported on Windows.")
    # A case-sensitive checkout can store a file and a differently cased
    # directory at the same Windows path. Check every ancestor, in either order.
    for name in folded:
        parent = name.rpartition("/")[0]
        while parent:
            if parent in folded:
                raise ValueError("File/directory collision on Windows: " + parent)
            parent = parent.rpartition("/")[0]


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


def customer_files(names: list[str], *, codex_version: str | None = None) -> tuple[list[str], dict[str, str]]:
    """Select customer files without weakening validation of the source tree."""
    unique_windows_names(names)
    included = []
    excluded = {}
    exact = {path.casefold(): reason for path, reason in DEVELOPMENT_FILES.items()}
    prefixes = {path.casefold(): reason for path, reason in DEVELOPMENT_DIRECTORIES.items()}
    for name in sorted(names):
        safe_name(name)
        folded = name.casefold()
        reason = CHERRY_EXCLUDED_REASON if excludes_cherry_for_version(name, codex_version) else exact.get(folded)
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


def reject_development_archive_member(name: str, *, codex_version: str | None = None) -> None:
    # Independent archive boundary: never trust the selection/manifest to
    # exclude first-party automation, test controls or the .175 legacy helper.
    safe_name(name)
    if excludes_cherry_for_version(name, codex_version):
        raise ValueError("Legacy Cherry helper cannot be archived in the 0.175 customer cohort: " + name)
    folded = name.casefold()
    if (folded in {".ac-trigger", ".ac-import", "ci", ".github", "tests"}
            or folded.startswith(("ci/", ".github/", "tests/"))):
        raise ValueError("Development control cannot be archived: " + name)


def require_ai_members(names) -> None:
    members = set(names)
    missing = AI_REQUIRED - members
    if missing:
        raise ValueError("Missing AI Portable inputs: " + ", ".join(sorted(missing)))
    for name in members:
        safe_name(name)
        if name.casefold() in {"启动codex.bat", "启动antigravity.bat", "antigravity.exe"}:
            raise ValueError("Unexpected separate launcher in AI Portable: " + name)
    _, excluded = customer_files(list(members))
    if excluded:
        raise ValueError("Development control cannot be archived: " + min(excluded))


def verify_zip(archive: Path, files: dict, *, codex_version: str | None = None,
               ai_development: bool = False) -> None:
    ordinary(archive)
    unique_windows_names(list(files))
    require_versioned_customer_members(files, codex_version)
    prefix = AI_PREFIX if ai_development else "Codex/"
    if ai_development:
        if AGY_MEMBER not in files:
            raise ValueError("Missing bundled Google CLI")
        require_ai_members(set(files) - {AGY_MEMBER})
    for name in files:
        if ai_development and name == AGY_MEMBER:
            continue
        reject_development_archive_member(name, codex_version=codex_version)
    with zipfile.ZipFile(archive) as zipped:
        for member in zipped.namelist():
            if not member.startswith(prefix):
                raise ValueError("Unexpected archive root.")
            if ai_development and member == prefix + AGY_MEMBER:
                continue
            reject_development_archive_member(member[len(prefix):], codex_version=codex_version)
        if zipped.namelist() != [prefix + name for name in files]:
            raise ValueError("Archive member list differs from the release input.")
        for name, expected in files.items():
            info = zipped.getinfo(prefix + name)
            if info.file_size != expected["size"]:
                raise ValueError("Archive member size differs: " + name)
            with zipped.open(info) as stream:
                if digest_stream(stream) != expected["sha256"]:
                    raise ValueError("Archive member digest differs: " + name)
            if ai_development and name == AGY_MEMBER:
                with zipped.open(info) as stream:
                    if hashlib.file_digest(stream, "sha512").hexdigest() != AGY_PIN["sha512"]:
                        raise ValueError("Bundled Google CLI digest mismatch")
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
    if version is None:
        raise ValueError("Release version must be explicitly provided (--version).")
    label = re.fullmatch(
        r"v(?P<codex>(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2})"
        r"-portable\.(?P<revision>[1-9][0-9]*)", version)
    if label is None or label.group("codex") != codex_version:
        raise ValueError("Release tag must match bundled Codex version and vX.Y.Z-portable.N format.")
    return version


def release_inputs(root: Path, source_names: list[str], version: str, ai_development: bool = False):
    # Resolve the actual runtime and tag before applying the .175-only policy.
    # The legacy helper is not a runtime/browser/OCR dependency. Preserve the
    # unversioned selector for callers and the prior order of normal checks.
    names, excluded = customer_files(source_names)
    ocr = ocr_distribution_identity(root, names)
    manifest = runtime_identity(root, names)
    browser = browser_identity(root, names)
    if ai_development:
        if (version, manifest["version"]) != (AI_REVISION, AI_CODEX_VERSION):
            raise ValueError(f"AI Portable development requires revision {AI_REVISION} and Codex {AI_CODEX_VERSION}.")
        require_ai_members(names)
        if json.loads(package_file(root, AGY_LOCK).read_bytes()) != AGY_PIN:
            raise ValueError("Antigravity build input differs from the pinned Google identity.")
    else:
        if AGY_LOCK in names or "启动AI.bat" in names:
            raise ValueError("Build this unified checkout with --ai-development --version r1.")
        version = validate_release_tag(manifest["version"], version)
    if manifest["version"] == CHERRY_EXCLUDED_CODEX_VERSION:
        names, excluded = customer_files(source_names, codex_version=manifest["version"])
        require_versioned_customer_members(names, manifest["version"])
    return names, excluded, ocr, manifest, browser, version


HTTPX_BUILD_SPEC = "tool/httpx-build-inputs.json"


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


def build_release(root: Path, version: str, wheel_dir: Path | None = None, *,
                  ai_development: bool = False) -> dict:
    # Validate every tracked input, including excluded development files, before
    # filtering. Exclusion must not hide linked paths, private state or LFS stubs.
    commit, timestamp, source_names = clean_checkout(root)
    names, excluded, ocr_identity, manifest, browser, version = release_inputs(
        root, source_names, version, ai_development)
    if ai_development:
        # Never admit bin/ or untracked files to source selection. Only the exact
        # pinned Google object can enter as a separate, verified build input.
        ordinary(root / "bin", directory=True)
        google = root / AGY_MEMBER
        ordinary(google)
        with google.open("rb") as stream:
            if hashlib.file_digest(stream, "sha512").hexdigest() != AGY_PIN["sha512"]:
                raise ValueError("Google CLI build input digest mismatch")
    source_customer_names = set(names)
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
        product = "AI-Portable" if ai_development else "Codex-Portable"
        prefix = AI_PREFIX if ai_development else "Codex/"
        stem = f"{product}-{version}-windows-x64"
        archive = output / (stem + ".zip")
        files = {}
        overlay = {}
        removed = set()
        build_inputs = None
        stage = output / "fixed-wheel-stage"
        if httpx is not None:
            names, payload, overlay, removed, build_inputs = prepare_fixed_wheel_stage(
                root, source_names, commit, names, httpx, stage, wheel_dir)
        if ai_development:
            names = sorted([*names, AGY_MEMBER])
            source_customer_names.add(AGY_MEMBER)
            unique_windows_names(names)
        stamp = time.gmtime(max(315532800, min(timestamp, 4354819199)))[:6]
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
            for name in names:
                path = google if ai_development and name == AGY_MEMBER else package_file(
                    payload if name in overlay else root, name)
                before = ordinary(path)
                digest = hashlib.sha256()
                info = zipfile.ZipInfo(prefix + name, date_time=stamp)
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
        verify_zip(archive, files, codex_version=manifest["version"], ai_development=ai_development)
        if build_inputs is not None:
            if set(files) != (source_customer_names - removed) | overlay.keys():
                raise ValueError("ZIP member accounting differs from approved overlay.")
            if any(files[n] != record for n, record in build_inputs["derived_members"].items()):
                raise ValueError("ZIP wheel overlay identity differs from staging.")
            shutil.rmtree(stage)
        metadata = {
            "format": 1, "source_commit": commit, "release_version": version,
            "package_kind": "development" if ai_development else "customer", "source_file_count": len(source_names),
            "excluded_file_count": len(excluded), "excluded_files": excluded,
            "codex_version": manifest["version"],
            "browser_version": browser["browserVersion"], "browser_revision": browser["revision"],
            "browser_archive_sha256": browser["archive"]["sha256"],
            "target": manifest["target"], "archive": archive.name, "file_count": len(files),
            "uncompressed_bytes": sum(record["size"] for record in files.values()),
            "files": files,
            "course_ocr": ocr_identity,
        }
        if ai_development:
            metadata["product"] = "AI Portable"
            metadata["antigravity"] = {**AGY_PIN, "delivery": "bundled"}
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
    except BaseException as primary:
        # Preserve the build failure even if owned-directory cleanup fails.
        # Never clean shared tmp/user data or follow a substituted link.
        try:
            check_root(output)
            shutil.rmtree(output)
        except BaseException as cleanup_error:
            note = "Release build cleanup also failed: " + type(cleanup_error).__name__
            primary.add_note(note)
            print(note, file=sys.stderr, flush=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check committed inputs without creating an archive")
    parser.add_argument("--version", required=True, help="AI development revision r1 or explicit legacy Codex tag")
    parser.add_argument("--ai-development", action="store_true", help="build the unified AI Portable development ZIP")
    parser.add_argument("--wheel-dir", type=Path, help="offline exact wheel input directory below package tmp (build only)")
    args = parser.parse_args()
    root = Path(os.path.abspath(__file__)).parent.parent
    if args.check:
        commit, _, source_names = clean_checkout(root)
        names, excluded, _, manifest, browser, _ = release_inputs(root, source_names, args.version, args.ai_development)
        if args.wheel_dir is not None:
            raise ValueError("--wheel-dir is for the build, not source-only --check.")
        httpx_build_helper(root, source_names, commit)
        result = {"source_commit": commit, "codex_version": manifest["version"],
                  "browser_version": browser["browserVersion"],
                  "file_count": len(names), "source_file_count": len(source_names),
                  "excluded_file_count": len(excluded)}
        if args.ai_development:
            result.update(product="AI Portable", package_kind="development",
                          revision=AI_REVISION, antigravity_version=AGY_PIN["version"])
        print(json.dumps(result))
    else:
        # ASCII JSON remains parseable through Windows legacy-codepage pipes;
        # JSON readers recover the original Unicode path from escaped strings.
        print(json.dumps(build_release(root, args.version, args.wheel_dir,
                                       ai_development=args.ai_development), ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, AssertionError, struct.error, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        raise SystemExit("Release packaging failed: " + str(error))
