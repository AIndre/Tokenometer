"""Synthetic Claude Code transcripts with hand-computed expectations (Pflichtenheft §11).

The layout mirrors ~/.claude/projects. Every number in EXPECTED is worked out by hand from
the lines below - do not generate EXPECTED from the code under test.
"""

from __future__ import annotations

import json
from pathlib import Path

SECRET = "GEHEIMNIS-4711"  # must never reach the database (R-DS-1)
ALPHA = "D:\\proj\\alpha"
BETA = "D:\\proj\\beta"


def _usage(inp, out, cw_1h=0, cw_5m=0, cr=0, breakdown=True, thinking=0):
    u = {"input_tokens": inp, "output_tokens": out, "cache_creation_input_tokens": cw_1h + cw_5m,
         "cache_read_input_tokens": cr, "service_tier": "standard", "speed": "standard"}
    if breakdown:
        u["cache_creation"] = {"ephemeral_1h_input_tokens": cw_1h, "ephemeral_5m_input_tokens": cw_5m}
    if thinking:
        u["output_tokens_details"] = {"thinking_tokens": thinking}
    return u


def _assistant(sid, ts, mid, rid, model, usage, stop, cwd, effort=None, copy_of=None, sidechain=False, **extra):
    line = {
        "type": "assistant", "sessionId": sid, "timestamp": ts, "cwd": cwd, "version": "2.1.318",
        "entrypoint": "cli", "isSidechain": sidechain, "requestId": rid, "uuid": f"u-{mid}-{ts}",
        "message": {"id": mid, "model": model, "role": "assistant", "stop_reason": stop, "usage": usage,
                    "content": [{"type": "text", "text": f"answer with {SECRET}"}]},
    }
    if effort:
        line["effort"] = effort
    line["session_id"] = copy_of or sid
    line.update(extra)
    return line


def _user(sid, ts, cwd, tool_result=False):
    content = ([{"type": "tool_result", "tool_use_id": "t1", "content": SECRET}] if tool_result
               else f"prompt {SECRET}")
    return {"type": "user", "sessionId": sid, "session_id": sid, "timestamp": ts, "cwd": cwd,
            "message": {"role": "user", "content": content}}


def _cost_state(sid, total, model_usage):
    return {"type": "cost-state", "sessionId": sid, "startTime": 1793700000000, "totalCostUSD": total,
            "totalAPIDuration": 42000, "totalDuration": 999999, "hasUnknownModelCost": False,
            "modelUsage": model_usage}


