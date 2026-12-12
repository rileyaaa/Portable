"""Regression coverage for sibling imports under the packaged Python ._pth."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).absolute().parents[1]
PYTHON = ROOT / "tool/python/python.exe"
ENTRIES = {
    "docx": ("accept_changes.py", "comment.py", "merge_runs.py", "office/safe_ooxml.py"),
    "pdf": (
        "check_bounding_boxes.py", "check_fillable_fields.py", "convert_pdf_to_images.py",
        "create_validation_image.py", "extract_form_field_info.py", "extract_form_structure.py",
        "fill_fillable_fields.py", "fill_pdf_form_with_annotations.py",
    ),
    "xlsx": ("recalc.py", "office/safe_ooxml.py"),
    "pptx": ("add_slide.py", "clean.py", "thumbnail.py", "office/safe_ooxml.py"),
}


OPTIONAL_PDF = {
    "check_fillable_fields.py": "pypdf",
    "convert_pdf_to_images.py": "pdf2image",
    "extract_form_field_info.py": "pypdf",
    "extract_form_structure.py": "pdfplumber",
    "fill_fillable_fields.py": "pypdf",
    "fill_pdf_form_with_annotations.py": "pypdf",
}


def scripts():
    for skill, names in ENTRIES.items():
        for name in names:
            yield ROOT / "home/skills" / skill / "scripts" / name


# Exercise each real CLI's sibling import block without vendor binaries.
# Only the embedded launcher's location is modeled on non-Windows hosts.
IMPORT_PROBE = r"""
import ast
import importlib.util
from pathlib import Path
import sys
from unittest.mock import patch

root, entry = map(Path, sys.argv[1:])
loader = root / "tool/python/_portable_skill.py"
spec = importlib.util.spec_from_file_location("_portable_skill", loader)
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)
sys.modules[spec.name] = bootstrap
source = ast.parse(entry.read_bytes(), filename=str(entry))
local = {"portable_safety", "extract_form_field_info", "helpers", "office.helpers", "office.soffice"}
nodes = [stmt for stmt in source.body
         if (isinstance(stmt, ast.If) and "sys.flags.isolated" in ast.unparse(stmt.test))
         or (isinstance(stmt, ast.ImportFrom) and stmt.module in local)]
assert len(nodes) >= 2
before = sys.path.copy()
with patch.object(sys, "executable", str(loader.with_name("python.exe"))):
    # The extra PDF form reader only needs its PdfReader annotation during import.
    if entry.name == "fill_fillable_fields.py":
        from types import ModuleType
        sys.modules["pypdf"] = ModuleType("pypdf")
        sys.modules["pypdf"].PdfReader = object
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(entry), "exec"),
         {"sys": sys, "__file__": str(entry), "__name__": "__main__"})
assert sys.path == before
for stmt in nodes:
    if isinstance(stmt, ast.ImportFrom):
        name = stmt.module
        path = entry.parent / name.replace(".", "/")
        target = path / "__init__.py" if name.endswith("helpers") else path.with_suffix(".py")
        assert Path(sys.modules[name].__file__) == target
"""


class IsolatedSkillTests(unittest.TestCase):
    def test_embedded_search_roots(self):
        lines = PYTHON.with_name("python314._pth").read_text(encoding="utf-8").splitlines()
        self.assertEqual([s for s in lines if s and not s.startswith("#")],
                         ["python314.zip", ".", r"Lib\site-packages", "import site"])

    def test_sibling_imports_do_not_add_a_search_root(self):
        for entry in scripts():
            with self.subTest(entry=entry):
                result = subprocess.run(
                    [sys.executable, "-B", "-I", "-c", IMPORT_PROBE, str(ROOT), str(entry)],
                    cwd=ROOT / "tests", capture_output=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(os.name == "nt", "Requires the packaged Windows runtime")
    def test_packaged_cli_usage_or_explicit_missing_pdf_dependency(self):
        for entry in scripts():
            with self.subTest(entry=entry):
                result = subprocess.run(
                    [str(PYTHON), "-B", str(entry)], cwd=ROOT / "tests",
                    capture_output=True, timeout=30,
                )
                dependency = OPTIONAL_PDF.get(entry.name)
                if dependency and not (PYTHON.parent / 'Lib/site-packages' / dependency / '__init__.py').is_file():
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, b"")
                    self.assertEqual(result.stderr.strip(), (
                        "Missing optional package-local PDF dependency: " + dependency
                    ).encode("ascii"))
                    continue
                self.assertIn(result.returncode, {1, 2})
                output = (result.stdout + result.stderr).lower()
                self.assertIn(b"usage:", output)
                self.assertNotIn(b"traceback", output)


if __name__ == "__main__":
    unittest.main()
