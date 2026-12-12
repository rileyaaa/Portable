"""Exercise Office/PDF executable and derived-output paths in synthetic packages."""
import ast
import importlib.util
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).absolute().parents[1]
SAFETY = "home/skills/pdf/scripts/portable_safety.py"
HELPERS = "home/skills/pptx/scripts/office/helpers/__init__.py"


def write_docx_inventory(archive, *, strict=False, omit=None):
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    declaration = (f'<Default Extension="xml" ContentType="{mime}"/>' if strict else
                   f'<Override PartName="/word/document.xml" ContentType="{mime}"/>')
    relation = ("http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument" if strict else
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument")
    target = "/word/document.xml" if strict else "word/document.xml"
    if omit != "[Content_Types].xml":
        archive.writestr("[Content_Types].xml",
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         f'{declaration}</Types>')
    if omit != "_rels/.rels":
        archive.writestr("_rels/.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         f'<Relationship Id="rId1" Type="{relation}" Target="{target}"/></Relationships>')


class OfficeOutputBoundaryTests(unittest.TestCase):
    def setUp(self):
        for entry in (*reversed(ROOT.parents), ROOT):
            info = entry.lstat()
            self.assertFalse(stat.S_ISLNK(info.st_mode))
            self.assertFalse(getattr(info, "st_file_attributes", 0) & 0x400)
        scratch = ROOT / "tmp"
        if scratch.exists() or scratch.is_symlink():
            info = scratch.lstat()
            self.assertFalse(stat.S_ISLNK(info.st_mode))
            self.assertFalse(getattr(info, "st_file_attributes", 0) & 0x400)
        scratch.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="office-boundaries-", dir=scratch)
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.package = self.base / "portable package"
        self.outside = self.base / "outside synthetic package"
        self.package.mkdir()
        self.outside.mkdir()
        for name in ("codex.exe", "env.ps1"):
            (self.package / name).write_bytes(b"synthetic package marker")
        for relative in (SAFETY, HELPERS):
            destination = self.package / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, destination)
        self.safety = self.load_helper(SAFETY)
        self.helpers = self.load_helper(HELPERS)

    def load_helper(self, relative):
        spec = importlib.util.spec_from_file_location("office_boundary_helper", self.package / relative)
        module = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(module)
        return module

    @staticmethod
    def source_function(relative, name, namespace):
        # Isolate rendering dependencies, while executing the actual production
        # function and the actual relocated path validators without modification.
        source = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
        function = next(node for node in source.body
                        if isinstance(node, ast.FunctionDef) and node.name == name)
        exec(compile(ast.Module(body=[function], type_ignores=[]), relative, "exec"), namespace)
        return namespace[name]

    def poppler_function(self):
        return self.source_function(
            "home/skills/pdf/scripts/convert_pdf_to_images.py", "_portable_poppler_bin",
            {"portable_root": self.safety.portable_root,
             "resolve_inside": self.safety.resolve_inside},
        )

    def make_poppler(self, relative="tool/pdf/poppler/Library/bin"):
        directory = self.package / relative
        directory.mkdir(parents=True, exist_ok=True)
        for executable in ("pdftoppm.exe", "pdfinfo.exe"):
            (directory / executable).write_bytes(b"synthetic executable; never run")
        return directory

    def make_link(self, target, destination, hard):
        try:
            if hard:
                os.link(target, destination)
            else:
                destination.symlink_to(target)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"Link creation unavailable: {error}")

    def test_docx_redlining_failed_or_unverified_result_preserves_destination(self):
        script = "home/skills/docx/scripts/accept_changes.py"
        source = self.package / "source.docx"
        output = self.package / "result.docx"
        xml_start = ('<w:document xmlns:w="http://schemas.openxmlformats.org/'
                     'wordprocessingml/2006/main"><w:body>')
        xml_end = '</w:body></w:document>'

        def write_docx(target, changed, omit=None):
            with ZipFile(target, 'w') as archive:
                write_docx_inventory(archive, omit=omit)
                body = '<w:ins><w:r><w:t>fixture</w:t></w:r></w:ins>' if changed else '<w:p/>'
                archive.writestr('word/document.xml', xml_start + body + xml_end)

        write_docx(source, True)
        output.write_bytes(b'existing unrelated destination fixture')
        original = source.read_bytes()
        previous = output.read_bytes()
        verify = self.source_function(script, '_assert_no_tracked_changes',
                                     dict(Path=Path, ZipFile=ZipFile, ElementTree=ElementTree,
                                          opc_target=self.helpers.opc_target))
        platform_process = SimpleNamespace(TimeoutExpired=TimeoutError)
        invocation_result = dict(returncode=0, rewrite=False)

        def invoke(command, **kwargs):
            staged = Path(command[-1])
            self.assertNotIn(staged, [source, output])
            if invocation_result['rewrite']:
                write_docx(staged, False, invocation_result.get("omit"))
            return SimpleNamespace(returncode=invocation_result['returncode'], stderr='fixture')

        platform_process.run = invoke
        accept = self.source_function(script, 'accept_changes', dict(
            Path=Path, resolve_portable_path=self.helpers.resolve_portable_path,
            portable_temporary_directory=self.helpers.portable_temporary_directory,
            get_soffice_env=dict, get_soffice_executable=lambda: 'synthetic-only',
            _setup_libreoffice_macro=lambda path: True, _assert_no_tracked_changes=verify,
            os=os, shutil=shutil, subprocess=platform_process, BadZipFile=BadZipFile,
            ElementTree=ElementTree))
        self.assertIn('Tracked changes remain', accept(source, output)[1])
        self.assertEqual(output.read_bytes(), previous)
        self.assertEqual(source.read_bytes(), original)
        self.assertIn('Tracked changes remain', accept(source, source)[1])
        self.assertEqual(source.read_bytes(), original)
        invocation_result.update(rewrite=True, returncode=1)
        self.assertIn('LibreOffice failed', accept(source, output)[1])
        self.assertEqual(output.read_bytes(), previous)
        invocation_result['returncode'] = 0
        fresh = self.package / "new.docx"
        for missing in ("[Content_Types].xml", "_rels/.rels"):
            invocation_result["omit"] = missing
            for destination in (source, output, fresh):
                with self.subTest(missing=missing, destination=destination):
                    self.assertIn("Invalid DOCX document part inventory", accept(source, destination)[1])
                    self.assertEqual(source.read_bytes(), original)
                    self.assertEqual(output.read_bytes(), previous)
                    self.assertFalse(fresh.exists())
        invocation_result.pop("omit")
        self.assertIn('Successfully', accept(source, output)[1])
        verify(output)
        self.assertEqual(source.read_bytes(), original)

    def test_docx_first_comment_creates_relationships_once(self):
        import io
        spec = importlib.util.spec_from_file_location(
            "defusedxml", ROOT / "tool/python/Lib/site-packages/defusedxml/__init__.py")
        xml = importlib.util.module_from_spec(spec)
        script = ROOT / "home/skills/docx/scripts/comment.py"
        entry = importlib.util.spec_from_file_location("comment_fixture", script)
        comments = importlib.util.module_from_spec(entry)
        with mock.patch.dict(sys.modules, {"defusedxml": xml, "office.helpers": self.helpers}), \
                mock.patch.object(sys, "dont_write_bytecode", True):
            for name in tuple(sys.modules):
                if name.startswith("defusedxml."):
                    del sys.modules[name]
            spec.loader.exec_module(xml)
            entry.loader.exec_module(comments)

        source = self.package / "base.docx"
        output = self.package / "annotated.docx"
        with ZipFile(source, "w") as archive:
            write_docx_inventory(archive)
            archive.writestr("word/document.xml",
                             '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                             'wordprocessingml/2006/main"><w:body><w:p/></w:body></w:document>')
        original = source.read_bytes()
        output.write_bytes(b"previous")

        def invoke(*args):
            with mock.patch.object(sys, "argv", [str(script), *map(str, args)]), \
                    mock.patch.object(sys, "stdout", io.StringIO()), \
                    mock.patch.object(sys, "stderr", io.StringIO()):
                comments.main()

        rels = "word/_rels/document.xml.rels"
        with mock.patch.object(comments, "_ensure_comment_relationships", side_effect=OSError("fixture")):
            for args in ((source, "note"), (source, "note", "-o", output)):
                with self.assertRaises(SystemExit) as error:
                    invoke(*args)
                self.assertEqual(error.exception.code, 1)
                self.assertEqual((source.read_bytes(), output.read_bytes()), (original, b"previous"))

        bad = self.package / "incomplete.docx"
        with ZipFile(source) as src, ZipFile(bad, "w") as dst:
            for name in src.namelist():
                dst.writestr(name, src.read(name))
            dst.writestr(rels, '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
                         '2006/relationships"><Relationship Id="rId5" Target="" '
                         f'Type="{comments._COMMENT_RELS[0][0]}"/></Relationships>')
        unchanged = bad.read_bytes()
        for args in ((bad, "note"), (bad, "note", "-o", output)):
            with self.assertRaises(SystemExit) as error:
                invoke(*args)
            self.assertEqual(error.exception.code, 1)
            self.assertEqual((bad.read_bytes(), output.read_bytes()), (unchanged, b"previous"))

        invoke(source, "first", "-o", output)
        with ZipFile(output) as archive:
            initial = archive.read(rels)
        invoke(output, "reply", "--parent", "0")
        with ZipFile(output) as archive:
            self.assertEqual(archive.read(rels), initial)
            self.assertEqual(len(ElementTree.fromstring(archive.read("word/comments.xml"))), 2)
        self.assertEqual(source.read_bytes(), original)
        root = ElementTree.fromstring(initial)
        ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
        self.assertEqual(root.tag, ns + "Relationships")
        self.assertEqual([(r.get("Id"), r.get("Type"), r.get("Target"))
                          for r in root.findall(ns + "Relationship")],
                         [(f"rId{i}", kind, target)
                          for i, (kind, target) in enumerate(comments._COMMENT_RELS, 1)])

        # The existing root relationship can have its own explicit content
        # type. A generic .rels default must not govern the new document part.
        generic = self.package / "generic.docx"
        ct = "{http://schemas.openxmlformats.org/package/2006/content-types}"
        rel_mime = "application/vnd.openxmlformats-package.relationships+xml"
        with ZipFile(source) as src, ZipFile(generic, "w") as dst:
            types = ElementTree.fromstring(src.read("[Content_Types].xml"))
            types.find(ct + "Default").set("ContentType", "application/octet-stream")
            ElementTree.SubElement(types, ct + "Override",
                                   PartName="/_rels/.rels", ContentType=rel_mime)
            dst.writestr("[Content_Types].xml", ElementTree.tostring(types))
            for name in ("_rels/.rels", "word/document.xml"):
                dst.writestr(name, src.read(name))
        invoke(generic, "note")
        with ZipFile(generic) as archive:
            types = ElementTree.fromstring(archive.read("[Content_Types].xml"))
        self.assertEqual(types.find(ct + "Default").get("ContentType"), "application/octet-stream")
        for part in ("/_rels/.rels", "/" + rels):
            self.assertEqual([o.get("ContentType") for o in types.findall(ct + "Override")
                              if o.get("PartName") == part], [rel_mime])

        # An existing override is still authoritative when its part URI differs in case.
        upper = self.package / "upper.docx"
        for item in types.findall(ct + "Override"):
            if item.get("PartName") == "/" + rels:
                item.set("PartName", "/" + rels.upper())
        with ZipFile(generic) as src, ZipFile(upper, "w") as dst:
            dst.writestr("[Content_Types].xml", ElementTree.tostring(types))
            for name in src.namelist():
                if name != "[Content_Types].xml":
                    dst.writestr(name, src.read(name))
        invoke(upper, "second")
        with ZipFile(upper) as archive:
            self.assertEqual(archive.read("[Content_Types].xml"), ElementTree.tostring(types))

    def test_excel_counts_cell_error_type_not_error_like_text(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest('openpyxl not available')
        book = Workbook()
        sheet = book.active
        sheet['A1'] = 'Examples: #REF! and #N/A are not actual cell errors'
        sheet['A2'] = '#DIV/0!'
        formulas = Workbook()
        formulas.active['A1'] = '=1/0'
        formulas.active['A2'] = '=literal but explicit string'
        formulas.active['A2'].data_type = 's'
        loads = iter([book, formulas])
        stamp = iter([1, 2])
        audit = self.source_function('home/skills/xlsx/scripts/recalc.py', '_recalc_with_profile',
                                     dict(Path=Path, time=time, _stamp=lambda path: next(stamp),
                                          setup_libreoffice_macro=lambda *args, **kwargs: ('file:///fake', ''),
                                          get_soffice_env=dict, get_soffice_executable=lambda: 'synthetic-only',
                                          load_workbook=lambda *args, **kwargs: next(loads), MAX_LOCATIONS=10,
                                          subprocess=SimpleNamespace(run=lambda *a, **k: SimpleNamespace(returncode=0))))
        result = audit('synthetic.xlsx', 'synthetic.xlsx', 30, self.package)
        self.assertEqual(result['error_summary'], {'#DIV/0!': {'count': 1, 'locations': ['Sheet!A2']}})
        self.assertEqual(result['total_formulas'], 1)

    def test_poppler_accepts_regular_binaries_and_supported_fallback(self):
        directory = self.make_poppler()
        self.assertEqual(self.poppler_function()(), str(directory))
        (directory / "pdfinfo.exe").unlink()
        fallback = self.make_poppler("tool/pdf/poppler/bin")
        self.assertEqual(self.poppler_function()(), str(fallback))

    def check_poppler_links(self, hard):
        directory = self.make_poppler()
        target = self.outside / "fake.exe"
        target.write_bytes(b"outside executable must not run")
        for name in ("pdftoppm.exe", "pdfinfo.exe"):
            with self.subTest(executable=name):
                executable = directory / name
                executable.unlink()
                self.make_link(target, executable, hard)
                try:
                    with self.assertRaises(RuntimeError):
                        self.poppler_function()()
                finally:
                    executable.unlink()
                    executable.write_bytes(b"synthetic executable; never run")

    def test_poppler_rejects_symlink_executables(self):
        self.check_poppler_links(hard=False)

    def test_poppler_rejects_hardlinked_executables(self):
        self.check_poppler_links(hard=True)

    def render_grids(self):
        class Grid:
            def save(self, filename, **kwargs):
                # Pillow.save opens output names with w+b; a fake renderer keeps
                # this storage-boundary test independent of native image codecs.
                with open(filename, "w+b") as stream:
                    stream.write(b"rendered synthetic grid")

        render = self.source_function(
            "home/skills/pptx/scripts/thumbnail.py", "create_grids",
            {"Path": Path, "JPEG_QUALITY": 95, "create_grid": lambda *args: Grid(),
             "resolve_portable_path": self.helpers.resolve_portable_path},
        )
        return render([(self.package / f"slide{i}.jpg", str(i)) for i in range(3)],
                      1, 300, self.package / "thumbnails.jpg")

    def check_grid_link(self, hard):
        target = self.outside / "sentinel.jpg"
        target.write_bytes(b"unchanged sentinel")
        self.make_link(target, self.package / "thumbnails-1.jpg", hard)
        with self.assertRaises(RuntimeError):
            self.render_grids()
        self.assertEqual(target.read_bytes(), b"unchanged sentinel")
        self.assertFalse((self.package / "thumbnails-2.jpg").exists())

    def test_numbered_grid_rejects_symlink_output(self):
        self.check_grid_link(hard=False)

    def test_numbered_grid_rejects_hardlinked_output(self):
        self.check_grid_link(hard=True)

    def test_numbered_grid_keeps_regular_output_working(self):
        outputs = self.render_grids()
        self.assertEqual([Path(path).name for path in outputs],
                         ["thumbnails-1.jpg", "thumbnails-2.jpg"])
        for output in outputs:
            self.assertEqual(Path(output).read_bytes(), b"rendered synthetic grid")


    def rezip_source(self):
        source = self.package / "work" / "synthetic unpacked"
        source.mkdir(parents=True)
        (source / "[Content_Types].xml").write_bytes(b"<Types/>")
        (source / "doc.xml").write_bytes(b"<document>synthetic</document>")
        return source

    def test_core_properties_schema_has_offline_imports_and_rejects_unknown_elements(self):
        from lxml import etree
        from docx import Document

        # Compile each actual shipped schema, without network or synthetic
        # schema substitutions. Valid core properties use dc/dcterms types.
        output = self.package / "valid.docx"
        Document().save(output)
        import zipfile
        with zipfile.ZipFile(output) as archive:
            valid_core = archive.read("docProps/core.xml")
        for skill in ("docx", "pptx", "xlsx"):
            with self.subTest(skill=skill):
                root = ROOT / "home/skills" / skill / "scripts/office/schemas"
                path = root / "ecma/fouth-edition/opc-coreProperties.xsd"
                schema = etree.XMLSchema(etree.parse(str(path), etree.XMLParser(no_network=True)))
                valid = etree.fromstring(valid_core)
                schema.assertValid(valid)
                bad = etree.fromstring(valid_core)
                etree.SubElement(bad, "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}unexpectedPortableAuditElement").text = "invalid"
                self.assertFalse(schema.validate(bad))
                bad_date = etree.fromstring(valid_core)
                created = bad_date.find("{http://purl.org/dc/terms/}created")
                self.assertIsNotNone(created)
                created.text = "not-a-valid-date"
                self.assertFalse(schema.validate(bad_date))

    def test_validator_bootstrap_is_bound_to_its_own_skill_directory(self):
        relative = "home/skills/pptx/scripts/office/validate.py"
        entry = self.package / relative
        shutil.copyfile(ROOT / relative, entry)
        validators = entry.parent / "validators"
        validators.mkdir()
        (validators / "__init__.py").write_bytes(b"# synthetic marker")
        namespace = {"__file__": str(entry), "Path": Path, "stat": stat}
        bootstrap = self.source_function(relative, "_office_import_directory", namespace)
        self.assertEqual(bootstrap(), entry.parent)
        # The environment and cwd do not select the import directory.
        with mock.patch.dict(os.environ, {"CODEX_INSTALL_DIR": str(self.outside),
                                          "PYTHONPATH": str(self.outside)}):
            self.assertEqual(bootstrap(), entry.parent)
        (validators / "__init__.py").unlink()
        with self.assertRaises(FileNotFoundError):
            bootstrap()

    def test_validator_bootstrap_rejects_linked_sibling_package(self):
        relative = "home/skills/pptx/scripts/office/validate.py"
        entry = self.package / relative
        shutil.copyfile(ROOT / relative, entry)
        (self.outside / "__init__.py").write_bytes(b"# unrelated marker")
        self.directory_link(self.outside, entry.parent / "validators")
        namespace = {"__file__": str(entry), "Path": Path, "stat": stat}
        bootstrap = self.source_function(relative, "_office_import_directory", namespace)
        with self.assertRaisesRegex(RuntimeError, "link or non-directory"):
            bootstrap()

    def test_office_scratch_inherits_package_path_and_cleans_on_success_or_exit(self):
        scratch = self.package / "tmp" / "office"
        scratch.mkdir(parents=True)
        sentinel = scratch / "keep.txt"
        sentinel.write_bytes(b"keep")
        paths = []
        with mock.patch.object(self.helpers.tempfile, "TemporaryDirectory",
                               side_effect=AssertionError("private Windows ACL temp directory")):
            for failure in (False, True):
                try:
                    with self.helpers.portable_temporary_directory(prefix="audit-") as name:
                        self.assertIsInstance(name, str)
                        child = Path(name)
                        self.assertEqual(child.parent, scratch)
                        paths.append(child)
                        (child / "scratch.txt").write_bytes(b"owned")
                        if failure:
                            raise SystemExit(2)
                except SystemExit as error:
                    self.assertTrue(failure)
                    self.assertEqual(error.code, 2)
        self.assertEqual(len(paths), 2)
        self.assertNotEqual(paths[0], paths[1])
        self.assertTrue(all(not p.exists() for p in paths))
        self.assertEqual(list(scratch.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"keep")

    def test_office_scratch_refuses_existing_link_before_creation(self):
        scratch = self.package / "tmp"
        self.directory_link(self.outside, scratch)
        with self.assertRaises(RuntimeError):
            with self.helpers.portable_temporary_directory():
                self.fail("linked scratch was accepted")
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_rezip_stages_in_package_tmp_and_preserves_archive_content(self):
        import zipfile
        source = self.rezip_source()
        output = self.package / "work" / "output" / "synthetic.docx"
        created = []
        actual = self.helpers.tempfile.mkstemp
        def capture(*args, **kwargs):
            result = actual(*args, **kwargs)
            created.append(Path(result[1]))
            return result
        with mock.patch.object(self.helpers.tempfile, "mkstemp", capture):
            self.helpers.rezip(source, output)
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].parent, self.package / "tmp" / "office")
        self.assertFalse(created[0].exists())
        with zipfile.ZipFile(output) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(), ["[Content_Types].xml", "doc.xml"])
            for name in archive.namelist():
                self.assertEqual(archive.read(name), (source / name).read_bytes())
            self.assertEqual(archive.getinfo("[Content_Types].xml").compress_type, zipfile.ZIP_STORED)
            self.assertEqual(archive.getinfo("doc.xml").compress_type, zipfile.ZIP_DEFLATED)

    def test_rezip_rejects_linked_tmp_before_output_parent_creation(self):
        source = self.rezip_source()
        scratch = self.package / "tmp"
        try:
            scratch.symlink_to(self.outside, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"Symlink creation unavailable: {error}")
        output = self.package / "work" / "output" / "synthetic.docx"
        with mock.patch.object(self.helpers.tempfile, "mkstemp",
                                       wraps=self.helpers.tempfile.mkstemp) as create_temp:
            with self.assertRaises(RuntimeError):
                self.helpers.rezip(source, output)
            create_temp.assert_not_called()
        self.assertFalse(output.parent.exists())
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_rezip_rejects_file_tmp_before_output_parent_creation(self):
        source = self.rezip_source()
        scratch = self.package / "tmp"
        scratch.write_bytes(b"keep")
        output = self.package / "work" / "output" / "synthetic.docx"
        with self.assertRaises((OSError, RuntimeError)):
            self.helpers.rezip(source, output)
        self.assertFalse(output.parent.exists())
        self.assertEqual(scratch.read_bytes(), b"keep")

    def test_rezip_replace_failure_preserves_output_and_unrelated_tmp(self):
        source = self.rezip_source()
        scratch = self.package / "tmp" / "office"
        scratch.mkdir(parents=True)
        sentinel = scratch / "keep.txt"
        sentinel.write_bytes(b"keep")
        output = self.package / "work" / "synthetic.docx"
        output.write_bytes(b"original")
        with mock.patch.object(self.helpers.os, "replace", side_effect=OSError("synthetic")):
            with self.assertRaisesRegex(OSError, "synthetic"):
                self.helpers.rezip(source, output)
        self.assertEqual(output.read_bytes(), b"original")
        self.assertEqual(list(scratch.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"keep")
        self.assertEqual(list(output.parent.glob("*.tmp")), [])


    def extraction_archive(self, name="word/document.xml", content=b"synthetic XML"):
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(name, content)
        archive = zipfile.ZipFile(io.BytesIO(buffer.getvalue()))
        self.addCleanup(archive.close)
        return archive

    def extraction_destination(self):
        destination = self.package / "work" / "synthetic unpacked"
        destination.mkdir(parents=True)
        return destination

    def directory_link(self, target, link):
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"Directory symlinks unavailable: {error}")

    def test_extract_rejects_in_tree_directory_link(self):
        destination = self.extraction_destination()
        actual = destination / "actual"
        actual.mkdir()
        sentinel = actual / "keep.txt"
        sentinel.write_bytes(b"keep")
        self.directory_link(actual, destination / "word")
        with self.assertRaisesRegex(ValueError, "symbolic link/junction/reparse"):
            self.helpers.safe_extract(self.extraction_archive(), destination)
        self.assertEqual(list(actual.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"keep")

    def test_extract_rejects_dangling_directory_link_without_creating_target(self):
        destination = self.extraction_destination()
        actual = destination / "must-not-be-created"
        self.directory_link(actual, destination / "word")
        with self.assertRaisesRegex(ValueError, "symbolic link/junction/reparse"):
            self.helpers.safe_extract(self.extraction_archive(), destination)
        self.assertFalse(actual.exists())
        self.assertTrue((destination / "word").is_symlink())

    def test_extract_rejects_link_before_resolving_member_path(self):
        destination = self.extraction_destination()
        self.directory_link(self.outside, destination / "word")
        original_resolve = Path.resolve
        probes = []

        def capture(path, *args, **kwargs):
            if path == destination / "word" / "document.xml":
                probes.append(str(path))
            return original_resolve(path, *args, **kwargs)

        with mock.patch.object(Path, "resolve", capture):
            with self.assertRaises(ValueError):
                self.helpers.safe_extract(self.extraction_archive(), destination)
        self.assertEqual(probes, [], "Member links must be rejected before resolve follows them")
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_extract_rejects_linked_directory_archive_entry(self):
        destination = self.extraction_destination()
        actual = destination / "actual"
        actual.mkdir()
        self.directory_link(actual, destination / "word")
        with self.assertRaisesRegex(ValueError, "symbolic link/junction/reparse"):
            self.helpers.safe_extract(self.extraction_archive("word/", b""), destination)
        self.assertEqual(list(actual.iterdir()), [])

    def test_extract_source_open_failure_closes_output_before_cleanup(self):
        import zipfile
        destination = self.extraction_destination()
        archive = self.extraction_archive()
        output = destination / "word" / "document.xml"
        handles = []
        real_open = Path.open
        real_unlink = Path.unlink
        cleanup_closed = []

        def capture_open(path, *args, **kwargs):
            handle = real_open(path, *args, **kwargs)
            if path == output and args and args[0] == "xb":
                handles.append(handle)
                self.addCleanup(handle.close)
            return handle

        def windows_cleanup(path, *args, **kwargs):
            if path == output:
                closed = bool(handles) and all(handle.closed for handle in handles)
                cleanup_closed.append(closed)
                if not closed:
                    raise PermissionError("Synthetic Windows open-file sharing violation")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "open", capture_open), \
             mock.patch.object(Path, "unlink", windows_cleanup), \
             mock.patch.object(archive, "open", side_effect=zipfile.BadZipFile("synthetic bad header")):
            with self.assertRaisesRegex(zipfile.BadZipFile, "synthetic bad header"):
                self.helpers.safe_extract(archive, destination)
        self.assertEqual(cleanup_closed, [True])
        self.assertTrue(all(handle.closed for handle in handles))
        self.assertFalse(output.exists())

    def test_extract_preserves_existing_file_and_hardlink(self):
        destination = self.extraction_destination()
        output = destination / "word" / "document.xml"
        output.parent.mkdir()
        original = b"existing user XML"
        output.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "collides"):
            self.helpers.safe_extract(self.extraction_archive(), destination)
        self.assertEqual(output.read_bytes(), original)
        output.unlink()
        sentinel = self.outside / "keep.xml"
        sentinel.write_bytes(original)
        self.make_link(sentinel, output, hard=True)
        with self.assertRaisesRegex(ValueError, "collides"):
            self.helpers.safe_extract(self.extraction_archive(), destination)
        self.assertEqual(sentinel.read_bytes(), original)
        self.assertEqual(output.read_bytes(), original)

    def test_extract_regular_archive_content_is_unchanged(self):
        import io
        import zipfile
        destination = self.extraction_destination()
        data = {"[Content_Types].xml": b"<Types/>", "word/": b"",
                "word/document.xml": "synthetic \u4e2d\u6587 XML".encode("utf-8"),
                "word/media/image.bin": bytes(range(256)) * 4097}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in data.items():
                archive.writestr(name, content)
        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
            self.helpers.safe_extract(archive, destination)
        for name, content in data.items():
            path = destination / name
            if name.endswith("/"):
                self.assertTrue(path.is_dir())
            else:
                self.assertEqual(path.read_bytes(), content)


