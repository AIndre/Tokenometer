"""Time zone selection (Pflichtenheft §6.9).

zoneinfo has no data on Windows without the tzdata package, and datetime.astimezone() returns a
fixed offset that is wrong across DST changes. LocalTimezone asks the operating system for each
instant instead, so local days stay correct over the whole year.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone, tzinfo

_ZERO = timedelta(0)


class LocalTimezone(tzinfo):
    """The operating system's local time zone, DST-aware (pattern from the Python docs)."""

    def utcoffset(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return timedelta(seconds=-time.timezone)
        return timedelta(seconds=self._local(dt).tm_gmtoff)

    def dst(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return _ZERO
        return timedelta(hours=1) if self._local(dt).tm_isdst > 0 else _ZERO

    def tzname(self, dt: datetime | None) -> str:
        return time.tzname[self._local(dt).tm_isdst > 0] if dt is not None else time.tzname[0]

    def fromutc(self, dt: datetime) -> datetime:
        stamp = (dt.replace(tzinfo=None) - datetime(1970, 1, 1)).total_seconds()
        local = time.localtime(stamp)
        result = dt + timedelta(seconds=local.tm_gmtoff)
        # the second pass through the repeated autumn hour gets fold=1, so utcoffset() names the later offset
        # (session 11: 2026-10-25 00:30Z came back as 02:30+01:00 instead of 02:30+02:00 on Windows)
        candidates = self._candidates(result)
        if len(candidates) == 2 and int(stamp // 1) == candidates[1]:
            result = result.replace(fold=1)
        return result

    @staticmethod
    def _candidates(dt: datetime) -> list[int]:
        """Instants (whole seconds) whose local wall time is dt: two in the repeated hour, one normally,
        none in the skipped spring hour."""
        wall = (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)
        found = set()
        for isdst in (0, 1):
            try:
                stamp = int(time.mktime((*wall, dt.weekday(), 0, isdst)))
                if tuple(time.localtime(stamp)[:6]) == wall:
                    found.add(stamp)
            except (OverflowError, ValueError, OSError):
                pass
        return sorted(found)

    @classmethod
    def _local(cls, dt: datetime) -> time.struct_time:
        # dt is naive local wall time here (tzinfo calls pass the local value).
        candidates = cls._candidates(dt)
        if candidates:
            return time.localtime(candidates[min(dt.fold, len(candidates) - 1)])
        stamp = time.mktime((dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second, dt.weekday(), 0, -1))
        return time.localtime(stamp)

    def __repr__(self) -> str:
        return "LocalTimezone()"


def resolve_timezone(name: str | None) -> tzinfo:
    if name:
        if name.upper() == "UTC":
            return timezone.utc
        try:
            from zoneinfo import ZoneInfo

            return ZoneInfo(name)
        except Exception:
            pass  # no tz database: fall back to the system zone
    return LocalTimezone()
