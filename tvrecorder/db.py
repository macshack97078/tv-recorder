"""SQLite-Speicher für EPG, Timer und Serien-Regeln.

Zeiten werden als Unix-Sekunden (UTC) gespeichert.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS programmes (
    id          INTEGER PRIMARY KEY,
    channel     TEXT    NOT NULL,          -- unsere Sender-ID, z. B. "das-erste"
    start       INTEGER NOT NULL,
    stop        INTEGER NOT NULL,
    title       TEXT    NOT NULL,
    subtitle    TEXT,
    description TEXT,
    UNIQUE (channel, start)
);
CREATE INDEX IF NOT EXISTS programmes_time  ON programmes (start);
CREATE INDEX IF NOT EXISTS programmes_title ON programmes (title COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS series (
    id       INTEGER PRIMARY KEY,
    title    TEXT    NOT NULL,             -- Titel der Sendung (ohne Groß-/Kleinschreibung)
    channel  TEXT,                         -- NULL = alle Sender
    match    TEXT    NOT NULL DEFAULT 'exact',  -- 'exact' oder 'contains'
    skip_repeats INTEGER NOT NULL DEFAULT 0,    -- gleiche Folge nur einmal aufnehmen
    active   INTEGER NOT NULL DEFAULT 1,
    created  INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);

CREATE TABLE IF NOT EXISTS timers (
    id        INTEGER PRIMARY KEY,
    channel   TEXT    NOT NULL,
    start     INTEGER NOT NULL,
    stop      INTEGER NOT NULL,
    title     TEXT    NOT NULL DEFAULT '',
    subtitle  TEXT,
    series_id INTEGER REFERENCES series(id) ON DELETE SET NULL,
    from_epg  INTEGER NOT NULL DEFAULT 0,  -- Zeiten folgen EPG-Änderungen
    status    TEXT    NOT NULL DEFAULT 'scheduled',
                                           -- scheduled | recording | done | failed | cancelled
    output    TEXT,
    message   TEXT,
    created   INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    UNIQUE (channel, start)
);
CREATE INDEX IF NOT EXISTS timers_status ON timers (status, start);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def default_path() -> Path:
    base = os.environ.get("TVREC_DATA") or str(Path.home() / ".local" / "share" / "tv-recorder")
    return Path(base) / "tvrec.db"


def connect(path: str | os.PathLike | None = None) -> sqlite3.Connection:
    path = Path(path) if path else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
