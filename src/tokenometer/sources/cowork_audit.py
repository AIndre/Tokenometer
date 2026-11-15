"""Cowork `audit.jsonl` (Pflichtenheft §6.8.1, §6.8.4, P6.2).

The file is the Agent SDK message log of one Cowork session (measured: M2 §1.4). Only two line
types are used:
- `result` (one per finished turn): duration_ms, duration_api_ms, total_cost_usd, is_error and the
  numbers of modelUsage. total_cost_usd is a cross-check only; costs come from transcript tokens.
- `rate_limit_event`: rate_limit_info.unifiedWindows.{five_hour,seven_day}.{utilization,resetsAt}
  -> plan utilization samples (utilization is a fraction 0..1 here, stored as percent).

Privacy (R-DS-1): most lines carry message text. A line is only parsed when its raw bytes contain
`"total_cost_usd"` or `"rate_limit_event"`; after parsing, only the fields named above are kept
(the `result` field holds the final answer text and is dropped).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tokenometer.models import AuditResult, PlanSample
from tokenometer.sources.numbers import epoch_iso, finite
from tokenometer.sources.base import ReadResult, SourceFile

AUDIT_FILE = "audit.jsonl"
PLAN_SOURCE = "cowork_audit"
_MARKERS = (b'"total_cost_usd"', b'"rate_limit_event"')
_MODEL_FIELDS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens",
                 "webSearchRequests", "costUSD")
CHUNK = 1 << 20


def _num(v: Any) -> float | None:
    return finite(v)  # NaN/Infinity/huge -> None (NaN used to break the NOT NULL cost column)


def _iso(value: Any) -> str | None:
    """ISO text or epoch (s or ms) -> UTC ISO with Z."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = value / 1000 if value > 1e11 else value
        return epoch_iso(seconds)
    if isinstance(value, str) and value:
        text = value[:-1] + "+00:00" if value.endswith("Z") else value
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    return None


def org_of(path: Path) -> str | None:
    """Hash of the organization folder: <root>/local-agent-mode-sessions/<org>/<user>/..."""
    parts = path.parts
    for i, part in enumerate(parts):
        if part == "local-agent-mode-sessions" and i + 1 < len(parts):
            return hashlib.sha256(parts[i + 1].encode("utf-8")).hexdigest()[:16]
    return None


def _result(obj: dict[str, Any], source: str, path: str) -> AuditResult | None:
    sid, uid = obj.get("session_id"), obj.get("uuid")
    cost = _num(obj.get("total_cost_usd"))
    if not isinstance(sid, str) or not isinstance(uid, str) or cost is None:
        return None
    usage: dict[str, dict[str, float]] = {}
    mu = obj.get("modelUsage")
    if isinstance(mu, dict):
        for model, values in mu.items():
            if isinstance(model, str) and isinstance(values, dict):
                usage[model] = {k: _num(values.get(k)) or 0 for k in _MODEL_FIELDS}
    ts = _iso(obj.get("timestamp")) or _iso(obj.get("_audit_timestamp"))
    return AuditResult(uuid=uid, session_key=f"{source}:{sid}", ts=ts, total_cost_usd=cost,
                       duration_ms=_num(obj.get("duration_ms")), duration_api_ms=_num(obj.get("duration_api_ms")),
                       is_error=bool(obj.get("is_error")), model_usage=usage, source_path=path)


def _plan(obj: dict[str, Any], org: str | None) -> PlanSample | None:
    info = obj.get("rate_limit_info")
    windows = info.get("unifiedWindows") if isinstance(info, dict) else None
    if not isinstance(windows, dict) or org is None:
        return None
    t = _iso(obj.get("_audit_timestamp")) or _iso(obj.get("timestamp"))
    five = windows.get("five_hour") if isinstance(windows.get("five_hour"), dict) else {}
    week = windows.get("seven_day") if isinstance(windows.get("seven_day"), dict) else {}
    f, w = _num(five.get("utilization")), _num(week.get("utilization"))
    if t is None or (f is None and w is None):
        return None
    return PlanSample(org_hash=org, t=t, five_hour=None if f is None else round(f * 100, 3),
                      seven_day=None if w is None else round(w * 100, 3), extra=None,
                      resets_five_hour=_iso(five.get("resetsAt")), resets_seven_day=_iso(week.get("resetsAt")),
                      source=PLAN_SOURCE)


def read_audit(file: SourceFile, offset: int, source: str) -> ReadResult:
    """Complete lines from offset; a trailing partial line is left for the next run."""
    result = ReadResult(new_offset=offset)
    org = org_of(Path(file.path))
    consumed = offset
    with open(file.path, "rb") as handle:  # read-only
        handle.seek(offset)
        rest = b""
        while True:
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            lines = (rest + chunk).split(b"\n")
            rest = lines.pop()
            for line in lines:
                consumed += len(line) + 1
                if not line.strip():
                    continue
                result.lines += 1
                if not any(m in line for m in _MARKERS):
                    continue  # message lines are never parsed
                try:
                    obj = json.loads(line)
                except (ValueError, RecursionError):
                    result.broken_lines += 1
                    continue
                if not isinstance(obj, dict):
                    continue
                kind = obj.get("type")
                if kind == "result":
                    item = _result(obj, source, str(file.path))
                    if item is not None:
                        result.audit_results.append(item)
                elif kind == "rate_limit_event":
                    sample = _plan(obj, org)
                    if sample is not None:
                        result.plan_samples.append(sample)
                del obj
    result.new_offset = consumed
    return result
