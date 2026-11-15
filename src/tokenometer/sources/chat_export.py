"""Source `chat_export`: the claude.ai data export (Pflichtenheft §6.8.3, P6.4, P6.5).

Input is the export as the user received it, in either variant (measured on a real export,
05.11.2026):

- "single": one ZIP with conversations.json (and users.json, projects ... next to it);
- "manifest": manifest-<...>.json plus one ZIP per category (conversations-000.zip, ...), either as
  loose files in a folder or packed together into one ZIP.

Only conversations*.json is ever read; users.json, memories, projects, frames and everything else are
never opened (`opened` records every opened file or ZIP member, R-DS-5). Of a conversation only uuid,
created_at and updated_at are kept; of a message uuid, parent, sender, times and *counts*: characters
per block type taken from content[] (never from the flat `text`, which holds placeholders), blocks per
type, attachment characters. No text, no title, no summary (R-DS-1). The export has no model and no
token numbers, so tokens are estimated: characters / chat_chars_per_token, marked `estimated = 1`.

Estimation per assistant message (one usage record each, all branches count, Frage 5):
  output   = (text + thinking + tool_use input) characters / factor;  thinking = thinking / factor
  input    = (characters the model read in this turn: every human message since the previous answer,
              tool results, injected prompt blocks, attachment text) / factor
  The conversation history the model re-reads on every turn ("context") is not estimated.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from tokenometer.models import ActivityEvent, SessionInfo, UsageRecord
from tokenometer.store.db import Store, utc_now

SOURCE = "chat_export"
CATEGORY = "chat"
UNKNOWN_MODEL = "unknown"
ROOT_PARENT = "00000000-0000-4000-8000-000000000000"
_CONVERSATIONS = re.compile(r"(^|/)conversations(-\d+)?\.json$")
_CONVERSATION_ZIP = re.compile(r"(^|/)conversations-\d+\.zip$")
_MANIFEST = re.compile(r"(^|/)manifest[^/]*\.json$")
NEVER_OPEN = ("users.json",)
# Members are read into memory: a declared size above this is no real export (or a zip bomb) - refused.
MAX_MEMBER_BYTES = 2 * 1024**3
# what a damaged or unusual ZIP raises besides BadZipFile: encrypted members, unknown compression, ...
_ZIP_ERRORS = (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, EOFError)

# characters the model produced vs. characters it read (per block type of content[])
OUT_KINDS = ("text", "thinking", "tool_use")
IN_KINDS = ("tool_result", "injected_prompt_block", "attachments")


class ExportError(Exception):
    """The given path is no claude.ai export; message key for the translator in args[0]."""


# -- reading the export --------------------------------------------------------------------------------
@dataclass
class ExportInput:
    path: str
    variant: str  # single | manifest
    sha256: str
    export_created_at: str | None  # manifest created_at; single: None (see newest_update)
    parts: list[tuple[str, bytes]] = field(default_factory=list)  # (member name, raw JSON) - never kept
    opened: list[str] = field(default_factory=list)


def _sha256_files(files: Iterable[Path]) -> str:
    h = hashlib.sha256()
    for f in files:
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def _manifest_info(raw: bytes) -> tuple[str | None, list[str]]:
    """created_at and the file names of category "conversations" (only these two fields are used)."""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        return None, []
    if not isinstance(data, dict):
        return None, []
    files = data.get("data_files") if isinstance(data.get("data_files"), list) else []
    # only a bare file name that looks like a conversation ZIP: "..\\x.zip" or "C:\\x.zip" must not lead
    # outside the export folder (R-DS-5: only the export itself is opened)
    names = [f["filename"] for f in files
             if isinstance(f, dict) and f.get("category") == "conversations" and isinstance(f.get("filename"), str)
             and re.fullmatch(r"conversations-\d+\.zip", f["filename"])]
    created = data.get("created_at") if isinstance(data.get("created_at"), str) else None
    return created, names


def _member(z: zipfile.ZipFile, name: str) -> bytes:
    if z.getinfo(name).file_size > MAX_MEMBER_BYTES:
        raise ExportError("chat.error.too_large")
    return z.read(name)


def _read_zip(z: zipfile.ZipFile, label: str, inp: ExportInput, depth: int = 0) -> None:
    names = z.namelist()
    manifests = [n for n in names if _MANIFEST.search(n)]
    wanted_zips: list[str] | None = None
    if manifests:
        inp.variant = "manifest"
        inp.opened.append(f"{label}::{manifests[0]}")
        created, files = _manifest_info(_member(z, manifests[0]))
        inp.export_created_at = inp.export_created_at or created
        wanted_zips = files or None
    for name in names:
        base = name.rsplit("/", 1)[-1]
        if base in NEVER_OPEN:
            continue
        if _CONVERSATIONS.search(name):
            inp.opened.append(f"{label}::{name}")
            inp.parts.append((name, _member(z, name)))
        elif depth == 0 and _CONVERSATION_ZIP.search(name) and (wanted_zips is None or base in wanted_zips):
            inp.variant = "manifest"
            inp.opened.append(f"{label}::{name}")
            with zipfile.ZipFile(io.BytesIO(_member(z, name))) as inner:
                _read_zip(inner, f"{label}::{name}", inp, depth + 1)


def open_export(path: str | Path) -> ExportInput:
    """Find and read the conversation files of an export (ZIP, folder, manifest or conversations.json)."""
    p = Path(path)
    if not p.exists():
        raise ExportError("chat.error.not_found")
    if p.is_file() and _MANIFEST.search(p.name):
        p = p.parent
    if p.is_dir():
        manifests = sorted(x for x in p.iterdir() if x.is_file() and _MANIFEST.search(x.name))
        created, names = (None, [])
        if manifests:
            created, names = _manifest_info(manifests[-1].read_bytes())
        zips = [p / n for n in names if (p / n).is_file()] or sorted(
            x for x in p.iterdir() if x.is_file() and _CONVERSATION_ZIP.search(x.name))
        loose = sorted(x for x in p.iterdir() if x.is_file() and _CONVERSATIONS.search(x.name))
        if not zips and not loose:
            # an unpacked "single" export, or a folder holding one export ZIP
            outer = sorted(x for x in p.iterdir() if x.is_file() and x.suffix.lower() == ".zip")
            if len(outer) == 1:
                return open_export(outer[0])
            raise ExportError("chat.error.no_conversations")
        inp = ExportInput(str(p), "manifest" if zips else "single",
                          _sha256_files(manifests[-1:] + zips + loose), created)
        if manifests:
            inp.opened.append(str(manifests[-1]))
        for z in zips:
            inp.opened.append(str(z))
            try:
                with zipfile.ZipFile(z) as zf:
                    _read_zip(zf, str(z), inp, depth=1)
            except _ZIP_ERRORS:
                raise ExportError("chat.error.bad_zip") from None
        for f in loose:
            inp.opened.append(str(f))
            inp.parts.append((f.name, f.read_bytes()))
    elif p.suffix.lower() == ".zip":
        inp = ExportInput(str(p), "single", _sha256_files([p]), None)
        try:
            with zipfile.ZipFile(p) as zf:
                _read_zip(zf, str(p), inp)
        except _ZIP_ERRORS:
            raise ExportError("chat.error.bad_zip") from None
    elif _CONVERSATIONS.search(p.name):
        inp = ExportInput(str(p), "single", _sha256_files([p]), None)
        inp.opened.append(str(p))
        inp.parts.append((p.name, p.read_bytes()))
    else:
        raise ExportError("chat.error.no_conversations")
    if not inp.parts:
        raise ExportError("chat.error.no_conversations")
    return inp


# -- counting ------------------------------------------------------------------------------------------
@dataclass
class ChatMessage:
    uuid: str
    parent: str | None
    sender: str
    created_at: str | None
    updated_at: str | None
    chars: dict[str, int]  # characters per kind (block type, "attachments", "text_fallback")
    blocks: dict[str, int]  # blocks per type
    on_main_path: bool = False

    @property
    def chars_out(self) -> int:
        return sum(self.chars.get(k, 0) for k in OUT_KINDS) if self.sender == "assistant" else 0

    @property
    def chars_in(self) -> int:
        if self.sender == "assistant":
            return sum(self.chars.get(k, 0) for k in IN_KINDS)
        return sum(self.chars.values())  # everything a human message holds is read by the model


@dataclass
class ChatConversation:
    uuid: str
    created_at: str | None
    updated_at: str | None
    messages: list[ChatMessage]


def _len(v: Any) -> int:
    return len(v) if isinstance(v, str) else 0


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []  # a number or text where a list belongs is simply empty


def _tool_result_chars(content: Any) -> int:
    if isinstance(content, str):
        return len(content)
    total = 0
    for item in content if isinstance(content, list) else []:
        if isinstance(item, dict):
            total += _len(item.get("text"))
        elif isinstance(item, str):
            total += len(item)
    return total


def count_blocks(content: Any) -> tuple[dict[str, int], dict[str, int]]:
    """(characters per kind, blocks per type) of a message's content[]; texts are only measured."""
    chars: dict[str, int] = {}
    blocks: dict[str, int] = {}
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        kind = b.get("type") if isinstance(b.get("type"), str) else "unknown"
        kind = kind if re.fullmatch(r"[a-z_]{1,40}", kind) else "unknown"
        blocks[kind] = blocks.get(kind, 0) + 1
        if kind == "text":
            n = _len(b.get("text"))
        elif kind == "thinking":
            n = _len(b.get("thinking"))
        elif kind == "tool_use":
            n = len(json.dumps(b.get("input"), ensure_ascii=False)) if b.get("input") is not None else 0
        elif kind == "tool_result":
            n = _tool_result_chars(b.get("content"))
        elif kind == "injected_prompt_block":
            n = _len(b.get("prompt"))
        else:  # image, document, token_budget, flag, ...: nothing to count
            n = _len(b.get("text"))
        if n:
            chars[kind] = chars.get(kind, 0) + n
    return chars, blocks


