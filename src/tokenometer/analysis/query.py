"""Grouping, filtering, costs and time per group (Pflichtenheft §6.3-6.7, P1.6).

Time attribution: active time belongs to the session's project/category (where the session was
started). Tokens belong to the project of the individual line. Grouping by model or effort has
no time, because one session mixes models.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import astuple, dataclass, field, replace
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from tokenometer.analysis.timing import (
    Segment,
    active_segments_typed,
    parse_ts,
    presence_time,
    segments_duration,
    split_by_bucket,
    union_segments,
)
from tokenometer.analysis.effort import EffortResolver, project_setting
from tokenometer.models import TOKEN_FIELDS
from tokenometer.pricing.prices import PriceTable
from tokenometer.store.db import Store

_NUMBER_PREFIX = re.compile(r"^[\d.]+[_ -]")
GROUPS = ("day", "week", "month", "project", "label", "session", "model", "effort", "category")
_TIME_GROUPS = {"day", "week", "month", "project", "label", "session", "category"}


@dataclass
class Filters:
    since: date | None = None  # local date, inclusive
    until: date | None = None  # local date, inclusive
    category: str | None = None
    project: str | None = None  # substring of project key or display name, case-insensitive
    model: str | None = None  # substring
    effort: str | None = None  # exact; "unknown" matches missing
    project_key: str | None = None  # exact project key (used by `project <name>` after resolving)
    label: str | None = None  # exact Etikett (exports from the report, filter "l:<tag>")
    session_key: str | None = None  # exact session (exports from the report)
    show_hidden: bool = False  # include projects listed in config.hidden_projects (P3.3)

    def as_dict(self) -> dict[str, Any]:
        return {
            "since": self.since.isoformat() if self.since else None,
            "until": self.until.isoformat() if self.until else None,
            "category": self.category,
            "project": self.project,
            "model": self.model,
            "effort": self.effort,
            "show_hidden": self.show_hidden,
        }


@dataclass
class TimingSettings:
    user_minutes: float = 5
    work_minutes: float = 15
    chat_minutes: float = 15  # chat: one threshold for every gap, the time is estimated (§6.8.3)


@dataclass
class Row:
    key: str
    label: str
    records: int = 0
    tokens: dict[str, int] = field(default_factory=lambda: {f: 0 for f in TOKEN_FIELDS})
    thinking: int = 0
    cost_usd: float = 0.0
    no_price_records: int = 0
    sessions: set[str] = field(default_factory=set)
    models: set[str] = field(default_factory=set)
    first_ts: str | None = None
    last_ts: str | None = None
    active_seconds: float | None = None
    presence_seconds: float | None = None
    estimated_records: int = 0  # records with estimated tokens (chat export §6.8, compactions Frage 30)
    estimated_tokens: int = 0  # their part of total_tokens
    chat_estimated_records: int = 0  # the chat export's part of them (the rest: compactions)
    chat_estimated_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return sum(self.tokens.values())

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "first_ts": self.first_ts,
            "last_ts": self.last_ts,
            "records": self.records,
            **self.tokens,
            "total_tokens": self.total_tokens,
            "thinking": self.thinking,
            "cost_usd": round(self.cost_usd, 6),
            "no_price_records": self.no_price_records,
            "sessions": len(self.sessions),
            "models": sorted(self.models),
            "active_seconds": None if self.active_seconds is None else round(self.active_seconds, 3),
            "presence_seconds": None if self.presence_seconds is None else round(self.presence_seconds, 3),
            "estimated_records": self.estimated_records,
            "estimated_tokens": self.estimated_tokens,
            "chat_estimated_records": self.chat_estimated_records,
            "chat_estimated_tokens": self.chat_estimated_tokens,
        }


def estimated_parts(row: dict[str, Any]) -> tuple[int, int, int]:
    """(chat records, compaction records, compaction tokens) of a Row dict's estimated part: everything
    estimated outside the chat category is a Claude Code compaction (Frage 30)."""
    chat = row.get("chat_estimated_records", 0)
    return (chat, row.get("estimated_records", 0) - chat,
            row.get("estimated_tokens", 0) - row.get("chat_estimated_tokens", 0))


def local_date(ts: str, tz: tzinfo) -> date:
    return parse_ts(ts).astimezone(tz).date()


def week_key(d: date, week_start: str = "monday") -> str:
    """ISO week "YYYY-Www". With week_start "sunday" a week runs Sunday-Saturday: the Sunday belongs to the
    week of the following Monday and carries its number (config week_start; same rule in the report)."""
    if week_start == "sunday":
        d = d + timedelta(days=1)
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


def bucket_key(by: str, d: date, week_start: str = "monday") -> str:
    if by == "day":
        return d.isoformat()
    if by == "week":
        return week_key(d, week_start)
    return f"{d.year}-{d.month:02d}"


class Analyzer:
    """effort: resolver for §6.4 stages 2-5 (None = stored values only).
    labels / hidden: config.project_labels and config.hidden_projects (P3.3); keys may be the
    project key, the folder path or the folder name."""

    def __init__(self, store: Store, prices: PriceTable, tz: tzinfo, timing: TimingSettings | None = None,
                 effort: EffortResolver | None = None, labels: dict[str, Any] | None = None,
                 hidden: list[str] | None = None, week_start: str = "monday"):
        self.store = store
        self.week_start = "sunday" if week_start == "sunday" else "monday"
        self.prices = prices
        self.tz = tz
        self.timing = timing or TimingSettings()
        self.effort = effort
        hidden_map = {h: True for h in (hidden or []) if isinstance(h, str)}
        self._project_names: dict[str, str] = {}
        self._project_labels: dict[str, str] = {}  # Etikett per project (§6.3 no. 6)
        self.project_paths: dict[str, str | None] = {}
        self.hidden_keys: set[str] = set()
        for r in store.conn.execute("SELECT project_key, display_name, path, label, hidden FROM projects"):
            key = r["project_key"]
            self._project_names[key] = r["display_name"] or key
            self.project_paths[key] = r["path"]
            tag = project_setting(labels or {}, key, r["path"])
            tag = tag.strip() if isinstance(tag, str) and tag.strip() else r["label"]
            if tag:
                self._project_labels[key] = tag
            if r["hidden"] or project_setting(hidden_map, key, r["path"]):
                self.hidden_keys.add(key)
        self._sessions = {r["session_key"]: r for r in store.conn.execute("SELECT * FROM sessions")}
        self.hidden_skipped = 0  # records left out by the last records() call
        # one analyzer serves one command or one request: several summaries of the same filters (exports)
        # reuse the records and the active-time segments instead of reading them again
        self._records_cache: dict[tuple, tuple[list[dict[str, Any]], int]] = {}
        self._segments_cache: dict[str, list[Segment] | None] = {}  # None = session has no activity events

    # -- records ---------------------------------------------------------------------------
    def records(self, f: Filters) -> list[dict[str, Any]]:
        key = astuple(f)
        hit = self._records_cache.get(key)
        if hit is not None:
            self.hidden_skipped = hit[1]
            return list(hit[0])
        out = self._read_records(f)
        self._records_cache[key] = (out, self.hidden_skipped)
        return list(out)

    def _read_records(self, f: Filters) -> list[dict[str, Any]]:
        sql = "SELECT * FROM usage WHERE 1=1"
        args: list[Any] = []
        if f.category:
            sql += " AND category = ?"
            args.append(f.category)
        if f.project_key:
            sql += " AND project_key = ?"
            args.append(f.project_key)
        if f.session_key:
            sql += " AND session_key = ?"
            args.append(f.session_key)
        if f.model:
            sql += " AND model LIKE ?"
            args.append(f"%{f.model}%")
        # coarse date filter in SQL (+-1 day for time zones), exact check in Python
        if f.since:
            sql += " AND ts >= ?"
            args.append((f.since - timedelta(days=1)).isoformat())
        if f.until:
            sql += " AND ts < ?"
            args.append((f.until + timedelta(days=2)).isoformat())
        out = []
        needle = f.project.lower() if f.project else None
        self.hidden_skipped = 0
        for row in self.store.conn.execute(sql, args):
            rec = dict(row)
            d = local_date(rec["ts"], self.tz)
            if (f.since and d < f.since) or (f.until and d > f.until):
                continue
            if self.effort is not None:
                rec["effort"], rec["effort_source"] = self.effort.resolve(rec)
            if f.effort and (rec["effort"] or "unknown") != f.effort:
                continue
            if needle and not any(needle in text.lower() for text in (
                    rec["project_key"] or "", self.project_label(rec["project_key"]),
                    self._project_labels.get(rec["project_key"]) or "")):
                continue  # "--project" also filters by Etikett (§6.3 no. 6)
            if f.label is not None and self._project_labels.get(rec["project_key"]) != f.label:
                continue
            if rec["project_key"] in self.hidden_keys and not f.show_hidden and f.project_key != rec["project_key"]:
                self.hidden_skipped += 1
                continue
            rec["local_date"] = d
            out.append(rec)
        return out

    def session_info(self, session_key: str) -> tuple[str | None, str]:
        """(project key, short name) of a session; the name is the stored title (only with
        store_titles, R-DS-2) or the first 8 characters of the session ID."""
        s = self._sessions.get(session_key)
        title = s["title"] if s is not None and s["title"] else session_key.split(":", 1)[-1][:8]
        return (s["project_key"] if s is not None else None), title

    def project_tag(self, key: str | None) -> str | None:
        """Etikett from config.project_labels (or the database), None if there is none."""
        return self._project_labels.get(key) if key else None

    def project_label(self, key: str | None) -> str:
        if not key:
            return "-"
        return self._project_names.get(key, key)

    # -- projects --------------------------------------------------------------------------
    def find_projects(self, name: str) -> list[tuple[str, str]]:
        """Projects with usage whose key or display name contains `name` (case-insensitive).

        An exact name or key match wins over substring matches, so `project app` is not
        ambiguous just because `app-old` also exists.
        """
        needle = name.strip().lower()
        used = [r[0] for r in self.store.conn.execute("SELECT DISTINCT project_key FROM usage WHERE project_key IS NOT NULL")]
        hits = [(k, self.project_label(k)) for k in used if needle in k.lower() or needle in self.project_label(k).lower()]
        for same in (
            lambda h: h[0].lower() == needle or h[1].lower() == needle,
            # numbered folders like "3.1_web-shop" are found by "web-shop"
            lambda h: _NUMBER_PREFIX.sub("", h[1]).lower() == needle,
        ):
            exact = [h for h in hits if same(h)]
            if len(exact) == 1:
                return exact
        return sorted(hits, key=lambda h: h[1].lower())

    def project_detail(self, key: str, f: Filters | None = None) -> dict[str, Any]:
        """One project: totals, months, models, effort (stable JSON for the Großprojekte skill)."""
        f = replace(f or Filters(), project=None, project_key=key)
        total = self.summarize("project", f)["total"]
        path_row = self.store.conn.execute("SELECT path FROM projects WHERE project_key = ?", (key,)).fetchone()
        return {
            "project_key": key,
            "label": self.project_label(key),
            "project_label": self.project_tag(key),
            "path": path_row[0] if path_row else None,
            "total": total,
            "months": self.summarize("month", f)["rows"],
            "models": self.summarize("model", f)["rows"],
            "efforts": self.summarize("effort", f)["rows"],
            "effort_sources": self.effort_sources(f),
        }

    def effort_sources(self, f: Filters | None = None) -> dict[str, int]:
        """Records per effort origin (log, note, config, default, unknown), §6.4."""
        counts: dict[str, int] = defaultdict(int)
        for rec in self.records(f or Filters()):
            counts[rec["effort_source"] or "unknown"] += 1
        return dict(sorted(counts.items()))

    # -- time ------------------------------------------------------------------------------
    def session_segments(self, session_keys: set[str]) -> dict[str, list[Segment]]:
        missing = {k for k in session_keys if k not in self._segments_cache}
        if missing:
            user = timedelta(minutes=self.timing.user_minutes)
            work = timedelta(minutes=self.timing.work_minutes)
            events: dict[str, list[tuple[datetime, bool]]] = defaultdict(list)
            for row in self.store.conn.execute("SELECT session_key, ts, kind FROM activity"):
                if row[0] in missing:
                    events[row[0]].append((parse_ts(row[1]), row[2] == "turn_end"))
            chat = timedelta(minutes=self.timing.chat_minutes)
            for k in missing:
                s = self._sessions.get(k)
                if k not in events:
                    self._segments_cache[k] = None
                elif s is not None and s["category"] == "chat":
                    self._segments_cache[k] = active_segments_typed(events[k], chat, chat)
                else:
                    self._segments_cache[k] = active_segments_typed(events[k], user, work)
        return {k: v for k in session_keys if (v := self._segments_cache[k]) is not None}

    def _clip(self, segments: list[Segment], f: Filters) -> list[Segment]:
        if not (f.since or f.until):
            return segments
        lo = datetime.combine(f.since, datetime.min.time(), self.tz) if f.since else None
        hi = datetime.combine(f.until + timedelta(days=1), datetime.min.time(), self.tz) if f.until else None
        out = []
        for a, b in segments:
            if lo and b <= lo or hi and a >= hi:
                continue
            out.append((max(a, lo) if lo else a, min(b, hi) if hi else b))
        return out

    # -- summary ---------------------------------------------------------------------------
    def summarize(self, by: str, f: Filters | None = None) -> dict[str, Any]:
        if by not in GROUPS:
            raise ValueError(f"unknown grouping {by!r}")
        f = f or Filters()
        records = self.records(f)
        hidden_skipped = self.hidden_skipped
        rows: dict[str, Row] = {}
        total = Row("total", "total")
        for rec in records:
            key, label = self._group(by, rec)
            row = rows.get(key)
            if row is None:
                row = rows[key] = Row(key, label)
            for target in (row, total):
                self._add(target, rec)

        if by in _TIME_GROUPS:
            self._add_time(by, rows, total, {r["session_key"] for r in records}, f)
        else:
            self._add_time("total", {}, total, {r["session_key"] for r in records}, f)

        if by in ("day", "week", "month"):
            ordered = sorted(rows.values(), key=lambda r: r.key)
        elif by == "session":
            ordered = sorted(rows.values(), key=lambda r: r.last_ts or "", reverse=True)  # newest first
        else:
            ordered = sorted(rows.values(), key=lambda r: -r.total_tokens)
        out_rows = [r.as_dict() for r in ordered]
        if by == "project":
            for r in out_rows:
                r["project_label"] = self.project_tag(r["key"])
        return {
            "group_by": by,
            "rows": out_rows,
            "total": total.as_dict(),
            "prices": {"source": self.prices.source, "as_of": self.prices.as_of},
            "timing": {"idle_user_minutes": self.timing.user_minutes, "idle_work_minutes": self.timing.work_minutes},
            "hidden_records": hidden_skipped,
        }

    def _group(self, by: str, rec: dict[str, Any]) -> tuple[str, str]:
        if by in ("day", "week", "month"):
            k = bucket_key(by, rec["local_date"], self.week_start)
            return k, k
        if by == "project":
            k = rec["project_key"] or "-"
            return k, self.project_label(rec["project_key"])
        if by == "label":
            return self._label_group(rec["project_key"])
        if by == "session":
            s = self._sessions.get(rec["session_key"])
            title = s["title"] if s is not None and s["title"] else rec["session_key"].split(":", 1)[-1][:8]
            return rec["session_key"], f"{self.project_label(s['project_key'] if s is not None else None)} · {title}"
        if by == "model":
            return rec["model"], rec["model"]
        if by == "effort":
            k = rec["effort"] or "unknown"
            return k, k
        return rec["category"], rec["category"]

    def _label_group(self, key: str | None) -> tuple[str, str]:
        """Projects with the same Etikett form one group; projects without one stay alone."""
        tag = self.project_tag(key)
        if tag:
            return "label:" + tag, tag
        return key or "-", self.project_label(key)

    def _add(self, row: Row, rec: dict[str, Any]) -> None:
        row.records += 1
        for name in TOKEN_FIELDS:
            row.tokens[name] += rec[name]
        row.thinking += rec["thinking"]
        if rec.get("estimated"):
            est = sum(rec[name] for name in TOKEN_FIELDS)
            row.estimated_records += 1
            row.estimated_tokens += est
            if rec["category"] == "chat":
                row.chat_estimated_records += 1
                row.chat_estimated_tokens += est
        row.sessions.add(rec["session_key"])
        row.models.add(rec["model"])
        ts = rec["ts"]
        if row.first_ts is None or ts < row.first_ts:
            row.first_ts = ts
        if row.last_ts is None or ts > row.last_ts:
            row.last_ts = ts
        cost =self.prices.cost(
            rec["model"], input=rec["input"], output=rec["output"], cache_write_5m=rec["cache_write_5m"],
            cache_write_1h=rec["cache_write_1h"], cache_read=rec["cache_read"], web_search=rec["web_search"],
            speed=rec["speed"],
        )
        if cost.usd is None:
            row.no_price_records += 1
        else:
            row.cost_usd += cost.usd

    def _add_time(self, by: str, rows: dict[str, Row], total: Row, session_keys: set[str], f: Filters) -> None:
        segs = {k: self._clip(v, f) for k, v in self.session_segments(session_keys).items()}
        all_segments = [s for v in segs.values() for s in v]
        total.active_seconds = sum(segments_duration(v).total_seconds() for v in segs.values())
        total.presence_seconds = presence_time(all_segments).total_seconds()
        if by in ("day", "week", "month"):
            active: dict[str, float] = defaultdict(float)
            for v in segs.values():
                for day, dur in split_by_bucket(v, self.tz, "day").items():
                    active[bucket_key(by, day.date(), self.week_start)] += dur.total_seconds()
            presence: dict[str, float] = defaultdict(float)
            for day, dur in split_by_bucket(union_segments(all_segments), self.tz, "day").items():
                presence[bucket_key(by, day.date(), self.week_start)] += dur.total_seconds()
            for key, row in rows.items():
                row.active_seconds = active.get(key, 0.0)
                row.presence_seconds = presence.get(key, 0.0)
            return
        if by in ("project", "label", "category", "session"):
            grouped: dict[str, list[Segment]] = defaultdict(list)
            active2: dict[str, float] = defaultdict(float)
            for skey, v in segs.items():
                s = self._sessions.get(skey)
                if by == "session":
                    key = skey
                elif by == "project":
                    key = (s["project_key"] if s is not None else None) or "-"
                elif by == "label":
                    key = self._label_group(s["project_key"] if s is not None else None)[0]
                else:
                    key = s["category"] if s is not None else "-"
                grouped[key].extend(v)
                active2[key] += segments_duration(v).total_seconds()
            for key, row in rows.items():
                row.active_seconds = active2.get(key, 0.0)
                row.presence_seconds = presence_time(grouped.get(key, [])).total_seconds()
