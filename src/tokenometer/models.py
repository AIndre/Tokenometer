"""Normalized records produced by sources (Pflichtenheft §2, §4).

These carry numbers and metadata only - never message content (R-DS-1).
"""

from __future__ import annotations

from dataclasses import dataclass, field

CATEGORIES = ("code", "cowork", "chat")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
EFFORT_SOURCES = ("log", "note", "config", "default", "unknown")
TOKEN_FIELDS = ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read")


@dataclass
class UsageRecord:
    uid: str
    source: str
    category: str
    session_key: str
    ts: str  # UTC ISO 8601 with Z
    model: str
    project_key: str | None = None
    requested_model: str | None = None
    effort: str | None = None
    effort_source: str = "unknown"
    input: int = 0
    output: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    cache_read: int = 0
    thinking: int = 0
    web_search: int = 0
    web_fetch: int = 0
    speed: str | None = None
    service_tier: str | None = None
    is_sidechain: bool = False
    is_copy: bool = False  # line copied into another session on resume/fork (§6.2)
    estimated: bool = False
    client_version: str | None = None
    source_path: str | None = None

    @property
    def total_tokens(self) -> int:
        return self.input + self.output + self.cache_write_5m + self.cache_write_1h + self.cache_read


@dataclass
class ActivityEvent:
    session_key: str
    ts: str
    kind: str  # turn_end | working (§6.6)


@dataclass
class SessionInfo:
    session_key: str
    source: str
    category: str
    project_key: str | None = None
    cwd: str | None = None
    title: str | None = None
    entrypoint: str | None = None
    is_background: bool = False
    first_ts: str | None = None
    last_ts: str | None = None


@dataclass
class ProjectInfo:
    project_key: str
    display_name: str
    path: str | None = None


@dataclass
class AuditResult:
    """One `result` line of a Cowork audit.jsonl (§6.8.1): numbers only, never the answer text."""

    uuid: str
    session_key: str
    ts: str | None
    total_cost_usd: float
    duration_ms: float | None = None
    duration_api_ms: float | None = None
    is_error: bool = False
    model_usage: dict = field(default_factory=dict)  # {model: {inputTokens, ..., costUSD}}
    source_path: str | None = None


@dataclass
class PlanSample:
    """One plan utilization measurement (§6.8.4). Account-wide; org only as hash."""

    org_hash: str
    t: str  # UTC ISO 8601 with Z
    five_hour: float | None
    seven_day: float | None
    extra: float | None = None
    resets_five_hour: str | None = None
    resets_seven_day: str | None = None
    source: str = "plan_usage_history"


@dataclass
class CostState:
    """Claude Code's own running cost per session (`cost-state` line, §6.1a). Numbers only.

    The line has no timestamp; Claude Code appends a new one with growing totals, so the
    last line of a session wins. Used only as a plausibility check, never as the main figure.
    """

    session_key: str
    start_time_ms: int | None
    total_cost_usd: float
    api_duration_ms: int = 0
    has_unknown_model_cost: bool = False
    model_usage: dict[str, dict[str, float]] = field(default_factory=dict)  # model -> numeric fields
    source_path: str | None = None


@dataclass
class Compaction:
    """A `system`/`compact_boundary` line (§6.1a, S15): the summarizing request itself is not in the log.

    Numbers only - the line's `content` is never read (R-DS-1). A resumed session repeats the line with
    its own sessionId and the same uuid, so totals count distinct uuids.
    """

    session_key: str
    uuid: str
    ts: str
    trigger: str | None = None  # "auto" | "manual"
    model: str | None = None  # last real answer before it in the same file (else the next one)
    pre_tokens: int = 0  # context size before the compaction (~ cache read of the hidden request)
    post_tokens: int = 0
    duration_ms: int = 0
    source_path: str | None = None


@dataclass
class ReadStats:
    """Counters a source reports after reading; shown by `ingest` and `doctor`."""

    files_seen: int = 0
    files_read: int = 0
    files_skipped: int = 0
    lines_read: int = 0
    broken_lines: int = 0
    usage_records: int = 0
    dropped_records: int = 0
    events: int = 0
    notes: list[str] = field(default_factory=list)
