# Effort-Notiz — Format und Vorlage (P3.1, P3.4)

Stand: 05.11.2026.

## Wozu

Claude Code schreibt den Effort seit Version 2.1.222 selbst ins Protokoll (Stufe `log`, auf
den Prüfdaten 99,6 % aller Antworten). Für ältere Protokolle, für Antworten ohne diese Angabe und
für andere Werkzeuge gibt es weitere Stufen. Die erste Stufe mit einem Wert gewinnt:

| Stufe | Herkunft (`effort_source`) | Quelle |
|---|---|---|
| 1 | `log` | Protokollzeile (`effort`, `perTurnEffort`, `api-request` über `requestRef`) |
| 2 | `note` | zuerst der Effort, mit dem eine Code-Sitzung in der Desktop-App gestartet wurde (`claude-code-sessions`, seit S6, P6.6; Modell muss passen), danach Effort-Notizen im Projektordner (diese Datei beschreibt sie) |
| 3 | `config` | `project_effort` in der Tokenometer-Konfiguration |
| 4 | `default` | `effortLevel` aus Claude Codes `settings.json`, nur wenn das Modell passt — Anzeige „vermutet“ |
| 5 | `unknown` | sonst |

Stufen 2–5 gelten nur für Claude-Code-Antworten (Kategorie `code`). Cowork behält, was seine
Quelle liefert (Protokoll oder `effortOverride` aus den Sitzungsdaten = `note`).

**Angewandt beim Auswerten, nicht beim Einlesen.** Die Datenbank speichert nur Stufe 1 (und die
Cowork-Angabe). Stufen 2–5 rechnet jede Auswertung neu aus — eine neue Notiz oder ein geändertes
`project_effort` wirkt deshalb sofort, ohne neu einzulesen. Filter `--effort` und die Anteile je
Herkunft (`models`, `project`) verwenden die aufgelösten Werte.

## Stufe 2: Notizen

Gelesen werden im Projektordner (Pfad aus der Projektzuordnung) und in jedem Worktree
darunter (`.claude/worktrees/*/`) drei Dateien — nur lesend, nur die genannten Felder:

### a) `.claude/tokenometer-effort.jsonl` — die eigene Notizdatei

Eine JSON-Zeile je Notiz, UTF-8 (ein BOM am Dateianfang wird toleriert):

```json
{"ts": "2026-11-05T21:00:00.000Z", "model": "opus", "effort": "high", "by": "my-script"}
```

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `ts` | ja | Zeitpunkt, ab dem die Notiz gilt. ISO 8601 **mit** Zone (`Z` oder `+01:00`); ohne Zone wird die Zeile ignoriert (nicht geraten). |
| `effort` | ja | `low`, `medium`, `high`, `xhigh` oder `max`; andere Werte → Zeile ignoriert |
| `model` | nein | Alias (`opus`, `sonnet`, `fable`, `haiku`) oder volle Kennung (`claude-opus-5-5`); Anhang wie `[1m]` wird entfernt. Fehlt es, gilt die Notiz für jedes Modell. |
| `by` | nein | wer die Notiz geschrieben hat (nur zur Anzeige/Fehlersuche) |

Kaputte Zeilen werden übersprungen. Die Datei wird nur angehängt, nie umgeschrieben.

### b) `.claude/uebergabe/log.jsonl` — Protokoll der Sitzungskette

Nur Zeilen mit `"ereignis": "gestartet"`; verwendet werden `zeit`, `modell`, `effort`. Alle
anderen Felder (z. B. `ausgabe`, `grund`) werden nicht ausgewertet. Herkunft `by` = `sitzungskette`.

### c) `.claude/next-session.json` — wartende Übergabe

Verwendet werden `modell` und `effort`; als Zeitpunkt gilt die Änderungszeit der Datei (die Datei
selbst hat keine Zeit). Das Feld `prompt` wird nie gelesen oder ausgewertet (R-DS-1).
Herkunft `by` = `next-session`.

### Zuordnung

Für eine Antwort ohne Stufe 1 gilt **die jüngste Notiz mit `ts` ≤ Zeitpunkt der Antwort**.
Passt deren Modell nicht zum Modell der Antwort (z. B. Notiz `opus`, Antwort von einem
Haiku-Subagenten), liefert Stufe 2 nichts, und es geht mit Stufe 3 weiter. Ältere Notizen werden
dann **nicht** herangezogen — sie sind durch die jüngere überholt.

