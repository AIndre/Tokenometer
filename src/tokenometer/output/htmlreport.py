"""Static HTML report: one file with the aggregate and the texts embedded (Pflichtenheft §8, P4.3, P4.6).

The page code lives in output/report/ (template, CSS, JS). Nothing is loaded from the network.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tokenometer import __version__
from tokenometer.i18n import LOCALES_DIR

ASSETS = Path(__file__).resolve().parent / "report"
SCRIPTS = ("model.js", "charts.js", "divider.js", "flags.js", "share.js", "report.js")
# locale keys the page needs (everything else stays out of the file)
KEY_PREFIXES = ("report.", "category.", "effort.", "effort_source.", "light.", "prices.source.")
KEYS = ("project.none", "cost.no_price", "_language_name")


def page_texts() -> dict[str, dict[str, str]]:
    out = {}
    for path in sorted(LOCALES_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        out[path.stem] = {k: v for k, v in data.items() if k.startswith(KEY_PREFIXES) or k in KEYS}
    return out


def embed_json(obj: Any) -> str:
    """JSON that is safe inside <script type="application/json">: no '<' can close the tag."""
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")


def render(aggregate: dict[str, Any], lang: str) -> str:
    template = (ASSETS / "template.html").read_text(encoding="utf-8")
    css = (ASSETS / "report.css").read_text(encoding="utf-8")
    js = "\n".join((ASSETS / name).read_text(encoding="utf-8") for name in SCRIPTS)
    parts = {
        "/*@@CSS@@*/": css,
        "/*@@JS@@*/": js.replace("</script", "<\\/script"),
        "@@LANG@@": lang,
        "@@VERSION@@": __version__,
        "@@I18N@@": embed_json(page_texts()),
        "@@DATA@@": embed_json(aggregate),  # last: the data never passes through another replace
    }
    for marker, value in parts.items():
        if template.count(marker) != 1:
            raise ValueError(f"report template: marker {marker} must appear exactly once")
        template = template.replace(marker, value, 1)
    return template


def extract_data(html: str) -> dict[str, Any]:
    """The embedded aggregate of a written report (tests, A4.2)."""
    start_tag = '<script type="application/json" id="tokenometer-data">'
    start = html.index(start_tag) + len(start_tag)
    end = html.index("</script>", start)
    return json.loads(html[start:end])
