"""Command line on the fixture tree (Pflichtenheft A2.1, A2.3, P2.2, P2.3, R-DS-1)."""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fixture_builder import EXPECTED, SECRET, build
from tokenometer import paths
from tokenometer.cli import main

COMMANDS = [
    ["ingest"], ["daily"], ["weekly"], ["monthly"], ["projects"], ["project", "beta"], ["sessions"],
    ["models"], ["prices"], ["config", "get"], ["config", "path"], ["doctor"],
]


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        build(self.tmp)  # tmp/projects acts as ~/.claude/projects
        self.home = self.tmp / "home"
        self.home.mkdir()
        # offline: never download prices in tests; bundled fallback table is used
        (self.home / "config.json").write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC"}),
                                               encoding="utf-8")
        # never touch the real app folders of the machine running the tests
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--home", str(self.home)])
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *args):
        code, out, err = self.run_cli(*args, "--json")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    # A2.1 --------------------------------------------------------------------------------
    def test_every_command_runs_and_json_is_valid(self):
        for cmd in COMMANDS:
            with self.subTest(cmd=cmd):
                doc = self.run_json(*cmd)
                self.assertEqual(doc["tool"], "tokenometer")
                self.assertEqual(doc["schema"], 1)
                self.assertIn("data", doc)
                self.assertTrue(doc["generated_at"].endswith("Z"))

    def test_every_command_runs_as_text_in_both_languages(self):
        for lang in ("de", "en"):
            for cmd in COMMANDS:
                with self.subTest(lang=lang, cmd=cmd):
                    code, out, err = self.run_cli(*cmd, "--lang", lang)
                    self.assertEqual(code, 0, err)
                    self.assertTrue(out.strip())
                    self.assertNotIn(SECRET, out + err)  # R-DS-1

    def test_daily_numbers_match_fixture(self):
        doc = self.run_json("daily")
        total = doc["data"]["total"]
        self.assertEqual(total["output"], EXPECTED["output"])
        self.assertEqual(total["records"], EXPECTED["records"])
        self.assertEqual({r["key"]: r["active_seconds"] for r in doc["data"]["rows"]},
                         EXPECTED["active_seconds_by_utc_day"])
        self.assertEqual(doc["prices"]["source"], "fallback")

    def test_filters_are_echoed_and_applied(self):
        doc = self.run_json("daily", "--since", "2026-11-04", "--until", "2026-11-04")
        self.assertEqual(doc["filters"]["since"], "2026-11-04")
        self.assertEqual(doc["data"]["total"]["output"], 15)

    def test_german_number_format_in_table(self):
        code, out, _ = self.run_cli("daily", "--lang", "de")
        self.assertIn("03.11.2026", out)
        self.assertIn("5.000", out)  # cache read 2000 + 3000 on 03.11.
        self.assertIn("$", out)
        code, out, _ = self.run_cli("daily", "--lang", "en")
        self.assertIn("2026-11-03", out)
        self.assertIn("5,000", out)

    def test_project_detail(self):
        doc = self.run_json("project", "alpha")
        data = doc["data"]
        self.assertEqual(data["project_key"], "d:/proj/alpha")
        self.assertEqual(data["total"]["output"], EXPECTED["output_by_project"]["D:/proj/alpha"])
        self.assertEqual({r["key"] for r in data["models"]},
                         {"claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"})
        self.assertEqual(data["effort_sources"], {"log": 5})

    def test_project_not_found_and_ambiguous(self):
        code, _, err = self.run_cli("project", "gibtsnicht", "--lang", "de")
        self.assertEqual(code, 2)
        self.assertIn("gibtsnicht", err)
        code, _, err = self.run_cli("project", "proj", "--lang", "en")
        self.assertEqual(code, 2)
        self.assertIn("alpha", err)
        self.assertIn("beta", err)

    def test_sessions_newest_first_and_limit(self):
        doc = self.run_json("sessions", "--limit", "1")
        self.assertEqual([r["key"] for r in doc["data"]["rows"]], ["claude_code:S3"])
        self.assertEqual(doc["data"]["total"]["records"], EXPECTED["records"])

    def test_models_and_prices(self):
        doc = self.run_json("models")
        self.assertIn("claude-unknown-9", {r["key"] for r in doc["data"]["models"]})
        doc = self.run_json("prices")
        self.assertEqual(doc["data"]["models_without_price"], ["claude-unknown-9"])

    def test_config_set_get(self):
        code, _, err = self.run_cli("config", "set", "idle_user_minutes", "7")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.run_json("config", "get", "idle_user_minutes")["data"]["value"], 7)
        stored = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["prices"]["auto_update"], False)  # other keys untouched
        code, _, err = self.run_cli("config", "set", "no_such_key", "1")
        self.assertEqual(code, 2)

    def test_config_refuses_infinite_numbers_and_text_as_source_paths(self):
        # session 11: "Infinity" was saved and crashed every evaluation; a text path was walked character by
        # character (one of them the drive root); "no" counted as true for enabled
        for key, value in (("idle_user_minutes", "Infinity"), ("usd_rate", "NaN"), ("hourly_rate", "1e400"),
                           ("sources.claude_code.paths", "D:\\snap"), ("sources.claude_code.enabled", "no"),
                           ("sources.chat", '{"enabled": true}')):
            with self.subTest(key=key):
                code, _, err = self.run_cli("config", "set", key, value)
                self.assertEqual(code, 2, err)
        self.assertEqual(self.run_cli("config", "set", "sources.claude_code.paths", '["D:\\\\snap"]')[0], 0)

    def test_hand_edited_config_with_wrong_types_falls_back_to_defaults(self):
        (self.home / "config.json").write_text(
            '{"prices": null, "timezone": 5, "idle_user_minutes": Infinity, "usd_rate": 0.86, '
            '"backup": {"enabled": true, "future_key": 1}}', encoding="utf-8")
        code, out, err = self.run_cli("daily", "--json", "--no-ingest")
        self.assertEqual(code, 0, err)
        self.assertIn("idle_user_minutes", err)
        self.assertIn("prices", err)
        self.assertIn("timezone", err)
        self.assertNotIn("usd_rate", err)
        self.assertNotIn("backup", err)  # unknown sub-keys may come from a newer version: kept
        self.assertNotIn("Traceback", err)
        json.loads(out)

    def test_port_out_of_range_is_a_message(self):
        code, _, err = self.run_cli("start", "--port", "70000", "--no-browser", "--no-ingest")
        self.assertEqual(code, 2, err)
        self.assertIn("70000", err)
        self.assertNotIn("Traceback", err)

    def test_no_ingest_reads_nothing(self):
        doc = self.run_json("daily", "--no-ingest")
        self.assertEqual(doc["data"]["rows"], [])

    def test_since_after_until_is_an_error(self):
        code, _, _ = self.run_cli("daily", "--since", "2026-11-05", "--until", "2026-11-01")
        self.assertEqual(code, 2)

    # A2.3 --------------------------------------------------------------------------------
    def test_doctor_reports_missing_source_as_not_measurable(self):
        empty = self.tmp / "empty-claude"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(empty)}):
            doc = self.run_json("doctor")
            code, out, _ = self.run_cli("doctor", "--lang", "de")
        checks = {c["check"]: c for c in doc["data"]}
        self.assertEqual(checks["source.claude_code"]["status"], "not_measurable")
        self.assertEqual(checks["source.claude_code"]["values"]["state"], "missing")
        self.assertEqual(checks["source.cowork_local"]["status"], "not_measurable")
        self.assertEqual(checks["cost_state"]["status"], "not_measurable")
        self.assertIn("[nicht messbar] Quelle claude_code", out)

    def test_doctor_cost_state_cross_check(self):
        doc = self.run_json("doctor")
        cs = {c["check"]: c for c in doc["data"]}["cost_state"]["values"]
        # only S1 has a cost-state line; its total is 0.0215 USD (fixture)
        self.assertEqual((cs["sessions_with_cost_state"], cs["matched_sessions"]), (1, 1))
        self.assertAlmostEqual(cs["cost_state_matched_usd"], 0.0215, places=9)
        self.assertEqual(cs["sessions_without_cost_state"], 2)
        self.assertGreater(cs["ours_matched_usd"], 0)

    def test_doctor_subagent_output_check(self):
        checks = {c["check"]: c for c in self.run_json("doctor")["data"]}
        sub = checks["subagent_output"]
        # fixture subagent B1 has 30 output tokens -> not suspicious
        self.assertEqual((sub["status"], sub["values"]["subagent_records"], sub["values"]["tiny_output_records"]),
                         ("ok", 1, 0))


if __name__ == "__main__":
    unittest.main()
