"""Check the pages of `tokenometer start` in the installed Edge/Chrome (P4.6, A4.4 for the settings page).

    python scripts/start_check.py --home <data folder> [--shots <folder>] [--work <folder>] [--no-ingest]

Starts the local server in this process (127.0.0.1, random key, no browser window), then runs the
self-tests of the report and of the settings page at 1280, 1920, 3440 and 640 px, light and dark: divider
by mouse/touch/pen, keys, double click, remembered width, minimum widths, no horizontal scrolling, and on
the settings page that a wrong value is refused with a translated message (nothing is saved). Served
pages may not be framed, so the narrow check runs at 640 px (one column) instead of 390 px.
Prints one JSON summary; exit code 1 if a check failed or no browser was found.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
from pathlib import Path

from tokenometer import paths
from tokenometer.cli import StartPages, build_parser
from tokenometer.i18n import Translator
from tokenometer.output import headless, server

SIZES = ((1280, 900), (1920, 1080), (3440, 1440), (640, 900))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--home", required=True, help="data folder (TOKENOMETER_HOME) the server uses")
    ap.add_argument("--shots", type=Path, help="folder for screenshots (none if missing)")
    ap.add_argument("--work", type=Path, help="folder for browser profiles (default: TEMP)")
    ap.add_argument("--no-ingest", action="store_true", help="do not read new log lines first")
    a = ap.parse_args()
    browser = headless.find_browser()
    if browser is None:
        print(json.dumps({"ok": False, "error": "no Edge/Chrome found (TOKENOMETER_BROWSER)"}))
        return 1
    work = a.work or Path(tempfile.gettempdir())
    work.mkdir(parents=True, exist_ok=True)
    paths.set_data_home(a.home)
    argv = ["start", "--home", a.home, "--no-browser"] + (["--no-ingest"] if a.no_ingest else [])
    args = build_parser(Translator("en")).parse_args(argv)
    httpd = server.LocalServer(StartPages(args), 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    results, ok = [], True
    try:
        for page, url in (("report", httpd.url), ("settings", httpd.url + "settings")):
            for width, height in SIZES:
                for theme in ("light", "dark"):
                    r = headless.selftest(browser, url, work, width, height, theme)
                    row = {"page": page, "width": width, "viewport": r.get("viewport"), "theme": theme,
                           "ok": r.get("ok"), "load_ms": r.get("load_ms"), "horizontal_scroll": r.get("horizontal_scroll"),
                           "sticking_out": r.get("sticking_out"), "divider_visible": r.get("divider_visible"),
                           "divider": r.get("divider"), "refused": r.get("refused"), "error_text": r.get("error_text"),
                           "fields": r.get("fields"), "projects": r.get("projects"), "errors": r.get("errors")}
                    if a.shots:
                        shot = a.shots / f"{page}_{width}_{theme}.png"
                        row["shot"] = str(shot) if headless.screenshot(browser, url, shot, work, width, int(height * 1.6),
                                                                       theme) else None
                    ok = ok and bool(r.get("ok"))
                    results.append(row)
    finally:
        httpd.shutdown()
        httpd.server_close()
    print(json.dumps({"ok": ok, "browser": browser.name, "results": results}, indent=1, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
