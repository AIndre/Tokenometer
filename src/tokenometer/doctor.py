"""Self check (Pflichtenheft §7 `doctor`, A2.3).

Returns structured results; the CLI turns them into text via the locale files. A source that
cannot be found is reported as "not measurable" - never estimated (R-NF-7).
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tokenometer import paths
from tokenometer.analysis.costcheck import compaction_check, cost_state_check, cowork_audit_check
from tokenometer.config import Config
from tokenometer.pricing.prices import PriceTable
from tokenometer.sources import IMPLEMENTED_SOURCES, KNOWN_SOURCES, default_location, make_source
from tokenometer.sources.cowork_local import remote_sessions
from tokenometer.store.backup import list_backups
from tokenometer.store.db import Store

STALE_DAYS = 30  # Cowork: no transcript newer than this -> hint (Frage 6)

OK, WARN, FAIL, NOT_MEASURABLE = "ok", "warn", "fail", "not_measurable"
TINY_OUTPUT = 10  # tokens; main-session answers this small are 0.1 % (M1), subagent answers in old versions 58-78 %
TINY_SHARE_WARN = 0.10


def _check(check: str, status: str, **values: Any) -> dict[str, Any]:
    return {"check": check, "status": status, "values": values}


def _backup_check(config: Config, now: datetime) -> dict[str, Any]:
    """P7.1: is a backup set up, and how old is the newest one?"""
    cfg = config.get("backup")
    target = cfg.get("target")
    if not cfg.get("enabled") or not target:
        return _check("backup", WARN, state="off", target=target)
    found = list_backups(Path(target).expanduser())
    if not found:
        return _check("backup", WARN, state="none", target=target)
    newest = found[-1].taken_at
    age_h = (now - datetime.strptime(newest, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() / 3600
    late = age_h > 2 * float(cfg.get("interval_hours") or 24)
    return _check("backup", WARN if late else OK, state="late" if late else "ok", target=target, newest=newest,
                  age_hours=round(age_h, 1), count=len(found))


def run_checks(config: Config, store: Store | None, prices: PriceTable | None, tz_name: str,
               now: datetime | None = None) -> list[dict[str, Any]]:
    checks = []
    py = sys.version_info
    checks.append(_check("python", OK if py >= (3, 10) else FAIL, version=f"{py[0]}.{py[1]}.{py[2]}"))

    home = paths.data_home()
    writable = home.exists() and os.access(home, os.W_OK)
    checks.append(_check("data_home", OK if writable else FAIL, path=str(home)))
    cfg = paths.config_path()
    checks.append(_check("config", OK, path=str(cfg), exists=cfg.exists()))

    if store is None:
        checks.append(_check("database", FAIL, path=str(paths.database_path())))
    else:
        counts = store.counts()
        checks.append(_check("database", OK, path=str(paths.database_path()), schema=store.schema_version(), **counts))

    for name in KNOWN_SOURCES:
        enabled = bool(config.get(f"sources.{name}").get("enabled", True))
        if not enabled:
            checks.append(_check(f"source.{name}", WARN, state="disabled"))
        elif name not in IMPLEMENTED_SOURCES:
            checks.append(_check(f"source.{name}", NOT_MEASURABLE, state="not_implemented"))
        else:
            source = make_source(name, config)
            if not source.roots:
                checks.append(_check(f"source.{name}", NOT_MEASURABLE, state="missing", expected=default_location(name)))
                continue
            found = list(source.discover())
            newest = max((f.mtime_ns for f in found), default=None)
            newest_iso = (datetime.fromtimestamp(newest / 1e9, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                          if newest else None)
            stale = newest is None or (now or datetime.now(timezone.utc)).timestamp() - newest / 1e9 > STALE_DAYS * 86400
            if name == "cowork_local" and stale:
                # M2 §1.5: since October 2026 Cowork may run in a VM whose transcripts are not readable here
                checks.append(_check(f"source.{name}", WARN, state="stale", roots=[str(r) for r in source.roots],
                                     files=len(found), newest=newest_iso))
            else:
                checks.append(_check(f"source.{name}", OK, state="found", roots=[str(r) for r in source.roots],
                                     files=len(found), newest=newest_iso))
            if name == "cowork_local":
                # P6.7: sessions of the VM version are listed, their usage is not on this PC (M3)
                remote = remote_sessions(source.roots)
                if remote["sessions"]:
                    checks.append(_check("cowork_remote", NOT_MEASURABLE, **remote))

    if prices is not None:
        missing = []
        if store is not None:
            for model, n in store.conn.execute("SELECT model, COUNT(*) FROM usage GROUP BY model"):
                if prices.lookup(model) is None:
                    missing.append({"model": model, "records": n})
        checks.append(_check("prices", WARN if missing or prices.source == "fallback" else OK,
                             source=prices.source, as_of=prices.as_of, models_without_price=missing))

    checks.append(_check("timezone", OK, name=tz_name))
    checks.append(_backup_check(config, now or datetime.now(timezone.utc)))
    if store is not None:
        last = store.conn.execute("SELECT imported_at, export_created_at, newest_update FROM chat_imports "
                                  "ORDER BY id DESC LIMIT 1").fetchone()
        if last is None:
            checks.append(_check("chat_export", NOT_MEASURABLE, imported=False))
        else:
            conv, missing = store.conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(missing_since IS NOT NULL), 0) FROM chat_conversations").fetchone()
            checks.append(_check("chat_export", OK, imported=True, imported_at=last[0],
                                 export_time=last[1] or last[2], conversations=conv, missing=missing,
                                 chars_per_token=float(config.get("chat_chars_per_token"))))

    if store is not None:
        # Measured 05.11.2026: Claude Code up to 2.1.304 logs only the starting output count (2-10 tokens)
        # in subagent transcripts; from 2.1.309 on the final count is written. The true value is not in
        # the files, so output and cost of these answers are too low (docs/abgleich-cost-state.md).
        total, tiny = store.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(output <= ?), 0) FROM usage WHERE is_sidechain = 1", (TINY_OUTPUT,)
        ).fetchone()
        share = tiny / total if total else 0.0
        checks.append(_check("subagent_output", WARN if share > TINY_SHARE_WARN else OK,
                             subagent_records=total, tiny_output_records=tiny, share=round(share, 4)))

    if store is not None and prices is not None:
        cs = cost_state_check(store, prices)
        if cs["sessions_with_cost_state"] == 0:
            checks.append(_check("cost_state", NOT_MEASURABLE, **cs))
        else:
            # Real data 05.11.2026: 627 clean sessions -0.2 %, but resumes and restarts of the cost-state
            # counter move the sums by several percent. Per-session agreement is the robust signal.
            share = cs["matched_within_1pct"] / cs["matched_sessions"] if cs["matched_sessions"] else 0
            status = OK if share >= 0.6 else WARN
            checks.append(_check("cost_state", status, **cs))
    if store is not None:
        # Frage 30: the summarizing request of a compaction is not in the Claude Code log. Counted as an
        # estimate (config estimate_compactions, rows "compaction:<uuid>"), otherwise only reported here.
        comp = compaction_check(store, prices)
        if comp["compactions"]:
            comp.pop("by_session")
            checks.append(_check("compactions", OK if comp["counted"] else NOT_MEASURABLE, **comp))
    if store is not None and prices is not None:
        audit = cowork_audit_check(store, prices)
        if audit["sessions_with_audit"]:
            # informational: Cowork's own figure is per turn and covers what its log covers (docs/abgleich-cowork-audit.md)
            checks.append(_check("cowork_audit", OK, **audit))
    return checks
