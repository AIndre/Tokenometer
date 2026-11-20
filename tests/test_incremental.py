"""Incremental ingest must give the same result as reading everything at once (§3.3, A1.4; gaps from S11).

Before session 13 three things depended on *when* a file was read:
- a title or api-request line that was alone in a newly appended chunk was lost;
- the mapping of cwd sub-folders onto project roots was written into usage.project_key once and never
  revisited, so a sub-folder that became a root later kept its earlier rows on the parent;
- a file replaced by one of the same length (new mtime) was "continued" from its old offset, i.e. not read.
Every test compares against a fresh store that reads the final files in one go.
"""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests.fixture_builder import _assistant, _usage, _user
from tokenometer.sources.claude_code import ClaudeCodeSource
from tokenometer.store import Store
from tokenometer.store.db import SCHEMA_FILE, SCHEMA_VERSION
from tokenometer.store.ingest import ingest

ROOT = "D:\\proj\\gamma"
SUB = "D:\\proj\\gamma\\tools"
MODEL = "claude-opus-5-5"


def line(obj) -> str:
    return json.dumps(obj) + "\n"


def api_request(rid, effort):
    return {"type": "api-request", "id": rid, "timestamp": "2026-11-10T09:00:00.500Z",
            "params": {"model": MODEL, "output_config": {"effort": effort}}}


class IncrementalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        self.projects = self.tmp / "projects"
        self.stores = []

    def tearDown(self):
        for store in self.stores:
            store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def store(self, name):
        store = Store(self.tmp / f"{name}.sqlite")
        self.stores.append(store)
        return store

    def run_ingest(self, store, titles=True):
        stats = ingest(store, [ClaudeCodeSource(roots=[self.projects], store_titles=titles)])
        self.assertEqual(stats.files_failed, 0)
        return stats

    def append(self, path: Path, *objs) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            for obj in objs:
                fh.write(line(obj))

    def fresh(self):
        store = self.store(f"fresh{len(self.stores)}")
        self.run_ingest(store)
        return store

    @staticmethod
    def usage(store):
        return store.conn.execute("SELECT uid, project_key, effort, effort_source, output FROM usage "
                                  "ORDER BY uid").fetchall()

    def test_title_alone_in_new_chunk(self):
        f = self.projects / "D--proj-gamma" / "s1.jsonl"
        self.append(f, _user("s1", "2026-11-10T09:00:00.000Z", ROOT))
        store = self.store("inc")
        self.run_ingest(store)
        self.append(f, {"type": "custom-title", "sessionId": "s1", "customTitle": "Erster Titel"})
        self.run_ingest(store)
        title = lambda s: s.conn.execute("SELECT title FROM sessions WHERE session_key = 'claude_code:s1'").fetchone()[0]
        self.assertEqual(title(store), "Erster Titel")
        self.append(f, {"type": "ai-title", "sessionId": "s1", "aiTitle": "Neuer Titel"})
        self.run_ingest(store)
        self.assertEqual(title(store), "Neuer Titel")  # a newer title wins, as in one read
        self.assertEqual(title(self.fresh()), "Neuer Titel")

    def test_title_of_unknown_session_creates_no_row(self):
        f = self.projects / "D--proj-gamma" / "s1.jsonl"
        self.append(f, _user("s1", "2026-11-10T09:00:00.000Z", ROOT))
        store = self.store("inc")
        self.run_ingest(store)
        self.append(f, {"type": "custom-title", "sessionId": "nobody", "customTitle": "x"})
        self.run_ingest(store)
        self.assertEqual(store.counts()["sessions"], 1)

    def test_titles_stay_off_without_store_titles(self):
        f = self.projects / "D--proj-gamma" / "s1.jsonl"
        self.append(f, _user("s1", "2026-11-10T09:00:00.000Z", ROOT))
        store = self.store("inc")
        self.run_ingest(store, titles=False)
        self.append(f, {"type": "custom-title", "sessionId": "s1", "customTitle": "geheim"})
        self.run_ingest(store, titles=False)
        self.assertIsNone(store.conn.execute("SELECT title FROM sessions").fetchone()[0])

    def test_api_request_alone_in_earlier_chunk(self):
        f = self.projects / "D--proj-gamma" / "s1.jsonl"
        self.append(f, _user("s1", "2026-11-10T09:00:00.000Z", ROOT), api_request("req-1", "xhigh"),
                    api_request("req-2", "low"))
        store = self.store("inc")
        self.run_ingest(store)
        answer = _assistant("s1", "2026-11-10T09:00:05.000Z", "m1", "r1", MODEL, _usage(10, 100), "end_turn", ROOT,
                            requestRef="req-1")
        other = _assistant("s1", "2026-11-10T09:00:09.000Z", "m2", "r2", MODEL, _usage(10, 50), "end_turn", ROOT,
                           requestRef="req-9")  # no matching request anywhere: stays unknown
        self.append(f, answer, other)
        self.run_ingest(store)
        rows = {r["uid"]: (r["effort"], r["effort_source"]) for r in self.usage(store)}
        self.assertEqual(rows, {"anthropic:m1:r1": ("xhigh", "log"), "anthropic:m2:r2": (None, "unknown")})
        self.assertEqual([tuple(r) for r in self.usage(store)], [tuple(r) for r in self.usage(self.fresh())])

    def test_direct_effort_needs_no_rescan(self):
        f = self.projects / "D--proj-gamma" / "s1.jsonl"
        self.append(f, api_request("req-1", "xhigh"))
        store = self.store("inc")
        self.run_ingest(store)
        self.append(f, _assistant("s1", "2026-11-10T09:00:05.000Z", "m1", "r1", MODEL, _usage(10, 100), "end_turn",
                                  ROOT, effort="medium", requestRef="req-1"))
        self.run_ingest(store)
        self.assertEqual(self.usage(store)[0]["effort"], "medium")  # the line's own field comes first (§6.4)

    def test_subfolder_mapping_does_not_depend_on_read_order(self):
        # session a starts in the project root and works in a sub-folder
        a = self.projects / "D--proj-gamma" / "a.jsonl"
        self.append(a, _user("a", "2026-11-10T09:00:00.000Z", ROOT),
                    _assistant("a", "2026-11-10T09:00:05.000Z", "m1", "r1", MODEL, _usage(1, 10), "end_turn", SUB))
        store = self.store("inc")
        self.run_ingest(store)
        key = lambda s, uid: s.conn.execute("SELECT project_key FROM usage WHERE uid = ?", (uid,)).fetchone()[0]
        self.assertEqual(key(store, "anthropic:m1:r1"), "d:/proj/gamma")
        # later a session starts in the sub-folder itself: it becomes a root of its own
        b = self.projects / "D--proj-gamma-tools" / "b.jsonl"
        self.append(b, _user("b", "2026-11-11T09:00:00.000Z", SUB),
                    _assistant("b", "2026-11-11T09:00:05.000Z", "m2", "r2", MODEL, _usage(1, 20), "end_turn", SUB))
        self.run_ingest(store)
        fresh = self.fresh()
        self.assertEqual(key(fresh, "anthropic:m1:r1"), "d:/proj/gamma/tools")
        self.assertEqual(key(store, "anthropic:m1:r1"), "d:/proj/gamma/tools")
        self.assertEqual([tuple(r) for r in self.usage(store)], [tuple(r) for r in self.usage(fresh)])
        raw = store.conn.execute("SELECT DISTINCT raw_project_key FROM usage").fetchall()
        self.assertEqual([r[0] for r in raw], ["d:/proj/gamma/tools"])

    def test_replaced_file_of_same_length_is_read_again(self):
        f = self.projects / "D--proj-gamma" / "s1.jsonl"
        first = _assistant("s1", "2026-11-10T09:00:05.000Z", "mA", "r1", MODEL, _usage(1, 11), "end_turn", ROOT)
        second = _assistant("s1", "2026-11-10T09:00:05.000Z", "mB", "r1", MODEL, _usage(1, 22), "end_turn", ROOT)
        self.assertEqual(len(line(first)), len(line(second)))
        self.append(f, first)
        store = self.store("inc")
        self.run_ingest(store)
        size = f.stat().st_size
        f.write_text(line(second), encoding="utf-8", newline="\n")
        os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 5_000_000_000))  # same size, new mtime
        self.assertEqual(f.stat().st_size, size)
        stats = self.run_ingest(store)
        self.assertEqual(stats.lines, 1)
        self.assertEqual({r["uid"]: r["output"] for r in self.usage(store)},
                         {"anthropic:mA:r1": 11, "anthropic:mB:r1": 22})  # history is kept (E-04)

    def test_replaced_longer_file_is_read_from_the_start(self):
        f = self.projects / "D--proj-gamma" / "s1.jsonl"
        self.append(f, _assistant("s1", "2026-11-10T09:00:05.000Z", "mA", "r1", MODEL, _usage(1, 11), "end_turn",
                                  ROOT))
        store = self.store("inc")
        self.run_ingest(store)
        f.write_text(line(_assistant("s1", "2026-11-10T09:00:06.000Z", "mB", "r1", MODEL, _usage(1, 22), "end_turn",
                                     ROOT, effort="high")) * 3, encoding="utf-8", newline="\n")
        stats = self.run_ingest(store)
        self.assertEqual((stats.lines, stats.broken_lines), (3, 0))  # not continued mid-line
        self.assertIn("anthropic:mB:r1", {r["uid"] for r in self.usage(store)})

    def test_append_still_reads_only_the_new_lines(self):
        f = self.projects / "D--proj-gamma" / "s1.jsonl"
        self.append(f, _user("s1", "2026-11-10T09:00:00.000Z", ROOT), _user("s1", "2026-11-10T09:00:01.000Z", ROOT))
        store = self.store("inc")
        self.assertEqual(self.run_ingest(store).lines, 2)
        self.append(f, _user("s1", "2026-11-10T09:00:02.000Z", ROOT))
        self.assertEqual(self.run_ingest(store).lines, 1)
        os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 5_000_000_000))  # touched only
        self.assertEqual(self.run_ingest(store).lines, 0)
        state = store.file_state(str(f))
        self.assertEqual(len(state["tail_hash"]), 64)


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_schema_4_database_gets_the_new_columns(self):
        path = self.tmp / "old.sqlite"
        old_schema = SCHEMA_FILE.read_text(encoding="utf-8")
        old_schema = old_schema.replace(
            "  missing_since TEXT,\n  tail_hash TEXT", "  missing_since TEXT")
        old_schema = old_schema.replace(
            "  source_path TEXT,\n  raw_project_key TEXT", "  source_path TEXT")
        code = "\n".join(row.split("--")[0] for row in old_schema.splitlines())
        self.assertNotIn("raw_project_key", code)
        self.assertNotIn("tail_hash", code)
        conn = sqlite3.connect(path)
        conn.executescript(old_schema)
        conn.execute("INSERT INTO meta VALUES ('schema_version', '4')")
        conn.execute("INSERT INTO usage (uid, source, category, session_key, project_key, ts, model) "
                     "VALUES ('u1', 'claude_code', 'code', 'claude_code:s', 'd:/proj/gamma', "
                     "'2026-11-10T09:00:00.000Z', 'm')")
        conn.execute("INSERT INTO source_files (path, source, size, mtime_ns, read_offset) "
                     "VALUES ('a.jsonl', 'claude_code', 10, 1, 10)")
        conn.commit()
        conn.close()
        store = Store(path)
        try:
            self.assertEqual(store.schema_version(), SCHEMA_VERSION)
            self.assertEqual(store.conn.execute("SELECT raw_project_key FROM usage").fetchone()[0], "d:/proj/gamma")
            self.assertIsNone(store.file_state("a.jsonl")["tail_hash"])  # no hash yet: trusted as before
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
