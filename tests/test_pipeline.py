"""End-to-end tests on synthetic transcripts (Pflichtenheft A1.1, A1.3, A1.4, A1.6, A1.7)."""

import shutil
import tempfile
import unittest
from datetime import date, timezone
from pathlib import Path

from tests.fixture_builder import APPEND_TO_S3, EXPECTED, SECRET, build
from tokenometer.analysis.query import Analyzer, Filters
from tokenometer.pricing.prices import load_fallback
from tokenometer.sources.claude_code import ClaudeCodeSource
from tokenometer.store import Store
from tokenometer.store.ingest import ingest


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        self.projects = build(self.tmp)
        self.db_path = self.tmp / "db.sqlite"
        self.store = Store(self.db_path)
        self.source = ClaudeCodeSource(roots=[self.projects], store_titles=False)
        self.stats = ingest(self.store, [self.source])

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def analyzer(self):
        return Analyzer(self.store, load_fallback(), timezone.utc)

    def q(self, sql, *args):
        return self.store.conn.execute(sql, args).fetchall()

    # A1.1 -------------------------------------------------------------------------------
    def test_token_totals(self):
        row = self.q("SELECT COUNT(*), SUM(input), SUM(output), SUM(cache_write_1h), SUM(cache_write_5m), "
                     "SUM(cache_read), SUM(thinking) FROM usage")[0]
        e = EXPECTED
        self.assertEqual(tuple(row), (e["records"], e["input"], e["output"], e["cache_write_1h"],
                                      e["cache_write_5m"], e["cache_read"], e["thinking"]))

    def test_counters(self):
        self.assertEqual(self.stats.broken_lines, EXPECTED["broken_lines"])
        self.assertEqual(self.stats.dropped, EXPECTED["dropped"])
        self.assertEqual(self.stats.files_seen, 4)  # journal.jsonl skipped

    def test_output_by_project_resolves_worktree_and_subfolder(self):
        got = {r[0]: r[1] for r in self.q("SELECT project_key, SUM(output) FROM usage GROUP BY 1")}
        self.assertEqual(got, {k.lower(): v for k, v in EXPECTED["output_by_project"].items()})

    def test_effort_chain(self):
        for mid, (effort, source) in EXPECTED["effort"].items():
            row = self.q("SELECT effort, effort_source FROM usage WHERE uid LIKE ?", f"anthropic:{mid}:%")[0]
            self.assertEqual((row[0], row[1]), (effort, source), mid)

    def test_copy_does_not_steal_attribution(self):
        row = self.q("SELECT session_key, is_copy, ts FROM usage WHERE uid = 'anthropic:msg_A2:req_A2'")[0]
        self.assertEqual(tuple(row), (EXPECTED["a2_session"], 0, "2026-11-03T10:08:20.000Z"))

    def test_streamed_response_keeps_max_output_and_first_timestamp(self):
        row = self.q("SELECT output, ts FROM usage WHERE uid = 'anthropic:msg_A1:req_A1'")[0]
        self.assertEqual(tuple(row), (50, "2026-11-03T10:00:10.000Z"))

    def test_cost_state_last_line_per_session(self):
        got = {r[0]: (r[1], r[2]) for r in self.q("SELECT session_key, total_cost_usd, api_duration_ms FROM cost_state")}
        self.assertEqual(got, EXPECTED["cost_state"])

    def test_sidechain(self):
        self.assertEqual(self.q("SELECT COUNT(*) FROM usage WHERE is_sidechain = 1")[0][0], EXPECTED["sidechain_records"])

    def test_summary_by_model_marks_missing_price(self):
        res = self.analyzer().summarize("model")
        unknown = [r for r in res["rows"] if r["key"] == "claude-unknown-9"][0]
        self.assertEqual(unknown["no_price_records"], 1)
        self.assertEqual(res["total"]["no_price_records"], 1)
        self.assertEqual(res["total"]["output"], EXPECTED["output"])

    # A1.3 -------------------------------------------------------------------------------
    def test_active_time_per_session(self):
        res = self.analyzer().summarize("session")
        got = {r["key"]: r["active_seconds"] for r in res["rows"]}
        self.assertEqual(got, EXPECTED["active_seconds"])
        self.assertEqual(res["total"]["presence_seconds"], EXPECTED["presence_seconds"])
        self.assertEqual(res["total"]["active_seconds"], sum(EXPECTED["active_seconds"].values()))

    def test_active_time_by_day_splits_midnight(self):
        res = self.analyzer().summarize("day")
        got = {r["key"]: r["active_seconds"] for r in res["rows"]}
        self.assertEqual(got, EXPECTED["active_seconds_by_utc_day"])

    def test_day_filter(self):
        res = self.analyzer().summarize("project", Filters(since=date(2026, 11, 4), until=date(2026, 11, 4)))
        self.assertEqual(res["total"]["output"], 15)
        self.assertEqual(res["total"]["active_seconds"], 180)

    # A1.4 -------------------------------------------------------------------------------
    def test_second_ingest_reads_nothing_and_append_is_picked_up(self):
        again = ingest(self.store, [self.source])
        self.assertEqual((again.files_read, again.usage_changes, again.events_new), (0, 0, 0))
        with open(self.projects / "D--proj-beta" / "S3.jsonl", "a", encoding="utf-8", newline="\n") as fh:
            fh.write(APPEND_TO_S3)
        third = ingest(self.store, [self.source])
        self.assertEqual(third.files_read, 1)
        self.assertEqual(self.q("SELECT output FROM usage WHERE uid = 'anthropic:msg_D3:req_D3'")[0][0], 7)
        self.assertEqual(self.q("SELECT COUNT(*) FROM usage")[0][0], EXPECTED["records"] + 1)
        self.assertEqual(third.events_new, 2)

    # A1.6 -------------------------------------------------------------------------------
    def test_no_content_in_database(self):
        self.store.commit()
        self.store.conn.execute("PRAGMA wal_checkpoint(FULL)")
        raw = b"".join(p.read_bytes() for p in self.tmp.glob("db.sqlite*"))
        self.assertNotIn(SECRET.encode(), raw)

    # A1.7 -------------------------------------------------------------------------------
    def test_deleted_source_keeps_records(self):
        (self.projects / "D--proj-beta" / "S3.jsonl").unlink()
        st = ingest(self.store, [self.source])
        self.assertEqual(st.files_missing, 1)
        self.assertEqual(self.q("SELECT COUNT(*) FROM usage")[0][0], EXPECTED["records"])


if __name__ == "__main__":
    unittest.main()