def _iso(value: Any) -> str | None:
    """Export times like 2026-11-05T21:33:51.123456Z -> UTC text with Z and milliseconds."""
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _uuid(value: Any) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[0-9A-Za-z_-]{8,80}", value) else None


def mark_main_path(messages: list[ChatMessage]) -> None:
    """Main path = newest leaf back to the root (§6.8.3: length of a conversation, Frage 5)."""
    by_id = {m.uuid: m for m in messages}
    has_child = {m.parent for m in messages if m.parent}
    leaves = [m for m in messages if m.uuid not in has_child]
    if not leaves:
        return
    leaf = max(enumerate(leaves), key=lambda im: (im[1].created_at or "", im[0]))[1]
    seen: set[str] = set()
    cur: ChatMessage | None = leaf
    while cur is not None and cur.uuid not in seen:
        cur.on_main_path = True
        seen.add(cur.uuid)
        cur = by_id.get(cur.parent) if cur.parent else None


def parse_conversations(raw: bytes) -> list[ChatConversation]:
    """Counts of every conversation in one conversations*.json; the parsed JSON is dropped right away."""
    data = json.loads(raw.decode("utf-8-sig"))
    out: list[ChatConversation] = []
    for c in data if isinstance(data, list) else []:
        if not isinstance(c, dict) or not _uuid(c.get("uuid")):
            continue
        msgs = []
        for m in _list(c.get("chat_messages")):
            if not isinstance(m, dict) or not _uuid(m.get("uuid")):
                continue
            content = m.get("content")
            chars, blocks = count_blocks(content)
            if not content:  # very old exports: no content[], only the flat text
                n = _len(m.get("text"))
                if n:
                    chars["text"] = n
                    blocks["text"] = 1
            att = sum(_len(a.get("extracted_content")) for a in _list(m.get("attachments")) if isinstance(a, dict))
            if att:
                chars["attachments"] = att
            sender = m.get("sender") if m.get("sender") in ("human", "assistant") else "unknown"
            parent = _uuid(m.get("parent_message_uuid"))
            msgs.append(ChatMessage(m["uuid"], None if parent == ROOT_PARENT else parent, sender,
                                    _iso(m.get("created_at")), _iso(m.get("updated_at")), chars, blocks))
        mark_main_path(msgs)
        out.append(ChatConversation(c["uuid"], _iso(c.get("created_at")), _iso(c.get("updated_at")), msgs))
    del data
    return out


