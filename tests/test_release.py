"""Phase 9: README checklist (A9.3), CI file (P9.5), platform paths without Windows assumptions."""
from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

from tokenometer import paths

ROOT = Path(__file__).resolve().parent.parent

# A9.3 checklist: (id, regex per language file)
CHECKLIST = {
    "README.md": {
        "pip": r"pip install tokenometer", "uv": r"uv tool install", "double-click": r"[Dd]ouble-click",
        "privacy": r"## Privacy", "backup": r"## Turn the backup on", "estimated": r"\*\*estimated\*\*",
        "not affiliated": r"Not affiliated with Anthropic", "machine-translated": r"machine-translated",
    },
    "README.de.md": {
        "pip": r"pip install tokenometer", "uv": r"uv tool install", "double-click": r"Doppelklick",
        "privacy": r"## Datenschutz", "backup": r"## Die Sicherung muss eingeschaltet sein",
        "estimated": r"\*\*geschätzte\*\*", "not affiliated": r"Nicht mit Anthropic verbunden",
        "machine-translated": r"maschinell übersetzt",
    },
}


class ReadmeChecklist(unittest.TestCase):
    def test_a93_all_mandatory_notes(self):
        for name, items in CHECKLIST.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            for key, pattern in items.items():
                with self.subTest(file=name, item=key):
                    self.assertTrue(re.search(pattern, text), f"{name}: missing '{key}'")

    def test_readme_links_exist(self):
        for name in CHECKLIST:
            text = (ROOT / name).read_text(encoding="utf-8")
            for target in re.findall(r"\]\((?!http)([^)#]+)\)", text):
                with self.subTest(file=name, target=target):
                    self.assertTrue((ROOT / target).exists())

    def test_pyproject_points_to_readme(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('readme = "README.md"', text)
        self.assertIn("tokenometer-start", text)


class CiFile(unittest.TestCase):
    def test_matrix_and_steps(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for needle in ("windows-latest", "macos-latest", "ubuntu-latest", '"3.10"', '"3.12"', '"3.14"',
                       "unittest discover", "check_locales.py", "python -m build"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)


class PlatformPaths(unittest.TestCase):
    def setUp(self):
        paths.set_data_home(None)

    def _home(self, platform: str, env: dict) -> Path:
        clean = {k: v for k, v in os.environ.items() if k not in ("TOKENOMETER_HOME", "LOCALAPPDATA", "XDG_DATA_HOME")}
        clean.update(env)
        with mock.patch.object(sys, "platform", platform), mock.patch.dict(os.environ, clean, clear=True):
            return paths.data_home()

    def test_macos_home(self):
        self.assertEqual(self._home("darwin", {}).parts[-3:], ("Library", "Application Support", "Tokenometer"))

    def test_linux_home_xdg(self):
        home = self._home("linux", {"XDG_DATA_HOME": str(ROOT / "xdg")})
        self.assertEqual(home, ROOT / "xdg" / "tokenometer")

    def test_linux_home_default(self):
        self.assertEqual(self._home("linux", {}).parts[-3:], (".local", "share", "tokenometer"))

    def test_claude_app_dirs_without_windows_variables(self):
        clean = {k: v for k, v in os.environ.items() if k not in ("LOCALAPPDATA", "APPDATA")}
        with mock.patch.object(sys, "platform", "linux"), mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(paths.claude_app_dirs(), [])
            self.assertEqual(paths.plan_usage_files(), [])
            self.assertEqual(paths.cowork_session_roots(), [])


if __name__ == "__main__":
    unittest.main()
