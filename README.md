# tv-recorder

Zeitgesteuerte Aufnahme deutscher TV-Sender (ARD, ZDF, Dritte, Arte, … und mit eigenem Empfänger auch RTL, ProSieben, Sat.1 & Co.) als MP4-Datei. Läuft auf macOS oder als Docker-Container auf einem Server, der rund um die Uhr an ist.

> **Status:** frühe Entwicklung. Aufnahme, EPG, Timer, Serien-Timer und Weboberfläche funktionieren. Geplant ist die Anbindung an [MacTV](https://github.com/noestreich/mactv). Änderungen stehen im [CHANGELOG](CHANGELOG.md).

## Screenshots

| Handy | Desktop |
|---|---|
| <img src="docs/screenshots/handy-liste.png" width="280" alt="Programmliste auf dem Handy"> | <img src="docs/screenshots/desktop-raster.png" width="560" alt="Programmraster am Desktop"> |

## Funktionen

- Aufnahme eines Senders für ein Zeitfenster, mit Vor- und Nachlauf (Standard 2 und 10 Minuten)
- Verlustfrei: der Stream wird mit `ffmpeg -c copy` mitgeschnitten, ohne Neukodierung
- Robust: reißt der Stream ab, geht die Aufnahme nach einigen Sekunden in einer neuen Teildatei weiter. Am Ende werden alle Teile zu einer Datei zusammengefügt
- ZDF-Stream-URL wird zur Laufzeit über die ZDF-API ermittelt
- 26 Sender per Internet-Stream (öffentlich-rechtliche aus der MacTV-Liste, dazu Welt, Deluxe Music und Bibel TV), eigene Sender per JSON-Datei
- 24 Privatsender (RTL, Sat.1, ProSieben, VOX, Kabel Eins, RTLZWEI, …) mit Programmdaten. Die Quelle ist ein TV-Empfänger im Heimnetz (FRITZ!Box Cable, SAT>IP, TVHeadend) oder ein Stream aus dem Senderverzeichnis
- Senderverzeichnis wie in MacTV: die offene iptv-org-Liste auf Knopfdruck durchsuchen und einzelne Sender übernehmen
- Programmdaten (EPG) für ca. 3 Tage aus einer freien XMLTV-Quelle, alle 6 Stunden aktualisiert
- Timer aus dem EPG oder mit freier Zeit; Timer folgen verschobenen Sendezeiten
- Serien-Timer: jede Ausstrahlung einer Sendung aufnehmen, auf Wunsch ohne Wiederholungen
- Weboberfläche fürs Handy und den Desktop: Programmraster oder -liste, Suche, Timer, Serien, Aufnahmen abspielen und herunterladen
- Dienst (`tvrec daemon`), der rund um die Uhr läuft und nach einem Neustart unterbrochene Aufnahmen fortsetzt

## Voraussetzungen

- Python 3.10 oder neuer
- ffmpeg (macOS: `brew install ffmpeg`)
- Ein Internetanschluss in Deutschland: viele Streams sind auf Deutschland beschränkt

## Installation (macOS / Linux)

```bash
git clone https://github.com/macshack97078/tv-recorder.git
cd tv-recorder
python3 -m venv .venv
.venv/bin/pip install -e .
```

## Benutzung

```bash
# Sender anzeigen
tvrec channels

# Heute 20:15–21:45 ZDF aufnehmen (wartet bis 20:13, nimmt bis 21:55 auf)
tvrec record zdf --start 20:15 --end 21:45 --title "Der Krimi"

# Sofort 30 Minuten tagesschau24 aufnehmen, ohne Vor-/Nachlauf
tvrec record tagesschau24 --duration 30m --pre 0 --post 0

# Mit Datum, Ausgabe als TS statt MP4
tvrec record das-erste --start 2026-12-24T20:15 --duration 1h45m --container ts -o ~/Movies/TV
```

Liegt eine Uhrzeit schon in der Vergangenheit, wird der nächste Tag genommen. `Strg+C` beendet eine Aufnahme vorzeitig; das bis dahin Aufgenommene wird gespeichert.

Dateinamen: `JJJJ-MM-TT HHMM Sender - Titel.mp4` im Ordner `recordings/` (oder `-o`).

### Programm, Timer und Serien

```bash
tvrec epg update                     # EPG laden (macht der Dienst automatisch)
tvrec epg show zdf --at 20:00        # ZDF ab 20 Uhr
tvrec epg show --date 2026-12-24     # alle Sender an einem Tag
tvrec epg show --now                 # was läuft gerade
tvrec epg search tatort              # suchen

tvrec timer add 1234                 # Sendung mit der Nummer [1234] aufnehmen
tvrec timer add --channel arte --start 22:00 --duration 45m --title "Doku"
tvrec timer list                     # geplante Timer; -a zeigt auch fertige
tvrec timer rm 7                     # Timer löschen (laufende Aufnahme wird beendet)

tvrec series add Tatort --channel das-erste --skip-repeats
tvrec series add "heute journal" --contains
tvrec series list
tvrec series rm 2
```

Ein Serien-Timer mit genauem Titel passt auch auf Titel wie „Tatort: Stille Nacht“. Mit `--contains` reicht es, wenn der Text irgendwo im Titel steht. `--skip-repeats` nimmt eine Folge (gleicher Titel und Untertitel) nur einmal auf.

Aufgenommen wird nur, solange der Dienst läuft:

```bash
tvrec daemon
```

### Weboberfläche

Der Dienst bringt eine Weboberfläche mit, erreichbar unter `http://<rechner>:8080/`:

- **Programm:** Raster oder Liste aller Sender für die nächsten Tage, Filter-Buttons für Tag, Uhrzeit, Ansicht und Sender. Klick auf eine Sendung zeigt die Beschreibung, dort lässt sie sich aufnehmen oder als Serie planen
- **Suche:** Sendungen nach Titel finden
- **Timer:** geplante, laufende und fertige Aufnahmen; eigene Timer mit freier Zeit
- **Serien:** Serien-Timer anlegen und löschen
- **Aufnahmen:** MP4 direkt im Browser abspielen, herunterladen, löschen

Die Oberfläche hat standardmäßig **kein Passwort** und ist nur fürs Heimnetz gedacht. Mit `TVREC_WEB_PASSWORD` wird ein Passwort abgefragt (Benutzername beliebig). Nicht ohne Passwort ins Internet freigeben.

Die JSON-API ist in [`tvrecorder/web.py`](tvrecorder/web.py) beschrieben. Schreibende Aufrufe brauchen den Header `X-Requested-With: tv-recorder`.

### Einstellungen über Umgebungsvariablen

| Variable | Bedeutung | Standard |
|---|---|---|
| `TVREC_OUTPUT` | Zielordner | `recordings` |
| `TVREC_PRE` / `TVREC_POST` | Vor-/Nachlauf in Minuten | `2` / `10` |
| `TVREC_CONTAINER` | `mp4` oder `ts` | `mp4` |
| `TVREC_CHANNELS` | JSON-Datei mit eigenen Sendern | – |
| `TVREC_TUNER_M3U` | M3U-Senderliste(n) des eigenen Empfängers für Privatsender, mit Komma getrennt | – |
| `TVREC_DIRECTORY_URL` | Liste für das Senderverzeichnis; `off` schaltet es ab | iptv-org, Deutschland |
| `TVREC_DATA` | Ordner für die Datenbank | `~/.local/share/tv-recorder` |
| `TVREC_EPG_URL` | XMLTV-Quelle (auch `.gz`) | epgshare01 DE1 |
| `TVREC_EPG_REFRESH_HOURS` | EPG-Aktualisierung | `6` |
| `TVREC_WEB_PORT` | Port der Weboberfläche (`0` = aus) | `8080` |
| `TVREC_WEB_PASSWORD` | Passwort der Weboberfläche | – |
| `TZ` | Zeitzone | `Europe/Berlin` |

### Privatsender (RTL, ProSieben, Sat.1 …)

Die Privatsender bieten keinen frei nutzbaren Internet-Stream an: live gibt es sie nur bei Diensten mit Anmeldung, Kopierschutz und ohne Aufnahmefunktion (Joyn, RTL+, Zattoo, waipu.tv). In **SD-Qualität** sind sie aber unverschlüsselt und kostenlos über **Satellit** (Astra 19,2° Ost) und in vielen **Kabelnetzen** zu empfangen. Die HD-Fassungen sind verschlüsselt (HD+, Kabel-Pakete) und lassen sich nicht aufnehmen.

Für die Privatsender gibt es zwei Quellen. Beide lassen sich kombinieren; der eigene Empfänger hat dann Vorrang.

#### Senderverzeichnis (iptv-org)

Wie in MacTV lässt sich das offene Verzeichnis von [iptv-org](https://github.com/iptv-org/iptv) durchsuchen: in der Weboberfläche unter **Sender → Sender aus Verzeichnis hinzufügen**, oder in der Kommandozeile:

```bash
tvrec directory search rtl        # Verzeichnis laden und durchsuchen (Nummern in eckigen Klammern)
tvrec directory add 193 195       # Sender mit diesen Nummern übernehmen
tvrec directory rm rtl            # übernommenen Sender wieder entfernen
```

Das Verzeichnis wird nur auf Anforderung geladen, nicht beim Start. „Nur deutsche TV-Sender“ blendet ausländische Sender und FAST-Kanäle (Pluto TV & Co.) aus. Ein übernommener Sender, der schon in der Senderliste steht (etwa „RTL Zwei (576p)“ → RTLZWEI), behält seine Programmdaten; bei neuen Sendern wird die passende EPG-Kennung gesucht. Übernommene Sender stehen in `eigene-sender.json` im Datenordner.

> **Wichtig:** iptv-org ist ein Verzeichnis, das Freiwillige pflegen. Es wird weder von den Sendern noch von tv-recorder gepflegt oder geprüft. Viele Adressen für Privatsender kommen von fremden Servern, ohne erkennbare Erlaubnis der Sender. Ob ihre Nutzung erlaubt ist, muss jeder selbst prüfen. Die Streams fallen außerdem oft aus oder wechseln, für geplante Aufnahmen ist das unzuverlässig. Bricht ein Stream ab, versucht tv-recorder die nächste bekannte Adresse. tv-recorder umgeht keinen Kopierschutz und keine Ländersperren. Mit `TVREC_DIRECTORY_URL=off` ist das Verzeichnis abgeschaltet.

#### Eigener TV-Empfänger

Zuverlässiger ist ein TV-Empfänger im Heimnetz, der seine Sender als M3U-Liste anbietet. Die Sender stehen samt Programm schon in der Liste, es fehlt nur die Adresse dieser Liste:

| Empfänger | `TVREC_TUNER_M3U` |
|---|---|
| FRITZ!Box Cable mit DVB-C (z. B. 6490, 6591, 6690) | `http://fritz.box/dvb/m3u/tvsd.m3u` |
| TVHeadend (Sat, Kabel, SAT>IP-Tuner) | `http://SERVER:9981/playlist/channels` |
| SAT>IP-Server mit M3U (z. B. Digibit, Octopus Net, minisatip) | Adresse der M3U-Liste laut Handbuch |
| HDHomeRun | `http://hdhomerun.local/lineup.m3u` |
| Enigma2-Receiver (VU+, Dreambox) | Senderliste als M3U exportieren und als Datei angeben |

Mehrere Listen mit Komma trennen, zum Beispiel SD- und HD-Liste der FRITZ!Box. Der Sender wird über seinen Namen gefunden („RTL Television“ passt zu RTL, „SAT.1“ zu Sat.1), SD-Einträge haben Vorrang. `tvrec channels` zeigt, welche Privatsender im Empfänger gefunden wurden. Passt ein Name nicht, trägt man den Sender mit seiner Adresse in die Senderdatei ein (siehe unten), die Programmdaten bleiben erhalten.

Hinweise: Jede laufende Aufnahme belegt einen Tuner des Empfängers (je nach Kabelnetz sind die Privatsender in SD teils verschlüsselt). Eine FRITZ!Box liefert per RTSP, das reicht für ffmpeg ohne weitere Einstellungen.

### Eigene Sender

```json
[
  {"name": "Mein Sender", "url": "https://example.org/live/master.m3u8", "epg_id": "Mein.Sender.de"}
]
```

Ein Eintrag mit dem Namen eines Standardsenders ersetzt diesen. `epg_id` ist die Kanal-ID in der XMLTV-Datei; bei bekannten Sendern kann sie wegbleiben, etwa `{"name": "RTL", "url": "http://receiver/rtl.ts"}`.

## Docker

Mit Docker Compose läuft der Dienst dauerhaft und startet nach einem Neustart des Rechners wieder. Zielordner und Benutzer stehen in einer `.env`-Datei:

```bash
cp .env.example .env
# .env anpassen: RECORDINGS_DIR, DATA_DIR, PUID und PGID (id -u / id -g des gewünschten Benutzers)
# und WEB_PORT, falls 8080 schon belegt ist (siehe „Port prüfen“ unten)
mkdir -p data                      # vorher anlegen, sonst legt Docker ihn als root an
docker compose up -d --build
docker compose logs -f             # Protokoll ansehen
```

Danach ist die Weboberfläche unter `http://<rechner>:8080/` erreichbar.

> **Port prüfen:** Ist Port 8080 auf dem Rechner schon belegt (z. B. durch einen anderen Container), startet der Dienst nicht und `docker compose up` meldet `port is already allocated` oder `address already in use`. Vor dem Start prüfen:
>
> ```bash
> sudo ss -ltnp | grep ':8080 '        # keine Ausgabe = Port frei
> docker ps --format '{{.Names}}\t{{.Ports}}' | grep 8080
> ```
>
> Ist er belegt, in der `.env` einen freien Port eintragen, z. B. `WEB_PORT=8095`, und `docker compose up -d` erneut ausführen. Die Oberfläche ist dann unter `http://<rechner>:8095/` erreichbar. Im Container bleibt es Port 8080, geändert wird nur der Port auf dem Rechner.

Befehle gibt man im laufenden Container ein:

```bash
docker compose exec tvrec tvrec epg search tatort
docker compose exec tvrec tvrec timer add 1234
docker compose exec tvrec tvrec timer list
```

Der Container läuft mit `PUID`/`PGID`, die Aufnahmen gehören also diesem Benutzer.

## Entwicklung

```bash
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

Die Tests erzeugen mit ffmpeg einen lokalen Live-Stream und brauchen kein Internet.

## Rechtliches

Gedacht für private Aufnahmen frei empfangbarer Sendungen zum eigenen Gebrauch. Aufnahmen nicht veröffentlichen oder weitergeben.

## Dank

Dieses Projekt baut auf [MacTV](https://github.com/noestreich/mactv) von Nicolas Oestreich auf, einer Menüleisten-App für macOS zum Fernsehen. Von dort stammen die Senderliste mit den Stream-Adressen und das Verfahren, mit dem die aktuelle ZDF-Stream-Adresse ermittelt wird. Vielen Dank dafür!

## Lizenz

[MIT](LICENSE). Teile aus MacTV stehen ebenfalls unter der MIT-Lizenz, Copyright © 2026 Nicolas Oestreich. Den vollständigen Lizenztext enthält [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
