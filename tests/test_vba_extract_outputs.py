"""The pinned VBA adapter must not replace earlier outputs; no macros are run."""
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).absolute().parents[1]
ADAPTER = Path("tool/bin/portable-vba-extract.py")
VENDOR = Path("tool/python/Lib/site-packages/bin/vba_extract.py")
PINNED_VENDOR = "6ec92c6dd8dc9c3175e11fcfcdebdce837ebc80fa417dabf26b31d9b2fd12a37"
PROJECT, SIGNATURE = "vbaProject.bin", "vbaProjectSignature.bin"
NEW_PROJECT, NEW_SIGNATURE = b"synthetic project", b"synthetic signature"
OLDER, LATE = b"existing file to preserve", b"late local file to preserve"
DRIVER = """
import os, runpy, sys
from pathlib import Path

root = Path(sys.argv[1])
target = sys.argv[2]
args = sys.argv[3:]
adapter = runpy.run_path(str(root / 'tool/bin/portable-vba-extract.py'), run_name='vba_output_fixture')
created = False

def write_between_check_and_open(event, args):
    global created
    if event != 'open' or not target or created:
        return
    path, mode, _ = args
    if not isinstance(path, (str, bytes)) or os.fsdecode(path) != target or mode not in ('w', 'wb', 'x', 'xb'):
        return
    created = True
    with open(target, 'xb') as competitor:
        competitor.write(b'late local file to preserve')

sys.addaudithook(write_between_check_and_open)
raise SystemExit(adapter['run_vba'](root, args))
"""


class VBAOutputTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / "tmp"
        for path in (*reversed(scratch.parents), scratch):
            if path.is_symlink() or (path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & 0x400):
                raise RuntimeError("Unsafe test scratch ancestor")
        scratch.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(prefix="vba-outputs-", dir=scratch)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).absolute()
        self.cwd = self.root / "work"
        self.cwd.mkdir()
        for path in (ADAPTER, VENDOR):
            source = ROOT / path
            info = source.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info, "st_file_attributes", 0) & 0x400:
                raise RuntimeError("Unsafe fixture input file")
            if path == VENDOR:
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), PINNED_VENDOR)
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)

    def archive(self, signed):
        fixture = self.cwd / "fixture.xlsm"
        with ZipFile(fixture, "w") as data:
            data.writestr("xl/" + PROJECT, NEW_PROJECT)
            if signed:
                data.writestr("xl/" + SIGNATURE, NEW_SIGNATURE)
        return fixture

    def run_adapter(self, *args, late=""):
        # Use the exact helper/vendor logic without claiming a native .cmd launch.
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if key in os.environ}
        env.update(HOME=str(self.root), USERPROFILE=str(self.root), TMP=str(self.root), TEMP=str(self.root))
        return subprocess.run(
            [sys.executable, "-I", "-B", "-c", DRIVER, str(self.root), late, *args],
            cwd=self.cwd, env=env, capture_output=True, timeout=15, check=False,
        )

    def test_existing_pair_is_not_replaced(self):
        for name in (PROJECT, SIGNATURE):
            (self.cwd / name).write_bytes(OLDER)
        result = self.run_adapter(self.archive(signed=True).name)
        self.assertEqual(result.returncode, 3)
        self.assertIn(b"output already exists", result.stderr)
        for name in (PROJECT, SIGNATURE):
            self.assertEqual((self.cwd / name).read_bytes(), OLDER)

    def test_existing_signature_blocks_signed_input_before_creating_project(self):
        (self.cwd / SIGNATURE).write_bytes(OLDER)
        self.assertEqual(self.run_adapter(self.archive(signed=True).name).returncode, 3)
        self.assertFalse((self.cwd / PROJECT).exists())
        self.assertEqual((self.cwd / SIGNATURE).read_bytes(), OLDER)

    def test_unsigned_input_still_ignores_an_unrelated_signature(self):
        (self.cwd / SIGNATURE).write_bytes(OLDER)
        self.assertEqual(self.run_adapter(self.archive(signed=False).name).returncode, 0)
        self.assertEqual((self.cwd / PROJECT).read_bytes(), NEW_PROJECT)
        self.assertEqual((self.cwd / SIGNATURE).read_bytes(), OLDER)

    def test_late_created_project_is_not_replaced(self):
        result = self.run_adapter(self.archive(signed=True).name, late=PROJECT)
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.cwd / PROJECT).read_bytes(), LATE)
        self.assertFalse((self.cwd / SIGNATURE).exists())

    def test_late_created_signature_is_not_replaced_but_first_output_is_not_rolled_back(self):
        result = self.run_adapter(self.archive(signed=True).name, late=SIGNATURE)
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.cwd / SIGNATURE).read_bytes(), LATE)
        self.assertEqual((self.cwd / PROJECT).read_bytes(), NEW_PROJECT)

    def test_clean_signed_extraction_and_usage(self):
        fixture = self.archive(signed=True)
        source = fixture.read_bytes()
        self.assertEqual(self.run_adapter(fixture.name).returncode, 0)
        self.assertEqual((self.cwd / PROJECT).read_bytes(), NEW_PROJECT)
        self.assertEqual((self.cwd / SIGNATURE).read_bytes(), NEW_SIGNATURE)
        self.assertEqual(fixture.read_bytes(), source)
        self.assertEqual(self.run_adapter().returncode, 0)

    def test_malformed_input_still_fails_without_touching_unrelated_files(self):
        malformed = self.cwd / "failed.xlsm"
        malformed.write_bytes(b"not a ZIP")
        (self.cwd / SIGNATURE).write_bytes(OLDER)
        result = self.run_adapter(malformed.name)
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.cwd / PROJECT).exists())
        self.assertEqual((self.cwd / SIGNATURE).read_bytes(), OLDER)


if __name__ == "__main__":
    unittest.main()
