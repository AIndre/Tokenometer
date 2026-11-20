# Exporte (Phase 5)

Stand: Sitzung 6, 05.11.2026. Pflichtenheft §9, P5.1–P5.5, Abnahmen A5.1–A5.3, Entscheidungen E-09 bis E-11.

## Bedienung

```powershell
python -m tokenometer export --format xlsx                     # alle Tabellen als Excel-Datei
python -m tokenometer export --format csv --out D:\x\alles.zip # je Tabelle eine CSV-Datei, als ZIP
python -m tokenometer export --format csv --table days --out D:\x\tage.csv
python -m tokenometer export --format md --out -               # Markdown auf den Bildschirm
python -m tokenometer export --format json --since 2026-10-01 --project web-shop
python -m tokenometer export --format pdf --anonymous          # Druckansicht des Berichts als PDF
python -m tokenometer export --format png                      # Teilen-Karte der (gefilterten) Ansicht
python -m tokenometer export --format png --month 2026-10      # Monatsrückschau Oktober als Bild
python -m tokenometer export --format png --no-anonymous --theme light --since 2026-10-01
```

- **Ziel:** ohne `--out` in den Ordner `exports\` im Datenordner, Name `tokenometer_JJJJ-MM-TT_HHMM.<endung>`.
  `--out -` gibt Textformate (JSON, Markdown, eine CSV-Tabelle) auf dem Bildschirm aus; bei XLSX, mehreren
  CSV-Dateien (ZIP), PDF und PNG bricht der Befehl mit einem Hinweis ab, statt still eine Datei zu schreiben.
- **Filter:** dieselben wie bei allen Befehlen (`--since --until --category --project --model --effort
  --show-hidden`); sie wirken auf jede Tabelle.
- **`--anonymous`** (§9): Projekte → „Projekt A, B …" (Reihenfolge nach Kosten), Etiketten → „Etikett A …",
  Sitzungen → „Sitzung 1 …". Ordnerpfade werden nie exportiert. Filterangaben, die ein Projekt nennen,
  erscheinen als „(anonym)".
- **`--table`** (`overview days projects sessions models efforts notes`): nur eine Tabelle; gilt für CSV,
  JSON und Markdown.
- **`--csv-style de|en`** (E-11): `de` = Semikolon und Dezimalkomma (Excel DE öffnet per Doppelklick
  richtig), `en` = Komma und Punkt. Standard: die Sprache.
- **Im Browser:** Kommt der Bericht von `tokenometer start`, haben die Knöpfe „XLSX", „CSV" und „Markdown"
  dieselben Filter wie die aktuelle Ansicht (auch Sitzung und Etikett) und beachten „anonym". PDF:
  im Bericht „Drucken" → „Als PDF speichern".

## Inhalt

Ein gemeinsamer Datensatz (`output/exports.py`), daraus jedes Format – alle zeigen dieselben Zahlen:

| Tabelle | Zeilen | Spalten (Auszug) |
|---|---|---|
| Übersicht | je Kategorie (Code, Cowork, Chat) + Summe | Anfragen, Token je Art, API-Gegenwert, Rechenzeit, Anwesenheit, Sitzungen, zuerst/zuletzt |
| Tage | je Tag mit Anfragen | wie Übersicht |
| Projekte | je Projekt, nach Kosten | Etikett, Sitzungen, Token, API-Gegenwert, Zeiten, zuerst/zuletzt |
| Sitzungen | je Sitzung, neueste zuerst | Projekt, Token, API-Gegenwert, aktive Dauer, Modelle |
| Modelle, Effort | je Modell bzw. Stufe | Token, API-Gegenwert, Anteil an den Kosten (%) |
| Hinweise | Angabe/Wert | Werkzeug und Version, Erstellt, Zeitraum, Filter, anonym, Währung und Kurs, Preisquelle („geschätzt"), Schwellen, Zeitzone, Einträge ohne Preis, ausgeblendete Einträge |

- **Geld** in der Anzeigewährung (`currency`, Kurs `usd_rate`); der Spaltenkopf nennt die Währung und
  „geschätzt". **Zeiten** in Dezimalstunden (1,5 = 1 h 30 min), damit Excel damit rechnen kann.
- **Sitzungsnamen:** Titel nur mit `store_titles = true` (R-DS-2), sonst die ersten 8 Zeichen der
  Sitzungs-ID. Gesprächsinhalte kommen nicht vor (R-DS-1).

## Formate

| Format | Technik | Hinweise |
|---|---|---|
| XLSX | eigener Schreiber `output/xlsx.py` (E-10): ZIP mit XML, Texte als Inline-Strings | 7 Blätter, fette und eingefrorene Kopfzeile, Spaltenbreite nach Inhalt, Zahlen mit Tausenderpunkt, Geld mit 2 Stellen, Datum `JJJJ-MM-TT`, Zeitpunkt `JJJJ-MM-TT hh:mm` als echte Excel-Daten |
| CSV | `csv` der Standardbibliothek | UTF-8 mit BOM, Kopfzeile übersetzt; ohne `--table` ZIP mit `tokenometer_<tabelle>.csv` |
| JSON | wie die übrige JSON-Ausgabe | `tool`, `version`, `schema: 1`, `command: "export"`, `filters`, `prices`, `data.<tabelle>.columns/rows` (Feldnamen englisch und stabil) |
| Markdown | Zusammenfassung | Tage (letzte 30), Projekte und Sitzungen (erste 30) gekürzt, vollständig in CSV/XLSX |
| PDF | Bericht in Edge/Chrome headless drucken (E-09, `headless.print_pdf`) | Druck-Layout (ohne Filterspalte), hell; mit `--anonymous` die anonyme Ansicht. Ohne Browser: Meldung, alternativ „Drucken" im Bericht |
| PNG | Canvas im Bericht (`report/share.js`), CLI über Edge/Chrome headless (`headless.share_png`) | Teilen-Karte 1200 × 630 oder Monatsrückschau 1080 × 1350, gespeichert in doppelter Auflösung (2400 × 1260 bzw. 2160 × 2700), 230–500 KB. Siehe unten |

## Teilen-Karte und Monatsrückschau (P5.4, P5.5)

**Im Bericht:** Knopf „Teilen“ in der Kopfzeile öffnet einen Dialog mit Vorschau. Wahl: „Karte: aktuelle
Ansicht“ (Zeitraum und Filter wie im Bericht) oder „Monatsrückschau“ mit Monatsauswahl; Farben dunkel/hell;
„anonym“; bei nicht anonymer Karte ein Feld „Pseudonym“. „PNG speichern“ lädt das Bild herunter, „Bild
kopieren“ legt es in die Zwischenablage (wenn der Browser das erlaubt). In der Tabelle „Monatsvergleich“ hat
jeder Monat einen Knopf „Rückschau“. Das Bild entsteht nur im Browser; es wird nichts hochgeladen.

**Kommandozeile:** `export --format png` zeichnet dieselben Bilder im installierten Edge/Chrome (headless)
und speichert die Pixel des Canvas (keine Bildschirmfoto-Skalierung). Ohne `--month` die Teilen-Karte der
gefilterten Ansicht (`--since --until --category --project --model --effort`), mit `--month JJJJ-MM` die
Monatsrückschau (die übrigen Filter gelten mit). `--theme dark|light` (Standard dunkel). Standardname
`tokenometer_JJJJ-MM-TT_HHMM.png` bzw. `tokenometer_review_JJJJ-MM.png`. `--json` gibt zusätzlich die
gezeichneten Texte und die Rohzahlen aus (für Prüfungen).

**Anonym ist Standard** (Schlüssel `anonymous_share`, Standard `true`): Projekte „Projekt A …“ (Buchstabe wie
im Bericht), Sitzungen „Sitzung 1 …“, kein Pseudonym. `--anonymous` / `--no-anonymous` überschreiben die
Einstellung für einen Aufruf. Nicht anonym: Projektnamen und das Pseudonym `share_name` (höchstens 40
Zeichen, auch auf der Einstellungsseite unter „Teilen“).

**Inhalt der Karte:** Titel, Pseudonym, Zeitraum mit aktiven Tagen und Filtern, Token gesamt (groß), Balken
„Token je Tag“, API-Gegenwert (geschätzt), Rechenzeit, Anwesenheitszeit, Sitzungen, Hauptmodell (Anteil
der Kosten), Top-Projekt (Anteil der Token), Fußzeile „gemacht mit Tokenometer“ und „Kosten geschätzt
(API-Gegenwert, keine Rechnung)“. Der Link zum Repository folgt in einer späteren Version.

**Inhalt der Monatsrückschau:** Monat, Token gesamt mit Veränderung zum Vormonat; im laufenden Monat
„läuft noch, Stand …“ und Vergleich mit denselben Tagen des Vormonats (1.–5.10. gegen 1.–5.11.). Vier
Zahlen (API-Gegenwert, Rechenzeit, Sitzungen, aktive Tage), sechs Höhepunkte (Top-Projekt, stärkster Tag,
längste Sitzung, Lieblingszeit nach Rechenzeit mit Nachtanteil, längste Serie, Abo-Hebel – mit Filtern statt
Hebel die Cache-Ersparnis, weil der Hebel fürs ganze Konto gilt), Kalender des Monats (Farbe = Token je Tag,
Skala „wenig … viele“) und Modellanteile. Modellnamen lesbar („Opus 5.5“), Anteile unter 0,5 % als „< 1 %“.

## Prüfungen

| Abnahme | Nachweis | Ergebnis |
|---|---|---|
| A5.1 XLSX | `tests/test_exports.py`: jedes XML-Teil wohlgeformt; `openpyxl` liest Blätter, Kopfzeile fett, Kopfzeile eingefroren, Datumswerte, Zahlenformat; Summen = `daily --json` | grün. Prüfbestand (echte Protokolle, 90 Tage, rund 117.000 Anfragen): 7 Blätter, Token, Kosten, Rechen- und Anwesenheitszeit gleich der CLI. **Excel selbst:** Sichtprüfung offen |
| A5.2 CSV | Test: BOM, `;`, Dezimalkomma, Tage und Zahlen = CLI; englischer Stil mit Punkt | grün. **Doppelklick in Excel:** Sichtprüfung offen |
| A5.3 Anonym | Test: XLSX, CSV, JSON, Markdown enthalten keinen Projektnamen, Ordner oder Etikett; die gedruckte Seite (sichtbarer Text, Edge headless) nennt kein Projekt; ohne `--anonymous` stehen die Namen drin (Gegenprobe). PNG: `tests/test_share.py` sucht alle gezeichneten Texte (Karte und Rückschau) ab, Gegenprobe mit `--no-anonymous` | grün. Prüfbestand: 3.081 Zellen der anonymen XLSX gegen 44 Projekte (Name, Pfad, Schlüssel): kein Treffer außer „Code" (Kategorie) und „Output" (Spaltenkopf), die zugleich Ordnernamen sind. PNG (S6): 271 gezeichnete Texte aus 4 anonymen Bildern (Karte, Rückschau 09/10/11, DE und EN) gegen 735 Namen, Ordner und Schlüssel aller 418 Projekte der Datenbank: ein Treffer, das Wort „output“ aus „tokens (input, output, cache)“. Augenschein: Karte und Rückschau zeigen „Projekt Q“, „Projekt AD“, „Sitzung 516“, keinen Namen |

Messung Prüfbestand (Windows-PC): PNG-Karte 232 KB in 3,9 s, Rückschau 460–490 KB; XLSX 114 KB in 4,4 s (vorher 13 s; seit S5 merkt sich der Analyzer
Einträge und Zeitabschnitte je Filter), CSV-ZIP 48 KB, JSON 513 KB, Markdown 17 KB, PDF 382 KB in 3,9 s.

Nicht geprüft: das Aussehen der PDF-Seiten (hier gibt es kein Programm, das PDF-Seiten als Bild zeigt) –
das ist Teil der offenen Sichtprüfung.
