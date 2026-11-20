"""Command line (Pflichtenheft §7, P2.1-P2.3).

Every user-facing text comes from locales/*.json. Commands that print numbers ingest first
unless --no-ingest is given (§3.3).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import webbrowser
from dataclasses import asdict
import shutil
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

from tokenometer import __version__, paths, tray
from tokenometer.analysis.aggregate import build_aggregate
from tokenometer.analysis.costcheck import COMPACTION_OUTPUT_TOKENS
from tokenometer.analysis.effort import EffortResolver, read_claude_settings
from tokenometer.analysis.plan import plan_usage_summary
from tokenometer.analysis.query import Analyzer, Filters, TimingSettings, estimated_parts
from tokenometer.analysis.subscription import month_metrics
from tokenometer.analysis.timing import parse_ts
from tokenometer.analysis.tz import LocalTimezone, resolve_timezone
from tokenometer.config import DEFAULTS, SUPPORTED_LANGUAGES, Config, ConfigValueError, validated_set
from tokenometer.doctor import run_checks
from tokenometer.i18n import Translator
from tokenometer.models import EFFORT_LEVELS
from tokenometer.output import exports, headless, htmlreport, jsonout, server, settings, tables
from tokenometer.pricing.prices import PriceTable, load_prices
from tokenometer.sources import build_sources, chat_export
from tokenometer.sources.code_sessions import read_session_efforts
from tokenometer.store import backup
from tokenometer.store.db import Store
from tokenometer.store.ingest import ingest

NUMBER_COMMANDS = ("ingest", "daily", "weekly", "monthly", "projects", "project", "sessions", "models",
                   "prices", "doctor", "report", "start", "export")


class UsageError(Exception):
    """Wrong input by the user: message is already translated, exit code 2."""


# -- context ---------------------------------------------------------------------------------
class App:
    def __init__(self, args: argparse.Namespace, tr: Translator, config: Config):
        self.args = args
        self.tr = tr
        self.config = config
        self.tz = resolve_timezone(config.get("timezone"))
        self._store: Store | None = None
        self._prices: PriceTable | None = None

    @property
    def json(self) -> bool:
        return bool(getattr(self.args, "json", False))

    def store(self) -> Store:
        if self._store is None:
            paths.ensure_data_home()
            self._store = Store(paths.database_path())
        return self._store

    def prices(self, force_update: bool = False) -> PriceTable:
        if self._prices is None or force_update:
            p = self.config.get("prices")
            self._prices = load_prices(url=p.get("url"), auto_update=bool(p.get("auto_update", True)),
                                       max_age_hours=float(p.get("max_age_hours", 24)), force_update=force_update)
        return self._prices

    def analyzer(self) -> Analyzer:
        timing = TimingSettings(float(self.config.get("idle_user_minutes")), float(self.config.get("idle_work_minutes")),
                                float(self.config.get("chat_idle_threshold_minutes")))
        store = self.store()
        chat_export.ensure_factor(store, self.chat_factor())  # P6.5: a changed factor applies at once
        project_paths = {r[0]: r[1] for r in store.conn.execute("SELECT project_key, path FROM projects")}
        effort = EffortResolver(project_paths, self.config.data.get("project_effort") or {}, read_claude_settings(),
                                session_effort=read_session_efforts())
        return Analyzer(store, self.prices(), self.tz, timing, effort=effort,
                        labels=self.config.data.get("project_labels") or {},
                        hidden=self.config.data.get("hidden_projects") or [],
                        week_start=str(self.config.get("week_start")))

    def chat_factor(self) -> float:
        return float(self.config.get("chat_chars_per_token"))

    def tok(self, row: dict[str, Any], value: int) -> str:
        """A token number; "≈ " in front when the row contains estimated records (A6.2)."""
        text = self.tr.number(value)
        return f"≈ {text}" if row.get("estimated_records") else text

    def cost(self, row: dict[str, Any]) -> str:
        """API value of a row; "no price" when not a single record of it has one (e.g. chat only)."""
        if row.get("records") and row.get("no_price_records") == row["records"]:
            return self.tr.t("cost.no_price")
        return self.money(row["cost_usd"])

    def dur(self, row: dict[str, Any], seconds: float | None) -> str:
        text = self.tr.duration(seconds or 0)
        return f"≈ {text}" if row.get("estimated_records") else text

    def filters(self) -> Filters:
        a = self.args
        return Filters(since=a.since, until=a.until, category=a.category, project=a.project, model=a.model,
                       effort=a.effort, show_hidden=bool(getattr(a, "show_hidden", False)))

    def money(self, usd: float | None) -> str:
        return self.tr.money(usd, self.config.get("currency"), float(self.config.get("usd_rate")))

    def tz_name(self) -> str:
        if isinstance(self.tz, LocalTimezone):
            return self.tr.t("tz.system", name=self.tz.tzname(datetime.now()))
        return str(self.tz)

    def local(self, ts: str | None) -> str:
        return self.tr.datetime(parse_ts(ts).astimezone(self.tz)) if ts else "-"

    def err(self, text: str) -> None:
        print(text, file=sys.stderr)

    def emit(self, command: str, data: Any, text: Callable[[], str], *, with_prices: bool = True,
             with_filters: bool = True) -> None:
        if self.json:
            prices = None
            if with_prices:
                pt = self.prices()
                prices = {"source": pt.source, "as_of": pt.as_of}
            filters = self.filters().as_dict() if with_filters else {}
            print(jsonout.dumps(jsonout.envelope(command, data, filters=filters, prices=prices)))
        else:
            print(text())

    def close(self) -> None:
        if self._store is not None:
            self._store.close()


# -- argument parsing ------------------------------------------------------------------------
def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(text) from None


def _pre_parse(argv: list[str]) -> argparse.Namespace:
    """--home and --lang decide where the config lives and which language the help is in."""
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--home")
    pre.add_argument("--lang")
    return pre.parse_known_args(argv)[0]


def build_parser(tr: Translator) -> argparse.ArgumentParser:
    t = tr.t
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group(t("cli.group.common"))
    g.add_argument("--since", type=_date, metavar="YYYY-MM-DD", help=t("cli.opt.since"))
    g.add_argument("--until", type=_date, metavar="YYYY-MM-DD", help=t("cli.opt.until"))
    g.add_argument("--category", choices=("code", "cowork", "chat"), help=t("cli.opt.category"))
    g.add_argument("--project", metavar="TEXT", help=t("cli.opt.project"))
    g.add_argument("--model", metavar="TEXT", help=t("cli.opt.model"))
    g.add_argument("--effort", choices=EFFORT_LEVELS + ("unknown",), help=t("cli.opt.effort"))
    g.add_argument("--show-hidden", action="store_true", help=t("cli.opt.show_hidden"))
    g.add_argument("--json", action="store_true", help=t("cli.opt.json"))
    g.add_argument("--no-ingest", action="store_true", help=t("cli.opt.no_ingest"))
    g.add_argument("--lang", choices=SUPPORTED_LANGUAGES, help=t("cli.opt.lang"))
    g.add_argument("--home", metavar="PATH", help=t("cli.opt.home"))

    parser = argparse.ArgumentParser(prog="tokenometer", description=t("cli.description"))
    parser.add_argument("--version", action="version", version=f"tokenometer {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", title=t("cli.commands"))

    def add(name: str, **kw) -> argparse.ArgumentParser:
        return sub.add_parser(name, parents=[common], help=t(f"cli.cmd.{name}"), description=t(f"cli.cmd.{name}"), **kw)

    add("ingest")
    p = add("import-chat")
    p.add_argument("path", help=t("cli.arg.chat_export"))
    add("daily")
    add("weekly")
    add("monthly")
    p = add("projects")
    p.add_argument("--by-label", action="store_true", help=t("cli.opt.by_label"))
    p = add("project")
    p.add_argument("name", help=t("cli.arg.project_name"))
    p = add("sessions")
    p.add_argument("--limit", type=int, default=30, help=t("cli.opt.limit"))
    add("models")
    p = add("report")
    p.add_argument("--out", metavar="FILE", help=t("cli.opt.out"))
    p.add_argument("--open", action="store_true", help=t("cli.opt.open"))
    p = add("export")
    p.add_argument("--format", required=True, choices=("xlsx", "csv", "json", "md", "pdf", "png"), help=t("cli.opt.format"))
    p.add_argument("--out", metavar="FILE", help=t("cli.opt.export_out"))
    # None = not given: the share picture then follows anonymous_share, every other format is named
    p.add_argument("--anonymous", action=argparse.BooleanOptionalAction, default=None,
                   help=t("cli.opt.anonymous") + "; --no-anonymous: " + t("cli.opt.no_anonymous"))
    p.add_argument("--month", metavar="YYYY-MM", help=t("cli.opt.month"))
    p.add_argument("--theme", choices=("dark", "light"), help=t("cli.opt.theme_png"))
    p.add_argument("--table", choices=exports.TABLES, help=t("cli.opt.table"))
    p.add_argument("--csv-style", choices=SUPPORTED_LANGUAGES, help=t("cli.opt.csv_style"))
    p = add("start")
    p.add_argument("--port", type=int, default=0, help=t("cli.opt.port"))
    p.add_argument("--no-browser", action="store_true", help=t("cli.opt.no_browser"))
    p = add("prices")
    p.add_argument("--update", action="store_true", help=t("cli.opt.update"))
    # options belong to the actions (config get --json), so the group parser itself has none
    p = sub.add_parser("config", help=t("cli.cmd.config"), description=t("cli.cmd.config"))
    csub = p.add_subparsers(dest="config_action", metavar="ACTION", required=True)
    c = csub.add_parser("get", parents=[common], help=t("cli.cmd.config_get"))
    c.add_argument("key", nargs="?", help=t("cli.arg.config_key"))
    c = csub.add_parser("set", parents=[common], help=t("cli.cmd.config_set"))
    c.add_argument("key", help=t("cli.arg.config_key"))
    c.add_argument("value", help=t("cli.arg.config_value"))
    csub.add_parser("path", parents=[common], help=t("cli.cmd.config_path"))
    add("doctor")
    p = add("tray")
    p.add_argument("--open", action="store_true", help=t("cli.opt.tray_open"))
    p.add_argument("--autostart", choices=("on", "off", "status"), help=t("cli.opt.autostart"))
    p = add("backup")
    p.add_argument("--target", metavar="PATH", help=t("cli.opt.backup_target"))
    p.add_argument("--if-due", action="store_true", help=t("cli.opt.if_due"))
    p.add_argument("--list", action="store_true", help=t("cli.opt.backup_list"))
    p.add_argument("--restore", metavar="FILE", help=t("cli.opt.restore"))
    p.add_argument("--schedule", choices=("on", "off", "status"), help=t("cli.opt.schedule"))
    return parser


# -- formatting helpers ----------------------------------------------------------------------
def _short_model(name: str) -> str:
    return name[len("claude-"):] if name.startswith("claude-") else name


def _cache_write(row: dict[str, Any]) -> int:
    return row["cache_write_5m"] + row["cache_write_1h"]


def _footer_notes(app: App, total: dict[str, Any], timing: dict[str, Any] | None = None,
                  hidden_records: int = 0) -> list[str]:
    t = app.tr.t
    pt = app.prices()
    notes = [t("cost.estimated_note", source=t(f"prices.source.{pt.source}"), as_of=pt.as_of or "-")]
    chat_records, comp_records, comp_tokens = estimated_parts(total)
    if chat_records:
        notes.append(t("chat.estimated_note", tokens=app.tr.number(total["chat_estimated_tokens"]),
                       records=app.tr.number(chat_records),
                       factor=app.tr.number(app.chat_factor(), 1),
                       minutes=app.tr.number(float(app.config.get("chat_idle_threshold_minutes")))))
    if comp_records:
        notes.append(t("compaction.estimated_note", tokens=app.tr.number(comp_tokens), records=app.tr.number(comp_records),
                       output=app.tr.number(COMPACTION_OUTPUT_TOKENS)))
    if hidden_records:
        notes.append(t("hidden.note", n=app.tr.number(hidden_records)))
    if total.get("no_price_records"):
        notes.append(t("cost.no_price_records", n=app.tr.number(total["no_price_records"])))
    if timing:
        notes.append(t("time.thresholds", user=app.tr.number(timing["idle_user_minutes"]),
                       work=app.tr.number(timing["idle_work_minutes"])))
    notes.append(t("time.timezone", name=app.tz_name()))
    return notes


def _period_label(app: App, by: str, key: str) -> str:
    if by == "day":
        return app.tr.date(date.fromisoformat(key))
    return key


# -- commands --------------------------------------------------------------------------------
def cmd_ingest(app: App) -> int:
    stats = _run_ingest(app, quiet=False)
    data = asdict(stats)
    data["seconds"] = round(stats.seconds, 3)
    t, n = app.tr.t, app.tr.number

    def text() -> str:
        lines = [t("ingest.done", files_read=n(stats.files_read), files_skipped=n(stats.files_skipped),
                   changes=n(stats.usage_changes), events=n(stats.events_new),
                   seconds=n(stats.seconds, 1))]
        if stats.broken_lines:
            lines.append(t("ingest.broken", n=n(stats.broken_lines)))
        if stats.files_missing:
            lines.append(t("ingest.missing", n=n(stats.files_missing)))
        if stats.files_failed:
            lines.append(_failed_line(app, stats))
        if not stats.per_source:
            lines.append(t("ingest.no_source"))
        return "\n".join(lines)

    app.emit("ingest", data, text, with_prices=False, with_filters=False)
    return 0


def cmd_import_chat(app: App) -> int:
    """§6.8.3, P6.4: import a claude.ai data export (counts only), estimate its tokens."""
    t, n = app.tr.t, app.tr.number
    try:
        rep = chat_export.import_export(app.store(), app.args.path, app.chat_factor())
    except chat_export.ExportError as exc:
        raise UsageError(t(str(exc.args[0]), path=app.args.path)) from None
    except (OSError, ValueError) as exc:
        raise UsageError(t("chat.error.unreadable", path=app.args.path, error=type(exc).__name__)) from None
    data = asdict(rep)
    data["seconds"] = round(rep.seconds, 3)

    def text() -> str:
        lines = [
            t("chat.imported", conversations=n(rep.conversations), messages=n(rep.messages),
              variant=t(f"chat.variant.{rep.variant}"), seconds=n(rep.seconds, 1)),
            t("chat.counts", new=n(rep.new), changed=n(rep.changed), unchanged=n(rep.unchanged),
              missing=n(rep.missing), missing_total=n(rep.missing_total), returned=n(rep.returned)),
            t("chat.export_time", time=app.local(rep.export_created_at) if rep.export_created_at
              else t("chat.export_time_unknown", newest=app.local(rep.newest_update))),
            t("chat.checksum", sha=rep.sha256[:16]),
            t("chat.estimate", records=n(rep.usage_records), tokens=n(rep.estimated_tokens),
              factor=n(rep.chars_per_token, 1)),
        ]
        if rep.same_as_import:
            lines.append(t("chat.same_as_before", when=app.local(rep.same_as_import)))
        if rep.older_than_last:
            lines.append(t("chat.older_export"))
        return "\n".join(lines)

    app.emit("import-chat", data, text, with_prices=False, with_filters=False)
    return 0


def _run_ingest(app: App, quiet: bool):
    sources = build_sources(app.config)
    progress = None if (quiet or app.json) else (
        lambda source, files: app.err(app.tr.t("ingest.progress", source=source, files=app.tr.number(files))))
    stats = ingest(app.store(), sources, progress=progress,
                   estimate_compactions=bool(app.config.get("estimate_compactions")))
    if quiet and not app.json and stats.files_read:
        app.err(app.tr.t("ingest.auto", files=app.tr.number(stats.files_read), changes=app.tr.number(stats.usage_changes),
                         seconds=app.tr.number(stats.seconds, 1)))
    if quiet and not app.json and stats.files_failed:
        app.err(_failed_line(app, stats))
    return stats


def _failed_line(app: App, stats) -> str:
    """Unreadable files: count, error types and the first path (paths and error names only, R-DS-1)."""
    kinds = sorted({kind for _, _, kind in stats.failures})
    return app.tr.t("ingest.failed", n=app.tr.number(stats.files_failed), errors=", ".join(kinds),
                    first=stats.failures[0][1])


def cmd_period(app: App, by: str) -> int:
    res = app.analyzer().summarize(by, app.filters())
    t, n = app.tr.t, app.tr.number

    def cells(r: dict[str, Any], label: str) -> list[str]:
        return [label, n(r["records"]), app.tok(r, r["input"]), app.tok(r, r["output"]), n(_cache_write(r)),
                n(r["cache_read"]), app.tok(r, r["total_tokens"]), app.cost(r),
                app.dur(r, r["active_seconds"]), app.dur(r, r["presence_seconds"]),
                ", ".join(_short_model(m) for m in r["models"])]

    def text() -> str:
        if not res["rows"]:
            return t("result.empty")
        headers = [t(f"col.{by}"), t("col.records"), t("col.input"), t("col.output"), t("col.cache_write"),
                   t("col.cache_read"), t("col.total_tokens"), t("col.cost"), t("col.compute_time"),
                   t("col.presence_time"), t("col.models")]
        body = [cells(r, _period_label(app, by, r["key"])) for r in res["rows"]]
        foot = cells(res["total"], t("col.total"))
        foot[-1] = ""
        table = tables.render(headers, body, "lrrrrrrrrrl", foot)
        parts = [table]
        if by == "month":
            parts += _subscription_text(app, res["subscription"])
        notes = _footer_notes(app, res["total"], res["timing"], res["hidden_records"])
        return "\n\n".join(parts) + "\n\n" + "\n".join(_plan_usage_text(app, res["plan_usage"]) + notes)

    if by == "month":
        res["subscription"] = month_metrics(res["rows"], app.config.data, _now(), app.tz)
    res["plan_usage"] = plan_usage_summary(app.store(), _now(), app.tz, by, app.args.since, app.args.until,
                                           str(app.config.get("week_start")))
    app.emit({"day": "daily", "week": "weekly", "month": "monthly"}[by], res, text)
    return 0


def _now() -> datetime:
    """Current time; a separate function so tests can fix "today" for the forecast."""
    return datetime.now().astimezone()


def _plan_usage_text(app: App, plan: dict[str, Any] | None) -> list[str]:
    """One line per account with the newest measured utilization (§6.7, §6.8.4)."""
    if not plan:
        return []
    t, n = app.tr.t, app.tr.number
    lines = []
    for acc in plan["latest"]:
        def part(value, light, stale):
            if value is None:
                return "-"
            state = t("plan.stale") if stale else t(f"light.{light}")
            return f"{n(value, 0)} % ({state})"
        lines.append(t("plan.line", account=(f" {acc['account']}" if len(plan["latest"]) > 1 else ""),
                       when=app.local(acc["t"]), age=app.tr.duration(acc["age_hours"] * 3600),
                       five=part(acc["five_hour"], acc["five_hour_light"], acc["five_hour_stale"]),
                       week=part(acc["seven_day"], acc["seven_day_light"], acc["seven_day_stale"])))
    lines.append(t("plan.note"))
    return lines


def _subscription_text(app: App, sub: dict[str, Any]) -> list[str]:
    """Subscription table under `monthly` (§6.7); nothing if neither price, limit nor hourly rate is set."""
    t, n = app.tr.t, app.tr.number
    out: list[str] = []
    if sub["monthly_price"] is not None and sub["monthly_price_usd"] is None:
        out.append(t("sub.not_convertible", price_currency=sub["price_currency"], currency=sub["display_currency"]))
    months = [m for m in sub["months"] if m["subscription_active"] or m["traffic_light"] or m["labor_value"] is not None]
    if not months:
        return out
    show_sub = sub["monthly_price_usd"] is not None
    show_light = any(m["traffic_light"] for m in months)
    show_labor = sub["hourly_rate"] is not None
    currency = app.config.get("currency")
    headers, align = [t("col.month"), t("col.cost")], "lr"
    if show_sub:
        headers += [t("col.subscription"), t("col.leverage"), t("col.per_mtok"), t("col.forecast")]
        align += "rrrr"
    if show_light:
        headers.append(t("col.traffic_light"))
        align += "l"
    if show_labor:
        headers.append(t("col.labor_value"))
        align += "r"
    body = []
    for m in months:
        row = [m["month"], app.money(m["api_usd"])]
        if show_sub:
            price = app.money(sub["monthly_price_usd"]) if m["subscription_active"] else "-"
            lev = f"{n(m['leverage'], 1)}x" if m["leverage"] is not None else "-"
            per = app.money(m["usd_per_mtok"]) if m["usd_per_mtok"] is not None else "-"
            fc = "-"
            if m["forecast_api_usd"] is not None:
                fc = app.money(m["forecast_api_usd"])
                if m["forecast_leverage"] is not None:
                    fc += f" ({n(m['forecast_leverage'], 1)}x)"
            row += [price, lev, per, fc]
        if show_light:
            row.append(t(f"light.{m['traffic_light']}") if m["traffic_light"] else "-")
        if show_labor:
            row.append(app.tr.money(m["labor_value"], currency, 1.0))
        body.append(row)
    out.append(t("sub.title", plan=sub["plan"] or "-"))
    out.append(tables.render(headers, body, align))
    notes = []
    if show_sub:
        notes.append(t("sub.explain"))
    if any(m["forecast_api_usd"] is not None for m in months):
        notes.append(t("sub.forecast_note"))
    if show_light:
        ref = t("sub.ref.plan_limit") if sub["plan_limit_usd"] else t("sub.ref.subscription")
        notes.append(t("sub.light_note", ref=ref))
    if show_labor:
        notes.append(t("sub.labor_note", rate=app.tr.money(sub["hourly_rate"], currency, 1.0)))
    out.append("\n".join(notes))
    return out


def cmd_projects(app: App) -> int:
    by_label = bool(app.args.by_label)
    res = app.analyzer().summarize("label" if by_label else "project", app.filters())
    t, n = app.tr.t, app.tr.number
    show_tag = not by_label and any(r.get("project_label") for r in res["rows"])

    def name(r: dict[str, Any]) -> str:
        if r["key"] == "-":
            return t("project.none")
        if show_tag and r.get("project_label"):
            return f"{r['label']} [{r['project_label']}]"
        return r["label"]

    def cells(r: dict[str, Any], label: str, last: str) -> list[str]:
        return [label, n(r["sessions"]), n(r["records"]), app.tok(r, r["output"]), app.tok(r, r["total_tokens"]),
                app.cost(r), app.dur(r, r["active_seconds"]), app.dur(r, r["presence_seconds"]), last]

    def text() -> str:
        if not res["rows"]:
            return t("result.empty")
        headers = [t("col.label" if by_label else "col.project"), t("col.sessions"), t("col.records"), t("col.output"),
                   t("col.total_tokens"), t("col.cost"), t("col.compute_time"), t("col.presence_time"), t("col.last_used")]
        body = [cells(r, name(r), app.local(r["last_ts"])) for r in res["rows"]]
        foot = cells(res["total"], t("col.total"), "")
        return tables.render(headers, body, "lrrrrrrrl", foot) + "\n\n" + "\n".join(
            _footer_notes(app, res["total"], res["timing"], res["hidden_records"]))

    app.emit("projects", res, text)
    return 0


def cmd_project(app: App) -> int:
    analyzer = app.analyzer()
    t, n = app.tr.t, app.tr.number
    hits = analyzer.find_projects(app.args.name)
    if not hits:
        raise UsageError(t("project.not_found", name=app.args.name))
    if len(hits) > 1:
        names = "\n".join(f"  {label}  ({key})" for key, label in hits)
        raise UsageError(t("project.ambiguous", name=app.args.name) + "\n" + names)
    detail = analyzer.project_detail(hits[0][0], app.filters())
    tot = detail["total"]

    def small_table(rows: list[dict[str, Any]], first_col: str, label=lambda r: r["label"]) -> str:
        headers = [t(first_col), t("col.records"), t("col.output"), t("col.total_tokens"), t("col.cost"), t("col.share_cost")]
        whole = tot["cost_usd"] or 0
        body = [[label(r), n(r["records"]), app.tok(r, r["output"]), app.tok(r, r["total_tokens"]), app.cost(r),
                 f"{n(100 * r['cost_usd'] / whole, 1)} %" if whole else "-"] for r in rows]
        return tables.render(headers, body, "lrrrrr")

    def text() -> str:
        lines = [
            t("project.title", label=detail["label"]),
            t("project.path", path=detail["path"] or detail["project_key"]),
            t("project.period", first=app.local(tot["first_ts"]), last=app.local(tot["last_ts"])),
            t("project.sessions", n=n(tot["sessions"]), records=n(tot["records"])),
            t("project.tokens", total=app.tok(tot, tot["total_tokens"]), output=app.tok(tot, tot["output"]),
              cache_read=n(tot["cache_read"])),
            t("project.cost", cost=app.money(tot["cost_usd"])),
            t("project.time", compute=app.dur(tot, tot["active_seconds"]), presence=app.dur(tot, tot["presence_seconds"])),
            "",
            small_table(detail["months"], "col.month"),
            "",
            small_table(detail["models"], "col.model", lambda r: _short_model(r["label"])),
            "",
            small_table(detail["efforts"], "col.effort", lambda r: t(f"effort.{r['key']}")),
            "",
            t("effort.sources", text=", ".join(f"{t('effort_source.' + k)} {n(v)}" for k, v in detail["effort_sources"].items())),
            "",
        ]
        timing = {"idle_user_minutes": analyzer.timing.user_minutes, "idle_work_minutes": analyzer.timing.work_minutes}
        return "\n".join(lines + _footer_notes(app, tot, timing))

    app.emit("project", detail, text)
    return 0


def cmd_sessions(app: App) -> int:
    res = app.analyzer().summarize("session", app.filters())
    limit = app.args.limit
    if limit and limit > 0:
        res["rows"] = res["rows"][:limit]
        res["limit"] = limit
    t, n = app.tr.t, app.tr.number

    def text() -> str:
        if not res["rows"]:
            return t("result.empty")
        headers = [t("col.last_used"), t("col.session"), t("col.records"), t("col.output"), t("col.total_tokens"),
                   t("col.cost"), t("col.active_time"), t("col.models")]
        body = [[app.local(r["last_ts"]), r["label"], n(r["records"]), app.tok(r, r["output"]), app.tok(r, r["total_tokens"]),
                 app.cost(r), app.dur(r, r["active_seconds"]),
                 ", ".join(_short_model(m) for m in r["models"])] for r in res["rows"]]
        notes = _footer_notes(app, res["total"], res["timing"], res["hidden_records"])
        if limit and limit > 0:
            notes.insert(0, t("sessions.limited", n=n(limit)))
        return tables.render(headers, body, "llrrrrrl") + "\n\n" + "\n".join(notes)

    app.emit("sessions", res, text)
    return 0


def cmd_models(app: App) -> int:
    analyzer = app.analyzer()
    f = app.filters()
    by_model = analyzer.summarize("model", f)
    by_effort = analyzer.summarize("effort", f)
    sources = analyzer.effort_sources(f)
    data = {"models": by_model["rows"], "efforts": by_effort["rows"], "effort_sources": sources,
            "total": by_model["total"]}
    t, n = app.tr.t, app.tr.number
    whole = by_model["total"]["cost_usd"] or 0

    def table(rows: list[dict[str, Any]], first: str, label) -> str:
        headers = [t(first), t("col.records"), t("col.input"), t("col.output"), t("col.cache_write"), t("col.cache_read"),
                   t("col.total_tokens"), t("col.cost"), t("col.share_cost")]
        body = [[label(r), n(r["records"]), app.tok(r, r["input"]), app.tok(r, r["output"]), n(_cache_write(r)),
                 n(r["cache_read"]), app.tok(r, r["total_tokens"]),
                 app.money(r["cost_usd"]) if not (r["no_price_records"] == r["records"]) else t("cost.no_price"),
                 f"{n(100 * r['cost_usd'] / whole, 1)} %" if whole else "-"] for r in rows]
        return tables.render(headers, body, "lrrrrrrrr")

    def text() -> str:
        if not by_model["rows"]:
            return t("result.empty")
        total_records = sum(sources.values()) or 1
        src = ", ".join(f"{t('effort_source.' + k)} {n(100 * v / total_records, 1)} %" for k, v in sources.items())
        return "\n".join([
            table(by_model["rows"], "col.model", lambda r: r["label"]), "",
            table(by_effort["rows"], "col.effort", lambda r: t(f"effort.{r['key']}")), "",
            t("effort.sources", text=src), "",
        ] + _footer_notes(app, by_model["total"]))

    app.emit("models", data, text)
    return 0


def cmd_prices(app: App) -> int:
    pt = app.prices(force_update=bool(app.args.update))
    t, n = app.tr.t, app.tr.number
    rows = []
    for model, count in app.store().conn.execute("SELECT model, COUNT(*) FROM usage GROUP BY model ORDER BY 2 DESC"):
        price = pt.lookup(model)
        per_m = (lambda v: None if v is None else round(v * 1e6, 6))
        rows.append({
            "model": model, "records": count, "price_key": price.key if price else None,
            "input_per_mtok": per_m(price.input) if price else None,
            "output_per_mtok": per_m(price.output) if price else None,
            "cache_write_5m_per_mtok": per_m(price.cache_write_5m) if price else None,
            "cache_write_1h_per_mtok": per_m(price.cache_write_1h) if price else None,
            "cache_read_per_mtok": per_m(price.cache_read) if price else None,
        })
    url = app.config.get("prices").get("url")
    data = {"source": pt.source, "as_of": pt.as_of, "url": url, "models": rows,
            "models_without_price": [r["model"] for r in rows if r["price_key"] is None]}

    def usd(v: float | None, derived: bool = False) -> str:
        if v is None:
            return t("prices.derived") if derived else "-"
        return app.tr.money(v)

    def text() -> str:
        headers = [t("col.model"), t("col.records"), t("col.price_key"), t("col.p_input"), t("col.p_output"),
                   t("col.p_cache_write_5m"), t("col.p_cache_write_1h"), t("col.p_cache_read")]
        body = [[r["model"], n(r["records"]), r["price_key"] or t("cost.no_price"), usd(r["input_per_mtok"]),
                 usd(r["output_per_mtok"]), usd(r["cache_write_5m_per_mtok"], bool(r["price_key"])),
                 usd(r["cache_write_1h_per_mtok"], bool(r["price_key"])), usd(r["cache_read_per_mtok"], bool(r["price_key"]))]
                for r in rows]
        lines = [t("prices.source_line", source=t(f"prices.source.{pt.source}"), as_of=pt.as_of or "-"),
                 t("prices.url", url=url), t("prices.per_mtok"), ""]
        lines.append(tables.render(headers, body, "lrlrrrrr") if body else t("result.empty"))
        if data["models_without_price"]:
            lines += ["", t("prices.missing", models=", ".join(data["models_without_price"]))]
        return "\n".join(lines)

    app.emit("prices", data, text, with_filters=False)
    return 0


def _parse_value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def cmd_config(app: App) -> int:
    t = app.tr.t
    action = app.args.config_action
    cfg = app.config
    if action == "path":
        data = {"config": str(paths.config_path()), "data_home": str(paths.data_home()),
                "database": str(paths.database_path())}
        app.emit("config path", data, lambda: "\n".join(t(f"config.path.{k}", path=v) for k, v in data.items()),
                 with_prices=False, with_filters=False)
        return 0
    key = app.args.key
    if action == "get":
        try:
            value = cfg.data if not key else cfg.get(key)
        except KeyError:
            raise UsageError(t("config.unknown_key", key=key)) from None
        app.emit("config get", {"key": key, "value": value},
                 lambda: json.dumps(value, indent=2, ensure_ascii=False), with_prices=False, with_filters=False)
        return 0
    # set
    value = _parse_value(app.args.value)
    try:
        validated_set(cfg, key, value)
    except KeyError:
        raise UsageError(t("config.unknown_key", key=key) + "\n" + t("config.known_keys", keys=", ".join(DEFAULTS))) from None
    except ConfigValueError as exc:
        raise UsageError(t("config.invalid", key=exc.key, reason=t(f"config.reason.{exc.reason}", **exc.params))) from None
    cfg.save()
    app.emit("config set", {"key": key, "value": value},
             lambda: t("config.saved", key=key, value=json.dumps(value, ensure_ascii=False), path=str(cfg.path)),
             with_prices=False, with_filters=False)
    return 0


def cmd_doctor(app: App) -> int:
    checks = run_checks(app.config, app.store(), app.prices(), app.tz_name())
    t, n = app.tr.t, app.tr.number

    def describe(c: dict[str, Any]) -> str:
        v = c["values"]
        name = c["check"]
        if name == "cost_state":
            if c["status"] == "not_measurable":
                return t("doctor.cost_state.none")
            return t("doctor.cost_state", sessions=n(v["matched_sessions"]), agree=n(v["matched_within_1pct"]),
                     cs=app.money(v["cost_state_matched_usd"]),
                     ours=app.money(v["ours_matched_usd"]), diff=n(v["difference_pct"], 1),
                     other=n(v["sessions_without_cost_state"]), other_cost=app.money(v["ours_without_cost_state_usd"]))
        if name == "prices":
            text = t("doctor.prices", source=t(f"prices.source.{v['source']}"), as_of=v["as_of"] or "-")
            if v["models_without_price"]:
                text += "; " + t("doctor.prices.missing", models=", ".join(m["model"] for m in v["models_without_price"]))
            return text
        if name.startswith("source."):
            source = name.split(".", 1)[1]
            if v["state"] in ("found", "stale"):
                newest = app.local(v["newest"]) if v["newest"] else "-"
                return t(f"doctor.source.{v['state']}", source=source, files=n(v["files"]),
                         roots=", ".join(v["roots"]), newest=newest)
            if v["state"] == "missing":
                return t("doctor.source.missing", source=source, expected=v["expected"])
            return t(f"doctor.source.{v['state']}", source=source)
        if name == "database":
            if c["status"] == "fail":
                return t("doctor.database.fail", path=v["path"])
            return t("doctor.database", path=v["path"], schema=v["schema"], usage=n(v["usage"]),
                     sessions=n(v["sessions"]), files=n(v["source_files"]), cost_state=n(v["cost_state"]))
        if name == "cowork_audit":
            text = t("doctor.cowork_audit", sessions=n(v["matched_sessions"]), turns=n(v["turns"]),
                     audit=app.money(v["audit_usd"]), ours=app.money(v["ours_usd"]),
                     diff=n(v["difference_pct"], 1) if v["difference_pct"] is not None else "-",
                     background=app.money(v["ours_background_usd"]), records=n(v["background_records"]),
                     hours=n(v["duration_hours"], 1))
            if v.get("hidden_records"):  # A6.3: compaction / output-limit requests missing from the transcript
                text += " " + t("doctor.cowork_hidden", hidden=app.money(v["ours_hidden_usd"]),
                                records=n(v["hidden_records"]))
            return text
        if name == "backup":
            if v["state"] in ("ok", "late"):
                return t(f"doctor.backup.{v['state']}", newest=app.local(v["newest"]), hours=n(v["age_hours"], 1),
                         count=n(v["count"]), target=v["target"])
            return t(f"doctor.backup.{v['state']}", target=v["target"] or "-")
        if name == "chat_export":
            if not v["imported"]:
                return t("doctor.chat_export.none")
            return t("doctor.chat_export", when=app.local(v["imported_at"]), export=app.local(v["export_time"]),
                     conversations=n(v["conversations"]), missing=n(v["missing"]), factor=n(v["chars_per_token"], 1))
        if name == "cowork_remote":
            return t("doctor.cowork_remote", sessions=n(v["sessions"]), newest=app.local(v["newest"]) if v["newest"] else "-")
        if name == "compactions":
            return t("doctor.compactions.counted" if v.get("counted") else "doctor.compactions", n=n(v["compactions"]),
                     sessions=n(v["sessions"]), pre=n(v["pre_tokens"]), usd=app.money(v["estimated_usd"]))
        if name == "subagent_output":
            return t("doctor.subagent_output", n=n(v["tiny_output_records"]), total=n(v["subagent_records"]),
                     share=n(100 * v["share"], 1))
        if name == "config":
            return t("doctor.config" if v["exists"] else "doctor.config.defaults", path=v["path"])
        return t(f"doctor.{name}", **{k: v2 for k, v2 in v.items()})

    def text() -> str:
        return "\n".join(f"[{t('status.' + c['status'])}] {describe(c)}" for c in checks)

    app.emit("doctor", checks, text, with_filters=False)
    return 1 if any(c["status"] == "fail" for c in checks) else 0


BACKUP_LOG = "backup-log.jsonl"  # one line per backup run in the data folder (scheduled runs have no console)


def _backup_log(entry: dict[str, Any]) -> None:
    path = paths.data_home() / BACKUP_LOG
    lines = path.read_text(encoding="utf-8").splitlines()[-199:] if path.exists() else []
    lines.append(json.dumps(entry, ensure_ascii=False))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _backup_target(app: App) -> Path:
    target = app.args.target or app.config.get("backup").get("target")
    if not target:
        raise UsageError(app.tr.t("backup.error.no_target"))
    return Path(target).expanduser()


def cmd_backup(app: App) -> int:
    """P7.1: back up the database (SQLite backup API), list, restore, schedule (Windows Task Scheduler)."""
    t, n = app.tr.t, app.tr.number
    cfg = app.config.get("backup")
    a = app.args
    now = datetime.now(timezone.utc)
    if a.schedule:
        return _backup_schedule(app, a.schedule)
    if a.restore:
        try:
            saved = backup.restore(Path(a.restore), paths.database_path(), now)
        except backup.BackupError as exc:
            raise UsageError(t(exc.args[0], **exc.args[1])) from None
        app.emit("backup", {"restored": a.restore, "saved_current": saved or None},
                 lambda: t("backup.restored", path=a.restore) + ("\n" + t("backup.saved_current", path=saved) if saved else ""),
                 with_prices=False, with_filters=False)
        return 0
    target = _backup_target(app)
    if a.list:
        found = backup.list_backups(target)
        app.emit("backup", {"target": str(target), "backups": [asdict(b) for b in found]},
                 lambda: "\n".join([t("backup.list", n=n(len(found)), target=str(target))] + [
                     f"  {app.local(b.taken_at)}  {n(b.size / 1e6, 1)} MB  {b.path}" for b in reversed(found)]),
                 with_prices=False, with_filters=False)
        return 0
    if a.if_due and not cfg.get("enabled"):
        result = backup.BackupResult(skipped="disabled")
    elif a.if_due and not backup.is_due(target, float(cfg.get("interval_hours") or 24), now):
        result = backup.BackupResult(skipped="not_due")
        # the scheduled task has no console: this line shows that it ran
        _backup_log({"t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "ok": True, "skipped": "not_due", "scheduled": True})
    else:
        paths.ensure_data_home()
        try:
            result = backup.make_backup(paths.database_path(), paths.config_path(), target,
                                        int(cfg.get("keep") or 14), now)
        except backup.BackupError as exc:
            _backup_log({"t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "ok": False, "error": exc.args[0], "target": str(target)})
            raise UsageError(t(exc.args[0], **exc.args[1])) from None
        _backup_log({"t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "ok": True, "path": result.path, "size": result.size,
                     "deleted": len(result.deleted), "scheduled": bool(a.if_due)})

    def text() -> str:
        if result.skipped:
            return t(f"backup.skipped.{result.skipped}")
        lines = [t("backup.done", path=result.path, size=n(result.size / 1e6, 1), seconds=n(result.seconds, 1))]
        if result.deleted:
            lines.append(t("backup.pruned", n=n(len([d for d in result.deleted if d.endswith(".sqlite")])),
                           kept=n(result.kept)))
        return "\n".join(lines)

    app.emit("backup", asdict(result), text, with_prices=False, with_filters=False)
    return 0


def _backup_schedule(app: App, action: str) -> int:
    t = app.tr.t
    if sys.platform != "win32":
        raise UsageError(t("backup.schedule.unsupported"))
    from tokenometer.platform import windows  # Windows only

    home = paths.ensure_data_home()
    if action == "status":
        exists, _ = windows.schedule_status()
        launcher = windows.schedule_launcher() if exists else None
        problem = windows.launcher_problem(launcher, home)
        cfg = app.config.get("backup")

        def status_text() -> str:
            line = t("backup.schedule.status_on" if exists else "backup.schedule.status_off",
                     task=windows.TASK_NAME, target=cfg.get("target") or "-",
                     hours=app.tr.number(float(cfg.get("interval_hours") or 24)), keep=cfg.get("keep"))
            if problem:  # a task left over from another data folder or a deleted test folder
                line += "\n" + t(f"backup.schedule.stale_{problem}", task=windows.TASK_NAME, launcher=launcher)
            return line

        app.emit("backup", {"scheduled": exists, "task": windows.TASK_NAME, "launcher": launcher,
                            "launcher_problem": problem, **cfg},
                 status_text, with_prices=False, with_filters=False)
        return 0
    if action == "on":
        target = _backup_target(app)
        validated_set(app.config, "backup.target", str(target))
        validated_set(app.config, "backup.enabled", True)
        ok, detail = windows.schedule_on(home, paths.package_dir().parent)
    else:
        validated_set(app.config, "backup.enabled", False)
        ok, detail = windows.schedule_off(home)
    if not ok:
        raise UsageError(t("backup.schedule.failed", detail=detail))
    app.config.save()
    app.emit("backup", {"scheduled": action == "on", "task": windows.TASK_NAME},
             lambda: t(f"backup.schedule.{action}", task=windows.TASK_NAME,
                       hours=app.tr.number(float(app.config.get("backup").get("interval_hours") or 24))),
             with_prices=False, with_filters=False)
    return 0


def _initial_view(app: App, agg: dict[str, Any]) -> dict[str, Any]:
    """Command line filters as the report's starting view. --project/--model must name one project,
    one Etikett or one model; otherwise the report starts unfiltered there and says so."""
    a, dims = app.args, agg["dims"]
    view: dict[str, Any] = {"since": a.since.isoformat() if a.since else None,
                            "until": a.until.isoformat() if a.until else None,
                            "cat": a.category, "effort": a.effort, "proj": None, "model": None}
    if a.project:
        needle = a.project.lower()
        hits = [i for i, (key, name, tag) in enumerate(dims["projects"])
                if key != "-" and any(needle in (x or "").lower() for x in (key, name, tag))]
        tags = {dims["projects"][i][2] for i in hits}
        if len(hits) == 1:
            view["proj"] = f"p:{hits[0]}"
        elif hits and len(tags) == 1 and None not in tags and needle in next(iter(tags)).lower():
            view["proj"] = "l:" + next(iter(tags))
        else:
            app.err(app.tr.t("cli.report.not_applied", option="--project", value=a.project, n=len(hits)))
    if a.model:
        hits = [i for i, m in enumerate(dims["models"]) if a.model.lower() in m.lower()]
        if len(hits) == 1:
            view["model"] = str(hits[0])
        else:
            app.err(app.tr.t("cli.report.not_applied", option="--model", value=a.model, n=len(hits)))
    return view


def _report_aggregate(app: App) -> dict[str, Any]:
    agg = build_aggregate(app.analyzer(), app.config.data, _now(), show_hidden=bool(app.args.show_hidden),
                          lang=app.tr.lang)
    agg["meta"]["initial"] = _initial_view(app, agg)
    return agg


def cmd_report(app: App) -> int:
    agg = _report_aggregate(app)
    if app.json:
        app.emit("report", agg, lambda: "")
        return 0
    out = Path(app.args.out).expanduser() if app.args.out else paths.report_path()
    html = htmlreport.render(agg, app.tr.lang)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    size = len(html.encode("utf-8"))
    print(app.tr.t("cli.report.written", path=str(out), size=app.tr.number(size / 1e6, 1),
                   records=app.tr.number(agg["meta"]["records"]), facts=app.tr.number(len(agg["facts"]))))
    if app.args.open:
        webbrowser.open(out.resolve().as_uri())
    return 0


def _export_dataset(app: App, f: Filters | None = None, anonymous: bool | None = None) -> exports.Dataset:
    anon = bool(app.args.anonymous) if anonymous is None else anonymous
    return exports.build_dataset(app.analyzer(), app.config.data, app.tr, f or app.filters(), anonymous=anon,
                                 now=_now(), tz=app.tz, tz_name=app.tz_name())


def export_name(ext: str, now: datetime | None = None) -> str:
    return f"tokenometer_{(now or _now()).strftime('%Y-%m-%d_%H%M')}.{ext}"


def cmd_export(app: App) -> int:
    a, t = app.args, app.tr.t
    for option, value in (("--month", a.month), ("--theme", a.theme)):
        if value and a.format != "png":
            raise UsageError(t("cli.export.png_only", option=option))
    if a.out == "-" and a.format in ("pdf", "png"):  # used to write silently into the export folder instead
        raise UsageError(t("cli.export.no_stdout"))
    if a.format == "pdf":
        return _export_pdf(app)
    if a.format == "png":
        return _export_png(app)
    if a.table and a.format == "xlsx":
        raise UsageError(t("cli.export.table_xlsx"))
    content, ext = exports.render(_export_dataset(app), a.format, app.tr, table=a.table, style=a.csv_style,
                                  created=datetime.now(timezone.utc))
    if a.out == "-":
        if ext in ("xlsx", "zip"):
            raise UsageError(t("cli.export.binary_stdout"))
        sys.stdout.write(content.decode("utf-8-sig" if ext == "csv" else "utf-8"))
        return 0
    out = Path(a.out).expanduser() if a.out else paths.export_dir() / export_name(ext)
    if ext == "zip" and out.suffix.lower() != ".zip":
        raise UsageError(t("cli.export.csv_zip", name=out.name))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(content)
    print(t("cli.export.written", path=str(out), size=app.tr.number(len(content) / 1024, 1)))
    return 0


def _export_pdf(app: App) -> int:
    """Report print layout as PDF through the installed Edge/Chrome (E-09, P5.3)."""
    t = app.tr.t
    browser = headless.find_browser()
    if browser is None:
        raise UsageError(t("cli.export.no_browser"))
    agg = _report_aggregate(app)
    out = Path(app.args.out).expanduser() if app.args.out else paths.export_dir() / export_name("pdf")
    tmp_root = paths.ensure_data_home() / "tmp"  # not the system temp: it may be on a drive meant for programs
    tmp_root.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="pdf-", dir=tmp_root))
    try:
        page = work / "report.html"
        page.write_text(htmlreport.render(agg, app.tr.lang), encoding="utf-8")
        extra = {"anon": "1"} if app.args.anonymous else {}
        ok = headless.print_pdf(browser, page, out, work, lang=app.tr.lang, **extra)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if not ok:
        raise UsageError(t("cli.export.pdf_failed", browser=browser.name))
    print(t("cli.export.written", path=str(out), size=app.tr.number(out.stat().st_size / 1024, 1)))
    return 0


def _export_png(app: App) -> int:
    """Share card (P5.4) or monthly review (P5.5, --month) as PNG: the report draws the picture on a canvas
    in the installed Edge/Chrome; the page hands back the pixels and every drawn text (A5.3)."""
    a, t = app.args, app.tr.t
    month = a.month
    if month is not None and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise UsageError(t("cli.export.month_bad"))
    browser = headless.find_browser()
    if browser is None:
        raise UsageError(t("cli.export.no_browser"))
    agg = _report_aggregate(app)
    if month is not None and month not in {d[2] for d in agg["dims"]["days"]}:
        raise UsageError(t("cli.export.month_empty", month=month))
    anon = app.config.data.get("anonymous_share") is not False if a.anonymous is None else bool(a.anonymous)
    view = {"share": "review" if month else "card", "sanon": "1" if anon else "0", "stheme": a.theme or "dark",
            "lang": app.tr.lang}
    if month:
        view["month"] = month
    default = f"tokenometer_review_{month}.png" if month else export_name("png")
    out = Path(a.out).expanduser() if a.out else paths.export_dir() / default
    tmp_root = paths.ensure_data_home() / "tmp"
    tmp_root.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="png-", dir=tmp_root))
    try:
        page = work / "report.html"
        page.write_text(htmlreport.render(agg, app.tr.lang), encoding="utf-8")
        info = headless.share_png(browser, page, out, work, **view)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if info is None:
        raise UsageError(t("cli.export.png_failed", browser=browser.name))
    if app.json:
        app.emit("export", {"path": str(out), "bytes": out.stat().st_size, **info}, lambda: "")
        return 0
    print(t("cli.export.written", path=str(out), size=app.tr.number(out.stat().st_size / 1024, 1)))
    return 0


def _session_from_prefix(app: App, prefix: str | None) -> str | None:
    """The report knows sessions by the first 8 characters of their ID; one match or no filter."""
    if not prefix or len(prefix) < 4:
        return None
    hits = [r[0] for r in app.store().conn.execute(
        "SELECT session_key FROM sessions WHERE session_key LIKE ?", (f"%:{prefix}%",))
        if r[0].split(":", 1)[-1].startswith(prefix)]
    return hits[0] if len(hits) == 1 else None


class StartPages:
    """Pages of `tokenometer start`. Every request reads config.json again and builds a fresh App, so
    the report always reflects the saved settings and new log lines; the store is opened and closed
    in the server thread."""

    def __init__(self, args: argparse.Namespace):
        self.args = args

    def _app(self) -> App:
        config = Config.load()
        lang = self.args.lang if self.args.lang in SUPPORTED_LANGUAGES else config.resolve_language()
        return App(self.args, Translator(lang), config)

    def page(self, name: str) -> str | None:
        app = self._app()
        try:
            if name in ("report", "settings") and not self.args.no_ingest:
                _run_ingest(app, quiet=True)
            if name == "report":
                agg = _report_aggregate(app)
                agg["meta"]["server"] = {"settings": "settings"}
                return htmlreport.render(agg, app.tr.lang)
            if name == "settings":
                return settings.render(app.config, settings.projects(app.store()), app.tr.lang,
                                       {"config_path": str(app.config.path)})
            return None
        finally:
            app.close()

    def save_settings(self, payload: Any) -> tuple[int, dict]:
        app = self._app()
        try:
            if not isinstance(payload, dict):
                return 400, {"ok": False, "errors": {}, "message": "bad request"}
            lang = payload.get("lang")
            tr = Translator(lang) if lang in SUPPORTED_LANGUAGES else app.tr
            rows = settings.projects(app.store())
            errors = settings.apply_form(app.config, payload, rows)
            if errors:
                return 400, {"ok": False, "errors": settings.error_texts(errors, tr),
                             "message": tr.t("settings.status.invalid", n=tr.number(len(errors)))}
            app.config.save()
            return 200, {"ok": True, "state": settings.state(app.config, rows)}
        finally:
            app.close()

    def download(self, name: str, query: dict[str, str]):
        """export/<format>?since=&until=&cat=&project_key=&label=&session=&model=&effort=&anon=1 (the
        report's current view)."""
        if name not in ("xlsx", "csv", "json", "md"):
            return None
        app = self._app()
        try:
            if not self.args.no_ingest:
                _run_ingest(app, quiet=True)

            def day(key: str):
                try:
                    return date.fromisoformat(query[key]) if query.get(key) else None
                except ValueError:
                    return None
            f = Filters(since=day("since"), until=day("until"),
                        category=query.get("cat") if query.get("cat") in ("code", "cowork", "chat") else None,
                        project_key=query.get("project_key") or None, label=query.get("label") or None,
                        session_key=_session_from_prefix(app, query.get("session")), model=query.get("model") or None,
                        effort=query.get("effort") or None, show_hidden=bool(self.args.show_hidden))
            ds = _export_dataset(app, f, anonymous=query.get("anon") == "1")
            content, ext = exports.render(ds, name, app.tr, created=datetime.now(timezone.utc))
            types = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     "zip": "application/zip", "json": "application/json", "md": "text/markdown; charset=utf-8"}
            return content, types[ext], export_name(ext)
        finally:
            app.close()


