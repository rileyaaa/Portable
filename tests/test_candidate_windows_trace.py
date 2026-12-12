"""Synthetic contract tests; cannot prove Windows system containment."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).absolute().parent))
from check_candidate_windows_trace import check


def event(pid, op, path="", detail="", result="SUCCESS"):
    return {"PID": str(pid), "Operation": op, "Path": path, "Detail": detail, "Result": result}


class TraceTests(unittest.TestCase):
    package = r"D:\package with spaces"
    cmd = r"C:\Windows\System32\cmd.exe"
    positive = package + r"\tmp\receipt.txt"

    def trace(self, *extra):
        return [
            event(100, "Process Start", self.cmd, "Parent PID: 9, Command line: synthetic"),
            event(101, "Process Start", self.package + r"\codex.exe", "Parent PID: 100, Command line: synthetic"),
            event(101, "WriteFile", self.positive), *extra,
            event(101, "Process Exit"), event(100, "Process Exit"),
        ]

    def observe(self, rows):
        return check(rows, self.package, 100, [self.cmd], self.positive)

    def test_explicit_os_shell_packaged_process_and_positive_fixture(self):
        self.assertFalse(self.observe(self.trace(
            event(8, "WriteFile", r"C:\out-of-scope\system.txt")))["fail"])

    def test_outside_write_host_binary_registry_and_destination_fail(self):
        for e, key in [
            (event(101, "WriteFile", r"D:\package with spaces-EVIL\file"), "outside_write"),
            (event(101, "RegSetValue", r"HKCU\Software\Example\Input"), "outside_write"),
            (event(101, "Load Image", r"C:\Users\sample\tool.dll"), "host_image"),
            (event(101, "SetRenameInformationFile", self.positive, r"FileName: C:\Users\sample\out"), "outside_write"),
            (event(101, "CreateFile", r"C:\Users\sample\missing", "Desired Access: Generic Write", "ACCESS DENIED"), "outside_attempt"),
        ]:
            with self.subTest(key=key, op=e["Operation"]):
                result = self.observe(self.trace(e))
                self.assertTrue(result["fail"])
                self.assertEqual(result["counts"][key], 1)

    def test_no_positive_write_or_truncated_lifetime_fails(self):
        complete = self.trace()
        self.assertTrue(self.observe(complete[:-1])["fail"])
        self.assertTrue(self.observe([row for row in complete if row["Operation"] != "WriteFile"])["fail"])


if __name__ == "__main__":
    unittest.main()

