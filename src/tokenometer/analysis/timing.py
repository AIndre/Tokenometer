"""Time measurement (Pflichtenheft §6.6, E-23).

- Active duration of a session: sum of gaps between consecutive events that are <= threshold.
- Active segments: maximal runs where every gap is <= threshold.
- Presence time: length of the union of segments across sessions (parallel work counts once).
All functions work on timezone-aware datetimes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Iterable, Sequence

Segment = tuple[datetime, datetime]


def parse_ts(value: str) -> datetime:
    """Parse '...Z' or offset ISO timestamps into aware UTC datetimes."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def active_segments(timestamps: Iterable[datetime], threshold: timedelta) -> list[Segment]:
    points = sorted(set(timestamps))
    if not points:
        return []
    segments: list[Segment] = []
    start = prev = points[0]
    for t in points[1:]:
        if t - prev > threshold:
            segments.append((start, prev))
            start = t
        prev = t
    segments.append((start, prev))
    return segments


def active_duration(timestamps: Iterable[datetime], threshold: timedelta) -> timedelta:
    return sum(((end - start) for start, end in active_segments(timestamps, threshold)), timedelta())


def active_segments_typed(
    events: Iterable[tuple[datetime, bool]], user_threshold: timedelta, work_threshold: timedelta
) -> list[Segment]:
    """Segments with two thresholds (Pflichtenheft §6.6).

    Each event is (timestamp, is_turn_end). The gap after a turn end (Claude waits for the human)
    may be at most user_threshold; any other gap (Claude or a tool is working) at most
    work_threshold. Events sharing a timestamp count as turn end only if all of them are.
    """
    merged: dict[datetime, bool] = {}
    for ts, turn_end in events:
        merged[ts] = merged.get(ts, True) and turn_end
    points = sorted(merged.items())
    if not points:
        return []
    segments: list[Segment] = []
    start, (prev, prev_end) = points[0][0], points[0]
    for ts, turn_end in points[1:]:
        limit = user_threshold if prev_end else work_threshold
        if ts - prev > limit:
            segments.append((start, prev))
            start = ts
        prev, prev_end = ts, turn_end
    segments.append((start, prev))
    return segments


def segments_duration(segments: Iterable[Segment]) -> timedelta:
    return sum(((end - start) for start, end in segments), timedelta())


def union_segments(segments: Iterable[Segment]) -> list[Segment]:
    ordered = sorted(s for s in segments if s[1] > s[0])
    merged: list[Segment] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def presence_time(segments: Iterable[Segment]) -> timedelta:
    return sum(((end - start) for start, end in union_segments(segments)), timedelta())


def split_by_bucket(
    segments: Sequence[Segment], tz: tzinfo, bucket: str = "day"
) -> dict[datetime, timedelta]:
    """Distribute segment durations over local calendar buckets ('day' or 'hour').

    Keys are the local bucket start (aware, in tz). Segments crossing a boundary are split.
    """
    if bucket not in ("day", "hour"):
        raise ValueError(bucket)
    result: dict[datetime, timedelta] = defaultdict(timedelta)
    # Arithmetic and comparisons happen in UTC: Python subtracts two datetimes that share a
    # tzinfo object by wall clock, which ignores DST changes.
    utc = timezone.utc
    for start, end in segments:
        cur = start.astimezone(utc)
        stop = end.astimezone(utc)
        while cur < stop:
            local = cur.astimezone(tz)
            if bucket == "day":
                key = local.replace(hour=0, minute=0, second=0, microsecond=0)
                nxt = _next_local_midnight(key, tz).astimezone(utc)
            else:
                key = local.replace(minute=0, second=0, microsecond=0)
                # from UTC, not key.astimezone(utc): see aggregate._next_hour_utc (DST repeated hour)
                nxt = cur - timedelta(minutes=local.minute, seconds=local.second,
                                      microseconds=local.microsecond) + timedelta(hours=1)
            piece_end = min(stop, nxt)
            if piece_end <= cur:  # never step backwards
                piece_end = min(stop, cur + timedelta(hours=1))
            result[key] += piece_end - cur
            cur = piece_end
    return dict(result)


def _next_local_midnight(local_midnight: datetime, tz: tzinfo) -> datetime:
    # Add a calendar day, then re-attach tz so DST days (23/25 h) are handled.
    naive = local_midnight.replace(tzinfo=None) + timedelta(days=1)
    return naive.replace(tzinfo=tz)
