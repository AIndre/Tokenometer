"""Cowork audit.jsonl: cost cross-check, background models, plan windows (Pflichtenheft P6.2, §6.8.1, A6.3)."""

import json
import unittest
from datetime import datetime, timezone

from tests.fixture_builder import SECRET
from tests.test_cowork import CoworkTest
from tokenometer.analysis.costcheck import cowork_audit_check
from tokenometer.pricing.prices import load_fallback
from tokenometer.sources.cowork_local import CoworkLocalSource
from tokenometer.store.ingest import ingest

HAIKU = "claude-haiku-4-5-20251001"


def _mu(inp, out, cr=0, cw=0, cost=0.0):
    return {"inputTokens": inp, "outputTokens": out, "cacheReadInputTokens": cr, "cacheCreationInputTokens": cw,
            "webSearchRequests": 0, "costUSD": cost, "contextWindow": 200000, "maxOutputTokens": 32000}


RESULT_C1 = {  # key order as measured in some real lines: is_error first, type later
    "is_error": False, "duration_api_ms": 3000, "num_turns": 2, "result": SECRET, "session_id": "C1", "uuid": "r1",
    "type": "result", "subtype": "success", "duration_ms": 60000, "total_cost_usd": 0.05,
    "timestamp": "2026-09-01T10:01:30.000Z", "usage": {"input_tokens": 1}, "permission_denials": [SECRET],
    "modelUsage": {"claude-opus-5": _mu(1, 10, cr=1000, cw=100, cost=0.02),  # = transcript (2 answers)
                   "claude-opus-5[1m]": _mu(1, 10, cr=1000, cw=100, cost=0.021),  # same model as in the transcript
                   HAIKU: _mu(100, 50, cost=0.009)},                # background model, not in the transcript
}
RATE = {"type": "rate_limit_event", "_audit_timestamp": "2026-09-01T10:01:31.000Z",
        "rate_limit_info": {"status": "allowed", "unifiedWindows": {
            "five_hour": {"utilization": 0.42, "resetsAt": 1788256800},
            "seven_day": {"utilization": 0.77, "resetsAt": 1788600000}}}}


