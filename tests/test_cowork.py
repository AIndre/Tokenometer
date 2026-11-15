"""Source cowork_local on a fake desktop-app folder (Pflichtenheft P6.1, R-DS-5, A6.4, A6.5)."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fixture_builder import SECRET, _assistant, _usage, _user, _write
from tokenometer import paths
from tokenometer.sources.cowork_local import CoworkLocalSource, read_session_metadata
from tokenometer.store import Store
from tokenometer.store.ingest import ingest

CWD = "C:\\Users\\x\\Documents\\cowork-folder"
# Files R-DS-5 forbids to open (names relative to the claude_<id> folder or the session folder)
FORBIDDEN_APP = ["config.json", "buddy-tokens.json", "ant-did", "Cookies", "Login Data", "Local State",
                 "Network/Cookies", "spaces-present/x/link-key", ".audit-key", "users.json"]
FORBIDDEN_SESSION = ["uploads/file.txt", "outputs/result.md", ".claude/.claude.json", ".claude/backups/b.json"]


def _cowork(sid, ts, mid, effort=None, model="claude-opus-5", cwd=CWD):
    line = _assistant(sid, ts, mid, f"req_{mid}", model, _usage(1, 10, cw_1h=100, cr=1000), "end_turn", cwd,
                      effort=effort)
    line["entrypoint"] = "local-agent"
    return line


class CoworkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        app = self.tmp / "Local" / "Claude-Data" / "claude_abc"
        user = app / "local-agent-mode-sessions" / "org-1" / "user-1"
        for name in FORBIDDEN_APP:
            p = app / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(SECRET, encoding="utf-8")
        meta = {"sessionId": "local_s1", "cliSessionId": "C1", "createdAt": 1, "lastActivityAt": 2,
                "model": "claude-opus-5", "effortOverride": "high", "scheduledTaskId": "task-xyz",
                "title": SECRET, "initialMessage": SECRET, "emailAddress": SECRET}
        (user / "local_s1.json").parent.mkdir(parents=True, exist_ok=True)
        (user / "local_s1.json").write_text(json.dumps(meta), encoding="utf-8")
        _write(user / "local_s1" / ".claude" / "projects" / "-cowork-folder" / "C1.jsonl", [
            _user("C1", "2026-09-01T10:00:00.000Z", CWD),
            _cowork("C1", "2026-09-01T10:00:05.000Z", "msg_K1"),            # no effort -> effortOverride
            _cowork("C1", "2026-09-01T10:01:00.000Z", "msg_K2", "medium"),  # effort in log wins
        ])
        for name in FORBIDDEN_SESSION:
            p = user / "local_s1" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(SECRET, encoding="utf-8")
        # audit.jsonl is allowed (§6.8.1, P6.2); here it holds message lines only, which are never parsed
        self.audit = user / "local_s1" / "audit.jsonl"
        _write(self.audit, [{"type": "user", "message": {"content": SECRET}},
                            {"type": "assistant", "message": {"content": [{"type": "text", "text": SECRET}]}}])
        # "ditto" agent session below agent/, no metadata effort
        (user / "agent").mkdir()
        (user / "agent" / "local_ditto_d1.json").write_text(json.dumps({"sessionId": "local_ditto_d1"}), encoding="utf-8")
        sandbox = str(user / "agent" / "local_ditto_d1" / "outputs")  # the app's own work folder
        _write(user / "agent" / "local_ditto_d1" / ".claude" / "projects" / "-x" / "D1.jsonl", [
            _cowork("D1", "2026-09-02T09:00:00.000Z", "msg_K3", model="claude-sonnet-4-6", cwd=sandbox),
        ])
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp / "Local"),
                                                "APPDATA": str(self.tmp / "Roaming")})
        self.env.start()
        self.store = Store(self.tmp / "db.sqlite")

    def tearDown(self):
        self.env.stop()
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_root_is_found(self):
        roots = paths.cowork_session_roots()
        self.assertEqual([r.name for r in roots], ["local-agent-mode-sessions"])

    def test_discovers_only_transcripts_and_audit(self):
        names = sorted(f.path.name for f in CoworkLocalSource().discover())
        self.assertEqual(names, ["C1.jsonl", "D1.jsonl", "audit.jsonl"])

    def test_records_category_session_and_effort_fallback(self):
        ingest(self.store, [CoworkLocalSource()])
        rows = {r["uid"]: r for r in self.store.conn.execute("SELECT * FROM usage")}
        self.assertEqual(len(rows), 3)
        k1, k2, k3 = rows["anthropic:msg_K1:req_msg_K1"], rows["anthropic:msg_K2:req_msg_K2"], rows["anthropic:msg_K3:req_msg_K3"]
        self.assertEqual({r["category"] for r in rows.values()}, {"cowork"})
        self.assertEqual(k1["session_key"], "cowork_local:C1")
        self.assertEqual((k1["effort"], k1["effort_source"]), ("high", "note"))
        self.assertEqual((k2["effort"], k2["effort_source"]), ("medium", "log"))
        self.assertEqual((k3["effort"], k3["effort_source"]), (None, "unknown"))
        self.assertEqual(sum(r["output"] for r in rows.values()), 30)
        # a real user folder stays a project, the app's sandbox becomes "no project"
        self.assertEqual(k1["project_key"], "c:/users/x/documents/cowork-folder")
        self.assertIsNone(k3["project_key"])
        projects = [r[0] for r in self.store.conn.execute("SELECT project_key FROM projects")]
        self.assertEqual(projects, ["c:/users/x/documents/cowork-folder"])

    def test_rds5_only_allowed_files_are_opened(self):
        source = CoworkLocalSource()
        ingest(self.store, [source])
        opened = sorted(Path(p).name for p in source.opened)
        self.assertEqual(opened, ["C1.jsonl", "D1.jsonl", "audit.jsonl", "local_ditto_d1.json", "local_s1.json"])
        for p in source.opened:
            for bad in FORBIDDEN_APP + FORBIDDEN_SESSION:
                self.assertFalse(Path(p).as_posix().endswith(bad), p)

    def test_metadata_keeps_allowed_fields_only(self):
        meta = read_session_metadata(next(self.tmp.rglob("local_s1.json")))
        self.assertEqual(set(meta), {"sessionId", "cliSessionId", "createdAt", "lastActivityAt", "model",
                                     "effortOverride", "scheduledTaskId"})
        self.assertIs(meta["scheduledTaskId"], True)
        self.assertNotIn(SECRET, json.dumps(meta))

    def test_remote_sessions_are_counted_only(self):
        # P6.7 (M3): the VM version lists its sessions; only the number of distinct sessionIds is used
        import copy

        from tokenometer.config import DEFAULTS, Config
        from tokenometer.doctor import run_checks
        from tokenometer.sources.cowork_local import REMOTE_FILE, remote_sessions

        user = next(self.tmp.rglob("user-1"))
        (user / REMOTE_FILE).write_text(json.dumps({"entries": [
            {"sessionId": "cse_a", "folders": [SECRET], "memoryEnabled": True},
            {"sessionId": "cse_b", "folders": [SECRET]}, {"sessionId": "cse_a"}, {"folders": [SECRET]}, "x"]}),
            encoding="utf-8")
        opened = []
        r = remote_sessions(paths.cowork_session_roots(), opened)
        self.assertEqual((r["files"], r["sessions"]), (1, 2))
        self.assertRegex(r["newest"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual([p.name for p in opened], [REMOTE_FILE])
        self.assertNotIn(SECRET, json.dumps(r))
        checks = run_checks(Config(copy.deepcopy(DEFAULTS)), None, None, "UTC")
        remote = [c for c in checks if c["check"] == "cowork_remote"]
        self.assertEqual(len(remote), 1)
        self.assertEqual(remote[0]["status"], "not_measurable")
        self.assertEqual(remote[0]["values"]["sessions"], 2)
        self.assertNotIn(SECRET, json.dumps(checks))

    def test_no_content_in_database(self):
        ingest(self.store, [CoworkLocalSource()])
        self.store.commit()
        self.store.conn.execute("PRAGMA wal_checkpoint(FULL)")
        raw = b"".join(p.read_bytes() for p in self.tmp.glob("db.sqlite*"))
        self.assertNotIn(SECRET.encode(), raw)


if __name__ == "__main__":
    unittest.main()
