"""Shipped document quickstarts and PDF validation status, without Office or a PDF engine."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]
SKILLS = ROOT / "home/skills"
GUIDES = {
    "docx": ("SKILL.md", "accept_changes comment merge_runs office/safe_ooxml office/validate"),
    "pptx": ("SKILL.md", "add_slide clean thumbnail office/safe_ooxml office/validate"),
    "xlsx": ("SKILL.md", "recalc office/safe_ooxml"),
    "pdf": ("forms.md", "check_bounding_boxes check_fillable_fields convert_pdf_to_images "
            "create_validation_image extract_form_field_info extract_form_structure "
            "fill_fillable_fields fill_pdf_form_with_annotations"),
}


class SkillGuidanceTests(unittest.TestCase):
    def test_quickstarts_point_to_public_skill_commands(self):
        for skill, (filename, names) in GUIDES.items():
            with self.subTest(skill=skill):
                folder = SKILLS / skill
                guide = (folder / filename).read_text(encoding="utf-8")
                expected = {f"scripts/{name}.py" for name in names.split()}
                self.assertEqual(set(re.findall(r"\bscripts/[\w./-]+", guide)), expected)
                self.assertNotIn("soffice.py", guide.lower())
                commands = guide.split("& $env:CODEX_PYTHON ")[1:]
                self.assertTrue(commands)
                for command in commands:
                    match = re.match(r"\(Join-Path \$SkillDir '([^']+)'\)", command)
                    self.assertIsNotNone(match, command[:100])
                    self.assertIn(match[1], expected)
                for name in expected:
                    source = (folder / name).read_text(encoding="utf-8")
                    self.assertIn('if __name__ == "__main__":', source, name)

    def test_box_examples_and_failure_exit_codes(self):
        script = SKILLS / "pdf/scripts/check_bounding_boxes.py"
        guide = (SKILLS / "pdf/forms.md").read_text(encoding="utf-8")
        examples = [json.loads(s) for s in re.findall(r"```json\n(.*?)\n```", guide, re.S)]
        self.assertEqual(len(examples), 2)
        field = examples[0]["form_fields"][0]
        overlap = dict(field, entry_bounding_box=field["label_bounding_box"])
        small = dict(field, entry_text={"text": "X", "font_size": 32})
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as tmp:
            fields = Path(tmp) / "fields.json"

            def run(*args):
                return subprocess.run([sys.executable, "-B", "-E", "-s", str(script), *args],
                                      cwd=tmp, capture_output=True, timeout=30)

            self.assertEqual(run().returncode, 1)
            self.assertEqual(run(str(fields)).returncode, 1)
            invalid = [
                ("{", b"JSON"),
                ("[]", b"form_fields"),
                ('{"form_fields": {}}', b"form_fields"),
                ('{"form_fields": [null]}', b"form_fields[0]"),
            ]
            for key, value in (
                ("page_number", True), ("description", None),
                ("label_bounding_box", [1, 2]), ("entry_bounding_box", [1, 2, "3", 4]),
                ("entry_text", None), ("entry_text", {"font_size": "10"}),
            ):
                bad = dict(field, **{key: value})
                invalid.append((json.dumps({"form_fields": [bad]}), key.encode()))
            for raw, detail in invalid:
                with self.subTest(detail=detail, raw=raw):
                    fields.write_text(raw, encoding="utf-8")
                    result = run(str(fields))
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, b"")
                    self.assertTrue(result.stderr.startswith(b"Error: "), result.stderr)
                    self.assertIn(detail, result.stderr)
                    self.assertNotIn(b"Traceback", result.stderr)
                    self.assertEqual(fields.read_text(encoding="utf-8"), raw)

            for kind in ("label", "entry"):
                key = f"{kind}_bounding_box"
                for edge in (2, 3):
                    for delta in (0, -1):
                        with self.subTest(key=key, edge=edge, delta=delta):
                            box = field[key].copy()
                            box[edge] = box[edge - 2] + delta
                            bad = dict(field, **{key: box})
                            if delta == 0:
                                bad.pop("entry_text")
                            fields.write_text(json.dumps({"form_fields": [bad]}), encoding="utf-8")
                            result = run(str(fields))
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stderr, b"")
                            self.assertEqual(result.stdout.decode().splitlines(), [
                                "Read 1 fields",
                                f"FAILURE: {kind} bounding box for form_fields[0] must have "
                                f"positive width and height ({box})",
                            ])

            touching = dict(field, entry_bounding_box=[87, 63, 110, 73])
            collapsed = dict(field, entry_bounding_box=[92, 63, 92, 79])
            many = [dict(collapsed, page_number=i + 1) for i in range(20)]
            for data, code, message in (
                ({"form_fields": [touching]}, 0, b"SUCCESS:"),
                ({"form_fields": many}, 2, b"Aborting further checks"),
                (examples[0], 0, b"SUCCESS:"),
                (examples[1], 0, b"SUCCESS:"),
                ({"form_fields": [overlap]}, 2, b"FAILURE: intersection"),
                ({"form_fields": [small]}, 2, b"FAILURE: entry bounding box height"),
                ({"form_fields": [overlap] * 6}, 2, b"Aborting further checks"),
            ):
                with self.subTest(code=code, message=message):
                    fields.write_text(json.dumps(data), encoding="utf-8")
                    result = run(str(fields))
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertIn(message, result.stdout)
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(json.loads(fields.read_text(encoding="utf-8")), data)


if __name__ == "__main__":
    unittest.main()
