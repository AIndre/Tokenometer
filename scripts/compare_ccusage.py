"""Compare daily token totals: ccusage JSON vs `tokenometer daily --json` (Pflichtenheft P2.4, E-17).

Usage:
    python scripts/compare_ccusage.py <ccusage_daily.json> <tokenometer_daily.json> [--agent claude]

Prints a Markdown table per day and token type. ccusage's JSON layout changed between versions,
so rows are found by shape (a list of objects with a date) and token fields by known aliases.
If a row carries a per-agent breakdown, the entry whose name contains --agent is used.
Numbers only - neither file contains conversation content.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Iterator

DATE_KEYS = ("date", "period", "day")
ALIASES = {
    "input": ("inputTokens", "input_tokens", "input"),
    "output": ("outputTokens", "output_tokens", "output"),
    "cache_write": ("cacheCreationTokens", "cacheCreationInputTokens", "cache_creation_tokens",
                    "cacheCreationInputTokenCount", "cache_write"),
    "cache_read": ("cacheReadTokens", "cacheReadInputTokens", "cache_read_tokens", "cache_read"),
}
FIELDS = tuple(ALIASES)


def _date_of(row: dict[str, Any]) -> str | None:
    for key in DATE_KEYS:
        value = row.get(key)
        if isinstance(value, str) and len(value) >= 10:
            return value[:10]
    return None


def _row_lists(node: Any) -> Iterator[list[dict[str, Any]]]:
    """All lists of dicts below node in which every element has a date."""
    if isinstance(node, list):
        if node and all(isinstance(x, dict) and _date_of(x) for x in node):
            yield node
        for x in node:
            yield from _row_lists(x)
    elif isinstance(node, dict):
        for value in node.values():
            yield from _row_lists(value)


def _tokens(entry: dict[str, Any]) -> dict[str, int] | None:
    out = {}
    for name, keys in ALIASES.items():
        for key in keys:
            if isinstance(entry.get(key), (int, float)):
                out[name] = int(entry[key])
                break
    return out if len(out) == len(ALIASES) else None


def _agent_entry(row: dict[str, Any], agent: str) -> tuple[dict[str, Any], str]:
    """Pick the per-agent part of a row if there is one."""
    for key, value in row.items():
        if isinstance(value, dict) and any(isinstance(v, dict) and _tokens(v) for v in value.values()):
            for name, part in value.items():
                if agent in name.lower() and isinstance(part, dict) and _tokens(part):
                    return part, f"{key}.{name}"
        if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            for part in value:
                label = str(part.get("agent") or part.get("name") or part.get("source") or "")
                if agent in label.lower() and _tokens(part):
                    return part, f"{key}[{label}]"
    return row, "row"


def ccusage_days(doc: Any, agent: str) -> tuple[dict[str, dict[str, int]], set[str]]:
    lists = list(_row_lists(doc))
    if not lists:
        raise ValueError("no list of dated rows found in the ccusage JSON")
    rows = max(lists, key=len)
    days: dict[str, dict[str, int]] = {}
    used: set[str] = set()
    for row in rows:
        entry, where = _agent_entry(row, agent)
        tokens = _tokens(entry)
        if tokens is None:
            continue
        used.add(where.split("[")[0].split(".")[0] if where != "row" else "row")
        day = days.setdefault(_date_of(row), {f: 0 for f in FIELDS})
        for f in FIELDS:
            day[f] += tokens[f]
    return days, used


def tokenometer_days(doc: dict[str, Any]) -> dict[str, dict[str, int]]:
    days = {}
    for row in doc["data"]["rows"]:
        days[row["key"]] = {
            "input": row["input"], "output": row["output"],
            "cache_write": row["cache_write_5m"] + row["cache_write_1h"], "cache_read": row["cache_read"],
            "records": row["records"],
        }
    return days


def compare(cc: dict[str, dict[str, int]], tk: dict[str, dict[str, int]]) -> list[dict[str, Any]]:
    out = []
    for day in sorted(set(cc) | set(tk)):
        a, b = cc.get(day), tk.get(day)
        row = {"date": day, "only_in": None if a and b else ("tokenometer" if b else "ccusage")}
        for f in FIELDS:
            x = a[f] if a else 0
            y = b[f] if b else 0
            row[f] = (x, y, y - x, (y / x - 1) * 100 if x else None)
        out.append(row)
    return out


def markdown(rows: list[dict[str, Any]]) -> str:
    head = "| Tag | " + " | ".join(f"{f} ccusage | {f} Tokenometer | Δ % " for f in FIELDS) + " |"
    sep = "|---|" + "---:|---:|---:|" * len(FIELDS)
    lines = [head, sep]
    totals = {f: [0, 0] for f in FIELDS}
    for r in rows:
        cells = [r["date"] + (f" (nur {r['only_in']})" if r["only_in"] else "")]
        for f in FIELDS:
            x, y, _, pct = r[f]
            totals[f][0] += x
            totals[f][1] += y
            cells += [f"{x:,}", f"{y:,}", "-" if pct is None else f"{pct:+.2f}"]
        lines.append("| " + " | ".join(cells) + " |")
    cells = ["**Summe**"]
    for f in FIELDS:
        x, y = totals[f]
        cells += [f"{x:,}", f"{y:,}", f"{(y / x - 1) * 100:+.2f}" if x else "-"]
    lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("ccusage_json")
    p.add_argument("tokenometer_json")
    p.add_argument("--agent", default="claude")
    a = p.parse_args(argv)
    with open(a.ccusage_json, encoding="utf-8-sig") as fh:
        cc_doc = json.load(fh)
    with open(a.tokenometer_json, encoding="utf-8-sig") as fh:
        tk_doc = json.load(fh)
    cc, used = ccusage_days(cc_doc, a.agent.lower())
    rows = compare(cc, tokenometer_days(tk_doc))
    print(f"ccusage rows taken from: {', '.join(sorted(used))}\n")
    print(markdown(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
