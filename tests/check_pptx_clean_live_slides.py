"""Regression of live-slide preservation using generated, reopened OOXML fixtures."""
from __future__ import annotations

import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import defusedxml
from pptx import Presentation

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path("home/skills/pptx/scripts")
PRESENTATION = "ppt/presentation.xml"
RELS = "ppt/_rels/presentation.xml.rels"
CONTENT_TYPES = "[Content_Types].xml"
PRESENTATION_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
OFFICE_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SLIDES = ("Active QA page 1", "Active QA page 2")


def archive(parts):
    data = BytesIO()
    with ZipFile(data, "w", ZIP_DEFLATED) as output:
        for name, content in parts.items():
            output.writestr(name, content)
    data.seek(0)
    with ZipFile(data) as result:
        assert result.testzip() is None and sorted(result.namelist()) == sorted(parts)
    data.seek(0)
    return data


def titles(parts):
    return tuple(page.shapes.title.text for page in Presentation(archive(parts)).slides)


def fixture(size=2, *, link_to_third=False):
    presentation = Presentation()
    for i in range(size):
        page = presentation.slides.add_slide(presentation.slide_layouts[0])
        page.shapes.title.text = f"Active QA page {i + 1}"
    if link_to_third:
        presentation.slides[0].shapes.title.click_action.target_slide = presentation.slides[-1]
    data = BytesIO()
    presentation.save(data)
    with ZipFile(data) as source:
        return {part.filename: source.read(part) for part in source.infolist() if not part.is_dir()}


def modify_last_id(parts, transform):
    body = parts[PRESENTATION]
    ids = list(re.finditer(rb'<p:sldId\s[^>]*/>', body))
    assert len(ids) in (2, 3)
    last = ids[-1]
    parts[PRESENTATION] = body[:last.start()] + transform(last[0]) + body[last.end():]


class CleanupLiveSlides(unittest.TestCase):
    def run_cleanup(self, parts):
        with tempfile.TemporaryDirectory(prefix="portable-pptx-clean-test-") as temp:
            package = Path(temp).resolve() / "Codex"
            package.mkdir()
            script = package / SCRIPTS / "clean.py"
            helper = package / SCRIPTS / "office/helpers/__init__.py"
            helper.parent.mkdir(parents=True)
            for file in (script, helper):
                shutil.copyfile(ROOT / file.relative_to(package), file)
            # Non-executed test markers for the ordinary portable-layout guard.
            for marker in ("codex.exe", "env.ps1"):
                (package / marker).write_bytes(b"synthetic layout marker\n")
            tree = package / "work/unpacked"
            tree.mkdir(parents=True)
            for name, data in parts.items():
                item = tree / name
                item.parent.mkdir(exist_ok=True, parents=True)
                item.write_bytes(data)
            original = tree.parent / "original.pptx"
            original.write_bytes(archive(parts).read())
            prior = hashlib.sha256(original.read_bytes()).digest()
            env = {key: value for key, value in os.environ.items()
                   if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "LANG", "LC_ALL", "TEMP", "TMP"}}
            env["PYTHONNOUSERSITE"] = "1"
            env["PYTHONPATH"] = str(Path(defusedxml.__file__).resolve().parents[1])
            completed = subprocess.run([sys.executable, "-B", str(script), str(tree)],
                                       cwd=tree.parent, env=env, capture_output=True, timeout=30)
            self.assertEqual(hashlib.sha256(original.read_bytes()).digest(), prior)
            result = {p.relative_to(tree).as_posix(): p.read_bytes()
                      for p in tree.rglob("*") if p.is_file()}
            return completed, result

    def test_valid_formats_preserve_members_and_reopen(self):
        for variant in ("conventional", "presentation-prefix", "mixed-quote", "relationships-prefix"):
            with self.subTest(variant=variant):
                p = fixture()
                if variant == "presentation-prefix":
                    body = p[PRESENTATION].replace(b"xmlns:p=", b"xmlns:qa=")
                    p[PRESENTATION] = re.sub(rb"(</?)p:", rb"\1qa:", body)
                elif variant == "mixed-quote":
                    modify_last_id(p, lambda node: re.sub(rb'r:id="([^"]+)"', rb"r:id='\1'", node))
                elif variant == "relationships-prefix":
                    for name in (n for n in p if n.endswith(".rels")):
                        p[name] = (p[name].replace(b"<Relationships xmlns=", b"<pkg:Relationships xmlns:pkg=")
                                   .replace(b"</Relationships>", b"</pkg:Relationships>")
                                   .replace(b"<Relationship ", b"<pkg:Relationship "))
                self.assertEqual(titles(p), SLIDES)
                process, after = self.run_cleanup(p)
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(after, p)
                self.assertEqual(titles(after), SLIDES)

    def test_incomplete_graph_refuses_before_any_deletion(self):
        for variant in ("missing-presentation", "missing-content-types", "invalid-content-types",
                        "missing-one-active-rel", "missing-active-slide-file"):
            with self.subTest(variant=variant):
                p = fixture()
                if variant == "missing-presentation":
                    del p[PRESENTATION]
                elif variant == "missing-content-types":
                    del p[CONTENT_TYPES]
                elif variant == "invalid-content-types":
                    p[CONTENT_TYPES] = b"<invalid"
                elif variant == "missing-one-active-rel":
                    d = ET.fromstring(p[PRESENTATION])
                    ids = d.find("{" + PRESENTATION_NS + "}sldIdLst")
                    rid = ids[-1].get("{" + OFFICE_REL_NS + "}id")
                    pattern = rb'<Relationship\s+Id="' + re.escape(rid.encode()) + rb'"[^>]+/>'
                    p[RELS], n = re.subn(pattern, b"", p[RELS])
                    self.assertEqual(n, 1)
                else:
                    del p["ppt/slides/slide2.xml"]
                process, after = self.run_cleanup(p)
                self.assertEqual(process.returncode, 1, process.stderr)
                self.assertEqual(after, p)

    def test_true_orphan_removed_but_real_link_target_kept(self):
        for linked in (False, True):
            with self.subTest(linked=linked):
                p = fixture(3, link_to_third=linked)
                modify_last_id(p, lambda _: b"")
                self.assertEqual(titles(p), SLIDES)
                process, after = self.run_cleanup(p)
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(titles(after), SLIDES)
                if linked:
                    self.assertEqual(after, p)
                else:
                    self.assertEqual(set(p) - set(after), {
                        "ppt/slides/slide3.xml", "ppt/slides/_rels/slide3.xml.rels"
                    })
                    self.assertNotIn(b"/ppt/slides/slide3.xml", after[CONTENT_TYPES])
                    for path in set(after) - {RELS, CONTENT_TYPES}:
                        self.assertEqual(after[path], p[path])


if __name__ == "__main__":
    unittest.main()
