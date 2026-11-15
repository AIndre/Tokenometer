"""scripts/compare_ccusage.py on hand-made ccusage-like documents (P2.4)."""

import importlib.util
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "compare_ccusage", Path(__file__).resolve().parent.parent / "scripts" / "compare_ccusage.py")
cmp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cmp)

TOKENOMETER = {"data": {"rows": [
    {"key": "2026-11-03", "records": 6, "input": 22, "output": 250, "cache_write_5m": 700, "cache_write_1h": 800,
     "cache_read": 5000},
    {"key": "2026-11-04", "records": 1, "input": 1, "output": 15, "cache_write_5m": 0, "cache_write_1h": 0,
     "cache_read": 0},
]}}


class CompareTest(unittest.TestCase):
    def test_classic_format(self):
        doc = {"daily": [
            {"date": "2026-11-03", "inputTokens": 22, "outputTokens": 240, "cacheCreationTokens": 1500,
             "cacheReadTokens": 5000, "totalCost": 1.0},
        ], "totals": {}}
        days, used = cmp.ccusage_days(doc, "claude")
        rows = cmp.compare(days, cmp.tokenometer_days(TOKENOMETER))
        first = rows[0]
        self.assertEqual(first["output"][:3], (240, 250, 10))
        self.assertEqual(first["cache_write"][:3], (1500, 1500, 0))
        self.assertEqual(rows[1]["only_in"], "tokenometer")
        self.assertIn("| **Summe** |", cmp.markdown(rows))

    def test_agent_breakdown_picks_claude(self):
        doc = {"report": {"daily": [
            {"period": "2026-11-03", "inputTokens": 99, "outputTokens": 999, "cacheCreationTokens": 9,
             "cacheReadTokens": 9,
             "agents": [
                 {"agent": "codex", "inputTokens": 77, "outputTokens": 749, "cacheCreationTokens": 0, "cacheReadTokens": 0},
                 {"agent": "claude-code", "inputTokens": 22, "outputTokens": 250, "cacheCreationTokens": 1500,
                  "cacheReadTokens": 5000},
             ]},
        ]}}
        days, used = cmp.ccusage_days(doc, "claude")
        self.assertEqual(days["2026-11-03"]["output"], 250)
        self.assertEqual(used, {"agents"})


if __name__ == "__main__":
    unittest.main()
