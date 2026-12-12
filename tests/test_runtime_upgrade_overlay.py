#!/usr/bin/env python3
"""Offline regression for the maintainer-only runtime upgrade overlay.

Run with Python and local Git + Git LFS. All repos, objects, and the fake
release archive live in this run's temporary directory. No remotes, network,
PowerShell, customer data, or real runtime binaries are used.
"""
from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / ".github/maintenance/01-upgrade-runtime.py"
OLD, NEW = "0.1.0", "0.2.0"
TAG = f"rust-v{NEW}"
RELEASE = f"https://github.com/openai/codex/releases/tag/{TAG}"
META = f"https://api.github.com/repos/openai/codex/releases/tags/{TAG}"
LICENSES = {
    "LICENSE": b"Synthetic license text for an offline regression. " * 25 + b"\n",
    "NOTICE": b"Synthetic notice text for an offline regression.\n",
}


def load_upgrader():
    spec = importlib.util.spec_from_file_location("upgrade_runtime_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def write_files(root, files):
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)


def snapshot(root, paths):
    state = {}
    for rel in paths:
        path = root / rel
        st = path.stat()
        state[rel] = (path.read_bytes(), st.st_dev, st.st_ino, st.st_nlink, st.st_mode)
    return state


def fail_on_network(*_args, **_kwargs):
    raise AssertionError("The fixture must not reach a real network endpoint")


def run_entrypoint(upgrader, argv, responses, *, stdout=None):
    def fake_response(url):
        if url not in responses:
            raise AssertionError("Unexpected metadata/license lookup: " + url)
        return responses[url].encode("utf-8")

    with (patch.object(sys, "argv", [str(SCRIPT), *argv]),
          patch.object(upgrader, "github_request", fake_response),
          patch.object(upgrader.urllib.request.OpenerDirector, "open", fail_on_network),
          redirect_stdout(stdout if stdout is not None else io.StringIO())):
        return upgrader.main()


def interrupted_child(args):
    adapter = load_upgrader()
    with Path(args[0]).open(encoding="utf-8") as f:
        responses = json.load(f)
    write = adapter.write_new
    calls = 0

    def stop_during_second_payload(path, body):
        nonlocal calls
        calls += 1
        if calls == 2:
            with path.open("xb") as f:
                f.write(body[:7])
                f.flush()
                os.fsync(f.fileno())
            os._exit(89)
        write(path, body)

    with patch.object(adapter, "write_new", stop_during_second_payload):
        run_entrypoint(adapter, args[1:], responses)
    raise AssertionError("Fixture did not interrupt the second payload")


