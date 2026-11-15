# Tray-Symbol, Autostart, Hinweise und Doppelklick-Start (P7.2–P7.5)

Das Tray-Symbol ist ein **Zusatz**: Es braucht `pystray` und `Pillow` (`pip install tokenometer[tray]`, E-19). Der Kern
bleibt ohne Fremdpakete.

## Starten

```powershell
python -m tokenometer tray            # Symbol im Infobereich der Taskleiste
python -m tokenometer tray --open     # und gleich den Bericht öffnen
```

- **Klick** auf das Symbol: Bericht im Browser (derselbe lokale Server wie `start`: nur 127.0.0.1, Zufallsschlüssel).
- **Daraufzeigen**: „Tokenometer – heute … Token, … €, … · 5 h: … % · Woche: … %“ (≈, wenn Chat-Schätzungen dabei sind).
- **Menü**: heutige Zahlen, Bericht öffnen, Einstellungen, Als Excel exportieren (in den Export-Ordner, der Ordner
  öffnet sich), Beim Anmelden starten (Häkchen), Beenden.
- Alle `tray.refresh_minutes` (Standard 5) liest es neu ein und aktualisiert die Zahlen.

## Hinweise bei nahen Grenzen (P7.4)

Erreicht die gemessene Plan-Auslastung (Desktop-App, §6.8.4) `notify.five_hour_percent` (Standard 80) bzw.
`notify.seven_day_percent` (80), zeigt Windows eine Meldung – einmal je Fenster, mit dem Rücksetzzeitpunkt, falls
bekannt. Veraltete Messwerte lösen nichts aus.

```powershell
python -m tokenometer config set notify.five_hour_percent 90
python -m tokenometer config set notify.enabled false
```

## Autostart (P7.3, Windows)

```powershell
python -m tokenometer tray --autostart on      # Eintrag „Tokenometer“ unter HKCU\…\Run + tray-start.pyw im Datenordner
python -m tokenometer tray --autostart status
python -m tokenometer tray --autostart off     # entfernt beides, sonst bleibt nichts zurück
```

Ohne Administratorrechte, nur für den eigenen Benutzer. Gestartet wird `pythonw.exe` (kein Fenster).

## Doppelklick-Start (P7.5)

Nach `pip install tokenometer[tray]` gibt es `tokenometer-start.exe` (im `Scripts`-Ordner von Python), das ohne
Konsolenfenster startet: mit Tray-Zusatz das Symbol samt Bericht, ohne Zusatz den Bericht im Browser.
