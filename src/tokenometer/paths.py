"""All filesystem locations in one place (Pflichtenheft R-NF-6, §13.1).

Nothing outside this module builds data paths by hand.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "Tokenometer"
ENV_HOME = "TOKENOMETER_HOME"

_home_override: Path | None = None


def set_data_home(path: str | Path | None) -> None:
    """Command line --home: wins over the environment for this process."""
    global _home_override
    _home_override = Path(path).expanduser() if path else None


def data_home() -> Path:
    """Directory for database, config, price cache and snapshots.

    Order: --home, $TOKENOMETER_HOME, then the platform default user data directory.
    """
    if _home_override is not None:
        return _home_override
    override = os.environ.get(ENV_HOME)
    if override:
        return Path(override).expanduser()
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME.lower()


def ensure_data_home() -> Path:
    home = data_home()
    home.mkdir(parents=True, exist_ok=True)
    return home


def database_path() -> Path:
    return data_home() / "tokenometer.sqlite"


def config_path() -> Path:
    return data_home() / "config.json"


def report_path() -> Path:
    """Default file of `report` (--out overrides)."""
    return data_home() / "report.html"


def export_dir() -> Path:
    """Default folder of `export` (--out overrides)."""
    return data_home() / "exports"


def price_cache_path() -> Path:
    return data_home() / "prices.json"


def claude_home() -> Path:
    """Claude Code's config directory (respects CLAUDE_CONFIG_DIR)."""
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".claude"


def claude_settings_path() -> Path:
    """Claude Code's user settings (read-only for us: effortLevel as stage 4 of §6.4)."""
    return claude_home() / "settings.json"


def claude_code_project_dirs(extra: list[str] | None = None) -> list[Path]:
    """Default Claude Code log roots plus configured extra roots, existing ones only, deduplicated."""
    candidates = [claude_home() / "projects"]
    candidates += [Path(p).expanduser() for p in (extra or [])]
    seen: set[str] = set()
    result: list[Path] = []
    for path in candidates:
        key = os.path.normcase(str(path.resolve())) if path.exists() else ""
        if key and key not in seen:
            seen.add(key)
            result.append(path)
    return result


def claude_app_dirs() -> list[Path]:
    """Data folders of the Claude desktop app (candidates; may not exist).

    Windows MSIX install: %LOCALAPPDATA%/Claude-Data/claude_<id>/; older installs: %APPDATA%/Claude/;
    third-party builds: %LOCALAPPDATA%/Claude-3p/. macOS: ~/Library/Application Support/Claude/.
    """
    bases: list[Path] = []
    local = os.environ.get("LOCALAPPDATA")
    roaming = os.environ.get("APPDATA")
    if local:
        for name in ("Claude-Data", "Claude-3p"):
            base = Path(local) / name
            if base.is_dir():
                bases += sorted(p for p in base.glob("claude_*") if p.is_dir())
                bases.append(base)
    if roaming:
        bases.append(Path(roaming) / "Claude")
    if sys.platform == "darwin":
        bases.append(Path.home() / "Library" / "Application Support" / "Claude")
    return bases


PLAN_USAGE_FILE = "plan-usage-history.json"


def plan_usage_files(extra: list[str] | None = None) -> list[Path]:
    """`plan-usage-history.json` of the desktop app (§6.8.4), existing ones only, deduplicated.

    Configured extra entries may name the file itself or a folder containing it.
    """
    candidates = [b / PLAN_USAGE_FILE for b in claude_app_dirs()]
    for p in extra or []:
        path = Path(p).expanduser()
        candidates.append(path / PLAN_USAGE_FILE if path.is_dir() else path)
    seen: set[str] = set()
    result: list[Path] = []
    for path in candidates:
        if path.is_file():
            key = os.path.normcase(str(path.resolve()))
            if key not in seen:
                seen.add(key)
                result.append(path)
    return result


def plan_usage_default_location() -> str:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return str(Path(local) / "Claude-Data" / "claude_*" / PLAN_USAGE_FILE)
    return str(Path.home() / "Library" / "Application Support" / "Claude" / PLAN_USAGE_FILE)


def code_session_roots() -> list[Path]:
    """`claude-code-sessions` folders of the desktop app (§6.8.2, P6.6), existing ones only."""
    seen: set[str] = set()
    result: list[Path] = []
    for base in claude_app_dirs():
        path = base / "claude-code-sessions"
        if path.is_dir():
            key = os.path.normcase(str(path.resolve()))
            if key not in seen:
                seen.add(key)
                result.append(path)
    return result


def cowork_session_roots(extra: list[str] | None = None) -> list[Path]:
    """`local-agent-mode-sessions` folders of the Claude desktop app (Pflichtenheft §6.8.1), existing ones only."""
    candidates = [b / "local-agent-mode-sessions" for b in claude_app_dirs()]
    candidates += [Path(p).expanduser() for p in (extra or [])]
    seen: set[str] = set()
    result: list[Path] = []
    for path in candidates:
        if path.is_dir():
            key = os.path.normcase(str(path.resolve()))
            if key not in seen:
                seen.add(key)
                result.append(path)
    return result


def cowork_default_location() -> str:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return str(Path(local) / "Claude-Data" / "claude_*" / "local-agent-mode-sessions")
    return str(Path.home() / "Library" / "Application Support" / "Claude" / "local-agent-mode-sessions")


ENV_BROWSER = "TOKENOMETER_BROWSER"


def browser_candidates() -> list[Path]:
    """Installed Chromium browsers (Edge, Chrome) for headless PDF/PNG and the report self-test (E-09).

    $TOKENOMETER_BROWSER wins. Only existing files are returned, the first one is the choice.
    """
    found: list[Path] = []
    override = os.environ.get(ENV_BROWSER)
    if override:
        found.append(Path(override).expanduser())
    for name in ("msedge", "chrome", "microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        hit = shutil.which(name)
        if hit:
            found.append(Path(hit))
    if sys.platform.startswith("win"):
        for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                found += [Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                          Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"]
    elif sys.platform == "darwin":
        found += [Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                  Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    seen: set[str] = set()
    result = []
    for path in found:
        key = os.path.normcase(str(path))
        if key not in seen and path.is_file():
            seen.add(key)
            result.append(path)
    return result


def package_dir() -> Path:
    return Path(__file__).resolve().parent
