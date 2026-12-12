"""Exercise the real dispatcher with inert PS adapters. No account or runtime initialization."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which("powershell.exe" if os.name == "nt" else "pwsh")


@unittest.skipUnless(POWERSHELL, "PowerShell required")
class Dispatcher(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="AI 入口 ")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.entry = self.dir / "run-ai.ps1"
        shutil.copyfile(ROOT / self.entry.name, self.entry)
        for name in ("codex", "antigravity"):
            (self.dir / f"run-{name}.ps1").write_text(
                "$record = @{provider='" + name + "'; argv=@($args)}\n"
                "[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'seen.json'), "
                "(ConvertTo-Json -InputObject $record -Compress))\n"
                "if ($args.Count) { exit 17 }; exit 80\n", encoding="utf-8-sig")

    def invoke(self, *args, feed=""):
        result = self.dir / "seen.json"
        result.unlink(missing_ok=True)
        proc = subprocess.run([POWERSHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                               "-File", str(self.entry), *args], input=feed.encode(), capture_output=True,
                              cwd=self.dir, timeout=20)
        if proc.returncode not in (0, 17, 80):
            self.fail(proc.stderr.decode(errors="replace"))
        record = json.loads(result.read_text(encoding="utf-8-sig")) if result.exists() else None
        return proc.returncode, record

    def test_selector_and_back(self):
        self.assertEqual(self.invoke(feed="0\n"), (0, None))
        for name, key in (("codex", "1"), ("antigravity", "2")):
            self.assertEqual(self.invoke(feed="9\n" + key + "\n"), (80, dict(provider=name, argv=[])))
            self.assertEqual(self.invoke("--" + name), (0, dict(provider=name, argv=[])))

    def test_only_the_first_selector_routes(self):
        for flags, provider in (([], "codex"), (["--codex"], "codex"), (["--antigravity"], "antigravity")):
            args = ["exec", "一 二", "--antigravity", "--codex", "a&b", "x=y"]
            self.assertEqual(self.invoke(*flags, *args), (17, dict(provider=provider, argv=args)))


if __name__ == "__main__":
    unittest.main()
