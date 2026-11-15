"""Calibration of chat_chars_per_token on transcripts (P6.5, scripts/calibrate_chat_factor.py)."""

import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "calibrate_chat_factor", Path(__file__).resolve().parents[1] / "scripts" / "calibrate_chat_factor.py")
cal = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cal)

MARK = "MERKTEXT-KALIBRIERUNG"


def line(mid, block, out, thinking=0):
    usage = {"input_tokens": 1, "output_tokens": out}
    if thinking:
        usage["output_tokens_details"] = {"thinking_tokens": thinking}
    return json.dumps({"type": "assistant", "requestId": "r" + mid, "message": {
        "id": mid, "model": "claude-test", "usage": usage, "content": [block]}})


class CalibrateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-cal-"))
        text = {"type": "text", "text": MARK + "x" * 79}  # 100 characters
        tool = {"type": "tool_use", "id": "t", "name": "Bash", "input": {"c": "y" * 91}}  # 100 characters as JSON
        lines = [
            line("m1", text, 50),                       # text: 100 chars / 50 tokens = 2.0
            line("m1", text, 50),                       # the same block again (resume copy): counted once
            line("m2", tool, 25),                       # tool_use: 100 / 25 = 4.0
            line("m3", {"type": "thinking", "thinking": "", "signature": "s"}, 400),  # thinking: left out
            line("m3", text, 400),
            line("m4", text, 5),                        # below --min-tokens: left out
            line("m5", text, 500, thinking=450),        # thinking tokens without a block: left out
        ]
        (self.tmp / "a.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_factors_per_kind_and_nothing_but_numbers(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cal.main([str(self.tmp), "--json"])
        self.assertNotIn(MARK, out.getvalue())
        doc = json.loads(out.getvalue())
        f = doc["factors"]
        self.assertEqual(f["*|text"]["chars_per_token"], 2.0)
        self.assertEqual(f["*|tool_use"]["chars_per_token"], 4.0)
        self.assertEqual(f["*|*"]["answers"], 2)
        self.assertEqual((doc["stats"]["skipped_thinking"], doc["stats"]["skipped_small"]), (2, 1))

    def test_since_measures_only_newer_answers(self):
        # re-measure from time to time, e.g. after switching to English
        dated = [json.loads(x) for x in (self.tmp / "a.jsonl").read_text(encoding="utf-8").splitlines()]
        for i, obj in enumerate(dated):
            obj["timestamp"] = "2026-11-01T10:00:00Z" if i < 2 else "2026-11-20T10:00:00Z"
        (self.tmp / "a.jsonl").write_text("\n".join(json.dumps(o) for o in dated) + "\n", encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cal.main([str(self.tmp), "--json", "--since", "2026-11-15"])
        doc = json.loads(out.getvalue())
        self.assertNotIn("*|text", doc["factors"])  # the text answer m1 is older
        self.assertEqual(doc["factors"]["*|tool_use"]["chars_per_token"], 4.0)
        self.assertEqual(doc["stats"]["skipped_before_since"], 2)


if __name__ == "__main__":
    unittest.main()
