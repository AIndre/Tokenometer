"""Aggregate export for the HTML report (Pflichtenheft §8 "Technik", P4.2).

The report filters in the browser, so it needs rows it can add up, not finished tables:

- facts: one row per local day x hour x session x project x category x model x effort x effort origin
  with record count, token sums, estimated cost and cost without cache (no raw records, no text).
- time:  active segments of every session, cut at local hour boundaries, as millisecond offsets from
  the local midnight of their day. Active time = sum of pieces; presence time = union of the pieces
  of the selected sessions per day. Pieces are cut at local midnight, so a date filter is exact.

Time follows the command line (query.Analyzer): the sessions that have at least one matching record
count with all their active time inside the date range (§6.6). `select()` below is the Python twin
of `select()` in output/report/model.js; tests compare both with the CLI (A4.2).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any, Iterable

from tokenometer import __version__
from tokenometer.analysis.plan import plan_usage_summary
from tokenometer.config import DEFAULTS
from tokenometer.analysis.costcheck import COMPACTION_OUTPUT_TOKENS
from tokenometer.analysis.query import Analyzer, Filters, week_key
from tokenometer.analysis.subscription import month_metrics
from tokenometer.analysis.timing import parse_ts
from tokenometer.analysis.tz import LocalTimezone

FORMAT = 1
CATEGORIES = ("code", "cowork", "chat")
# column order of a fact row; the browser reads the names from the JSON
FACT_KEYS = ("day", "hour", "session", "project", "category", "model", "effort", "effort_source")
FACT_SUMS = ("records", "input", "output", "cache_write_5m", "cache_write_1h", "cache_read", "thinking",
             "web_search", "cost_usd", "cost_no_cache_usd", "no_price_records",
             "estimated_records", "estimated_tokens")  # S7: chat export, tokens estimated (§6.8, A6.2); S17 also
# Claude Code compactions (Frage 30) - the chat part is the category "chat"
TIME_KEYS = ("day", "hour", "session", "start_ms", "end_ms")
_TOKEN_SUMS = ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read")


def _day_start(d: date, tz: tzinfo) -> datetime:
    return datetime.combine(d, time(0), tz).astimezone(timezone.utc)


def split_pieces(segments: Iterable[tuple[datetime, datetime]], tz: tzinfo):
    """Yield (local date, local hour, start offset ms, end offset ms) per piece of each segment.

    Offsets are counted from the local midnight of the piece's day, in real (UTC) milliseconds, so
    days with a DST change (23 or 25 hours) stay exact.
    """
    utc = timezone.utc
    for start, end in segments:
        cur, stop = start.astimezone(utc), end.astimezone(utc)
        while cur < stop:
            local = cur.astimezone(tz)
            day = local.date()
            day_start = _day_start(day, tz)
            next_hour = _next_hour_utc(cur, local)
            piece_end = min(stop, next_hour, _day_start(day + timedelta(days=1), tz))
            if piece_end <= cur:  # never step backwards, whatever a time zone reports
                piece_end = min(stop, next_hour)
            yield (day, local.hour, round((cur - day_start).total_seconds() * 1000),
                   round((piece_end - day_start).total_seconds() * 1000))
            cur = piece_end


def _next_hour_utc(cur_utc: datetime, local: datetime) -> datetime:
    """Start of the next local hour, computed from UTC: cur minus the local minutes and seconds plus one hour.

    Session 11: local.replace(minute=0).astimezone(utc) went through the time zone again; in the repeated hour of
    the autumn DST change a C library that picks the summer offset made that an hour earlier than `cur`, and the
    loop stepped backwards forever (report hang on macOS/Linux with the default system time zone).
    """
    return cur_utc - timedelta(minutes=local.minute, seconds=local.second,
                               microseconds=local.microsecond) + timedelta(hours=1)


class _Index:
    """Value -> position in a list, in order of first appearance."""

    def __init__(self):
        self.items: list[Any] = []
        self._pos: dict[Any, int] = {}

    def __call__(self, value: Any) -> int:
        pos = self._pos.get(value)
        if pos is None:
            pos = self._pos[value] = len(self.items)
            self.items.append(value)
        return pos


def build_aggregate(analyzer: Analyzer, config: dict[str, Any], now: datetime, *, show_hidden: bool = False,
                    lang: str = "en") -> dict[str, Any]:
    """Everything the report needs, as plain JSON-ready data. `config` is Config.data."""
    tz = analyzer.tz
    store_titles = bool(config.get("store_titles"))
    records = analyzer.records(Filters(show_hidden=show_hidden))
    hidden_records = analyzer.hidden_skipped

    days, sessions, projects = _Index(), _Index(), _Index()
    models, efforts, sources = _Index(), _Index(), _Index()
    facts: dict[tuple, list] = {}
    no_price_total = 0
    estimated_total = 0
    for rec in records:
        local = parse_ts(rec["ts"]).astimezone(tz)
        key = (days(rec["local_date"]), local.hour, sessions(rec["session_key"]), projects(rec["project_key"] or "-"),
               CATEGORIES.index(rec["category"]) if rec["category"] in CATEGORIES else _extra_category(rec),
               models(rec["model"]), efforts(rec["effort"] or "unknown"), sources(rec["effort_source"] or "unknown"))
        row = facts.get(key)
        if row is None:
            row = facts[key] = [0] * 8 + [0.0, 0.0, 0, 0, 0]
        row[0] += 1
        for i, name in enumerate(_TOKEN_SUMS, start=1):
            row[i] += rec[name]
        row[6] += rec["thinking"]
        row[7] += rec["web_search"]
        if rec.get("estimated"):
            row[11] += 1
            row[12] += sum(rec[name] for name in _TOKEN_SUMS)
            estimated_total += 1
        prices = analyzer.prices
        cost = prices.cost(rec["model"], input=rec["input"], output=rec["output"], cache_write_5m=rec["cache_write_5m"],
                           cache_write_1h=rec["cache_write_1h"], cache_read=rec["cache_read"],
                           web_search=rec["web_search"], speed=rec["speed"])
        if cost.usd is None:
            row[10] += 1
            no_price_total += 1
            continue
        # without prompt caching every cached token would have been plain input (§8 Cache-Ersparnis)
        plain = prices.cost(rec["model"], input=rec["input"] + rec["cache_write_5m"] + rec["cache_write_1h"]
                            + rec["cache_read"], output=rec["output"], web_search=rec["web_search"], speed=rec["speed"])
        row[8] += cost.usd
        row[9] += plain.usd if plain.usd is not None else cost.usd

    # active time of every session that has records (hidden-only sessions have none here)
    session_keys = list(sessions.items)
    pieces = []
    for skey, segs in analyzer.session_segments(set(session_keys)).items():
        s_idx = sessions(skey)
        for day, hour, a, b in split_pieces(segs, tz):
            if b > a:
                pieces.append([days(day), hour, s_idx, a, b])

    # days in calendar order; remap indices
    order = sorted(range(len(days.items)), key=lambda i: days.items[i])
    remap = {old: new for new, old in enumerate(order)}
    day_list = [days.items[i] for i in order]
    fact_rows = []
    for key, sums in facts.items():
        sums[8] = round(sums[8], 6)
        sums[9] = round(sums[9], 6)
        fact_rows.append([remap[key[0]], *key[1:], *sums])
    fact_rows.sort(key=lambda r: (r[0], r[1], r[2]))
    for p in pieces:
        p[0] = remap[p[0]]
    pieces.sort(key=lambda p: (p[0], p[3], p[4]))  # per day by start: the union is one linear pass

    sessions_out = []
    for skey in session_keys:
        s = analyzer._sessions.get(skey)
        pkey = (s["project_key"] if s is not None else None) or "-"
        title = s["title"] if (s is not None and store_titles and s["title"]) else None
        sessions_out.append([projects(pkey), CATEGORIES.index(s["category"]) if s is not None and s["category"] in CATEGORIES else 0,
                             skey.split(":", 1)[-1][:8], title])
    projects_out = [[k, analyzer.project_label(k) if k != "-" else "-", analyzer.project_tag(k) if k != "-" else None]
                    for k in projects.items]

    agg: dict[str, Any] = {
        "format": FORMAT,
        "meta": {
            "tool": "tokenometer", "version": __version__,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timezone": _tz_name(tz), "lang": lang,
            "currency": config.get("currency") or "USD", "usd_rate": float(config.get("usd_rate") or 1.0),
            "prices": {"source": analyzer.prices.source, "as_of": analyzer.prices.as_of},
            "timing": {"idle_user_minutes": analyzer.timing.user_minutes,
                       "idle_work_minutes": analyzer.timing.work_minutes},
            "store_titles": store_titles, "show_hidden": show_hidden, "hidden_records": hidden_records,
            "anonymous_share": config.get("anonymous_share") is not False,
            "share_name": config.get("share_name") or "",
            "week_start": analyzer.week_start,
            "no_price_records": no_price_total, "records": len(records),
            "estimated_records": estimated_total,
            "chat_chars_per_token": float(config.get("chat_chars_per_token") or DEFAULTS["chat_chars_per_token"]),
            "chat_idle_minutes": analyzer.timing.chat_minutes,
            "compaction_output_tokens": COMPACTION_OUTPUT_TOKENS,  # Frage 30: assumed output per compaction
            "first_ts": min((r["ts"] for r in records), default=None),
            "last_ts": max((r["ts"] for r in records), default=None),
        },
        "dims": {
            "days": [[d.isoformat(), week_key(d, analyzer.week_start), f"{d.year}-{d.month:02d}", d.weekday()]
                     for d in day_list],
            "projects": projects_out,
            "sessions": sessions_out,
            "categories": list(CATEGORIES),
            "models": models.items,
            "efforts": efforts.items,
            "effort_sources": sources.items,
        },
        "fact_fields": list(FACT_KEYS + FACT_SUMS),
        "facts": fact_rows,
        "time_fields": list(TIME_KEYS),
        "time": pieces,
    }
    months = select(agg, by="month")["rows"]
    agg["subscription"] = month_metrics(months, config, now, tz)
    agg["plan"] = plan_usage_summary(analyzer.store, now, tz, "day")
    return agg


def _extra_category(rec: dict[str, Any]) -> int:
    raise ValueError(f"unknown category {rec['category']!r}")


def _tz_name(tz: tzinfo) -> str:
    if isinstance(tz, LocalTimezone):  # its repr "LocalTimezone()" reached the report footer (session 11)
        return datetime.now(tz).tzname() or "local"
    name = getattr(tz, "key", None) or str(tz)
    if name.startswith("<"):  # LocalTimezone and friends
        name = datetime.now(tz).tzname() or "local"
    return name


# -- the Python twin of model.js select() ------------------------------------------------------
def select(agg: dict[str, Any], *, since: str | None = None, until: str | None = None,
           category: str | None = None, projects: set[int] | None = None, sessions: set[int] | None = None,
           models: set[int] | None = None, effort: str | None = None, by: str = "day") -> dict[str, Any]:
    """Sums for one filter, grouped by day/week/month, like `Analyzer.summarize` (A4.2 reference).

    since/until: ISO dates (inclusive); projects/sessions/models: sets of indices into dims.
    """
    dims = agg["dims"]
    col = {"day": 0, "week": 1, "month": 2}[by]
    day_ok = [(since is None or d[0] >= since) and (until is None or d[0] <= until) for d in dims["days"]]
    # unknown category: nothing matches (like model.js); index() raised ValueError before session 11
    cat = (dims["categories"].index(category) if category in dims["categories"] else -1) if category else None
    eff = dims["efforts"].index(effort) if effort in dims["efforts"] else (-1 if effort else None)
    rows: dict[str, dict[str, Any]] = {}
    total = _empty()
    chosen: set[int] = set()
    for f in agg["facts"]:
        day, _hour, sess, proj, c, model, e = f[:7]
        if not day_ok[day] or (cat is not None and c != cat) or (eff is not None and e != eff):
            continue
        if (projects is not None and proj not in projects) or (sessions is not None and sess not in sessions):
            continue
        if models is not None and model not in models:
            continue
        key = dims["days"][day][col]
        for target in (rows.setdefault(key, _empty()), total):
            _add(target, f)
        chosen.add(sess)
    # time: all pieces of the chosen sessions inside the date range
    active: dict[str, float] = defaultdict(float)
    presence: dict[str, float] = defaultdict(float)
    cur_day, run_start, run_end = None, 0, 0
    for p in agg["time"]:
        day, _hour, sess, a, b = p
        if not day_ok[day] or sess not in chosen:
            continue
        key = dims["days"][day][col]
        active[key] += (b - a) / 1000
        if day != cur_day or a > run_end:
            if cur_day is not None:
                presence[dims["days"][cur_day][col]] += (run_end - run_start) / 1000
            cur_day, run_start, run_end = day, a, b
        elif b > run_end:
            run_end = b
    if cur_day is not None:
        presence[dims["days"][cur_day][col]] += (run_end - run_start) / 1000
    for key, row in rows.items():
        row["active_seconds"] = active.get(key, 0.0)
        row["presence_seconds"] = presence.get(key, 0.0)
    total["active_seconds"] = sum(active.values())
    total["presence_seconds"] = sum(presence.values())
    out_rows = []
    for key in sorted(rows):
        r = rows[key]
        r["key"] = key
        out_rows.append(_finish(r))
    return {"rows": out_rows, "total": _finish(total)}


def _empty() -> dict[str, Any]:
    return {**{k: 0 for k in FACT_SUMS}, "cost_usd": 0.0, "cost_no_cache_usd": 0.0, "sessions": set()}


def _add(target: dict[str, Any], f: list) -> None:
    for i, name in enumerate(FACT_SUMS, start=len(FACT_KEYS)):
        target[name] += f[i]
    target["sessions"].add(f[2])


def _finish(r: dict[str, Any]) -> dict[str, Any]:
    r["sessions"] = len(r["sessions"])
    r["total_tokens"] = sum(r[k] for k in _TOKEN_SUMS)
    r["cost_usd"] = round(r["cost_usd"], 6)
    r["cost_no_cache_usd"] = round(r["cost_no_cache_usd"], 6)
    return r
