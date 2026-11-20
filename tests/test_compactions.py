"""Claude Code compactions (system/compact_boundary, §6.1a, Frage 30, S15).

The summarizing request of a compaction is not in the transcript. The tool keeps the numbers of each
compact_boundary line (never its text), counts distinct compactions - a resumed session repeats the line with
the same uuid - and reports them in `doctor`. Since S17 (Frage 30, recommendation) each distinct compaction is
also counted as one estimated usage row "compaction:<uuid>" (cache read = preTokens, 5,000 output, owner
session's category and project); the setting estimate_compactions = false removes them again.
"""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.fixture_builder import SECRET, _assistant, _cost_state, _usage, _user, _write
from tests.test_cli import CliTest
from tokenometer.analysis.costcheck import COMPACTION_OUTPUT_TOKENS, compaction_check, compaction_owners
from tokenometer.config import DEFAULTS, Config
from tokenometer.doctor import run_checks
from tokenometer.pricing.prices import load_fallback
from tokenometer.sources.claude_code import ClaudeCodeSource
from tokenometer.store import Store
from tokenometer.store.db import SCHEMA_VERSION
from tokenometer.store.ingest import ingest

CWD = "D:\\proj\\delta"
OPUS = "claude-opus-4-6"
SONNET = "claude-sonnet-4-6"
FABLE = "claude-opus-4-5"


def compact(sid, ts, uuid, pre, post=30000, trigger="auto"):
    return {"type": "system", "subtype": "compact_boundary", "sessionId": sid, "timestamp": ts, "uuid": uuid,
            "parentUuid": None, "logicalParentUuid": "p-" + uuid, "cwd": CWD, "isSidechain": False,
            "version": "2.1.310", "entrypoint": "cli", "level": "info",
            "content": f"Conversation compacted {SECRET}",
            "compactMetadata": {"trigger": trigger, "preTokens": pre, "postTokens": post, "durationMs": 51000,
                                "cumulativeDroppedTokens": pre - post,
                                "preservedSegment": {"note": SECRET}, "preservedMessages": {"n": 3}}}


def synthetic(sid, ts):
    line = _assistant(sid, ts, "msg_syn_" + sid, "req_syn_" + sid, "<synthetic>", _usage(0, 0), "stop_sequence", CWD)
    return line


def answer(sid, ts, mid, model, out=100, cr=1000):
    return _assistant(sid, ts, mid, "req_" + mid, model, _usage(5, out, cr=cr), "end_turn", CWD)


class CompactionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        self.a = self.tmp / "p1" / "D--proj-delta"
        self.b = self.tmp / "p2" / "D--proj-delta"
        self.stores = []
        self.prices = load_fallback()

    def tearDown(self):
        for store in self.stores:
            store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def store(self, name="db"):
        store = Store(self.tmp / f"{name}.sqlite")
        self.stores.append(store)
        return store

    def run_ingest(self, store, roots):
        stats = ingest(store, [ClaudeCodeSource(roots=roots)])
        self.assertEqual(stats.files_failed, 0)
        return stats

    def write_sessions(self):
        # A: answers around a compaction; B: resumed from A, repeats A's line (same uuid), only a synthetic answer
        _write(self.a / "A.jsonl", [
            _user("A", "2026-10-01T10:00:00.000Z", CWD),
            answer("A", "2026-10-01T10:00:05.000Z", "msg_A1", OPUS),
            compact("A", "2026-10-01T11:00:00.000Z", "cb-1", 640000),
            answer("A", "2026-10-01T11:00:30.000Z", "msg_A2", OPUS),
        ])
        _write(self.b / "B.jsonl", [
            _user("B", "2026-10-01T10:00:00.000Z", CWD),
            compact("B", "2026-10-01T11:00:00.000Z", "cb-1", 640000),
            _user("B", "2026-10-02T09:00:00.000Z", CWD),
            synthetic("B", "2026-10-02T09:00:01.000Z"),
        ])
        # C: compaction before the first answer of the file -> model of the next answer
        _write(self.a / "C.jsonl", [
            _user("C", "2026-10-03T08:00:00.000Z", CWD),
            compact("C", "2026-10-03T08:00:10.000Z", "cb-2", 700000, trigger="manual"),
            answer("C", "2026-10-03T08:01:00.000Z", "msg_C1", SONNET),
        ])
        # D: no real answer at all (resumed context that failed) -> model from Claude Code's own bill
        _write(self.a / "D.jsonl", [
            _user("D", "2026-10-04T08:00:00.000Z", CWD),
            compact("D", "2026-10-04T08:00:10.000Z", "cb-3", 650000),
            synthetic("D", "2026-10-04T08:00:20.000Z"),
            _cost_state("D", 1.5, {FABLE: {"costUSD": 1.4, "cacheReadInputTokens": 650000},
                                   "claude-haiku-4-5": {"costUSD": 0.1}}),
        ])

    def test_numbers_owner_model_and_estimate(self):
        self.write_sessions()
        store = self.store()
        self.run_ingest(store, [self.tmp / "p1", self.tmp / "p2"])
        rows = store.conn.execute("SELECT * FROM compactions ORDER BY session_key").fetchall()
        self.assertEqual([(r["session_key"], r["uuid"], r["model"], r["pre_tokens"], r["post_tokens"], r["trigger"])
                          for r in rows],
                         [("claude_code:A", "cb-1", OPUS, 640000, 30000, "auto"),
                          ("claude_code:B", "cb-1", None, 640000, 30000, "auto"),
                          ("claude_code:C", "cb-2", SONNET, 700000, 30000, "manual"),
                          ("claude_code:D", "cb-3", None, 650000, 30000, "auto")])
        owners = {c["uuid"]: (c["session_key"], c["model"], c["copies"]) for c in compaction_owners(store, "claude_code")}
        self.assertEqual(owners, {"cb-1": ("claude_code:A", OPUS, 1), "cb-2": ("claude_code:C", SONNET, 0),
                                  "cb-3": ("claude_code:D", FABLE, 0)})
        chk = compaction_check(store, self.prices)
        expected = sum(self.prices.cost(m, output=COMPACTION_OUTPUT_TOKENS, cache_read=pre).usd
                       for m, pre in ((OPUS, 640000), (SONNET, 700000), (FABLE, 650000)))
        self.assertEqual((chk["compactions"], chk["sessions"], chk["resumed_copies"], chk["pre_tokens"], chk["no_price"]),
                         (3, 3, 1, 1990000, 0))
        self.assertAlmostEqual(chk["estimated_usd"], expected, places=6)
        self.assertEqual(chk["by_trigger"], {"auto": 2, "manual": 1})
        # counted as estimate (Frage 30): the three real answers plus one estimated row per distinct compaction
        self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM usage WHERE estimated = 0").fetchone()[0], 3)
        est = store.conn.execute(
            "SELECT uid, source, category, session_key, project_key, raw_project_key, model, input, output, "
            "cache_write_5m, cache_write_1h, cache_read, effort_source, is_copy FROM usage WHERE estimated = 1 "
            "ORDER BY uid").fetchall()
        project = store.conn.execute("SELECT project_key FROM sessions WHERE session_key = 'claude_code:A'").fetchone()[0]
        self.assertEqual([tuple(r) for r in est], [
            ("compaction:cb-1", "claude_code", "code", "claude_code:A", project, project, OPUS, 0, 5000, 0, 0, 640000,
             "unknown", 0),
            ("compaction:cb-2", "claude_code", "code", "claude_code:C", project, project, SONNET, 0, 5000, 0, 0, 700000,
             "unknown", 0),
            ("compaction:cb-3", "claude_code", "code", "claude_code:D", project, project, FABLE, 0, 5000, 0, 0, 650000,
             "unknown", 0)])
        self.assertEqual(chk["counted"], 3)
        # their cost is exactly the doctor's estimate (same prices, same numbers)
        cost = sum(self.prices.cost(r["model"], output=r["output"], cache_read=r["cache_read"]).usd for r in est)
        self.assertAlmostEqual(cost, chk["estimated_usd"], places=6)
        # R-DS-1: neither the notice text nor the preserved segment reaches the database
        dump = "\n".join(store.conn.iterdump())
        self.assertNotIn(SECRET, dump)

    def test_owner_does_not_depend_on_reading_order(self):
        self.write_sessions()
        first, second = self.store("first"), self.store("second")
        self.run_ingest(first, [self.tmp / "p1", self.tmp / "p2"])
        self.run_ingest(second, [self.tmp / "p2", self.tmp / "p1"])
        self.assertEqual(compaction_check(first, self.prices), compaction_check(second, self.prices))
        rows = "SELECT uid, session_key, model, output, cache_read FROM usage WHERE estimated = 1 ORDER BY uid"
        self.assertEqual([tuple(r) for r in first.conn.execute(rows)], [tuple(r) for r in second.conn.execute(rows)])

    def test_second_run_and_incremental_chunk(self):
        _write(self.a / "E.jsonl", [_user("E", "2026-10-05T08:00:00.000Z", CWD),
                                    compact("E", "2026-10-05T08:00:10.000Z", "cb-4", 620000)])
        store = self.store()
        self.run_ingest(store, [self.tmp / "p1"])
        self.assertEqual(compaction_owners(store, "claude_code")[0]["model"], None)
        model = "SELECT model FROM usage WHERE uid = 'compaction:cb-4'"
        self.assertEqual(store.conn.execute(model).fetchone()[0], "unknown")  # no price until the model is known
        with open(self.a / "E.jsonl", "a", encoding="utf-8", newline="\n") as fh:  # answer arrives later
            fh.write(json.dumps(answer("E", "2026-10-05T08:01:00.000Z", "msg_E1", SONNET)) + "\n")
        self.run_ingest(store, [self.tmp / "p1"])
        self.run_ingest(store, [self.tmp / "p1"])
        self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM compactions").fetchone()[0], 1)
        self.assertEqual(compaction_owners(store, "claude_code")[0]["model"], SONNET)  # nearest answer of the session
        self.assertEqual(store.conn.execute(model).fetchone()[0], SONNET)  # the estimated row follows
        self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM usage WHERE estimated = 1").fetchone()[0], 1)

    def test_doctor_reports_counted_and_the_switch_removes_the_rows(self):
        store = self.store()
        cfg = Config(copy.deepcopy(DEFAULTS))
        self.assertIs(cfg.get("estimate_compactions"), True)  # Frage 30: recommended way is the default
        checks = {c["check"]: c for c in run_checks(cfg, store, self.prices, "UTC")}
        self.assertNotIn("compactions", checks)  # nothing to report without compactions
        self.write_sessions()
        self.run_ingest(store, [self.tmp / "p1", self.tmp / "p2"])
        checks = {c["check"]: c for c in run_checks(cfg, store, self.prices, "UTC")}
        comp = checks["compactions"]
        self.assertEqual(comp["status"], "ok")
        self.assertEqual((comp["values"]["compactions"], comp["values"]["counted"], comp["values"]["pre_tokens"]),
                         (3, 3, 1990000))
        self.assertNotIn("by_session", comp["values"])
        real_sql = "SELECT COUNT(*), SUM(output), SUM(cache_read) FROM usage WHERE estimated = 0"
        real = tuple(store.conn.execute(real_sql).fetchone())
        # switched off: the estimated rows go, the real ones stay, doctor falls back to "not measurable"
        roots = [self.tmp / "p1", self.tmp / "p2"]
        stats = ingest(store, [ClaudeCodeSource(roots=roots)], estimate_compactions=False)
        self.assertEqual(stats.compaction_records_new, 0)
        self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM usage WHERE estimated = 1").fetchone()[0], 0)
        self.assertEqual(tuple(store.conn.execute("SELECT COUNT(*), SUM(output), SUM(cache_read) FROM usage")
                               .fetchone()), real)
        comp = {c["check"]: c for c in run_checks(cfg, store, self.prices, "UTC")}["compactions"]
        self.assertEqual((comp["status"], comp["values"]["counted"]), ("not_measurable", 0))
        # and on again: the same three rows come back
        self.assertEqual(ingest(store, [ClaudeCodeSource(roots=roots)]).compaction_records_new, 3)

    def test_schema_6_database_rereads_transcripts(self):
        self.write_sessions()
        store = self.store()
        self.run_ingest(store, [self.tmp / "p1", self.tmp / "p2"])
        store.conn.execute("DROP TABLE compactions")
        store.conn.execute("UPDATE meta SET value = '6' WHERE key = 'schema_version'")
        store.commit()
        store.close()
        self.stores.remove(store)
        store = self.store()
        self.assertEqual(store.schema_version(), SCHEMA_VERSION)
        self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM source_files WHERE read_offset > 0").fetchone()[0], 0)
        usage = store.conn.execute("SELECT COUNT(*), SUM(output) FROM usage").fetchone()
        self.run_ingest(store, [self.tmp / "p1", self.tmp / "p2"])
        self.assertEqual(compaction_check(store, self.prices)["compactions"], 3)
        self.assertEqual(tuple(store.conn.execute("SELECT COUNT(*), SUM(output) FROM usage").fetchone()), tuple(usage))


