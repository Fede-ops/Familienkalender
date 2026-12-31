#!/usr/bin/env python3
"""
Familienkalender – Reminder Poller
Läuft auf Home Assistant via shell_command jede Minute.
Liest alle Kalender-Events, findet [remind:X]-Tags in der Beschreibung
und schickt X Minuten vor Beginn eine Push-Benachrichtigung über die
notify.mobile_app_* Dienste der zugeordneten Person.

Die Zuordnung Person → Gerät kommt aus dem Sensor
`sensor.familienkalender_notif_config`, den die PWA befüllt.

Setup: siehe ha_setup.yaml im selben Ordner.
"""

import base64
import json
import os
import re
import socket
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

# ── Konfiguration ────────────────────────────────────────────────────────────
# Token und URL werden aus /config/scripts/poller_config.json gelesen,
# damit sie nach einem curl-Update des Skripts nicht neu eingetragen werden müssen.
# Format: {"ha_url": "http://homeassistant:8123", "ha_token": "eyJ..."}
_CFG_FILE = "/config/scripts/poller_config.json"
try:
    with open(_CFG_FILE, encoding="utf-8") as _f:
        _cfg = json.load(_f)
    HA_URL   = _cfg.get("ha_url",   "http://homeassistant:8123")
    HA_TOKEN = _cfg.get("ha_token", "")
    ANTHROPIC_API_KEY = _cfg.get("anthropic_api_key", "")
except Exception:
    # Fallback: direkt im Skript eintragen (nur wenn poller_config.json fehlt)
    HA_URL   = "http://homeassistant:8123"
    HA_TOKEN = "DEIN_HA_LONG_LIVED_TOKEN"
    ANTHROPIC_API_KEY = ""

if not HA_TOKEN or HA_TOKEN == "DEIN_HA_LONG_LIVED_TOKEN":
    print("FEHLER: Kein HA-Token konfiguriert. Bitte /config/scripts/poller_config.json anlegen.", file=sys.stderr)
    sys.exit(1)

# Fallback-Kalenderliste, falls sensor.familienkalender_entities fehlt.
DEFAULT_CALENDARS = [
    "calendar.fede",
    "calendar.pita",
    "calendar.bebos",
    "calendar.santi",
    "calendar.fede_trabajo",
    "calendar.pita_trabajo",
]
# ─────────────────────────────────────────────────────────────────────────────

SENT_FILE         = "/config/scripts/reminder_sent.json"
NOTIF_CACHE       = "/config/scripts/notif_config_cache.json"
# Sicherungen weiterer Sensoren, die HA nur im Arbeitsspeicher hält und bei
# jedem Neustart verliert (→ _sensor_with_backup).
ENTITIES_BACKUP_FILE = "/config/scripts/entities_backup.json"
BIRTHDAY_DONE_FILE   = "/config/scripts/birthday_done_backup.json"
# Einmalige Ortszeit-Korrektur alter E-Mail-Importe (→ fix_imported_timezones).
IMPORT_CALENDAR = "calendar.bebos"          # Ziel von email_to_calendar.py
TZ_DONE_FILE    = "/config/scripts/tz_fix2_done.json"  # erledigt + alte Werte
TZ_STAMP_FILE   = "/config/scripts/tz_fix2_try.json"   # Zeit + Zahl der Versuche
TZ_RETRY_S      = 5 * 60
TZ_MAX_TRIES    = 12
# Logs, in die HA (shell_command „>> … 2>&1") nur anhängt. Der Poller kürzt sie
# selbst, sonst wachsen sie unbegrenzt (es waren schon 16 MB).
LOG_FILES = ["/config/scripts/reminder_poller.log", "/config/scripts/email_poller.log"]
LOG_MAX_BYTES  = 1_000_000
LOG_KEEP_BYTES = 200_000
# Server-seitiger Override der Benachrichtigungs-Geräte. Ist diese Datei
# vorhanden, nutzt der Poller IMMER diese notify-Dienste — unabhängig vom
# clobber-anfälligen App-Sensor. Setzen: --set-device, entfernen: --clear-device.
NOTIFY_OVERRIDE_FILE = "/config/scripts/notify_override.json"
BIRTHDAY_DATA_FILE = "/config/scripts/birthday_data.json"
DELETED_BIRTHDAYS_FILE = "/config/scripts/deleted_birthdays.json"
TODO_DATA_FILE     = "/config/scripts/todo_data.json"
SHOPPING_DATA_FILE = "/config/scripts/shopping_data.json"
# Dauerhafte Lösch-Merkliste: der hidden_uids-Sensor ist in der App auf 300
# UIDs gedeckelt; bei mehreren Geräten kann eine frisch vorgemerkte UID daraus
# verdrängt werden, bevor der Poller sie löscht. Diese Datei hält jede einmal
# gesehene Lösch-UID fest, bis der Termin wirklich weg ist.
HIDDEN_PENDING_FILE = "/config/scripts/hidden_uids_pending.json"
# Bereits abgearbeitete (gelöschte/nicht mehr vorhandene) Lösch-UIDs — damit der
# dauerhaft ~300 UIDs enthaltende Sensor nicht jeden Lauf einen teuren
# Kalender-Vollabruf auslöst.
HIDDEN_DONE_FILE = "/config/scripts/hidden_uids_done.json"
# Selbst-Update: der Poller aktualisiert seine Skripte einmal täglich von
# GitHub, damit kein manuelles update.sh mehr nötig ist.
SELFUPDATE_STAMP = "/config/scripts/.last_selfupdate"
GITHUB_RAW = "https://raw.githubusercontent.com/fede-ops/familienkalender/main/email-poller"
SET_STATE_SCRIPT = "/config/python_scripts/familienkalender_set_state.py"
SELFUPDATE_FILES = {
    "reminder_poller.py": "/config/scripts/reminder_poller.py",
    "email_to_calendar.py": "/config/scripts/email_to_calendar.py",
    "diag.py": "/config/scripts/diag.py",
    # Allowlist der App-Schreibzugriffe. Nach einer Änderung lädt der Poller
    # die python_scripts in HA neu (python_script.reload) — kein Terminal nötig.
    "familienkalender_set_state.py": SET_STATE_SCRIPT,
}
# Sensor, den die neueste Allowlist enthalten muss. Fehlt er in der Datei auf
# der Box, holt der Poller sie sofort (statt erst beim täglichen Update).
SET_STATE_REQUIRED = "sensor.familienkalender_birthday_done"
# „Gratuliert ✓"-Häkchen aus der App: Schlüssel `Rohname|YYYY-MM-DD`.
BIRTHDAY_DONE_SENSOR = "sensor.familienkalender_birthday_done"
# Nachfass-Erinnerung für noch nicht abgehakte Geburtstage.
BIRTHDAY_MAIN_HOUR = 12
BIRTHDAY_FOLLOWUP_HOUR = 18
ctx = ssl.create_default_context()

REMIND_RE = re.compile(r"\[remind:(\d+)\]")


