"""Price list loading and cost formula (Pflichtenheft §6.5, E-05, E-06).

Prices are per token in USD, in LiteLLM's field naming. Costs are never stored; they are
computed at analysis time so that price updates apply retroactively.
"""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from tokenometer import paths

FALLBACK_FILE = Path(__file__).resolve().parent / "fallback_prices.json"
DATE_SUFFIX = re.compile(r"-\d{8}$")
LONG_CONTEXT_THRESHOLD = 200_000
DEFAULT_WEB_SEARCH_USD = 0.01  # per search request, Anthropic list price ($10 / 1000)

# Factors relative to the input price, used only when the price list lacks a field.
CACHE_WRITE_5M_FACTOR = 1.25
CACHE_WRITE_1H_FACTOR = 2.0
CACHE_READ_FACTOR = 0.1

# Model ids seen in logs that map to a differently named price entry. Keep small and explicit.
ALIASES: dict[str, str] = {}


@dataclass(frozen=True)
class ModelPrice:
    key: str
    input: float
    output: float
    cache_write_5m: float | None = None
    cache_write_1h: float | None = None
    cache_read: float | None = None
    input_above_200k: float | None = None
    output_above_200k: float | None = None
    cache_write_5m_above_200k: float | None = None
    cache_read_above_200k: float | None = None
    cache_write_1h_above_200k: float | None = None
    web_search: float | None = None

    @classmethod
    def from_litellm(cls, key: str, entry: dict[str, Any]) -> "ModelPrice | None":
        p_in = entry.get("input_cost_per_token")
        p_out = entry.get("output_cost_per_token")
        if not isinstance(p_in, (int, float)) or not isinstance(p_out, (int, float)):
            return None
        search = entry.get("search_context_cost_per_query")
        web = None
        if isinstance(search, dict):
            web = search.get("search_context_size_medium") or search.get("search_context_size_low")
        return cls(
            key=key,
            input=float(p_in),
            output=float(p_out),
            cache_write_5m=_num(entry.get("cache_creation_input_token_cost")),
            cache_write_1h=_num(entry.get("cache_creation_input_token_cost_above_1hr")),
            cache_read=_num(entry.get("cache_read_input_token_cost")),
            input_above_200k=_num(entry.get("input_cost_per_token_above_200k_tokens")),
            output_above_200k=_num(entry.get("output_cost_per_token_above_200k_tokens")),
            cache_write_5m_above_200k=_num(entry.get("cache_creation_input_token_cost_above_200k_tokens")),
            cache_read_above_200k=_num(entry.get("cache_read_input_token_cost_above_200k_tokens")),
            cache_write_1h_above_200k=_num(entry.get("cache_creation_input_token_cost_above_1hr_above_200k_tokens")),
            web_search=_num(web),
        )


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


@dataclass
class CostResult:
    usd: float | None  # None = no price known for this model
    price_key: str | None = None
    flags: set[str] = field(default_factory=set)  # derived_cache_price, long_context, fast_mode_unpriced


