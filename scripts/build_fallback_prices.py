"""Regenerate src/tokenometer/pricing/fallback_prices.json from the LiteLLM price list.

Keeps only Anthropic Claude entries and the fields the cost formula needs, so the bundled
file stays small. Run before each release:  python scripts/build_fallback_prices.py
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tokenometer.config import LITELLM_PRICES_URL  # noqa: E402
from tokenometer.pricing.prices import fetch_litellm  # noqa: E402

KEEP_FIELDS = (
    "litellm_provider",
    "input_cost_per_token",
    "output_cost_per_token",
    "cache_creation_input_token_cost",
    "cache_creation_input_token_cost_above_1hr",
    "cache_read_input_token_cost",
    "input_cost_per_token_above_200k_tokens",
    "output_cost_per_token_above_200k_tokens",
    "cache_creation_input_token_cost_above_200k_tokens",
    "cache_read_input_token_cost_above_200k_tokens",
    "search_context_cost_per_query",
)
TARGET = ROOT / "src" / "tokenometer" / "pricing" / "fallback_prices.json"


def main() -> int:
    data = fetch_litellm(LITELLM_PRICES_URL)
    models = {}
    for key, entry in sorted(data.items()):
        if not isinstance(entry, dict) or "claude" not in key:
            continue
        direct = entry.get("litellm_provider") == "anthropic"
        bedrock_base = key.startswith("anthropic.claude")  # older models only exist here
        if not (direct or bedrock_base):
            continue
        models[key] = {f: entry[f] for f in KEEP_FIELDS if f in entry}
    payload = {
        "source": LITELLM_PRICES_URL,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": "Bundled fallback, used only when the live price list and the local cache are unavailable.",
        "models": models,
    }
    TARGET.write_text(json.dumps(payload, indent=1, sort_keys=False) + "\n", encoding="utf-8")
    print(f"{len(models)} models written to {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
