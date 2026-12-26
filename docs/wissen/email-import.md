# E-Mail/Screenshot → Termin (`email_to_calendar.py`)
- HA-Automation alle 10 min; IMAP (Standard `mail.infomaniak.com:993`), nur UNSEEN, danach als gelesen markiert.
- Ziel-Kalender fest: `calendar.bebos` (Person dann in der App ändern → termine-sync.md).
- Priorität: .ics-Anhänge → PDF (Claude) → Bilder/Screenshots (Claude, nur wenn nichts erstellt) → Mailtext (Claude). Modell `claude-haiku-4-5-20251001`.
- Dubletten-Schutz je Mail: (Titel, Datum) und gleiche Startminute.

## Zeitzone (#86)
- Gedruckte Uhrzeit gilt in der Zone des ORTES: Claude liefert `timezone`/`end_timezone` (Flug: Abflug-/Zielort), ICS `TZID` wird gelesen; ohne Ort → `Europe/Vienna`; `Z` bleibt UTC (#109).
- Weicht der Ort von Wien ab → `[tz:Zone]` + ggf. `[tz_end:Zone]` in der Beschreibung → App zeigt „Ortszeit …" (`toDisplayTz`), Tags bleiben beim Bearbeiten erhalten.
- HA lehnt Start/Ende mit verschiedenem Offset ab („same timezone") → immer beide in UTC senden (#110).
- Alt-Importe: Poller `fix_imported_timezones` korrigiert einmalig (nur `calendar.bebos`, künftige); alte Werte in `tz_fix2_done.json`. Sofort + Ergebnisliste: `reminder_poller.py --fix-times` (#111).
- Endzeit ≤ Start → +1 h.
- Log: `roh=… → gesendet=…` (#87).

## Prompt-Regel (#91, #92)
- Jeden Termin nur EINMAL, Titel in Quellsprache, nicht übersetzen. (Fall Miele-SMS, rein deutsch, wurde zusätzlich englisch angelegt.)

## Historie
- „Zweisprachige Vorlage" als Ursache war falsch – Claude hat selbst übersetzt.
- Bis Dez. 2026 wurden Auslandszeiten als Wiener Zeit gespeichert (Flug 07:00 New York → Handy dort 01:00). Theorie „veraltete Handy-Zeitzone" war falsch.
