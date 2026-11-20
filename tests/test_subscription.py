"""Subscription figures, config checks, labels and hidden projects (Pflichtenheft §6.7, P3.2, P3.3, A3.3)."""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from unittest import mock

from tests.fixture_builder import EXPECTED, SECRET, build
from tokenometer import cli, paths
from tokenometer.analysis.subscription import month_metrics, price_in_usd, traffic_light
from tokenometer.cli import main

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)  # 9.5 days into November


def _row(key, cost, tokens, presence_s):
    return {"key": key, "cost_usd": cost, "total_tokens": tokens, "presence_seconds": presence_s}


class MonthMetricsTest(unittest.TestCase):
    """A3.3: every number below is computed by hand in the comment next to it."""

    CONFIG = {
        "currency": "EUR", "usd_rate": 0.9,  # 1 USD = 0.90 EUR
        "subscription": {"plan": "Max", "monthly_price": 90, "currency": "EUR", "since": "2026-10-15"},
        "hourly_rate": 60, "plan_limits": {},
    }
    ROWS = [_row("2026-09", 50.0, 1_000_000, 3600), _row("2026-10", 250.0, 40_000_000, 36000),
            _row("2026-11", 30.0, 6_000_000, 7200)]

    def setUp(self):
        self.res = month_metrics(self.ROWS, self.CONFIG, NOW, timezone.utc)
        self.m = {m["month"]: m for m in self.res["months"]}

    def test_price_conversion(self):
        self.assertAlmostEqual(self.res["monthly_price_usd"], 100.0)  # 90 EUR / 0.9 = 100 USD

    def test_month_before_subscription(self):
        sep = self.m["2026-09"]
        self.assertFalse(sep["subscription_active"])  # since 2026-10-15
        self.assertIsNone(sep["leverage"])
        self.assertIsNone(sep["traffic_light"])
        self.assertAlmostEqual(sep["labor_value"], 60.0)  # 1 h x 60

    def test_full_month(self):
        oct_ = self.m["2026-10"]
        self.assertTrue(oct_["subscription_active"])  # month of `since` counts fully
        self.assertAlmostEqual(oct_["leverage"], 2.5)  # 250 / 100
        self.assertAlmostEqual(oct_["usd_per_mtok"], 2.5)  # 100 / 40
        self.assertIsNone(oct_["forecast_api_usd"])  # past month: no forecast
        self.assertEqual((oct_["reference"], oct_["traffic_light"]), ("subscription", "red"))  # 250 %
        self.assertAlmostEqual(oct_["labor_value"], 600.0)  # 10 h x 60

    def test_current_month_forecast(self):
        nov = self.m["2026-11"]
        self.assertTrue(nov["current"])
        self.assertAlmostEqual(nov["elapsed_days"], 9.5)
        self.assertEqual(nov["days_in_month"], 30)
        self.assertAlmostEqual(nov["forecast_api_usd"], 94.736842, places=6)  # 30 / 9.5 x 30
        self.assertEqual(nov["forecast_total_tokens"], 18_947_368)  # 6e6 / 9.5 x 30 = 18 947 368.4
        self.assertAlmostEqual(nov["leverage"], 0.3)  # 30 / 100
        self.assertAlmostEqual(nov["forecast_leverage"], 0.947368, places=6)
        self.assertAlmostEqual(nov["usd_per_mtok"], 16.666667, places=6)  # 100 / 6
        self.assertEqual(nov["traffic_light"], "green")  # 30 %

    def test_plan_limit_is_the_reference(self):
        cfg = dict(self.CONFIG, plan_limits={"monthly_usd": 200})
        m = {x["month"]: x for x in month_metrics(self.ROWS, cfg, NOW, timezone.utc)["months"]}
        self.assertEqual((m["2026-09"]["ratio"], m["2026-09"]["traffic_light"]), (0.25, "green"))  # 50 / 200
        self.assertEqual((m["2026-10"]["ratio"], m["2026-10"]["traffic_light"]), (1.25, "red"))  # 250 / 200

    def test_traffic_light_bounds(self):
        self.assertEqual([traffic_light(x) for x in (0.4999, 0.5, 1.0, 1.0001, None)],
                         ["green", "yellow", "yellow", "red", None])

    def test_not_convertible_and_unset(self):
        self.assertIsNone(price_in_usd({"monthly_price": 90, "currency": "GBP"}, "EUR", 0.9))
        self.assertEqual(price_in_usd({"monthly_price": 90, "currency": "USD"}, "EUR", 0.9), 90.0)
        res = month_metrics(self.ROWS, {"subscription": {"monthly_price": None}}, NOW, timezone.utc)
        self.assertTrue(all(m["leverage"] is None and m["traffic_light"] is None and m["labor_value"] is None
                            for m in res["months"]))


class CliSubscriptionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tokenometer-test-"))
        build(self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        (self.home / "config.json").write_text(json.dumps({"prices": {"auto_update": False}, "timezone": "UTC"}),
                                               encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp),
                                                "LOCALAPPDATA": str(self.tmp / "localappdata"),
                                                "APPDATA": str(self.tmp / "appdata")})
        self.env.start()
        self.now = mock.patch.object(cli, "_now", lambda: NOW)
        self.now.start()

    def tearDown(self):
        self.now.stop()
        self.env.stop()
        paths.set_data_home(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--home", str(self.home)])
        return code, out.getvalue(), err.getvalue()

    def set(self, key, value):
        code, out, err = self.run_cli("config", "set", key, value)
        self.assertEqual(code, 0, err)

    def test_config_set_checks_values(self):
        bad = [("currency", "euro"), ("usd_rate", "0"), ("subscription.monthly_price", "-1"),
               ("subscription.since", "gestern"), ("subscription.foo", "1"), ("hourly_rate", "abc"),
               ("subscription", "[1]"), ("hidden_projects", '"alpha"'), ("project_labels", '{"alpha": ""}'),
               ("week_start", "friday"), ("idle_user_minutes", "-5"), ("store_titles", "yes"),
               ("prices.max_age_hours", "0"), ("plan_limits", '{"monthly_usd": "viel"}')]
        before = (self.home / "config.json").read_text(encoding="utf-8")
        for key, value in bad:
            with self.subTest(key=key, value=value):
                code, _, err = self.run_cli("config", "set", key, value, "--lang", "de")
                self.assertEqual(code, 2, err)
                self.assertIn("Ungültiger Wert", err)
        self.assertEqual((self.home / "config.json").read_text(encoding="utf-8"), before)  # nothing stored
        self.set("currency", "eur")
        self.set("subscription.monthly_price", "90")
        self.set("subscription.currency", "EUR")
        self.set("hourly_rate", "null")
        stored = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["currency"], "EUR")
        self.assertEqual(stored["subscription"], {"plan": None, "monthly_price": 90, "currency": "EUR", "since": None})

    def test_monthly_has_subscription_figures(self):
        self.set("subscription", '{"plan": "Max", "monthly_price": 100, "currency": "USD", "since": null}')
        self.set("hourly_rate", "60")
        doc = json.loads(self.run_cli("monthly", "--json")[1])
        row = doc["data"]["rows"][0]
        sub = doc["data"]["subscription"]
        m = sub["months"][0]
        self.assertEqual((row["key"], m["month"]), ("2026-11", "2026-11"))
        self.assertAlmostEqual(m["leverage"], round(row["cost_usd"] / 100, 6))
        self.assertAlmostEqual(m["usd_per_mtok"], round(100 / (row["total_tokens"] / 1e6), 6))
        self.assertAlmostEqual(m["forecast_api_usd"], round(row["cost_usd"] / 9.5 * 30, 6))
        self.assertAlmostEqual(m["labor_value"], round(row["presence_seconds"] / 3600 * 60, 6), places=5)
        self.assertEqual(m["traffic_light"], "green")
        code, out, err = self.run_cli("monthly", "--lang", "de", "--no-ingest")
        self.assertEqual(code, 0, err)
        for word in ("Abo (Max)", "Hebel", "Prognose Monatsende", "Ampel", "grün", "Aufwand"):
            self.assertIn(word, out)
        code, out, _ = self.run_cli("monthly", "--lang", "en", "--no-ingest")
        self.assertIn("Leverage", out)
        self.assertNotIn(SECRET, out)

    def test_labels_and_hidden_projects(self):
        # §6.3 no. 6: an Etikett groups projects and can be filtered by
        self.set("project_labels.alpha", "Kunde X")
        self.set("project_labels.D:/proj/beta", "Kunde X")
        doc = json.loads(self.run_cli("projects", "--json")[1])
        self.assertEqual({r["label"]: r["project_label"] for r in doc["data"]["rows"]},
                         {"alpha": "Kunde X", "beta": "Kunde X"})
        doc = json.loads(self.run_cli("projects", "--by-label", "--json", "--no-ingest")[1])
        self.assertEqual([(r["key"], r["label"], r["records"]) for r in doc["data"]["rows"]],
                         [("label:Kunde X", "Kunde X", EXPECTED["records"])])
        self.assertEqual(doc["data"]["rows"][0]["sessions"], 3)
        doc = json.loads(self.run_cli("daily", "--project", "kunde x", "--json", "--no-ingest")[1])
        self.assertEqual(doc["data"]["total"]["records"], EXPECTED["records"])
        code, out, _ = self.run_cli("projects", "--lang", "de", "--no-ingest")
        self.assertIn("alpha [Kunde X]", out)
        self.set("project_labels.D:/proj/beta", "null")
        self.set("hidden_projects", '["beta"]')
        doc = json.loads(self.run_cli("daily", "--json", "--no-ingest")[1])
        self.assertEqual(doc["data"]["total"]["records"], EXPECTED["records"] - 2)  # D1, D2 are in beta
        self.assertEqual(doc["data"]["hidden_records"], 2)
        code, out, _ = self.run_cli("projects", "--lang", "de", "--no-ingest")
        self.assertNotIn("beta", out.split("\n\n")[0])
        self.assertIn("ausgeblendeten Projekten", out)
        doc = json.loads(self.run_cli("daily", "--json", "--no-ingest", "--show-hidden")[1])
        self.assertEqual(doc["data"]["total"]["records"], EXPECTED["records"])
        self.assertTrue(doc["filters"]["show_hidden"])
        # asked for by name, a hidden project is still shown
        doc = json.loads(self.run_cli("project", "beta", "--json", "--no-ingest")[1])
        self.assertEqual(doc["data"]["total"]["output"], EXPECTED["output_by_project"]["D:/proj/beta"])


