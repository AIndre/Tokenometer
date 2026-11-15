"""Check a written report in the installed Edge/Chrome (Pflichtenheft A4.1, A4.3, A4.4).

    python scripts/report_check.py <report.html> --shots <folder> [--work <folder>]

For 1280, 1920, 3440 and 390 px, light and dark: the report's self-test (divider by mouse/touch/pen,
keys, double click, remembered width, minimum widths; load and filter times; no horizontal scrolling)
and a screenshot. Prints one JSON summary; exit code 1 if a check failed or no browser was found.
Set TEMP/TMP (or --work) to a folder of your choice - the browser profile goes there.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from tokenometer.output import headless

SIZES = ((1280, 900), (1920, 1080), (3440, 1440), (390, 844))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("report", type=Path)
    ap.add_argument("--shots", type=Path, help="folder for screenshots (none if missing)")
    ap.add_argument("--work", type=Path, help="folder for browser profiles (default: TEMP)")
    ap.add_argument("--shot-height", type=int, default=0, help="screenshot height (default: 2.2 x window height)")
    a = ap.parse_args()
    browser = headless.find_browser()
    if browser is None:
        print(json.dumps({"ok": False, "error": "no Edge/Chrome found (TOKENOMETER_BROWSER)"}))
        return 1
    work = a.work or Path(tempfile.gettempdir())
    work.mkdir(parents=True, exist_ok=True)
    results, ok = [], True
    for width, height in SIZES:
        for theme in ("light", "dark"):
            r = headless.selftest(browser, a.report, work, width, height, theme)
            row = {"width": width, "viewport": r.get("viewport"), "theme": theme, "ok": r.get("ok"),
                   "load_ms": r.get("load_ms"), "sticking_out": r.get("sticking_out"),
                   "first_render_ms": r.get("first_render_ms"), "max_filter_ms": r.get("max_filter_ms"),
                   "horizontal_scroll": r.get("horizontal_scroll"), "divider_visible": r.get("divider_visible"),
                   "divider": r.get("divider"), "share": [r.get("share_card"), r.get("share_review"), r.get("share_fits")],
                   "errors": r.get("errors")}
            if a.shots:
                shot = a.shots / f"bericht_{width}_{theme}.png"
                row["shot"] = str(shot) if headless.screenshot(browser, a.report, shot, work, width,
                                                               a.shot_height or int(height * 2.2), theme) else None
                if width in (1280, 390):  # the share dialog opened (P5.4/P5.5)
                    for kind in ("card", "review"):
                        shot = a.shots / f"teilen_{kind}_{width}_{theme}.png"
                        headless.screenshot(browser, a.report, shot, work, width, height, theme, share=kind)
            ok = ok and bool(r.get("ok"))
            results.append(row)
    print(json.dumps({"ok": ok, "browser": browser.name, "results": results}, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
