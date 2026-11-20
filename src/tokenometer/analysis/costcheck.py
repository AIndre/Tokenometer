"""Cross-check against Claude Code's own cost figures (`cost-state`, Pflichtenheft §6.1a, P2.5).

Only sessions that have a cost-state line are compared one to one; everything else is reported
separately, so a different session set never looks like a price difference.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from tokenometer.pricing.prices import PriceTable
from tokenometer.store.db import AUDIT_UID_PREFIX, COMPACTION_UID_PREFIX, HIDDEN_UID_SUFFIX, Store

# cost-state modelUsage field -> our token column
CS_TOKEN_FIELDS = {
    "inputTokens": "input",
    "outputTokens": "output",
    "cacheReadInputTokens": "cache_read",
    "cacheCreationInputTokens": "cache_write",
}


def _empty() -> dict[str, float]:
    return {"cost_usd": 0.0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "records": 0}


def cost_state_check(store: Store, prices: PriceTable) -> dict[str, Any]:
    cs_rows = store.conn.execute("SELECT session_key, total_cost_usd, api_duration_ms, model_usage FROM cost_state").fetchall()
    cs_total = {r["session_key"]: r["total_cost_usd"] for r in cs_rows}

    ours_session: dict[str, float] = defaultdict(float)
    ours_model_matched: dict[str, dict[str, float]] = defaultdict(_empty)
    no_price = 0
    sql = ("SELECT session_key, model, input, output, cache_write_5m, cache_write_1h, cache_read, web_search, speed "
           "FROM usage")
    for r in store.conn.execute(sql):
        cost = prices.cost(r["model"], input=r["input"], output=r["output"], cache_write_5m=r["cache_write_5m"],
                           cache_write_1h=r["cache_write_1h"], cache_read=r["cache_read"],
                           web_search=r["web_search"], speed=r["speed"])
        if cost.usd is None:
            no_price += 1
            continue
        ours_session[r["session_key"]] += cost.usd
        if r["session_key"] in cs_total:
            m = ours_model_matched[r["model"]]
            m["cost_usd"] += cost.usd
            m["input"] += r["input"]
            m["output"] += r["output"]
            m["cache_read"] += r["cache_read"]
            m["cache_write"] += r["cache_write_5m"] + r["cache_write_1h"]
            m["records"] += 1

    cs_model: dict[str, dict[str, float]] = defaultdict(_empty)
    for r in cs_rows:
        if r["session_key"] not in ours_session:
            continue
        for model, values in json.loads(r["model_usage"] or "{}").items():
            m = cs_model[model]
            m["cost_usd"] += float(values.get("costUSD", 0) or 0)
            for cs_field, ours_field in CS_TOKEN_FIELDS.items():
                m[ours_field] += int(values.get(cs_field, 0) or 0)

    matched = [k for k in cs_total if k in ours_session]
    # Per-session agreement is the meaningful signal: cost-state totals are carried over on resume and
    # sometimes restart, so the sums differ even when every request is counted right (docs/abgleich-cost-state.md).
    within_1pct = sum(1 for k in matched if cs_total[k] and abs(ours_session[k] / cs_total[k] - 1) <= 0.01)
    exact = sum(1 for k in matched if abs(ours_session[k] - cs_total[k]) < 0.01)
    cs_matched = sum(cs_total[k] for k in matched)
    ours_matched = sum(ours_session[k] for k in matched)
    unmatched = [k for k in ours_session if k not in cs_total]
    models = sorted(set(cs_model) | set(ours_model_matched))
    return {
        "sessions_with_cost_state": len(cs_total),
        "sessions_with_usage": len(ours_session),
        "matched_sessions": len(matched),
        "matched_within_1pct": within_1pct,
        "matched_exact_cent": exact,
        "cost_state_only_sessions": len(cs_total) - len(matched),
        "cost_state_total_usd": round(sum(cs_total.values()), 6),
        "cost_state_matched_usd": round(cs_matched, 6),
        "ours_matched_usd": round(ours_matched, 6),
        "difference_pct": round((ours_matched / cs_matched - 1) * 100, 3) if cs_matched else None,
        "ours_without_cost_state_usd": round(sum(ours_session[k] for k in unmatched), 6),
        "sessions_without_cost_state": len(unmatched),
        "ours_total_usd": round(sum(ours_session.values()), 6),
        "no_price_records": no_price,
        "api_duration_hours": round(sum(r["api_duration_ms"] for r in cs_rows) / 3.6e6, 3),
        "by_model": [
            {"model": m, "cost_state": dict(cs_model.get(m, _empty())), "ours": dict(ours_model_matched.get(m, _empty()))}
            for m in models
        ],
        "prices": {"source": prices.source, "as_of": prices.as_of},
    }


def cowork_audit_check(store: Store, prices: PriceTable) -> dict[str, Any]:
    """Cowork: sum of audit.jsonl total_cost_usd per session vs. our cost from transcript tokens
    (plus background-model rows from modelUsage), §6.8.1, P6.2, A6.3."""
    audit: dict[str, dict[str, float]] = defaultdict(lambda: {"usd": 0.0, "turns": 0, "ms": 0.0, "api_ms": 0.0,
                                                              "errors": 0})
    audit_model: dict[str, float] = defaultdict(float)
    for r in store.conn.execute("SELECT session_key, total_cost_usd, duration_ms, duration_api_ms, is_error, "
                                "model_usage FROM audit_results"):
        a = audit[r["session_key"]]
        a["usd"] += r["total_cost_usd"]
        a["turns"] += 1
        a["ms"] += r["duration_ms"] or 0
        a["api_ms"] += r["duration_api_ms"] or 0
        a["errors"] += r["is_error"]
        for model, v in json.loads(r["model_usage"] or "{}").items():
            audit_model[model] += float(v.get("costUSD") or 0)
    ours: dict[str, float] = defaultdict(float)
    ours_bg: dict[str, float] = defaultdict(float)
    ours_model: dict[str, float] = defaultdict(float)
    bg_records = hidden_records = 0
    hidden_usd = 0.0
    no_price = 0
    for r in store.conn.execute("SELECT uid, session_key, model, input, output, cache_write_5m, cache_write_1h, "
                                "cache_read, web_search, speed FROM usage WHERE source = 'cowork_local'"):
        cost = prices.cost(r["model"], input=r["input"], output=r["output"], cache_write_5m=r["cache_write_5m"],
                           cache_write_1h=r["cache_write_1h"], cache_read=r["cache_read"],
                           web_search=r["web_search"], speed=r["speed"])
        background = r["uid"].startswith(AUDIT_UID_PREFIX)
        hidden = background and r["uid"].endswith(HIDDEN_UID_SUFFIX)
        bg_records += background and not hidden
        hidden_records += hidden
        if cost.usd is None:
            no_price += 1
            continue
        if hidden:
            hidden_usd += cost.usd if r["session_key"] in audit else 0.0
        (ours_bg if background else ours)[r["session_key"]] += cost.usd
        if r["session_key"] in audit:
            ours_model[r["model"]] += cost.usd
    matched = [k for k in audit if k in ours or k in ours_bg]
    audit_usd = sum(audit[k]["usd"] for k in matched)
    ours_usd = sum(ours[k] + ours_bg[k] for k in matched)
    within = sum(1 for k in matched if audit[k]["usd"] and abs((ours[k] + ours_bg[k]) / audit[k]["usd"] - 1) <= 0.01)
    # A6.3: turns whose transcript holds more than modelUsage contain an aborted turn without result line
    # (Cowork never billed it in total_cost_usd, the transcript has it); turns with less hold hidden requests.
    turn_tokens: dict[str, dict[str, dict[str, int]]] = {}
    turns_more = turns_less = 0
    for turn in store.audit_turns():
        m = turn_tokens.setdefault(turn["model"], {"transcript": defaultdict(int), "audit": defaultdict(int)})
        for k, v in turn["transcript"].items():
            m["transcript"][k] += v
        for k, v in turn["audit"].items():
            m["audit"][k] += v
        turns_more += any(turn["transcript"][k] > turn["audit"][k] for k in turn["audit"])
        turns_less += turn["requests"] > 0 and any(turn["transcript"][k] < turn["audit"][k] for k in turn["audit"])
    return {
        "sessions_with_audit": len(audit),
        "matched_sessions": len(matched),
        "matched_within_1pct": within,
        "turns": int(sum(a["turns"] for a in audit.values())),
        "error_turns": int(sum(a["errors"] for a in audit.values())),
        "audit_usd": round(audit_usd, 6),
        "ours_usd": round(ours_usd, 6),
        "ours_transcript_usd": round(sum(ours[k] for k in matched), 6),
        "ours_background_usd": round(sum(ours_bg[k] for k in matched) - hidden_usd, 6),
        "background_records": bg_records,
        "ours_hidden_usd": round(hidden_usd, 6),
        "hidden_records": hidden_records,
        "turns_transcript_more": turns_more,
        "turns_transcript_less": turns_less,
        "turn_tokens": {model: {side: dict(v) for side, v in sides.items()} for model, sides in sorted(turn_tokens.items())},
        "difference_pct": round((ours_usd / audit_usd - 1) * 100, 3) if audit_usd else None,
        "duration_hours": round(sum(a["ms"] for a in audit.values()) / 3.6e6, 3),
        "api_duration_hours": round(sum(a["api_ms"] for a in audit.values()) / 3.6e6, 3),
        "no_price_records": no_price,
        "by_model": [{"model": m, "audit_usd": round(audit_model.get(m, 0.0), 6), "ours_usd": round(ours_model.get(m, 0.0), 6)}
                     for m in sorted(set(audit_model) | set(ours_model))],
    }


# Cowork measurement (S14, docs/abgleich-cowork-audit.md): a compaction request reads about the whole context
# before it (preTokens) from the cache and writes a summary of on average 4,965 output tokens.
COMPACTION_OUTPUT_TOKENS = 5000
UNKNOWN_MODEL = "unknown"  # same placeholder as the chat export: no price


def _cost_state_model(store: Store, session_key: str) -> str | None:
    """Most expensive model in the session's cost-state modelUsage (no main-chain answer in the file)."""
    row = store.conn.execute("SELECT model_usage FROM cost_state WHERE session_key = ?", (session_key,)).fetchone()
    usage = json.loads(row["model_usage"] or "{}") if row is not None else {}
    ranked = sorted(((float(v.get("costUSD") or 0), m) for m, v in usage.items() if isinstance(v, dict)), reverse=True)
    return ranked[0][1] if ranked else None


