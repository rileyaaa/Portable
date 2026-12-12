#!/usr/bin/env python3
"""01: manually upgrade the pinned Windows x64 Codex runtime, fail closed.

No credentials are read from the portable package. This script neither pushes
commits nor creates releases. A maintainer must run offline/native checks,
review the bounded diff, then manually commit Git LFS payloads and publish.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tarfile
import urllib.request

TARGET = "x86_64-pc-windows-msvc"
LATEST_STABLE_API = "https://api.github.com/repos/openai/codex/releases/latest"
ARCHIVE = "codex-package-x86_64-pc-windows-msvc.tar.gz"
UPSTREAM = {
    "codex.exe": "bin/codex.exe",
    "codex-code-mode-host.exe": "bin/codex-code-mode-host.exe",
    "codex-command-runner.exe": "codex-resources/codex-command-runner.exe",
    "codex-windows-sandbox-setup.exe": "codex-resources/codex-windows-sandbox-setup.exe",
    "codex-path/rg.exe": "codex-path/rg.exe",
}
RAW_ASSETS = {
    "codex.exe": "codex-x86_64-pc-windows-msvc.exe",
    "codex-code-mode-host.exe": "codex-code-mode-host-x86_64-pc-windows-msvc.exe",
    "codex-command-runner.exe": "codex-command-runner-x86_64-pc-windows-msvc.exe",
    "codex-windows-sandbox-setup.exe": "codex-windows-sandbox-setup-x86_64-pc-windows-msvc.exe",
}
OPTIONAL_EXEC = "bin/codex-exec-server.exe"
# The canonical archive supplies these helpers under codex-resources/.
# Our portable layout RELOCATES their bytes into the root-level names.
# This is not an upstream duplicate-copy digest comparison.
ROOT_RELOCATIONS = {
    "codex-resources/codex-command-runner.exe": "codex-command-runner.exe",
    "codex-resources/codex-windows-sandbox-setup.exe": "codex-windows-sandbox-setup.exe",
}
MODE_LAUNCHERS = (
    "run-codex.ps1", "Version_History/常用模式专用包-run-codex.ps1",
    "Version_History/YOLO mode专用包-run-codex.ps1",
)
MODE_ENVS = (
    "env.ps1", "Version_History/常用模式专用包-env.ps1",
    "Version_History/YOLO mode专用包-env.ps1",
)
ALLOWED = frozenset(
    set(UPSTREAM) | {
        "codex-package.json", "tool/runtime-manifest.json",
        "run-codex.ps1", "env.ps1", "login-json.ps1",
        "README.md", "DEVELOPMENT.md",
        "tests/test_runtime_preflight.ps1", "tool/package-release.py", "tests/check_r4_launcher_policy.py",
        "tool/licenses/codex/LICENSE", "tool/licenses/codex/NOTICE",
    } | set(MODE_LAUNCHERS) | set(MODE_ENVS)
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def plain(path: Path) -> None:
    item = path.lstat()
    require(stat.S_ISREG(item.st_mode) and item.st_nlink == 1 and
            not (getattr(item, "st_file_attributes", 0) & 0x400),
            "Unsafe input path: " + str(path))


VERSION_PATTERN = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-(?:alpha|beta|rc)\.(?:0|[1-9][0-9]*))?"
OFFICIAL_RELEASE_URL = re.compile(
    r"https://github\.com/openai/codex/releases/tag/rust-v(?P<version>" +
    VERSION_PATTERN + r")\Z"
)


def parse_official_release_url(value: str) -> str:
    """Accept only an exact canonical OpenAI Codex release page URL."""
    match = OFFICIAL_RELEASE_URL.fullmatch(value) if isinstance(value, str) else None
    require(match is not None,
            "Enter the exact official GitHub release URL, without query, fragment or trailing slash")
    version = match.group("version")
    version_tuple(version)
    return version


def version_tuple(raw: str) -> tuple[int, int, int, int, int, int]:
    """Order alpha < beta < rc < stable for each numeric Codex version."""
    require(isinstance(raw, str) and re.fullmatch(VERSION_PATTERN, raw) is not None,
            "Use an exact Codex version, e.g. 0.167.0 or 0.167.0-alpha.3")
    base, _, suffix = raw.partition("-")
    major, minor, patch = (int(part) for part in base.split("."))
    if not suffix:
        return major, minor, patch, 1, 0, 0
    stage, sequence = suffix.split(".")
    return major, minor, patch, 0, {"alpha": 0, "beta": 1, "rc": 2}[stage], int(sequence)


def replace_once(data: bytes, old: bytes, new: bytes, label: str) -> bytes:
    require(data.count(old) == 1, "Expected exactly one anchor for " + label)
    return data.replace(old, new, 1)


def git(repo: Path, *args: str, body: bytes | None = None) -> bytes:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return subprocess.check_output(["git", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
                                   input=body, env=env, stderr=subprocess.PIPE)


CANDIDATE_RECORD = "candidate.json"
CANDIDATE_PAYLOAD = "payload"
RECORD_LIMIT = 64 * 1024


def plain_dir(path: Path) -> None:
    st = path.lstat()
    require(stat.S_ISDIR(st.st_mode) and not (getattr(st, "st_file_attributes", 0) & 0x400),
            "Unsafe directory: " + str(path))


def approved_path(repo: Path, rel: str) -> Path:
    require(rel in ALLOWED, "Refusing unapproved repo path " + rel)
    p = repo
    for piece in Path(rel).parts[:-1]:
        p = p / piece
        plain_dir(p)
    p = repo / rel
    plain(p)
    return p


def read_safe(repo: Path, rel: str) -> bytes:
    return approved_path(repo, rel).read_bytes()


def fingerprint(path: Path) -> dict:
    plain(path)
    return {"size": path.stat().st_size, "sha256": file_digest(path)}


def candidate_path(repo: Path, path: Path, *, label: str = "Candidate directory") -> Path:
    require(path.is_absolute() and path.name not in ("", ".", ".."),
            label + " must name an absolute path outside the checkout")
    parent = path.parent.resolve(strict=True)
    plain_dir(parent)
    out = parent / path.name
    git_dir = Path(git(repo, "rev-parse", "--absolute-git-dir").decode("utf-8").strip())
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
                  .decode("utf-8").strip())
    for base in (repo, git_dir.resolve(strict=True), common.resolve(strict=True)):
        require(not out.is_relative_to(base) and not base.is_relative_to(out),
                label + " may not overlap checkout or Git storage")
    return out


def clean_base(repo: Path, base: str) -> None:
    require(git(repo, "rev-parse", "HEAD").decode("ascii").strip() == base,
            "Base commit changed during candidate preparation")
    require(not git(repo, "status", "--porcelain", "--untracked-files=normal").strip(),
            "Repository has uncommitted changes")


def write_new(path: Path, data: bytes) -> None:
    with path.open("xb") as fd:
        require(fd.write(data) == len(data), "Short candidate write")
        fd.flush()
        os.fsync(fd.fileno())


def check_payload(root: Path, rows: dict) -> None:
    plain_dir(root)
    dirs = {p.as_posix() for rel in rows for p in Path(rel).parents if p != Path(".")}
    remaining = set(rows)

    def visit(path: Path, prefix: str) -> None:
        for p in path.iterdir():
            rel = prefix + p.name
            if rel in dirs:
                plain_dir(p)
                visit(p, rel + "/")
            else:
                require(rel in remaining, "Unexpected candidate member: " + rel)
                require(fingerprint(p) == rows[rel]["after"],
                        "Candidate payload differs: " + rel)
                remaining.remove(rel)

    visit(root, "")
    require(not remaining, "Incomplete candidate payload")


def stage_candidate(repo: Path, location: Path, updates: dict[str, bytes],
                    base: str, version: str) -> None:
    require(set(updates) == ALLOWED, "Candidate must contain the complete upgrade file set")
    clean_base(repo, base)
    out = candidate_path(repo, location)
    rows = {}
    for rel, data in updates.items():
        require(isinstance(data, bytes), "Invalid update bytes")
        rows[rel] = {"before": fingerprint(approved_path(repo, rel)),
                     "after": {"size": len(data), "sha256": digest(data)}}
    rec = (json.dumps({"schema": 1, "base": base, "version": version, "files": rows},
                      ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    require(len(rec) < RECORD_LIMIT, "Candidate record exceeds limit")
    # Exclusive reservation cannot replace an old output. The checkout is
    # never written; failures intentionally leave an incomplete, unused overlay.
    out.mkdir(mode=0o700)
    folder = out / CANDIDATE_PAYLOAD
    folder.mkdir(mode=0o700)
    for rel, data in updates.items():
        target = folder / rel
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_new(target, data)
    check_payload(folder, rows)
    record = out / CANDIDATE_RECORD
    write_new(record, rec)
    require(fingerprint(record) == {"size": len(rec), "sha256": digest(rec)},
            "Candidate record readback differs")
    clean_base(repo, base)
    require(all(fingerprint(approved_path(repo, rel)) == row["before"] for rel, row in rows.items()),
            "Source bytes changed during candidate preparation")
    # No cleanup or publication of files remains after this single exclusive
    # mkdir. A reader rehashes every file, even if the marker survives a fault.
    (out / ("READY." + digest(rec))).mkdir(mode=0o700)


def read_candidate(repo: Path, location: Path) -> dict:
    root = candidate_path(repo, location)
    plain_dir(root)
    record = root / CANDIDATE_RECORD
    incomplete = "Incomplete candidate; leave it unused and prepare a new directory"
    require(record.exists(), incomplete)
    plain(record)
    with record.open("rb") as fd:
        body = fd.read(RECORD_LIMIT)
    require(len(body) < RECORD_LIMIT, "Oversize candidate record")
    mark = root / ("READY." + digest(body))
    require(mark.exists(), incomplete)
    plain_dir(mark)
    require(not any(mark.iterdir()) and {x.name for x in root.iterdir()} ==
            {mark.name, CANDIDATE_RECORD, CANDIDATE_PAYLOAD}, "Invalid candidate layout")
    data = json.loads(body)
    require(isinstance(data, dict) and set(data) == {"schema", "base", "version", "files"} and
            type(data["schema"]) is int and data["schema"] == 1 and isinstance(data["base"], str) and
            re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", data["base"]) and
            isinstance(data["files"], dict) and set(data["files"]) == ALLOWED, "Invalid candidate schema")
    version_tuple(data["version"])
    for row in data["files"].values():
        require(isinstance(row, dict) and set(row) == {"before", "after"}, "Invalid candidate digest pair")
        for state in row.values():
            require(isinstance(state, dict) and set(state) == {"size", "sha256"} and
                    type(state["size"]) is int and 0 <= state["size"] <= 650_000_000 and
                    isinstance(state["sha256"], str) and re.fullmatch(r"[a-f0-9]{64}", state["sha256"]),
                    "Invalid candidate digest entry")
    check_payload(root / CANDIDATE_PAYLOAD, data["files"])
    require(git(repo, "rev-parse", "HEAD").decode("ascii").strip() == data["base"],
            "Candidate is for a different Git base")
    return data


class _RejectUpstreamRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward GitHub API credentials across HTTP redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("Official upstream metadata redirected; refusing credentials forwarding")


def metadata_proxy_handler() -> urllib.request.ProxyHandler:
    """Opt-in proxy only for official public metadata and license text."""
    proxy = os.environ.get("CODEX_PORTABLE_UPGRADE_HTTPS_PROXY", "")
    if not proxy:
        return urllib.request.ProxyHandler({})
    require(not os.environ.get("GH_TOKEN"),
            "Unset GH_TOKEN before using an explicit official-metadata proxy")
    require(re.fullmatch(r"http://[A-Za-z0-9._-]+:[0-9]{1,5}", proxy) is not None,
            "Official-metadata proxy must be an HTTP CONNECT URL without credentials")
    require(0 < int(proxy.rsplit(":", 1)[1]) <= 65535,
            "Invalid official-metadata proxy port")
    return urllib.request.ProxyHandler({"https": proxy})


def github_request(url: str) -> bytes:
    require(url == LATEST_STABLE_API or url.startswith((
                "https://api.github.com/repos/openai/codex/releases/tags/",
                "https://raw.githubusercontent.com/openai/codex/rust-v")),
            "Unexpected upstream download origin")
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "Codex-Portable-Manual-Upgrader"}
    token = os.environ.get("GH_TOKEN", "")
    if token and url.startswith("https://api.github.com/"):
        require("\r" not in token and "\n" not in token and len(token) <= 8192,
                "Invalid GitHub metadata token")
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=headers)
    # Official release metadata and canonical license text need no redirect.
    # Default: no ambient proxy. Explicit proxy: require GH_TOKEN unset.
    # In both modes HTTPS certificate and final canonical origin remain verified.
    opener = urllib.request.build_opener(
        metadata_proxy_handler(), _RejectUpstreamRedirect())
    with opener.open(req, timeout=50) as response:
        require(response.status == 200 and response.url == url,
                "Unapproved official metadata response origin")
        content = response.read(1_000_001 if "raw.githubusercontent" in url else 5_000_001)
    require(len(content) < (1_000_001 if "raw.githubusercontent" in url else 5_000_001),
            "Upstream metadata exceeds size limit")
    return content


def latest_stable_release_url(repo: Path) -> str | None:
    """Auto-select the official stable Release; never guess an alpha/beta/RC.

    The official /releases/latest endpoint selects a published non-prerelease.
    official_plan() must subsequently re-fetch the exact tag and independently
    verify every canonical Windows x64 asset's published SHA-256 and size.
    Returning None means the checkout already pins this exact stable release;
    no candidate file, download, commit or release is needed.
    """
    current = json.loads(read_safe(repo, "tool/runtime-manifest.json"))
    require(current.get("target") == TARGET, "Current runtime target differs")
    previous = current.get("version")
    require(isinstance(previous, str), "Missing current Codex version")
    previous_order = version_tuple(previous)
    obj = json.loads(github_request(LATEST_STABLE_API))
    require(isinstance(obj, dict) and obj.get("draft") is False and
            obj.get("prerelease") is False,
            "Official latest release must be published and stable")
    tag = obj.get("tag_name")
    require(isinstance(tag, str) and tag.startswith("rust-v"),
            "Official latest release is not a Codex Rust tag")
    version = tag[len("rust-v"):]
    require(re.fullmatch(VERSION_PATTERN, version) is not None and
            "-" not in version, "Official latest release version is not stable")
    order = version_tuple(version)
    require(order >= previous_order,
            "Official latest stable version would downgrade the pinned runtime")
    if order == previous_order:
        print("OFFICIAL_CODEX_ALREADY_CURRENT=PASS version=" + version)
        return None
    url = "https://github.com/openai/codex/releases/tag/" + tag
    require(parse_official_release_url(url) == version,
            "Official latest release URL is not canonical")
    print("OFFICIAL_CODEX_UPGRADE_AVAILABLE=" + version)
    return url


def official_plan(repo: Path, release_url: str) -> dict:
    target_version = parse_official_release_url(release_url)
    is_prerelease = "-" in target_version
    old = json.loads(read_safe(repo, "tool/runtime-manifest.json"))
    require(old.get("target") == TARGET, "Current runtime target differs")
    previous = old.get("version")
    require(version_tuple(target_version) > version_tuple(previous),
            "01 requires an official release newer than the pinned CLI version")
    tag = "rust-v" + target_version
    obj = json.loads(github_request(
        "https://api.github.com/repos/openai/codex/releases/tags/" + tag))
    require(obj.get("tag_name") == tag and obj.get("draft") is False and
            obj.get("prerelease") is is_prerelease,
            "Official release is unpublished or its stable/prerelease status disagrees with the tag")
    assets = {a.get("name"): a for a in obj.get("assets", [])}
    expected = [ARCHIVE] + list(RAW_ASSETS.values())
    results = {}
    for name in expected:
        item = assets.get(name)
        require(item is not None, "Missing upstream asset " + name)
        sha = item.get("digest")
        require(isinstance(sha, str) and bool(re.fullmatch(r"sha256:[0-9a-f]{64}", sha)),
                "Missing official GitHub SHA-256 for " + name)
        url = f"https://github.com/openai/codex/releases/download/{tag}/{name}"
        require(item.get("browser_download_url") == url,
                "Unapproved official release URL for " + name)
        require(isinstance(item.get("size"), int) and item["size"] > 1024,
                "Suspicious asset size for " + name)
        results[name] = {"url": url, "sha256": sha[7:], "size": item["size"]}
    plan = {"version": target_version, "old_version": previous, "tag": tag,
            "release_url": release_url, "prerelease": is_prerelease,
            "archive": results[ARCHIVE],
            "raw": {local: results[name] for local, name in RAW_ASSETS.items()}}
    print("OFFICIAL_RELEASE_APPROVED=" + tag)
    print("OFFICIAL_RELEASE_KIND=" + ("prerelease-dry-run" if is_prerelease else "stable"))
    print("OFFICIAL_ARCHIVE_SHA256=" + results[ARCHIVE]["sha256"])
    return plan


def archive_member(name: str) -> None:
    require(bool(name) and not name.startswith("/") and
            ":" not in name and "\\" not in name,
            "Unsafe upstream archive name")
    require(all(p not in ("", ".", "..") for p in name.rstrip("/").split("/")),
            "Unsafe path segment in upstream archive")


def verify_pe(name: str, data: bytes) -> None:
    require(len(data) >= 65536 and data[:2] == b"MZ",
            "Missing native Windows executable " + name)
    offset = struct.unpack_from("<I", data, 0x3C)[0]
    require(0 <= offset <= len(data) - 6 and
            data[offset:offset + 4] == b"PE\0\0" and
            struct.unpack_from("<H", data, offset + 4)[0] == 0x8664,
            "Unexpected Windows PE architecture for " + name)


def collect(archive: Path, plan: dict) -> tuple[dict[str, bytes], dict, int, str | None]:
    require(archive.is_file(), "Missing official canonical archive")
    plain(archive)
    require(archive.stat().st_size == plan["archive"]["size"],
            "Official archive byte length differs")
    require(file_digest(archive) == plan["archive"]["sha256"],
            "Official archive SHA-256 differs from published GitHub digest")
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        require(len(members) <= 512, "Unexpectedly large upstream archive")
        for member in members:
            archive_member(member.name)
            require(member.isdir() or member.isfile(),
                    "Archive links and special files are forbidden")
        metas = [m for m in members if m.isfile() and
                 m.name.endswith("codex-package.json")]
        require(len(metas) == 1, "Missing unique upstream package metadata")
        prefix = metas[0].name[:-len("codex-package.json")]
        require(prefix == "" or prefix.endswith("/"),
                "Unexpected canonical package directory")
        files: dict[str, bytes] = {}
        cases: set[str] = set()
        voice_count = 0
        allow = set(UPSTREAM.values()) | {"codex-package.json", OPTIONAL_EXEC}
        for member in members:
            require(member.name.startswith(prefix), "Archive escaped package root")
            name = member.name[len(prefix):].rstrip("/")
            if not name:
                require(member.isdir(), "Upstream root is not a directory")
                continue
            archive_member(name)
            if member.isdir():
                continue
            folded = name.casefold()
            require(folded not in cases, "Duplicate case-insensitive archive path")
            cases.add(folded)
            require(0 <= member.size <= 650_000_000, "Unexpected runtime payload size")
            if name.startswith("codex-resources/voice/"):
                voice_count += 1
                continue
            require(name in allow, "New upstream layout requires manual review: " + name)
            stream = tar.extractfile(member)
            require(stream is not None, "Upstream file missing " + name)
            with stream:
                data = stream.read(member.size + 1)
            require(len(data) == member.size, "Truncated member " + name)
            files[name] = data
    required = set(UPSTREAM.values()) | {"codex-package.json"}
    actual = set(files)
    require(actual == required or actual == required | {OPTIONAL_EXEC},
            "Missing or unexpected upstream components in canonical archive. "
            "Missing=" + repr(sorted(required - actual)) +
            " Unexpected=" + repr(sorted(actual - required - {OPTIONAL_EXEC})))
    original = json.loads(files["codex-package.json"].decode("utf-8"))
    known = {"layoutVersion", "version", "target", "variant", "entrypoint",
             "resourcesDir", "pathDir", "execServer"}
    require(set(original) <= known,
            "New package fields require compatibility review: " +
            repr(sorted(set(original) - known)))
    expected_fields = {
        "layoutVersion": 1, "version": plan["version"], "target": TARGET,
        "variant": "codex", "entrypoint": "bin/codex.exe",
        "resourcesDir": "codex-resources", "pathDir": "codex-path"}
    for name, value in expected_fields.items():
        require(original.get(name) == value,
                "Upstream package field changed: " + name)
    if "execServer" in original:
        require(original["execServer"] == OPTIONAL_EXEC and OPTIONAL_EXEC in files,
                "Unexpected standalone execution-server metadata")
    else:
        require(OPTIONAL_EXEC not in files, "Unexpected execution server without metadata")
    for source_path, root_name in ROOT_RELOCATIONS.items():
        require(UPSTREAM.get(root_name) == source_path and source_path in files,
                "Root-level sandbox helper relocation changed: " + root_name)
    result: dict[str, bytes] = {}
    for local, upstream in UPSTREAM.items():
        data = files[upstream]
        verify_pe(local, data)
        if local in plan["raw"]:
            raw = plan["raw"][local]
            require(len(data) == raw["size"] and digest(data) == raw["sha256"],
                    "Official independent binary hash mismatch: " + local)
        result[local] = data
    server_sha = None
    if OPTIONAL_EXEC in files:
        verify_pe("codex-exec-server.exe", files[OPTIONAL_EXEC])
        server_sha = digest(files[OPTIONAL_EXEC])
    original["entrypoint"] = "codex.exe"
    original.pop("execServer", None)
    result["codex-package.json"] = (json.dumps(
        original, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    return result, original, voice_count, server_sha


def patch_launcher(data: bytes, old: str, target: str,
                   manifest_sha: str, hashes: dict[str, str]) -> bytes:
    old_bytes, new_bytes = old.encode("ascii"), target.encode("ascii")
    require(data.count(old_bytes) >= 3,
            "Launcher assumptions changed; manual compatibility review required")
    data = data.replace(old_bytes, new_bytes)
    for variable, value in (
        ("ExpectedRuntimeManifestSha256", manifest_sha),
        ("ExpectedCodexSha256", hashes["codex.exe"]),
        ("ExpectedCodeModeHostSha256", hashes["codex-code-mode-host.exe"]),
    ):
        pattern = rb'\$' + variable.encode("ascii") + rb' = "[a-fA-F0-9]{64}"'
        found = re.findall(pattern, data)
        require(len(found) == 1, "Missing unique launcher pin " + variable)
        data = data.replace(found[0], (
            "$" + variable + ' = "' + value.upper() + '"').encode("ascii"), 1)
    require(b"return @('--no-daemon') + @($LaunchArgs)" in data,
            "Interactive isolation has been removed")
    return data


def compile_updates(repo: Path, archive: Path, plan: dict) -> dict[str, bytes]:
    result, metadata, voice_count, server_sha = collect(archive, plan)
    old = json.loads(read_safe(repo, "tool/runtime-manifest.json"))
    old_version = plan["old_version"]
    require(old.get("version") == old_version and old.get("target") == TARGET,
            "Runtime baseline changed since official metadata was checked")
    manifest = dict(old)
    manifest.update({
        "version": plan["version"], "release": "https://github.com/openai/codex/releases/tag/" + plan["tag"],
        "archive": plan["archive"]["url"], "archive_sha256": plan["archive"]["sha256"]})
    manifest["files"] = {}
    for local, data in sorted(result.items()):
        row = {"upstream_path": "codex-package.json" if local == "codex-package.json"
               else UPSTREAM[local], "sha256": digest(data)}
        if local == "codex-package.json":
            row["adaptation"] = ("Package-root entrypoint; standalone exec-server executable "
                                 "and execServer metadata intentionally omitted.")
        manifest["files"][local] = row
    excluded = manifest.get("excluded_components")
    require(isinstance(excluded, dict) and
            {"voice", "duplicate_sandbox_resources", "standalone_exec_server"} <= set(excluded),
            "Missing fixed local-only exclusion policy")
    excluded["voice"]["upstream_file_count"] = voice_count
    excluded["duplicate_sandbox_resources"]["upstream_paths"] = sorted(ROOT_RELOCATIONS)
    excluded["standalone_exec_server"]["upstream_path"] = OPTIONAL_EXEC
    excluded["standalone_exec_server"].pop("sha256", None)
    if server_sha:
        excluded["standalone_exec_server"]["sha256"] = server_sha
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    result["tool/runtime-manifest.json"] = manifest_bytes
    hashes = {name: digest(contents) for name, contents in result.items()
              if name in UPSTREAM}
    original_launcher = read_safe(repo, "run-codex.ps1")
    require(all(read_safe(repo, name) == original_launcher for name in MODE_LAUNCHERS),
            "Launcher mode copies diverged before the upgrade")
    updated_launcher = patch_launcher(
        original_launcher, old_version, plan["version"], digest(manifest_bytes), hashes)
    for name in MODE_LAUNCHERS:
        result[name] = updated_launcher
    root_env = read_safe(repo, "env.ps1")
    require(read_safe(repo, MODE_ENVS[1]) == root_env, "Common env copy diverged")
    require(root_env.count(old_version.encode("ascii")) >= 2,
            "Version-sensitive env defaults require review")
    for name in MODE_ENVS:
        current = read_safe(repo, name)
        result[name] = current.replace(old_version.encode("ascii"),
                                       plan["version"].encode("ascii"))
    login = read_safe(repo, "login-json.ps1")
    old_hash = old["files"]["codex.exe"]["sha256"].encode("ascii")
    old_row = b"'" + old_hash + b"' = '" + old_version.encode("ascii") + b"'"
    new_row = (b"'" + hashes["codex.exe"].encode("ascii") + b"' = '" +
               plan["version"].encode("ascii") + b"'")
    result["login-json.ps1"] = replace_once(
        login, old_row, new_row + b"\r\n        " + old_row, "login version mapping")
    preflight = read_safe(repo, "tests/test_runtime_preflight.ps1")
    require(preflight.count(old_version.encode("ascii")) >= 3,
            "Runtime preflight fixture must be refreshed")
    result["tests/test_runtime_preflight.ps1"] = preflight.replace(
        old_version.encode("ascii"), plan["version"].encode("ascii"))
    for name, key in (("tool/package-release.py", 'AI_CODEX_VERSION = "{}"'),
                      ("tests/check_r4_launcher_policy.py", "manifest['version'] == '{}'")):
        result[name] = replace_once(read_safe(repo, name), key.format(old_version).encode(),
                                    key.format(plan["version"]).encode(), name + " version pin")
    readme = read_safe(repo, "README.md")
    readme = replace_once(
        readme,
        ("当前主客户端与 Code Mode Host 均为官方 **" + old_version + "**").encode("utf-8"),
        ("当前主客户端与 Code Mode Host 均为官方 **" + plan["version"] + "**").encode("utf-8"),
        "README current official runtime")
    # Keep the current-version sentence repeatable across consecutive upgrades.
    prior_statuses = (
        "已按 " + old_version + " 核对查找顺序",
        "当前为 " + old_version + "；运行组件的查找顺序须经 02 兼容检查确认",
        "当前为 " + old_version + "；运行组件的查找顺序须经发布前兼容检查确认",
    )
    matches = [x for x in prior_statuses if readme.count(x.encode("utf-8")) == 1]
    require(len(matches) == 1, "README runtime lookup status requires manual review")
    readme = replace_once(
        readme, matches[0].encode("utf-8"),
        ("当前为 " + plan["version"] + "；运行组件的查找顺序须经发布前兼容检查确认").encode("utf-8"),
        "README runtime lookup status")
    result["README.md"] = readme
    development = read_safe(repo, "DEVELOPMENT.md")
    changelog_date = os.environ.get("UPGRADE_CHANGELOG_DATE")
    if changelog_date is None:
        changelog_date = datetime.now(timezone.utc).date().isoformat()
    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", changelog_date) is not None,
            "Invalid stable changelog date")
    try:
        date.fromisoformat(changelog_date)
    except ValueError as exc:
        raise RuntimeError("Invalid calendar changelog date") from exc
    log = (
        "## " + changelog_date +
        "：Codex " + plan["version"] + " 官方运行时升级候选（人工维护）\n\n"
        "在独立检出目录中从官方 " + plan["tag"] + " 准备固定 Windows x64 工件，"
        "核对官方发布摘要与独立程序摘要，替换本地文字/Agent 所需主程序、Host、"
        "搜索和沙箱助手，并同步版本固定值、登录映射、运行清单、相关配置与模式副本。"
        "语音及独立 Exec Server 继续不打包；官方原始程序字节不修改。\n\n"
        "**状态：候选源码更新，尚不能视为正式版或已确认兼容。** 必须在 "
        "Windows x64 上完成离线与原生兼容性检查、环境变量与工具/浏览器验证，"
        "处理新版 schema、请求协议与真实功能不兼容项；经 ZIP 解压、移位和哈希复核后方可人工发布。"
        "实际账号、联网 Agent 和用户终端显示须另行实测。\n\n"
    ).encode("utf-8")
    # Git autocrlf on Windows may convert this tracked Markdown to CRLF.
    # Preserve the checkout's newline convention when inserting the audit log.
    newline = b"\r\n" if b"\r\n" in development else b"\n"
    require(development.count(b"\n") == development.count(newline),
            "Mixed DEVELOPMENT.md line endings require manual review")
    marker = b"# " + "开发与维护记录".encode("utf-8") + newline * 2
    result["DEVELOPMENT.md"] = replace_once(
        development, marker, marker + log.replace(b"\n", newline),
        "add upgrade candidate development record")
    # Always restore the exact licenses from the same upstream source tag.
    for name in ("LICENSE", "NOTICE"):
        url = ("https://raw.githubusercontent.com/openai/codex/" +
               plan["tag"] + "/" + name)
        downloaded = github_request(url)
        require(len(downloaded) >= (1000 if name == "LICENSE" else 40) and b"\0" not in downloaded,
                "Missing/invalid upstream license text " + name)
        result["tool/licenses/codex/" + name] = downloaded
    require(set(result) <= ALLOWED, "Candidate change set exceeds approved files")
    require(set(UPSTREAM) <= set(result), "Unexpected mandatory runtime omission")
    return result


def check_index(repo: Path, location: Path) -> None:
    candidate = read_candidate(repo, location)
    rows = candidate["files"]
    raw = git(repo, "diff", "--cached", "--no-renames", "--name-only", "-z")
    names = {p.decode("utf-8") for p in raw.split(b"\0") if p}
    expected = set()
    for rel, row in rows.items():
        path = approved_path(repo, rel)
        require(fingerprint(path) == row["after"], "Working copy differs from candidate: " + rel)
        entry = rel.encode("utf-8")
        base_mode = re.fullmatch(rb"(100644|100755) blob [0-9a-f]+\t" + re.escape(entry) + rb"\0",
                                 git(repo, "ls-tree", "-z", candidate["base"], "--", rel))
        index_mode = re.fullmatch(rb"(100644|100755) [0-9a-f]+ 0\t" + re.escape(entry) + rb"\0",
                                  git(repo, "ls-files", "--stage", "-z", "--", rel))
        require(base_mode is not None and index_mode is not None and base_mode[1] == index_mode[1],
                "Staged file mode differs from candidate baseline: " + rel)
        if rel in UPSTREAM:
            if row["before"] != row["after"]:
                expected.add(rel)
            continue  # For LFS the exact staged pointers are checked separately below.
        attrs = git(repo, "check-attr", "-z", "filter", "--", rel)
        require(attrs.split(b"\0") == [rel.encode("utf-8"), b"filter", b"unspecified", b""],
                "Unexpected clean filter for candidate text: " + rel)
        body = path.read_bytes()
        require({"size": len(body), "sha256": digest(body)} == row["after"],
                "Working copy changed during check: " + rel)
        # Use the repo's built-in EOL/encoding conversion; no -w, no LFS.
        expected_oid = git(repo, "hash-object", "--path=" + rel, "--stdin", body=body).strip()
        index_oid = git(repo, "rev-parse", "--verify", ":" + rel).strip()
        require(index_oid == expected_oid, "Staged bytes differ from candidate: " + rel)
        base_oid = git(repo, "rev-parse", "--verify", candidate["base"] + ":" + rel).strip()
        if expected_oid != base_oid:
            expected.add(rel)
    require(names == expected, "Index must match the complete candidate. Missing=" +
            repr(sorted(expected - names)) + " unexpected=" + repr(sorted(names - expected)))
    mandatory = {"codex.exe", "codex-code-mode-host.exe",
                 "tool/runtime-manifest.json", "codex-package.json",
                 "run-codex.ps1", "login-json.ps1", "DEVELOPMENT.md"}
    require(mandatory <= names, "Missing required staged runtime updates")
    attrs = git(repo, "check-attr", "-z", "filter", "--", *UPSTREAM.keys()).split(b"\0")
    records = [x.decode("utf-8") for x in attrs if x]
    require(len(records) == len(UPSTREAM) * 3, "Unexpected git attributes output")
    for i in range(0, len(records), 3):
        require(records[i + 1] == "filter" and records[i + 2] == "lfs",
                "Binary must remain managed by Git LFS: " + records[i])
    manifest = json.loads(read_safe(repo, "tool/runtime-manifest.json"))
    require(manifest.get("version") == candidate["version"], "Runtime version differs from candidate")
    require(set(manifest.get("files", {})) == set(UPSTREAM) | {"codex-package.json"},
            "Staged runtime inventory no longer matches the local-only contract")
    total_lfs_bytes = 0
    for path in UPSTREAM:
        pointer = git(repo, "show", ":" + path)
        match = re.fullmatch(
            rb"version https://git-lfs.github.com/spec/v1\n"
            rb"oid sha256:([0-9a-f]{64})\nsize ([1-9][0-9]*)\n?", pointer)
        require(match is not None, "Staged binary is not a canonical LFS pointer: " + path)
        manifest_hash = manifest["files"][path]["sha256"]
        actual_path = repo / path
        plain(actual_path)
        require(match.group(1).decode("ascii") == manifest_hash and
                file_digest(actual_path) == manifest_hash and
                int(match.group(2)) == actual_path.stat().st_size,
                "Staged LFS oid/size differs from official verified binary: " + path)
        total_lfs_bytes += int(match.group(2))
    print("NEW_VERSION_LFS_BYTES=" + str(total_lfs_bytes))
    print("NEW_VERSION_LFS_MIB=" + format(total_lfs_bytes / (1024 ** 2), ".1f"))
    if total_lfs_bytes >= 1024 ** 3:
        print("LFS_CAPACITY_WARNING=New runtime binaries exceed 1 GiB per version. "
              "Check actual GitHub LFS storage/bandwidth billing before committing.")
    print("STAGED_EXACT_ALLOWLIST=PASS files=" + str(len(names)))
    print("STAGED_LFS_OID_SIZE_AND_MANIFEST_HASHES=PASS")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--metadata", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--check-index", action="store_true")
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--version")
    parser.add_argument("--release-url")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--candidate-dir", type=Path,
                        help="outside-checkout staging overlay (new for --apply, sealed for --check-index)")
    args = parser.parse_args()
    root = args.repo.resolve(strict=True)
    require((root / ".git").exists() and (root / "codex.exe").is_file(),
            "Must use a complete checked-out portable repository")
    if not args.check_index:
        base = git(root, "rev-parse", "HEAD").decode("ascii").strip()
        clean_base(root, base)
    if args.check_index:
        require(args.candidate_dir is not None, "--check-index requires the sealed --candidate-dir")
        check_index(root, args.candidate_dir)
    elif args.metadata:
        require(args.plan and not args.version and args.candidate_dir is None,
                "Metadata requires --plan, not a version or candidate argument")
        requested_output = args.plan.absolute()
        plan_output = candidate_path(root, requested_output, label="Plan file")
        output_parent = plan_output.parent.stat()
        require(not os.path.lexists(plan_output), "Plan file must not already exist")
        # Manual stable releases are selected from official GitHub metadata.
        # A URL remains accepted for explicitly reviewed prerelease dry runs only.
        url = args.release_url if args.release_url else latest_stable_release_url(root)
        if url is None:
            return 0
        plan = official_plan(root, url)
        # Fetching public metadata can take time. Refuse a changed destination
        # rather than write through a now-stale pathname.
        current_output = candidate_path(root, requested_output, label="Plan file")
        require(current_output == plan_output and
                os.path.samestat(output_parent, current_output.parent.stat()),
                "Plan output directory changed while fetching release metadata")
        # Exclusive creation also prevents clobbering a file appearing after preflight.
        write_new(current_output, (json.dumps(plan, indent=2) + "\n").encode("utf-8"))
        print("UPGRADE_PLAN_CREATED=PASS")
    else:
        require(args.plan and args.archive and args.candidate_dir is not None,
                "--apply requires --plan, --archive and a new --candidate-dir; it never edits the checkout")
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        require(args.version == plan["version"] and not args.release_url,
                "Upgrade version does not match validated plan")
        require(parse_official_release_url(plan["release_url"]) == plan["version"] and
                plan["tag"] == "rust-v" + plan["version"] and
                plan["prerelease"] is ("-" in plan["version"]),
                "Verified official release identity changed in the plan")
        require(version_tuple(plan["version"]) > version_tuple(plan["old_version"]),
                "Not an upgrade")
        require(plan["archive"]["url"] ==
                "https://github.com/openai/codex/releases/download/" +
                plan["tag"] + "/" + ARCHIVE, "Unexpected archive source")
        changed = compile_updates(root, args.archive, plan)
        stage_candidate(root, args.candidate_dir, changed, base, plan["version"])
        print("UPGRADE_CANDIDATE=SEALED_OVERLAY version=" + plan["version"])
        print("PROMOTE_ONLY_INTO_AN_INDEPENDENT_CHECKOUT_OF_THE_SAME_BASE")
        print("RUN_FULL_RELEASE_VALIDATION_BEFORE_DECLARING_COMPATIBLE_OR_PUBLISHED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
