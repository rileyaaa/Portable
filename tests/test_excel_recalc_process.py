"""Offline regressions for LibreOffice initialization failure propagation.

Only synthetic profile directories are written. LibreOffice, workbook rendering,
network access and the real product are never started.
"""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/skills/xlsx/scripts/recalc.py"


class ExcelRecalcProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(SCRIPT.parent))
        try:
            spec = importlib.util.spec_from_file_location("excel_recalc_process_fixture", SCRIPT)
            cls.module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.module)
        finally:
            sys.path.pop(0)

    def setUp(self):
        # Reject linked ancestors before creating or writing synthetic files.
        for entry in (*reversed(ROOT.parents), ROOT):
            info = entry.lstat()
            self.assertTrue(stat.S_ISDIR(info.st_mode))
            self.assertFalse(stat.S_ISLNK(info.st_mode))
            self.assertFalse(getattr(info, "st_file_attributes", 0) & 0x400)
        scratch = ROOT / "tmp"
        if scratch.exists() or scratch.is_symlink():
            info = scratch.lstat()
            self.assertTrue(stat.S_ISDIR(info.st_mode))
            self.assertFalse(stat.S_ISLNK(info.st_mode))
            self.assertFalse(getattr(info, "st_file_attributes", 0) & 0x400)
        scratch.mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix="recalc-process-", dir=scratch)
        self.addCleanup(self.temporary.cleanup)
        self.profile = Path(self.temporary.name) / "profile"
        self.macro_dir = self.profile / "user/basic/Standard"

    def initializer(self, code, *, profile=True, previous_macro=False):
        def run(_args, **kwargs):
            self.assertEqual(kwargs, {"capture_output": True, "timeout": 11})
            self.assertIn("--terminate_after_init", _args)
            self.assertIn("-env:UserInstallation=" + self.profile.as_uri(), _args)
            if profile:
                self.macro_dir.mkdir(parents=True)
                if previous_macro:
                    (self.macro_dir / self.module.MACRO_FILENAME).write_text("old synthetic macro")
            return subprocess.CompletedProcess(_args, code, b"", b"synthetic initialization failure")
        return run

    def test_nonzero_exit_with_partial_profile_does_not_install_macro(self):
        for code in (1, 7, 124):
            with self.subTest(code=code):
                profile = self.profile / str(code)
                self.profile = profile
                self.macro_dir = profile / "user/basic/Standard"
                with mock.patch.object(self.module, "run_soffice",
                                       side_effect=self.initializer(code)) as run:
                    url, error = self.module.setup_libreoffice_macro(profile, timeout=11)
                self.assertIsNone(url)
                self.assertIn("exit " + str(code), error)
                self.assertIn("NOT recalculated", error)
                self.assertFalse((self.macro_dir / self.module.MACRO_FILENAME).exists())
                run.assert_called_once()

    def test_initialization_failure_preserves_an_existing_macro(self):
        with mock.patch.object(self.module, "run_soffice",
                               side_effect=self.initializer(7, previous_macro=True)):
            url, error = self.module.setup_libreoffice_macro(self.profile, timeout=11)
        self.assertIsNone(url)
        self.assertIsNotNone(error)
        self.assertEqual((self.macro_dir / self.module.MACRO_FILENAME).read_text(),
                         "old synthetic macro")

    def test_nonzero_exit_without_profile_reports_exit_failure(self):
        with mock.patch.object(self.module, "run_soffice",
                               side_effect=self.initializer(7, profile=False)):
            url, error = self.module.setup_libreoffice_macro(self.profile, timeout=11)
        self.assertIsNone(url)
        self.assertIn("exit 7", error)
        self.assertFalse(self.macro_dir.exists())

    def test_success_installs_macro_only_after_successful_profile_creation(self):
        with mock.patch.object(self.module, "run_soffice",
                               side_effect=self.initializer(0)):
            url, error = self.module.setup_libreoffice_macro(self.profile, timeout=11)
        self.assertIsNone(error)
        self.assertEqual(url, self.profile.as_uri())
        self.assertEqual((self.macro_dir / self.module.MACRO_FILENAME).read_text(),
                         self.module.RECALCULATE_MACRO)

    def test_zero_exit_without_profile_still_fails(self):
        with mock.patch.object(self.module, "run_soffice",
                               side_effect=self.initializer(0, profile=False)):
            url, error = self.module.setup_libreoffice_macro(self.profile, timeout=11)
        self.assertIsNone(url)
        self.assertIn("did not create a usable profile", error)

    def test_missing_executable_and_timeout_keep_existing_diagnostics(self):
        for exception, text in ((FileNotFoundError("synthetic"), "package-local LibreOffice"),
                                (subprocess.TimeoutExpired("synthetic", 11), "timed out")):
            with self.subTest(exception=type(exception).__name__):
                with mock.patch.object(self.module, "run_soffice", side_effect=exception):
                    url, error = self.module.setup_libreoffice_macro(self.profile, timeout=11)
                self.assertIsNone(url)
                self.assertIn(text, error)
                self.assertFalse(self.macro_dir.exists())

    def test_recalc_does_not_start_second_process_after_initialization_failure(self):
        with mock.patch.object(self.module, "run_soffice",
                               side_effect=self.initializer(7)), \
                mock.patch.object(self.module, "_stamp") as stamp, \
                mock.patch.object(self.module, "get_soffice_executable", return_value="synthetic-soffice") as executable, \
                mock.patch.object(self.module, "get_soffice_env", return_value={}), \
                mock.patch.object(self.module.subprocess, "run", return_value=subprocess.CompletedProcess([], 7, "", "synthetic second failure")) as second_process:
            result = self.module._recalc_with_profile("synthetic.xlsx", "synthetic.xlsx",
                                                     11, self.profile)
        self.assertIn("exit 7", result["error"])
        self.assertNotIn("status", result)
        stamp.assert_not_called()
        executable.assert_not_called()
        second_process.assert_not_called()

    def test_cli_initialization_failure_is_nonzero_and_json_not_success(self):
        # Keep main -> recalc -> _recalc_with_profile -> setup exact; replace
        # package/renderer preparation with a synthetic profile context.
        workbook = Path(self.temporary.name) / "synthetic.xlsx"
        workbook.write_bytes(b"synthetic, never parsed")
        class Profile:
            def __enter__(_): return str(self.profile)
            def __exit__(_, *args): return False
        output = io.StringIO()
        with mock.patch.object(self.module, "resolve_portable_path", return_value=workbook), \
                mock.patch.object(self.module, "get_soffice_env", return_value={}), \
                mock.patch.object(self.module, "external_links_at_risk", return_value=[]), \
                mock.patch.object(self.module, "portable_temporary_directory", return_value=Profile()), \
                mock.patch.object(self.module, "run_soffice", side_effect=self.initializer(7)), \
                mock.patch.object(self.module, "get_soffice_executable", return_value="synthetic-soffice"), \
                mock.patch.object(self.module.subprocess, "run", return_value=subprocess.CompletedProcess([], 7, "", "synthetic second failure")) as second_process, \
                mock.patch.object(sys, "argv", ["recalc.py", str(workbook), "11"]), \
                mock.patch.object(sys, "stdout", output):
            with self.assertRaises(SystemExit) as stopped:
                self.module.main()
        self.assertEqual(stopped.exception.code, 1)
        result = json.loads(output.getvalue())
        self.assertIn("exit 7", result["error"])
        self.assertNotIn("status", result)
        second_process.assert_not_called()
        self.assertEqual(workbook.read_bytes(), b"synthetic, never parsed")


    def test_macro_write_failure_remains_an_error(self):
        with mock.patch.object(self.module, "run_soffice", side_effect=self.initializer(0)), \
                mock.patch.object(Path, "write_text", side_effect=PermissionError("synthetic write failure")):
            url, error = self.module.setup_libreoffice_macro(self.profile, timeout=11)
        self.assertIsNone(url)
        self.assertIn("Could not install the recalculation macro", error)

    def test_second_process_failures_remain_errors_after_successful_initialization(self):
        cases = (
            (subprocess.TimeoutExpired("synthetic", 11), "timed out"),
            (FileNotFoundError("synthetic"), "package-local LibreOffice"),
            (subprocess.CompletedProcess([], 7, "", "synthetic second failure"), "synthetic second failure"),
            (subprocess.CompletedProcess([], 124, "", ""), "timed out"),
        )
        for outcome, expected in cases:
            with self.subTest(outcome=type(outcome).__name__, expected=expected):
                kwargs = ({"side_effect": outcome} if isinstance(outcome, Exception)
                          else {"return_value": outcome})
                with mock.patch.object(self.module, "setup_libreoffice_macro", return_value=(self.profile.as_uri(), None)), \
                        mock.patch.object(self.module, "_stamp", return_value=(10, 7)), \
                        mock.patch.object(self.module, "get_soffice_executable", return_value="synthetic-soffice"), \
                        mock.patch.object(self.module, "get_soffice_env", return_value={}), \
                        mock.patch.object(self.module.subprocess, "run", **kwargs):
                    result = self.module._recalc_with_profile("synthetic.xlsx", "synthetic.xlsx",
                                                             11, self.profile)
                self.assertIn(expected, result["error"])
                self.assertNotIn("status", result)

    def test_zero_exit_without_workbook_rewrite_is_still_not_success(self):
        with mock.patch.object(self.module, "setup_libreoffice_macro", return_value=(self.profile.as_uri(), None)), \
                mock.patch.object(self.module, "_stamp", return_value=(10, 7)), \
                mock.patch.object(self.module, "get_soffice_executable", return_value="synthetic-soffice"), \
                mock.patch.object(self.module, "get_soffice_env", return_value={}), \
                mock.patch.object(self.module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            result = self.module._recalc_with_profile("synthetic.xlsx", "synthetic.xlsx",
                                                     11, self.profile)
        self.assertIn("never rewrote the file", result["error"])
        self.assertNotIn("status", result)


if __name__ == "__main__":
    unittest.main()
