"""User-facing text and number formatting (E-14).

Texts live in locales/<lang>.json as flat "dotted.key": "text with {placeholders}".
Missing keys fall back to English, then to the key itself, so a gap is visible but harmless.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
FALLBACK = "en"

# Thousands separator, decimal separator per language.
_NBSP = "\u202f"
_NUMBER_STYLE = {
    "en": (",", "."), "de": (".", ","), "es": (".", ","), "pt": (".", ","), "it": (".", ","), "nl": (".", ","),
    "tr": (".", ","), "id": (".", ","), "vi": (".", ","), "fr": (_NBSP, ","), "ru": (_NBSP, ","),
    "uk": (_NBSP, ","), "pl": (_NBSP, ","),
}
# languages that write the currency symbol after the amount (mirrors report.js SYMBOL_AFTER)
SYMBOL_AFTER = frozenset("de fr es it pt ru uk pl vi tr id nl ar ur".split())
# written right to left (P8.2)
RTL_LANGUAGES = frozenset({"ar", "ur"})


@lru_cache(maxsize=None)
def _load(lang: str) -> dict[str, str]:
    path = LOCALES_DIR / f"{lang}.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def available_languages() -> list[str]:
    return sorted(p.stem for p in LOCALES_DIR.glob("*.json"))


class Translator:
    def __init__(self, lang: str):
        self.lang = lang if (LOCALES_DIR / f"{lang}.json").exists() else FALLBACK

    def t(self, key: str, /, **values) -> str:  # positional-only: placeholders may be called "key"
        text = _load(self.lang).get(key) or _load(FALLBACK).get(key) or key
        return text.format(**values) if values else text

    def number(self, value: float | int, decimals: int = 0) -> str:
        thousands, decimal = _NUMBER_STYLE.get(self.lang, _NUMBER_STYLE[FALLBACK])
        text = f"{value:,.{decimals}f}"
        return text.replace(",", "\0").replace(".", decimal).replace("\0", thousands)

    def compact(self, value: float | int) -> str:
        """Short token counts: 1.2 M, 34.5 k (decimal separator per language)."""
        units = ((1e3, "k"), (1e6, "M"), (1e9, "G"))
        for i in range(len(units) - 1, -1, -1):
            limit, suffix = units[i]
            if abs(value) >= limit:
                # 999,950 rounds to "1,000.0 k": show the next unit instead ("1.0 M"; session 11)
                if i + 1 < len(units) and abs(round(value / limit, 1)) >= 1000:
                    limit, suffix = units[i + 1]
                return f"{self.number(value / limit, 1)} {suffix}"
        if abs(round(value)) >= 1000:  # 999.6 -> "1.0 k", not "1,000"
            return f"{self.number(value / 1e3, 1)} k"
        return self.number(value)

    def money(self, usd: float | None, currency: str = "USD", rate: float = 1.0) -> str:
        if usd is None:
            return self.t("cost.no_price")
        amount = self.number(usd * rate, 2)
        symbol = {"USD": "$", "EUR": "€"}.get(currency, currency)
        return f"{amount} {symbol}" if self.lang in SYMBOL_AFTER else f"{symbol}{amount}"

    def date(self, d) -> str:
        return d.strftime("%d.%m.%Y") if self.lang == "de" else d.isoformat()

    def datetime(self, dt) -> str:
        return dt.strftime("%d.%m.%Y %H:%M") if self.lang == "de" else dt.strftime("%Y-%m-%d %H:%M")

    def duration(self, seconds: float) -> str:
        minutes = int(round(seconds / 60))
        hours, minutes = divmod(minutes, 60)
        return f"{self.number(hours)} h {minutes:02d} min" if hours else f"{minutes} min"
