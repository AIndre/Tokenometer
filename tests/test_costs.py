"""Cost per model through the whole chain: fixture -> ingest -> analyzer (Pflichtenheft A1.2).

The price table is fixed here (not LiteLLM, not the fallback file) so the expected values
can be worked out by hand from the fixture lines in tests/fixture_builder.py.
"""

import shutil
import tempfile
import unittest
from datetime import timezone
from pathlib import Path

from tests.fixture_builder import build
from tokenometer.analysis.query import Analyzer
from tokenometer.pricing.prices import PriceTable
from tokenometer.sources.claude_code import ClaudeCodeSource
from tokenometer.store import Store
from tokenometer.store.ingest import ingest

# USD per token, LiteLLM field names.
FIXED_PRICES = {
    "claude-opus-5-5": {
        "input_cost_per_token": 5e-6,
        "output_cost_per_token": 25e-6,
        "cache_creation_input_token_cost": 6.25e-6,
        "cache_creation_input_token_cost_above_1hr": 10e-6,
        "cache_read_input_token_cost": 0.5e-6,
    },
    # no cache prices: the fixture has no cache tokens for these models, so derivation is irrelevant
    "claude-sonnet-5-5": {"input_cost_per_token": 3e-6, "output_cost_per_token": 15e-6},
    "claude-haiku-5-5": {"input_cost_per_token": 1e-6, "output_cost_per_token": 5e-6},
    # claude-unknown-9 deliberately missing -> "no price"
}

# Hand calculation from the fixture (records after dedup):
# opus   A1 in 10 out 50 cw1h 800 cw5m 200 cr 2000 | A2 in 5 out 100 cr 3000 | C1 in 3 out 40 cw5m 500
#        D2 in 1 out 15
#        -> in 19, out 205, cw5m 700, cw1h 800, cr 5000
#        = 19*5e-6 + 205*25e-6 + 700*6.25e-6 + 800*10e-6 + 5000*0.5e-6
#        = 0.000095 + 0.005125 + 0.004375 + 0.008 + 0.0025 = 0.020095
# sonnet A4 in 1 out 20 = 0.000003 + 0.0003 = 0.000303
# haiku  B1 in 2 out 30 = 0.000002 + 0.00015 = 0.000152
# unknown D1 -> no price, 1 record, not in the sum
EXPECTED_COST_BY_MODEL = {
    "claude-opus-5-5": 0.020095,
    "claude-sonnet-5-5": 0.000303,
    "claude-haiku-5-5": 0.000152,
    "claude-unknown-9": 0.0,
}
EXPECTED_TOTAL = 0.02055
# beta = D2 only (D1 has no price): 1*5e-6 + 15*25e-6 = 0.00038; alpha = rest
EXPECTED_COST_BY_PROJECT = {"d:/proj/alpha": 0.02017, "d:/proj/beta": 0.00038}


class CostChainTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        projects = build(cls.tmp)
        cls.store = Store(cls.tmp / "db.sqlite")
        ingest(cls.store, [ClaudeCodeSource(roots=[projects])])
        cls.analyzer = Analyzer(cls.store, PriceTable(entries=FIXED_PRICES, source="test"), timezone.utc)

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_cost_per_model(self):
        res = self.analyzer.summarize("model")
        got = {r["key"]: r["cost_usd"] for r in res["rows"]}
        self.assertEqual(set(got), set(EXPECTED_COST_BY_MODEL))
        for model, usd in EXPECTED_COST_BY_MODEL.items():
            self.assertAlmostEqual(got[model], usd, delta=1e-9, msg=model)

    def test_model_without_price_is_counted_separately(self):
        res = self.analyzer.summarize("model")
        unknown = [r for r in res["rows"] if r["key"] == "claude-unknown-9"][0]
        self.assertEqual((unknown["no_price_records"], unknown["records"]), (1, 1))
        self.assertEqual(res["total"]["no_price_records"], 1)
        self.assertAlmostEqual(res["total"]["cost_usd"], EXPECTED_TOTAL, delta=1e-9)

    def test_cost_per_project(self):
        res = self.analyzer.summarize("project")
        got = {r["key"]: r["cost_usd"] for r in res["rows"]}
        for key, usd in EXPECTED_COST_BY_PROJECT.items():
            self.assertAlmostEqual(got[key], usd, delta=1e-9, msg=key)

    def test_price_source_is_reported(self):
        self.assertEqual(self.analyzer.summarize("day")["prices"]["source"], "test")


if __name__ == "__main__":
    unittest.main()
