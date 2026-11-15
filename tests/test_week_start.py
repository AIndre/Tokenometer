"""Config week_start (P3.2): weeks Monday-Sunday (ISO, default) or Sunday-Saturday.

Rule: with "sunday" the Sunday belongs to the week of the following Monday and carries its ISO number.
Checked in the CLI, in the report's Python twin (aggregate.select) and - with Node.js - in model.js (A4.2).
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests.fixture_builder import ALPHA, _assistant, _usage, _write, build
from tokenometer import paths
from tokenometer.analysis import aggregate
from tokenometer.analysis.query import bucket_key, week_key
from tokenometer.cli import main
from tokenometer.output import htmlreport

NODE = shutil.which("node")

# fixture: 7 records on Tue 03.11. and Wed 04.11.2026; added here: Sat 07.11., Sun 08.11., Mon 09.11.
EXPECTED = {
    "monday": {"2026-W45": 7 + 2, "2026-W46": 1},  # Sunday 08.11. closes ISO week 45
    "sunday": {"2026-W45": 7 + 1, "2026-W46": 2},  # Sunday 08.11. opens the week of Monday 09.11.
}


class WeekKeyTest(unittest.TestCase):
    def test_rule(self):
        sun, sat, mon = date(2026, 11, 8), date(2026, 11, 7), date(2026, 11, 9)
        self.assertEqual([week_key(d) for d in (sat, sun, mon)], ["2026-W45", "2026-W45", "2026-W46"])
        self.assertEqual([week_key(d, "sunday") for d in (sat, sun, mon)], ["2026-W45", "2026-W46", "2026-W46"])
        # year boundary: Sunday 03.01.2027 belongs to ISO week 1 of 2027 with a Sunday start (week 53 of 2026 else)
        self.assertEqual(week_key(date(2027, 1, 3)), "2026-W53")
        self.assertEqual(week_key(date(2027, 1, 3), "sunday"), "2027-W01")
        self.assertEqual(bucket_key("week", sun, "sunday"), "2026-W46")
        self.assertEqual(bucket_key("day", sun, "sunday"), "2026-11-08")


class WeekStartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-week-"))
        projects = build(self.tmp)
        lines = [_assistant("S9", f"2026-11-0{d}T10:00:00.000Z", f"msg_W{d}", f"req_W{d}", "claude-opus-5-5",
                            _usage(1, 2), "end_turn", ALPHA, effort="high") for d in (7, 8, 9)]
        _write(projects / "D--proj-alpha" / "week-start.jsonl", lines)
        self.home = self.tmp / "home"
        self.home.mkdir()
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
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue()

    def configure(self, week_start):
        cfg = {"prices": {"auto_update": False}, "timezone": "UTC", "week_start": week_start}
        (self.home / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def test_cli_and_both_report_twins_follow_week_start(self):
        for week_start, expected in EXPECTED.items():
            with self.subTest(week_start=week_start):
                self.configure(week_start)
                rows = json.loads(self.run_cli("weekly", "--json"))["data"]["rows"]
                cli = {r["key"]: r["records"] for r in rows}
                self.assertEqual(cli, expected)
                target = self.tmp / f"report-{week_start}.html"
                self.run_cli("report", "--out", str(target))
                data = htmlreport.extract_data(target.read_text(encoding="utf-8"))
                self.assertEqual(data["meta"]["week_start"], week_start)
                twin = {r["key"]: r["records"] for r in aggregate.select(data, by="week")["rows"]}
                self.assertEqual(twin, expected)
                if NODE:
                    self.assertEqual(self.browser_weeks(data), expected)

    def browser_weeks(self, data):
        job = self.tmp / "job.json"
        job.write_text(json.dumps(data), encoding="utf-8")
        script = ("const TM=require(process.argv[1]);const fs=require('fs');"
                  "const m=TM.prepare(JSON.parse(fs.readFileSync(process.argv[2],'utf8')));"
                  "const r=TM.summary(m,{},'week').rows;const o={};for(const k in r)o[k]=r[k].records;"
                  "process.stdout.write(JSON.stringify(o));")
        res = subprocess.run([NODE, "-e", script, str(htmlreport.ASSETS / "model.js"), str(job)],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)


if __name__ == "__main__":
    unittest.main()
