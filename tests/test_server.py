"""`tokenometer start`: local server and settings page (Pflichtenheft P4.6, R-DS-4, R-DS-1).

R-DS-4: the server listens on 127.0.0.1 only and answers only with the random key in the URL; requests
without it, with a wrong key or with a foreign Host header are refused. The settings page stores through
config.validated_set: a wrong value comes back as a translated message and nothing is saved.
"""

import contextlib
import http.client
import io
import inspect
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.fixture_builder import SECRET, build
from tokenometer import paths
from tokenometer.cli import StartPages, build_parser, main
from tokenometer.i18n import Translator
from tokenometer.output import htmlreport, server, settings


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        build(self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.config_file = self.home / "config.json"
        self.config_file.write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC", "language": "de"}),
                                    encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()
        paths.set_data_home(str(self.home))
        args = build_parser(Translator("de")).parse_args(["start", "--home", str(self.home), "--no-browser"])
        self.httpd = server.LocalServer(StartPages(args), 0)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_port
        self.key = self.httpd.key

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            hdrs = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
            data = json.dumps(body).encode("utf-8") if isinstance(body, (dict, list)) else body
            if data is not None and "Content-Type" not in hdrs:
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=data, headers=hdrs)
            res = conn.getresponse()
            return res.status, dict(res.getheaders()), res.read()
        finally:
            conn.close()

    def post_settings(self, values=None, projects=None, headers=None, lang="de"):
        code, _, body = self.request("POST", f"/{self.key}/api/settings",
                                     {"values": values or {}, "projects": projects or [], "lang": lang}, headers)
        return code, json.loads(body) if body.startswith(b"{") else body

    def stored(self):
        return json.loads(self.config_file.read_text(encoding="utf-8"))

    # R-DS-4 ------------------------------------------------------------------------------------
    def test_binds_to_loopback_only(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")
        self.assertNotIn("host", inspect.signature(server.LocalServer).parameters)  # no way to pick 0.0.0.0
        self.assertEqual(server.HOST, "127.0.0.1")
        # another address of this PC must not reach the server
        try:
            others = {a for a in socket.gethostbyname_ex(socket.gethostname())[2] if not a.startswith("127.")}
        except OSError:
            others = set()
        for addr in others:
            with self.assertRaises(OSError, msg=addr):
                socket.create_connection((addr, self.port), timeout=1).close()

    def test_key_is_random_and_long(self):
        other = server.LocalServer(StartPages(None), 0)
        try:
            self.assertNotEqual(other.key, self.key)
            self.assertGreaterEqual(len(self.key), 32)
            self.assertTrue(other.url.startswith("http://127.0.0.1:"))
        finally:
            other.server_close()

    def test_without_or_with_wrong_key_refused(self):
        wrong = ("A" if self.key[0] != "A" else "B") + self.key[1:]
        for path in ("/", "/settings", "/api/settings", f"/{wrong}/", f"/{self.key[:-1]}/", f"/{self.key}x/",
                     "/favicon.ico", f"/x/{self.key}/"):
            code, _, body = self.request("GET", path)
            self.assertEqual(code, 403, path)
            self.assertNotIn(b"tokenometer-data", body)
        code, _, _ = self.request("POST", f"/{wrong}/api/settings", {"values": {"currency": "EUR"}})
        self.assertEqual(code, 403)
        self.assertEqual(self.stored().get("currency"), None)

    def test_refused_post_still_delivers_the_answer(self):
        # A refusal used to answer without reading the request body; closing a socket with unread
        # data makes Windows send a reset, and the client lost the 403 (flaky test, sessions 10/11).
        wrong = ("A" if self.key[0] != "A" else "B") + self.key[1:]
        body = {"values": {"currency": "EUR"}, "pad": "x" * 300_000}
        cases = [(f"/{wrong}/api/settings", None, 403),                                  # wrong key
                 (f"/{self.key}/api/other", None, 404),                                  # unknown path
                 (f"/{self.key}/api/settings", {"Origin": "http://evil.example"}, 403),  # foreign origin
                 (f"/{self.key}/api/settings", {"Content-Type": "text/plain"}, 415)]     # no JSON
        for _ in range(3):
            for path, headers, expected in cases:
                code, _, _ = self.request("POST", path, body, headers)
                self.assertEqual(code, expected, path)
        code, _, _ = self.request("PUT", f"/{self.key}/api/settings", body)
        self.assertEqual(code, 405)
        self.assertEqual(self.stored().get("currency"), None)

    def test_settings_refuse_infinite_numbers_and_survive_wrong_types(self):
        for text in ("1e400", "inf", "nan"):
            code, answer = self.post_settings({"usd_rate": text})
            self.assertEqual(code, 400, text)
            self.assertIn("usd_rate", answer["errors"])
        for payload in ({"values": "language"}, {"values": {}, "projects": [{"key": ["x"]}]},
                        {"values": {}, "projects": 5}):
            code, _, body = self.request("POST", f"/{self.key}/api/settings", payload)
            self.assertIn(code, (200, 400), (payload, body))  # no 500 with a Python error text
            self.assertNotIn(b"TypeError", body)
        self.assertIn(self.stored().get("usd_rate"), (None, 1.0))  # an empty valid post may save the defaults
        self.assertNotIn("Infinity", self.config_file.read_text(encoding="utf-8"))

    def test_silent_clients_do_not_block_the_server(self):
        # session 11: single-threaded, one idle socket (browsers pre-open spare ones) stalled every request
        # for the full timeout (measured 15.0 s); a body announced but never sent did the same
        idle = socket.create_connection(("127.0.0.1", self.port), timeout=5)  # sends nothing at all
        stuck = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            stuck.sendall(f"POST /{self.key}/api/settings HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n"
                          "Content-Type: application/json\r\nContent-Length: 100\r\n\r\n".encode("ascii"))
            started = time.monotonic()
            code, _, _ = self.request("GET", f"/{self.key}/settings")
            self.assertEqual(code, 200)
            self.assertLess(time.monotonic() - started, 5)  # the handler timeout is 15 s
        finally:
            idle.close()
            stuck.close()

    def test_parallel_saves_are_serialised(self):
        results = []

        def save(rate):
            results.append(self.post_settings({"usd_rate": str(rate)})[0])

        threads = [threading.Thread(target=save, args=(0.8 + i / 100,)) for i in range(6)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(60)
        self.assertEqual(results, [200] * 6)
        self.assertIn(self.stored()["usd_rate"], [0.8 + i / 100 for i in range(6)])

    def test_foreign_host_or_origin_refused(self):
        code, _, _ = self.request("GET", f"/{self.key}/", host=f"evil.example:{self.port}")
        self.assertEqual(code, 403)  # DNS rebinding
        code, _ = self.post_settings({"currency": "EUR"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(code, 403)
        code, _, _ = self.request("POST", f"/{self.key}/api/settings", b"currency=EUR",
                                  {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(code, 415)  # a plain HTML form from elsewhere cannot post
        self.assertNotIn("currency", self.stored())

    def test_report_and_settings_with_key(self):
        code, _, _ = self.request("GET", f"/{self.key}")
        self.assertEqual(code, 301)
        code, headers, body = self.request("GET", f"/{self.key}/")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        html = body.decode("utf-8")
        data = htmlreport.extract_data(html)
        self.assertEqual(data["meta"]["server"], {"settings": "settings"})
        self.assertGreater(data["meta"]["records"], 0)
        self.assertNotIn(SECRET, html)  # R-DS-1
        code, _, body = self.request("GET", f"/{self.key}/settings")
        self.assertEqual(code, 200)
        page = body.decode("utf-8")
        self.assertNotIn(SECRET, page)
        self.assertNotIn("http://", page.replace("http://www.w3.org/2000/svg", ""))  # nothing from the network
        state = htmlreport.extract_data(page)
        self.assertEqual({p["name"] for p in state["projects"]}, {"alpha", "beta"})
        self.assertEqual(state["values"]["idle_user_minutes"], "5")
        code, _, _ = self.request("GET", f"/{self.key}/nothing")
        self.assertEqual(code, 404)

    # saving --------------------------------------------------------------------------------------
    def test_wrong_value_is_refused_translated_and_nothing_saved(self):
        before = self.config_file.read_bytes()
        code, res = self.post_settings({"usd_rate": "abc", "currency": "EUR", "subscription.since": "5.10.2026"})
        self.assertEqual(code, 400)
        self.assertFalse(res["ok"])
        de = Translator("de")
        self.assertEqual(res["errors"]["usd_rate"], de.t("config.reason.positive_number"))
        self.assertEqual(res["errors"]["subscription.since"], de.t("config.reason.date"))
        self.assertNotIn("currency", res["errors"])
        self.assertIn("(2)", res["message"])
        self.assertEqual(self.config_file.read_bytes(), before)  # currency was fine, but nothing is saved
        code, res = self.post_settings({"currency": "EURO"}, lang="en")
        self.assertEqual(res["errors"]["currency"], Translator("en").t("config.reason.currency"))

    def test_valid_values_are_saved(self):
        code, res = self.post_settings({
            "language": "en", "currency": "eur", "usd_rate": "0,86", "hourly_rate": "",
            "subscription.plan": "Max 20x", "subscription.monthly_price": "350", "subscription.currency": "EUR",
            "subscription.since": "2026-10-05", "plan_limits.monthly_usd": "1500", "idle_user_minutes": "7",
            "idle_work_minutes": "20"})
        self.assertEqual(code, 200, res)
        self.assertTrue(res["ok"])
        cfg = self.stored()
        self.assertEqual(cfg["currency"], "EUR")
        self.assertEqual(cfg["usd_rate"], 0.86)
        self.assertEqual(cfg["language"], "en")
        self.assertIsNone(cfg["hourly_rate"])
        self.assertEqual(cfg["subscription"], {"plan": "Max 20x", "monthly_price": 350, "currency": "EUR",
                                               "since": "2026-10-05"})
        self.assertEqual(cfg["plan_limits"], {"monthly_usd": 1500})
        self.assertEqual((cfg["idle_user_minutes"], cfg["idle_work_minutes"]), (7, 20))
        self.assertFalse(cfg["prices"]["auto_update"])  # untouched keys keep their values
        self.assertEqual(res["state"]["values"]["usd_rate"], "0.86")
        # the report is built fresh on every request: it now uses the saved currency
        _, _, body = self.request("GET", f"/{self.key}/")
        meta = htmlreport.extract_data(body.decode("utf-8"))["meta"]
        self.assertEqual((meta["currency"], meta["usd_rate"], meta["lang"]), ("EUR", 0.86, "en"))
        # emptying the plan limit removes it again
        code, _ = self.post_settings({"plan_limits.monthly_usd": ""})
        self.assertEqual(self.stored()["plan_limits"], {})

    def test_labels_and_hidden_projects(self):
        cfg = self.stored()
        cfg["project_labels"] = {"ALPHA": "old", "elsewhere": "keep"}  # folder name, other case
        cfg["hidden_projects"] = ["D:\\proj\\beta", "gone-project"]
        self.config_file.write_text(json.dumps(cfg), encoding="utf-8")
        state = htmlreport.extract_data(self.request("GET", f"/{self.key}/settings")[2].decode("utf-8"))
        by_name = {p["name"]: p for p in state["projects"]}
        self.assertEqual(by_name["alpha"]["label"], "old")
        self.assertTrue(by_name["beta"]["hidden"])
        code, res = self.post_settings(projects=[
            {"key": by_name["alpha"]["key"], "label": " Kunde A ", "hidden": True},
            {"key": by_name["beta"]["key"], "label": "", "hidden": False},
            {"key": "not-a-project", "label": "x", "hidden": True}])
        self.assertEqual(code, 200, res)
        cfg = self.stored()
        self.assertEqual(cfg["project_labels"], {"elsewhere": "keep", by_name["alpha"]["key"]: "Kunde A"})
        self.assertEqual(cfg["hidden_projects"], ["gone-project", by_name["alpha"]["key"]])
        # the CLI sees the same: alpha is hidden now, beta is back
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["projects", "--json", "--home", str(self.home)]), 0)
        rows = json.loads(out.getvalue())["data"]["rows"]
        self.assertEqual([r["label"] for r in rows], ["beta"])

    def test_start_command_prints_url_and_stops(self):
        def fake_serve(pages, port=0, on_ready=None):
            httpd = server.LocalServer(pages, port)
            try:
                on_ready(httpd)
            finally:
                httpd.server_close()
        out = io.StringIO()
        with mock.patch.object(server, "serve", fake_serve), mock.patch("webbrowser.open") as opened, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = main(["start", "--home", str(self.home)])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("http://127.0.0.1:", text)
        self.assertEqual(opened.call_count, 1)
        self.assertTrue(opened.call_args[0][0].startswith("http://127.0.0.1:"))


class SettingsFormTest(unittest.TestCase):
    def test_numbers_accept_comma_and_point(self):
        self.assertEqual(settings._number("0,86"), 0.86)
        self.assertEqual(settings._number("1.5"), 1.5)
        self.assertEqual(settings._number(" 350 "), 350)
        self.assertIsNone(settings._number(""))
        self.assertEqual(settings._number("1.234,5"), "1.234,5")  # ambiguous: left to the check (error)

    def test_every_settings_text_exists_in_every_language(self):
        texts = settings.page_texts()
        keys = set()
        for name, fields in settings.SECTIONS:
            keys.add(f"settings.section.{name}")
            keys |= {f"settings.f.{k}" for k, _ in fields}
        for lang, table in texts.items():
            self.assertEqual(sorted(keys - set(table)), [], lang)
        self.assertEqual(set(texts["de"]), set(texts["en"]))


if __name__ == "__main__":
    unittest.main()
