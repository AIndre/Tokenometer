"""Source plan_usage on a fake desktop-app folder (Pflichtenheft P6.3, §6.8.4, R-DS-5, A6.5)."""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from tests.fixture_builder import SECRET, build
from tests.test_cowork import FORBIDDEN_APP
from tokenometer import cli, paths
from tokenometer.analysis.plan import plan_light, plan_usage_summary
from tokenometer.cli import main
from tokenometer.sources.plan_usage import PlanUsageSource, parse_samples
from tokenometer.store import Store
from tokenometer.store.ingest import ingest


def _ms(iso):
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


SAMPLES = [
    {"org": SECRET, "t": _ms("2026-11-04T21:00:00Z"), "u": {"fh": 40, "sd": 50}},
    {"org": SECRET, "t": _ms("2026-11-05T08:00:00Z"), "u": {"fh": 20, "sd": 55}},
    {"org": SECRET, "t": _ms("2026-11-05T10:00:00Z"), "u": {"fh": 85, "sd": 60, "xu": 12.5}},
    {"org": SECRET, "u": {"fh": 1, "sd": 1}},       # no time: unusable
    {"org": SECRET, "t": _ms("2026-11-05T11:00:00Z")},  # no values: unusable
]


class PlanUsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        self.app = self.tmp / "Local" / "Claude-Data" / "claude_abc"
        for name in FORBIDDEN_APP:
            p = self.app / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(SECRET, encoding="utf-8")
        self.file = self.app / "plan-usage-history.json"
        self.write(SAMPLES)
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp / "Local"),
                                                "APPDATA": str(self.tmp / "Roaming")})
        self.env.start()
        self.store = Store(self.tmp / "db.sqlite")

    def tearDown(self):
        self.store.close()
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, samples):
        self.file.write_text(json.dumps({"version": 2, "samples": samples}), encoding="utf-8")

    def count(self):
        return self.store.conn.execute("SELECT COUNT(*) FROM plan_usage").fetchone()[0]

    def test_parse(self):
        samples, bad = parse_samples({"version": 2, "samples": SAMPLES})
        self.assertEqual(bad, 2)
        self.assertEqual([(s.t, s.five_hour, s.seven_day, s.extra) for s in samples], [
            ("2026-11-04T21:00:00.000Z", 40.0, 50.0, None),
            ("2026-11-05T08:00:00.000Z", 20.0, 55.0, None),
            ("2026-11-05T10:00:00.000Z", 85.0, 60.0, 12.5),
        ])
        self.assertEqual(len({s.org_hash for s in samples}), 1)
        self.assertNotIn(SECRET, samples[0].org_hash)

    def test_found_at_default_location(self):
        self.assertEqual(paths.plan_usage_files(), [self.file])

    def test_rds5_only_the_plan_file_is_opened(self):
        source = PlanUsageSource()
        ingest(self.store, [source])
        self.assertEqual(source.opened, [str(self.file)])

    def test_ingest_keeps_history_and_is_idempotent(self):
        stats = ingest(self.store, [PlanUsageSource()])
        self.assertEqual((stats.plan_samples_new, stats.broken_lines, self.count()), (3, 2, 3))
        self.assertEqual(ingest(self.store, [PlanUsageSource()]).plan_samples_new, 0)  # unchanged file
        # the app forgets old samples and adds a new one: the database keeps the old ones
        self.write([SAMPLES[2], {"org": SECRET, "t": _ms("2026-11-05T12:00:00Z"), "u": {"fh": 5, "sd": 61}}])
        stats = ingest(self.store, [PlanUsageSource()])
        self.assertEqual((stats.plan_samples_new, self.count()), (1, 4))

    def test_org_id_never_stored(self):
        ingest(self.store, [PlanUsageSource()])
        self.store.commit()
        self.store.conn.execute("PRAGMA wal_checkpoint(FULL)")
        raw = b"".join(p.read_bytes() for p in self.tmp.glob("db.sqlite*"))
        self.assertNotIn(SECRET.encode(), raw)

    def test_summary_lights_and_staleness(self):
        ingest(self.store, [PlanUsageSource()])
        now = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
        s = plan_usage_summary(self.store, now, timezone.utc, "day")
        acc = s["latest"][0]
        self.assertEqual((acc["t"], acc["age_hours"], acc["five_hour_light"], acc["seven_day_light"]),
                         ("2026-11-05T10:00:00.000Z", 2.0, "red", "yellow"))
        self.assertEqual(s["periods"], [
            {"key": "2026-11-04", "samples": 1, "max_five_hour": 40.0, "max_seven_day": 50.0},
            {"key": "2026-11-05", "samples": 2, "max_five_hour": 85.0, "max_seven_day": 60.0},
        ])
        later = plan_usage_summary(self.store, datetime(2026, 11, 5, 15, 30, tzinfo=timezone.utc), timezone.utc)
        acc = later["latest"][0]
        self.assertTrue(acc["five_hour_stale"])  # 5.5 h old: the 5-hour window has moved on
        self.assertIsNone(acc["five_hour_light"])
        self.assertEqual(acc["seven_day_light"], "yellow")
        self.assertIsNone(plan_usage_summary(Store(":memory:"), now, timezone.utc))
        # an account whose newest sample is older than seven days is not shown next to a current one
        from tokenometer.models import PlanSample
        self.store.upsert_plan_usage([PlanSample("old-account", "2026-09-01T10:00:00.000Z", 10, 20, source="cowork_audit")])
        s = plan_usage_summary(self.store, now, timezone.utc)
        self.assertEqual((s["accounts"], len(s["latest"]), s["latest"][0]["t"]), (2, 1, "2026-11-05T10:00:00.000Z"))
        s = plan_usage_summary(self.store, datetime(2026, 12, 31, tzinfo=timezone.utc), timezone.utc)
        self.assertEqual(len(s["latest"]), 1)  # nothing current: the newest one, marked stale
        self.assertTrue(s["latest"][0]["seven_day_stale"])
        self.assertEqual([plan_light(x) for x in (49.9, 50, 80, 80.1)], ["green", "yellow", "yellow", "red"])

    def test_cli_daily_shows_plan_usage(self):
        build(self.tmp)
        home = self.tmp / "home"
        home.mkdir()
        (home / "config.json").write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC"}),
                                          encoding="utf-8")
        now = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)

        def run(*args):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp)}), \
                    mock.patch.object(cli, "_now", lambda: now), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main([*args, "--home", str(home)])
            self.assertEqual(code, 0, err.getvalue())
            return out.getvalue()

        doc = json.loads(run("daily", "--json"))
        plan = doc["data"]["plan_usage"]
        self.assertEqual((plan["samples"], plan["latest"][0]["five_hour"]), (3, 85.0))
        out = run("daily", "--lang", "de", "--no-ingest")
        self.assertIn("Plan-Auslastung", out)
        self.assertIn("85 % (rot)", out)
        self.assertNotIn(SECRET, out)
        checks = {c["check"]: c for c in json.loads(run("doctor", "--json", "--no-ingest"))["data"]}
        self.assertEqual(checks["source.plan_usage"]["values"]["state"], "found")


if __name__ == "__main__":
    unittest.main()
