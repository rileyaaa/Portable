"""Expose package-local skill guides to agy without copying their scripts or enabling plugins."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

import yaml


# The APK router requires the Codex plugin. The user's MuMu guide requires the
# Codex-specific native ADB profile guard. Leave both originals entirely alone.
CODEX_ONLY = {"apk-test-router", "mumu-adb"}
ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
PREFIX = "antigravity-"
RESERVED = {"nul", "prn", "aux", "con", *(f"com{i}" for i in range(1, 10)),
            *(f"lpt{i}" for i in range(1, 10))}


def check(path, directory=False, missing=False):
    """Inspect ancestors before the leaf, without following reparse points."""
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            if missing:
                return False
            raise
        is_dir = entry != path or directory
        ordinary = stat.S_ISDIR(info.st_mode) if is_dir else (
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        if not ordinary or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Unsafe portable skill path: {entry}")
    return True


def mkdir(path):
    if not check(path, directory=True, missing=True):
        path.mkdir(parents=True, exist_ok=True)
        check(path, directory=True)


@contextmanager
def exclusive(lock):
    check(lock, missing=True)
    # The OS releases this lock after an interrupted launch. Leave the inode in
    # place so overlapping processes cannot lock different files with this name.
    with lock.open("a+b") as stream:
        check(lock)
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def atomic_write(path, content, *, new=False):
    check(path, missing=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".portable-skills-", suffix=".tmp")
    temp = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if new and check(path, missing=True):
            raise FileExistsError(path)
        if new:
            # On supported Windows local NTFS rename refuses an existing target.
            os.rename(temp, path)
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def valid_id(name):
    return (isinstance(name, str) and len(name) <= 64 and ID.fullmatch(name)
            and name not in CODEX_ONLY
            and name not in RESERVED)


def adapter_name(name):
    if len(PREFIX + name) <= 64:
        return PREFIX + name
    return PREFIX + name[:36] + "-" + hashlib.sha256(name.encode()).hexdigest()[:15]


def guide(name, description):
    adapter = adapter_name(name)
    text = (f"---\nname: {adapter}\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n\n"
            "For this explicitly requested task, open the maintained guide using PowerShell:\n\n"
            "```powershell\n$root = $env:ANTIGRAVITY_PORTABLE_ROOT\n"
            f"$SkillDir = Join-Path $root 'home\\skills\\{name}'\n"
            "$python = Join-Path $root 'tool\\python\\python.exe'\n"
            "Get-Content -LiteralPath (Join-Path $SkillDir 'SKILL.md') -Raw -Encoding UTF8\n```\n\n"
            "Resolve referenced scripts and resources from that original directory. "
            "In shared examples substitute $root for $env:CODEX_INSTALL_DIR and $python for "
            "$env:CODEX_PYTHON (invoke with & $python -I -B). Use $SkillDir for resources, "
            "including paths expressed relative to the Codex skills directory. "
            "Keep all task authorization and file-boundary requirements of the source guide. "
            "Codex-specific environment setup, plugin and MCP configuration examples apply only inside Codex. "
            "Leave both clients' settings, credentials and extensions alone. "
            "Skill discovery starts no tools or services.\n")
    return text.encode("utf-8")


def discover(source):
    check(source, directory=True)
    result = {}
    for entry in sorted(source.iterdir()):
        name = entry.name
        if not valid_id(name):
            continue
        info = entry.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Linked portable skill entry: {entry}")
        if not stat.S_ISDIR(info.st_mode):
            continue
        check(entry, directory=True)
        original = entry / "SKILL.md"
        if not check(original, missing=True):
            continue
        try:
            with original.open("rb") as stream:
                # Read front matter only. The maintained body may be long and is
                # read by the client only after the user selects the skill.
                if stream.readline(16).decode("utf-8-sig").strip() != "---":
                    raise ValueError("missing front matter")
                header = bytearray()
                while len(header) < 65536:
                    line = stream.readline(65536 - len(header))
                    if line.rstrip() == b"---":
                        break
                    if not line:
                        raise ValueError("unterminated front matter")
                    header.extend(line)
                else:
                    raise ValueError("oversized front matter")
            meta = yaml.safe_load(bytes(header).decode("utf-8"))
            description = meta.get("description") if isinstance(meta, dict) else None
            if not isinstance(description, str) or not description.strip():
                raise ValueError("missing description")
        except (yaml.YAMLError, ValueError):
            # Leave an existing adapter alone while a custom guide is being edited.
            print(f"Antigravity skill skipped (invalid front matter): {name}", file=sys.stderr)
            result[name] = None
            continue
        result[name] = guide(name, description.strip())
    return result


def fingerprint(path):
    if not check(path, missing=True):
        return None
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_state(path):
    if not check(path, missing=True):
        return {}, {}
    data = json.loads(path.read_bytes())
    if (not isinstance(data, dict) or set(data) != {"version", "installed", "pending"}
            or data["version"] != 1):
        raise ValueError("Invalid Antigravity skill state")
    for field in ("installed", "pending"):
        entries = data[field]
        if not isinstance(entries, dict) or any(
                not valid_id(key) or not (field == "pending" and digest is None
                or isinstance(digest, str) and DIGEST.fullmatch(digest))
                for key, digest in entries.items()):
            raise ValueError("Invalid Antigravity skill ownership record")
    return data["installed"], data["pending"]


def save_state(path, installed, pending):
    data = {"version": 1, "installed": installed, "pending": pending}
    atomic_write(path, (json.dumps(data, sort_keys=True) + "\n").encode())


def sync(root, profile):
    if not root.is_absolute() or profile != root / "antigravity/home" or ".." in root.parts:
        raise ValueError("Expected this package's antigravity/home profile")
    mkdir(profile)
    with exclusive(profile / ".portable-skills.lock"):
        source = discover(root / "home/skills")
        target = profile / ".gemini/config/skills"
        mkdir(target)
        state = profile / ".portable-skills.json"
        installed, interrupted = load_state(state)

        def destination(name):
            return target / adapter_name(name) / "SKILL.md"

        # Recover completed writes from a previously interrupted batch. A different
        # on-disk digest is an independent user file or edit and is never adopted.
        for name, digest in interrupted.items():
            if fingerprint(destination(name)) == digest:
                if digest is None:
                    installed.pop(name, None)
                else:
                    installed[name] = digest

        pending = {}
        for name in sorted(source.keys() | installed.keys()):
            if name in source and source[name] is None:
                continue
            path = destination(name)
            observed = fingerprint(path)
            if observed != installed.get(name):
                continue  # A collision, edit, or explicit user deletion.
            if name not in source:
                pending[name] = None
            else:
                desired = hashlib.sha256(source[name]).hexdigest()
                if desired != observed:
                    pending[name] = desired

        if pending:
            save_state(state, installed, pending)
            for name, digest in pending.items():
                path = destination(name)
                if fingerprint(path) != installed.get(name):
                    continue
                if digest is None:
                    path.unlink()
                    # Nonempty directories and all additional user files survive.
                    if not any(path.parent.iterdir()):
                        path.parent.rmdir()
                    installed.pop(name)
                else:
                    mkdir(path.parent)
                    atomic_write(path, source[name], new=name not in installed)
                    installed[name] = digest
        if pending or interrupted:
            save_state(state, installed, {})


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("Pass the current package's Antigravity home")
        sync(Path(__file__).absolute().parents[1], Path(sys.argv[1]))
    except (ValueError, OSError) as error:
        print(f"Antigravity skill discovery failed: {error}", file=sys.stderr)
        sys.exit(1)