class CoworkAuditTest(unittest.TestCase):
    setUp = CoworkTest.setUp
    tearDown = CoworkTest.tearDown

    def write_audit(self, lines, tail=""):
        with open(self.audit, "w", encoding="utf-8", newline="\n") as fh:
            for line in lines:
                fh.write((line if isinstance(line, str) else json.dumps(line)) + "\n")
            fh.write(tail)

    def ingest(self):
        return ingest(self.store, [CoworkLocalSource()])

    def q(self, sql, *args):
        return self.store.conn.execute(sql, args).fetchall()

    def test_result_rate_and_background(self):
        self.write_audit([
            {"type": "user", "message": {"content": "total_cost_usd " + SECRET}},  # marker in text: parsed, ignored
            RESULT_C1, RATE,
            '{"type": "rate_limit_event", broken',
        ], tail='{"type":"result","session_id":"C1"')  # writer still busy
        stats = self.ingest()
        self.assertEqual((stats.audit_results_new, stats.background_records_new, stats.plan_samples_new), (1, 1, 1))
        row = self.q("SELECT * FROM audit_results")[0]
        self.assertEqual((row["session_key"], row["total_cost_usd"], row["duration_ms"], row["ts"]),
                         ("cowork_local:C1", 0.05, 60000.0, "2026-09-01T10:01:30.000Z"))
        bg = self.q("SELECT * FROM usage WHERE uid LIKE 'cowork_audit:%'")
        self.assertEqual([(r["uid"], r["model"], r["input"], r["output"], r["category"]) for r in bg],
                         [(f"cowork_audit:cowork_local:C1:r1:{HAIKU}", HAIKU, 100, 50, "cowork")])
        plan = self.q("SELECT * FROM plan_usage")[0]
        self.assertEqual((plan["source"], plan["five_hour"], plan["seven_day"], plan["resets_five_hour"]),
                         ("cowork_audit", 42.0, 77.0, "2026-09-01T10:00:00.000Z"))
        # second run: nothing doubles
        stats = self.ingest()
        self.assertEqual((stats.audit_results_new, stats.background_records_new), (0, 0))
        self.assertEqual(self.q("SELECT COUNT(*) FROM usage")[0][0], 4)  # 3 transcript answers + 1 background

    def test_incremental_append_and_suffix_models(self):
        self.write_audit([RESULT_C1])
        self.ingest()
        with open(self.audit, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"type": "result", "session_id": "D1", "uuid": "r2", "total_cost_usd": 0.01,
                                 "timestamp": "2026-09-02T09:00:30.000Z", "duration_ms": 1000,
                                 "modelUsage": {"claude-sonnet-4-6[1m]": _mu(1, 10, cost=0.01)}}) + "\n")
        stats = self.ingest()
        self.assertEqual((stats.audit_results_new, stats.background_records_new), (1, 0))  # [1m] = transcript model

    def test_copied_session_does_not_count_twice(self):
        # measured 05.11.2026: a Cowork session repeating the answers of an earlier one. Its rows belong to
        # the original (§6.2), yet its own audit lists the model -> must not become a background row.
        from tests.fixture_builder import _write
        from tests.test_cowork import _cowork
        user = self.audit.parent.parent
        _write(user / "local_s2" / ".claude" / "projects" / "-x" / "C2.jsonl", [
            _cowork("C2", "2026-09-03T08:00:00.000Z", "msg_K1"),  # same message as in C1, later
        ])
        _write(user / "local_s2" / "audit.jsonl", [
            {"type": "result", "session_id": "C2", "uuid": "r9", "total_cost_usd": 0.02,
             "timestamp": "2026-09-03T08:00:10.000Z", "modelUsage": {"claude-opus-5": _mu(1, 10, cost=0.02)}},
        ])
        self.write_audit([RESULT_C1])
        self.ingest()
        self.assertEqual(self.q("SELECT session_key FROM usage WHERE uid = 'anthropic:msg_K1:req_msg_K1'")[0][0],
                         "cowork_local:C1")
        bg = [r[0] for r in self.q("SELECT uid FROM usage WHERE uid LIKE 'cowork_audit:%'")]
        self.assertEqual(bg, [f"cowork_audit:cowork_local:C1:r1:{HAIKU}"])

    def test_cost_check_and_privacy(self):
        self.write_audit([RESULT_C1, RATE])
        self.ingest()
        check = cowork_audit_check(self.store, load_fallback())
        self.assertEqual((check["sessions_with_audit"], check["matched_sessions"], check["turns"],
                          check["background_records"]), (1, 1, 1, 1))
        self.assertAlmostEqual(check["audit_usd"], 0.05)
        self.assertGreater(check["ours_background_usd"], 0)
        self.assertEqual(check["duration_hours"], 0.017)  # 60 000 ms = 0.01667 h, rounded to 3 places
        self.store.commit()
        self.store.conn.execute("PRAGMA wal_checkpoint(FULL)")
        raw = b"".join(p.read_bytes() for p in self.tmp.glob("db.sqlite*"))
        self.assertNotIn(SECRET.encode(), raw)

    # --- A6.3: audit turns, hidden requests, aborted turns (measured 15.11.2026, docs/abgleich-cowork-audit.md) ---

    def write_transcript(self, *answers):
        from tests.fixture_builder import _user, _write
        from tests.test_cowork import CWD, _cowork
        _write(self.audit.parent / ".claude" / "projects" / "-cowork-folder" / "C1.jsonl",
               [_user("C1", "2026-09-01T10:00:00.000Z", CWD)] + [_cowork("C1", ts, mid) for ts, mid in answers])

    @staticmethod
    def result(uuid, ts, **usage):
        return {"type": "result", "subtype": "success", "session_id": "C1", "uuid": uuid, "total_cost_usd": 0.01,
                "timestamp": ts, "duration_ms": 1000, "result": SECRET,
                "modelUsage": {model: _mu(*u) for model, u in usage.items()}}

    def hidden(self):
        return [(r["uid"].split(":")[-3], r["model"], r["input"], r["output"], r["cache_write_5m"], r["cache_write_1h"],
                 r["cache_read"]) for r in self.q("SELECT * FROM usage WHERE uid LIKE 'cowork_audit:%:hidden'")]

    def test_compaction_request_becomes_hidden_row(self):
        # each transcript answer: input 1, output 10, cache write 100 (1h), cache read 1000 (test_cowork._cowork).
        # Turn r1 is billed with an automatic compaction on top (measured: ~165k cache read, ~5k output, no
        # transcript line); turn r2 has exactly its transcript answer.
        self.write_transcript(("2026-09-01T10:00:05.000Z", "msg_K1"), ("2026-09-01T10:01:00.000Z", "msg_K2"))
        self.write_audit([
            self.result("r1", "2026-09-01T10:00:30.000Z", **{"claude-opus-5": (1 + 5, 10 + 400, 1000 + 1500, 100 + 300)}),
            self.result("r2", "2026-09-01T10:01:30.000Z", **{"claude-opus-5[1m]": (1, 10, 1000, 100)}),
        ])
        stats = self.ingest()
        self.assertEqual(stats.background_records_new, 1)
        # cache writes take the turn's transcript split (all 1h here, as measured in Cowork)
        self.assertEqual(self.hidden(), [("r1", "claude-opus-5", 5, 400, 0, 300, 1500)])
        self.assertEqual(self.ingest().background_records_new, 0)  # second run: nothing doubles
        self.assertEqual(len(self.hidden()), 1)
        check = cowork_audit_check(self.store, load_fallback())
        self.assertEqual((check["hidden_records"], check["background_records"], check["turns_transcript_less"],
                          check["turns_transcript_more"]), (1, 0, 1, 0))
        self.assertGreater(check["ours_hidden_usd"], 0)
        tokens = check["turn_tokens"]["claude-opus-5"]
        self.assertEqual((tokens["transcript"]["output"], tokens["audit"]["output"]), (20, 420))
        # transcript + hidden = Cowork's own count, per field
        total = self.q("SELECT SUM(input), SUM(output), SUM(cache_write_5m + cache_write_1h), SUM(cache_read) "
                       "FROM usage WHERE model = 'claude-opus-5'")[0]
        self.assertEqual(tuple(total), (7, 420, 500, 3500))

    def test_aborted_turn_is_counted_from_the_transcript_only(self):
        # measured: Opus 5 had 436,166 cache-write tokens in 4 turns without result line (aborted, Cowork's
        # total_cost_usd never covers them). They stay in the count, fall into the next turn and create no row.
        self.write_transcript(("2026-09-01T10:00:05.000Z", "msg_K1"), ("2026-09-01T10:01:00.000Z", "msg_K2"),
                              ("2026-09-01T10:02:00.000Z", "msg_K4"))
        self.write_audit([
            self.result("r1", "2026-09-01T10:00:30.000Z", **{"claude-opus-5": (1, 10, 1000, 100)}),
            # the turn with msg_K2 ends without result line
            self.result("r3", "2026-09-01T10:02:30.000Z", **{"claude-opus-5": (1, 10, 1000, 100)}),
        ])
        self.ingest()
        self.assertEqual(self.hidden(), [])
        self.assertEqual(self.q("SELECT COUNT(*) FROM usage WHERE model = 'claude-opus-5' AND session_key = "
                                "'cowork_local:C1'")[0][0], 3)
        check = cowork_audit_check(self.store, load_fallback())
        self.assertEqual((check["hidden_records"], check["turns_transcript_more"], check["turns_transcript_less"]),
                         (0, 1, 0))

    def test_hidden_row_follows_a_growing_transcript(self):
        # a running session: the result line is there, the transcript still lacks an answer -> the gap shrinks
        # and the row disappears once the answer arrives (no stale double count)
        self.write_transcript(("2026-09-01T10:00:05.000Z", "msg_K1"))
        self.write_audit([self.result("r1", "2026-09-01T10:01:30.000Z", **{"claude-opus-5": (2, 20, 2000, 200)})])
        self.ingest()
        self.assertEqual(self.hidden(), [("r1", "claude-opus-5", 1, 10, 0, 100, 1000)])
        self.write_transcript(("2026-09-01T10:00:05.000Z", "msg_K1"), ("2026-09-01T10:01:00.000Z", "msg_K2"))
        self.ingest()
        self.assertEqual(self.hidden(), [])

    def test_turn_without_own_answer_gets_no_hidden_row(self):
        # all answers of the copy belong to the original (§6.2); its audit still bills them. Without the
        # own-answer rule the copy's whole turn would count a second time.
        from tests.fixture_builder import _write
        from tests.test_cowork import _cowork
        user = self.audit.parent.parent
        _write(user / "local_s2" / ".claude" / "projects" / "-x" / "C2.jsonl", [
            _cowork("C2", "2026-09-03T08:00:00.000Z", "msg_K1")])
        _write(user / "local_s2" / "audit.jsonl", [
            {"type": "result", "session_id": "C2", "uuid": "r9", "total_cost_usd": 0.02,
             "timestamp": "2026-09-01T09:00:00.000Z",  # before the copy's own answer: window without answers
             "modelUsage": {"claude-opus-5": _mu(1, 10, 1000, 100)}},
            {"type": "result", "session_id": "C2", "uuid": "r10", "total_cost_usd": 0.02,
             "timestamp": "2026-09-03T08:00:10.000Z", "modelUsage": {"claude-opus-5": _mu(1, 10, 1000, 100)}},
        ])
        self.write_audit([RESULT_C1])
        self.ingest()
        self.assertEqual(self.hidden(), [])
        own = self.q("SELECT session_key, uid FROM session_requests WHERE session_key = 'cowork_local:C2'")
        self.assertEqual([tuple(r) for r in own], [("cowork_local:C2", "anthropic:msg_K1:req_msg_K1")])

    def test_schema_5_database_rereads_cowork_and_finds_hidden_requests(self):
        from tokenometer.store.db import SCHEMA_VERSION, Store
        self.write_transcript(("2026-09-01T10:00:05.000Z", "msg_K1"))
        self.write_audit([self.result("r1", "2026-09-01T10:00:30.000Z", **{"claude-opus-5": (1, 10 + 400, 1000, 100)})])
        self.ingest()
        # turn the database back into schema 5: no session_requests, no hidden rows
        self.store.conn.execute("DROP TABLE session_requests")
        self.store.conn.execute("DELETE FROM usage WHERE uid LIKE 'cowork_audit:%'")
        self.store.conn.execute("UPDATE meta SET value = '5' WHERE key = 'schema_version'")
        self.store.commit()
        self.store.close()
        self.store = Store(self.tmp / "db.sqlite")
        self.assertEqual(self.store.schema_version(), SCHEMA_VERSION)
        self.assertEqual(self.q("SELECT COUNT(*) FROM source_files WHERE source = 'cowork_local' AND read_offset > 0")[0][0], 0)
        self.ingest()
        self.assertEqual(self.hidden(), [("r1", "claude-opus-5", 0, 400, 0, 0, 0)])

    def test_resets_at_conversion(self):
        # 1788256800 s = 2026-09-01T10:00:00Z (hand check: 1788220800 = 2026-09-01T00:00:00Z, + 10 h = 36000 s)
        self.assertEqual(datetime.fromtimestamp(1788256800, timezone.utc).isoformat(), "2026-09-01T10:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
