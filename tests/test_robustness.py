"""Damaged input must not stop the ingest (quality round, session 11).

Before session 11 a single absurd value (2**64 tokens, NaN cost, a far-off epoch, very deep nesting) or a
file deleted between discover() and read() raised out of ingest(); the file's offset was never saved, so
every later ingest - and with it report, start and tray - failed on the same file again.
"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.fixture_builder import _assistant, _cost_state, _usage, _write
from tokenometer.models import AuditResult
from tokenometer.sources import numbers
from tokenometer.sources.claude_code import ClaudeCodeSource
from tokenometer.sources.plan_usage import parse_samples
from tokenometer.store import Store
from tokenometer.store.ingest import ingest

CWD = "D:\\proj\\robust"


class NumberGuardTest(unittest.TestCase):
    def test_count(self):
        self.assertEqual([numbers.count(v) for v in (5, 0, -3, 2**64, 2**53, True, 1.5, "7", None)],
                         [5, 0, 0, 0, 0, 0, 0, 0, 0])

    def test_finite(self):
        for bad in (float("nan"), float("inf"), -float("inf"), 1e300, 10**400, True, "1", None):
            self.assertIsNone(numbers.finite(bad), repr(bad)[:20])
        self.assertEqual(numbers.finite(2), 2.0)
        self.assertEqual(numbers.count_from_number(1234.0), 1234)
        self.assertEqual(numbers.count_from_number(1e300), 0)

    def test_epoch_iso(self):
        self.assertEqual(numbers.epoch_iso(0), "1970-01-01T00:00:00.000Z")
        for bad in (-1e15, 1e15, float("nan"), None):
            self.assertIsNone(numbers.epoch_iso(bad))

    def test_plan_samples_with_impossible_times_are_counted_as_bad(self):
        data = {"samples": [{"t": -1e15, "org": "o", "u": {"fh": 10}},
                            {"t": 1e300, "org": "o", "u": {"fh": 10}},
                            {"t": 1793700000000, "org": "o", "u": {"fh": float("nan"), "sd": 20}}]}
        samples, bad = parse_samples(data)
        self.assertEqual((len(samples), bad), (1, 2))
        self.assertIsNone(samples[0].five_hour)  # NaN percent -> not measured


class IngestRobustnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        self.root = self.tmp / "projects"
        self.store = Store(self.tmp / "db.sqlite")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def records(self):
        return {r[0]: (r[1], r[2]) for r in self.store.conn.execute("SELECT uid, input, output FROM usage")}

    def test_absurd_values_in_a_line_do_not_stop_the_ingest(self):
        ts = "2026-11-03T10:00:00.000Z"
        _write(self.root / "D--proj-robust" / "S1.jsonl", [
            _assistant("S1", ts, "m_big", "r1", "claude-opus-4-6", _usage(2**64, 7), "end_turn", CWD),
            _cost_state("S1", float("nan"), {"claude-opus-4-6": {"inputTokens": 2**70, "costUSD": float("inf")}}),
            '{"type":"assistant","x":' + "[" * 100_000 + "]" * 100_000 + "}",  # deep nesting
            _assistant("S1", "2026-11-03T10:01:00.000Z", "m_ok", "r2", "claude-opus-4-6", _usage(3, 4),
                       "end_turn", CWD),
        ])
        stats = ingest(self.store, [ClaudeCodeSource(roots=[self.root])])
        self.assertEqual((stats.files_read, stats.files_failed), (1, 0))
        self.assertEqual(stats.broken_lines, 1)
        got = self.records()
        self.assertEqual(got["anthropic:m_big:r1"], (0, 7))  # absurd counter -> 0, the rest stays
        self.assertEqual(got["anthropic:m_ok:r2"], (3, 4))
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM cost_state").fetchone()[0], 0)

    def test_a_failing_file_is_skipped_counted_and_retried(self):
        ts = "2026-11-03T10:00:00.000Z"
        for sid in ("A", "B", "C"):
            _write(self.root / "D--proj-robust" / f"{sid}.jsonl",
                   [_assistant(sid, ts, f"m_{sid}", f"r_{sid}", "claude-opus-4-6", _usage(1, 2), "end_turn", CWD)])

        class Vanishing(ClaudeCodeSource):  # B disappears between discover() and read()
            def read(self, file, offset):
                if file.path.name == "B.jsonl":
                    raise FileNotFoundError(2, "gone")
                return super().read(file, offset)

        stats = ingest(self.store, [Vanishing(roots=[self.root])])
        self.assertEqual((stats.files_read, stats.files_failed), (2, 1))
        self.assertEqual(stats.failures, [("claude_code", str(self.root / "D--proj-robust" / "B.jsonl"),
                                           "FileNotFoundError")])
        self.assertEqual(set(self.records()), {"anthropic:m_A:r_A", "anthropic:m_C:r_C"})
        again = ingest(self.store, [ClaudeCodeSource(roots=[self.root])])  # B was not marked as read
        self.assertEqual((again.files_read, again.files_skipped, again.files_failed), (1, 2, 0))
        self.assertIn("anthropic:m_B:r_B", self.records())

    def test_failed_file_leaves_no_half_written_rows(self):
        ts = "2026-11-03T10:00:00.000Z"
        _write(self.root / "D--proj-robust" / "A.jsonl",
               [_assistant("A", ts, "m_A", "r_A", "claude-opus-4-6", _usage(1, 2), "end_turn", CWD)])

        class BreaksAfterReading(ClaudeCodeSource):
            pass

        store = self.store
        original = store.insert_activity

        def broken(events):
            original(events)
            raise OverflowError("simulated")

        store.insert_activity = broken
        stats = ingest(store, [BreaksAfterReading(roots=[self.root])])
        self.assertEqual(stats.files_failed, 1)
        for table in ("usage", "activity", "sessions", "source_files"):
            self.assertEqual(store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)

    def test_background_models_survive_absurd_audit_numbers(self):
        self.store.upsert_audit_results([AuditResult(
            uuid="u1", session_key="cowork_local:s1", ts="2026-11-03T10:00:00.000Z", total_cost_usd=1.0,
            model_usage={"claude-haiku-4-5": {"inputTokens": 1e300, "outputTokens": 12.0,
                                              "cacheReadInputTokens": float("nan")},
                         "broken": 5})])
        for _ in range(2):  # used to raise OverflowError on every run
            self.store.add_background_models()
        row = self.store.conn.execute("SELECT input, output, cache_read FROM usage").fetchone()
        self.assertEqual(tuple(row), (0, 12, 0))


@unittest.skipUnless(sys.platform == "win32", "CLI text check uses the Windows fixture paths only for display")
class IngestCliTextTest(unittest.TestCase):
    def test_failed_line_names_count_errors_and_first_file(self):
        from tokenometer.cli import _failed_line
        from tokenometer.i18n import Translator
        from tokenometer.store.ingest import IngestStats

        class FakeApp:
            tr = Translator("de")

        stats = IngestStats(files_failed=2, failures=[("claude_code", "D:\\x\\a.jsonl", "OSError"),
                                                      ("claude_code", "D:\\x\\b.jsonl", "OverflowError")])
        line = _failed_line(FakeApp(), stats)
        self.assertIn("2 Dateien", line)
        self.assertIn("OSError, OverflowError", line)
        self.assertIn("D:\\x\\a.jsonl", line)
        json.dumps(stats.failures)  # serialisable for --json


if __name__ == "__main__":
    unittest.main()
