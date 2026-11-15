"""Cross-check against Claude Code's own cost figures (`cost-state`, Pflichtenheft §6.1a, P2.5).

Only sessions that have a cost-state line are compared one to one; everything else is reported
separately, so a different session set never looks like a price difference.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from tokenometer.pricing.prices import PriceTable
from tokenometer.store.db import Store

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
    bg_records = 0
    no_price = 0
    for r in store.conn.execute("SELECT uid, session_key, model, input, output, cache_write_5m, cache_write_1h, "
                                "cache_read, web_search, speed FROM usage WHERE source = 'cowork_local'"):
        cost = prices.cost(r["model"], input=r["input"], output=r["output"], cache_write_5m=r["cache_write_5m"],
                           cache_write_1h=r["cache_write_1h"], cache_read=r["cache_read"],
                           web_search=r["web_search"], speed=r["speed"])
        background = r["uid"].startswith("cowork_audit:")
        bg_records += background
        if cost.usd is None:
            no_price += 1
            continue
        (ours_bg if background else ours)[r["session_key"]] += cost.usd
        if r["session_key"] in audit:
            ours_model[r["model"]] += cost.usd
    matched = [k for k in audit if k in ours or k in ours_bg]
    audit_usd = sum(audit[k]["usd"] for k in matched)
    ours_usd = sum(ours[k] + ours_bg[k] for k in matched)
    within = sum(1 for k in matched if audit[k]["usd"] and abs((ours[k] + ours_bg[k]) / audit[k]["usd"] - 1) <= 0.01)
    return {
        "sessions_with_audit": len(audit),
        "matched_sessions": len(matched),
        "matched_within_1pct": within,
        "turns": int(sum(a["turns"] for a in audit.values())),
        "error_turns": int(sum(a["errors"] for a in audit.values())),
        "audit_usd": round(audit_usd, 6),
        "ours_usd": round(ours_usd, 6),
        "ours_transcript_usd": round(sum(ours[k] for k in matched), 6),
        "ours_background_usd": round(sum(ours_bg[k] for k in matched), 6),
        "background_records": bg_records,
        "difference_pct": round((ours_usd / audit_usd - 1) * 100, 3) if audit_usd else None,
        "duration_hours": round(sum(a["ms"] for a in audit.values()) / 3.6e6, 3),
        "api_duration_hours": round(sum(a["api_ms"] for a in audit.values()) / 3.6e6, 3),
        "no_price_records": no_price,
        "by_model": [{"model": m, "audit_usd": round(audit_model.get(m, 0.0), 6), "ours_usd": round(ours_model.get(m, 0.0), 6)}
                     for m in sorted(set(audit_model) | set(ours_model))],
    }
