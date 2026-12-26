# Regeln & Vorlieben
## Kommunikation
- Deutsch. Nutzer: Fede, Wien (TZ Europe/Vienna).
- Vorschlag erst, wenn Nutzer „Vorschlag vor Umsetzung" verlangt → dann warten.
- Nutzeraussagen ernst nehmen, nicht erneut anzweifeln (Fall: „HA-Pushes kommen an, Gerät = iPhone 17 Pro Max").
- Nie „gelöst" melden ohne Beleg. Erst Diagnose (→ poller.md `diag.py`), dann Fix. Kein Raten in Schleifen.
- UI-Änderungen vor Abschluss im Browser testen (Playwright, `?demo`) – #101 ging ungetestet und kaputt raus.

- HA-Änderungen gegen echtes HA testen, nicht nur nachbauen: `uv pip install homeassistant` (Python 3.14), local_calendar anlegen – #109 scheiterte an ungetesteter HA-Prüfung.

## Terminal
- Nutzer oft mobil; Copy-Paste im HA-Terminal geht nicht → nur kurze, abtippbare Befehle.
- Ziel: kein Terminal nötig (Poller-Selbst-Update, → poller.md).

## Sicherheit
- HA-User `kalender_api` bleibt Nicht-Admin (Security-Audit-Finding) – nie Admin vorschlagen.
- Anthropic-API-Key nur serverseitig in `poller_config.json`.
- HA-Zugriff der App über Nabu-Casa-https.

## Git/Workflow
- Repo `fede-ops/familienkalender`, Branch `claude/touch-long-press-appointments-4oLtM`.
- Ablauf: commit → push (force-with-lease) → PR → **squash-merge ohne Nachfrage**.
- Nach Merge Branch auf `origin/main` zurücksetzen + pushen (Stop-Hook meldet sonst „unpushed").
- Bei Merge-Konflikt: `git rebase origin/main`, force-with-lease, erneut mergen.
- Commit-Footer: `Co-Authored-By` + `Claude-Session`-Zeile (aktuelle Vorgabe des Systems).
- Frischer Container: vor Build `npm ci`.

## Produktentscheidungen
- Fokus/„Nicht stören" respektieren: keine `time-sensitive`-Pushes (#102).
