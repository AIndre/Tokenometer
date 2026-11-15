"""HTML report (Pflichtenheft P4.2-P4.6, A4.2, R-DS-1, R-DS-2).

A4.2: the sums the report computes from its embedded JSON equal the CLI for the same filters. Checked
twice: with the Python twin (aggregate.select) and, if Node.js is installed, with the report's own
model.js - the code that runs in the browser.
"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fixture_builder import SECRET, build
from tokenometer import paths
from tokenometer.analysis import aggregate
from tokenometer.cli import main
from tokenometer.output import headless, htmlreport

NODE = shutil.which("node")
ASSETS = htmlreport.ASSETS
COMPARE = ("records", "input", "output", "cache_write_5m", "cache_write_1h", "cache_read", "total_tokens", "sessions")

# (CLI options, report filter) - project/model as substrings like the CLI
FILTERS = [
    ([], {}),
    (["--since", "2026-11-04"], {"since": "2026-11-04"}),
    (["--until", "2026-11-03"], {"until": "2026-11-03"}),
    (["--category", "code"], {"category": "code"}),
    (["--project", "beta"], {"project": "beta"}),
    (["--project", "alpha"], {"project": "alpha"}),
    (["--model", "opus"], {"model": "opus"}),
    (["--effort", "high"], {"effort": "high"}),
    (["--effort", "unknown"], {"effort": "unknown"}),
    (["--until", "2026-11-03", "--model", "sonnet"], {"until": "2026-11-03", "model": "sonnet"}),
    (["--since", "2027-01-01"], {"since": "2027-01-01"}),
]


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        build(self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.write_config({})
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_config(self, extra):
        cfg = {"prices": {"auto_update": False}, "timezone": "UTC", **extra}
        (self.home / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--home", str(self.home)])
        return code, out.getvalue(), err.getvalue()

    def write_report(self, *extra):
        target = self.tmp / "out" / "report.html"
        code, out, err = self.run_cli("report", "--out", str(target), *extra)
        self.assertEqual(code, 0, err)
        return target.read_text(encoding="utf-8"), out, err

    # P4.6 / R-DS-1 -----------------------------------------------------------------------------
    def test_report_is_one_file_without_content_or_network(self):
        html, out, _ = self.write_report()
        self.assertIn("report.html", out)
        self.assertNotIn(SECRET, html)  # R-DS-1: no conversation text, no titles by default
        self.assertNotIn("title ", json.dumps(htmlreport.extract_data(html)["dims"]["sessions"]))
        self.assertIsNone(re.search(r"""(src|href)\s*=\s*["']https?:""", html))  # nothing loaded from the net
        for marker in ("@@CSS@@", "@@JS@@", "@@LANG@@", "@@VERSION@@", "@@I18N@@", "@@DATA@@"):
            self.assertNotIn(marker, html)
        for name in htmlreport.SCRIPTS:
            self.assertIn((ASSETS / name).read_text(encoding="utf-8")[:60], html)
        data = htmlreport.extract_data(html)
        self.assertEqual(data["format"], aggregate.FORMAT)
        self.assertEqual(data["meta"]["records"], 7)
        self.assertEqual(sorted(data["dims"]["categories"]), ["chat", "code", "cowork"])

    def test_titles_only_with_store_titles(self):  # R-DS-2
        self.write_config({"store_titles": True})
        html, _, _ = self.write_report()
        titles = [s[3] for s in htmlreport.extract_data(html)["dims"]["sessions"] if s[3]]
        self.assertEqual(titles, [f"title {SECRET}"])

    def test_report_json_and_default_path(self):
        code, out, err = self.run_cli("report", "--json")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["command"], "report")
        self.assertEqual(len(doc["data"]["facts"][0]), len(doc["data"]["fact_fields"]))
        code, out, err = self.run_cli("report", "--lang", "en")
        self.assertEqual(code, 0, err)
        self.assertTrue((self.home / "report.html").exists())
        self.assertIn('<html lang="en">', (self.home / "report.html").read_text(encoding="utf-8"))

    def test_command_line_filters_become_the_start_view(self):
        html, _, err = self.write_report("--since", "2026-11-04", "--project", "beta", "--model", "o")
        initial = htmlreport.extract_data(html)["meta"]["initial"]
        self.assertEqual(initial["since"], "2026-11-04")
        dims = htmlreport.extract_data(html)["dims"]
        self.assertEqual(dims["projects"][int(initial["proj"][2:])][1], "beta")
        self.assertIsNone(initial["model"])  # "o" matches several models
        self.assertIn("--model", err)

    # A4.2 ----------------------------------------------------------------------------------------
    def cli_daily(self, options):
        code, out, err = self.run_cli("daily", "--json", *options)
        self.assertEqual(code, 0, err)
        return json.loads(out)["data"]

    @staticmethod
    def report_filter(data, f):
        dims = data["dims"]
        g = {k: f[k] for k in ("since", "until", "category", "effort") if k in f}
        if "project" in f:
            needle = f["project"].lower()
            g["projects"] = {i for i, p in enumerate(dims["projects"]) if any(needle in (x or "").lower() for x in p)}
        if "model" in f:
            g["models"] = {i for i, m in enumerate(dims["models"]) if f["model"] in m}
        return g

    def assert_same(self, cli, rep, where):
        for name in COMPARE:
            self.assertEqual(rep[name], cli[name], f"{where}: {name}")
        self.assertAlmostEqual(rep["cost_usd"], cli["cost_usd"], places=6, msg=f"{where}: cost")
        self.assertAlmostEqual(rep["active_seconds"], cli["active_seconds"], places=2, msg=f"{where}: active")
        self.assertAlmostEqual(rep["presence_seconds"], cli["presence_seconds"], places=2, msg=f"{where}: presence")

    def test_a42_python_twin_matches_cli(self):
        data = htmlreport.extract_data(self.write_report()[0])
        for options, f in FILTERS:
            with self.subTest(options=options):
                cli = self.cli_daily(options)
                rep = aggregate.select(data, **self.report_filter(data, f))
                self.assert_same(cli["total"], rep["total"], "total")
                self.assertEqual([r["key"] for r in rep["rows"]], [r["key"] for r in cli["rows"]])
                for c, r in zip(cli["rows"], rep["rows"]):
                    self.assert_same(c, r, c["key"])

    @unittest.skipUnless(NODE, "Node.js not installed: browser code not checked")
    def test_a42_browser_model_matches_cli(self):
        data = htmlreport.extract_data(self.write_report()[0])
        filters = []
        for _, f in FILTERS:
            g = self.report_filter(data, f)
            filters.append({k: sorted(v) if isinstance(v, set) else v for k, v in g.items()})
        job = self.tmp / "job.json"
        job.write_text(json.dumps({"data": data, "filters": filters}), encoding="utf-8")
        script = ("const TM=require(process.argv[1]);const fs=require('fs');"
                  "const job=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));const m=TM.prepare(job.data);"
                  "const out=job.filters.map(f=>{const g=Object.assign({},f);"
                  "for(const k of ['projects','sessions','models'])if(g[k])g[k]=new Set(g[k]);"
                  "return TM.summary(m,g,'day');});process.stdout.write(JSON.stringify(out));")
        res = subprocess.run([NODE, "-e", script, str(ASSETS / "model.js"), str(job)], capture_output=True, text=True,
                             timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        results = json.loads(res.stdout)
        for (options, _), rep in zip(FILTERS, results):
            with self.subTest(options=options):
                cli = self.cli_daily(options)
                self.assert_same(cli["total"], rep["total"], "total")
                self.assertEqual(sorted(rep["rows"]), [r["key"] for r in cli["rows"]])
                for c in cli["rows"]:
                    self.assert_same(c, rep["rows"][c["key"]], c["key"])

    @unittest.skipUnless(NODE, "Node.js not installed: charts not checked")
    def test_charts_render_svg(self):
        script = ("const C=require(process.argv[1]);const o=[];"
                  "o.push(C.stackedBars({width:500,labels:['a','b','c'],series:[{name:'x',color:'var(--s1)',values:[1,2,0]},"
                  "{name:'y',color:'var(--s2)',values:[3,0,1]}],fmt:String}));"
                  "o.push(C.stackedBars({width:500,labels:[],series:[],fmt:String}));"
                  "o.push(C.lineChart({width:500,labels:['a','b'],series:[{name:'x',color:'red',values:[0,5]}],fmt:String}));"
                  "o.push(C.heatmap({width:500,rows:['Mo'],cols:['0','1'],values:[[0,3]],fmt:String}));"
                  "o.push(C.ring({size:100,parts:[{name:'a<b',color:'red',value:2},{name:'b',color:'blue',value:1}],fmt:String}));"
                  "o.push(C.ring({size:100,parts:[{name:'a',color:'red',value:2}],fmt:String}));"
                  "o.push(C.sparkline({values:[1,4,2]}));o.push(C.sparkline({values:[]}));"
                  "process.stdout.write(JSON.stringify(o));")
        res = subprocess.run([NODE, "-e", script, str(ASSETS / "charts.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        for svg in json.loads(res.stdout):
            self.assertTrue(svg.startswith("<svg") and svg.endswith("</svg>"), svg[:80])
            self.assertNotIn("NaN", svg)
            self.assertNotIn("undefined", svg)
            self.assertNotIn("a<b", svg)  # escaped

    # A4.4 / A4.3 in a real browser (skipped without Edge/Chrome) -------------------------------------
    def test_browser_override(self):
        fake = self.tmp / "my-browser.exe"
        fake.write_text("x", encoding="utf-8")
        with mock.patch.dict(os.environ, {paths.ENV_BROWSER: str(fake)}):
            self.assertEqual(headless.find_browser(), fake)

    @unittest.skipUnless(headless.find_browser(), "no Edge/Chrome installed")
    def test_selftest_in_headless_browser(self):
        html, _, _ = self.write_report()
        report = self.tmp / "out" / "report.html"
        work = self.tmp / "browser"
        work.mkdir()
        for width in (1280, 390):
            with self.subTest(width=width):
                r = headless.selftest(headless.find_browser(), report, work, width, 900, "dark")
                self.assertTrue(r.get("ok"), r)
                self.assertEqual(r["viewport"], width if width < headless.MIN_WINDOW else r["viewport"])
                self.assertFalse(r["horizontal_scroll"])
                self.assertEqual(r["divider_visible"], width >= 900)
                self.assertLess(r["max_filter_ms"], 300)  # R-NF-2 (tiny data here; real data: report_check.py)
                # share dialog (P5.4/P5.5): both pictures drawn at full size, the dialog fits the window
                self.assertEqual((r["share_card"], r["share_review"]), ("2400x1260", "2160x2700"))
                self.assertTrue(r["share_fits"])

    # texts -----------------------------------------------------------------------------------------
    def test_every_text_of_the_page_exists_in_every_language(self):
        js = (ASSETS / "report.js").read_text(encoding="utf-8")
        used = set(re.findall(r"""['"](report\.[a-z0-9_.]+[a-z0-9_])['"]""", js))
        prefixes = set(re.findall(r"""['"](report\.[a-z_.]+\.)['"]""", js))
        texts = htmlreport.page_texts()
        for lang, keys in texts.items():
            with self.subTest(lang=lang):
                self.assertEqual(used - set(keys), set())
                for p in prefixes:
                    self.assertTrue(any(k.startswith(p) for k in keys), p)
                self.assertIn("_language_name", keys)


if __name__ == "__main__":
    unittest.main()
