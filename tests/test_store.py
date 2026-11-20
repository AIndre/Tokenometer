import unittest

from tokenometer.models import ActivityEvent, CostState, SessionInfo, UsageRecord
from tokenometer.store import Store
from tokenometer.store.db import SCHEMA_VERSION


def rec(uid="u1", output=10, input=1, **kw):
    base = dict(uid=uid, source="claude_code", category="code", session_key="claude_code:s1",
                ts="2026-11-05T10:00:00.000Z", model="claude-opus-5-5", input=input, output=output)
    base.update(kw)
    return UsageRecord(**base)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")

    def tearDown(self):
        self.store.close()

    def test_schema_version_written(self):
        row = self.store.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        self.assertEqual(row[0], str(SCHEMA_VERSION))
        self.assertEqual(self.store.schema_version(), SCHEMA_VERSION)

    def test_migration_from_1_forces_one_reread(self):
        self.store.save_file_state("a.jsonl", "claude_code", 10, 1, 10)
        self.store.conn.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
        self.store.migrate()
        state = self.store.file_state("a.jsonl")
        self.assertEqual((state["size"], state["read_offset"]), (None, 0))
        self.assertEqual(self.store.schema_version(), SCHEMA_VERSION)

    def test_cost_state_keeps_larger_total(self):
        cs = lambda total: CostState("claude_code:s1", 1, total, 5, False, {"m": {"costUSD": total}})
        self.store.upsert_cost_states([cs(0.5)])
        self.store.upsert_cost_states([cs(0.2)])  # older line read later must not win
        self.store.upsert_cost_states([cs(0.7)])
        row = self.store.conn.execute("SELECT total_cost_usd, model_usage FROM cost_state").fetchone()
        self.assertEqual(row[0], 0.7)
        self.assertEqual(row[1], '{"m": {"costUSD": 0.7}}')

    def test_duplicate_keeps_larger_output(self):
        self.store.upsert_usage([rec(output=5), rec(output=50), rec(output=20)])
        row = self.store.conn.execute("SELECT output FROM usage WHERE uid='u1'").fetchone()
        self.assertEqual(row[0], 50)
        self.assertEqual(self.store.counts()["usage"], 1)

    def test_tie_in_time_goes_to_the_smaller_session_whatever_the_order(self):
        # a resumed session repeats an answer with the same time stamp and no copy marker (S17)
        a = rec(session_key="claude_code:b-later", project_key="p-b")
        b = rec(session_key="claude_code:a-first", project_key="p-a")
        results = []
        for order in ((a, b), (b, a)):
            store = Store(":memory:")
            for r in order:
                store.upsert_usage([r])
            results.append(tuple(store.conn.execute("SELECT session_key, project_key FROM usage").fetchone()))
            store.close()
        self.assertEqual(results, [("claude_code:a-first", "p-a")] * 2)
        # an earlier time still wins over the key, and an original still wins over a copy
        store = Store(":memory:")
        store.upsert_usage([rec(session_key="claude_code:z", ts="2026-11-05T09:00:00.000Z")])
        store.upsert_usage([rec(session_key="claude_code:a")])
        store.upsert_usage([rec(session_key="claude_code:0", ts="2026-11-05T08:00:00.000Z", is_copy=True)])
        self.assertEqual(store.conn.execute("SELECT session_key FROM usage").fetchone()[0], "claude_code:z")
        store.close()

    def test_bool_fields_stored_as_int(self):
        self.store.upsert_usage([rec(is_sidechain=True)])
        self.assertEqual(self.store.conn.execute("SELECT is_sidechain FROM usage").fetchone()[0], 1)

    def test_activity_is_idempotent(self):
        e = ActivityEvent("claude_code:s1", "2026-11-05T10:00:00.000Z", "user")
        self.assertEqual(self.store.insert_activity([e, e]), 1)
        self.assertEqual(self.store.insert_activity([e]), 0)

    def test_session_time_range_widens(self):
        s = lambda a, b: SessionInfo("k", "claude_code", "code", first_ts=a, last_ts=b)
        self.store.upsert_sessions([s("2026-11-05T10:00:00Z", "2026-11-05T11:00:00Z")])
        self.store.upsert_sessions([s("2026-11-05T09:00:00Z", "2026-11-05T10:30:00Z")])
        row = self.store.conn.execute("SELECT first_ts, last_ts FROM sessions").fetchone()
        self.assertEqual(tuple(row), ("2026-11-05T09:00:00Z", "2026-11-05T11:00:00Z"))

    def test_missing_files_are_marked_not_deleted(self):
        self.store.save_file_state("a.jsonl", "claude_code", 10, 1, 10)
        self.store.save_file_state("b.jsonl", "claude_code", 10, 1, 10)
        self.store.upsert_usage([rec()])
        self.assertEqual(self.store.mark_missing("claude_code", ["a.jsonl"]), 1)
        self.assertIsNotNone(self.store.file_state("b.jsonl")["missing_since"])
        self.assertEqual(self.store.counts()["usage"], 1)
        # reappearing file clears the mark
        self.store.save_file_state("b.jsonl", "claude_code", 12, 2, 12)
        self.assertIsNone(self.store.file_state("b.jsonl")["missing_since"])


if __name__ == "__main__":
    unittest.main()
