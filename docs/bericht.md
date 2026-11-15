# HTML-Bericht (Phase 4)

Stand: Sitzung 5, 05.11.2026. Pflichtenheft §8, P4.2–P4.6, Abnahmen A4.1–A4.5 (alle ✅).

## Bedienung

```powershell
python -m tokenometer report                      # schreibt report.html in den Datenordner
python -m tokenometer report --out D:\x\bericht.html --open
python -m tokenometer report --since 2026-10-01 --project web-shop   # Startansicht gefiltert
python -m tokenometer report --json               # nur die eingebetteten Daten (Aggregat) als JSON
```

- **Eine Datei, kein Netz.** Daten, Sprachtexte (DE/EN), CSS und JavaScript stecken in der HTML-Datei.
  Nichts wird nachgeladen; ein Test prüft, dass es keine `http`-Verweise gibt.
- **Filter im Browser:** Zeitraum (frei + Schnellwahl 7/30 Tage, dieser/letzter Monat, Jahr, alles),
  Kategorie, Projekt oder Etikett, Sitzung, Modell, Effort. Sie wirken auf alle Bausteine. Bezugstag der
  Schnellwahl ist der Erstellungstag des Berichts.
- **Zustand in der Adresse** (`#from=…&to=…&cat=…&proj=…&sess=…&model=…&effort=…&gran=…&stack=…&metric=…&heat=…&lang=…&anon=1`).
  Ein Link mit dieser Endung öffnet dieselbe Ansicht. `theme=dark|light` wird gelesen, aber nicht
  gespeichert (für Bildschirmfotos).
- **Startansicht von der Kommandozeile:** `--since/--until/--category/--effort` werden übernommen;
  `--project` und `--model` nur, wenn sie genau ein Projekt, ein Etikett oder ein Modell treffen (sonst
  Hinweis auf stderr, der Bericht startet dort ungefiltert). Die Adresse hat Vorrang.
- **Trennlinie** (E-18, nach dem Vorbild einer Trennlinie aus einem anderen Projekt des Autors): Maus, Finger, Stift;
  Pfeiltasten 16 px, mit Umschalt 64 px; Pos1/Ende = Grenzen; Doppelklick oder Eingabe = Standardbreite
  290 px; Mindestbreiten 200 px (Filter) und 360 px (Inhalt); Breite im Browser gemerkt
  (`localStorage`, nur Bequemlichkeit). Unter 900 px eine Spalte, keine Linie, Filter einklappbar.
- **Dunkler Modus:** folgt dem System; Knopf „Design" schaltet System → hell → dunkel, Wahl gemerkt.
- **Anonym:** ersetzt Projekte, Etiketten und Sitzungen durch „Projekt A/B …", „Sitzung 1 …".
- **Teilen** (P5.4, P5.5): Dialog mit Teilen-Karte der aktuellen Ansicht oder Monatsrückschau als Bild,
  anonym als Standard, PNG speichern oder kopieren (Details `docs/export.md`). Monatsvergleich: Knopf
  „Rückschau“ je Monat. Adresse `#share=card|review&month=JJJJ-MM&sanon=0|1&stheme=dark|light` öffnet den
  Dialog direkt (für Bildschirmfotos). Der Selbsttest zeichnet beide Bilder und prüft, dass der Dialog ins
  Fenster passt (`scripts/report_check.py`, Fotos `teilen_*`).
- **Knöpfe:** Drucken (Druck-Layout ohne Filterspalte), „Daten (JSON)" lädt die eingebetteten Daten
  herunter. Kommt der Bericht von `tokenometer start`, gibt es zusätzlich „XLSX", „CSV", „Markdown"
  (Export der aktuellen Ansicht samt Filtern und „anonym", siehe `docs/export.md`) und „Einstellungen".

## Lokale Oberfläche: `tokenometer start` (P4.6 Teil 2)

```powershell
python -m tokenometer start                 # liest neu ein, startet den Server, öffnet den Browser
python -m tokenometer start --no-browser    # nur die Adresse ausgeben
python -m tokenometer start --port 8765     # fester Port (Standard: ein freier)
```

Ausgabe: `Tokenometer läuft: http://127.0.0.1:<port>/<schlüssel>/`. Beenden mit Strg+C.

- **Sicherheit (R-DS-4):** Der Server lauscht nur auf 127.0.0.1 (es gibt keine Option für eine andere
  Adresse). Jede Adresse beginnt mit einem Zufallsschlüssel (32 Zeichen, neu bei jedem Start); ohne oder
  mit falschem Schlüssel antwortet er mit 403. Zusätzlich muss der Host-Kopf `127.0.0.1:<port>` oder
  `localhost:<port>` lauten (Schutz gegen DNS-Rebinding), Speichern geht nur als JSON und nur von derselben
  Herkunft; Antworten werden nicht zwischengespeichert, geben keinen Referer weiter und lassen sich nicht
  einbetten. Die Anfragen werden nicht protokolliert (der Schlüssel stünde sonst im Log).
- **Bericht** (`/<schlüssel>/`): dieselbe Seite wie `report`, bei jedem Aufruf frisch erzeugt (vorher wird
  neu eingelesen, die Einstellungen werden neu geladen).
- **Einstellungen** (`/<schlüssel>/settings`): links „Allgemein" (Sprache, Anzeigewährung, Kurs, Abo mit
  Plan/Preis/Währung/seit, Plangrenze, Stundensatz, beide Leerlauf-Schwellen), rechts die Projekte mit
  Etikett und „ausblenden" (Suche oben). Die Linie dazwischen ist verschiebbar (E-18, gleiche Regeln wie im
  Bericht, Standardbreite 480 px, Mindestbreiten 320/360 px). Speichern prüft jeden Wert genauso wie
  `config set` (`config.validated_set`); ist ein Wert falsch, wird **nichts** gespeichert und der Grund
  steht übersetzt am Feld. Zahlen dürfen ein Komma haben (0,86).
