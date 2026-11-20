"""Source interface (Pflichtenheft §3, E-13).

A source discovers raw files and turns them into normalized records. Sources never write to
their input and never return message content (R-DS-1, R-NF-5).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Protocol

from tokenometer.models import (ActivityEvent, AuditResult, Compaction, CostState, PlanSample, ProjectInfo,
                                SessionInfo, UsageRecord)


@dataclass
class SourceFile:
    path: Path
    size: int
    mtime_ns: int


@dataclass
class ReadResult:
    """Everything a source produced from one file (or one chunk of a file)."""

    usage: list[UsageRecord] = field(default_factory=list)
    events: list[ActivityEvent] = field(default_factory=list)
    sessions: list[SessionInfo] = field(default_factory=list)
    projects: list[ProjectInfo] = field(default_factory=list)
    cost_states: list[CostState] = field(default_factory=list)
    plan_samples: list[PlanSample] = field(default_factory=list)
    audit_results: list[AuditResult] = field(default_factory=list)
    compactions: list[Compaction] = field(default_factory=list)
    # session_key -> title for sessions that are not in `sessions` (title line alone in a new chunk)
    titles: dict[str, str] = field(default_factory=dict)
    new_offset: int = 0  # byte offset up to which the file was fully consumed
    lines: int = 0
    broken_lines: int = 0
    dropped: int = 0


class Source(Protocol):
    name: str  # e.g. "claude_code"
    category: str  # default category of its records

    def discover(self) -> Iterator[SourceFile]: ...

    def read(self, file: SourceFile, offset: int) -> ReadResult: ...
