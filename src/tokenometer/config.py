"""User configuration (Pflichtenheft §5).

Stored as JSON. Missing keys fall back to defaults; unknown keys are kept untouched so
newer versions do not lose settings written by older ones (and vice versa).
"""

from __future__ import annotations

import copy
import json
import locale
import math
import re
from datetime import date
from pathlib import Path
from typing import Any

from tokenometer import paths

LITELLM_PRICES_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
)

DEFAULTS: dict[str, Any] = {
    "language": None,  # None = system language, resolved by resolve_language()
    "idle_user_minutes": 5,  # gap after a finished turn (Claude waits for the human)
    "idle_work_minutes": 15,  # gap while Claude or a tool is working
    "timezone": None,  # None = system timezone
    "week_start": "monday",
    "currency": "USD",
    "usd_rate": 1.0,
    "subscription": {"plan": None, "monthly_price": None, "currency": "USD", "since": None},
    "hourly_rate": None,
    "plan_limits": {},
    "sources": {
        "claude_code": {"enabled": True, "paths": []},
        "cowork_local": {"enabled": True, "paths": []},
        "plan_usage": {"enabled": True, "paths": []},
    },
    # measured S7 (P6.5, scripts/calibrate_chat_factor.py): 1.78 characters per output token on 37,686
    # Claude Code/Cowork answers, weighted with the chat mix; was a rule of thumb of 3.5 (final, Frage 19: re-measure now and then with --since)
    "chat_chars_per_token": 1.8,
    "chat_idle_threshold_minutes": 15,
    # Frage 30 (S17): Claude Code compactions are billed but not logged; count them as estimated usage rows
    # (cache read = context before, 5,000 output). False = only the doctor note (§6.1a).
    "estimate_compactions": True,
    "project_labels": {},
    "project_effort": {},
    "hidden_projects": [],
    "store_titles": False,
    "prices": {"auto_update": True, "url": LITELLM_PRICES_URL, "max_age_hours": 24},
    "backup": {"enabled": False, "target": None, "interval_hours": 24, "keep": 14},
    "tray": {"refresh_minutes": 5},  # P7.2 (S7)
    "notify": {"enabled": True, "five_hour_percent": 80, "seven_day_percent": 80},  # P7.4 (S7), plan utilization
    "anonymous_share": True,
    "share_name": None,  # pseudonym on a share card that is not anonymous (P5.4)
}

# P8.1: one locales/<code>.json per entry (scripts/check_locales.py keeps them complete)
SUPPORTED_LANGUAGES = ("de", "en", "zh", "hi", "es", "ar", "pt", "ru", "ja", "ko", "fr", "tr", "it", "id", "bn", "ur", "vi", "pl", "nl", "uk")