# -- storing -------------------------------------------------------------------------------------------
@dataclass
class ImportReport:
    path: str
    variant: str
    sha256: str
    export_created_at: str | None
    newest_update: str | None
    conversations: int = 0
    messages: int = 0
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    missing: int = 0  # in the database, but not in this export (newly marked)
    missing_total: int = 0  # all conversations currently marked missing
    returned: int = 0  # were missing, are back
    usage_records: int = 0  # estimated records of all imported conversations after this import
    estimated_tokens: int = 0
    chars_per_token: float = 3.5
    same_as_import: str | None = None  # this checksum was imported before at ...
    older_than_last: bool = False  # older export than the last one: nothing marked missing
    seconds: float = 0.0
    opened: list[str] = field(default_factory=list)


def session_key(conv_uuid: str) -> str:
    return f"{SOURCE}:{conv_uuid}"


def import_export(store: Store, path: str | Path, chars_per_token: float) -> ImportReport:
    started = datetime.now(timezone.utc)
    inp = open_export(path)
    convs: dict[str, ChatConversation] = {}
    for _name, raw in inp.parts:
        for c in parse_conversations(raw):
            convs[c.uuid] = c
    inp.parts.clear()  # raw JSON is not kept
    newest = max((c.updated_at for c in convs.values() if c.updated_at), default=None)
    rep = ImportReport(inp.path, inp.variant, inp.sha256, _iso(inp.export_created_at), newest,
                       chars_per_token=chars_per_token, opened=list(inp.opened))
    export_time = rep.export_created_at or newest or utc_now()
    prev = store.conn.execute("SELECT imported_at FROM chat_imports WHERE sha256 = ? ORDER BY id LIMIT 1",
                              (inp.sha256,)).fetchone()
    rep.same_as_import = prev[0] if prev else None
    last = store.conn.execute("SELECT MAX(COALESCE(export_created_at, newest_update)) FROM chat_imports").fetchone()[0]
    rep.older_than_last = bool(last and export_time < last)

    known = {r[0]: (r[1], r[2]) for r in store.conn.execute(
        "SELECT conv_uuid, updated_at, missing_since FROM chat_conversations")}
    sessions, events = [], []
    for c in convs.values():
        rep.conversations += 1
        rep.messages += len(c.messages)
        old = known.get(c.uuid)
        if old is not None and old[1] is not None:
            rep.returned += 1
        if old is not None and old[0] == c.updated_at:
            rep.unchanged += 1
            store.conn.execute("UPDATE chat_conversations SET missing_since = NULL, last_seen = ? WHERE conv_uuid = ?",
                               (export_time, c.uuid))
            continue
        if old is None:
            rep.new += 1
        else:
            rep.changed += 1
        main = sum(1 for m in c.messages if m.on_main_path)
        store.conn.execute(
            "INSERT INTO chat_conversations (conv_uuid, created_at, updated_at, messages, main_path_messages, "
            "first_seen, last_seen, missing_since) VALUES (?, ?, ?, ?, ?, ?, ?, NULL) "
            "ON CONFLICT(conv_uuid) DO UPDATE SET created_at = excluded.created_at, updated_at = excluded.updated_at, "
            "messages = excluded.messages, main_path_messages = excluded.main_path_messages, "
            "last_seen = excluded.last_seen, missing_since = NULL",
            (c.uuid, c.created_at, c.updated_at, len(c.messages), main, export_time, export_time))
        store.conn.executemany(
            "INSERT INTO chat_messages (conv_uuid, msg_uuid, parent_uuid, sender, created_at, updated_at, model, "
            "chars_in, chars_out, chars_thinking, chars, blocks, on_main_path) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(conv_uuid, msg_uuid) DO UPDATE SET parent_uuid = excluded.parent_uuid, sender = excluded.sender, "
            "created_at = excluded.created_at, updated_at = excluded.updated_at, chars_in = excluded.chars_in, "
            "chars_out = excluded.chars_out, chars_thinking = excluded.chars_thinking, chars = excluded.chars, "
            "blocks = excluded.blocks, on_main_path = excluded.on_main_path",
            [(c.uuid, m.uuid, m.parent, m.sender, m.created_at, m.updated_at, m.chars_in, m.chars_out,
              m.chars.get("thinking", 0) if m.sender == "assistant" else 0,
              json.dumps(m.chars, sort_keys=True), json.dumps(m.blocks, sort_keys=True), int(m.on_main_path))
             for m in c.messages])
        times = [m.created_at for m in c.messages if m.created_at]
        sessions.append(SessionInfo(session_key(c.uuid), SOURCE, CATEGORY, entrypoint="claude.ai",
                                    first_ts=min(times, default=c.created_at), last_ts=max(times, default=c.updated_at)))
        events += [ActivityEvent(session_key(c.uuid), m.created_at, "turn_end" if m.sender == "assistant" else "working")
                   for m in c.messages if m.created_at]
    store.upsert_sessions(sessions)
    store.insert_activity(events)

    if not rep.older_than_last:
        gone = [k for k, (_u, missing) in known.items() if k not in convs and missing is None]
        store.conn.executemany("UPDATE chat_conversations SET missing_since = ? WHERE conv_uuid = ?",
                               [(export_time, k) for k in gone])
        rep.missing = len(gone)
    rep.missing_total = store.conn.execute(
        "SELECT COUNT(*) FROM chat_conversations WHERE missing_since IS NOT NULL").fetchone()[0]
    rep.usage_records, rep.estimated_tokens = rebuild_usage(store, chars_per_token)
    rep.seconds = (datetime.now(timezone.utc) - started).total_seconds()
    store.conn.execute(
        "INSERT INTO chat_imports (imported_at, source_path, variant, sha256, export_created_at, newest_update, "
        "conversations, messages, new, changed, unchanged, missing, returned, chars_per_token, seconds) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (utc_now(), rep.path, rep.variant, rep.sha256, rep.export_created_at, rep.newest_update, rep.conversations,
         rep.messages, rep.new, rep.changed, rep.unchanged, rep.missing, rep.returned, chars_per_token,
         round(rep.seconds, 3)))
    store.commit()
    return rep


