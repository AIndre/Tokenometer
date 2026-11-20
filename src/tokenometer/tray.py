"""Tray icon (Pflichtenheft P7.2, E-19), limit notifications (P7.4) and the double-click start (P7.5).

The tray is optional: it needs the extra `pip install tokenometer[tray]` (pystray + Pillow, E-19). Without
it, the double-click start opens the static report instead. The core stays standard library only.

What the tray does:
- runs the local server of `start` in a background thread (127.0.0.1, random key, R-DS-4);
- click on the icon = report in the browser; menu: today's numbers (info line), report, settings,
  export (XLSX into the export folder), autostart on/off (Windows, P7.3), quit;
- tooltip ("hover") = today's tokens, API value and the plan utilization;
- every `tray.refresh_minutes`: ingest, new numbers, and a notification when the measured plan
  utilization crosses `notify.five_hour_percent` / `notify.seven_day_percent` (once per window).

Everything that decides something lives in plain functions (`today_status`, `tooltip`, `due_alerts`) so it is
tested without a tray library; `Tray` only wires them to pystray.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import threading
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

TITLE_MAX = 127  # Windows limits the tooltip of a notification icon to 127 characters


def available() -> bool:
    return importlib.util.find_spec("pystray") is not None and importlib.util.find_spec("PIL") is not None


@dataclass
class Status:
    tokens: int = 0
    estimated_tokens: int = 0
    cost_usd: float = 0.0
    active_seconds: float = 0.0
    plan: list[dict[str, Any]] = field(default_factory=list)  # plan_usage_summary()["latest"]


def today_status(analyzer, store, now: datetime) -> Status:
    from tokenometer.analysis.plan import plan_usage_summary
    from tokenometer.analysis.query import Filters

    today = now.astimezone(analyzer.tz).date()
    total = analyzer.summarize("day", Filters(since=today, until=today))["total"]
    plan = plan_usage_summary(store, now, analyzer.tz) or {}
    return Status(total["total_tokens"], total.get("estimated_tokens", 0), total["cost_usd"],
                  total["active_seconds"] or 0.0, plan.get("latest") or [])


def tooltip(tr, money: Callable[[float], str], st: Status) -> str:
    t, n = tr.t, tr.number
    parts = [t("tray.tip.today", tokens=("≈ " if st.estimated_tokens else "") + n(st.tokens), cost=money(st.cost_usd),
               time=tr.duration(st.active_seconds))]
    for acc in st.plan[:1]:
        if acc.get("five_hour") is not None and not acc.get("five_hour_stale"):
            parts.append(t("tray.tip.five", value=n(acc["five_hour"], 0)))
        if acc.get("seven_day") is not None and not acc.get("seven_day_stale"):
            parts.append(t("tray.tip.week", value=n(acc["seven_day"], 0)))
    text = "Tokenometer – " + " · ".join(parts)
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX - 1] + "…"


def due_alerts(plan: list[dict[str, Any]], thresholds: dict[str, Any], seen: set[str]) -> list[tuple[str, float, str | None]]:
    """(window, percent, reset time) for every current measurement at or above its threshold that was not
    reported yet; `seen` remembers (account, window, reset) so each window alerts once (P7.4)."""
    if not thresholds.get("enabled", True):
        return []
    out = []
    for acc in plan:
        for window, key in (("five_hour", "five_hour_percent"), ("seven_day", "seven_day_percent")):
            value, limit = acc.get(window), thresholds.get(key)
            if value is None or limit is None or acc.get(f"{window}_stale"):
                continue
            if value >= float(limit):
                mark = f"{acc.get('account')}|{window}|{acc.get(f'resets_{window}') or acc.get('t')}"
                if mark not in seen:
                    seen.add(mark)
                    out.append((window, value, acc.get(f"resets_{window}")))
    return out


def open_folder(folder: Path) -> bool:
    """Show a folder in the system's file manager (Explorer, Finder, the desktop's default); False if that
    failed. Until S16 only Windows opened the export folder after "Export as Excel" (gap noted in S9)."""
    try:
        if hasattr(os, "startfile"):
            os.startfile(folder)  # noqa: S606 - opens the folder in Explorer
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(folder)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:  # no file manager (headless Linux) or folder gone: the export itself worked
        return False
    return True


def icon_image(color: tuple[int, int, int] = (217, 119, 87)):
    """A plain round icon drawn with Pillow (no image files in the package)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=color + (255,))
    d.rectangle((18, 18, 46, 25), fill=(255, 255, 255, 255))  # a "T"
    d.rectangle((28, 18, 36, 48), fill=(255, 255, 255, 255))
    return img


