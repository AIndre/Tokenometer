"""Line parser for the Claude Code transcript format (Pflichtenheft §6.1a).

Used by the Claude Code source and - unchanged - by the Cowork source, which writes the same
format. Reads metadata and numbers only; message text is never touched (R-DS-1). From
message.content only the block *types* are looked at, never their text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from tokenometer.sources.numbers import bounded_int, count, finite
from tokenometer.models import ActivityEvent, Compaction, CostState, ProjectInfo, SessionInfo, UsageRecord
from tokenometer.sources.projects import display_name, project_key, project_path

# Only lines of these types are parsed at all (fast byte filter before json.loads).
_INTERESTING = re.compile(rb'"type"\s*:\s*"(assistant|user|system|api-request|custom-title|ai-title|cost-state)"')
_TURN_END_SYSTEM = {"turn_duration", "stop_hook_summary"}
_NOT_TURN_END_STOP = {None, "tool_use", "pause_turn"}
COWORK_ENTRYPOINT = "local-agent"


def _ts(value) -> str | None:
    if not isinstance(value, str) or len(value) < 19:
        return None
    if value.endswith("Z"):
        return value
    # Convert offset timestamps to UTC 'Z' form (not seen in practice, M1 §7.1).
    from datetime import datetime, timezone

    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _int(value) -> int:
    return count(value)  # bounded: 2**64 used to stop every later ingest (OverflowError in SQLite)


@dataclass
class ParseState:
    """Per-file state carried across lines of one read call."""

    source: str
    default_category: str
    source_path: str
    is_sidechain_file: bool = False
    effort_by_request: dict[str, str] = field(default_factory=dict)
    # uid -> requestRef of answers whose effort is still unknown; read_jsonl looks them up in api-request
    # lines that an earlier incremental read already consumed (the request precedes its answer)
    pending_refs: dict[str, str] = field(default_factory=dict)
    usage: dict[str, UsageRecord] = field(default_factory=dict)
    events: list[ActivityEvent] = field(default_factory=list)
    sessions: dict[str, SessionInfo] = field(default_factory=dict)
    projects: dict[str, ProjectInfo] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    cost_states: dict[str, CostState] = field(default_factory=dict)
    compactions: dict[str, Compaction] = field(default_factory=dict)  # uuid -> compaction
    last_model: str | None = None  # model of the last main-chain answer read in this file (for compactions)
    store_titles: bool = False
    lines: int = 0
    broken: int = 0
    dropped: int = 0
    multi_iterations: int = 0

    def session_key(self, session_id: str) -> str:
        return f"{self.source}:{session_id}"


def parse_line(raw: bytes, st: ParseState) -> None:
    st.lines += 1
    stripped = raw.strip()
    if not (stripped.startswith(b"{") and stripped.endswith(b"}")):
        st.broken += 1  # cheap structural check so skipped lines are still counted when broken
        return
    if not _INTERESTING.search(raw):
        return
    try:
        obj = json.loads(raw)
    except (ValueError, RecursionError):  # RecursionError: absurdly deep nesting
        st.broken += 1
        return
    if not isinstance(obj, dict):
        st.broken += 1
        return
    kind = obj.get("type")
    if kind == "api-request":
        _api_request(obj, st)
        return
    if kind == "cost-state":
        _cost_state(obj, st)
        return
    if kind in ("custom-title", "ai-title"):
        if st.store_titles:
            sid, title = obj.get("sessionId"), obj.get("customTitle") or obj.get("aiTitle")
            if isinstance(sid, str) and isinstance(title, str):
                st.titles[sid] = title[:200]
        return

    session_id = obj.get("sessionId")
    ts = _ts(obj.get("timestamp"))
    if not isinstance(session_id, str) or ts is None:
        return
    copied_from = obj.get("session_id")
    is_copy = isinstance(copied_from, str) and copied_from != session_id
    entrypoint = obj.get("entrypoint") if isinstance(obj.get("entrypoint"), str) else None
    category = "cowork" if entrypoint == COWORK_ENTRYPOINT else st.default_category
    skey = st.session_key(session_id)
    cwd = obj.get("cwd") if isinstance(obj.get("cwd"), str) else None
    pkey = project_key(cwd) if cwd else None

    if not is_copy:
        _touch_session(st, skey, category, cwd, pkey, entrypoint, ts)

    if kind == "assistant":
        message = obj.get("message")
        if not isinstance(message, dict):
            return
        turn_end = message.get("stop_reason") not in _NOT_TURN_END_STOP
        if not is_copy:
            st.events.append(ActivityEvent(skey, ts, "turn_end" if turn_end else "working"))
        _assistant(obj, message, st, skey, ts, category, pkey, is_copy)
    elif kind == "user" and not is_copy:
        st.events.append(ActivityEvent(skey, ts, "working"))
    elif kind == "system" and not is_copy:
        turn_end = obj.get("subtype") in _TURN_END_SYSTEM
        st.events.append(ActivityEvent(skey, ts, "turn_end" if turn_end else "working"))
        if obj.get("subtype") == "compact_boundary":
            _compaction(obj, st, skey, ts)


def _compaction(obj: dict, st: ParseState, skey: str, ts: str) -> None:
    """Numbers of a compact_boundary line; `content` (the summary notice) is never touched (R-DS-1)."""
    uid, meta = obj.get("uuid"), obj.get("compactMetadata")
    if not isinstance(uid, str) or not isinstance(meta, dict):
        return
    trigger = meta.get("trigger") if isinstance(meta.get("trigger"), str) else None
    st.compactions[uid] = Compaction(
        session_key=skey, uuid=uid, ts=ts, trigger=trigger[:20] if trigger else None, model=st.last_model,
        pre_tokens=_int(meta.get("preTokens")), post_tokens=_int(meta.get("postTokens")),
        duration_ms=_int(meta.get("durationMs")), source_path=st.source_path,
    )


def _api_request(obj: dict, st: ParseState) -> None:
    rid, params = obj.get("id"), obj.get("params")
    if isinstance(rid, str) and isinstance(params, dict):
        cfg = params.get("output_config")
        if isinstance(cfg, dict) and isinstance(cfg.get("effort"), str):
            st.effort_by_request[rid] = cfg["effort"]


def _cost_state(obj: dict, st: ParseState) -> None:
    sid, total = obj.get("sessionId"), obj.get("totalCostUSD")
    total = finite(total)
    if not isinstance(sid, str) or total is None or total < 0:
        return
    usage: dict[str, dict[str, float]] = {}
    model_usage = obj.get("modelUsage")
    if isinstance(model_usage, dict):
        for model, values in model_usage.items():
            if isinstance(model, str) and isinstance(values, dict):
                usage[model] = {k: finite(v) for k, v in values.items()
                                if isinstance(k, str) and finite(v) is not None}
    start = obj.get("startTime")
    api = obj.get("totalAPIDuration")
    skey = st.session_key(sid)
    previous = st.cost_states.get(skey)
    if previous is None or float(total) >= previous.total_cost_usd:  # totals only grow; last line wins
        st.cost_states[skey] = CostState(
            session_key=skey,
            start_time_ms=bounded_int(start),
            total_cost_usd=float(total),
            api_duration_ms=bounded_int(api) or 0,
            has_unknown_model_cost=obj.get("hasUnknownModelCost") is True,
            model_usage=usage,
            source_path=st.source_path,
        )


def _touch_session(st, skey, category, cwd, pkey, entrypoint, ts) -> None:
    info = st.sessions.get(skey)
    if info is None:
        info = SessionInfo(skey, st.source, category, project_key=pkey, cwd=cwd, entrypoint=entrypoint,
                           first_ts=ts, last_ts=ts)
        st.sessions[skey] = info
    else:
        info.first_ts = min(info.first_ts, ts) if info.first_ts else ts
        info.last_ts = max(info.last_ts, ts) if info.last_ts else ts
        if info.project_key is None and pkey:
            info.project_key, info.cwd = pkey, cwd
        if info.entrypoint is None and entrypoint:
            info.entrypoint = entrypoint
    if pkey and pkey not in st.projects:
        path = project_path(cwd)
        st.projects[pkey] = ProjectInfo(pkey, display_name(path), path)


def _assistant(obj, message, st: ParseState, skey, ts, category, pkey, is_copy) -> None:
    model = message.get("model")
    usage = message.get("usage")
    if not isinstance(model, str) or not isinstance(usage, dict):
        st.dropped += 1
        return
    if model == "<synthetic>":
        st.dropped += 1
        return
    if not (obj.get("isSidechain") or st.is_sidechain_file):
        st.last_model = model
        for comp in st.compactions.values():  # compaction before the first answer of this chunk
            if comp.model is None:
                comp.model = model
    mid = message.get("id")
    rid = obj.get("requestId")
    if isinstance(mid, str) and isinstance(rid, str):
        uid = f"anthropic:{mid}:{rid}"
    elif isinstance(mid, str):
        uid = f"anthropic:{mid}"
    elif isinstance(obj.get("uuid"), str):
        uid = f"{st.source}:uuid:{obj['uuid']}"
    else:
        st.dropped += 1
        return

    cc = usage.get("cache_creation")
    total_write = _int(usage.get("cache_creation_input_tokens"))
    if isinstance(cc, dict):
        w1h = _int(cc.get("ephemeral_1h_input_tokens"))
        w5m = _int(cc.get("ephemeral_5m_input_tokens"))
        w5m += max(0, total_write - w1h - w5m)
    else:
        w1h, w5m = 0, total_write
    details = usage.get("output_tokens_details")
    stu = usage.get("server_tool_use")
    iterations = usage.get("iterations")
    if isinstance(iterations, list) and len(iterations) > 1:
        st.multi_iterations += 1

    effort, effort_source = None, "unknown"
    ref = obj.get("requestRef") if isinstance(obj.get("requestRef"), str) else None
    for candidate in (obj.get("effort"), obj.get("perTurnEffort"), st.effort_by_request.get(ref) if ref else None):
        if isinstance(candidate, str) and candidate:
            effort, effort_source = candidate, "log"
            break

    record = UsageRecord(
        uid=uid,
        source=st.source,
        category=category,
        session_key=skey,
        ts=ts,
        model=model,
        project_key=pkey,
        requested_model=obj.get("requestedModel") if isinstance(obj.get("requestedModel"), str) else None,
        effort=effort,
        effort_source=effort_source,
        input=_int(usage.get("input_tokens")),
        output=_int(usage.get("output_tokens")),
        cache_write_5m=w5m,
        cache_write_1h=w1h,
        cache_read=_int(usage.get("cache_read_input_tokens")),
        thinking=_int(details.get("thinking_tokens")) if isinstance(details, dict) else 0,
        web_search=_int(stu.get("web_search_requests")) if isinstance(stu, dict) else 0,
        web_fetch=_int(stu.get("web_fetch_requests")) if isinstance(stu, dict) else 0,
        speed=usage.get("speed") if isinstance(usage.get("speed"), str) else None,
        service_tier=usage.get("service_tier") if isinstance(usage.get("service_tier"), str) else None,
        is_sidechain=bool(obj.get("isSidechain")) or st.is_sidechain_file,
        is_copy=is_copy,
        client_version=obj.get("version") if isinstance(obj.get("version"), str) else None,
        source_path=st.source_path,
    )
    previous = st.usage.get(uid)
    if previous is None or _better(record, previous):
        if previous is not None:
            if not record.effort:
                record.effort, record.effort_source = previous.effort, previous.effort_source
            if previous.is_copy == record.is_copy and previous.ts < record.ts:
                record.ts = previous.ts  # a response is dated by its first line
        st.usage[uid] = record
    elif previous.ts > ts and previous.is_copy == is_copy:
        previous.ts = ts
    if ref and st.usage[uid].effort is None:
        st.pending_refs[uid] = ref


def _better(new: UsageRecord, old: UsageRecord) -> bool:
    """In-file dedup; mirrors the SQL rule closely enough for one file (store does the global merge)."""
    if new.output != old.output:
        return new.output > old.output
    if old.is_copy and not new.is_copy:
        return True
    return False