def compaction_owners(store: Store, source: str) -> list[dict[str, Any]]:
    """One row per distinct compaction of `source`. A resumed session repeats the line (same uuid, same numbers)
    under its own sessionId; it is listed with the session that started first, ties by key (order-free)."""
    rows = store.conn.execute(
        "SELECT c.session_key, c.uuid, c.ts, c.trigger, c.model, c.pre_tokens, c.post_tokens, c.duration_ms "
        "FROM compactions c LEFT JOIN sessions s ON s.session_key = c.session_key WHERE c.session_key LIKE ? "
        "ORDER BY c.uuid, COALESCE(s.first_ts, c.ts), c.session_key", (source + ":%",)).fetchall()
    by_uuid: dict[str, list] = defaultdict(list)
    for r in rows:
        by_uuid[r["uuid"]].append(r)
    out = []
    for uuid, candidates in by_uuid.items():
        best = candidates[0]
        model = next((c["model"] for c in candidates if c["model"]), None)
        if model is None:  # file without a real answer (resumed context that failed): Claude Code's own bill
            model = next(filter(None, (_cost_state_model(store, c["session_key"]) for c in candidates)), None)
        if model is None:  # answer only in a later incremental chunk: the session's nearest answer
            hit = store.conn.execute(
                "SELECT model FROM usage WHERE session_key = ? AND is_sidechain = 0 AND estimated = 0 "
                "ORDER BY ts > ?, CASE WHEN ts <= ? THEN ts END DESC, ts LIMIT 1",
                (best["session_key"], best["ts"], best["ts"])).fetchone()
            model = hit["model"] if hit is not None else None
        out.append({"uuid": uuid, "session_key": best["session_key"], "ts": best["ts"], "trigger": best["trigger"],
                    "pre_tokens": best["pre_tokens"], "post_tokens": best["post_tokens"],
                    "duration_ms": best["duration_ms"], "model": model, "copies": len(candidates) - 1})
    return out


