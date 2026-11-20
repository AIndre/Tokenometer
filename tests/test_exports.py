"""Exports (Pflichtenheft §9, P5.1-P5.3, A5.1-A5.3, E-10, E-11).

The numbers in every format come from the same tables and equal the CLI (`daily --json`). The anonymous
mode leaves no project name in CSV, XLSX, JSON, Markdown and in the page that is printed to PDF (A5.3,
checked by text search). XLSX is our own writer (E-10): every part must be well-formed XML, and openpyxl
(development dependency) must read the values back.
"""

import contextlib
import csv
import io
import html
import json
import os
import re
import shutil
import tempfile
import threading
import unittest
import zipfile
from datetime import date, datetime
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

from tests.fixture_builder import SECRET, build
from tokenometer import paths
from tokenometer.cli import StartPages, build_parser, main
from tokenometer.i18n import Translator
from tokenometer.output import exports, headless, server, xlsx

try:
    import openpyxl
except ImportError:  # development dependency only
    openpyxl = None

NAMES = ("alpha", "beta", ":/proj", r":\proj", "kunde x")  # project names, folders, Etikett of the fixture


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        build(self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        cfg = {"prices": {"auto_update": False}, "timezone": "UTC", "language": "de",
               "project_labels": {"alpha": "Kunde X"}}
        (self.home / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()
        self.out = self.tmp / "out"

    def tearDown(self):
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--home", str(self.home)])
        return code, out.getvalue(), err.getvalue()

    def export(self, fmt, name, *extra):
        target = self.out / name
        code, out, err = self.run_cli("export", "--format", fmt, "--out", str(target), *extra)
        self.assertEqual(code, 0, err + out)
        return target

    def cli_daily(self, *extra):
        code, out, _ = self.run_cli("daily", "--json", *extra)
        self.assertEqual(code, 0)
        return json.loads(out)["data"]

    # CSV (E-11) -------------------------------------------------------------------------------
    def test_csv_german_and_english_dialect(self):
        raw = self.export("csv", "days.csv", "--table", "days").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # BOM: Excel recognises UTF-8
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter=";"))
        de = Translator("de")
        self.assertEqual(rows[0][0], de.t("col.day"))
        self.assertEqual(rows[0][8], de.t("export.col.cost", currency="USD"))
        daily = self.cli_daily()
        self.assertEqual([r[0] for r in rows[1:]], [r["key"] for r in daily["rows"]])
        self.assertEqual([int(r[1]) for r in rows[1:]], [r["records"] for r in daily["rows"]])
        self.assertEqual([int(r[6]) for r in rows[1:]], [r["total_tokens"] for r in daily["rows"]])
        self.assertEqual(rows[0][7], de.t("export.col.estimated_tokens"))  # S7: chat estimates (A6.2)
        self.assertTrue(all(r[7] == "0" for r in rows[1:]))  # code only: nothing estimated
        self.assertTrue(all("," in r[9] and "." not in r[9] for r in rows[1:]))  # decimal comma for hours
        en = self.export("csv", "days-en.csv", "--table", "days", "--csv-style", "en").read_bytes().decode("utf-8-sig")
        rows_en = list(csv.reader(io.StringIO(en)))
        self.assertEqual(len(rows_en[0]), len(rows[0]))
        self.assertTrue(all("." in r[9] for r in rows_en[1:]))

    def test_csv_cells_cannot_start_a_formula(self):
        # session 11: project names are folder names; "=HYPERLINK(...)" reached Excel as a formula
        table = exports.Table("projects", "P", [exports.Column("name", "text", "Name"),
                                                exports.Column("n", "int", "N"),
                                                exports.Column("cost", "money", "Cost")],
                              [["=HYPERLINK(\"http://x\",\"klick\")", -3, -1.5], ["+cmd|' /C calc'!A0", 1, 0],
                               ["@scope", 2, 0], ["-entwurf", 3, 0], ["normal", 4, 0]])
        rows = list(csv.reader(io.StringIO(exports.to_csv(table, "de").decode("utf-8-sig")), delimiter=";"))
        names = [r[0] for r in rows[1:]]
        self.assertTrue(all(not n.startswith(("=", "+", "-", "@")) for n in names), names)
        self.assertEqual(names[-1], "normal")
        self.assertEqual(names[0], "'=HYPERLINK(\"http://x\",\"klick\")")
        self.assertEqual((rows[1][1], rows[1][2]), ("-3", "-1,50"))  # numbers stay numbers

    def test_out_is_a_folder_gives_a_message_not_a_traceback(self):
        code, _, err = self.run_cli("export", "--format", "json", "--out", str(self.tmp))
        self.assertEqual(code, 1, err)
        self.assertIn(str(self.tmp), err)
        self.assertNotIn("Traceback", err)

    def test_csv_zip_has_every_table(self):
        z = zipfile.ZipFile(self.export("csv", "all.zip"))
        self.assertEqual(sorted(z.namelist()), sorted(f"tokenometer_{t}.csv" for t in exports.TABLES))
        code, _, err = self.run_cli("export", "--format", "csv", "--out", str(self.out / "x.csv"))
        self.assertEqual(code, 2)  # a ZIP must not be written under a .csv name
        self.assertFalse((self.out / "x.csv").exists())

    # JSON / Markdown --------------------------------------------------------------------------
    def test_json_and_markdown(self):
        data = json.loads(self.export("json", "a.json").read_text(encoding="ascii"))
        self.assertEqual((data["tool"], data["schema"], data["command"]), ("tokenometer", 1, "export"))
        self.assertEqual(set(data["data"]), set(exports.TABLES))
        daily = self.cli_daily()
        self.assertEqual(sum(r["records"] for r in data["data"]["days"]["rows"]), daily["total"]["records"])
        total = data["data"]["overview"]["rows"][-1]
        self.assertEqual(total["total_tokens"], daily["total"]["total_tokens"])
        self.assertAlmostEqual(total["cost"], daily["total"]["cost_usd"], places=4)
        projects = {r["project"]: r for r in data["data"]["projects"]["rows"]}
        self.assertEqual(projects["alpha"]["label"], "Kunde X")
        md = self.export("md", "a.md").read_text(encoding="utf-8")
        self.assertIn("# " + Translator("de").t("export.md.title"), md)
        for name in exports.TABLES[:-1]:
            self.assertIn("## " + Translator("de").t(f"export.table.{name}"), md)
        code, out, _ = self.run_cli("export", "--format", "md", "--out", "-", "--table", "models", "--lang", "en")
        self.assertEqual(code, 0)
        self.assertIn("## Models", out)

    def test_filters_apply_like_the_cli(self):
        data = json.loads(self.export("json", "f.json", "--project", "beta", "--since", "2026-11-04").read_text())
        daily = self.cli_daily("--project", "beta", "--since", "2026-11-04")
        self.assertEqual([r["day"] for r in data["data"]["days"]["rows"]], [r["key"] for r in daily["rows"]])
        self.assertEqual([r["project"] for r in data["data"]["projects"]["rows"]], ["beta"])
        notes = {r["item"]: r["value"] for r in data["data"]["notes"]["rows"]}
        self.assertIn("beta", notes[Translator("de").t("export.note.filters")])

    # XLSX (E-10, A5.1) -------------------------------------------------------------------------
    def test_xlsx_is_well_formed(self):
        path = self.export("xlsx", "a.xlsx")
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            names = z.namelist()
            for part in ("[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/_rels/workbook.xml.rels",
                         "xl/styles.xml", "docProps/core.xml", "docProps/app.xml"):
                self.assertIn(part, names)
            for name in names:
                ElementTree.fromstring(z.read(name))  # raises on broken XML
            sheets = [n for n in names if n.startswith("xl/worksheets/")]
            self.assertEqual(len(sheets), len(exports.TABLES))

    @unittest.skipIf(openpyxl is None, "openpyxl not installed (development dependency)")
    def test_xlsx_reads_back_with_openpyxl(self):
        wb = openpyxl.load_workbook(self.export("xlsx", "a.xlsx"))
        de = Translator("de")
        self.assertEqual(wb.sheetnames, [de.t(f"export.table.{t}") for t in exports.TABLES])
        days = wb[de.t("export.table.days")]
        self.assertEqual(days["A1"].value, de.t("col.day"))
        self.assertTrue(days["A1"].font.b)
        self.assertEqual(days.freeze_panes, "A2")
        daily = self.cli_daily()
        values = list(days.iter_rows(min_row=2, values_only=True))
        self.assertEqual([v[0].date() for v in values], [date.fromisoformat(r["key"]) for r in daily["rows"]])
        self.assertEqual([v[1] for v in values], [r["records"] for r in daily["rows"]])
        self.assertEqual(sum(v[6] for v in values), daily["total"]["total_tokens"])
        self.assertAlmostEqual(sum(v[8] for v in values), daily["total"]["cost_usd"], places=3)
        self.assertEqual(days.cell(2, 9).number_format, "#,##0.00")
        sessions = wb[de.t("export.table.sessions")]
        self.assertIsInstance(sessions.cell(2, 12).value, datetime)

    def test_xlsx_writer_details(self):
        self.assertEqual([xlsx.column_letter(i) for i in (0, 25, 26, 701, 702)], ["A", "Z", "AA", "ZZ", "AAA"])
        self.assertEqual(xlsx.excel_serial(date(2026, 11, 5)), 46331.0)
        self.assertEqual(xlsx.excel_serial(datetime(1900, 3, 1, 12)), 61.5)
        self.assertEqual(xlsx.sheet_names(["a/b", "A/B", "x" * 40, ""]), ["a_b", "A_B (2)", "x" * 31, "Sheet4"])
        data = xlsx.write([xlsx.Sheet("T", ["a", "b"], ["text", "float"], [[" x\x01<&>", float("nan")], ["", 1.5]])])
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
        ElementTree.fromstring(sheet)
        self.assertIn('xml:space="preserve"> x&lt;&amp;&gt;</t>', sheet)
        self.assertNotIn("nan", sheet)

    # anonymous mode (§9, A5.3) -----------------------------------------------------------------
    def test_anonymous_leaves_no_project_name(self):
        texts = {
            "json": self.export("json", "a.json", "--anonymous", "--project", "alpha").read_text(),
            "md": self.export("md", "a.md", "--anonymous").read_text(encoding="utf-8"),
        }
        with zipfile.ZipFile(self.export("csv", "a.zip", "--anonymous")) as z:
            texts["csv"] = "\n".join(z.read(n).decode("utf-8-sig") for n in z.namelist())
        with zipfile.ZipFile(self.export("xlsx", "a.xlsx", "--anonymous")) as z:
            texts["xlsx"] = "\n".join(z.read(n).decode("utf-8") for n in z.namelist())
        de = Translator("de")
        for fmt, text in texts.items():
            low = text.lower()
            for name in NAMES:
                self.assertTrue(name not in low, f"{fmt}: {name}")
            self.assertNotIn(SECRET, text, fmt)  # R-DS-1
        self.assertIn(de.t("report.anon.project", x="A"), texts["md"])
        self.assertIn(de.t("report.anon.label", x="A"), texts["md"])
        self.assertIn(de.t("report.anon.session", n=1), texts["csv"])
        # without --anonymous the names are there (the test above would otherwise prove nothing)
        self.assertIn("alpha", self.export("md", "b.md").read_text(encoding="utf-8"))

    @unittest.skipIf(headless.find_browser() is None, "no Edge/Chrome")
    def test_pdf_and_anonymous_print_page(self):
        pdf = self.export("pdf", "a.pdf", "--anonymous")
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
        self.assertGreater(len(re.findall(rb"/Type\s*/Page[^s]", pdf.read_bytes())), 0)
        # what the PDF shows is the rendered page; with anon=1 it names no project
        code, _, err = self.run_cli("report", "--out", str(self.out / "r.html"))
        self.assertEqual(code, 0, err)
        work = self.tmp / "browser"
        work.mkdir()
        dom = headless.dump_dom(headless.find_browser(), self.out / "r.html", work, anon="1")
        # visible text only (option values are attributes and never printed; the filter column is not printed)
        body = re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)\b.*?</\1>", "", dom, flags=re.S)).lower()
        self.assertTrue("projekt a" in body, "anonymous names shown")
        for name in NAMES:
            self.assertTrue(name not in body, name)

    @unittest.skipIf(headless.find_browser() is None, "no Edge/Chrome")
    def test_anonymous_letters_in_report_equal_the_exports(self):
        # session 11: the report lettered by raw index, the exports by cost - "Projekt A" meant two projects
        def table(*extra):
            code, out, err = self.run_cli("export", "--format", "json", "--table", "projects", "--out", "-", *extra)
            self.assertEqual(code, 0, err)
            return [r["project"] for r in json.loads(out)["data"]["projects"]["rows"]]

        named, anon = table(), table("--anonymous")
        expected = {n: a for n, a in zip(named, anon) if a.startswith("Projekt")}
        self.assertIn("Projekt A", expected.values())
        code, out, err = self.run_cli("report", "--json")
        self.assertEqual(code, 0, err)
        projects = json.loads(out)["data"]["dims"]["projects"]
        self.assertEqual(self.run_cli("report", "--out", str(self.out / "r.html"))[0], 0)
        work = self.tmp / "browser"
        work.mkdir()
        dom = headless.dump_dom(headless.find_browser(), self.out / "r.html", work, anon="1")
        rows = re.findall(r'data-set="proj=p:(\d+)"[^>]*>\s*<td[^>]*>([^<]+)', dom)
        self.assertTrue(rows, "project rows found")
        got = {projects[int(i)][1]: html.unescape(name).strip() for i, name in rows}
        self.assertEqual(got, {n: expected[n] for n in got})
        # one project in view (the one listed last): the export calls it "Projekt A", so must the report -
        # a later letter would also reveal how many projects exist
        last = max((i for i, p in enumerate(projects) if p[0] != "-" and p[1] in expected), key=int)
        self.assertEqual(table("--anonymous", "--project", projects[last][1])[0], "Projekt A")
        dom = headless.dump_dom(headless.find_browser(), self.out / "r.html", work, anon="1", proj=f"p:{last}")
        rows = re.findall(r'data-set="proj=p:(\d+)"[^>]*>\s*<td[^>]*>([^<]+)', dom)
        self.assertEqual([(int(i), html.unescape(n).strip()) for i, n in rows], [(last, "Projekt A")])

    # server downloads ---------------------------------------------------------------------------
    def test_server_download_with_filters_and_anonymous(self):
        paths.set_data_home(str(self.home))
        args = build_parser(Translator("de")).parse_args(["start", "--home", str(self.home), "--no-browser"])
        httpd = server.LocalServer(StartPages(args), 0)
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            import http.client

            def get(path):
                conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=30)
                conn.request("GET", path, headers={"Host": f"127.0.0.1:{httpd.server_port}"})
                res = conn.getresponse()
                return res.status, dict(res.getheaders()), res.read()

            with contextlib.redirect_stderr(io.StringIO()):
                code, headers, body = get(f"/{httpd.key}/export/json?label=Kunde%20X")
                self.assertEqual(code, 200)
                self.assertIn("attachment", headers["Content-Disposition"])
                data = json.loads(body)
                self.assertEqual([r["project"] for r in data["data"]["projects"]["rows"]], ["alpha"])
                code, _, body = get(f"/{httpd.key}/export/csv?anon=1")
                with zipfile.ZipFile(io.BytesIO(body)) as z:
                    text = "\n".join(z.read(n).decode("utf-8-sig") for n in z.namelist()).lower()
                for name in NAMES:
                    self.assertTrue(name not in text, name)
                code, _, body = get(f"/{httpd.key}/export/xlsx")
                self.assertTrue(body.startswith(b"PK"))
                self.assertEqual(get("/export/xlsx")[0], 403)
                self.assertEqual(get(f"/{httpd.key}/export/exe")[0], 404)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(5)

    def test_wrong_combinations_are_usage_errors(self):
        for args in (["--format", "xlsx", "--table", "days"], ["--format", "xlsx", "--out", "-"],
                     ["--format", "csv", "--out", "-"]):
            code, _, err = self.run_cli("export", *args)
            self.assertEqual(code, 2, args)
            self.assertTrue(err.strip())

    def test_pdf_and_png_refuse_stdout(self):
        # S11 gap: "--out -" wrote the file silently into the export folder. Refused before any browser is
        # looked for, so this also holds on machines without Edge/Chrome.
        paths.set_data_home(self.home)
        export_dir = paths.export_dir()
        self.assertTrue(str(export_dir).startswith(str(self.home)))
        before = set(export_dir.iterdir()) if export_dir.exists() else set()
        for fmt in ("pdf", "png"):
            code, out, err = self.run_cli("export", "--format", fmt, "--out", "-", "--lang", "en")
            self.assertEqual(code, 2, fmt)
            self.assertIn("--out", err)
            self.assertEqual(out, "")
        self.assertEqual(set(export_dir.iterdir()) if export_dir.exists() else set(), before)


if __name__ == "__main__":
    unittest.main()
