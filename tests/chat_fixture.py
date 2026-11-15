"""Synthetic claude.ai data exports in both variants (§6.8.3). Every text field carries MARK, so a
test can prove that no content reaches the database or any output (R-DS-1)."""

from __future__ import annotations

import copy
import io
import json
import zipfile
from pathlib import Path

MARK = "MERKTEXT-CHAT-7f3a"
ROOT = "00000000-0000-4000-8000-000000000000"
CONV_A = "aaaaaaaa-0000-4000-8000-000000000001"
CONV_B = "bbbbbbbb-0000-4000-8000-000000000002"
TOOL_INPUT = {"query": MARK, "n": 3}


def _msg(uuid, parent, sender, ts, content, attachments=()):
    return {"uuid": uuid, "text": MARK + " This block is not supported on your current device yet.",
            "content": content, "sender": sender, "created_at": ts, "updated_at": ts,
            "attachments": list(attachments), "files": [{"file_uuid": uuid, "file_name": MARK}],
            "parent_message_uuid": parent}


def conversations(with_b: bool = True, a_updated: str = "2026-11-01T10:05:00.000000Z", extra_a: bool = False):
    h1 = _msg("10000000-0000-4000-8000-000000000001", ROOT, "human", "2026-11-01T10:00:00.000000Z",
              [{"type": "text", "text": MARK + "x" * 17, "citations": []}],
              attachments=[{"file_name": MARK, "file_size": 1, "file_type": "txt",
                            "extracted_content": "a" * 52 + MARK}])
    a1 = _msg("10000000-0000-4000-8000-000000000002", h1["uuid"], "assistant", "2026-11-01T10:01:00.000000Z", [
        {"type": "thinking", "thinking": "t" * 35, "summaries": [{"summary": MARK}]},
        {"type": "tool_use", "id": "toolu_x", "name": "web_search", "input": TOOL_INPUT},
        {"type": "tool_result", "tool_use_id": "toolu_x", "name": "web_search", "is_error": False,
         "content": [{"type": "text", "text": MARK + "r" * 17},
                     {"type": "knowledge", "title": MARK, "url": "https://example.org/" + MARK, "text": "k" * 7}]},
        {"type": "text", "text": MARK + "y" * 52, "citations": []},
        {"type": "token_budget"},
    ])
    a1b = _msg("10000000-0000-4000-8000-000000000003", h1["uuid"], "assistant", "2026-11-01T10:05:00.000000Z",
               [{"type": "text", "text": "z" * 35}])  # "retry": a second answer to the same prompt
    msgs = [h1, a1, a1b]
    if extra_a:
        h2 = _msg("10000000-0000-4000-8000-000000000004", a1b["uuid"], "human", "2026-11-03T09:00:00.000000Z",
                  [{"type": "text", "text": "q" * 7}])
        a2 = _msg("10000000-0000-4000-8000-000000000005", h2["uuid"], "assistant", "2026-11-03T09:02:00.000000Z",
                  [{"type": "text", "text": "w" * 14}])
        msgs += [h2, a2]
    conv_a = {"uuid": CONV_A, "name": MARK, "summary": MARK + " summary", "created_at": "2026-11-01T10:00:00.000000Z",
              "updated_at": a_updated, "account": {"uuid": "cccccccc-0000-4000-8000-000000000009"},
              "chat_messages": msgs}
    conv_b = {"uuid": CONV_B, "name": MARK + " B", "summary": "", "created_at": "2026-11-02T12:00:00.000000Z",
              "updated_at": "2026-11-02T12:30:00.000000Z", "account": {"uuid": "cccccccc-0000-4000-8000-000000000009"},
              "chat_messages": [
                  _msg("20000000-0000-4000-8000-000000000001", ROOT, "human", "2026-11-02T12:00:00.000000Z",
                       [{"type": "text", "text": "h" * 7}]),
                  _msg("20000000-0000-4000-8000-000000000002", "20000000-0000-4000-8000-000000000001", "assistant",
                       "2026-11-02T12:30:00.000000Z", [{"type": "text", "text": "o" * 7}]),
              ]}
    return [conv_a, conv_b] if with_b else [conv_a]


def tool_input_chars() -> int:
    return len(json.dumps(TOOL_INPUT, ensure_ascii=False))


# expected characters (computed from the rule in §6.8.3, not from the code)
H1_IN = 35 + 70                       # text + attachment
A1_OUT = 35 + 70 + tool_input_chars()  # thinking + text + tool_use input
A1_IN = 35 + 7                        # tool_result texts
A1_THINK = 35
A1B_OUT = 35

USERS = {"uuid": "cccccccc-0000-4000-8000-000000000009", "full_name": MARK, "email_address": MARK + "@example.org"}


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def _dump(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def write_single(target: Path, convs=None) -> Path:
    """The older variant: one ZIP with conversations.json, users.json and projects.json."""
    convs = conversations() if convs is None else convs
    target.write_bytes(_zip_bytes({"conversations.json": _dump(convs), "users.json": _dump(USERS),
                                   "projects.json": _dump([{"uuid": CONV_A, "name": MARK}])}))
    return target


def manifest_files(convs=None) -> dict[str, bytes]:
    convs = conversations() if convs is None else convs
    manifest = {"instructions": MARK, "created_at": "2026-11-05T21:33:51Z", "total_files": 3, "version": "1.0",
                "data_files": [
                    {"batch_index": 0, "export_url": "https://example.org/x", "category": "light_metadata",
                     "part": 0, "filename": "light_metadata-000.zip"},
                    {"batch_index": 0, "export_url": "https://example.org/y", "category": "conversations",
                     "part": 0, "filename": "conversations-000.zip"},
                    {"batch_index": 0, "export_url": "https://example.org/z", "category": "memories",
                     "part": 0, "filename": "memories-000.zip"}]}
    return {
        "manifest-test-2026-11-05-21-33-51.json": _dump(manifest),
        "conversations-000.zip": _zip_bytes({"conversations.json": _dump(convs)}),
        "light_metadata-000.zip": _zip_bytes({"users.json": _dump(USERS), "login_history.json": _dump([MARK])}),
        "memories-000.zip": _zip_bytes({"memories/x.json": _dump({"memory": MARK})}),
    }


def write_manifest_folder(folder: Path, convs=None) -> Path:
    """The newer variant as downloaded: manifest plus one ZIP per category, loose in a folder."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in manifest_files(convs).items():
        (folder / name).write_bytes(data)
    return folder


def write_manifest_zip(target: Path, convs=None) -> Path:
    """The newer variant packed into one ZIP (manifest and part ZIPs inside)."""
    target.write_bytes(_zip_bytes(manifest_files(convs)))
    return target


def changed_a():
    return conversations(a_updated="2026-11-03T09:02:00.000000Z", extra_a=True)


def without_b():
    return copy.deepcopy(conversations(with_b=False))
