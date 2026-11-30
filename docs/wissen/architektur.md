# Architektur
## Stack
- PWA: TypeScript + Vite, `vite-plugin-pwa` (injectManifest, `src/sw.ts`). GitHub Pages via `.github/workflows/deploy.yml`, Base `/Familienkalender/`.
- Backend: Home Assistant (HA), Python-Skripte auf der Box unter `/config/scripts/` (→ poller.md, email-import.md).
- Build-Zeit als Chip `vDD.MM HH:MM` in der Toolbar → zeigt, welche App-Version läuft.

## Kalender / Personen (`DEFAULT_MEMBERS`)
`calendar.fede` (F), `calendar.pita` (P), `calendar.bebos` (B, Ziel des E-Mail-Imports), `calendar.santi` (S), `calendar.fede_trabajo`, `calendar.pita_trabajo`. Typ: HA Local Calendar (.ics in `/config/.storage/local_calendar.*.ics`).
Erzeugte (nicht in HA): Feiertage AT, Geburtstage `__geburtstage__`, MotoGP `__motogp__` → app.md.

## HA-Grenzen (harte Fakten)
- Es gibt KEINEN REST-Service `calendar.delete_event`/`update_event`, nur WebSocket (`calendar/event/delete|update`). Nur `calendar.create_event` ist REST.
- iOS-PWA darf kein Cross-Origin-WebSocket öffnen („The operation is insecure") → Löschen/Ändern läuft über den Poller (→ termine-sync.md).
- Nicht-Admin darf nicht `POST /api/states`.

## Schreibweg App → HA
`haWriteState` (`src/ha-write.ts`): `python_script.familienkalender_set_state` mit Allowlist (Fallback direkter POST). Datei: `/config/python_scripts/familienkalender_set_state.py`. Sandbox: kein `isinstance`, kein Slicing. Änderung braucht `python_script.reload` (macht der Poller selbst).

## Sensoren (Allowlist)
| Sensor | Inhalt |
|---|---|
| todos / shopping | Listen, ts-basiert |
| hidden_uids | Lösch-UIDs `{uids,sids,restored,ts}` (App-Cap 300) |
| calendar_ops | Update-Ops für Poller |
| birthdays / deleted_birthdays | Geburtstagsdaten / Blockliste |
| birthday_done | Gratuliert-Keys |
| entities | Kalenderliste |
| notif_config | `memberServices` (Person → notify-Dienste) |
Präfix jeweils `sensor.familienkalender_`. Nicht in Allowlist: `birthday_ics_url`.
