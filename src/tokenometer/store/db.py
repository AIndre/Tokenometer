"""SQLite storage (Pflichtenheft §4, E-04).

Records are never deleted because a source file disappeared; the database outlives
Claude Code's log cleanup on purpose.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from tokenometer.sources.numbers import count_from_number as _count
from tokenometer.models import (ActivityEvent, AuditResult, CostState, PlanSample, ProjectInfo, SessionInfo,
                                UsageRecord)

SCHEMA_VERSION = 4
AUDIT_UID_PREFIX = "cowork_audit:"
_MODEL_SUFFIX = re.compile(r"\[[^\]]*\]$")  # "claude-sonnet-4-6[1m]" -> "claude-sonnet-4-6"
SCHEMA_FILE = Path(__file__).resolve().parent / "schema.sql"
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

_USAGE_COLUMNS = (
    "uid", "source", "category", "session_key", "project_key", "ts", "model", "requested_model",
    "effort", "effort_source", "input", "output", "cache_write_5m", "cache_write_1h", "cache_read",
    "thinking", "web_search", "web_fetch", "speed", "service_tier", "is_sidechain", "is_copy", "estimated",
    "client_version", "source_path",
)
# Duplicate handling (Pflichtenheft §6.2):
# - token numbers come from the row with the most output tokens (streamed partial rows grow);
# - attribution (session, time, project) comes from the original, never from a resume/fork copy;
#   among equals the earliest timestamp wins.
_TOKEN_COLUMNS = ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read", "thinking",
                  "web_search", "web_fetch", "speed", "service_tier")
_ATTRIBUTION_COLUMNS = ("source", "category", "session_key", "project_key", "ts", "is_sidechain", "is_copy",
                        "client_version", "source_path")
_BETTER_TOKENS = "excluded.output > usage.output"
_BETTER_ATTRIBUTION = (
    "((usage.is_copy = 1 AND excluded.is_copy = 0) OR (usage.is_copy = excluded.is_copy AND excluded.ts < usage.ts))"
)
_USAGE_UPDATE = ", ".join(
    [f"{c} = CASE WHEN {_BETTER_TOKENS} THEN excluded.{c} ELSE usage.{c} END" for c in _TOKEN_COLUMNS]
    + [f"{c} = CASE WHEN {_BETTER_ATTRIBUTION} THEN excluded.{c} ELSE usage.{c} END" for c in _ATTRIBUTION_COLUMNS]
    + [
        "model = COALESCE(usage.model, excluded.model)",
        "requested_model = COALESCE(usage.requested_model, excluded.requested_model)",
        "effort = COALESCE(usage.effort, excluded.effort)",
        "effort_source = CASE WHEN usage.effort IS NULL AND excluded.effort IS NOT NULL "
        "THEN excluded.effort_source ELSE usage.effort_source END",
        "estimated = MIN(usage.estimated, excluded.estimated)",
    ]
)
_USAGE_SQL = (
    f"INSERT INTO usage ({', '.join(_USAGE_COLUMNS)}) VALUES ({', '.join('?' for _ in _USAGE_COLUMNS)}) "
    f"ON CONFLICT(uid) DO UPDATE SET {_USAGE_UPDATE}"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode = WAL" if str(path) != ":memory:" else "PRAGMA journal_mode = MEMORY")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        try:
            self.migrate()
        except BaseException:  # e.g. a database from a newer version: do not keep the file open
            self.conn.close()
            raise

    # -- lifecycle -------------------------------------------------------------------------
    def migrate(self) -> None:
        """Create missing tables, then run numbered data migrations for older databases."""
        self.conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        row = self.conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        if row is None:
            self.conn.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
            self.conn.execute("INSERT INTO meta VALUES ('created_at', ?)", (utc_now(),))
            self.conn.commit()
            return
        current = int(row["value"])
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"database schema {current} is newer than this program ({SCHEMA_VERSION}); please update"
            )
        for number in range(current + 1, SCHEMA_VERSION + 1):
            for script in sorted(MIGRATIONS_DIR.glob(f"{number:03d}_*.sql")):
                self.conn.executescript(script.read_text(encoding="utf-8"))
            self.conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(number),))
        self.conn.commit()

    def schema_version(self) -> int:
        return int(self.conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0])

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        if exc[0] is None:
            self.conn.commit()
        self.close()

    def commit(self) -> None:
        self.conn.commit()

    # -- source files ----------------------------------------------------------------------
    def file_state(self, path: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM source_files WHERE path = ?", (path,)).fetchone()

    def save_file_state(self, path: str, source: str, size: int, mtime_ns: int, read_offset: int) -> None:
        now = utc_now()
        self.conn.execute(
            "INSERT INTO source_files (path, source, size, mtime_ns, read_offset, first_seen, last_ingest, missing_since) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, NULL) "
            "ON CONFLICT(path) DO UPDATE SET size = excluded.size, mtime_ns = excluded.mtime_ns, "
            "read_offset = excluded.read_offset, last_ingest = excluded.last_ingest, missing_since = NULL",
            (path, source, size, mtime_ns, read_offset, now, now),
        )

    def mark_missing(self, source: str, present_paths: Iterable[str]) -> int:
        present = set(present_paths)
        rows = self.conn.execute(
            "SELECT path FROM source_files WHERE source = ? AND missing_since IS NULL", (source,)
        ).fetchall()
        gone = [r["path"] for r in rows if r["path"] not in present]
        now = utc_now()
        self.conn.executemany("UPDATE source_files SET missing_since = ? WHERE path = ?", [(now, p) for p in gone])
        return len(gone)

    # -- records ---------------------------------------------------------------------------
    def upsert_usage(self, records: Iterable[UsageRecord]) -> int:
        before = self.conn.total_changes
        self.conn.executemany(
            _USAGE_SQL,
            (
                tuple(int(v) if isinstance(v, bool) else v for v in (asdict(r)[c] for c in _USAGE_COLUMNS))
                for r in records
            ),
        )
        return self.conn.total_changes - before

    def insert_activity(self, events: Iterable[ActivityEvent]) -> int:
        before = self.conn.total_changes
        self.conn.executemany(
            "INSERT OR IGNORE INTO activity (session_key, ts, kind) VALUES (?, ?, ?)",
            ((e.session_key, e.ts, e.kind) for e in events),
        )
        return self.conn.total_changes - before

    def upsert_sessions(self, sessions: Iterable[SessionInfo]) -> None:
        self.conn.executemany(
            "INSERT INTO sessions (session_key, source, category, project_key, cwd, title, entrypoint, is_background, "
            "first_ts, last_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(session_key) DO UPDATE SET "
            "project_key = COALESCE(sessions.project_key, excluded.project_key), "
            "cwd = COALESCE(sessions.cwd, excluded.cwd), "
            "title = COALESCE(excluded.title, sessions.title), "
            "entrypoint = COALESCE(sessions.entrypoint, excluded.entrypoint), "
            "is_background = MAX(sessions.is_background, excluded.is_background), "
            "first_ts = MIN(COALESCE(sessions.first_ts, excluded.first_ts), COALESCE(excluded.first_ts, sessions.first_ts)), "
            "last_ts = MAX(COALESCE(sessions.last_ts, excluded.last_ts), COALESCE(excluded.last_ts, sessions.last_ts))",
            (
                (s.session_key, s.source, s.category, s.project_key, s.cwd, s.title, s.entrypoint,
                 int(s.is_background), s.first_ts, s.last_ts)
                for s in sessions
            ),
        )

    def upsert_projects(self, projects: Iterable[ProjectInfo]) -> None:
        self.conn.executemany(
            "INSERT INTO projects (project_key, display_name, path) VALUES (?, ?, ?) "
            "ON CONFLICT(project_key) DO NOTHING",
            ((p.project_key, p.display_name, p.path) for p in projects),
        )

    def upsert_cost_states(self, states: Iterable[CostState]) -> None:
        # Totals only grow within a session, so the larger total is the later line.
        self.conn.executemany(
            "INSERT INTO cost_state (session_key, start_time_ms, total_cost_usd, api_duration_ms, "
            "has_unknown_model_cost, model_usage, source_path) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(session_key) DO UPDATE SET start_time_ms = excluded.start_time_ms, "
            "total_cost_usd = excluded.total_cost_usd, api_duration_ms = excluded.api_duration_ms, "
            "has_unknown_model_cost = excluded.has_unknown_model_cost, model_usage = excluded.model_usage, "
            "source_path = excluded.source_path WHERE excluded.total_cost_usd >= cost_state.total_cost_usd",
            (
                (s.session_key, s.start_time_ms, s.total_cost_usd, s.api_duration_ms, int(s.has_unknown_model_cost),
                 json.dumps(s.model_usage, sort_keys=True), s.source_path)
                for s in states
            ),
        )

    def upsert_plan_usage(self, samples: Iterable[PlanSample]) -> int:
        """Insert new measurements; a sample seen before (same org, time, source) is left alone."""
        before = self.conn.total_changes
        self.conn.executemany(
            "INSERT INTO plan_usage (org_hash, t, five_hour, seven_day, extra, resets_five_hour, resets_seven_day, "
            "source) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(org_hash, t, source) DO NOTHING",
            ((s.org_hash, s.t, s.five_hour, s.seven_day, s.extra, s.resets_five_hour, s.resets_seven_day, s.source)
             for s in samples),
        )
        return self.conn.total_changes - before

    def upsert_audit_results(self, results: Iterable[AuditResult]) -> int:
        before = self.conn.total_changes
        self.conn.executemany(
            "INSERT INTO audit_results (uuid, session_key, ts, total_cost_usd, duration_ms, duration_api_ms, is_error, "
            "model_usage, source_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(uuid) DO NOTHING",
            ((r.uuid, r.session_key, r.ts, r.total_cost_usd, r.duration_ms, r.duration_api_ms, int(r.is_error),
              json.dumps(r.model_usage), r.source_path) for r in results),
        )
        return self.conn.total_changes - before

    def upsert_session_models(self, pairs: Iterable[tuple[str, str]]) -> None:
        self.conn.executemany("INSERT INTO session_models (session_key, model) VALUES (?, ?) "
                              "ON CONFLICT(session_key, model) DO NOTHING", pairs)

    def add_background_models(self) -> int:
        """Cowork background models (§6.8.1): models in an audit result's modelUsage that never occur in
        the session's transcript become own usage rows "cowork_audit:<session>:<result uuid>:<model>".

        A model counts as present when the session's own transcript file has it, with or without a
        "[1m]"-like suffix (measured: modelUsage says "claude-sonnet-4-6[1m]", the transcript
        "claude-sonnet-4-6"). "Own file" matters: a Cowork session may repeat the answers of an earlier
        one; those rows are attributed to the original (§6.2), but the model is still present here
        (measured 05.11.2026: 203 answers, 30 turns, 26.83 USD would otherwise count twice).
        Rows that became redundant because the transcript now has the model are removed.
        """
        present: dict[str, set[str]] = {}
        for skey, model in self.conn.execute(
                "SELECT session_key, model FROM session_models UNION "
                "SELECT DISTINCT session_key, model FROM usage WHERE uid NOT LIKE ?", (AUDIT_UID_PREFIX + "%",)):
            present.setdefault(skey, set()).add(_MODEL_SUFFIX.sub("", model))
        wanted: dict[str, tuple] = {}
        for r in self.conn.execute("SELECT uuid, session_key, ts, model_usage FROM audit_results"):
            if r["ts"] is None:
                continue
            for model, v in json.loads(r["model_usage"] or "{}").items():
                base = _MODEL_SUFFIX.sub("", model)
                if base in present.get(r["session_key"], set()):
                    continue
                uid = f"{AUDIT_UID_PREFIX}{r['session_key']}:{r['uuid']}:{model}"
                if not isinstance(v, dict):
                    continue
                # _count: values come from JSON floats; 1e300/NaN used to raise on every later ingest
                cache_write = _count(v.get("cacheCreationInputTokens"))  # no 5m/1h split: counts as 5m (§6.5)
                wanted[uid] = (uid, "cowork_local", "cowork", r["session_key"], None, r["ts"], base, model, None,
                               "unknown", _count(v.get("inputTokens")), _count(v.get("outputTokens")),
                               cache_write, 0, _count(v.get("cacheReadInputTokens")), 0,
                               _count(v.get("webSearchRequests")), 0, None, None, 0, 0, 0, None, None)
        existing = {row[0] for row in self.conn.execute("SELECT uid FROM usage WHERE uid LIKE ?",
                                                         (AUDIT_UID_PREFIX + "%",))}
        stale = existing - set(wanted)
        self.conn.executemany("DELETE FROM usage WHERE uid = ?", [(u,) for u in stale])
        new = [row for uid, row in wanted.items() if uid not in existing]
        self.conn.executemany(
            f"INSERT INTO usage ({', '.join(_USAGE_COLUMNS)}) VALUES ({', '.join('?' for _ in _USAGE_COLUMNS)})", new)
        return len(new)

    def counts(self) -> dict[str, int]:
        tables = ("usage", "activity", "sessions", "projects", "source_files", "cost_state")
        return {t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
