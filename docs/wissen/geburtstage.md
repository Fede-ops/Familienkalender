# Geburtstage
## Daten
- Quelle: `sensor…birthdays` (+ Disk `birthday_data.json`), App-Key `fk_birthday_data_v1`. Format `{name, month (0-basiert!), day, year?}`.
- Ca. 210 Einträge, davon ~95 aktiv; Rest in Blockliste.
- Kein automatischer iCloud/ICS-Re-Import (bewusst aus, #52).
- Verwaltung/Löschen: eigene Geburtstags-Verwaltung in der App (nicht im Termin-Fenster).

## Blockliste
- Key `name|month|day`, `sensor…deleted_birthdays` + Disk; wird nur vereinigt, nie verkleinert (#61, #66).

## Erinnerungen („erinnern, bis abgehakt", #101/#102)
- 12:00 Haupt-Push „🎂 <Name> wird heute <Alter>!"; ab 18:00 „Noch nicht gratuliert: <Name> (<Alter>)" nur ohne Häkchen.
- Gleicher `tag` → 18:00 ersetzt 12:00. Nicht zeitkritisch.
- Bereits abgehakt → kein Push. Poller mittags aus → 18:00 nur Nachfass.
- Sent-Keys: `birthday-<Name>-<YYYY-MM-DD>`, `birthday18-…`.
- Empfänger: Vereinigung aller Geräte (bzw. Override) → benachrichtigungen.md.
- Kein Vorabend-Hinweis (Nutzer will keinen).

## „✓ Gratuliert" (#101, Fix #103)
- Kalender → heutigen 🎂-Eintrag antippen → grüner Knopf; nochmal = rückgängig. Nur am Geburtstag selbst sichtbar.
- Danach ✓ hinter dem Namen im Kalender.
- Key `Rohname|YYYY-MM-DD`, lokal `fk_birthday_done_v1` + `sensor…birthday_done`, Vereinigung, >3 Tage gelöscht. Sync bei Start, alle 60 s, Rückkehr in App.
- Geburtstags-Fenster ist schreibgeschützt (nur Teilen + Gratuliert).
- Event-UID enthält Jahr: `__birthday__<name>__<m>_<d>__<yyyy>`.

## Historie
- #101 Knopf unerreichbar: Tap suchte nur `state.events` → #103 sucht auch erzeugte Einträge.
- Okt.: „keine Erinnerung" war 1× keine fälligen Geburtstage, danach totes Gerät (→ benachrichtigungen.md).
