"""Source `claude_code`: Claude Code transcripts under ~/.claude/projects (Pflichtenheft §6.1)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator

from tokenometer import paths
from tokenometer.sources.base import ReadResult, SourceFile
from tokenometer.sources.claude_jsonl import ParseState, parse_line

SKIP_DIRS = {"tool-results", "memory"}
SKIP_FILES = {"journal.jsonl"}
CHUNK = 1 << 20


def walk_jsonl(roots: list[Path]) -> Iterator[SourceFile]:
    """All *.jsonl below the roots. os.walk instead of glob: glob skips hidden dirs like .claude."""
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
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


def read_jsonl(file: SourceFile, offset: int, state: ParseState) -> ReadResult:
    """Read complete lines from offset; a trailing partial line is left for the next run."""
    consumed = offset
    with open(file.path, "rb") as handle:  # read-only (R-NF-5)
        handle.seek(offset)
        rest = b""
        while True:
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            data = rest + chunk
            lines = data.split(b"\n")
            rest = lines.pop()
            for line in lines:
                consumed += len(line) + 1
                if line.strip():
                    parse_line(line, state)
        if rest.strip():
            # Partial last line: only accept it if it parses (writer may still be busy).
            try:
                import json

                json.loads(rest)
            except (ValueError, RecursionError):
                pass
            else:
                parse_line(rest, state)
                consumed += len(rest)
    for skey, title in state.titles.items():
        info = state.sessions.get(state.session_key(skey))
        if info is not None:
            info.title = title
    return ReadResult(
        usage=list(state.usage.values()),
        events=state.events,
        sessions=list(state.sessions.values()),
        projects=list(state.projects.values()),
        cost_states=list(state.cost_states.values()),
        new_offset=consumed,
        lines=state.lines,
        broken_lines=state.broken,
        dropped=state.dropped,
    )


class ClaudeCodeSource:
    name = "claude_code"
    category = "code"

    def __init__(self, roots: list[Path] | None = None, extra_paths: list[str] | None = None,
                 store_titles: bool = False):
        self.roots = roots if roots is not None else paths.claude_code_project_dirs(extra_paths)
        self.store_titles = store_titles

    def discover(self) -> Iterator[SourceFile]:
        yield from walk_jsonl(self.roots)

    def read(self, file: SourceFile, offset: int) -> ReadResult:
        state = ParseState(
            source=self.name,
            default_category=self.category,
            source_path=str(file.path),
            is_sidechain_file="subagents" in file.path.parts,
            store_titles=self.store_titles,
        )
        return read_jsonl(file, offset, state)
