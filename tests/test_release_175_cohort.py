"""Exercise only versioned cohort selection, not a Portable binary or real ZIP build."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).absolute().parents[1]
SPEC = importlib.util.spec_from_file_location("portable_release_under_test", ROOT / "tool/package-release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)
CHERRY = "Version_History/AI_API_Get_Models_Cherry_Rules.bat"
SIMILAR = {
    "Version_History/AI_API_Get_Models_Cherry_Rules-optional.bat",
    "Version_History/Nested/AI_API_Get_Models_Cherry_Rules.bat",
    "tool/support/AI_API_Get_Models_Cherry_Rules.bat",
}
BOOT_FILES = {
    "启动Codex.bat", "tool/portable-process.ps1", "tool/portable-extension-toml.py",
    "tool/python/python.exe", "login-json.ps1", "login-json-http.py",
    "tool/python/_portable_skill.py", "tool/python/python314._pth",
}
CORE = BOOT_FILES | {
    "tool/portable-adb.py", "tool/android/platform-tools/adb.exe", "env.ps1", "run-codex.ps1",
    "tool/runtime-manifest.json",
    "Version_History/YOLO mode专用包-env.ps1", "Version_History/YOLO mode专用包-run-codex.ps1",
    "Version_History/AI account format conversion/index.html",
    "Version_History/AI account format conversion/app/app.js",
    "Version_History/AI account format conversion/app/converter.js",
    "Version_History/AI account format conversion/app/style.css",
}
TEST_ONLY = {
    "tests/maintainer_synthetic.py", ".github/maintenance/helper.py",
    "DEVELOPMENT.md", "tool/package-release.py",
}
TARGET = "x86_64-pc-windows-msvc"


def fake_pe():
    body = bytearray(128)
    body[:2] = b"MZ"
    struct.pack_into("<I", body, 0x3C, 64)
    body[64:70] = b"PE\0\0\x64\x86"
    return bytes(body)  # No executable image sections. Never run.


class CohortTests(unittest.TestCase):
    def setUp(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GIT_LFS_"))}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_ATTR_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
        cfg = patch.dict(os.environ, env, clear=True)
        cfg.start()
        self.addCleanup(cfg.stop)
        tmp = tempfile.TemporaryDirectory(prefix="portable-cohort-")
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        self.root = self.workspace / "portable 源"
        self.root.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Synthetic cohort")
        self.git("config", "user.email", "cohort@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "core.hooksPath", str(self.workspace / "no hooks"))
        for name in (CORE | TEST_ONLY | SIMILAR | {CHERRY, "README.md"}) - {"tool/package-release.py"}:
            self.write(name, b"ordinary synthetic fixture\n")
        self.write("tool/package-release.py", (ROOT / "tool/package-release.py").read_bytes())
        self.write("codex-resources/.gitkeep", b"")
        for name in release.RUNTIME_FILES - {"codex-package.json"}:
            self.write(name, fake_pe())
        self.set_runtime("0.175.0")
        exe = "b01/chrome.exe"
        self.write(exe, fake_pe())
        self.write("tool/automation/install-browser.py",
                   (ROOT / "tool/automation/install-browser.py").read_bytes())
        self.write_json("tool/automation/versions.json", {"schemaVersion": 2, "browser": {
            "version": "155.0.8059.12", "revision": "1247", "payloadBundled": True,
            "payloadManifest": "browser-manifest.json", "executable": exe, "payloadDirectory": "b01",
        }})
        self.write_json("tool/automation/browser-manifest.json", {
            "schemaVersion": 2, "browserVersion": "155.0.8059.12", "revision": "1247",
            "platform": "win32-x64", "payloadDirectory": "b01", "fileCount": 1, "uncompressedBytes": 128,
            "archive": {"sourceUrl": "https://cdn.playwright.dev/builds/cft/155.0.8059.12/win64/chrome-win64.zip",
                        "resolvedUrl": "https://storage.googleapis.com/chrome-for-testing-public/155.0.8059.12/win64/chrome-win64.zip",
                        "sha256": "0" * 64, "size": 128},
            "files": {exe: {"sha256": hashlib.sha256(fake_pe()).hexdigest(), "size": 128}},
        })
        self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], stderr=subprocess.PIPE)

    def write(self, name, body):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)

    def write_json(self, name, data):
        self.write(name, json.dumps(data).encode("utf-8"))

    def set_runtime(self, version):
        self.write_json("codex-package.json", {
            "version": version, "target": TARGET, "entrypoint": "codex.exe",
            "resourcesDir": "codex-resources", "pathDir": "codex-path",
        })
        self.write_json("tool/runtime-manifest.json", {
            "version": version, "target": TARGET, "files": {
                name: {"sha256": hashlib.sha256((self.root / name).read_bytes()).hexdigest()}
                for name in sorted(release.RUNTIME_FILES)
            },
        })
        sha = hashlib.sha256((self.root / "tool/runtime-manifest.json").read_bytes()).hexdigest()
        self.write("run-codex.ps1", f'$ExpectedRuntimeManifestSha256 = "{sha}"\n'.encode())

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "-qm", "synthetic source")

    def cli(self, version="0.175.0", check=True):
        args = ["--check"] if check else []
        return subprocess.run([sys.executable, "-B", "-X", "utf8", str(self.root / "tool/package-release.py"),
                               *args, "--version", f"v{version}-portable.1"],
                              cwd=self.workspace, capture_output=True, timeout=30)

    def test_actual_check_excludes_exactly_legacy_one(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        legacy_n, legacy_e = release.customer_files(release.clean_checkout(self.root)[2])
        self.assertIn(CHERRY, legacy_n)
        self.assertEqual(report["file_count"], len(legacy_n) - 1)
        self.assertEqual(report["excluded_file_count"], len(legacy_e) + 1)
        self.assertFalse((self.root / "tmp").exists())

    def test_actual_172_check_retains_legacy_behavior(self):
        self.set_runtime("0.172.0")
        self.commit()
        out = self.cli("0.172.0")
        self.assertEqual(out.returncode, 0, out.stderr)
        report = json.loads(out.stdout)
        neutral, ignored = release.customer_files(release.clean_checkout(self.root)[2])
        self.assertIn(CHERRY, neutral)
        self.assertEqual(report["file_count"], len(neutral))
        self.assertEqual(report["excluded_file_count"], len(ignored))
        self.assertFalse((self.root / "tmp").exists())

    def test_older_runtime_does_not_gain_175_required_path_condition(self):
        self.set_runtime("0.172.0")
        (self.root / "tool/portable-adb.py").unlink()
        self.commit()
        out = self.cli("0.172.0")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse((self.root / "tmp").exists())

    def test_actual_check_rejects_inconsistent_version_tag(self):
        out = self.cli("0.172.0")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn(b"Release tag must match bundled Codex version", out.stderr)
        self.assertFalse((self.root / "tmp").exists())

    def test_actual_required_entries_fail_check_and_build_before_output(self):
        for missing in (*sorted(BOOT_FILES), "tool/portable-adb.py", "tool/android/platform-tools/adb.exe",
                        "Version_History/YOLO mode专用包-run-codex.ps1",
                        "Version_History/AI account format conversion/app/converter.js"):
            with self.subTest(missing=missing):
                p = self.root / missing
                saved = p.read_bytes()
                p.unlink()
                self.commit()
                for check in (True, False):
                    with self.subTest(check=check):
                        out = self.cli(check=check)
                        self.assertEqual(out.returncode, 1, out.stderr)
                        self.assertIn("Missing required 0.175 customer entries", out.stderr.decode())
                        self.assertIn(missing, out.stderr.decode())
                        self.assertFalse((self.root / "tmp").exists())
                self.write(missing, saved)
                self.commit()

    def test_versioned_selector_uses_exact_casefold_not_basename_or_prefix(self):
        alias = CHERRY.upper()
        fixture = [alias, *SIMILAR, *CORE, *TEST_ONLY]
        cohort, excluded = release.customer_files(fixture, codex_version="0.175.0")
        self.assertEqual(set(cohort), SIMILAR | CORE)
        self.assertEqual(set(excluded), TEST_ONLY | {alias})
        self.assertIn(alias, release.customer_files(fixture)[0])
        self.assertIn(alias, release.customer_files(fixture, codex_version="0.172.0")[0])
        self.assertIn(alias, release.customer_files(fixture, codex_version="0.175.1")[0])
        with self.assertRaisesRegex(ValueError, "Case-colliding"):
            release.customer_files(fixture + [CHERRY], codex_version="0.175.0")

    def test_actual_175_without_optional_legacy_file_is_accepted(self):
        before = self.cli()
        self.assertEqual(before.returncode, 0, before.stderr)
        (self.root / CHERRY).unlink()
        self.commit()
        after = self.cli()
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertEqual(json.loads(after.stdout)["file_count"], json.loads(before.stdout)["file_count"])

    def test_real_build_entry_stops_at_output_boundary_with_same_inputs(self):
        seen = {}
        actual = release.release_inputs

        def monitored(*args):
            result = actual(*args)
            seen["names"], seen["excluded"] = result[:2]
            return result

        class StopBeforeOutput(Exception):
            pass

        with (patch.object(release, "release_inputs", monitored),
              patch.object(release.tempfile, "mkdtemp", side_effect=StopBeforeOutput)):
            with self.assertRaises(StopBeforeOutput):
                release.build_release(self.root, "v0.175.0-portable.1")
        self.assertIn(CHERRY, seen["excluded"])
        self.assertTrue((CORE | SIMILAR).issubset(seen["names"]))
        self.assertTrue((TEST_ONLY | {CHERRY}).isdisjoint(seen["names"]))
        self.assertEqual(list((self.root / "tmp").iterdir()), [])

    def test_unhydrated_optional_input_is_still_refused_before_filtering(self):
        self.write(CHERRY, release.LFS_HEADER + b"\nsize 1\n")
        self.commit()
        out = self.cli()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn(b"Unhydrated Git LFS pointer", out.stderr)
        self.assertFalse((self.root / "tmp").exists())

    def test_matching_inventory_and_archive_cannot_both_omit_launcher(self):
        path = self.workspace / "synthetic-no-launcher.zip"
        names = sorted((CORE | release.RUNTIME_FILES) - {"启动Codex.bat"})
        with zipfile.ZipFile(path, "w") as z:
            for name in names:
                z.writestr("Codex/" + name, b"fixture")
        files = {name: {"size": 7, "sha256": hashlib.sha256(b"fixture").hexdigest()}
                 for name in names}
        release.verify_zip(path, files, codex_version="0.172.0")
        with self.assertRaisesRegex(ValueError, "Missing required 0.175 customer entries: 启动Codex[.]bat"):
            release.verify_zip(path, files, codex_version="0.175.0")

    def test_independent_archive_member_gate_refuses_injected_legacy(self):
        path = self.workspace / "one-inert-member-negative-fixture.zip"
        # Only a deliberate invalid archive fixture: no packer operation or candidate ZIP.
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Codex/" + CHERRY.upper(), b"synthetic canary, never executed")
        files = {x: {"size": 0, "sha256": "0" * 64}
                 for x in (CORE | release.RUNTIME_FILES)}
        with self.assertRaisesRegex(ValueError, "Legacy Cherry helper cannot be archived"):
            release.verify_zip(path, files, codex_version="0.175.0")
        release.reject_development_archive_member(CHERRY, codex_version="0.172.0")
        for path in SIMILAR:
            release.reject_development_archive_member(path, codex_version="0.175.0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
