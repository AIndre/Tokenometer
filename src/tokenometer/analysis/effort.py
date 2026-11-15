"""Effort chain stages 2-5 (Pflichtenheft §6.4, P3.1).

Stage 1 (`log`) is decided while reading the transcripts and stored in the database. Stages 2-5
are applied when evaluating, never stored: a new note or a changed setting then takes effect on
the next query without re-reading the logs.

Order for a Claude Code answer without `log` effort:
  2. note    - effort notes in the project folder (docs/effort-notiz.md)
  3. config  - config.project_effort
  4. default - effortLevel from Claude Code's settings.json (read-only, "assumed")
  5. unknown

Only Claude Code answers (category "code") run through stages 2-4: notes and settings belong to
Claude Code. Cowork keeps what its source decided (log or session metadata = note).

Files read here are opened read-only, and only the fields named below are used (R-DS-1): the
`prompt` field of next-session.json is never looked at.
"""

from __future__ import annotations

import bisect
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from tokenometer import paths
from tokenometer.models import EFFORT_LEVELS
from tokenometer.sources.projects import display_name, normalize_path, project_key

NOTE_FILE = ".claude/tokenometer-effort.jsonl"
CHAIN_LOG = ".claude/uebergabe/log.jsonl"
CHAIN_NEXT = ".claude/next-session.json"
CHAIN_STARTED = "gestartet"  # event name in the session chain log

_MODEL_SUFFIX = re.compile(r"\[[^\]]*\]$")  # "opus[1m]" -> "opus"


@dataclass(frozen=True)
class EffortNote:
    ts: str  # UTC ISO 8601 with Z
    effort: str
    model: str | None
    by: str


def to_utc_z(value: Any) -> str | None:
    """ISO 8601 text (with Z or offset) -> UTC text with Z and milliseconds; None if invalid."""
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None  # local time without zone is ambiguous: ignore rather than guess
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def model_matches(wanted: str | None, model: str) -> bool:
    """`wanted` is an alias ("opus"), a full id or None (= any model)."""
    if not wanted:
        return True
    w = _MODEL_SUFFIX.sub("", wanted.strip().lower())
    if not w or w == "default":
        return False
    return w == model.lower() or w in model.lower()


def _effort(value: Any) -> str | None:
    if isinstance(value, str) and value.strip().lower() in EFFORT_LEVELS:
        return value.strip().lower()
    return None


def _read_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:  # PowerShell 5.1 writes a BOM
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except OSError:
        return


def read_notes(project_dir: Path) -> list[EffortNote]:
    """All effort notes of one project folder (and its worktrees), sorted by time."""
    notes: list[EffortNote] = []
    bases = [project_dir]
    worktrees = project_dir / ".claude" / "worktrees"
    if worktrees.is_dir():
        bases += sorted(p for p in worktrees.iterdir() if p.is_dir())
    for base in bases:
        # 1) the tool's own note file: {"ts", "model", "effort", "by"}
        for obj in _read_jsonl(base / NOTE_FILE):
            ts, effort = to_utc_z(obj.get("ts")), _effort(obj.get("effort"))
            if ts and effort:
                model = obj.get("model") if isinstance(obj.get("model"), str) else None
                by = obj.get("by") if isinstance(obj.get("by"), str) else "note"
                notes.append(EffortNote(ts, effort, model, by))
        # 2) session chain log: event "gestartet" with zeit/modell/effort
        for obj in _read_jsonl(base / CHAIN_LOG):
            if obj.get("ereignis") != CHAIN_STARTED:
                continue
            ts, effort = to_utc_z(obj.get("zeit")), _effort(obj.get("effort"))
            if ts and effort:
                model = obj.get("modell") if isinstance(obj.get("modell"), str) else None
                notes.append(EffortNote(ts, effort, model, "sitzungskette"))
        # 3) pending hand-over: no time inside, the file time stands for it
        nxt = base / CHAIN_NEXT
        try:
            obj = json.loads(nxt.read_text(encoding="utf-8-sig")) if nxt.is_file() else None
            mtime = nxt.stat().st_mtime if obj is not None else None
        except (OSError, ValueError):
            obj, mtime = None, None
        if isinstance(obj, dict) and mtime is not None:
            effort = _effort(obj.get("effort"))
            if effort:
                ts = datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
                model = obj.get("modell") if isinstance(obj.get("modell"), str) else None
                notes.append(EffortNote(ts, effort, model, "next-session"))
    notes.sort(key=lambda n: n.ts)
    return notes


