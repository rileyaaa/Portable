"""Release tests use tiny synthetic repositories; never package user state."""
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
spec = importlib.util.spec_from_file_location("portable_release", ROOT / "tool/package-release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
CONVERTER = "Version_History/AI account format conversion/"
PROJECT_DOCS = {"README.md"}
MODE_COPIES = {
    f"Version_History/{mode}专用包-{script}.ps1"
    for mode in ("YOLO mode", "常用模式") for script in ("env", "run-codex")
}
CONVERTER_RUNTIME = {CONVERTER + name for name in (
    "index.html", "app/app.js", "app/converter.js", "app/style.css",
)}


def native_exe():
    body = bytearray(128)
    body[:2] = b"MZ"
    struct.pack_into("<I", body, 0x3C, 64)
    body[64:70] = b"PE\0\0\x64\x86"
    return bytes(body)


class ReleasePackageTests(unittest.TestCase):
    def setUp(self):
        release.check_root(ROOT)
        scratch = ROOT / "tmp"
        if not scratch.exists() and not scratch.is_symlink():
            scratch.mkdir()
        release.ordinary(scratch, directory=True)
        self.temp = tempfile.TemporaryDirectory(prefix="release-test-", dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "便携 package"
        self.root.mkdir()
        self.git("init", "--quiet")
        self.git("config", "user.name", "Synthetic release test")
        self.git("config", "user.email", "release-test@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.write(".gitignore", b"/tmp/\nenv.local.ps1\n/home/auth.json\n")
        self.write("env.ps1", b"# synthetic default configuration\n")
        self.write("README.md", "synthetic 便携\n".encode())
        for name in (PROJECT_DOCS - {"README.md"}) | MODE_COPIES | CONVERTER_RUNTIME:
            self.write(name, b"synthetic customer content\n")
        self.development_files = {
            ".gitignore", ".gitattributes", ".github/workflows/release.yml",
            ".ac-trigger", ".ac-import", "ci/last-run-summary.md", "ci/diagnostics/synthetic.json",
            "DEVELOPMENT.md", "DEVELOPMENT-history-through-08ce8f92.md",
            "tool/release-httpx-inputs.py",
            "tests/test_synthetic.py", "tests/fixtures/synthetic.json",
            CONVERTER + "test/smoke.js", CONVERTER + "test/static-audit.js",
            CONVERTER + "test/multi-array-sample.json",
        }
        for name in self.development_files - {".gitignore"}:
            self.write(name, b"synthetic development content\n")
        # A third-party file with a test-like name must remain byte-for-byte intact.
        self.write("tool/vendor/runtime/test.js", b"synthetic vendor runtime\n")
        self.write("codex-resources/.gitkeep", b"")
        self.write("home/.keep", b"")
        self.write("home/.agents/plugins/marketplace.json", b'{"synthetic":true}\n')
        self.write("home/rules/default.rules", b"# synthetic committed policy\n")
        self.write("login_json/.gitkeep", b"")
        for name in release.RUNTIME_FILES - {"codex-package.json"}:
            self.write(name, native_exe())
        self.write("codex-package.json", json.dumps({
            "version": "0.163.0", "target": "x86_64-pc-windows-msvc", "entrypoint": "codex.exe",
            "resourcesDir": "codex-resources", "pathDir": "codex-path",
        }).encode())
        manifest = json.dumps({"version": "0.163.0", "target": "x86_64-pc-windows-msvc", "files": {
            name: {"sha256": hashlib.sha256((self.root / name).read_bytes()).hexdigest()}
            for name in sorted(release.RUNTIME_FILES)
        }}, indent=2).encode()
        self.write("tool/runtime-manifest.json", manifest)
        self.write("run-codex.ps1", ('$ExpectedRuntimeManifestSha256 = "' + hashlib.sha256(manifest).hexdigest() + '"\n').encode())
        self.browser_executable = "b01/chrome.exe"
        self.write(self.browser_executable, native_exe())
        self.write("tool/automation/install-browser.py", (ROOT / "tool/automation/install-browser.py").read_bytes())
        self.write("tool/automation/versions.json", json.dumps({"schemaVersion": 2, "browser": {
            "version": "155.0.8059.12", "revision": "1247", "payloadBundled": True,
            "payloadManifest": "browser-manifest.json",
            "executable": "b01/chrome.exe", "payloadDirectory": "b01",
        }}).encode())
        self.write("tool/automation/browser-manifest.json", json.dumps({
            "schemaVersion": 2, "browserVersion": "155.0.8059.12", "revision": "1247", "platform": "win32-x64",
            "payloadDirectory": "b01",
            "archive": {
                "sourceUrl": "https://cdn.playwright.dev/builds/cft/155.0.8059.12/win64/chrome-win64.zip",
                "resolvedUrl": "https://storage.googleapis.com/chrome-for-testing-public/155.0.8059.12/win64/chrome-win64.zip",
                "sha256": "0" * 64, "size": 128,
            },
            "fileCount": 1, "uncompressedBytes": len(native_exe()), "files": {
                self.browser_executable: {"sha256": hashlib.sha256(native_exe()).hexdigest(), "size": len(native_exe())},
            },
        }).encode())
        self.commit()

    def write(self, name, contents):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)

    def git(self, *arguments):
        return subprocess.check_output(["git", "-C", str(self.root), *arguments], stderr=subprocess.PIPE)

    def commit(self):
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "Synthetic fixture")

    def test_fixed_wheel_overlay_scope_rejects_unrelated_overwrite_and_missing_removal(self):
        site = "tool/python/Lib/site-packages/"
        locks = {"tool/python-packages.in.txt", "tool/python-packages.lock.txt"}
        old = {site+"httpx/a.py", site+"httpx-0.28.1.dist-info/RECORD",
               site+"rich/a.py", site+"rich-15.0.0.dist-info/RECORD"}
        names = sorted(old | locks | {"README.md", site+"other/a.py"})
        added = {n:b"new" for n in locks | {"tool/httpx-cli-manifest.json",
                 site+"httpx/a.py", site+"httpx-0.29.0.dist-info/RECORD",
                 site+"rich/a.py", site+"rich-14.3.4.dist-info/RECORD", site+"click/a.py"}}
        actual = release.checked_overlay_names(names, added, old)
        self.assertEqual(set(actual), (set(names)-old) | added.keys())
        for bad in ("README.md", site+"other/a.py", site+"click/../escape.py",
                    site+"click/A.py", site+"click/NUL.py"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                release.checked_overlay_names(names, dict(added, **{bad:b"x"}), old)
        with self.assertRaises(ValueError):
            release.checked_overlay_names(names, added, old-{site+"httpx/a.py"})
        with self.assertRaises(ValueError):
            release.checked_overlay_names(names, added, old|{"README.md"})

    def test_unified_development_package_preserves_both_cores_and_excludes_state(self):
        # Use synthetic Windows files and a synthetic Git history; no installer or CLI is run.
        for name in release.AI_REQUIRED:
            if not (self.root / name).exists():
                self.write(name, b"synthetic fixture\n")
        metadata = json.loads((self.root / "codex-package.json").read_bytes())
        metadata["version"] = release.AI_CODEX_VERSION
        metadata_bytes = json.dumps(metadata).encode()
        self.write("codex-package.json", metadata_bytes)
        manifest = json.loads((self.root / "tool/runtime-manifest.json").read_bytes())
        manifest["version"] = metadata["version"]
        manifest["files"]["codex-package.json"]["sha256"] = hashlib.sha256(metadata_bytes).hexdigest()
        manifest_bytes = json.dumps(manifest).encode()
        self.write("tool/runtime-manifest.json", manifest_bytes)
        script = '$ExpectedRuntimeManifestSha256 = "' + hashlib.sha256(manifest_bytes).hexdigest() + '"'
        self.write("run-codex.ps1", script.encode())
        sample = b"MZ-synthetic-google-cli"
        pins = patch.dict(release.AGY_PIN, sha512=hashlib.sha512(sample).hexdigest())
        pins.start()
        self.addCleanup(pins.stop)
        self.write(release.AGY_LOCK, json.dumps(release.AGY_PIN).encode())
        self.commit()
        private = ("antigravity/home/menu.json", "bin/agy.exe", "bin/.agy-download-fixture.partial",
                   ".antigravity.instance.lock")
        for name in private:
            self.write(name, b"untracked synthetic runtime data")
        with self.assertRaisesRegex(ValueError, "Google CLI build input digest mismatch"):
            release.build_release(self.root, "r1", ai_development=True)
        self.write(release.AGY_MEMBER, sample)
        built = release.build_release(self.root, "r1", ai_development=True)
        self.assertEqual(Path(built["archive"]).name, "AI-Portable-r1-windows-x64.zip")
        info = json.loads(Path(built["manifest"]).read_bytes())
        self.assertEqual(info["package_kind"], "development")
        self.assertEqual(info["antigravity"], {**release.AGY_PIN, "delivery": "bundled"})
        self.assertTrue(release.AI_REQUIRED.issubset(info["files"]))
        self.assertTrue((set(private) - {release.AGY_MEMBER}).isdisjoint(info["files"]))
        with zipfile.ZipFile(built["archive"]) as z:
            self.assertEqual(z.namelist(), ["AI-Portable/" + name for name in info["files"]])
            self.assertEqual(z.read("AI-Portable/bin/agy.exe"), sample)
        with patch.dict(release.AGY_PIN, sha512="0" * 128), self.assertRaisesRegex(ValueError, "Bundled Google CLI"):
            release.verify_zip(Path(built["archive"]), info["files"], ai_development=True)
        for name in private:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Private runtime state"):
                release.safe_name(name)
        for invalid in ("启动Codex.bat", "启动Antigravity.bat", "ci/private-receipt.json"):
            with self.subTest(name=invalid), self.assertRaises(ValueError):
                release.require_ai_members(release.AI_REQUIRED | {invalid})
        with self.assertRaisesRegex(ValueError, "Missing AI Portable"):
            release.require_ai_members(release.AI_REQUIRED - {"run-antigravity.ps1"})
        with self.assertRaisesRegex(ValueError, "revision r1"):
            release.build_release(self.root, "r2", ai_development=True)
        with self.assertRaisesRegex(ValueError, "--ai-development"):
            release.build_release(self.root, "v0.172.0-portable.1")
        # Change only the fixed download input. Never stage synthetic runtime data.
        self.write(release.AGY_LOCK, json.dumps(dict(release.AGY_PIN, sha512="0" * 128)).encode())
        self.git("add", "--", release.AGY_LOCK)
        self.git("commit", "-qm", "Synthetic altered pin")
        with self.assertRaisesRegex(ValueError, "pinned Google identity"):
            release.build_release(self.root, "r1", ai_development=True)

    def test_archive_is_reproducible_and_excludes_untracked_private_state(self):
        script = self.root / "tool/package-release.py"
        script.write_bytes(Path(release.__file__).read_bytes())
        self.commit()
        self.write("env.local.ps1", b"synthetic private value")
        self.write("home/auth.json", b"synthetic credential fixture")
        first = release.build_release(self.root, "v0.163.0-portable.1")
        second = release.build_release(self.root, "v0.163.0-portable.1")
        self.assertEqual(first["archive_sha256"], second["archive_sha256"])
        self.assertEqual(Path(first["archive"]).name, "Codex-Portable-v0.163.0-portable.1-windows-x64.zip")
        metadata = json.loads(Path(first["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(metadata["source_commit"], self.git("rev-parse", "HEAD").decode().strip())
        self.assertNotIn("env.local.ps1", metadata["files"])
        self.assertNotIn("home/auth.json", metadata["files"])
        self.assertEqual(metadata["file_count"], len(metadata["files"]))
        self.assertEqual(metadata["package_kind"], "customer")
        self.assertEqual(metadata["browser_version"], "155.0.8059.12")
        self.assertIn(self.browser_executable, metadata["files"])
        self.assertNotIn("codex-exec-server.exe", metadata["files"])
        excluded = self.development_files | {"tool/package-release.py"}
        self.assertEqual(set(metadata["excluded_files"]), excluded)
        self.assertTrue(all(metadata["excluded_files"].values()))
        self.assertEqual(metadata["excluded_file_count"], len(excluded))
        self.assertEqual(metadata["source_file_count"], metadata["file_count"] + len(excluded))
        self.assertTrue(excluded.isdisjoint(metadata["files"]))
        self.assertTrue((PROJECT_DOCS | MODE_COPIES | CONVERTER_RUNTIME | release.RUNTIME_FILES)
                        .issubset(metadata["files"]))
        with zipfile.ZipFile(first["archive"]) as archive:
            self.assertEqual(set(archive.namelist()), {"Codex/" + name for name in metadata["files"]})
            self.assertEqual(archive.read("Codex/README.md"), "synthetic 便携\n".encode())
            self.assertEqual(archive.read("Codex/codex.exe"), native_exe())
            self.assertEqual(archive.read("Codex/home/.agents/plugins/marketplace.json"), b'{"synthetic":true}\n')
            self.assertEqual(archive.read("Codex/home/rules/default.rules"), b"# synthetic committed policy\n")
            self.assertEqual(archive.read("Codex/tool/vendor/runtime/test.js"), b"synthetic vendor runtime\n")
        self.assertTrue(Path(first["checksums"]).read_text(encoding="ascii").startswith(first["archive_sha256"]))
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "ascii"
        # Embedded Windows Python ignores PYTHON* variables under ._pth isolation;
        # configure the same ASCII pipe explicitly so both platforms exercise it.
        result = subprocess.run([
            sys.executable, "-B", "-c",
            "import runpy,sys; sys.stdout.reconfigure(encoding='ascii'); "
            "sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')",
            str(script), "--version", "v0.163.0-portable.1",
        ], env=environment, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout.decode("ascii"))
        self.assertTrue(Path(output["archive"]).is_file())
        self.assertEqual(Path(output["output_dir"]).parent, self.root / "tmp")

    def test_release_label_cannot_claim_a_different_codex_version(self):
        with self.assertRaisesRegex(ValueError, "Release tag must match bundled Codex version"):
            release.build_release(self.root, "v0.169.0-portable.1")
        with self.assertRaisesRegex(ValueError, "Release tag must match bundled Codex version"):
            release.build_release(self.root, "freeform-build")

    def test_cli_version_check_matches_build_without_creating_output(self):
        script = self.root / "tool/package-release.py"
        script.write_bytes(Path(release.__file__).read_bytes())
        self.commit()
        cwd = self.root / "\u4e2d\u6587 work"
        cwd.mkdir()

        def cli(*args):
            return subprocess.run([sys.executable, "-B", str(script), *args],
                                  cwd=cwd, capture_output=True, timeout=30)

        for mode in (("--check",), ()):
            with self.subTest(missing_version=mode):
                result = cli(*mode)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(b"--version", result.stderr)
                self.assertEqual(result.stdout, b"")
                self.assertFalse((self.root / "tmp").exists())
        for args in (("--version", "v0.163.0-portable.1"), ("--version", "v0.163.0-portable.2")):
            with self.subTest(check=args):
                result = cli("--check", *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["codex_version"], "0.163.0")
                self.assertFalse((self.root / "tmp").exists())
        for version in ("v0.169.0-portable.1", "freeform-build", "v0.163.0-portable.0", ""):
            # Check first; on the old source only the last empty-label build
            # creates an archive, so it cannot contaminate later error cases.
            for mode in (("--check",), ()):
                with self.subTest(version=version, mode=mode):
                    result = cli(*mode, "--version", version)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(result.stdout, b"")
                    self.assertIn(b"Release tag must match bundled Codex version", result.stderr)
                    self.assertFalse((self.root / "tmp").exists())
        # Both explicitly requested labels must retain their exact revision.
        for args, revision in ((("--version", "v0.163.0-portable.1"), 1), (("--version", "v0.163.0-portable.2"), 2)):
            with self.subTest(build=args):
                result = cli(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = json.loads(result.stdout.decode("ascii"))
                archive = Path(output["archive"])
                self.assertEqual(archive.name, f"Codex-Portable-v0.163.0-portable.{revision}-windows-x64.zip")
                self.assertEqual(archive.parent.parent, self.root / "tmp")
                self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), output["archive_sha256"])
                metadata = json.loads(Path(output["manifest"]).read_bytes())
                self.assertEqual(metadata["release_version"], f"v0.163.0-portable.{revision}")
                release.verify_zip(archive, metadata["files"])
        self.assertEqual(list(cwd.iterdir()), [])

    def test_dirty_checkout_and_lfs_pointer_are_refused(self):
        self.write("README.md", b"uncommitted update\n")
        with self.assertRaisesRegex(ValueError, "Commit tracked changes"):
            release.build_release(self.root, "v0.163.0-portable.1")
        self.commit()
        self.write("extra.bin", release.LFS_HEADER + b"\noid sha256:synthetic\nsize 1\n")
        self.commit()
        with self.assertRaisesRegex(ValueError, "Unhydrated Git LFS pointer"):
            release.build_release(self.root, "v0.163.0-portable.1")
        self.assertFalse((self.root / "tmp").exists())

    def test_private_paths_collisions_and_links_are_rejected_before_content_read(self):
        for name in ("env.local.ps1", "home/auth.json", "home/.agents/local.json", "home/rules/private.rules",
                     "work/user.sql", "../outside", "C:/outside", "NUL.txt", "foo/../outside"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.safe_name(name)
        with self.assertRaisesRegex(ValueError, "Case-colliding"):
            release.unique_windows_names(["README.md", "README.MD"])
        target = self.root / "README.md"
        other = self.root.parent / "synthetic-outside.txt"
        other.write_bytes(b"synthetic outside")
        target.unlink()
        try:
            os.link(other, target)
        except OSError as error:
            self.skipTest(f"Hard links unavailable: {error}")
        with self.assertRaisesRegex(ValueError, "single-link"):
            release.build_release(self.root, "v0.163.0-portable.1")

    def test_windows_file_directory_collisions_are_rejected_in_either_order(self):
        for leaf, child in (("Manual", "MANUAL/guide.txt"),
                            ("tool/說明/PDF", "TOOL/說明/pdf/範例/doc.txt")):
            for pair in ([leaf, child], [child, leaf]):
                with self.subTest(pair=pair), self.assertRaisesRegex(ValueError, "File/directory collision"):
                    release.customer_files(pair)
        valid = ["Manuals", "MANUAL/guide.txt", "Manual/說明.txt", "manual.txt"]
        self.assertEqual(release.customer_files(valid), (sorted(valid), {}))

    def test_matching_zip_and_manifest_cannot_mask_file_directory_collision(self):
        archive = self.root / "case-conflict.zip"
        body = b"synthetic manual"
        names = ["Manual", "MANUAL/guide.txt"]
        with zipfile.ZipFile(archive, "w") as z:
            for name in names:
                z.writestr("Codex/" + name, body)
        records = {name: {"size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
                   for name in names}
        with self.assertRaisesRegex(ValueError, "File/directory collision"):
            release.verify_zip(archive, records)

    def test_runtime_identity_and_archive_integrity_are_checked(self):
        self.write("codex-code-mode-host.exe", native_exe() + b"modified")
        self.commit()
        with self.assertRaisesRegex(ValueError, "Runtime file is missing, altered"):
            release.build_release(self.root, "v0.163.0-portable.1")
        self.write("codex-code-mode-host.exe", native_exe())
        self.commit()
        built = release.build_release(self.root, "v0.163.0-portable.1")
        metadata = json.loads(Path(built["manifest"]).read_text(encoding="utf-8"))
        metadata["files"]["README.md"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "Archive member digest differs"):
            release.verify_zip(Path(built["archive"]), metadata["files"])

    def test_excluded_inputs_are_still_validated_before_filtering(self):
        name = "tests/test_synthetic.py"
        self.write(name, release.LFS_HEADER + b"\noid sha256:synthetic\nsize 1\n")
        self.commit()
        with self.assertRaisesRegex(ValueError, "Unhydrated Git LFS pointer"):
            release.build_release(self.root, "v0.163.0-portable.1")
        self.write(name, b"synthetic development content\n")
        self.commit()
        other = self.root.parent / "synthetic-excluded-source.txt"
        other.write_bytes((self.root / name).read_bytes())
        (self.root / name).unlink()
        try:
            os.link(other, self.root / name)
        except OSError as error:
            self.skipTest(f"Hard links unavailable: {error}")
        with self.assertRaisesRegex(ValueError, "single-link"):
            release.build_release(self.root, "v0.163.0-portable.1")
        self.assertFalse((self.root / "tmp").exists())

    def test_browser_inventory_and_payload_are_required(self):
        self.write(self.browser_executable, native_exe() + b"modified")
        self.commit()
        with self.assertRaisesRegex(ValueError, "Pinned browser payload has changed"):
            release.build_release(self.root, "v0.163.0-portable.1")
        self.write(self.browser_executable, native_exe())
        for extra in ("tool/automation/browsers/unpinned/extra.bin", "b01/unpinned.bin"):
            self.write(extra, b"synthetic extra browser")
            self.commit()
            with self.assertRaisesRegex(ValueError, "browser inventory differs"):
                release.build_release(self.root, "v0.163.0-portable.1")
            (self.root / extra).unlink()
        (self.root / self.browser_executable).unlink()
        self.commit()
        with self.assertRaisesRegex(ValueError, "browser inventory differs"):
            release.build_release(self.root, "v0.163.0-portable.1")

    def test_development_exclusion_is_case_insensitive_and_fails_closed(self):
        excluded = ["DEVELOPMENT.MD", "DEVELOPMENT-history-through-08ce8f92.md",
                    "Ci/diagnostics/log.txt", "Tests/fixture.json", ".GITHUB/workflows/a.yml",
                    ".AC-TRIGGER", ".AC-IMPORT", "TOOL/RELEASE-HTTPX-INPUTS.PY"]
        retained = ["README.md", "tool/vendor/runtime/test.js", "home/skills/example/SKILL.md",
                    "tool/httpx-cli-manifest.json", "tool/python-packages.lock.txt", "login_json/.gitkeep"]
        actual, omitted = release.customer_files(excluded + retained)
        self.assertEqual(set(actual), set(retained))
        self.assertEqual(set(omitted), set(excluded))
        for name in ("ci/../env.local.ps1", "tests/CON.txt", "logs/private.log", "work/ssh/keys/private"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.customer_files([name])

    def test_archive_control_boundary_independent_of_manifest(self):
        # Even an internally consistent manifest cannot admit a control.
        for name in (".ac-trigger", ".AC-IMPORT", "ci/receipt.json",
                     ".GitHub/workflows/a.yml", "Tests/fixture.json"):
            with self.subTest(name=name):
                archive = self.root / "synthetic.zip"
                data = b"same bytes as dishonest manifest"
                with zipfile.ZipFile(archive, "w") as zipped:
                    zipped.writestr("Codex/" + name, data)
                records = {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}}
                with self.assertRaisesRegex(ValueError, "Development control cannot be archived"):
                    release.verify_zip(archive, records)
                archive.unlink()
        name = "tool/vendor/runtime/test.js"
        data = b"retained dependency"
        archive = self.root / "synthetic.zip"
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("Codex/" + name, data)
        records = {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}}
        release.verify_zip(archive, records)
        with zipfile.ZipFile(archive, "a") as zipped:
            zipped.writestr("Codex/.ac-import", b"unlisted control")
        with self.assertRaisesRegex(ValueError, "Development control cannot be archived"):
            release.verify_zip(archive, records)
        archive.unlink()

    def test_build_cleanup_error_does_not_replace_primary_failure(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        primary = ValueError("synthetic build failure")
        diagnostic = StringIO()
        with patch.object(release.zipfile, "ZipFile", side_effect=primary), \
             patch.object(release.shutil, "rmtree", side_effect=PermissionError("synthetic cleanup")), \
             redirect_stderr(diagnostic):
            with self.assertRaises(ValueError) as caught:
                release.build_release(self.root, "v0.163.0-portable.1")
        self.assertIs(caught.exception, primary)
        self.assertIn("Release build cleanup also failed: PermissionError", diagnostic.getvalue())
        self.assertIn("Release build cleanup also failed: PermissionError", primary.__notes__)

    def test_customer_selection_keeps_actual_runtime_and_documentation(self):
        # Read names only from Git, never recurse through local user state.
        names = [name.decode("utf-8") for name in release.git(ROOT, "ls-files", "-z").split(b"\0") if name]
        included, excluded = release.customer_files(names)
        self.assertEqual(set(included) | set(excluded), set(names))
        self.assertTrue(set(included).isdisjoint(excluded))
        self.assertNotIn("codex-exec-server.exe", included)
        self.assertTrue((PROJECT_DOCS | MODE_COPIES | CONVERTER_RUNTIME | release.RUNTIME_FILES
                         | {"env.ps1", "run-codex.ps1", "tool/setup-tools.ps1", "tool/runtime-manifest.json"})
                        .issubset(included))
        self.assertTrue({name for name in names if name.endswith(".bat")}.issubset(included))
        self.assertTrue({".gitignore", ".gitattributes", "tool/package-release.py",
                         "tests/test_release_package.py", "DEVELOPMENT.md",
                         "tool/httpx-build-inputs.json", "tool/release-httpx-inputs.py",
                         CONVERTER + "test/smoke.js", CONVERTER + "test/static-audit.js",
                         CONVERTER + "test/multi-array-sample.json"}.issubset(excluded))
        self.assertFalse(any(name.casefold().startswith(("tests/", ".github/", "ci/", (CONVERTER + "test/").casefold()))
                             for name in included))
        self.assertFalse({".ac-trigger", "development.md", "development-history-through-08ce8f92.md"}
                         & {name.casefold() for name in included})
        # Preserve all pinned tool payloads, functional skills and their licenses.
        self.assertEqual({name for name in names if name.startswith(("home/skills/", "home/plugins/"))},
                         {name for name in included if name.startswith(("home/skills/", "home/plugins/"))})
        self.assertEqual({name for name in names if name.startswith("tool/")}
                         - {"tool/package-release.py", "tool/httpx-build-inputs.json", "tool/release-httpx-inputs.py"},
                         {name for name in included if name.startswith("tool/")})
        for name in ("env.local.ps1", "home/auth.json", "tests/../home/auth.json"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.customer_files([name])


if __name__ == "__main__":
    unittest.main()