class Tray:
    """Wires the functions above to pystray. `make_app()` returns a fresh cli.App per refresh."""

    def __init__(self, args: argparse.Namespace, make_app: Callable[[], Any], pages, pystray_module=None):
        if pystray_module is None:
            import pystray as pystray_module  # checked by available()
        self.pystray = pystray_module
        self.args = args
        self.make_app = make_app
        self.pages = pages
        self.server = None
        self.icon = None
        self.info = ""
        self.seen: set[str] = set()
        self.stop = threading.Event()

    # -- actions ---------------------------------------------------------------------------------
    def url(self, page: str = "") -> str:
        return self.server.url + page if self.server else ""

    def open_report(self, *_):
        webbrowser.open(self.url())

    def open_settings(self, *_):
        webbrowser.open(self.url("settings"))

    def export_xlsx(self, *_):
        from tokenometer import cli, paths

        target = paths.export_dir() / cli.export_name("xlsx")
        try:
            code = cli.main(["export", "--format", "xlsx", "--out", str(target), "--no-ingest",
                             "--home", str(paths.data_home())])
        except Exception:  # an exception must not escape into the pystray callback
            code = 1
        if code != 0 or not target.is_file():  # e.g. the file of the same minute is open in Excel
            if self.icon is not None:
                self.icon.notify(self._tr().t("tray.export_failed", path=str(target)), "Tokenometer")
            return
        open_folder(target.parent)

    def _tr(self):
        from tokenometer.i18n import Translator

        try:
            app = self.make_app()
        except Exception:
            return Translator("en")
        try:
            return app.tr
        finally:
            app.close()

    def toggle_autostart(self, *_):
        from tokenometer import paths
        from tokenometer.platform import windows

        if windows.autostart_status():
            windows.autostart_off(paths.data_home())
        else:
            windows.autostart_on(paths.data_home(), paths.package_dir().parent)

    def autostart_checked(self, *_):
        try:
            from tokenometer.platform import windows
            return windows.autostart_status()
        except (ImportError, OSError):
            return False

    def quit(self, icon, *_):
        self.stop.set()
        if self.server:
            self.server.shutdown()
            self.server.server_close()  # release the port and the listening socket
        icon.stop()

    # -- refresh ---------------------------------------------------------------------------------
    def refresh(self) -> None:
        from tokenometer.cli import _run_ingest

        app = self.make_app()
        try:
            _run_ingest(app, quiet=True)
            st = today_status(app.analyzer(), app.store(), datetime.now(timezone.utc))
            text = tooltip(app.tr, app.money, st)
            alerts = due_alerts(st.plan, app.config.get("notify"), self.seen)
            tr = app.tr
        finally:
            app.close()
        self.info = text.split(" – ", 1)[-1]
        if self.icon is not None:
            self.icon.title = text
            self.icon.update_menu()
            for window, value, reset in alerts:
                when = tr.t("tray.alert.reset", when=app.local(reset)) if reset else ""
                self.icon.notify(tr.t(f"tray.alert.{window}", value=tr.number(value, 0)) + when, "Tokenometer")

    def _loop(self, minutes: float) -> None:
        while not self.stop.wait(max(1.0, minutes) * 60):
            try:
                self.refresh()
            except Exception:  # noqa: BLE001 - the tray must keep running; the next round tries again
                pass

    def menu(self, tr):
        p = self.pystray
        items = [
            p.MenuItem(lambda _item: self.info or tr.t("tray.menu.loading"), None, enabled=False),
            p.MenuItem(tr.t("tray.menu.report"), self.open_report, default=True),
            p.MenuItem(tr.t("tray.menu.settings"), self.open_settings),
            p.MenuItem(tr.t("tray.menu.export"), self.export_xlsx),
        ]
        if os.name == "nt":
            items.append(p.MenuItem(tr.t("tray.menu.autostart"), self.toggle_autostart, checked=self.autostart_checked))
        items.append(p.MenuItem(tr.t("tray.menu.quit"), self.quit))
        return p.Menu(*items)

    def run(self, open_browser: bool = False) -> None:
        from tokenometer.output import server

        self.server = server.LocalServer(self.pages, 0)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.3}, daemon=True).start()
        app = self.make_app()
        tr, minutes = app.tr, float(app.config.get("tray").get("refresh_minutes") or 5)
        app.close()
        self.icon = self.pystray.Icon("tokenometer", icon_image(), "Tokenometer", self.menu(tr))

        def setup(icon):
            icon.visible = True
            try:
                self.refresh()
            except Exception:  # noqa: BLE001
                pass
            if open_browser:
                self.open_report()
            threading.Thread(target=self._loop, args=(minutes,), daemon=True).start()

        self.icon.run(setup=setup)
