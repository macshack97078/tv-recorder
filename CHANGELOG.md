# Änderungen

## v0.5.0 – Privatsender und Senderverzeichnis (2026-12-25)

- 24 Privatsender in der Senderliste, mit Programmdaten: RTL, Sat.1, ProSieben, VOX, Kabel Eins, RTLZWEI, Super RTL, n-tv, Nitro, RTLup, VOXup, Sixx, Sat.1 Gold, ProSieben Maxx, Kabel Eins Doku, Tele 5, DMAX, TLC, Sport1, Eurosport 1, Comedy Central, Disney Channel, Toggo plus, Welt Doku
- **Senderverzeichnis** wie in MacTV: Die offene Senderliste von iptv-org wird auf Knopfdruck geladen, lässt sich durchsuchen und filtern („Nur deutsche TV-Sender“, Kategorien), einzelne Sender werden übernommen. Bekannte Sender behalten ihre Programmdaten, für neue wird die EPG-Kennung gesucht
  - Weboberfläche: neue Seite **Sender** mit allen Sendern, ihrer Quelle und dem Verzeichnis
  - Kommandozeile: `tvrec directory search | add | rm`
  - Die Einträge sind ungeprüfte Fremdquellen und überall so gekennzeichnet. Im Repository stehen keine Adressen daraus. `TVREC_DIRECTORY_URL=off` schaltet das Verzeichnis ab
- **Eigener TV-Empfänger** als zuverlässigere Quelle: FRITZ!Box Cable, TVHeadend, SAT>IP, HDHomeRun über ihre M3U-Senderliste (`TVREC_TUNER_M3U`). Er hat Vorrang vor übernommenen Adressen. SD vor den verschlüsselten HD-Fassungen
- Fällt ein Stream aus, wechselt die Aufnahme zur nächsten bekannten Adresse
- Aufnahme auch von RTSP-Quellen (FRITZ!Box, SAT>IP)
- Bibel TV als Internet-Stream des Senders
- Eigene Senderdatei: bei bekannten Sendern reichen Name und URL, die Programmdaten bleiben erhalten

<img src="https://github.com/macshack97078/tv-recorder/raw/main/docs/screenshots/desktop-senderverzeichnis.png" width="800" alt="Senderverzeichnis in der Weboberfläche">

**Update:** `git pull && docker compose up -d --build`, dann in der Weboberfläche unter **Sender** die gewünschten Sender aus dem Verzeichnis übernehmen

## v0.4.1 – Lizenzhinweise und Dank an MacTV (2026-12-19)

- Neue Datei `THIRD_PARTY_NOTICES.md` mit dem Copyright-Vermerk und dem vollständigen MIT-Lizenztext von [MacTV](https://github.com/noestreich/mactv), wie es dessen Lizenz verlangt
- README: neuer Abschnitt **Dank** an MacTV von Nicolas Oestreich, Lizenzabschnitt verweist auf die Drittanbieter-Hinweise
- Screenshot der Sendungsdetails durch einen mit frei erfundenen Beispieldaten ersetzt (vorher stand dort eine echte Sendungsbeschreibung)

**Update:** `git pull` (am Programm hat sich nichts geändert)

## v0.4.0 – Mobil und mehr Kontrast (2026-12-19)

- Weboberfläche für Handys optimiert: Navigationsleiste unten, große Tippflächen, Sendungsdetails als Blatt von unten
- Neue **Listenansicht** im Programm: „Was läuft um …“ über alle Sender oder das Tagesprogramm eines Senders; auf dem Handy Standard
- Filter als deutliche Buttons mit sichtbarer Auswahl: **Tag**, **Uhrzeit** (Jetzt, 06, 12, 18, 20:15, 22 Uhr), **Ansicht** (Raster/Liste), **Sender**
- Farben mit deutlich mehr Kontrast, größere Schrift, kräftigere Rahmen und Statusanzeigen
- Gewählte Ansicht und Sender werden im Browser gemerkt
- Eigener Timer mit freier Zeit ist jetzt einklappbar, damit die Timerliste sofort sichtbar ist

| Handy: Liste | Handy: Sendung |
|---|---|
| <img src="https://github.com/macshack97078/tv-recorder/raw/main/docs/screenshots/handy-liste.png" width="300" alt="Programmliste auf dem Handy"> | <img src="https://github.com/macshack97078/tv-recorder/raw/main/docs/screenshots/handy-sendung.png" width="300" alt="Sendungsdetails auf dem Handy"> |

<img src="https://github.com/macshack97078/tv-recorder/raw/main/docs/screenshots/desktop-raster.png" width="800" alt="Programmraster am Desktop">

<img src="https://github.com/macshack97078/tv-recorder/raw/main/docs/screenshots/desktop-liste.png" width="800" alt="Programmliste am Desktop">

**Update:** `git pull && docker compose up -d --build`

## v0.3.0 – Weboberfläche (2026-12-19)

- Weboberfläche im Dienst unter `http://<rechner>:8080/`
  - Programmraster aller Sender mit Tagesauswahl und Sprungmarken (Jetzt, 20:15 …), laufende Sendung und Jetzt-Linie markiert
  - Sendungsdetails mit Beschreibung; Aufnehmen, Timer löschen, als Serie aufnehmen (Sender, Wiederholungen, Titel enthält)
  - Suche, Timerliste (auch erledigte), eigene Timer mit freier Zeit
  - Serien anlegen und löschen, mit Anzahl geplanter Aufnahmen
  - Aufnahmen im Browser abspielen, herunterladen und löschen
- JSON-API (`/api/...`) für Programm, Suche, Timer, Serien und Aufnahmen, Grundlage für die spätere MacTV-Anbindung
- Optionaler Passwortschutz (`TVREC_WEB_PASSWORD`), Schutz vor Cross-Site-Requests
- GitHub-Releases werden bei jedem Versions-Tag automatisch aus diesem CHANGELOG erzeugt
- Docker Compose veröffentlicht Port 8080 (`WEB_PORT` in der `.env`). **Vor dem Update prüfen, ob Port 8080 frei ist**, sonst in der `.env` einen anderen Port eintragen (siehe README, „Port prüfen“)

**Update:** `git pull && docker compose up -d --build`

## v0.2.0 – EPG, Timer und Serien (2026-12-19)

- Programmdaten aus XMLTV (Standard: epgshare01 DE, ca. 3 Tage), alle 6 Stunden aktualisiert, in SQLite gespeichert
- Befehle `tvrec epg update | show | search`
- Timer aus dem EPG oder mit freier Zeit: `tvrec timer add | list | rm`
- Serien-Timer: `tvrec series add | list | rm`; genauer Titel passt auch auf „Titel: Folge“, Optionen `--contains` und `--skip-repeats`
- Timer folgen verschobenen Sendezeiten
- Dienst `tvrec daemon`: startet Timer pünktlich, setzt nach einem Neustart unterbrochene Aufnahmen fort
- Docker Compose als Dauerdienst mit Daten-Ordner (`DATA_DIR`)

## v0.1.0 – Aufnahme-Kern (2026-12-19)

- `tvrec record`: Sender für ein Zeitfenster aufnehmen, mit Vor- und Nachlauf
- Verlustfreier Mitschnitt mit `ffmpeg -c copy`, Fortsetzen nach Stream-Abbruch, Zusammenfügen zu MP4
- 25 Sender aus MacTV, ZDF-Stream-URL über die ZDF-API, eigene Sender per JSON
- Dockerfile und Docker Compose mit einstellbarem Zielordner und Benutzer (`.env`)
