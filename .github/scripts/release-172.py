#!/usr/bin/env python3
"""Read-only release audit for the approved 0.172.0 r2 source and ZIP."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
TAG = "v0.172.0-portable.2"
ARCHIVE = "Codex-Portable-" + TAG + "-windows-x64.zip"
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
    parser.add_argument("mode", choices=("source", "archive", "self-test"))
    parser.add_argument("--source")
    parser.add_argument("--directory", type=Path)
    args = parser.parse_args()
    if args.mode == "self-test":
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(IdentityTests))
        raise SystemExit(0 if result.wasSuccessful() else 1)
    require(args.source is not None and re.fullmatch("[0-9a-f]{40}", args.source), "Missing fixed source SHA")
    release = release_module()
    if args.mode == "source":
        names, records = source_inventory(release, args.source)
        source_dependencies(release, names, records)
    else:
        require(args.directory is not None, "Missing archive directory")
        archive_audit(release, args.source, args.directory)


if __name__ == "__main__":
    main()
