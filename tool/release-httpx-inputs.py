"""Fixed-wheel release resolver; no developer import or executable entry point.

Build-only extraction from reviewed tests/check_httpx_cli_candidate.py
(blob 1e911b527455f55b68cf0aec34d925f8e14c1f53). The production wheel pins,
closure, old Git object identities and exact 60-path delta are unchanged.
Not included in the customer ZIP.
"""
import base64
import configparser
import csv
import email
import hashlib
import http.server
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import shutil
import ssl
import stat
import subprocess
import sys
import threading
import urllib.request
import uuid
import zipfile

from pip._vendor.packaging.markers import default_environment
from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.utils import canonicalize_name

# Candidate identities from independently recorded locks/release assets.
# Each must ALSO agree with the official PyPI release metadata and actual bytes.
WHEELS = (
    ("httpx", "0.29.0", 73532, "6734dcf742ced6e8018e45d3f9f7728975b6b3e1085a24f3e2c056069d858bd1",
     "82/c6/dddba524648da23345e446e6413530474e19e44122dba752d34ae7c4ae57"),
    ("rich", "14.3.4", 310480, "07e7adb4690f68864777b1450859253bed81a99a31ac321ac1817b2313558952",
     "b3/76/6d163cfac87b632216f71879e6b2cf17163f773ff59c00b5ff4900a80fa3"),
    ("click", "8.5.1", 126163, "8bb5376d2006950386f8c6427613334a2acadc5f559cb80e638d00b4df957e37",
     "31/7d/164b7ffc8624fe9efb4221bf9af485d5c1e41b9ae118045d2b6dc5457d8b"),
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Unexpected public dependency redirect")


def bounded_get(opener, url, limit):
    with opener.open(url, timeout=35) as response:
        assert response.status == 200 and response.geturl() == url
        data = response.read(limit + 1)
        assert len(data) <= limit, "Dependency response exceeds bound"
        return data


def acquire(opener, pin):
    name, version, size, digest, location = pin
    filename = f"{name}-{version}-py3-none-any.whl"
    url = f"https://files.pythonhosted.org/packages/{location}/{filename}"
    metadata = json.loads(bounded_get(opener, f"https://pypi.org/pypi/{name}/{version}/json", 2_000_000))
    assert canonicalize_name(metadata["info"]["name"]) == name
    assert metadata["info"]["version"] == version
    files = [x for x in metadata["urls"] if x["filename"] == filename]
    assert len(files) == 1
    file = files[0]
    assert file["url"] == url and file["size"] == size and file["digests"]["sha256"] == digest
    assert file["packagetype"] == "bdist_wheel" and not file.get("yanked")
    wheel = bounded_get(opener, url, size)
    assert len(wheel) == size and hashlib.sha256(wheel).hexdigest() == digest
    print(f"HTTPX_CONTROL_WHEEL_VERIFIED name={name} version={version} bytes={size} sha256={digest}", flush=True)
    return wheel


def verified_members(wheel, pin):
    name, version, _, _, _ = pin
    dist = f"{name}-{version}.dist-info"
    record = dist + "/RECORD"
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        members = {}
        folded = set()
        for info in archive.infolist():
            path = PurePosixPath(info.filename)
            assert not path.is_absolute() and path.parts and path.parts[0] in (name, dist)
            assert all(re.fullmatch(r"[A-Za-z0-9_.+-]+", p) and p not in (".", "..")
                       and not p.endswith(".") for p in path.parts)
            assert "\\" not in info.filename and "//" not in info.filename
            assert not stat.S_ISLNK(info.external_attr >> 16)
            if info.is_dir():
                continue
            key = path.as_posix()
            assert key.casefold() not in folded and info.file_size <= 4_000_000
            folded.add(key.casefold())
            members[key] = archive.read(info)
        assert sum(map(len, members.values())) <= 8_000_000
    assert record in members
    rows = list(csv.reader(io.StringIO(members[record].decode("utf-8"), newline="")))
    assert all(len(row) == 3 for row in rows)
    assert len({row[0] for row in rows}) == len(rows)
    assert {row[0] for row in rows} == set(members)
    for path, digest, size in rows:
        if path == record:
            assert not digest and not size
            continue
        actual = base64.urlsafe_b64encode(hashlib.sha256(members[path]).digest()).decode().rstrip("=")
        assert digest == "sha256=" + actual and int(size) == len(members[path])
    meta = email.message_from_bytes(members[dist + "/METADATA"])
    assert canonicalize_name(meta["Name"]) == name and meta["Version"] == version
    wheel_meta = email.message_from_bytes(members[dist + "/WHEEL"])
    assert wheel_meta["Root-Is-Purelib"].lower() == "true"
    assert wheel_meta.get_all("Tag") == ["py3-none-any"]
    assert any("license" in p.lower() or "copying" in p.lower() for p in members if p.startswith(dist + "/"))
    return members


def check_closure(site):
    packages = {}
    for p in site.glob("*.dist-info/METADATA"):
        meta = email.message_from_bytes(p.read_bytes())
        name = canonicalize_name(meta["Name"])
        assert name not in packages, "Duplicate installed distribution"
        packages[name] = meta
    environment = default_environment()
    environment.update(python_version="3.14", python_full_version="3.14.0",
                       os_name="nt", sys_platform="win32", platform_system="Windows",
                       platform_machine="AMD64")
    for name, meta in packages.items():
        for extra in ("", "cli") if name == "httpx" else ("",):
            for value in meta.get_all("Requires-Dist", []):
                requirement = Requirement(value)
                if requirement.marker and not requirement.marker.evaluate(dict(environment, extra=extra)):
                    continue
                key = canonicalize_name(requirement.name)
                assert key in packages and requirement.specifier.contains(packages[key]["Version"]), \
                    "Unsatisfied copied-runtime requirement: " + name + " -> " + key
    for name, version, *_ in WHEELS:
        assert packages[name]["Version"] == version
    assert "cli" in packages["httpx"].get_all("Provides-Extra", [])
    print("HTTPX_CONTROL_METADATA_CLOSURE=PASS extra=cli and default-runtime", flush=True)


SITE = "tool/python/Lib/site-packages/"
VENDOR_MANIFEST = "tool/httpx-cli-manifest.json"
OLD_OBJECTS = {
    SITE + "httpx": "b5f70325c4d2dd32d430d24da50c9dcebb66befa",
    SITE + "httpx-0.28.1.dist-info": "48754b75766d5ee34236d525ee24fa9b78150b79",
    SITE + "rich": "a59cff9310f174a58d3bbb01a5b5d42fd73804ce",
    SITE + "rich-15.0.0.dist-info": "618906839bbb3b7ead147864db78cc510ecd1d2f",
    SITE + "bin/httpx.exe": "9e9c5e3ebed410f14ecde4836de3655939b0f0e9",
    "tool/python-packages.in.txt": "c126a9d90f94ebbfeb58e6dd02ce4ef66643c0bc",
    "tool/python-packages.lock.txt": "264f7e7530da83d7555bb671e7021d8dc1be5a34",
}
OLD_DIRS = tuple(list(OLD_OBJECTS)[:4])
LAUNCHER = "bin/httpx.exe"


def plain(path, directory=False):
    for part in (*reversed(path.parents), path):
        st = part.lstat()
        assert not stat.S_ISLNK(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400
        if part == path and not directory:
            assert stat.S_ISREG(st.st_mode) and st.st_nlink == 1
        else:
            assert stat.S_ISDIR(st.st_mode)


def identity(data):
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def wheel_pins():
    return [{"name": n, "version": v, "size": z, "sha256": h,
             "url": f"https://files.pythonhosted.org/packages/{loc}/{n}-{v}-py3-none-any.whl"}
            for n, v, z, h, loc in WHEELS]


def launcher_record(launcher):
    digest = base64.urlsafe_b64encode(hashlib.sha256(launcher).digest()).decode().rstrip("=")
    return [LAUNCHER, "sha256=" + digest, str(len(launcher))]


def retain_launcher(old_entry, new_entry, old_record, wheel_record, launcher):
    # Keep the already-tracked vendor launcher only if its exact recorded bytes
    # and console target match. The portable CMD does not execute this EXE.
    for data in (old_entry, new_entry):
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read_string(data.decode("utf-8"))
        assert cfg.sections() == ["console_scripts"]
        assert dict(cfg["console_scripts"]) == {"httpx": "httpx:main"}
    row = launcher_record(launcher)
    rows = list(csv.reader(io.StringIO(old_record.decode("utf-8"), newline="")))
    assert [r for r in rows if r[0] == LAUNCHER] == [row]
    assert wheel_record.endswith(b"\n")
    assert not any(r[0] == LAUNCHER for r in csv.reader(io.StringIO(wheel_record.decode("utf-8"))))
    line = (",".join(row) + ("\r\n" if wheel_record.endswith(b"\r\n") else "\n")).encode("ascii")
    return wheel_record + line


def updated_lock(requirements, lock, validate):
    validate(lock, requirements)
    for old, new in ((b"httpx==0.28.1\n", b"httpx==0.29.0\nclick==8.5.1\n"),
                     (b"rich==15.0.0\n", b"rich==14.3.4\n")):
        assert requirements.count(old) == 1
        requirements = requirements.replace(old, new)
    lines = lock.decode("utf-8").splitlines()
    rows = {line.split("==", 1)[0]: line for line in lines[3:]}
    assert rows["httpx"].startswith("httpx==0.28.1 --hash=sha256:")
    assert rows["rich"].startswith("rich==15.0.0 --hash=sha256:") and "click" not in rows
    for name, version, _, digest, _ in WHEELS:
        rows[name] = f"{name}=={version} --hash=sha256:{digest}"
    lines[1] = "# requirements-sha256: " + hashlib.sha256(requirements).hexdigest()
    new_lock = ("\n".join(lines[:3] + [rows[n] for n in sorted(rows)]) + "\n").encode("utf-8")
    validate(new_lock, requirements)
    return requirements, new_lock


def check_vendored(root):
    site = root / SITE
    plain(site, True)
    manifest_path = root / VENDOR_MANIFEST
    plain(manifest_path)
    assert manifest_path.stat().st_size < 500_000
    manifest = json.loads(manifest_path.read_bytes())
    assert set(manifest) == {"schema", "wheels", "files", "httpx_wheel_record", "launcher"}
    assert manifest["schema"] == 1 and manifest["wheels"] == wheel_pins()
    launcher = site / LAUNCHER
    plain(launcher)
    assert identity(launcher.read_bytes()) == manifest["launcher"]
    # Pin the historical launcher independently of the generated manifest.
    raw = launcher.read_bytes()
    assert hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() == OLD_OBJECTS[SITE + LAUNCHER]
    actual = {}
    for name, version, *_ in WHEELS:
        dist = name + "-" + version + ".dist-info"
        members = {}
        for folder in (name, dist):
            top = site / folder
            plain(top, True)
            for current, dirs, files in os.walk(top, followlinks=False):
                for d in dirs:
                    plain(Path(current) / d, True)
                for f in files:
                    path = Path(current) / f
                    plain(path)
                    key = path.relative_to(site).as_posix()
                    assert key not in members
                    members[key] = path.read_bytes()
        record = dist + "/RECORD"
        record_bytes = members[record]
        if name == "httpx":
            original = manifest["httpx_wheel_record"]
            original_bytes = record_bytes[:original["size"]]
            assert identity(original_bytes) == original
            suffix = record_bytes[original["size"]:]
            assert list(csv.reader(io.StringIO(suffix.decode("ascii")))) == [launcher_record(raw)]
            record_bytes = original_bytes
        rows = list(csv.reader(io.StringIO(record_bytes.decode("utf-8"), newline="")))
        assert len(rows) == len(members) and {r[0] for r in rows} == set(members)
        for key, digest, size in rows:
            if key == record:
                assert not digest and not size
            else:
                encoded = base64.urlsafe_b64encode(hashlib.sha256(members[key]).digest()).decode().rstrip("=")
                assert digest == "sha256=" + encoded and int(size) == len(members[key])
        assert any("license" in p.lower() or "copying" in p.lower() for p in members if p.startswith(dist + "/"))
        actual.update({p: identity(b) for p, b in members.items()})
    assert actual == manifest["files"], "Tracked HTTPX closure differs from verified import inventory"
    for old in (site / "httpx-0.28.1.dist-info", site / "rich-15.0.0.dist-info"):
        assert not old.exists(), "Old distribution metadata retained"
    requirements = root / "tool/python-packages.in.txt"
    lock = root / "tool/python-packages.lock.txt"
    helper = root / "tool/python-lock.py"
    for path in (requirements, lock, helper):
        plain(path)
    lock_bytes = lock.read_bytes()
    runpy.run_path(str(helper))["validate_lock"](lock_bytes, requirements.read_bytes())
    for name, version, _, digest, _ in WHEELS:
        assert lock_bytes.decode("utf-8-sig").splitlines().count(
            f"{name}=={version} --hash=sha256:{digest}") == 1
    check_closure(site)
    # The same inventory applies to committed imports or the locked build overlay.
    runpy.run_path(str(helper))["validate_runtime"](root, requirements.read_bytes())
    print("HTTPX_FIXED_WHEEL_MEMBERS=PASS", flush=True)


def vendor_input_identity():
    return {"schema": 1, "mode": "fixed-wheel-build-inputs",
            "wheels": wheel_pins(), "old_git_objects": OLD_OBJECTS,
            "reviewed_run": 46291024495, "reviewed_base": "c926d7abb76834ca9851a9b8f4578e2c129aa5a3",
            "reviewed_tree": "26acb49095b2ee69a7d0882b02386fd7ed298bf9",
            "reviewed_patch_sha256": "ab69fa764e06a367f84873b431c645c0493895f81807749f96a72263af96e671"}


def validate_build_inputs(root, source_names, commit, git):
    assert not sys.flags.optimize, "Wheel checks require assertions enabled"
    plain(root / "tool/httpx-build-inputs.json")
    assert json.loads((root / "tool/httpx-build-inputs.json").read_bytes()) == vendor_input_identity()
    assert "tool/release-httpx-inputs.py" in source_names
    for path, sha in OLD_OBJECTS.items():
        assert git("rev-parse", commit + ":" + path).decode("ascii").strip() == sha, "Audited input drift: " + path
    # Only the old reviewed trees and two dependency files may be replaced.
    assert VENDOR_MANIFEST not in source_names
    assert not any(p.startswith((SITE + "click/", SITE + "click-", SITE + "httpx-0.29.0.dist-info/",
                                 SITE + "rich-14.3.4.dist-info/")) for p in source_names)


def construct_vendor(root, owned, source, source_names, opener, verified_wheels=None):
    """Return the fixed new bytes and the exact old tracked file set."""
    all_members = {}
    for pin in WHEELS:
        filename = pin[0] + "-" + pin[1] + "-py3-none-any.whl"
        if verified_wheels is None:
            wheel = acquire(opener, pin)
        else:
            # Same-run owned comparison already verified official PyPI
            # metadata, URL and bytes. Revalidate exact bytes independently.
            path = verified_wheels / filename
            plain(path)
            assert path.stat().st_size == pin[2]
            wheel = path.read_bytes()
            assert hashlib.sha256(wheel).hexdigest() == pin[3]
        members = verified_members(wheel, pin)
        with (owned / filename).open("xb") as stream:
            stream.write(wheel)
        assert not set(all_members).intersection(members)
        all_members.update(members)
    launcher = source(SITE + LAUNCHER)
    record = "httpx-0.29.0.dist-info/RECORD"
    original = all_members[record]
    all_members[record] = retain_launcher(source(SITE + "httpx-0.28.1.dist-info/entry_points.txt"),
        all_members["httpx-0.29.0.dist-info/entry_points.txt"],
        source(SITE + "httpx-0.28.1.dist-info/RECORD"), original, launcher)
    # Check actual metadata for every retained distribution, not only HTTPX.
    metadata_site = owned / "metadata"
    metadata_site.mkdir()
    for p in sorted(source_names):
        if re.fullmatch(re.escape(SITE) + r"[^/]+\.dist-info/METADATA", p) and not any(
                p.startswith(d + "/") for d in OLD_DIRS):
            dest = metadata_site / p[len(SITE):]
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(source(p))
    for p, data in all_members.items():
        if p.endswith(".dist-info/METADATA"):
            dest = metadata_site / p
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(data)
    check_closure(metadata_site)
    lock_helper = root / "tool/python-lock.py"
    plain(lock_helper)
    validate = runpy.run_path(str(lock_helper))["validate_lock"]
    req, lock = updated_lock(source("tool/python-packages.in.txt"),
                             source("tool/python-packages.lock.txt"), validate)
    manifest = {"schema": 1, "wheels": wheel_pins(),
                "files": {p: identity(b) for p, b in all_members.items()},
                "httpx_wheel_record": identity(original), "launcher": identity(launcher)}
    additions = {SITE + p: b for p, b in all_members.items()}
    additions.update({"tool/python-packages.in.txt": req, "tool/python-packages.lock.txt": lock,
                      VENDOR_MANIFEST: (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode("utf-8")})
    old_paths = {p for p in source_names if any(p.startswith(d + "/") for d in OLD_DIRS)}
    assert old_paths and all(any(p.startswith(d + "/") for d in OLD_DIRS) for p in old_paths)
    return additions, old_paths


def release_overlay(root, source_names, commit, git, owned, offline_wheels=None):
    """Stage only verified build inputs, never install into the checkout."""
    validate_build_inputs(root, source_names, commit, git)
    plain(owned, True)
    if offline_wheels is not None:
        plain(offline_wheels, True)
        assert {p.name for p in offline_wheels.iterdir()} == {
            n + "-" + v + "-py3-none-any.whl" for n, v, *_ in WHEELS}
    def source(path):
        # Git bytes were already verified against the clean tracked checkout.
        return git("show", commit + ":" + path)
    opener = None
    if offline_wheels is None:
        cert = owned / "cacert.pem"
        cert.write_bytes(source(SITE + "certifi/cacert.pem"))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(cert))))
    additions, old_paths = construct_vendor(root, owned, source, source_names, opener, offline_wheels)
    changed = old_paths - additions.keys()
    changed |= {p for p,data in additions.items() if p not in source_names or source(p) != data}
    assert len(changed)==60, "Fixed wheel delta differs from reviewed 60-file candidate"
    return additions, old_paths, changed
