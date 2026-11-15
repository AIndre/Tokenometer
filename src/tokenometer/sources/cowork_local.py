"""Source `cowork_local`: Cowork transcripts of the Claude desktop app (Pflichtenheft §6.8.1, P6.1, E-30).

Layout (M2 §1.1): <root>/<org>/<user>/local_<id>.json (metadata) and
<root>/<org>/<user>/local_<id>/.claude/projects/<dir>/<uuid>.jsonl (transcript in Claude Code format);
the same below <user>/agent/ for "ditto" agent sessions. <root> is a `local-agent-mode-sessions` folder.

Privacy (R-DS-5): the walk only descends into `local_*/.claude/projects`, so uploads, outputs, the CLI's
internal state and the app's credential files are never opened. From the metadata file only the
fields in META_FIELDS are kept. Every opened file is recorded in `opened` so tests can check this.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any, Iterator

from tokenometer import paths
from tokenometer.models import EFFORT_LEVELS
from tokenometer.sources.base import ReadResult, SourceFile
from tokenometer.sources.claude_code import SKIP_DIRS, SKIP_FILES, read_jsonl
from tokenometer.sources.claude_jsonl import ParseState
from tokenometer.sources.cowork_audit import AUDIT_FILE, read_audit

SESSION_PREFIX = "local_"
META_FIELDS = ("sessionId", "cliSessionId", "createdAt", "lastActivityAt", "model", "effortOverride",
               "sessionType", "scheduledTaskId", "parentSessionId")


REMOTE_FILE = "remote-session-spaces.json"


def remote_sessions(roots: list[Path], opened: list[Path] | None = None) -> dict[str, Any]:
    """Cowork sessions of the VM version (P6.7, docs/machbarkeit/M3_cowork-vm.md): the app lists them in
    <root>/<org>/<user>/remote-session-spaces.json, but keeps no readable usage on this PC. Only the number
    of distinct `entries[].sessionId` is used (R-DS-5); the folder paths in the same file are never kept.
    Returns {"files", "sessions", "newest" (file time, UTC ISO)}."""
    ids: set[str] = set()
    files, newest = 0, None
    for r in roots:
        for org in sorted(p for p in r.iterdir() if p.is_dir()) if r.is_dir() else []:
            for user in sorted(p for p in org.iterdir() if p.is_dir()):
                path = user / REMOTE_FILE
                if not path.is_file():
                    continue
                try:
                    if opened is not None:
                        opened.append(path)
                    data = json.loads(path.read_text(encoding="utf-8-sig"))
                    mtime = path.stat().st_mtime
                except (OSError, ValueError):
                    continue
                files += 1
                entries = data.get("entries") if isinstance(data, dict) else None
                for e in entries if isinstance(entries, list) else []:
                    if isinstance(e, dict) and isinstance(e.get("sessionId"), str) and e["sessionId"]:
                        ids.add(e["sessionId"])
                newest = mtime if newest is None or mtime > newest else newest
    stamp = datetime.fromtimestamp(newest, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if newest is not None else None
    return {"files": files, "sessions": len(ids), "newest": stamp}


def walk_cowork(roots: list[Path]) -> Iterator[SourceFile]:
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            rel = Path(dirpath).relative_to(root).parts
            idx = next((i for i, part in enumerate(rel) if part.startswith(SESSION_PREFIX)), None)
            if idx is None:
                continue  # org / user / agent level: descend, open nothing
            inner = rel[idx + 1:]
            if not inner:
                dirnames[:] = [d for d in dirnames if d == ".claude"]
                if AUDIT_FILE in filenames:  # §6.8.1: result and rate_limit_event lines (P6.2)
                    full = Path(dirpath) / AUDIT_FILE
                    try:
                        stat = full.stat()
                    except OSError:
                        continue
                    yield SourceFile(full, stat.st_size, stat.st_mtime_ns)
                continue
            if inner[0] != ".claude":
                dirnames[:] = []
                continue
            if len(inner) == 1:
                dirnames[:] = [d for d in dirnames if d == "projects"]
                continue
            if inner[1] != "projects":
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if not name.endswith(".jsonl") or name in SKIP_FILES:
                    continue
                full = Path(dirpath) / name
                try:
                    stat = full.stat()
                except OSError:
                    continue
                yield SourceFile(full, stat.st_size, stat.st_mtime_ns)


def is_sandbox(project_key: str | None) -> bool:
    """True for working folders inside the app's own session storage (measured: .../local_<id>/outputs)."""
    return bool(project_key) and "/local-agent-mode-sessions/" in project_key.lower()


def session_folder(transcript: Path) -> Path | None:
    """The local_<id> folder a transcript belongs to."""
    for parent in transcript.parents:
        if parent.name.startswith(SESSION_PREFIX):
            return parent
    return None


def read_session_metadata(path: Path) -> dict[str, Any]:
    """Allowed fields of local_<id>.json only; scheduledTaskId is reduced to 'present'."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {k: data[k] for k in META_FIELDS if k in data}
    del data  # nothing else of the file is kept
    if "scheduledTaskId" in out:
        out["scheduledTaskId"] = True
    return out


class CoworkLocalSource:
    name = "cowork_local"
    category = "cowork"

    def __init__(self, roots: list[Path] | None = None, extra_paths: list[str] | None = None,
                 store_titles: bool = False):
        self.roots = roots if roots is not None else paths.cowork_session_roots(extra_paths)
        self.store_titles = store_titles
        self.opened: list[str] = []
        self._meta: dict[Path, dict[str, Any]] = {}

    def discover(self) -> Iterator[SourceFile]:
        yield from walk_cowork(self.roots)

    def metadata(self, transcript: Path) -> dict[str, Any]:
        folder = session_folder(transcript)
        if folder is None:
            return {}
        if folder not in self._meta:
            meta_file = folder.with_name(folder.name + ".json")
            if meta_file.is_file():
                self.opened.append(str(meta_file))
                self._meta[folder] = read_session_metadata(meta_file)
            else:
                self._meta[folder] = {}
        return self._meta[folder]

    def read(self, file: SourceFile, offset: int) -> ReadResult:
        self.opened.append(str(file.path))
        if file.path.name == AUDIT_FILE:
            return read_audit(file, offset, self.name)
        state = ParseState(
            source=self.name,
            default_category=self.category,
            source_path=str(file.path),
            is_sidechain_file="subagents" in file.path.parts,
            store_titles=self.store_titles,
        )
        result = read_jsonl(file, offset, state)
        # Cowork usually works in its own sandbox (.../local_<id>/outputs); that is no project (§2: "ohne Projekt").
        for record in result.usage:
            if is_sandbox(record.project_key):
                record.project_key = None
        for session in result.sessions:
            if is_sandbox(session.project_key):
                session.project_key = None
        result.projects = [p for p in result.projects if not is_sandbox(p.project_key)]
        override = self.metadata(file.path).get("effortOverride")
        if isinstance(override, str) and override in EFFORT_LEVELS:
            # §6.4 stage "note": session-wide setting, only where the log has no effort
            for record in result.usage:
                if record.effort is None:
                    record.effort, record.effort_source = override, "note"
        return result