class DocxVerificationTests(unittest.TestCase):
    script = "home/skills/docx/scripts/accept_changes.py"

    def test_remaining_revisions_in_document_and_header(self):
        import io
        helper = ROOT / "home/skills/docx/scripts/office/helpers/__init__.py"
        spec = importlib.util.spec_from_file_location("docx_helpers", helper)
        helpers = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(helpers)
        check = OfficeOutputBoundaryTests.source_function(
            self.script, "_assert_no_tracked_changes",
            dict(Path=Path, ZipFile=ZipFile, ElementTree=ElementTree, opc_target=helpers.opc_target))
        w14 = "http://schemas.microsoft.com/office/word/2010/wordml"
        changes = ["w:tblGridChange", "w:tblPrExChange", "w14:conflictIns", "w14:conflictDel"]
        changes += [prefix + action + "Range" + edge
                    for prefix, actions in (("w:customXml", ("Ins", "Del", "MoveFrom", "MoveTo")),
                                            ("w14:customXmlConflict", ("Ins", "Del")))
                    for action in actions for edge in ("Start", "End")]
        for ns in ("http://schemas.openxmlformats.org/wordprocessingml/2006/main",
                   "http://purl.oclc.org/ooxml/wordprocessingml/main"):
            for change in [None, *changes]:
                with self.subTest(ns=ns, change=change):
                    data = io.BytesIO()
                    decl = f'xmlns:w="{ns}" xmlns:w14="{w14}" xmlns:x="urn:other"'
                    with ZipFile(data, "w") as archive:
                        write_docx_inventory(archive, strict="purl.oclc.org" in ns)
                        for part, tag in (("document", "document"), ("header1", "hdr")):
                            marker = "<x:tblGridChange/><x:conflictIns/><w14:conflictMode/>"
                            if change and (part == "header1") == change.startswith("w14:"):
                                marker = f"<{change}/>"
                            archive.writestr(f"word/{part}.xml", f"<w:{tag} {decl}>{marker}</w:{tag}>")
                    if change:
                        with self.assertRaisesRegex(ValueError, "Tracked changes remain"):
                            check(data)
                    else:
                        check(data)

    def test_macro_requires_success_and_profile(self):
        for code, created, ok in [(7, False, False), (7, True, False), (0, False, False), (0, True, True)]:
            with self.subTest(code=code, created=created):
                profile = mock.MagicMock()
                folder = profile / "user" / "basic" / "Standard"
                macro = folder / "Module1.xba"
                macro.exists.return_value = folder.exists.return_value = False
                folder.is_dir.return_value = created
                proc = mock.Mock()
                proc.run.return_value.returncode = code
                setup = OfficeOutputBoundaryTests.source_function(
                    self.script, "_setup_libreoffice_macro",
                    dict(Path=Path, subprocess=proc, get_soffice_env=dict,
                         get_soffice_executable=lambda: "fixture", ACCEPT_CHANGES_MACRO="fixture"))
                self.assertEqual(setup(profile), ok)
                self.assertEqual(macro.write_text.call_count, int(ok))
                folder.mkdir.assert_not_called()

    def test_cli_exit_not_derived_from_filename(self):
        import argparse
        tree = ast.parse((ROOT / self.script).read_text(encoding="utf-8"))
        entry = next(n for n in tree.body if isinstance(n, ast.If) and "__name__" in ast.unparse(n.test))
        program = compile(ast.Module(body=[entry], type_ignores=[]), self.script, "exec")
        import io
        with mock.patch.object(sys, "argv", ["accept_changes", "Errors.docx", "ok.docx"]), \
                mock.patch.object(sys, "stdout", io.StringIO()), mock.patch.object(sys, "stderr", io.StringIO()):
            accept = mock.Mock(return_value=(None, "Successfully accepted all tracked changes: Errors.docx"))
            env = dict(__name__="__main__", argparse=argparse, accept_changes=accept, print=mock.Mock())
            exec(program, env)
            accept.return_value = (None, "Error: Failed to setup LibreOffice macro")
            with self.assertRaises(SystemExit) as exit_code:
                exec(program, env)
            self.assertEqual(exit_code.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
