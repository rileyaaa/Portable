"""Use the packaged vendor parser and an offline synthetic wheel; no apps or network."""
import base64
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).absolute().parents[1]
HELPER = Path("tool/bin/portable-python-cli.py")
SITE = ROOT / "tool/python/Lib/site-packages"
MODULE = "portable_qa_marker/__init__.py"
MARKER = b"# test data only\n"
RESTRICTIONS = ("--no-deps", "--no-compile", "--disable-pip-version-check")
DRIVER = """
import json, os, runpy, sys
from pathlib import Path
site, root, mode = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(site))
import pip
assert Path(pip.__file__).resolve().is_relative_to(site.resolve())
args=sys.argv[4:]
helper=root/'tool/bin/portable-python-cli.py'
try:
    if mode=='maintenance':
        sys.argv=['pip',*args]
        runpy.run_module('pip',run_name='__main__')
    else:
        sys.argv=[str(helper), mode, *args]
        runpy.run_path(str(helper),run_name='__main__')
finally:
    print('QA_ENV='+json.dumps({k:k in os.environ for k in
        ('PIP_TARGET','PIP_REPORT','PIP_NO_INDEX','PIP_BUILD_TRACKER')},sort_keys=True))
"""


class PackagedPipPathTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / "tmp"
        for p in (*reversed(scratch.parents), scratch):
            if p.is_symlink() or (p.exists() and getattr(p.lstat(), "st_file_attributes", 0) & 0x400):
                raise RuntimeError("unsafe test scratch ancestor")
        scratch.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix="pip-output-paths-", dir=scratch)
        self.addCleanup(temp.cleanup)
        global_dir = Path(temp.name).absolute()
        self.package = global_dir / "synthetic package"
        self.foreign = global_dir / "synthetic host"
        self.foreign.mkdir()
        (self.package / HELPER.parent).mkdir(parents=True)
        shutil.copyfile(ROOT / HELPER, self.package / HELPER)
        self.config = self.foreign / "host-pip.ini"
        self.config.write_text("[install]\ntarget = " + str(self.foreign / "outside-from-config") + "\n")
        self.wheel = self.package / "portable_qa_marker-0.0.1-py3-none-any.whl"
        info = "portable_qa_marker-0.0.1.dist-info/"
        parts = {
            MODULE: MARKER,
            info + "METADATA": b"Metadata-Version: 2.1\nName: portable-qa-marker\nVersion: 0.0.1\n\n",
            info + "WHEEL": b"Wheel-Version: 1.0\nGenerator: owned-qa\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        }
        rows = [
            f"{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')},{len(data)}"
            for name, data in parts.items()
        ]
        parts[info + "RECORD"] = ("\n".join(rows + [info + "RECORD,,"]) + "\n").encode()
        with ZipFile(self.wheel, "x") as z:
            for name, data in parts.items():
                z.writestr(name, data)

    def real_pip(self, *args, env=None, mode="pip", expected=0):
        allowed = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
        allowed.update(PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_CONFIG_FILE=str(self.config))
        allowed.update({k: str(self.foreign / k.lower()) for k in
                        ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR", "PIP_CACHE_DIR")})
        allowed.update(env or {})
        child = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", DRIVER, str(SITE), str(self.package), mode, *map(str, args)],
            env=allowed, cwd=self.package, capture_output=True, timeout=20,
        )
        self.assertEqual(child.returncode, expected, child.stderr.decode("utf-8", "replace").splitlines()[-1:])
        rows = [line for line in child.stdout.splitlines() if line.startswith(b"QA_ENV=")]
        self.assertEqual(len(rows), 1)
        if expected == 3:
            self.assertIn(b"unsafe pip path or mode", child.stderr)
        return child.stdout, json.loads(rows[0].split(b"=", 1)[1])

    def test_early_help_uses_the_public_command_not_the_dispatch_helper(self):
        for mode, args, usage in (
            ("pip", [], b"pip <command>"),
            ("pip", ["--help"], b"pip <command>"),
            ("pip3", ["install", "--help"], b"pip3 install "),
            ("pip", ["cache", "--help"], b"pip cache dir"),
        ):
            with self.subTest(mode=mode, args=args):
                text, _ = self.real_pip(*args, mode=mode)
                self.assertIn(usage, text)
                self.assertNotIn(b"portable-python-cli.py", text)

    def test_preserve_valid_local_report_and_remove_stale_environment(self):
        inside, report = self.package / "installation", self.package / "approved-report.json"
        before = set(self.foreign.iterdir())
        _, flags = self.real_pip(
            "install", *RESTRICTIONS, "--target", inside, "--report", report, self.wheel,
            env={"PIP_TARGET": str(self.foreign / "outside"),
                 "PIP_REPORT": str(self.foreign / "outside-report.json"),
                 "PIP_BUILD_TRACKER": str(self.foreign / "outside-build-tracker")},
        )
        self.assertEqual((inside / MODULE).read_bytes(), MARKER)
        self.assertEqual(json.loads(report.read_bytes())["install"][0]["metadata"]["name"], "portable-qa-marker")
        self.assertEqual(flags, {"PIP_TARGET": False, "PIP_REPORT": False,
                                 "PIP_NO_INDEX": True, "PIP_BUILD_TRACKER": False})
        self.assertEqual(set(self.foreign.iterdir()), before)

    def test_pip_parser_checks_abbreviations_and_distinct_cli_modes(self):
        local = self.package / "place"
        candidate = [
            ["install", "--tar=" + str(self.foreign / "bad-target"), self.wheel],
            ["install", "--target", local, "--rep=" + str(self.foreign / "bad-report"), self.wheel],
            ["download", "-d", self.foreign / "bad-download", self.wheel],
            ["--cache-dir", self.foreign / "bad-cache", "cache", "dir"],
            ["--pyth=" + sys.executable, "--version"],
            ["install", "--user", self.wheel],
        ]
        before = set(self.foreign.iterdir())
        for args in candidate:
            with self.subTest(args=[str(x) for x in args]):
                self.real_pip(*args, expected=3)
        self.assertFalse(local.exists())
        self.assertEqual(set(self.foreign.iterdir()), before)

    def test_linked_report_does_not_modify_its_other_name(self):
        sentinel = self.foreign / "sentinel"
        sentinel.write_bytes(b"do not change")
        linked = self.package / "existing-report.json"
        try:
            os.link(sentinel, linked)
        except OSError as exc:
            self.skipTest("Hardlink fixture unavailable: " + type(exc).__name__)
        self.real_pip("install", *RESTRICTIONS, "--target", self.package / "untouched", "--report",
                      linked, self.wheel, expected=3)
        self.assertEqual(sentinel.read_bytes(), b"do not change")

    def test_platform_path_spelling_before_normalization(self):
        helpers = runpy.run_path(str(ROOT / HELPER))
        check = helpers["_check_pip_path_spelling"]
        for raw in (r"C:\Package\sub\..\report.json", r"C:\Package\out. ",
                    r"C:\Package\out.json:stream", r"C:\Package\CON .txt",
                    r"C:\Package\LPT¹.txt", r"C:report.json", r"\report.json",
                    r"\\?\C:\Package\report.json", r"\\.\C:\Package\report.json"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                check(raw, PureWindowsPath(raw))
        for raw in (r"C:\Portable Package\work\report.json", r".\中文報告.json",
                    r"\\server\share\Portable\report.json"):
            with self.subTest(raw=raw):
                check(raw, PureWindowsPath(raw))

    def test_report_rejects_parent_alias_and_linked_literal_home(self):
        self.real_pip("install", *RESTRICTIONS, "--target", self.package / "untouched",
                      "--report", "unused/../report.json", self.wheel, expected=3)
        try:
            (self.package / "~").symlink_to(self.foreign, target_is_directory=True)
        except OSError as exc:
            self.skipTest("Directory symlink fixture unavailable: " + type(exc).__name__)
        self.real_pip("install", *RESTRICTIONS, "--target", self.package / "untouched",
                      "--report", "~/reported.json", self.wheel, expected=3)
        self.assertFalse((self.foreign / "reported.json").exists())

    def test_relative_report_inside_package_remains_supported(self):
        self.real_pip("install", *RESTRICTIONS, "--target", "relative-install",
                      "--report", "./relative-report.json", self.wheel)
        self.assertEqual((self.package / "relative-install" / MODULE).read_bytes(), MARKER)
        self.assertTrue((self.package / "relative-report.json").is_file())

    def test_explicit_packaged_cache_mode_and_stdout_are_preserved(self):
        cache = self.package / "explicit-cache"
        text, _ = self.real_pip("--isolated", "--cache-dir", cache, "cache", "dir", mode="pip3.14")
        self.assertIn(str(cache).encode(), text)
        text, _ = self.real_pip("install", *RESTRICTIONS, "--target", self.package / "report-test",
                                "--report", "-", self.wheel)
        self.assertIn(b'"portable-qa-marker"', text)

    def test_maintenance_direct_module_bypasses_only_the_new_shim(self):
        sandbox = self.package / "maintenance-state"
        sandbox.mkdir()
        explicit = {k: str(sandbox) for k in
                    ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR", "PIP_CACHE_DIR")}
        explicit.update(PIP_CONFIG_FILE=os.devnull, PIP_REPORT=str(self.foreign / "unexpected-report"))
        installed = sandbox / "site"
        self.real_pip("--isolated", "--cache-dir", sandbox, "install", "--no-index",
                      *RESTRICTIONS, "--only-binary=:all:", "--target", installed, self.wheel,
                      env=explicit, mode="maintenance")
        self.assertEqual((installed / MODULE).read_bytes(), MARKER)
        self.assertFalse((self.foreign / "unexpected-report").exists())


if __name__ == "__main__":
    unittest.main()
