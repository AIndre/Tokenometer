"""Backups of the database (Pflichtenheft P7.1, A7.1): backup API copy, retention, restore, scheduling."""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests.fixture_builder import build
from tokenometer import paths
from tokenometer.cli import main
from tokenometer.store import backup
from tokenometer.store.db import SCHEMA_VERSION, Store

T0 = datetime(2026, 11, 6, 3, 0, tzinfo=timezone.utc)


def usage_count(db: Path) -> int:
    con = sqlite3.connect(str(db))
    try:
        return con.execute("SELECT COUNT(*) FROM usage").fetchone()[0]
    finally:
        con.close()


class BackupCoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-backup-"))
        self.db = self.tmp / "home" / "tokenometer.sqlite"
        self.cfg = self.tmp / "home" / "config.json"
        store = Store(self.db)
        store.conn.execute("INSERT INTO usage (uid, source, category, session_key, ts, model, output) "
                           "VALUES ('u1', 'claude_code', 'code', 's', '2026-11-05T10:00:00.000Z', 'm', 5)")
        store.commit()
        self.store = store  # stays open: the backup must work while the database is in use (WAL)
        self.cfg.write_text('{"currency": "EUR"}', encoding="utf-8")
        self.target = self.tmp / "ziel mit leerzeichen #1"

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_integrity_check_does_not_resolve_mapped_drives(self):
        # Task 20: resolve() maps Z: to \\nas\share, and sqlite3 rejects that URI ("invalid uri authority")
        res = backup.make_backup(self.db, self.cfg, self.target, keep=3, now=T0)
        with mock.patch.object(Path, "resolve", side_effect=AssertionError("resolve() must not be used")):
            self.assertTrue(backup.integrity_ok(Path(res.path)))

    def test_uri_for_unc_paths_has_no_authority(self):
        # session 11: Path.as_uri() made "server" the URI authority; sqlite3 refused, every UNC backup failed
        if os.name == "nt":
            self.assertEqual(backup._ro_uri(Path(r"\\server\share\a b#1.sqlite")),
                             "file:////server/share/a%20b%231.sqlite?mode=ro")
            self.assertEqual(backup._ro_uri(Path(r"Z:\backups\x.sqlite")), "file:///Z:/backups/x.sqlite?mode=ro")

    @unittest.skipUnless(os.name == "nt", "administrative share \\\\localhost\\X$")
    def test_backup_to_a_unc_target(self):
        drive = os.path.splitdrive(str(self.tmp))[0]  # e.g. "D:"
        unc = Path("\\\\localhost\\" + drive[0] + "$" + str(self.tmp)[len(drive):]) / "unc ziel"
        # write nothing through the share unless it provably points at our own temp folder: a marker created
        # locally must be visible under the UNC name first (one-time task 15.11.2026, folder D:\localhost)
        local = self.tmp / "unc ziel"
        local.mkdir()
        (local / "marker.txt").write_text("unc-check", encoding="utf-8")
        try:
            reachable = (unc / "marker.txt").read_text(encoding="utf-8") == "unc-check"
        except OSError:
            reachable = False
        if not reachable:
            self.skipTest("administrative share not reachable or not our temp folder")
        res = backup.make_backup(self.db, self.cfg, unc, keep=3, now=T0)
        # the share is only another name for our own temp folder: the copy must land there and nowhere else
        # (15.11.2026: a shell had turned a typed \\localhost\D$ into a stray folder D:\localhost)
        self.assertTrue((self.tmp / "unc ziel" / Path(res.path).name).is_file())
        self.assertTrue(backup.integrity_ok(Path(res.path)))
        self.assertEqual(backup.restore(Path(res.path), self.tmp / "restored.sqlite", T0), "")

    def test_restore_errors_become_backup_errors(self):
        res = backup.make_backup(self.db, self.cfg, self.target, keep=3, now=T0)
        with mock.patch.object(backup, "_copy_db", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(backup.BackupError) as ctx:
                backup.restore(Path(res.path), self.db, T0)
        self.assertEqual(ctx.exception.args[0], "backup.error.restore")

    def test_failed_target_open_leaves_no_handle_on_the_database(self):
        real = sqlite3.connect
        opened = []

        def connect(path, *a, **kw):
            if str(path).endswith(".part"):
                raise sqlite3.OperationalError("unable to open database file")
            con = real(path, *a, **kw)
            opened.append(con)
            return con

        with mock.patch.object(backup.sqlite3, "connect", connect):
            with self.assertRaises(backup.BackupError):
                backup.make_backup(self.db, self.cfg, self.target, keep=3, now=T0)
        for con in opened:  # closed connections refuse work
            with self.assertRaises(sqlite3.ProgrammingError):
                con.execute("SELECT 1")

    def test_backup_is_a_checked_copy_with_config(self):
        res = backup.make_backup(self.db, self.cfg, self.target, keep=3, now=T0)
        self.assertEqual(Path(res.path).name, "tokenometer-20261106T030000Z.sqlite")
        self.assertTrue(backup.integrity_ok(Path(res.path)))
        self.assertEqual(usage_count(Path(res.path)), 1)
        self.assertEqual(json.loads((self.target / "tokenometer-20261106T030000Z.config.json").read_text())["currency"], "EUR")
        self.assertEqual(list(self.target.glob("*.part")), [])

    def test_retention_deletes_only_our_oldest_files(self):
        self.target.mkdir()
        (self.target / "fremd.sqlite").write_text("x", encoding="utf-8")
        (self.target / "tokenometer-notes.txt").write_text("x", encoding="utf-8")
        for h in range(4):
            res = backup.make_backup(self.db, self.cfg, self.target, keep=2, now=T0 + timedelta(hours=h))
        self.assertEqual([Path(b.path).name for b in backup.list_backups(self.target)],
                         ["tokenometer-20261106T050000Z.sqlite", "tokenometer-20261106T060000Z.sqlite"])
        self.assertEqual(res.kept, 2)
        self.assertTrue((self.target / "fremd.sqlite").exists())
        self.assertTrue((self.target / "tokenometer-notes.txt").exists())
        self.assertFalse((self.target / "tokenometer-20261106T030000Z.config.json").exists())

    def test_due(self):
        self.assertTrue(backup.is_due(self.target, 24, T0))
        backup.make_backup(self.db, None, self.target, keep=5, now=T0)
        self.assertFalse(backup.is_due(self.target, 24, T0 + timedelta(hours=23)))
        self.assertTrue(backup.is_due(self.target, 24, T0 + timedelta(hours=23, minutes=55)))  # 10 minutes slack

    def test_restore_brings_back_the_old_state_and_keeps_the_current_one(self):  # A7.1
        res = backup.make_backup(self.db, None, self.target, keep=5, now=T0)
        self.store.conn.execute("INSERT INTO usage (uid, source, category, session_key, ts, model) "
                                "VALUES ('u2', 'claude_code', 'code', 's', '2026-11-06T10:00:00.000Z', 'm')")
        self.store.commit()
        self.store.close()
        saved = backup.restore(Path(res.path), self.db, T0 + timedelta(days=1))
        self.assertEqual(usage_count(self.db), 1)
        self.assertEqual(usage_count(Path(saved)), 2)
        self.store = Store(self.db)  # the restored file opens normally
        self.assertEqual(self.store.schema_version(), SCHEMA_VERSION)

    def test_restore_refuses_a_file_that_is_no_database(self):
        bad = self.tmp / "kaputt.sqlite"
        bad.write_bytes(b"not a database at all" * 100)
        with self.assertRaises(backup.BackupError):
            backup.restore(bad, self.db, T0)
        self.assertEqual(usage_count(self.db), 1)


class BackupCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-backupcli-"))
        build(self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.target = self.tmp / "sicherung"
        (self.home / "config.json").write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC",
                                                           "language": "de"}), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()
        self.assertEqual(self.run_cli("ingest")[0], 0)

    def tearDown(self):
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--home", str(self.home)])
        return code, out.getvalue(), err.getvalue()

    def test_backup_list_restore(self):
        code, _, err = self.run_cli("backup")
        self.assertEqual(code, 2)
        self.assertIn("Kein Sicherungsziel", err)
        code, out, err = self.run_cli("backup", "--target", str(self.target), "--json")
        self.assertEqual(code, 0, err)
        made = json.loads(out)["data"]["path"]
        self.assertTrue(Path(made).is_file())
        doc = json.loads(self.run_cli("backup", "--target", str(self.target), "--list", "--json")[1])["data"]
        self.assertEqual([b["path"] for b in doc["backups"]], [made])
        before = json.loads(self.run_cli("daily", "--json", "--no-ingest")[1])["data"]["total"]["records"]
        code, out, err = self.run_cli("backup", "--restore", made)
        self.assertEqual(code, 0, err)
        self.assertIn("Wiederhergestellt", out)
        after = json.loads(self.run_cli("daily", "--json", "--no-ingest")[1])["data"]["total"]["records"]
        self.assertEqual(before, after)
        log = (self.home / "backup-log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertTrue(json.loads(log[-1])["ok"])

    def test_if_due_respects_switch_and_interval(self):
        self.assertIn("ausgeschaltet", self.run_cli("backup", "--if-due", "--target", str(self.target))[1])
        self.assertEqual(self.run_cli("config", "set", "backup", json.dumps(
            {"enabled": True, "target": str(self.target), "interval_hours": 24, "keep": 3}))[0], 0)
        self.assertIn("Gesichert", self.run_cli("backup", "--if-due")[1])
        self.assertIn("nicht fällig", self.run_cli("backup", "--if-due")[1])
        self.assertEqual(len(backup.list_backups(self.target)), 1)

    def test_config_is_checked(self):
        for bad in ('{"keep": 0}', '{"interval_hours": -1}', '{"enabled": "ja"}', '{"ziel": "x"}'):
            with self.subTest(value=bad):
                self.assertEqual(self.run_cli("config", "set", "backup", bad)[0], 2)

    def test_doctor_reports_the_backup(self):
        checks = {c["check"]: c for c in json.loads(self.run_cli("doctor", "--json", "--no-ingest")[1])["data"]}
        self.assertEqual(checks["backup"]["values"]["state"], "off")
        self.run_cli("config", "set", "backup", json.dumps({"enabled": True, "target": str(self.target)}))
        self.run_cli("backup")
        checks = {c["check"]: c for c in json.loads(self.run_cli("doctor", "--json", "--no-ingest")[1])["data"]}
        self.assertEqual((checks["backup"]["status"], checks["backup"]["values"]["count"]), ("ok", 1))
        self.assertEqual(checks["chat_export"]["status"], "not_measurable")

    @unittest.skipUnless(sys.platform == "win32", "Windows Task Scheduler")
    def test_schedule_on_off_with_a_fake_scheduler(self):  # A7.1/A7.2: no real task is created in tests
        from tokenometer.platform import windows
        calls = []

        def fake(args):
            calls.append(args)
            exists = any(a[1] == "/Create" for a in calls) and not any(a[1] == "/Delete" for a in calls)
            code = 0 if args[1] != "/Query" or exists else 1
            return subprocess.CompletedProcess(args, code, "OK", "")

        with mock.patch.object(windows, "_run", fake):
            code, out, err = self.run_cli("backup", "--schedule", "on", "--target", str(self.target))
            self.assertEqual(code, 0, err)
            create = calls[0]
            self.assertEqual(create[:5], ["schtasks", "/Create", "/F", "/TN", windows.TASK_NAME])
            self.assertIn("HOURLY", create)
            launcher = self.home / windows.LAUNCHER
            self.assertIn(str(launcher), create[-1])
            self.assertIn("pythonw", create[-1].lower())
            cfg = json.loads((self.home / "config.json").read_text(encoding="utf-8"))["backup"]
            self.assertEqual((cfg["enabled"], cfg["target"]), (True, str(self.target)))
            self.assertIn("eingeschaltet", self.run_cli("backup", "--schedule", "status")[1])
            # the task's command works: run the launcher like the scheduler would (with python.exe)
            res = subprocess.run([sys.executable, str(launcher)], capture_output=True, text=True, timeout=120,
                                 env={**os.environ, "PYTHONPATH": ""})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(len(backup.list_backups(self.target)), 1)
            code, _, err = self.run_cli("backup", "--schedule", "off")
            self.assertEqual(code, 0, err)
            self.assertFalse(launcher.exists())  # nothing left behind
            self.assertEqual(calls[-1][:2] if calls[-1][1] != "/Query" else calls[-2][:2], ["schtasks", "/Delete"])
            cfg = json.loads((self.home / "config.json").read_text(encoding="utf-8"))["backup"]
            self.assertFalse(cfg["enabled"])

    @unittest.skipUnless(sys.platform == "win32", "Windows Task Scheduler")
    def test_schedule_status_spots_a_left_over_task(self):
        # 14.11.2026 on a real Windows PC: the task still started a launcher in a deleted test folder (result 2 every
        # hour) while `--schedule status` said "on". The status now reads the task's XML and says so.
        from tokenometer.platform import windows
        ours = self.home / windows.LAUNCHER
        other_home = self.tmp / "other"
        other_home.mkdir()
        (other_home / windows.LAUNCHER).write_text("# other data folder\n", encoding="utf-8")
        cases = [(str(self.tmp / "deleted" / windows.LAUNCHER), "missing", "fehlt"),
                 (str(other_home / windows.LAUNCHER), "other_home", "anderen Datenordner"),
                 (str(ours), None, None)]
        ours.write_text("# ours\n", encoding="utf-8")
        for launcher, problem, text in cases:
            xml = ('<?xml version="1.0" encoding="UTF-16"?><Task><Actions Context="Author"><Exec>'
                   '<Command>"C:\\Python\\pythonw.exe"</Command>'
                   f'<Arguments>"{launcher}"</Arguments></Exec></Actions></Task>')

            def fake(args, xml=xml):
                return subprocess.CompletedProcess(args, 0, xml if "/XML" in args else "OK", "")

            with self.subTest(problem=problem), mock.patch.object(windows, "_run", fake):
                code, out, err = self.run_cli("backup", "--schedule", "status")
                self.assertEqual(code, 0, err)
                self.assertIn("eingeschaltet", out)
                if text:
                    self.assertIn(text, out)
                    self.assertIn(launcher, out)
                else:
                    self.assertEqual(out.count("\n"), 1, out)
                data = json.loads(self.run_cli("backup", "--schedule", "status", "--json")[1])["data"]
                self.assertEqual((data["launcher"], data["launcher_problem"]), (launcher, problem))

    @unittest.skipUnless(sys.platform == "win32", "OEM code page")
    def test_scheduler_output_in_oem_code_page_does_not_crash(self):
        # schtasks on German Windows writes "ü" as 0x81 (OEM); read as cp1252 this killed the reader thread
        from tokenometer.platform import windows
        script = "import sys; sys.stdout.buffer.write(b'Letztes Ergebnis: \\x81\\x84\\x8d ok')"
        with mock.patch.dict(os.environ, {"TOKENOMETER_BLOCK_SYSTEM_CHANGES": ""}):
            res = windows._run([sys.executable, "-c", script])  # harmless stand-in for schtasks
        self.assertEqual(res.returncode, 0)
        self.assertTrue(res.stdout.startswith("Letztes Ergebnis: "), res.stdout)
        self.assertTrue(res.stdout.endswith(" ok"))

    def test_launcher_is_read_from_the_task_xml(self):
        from tokenometer.platform import windows

        def fake(xml, code=0):
            return lambda args: subprocess.CompletedProcess(args, code, xml, "")

        self.assertEqual(windows.schedule_launcher(fake('<Arguments>"D:\\a b\\x.pyw"</Arguments>')), "D:\\a b\\x.pyw")
        self.assertEqual(windows.schedule_launcher(fake("<Arguments>D:\\ab\\x.pyw --flag</Arguments>")), "D:\\ab\\x.pyw")
        self.assertEqual(windows.schedule_launcher(fake("<Arguments>&quot;D:\\a&amp;b.pyw&quot;</Arguments>")),
                         "D:\\a&b.pyw")
        self.assertIsNone(windows.schedule_launcher(fake("<Task/>")))
        self.assertIsNone(windows.schedule_launcher(fake("", code=1)))
        self.assertIsNone(windows.launcher_problem(None, self.home))


if __name__ == "__main__":
    unittest.main()
