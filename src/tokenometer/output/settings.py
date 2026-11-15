"""Settings page of `tokenometer start` (Pflichtenheft P4.6, §5).

The page shows the settings as form fields (all values as text) and posts them back as one JSON object.
`apply_form` turns the texts into config values and stores them through config.validated_set, so the
page and `config set` check values the same way. Nothing is saved if any field is wrong; the errors come
back per field, translated.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from tokenometer import __version__
from tokenometer.analysis.effort import project_setting, setting_matches
from tokenometer.config import Config, ConfigValueError, validated_set
from tokenometer.i18n import LOCALES_DIR, Translator
from tokenometer.output.htmlreport import ASSETS, embed_json

# form field -> kind; the field id is the dotted config key. Order = order on the page.
SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    ("display", [("language", "language"), ("currency", "currency"), ("usd_rate", "number")]),
    ("subscription", [("subscription.plan", "text"), ("subscription.monthly_price", "number"),
                      ("subscription.currency", "currency"), ("subscription.since", "date")]),
    ("costs", [("plan_limits.monthly_usd", "number"), ("hourly_rate", "number")]),
    ("timing", [("idle_user_minutes", "number"), ("idle_work_minutes", "number")]),
    ("share", [("share_name", "text")]),
]
FIELDS = {key: kind for _, fields in SECTIONS for key, kind in fields}
SCRIPTS = ("divider.js", "flags.js", "settings.js")
KEY_PREFIXES = ("settings.", "report.theme.")
KEYS = ("_language_name", "report.divider", "report.language", "report.settings")


def page_texts() -> dict[str, dict[str, str]]:
    out = {}
    for path in sorted(LOCALES_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        out[path.stem] = {k: v for k, v in data.items() if k.startswith(KEY_PREFIXES) or k in KEYS}
    return out


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def projects(store) -> list[dict[str, Any]]:
    """Projects that have records, newest use first."""
    used = {r[0]: (r[1], r[2]) for r in store.conn.execute(
        "SELECT project_key, COUNT(*), MAX(ts) FROM usage WHERE project_key IS NOT NULL GROUP BY project_key")}
    rows = []
    for r in store.conn.execute("SELECT project_key, display_name, path, label, hidden FROM projects"):
        if r["project_key"] not in used:
            continue
        records, last = used[r["project_key"]]
        rows.append({"key": r["project_key"], "name": r["display_name"] or r["project_key"], "path": r["path"],
                     "db_label": r["label"], "db_hidden": bool(r["hidden"]), "records": records, "last_ts": last})
    rows.sort(key=lambda p: p["last_ts"] or "", reverse=True)
    return rows


def state(config: Config, project_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Current values as form texts plus the project table."""
    values = {}
    for key in FIELDS:
        try:
            values[key] = _text(config.get(key))
        except KeyError:
            values[key] = ""
    labels = config.data.get("project_labels") or {}
    hidden = {h: True for h in (config.data.get("hidden_projects") or []) if isinstance(h, str)}
    out_projects = []
    for p in project_rows:
        label = project_setting(labels, p["key"], p["path"])
        out_projects.append({"key": p["key"], "name": p["name"], "path": p["path"],
                             "label": label if isinstance(label, str) else "",
                             "db_label": p["db_label"] or "",
                             "hidden": bool(project_setting(hidden, p["key"], p["path"])),
                             "db_hidden": p["db_hidden"], "records": p["records"], "last_ts": p["last_ts"]})
    return {"values": values, "projects": out_projects,
            "sections": [[name, [k for k, _ in fields]] for name, fields in SECTIONS], "kinds": FIELDS}


def _number(text: str) -> Any:
    """'350', '0,86', '1.5' -> number; empty -> None; anything else stays text (the check then fails)."""
    t = text.strip().replace(" ", "").replace(" ", "")
    if not t:
        return None
    t2 = t.replace(",", ".") if t.count(",") == 1 and "." not in t else t
    try:
        return int(t2) if t2.lstrip("-").isdigit() else float(t2)
    except ValueError:
        return t


