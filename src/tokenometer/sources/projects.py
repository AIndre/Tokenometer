"""Project key normalization (Pflichtenheft §6.3, E-20)."""

from __future__ import annotations

import re

_WORKTREE = re.compile(r"/\.claude/worktrees/[^/]+(?:/.*)?$", re.IGNORECASE)
_DRIVE = re.compile(r"^([a-zA-Z]):")


def normalize_path(path: str, *, windows: bool | None = None) -> str:
    """Absolute path with '/' separators, upper-case drive letter, no trailing slash."""
    p = path.strip().replace("\\", "/")
    p = _DRIVE.sub(lambda m: m.group(1).upper() + ":", p)
    while len(p) > 1 and p.endswith("/") and not re.fullmatch(r"[A-Z]:/", p):
        p = p[:-1]
    return p


def project_path(cwd: str) -> str:
    """Project directory for a session cwd: worktrees map to their main project."""
    p = normalize_path(cwd)
    return _WORKTREE.sub("", p) or p


def project_key(cwd: str) -> str:
    """Stable key. Windows-style paths (drive letter) are case-insensitive."""
    p = project_path(cwd)
    return p.lower() if _DRIVE.match(p) else p


def display_name(path: str) -> str:
    parts = [x for x in normalize_path(path).split("/") if x]
    return parts[-1] if parts else path


def disambiguate(paths: list[str]) -> dict[str, str]:
    """Display names; equal last segments get the parent folder in front ('3_WEB/app')."""
    names = {p: display_name(p) for p in paths}
    seen: dict[str, list[str]] = {}
    for p, n in names.items():
        seen.setdefault(n.lower(), []).append(p)
    for group in seen.values():
        if len(group) > 1:
            for p in group:
                parts = [x for x in normalize_path(p).split("/") if x]
                names[p] = "/".join(parts[-2:]) if len(parts) >= 2 else names[p]
    return names
