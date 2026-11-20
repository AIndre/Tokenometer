"""Exports (Pflichtenheft §9, Phase 5): one data set, several formats.

`build_dataset` turns the analyzer's summaries into plain tables (overview, days, projects, sessions,
models, efforts, notes). Every writer works from these tables only, so all formats show the same numbers
and the anonymous mode (§9) is applied once, here: projects, Etiketten and sessions become
"Projekt A", "Etikett A", "Sitzung 1"; folder paths are never exported. Money is in the display
currency (usd_rate), times in hours. No conversation content is involved (R-DS-1); session titles only
appear with store_titles = true (R-DS-2, already handled by the analyzer).
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, tzinfo
from typing import Any

from tokenometer import __version__
from tokenometer.analysis.costcheck import COMPACTION_OUTPUT_TOKENS
from tokenometer.analysis.query import Analyzer, Filters, estimated_parts
from tokenometer.analysis.timing import parse_ts
from tokenometer.config import DEFAULTS
from tokenometer.i18n import Translator
from tokenometer.output import xlsx

TABLES = ("overview", "days", "projects", "sessions", "models", "efforts", "notes")
DECIMALS = {"money": 2, "hours": 2, "pct": 1, "float": 2}


@dataclass
class Column:
    key: str  # stable, English (JSON field name)
    kind: str  # text | int | money | hours | pct | date | datetime
    title: str  # translated header


@dataclass
class Table:
    name: str  # one of TABLES
    title: str  # translated
    columns: list[Column]
    rows: list[list[Any]] = field(default_factory=list)


@dataclass
class Dataset:
    tables: list[Table]
    meta: dict[str, Any]

    def table(self, name: str) -> Table:
        return next(t for t in self.tables if t.name == name)


class Anonymizer:
    """Stable replacement names in order of first use (§9)."""

    def __init__(self, tr: Translator, active: bool):
        self.tr, self.active = tr, active
        self.projects: dict[str, str] = {}
        self.labels: dict[str, str] = {}
        self.sessions: dict[str, str] = {}

    @staticmethod
    def letters(i: int) -> str:
        s, i = "", i + 1
        while i > 0:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s

    def project(self, key: str | None, name: str) -> str:
        if not self.active or not key or key == "-":
            return name
        if key not in self.projects:
            self.projects[key] = self.tr.t("report.anon.project", x=self.letters(len(self.projects)))
        return self.projects[key]

    def label(self, tag: str | None) -> str | None:
        if not self.active or not tag:
            return tag
        if tag not in self.labels:
            self.labels[tag] = self.tr.t("report.anon.label", x=self.letters(len(self.labels)))
        return self.labels[tag]

    def session(self, key: str, name: str) -> str:
        if not self.active:
            return name
        if key not in self.sessions:
            self.sessions[key] = self.tr.t("report.anon.session", n=len(self.sessions) + 1)
        return self.sessions[key]


def _hours(seconds: float | None) -> float | None:
    return None if seconds is None else round(seconds / 3600, 4)


def build_dataset(analyzer: Analyzer, config: dict[str, Any], tr: Translator, f: Filters, *,
                  anonymous: bool, now: datetime, tz: tzinfo, tz_name: str) -> Dataset:
    t = tr.t
    currency = config.get("currency") or "USD"
    rate = float(config.get("usd_rate") or 1.0)
    anon = Anonymizer(tr, anonymous)

    def money(usd: float | None) -> float | None:
        return None if usd is None else round(usd * rate, 4)

    def local(ts: str | None) -> datetime | None:
        return parse_ts(ts).astimezone(tz).replace(tzinfo=None) if ts else None

    def col(key: str, kind: str, title_key: str | None = None, **values: Any) -> Column:
        return Column(key, kind, t(title_key or f"col.{key}", **values))

    cost_col = col("cost", "money", "export.col.cost", currency=currency)
    token_cols = [col("records", "int"), col("input", "int"), col("output", "int"),
                  col("cache_write", "int"), col("cache_read", "int"), col("total_tokens", "int"),
                  col("estimated_tokens", "int", "export.col.estimated_tokens")]  # A6.2: chat export, estimated

    def tokens(r: dict[str, Any]) -> list[Any]:
        return [r["records"], r["input"], r["output"], r["cache_write_5m"] + r["cache_write_1h"], r["cache_read"],
                r["total_tokens"], r.get("estimated_tokens", 0)]

    # overview: one row per category plus the total
    cats = analyzer.summarize("category", f)
    overview = Table("overview", t("export.table.overview"), [
        col("category", "text", "export.col.category"), *token_cols, cost_col,
        col("compute_hours", "hours", "export.col.compute_hours"), col("presence_hours", "hours", "export.col.presence_hours"),
        col("sessions", "int"), col("first_used", "datetime", "export.col.first_used"), col("last_used", "datetime")])
    for r in cats["rows"] + [dict(cats["total"], key="total")]:
        name = t("col.total") if r["key"] == "total" else t(f"category.{r['key']}")
        overview.rows.append([name, *tokens(r), money(r["cost_usd"]), _hours(r["active_seconds"]),
                              _hours(r["presence_seconds"]), r["sessions"], local(r["first_ts"]), local(r["last_ts"])])

    days_res = analyzer.summarize("day", f)
    days = Table("days", t("export.table.days"), [
        col("day", "date"), *token_cols, cost_col, col("compute_hours", "hours", "export.col.compute_hours"),
        col("presence_hours", "hours", "export.col.presence_hours"), col("sessions", "int")])
    for r in days_res["rows"]:
        days.rows.append([date.fromisoformat(r["key"]), *tokens(r), money(r["cost_usd"]), _hours(r["active_seconds"]),
                          _hours(r["presence_seconds"]), r["sessions"]])

    proj_res = analyzer.summarize("project", f)
    proj_res["rows"].sort(key=lambda r: (-(r["cost_usd"] or 0), -r["total_tokens"]))  # names A, B ... by cost
    projects = Table("projects", t("export.table.projects"), [
        col("project", "text"), col("label", "text", "export.col.label"), col("sessions", "int"), *token_cols,
        cost_col, col("compute_hours", "hours", "export.col.compute_hours"),
        col("presence_hours", "hours", "export.col.presence_hours"), col("first_used", "datetime", "export.col.first_used"),
        col("last_used", "datetime")])
    for r in proj_res["rows"]:
        name = t("project.none") if r["key"] == "-" else anon.project(r["key"], r["label"])
        projects.rows.append([name, anon.label(r.get("project_label")), r["sessions"], *tokens(r), money(r["cost_usd"]),
                              _hours(r["active_seconds"]), _hours(r["presence_seconds"]), local(r["first_ts"]),
                              local(r["last_ts"])])

    sess_res = analyzer.summarize("session", f)
    sessions = Table("sessions", t("export.table.sessions"), [
        col("session", "text"), col("project", "text"), *token_cols, cost_col,
        col("active_hours", "hours", "export.col.active_hours"), col("first_used", "datetime", "export.col.first_used"),
        col("last_used", "datetime"), col("models", "text")])
    for r in sess_res["rows"]:
        pkey, title = analyzer.session_info(r["key"])
        project = t("project.none") if not pkey else anon.project(pkey, analyzer.project_label(pkey))
        sessions.rows.append([anon.session(r["key"], title), project, *tokens(r), money(r["cost_usd"]),
                              _hours(r["active_seconds"]), local(r["first_ts"]), local(r["last_ts"]),
                              ", ".join(r["models"])])

    def share_table(name: str, by: str, label) -> Table:
        res = analyzer.summarize(by, f)
        whole = res["total"]["cost_usd"] or 0
        table = Table(name, t(f"export.table.{name}"), [
            col(by, "text"), *token_cols, cost_col, col("share_cost", "pct", "export.col.share_cost")])
        for r in res["rows"]:
            table.rows.append([label(r), *tokens(r), money(r["cost_usd"]),
                               round(100 * r["cost_usd"] / whole, 3) if whole else None])
        return table

    models = share_table("models", "model", lambda r: r["key"])
    efforts = share_table("efforts", "effort", lambda r: t(f"effort.{r['key']}"))

    # notes: everything a reader needs to judge the numbers
    total = cats["total"]
    pt = analyzer.prices
    filters_text = _filters_text(f, tr, anonymous)
    note_rows = [
        [t("export.note.tool"), f"Tokenometer {__version__}"],
        [t("export.note.generated"), now.astimezone(tz).strftime("%Y-%m-%d %H:%M")],
        [t("export.note.period"), _period(total, tz, f)],
        [t("export.note.filters"), filters_text or t("export.note.no_filters")],
        [t("export.note.anonymous"), t("export.yes") if anonymous else t("export.no")],
        [t("export.note.currency"), t("export.note.currency_value", currency=currency, rate=tr.number(rate, 4))],
        [t("export.note.prices"), t("cost.estimated_note", source=t(f"prices.source.{pt.source}"), as_of=pt.as_of or "-")],
        [t("export.note.thresholds"), t("time.thresholds", user=tr.number(analyzer.timing.user_minutes),
                                        work=tr.number(analyzer.timing.work_minutes))],
        [t("export.note.timezone"), tz_name],
        [t("export.note.hours"), t("export.note.hours_value")],
    ]
    chat_records, comp_records, comp_tokens = estimated_parts(total)
    if chat_records:
        note_rows.append([t("export.note.estimated"), t(
            "chat.estimated_note", tokens=tr.number(total["chat_estimated_tokens"]), records=tr.number(chat_records),
            factor=tr.number(float(config.get("chat_chars_per_token") or DEFAULTS["chat_chars_per_token"]), 1),
            minutes=tr.number(analyzer.timing.chat_minutes))])
    if comp_records:  # Frage 30: Claude Code compactions, estimated
        note_rows.append([t("export.note.estimated"), t(
            "compaction.estimated_note", tokens=tr.number(comp_tokens), records=tr.number(comp_records),
            output=tr.number(COMPACTION_OUTPUT_TOKENS))])
    if total.get("no_price_records"):
        note_rows.append([t("export.note.no_price"), t("cost.no_price_records", n=tr.number(total["no_price_records"]))])
    if cats.get("hidden_records"):
        note_rows.append([t("export.note.hidden"), t("hidden.note", n=tr.number(cats["hidden_records"]))])
    notes = Table("notes", t("export.table.notes"), [Column("item", "text", t("export.col.item")),
                                                       Column("value", "text", t("export.col.value"))], note_rows)

    meta = {"tool": "tokenometer", "version": __version__, "generated_at": now.astimezone().isoformat(timespec="seconds"),
            "lang": tr.lang, "currency": currency, "usd_rate": rate, "anonymous": anonymous,
            "filters": _filters_dict(f, anonymous), "prices": {"source": pt.source, "as_of": pt.as_of},
            "timezone": tz_name}
    return Dataset([overview, days, projects, sessions, models, efforts, notes], meta)


def _filters_dict(f: Filters, anonymous: bool) -> dict[str, Any]:
    d = f.as_dict()
    d["label"], d["session"] = f.label, f.session_key
    d["project_key"] = f.project_key
    if anonymous:
        for k in ("project", "label", "session", "project_key"):
            if d.get(k):
                d[k] = "*"
    return d


def _filters_text(f: Filters, tr: Translator, anonymous: bool) -> str:
    parts = []
    hide = (lambda v: tr.t("export.anonymous_value")) if anonymous else (lambda v: v)
    for key, value in (("since", f.since), ("until", f.until), ("category", f.category), ("project", f.project),
                       ("project", f.project_key), ("label", f.label), ("session", f.session_key),
                       ("model", f.model), ("effort", f.effort)):
        if value:
            shown = value.isoformat() if isinstance(value, date) else str(value)
            if key in ("project", "label", "session"):
                shown = hide(shown)
            parts.append(f"{tr.t('export.filter.' + key)}: {shown}")
    return "; ".join(parts)


def _period(total: dict[str, Any], tz: tzinfo, f: Filters) -> str:
    first = f.since.isoformat() if f.since else (parse_ts(total["first_ts"]).astimezone(tz).date().isoformat()
                                                 if total.get("first_ts") else "-")
    last = f.until.isoformat() if f.until else (parse_ts(total["last_ts"]).astimezone(tz).date().isoformat()
                                                if total.get("last_ts") else "-")
    return f"{first} – {last}"


# -- writers ---------------------------------------------------------------------------------------
def pick(ds: Dataset, table: str | None) -> list[Table]:
    return [ds.table(table)] if table else ds.tables


def to_json(ds: Dataset, table: str | None = None) -> str:
    def cell(v: Any) -> Any:
        if isinstance(v, datetime):
            return v.isoformat(timespec="seconds")
        if isinstance(v, date):
            return v.isoformat()
        return v

    data = {t.name: {"title": t.title, "columns": [{"key": c.key, "kind": c.kind, "title": c.title} for c in t.columns],
                     "rows": [{c.key: cell(v) for c, v in zip(t.columns, row)} for row in t.rows]}
            for t in pick(ds, table)}
    return json.dumps({**ds.meta, "schema": 1, "command": "export", "data": data}, ensure_ascii=True, indent=2) + "\n"


COMMA_DECIMAL = frozenset("de fr es it pt ru uk pl vi tr id nl".split())  # decimal comma, so ";" as delimiter


def csv_style(lang: str) -> tuple[str, str]:
    """(delimiter, decimal sign) after E-11: German = ';' and ',' so Excel DE opens it by double click."""
    return (";", ",") if lang in COMMA_DECIMAL else (",", ".")


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(v: Any, kind: str, decimal: str) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    if kind in DECIMALS and isinstance(v, (int, float)):
        return f"{v:.{DECIMALS[kind]}f}".replace(".", decimal)
    if isinstance(v, str) and v.startswith(_FORMULA_START):
        # project names are folder names: "=HYPERLINK(...)" or "+cmd|..." must stay text in Excel (CSV injection)
        return "'" + v
    return str(v)


def to_csv(table: Table, style: str) -> bytes:
    """One table as CSV: UTF-8 with BOM, header row with the translated titles (E-11)."""
    delimiter, decimal = csv_style(style)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator="\r\n")
    w.writerow([c.title for c in table.columns])
    for row in table.rows:
        w.writerow([_csv_cell(v, c.kind, decimal) for c, v in zip(table.columns, row)])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def csv_name(table: Table) -> str:
    return f"tokenometer_{table.name}.csv"


def to_csv_zip(ds: Dataset, style: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for table in ds.tables:
            info = zipfile.ZipInfo(csv_name(table), date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, to_csv(table, style))
    return buf.getvalue()


def _md_cell(v: Any, kind: str, tr: Translator) -> str:
    if v is None:
        return "-"
    if isinstance(v, datetime):
        return tr.datetime(v)
    if isinstance(v, date):
        return tr.date(v)
    if kind == "int":
        return tr.number(v)
    if kind in DECIMALS:
        text = tr.number(v, DECIMALS[kind])
        return f"{text} %" if kind == "pct" else text
    return str(v).replace("|", "\\|").replace("\n", " ")


MD_LIMIT = 30  # long tables (days, sessions) are cut in the summary; CSV/XLSX have every row


def to_markdown(ds: Dataset, tr: Translator, table: str | None = None) -> str:
    t = tr.t
    out = [f"# {t('export.md.title')}", ""]
    notes = ds.table("notes")
    if not table:
        for item, value in notes.rows[:5]:
            out.append(f"- **{item}:** {value}")
        out.append("")
    for tab in pick(ds, table):
        if tab.name == "notes" and not table:
            continue
        out += [f"## {tab.title}", ""]
        rows = tab.rows
        if not rows:
            out += [t("result.empty"), ""]
            continue
        cut = len(rows) > MD_LIMIT and tab.name in ("days", "sessions", "projects")
        if cut:
            rows = rows[-MD_LIMIT:] if tab.name == "days" else rows[:MD_LIMIT]
        right = [c.kind in ("int", "money", "hours", "pct") for c in tab.columns]
        out.append("| " + " | ".join(c.title for c in tab.columns) + " |")
        out.append("|" + "|".join("---:" if r else "---" for r in right) + "|")
        for row in rows:
            out.append("| " + " | ".join(_md_cell(v, c.kind, tr) for c, v in zip(tab.columns, row)) + " |")
        if cut:
            key = "export.md.cut_last" if tab.name == "days" else "export.md.cut_top"
            out += ["", t(key, n=tr.number(MD_LIMIT), total=tr.number(len(tab.rows)))]
        out.append("")
    if not table:
        out += [f"## {notes.title}", ""]
        for item, value in notes.rows[5:]:
            out.append(f"- **{item}:** {value}")
        out.append("")
    return "\n".join(out)


def to_xlsx(ds: Dataset, created: datetime | None = None) -> bytes:
    """All tables as sheets of one workbook (E-10); the notes sheet comes last."""
    sheets = [xlsx.Sheet(t.title, [c.title for c in t.columns], [c.kind for c in t.columns], t.rows) for t in ds.tables]
    return xlsx.write(sheets, created=created)


EXTENSIONS = {"json": "json", "md": "md", "xlsx": "xlsx", "csv": "zip", "pdf": "pdf"}


def render(ds: Dataset, fmt: str, tr: Translator, *, table: str | None = None, style: str | None = None,
           created: datetime | None = None) -> tuple[bytes, str]:
    """File content and extension for every format except pdf (that one needs the browser)."""
    if fmt == "json":
        return to_json(ds, table).encode("ascii"), "json"
    if fmt == "md":
        return to_markdown(ds, tr, table).encode("utf-8"), "md"
    if fmt == "xlsx":
        return to_xlsx(ds, created), "xlsx"
    if fmt == "csv":
        if table:
            return to_csv(ds.table(table), style or tr.lang), "csv"
        return to_csv_zip(ds, style or tr.lang), "zip"
    raise ValueError(f"unknown export format {fmt!r}")
