# Chat-Verbrauch aus dem claude.ai-Export (P6.4, P6.5)

Für Chats auf claude.ai und in der Desktop-App gibt es lokal keine Verbrauchsdaten. Die einzige Quelle ist der
Datenexport, den man auf claude.ai anfordert (Einstellungen → Datenschutz → Daten exportieren; der Link per E-Mail
gilt 24 Stunden).

## Einlesen

```powershell
python -m tokenometer import-chat "D:\…\chat-export"          # Ordner mit Manifest und Teil-ZIPs
python -m tokenometer import-chat "D:\…\data-2026-11-05.zip"   # oder die eine ZIP-Datei
```

Erlaubt sind die heruntergeladene ZIP (alte und neue Form), der Ordner mit `manifest-….json` und den Teil-ZIPs,
die Manifest-Datei selbst oder eine entpackte `conversations.json`. Das Tool liest **nur** die Gespräche;
`users.json`, Erinnerungen, Projekte und Artefakte öffnet es nicht.

Ausgabe (Beispiel mit einem echten Export vom 05.11.2026):

```
Chat-Export eingelesen: 193 Gespräche, 5.377 Nachrichten (Manifest mit Teil-ZIPs, 0,7 s).
Gespräche neu 193, geändert 0, unverändert 0; fehlen jetzt im Export 0 …
Geschätzt: ≈ 17.086.174 Token in 2.519 Antworten (Zeichen ÷ 1,8; ohne mitgelesenen Verlauf).
```

Einen neueren Export einfach wieder einlesen: Unveränderte Gespräche werden übersprungen, nichts wird doppelt
gezählt. Gespräche, die du auf claude.ai gelöscht hast, fehlen im neuen Export; das Tool behält ihren Verbrauch und
merkt sich, seit wann sie fehlen.

## Was gespeichert wird – und was nicht

Gespeichert werden nur Kennungen, Zeitpunkte, Absender (Mensch/Claude) und **Zählwerte**: Zeichen und Anzahl je
Blockart (Text, Denken, Werkzeugaufruf, Werkzeugergebnis, Anhang). **Kein Text, kein Titel, keine Zusammenfassung.**

## Warum „geschätzt“ (≈)

Der Export enthält **weder Modell noch Token-Zahlen**. Das Tool rechnet deshalb Zeichen ÷ `chat_chars_per_token`:

- Output = was Claude geschrieben hat (Text, Denken, Werkzeugeingaben),
- Input = was Claude in dieser Runde gelesen hat (deine Nachricht samt Anhängen und eingeschobenen Hinweisen,
  Werkzeugergebnisse wie Websuche).
- **Nicht** enthalten ist der bisherige Verlauf, den Claude bei jeder Antwort erneut liest. Die tatsächlich
  verarbeiteten Token sind deshalb deutlich höher.
- Ohne Modell gibt es keinen Preis: Chat steht mit „kein Preis“ in den Kosten.
- Chat-Zeiten: Abstände zwischen den Nachrichten, Pausen bis `chat_idle_threshold_minutes` (Standard 15 Min.).

Überall, wo geschätzte Werte enthalten sind, steht „≈“ und eine Fußnote; Exporte haben eine Spalte
„davon geschätzt (Token, Chat)“.

## Der Faktor

Standard ist **1,8 Zeichen je Token**, gemessen an echten Claude-Code- und Cowork-Protokollen (dort sind
Zeichen und echte Token bekannt): reiner Text 1,90, Werkzeugaufrufe 1,72, gewichtet mit dem Chat-Mix 1,78. Die alte
Faustregel 3,5 hätte den Chat-Verbrauch etwa halbiert. Wer überwiegend Englisch schreibt, kann selbst messen:

```powershell
python scripts/calibrate_chat_factor.py "$env:USERPROFILE\.claude\projects" --chat-db "$env:TOKENOMETER_HOME\tokenometer.sqlite"
python -m tokenometer config set chat_chars_per_token 1.9
```

Ein geänderter Faktor gilt beim nächsten Befehl, ohne neuen Import.
