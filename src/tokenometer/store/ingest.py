"""Incremental ingest (Pflichtenheft §3.3, A1.4, A1.7)."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from tokenometer.sources.base import Source
from tokenometer.store.db import Store

COMMIT_EVERY_FILES = 50


@dataclass
class IngestStats:
    files_seen: int = 0
    files_read: int = 0
    files_skipped: int = 0
    files_missing: int = 0
    lines: int = 0
    broken_lines: int = 0
    dropped: int = 0
    usage_changes: int = 0
    events_new: int = 0
    plan_samples_new: int = 0
    audit_results_new: int = 0
    background_records_new: int = 0
    files_failed: int = 0
    # (source, file, error type) - never the message text: it could quote file content (R-DS-1)
    failures: list[tuple[str, str, str]] = field(default_factory=list)
    seconds: float = 0.0
    per_source: dict[str, int] = field(default_factory=dict)


def ingest(store: Store, sources: Iterable[Source], progress: Callable[[str, int], None] | None = None) -> IngestStats:
    """progress(source_name, files_read_so_far) is called every COMMIT_EVERY_FILES files."""
    stats = IngestStats()
    started = time.perf_counter()
    for source in sources:
        present: list[str] = []
        pending = 0
        for file in source.discover():
            key = str(file.path)
            present.append(key)
            stats.files_seen += 1
            state = store.file_state(key)
            offset = 0
            if state is not None and state["missing_since"] is None:
                if state["size"] == file.size and state["mtime_ns"] == file.mtime_ns:
                    stats.files_skipped += 1
                    continue
                if file.size >= (state["read_offset"] or 0):
                    offset = state["read_offset"] or 0  # appended: continue where we stopped
            # one damaged or vanished file must not stop the whole run (and with it every later run, because
            # its offset would never be saved): its writes are rolled back, it is counted, the next run retries it
            store.conn.execute("SAVEPOINT ingest_file")
            try:
                result = source.read(file, offset)
                store.upsert_projects(result.projects)
                store.upsert_sessions(result.sessions)
                changes = store.upsert_usage(result.usage)
                store.upsert_session_models({(u.session_key, u.model) for u in result.usage})
                events = store.insert_activity(result.events)
                store.upsert_cost_states(result.cost_states)
                plan = store.upsert_plan_usage(result.plan_samples)
                audit = store.upsert_audit_results(result.audit_results)
                store.save_file_state(key, source.name, file.size, file.mtime_ns, result.new_offset)
            except (OSError, ValueError, ArithmeticError, RecursionError, sqlite3.Error) as exc:
                store.conn.execute("ROLLBACK TO ingest_file")
                store.conn.execute("RELEASE ingest_file")
                stats.files_failed += 1
                stats.failures.append((source.name, key, type(exc).__name__))
                continue
            store.conn.execute("RELEASE ingest_file")
            stats.files_read += 1
            stats.lines += result.lines
            stats.broken_lines += result.broken_lines
            stats.dropped += result.dropped
            stats.usage_changes += changes
            stats.events_new += events
            stats.plan_samples_new += plan
            stats.audit_results_new += audit
            pending += 1
            if pending >= COMMIT_EVERY_FILES:
                store.commit()
                pending = 0
                if progress:
                    progress(source.name, stats.files_read)
        stats.files_missing += store.mark_missing(source.name, present)
        store.commit()
        stats.per_source[source.name] = len(present)
    resolve_subfolder_projects(store)
    stats.background_records_new = store.add_background_models()
    store.commit()
    stats.seconds = time.perf_counter() - started
    return stats


def resolve_subfolder_projects(store: Store) -> int:
    """Map cwd sub-folders onto the longest known project root (M1 §1.3 recommendation 3).

    Roots are the start directories of sessions. A usage row whose project lies below a root
    (e.g. .../3.2_crawler/crawler-cli) is counted for that root.
    """
    roots = sorted(
        {r[0] for r in store.conn.execute("SELECT DISTINCT project_key FROM sessions WHERE project_key IS NOT NULL")},
        key=len,
        reverse=True,
    )
    keys = [r[0] for r in store.conn.execute("SELECT DISTINCT project_key FROM usage WHERE project_key IS NOT NULL")]
    changed = 0
    for key in keys:
        if key in roots:
            continue
        for root in roots:
            if key.startswith(root.rstrip("/") + "/") and root.count("/") >= 2:
                store.conn.execute("UPDATE usage SET project_key = ? WHERE project_key = ?", (root, key))
                changed += 1
                break
    return changed
