"""Tray (P7.2), autostart (P7.3), limit notifications (P7.4), double-click start (P7.5).

pystray is an optional extra (E-19) and not needed here: a small fake module stands in for it, so the menu,
the tooltip, the refresh and the notifications are checked without a real tray. No real autostart entry is
written either: a fake registry records what would be written (A7.2: nothing left after "off")."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

from tests.fixture_builder import build
from tokenometer import cli, paths, tray
from tokenometer.config import Config
from tokenometer.i18n import Translator


class FakePystray(types.SimpleNamespace):
    def __init__(self):
        notes = []

        class MenuItem:
            def __init__(self, text, action, enabled=True, default=False, checked=None):
                self.text, self.action, self.enabled, self.default, self.checked = text, action, enabled, default, checked

            def label(self):
                return self.text(self) if callable(self.text) else self.text

        class Menu:
            def __init__(self, *items):
                self.items = items

        class Icon:
            def __init__(self, name, image, title, menu):
                self.name, self.image, self.title, self.menu = name, image, title, menu
                self.visible, self.stopped = False, False

            def run(self, setup):
                setup(self)

            def update_menu(self):
                pass

            def notify(self, message, title):
                notes.append((title, message))

            def stop(self):
                self.stopped = True

        super().__init__(MenuItem=MenuItem, Menu=Menu, Icon=Icon, notes=notes)


class FakeReg:
    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ = "HKCU", 2, 1

    def __init__(self):
        self.values = {}

    @contextlib.contextmanager
    def CreateKey(self, root, path):  # noqa: N802 - winreg names
        yield path

    @contextlib.contextmanager
    def OpenKey(self, root, path, *_):  # noqa: N802
        yield path

    def SetValueEx(self, key, name, _r, _t, value):  # noqa: N802
        self.values[(key, name)] = value

    def QueryValueEx(self, key, name):  # noqa: N802
        if (key, name) not in self.values:
            raise FileNotFoundError(name)
        return self.values[(key, name)], 1

    def DeleteValue(self, key, name):  # noqa: N802
        if (key, name) not in self.values:
            raise FileNotFoundError(name)
        del self.values[(key, name)]


PLAN = [{"account": "A", "t": "2026-11-05T10:00:00Z", "five_hour": 85.0, "seven_day": 40.0,
         "five_hour_stale": False, "seven_day_stale": False, "resets_five_hour": "2026-11-05T12:00:00Z",
         "resets_seven_day": None}]


class TrayLogicTest(unittest.TestCase):
    def test_alerts_once_per_window_and_only_current_values(self):
        seen = set()
        limits = {"enabled": True, "five_hour_percent": 80, "seven_day_percent": 80}
        self.assertEqual(tray.due_alerts(PLAN, limits, seen), [("five_hour", 85.0, "2026-11-05T12:00:00Z")])
        self.assertEqual(tray.due_alerts(PLAN, limits, seen), [])  # the same window does not alert again
        later = [dict(PLAN[0], resets_five_hour="2026-11-05T17:00:00Z", five_hour=90.0)]
        self.assertEqual(len(tray.due_alerts(later, limits, seen)), 1)  # a new window does
        stale = [dict(PLAN[0], five_hour_stale=True, resets_five_hour="x")]
        self.assertEqual(tray.due_alerts(stale, limits, set()), [])
        self.assertEqual(tray.due_alerts(PLAN, dict(limits, enabled=False), set()), [])
        self.assertEqual(tray.due_alerts(PLAN, dict(limits, five_hour_percent=None), set()), [])

    def test_tooltip_is_short_and_marks_estimates(self):
        tr = Translator("de")
        st = tray.Status(tokens=1234567, estimated_tokens=10, cost_usd=12.5, active_seconds=5400, plan=PLAN)
        text = tray.tooltip(tr, lambda usd: f"{usd:.2f} $", st)
        self.assertTrue(text.startswith("Tokenometer – heute ≈ 1.234.567 Token"))
        self.assertIn("5 h: 85 %", text)
        self.assertLessEqual(len(text), tray.TITLE_MAX)
        long = tray.tooltip(tr, lambda usd: "x" * 200, st)
        self.assertEqual(len(long), tray.TITLE_MAX)

    def test_config_checks(self):
        from tokenometer.config import ConfigValueError, validated_set
        cfg = Config.load(Path(tempfile.gettempdir()) / "tokenometer-none" / "config.json")
        validated_set(cfg, "notify.five_hour_percent", 90)
        for key, bad in (("notify.five_hour_percent", 0), ("notify.seven_day_percent", 120),
                         ("tray.refresh_minutes", 0), ("notify.x", 1)):
            with self.subTest(key=key), self.assertRaises(ConfigValueError):
                validated_set(cfg, key, bad)


class TrayRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-tray-"))
        build(self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        (self.home / "config.json").write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC",
                                                           "language": "de"}), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()
        paths.set_data_home(self.home)
        self.args = cli.build_parser(Translator("de")).parse_args(["tray", "--home", str(self.home)])

    def tearDown(self):
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_app(self):
        return cli.App(self.args, Translator("de"), Config.load())

    def test_today_status_equals_the_cli(self):
        app = self.make_app()
        cli._run_ingest(app, quiet=True)
        day = app.store().conn.execute("SELECT MAX(ts) FROM usage").fetchone()[0]
        now = datetime.fromisoformat(day.replace("Z", "+00:00"))
        st = tray.today_status(app.analyzer(), app.store(), now)
        app.close()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["daily", "--json", "--no-ingest", "--home", str(self.home),
                      "--since", now.date().isoformat(), "--until", now.date().isoformat()])
        total = json.loads(out.getvalue())["data"]["total"]
        self.assertEqual((st.tokens, round(st.cost_usd, 6)), (total["total_tokens"], round(total["cost_usd"], 6)))

    @unittest.skipIf(importlib.util.find_spec("PIL") is None, "Pillow (extra 'tray') not installed")
    def test_run_menu_refresh_and_quit_with_a_fake_tray(self):
        fake = FakePystray()
        t = tray.Tray(self.args, self.make_app, cli.StartPages(self.args), pystray_module=fake)
        opened = []
        with mock.patch("tokenometer.tray.webbrowser.open", opened.append), \
                mock.patch.object(tray.Tray, "_loop", lambda self, minutes: None), \
                mock.patch("tokenometer.tray.today_status", return_value=tray.Status(100, 0, 1.0, 60, PLAN)):
            t.run(open_browser=True)
        icon = t.icon
        self.assertTrue(icon.visible)
        self.assertTrue(icon.title.startswith("Tokenometer – heute 100 Token"))
        self.assertEqual(opened, [t.server.url])
        labels = [i.label() for i in icon.menu.items]
        self.assertEqual(labels[0], t.info)  # info line = today's numbers
        self.assertIn("Bericht öffnen", labels)
        self.assertEqual([i for i in icon.menu.items if i.default][0].action, t.open_report)
        self.assertEqual(len(fake.notes), 1)  # 85 % >= 80 %: one notification
        self.assertIn("85 %", fake.notes[0][1])
        # the server of the tray answers like `start` (random key, 127.0.0.1)
        with urllib.request.urlopen(t.server.url + "settings", timeout=30) as resp:
            self.assertEqual(resp.status, 200)
        t.quit(icon)
        self.assertTrue(icon.stopped)

    def test_failed_export_notifies_and_opens_nothing(self):
        # session 11: the return code was ignored; Explorer opened, an exception escaped into pystray
        t = tray.Tray(self.args, self.make_app, cli.StartPages(self.args), pystray_module=FakePystray())
        notes = []
        t.icon = types.SimpleNamespace(notify=lambda text, title: notes.append(text))
        for behaviour in ({"return_value": 2}, {"side_effect": PermissionError(13, "in use")}):
            with mock.patch("tokenometer.cli.main", **behaviour),                     mock.patch.object(tray.os, "startfile", create=True) as start:
                t.export_xlsx()
            start.assert_not_called()
        self.assertEqual(len(notes), 2)
        self.assertIn("Excel", notes[0])

    def test_export_folder_opens_on_every_platform(self):
        # S9 gap, fixed S16: only Windows (os.startfile) opened the folder after "Export as Excel"
        folder = Path(self.home)
        for platform, opener in (("darwin", "open"), ("linux", "xdg-open")):
            # an `os` without startfile, like on macOS/Linux
            with mock.patch.object(tray, "os", types.SimpleNamespace()), \
                    mock.patch.object(tray, "subprocess") as sp, mock.patch.object(tray.sys, "platform", platform):
                self.assertTrue(tray.open_folder(folder))
            self.assertEqual(sp.Popen.call_args.args[0], [opener, str(folder)])
        with mock.patch.object(tray, "os", types.SimpleNamespace()), mock.patch.object(tray.sys, "platform", "linux"), \
                mock.patch.object(tray.subprocess, "Popen", side_effect=FileNotFoundError("xdg-open")):
            self.assertFalse(tray.open_folder(folder))  # headless Linux without a file manager
        with mock.patch.object(tray.os, "startfile", create=True) as start:
            self.assertTrue(tray.open_folder(folder))
        start.assert_called_once_with(folder)
        with mock.patch.object(tray.os, "startfile", create=True, side_effect=OSError("no explorer")):
            self.assertFalse(tray.open_folder(folder))  # a missing file manager never breaks the export

    def test_missing_extra_is_a_clear_usage_error(self):
        err = io.StringIO()
        with mock.patch("tokenometer.tray.available", return_value=False), contextlib.redirect_stderr(err):
            code = cli.main(["tray", "--home", str(self.home)])
        self.assertEqual(code, 2)
        self.assertIn("tokenometer[tray]", err.getvalue())

    def test_double_click_start_falls_back_to_the_report(self):
        with mock.patch("tokenometer.tray.available", return_value=False), \
                mock.patch("tokenometer.cli.main", return_value=0) as m:
            self.assertEqual(cli.gui_main(), 0)
        m.assert_called_once_with(["report", "--open"])
        with mock.patch("tokenometer.tray.available", return_value=True), \
                mock.patch("tokenometer.cli.main", return_value=0) as m:
            cli.gui_main()
        m.assert_called_once_with(["tray", "--open"])

    @unittest.skipUnless(sys.platform == "win32", "Windows registry")
    def test_autostart_on_off_leaves_nothing(self):  # P7.3, A7.2
        from tokenometer.platform import windows
        reg = FakeReg()
        command = windows.autostart_on(self.home, paths.package_dir().parent, reg=reg)
        launcher = self.home / windows.TRAY_LAUNCHER
        self.assertTrue(launcher.is_file())
        self.assertIn(str(launcher), command)
        self.assertTrue(windows.autostart_status(reg=reg))
        self.assertIn("'tray'", launcher.read_text(encoding="utf-8"))
        windows.autostart_off(self.home, reg=reg)
        self.assertFalse(windows.autostart_status(reg=reg))
        self.assertFalse(launcher.exists())
        self.assertEqual(reg.values, {})
        windows.autostart_off(self.home, reg=reg)  # twice is fine


if __name__ == "__main__":
    unittest.main()
