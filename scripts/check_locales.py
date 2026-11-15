"""P8.3: check that every locale file matches en.json (keys, placeholders, valid JSON).

Usage: python scripts/check_locales.py [--dir <locales>] [lang ...]
Prints only key names and file names, never values. Exit code 1 on any problem.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "src" / "tokenometer" / "locales"
PLACEHOLDER = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")  # {name}; JSON examples like {"a": 1} are text
BACKTICK = re.compile(r"`[^`]*`")


def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("not a flat object of strings")
    return data


def check(directory: Path, langs: list[str] | None = None) -> list[str]:
    """Return problem lines ("<lang>: <what> <key>"); empty list = all good."""
    problems: list[str] = []
    try:
        en = load(directory / "en.json")
    except (OSError, ValueError) as exc:
        return [f"en: unreadable ({type(exc).__name__})"]
    files = sorted(directory.glob("*.json"))
    for path in files:
        lang = path.stem
        if lang == "en" or (langs and lang not in langs):
            continue
        try:
            data = load(path)
        except (OSError, ValueError) as exc:
            problems.append(f"{lang}: invalid file ({type(exc).__name__})")
            continue
        problems += [f"{lang}: missing {k}" for k in en if k not in data]
        problems += [f"{lang}: extra {k}" for k in data if k not in en]
        for key, text in en.items():
            other = data.get(key)
            if other is None:
                continue
            if sorted(PLACEHOLDER.findall(text)) != sorted(PLACEHOLDER.findall(other)):
                problems.append(f"{lang}: placeholders {key}")
            if len(BACKTICK.findall(text)) != len(BACKTICK.findall(other)):
                problems.append(f"{lang}: backticks {key}")
            if not other.strip() and text.strip():
                problems.append(f"{lang}: empty {key}")
        if not data.get("_language_name", "").strip():
            problems.append(f"{lang}: missing _language_name")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument("langs", nargs="*")
    args = ap.parse_args(argv)
    problems = check(args.dir, args.langs or None)
    for line in problems:
        print(line)
    count = len([p for p in args.dir.glob("*.json")])
    print(f"{count} locale files checked, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