## Stufe 3: `project_effort`

```powershell
tokenometer config set project_effort.3.1_web-shop high
tokenometer config set project_effort.3.1_web-shop '{"effort": "max", "model": "opus"}'
tokenometer config set project_effort.3.1_web-shop null      # Eintrag entfernen
```

Schlüssel: Ordnername, Ordnerpfad oder Projektschlüssel (Groß-/Kleinschreibung egal). Nach
`project_effort.` zählt der ganze Rest als ein Name (Projektnamen enthalten Punkte). Wert: Stufe als
Text (gilt für jedes Modell) oder Objekt mit `effort` und optional `model`. Ungültige Werte lehnt
`config set` ab.

## Stufe 4: Claude Codes `settings.json` (vermutet)

Gelesen (nur lesend) wird `settings.json` im Claude-Ordner (`CLAUDE_CONFIG_DIR`, sonst
`~/.claude`), und nur `model`, `effortLevel` und `modelSettings.<modell>.effortLevel`:

1. Gibt es `modelSettings` für genau das Modell der Antwort, gilt dessen `effortLevel`.
2. Sonst gilt das globale `effortLevel`, wenn das globale `model` zur Antwort passt
   (`opus` passt zu `claude-opus-4-7` und `claude-opus-5-5`; `default` passt zu nichts).
3. Sonst keine Angabe.

Weil die Datei den **heutigen** Stand zeigt und alte Antworten damit nur geschätzt werden, heißt
diese Herkunft in allen Ausgaben „vermutet“.

## Messung auf echten Daten (A3.2, 05.11.2026)

Prüfbestand (114.741 Anfragen, Claude Code, echte Protokolle eines Windows-PCs) mit der dazugehörigen `settings.json`:

| Herkunft | Anfragen | Anteil |
|---|---:|---:|
| Protokoll | 114.272 | 99,59 % |
| vermutet (settings.json) | 409 | 0,36 % |
| unbekannt | 60 | 0,05 % |
| Notiz | 0 | 0 % |
| Einstellung | 0 | 0 % |

Die 469 Antworten ohne Protokollangabe stammen alle aus Mai bis Juli 2026 (Claude Code 2.1.138,
2.1.156, 2.1.205): 409 × `claude-opus-4-7` (globales `model: opus` passt → `high`, vermutet),
60 × `claude-fable-5` (in `modelSettings` steht nur `claude-fable-5-1` → unbekannt). Notizen der
Sitzungskette gibt es auf diesen Daten erst ab 08.10.2026; zu dieser Zeit protokolliert Claude Code
den Effort längst selbst, deshalb greift Stufe 2 auf diesen Daten nie.

## Vorlage für eigene Projektanweisungen (P3.4)

Wer Claude Code mit eigenen Anweisungen (z. B. in `CLAUDE.md` oder einem Skill) arbeiten lässt, kann
dort einen Absatz wie diesen ergänzen:

> **Effort-Notiz.** Zu Beginn jeder Runde hängt Claude eine Zeile an
> `<Projekt>/.claude/tokenometer-effort.jsonl` an, mit Modell und Effort dieser Runde — im Worktree
> ebenso wie im Hauptordner; die Datei wird nie umgeschrieben. PowerShell (Windows):
>
> ```powershell
> New-Item -ItemType Directory -Force .claude | Out-Null
> Add-Content -Path .claude\tokenometer-effort.jsonl -Encoding utf8 -Value (@{ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ"); model = "opus"; effort = "high"; by = "my-script"} | ConvertTo-Json -Compress)
> ```
>
> Bash (macOS/Linux/Git Bash):
>
> ```bash
> mkdir -p .claude && printf '{"ts":"%s","model":"opus","effort":"high","by":"my-script"}\n' "$(date -u +%Y-%m-%dT%H:%M:%S.000Z)" >> .claude/tokenometer-effort.jsonl
> ```
>
> `model` und `effort` sind die Werte, mit denen die Runde läuft (bei der Sitzungskette dieselben
> wie in `next-session.json`). Tokenometer nutzt die Notiz nur für Antworten, deren Protokoll keinen
> Effort enthält.

Beide Befehle sind am 05.11.2026 in einem Testordner ausgeführt und von `read_notes` gelesen worden.
