# Contributing

Thank you for helping. The project name is a working title (see the project's open question 1).

## Ground rules

- **Core = Python standard library only.** A new runtime dependency needs a written reason first.
- **No conversation content.** Code reads, stores and prints only counts, times, model names and field names (R-DS-1). Tests must not print message text.
- **Sources are read-only.** Never write to `~/.claude` or any other input.
- **Costs are always "estimated"**, missing data is "not measurable", never a guess presented as fact.
- Identifiers, commands and code comments in English; user-facing text lives in `src/tokenometer/locales/*.json`.

## Setup and tests

```
pip install -e .
python -m unittest discover -s tests -t .
python scripts/check_locales.py
```

The tests redirect `LOCALAPPDATA`, `APPDATA` and `CLAUDE_CONFIG_DIR`; they never touch real data.

## Adding or improving a language (P8)

1. Copy `src/tokenometer/locales/en.json` to `<code>.json` (ISO 639-1, lowercase) and translate the values.
   Keep the keys, their order, `{placeholders}` and Markdown `` `backticks` `` unchanged. Set `_language_name` to the language's own name.
2. Append the code to `SUPPORTED_LANGUAGES` in `src/tokenometer/config.py` (and to `_WINDOWS_LOCALE_NAMES`).
3. Add a flag to `src/tokenometer/output/report/flags.js`. Right-to-left languages also go into `TokenRTL` there and `RTL_LANGUAGES` in `i18n.py`.
4. Run `python scripts/check_locales.py` (prints key names only) and the tests.

Do not reformat existing locale files; add new keys as a block before the closing brace (UTF-8, LF, no BOM).

## Plug-ins (sources)

See `docs/plugins.md`.

## Commits

Describe what changed and why; mention the requirement IDs (P/A/R/E numbers) when you know them.

## License

By contributing you agree that your contribution is licensed under the MIT License (`LICENSE`).
