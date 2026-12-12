"""Synthetic-profile regressions for the one-way Antigravity discovery adapters."""
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


ROOT = Path(__file__).absolute().parents[1]
SPEC = importlib.util.spec_from_file_location("antigravity_skills", ROOT / "tool/antigravity-skills.py")
skills = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(skills)


class Discovery(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "可移動 package"
        self.src = self.root / "home/skills"
        self.src.mkdir(parents=True)
        self.profile = self.root / "antigravity/home"
        self.target = self.profile / ".gemini/config/skills"

    def source(self, name, description="An explicitly requested task"):
        path = self.src / name / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n\nUnique source body.\n")
        return path

    def sync(self):
        skills.sync(self.root, self.profile)

    def output(self, name):
        return self.target / skills.adapter_name(name) / "SKILL.md"

    def test_shipped_and_custom_guides_use_the_original_resources(self):
        source = ROOT / "home/skills"
        guides = skills.discover(source)
        self.assertEqual(set(guides), {"browser-debug", "course-assistant", "docx", "pdf",
                                       "pdf-library", "portable-ssh", "pptx", "windows-desktop", "xlsx"})
        for name in guides:
            self.assertIn(("home\\skills\\" + name).encode(), guides[name])
        self.source("custom")
        self.source("apk-test-router")
        self.source("mumu-adb")
        self.source(".system/private")
        self.sync()
        stub = self.output("custom")
        self.assertEqual([p.name for p in self.target.iterdir()], ["antigravity-custom"])
        self.assertNotIn(b"Unique source body", stub.read_bytes())
        self.assertNotIn(str(self.root).encode(), stub.read_bytes())
        stamp = stub.stat().st_mtime_ns
        self.sync()
        self.assertEqual(stamp, stub.stat().st_mtime_ns)

    def test_updates_remove_only_owned_content_and_respect_edits_and_deletions(self):
        items = {name: self.source(name) for name in ("added", "edited", "deleted", "removed", "foreign")}
        foreign = self.output("foreign")
        foreign.parent.mkdir(parents=True)
        foreign.write_text("custom native guide")
        self.sync()
        self.output("edited").write_text("customized discovery")
        self.output("deleted").unlink()
        extra = self.output("removed").with_name("my-notes.md")
        extra.write_text("keep")
        items["removed"].unlink()
        for name in ("added", "edited", "deleted", "foreign"):
            self.source(name, "New description")
        self.sync()
        self.assertIn("New description", self.output("added").read_text())
        self.assertEqual(self.output("edited").read_text(), "customized discovery")
        self.assertEqual(foreign.read_text(), "custom native guide")
        self.assertEqual(extra.read_text(), "keep")
        self.assertFalse(self.output("removed").exists())
        self.assertFalse(self.output("deleted").exists())
        items["edited"].unlink()
        self.sync()
        self.assertEqual(self.output("edited").read_text(), "customized discovery")

    def test_recover_after_adapter_write_before_final_state_save(self):
        self.source("custom")
        save = skills.save_state

        def interrupt(path, installed, pending):
            if not pending:
                raise OSError("interrupted after install")
            save(path, installed, pending)

        with patch.object(skills, "save_state", interrupt), self.assertRaises(OSError):
            self.sync()
        self.source("custom", "Changed while interrupted")
        self.sync()
        self.assertIn("Changed while interrupted", self.output("custom").read_text())

    def test_exclusive_and_unsafe_paths(self):
        self.source("custom")
        self.sync()
        with skills.exclusive(self.profile / ".portable-skills.lock"), self.assertRaises(OSError):
            self.sync()
        state = self.profile / ".portable-skills.json"
        state.write_text(json.dumps({"version": 1, "installed": {"../x": "0"*64}, "pending": {}}))
        with self.assertRaises(ValueError):
            self.sync()
        with self.assertRaises(ValueError):
            skills.sync(self.root, self.root / "home")

    def test_preexisting_hardlink_and_directory_link(self):
        original = self.source("custom")
        outside = self.root.parent / "user.md"
        outside.write_text("independent")
        target = self.output("custom")
        target.parent.mkdir(parents=True)
        os.link(outside, target)
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(outside.read_text(), "independent")
        target.unlink()
        other = self.root.parent / "linked-source"
        original.parent.rename(other)
        try:
            original.parent.symlink_to(other, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(ValueError):
            self.sync()


if __name__ == "__main__":
    unittest.main()