def ha_get(path):
    req = urllib.request.Request(
        f"{HA_URL}{path}",
        headers={"Authorization": f"Bearer {HA_TOKEN}"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def ha_state(entity_id):
    """Holt einen einzelnen State; gibt None zurück wenn nicht vorhanden."""
    try:
        return ha_get(f"/api/states/{entity_id}")
    except urllib.error.HTTPError:
        return None
    except Exception:
        return None


def notify(service, title, message, data=None):
    """data: optionale Companion-App-Optionen (z.B. tag, push.interruption-level)."""
    body = {"title": title, "message": message}
    if data:
        body["data"] = data
    payload = json.dumps(body).encode()
    req = urllib.request.Request(
        f"{HA_URL}/api/services/notify/{service}",
        data=payload,
        headers={
            "Authorization": f"Bearer {HA_TOKEN}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status in (200, 201)
    except Exception as exc:
        print(f"  notify.{service} Fehler: {exc}", file=sys.stderr)
        return False


def load_sent():
    try:
        with open(SENT_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_sent(sent):
    try:
        with open(SENT_FILE, "w", encoding="utf-8") as f:
            json.dump(sent, f)
    except Exception as exc:
        print(f"  Konnte {SENT_FILE} nicht schreiben: {exc}", file=sys.stderr)


def parse_dt(value):
    """Parst HA-Datumsformate (dateTime ISO oder date) zu naivem datetime."""
    if not value:
        return None
    # Ganztägig: nur Datum → Mitternacht
    if len(value) == 10:
        return datetime.strptime(value, "%Y-%m-%d")
    # dateTime mit evtl. Zeitzone — Zeitzonenoffset abschneiden, lokal annehmen.
    v = value.replace("Z", "")
    v = re.sub(r"[+-]\d{2}:\d{2}$", "", v)
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(v[:19], fmt)
        except ValueError:
            continue
    return None


def _write_if_changed(path, data):
    """JSON-Datei nur schreiben, wenn sich der Inhalt geändert hat (schont die
    SD-Karte — der Poller läuft jede Minute)."""
    text = json.dumps(data, ensure_ascii=False, sort_keys=True)
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except Exception:
        pass
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception as exc:
        print(f"  Konnte {path} nicht schreiben: {exc}", file=sys.stderr)


def _sensor_with_backup(entity, backup_file, label, valid, state_of, legacy=None):
    """Liest einen App-Sensor und hält ihn über HA-Neustarts am Leben.

    HA hält per python_script gesetzte Sensoren nur im Arbeitsspeicher. Nach
    einem Neustart fehlen sie, bis die App sie neu schreibt.
    - Sensor vorhanden und gültig → Attribute auf Disk sichern, zurückgeben.
    - Sensor fehlt → Sicherung EINMAL nach HA zurückschreiben (mit dem
      ursprünglichen ts, damit die App ihn nicht als „neuer" missversteht) und
      zurückgeben. Ab dem nächsten Lauf ist der Sensor wieder da → keine
      Meldung pro Minute mehr.
    legacy: wandelt ein altes Sicherungsformat in das Attribut-Format um."""
    st = ha_state(entity)
    if st is not None:
        attrs = st.get("attributes") or {}
        if valid(attrs):
            _write_if_changed(backup_file, attrs)
        return attrs
    try:
        with open(backup_file, encoding="utf-8") as f:
            saved = json.load(f)
    except Exception:
        return None
    if legacy:
        saved = legacy(saved)
    if not isinstance(saved, dict) or not valid(saved):
        return None
    try:
        _ha_set_state(entity, state_of(saved), saved)
        print(f"  {label}: Sensor nach HA-Neustart aus Sicherung wiederhergestellt.")
    except Exception as exc:
        print(f"  {label}: Wiederherstellung fehlgeschlagen: {exc}", file=sys.stderr)
    return saved


def get_calendars():
    attrs = _sensor_with_backup(
        "sensor.familienkalender_entities", ENTITIES_BACKUP_FILE, "Kalenderliste",
        valid=lambda a: isinstance(a.get("entities"), list) and bool(a.get("entities")),
        state_of=lambda a: str(a.get("ts") or len(a["entities"])),
    )
    ents = (attrs or {}).get("entities")
    if isinstance(ents, list) and ents:
        return ents
    return DEFAULT_CALENDARS


def _load_notify_override():
    """Liste der notify-Dienste aus dem Override (oder None)."""
    try:
        with open(NOTIFY_OVERRIDE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        svcs = data.get("services") if isinstance(data, dict) else data
        svcs = [s for s in svcs if isinstance(s, str)] if isinstance(svcs, list) else []
        return svcs or None
    except Exception:
        return None


def _raw_member_services():
    # Ältere Poller-Versionen speicherten im Cache nur das memberServices-Dict.
    def legacy(d):
        if isinstance(d, dict) and "memberServices" not in d:
            return {"memberServices": d, "ts": int(datetime.now().timestamp() * 1000)}
        return d
    attrs = _sensor_with_backup(
        "sensor.familienkalender_notif_config", NOTIF_CACHE, "Benachrichtigungs-Zuordnung",
        valid=lambda a: isinstance(a.get("memberServices"), dict) and bool(a.get("memberServices")),
        state_of=lambda a: str(len(a["memberServices"])),
        legacy=legacy,
    )
    ms = (attrs or {}).get("memberServices")
    return ms if isinstance(ms, dict) else {}


def get_member_services():
    """Person→Geräte-Zuordnung. Ist ein Override gesetzt (--set-device), gehen
    ALLE Benachrichtigungen an die Override-Dienste — unabhängig vom App-Sensor,
    der von mehreren Geräten überschrieben werden kann."""
    ms = _raw_member_services()
    override = _load_notify_override()
    if override:
        keys = list(ms.keys()) if ms else list(get_calendars())
        return {k: list(override) for k in keys}
    return ms


def get_hidden_uids():
    st = ha_state("sensor.familienkalender_hidden_uids")
    if not st:
        return set()
    uids = (st.get("attributes") or {}).get("uids")
    return set(uids) if isinstance(uids, list) else set()


def get_restored_uids():
    """UIDs, die in der App wieder hergestellt wurden — die NICHT löschen."""
    st = ha_state("sensor.familienkalender_hidden_uids")
    r = (st.get("attributes") or {}).get("restored") if st else None
    return set(r) if isinstance(r, list) else set()


# ── WebSocket (nur so lassen sich Kalendereinträge löschen) ──────────────────
# Home Assistant hat KEINEN REST-Service calendar.delete_event — das geht nur
# über die WebSocket-API. Installierte iOS-PWAs dürfen aber keine WebSocket-
# Verbindung zu einem fremden Server öffnen ("The operation is insecure").
# Deshalb übernimmt der Poller (läuft lokal auf HA) das Löschen: Die App merkt
# sich gelöschte UIDs in sensor.familienkalender_hidden_uids, der Poller löscht
# sie physisch. Reiner stdlib-Client — keine Zusatz-Abhängigkeit nötig.

def _ws_send(sock, text):
    payload = text.encode("utf-8")
    header = bytearray([0x81])            # FIN + Text-Opcode
    mask = os.urandom(4)
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header += n.to_bytes(2, "big")
    else:
        header.append(0x80 | 127)
        header += n.to_bytes(8, "big")
    header += mask
    sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))


def _ws_recv(sock):
    def readn(n):
        data = b""
        while len(data) < n:
            chunk = sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("WebSocket geschlossen")
            data += chunk
        return data
    b0, b1 = readn(2)
    opcode = b0 & 0x0F
    ln = b1 & 0x7F
    if ln == 126:
        ln = int.from_bytes(readn(2), "big")
    elif ln == 127:
        ln = int.from_bytes(readn(8), "big")
    mask = readn(4) if (b1 & 0x80) else b""
    payload = readn(ln)
    if mask:
        payload = bytes(p ^ mask[i % 4] for i, p in enumerate(payload))
    if opcode == 0x8:
        raise ConnectionError("WebSocket-Close")
    if opcode in (0x9, 0xA):      # Ping/Pong → nächste echte Nachricht
        return _ws_recv(sock)
    return payload.decode("utf-8", "replace")


def ws_run(commands):
    """commands: Liste von Befehl-Dicts (ohne 'id'). Gibt Liste von (bool ok)
    in gleicher Reihenfolge zurück. Öffnet EINE Verbindung für alle Befehle."""
    if not commands:
        return []
    u = urlparse(HA_URL)
    host = u.hostname
    port = u.port or (443 if u.scheme == "https" else 80)
    sock = socket.create_connection((host, port), timeout=15)
    try:
        if u.scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((
            f"GET /api/websocket HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode())
        resp = b""
        # Byteweise lesen: HA schickt „auth_required" oft im selben TCP-Paket.
        # Ein größerer Block würde es mitlesen und verwerfen → Verbindung hängt,
        # bis HA sie schließt („WebSocket-Close").
        while not resp.endswith(b"\r\n\r\n"):
            chunk = sock.recv(1)
            if not chunk:
                raise ConnectionError("Handshake fehlgeschlagen")
            resp += chunk
        if b" 101 " not in resp.split(b"\r\n", 1)[0]:
            raise ConnectionError("Kein 101-Upgrade")
        _ws_recv(sock)                                             # auth_required
        _ws_send(sock, json.dumps({"type": "auth", "access_token": HA_TOKEN}))
        if json.loads(_ws_recv(sock)).get("type") != "auth_ok":
            raise ConnectionError("WebSocket-Auth fehlgeschlagen")
        results = [False] * len(commands)
        for i, cmd in enumerate(commands, start=1):
            _ws_send(sock, json.dumps({"id": i, **cmd}))
            while True:
                msg = json.loads(_ws_recv(sock))
                if msg.get("type") == "result" and msg.get("id") == i:
                    results[i - 1] = bool(msg.get("success"))
                    if not results[i - 1]:
                        print(f"  HA lehnt {cmd.get('type')} ab: "
                              f"{(msg.get('error') or {}).get('message')}", file=sys.stderr)
                    break
        return results
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _load_pending_hidden():
    try:
        with open(HIDDEN_PENDING_FILE, encoding="utf-8") as f:
            data = json.load(f)
        p = data.get("pending") if isinstance(data, dict) else data
        return set(p) if isinstance(p, list) else set()
    except Exception:
        return set()


def _save_pending_hidden(pending):
    try:
        with open(HIDDEN_PENDING_FILE, "w", encoding="utf-8") as f:
            json.dump({"pending": sorted(pending)}, f)
    except Exception as exc:
        print(f"  Konnte {HIDDEN_PENDING_FILE} nicht schreiben: {exc}", file=sys.stderr)


def _load_done_hidden():
    """UIDs, die bereits gelöscht ODER bestätigt nicht mehr vorhanden sind.
    Werden NICHT erneut gegen alle Kalender geprüft — spart den teuren
    460-Tage-Abruf bei jedem Lauf (der hidden_uids-Sensor wird von der App
    dauerhaft mit ~300 längst erledigten UIDs neu befüllt)."""
    try:
        with open(HIDDEN_DONE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        d = data.get("done") if isinstance(data, dict) else data
        return set(d) if isinstance(d, list) else set()
    except Exception:
        return set()


def _save_done_hidden(done):
    try:
        with open(HIDDEN_DONE_FILE, "w", encoding="utf-8") as f:
            # Nur die jüngsten 2000 behalten — bleibt klein, reicht als Filter.
            json.dump({"done": sorted(done)[-2000:]}, f)
    except Exception as exc:
        print(f"  Konnte {HIDDEN_DONE_FILE} nicht schreiben: {exc}", file=sys.stderr)


def process_hidden_calendar_deletes(calendars):
    """Löscht physisch alle Termine, die die App als gelöscht markiert hat.

    Robust gegen das 300er-Cap und Multi-Device-Überschreiben des
    hidden_uids-Sensors: Jede einmal gesehene Lösch-UID wird auf Disk gemerkt
    (HIDDEN_PENDING_FILE) und so lange erneut versucht, bis der zugehörige
    Termin wirklich verschwunden ist.

    Performance: Bereits erledigte UIDs (HIDDEN_DONE_FILE) werden übersprungen.
    Der hidden_uids-Sensor enthält dauerhaft ~300 längst gelöschte UIDs; ohne
    diesen Filter würde JEDER Minutenlauf alle Kalender über 460 Tage abrufen
    und könnte den Poller in den HA-Timeout treiben (→ keine Erinnerungen)."""
    restored = get_restored_uids()
    done = _load_done_hidden()
    # Sensor ∪ Disk-Merkliste, ohne wiederhergestellte und bereits erledigte.
    pending = (get_hidden_uids() | _load_pending_hidden()) - restored - done
    if not pending:
        return  # nichts Neues → KEIN teurer Kalenderabruf
    now = datetime.now()
    start = (now - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%S")
    end = (now + timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%S")
    present = {}          # uid -> entity_id  (Termin existiert noch)
    fetch_failed = False  # bei Abruf-Fehlern nichts vorschnell als „erledigt" werfen
    for cal in calendars:
        try:
            for ev in ha_get(f"/api/calendars/{cal}?start={start}&end={end}"):
                u = ev.get("uid")
                if u in pending:
                    present.setdefault(u, cal)
        except Exception:
            fetch_failed = True
            continue
    deleted_ok = set()
    if present:
        pairs = list(present.items())  # (uid, entity_id)
        try:
            res = ws_run([{"type": "calendar/event/delete", "entity_id": e, "uid": u}
                          for u, e in pairs])
            deleted_ok = {pairs[i][0] for i, ok in enumerate(res) if ok}
            if deleted_ok:
                print(f"  Kalender: {len(deleted_ok)} verborgene(r) Termin(e) physisch gelöscht.")
        except Exception as exc:
            print(f"  Kalender-WS-Löschung fehlgeschlagen: {exc}", file=sys.stderr)
    if fetch_failed:
        # Nichts vorschnell als erledigt werfen — nur bestätigte Löschungen.
        done |= deleted_ok
        new_pending = pending - deleted_ok
    else:
        # Gelöschte UND nicht mehr auffindbare UIDs gelten als erledigt und
        # werden künftig übersprungen (kein erneuter Kalenderabruf).
        gone = pending - set(present.keys())
        done |= deleted_ok | gone
        new_pending = set(present.keys()) - deleted_ok
    _save_pending_hidden(new_pending)
    _save_done_hidden(done)


def delete_uids_cli(uids):
    """Einmalig: bestimmte UID(s) in allen Kalendern suchen und physisch löschen.
    Aufruf: python3 reminder_poller.py --delete <uid> [<uid> ...]"""
    wanted = set(uids)
    calendars = get_calendars()
    now = datetime.now()
    start = (now - timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%S")
    end = (now + timedelta(days=800)).strftime("%Y-%m-%dT%H:%M:%S")
    pairs = []
    for cal in calendars:
        try:
            for ev in ha_get(f"/api/calendars/{cal}?start={start}&end={end}"):
                if ev.get("uid") in wanted:
                    pairs.append((cal, ev["uid"], ev.get("summary", "?")))
        except Exception as exc:
            print(f"  {cal}: Abruf fehlgeschlagen: {exc}", file=sys.stderr)
    if not pairs:
        print("Keine passenden Termine gefunden (evtl. bereits gelöscht).")
        return
    res = ws_run([{"type": "calendar/event/delete", "entity_id": e, "uid": u} for e, u, _ in pairs])
    for (cal, u, summ), ok in zip(pairs, res):
        print(f"  {'✓ gelöscht' if ok else '✗ FEHLER'}: {summ} [{cal} / {u}]")


def test_notify_cli():
    """Sendet an jedes konfigurierte Gerät eine Test-Benachrichtigung und zeigt,
    ob HA sie annimmt. Trennt 'Logik/Dienstname' von 'Zustellung aufs Gerät':
    ✓ = HA akzeptiert (kommt sie trotzdem nicht an → Geräte-/App-Einstellung);
    ✗ = Dienstname stimmt nicht (in der App unter Benachrichtigungen prüfen)."""
    ms = get_member_services()
    svcs = sorted({s for v in ms.values() if isinstance(v, list) for s in v})
    if not svcs:
        print("Keine notify-Dienste in memberServices gefunden.")
        return
    print(f"Teste {len(svcs)} Dienst(e) — jetzt auf den Geräten schauen:")
    for svc in svcs:
        ok = notify(svc, "🎂 Test Familienkalender",
                    "Wenn du das siehst, funktioniert der Versand.")
        print(f"  {'✓ HA akzeptiert' if ok else '✗ FEHLER (Dienstname?)'}: notify.{svc}")


def test_all_notify_cli():
    """Listet ALLE in HA registrierten mobile_app-notify-Dienste und schickt an
    jeden eine Test-Nachricht, in der der Dienstname steht. So lässt sich der
    richtige (aktuelle) Gerätename finden, falls der konfigurierte veraltet ist:
    Der Dienst, dessen Nachricht auf dem Handy ankommt, ist der richtige."""
    try:
        domains = ha_get("/api/services")
    except Exception as exc:
        print(f"Konnte Dienste nicht laden: {exc}", file=sys.stderr)
        return
    notify_svcs = {}
    for dom in domains:
        if dom.get("domain") == "notify":
            notify_svcs = dom.get("services") or {}
            break
    mobile = sorted(s for s in notify_svcs if s.startswith("mobile_app_"))
    if not mobile:
        print("KEINE mobile_app-Dienste in HA gefunden — es ist kein Gerät mit")
        print("der Home-Assistant-App registriert. In der HA-App auf dem iPhone")
        print("anmelden/Benachrichtigungen aktivieren, dann erneut testen.")
        return
    configured = sorted({s for v in get_member_services().values()
                         if isinstance(v, list) for s in v})
    print(f"In HA registrierte Handy-Dienste ({len(mobile)}):")
    for s in mobile:
        tag = "  ← aktuell konfiguriert" if s in configured else ""
        print(f"  - notify.{s}{tag}")
    print("\nSende an JEDEN eine Test-Nachricht (Dienstname steht in der Nachricht):")
    for s in mobile:
        ok = notify(s, "🎂 Familienkalender Test", f"von notify.{s}")
        print(f"  {'✓' if ok else '✗'} notify.{s}")
    print("\n→ Schau aufs Handy: Welche Test-Nachricht kommt an? Dieser Dienst")
    print("  ist der richtige — den dann in der App (Benachrichtigungen) zuordnen.")


def set_device_cli(services):
    """Setzt den server-seitigen Geräte-Override. ALLE Benachrichtigungen
    (Geburtstage, Termine, To-Dos) gehen danach an diese notify-Dienste —
    unabhängig von der App. Beendet das Überschreiben durch andere Geräte."""
    svcs = [s.replace("notify.", "").strip() for s in services if s.strip()]
    if not svcs:
        print("Kein Dienst angegeben. Beispiel:")
        print("  python3 reminder_poller.py --set-device mobile_app_iphone_17_pro_max")
        return
    try:
        with open(NOTIFY_OVERRIDE_FILE, "w", encoding="utf-8") as f:
            json.dump({"services": svcs}, f)
    except Exception as exc:
        print(f"Schreiben fehlgeschlagen: {exc}", file=sys.stderr)
        return
    print(f"✓ Override gesetzt. ALLE Benachrichtigungen gehen jetzt an: "
          f"{', '.join('notify.' + s for s in svcs)}")
    print("  (Überschreibt die App-Konfiguration server-seitig — kein Clobbering mehr.)")
    print("Sende jetzt eine Test-Nachricht:")
    for s in svcs:
        ok = notify(s, "🎂 Familienkalender",
                    f"Override aktiv — Benachrichtigungen kommen ab jetzt hier an (notify.{s}).")
        print(f"  {'✓ gesendet' if ok else '✗ FEHLER (Dienstname?)'}: notify.{s}")
    print("Rückgängig machen: python3 reminder_poller.py --clear-device")


def fix_times_cli():
    """Ortszeit-Korrektur sofort ausführen und das Ergebnis anzeigen."""
    print("Bereits erledigt." if os.path.exists(TZ_DONE_FILE) else "Korrigiere …")
    fix_imported_timezones(force=True)
    now = datetime.now()
    a, b = (d.strftime("%Y-%m-%dT%H:%M:%S") for d in (now, now + timedelta(days=60)))
    print("Stand (Ortszeit):")
    for ev in ha_get(f"/api/calendars/{IMPORT_CALENDAR}?start={a}&end={b}"):
        st = parse_iso_aware((ev.get("start") or {}).get("dateTime") or "")
        en = parse_iso_aware((ev.get("end") or {}).get("dateTime") or "")
        if not st or not en:
            continue
        desc = ev.get("description") or ""
        z1 = re.search(r"\[tz:([^\]]+)\]", desc)
        z2 = re.search(r"\[tz_end:([^\]]+)\]", desc) or z1
        if z1:
            st, en = st.astimezone(_zone(z1.group(1))), en.astimezone(_zone(z2.group(1)))
        print(f" {st:%d.%m. %H:%M}-{en:%H:%M} {'ok ' if z1 else 'Wien'} {(ev.get('summary') or '')[:28]}")


def clear_device_cli():
    try:
        os.remove(NOTIFY_OVERRIDE_FILE)
        print("✓ Override entfernt — es gilt wieder die App-Konfiguration.")
    except FileNotFoundError:
        print("Kein Override gesetzt (nichts zu tun).")
    except Exception as exc:
        print(f"Fehler: {exc}", file=sys.stderr)


def process_calendar_ops():
    """Wendet in der App bearbeitete Termine an (Update am selben Termin) —
    die iOS-PWA kann update_event nicht selbst über WebSocket ausführen."""
    st = ha_state("sensor.familienkalender_calendar_ops")
    ops = (st.get("attributes") or {}).get("ops") if st else None
    if not isinstance(ops, list) or not ops:
        return
    valid = [o for o in ops if isinstance(o, dict) and o.get("type") == "update"
             and o.get("entity_id") and o.get("uid") and isinstance(o.get("event"), dict)]
    if not valid:
        return
    try:
        res = ws_run([{"type": "calendar/event/update", "entity_id": o["entity_id"],
                       "uid": o["uid"], "event": o["event"]} for o in valid])
    except Exception as exc:
        print(f"  Kalender-Update fehlgeschlagen: {exc}", file=sys.stderr)
        return
    done_ids = {valid[i].get("id") for i, ok in enumerate(res) if ok}
    if not done_ids:
        return
    # Frisch einlesen, damit parallel neu hinzugekommene Ops erhalten bleiben.
    st2 = ha_state("sensor.familienkalender_calendar_ops")
    ops2 = (st2.get("attributes") or {}).get("ops") if st2 else ops
    remaining = [o for o in ops2 if isinstance(o, dict) and o.get("id") not in done_ids]
    try:
        _ha_set_state("sensor.familienkalender_calendar_ops", len(remaining),
                      {"ops": remaining, "ts": int(datetime.now().timestamp() * 1000)})
        print(f"  Kalender: {len(done_ids)} Termin(e) aktualisiert.")
    except Exception as exc:
        print(f"  Kalender-Ops-Schreiben fehlgeschlagen: {exc}", file=sys.stderr)


# ── KI-Kategorisierung ("Hausverstand") ──────────────────────────────────────
# To-Dos, die die stichwortbasierte Kategorisierung der App in "sonstiges" legt,
# ordnet der Poller per Claude einer passenden Kategorie zu. Der API-Key liegt in
# poller_config.json (bleibt serverseitig). Verarbeitete Items bekommen aiCat=true,
# damit die App die Kategorie nicht wieder mit Stichwörtern überschreibt.

TODO_CATS = {
    "medizin": "Klinische/medizinische Fachaufgaben (Krankenhaus, OP, Arztbrief), auch Hebamme/Schwangerschaft/Geburt",
    "gesundheit": "Persönliche Gesundheit: Arzttermine, Medikamente, Sport, Vorsorge",
    "smarthome": "Smart Home, Home Assistant, Sensoren, Zigbee, Automationen",
    "technologie": "Technik, Computer, Software, Elektronik, IT",
    "vertrieb": "Vertrieb, Verkauf, Angebote, Kunden, Business",
    "natur": "Garten, Pflanzen, Natur, Draußen-Arbeiten",
    "freizeit": "Freizeit, Hobby, Ausflug, Reise, Veranstaltung, Kino",
    "familie": "Familie, Kinder, Freunde; jemanden anrufen/schreiben/fragen, soziale Erledigungen, Geschenke",
    "finanzen": "Geld, Bank, abheben, Rechnungen, Versicherung, Steuer, Behörde, Amt",
    "haushalt": "Haushalt: Reinigung, Reparatur, Müll, Dinge fürs Haus besorgen",
    "mitnehmen": "Etwas mitnehmen/einpacken für unterwegs",
    "sonstiges": "Passt in keine der anderen Kategorien",
}


def _ha_set_state(entity_id, state, attributes):
    payload = json.dumps({"state": str(state), "attributes": attributes}).encode()
    req = urllib.request.Request(
        f"{HA_URL}/api/states/{entity_id}", data=payload,
        headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status in (200, 201)


def _claude_categorize(titles, cats, noun="Aufgabe"):
    if not ANTHROPIC_API_KEY or not titles:
        return {}
    catlist = "\n".join(f"- {k}: {v}" for k, v in cats.items())
    prompt = (
        f"Ordne jeden Eintrag ({noun}) genau EINER Kategorie zu. Antworte AUSSCHLIESSLICH als "
        "JSON-Objekt {\"Eintrag wortgleich\": \"kategorie_schluessel\"}, ohne weiteren Text.\n\n"
        f"Kategorien (Schlüssel: Beschreibung):\n{catlist}\n\n"
        "Einträge:\n" + "\n".join(f"- {t}" for t in titles)
    )
    payload = json.dumps({
        "model": "claude-haiku-4-5-20251001",
        "max_tokens": 1024,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=payload,
        headers={"Content-Type": "application/json", "x-api-key": ANTHROPIC_API_KEY,
                 "anthropic-version": "2023-06-01"},
    )
    try:
        with urllib.request.urlopen(req, context=ssl.create_default_context(), timeout=30) as resp:
            raw = json.loads(resp.read())["content"][0]["text"]
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        return json.loads(m.group()) if m else {}
    except Exception as exc:
        print(f"  KI-Kategorisierung Fehler: {exc}", file=sys.stderr)
        return {}


def _zone(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name) if isinstance(name, str) and name else None
    except Exception:
        return None


def _tz_differs_from_vienna(zone_name, dt):
    z, vie = _zone(zone_name), _zone("Europe/Vienna")
    if not z or not vie or dt is None:
        return False
    return dt.astimezone(z).utcoffset() != dt.astimezone(vie).utcoffset()


def _claude_json(prompt, max_tokens=1500):
    """Claude-Aufruf, Antwort als JSON-Objekt. None bei Fehler (≠ leeres Ergebnis)."""
    if not ANTHROPIC_API_KEY:
        return None
    payload = json.dumps({
        "model": "claude-haiku-4-5-20251001",
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=payload,
        headers={"Content-Type": "application/json", "x-api-key": ANTHROPIC_API_KEY,
                 "anthropic-version": "2023-06-01"},
    )
    try:
        with urllib.request.urlopen(req, context=ssl.create_default_context(), timeout=30) as resp:
            raw = json.loads(resp.read())["content"][0]["text"]
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        return json.loads(m.group()) if m else {}
    except Exception as exc:
        print(f"  Ortszeit-KI Fehler: {exc}", file=sys.stderr)
        return None


def fix_imported_timezones(force=False):
    """Korrigiert EINMALIG Termine, die der E-Mail-Import falsch gespeichert hat.

    Bis Dez. 2026 legte der Import jede gedruckte Uhrzeit als Wiener Zeit ab,
    auch bei Flügen/Unterkünften im Ausland (07:00 New York → 07:00 Wien, am
    Handy in New York also 01:00). Hier wird die Wiener Wanduhrzeit derselben
    Termine als Ortszeit gesetzt und `[tz:Zone]` (+ `[tz_end:Zone]`) ergänzt.
    Nur Import-Kalender, nur künftige Termine, nur einmal: Neue Importe sind
    bereits richtig und dürfen nicht nochmals verschoben werden. Bei Fehlern
    oder unvollständiger Claude-Antwort neuer Versuch nach 5 min (max. 12×);
    schon markierte Termine werden übersprungen. force ignoriert die Wartezeit."""
    vienna = _zone("Europe/Vienna")
    if os.path.exists(TZ_DONE_FILE) or not ANTHROPIC_API_KEY or not vienna:
        return
    now = datetime.now()
    tries = 0
    try:
        with open(TZ_STAMP_FILE, encoding="utf-8") as f:
            last = json.load(f)
        tries = int(last["tries"])
        if not force and now.timestamp() - float(last["ts"]) < TZ_RETRY_S:
            return
    except Exception:
        pass
    tries += 1
    with open(TZ_STAMP_FILE, "w", encoding="utf-8") as f:
        json.dump({"ts": now.timestamp(), "tries": tries}, f)
    start = now.strftime("%Y-%m-%dT%H:%M:%S")
    end = (now + timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%S")
    cands = [ev for ev in ha_get(f"/api/calendars/{IMPORT_CALENDAR}?start={start}&end={end}")
             if ev.get("uid") and (ev.get("start") or {}).get("dateTime")
             and (ev.get("end") or {}).get("dateTime")
             and "[tz:" not in (ev.get("description") or "")
             and not ev.get("rrule") and not ev.get("recurrence_id")]

    result = {}
    if cands:
        lines = [json.dumps({"id": i, "summary": ev.get("summary") or "",
                             "location": ev.get("location") or "",
                             "description": (ev.get("description") or "")[:200]},
                            ensure_ascii=False) for i, ev in enumerate(cands)]
        result = _claude_json(
            "Die folgenden Kalendertermine gehören einer Familie in Wien. Gib für "
            "JEDEN Termin die IANA-Zeitzone an, in der er beginnt (tz) und endet "
            "(tz_end). Bei Flügen: Zone des Abflug- bzw. Zielflughafens. Ohne "
            "erkennbaren Ort oder im Zweifel: Europe/Vienna. Nur gültige IANA-Namen "
            "(Atlanta ist America/New_York). Keine id auslassen. Antworte "
            "AUSSCHLIESSLICH als JSON-Objekt "
            '{"<id>": {"tz": "…", "tz_end": "…"}}.\n\n'
            + "\n".join(lines), max_tokens=3000)
        if result is None:
            return  # Fehler → später erneut

    ops, backup, open_items = [], [], []
    for i, ev in enumerate(cands):
        val = result.get(str(i))
        tz_s = val.get("tz") if isinstance(val, dict) else None
        tz_e = (val.get("tz_end") or tz_s) if isinstance(val, dict) else None
        if not _zone(tz_s) or not _zone(tz_e):
            # Ausgelassen oder ungültige Zone → nicht als erledigt werten.
            open_items.append(ev.get("summary") or "?")
            continue
        st = parse_iso_aware(ev["start"]["dateTime"])
        en = parse_iso_aware(ev["end"]["dateTime"])
        if not st or not en:
            continue
        if not (_tz_differs_from_vienna(tz_s, st) or _tz_differs_from_vienna(tz_e, en)):
            continue
        # Gleiche Wanduhrzeit, aber in der Zone des Ortes. Gesendet wird UTC: HA
        # lehnt Start/Ende mit unterschiedlichem Offset ab (Flug über Zonen).
        new_st = st.astimezone(vienna).replace(tzinfo=_zone(tz_s))
        new_en = en.astimezone(vienna).replace(tzinfo=_zone(tz_e))
        if new_en <= new_st:
            print(f"  Ortszeit übersprungen (Ende vor Beginn): {ev.get('summary')}")
            continue
        tags = f"[tz:{tz_s}]" + (f"\n[tz_end:{tz_e}]" if tz_e != tz_s else "")
        desc = ev.get("description") or ""
        event = {"summary": ev.get("summary") or "", "dtstart": new_st.astimezone(timezone.utc).isoformat(),
                 "dtend": new_en.astimezone(timezone.utc).isoformat(), "description": f"{desc}\n{tags}" if desc else tags}
        if ev.get("location"):
            event["location"] = ev["location"]
        ops.append({"type": "calendar/event/update", "entity_id": IMPORT_CALENDAR,
                    "uid": ev["uid"], "event": event})
        backup.append({"uid": ev["uid"], "summary": ev.get("summary"),
                       "alt": [ev["start"]["dateTime"], ev["end"]["dateTime"]],
                       "neu": [event["dtstart"], event["dtend"]]})
    if ops:
        res = ws_run(ops)
        for b, ok in zip(backup, res):
            print(f"  Ortszeit {'korrigiert' if ok else 'FEHLER'}: {b['summary']} "
                  f"{b['alt'][0]} → {b['neu'][0]}")
        open_items += [b["summary"] for b, ok in zip(backup, res) if not ok]
    if open_items:
        print(f"  Ortszeit noch offen (Versuch {tries}/{TZ_MAX_TRIES}): {', '.join(open_items)}")
        if tries < TZ_MAX_TRIES:
            return
    _write_if_changed(TZ_DONE_FILE, {"done": now.isoformat(), "events": backup})


def parse_iso_aware(value):
    """ISO-Zeit mit Offset → aware datetime (None bei Fehler)."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


SHOPPING_CATS = {
    "obst": "Frisches Obst, Gemüse, Kräuter, Salat",
    "milch": "Milchprodukte, Käse, Eier, gekühlte Ware",
    "fleisch": "Fleisch, Wurst, Fisch, Meeresfrüchte",
    "backwaren": "Brot, Gebäck, Mehl, Nudeln, Reis, Müsli, Hülsenfrüchte",
    "tiefkuehl": "Tiefkühlware, Eis",
    "konserven": "Konserven, Saucen, Gewürze, Öl, Süßes, Snacks, haltbare Vorräte",
    "getraenke": "Getränke, Kaffee, Tee",
    "haushalt": "Putzmittel, Hygiene, Körperpflege, Baby, Tier, Schreibwaren, Haushaltsartikel",
    "sonstiges": "Passt in keine der anderen Kategorien",
}


def ai_categorize_todos():
    _ai_categorize_list("sensor.familienkalender_todos", "title", TODO_CATS, "Aufgabe")


def ai_categorize_shopping():
    _ai_categorize_list("sensor.familienkalender_shopping", "name", SHOPPING_CATS,
                        "Artikel einer Einkaufsliste, auch englisch/spanisch")


def _ai_categorize_list(entity, field, cats, noun):
    """Ordnet Einträge aus „sonstiges" einmalig per Claude ein (aiCat=true)."""
    if not ANTHROPIC_API_KEY:
        return
    st = ha_state(entity)
    items = (st.get("attributes") or {}).get("items") if st else None
    if not isinstance(items, list):
        return
    pending = [it for it in items
               if isinstance(it, dict) and it.get(field)
               and it.get("category") == "sonstiges" and not it.get("aiCat")]
    if not pending:
        return
    mapping = _claude_categorize([it[field] for it in pending], cats, noun)
    if not mapping:
        return
    # Frisch einlesen, um parallele App-Änderungen nicht zu überschreiben.
    st2 = ha_state(entity)
    items2 = (st2.get("attributes") or {}).get("items") if st2 else items
    if not isinstance(items2, list):
        items2 = items
    by_id = {it.get("id"): it for it in items2 if isinstance(it, dict)}
    changed = 0
    for it in pending:
        target = by_id.get(it.get("id"))
        if not target or target.get("category") != "sonstiges":
            continue
        target["aiCat"] = True                       # nicht erneut anfragen
        key = mapping.get(it[field])
        if key in cats and key != "sonstiges":
            target["category"] = key
            changed += 1
    ts = int(datetime.now().timestamp() * 1000)
    try:
        _ha_set_state(entity, len(items2), {"items": items2, "ts": ts})
        if changed:
            print(f"  KI-Kategorisierung: {changed} Eintrag/Einträge einsortiert ({noun.split()[0]}).")
    except Exception as exc:
        print(f"  KI-Kategorisierung Schreiben fehlgeschlagen: {exc}", file=sys.stderr)


def extract_birth_year(description, occ_month, occ_day):
    """Liest das echte Geburtsjahr aus dem DESCRIPTION-Feld.

    Birthday-Apps (z.B. BirthdaysPro) kodieren das volle Geburtsdatum im
    Notizen-/Beschreibungsfeld, z.B.:
        tech=oad1432|20250923104456+0200|19910601|birthday|1|Ferdi|Solar
    Der Token 19910601 = YYYYMMDD ist das Geburtsdatum. DTSTART enthält nur
    das nächste Vorkommen (aktuelles/nächstes Jahr), nicht das Geburtsjahr.
    """
    if not description:
        return None
    desc = description.replace("\\n", "\n").replace("\\,", ",").replace("\\\\", "\\")
    cur_year = datetime.now().year
    tokens = re.split(r"[|;,\s]+", desc)
    # Bevorzugt: reiner 8-stelliger YYYYMMDD-Token, dessen Monat/Tag exakt zum
    # Vorkommen passt — so treffen wir das Geburtsdatum, nicht einen Zeitstempel.
    for token in tokens:
        m = re.match(r"^(\d{4})(\d{2})(\d{2})$", token)
        if not m:
            continue
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1900 <= y <= cur_year and mo - 1 == occ_month and d == occ_day:
            return y
    # Fallback: erster plausible YYYYMMDD-Token mit Jahr < aktuelles Jahr.
    for token in tokens:
        m = re.match(r"^(\d{4})(\d{2})(\d{2})$", token)
        if not m:
            continue
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1900 <= y < cur_year and 1 <= mo <= 12 and 1 <= d <= 31:
            return y
    return None


def parse_birthday_ics(raw_bytes):
    """Parst iCloud-Geburtstags-ICS; gibt Liste von {name, month, day, year?} zurück."""
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Gefaltete Fortsetzungszeilen (Zeile beginnt mit Space/Tab) zusammenführen.
    text = re.sub(r"\n[ \t]", "", text)

    results, seen, in_event, props = [], set(), False, {}
    for line in text.split("\n"):
        line = line.rstrip()
        if line == "BEGIN:VEVENT":
            in_event, props = True, {}
        elif line == "END:VEVENT":
            in_event = False
            if "SUMMARY" not in props or "DTSTART" not in props:
                continue
            # Accept events with RRULE:FREQ=YEARLY OR plain all-day events (8-digit date)
            dtstart = props["DTSTART"].strip()
            m = re.match(r"(\d{4})(\d{2})(\d{2})$", dtstart)
            if not m:
                continue
            ics_year, month, day = int(m.group(1)), int(m.group(2)) - 1, int(m.group(3))
            name = props["SUMMARY"].replace("\\n", "\n").replace("\\,", ",").replace("\\\\", "\\")
            name = re.sub(r"\s*\([^)]*\)", "", name)
            name = re.sub(r"\s*[-–]\s*(Geburtstag|Birthday|Cumpleaños|Anniversaire).*", "", name, flags=re.IGNORECASE).strip()
            key = f"{name}|{month}|{day}"
            if key not in seen:
                seen.add(key)
                entry: dict = {"name": name, "month": month, "day": day}
                # Geburtsjahr: 1. aus DESCRIPTION (volles Geburtsdatum), 2. aus
                # DTSTART falls historisch plausibel (manche Feeds nutzen das).
                cur_year = datetime.now().year
                year = extract_birth_year(props.get("DESCRIPTION", ""), month, day)
                if year is None and 1900 <= ics_year < cur_year:
                    year = ics_year
                if year is not None:
                    entry["year"] = year
                results.append(entry)
        elif in_event:
            ci = line.find(":")
            if ci == -1:
                continue
            name_params, value = line[:ci], line[ci + 1:]
            si = name_params.find(";")
            base = (name_params[:si] if si != -1 else name_params).upper()
            props[base] = value
    return results


def _write_birthdays(birthdays):
    """Schreibt Geburtstage in HA-Sensor UND als persistente Datei auf Disk."""
    payload = json.dumps({
        "state": str(len(birthdays)),
        "attributes": {"birthdays": birthdays, "ts": datetime.now().isoformat()},
    }).encode()
    req = urllib.request.Request(
        f"{HA_URL}/api/states/sensor.familienkalender_birthdays",
        data=payload,
        headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status in (200, 201):
                print(f"  Geburtstage: {len(birthdays)} Einträge im Sensor gespeichert.")
    except Exception as exc:
        print(f"  Geburtstage: Sensor-Update fehlgeschlagen: {exc}", file=sys.stderr)
    # Persistent backup — survives HA restarts.
    try:
        with open(BIRTHDAY_DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(birthdays, f)
    except Exception as exc:
        print(f"  Geburtstage: Datei-Backup fehlgeschlagen: {exc}", file=sys.stderr)


def sync_birthday_persistence():
    """Sichert Geburtstage auf Disk; stellt sie nach HA-Neustart wieder her.

    Läuft jede Minute:
    - Sensor hat das birthdays-Attribut (auch leere Liste)  → auf Disk sichern.
    - Sensor-Attribut fehlt ganz (nach HA-Neustart verschwindet der per
      /api/states erzeugte Sensor)  → aus Disk-Datei wiederherstellen.

    WICHTIG: Eine leere Liste [] ist ein GÜLTIGER Zustand (User hat alle
    Geburtstage gelöscht) und darf NICHT als "muss wiederhergestellt werden"
    interpretiert werden — sonst macht der Poller jede Löschung jede Minute
    wieder rückgängig. Wir unterscheiden daher zwischen "Attribut vorhanden,
    aber leer" (= behalten) und "Attribut fehlt komplett" (= Restore).
    """
    st = ha_state("sensor.familienkalender_birthdays")
    current = (st.get("attributes") or {}).get("birthdays") if st else None

    if isinstance(current, list):
        # Sensor ist maßgeblich (auch wenn leer) → Backup auf Disk aktualisieren.
        try:
            with open(BIRTHDAY_DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(current, f)
        except Exception:
            pass
        return

    # Sensor-Attribut fehlt komplett (z.B. nach HA-Neustart) → aus Datei
    # wiederherstellen. Eine leere Disk-Sicherung bedeutet "keine Geburtstage"
    # und löst keinen Restore aus.
    try:
        with open(BIRTHDAY_DATA_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except Exception:
        return
    if not isinstance(saved, list) or not saved:
        return

    payload = json.dumps({
        "state": str(len(saved)),
        "attributes": {"birthdays": saved, "ts": datetime.now().isoformat()},
    }).encode()
    req = urllib.request.Request(
        f"{HA_URL}/api/states/sensor.familienkalender_birthdays",
        data=payload,
        headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status in (200, 201):
                print(f"  Geburtstage: {len(saved)} Einträge nach HA-Neustart wiederhergestellt.")
    except Exception as exc:
        print(f"  Geburtstage: Wiederherstellung fehlgeschlagen: {exc}", file=sys.stderr)


def get_deleted_birthdays():
    """Persistente Blockliste gelöschter Geburtstage (Schlüssel: name|month|day).

    Quelle: sensor.familienkalender_deleted_birthdays (von der App gepflegt),
    mit Disk-Fallback für den Zeitraum direkt nach einem HA-Neustart, bevor die
    App den Sensor neu befüllt hat.
    """
    st = ha_state("sensor.familienkalender_deleted_birthdays")
    keys = (st.get("attributes") or {}).get("keys") if st else None
    if isinstance(keys, list):
        return set(keys)
    try:
        with open(DELETED_BIRTHDAYS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, list):
            return set(saved)
    except Exception:
        pass
    return set()


def sync_deleted_birthday_persistence():
    """Sichert die Lösch-Blockliste auf Disk / stellt sie nach HA-Neustart wieder her.

    Gleiche Logik wie sync_birthday_persistence: vorhandenes keys-Attribut (auch
    leer) ist maßgeblich → auf Disk sichern; fehlt das Attribut komplett (Sensor
    nach Neustart weg) → aus Disk wiederherstellen.
    """
    st = ha_state("sensor.familienkalender_deleted_birthdays")
    keys = (st.get("attributes") or {}).get("keys") if st else None

    if isinstance(keys, list):
        try:
            with open(DELETED_BIRTHDAYS_FILE, "w", encoding="utf-8") as f:
                json.dump(keys, f)
        except Exception:
            pass
        return

    try:
        with open(DELETED_BIRTHDAYS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except Exception:
        return
    if not isinstance(saved, list) or not saved:
        return

    payload = json.dumps({
        "state": str(len(saved)),
        "attributes": {"keys": saved, "ts": datetime.now().isoformat()},
    }).encode()
    req = urllib.request.Request(
        f"{HA_URL}/api/states/sensor.familienkalender_deleted_birthdays",
        data=payload,
        headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception as exc:
        print(f"  Lösch-Blockliste: Wiederherstellung fehlgeschlagen: {exc}", file=sys.stderr)


def sync_list_persistence(label, entity, data_file):
    """Sichert Todo-/Einkaufs-Listen auf Disk; stellt sie nach HA-Neustart wieder her.

    Diese Listen liegen sonst nur im HA-Sensor und gehen bei jedem HA-Neustart
    verloren. Läuft jede Minute:
    - Sensor hat Daten  → auf Disk sichern (Backup, Teil des HA-Backups).
    - Sensor leer       → aus Disk-Datei in Sensor laden (Restore nach Neustart).
    """
    st = ha_state(entity)
    attrs = (st.get("attributes") or {}) if st else {}
    current = attrs.get("items")
    ts = attrs.get("ts")

    if isinstance(current, list) and current:
        # Sensor OK → Backup auf Disk aktualisieren (inkl. Zeitstempel).
        try:
            with open(data_file, "w", encoding="utf-8") as f:
                json.dump({"items": current, "ts": ts}, f)
        except Exception:
            pass
        return

    # Sensor leer (z.B. nach HA-Neustart) → aus Datei wiederherstellen.
    try:
        with open(data_file, encoding="utf-8") as f:
            saved = json.load(f)
    except Exception:
        return
    items = saved.get("items") if isinstance(saved, dict) else saved
    if not isinstance(items, list) or not items:
        return
    saved_ts = saved.get("ts") if isinstance(saved, dict) else None

    payload = json.dumps({
        "state": str(saved_ts or datetime.now().isoformat()),
        "attributes": {"items": items, "ts": saved_ts or int(datetime.now().timestamp() * 1000)},
    }).encode()
    req = urllib.request.Request(
        f"{HA_URL}/api/states/{entity}",
        data=payload,
        headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status in (200, 201):
                print(f"  {label}: {len(items)} Einträge nach HA-Neustart wiederhergestellt.")
    except Exception as exc:
        print(f"  {label}: Wiederherstellung fehlgeschlagen: {exc}", file=sys.stderr)


def sync_birthdays():
    """Importiert Geburtstage von ICS-URL — nur wenn die App einen neuen Import ausgelöst hat.

    Der Sensor sensor.familienkalender_birthday_ics_url wird von der App auf die
    URL gesetzt, wenn der User "Aktualisieren via iCloud" drückt. Nach erfolgreichem
    Import setzt der Poller den Sensor auf "imported", damit er nicht jede Minute
    erneut die gesamte URL lädt und manuelle Bereinigungen überschreibt.
    """
    st = ha_state("sensor.familienkalender_birthday_ics_url")
    if not st:
        return
    url = st.get("state", "")
    # "imported" = bereits verarbeitet; leer/unbekannt = nie konfiguriert.
    if not url or url in ("unknown", "unavailable", "", "imported"):
        return
    url = re.sub(r"^webcal://", "https://", url, flags=re.IGNORECASE)

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Familienkalender/1.0"})
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            raw = resp.read()
    except Exception as exc:
        print(f"  Geburtstage-ICS Abruf fehlgeschlagen: {exc}", file=sys.stderr)
        return

    birthdays = parse_birthday_ics(raw)
    if not birthdays:
        print("  Geburtstage: keine Einträge gefunden.", file=sys.stderr)
        return

    _write_birthdays(birthdays)

    # URL-Sensor auf "imported" setzen → kein erneuter Import beim nächsten Minuten-Lauf.
    # Die Original-URL liegt im localStorage der App und bleibt für künftige
    # manuelle Re-Importe ("Aktualisieren via iCloud") erhalten.
    done = json.dumps({"state": "imported"}).encode()
    done_req = urllib.request.Request(
        f"{HA_URL}/api/states/sensor.familienkalender_birthday_ics_url",
        data=done,
        headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(done_req, timeout=10)
    except Exception:
        pass


def get_birthday_done():
    """„Gratuliert ✓"-Häkchen aus der App (Schlüssel `Rohname|YYYY-MM-DD`).
    Mit Disk-Sicherung: sonst wären die Häkchen nach einem HA-Neustart weg und
    um 18:00 käme „Noch nicht gratuliert", obwohl schon abgehakt."""
    attrs = _sensor_with_backup(
        BIRTHDAY_DONE_SENSOR, BIRTHDAY_DONE_FILE, "Gratuliert-Häkchen",
        valid=lambda a: isinstance(a.get("keys"), list),
        state_of=lambda a: str(len(a["keys"])),
    )
    keys = (attrs or {}).get("keys")
    return set(keys) if isinstance(keys, list) else set()


def check_birthday_reminders(now, member_services, sent):
    """Geburtstags-Erinnerungen nach dem Prinzip „erinnern, bis abgehakt":
    - ab 12:00 die Haupt-Erinnerung,
    - ab 18:00 eine Nachfass-Erinnerung, solange in der App nicht
      „✓ Gratuliert" gesetzt ist.
    Beide tragen denselben tag, sodass die 18-Uhr-Nachricht die von 12:00
    ersetzt statt sich zu stapeln. Bewusst NICHT zeitkritisch: Fokus/„Nicht
    stören" soll Geburtstags-Erinnerungen weiterhin stummschalten.
    Ist bereits abgehakt, kommt gar nichts (mehr)."""
    if now.hour < BIRTHDAY_MAIN_HOUR:
        return 0

    birthdays = None
    st = ha_state("sensor.familienkalender_birthdays")
    if st:
        birthdays = (st.get("attributes") or {}).get("birthdays")
    if not isinstance(birthdays, list) or not birthdays:
        try:
            with open(BIRTHDAY_DATA_FILE, encoding="utf-8") as f:
                birthdays = json.load(f)
        except Exception:
            return 0
    if not birthdays:
        return 0

    all_services = set()
    for svcs in member_services.values():
        all_services.update(svcs)
    if not all_services:
        return 0

    blocked = get_deleted_birthdays()
    done = get_birthday_done()
    today_month = now.month - 1  # birthday data uses 0-indexed months
    today_day = now.day
    today_str = now.strftime("%Y-%m-%d")
    followup_due = now.hour >= BIRTHDAY_FOLLOWUP_HOUR
    fired = 0

    for bd in birthdays:
        if not isinstance(bd, dict):
            continue
        if bd.get("month") != today_month or bd.get("day") != today_day:
            continue
        # Gelöschte (blockierte) Geburtstage lösen keine Benachrichtigung aus.
        if f"{bd.get('name')}|{bd.get('month')}|{bd.get('day')}" in blocked:
            continue

        name = bd.get("name", "?")
        # Schon gratuliert → für heute Ruhe.
        if f"{name}|{today_str}" in done:
            continue

        main_key = f"birthday-{name}-{today_str}"
        follow_key = f"birthday18-{name}-{today_str}"
        year = bd.get("year")
        age = (now.year - year) if isinstance(year, int) and year >= 1900 else None

        if followup_due:
            if follow_key in sent:
                continue
            title = f"🎂 Noch nicht gratuliert: {name}" + (f" ({age})" if age else "")
            message = "Erinnerung · In der App mit „✓ Gratuliert“ abhaken, dann ist Ruhe."
            keys = (follow_key, main_key)  # Haupt-Erinnerung danach nicht mehr nachholen
            label = "Geburtstag (Nachfass 18:00)"
        else:
            if main_key in sent:
                continue
            title = f"🎂 {name} wird heute {age}!" if age else f"🎂 {name} hat heute Geburtstag!"
            message = "Alles Gute zum Geburtstag! Nach dem Gratulieren in der App „✓ Gratuliert“ tippen."
            keys = (main_key,)
            label = "Geburtstag"

        data = {
            # Gleicher tag → 18:00 ersetzt 12:00 auf dem Gerät (kein Stapeln).
            "tag": f"bday-{re.sub(r'[^A-Za-z0-9]+', '_', name)}-{today_str}",
        }
        ok_any = False
        for svc in all_services:
            if notify(svc, title, message, data):
                ok_any = True
        if ok_any:
            for k in keys:
                sent[k] = now.isoformat()
            fired += 1
            print(f"  → {label}: {name}")

    return fired


def check_todo_reminders(now, member_services, sent):
    """Sendet Push-Benachrichtigungen für To-Dos mit gesetzter Erinnerungszeit.

    Die App speichert am Todo-Item ein optionales remindAt (Epoch ms). Fällige,
    unerledigte Todos werden an die Geräte des zugeordneten Familienmitglieds
    gepusht (Fallback: alle bekannten Geräte). Nachfeuer-Fenster: 60 Minuten —
    ältere verpasste Erinnerungen (z.B. Poller lange aus) werden nicht mehr
    nachgeholt.
    """
    st = ha_state("sensor.familienkalender_todos")
    items = (st.get("attributes") or {}).get("items") if st else None
    if not isinstance(items, list) or not items:
        # Sensor leer (z.B. direkt nach HA-Neustart) → Disk-Backup nutzen.
        try:
            with open(TODO_DATA_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            items = saved.get("items") if isinstance(saved, dict) else saved
        except Exception:
            return 0
    if not isinstance(items, list):
        return 0

    fired = 0
    for it in items:
        if not isinstance(it, dict) or it.get("completed"):
            continue
        remind_at = it.get("remindAt")
        if not isinstance(remind_at, (int, float)):
            continue
        fire_dt = datetime.fromtimestamp(remind_at / 1000)
        if not (fire_dt <= now <= fire_dt + timedelta(minutes=60)):
            continue

        key = f"todo-{it.get('id')}-{int(remind_at)}"
        if key in sent:
            continue

        services = member_services.get(it.get("memberId") or "", [])
        if not services:
            all_svcs = set()
            for svcs in member_services.values():
                all_svcs.update(svcs)
            services = sorted(all_svcs)
        if not services:
            continue

        title = it.get("title", "To-Do")
        message = f"To-Do fällig · {fire_dt.strftime('%H:%M')} Uhr"
        ok_any = False
        for svc in services:
            if notify(svc, f"📋 {title}", message):
                ok_any = True
        if ok_any:
            sent[key] = now.isoformat()
            fired += 1
            print(f"  → To-Do-Erinnerung: {title}")

    return fired


def _set_state_outdated():
    """True, wenn die Allowlist auf der Box den neuesten Sensor noch nicht kennt."""
    try:
        with open(SET_STATE_SCRIPT, encoding="utf-8") as f:
            return SET_STATE_REQUIRED not in f.read()
    except Exception:
        return True


def _reload_python_scripts():
    """python_script.reload — sonst greift eine geänderte Allowlist erst nach
    einem HA-Neustart. Braucht den Admin-Token des Pollers."""
    req = urllib.request.Request(
        f"{HA_URL}/api/services/python_script/reload", data=b"{}",
        headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            ok = resp.status in (200, 201)
        print(f"  python_script neu geladen: {'ok' if ok else resp.status}")
    except Exception as exc:
        print(f"  python_script-Reload fehlgeschlagen: {exc}", file=sys.stderr)


def self_update(force=False):
    """Aktualisiert die Poller-Skripte höchstens einmal täglich selbst von
    GitHub (main). Jede Datei wird vor dem Ersetzen mit py_compile auf Syntax
    geprüft und nur bei Erfolg atomar übernommen — eine kaputte Datei kann den
    Poller also nicht lahmlegen. Die neue Version greift beim NÄCHSTEN
    Minutenlauf (HA startet python3 jedes Mal neu). force=True ignoriert die
    Tagessperre (z.B. wenn die Allowlist veraltet ist)."""
    # Normal höchstens 1×/Tag; erzwungen höchstens 1×/Stunde (falls GitHub mal
    # nicht erreichbar ist, nicht jede Minute erneut versuchen).
    min_age = 3600 if force else 20 * 3600
    try:
        if (datetime.now().timestamp() - os.path.getmtime(SELFUPDATE_STAMP)) < min_age:
            return
    except Exception:
        pass
    import py_compile
    changed = 0
    set_state_changed = False
    for name, dest in SELFUPDATE_FILES.items():
        try:
            req = urllib.request.Request(f"{GITHUB_RAW}/{name}",
                                         headers={"User-Agent": "familienkalender-poller"})
            with urllib.request.urlopen(req, context=ctx, timeout=20) as resp:
                data = resp.read()
            if not data:
                continue
            try:
                with open(dest, "rb") as f:
                    if f.read() == data:
                        continue  # unverändert
            except Exception:
                pass
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".new"
            with open(tmp, "wb") as f:
                f.write(data)
            py_compile.compile(tmp, doraise=True)  # Syntax prüfen
            os.replace(tmp, dest)                   # atomar ersetzen (gleiche FS)
            changed += 1
            if dest == SET_STATE_SCRIPT:
                set_state_changed = True
        except Exception as exc:
            print(f"  Selbst-Update {name} fehlgeschlagen: {exc}", file=sys.stderr)
            try:
                os.remove(dest + ".new")
            except Exception:
                pass
    # Zeitstempel immer setzen, damit nicht jede Minute ein Netzabruf läuft.
    try:
        with open(SELFUPDATE_STAMP, "w") as f:
            f.write(datetime.now().isoformat())
    except Exception:
        pass
    if changed:
        print(f"  Selbst-Update: {changed} Datei(en) aktualisiert (aktiv ab nächstem Lauf).")
    if set_state_changed:
        _reload_python_scripts()


def trim_logs():
    """Kürzt die Poller-Logs auf die letzten LOG_KEEP_BYTES, sobald eines über
    LOG_MAX_BYTES wächst. HA hängt per „>>" an (O_APPEND), daher landen weitere
    Ausgaben danach korrekt am neuen Dateiende."""
    for path in LOG_FILES:
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if size <= LOG_MAX_BYTES:
            continue
        try:
            with open(path, "r+b") as f:
                f.seek(size - LOG_KEEP_BYTES)
                tail = f.read()
                nl = tail.find(b"\n")
                if nl != -1:
                    tail = tail[nl + 1:]  # nicht mitten in einer Zeile beginnen
                head = (f"[{datetime.now().isoformat(timespec='seconds')}] Log gekürzt "
                        f"({size // 1024} KB → letzte {len(tail) // 1024} KB)\n").encode()
                f.seek(0)
                f.write(head + tail)
                f.truncate()
        except Exception as exc:
            print(f"  Log-Kürzung {path} fehlgeschlagen: {exc}", file=sys.stderr)


def main():
    try:
        trim_logs()
    except Exception as exc:
        print(f"  trim_logs Fehler: {exc}", file=sys.stderr)
    # Selbst-Update ZUERST (höchstens 1×/Tag) — läuft auch, wenn weiter unten
    # wegen fehlender memberServices abgebrochen würde, damit ein Fix sicher
    # ankommt. Darf den Lauf niemals sprengen.
    try:
        # Veraltete Allowlist (neuer Sensor fehlt) → sofort aktualisieren statt
        # bis zu einen Tag auf das reguläre Selbst-Update zu warten.
        self_update(force=_set_state_outdated())
    except Exception as exc:
        print(f"  self_update Fehler: {exc}", file=sys.stderr)
    now = datetime.now()
    member_services = get_member_services()
    if not member_services:
        # Ohne Zuordnung können wir niemanden benachrichtigen.
        return

    calendars = get_calendars()
    hidden = get_hidden_uids()
    sent = load_sent()

    # Events der nächsten 24 h abfragen (Reminder bis 2 h vorher gedeckt).
    start_iso = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S")
    end_iso   = (now + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S")

    fired = 0

    for cal in calendars:
        services = member_services.get(cal, [])
        if not services:
            continue
        try:
            events = ha_get(f"/api/calendars/{cal}?start={start_iso}&end={end_iso}")
        except Exception as exc:
            print(f"  {cal}: Abruf fehlgeschlagen: {exc}", file=sys.stderr)
            continue

        for ev in events:
            desc = ev.get("description") or ""
            m = REMIND_RE.search(desc)
            if not m:
                continue
            minutes = int(m.group(1))
            if minutes <= 0:
                continue

            uid = ev.get("uid", "")
            if uid in hidden:
                continue

            start = (ev.get("start") or {})
            start_val = start.get("dateTime") or start.get("date")
            start_dt = parse_dt(start_val)
            if not start_dt:
                continue

            fire_at = start_dt - timedelta(minutes=minutes)
            # Reminder-Zeit erreicht, Event aber noch nicht begonnen?
            if not (fire_at <= now < start_dt):
                continue

            key = f"{uid}-{minutes}-{start_dt.isoformat()}"
            if key in sent:
                continue

            summary = ev.get("summary", "Termin")
            remaining = max(1, round((start_dt - now).total_seconds() / 60))
            is_all_day = bool(start.get("date") and not start.get("dateTime"))
            when = "" if is_all_day else f" · {start_dt.strftime('%H:%M')} Uhr"
            message = f"In {remaining} Min.{when}"

            ok_any = False
            for svc in services:
                if notify(svc, summary, message):
                    ok_any = True
            if ok_any:
                sent[key] = now.isoformat()
                fired += 1
                print(f"  → Erinnerung: {summary} ({cal}, {remaining} Min.)")

    # ── Zeitkritische Benachrichtigungen ZUERST ─────────────────────────────
    # Geburtstags- und To-Do-Erinnerungen laufen VOR den schweren
    # Wartungsschritten (Kalender-Löschungen, Updates, KI-Kategorisierung mit
    # Claude-API-Aufruf). Sonst könnte der HA-shell_command-Timeout den Poller
    # abbrechen, bevor die Erinnerungen überhaupt dran sind.
    # Geburtstags-Benachrichtigungen (täglich ab 12:00).
    fired += check_birthday_reminders(now, member_services, sent)
    # To-Do-Erinnerungen (remindAt aus der App).
    fired += check_todo_reminders(now, member_services, sent)

    # Gesendete Erinnerungen SOFORT sichern (alte > 2 Tage aufräumen) — damit
    # nichts doppelt feuert, selbst wenn ein Wartungsschritt unten abbricht.
    cutoff = now - timedelta(days=2)
    sent = {k: v for k, v in sent.items() if (parse_dt(v) or now) > cutoff}
    save_sent(sent)

    if fired:
        print(f"Familienkalender Reminder: {fired} Benachrichtigung(en) gesendet.")

    # ── Wartungsschritte DANACH, einzeln abgesichert ────────────────────────
    # In der App gelöschte Termine physisch aus dem Kalender entfernen
    # (geht nur per WebSocket — die iOS-PWA kann das selbst nicht).
    try:
        process_hidden_calendar_deletes(calendars)
    except Exception as exc:
        print(f"  process_hidden_calendar_deletes Fehler: {exc}", file=sys.stderr)
    # In der App bearbeitete Termine anwenden (Update am selben Termin).
    try:
        process_calendar_ops()
    except Exception as exc:
        print(f"  process_calendar_ops Fehler: {exc}", file=sys.stderr)
    # Unkategorisierte To-Dos ("Sonstiges") per KI einsortieren ("Hausverstand").
    try:
        ai_categorize_todos()
    except Exception as exc:
        print(f"  ai_categorize_todos Fehler: {exc}", file=sys.stderr)
    try:
        ai_categorize_shopping()
    except Exception as exc:
        print(f"  ai_categorize_shopping Fehler: {exc}", file=sys.stderr)
    # Einmalig: falsch importierte Reisezeiten (Flüge etc.) korrigieren.
    try:
        fix_imported_timezones()
    except Exception as exc:
        print(f"  fix_imported_timezones Fehler: {exc}", file=sys.stderr)

    # Geburtstage: Persistenz sichern/wiederherstellen (Daten + Lösch-Blockliste).
    sync_birthday_persistence()
    sync_deleted_birthday_persistence()
    # iCloud-/ICS-Re-Import ist bewusst deaktiviert: Geburtstage werden manuell
    # in der App verwaltet, gelöschte Einträge bleiben über die Blockliste weg.
    # Ein automatischer Re-Import würde die manuelle Bereinigung überschreiben.
    # (Funktion sync_birthdays() bleibt erhalten, falls künftig wieder gewünscht.)

    # Todos + Einkaufsliste: Disk-Backup, überlebt HA-Neustarts (Teil des HA-Backups).
    sync_list_persistence("Todos", "sensor.familienkalender_todos", TODO_DATA_FILE)
    sync_list_persistence("Einkauf", "sensor.familienkalender_shopping", SHOPPING_DATA_FILE)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--delete":
        delete_uids_cli(sys.argv[2:])
    elif len(sys.argv) > 1 and sys.argv[1] == "--test-notify":
        test_notify_cli()
    elif len(sys.argv) > 1 and sys.argv[1] == "--test-all":
        test_all_notify_cli()
    elif len(sys.argv) > 2 and sys.argv[1] == "--set-device":
        set_device_cli(sys.argv[2:])
    elif len(sys.argv) > 1 and sys.argv[1] == "--fix-times":
        fix_times_cli()
    elif len(sys.argv) > 1 and sys.argv[1] == "--clear-device":
        clear_device_cli()
    else:
        main()
