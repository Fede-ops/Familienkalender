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

## Quellen
wiki.zectrix.com/en/hardware/note4c/quick-start · …/en/software/Community-OpenSource-Firmware · github.com/LitoMore/trmnl-firmware/blob/zectrix/docs/zectrix.md
Hinweis: `wiki.zectrix.com` in Cloud-Umgebung „Standard" freigegeben; WebFetch erreicht es trotzdem nicht → `curl` nutzen.
