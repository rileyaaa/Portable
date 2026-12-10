"""Regression for dependency classification performed before Excel recalculation."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.packaging.relationship import Relationship
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.workbook.external_link.external import ExternalBook, ExternalLink, ExternalSheetNames
from openpyxl.worksheet.formula import ArrayFormula

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "home/skills/xlsx/scripts/recalc.py"
RISK = ["Sheet!B1"]
REFERENT = "'[1]External QA'!$C$4"


def make_workbook(work, *, formulas, target=REFERENT, external=True, shadow=None, qualify=False, cached=False):
    book = Workbook()
    tab = book.active
    if external:
        external_book = ExternalBook(sheetNames=ExternalSheetNames(sheetName=["External QA"]), id="rId1")
        link = ExternalLink(externalBook=external_book)
        link.file_link = Relationship(type="externalLinkPath", Target="No QA file.xlsx", TargetMode="External")
        book._external_links.append(link)
        book.defined_names.add(DefinedName("SavedExternalQA", attr_text=target))
    if shadow is not None:
        tab.defined_names.add(DefinedName("SavedExternalQA", attr_text=shadow))
    if qualify:
        local = book.create_sheet("QA d'Art")
        local.defined_names.add(DefinedName("LocalExternalQA", attr_text=REFERENT))
    for coordinate, content in formulas.items():
        tab[coordinate] = content
    raw = work / "input.xlsx"
    try:
        book.save(raw)
    finally:
        book.close()
    if not cached:
        return raw
    staged = work / "with-cached-result.xlsx"
    with ZipFile(raw) as src, ZipFile(staged, "w", ZIP_DEFLATED) as dst:
        for name in src.namelist():
            payload = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                root = ElementTree.fromstring(payload)
                ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                value = root.find(".//m:c[@r='B1']/m:v", ns)
                if value is None or value.text is not None:
                    raise AssertionError("Synthetic B1 did not contain an empty formula cache")
                value.text = "234"
                payload = ElementTree.tostring(root)
            dst.writestr(name, payload)
    return staged


class ExcelExternalLinkGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Import the actual production helper, not a replacement scanner.
        # These tests never start LibreOffice or resolve the fixture's link.
        sys.path.insert(0, str(SCRIPT.parent))
        try:
            module = runpy.run_path(str(SCRIPT), run_name="tested_excel_recalc")
            cls.scan = staticmethod(module["external_links_at_risk"])
        finally:
            sys.path.pop(0)

    def check(self, expected, *, error=None, **kw):
        with tempfile.TemporaryDirectory(prefix="excel-link-guard-") as scratch:
            path = make_workbook(Path(scratch), **kw)
            before = sha256(path.read_bytes()).digest()
            if error:
                with self.assertRaisesRegex(ValueError, error):
                    self.scan(path)
            else:
                self.assertEqual(self.scan(path), expected)
            self.assertEqual(sha256(path.read_bytes()).digest(), before)
            self.assertFalse((path.parent / "No QA file.xlsx").exists())

    def test_excel_name_case_does_not_change_whether_uncached_link_is_refused(self):
        for example in ("=SavedExternalQA", "=savedexternalqa", "=SUM(saVEdExTERnALqA,4)"):
            with self.subTest(formula=example):
                self.check(RISK, formulas={"B1": example})

    def test_only_a_reference_operand_can_match_the_external_name(self):
        for example in ('=LEN("SavedExternalQA")', '=LEN("[1]External QA!C4")', "=SavedExternalQA.Sibling"):
            with self.subTest(formula=example):
                self.check([], formulas={"B1": example})
        self.check([], formulas={"B1": "=SavedExternalQA"}, target='"[1]External QA!C4"')

    def test_local_shadow_and_quoted_qualified_name_use_the_right_scope(self):
        self.check([], formulas={"B1": "=SavedExternalQA"}, shadow="327")
        self.check(RISK, formulas={"B1": "='QA d''Art'!LOCALexternalqa"}, qualify=True)

    def test_direct_array_and_cached_control(self):
        self.check(RISK, formulas={"B1": "=" + REFERENT})
        self.check(RISK, formulas={"B1": ArrayFormula(ref="B1", text="=" + REFERENT)})
        self.check([], formulas={"B1": "=" + REFERENT}, cached=True)
        self.check([], formulas={"B1": "=LEN(\"SavedExternalQA\")"}, external=False)

    def test_unsupported_uncached_formula_with_link_fails_safely(self):
        self.check(None, error="formula is not supported by the link checker", formulas={"B1": "=A1#"})
        self.check([], formulas={"B1": "=A1#"}, cached=True)


if __name__ == "__main__":
    unittest.main()
