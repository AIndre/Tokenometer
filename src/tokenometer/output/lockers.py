"""Which processes hold files open (Windows only, standard library via ctypes).

Used to clean up after a headless browser run (E-09): a running Edge/Chrome keeps its profile folder locked,
so the files that `shutil.rmtree` could not delete name the processes that are still alive. The Restart
Manager answers this in milliseconds; starting PowerShell for a process list took 8-10 s on a loaded PC
(measured 20.11.2026, about 3,100 processes).
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

_ERROR_MORE_DATA = 234
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MAX_FILES = 1000  # a locked profile leaves a handful of files; enough for any real case


class _UniqueProcess(ctypes.Structure):
    _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", wintypes.FILETIME)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("Process", _UniqueProcess),
                ("strAppName", wintypes.WCHAR * 256),
                ("strServiceShortName", wintypes.WCHAR * 64),
                ("ApplicationType", ctypes.c_int),
                ("AppStatus", wintypes.ULONG),
                ("TSSessionId", wintypes.DWORD),
                ("bRestartable", wintypes.BOOL)]


def remaining_files(folder: str, limit: int = _MAX_FILES) -> list[str]:
    """Files still in `folder` after a failed delete: exactly the locked ones."""
    found: list[str] = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            found.append(os.path.join(root, name))
            if len(found) >= limit:
                return found
    return found


def locking_pids(files: list[str]) -> list[int]:
    """Process ids that hold any of `files` open; [] if the Restart Manager is unavailable."""
    if os.name != "nt" or not files:
        return []
    try:
        rm = ctypes.WinDLL("rstrtmgr")
    except OSError:
        return []
    session = wintypes.DWORD()
    key = ctypes.create_unicode_buffer(64)
    if rm.RmStartSession(ctypes.byref(session), 0, key) != 0:
        return []
    try:
        names = (wintypes.LPCWSTR * len(files))(*files)
        if rm.RmRegisterResources(session, len(files), names, 0, None, 0, None) != 0:
            return []
        needed, count, reasons = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD(0)
        for _ in range(3):  # the list may grow between the two calls
            arr = (_ProcessInfo * max(needed.value, 1))()
            count.value = len(arr)
            res = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), arr, ctypes.byref(reasons))
            if res == 0:
                return sorted({arr[i].Process.dwProcessId for i in range(count.value)})
            if res != _ERROR_MORE_DATA:
                return []
        return []
    finally:
        rm.RmEndSession(session)


def image_name(pid: int) -> str | None:
    """File name of the process's program (e.g. 'msedge.exe'); None if it cannot be read."""
    if os.name != "nt":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, buf, ctypes.byref(size)):
            return None
        return os.path.basename(buf.value)
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))
