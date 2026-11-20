"""Chat import from the claude.ai data export (Pflichtenheft §6.8.3, P6.4, P6.5, A6.1, A6.2, R-DS-1)."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import chat_fixture as fx
from tests.fixture_builder import _assistant, _usage, _user, _write
from tests.test_compactions import compact as compact_line
from tokenometer import paths
from tokenometer.analysis import aggregate
from tokenometer.cli import main
from tokenometer.config import DEFAULTS
from tokenometer.output import headless, htmlreport
from tokenometer.sources import chat_export
from tokenometer.store.db import Store

NODE = shutil.which("node")
ASSETS = Path(htmlreport.__file__).resolve().parent / "report"


def est(chars, factor=3.5):
    return int(round(chars / factor))


class ChatImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-chat-"))
        self.store = Store(self.tmp / "db.sqlite")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def usage(self):
        return {r["uid"]: dict(r) for r in self.store.conn.execute("SELECT * FROM usage")}

    def test_single_zip_counts_by_the_rule(self):
        rep = chat_export.import_export(self.store, fx.write_single(self.tmp / "export.zip"), 3.5)
        self.assertEqual((rep.variant, rep.conversations, rep.messages, rep.new), ("single", 2, 5, 2))
        rows = self.usage()
        self.assertEqual(len(rows), 3)  # one record per assistant answer, both branches of conversation A
        a1 = rows[f"chat_export:{fx.CONV_A}:10000000-0000-4000-8000-000000000002"]
        self.assertEqual(a1["output"], est(fx.A1_OUT))
        self.assertEqual(a1["input"], est(fx.A1_IN + fx.H1_IN))
        self.assertEqual(a1["thinking"], est(fx.A1_THINK))
        a1b = rows[f"chat_export:{fx.CONV_A}:10000000-0000-4000-8000-000000000003"]
        self.assertEqual((a1b["input"], a1b["output"]), (est(fx.H1_IN), est(fx.A1B_OUT)))  # a retry reads the prompt again
        for r in rows.values():
            self.assertEqual((r["category"], r["source"], r["estimated"], r["model"]), ("chat", "chat_export", 1, "unknown"))
            self.assertEqual(r["cache_read"] + r["cache_write_5m"] + r["cache_write_1h"], 0)  # context is not estimated
        self.assertEqual(rep.estimated_tokens, sum(r["input"] + r["output"] for r in rows.values()))

    # quality round, session 11 ----------------------------------------------------------------------
    def test_corrupt_part_zip_in_a_folder_is_a_clean_error(self):
        folder = fx.write_manifest_folder(self.tmp / "exp")
        (folder / "conversations-000.zip").write_bytes(b"PK\x03\x04 not really a zip")
        with self.assertRaises(chat_export.ExportError) as ctx:
            chat_export.open_export(folder)
        self.assertEqual(ctx.exception.args[0], "chat.error.bad_zip")

    def test_manifest_names_cannot_point_outside_the_export(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        fx.write_single(outside / "elsewhere.zip")
        folder = fx.write_manifest_folder(self.tmp / "exp")
        manifest = next(folder.glob("manifest-*.json"))
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["data_files"] = [{"category": "conversations", "filename": str(outside / "elsewhere.zip")},
                              {"category": "conversations", "filename": "..\\outside\\elsewhere.zip"}]
        manifest.write_text(json.dumps(data), encoding="utf-8")
        inp = chat_export.open_export(folder)
        self.assertFalse([o for o in inp.opened if "elsewhere" in o], inp.opened)
        self.assertTrue(inp.parts)  # falls back to the conversation ZIPs inside the folder

    def test_wrong_types_in_the_export_are_ignored(self):
        convs = fx.conversations()
        convs[0]["chat_messages"][0]["attachments"] = 5
        convs[1]["chat_messages"] = 7
        rep = chat_export.import_export(self.store, fx.write_single(self.tmp / "t.zip", convs), 3.5)
        self.assertEqual(rep.conversations, len(convs))
        created, names = chat_export._manifest_info(json.dumps({"data_files": 3}).encode())
        self.assertEqual(names, [])

    def test_oversized_member_is_refused_before_reading(self):
        path = fx.write_single(self.tmp / "big.zip")
        with mock.patch.object(chat_export, "MAX_MEMBER_BYTES", 10):
            with self.assertRaises(chat_export.ExportError) as ctx:
                chat_export.open_export(path)
        self.assertEqual(ctx.exception.args[0], "chat.error.too_large")
        code_err = io.StringIO()
        with mock.patch.object(chat_export, "MAX_MEMBER_BYTES", 10), contextlib.redirect_stderr(code_err), \
                mock.patch.dict(os.environ, {"TOKENOMETER_HOME": str(self.tmp / "home")}):
            code = main(["import-chat", str(path), "--home", str(self.tmp / "home")])
        self.assertEqual(code, 2)
        self.assertIn("2 GB", code_err.getvalue())

    def test_both_variants_give_the_same_records(self):
        variants = {
            "single": fx.write_single(self.tmp / "s.zip"),
            "manifest-folder": fx.write_manifest_folder(self.tmp / "folder"),
            "manifest-file": fx.write_manifest_folder(self.tmp / "folder2") / "manifest-test-2026-11-05-21-33-51.json",
            "manifest-zip": fx.write_manifest_zip(self.tmp / "m.zip"),
        }
        results = {}
        for name, path in variants.items():
            with self.subTest(variant=name):
                store = Store(":memory:")
                rep = chat_export.import_export(store, path, 3.5)
                self.assertEqual(rep.variant, "single" if name == "single" else "manifest")
                if name != "single":
                    self.assertEqual(rep.export_created_at, "2026-11-05T21:33:51.000Z")
                results[name] = sorted(tuple(r) for r in store.conn.execute(
                    "SELECT uid, ts, input, output, thinking FROM usage"))
                store.close()
        self.assertEqual(len({json.dumps(v) for v in results.values()}), 1)

    def test_users_json_and_other_categories_are_never_opened(self):
        for path in (fx.write_single(self.tmp / "s.zip"), fx.write_manifest_folder(self.tmp / "f"),
                     fx.write_manifest_zip(self.tmp / "m.zip")):
            rep = chat_export.import_export(Store(":memory:"), path, 3.5)
            with self.subTest(path=path.name):
                self.assertTrue(rep.opened)
                for name in rep.opened:
                    self.assertNotIn("users.json", name)
                    self.assertNotIn("light_metadata", name)
                    self.assertNotIn("memories", name)
                    self.assertNotIn("projects.json", name)

    # A6.1 ------------------------------------------------------------------------------------
    def test_importing_twice_doubles_nothing(self):
        path = fx.write_manifest_folder(self.tmp / "f")
        first = chat_export.import_export(self.store, path, 3.5)
        before = self.usage()
        events = self.store.conn.execute("SELECT COUNT(*) FROM activity").fetchone()[0]
        second = chat_export.import_export(self.store, path, 3.5)
        self.assertEqual(self.usage(), before)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM activity").fetchone()[0], events)
        self.assertEqual((second.new, second.changed, second.unchanged, second.missing), (0, 0, 2, 0))
        self.assertIsNotNone(second.same_as_import)
        self.assertIsNone(first.same_as_import)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM chat_imports").fetchone()[0], 2)

    def test_missing_conversations_are_marked_not_deleted_and_can_return(self):
        chat_export.import_export(self.store, fx.write_single(self.tmp / "1.zip"), 3.5)
        # a newer export without conversation B (deleted on claude.ai)
        newer = [dict(c, updated_at=c["updated_at"]) for c in fx.without_b()]
        rep = chat_export.import_export(self.store, fx.write_manifest_folder(self.tmp / "2", newer), 3.5)
        self.assertEqual((rep.missing, rep.missing_total), (1, 1))
        row = self.store.conn.execute("SELECT missing_since FROM chat_conversations WHERE conv_uuid = ?",
                                      (fx.CONV_B,)).fetchone()
        self.assertEqual(row[0], "2026-11-05T21:33:51.000Z")  # "fehlt im Export seit" = export time
        self.assertEqual(len(self.usage()), 3)  # its usage stays
        back = chat_export.import_export(self.store, fx.write_manifest_folder(self.tmp / "3"), 3.5)
        self.assertEqual((back.returned, back.missing_total), (1, 0))

    def test_older_export_marks_nothing_missing(self):
        chat_export.import_export(self.store, fx.write_manifest_folder(self.tmp / "new"), 3.5)
        rep = chat_export.import_export(self.store, fx.write_single(self.tmp / "old.zip", fx.without_b()), 3.5)
        self.assertTrue(rep.older_than_last)
        self.assertEqual(rep.missing_total, 0)

    def test_changed_conversation_is_updated(self):
        chat_export.import_export(self.store, fx.write_single(self.tmp / "1.zip"), 3.5)
        rep = chat_export.import_export(self.store, fx.write_single(self.tmp / "2.zip", fx.changed_a()), 3.5)
        self.assertEqual((rep.new, rep.changed, rep.unchanged), (0, 1, 1))
        self.assertEqual(len(self.usage()), 4)
        row = self.store.conn.execute("SELECT messages, main_path_messages FROM chat_conversations WHERE conv_uuid = ?",
                                      (fx.CONV_A,)).fetchone()
        self.assertEqual(tuple(row), (5, 4))  # H1 -> A1b -> H2 -> A2; the first answer A1 is a side branch

    def test_answer_reads_every_human_message_since_the_last_answer(self):
        convs = fx.conversations(with_b=False)
        c = {"uuid": "cccccccc-0000-4000-8000-00000000000c", "name": fx.MARK, "summary": "",
             "created_at": "2026-11-04T08:00:00Z", "updated_at": "2026-11-04T08:01:00Z", "chat_messages": [
                 {"uuid": "30000000-0000-4000-8000-000000000001", "sender": "human", "created_at": "2026-11-04T08:00:00Z",
                  "parent_message_uuid": fx.ROOT, "content": [{"type": "injected_prompt_block", "prompt": "p" * 14}]},
                 {"uuid": "30000000-0000-4000-8000-000000000002", "sender": "human", "created_at": "2026-11-04T08:00:01Z",
                  "parent_message_uuid": "30000000-0000-4000-8000-000000000001", "content": [{"type": "text", "text": "q" * 21}]},
                 {"uuid": "30000000-0000-4000-8000-000000000003", "sender": "assistant", "created_at": "2026-11-04T08:01:00Z",
                  "parent_message_uuid": "30000000-0000-4000-8000-000000000002", "content": [{"type": "text", "text": "a" * 7}]},
             ]}
        chat_export.import_export(self.store, fx.write_single(self.tmp / "c.zip", convs + [c]), 3.5)
        row = self.usage()["chat_export:cccccccc-0000-4000-8000-00000000000c:30000000-0000-4000-8000-000000000003"]
        self.assertEqual((row["input"], row["output"]), (est(14 + 21), est(7)))

    def test_main_path_is_the_newest_branch(self):
        chat_export.import_export(self.store, fx.write_single(self.tmp / "1.zip"), 3.5)
        main = {r[0] for r in self.store.conn.execute("SELECT msg_uuid FROM chat_messages WHERE on_main_path = 1 "
                                                      "AND conv_uuid = ?", (fx.CONV_A,))}
        self.assertEqual(main, {"10000000-0000-4000-8000-000000000001", "10000000-0000-4000-8000-000000000003"})

    # P6.5 ------------------------------------------------------------------------------------
    def test_changing_the_factor_re_estimates(self):
        chat_export.import_export(self.store, fx.write_single(self.tmp / "1.zip"), 3.5)
        self.assertFalse(chat_export.ensure_factor(self.store, 3.5))
        self.assertTrue(chat_export.ensure_factor(self.store, 4.0))
        a1b = self.usage()[f"chat_export:{fx.CONV_A}:10000000-0000-4000-8000-000000000003"]
        self.assertEqual(a1b["output"], est(fx.A1B_OUT, 4.0))

    # R-DS-1 ----------------------------------------------------------------------------------
    def test_no_content_in_the_database(self):
        for path in (fx.write_single(self.tmp / "s.zip"), fx.write_manifest_zip(self.tmp / "m.zip")):
            chat_export.import_export(self.store, path, 3.5)
        self.store.conn.execute("PRAGMA wal_checkpoint(FULL)")
        self.store.close()
        for f in self.tmp.glob("db.sqlite*"):
            with self.subTest(file=f.name):
                data = f.read_bytes()
                self.assertNotIn(fx.MARK.encode(), data)
                self.assertNotIn("not supported".encode(), data)
        self.store = Store(self.tmp / "db.sqlite")

    def test_errors_for_things_that_are_no_export(self):
        (self.tmp / "empty").mkdir()
        (self.tmp / "x.txt").write_text("x", encoding="utf-8")
        (self.tmp / "bad.zip").write_bytes(b"not a zip")
        for path, key in ((self.tmp / "nope", "chat.error.not_found"), (self.tmp / "empty", "chat.error.no_conversations"),
                          (self.tmp / "x.txt", "chat.error.no_conversations"), (self.tmp / "bad.zip", "chat.error.bad_zip")):
            with self.subTest(path=path.name):
                with self.assertRaises(chat_export.ExportError) as cm:
                    chat_export.open_export(path)
                self.assertEqual(cm.exception.args[0], key)


class ChatCliTest(unittest.TestCase):
    """import-chat and the marking of estimated values in every output (A6.2)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-chatcli-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        (self.home / "config.json").write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC",
                                                           "language": "de"}), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp / "noclaude"),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()
        self.export = fx.write_manifest_folder(self.tmp / "export")

    def tearDown(self):
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--home", str(self.home)])
        return code, out.getvalue(), err.getvalue()

    def test_import_chat_text_and_json(self):
        code, out, err = self.run_cli("import-chat", str(self.export))
        self.assertEqual(code, 0, err)
        self.assertIn("2 Gespräche", out)
        self.assertIn("Manifest mit Teil-ZIPs", out)
        code, out, _ = self.run_cli("import-chat", str(self.export), "--json")
        doc = json.loads(out)
        self.assertEqual((doc["command"], doc["data"]["unchanged"], doc["data"]["new"]), ("import-chat", 2, 0))
        code, _, err = self.run_cli("import-chat", str(self.tmp / "nothing"))
        self.assertEqual(code, 2)
        self.assertIn("Nicht gefunden", err)

    def test_estimated_values_are_marked_in_every_table(self):
        self.assertEqual(self.run_cli("import-chat", str(self.export))[0], 0)
        for cmd in (["daily"], ["weekly"], ["monthly"], ["sessions"], ["models"], ["projects"],
                    ["daily", "--category", "chat"]):
            with self.subTest(cmd=cmd):
                code, out, err = self.run_cli(*cmd, "--no-ingest")
                self.assertEqual(code, 0, err)
                self.assertIn("≈", out)
                self.assertIn("≈ = geschätzt", out)
                self.assertNotIn(fx.MARK, out)
        code, out, _ = self.run_cli("daily", "--no-ingest", "--json")
        doc = json.loads(out)["data"]
        self.assertEqual(doc["total"]["estimated_records"], 3)
        self.assertEqual(doc["total"]["estimated_tokens"], doc["total"]["total_tokens"])
        self.assertTrue(all(r["estimated_records"] > 0 for r in doc["rows"]))

    def test_chat_time_uses_its_own_threshold(self):
        self.run_cli("import-chat", str(self.export))
        doc = json.loads(self.run_cli("daily", "--no-ingest", "--json")[1])["data"]
        rows = {r["key"]: r for r in doc["rows"]}
        self.assertEqual(rows["2026-11-01"]["active_seconds"], 300.0)  # 10:00 -> 10:01 -> 10:05, gaps <= 15 min
        self.assertEqual(rows["2026-11-02"]["active_seconds"], 0.0)  # one gap of 30 min
        (self.home / "config.json").write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC",
                                                           "chat_idle_threshold_minutes": 45}), encoding="utf-8")
        doc = json.loads(self.run_cli("daily", "--no-ingest", "--json")[1])["data"]
        self.assertEqual({r["key"]: r["active_seconds"] for r in doc["rows"]}["2026-11-02"], 1800.0)

    def test_estimated_values_are_marked_in_exports(self):
        self.run_cli("import-chat", str(self.export))
        out_dir = self.tmp / "exports"
        for fmt in ("md", "json", "csv", "xlsx"):
            with self.subTest(fmt=fmt):
                target = out_dir / f"x.{'zip' if fmt == 'csv' else fmt}"
                code, _, err = self.run_cli("export", "--format", fmt, "--out", str(target), "--no-ingest")
                self.assertEqual(code, 0, err)
                data = target.read_bytes()
                self.assertNotIn(fx.MARK.encode(), data)
                if fmt == "json":  # ASCII-encoded JSON: compare the decoded document
                    doc = json.loads(data)["data"]
                    titles = [c["title"] for c in doc["overview"]["columns"]]
                    self.assertIn("davon geschätzt (Token)", titles)
                    self.assertEqual(doc["overview"]["rows"][-1]["estimated_tokens"],
                                     doc["overview"]["rows"][-1]["total_tokens"])
                    self.assertTrue(any(r["value"].startswith("≈ = geschätzt") for r in doc["notes"]["rows"]))
                if fmt == "md":
                    text = data.decode("utf-8")
                    self.assertIn("davon geschätzt (Token)", text)
                    self.assertIn("≈ = geschätzt", text)

    def test_report_twins_carry_the_estimated_sums(self):
        self.run_cli("import-chat", str(self.export))
        report = self.tmp / "report.html"
        self.assertEqual(self.run_cli("report", "--out", str(report), "--no-ingest")[0], 0)
        html = report.read_text(encoding="utf-8")
        self.assertNotIn(fx.MARK, html)
        data = htmlreport.extract_data(html)
        self.assertEqual(data["meta"]["estimated_records"], 3)
        cli = json.loads(self.run_cli("daily", "--no-ingest", "--json")[1])["data"]["total"]
        rep = aggregate.select(data)["total"]
        self.assertEqual((rep["estimated_records"], rep["estimated_tokens"]), (cli["estimated_records"], cli["estimated_tokens"]))
        if NODE:  # the browser twin (model.js) sums the same two fields
            job = self.tmp / "job.json"
            job.write_text(json.dumps(data), encoding="utf-8")
            script = ("const TM=require(process.argv[1]);const fs=require('fs');"
                      "const m=TM.prepare(JSON.parse(fs.readFileSync(process.argv[2],'utf8')));"
                      "process.stdout.write(JSON.stringify(TM.summary(m,{},'day').total));")
            res = subprocess.run([NODE, "-e", script, str(ASSETS / "model.js"), str(job)], capture_output=True,
                                 text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            js = json.loads(res.stdout)
            self.assertEqual((js["estimated_records"], js["estimated_tokens"]), (3, cli["estimated_tokens"]))

    @unittest.skipIf(headless.find_browser() is None, "no Edge/Chrome")
    def test_share_picture_marks_estimated_tokens(self):
        self.run_cli("import-chat", str(self.export))
        target = self.tmp / "card.png"
        code, out, err = self.run_cli("export", "--format", "png", "--out", str(target), "--json", "--no-ingest")
        self.assertEqual(code, 0, err + out)
        info = json.loads(out)["data"]
        texts = "\n".join(info["texts"])
        self.assertIn("≈ ", texts)
        self.assertIn("der Token geschätzt", texts)
        self.assertNotIn(fx.MARK, texts)

    def write_compaction(self):
        """A Claude Code session with one compaction (Frage 30): estimated like the chat, explained separately."""
        cwd = "D:\\proj\\delta"
        _write(self.tmp / "noclaude" / "projects" / "D--proj-delta" / "S1.jsonl", [
            _user("S1", "2026-11-01T08:00:00.000Z", cwd),
            _assistant("S1", "2026-11-01T08:00:05.000Z", "msg_S1", "req_S1", "claude-sonnet-4-6", _usage(5, 100, cr=1000),
                       "end_turn", cwd),
            compact_line("S1", "2026-11-01T08:00:10.000Z", "cb-1", 700000),
        ])
        self.assertEqual(self.run_cli("ingest")[0], 0)

    def test_chat_and_compaction_notes_are_separate(self):
        self.write_compaction()
        self.run_cli("import-chat", str(self.export))
        doc = json.loads(self.run_cli("daily", "--no-ingest", "--json")[1])["data"]["total"]
        self.assertEqual((doc["estimated_records"], doc["chat_estimated_records"]), (4, 3))
        chat_tokens = doc["chat_estimated_tokens"]
        self.assertEqual(doc["estimated_tokens"] - chat_tokens, 705000)  # cache read 700,000 + output 5,000
        code, out, err = self.run_cli("daily", "--no-ingest")
        self.assertEqual(code, 0, err)
        self.assertIn("in 3 Chat-Antworten aus dem claude.ai-Export", out)  # the chat note counts the chat only
        self.assertIn("≈ = geschätzt: 705.000 Token in 1 Komprimierungen in Claude Code", out)
        target = self.tmp / "x.md"
        self.assertEqual(self.run_cli("export", "--format", "md", "--out", str(target), "--no-ingest")[0], 0)
        text = target.read_text(encoding="utf-8")
        self.assertIn("in 3 Chat-Antworten", text)
        self.assertIn("in 1 Komprimierungen in Claude Code", text)
        # both twins sum the estimated part the same way, split by the chat category
        report = self.tmp / "report.html"
        self.assertEqual(self.run_cli("report", "--out", str(report), "--no-ingest")[0], 0)
        data = htmlreport.extract_data(report.read_text(encoding="utf-8"))
        self.assertEqual(data["meta"]["compaction_output_tokens"], 5000)
        rep = aggregate.select(data)["total"]
        self.assertEqual((rep["estimated_records"], rep["estimated_tokens"]), (4, doc["estimated_tokens"]))
        chat = aggregate.select(data, category="chat")["total"]
        self.assertEqual((chat["estimated_records"], chat["estimated_tokens"]), (3, chat_tokens))
        browser = headless.find_browser()
        if browser is None:
            return
        work = self.tmp / "browser"
        work.mkdir()
        res = headless.selftest(browser, report, work, 1280, 900, "light")
        self.assertTrue(res.get("ok"), res)
        footer = "\n".join(res["footer"])
        self.assertIn("1 Komprimierungen in Claude Code", footer)
        self.assertIn("aus dem claude.ai-Export", footer)
        self.assertIn("705.000 Token", footer)
        self.assertNotIn(fx.MARK, footer)

    def test_changed_factor_applies_without_new_import(self):
        self.run_cli("import-chat", str(self.export))
        before = json.loads(self.run_cli("daily", "--no-ingest", "--json")[1])["data"]["total"]["output"]
        factor = 2 * DEFAULTS["chat_chars_per_token"]  # twice the characters per token: half the tokens
        self.assertEqual(self.run_cli("config", "set", "chat_chars_per_token", str(factor))[0], 0)
        after = json.loads(self.run_cli("daily", "--no-ingest", "--json")[1])["data"]["total"]["output"]
        self.assertLess(after, before)
        self.assertAlmostEqual(after, before / 2, delta=3)


if __name__ == "__main__":
    unittest.main()
