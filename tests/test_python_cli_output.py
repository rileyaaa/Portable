"""Check the existing console_script wrapper without invoking any vendor CLI."""
import importlib.util
import io
from pathlib import Path
import stat
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).absolute().parents[1]
SOURCE = ROOT / "tool/bin/portable-python-cli.py"


def load_wrapper():
    for p in (*reversed(SOURCE.parents), SOURCE):
        st = p.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            raise RuntimeError("Linked CLI test source")
        if p == SOURCE and (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1):
            raise RuntimeError("Invalid CLI test source")
    spec = importlib.util.spec_from_file_location("portable_cli_output_fixture", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PythonCliOutputTests(unittest.TestCase):
    def test_main_configures_redirected_unicode_stdout_and_stderr_before_entrypoint(self):
        module = load_wrapper()
        text = "\u4fbf\u643a \u8def\u5f84"
        data_out, data_err = io.BytesIO(), io.BytesIO()
        with io.TextIOWrapper(data_out, encoding="cp1252") as stdout, \
                io.TextIOWrapper(data_err, encoding="cp1252") as stderr:
            def console_entrypoint():
                print(text)
                print(text, file=sys.stderr)
                return 7
            ep = mock.Mock()
            ep.load.return_value = console_entrypoint
            with mock.patch.object(sys, "stdout", stdout), \
                    mock.patch.object(sys, "stderr", stderr), \
                    mock.patch.object(sys, "argv", ["portable-python-cli.py", "synthetic", "--flag"]), \
                    mock.patch.object(module, "_find_entry_point", return_value=ep):
                self.assertEqual(module.main(), 7)
                self.assertEqual(sys.argv, ["synthetic", "--flag"])
            stdout.flush()
            stderr.flush()
            self.assertEqual(data_out.getvalue().decode("utf-8").splitlines(), [text])
            self.assertEqual(data_err.getvalue().decode("utf-8").splitlines(), [text])

    def test_preserves_interactive_console_and_non_reconfigurable_stream(self):
        module = load_wrapper()
        tty = mock.Mock()
        tty.isatty.return_value = True
        stream = io.StringIO()
        with mock.patch.object(sys, "stdout", tty), mock.patch.object(sys, "stderr", stream):
            module._configure_redirected_output()
        tty.reconfigure.assert_not_called()
        self.assertEqual(stream.getvalue(), "")


class DocumentCliOutputTests(unittest.TestCase):
    """Exercise CLI entry blocks without starting Office or any PDF renderer."""

    def run_entry(self, script, arguments, stdout, stderr, **fakes):
        import argparse
        import ast

        path = ROOT / "home/skills" / script
        tree = ast.parse(path.read_text(encoding="utf-8"))
        entry = next(n for n in tree.body if isinstance(n, ast.If) and "__name__" in ast.unparse(n.test))
        program = compile(ast.Module(body=[entry], type_ignores=[]), str(path), "exec")
        env = dict(__name__="__main__", sys=sys, argparse=argparse, **fakes)
        with mock.patch.object(sys, "argv", [str(path), *arguments]), \
                mock.patch.object(sys, "stdout", stdout), mock.patch.object(sys, "stderr", stderr):
            try:
                exec(program, env)
            except SystemExit as exc:
                return exc.code
        return 0

    def test_docx_report_does_not_turn_completed_work_into_failure(self):
        script = "docx/scripts/accept_changes.py"
        args = ["Error.docx", "報告 \U0001f4dd.docx"]
        for status, prefix in ((0, "Successfully accepted all tracked changes: "), (1, "Error: ")):
            message = prefix + args[-1]
            data = io.BytesIO()
            with self.subTest(status=status), io.TextIOWrapper(data, encoding="cp1252") as out:
                accept = mock.Mock(return_value=(None, message))
                self.assertEqual(self.run_entry(script, args, out, io.StringIO(), accept_changes=accept), status)
                accept.assert_called_once_with(*args)
                out.flush()
                self.assertEqual(data.getvalue().decode("utf-8").splitlines(), [message])

    def test_pdf_error_keeps_its_exit_code_and_does_not_pollute_stdout(self):
        script = "pdf/scripts/check_bounding_boxes.py"
        dest, data = io.StringIO(), io.BytesIO()
        with io.TextIOWrapper(data, encoding="cp1252") as err:
            missing = mock.Mock(side_effect=FileNotFoundError("找不到輸入"))
            status = self.run_entry(script, ["fields.json"], dest, err,
                                    resolve_inside=missing, PortablePathError=RuntimeError)
            self.assertEqual(status, 1)
            self.assertEqual(dest.getvalue(), "")
            err.flush()
            self.assertEqual(data.getvalue().decode("utf-8").splitlines(), ["Error: 找不到輸入"])

    def test_other_document_entries_use_utf8_only_for_redirected_streams(self):
        by_skill = {
            "docx": "accept_changes comment merge_runs",
            "pptx": "add_slide clean thumbnail",
            "pdf": ("check_bounding_boxes check_fillable_fields convert_pdf_to_images "
                    "create_validation_image extract_form_field_info extract_form_structure "
                    "fill_fillable_fields fill_pdf_form_with_annotations"),
        }
        for skill, scripts in by_skill.items():
            for name in scripts.split():
                script = f"{skill}/scripts/{name}.py"
                tty = mock.Mock()
                tty.isatty.return_value = True
                with self.subTest(script=script), io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as out:
                    self.run_entry(script, [], out, tty, main=mock.Mock())
                    self.assertEqual((out.encoding, out.errors), ("utf-8", "backslashreplace"))
                    tty.reconfigure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
