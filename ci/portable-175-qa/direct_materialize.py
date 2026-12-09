"""Direct hydration from authenticated LFS cache for an isolated QA checkout.

No GitHub operations, modified source commit, weakened packer, or Windows smudge
to write files. The packer still enforces its ordinary clean-tree checks.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
SAFE_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]*\Z")
PATH_BLOCK = re.compile(r'(^|/)(?:\.\.?)(?:/|$)|[\x00-\x1f\x7f\\:*?"<>|]')
REPARSE = 0x400
LFS_HEADER = b"version https://git-lfs.github.com/spec/v1\n"
DERIVED = {"codex.exe", "codex-code-mode-host.exe", "codex-command-runner.exe",
           "codex-windows-sandbox-setup.exe", "codex-path/rg.exe"}
OLD_EXTRA = {"tool/bin/rg.exe", "tool/node/node.exe"}


class StageError(ValueError):
    """Log a stable gate and optionally a verified relative tracked path."""
    def __init__(self, gate, rel=None, **fields):
        self.detail = {"gate": gate, **({"tracked_path": rel} if rel else {}), **fields}
        super().__init__("DIRECT_STAGE_FAILURE=" + json.dumps(self.detail, sort_keys=True, ensure_ascii=True))


def git(git_command, env, *a, data=None):
    p = subprocess.run([*map(str, git_command), *a], env=env, input=data,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if p.returncode:
        raise StageError("git_command", operation=a[0], status=p.returncode)
    return p.stdout


def git_oid(data):
    return hashlib.sha1(b"blob "+str(len(data)).encode("ascii")+b"\0"+data).hexdigest()


def safe_parts(rel):
    if (not rel or rel.startswith("/") or PATH_BLOCK.search(rel)
            or any(not p or p.endswith((" ", ".")) for p in rel.split("/"))):
        raise StageError("invalid_tracked_name")
    return rel.split("/")


def check_path(root: Path, parts, rel, *, last_dir=False):
    path = root
    for i, part in enumerate(parts):
        path = path / part
        try:
            s = path.lstat()
        except OSError as e:
            raise StageError("missing_or_inaccessible_path", rel, errno=e.errno) from None
        if getattr(s, "st_file_attributes", 0) & REPARSE:
            raise StageError("reparse_point", rel)
        last = i == len(parts) - 1
        if not ((last and not last_dir and stat.S_ISREG(s.st_mode)) or
                ((not last or last_dir) and stat.S_ISDIR(s.st_mode))):
            raise StageError("unexpected_path_type", rel)
        if last and not last_dir and s.st_nlink != 1:
            raise StageError("unexpected_hard_link", rel)
    return path


def check_root(root):
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise StageError("stage_root_not_canonical")
    for path in (*reversed(root.parents), root):
        s = path.lstat()
        if not stat.S_ISDIR(s.st_mode) or getattr(s, "st_file_attributes", 0) & REPARSE:
            raise StageError("stage_root_not_ordinary")


def byte_file(path, rel, kind, expected_size=None, expected=None, destination=None):
    with path.open("rb") as f:
        before = os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise StageError("unexpected_open_file", rel)
        if kind == "git_blob":
            h = hashlib.sha1(b"blob "+str(before.st_size).encode("ascii")+b"\0")
        else:
            h = hashlib.sha256()
        n = 0
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
            n += len(block)
            if destination:
                destination.write(block)
        after = os.fstat(f.fileno())
    if any(getattr(before,k) != getattr(after,k) for k in
            ("st_dev","st_ino","st_size","st_mtime_ns","st_nlink")):
        raise StageError("file_changed_while_reading", rel)
    if (n != before.st_size or (expected_size is not None and n != expected_size)
            or (expected is not None and h.hexdigest() != expected)):
        raise StageError(kind, rel, checked_size=n, expected_size=expected_size)
    return h.hexdigest()


def source_inventory(git_command, env, tree):
    verified = git(git_command, env, "rev-parse", "HEAD^{tree}").decode("ascii").strip()
    if verified != tree or not HEX40.fullmatch(verified):
        raise StageError("wrong_source_tree")
    result = {}
    for row in git(git_command, env, "ls-tree", "-rz", "--full-tree", tree).split(b"\0"):
        if not row:
            continue
        header, name = row.split(b"\t", 1)
        mode, objtype, oid = header.decode("ascii").split()
        rel = name.decode("utf-8")
        safe_parts(rel)
        if mode not in ("100644", "100755") or objtype != "blob" or not HEX40.fullmatch(oid):
            raise StageError("unexpected_source_object", rel)
        if rel in result:
            raise StageError("duplicate_source_path", rel)
        result[rel] = (mode, oid)
    if len(result) == 0 or len({n.casefold() for n in result}) != len(result):
        raise StageError("duplicate_windows_source_path")
    return result


def lfs_inventory(git_command, env, source):
    rows = json.loads(git(git_command, env, "lfs", "ls-files", "--json", "HEAD"))["files"]
    result = {}
    for i in rows:
        rel, h, n = i["name"], i["oid"], i["size"]
        parts = safe_parts(rel)
        if rel not in source or rel in result or not all(SAFE_PART.fullmatch(p) for p in parts):
            raise StageError("unplanned_lfs_member")
        if not (rel.startswith("b01/") or rel in DERIVED or rel in OLD_EXTRA):
            raise StageError("unplanned_lfs_member", rel)
        if i.get("oid_type") != "sha256" or not HEX64.fullmatch(h) or type(n) is not int or n < 0:
            raise StageError("invalid_lfs_metadata", rel)
        pointer = LFS_HEADER+f"oid sha256:{h}\nsize {n}\n".encode("ascii")
        if git_oid(pointer) != source[rel][1]:
            raise StageError("lfs_pointer_disagrees_with_git", rel)
        result[rel] = (h, n, pointer)
    if len(result) != 312 or not (DERIVED|OLD_EXTRA) <= result.keys():
        raise StageError("inventory_scope_mismatch", count=len(result))
    return result


def cache_path(repo, oid, rel):
    return check_path(repo, [".git","lfs","objects",oid[:2],oid[2:4],oid], rel)


def seed_official_cache(repo, oid, size, rel, data):
    # Fresh stage only. Never overwrite an existing cache entry that fails its
    # exact digest. This needs neither a smudge nor a standalone clean process.
    parent = check_path(repo, [".git","lfs","objects"], rel, last_dir=True)
    for component in (oid[:2], oid[2:4]):
        try:
            (parent/component).mkdir()
        except FileExistsError:
            pass
        parent = check_path(parent, [component], rel, last_dir=True)
    path = parent/oid
    try:
        with path.open("xb") as out:
            out.write(data)
    except FileExistsError:
        pass
    byte_file(cache_path(repo,oid,rel), rel, "official_cache_pin",
              expected_size=size, expected=oid)


def validate_regular_members(repo, source, exclude):
    for rel, (_, oid) in source.items():
        if rel not in exclude:
            path = check_path(repo, safe_parts(rel), rel)
            byte_file(path, rel, "git_blob", expected=oid)


def validate_prefill(repo, source, lfs):
    # No writes to product/worktree paths until all pins are checked.
    for rel, (oid, size, pointer) in lfs.items():
        path = check_path(repo, safe_parts(rel), rel)
        if path.stat().st_size != len(pointer) or path.read_bytes() != pointer:
            raise StageError("expected_exact_unhydrated_pointer", rel, expected_size=len(pointer))
        cached = cache_path(repo, oid, rel)
        byte_file(cached, rel, "lfs_cache_pin", expected_size=size, expected=oid)
    validate_regular_members(repo, source, lfs)


def direct_copy(repo, rel, oid, size, pointer):
    path = check_path(repo, safe_parts(rel), rel)
    if path.stat().st_size != len(pointer) or path.read_bytes() != pointer:
        raise StageError("pointer_changed_before_copy", rel)
    cached = cache_path(repo, oid, rel)
    fd, tempname = tempfile.mkstemp(prefix=".portable-stage-", dir=path.parent)
    t = Path(tempname)
    try:
        with os.fdopen(fd, "wb") as dst:
            byte_file(cached, rel, "lfs_copy_input_pin", expected_size=size,
                      expected=oid, destination=dst)
        os.replace(t, path)
    finally:
        t.unlink(missing_ok=True)


def verify_worktree(repo, source, lfs):
    validate_regular_members(repo, source, lfs)
    for rel, (oid, size, _) in lfs.items():
        path = check_path(repo, safe_parts(rel), rel)
        byte_file(path, rel, "lfs_worktree_pin", expected_size=size, expected=oid)


def configure_pinned_local_cache(repo, git_command, env):
    check_root(repo)
    git(git_command, env, "config", "--local", "lfs.storage", str(repo/".git/lfs"))


def stage_exact_tree(repo, git_command, env, rebuilt, tree, *, report=print):
    check_root(repo)
    source = source_inventory(git_command, env, tree)
    lfs = lfs_inventory(git_command, env, source)
    if set(rebuilt) != DERIVED:
        raise StageError("unexpected_official_payload_inventory")
    for rel, data in sorted(rebuilt.items()):
        h, size, pointer = lfs[rel]
        if len(data) != size or hashlib.sha256(data).hexdigest() != h:
            raise StageError("official_payload_pin", rel)
        seed_official_cache(repo, h, size, rel, data)
    validate_prefill(repo, source, lfs)
    report(f"DIRECT_STAGE_INPUTS_OK tracked={len(source)} lfs={len(lfs)}")
    for rel, (oid,size,pointer) in lfs.items():
        direct_copy(repo, rel, oid, size, pointer)
    verify_worktree(repo, source, lfs)
    report(f"DIRECT_STAGE_BYTES_OK tracked={len(source)} lfs={len(lfs)}")
    # Git runs the clean direction to refresh index stat values, and the
    # resulting index MUST equal the pinned tree before using the stock packer.
    paths = b"\0".join(n.encode("utf-8") for n in sorted(lfs))+b"\0"
    strict_git = [*git_command, "-c", "lfs.url=file:///__portable_qa_lfs_cache_only__/"]
    git(strict_git,env,"--literal-pathspecs","add","--renormalize",
        "--pathspec-from-file=-","--pathspec-file-nul",data=paths)
    index = git(git_command,env,"write-tree").decode("ascii").strip()
    if index != tree:
        changed = git(git_command,env,"diff","--cached","--name-only","-z").split(b"\0")
        approved={p.encode("utf-8") for p in source}
        bad = next((r.decode("utf-8") for r in changed if r in approved), None)
        raise StageError("renormalized_index_differs", bad)
    if git(git_command,env,"status","--porcelain=v1","--untracked-files=no"):
        raise StageError("unchanged_product_clean_tree_gate")
    report(f"DIRECT_STAGE_CANONICAL_INDEX_OK tree={index}")
    return source, lfs
