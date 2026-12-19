# tv-recorder

Zeitgesteuerte Aufnahme deutscher TV-Livestreams (ARD, ZDF, Dritte, Arte, …) als MP4-Datei. Läuft auf macOS oder als Docker-Container auf einem Server, der rund um die Uhr an ist.

> **Status:** frühe Entwicklung. Schritt 1 (Aufnahme-Kern) ist fertig. Geplant sind EPG-gesteuerte Timer, eine Weboberfläche und die Anbindung an [MacTV](https://github.com/noestreich/mactv).

## Funktionen

- Aufnahme eines Senders für ein Zeitfenster, mit Vor- und Nachlauf (Standard 2 und 10 Minuten)
- Verlustfrei: der Stream wird mit `ffmpeg -c copy` mitgeschnitten, ohne Neukodierung
- Robust: reißt der Stream ab, geht die Aufnahme nach einigen Sekunden in einer neuen Teildatei weiter. Am Ende werden alle Teile zu einer Datei zusammengefügt
- ZDF-Stream-URL wird zur Laufzeit über die ZDF-API ermittelt
- 25 vorkonfigurierte Sender (Liste aus MacTV), eigene Sender per JSON-Datei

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

### Einstellungen über Umgebungsvariablen

| Variable | Bedeutung | Standard |
|---|---|---|
| `TVREC_OUTPUT` | Zielordner | `recordings` |
| `TVREC_PRE` / `TVREC_POST` | Vor-/Nachlauf in Minuten | `2` / `10` |
| `TVREC_CONTAINER` | `mp4` oder `ts` | `mp4` |
| `TVREC_CHANNELS` | JSON-Datei mit eigenen Sendern | – |
| `TZ` | Zeitzone | `Europe/Berlin` |

### Eigene Sender

```json
[
  {"name": "Mein Sender", "url": "https://example.org/live/master.m3u8"}
]
```

Ein Eintrag mit dem Namen eines Standardsenders ersetzt dessen URL.

## Docker

Am einfachsten mit Docker Compose. Zielordner und Benutzer stehen in einer `.env`-Datei:

```bash
cp .env.example .env
# .env anpassen: RECORDINGS_DIR, PUID und PGID (id -u / id -g des gewünschten Benutzers)
docker compose build
docker compose run --rm tvrec channels
docker compose run --rm tvrec record arte --start 20:15 --duration 90m
```

Der Container läuft mit `PUID`/`PGID`, die Aufnahmen gehören also diesem Benutzer.
Ein dauerhaft laufender Dienst mit Weboberfläche folgt in einem späteren Schritt.

## Entwicklung

```bash
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

Die Tests erzeugen mit ffmpeg einen lokalen Live-Stream und brauchen kein Internet.

## Rechtliches

Gedacht für private Aufnahmen frei empfangbarer Sendungen zum eigenen Gebrauch. Aufnahmen nicht veröffentlichen oder weitergeben.

## Lizenz

[MIT](LICENSE). Die Senderliste und die ZDF-URL-Ermittlung stammen aus [MacTV](https://github.com/noestreich/mactv) von Nicolas Oestreich (MIT).