- **Export-Knöpfe** im Bericht: `/<schlüssel>/export/xlsx|csv|md|json?since=…&until=…&cat=…&project_key=…&label=…&session=…&model=…&effort=…&anon=1`.

Prüfen im Browser (beide Seiten vom Server, Selbsttest wie beim Bericht, dazu auf der Einstellungsseite:
ein falscher Kurs wird mit übersetzter Meldung abgewiesen, nichts gespeichert):

```powershell
python scripts/start_check.py --home <datenordner> --shots <ordner> --work <D:-ordner> [--no-ingest]
```

Eingebettete Seiten verbietet der Server (CSP); die schmale Prüfung läuft deshalb bei 640 statt 390 px
(einspaltig, unter der 900-px-Grenze).

## Bausteine (§8)

Überblick (Code/Cowork/Chat/Gesamt, Klick filtert) · Kostenampel (Plan-Auslastung und Abo zusammen,
§6.7) · Cache-Ersparnis · Verlauf Tag/Woche/Monat gestapelt nach Kategorie oder Modell, Token oder
API-Gegenwert · Parallelnutzung (Rechenzeit gegen Anwesenheitszeit, Parallelfaktor) · Rekorde und Serien ·
Heatmap Stunde × Wochentag (Rechenzeit, Token oder API-Gegenwert; „je Kategorie" über den Filter) ·
Wochentagsprofil und Lieblingszeiten · Projekte mit Etikett und Verlaufskurve (Projektverlauf) ·
Sitzungen · stärkste Tage · Modelle (Opus gegen Sonnet) · Effort mit Herkunft · Monatsvergleich.
Jedes Diagramm hat „als Tabelle" (Barrierefreiheit); Ampeln tragen Symbol und Wort, nicht nur Farbe.

**Kostenampel (Zusammenführung §6.7):** Die Überschrift-Ampel nimmt die schlechteste nicht veraltete
Plan-Ampel (5-Std.- und Wochenfenster, grün < 50 %, gelb 50–80 %, rot > 80 %). Gibt es keine aktuellen
Messpunkte, gilt die Abo-Ampel (API-Gegenwert ÷ Plangrenze bzw. Abo-Preis). Beides gilt fürs ganze Konto;
die Filter wirken dort nicht (steht im Baustein).

**Abo eintragen (erfundenes Beispiel):** Max 20×, 200 € im Monat, seit 05.10.2026. Ein Preis in Euro braucht Euro als Anzeigewährung und einen Kurs
(`usd_rate` = € je $; 0,86 ist nur angenommen, bitte den aktuellen Kurs nehmen):

```powershell
tokenometer config set currency EUR
tokenometer config set usd_rate 0.86
tokenometer config set subscription '{\"plan\": \"Max 20x\", \"monthly_price\": 200, \"currency\": \"EUR\", \"since\": \"2026-10-05\"}'
```

(In Windows PowerShell 5.1 müssen die inneren Anführungszeichen wie oben mit `\"` geschützt werden.)
Ohne Abo zeigt der Baustein den Befehl zum Eintragen. Frühere Pläne (zum Beispiel vorher ein kleinerer
Plan) kann das Tool noch nicht abbilden: Monate vor `since` haben keine Abo-Kennzahlen.

## Technik

- **Aggregat** (`analysis/aggregate.py`, P4.2): Zeilen je lokalem Tag × Stunde × Sitzung × Projekt ×
  Kategorie × Modell × Effort × Effort-Herkunft mit Anzahl, Token je Art, Thinking, Websuche,
  API-Gegenwert, Kosten ohne Cache und „ohne Preis". Dazu die aktiven Abschnitte jeder Sitzung, an
  lokalen Stunden- und Tagesgrenzen geschnitten, als Millisekunden ab lokaler Mitternacht
  (Sommerzeit-Tage bleiben exakt). Rechenzeit = Summe der Stücke, Anwesenheitszeit = Vereinigung der
  Stücke je Tag. Zeit zählt wie in der CLI: alle Sitzungen mit mindestens einer passenden Anfrage, im
  Zeitraum. Abo-Kennzahlen (`analysis/subscription.py`) und Plan-Auslastung (`analysis/plan.py`) sind
  ungefiltert eingebettet.
- **Seite** (`output/report/`): `template.html`, `report.css`, `model.js` (Rechnen, ohne DOM, unter Node
  testbar), `charts.js` (SVG: gestapelte Balken, Linie, Heatmap, Ring, Sparkline), `divider.js`
  (Trennlinie), `report.js` (Oberfläche). `output/htmlreport.py` setzt alles zu einer Datei zusammen.
  Farben: validierte Referenzpalette (hell und dunkel getrennt gewählt), Farben folgen dem Modell, nicht
  dem Rang.
- **Sitzungstitel** nur bei `store_titles = true` (R-DS-2); sonst die ersten 8 Zeichen der Sitzungs-ID.

## Prüfungen und Messwerte

| Abnahme | Nachweis | Ergebnis |
|---|---|---|
| A4.2 Summen = CLI | `tests/test_report.py`: 11 Filter (Zeitraum, Kategorie, Projekt, Modell, Effort, Kombination, leer), Gesamt und jeder Tag; einmal mit dem Python-Zwilling, einmal mit `model.js` unter Node | grün |
| A4.2 auf echten Daten | Prüfbestand (echte Protokolle, rund 115.000 Anfragen), 6 Filter: Anfragen, Kosten, Rechen- und Anwesenheitszeit, jeder Tag | identisch |
| A4.4 Trennlinie | Selbsttest im Bericht (`#selftest=1`), ausgeführt in Edge headless: gemerkte Breite wiederhergestellt, Doppelklick, Ziehen mit Maus/Finger/Stift (synthetische Zeigerereignisse), Pfeil, Umschalt+Pfeil, Pos1, Ende, Eingabe, Mindestbreiten, ARIA | 14/14 bei 1280, 1920, 3440 px, hell und dunkel; bei 390 px keine Linie |
| A4.1 Bildschirmfotos | `scripts/report_check.py --shots`: 1280/1920/3440/390 px × hell/dunkel, dazu Prüfung „nichts ragt seitlich heraus" | 8 Fotos, kein waagerechtes Scrollen |
| A4.3 R-NF-2 | Selbsttest misst Öffnen (ab Navigation) und vier Filterwechsel | Prüfbestand (90 Tage, 117.073 Anfragen, 0,41 MB): Öffnen 96–126 ms, Filter ≤ 38 ms. Ein Jahr (Prüfbestand um 182 Tage verdoppelt, 180 Tage, 0,69 MB): Öffnen 111–153 ms, Filter ≤ 42 ms. Gegenmessung ohne virtuelle Zeit gleich. |
| P4.6 `start` | `tests/test_server.py` (11 Tests: nur 127.0.0.1, ohne/falscher Schlüssel 403, fremder Host/Origin 403, Formular-POST 415, Speichern, Fehler übersetzt und nichts gespeichert, Etiketten/Ausblenden, CLI) und `scripts/start_check.py` | Prüfbestand: 16/16 (Bericht und Einstellungen, 1280/1920/3440/640 px, hell+dunkel; Konfiguration nach dem Lauf unverändert) |
| A4.5 Design | Sichtprüfung durch den Auftraggeber | 05.11.2026: „passt“ |

Hinweise zur Messung: Edge headless unter Windows hält das Fenster mindestens etwa 500 px breit
(`--window-size=390` ergab 504 px). Schmale Breiten laufen deshalb in einem Rahmen genau dieser Breite
(`output/headless.py`). Bei breiten Fenstern ist der Inhaltsbereich 30 px schmaler als das Fenster
(1280 → 1250 px). Gemessen auf einem Windows-PC ohne GPU (`--disable-gpu`); ein normaler Browser ist eher
schneller. Echte Hardware-Eingaben (Maus, Touch, Stift) kann der Test nur nachstellen; das Gefühl beim
Ziehen prüft ein Mensch (A4.5).

```powershell
$env:TEMP = $env:TMP = "D:\temp\tokenometer"   # Beispiel: ein Ordner auf D: statt im System-Temp
$env:PYTHONPATH = "src;."
python scripts/report_check.py <bericht.html> --shots <ordner> --work "$env:TEMP\browser"
```

Browser: erstes gefundenes Edge/Chrome (`paths.browser_candidates()`), überschreibbar mit
`TOKENOMETER_BROWSER`. Profilordner liegen unter `--work` (auf D:) und werden nach jedem Lauf gelöscht.

## Offen

- Teilen-Karte als PNG (P5.4) und Monatsrückschau (P5.5).