def read_claude_settings(path: Path | None = None) -> dict[str, Any]:
    """Only model, effortLevel and modelSettings.*.effortLevel of Claude Code's settings.json."""
    path = path or paths.claude_settings_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {"model": raw.get("model") if isinstance(raw.get("model"), str) else None,
                           "effort": _effort(raw.get("effortLevel")), "per_model": {}}
    per = raw.get("modelSettings")
    if isinstance(per, dict):
        for model, value in per.items():
            if isinstance(value, dict) and _effort(value.get("effortLevel")):
                out["per_model"][str(model).lower()] = _effort(value.get("effortLevel"))
    return out


def project_setting(mapping: dict[str, Any], key: str | None, path: str | None) -> Any:
    """Value of a per-project setting. Keys may be the project key, the folder path or the
    folder name (case-insensitive), so users can write "3.1_web-shop"."""
    if not key or not mapping:
        return None
    for k, v in mapping.items():
        if setting_matches(k, key, path):
            return v
    return None


def setting_matches(entry: Any, key: str | None, path: str | None) -> bool:
    """True if a per-project config entry name means this project (see project_setting)."""
    if not key or not isinstance(entry, str):
        return False
    wanted = {key.lower()}
    if path:
        wanted.add(project_key(path))
        wanted.add(display_name(path).lower())
    return entry.lower() in wanted or project_key(entry) in wanted or normalize_path(entry).lower() in wanted


class EffortResolver:
    """Applies stages 2-5 to usage rows that have no `log` effort."""

    def __init__(self, project_paths: dict[str, str | None], project_effort: dict[str, Any] | None = None,
                 settings: dict[str, Any] | None = None,
                 note_reader: Callable[[Path], list[EffortNote]] = read_notes,
                 session_effort: dict[str, tuple[str, str | None]] | None = None):
        self.project_paths = project_paths
        # P6.6: effort of desktop code sessions from claude-code-sessions, {session id: (effort, model)}
        self.session_effort = session_effort or {}
        self.project_effort = project_effort or {}
        self.settings = settings if settings is not None else read_claude_settings()
        self._note_reader = note_reader
        self._notes: dict[str, tuple[list[str], list[EffortNote]]] = {}

    def notes_for(self, key: str) -> tuple[list[str], list[EffortNote]]:
        if key not in self._notes:
            path = self.project_paths.get(key)
            notes: list[EffortNote] = []
            if path and os.path.isdir(path):
                notes = self._note_reader(Path(path))
            self._notes[key] = ([n.ts for n in notes], notes)
        return self._notes[key]

    def resolve(self, rec: dict[str, Any]) -> tuple[str | None, str]:
        effort, source = rec.get("effort"), rec.get("effort_source") or "unknown"
        if effort:
            return effort, source
        if rec.get("category") != "code":
            return None, "unknown"
        model = rec.get("model") or ""
        key = rec.get("project_key")
        # 2. note (P6.6): the effort a desktop code session was started with; its model must fit
        meta = self.session_effort.get((rec.get("session_key") or "").split(":", 1)[-1])
        if meta and model_matches(meta[1], model):
            return meta[0], "note"
        # 2. note: newest note at or before the answer; its model must fit
        if key:
            times, notes = self.notes_for(key)
            i = bisect.bisect_right(times, rec["ts"])
            if i and model_matches(notes[i - 1].model, model):
                return notes[i - 1].effort, "note"
        # 3. config.project_effort
        value = project_setting(self.project_effort, key, self.project_paths.get(key))
        if isinstance(value, dict):
            if model_matches(value.get("model") if isinstance(value.get("model"), str) else None, model):
                value = value.get("effort")
            else:
                value = None
        if _effort(value):
            return _effort(value), "config"
        # 4. default: Claude Code's settings, only if the model fits ("assumed")
        per_model = self.settings.get("per_model") or {}
        if model.lower() in per_model:
            return per_model[model.lower()], "default"
        if self.settings.get("effort") and self.settings.get("model") and model_matches(self.settings["model"], model):
            return self.settings["effort"], "default"
        return None, "unknown"
