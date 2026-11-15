# Plug-ins: neue Datenquellen (Stand: Sitzung 8)

Eine **Quelle** liest Rohdateien und macht daraus normalisierte Datensätze. Das Protokoll steht in
`src/tokenometer/sources/base.py` (E-13):

```python
class Source(Protocol):
    name: str        # z. B. "claude_code"
    category: str    # Standardkategorie der Datensätze
    def discover(self) -> Iterator[SourceFile]: ...
    def read(self, file: SourceFile, offset: int) -> ReadResult: ...
```

## Regeln

- Quellen öffnen ihre Eingaben **nur lesend** und liefern **nie Gesprächsinhalt** (R-DS-1, R-NF-5):
  nur Zählwerte, Zeiten, Modellnamen, Feldnamen.
- `read` ist wieder aufsetzbar: `offset` ist die Byte-Position, bis zu der die Datei schon verarbeitet wurde;
  `ReadResult.new_offset` meldet, wie weit jetzt gelesen wurde. Kaputte Zeilen zählen in `broken_lines`,
  sie brechen den Lauf nicht ab.
- Fehlt eine Messgröße, bleibt sie leer („nicht messbar"). Nichts erfinden.
- Kosten werden nie von der Quelle berechnet; das macht `pricing/` und sie heißen immer „geschätzt".

## Bestehende Quellen als Vorlage

| Datei | Quelle |
|---|---|
| `sources/claude_code.py` (+ `claude_jsonl.py`) | Claude-Code-Protokolle (JSONL) |
| `sources/cowork_local.py` | Cowork, lokal |
| `sources/plan_usage.py` | Plan-Auslastung |
| `sources/chat_export.py` | claude.ai-Export (nur Zählwerte) |

## Eine Quelle hinzufügen

1. Klasse in `src/tokenometer/sources/<name>.py` nach dem Protokoll schreiben.
2. In `src/tokenometer/sources/__init__.py` in `KNOWN_SOURCES` und `IMPLEMENTED_SOURCES` eintragen und in
   `make_source` aus `config.sources.<name>` erzeugen.
3. Tests mit synthetischen Dateien (Vorbild `tests/fixture_builder.py`), Erwartungswerte von Hand ausrechnen.
4. Doku für die Quelle in `docs/` und Eintrag im Pflichtenheft.

**Ehrlich zum Stand:** Ein Laden fremder Plug-ins zur Laufzeit (z. B. über Entry Points) gibt es noch nicht;
Quellen werden im Quellbaum eingetragen. Ob das nötig wird, entscheidet sich nach Phase 9.
