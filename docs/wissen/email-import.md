# E-Mail/Screenshot → Termin (`email_to_calendar.py`)
- HA-Automation alle 10 min; IMAP (Standard `mail.infomaniak.com:993`), nur UNSEEN, danach als gelesen markiert.
- Ziel-Kalender fest: `calendar.bebos` (Person dann in der App ändern → termine-sync.md).
- Priorität: .ics-Anhänge → PDF (Claude) → Bilder/Screenshots (Claude, nur wenn nichts erstellt) → Mailtext (Claude). Modell `claude-haiku-4-5-20251001`.
- Dubletten-Schutz je Mail: (Titel, Datum) und gleiche Startminute.

## Zeitzone (#86)
- Naive Zeiten → `Europe/Vienna` (DST-korrekt, `_to_local_iso`); `Z`-Zeiten aus ICS bleiben UTC.
- Endzeit ≤ Start → +1 h.
- Log: `roh=… → gesendet=…` (#87).

## Prompt-Regel (#91, #92)
- Jeden Termin nur EINMAL, Titel in Quellsprache, nicht übersetzen. (Fall Miele-SMS, rein deutsch, wurde zusätzlich englisch angelegt.)

## Historie
- „Zweisprachige Vorlage" als Ursache war falsch – Claude hat selbst übersetzt.
