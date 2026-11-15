"""Guards for numbers read from logs (quality round, session 11).

Log files are written by other programs and may be damaged: a counter of 2**64 does not fit into an SQLite
INTEGER (OverflowError), NaN breaks NOT NULL columns, and an epoch value far outside the calendar makes
datetime raise. Before session 11 any of these stopped every later ingest. These helpers turn such values
into "not usable" instead.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

MAX_COUNT = 2**53  # far above any real token count, safely inside SQLite INTEGER and float precision


def count(value: object) -> int:
    """A positive token/request counter, else 0 (bool, float, negative, absurdly large -> 0)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value < MAX_COUNT else 0


def bounded_int(value: object) -> int | None:
    """A non-negative integer such as milliseconds, else None."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < MAX_COUNT else None


def finite(value: object) -> float | None:
    """A finite number as float, else None (bool, NaN, Infinity, |x| >= 2**53 -> None)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) and abs(number) < MAX_COUNT else None


def count_from_number(value: object) -> int:
    """Like count(), but also accepts finite floats (JSON.stringify writes big numbers as 1e21)."""
    number = finite(value)
    return int(number) if number is not None and number > 0 else 0


def epoch_iso(seconds: float) -> str | None:
    """UTC ISO text with milliseconds and Z, or None when the value is not a usable point in time."""
    number = finite(seconds)
    if number is None:
        return None
    try:
        return datetime.fromtimestamp(number, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    except (OverflowError, OSError, ValueError):
        return None
