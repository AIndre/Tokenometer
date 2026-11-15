"""Plain text tables for the terminal (Pflichtenheft P2.2). ASCII only, so every console can show them."""

from __future__ import annotations

from typing import Sequence


def render(headers: Sequence[str], rows: Sequence[Sequence[str]], align: str, footer: Sequence[str] | None = None) -> str:
    """align: one character per column, 'l' or 'r'. footer: optional total row below a rule."""
    body = [list(map(str, r)) for r in rows]
    foot = [list(map(str, footer))] if footer else []
    widths = [len(h) for h in headers]
    for r in body + foot:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(cell))

    def line(cells: Sequence[str]) -> str:
        parts = [c.rjust(widths[i]) if align[i] == "r" else c.ljust(widths[i]) for i, c in enumerate(cells)]
        return "  ".join(parts).rstrip()

    rule = "  ".join("-" * w for w in widths)
    out = [line(headers), rule] + [line(r) for r in body]
    if foot:
        out += [rule, line(foot[0])]
    return "\n".join(out)
