"""Source `plan_usage`: plan utilization measured by the Claude desktop app (Pflichtenheft §6.8.4, P6.3).

File: <app folder>/plan-usage-history.json
    {"version": 2, "samples": [{"org": <id>, "t": <ms epoch>, "u": {"fh": %, "sd": %, "xu": ?}}]}
fh = 5-hour window, sd = weekly window (interpretation from M2 §3, assumed), xu = unknown, stored only.

The app keeps only about 30 days, so every ingest copies the samples into the database (the key
org_hash + t + source makes repeated reads idempotent). The organization id is stored as a short
hash only and never printed.

Privacy (R-DS-5): this source opens nothing but plan-usage-history.json; every opened path is
recorded in `opened` for the test.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterator

from tokenometer import paths
from tokenometer.models import PlanSample
from tokenometer.sources.numbers import epoch_iso, finite
from tokenometer.sources.base import ReadResult, SourceFile

SOURCE_KEY = "plan_usage_history"


def org_hash(org: Any) -> str:
    return hashlib.sha256(str(org).encode("utf-8")).hexdigest()[:16]


def ms_to_iso(ms: float) -> str | None:
    """None when the value is no usable point in time (NaN, -1e15, ...)."""
    number = finite(ms)
    return epoch_iso(number / 1000) if number is not None else None


def _percent(value: Any) -> float | None:
    return finite(value)


def parse_samples(data: Any) -> tuple[list[PlanSample], int]:
    """(samples, number of unusable entries)."""
    if not isinstance(data, dict) or not isinstance(data.get("samples"), list):
        return [], 1
    out: list[PlanSample] = []
    bad = 0
    for item in data["samples"]:
        if not isinstance(item, dict) or not isinstance(item.get("t"), (int, float)) or "org" not in item:
            bad += 1
            continue
        u = item.get("u") if isinstance(item.get("u"), dict) else {}
        five, week = _percent(u.get("fh")), _percent(u.get("sd"))
        if five is None and week is None:
            bad += 1
            continue
        t = ms_to_iso(item["t"])
        if t is None:
            bad += 1
            continue
        out.append(PlanSample(org_hash=org_hash(item["org"]), t=t, five_hour=five,
                              seven_day=week, extra=_percent(u.get("xu")), source=SOURCE_KEY))
    return out, bad


class PlanUsageSource:
    name = "plan_usage"
    category = "code"  # unused: plan samples are account-wide, not per category

    def __init__(self, files: list[Path] | None = None, extra_paths: list[str] | None = None):
        self.files = files if files is not None else paths.plan_usage_files(extra_paths)
        self.roots = [f.parent for f in self.files]  # for doctor
        self.opened: list[str] = []

    def discover(self) -> Iterator[SourceFile]:
        for path in self.files:
            try:
                stat = path.stat()
            except OSError:
                continue
            yield SourceFile(path, stat.st_size, stat.st_mtime_ns)

    def read(self, file: SourceFile, offset: int) -> ReadResult:
        # the app rewrites the whole file: always read all of it (offset is ignored)
        self.opened.append(str(file.path))
        result = ReadResult(new_offset=file.size)
        try:
            data = json.loads(Path(file.path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            result.broken_lines = 1
            return result
        result.plan_samples, result.broken_lines = parse_samples(data)
        result.lines = len(result.plan_samples) + result.broken_lines
        return result