def _write(path: Path, lines: list, tail: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for line in lines:
            fh.write((line if isinstance(line, str) else json.dumps(line)) + "\n")
        fh.write(tail)


def build(root: Path) -> Path:
    """Write the fixture tree below root and return the projects directory."""
    projects = root / "projects"
    d = "2026-11-03T"
    s1 = [
        _user("S1", d + "10:00:00.000Z", ALPHA),
        {"type": "api-request", "sessionId": "S1", "id": "ref-1", "timestamp": d + "10:00:05.000Z",
         "params": {"model": "claude-opus-5-5", "output_config": {"effort": "xhigh"}}},
        # A1 streamed: partial line (output 5) then final block line (output 50)
        _assistant("S1", d + "10:00:10.000Z", "msg_A1", "req_A1", "claude-opus-5-5",
                   _usage(10, 5, cw_1h=800, cw_5m=200, cr=2000), None, ALPHA, effort="high"),
        _assistant("S1", d + "10:00:12.000Z", "msg_A1", "req_A1", "claude-opus-5-5",
                   _usage(10, 50, cw_1h=800, cw_5m=200, cr=2000, thinking=20), "tool_use", ALPHA, effort="high"),
        _user("S1", d + "10:08:10.000Z", ALPHA, tool_result=True),  # 8 min tool run
        # A2: no effort field, resolved via requestRef -> xhigh
        _assistant("S1", d + "10:08:20.000Z", "msg_A2", "req_A2", "claude-opus-5-5",
                   _usage(5, 100, cr=3000), "end_turn", ALPHA, requestRef="ref-1"),
        {"type": "system", "subtype": "turn_duration", "sessionId": "S1", "timestamp": d + "10:08:21.000Z", "cwd": ALPHA},
        "{this line is broken",
        _user("S1", d + "10:20:00.000Z", ALPHA),  # 11:39 after turn end -> new segment
        _assistant("S1", d + "10:20:30.000Z", "msg_A3", "req_A3", "<synthetic>", _usage(0, 0), "end_turn", ALPHA),
        _assistant("S1", d + "10:21:00.000Z", "msg_A4", "req_A4", "claude-sonnet-5-5",
                   _usage(1, 20), "end_turn", ALPHA + "\\sub", effort="medium"),
        {"type": "custom-title", "sessionId": "S1", "customTitle": f"title {SECRET}"},
        # Claude Code's own running cost: no timestamp, totals grow, the last line wins
        _cost_state("S1", 0.01, {"claude-opus-5-5": {"costUSD": 0.01, "outputTokens": 50}}),
        _cost_state("S1", 0.0215, {"claude-opus-5-5": {"costUSD": 0.0210, "outputTokens": 150},
                                   "claude-sonnet-5-5": {"costUSD": 0.0005, "outputTokens": 20}}),
    ]
    _write(projects / "D--proj-alpha" / "S1.jsonl", s1)
    _write(projects / "D--proj-alpha" / "S1" / "subagents" / "agent-x.jsonl", [
        _assistant("S1", d + "10:05:00.000Z", "msg_B1", "req_B1", "claude-haiku-5-5",
                   _usage(2, 30), "end_turn", ALPHA, effort="max", sidechain=True, agentId="x"),
    ])
    wt = ALPHA + "\\.claude\\worktrees\\w1"
    _write(projects / "D--proj-alpha--claude-worktrees-w1" / "S2.jsonl", [
        _user("S2", d + "10:07:00.000Z", wt),
        # resumed copy of A2 (session_id points to S1): must not change attribution or totals
        _assistant("S2", d + "10:07:30.000Z", "msg_A2", "req_A2", "claude-opus-5-5",
                   _usage(5, 100, cr=3000), "end_turn", wt, copy_of="S1"),
        # C1: old format without cache breakdown -> 500 counted as 5m
        _assistant("S2", d + "10:09:00.000Z", "msg_C1", "req_C1", "claude-opus-5-5",
                   _usage(3, 40, cw_5m=500, breakdown=False), "end_turn", wt, effort="high"),
    ])
    _write(projects / "D--proj-beta" / "S3.jsonl", [
        _user("S3", d + "23:58:00.000Z", BETA),
        _assistant("S3", d + "23:59:00.000Z", "msg_D1", "req_D1", "claude-unknown-9",
                   _usage(1, 10), "tool_use", BETA, effort="low"),
        _user("S3", "2026-11-04T00:02:00.000Z", BETA, tool_result=True),
        _assistant("S3", "2026-11-04T00:03:00.000Z", "msg_D2", "req_D2", "claude-opus-5-5",
                   _usage(1, 15), "end_turn", BETA),
    ], tail='{"type":"user","sessionId":"S3","timest')  # writer still busy: partial last line
    _write(projects / "D--proj-alpha" / "S1" / "subagents" / "workflows" / "wf_1" / "journal.jsonl",
           [{"type": "started", "timestamp": d + "10:00:00.000Z"}])
    return projects


APPEND_TO_S3 = 'amp":"2026-11-04T00:04:00.000Z","cwd":"D:\\\\proj\\\\beta","message":{"role":"user","content":"x"}}\n' + json.dumps(
    _assistant("S3", "2026-11-04T00:04:30.000Z", "msg_D3", "req_D3", "claude-opus-5-5", _usage(0, 7), "end_turn", BETA)
) + "\n"

EXPECTED = {
    "records": 7,  # A1 A2 A4 B1 C1 D1 D2 (A3 synthetic dropped, A2 copy merged)
    "input": 10 + 5 + 1 + 2 + 3 + 1 + 1,
    "output": 50 + 100 + 20 + 30 + 40 + 10 + 15,
    "cache_write_1h": 800,
    "cache_write_5m": 200 + 500,
    "cache_read": 2000 + 3000,
    "thinking": 20,
    "broken_lines": 1,
    "dropped": 1,
    "output_by_project": {"D:/proj/alpha": 240, "D:/proj/beta": 25},
    "effort": {"msg_A1": ("high", "log"), "msg_A2": ("xhigh", "log"), "msg_A4": ("medium", "log"),
               "msg_B1": ("max", "log"), "msg_C1": ("high", "log"), "msg_D1": ("low", "log"),
               "msg_D2": (None, "unknown")},
    "a2_session": "claude_code:S1",
    "cost_state": {"claude_code:S1": (0.0215, 42000)},  # only S1 has cost-state lines
    "sidechain_records": 1,
    # timing with thresholds user 5 min / work 15 min
    "active_seconds": {"claude_code:S1": 501 + 60, "claude_code:S2": 120, "claude_code:S3": 300},
    "presence_seconds": 540 + 60 + 300,  # S1 [10:00,10:08:21] u S2 [10:07,10:09] = 10:00-10:09
    "active_seconds_by_utc_day": {"2026-11-03": 561 + 120 + 120, "2026-11-04": 180},
}
