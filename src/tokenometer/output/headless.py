"""Headless Edge/Chrome for the report: self-test and screenshots (A4.1, A4.3, A4.4; later PDF/PNG, E-09).

No extra package: the installed browser is started with --headless and either dumps the DOM (the
report's self-test writes its result into <pre id="selftest">) or writes a screenshot. Every run gets
its own fresh profile folder inside `workdir`, so remembered widths or themes never leak between runs.

Windows keeps a headless window at least about 500 px wide (measured 05.11.2026: --window-size=390 gives
a 504 px viewport). Narrower widths are therefore shown in an <iframe> of exactly that width; the
wrapper page copies the self-test result out of the frame.
"""

from __future__ import annotations

import base64
import html as htmllib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from tokenometer import paths

_SELFTEST = re.compile(r'<pre id="selftest"[^>]*>(.*?)</pre>', re.S)
_SHAREPNG = re.compile(r'<pre id="sharepng"[^>]*>(.*?)</pre>', re.S)
_PNG_PREFIX = "data:image/png;base64,"
MIN_WINDOW = 640  # below this the report runs in a frame of the requested width
_FRAME = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;background:#808080}}iframe{{border:0;display:block}}</style></head><body>
<iframe id="f" src="{src}" width="{width}" height="{height}"></iframe><pre id="selftest"></pre>
<script>
const f = document.getElementById('f'), out = document.getElementById('selftest');
function poll() {{
  try {{
    const p = f.contentDocument && f.contentDocument.getElementById('selftest');
    if (p && p.textContent) {{ out.textContent = p.textContent; return; }}
  }} catch (e) {{ out.textContent = JSON.stringify({{ok: false, errors: ['frame: ' + e]}}); return; }}
  setTimeout(poll, 100);
}}
poll();
</script></body></html>"""


def find_browser() -> Path | None:
    found = paths.browser_candidates()
    return found[0] if found else None


def page_url(report: Path | str, **hash_values: str) -> str:
    """file:// URL of a written report, or a http:// address of `tokenometer start` as given."""
    url = report if isinstance(report, str) else report.resolve().as_uri()
    if hash_values:
        url += "#" + "&".join(f"{k}={v}" for k, v in hash_values.items())
    return url


def _target(report: Path | str, workdir: Path, width: int, height: int, hash_values: dict[str, str]) -> tuple[str, int, list[str]]:
    """URL to open, window width and extra flags; a frame page for narrow widths."""
    url = page_url(report, **hash_values)
    if isinstance(report, str):
        # pages of `tokenometer start` may not be framed (CSP frame-ancestors 'none'): narrow widths run
        # at the smallest window instead (still below the 900 px breakpoint, so the one-column layout)
        return url, max(width, MIN_WINDOW), []
    if width >= MIN_WINDOW:
        return url, width, []
    handle, name = tempfile.mkstemp(prefix=f"frame-{width}-", suffix=".html", dir=workdir)
    os.close(handle)
    frame = Path(name)
    frame.write_text(_FRAME.format(src=htmllib.escape(url), width=width, height=height), encoding="utf-8")
    return frame.as_uri(), MIN_WINDOW, ["--allow-file-access-from-files"]


def _run(browser: Path, url: str, extra: list[str], workdir: Path, width: int, height: int,
         timeout: int) -> subprocess.CompletedProcess:
    profile = Path(tempfile.mkdtemp(prefix="profile-", dir=workdir))
    try:
        args = [str(browser), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                "--disable-extensions", "--disable-sync", "--hide-scrollbars", "--mute-audio",
                f"--user-data-dir={profile}", f"--window-size={width},{height}", *extra, url]
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def _cleanup(url: str, workdir: Path) -> None:
    for frame in workdir.glob("frame-*.html"):
        if frame.as_uri() == url:
            try:
                frame.unlink(missing_ok=True)
            except OSError:
                pass  # the browser may still hold it for a moment; the work folder is temporary


def selftest(browser: Path, report: Path | str, workdir: Path, width: int, height: int = 1000,
             theme: str = "light", timeout: int = 120) -> dict[str, Any]:
    """Run the report's built-in self-test at one viewport size; returns its JSON result."""
    url, window, extra = _target(report, workdir, width, height, {"selftest": "1", "theme": theme})
    try:
        res = _run(browser, url, ["--virtual-time-budget=15000", "--dump-dom", *extra], workdir, window, height, timeout)
    finally:
        _cleanup(url, workdir)
    m = _SELFTEST.search(res.stdout or "")
    if not m or not m.group(1).strip():
        return {"ok": False, "errors": ["no self-test result", (res.stderr or "")[-500:]]}
    return json.loads(htmllib.unescape(m.group(1)))


def screenshot(browser: Path, report: Path | str, out: Path, workdir: Path, width: int, height: int,
               theme: str = "light", timeout: int = 120, **hash_values: str) -> bool:
    """Screenshot of the top `height` pixels at viewport `width` (narrow widths: frame at the left)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    url, window, extra = _target(report, workdir, width, height, {"theme": theme, **hash_values})
    try:
        _run(browser, url, ["--virtual-time-budget=8000", f"--screenshot={out.resolve()}", *extra],
             workdir, window, height, timeout)
    finally:
        _cleanup(url, workdir)
    return out.is_file() and out.stat().st_size > 0


def print_pdf(browser: Path, report: Path | str, out: Path, workdir: Path, timeout: int = 180,
              **hash_values: str) -> bool:
    """The report's print layout as PDF (E-09, P5.3); light theme, no browser header or footer."""
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    url = page_url(report, **{"theme": "light", **hash_values})
    _run(browser, url, ["--virtual-time-budget=10000", "--no-pdf-header-footer", "--print-to-pdf-no-header",
                        f"--print-to-pdf={out.resolve()}"], workdir, 1280, 1000, timeout)
    return out.is_file() and out.stat().st_size > 0


def share_png(browser: Path, report: Path | str, out: Path, workdir: Path, timeout: int = 120,
              **hash_values: str) -> dict[str, Any] | None:
    """Share card / monthly review (P5.4, P5.5): the page draws it on a canvas and puts the PNG as data URL
    plus every drawn text into <pre id="sharepng">. Exact pixels, independent of window size and scaling.
    Writes `out` and returns the rest (kind, size, texts, raw numbers); None if the page gave nothing."""
    url = page_url(report, **{**hash_values, "png": "1"})
    res = _run(browser, url, ["--virtual-time-budget=10000", "--dump-dom"], workdir, 1280, 1000, timeout)
    m = _SHAREPNG.search(res.stdout or "")
    if not m or not m.group(1).strip():
        return None
    info = json.loads(htmllib.unescape(m.group(1)))
    data = info.pop("png", "")
    if not data.startswith(_PNG_PREFIX):
        return None
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(base64.b64decode(data[len(_PNG_PREFIX):]))
    return info


def dump_dom(browser: Path, report: Path | str, workdir: Path, width: int = 1280, timeout: int = 120,
             **hash_values: str) -> str:
    """The rendered page as HTML (what print_pdf prints); used to check the anonymous mode."""
    url = page_url(report, **{"theme": "light", **hash_values})
    res = _run(browser, url, ["--virtual-time-budget=10000", "--dump-dom"], workdir, width, 1000, timeout)
    return res.stdout or ""