def cmd_start(app: App) -> int:
    t = app.tr.t
    pages = StartPages(app.args)
    app.close()  # the server opens the store itself, in its own thread

    def ready(httpd: server.LocalServer) -> None:
        print(t("cli.start.ready", url=httpd.url))
        print(t("cli.start.stop"))
        sys.stdout.flush()
        if not app.args.no_browser:
            webbrowser.open(httpd.url)

    try:
        server.serve(pages, port=app.args.port, on_ready=ready)
    except (OSError, OverflowError) as exc:  # OverflowError: --port outside 0-65535
        raise UsageError(t("cli.start.port_busy", port=app.args.port,
                           reason=getattr(exc, "strerror", None) or str(exc))) from None
    print(t("cli.start.stopped"))
    return 0


def cmd_tray(app: App) -> int:
    """P7.2 tray icon (extra `tray`), P7.3 autostart switch (Windows)."""
    t = app.tr.t
    if app.args.autostart:
        if sys.platform != "win32":
            raise UsageError(t("tray.autostart.unsupported"))
        from tokenometer.platform import windows

        home = paths.ensure_data_home()
        if app.args.autostart == "on":
            windows.autostart_on(home, paths.package_dir().parent)
        elif app.args.autostart == "off":
            windows.autostart_off(home)
        on = windows.autostart_status()
        app.emit("tray", {"autostart": on}, lambda: t("tray.autostart.on" if on else "tray.autostart.off"),
                 with_prices=False, with_filters=False)
        return 0
    if not tray.available():
        raise UsageError(t("tray.missing"))
    pages = StartPages(app.args)
    args = app.args
    app.close()

    def make_app() -> App:
        config = Config.load()
        lang = args.lang if args.lang in SUPPORTED_LANGUAGES else config.resolve_language()
        return App(args, Translator(lang), config)

    tray.Tray(args, make_app, pages).run(open_browser=bool(args.open))
    return 0


