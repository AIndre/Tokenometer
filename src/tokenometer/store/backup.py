"""Backups of the database (Pflichtenheft P7.1, A7.1; config `backup`).

The database keeps usage that Claude Code deletes from its own logs after a while (E-04), so it is worth
saving. A backup is a consistent copy made with SQLite's online backup API (safe while another process
reads or writes), checked with `PRAGMA integrity_check`, written under a temporary name and renamed only
when complete. config.json is copied next to it. Only files named like our backups are ever deleted
(retention `keep`), nothing else in the target folder is touched.

Names: tokenometer-<UTC time>.sqlite and tokenometer-<UTC time>.config.json, e.g.
tokenometer-20261106T031500Z.sqlite - sorting by name is sorting by time.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

PREFIX = "tokenometer-"
_NAME = re.compile(r"^tokenometer-(\d{8}T\d{6}Z)\.sqlite$")
_STAMP = "%Y%m%dT%H%M%SZ"


class BackupError(Exception):
    """Message key for the translator in args[0]; format values in args[1] (dict)."""


@dataclass
class BackupInfo:
    path: str
    taken_at: str  # UTC ISO with Z
    size: int


@dataclass
class BackupResult:
    path: str | None = None
    size: int = 0
    seconds: float = 0.0
    skipped: str | None = None  # "disabled" | "not_due" when nothing was done
    deleted: list[str] = field(default_factory=list)
    kept: int = 0
    newest_before: str | None = None


def _stamp_to_iso(stamp: str) -> str:
    return datetime.strptime(stamp, _STAMP).replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_backups(target: Path) -> list[BackupInfo]:
    """Our backups in `target`, oldest first. Other files are ignored."""
    out = []
    if not target.is_dir():
        return out
    for p in target.iterdir():
        m = _NAME.match(p.name)
        if m and p.is_file():
            out.append(BackupInfo(str(p), _stamp_to_iso(m.group(1)), p.stat().st_size))
    return sorted(out, key=lambda b: b.taken_at)


def is_due(target: Path, interval_hours: float, now: datetime) -> bool:
    found = list_backups(target)
    if not found:
        return True
    newest = datetime.strptime(found[-1].taken_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    # a few minutes of slack: a daily task that starts at 03:00 must not skip because the last run ended at 03:01
    return now - newest >= timedelta(hours=interval_hours) - timedelta(minutes=10)


def _ro_uri(path: Path) -> str:
    """Read-only SQLite URI. abspath, not resolve() (see _read_only). A UNC path (\\\\nas\\share\\...) gets an
    empty authority and keeps both slashes in the path ("file:////nas/share/..."): Path.as_uri() would make
    "nas" the authority, which SQLite rejects - backups to a UNC target always failed their check."""
    p = os.path.abspath(path).replace("\\", "/")
    if not p.startswith("/"):
        p = "/" + p  # C:/x -> /C:/x
    return "file://" + quote(p, safe="/:") + "?mode=ro"


def _read_only(path: Path) -> sqlite3.Connection:
    # as_uri() escapes spaces, '#' and '%' in folder names. abspath, not resolve(): resolve() turns a mapped
    # drive (Z:) into a UNC path, and sqlite3 rejects "file://server/..." with "invalid uri authority".
    return sqlite3.connect(_ro_uri(path), uri=True)


def integrity_ok(path: Path) -> bool:
    try:
        con = _read_only(path)
        try:
            row = con.execute("PRAGMA integrity_check").fetchone()
            has_meta = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'meta'").fetchone()[0] == 1
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return False
    return bool(row) and row[0] == "ok" and has_meta


def make_backup(db_path: Path, config_path: Path | None, target: Path, keep: int, now: datetime) -> BackupResult:
    if not db_path.is_file():
        raise BackupError("backup.error.no_database", {"path": str(db_path)})
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError("backup.error.target", {"path": str(target), "error": type(exc).__name__}) from None
    started = datetime.now(timezone.utc)
    previous = list_backups(target)
    stamp = now.astimezone(timezone.utc).strftime(_STAMP)
    final = target / f"{PREFIX}{stamp}.sqlite"
    tmp = target / f"{PREFIX}{stamp}.sqlite.part"
    try:
        src = sqlite3.connect(str(db_path))  # read-only would fail on a WAL database without its -shm file
        try:
            dst = sqlite3.connect(str(tmp))
            try:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode = DELETE")  # one self-contained file
            finally:
                dst.close()
        finally:
            src.close()  # also when the target cannot be opened: no file handle left behind
        if not integrity_ok(tmp):
            raise BackupError("backup.error.integrity", {"path": str(tmp)})
        os.replace(tmp, final)
    except (OSError, sqlite3.Error) as exc:
        raise BackupError("backup.error.write", {"path": str(final), "error": type(exc).__name__}) from None
    finally:
        if tmp.exists():
            tmp.unlink()
    if config_path is not None and config_path.is_file():
        try:
            shutil.copy2(config_path, target / f"{PREFIX}{stamp}.config.json")
        except OSError as exc:
            raise BackupError("backup.error.write", {"path": str(target), "error": type(exc).__name__}) from None
    result = BackupResult(path=str(final), size=final.stat().st_size,
                          newest_before=previous[-1].taken_at if previous else None)
    result.deleted = prune(target, keep)
    result.kept = len(list_backups(target))
    result.seconds = (datetime.now(timezone.utc) - started).total_seconds()
    return result


def prune(target: Path, keep: int) -> list[str]:
    """Delete our oldest backups (and their config copies) beyond `keep`; returns the deleted paths."""
    found = list_backups(target)
    deleted = []
    for b in found[:max(0, len(found) - max(1, keep))]:
        p = Path(b.path)
        for f in (p, p.with_name(p.name[:-len(".sqlite")] + ".config.json")):
            if f.exists():
                f.unlink()
                deleted.append(str(f))
    return deleted


def restore(backup: Path, db_path: Path, now: datetime) -> str:
    """Replace the database with a backup. The current database is saved next to it first
    (tokenometer.sqlite.before-restore-<time>); returns that path ("" if there was no database)."""
    if not backup.is_file() or not integrity_ok(backup):
        raise BackupError("backup.error.not_a_backup", {"path": str(backup)})
    saved = ""
    try:
        if db_path.is_file():
            saved = str(db_path.with_name(
                f"{db_path.name}.before-restore-{now.astimezone(timezone.utc).strftime(_STAMP)}"))
            _copy_db(lambda: sqlite3.connect(str(db_path)), lambda: sqlite3.connect(saved))
        # page by page into the live file: WAL and readers stay consistent
        _copy_db(lambda: _read_only(backup), lambda: sqlite3.connect(str(db_path)))
    except (OSError, sqlite3.Error) as exc:  # e.g. "database is locked" while the server writes
        raise BackupError("backup.error.restore", {"path": str(db_path), "error": type(exc).__name__}) from None
    return saved


def _copy_db(open_src, open_dst) -> None:
    """src.backup(dst); both connections are opened here and closed whatever happens."""
    src = open_src()
    try:
        dst = open_dst()
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
