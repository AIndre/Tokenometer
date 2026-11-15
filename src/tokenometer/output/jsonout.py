"""JSON output with the common envelope (Pflichtenheft §7, P2.3).

Field names are stable from phase 2 on; a breaking change needs a new SCHEMA number.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from tokenometer import __version__

SCHEMA = 1


def envelope(command: str, data: Any, *, filters: dict[str, Any] | None = None,
             prices: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "tool": "tokenometer",
        "version": __version__,
        "schema": SCHEMA,
        "command": command,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "filters": filters or {},
        "prices": prices,
        "data": data,
    }


def dumps(obj: Any) -> str:
    # ASCII-only so the output survives any console code page and pipe.
    return json.dumps(obj, indent=2, ensure_ascii=True, default=str)
