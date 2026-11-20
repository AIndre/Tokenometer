# Tokenometer

> **Nicht mit Anthropic verbunden.** Unabhängiges Community-Projekt. „Claude“ ist eine Marke von Anthropic, PBC.

Lokale, private Nutzungsauswertung für **Claude Code, Cowork und Chat**: Token, **geschätzte** Kosten, aktive Dauer, Modell und Effort — pro Projekt, Sitzung, Tag, Woche und Monat. Kostenlos und quelloffen (MIT). Alles läuft auf deinem Rechner; nichts wird hochgeladen.

English version: [README.md](README.md)

## Was du bekommst

- Tabellen in der Kommandozeile (`daily`, `weekly`, `monthly`, `projects`, `sessions`, `models`) und `--json` für Skripte
- Ein eigenständiger **HTML-Bericht** mit Filtern, Diagrammen und dunklem Modus; optional eine lokale Web-Oberfläche (`start`) mit Einstellungsseite
- Exporte: XLSX, CSV, JSON, Markdown, PDF und eine PNG-„Teilen-Karte“ (auch anonym)
- Optional: Tray-Symbol mit Warnung bei hoher Plan-Auslastung, Autostart unter Windows, tägliche Datenbanksicherung
- 20 Oberflächensprachen, auch Rechts-nach-links (Arabisch, Urdu)

## Installation

Python 3.10 oder neuer. Der Kern braucht nur die Standardbibliothek.

```
pip install tokenometer              # oder:  uv tool install tokenometer
pip install "tokenometer[tray]"      # optional: Tray-Symbol (pystray, Pillow)
```

> Bis zur ersten Veröffentlichung aus dem Quellordner installieren: `pip install .` (zur Entwicklung `pip install -e .`).

Erster Lauf:

```
tokenometer ingest         # Claude-Code-Protokolle lesen (nur lesend) und in die Datenbank übernehmen
tokenometer report --open  # HTML-Bericht erzeugen und öffnen
tokenometer doctor         # Selbstprüfung: gefundene Quellen, Datenbank, Sicherung
```

**Doppelklick-Start (Windows):** Die Installation legt `tokenometer-start.exe` im `Scripts`-Ordner von Python an. Doppelklick: Das Tray-Symbol erscheint und der Bericht öffnet sich, ohne Konsolenfenster. Ohne das Tray-Paket öffnet sich der statische Bericht.

## Wo deine Daten liegen

Datenbank, Einstellungen und Exporte liegen im Benutzer-Datenordner (Windows `%LOCALAPPDATA%\Tokenometer`, macOS `~/Library/Application Support/Tokenometer`, Linux `~/.local/share/tokenometer`). Mit `TOKENOMETER_HOME` oder `--home <Ordner>` legst du sie woanders ab.

## Datenschutz

- Nichts verlässt deinen Rechner. Das Tool schickt keine deiner Daten über das Netz. Der lokale Server (`start`) hört nur auf `127.0.0.1` und nutzt einen Zufallsschlüssel in der Adresse.
- Gelesen werden **Zählwerte, Zeiten, Modellnamen und Feldnamen** — nie der Inhalt deiner Gespräche. Chat-Exporte werden nur für Zählwerte ausgewertet.
- Deine Quellen (`~/.claude`, Ordner der Claude-Desktop-App) werden ausschließlich lesend geöffnet.
- Der Modus „anonym“ in Exporten und Teilen-Karten ersetzt Projektnamen durch „Projekt A, B, …“.

## Die Sicherung muss eingeschaltet sein

Claude Code löscht alte Protokolle nach einiger Zeit. **Deine Tokenometer-Datenbank kann damit die einzige vollständige Kopie deiner Nutzungsgeschichte werden — schalte die Sicherung deshalb ein.**

Windows (einmalig, ohne Administratorrechte):

```
tokenometer backup --schedule on --target "<Ordner auf anderem Laufwerk oder NAS>"
```

Das legt eine geplante Windows-Aufgabe an, die stündlich prüft und alle 24 Stunden sichert (die neuesten 14 bleiben). `tokenometer doctor` zeigt „Sicherung: neueste vom …“. Unter macOS/Linux gibt es noch keinen eingebauten Zeitplan: `tokenometer backup --target <Ordner> --if-due` aus cron oder launchd aufrufen. Siehe [docs/sicherung.md](docs/sicherung.md).

## Kosten sind geschätzt

Alle Kosten sind **geschätzte** API-Gegenwerte aus Token-Zahlen und einer Preistabelle. Sie sind keine Rechnung und bilden dein Abo nicht ab. Fehlt eine Quelle, steht dort „nicht messbar“, nie ein geratener Wert. Token im Chat werden aus der Zeichenzahl geschätzt (Standard 1,8 Zeichen je Token, einstellbar; eigenen Wert mit `scripts/calibrate_chat_factor.py` messen) und mit „≈“ gekennzeichnet. Komprimierungen in Claude Code, deren Anfrage nicht im Protokoll steht, zählen ebenfalls geschätzt mit „≈“ (Einstellung `estimate_compactions`).

## Maschinell übersetzte Sprachen

Deutsch und Englisch pflegt der Autor. Die übrigen 18 Sprachen (zh, hi, es, ar, pt, ru, ja, ko, fr, tr, it, id, bn, ur, vi, pl, nl, uk) sind **maschinell übersetzt** und von keinem Muttersprachler gelesen. In der Sprachauswahl steht dafür „(MT)“. Korrekturen sind willkommen — siehe [CONTRIBUTING.md](CONTRIBUTING.md).

## Dokumentation

[Bericht](docs/bericht.md) · [Exporte](docs/export.md) · [Chat-Import](docs/chat-import.md) · [Sicherung](docs/sicherung.md) · [Tray](docs/tray.md) · [Plug-ins](docs/plugins.md). Demo-Bericht mit erfundenen Daten: `docs/demo/demo-bericht.html`.

## Mitmachen und Lizenz

[CONTRIBUTING.md](CONTRIBUTING.md) · [MIT-Lizenz](LICENSE)
