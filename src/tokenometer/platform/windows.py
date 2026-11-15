"""Windows specifics (Pflichtenheft §3.1 `platform/`): the scheduled backup task (P7.1, A7.1).

The backup runs from the Windows Task Scheduler, independent of any tray program: a task for the current
user, every hour, which only does work when a backup is due (`backup --if-due`, interval `backup.interval_hours`).
Hourly plus "if due" also catches up after the PC was switched off at the planned time. No administrator
rights are needed; the task runs only while the user is logged on (no stored password).

The task starts pythonw.exe (no console window) with a tiny launcher script in the data folder, because the
command line of a task is limited to 261 characters and the package may not be installed (development
checkout). `schedule_off` removes the task and the launcher, nothing else is left behind (A7.2 idea).
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

TASK_NAME = r"Tokenometer\Sicherung"
LAUNCHER = "backup-task.pyw"

Runner = Callable[[list[str]], subprocess.CompletedProcess]


def _run(args: list[str]) -> subprocess.CompletedProcess:
    if os.environ.get("TOKENOMETER_BLOCK_SYSTEM_CHANGES"):  # set by tests/__init__.py: a test must never touch the real scheduler
        raise RuntimeError("system change blocked in tests: " + " ".join(args[:2]))
    # schtasks writes in the console's OEM code page (German Windows: "ü" = 0x81); reading it as the ANSI
    # code page crashed the reader thread with a traceback (found 14.11.2026). Replace what does not decode.
    return subprocess.run(args, capture_output=True, text=True, timeout=60, errors="replace",
                          encoding="oem" if sys.platform == "win32" else None,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def pythonw() -> str:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.is_file() else exe)


def launcher_text(home: Path, package_parent: Path) -> str:
    return (
        "# Started by the Windows Task Scheduler (task " + TASK_NAME + "); made by `tokenometer backup --schedule on`.\n"
        "import sys\n"
        f"sys.path.insert(0, {str(package_parent)!r})  # works without pip install, too\n"
        "from tokenometer.cli import main\n"
        f"sys.exit(main(['backup', '--if-due', '--home', {str(home)!r}]))\n"
    )


def schedule_on(home: Path, package_parent: Path, run: Runner | None = None) -> tuple[bool, str]:
    run = run or _run
    launcher = home / LAUNCHER
    launcher.write_text(launcher_text(home, package_parent), encoding="utf-8")
    command = f'"{pythonw()}" "{launcher}"'
    res = run(["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/SC", "HOURLY", "/MO", "1", "/TR", command])
    return res.returncode == 0, (res.stdout or res.stderr or "").strip()


def schedule_off(home: Path, run: Runner | None = None) -> tuple[bool, str]:
    run = run or _run
    res = run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME])
    launcher = home / LAUNCHER
    if launcher.exists():
        launcher.unlink()
    gone = res.returncode == 0 or not schedule_status(run)[0]
    return gone, (res.stdout or res.stderr or "").strip()


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Tokenometer"
TRAY_LAUNCHER = "tray-start.pyw"


def tray_launcher_text(home: Path, package_parent: Path) -> str:
    return (
        "# Started at logon (HKCU Run value " + RUN_VALUE + "); made by `tokenometer tray --autostart on`.\n"
        "import sys\n"
        f"sys.path.insert(0, {str(package_parent)!r})\n"
        "from tokenometer.cli import main\n"
        f"sys.exit(main(['tray', '--home', {str(home)!r}]))\n"
    )


def _winreg():
    if os.environ.get("TOKENOMETER_BLOCK_SYSTEM_CHANGES"):
        raise RuntimeError("registry access blocked in tests")
    import winreg  # Windows only

    return winreg


def autostart_on(home: Path, package_parent: Path, reg=None) -> str:
    """P7.3: start the tray at logon (current user, no administrator rights). Returns the command."""
    reg = reg or _winreg()
    launcher = home / TRAY_LAUNCHER
    launcher.write_text(tray_launcher_text(home, package_parent), encoding="utf-8")
    command = f'"{pythonw()}" "{launcher}"'
    with reg.CreateKey(reg.HKEY_CURRENT_USER, RUN_KEY) as key:
        reg.SetValueEx(key, RUN_VALUE, 0, reg.REG_SZ, command)
    return command


def autostart_off(home: Path, reg=None) -> None:
    """Remove the Run value and the launcher; nothing else was created (A7.2)."""
    reg = reg or _winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE) as key:
            reg.DeleteValue(key, RUN_VALUE)
    except FileNotFoundError:
        pass
    launcher = home / TRAY_LAUNCHER
    if launcher.exists():
        launcher.unlink()


def autostart_status(reg=None) -> bool:
    reg = reg or _winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY) as key:
            reg.QueryValueEx(key, RUN_VALUE)
        return True
    except FileNotFoundError:
        return False


def schedule_status(run: Runner | None = None) -> tuple[bool, str]:
    """(task exists, schtasks' text about it)."""
    res = (run or _run)(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST", "/V"])
    return res.returncode == 0, (res.stdout or "").strip()


def schedule_launcher(run: Runner | None = None) -> str | None:
    """The launcher script the existing task starts, or None (no task, or the task's XML names none).

    Read from the task's XML (`<Arguments>`), which, unlike the LIST view, is the same in every Windows
    language. Used by `backup --schedule status` to spot a task left over from another data folder or a
    deleted test folder (found on 14.11.2026: such a task failed every hour with result 2, "file not found").
    """
    res = (run or _run)(["schtasks", "/Query", "/TN", TASK_NAME, "/XML"])
    if res.returncode != 0:
        return None
    found = re.search(r"<Arguments>(.*?)</Arguments>", res.stdout or "", re.S)
    if not found:
        return None
    args = html.unescape(found.group(1)).strip()
    quoted = re.match(r'"([^"]+)"', args)
    return quoted.group(1) if quoted else (args.split()[0] if args else None)


def launcher_problem(launcher: str | None, home: Path) -> str | None:
    """Why the task's launcher cannot do its job for this data folder: "missing", "other_home" or None (fine/unknown)."""
    if not launcher:
        return None
    if not os.path.isfile(launcher):
        return "missing"
    expected = os.path.normcase(os.path.abspath(home / LAUNCHER))
    if os.path.normcase(os.path.abspath(launcher)) != expected:
        return "other_home"
    return None