class CentralEurope2027(tzinfo):
    """+1 h, +2 h from 28.03.2027 02:00 (01:00 UTC) to 31.10.2027 03:00 (01:00 UTC). No zoneinfo: Windows
    has no tz database without the tzdata package."""

    SUMMER = (datetime(2027, 3, 28, 1, 0), datetime(2027, 10, 31, 1, 0))  # UTC, naive

    def utcoffset(self, dt):
        naive = dt.replace(tzinfo=None)
        if datetime(2027, 3, 28, 2, 0) <= naive < datetime(2027, 10, 31, 3, 0 if dt.fold else 2):
            return timedelta(hours=2)
        return timedelta(hours=1)

    def dst(self, dt):
        return timedelta(0)

    def fromutc(self, dt):
        naive = dt.replace(tzinfo=None)
        summer = self.SUMMER[0] <= naive < self.SUMMER[1]
        return dt + timedelta(hours=2 if summer else 1)


class ForecastDstTest(unittest.TestCase):
    """S11 gap: elapsed days were wall-clock days, so March and October were off by one hour."""

    TZ = CentralEurope2027()
    CONFIG = {"subscription": {"monthly_price": 100, "currency": "USD"}, "plan_limits": {}}

    def metrics(self, key, now_utc, api):
        res = month_metrics([_row(key, api, 1_000_000, 0)], self.CONFIG, now_utc, self.TZ)
        return res["months"][0]

    def test_march_has_23_hours_less(self):
        # 31.03.2027 12:00 CEST = 10:00 UTC; month began 28.02. 23:00 UTC, ends 31.03. 22:00 UTC
        m = self.metrics("2027-03", datetime(2027, 3, 31, 10, 0, tzinfo=timezone.utc), 73.1)
        self.assertEqual(m["elapsed_days"], round(30 + 11 / 24, 6))  # wall clock said 30.5
        # 73.1 USD in 30 11/24 days = 2.4 USD a day; the month has 30 23/24 real days -> 74.3 (old: 74.297...)
        self.assertAlmostEqual(m["forecast_api_usd"], 74.3, places=6)
        self.assertAlmostEqual(m["forecast_leverage"], 0.743, places=6)

    def test_october_has_one_hour_more(self):
        # 31.10.2027 12:00 CET = 11:00 UTC; month began 30.09. 22:00 UTC, ends 31.10. 23:00 UTC
        m = self.metrics("2027-10", datetime(2027, 10, 31, 11, 0, tzinfo=timezone.utc), 61.3)
        self.assertEqual(m["elapsed_days"], round(30 + 13 / 24, 6))  # wall clock said 30.5
        # 61.3 / (30 13/24) = 2.007... a day; x 31 1/24 days = 61.3 x 745 / 733
        self.assertAlmostEqual(m["forecast_api_usd"], round(61.3 * 745 / 733, 6), places=6)

    def test_forecast_equals_the_value_at_the_end_of_the_month(self):
        m = self.metrics("2027-03", datetime(2027, 3, 31, 21, 59, 59, tzinfo=timezone.utc), 50.0)
        self.assertAlmostEqual(m["forecast_api_usd"], 50.0, places=3)


if __name__ == "__main__":
    unittest.main()
