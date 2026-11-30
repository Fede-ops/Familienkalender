# E-Paper-Display: ZecTrix NOTE4C Devkit (Evaluierung, 30.11.2026)
## Gerät
- ESP32-S3 N16R8 (16 MB Flash / 8 MB PSRAM), 4,2" 400×300 BWRY (Schwarz/Weiß/Rot/Gelb), Controller **SSD2683**, 2 bpp.
- Vollbild-Refresh >10 s. Akku 2.000+ mAh, USB-C, 3 Tasten (GPIO39 Up, GPIO18 Down/Power, GPIO0 BOOT), RTC, NFC (PCB 1.0).
- GPIO17 = Power-Hold (muss HIGH bleiben). E-Paper: PWR 6, BUSY 8, RST 9, DC 10, CS 11, SCK 12, MOSI 13.
- Preis Black Friday 54,99 USD (statt 69). Nicht mit NOTE4 (s/w) verwechseln, Firmware nicht austauschbar.

## Integration mit Familienkalender
- ESPHome: kein SSD2683-Treiber gefunden → nicht verfolgen.
- Plan: Poller rendert 400×300-PNG (Termine heute je Person, Geburtstage ✓/rot, nächstes MotoGP), Gerät zeigt nur an.
  - A „Push" (Gerät am USB-Strom): Referenz-Firmware LazyYoun `youn-ink-fourcolor-firmware` (Branch `2bp`) bzw. Fork DennisGaida „FourColor Ink" mit LAN-HTTP-API.
  - B „Pull" (Akku, Tiefschlaf): TRMNL-Firmware `LitoMore/trmnl-firmware`, Env `zectrix_note4c`, holt PNG per HTTP.
- Flashen einmalig per USB: Browser-Updater (Chrome/Edge) oder esptool; vorher 16-MB-Flash sichern.

## Recherche Sprache/HA (01.12.2026)
- Nichts Fertiges für „Vierfarb-Kalender aus HA + Push-to-Talk → Termin/To-do".
- Offizielle Local-Push-API, Plugins und Cloud-API (To-dos, Anzeige): **nur NOTE4 mit Kauf-Firmware, nicht NOTE4C**. Keine offizielle HA-Integration.
- ESPHome 2026.11: kein SSD2683; vorhanden es8311, i2s_audio, voice_assistant, pcf8563.
- Sprachprojekte (Hearth, xiaozhi-zectrix, Studio …) nur NOTE4. NOTE4C mit PTT: Paperwake (MIT, PTT „nie auf Hardware validiert"). Thin-Client-Muster: Zaino (Server rendert, Gerät holt per ETag).
- Audio: I2S MCLK14 BCLK15 WS38 DIN16 DOUT45, Amp 46, Audio-Power 42, I2C SDA47/SCL48, 16 kHz.
- Claude hat kein STT → Whisper o.ä. nötig.
- Plan-Favorit: eigene Firmware (Basis LazyYoun/Paperwake) + Poller-Endpunkte (Frame, `/utterance` → STT → Claude-Tools → HA). Alternative: ESPHome-Voice + HA Assist + eigene SSD2683-Komponente.

## Quellen
wiki.zectrix.com/en/hardware/note4c/quick-start · …/en/software/Community-OpenSource-Firmware · github.com/LitoMore/trmnl-firmware/blob/zectrix/docs/zectrix.md
Hinweis: `wiki.zectrix.com` in Cloud-Umgebung „Standard" freigegeben; WebFetch erreicht es trotzdem nicht → `curl` nutzen.