def _merge(defaults: dict[str, Any], stored: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(stored)
    for key, value in defaults.items():
        if key not in result:
            result[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(result[key], dict):
            result[key] = _merge(value, result[key])
    return result


class Config:
    def __init__(self, data: dict[str, Any], path: Path | None = None):
        self.data = data
        self.path = path
        self.problems: list[str] = []  # top-level keys of config.json that were invalid and replaced by defaults

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or paths.config_path()
        stored: dict[str, Any] = {}
        if path.exists():
            stored = json.loads(path.read_text(encoding="utf-8-sig"))  # tolerate a BOM (PowerShell 5.1)
            if not isinstance(stored, dict):
                raise ValueError(f"config file is not a JSON object: {path}")
        config = cls(_merge(DEFAULTS, stored), path)
        config._replace_invalid()
        return config

    def _replace_invalid(self) -> None:
        """A hand-edited config.json with a wrong type ({"timezone": 5}, {"prices": null}, "Infinity") used to
        crash every command with a traceback. Such entries now fall back to their default and are listed in
        `problems` (the CLI prints a warning). Unknown sub-keys are kept: they may come from a newer version."""
        for key, check in VALIDATORS.items():
            if key not in self.data:
                continue
            try:
                check(key, copy.deepcopy(self.data[key]))
            except ConfigValueError as exc:
                if exc.reason == "unknown_subkey":
                    continue
                self.data[key] = copy.deepcopy(DEFAULTS.get(key))
                self.problems.append(key)

    def save(self) -> None:
        if self.path is None:
            raise ValueError("config has no path")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, dotted: str) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KeyError(dotted)
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                raise KeyError(dotted)
        node[parts[-1]] = value

    def resolve_language(self) -> str:
        lang = self.data.get("language")
        if lang in SUPPORTED_LANGUAGES:
            return lang
        try:
            system = (locale.getlocale()[0] or "").lower()
        except ValueError:
            system = ""
        for code in SUPPORTED_LANGUAGES:
            # "de_DE", "de-DE", "de" or "German_Germany"; a bare prefix would take "estonian" for "es"
            if system == code or system.startswith((code + "_", code + "-")) or system.startswith(_WINDOWS_LOCALE_NAMES.get(code, "\0")):
                return code
        return "en"


# Windows reports locale names like "German_Germany".
_WINDOWS_LOCALE_NAMES = {
    "de": "german", "en": "english", "zh": "chinese", "hi": "hindi", "es": "spanish", "ar": "arabic",
    "pt": "portuguese", "ru": "russian", "ja": "japanese", "ko": "korean", "fr": "french", "tr": "turkish",
    "it": "italian", "id": "indonesian", "bn": "bengali", "ur": "urdu", "vi": "vietnamese", "pl": "polish",
    "nl": "dutch", "uk": "ukrainian",
}


# -- validation for `config set` (P3.2) ------------------------------------------------------
class ConfigValueError(ValueError):
    """Invalid value; `reason` is a locale key below config.reason.*, `params` fill it."""

    def __init__(self, key: str, reason: str, **params: Any):
        super().__init__(f"{key}: {reason}")
        self.key = key
        self.reason = reason
        self.params = params


_CURRENCY = re.compile(r"^[A-Z]{3}$")
_ZONE_NAME = re.compile(r"^[A-Za-z_]+(/[A-Za-z0-9_+\-]+)+$")
# per-project maps: the rest after the first dot is one entry name, because project
# names contain dots ("project_labels.3.1_web-shop"); value null removes the entry
PROJECT_MAPS = ("project_labels", "project_effort")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")  # same as models.EFFORT_LEVELS (no import cycle)


def _is_number(v: Any) -> bool:
    # finite only: Infinity in idle_*_minutes crashed every evaluation (timedelta overflow), NaN in usd_rate
    # made every amount NaN and the report's JSON unreadable (quality round, session 11)
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    try:
        return math.isfinite(v) and abs(v) < 1e15
    except OverflowError:  # int beyond float range
        return False


def _number(key: str, v: Any, *, minimum: float = 0, strict: bool = False, nullable: bool = False) -> Any:
    if v is None and nullable:
        return None
    if not _is_number(v) or (v <= minimum if strict else v < minimum):
        raise ConfigValueError(key, "positive_number" if strict else "non_negative_number")
    return v


def _currency(key: str, v: Any) -> str:
    if not isinstance(v, str) or not _CURRENCY.match(v.strip().upper()):
        raise ConfigValueError(key, "currency")
    return v.strip().upper()


def _bool(key: str, v: Any) -> bool:
    if not isinstance(v, bool):
        raise ConfigValueError(key, "boolean")
    return v


def _choice(key: str, v: Any, choices: tuple, nullable: bool = False) -> Any:
    if v is None and nullable:
        return None
    if v not in choices:
        raise ConfigValueError(key, "choice", choices=", ".join(str(c) for c in choices))
    return v


def _dict(key: str, v: Any, allowed: tuple[str, ...] | None = None) -> dict:
    if not isinstance(v, dict):
        raise ConfigValueError(key, "object")
    if allowed is not None:
        for k in v:
            if k not in allowed:
                raise ConfigValueError(f"{key}.{k}", "unknown_subkey", keys=", ".join(allowed))
    return v


def _subscription(key: str, v: Any) -> dict:
    v = dict(_dict(key, v, ("plan", "monthly_price", "currency", "since")))
    if v.get("plan") is not None and not isinstance(v["plan"], str):
        raise ConfigValueError(f"{key}.plan", "text")
    v["monthly_price"] = _number(f"{key}.monthly_price", v.get("monthly_price"), nullable=True)
    v["currency"] = _currency(f"{key}.currency", v.get("currency", "USD"))
    if v.get("since") is not None:
        try:
            date.fromisoformat(str(v["since"]))
        except ValueError:
            raise ConfigValueError(f"{key}.since", "date") from None
    return v


def _project_effort(key: str, v: Any) -> dict:
    for k, item in _dict(key, v).items():
        if isinstance(item, dict):
            _dict(f"{key}.{k}", item, ("effort", "model"))
            _choice(f"{key}.{k}.effort", item.get("effort"), EFFORT_LEVELS)
            if item.get("model") is not None and not isinstance(item["model"], str):
                raise ConfigValueError(f"{key}.{k}.model", "text")
        else:
            _choice(f"{key}.{k}", item, EFFORT_LEVELS)
    return v


def _labels(key: str, v: Any) -> dict:
    for k, item in _dict(key, v).items():
        if not isinstance(item, str) or not item.strip():
            raise ConfigValueError(f"{key}.{k}", "text")
    return v


def _string_list(key: str, v: Any) -> list:
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
        raise ConfigValueError(key, "text_list")
    return v


def _short_text(key: str, v: Any, limit: int = 40) -> Any:
    if v is None:
        return None
    if not isinstance(v, str) or len(v.strip()) > limit:
        raise ConfigValueError(key, "short_text", max=limit)
    return v.strip() or None


def _plan_limits(key: str, v: Any) -> dict:
    for k, item in _dict(key, v).items():
        _number(f"{key}.{k}", item)
    return v


def _timezone(key: str, v: Any) -> Any:
    if v is None:
        return None
    if not isinstance(v, str):
        raise ConfigValueError(key, "timezone")
    if v.upper() == "UTC":
        return "UTC"
    try:
        from zoneinfo import ZoneInfo, available_timezones

        ZoneInfo(v)
    except Exception:
        # Windows without the tzdata package has no zone database: accept the usual "Area/City"
        # form (the tool then falls back to the system zone, §6.9) instead of rejecting a valid name.
        try:
            have_db = bool(available_timezones())
        except Exception:
            have_db = False
        if have_db or not _ZONE_NAME.match(v):
            raise ConfigValueError(key, "timezone") from None
    return v


def _prices(key: str, v: Any) -> dict:
    v = _dict(key, v, ("auto_update", "url", "max_age_hours"))
    if "auto_update" in v:
        _bool(f"{key}.auto_update", v["auto_update"])
    if "max_age_hours" in v:
        _number(f"{key}.max_age_hours", v["max_age_hours"], strict=True)
    if "url" in v and not isinstance(v["url"], str):
        raise ConfigValueError(f"{key}.url", "text")
    return v


def _backup(key: str, v: Any) -> dict:
    """P7.1: enabled, target folder (text or null), interval in hours (> 0), keep (whole number >= 1)."""
    v = _dict(key, v, ("enabled", "target", "interval_hours", "keep"))
    if "enabled" in v:
        _bool(f"{key}.enabled", v["enabled"])
    if "target" in v and v["target"] is not None and (not isinstance(v["target"], str) or not v["target"].strip()):
        raise ConfigValueError(f"{key}.target", "text")
    if "interval_hours" in v:
        _number(f"{key}.interval_hours", v["interval_hours"], strict=True)
    if "keep" in v and (not isinstance(v["keep"], int) or isinstance(v["keep"], bool) or v["keep"] < 1):
        raise ConfigValueError(f"{key}.keep", "positive_number")
    return v


SOURCE_NAMES = ("claude_code", "cowork_local", "plan_usage")  # same as sources.KNOWN_SOURCES (no import cycle)


def _sources(key: str, v: Any) -> dict:
    """paths must be a list: `config set sources.claude_code.paths D:\\snap` stored the text, and the
    source then walked every character of it - one of them the drive root (session 11)."""
    v = _dict(key, v, SOURCE_NAMES)
    for name, item in v.items():
        item = _dict(f"{key}.{name}", item, ("enabled", "paths"))
        if "enabled" in item:
            _bool(f"{key}.{name}.enabled", item["enabled"])
        if "paths" in item:
            _string_list(f"{key}.{name}.paths", item["paths"])
    return v


def _tray(key: str, v: Any) -> dict:
    v = _dict(key, v, ("refresh_minutes",))
    if "refresh_minutes" in v:
        _number(f"{key}.refresh_minutes", v["refresh_minutes"], strict=True)
    return v


def _notify(key: str, v: Any) -> dict:
    """P7.4: thresholds in percent (0-100) or null = no notification for that window."""
    v = _dict(key, v, ("enabled", "five_hour_percent", "seven_day_percent"))
    if "enabled" in v:
        _bool(f"{key}.enabled", v["enabled"])
    for sub in ("five_hour_percent", "seven_day_percent"):
        if sub in v and v[sub] is not None:
            if not _is_number(v[sub]) or not 0 < v[sub] <= 100:
                raise ConfigValueError(f"{key}.{sub}", "percent")
    return v


VALIDATORS = {
    "language": lambda k, v: _choice(k, v, SUPPORTED_LANGUAGES, nullable=True),
    "idle_user_minutes": lambda k, v: _number(k, v, strict=True),
    "idle_work_minutes": lambda k, v: _number(k, v, strict=True),
    "timezone": _timezone,
    "week_start": lambda k, v: _choice(k, v, ("monday", "sunday")),
    "currency": _currency,
    "usd_rate": lambda k, v: _number(k, v, strict=True),
    "subscription": _subscription,
    "hourly_rate": lambda k, v: _number(k, v, nullable=True),
    "plan_limits": _plan_limits,
    "sources": _sources,
    "chat_chars_per_token": lambda k, v: _number(k, v, strict=True),
    "chat_idle_threshold_minutes": lambda k, v: _number(k, v, strict=True),
    "estimate_compactions": _bool,
    "project_labels": _labels,
    "project_effort": _project_effort,
    "hidden_projects": _string_list,
    "store_titles": _bool,
    "anonymous_share": _bool,
    "share_name": _short_text,
    "prices": _prices,
    "backup": _backup,
    "tray": _tray,
    "notify": _notify,
}


def validated_set(config: Config, dotted: str, value: Any) -> Any:
    """Set `dotted` = value after checking the whole top-level entry it belongs to.

    Raises KeyError for unknown top-level keys and ConfigValueError for bad values; the config
    is unchanged in both cases. Returns the stored top-level value.
    """
    top = dotted.split(".", 1)[0]
    if top not in DEFAULTS:
        raise KeyError(dotted)
    trial = Config(copy.deepcopy(config.data), config.path)
    if top in PROJECT_MAPS and "." in dotted:
        entry = dotted.split(".", 1)[1]
        mapping = trial.data.get(top)
        mapping = dict(mapping) if isinstance(mapping, dict) else {}
        if value is None:
            mapping.pop(entry, None)
        else:
            mapping[entry] = value
        trial.data[top] = mapping
    else:
        trial.set(dotted, value)
    checker = VALIDATORS.get(top)
    if checker is not None:
        trial.data[top] = checker(top, trial.data[top])
    config.data = trial.data
    return config.data[top]