def estimate(chars: int, chars_per_token: float) -> int:
    return int(round(chars / chars_per_token)) if chars > 0 else 0


def rebuild_usage(store: Store, chars_per_token: float) -> tuple[int, int]:
    """(Re)write the estimated usage records of all imported messages with the given factor (P6.5).

    One record per assistant message; its input includes the human message it answers (every retry
    of the same prompt read it again). Returns (records, estimated tokens)."""
    rows = store.conn.execute(
        "SELECT conv_uuid, msg_uuid, parent_uuid, sender, created_at, chars_in, chars_out, chars_thinking "
        "FROM chat_messages").fetchall()
    by_id = {(r["conv_uuid"], r["msg_uuid"]): r for r in rows}
    records = []
    for r in rows:
        if r["sender"] != "assistant" or not r["created_at"]:
            continue
        # every human message since the previous answer was read (claude.ai stores injected prompt blocks
        # as separate human messages right before the prompt; measured: 2,858 human vs 2,519 answers)
        chars_in, seen = r["chars_in"], set()
        parent = by_id.get((r["conv_uuid"], r["parent_uuid"])) if r["parent_uuid"] else None
        while parent is not None and parent["sender"] == "human" and parent["msg_uuid"] not in seen:
            seen.add(parent["msg_uuid"])
            chars_in += parent["chars_in"]
            parent = by_id.get((r["conv_uuid"], parent["parent_uuid"])) if parent["parent_uuid"] else None
        records.append(UsageRecord(
            uid=f"{SOURCE}:{r['conv_uuid']}:{r['msg_uuid']}", source=SOURCE, category=CATEGORY,
            session_key=session_key(r["conv_uuid"]), ts=r["created_at"], model=UNKNOWN_MODEL,
            input=estimate(chars_in, chars_per_token), output=estimate(r["chars_out"], chars_per_token),
            thinking=estimate(r["chars_thinking"], chars_per_token), estimated=True))
    store.conn.execute("DELETE FROM usage WHERE source = ?", (SOURCE,))
    store.upsert_usage(records)
    store.conn.execute("INSERT INTO meta (key, value) VALUES ('chat_chars_per_token', ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (repr(float(chars_per_token)),))
    return len(records), sum(r.input + r.output for r in records)


def ensure_factor(store: Store, chars_per_token: float) -> bool:
    """Re-estimate when the configured factor differs from the one the records were made with."""
    row = store.conn.execute("SELECT value FROM meta WHERE key = 'chat_chars_per_token'").fetchone()
    if row is None or float(row[0]) == float(chars_per_token):
        return False
    rebuild_usage(store, chars_per_token)
    store.commit()
    return True
