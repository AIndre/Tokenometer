# Tokenometer (working title)

> **Not affiliated with Anthropic.** This is an independent, community project. "Claude" is a trademark of Anthropic, PBC.

Local, private usage analytics for **Claude Code, Cowork and Chat**: tokens, **estimated** cost, active time, model and effort — per project, session, day, week and month. Free and open source (MIT). Everything runs on your computer; nothing is uploaded.

German version: [README.de.md](README.de.md)

## What you get

- Command line tables (`daily`, `weekly`, `monthly`, `projects`, `sessions`, `models`) and `--json` for scripts
- A self-contained **HTML report** with filters, charts and dark mode; an optional local web app (`start`) with a settings page
- Exports: XLSX, CSV, JSON, Markdown, PDF, and a PNG "share card" (optionally anonymous)
- Optional tray icon with a plan-usage warning, autostart on Windows, and a daily database backup
- 20 interface languages, including right-to-left (Arabic, Urdu)

## Install

Python 3.10 or newer. The core uses only the standard library.

```
pip install tokenometer              # or:  uv tool install tokenometer
pip install "tokenometer[tray]"      # optional: tray icon (pystray, Pillow)
```

> Until the first release, install from a source checkout: `pip install .` (or `pip install -e .` for development).

First run:

```
tokenometer ingest         # read your Claude Code logs (read-only) into the local database
tokenometer report --open  # build the HTML report and open it
tokenometer doctor         # self-check: sources found, database, backup
```

**Double-click start (Windows):** The installation creates `tokenometer-start.exe` in your Python `Scripts` folder. Double-click it: the tray icon appears and the report opens, without a console window. Without the tray extra it opens the static report.

## Where your data lives

The database, settings and exports are stored in your user data folder (Windows `%LOCALAPPDATA%\Tokenometer`, macOS `~/Library/Application Support/Tokenometer`, Linux `~/.local/share/tokenometer`). Set `TOKENOMETER_HOME` or pass `--home <folder>` to put them elsewhere.

## Privacy

- Nothing leaves your computer. The tool makes no network requests with your data. The local server (`start`) listens on `127.0.0.1` only and uses a random key in the URL.
- It reads **counts, times, model names and field names** — never the content of your conversations. Chat exports are read for counts only.
- Your sources (`~/.claude`, the Claude desktop app folders) are only ever opened read-only.
- The "anonymous" mode in exports and share cards replaces project names with "Project A, B, …".

## Turn the backup on

Claude Code deletes old logs after a while. **Your Tokenometer database may become the only complete copy of your usage history — so switch the backup on.**

Windows (one time, no administrator rights needed):

```
tokenometer backup --schedule on --target "<folder on another drive or NAS>"
```

This creates a Windows scheduled task that checks hourly and backs up every 24 hours (keeps the newest 14). `tokenometer doctor` shows "Backup: newest from …". On macOS/Linux there is no built-in scheduler yet: run `tokenometer backup --target <folder> --if-due` from cron or launchd. See [docs/sicherung.md](docs/sicherung.md) (German).

## Costs are estimates

All costs are **estimated** API-equivalent values computed from token counts and a price table. They are not an invoice and do not reflect your subscription. If a source is missing, the tool says "not measurable" instead of guessing. Chat token counts are estimated from character counts (default 1.8 characters per token, configurable; calibrate with `scripts/calibrate_chat_factor.py`) and are marked with "≈". Claude Code compactions, whose request is not in the log, are also counted as an estimate with "≈" (setting `estimate_compactions`).

## Machine-translated languages

German and English are maintained by the author. The other 18 languages (zh, hi, es, ar, pt, ru, ja, ko, fr, tr, it, id, bn, ur, vi, pl, nl, uk) were **machine-translated** and have not been reviewed by native speakers. "(MT)" in the language list marks them. Corrections are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

[Report](docs/bericht.md) · [Exports](docs/export.md) · [Chat import](docs/chat-import.md) · [Backup](docs/sicherung.md) · [Tray](docs/tray.md) · [Plug-ins](docs/plugins.md) — most project docs are in German. Demo report with invented data: `docs/demo/demo-bericht.html`.

## Contributing and license

[CONTRIBUTING.md](CONTRIBUTING.md) · [MIT License](LICENSE)
