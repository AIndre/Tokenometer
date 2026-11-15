"""Share card and monthly review as PNG (Pflichtenheft §9, P5.4, P5.5, A5.3).

The report draws both pictures on a canvas (output/report/share.js); `export --format png` lets the
installed Edge/Chrome draw them headless and takes the pixels plus every drawn text. The texts are what the
anonymous check searches (A5.3: text search over the sources of the picture); the numbers on the picture
must equal the CLI.
"""

import contextlib
import io
import json
import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fixture_builder import SECRET, build
from tokenometer import paths
from tokenometer.cli import main
from tokenometer.config import Config, ConfigValueError, validated_set
from tokenometer.i18n import Translator
from tokenometer.output import headless

NAMES = ("alpha", "beta", ":/proj", r":\proj", "kunde x")  # project names, folders, Etikett of the fixture
NO_BROWSER = headless.find_browser() is None


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", data[16:24])


class ShareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        build(self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.write_config()
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()
        self.out = self.tmp / "out"

    def tearDown(self):
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_config(self, **extra):
        cfg = {"prices": {"auto_update": False}, "timezone": "UTC", "language": "de",
               "project_labels": {"alpha": "Kunde X"}, **extra}
        (self.home / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--home", str(self.home)])
        return code, out.getvalue(), err.getvalue()

    def png(self, name, *extra):
        target = self.out / name
        code, out, err = self.run_cli("export", "--format", "png", "--out", str(target), "--json", *extra)
        self.assertEqual(code, 0, err + out)
        return target, json.loads(out)["data"]

    def assert_anonymous(self, texts):
        joined = "\n".join(texts).lower()
        for name in NAMES:
            self.assertTrue(name not in joined, name)
        self.assertNotIn(SECRET, joined)  # R-DS-1

    @unittest.skipIf(NO_BROWSER, "no Edge/Chrome")
    def test_card_numbers_equal_the_cli_and_default_is_anonymous(self):
        target, info = self.png("card.png")  # no flag: anonymous_share = true (default)
        self.assertEqual(png_size(target), (2400, 1260))
        self.assertEqual(info["kind"], "card")
        self.assertTrue(info["anonymous"])
        _, out, _ = self.run_cli("daily", "--json")
        total = json.loads(out)["data"]["total"]
        raw = info["raw"]
        self.assertEqual(raw["tokens"], total["total_tokens"])
        self.assertAlmostEqual(raw["cost_usd"], total["cost_usd"], places=6)
        self.assertEqual(raw["sessions"], total["sessions"])
        self.assertAlmostEqual(raw["active_seconds"], total["active_seconds"], places=3)
        de = Translator("de")
        self.assertIn(de.t("report.share.made_with", name="Tokenometer"), info["texts"])
        self.assertIn(de.t("report.anon.project", x="A"), info["texts"])
        self.assert_anonymous(info["texts"])

    @unittest.skipIf(NO_BROWSER, "no Edge/Chrome")
    def test_named_card_shows_names_and_pseudonym_only_when_asked(self):
        self.write_config(share_name="Testpilot")
        _, anon = self.png("a.png", "--anonymous")
        self.assert_anonymous(anon["texts"])
        self.assertNotIn("Testpilot", anon["texts"])
        _, named = self.png("n.png", "--no-anonymous", "--theme", "light", "--lang", "en")
        joined = "\n".join(named["texts"])
        self.assertIn("Testpilot", named["texts"])
        self.assertTrue("alpha" in joined or "beta" in joined, "project names on the named card")
        self.assertIn(Translator("en").t("report.share.made_with", name="Tokenometer"), named["texts"])
        self.write_config(anonymous_share=False)
        _, cfg_named = self.png("c.png")
        self.assertFalse(cfg_named["anonymous"])

    @unittest.skipIf(NO_BROWSER, "no Edge/Chrome")
    def test_monthly_review_numbers_and_anonymous(self):
        target, info = self.png("review.png", "--month", "2026-11", "--anonymous")
        self.assertEqual(png_size(target), (2160, 2700))
        self.assertEqual(info["kind"], "review")
        self.assertEqual(info["month"], "2026-11")
        _, out, _ = self.run_cli("monthly", "--json")
        rows = {r["key"]: r for r in json.loads(out)["data"]["rows"]}
        month = rows["2026-11"]
        raw = info["raw"]
        self.assertEqual(raw["tokens"], month["total_tokens"])
        self.assertAlmostEqual(raw["cost_usd"], month["cost_usd"], places=6)
        self.assertEqual(raw["sessions"], month["sessions"])
        self.assertEqual(raw["previous_tokens"], 0)
        self.assertEqual(raw["active_days"], 2)
        self.assertIn("November 2026", info["texts"])
        self.assert_anonymous(info["texts"])

    @unittest.skipIf(NO_BROWSER, "no Edge/Chrome")
    def test_filters_reach_the_card(self):
        _, info = self.png("f.png", "--project", "beta", "--no-anonymous")
        _, out, _ = self.run_cli("daily", "--json", "--project", "beta")
        self.assertEqual(info["raw"]["tokens"], json.loads(out)["data"]["total"]["total_tokens"])
        self.assertTrue(any("beta" in x for x in info["texts"]))

    def test_wrong_options_are_usage_errors(self):
        for args in (["--format", "xlsx", "--month", "2026-11"], ["--format", "csv", "--theme", "dark"],
                     ["--format", "png", "--month", "2026-13"], ["--format", "png", "--month", "11-2026"]):
            code, _, err = self.run_cli("export", *args)
            self.assertEqual(code, 2, args)
            self.assertTrue(err.strip())

    @unittest.skipIf(NO_BROWSER, "no Edge/Chrome")
    def test_month_without_data_is_a_usage_error(self):
        code, _, err = self.run_cli("export", "--format", "png", "--month", "2025-01", "--out", str(self.out / "x.png"))
        self.assertEqual(code, 2)
        self.assertIn("2025-01", err)
        self.assertFalse((self.out / "x.png").exists())

    def test_share_name_setting(self):
        cfg = Config({"share_name": None})
        self.assertEqual(validated_set(cfg, "share_name", "  Kim  "), "Kim")
        self.assertIsNone(validated_set(cfg, "share_name", ""))
        with self.assertRaises(ConfigValueError):
            validated_set(cfg, "share_name", "x" * 41)
        with self.assertRaises(ConfigValueError):
            validated_set(cfg, "share_name", 7)


if __name__ == "__main__":
    unittest.main()
