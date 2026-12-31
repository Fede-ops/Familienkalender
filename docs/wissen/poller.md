# Poller (`/config/scripts/reminder_poller.py`)
## Betrieb
- HA-Automation jede Minute → `shell_command.check_calendar_reminders`. Setup: `email-poller/ha_setup.yaml`.
- Config `/config/scripts/poller_config.json`: `ha_url`, `ha_token` (Admin-Token, nur Poller), `imap_*`, `anthropic_api_key`.

## Reihenfolge in `main()` (#95)
0. `trim_logs()` 1. `self_update()` 2. memberServices leer → Abbruch (keine Erinnerungen!) 3. Termin-Erinnerungen `[remind:X]` 4. **Geburtstage + To-Do-Erinnerungen, sofort `save_sent`** 5. Wartung, je in try/except: hidden-deletes, calendar_ops, KI-Kategorisierung 6. Persistenz-Sync (Geburtstage, Todos, Einkauf).
Grund: HA-Timeout darf Erinnerungen nicht verschlucken.

## Selbst-Update (#96, #101)
- 1×/20 h von GitHub `main`: `reminder_poller.py`, `email_to_calendar.py`, `diag.py`, `familienkalender_set_state.py`. `py_compile`-Prüfung, atomar ersetzen, wirkt ab nächstem Lauf.
- Allowlist geändert → `python_script.reload` automatisch.
- Fehlt `sensor.familienkalender_birthday_done` in Allowlist → erzwungen, max. 1×/h.
- Stempel `/config/scripts/.last_selfupdate`.
- `sh /config/scripts/update.sh` = sofort statt täglich (zieht sich selbst mit, #89).

## CLI (kurz, abtippbar)
| Befehl | Zweck |
|---|---|
| `--delete <uid>…` | Termin(e) per WebSocket löschen |
| `--test-notify` | Test an konfigurierte Geräte |
| `--test-all` | alle `mobile_app_*` in HA listen + testen |
| `--set-device <svc>…` / `--clear-device` | Geräte-Override → benachrichtigungen.md |
Diagnose: `python3 /config/scripts/diag.py \| tail -20` ([5] Geburtstage).

## Sensor-Sicherung nach HA-Neustart (#106)
- App-Sensoren liegen nur im HA-RAM. `_sensor_with_backup`: Sensor da → Disk-Sicherung (nur bei Änderung); fehlt → 1× aus Sicherung zurückschreiben (Original-`ts`). Gilt für notif_config, entities, birthday_done; Todos/Einkauf/Geburtstage via `sync_*_persistence`.
- Logs `reminder_poller.log`/`email_poller.log`: >1 MB → auf letzte ~200 KB gekürzt (Start von `main`).

## Dateien auf der Box
`reminder_sent.json` (gesendet-Keys, >2 Tage gelöscht), `notif_config_cache.json` (Format `{memberServices, ts}`), `entities_backup.json`, `birthday_done_backup.json`, `notify_override.json`, `hidden_uids_pending.json`, `hidden_uids_done.json` (max. 2000), `birthday_data.json`, `deleted_birthdays.json`, `todo_data.json`, `shopping_data.json`.

## KI-Kategorisierung (#83)
To-Dos und Einkaufsartikel (#112) in „sonstiges" ohne `aiCat` → Claude `claude-haiku-4-5-20251001` → Kategorie, setzt `aiCat=true` (App überschreibt dann nicht).