def _value(kind: str, text: Any) -> Any:
    text = "" if text is None else str(text)
    if kind == "number":
        return _number(text)
    if kind == "currency":
        return text.strip().upper()
    if kind == "language":
        return text.strip() or None
    return text.strip() or None  # text, date: empty = not set


def apply_form(config: Config, form: dict[str, Any], project_rows: list[dict[str, Any]]) -> dict[str, ConfigValueError]:
    """Check and apply the posted form to `config` (in memory). Returns {field: error}; on any error the
    config is left unchanged. The caller saves."""
    values = form.get("values") if isinstance(form.get("values"), dict) else {}  # wrong type = nothing posted
    trial = Config(copy.deepcopy(config.data), config.path)
    errors: dict[str, ConfigValueError] = {}

    def put(field: str, key: str, value: Any) -> None:
        try:
            validated_set(trial, key, value)
        except ConfigValueError as exc:
            errors[exc.key if exc.key in FIELDS else field] = exc
        except KeyError:
            errors[field] = ConfigValueError(field, "object")

    for key in ("language", "currency", "usd_rate", "hourly_rate", "idle_user_minutes", "idle_work_minutes", "share_name"):
        if key in values:
            put(key, key, _value(FIELDS[key], values[key]))
    sub_keys = [k for k in FIELDS if k.startswith("subscription.")]
    if any(k in values for k in sub_keys):
        sub = dict(trial.data.get("subscription") or {})
        for k in sub_keys:
            if k in values:
                sub[k.split(".", 1)[1]] = _value(FIELDS[k], values[k])
        put("subscription.currency", "subscription", sub)
    if "plan_limits.monthly_usd" in values:
        limits = dict(trial.data.get("plan_limits") or {})
        limit = _value("number", values["plan_limits.monthly_usd"])
        if limit is None:
            limits.pop("monthly_usd", None)
        else:
            limits["monthly_usd"] = limit
        put("plan_limits.monthly_usd", "plan_limits", limits)

    by_key = {p["key"]: p for p in project_rows}
    rows_in = form.get("projects") if isinstance(form.get("projects"), list) else []
    posted = [p for p in rows_in if isinstance(p, dict) and isinstance(p.get("key"), str) and p["key"] in by_key]
    if posted:
        touched = [by_key[p["key"]] for p in posted]

        def mine(entry: Any) -> bool:
            return any(setting_matches(entry, p["key"], p["path"]) for p in touched)

        labels = {k: v for k, v in (trial.data.get("project_labels") or {}).items() if not mine(k)}
        hidden = [h for h in (trial.data.get("hidden_projects") or []) if not mine(h)]
        for p in posted:
            text = str(p.get("label") or "").strip()
            if text:
                labels[p["key"]] = text
            if p.get("hidden"):
                hidden.append(p["key"])
        put("projects", "project_labels", labels)
        put("projects", "hidden_projects", hidden)

    if not errors:
        config.data = trial.data
    return errors


def error_texts(errors: dict[str, ConfigValueError], tr: Translator) -> dict[str, str]:
    return {field: tr.t(f"config.reason.{exc.reason}", **exc.params) for field, exc in errors.items()}


def render(config: Config, project_rows: list[dict[str, Any]], lang: str, meta: dict[str, Any]) -> str:
    template = (ASSETS / "settings.html").read_text(encoding="utf-8")
    css = (ASSETS / "report.css").read_text(encoding="utf-8") + "\n" + (ASSETS / "settings.css").read_text(encoding="utf-8")
    js = "\n".join((ASSETS / name).read_text(encoding="utf-8") for name in SCRIPTS)
    data = {"meta": {"lang": lang, "version": __version__, **meta}, **state(config, project_rows)}
    parts = {
        "/*@@CSS@@*/": css,
        "/*@@JS@@*/": js.replace("</script", "<\\/script"),
        "@@LANG@@": lang,
        "@@I18N@@": embed_json(page_texts()),
        "@@DATA@@": embed_json(data),
    }
    for marker, value in parts.items():
        if template.count(marker) != 1:
            raise ValueError(f"settings template: marker {marker} must appear exactly once")
        template = template.replace(marker, value, 1)
    return template

