"""Effort chain stages 2-5 (Pflichtenheft §6.4, P3.1, A3.1).

Every expectation below is worked out by hand from the notes, the config and the settings
written in setUp - see the comment next to each answer.
"""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from tests.fixture_builder import SECRET, _assistant, _usage, _write
from tokenometer import paths
from tokenometer.analysis.effort import EffortResolver, model_matches, read_claude_settings, read_notes, to_utc_z
from tokenometer.analysis.query import Analyzer, Filters
from tokenometer.cli import main
from tokenometer.pricing.prices import load_fallback
from tokenometer.sources.claude_code import ClaudeCodeSource
from tokenometer.store import Store
from tokenometer.store.ingest import ingest

OPUS, SONNET, HAIKU = "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"
D = "2026-11-03T"

# uid -> (effort, effort_source), worked out by hand
EXPECTED = {
    # project P: notes 09:00 opus medium, 11:00Z opus max (written as 12:00+01:00), 12:00 sonnet high,
    # chain start 13:00 opus low, next-session.json (worktree) at 14:00 opus xhigh; no config entry
    "p1": ("medium", "default"),  # 08:00 opus, before any note -> settings: model opus, effortLevel medium
    "p2": ("medium", "note"),     # 09:30 -> note 09:00
    "p3": ("high", "log"),        # 10:30, effort in the log line wins over every note
    "p4": ("max", "note"),        # 11:30 -> note 11:00Z (offset converted)
    "p5": ("medium", "default"),  # 12:30 opus -> newest note is the sonnet one: model does not fit
    "p6": ("high", "note"),       # 12:30 sonnet -> sonnet note 12:00
    "p7": ("low", "note"),        # 13:30 -> chain log "gestartet" 13:00
    "p8": ("xhigh", "note"),      # 14:30 -> next-session.json in the worktree, file time 14:00
    "p9": (None, "unknown"),      # 14:40 haiku -> note is opus; no config; settings fit neither
    # project Q: config.project_effort by folder name = "high" (any model)
    "q1": ("high", "config"),
    "q2": ("high", "config"),     # sonnet too
    # project S: config entry as object, only for opus
    "s1": ("max", "config"),      # opus
    "s2": ("low", "default"),     # sonnet -> config does not fit -> modelSettings[claude-sonnet-5-5] = low
    # project R: nothing configured
    "r1": ("low", "default"),     # sonnet -> modelSettings
    "r2": ("medium", "default"),  # opus -> global effortLevel, settings model "opus[1m]" fits
    "r3": (None, "unknown"),      # haiku
}


def _a(uid, ts, model, cwd, effort=None):
    return _assistant("S-" + uid, D + ts, "msg_" + uid, "req_" + uid, model, _usage(1, 10), "end_turn", cwd,
                      effort=effort)


class EffortChainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        work = self.tmp / "work"
        self.dirs = {name: work / name for name in ("proj-p", "proj-q", "proj-s", "proj-r")}
        for d in self.dirs.values():
            d.mkdir(parents=True)
        p = self.dirs["proj-p"]
        _write(p / ".claude" / "tokenometer-effort.jsonl", [
            {"ts": D + "09:00:00Z", "model": "opus", "effort": "medium", "by": "grossprojekte"},
            {"ts": D + "12:00:00+01:00", "model": "opus", "effort": "max", "by": "grossprojekte"},
            {"ts": D + "12:00:00Z", "model": "sonnet", "effort": "high"},
            {"ts": D + "12:10:00Z", "model": "opus", "effort": "ultra"},  # invalid level: ignored
            {"ts": "2026-11-03 12:20", "effort": "low"},  # no time zone: ignored, not guessed
        ], tail="{broken\n")
        _write(p / ".claude" / "uebergabe" / "log.jsonl", [
            {"zeit": D + "12:59:00.000Z", "ereignis": "übergabe", "modell": "opus", "effort": "max"},  # not a start
            {"zeit": D + "13:00:00.000Z", "ereignis": "gestartet", "modell": "opus", "effort": "low",
             "ausgabe": SECRET},
        ])
        nxt = p / ".claude" / "worktrees" / "w1" / ".claude" / "next-session.json"
        nxt.parent.mkdir(parents=True)
        nxt.write_text(json.dumps({"bereit": True, "modell": "opus", "effort": "xhigh", "prompt": SECRET}),
                       encoding="utf-8")
        stamp = datetime(2026, 11, 3, 14, 0, tzinfo=timezone.utc).timestamp()
        os.utime(nxt, (stamp, stamp))

        projects = self.tmp / "projects"
        pp, pq, ps, pr = (str(self.dirs[n]) for n in ("proj-p", "proj-q", "proj-s", "proj-r"))
        _write(projects / "p" / "S-p.jsonl", [
            _a("p1", "08:00:00.000Z", OPUS, pp), _a("p2", "09:30:00.000Z", OPUS, pp),
            _a("p3", "10:30:00.000Z", OPUS, pp, effort="high"), _a("p4", "11:30:00.000Z", OPUS, pp),
            _a("p5", "12:30:00.000Z", OPUS, pp), _a("p6", "12:30:01.000Z", SONNET, pp),
            _a("p7", "13:30:00.000Z", OPUS, pp), _a("p8", "14:30:00.000Z", OPUS, pp),
            _a("p9", "14:40:00.000Z", HAIKU, pp),
        ])
        _write(projects / "q" / "S-q.jsonl", [_a("q1", "10:00:00.000Z", OPUS, pq), _a("q2", "10:01:00.000Z", SONNET, pq)])
        _write(projects / "s" / "S-s.jsonl", [_a("s1", "10:00:00.000Z", OPUS, ps), _a("s2", "10:01:00.000Z", SONNET, ps)])
        _write(projects / "r" / "S-r.jsonl", [
            _a("r1", "10:00:00.000Z", SONNET, pr), _a("r2", "10:01:00.000Z", OPUS, pr), _a("r3", "10:02:00.000Z", HAIKU, pr),
        ])
        self.projects = projects
        self.claude_dir = self.tmp / "claude"
        self.claude_dir.mkdir()
        (self.claude_dir / "settings.json").write_text(json.dumps({
            "model": "opus[1m]", "effortLevel": "medium", "hooks": {"Stop": []},
            "modelSettings": {"claude-sonnet-5-5": {"effortLevel": "low"}, "claude-x": {"effortLevel": "bogus"}},
        }), encoding="utf-8")
        self.project_effort = {"proj-q": "high", pp.replace("\\", "/") + "-nope": "max",
                               "proj-s": {"effort": "max", "model": "opus"}}

        self.store = Store(self.tmp / "db.sqlite")
        ingest(self.store, [ClaudeCodeSource(roots=[projects], store_titles=False)])

    def tearDown(self):
        self.store.close()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def analyzer(self):
        project_paths = {r[0]: r[1] for r in self.store.conn.execute("SELECT project_key, path FROM projects")}
        settings = read_claude_settings(self.claude_dir / "settings.json")
        return Analyzer(self.store, load_fallback(), timezone.utc,
                        effort=EffortResolver(project_paths, self.project_effort, settings))

    # A3.1 ------------------------------------------------------------------------------
    def test_every_record_has_effort_and_origin_by_the_chain(self):
        # uid = "anthropic:msg_<name>:req_<name>"
        got = {r["uid"].split(":")[1][len("msg_"):]: (r["effort"], r["effort_source"])
               for r in self.analyzer().records(Filters())}
        self.assertEqual(set(got), set(EXPECTED))
        for name, want in EXPECTED.items():
            with self.subTest(record=name):
                self.assertEqual(got[name], want)

    def test_stored_values_stay_log_only(self):
        # stages 2-5 are applied when evaluating; the database keeps what the log says
        rows = dict(self.store.conn.execute("SELECT effort_source, COUNT(*) FROM usage GROUP BY 1").fetchall())
        self.assertEqual(rows, {"log": 1, "unknown": 15})

    def test_effort_filter_and_shares_use_resolved_values(self):
        a = self.analyzer()
        self.assertEqual(a.effort_sources(), {"config": 3, "default": 5, "log": 1, "note": 5, "unknown": 2})
        self.assertEqual(a.summarize("effort", Filters(effort="medium"))["total"]["records"], 4)  # p1 p2 p5 r2
        self.assertEqual(a.summarize("effort", Filters(effort="unknown"))["total"]["records"], 2)  # p9 r3

    def test_notes_reader_uses_only_named_fields(self):
        notes = read_notes(self.dirs["proj-p"])
        self.assertEqual([(n.ts, n.effort, n.by) for n in notes], [
            (D + "09:00:00.000Z", "medium", "grossprojekte"),
            (D + "11:00:00.000Z", "max", "grossprojekte"),
            (D + "12:00:00.000Z", "high", "note"),
            (D + "13:00:00.000Z", "low", "sitzungskette"),
            (D + "14:00:00.000Z", "xhigh", "next-session"),
        ])
        self.assertNotIn(SECRET, repr(notes))  # R-DS-1: prompt/ausgabe never kept

    def test_note_file_with_bom(self):
        # Windows PowerShell 5.1 (Add-Content -Encoding utf8) starts a new file with a BOM
        d = self.tmp / "bom"
        (d / ".claude").mkdir(parents=True)
        line = json.dumps({"ts": D + "09:00:00Z", "model": "opus", "effort": "high", "by": "grossprojekte"})
        (d / ".claude" / "tokenometer-effort.jsonl").write_bytes(b"\xef\xbb\xbf" + line.encode("utf-8") + b"\r\n")
        self.assertEqual([(n.effort, n.by) for n in read_notes(d)], [("high", "grossprojekte")])

    def test_helpers(self):
        self.assertEqual(to_utc_z("2026-11-03T12:00:00+01:00"), "2026-11-03T11:00:00.000Z")
        self.assertIsNone(to_utc_z("2026-11-03T12:00:00"))
        self.assertTrue(model_matches("opus[1m]", OPUS))
        self.assertTrue(model_matches(None, HAIKU))
        self.assertFalse(model_matches("default", OPUS))
        self.assertFalse(model_matches("opus", SONNET))
        s = read_claude_settings(self.claude_dir / "settings.json")
        self.assertEqual(s, {"model": "opus[1m]", "effort": "medium", "per_model": {"claude-sonnet-5-5": "low"}})
        self.assertEqual(read_claude_settings(self.tmp / "missing.json"), {})

    def test_settings_file_is_only_read(self):
        before = (self.claude_dir / "settings.json").read_bytes()
        self.analyzer().records(Filters())
        self.assertEqual((self.claude_dir / "settings.json").read_bytes(), before)

    def test_cli_uses_chain_and_config_set(self):
        home = self.tmp / "home"
        home.mkdir()
        (home / "config.json").write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC",
                                                      "sources": {"claude_code": {"paths": [str(self.projects)]}}}),
                                          encoding="utf-8")
        env = {"CLAUDE_CONFIG_DIR": str(self.claude_dir), "LOCALAPPDATA": str(self.tmp / "lad"),
               "APPDATA": str(self.tmp / "ad")}

        def run(*args):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main([*args, "--home", str(home)])
            return code, out.getvalue(), err.getvalue()

        code, out, err = run("models", "--json")
        self.assertEqual(code, 0, err)
        # without project_effort: q1 q2 s1 -> default (opus medium / sonnet low / opus medium), s2 default
        self.assertEqual(json.loads(out)["data"]["effort_sources"],
                         {"default": 8, "log": 1, "note": 5, "unknown": 2})
        self.assertEqual(run("config", "set", "project_effort.proj-q", "high")[0], 0)
        self.assertEqual(run("config", "set", "project_effort.proj-s", '{"effort": "max", "model": "opus"}')[0], 0)
        code, _, err = run("config", "set", "project_effort.proj-r", "ultra", "--lang", "de")
        self.assertEqual(code, 2)
        self.assertIn("erlaubt sind", err)
        code, out, err = run("models", "--json", "--no-ingest")
        self.assertEqual(json.loads(out)["data"]["effort_sources"],
                         {"config": 3, "default": 5, "log": 1, "note": 5, "unknown": 2})
        code, out, err = run("models", "--lang", "de", "--no-ingest")
        self.assertIn("vermutet", out)
        self.assertNotIn(SECRET, out + err)
        self.assertEqual(run("config", "set", "project_effort.proj-q", "null")[0], 0)  # null removes the entry
        stored = json.loads((home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["project_effort"], {"proj-s": {"effort": "max", "model": "opus"}})


class DesktopSessionEffortTest(unittest.TestCase):
    """P6.6 (§6.8.2): effort from claude-code-sessions metadata as stage `note`, never a source of records."""

    def setUp(self):
        from tokenometer.sources.code_sessions import read_session_efforts

        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        user = self.tmp / "Local" / "Claude-Data" / "claude_abc" / "claude-code-sessions" / "org-1" / "user-1"
        user.mkdir(parents=True)
        meta = {"cliSessionId": "sess-desk", "effort": "xhigh", "model": "claude-opus-5-5", "title": SECRET,
                "cwd": SECRET, "createdAt": 1, "lastActivityAt": 2}
        (user / "local_aaa.json").write_text(json.dumps(meta), encoding="utf-8")
        (user / "local_bbb.json").write_text(json.dumps({"cliSessionId": "sess-x", "effort": "turbo"}), encoding="utf-8")
        (user / "local_ccc.json").write_text(json.dumps({"cliSessionId": "sess-any", "effort": "low"}), encoding="utf-8")
        (user / "scheduled-tasks.json").write_text(SECRET, encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp / "Local"), "APPDATA": str(self.tmp / "Roaming")})
        self.env.start()
        self.opened = []
        self.meta = read_session_efforts(opened=self.opened)

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_only_allowed_files_and_fields(self):
        self.assertEqual(sorted(p.name for p in self.opened), ["local_aaa.json", "local_bbb.json", "local_ccc.json"])
        # invalid effort "turbo" is dropped; no title or folder survives
        self.assertEqual(self.meta, {"sess-desk": ("xhigh", "claude-opus-5-5"), "sess-any": ("low", None)})
        self.assertNotIn(SECRET, json.dumps(self.meta))

    def test_resolver_stage_note(self):
        r = EffortResolver({}, {}, settings={}, session_effort=self.meta)
        rec = {"category": "code", "model": OPUS, "project_key": None, "ts": D + "10:00:00Z",
               "session_key": "claude_code:sess-desk", "effort": None, "effort_source": "unknown"}
        self.assertEqual(r.resolve(rec), ("xhigh", "note"))
        # the model must fit, like every note
        self.assertEqual(r.resolve(dict(rec, model=SONNET)), (None, "unknown"))
        # metadata without a model fits every model
        self.assertEqual(r.resolve(dict(rec, model=SONNET, session_key="claude_code:sess-any")), ("low", "note"))
        # the log always wins; Cowork keeps what its source decided
        self.assertEqual(r.resolve(dict(rec, effort="high", effort_source="log")), ("high", "log"))
        self.assertEqual(r.resolve(dict(rec, category="cowork")), (None, "unknown"))
        self.assertEqual(r.resolve(dict(rec, session_key="claude_code:other")), (None, "unknown"))


if __name__ == "__main__":
    unittest.main()