class CompactionCliTest(unittest.TestCase):
    """Text of the doctor line in both languages (locale key doctor.compactions), on the CLI fixture tree."""

    setUp = CliTest.setUp
    tearDown = CliTest.tearDown
    run_cli = CliTest.run_cli

    def test_doctor_text(self):
        _write(self.tmp / "projects" / "D--proj-delta" / "S9.jsonl", [
            _user("S9", "2026-10-03T08:00:00.000Z", CWD),
            answer("S9", "2026-10-03T08:00:05.000Z", "msg_S9", SONNET),
            compact("S9", "2026-10-03T08:00:10.000Z", "cb-9", 700000),
        ])
        self.run_cli("ingest")
        _, de, _ = self.run_cli("doctor", "--lang", "de")
        _, en, _ = self.run_cli("doctor", "--lang", "en")
        self.assertIn("Komprimierungen in Claude Code: 1 in 1 Sitzungen (700.000 Token", de)
        self.assertIn("geschätzt mitgezählt", de)
        self.assertIn("Claude Code compactions: 1 in 1 sessions (700,000 tokens", en)
        self.assertIn("counted as an estimate", en)
        self.assertNotIn(SECRET, de + en)
        # tables: the compaction is marked and explained, the chat note does not appear
        code, out, err = self.run_cli("daily", "--no-ingest", "--lang", "de")
        self.assertEqual(code, 0, err)
        self.assertIn("≈ = geschätzt: 705.000 Token in 1 Komprimierungen in Claude Code", out)
        self.assertNotIn("claude.ai-Export", out)
        doc = json.loads(self.run_cli("daily", "--no-ingest", "--json")[1])["data"]["total"]
        self.assertEqual((doc["estimated_records"], doc["chat_estimated_records"], doc["estimated_tokens"]),
                         (1, 0, 705000))
        # switched off: the next ingest removes the row, doctor says "not counted"
        self.assertEqual(self.run_cli("config", "set", "estimate_compactions", "false")[0], 0)
        self.run_cli("ingest")
        _, de, _ = self.run_cli("doctor", "--lang", "de")
        self.assertIn("nicht gezählt", de)
        doc = json.loads(self.run_cli("daily", "--no-ingest", "--json")[1])["data"]["total"]
        self.assertEqual(doc["estimated_records"], 0)


del CliTest  # imported for its fixture only; its tests run in test_cli

if __name__ == "__main__":
    unittest.main()
