# Benachrichtigungen (Push über HA Companion App)
## Weg
Poller → `notify.<dienst>` (REST, Admin-Token). HA bestätigt mit 200 auch bei totem Gerät → 200 ≠ zugestellt.

## Geräte (`notify.mobile_app_…`, Stand 25.10.2026)
| Dienst | Gerät | Nutzen |
|---|---|---|
| `iphone_17_pro_max` | Fedes iPhone | ✅ Hauptgerät |
| `ipad_fg` | iPad | ✅ |
| `iphone_pita` | Pitas iPhone | ✅ |
| `mac_mini_von_fritz` | Mac mini | ✅ |
| `iphone` | altes iPhone | ❌ tot, nie wählen |

## Zuordnung Person → Gerät
- App: Filter → 🔔 Benachrichtigungen → Haken pro Person → **Speichern** (schreibt `sensor…notif_config`). „Test senden" testet nur die App-Auswahl, nicht den Sensor.
- Problem: jedes Gerät schreibt beim App-Start seine lokale Zuordnung ohne Abgleich in den Sensor → veraltetes Gerät setzt tote Dienste zurück.
- **Lösung (#99): Server-Override** `notify_override.json`, gilt für ALLE Personen und Pushes:
  `python3 /config/scripts/reminder_poller.py --set-device mobile_app_ipad_fg mobile_app_iphone_17_pro_max mobile_app_iphone_pita mobile_app_mac_mini_von_fritz`
  Rückgängig: `--clear-device`. Ob ausgeführt → offen.md.

## Tagesübersicht 09:00
- HA-Automation „Familienkalender Tagesübersicht" (YAML aus App: 🔔 → „HA Automation YAML anzeigen"). Liest nur HA-Kalender → **ohne** Geburtstage/Feiertage/MotoGP.
- Titel `📅 <Wochentag>, <T.M.> – <Person>`.

## Push-Optionen
- `tag` zum Ersetzen statt Stapeln (Geburtstage).
- Kein `interruption-level: time-sensitive` (→ regeln.md).

## Fehlersuche
1. `--test-all`: Liste + Test je Dienst, ankommende Nachricht zeigt den richtigen Dienst.
2. `diag.py | tail -20`: welche Dienste der Poller sieht.
3. Termin-Pushes kommen an, Geburtstag nicht → Dienstliste/Override prüfen, nicht iOS-Einstellungen.

## Historie
- Geburtstags-Push ging Okt. 2026 an totes `mobile_app_iphone` (Sensor geclobbert) → ersetzt durch Override.