def compaction_usage_rows(store: Store) -> list[dict[str, Any]]:
    """Estimated usage of the Claude Code compactions (Frage 30, S17): cache read = preTokens, output =
    COMPACTION_OUTPUT_TOKENS, attributed to the owner session (its category and project). Cowork's are
    counted from audit.jsonl already (§6.8.1) and are never part of this."""
    out = []
    for c in compaction_owners(store, "claude_code"):
        s = store.conn.execute("SELECT category, project_key FROM sessions WHERE session_key = ?",
                               (c["session_key"],)).fetchone()
        out.append({"uuid": c["uuid"], "session_key": c["session_key"], "ts": c["ts"],
                    "category": s["category"] if s is not None else "code",
                    "project_key": s["project_key"] if s is not None else None,
                    "model": c["model"] or UNKNOWN_MODEL, "output": COMPACTION_OUTPUT_TOKENS,
                    "cache_read": c["pre_tokens"]})
    return out


def compaction_check(store: Store, prices: PriceTable | None) -> dict[str, Any]:
    """Claude Code compactions whose request is missing from the log (§6.1a, Frage 30). The estimate (cache
    read = preTokens, ~5,000 output) is counted as usage rows "compaction:<uuid>" when estimate_compactions
    is on (`counted`), otherwise only reported. Cowork's are covered by audit.jsonl."""
    items = compaction_owners(store, "claude_code")
    estimated, no_price = 0.0, 0
    by_session: dict[str, dict[str, float]] = defaultdict(lambda: {"compactions": 0, "pre_tokens": 0,
                                                                   "estimated_usd": 0.0})
    triggers: dict[str, int] = defaultdict(int)
    for c in items:
        usd = None
        if prices is not None and c["model"]:
            usd = prices.cost(c["model"], output=COMPACTION_OUTPUT_TOKENS, cache_read=c["pre_tokens"]).usd
        if usd is None:
            no_price += 1
            usd = 0.0
        estimated += usd
        s = by_session[c["session_key"]]
        s["compactions"] += 1
        s["pre_tokens"] += c["pre_tokens"]
        s["estimated_usd"] += usd
        triggers[c["trigger"] or "unknown"] += 1
    cowork = store.conn.execute(
        "SELECT COUNT(DISTINCT uuid) FROM compactions WHERE session_key LIKE 'cowork_local:%'").fetchone()[0]
    counted = store.conn.execute("SELECT COUNT(*) FROM usage WHERE uid LIKE ?",
                                 (COMPACTION_UID_PREFIX + "%",)).fetchone()[0]
    return {
        "compactions": len(items),
        "counted": counted,
        "sessions": len(by_session),
        "resumed_copies": sum(c["copies"] for c in items),
        "pre_tokens": sum(c["pre_tokens"] for c in items),
        "output_tokens_assumed": COMPACTION_OUTPUT_TOKENS,
        "estimated_usd": round(estimated, 6),
        "no_price": no_price,
        "by_trigger": dict(sorted(triggers.items())),
        "cowork_compactions": cowork,
        "by_session": {k: {"compactions": int(v["compactions"]), "pre_tokens": int(v["pre_tokens"]),
                           "estimated_usd": round(v["estimated_usd"], 6)} for k, v in sorted(by_session.items())},
    }