@dataclass
class PriceTable:
    entries: dict[str, dict[str, Any]]
    source: str  # litellm | cache | fallback | test
    as_of: str | None = None
    _cache: dict[str, ModelPrice | None] = field(default_factory=dict, repr=False)

    def lookup(self, model: str) -> ModelPrice | None:
        if model in self._cache:
            return self._cache[model]
        found = None
        for candidate in self._candidates(model):
            entry = self.entries.get(candidate)
            if isinstance(entry, dict):
                found = ModelPrice.from_litellm(candidate, entry)
                if found:
                    break
        self._cache[model] = found
        return found

    @staticmethod
    def _candidates(model: str) -> Iterable[str]:
        yield model
        yield f"anthropic/{model}"
        stripped = DATE_SUFFIX.sub("", model)
        if stripped != model:
            yield stripped
            yield f"anthropic/{stripped}"
        if model in ALIASES:
            yield ALIASES[model]
        # Older models survive in LiteLLM only under Bedrock names (same list price).
        yield f"anthropic.{model}-v1:0"
        yield f"anthropic.{model}"

    def cost(
        self,
        model: str,
        *,
        input: int = 0,
        output: int = 0,
        cache_write_5m: int = 0,
        cache_write_1h: int = 0,
        cache_read: int = 0,
        web_search: int = 0,
        speed: str | None = None,
    ) -> CostResult:
        flags: set[str] = set()
        price = None
        if speed and speed != "standard":
            price = self.lookup(f"{model}-{speed}")
            if price is None:
                flags.add("fast_mode_unpriced")
        if price is None:
            price = self.lookup(model)
        if price is None:
            return CostResult(usd=None, flags=flags)

        p_in, p_out = price.input, price.output
        p_cw5 = price.cache_write_5m
        p_cr = price.cache_read
        p_cw1 = price.cache_write_1h
        prompt_tokens = input + cache_write_5m + cache_write_1h + cache_read
        if prompt_tokens > LONG_CONTEXT_THRESHOLD and price.input_above_200k is not None:
            flags.add("long_context")
            p_in = price.input_above_200k
            p_out = price.output_above_200k if price.output_above_200k is not None else p_out
            p_cw5 = price.cache_write_5m_above_200k if price.cache_write_5m_above_200k is not None else p_cw5
            p_cr = price.cache_read_above_200k if price.cache_read_above_200k is not None else p_cr
            # the 1-hour write follows the long-context input price, too (session 11: it kept the base price,
            # so above 200k a 1-hour write came out cheaper than a 5-minute one)
            p_cw1 = (price.cache_write_1h_above_200k if price.cache_write_1h_above_200k is not None
                     else CACHE_WRITE_1H_FACTOR * p_in)

        if p_cw5 is None:
            p_cw5 = CACHE_WRITE_5M_FACTOR * p_in
            flags.add("derived_cache_price")
        if p_cw1 is None:
            p_cw1 = CACHE_WRITE_1H_FACTOR * p_in
            if cache_write_1h:
                flags.add("derived_cache_price")
        if p_cr is None:
            p_cr = CACHE_READ_FACTOR * p_in
            flags.add("derived_cache_price")
        p_ws = price.web_search if price.web_search is not None else DEFAULT_WEB_SEARCH_USD

        usd = (
            input * p_in
            + output * p_out
            + cache_write_5m * p_cw5
            + cache_write_1h * p_cw1
            + cache_read * p_cr
            + web_search * p_ws
        )
        return CostResult(usd=usd, price_key=price.key, flags=flags)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_fallback() -> PriceTable:
    data = _read_json(FALLBACK_FILE) or {}
    return PriceTable(entries=data.get("models", {}), source="fallback", as_of=data.get("fetched_at"))


def fetch_litellm(url: str, timeout: float = 20.0) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": "tokenometer"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URL from config
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("unexpected price list format")
    data.pop("sample_spec", None)
    return data


def load_prices(
    *,
    url: str,
    auto_update: bool = True,
    max_age_hours: float = 24,
    cache_path: Path | None = None,
    now: datetime | None = None,
    force_update: bool = False,
) -> PriceTable:
    """Return the best available price table: fresh download, cache, or bundled fallback."""
    cache_path = cache_path or paths.price_cache_path()
    now = now or datetime.now(timezone.utc)
    cached = _read_json(cache_path)
    cached_at = _parse_ts(cached.get("fetched_at")) if cached else None
    fresh = cached_at is not None and now - cached_at < timedelta(hours=max_age_hours)

    if auto_update and (force_update or not fresh):
        try:
            models = fetch_litellm(url)
            stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"fetched_at": stamp, "url": url, "models": models}), encoding="utf-8")
            tmp.replace(cache_path)
            return PriceTable(entries=models, source="litellm", as_of=stamp)
        except (OSError, ValueError):
            pass  # offline or bad response: fall through to cache / fallback

    if cached and isinstance(cached.get("models"), dict):
        return PriceTable(entries=cached["models"], source="cache", as_of=cached.get("fetched_at"))
    return load_fallback()


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
