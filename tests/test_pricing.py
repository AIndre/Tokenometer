"""Cost formula tests (Pflichtenheft §6.5, A1.2). Expected values are computed by hand."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tokenometer.pricing import prices
from tokenometer.pricing.prices import PriceTable, load_fallback, load_prices

ENTRIES = {
    "claude-test-1": {
        "input_cost_per_token": 3e-06,
        "output_cost_per_token": 15e-06,
        "cache_creation_input_token_cost": 3.75e-06,
        "cache_creation_input_token_cost_above_1hr": 6e-06,
        "cache_read_input_token_cost": 0.3e-06,
    },
    "claude-bare": {"input_cost_per_token": 1e-06, "output_cost_per_token": 5e-06},
    "claude-long": {
        "input_cost_per_token": 3e-06,
        "output_cost_per_token": 15e-06,
        "input_cost_per_token_above_200k_tokens": 6e-06,
        "output_cost_per_token_above_200k_tokens": 22.5e-06,
        "cache_read_input_token_cost": 0.3e-06,
        "cache_creation_input_token_cost": 3.75e-06,
    },
    "anthropic.claude-old-20250514-v1:0": {"input_cost_per_token": 3e-06, "output_cost_per_token": 15e-06},
    "claude-test-1-fast": {"input_cost_per_token": 18e-06, "output_cost_per_token": 90e-06},
}


class CostFormulaTest(unittest.TestCase):
    def setUp(self):
        self.table = PriceTable(entries=ENTRIES, source="test")

    def test_all_token_kinds(self):
        r = self.table.cost(
            "claude-test-1", input=1000, output=2000, cache_write_5m=10_000, cache_write_1h=20_000, cache_read=100_000
        )
        # 1000*3e-6 + 2000*15e-6 + 10000*3.75e-6 + 20000*6e-6 + 100000*0.3e-6
        # = 0.003 + 0.03 + 0.0375 + 0.12 + 0.03 = 0.2205
        self.assertAlmostEqual(r.usd, 0.2205, places=9)
        self.assertEqual(r.price_key, "claude-test-1")
        self.assertEqual(r.flags, set())

    def test_date_suffix_is_stripped(self):
        self.assertEqual(self.table.cost("claude-test-1-20260101", output=1).price_key, "claude-test-1")

    def test_bedrock_name_for_old_models(self):
        r = self.table.cost("claude-old-20250514", input=1_000_000)
        self.assertEqual(r.price_key, "anthropic.claude-old-20250514-v1:0")
        self.assertAlmostEqual(r.usd, 3.0, places=9)

    def test_unknown_model_has_no_price(self):
        r = self.table.cost("claude-does-not-exist", input=10)
        self.assertIsNone(r.usd)

    def test_derived_cache_prices(self):
        r = self.table.cost("claude-bare", cache_write_5m=1000, cache_write_1h=1000, cache_read=1000)
        # 1000*1.25e-6 + 1000*2e-6 + 1000*0.1e-6 = 0.00125 + 0.002 + 0.0001 = 0.00335
        self.assertAlmostEqual(r.usd, 0.00335, places=9)
        self.assertIn("derived_cache_price", r.flags)

    def test_long_context_tier(self):
        r = self.table.cost("claude-long", input=150_000, cache_read=60_000, output=1000)
        # prompt = 210k > 200k -> 150000*6e-6 + 60000*0.3e-6 (no tier for read) + 1000*22.5e-6
        # = 0.9 + 0.018 + 0.0225 = 0.9405
        self.assertAlmostEqual(r.usd, 0.9405, places=9)
        self.assertIn("long_context", r.flags)

    def test_long_context_one_hour_write_uses_the_long_context_input_price(self):
        # session 11: the 1-hour write kept the base price above 200k (cheaper than a 5-minute write)
        r = self.table.cost("claude-long", input=150_000, cache_write_1h=100_000)
        self.assertAlmostEqual(r.usd, 150_000 * 6e-6 + 100_000 * 12e-6, places=9)  # 2 x long-context input
        five = self.table.cost("claude-long", input=150_000, cache_write_5m=100_000)
        self.assertGreater(r.usd, five.usd)
        explicit = prices.ModelPrice.from_litellm("x", {
            "input_cost_per_token": 3e-6, "output_cost_per_token": 15e-6,
            "input_cost_per_token_above_200k_tokens": 6e-6,
            "cache_creation_input_token_cost_above_1hr_above_200k_tokens": 10e-6})
        self.assertEqual(explicit.cache_write_1h_above_200k, 10e-6)

    def test_fast_mode_uses_fast_entry(self):
        r = self.table.cost("claude-test-1", output=1000, speed="fast")
        self.assertAlmostEqual(r.usd, 0.09, places=9)
        self.assertEqual(r.price_key, "claude-test-1-fast")

    def test_fast_mode_without_entry_is_flagged(self):
        r = self.table.cost("claude-bare", output=1000, speed="fast")
        self.assertAlmostEqual(r.usd, 0.005, places=9)
        self.assertIn("fast_mode_unpriced", r.flags)

    def test_web_search_default_price(self):
        r = self.table.cost("claude-bare", web_search=3)
        self.assertAlmostEqual(r.usd, 0.03, places=9)


class LoadingTest(unittest.TestCase):
    def test_fallback_contains_current_models(self):
        table = load_fallback()
        self.assertEqual(table.source, "fallback")
        for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-1"):
            self.assertIsNotNone(table.lookup(model), model)

    def test_offline_uses_cache_then_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "prices.json"
            with mock.patch.object(prices, "fetch_litellm", side_effect=OSError("offline")):
                t1 = load_prices(url="x", cache_path=cache)
                self.assertEqual(t1.source, "fallback")
                cache.write_text(json.dumps({"fetched_at": "2020-01-01T00:00:00Z", "models": ENTRIES}))
                t2 = load_prices(url="x", cache_path=cache)
                self.assertEqual(t2.source, "cache")

    def test_fresh_cache_is_not_refetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "prices.json"
            now = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)
            stamp = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            cache.write_text(json.dumps({"fetched_at": stamp, "models": ENTRIES}))
            with mock.patch.object(prices, "fetch_litellm") as fetch:
                table = load_prices(url="x", cache_path=cache, now=now)
            fetch.assert_not_called()
            self.assertEqual(table.source, "cache")

    def test_stale_cache_is_refreshed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "prices.json"
            cache.write_text(json.dumps({"fetched_at": "2020-01-01T00:00:00Z", "models": {}}))
            with mock.patch.object(prices, "fetch_litellm", return_value=ENTRIES):
                table = load_prices(url="x", cache_path=cache)
            self.assertEqual(table.source, "litellm")
            self.assertIn("claude-test-1", json.loads(cache.read_text())["models"])


if __name__ == "__main__":
    unittest.main()
