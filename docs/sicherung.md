# Sicherung der Datenbank (P7.1)

Die Datenbank behält Verbrauch, den Claude Code nach einiger Zeit aus seinen eigenen Protokollen löscht. Sie ist
damit die einzige vollständige Kopie deiner Nutzungsgeschichte – deshalb sollte die Sicherung eingeschaltet sein.

## Einmal einschalten (Windows)

```powershell
python -m tokenometer backup --schedule on --target "Z:\backups\tokenometer"
```

Das legt in der Windows-Aufgabenplanung die Aufgabe **Tokenometer\Sicherung** an (für deinen Benutzer, ohne
Administratorrechte). Sie startet stündlich, sichert aber nur, wenn die letzte Sicherung älter als
`backup.interval_hours` (Standard 24) ist. So wird eine verpasste Sicherung nachgeholt, sobald der PC wieder läuft.
Die Aufgabe läuft nur, solange du angemeldet bist, und braucht kein Tray-Programm. Gestartet wird `pythonw.exe` (kein
Fenster) mit dem kleinen Startskript `backup-task.pyw` im Datenordner.

## Weitere Befehle

```powershell
python -m tokenometer backup                      # jetzt sichern (Ziel aus backup.target oder --target)
python -m tokenometer backup --list               # vorhandene Sicherungen
python -m tokenometer backup --schedule status    # ist die Aufgabe da?
python -m tokenometer backup --schedule off       # Aufgabe und Startskript entfernen
python -m tokenometer backup --restore "Z:\…\tokenometer-20261106T030000Z.sqlite"
python -m tokenometer doctor                      # Zeile „Sicherung: neueste vom …“
```

## Was eine Sicherung ist

- `tokenometer-<UTC-Zeit>.sqlite`: Kopie über die Sicherungsschnittstelle von SQLite (auch während das Tool läuft
  konsistent), danach mit `PRAGMA integrity_check` geprüft; erst eine geprüfte Datei bekommt ihren endgültigen Namen.
- `tokenometer-<UTC-Zeit>.config.json`: deine Einstellungen (Abo, Etiketten …) daneben.
- Aufbewahrt werden die neuesten `backup.keep` (Standard 14). Gelöscht werden nur Dateien mit genau diesem
  Namensmuster; andere Dateien im Zielordner bleiben unberührt.
- Jeder Lauf schreibt eine Zeile in `backup-log.jsonl` im Datenordner (auch „noch nicht fällig“ der geplanten Aufgabe).

## Wiederherstellen

`backup --restore <datei>` prüft die Sicherung, legt die aktuelle Datenbank als
`tokenometer.sqlite.before-restore-<zeit>` daneben und spielt dann die Sicherung ein. Danach `ingest`: Was seitdem
neu in den Protokollen steht, kommt wieder dazu.

## Einstellungen

```powershell
python -m tokenometer config set backup '{"enabled": true, "target": "Z:\\…\\datenbank", "interval_hours": 24, "keep": 14}'
```
