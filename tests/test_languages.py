"""Phase 8: language files, the check script, flags, RTL (P8.1-P8.3, E-15)."""

import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

from tokenometer.config import SUPPORTED_LANGUAGES
from tokenometer.i18n import LOCALES_DIR, RTL_LANGUAGES, Translator, available_languages
from tokenometer.output import htmlreport, settings

ROOT = Path(__file__).resolve().parent.parent
PHASE8 = "en de zh hi es ar pt ru ja ko fr tr it id bn ur vi pl nl uk".split()


def load_script():
    spec = importlib.util.spec_from_file_location("check_locales", ROOT / "scripts" / "check_locales.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LanguageFilesTest(unittest.TestCase):
    def test_twenty_languages(self):
        self.assertEqual(sorted(SUPPORTED_LANGUAGES), sorted(PHASE8))
        self.assertEqual(available_languages(), sorted(PHASE8))

    def test_a81_script_finds_no_problem(self):
        self.assertEqual(load_script().check(LOCALES_DIR), [])

    def test_language_names_are_native(self):
        names = {}
        for lang in available_languages():
            names[lang] = json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))["_language_name"]
        self.assertEqual(len(set(names.values())), 20, "each language needs its own name")
        self.assertEqual(names["de"], "Deutsch")

    def test_files_keep_the_layout(self):
        for lang in available_languages():
            raw = (LOCALES_DIR / f"{lang}.json").read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{lang}: BOM")
            self.assertNotIn(b"\r", raw, f"{lang}: CRLF")

    def test_page_texts_have_every_language(self):
        texts = htmlreport.page_texts()
        self.assertEqual(sorted(texts), sorted(PHASE8))
        keys = set(texts["en"])
        for lang, data in texts.items():
            self.assertEqual(set(data), keys, lang)

    def test_formats_per_language(self):
        self.assertEqual(Translator("fr").number(1234.5, 1), "1 234,5")
        self.assertEqual(Translator("es").money(12.345), "12,35 $")
        self.assertEqual(Translator("ja").money(12.345), "$12.35")


class CheckScriptTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_script()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def put(self, name, data):
        (self.dir / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    def test_reports_missing_extra_placeholder_and_backtick(self):
        self.put("en", {"_language_name": "English", "a": "x {n} y", "b": "`cmd`", "c": "plain"})
        self.put("xx", {"_language_name": "Xx", "a": "x {m} y", "b": "cmd", "d": "extra"})
        problems = self.mod.check(self.dir)
        self.assertIn("xx: missing c", problems)
        self.assertIn("xx: extra d", problems)
        self.assertIn("xx: placeholders a", problems)
        self.assertIn("xx: backticks b", problems)

    def test_invalid_json_and_json_example_braces(self):
        self.put("en", {"_language_name": "English", "a": 'e.g. {"k": "v"}'})
        self.put("yy", {"_language_name": "Yy", "a": 'z. B. {"s": "w"}'})
        (self.dir / "zz.json").write_text("{broken", encoding="utf-8")
        problems = self.mod.check(self.dir)
        self.assertEqual(problems, ["zz: invalid file (JSONDecodeError)"])

    def test_output_has_no_values(self):
        self.put("en", {"_language_name": "English", "secret.key": "TOPSECRETVALUE"})
        self.put("xx", {"_language_name": "Xx", "secret.key": "OTHERVALUE {n}"})
        self.assertFalse(any("VALUE" in p for p in self.mod.check(self.dir)))


class FlagsAndRtlTest(unittest.TestCase):
    flags_js = (ROOT / "src" / "tokenometer" / "output" / "report" / "flags.js").read_text(encoding="utf-8")

    def test_every_language_has_a_flag(self):
        for lang in PHASE8:
            self.assertRegex(self.flags_js, rf"\n    {lang}: ", f"no flag for {lang}")

    def test_rtl_languages_match_python_and_js(self):
        js = re.search(r"TokenRTL = new Set\(\[(.*?)\]\)", self.flags_js).group(1)
        self.assertEqual(set(re.findall(r"'(\w+)'", js)), set(RTL_LANGUAGES))
        self.assertEqual(set(RTL_LANGUAGES), {"ar", "ur"})

    def test_pages_ship_flags_and_direction(self):
        html = htmlreport.render({"meta": {}}, "ar")
        self.assertIn("TokenFlags", html)
        self.assertIn("dir = window.TokenRTL", html)
        self.assertIn("inset-inline-start", html)
        self.assertIn("flags.js", htmlreport.SCRIPTS)
        self.assertIn("flags.js", settings.SCRIPTS)


if __name__ == "__main__":
    unittest.main()
