# App (PWA): UI, Listen, Kategorien
## Navigation/UI
- Tabs Kalender / To-Do / Einkauf. Aktiver Tab in `sessionStorage` `fk-active-tab` → übersteht SW-Reload (#94). SW-Reload nur 1× und nicht bei Erstinstallation.
- Config-Screen hat Zurück-Knopf (#53), Filter-Sheet hat Schließen-Knopf (#54).
- Antippen von Terminen sucht auch erzeugte Einträge (Feiertage, Geburtstage, MotoGP, #103); diese sind schreibgeschützt.
- Termin ohne Titel ließ das Zeichnen abstürzen → Umblättern hing (#107). Jetzt „(ohne Titel)" (HA + Cache), Escape-Funktionen null-sicher.
- Unerwartete Fehler zeigen ein rotes Banner „Anzeigefehler: …" (max. 1×/30 s; Netzwerkfehler und fremde „Script error." ausgenommen, #108) → bei „hängt"-Meldungen nach dem Bannertext fragen.

## Termine anlegen
- Quick-Add (nur bei neuem Termin, dezent, kein Autofokus): DE/EN/ES, z.B. „1330", „14 Uhr", „nächsten Mittwoch" = nächste Kalenderwoche; springt in die Woche des Termins (`src/views/quick-parse.ts`).
- Erinnerung am Termin = `[remind:X]` in Beschreibung → Poller.

## To-Dos (`src/views/todo.ts`)
- Kategorien: medizin, smarthome, technologie, vertrieb, natur, freizeit, familie, gesundheit, finanzen, haushalt, mitnehmen, sonstiges.
- „mitnehmen": voller Titel gespeichert, Wort nur bei Anzeige entfernt (`cleanTodoTitle`, #58).
- Gesundheit: u.a. Prostata, Urologie, Statin. Hebamme/Geburtstermin → medizin (nicht „geburt", sonst Treffer auf „Geburtstag").
- Generische Verben (anrufen, schreiben, fragen …) NICHT bei haushalt.
- Lange drücken = Text bearbeiten (ohne iOS-Textauswahl, #75/#77). Erinnerung mit Datum/Zeit (`remindAt`) → Poller-Push (#63).
- „sonstiges" → KI-Kategorisierung im Poller (→ poller.md).

## Einkauf (`src/views/shopping.ts`)
- Kategorien: obst, milch, fleisch, backwaren, tiefkuehl, konserven, getraenke, haushalt, sonstiges. Englische -ies-Plurale explizit. Unbekanntes („sonstiges") ordnet der Poller per KI ein (`aiCat`, #112).
- Lange drücken = Text bearbeiten (#112), Kategorie wird neu bestimmt; gemeinsames Fenster `showTextEditSheet` mit To-Dos.

## Listen-Sync (Todos + Einkauf, #78)
- Ganze Liste mit einem Zeitstempel, neuer gewinnt; leere Liste ist gültig. Sync bei Start, nach 5 s, alle 60 s, bei Rückkehr.
- Bekannte Schwäche: scheitert das Schreiben eines Geräts (z.B. alte App-Version), bleibt dessen Artikel lokal „gestrandet" (Fall „Wet wipes" auf iPad). Fix: App neu laden; per-Artikel-Sync nur angeboten → offen.md.

## MotoGP (`MOTOGP_RACES` in `src/main.ts`)
- Nur Saison 2026, Renn-Sonntag ganztägig. Letzte Rennen: 8.11. Lusail, **22.11. Portimão, 29.11. Valencia** (korrigiert #100, nach Katar-Verschiebung).
