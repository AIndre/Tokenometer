"""Desktop code sessions (`claude-code-sessions`, Pflichtenheft §6.8.2, P6.6): enrichment only, never a source.

The transcripts of these sessions are already read from ~/.claude/projects (entrypoint "claude-desktop"), so
counting them again would double them (A6.4). What the app's metadata adds is the effort the session was
started with: stage `note` of §6.4 for answers whose log has no effort.

Layout: <app>/claude-code-sessions/<org>/<user>/local_<uuid>.json. Privacy (R-DS-5): only the fields
`cliSessionId`, `effort` and `model` are kept; `title`, `cwd` and everything else are dropped right after
parsing. Other files there (e.g. scheduled-tasks.json) are never opened.
"""

from __future__ import annotations

import json
from pathlib import Path

from tokenometer import paths
from tokenometer.models import EFFORT_LEVELS

FIELDS = ("cliSessionId", "effort", "model")


def read_session_efforts(roots: list[Path] | None = None, opened: list[Path] | None = None
                         ) -> dict[str, tuple[str, str | None]]:
    """{cliSessionId: (effort, model or None)} for sessions whose metadata names a valid effort."""
    out: dict[str, tuple[str, str | None]] = {}
    for root in paths.code_session_roots() if roots is None else roots:
        for path in sorted(root.glob("*/*/local_*.json")):
            if opened is not None:
                opened.append(path)
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            kept = {k: data.get(k) for k in FIELDS}
            del data
            sid, effort, model = kept["cliSessionId"], kept["effort"], kept["model"]
            if isinstance(sid, str) and sid and effort in EFFORT_LEVELS:
                out[sid] = (effort, model if isinstance(model, str) and model else None)
    return out