class RuntimeUpgradeOverlayTest(unittest.TestCase):
    def setUp(self):
        for tool in ("git", "git-lfs"):
            self.assertIsNotNone(shutil.which(tool), f"{tool} is required for the actual index test")
        self.upgrade = load_upgrader()
        tmp = tempfile.TemporaryDirectory(prefix="portable-upgrade-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "fresh source"
        self.candidate = self.root / "candidate overlay"
        self.plan = self.root / "official-plan.json"
        self.archive = self.root / "synthetic.tar.gz"
        self.responses_file = self.root / "mock-responses.json"

        # Make this fixture independent of an operator's repository, config,
        # Git LFS smudge, hooks, attributes and Git environment.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("GIT_", "GIT_LFS_")) and k != "UPGRADE_CHANGELOG_DATE"}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_ATTR_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                   GIT_LFS_SKIP_SMUDGE="1", UPGRADE_CHANGELOG_DATE="2001-01-02")
        config = patch.dict(os.environ, env, clear=True)
        config.start()
        self.addCleanup(config.stop)
        self.make_checkout()
        self.make_release_inputs()

    def git(self, worktree, *args):
        run = subprocess.run(["git", "-C", str(worktree), *args], capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", errors="replace"))
        return run.stdout

    def make_checkout(self):
        u = self.upgrade
        self.source.mkdir()
        self.git(self.source, "init", "-q")
        self.git(self.source, "config", "user.name", "Offline Fixture")
        self.git(self.source, "config", "user.email", "fixture@example.invalid")
        self.git(self.source, "config", "core.autocrlf", "true")
        hooks = self.root / "empty hooks"
        hooks.mkdir()
        self.git(self.source, "config", "core.hooksPath", str(hooks))
        self.git(self.source, "config", "filter.lfs.process", "git-lfs filter-process")
        self.git(self.source, "config", "filter.lfs.required", "true")
        self.assertEqual(self.git(self.source, "remote"), b"")
        before = {n: ("baseline for " + n + "\r\n").encode("utf-8") for n in u.ALLOWED}
        for name, contents in LICENSES.items():
            before[f"tool/licenses/codex/{name}"] = contents.replace(b"\n", b"\r\n")
        pins = {n: {"sha256": sha256(before[n])} for n in u.UPSTREAM}
        before["tool/runtime-manifest.json"] = json.dumps({
            "version": OLD, "target": u.TARGET, "files": pins,
            "excluded_components": {"voice": {}, "duplicate_sandbox_resources": {},
                                    "standalone_exec_server": {}},
        }).encode("utf-8") + b"\r\n"
        launcher = (
            f"# {OLD} {OLD} {OLD}\r\n"
            + "".join(f'${n} = "{"a" * 64}"\r\n' for n in
                      ("ExpectedRuntimeManifestSha256", "ExpectedCodexSha256",
                       "ExpectedCodeModeHostSha256"))
            + "return @('--no-daemon') + @($LaunchArgs)\r\n"
        ).encode("utf-8")
        before.update({n: launcher for n in u.MODE_LAUNCHERS})
        before.update({n: f"# {OLD} {OLD}\r\n".encode() for n in u.MODE_ENVS})
        before["login-json.ps1"] = (f"'{pins['codex.exe']['sha256']}' = '{OLD}'\r\n").encode()
        before["tool/package-release.py"] = f'AI_CODEX_VERSION = "{OLD}"\n'.encode()
        before["tests/check_r4_launcher_policy.py"] = f"manifest['version'] == '{OLD}'\n".encode()
        before["tests/test_runtime_preflight.ps1"] = f"# {OLD} {OLD} {OLD}\r\n".encode()
        before["README.md"] = (f"当前主客户端与 Code Mode Host 均为官方 **{OLD}**\r\n"
                               f"已按 {OLD} 核对查找顺序\r\n").encode("utf-8")
        before["DEVELOPMENT.md"] = "# 开发与维护记录\r\n\r\nOffline fixture.\r\n".encode("utf-8")
        attrs = "".join(f"{n} filter=lfs diff=lfs merge=lfs -text\n" for n in u.UPSTREAM)
        attrs += "*.ps1 text eol=crlf\n"
        write_files(self.source, {**before, ".gitattributes": attrs.encode()})
        self.git(self.source, "add", "--", ".")
        self.git(self.source, "commit", "-qm", "Independent synthetic baseline")
        self.base = self.git(self.source, "rev-parse", "HEAD").decode().strip()
        self.original = snapshot(self.source, u.ALLOWED)
        self.index = (self.source / ".git/index").read_bytes()
        # This is real git-lfs, not a fake clean filter or a fixture-written pointer.
        pointer = self.git(self.source, "show", ":codex.exe")
        self.assertIn(sha256(before["codex.exe"]).encode(), pointer)
        self.assertNotEqual(pointer, before["codex.exe"])
        self.assert_original_unchanged()

    def make_release_inputs(self):
        u = self.upgrade
        bins = {}
        for i, n in enumerate(u.UPSTREAM):
            # Satisfy the container/PE bookkeeping parser only. The fixture has
            # neither executable sections nor usable product code.
            body = bytearray(hashlib.shake_256(f"fixture-{i}".encode()).digest(65536))
            body[:2] = b"MZ"
            struct.pack_into("<I", body, 0x3c, 0x80)
            body[0x80:0x84] = b"PE\0\0"
            body[0x84:0x98] = b"\0" * 20
            struct.pack_into("<H", body, 0x84, 0x8664)
            bins[n] = bytes(body)
        members = {u.UPSTREAM[n]: data for n, data in bins.items()}
        members["codex-package.json"] = json.dumps({
            "layoutVersion": 1, "version": NEW, "target": u.TARGET, "variant": "codex",
            "entrypoint": "bin/codex.exe", "resourcesDir": "codex-resources", "pathDir": "codex-path",
        }).encode("utf-8")
        with tarfile.open(self.archive, "w:gz") as tar:
            for n, body in members.items():
                item = tarfile.TarInfo(n)
                item.size = len(body)
                tar.addfile(item, io.BytesIO(body))
        contents = {u.ARCHIVE: self.archive.read_bytes()}
        contents.update({name: bins[n] for n, name in u.RAW_ASSETS.items()})
        metadata = {"tag_name": TAG, "draft": False, "prerelease": False, "assets": [
            {"name": name, "digest": "sha256:" + sha256(body), "size": len(body),
             "browser_download_url": f"https://github.com/openai/codex/releases/download/{TAG}/{name}"}
            for name, body in contents.items()
        ]}
        self.responses = {META: json.dumps(metadata), **{
            f"https://raw.githubusercontent.com/openai/codex/{TAG}/{n}": b.decode("utf-8")
            for n, b in LICENSES.items()
        }}
        self.responses_file.write_text(json.dumps(self.responses), encoding="utf-8")

    def assert_original_unchanged(self):
        env = os.environ.copy()
        env["GIT_OPTIONAL_LOCKS"] = "0"
        status = subprocess.check_output(["git", "-C", str(self.source), "status", "--porcelain"],
                                         env=env)
        self.assertEqual(status, b"")
        self.assertEqual(snapshot(self.source, self.upgrade.ALLOWED), self.original)
        self.assertEqual((self.source / ".git/index").read_bytes(), self.index)
        self.assertEqual(self.git(self.source, "rev-parse", "HEAD").decode().strip(), self.base)

    def make_plan(self):
        self.assertEqual(run_entrypoint(self.upgrade, [
            "--metadata", "--repo", str(self.source), "--plan", str(self.plan),
            "--release-url", RELEASE,
        ], self.responses), 0)

    def apply_args(self, candidate):
        return ["--apply", "--repo", str(self.source), "--version", NEW, "--plan", str(self.plan),
                "--archive", str(self.archive), "--candidate-dir", str(candidate)]

    def seal_candidate(self):
        if not self.plan.exists():
            self.make_plan()
        self.assertEqual(run_entrypoint(self.upgrade, self.apply_args(self.candidate), self.responses), 0)
        self.assert_original_unchanged()

    def promote(self):
        target = self.root / "separate promotion"
        self.git(self.source, "worktree", "add", "--detach", str(target), self.base)
        receipt = json.loads((self.candidate / "candidate.json").read_bytes())
        self.assertEqual(set(receipt["files"]), self.upgrade.ALLOWED)
        payload = self.candidate / "payload"
        changes = {rel: (payload / rel).read_bytes() for rel in receipt["files"]}
        write_files(target, changes)  # The test, like the operator, explicitly copies exact bytes.
        self.git(target, "add", "--", *changes)
        return target, changes

    def index_check(self, target, candidate=None, stdout=None):
        return run_entrypoint(self.upgrade, [
            "--check-index", "--repo", str(target), "--candidate-dir",
            str(self.candidate if candidate is None else candidate),
        ], {}, stdout=stdout)

    def test_documented_promotion_and_original_crlf_noop(self):
        self.seal_candidate()
        target, changes = self.promote()
        names = self.git(target, "diff", "--cached", "--name-only", "-z").split(b"\0")
        self.assertNotIn(b"tool/licenses/codex/LICENSE", names)
        self.assertNotIn(b"tool/licenses/codex/NOTICE", names)
        self.assertIn(b"run-codex.ps1", names)
        self.assertIn(b"\r\n", self.original["tool/licenses/codex/LICENSE"][0])
        self.assertEqual(changes["tool/licenses/codex/LICENSE"], LICENSES["LICENSE"])
        self.assertEqual(self.git(target, "show", ":tool/licenses/codex/LICENSE"), LICENSES["LICENSE"])
        self.assertIn(sha256(changes["codex.exe"]).encode(), self.git(target, "show", ":codex.exe"))
        log = io.StringIO()
        self.assertEqual(self.index_check(target, stdout=log), 0)
        self.assertIn("STAGED_EXACT_ALLOWLIST=PASS", log.getvalue())
        self.assertIn("STAGED_LFS_OID_SIZE_AND_MANIFEST_HASHES=PASS", log.getvalue())
        self.assert_original_unchanged()

    def test_git_normalization_does_not_mask_staged_or_worktree_edits(self):
        self.seal_candidate()
        target, changes = self.promote()
        name = "run-codex.ps1"
        path = target / name
        self.assertEqual(self.git(target, "show", ":" + name), changes[name].replace(b"\r\n", b"\n"))
        path.write_bytes(changes[name] + b"# modified staged content\r\n")
        self.git(target, "add", "--", name)
        path.write_bytes(changes[name])
        with self.assertRaisesRegex(RuntimeError, "Staged bytes differ"):
            self.index_check(target)
        self.git(target, "add", "--", name)
        path.write_bytes(changes[name].replace(b"\r\n", b"\n"))
        with self.assertRaisesRegex(RuntimeError, "Working copy differs"):
            self.index_check(target)
        self.assert_original_unchanged()

    def test_incomplete_or_extra_staged_paths_are_refused(self):
        self.seal_candidate()
        target, _ = self.promote()
        self.git(target, "restore", "--staged", "--", "env.ps1")
        with self.assertRaisesRegex(RuntimeError, "Staged bytes differ|complete candidate"):
            self.index_check(target)
        self.git(target, "add", "--", "env.ps1")
        write_files(target, {"not-a-runtime-input.txt": b"Do not stage this.\n"})
        self.git(target, "add", "--", "not-a-runtime-input.txt")
        with self.assertRaisesRegex(RuntimeError, "complete candidate"):
            self.index_check(target)
        self.assert_original_unchanged()

    def test_overlaps_checkout_ancestor_and_common_git_are_refused(self):
        self.make_plan()
        for bad in (self.source / "inside", self.root, self.source / ".git" / "inside"):
            with self.subTest(path=bad):
                with self.assertRaisesRegex(RuntimeError, "may not overlap"):
                    run_entrypoint(self.upgrade, self.apply_args(bad), self.responses)
        self.assertFalse((self.source / "inside").exists())
        self.assertFalse((self.source / ".git" / "inside").exists())
        self.assertFalse((self.root / "payload").exists())
        self.assert_original_unchanged()
        self.seal_candidate()
        target, _ = self.promote()
        with self.assertRaisesRegex(RuntimeError, "may not overlap"):
            self.index_check(target, self.source / ".git" / "inside")
        self.assert_original_unchanged()

    def test_abrupt_process_write_keeps_unready_and_new_destination_works(self):
        self.make_plan()
        command = [sys.executable, "-B", str(Path(__file__).resolve()), "--interrupt-child",
                   str(self.responses_file), *self.apply_args(self.candidate)]
        child = subprocess.run(command, capture_output=True, timeout=60)
        self.assertEqual(child.returncode, 89, child.stderr.decode("utf-8", errors="replace"))
        payload = self.candidate / "payload"
        self.assertEqual(len([p for p in payload.rglob("*") if p.is_file()]), 2)
        self.assertIn(7, [p.stat().st_size for p in payload.rglob("*") if p.is_file()])
        self.assertFalse(any(self.candidate.glob("READY.*")))
        with self.assertRaisesRegex(RuntimeError, "Incomplete candidate"):
            self.index_check(self.source)
        old = self.candidate
        before = {p.relative_to(old): p.read_bytes() for p in old.rglob("*") if p.is_file()}
        with self.assertRaises(FileExistsError):
            run_entrypoint(self.upgrade, self.apply_args(old), self.responses)
        self.assertEqual({p.relative_to(old): p.read_bytes() for p in old.rglob("*") if p.is_file()}, before)
        self.candidate = self.root / "fresh retry candidate"
        self.seal_candidate()
        target, _ = self.promote()
        self.assertEqual(self.index_check(target), 0)
        self.assert_original_unchanged()

    def test_failed_after_receipt_never_seals(self):
        self.make_plan()
        mkdir = Path.mkdir

        def fail_sealing(path, *args, **kwargs):
            if path.parent == self.candidate and path.name.startswith("READY."):
                raise OSError("injected publication marker failure")
            return mkdir(path, *args, **kwargs)

        with patch.object(Path, "mkdir", fail_sealing):
            with self.assertRaisesRegex(OSError, "marker failure"):
                run_entrypoint(self.upgrade, self.apply_args(self.candidate), self.responses)
        self.assertTrue((self.candidate / "candidate.json").is_file())
        self.assertFalse(any(self.candidate.glob("READY.*")))
        with self.assertRaisesRegex(RuntimeError, "Incomplete candidate"):
            self.index_check(self.source)
        self.assert_original_unchanged()

    def test_metadata_never_writes_inside_checkout_or_git_storage(self):
        for outside_only in (self.source / "not-a-plan.json", self.source / ".git" / "not-a-plan.json"):
            with self.subTest(path=outside_only):
                with self.assertRaisesRegex(RuntimeError, "Plan file may not overlap"):
                    run_entrypoint(self.upgrade, ["--metadata", "--repo", str(self.source),
                                   "--plan", str(outside_only), "--release-url", RELEASE], {})
                self.assertFalse(outside_only.exists())
        self.assert_original_unchanged()

    def test_metadata_preserves_an_existing_exact_plan_target(self):
        self.plan.write_bytes(b"an existing plan reserved by the maintainer")
        inode = self.plan.stat().st_ino
        with self.assertRaisesRegex(RuntimeError, "Plan file must not already exist"):
            self.make_plan()
        self.assertEqual(self.plan.read_bytes(), b"an existing plan reserved by the maintainer")
        self.assertEqual(self.plan.stat().st_ino, inode)
        self.assert_original_unchanged()

    def test_metadata_exclusive_output_after_preflight(self):
        official_plan = self.upgrade.official_plan

        def simultaneous_output(repo, release):
            result = official_plan(repo, release)
            self.plan.write_bytes(b"another candidate owns this path")
            return result

        with patch.object(self.upgrade, "official_plan", simultaneous_output):
            with self.assertRaises(FileExistsError):
                self.make_plan()
        self.assertEqual(self.plan.read_bytes(), b"another candidate owns this path")
        self.assert_original_unchanged()


    def test_metadata_accepts_relative_new_output_and_rejects_missing_parent(self):
        output = self.root / "plans"
        missing = output / "release.json"
        args = ["--metadata", "--repo", str(self.source), "--plan", str(missing),
                "--release-url", RELEASE]
        with self.assertRaises(FileNotFoundError):
            run_entrypoint(self.upgrade, args, {})
        self.assertFalse(output.exists())
        output.mkdir()
        # Use the fixture root, not the caller's volume (which may differ on Windows).
        cwd = Path.cwd()
        try:
            os.chdir(self.root)
            relative = str(Path("plans") / "release.json")
            run_entrypoint(self.upgrade, [*args[:3], "--plan", relative, *args[-2:]], self.responses)
        finally:
            os.chdir(cwd)
        self.assertEqual(json.loads(missing.read_bytes())["version"], NEW)
        self.assert_original_unchanged()

    def test_metadata_linked_worktree_checks_own_and_common_git(self):
        linked = self.root / "linked metadata source"
        self.git(self.source, "worktree", "add", "--detach", str(linked), self.base)
        git_storage = Path(os.fsdecode(self.git(linked, "rev-parse", "--absolute-git-dir").rstrip(b"\n")))
        common_storage = self.source / ".git"
        destinations = [linked / "mistyped.json", git_storage / "mistyped.json",
                        common_storage / "mistyped.json"]
        for bad in destinations:
            with self.subTest(path=bad):
                with self.assertRaisesRegex(RuntimeError, "Plan file may not overlap"):
                    run_entrypoint(self.upgrade, ["--metadata", "--repo", str(linked), "--plan",
                                   str(bad), "--release-url", RELEASE], {})
                self.assertFalse(bad.exists())
        output = self.root / "linked-new-plan.json"
        run_entrypoint(self.upgrade, ["--metadata", "--repo", str(linked), "--plan",
                       str(output), "--release-url", RELEASE], self.responses)
        self.assertEqual(json.loads(output.read_bytes())["version"], NEW)
        self.assert_original_unchanged()

    def make_dir_alias(self, alias, target):
        try:
            alias.symlink_to(target, target_is_directory=True)
        except (NotImplementedError, OSError) as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in (5, 1314):
                raise
            self.skipTest("This Windows account cannot create a temporary directory symlink")

    def test_metadata_directory_alias_cannot_point_inside_checkout(self):
        self.make_dir_alias(self.root / "alias", self.source)
        target = self.root / "alias" / "mistyped.json"
        with self.assertRaisesRegex(RuntimeError, "Plan file may not overlap"):
            run_entrypoint(self.upgrade, ["--metadata", "--repo", str(self.source), "--plan",
                           str(target), "--release-url", RELEASE], {})
        self.assertFalse((self.source / target.name).exists())
        self.assert_original_unchanged()

    def test_metadata_rechecks_parent_repointed_during_request(self):
        parent = self.root / "plan location"
        parent.mkdir()
        # Check symlink support before the real fault injection.
        outside = self.root / "unrelated outside directory"
        outside.mkdir()
        self.make_dir_alias(self.root / "symlink support", outside)
        relocated = self.root / "renamed plan location"
        target = parent / "release.json"
        official_plan = self.upgrade.official_plan

        def move_directory_after_fetch(repo, release):
            data = official_plan(repo, release)
            parent.rename(relocated)
            self.make_dir_alias(parent, outside)
            return data

        with patch.object(self.upgrade, "official_plan", move_directory_after_fetch):
            with self.assertRaisesRegex(RuntimeError, "Plan file may not overlap|Plan output directory changed"):
                run_entrypoint(self.upgrade, ["--metadata", "--repo", str(self.source), "--plan",
                               str(target), "--release-url", RELEASE], self.responses)
        self.assertFalse((outside / target.name).exists())
        self.assertFalse((relocated / target.name).exists())
        self.assert_original_unchanged()

    def test_metadata_rechecks_parent_replaced_at_same_path(self):
        parent = self.root / "plan location"
        parent.mkdir()
        relocated = self.root / "renamed plan location"
        target = parent / "release.json"
        official_plan = self.upgrade.official_plan

        def move_directory_after_fetch(repo, release):
            data = official_plan(repo, release)
            parent.rename(relocated)
            parent.mkdir()
            return data

        with patch.object(self.upgrade, "official_plan", move_directory_after_fetch):
            with self.assertRaisesRegex(RuntimeError, "Plan output directory changed"):
                run_entrypoint(self.upgrade, ["--metadata", "--repo", str(self.source), "--plan",
                               str(target), "--release-url", RELEASE], self.responses)
        self.assertFalse(target.exists())
        self.assertFalse((relocated / target.name).exists())
        self.assert_original_unchanged()

    def test_legacy_unattended_commands_fail_before_input_access(self):
        args = self.apply_args(self.candidate)[:-2]  # no usable plan or candidate yet
        with self.assertRaisesRegex(RuntimeError, "new --candidate-dir; it never edits the checkout"):
            run_entrypoint(self.upgrade, args, {})
        with self.assertRaisesRegex(RuntimeError, "requires the sealed --candidate-dir"):
            run_entrypoint(self.upgrade, ["--check-index", "--repo", str(self.source)], {})
        self.assertFalse(self.plan.exists())
        self.assertFalse(self.candidate.exists())
        self.assert_original_unchanged()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--interrupt-child":
        interrupted_child(sys.argv[2:])
    unittest.main(verbosity=2)
