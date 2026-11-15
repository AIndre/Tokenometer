import json
import unittest

from tokenometer.i18n import LOCALES_DIR, Translator, available_languages


class I18nTest(unittest.TestCase):
    def test_all_locales_have_all_english_keys(self):
        en = set(json.loads((LOCALES_DIR / "en.json").read_text(encoding="utf-8")))
        for lang in available_languages():
            keys = set(json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8")))
            self.assertEqual(en - keys, set(), f"{lang} is missing keys")

    def test_number_formats(self):
        self.assertEqual(Translator("de").number(1234567.891, 2), "1.234.567,89")
        self.assertEqual(Translator("en").number(1234567.891, 2), "1,234,567.89")

    def test_compact_and_money(self):
        self.assertEqual(Translator("de").compact(12_345_678), "12,3 M")
        self.assertEqual(Translator("de").money(12.345), "12,35 $")
        self.assertEqual(Translator("en").money(12.345), "$12.35")
        self.assertEqual(Translator("de").money(None), "kein Preis")

    def test_fallback(self):
        tr = Translator("xx")
        self.assertEqual(tr.lang, "en")
        self.assertEqual(tr.t("does.not.exist"), "does.not.exist")
        self.assertIn("as of 2026", tr.t("cost.estimated_note", source="LiteLLM", as_of="2026"))

    def test_duration(self):
        self.assertEqual(Translator("de").duration(3 * 3600 + 7 * 60), "3 h 07 min")
        self.assertEqual(Translator("de").duration(59), "1 min")


if __name__ == "__main__":
    unittest.main()
