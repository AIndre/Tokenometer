"""P9.4: build synthetic example data and a demo report (no real data, no message content).

Usage: python scripts/make_demo.py --work <folder outside the project> [--out docs/demo/demo-bericht.html] [--lang en]

Writes a Claude-Code-style transcript tree with made-up projects and a fixed random seed into
<work>/claude/projects, ingests it into <work>/home and writes the report. The generated numbers are
fictional; the report says so in its file name and in this note.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECTS = {
    "demo-webshop": ("C:\\demo\\webshop", 0.5),
    "demo-datenanalyse": ("C:\\demo\\datenanalyse", 0.3),
    "demo-spiel": ("C:\\demo\\spiel", 0.2),
}
MODELS = (("claude-opus-5-5", 0.25), ("claude-sonnet-5-5", 0.6), ("claude-haiku-5-5", 0.15))
EFFORTS = ("low", "medium", "high", "xhigh")
DAYS = 75
END = datetime(2026, 11, 5, tzinfo=timezone.utc)


def _pick(rng: random.Random, table):
    x, acc = rng.random(), 0.0
    for item, weight in table:
        acc += weight
        if x < acc:
            return item
    return table[-1][0]


def build_tree(root: Path, seed: int = 48) -> int:
    """Write the demo transcripts below root/projects; returns the number of assistant lines."""
    rng = random.Random(seed)
    count = 0
    for slug, (cwd, share) in PROJECTS.items():
        for day in range(DAYS):
            date = END - timedelta(days=day)
            if date.weekday() >= 5 and rng.random() < 0.7:
                continue
            if rng.random() > share + 0.4:
                continue
            sid = f"{slug}-{date:%Y%m%d}"
            t = date.replace(hour=rng.randint(8, 15), minute=rng.randint(0, 59))
            lines = []
            for turn in range(rng.randint(4, 30)):
                t += timedelta(minutes=rng.randint(1, 9))
                model = _pick(rng, MODELS)
                big = 3 if model.endswith("opus-5-5") else 1
                usage = {
                    "input_tokens": rng.randint(5, 60), "output_tokens": rng.randint(80, 2500) * big,
                    "cache_creation_input_tokens": 0, "cache_read_input_tokens": rng.randint(5_000, 160_000),
                    "service_tier": "standard", "speed": "standard",
                }
                cw = rng.randint(0, 9_000)
                usage["cache_creation_input_tokens"] = cw
                usage["cache_creation"] = {"ephemeral_1h_input_tokens": cw // 2, "ephemeral_5m_input_tokens": cw - cw // 2}
                stamp = t.strftime("%Y-%m-%dT%H:%M:%S.000Z")
                lines.append({"type": "user", "sessionId": sid, "session_id": sid, "timestamp": stamp, "cwd": cwd,
                              "message": {"role": "user", "content": "demo"}})
                t += timedelta(seconds=rng.randint(5, 90))
                stamp = t.strftime("%Y-%m-%dT%H:%M:%S.000Z")
                lines.append({
                    "type": "assistant", "sessionId": sid, "session_id": sid, "timestamp": stamp, "cwd": cwd,
                    "version": "2.1.318", "entrypoint": "cli", "isSidechain": False, "requestId": f"req_{sid}_{turn}",
                    "uuid": f"u-{sid}-{turn}", "effort": rng.choice(EFFORTS),
                    "message": {"id": f"msg_{sid}_{turn}", "model": model, "role": "assistant", "stop_reason": "end_turn",
                                "usage": usage, "content": [{"type": "text", "text": "demo"}]},
                })
                count += 1
            folder = root / "projects" / ("C--demo-" + slug.removeprefix("demo-"))
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / f"{sid}.jsonl", "w", encoding="utf-8", newline="\n") as fh:
                fh.write("".join(json.dumps(line) + "\n" for line in lines))
    return count


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", type=Path, required=True, help="empty or new folder (not on C:, not in the project)")
    ap.add_argument("--out", type=Path, default=Path("docs/demo/demo-bericht.html"))
    ap.add_argument("--lang", default="en")
    args = ap.parse_args(argv)
    work = args.work.resolve()
    if work.exists() and any(work.iterdir()):
        shutil.rmtree(work)
    claude = work / "claude"
    n = build_tree(claude)
    home = work / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({
        "sources": {"claude_code": {"paths": [str(claude / "projects")]}, "cowork_local": {"enabled": False}},
        "currency": "USD", "language": args.lang,
    }), encoding="utf-8")
    os.environ["CLAUDE_CONFIG_DIR"] = str(work / "no-such-folder")
    os.environ["TOKENOMETER_HOME"] = str(home)
    from tokenometer import cli

    args.out.parent.mkdir(parents=True, exist_ok=True)
    code = cli.main(["report", "--home", str(home), "--lang", args.lang, "--out", str(args.out)])
    print(f"{n} demo assistant lines -> {args.out}")
    return code


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    sys.exit(main())
