"""Plan utilization from stored measurements (Pflichtenheft §6.7 "Plan-Auslastung", §6.8.4, P6.3).

Lights for the real utilization: green < 50 %, yellow 50-80 %, red > 80 %. The 5-hour value of a
sample older than five hours (and the weekly value older than seven days) says nothing about now;
it is reported as "stale" and gets no light.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, tzinfo
from typing import Any

from tokenometer.analysis.timing import parse_ts
from tokenometer.store.db import Store

FIVE_HOURS = timedelta(hours=5)
SEVEN_DAYS = timedelta(days=7)


def plan_light(percent: float | None) -> str | None:
    if percent is None:
        return None
    if percent < 50:
        return "green"
    if percent <= 80:
        return "yellow"
    return "red"


def plan_usage_summary(store: Store, now: datetime, tz: tzinfo, by: str | None = None,
                       since=None, until=None, week_start: str = "monday") -> dict[str, Any] | None:
    """None if there are no measurements. Otherwise the newest sample per account and, with `by`
    (day/week/month), the highest values per period in the local time zone."""
    rows = store.conn.execute(
        "SELECT org_hash, t, five_hour, seven_day, extra, resets_five_hour, resets_seven_day, source "
        "FROM plan_usage ORDER BY t").fetchall()
    if not rows:
        return None
    from tokenometer.analysis.query import bucket_key  # local import: query imports a lot

    accounts: dict[str, Any] = {}
    periods: dict[str, dict[str, Any]] = defaultdict(lambda: {"samples": 0, "max_five_hour": None, "max_seven_day": None})
    for r in rows:
        accounts[r["org_hash"]] = r  # ordered by t: the last one wins
        local = parse_ts(r["t"]).astimezone(tz)
        if (since and local.date() < since) or (until and local.date() > until):
            continue
        if by:
            p = periods[bucket_key(by, local.date(), week_start)]
            p["samples"] += 1
            for col, key in (("five_hour", "max_five_hour"), ("seven_day", "max_seven_day")):
                if r[col] is not None and (p[key] is None or r[col] > p[key]):
                    p[key] = r[col]
    # accounts without a sample in the last seven days (e.g. Cowork audit lines up to 10.09.) say nothing
    # about now; show them only if no account is current
    newest_first = sorted(accounts.values(), key=lambda x: x["t"], reverse=True)
    current = [r for r in newest_first if now - parse_ts(r["t"]) <= SEVEN_DAYS] or newest_first[:1]
    latest = []
    for index, r in enumerate(current):
        age = now - parse_ts(r["t"])
        five_stale = age > FIVE_HOURS
        week_stale = age > SEVEN_DAYS
        latest.append({
            "account": index + 1,  # never the org id
            "t": r["t"],
            "age_hours": round(age.total_seconds() / 3600, 3),
            "five_hour": r["five_hour"], "seven_day": r["seven_day"], "extra": r["extra"],
            "five_hour_stale": five_stale, "seven_day_stale": week_stale,
            "five_hour_light": None if five_stale else plan_light(r["five_hour"]),
            "seven_day_light": None if week_stale else plan_light(r["seven_day"]),
            "resets_five_hour": r["resets_five_hour"], "resets_seven_day": r["resets_seven_day"],
            "source": r["source"],
        })
    return {
        "samples": len(rows),
        "accounts": len(accounts),
        "first_t": rows[0]["t"],
        "last_t": rows[-1]["t"],
        "latest": latest,
        "periods": [{"key": k, **v} for k, v in sorted(periods.items())] if by else None,
        "assumed_meaning": True,  # fh/sd = 5-hour/weekly window: interpretation, not documented (M2 §3)
    }
