"""Calibrate chat_chars_per_token on Claude Code / Cowork transcripts (Pflichtenheft §6.8.3, P6.5).

In these transcripts both are known for every answer: the characters Claude wrote (content blocks) and the
real `output_tokens`. The script measures characters per output token, separately for plain text and for
tool calls (tool_use input as JSON, the same way the chat import counts it), per model, and combines them
with the mix of the chat export into one factor.

Read-only; prints numbers only (R-DS-1). Texts are measured with len() and dropped; a block is hashed in
memory only to drop the copies Claude Code writes on resume.

Left out on purpose:
- answers with a thinking block or thinking tokens: the transcripts often keep only a signature, not the
  thinking text, so characters would be missing while the tokens are counted;
- answers with fewer than --min-tokens output tokens (fixed overhead per call dominates);
- `<synthetic>` answers.

Usage:
  python scripts/calibrate_chat_factor.py <folder> [<folder> ...] [--chat-db <tokenometer.sqlite>]
         [--min-tokens 20] [--since YYYY-MM-DD] [--json]
<folder>: e.g. the frozen copy of ~/.claude/projects, or a Cowork local-agent-mode-sessions folder.
--since: only answers from this UTC day on - e.g. to see whether writing in English changes the factor
         (worth repeating from time to time). Lines without a timestamp are left out then.
--chat-db: a database with an imported chat export; its character mix (text / thinking / tool_use)
           weights the result. Without it only the per-kind factors are printed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

KINDS = ("text", "tool_use")


def walk(folders):
    for folder in folders:
        for dirpath, _dirs, files in os.walk(folder):
            for name in files:
                if name.endswith(".jsonl"):
                    yield Path(dirpath) / name


def block_chars(b: dict) -> tuple[str, int] | None:
    kind = b.get("type")
    if kind == "text":
        return kind, len(b.get("text") or "")
    if kind == "tool_use":
        return kind, len(json.dumps(b.get("input"), ensure_ascii=False)) if b.get("input") is not None else 0
    if kind in ("thinking", "redacted_thinking"):
        return "thinking", 0
    return None


def collect(files, stats, since: str | None = None):
    answers: dict[str, dict] = {}
    for path in files:
        stats["files"] += 1
        try:
            fh = open(path, "rb")
        except OSError:
            stats["unreadable"] += 1
            continue
        with fh:
            for raw in fh:
                if b'"output_tokens"' not in raw or b'"assistant"' not in raw:
                    continue
                try:
                    obj = json.loads(raw)
                except ValueError:
                    stats["broken"] += 1
                    continue
                msg = obj.get("message")
                if obj.get("type") != "assistant" or not isinstance(msg, dict):
                    continue
                if since and not (isinstance(obj.get("timestamp"), str) and obj["timestamp"][:10] >= since):
                    stats["skipped_before_since"] += 1
                    continue
                model, usage, mid = msg.get("model"), msg.get("usage"), msg.get("id")
                if not isinstance(model, str) or model == "<synthetic>" or not isinstance(usage, dict) or not isinstance(mid, str):
                    continue
                uid = f"{mid}:{obj.get('requestId')}"
                a = answers.get(uid)
                if a is None:
                    a = answers[uid] = {"model": model, "out": 0, "think": 0, "blocks": {}}
                a["out"] = max(a["out"], int(usage.get("output_tokens") or 0))
                details = usage.get("output_tokens_details")
                if isinstance(details, dict):
                    a["think"] = max(a["think"], int(details.get("thinking_tokens") or 0))
                for b in msg.get("content") or []:
                    if not isinstance(b, dict):
                        continue
                    measured = block_chars(b)
                    if measured is None:
                        continue
                    key = hashlib.blake2b(json.dumps(b, sort_keys=True).encode("utf-8"), digest_size=12).digest()
                    a["blocks"][key] = measured
                del obj, msg
    return answers


def factors(answers, min_tokens, stats):
    """chars and tokens per (model, kind); kind = text | tool_use | mixed."""
    sums = defaultdict(lambda: [0, 0, 0])  # chars, tokens, answers
    for a in answers.values():
        kinds = {k for k, _ in a["blocks"].values()}
        if "thinking" in kinds or a["think"] > 0:
            stats["skipped_thinking"] += 1
            continue
        if a["out"] < min_tokens or not kinds:
            stats["skipped_small"] += 1
            continue
        kind = next(iter(kinds)) if len(kinds) == 1 else "mixed"
        chars = sum(n for _, n in a["blocks"].values())
        stats.setdefault("ratios", defaultdict(list))[kind].append(chars / a["out"])
        for key in ((a["model"], kind), ("*", kind), (a["model"], "*"), ("*", "*")):
            s = sums[key]
            s[0] += chars
            s[1] += a["out"]
            s[2] += 1
    return sums


def chat_mix(db: str) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    mix = defaultdict(int)
    for (chars,) in con.execute("SELECT chars FROM chat_messages WHERE sender = 'assistant'"):
        for k, v in json.loads(chars or "{}").items():
            if k in ("text", "thinking", "tool_use"):
                mix[k] += v
    con.close()
    return dict(mix)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("folders", nargs="+")
    p.add_argument("--chat-db")
    p.add_argument("--min-tokens", type=int, default=20)
    p.add_argument("--since", help="only answers from this UTC day on (YYYY-MM-DD)")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    if a.since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.since):
        p.error("--since expects YYYY-MM-DD")
    started = time.perf_counter()
    stats = defaultdict(int)
    answers = collect(walk(a.folders), stats, a.since)
    stats["answers"] = len(answers)
    sums = factors(answers, a.min_tokens, stats)
    # spread of the per-answer ratio: hidden tokens (e.g. thinking that left no block) pull single answers down
    spread = {}
    for kind, values in stats.pop("ratios", {}).items():
        values.sort()
        spread[kind] = {f"p{q}": round(values[min(len(values) - 1, int(len(values) * q / 100))], 3)
                        for q in (5, 10, 25, 50, 75, 90, 95, 99)}
    result = {
        "stats": dict(stats),
        "per_answer_spread": spread,
        "factors": {f"{m}|{k}": {"chars_per_token": round(s[0] / s[1], 3) if s[1] else None, "chars": s[0],
                                 "tokens": s[1], "answers": s[2]}
                    for (m, k), s in sorted(sums.items(), key=lambda kv: -kv[1][1])},
        "seconds": round(time.perf_counter() - started, 1),
    }
    text_f = result["factors"].get("*|text", {}).get("chars_per_token")
    tool_f = result["factors"].get("*|tool_use", {}).get("chars_per_token")
    if a.chat_db and text_f and tool_f:
        mix = chat_mix(a.chat_db)
        chars = sum(mix.values())
        # thinking is plain text: it gets the text factor
        tokens = (mix.get("text", 0) + mix.get("thinking", 0)) / text_f + mix.get("tool_use", 0) / tool_f
        result["chat_mix"] = mix
        result["chat_factor"] = round(chars / tokens, 3) if tokens else None
    if a.json:
        print(json.dumps(result, indent=1))
    else:
        print(f"files {stats['files']}, answers {stats['answers']}, without thinking and >= {a.min_tokens} tokens: "
              f"{result['factors'].get('*|*', {}).get('answers', 0)} ({result['seconds']} s)")
        for key, v in list(result["factors"].items())[:30]:
            print(f"  {key:45s} {v['chars_per_token']!s:>7} chars/token  ({v['answers']} answers, {v['tokens']} tokens)")
        if "chat_factor" in result:
            print(f"chat mix {result['chat_mix']} -> chat_chars_per_token = {result['chat_factor']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
