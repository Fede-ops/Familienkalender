# Termine: Löschen, Bearbeiten, Dubletten
## Löschen (#82, #90, #95)
- App: `pendingDeletes` → `sensor…hidden_uids`; Poller löscht per WebSocket.
- Poller: Sensor ∪ `hidden_uids_pending.json` (überlebt Überschreiben durch andere Geräte; App-Liste ist bei 300 gedeckelt und voll). Erledigte UIDs → `hidden_uids_done.json`, kein Vollabruf mehr pro Lauf.
- Hängengebliebener Termin: `diag.py` → UID → `reminder_poller.py --delete <uid>`.

## Bearbeiten/Verschieben (#84, #85)
- WebSocket-Update scheitert auf iOS → `queueCalendarUpdate` → `sensor…calendar_ops` → Poller `calendar/event/update` (gleiche UID, keine Dublette).
- Personenwechsel = anderer Kalender: neu anlegen + alte UID löschen.
- Frisch angelegte Termine haben `local-…`-UID → `resolveHAUid` sucht echte UID (Titel + Datum), dann löschen/ändern.

## WebSocket (Poller `ws_run`)
- Bis #111 ging HAs erste Nachricht beim Handshake zeitweise verloren (Test: 40/120 Abbrüche, „WebSocket-Close") → Löschen/Ändern klappte sporadisch nicht. Handshake liest jetzt byteweise.

## Zeitzone
- App sendet Zeiten mit Offset (`fmtDateTimeTZ`, #74).
- E-Mail-Import → email-import.md.

## Historie (ersetzt)
- Theorie „naive DTSTART verursacht 400 beim Löschen" + .ics-UTC-Konvertierung (Juli): **falsch**, Ursache war fehlender REST-Service.
- Lösch-/Änderungs-Fallback „neu anlegen + löschen" bei Bearbeitung: ersetzt durch Poller-Update.