def gui_main() -> int:
    """Double-click start (P7.5, `gui_scripts` entry tokenometer-start, no console window): the tray with the
    report opened; without the tray extra the static report opens in the browser."""
    if tray.available():
        return main(["tray", "--open"])
    return main(["report", "--open"])


COMMANDS: dict[str, Callable[[App], int]] = {
    "ingest": cmd_ingest,
    "import-chat": cmd_import_chat,
    "daily": lambda app: cmd_period(app, "day"),
    "weekly": lambda app: cmd_period(app, "week"),
    "monthly": lambda app: cmd_period(app, "month"),
    "projects": cmd_projects,
    "project": cmd_project,
    "sessions": cmd_sessions,
    "models": cmd_models,
    "report": cmd_report,
    "start": cmd_start,
    "export": cmd_export,
    "prices": cmd_prices,
    "config": cmd_config,
    "doctor": cmd_doctor,
    "backup": cmd_backup,
    "tray": cmd_tray,
}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # never crash on a console that cannot show a character
        except (AttributeError, ValueError):
            pass
    pre = _pre_parse(argv)
    paths.set_data_home(pre.home)
    try:
        config = Config.load()
    except (OSError, ValueError) as exc:
        print(f"tokenometer: config error: {exc}", file=sys.stderr)
        return 1
    lang = pre.lang if pre.lang in SUPPORTED_LANGUAGES else config.resolve_language()
    tr = Translator(lang)
    if config.problems:
        print(tr.t("config.ignored", path=str(config.path), keys=", ".join(config.problems)), file=sys.stderr)
    parser = build_parser(tr)
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    app = App(args, tr, config)
    try:
        if args.since and args.until and args.since > args.until:
            raise UsageError(tr.t("cli.error.since_after_until"))
        if args.command in NUMBER_COMMANDS and args.command != "ingest" and not args.no_ingest:
            _run_ingest(app, quiet=True)
        return COMMANDS[args.command](app)
    except UsageError as exc:
        app.err(str(exc))
        return 2
    except OSError as exc:  # e.g. --out names a folder or a file open in Excel: a message, not a traceback
        app.err(tr.t("cli.error.file", error=type(exc).__name__, path=exc.filename or "-"))
        return 1
    finally:
        app.close()
